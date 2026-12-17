// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// OpenThread: start stosu na wbudowanym radiu 802.15.4, router graniczny na łączu Wi-Fi,
// odczyt i podmiana aktywnego datasetu, tworzenie nowej sieci, diagnostyka.
// Kolejność wywołań (start stosu, koegzystencja, backbone po uzyskaniu adresu przez Wi-Fi)
// wzorowana na przykładzie ESP-IDF examples/openthread/ot_br (CC0).

#include <string.h>

#include "box.h"
#include "cJSON.h"
#include "esp_coexist.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_openthread.h"
#include "esp_openthread_border_router.h"
#include "esp_openthread_lock.h"
#include "esp_openthread_netif_glue.h"
#include "esp_openthread_types.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "m2s_util.h"
#include "openthread/border_routing.h"
#include "openthread/dataset.h"
#include "openthread/dataset_ftd.h"
#include "openthread/instance.h"
#include "openthread/ip6.h"
#include "openthread/link.h"
#include "openthread/thread.h"
#include "openthread/thread_ftd.h"
#include "sdkconfig.h"

#define TAG "m2s_thread"
#define LOCK_MS 3000

static volatile bool s_br_requested;
static volatile bool s_br_started;

#if CONFIG_OPENTHREAD_RADIO_NATIVE
#define M2S_RADIO_CONFIG() {.radio_mode = RADIO_MODE_NATIVE}
#elif CONFIG_OPENTHREAD_RADIO_SPINEL_UART
// Wariant dwuukładowy (np. ESP32-S3 + ESP32-C6/H2 z ot_rcp) - przygotowany, niebudowany.
#define M2S_RADIO_CONFIG()                                                                   \
    {                                                                                        \
        .radio_mode = RADIO_MODE_UART_RCP,                                                   \
        .radio_uart_config = {                                                               \
            .port = CONFIG_M2S_RCP_UART_PORT,                                                \
            .uart_config = {.baud_rate = CONFIG_M2S_RCP_UART_BAUD,                           \
                            .data_bits = UART_DATA_8_BITS,                                   \
                            .parity = UART_PARITY_DISABLE,                                   \
                            .stop_bits = UART_STOP_BITS_1,                                   \
                            .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,                           \
                            .rx_flow_ctrl_thresh = 0,                                        \
                            .source_clk = UART_SCLK_DEFAULT},                                \
            .rx_pin = CONFIG_M2S_RCP_UART_RX_PIN,                                            \
            .tx_pin = CONFIG_M2S_RCP_UART_TX_PIN,                                            \
        },                                                                                   \
    }
#else
#error "Obsługiwane: wbudowane radio 802.15.4 albo RCP na UART"
#endif

static otInstance *inst(void)
{
    return esp_openthread_get_instance();
}

static void on_ot_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (id == OPENTHREAD_EVENT_ROLE_CHANGED) {
        esp_openthread_role_changed_event_t *ev = data;
        ESP_LOGI(TAG, "rola Thread: %s -> %s", otThreadDeviceRoleToString(ev->previous_role),
                 otThreadDeviceRoleToString(ev->current_role));
    }
}

void thread_init(void)
{
    static esp_openthread_config_t config = {
        .netif_config = ESP_NETIF_DEFAULT_OPENTHREAD(),
        .platform_config =
            {
                .radio_config = M2S_RADIO_CONFIG(),
                .host_config = {.host_connection_mode = HOST_CONNECTION_MODE_NONE},
                .port_config = {.storage_partition_name = "nvs", .netif_queue_size = 10, .task_queue_size = 10},
            },
    };
    ESP_ERROR_CHECK(esp_openthread_start(&config));
    esp_openthread_set_meshcop_instance_name(g_box.instance);
#if CONFIG_ESP_COEX_SW_COEXIST_ENABLE && CONFIG_SOC_IEEE802154_SUPPORTED && CONFIG_OPENTHREAD_RADIO_NATIVE
    // Programowa koegzystencja Wi-Fi i 802.15.4 na wspólnym torze radiowym (jak w przykładzie ot_br).
    ESP_ERROR_CHECK(esp_coex_wifi_i154_enable());
#endif
    ESP_ERROR_CHECK(esp_event_handler_register(OPENTHREAD_EVENT, OPENTHREAD_EVENT_ROLE_CHANGED, on_ot_event, NULL));

    esp_openthread_lock_acquire(portMAX_DELAY);
    if (otDatasetIsCommissioned(inst())) {
        otIp6SetEnabled(inst(), true);
        otThreadSetEnabled(inst(), true);
        ESP_LOGI(TAG, "zapisana sieć Thread - start");
    } else {
        ESP_LOGW(TAG, "brak sieci Thread - czeka na dataset (PUT /api/thread/dataset) albo nową sieć");
    }
    esp_openthread_lock_release();
}

static void br_task(void *arg)
{
    esp_openthread_lock_acquire(portMAX_DELAY);
    esp_openthread_set_backbone_netif(wifi_netif());
    esp_err_t err = esp_openthread_border_router_init();
    esp_openthread_lock_release();
    if (err == ESP_OK) {
        s_br_started = true;
        ESP_LOGI(TAG, "router graniczny uruchomiony na łączu Wi-Fi");
    } else {
        ESP_LOGE(TAG, "nie udało się uruchomić routera granicznego: %s", esp_err_to_name(err));
        s_br_requested = false;
    }
    vTaskDelete(NULL);
}

void thread_backbone_up(void)
{
    // Wywoływane przy każdym uzyskaniu adresu; router graniczny inicjujemy raz - dalej
    // biblioteka sama śledzi stan łącza Wi-Fi.
    if (!s_br_requested) {
        s_br_requested = true;
        xTaskCreate(br_task, "m2s_br", 6144, NULL, 4, NULL);
    }
}

bool thread_lock_probe(int timeout_ms)
{
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(timeout_ms))) {
        return false;
    }
    esp_openthread_lock_release();
    return true;
}

bool thread_has_network(bool *has)
{
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(LOCK_MS))) {
        return false;
    }
    *has = otDatasetIsCommissioned(inst());
    esp_openthread_lock_release();
    return true;
}

esp_err_t thread_erase_network(void)
{
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(5000))) {
        return ESP_ERR_TIMEOUT;
    }
    otInstance *in = inst();
    otThreadSetEnabled(in, false);
    otIp6SetEnabled(in, false);
    // Kasuje wszystkie trwałe dane OpenThread (dataset z kluczem sieci, tablice). Kopia datasetu
    // zostaje jeszcze w RAM stosu - dlatego wołający restartuje pudełko zaraz potem, a do tego
    // czasu blokada stosu zostaje zajęta (nic nie włączy Thread ponownie).
    otError e = otInstanceErasePersistentInfo(in);
    if (e != OT_ERROR_NONE) {
        // Przywrócenie poprzedniego stanu - bez tego Thread zostałby wyłączony do restartu.
        if (otDatasetIsCommissioned(in)) {
            otIp6SetEnabled(in, true);
            otThreadSetEnabled(in, true);
        }
        esp_openthread_lock_release();
        ESP_LOGE(TAG, "kasowanie sieci Thread nie powiodło się: %s", otThreadErrorToString(e));
        return ESP_FAIL;
    }
    ESP_LOGW(TAG, "sieć Thread skasowana");
    return ESP_OK;
}

static void ext_to_hex(const uint8_t *b, size_t n, char *out, size_t cap)
{
    m2s_hex_encode(b, n, out, cap);
}

bool thread_get_status(thread_status_t *s)
{
    memset(s, 0, sizeof(*s));
    s->role = "unknown";
    s->br_started = s_br_started;
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(LOCK_MS))) {
        // Brak blokady to NIE jest „brak sieci” - wołający zgłasza 503 albo zostawia stare wartości.
        return false;
    }
    otInstance *in = inst();
    s->has_dataset = otDatasetIsCommissioned(in);
    otDeviceRole role = otThreadGetDeviceRole(in);
    s->role = otThreadDeviceRoleToString(role);
    if (s->has_dataset) {
        s->channel = otLinkGetChannel(in);
        s->panid = otLinkGetPanId(in);
        ext_to_hex(otThreadGetExtendedPanId(in)->m8, OT_EXT_PAN_ID_SIZE, s->ext_panid, sizeof(s->ext_panid));
        strlcpy(s->network_name, otThreadGetNetworkName(in), sizeof(s->network_name));
    }
    s->rloc16 = otThreadGetRloc16(in);
    if (role >= OT_DEVICE_ROLE_CHILD) {
        s->partition_id = otThreadGetPartitionId(in);
        s->leader_router_id = otThreadGetLeaderRouterId(in);
    }
    otNeighborInfoIterator it = OT_NEIGHBOR_INFO_ITERATOR_INIT;
    otNeighborInfo ni;
    while (otThreadGetNextNeighborInfo(in, &it, &ni) == OT_ERROR_NONE) {
        s->neighbors++;
    }
    otChildInfo ci;
    uint16_t max_children = otThreadGetMaxAllowedChildren(in);
    for (uint16_t i = 0; i < max_children; i++) {
        if (otThreadGetChildInfoByIndex(in, i, &ci) == OT_ERROR_NONE) {
            s->children++;
        }
    }
    otRouterInfo ri;
    uint8_t max_id = otThreadGetMaxRouterId(in);
    for (uint16_t id = 0; id <= max_id; id++) {
        if (otThreadGetRouterInfo(in, id, &ri) == OT_ERROR_NONE && ri.mAllocated) {
            s->routers++;
        }
    }
    otIp6Prefix omr;
    if (s_br_started && otBorderRoutingGetOmrPrefix(in, &omr) == OT_ERROR_NONE) {
        otIp6PrefixToString(&omr, s->omr_prefix, sizeof(s->omr_prefix));
    }
    esp_openthread_lock_release();
    return true;
}

esp_err_t thread_get_dataset_hex(char *out, size_t cap)
{
    otOperationalDatasetTlvs tlvs;
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(LOCK_MS))) {
        return ESP_ERR_TIMEOUT;
    }
    otError e = otDatasetGetActiveTlvs(inst(), &tlvs);
    esp_openthread_lock_release();
    if (e != OT_ERROR_NONE || tlvs.mLength == 0) {
        return ESP_ERR_NOT_FOUND;
    }
    bool ok = m2s_hex_encode(tlvs.mTlvs, tlvs.mLength, out, cap);
    memset(&tlvs, 0, sizeof(tlvs));
    return ok ? ESP_OK : ESP_ERR_NO_MEM;
}

/**
 * Podmienia aktywny dataset i (re)startuje Thread. Wołać z blokadą OpenThread - decyzja
 * „czy podmieniać” i sama podmiana muszą zapaść pod tą samą blokadą.
 */
static esp_err_t apply_tlvs_locked(otInstance *in, const otOperationalDatasetTlvs *tlvs, bool *changed,
                                   const char **role, const char **err)
{
    otOperationalDatasetTlvs cur;
    if (otDatasetGetActiveTlvs(in, &cur) == OT_ERROR_NONE && cur.mLength == tlvs->mLength &&
        memcmp(cur.mTlvs, tlvs->mTlvs, tlvs->mLength) == 0) {
        // Ten sam dataset - tylko upewniamy się, że Thread działa.
        memset(&cur, 0, sizeof(cur));
        *changed = false;
        otIp6SetEnabled(in, true);
        otThreadSetEnabled(in, true);
        *role = otThreadDeviceRoleToString(otThreadGetDeviceRole(in));
        return ESP_OK;
    }
    memset(&cur, 0, sizeof(cur));
    *changed = true;
    otThreadSetEnabled(in, false);
    otError e = otDatasetSetActiveTlvs(in, tlvs);
    if (e == OT_ERROR_NONE) {
        otIp6SetEnabled(in, true);
        e = otThreadSetEnabled(in, true);
    }
    *role = otThreadDeviceRoleToString(otThreadGetDeviceRole(in));
    if (e != OT_ERROR_NONE) {
        ESP_LOGE(TAG, "zmiana datasetu nie powiodła się: %s", otThreadErrorToString(e));
        *err = "ot_error";
        return ESP_FAIL;
    }
    ESP_LOGW(TAG, "nowy aktywny dataset - Thread uruchomiony ponownie");
    return ESP_OK;
}

esp_err_t thread_set_dataset(const uint8_t *data, size_t len, bool *changed, const char **role, const char **err)
{
    otOperationalDatasetTlvs tlvs = {0};
    if (len == 0 || len > OT_OPERATIONAL_DATASET_MAX_LENGTH) {
        *err = "invalid_tlvs";
        return ESP_ERR_INVALID_ARG;
    }
    memcpy(tlvs.mTlvs, data, len);
    tlvs.mLength = (uint8_t)len;
    otOperationalDataset ds;
    if (otDatasetParseTlvs(&tlvs, &ds) != OT_ERROR_NONE) {
        *err = "invalid_tlvs";
        return ESP_ERR_INVALID_ARG;
    }
    const otOperationalDatasetComponents *c = &ds.mComponents;
    bool complete = c->mIsNetworkKeyPresent && c->mIsChannelPresent && c->mIsPanIdPresent &&
                    c->mIsExtendedPanIdPresent && c->mIsMeshLocalPrefixPresent && c->mIsActiveTimestampPresent;
    memset(&ds, 0, sizeof(ds));
    if (!complete) {
        *err = "incomplete_dataset";
        return ESP_ERR_INVALID_ARG;
    }
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(LOCK_MS))) {
        memset(&tlvs, 0, sizeof(tlvs));
        *err = "busy";
        return ESP_ERR_TIMEOUT;
    }
    esp_err_t r = apply_tlvs_locked(inst(), &tlvs, changed, role, err);
    esp_openthread_lock_release();
    memset(&tlvs, 0, sizeof(tlvs));
    return r;
}

esp_err_t thread_form(int channel, const char *name, bool replace, char *hex_out, size_t cap, const char **role,
                      const char **err)
{
    if (channel != 0 && (channel < 11 || channel > 26)) {
        *err = "invalid_channel";
        return ESP_ERR_INVALID_ARG;
    }
    if (name && (name[0] == '\0' || strlen(name) > OT_NETWORK_NAME_MAX_SIZE)) {
        *err = "invalid_network_name";
        return ESP_ERR_INVALID_ARG;
    }
    otOperationalDataset ds;
    otOperationalDatasetTlvs tlvs;
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(LOCK_MS))) {
        *err = "busy";
        return ESP_ERR_TIMEOUT;
    }
    otInstance *in = inst();
    // Sprawdzenie istniejącej sieci pod tą samą blokadą co podmiana - przejściowy brak
    // odpowiedzi stosu nie może skończyć się nadpisaniem sieci bez `replace`.
    if (otDatasetIsCommissioned(in) && !replace) {
        esp_openthread_lock_release();
        *err = "dataset_exists";
        return ESP_ERR_INVALID_STATE;
    }
    // Losowy klucz sieci, PAN ID, rozszerzony PAN ID, prefiks mesh-local i PSKc - z OpenThread.
    otError e = otDatasetCreateNewNetwork(in, &ds);
    if (e != OT_ERROR_NONE) {
        esp_openthread_lock_release();
        *err = "ot_error";
        return ESP_FAIL;
    }
    if (channel) {
        ds.mChannel = (uint16_t)channel;
        ds.mComponents.mIsChannelPresent = true;
    }
    if (name) {
        memset(&ds.mNetworkName, 0, sizeof(ds.mNetworkName));
        memcpy(ds.mNetworkName.m8, name, strlen(name));
        ds.mComponents.mIsNetworkNamePresent = true;
    }
    otDatasetConvertToTlvs(&ds, &tlvs);
    memset(&ds, 0, sizeof(ds));
    bool changed = false;
    esp_err_t r = apply_tlvs_locked(in, &tlvs, &changed, role, err);
    esp_openthread_lock_release();
    if (r == ESP_OK && !m2s_hex_encode(tlvs.mTlvs, tlvs.mLength, hex_out, cap)) {
        r = ESP_ERR_NO_MEM;
        *err = "internal";
    }
    memset(&tlvs, 0, sizeof(tlvs));
    if (r == ESP_OK) {
        ESP_LOGW(TAG, "utworzono nową sieć Thread");
    }
    return r;
}

static void add_ext(cJSON *o, const char *key, const otExtAddress *a)
{
    char hex[17];
    ext_to_hex(a->m8, sizeof(a->m8), hex, sizeof(hex));
    cJSON_AddStringToObject(o, key, hex);
}

char *thread_diagnostics_json(void)
{
    cJSON *root = cJSON_CreateObject();
    if (!root) {
        return NULL;
    }
    if (!esp_openthread_lock_acquire(pdMS_TO_TICKS(LOCK_MS))) {
        cJSON_Delete(root);
        return NULL;
    }
    otInstance *in = inst();
    otDeviceRole role = otThreadGetDeviceRole(in);

    cJSON *self = cJSON_AddObjectToObject(root, "self");
    cJSON_AddStringToObject(self, "role", otThreadDeviceRoleToString(role));
    cJSON_AddNumberToObject(self, "rloc16", otThreadGetRloc16(in));
    add_ext(self, "ext_addr", otLinkGetExtendedAddress(in));
    if (role >= OT_DEVICE_ROLE_CHILD) {
        cJSON_AddNumberToObject(self, "partition_id", otThreadGetPartitionId(in));
        cJSON_AddNumberToObject(self, "leader_router_id", otThreadGetLeaderRouterId(in));
    }
    if (role >= OT_DEVICE_ROLE_ROUTER) {
        cJSON_AddNumberToObject(self, "router_id", otThreadGetRloc16(in) >> 10);
    }
    cJSON_AddNumberToObject(self, "channel", otLinkGetChannel(in));

    cJSON *neighbors = cJSON_AddArrayToObject(root, "neighbors");
    otNeighborInfoIterator it = OT_NEIGHBOR_INFO_ITERATOR_INIT;
    otNeighborInfo ni;
    while (otThreadGetNextNeighborInfo(in, &it, &ni) == OT_ERROR_NONE) {
        cJSON *n = cJSON_CreateObject();
        add_ext(n, "ext_addr", &ni.mExtAddress);
        cJSON_AddNumberToObject(n, "rloc16", ni.mRloc16);
        cJSON_AddBoolToObject(n, "is_child", ni.mIsChild);
        cJSON_AddBoolToObject(n, "rx_on_when_idle", ni.mRxOnWhenIdle);
        cJSON_AddBoolToObject(n, "full_thread_device", ni.mFullThreadDevice);
        cJSON_AddNumberToObject(n, "avg_rssi", ni.mAverageRssi);
        cJSON_AddNumberToObject(n, "last_rssi", ni.mLastRssi);
        cJSON_AddNumberToObject(n, "link_quality_in", ni.mLinkQualityIn);
        cJSON_AddNumberToObject(n, "link_margin", ni.mLinkMargin);
        cJSON_AddNumberToObject(n, "age_s", ni.mAge);
        cJSON_AddNumberToObject(n, "frame_error_rate", ni.mFrameErrorRate);
        cJSON_AddNumberToObject(n, "message_error_rate", ni.mMessageErrorRate);
        cJSON_AddNumberToObject(n, "version", ni.mVersion);
        cJSON_AddItemToArray(neighbors, n);
    }

    cJSON *children = cJSON_AddArrayToObject(root, "children");
    otChildInfo ci;
    uint16_t max_children = otThreadGetMaxAllowedChildren(in);
    for (uint16_t i = 0; i < max_children; i++) {
        if (otThreadGetChildInfoByIndex(in, i, &ci) != OT_ERROR_NONE) {
            continue;
        }
        cJSON *c = cJSON_CreateObject();
        add_ext(c, "ext_addr", &ci.mExtAddress);
        cJSON_AddNumberToObject(c, "rloc16", ci.mRloc16);
        cJSON_AddNumberToObject(c, "child_id", ci.mChildId);
        cJSON_AddNumberToObject(c, "timeout_s", ci.mTimeout);
        cJSON_AddNumberToObject(c, "age_s", ci.mAge);
        cJSON_AddBoolToObject(c, "rx_on_when_idle", ci.mRxOnWhenIdle);
        cJSON_AddBoolToObject(c, "full_thread_device", ci.mFullThreadDevice);
        cJSON_AddNumberToObject(c, "avg_rssi", ci.mAverageRssi);
        cJSON_AddNumberToObject(c, "last_rssi", ci.mLastRssi);
        cJSON_AddNumberToObject(c, "link_quality_in", ci.mLinkQualityIn);
        cJSON_AddNumberToObject(c, "supervision_interval_s", ci.mSupervisionInterval);
        cJSON_AddNumberToObject(c, "queued_messages", ci.mQueuedMessageCnt);
        cJSON_AddNumberToObject(c, "version", ci.mVersion);
        cJSON_AddItemToArray(children, c);
    }

    cJSON *routers = cJSON_AddArrayToObject(root, "routers");
    otRouterInfo ri;
    uint8_t max_id = otThreadGetMaxRouterId(in);
    for (uint16_t id = 0; id <= max_id; id++) {
        if (otThreadGetRouterInfo(in, id, &ri) != OT_ERROR_NONE || !ri.mAllocated) {
            continue;
        }
        cJSON *r = cJSON_CreateObject();
        cJSON_AddNumberToObject(r, "router_id", ri.mRouterId);
        cJSON_AddNumberToObject(r, "rloc16", ri.mRloc16);
        add_ext(r, "ext_addr", &ri.mExtAddress);
        cJSON_AddNumberToObject(r, "next_hop", ri.mNextHop);
        cJSON_AddNumberToObject(r, "path_cost", ri.mPathCost);
        cJSON_AddNumberToObject(r, "link_quality_in", ri.mLinkQualityIn);
        cJSON_AddNumberToObject(r, "link_quality_out", ri.mLinkQualityOut);
        cJSON_AddNumberToObject(r, "age_s", ri.mAge);
        cJSON_AddBoolToObject(r, "link_established", ri.mLinkEstablished);
        cJSON_AddItemToArray(routers, r);
    }

    // Liczniki MAC - podstawa do pomiaru strat przy współdzieleniu radia z Wi-Fi.
    const otMacCounters *m = otLinkGetCounters(in);
    cJSON *mc = cJSON_AddObjectToObject(root, "mac_counters");
    cJSON_AddNumberToObject(mc, "tx_total", m->mTxTotal);
    cJSON_AddNumberToObject(mc, "tx_unicast", m->mTxUnicast);
    cJSON_AddNumberToObject(mc, "tx_broadcast", m->mTxBroadcast);
    cJSON_AddNumberToObject(mc, "tx_ack_requested", m->mTxAckRequested);
    cJSON_AddNumberToObject(mc, "tx_acked", m->mTxAcked);
    cJSON_AddNumberToObject(mc, "tx_retry", m->mTxRetry);
    cJSON_AddNumberToObject(mc, "tx_direct_max_retry_expiry", m->mTxDirectMaxRetryExpiry);
    cJSON_AddNumberToObject(mc, "tx_indirect_max_retry_expiry", m->mTxIndirectMaxRetryExpiry);
    cJSON_AddNumberToObject(mc, "tx_err_cca", m->mTxErrCca);
    cJSON_AddNumberToObject(mc, "tx_err_abort", m->mTxErrAbort);
    cJSON_AddNumberToObject(mc, "tx_err_busy_channel", m->mTxErrBusyChannel);
    cJSON_AddNumberToObject(mc, "rx_total", m->mRxTotal);
    cJSON_AddNumberToObject(mc, "rx_unicast", m->mRxUnicast);
    cJSON_AddNumberToObject(mc, "rx_broadcast", m->mRxBroadcast);
    cJSON_AddNumberToObject(mc, "rx_duplicated", m->mRxDuplicated);
    cJSON_AddNumberToObject(mc, "rx_err_no_frame", m->mRxErrNoFrame);
    cJSON_AddNumberToObject(mc, "rx_err_unknown_neighbor", m->mRxErrUnknownNeighbor);
    cJSON_AddNumberToObject(mc, "rx_err_invalid_src_addr", m->mRxErrInvalidSrcAddr);
    cJSON_AddNumberToObject(mc, "rx_err_sec", m->mRxErrSec);
    cJSON_AddNumberToObject(mc, "rx_err_fcs", m->mRxErrFcs);
    cJSON_AddNumberToObject(mc, "rx_err_other", m->mRxErrOther);

    const otMleCounters *ml = otThreadGetMleCounters(in);
    cJSON *mlc = cJSON_AddObjectToObject(root, "mle_counters");
    cJSON_AddNumberToObject(mlc, "detached_role", ml->mDetachedRole);
    cJSON_AddNumberToObject(mlc, "child_role", ml->mChildRole);
    cJSON_AddNumberToObject(mlc, "router_role", ml->mRouterRole);
    cJSON_AddNumberToObject(mlc, "leader_role", ml->mLeaderRole);
    cJSON_AddNumberToObject(mlc, "attach_attempts", ml->mAttachAttempts);
    cJSON_AddNumberToObject(mlc, "partition_id_changes", ml->mPartitionIdChanges);
    cJSON_AddNumberToObject(mlc, "parent_changes", ml->mParentChanges);
    esp_openthread_lock_release();

    cJSON_AddNumberToObject(root, "uptime_s", (double)(box_now_ms() / 1000));
    char *txt = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    return txt;
}
