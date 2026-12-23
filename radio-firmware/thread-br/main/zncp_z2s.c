// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Migracja 16 KiB pamięci stosu 1.x do Zigbee NVS. Istniejąca tabela partycji C5/C6
// pozostawia miejsce na źródło przed ota_0. NVS przechowuje stan przed każdą zmianą flash.

#include <string.h>

#include "box.h"
#include "esp_crc.h"
#include "esp_log.h"
#include "esp_partition.h"
#include "esp_zigbee.h"
#include "freertos/FreeRTOS.h"
#include "mbedtls/platform_util.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "zncp_z2s.h"

#define TAG "m2s_z2s"
#define SOURCE_ADDR 0x1c000
#define SOURCE_LABEL "zb_storage"
#define JOB_KEY "z2s_job"

enum {
    Z2S_NONE,
    Z2S_STAGING,     // może istnieć niepełne źródło, stara sieć jest nienaruszona
    Z2S_PENDING,     // źródło zapisane, można rozpocząć migrację
    Z2S_CONVERTING,  // zb_nvs mogła już zostać wymazana, nie wznawiamy migracji
    Z2S_CHECKING,    // jeden start stosu sprawdza przeniesioną sieć
    Z2S_OK,
    Z2S_FAILED,
};

typedef struct {
    uint32_t phase;
    uint32_t id;
    uint32_t crc;
    uint8_t ieee[8];
} z2s_job_t;

static const esp_partition_t *s_source;
static portMUX_TYPE s_job_lock = portMUX_INITIALIZER_UNLOCKED;
static z2s_job_t s_job;

static z2s_job_t job_get(void)
{
    portENTER_CRITICAL(&s_job_lock);
    z2s_job_t job = s_job;
    portEXIT_CRITICAL(&s_job_lock);
    return job;
}

static void job_set(z2s_job_t job)
{
    portENTER_CRITICAL(&s_job_lock);
    s_job = job;
    portEXIT_CRITICAL(&s_job_lock);
}

static esp_err_t set_phase(z2s_job_t *job, uint32_t phase)
{
    nvs_handle_t nvs;
    esp_err_t err = nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &nvs);
    if (err == ESP_OK) {
        z2s_job_t next = *job;
        next.phase = phase;
        if (phase == Z2S_OK || phase == Z2S_FAILED) {
            memset(next.ieee, 0, sizeof(next.ieee));
            next.crc = 0;
        }
        err = nvs_set_blob(nvs, JOB_KEY, &next, sizeof(next));
        if (err == ESP_OK) {
            err = nvs_commit(nvs);
        }
        nvs_close(nvs);
        if (err == ESP_OK) {
            *job = next;
            job_set(next);
        }
    }
    return err;
}

static esp_err_t load_job(z2s_job_t *job)
{
    nvs_handle_t nvs;
    esp_err_t err = nvs_open(ZNCP_NVS_NS, NVS_READONLY, &nvs);
    if (err == ESP_OK) {
        size_t len = sizeof(*job);
        err = nvs_get_blob(nvs, JOB_KEY, job, &len);
        nvs_close(nvs);
        if (err == ESP_OK && (len != sizeof(*job) || job->phase == Z2S_NONE ||
                              job->phase > Z2S_FAILED || job->id == 0)) {
            return ESP_ERR_INVALID_STATE;
        }
    }
    return err == ESP_ERR_NVS_NOT_FOUND ? ESP_OK : err;
}

static bool source_integrity(bool blank, uint32_t expected_crc)
{
    uint8_t data[512];
    uint32_t crc = 0;
    bool ok = true;
    for (size_t offset = 0; offset < Z2S_IMAGE_LEN && ok; offset += sizeof(data)) {
        if (esp_partition_read(s_source, offset, data, sizeof(data)) != ESP_OK) {
            ok = false;
        } else if (blank) {
            for (size_t i = 0; i < sizeof(data) && ok; ++i) {
                ok = data[i] == 0xff;
            }
        } else {
            crc = esp_crc32_le(crc, data, sizeof(data));
        }
    }
    mbedtls_platform_zeroize(data, sizeof(data));
    return ok && (blank || crc == expected_crc);
}

static esp_err_t register_source(void)
{
    const esp_partition_t *phy = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_PHY,
                                                         "phy_init");
    const esp_partition_t *ota = esp_partition_find_first(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_APP_OTA_0,
                                                         "ota_0");
    if (!phy || !ota || phy->address + phy->size != SOURCE_ADDR || ota->address != SOURCE_ADDR + Z2S_IMAGE_LEN ||
        esp_partition_find_first(ESP_PARTITION_TYPE_ANY, ESP_PARTITION_SUBTYPE_ANY, SOURCE_LABEL)) {
        return ESP_ERR_NOT_SUPPORTED;
    }
    return esp_partition_register_external(NULL, SOURCE_ADDR, Z2S_IMAGE_LEN, SOURCE_LABEL,
                                           ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_FAT, &s_source);
}

static esp_err_t clear_source(void)
{
    esp_err_t err = esp_partition_erase_range(s_source, 0, Z2S_IMAGE_LEN);
    if (err == ESP_OK && !source_integrity(true, 0)) {
        err = ESP_FAIL;
    }
    return err;
}

/** Usuwa tylko parametry dawnej sieci. Dziennik importu pozostaje do następnej fazy. */
static esp_err_t clear_network(void)
{
    static const char *const keys[] = {"form", "pan", "fc", "ieee", "keyold"};
    nvs_handle_t nvs;
    esp_err_t err = nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &nvs);
    if (err == ESP_OK) {
        for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]) && err == ESP_OK; ++i) {
            err = nvs_erase_key(nvs, keys[i]);
            if (err == ESP_ERR_NVS_NOT_FOUND) {
                err = ESP_OK;
            }
        }
        if (err == ESP_OK) {
            err = nvs_commit(nvs);
        }
        nvs_close(nvs);
    }
    return err == ESP_OK ? nvs_flash_erase_partition(ZNCP_ZB_PARTITION) : err;
}

static esp_err_t finish_failure(z2s_job_t *job)
{
    esp_err_t err = clear_source();
    if (err == ESP_OK && (job->phase == Z2S_CONVERTING || job->phase == Z2S_CHECKING)) {
        err = clear_network();
    }
    return err == ESP_OK ? set_phase(job, Z2S_FAILED) : err;
}

bool zncp_z2s_busy(void)
{
    uint32_t phase = job_get().phase;
    return phase >= Z2S_STAGING && phase <= Z2S_CHECKING;
}

const char *zncp_z2s_status(uint32_t *id)
{
    z2s_job_t job = job_get();
    *id = job.id;
    switch (job.phase) {
    case Z2S_NONE:
        return s_source ? "ready" : NULL;
    case Z2S_OK:
        return "ok";
    case Z2S_FAILED:
        return "failed";
    default:
        return "pending";
    }
}

esp_err_t z2s_stage(uint32_t id, const uint8_t ieee[8], const uint8_t image[Z2S_IMAGE_LEN])
{
    if (!s_source || !source_integrity(true, 0)) {
        return ESP_ERR_NOT_SUPPORTED;
    }
    z2s_job_t job = {.id = id, .crc = esp_crc32_le(0, image, Z2S_IMAGE_LEN)};
    memcpy(job.ieee, ieee, sizeof(job.ieee));
    esp_err_t err = set_phase(&job, Z2S_STAGING);
    if (err != ESP_OK) {
        return err;
    }
    err = esp_partition_write(s_source, 0, image, Z2S_IMAGE_LEN);
    if (err == ESP_OK && !source_integrity(false, job.crc)) {
        err = ESP_FAIL;
    }
    if (err == ESP_OK) {
        err = set_phase(&job, Z2S_PENDING);
    }
    if (err != ESP_OK && finish_failure(&job) != ESP_OK) {
        // Kolejny start spróbuje dokończyć kasowanie źródła.
        ota_schedule_reboot(1000);
    }
    return err;
}

esp_err_t z2s_boot(void)
{
    z2s_job_t job = {0};
    esp_err_t err = load_job(&job);
    if (err != ESP_OK) {
        return err;
    }
    job_set(job);

    err = register_source();
    if (err != ESP_OK) {
        return zncp_z2s_busy() ? err : ESP_OK;
    }
    if (!zncp_z2s_busy()) {
        // Obszar z obcymi danymi jest niedostępny dla importu.
        if (!source_integrity(true, 0)) {
            esp_partition_deregister_external(s_source);
            s_source = NULL;
        }
        return ESP_OK;
    }
    if (job.phase != Z2S_PENDING || !source_integrity(false, job.crc)) {
        ESP_LOGW(TAG, "przerwany import Z2S");
        return finish_failure(&job);
    }

    err = set_phase(&job, Z2S_CONVERTING);
    if (err != ESP_OK) {
        return err;
    }
    err = clear_network();
    if (err == ESP_OK) {
        err = nvs_flash_init_partition(ZNCP_ZB_PARTITION);
    }
    if (err == ESP_OK) {
        ezb_extaddr_t ieee;
        memcpy(ieee.u8, job.ieee, sizeof(job.ieee));
        const esp_zigbee_nvram_mig_config_t config = {
            .source_partition_name = SOURCE_LABEL,
            .destination_partition_name = ZNCP_ZB_PARTITION,
            .ieee_addr = &ieee,
        };
        err = esp_zigbee_nvram_migrate(&config);
    }
    if (err == ESP_OK) {
        nvs_handle_t nvs;
        err = nvs_open(ZNCP_NVS_NS, NVS_READWRITE, &nvs);
        if (err == ESP_OK) {
            err = nvs_set_blob(nvs, "ieee", job.ieee, sizeof(job.ieee));
            if (err == ESP_OK) {
                err = nvs_commit(nvs);
            }
            nvs_close(nvs);
        }
    }
    if (err == ESP_OK) {
        err = clear_source();
    }
    if (err == ESP_OK) {
        err = set_phase(&job, Z2S_CHECKING);
    }
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "konwersja Z2S przerwana (%s)", esp_err_to_name(err));
        return finish_failure(&job);
    }
    return ESP_OK;
}

bool z2s_checking(void)
{
    return job_get().phase == Z2S_CHECKING;
}

esp_err_t z2s_confirm(const uint8_t ieee[8])
{
    z2s_job_t job = job_get();
    if (memcmp(ieee, job.ieee, sizeof(job.ieee)) != 0) {
        return ESP_ERR_INVALID_STATE;
    }
    return set_phase(&job, Z2S_OK);
}
