// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Protokół M2S-ZNCP (opis w m2s_zncp.h). Dane od drugiej strony są niezaufane: każda długość jest
// sprawdzana przed użyciem, nic nie jest przydzielane na podstawie odebranej długości.

#include "m2s_zncp.h"

#include <string.h>

uint16_t m2s_zncp_crc16(const uint8_t *data, size_t n)
{
    uint16_t crc = 0xFFFF;  // CRC-16/CCITT-FALSE: wielomian 0x1021, bez odbicia, bez końcowego XOR
    for (size_t i = 0; i < n; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (int b = 0; b < 8; b++) {
            crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
        }
    }
    return crc;
}

size_t m2s_zncp_encode(uint8_t *out, size_t cap, uint8_t type, uint8_t cmd, uint32_t id, const uint8_t *payload,
                       size_t len)
{
    if (len > M2S_ZNCP_MAX_PAYLOAD || cap < len + M2S_ZNCP_HDR + M2S_ZNCP_OVERHEAD || (len && !payload)) {
        return 0;
    }
    size_t body = M2S_ZNCP_HDR + len;
    out[0] = M2S_ZNCP_SYNC0;
    out[1] = M2S_ZNCP_SYNC1;
    out[2] = (uint8_t)body;
    out[3] = (uint8_t)(body >> 8);
    out[4] = type;
    out[5] = cmd;
    out[6] = (uint8_t)id;
    out[7] = (uint8_t)(id >> 8);
    out[8] = (uint8_t)(id >> 16);
    out[9] = (uint8_t)(id >> 24);
    if (len) {
        memcpy(out + 10, payload, len);
    }
    uint16_t crc = m2s_zncp_crc16(out + 4, body);
    out[4 + body] = (uint8_t)crc;
    out[5 + body] = (uint8_t)(crc >> 8);
    return body + M2S_ZNCP_OVERHEAD;
}

void m2s_zncp_dec_init(m2s_zncp_dec_t *d)
{
    memset(d, 0, sizeof(*d));
}

// Po złej ramce: odrzuca pierwszy bajt i przesuwa resztę do najbliższego możliwego znacznika.
static void dec_resync(m2s_zncp_dec_t *d)
{
    size_t i = 1;
    while (i < d->len && d->buf[i] != M2S_ZNCP_SYNC0) {
        i++;
    }
    d->skipped_bytes += i;
    memmove(d->buf, d->buf + i, d->len - i);
    d->len -= i;
}

bool m2s_zncp_dec_feed(m2s_zncp_dec_t *d, const uint8_t *data, size_t n, size_t *used, m2s_zncp_frame_t *f)
{
    if (d->consume) {  // ramka z poprzedniego wywołania - `f` wskazywał do bufora, więc dopiero teraz
        memmove(d->buf, d->buf + d->consume, d->len - d->consume);
        d->len -= d->consume;
        d->consume = 0;
    }
    size_t i = 0;
    for (;;) {
        while (d->len > 0) {
            if (d->buf[0] != M2S_ZNCP_SYNC0 || (d->len > 1 && d->buf[1] != M2S_ZNCP_SYNC1)) {
                dec_resync(d);
                continue;
            }
            if (d->len < 4) {
                break;
            }
            size_t body = (size_t)d->buf[2] | ((size_t)d->buf[3] << 8);
            if (body < M2S_ZNCP_HDR || body > M2S_ZNCP_MAX_BODY) {
                d->bad_frames++;
                dec_resync(d);
                continue;
            }
            size_t total = body + M2S_ZNCP_OVERHEAD;
            if (d->len < total) {
                break;
            }
            uint16_t crc = (uint16_t)(d->buf[4 + body] | (d->buf[5 + body] << 8));
            if (crc != m2s_zncp_crc16(d->buf + 4, body)) {
                d->bad_frames++;
                dec_resync(d);
                continue;
            }
            f->type = d->buf[4];
            f->cmd = d->buf[5];
            f->id = (uint32_t)d->buf[6] | ((uint32_t)d->buf[7] << 8) | ((uint32_t)d->buf[8] << 16) |
                    ((uint32_t)d->buf[9] << 24);
            f->payload = d->buf + 10;
            f->len = body - M2S_ZNCP_HDR;
            d->consume = total;
            *used = i;
            return true;
        }
        if (i >= n) {
            *used = i;
            return false;
        }
        size_t room = sizeof(d->buf) - d->len;
        size_t take = n - i < room ? n - i : room;
        memcpy(d->buf + d->len, data + i, take);
        d->len += take;
        i += take;
    }
}

// ---------------- odczyt i zapis ----------------

void m2s_rd_init(m2s_rd_t *r, const uint8_t *p, size_t len)
{
    r->p = p;
    r->len = len;
    r->pos = 0;
    r->err = false;
}

static bool rd_need(m2s_rd_t *r, size_t n)
{
    if (r->err || r->len - r->pos < n) {
        r->err = true;
        return false;
    }
    return true;
}

uint8_t m2s_rd_u8(m2s_rd_t *r)
{
    return rd_need(r, 1) ? r->p[r->pos++] : 0;
}

uint16_t m2s_rd_u16(m2s_rd_t *r)
{
    if (!rd_need(r, 2)) {
        return 0;
    }
    uint16_t v = (uint16_t)(r->p[r->pos] | (r->p[r->pos + 1] << 8));
    r->pos += 2;
    return v;
}

uint32_t m2s_rd_u32(m2s_rd_t *r)
{
    if (!rd_need(r, 4)) {
        return 0;
    }
    uint32_t v = (uint32_t)r->p[r->pos] | ((uint32_t)r->p[r->pos + 1] << 8) | ((uint32_t)r->p[r->pos + 2] << 16) |
                 ((uint32_t)r->p[r->pos + 3] << 24);
    r->pos += 4;
    return v;
}

void m2s_rd_bytes(m2s_rd_t *r, uint8_t *out, size_t n)
{
    if (!rd_need(r, n)) {
        memset(out, 0, n);
        return;
    }
    memcpy(out, r->p + r->pos, n);
    r->pos += n;
}

bool m2s_rd_done(const m2s_rd_t *r)
{
    return !r->err && r->pos == r->len;
}

void m2s_wr_init(m2s_wr_t *w, uint8_t *p, size_t cap)
{
    w->p = p;
    w->cap = cap;
    w->len = 0;
    w->err = false;
}

static bool wr_need(m2s_wr_t *w, size_t n)
{
    if (w->err || w->cap - w->len < n) {
        w->err = true;
        return false;
    }
    return true;
}

void m2s_wr_u8(m2s_wr_t *w, uint8_t v)
{
    if (wr_need(w, 1)) {
        w->p[w->len++] = v;
    }
}

void m2s_wr_u16(m2s_wr_t *w, uint16_t v)
{
    if (wr_need(w, 2)) {
        w->p[w->len++] = (uint8_t)v;
        w->p[w->len++] = (uint8_t)(v >> 8);
    }
}

void m2s_wr_u32(m2s_wr_t *w, uint32_t v)
{
    if (wr_need(w, 4)) {
        for (int i = 0; i < 4; i++) {
            w->p[w->len++] = (uint8_t)(v >> (8 * i));
        }
    }
}

void m2s_wr_bytes(m2s_wr_t *w, const uint8_t *data, size_t n)
{
    if (n && wr_need(w, n)) {
        memcpy(w->p + w->len, data, n);
        w->len += n;
    }
}

// ---------------- SEND i FORM ----------------

bool m2s_zncp_parse_send(const uint8_t *p, size_t len, m2s_zncp_send_t *out)
{
    m2s_rd_t r;
    m2s_rd_init(&r, p, len);
    memset(out, 0, sizeof(*out));
    out->dst_mode = m2s_rd_u8(&r);
    if (out->dst_mode == M2S_ZNCP_ADDR_IEEE) {
        m2s_rd_bytes(&r, out->dst_ieee, 8);
    } else if (out->dst_mode == M2S_ZNCP_ADDR_NWK || out->dst_mode == M2S_ZNCP_ADDR_GROUP) {
        out->dst_short = m2s_rd_u16(&r);
    } else {
        return false;
    }
    out->dst_ep = m2s_rd_u8(&r);
    out->src_ep = m2s_rd_u8(&r);
    out->profile = m2s_rd_u16(&r);
    out->cluster = m2s_rd_u16(&r);
    out->tx_options = m2s_rd_u8(&r);
    out->radius = m2s_rd_u8(&r);
    out->asdu_len = m2s_rd_u16(&r);
    if (r.err || out->asdu_len > M2S_ZNCP_MAX_ASDU || r.len - r.pos != out->asdu_len) {
        return false;
    }
    if (out->tx_options & ~(M2S_ZNCP_TX_SECURITY | M2S_ZNCP_TX_ACK | M2S_ZNCP_TX_FRAG)) {
        return false;
    }
    out->asdu = out->asdu_len ? r.p + r.pos : NULL;
    return true;
}

bool m2s_zncp_confirm_matches(const m2s_zncp_send_t *sent, const m2s_zncp_send_t *confirm)
{
    if (sent->dst_mode != confirm->dst_mode || sent->dst_ep != confirm->dst_ep || sent->src_ep != confirm->src_ep ||
        sent->profile != confirm->profile || sent->cluster != confirm->cluster ||
        sent->asdu_len != confirm->asdu_len) {
        return false;
    }
    if (sent->dst_mode == M2S_ZNCP_ADDR_IEEE ? memcmp(sent->dst_ieee, confirm->dst_ieee, 8) != 0
                                             : sent->dst_short != confirm->dst_short) {
        return false;
    }
    return sent->asdu_len == 0 || (confirm->asdu && memcmp(sent->asdu, confirm->asdu, sent->asdu_len) == 0);
}

uint32_t m2s_zncp_fc_start(uint32_t now, uint32_t at_least, bool known, uint32_t saved)
{
    uint32_t start = now > at_least ? now : at_least;
    if (known) {
        uint32_t end = saved > UINT32_MAX - M2S_ZNCP_FC_MARGIN ? UINT32_MAX : saved + M2S_ZNCP_FC_MARGIN;
        start = start > end ? start : end;
    }
    return start;
}

bool m2s_zncp_fc_due(bool known, uint32_t saved, uint32_t now)
{
    return !known || (now > saved && now - saved >= M2S_ZNCP_FC_STEP);
}

bool m2s_zncp_fc_spent(bool known, uint32_t saved, uint32_t now)
{
    return !known || (now > saved && now - saved >= M2S_ZNCP_FC_LIMIT);
}

bool m2s_zncp_ota_ok(m2s_zncp_pause_t pause)
{
    return pause != M2S_ZNCP_DISABLED && pause != M2S_ZNCP_PAUSE_COUNTER;
}

bool m2s_zncp_fc_fits(uint32_t now)
{
    return now <= UINT32_MAX - M2S_ZNCP_FC_MARGIN;
}

bool m2s_zncp_parse_form(const uint8_t *p, size_t len, m2s_zncp_form_t *out)
{
    m2s_rd_t r;
    m2s_rd_init(&r, p, len);
    out->channel = m2s_rd_u8(&r);
    out->pan_id = m2s_rd_u16(&r);
    m2s_rd_bytes(&r, out->ext_pan, 8);
    m2s_rd_bytes(&r, out->key, 16);
    out->key_seq = m2s_rd_u8(&r);
    out->frame_counter = m2s_rd_u32(&r);
    m2s_rd_bytes(&r, out->ieee, 8);
    out->update_id = m2s_rd_u8(&r);
    // Kanały 2,4 GHz 11-26; PAN ID 0xFFFF i 0x0000 zarezerwowane jako „dowolny”/nieużywany.
    return m2s_rd_done(&r) && out->channel >= 11 && out->channel <= 26 && out->pan_id != 0xFFFF;
}

size_t m2s_zncp_build_form(const m2s_zncp_form_t *f, uint8_t *out, size_t cap)
{
    m2s_wr_t w;
    m2s_wr_init(&w, out, cap);
    m2s_wr_u8(&w, f->channel);
    m2s_wr_u16(&w, f->pan_id);
    m2s_wr_bytes(&w, f->ext_pan, 8);
    m2s_wr_bytes(&w, f->key, 16);
    m2s_wr_u8(&w, f->key_seq);
    m2s_wr_u32(&w, f->frame_counter);
    m2s_wr_bytes(&w, f->ieee, 8);
    m2s_wr_u8(&w, f->update_id);
    return w.err ? 0 : w.len;
}

// ---------------- kolejka zdarzeń ----------------

#define REC_HDR 6

void m2s_evq_init(m2s_evq_t *q, uint8_t *buf, size_t cap)
{
    memset(q, 0, sizeof(*q));
    q->buf = buf;
    q->cap = cap;
    q->next = 1;
}

static size_t rec_len_at(const m2s_evq_t *q, size_t pos)
{
    return REC_HDR + ((size_t)q->buf[pos + 4] | ((size_t)q->buf[pos + 5] << 8));
}

static void evq_drop_oldest(m2s_evq_t *q)
{
    size_t rl = rec_len_at(q, q->head);
    q->head += rl;
    q->used -= rl;
    q->count--;
    q->dropped++;
    if (q->count == 0) {
        q->head = q->used = q->wrap_pad = 0;
        q->oldest = 0;
        return;
    }
    q->oldest++;
    if (q->head == q->cap - q->wrap_pad) {  // koniec części przed zawinięciem (z wypełnieniem albo bez)
        q->used -= q->wrap_pad;
        q->head = 0;
        q->wrap_pad = 0;
    }
}

uint32_t m2s_evq_push(m2s_evq_t *q, const uint8_t *data, size_t len)
{
    size_t rl = REC_HDR + len;
    if (len > 0xFFFF || rl > q->cap) {
        return 0;
    }
    size_t pos;
    for (;;) {
        if (q->count == 0) {
            q->head = q->used = q->wrap_pad = 0;
        }
        if (q->head + q->used < q->cap) {
            size_t end = q->head + q->used;
            if (q->cap - end >= rl) {
                pos = end;
                break;
            }
            if (q->count > 0 && q->head >= rl) {  // zawinięcie: ogon bufora zostaje niewykorzystany
                q->wrap_pad = q->cap - end;
                q->used += q->wrap_pad;
                pos = 0;
                break;
            }
        } else {
            size_t tail = q->head + q->used - q->cap;
            if (q->head - tail >= rl) {
                pos = tail;
                break;
            }
        }
        evq_drop_oldest(q);
    }
    uint32_t id = q->next++;
    q->buf[pos] = (uint8_t)id;
    q->buf[pos + 1] = (uint8_t)(id >> 8);
    q->buf[pos + 2] = (uint8_t)(id >> 16);
    q->buf[pos + 3] = (uint8_t)(id >> 24);
    q->buf[pos + 4] = (uint8_t)len;
    q->buf[pos + 5] = (uint8_t)(len >> 8);
    if (len) {
        memcpy(q->buf + pos + REC_HDR, data, len);
    }
    q->used += rl;
    if (q->count++ == 0) {
        q->oldest = id;
    }
    return id;
}

size_t m2s_evq_get(const m2s_evq_t *q, uint32_t id, uint8_t *out, size_t cap)
{
    if (q->count == 0 || id < q->oldest || id >= q->next) {
        return 0;
    }
    size_t pos = q->head;
    for (uint32_t i = 0; i < q->count; i++) {
        if (pos == q->cap - q->wrap_pad || pos == q->cap) {
            pos = 0;
        }
        uint32_t rid = (uint32_t)q->buf[pos] | ((uint32_t)q->buf[pos + 1] << 8) | ((uint32_t)q->buf[pos + 2] << 16) |
                       ((uint32_t)q->buf[pos + 3] << 24);
        size_t rl = rec_len_at(q, pos);
        if (rid == id) {
            size_t len = rl - REC_HDR;
            if (len > cap) {
                return (size_t)-1;
            }
            memcpy(out, q->buf + pos + REC_HDR, len);
            return len;
        }
        pos += rl;
    }
    return 0;
}

uint32_t m2s_evq_resume_from(const m2s_evq_t *q, uint32_t last, bool *resumed)
{
    *resumed = false;
    if (last == 0 || last >= q->next) {
        return q->next;
    }
    if (last + 1 == q->next) {
        *resumed = true;
        return q->next;
    }
    if (q->count > 0 && last + 1 >= q->oldest) {
        *resumed = true;
        return last + 1;
    }
    return q->next;
}
