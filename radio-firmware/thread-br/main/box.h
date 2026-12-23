// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Wspólne deklaracje modułów firmware pudełka radiowego.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_netif.h"
#include "esp_wifi_types.h"
#include "m2s_claim.h"

#include "sdkconfig.h"
#if CONFIG_M2S_C5_5G_ONLY
#include "zncp_tx.h"
#endif

#define M2S_API_VERSION 2
#if CONFIG_M2S_BOX_ZIGBEE_RCP
// Pudełko Zigbee: samo radio 802.15.4 (OpenThread RCP), strumień Spinel przez TLS do serwera (rcp.c).
#define M2S_KIND "zigbee-rcp"
#define M2S_FW_NAME "Matter2Supla Zigbee RCP"
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
// Pudełko Zigbee z koordynatorem na układzie: stos Zigbee Espressifa, protokół M2S-ZNCP przez TLS (zncp.c).
#define M2S_KIND "zigbee-ncp"
#define M2S_FW_NAME "Matter2Supla Zigbee NCP"
#else
#define M2S_KIND "thread-br"
#define M2S_FW_NAME "Matter2Supla Thread BR"
#endif

// ---- tożsamość i ustawienia (box.c) ----
typedef struct {
    char id[13];           // 12 cyfr szesnastkowych bazowego adresu MAC
    char hostname[24];     // m2s-radio-xxxxxx (ostatnie 3 bajty MAC)
    char instance[40];     // nazwa instancji mDNS
    const char *chip;      // np. "esp32c6"
    const char *chip_family; // np. "ESP32-C6" (jak w manifeście ESP Web Tools)
    const char *version;   // wersja firmware (git describe)
} box_info_t;

extern box_info_t g_box;

void box_info_init(void);
int64_t box_now_ms(void);

esp_err_t box_cfg_get_wifi(char *ssid, size_t ssid_cap, char *pass, size_t pass_cap);
esp_err_t box_cfg_set_wifi(const char *ssid, const char *pass);
esp_err_t box_cfg_clear_wifi(void);
esp_err_t box_cfg_get_token_hash(uint8_t hash[M2S_HASH_LEN]);
esp_err_t box_cfg_set_token_hash(const uint8_t hash[M2S_HASH_LEN]);
esp_err_t box_cfg_clear_token(void);
esp_err_t box_cfg_set_claim_window_flag(void);
/** Czy `unclaim` zostawił prośbę o otwarcie okna po restarcie (odczyt kasuje znacznik). */
bool box_cfg_take_claim_window_flag(void);

// ---- przejęcie i autoryzacja (auth.c) ----
void auth_init(void);
/** Wydaje token (64 znaki hex + zero) w oknie przejęcia klientowi `peer` (adres jako IPv6). */
m2s_claim_result_t auth_claim(char token_hex[65], const uint8_t peer[M2S_ADDR_LEN], bool has_network);
/**
 * Sprawdza nagłówek Authorization (może być NULL). Pierwsze użycie tokenu z przejęcia wstępnego
 * zapisuje skrót w NVS; nieudany zapis = M2S_AUTH_STORAGE_FAILED i pudełko zostaje bez właściciela.
 */
m2s_auth_result_t auth_check_header(const char *authorization);
/**
 * Zwolnienie pudełka (`unclaim`, przytrzymanie przycisku): zatrzymuje Thread, kasuje sieć
 * (dataset z kluczem), usuwa token i restartuje z otwartym oknem przejęcia. Wraca tylko przy
 * błędzie (stos zajęty) - wtedy nic nie zostało zmienione.
 */
esp_err_t auth_release(void);
void auth_open_window(void);
/** Czy od startu obsłużono zapytanie z poprawnym tokenem właściciela (potwierdzanie OTA). */
bool auth_owner_seen(void);
bool auth_is_claimed(void);
bool auth_is_pending(void);
bool auth_window_open(void);
int64_t auth_window_left_s(void);

#if CONFIG_M2S_XIAO_EXTERNAL_ANTENNA
// ---- przełącznik anteny XIAO ESP32-C6 (antenna.c) ----
typedef struct {
    bool external;
    bool pending;
    int remaining_s;
    uint32_t trial_id;
} antenna_status_t;

void antenna_init(void);
antenna_status_t antenna_status(void);
esp_err_t antenna_trial(bool external, uint32_t trial_id);
esp_err_t antenna_confirm(uint32_t trial_id);
#endif

// ---- Wi-Fi (wifi.c) ----
typedef void (*wifi_got_ip_cb_t)(void);
void wifi_init(wifi_got_ip_cb_t on_got_ip);
bool wifi_has_credentials(void);
bool wifi_is_connected(void);
esp_netif_t *wifi_netif(void);
int wifi_rssi(void);
/** Kanał punktu dostępowego (1-14 = 2,4 GHz, od 36 = 5 GHz); 0 = brak połączenia. */
int wifi_channel(void);
/** Oszczędzanie energii Wi-Fi: true = WIFI_PS_NONE (mniejsze opóźnienia), false = WIFI_PS_MIN_MODEM. */
esp_err_t wifi_set_ps_none(bool none);
bool wifi_ps_none(void);
esp_err_t wifi_set_band(const char *band);  // "2g", "5g", "auto" (tylko układy z 5 GHz)
/** Chwila (box_now_ms) uzyskania adresu IPv4, -1 = brak połączenia. */
int64_t wifi_up_since_ms(void);                       // 0, gdy brak połączenia
void wifi_ip4_str(char *out, size_t cap);  // pusty tekst, gdy brak adresu
/** Próba połączenia z nowymi danymi; zapis do NVS tylko po sukcesie. */
esp_err_t wifi_provision(const char *ssid, const char *pass, int timeout_ms);
void wifi_forget(void);
/** Skanowanie (blokuje kilka sekund). `count` na wejściu = pojemność. */
esp_err_t wifi_scan(wifi_ap_record_t *records, uint16_t *count);

// ---- Thread (thread.c) ----
typedef struct {
    bool has_dataset;
    bool br_started;
    const char *role;          // disabled / detached / child / router / leader
    uint8_t channel;
    uint16_t panid;
    char ext_panid[17];
    char network_name[17];
    uint16_t rloc16;
    uint32_t partition_id;
    uint8_t leader_router_id;
    int neighbors;
    int children;
    int routers;
    char omr_prefix[48];
} thread_status_t;

void thread_init(void);
void thread_backbone_up(void);
/** false = stos nie oddał blokady w 3 s; pola są wtedy niewiarygodne (rola unknown). */
bool thread_get_status(thread_status_t *s);
/** Aktywny dataset jako hex; ESP_ERR_NOT_FOUND, gdy brak. */
esp_err_t thread_get_dataset_hex(char *out, size_t cap);
/** Podmienia aktywny dataset i restartuje Thread. `role` = rola zaraz po zmianie, `err` = kod błędu dla API. */
esp_err_t thread_set_dataset(const uint8_t *tlvs, size_t len, bool *changed, const char **role, const char **err);
/**
 * Tworzy nową sieć (kanał 0 = wybór automatyczny, name NULL = domyślna) i zwraca jej dataset hex.
 * Bez `replace` odmawia (err dataset_exists), jeśli pudełko ma już sieć - sprawdzane pod blokadą.
 */
esp_err_t thread_form(int channel, const char *name, bool replace, char *hex_out, size_t cap, const char **role,
                      const char **err);
/** Diagnostyka jako tekst JSON (malloc - zwolnić free()). */
char *thread_diagnostics_json(void);
bool thread_lock_probe(int timeout_ms);
/** false = stos zajęty; inaczej `*has` = czy jest aktywny dataset. */
bool thread_has_network(bool *has);
/** Zatrzymuje Thread i kasuje trwałe dane OpenThread. Po sukcesie blokada stosu zostaje zajęta - zrestartować. */
esp_err_t thread_erase_network(void);

// ---- radio 802.15.4 jako RCP po sieci (rcp.c, tylko pudełko Zigbee) ----
typedef struct {
    bool listening;          // gniazdo TLS dla strumienia Spinel działa
    bool connected;          // jest uwierzytelniony klient
    char peer[48];           // adres klienta
    int64_t connected_s;     // od kiedy połączony (s)
    uint32_t sessions;       // sesje od startu
    uint32_t rejected;       // odrzucone połączenia (TLS, zła linia, zły token)
    uint32_t overflows;      // sesje zerwane przez przepełnienie bufora wysyłki
    uint32_t resets;         // resety stosu radia po rozłączeniu
    uint64_t rx_bytes;       // od klienta do radia
    uint64_t tx_bytes;       // od radia do klienta
    uint64_t tx_dropped;     // bajty z radia bez klienta (odrzucone)
    const char *last_end;    // powód zakończenia ostatniej sesji
} rcp_status_t;

void rcp_init(void);
void rcp_get_status(rcp_status_t *s);
bool rcp_lock_probe(int timeout_ms);
/** Zrywa sesję (np. przed zwolnieniem pudełka); radio dostaje reset stosu. */
void rcp_drop_session(const char *why);
bool rcp_set_coex(int idle, int txrx, int txrx_at);  // koegzystencja 802.15.4: 1 wysoki .. 4 bez priorytetu, do restartu

// ---- koordynator Zigbee na układzie (zncp.c, tylko pudełko zigbee-ncp) ----
typedef struct {
    bool listening;          // gniazdo TLS protokołu działa
    bool connected;          // jest uwierzytelniony klient TLS
    char peer[48];
    int64_t connected_s;
    const char *link;        // aktywne łącze: "tls", "serial" albo ""
    uint32_t sessions;
    uint32_t rejected;
    uint32_t hellos;
    uint32_t bad_frames;
    uint32_t tx_dropped;     // odpowiedzi bez miejsca w buforze wysyłki
    uint32_t events;         // zdarzenia od startu
    uint32_t event_next;     // numer następnego zdarzenia
    uint32_t events_dropped; // wypadły z kolejki (przepełnienie)
    uint32_t events_lost;    // wypadły, zanim łącznik je odebrał
    uint32_t event_buffer;   // rozmiar kolejki zdarzeń (B)
    uint32_t aps_rx, aps_tx, send_failed;
    uint32_t aps_confirmed, aps_timeout, aps_rejected;
#if CONFIG_M2S_C5_5G_ONLY
    zncp_tx_status_t coex;
#endif
    uint8_t last_aps_error;
    uint8_t net_state;       // 0 brak sieci, 1 tworzenie, 2 działa
    uint8_t permit_left;
    const char *last_end;
    const char *paused;      // powód wstrzymania stosu albo "" (README: `paused`)
} zncp_status_t;

typedef struct {
    uint8_t state;
    uint8_t channel;
    uint16_t pan_id;
    char ext_pan[17];
    int neighbors;
    int children;
} zncp_network_t;

void zncp_init(void);
void zncp_get_status(zncp_status_t *s);
/** false = stos nie oddał blokady w 2 s (pola poza `state` niewiarygodne). */
bool zncp_get_network(zncp_network_t *n);
bool zncp_lock_probe(int timeout_ms);
/** false = stos stoi przez błąd, przez który nie wolno zatwierdzić nowego firmware (m2s_zncp_ota_ok). */
bool zncp_ota_ok(void);
void zncp_drop_session(const char *why);
/** Kasuje sieć Zigbee (klucz) i ustawienia koordynatora; blokada stosu zostaje zajęta - zrestartować. */
esp_err_t zncp_erase_network(void);
/** Legacy Z2S: zapisuje obraz 16 KiB, konwersja następuje po restarcie. */
esp_err_t zncp_stage_z2s(uint32_t id, bool replace, const uint8_t ieee[8], const uint8_t *image);
bool zncp_z2s_busy(void);
const char *zncp_z2s_status(uint32_t *id);
/** Bajt z portu konsoli: true = należy do ramki protokołu (konsola go nie widzi). */
bool zncp_serial_byte(uint8_t b, bool at_line_start);
void zncp_serial_reset(void);
bool zncp_set_coex(int idle, int txrx, int txrx_at);  // jak rcp_set_coex; inne niż domyślne wraca samo
bool zncp_set_aps_log(int sec);                      // konsola: każda ramka APS w dzienniku przez SEK s
bool zncp_set_join_boost(int sec, int txrx);          // podwyższony priorytet 802.15.4 po skojarzeniu urządzenia
void zncp_wifi_down(void);                            // utrata Wi-Fi: koegzystencja wraca do domyślnej
void zncp_wifi_up(void);                              // powrót Wi-Fi: podwyższenie, jeśli sieć nadal otwarta
void zncp_radio_stat(bool clear);                     // statystyka nadawania/odbioru 802.15.4
void zncp_radio_record(void);                         // ostatnie ramki i przerwania 802.15.4

// ---- mDNS (mdns_svc.c) ----
void mdns_svc_init(void);
/** Odświeża TXT, jeśli coś się zmieniło (wywoływać okresowo). Pudełko Zigbee: `ts` = NULL. */
void mdns_svc_update(const thread_status_t *ts);

// ---- certyfikat TLS (tls_cert.c) ----
typedef enum {
    TLS_CERT_NONE,
    TLS_CERT_OK,           // wczytany z NVS
    TLS_CERT_NEW,          // utworzony przy tym starcie i zapisany
    TLS_CERT_LOAD_FAILED,  // błąd odczytu albo wpis uszkodzony - HTTPS wyłączone, wpis nietknięty
    TLS_CERT_GEN_FAILED,
    TLS_CERT_SAVE_FAILED,  // nowy klucz niezapisany - HTTPS wyłączone (klucz zmieniłby się po restarcie)
} tls_cert_state_t;
/** Wczytuje albo (brak wpisu w NVS) tworzy klucz i certyfikat. Wołać przed startem Wi-Fi i Thread
 *  (tworzenie klucza włącza na chwilę źródło entropii SAR ADC). Błąd = nie uruchamiać HTTPS. */
esp_err_t tls_cert_init(void);
bool tls_cert_ready(void);
tls_cert_state_t tls_cert_state(void);
esp_err_t tls_cert_error(void);
const char *tls_cert_state_text(void);
const uint8_t *tls_cert_der(size_t *len);
const uint8_t *tls_key_der(size_t *len);
/** SHA-256 certyfikatu (DER) jako 64 małe cyfry hex - to przypina łącznik. */
const char *tls_cert_fingerprint_hex(void);
/** To samo jako „AB:CD:...” (do konsoli i porównania w panelu); cap >= 96. */
void tls_cert_fingerprint_pretty(char *out, size_t cap);

// ---- HTTP API (http_api.c, ota.c) ----
esp_err_t http_api_start(void);
bool http_api_running(void);
struct httpd_req;
/** Odbiera obraz aplikacji z treści zapytania i ustawia go do startu; wersja nowego obrazu w `version`. */
esp_err_t ota_handle_upload(struct httpd_req *req, char *version, size_t version_cap, const char **err);
/**
 * Potwierdza nowy firmware po OTA albo wycofuje go po czasie (wywoływać okresowo, reguła
 * w m2s_ota_decide). `local_ok` = stos OpenThread odpowiada i serwer HTTP działa.
 */
void ota_check_pending(bool local_ok);
/** Trwa próba po OTA: restart przywróci poprzedni firmware. */
bool ota_unconfirmed(void);
/** Numer bezpieczeństwa działającego firmware (CONFIG_M2S_FW_SECURITY_VERSION). */
uint32_t ota_security_version(void);
/** Najwyższy potwierdzony numer zapisany w NVS (0 = brak). */
uint32_t ota_min_security_version(void);
void ota_schedule_reboot(int delay_ms);

// ---- port szeregowy: Improv + konsola (serial.c) ----
void serial_start(void);
/** Zapis na port konsoli jednym wywołaniem (ramka nie przeplata się z dziennikiem). */
void serial_write_raw(const void *data, size_t len);

// ---- dioda i nadzór (status_led.c, health.c) ----
typedef enum {
    LED_NO_WIFI_CONFIG,
    LED_WIFI_CONNECTING,
    LED_NO_THREAD,
    LED_OK,
} led_state_t;
void status_led_init(void);
void status_led_set(led_state_t state);
void health_start(void);
