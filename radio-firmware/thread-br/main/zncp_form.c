// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Zmiana sieci Zigbee (FORM) odporna na zanik zasilania. NVS zapisuje pojedynczy wpis w całości albo wcale, więc
// o zmianie decyduje sam wpis „form”: parametry i etap. Kasowanie starej sieci odbywa się dopiero po restarcie
// i po każdej przerwie zaczyna się od nowa.
//
// Firmware do 0.14.0 zapisuje 41 B bez etapu, a dłuższego wpisu nie odczyta i pominie. Po powrocie do niego stara
// sieć może więc działać dalej z naszym wpisem w NVS. Dlatego wpis pamięta licznik ramek z chwili polecenia:
// każdy start sieci zapisuje nowy, a zmieniony licznik unieważnia zmianę.

#include "zncp_form.h"

#include <stdbool.h>
#include <string.h>

#include "nvs.h"
#include "nvs_flash.h"
#include "zncp_z2s.h"

enum {
    STAGE_ERASE = 0,  // stara sieć jeszcze może istnieć
    STAGE_FORM = 1,   // stara skasowana, istniejąca sieć jest już nowa i nie wolno jej kasować
};

typedef struct __attribute__((packed)) {
    uint8_t params[M2S_ZNCP_FORM_LEN];
    uint8_t stage;
    uint8_t fc_known;
    uint32_t fc;
} record_t;

static const uint8_t FACTORY_IEEE[8];

static esp_err_t put(nvs_handle_t h, const record_t *r)
{
    esp_err_t e = nvs_set_blob(h, "form", r, sizeof(*r));
    return e == ESP_OK ? nvs_commit(h) : e;
}

static esp_err_t erase_key(nvs_handle_t h, const char *key)
{
    esp_err_t e = nvs_erase_key(h, key);
    return e == ESP_ERR_NVS_NOT_FOUND ? ESP_OK : e;
}

static esp_err_t read_fc(nvs_handle_t h, bool *known, uint32_t *fc)
{
    *fc = 0;
    esp_err_t e = nvs_get_u32(h, "fc", fc);
    *known = e == ESP_OK;
    return e == ESP_ERR_NVS_NOT_FOUND ? ESP_OK : e;
}

esp_err_t zncp_form_save(const uint8_t params[M2S_ZNCP_FORM_LEN])
{
    nvs_handle_t h;
    esp_err_t e = nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h);
    if (e != ESP_OK) {
        return e;
    }
    record_t r = {.stage = STAGE_ERASE};
    memcpy(r.params, params, sizeof(r.params));
    bool known;
    uint32_t fc;
    e = read_fc(h, &known, &fc);
    r.fc_known = known;
    r.fc = fc;
    if (e == ESP_OK) {
        e = put(h, &r);
        if (e != ESP_OK) {
            nvs_erase_key(h, "form");  // zgłoszony błąd nie może po restarcie zmienić sieci
            nvs_commit(h);
        }
    }
    nvs_close(h);
    memset(&r, 0, sizeof(r));
    return e;
}

/** Starej sieci już nie ma: jej ustawienia zastępują parametry nowej, na końcu etap. */
static esp_err_t write_params(nvs_handle_t h, const m2s_zncp_form_t *f, record_t *r)
{
    static const char *const OLD[] = {"fc", "keyold"};
    esp_err_t e = ESP_OK;
    for (size_t i = 0; i < sizeof(OLD) / sizeof(OLD[0]) && e == ESP_OK; i++) {
        e = erase_key(h, OLD[i]);
    }
    if (e == ESP_OK) {
        e = nvs_set_u16(h, "pan", f->pan_id);
    }
    if (e == ESP_OK) {
        e = memcmp(f->ieee, FACTORY_IEEE, 8) ? nvs_set_blob(h, "ieee", f->ieee, 8) : erase_key(h, "ieee");
    }
    if (e == ESP_OK) {
        e = nvs_commit(h);
    }
    if (e == ESP_OK) {
        r->stage = STAGE_FORM;
        e = put(h, r);
    }
    return e;
}

static esp_err_t boot(nvs_handle_t h, m2s_zncp_form_t *form, zncp_form_state_t *state, record_t *r)
{
    size_t len = sizeof(*r);
    esp_err_t e = nvs_get_blob(h, "form", r, &len);
    if (e == ESP_ERR_NVS_NOT_FOUND) {
        return ESP_OK;
    }
    if (e != ESP_OK) {
        return e;
    }
    bool legacy = len == M2S_ZNCP_FORM_LEN;
    if ((!legacy && (len != sizeof(*r) || r->stage > STAGE_FORM)) ||
        !m2s_zncp_parse_form(r->params, sizeof(r->params), form)) {
        return ESP_ERR_INVALID_STATE;
    }
    if (legacy) {
        // Starszy firmware zapisywał kolejno „form”, „pan” i „ieee”, a dopiero potem kasował starą sieć.
        uint16_t pan = 0;
        e = nvs_get_u16(h, "pan", &pan);
        if (e != ESP_OK && e != ESP_ERR_NVS_NOT_FOUND) {
            return e;
        }
        if (e == ESP_ERR_NVS_NOT_FOUND || pan != form->pan_id) {
            // Przerwane przed zmianą ustawień: polecenie nie zostało przyjęte, stara sieć jest cała.
            e = erase_key(h, "form");
            return e == ESP_OK ? nvs_commit(h) : e;
        }
        // „pan” (i może „ieee”) jest już z nowej sieci. Jeśli stara nadal istnieje, jej PAN ID przepadł.
        *state = ZNCP_FORM_PROBE;
        return ESP_OK;
    }
    if (r->stage == STAGE_ERASE) {
        bool known;
        uint32_t fc;
        e = read_fc(h, &known, &fc);
        if (e != ESP_OK) {
            return e;
        }
        if (known && !(r->fc_known && r->fc == fc)) {
            // Po poleceniu FORM sieć działała dalej na innym firmware.
            e = erase_key(h, "form");
            return e == ESP_OK ? nvs_commit(h) : e;
        }
        e = nvs_flash_erase_partition(ZNCP_ZB_PARTITION);
        if (e == ESP_OK) {
            e = write_params(h, form, r);
        }
    }
    if (e == ESP_OK) {
        *state = ZNCP_FORM_READY;
    }
    return e;
}

esp_err_t zncp_form_boot(m2s_zncp_form_t *form, zncp_form_state_t *state)
{
    *state = ZNCP_FORM_NONE;
    nvs_handle_t h;
    esp_err_t e = nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h);
    if (e != ESP_OK) {
        return e;
    }
    record_t r = {0};
    e = boot(h, form, state, &r);
    nvs_close(h);
    memset(&r, 0, sizeof(r));
    if (*state == ZNCP_FORM_NONE) {
        memset(form, 0, sizeof(*form));
    }
    return e;
}

esp_err_t zncp_form_adopt(void)
{
    nvs_handle_t h;
    esp_err_t e = nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &h);
    if (e != ESP_OK) {
        return e;
    }
    record_t r = {0};
    size_t len = sizeof(r.params);
    e = nvs_get_blob(h, "form", r.params, &len);
    m2s_zncp_form_t f = {0};
    if (e == ESP_OK && (len != sizeof(r.params) || !m2s_zncp_parse_form(r.params, sizeof(r.params), &f))) {
        e = ESP_ERR_INVALID_STATE;
    }
    if (e == ESP_OK) {
        e = write_params(h, &f, &r);
    }
    nvs_close(h);
    memset(&f, 0, sizeof(f));
    memset(&r, 0, sizeof(r));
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
