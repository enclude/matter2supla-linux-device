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
#include "esp_system.h"
#include "m2s_sha256.h"
#include "m2s_util.h"
#include "sdkconfig.h"

#define TAG "m2s_auth"
#define TOKEN_HEX_LEN 64
#define WINDOW_MS ((int64_t)CONFIG_M2S_CLAIM_WINDOW_MIN * 60 * 1000)
#define PENDING_MS ((int64_t)CONFIG_M2S_CLAIM_PENDING_S * 1000)

#define FORCED_WINDOW_MS ((int64_t)(WINDOW_MS > 0 ? WINDOW_MS : 15 * 60 * 1000))

#if CONFIG_M2S_CLAIM_BUTTON
#define WINDOW_HOW "przycisk"
#else
#define WINDOW_HOW "polecenie `claim-window` w konsoli"
#endif

#if CONFIG_M2S_CLAIM_BUTTON_REQUIRED
// Okno po starcie się nie otwiera - tylko przyciskiem albo po `unclaim`.
#define BOOT_WINDOW_MS 0
#else
#define BOOT_WINDOW_MS WINDOW_MS
#endif

static m2s_claim_t s_claim;
static SemaphoreHandle_t s_lock;
static volatile bool s_owner_seen;

static void hash_token(const char *tok, size_t len, uint8_t out[M2S_HASH_LEN])
{
    m2s_sha256(tok, len, out);
}

void auth_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    uint8_t hash[M2S_HASH_LEN];
    bool claimed = box_cfg_get_token_hash(hash) == ESP_OK;
    bool after_release = box_cfg_take_claim_window_flag();
    m2s_claim_init(&s_claim, claimed, claimed ? hash : NULL, box_now_ms(),
                   after_release ? FORCED_WINDOW_MS : BOOT_WINDOW_MS);
    memset(hash, 0, sizeof(hash));
    if (claimed) {
        ESP_LOGI(TAG, "pudełko ma właściciela (token zapisany)");
    } else if (m2s_claim_window_open(&s_claim, box_now_ms())) {
        ESP_LOGW(TAG, "pudełko bez właściciela - okno przejęcia otwarte przez %lld s",
                 (long long)m2s_claim_window_left_s(&s_claim, box_now_ms()));
    } else {
        ESP_LOGW(TAG, "pudełko bez właściciela - okno przejęcia otwiera " WINDOW_HOW);
    }
}

m2s_claim_result_t auth_claim(char token_hex[65], const uint8_t peer[M2S_ADDR_LEN], bool has_network)
{
    uint8_t raw[32];
    esp_fill_random(raw, sizeof(raw));
    m2s_hex_encode(raw, sizeof(raw), token_hex, 65);
    memset(raw, 0, sizeof(raw));
    uint8_t hash[M2S_HASH_LEN];
    hash_token(token_hex, TOKEN_HEX_LEN, hash);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_claim_result_t r = m2s_claim_begin(&s_claim, box_now_ms(), hash, PENDING_MS, peer, has_network);
    xSemaphoreGive(s_lock);
    memset(hash, 0, sizeof(hash));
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
    // Zapis do NVS pod tą samą blokadą co sprawdzenie: przejęcie jest zatwierdzane dopiero
    // po udanym zapisie, a dwa równoległe zapytania nie zatwierdzą dwóch różnych tokenów.
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_auth_result_t r = m2s_claim_check(&s_claim, box_now_ms(), presented);
    if (r == M2S_AUTH_OK_COMMIT) {
        esp_err_t err = box_cfg_set_token_hash(hash);
        if (err == ESP_OK) {
            m2s_claim_confirm(&s_claim, hash);
            ESP_LOGW(TAG, "przejęcie potwierdzone - pudełko ma właściciela");
        } else {
            // Przejęcie wstępne zostaje (do wygaśnięcia) - łącznik może ponowić zapytanie.
            ESP_LOGE(TAG, "nie udało się zapisać tokenu: %s - pudełko nadal bez właściciela", esp_err_to_name(err));
            r = M2S_AUTH_STORAGE_FAILED;
        }
    }
    xSemaphoreGive(s_lock);
    memset(hash, 0, sizeof(hash));
    if (r == M2S_AUTH_OK || r == M2S_AUTH_OK_COMMIT) {
        s_owner_seen = true;
    }
    return r;
}

esp_err_t auth_release(void)
{
#if CONFIG_M2S_BOX_ZIGBEE_RCP
    // Pudełko Zigbee nie przechowuje sieci (klucz i stan są na serwerze) - tylko koniec sesji radia.
    rcp_drop_session("pudełko zwolnione");
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
    // Koordynator na układzie: sieć Zigbee (klucz) znika razem z tokenem - łącznik ma kopię.
    esp_err_t e = zncp_erase_network();
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "zwolnienie przerwane - stos Zigbee zajęty, nic nie zmieniono; spróbuj ponownie");
        return e;
    }
#else
    // Najpierw sieć, potem token: przerwa w połowie zostawia pudełko z właścicielem i bez sieci
    // (bezpiecznie), nigdy bez właściciela z kluczem sieci i otwartym oknem.
    esp_err_t e = thread_erase_network();
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "zwolnienie przerwane - stos Thread zajęty, nic nie zmieniono; spróbuj ponownie");
        return e;
    }
#endif
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_claim_reset(&s_claim, box_now_ms(), 0);  // do restartu żadnych przejęć
    xSemaphoreGive(s_lock);
    esp_err_t t = box_cfg_clear_token();
    if (t != ESP_OK) {
        ESP_LOGE(TAG, "nie udało się usunąć tokenu: %s", esp_err_to_name(t));
    }
    box_cfg_set_claim_window_flag();
#if CONFIG_M2S_BOX_ZIGBEE_RCP
    ESP_LOGW(TAG, "pudełko zwolnione: token skasowany - restart z otwartym oknem przejęcia");
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
    ESP_LOGW(TAG, "pudełko zwolnione: sieć Zigbee i token skasowane - restart z otwartym oknem przejęcia");
#else
    ESP_LOGW(TAG, "pudełko zwolnione: sieć Thread i token skasowane - restart z otwartym oknem przejęcia");
#endif
    vTaskDelay(pdMS_TO_TICKS(200));  // dokończenie wypisywania na konsolę
    esp_restart();
    return ESP_OK;
}

bool auth_owner_seen(void)
{
    return s_owner_seen;
}

void auth_open_window(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    m2s_claim_open_window(&s_claim, box_now_ms(), FORCED_WINDOW_MS);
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
