// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_fw.h"

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

m2s_fw_result_t m2s_fw_check_secver(const uint8_t *desc, size_t len, uint32_t required, uint32_t *secver)
{
    *secver = 0;
    if (!desc || len < sizeof(m2s_fw_desc_t) || rd32(desc) != M2S_FW_DESC_MAGIC) {
        return M2S_FW_NO_SECVER;
    }
    *secver = rd32(desc + 4);
    return *secver < required ? M2S_FW_TOO_OLD : M2S_FW_OK;
}

uint32_t m2s_crc32(const uint8_t *data, size_t len)
{
    uint32_t crc = 0xFFFFFFFFU;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int b = 0; b < 8; b++) {
            crc = (crc >> 1) ^ (0xEDB88320U & (0U - (crc & 1U)));
        }
    }
    return ~crc;
}

bool m2s_fw_has_sbv2_sector(size_t total, const uint8_t *sector, size_t len)
{
    if (!sector || total < 2 * M2S_SBV2_SECTOR || total % M2S_SBV2_SECTOR != 0 || len < M2S_SBV2_CHECK_LEN) {
        return false;
    }
    if (sector[0] != 0xE7 || (sector[1] != 0x02 && sector[1] != 0x03)) {
        return false;  // 0x02 = RSA-3072, 0x03 = ECDSA v2
    }
    return rd32(sector + 1196) == m2s_crc32(sector, 1196);
}
