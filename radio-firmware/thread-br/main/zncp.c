// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Pudełko Zigbee z koordynatorem na układzie (rodzaj zigbee-ncp). Stos Zigbee Espressifa
// (esp-zigbee-lib 2.x, biblioteka binarna na licencji Apache-2.0) prowadzi sieć na układzie: radio,
// MAC, NWK, APS, ZDO, bezpieczeństwo, dołączanie, kolejki dla urządzeń uśpionych, trasy. Do łącznika
// idą tylko ramki APS (ZCL w środku), zdarzenia (dołączenie, ogłoszenie, odejście) i odpowiedzi na
// polecenia - protokół M2S-ZNCP (components/m2s_core/include/m2s_zncp.h, opis w README).
// Obsługa urządzeń (wywiad, ZCL, quirki) zostaje w łączniku (zigpy + zha).
//
// Dwa łącza do łącznika, ta sama ramka:
//  - TLS po Wi-Fi (port CONFIG_M2S_ZNCP_PORT, ten sam certyfikat co API HTTPS, pierwsza linia
//    `M2S-ZNCP 1 <token>` z tokenem właściciela) - docelowe,
//  - port szeregowy konsoli (ramki zaczynają się od 0xA5, dziennik idzie obok) - do prób i dla płytki
//    przy serwerze.
// Aktywne jest łącze, które ostatnio wysłało HELLO: tam idą zdarzenia. Rozłączenie łącznika nie rusza
// sieci Zigbee - urządzenia działają dalej, a zdarzenia czekają w kolejce (m2s_evq) i po ponownym HELLO
// z numerem ostatniego odebranego zdarzenia pudełko dosyła zaległe (albo zgłasza lukę).
//
// Wywołania stosu: z zadania stosu (wywołania zwrotne) albo z zadania poleceń pod blokadą stosu
// (esp_zigbee_lock_acquire). Kolejka zdarzeń, bufory wysyłki i stan - pod s_lock (nigdy w odwrotnej
// kolejności: kto ma s_lock, nie bierze blokady stosu).

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/socket.h>

#include "box.h"
#include "esp_coexist.h"
#include "esp_heap_caps.h"
#include "esp_ieee802154.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_vfs_eventfd.h"
#include "esp_zigbee.h"
#include "ezbee/aps.h"
#include "ezbee/app_signals.h"
#include "ezbee/bdb.h"
#include "ezbee/core.h"
#include "ezbee/nwk.h"
#include "ezbee/secur.h"
#if __has_include("ezbee/secur_keys.h")
// esp-zigbee-lib 2.1.x: tablica kluczy urządzeń i tablica grup APS. W 2.0.x ich nie ma (próbna kompilacja
// na 2.0.5 - ostatniej, której centrum zaufania ponawia klucz sieci przy powtórnym skojarzeniu,
// esp-zigbee-sdk #951): bez zapisu i odczytu kluczy, grupy tylko potwierdzane.
#include "ezbee/secur_keys.h"
#define M2S_ZB_HAS_KEYS_API 1
#else
#define M2S_ZB_HAS_KEYS_API 0
// Tablica grup APS w 2.0.5: publicznych ezb_aps_group_table_add/remove jeszcze nie ma, ale są funkcje
// wewnętrzne, które w 2.1.1 te publiczne tylko wywołują (skok bez zmiany argumentów) - kod obu funkcji
// w bibliotekach 2.0.5 i 2.1.1 dla ESP32-C5 jest identyczny instrukcja po instrukcji (sprawdzone
// objdump). Bez tego koordynator nie jest w grupie, a pilot IKEA wysyła przyciski na grupę.
extern ezb_err_t aps_group_table_add(uint16_t group_addr, uint8_t endpoint);
extern ezb_err_t aps_group_table_remove(uint16_t group_addr, uint8_t endpoint);
#define ezb_aps_group_table_add aps_group_table_add
#define ezb_aps_group_table_remove aps_group_table_remove
#endif
#include "ezbee/zdo.h"
#include "ezbee/zha.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/netdb.h"
#include "lwip/sockets.h"
#include "m2s_spinel.h"
#include "m2s_zncp.h"
#include "mbedtls/error.h"
#include "mbedtls/net_sockets.h"
#include "mbedtls/pk.h"
#include "mbedtls/platform_util.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "sdkconfig.h"
#include "zncp_form.h"
#include "zncp_join.h"
#include "zncp_keys.h"
#include "zncp_z2s.h"

#define TAG "m2s_zncp"
#define NVS_NS ZNCP_NVS_NS
#define ZB_PARTITION ZNCP_ZB_PARTITION
#define COORD_EP 1
#define MAX_PENDING 16          // nadania czekające na potwierdzenie APS
#define SEND_TIMEOUT_MS 30000   // stos zawsze potwierdza; to tylko zabezpieczenie
#define REQ_QUEUE_LEN 12
#define STACK_LOCK_MS 2000
#define HANDSHAKE_MS 10000
#define KEEPALIVE_IDLE_S 15
#define KEEPALIVE_INTVL_S 5
#define KEEPALIVE_COUNT 3
#define FAIL_PAUSE_MS 1000
#define TX_RING_SIZE 8192
#define MAX_CHILDREN 32

typedef enum { LINK_NONE = 0, LINK_SERIAL = 1, LINK_TLS = 2 } link_t;

typedef struct {
    link_t link;
    uint8_t cmd;
    uint32_t id;
    size_t len;
    uint8_t payload[];
} req_t;

typedef struct {
    bool used;
    link_t link;
    uint32_t req_id;
    int64_t deadline;
    m2s_zncp_send_t send;  // asdu wskazuje do bufora niżej
    uint8_t asdu[M2S_ZNCP_MAX_ASDU];
} pending_t;

typedef struct {
    int fd;
    mbedtls_ssl_context ssl;
    char peer[48];
    size_t pend_len;
#if CONFIG_M2S_C5_5G_ONLY
    int64_t last_ping_ms; // tylko pump_task, zerowane wraz z sesją
#endif
} session_t;

static SemaphoreHandle_t s_lock;
static SemaphoreHandle_t s_network_change;
static QueueHandle_t s_req_q;
static int s_efd = -1;
static m2s_evq_t s_evq;
static uint8_t *s_evq_buf;
static size_t s_evq_size;
static uint32_t s_boot_id;
static link_t s_active = LINK_NONE;
static uint32_t s_next_send;          // następne zdarzenie do wysłania na aktywne łącze
static m2s_ring_t s_tx[3];            // bufory wysyłki łączy (indeks = link_t)
static uint8_t *s_tx_buf[3];
static pending_t s_pending[MAX_PENDING];
static zncp_status_t s_st;
static int64_t s_since_ms;
static session_t *s_new_session;
static bool s_drop_request;
static const char *s_drop_why;

// Stan sieci (zadanie stosu pisze, inni czytają pod s_lock).
static volatile uint8_t s_net_state;  // 0 brak sieci, 1 uruchamianie/tworzenie, 2 działa
static bool s_network_ready;         // pierwszy odczyt stanu, pod blokadą stosu
static bool s_stack_disabled;         // stos nie wystartował, port protokołu zamknięty
static volatile bool s_z2s_bad_start;
static uint8_t s_permit_left;
static zncp_form_state_t s_form_state;
// Stos wstrzymany: nic nie nadaje, bo stoi w obsłudze sygnału startu albo blokadę trzyma request_task. Ustawia go
// zadanie stosu (przy starcie) lub request_task, zdejmuje tylko request_task. Polecenia odczytu działają dalej.
static volatile m2s_zncp_pause_t s_pause;
static bool s_pause_locked;  // tylko request_task: blokada stosu jest zajęta na czas wstrzymania
// PAN ID sieci z kopii: stos przy tworzeniu sieci losuje własny (nie ma ustawienia „użyj tego PAN ID”),
// więc zadany PAN ID jest zapisany w NVS i ustawiany po utworzeniu sieci i przy każdym starcie.
static bool s_pan_fixed;
static uint16_t s_pan;
// Licznik ramek NWK: stos 2.1.1 nie zapisuje licznika ustawionego przez ezb_nwk_set_frame_counter (po
// restarcie wraca do własnego, np. 1024), a urządzenia odrzucają ramki z licznikiem niższym niż ostatnio
// widziany. Zapis w NVS rezerwuje więc z góry M2S_ZNCP_FC_MARGIN wartości, a po starcie licznik zaczyna się za
// nimi. Sprawdzenie co FC_CHECK_MS także podczas ciągłego ruchu, zapis co M2S_ZNCP_FC_STEP ramek. Nadawać wolno
// tylko w zapisanym zakresie: pojedynczy błąd zapisu niczego nie zmienia, a trwały wstrzymuje stos.
#define FC_CHECK_MS 1000
#define FC_WARN_MS 60000
#define NVS_TRIES 3
static uint32_t s_fc_saved;
static bool s_fc_known;
static m2s_zncp_form_t s_form;
static ezb_extaddr_t s_ieee;  // adres koordynatora z kopii sieci
static bool s_ieee_fixed;

static mbedtls_ssl_config s_conf;
static mbedtls_x509_crt s_cert;
static mbedtls_pk_context s_key;

static void wake_pump(void)
{
    if (s_efd >= 0) {
        uint64_t one = 1;
        (void)write(s_efd, &one, sizeof(one));
    }
}

static uint32_t now_ms32(void)
{
    return (uint32_t)box_now_ms();
}

// ---------------- odpowiedzi i zdarzenia ----------------

/** Ramka do bufora wysyłki łącza (odpowiedź). false = brak miejsca - odpowiedź przepada (łącznik ponowi po czasie). */
static bool send_frame(link_t link, uint8_t type, uint8_t cmd, uint32_t id, const uint8_t *p, size_t len)
{
    if (link == LINK_NONE) {
        return false;
    }
    uint8_t frame[M2S_ZNCP_MAX_FRAME];
    size_t n = m2s_zncp_encode(frame, sizeof(frame), type, cmd, id, p, len);
    if (!n) {
        return false;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool ok = s_tx_buf[link] && m2s_ring_put(&s_tx[link], frame, n);
    if (!ok) {
        s_st.tx_dropped++;
    }
    xSemaphoreGive(s_lock);
    wake_pump();
    return ok;
}

static void respond(link_t link, uint8_t cmd, uint32_t id, const uint8_t *p, size_t len)
{
    send_frame(link, M2S_ZNCP_RSP, cmd, id, p, len);
}

static void respond_status(link_t link, uint8_t cmd, uint32_t id, uint8_t status)
{
    respond(link, cmd, id, &status, 1);
}

/** Zdarzenie do kolejki (z numerem); wysyła je pompa na aktywne łącze. Dane bez czasu - dopisywany tu. */
static void emit_event(uint8_t ev, const uint8_t *p, size_t len)
{
    uint8_t body[M2S_ZNCP_MAX_PAYLOAD];
    if (len + 4 > sizeof(body)) {
        return;
    }
    uint32_t ts = now_ms32();
    memcpy(body, &ts, 4);  // little-endian (RISC-V)
    memcpy(body + 4, p, len);
    uint8_t frame[M2S_ZNCP_MAX_FRAME];
    xSemaphoreTake(s_lock, portMAX_DELAY);
    uint32_t id = s_evq.next;
    size_t n = m2s_zncp_encode(frame, sizeof(frame), M2S_ZNCP_EVT, ev, id, body, len + 4);
    if (n) {
        m2s_evq_push(&s_evq, frame, n);
        s_st.events++;
    }
    xSemaphoreGive(s_lock);
    wake_pump();
}

static void put_ieee(m2s_wr_t *w, const ezb_extaddr_t *a)
{
    m2s_wr_bytes(w, a->u8, 8);
}

// ---------------- koegzystencja 802.15.4 z Wi-Fi ----------------
//
// Jeden tor radiowy 2,4 GHz: Wi-Fi i 802.15.4 dzielą go w czasie według priorytetów (ESP-IDF, coexist.rst).
// Zwykły odbiór 802.15.4 ma priorytet `txrx`, potwierdzenia MAC stały średni, `txrx_at` dotyczy tylko
// nadawania/odbioru o zadanym czasie (Zigbee go nie używa). Zmierzone na ESP32-C5 (2026-12-18): `txrx`
// wysoki na stałe odcina Wi-Fi (pudełko znika z sieci), średni przed połączeniem nie daje się połączyć.
// Przy niskim połowa nadań 802.15.4 przerywana przez Wi-Fi (radio-stat: tx_coex_break 11 z 20 w minutę),
// a ramka do uśpionego urządzenia (odpowiedź skojarzenia, klucz sieci) musi wyjść zaraz po jego zapytaniu -
// pilot IKEA E1743 nie mógł dołączyć. Przy średnim 1 z 6, Wi-Fi bez strat (ping 60/60).
// Dlatego: domyślnie niski; średni, gdy sieć jest otwarta, i przez `join-boost` sekund po skojarzeniu
// urządzenia - tylko przy połączonym Wi-Fi. Ręczna zmiana z konsoli wraca sama po COEX_OVERRIDE_SEC,
// a każda inna niż domyślna po utracie Wi-Fi - zły eksperyment nie odetnie pudełka na stałe.
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
#define COEX_OVERRIDE_SEC 120
static const esp_ieee802154_coex_config_t COEX_DEFAULT = {
    .idle = IEEE802154_IDLE, .txrx = IEEE802154_LOW, .txrx_at = IEEE802154_LOW};
static esp_timer_handle_t s_override_timer;  // koniec ręcznej zmiany z konsoli
static esp_timer_handle_t s_join_timer;      // koniec okna po skojarzeniu urządzenia
static bool s_override;                      // ręczna zmiana z konsoli
static esp_ieee802154_coex_config_t s_override_cfg;
static bool s_permit_boost;                  // sieć otwarta
static bool s_join_boost;                    // świeżo skojarzone urządzenie
static bool s_boost_on;                      // podwyższenie w tej chwili działa
static uint8_t s_boost_txrx = IEEE802154_MIDDLE;
static uint16_t s_boost_sec = 20;            // 0 = bez podwyższania
// Stan zmieniają zadania stosu, Wi-Fi, zegarów i konsoli. Każda zmiana i jej przeniesienie do sterownika (oraz
// rezerwacji C5 5 GHz) jest niepodzielna. W sekcji tylko odczyt stanu i zapis pól w RAM.
static portMUX_TYPE s_coex_mux = portMUX_INITIALIZER_UNLOCKED;

static void coex_set(bool *flag, bool value)
{
    portENTER_CRITICAL(&s_coex_mux);
    *flag = value;
    portEXIT_CRITICAL(&s_coex_mux);
}

static void coex_update(const char *why)
{
    portENTER_CRITICAL(&s_coex_mux);
    esp_ieee802154_coex_config_t c = COEX_DEFAULT;
    bool boost = false;
    if (s_override) {
        c = s_override_cfg;
    } else if (s_boost_sec && wifi_is_connected() && (s_permit_boost || s_join_boost)) {
        c.txrx = s_boost_txrx;
        boost = true;
    }
    esp_ieee802154_coex_config_t cur = esp_ieee802154_get_coex_config();
    bool changed = cur.idle != c.idle || cur.txrx != c.txrx || cur.txrx_at != c.txrx_at;
    if (changed) {
        esp_ieee802154_set_coex_config(c);
    }
    bool was_boost = s_boost_on;
    if (changed) {
        s_boost_on = boost;
    }
#if CONFIG_M2S_C5_5G_ONLY
    zncp_tx_reserve(s_override || boost);
#endif
    portEXIT_CRITICAL(&s_coex_mux);
    if (!changed) {
        return;
    }
#if CONFIG_IEEE802154_TXRX_STATISTIC
    if (boost && !was_boost) {
        esp_ieee802154_txrx_statistic_clear();
    } else if (!boost && was_boost) {
        esp_ieee802154_txrx_statistic_print();  // ramki i przerwania przez Wi-Fi w czasie parowania
    }
#else
    (void)was_boost;
#endif
    ESP_LOGI(TAG, "koegzystencja 802.15.4: idle %d, txrx %d, txrx_at %d (%s)", c.idle, c.txrx, c.txrx_at, why);
}

// Zegar uruchomiony ponownie tuż przed wywołaniem: okno trwa dalej.
static void override_timer_cb(void *arg)
{
    if (esp_timer_is_active(s_override_timer)) {
        return;
    }
    coex_set(&s_override, false);
    coex_update("koniec czasu ręcznej zmiany");
}

static void join_timer_cb(void *arg)
{
    if (esp_timer_is_active(s_join_timer)) {
        return;
    }
    coex_set(&s_join_boost, false);
    coex_update("koniec okna dołączania");
}

/** Przed startem zadań. Bez zegara nic nie cofnie zmiany priorytetu, więc timer_start() jej nie dopuści. */
static void coex_init(void)
{
    const esp_timer_create_args_t o = {.callback = override_timer_cb, .name = "m2s_coex"};
    const esp_timer_create_args_t j = {.callback = join_timer_cb, .name = "m2s_coex_join"};
    if (esp_timer_create(&o, &s_override_timer) != ESP_OK) {
        s_override_timer = NULL;
    }
    if (esp_timer_create(&j, &s_join_timer) != ESP_OK) {
        s_join_timer = NULL;
    }
}

/** false = zegar nie działa, wołający nie może włączyć zmiany priorytetu. */
static bool timer_start(esp_timer_handle_t t, uint32_t sec)
{
    if (t) {
        esp_timer_stop(t);
        if (esp_timer_start_once(t, (uint64_t)sec * 1000000ULL) == ESP_OK) {
            return true;
        }
    }
    ESP_LOGW(TAG, "zegar priorytetu 802.15.4 nie działa - priorytet bez zmian");
    return false;
}

static void coex_permit(bool open)
{
    coex_set(&s_permit_boost, open);
    coex_update(open ? "sieć otwarta" : "sieć zamknięta");
}

static void coex_join(uint16_t nwk)
{
    if (!s_boost_sec) {
        return;
    }
    coex_set(&s_join_boost, timer_start(s_join_timer, s_boost_sec));
    char why[32];
    snprintf(why, sizeof(why), "dołącza 0x%04x", nwk);
    coex_update(why);
}
#endif

void zncp_wifi_down(void)
{
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
#if CONFIG_M2S_C5_5G_ONLY
    zncp_tx_set_link(false);
#endif
    // Bez Wi-Fi zawsze domyślnie (przy średnim priorytecie 802.15.4 Wi-Fi się nie łączy) - pilnuje tego
    // coex_update(). Stan otwarcia sieci i okno po skojarzeniu nadal zmieniają stos i zegar.
    coex_set(&s_override, false);
    coex_update("utrata Wi-Fi");
#endif
}

void zncp_wifi_up(void)
{
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    if (s_permit_boost || s_join_boost) {
        coex_update("powrót Wi-Fi w czasie parowania");
    }
#endif
}

bool zncp_set_join_boost(int sec, int txrx)
{
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    if (sec < 0 || sec > 120 || txrx < IEEE802154_HIGH || txrx > IEEE802154_LOW) {
        return false;
    }
    portENTER_CRITICAL(&s_coex_mux);
    s_boost_sec = sec;
    s_boost_txrx = txrx;
    portEXIT_CRITICAL(&s_coex_mux);
    ESP_LOGI(TAG, "podwyższenie przy parowaniu: %s, txrx %d (do restartu)", sec ? "włączone" : "wyłączone", txrx);
    coex_update("zmiana ustawienia");
    return true;
#else
    return false;
#endif
}

void zncp_radio_stat(bool clear)
{
#if CONFIG_IEEE802154_TXRX_STATISTIC
    esp_ieee802154_txrx_statistic_print();
    if (clear) {
        esp_ieee802154_txrx_statistic_clear();
    }
#else
    printf("Statystyka 802.15.4 niedostępna w tej kompilacji\n");
#endif
}

void zncp_radio_record(void)
{
#if CONFIG_IEEE802154_RECORD
    esp_ieee802154_record_print();
#else
    printf("Zapis zdarzeń 802.15.4 niedostępny w tej kompilacji\n");
#endif
}

// ---------------- stos: wywołania zwrotne ----------------

static int64_t s_aps_log_until_us;  // konsola `aps-log SEK`: każda ramka APS w dzienniku do tej chwili

bool zncp_set_aps_log(int sec)
{
    if (sec < 0 || sec > 1800) {
        return false;
    }
    s_aps_log_until_us = sec ? esp_timer_get_time() + (int64_t)sec * 1000000 : 0;
    printf("Dziennik ramek APS: %s\n", sec ? "włączony" : "wyłączony");
    if (sec) {
        printf("  przez %d s\n", sec);
    }
    return true;
}

static void aps_log(const ezb_apsde_data_ind_t *ind)
{
    if (!s_aps_log_until_us || esp_timer_get_time() > s_aps_log_until_us) {
        s_aps_log_until_us = 0;
        return;
    }
    ESP_LOGI(TAG, "APS: status %d, od 0x%04x:%u do %s 0x%04x:%u, profil 0x%04x, klaster 0x%04x, %u B, lqi %u, "
             "zabezp. %u",
             (int)ind->status,
             ind->src_address.addr_mode == EZB_ADDR_MODE_EXT ? 0xFFFF : ind->src_address.u.short_addr,
             ind->src_endpoint, ind->dst_address.addr_mode == EZB_ADDR_MODE_GROUP ? "grupy" : "adresu",
             ind->dst_address.addr_mode == EZB_ADDR_MODE_GROUP ? ind->dst_address.u.group_addr.group
             : ind->dst_address.addr_mode == EZB_ADDR_MODE_SHORT ? ind->dst_address.u.short_addr : 0xFFFE,
             ind->dst_endpoint, ind->profile_id, ind->cluster_id, (unsigned)ind->asdu_length, ind->lqi,
             ind->security_status);
}

static bool aps_indication(const ezb_apsde_data_ind_t *ind)
{
    aps_log(ind);
    if (ind->status != 0) {
        return false;
    }
    uint8_t p[M2S_ZNCP_MAX_ASDU + 40];
    m2s_wr_t w;
    m2s_wr_init(&w, p, sizeof(p));
    if (ind->src_address.addr_mode == EZB_ADDR_MODE_EXT) {
        m2s_wr_u8(&w, M2S_ZNCP_ADDR_IEEE);
        put_ieee(&w, &ind->src_address.u.extended_addr);
    } else {
        m2s_wr_u8(&w, M2S_ZNCP_ADDR_NWK);
        m2s_wr_u16(&w, ind->src_address.u.short_addr);
    }
    if (ind->dst_address.addr_mode == EZB_ADDR_MODE_GROUP) {
        m2s_wr_u8(&w, M2S_ZNCP_ADDR_GROUP);
        m2s_wr_u16(&w, ind->dst_address.u.group_addr.group);
        // Diagnostyka pilotów (przyciski na grupę): najwyżej jeden wpis na sekundę.
        static int64_t s_group_log_us;
        int64_t now = esp_timer_get_time();
        if (now - s_group_log_us > 1000000) {
            s_group_log_us = now;
            ESP_LOGI(TAG, "ramka na grupę 0x%04x od 0x%04x (klaster 0x%04x, punkt %u)",
                     ind->dst_address.u.group_addr.group,
                     ind->src_address.addr_mode == EZB_ADDR_MODE_EXT ? 0xFFFF : ind->src_address.u.short_addr,
                     ind->cluster_id, ind->dst_endpoint);
        }
    } else {
        m2s_wr_u8(&w, M2S_ZNCP_ADDR_NWK);
        m2s_wr_u16(&w, ind->dst_address.addr_mode == EZB_ADDR_MODE_SHORT ? ind->dst_address.u.short_addr : 0xFFFE);
    }
    m2s_wr_u8(&w, ind->dst_endpoint);
    m2s_wr_u8(&w, ind->src_endpoint);
    m2s_wr_u16(&w, ind->profile_id);
    m2s_wr_u16(&w, ind->cluster_id);
    m2s_wr_u8(&w, ind->lqi);
    m2s_wr_u8(&w, (uint8_t)ind->rssi);
    m2s_wr_u8(&w, ind->security_status);
    uint16_t len = ind->asdu_length > M2S_ZNCP_MAX_ASDU ? 0 : ind->asdu_length;
    m2s_wr_u16(&w, len);
    m2s_wr_bytes(&w, ind->asdu, len);
    if (!w.err && len == ind->asdu_length) {
        emit_event(M2S_ZNCP_EV_APS, p, w.len);
        s_st.aps_rx++;
    }
    // ZDO (punkt końcowy 0) obsługuje także stos: odpowiada na zapytania o koordynatora (deskryptory,
    // adresy), a łącznik dostaje kopię (zigpy: ogłoszenia, odpowiedzi na własne zapytania). Resztę
    // (ZCL i inne profile) obsługuje wyłącznie łącznik.
    return ind->dst_endpoint != 0;
}

/** Najwyżej jedno: do_send() nie przyjmuje drugiego takiego samego nadania w toku. */
static pending_t *pending_find(const m2s_zncp_send_t *s)
{
    for (int i = 0; i < MAX_PENDING; i++) {
        if (s_pending[i].used && m2s_zncp_confirm_matches(&s_pending[i].send, s)) {
            return &s_pending[i];
        }
    }
    return NULL;
}

static void aps_confirm(const ezb_apsde_data_confirm_t *c)
{
    // Stos (2.0.5 i 2.1.1, apsde_data_request_continue i aps_send_data_confirm) odkłada całe żądanie i oddaje
    // adres w niezmienionej postaci, także gdy sam zamienił IEEE na adres krótki. Porównanie jest więc dokładne.
    m2s_zncp_send_t got = {
        .dst_ep = c->dst_endpoint,
        .src_ep = c->src_endpoint,
        .profile = c->profile_id,
        .cluster = c->cluster_id,
        .asdu_len = c->asdu_length,
        .asdu = c->asdu,
    };
    if (c->dst_address.addr_mode == EZB_ADDR_MODE_EXT) {
        got.dst_mode = M2S_ZNCP_ADDR_IEEE;
        memcpy(got.dst_ieee, c->dst_address.u.extended_addr.u8, 8);
    } else if (c->dst_address.addr_mode == EZB_ADDR_MODE_SHORT) {
        got.dst_mode = M2S_ZNCP_ADDR_NWK;
        got.dst_short = c->dst_address.u.short_addr;
    } else {
        return;  // grupa - odpowiedź poszła od razu
    }
    pending_t *hit = pending_find(&got);
    if (!hit) {
        return;  // nadanie samego stosu (np. odpowiedź ZDO) albo już po czasie
    }
    uint8_t r[2] = {c->status == 0 ? M2S_ZNCP_OK : M2S_ZNCP_E_DELIVERY, c->status};
    respond(hit->link, M2S_ZNCP_SEND, hit->req_id, r, 2);
    if (c->status != 0) {
        s_st.send_failed++;
        s_st.last_aps_error = c->status;
    } else {
        s_st.aps_confirmed++;
    }
    hit->used = false;
}

/** Trwała rezerwacja licznika od `fc`. false = błąd zapisu albo kres licznika. */
static bool reserve_fc(uint32_t fc)
{
    bool fits = m2s_zncp_fc_fits(fc), ok = false;
    nvs_handle_t h;
    if (fits && nvs_open(NVS_NS, NVS_READWRITE, &h) == ESP_OK) {
        ok = nvs_set_u32(h, "fc", fc) == ESP_OK && nvs_commit(h) == ESP_OK;
        nvs_close(h);
    }
    if (ok) {
        s_fc_saved = fc;
        s_fc_known = true;
        return true;
    }
    static int64_t s_warn_ms;
    if (!s_warn_ms || box_now_ms() - s_warn_ms >= FC_WARN_MS) {
        s_warn_ms = box_now_ms();
        ESP_LOGE(TAG, "%s (%lu)", fits ? "nie udało się zapisać licznika ramek NWK"
                                        : "licznik ramek NWK wyczerpany - potrzebna nowa sieć (nowy klucz)",
                 (unsigned long)fc);
    }
    return false;
}

static m2s_zncp_pause_t counter_pause(uint32_t fc)
{
    return m2s_zncp_fc_fits(fc) ? M2S_ZNCP_PAUSE_COUNTER : M2S_ZNCP_PAUSE_EXHAUSTED;
}

/** Zadanie stosu, w obsłudze sygnału: stos stoi (z zajętą blokadą), dopóki request_task nie zdejmie wstrzymania. */
static void pause_here(m2s_zncp_pause_t why)
{
    s_net_state = 1;  // sieci nie zgłaszamy jako brak, żeby łącznik nie tworzył jej od nowa
    s_pause = why;
    while (s_pause != M2S_ZNCP_RUN) {
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}

/** Po starcie i po utworzeniu sieci (zadanie stosu): licznik ramek nie niższy niż zapisany i nowa rezerwacja. */
static void apply_fc(uint32_t at_least)
{
    uint32_t now = ezb_nwk_get_frame_counter();
    uint32_t want = m2s_zncp_fc_start(now, at_least, s_fc_known, s_fc_saved);
    if (now < want) {
        ESP_LOGI(TAG, "licznik ramek NWK %lu -> %lu", (unsigned long)now, (unsigned long)want);
        ezb_nwk_set_frame_counter(want);
    }
    if (!reserve_fc(want)) {
        ESP_LOGE(TAG, "stos Zigbee wstrzymany do zapisu licznika ramek");
        pause_here(counter_pause(want));
    }
}

static void apply_pan(void)
{
    if (s_pan_fixed && ezb_nwk_get_panid() != s_pan) {
        ESP_LOGI(TAG, "PAN ID 0x%04x -> 0x%04x (z kopii sieci)", ezb_nwk_get_panid(), s_pan);
        ezb_nwk_set_panid(s_pan);
    }
}

static void log_network(const char *what)
{
    ezb_extpanid_t xp;
    ezb_nwk_get_extended_panid(&xp);
    ESP_LOGI(TAG, "%s: PAN 0x%04x, ext PAN %016llx, kanał %u, licznik ramek %lu", what, ezb_nwk_get_panid(),
             (unsigned long long)xp.u64, ezb_nwk_get_current_channel(), (unsigned long)ezb_nwk_get_frame_counter());
}

static void set_net_state(uint8_t st)
{
    s_net_state = st;
    emit_event(M2S_ZNCP_EV_NET, &st, 1);
}

static bool z2s_network_check(void)
{
    uint8_t channel = ezb_nwk_get_current_channel();
    ezb_extpanid_t pan;
    ezb_nwk_get_extended_panid(&pan);
    uint8_t key[16] = {0};
    bool key_ok = ezb_secur_get_network_key(key) == EZB_ERR_NONE;
    uint8_t any_set = 0, any_clear = 0;
    for (size_t i = 0; i < sizeof(key); ++i) {
        any_set |= key[i];
        any_clear |= (uint8_t)~key[i];
    }
    mbedtls_platform_zeroize(key, sizeof(key));
    if (ezb_bdb_is_factory_new() || ezb_nwk_get_short_address() != 0 || ezb_nwk_get_panid() == 0xffff ||
        pan.u64 == 0 || pan.u64 == UINT64_MAX || channel < 11 || channel > 26 ||
        !key_ok || !any_set || !any_clear || !m2s_zncp_fc_fits(ezb_nwk_get_frame_counter())) {
        return false;
    }
    ezb_extaddr_t ieee;
    ezb_nwk_get_extended_address(&ieee);
    apply_fc(0);
    if (!s_fc_known || ezb_bdb_close_network() != EZB_ERR_NONE || z2s_confirm(ieee.u8) != ESP_OK) {
        return false;
    }
    return true;
}

/** Sieć z polecenia FORM istnieje: licznik z kopii i koniec zmiany sieci (zadanie stosu). */
static void form_finish(void)
{
    apply_fc(s_form.frame_counter);
    ezb_nwk_set_update_id(s_form.update_id);
    zncp_form_clear();
    memset(&s_form, 0, sizeof(s_form));
    s_form_state = ZNCP_FORM_NONE;
}

static bool app_signal(const ezb_app_signal_t *sig)
{
    ezb_app_signal_type_t type = ezb_app_signal_get_type(sig);
    const void *params = ezb_app_signal_get_params(sig);
    uint8_t p[32];
    m2s_wr_t w;
    m2s_wr_init(&w, p, sizeof(p));
    switch (type) {
    case EZB_ZDO_SIGNAL_SKIP_STARTUP:
        ezb_bdb_start_top_level_commissioning(EZB_BDB_MODE_INITIALIZATION);
        break;
    case EZB_BDB_SIGNAL_DEVICE_FIRST_START:
    case EZB_BDB_SIGNAL_DEVICE_REBOOT: {
        uint8_t status = *(const uint8_t *)params;
        if (z2s_checking()) {
            if (status == EZB_BDB_STATUS_SUCCESS && z2s_network_check()) {
                log_network("sieć Zigbee po imporcie Z2S");
                s_network_ready = true;
                set_net_state(2);
            } else {
                s_z2s_bad_start = true;
            }
            break;
        }
        if (status != EZB_BDB_STATUS_SUCCESS) {
            ESP_LOGW(TAG, "start stosu nieudany (0x%02x) - ponowna próba", status);
            ezb_bdb_start_top_level_commissioning(EZB_BDB_MODE_INITIALIZATION);
            break;
        }
        if (s_form_state == ZNCP_FORM_PROBE) {
            // Istniejącej sieci nie zmieniamy: ustawienia w NVS mogą być już z nowej, a po samych parametrach
            // (np. ta sama kopia na innym kanale) nie da się poznać, czy to ona.
            bool empty = ezb_bdb_is_factory_new();
            if (empty) {
                ESP_LOGW(TAG, "zmiana sieci zaczęta przez starszy firmware - dokończenie po restarcie");
            } else {
                ESP_LOGE(TAG, "zmiana sieci zaczęta przez starszy firmware, a w pamięci jest już sieć - Zigbee "
                         "wstrzymane. Żeby zacząć od nowa: `unclaim yes`, potem przejęcie i sieć z kopii");
            }
            pause_here(empty ? M2S_ZNCP_PAUSE_ADOPT : M2S_ZNCP_PAUSE_CONFLICT);
            break;
        }
        s_network_ready = true;
        if (!ezb_bdb_is_factory_new()) {
            if (s_form_state == ZNCP_FORM_READY) {
                form_finish();  // restart po utworzeniu sieci, a przed usunięciem parametrów z NVS
            } else {
                apply_fc(0);
            }
            apply_pan();
#if M2S_ZB_HAS_KEYS_API
            zncp_key_recover();
#endif
            log_network("sieć Zigbee wczytana");
            set_net_state(2);
        } else if (s_form_state == ZNCP_FORM_READY) {
            ESP_LOGI(TAG, "tworzenie sieci na kanale %u", s_form.channel);
            set_net_state(1);
            ezb_bdb_start_top_level_commissioning(EZB_BDB_MODE_NETWORK_FORMATION);
        } else {
            ESP_LOGI(TAG, "brak sieci Zigbee - czekam na polecenie FORM od łącznika");
            set_net_state(0);
        }
        break;
    }
    case EZB_BDB_SIGNAL_FORMATION: {
        uint8_t status = *(const uint8_t *)params;
        if (status != EZB_BDB_STATUS_SUCCESS) {
            ESP_LOGW(TAG, "tworzenie sieci nieudane (0x%02x) - ponowna próba", status);
            ezb_bdb_start_top_level_commissioning(EZB_BDB_MODE_NETWORK_FORMATION);
            break;
        }
        if (s_form_state == ZNCP_FORM_READY) {
            // Licznik ramek z kopii (wyższy niż stary, inaczej urządzenia odrzucą nasze ramki).
            s_fc_known = false;  // nowa sieć: liczy się licznik z kopii, nie zapisany dla starej
            ezb_extpanid_t xp;
            ezb_nwk_get_extended_panid(&xp);
            if (ezb_nwk_get_panid() != s_form.pan_id || memcmp(xp.u8, s_form.ext_pan, 8) != 0 ||
                ezb_nwk_get_current_channel() != s_form.channel) {
                ESP_LOGW(TAG, "sieć utworzona z innymi parametrami niż zadane (PAN 0x%04x zamiast 0x%04x)",
                         ezb_nwk_get_panid(), s_form.pan_id);
            }
            form_finish();
        }
        apply_pan();
        log_network("sieć Zigbee utworzona");
        set_net_state(2);
        break;
    }
    case EZB_ZDO_SIGNAL_DEVICE_ANNCE: {
        const ezb_zdo_signal_device_annce_params_t *a = params;
        put_ieee(&w, &a->device_addr);
        m2s_wr_u16(&w, a->short_addr);
        m2s_wr_u8(&w, a->capability);
        emit_event(M2S_ZNCP_EV_ANNCE, p, w.len);
        break;
    }
    case EZB_ZDO_SIGNAL_DEVICE_UPDATE: {
        const ezb_zdo_signal_device_update_params_t *u = params;
        put_ieee(&w, &u->device_addr);
        m2s_wr_u16(&w, u->short_addr);
        m2s_wr_u16(&w, u->parent_short);
        m2s_wr_u8(&w, u->status);
        m2s_wr_u8(&w, u->tc_action);
        emit_event(M2S_ZNCP_EV_JOIN, p, w.len);
        ESP_LOGI(TAG, "urządzenie 0x%04x (rodzic 0x%04x): stan %u, decyzja %u", u->short_addr, u->parent_short,
                 u->status, u->tc_action);
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
        if (u->tc_action == EZB_ZDO_TC_ACTION_ACCEPT && u->status != 2) {
            coex_join(u->short_addr);
        }
#endif
        break;
    }
    case EZB_ZDO_SIGNAL_LEAVE_INDICATION: {
        const ezb_zdo_signal_leave_indication_params_t *l = params;
        put_ieee(&w, &l->device_addr);
        m2s_wr_u16(&w, l->short_addr);
        m2s_wr_u8(&w, l->leave_type);
        emit_event(M2S_ZNCP_EV_LEAVE, p, w.len);
        ESP_LOGI(TAG, "urządzenie 0x%04x opuszcza sieć (rodzaj %u)", l->short_addr, l->leave_type);
        break;
    }
    case EZB_ZDO_SIGNAL_DEVICE_AUTHORIZED: {
        const ezb_zdo_signal_device_authorized_params_t *a = params;
        put_ieee(&w, &a->device_addr);
        m2s_wr_u16(&w, a->short_addr);
        m2s_wr_u8(&w, a->type);
        m2s_wr_u8(&w, a->status);
        emit_event(M2S_ZNCP_EV_AUTH, p, w.len);
        ESP_LOGI(TAG, "urządzenie 0x%04x: autoryzacja (rodzaj %u) - %s", a->short_addr, a->type,
                 a->status == 0 ? "udana" : a->status == 1 ? "przekroczony czas" : "nieudana");
        break;
    }
    case EZB_NWK_SIGNAL_PERMIT_JOIN_STATUS: {
        uint8_t d = *(const uint8_t *)params;
        s_permit_left = d;
        emit_event(M2S_ZNCP_EV_PERMIT, &d, 1);
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
        coex_permit(d != 0);
#endif
#if CONFIG_M2S_ZB_JOIN_RESTART
        if (d == 0) {
            zncp_join_window_closed();
        }
#endif
        if (d) {
            ESP_LOGI(TAG, "sieć otwarta na %u s", d);
        } else {
            ESP_LOGI(TAG, "sieć zamknięta");
        }
        break;
    }
    default:
        ESP_LOGI(TAG, "sygnał stosu %s (0x%02x)", ezb_app_signal_to_string(type), (unsigned)type);
        break;
    }
    return true;
}

// ---------------- polecenia ----------------

static void net_info(m2s_wr_t *w)
{
    ezb_extpanid_t xp;
    ezb_extaddr_t ieee;
    uint8_t key[16] = {0};
    bool up = s_net_state == 2;
    ezb_nwk_get_extended_panid(&xp);
    ezb_nwk_get_extended_address(&ieee);
    if (up) {
        ezb_secur_get_network_key(key);
    }
    int children = 0;
    ezb_nwk_info_iterator_t it = NULL;
    ezb_nwk_neighbor_info_t nb;
    while (up && ezb_nwk_get_next_neighbor(&it, &nb) == EZB_ERR_NONE) {
        if (nb.relationship == EZB_NWK_RELATIONSHIP_CHILD) {
            children++;
        }
    }
    int8_t power = 0;
    ezb_nwk_get_tx_power(&power);
    m2s_wr_u8(w, M2S_ZNCP_OK);
    m2s_wr_u8(w, s_net_state);
    m2s_wr_u8(w, up ? ezb_nwk_get_current_channel() : 0);
    m2s_wr_u16(w, up ? ezb_nwk_get_panid() : 0xFFFF);
    m2s_wr_bytes(w, xp.u8, 8);
    m2s_wr_u16(w, ezb_nwk_get_short_address());
    put_ieee(w, &ieee);
    m2s_wr_bytes(w, key, 16);
    m2s_wr_u8(w, 0);  // numer klucza (stos 2.x nie udostępnia - zawsze 0 po utworzeniu)
    m2s_wr_u32(w, up ? ezb_nwk_get_frame_counter() : 0);
    m2s_wr_u8(w, ezb_nwk_get_update_id());
    m2s_wr_u8(w, (uint8_t)power);
    m2s_wr_u8(w, s_permit_left);
    m2s_wr_u8(w, (uint8_t)children);
    memset(key, 0, sizeof(key));
}

static void do_hello(const req_t *r)
{
    m2s_rd_t rd;
    m2s_rd_init(&rd, r->payload, r->len);
    uint16_t proto = m2s_rd_u16(&rd);
    uint32_t boot = m2s_rd_u32(&rd);
    uint32_t last = m2s_rd_u32(&rd);
    if (!m2s_rd_done(&rd)) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
        return;
    }
    if (proto != M2S_ZNCP_PROTO) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_VERSION);
        return;
    }
    bool resumed = false;
    uint8_t p[96];
    m2s_wr_t w;
    m2s_wr_init(&w, p, sizeof(p));
    ezb_extaddr_t ieee;
    ezb_nwk_get_extended_address(&ieee);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    uint32_t from = m2s_evq_resume_from(&s_evq, boot == s_boot_id ? last : 0, &resumed);
    link_t old = s_active;
    s_active = r->link;
#if CONFIG_M2S_C5_5G_ONLY
    if (s_active != LINK_TLS) {
        zncp_tx_set_link(false);
    }
#endif
    s_next_send = from;
    if (old != r->link && s_tx_buf[r->link]) {
        m2s_ring_clear(&s_tx[r->link]);
    }
    s_st.hellos++;
    xSemaphoreGive(s_lock);
    m2s_wr_u8(&w, M2S_ZNCP_OK);
    m2s_wr_u16(&w, M2S_ZNCP_PROTO);
    m2s_wr_u32(&w, s_boot_id);
    m2s_wr_u8(&w, resumed ? 1 : 0);
    m2s_wr_u32(&w, from);
    m2s_wr_u32(&w, now_ms32());
    m2s_wr_u8(&w, s_net_state);
    put_ieee(&w, &ieee);
    size_t vl = strlen(g_box.version);
    vl = vl > 40 ? 40 : vl;
    m2s_wr_u8(&w, (uint8_t)vl);
    m2s_wr_bytes(&w, (const uint8_t *)g_box.version, vl);
    respond(r->link, r->cmd, r->id, p, w.len);
    ESP_LOGI(TAG, "łącznik połączony (%s), zdarzenia od %lu%s", r->link == LINK_TLS ? "TLS" : "port szeregowy",
             (unsigned long)from, resumed ? " (bez luki)" : "");
}

static void do_send(const req_t *r)
{
    m2s_zncp_send_t s;
    if (!m2s_zncp_parse_send(r->payload, r->len, &s)) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
        return;
    }
    if (s_net_state != 2) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_NO_NETWORK);
        return;
    }
    ezb_apsde_data_req_t req = {
        .src_endpoint = s.src_ep,
        .dst_endpoint = s.dst_ep,
        .cluster_id = s.cluster,
        .profile_id = s.profile,
        .radius = s.radius,
        .tx_options = s.tx_options,
        .asdu_length = s.asdu_len,
        .asdu = (uint8_t *)s.asdu,
    };
    bool unicast = false;
    if (s.dst_mode == M2S_ZNCP_ADDR_GROUP) {
        req.dst_address.addr_mode = EZB_ADDR_MODE_GROUP;
        req.dst_address.u.group_addr.group = s.dst_short;
        req.dst_address.u.group_addr.bcast = 0xFFFD;  // grupa rozsyłana do urządzeń z odbiornikiem włączonym
    } else if (s.dst_mode == M2S_ZNCP_ADDR_IEEE) {
        req.dst_address.addr_mode = EZB_ADDR_MODE_EXT;
        memcpy(req.dst_address.u.extended_addr.u8, s.dst_ieee, 8);
        unicast = true;
    } else {
        req.dst_address.addr_mode = EZB_ADDR_MODE_SHORT;
        req.dst_address.u.short_addr = s.dst_short;
        unicast = s.dst_short < 0xFFF8;
    }
    pending_t *slot = NULL;
    if (unicast) {
        for (int i = 0; i < MAX_PENDING; i++) {
            if (!s_pending[i].used) {
                slot = &s_pending[i];
                break;
            }
        }
        // Potwierdzenia dwóch jednakowych nadań (np. z ACK i bez) są nie do odróżnienia i mogą się zamienić.
        if (!slot || pending_find(&s)) {
            respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_BUSY);
            return;
        }
        slot->used = true;
        slot->link = r->link;
        slot->req_id = r->id;
        slot->deadline = box_now_ms() + SEND_TIMEOUT_MS;
        slot->send = s;
        slot->send.asdu = slot->asdu;
        if (s.asdu_len) {
            memcpy(slot->asdu, s.asdu, s.asdu_len);
        }
    }
    ezb_err_t e = ezb_apsde_data_request(&req);
    s_st.aps_tx++;
    if (e != EZB_ERR_NONE) {
        s_st.aps_rejected++;
        if (slot) {
            slot->used = false;
        }
        respond_status(r->link, r->cmd, r->id, e == EZB_ERR_NO_MEM ? M2S_ZNCP_E_NO_MEM : M2S_ZNCP_E_STACK);
        return;
    }
    if (!unicast) {
        // Rozgłoszenie i grupa: stos nie czeka na nikogo - wynik od razu (potwierdzenie stosu pomijamy).
        uint8_t ok[2] = {M2S_ZNCP_OK, 0};
        respond(r->link, r->cmd, r->id, ok, 2);
    }
}

static void expire_pending(void)
{
    int64_t now = box_now_ms();
    for (int i = 0; i < MAX_PENDING; i++) {
        if (s_pending[i].used && now > s_pending[i].deadline) {
            s_st.aps_timeout++;
            respond_status(s_pending[i].link, M2S_ZNCP_SEND, s_pending[i].req_id, M2S_ZNCP_E_TIMEOUT);
            s_pending[i].used = false;
        }
    }
}

/** request_task: blokada stosu, a przy wstrzymanym stosie nic (stan się nie zmienia). */
static bool stack_enter(void)
{
    return s_pause != M2S_ZNCP_RUN || esp_zigbee_lock_acquire(pdMS_TO_TICKS(STACK_LOCK_MS));
}

static void stack_leave(void)
{
    if (s_pause == M2S_ZNCP_RUN) {
        esp_zigbee_lock_release();
    }
}

/** Po odczycie sieci i po zakończeniu jej tworzenia zadanie stosu nie zmienia już parametrów FORM. */
static bool network_settled(void)
{
    if (!stack_enter()) {
        return false;
    }
    bool ok = s_network_ready && s_net_state != 1 && s_form_state == ZNCP_FORM_NONE;
    stack_leave();
    return ok;
}

/** Najpierw sieć, potem ustawienia: po przerwie nie zostanie sieć bez zapisanego licznika ramek. */
static esp_err_t erase_network_data(void)
{
    esp_err_t e = nvs_flash_erase_partition(ZB_PARTITION);
    nvs_handle_t h;
    if (e == ESP_OK && (e = nvs_open(NVS_NS, NVS_READWRITE, &h)) == ESP_OK) {
        e = nvs_erase_all(h);  // parametry sieci, PAN ID i adres IEEE z kopii
        if (e == ESP_OK) {
            e = nvs_commit(h);
        }
        nvs_close(h);
    }
    return e;
}

static void do_form(const req_t *r)
{
    m2s_zncp_form_t f;
    if (!m2s_zncp_parse_form(r->payload, r->len, &f)) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
        return;
    }
    bool fits = m2s_zncp_fc_fits(f.frame_counter);
    memset(&f, 0, sizeof(f));
    if (!fits) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
        return;
    }
    // Restart w czasie próby po OTA przywraca poprzedni firmware, który tego wpisu nie dokończy. Przed pierwszym
    // odczytem sieci i w trakcie jej tworzenia form_finish() skasowałby nowe parametry razem ze starymi.
    if (ota_unconfirmed() || !network_settled()) {
        ESP_LOGW(TAG, "FORM odrzucone: trwa %s", ota_unconfirmed() ? "próba nowego firmware" : "uruchamianie sieci");
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_BUSY);
        return;
    }
    if (zncp_form_save(r->payload) != ESP_OK) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_STACK);
        return;
    }
    respond_status(r->link, r->cmd, r->id, M2S_ZNCP_OK);
    ESP_LOGW(TAG, "nowa sieć Zigbee na polecenie łącznika - restart i kasowanie starej");
    vTaskDelay(pdMS_TO_TICKS(300));  // odpowiedź zdąży wyjść
    esp_restart();                   // starą sieć kasuje zncp_form_boot(), potem stos tworzy nową
}

static void do_reset(const req_t *r)
{
    uint8_t mode = r->len == 1 ? r->payload[0] : 0xFF;
    if (mode > 1) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
        return;
    }
    respond_status(r->link, r->cmd, r->id, M2S_ZNCP_OK);
    vTaskDelay(pdMS_TO_TICKS(300));
    if (mode == 1) {
        ESP_LOGW(TAG, "kasowanie sieci Zigbee na polecenie łącznika");
        if (!stack_enter()) {
            ESP_LOGE(TAG, "stos Zigbee zajęty - sieci nie skasowano");
        } else if (erase_network_data() != ESP_OK) {  // blokada zostaje do restartu
            ESP_LOGE(TAG, "błąd kasowania sieci Zigbee");
        }
    }
    esp_restart();
}

static void do_keys(const req_t *r)
{
    uint8_t start = r->len == 1 ? r->payload[0] : 0;
    uint8_t p[M2S_ZNCP_MAX_PAYLOAD];
    m2s_wr_t w;
    m2s_wr_init(&w, p, sizeof(p));
    m2s_wr_u8(&w, M2S_ZNCP_OK);
    size_t count_at = w.len;
    m2s_wr_u8(&w, 0);  // liczba wpisów w tej odpowiedzi
    m2s_wr_u8(&w, 0);  // 1 = są dalsze
#if M2S_ZB_HAS_KEYS_API
    ezb_secur_device_key_pair_set_iterator_t it = {0};
    ezb_secur_device_key_pair_info_t k;
    int idx = 0, n = 0;
    bool more = false;
    while (ezb_secur_get_next_device_key_pair(&it, &k) == EZB_ERR_NONE) {
        if (idx++ < start) {
            continue;
        }
        if (n == 16) {
            more = true;
            break;
        }
        put_ieee(&w, &k.device_address);
        m2s_wr_bytes(&w, k.link_key, 16);
        m2s_wr_u32(&w, k.outgoing_frame_cntr);
        m2s_wr_u32(&w, k.incoming_frame_cntr);
        m2s_wr_u8(&w, k.key_attr);
        n++;
    }
    memset(&k, 0, sizeof(k));
#else
    int n = 0;
    bool more = false;
    (void)start;
#endif
    p[count_at] = (uint8_t)n;
    p[count_at + 1] = more;
    respond(r->link, r->cmd, r->id, p, w.len);
    memset(p, 0, sizeof(p));
}

static void do_key_set(const req_t *r)
{
#if !M2S_ZB_HAS_KEYS_API
    respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_UNKNOWN);  // ta wersja stosu nie ma zapisu kluczy
    return;
#else
    m2s_rd_t rd;
    m2s_rd_init(&rd, r->payload, r->len);
    ezb_secur_device_key_pair_info_t k = {0};
    m2s_rd_bytes(&rd, k.device_address.u8, 8);
    m2s_rd_bytes(&rd, k.link_key, 16);
    k.outgoing_frame_cntr = m2s_rd_u32(&rd);
    k.incoming_frame_cntr = m2s_rd_u32(&rd);
    k.key_attr = EZB_SECUR_DEVICE_KEY_ATTR_VERIFIED;
    k.key_type = EZB_SECUR_DEVICE_KEY_TYPE_UNIQUE;
    if (!m2s_rd_done(&rd)) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
        return;
    }
    // Potwierdź dopiero po odczycie wpisu z tablicy stosu. Nie wypisuj kluczy w dzienniku.
    bool verified = zncp_key_replace(&k);
    memset(&k, 0, sizeof(k));
    respond_status(r->link, r->cmd, r->id, verified ? M2S_ZNCP_OK : M2S_ZNCP_E_STACK);
#endif
}

static void do_neighbors(const req_t *r)
{
    uint8_t start = r->len == 1 ? r->payload[0] : 0;
    uint8_t p[M2S_ZNCP_MAX_PAYLOAD];
    m2s_wr_t w;
    m2s_wr_init(&w, p, sizeof(p));
    m2s_wr_u8(&w, M2S_ZNCP_OK);
    m2s_wr_u8(&w, 0);
    m2s_wr_u8(&w, 0);
    ezb_nwk_info_iterator_t it = NULL;
    ezb_nwk_neighbor_info_t nb;
    int idx = 0, n = 0;
    bool more = false;
    while (ezb_nwk_get_next_neighbor(&it, &nb) == EZB_ERR_NONE) {
        if (idx++ < start) {
            continue;
        }
        if (n == 40) {
            more = true;
            break;
        }
        put_ieee(&w, &nb.ieee_addr);
        m2s_wr_u16(&w, nb.short_addr);
        m2s_wr_u8(&w, nb.device_type);
        m2s_wr_u8(&w, nb.rx_on_when_idle);
        m2s_wr_u8(&w, nb.relationship);
        m2s_wr_u8(&w, nb.lqi);
        m2s_wr_u8(&w, (uint8_t)nb.rssi);
        m2s_wr_u8(&w, nb.depth);
        n++;
    }
    p[1] = (uint8_t)n;
    p[2] = more;
    respond(r->link, r->cmd, r->id, p, w.len);
}

static void do_leave_device(const req_t *r)
{
    m2s_rd_t rd;
    m2s_rd_init(&rd, r->payload, r->len);
    ezb_extaddr_t ieee;
    m2s_rd_bytes(&rd, ieee.u8, 8);
    uint16_t nwk = m2s_rd_u16(&rd);
    if (!m2s_rd_done(&rd)) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
        return;
    }
    ezb_zdo_nwk_mgmt_leave_req_t req = {0};
    req.dst_nwk_addr = nwk;
    req.field.device_addr = ieee;
    req.field.remove_children = 0;
    req.field.rejoin = 0;
    ezb_err_t e = ezb_zdo_nwk_mgmt_leave_req(&req);
#if M2S_ZB_HAS_KEYS_API
    ezb_secur_remove_device_key_pair(&ieee);
#endif
    respond_status(r->link, r->cmd, r->id, e == EZB_ERR_NONE ? M2S_ZNCP_OK : M2S_ZNCP_E_STACK);
}

static void handle_request(req_t *r)
{
    if (r->cmd == M2S_ZNCP_FORM || r->cmd == M2S_ZNCP_RESET) {
        if (xSemaphoreTake(s_network_change, 0) != pdTRUE) {
            respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_BUSY);
            return;
        }
        if (zncp_z2s_busy()) {
            respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_BUSY);
        } else {
            r->cmd == M2S_ZNCP_FORM ? do_form(r) : do_reset(r);
        }
        xSemaphoreGive(s_network_change);
        return;
    }
    if (r->cmd == M2S_ZNCP_PING) {
        bool ok = s_pause == M2S_ZNCP_RUN && esp_zigbee_lock_acquire(pdMS_TO_TICKS(STACK_LOCK_MS));
        if (ok) {
            esp_zigbee_lock_release();
        }
        uint8_t p[16];
        m2s_wr_t w;
        m2s_wr_init(&w, p, sizeof(p));
        m2s_wr_u8(&w, M2S_ZNCP_OK);
        m2s_wr_u32(&w, now_ms32());
        m2s_wr_u8(&w, ok ? 1 : 0);  // stos oddał blokadę = zadanie stosu żyje
        m2s_wr_u8(&w, s_net_state);
        m2s_wr_u32(&w, esp_get_free_heap_size());
        respond(r->link, r->cmd, r->id, p, w.len);
        return;
    }
    bool changes = r->cmd == M2S_ZNCP_SEND || r->cmd == M2S_ZNCP_PERMIT || r->cmd == M2S_ZNCP_GROUP ||
                   r->cmd == M2S_ZNCP_KEY_SET || r->cmd == M2S_ZNCP_LEAVE_DEVICE;
    if ((changes && s_pause != M2S_ZNCP_RUN) || !stack_enter()) {
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_BUSY);
        return;
    }
    switch (r->cmd) {
    case M2S_ZNCP_HELLO:
        do_hello(r);
        break;
    case M2S_ZNCP_NET_INFO: {
        uint8_t p[96];
        m2s_wr_t w;
        m2s_wr_init(&w, p, sizeof(p));
        net_info(&w);
        respond(r->link, r->cmd, r->id, p, w.len);
        memset(p, 0, sizeof(p));
        break;
    }
    case M2S_ZNCP_PERMIT: {
        if (r->len != 1) {
            respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
            break;
        }
        if (s_net_state != 2) {
            respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_NO_NETWORK);
            break;
        }
        ezb_err_t e = r->payload[0] ? ezb_bdb_open_network(r->payload[0]) : ezb_bdb_close_network();
        respond_status(r->link, r->cmd, r->id, e == EZB_ERR_NONE ? M2S_ZNCP_OK : M2S_ZNCP_E_STACK);
        break;
    }
    case M2S_ZNCP_SEND:
        do_send(r);
        break;
    case M2S_ZNCP_GROUP: {
        m2s_rd_t rd;
        m2s_rd_init(&rd, r->payload, r->len);
        uint8_t add = m2s_rd_u8(&rd);
        uint16_t group = m2s_rd_u16(&rd);
        uint8_t ep = m2s_rd_u8(&rd);
        if (!m2s_rd_done(&rd) || add > 1 || ep == 0 || ep > 240) {
            respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
            break;
        }
        if (group == 0) {
            // Stos odrzuca grupę 0 w tablicy (EZB_ERR_INV_ARG) - ramki na nią nie dojdą, więc nie udajemy, że
            // się udało. Łącznik wiąże piloty z inną grupą (0x0385).
            ESP_LOGW(TAG, "grupa 0x0000, punkt %u: stos nie przyjmuje grupy 0 - odrzucone", ep);
            respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_INVALID);
            break;
        }
        ezb_err_t e = add ? ezb_aps_group_table_add(group, ep) : ezb_aps_group_table_remove(group, ep);
        ESP_LOGI(TAG, "grupa 0x%04x, punkt %u: %s - kod 0x%x", group, ep, add ? "dodanie" : "usunięcie",
                 (unsigned)e);
        respond_status(r->link, r->cmd, r->id,
                       e == EZB_ERR_NONE || (!add && e == EZB_ERR_NOT_FOUND) ? M2S_ZNCP_OK
                       : e == EZB_ERR_NO_MEM                                ? M2S_ZNCP_E_NO_MEM
                                                                            : M2S_ZNCP_E_STACK);
        break;
    }
    case M2S_ZNCP_KEYS_GET:
        do_keys(r);
        break;
    case M2S_ZNCP_KEY_SET:
        do_key_set(r);
        break;
    case M2S_ZNCP_NEIGHBORS:
        do_neighbors(r);
        break;
    case M2S_ZNCP_LEAVE_DEVICE:
        do_leave_device(r);
        break;
    default:
        respond_status(r->link, r->cmd, r->id, M2S_ZNCP_E_UNKNOWN);
        break;
    }
    expire_pending();
    stack_leave();
}

/** Wstrzymany stos: ponowienie zapisu, a po FORM ze starszego firmware dokończenie zmiany sieci. */
static void pause_check(void)
{
    // Kasowanie sieci (zncp_erase_network) trzyma s_network_change do restartu - wtedy stos ma stać.
    if (xSemaphoreTake(s_network_change, 0) != pdTRUE) {
        return;
    }
    if (s_pause == M2S_ZNCP_PAUSE_COUNTER && reserve_fc(ezb_nwk_get_frame_counter())) {
        ESP_LOGW(TAG, "licznik ramek NWK zapisany - stos Zigbee działa dalej");
        s_pause = M2S_ZNCP_RUN;
        if (s_pause_locked) {
            s_pause_locked = false;
            esp_zigbee_lock_release();
        }
    } else if (s_pause == M2S_ZNCP_PAUSE_ADOPT && !ota_unconfirmed() && zncp_form_adopt() == ESP_OK) {
        esp_restart();
    }
    xSemaphoreGive(s_network_change);
}

/** Zadanie poleceń, po każdym poleceniu i w bezczynności - ciągły ruch nie odsuwa zapisu licznika. */
static void fc_check(void)
{
    static int64_t s_check_ms;
    if (box_now_ms() - s_check_ms < FC_CHECK_MS) {
        return;
    }
    if (s_pause != M2S_ZNCP_RUN) {
        s_check_ms = box_now_ms();
        pause_check();
        return;
    }
    if (!esp_zigbee_lock_acquire(pdMS_TO_TICKS(STACK_LOCK_MS))) {
        return;
    }
    s_check_ms = box_now_ms();
    if (s_net_state != 2) {
        esp_zigbee_lock_release();
        return;
    }
    uint32_t fc = ezb_nwk_get_frame_counter();
    if (m2s_zncp_fc_spent(s_fc_known, s_fc_saved, fc) && !reserve_fc(fc)) {
        // Blokada zostaje zajęta: stos nie nada niczego poza zapisanym zakresem.
        ESP_LOGE(TAG, "stos Zigbee wstrzymany do zapisu licznika ramek");
        s_pause_locked = true;
        s_pause = counter_pause(fc);
        return;
    }
    esp_zigbee_lock_release();
    if (m2s_zncp_fc_due(s_fc_known, s_fc_saved, fc)) {
        reserve_fc(fc);
    }
}

static void request_task(void *arg)
{
    const int64_t trial_until = box_now_ms() + 15000;
    for (;;) {
        if (z2s_checking() && (s_z2s_bad_start || box_now_ms() >= trial_until)) {
            ESP_LOGW(TAG, "sieć po imporcie Z2S nie wystartowała - restart");
            esp_restart();
        }
        req_t *r = NULL;
        if (xQueueReceive(s_req_q, &r, pdMS_TO_TICKS(1000)) == pdTRUE && r) {
            handle_request(r);
            free(r);
        } else if (stack_enter()) {
            expire_pending();
            stack_leave();
        }
        fc_check();
    }
}

/** Ramka od łącznika (z dowolnego łącza) - do kolejki poleceń. */
static void on_frame(link_t link, const m2s_zncp_frame_t *f)
{
    if (f->type != M2S_ZNCP_REQ) {
        return;
    }
    req_t *r = malloc(sizeof(req_t) + f->len);
    if (!r) {
        respond_status(link, f->cmd, f->id, M2S_ZNCP_E_NO_MEM);
        return;
    }
    r->link = link;
    r->cmd = f->cmd;
    r->id = f->id;
    r->len = f->len;
    memcpy(r->payload, f->payload, f->len);
    if (xQueueSend(s_req_q, &r, 0) != pdTRUE) {
        free(r);
        respond_status(link, f->cmd, f->id, M2S_ZNCP_E_BUSY);
    }
}

// ---------------- łącze szeregowe (wołane z zadania konsoli, serial.c) ----------------

static uint8_t s_sbuf[M2S_ZNCP_MAX_FRAME];
static size_t s_slen, s_sneed;
static m2s_zncp_dec_t s_sdec;

bool zncp_serial_byte(uint8_t b, bool at_line_start)
{
    if (s_slen == 0) {
        if (b != M2S_ZNCP_SYNC0 || !at_line_start || !s_req_q || s_stack_disabled) {
            return false;
        }
        s_sbuf[s_slen++] = b;
        return true;
    }
    s_sbuf[s_slen++] = b;
    if (s_slen == 2 && b != M2S_ZNCP_SYNC1) {
        s_slen = 0;
        return true;
    }
    if (s_slen == 4) {
        size_t body = (size_t)s_sbuf[2] | ((size_t)s_sbuf[3] << 8);
        if (body < M2S_ZNCP_HDR || body > M2S_ZNCP_MAX_BODY) {
            s_slen = 0;
            return true;
        }
        s_sneed = body + M2S_ZNCP_OVERHEAD;
    }
    if (s_slen >= 4 && s_slen == s_sneed) {
        m2s_zncp_dec_init(&s_sdec);
        m2s_zncp_frame_t f;
        size_t used = 0;
        if (m2s_zncp_dec_feed(&s_sdec, s_sbuf, s_slen, &used, &f)) {
            on_frame(LINK_SERIAL, &f);
        } else {
            xSemaphoreTake(s_lock, portMAX_DELAY);
            s_st.bad_frames++;
            xSemaphoreGive(s_lock);
        }
        s_slen = 0;
    }
    return true;
}

void zncp_serial_reset(void)
{
    s_slen = 0;
}

// ---------------- TLS ----------------

static int rng(void *ctx, unsigned char *out, size_t len)
{
    (void)ctx;
    esp_fill_random(out, len);
    return 0;
}

static int bio_send(void *ctx, const unsigned char *buf, size_t len)
{
    int r = send(*(int *)ctx, buf, len, 0);
    if (r < 0) {
        return (errno == EAGAIN || errno == EWOULDBLOCK) ? MBEDTLS_ERR_SSL_WANT_WRITE : MBEDTLS_ERR_NET_SEND_FAILED;
    }
    return r;
}

static int bio_recv(void *ctx, unsigned char *buf, size_t len)
{
    int r = recv(*(int *)ctx, buf, len, 0);
    if (r < 0) {
        return (errno == EAGAIN || errno == EWOULDBLOCK) ? MBEDTLS_ERR_SSL_WANT_READ : MBEDTLS_ERR_NET_RECV_FAILED;
    }
    return r;
}

static bool tls_setup(void)
{
    size_t clen = 0, klen = 0;
    const uint8_t *cder = tls_cert_der(&clen);
    const uint8_t *kder = tls_key_der(&klen);
    mbedtls_ssl_config_init(&s_conf);
    mbedtls_x509_crt_init(&s_cert);
    mbedtls_pk_init(&s_key);
    if (mbedtls_x509_crt_parse_der(&s_cert, cder, clen) != 0 ||
        mbedtls_pk_parse_key(&s_key, kder, klen, NULL, 0, rng, NULL) != 0 ||
        mbedtls_ssl_config_defaults(&s_conf, MBEDTLS_SSL_IS_SERVER, MBEDTLS_SSL_TRANSPORT_STREAM,
                                    MBEDTLS_SSL_PRESET_DEFAULT) != 0) {
        return false;
    }
    mbedtls_ssl_conf_rng(&s_conf, rng, NULL);
    mbedtls_ssl_conf_min_tls_version(&s_conf, MBEDTLS_SSL_VERSION_TLS1_2);
    mbedtls_ssl_conf_authmode(&s_conf, MBEDTLS_SSL_VERIFY_NONE);  // klient uwierzytelnia się tokenem
    return mbedtls_ssl_conf_own_cert(&s_conf, &s_cert, &s_key) == 0;
}

static void session_free(session_t *s, bool notify)
{
    if (!s) {
        return;
    }
    if (notify) {
        mbedtls_ssl_close_notify(&s->ssl);
    }
    mbedtls_ssl_free(&s->ssl);
    if (s->fd >= 0) {
        shutdown(s->fd, SHUT_RDWR);
        close(s->fd);
    }
    free(s);
}

static bool write_all(session_t *s, const char *txt)
{
    size_t len = strlen(txt), done = 0;
    int64_t deadline = box_now_ms() + 5000;
    while (done < len) {
        int r = mbedtls_ssl_write(&s->ssl, (const unsigned char *)txt + done, len - done);
        if (r > 0) {
            done += (size_t)r;
        } else if ((r != MBEDTLS_ERR_SSL_WANT_WRITE && r != MBEDTLS_ERR_SSL_WANT_READ) || box_now_ms() > deadline) {
            return false;
        }
    }
    return true;
}

static session_t *accept_session(int fd)
{
    session_t *s = calloc(1, sizeof(*s));
    if (!s) {
        close(fd);
        return NULL;
    }
    s->fd = fd;
    struct sockaddr_storage ss;
    socklen_t sl = sizeof(ss);
    if (getpeername(fd, (struct sockaddr *)&ss, &sl) == 0 && ss.ss_family == AF_INET) {
        inet_ntoa_r(((struct sockaddr_in *)&ss)->sin_addr, s->peer, sizeof(s->peer));
    }
    mbedtls_ssl_init(&s->ssl);
    struct timeval tv = {.tv_sec = 1};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    struct timeval stv = {.tv_sec = 5};
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &stv, sizeof(stv));
    int one = 1, idle = KEEPALIVE_IDLE_S, intvl = KEEPALIVE_INTVL_S, cnt = KEEPALIVE_COUNT;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));
    setsockopt(fd, IPPROTO_TCP, TCP_KEEPIDLE, &idle, sizeof(idle));
    setsockopt(fd, IPPROTO_TCP, TCP_KEEPINTVL, &intvl, sizeof(intvl));
    setsockopt(fd, IPPROTO_TCP, TCP_KEEPCNT, &cnt, sizeof(cnt));

    const char *why = NULL;
    int64_t deadline = box_now_ms() + HANDSHAKE_MS;
    if (mbedtls_ssl_setup(&s->ssl, &s_conf) != 0) {
        why = "brak pamięci na sesję TLS";
        goto fail;
    }
    mbedtls_ssl_set_bio(&s->ssl, &s->fd, bio_send, bio_recv, NULL);
    int r;
    while ((r = mbedtls_ssl_handshake(&s->ssl)) != 0) {
        if ((r != MBEDTLS_ERR_SSL_WANT_READ && r != MBEDTLS_ERR_SSL_WANT_WRITE) || box_now_ms() > deadline) {
            why = "uzgodnienie TLS nieudane";
            goto fail;
        }
    }
    // Pierwsza linia czytana po jednym bajcie - nic za nią nie może zginąć (ramki idą dopiero po „OK”).
    char line[M2S_SPINEL_HELLO_MAX + 1];
    size_t got = 0, line_len = 0;
    char token[M2S_SPINEL_TOKEN_LEN + 1];
    m2s_hello_result_t h = M2S_HELLO_INCOMPLETE;
    while (h == M2S_HELLO_INCOMPLETE) {
        if (box_now_ms() > deadline) {
            why = "brak pierwszej linii w czasie";
            goto fail;
        }
        r = mbedtls_ssl_read(&s->ssl, (unsigned char *)line + got, 1);
        if (r == MBEDTLS_ERR_SSL_WANT_READ || r == MBEDTLS_ERR_SSL_WANT_WRITE) {
            continue;
        }
        if (r <= 0) {
            why = "klient rozłączył się przed pierwszą linią";
            goto fail;
        }
        got += (size_t)r;
        h = m2s_hello_parse(M2S_ZNCP_HELLO_PREFIX, line, got, token, &line_len);
    }
    memset(line, 0, sizeof(line));
    if (h != M2S_HELLO_OK) {
        write_all(s, "ERR bad_request\n");
        why = "zła pierwsza linia";
        goto fail;
    }
    char hdr[8 + M2S_SPINEL_TOKEN_LEN + 1];
    snprintf(hdr, sizeof(hdr), "Bearer %s", token);
    memset(token, 0, sizeof(token));
    m2s_auth_result_t a = auth_check_header(hdr);
    memset(hdr, 0, sizeof(hdr));
    if (a != M2S_AUTH_OK && a != M2S_AUTH_OK_COMMIT) {
        write_all(s, a == M2S_AUTH_UNCLAIMED ? "ERR unclaimed\n"
                     : a == M2S_AUTH_STORAGE_FAILED ? "ERR storage_failed\n" : "ERR unauthorized\n");
        why = "zły token";
        goto fail;
    }
    char ok[64];
    snprintf(ok, sizeof(ok), "OK %s\n", g_box.version);
    if (!write_all(s, ok)) {
        why = "nie udało się odpowiedzieć";
        goto fail;
    }
    int fl = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, fl | O_NONBLOCK);
    return s;

fail:
    ESP_LOGW(TAG, "połączenie z %s odrzucone: %s", s->peer[0] ? s->peer : "?", why);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_st.rejected++;
    xSemaphoreGive(s_lock);
    session_free(s, false);
    vTaskDelay(pdMS_TO_TICKS(FAIL_PAUSE_MS));
    return NULL;
}

static void listener_task(void *arg)
{
    int ls = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    int one = 1;
    setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons(CONFIG_M2S_ZNCP_PORT),
                               .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (ls < 0 || bind(ls, (struct sockaddr *)&addr, sizeof(addr)) != 0 || listen(ls, 2) != 0) {
        ESP_LOGE(TAG, "gniazdo protokołu na porcie %d nie działa (errno %d)", CONFIG_M2S_ZNCP_PORT, errno);
        vTaskDelete(NULL);
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_st.listening = true;
    xSemaphoreGive(s_lock);
    ESP_LOGI(TAG, "protokół M2S-ZNCP przez TLS na porcie %d", CONFIG_M2S_ZNCP_PORT);
    for (;;) {
        int fd = accept(ls, NULL, NULL);
        if (fd < 0) {
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        session_t *s = accept_session(fd);
        if (!s) {
            continue;
        }
        xSemaphoreTake(s_lock, portMAX_DELAY);
        session_t *old = s_new_session;
        s_new_session = s;
        xSemaphoreGive(s_lock);
        session_free(old, false);
        wake_pump();
    }
}

// ---------------- pompa: wysyłka na łącza i odbiór z TLS ----------------

/** Przenosi zdarzenia z kolejki do bufora aktywnego łącza (ile się zmieści). Pod s_lock. */
static void move_events_locked(void)
{
    if (s_active == LINK_NONE || !s_tx_buf[s_active]) {
        return;
    }
    static uint8_t frame[M2S_ZNCP_MAX_FRAME];
    while (s_next_send < s_evq.next) {
        if (s_evq.count == 0 || s_next_send < s_evq.oldest) {
            s_st.events_lost += (s_evq.count ? s_evq.oldest : s_evq.next) - s_next_send;
            s_next_send = s_evq.count ? s_evq.oldest : s_evq.next;  // luka - łącznik zobaczy przeskok numeru
            continue;
        }
        size_t n = m2s_evq_get(&s_evq, s_next_send, frame, sizeof(frame));
        if (n == 0 || n == (size_t)-1) {
            s_next_send++;
            continue;
        }
        if (m2s_ring_free(&s_tx[s_active]) < n) {
            break;
        }
        m2s_ring_put(&s_tx[s_active], frame, n);
        s_next_send++;
    }
}

/** Kopiuje z bufora jedną całą ramkę (długość z nagłówka). 0 = brak całej ramki. Pod s_lock. */
static size_t ring_take_frame(m2s_ring_t *r, uint8_t *out, size_t cap)
{
    if (r->len < 4) {
        return 0;
    }
    uint8_t hdr[4];
    for (int i = 0; i < 4; i++) {
        hdr[i] = r->buf[(r->head + i) % r->cap];
    }
    size_t total = ((size_t)hdr[2] | ((size_t)hdr[3] << 8)) + M2S_ZNCP_OVERHEAD;
    if (total > cap || r->len < total) {
        return 0;
    }
    for (size_t i = 0; i < total; i++) {
        out[i] = r->buf[(r->head + i) % r->cap];
    }
    m2s_ring_consume(r, total);
    return total;
}

static void drain_serial(void)
{
    static uint8_t frame[M2S_ZNCP_MAX_FRAME];
    for (;;) {
        xSemaphoreTake(s_lock, portMAX_DELAY);
        if (s_active == LINK_SERIAL) {
            move_events_locked();
        }
        size_t n = ring_take_frame(&s_tx[LINK_SERIAL], frame, sizeof(frame));
        xSemaphoreGive(s_lock);
        if (!n) {
            return;
        }
        serial_write_raw(frame, n);  // całość jednym wywołaniem - dziennik nie wejdzie w środek ramki
    }
}

static void session_end(session_t *s, const char *why)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_st.connected = false;
    s_st.last_end = why;
    if (s_active == LINK_TLS) {
        s_active = LINK_NONE;  // zdarzenia czekają w kolejce do następnego HELLO
    }
    m2s_ring_clear(&s_tx[LINK_TLS]);
#if CONFIG_M2S_C5_5G_ONLY && CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    zncp_tx_set_link(false);
#endif
    xSemaphoreGive(s_lock);
    ESP_LOGW(TAG, "łącznik %s: %s (sieć Zigbee działa dalej)", s->peer, why);
    session_free(s, true);
}

static void pump_task(void *arg)
{
    session_t *s = NULL;
#if CONFIG_M2S_C5_5G_ONLY && CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    int64_t next_check_ms = 0;
#endif
    bool want_write = false;
    m2s_zncp_dec_t *dec = calloc(1, sizeof(m2s_zncp_dec_t));
    uint8_t *buf = malloc(1024);
    ESP_ERROR_CHECK(dec && buf ? ESP_OK : ESP_ERR_NO_MEM);
    for (;;) {
        xSemaphoreTake(s_lock, portMAX_DELAY);
        session_t *next = s_new_session;
        s_new_session = NULL;
        bool drop = s_drop_request;
        const char *drop_why = s_drop_why;
        s_drop_request = false;
        xSemaphoreGive(s_lock);
        if (s && (next || drop)) {
            session_end(s, next ? "zastąpiony przez nowego klienta" : drop_why);
            s = NULL;
        }
        if (next) {
            s = next;
            want_write = false;
            m2s_zncp_dec_init(dec);
            xSemaphoreTake(s_lock, portMAX_DELAY);
            m2s_ring_clear(&s_tx[LINK_TLS]);
            s_st.connected = true;
            s_st.sessions++;
            strlcpy(s_st.peer, s->peer, sizeof(s_st.peer));
            s_since_ms = box_now_ms();
            xSemaphoreGive(s_lock);
            ESP_LOGI(TAG, "klient %s połączony", s->peer);
        }

#if CONFIG_M2S_C5_5G_ONLY && CONFIG_ESP_COEX_SW_COEXIST_ENABLE
        // Dopuszczenie na przyszłe TX, bez podnoszenia priorytetu nasłuchu.
        // Po dwóch pominiętych PING wyłącz je nawet przy otwartym gnieździe.
        int64_t now = box_now_ms();
        if (s && now >= next_check_ms) {
            next_check_ms = now + 1000;
            int channel = wifi_channel();
            xSemaphoreTake(s_lock, portMAX_DELAY);
            portENTER_CRITICAL(&s_coex_mux);
            zncp_tx_set_link(wifi_is_connected() && m2s_zncp_medium_allowed(now - s_since_ms,
                s->last_ping_ms ? now - s->last_ping_ms : -1, s_active == LINK_TLS, channel));
            portEXIT_CRITICAL(&s_coex_mux);
            xSemaphoreGive(s_lock);
        }
#endif
        drain_serial();

        fd_set rd, wr;
        FD_ZERO(&rd);
        FD_ZERO(&wr);
        FD_SET(s_efd, &rd);
        int maxfd = s_efd;
        struct timeval tv = {.tv_sec = 1};
        if (s) {
            FD_SET(s->fd, &rd);
            if (want_write) {
                FD_SET(s->fd, &wr);
            }
            maxfd = s->fd > maxfd ? s->fd : maxfd;
            if (mbedtls_ssl_get_bytes_avail(&s->ssl) > 0) {
                tv.tv_sec = 0;
            }
        }
        if (select(maxfd + 1, &rd, &wr, NULL, &tv) < 0) {
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }
        if (FD_ISSET(s_efd, &rd)) {
            uint64_t v;
            (void)read(s_efd, &v, sizeof(v));
        }
        drain_serial();
        if (!s) {
            continue;
        }

        for (;;) {
            int r = mbedtls_ssl_read(&s->ssl, buf, 1024);
            if (r > 0) {
                size_t off = 0;
                while (off < (size_t)r) {
                    size_t used = 0;
                    m2s_zncp_frame_t f;
                    bool got = m2s_zncp_dec_feed(dec, buf + off, (size_t)r - off, &used, &f);
                    off += used;
                    if (got) {
#if CONFIG_M2S_C5_5G_ONLY && CONFIG_ESP_COEX_SW_COEXIST_ENABLE
                        if (f.type == M2S_ZNCP_REQ && f.cmd == M2S_ZNCP_PING && f.len == 0) {
                            s->last_ping_ms = box_now_ms();
                        }
#endif
                        on_frame(LINK_TLS, &f);
                    }
                }
                if (dec->bad_frames) {
                    session_end(s, "uszkodzona ramka od klienta");
                    s = NULL;
                    break;
                }
                continue;
            }
            if (r == MBEDTLS_ERR_SSL_WANT_READ || r == MBEDTLS_ERR_SSL_WANT_WRITE) {
                break;
            }
            session_end(s, r == 0 || r == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY ? "rozłączony" : "błąd odbioru");
            s = NULL;
            break;
        }
        if (!s) {
            continue;
        }
        want_write = false;
        for (;;) {
            const uint8_t *p = NULL;
            xSemaphoreTake(s_lock, portMAX_DELAY);
            if (s_active == LINK_TLS) {
                move_events_locked();
            }
            size_t n = m2s_ring_peek(&s_tx[LINK_TLS], &p);
            xSemaphoreGive(s_lock);
            if (n == 0) {
                break;
            }
            if (s->pend_len) {
                n = s->pend_len;
            } else if (n > 1024) {
                n = 1024;
            }
            int r = mbedtls_ssl_write(&s->ssl, p, n);
            if (r > 0) {
                s->pend_len = 0;
                xSemaphoreTake(s_lock, portMAX_DELAY);
                m2s_ring_consume(&s_tx[LINK_TLS], (size_t)r);
                xSemaphoreGive(s_lock);
                continue;
            }
            if (r == MBEDTLS_ERR_SSL_WANT_WRITE || r == MBEDTLS_ERR_SSL_WANT_READ) {
                s->pend_len = n;
                want_write = true;
                break;
            }
            session_end(s, "błąd wysyłki");
            s = NULL;
            break;
        }
    }
}

// ---------------- start stosu ----------------

static esp_err_t optional(esp_err_t e, bool *found)
{
    *found = e == ESP_OK;
    return e == ESP_ERR_NVS_NOT_FOUND ? ESP_OK : e;
}

/** Zmiana sieci w toku i ustawienia obecnej. Błąd odczytu to nie brak wpisu: bez licznika nie wolno nadawać. */
static esp_err_t load_network_params(void)
{
    esp_err_t e = zncp_form_boot(&s_form, &s_form_state);
    nvs_handle_t h;
    if (e != ESP_OK || (e = nvs_open(NVS_NS, NVS_READWRITE, &h)) != ESP_OK) {
        return e;
    }
    e = optional(nvs_get_u16(h, "pan", &s_pan), &s_pan_fixed);
    s_pan_fixed = s_pan_fixed && s_pan != 0xFFFF;
    if (e == ESP_OK) {
        e = optional(nvs_get_u32(h, "fc", &s_fc_saved), &s_fc_known);
    }
    if (e == ESP_OK) {
        size_t len = 8;
        e = optional(nvs_get_blob(h, "ieee", s_ieee.u8, &len), &s_ieee_fixed);
        s_ieee_fixed = s_ieee_fixed && len == 8;
    }
    nvs_close(h);
    return e;
}

static void register_endpoint(void)
{
    // Punkt końcowy koordynatora dla stosu: po nim stos odpowiada na zapytania ZDO o koordynatora
    // (Active_EP, Simple_Desc, Match_Desc). Ramek ZCL do niego stos nie obsługuje - idą do łącznika.
    ezb_af_device_desc_t dev = ezb_af_create_device_desc();
    ezb_zha_custom_gateway_config_t cfg = EZB_ZHA_CUSTOM_GATEWAY_CONFIG();
    ezb_af_ep_desc_t ep = ezb_zha_create_custom_gateway(COORD_EP, &cfg);
    ESP_ERROR_CHECK(ezb_af_device_add_endpoint_desc(dev, ep));
    ESP_ERROR_CHECK(ezb_af_device_desc_register(dev));
}


static void stack_task(void *arg)
{
    esp_zigbee_config_t cfg = {
        .device_config = {.device_type = EZB_NWK_DEVICE_TYPE_COORDINATOR,
                          .install_code_policy = false,
                          .zczr_config = {.max_children = MAX_CHILDREN}},
        .platform_config = {.storage_partition_name = ZB_PARTITION,
                            .radio_config = {.radio_mode = ESP_ZIGBEE_RADIO_MODE_NATIVE}},
    };
    ESP_ERROR_CHECK(esp_zigbee_init(&cfg));
    ezb_mem_config_t mem = {
        .address_table_size = 128,
        .neighbor_table_size = 64,
        .aps_key_pair_set_size = 128,
#if M2S_ZB_HAS_KEYS_API
        .aps_group_table_size = 32,
#endif
    };
    if (ezb_config_memory(&mem) != EZB_ERR_NONE) {
        ESP_LOGW(TAG, "ustawienie rozmiarów tablic stosu nieudane - domyślne");
    }
    if (s_ieee_fixed && s_form_state != ZNCP_FORM_PROBE) {
        ezb_set_extended_address(&s_ieee);  // adres koordynatora z kopii sieci (zamiast fabrycznego)
    }
    ezb_aps_secur_enable_distributed_security(false);
    // Bez wymaganej wymiany klucza łącza z centrum zaufania (TCLK, R21): starsze urządzenia (np. pilot IKEA
    // E1743) jej nie robią - stos czekał na nią, po upływie czasu usuwał urządzenie, a ono dołączało od nowa
    // pod nowym adresem. Tak samo jak koordynatory Z-Stack i EmberZNet z zigpy (urządzenia R21 i tak ją robią).
    if (ezb_secur_set_tclk_exchange_required(false) != EZB_ERR_NONE) {
        ESP_LOGW(TAG, "wyłączenie wymaganej wymiany klucza TCLK nieudane");
    }
    if (s_form_state == ZNCP_FORM_READY) {
        ezb_bdb_set_primary_channel_set(1UL << s_form.channel);
        ezb_bdb_set_secondary_channel_set(0);
        ezb_extpanid_t xp;
        memcpy(xp.u8, s_form.ext_pan, 8);
        ezb_aps_set_use_extended_panid(&xp);
        ezb_nwk_set_panid(s_form.pan_id);
        ezb_secur_set_network_key(s_form.key);
    }
    ezb_app_signal_add_handler(app_signal);
    register_endpoint();
    ezb_apsde_data_indication_handler_register(aps_indication);
    ezb_apsde_data_confirm_handler_register(aps_confirm);
    ESP_ERROR_CHECK(esp_zigbee_start(false));
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    // Koegzystencja 802.15.4 z Wi-Fi na jednym układzie - zmierzone na ESP32-C5 z koordynatorem (2026-12-18):
    // ze średnim priorytetem nadawania i odbioru ramki (jak w pudełku zigbee-rcp) Wi-Fi nie łączy się wcale
    // (powód 2 - auth expire, potem 201), a włączony po połączeniu daje 8% utraconych pingów (średnio 122 ms);
    // z niskim (domyślnym w ESP-IDF) Wi-Fi łączy się od razu, 0 utraconych z 120, średnio 64 ms. Stos Zigbee
    // na układzie sam ponawia nadanie (CSMA i potwierdzenia MAC), więc niski priorytet zostaje.
    esp_coex_wifi_i154_enable();
    esp_ieee802154_set_coex_config(COEX_DEFAULT);
#if CONFIG_IDF_TARGET_ESP32C6 || CONFIG_M2S_C5_5G_ONLY
    // Na XIAO C6 i C5 z Wi-Fi 5 GHz skanowanie przy FORM potrafi utknąć podczas startu Wi-Fi. Daj radiu
    // 5 s pierwszeństwa tylko przy tworzeniu sieci i tylko z działającym zegarem powrotu.
    if (s_form_state == ZNCP_FORM_READY) {
        if (timer_start(s_override_timer, 5)) {
            portENTER_CRITICAL(&s_coex_mux);
            s_override_cfg = (esp_ieee802154_coex_config_t){
                .idle = IEEE802154_HIGH, .txrx = IEEE802154_HIGH, .txrx_at = IEEE802154_HIGH};
            s_override = true;
            portEXIT_CRITICAL(&s_coex_mux);
            coex_update("tworzenie sieci, do 5 s");
        }
    }
#endif
#endif
    esp_zigbee_launch_mainloop();
    ESP_LOGE(TAG, "pętla stosu Zigbee zakończona - restart");
    esp_restart();
}

void zncp_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    s_network_change = xSemaphoreCreateMutex();
    s_req_q = xQueueCreate(REQ_QUEUE_LEN, sizeof(req_t *));
    s_boot_id = esp_random() | 1;
    // Kolejka zdarzeń: w PSRAM, jeśli jest (ESP32-C5 z PSRAM - 64 KB), inaczej 16 KB w SRAM.
    s_evq_size = 65536;
    s_evq_buf = heap_caps_malloc(s_evq_size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_evq_buf) {
        s_evq_size = 16384;
        s_evq_buf = malloc(s_evq_size);
    }
    ESP_ERROR_CHECK(s_lock && s_network_change && s_req_q && s_evq_buf ? ESP_OK : ESP_ERR_NO_MEM);
    m2s_evq_init(&s_evq, s_evq_buf, s_evq_size);
    for (int l = LINK_SERIAL; l <= LINK_TLS; l++) {
        s_tx_buf[l] = malloc(TX_RING_SIZE);
        ESP_ERROR_CHECK(s_tx_buf[l] ? ESP_OK : ESP_ERR_NO_MEM);
        m2s_ring_init(&s_tx[l], s_tx_buf[l], TX_RING_SIZE);
    }
    s_st.last_end = "";
    s_st.event_buffer = (uint32_t)s_evq_size;

    esp_err_t e = z2s_boot();
    if (e != ESP_OK) {
        // Dziennik pozostaje do następnej próby przy restarcie. Nie pozwalamy uruchomić
        // stosu z częściowo zmienioną siecią ani otworzyć portu protokołu.
        ESP_LOGE(TAG, "nie można zakończyć importu Z2S: %s", esp_err_to_name(e));
        s_stack_disabled = true;
        return;
    }
    for (int i = 0; i < NVS_TRIES; i++) {
        if (i) {
            vTaskDelay(pdMS_TO_TICKS(200));
        }
        if ((e = load_network_params()) == ESP_OK) {
            break;
        }
    }
    if (e != ESP_OK) {
        // Wpisy zostają w NVS, kolejny start próbuje od nowa. Stara sieć z ustawieniami nowej nie może ruszyć.
        ESP_LOGE(TAG, "nieczytelne ustawienia albo niedokończona zmiana sieci Zigbee: %s - Zigbee wyłączone. Jeśli "
                 "restart nie pomoże: `unclaim yes`, potem przejęcie i sieć z kopii", esp_err_to_name(e));
        s_stack_disabled = true;
        return;
    }
    e = nvs_flash_init_partition(ZB_PARTITION);
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_LOGW(TAG, "pamięć stosu Zigbee w nieznanym formacie - kasowanie");
        nvs_flash_erase_partition(ZB_PARTITION);
        e = nvs_flash_init_partition(ZB_PARTITION);
    }
    ESP_ERROR_CHECK(e);
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    coex_init();
#endif
    if (z2s_checking()) {
        s_net_state = 1;
    }

    s_efd = eventfd(0, 0);
    ESP_ERROR_CHECK(s_efd >= 0 ? ESP_OK : ESP_FAIL);
    xTaskCreate(stack_task, "m2s_zb_stack", 8192, NULL, 5, NULL);
    xTaskCreate(request_task, "m2s_zncp_req", 6144, NULL, 5, NULL);
    xTaskCreate(pump_task, "m2s_zncp_pump", 6144, NULL, 6, NULL);
    if (!tls_cert_ready() || !tls_setup()) {
        ESP_LOGE(TAG, "brak certyfikatu TLS - protokół tylko przez port szeregowy (szczegóły: `status`)");
        return;
    }
    xTaskCreate(listener_task, "m2s_zncp_tls", 9216, NULL, 4, NULL);
}

void zncp_get_status(zncp_status_t *out)
{
    if (!s_lock) {
        memset(out, 0, sizeof(*out));
        out->last_end = "";
        out->link = "";
        out->paused = "";
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *out = s_st;
#if CONFIG_M2S_C5_5G_ONLY && CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    // Pomiędzy odczytami liczników nie może wejść kolejna ramka lub przerwanie.
    portENTER_CRITICAL(&s_coex_mux);
    out->coex = zncp_tx_status();
    portEXIT_CRITICAL(&s_coex_mux);
#endif
    out->connected_s = s_st.connected ? (box_now_ms() - s_since_ms) / 1000 : 0;
    out->link = s_active == LINK_TLS ? "tls" : s_active == LINK_SERIAL ? "serial" : "";
    out->event_next = s_evq.next;
    out->events_dropped = s_evq.dropped;
    xSemaphoreGive(s_lock);
    static const char *const PAUSED[] = {"", "storage", "frame_counter", "frame_counter_end", "form_finish",
                                         "form_conflict"};
    out->paused = PAUSED[s_stack_disabled ? M2S_ZNCP_DISABLED : s_pause];
    out->net_state = s_net_state;
    out->permit_left = s_permit_left;
}

bool zncp_get_network(zncp_network_t *n)
{
    memset(n, 0, sizeof(*n));
    n->state = s_net_state;
    if (s_stack_disabled || s_pause != M2S_ZNCP_RUN || !esp_zigbee_lock_acquire(pdMS_TO_TICKS(STACK_LOCK_MS))) {
        return false;
    }
    if (s_net_state == 2) {
        ezb_extpanid_t xp;
        ezb_nwk_get_extended_panid(&xp);
        n->channel = ezb_nwk_get_current_channel();
        n->pan_id = ezb_nwk_get_panid();
        snprintf(n->ext_pan, sizeof(n->ext_pan), "%016llx", (unsigned long long)xp.u64);
        ezb_nwk_info_iterator_t it = NULL;
        ezb_nwk_neighbor_info_t nb;
        while (ezb_nwk_get_next_neighbor(&it, &nb) == EZB_ERR_NONE) {
            n->neighbors++;
            if (nb.relationship == EZB_NWK_RELATIONSHIP_CHILD) {
                n->children++;
            }
        }
    }
    esp_zigbee_lock_release();
    return true;
}

bool zncp_ota_ok(void)
{
    return m2s_zncp_ota_ok(s_stack_disabled ? M2S_ZNCP_DISABLED : s_pause);
}

bool zncp_lock_probe(int timeout_ms)
{
    if (s_stack_disabled || s_pause != M2S_ZNCP_RUN) {
        return true;  // API i konsola działają, stos celowo stoi po błędzie pamięci - restart nic nie da
    }
    if (!esp_zigbee_lock_acquire(pdMS_TO_TICKS(timeout_ms))) {
        return false;
    }
    esp_zigbee_lock_release();
    return true;
}

void zncp_drop_session(const char *why)
{
    if (!s_lock) {
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_drop_request = true;
    s_drop_why = why;
    xSemaphoreGive(s_lock);
    wake_pump();
}

esp_err_t zncp_erase_network(void)
{
    if (xSemaphoreTake(s_network_change, 0) != pdTRUE) {
        return ESP_ERR_INVALID_STATE;
    }
    // Wyłączony albo wstrzymany stos nie pisze do pamięci. Wznawia go tylko pause_check() pod s_network_change.
    bool idle = s_stack_disabled || s_pause != M2S_ZNCP_RUN;
    if (zncp_z2s_busy() || (!idle && !esp_zigbee_lock_acquire(pdMS_TO_TICKS(STACK_LOCK_MS)))) {
        xSemaphoreGive(s_network_change);
        return ESP_ERR_TIMEOUT;
    }
    // Zwolnienie pudełka: sieć z kluczem znika (jak sieć Thread w pudełku thread-br).
    zncp_drop_session("pudełko zwolnione");
    // Blokada zostaje zajęta - stos nie zapisze nic w trakcie kasowania; wołający restartuje.
    esp_err_t e = erase_network_data();
    if (e != ESP_OK) {
        if (!idle) {
            esp_zigbee_lock_release();
        }
        xSemaphoreGive(s_network_change);
    }
    return e;
}

esp_err_t zncp_stage_z2s(uint32_t id, bool replace, const uint8_t ieee[8], const uint8_t *image)
{
    if (s_stack_disabled || xSemaphoreTake(s_network_change, 0) != pdTRUE) {
        return ESP_ERR_TIMEOUT;
    }
    esp_err_t e = ESP_ERR_TIMEOUT;
    if (!zncp_z2s_busy() && esp_zigbee_lock_acquire(pdMS_TO_TICKS(STACK_LOCK_MS))) {
        if (s_network_ready && s_net_state != 1) {
            e = s_net_state == 2 && !replace ? ESP_ERR_INVALID_STATE : z2s_stage(id, ieee, image);
        }
        esp_zigbee_lock_release();
    }
    xSemaphoreGive(s_network_change);
    return e;
}

bool zncp_set_coex(int idle, int txrx, int txrx_at)
{
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    if (idle < IEEE802154_HIGH || idle > IEEE802154_IDLE || txrx < IEEE802154_HIGH || txrx > IEEE802154_IDLE ||
        txrx_at < IEEE802154_HIGH || txrx_at > IEEE802154_IDLE) {
        return false;
    }
    esp_ieee802154_coex_config_t c = {.idle = idle, .txrx = txrx, .txrx_at = txrx_at};
    bool wanted = !(c.idle == COEX_DEFAULT.idle && c.txrx == COEX_DEFAULT.txrx && c.txrx_at == COEX_DEFAULT.txrx_at);
    bool on = false;
    if (wanted) {
        on = timer_start(s_override_timer, COEX_OVERRIDE_SEC);
    } else if (s_override_timer) {
        esp_timer_stop(s_override_timer);
    }
    portENTER_CRITICAL(&s_coex_mux);
    s_override = on;
    s_override_cfg = c;
    portEXIT_CRITICAL(&s_coex_mux);
    coex_update(on ? "ręcznie, wraca samo po 120 s albo po utracie Wi-Fi" : "ręcznie");
    return on == wanted;
#else
    return false;
#endif
}
