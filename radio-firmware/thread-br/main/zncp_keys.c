// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Zamiana klucza łącza urządzenia. Stos (esp-zigbee-lib 2.1.1) nie nadpisuje istniejącego wpisu, a przy błędzie
// zapisu do NVS usuwa nowy, więc poprzedni klucz trzeba zachować i wpisać z powrotem.

#include "zncp_keys.h"

#if __has_include("ezbee/secur_keys.h")

#include <string.h>

#include "esp_log.h"

static bool store(const ezb_secur_device_key_pair_info_t *key)
{
    ezb_secur_device_key_pair_info_t saved = {0};
    bool ok = ezb_secur_set_device_key_pair(key) == EZB_ERR_NONE &&
              ezb_secur_get_device_key_pair(&key->device_address, &saved) == EZB_ERR_NONE &&
              memcmp(saved.link_key, key->link_key, sizeof(key->link_key)) == 0 &&
              saved.outgoing_frame_cntr >= key->outgoing_frame_cntr &&
              saved.incoming_frame_cntr >= key->incoming_frame_cntr;
    memset(&saved, 0, sizeof(saved));
    return ok;
}

bool zncp_key_replace(const ezb_secur_device_key_pair_info_t *key)
{
    ezb_secur_device_key_pair_info_t old = {0};
    bool had_old = ezb_secur_get_device_key_pair(&key->device_address, &old) == EZB_ERR_NONE;
    if (had_old) {
        ezb_secur_remove_device_key_pair(&key->device_address);
    }
    bool ok = store(key);
    if (!ok) {
        ezb_secur_remove_device_key_pair(&key->device_address);
        if (had_old && !store(&old)) {
            ESP_LOGE("m2s_zncp", "nie udało się przywrócić poprzedniego klucza łącza urządzenia");
        }
    }
    memset(&old, 0, sizeof(old));
    return ok;
}

#endif
