// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <stdint.h>

#include "esp_err.h"
#include "m2s_zncp.h"

typedef enum {
    ZNCP_FORM_NONE,
    ZNCP_FORM_READY,  // stara sieć skasowana: stos ma utworzyć nową z `form` albo właśnie ją utworzył
    ZNCP_FORM_PROBE,  // wpis firmware do 0.14.0: dopiero stos powie, czy stara sieć jeszcze istnieje
} zncp_form_state_t;

/** Zapisuje jednym wpisem parametry nowej sieci. Do restartu stara sieć i jej ustawienia zostają bez zmian. */
esp_err_t zncp_form_save(const uint8_t params[M2S_ZNCP_FORM_LEN]);
/**
 * Przed startem stosu i przed otwarciem jego partycji. Kończy przerwaną zmianę sieci: kasuje starą i zapisuje
 * PAN ID oraz adres IEEE nowej. Błąd (także nieczytelny wpis) = nie uruchamiać stosu. Można powtarzać.
 */
esp_err_t zncp_form_boot(m2s_zncp_form_t *form, zncp_form_state_t *state);
/** ZNCP_FORM_PROBE, gdy sieci nie ma albo jest już nowa: następny start dokończy zmianę bez kasowania. */
esp_err_t zncp_form_adopt(void);
/** Sieć utworzona, a jej licznik ramek zapisany. */
void zncp_form_clear(void);
