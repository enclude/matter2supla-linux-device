// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// API HTTPS pudełka dla łącznika (kontrakt w README, wersja api=2). Tylko TLS (certyfikat
// pudełka z tls_cert.c, łącznik przypina jego skrót przy przejęciu) - token i dataset nigdy
// nie idą otwartym tekstem. Bez tokenu dostępne są tylko: stan (GET /api/status), stan
// przejęcia (GET /api/claim), przejęcie (POST /api/claim) i strona główna. Wszystko, co dotyka datasetu (klucza sieci
// Thread) albo zmienia pudełko, wymaga nagłówka `Authorization: Bearer <token>`.
//
// Każde zapytanie musi mieć nagłówek Host z adresem IP, na który przyszło, albo nazwą
// `<hostname>.local`; nagłówek Origin (jeśli jest) musi wskazywać to samo. To blokuje strony
// w przeglądarce (DNS rebinding, zapytania z obcych stron). Serwer HTTP obsługuje zapytania
// w jednym zadaniu, więc stan w tym pliku (limity) nie wymaga blokad.

#include <stdio.h>
#include <string.h>

#include "box.h"
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_http_server.h"
#include "esp_https_server.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "lwip/sockets.h"
#include "m2s_api.h"
#include "m2s_net.h"
#include "m2s_util.h"
#include "sdkconfig.h"
#if CONFIG_M2S_BOX_ZIGBEE_NCP
#include "mbedtls/platform_util.h"
#include "zncp_z2s.h"
#endif

#define TAG "m2s_http"
#define BODY_MAX 1024  // największa treść JSON (PUT dataset, POST form); więcej = 413 body_too_large
#define DATASET_HEX_MAX (254 * 2 + 1)
#define JSON_MAX_DEPTH 4  // nasze treści mają głębokość 1; cJSON schodzi rekurencyjnie

static httpd_handle_t s_server;
static volatile bool s_running;
#if CONFIG_M2S_BOX_ZIGBEE_NCP
static bool s_reboot_queued;
#endif

bool http_api_running(void)
{
    return s_running;
}

static esp_err_t send_json(httpd_req_t *req, const char *status, const char *body)
{
    httpd_resp_set_status(req, status);
    httpd_resp_set_type(req, "application/json");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    return httpd_resp_sendstr(req, body);
}

static esp_err_t send_error(httpd_req_t *req, const char *status, const char *code)
{
    char body[96];
    snprintf(body, sizeof(body), "{\"error\":\"%s\"}", code);
    return send_json(req, status, body);
}

static esp_err_t send_cjson(httpd_req_t *req, const char *status, cJSON *obj)
{
    char *txt = cJSON_PrintUnformatted(obj);
    cJSON_Delete(obj);
    if (!txt) {
        return send_error(req, "500 Internal Server Error", "no_memory");
    }
    esp_err_t r = send_json(req, status, txt);
    cJSON_free(txt);
    return r;
}

/** Wynik: 1 = jest nagłówek (skopiowany do buf), 0 = brak, -1 = za długi. */
static int get_auth_header(httpd_req_t *req, char *buf, size_t cap)
{
    size_t len = httpd_req_get_hdr_value_len(req, "Authorization");
    if (len == 0) {
        return 0;
    }
    if (len >= cap || httpd_req_get_hdr_value_str(req, "Authorization", buf, cap) != ESP_OK) {
        return -1;
    }
    return 1;
}

/** Adres gniazda (lokalny albo klienta) jako 16 bajtów IPv6; IPv4 jako ::ffff:a.b.c.d. */
static bool sock_addr(httpd_req_t *req, bool peer, uint8_t out[16])
{
    struct sockaddr_storage ss;
    socklen_t len = sizeof(ss);
    int fd = httpd_req_to_sockfd(req);
    memset(out, 0, 16);
    if (fd < 0 || (peer ? getpeername(fd, (struct sockaddr *)&ss, &len) : getsockname(fd, (struct sockaddr *)&ss, &len)) != 0) {
        return false;
    }
    if (ss.ss_family == AF_INET) {
        const struct sockaddr_in *a = (const struct sockaddr_in *)&ss;
        out[10] = out[11] = 0xff;
        memcpy(out + 12, &a->sin_addr.s_addr, 4);
        return true;
    }
    if (ss.ss_family == AF_INET6) {
        const struct sockaddr_in6 *a = (const struct sockaddr_in6 *)&ss;
        memcpy(out, &a->sin6_addr, 16);
        return true;
    }
    return false;
}

static bool is_v4_mapped(const uint8_t a[16])
{
    static const uint8_t prefix[12] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff};
    return memcmp(a, prefix, sizeof(prefix)) == 0;
}

/**
 * Host i Origin. Dozwolone: adres, na który przyszło połączenie (IPv4 albo IPv6), oraz nazwa
 * pudełka z `.local` albo bez. true = można obsługiwać; false = odpowiedź z błędem wysłana.
 */
static bool request_allowed(httpd_req_t *req)
{
    m2s_net_ids_t ids = {.hostname = g_box.hostname, .port = CONFIG_M2S_HTTPS_PORT};
    uint8_t local[16];
    if (sock_addr(req, false, local)) {
        if (is_v4_mapped(local)) {
            ids.has_ip4 = true;
            memcpy(ids.ip4, local + 12, 4);
        } else {
            memcpy(ids.ip6[0], local, 16);
            ids.ip6_count = 1;
        }
    }
    char hdr[160];
    size_t len = httpd_req_get_hdr_value_len(req, "Host");
    if (len == 0 || len >= sizeof(hdr) || httpd_req_get_hdr_value_str(req, "Host", hdr, sizeof(hdr)) != ESP_OK ||
        !m2s_host_ok(hdr, &ids)) {
        send_error(req, "421 Misdirected Request", "bad_host");
        return false;
    }
    len = httpd_req_get_hdr_value_len(req, "Origin");
    if (len > 0 && (len >= sizeof(hdr) || httpd_req_get_hdr_value_str(req, "Origin", hdr, sizeof(hdr)) != ESP_OK ||
                    !m2s_origin_ok(hdr, &ids))) {
        send_error(req, "403 Forbidden", "bad_origin");
        return false;
    }
    return true;
}

#define CHECK_HOST(req)              \
    do {                             \
        if (!request_allowed(req)) { \
            return ESP_OK;           \
        }                            \
    } while (0)

/** true = można obsłużyć zapytanie; false = odpowiedź z błędem już wysłana. */
static bool require_auth(httpd_req_t *req)
{
    char hdr[128];
    int has = get_auth_header(req, hdr, sizeof(hdr));
    m2s_auth_result_t r = auth_check_header(has == 1 ? hdr : NULL);
    memset(hdr, 0, sizeof(hdr));
    if (r == M2S_AUTH_OK || r == M2S_AUTH_OK_COMMIT) {
        return true;
    }
    if (r == M2S_AUTH_UNCLAIMED) {
        send_error(req, "403 Forbidden", "unclaimed");
    } else if (r == M2S_AUTH_STORAGE_FAILED) {
        send_error(req, "500 Internal Server Error", "storage_failed");
    } else {
        httpd_resp_set_hdr(req, "WWW-Authenticate", "Bearer");
        send_error(req, "401 Unauthorized", "unauthorized");
    }
    return false;
}

/** Czyta całą treść (do cap-1 bajtów) z zerem na końcu. -1 = za duża, -2 = błąd odbioru. */
__attribute__((unused)) static int read_body(httpd_req_t *req, char *buf, size_t cap)
{
    size_t total = req->content_len;
    if (total >= cap) {
        return -1;
    }
    size_t got = 0;
    int timeouts = 0;
    while (got < total) {
        int r = httpd_req_recv(req, buf + got, total - got);
        if (r == HTTPD_SOCK_ERR_TIMEOUT && ++timeouts < 5) {
            continue;
        }
        if (r <= 0) {
            return -2;
        }
        got += (size_t)r;
    }
    buf[got] = '\0';
    return (int)got;
}

static const char *reset_reason_str(void)
{
    switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "poweron";
    case ESP_RST_EXT: return "external";
    case ESP_RST_SW: return "software";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT: return "wdt";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    case ESP_RST_BROWNOUT: return "brownout";
    default: return "other";
    }
}

static esp_err_t h_status(httpd_req_t *req)
{
    CHECK_HOST(req);
#if CONFIG_M2S_BOX_ZIGBEE_RCP
    rcp_status_t rs;
    rcp_get_status(&rs);
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
    zncp_status_t zs;
    zncp_get_status(&zs);
    zncp_network_t zn;
    bool zn_ok = zncp_get_network(&zn);
#else
    thread_status_t ts;
    if (!thread_get_status(&ts)) {
        // Stos Thread nie oddał blokady - nie wolno zgłosić „brak sieci” (has_dataset:false).
        return send_error(req, "503 Service Unavailable", "busy");
    }
#endif
    char ip[16];
    wifi_ip4_str(ip, sizeof(ip));

    cJSON *o = cJSON_CreateObject();
    cJSON_AddNumberToObject(o, "api", M2S_API_VERSION);
#if CONFIG_M2S_XIAO_EXTERNAL_ANTENNA
    antenna_status_t ant = antenna_status();
    cJSON *antenna = cJSON_AddObjectToObject(o, "antenna");
    cJSON_AddStringToObject(antenna, "active", ant.external ? "external" : "internal");
    cJSON_AddBoolToObject(antenna, "pending", ant.pending);
    cJSON_AddNumberToObject(antenna, "remaining_s", ant.remaining_s);
    cJSON_AddNumberToObject(antenna, "trial_id", ant.trial_id);
#endif
    cJSON_AddStringToObject(o, "kind", M2S_KIND);
    cJSON_AddStringToObject(o, "fw", g_box.version);
    cJSON_AddStringToObject(o, "chip", g_box.chip);
    cJSON_AddStringToObject(o, "id", g_box.id);
    cJSON_AddStringToObject(o, "hostname", g_box.hostname);
    cJSON_AddNumberToObject(o, "uptime_s", (double)(box_now_ms() / 1000));
    cJSON_AddStringToObject(o, "reset_reason", reset_reason_str());
    cJSON_AddBoolToObject(o, "claimed", auth_is_claimed());
    cJSON_AddBoolToObject(o, "claim_pending", auth_is_pending());
    cJSON_AddNumberToObject(o, "claim_window_s", (double)auth_window_left_s());
    // Tylko do pokazania w panelu: ten sam skrót łącznik bierze z uzgadniania TLS, nie stąd.
    cJSON_AddStringToObject(o, "cert_sha256", tls_cert_fingerprint_hex());

    cJSON *w = cJSON_AddObjectToObject(o, "wifi");
    cJSON_AddBoolToObject(w, "configured", wifi_has_credentials());
    cJSON_AddBoolToObject(w, "connected", wifi_is_connected());
    cJSON_AddNumberToObject(w, "rssi", wifi_rssi());
    cJSON_AddStringToObject(w, "ip", ip);
    cJSON_AddNumberToObject(w, "channel", wifi_channel());
    cJSON_AddBoolToObject(w, "power_save", !wifi_ps_none());

#if CONFIG_M2S_BOX_ZIGBEE_RCP
    cJSON *r = cJSON_AddObjectToObject(o, "rcp");
    cJSON_AddNumberToObject(r, "port", CONFIG_M2S_SPINEL_PORT);
    cJSON_AddBoolToObject(r, "listening", rs.listening);
    cJSON_AddBoolToObject(r, "connected", rs.connected);
    cJSON_AddStringToObject(r, "client", rs.connected ? rs.peer : "");
    cJSON_AddNumberToObject(r, "connected_s", (double)rs.connected_s);
    cJSON_AddNumberToObject(r, "sessions", rs.sessions);
    cJSON_AddNumberToObject(r, "rejected", rs.rejected);
    cJSON_AddNumberToObject(r, "overflows", rs.overflows);
    cJSON_AddNumberToObject(r, "resets", rs.resets);
    cJSON_AddNumberToObject(r, "rx_bytes", (double)rs.rx_bytes);
    cJSON_AddNumberToObject(r, "tx_bytes", (double)rs.tx_bytes);
    cJSON_AddNumberToObject(r, "tx_dropped", (double)rs.tx_dropped);
    cJSON_AddStringToObject(r, "last_end", rs.last_end ? rs.last_end : "");
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
    cJSON *z = cJSON_AddObjectToObject(o, "zigbee");
    cJSON_AddNumberToObject(z, "port", CONFIG_M2S_ZNCP_PORT);
    cJSON_AddBoolToObject(z, "listening", zs.listening);
    cJSON_AddBoolToObject(z, "connected", zs.connected);
    cJSON_AddStringToObject(z, "client", zs.connected ? zs.peer : "");
    cJSON_AddStringToObject(z, "link", zs.link);
    cJSON_AddNumberToObject(z, "connected_s", (double)zs.connected_s);
    cJSON_AddNumberToObject(z, "sessions", zs.sessions);
    cJSON_AddNumberToObject(z, "rejected", zs.rejected);
    cJSON_AddNumberToObject(z, "events", zs.events);
    cJSON_AddNumberToObject(z, "events_lost", zs.events_lost);
    cJSON_AddNumberToObject(z, "event_buffer", zs.event_buffer);
    cJSON_AddNumberToObject(z, "aps_rx", zs.aps_rx);
    cJSON_AddNumberToObject(z, "aps_tx", zs.aps_tx);
    cJSON_AddNumberToObject(z, "send_failed", zs.send_failed);
    cJSON_AddNumberToObject(z, "aps_confirmed", zs.aps_confirmed);
    cJSON_AddNumberToObject(z, "aps_timeout", zs.aps_timeout);
#if CONFIG_M2S_C5_5G_ONLY
    cJSON_AddBoolToObject(z, "coex_medium", zs.coex.ready);
    cJSON_AddBoolToObject(z, "coex_tx_active", zs.coex.medium);
    cJSON_AddNumberToObject(z, "coex_tx_total", zs.coex.total);
    cJSON_AddNumberToObject(z, "coex_tx_boosted", zs.coex.boosted);
    cJSON_AddNumberToObject(z, "coex_tx_break", zs.coex.breaks);
    cJSON_AddNumberToObject(z, "coex_tx_boosted_break", zs.coex.boosted_breaks);
#endif
    cJSON_AddNumberToObject(z, "aps_rejected", zs.aps_rejected);
    cJSON_AddNumberToObject(z, "last_aps_error", zs.last_aps_error);
    cJSON_AddStringToObject(z, "last_end", zs.last_end ? zs.last_end : "");
    static const char *const k_net[] = {"none", "forming", "up"};
    cJSON_AddStringToObject(z, "network", zs.net_state < 3 ? k_net[zs.net_state] : "unknown");
    cJSON_AddNumberToObject(z, "permit_s", zs.permit_left);
    uint32_t z2s_id;
    const char *z2s = zncp_z2s_status(&z2s_id);
    if (z2s) {
        cJSON_AddStringToObject(z, "z2s", z2s);
        if (z2s_id) {
            char id[9];
            snprintf(id, sizeof(id), "%08lx", (unsigned long)z2s_id);
            cJSON_AddStringToObject(z, "z2s_id", id);
        }
    }
    if (zn_ok && zn.state == 2) {
        cJSON_AddNumberToObject(z, "channel", zn.channel);
        cJSON_AddNumberToObject(z, "panid", zn.pan_id);
        cJSON_AddStringToObject(z, "ext_panid", zn.ext_pan);
        cJSON_AddNumberToObject(z, "neighbors", zn.neighbors);
        cJSON_AddNumberToObject(z, "children", zn.children);
    }
#else
    cJSON *t = cJSON_AddObjectToObject(o, "thread");
    cJSON_AddStringToObject(t, "role", ts.role);
    cJSON_AddBoolToObject(t, "has_dataset", ts.has_dataset);
    cJSON_AddBoolToObject(t, "br_started", ts.br_started);
    if (ts.has_dataset) {
        cJSON_AddNumberToObject(t, "channel", ts.channel);
        cJSON_AddNumberToObject(t, "panid", ts.panid);
        cJSON_AddStringToObject(t, "ext_panid", ts.ext_panid);
        cJSON_AddStringToObject(t, "network_name", ts.network_name);
    }
    cJSON_AddNumberToObject(t, "rloc16", ts.rloc16);
    cJSON_AddNumberToObject(t, "partition_id", ts.partition_id);
    cJSON_AddNumberToObject(t, "leader_router_id", ts.leader_router_id);
    cJSON_AddNumberToObject(t, "neighbors", ts.neighbors);
    cJSON_AddNumberToObject(t, "children", ts.children);
    cJSON_AddNumberToObject(t, "routers", ts.routers);
    cJSON_AddStringToObject(t, "omr_prefix", ts.omr_prefix);
#endif

    cJSON *hp = cJSON_AddObjectToObject(o, "heap");
    cJSON_AddNumberToObject(hp, "free", esp_get_free_heap_size());
    cJSON_AddNumberToObject(hp, "min_free", esp_get_minimum_free_heap_size());

    cJSON *ota = cJSON_AddObjectToObject(o, "ota");
    const esp_partition_t *run = esp_ota_get_running_partition();
    esp_ota_img_states_t st = ESP_OTA_IMG_UNDEFINED;
    esp_ota_get_state_partition(run, &st);
    cJSON_AddStringToObject(ota, "running", run ? run->label : "");
    cJSON_AddBoolToObject(ota, "pending_verify", st == ESP_OTA_IMG_PENDING_VERIFY);
    cJSON_AddNumberToObject(ota, "security_version", ota_security_version());
    return send_cjson(req, "200 OK", o);
}

static esp_err_t h_claim_get(httpd_req_t *req)
{
    CHECK_HOST(req);
    char hdr[128];
    int has = get_auth_header(req, hdr, sizeof(hdr));
    cJSON *o = cJSON_CreateObject();
    if (has != 0) {
        m2s_auth_result_t r = auth_check_header(has == 1 ? hdr : NULL);
        if (r == M2S_AUTH_STORAGE_FAILED) {
            memset(hdr, 0, sizeof(hdr));
            cJSON_Delete(o);
            return send_error(req, "500 Internal Server Error", "storage_failed");
        }
        cJSON_AddBoolToObject(o, "token_valid", r == M2S_AUTH_OK || r == M2S_AUTH_OK_COMMIT);
    } else {
        cJSON_AddNullToObject(o, "token_valid");
    }
    memset(hdr, 0, sizeof(hdr));
    cJSON_AddBoolToObject(o, "claimed", auth_is_claimed());
    cJSON_AddBoolToObject(o, "claim_pending", auth_is_pending());
    cJSON_AddNumberToObject(o, "claim_window_s", (double)auth_window_left_s());
    return send_cjson(req, "200 OK", o);
}

static esp_err_t h_claim_post(httpd_req_t *req)
{
    CHECK_HOST(req);
    uint8_t peer[16];
    sock_addr(req, true, peer);  // bez adresu: zera - wszyscy tacy klienci dzielą jedno miejsce
    bool has_network = false;  // pudełko zigbee-rcp nie ma sieci (stan jest na serwerze)
#if CONFIG_M2S_BOX_ZIGBEE_NCP
    // Koordynator na układzie ma klucz sieci Zigbee - jak pudełko Thread: przejęcie tylko bez sieci.
    zncp_status_t zs;
    zncp_get_status(&zs);
    has_network = zs.net_state != 0;
#elif !CONFIG_M2S_BOX_ZIGBEE_RCP
    if (!thread_has_network(&has_network)) {
        return send_error(req, "503 Service Unavailable", "busy");
    }
#endif
    char tok[65];
    m2s_claim_result_t r = auth_claim(tok, peer, has_network);
    switch (r) {
    case M2S_CLAIM_OK: {
        char body[160];
        snprintf(body, sizeof(body), "{\"token\":\"%s\",\"confirm_within_s\":%d}", tok, CONFIG_M2S_CLAIM_PENDING_S);
        memset(tok, 0, sizeof(tok));
        esp_err_t e = send_json(req, "200 OK", body);
        memset(body, 0, sizeof(body));
        return e;
    }
    case M2S_CLAIM_ALREADY:
        return send_error(req, "409 Conflict", "already_claimed");
    case M2S_CLAIM_BUSY:
        return send_error(req, "409 Conflict", "claim_pending");
    case M2S_CLAIM_HAS_NETWORK:
        return send_error(req, "409 Conflict", "has_network");
    case M2S_CLAIM_RATE_LIMITED:
        return send_error(req, "429 Too Many Requests", "rate_limited");
    case M2S_CLAIM_CLOSED:
    default:
        return send_error(req, "403 Forbidden", "claim_window_closed");
    }
}

#if !CONFIG_M2S_BOX_ZIGBEE_RCP && !CONFIG_M2S_BOX_ZIGBEE_NCP
static esp_err_t h_dataset_get(httpd_req_t *req)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
    char hex[DATASET_HEX_MAX];
    esp_err_t e = thread_get_dataset_hex(hex, sizeof(hex));
    if (e == ESP_ERR_NOT_FOUND) {
        return send_error(req, "404 Not Found", "no_dataset");
    }
    if (e != ESP_OK) {
        return send_error(req, "503 Service Unavailable", "busy");
    }
    char body[DATASET_HEX_MAX + 32];
    snprintf(body, sizeof(body), "{\"active_tlvs\":\"%s\"}", hex);
    memset(hex, 0, sizeof(hex));
    e = send_json(req, "200 OK", body);
    memset(body, 0, sizeof(body));
    return e;
}

static const char *err_status(const char *code)
{
    if (!strcmp(code, "busy")) {
        return "503 Service Unavailable";
    }
    if (!strcmp(code, "dataset_exists")) {
        return "409 Conflict";
    }
    if (!strcmp(code, "ot_error") || !strcmp(code, "internal")) {
        return "500 Internal Server Error";
    }
    return "400 Bad Request";
}

static esp_err_t h_dataset_put(httpd_req_t *req)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
    char *body = malloc(BODY_MAX);
    if (!body) {
        return send_error(req, "500 Internal Server Error", "no_memory");
    }
    int n = read_body(req, body, BODY_MAX);
    if (n < 0) {
        free(body);
        return send_error(req, n == -1 ? "413 Payload Too Large" : "400 Bad Request",
                          n == -1 ? "body_too_large" : "receive_failed");
    }
    cJSON *j = m2s_json_depth_ok(body, (size_t)n, JSON_MAX_DEPTH) ? cJSON_Parse(body) : NULL;
    memset(body, 0, BODY_MAX);
    free(body);
    const cJSON *hex = j ? cJSON_GetObjectItemCaseSensitive(j, "active_tlvs") : NULL;
    if (!cJSON_IsString(hex)) {
        cJSON_Delete(j);
        return send_error(req, "400 Bad Request", "invalid_json");
    }
    uint8_t tlvs[254];
    int len = m2s_hex_decode(hex->valuestring, strlen(hex->valuestring), tlvs, sizeof(tlvs));
    memset(hex->valuestring, 0, strlen(hex->valuestring));
    cJSON_Delete(j);
    if (len <= 0) {
        return send_error(req, "400 Bad Request", "invalid_hex");
    }
    bool changed = false;
    const char *err = NULL;
    const char *role = "unknown";
    esp_err_t e = thread_set_dataset(tlvs, (size_t)len, &changed, &role, &err);
    memset(tlvs, 0, sizeof(tlvs));
    if (e != ESP_OK) {
        return send_error(req, err_status(err ? err : "internal"), err ? err : "internal");
    }
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "changed", changed);
    cJSON_AddStringToObject(o, "role", role);
    return send_cjson(req, "200 OK", o);
}

static m2s_field_kind_t field_kind(const cJSON *v)
{
    if (!v) {
        return M2S_FIELD_ABSENT;
    }
    if (cJSON_IsNull(v)) {
        return M2S_FIELD_NULL;
    }
    if (cJSON_IsNumber(v)) {
        return M2S_FIELD_NUMBER;
    }
    if (cJSON_IsString(v)) {
        return M2S_FIELD_STRING;
    }
    return M2S_FIELD_OTHER;
}

static esp_err_t h_form(httpd_req_t *req)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
    char *body = malloc(BODY_MAX);
    if (!body) {
        return send_error(req, "500 Internal Server Error", "no_memory");
    }
    int n = read_body(req, body, BODY_MAX);
    if (n < 0) {
        free(body);
        return send_error(req, n == -1 ? "413 Payload Too Large" : "400 Bad Request",
                          n == -1 ? "body_too_large" : "receive_failed");
    }
    int channel = 0;
    bool replace = false;
    char name[M2S_NETWORK_NAME_MAX + 1] = {0};
    bool has_name = false;
    const char *bad = NULL;
    if (n > 0) {
        cJSON *j = m2s_json_depth_ok(body, (size_t)n, JSON_MAX_DEPTH) ? cJSON_Parse(body) : NULL;
        if (!j || !cJSON_IsObject(j)) {
            bad = "invalid_json";
        } else {
            const cJSON *c = cJSON_GetObjectItemCaseSensitive(j, "channel");
            const cJSON *nm = cJSON_GetObjectItemCaseSensitive(j, "network_name");
            const cJSON *rp = cJSON_GetObjectItemCaseSensitive(j, "replace");
            m2s_field_kind_t nk = field_kind(nm);
            if (!m2s_form_channel(field_kind(c), cJSON_IsNumber(c) ? c->valuedouble : 0, &channel)) {
                bad = "invalid_channel";
            } else if (!m2s_form_network_name(nk, nk == M2S_FIELD_STRING ? nm->valuestring : NULL, &has_name)) {
                bad = "invalid_network_name";
            } else if (rp && !cJSON_IsBool(rp) && !cJSON_IsNull(rp)) {
                bad = "invalid_replace";
            } else {
                if (has_name) {
                    strlcpy(name, nm->valuestring, sizeof(name));
                }
                replace = cJSON_IsTrue(rp);
            }
        }
        cJSON_Delete(j);
    }
    free(body);
    if (bad) {
        return send_error(req, "400 Bad Request", bad);
    }
    // Czy sieć już jest - rozstrzyga thread_form pod blokadą stosu (nie osobny odczyt stanu).
    char hex[DATASET_HEX_MAX];
    const char *err = NULL;
    const char *role = "unknown";
    esp_err_t e = thread_form(channel, has_name ? name : NULL, replace, hex, sizeof(hex), &role, &err);
    if (e != ESP_OK) {
        return send_error(req, err_status(err ? err : "internal"), err ? err : "internal");
    }
    char out[DATASET_HEX_MAX + 64];
    snprintf(out, sizeof(out), "{\"active_tlvs\":\"%s\",\"role\":\"%s\"}", hex, role);
    memset(hex, 0, sizeof(hex));
    e = send_json(req, "200 OK", out);
    memset(out, 0, sizeof(out));
    return e;
}

static esp_err_t h_diag(httpd_req_t *req)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
    char *txt = thread_diagnostics_json();
    if (!txt) {
        return send_error(req, "503 Service Unavailable", "busy");
    }
    esp_err_t e = send_json(req, "200 OK", txt);
    cJSON_free(txt);
    return e;
}
#endif

#if CONFIG_M2S_BOX_ZIGBEE_NCP
static bool valid_z2s_bytes(const uint8_t *bytes, size_t len)
{
    uint8_t any_set = 0, any_clear = 0;
    for (size_t i = 0; i < len; ++i) {
        any_set |= bytes[i];
        any_clear |= (uint8_t)~bytes[i];
    }
    return any_set && any_clear;
}

static esp_err_t h_z2s_import(httpd_req_t *req)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
    enum { HEADER_LEN = 4 + 1 + 8, BODY_LEN = HEADER_LEN + Z2S_IMAGE_LEN };
    if (req->content_len != BODY_LEN) {
        return send_error(req, "400 Bad Request", "invalid_length");
    }
    const esp_partition_t *running = esp_ota_get_running_partition();
    const esp_partition_t *boot = esp_ota_get_boot_partition();
    esp_ota_img_states_t state;
    if (s_reboot_queued || zncp_z2s_busy() || !running || !boot || running->address != boot->address ||
        (esp_ota_get_state_partition(running, &state) == ESP_OK &&
         (state == ESP_OTA_IMG_NEW || state == ESP_OTA_IMG_PENDING_VERIFY))) {
        return send_error(req, "409 Conflict", "busy");
    }
    uint8_t *body = malloc(BODY_LEN + 1);
    if (!body) {
        return send_error(req, "503 Service Unavailable", "no_memory");
    }
    int received = read_body(req, (char *)body, BODY_LEN + 1);
    if (received != BODY_LEN) {
        mbedtls_platform_zeroize(body, BODY_LEN + 1);
        free(body);
        send_error(req, "400 Bad Request", "receive_failed");
        return ESP_FAIL;
    }
    uint32_t id = (uint32_t)body[0] << 24 | (uint32_t)body[1] << 16 | (uint32_t)body[2] << 8 | body[3];
    const uint8_t *ieee = body + 5;
    const uint8_t *image = body + HEADER_LEN;
    esp_err_t e = ESP_ERR_INVALID_ARG;
    if (id && body[4] <= 1 && valid_z2s_bytes(ieee, 8) && valid_z2s_bytes(image, Z2S_IMAGE_LEN)) {
        e = zncp_stage_z2s(id, body[4] == 1, ieee, image);
    }
    mbedtls_platform_zeroize(body, BODY_LEN + 1);
    free(body);
    switch (e) {
    case ESP_OK:
        s_reboot_queued = true;
        e = send_json(req, "200 OK", "{\"ok\":true}");
        ota_schedule_reboot(1000);
        return e;
    case ESP_ERR_INVALID_ARG:
        return send_error(req, "400 Bad Request", "invalid_backup");
    case ESP_ERR_INVALID_STATE:
        return send_error(req, "409 Conflict", "network_exists");
    case ESP_ERR_NOT_SUPPORTED:
        return send_error(req, "409 Conflict", "unsupported_layout");
    case ESP_ERR_TIMEOUT:
        return send_error(req, "409 Conflict", "busy");
    default:
        return send_error(req, "500 Internal Server Error", "storage_failed");
    }
}
#endif

static esp_err_t h_ota(httpd_req_t *req)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
#if CONFIG_M2S_BOX_ZIGBEE_NCP
    if (s_reboot_queued || zncp_z2s_busy()) {
        return send_error(req, "409 Conflict", "busy");
    }
#endif
    char version[33] = {0};
    const char *err = NULL;
    esp_err_t e = ota_handle_upload(req, version, sizeof(version), &err);
    if (e != ESP_OK) {
        return send_error(req, "400 Bad Request", err ? err : "ota_failed");
    }
    cJSON *o = cJSON_CreateObject();
    cJSON_AddStringToObject(o, "version", version);
    cJSON_AddBoolToObject(o, "rebooting", true);
#if CONFIG_M2S_BOX_ZIGBEE_NCP
    s_reboot_queued = true;
#endif
    send_cjson(req, "200 OK", o);
    ota_schedule_reboot(1500);
    return ESP_OK;
}

#if CONFIG_M2S_XIAO_EXTERNAL_ANTENNA
static esp_err_t antenna_request(httpd_req_t *req, bool confirm)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
    char body[160];
    int n = read_body(req, body, sizeof(body));
    if (n < 0) {
        return send_error(req, n == -1 ? "413 Payload Too Large" : "400 Bad Request",
                          n == -1 ? "body_too_large" : "receive_failed");
    }
    // Dwa stałe pola ASCII. Bez sekwencji ucieczki, powtórzonych kluczy i danych po obiekcie.
    cJSON *j = !memchr(body, 0, n) && !strchr(body, '\\') && m2s_json_depth_ok(body, n, JSON_MAX_DEPTH)
                   ? cJSON_ParseWithOpts(body, NULL, true) : NULL;
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(j, "trial_id");
    const cJSON *active = cJSON_GetObjectItemCaseSensitive(j, "active");
    bool external = cJSON_IsString(active) && !strcmp(active->valuestring, "external");
    bool internal = cJSON_IsString(active) && !strcmp(active->valuestring, "internal");
    bool valid = cJSON_IsObject(j) && cJSON_GetArraySize(j) == (confirm ? 1 : 2)
                 && cJSON_IsNumber(id) && id->valueint > 0 && id->valuedouble == id->valueint
                 && (confirm || internal || external);
    uint32_t trial_id = valid ? (uint32_t)id->valueint : 0;
    cJSON_Delete(j);
    if (!valid) {
        return send_error(req, "400 Bad Request", "invalid_antenna");
    }
    esp_err_t err = confirm ? antenna_confirm(trial_id) : antenna_trial(external, trial_id);
    if (err == ESP_ERR_INVALID_STATE) {
        return send_error(req, "409 Conflict", "antenna_trial_mismatch");
    }
    if (err != ESP_OK) {
        return send_error(req, "500 Internal Server Error", "storage_failed");
    }
    return send_json(req, "200 OK", "{\"ok\":true}");
}

static esp_err_t h_antenna(httpd_req_t *req)
{
    return antenna_request(req, false);
}

static esp_err_t h_antenna_confirm(httpd_req_t *req)
{
    return antenna_request(req, true);
}
#endif

static esp_err_t h_reboot(httpd_req_t *req)
{
    CHECK_HOST(req);
    if (!require_auth(req)) {
        return ESP_OK;
    }
#if CONFIG_M2S_BOX_ZIGBEE_NCP
    if (s_reboot_queued || zncp_z2s_busy()) {
        return send_error(req, "409 Conflict", "busy");
    }
    s_reboot_queued = true;
#endif
    send_json(req, "200 OK", "{\"rebooting\":true}");
    ota_schedule_reboot(1000);
    return ESP_OK;
}

static esp_err_t h_root(httpd_req_t *req)
{
    CHECK_HOST(req);
    char html[640];
#if CONFIG_M2S_BOX_ZIGBEE_RCP
    rcp_status_t rs;
    rcp_get_status(&rs);
    snprintf(html, sizeof(html),
             "<!doctype html><html lang=\"pl\"><meta charset=\"utf-8\"><title>%s</title>"
             "<body style=\"font-family:sans-serif\"><h1>%s</h1>"
             "<p>Radio Zigbee (802.15.4) dla Matter2Supla.</p><ul>"
             "<li>Firmware: %s (%s)</li><li>Serwer: %s</li><li>Właściciel: %s</li></ul>"
             "<p>Pudełko obsługuje łącznik Matter2Supla - tu nie ma nic do ustawiania. "
             "Stan: <a href=\"/api/status\">/api/status</a></p></body></html>",
             g_box.hostname, g_box.hostname, g_box.version, g_box.chip_family,
             rs.connected ? "połączony" : "niepołączony",
             auth_is_claimed() ? "łącznik przejął pudełko" : "brak (czeka na łącznik)");
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    return httpd_resp_sendstr(req, html);
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
    zncp_status_t zs;
    zncp_get_status(&zs);
    snprintf(html, sizeof(html),
             "<!doctype html><html lang=\"pl\"><meta charset=\"utf-8\"><title>%s</title>"
             "<body style=\"font-family:sans-serif\"><h1>%s</h1>"
             "<p>Koordynator Zigbee dla Matter2Supla.</p><ul>"
             "<li>Firmware: %s (%s)</li><li>Sieć Zigbee: %s</li><li>Łącznik: %s</li><li>Właściciel: %s</li></ul>"
             "<p>Pudełko obsługuje łącznik Matter2Supla - tu nie ma nic do ustawiania. "
             "Stan: <a href=\"/api/status\">/api/status</a></p></body></html>",
             g_box.hostname, g_box.hostname, g_box.version, g_box.chip_family,
             zs.net_state == 2 ? "działa" : zs.net_state == 1 ? "tworzenie" : "brak",
             zs.connected ? "połączony" : "niepołączony",
             auth_is_claimed() ? "łącznik przejął pudełko" : "brak (czeka na łącznik)");
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    return httpd_resp_sendstr(req, html);
#else
    thread_status_t ts;
    if (!thread_get_status(&ts)) {
        ts.role = "zajęty - odśwież za chwilę";
    }
    snprintf(html, sizeof(html),
             "<!doctype html><html lang=\"pl\"><meta charset=\"utf-8\"><title>%s</title>"
             "<body style=\"font-family:sans-serif\"><h1>%s</h1>"
             "<p>Router graniczny Thread dla Matter2Supla.</p><ul>"
             "<li>Firmware: %s (%s)</li><li>Thread: %s</li><li>Właściciel: %s</li></ul>"
             "<p>Pudełko obsługuje łącznik Matter2Supla - tu nie ma nic do ustawiania. "
             "Stan: <a href=\"/api/status\">/api/status</a></p></body></html>",
             g_box.hostname, g_box.hostname, g_box.version, g_box.chip_family, ts.role,
             auth_is_claimed() ? "łącznik przejął pudełko" : "brak (czeka na łącznik)");
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    return httpd_resp_sendstr(req, html);
#endif
}

/** Błędy zgłaszane przez sam serwer (zła metoda, za długi nagłówek...) też jako JSON {"error":...}. */
static const struct {
    httpd_err_code_t code;
    int status;
} k_server_errors[] = {
    {HTTPD_400_BAD_REQUEST, 400},       {HTTPD_404_NOT_FOUND, 404},
    {HTTPD_405_METHOD_NOT_ALLOWED, 405}, {HTTPD_408_REQ_TIMEOUT, 408},
    {HTTPD_411_LENGTH_REQUIRED, 411},   {HTTPD_414_URI_TOO_LONG, 414},
    {HTTPD_431_REQ_HDR_FIELDS_TOO_LARGE, 431}, {HTTPD_500_INTERNAL_SERVER_ERROR, 500},
    {HTTPD_501_METHOD_NOT_IMPLEMENTED, 501}, {HTTPD_505_VERSION_NOT_SUPPORTED, 505},
};

static esp_err_t h_server_error(httpd_req_t *req, httpd_err_code_t code)
{
    int status = 500;
    for (size_t i = 0; i < sizeof(k_server_errors) / sizeof(k_server_errors[0]); i++) {
        if (k_server_errors[i].code == code) {
            status = k_server_errors[i].status;
        }
    }
    send_error(req, m2s_http_status_line(status), m2s_http_error_code(status));
    // 404 i 405: zapytanie odczytane w całości (resztę treści serwer pomija), połączenie może trwać.
    // Pozostałe błędy przerywają odczyt w połowie - zamykamy połączenie jak domyślny obsługujący.
    return (status == 404 || status == 405) ? ESP_OK : ESP_FAIL;
}

esp_err_t http_api_start(void)
{
    if (!tls_cert_ready()) {
        // Bez certyfikatu nie ma API (zwykłego HTTP nie ma wcale); stan widać w konsoli (`status`).
        ESP_LOGE(TAG, "API HTTPS nie wystartuje: %s", tls_cert_state_text());
        return ESP_ERR_INVALID_STATE;
    }
    esp_err_t e;
    httpd_ssl_config_t cfg = HTTPD_SSL_CONFIG_DEFAULT();
    cfg.servercert = tls_cert_der(&cfg.servercert_len);
    cfg.prvtkey_pem = tls_key_der(&cfg.prvtkey_len);  // mbedTLS przyjmuje też DER
    cfg.port_secure = CONFIG_M2S_HTTPS_PORT;
    cfg.transport_mode = HTTPD_SSL_TRANSPORT_SECURE;
    cfg.session_tickets = false;
    cfg.httpd.max_uri_handlers = 12;
    // Uzgadnianie TLS (ECDHE + podpis ECDSA) idzie w zadaniu serwera - stos większy niż przy HTTP.
    cfg.httpd.stack_size = 10240;
    // Każda otwarta sesja TLS to bufory mbedTLS; łącznik trzyma jedną sesję (keep-alive).
    cfg.httpd.max_open_sockets = CONFIG_M2S_TLS_MAX_SESSIONS;
    cfg.httpd.lru_purge_enable = true;
    cfg.httpd.recv_wait_timeout = 10;
    cfg.httpd.send_wait_timeout = 10;
    e = httpd_ssl_start(&s_server, &cfg);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "nie udało się uruchomić serwera HTTPS: %s", esp_err_to_name(e));
        return e;
    }
    const httpd_uri_t uris[] = {
        {.uri = "/", .method = HTTP_GET, .handler = h_root},
        {.uri = "/api/status", .method = HTTP_GET, .handler = h_status},
        {.uri = "/api/claim", .method = HTTP_GET, .handler = h_claim_get},
        {.uri = "/api/claim", .method = HTTP_POST, .handler = h_claim_post},
#if !CONFIG_M2S_BOX_ZIGBEE_RCP && !CONFIG_M2S_BOX_ZIGBEE_NCP
        {.uri = "/api/thread/dataset", .method = HTTP_GET, .handler = h_dataset_get},
        {.uri = "/api/thread/dataset", .method = HTTP_PUT, .handler = h_dataset_put},
        {.uri = "/api/thread/form", .method = HTTP_POST, .handler = h_form},
        {.uri = "/api/thread/diagnostics", .method = HTTP_GET, .handler = h_diag},
#endif
#if CONFIG_M2S_BOX_ZIGBEE_NCP
        {.uri = "/api/zigbee/import-z2s", .method = HTTP_POST, .handler = h_z2s_import},
#endif
        {.uri = "/api/ota", .method = HTTP_POST, .handler = h_ota},
#if CONFIG_M2S_XIAO_EXTERNAL_ANTENNA
        {.uri = "/api/antenna", .method = HTTP_POST, .handler = h_antenna},
        {.uri = "/api/antenna/confirm", .method = HTTP_POST, .handler = h_antenna_confirm},
#endif
        {.uri = "/api/reboot", .method = HTTP_POST, .handler = h_reboot},
    };
    for (size_t i = 0; i < sizeof(uris) / sizeof(uris[0]); i++) {
        httpd_register_uri_handler(s_server, &uris[i]);
    }
    for (size_t i = 0; i < sizeof(k_server_errors) / sizeof(k_server_errors[0]); i++) {
        httpd_register_err_handler(s_server, k_server_errors[i].code, h_server_error);
    }
    s_running = true;
    ESP_LOGI(TAG, "API HTTPS na porcie %d", CONFIG_M2S_HTTPS_PORT);
    return ESP_OK;
}
