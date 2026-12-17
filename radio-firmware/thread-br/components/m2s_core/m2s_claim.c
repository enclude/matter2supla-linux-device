// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_claim.h"

#include <string.h>

#include "m2s_util.h"

static void clear_slot(m2s_claim_slot_t *s)
{
    memset(s, 0, sizeof(*s));
}

static void expire_pending(m2s_claim_t *c, int64_t now_ms)
{
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        if (c->slots[i].used && now_ms >= c->slots[i].until_ms) {
            clear_slot(&c->slots[i]);
        }
    }
}

// Ten sam klient = ten sam adres IPv4 albo ta sama sieć /64 IPv6. Host z IPv6 może bez końca
// zmieniać adres w swojej /64 (adresy tymczasowe), więc liczenie po pełnym adresie pozwoliłoby
// jednemu hostowi zająć wszystkie miejsca. Rodzina musi się zgadzać po obu stronach: adres IPv6
// z zerową /64 (np. `::1` albo zera po nieudanym getpeername) nie może być „tym samym klientem”
// co każdy adres IPv4 (::ffff:a.b.c.d też zaczyna się ośmioma zerami).
static bool is_v4(const uint8_t a[M2S_ADDR_LEN])
{
    static const uint8_t v4_prefix[12] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff};
    return memcmp(a, v4_prefix, sizeof(v4_prefix)) == 0;
}

static bool same_client(const uint8_t a[M2S_ADDR_LEN], const uint8_t b[M2S_ADDR_LEN])
{
    bool v4 = is_v4(a);
    if (v4 != is_v4(b)) {
        return false;
    }
    return memcmp(a, b, v4 ? M2S_ADDR_LEN : 8) == 0;
}

static bool any_pending(const m2s_claim_t *c, int64_t now_ms)
{
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        if (c->slots[i].used && now_ms < c->slots[i].until_ms) {
            return true;
        }
    }
    return false;
}

void m2s_claim_init(m2s_claim_t *c, bool claimed, const uint8_t *hash, int64_t now_ms, int64_t window_ms)
{
    memset(c, 0, sizeof(*c));
    c->claimed = claimed && hash != NULL;
    if (c->claimed) {
        memcpy(c->hash, hash, M2S_HASH_LEN);
    } else if (window_ms > 0) {
        c->window_until_ms = now_ms + window_ms;
    }
}

void m2s_claim_open_window(m2s_claim_t *c, int64_t now_ms, int64_t window_ms)
{
    if (!c->claimed && window_ms > 0) {
        c->window_until_ms = now_ms + window_ms;
    }
}

void m2s_claim_reset(m2s_claim_t *c, int64_t now_ms, int64_t window_ms)
{
    m2s_claim_init(c, false, NULL, now_ms, window_ms);
}

bool m2s_claim_window_open(const m2s_claim_t *c, int64_t now_ms)
{
    return !c->claimed && c->window_until_ms != 0 && now_ms < c->window_until_ms;
}

int64_t m2s_claim_window_left_s(const m2s_claim_t *c, int64_t now_ms)
{
    if (!m2s_claim_window_open(c, now_ms)) {
        return 0;
    }
    return (c->window_until_ms - now_ms + 999) / 1000;
}

m2s_claim_result_t m2s_claim_begin(m2s_claim_t *c, int64_t now_ms, const uint8_t *new_hash, int64_t pending_ms,
                                   const uint8_t peer[M2S_ADDR_LEN], bool has_network)
{
    expire_pending(c, now_ms);
    if (c->claimed) {
        return M2S_CLAIM_ALREADY;
    }
    if (!m2s_claim_window_open(c, now_ms)) {
        return M2S_CLAIM_CLOSED;
    }
    if (has_network) {
        return M2S_CLAIM_HAS_NETWORK;
    }
    m2s_claim_slot_t *slot = NULL;
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        if (c->slots[i].used && same_client(c->slots[i].peer, peer)) {
            if (now_ms - c->slots[i].issued_ms < M2S_CLAIM_MIN_INTERVAL_MS) {
                return M2S_CLAIM_RATE_LIMITED;
            }
            slot = &c->slots[i];  // ten sam klient - nowy token zastępuje jego poprzedni
            break;
        }
    }
    for (int i = 0; !slot && i < M2S_CLAIM_SLOTS; i++) {
        if (!c->slots[i].used) {
            slot = &c->slots[i];
        }
    }
    if (!slot) {
        return M2S_CLAIM_BUSY;
    }
    slot->used = true;
    memcpy(slot->hash, new_hash, M2S_HASH_LEN);
    memcpy(slot->peer, peer, M2S_ADDR_LEN);
    slot->issued_ms = now_ms;
    slot->until_ms = now_ms + pending_ms;
    return M2S_CLAIM_OK;
}

m2s_auth_result_t m2s_claim_check(m2s_claim_t *c, int64_t now_ms, const uint8_t *presented_hash)
{
    expire_pending(c, now_ms);
    if (c->claimed) {
        if (presented_hash && m2s_ct_equal(presented_hash, c->hash, M2S_HASH_LEN)) {
            return M2S_AUTH_OK;
        }
        return M2S_AUTH_DENIED;
    }
    bool pending = false;
    bool match = false;
    // Bez wczesnego wyjścia: porównanie ze wszystkimi miejscami trwa tyle samo.
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        if (c->slots[i].used) {
            pending = true;
            if (presented_hash && m2s_ct_equal(presented_hash, c->slots[i].hash, M2S_HASH_LEN)) {
                match = true;
            }
        }
    }
    if (match) {
        return M2S_AUTH_OK_COMMIT;
    }
    return pending ? M2S_AUTH_DENIED : M2S_AUTH_UNCLAIMED;
}

void m2s_claim_confirm(m2s_claim_t *c, const uint8_t *hash)
{
    c->claimed = true;
    memcpy(c->hash, hash, M2S_HASH_LEN);
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        clear_slot(&c->slots[i]);
    }
    c->window_until_ms = 0;
}

bool m2s_claim_is_claimed(const m2s_claim_t *c, int64_t now_ms)
{
    return c->claimed || any_pending(c, now_ms);
}

bool m2s_claim_is_pending(const m2s_claim_t *c, int64_t now_ms)
{
    return !c->claimed && any_pending(c, now_ms);
}
