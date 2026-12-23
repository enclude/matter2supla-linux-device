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
    list(APPEND srcs "zncp.c" "zncp_form.c" "zncp_keys.c" "zncp_z2s.c")
    if(CONFIG_M2S_C5_5G_ONLY)
        list(APPEND srcs "zncp_tx.c")
    endif()
    if(CONFIG_M2S_ZB_JOIN_RESTART)
        list(APPEND srcs "zncp_join.c")
    endif()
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
if(CONFIG_M2S_ZB_JOIN_RESTART)
    # Definicja ma zastąpić słabą z biblioteki, a w kodzie projektu nikt jej nie wywołuje.
    target_link_libraries(${COMPONENT_LIB} INTERFACE "-u m2s_zncp_join")
endif()
# Opis M2S (numer bezpieczeństwa) zostaje w obrazie zawsze - czyta go OTA z przychodzącego pliku.
target_link_libraries(${COMPONENT_LIB} INTERFACE "-u m2s_fw_desc")
if(CONFIG_M2S_C5_5G_ONLY)
    # Prywatne punkty wywołania w esp_ieee802154_dev.c z ESP-IDF 5.5.
    # Po zmianie IDF trzeba sprawdzić w szczególności powrót z TX do RX.
    if(NOT (IDF_VERSION_MAJOR EQUAL 5 AND IDF_VERSION_MINOR EQUAL 5)
       OR NOT CONFIG_ESP_COEX_SW_COEXIST_ENABLE OR NOT CONFIG_IEEE802154_TXRX_STATISTIC)
        message(FATAL_ERROR "C5 5 GHz wymaga ESP-IDF 5.5, koegzystencji i statystyk 802.15.4")
    endif()
    idf_component_get_property(i154_dir ieee802154 COMPONENT_DIR)
    idf_component_get_property(i154_hal esp_hal_ieee802154 COMPONENT_LIB)
    target_link_libraries(${COMPONENT_LIB} PRIVATE ${i154_hal})
    set_property(SOURCE zncp_tx.c APPEND PROPERTY INCLUDE_DIRECTORIES "${i154_dir}/private_include")
    target_link_libraries(${COMPONENT_LIB} INTERFACE
        "-Wl,--wrap=ieee802154_set_txrx_pti" "-Wl,--wrap=ieee802154_tx_break_coex_nums_update")
endif()
if(CONFIG_M2S_BOX_ZIGBEE_RCP)
    # NCP HDLC z ESP-IDF pisze przez otPlatUartSend; pudełko Zigbee podstawia własną funkcję, która
    # przekazuje bajty do sesji TLS (rcp.c, opis na początku pliku).
    target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=otPlatUartSend" "-Wl,--wrap=otPlatRadioReceiveDone")
endif()
