// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Tylko zigbee-ncp na C5 5 GHz, ESP-IDF 5.5. Sterownik wybiera PTI przed CCA/TX
// i ponownie przed RX, również po błędzie TX. Publiczne ustawienie txrx jest
// wspólne dla obu kierunków. Podmieniamy wyłącznie wybór dla zwykłego TX.
// Bez zmiany konfiguracji IDF, timerów, blokad, logowania ani kodu stosu Zigbee
// w ścieżce przerwania. Nadanie obejmuje też oczekiwanie na ACK warstwy MAC.

#include "zncp_tx.h"

#include <stdatomic.h>
#include "esp_ieee802154_util.h"

_Static_assert(ATOMIC_INT_LOCK_FREE == 2, "Statystyka w ISR wymaga atomowych operacji bez blokad");
static atomic_uint s_link, s_reserved, s_medium;
static atomic_uint s_total, s_boosted, s_breaks, s_boosted_breaks;

void zncp_tx_set_link(bool ready)
{
    atomic_store(&s_link, ready);
}

void zncp_tx_reserve(bool reserved)
{
    atomic_store(&s_reserved, reserved);
}

static inline __attribute__((always_inline)) bool ready(void)
{
    return atomic_load_explicit(&s_link, memory_order_relaxed) &&
           !atomic_load_explicit(&s_reserved, memory_order_relaxed);
}

// Typy i wartości operacji z nagłówka sterownika, bez zakładania numeracji.
extern __typeof__(ieee802154_set_txrx_pti) __real_ieee802154_set_txrx_pti;
extern __typeof__(ieee802154_tx_break_coex_nums_update) __real_ieee802154_tx_break_coex_nums_update;

void IRAM_ATTR __wrap_ieee802154_set_txrx_pti(ieee802154_txrx_scene_t scene)
{
    bool boost = scene == IEEE802154_SCENE_TX && ready();
    atomic_store_explicit(&s_medium, boost, memory_order_relaxed);
    if (scene == IEEE802154_SCENE_TX || scene == IEEE802154_SCENE_TX_AT) {
        atomic_fetch_add_explicit(&s_total, 1, memory_order_relaxed);
    }
    if (boost) {
        atomic_fetch_add_explicit(&s_boosted, 1, memory_order_relaxed);
        esp_coex_ieee802154_txrx_pti_set(IEEE802154_MIDDLE);
    } else {
        __real_ieee802154_set_txrx_pti(scene);
    }
}

// To samo zdarzenie co tx_coex_break w radio-stat. Zachowaj też liczniki IDF.
void IRAM_ATTR __wrap_ieee802154_tx_break_coex_nums_update(void)
{
    atomic_fetch_add_explicit(&s_breaks, 1, memory_order_relaxed);
    if (atomic_load_explicit(&s_medium, memory_order_relaxed)) {
        atomic_fetch_add_explicit(&s_boosted_breaks, 1, memory_order_relaxed);
    }
    __real_ieee802154_tx_break_coex_nums_update();
}

zncp_tx_status_t zncp_tx_status(void)
{
    return (zncp_tx_status_t){
        .ready = ready(),
        .medium = atomic_load(&s_medium),
        .boosted_breaks = atomic_load(&s_boosted_breaks),
        .breaks = atomic_load(&s_breaks),
        .boosted = atomic_load(&s_boosted),
        .total = atomic_load(&s_total),
    };
}
