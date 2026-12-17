// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Przejęcie pudełka przez łącznik („claim”) - sama logika stanów, bez NVS i kryptografii,
// żeby dało się ją przetestować na komputerze. Przechowywany jest tylko skrót SHA-256 tokenu.
//
// Przebieg:
//  1. Pudełko bez właściciela otwiera okno przejęcia (po starcie albo poleceniem z konsoli).
//  2. Pierwsze POST /api/claim w oknie dostaje losowy token - przejęcie jest „wstępne”
//     (tylko w RAM) do pierwszego zapytania z tym tokenem w ciągu `pending_ms`.
//  3. Pierwsze poprawne zapytanie z tokenem zatwierdza przejęcie (zapis do NVS), okno się zamyka.
//  4. Jeśli łącznik nie potwierdzi (np. zgubił odpowiedź), przejęcie wstępne wygasa i można
//     spróbować ponownie, dopóki okno jest otwarte.
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define M2S_HASH_LEN 32

typedef struct {
    bool claimed;                         // trwałe przejęcie (skrót w NVS)
    uint8_t hash[M2S_HASH_LEN];
    bool pending;                         // przejęcie wstępne, czeka na potwierdzenie
    uint8_t pending_hash[M2S_HASH_LEN];
    int64_t pending_until_ms;
    int64_t window_until_ms;              // 0 = okno zamknięte
} m2s_claim_t;

typedef enum {
    M2S_CLAIM_OK = 0,        // token wydany (przejęcie wstępne)
    M2S_CLAIM_CLOSED,        // okno zamknięte
    M2S_CLAIM_ALREADY,       // pudełko ma już właściciela
    M2S_CLAIM_BUSY,          // trwa inne przejęcie wstępne
} m2s_claim_result_t;

typedef enum {
    M2S_AUTH_OK = 0,
    M2S_AUTH_OK_COMMIT,      // token poprawny i właśnie zatwierdził przejęcie - zapisz skrót
    M2S_AUTH_DENIED,         // brak tokenu albo zły token
    M2S_AUTH_UNCLAIMED,      // pudełko nie ma właściciela - nic nie jest dostępne
} m2s_auth_result_t;

/** Stan po starcie. Bez właściciela okno otwiera się na `window_ms` (0 = nie otwierać). */
void m2s_claim_init(m2s_claim_t *c, bool claimed, const uint8_t *hash, int64_t now_ms, int64_t window_ms);

/** Otwiera okno (tylko gdy pudełko nie ma właściciela). */
void m2s_claim_open_window(m2s_claim_t *c, int64_t now_ms, int64_t window_ms);

/** Usuwa właściciela i otwiera okno (polecenie z konsoli albo przycisk). */
void m2s_claim_reset(m2s_claim_t *c, int64_t now_ms, int64_t window_ms);

bool m2s_claim_window_open(const m2s_claim_t *c, int64_t now_ms);

/** Sekundy do zamknięcia okna (0, gdy zamknięte). */
int64_t m2s_claim_window_left_s(const m2s_claim_t *c, int64_t now_ms);

/** Próba przejęcia z nowym tokenem o skrócie `new_hash`. */
m2s_claim_result_t m2s_claim_begin(m2s_claim_t *c, int64_t now_ms, const uint8_t *new_hash, int64_t pending_ms);

/** Sprawdzenie tokenu (`presented_hash` = NULL, gdy zapytanie nie miało tokenu). */
m2s_auth_result_t m2s_claim_check(m2s_claim_t *c, int64_t now_ms, const uint8_t *presented_hash);

/** Czy pudełko ma właściciela albo przejęcie wstępne (do TXT mDNS: claimed=1). */
bool m2s_claim_is_claimed(const m2s_claim_t *c, int64_t now_ms);

/** Czy trwa przejęcie wstępne (token wydany, czeka na pierwsze zapytanie z nim). */
bool m2s_claim_is_pending(const m2s_claim_t *c, int64_t now_ms);

#ifdef __cplusplus
}
#endif
