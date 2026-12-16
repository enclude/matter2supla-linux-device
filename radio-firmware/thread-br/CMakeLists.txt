# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Pudełko radiowe Matter2Supla: samodzielny router graniczny Thread z Wi-Fi (ESP-IDF v5.5).
cmake_minimum_required(VERSION 3.16)

# Wersja firmware: skrypt budowy podaje wynik `git describe` (kopia projektu w /tmp nie ma .git).
if(DEFINED ENV{M2S_FW_VERSION} AND NOT "$ENV{M2S_FW_VERSION}" STREQUAL "")
    set(PROJECT_VER "$ENV{M2S_FW_VERSION}")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
project(m2s_thread_br)
