// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <stdint.h>

typedef struct {
    uint8_t u8[8];
} ezb_extpanid_t;

void ezb_nwk_get_extended_panid(ezb_extpanid_t *out);
