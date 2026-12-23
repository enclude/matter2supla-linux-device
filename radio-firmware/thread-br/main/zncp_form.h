// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "m2s_zncp.h"

/** Zapisuje jednym wpisem parametry nowej sieci. Do restartu stara sieć i jej ustawienia zostają bez zmian. */
esp_err_t zncp_form_save(const uint8_t params[M2S_ZNCP_FORM_LEN]);
/**
 * Przed startem stosu i przed otwarciem jego partycji. Kończy przerwaną zmianę sieci: kasuje starą i zapisuje
 * PAN ID oraz adres IEEE nowej. `*pending` = stos ma utworzyć sieć z `*form`. Błąd = nie uruchamiać stosu.
 */
esp_err_t zncp_form_boot(m2s_zncp_form_t *form, bool *pending);
/** Sieć utworzona, a jej licznik ramek zapisany. */
void zncp_form_clear(void);
