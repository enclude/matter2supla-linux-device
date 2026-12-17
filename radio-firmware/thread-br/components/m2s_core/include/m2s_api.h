// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Walidacja parametrów API HTTP i kody błędów - bez zależności od ESP-IDF i cJSON
// (testowane na komputerze). Warstwa HTTP rozpoznaje rodzaj pola JSON i przekazuje go tutaj.
#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    M2S_FIELD_ABSENT = 0,  // pola nie ma w obiekcie
    M2S_FIELD_NULL,        // "pole": null
    M2S_FIELD_NUMBER,
    M2S_FIELD_STRING,
    M2S_FIELD_OTHER,       // bool, obiekt, tablica
} m2s_field_kind_t;

#define M2S_NETWORK_NAME_MAX 16  // bajtów (UTF-8), jak OT_NETWORK_NAME_MAX_SIZE

/**
 * Kanał dla POST /api/thread/form. Brak pola albo null = wybór automatyczny (*channel = 0).
 * Liczba całkowita 11-26 = ten kanał. Wszystko inne (tekst, ułamek, 0, poza zakresem) = błąd.
 */
bool m2s_form_channel(m2s_field_kind_t kind, double value, int *channel);

/**
 * Nazwa sieci dla POST /api/thread/form. Brak pola albo null = nazwa domyślna (*use_name = false).
 * Tekst 1-16 bajtów = ta nazwa. Pusty tekst, dłuższy niż 16 bajtów albo inny typ = błąd.
 */
bool m2s_form_network_name(m2s_field_kind_t kind, const char *value, bool *use_name);

/** Kod błędu JSON dla statusu HTTP, który zgłasza sam serwer (np. 405 -> "method_not_allowed"). */
const char *m2s_http_error_code(int status);

/** Linia statusu, np. 405 -> "405 Method Not Allowed". */
const char *m2s_http_status_line(int status);

#ifdef __cplusplus
}
#endif
