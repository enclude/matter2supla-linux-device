// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Nadzór: co 5 s sprawdza, czy zadanie OpenThread odpowiada (zakleszczenie = restart),
// odświeża TXT mDNS i diodę, potwierdza firmware po OTA. Samo zadanie jest pod watchdogiem
// zadań (CONFIG_ESP_TASK_WDT_PANIC: zawieszenie = restart). Opcjonalnie przycisk: krótkie
// naciśnięcie otwiera okno przejęcia, przytrzymanie 5 s zwalnia pudełko (jak `unclaim`).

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
#define TICK_MS 100
#define HEALTH_EVERY 50          // co 5 s
#define BUTTON_SHORT_MAX 30      // krótkie naciśnięcie: do 3 s
#define BUTTON_LONG 50           // przytrzymanie: 5 s

#if CONFIG_M2S_BOX_ZIGBEE_RCP
// Pudełko Zigbee: zadanie OpenThread (RCP) też trzyma blokadę stosu; „w sieci” = jest klient strumienia.
static void radio_tick(bool lock_ok)
{
    rcp_status_t rs;
    rcp_get_status(&rs);
    mdns_svc_update(NULL);
    if (!wifi_has_credentials()) {
        status_led_set(LED_NO_WIFI_CONFIG);
    } else if (!wifi_is_connected()) {
        status_led_set(LED_WIFI_CONNECTING);
    } else {
        status_led_set(rs.connected ? LED_OK : LED_NO_THREAD);
    }
    (void)lock_ok;
}
#define LOCK_PROBE rcp_lock_probe
#define RADIO_OTA_OK() true
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
// Koordynator Zigbee: blokadę trzyma zadanie stosu Zigbee; „w sieci” = sieć Zigbee działa.
static void radio_tick(bool lock_ok)
{
    zncp_status_t zs;
    zncp_get_status(&zs);
    mdns_svc_update(NULL);
    if (!wifi_has_credentials()) {
        status_led_set(LED_NO_WIFI_CONFIG);
    } else if (!wifi_is_connected()) {
        status_led_set(LED_WIFI_CONNECTING);
    } else {
        status_led_set(zs.net_state == 2 ? LED_OK : LED_NO_THREAD);
    }
    (void)lock_ok;
}
#define LOCK_PROBE zncp_lock_probe
#define RADIO_OTA_OK() zncp_ota_ok()
#else
static bool thread_attached(const thread_status_t *ts)
{
    return !strcmp(ts->role, "child") || !strcmp(ts->role, "router") || !strcmp(ts->role, "leader");
}

static void radio_tick(bool lock_ok)
{
    (void)lock_ok;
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
}
#define LOCK_PROBE thread_lock_probe
#define RADIO_OTA_OK() true
#endif

static void health_task(void *arg)
{
    esp_task_wdt_add(NULL);
    int lock_fails = 0;
    int button_ticks = 0;
    for (uint32_t tick = 0;; tick++) {
        esp_task_wdt_reset();
        if (tick % HEALTH_EVERY == 0) {
            bool lock_ok = LOCK_PROBE(LOCK_PROBE_MS);
            if (!lock_ok) {
                lock_fails++;
                ESP_LOGE(TAG, "zadanie stosu radia nie odpowiada (%d/%d)", lock_fails, LOCK_FAILS_MAX);
                if (lock_fails >= LOCK_FAILS_MAX) {
                    esp_restart();
                }
            } else {
                lock_fails = 0;
            }
            esp_task_wdt_reset();
            radio_tick(lock_ok);
            ota_check_pending(lock_ok && RADIO_OTA_OK() && http_api_running());
        }
#if CONFIG_M2S_CLAIM_BUTTON
        if (gpio_get_level(CONFIG_M2S_CLAIM_BUTTON_PIN) == 0) {
            if (++button_ticks == BUTTON_LONG) {
                auth_release();  // przy sukcesie restart; przy błędzie (stos zajęty) nic się nie zmienia
            }
        } else {
            if (button_ticks > 0 && button_ticks <= BUTTON_SHORT_MAX) {
                auth_open_window();
            }
            button_ticks = 0;
        }
#else
        (void)button_ticks;
#endif
        vTaskDelay(pdMS_TO_TICKS(TICK_MS));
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
