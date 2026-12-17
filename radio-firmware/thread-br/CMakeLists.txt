# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Pudełko radiowe Matter2Supla (ESP-IDF v5.5), dwa rodzaje z jednego kodu:
#   thread-br  (domyślny)  samodzielny router graniczny Thread z Wi-Fi,
#   zigbee-rcp             radio 802.15.4 (OpenThread RCP) dla stosu Zigbee na serwerze, Spinel przez TLS.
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
elseif(M2S_BOX_KIND STREQUAL "thread-br")
    set(M2S_PROJECT m2s_thread_br)
else()
    message(FATAL_ERROR "M2S_BOX_KIND: thread-br albo zigbee-rcp (podano ${M2S_BOX_KIND})")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
project(${M2S_PROJECT})

# Stary sdkconfig innego rodzaju (np. po zmianie M2S_BOX_KIND w tym samym katalogu) dałby obraz
# z nazwą jednego projektu i kodem drugiego.
if((M2S_BOX_KIND STREQUAL "zigbee-rcp") AND NOT CONFIG_M2S_BOX_ZIGBEE_RCP)
    message(FATAL_ERROR "sdkconfig nie jest dla pudełka zigbee-rcp - usuń sdkconfig i build")
endif()
if((M2S_BOX_KIND STREQUAL "thread-br") AND CONFIG_M2S_BOX_ZIGBEE_RCP)
    message(FATAL_ERROR "sdkconfig jest dla pudełka zigbee-rcp - usuń sdkconfig i build")
endif()
