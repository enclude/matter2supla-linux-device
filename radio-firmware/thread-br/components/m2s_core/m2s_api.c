// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_api.h"

#include <string.h>

bool m2s_form_channel(m2s_field_kind_t kind, double value, int *channel)
{
    if (kind == M2S_FIELD_ABSENT || kind == M2S_FIELD_NULL) {
        *channel = 0;
        return true;
    }
    if (kind != M2S_FIELD_NUMBER || value < 11 || value > 26 || value != (double)(int)value) {
        return false;
    }
    *channel = (int)value;
    return true;
}

bool m2s_form_network_name(m2s_field_kind_t kind, const char *value, bool *use_name)
{
    *use_name = false;
    if (kind == M2S_FIELD_ABSENT || kind == M2S_FIELD_NULL) {
        return true;
    }
    if (kind != M2S_FIELD_STRING || !value) {
        return false;
    }
    size_t n = strlen(value);
    if (n < 1 || n > M2S_NETWORK_NAME_MAX) {
        return false;
    }
    *use_name = true;
    return true;
}

static const struct {
    int status;
    const char *code;
    const char *line;
} k_errors[] = {
    {400, "bad_request", "400 Bad Request"},
    {401, "unauthorized", "401 Unauthorized"},
    {403, "forbidden", "403 Forbidden"},
    {404, "not_found", "404 Not Found"},
    {405, "method_not_allowed", "405 Method Not Allowed"},
    {408, "request_timeout", "408 Request Timeout"},
    {411, "length_required", "411 Length Required"},
    {413, "body_too_large", "413 Payload Too Large"},
    {414, "uri_too_long", "414 URI Too Long"},
    {421, "bad_host", "421 Misdirected Request"},
    {429, "rate_limited", "429 Too Many Requests"},
    {431, "header_too_large", "431 Request Header Fields Too Large"},
    {500, "internal", "500 Internal Server Error"},
    {501, "not_implemented", "501 Not Implemented"},
    {503, "busy", "503 Service Unavailable"},
    {505, "http_version_not_supported", "505 HTTP Version Not Supported"},
};

const char *m2s_http_error_code(int status)
{
    for (size_t i = 0; i < sizeof(k_errors) / sizeof(k_errors[0]); i++) {
        if (k_errors[i].status == status) {
            return k_errors[i].code;
        }
    }
    return "internal";
}

const char *m2s_http_status_line(int status)
{
    for (size_t i = 0; i < sizeof(k_errors) / sizeof(k_errors[0]); i++) {
        if (k_errors[i].status == status) {
            return k_errors[i].line;
        }
    }
    return "500 Internal Server Error";
}

bool m2s_json_depth_ok(const char *s, size_t len, int max_depth)
{
    int depth = 0;
    bool in_str = false;
    bool esc = false;
    for (size_t i = 0; i < len; i++) {
        char c = s[i];
        if (in_str) {
            if (esc) {
                esc = false;
            } else if (c == '\\') {
                esc = true;
            } else if (c == '"') {
                in_str = false;
            }
        } else if (c == '"') {
            in_str = true;
        } else if (c == '[' || c == '{') {
            if (++depth > max_depth) {
                return false;
            }
        } else if ((c == ']' || c == '}') && depth > 0) {
            depth--;
        }
    }
    return true;
}

bool m2s_rate_take(m2s_rate_t *r, int64_t now_ms, int capacity, int64_t refill_ms)
{
    if (!r->started) {
        r->started = true;
        r->tokens = capacity;
        r->last_ms = now_ms;
    }
    if (refill_ms > 0 && now_ms > r->last_ms) {
        int64_t add = (now_ms - r->last_ms) / refill_ms;
        if (add > 0) {
            r->tokens = (r->tokens + add > capacity) ? capacity : (int)(r->tokens + add);
            r->last_ms += add * refill_ms;
        }
    }
    if (r->tokens >= capacity) {
        r->last_ms = now_ms;  // pełny kubełek - odliczanie od teraz
    }
    if (r->tokens <= 0) {
        return false;
    }
    r->tokens--;
    return true;
}

m2s_ota_action_t m2s_ota_decide(const m2s_ota_inputs_t *in, int64_t min_uptime_ms, int64_t soak_ms,
                                int64_t deadline_ms)
{
    bool past_deadline = in->now_ms >= deadline_ms;
    if (in->now_ms < min_uptime_ms) {
        return M2S_OTA_WAIT;
    }
    if (!in->wifi_configured) {
        if (in->local_ok && in->now_ms >= soak_ms) {
            return M2S_OTA_CONFIRM;
        }
        return past_deadline ? M2S_OTA_ROLLBACK : M2S_OTA_WAIT;
    }
    bool wifi_up = in->wifi_up_since_ms >= 0;
    if (in->local_ok && wifi_up &&
        (in->owner_request_seen || in->now_ms - in->wifi_up_since_ms >= soak_ms)) {
        return M2S_OTA_CONFIRM;
    }
    return past_deadline ? M2S_OTA_ROLLBACK : M2S_OTA_WAIT;
}
