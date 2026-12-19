// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "box.h"
#include "antenna_trial.h"
#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nvs.h"

#if !CONFIG_IDF_TARGET_ESP32C6 || !CONFIG_M2S_XIAO_EXTERNAL_ANTENNA
#error "Przełącznik anteny jest tylko dla wariantu XIAO ESP32-C6"
#endif
#if (CONFIG_M2S_STATUS_LED_PIN == 3 || CONFIG_M2S_STATUS_LED_PIN == 14) || \
    (CONFIG_M2S_CLAIM_BUTTON_PIN == 3 || CONFIG_M2S_CLAIM_BUTTON_PIN == 14)
#error "GPIO3 i GPIO14 są zarezerwowane dla przełącznika anteny XIAO ESP32-C6"
#endif

#define TAG "m2s_antenna"
#define ENABLE_PIN GPIO_NUM_3
#define SELECT_PIN GPIO_NUM_14
#define NVS_KEY "ant_ext"

static SemaphoreHandle_t s_lock;
static esp_timer_handle_t s_timer;
static antenna_state_t s_state;

static bool load_external(void)
{
    nvs_handle_t h;
    uint8_t value = 1;
    esp_err_t err = nvs_open("m2s", NVS_READONLY, &h);
    if (err == ESP_OK) {
        err = nvs_get_u8(h, NVS_KEY, &value);
        nvs_close(h);
    }
    if (err != ESP_OK && err != ESP_ERR_NVS_NOT_FOUND) {
        ESP_LOGW(TAG, "Odczyt anteny: %s", esp_err_to_name(err));
    }
    return err != ESP_OK || value != 0;
}

static esp_err_t save_external(bool external)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open("m2s", NVS_READWRITE, &h);
    if (err == ESP_OK) {
        err = nvs_set_u8(h, NVS_KEY, external);
        if (err == ESP_OK) {
            err = nvs_commit(h);
        }
        nvs_close(h);
    }
    return err;
}

static void select_antenna(void)
{
    ESP_ERROR_CHECK(gpio_set_level(SELECT_PIN, antenna_external(&s_state)));
}

// Wszystkie zmiany od rozpoczęcia do zakończenia próby chroni s_lock.
// W NVS przez cały czas próby pozostaje poprzedni wybór (także po utracie zasilania).
static void finish_locked(bool saved)
{
    ESP_ERROR_CHECK(esp_timer_stop(s_timer));
    antenna_finish(&s_state, saved);
    select_antenna();
}

static int refresh_locked(void)
{
    int left = antenna_seconds_left(&s_state, box_now_ms());
    if (s_state.id && !left) {
        finish_locked(false);
    }
    return left;
}

static void check_timeout(void *arg)
{
    // Nie blokujemy zadania esp_timer na czas zapisu NVS. Gdy blokada jest zajęta,
    // następne wywołanie sprawdzi termin ponownie.
    if (xSemaphoreTake(s_lock, 0) == pdTRUE) {
        refresh_locked();
        xSemaphoreGive(s_lock);
    }
}

void antenna_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    ESP_ERROR_CHECK(s_lock ? ESP_OK : ESP_ERR_NO_MEM);
    const esp_timer_create_args_t args = {.callback = check_timeout, .name = "antenna"};
    ESP_ERROR_CHECK(esp_timer_create(&args, &s_timer));
    s_state.saved_external = load_external();

    gpio_config_t io = {.pin_bit_mask = 1ULL << ENABLE_PIN, .mode = GPIO_MODE_OUTPUT};
    ESP_ERROR_CHECK(gpio_config(&io));
    ESP_ERROR_CHECK(gpio_set_level(ENABLE_PIN, 0));
    vTaskDelay(pdMS_TO_TICKS(100) + 1);
    io.pin_bit_mask = 1ULL << SELECT_PIN;
    ESP_ERROR_CHECK(gpio_config(&io));
    select_antenna();
    ESP_LOGI(TAG, "XIAO ESP32-C6: antena %s", s_state.saved_external ? "zewnętrzna U.FL" : "wewnętrzna");
}

antenna_status_t antenna_status(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int left = refresh_locked();
    antenna_status_t status = {
        .external = antenna_external(&s_state),
        .pending = s_state.id != 0,
        .remaining_s = left,
        .trial_id = s_state.id,
    };
    xSemaphoreGive(s_lock);
    return status;
}

esp_err_t antenna_trial(bool external, uint32_t trial_id)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    esp_err_t err = ESP_OK;
    if (refresh_locked()) {
        err = ESP_ERR_INVALID_STATE;
    } else if (external != s_state.saved_external) {
        if (!antenna_begin(&s_state, trial_id, box_now_ms())) {
            err = ESP_ERR_INVALID_ARG;
        } else {
            err = esp_timer_start_periodic(s_timer, 100000);
            if (err == ESP_OK) {
                select_antenna();
            } else {
                antenna_finish(&s_state, false);
            }
        }
    }
    xSemaphoreGive(s_lock);
    return err;
}

esp_err_t antenna_confirm(uint32_t trial_id)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    refresh_locked();
    esp_err_t err = ESP_ERR_INVALID_STATE;
    if (antenna_can_confirm(&s_state, trial_id, box_now_ms())) {
        err = save_external(antenna_external(&s_state));
        finish_locked(err == ESP_OK);
    }
    xSemaphoreGive(s_lock);
    return err;
}
