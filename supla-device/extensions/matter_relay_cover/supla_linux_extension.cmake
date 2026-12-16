# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

supla_linux_register_extension(
  NAME matter_relay_cover
  INIT_FUNCTION initMatterRelayCoverExtension
  SOURCES
    ${CMAKE_CURRENT_LIST_DIR}/matter_relay_cover.cpp
  INCLUDE_DIRS
    ${SUPLA_LINUX_PORT_DIR}
    ${_SUPLA_ROOT_FROM_LINUX}/src
)
