// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Aktualizacja firmware przez HTTP (POST /api/ota, treść = plik aplikacji .bin) z wycofaniem:
// nowy obraz musi w CONFIG_M2S_OTA_VERIFY_MIN minut połączyć się z Wi-Fi i uruchomić API,
// inaczej bootloader wraca do poprzedniego (CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE).
//
// Anty-rollback bez eFuse: obraz niesie numer bezpieczeństwa (m2s_fw_desc, CONFIG_M2S_FW_SECURITY_VERSION).
// Przyjmowany jest tylko obraz z numerem >= max(numer działającego firmware, najwyższy potwierdzony
// numer z NVS). NVS podnosi się, gdy działający obraz jest potwierdzony; `factory-reset yes` go
// kasuje, ale zostaje próg działającego firmware. Bootloader numeru nie sprawdza (to robi dopiero
// anty-rollback ESP-IDF z wypalaniem eFuse - celowo pominięty), więc chroni to tylko drogę przez OTA.
//
// Tryb podpisu: obraz musi mieć blok podpisu Secure Boot V2 dokładnie wtedy, gdy działający firmware
// jest podpisany. W firmware niepodpisanym to zamyka najprostszą drogę do zablokowania właściciela
// (wgranie obrazu podpisanego obcym kluczem - potem tylko obrazy z tym kluczem przechodzą); zmiana
// z niepodpisanego na podpisany wymaga więc jednorazowego wgrania przez USB.

#include <string.h>

#include "box.h"
#include "esp_app_desc.h"
#include "esp_app_format.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "m2s_api.h"
#include "m2s_fw.h"
#include "nvs.h"
#include "sdkconfig.h"

#define TAG "m2s_ota"
#define CHUNK 4096
#define MAX_TIMEOUTS 5
#define NVS_NS "m2s"
#define NVS_MIN_SECVER "fw_minsec"

#if CONFIG_SECURE_SIGNED_ON_UPDATE
#define RUNNING_SIGNED true
#else
#define RUNNING_SIGNED false
#endif

// Opis M2S zaraz po esp_app_desc_t (sekcja z linkera ESP-IDF, `-u m2s_fw_desc` w CMakeLists.txt).
const __attribute__((section(".rodata_custom_desc"))) m2s_fw_desc_t m2s_fw_desc = {
    .magic = M2S_FW_DESC_MAGIC,
    .security_version = CONFIG_M2S_FW_SECURITY_VERSION,
};
_Static_assert(sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t) + sizeof(esp_app_desc_t) ==
                   M2S_FW_DESC_OFFSET,
               "położenie opisu M2S w obrazie");

uint32_t ota_security_version(void)
{
    return m2s_fw_desc.security_version;
}

uint32_t ota_min_security_version(void)
{
    uint32_t v = 0;
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) == ESP_OK) {
        nvs_get_u32(h, NVS_MIN_SECVER, &v);
        nvs_close(h);
    }
    return v;
}

// Tylko w górę; wołane, gdy działający obraz jest potwierdzony.
static void raise_min_security_version(void)
{
    uint32_t mine = ota_security_version();
    if (ota_min_security_version() >= mine) {
        return;
    }
    nvs_handle_t h;
    esp_err_t e = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (e == ESP_OK) {
        e = nvs_set_u32(h, NVS_MIN_SECVER, mine);
        if (e == ESP_OK) {
            e = nvs_commit(h);
        }
        nvs_close(h);
    }
    if (e == ESP_OK) {
        ESP_LOGW(TAG, "najniższy przyjmowany numer bezpieczeństwa firmware: %u", (unsigned)mine);
    } else {
        ESP_LOGE(TAG, "nie udało się zapisać numeru bezpieczeństwa: %s", esp_err_to_name(e));
    }
}

// Kopiuje część fragmentu [off, off + n) obrazu, która wpada w [want, want + cap).
static void capture(uint8_t *dst, size_t want, size_t cap, size_t off, const char *src, size_t n)
{
    size_t lo = off > want ? off : want;
    size_t hi = off + n < want + cap ? off + n : want + cap;
    if (lo < hi) {
        memcpy(dst + (lo - want), src + (lo - off), hi - lo);
    }
}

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
    const size_t head = M2S_FW_DESC_OFFSET + sizeof(m2s_fw_desc_t);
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
    uint32_t required = ota_min_security_version();
    if (required < ota_security_version()) {
        required = ota_security_version();
    }
    uint32_t secver;
    switch (m2s_fw_check_secver((const uint8_t *)buf + M2S_FW_DESC_OFFSET, got - M2S_FW_DESC_OFFSET, required,
                                &secver)) {
    case M2S_FW_NO_SECVER:
        free(buf);
        *err = "no_security_version";
        return ESP_ERR_INVALID_ARG;
    case M2S_FW_TOO_OLD:
        free(buf);
        ESP_LOGE(TAG, "odrzucono obraz z numerem bezpieczeństwa %u (wymagany co najmniej %u)", (unsigned)secver,
                 (unsigned)required);
        *err = "version_too_old";
        return ESP_ERR_INVALID_VERSION;
    case M2S_FW_OK:
    default:
        break;
    }
    strlcpy(version, ad->version, version_cap);
    ESP_LOGW(TAG, "aktualizacja do wersji %s (numer bezpieczeństwa %u, %u B) na partycję %s", version,
             (unsigned)secver, (unsigned)total, part->label);
    // Początek ostatniego sektora - tam byłby blok podpisu (sprawdzane po odebraniu całości).
    uint8_t *sig = calloc(1, M2S_SBV2_CHECK_LEN);
    if (!sig) {
        free(buf);
        *err = "no_memory";
        return ESP_ERR_NO_MEM;
    }
    const size_t sig_off = total >= M2S_SBV2_SECTOR ? total - M2S_SBV2_SECTOR : 0;
    capture(sig, sig_off, M2S_SBV2_CHECK_LEN, 0, buf, got);

    esp_ota_handle_t h;
    esp_err_t e = esp_ota_begin(part, OTA_WITH_SEQUENTIAL_WRITES, &h);
    if (e != ESP_OK) {
        free(buf);
        free(sig);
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
        capture(sig, sig_off, M2S_SBV2_CHECK_LEN, written, buf, (size_t)r);
        e = esp_ota_write(h, buf, (size_t)r);
        written += (size_t)r;
    }
    free(buf);
    bool image_signed = m2s_fw_has_sbv2_sector(total, sig, M2S_SBV2_CHECK_LEN);
    free(sig);
    if (e != ESP_OK) {
        esp_ota_abort(h);
        if (!*err) {
            *err = "write_failed";
        }
        return e;
    }
    if (image_signed != RUNNING_SIGNED) {
        esp_ota_abort(h);
        ESP_LOGE(TAG, "obraz %s, a działający firmware %s - odrzucony", image_signed ? "podpisany" : "bez podpisu",
                 RUNNING_SIGNED ? "podpisany" : "bez podpisu");
        *err = "signature_mode_mismatch";
        return ESP_ERR_INVALID_ARG;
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

bool ota_unconfirmed(void)
{
    esp_ota_img_states_t st;
    return esp_ota_get_state_partition(esp_ota_get_running_partition(), &st) == ESP_OK &&
           (st == ESP_OTA_IMG_NEW || st == ESP_OTA_IMG_PENDING_VERIFY);
}

void ota_check_pending(bool local_ok)
{
    static bool done;
    if (done) {
        return;
    }
    esp_ota_img_states_t st;
    const esp_partition_t *running = esp_ota_get_running_partition();
    if (esp_ota_get_state_partition(running, &st) != ESP_OK || st != ESP_OTA_IMG_PENDING_VERIFY) {
        raise_min_security_version();  // obraz potwierdzony wcześniej albo wgrany przez USB
        done = true;
        return;
    }
    const m2s_ota_inputs_t in = {
        .now_ms = box_now_ms(),
        .local_ok = local_ok,
        .wifi_configured = wifi_has_credentials(),
        .wifi_up_since_ms = wifi_up_since_ms(),
        .owner_request_seen = auth_owner_seen(),
    };
    switch (m2s_ota_decide(&in, (int64_t)CONFIG_M2S_OTA_MIN_UPTIME_S * 1000, (int64_t)CONFIG_M2S_OTA_SOAK_S * 1000,
                           (int64_t)CONFIG_M2S_OTA_VERIFY_MIN * 60 * 1000)) {
    case M2S_OTA_CONFIRM:
        esp_ota_mark_app_valid_cancel_rollback();
        raise_min_security_version();
        ESP_LOGW(TAG, "nowy firmware potwierdzony (%s)",
                 !in.wifi_configured ? "Wi-Fi nieustawione, próba bez sieci"
                 : in.owner_request_seen ? "Wi-Fi i zapytanie właściciela" : "nieprzerwane Wi-Fi przez czas próby");
        done = true;
        break;
    case M2S_OTA_ROLLBACK:
        ESP_LOGE(TAG, "nowy firmware nie spełnił warunków w %d min - powrót do poprzedniego",
                 CONFIG_M2S_OTA_VERIFY_MIN);
        esp_ota_mark_app_invalid_rollback_and_reboot();
        // Tu tylko wtedy, gdy nie ma poprawnej poprzedniej wersji - zostajemy przy obecnej.
        ESP_LOGE(TAG, "brak poprzedniej wersji do powrotu - obecny firmware zostaje");
        esp_ota_mark_app_valid_cancel_rollback();
        done = true;
        break;
    case M2S_OTA_WAIT:
    default:
        break;
    }
}
