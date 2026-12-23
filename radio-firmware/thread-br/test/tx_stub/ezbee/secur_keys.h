// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Atrapa tablicy kluczy esp-zigbee-lib 2.1.1 (pola używane przez zncp_keys.c, implementacja w test_core.c).
#pragma once

#include <stdint.h>

typedef int ezb_err_t;
enum { EZB_ERR_NONE = 0, EZB_ERR_NO_MEM = 1, EZB_ERR_NOT_FOUND = 5, EZB_ERR_EXISTED = 10 };
typedef struct {
    uint8_t u8[8];
} ezb_extaddr_t;
typedef struct {
    ezb_extaddr_t device_address;
    uint32_t outgoing_frame_cntr, incoming_frame_cntr;
    uint8_t key_attr, key_type;
    uint8_t link_key[16];
} ezb_secur_device_key_pair_info_t;

ezb_err_t ezb_secur_set_device_key_pair(const ezb_secur_device_key_pair_info_t *key);
ezb_err_t ezb_secur_get_device_key_pair(const ezb_extaddr_t *ieee, ezb_secur_device_key_pair_info_t *key);
ezb_err_t ezb_secur_remove_device_key_pair(const ezb_extaddr_t *ieee);
