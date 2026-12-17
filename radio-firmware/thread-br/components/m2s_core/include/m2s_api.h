// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Walidacja parametrów API HTTP i kody błędów - bez zależności od ESP-IDF i cJSON
// (testowane na komputerze). Warstwa HTTP rozpoznaje rodzaj pola JSON i przekazuje go tutaj.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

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

/**
 * Czy zagnieżdżenie tablic i obiektów JSON nie przekracza `max_depth` (tekst w cudzysłowach
 * pomijany). Sprawdzane przed cJSON_Parse, który schodzi rekurencyjnie i przy głębokim
 * zagnieżdżeniu mógłby przepełnić stos zadania HTTP. Nie sprawdza poprawności składni.
 */
bool m2s_json_depth_ok(const char *s, size_t len, int max_depth);

/** Prosty kubełek żetonów: `capacity` zapytań naraz, jeden żeton co `refill_ms`. */
typedef struct {
    int tokens;
    int64_t last_ms;
    bool started;
} m2s_rate_t;

/** true = zapytanie przyjęte (zużywa żeton). */
bool m2s_rate_take(m2s_rate_t *r, int64_t now_ms, int capacity, int64_t refill_ms);

/**
 * Potwierdzenie nowego firmware po OTA (obraz w stanie „czeka na sprawdzenie”).
 * Reguła (szczegóły w README, „Nadzór”):
 *  - przed `min_uptime_ms` od startu: czekaj (awaria w tym czasie = restart = powrót bootloadera);
 *  - Wi-Fi ustawione: potwierdź, gdy Wi-Fi ma adres i (właściciel wykonał zapytanie z tokenem
 *    albo Wi-Fi jest połączone bez przerwy od `soak_ms`); po `deadline_ms` bez tego - wycofaj;
 *  - Wi-Fi nieustawione: potwierdź po `soak_ms` (nie ma sieci, więc nie ma na co czekać;
 *    pudełko bez Wi-Fi nie wraca w kółko do starego obrazu);
 *  - `local_ok` = stos OpenThread odpowiada i serwer HTTP działa; bez tego nic nie potwierdza.
 */
typedef enum { M2S_OTA_WAIT = 0, M2S_OTA_CONFIRM, M2S_OTA_ROLLBACK } m2s_ota_action_t;

typedef struct {
    int64_t now_ms;            // od startu
    bool local_ok;
    bool wifi_configured;
    int64_t wifi_up_since_ms;  // chwila uzyskania adresu IP, -1 = brak połączenia
    bool owner_request_seen;   // od startu obsłużono zapytanie z poprawnym tokenem
} m2s_ota_inputs_t;

m2s_ota_action_t m2s_ota_decide(const m2s_ota_inputs_t *in, int64_t min_uptime_ms, int64_t soak_ms,
                                int64_t deadline_ms);

#ifdef __cplusplus
}
#endif
