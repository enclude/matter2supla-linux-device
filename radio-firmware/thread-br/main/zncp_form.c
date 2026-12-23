// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Zmiana sieci Zigbee (FORM) odporna na zanik zasilania. NVS zapisuje pojedynczy wpis w całości albo wcale, więc
// o zmianie decyduje sam wpis „form”: parametry i bajt etapu. Kasowanie starej sieci odbywa się dopiero po
// restarcie i po każdej przerwie zaczyna się od nowa.

#include "zncp_form.h"

#include <string.h>

#include "nvs.h"
#include "nvs_flash.h"
#include "zncp_z2s.h"

enum {
    STAGE_ERASE = 0,  // stara sieć jeszcze może istnieć
    STAGE_FORM = 1,   // stara skasowana, istniejąca sieć jest już nowa i nie wolno jej kasować
};
#define STAGE_AT M2S_ZNCP_FORM_LEN

static esp_err_t put(nvs_handle_t h, const uint8_t *blob)
{
    esp_err_t e = nvs_set_blob(h, "form", blob, STAGE_AT + 1);
    return e == ESP_OK ? nvs_commit(h) : e;
}

static esp_err_t erase_key(nvs_handle_t h, const char *key)
{
    esp_err_t e = nvs_erase_key(h, key);
    return e == ESP_ERR_NVS_NOT_FOUND ? ESP_OK : e;
}

esp_err_t zncp_form_save(const uint8_t params[M2S_ZNCP_FORM_LEN])
{
    uint8_t blob[STAGE_AT + 1];
    memcpy(blob, params, STAGE_AT);
    blob[STAGE_AT] = STAGE_ERASE;
    nvs_handle_t h;
    esp_err_t e = nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h);
    if (e == ESP_OK) {
        e = put(h, blob);
        if (e != ESP_OK) {
            nvs_erase_key(h, "form");  // zgłoszony błąd nie może po restarcie zmienić sieci
            nvs_commit(h);
        }
        nvs_close(h);
    }
    memset(blob, 0, sizeof(blob));
    return e;
}

static esp_err_t replace_network(nvs_handle_t h, const m2s_zncp_form_t *f, uint8_t *blob)
{
    static const uint8_t factory_ieee[8];
    esp_err_t e = nvs_flash_erase_partition(ZNCP_ZB_PARTITION);
    if (e == ESP_OK) {
        e = erase_key(h, "fc");  // licznik ramek starej sieci
    }
    if (e == ESP_OK) {
        e = nvs_set_u16(h, "pan", f->pan_id);
    }
    if (e == ESP_OK) {
        e = memcmp(f->ieee, factory_ieee, 8) ? nvs_set_blob(h, "ieee", f->ieee, 8) : erase_key(h, "ieee");
    }
    if (e == ESP_OK) {
        e = nvs_commit(h);
    }
    if (e == ESP_OK) {
        blob[STAGE_AT] = STAGE_FORM;
        e = put(h, blob);
    }
    return e;
}

esp_err_t zncp_form_boot(m2s_zncp_form_t *form, bool *pending)
{
    *pending = false;
    nvs_handle_t h;
    if (nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h) != ESP_OK) {
        return ESP_OK;
    }
    uint8_t blob[STAGE_AT + 1];
    size_t len = sizeof(blob);
    esp_err_t e = ESP_OK;
    if (nvs_get_blob(h, "form", blob, &len) == ESP_OK && len >= STAGE_AT &&
        m2s_zncp_parse_form(blob, STAGE_AT, form)) {
        // Wpis bez etapu (firmware do 0.14.0) nie mówi, czy starą sieć skasowano. Istniejącej nie ruszamy.
        if (len == sizeof(blob) && blob[STAGE_AT] == STAGE_ERASE) {
            e = replace_network(h, form, blob);
        }
        *pending = e == ESP_OK;
    }
    nvs_close(h);
    memset(blob, 0, sizeof(blob));
    return e;
}

void zncp_form_clear(void)
{
    nvs_handle_t h;
    if (nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h) == ESP_OK) {
        nvs_erase_key(h, "form");
        nvs_commit(h);
        nvs_close(h);
    }
}
