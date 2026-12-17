// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_prove.h"

#include <string.h>

#include "m2s_sha256.h"
#include "m2s_util.h"

#define PREFIX "m2s-prove-v1\n"

static size_t bounded_len(const char *s, size_t max)
{
    size_t n = 0;
    while (n < max && s[n]) {
        n++;
    }
    return n;
}

bool m2s_prove_nonce(const char *nonce, char *out, size_t cap)
{
    if (!nonce || cap < M2S_PROVE_NONCE_MAX + 1) {
        return false;
    }
    size_t n = strlen(nonce);
    if (n < M2S_PROVE_NONCE_MIN || n > M2S_PROVE_NONCE_MAX || n % 2) {
        return false;
    }
    for (size_t i = 0; i < n; i++) {
        char c = nonce[i];
        if (c >= 'A' && c <= 'F') {
            c = (char)(c - 'A' + 'a');
        }
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
            return false;
        }
        out[i] = c;
    }
    out[n] = '\0';
    return true;
}

void m2s_prove_compute(const uint8_t key_hash[32], const char *id, const char *nonce_lower,
                       char out_hex[M2S_PROVE_HEX_LEN + 1])
{
    char msg[sizeof(PREFIX) + 16 + 1 + M2S_PROVE_NONCE_MAX + 1];
    size_t len = 0;
    size_t idl = bounded_len(id, 16);
    size_t nl = bounded_len(nonce_lower, M2S_PROVE_NONCE_MAX);
    memcpy(msg, PREFIX, sizeof(PREFIX) - 1);
    len = sizeof(PREFIX) - 1;
    memcpy(msg + len, id, idl);
    len += idl;
    msg[len++] = '\n';
    memcpy(msg + len, nonce_lower, nl);
    len += nl;
    uint8_t mac[M2S_SHA256_LEN];
    m2s_hmac_sha256(key_hash, 32, msg, len, mac);
    m2s_hex_encode(mac, sizeof(mac), out_hex, M2S_PROVE_HEX_LEN + 1);
    memset(mac, 0, sizeof(mac));
}
