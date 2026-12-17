// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Przejęcie pudełka przez łącznik („claim”) - sama logika stanów, bez NVS i kryptografii,
// żeby dało się ją przetestować na komputerze. Przechowywany jest tylko skrót SHA-256 tokenu.
//
// Przebieg:
//  1. Pudełko bez właściciela otwiera okno przejęcia (po starcie, poleceniem z konsoli albo
//     przyciskiem). Pudełko, które ma sieć Thread (dataset), nie daje się przejąć wcale.
//  2. POST /api/claim w oknie dostaje losowy token - przejęcie jest „wstępne” (tylko w RAM)
//     do pierwszego zapytania z tym tokenem w ciągu `pending_ms`.
//  3. Pierwsze poprawne zapytanie z tokenem zatwierdza przejęcie: wołający zapisuje skrót do NVS
//     i dopiero po udanym zapisie woła m2s_claim_confirm(); okno się zamyka.
//  4. Przejęć wstępnych może być kilka naraz (M2S_CLAIM_SLOTS), najwyżej jedno na klienta
//     (adres IPv4 albo sieć /64 IPv6 - adresy tymczasowe IPv6 z jednej /64 to jeden klient).
//     Wygrywa pierwsze potwierdzone, pozostałe przepadają. Dzięki temu jeden host w LAN, który
//     wysyła POST /api/claim co chwilę, nie blokuje okna innym. Nowe przejęcie z tego samego
//     adresu zastępuje poprzednie, ale nie częściej niż co M2S_CLAIM_MIN_INTERVAL_MS.
//     Przejęcie wstępne nie przedłuża okna.
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define M2S_HASH_LEN 32
#define M2S_ADDR_LEN 16                 // adres klienta jako IPv6 (IPv4 jako ::ffff:a.b.c.d)
#define M2S_CLAIM_SLOTS 4
#define M2S_CLAIM_MIN_INTERVAL_MS 5000

typedef struct {
    bool used;
    uint8_t hash[M2S_HASH_LEN];
    uint8_t peer[M2S_ADDR_LEN];
    int64_t issued_ms;
    int64_t until_ms;
} m2s_claim_slot_t;

typedef struct {
    bool claimed;                         // trwałe przejęcie (skrót w NVS)
    uint8_t hash[M2S_HASH_LEN];
    m2s_claim_slot_t slots[M2S_CLAIM_SLOTS];  // przejęcia wstępne
    int64_t window_until_ms;              // 0 = okno zamknięte
} m2s_claim_t;

typedef enum {
    M2S_CLAIM_OK = 0,        // token wydany (przejęcie wstępne)
    M2S_CLAIM_CLOSED,        // okno zamknięte
    M2S_CLAIM_ALREADY,       // pudełko ma już właściciela
    M2S_CLAIM_BUSY,          // wszystkie miejsca na przejęcia wstępne zajęte (przez inne adresy)
    M2S_CLAIM_HAS_NETWORK,   // pudełko ma sieć Thread - przejęcie tylko po `unclaim` (kasuje sieć)
    M2S_CLAIM_RATE_LIMITED,  // ten sam adres ponawia przejęcie za szybko
} m2s_claim_result_t;

typedef enum {
    M2S_AUTH_OK = 0,
    M2S_AUTH_OK_COMMIT,      // token jednego z przejęć wstępnych - zapisz skrót, potem m2s_claim_confirm()
    M2S_AUTH_DENIED,         // brak tokenu albo zły token
    M2S_AUTH_UNCLAIMED,      // pudełko nie ma właściciela ani przejęcia wstępnego
    M2S_AUTH_STORAGE_FAILED, // (tylko warstwa firmware) zapis skrótu do NVS nie powiódł się
} m2s_auth_result_t;

/** Stan po starcie. Bez właściciela okno otwiera się na `window_ms` (0 = nie otwierać). */
void m2s_claim_init(m2s_claim_t *c, bool claimed, const uint8_t *hash, int64_t now_ms, int64_t window_ms);

/** Otwiera okno (tylko gdy pudełko nie ma właściciela). */
void m2s_claim_open_window(m2s_claim_t *c, int64_t now_ms, int64_t window_ms);

/** Usuwa właściciela i przejęcia wstępne, otwiera okno. */
void m2s_claim_reset(m2s_claim_t *c, int64_t now_ms, int64_t window_ms);

bool m2s_claim_window_open(const m2s_claim_t *c, int64_t now_ms);

/** Sekundy do zamknięcia okna (0, gdy zamknięte). */
int64_t m2s_claim_window_left_s(const m2s_claim_t *c, int64_t now_ms);

/**
 * Próba przejęcia z nowym tokenem o skrócie `new_hash` od klienta `peer` (16 bajtów).
 * `has_network` = pudełko ma aktywny dataset Thread.
 */
m2s_claim_result_t m2s_claim_begin(m2s_claim_t *c, int64_t now_ms, const uint8_t *new_hash, int64_t pending_ms,
                                   const uint8_t peer[M2S_ADDR_LEN], bool has_network);

/** Sprawdzenie tokenu (`presented_hash` = NULL, gdy zapytanie nie miało tokenu). Nie zmienia stanu. */
m2s_auth_result_t m2s_claim_check(m2s_claim_t *c, int64_t now_ms, const uint8_t *presented_hash);

/** Zatwierdza przejęcie skrótem `hash` (po udanym zapisie do NVS): właściciel, okno zamknięte. */
void m2s_claim_confirm(m2s_claim_t *c, const uint8_t *hash);

/** Czy pudełko ma właściciela albo przejęcie wstępne (do TXT mDNS: claimed=1). */
bool m2s_claim_is_claimed(const m2s_claim_t *c, int64_t now_ms);

/** Czy trwa przejęcie wstępne (token wydany, czeka na pierwsze zapytanie z nim). */
bool m2s_claim_is_pending(const m2s_claim_t *c, int64_t now_ms);

#ifdef __cplusplus
}
#endif
