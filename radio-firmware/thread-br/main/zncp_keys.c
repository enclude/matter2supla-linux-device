// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Zamiana klucza łącza urządzenia. Stos (esp-zigbee-lib 2.1.1) nie nadpisuje istniejącego wpisu, a przy błędzie
// zapisu do NVS usuwa nowy, więc poprzedni klucz trzeba usunąć wcześniej. Do końca podmiany jego kopia leży w NVS
// pudełka („keyold”). Rozszerzony PAN ID wiąże ją z siecią, żeby nie trafiła do następnej.

#include "zncp_keys.h"

#if __has_include("ezbee/secur_keys.h")

#include <stdint.h>
#include <string.h>

#include "esp_log.h"
#include "ezbee/nwk.h"
#include "nvs.h"
#include "zncp_z2s.h"

#define KEY "keyold"

typedef struct __attribute__((packed)) {
    uint8_t ext_pan[8];
    uint8_t ieee[8];
    uint8_t link_key[16];
    uint32_t outgoing, incoming;
    uint8_t attr, type;
} journal_t;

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

static bool journal_put(const ezb_secur_device_key_pair_info_t *key)
{
    journal_t j = {.outgoing = key->outgoing_frame_cntr, .incoming = key->incoming_frame_cntr,
                   .attr = key->key_attr, .type = key->key_type};
    ezb_extpanid_t pan;
    ezb_nwk_get_extended_panid(&pan);
    memcpy(j.ext_pan, pan.u8, 8);
    memcpy(j.ieee, key->device_address.u8, 8);
    memcpy(j.link_key, key->link_key, 16);
    nvs_handle_t h;
    bool ok = false;
    if (nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h) == ESP_OK) {
        ok = nvs_set_blob(h, KEY, &j, sizeof(j)) == ESP_OK && nvs_commit(h) == ESP_OK;
        nvs_close(h);
    }
    memset(&j, 0, sizeof(j));
    return ok;
}

static bool journal_drop(void)
{
    nvs_handle_t h;
    if (nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    esp_err_t e = nvs_erase_key(h, KEY);
    bool ok = e == ESP_ERR_NVS_NOT_FOUND || (e == ESP_OK && nvs_commit(h) == ESP_OK);
    nvs_close(h);
    return ok;
}

bool zncp_key_recover(void)
{
    nvs_handle_t h;
    if (nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    journal_t j = {0};
    size_t len = sizeof(j);
    esp_err_t e = nvs_get_blob(h, KEY, &j, &len);
    nvs_close(h);
    if (e == ESP_ERR_NVS_NOT_FOUND) {
        return true;
    }
    if (e != ESP_OK) {
        return false;
    }
    ezb_extpanid_t pan;
    ezb_nwk_get_extended_panid(&pan);
    ezb_secur_device_key_pair_info_t old = {.outgoing_frame_cntr = j.outgoing, .incoming_frame_cntr = j.incoming,
                                            .key_attr = j.attr, .key_type = j.type}, now = {0};
    memcpy(old.device_address.u8, j.ieee, 8);
    memcpy(old.link_key, j.link_key, 16);
    bool ok = true;
    // Obecny wpis urządzenia oznacza, że podmiana albo przywrócenie się udały - brakło tylko usunięcia kopii.
    if (len == sizeof(j) && memcmp(j.ext_pan, pan.u8, 8) == 0 &&
        ezb_secur_get_device_key_pair(&old.device_address, &now) != EZB_ERR_NONE) {
        ok = store(&old);
        if (!ok) {
            ezb_secur_remove_device_key_pair(&old.device_address);
        }
        ESP_LOGW("m2s_zncp", "klucz łącza urządzenia po przerwanej podmianie: %s",
                 ok ? "przywrócony" : "nie udało się przywrócić, kolejna próba później");
    }
    memset(&j, 0, sizeof(j));
    memset(&old, 0, sizeof(old));
    memset(&now, 0, sizeof(now));
    return ok && journal_drop();
}

bool zncp_key_replace(const ezb_secur_device_key_pair_info_t *key)
{
    if (!zncp_key_recover()) {
        return false;  // jest miejsce na jedną kopię
    }
    ezb_secur_device_key_pair_info_t old = {0}, want = *key;
    bool had_old = ezb_secur_get_device_key_pair(&key->device_address, &old) == EZB_ERR_NONE;
    bool ok = false;
    if (had_old && memcmp(old.link_key, want.link_key, sizeof(want.link_key)) == 0) {
        // Ten sam klucz: liczniki nie mogą się cofnąć.
        if (want.outgoing_frame_cntr < old.outgoing_frame_cntr) {
            want.outgoing_frame_cntr = old.outgoing_frame_cntr;
        }
        if (want.incoming_frame_cntr < old.incoming_frame_cntr) {
            want.incoming_frame_cntr = old.incoming_frame_cntr;
        }
        ok = want.outgoing_frame_cntr == old.outgoing_frame_cntr &&
             want.incoming_frame_cntr == old.incoming_frame_cntr && want.key_attr == old.key_attr &&
             want.key_type == old.key_type;
    }
    if (!ok && (!had_old || journal_put(&old))) {
        if (had_old) {
            ezb_secur_remove_device_key_pair(&key->device_address);
        }
        ok = store(&want);
        if (!ok) {
            ezb_secur_remove_device_key_pair(&key->device_address);
        }
        if (had_old) {
            zncp_key_recover();  // po udanym zapisie tylko usuwa kopię
        }
    }
    memset(&old, 0, sizeof(old));
    memset(&want, 0, sizeof(want));
    return ok;
}

#endif
