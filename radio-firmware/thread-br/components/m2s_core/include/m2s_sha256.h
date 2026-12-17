// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// SHA-256 (FIPS 180-4) i HMAC-SHA256 (RFC 2104) w czystym C - ten sam kod działa w firmware
// i w testach na komputerze (wektory FIPS i RFC 4231 w test/test_core.c). Bez gałęzi zależnych
// od danych, więc czas nie zależy od klucza.
#pragma once

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define M2S_SHA256_LEN 32

typedef struct {
    uint32_t h[8];
    uint64_t len;        // bajty
    uint8_t buf[64];
    size_t used;
} m2s_sha256_t;

void m2s_sha256_init(m2s_sha256_t *c);
void m2s_sha256_update(m2s_sha256_t *c, const void *data, size_t n);
void m2s_sha256_final(m2s_sha256_t *c, uint8_t out[M2S_SHA256_LEN]);
void m2s_sha256(const void *data, size_t n, uint8_t out[M2S_SHA256_LEN]);

/** HMAC-SHA256 (klucz dowolnej długości). */
void m2s_hmac_sha256(const uint8_t *key, size_t key_len, const void *msg, size_t msg_len,
                     uint8_t out[M2S_SHA256_LEN]);

#ifdef __cplusplus
}
#endif
