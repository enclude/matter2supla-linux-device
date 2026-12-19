// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

#define ZNCP_NVS_NS "m2s_zncp"
#define ZNCP_ZB_PARTITION "zb_nvs"
#define Z2S_IMAGE_LEN 16384

/** Rejestruje źródło i obsługuje trwały zapis importu przed startem stosu Zigbee. */
esp_err_t z2s_boot(void);
/** Zapisuje źródło do konwersji przy następnym starcie. */
esp_err_t z2s_stage(uint32_t id, const uint8_t ieee[8], const uint8_t image[Z2S_IMAGE_LEN]);
bool z2s_checking(void);
/** Zatwierdza wynik po wczytaniu sieci przez stos. */
esp_err_t z2s_confirm(const uint8_t ieee[8]);
