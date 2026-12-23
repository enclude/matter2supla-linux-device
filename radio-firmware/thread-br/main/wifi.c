// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Wi-Fi w trybie stacji: dane z NVS (box.c), ponawianie połączenia z rosnącym odstępem
// (1 s ... 60 s), ustawienie nowej sieci z próbą połączenia i zapisem dopiero po sukcesie.
// Thread działa niezależnie od stanu Wi-Fi. Hasło nigdy nie trafia do dziennika.

#include <string.h>

#include "box.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/semphr.h"
#include "m2s_util.h"
#include "soc/soc_caps.h"

#define TAG "m2s_wifi"
#define BIT_GOT_IP BIT0
#define BIT_FAIL BIT1
#define PROVISION_MAX_FAILS 3
#define BACKOFF_MAX_S 60

static esp_netif_t *s_netif;
static EventGroupHandle_t s_events;
static SemaphoreHandle_t s_op_lock;
static esp_timer_handle_t s_retry_timer;
static wifi_got_ip_cb_t s_on_got_ip;
static volatile bool s_has_creds;
static volatile bool s_connected;
static volatile int64_t s_up_since_ms = -1;
static volatile bool s_provisioning;
static volatile bool s_scanning;
static volatile int s_prov_fails;
static int s_backoff_s = 1;

static void retry_cb(void *arg)
{
    if (s_has_creds && !s_connected && !s_provisioning && !s_scanning) {
        esp_wifi_connect();
    }
}

static void schedule_retry(void)
{
    esp_timer_stop(s_retry_timer);
    esp_timer_start_once(s_retry_timer, (uint64_t)s_backoff_s * 1000000ULL);
    ESP_LOGI(TAG, "ponowna próba połączenia za %d s", s_backoff_s);
    s_backoff_s = s_backoff_s * 2 > BACKOFF_MAX_S ? BACKOFF_MAX_S : s_backoff_s * 2;
}

static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
#if CONFIG_M2S_C5_5G_ONLY
        esp_err_t band_err = esp_wifi_set_band_mode(WIFI_BAND_MODE_5G_ONLY);
        if (band_err != ESP_OK) {
            ESP_LOGW(TAG, "Wi-Fi 5 GHz: %s", esp_err_to_name(band_err));
        }
#endif
        if (s_has_creds) {
            esp_wifi_connect();
        }
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_CONNECTED) {
        // Adres link-local jest potrzebny routerowi granicznemu (RA, ND na łączu Wi-Fi).
        esp_netif_create_ip6_linklocal(s_netif);
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        wifi_event_sta_disconnected_t *ev = data;
        s_connected = false;
        s_up_since_ms = -1;
        xEventGroupClearBits(s_events, BIT_GOT_IP);
        if (s_provisioning) {
#if CONFIG_M2S_BOX_ZIGBEE_NCP
            zncp_wifi_down(); // nie utrzymuj podniesionego priorytetu w czasie zmiany Wi-Fi
#endif
            if (ev->reason == WIFI_REASON_ASSOC_LEAVE) {
                return;  // nasze własne rozłączenie przed zmianą sieci
            }
            s_prov_fails++;
            ESP_LOGW(TAG, "próba połączenia z nową siecią nieudana (powód %d)", ev->reason);
            if (s_prov_fails >= PROVISION_MAX_FAILS) {
                xEventGroupSetBits(s_events, BIT_FAIL);
            } else {
                esp_wifi_connect();
            }
            return;
        }
#if CONFIG_M2S_BOX_ZIGBEE_RCP
        ESP_LOGW(TAG, "brak połączenia z Wi-Fi (powód %d) - radio Zigbee czeka na serwer", ev->reason);
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
        ESP_LOGW(TAG, "brak połączenia z Wi-Fi (powód %d) - sieć Zigbee działa dalej", ev->reason);
        zncp_wifi_down();
#else
        ESP_LOGW(TAG, "brak połączenia z Wi-Fi (powód %d) - Thread działa dalej", ev->reason);
#endif
        if (s_has_creds && !s_scanning) {
            schedule_retry();
        }
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *ev = data;
        s_connected = true;
        s_up_since_ms = box_now_ms();
        s_backoff_s = 1;
        ESP_LOGI(TAG, "Wi-Fi połączone, adres " IPSTR, IP2STR(&ev->ip_info.ip));
        xEventGroupSetBits(s_events, BIT_GOT_IP);
#if CONFIG_M2S_BOX_ZIGBEE_NCP
        zncp_wifi_up();
#endif
        if (s_on_got_ip) {
            s_on_got_ip();
        }
    } else if (base == IP_EVENT && id == IP_EVENT_GOT_IP6) {
        ip_event_got_ip6_t *ev = data;
        if (ev->esp_netif == s_netif) {
            ESP_LOGI(TAG, "adres IPv6 Wi-Fi: " IPV6STR, IPV62STR(ev->ip6_info.ip));
        }
    }
}

static void apply_config(const char *ssid, const char *pass)
{
    wifi_config_t cfg = {0};
    // Pełne 32 bajty nazwy i 64 znaki klucza PSK - pola bez wymogu zera na końcu (strlcpy obcinał ostatni znak).
    if (!m2s_copy_field(cfg.sta.ssid, sizeof(cfg.sta.ssid), ssid) ||
        !m2s_copy_field(cfg.sta.password, sizeof(cfg.sta.password), pass)) {
        ESP_LOGE(TAG, "za długa nazwa sieci albo hasło Wi-Fi");
        return;
    }
    // Z hasłem nie łączymy się z sieciami słabszymi niż WPA2 (ochrona przed podstawionym AP).
    cfg.sta.threshold.authmode = pass[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    cfg.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    cfg.sta.pmf_cfg.capable = true;
    cfg.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    cfg.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
    esp_err_t err = esp_wifi_set_config(WIFI_IF_STA, &cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "esp_wifi_set_config: %s", esp_err_to_name(err));
    }
    memset(&cfg, 0, sizeof(cfg));
}

void wifi_init(wifi_got_ip_cb_t on_got_ip)
{
    s_on_got_ip = on_got_ip;
    s_events = xEventGroupCreate();
    s_op_lock = xSemaphoreCreateMutex();
    const esp_timer_create_args_t targs = {.callback = retry_cb, .name = "wifi_retry"};
    ESP_ERROR_CHECK(esp_timer_create(&targs, &s_retry_timer));

    s_netif = esp_netif_create_default_wifi_sta();
    esp_netif_set_hostname(s_netif, g_box.hostname);
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_GOT_IP6, on_event, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    // Biblioteka Wi-Fi na poziomie INFO wypisuje nazwę sieci - zostawiamy tylko ostrzeżenia.
    esp_log_level_set("wifi", ESP_LOG_WARN);

    char ssid[33] = {0};
    char pass[65] = {0};
    if (box_cfg_get_wifi(ssid, sizeof(ssid), pass, sizeof(pass)) == ESP_OK && ssid[0]) {
        apply_config(ssid, pass);
        s_has_creds = true;
        ESP_LOGI(TAG, "dane Wi-Fi zapisane - łączenie");
    } else {
        ESP_LOGW(TAG, "brak danych Wi-Fi - ustaw je przez Improv (strona wgrywania) albo poleceniem `wifi`");
    }
    memset(pass, 0, sizeof(pass));
    ESP_ERROR_CHECK(esp_wifi_start());
#if CONFIG_M2S_WIFI_PS_NONE
    wifi_set_ps_none(true);
#endif
}

static bool s_ps_none;

esp_err_t wifi_set_ps_none(bool none)
{
    // Domyślnie (jak w przykładach ESP-IDF z koegzystencją) WIFI_PS_MIN_MODEM: radio częściej wolne dla
    // 802.15.4, ale ruch do pudełka czeka na najbliższy DTIM punktu dostępowego (dziesiątki-setki ms).
    esp_err_t err = esp_wifi_set_ps(none ? WIFI_PS_NONE : WIFI_PS_MIN_MODEM);
    if (err == ESP_OK) {
        s_ps_none = none;
        ESP_LOGI(TAG, "oszczędzanie energii Wi-Fi: %s", none ? "wyłączone" : "WIFI_PS_MIN_MODEM");
    } else {
        ESP_LOGW(TAG, "nie udało się zmienić oszczędzania energii Wi-Fi: %s", esp_err_to_name(err));
    }
    return err;
}

bool wifi_ps_none(void)
{
    return s_ps_none;
}

esp_err_t wifi_set_band(const char *band)
{
#if SOC_WIFI_SUPPORT_5G
    // ESP32-C5: pasmo Wi-Fi (do restartu). 5 GHz zostawia pasmo 2,4 GHz radiu 802.15.4.
    wifi_band_mode_t mode = !strcmp(band, "2g") ? WIFI_BAND_MODE_2G_ONLY
                            : !strcmp(band, "5g") ? WIFI_BAND_MODE_5G_ONLY : WIFI_BAND_MODE_AUTO;
    esp_err_t err = esp_wifi_set_band_mode(mode);
    if (err == ESP_OK) {
        ESP_LOGI(TAG, "pasmo Wi-Fi: %s - ponowne łączenie", band);
        esp_wifi_disconnect();  // obsługa rozłączenia łączy ponownie
    } else {
        ESP_LOGW(TAG, "nie udało się zmienić pasma Wi-Fi: %s", esp_err_to_name(err));
    }
    return err;
#else
    (void)band;
    return ESP_ERR_NOT_SUPPORTED;
#endif
}

bool wifi_has_credentials(void)
{
    return s_has_creds;
}

bool wifi_is_connected(void)
{
    return s_connected;
}

esp_netif_t *wifi_netif(void)
{
    return s_netif;
}

int wifi_rssi(void)
{
    wifi_ap_record_t ap;
    if (!s_connected || esp_wifi_sta_get_ap_info(&ap) != ESP_OK) {
        return 0;
    }
    return ap.rssi;
}

int wifi_channel(void)
{
    wifi_ap_record_t ap;
    if (!s_connected || esp_wifi_sta_get_ap_info(&ap) != ESP_OK) {
        return 0;
    }
    return ap.primary;
}

void wifi_ip4_str(char *out, size_t cap)
{
    esp_netif_ip_info_t ip;
    out[0] = '\0';
    if (s_connected && esp_netif_get_ip_info(s_netif, &ip) == ESP_OK && ip.ip.addr != 0) {
        snprintf(out, cap, IPSTR, IP2STR(&ip.ip));
    }
}

esp_err_t wifi_provision(const char *ssid, const char *pass, int timeout_ms)
{
    xSemaphoreTake(s_op_lock, portMAX_DELAY);
    esp_timer_stop(s_retry_timer);
    s_prov_fails = 0;
    s_provisioning = true;
    xEventGroupClearBits(s_events, BIT_GOT_IP | BIT_FAIL);
    esp_wifi_disconnect();
    vTaskDelay(pdMS_TO_TICKS(200));

    // Poprzednie dane - do przywrócenia, jeśli nowa sieć nie zadziała.
    wifi_config_t old = {0};
    bool had_old = s_has_creds && esp_wifi_get_config(WIFI_IF_STA, &old) == ESP_OK;

    ESP_LOGI(TAG, "próba połączenia z nową siecią Wi-Fi");
    apply_config(ssid, pass);
    esp_wifi_connect();
    EventBits_t bits = xEventGroupWaitBits(s_events, BIT_GOT_IP | BIT_FAIL, pdFALSE, pdFALSE,
                                           pdMS_TO_TICKS(timeout_ms));
    s_provisioning = false;
    esp_err_t result;
    if (bits & BIT_GOT_IP) {
        result = box_cfg_set_wifi(ssid, pass);
        if (result == ESP_OK) {
            s_has_creds = true;
            ESP_LOGI(TAG, "nowa sieć Wi-Fi działa i została zapisana");
        } else {
            ESP_LOGE(TAG, "połączono, ale zapis do NVS się nie udał: %s", esp_err_to_name(result));
        }
    } else {
        result = ESP_FAIL;
        ESP_LOGW(TAG, "nowa sieć Wi-Fi nie działa - zostają poprzednie ustawienia");
        esp_wifi_disconnect();
        vTaskDelay(pdMS_TO_TICKS(200));
        if (had_old) {
            esp_wifi_set_config(WIFI_IF_STA, &old);
            s_backoff_s = 1;
            esp_wifi_connect();
        } else {
            wifi_config_t empty = {0};
            esp_wifi_set_config(WIFI_IF_STA, &empty);
        }
    }
    memset(&old, 0, sizeof(old));
    xSemaphoreGive(s_op_lock);
    return result;
}

void wifi_forget(void)
{
    xSemaphoreTake(s_op_lock, portMAX_DELAY);
    esp_timer_stop(s_retry_timer);
    s_has_creds = false;
    box_cfg_clear_wifi();
    esp_wifi_disconnect();
    wifi_config_t empty = {0};
    esp_wifi_set_config(WIFI_IF_STA, &empty);
    xSemaphoreGive(s_op_lock);
    ESP_LOGW(TAG, "dane Wi-Fi usunięte");
}

esp_err_t wifi_scan(wifi_ap_record_t *records, uint16_t *count)
{
    xSemaphoreTake(s_op_lock, portMAX_DELAY);
    s_scanning = true;
    esp_timer_stop(s_retry_timer);
    wifi_scan_config_t sc = {.show_hidden = false};
    esp_err_t err = esp_wifi_scan_start(&sc, true);
    if (err == ESP_ERR_WIFI_STATE) {
        // Trwa łączenie - przerywamy je na czas skanowania.
        esp_wifi_disconnect();
        vTaskDelay(pdMS_TO_TICKS(300));
        err = esp_wifi_scan_start(&sc, true);
    }
    if (err == ESP_OK) {
        err = esp_wifi_scan_get_ap_records(count, records);
    } else {
        *count = 0;
    }
    s_scanning = false;
    if (s_has_creds && !s_connected) {
        s_backoff_s = 1;
        esp_wifi_connect();
    }
    xSemaphoreGive(s_op_lock);
    return err;
}

int64_t wifi_up_since_ms(void)
{
    return s_up_since_ms;
}
