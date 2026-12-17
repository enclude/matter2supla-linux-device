// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Tożsamość pudełka (z adresu MAC) i ustawienia w NVS (przestrzeń "m2s").
// Hasło Wi-Fi i token nigdy nie trafiają do dziennika; token jest przechowywany tylko jako SHA-256.

#include <stdio.h>
#include <string.h>

#include "box.h"
#include "esp_app_desc.h"
#include "esp_mac.h"
#include "esp_timer.h"
#include "nvs.h"
#include "sdkconfig.h"

#define NS "m2s"

box_info_t g_box;

void box_info_init(void)
{
    // Bazowy MAC (6 B). Nie esp_efuse_mac_get_default(): na układach z 802.15.4 (C6, C5) zwraca 8 B
    // (EUI-64 z wstawionym FF:FE) - przepełniłby bufor, a końcówka nazwy byłaby „fffeXX” zamiast
    // ostatnich bajtów MAC (sprawdzone na ESP32-C6: id e8f60afffefb przy MAC e8:f6:0a:fb:6d:04).
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_BASE);
    snprintf(g_box.id, sizeof(g_box.id), "%02x%02x%02x%02x%02x%02x", mac[0], mac[1], mac[2], mac[3], mac[4],
             mac[5]);
    snprintf(g_box.hostname, sizeof(g_box.hostname), "m2s-radio-%02x%02x%02x", mac[3], mac[4], mac[5]);
    snprintf(g_box.instance, sizeof(g_box.instance), "Matter2Supla Radio %02x%02x%02x", mac[3], mac[4], mac[5]);
    g_box.chip = CONFIG_IDF_TARGET;
#if CONFIG_IDF_TARGET_ESP32C6
    g_box.chip_family = "ESP32-C6";
#elif CONFIG_IDF_TARGET_ESP32C5
    g_box.chip_family = "ESP32-C5";
#elif CONFIG_IDF_TARGET_ESP32S3
    g_box.chip_family = "ESP32-S3";
#else
    g_box.chip_family = CONFIG_IDF_TARGET;
#endif
    g_box.version = esp_app_get_description()->version;
}

int64_t box_now_ms(void)
{
    return esp_timer_get_time() / 1000;
}

esp_err_t box_cfg_get_wifi(char *ssid, size_t ssid_cap, char *pass, size_t pass_cap)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READONLY, &h);
    if (err != ESP_OK) {
        return err;
    }
    size_t n = ssid_cap;
    err = nvs_get_str(h, "wifi_ssid", ssid, &n);
    if (err == ESP_OK) {
        n = pass_cap;
        err = nvs_get_str(h, "wifi_pass", pass, &n);
        if (err == ESP_ERR_NVS_NOT_FOUND) {
            pass[0] = '\0';
            err = ESP_OK;
        }
    }
    nvs_close(h);
    return err;
}

esp_err_t box_cfg_set_wifi(const char *ssid, const char *pass)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_str(h, "wifi_ssid", ssid);
    if (err == ESP_OK) {
        err = nvs_set_str(h, "wifi_pass", pass);
    }
    if (err == ESP_OK) {
        err = nvs_commit(h);
    }
    nvs_close(h);
    return err;
}

esp_err_t box_cfg_clear_wifi(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    nvs_erase_key(h, "wifi_ssid");
    nvs_erase_key(h, "wifi_pass");
    err = nvs_commit(h);
    nvs_close(h);
    return err;
}

esp_err_t box_cfg_get_token_hash(uint8_t hash[M2S_HASH_LEN])
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READONLY, &h);
    if (err != ESP_OK) {
        return err;
    }
    size_t n = M2S_HASH_LEN;
    err = nvs_get_blob(h, "tok_sha", hash, &n);
    if (err == ESP_OK && n != M2S_HASH_LEN) {
        err = ESP_ERR_INVALID_SIZE;
    }
    nvs_close(h);
    return err;
}

esp_err_t box_cfg_set_token_hash(const uint8_t hash[M2S_HASH_LEN])
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_blob(h, "tok_sha", hash, M2S_HASH_LEN);
    if (err == ESP_OK) {
        err = nvs_commit(h);
    }
    nvs_close(h);
    return err;
}

esp_err_t box_cfg_clear_token(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    nvs_erase_key(h, "tok_sha");
    err = nvs_commit(h);
    nvs_close(h);
    return err;
}

// Znacznik „otwórz okno przejęcia po restarcie” - ustawiany przez `unclaim`, który kasuje sieć
// Thread i restartuje pudełko (stos OpenThread trzyma dataset także w RAM).
esp_err_t box_cfg_set_claim_window_flag(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_u8(h, "claim_win", 1);
    if (err == ESP_OK) {
        err = nvs_commit(h);
    }
    nvs_close(h);
    return err;
}

bool box_cfg_take_claim_window_flag(void)
{
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    uint8_t v = 0;
    bool set = nvs_get_u8(h, "claim_win", &v) == ESP_OK && v;
    if (set) {
        nvs_erase_key(h, "claim_win");
        nvs_commit(h);
    }
    nvs_close(h);
    return set;
}
