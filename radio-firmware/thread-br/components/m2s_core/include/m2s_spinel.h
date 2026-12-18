// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Pudełko Zigbee (radio 802.15.4 jako RCP po sieci): czysty C bez ESP-IDF, testowany na komputerze.
//  - bufor cykliczny bajtów (strumień Spinel/HDLC z radia do łącznika),
//  - kodowanie ramki HDLC tak jak OpenThread (src/lib/hdlc/hdlc.cpp): FCS-16 (CRC-16/X.25),
//    znaki ucieczki 0x7E, 0x7D, 0x11, 0x13, 0xF8,
//  - ramka Spinel `CMD_RESET` (reset stosu radia) - pudełko podaje ją radiu samo po rozłączeniu klienta,
//  - pierwsza linia połączenia: „M2S-SPINEL 1 <token>”.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define M2S_SPINEL_HELLO_MAX 128  // najdłuższa pierwsza linia (z '\n')
#define M2S_SPINEL_TOKEN_LEN 64

typedef struct {
    uint8_t *buf;
    size_t cap;
    size_t head;  // indeks pierwszego bajtu
    size_t len;   // liczba bajtów w buforze
} m2s_ring_t;

void m2s_ring_init(m2s_ring_t *r, uint8_t *buf, size_t cap);
void m2s_ring_clear(m2s_ring_t *r);
size_t m2s_ring_free(const m2s_ring_t *r);
/** Dopisuje wszystkie `n` bajtów albo nic (false - brak miejsca). */
bool m2s_ring_put(m2s_ring_t *r, const uint8_t *data, size_t n);
/** Wskaźnik do ciągłego fragmentu od początku bufora; zwraca jego długość (0 = pusty). */
size_t m2s_ring_peek(const m2s_ring_t *r, const uint8_t **data);
void m2s_ring_consume(m2s_ring_t *r, size_t n);

/** FCS HDLC (CRC-16/X.25) - zwraca wartość już po końcowym XOR 0xFFFF. */
uint16_t m2s_hdlc_fcs(const uint8_t *data, size_t n);
/**
 * Koduje jedną ramkę HDLC (flaga, treść ze znakami ucieczki, FCS little-endian, flaga).
 * Zwraca długość albo 0, gdy brak miejsca.
 */
size_t m2s_hdlc_encode(const uint8_t *in, size_t n, uint8_t *out, size_t cap);
/**
 * Ramka HDLC z poleceniem Spinel `CMD_RESET` typu `SPINEL_RESET_STACK` (nagłówek 0x80, polecenie 1,
 * typ 2). Zwraca długość (bufor co najmniej 16 B).
 */
size_t m2s_spinel_reset_stack_frame(uint8_t *out, size_t cap);

typedef enum {
    M2S_HELLO_OK,
    M2S_HELLO_INCOMPLETE,  // brak końca linii - czytać dalej (o ile jest miejsce)
    M2S_HELLO_BAD,         // zły format, zła wersja albo za długie
} m2s_hello_result_t;

/**
 * Pierwsza linia klienta: `M2S-SPINEL 1 <64 małe cyfry hex>\n` (dozwolone `\r\n`). `len` = liczba
 * bajtów odebranych do tej pory. OK: `*line_len` = długość linii razem z końcem (reszta bufora to już
 * strumień Spinel), `token` = token z zerem na końcu.
 */
m2s_hello_result_t m2s_spinel_hello_parse(const char *buf, size_t len, char token[M2S_SPINEL_TOKEN_LEN + 1],
                                          size_t *line_len);

/** To samo dla dowolnego prefiksu (np. „M2S-ZNCP 1 ” - pudełko zigbee-ncp, m2s_zncp.h). */
m2s_hello_result_t m2s_hello_parse(const char *prefix, const char *buf, size_t len,
                                   char token[M2S_SPINEL_TOKEN_LEN + 1], size_t *line_len);

// Ramka 802.15.4 (PSDU, z FCS albo bez) to niezabezpieczone polecenie MAC Association Request z długim adresem
// źródła? Wtedy kopiuje ten adres (8 bajtów w kolejności z ramki, little-endian) do ext_le i zwraca true.
bool m2s_mac_assoc_request_src(const uint8_t *psdu, size_t len, uint8_t ext_le[8]);

#ifdef __cplusplus
}
#endif
