// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Dowód posiadania tokenu (GET /api/prove) - pudełko pokazuje, że zna skrót tokenu łącznika,
// zanim łącznik wyśle mu sam token. Specyfikacja w README („Dowód tokenu”):
//
//   key   = SHA-256(token)            token = 64 małe cyfry hex jako ASCII (tak jak w NVS)
//   msg   = "m2s-prove-v1\n" || id || "\n" || nonce      (ASCII, nonce małymi literami)
//   proof = hex(HMAC-SHA256(key, msg)), małe litery
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define M2S_PROVE_NONCE_MIN 32  // znaki hex (16 bajtów)
#define M2S_PROVE_NONCE_MAX 64  // znaki hex (32 bajty)
#define M2S_PROVE_HEX_LEN 64

/**
 * Sprawdza nonce (32-64 cyfr hex, parzysta liczba, wielkość liter dowolna) i zapisuje go
 * małymi literami do `out` (pojemność co najmniej M2S_PROVE_NONCE_MAX + 1).
 */
bool m2s_prove_nonce(const char *nonce, char *out, size_t cap);

/** Dowód dla `key_hash` (SHA-256 tokenu), identyfikatora pudełka i znormalizowanego nonce. */
void m2s_prove_compute(const uint8_t key_hash[32], const char *id, const char *nonce_lower,
                       char out_hex[M2S_PROVE_HEX_LEN + 1]);

#ifdef __cplusplus
}
#endif
