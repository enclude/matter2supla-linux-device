// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Aktualizacja firmware przez HTTP (POST /api/ota, treść = plik aplikacji .bin) z wycofaniem:
// nowy obraz musi w CONFIG_M2S_OTA_VERIFY_MIN minut połączyć się z Wi-Fi i uruchomić API,
// inaczej bootloader wraca do poprzedniego (CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE).

#include <string.h>

#include "box.h"
#include "esp_app_desc.h"
#include "esp_app_format.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "sdkconfig.h"

#define TAG "m2s_ota"
#define CHUNK 4096
#define MAX_TIMEOUTS 5

static int recv_some(httpd_req_t *req, char *buf, size_t len)
{
    for (int tries = 0; tries < MAX_TIMEOUTS; tries++) {
        int r = httpd_req_recv(req, buf, len);
        if (r == HTTPD_SOCK_ERR_TIMEOUT) {
            continue;
        }
        return r;
    }
    return -1;
}

esp_err_t ota_handle_upload(httpd_req_t *req, char *version, size_t version_cap, const char **err)
{
    const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
    if (!part) {
        *err = "no_ota_partition";
        return ESP_FAIL;
    }
    size_t total = req->content_len;
    const size_t head = sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t) + sizeof(esp_app_desc_t);
    if (total < head) {
        *err = "image_too_small";
        return ESP_ERR_INVALID_SIZE;
    }
    if (total > part->size) {
        *err = "image_too_large";
        return ESP_ERR_INVALID_SIZE;
    }
    char *buf = malloc(CHUNK);
    if (!buf) {
        *err = "no_memory";
        return ESP_ERR_NO_MEM;
    }
    // Pierwszy fragment: nagłówek obrazu i opis aplikacji - odrzucamy obce firmware
    // (inny układ albo inny projekt, np. ot_rcp) przed skasowaniem czegokolwiek.
    size_t got = 0;
    while (got < head) {
        int r = recv_some(req, buf + got, CHUNK - got);
        if (r <= 0) {
            free(buf);
            *err = "receive_failed";
            return ESP_FAIL;
        }
        got += (size_t)r;
    }
    const esp_image_header_t *ih = (const esp_image_header_t *)buf;
    const esp_app_desc_t *ad =
        (const esp_app_desc_t *)(buf + sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t));
    const esp_app_desc_t *mine = esp_app_get_description();
    if (ih->magic != ESP_IMAGE_HEADER_MAGIC || ad->magic_word != ESP_APP_DESC_MAGIC_WORD) {
        free(buf);
        *err = "not_an_app_image";
        return ESP_ERR_INVALID_ARG;
    }
    if (ih->chip_id != CONFIG_IDF_FIRMWARE_CHIP_ID) {
        free(buf);
        *err = "wrong_chip";
        return ESP_ERR_INVALID_ARG;
    }
    if (strncmp(ad->project_name, mine->project_name, sizeof(ad->project_name)) != 0) {
        free(buf);
        *err = "wrong_project";
        return ESP_ERR_INVALID_ARG;
    }
    strlcpy(version, ad->version, version_cap);
    ESP_LOGW(TAG, "aktualizacja do wersji %s (%u B) na partycję %s", version, (unsigned)total, part->label);

    esp_ota_handle_t h;
    esp_err_t e = esp_ota_begin(part, OTA_WITH_SEQUENTIAL_WRITES, &h);
    if (e != ESP_OK) {
        free(buf);
        *err = "ota_begin_failed";
        return e;
    }
    size_t written = 0;
    e = esp_ota_write(h, buf, got);
    written = got;
    while (e == ESP_OK && written < total) {
        size_t want = total - written < CHUNK ? total - written : CHUNK;
        int r = recv_some(req, buf, want);
        if (r <= 0) {
            e = ESP_FAIL;
            *err = "receive_failed";
            break;
        }
        e = esp_ota_write(h, buf, (size_t)r);
        written += (size_t)r;
    }
    free(buf);
    if (e != ESP_OK) {
        esp_ota_abort(h);
        if (!*err) {
            *err = "write_failed";
        }
        return e;
    }
    e = esp_ota_end(h);
    if (e != ESP_OK) {
        *err = e == ESP_ERR_OTA_VALIDATE_FAILED ? "image_invalid" : "ota_end_failed";
        return e;
    }
    e = esp_ota_set_boot_partition(part);
    if (e != ESP_OK) {
        *err = "set_boot_failed";
        return e;
    }
    ESP_LOGW(TAG, "nowy firmware zapisany - restart");
    return ESP_OK;
}

static void reboot_cb(void *arg)
{
    esp_restart();
}

void ota_schedule_reboot(int delay_ms)
{
    static esp_timer_handle_t t;
    if (!t) {
        const esp_timer_create_args_t a = {.callback = reboot_cb, .name = "m2s_reboot"};
        if (esp_timer_create(&a, &t) != ESP_OK) {
            esp_restart();
        }
    }
    esp_timer_start_once(t, (uint64_t)delay_ms * 1000);
}

void ota_check_pending(bool healthy)
{
    static bool done;
    if (done) {
        return;
    }
    esp_ota_img_states_t st;
    const esp_partition_t *running = esp_ota_get_running_partition();
    if (esp_ota_get_state_partition(running, &st) != ESP_OK || st != ESP_OTA_IMG_PENDING_VERIFY) {
        done = true;
        return;
    }
    if (healthy) {
        esp_ota_mark_app_valid_cancel_rollback();
        ESP_LOGW(TAG, "nowy firmware potwierdzony (Wi-Fi i API działają)");
        done = true;
    } else if (box_now_ms() > (int64_t)CONFIG_M2S_OTA_VERIFY_MIN * 60 * 1000) {
        ESP_LOGE(TAG, "nowy firmware nie połączył się z siecią w %d min - powrót do poprzedniego",
                 CONFIG_M2S_OTA_VERIFY_MIN);
        esp_ota_mark_app_invalid_rollback_and_reboot();
    }
}
