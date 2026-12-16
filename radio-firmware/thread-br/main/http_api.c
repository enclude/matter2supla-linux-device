// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// API HTTP pudełka dla łącznika (kontrakt w README, wersja api=1). Bez tokenu dostępne są
// tylko: stan (GET /api/status), stan przejęcia (GET /api/claim), przejęcie (POST /api/claim)
// i strona główna. Wszystko, co dotyka datasetu (klucza sieci Thread) albo zmienia pudełko,
// wymaga nagłówka `Authorization: Bearer <token>`.

#include <stdio.h>
#include <string.h>

#include "box.h"
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "m2s_util.h"
#include "sdkconfig.h"

#define TAG "m2s_http"
#define BODY_MAX 1024
#define DATASET_HEX_MAX (254 * 2 + 1)

static httpd_handle_t s_server;
static volatile bool s_running;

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
    } else {
        httpd_resp_set_hdr(req, "WWW-Authenticate", "Bearer");
        send_error(req, "401 Unauthorized", "unauthorized");
    }
    return false;
}

/** Czyta całą treść (do cap-1 bajtów) z zerem na końcu. -1 = za duża, -2 = błąd odbioru. */
static int read_body(httpd_req_t *req, char *buf, size_t cap)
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
    thread_status_t ts;
    thread_get_status(&ts);
    char ip[16];
    wifi_ip4_str(ip, sizeof(ip));

    cJSON *o = cJSON_CreateObject();
    cJSON_AddNumberToObject(o, "api", M2S_API_VERSION);
    cJSON_AddStringToObject(o, "kind", M2S_KIND);
    cJSON_AddStringToObject(o, "fw", g_box.version);
    cJSON_AddStringToObject(o, "chip", g_box.chip);
    cJSON_AddStringToObject(o, "id", g_box.id);
    cJSON_AddStringToObject(o, "hostname", g_box.hostname);
    cJSON_AddNumberToObject(o, "uptime_s", (double)(box_now_ms() / 1000));
    cJSON_AddStringToObject(o, "reset_reason", reset_reason_str());
    cJSON_AddBoolToObject(o, "claimed", auth_is_claimed());
    cJSON_AddNumberToObject(o, "claim_window_s", (double)auth_window_left_s());

    cJSON *w = cJSON_AddObjectToObject(o, "wifi");
    cJSON_AddBoolToObject(w, "configured", wifi_has_credentials());
    cJSON_AddBoolToObject(w, "connected", wifi_is_connected());
    cJSON_AddNumberToObject(w, "rssi", wifi_rssi());
    cJSON_AddStringToObject(w, "ip", ip);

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

    cJSON *hp = cJSON_AddObjectToObject(o, "heap");
    cJSON_AddNumberToObject(hp, "free", esp_get_free_heap_size());
    cJSON_AddNumberToObject(hp, "min_free", esp_get_minimum_free_heap_size());

    cJSON *ota = cJSON_AddObjectToObject(o, "ota");
    const esp_partition_t *run = esp_ota_get_running_partition();
    esp_ota_img_states_t st = ESP_OTA_IMG_UNDEFINED;
    esp_ota_get_state_partition(run, &st);
    cJSON_AddStringToObject(ota, "running", run ? run->label : "");
    cJSON_AddBoolToObject(ota, "pending_verify", st == ESP_OTA_IMG_PENDING_VERIFY);
    return send_cjson(req, "200 OK", o);
}

static esp_err_t h_claim_get(httpd_req_t *req)
{
    char hdr[128];
    int has = get_auth_header(req, hdr, sizeof(hdr));
    cJSON *o = cJSON_CreateObject();
    if (has != 0) {
        m2s_auth_result_t r = auth_check_header(has == 1 ? hdr : NULL);
        cJSON_AddBoolToObject(o, "token_valid", r == M2S_AUTH_OK || r == M2S_AUTH_OK_COMMIT);
    } else {
        cJSON_AddNullToObject(o, "token_valid");
    }
    memset(hdr, 0, sizeof(hdr));
    cJSON_AddBoolToObject(o, "claimed", auth_is_claimed());
    cJSON_AddNumberToObject(o, "claim_window_s", (double)auth_window_left_s());
    return send_cjson(req, "200 OK", o);
}

static esp_err_t h_claim_post(httpd_req_t *req)
{
    char tok[65];
    m2s_claim_result_t r = auth_claim(tok);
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
    case M2S_CLAIM_CLOSED:
    default:
        return send_error(req, "403 Forbidden", "claim_window_closed");
    }
}

static esp_err_t h_dataset_get(httpd_req_t *req)
{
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
    if (!strcmp(code, "ot_error") || !strcmp(code, "internal")) {
        return "500 Internal Server Error";
    }
    return "400 Bad Request";
}

static esp_err_t h_dataset_put(httpd_req_t *req)
{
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
    cJSON *j = cJSON_Parse(body);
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
    esp_err_t e = thread_set_dataset(tlvs, (size_t)len, &changed, &err);
    memset(tlvs, 0, sizeof(tlvs));
    if (e != ESP_OK) {
        return send_error(req, err_status(err ? err : "internal"), err ? err : "internal");
    }
    thread_status_t ts;
    thread_get_status(&ts);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "changed", changed);
    cJSON_AddStringToObject(o, "role", ts.role);
    return send_cjson(req, "200 OK", o);
}

static esp_err_t h_form(httpd_req_t *req)
{
    if (!require_auth(req)) {
        return ESP_OK;
    }
    char body[256];
    int n = read_body(req, body, sizeof(body));
    if (n < 0) {
        return send_error(req, "400 Bad Request", n == -1 ? "body_too_large" : "receive_failed");
    }
    int channel = 0;
    bool replace = false;
    char name[17] = {0};
    bool has_name = false;
    if (n > 0) {
        cJSON *j = cJSON_Parse(body);
        if (!j || !cJSON_IsObject(j)) {
            cJSON_Delete(j);
            return send_error(req, "400 Bad Request", "invalid_json");
        }
        const cJSON *c = cJSON_GetObjectItemCaseSensitive(j, "channel");
        const cJSON *nm = cJSON_GetObjectItemCaseSensitive(j, "network_name");
        const cJSON *rp = cJSON_GetObjectItemCaseSensitive(j, "replace");
        if (cJSON_IsNumber(c)) {
            channel = c->valueint;
        }
        if (cJSON_IsString(nm)) {
            if (strlen(nm->valuestring) >= sizeof(name) || nm->valuestring[0] == '\0') {
                cJSON_Delete(j);
                return send_error(req, "400 Bad Request", "invalid_network_name");
            }
            strlcpy(name, nm->valuestring, sizeof(name));
            has_name = true;
        }
        replace = cJSON_IsTrue(rp);
        cJSON_Delete(j);
    }
    thread_status_t ts;
    thread_get_status(&ts);
    if (ts.has_dataset && !replace) {
        return send_error(req, "409 Conflict", "dataset_exists");
    }
    char hex[DATASET_HEX_MAX];
    const char *err = NULL;
    esp_err_t e = thread_form(channel, has_name ? name : NULL, hex, sizeof(hex), &err);
    if (e != ESP_OK) {
        return send_error(req, err_status(err ? err : "internal"), err ? err : "internal");
    }
    char out[DATASET_HEX_MAX + 32];
    snprintf(out, sizeof(out), "{\"active_tlvs\":\"%s\"}", hex);
    memset(hex, 0, sizeof(hex));
    e = send_json(req, "200 OK", out);
    memset(out, 0, sizeof(out));
    return e;
}

static esp_err_t h_diag(httpd_req_t *req)
{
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

static esp_err_t h_ota(httpd_req_t *req)
{
    if (!require_auth(req)) {
        return ESP_OK;
    }
    char version[33] = {0};
    const char *err = NULL;
    esp_err_t e = ota_handle_upload(req, version, sizeof(version), &err);
    if (e != ESP_OK) {
        return send_error(req, "400 Bad Request", err ? err : "ota_failed");
    }
    cJSON *o = cJSON_CreateObject();
    cJSON_AddStringToObject(o, "version", version);
    cJSON_AddBoolToObject(o, "rebooting", true);
    send_cjson(req, "200 OK", o);
    ota_schedule_reboot(1500);
    return ESP_OK;
}

static esp_err_t h_reboot(httpd_req_t *req)
{
    if (!require_auth(req)) {
        return ESP_OK;
    }
    send_json(req, "200 OK", "{\"rebooting\":true}");
    ota_schedule_reboot(1000);
    return ESP_OK;
}

static esp_err_t h_root(httpd_req_t *req)
{
    char html[640];
    thread_status_t ts;
    thread_get_status(&ts);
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
}

static esp_err_t h_404(httpd_req_t *req, httpd_err_code_t code)
{
    return send_error(req, "404 Not Found", "not_found");
}

esp_err_t http_api_start(void)
{
    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.server_port = CONFIG_M2S_HTTP_PORT;
    cfg.max_uri_handlers = 12;
    cfg.stack_size = 8192;
    cfg.max_open_sockets = 4;
    cfg.lru_purge_enable = true;
    cfg.recv_wait_timeout = 10;
    cfg.send_wait_timeout = 10;
    esp_err_t e = httpd_start(&s_server, &cfg);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "nie udało się uruchomić serwera HTTP: %s", esp_err_to_name(e));
        return e;
    }
    const httpd_uri_t uris[] = {
        {.uri = "/", .method = HTTP_GET, .handler = h_root},
        {.uri = "/api/status", .method = HTTP_GET, .handler = h_status},
        {.uri = "/api/claim", .method = HTTP_GET, .handler = h_claim_get},
        {.uri = "/api/claim", .method = HTTP_POST, .handler = h_claim_post},
        {.uri = "/api/thread/dataset", .method = HTTP_GET, .handler = h_dataset_get},
        {.uri = "/api/thread/dataset", .method = HTTP_PUT, .handler = h_dataset_put},
        {.uri = "/api/thread/form", .method = HTTP_POST, .handler = h_form},
        {.uri = "/api/thread/diagnostics", .method = HTTP_GET, .handler = h_diag},
        {.uri = "/api/ota", .method = HTTP_POST, .handler = h_ota},
        {.uri = "/api/reboot", .method = HTTP_POST, .handler = h_reboot},
    };
    for (size_t i = 0; i < sizeof(uris) / sizeof(uris[0]); i++) {
        httpd_register_uri_handler(s_server, &uris[i]);
    }
    httpd_register_err_handler(s_server, HTTPD_404_NOT_FOUND, h_404);
    s_running = true;
    ESP_LOGI(TAG, "API HTTP na porcie %d", CONFIG_M2S_HTTP_PORT);
    return ESP_OK;
}
