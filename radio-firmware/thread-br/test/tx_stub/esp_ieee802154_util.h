// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Atrapa operacji sterownika. Celowo inne wartości niż w ESP-IDF.
#pragma once

#define IRAM_ATTR
typedef enum {
    IEEE802154_SCENE_IDLE = 10,
    IEEE802154_SCENE_RX,
    IEEE802154_SCENE_TX,
    IEEE802154_SCENE_RX_AT,
    IEEE802154_SCENE_TX_AT,
} ieee802154_txrx_scene_t;
typedef enum { IEEE802154_LOW = 8, IEEE802154_MIDDLE, IEEE802154_HIGH } ieee802154_coex_event_t;

void ieee802154_set_txrx_pti(ieee802154_txrx_scene_t scene);
void ieee802154_tx_break_coex_nums_update(void);
void esp_coex_ieee802154_txrx_pti_set(ieee802154_coex_event_t priority);

extern ieee802154_txrx_scene_t stub_scene;
extern ieee802154_coex_event_t stub_priority, stub_config;
extern unsigned stub_calls, stub_breaks;
