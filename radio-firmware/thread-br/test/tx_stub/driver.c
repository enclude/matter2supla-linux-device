// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Osobna jednostka kompilacji, aby sprawdzić również --wrap i powrót do oryginału.
#include "esp_ieee802154_util.h"

ieee802154_txrx_scene_t stub_scene;
ieee802154_coex_event_t stub_priority, stub_config = IEEE802154_LOW;
unsigned stub_calls, stub_breaks;

void ieee802154_set_txrx_pti(ieee802154_txrx_scene_t scene)
{
    stub_scene = scene;
    stub_calls++;
    esp_coex_ieee802154_txrx_pti_set(stub_config);
}

void esp_coex_ieee802154_txrx_pti_set(ieee802154_coex_event_t priority)
{
    stub_priority = priority;
}

void ieee802154_tx_break_coex_nums_update(void)
{
    stub_breaks++;
}
