// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <stdbool.h>
#include <stdint.h>

// ESP32-C5 5 GHz. Każda próba MAC (w tym ponowienie) ma własny wybór priorytetu.
typedef struct {
    bool ready;           // można podnieść priorytet przy następnym TX
    bool medium;          // ostatnia operacja sterownika to TX z automatycznym podwyższeniem
    uint32_t total;
    uint32_t boosted;
    uint32_t breaks;
    uint32_t boosted_breaks;
} zncp_tx_status_t;

void zncp_tx_set_link(bool ready);
void zncp_tx_reserve(bool reserved);  // własny priorytet konsoli, tworzenia sieci lub dołączania
zncp_tx_status_t zncp_tx_status(void);
