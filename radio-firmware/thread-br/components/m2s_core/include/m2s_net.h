// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Sprawdzanie nagłówków Host i Origin (ochrona przed DNS rebinding i zapytaniami z obcych
// stron w przeglądarce). Pudełko przyjmuje tylko zapytania skierowane na swój adres IP albo
// swoją nazwę `.local`; zapytanie z nagłówkiem Origin musi pochodzić z takiego samego adresu.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define M2S_NET_MAX_IP6 6

typedef struct {
    const char *hostname;               // np. "m2s-radio-a1b2c3" (bez ".local")
    uint16_t port;                      // port serwera HTTP
    bool has_ip4;
    uint8_t ip4[4];
    int ip6_count;
    uint8_t ip6[M2S_NET_MAX_IP6][16];
} m2s_net_ids_t;

/** Ścisły zapis IPv4 „a.b.c.d” (bez zer wiodących, bez skrótów). */
bool m2s_parse_ip4(const char *s, size_t len, uint8_t out[4]);

/** Zapis IPv6 (RFC 4291, także „::” i końcowe IPv4), bez strefy i nawiasów. */
bool m2s_parse_ip6(const char *s, size_t len, uint8_t out[16]);

/**
 * Wartość nagłówka Host: „adres-IPv4[:port]”, „[IPv6[%strefa]][:port]” albo
 * „nazwa[.local][.][:port]”. Port, jeśli podany, musi być portem serwera.
 */
bool m2s_host_ok(const char *host, const m2s_net_ids_t *ids);

/** Wartość nagłówka Origin: tylko „https://<to, co przyjmuje m2s_host_ok>”. „null” = odrzucone. */
bool m2s_origin_ok(const char *origin, const m2s_net_ids_t *ids);

#ifdef __cplusplus
}
#endif
