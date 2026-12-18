# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Pudełko radiowe Matter2Supla (ESP-IDF v5.5), dwa rodzaje z jednego kodu:
#   thread-br  (domyślny)  samodzielny router graniczny Thread z Wi-Fi,
#   zigbee-rcp             radio 802.15.4 (OpenThread RCP) dla stosu Zigbee na serwerze, Spinel przez TLS,
#   zigbee-ncp             koordynator Zigbee na układzie (esp-zigbee-lib), protokół M2S-ZNCP przez TLS.
# Rodzaj: idf.py -DM2S_BOX_KIND=zigbee-rcp ... (build-docker.sh buduje oba). Rodzaj wybiera plik
# sdkconfig.defaults.<rodzaj> i nazwę projektu - OTA odrzuca obraz innego rodzaju (wrong_project).
cmake_minimum_required(VERSION 3.16)

# Wersja firmware: skrypt budowy podaje wynik `git describe` (kopia projektu w /tmp nie ma .git).
if(DEFINED ENV{M2S_FW_VERSION} AND NOT "$ENV{M2S_FW_VERSION}" STREQUAL "")
    set(PROJECT_VER "$ENV{M2S_FW_VERSION}")
endif()

if(NOT DEFINED M2S_BOX_KIND)
    set(M2S_BOX_KIND "thread-br")
endif()
if(M2S_BOX_KIND STREQUAL "zigbee-rcp")
    set(SDKCONFIG_DEFAULTS "sdkconfig.defaults;sdkconfig.defaults.zigbee-rcp")
    set(M2S_PROJECT m2s_zigbee_rcp)
elseif(M2S_BOX_KIND STREQUAL "zigbee-ncp")
    set(SDKCONFIG_DEFAULTS "sdkconfig.defaults;sdkconfig.defaults.zigbee-ncp")
    set(M2S_PROJECT m2s_zigbee_ncp)
    # Stos Zigbee Espressifa tylko w tym rodzaju: komponent z zależnością od esp-zigbee-lib
    # (zigbee-components/m2s_zigbee/idf_component.yml) - pozostałe rodzaje go nie pobierają.
    list(APPEND EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/zigbee-components")
elseif(M2S_BOX_KIND STREQUAL "thread-br")
    set(M2S_PROJECT m2s_thread_br)
else()
    message(FATAL_ERROR "M2S_BOX_KIND: thread-br, zigbee-rcp albo zigbee-ncp (podano ${M2S_BOX_KIND})")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
# Rodzaj widoczny także przy rozwijaniu zależności komponentów (tam nie ma jeszcze sdkconfig).
idf_build_set_property(M2S_BOX_KIND "${M2S_BOX_KIND}")
project(${M2S_PROJECT})

# Stary sdkconfig innego rodzaju (np. po zmianie M2S_BOX_KIND w tym samym katalogu) dałby obraz
# z nazwą jednego projektu i kodem drugiego.
if((M2S_BOX_KIND STREQUAL "zigbee-rcp") AND NOT CONFIG_M2S_BOX_ZIGBEE_RCP)
    message(FATAL_ERROR "sdkconfig nie jest dla pudełka zigbee-rcp - usuń sdkconfig i build")
endif()
if((M2S_BOX_KIND STREQUAL "zigbee-ncp") AND NOT CONFIG_M2S_BOX_ZIGBEE_NCP)
    message(FATAL_ERROR "sdkconfig nie jest dla pudełka zigbee-ncp - usuń sdkconfig i build")
endif()
if((M2S_BOX_KIND STREQUAL "thread-br") AND (CONFIG_M2S_BOX_ZIGBEE_RCP OR CONFIG_M2S_BOX_ZIGBEE_NCP))
    message(FATAL_ERROR "sdkconfig jest dla pudełka Zigbee - usuń sdkconfig i build")
endif()
