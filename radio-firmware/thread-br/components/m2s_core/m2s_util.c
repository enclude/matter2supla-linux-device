// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "m2s_util.h"

#include <string.h>

bool m2s_hex_encode(const uint8_t *in, size_t len, char *out, size_t out_cap)
{
    static const char digits[] = "0123456789abcdef";
    if (out_cap < len * 2 + 1) {
        return false;
    }
    for (size_t i = 0; i < len; i++) {
        out[2 * i] = digits[in[i] >> 4];
        out[2 * i + 1] = digits[in[i] & 0x0F];
    }
    out[len * 2] = '\0';
    return true;
}

static int hex_val(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    return -1;
}

int m2s_hex_decode(const char *in, size_t in_len, uint8_t *out, size_t out_cap)
{
    if (in_len % 2 != 0 || in_len / 2 > out_cap) {
        return -1;
    }
    for (size_t i = 0; i < in_len; i += 2) {
        int hi = hex_val(in[i]);
        int lo = hex_val(in[i + 1]);
        if (hi < 0 || lo < 0) {
            return -1;
        }
        out[i / 2] = (uint8_t)((hi << 4) | lo);
    }
    return (int)(in_len / 2);
}

bool m2s_copy_field(uint8_t *dst, size_t cap, const char *src)
{
    memset(dst, 0, cap);
    size_t len = 0;
    while (len <= cap && src[len]) {
        len++;
    }
    if (len > cap) {
        return false;
    }
    memcpy(dst, src, len);
    return true;
}

bool m2s_ct_equal(const uint8_t *a, const uint8_t *b, size_t len)
{
    uint8_t diff = 0;
    for (size_t i = 0; i < len; i++) {
        diff |= a[i] ^ b[i];
    }
    return diff == 0;
}

int m2s_split_args(char *line, char **argv, int max_args)
{
    int argc = 0;
    char *src = line;
    char *dst = line;
    while (*src) {
        while (*src == ' ' || *src == '\t') {
            src++;
        }
        if (!*src) {
            break;
        }
        if (argc >= max_args) {
            return argc;
        }
        argv[argc++] = dst;
        bool quoted = false;
        while (*src) {
            char c = *src;
            if (c == '\\' && (src[1] == '"' || src[1] == '\\')) {
                *dst++ = src[1];
                src += 2;
                continue;
            }
            if (c == '"') {
                quoted = !quoted;
                src++;
                continue;
            }
            if (!quoted && (c == ' ' || c == '\t')) {
                break;
            }
            *dst++ = c;
            src++;
        }
        if (quoted) {
            return -1;
        }
        // Zapis zera nie może zniszczyć jeszcze nieprzeczytanego znaku: dst <= src.
        bool more = *src != '\0';
        *dst++ = '\0';
        if (more) {
            src++;
        }
    }
    return argc;
}

const char *m2s_bearer_token(const char *header, size_t *len)
{
    static const char prefix[] = "Bearer ";
    if (!header || strncmp(header, prefix, sizeof(prefix) - 1) != 0) {
        return NULL;
    }
    const char *tok = header + sizeof(prefix) - 1;
    while (*tok == ' ') {
        tok++;
    }
    size_t n = 0;
    while (tok[n] && tok[n] != ' ' && tok[n] != '\r' && tok[n] != '\n') {
        n++;
    }
    if (n == 0) {
        return NULL;
    }
    *len = n;
    return tok;
}
