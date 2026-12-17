// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Przejęcie pudełka i sprawdzanie tokenu. Logika stanów: components/m2s_core/m2s_claim.c.
// Token = 32 losowe bajty jako 64 znaki hex; w NVS tylko SHA-256 tego tekstu.

#include <string.h>

#include "box.h"
#include "esp_log.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "m2s_util.h"
#include "mbedtls/sha256.h"
#include "sdkconfig.h"

#define TAG "m2s_auth"
#define TOKEN_HEX_LEN 64
#define WINDOW_MS ((int64_t)CONFIG_M2S_CLAIM_WINDOW_MIN * 60 * 1000)
#define PENDING_MS ((int64_t)CONFIG_M2S_CLAIM_PENDING_S * 1000)

static m2s_claim_t s_claim;
static SemaphoreHandle_t s_lock;

static void hash_token(const char *tok, size_t len, uint8_t out[M2S_HASH_LEN])
{
    mbedtls_sha256((const unsigned char *)tok, len, out, 0);
}

void auth_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    uint8_t hash[M2S_HASH_LEN];
    bool claimed = box_cfg_get_token_hash(hash) == ESP_OK;
    m2s_claim_init(&s_claim, claimed, claimed ? hash : NULL, box_now_ms(), WINDOW_MS);
    if (claimed) {
        ESP_LOGI(TAG, "pudełko ma właściciela (token zapisany)");
    } else if (WINDOW_MS > 0) {
        ESP_LOGW(TAG, "pudełko bez właściciela - okno przejęcia otwarte przez %d min", CONFIG_M2S_CLAIM_WINDOW_MIN);
    } else {
        ESP_LOGW(TAG, "pudełko bez właściciela - okno przejęcia otwiera polecenie `unclaim`");
    }
}

m2s_claim_result_t auth_claim(char token_hex[65])
{
    uint8_t raw[32];
    esp_fill_random(raw, sizeof(raw));
    m2s_hex_encode(raw, sizeof(raw), token_hex, 65);
    memset(raw, 0, sizeof(raw));
    uint8_t hash[M2S_HASH_LEN];
    hash_token(token_hex, TOKEN_HEX_LEN, hash);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_claim_result_t r = m2s_claim_begin(&s_claim, box_now_ms(), hash, PENDING_MS);
    xSemaphoreGive(s_lock);
    if (r != M2S_CLAIM_OK) {
        memset(token_hex, 0, 65);
    } else {
        ESP_LOGW(TAG, "wydano token przejęcia - czeka na potwierdzenie przez %d s", CONFIG_M2S_CLAIM_PENDING_S);
    }
    return r;
}

m2s_auth_result_t auth_check_header(const char *authorization)
{
    size_t len = 0;
    const char *tok = m2s_bearer_token(authorization, &len);
    uint8_t hash[M2S_HASH_LEN];
    const uint8_t *presented = NULL;
    if (tok && len == TOKEN_HEX_LEN) {
        hash_token(tok, len, hash);
        presented = hash;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_auth_result_t r = m2s_claim_check(&s_claim, box_now_ms(), presented);
    if (r == M2S_AUTH_OK_COMMIT) {
        memcpy(hash, s_claim.hash, M2S_HASH_LEN);
    }
    xSemaphoreGive(s_lock);
    if (r == M2S_AUTH_OK_COMMIT) {
        esp_err_t err = box_cfg_set_token_hash(hash);
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "nie udało się zapisać tokenu: %s", esp_err_to_name(err));
        } else {
            ESP_LOGW(TAG, "przejęcie potwierdzone - pudełko ma właściciela");
        }
    }
    return r;
}

void auth_reset(void)
{
    box_cfg_clear_token();
    xSemaphoreTake(s_lock, portMAX_DELAY);
    // Okno po resecie otwiera się zawsze (nawet przy CONFIG_M2S_CLAIM_WINDOW_MIN = 0): to jawne
    // działanie z fizycznym dostępem do pudełka.
    m2s_claim_reset(&s_claim, box_now_ms(), WINDOW_MS > 0 ? WINDOW_MS : 15 * 60 * 1000);
    xSemaphoreGive(s_lock);
    ESP_LOGW(TAG, "właściciel usunięty - okno przejęcia otwarte");
}

void auth_open_window(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_claim_open_window(&s_claim, box_now_ms(), WINDOW_MS > 0 ? WINDOW_MS : 15 * 60 * 1000);
    bool open = m2s_claim_window_open(&s_claim, box_now_ms());
    xSemaphoreGive(s_lock);
    if (open) {
        ESP_LOGW(TAG, "okno przejęcia otwarte");
    } else {
        ESP_LOGW(TAG, "pudełko ma właściciela - najpierw `unclaim`");
    }
}

bool auth_is_claimed(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool r = m2s_claim_is_claimed(&s_claim, box_now_ms());
    xSemaphoreGive(s_lock);
    return r;
}

bool auth_is_pending(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool r = m2s_claim_is_pending(&s_claim, box_now_ms());
    xSemaphoreGive(s_lock);
    return r;
}

bool auth_window_open(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool r = m2s_claim_window_open(&s_claim, box_now_ms());
    xSemaphoreGive(s_lock);
    return r;
}

int64_t auth_window_left_s(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int64_t r = m2s_claim_window_left_s(&s_claim, box_now_ms());
    xSemaphoreGive(s_lock);
    return r;
}
