// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_claim.h"

#include <string.h>

#include "m2s_util.h"

static void expire_pending(m2s_claim_t *c, int64_t now_ms)
{
    if (c->pending && now_ms >= c->pending_until_ms) {
        c->pending = false;
        memset(c->pending_hash, 0, sizeof(c->pending_hash));
    }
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

m2s_claim_result_t m2s_claim_begin(m2s_claim_t *c, int64_t now_ms, const uint8_t *new_hash, int64_t pending_ms)
{
    expire_pending(c, now_ms);
    if (c->claimed) {
        return M2S_CLAIM_ALREADY;
    }
    if (!m2s_claim_window_open(c, now_ms)) {
        return M2S_CLAIM_CLOSED;
    }
    if (c->pending) {
        return M2S_CLAIM_BUSY;
    }
    c->pending = true;
    memcpy(c->pending_hash, new_hash, M2S_HASH_LEN);
    c->pending_until_ms = now_ms + pending_ms;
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
    if (c->pending) {
        if (presented_hash && m2s_ct_equal(presented_hash, c->pending_hash, M2S_HASH_LEN)) {
            c->claimed = true;
            memcpy(c->hash, c->pending_hash, M2S_HASH_LEN);
            c->pending = false;
            memset(c->pending_hash, 0, sizeof(c->pending_hash));
            c->window_until_ms = 0;
            return M2S_AUTH_OK_COMMIT;
        }
        return M2S_AUTH_DENIED;
    }
    return M2S_AUTH_UNCLAIMED;
}

bool m2s_claim_is_claimed(const m2s_claim_t *c, int64_t now_ms)
{
    return c->claimed || (c->pending && now_ms < c->pending_until_ms);
}

bool m2s_claim_is_pending(const m2s_claim_t *c, int64_t now_ms)
{
    return !c->claimed && c->pending && now_ms < c->pending_until_ms;
}
