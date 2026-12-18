// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// mDNS: nazwa hosta pudełka i własna usługa `_m2s-radio._tcp` z rekordami TXT opisanymi
// w README (kontrakt dla łącznika). Usługę `_meshcop._udp` ogłasza sam stos OpenThread
// (esp_openthread_state.c w ESP-IDF), gdy pudełko jest w sieci Thread. Pudełko Zigbee ogłasza
// zamiast roli i sieci Thread port strumienia Spinel (`sp`) i stan połączenia (`link`).

#include <stdio.h>
#include <string.h>

#include "box.h"
#include "esp_log.h"
#include "mdns.h"
#include "sdkconfig.h"

#define TAG "m2s_mdns"
#define SERVICE "_m2s-radio"
#define PROTO "_tcp"

static char s_last[256];

static size_t build_txt(const thread_status_t *ts, mdns_txt_item_t *items, char bufs[][24])
{
    size_t n = 0;
    items[n++] = (mdns_txt_item_t){"txtvers", "1"};
    items[n++] = (mdns_txt_item_t){"kind", M2S_KIND};
    items[n++] = (mdns_txt_item_t){"fw", g_box.version};
    items[n++] = (mdns_txt_item_t){"chip", g_box.chip};
    items[n++] = (mdns_txt_item_t){"id", g_box.id};
    snprintf(bufs[0], 24, "%d", M2S_API_VERSION);
    items[n++] = (mdns_txt_item_t){"api", bufs[0]};
    snprintf(bufs[1], 24, "%d", CONFIG_M2S_HTTPS_PORT);
    items[n++] = (mdns_txt_item_t){"port", bufs[1]};
    items[n++] = (mdns_txt_item_t){"proto", "https"};
    items[n++] = (mdns_txt_item_t){"claimed", auth_is_claimed() ? "1" : "0"};
#if CONFIG_M2S_BOX_ZIGBEE_RCP
    // Pudełko Zigbee: port strumienia Spinel (TLS) i czy jest połączony serwer.
    (void)ts;
    rcp_status_t rs;
    rcp_get_status(&rs);
    snprintf(bufs[2], 24, "%d", CONFIG_M2S_SPINEL_PORT);
    items[n++] = (mdns_txt_item_t){"sp", bufs[2]};
    items[n++] = (mdns_txt_item_t){"link", rs.connected ? "1" : "0"};
    return n;
#elif CONFIG_M2S_BOX_ZIGBEE_NCP
    // Koordynator Zigbee: port protokołu M2S-ZNCP (TLS), połączenie łącznika i stan sieci.
    (void)ts;
    zncp_status_t zs;
    zncp_get_status(&zs);
    snprintf(bufs[2], 24, "%d", CONFIG_M2S_ZNCP_PORT);
    items[n++] = (mdns_txt_item_t){"zp", bufs[2]};
    items[n++] = (mdns_txt_item_t){"link", zs.connected ? "1" : "0"};
    items[n++] = (mdns_txt_item_t){"net", zs.net_state == 2 ? "1" : "0"};
    return n;
#else
    items[n++] = (mdns_txt_item_t){"role", ts ? ts->role : "unknown"};
    if (ts && ts->has_dataset) {
        items[n++] = (mdns_txt_item_t){"net", ts->network_name};
        items[n++] = (mdns_txt_item_t){"xp", ts->ext_panid};
        snprintf(bufs[2], 24, "%u", ts->channel);
        items[n++] = (mdns_txt_item_t){"ch", bufs[2]};
    }
    return n;
#endif
}

void mdns_svc_init(void)
{
    ESP_ERROR_CHECK(mdns_init());
    ESP_ERROR_CHECK(mdns_hostname_set(g_box.hostname));
    ESP_ERROR_CHECK(mdns_instance_name_set(g_box.instance));
    mdns_txt_item_t items[14];
    char bufs[3][24];
    size_t n = build_txt(NULL, items, bufs);
    ESP_ERROR_CHECK(mdns_service_add(g_box.instance, SERVICE, PROTO, CONFIG_M2S_HTTPS_PORT, items, n));
    ESP_LOGI(TAG, "mDNS: %s.local, usługa %s.%s", g_box.hostname, SERVICE, PROTO);
}

void mdns_svc_update(const thread_status_t *ts)
{
    mdns_txt_item_t items[14];
    char bufs[3][24];
    size_t n = build_txt(ts, items, bufs);
    char key[sizeof(s_last)];
    size_t pos = 0;
    for (size_t i = 0; i < n && pos < sizeof(key); i++) {
        pos += snprintf(key + pos, sizeof(key) - pos, "%s=%s;", items[i].key, items[i].value);
    }
    if (strcmp(key, s_last) == 0) {
        return;
    }
    esp_err_t err = mdns_service_txt_set(SERVICE, PROTO, items, n);
    if (err == ESP_OK) {
        strlcpy(s_last, key, sizeof(s_last));
    } else {
        ESP_LOGW(TAG, "nie udało się zaktualizować TXT: %s", esp_err_to_name(err));
    }
}
