# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

supla_linux_register_extension(
  NAME m2s_device
  INIT_FUNCTION initM2sDeviceExtension
  SOURCES
    ${CMAKE_CURRENT_LIST_DIR}/m2s_device.cpp
    ${CMAKE_CURRENT_LIST_DIR}/zigbee_pairing.cpp
  INCLUDE_DIRS
    ${SUPLA_LINUX_PORT_DIR}
    ${_SUPLA_ROOT_FROM_LINUX}/src
)
