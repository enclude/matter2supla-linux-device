// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <stdbool.h>

#if __has_include("ezbee/secur_keys.h")  // esp-zigbee-lib od 2.1.0
#include "ezbee/secur_keys.h"

/**
 * Zapisuje klucz łącza urządzenia i sprawdza go odczytem z tablicy stosu. Pod blokadą stosu.
 * false = nowego klucza nie ma, a poprzedni (jeśli był) został przywrócony albo czeka w NVS na zncp_key_recover().
 */
bool zncp_key_replace(const ezb_secur_device_key_pair_info_t *key);
/** Po wczytaniu sieci: przywraca klucz z przerwanej podmiany. false = błąd pamięci, wpis zostaje na później. */
bool zncp_key_recover(void);
#endif
