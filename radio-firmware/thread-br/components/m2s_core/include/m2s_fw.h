// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Sprawdzanie obrazu OTA niezależne od ESP-IDF (testowane na komputerze):
//  - numer bezpieczeństwa (anty-rollback): każdy obraz niesie własny opis `m2s_fw_desc_t`
//    w sekcji `.rodata_custom_desc`, czyli zaraz po `esp_app_desc_t` (ESP-IDF v5.5,
//    docs/en/api-reference/system/app_image_format.rst). Obraz ze starszym numerem niż
//    działający albo niż najwyższy potwierdzony (NVS) jest odrzucany;
//  - obecność bloku podpisu Secure Boot V2 na końcu obrazu (do porównania z trybem
//    działającego firmware - podpisany / niepodpisany).
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define M2S_FW_DESC_MAGIC 0x5653324DU  // „M2SV” (little-endian)

typedef struct {
    uint32_t magic;             // M2S_FW_DESC_MAGIC
    uint32_t security_version;  // CONFIG_M2S_FW_SECURITY_VERSION
    uint32_t reserved[2];
} m2s_fw_desc_t;

// Położenie w pliku obrazu aplikacji: esp_image_header_t (24 B) + esp_image_segment_header_t (8 B)
// + esp_app_desc_t (256 B).
#define M2S_FW_DESC_OFFSET 288
// Blok podpisu Secure Boot V2 (RSA albo ECDSA v2): sektor 4096 B na końcu obrazu wyrównanego
// do 4096 B; pierwszy blok: bajt 0 = 0xE7, bajt 1 = wersja, CRC32 (zlib) pierwszych 1196 B
// zapisane zaraz po nich (esp_rom/<układ>/include/<układ>/rom/secure_boot.h, espsecure).
#define M2S_SBV2_SECTOR 4096
#define M2S_SBV2_CHECK_LEN 1200

typedef enum {
    M2S_FW_OK = 0,
    M2S_FW_NO_SECVER,  // obraz bez opisu M2S (starszy firmware albo obcy projekt)
    M2S_FW_TOO_OLD,    // numer bezpieczeństwa mniejszy niż wymagany
} m2s_fw_result_t;

/**
 * `desc` = M2S_FW_DESC_OFFSET.. bajty obrazu (co najmniej sizeof(m2s_fw_desc_t)),
 * `required` = max(numer działającego firmware, najwyższy potwierdzony). Numer obrazu w `*secver`.
 */
m2s_fw_result_t m2s_fw_check_secver(const uint8_t *desc, size_t len, uint32_t required, uint32_t *secver);

/** CRC32 jak zlib.crc32 / esp_rom_crc32_le(0, ...). */
uint32_t m2s_crc32(const uint8_t *data, size_t len);

/** Czy obraz o długości `total` ma na końcu sektor podpisu; `sector` = pierwsze bajty ostatnich 4096 B. */
bool m2s_fw_has_sbv2_sector(size_t total, const uint8_t *sector, size_t len);

#ifdef __cplusplus
}
#endif
