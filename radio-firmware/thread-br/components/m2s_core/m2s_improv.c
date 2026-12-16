// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_improv.h"

#include <string.h>

static const uint8_t k_magic[6] = {'I', 'M', 'P', 'R', 'O', 'V'};

static uint8_t sum8(const uint8_t *p, size_t n)
{
    uint32_t s = 0;
    for (size_t i = 0; i < n; i++) {
        s += p[i];
    }
    return (uint8_t)(s & 0xFF);
}

int improv_frame_need(const uint8_t *buf, size_t len)
{
    size_t check = len < sizeof(k_magic) ? len : sizeof(k_magic);
    if (memcmp(buf, k_magic, check) != 0) {
        return -1;
    }
    if (len < IMPROV_HEADER_LEN) {
        return 0;
    }
    size_t total = IMPROV_HEADER_LEN + (size_t)buf[8] + 1;
    return len >= total ? (int)total : 0;
}

int improv_parse_frame(const uint8_t *frame, size_t len, improv_frame_t *out)
{
    if (len < IMPROV_HEADER_LEN + 1 || memcmp(frame, k_magic, sizeof(k_magic)) != 0) {
        return IMPROV_ERR_INVALID_RPC;
    }
    if (frame[6] != IMPROV_SERIAL_VERSION) {
        return IMPROV_ERR_INVALID_RPC;
    }
    size_t data_len = frame[8];
    if (len != IMPROV_HEADER_LEN + data_len + 1) {
        return IMPROV_ERR_INVALID_RPC;
    }
    if (sum8(frame, len - 1) != frame[len - 1]) {
        return IMPROV_ERR_INVALID_RPC;
    }
    out->type = frame[7];
    out->data = frame + IMPROV_HEADER_LEN;
    out->data_len = (uint8_t)data_len;
    return IMPROV_ERR_NONE;
}

int improv_parse_rpc(const uint8_t *data, size_t len, improv_rpc_t *out)
{
    memset(out, 0, sizeof(*out));
    if (len < 2) {
        return IMPROV_ERR_INVALID_RPC;
    }
    size_t inner = data[1];
    if (inner != len - 2) {
        return IMPROV_ERR_INVALID_RPC;
    }
    out->command = data[0];
    if (out->command != IMPROV_CMD_WIFI_SETTINGS) {
        return IMPROV_ERR_NONE;
    }
    const uint8_t *p = data + 2;
    size_t rest = inner;
    if (rest < 1) {
        return IMPROV_ERR_INVALID_RPC;
    }
    size_t ssid_len = p[0];
    if (ssid_len < 1 || ssid_len > IMPROV_SSID_MAX || 1 + ssid_len + 1 > rest) {
        return IMPROV_ERR_INVALID_RPC;
    }
    size_t pass_len = p[1 + ssid_len];
    if (pass_len > IMPROV_PASS_MAX || 1 + ssid_len + 1 + pass_len != rest) {
        return IMPROV_ERR_INVALID_RPC;
    }
    memcpy(out->ssid, p + 1, ssid_len);
    memcpy(out->password, p + 2 + ssid_len, pass_len);
    // Bajt zerowy w środku nazwy albo hasła nie przejdzie do sterownika Wi-Fi - odrzucamy.
    if (strlen(out->ssid) != ssid_len || strlen(out->password) != pass_len) {
        improv_rpc_wipe(out);
        return IMPROV_ERR_INVALID_RPC;
    }
    return IMPROV_ERR_NONE;
}

size_t improv_build_frame(uint8_t *out, size_t cap, uint8_t type, const uint8_t *data, size_t data_len)
{
    size_t total = IMPROV_HEADER_LEN + data_len + 1;
    if (data_len > 255 || cap < total) {
        return 0;
    }
    memcpy(out, k_magic, sizeof(k_magic));
    out[6] = IMPROV_SERIAL_VERSION;
    out[7] = type;
    out[8] = (uint8_t)data_len;
    if (data_len) {
        memcpy(out + IMPROV_HEADER_LEN, data, data_len);
    }
    out[total - 1] = sum8(out, total - 1);
    return total;
}

size_t improv_build_rpc_result(uint8_t *out, size_t cap, uint8_t command, const char *const *strings, size_t count)
{
    if (cap < 2) {
        return 0;
    }
    size_t pos = 2;
    for (size_t i = 0; i < count; i++) {
        size_t n = strings[i] ? strlen(strings[i]) : 0;
        if (n > 255 || pos + 1 + n > cap || pos + 1 + n - 2 > 255) {
            return 0;
        }
        out[pos++] = (uint8_t)n;
        if (n) {
            memcpy(out + pos, strings[i], n);
        }
        pos += n;
    }
    out[0] = command;
    out[1] = (uint8_t)(pos - 2);
    return pos;
}

void improv_rpc_wipe(improv_rpc_t *rpc)
{
    volatile uint8_t *p = (volatile uint8_t *)rpc->password;
    for (size_t i = 0; i < sizeof(rpc->password); i++) {
        p[i] = 0;
    }
}
