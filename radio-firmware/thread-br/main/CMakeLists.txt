# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Pudełko Thread (thread.c), radio Zigbee (rcp.c) albo koordynator Zigbee (zncp.c) - rodzaj z CONFIG_M2S_BOX_* (sdkconfig.defaults.<rodzaj>).
# Zależność od stosu Zigbee po rodzaju z właściwości budowy (CONFIG_* nie ma przy rozwijaniu zależności).
idf_build_get_property(m2s_kind M2S_BOX_KIND)
set(M2S_ZB_LIB "")
if(m2s_kind STREQUAL "zigbee-ncp")
    set(M2S_ZB_LIB m2s_zigbee)
endif()
set(srcs "main.c" "box.c" "auth.c" "wifi.c" "mdns_svc.c" "http_api.c" "ota.c" "serial.c" "status_led.c"
         "health.c" "tls_cert.c")
if(CONFIG_M2S_XIAO_EXTERNAL_ANTENNA)
    list(APPEND srcs "antenna.c")
endif()
if(CONFIG_M2S_BOX_ZIGBEE_RCP)
    list(APPEND srcs "rcp.c")
elseif(CONFIG_M2S_BOX_ZIGBEE_NCP)
    list(APPEND srcs "zncp.c" "zncp_z2s.c")
else()
    list(APPEND srcs "thread.c")
endif()
idf_component_register(SRCS ${srcs}
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES m2s_core openthread ieee802154 esp_wifi esp_netif esp_event nvs_flash
                                     esp_http_server esp_https_server app_update esp_app_format esp_coex esp_timer
                                     json mbedtls vfs esp_partition esp_driver_uart
                                     esp_driver_usb_serial_jtag esp_driver_gpio mdns led_strip bootloader_support
                                     ${M2S_ZB_LIB})
# Opis M2S (numer bezpieczeństwa) zostaje w obrazie zawsze - czyta go OTA z przychodzącego pliku.
target_link_libraries(${COMPONENT_LIB} INTERFACE "-u m2s_fw_desc")
if(CONFIG_M2S_BOX_ZIGBEE_RCP)
    # NCP HDLC z ESP-IDF pisze przez otPlatUartSend; pudełko Zigbee podstawia własną funkcję, która
    # przekazuje bajty do sesji TLS (rcp.c, opis na początku pliku).
    target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=otPlatUartSend" "-Wl,--wrap=otPlatRadioReceiveDone")
endif()
