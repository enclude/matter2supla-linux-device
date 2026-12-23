// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#include "nvs.h"

#include <stdbool.h>
#include <string.h>

#include "nvs_flash.h"

static struct {
    char key[16];
    uint8_t data[64];
    size_t len;
    bool used;
} s_kv[8];
int stub_nvs_writes_left = -1, stub_zb_network;
bool stub_nvs_read_error;

void stub_nvs_reset(void)
{
    memset(s_kv, 0, sizeof(s_kv));
    stub_nvs_writes_left = -1;
    stub_nvs_read_error = false;
    stub_zb_network = 0;
}

bool stub_nvs_powered(void)
{
    if (stub_nvs_writes_left > 0) {
        stub_nvs_writes_left--;
        return true;
    }
    return stub_nvs_writes_left < 0;
}

static int find(const char *key)
{
    for (int i = 0; i < 8; i++) {
        if (s_kv[i].used && !strcmp(s_kv[i].key, key)) {
            return i;
        }
    }
    return -1;
}

esp_err_t nvs_open(const char *ns, nvs_open_mode_t mode, nvs_handle_t *out)
{
    (void)ns;
    (void)mode;
    *out = 1;
    return ESP_OK;
}

void nvs_close(nvs_handle_t h)
{
    (void)h;
}

esp_err_t nvs_commit(nvs_handle_t h)
{
    (void)h;
    return stub_nvs_writes_left == 0 ? ESP_FAIL : ESP_OK;
}

esp_err_t nvs_erase_key(nvs_handle_t h, const char *key)
{
    (void)h;
    int i = find(key);
    if (i < 0) {
        return ESP_ERR_NVS_NOT_FOUND;
    }
    if (!stub_nvs_powered()) {
        return ESP_FAIL;
    }
    s_kv[i].used = false;
    return ESP_OK;
}

esp_err_t nvs_set_blob(nvs_handle_t h, const char *key, const void *value, size_t len)
{
    (void)h;
    if (!stub_nvs_powered()) {
        return ESP_FAIL;
    }
    int i = find(key);
    for (int j = 0; i < 0 && j < 8; j++) {
        if (!s_kv[j].used) {
            i = j;
        }
    }
    if (i < 0 || len > sizeof(s_kv[i].data)) {
        return ESP_FAIL;
    }
    s_kv[i].used = true;
    strncpy(s_kv[i].key, key, sizeof(s_kv[i].key) - 1);
    memcpy(s_kv[i].data, value, len);
    s_kv[i].len = len;
    return ESP_OK;
}

esp_err_t nvs_get_blob(nvs_handle_t h, const char *key, void *out, size_t *len)
{
    (void)h;
    if (stub_nvs_read_error) {
        return ESP_FAIL;
    }
    int i = find(key);
    if (i < 0) {
        return ESP_ERR_NVS_NOT_FOUND;
    }
    if (*len < s_kv[i].len) {
        return ESP_ERR_NVS_INVALID_LENGTH;
    }
    memcpy(out, s_kv[i].data, s_kv[i].len);
    *len = s_kv[i].len;
    return ESP_OK;
}

esp_err_t nvs_set_u16(nvs_handle_t h, const char *key, uint16_t value)
{
    return nvs_set_blob(h, key, &value, sizeof(value));
}

esp_err_t nvs_get_u16(nvs_handle_t h, const char *key, uint16_t *out)
{
    size_t len = sizeof(*out);
    return nvs_get_blob(h, key, out, &len);
}

esp_err_t nvs_get_u32(nvs_handle_t h, const char *key, uint32_t *out)
{
    size_t len = sizeof(*out);
    return nvs_get_blob(h, key, out, &len);
}

esp_err_t nvs_flash_erase_partition(const char *label)
{
    (void)label;
    if (!stub_nvs_powered()) {
        return ESP_FAIL;
    }
    stub_zb_network = 0;
    return ESP_OK;
}
