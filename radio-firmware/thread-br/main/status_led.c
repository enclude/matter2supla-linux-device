// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Dioda stanu (domyślnie wyłączona w Kconfig - numer GPIO zależy od płytki):
//   szybkie miganie (czerwony)  - brak danych Wi-Fi,
//   wolne miganie (żółty)       - łączenie z Wi-Fi,
//   podwójne mignięcie (niebieski) - Wi-Fi działa, pudełko nie jest w sieci Thread,
//   świeci (zielony)            - Wi-Fi i Thread działają.

#include "box.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if CONFIG_M2S_STATUS_LED_GPIO
#include "driver/gpio.h"
#elif CONFIG_M2S_STATUS_LED_WS2812
#include "led_strip.h"
#endif

static volatile led_state_t s_state = LED_NO_WIFI_CONFIG;

void status_led_set(led_state_t state)
{
    s_state = state;
}

#if CONFIG_M2S_STATUS_LED_NONE

void status_led_init(void)
{
}

#else

#if CONFIG_M2S_STATUS_LED_WS2812
static led_strip_handle_t s_strip;
#endif

static void led_out(bool on, led_state_t st)
{
#if CONFIG_M2S_STATUS_LED_GPIO
    gpio_set_level(CONFIG_M2S_STATUS_LED_PIN, CONFIG_M2S_STATUS_LED_ACTIVE_LOW ? !on : on);
#else
    if (!on) {
        led_strip_clear(s_strip);
        return;
    }
    // Niska jasność - dioda ma informować, nie świecić.
    static const uint8_t rgb[][3] = {{24, 0, 0}, {20, 12, 0}, {0, 0, 24}, {0, 16, 0}};
    led_strip_set_pixel(s_strip, 0, rgb[st][0], rgb[st][1], rgb[st][2]);
    led_strip_refresh(s_strip);
#endif
}

static void led_task(void *arg)
{
    uint32_t tick = 0;
    for (;;) {
        led_state_t st = s_state;
        uint32_t ph = tick % 20;  // 100 ms na krok, cykl 2 s
        bool on;
        switch (st) {
        case LED_NO_WIFI_CONFIG: on = (tick % 4) < 2; break;
        case LED_WIFI_CONNECTING: on = ph < 10; break;
        case LED_NO_THREAD: on = ph < 2 || (ph >= 4 && ph < 6); break;
        case LED_OK:
        default: on = true; break;
        }
        led_out(on, st);
        tick++;
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}

void status_led_init(void)
{
#if CONFIG_M2S_STATUS_LED_GPIO
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << CONFIG_M2S_STATUS_LED_PIN,
        .mode = GPIO_MODE_OUTPUT,
    };
    if (gpio_config(&io) != ESP_OK) {
        return;
    }
#else
    led_strip_config_t sc = {
        .strip_gpio_num = CONFIG_M2S_STATUS_LED_PIN,
        .max_leds = 1,
        .led_model = LED_MODEL_WS2812,
        .color_component_format = LED_STRIP_COLOR_COMPONENT_FMT_GRB,
    };
    led_strip_rmt_config_t rc = {
        .clk_src = RMT_CLK_SRC_DEFAULT,
        .resolution_hz = 10 * 1000 * 1000,
    };
    if (led_strip_new_rmt_device(&sc, &rc, &s_strip) != ESP_OK) {
        return;
    }
#endif
    xTaskCreate(led_task, "m2s_led", 2560, NULL, 2, NULL);
}

#endif
