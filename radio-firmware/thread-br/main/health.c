// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Nadzór: co 5 s sprawdza, czy zadanie OpenThread odpowiada (zakleszczenie = restart),
// odświeża TXT mDNS i diodę, potwierdza firmware po OTA. Samo zadanie jest pod watchdogiem
// zadań (CONFIG_ESP_TASK_WDT_PANIC: zawieszenie = restart). Opcjonalnie przycisk „unclaim”.

#include <string.h>

#include "box.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_task_wdt.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if CONFIG_M2S_CLAIM_BUTTON
#include "driver/gpio.h"
#endif

#define TAG "m2s_health"
#define LOCK_PROBE_MS 8000
#define LOCK_FAILS_MAX 2

static bool thread_attached(const thread_status_t *ts)
{
    return !strcmp(ts->role, "child") || !strcmp(ts->role, "router") || !strcmp(ts->role, "leader");
}

static void health_task(void *arg)
{
    esp_task_wdt_add(NULL);
    int lock_fails = 0;
    int button_s = 0;
    for (uint32_t tick = 0;; tick++) {
        esp_task_wdt_reset();
        if (tick % 5 == 0) {
            if (!thread_lock_probe(LOCK_PROBE_MS)) {
                lock_fails++;
                ESP_LOGE(TAG, "zadanie OpenThread nie odpowiada (%d/%d)", lock_fails, LOCK_FAILS_MAX);
                if (lock_fails >= LOCK_FAILS_MAX) {
                    esp_restart();
                }
            } else {
                lock_fails = 0;
            }
            esp_task_wdt_reset();
            thread_status_t ts;
            // Bez blokady stosu TXT i dioda zostają przy ostatnich wiarygodnych wartościach.
            bool ts_ok = thread_get_status(&ts);
            if (ts_ok) {
                mdns_svc_update(&ts);
            }
            if (!wifi_has_credentials()) {
                status_led_set(LED_NO_WIFI_CONFIG);
            } else if (!wifi_is_connected()) {
                status_led_set(LED_WIFI_CONNECTING);
            } else if (ts_ok && !thread_attached(&ts)) {
                status_led_set(LED_NO_THREAD);
            } else if (ts_ok) {
                status_led_set(LED_OK);
            }
            ota_check_pending(wifi_is_connected() && http_api_running());
        }
#if CONFIG_M2S_CLAIM_BUTTON
        if (gpio_get_level(CONFIG_M2S_CLAIM_BUTTON_PIN) == 0) {
            if (++button_s == 5) {
                auth_reset();
            }
        } else {
            button_s = 0;
        }
#else
        (void)button_s;
#endif
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
}

void health_start(void)
{
#if CONFIG_M2S_CLAIM_BUTTON
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << CONFIG_M2S_CLAIM_BUTTON_PIN,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    gpio_config(&io);
#endif
    xTaskCreate(health_task, "m2s_health", 4096, NULL, 3, NULL);
}
