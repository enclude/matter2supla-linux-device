// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Wspólne deklaracje modułów firmware pudełka radiowego.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_netif.h"
#include "esp_wifi_types.h"
#include "m2s_claim.h"

#define M2S_API_VERSION 1
#define M2S_KIND "thread-br"
#define M2S_FW_NAME "Matter2Supla Thread BR"

// ---- tożsamość i ustawienia (box.c) ----
typedef struct {
    char id[13];           // 12 cyfr szesnastkowych bazowego adresu MAC
    char hostname[24];     // m2s-radio-xxxxxx (ostatnie 3 bajty MAC)
    char instance[40];     // nazwa instancji mDNS
    const char *chip;      // np. "esp32c6"
    const char *chip_family; // np. "ESP32-C6" (jak w manifeście ESP Web Tools)
    const char *version;   // wersja firmware (git describe)
} box_info_t;

extern box_info_t g_box;

void box_info_init(void);
int64_t box_now_ms(void);

esp_err_t box_cfg_get_wifi(char *ssid, size_t ssid_cap, char *pass, size_t pass_cap);
esp_err_t box_cfg_set_wifi(const char *ssid, const char *pass);
esp_err_t box_cfg_clear_wifi(void);
esp_err_t box_cfg_get_token_hash(uint8_t hash[M2S_HASH_LEN]);
esp_err_t box_cfg_set_token_hash(const uint8_t hash[M2S_HASH_LEN]);
esp_err_t box_cfg_clear_token(void);

// ---- przejęcie i autoryzacja (auth.c) ----
void auth_init(void);
/** Wydaje token (64 znaki hex + zero) w oknie przejęcia. */
m2s_claim_result_t auth_claim(char token_hex[65]);
/** Sprawdza nagłówek Authorization (może być NULL); przy pierwszym użyciu zapisuje przejęcie. */
m2s_auth_result_t auth_check_header(const char *authorization);
void auth_reset(void);
void auth_open_window(void);
bool auth_is_claimed(void);
bool auth_is_pending(void);
bool auth_window_open(void);
int64_t auth_window_left_s(void);

// ---- Wi-Fi (wifi.c) ----
typedef void (*wifi_got_ip_cb_t)(void);
void wifi_init(wifi_got_ip_cb_t on_got_ip);
bool wifi_has_credentials(void);
bool wifi_is_connected(void);
esp_netif_t *wifi_netif(void);
int wifi_rssi(void);                       // 0, gdy brak połączenia
void wifi_ip4_str(char *out, size_t cap);  // pusty tekst, gdy brak adresu
/** Próba połączenia z nowymi danymi; zapis do NVS tylko po sukcesie. */
esp_err_t wifi_provision(const char *ssid, const char *pass, int timeout_ms);
void wifi_forget(void);
/** Skanowanie (blokuje kilka sekund). `count` na wejściu = pojemność. */
esp_err_t wifi_scan(wifi_ap_record_t *records, uint16_t *count);

// ---- Thread (thread.c) ----
typedef struct {
    bool has_dataset;
    bool br_started;
    const char *role;          // disabled / detached / child / router / leader
    uint8_t channel;
    uint16_t panid;
    char ext_panid[17];
    char network_name[17];
    uint16_t rloc16;
    uint32_t partition_id;
    uint8_t leader_router_id;
    int neighbors;
    int children;
    int routers;
    char omr_prefix[48];
} thread_status_t;

void thread_init(void);
void thread_backbone_up(void);
/** false = stos nie oddał blokady w 3 s; pola są wtedy niewiarygodne (rola unknown). */
bool thread_get_status(thread_status_t *s);
/** Aktywny dataset jako hex; ESP_ERR_NOT_FOUND, gdy brak. */
esp_err_t thread_get_dataset_hex(char *out, size_t cap);
/** Podmienia aktywny dataset i restartuje Thread. `role` = rola zaraz po zmianie, `err` = kod błędu dla API. */
esp_err_t thread_set_dataset(const uint8_t *tlvs, size_t len, bool *changed, const char **role, const char **err);
/**
 * Tworzy nową sieć (kanał 0 = wybór automatyczny, name NULL = domyślna) i zwraca jej dataset hex.
 * Bez `replace` odmawia (err dataset_exists), jeśli pudełko ma już sieć - sprawdzane pod blokadą.
 */
esp_err_t thread_form(int channel, const char *name, bool replace, char *hex_out, size_t cap, const char **role,
                      const char **err);
/** Diagnostyka jako tekst JSON (malloc - zwolnić free()). */
char *thread_diagnostics_json(void);
bool thread_lock_probe(int timeout_ms);

// ---- mDNS (mdns_svc.c) ----
void mdns_svc_init(void);
/** Odświeża TXT, jeśli coś się zmieniło (wywoływać okresowo). */
void mdns_svc_update(const thread_status_t *ts);

// ---- HTTP API (http_api.c, ota.c) ----
esp_err_t http_api_start(void);
bool http_api_running(void);
struct httpd_req;
/** Odbiera obraz aplikacji z treści zapytania i ustawia go do startu; wersja nowego obrazu w `version`. */
esp_err_t ota_handle_upload(struct httpd_req *req, char *version, size_t version_cap, const char **err);
/** Potwierdza nowy firmware po OTA albo wycofuje go po czasie (wywoływać okresowo). */
void ota_check_pending(bool healthy);
void ota_schedule_reboot(int delay_ms);

// ---- port szeregowy: Improv + konsola (serial.c) ----
void serial_start(void);

// ---- dioda i nadzór (status_led.c, health.c) ----
typedef enum {
    LED_NO_WIFI_CONFIG,
    LED_WIFI_CONNECTING,
    LED_NO_THREAD,
    LED_OK,
} led_state_t;
void status_led_init(void);
void status_led_set(led_state_t state);
void health_start(void);
