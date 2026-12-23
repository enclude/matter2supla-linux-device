// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Port szeregowy konsoli: rozróżnia ramki Improv (zaczynają się od "IMPROV") od zwykłych
// linii poleceń. Improv pozwala stronie wgrywania (ESP Web Tools) ustawić Wi-Fi zaraz po
// wgraniu firmware; konsola jest drogą zapasową (np. `wifi "nazwa" "hasło"`).
// Hasło nie jest wypisywane ani w echu polecenia, ani w dzienniku.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "box.h"
#include "esp_log.h"
#if CONFIG_OPENTHREAD_ENABLED
#include "esp_openthread.h"
#if CONFIG_OPENTHREAD_CLI
#include "esp_openthread_cli.h"
#endif
#include "esp_openthread_lock.h"
#endif
#include "esp_partition.h"
#include "esp_system.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "m2s_improv.h"
#include "m2s_util.h"
#include "sdkconfig.h"

#if CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#else
#include "driver/uart.h"
#include "driver/uart_vfs.h"
#define CONSOLE_UART CONFIG_ESP_CONSOLE_UART_NUM
#endif

#define TAG "m2s_serial"
#if CONFIG_M2S_BOX_ZIGBEE_NCP
#define BOX_SET_COEX zncp_set_coex
#else
#define BOX_SET_COEX rcp_set_coex
#endif
#define CONSOLE_LINE_MAX 256
#define IMPROV_PROVISION_TIMEOUT_MS 25000
#define SCAN_MAX 20

static uint8_t s_buf[IMPROV_MAX_FRAME + 1];
static size_t s_len;
static enum { MODE_DETECT, MODE_LINE } s_mode;
static TickType_t s_last_byte;

static void serial_write(const void *data, size_t len)
{
#if CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG
    usb_serial_jtag_write_bytes(data, len, pdMS_TO_TICKS(100));
#else
    // uart_write_bytes trzyma blokadę nadajnika przez całe wywołanie - dziennik innych
    // zadań nie wejdzie w środek ramki Improv.
    uart_write_bytes(CONSOLE_UART, data, len);
#endif
}

void serial_write_raw(const void *data, size_t len)
{
    serial_write(data, len);
}

static int serial_read(uint8_t *buf, size_t cap, int timeout_ms)
{
#if CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG
    return usb_serial_jtag_read_bytes(buf, cap, pdMS_TO_TICKS(timeout_ms));
#else
    return uart_read_bytes(CONSOLE_UART, buf, cap, pdMS_TO_TICKS(timeout_ms));
#endif
}

// ---------------- Improv ----------------

static void improv_send(uint8_t type, const uint8_t *data, size_t len)
{
    uint8_t frame[IMPROV_MAX_FRAME + 2];
    frame[0] = '\n';  // klient zaczyna wykrywanie ramki od początku linii
    size_t n = improv_build_frame(frame + 1, sizeof(frame) - 2, type, data, len);
    if (!n) {
        return;
    }
    frame[1 + n] = '\n';
    serial_write(frame, n + 2);
}

static void improv_state(uint8_t state)
{
    improv_send(IMPROV_TYPE_CURRENT_STATE, &state, 1);
}

static void improv_error(uint8_t err)
{
    improv_send(IMPROV_TYPE_ERROR_STATE, &err, 1);
}

static void improv_result(uint8_t cmd, const char *const *strs, size_t count)
{
    uint8_t data[256];
    size_t n = improv_build_rpc_result(data, sizeof(data), cmd, strs, count);
    if (n) {
        improv_send(IMPROV_TYPE_RPC_RESULT, data, n);
    }
}

static void device_url(char *out, size_t cap)
{
    char ip[16];
    wifi_ip4_str(ip, sizeof(ip));
    if (ip[0]) {
        snprintf(out, cap, "https://%s/", ip);
    } else {
        out[0] = '\0';
    }
}

static void improv_scan(void)
{
    wifi_ap_record_t *recs = calloc(SCAN_MAX, sizeof(wifi_ap_record_t));
    uint16_t count = SCAN_MAX;
    if (recs && wifi_scan(recs, &count) == ESP_OK) {
        for (uint16_t i = 0; i < count; i++) {
            const char *ssid = (const char *)recs[i].ssid;
            if (!ssid[0]) {
                continue;
            }
            bool dup = false;
            for (uint16_t k = 0; k < i; k++) {
                if (!strcmp(ssid, (const char *)recs[k].ssid)) {
                    dup = true;
                    break;
                }
            }
            if (dup) {
                continue;
            }
            char rssi[8];
            snprintf(rssi, sizeof(rssi), "%d", recs[i].rssi);
            const char *strs[] = {ssid, rssi, recs[i].authmode == WIFI_AUTH_OPEN ? "NO" : "YES"};
            improv_result(IMPROV_CMD_GET_WIFI_NETWORKS, strs, 3);
        }
    }
    free(recs);
    improv_result(IMPROV_CMD_GET_WIFI_NETWORKS, NULL, 0);
}

static void handle_improv(const uint8_t *frame, size_t len)
{
    improv_frame_t fr;
    if (improv_parse_frame(frame, len, &fr) != IMPROV_ERR_NONE) {
        improv_error(IMPROV_ERR_INVALID_RPC);
        return;
    }
    if (fr.type != IMPROV_TYPE_RPC) {
        return;
    }
    improv_rpc_t rpc;
    if (improv_parse_rpc(fr.data, fr.data_len, &rpc) != IMPROV_ERR_NONE) {
        improv_error(IMPROV_ERR_INVALID_RPC);
        return;
    }
    improv_error(IMPROV_ERR_NONE);
    char url[32];
    switch (rpc.command) {
    case IMPROV_CMD_GET_CURRENT_STATE:
        if (wifi_has_credentials() && wifi_is_connected()) {
            improv_state(IMPROV_STATE_PROVISIONED);
            device_url(url, sizeof(url));
            const char *strs[] = {url};
            improv_result(IMPROV_CMD_GET_CURRENT_STATE, strs, 1);
        } else {
            improv_state(IMPROV_STATE_READY);
        }
        break;
    case IMPROV_CMD_WIFI_SETTINGS: {
        improv_state(IMPROV_STATE_PROVISIONING);
        esp_err_t e = wifi_provision(rpc.ssid, rpc.password, IMPROV_PROVISION_TIMEOUT_MS);
        improv_rpc_wipe(&rpc);
        if (e == ESP_OK) {
            improv_state(IMPROV_STATE_PROVISIONED);
            device_url(url, sizeof(url));
            const char *strs[] = {url};
            improv_result(IMPROV_CMD_WIFI_SETTINGS, strs, 1);
        } else {
            improv_error(IMPROV_ERR_UNABLE_TO_CONNECT);
            improv_state(IMPROV_STATE_READY);
        }
        break;
    }
    case IMPROV_CMD_GET_DEVICE_INFO: {
        const char *strs[] = {M2S_FW_NAME, g_box.version, g_box.chip_family, g_box.hostname};
        improv_result(IMPROV_CMD_GET_DEVICE_INFO, strs, 4);
        break;
    }
    case IMPROV_CMD_GET_WIFI_NETWORKS:
        improv_scan();
        break;
    case IMPROV_CMD_GET_NETWORK_STATE: {
        bool online = wifi_is_connected();
        char flags[8];
        snprintf(flags, sizeof(flags), "%d",
#if CONFIG_M2S_BOX_ZIGBEE_RCP || CONFIG_M2S_BOX_ZIGBEE_NCP
                 IMPROV_NET_WIFI | (online ? IMPROV_NET_ONLINE : 0));
#else
                 IMPROV_NET_WIFI | IMPROV_NET_THREAD | (online ? IMPROV_NET_ONLINE : 0));
#endif
        device_url(url, sizeof(url));
        const char *strs[] = {flags, url};
        improv_result(IMPROV_CMD_GET_NETWORK_STATE, strs, online && url[0] ? 2 : 1);
        break;
    }
    default:
        improv_error(IMPROV_ERR_UNKNOWN_RPC);
        break;
    }
    improv_rpc_wipe(&rpc);
}

// ---------------- konsola ----------------

#if CONFIG_M2S_BOX_ZIGBEE_NCP
static void cmd_help(void)
{
    printf("Polecenia:\n"
           "  status                       stan pudełka i sieci Zigbee\n"
           "  wifi \"nazwa\" [\"hasło\"]       ustawia Wi-Fi (zapis po udanym połączeniu)\n"
           "  wifi-forget                  usuwa dane Wi-Fi\n"
           "  wifi-ps none|min             oszczędzanie energii Wi-Fi (do restartu)\n"
           "  wifi-band 2g|5g|auto         pasmo Wi-Fi na ESP32-C5 (do restartu)\n"
           "  coex IDLE TXRX TXRX_AT       priorytety koegzystencji 802.15.4, 1-4 (wraca po 120 s / utracie Wi-Fi)\n"
           "  join-boost SEK [TXRX]        priorytet 802.15.4 przy otwartej sieci i SEK po dołączeniu (domyślnie 20 2, 0 wył.)\n"
           "  radio-stat [clear]           statystyka 802.15.4 (w tym przerwania przez Wi-Fi)\n"
           "  radio-rec                    ostatnie ramki i przerwania 802.15.4\n"
           "  aps-log SEK                  każda ramka APS w dzienniku przez SEK s (najwyżej 1800, 0 wył.)\n"
           "  unclaim yes                  zwalnia pudełko: kasuje sieć Zigbee i token, restart z oknem przejęcia\n"
           "  claim-window                 otwiera okno przejęcia (pudełko bez właściciela i bez sieci)\n"
           "  reboot                       restart\n"
           "  factory-reset yes            kasuje Wi-Fi, token, sieć Zigbee i certyfikat TLS, restart\n");
}

static void cmd_status(void)
{
    zncp_status_t zs;
    zncp_get_status(&zs);
    zncp_network_t zn;
    bool zn_ok = zncp_get_network(&zn);
    char ip[16];
    wifi_ip4_str(ip, sizeof(ip));
    printf("%s %s (%s), id %s, %s.local\n", M2S_FW_NAME, g_box.version, g_box.chip_family, g_box.id, g_box.hostname);
    const char *ws = !wifi_has_credentials() ? "nieustawione" : wifi_is_connected() ? "połączone" : "brak połączenia";
    printf("Wi-Fi: %s %s, RSSI %d, kanał %d, oszczędzanie energii %s\n", ws, ip, wifi_rssi(), wifi_channel(),
           wifi_ps_none() ? "wyłączone" : "włączone");
    if (zs.paused[0]) {
        printf("Zigbee: stos wstrzymany (%s) - szczegóły w dzienniku\n", zs.paused);
    } else if (!zn_ok) {
        printf("Zigbee: stos nie odpowiedział w 2 s (zajęty) - spróbuj ponownie\n");
    } else if (zn.state == 2) {
        printf("Zigbee: sieć działa, kanał %u, PAN 0x%04x, ext PAN %s, sąsiedzi %d, dzieci %d, otwarta %u s\n",
               zn.channel, zn.pan_id, zn.ext_pan, zn.neighbors, zn.children, zs.permit_left);
    } else {
        printf("Zigbee: %s\n", zn.state == 1 ? "tworzenie sieci" : "brak sieci (utworzy ją łącznik)");
    }
    printf("Łącznik (TLS, port %d): %s%s, łącze %s, sesje %u, odrzucone %u; zdarzenia %u, utracone %u, "
           "APS odebrane %u, wysłane %u, nieudane %u\n",
           CONFIG_M2S_ZNCP_PORT, !zs.listening ? "nie działa" : zs.connected ? "połączony z " : "czeka na serwer",
           zs.connected ? zs.peer : "", zs.link[0] ? zs.link : "-", (unsigned)zs.sessions, (unsigned)zs.rejected,
           (unsigned)zs.events, (unsigned)zs.events_lost, (unsigned)zs.aps_rx, (unsigned)zs.aps_tx,
           (unsigned)zs.send_failed);
    printf("Właściciel: %s, okno przejęcia: %lld s\n", auth_is_claimed() ? "tak" : "brak",
           (long long)auth_window_left_s());
#elif CONFIG_M2S_BOX_ZIGBEE_RCP
static void cmd_help(void)
{
    printf("Polecenia:\n"
           "  status                       stan pudełka\n"
           "  wifi \"nazwa\" [\"hasło\"]       ustawia Wi-Fi (zapis po udanym połączeniu)\n"
           "  wifi-forget                  usuwa dane Wi-Fi\n"
           "  wifi-ps none|min             oszczędzanie energii Wi-Fi (do restartu)\n"
           "  wifi-band 2g|5g|auto         pasmo Wi-Fi na ESP32-C5 (do restartu)\n"
           "  coex IDLE TXRX TXRX_AT       priorytety koegzystencji 802.15.4, 1-4 (do restartu)\n"
           "  unclaim yes                  zwalnia pudełko: kasuje token, restart z oknem przejęcia\n"
           "  claim-window                 otwiera okno przejęcia (pudełko bez właściciela)\n"
           "  reboot                       restart\n"
           "  factory-reset yes            kasuje Wi-Fi, token i certyfikat TLS, restart\n");
}

static void cmd_status(void)
{
    rcp_status_t rs;
    rcp_get_status(&rs);
    char ip[16];
    wifi_ip4_str(ip, sizeof(ip));
    printf("%s %s (%s), id %s, %s.local\n", M2S_FW_NAME, g_box.version, g_box.chip_family, g_box.id, g_box.hostname);
    const char *ws = !wifi_has_credentials() ? "nieustawione" : wifi_is_connected() ? "połączone" : "brak połączenia";
    printf("Wi-Fi: %s %s, RSSI %d, kanał %d, oszczędzanie energii %s\n", ws, ip, wifi_rssi(), wifi_channel(),
           wifi_ps_none() ? "wyłączone" : "włączone");
    printf("Strumień Spinel (TLS, port %d): %s%s%s, sesje %u, odrzucone %u, przepełnienia %u, resety radia %u\n",
           CONFIG_M2S_SPINEL_PORT, !rs.listening ? "nie działa" : rs.connected ? "połączony z " : "czeka na serwer",
           rs.connected ? rs.peer : "", "", (unsigned)rs.sessions, (unsigned)rs.rejected, (unsigned)rs.overflows,
           (unsigned)rs.resets);
    printf("Bajty: do radia %llu, z radia %llu, z radia bez klienta %llu; ostatnie rozłączenie: %s\n",
           (unsigned long long)rs.rx_bytes, (unsigned long long)rs.tx_bytes, (unsigned long long)rs.tx_dropped,
           rs.last_end && rs.last_end[0] ? rs.last_end : "-");
    printf("Właściciel: %s, okno przejęcia: %lld s\n", auth_is_claimed() ? "tak" : "brak",
           (long long)auth_window_left_s());
#else
static void cmd_help(void)
{
    printf("Polecenia:\n"
           "  status                       stan pudełka\n"
           "  wifi \"nazwa\" [\"hasło\"]       ustawia Wi-Fi (zapis po udanym połączeniu)\n"
           "  wifi-forget                  usuwa dane Wi-Fi\n"
           "  unclaim yes                  zwalnia pudełko: kasuje sieć Thread i token, restart z oknem przejęcia\n"
           "  claim-window                 otwiera okno przejęcia (pudełko bez właściciela i bez sieci)\n"
           "  reboot                       restart\n"
           "  factory-reset yes            kasuje Wi-Fi, token, sieć Thread i certyfikat TLS, restart\n"
           "  ot <polecenie>               polecenie OpenThread CLI (np. ot state)\n");
}

static void cmd_status(void)
{
    thread_status_t ts;
    bool ts_ok = thread_get_status(&ts);
    char ip[16];
    wifi_ip4_str(ip, sizeof(ip));
    printf("%s %s (%s), id %s, %s.local\n", M2S_FW_NAME, g_box.version, g_box.chip_family, g_box.id, g_box.hostname);
    const char *ws = !wifi_has_credentials() ? "nieustawione" : wifi_is_connected() ? "połączone" : "brak połączenia";
    printf("Wi-Fi: %s %s, RSSI %d\n", ws, ip, wifi_rssi());
    if (!ts_ok) {
        printf("Thread: stos nie odpowiedział w 3 s (zajęty) - spróbuj ponownie\n");
    } else {
        printf("Thread: rola %s, sieć %s, kanał %u, ext PAN %s, router graniczny %s\n", ts.role,
               ts.has_dataset ? ts.network_name : "(brak)", ts.channel, ts.ext_panid, ts.br_started ? "działa" : "nie");
        printf("Sąsiedzi %d, dzieci %d, routery %d, OMR %s\n", ts.neighbors, ts.children, ts.routers,
               ts.omr_prefix[0] ? ts.omr_prefix : "-");
    }
    printf("Właściciel: %s, okno przejęcia: %lld s\n", auth_is_claimed() ? "tak" : "brak",
           (long long)auth_window_left_s());
#endif
    printf("OTA: numer bezpieczeństwa %u, najwyższy potwierdzony %u, obrazy %s\n", (unsigned)ota_security_version(),
           (unsigned)ota_min_security_version(),
#if CONFIG_SECURE_SIGNED_ON_UPDATE
           "podpisane"
#else
           "bez podpisu"
#endif
    );
    if (tls_cert_ready()) {
        char fp[96];
        tls_cert_fingerprint_pretty(fp, sizeof(fp));
        printf("Certyfikat TLS (SHA-256): %s\n", fp);
        printf("API HTTPS: %s\n", http_api_running() ? "działa" : "nie działa (błąd startu serwera)");
    } else {
        printf("Certyfikat TLS: %s (%s) - API HTTPS wyłączone. Następny start spróbuje ponownie; "
               "nowy klucz tylko po `factory-reset yes` (łącznik trzeba wtedy przejąć ponownie).\n",
               tls_cert_state_text(), esp_err_to_name(tls_cert_error()));
    }
}

static void factory_reset(void)
{
#if CONFIG_M2S_BOX_ZIGBEE_NCP
    // Najpierw Zigbee. W trakcie importu zachowujemy dziennik i źródło do dokończenia operacji.
    if (zncp_erase_network() != ESP_OK) {
        printf("Nie udało się skasować sieci Zigbee. Spróbuj ponownie.\n");
        return;
    }
#else
    esp_openthread_lock_acquire(portMAX_DELAY);  // OpenThread nie pisze do NVS w trakcie kasowania
#endif
    printf("Kasowanie ustawień i restart...\n");
    const esp_partition_t *p = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_NVS, "nvs");
    if (p) {
        esp_partition_erase_range(p, 0, p->size);
    }
    esp_restart();
}

static void handle_line(char *line)
{
    while (*line == ' ' || *line == '\t') {
        line++;
    }
    if (!*line) {
        return;
    }
#if CONFIG_OPENTHREAD_CLI
    if (!strncmp(line, "ot ", 3)) {
        printf("> %s\n", line);
        if (esp_openthread_cli_input(line + 3) != ESP_OK) {
            printf("OpenThread zajęty\n");
        }
        return;
    }
#endif
    char *argv[4];
    int argc = m2s_split_args(line, argv, 4);
    if (argc < 0) {
        printf("Niezamknięty cudzysłów\n");
        return;
    }
    if (argc == 0) {
        return;
    }
    const char *cmd = argv[0];
    if (!strcmp(cmd, "wifi")) {
        printf("> wifi %s%s\n", argc > 1 ? "\"...\"" : "", argc > 2 ? " \"********\"" : "");
    } else {
        printf("> %s%s\n", cmd, argc > 1 ? " ..." : "");
    }

    if (!strcmp(cmd, "help") || !strcmp(cmd, "?")) {
        cmd_help();
    } else if (!strcmp(cmd, "status")) {
        cmd_status();
#if CONFIG_M2S_XIAO_EXTERNAL_ANTENNA
        antenna_status_t ant = antenna_status();
        printf("Antena XIAO: %s, do końca próby: %d s\n", ant.external ? "zewnętrzna" : "wewnętrzna",
               ant.remaining_s);
#endif
    } else if (!strcmp(cmd, "wifi")) {
        if (argc < 2 || strlen(argv[1]) == 0 || strlen(argv[1]) > 32 || (argc > 2 && strlen(argv[2]) > 64)) {
            printf("Użycie: wifi \"nazwa sieci\" [\"hasło\"] (nazwa 1-32, hasło do 64 znaków)\n");
        } else {
            printf("Łączenie...\n");
            esp_err_t e = wifi_provision(argv[1], argc > 2 ? argv[2] : "", 30000);
            printf(e == ESP_OK ? "Wi-Fi połączone i zapisane\n" : "Nie udało się połączyć - ustawienia bez zmian\n");
        }
        if (argc > 2) {
            memset(argv[2], 0, strlen(argv[2]));
        }
    } else if (!strcmp(cmd, "wifi-forget")) {
        wifi_forget();
#if CONFIG_M2S_BOX_ZIGBEE_RCP || CONFIG_M2S_BOX_ZIGBEE_NCP
    } else if (!strcmp(cmd, "wifi-ps")) {
        if (argc > 1 && (!strcmp(argv[1], "none") || !strcmp(argv[1], "min"))) {
            wifi_set_ps_none(!strcmp(argv[1], "none"));
        } else {
            printf("Użycie: wifi-ps none|min\n");
        }
    } else if (!strcmp(cmd, "wifi-band")) {
        if (argc < 2 || wifi_set_band(argv[1]) != ESP_OK) {
            printf("Użycie: wifi-band 2g|5g|auto (tylko ESP32-C5)\n");
        }
    } else if (!strcmp(cmd, "coex")) {
        if (argc < 4 || !BOX_SET_COEX(atoi(argv[1]), atoi(argv[2]), atoi(argv[3]))) {
            printf("Użycie: coex IDLE TXRX TXRX_AT (1 wysoki, 2 średni, 3 niski, 4 bez priorytetu)\n");
        }
#if CONFIG_M2S_BOX_ZIGBEE_NCP
    } else if (!strcmp(cmd, "join-boost")) {
        if (argc < 2 || !zncp_set_join_boost(atoi(argv[1]), argc > 2 ? atoi(argv[2]) : 2)) {
            printf("Użycie: join-boost SEKUNDY [TXRX] (0 wyłącza; TXRX 1 wysoki, 2 średni; domyślnie 20 2)\n");
        }
    } else if (!strcmp(cmd, "radio-stat")) {
        zncp_radio_stat(argc > 1 && !strcmp(argv[1], "clear"));
    } else if (!strcmp(cmd, "radio-rec")) {
        zncp_radio_record();
    } else if (!strcmp(cmd, "aps-log")) {
        if (argc < 2 || !zncp_set_aps_log(atoi(argv[1]))) {
            printf("Użycie: aps-log SEKUNDY (najwyżej 1800, 0 wyłącza)\n");
        }
#endif
    } else if (!strcmp(cmd, "unclaim")) {
        if (argc > 1 && !strcmp(argv[1], "yes")) {
            auth_release();  // restart (pudełko zigbee-ncp: przy błędzie wraca)
            printf("Stos zajęty - nic nie zmieniono, spróbuj ponownie\n");
        } else {
#if CONFIG_M2S_BOX_ZIGBEE_NCP
            printf("To skasuje sieć Zigbee (klucz sieci) i token łącznika. Łącznik ma kopię sieci\n"
                   "i wgra ją ponownie po przejęciu. Potwierdź: unclaim yes\n");
#else
            printf("To skasuje token łącznika (sieć Zigbee jest na serwerze i zostaje). Potwierdź: unclaim yes\n");
#endif
        }
    } else if (!strcmp(cmd, "claim-window")) {
        auth_open_window();
#else
    } else if (!strcmp(cmd, "unclaim")) {
        if (argc > 1 && !strcmp(argv[1], "yes")) {
            auth_release();  // przy sukcesie restart
            printf("Stos Thread zajęty - nic nie zmieniono, spróbuj ponownie\n");
        } else {
            printf("To skasuje sieć Thread (klucz sieci) i token łącznika. Łącznik ma kopię sieci\n"
                   "i wgra ją ponownie po przejęciu. Potwierdź: unclaim yes\n");
        }
    } else if (!strcmp(cmd, "claim-window")) {
        auth_open_window();
        bool has = false;
        if (thread_has_network(&has) && has) {
            printf("Uwaga: pudełko ma sieć Thread - przejęcie przez sieć jest zablokowane (409 has_network).\n"
                   "Najpierw `unclaim yes` albo `factory-reset yes`.\n");
        }
#endif
    } else if (!strcmp(cmd, "reboot")) {
        esp_restart();
    } else if (!strcmp(cmd, "factory-reset")) {
        if (argc > 1 && !strcmp(argv[1], "yes")) {
            factory_reset();
        } else {
            printf("To skasuje Wi-Fi, token, sieć Thread i certyfikat TLS. Potwierdź: factory-reset yes\n");
        }
    } else {
        printf("Nieznane polecenie - wpisz help\n");
    }
}

// ---------------- odbiór ----------------

static void feed(uint8_t b)
{
    if (s_mode == MODE_DETECT) {
        if (s_len == 0 && (b == '\n' || b == '\r')) {
            return;
        }
        s_buf[s_len++] = b;
        int need = improv_frame_need(s_buf, s_len);
        if (need > 0) {
            handle_improv(s_buf, (size_t)need);
            memset(s_buf, 0, sizeof(s_buf));
            s_len = 0;
            return;
        }
        if (need == 0) {
            return;
        }
        s_mode = MODE_LINE;
        // bajt już w buforze - dalej jak zwykła linia (może to być od razu koniec linii)
        if (b != '\r' && b != '\n') {
            return;
        }
        s_len--;
    }
    if (b == '\r' || b == '\n') {
        s_buf[s_len] = '\0';
        handle_line((char *)s_buf);
        memset(s_buf, 0, sizeof(s_buf));
        s_len = 0;
        s_mode = MODE_DETECT;
    } else if (b == 0x08 || b == 0x7f) {
        if (s_len) {
            s_len--;
        }
    } else if (s_len < CONSOLE_LINE_MAX - 1) {
        s_buf[s_len++] = b;
    }
}

static void serial_task(void *arg)
{
    uint8_t chunk[64];
    for (;;) {
        int n = serial_read(chunk, sizeof(chunk), 200);
        if (n <= 0) {
            // Niedokończona ramka albo linia bez końca - po 2 s zaczynamy od nowa.
            if (s_len && xTaskGetTickCount() - s_last_byte > pdMS_TO_TICKS(2000)) {
                memset(s_buf, 0, sizeof(s_buf));
                s_len = 0;
                s_mode = MODE_DETECT;
            }
#if CONFIG_M2S_BOX_ZIGBEE_NCP
            if (xTaskGetTickCount() - s_last_byte > pdMS_TO_TICKS(2000)) {
                zncp_serial_reset();  // urwana ramka protokołu
            }
#endif
            continue;
        }
        s_last_byte = xTaskGetTickCount();
        for (int i = 0; i < n; i++) {
#if CONFIG_M2S_BOX_ZIGBEE_NCP
            // Ramki protokołu M2S-ZNCP (od 0xA5 na początku linii) nie trafiają do konsoli.
            if (zncp_serial_byte(chunk[i], s_len == 0)) {
                continue;
            }
#endif
            feed(chunk[i]);
        }
    }
}

void serial_start(void)
{
#if CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG
    usb_serial_jtag_driver_config_t cfg = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&cfg));
    usb_serial_jtag_vfs_use_driver();
#else
    ESP_ERROR_CHECK(uart_driver_install(CONSOLE_UART, 1024, 1024, 0, NULL, 0));
    uart_vfs_dev_use_driver(CONSOLE_UART);
#endif
    xTaskCreate(serial_task, "m2s_serial", 6144, NULL, 5, NULL);
    ESP_LOGI(TAG, "konsola gotowa - wpisz help");
}
