# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
idf_component_register(SRCS "main.c" "box.c" "auth.c" "wifi.c" "thread.c" "mdns_svc.c" "http_api.c"
                            "ota.c" "serial.c" "status_led.c" "health.c" "tls_cert.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES m2s_core openthread esp_wifi esp_netif esp_event nvs_flash
                                     esp_http_server esp_https_server app_update esp_app_format esp_coex esp_timer
                                     json mbedtls vfs esp_partition esp_driver_uart
                                     esp_driver_usb_serial_jtag esp_driver_gpio mdns led_strip bootloader_support)
# Opis M2S (numer bezpieczeństwa) zostaje w obrazie zawsze - czyta go OTA z przychodzącego pliku.
target_link_libraries(${COMPONENT_LIB} INTERFACE "-u m2s_fw_desc")
