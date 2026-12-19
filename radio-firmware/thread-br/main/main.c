// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Pudełko radiowe Matter2Supla: router graniczny Thread z Wi-Fi jako łączem do sieci domowej albo
// (CONFIG_M2S_BOX_ZIGBEE_RCP) radio 802.15.4 dla stosu Zigbee na serwerze - strumień Spinel przez TLS,
// albo (CONFIG_M2S_BOX_ZIGBEE_NCP) koordynator Zigbee na układzie - protokół M2S-ZNCP przez TLS.
// Kolejność startu: NVS -> tożsamość -> certyfikat TLS -> token -> mDNS -> Wi-Fi -> radio
// -> port szeregowy (Improv) -> API HTTPS -> nadzór. Router graniczny startuje
// po pierwszym adresie z Wi-Fi.
// Certyfikat przed Wi-Fi i Thread: nowy klucz powstaje przy włączonym źródle entropii SAR ADC,
// które trzeba wyłączyć przed startem radia (tls_cert.c).

#include "box.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_vfs_eventfd.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

#define TAG "m2s"

static void on_wifi_got_ip(void)
{
#if !CONFIG_M2S_BOX_ZIGBEE_RCP && !CONFIG_M2S_BOX_ZIGBEE_NCP
    thread_backbone_up();
#endif
}

void app_main(void)
{
    // Deskryptory eventfd używane przez OpenThread: netif, kolejka zadań, router graniczny
    // oraz sterownik radia (wbudowane radio albo RCP przez SPI) - jak w przykładzie ot_br.
    // Pudełko Zigbee: kolejka zadań, sterownik radia i budzenie pompy strumienia Spinel (rcp.c).
    esp_vfs_eventfd_config_t eventfd_config = {.max_fds = 4};
    ESP_ERROR_CHECK(esp_vfs_eventfd_register(&eventfd_config));

    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_LOGW(TAG, "NVS w nieznanym formacie - kasowanie");
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    box_info_init();
    ESP_LOGI(TAG, "%s %s, układ %s, id %s", M2S_FW_NAME, g_box.version, g_box.chip_family, g_box.id);
    tls_cert_init();  // błąd: pudełko działa dalej (Wi-Fi, Thread, konsola), tylko bez API HTTPS
    auth_init();
    status_led_init();
    mdns_svc_init();
#if CONFIG_M2S_XIAO_EXTERNAL_ANTENNA
    antenna_init();
#endif
    wifi_init(on_wifi_got_ip);
#if CONFIG_M2S_BOX_ZIGBEE_RCP
    rcp_init();
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
    zncp_init();
#else
    thread_init();
#endif
    // Host może już czekać z poleceniem status. Konsola potrzebuje struktur i blokad radia.
    serial_start();
    if (http_api_start() != ESP_OK) {
        ESP_LOGE(TAG, "API HTTPS nie działa - łącznik nie połączy się z pudełkiem; szczegóły: `status` w konsoli");
    }
    health_start();
}
