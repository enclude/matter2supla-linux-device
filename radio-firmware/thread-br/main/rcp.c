// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Pudełko Zigbee: wbudowane radio 802.15.4 jako OpenThread RCP (to samo co przykład ESP-IDF
// examples/openthread/ot_rcp), tylko strumień Spinel/HDLC idzie przez TLS po Wi-Fi zamiast przez UART.
// Stos Zigbee (Ziggurat) i cały stan sieci są na serwerze; pudełko nie przechowuje klucza sieci.
//
// Jak to jest wpięte w ESP-IDF v5.5 (components/openthread):
//  - CONFIG_OPENTHREAD_RADIO + CONFIG_OPENTHREAD_RCP_UART kompilują NCP HDLC (srcs_radio.cmake:
//    ncp_hdlc.cpp, examples/apps/ncp/ncp.c, src/port/esp_openthread_uart.c); esp_openthread_start()
//    woła otAppNcpInit() (src/ncp/esp_openthread_ncp.cpp), która rejestruje NcpSend -> otPlatUartSend,
//  - host_connection_mode = HOST_CONNECTION_MODE_NONE: sterownik UART nie jest instalowany (UART0
//    zostaje konsolą pudełka), więc otPlatUartSend nie ma dokąd pisać,
//  - linker podmienia otPlatUartSend na __wrap_otPlatUartSend (main/CMakeLists.txt, -Wl,--wrap):
//    bajty HDLC trafiają do bufora sesji TLS, a otPlatUartSendDone() jest wołane od razu - tak samo
//    jak w oryginale (esp_openthread_uart.c pisze synchronicznie i od razu zgłasza koniec),
//  - bajty od klienta trafiają do NCP przez otPlatUartReceived() (ncp.c -> otNcpHdlcReceive) pod
//    blokadą stosu (esp_openthread_lock), tak jak każde wywołanie API OpenThread spoza jego zadania;
//    po każdej porcji pompa budzi pętlę stosu przez otTaskletsSignalPending (eventfd), żeby przeliczyła
//    liczniki czasu ustawione przez polecenie (feed_radio).
//
// Bezpieczeństwo: osobne gniazdo TLS 1.2 (port CONFIG_M2S_SPINEL_PORT) z tym samym certyfikatem co API
// HTTPS (przypiętym w łączniku). Pierwsza linia klienta: `M2S-SPINEL 1 <token>` - token właściciela
// (ten sam co w API, sprawdzany przez auth_check_header). Bez tokenu żaden bajt nie dociera do radia.
// Jeden klient naraz: nowy uwierzytelniony klient zastępuje poprzedniego; nieuwierzytelnione połączenie
// nigdy nie przerywa trwającej sesji. Uzgodnienie TLS i pierwsza linia muszą się zmieścić w 10 s
// (po jednym połączeniu naraz). Martwego klienta wykrywa keep-alive TCP (ok. 30 s). Po każdym końcu
// sesji radio dostaje Spinel CMD_RESET (reset stosu radia: radio wyłączone, bez automatycznych ACK),
// a następny klient i tak zaczyna od własnego resetu.

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/socket.h>

#include "box.h"
#include "esp_coexist.h"
#include "esp_ieee802154.h"
#include "esp_log.h"
#include "esp_openthread.h"
#include "esp_openthread_lock.h"
#include "esp_openthread_types.h"
#include "esp_random.h"
#include "esp_vfs_eventfd.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/netdb.h"
#include "lwip/sockets.h"
#include "m2s_spinel.h"
#include "mbedtls/error.h"
#include "mbedtls/net_sockets.h"
#include "mbedtls/pk.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"
#include "openthread/error.h"
#include "openthread/platform/radio.h"
#include "openthread/tasklet.h"
#include "sdkconfig.h"

#define TAG "m2s_rcp"
#define HANDSHAKE_MS 10000
#define CHUNK 1024
#define KEEPALIVE_IDLE_S 15
#define KEEPALIVE_INTVL_S 5
#define KEEPALIVE_COUNT 3
#define FAIL_PAUSE_MS 1000

// Wywołania zwrotne platformy UART w OpenThread (openthread/examples/platforms/utils/uart.h,
// implementacja w examples/apps/ncp/ncp.c).
extern void otPlatUartSendDone(void);
extern void otPlatUartReceived(const uint8_t *aBuf, uint16_t aBufLength);
otError __wrap_otPlatUartSend(const uint8_t *aBuf, uint16_t aBufLength);

typedef struct {
    int fd;
    mbedtls_ssl_context ssl;
    char peer[48];
    size_t pend_len;  // długość zapisu, który zwrócił WANT_WRITE (trzeba go powtórzyć z tą samą długością)
} session_t;

static SemaphoreHandle_t s_lock;     // bufor wysyłki, stan i liczniki (nigdy razem z blokadą stosu w pompie)
static m2s_ring_t s_ring;
static uint8_t *s_ring_buf;
static bool s_active;                // jest sesja - bajty z radia idą do bufora
static bool s_overflow;
static session_t *s_pending;         // uwierzytelniona sesja czekająca na przejęcie przez pompę
static bool s_drop_request;
static const char *s_drop_why;
static int s_efd = -1;               // budzenie pompy (nowe dane z radia, nowa sesja)
static rcp_status_t s_st;
static int64_t s_since_ms;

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

// ---------------- strona OpenThread ----------------

otError __wrap_otPlatUartSend(const uint8_t *aBuf, uint16_t aBufLength)
{
    bool wake = false;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (s_active && !s_overflow) {
        if (m2s_ring_put(&s_ring, aBuf, aBufLength)) {
            s_st.tx_bytes += aBufLength;
        } else {
            s_overflow = true;  // pompa zerwie sesję - urwana ramka i tak zepsułaby strumień
        }
        wake = true;
    } else {
        s_st.tx_dropped += aBufLength;
    }
    xSemaphoreGive(s_lock);
    if (wake) {
        wake_pump();
    }
    otPlatUartSendDone();
    return OT_ERROR_NONE;
}

// Dołączanie urządzeń uśpionych (np. pilot IKEA E1743) bezpośrednio do koordynatora: po Association Request
// urządzenie po ok. 0,5 s wysyła Data Request i patrzy na bit „frame pending” w automatycznym ACK. Ten bit
// ustawia radio z tabeli adresów (source match), którą wypełnia stos na serwerze - przez Wi-Fi i TLS wpis
// przychodził za późno (Ziggurat: „indirect transaction expired before ... polled”). Dlatego pudełko samo
// dopisuje do tabeli długi adres z każdego Association Request, zanim ramka pójdzie do serwera; stos na
// serwerze i tak dopisuje ten adres chwilę później i potem nim zarządza. Dotyczy tylko adresu długiego,
// a urządzenie po dołączeniu odpytuje rodzica adresem krótkim - wpis nie zmienia jego późniejszej pracy.
void __real_otPlatRadioReceiveDone(otInstance *aInstance, otRadioFrame *aFrame, otError aError);
void __wrap_otPlatRadioReceiveDone(otInstance *aInstance, otRadioFrame *aFrame, otError aError)
{
    uint8_t ext[8];
    if (aError == OT_ERROR_NONE && aFrame && m2s_mac_assoc_request_src(aFrame->mPsdu, aFrame->mLength, ext)) {
        esp_ieee802154_add_pending_addr(ext, false);
        ESP_LOGI(TAG, "Association Request od %02x%02x%02x%02x%02x%02x%02x%02x - adres w tabeli oczekujących ramek",
                 ext[7], ext[6], ext[5], ext[4], ext[3], ext[2], ext[1], ext[0]);
    }
    __real_otPlatRadioReceiveDone(aInstance, aFrame, aError);
}

static void feed_radio(const uint8_t *buf, size_t n)
{
    esp_openthread_lock_acquire(portMAX_DELAY);
    otPlatUartReceived(buf, (uint16_t)n);
    esp_openthread_lock_release();
    // Polecenie mogło uruchomić licznik czasu stosu (np. odstęp CSMA przed nadaniem ramki w SubMac).
    // Pętla OpenThread liczy czas czekania w select() przed zaśnięciem (esp_openthread_alarm_update),
    // więc nowy licznik ustawiony z innego zadania czekałby do najbliższego innego zdarzenia - nadanie
    // ramki i odpowiedź na nie przychodziły wtedy po kilku-kilkunastu sekundach (sprawdzone na płytce).
    // Sygnał kolejki zadań budzi pętlę, która przelicza liczniki (esp_openthread_task_queue.c).
    otTaskletsSignalPending(esp_openthread_get_instance());
}

static void reset_radio(void)
{
    uint8_t frame[16];
    size_t n = m2s_spinel_reset_stack_frame(frame, sizeof(frame));
    feed_radio(frame, n);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_st.resets++;
    xSemaphoreGive(s_lock);
}

// ---------------- TLS ----------------

static int rng(void *ctx, unsigned char *out, size_t len)
{
    (void)ctx;
    esp_fill_random(out, len);  // po starcie radia (Wi-Fi, 802.15.4) generator jest prawdziwie losowy
    return 0;
}

static int bio_send(void *ctx, const unsigned char *buf, size_t len)
{
    int fd = *(int *)ctx;
    int r = send(fd, buf, len, 0);
    if (r < 0) {
        return (errno == EAGAIN || errno == EWOULDBLOCK) ? MBEDTLS_ERR_SSL_WANT_WRITE : MBEDTLS_ERR_NET_SEND_FAILED;
    }
    return r;
}

static int bio_recv(void *ctx, unsigned char *buf, size_t len)
{
    int fd = *(int *)ctx;
    int r = recv(fd, buf, len, 0);
    if (r < 0) {
        return (errno == EAGAIN || errno == EWOULDBLOCK) ? MBEDTLS_ERR_SSL_WANT_READ : MBEDTLS_ERR_NET_RECV_FAILED;
    }
    return r;  // 0 = koniec połączenia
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
        mbedtls_ssl_close_notify(&s->ssl);  // gniazdo nieblokujące - bez czekania
    }
    mbedtls_ssl_free(&s->ssl);
    if (s->fd >= 0) {
        shutdown(s->fd, SHUT_RDWR);
        close(s->fd);
    }
    free(s);
}

static void peer_str(int fd, char *out, size_t cap)
{
    struct sockaddr_storage ss;
    socklen_t len = sizeof(ss);
    out[0] = '\0';
    if (getpeername(fd, (struct sockaddr *)&ss, &len) == 0 && ss.ss_family == AF_INET) {
        inet_ntoa_r(((struct sockaddr_in *)&ss)->sin_addr, out, cap);
    }
}

/** Zapis całości w trybie blokującym (gniazdo z SO_SNDTIMEO) - odpowiedź na pierwszą linię. */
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

/** Uzgodnienie TLS i pierwsza linia z tokenem. NULL = odrzucone (powód w dzienniku). */
static session_t *accept_session(int fd)
{
    session_t *s = calloc(1, sizeof(*s));
    if (!s) {
        close(fd);
        return NULL;
    }
    s->fd = fd;
    peer_str(fd, s->peer, sizeof(s->peer));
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
    char line[M2S_SPINEL_HELLO_MAX + 1];
    size_t got = 0, line_len = 0;
    char token[M2S_SPINEL_TOKEN_LEN + 1];
    m2s_hello_result_t h = M2S_HELLO_INCOMPLETE;
    while (h == M2S_HELLO_INCOMPLETE) {
        if (box_now_ms() > deadline) {
            why = "brak pierwszej linii w czasie";
            goto fail;
        }
        r = mbedtls_ssl_read(&s->ssl, (unsigned char *)line + got, M2S_SPINEL_HELLO_MAX - got);
        if (r == MBEDTLS_ERR_SSL_WANT_READ || r == MBEDTLS_ERR_SSL_WANT_WRITE) {
            continue;
        }
        if (r <= 0) {
            why = "klient rozłączył się przed pierwszą linią";
            goto fail;
        }
        got += (size_t)r;
        h = m2s_spinel_hello_parse(line, got, token, &line_len);
    }
    if (h != M2S_HELLO_OK || line_len != got) {
        // Klient nie może wysyłać ramek przed odpowiedzią OK.
        memset(line, 0, sizeof(line));
        write_all(s, "ERR bad_request\n");
        why = "zła pierwsza linia";
        goto fail;
    }
    memset(line, 0, sizeof(line));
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
    vTaskDelay(pdMS_TO_TICKS(FAIL_PAUSE_MS));  // wolniejsze próby zgadywania i zalewanie uzgodnieniami
    return NULL;
}

static void listener_task(void *arg)
{
    int ls = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    int one = 1;
    setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons(CONFIG_M2S_SPINEL_PORT),
                               .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (ls < 0 || bind(ls, (struct sockaddr *)&addr, sizeof(addr)) != 0 || listen(ls, 2) != 0) {
        ESP_LOGE(TAG, "gniazdo Spinel na porcie %d nie działa (errno %d)", CONFIG_M2S_SPINEL_PORT, errno);
        vTaskDelete(NULL);
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_st.listening = true;
    xSemaphoreGive(s_lock);
    ESP_LOGI(TAG, "strumień Spinel przez TLS na porcie %d", CONFIG_M2S_SPINEL_PORT);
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
        session_t *old = s_pending;
        s_pending = s;
        xSemaphoreGive(s_lock);
        session_free(old, false);  // dwa uwierzytelnienia tuż po sobie - wygrywa nowsze
        wake_pump();
    }
}

// ---------------- pompa: jedna sesja, oba kierunki ----------------

static void session_start(session_t *s)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_ring_clear(&s_ring);
    s_overflow = false;
    s_active = true;
    s_st.connected = true;
    s_st.sessions++;
    strlcpy(s_st.peer, s->peer, sizeof(s_st.peer));
    s_since_ms = box_now_ms();
    xSemaphoreGive(s_lock);
    ESP_LOGI(TAG, "klient %s połączony", s->peer);
}

static void session_end(session_t *s, const char *why, bool overflow)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_active = false;
    m2s_ring_clear(&s_ring);
    s_overflow = false;
    s_st.connected = false;
    s_st.last_end = why;
    if (overflow) {
        s_st.overflows++;
    }
    xSemaphoreGive(s_lock);
    ESP_LOGW(TAG, "klient %s: %s", s->peer, why);
    session_free(s, true);
    reset_radio();
}

static void pump_task(void *arg)
{
    session_t *s = NULL;
    bool want_write = false;
    uint8_t buf[CHUNK];
    for (;;) {
        xSemaphoreTake(s_lock, portMAX_DELAY);
        session_t *next = s_pending;
        s_pending = NULL;
        bool drop = s_drop_request;
        const char *drop_why = s_drop_why;
        s_drop_request = false;
        xSemaphoreGive(s_lock);
        if (s && (next || drop)) {
            session_end(s, next ? "zastąpiony przez nowego klienta" : drop_why, false);
            s = NULL;
        }
        if (next) {
            s = next;
            want_write = false;
            session_start(s);
        }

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
                tv.tv_sec = 0;  // odszyfrowane bajty czekają w mbedTLS - select ich nie widzi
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
        if (!s) {
            continue;
        }

        // Od klienta do radia.
        for (;;) {
            int r = mbedtls_ssl_read(&s->ssl, buf, sizeof(buf));
            if (r > 0) {
                xSemaphoreTake(s_lock, portMAX_DELAY);
                s_st.rx_bytes += (uint64_t)r;
                xSemaphoreGive(s_lock);
                feed_radio(buf, (size_t)r);
                continue;
            }
            if (r == MBEDTLS_ERR_SSL_WANT_READ || r == MBEDTLS_ERR_SSL_WANT_WRITE) {
                break;
            }
            session_end(s, r == 0 || r == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY ? "rozłączony" : "błąd odbioru", false);
            s = NULL;
            break;
        }
        if (!s) {
            continue;
        }

        // Od radia do klienta. Wskaźnik z bufora jest ważny bez blokady: zjada tylko pompa,
        // a strona OpenThread dopisuje wyłącznie w wolne miejsce.
        xSemaphoreTake(s_lock, portMAX_DELAY);
        bool overflow = s_overflow;
        xSemaphoreGive(s_lock);
        if (overflow) {
            session_end(s, "przepełnienie bufora wysyłki (klient nie odbiera)", true);
            s = NULL;
            continue;
        }
        want_write = false;
        for (;;) {
            const uint8_t *p = NULL;
            xSemaphoreTake(s_lock, portMAX_DELAY);
            size_t n = m2s_ring_peek(&s_ring, &p);
            xSemaphoreGive(s_lock);
            if (n == 0) {
                break;
            }
            if (s->pend_len) {
                n = s->pend_len;  // mbedTLS wymaga powtórzenia zapisu z tą samą długością
            } else if (n > CHUNK) {
                n = CHUNK;
            }
            int r = mbedtls_ssl_write(&s->ssl, p, n);
            if (r > 0) {
                s->pend_len = 0;
                xSemaphoreTake(s_lock, portMAX_DELAY);
                m2s_ring_consume(&s_ring, (size_t)r);
                xSemaphoreGive(s_lock);
                continue;
            }
            if (r == MBEDTLS_ERR_SSL_WANT_WRITE || r == MBEDTLS_ERR_SSL_WANT_READ) {
                s->pend_len = n;
                want_write = true;
                break;
            }
            session_end(s, "błąd wysyłki", false);
            s = NULL;
            break;
        }
    }
}

// ---------------- start i stan ----------------

void rcp_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    s_ring_buf = malloc(CONFIG_M2S_SPINEL_TX_BUFFER);
    ESP_ERROR_CHECK(s_ring_buf ? ESP_OK : ESP_ERR_NO_MEM);
    m2s_ring_init(&s_ring, s_ring_buf, CONFIG_M2S_SPINEL_TX_BUFFER);
    s_st.last_end = "";

    static esp_openthread_config_t config = {
        .platform_config =
            {
                .radio_config = {.radio_mode = RADIO_MODE_NATIVE},
                // Bez sterownika UART: strumień Spinel idzie przez __wrap_otPlatUartSend (opis na górze).
                .host_config = {.host_connection_mode = HOST_CONNECTION_MODE_NONE},
                .port_config = {.storage_partition_name = "nvs", .netif_queue_size = 10, .task_queue_size = 10},
            },
    };
    ESP_ERROR_CHECK(esp_openthread_start(&config));
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    // Programowa koegzystencja Wi-Fi i 802.15.4 na wspólnym torze radiowym.
    ESP_ERROR_CHECK(esp_coex_wifi_i154_enable());
    // Domyślnie (esp_ieee802154_util.c) nadawanie i odbiór ramki 802.15.4 mają niski priorytet (txrx = LOW):
    // na ESP32-C5 z Wi-Fi na 2,4 GHz system koegzystencji odrzucał tak 17-18 z 20 ramek (Spinel:
    // CCA_FAILURE także przy progu CCA -45 dBm). Średni priorytet (txrx = MIDDLE - tak samo ustawia go
    // ESP-IDF dla urządzeń Thread bez stałego nasłuchu, esp_openthread_state.c) dał 20 z 20; wysoki
    // (HIGH) zagłodził Wi-Fi - pudełko traciło połączenie (sprawdzone na płytce). Nasłuch bez ramki
    // (idle) zostaje bez priorytetu, żeby Wi-Fi - łącze pudełka - miało czas na swój ruch.
    // Polecenie konsoli `coex` zmienia to do restartu (do prób).
    rcp_set_coex(IEEE802154_IDLE, IEEE802154_MIDDLE, IEEE802154_MIDDLE);
#endif
    ESP_LOGI(TAG, "radio 802.15.4 (OpenThread RCP) gotowe");

    s_efd = eventfd(0, 0);
    ESP_ERROR_CHECK(s_efd >= 0 ? ESP_OK : ESP_FAIL);
    if (!tls_cert_ready() || !tls_setup()) {
        ESP_LOGE(TAG, "brak certyfikatu TLS - strumień Spinel wyłączony (szczegóły: `status`)");
        return;
    }
    xTaskCreate(pump_task, "m2s_rcp_pump", 6144, NULL, 6, NULL);
    xTaskCreate(listener_task, "m2s_rcp_tls", 9216, NULL, 4, NULL);
}

bool rcp_set_coex(int idle, int txrx, int txrx_at)
{
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE
    // esp_coex_i154.h: IEEE802154_HIGH = 1, MIDDLE = 2, LOW = 3, IDLE = 4.
    if (idle < IEEE802154_HIGH || idle > IEEE802154_IDLE || txrx < IEEE802154_HIGH || txrx > IEEE802154_IDLE ||
        txrx_at < IEEE802154_HIGH || txrx_at > IEEE802154_IDLE) {
        return false;
    }
    esp_ieee802154_coex_config_t c = {.idle = idle, .txrx = txrx, .txrx_at = txrx_at};
    esp_ieee802154_set_coex_config(c);
    ESP_LOGI(TAG, "koegzystencja 802.15.4: idle %d, txrx %d, txrx_at %d", idle, txrx, txrx_at);
    return true;
#else
    return false;
#endif
}

void rcp_get_status(rcp_status_t *out)
{
    if (!s_lock) {
        memset(out, 0, sizeof(*out));
        out->last_end = "";
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *out = s_st;
    out->connected_s = s_st.connected ? (box_now_ms() - s_since_ms) / 1000 : 0;
    xSemaphoreGive(s_lock);
}

bool rcp_lock_probe(int timeout_ms)
{
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(timeout_ms))) {
        return false;
    }
    esp_openthread_lock_release();
    return true;
}

void rcp_drop_session(const char *why)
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
