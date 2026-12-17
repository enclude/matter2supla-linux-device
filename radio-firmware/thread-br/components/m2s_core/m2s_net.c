// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_net.h"

#include <string.h>

static int hexval(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    return -1;
}

static char lower(char c)
{
    return (c >= 'A' && c <= 'Z') ? (char)(c - 'A' + 'a') : c;
}

bool m2s_parse_ip4(const char *s, size_t len, uint8_t out[4])
{
    size_t i = 0;
    for (int part = 0; part < 4; part++) {
        if (part > 0) {
            if (i >= len || s[i] != '.') {
                return false;
            }
            i++;
        }
        size_t start = i;
        unsigned v = 0;
        while (i < len && s[i] >= '0' && s[i] <= '9' && i - start < 3) {
            v = v * 10 + (unsigned)(s[i] - '0');
            i++;
        }
        size_t digits = i - start;
        if (digits == 0 || v > 255 || (digits > 1 && s[start] == '0')) {
            return false;
        }
        out[part] = (uint8_t)v;
    }
    return i == len;
}

bool m2s_parse_ip6(const char *s, size_t len, uint8_t out[16])
{
    uint16_t words[8] = {0};
    int n = 0;          // liczba słów przed i po „::” razem
    int gap = -1;       // indeks, w którym jest „::”
    size_t i = 0;
    if (len >= 2 && s[0] == ':' && s[1] == ':') {
        gap = 0;
        i = 2;
        if (i == len) {
            memset(out, 0, 16);
            return true;
        }
    } else if (len > 0 && s[0] == ':') {
        return false;
    }
    while (i < len) {
        if (n >= 8) {
            return false;
        }
        size_t start = i;
        unsigned v = 0;
        while (i < len && hexval(s[i]) >= 0 && i - start < 4) {
            v = v * 16 + (unsigned)hexval(s[i]);
            i++;
        }
        if (i < len && s[i] == '.') {
            // Końcowy adres IPv4 zajmuje dwa słowa
            uint8_t v4[4];
            if (n > 6 || !m2s_parse_ip4(s + start, len - start, v4)) {
                return false;
            }
            words[n++] = (uint16_t)(v4[0] << 8 | v4[1]);
            words[n++] = (uint16_t)(v4[2] << 8 | v4[3]);
            i = len;
            break;
        }
        if (i == start) {
            return false;
        }
        words[n++] = (uint16_t)v;
        if (i == len) {
            break;
        }
        if (s[i] != ':') {
            return false;
        }
        i++;
        if (i < len && s[i] == ':') {
            if (gap >= 0) {
                return false;
            }
            gap = n;
            i++;
            if (i == len) {
                break;
            }
        } else if (i == len) {
            return false;  // kończy się pojedynczym „:”
        }
    }
    if (gap < 0 && n != 8) {
        return false;
    }
    if (gap >= 0 && n > 7) {
        return false;
    }
    uint16_t full[8] = {0};
    if (gap < 0) {
        memcpy(full, words, sizeof(full));
    } else {
        int tail = n - gap;
        memcpy(full, words, (size_t)gap * sizeof(uint16_t));
        memcpy(full + 8 - tail, words + gap, (size_t)tail * sizeof(uint16_t));
    }
    for (int k = 0; k < 8; k++) {
        out[2 * k] = (uint8_t)(full[k] >> 8);
        out[2 * k + 1] = (uint8_t)full[k];
    }
    return true;
}

static bool port_ok(const char *s, size_t len, uint16_t port)
{
    if (len == 0 || len > 5) {
        return false;
    }
    unsigned v = 0;
    for (size_t i = 0; i < len; i++) {
        if (s[i] < '0' || s[i] > '9') {
            return false;
        }
        v = v * 10 + (unsigned)(s[i] - '0');
    }
    return v == port;
}

static bool name_ok(const char *s, size_t len, const char *hostname)
{
    if (len > 0 && s[len - 1] == '.') {
        len--;  // nazwa z kropką na końcu („...local.”)
    }
    size_t hl = strlen(hostname);
    if (len != hl && len != hl + 6) {
        return false;
    }
    for (size_t i = 0; i < hl; i++) {
        if (lower(s[i]) != lower(hostname[i])) {
            return false;
        }
    }
    if (len == hl) {
        return true;
    }
    static const char suffix[] = ".local";
    for (size_t i = 0; i < 6; i++) {
        if (lower(s[hl + i]) != suffix[i]) {
            return false;
        }
    }
    return true;
}

static bool authority_ok(const char *s, size_t len, const m2s_net_ids_t *ids)
{
    if (len == 0) {
        return false;
    }
    if (s[0] == '[') {
        const char *end = memchr(s, ']', len);
        if (!end) {
            return false;
        }
        size_t inner = (size_t)(end - s) - 1;
        const char *zone = memchr(s + 1, '%', inner);
        size_t alen = zone ? (size_t)(zone - (s + 1)) : inner;
        uint8_t a[16];
        if (!m2s_parse_ip6(s + 1, alen, a)) {
            return false;
        }
        size_t rest = len - (size_t)(end - s) - 1;
        if (rest > 0 && (end[1] != ':' || !port_ok(end + 2, rest - 1, ids->port))) {
            return false;
        }
        for (int k = 0; k < ids->ip6_count && k < M2S_NET_MAX_IP6; k++) {
            if (memcmp(a, ids->ip6[k], 16) == 0) {
                return true;
            }
        }
        return false;
    }
    const char *colon = memchr(s, ':', len);
    size_t hlen = len;
    if (colon) {
        hlen = (size_t)(colon - s);
        if (memchr(colon + 1, ':', len - hlen - 1) || !port_ok(colon + 1, len - hlen - 1, ids->port)) {
            return false;  // IPv6 bez nawiasów albo zły port
        }
    }
    uint8_t a4[4];
    if (m2s_parse_ip4(s, hlen, a4)) {
        return ids->has_ip4 && memcmp(a4, ids->ip4, 4) == 0;
    }
    return ids->hostname && ids->hostname[0] && name_ok(s, hlen, ids->hostname);
}

bool m2s_host_ok(const char *host, const m2s_net_ids_t *ids)
{
    return host && authority_ok(host, strlen(host), ids);
}

bool m2s_origin_ok(const char *origin, const m2s_net_ids_t *ids)
{
    static const char scheme[] = "https://";
    if (!origin) {
        return false;
    }
    size_t len = strlen(origin);
    if (len <= sizeof(scheme) - 1) {
        return false;
    }
    for (size_t i = 0; i < sizeof(scheme) - 1; i++) {
        if (lower(origin[i]) != scheme[i]) {
            return false;
        }
    }
    const char *auth = origin + sizeof(scheme) - 1;
    size_t alen = len - (sizeof(scheme) - 1);
    if (alen > 0 && auth[alen - 1] == '/') {
        alen--;  // niektóre klienty dopisują „/”
    }
    if (memchr(auth, '/', alen) || memchr(auth, '@', alen)) {
        return false;
    }
    return authority_ok(auth, alen, ids);
}
