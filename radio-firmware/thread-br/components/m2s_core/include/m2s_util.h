// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Drobne funkcje pomocnicze bez zależności od ESP-IDF (testowane na komputerze).
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/** Zapisuje `len` bajtów jako małe cyfry szesnastkowe z zerem na końcu. Zwraca false, gdy brak miejsca. */
bool m2s_hex_encode(const uint8_t *in, size_t len, char *out, size_t out_cap);

/**
 * Dekoduje tekst szesnastkowy (wielkość liter dowolna, bez spacji i prefiksu 0x).
 * Zwraca liczbę bajtów albo -1 przy nieparzystej długości, złym znaku lub braku miejsca.
 */
int m2s_hex_decode(const char *in, size_t in_len, uint8_t *out, size_t out_cap);

/**
 * Kopiuje tekst do pola o stałej długości bez wymogu zera na końcu (jak `ssid[32]` i `password[64]`
 * w wifi_sta_config_t: nazwa sieci ma do 32 bajtów, klucz PSK 64 znaki). Reszta pola wyzerowana.
 * Zwraca false (pole wyzerowane), gdy tekst się nie mieści - bez obcinania.
 */
bool m2s_copy_field(uint8_t *dst, size_t cap, const char *src);

/** Porównanie w stałym czasie (nie zdradza czasem, ile bajtów się zgadza). */
bool m2s_ct_equal(const uint8_t *a, const uint8_t *b, size_t len);

/**
 * Dzieli linię konsoli na argumenty w miejscu. Obsługuje cudzysłowy "..." oraz
 * ukośnik wsteczny jako znak ucieczki (\" i \\), żeby nazwa sieci i hasło mogły
 * zawierać spacje. Zwraca liczbę argumentów albo -1 przy niezamkniętym cudzysłowie.
 */
int m2s_split_args(char *line, char **argv, int max_args);

/**
 * Wyciąga token z nagłówka `Authorization: Bearer <token>`. Zwraca wskaźnik do
 * początku tokenu i jego długość w *len, albo NULL.
 */
const char *m2s_bearer_token(const char *header, size_t *len);

#ifdef __cplusplus
}
#endif
