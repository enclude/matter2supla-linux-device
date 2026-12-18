// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Opis w include/m2s_spinel.h. Kodowanie HDLC napisane według opisu ramek OpenThread (RFC 1662,
// FCS-16) i porównane z zachowaniem src/lib/hdlc/hdlc.cpp - bez kopiowania kodu.

#include "m2s_spinel.h"

#include <string.h>

#define HDLC_FLAG 0x7e
#define HDLC_ESCAPE 0x7d

void m2s_ring_init(m2s_ring_t *r, uint8_t *buf, size_t cap)
{
    r->buf = buf;
    r->cap = cap;
    r->head = 0;
    r->len = 0;
}

void m2s_ring_clear(m2s_ring_t *r)
{
    r->head = 0;
    r->len = 0;
}

size_t m2s_ring_free(const m2s_ring_t *r)
{
    return r->cap - r->len;
}

bool m2s_ring_put(m2s_ring_t *r, const uint8_t *data, size_t n)
{
    if (n > m2s_ring_free(r)) {
        return false;
    }
    size_t tail = (r->head + r->len) % (r->cap ? r->cap : 1);
    size_t first = r->cap - tail < n ? r->cap - tail : n;
    memcpy(r->buf + tail, data, first);
    memcpy(r->buf, data + first, n - first);
    r->len += n;
    return true;
}

size_t m2s_ring_peek(const m2s_ring_t *r, const uint8_t **data)
{
    if (r->len == 0) {
        *data = NULL;
        return 0;
    }
    *data = r->buf + r->head;
    size_t to_end = r->cap - r->head;
    return r->len < to_end ? r->len : to_end;
}

void m2s_ring_consume(m2s_ring_t *r, size_t n)
{
    if (n >= r->len) {
        r->head = 0;
        r->len = 0;
        return;
    }
    r->head = (r->head + n) % r->cap;
    r->len -= n;
}

static uint16_t fcs_update(uint16_t fcs, uint8_t b)
{
    fcs ^= b;
    for (int i = 0; i < 8; i++) {
        fcs = (fcs & 1) ? (uint16_t)((fcs >> 1) ^ 0x8408) : (uint16_t)(fcs >> 1);
    }
    return fcs;
}

uint16_t m2s_hdlc_fcs(const uint8_t *data, size_t n)
{
    uint16_t fcs = 0xffff;
    for (size_t i = 0; i < n; i++) {
        fcs = fcs_update(fcs, data[i]);
    }
    return fcs ^ 0xffff;
}

static bool needs_escape(uint8_t b)
{
    return b == 0x7e || b == 0x7d || b == 0x11 || b == 0x13 || b == 0xf8;
}

static bool put_escaped(uint8_t b, uint8_t *out, size_t cap, size_t *pos)
{
    if (needs_escape(b)) {
        if (*pos + 2 > cap) {
            return false;
        }
        out[(*pos)++] = HDLC_ESCAPE;
        out[(*pos)++] = b ^ 0x20;
        return true;
    }
    if (*pos + 1 > cap) {
        return false;
    }
    out[(*pos)++] = b;
    return true;
}

size_t m2s_hdlc_encode(const uint8_t *in, size_t n, uint8_t *out, size_t cap)
{
    size_t pos = 0;
    if (cap < 1) {
        return 0;
    }
    out[pos++] = HDLC_FLAG;
    for (size_t i = 0; i < n; i++) {
        if (!put_escaped(in[i], out, cap, &pos)) {
            return 0;
        }
    }
    uint16_t fcs = m2s_hdlc_fcs(in, n);
    if (!put_escaped((uint8_t)(fcs & 0xff), out, cap, &pos) || !put_escaped((uint8_t)(fcs >> 8), out, cap, &pos)) {
        return 0;
    }
    if (pos + 1 > cap) {
        return 0;
    }
    out[pos++] = HDLC_FLAG;
    return pos;
}

size_t m2s_spinel_reset_stack_frame(uint8_t *out, size_t cap)
{
    // Nagłówek: flaga 0x80, IID 0, TID 0; polecenie SPINEL_CMD_RESET (1); typ SPINEL_RESET_STACK (2).
    static const uint8_t frame[] = {0x80, 0x01, 0x02};
    return m2s_hdlc_encode(frame, sizeof(frame), out, cap);
}

static bool is_lower_hex(char c)
{
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
}

m2s_hello_result_t m2s_spinel_hello_parse(const char *buf, size_t len, char token[M2S_SPINEL_TOKEN_LEN + 1],
                                          size_t *line_len)
{
    return m2s_hello_parse("M2S-SPINEL 1 ", buf, len, token, line_len);
}

m2s_hello_result_t m2s_hello_parse(const char *prefix, const char *buf, size_t len,
                                   char token[M2S_SPINEL_TOKEN_LEN + 1], size_t *line_len)
{
    const size_t plen = strlen(prefix);
    token[0] = '\0';
    size_t end = 0;
    while (end < len && buf[end] != '\n') {
        end++;
    }
    // Już odebrana część musi się zgadzać z prefiksem - śmieci odrzucamy od razu.
    size_t check = len < plen ? len : plen;
    if (memcmp(buf, prefix, check) != 0) {
        return M2S_HELLO_BAD;
    }
    if (end == len) {
        return len >= M2S_SPINEL_HELLO_MAX ? M2S_HELLO_BAD : M2S_HELLO_INCOMPLETE;
    }
    if (end + 1 > M2S_SPINEL_HELLO_MAX) {
        return M2S_HELLO_BAD;
    }
    size_t stop = end;
    if (stop > 0 && buf[stop - 1] == '\r') {
        stop--;
    }
    if (stop != plen + M2S_SPINEL_TOKEN_LEN) {
        return M2S_HELLO_BAD;
    }
    for (size_t i = 0; i < M2S_SPINEL_TOKEN_LEN; i++) {
        if (!is_lower_hex(buf[plen + i])) {
            return M2S_HELLO_BAD;
        }
    }
    memcpy(token, buf + plen, M2S_SPINEL_TOKEN_LEN);
    token[M2S_SPINEL_TOKEN_LEN] = '\0';
    *line_len = end + 1;
    return M2S_HELLO_OK;
}

bool m2s_mac_assoc_request_src(const uint8_t *psdu, size_t len, uint8_t ext_le[8])
{
    if (!psdu || len < 3) {
        return false;
    }
    uint16_t fcf = (uint16_t)(psdu[0] | (psdu[1] << 8));
    if ((fcf & 0x7) != 0x3 || (fcf & 0x8)) {  // polecenie MAC, bez zabezpieczeń
        return false;
    }
    unsigned dst_mode = (fcf >> 10) & 0x3, src_mode = (fcf >> 14) & 0x3, version = (fcf >> 12) & 0x3;
    bool pan_comp = (fcf & 0x40) != 0;
    if (src_mode != 3 || version > 1 || dst_mode == 1) {  // adres długi; 2003/2006 (2015 ma inne reguły PAN ID)
        return false;
    }
    size_t off = 3;
    if (dst_mode) {
        off += 2 + (dst_mode == 2 ? 2 : 8);
    }
    if (!pan_comp) {
        off += 2;
    }
    if (len < off + 8 + 1) {
        return false;
    }
    if (psdu[off + 8] != 0x01) {  // identyfikator polecenia: Association Request
        return false;
    }
    memcpy(ext_le, psdu + off, 8);
    return true;
}
