// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Testy na komputerze dla czystego C z components/m2s_core (Improv, hex, argumenty, przejęcie).
// Uruchomienie: ./test/run-host-tests.sh

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "m2s_api.h"
#include "m2s_claim.h"
#include "m2s_improv.h"
#include "m2s_util.h"

static int s_failed;
static int s_checks;

#define CHECK(cond)                                                          \
    do {                                                                     \
        s_checks++;                                                          \
        if (!(cond)) {                                                       \
            s_failed++;                                                      \
            fprintf(stderr, "%s:%d: niespełnione: %s\n", __FILE__, __LINE__, #cond); \
        }                                                                    \
    } while (0)

// Ramka tak, jak wysyła ją klient sdk-serial-js (writePacketToStream): nagłówek, typ,
// długość, dane, suma kontrolna, potem '\n'.
static size_t client_packet(uint8_t *out, uint8_t type, const uint8_t *data, size_t n)
{
    size_t len = 0;
    memcpy(out, "IMPROV", 6);
    len = 6;
    out[len++] = 1;
    out[len++] = type;
    out[len++] = (uint8_t)n;
    memcpy(out + len, data, n);
    len += n;
    unsigned sum = 0;
    for (size_t i = 0; i < len; i++) {
        sum += out[i];
    }
    out[len++] = (uint8_t)(sum & 0xFF);
    out[len++] = '\n';
    return len;
}

static void test_improv_wifi_settings(void)
{
    // Przykład z opisu protokołu: 01 1E 0C {MyWirelessAP} 10 {mysecurepassword}
    uint8_t rpc[64];
    size_t n = 0;
    rpc[n++] = 0x01;
    rpc[n++] = 0x1E;
    rpc[n++] = 12;
    memcpy(rpc + n, "MyWirelessAP", 12);
    n += 12;
    rpc[n++] = 16;
    memcpy(rpc + n, "mysecurepassword", 16);
    n += 16;
    CHECK(n == 32);

    uint8_t pkt[300];
    size_t plen = client_packet(pkt, IMPROV_TYPE_RPC, rpc, n);

    // Dosyłanie bajt po bajcie: aż do pełnej ramki „potrzeba więcej”.
    for (size_t i = 1; i < plen - 1; i++) {
        int need = improv_frame_need(pkt, i);
        CHECK(need == 0);
    }
    int full = improv_frame_need(pkt, plen - 1);
    CHECK(full == (int)(plen - 1));

    improv_frame_t fr;
    CHECK(improv_parse_frame(pkt, (size_t)full, &fr) == IMPROV_ERR_NONE);
    CHECK(fr.type == IMPROV_TYPE_RPC);
    CHECK(fr.data_len == n);

    improv_rpc_t r;
    CHECK(improv_parse_rpc(fr.data, fr.data_len, &r) == IMPROV_ERR_NONE);
    CHECK(r.command == IMPROV_CMD_WIFI_SETTINGS);
    CHECK(strcmp(r.ssid, "MyWirelessAP") == 0);
    CHECK(strcmp(r.password, "mysecurepassword") == 0);
    improv_rpc_wipe(&r);
    CHECK(r.password[0] == 0);

    // Zła suma kontrolna
    pkt[full - 1] ^= 0x55;
    CHECK(improv_parse_frame(pkt, (size_t)full, &fr) == IMPROV_ERR_INVALID_RPC);
}

static void test_improv_bad_rpc(void)
{
    improv_rpc_t r;
    // Długość wewnętrzna nie zgadza się z danymi
    uint8_t a[] = {0x01, 0x05, 0x01, 'x', 0x00};
    CHECK(improv_parse_rpc(a, sizeof(a), &r) == IMPROV_ERR_INVALID_RPC);
    // Hasło wychodzi poza dane
    uint8_t b[] = {0x01, 0x04, 0x01, 'x', 0x05, 'a'};
    CHECK(improv_parse_rpc(b, sizeof(b), &r) == IMPROV_ERR_INVALID_RPC);
    // Pusta nazwa sieci
    uint8_t c[] = {0x01, 0x02, 0x00, 0x00};
    CHECK(improv_parse_rpc(c, sizeof(c), &r) == IMPROV_ERR_INVALID_RPC);
    // Zero w środku hasła
    uint8_t d[] = {0x01, 0x05, 0x01, 'x', 0x02, 'a', 0x00};
    CHECK(improv_parse_rpc(d, sizeof(d), &r) == IMPROV_ERR_INVALID_RPC);
    // Puste hasło (sieć otwarta) jest dozwolone
    uint8_t e[] = {0x01, 0x03, 0x01, 'x', 0x00};
    CHECK(improv_parse_rpc(e, sizeof(e), &r) == IMPROV_ERR_NONE);
    CHECK(strcmp(r.ssid, "x") == 0 && r.password[0] == 0);
    // Polecenie bez danych
    uint8_t f[] = {0x02, 0x00};
    CHECK(improv_parse_rpc(f, sizeof(f), &r) == IMPROV_ERR_NONE);
    CHECK(r.command == IMPROV_CMD_GET_CURRENT_STATE);
    // Za krótkie
    uint8_t g[] = {0x02};
    CHECK(improv_parse_rpc(g, sizeof(g), &r) == IMPROV_ERR_INVALID_RPC);
}

static void test_improv_not_improv(void)
{
    const char *line = "status\n";
    CHECK(improv_frame_need((const uint8_t *)line, 1) == -1);
    const char *imp = "IMPORT";
    CHECK(improv_frame_need((const uint8_t *)imp, 3) == 0);   // „IMP” jeszcze może być ramką
    CHECK(improv_frame_need((const uint8_t *)imp, 5) == -1);  // „IMPOR” już nie
}

static void test_improv_build(void)
{
    // Wynik RPC jak dla GET_DEVICE_INFO i dekodowanie tak jak w sdk-serial-js
    const char *strs[] = {"Matter2Supla Radio", "v1.2.3", "ESP32-C6", "m2s-radio-a1b2c3"};
    uint8_t data[256];
    size_t dlen = improv_build_rpc_result(data, sizeof(data), IMPROV_CMD_GET_DEVICE_INFO, strs, 4);
    CHECK(dlen > 0);
    CHECK(data[0] == IMPROV_CMD_GET_DEVICE_INFO);
    CHECK(data[1] == dlen - 2);

    uint8_t frame[300];
    size_t flen = improv_build_frame(frame, sizeof(frame), IMPROV_TYPE_RPC_RESULT, data, dlen);
    CHECK(flen == IMPROV_HEADER_LEN + dlen + 1);
    improv_frame_t fr;
    CHECK(improv_parse_frame(frame, flen, &fr) == IMPROV_ERR_NONE);
    CHECK(fr.type == IMPROV_TYPE_RPC_RESULT);

    int idx = 2;
    int i = 0;
    char got[4][64];
    while (idx < 2 + fr.data[1] && i < 4) {
        int l = fr.data[idx];
        memcpy(got[i], fr.data + idx + 1, (size_t)l);
        got[i][l] = 0;
        idx += l + 1;
        i++;
    }
    CHECK(i == 4);
    for (int k = 0; k < 4 && k < i; k++) {
        CHECK(strcmp(got[k], strs[k]) == 0);
    }

    // Pusta lista (koniec wyników skanowania)
    dlen = improv_build_rpc_result(data, sizeof(data), IMPROV_CMD_GET_WIFI_NETWORKS, NULL, 0);
    CHECK(dlen == 2 && data[1] == 0);

    // Za długie dane
    char big[300];
    memset(big, 'a', sizeof(big) - 1);
    big[sizeof(big) - 1] = 0;
    const char *bs[] = {big};
    CHECK(improv_build_rpc_result(data, sizeof(data), 1, bs, 1) == 0);
}

static void test_hex(void)
{
    uint8_t in[] = {0x00, 0x0e, 0xab, 0xff};
    char out[16];
    CHECK(m2s_hex_encode(in, 4, out, sizeof(out)));
    CHECK(strcmp(out, "000eabff") == 0);
    CHECK(!m2s_hex_encode(in, 4, out, 8));
    uint8_t back[8];
    CHECK(m2s_hex_decode("000EabFF", 8, back, sizeof(back)) == 4);
    CHECK(memcmp(back, in, 4) == 0);
    CHECK(m2s_hex_decode("abc", 3, back, sizeof(back)) == -1);
    CHECK(m2s_hex_decode("zz", 2, back, sizeof(back)) == -1);
    CHECK(m2s_hex_decode("0011223344556677889900", 22, back, sizeof(back)) == -1);
    CHECK(m2s_hex_decode("", 0, back, sizeof(back)) == 0);
}

static void test_args(void)
{
    char l1[] = "wifi \"Moja Sieć\" \"ha\\\"slo z spacją\"";
    char *argv[8];
    int argc = m2s_split_args(l1, argv, 8);
    CHECK(argc == 3);
    if (argc == 3) {
        CHECK(strcmp(argv[0], "wifi") == 0);
        CHECK(strcmp(argv[1], "Moja Sieć") == 0);
        CHECK(strcmp(argv[2], "ha\"slo z spacją") == 0);
    }
    char l2[] = "  status   ";
    argc = m2s_split_args(l2, argv, 8);
    CHECK(argc == 1 && strcmp(argv[0], "status") == 0);
    char l3[] = "wifi \"bez końca";
    CHECK(m2s_split_args(l3, argv, 8) == -1);
    char l4[] = "a b c d";
    CHECK(m2s_split_args(l4, argv, 2) == 2);
    char l5[] = "";
    CHECK(m2s_split_args(l5, argv, 8) == 0);
    char l6[] = "ot dataset active";
    argc = m2s_split_args(l6, argv, 8);
    CHECK(argc == 3 && strcmp(argv[2], "active") == 0);
    char l7[] = "wifi siec \"\"";
    argc = m2s_split_args(l7, argv, 8);
    CHECK(argc == 3 && argv[2][0] == 0);
}

static void test_bearer(void)
{
    size_t n = 0;
    const char *t = m2s_bearer_token("Bearer abc123", &n);
    CHECK(t && n == 6 && strncmp(t, "abc123", 6) == 0);
    CHECK(m2s_bearer_token("Basic abc", &n) == NULL);
    CHECK(m2s_bearer_token("Bearer ", &n) == NULL);
    CHECK(m2s_bearer_token(NULL, &n) == NULL);
}

static void test_claim(void)
{
    uint8_t h1[M2S_HASH_LEN], h2[M2S_HASH_LEN];
    memset(h1, 0x11, sizeof(h1));
    memset(h2, 0x22, sizeof(h2));
    m2s_claim_t c;

    // Bez właściciela: okno otwarte przez 600 s od startu
    m2s_claim_init(&c, false, NULL, 1000, 600000);
    CHECK(m2s_claim_window_open(&c, 1000));
    CHECK(m2s_claim_window_left_s(&c, 1000) == 600);
    CHECK(m2s_claim_check(&c, 2000, NULL) == M2S_AUTH_UNCLAIMED);
    CHECK(!m2s_claim_is_claimed(&c, 2000));

    // Pierwsze przejęcie wstępne, drugie odrzucone do czasu wygaśnięcia
    CHECK(!m2s_claim_is_pending(&c, 1999));
    CHECK(m2s_claim_begin(&c, 2000, h1, 60000) == M2S_CLAIM_OK);
    CHECK(m2s_claim_is_claimed(&c, 2001));
    CHECK(m2s_claim_is_pending(&c, 2001));
    // W czasie przejęcia wstępnego okno nadal jest otwarte (zamyka je dopiero potwierdzenie)
    CHECK(m2s_claim_window_open(&c, 2001));
    CHECK(!m2s_claim_is_pending(&c, 62000));
    CHECK(m2s_claim_begin(&c, 3000, h2, 60000) == M2S_CLAIM_BUSY);
    CHECK(m2s_claim_check(&c, 3000, h2) == M2S_AUTH_DENIED);
    CHECK(m2s_claim_check(&c, 3000, NULL) == M2S_AUTH_DENIED);

    // Brak potwierdzenia - wygasa, kolejny łącznik może przejąć
    CHECK(m2s_claim_begin(&c, 62001, h2, 60000) == M2S_CLAIM_OK);
    CHECK(m2s_claim_check(&c, 62002, h1) == M2S_AUTH_DENIED);
    CHECK(m2s_claim_check(&c, 62003, h2) == M2S_AUTH_OK_COMMIT);
    CHECK(c.claimed);
    CHECK(!m2s_claim_is_pending(&c, 62003));
    CHECK(!m2s_claim_window_open(&c, 62004));
    CHECK(m2s_claim_check(&c, 62005, h2) == M2S_AUTH_OK);
    CHECK(m2s_claim_check(&c, 62005, h1) == M2S_AUTH_DENIED);
    CHECK(m2s_claim_begin(&c, 62006, h1, 60000) == M2S_CLAIM_ALREADY);

    // Po restarcie z właścicielem okno się nie otwiera
    m2s_claim_t d;
    m2s_claim_init(&d, true, h2, 0, 600000);
    CHECK(!m2s_claim_window_open(&d, 1));
    CHECK(m2s_claim_check(&d, 1, h2) == M2S_AUTH_OK);
    m2s_claim_open_window(&d, 1, 600000);
    CHECK(!m2s_claim_window_open(&d, 2));

    // Reset z konsoli: brak właściciela i nowe okno
    m2s_claim_reset(&d, 10, 600000);
    CHECK(!d.claimed && m2s_claim_window_open(&d, 11));
    CHECK(m2s_claim_check(&d, 12, h2) == M2S_AUTH_UNCLAIMED);

    // Okno zamknięte po czasie
    m2s_claim_t e;
    m2s_claim_init(&e, false, NULL, 0, 1000);
    CHECK(m2s_claim_begin(&e, 1000, h1, 60000) == M2S_CLAIM_CLOSED);
    // Okno wyłączone (0)
    m2s_claim_init(&e, false, NULL, 0, 0);
    CHECK(!m2s_claim_window_open(&e, 0));
}

static void test_api(void)
{
    int ch = -1;
    CHECK(m2s_form_channel(M2S_FIELD_ABSENT, 0, &ch) && ch == 0);
    CHECK(m2s_form_channel(M2S_FIELD_NULL, 0, &ch) && ch == 0);
    CHECK(m2s_form_channel(M2S_FIELD_NUMBER, 11, &ch) && ch == 11);
    CHECK(m2s_form_channel(M2S_FIELD_NUMBER, 26, &ch) && ch == 26);
    CHECK(!m2s_form_channel(M2S_FIELD_NUMBER, 10, &ch));
    CHECK(!m2s_form_channel(M2S_FIELD_NUMBER, 27, &ch));
    CHECK(!m2s_form_channel(M2S_FIELD_NUMBER, 0, &ch));
    CHECK(!m2s_form_channel(M2S_FIELD_NUMBER, 15.5, &ch));
    CHECK(!m2s_form_channel(M2S_FIELD_STRING, 0, &ch));   // "15" jako tekst
    CHECK(!m2s_form_channel(M2S_FIELD_OTHER, 0, &ch));

    bool use = true;
    CHECK(m2s_form_network_name(M2S_FIELD_ABSENT, NULL, &use) && !use);
    CHECK(m2s_form_network_name(M2S_FIELD_NULL, NULL, &use) && !use);
    CHECK(m2s_form_network_name(M2S_FIELD_STRING, "Dom", &use) && use);
    CHECK(m2s_form_network_name(M2S_FIELD_STRING, "1234567890123456", &use));
    CHECK(!m2s_form_network_name(M2S_FIELD_STRING, "12345678901234567", &use));
    CHECK(!m2s_form_network_name(M2S_FIELD_STRING, "", &use));
    // 8 znaków po 2 bajty = 16 bajtów - mieści się; 9 znaków (18 bajtów) - nie
    CHECK(m2s_form_network_name(M2S_FIELD_STRING, "żżżżżżżż", &use));
    CHECK(!m2s_form_network_name(M2S_FIELD_STRING, "żżżżżżżżż", &use));
    CHECK(!m2s_form_network_name(M2S_FIELD_NUMBER, NULL, &use));
    CHECK(!m2s_form_network_name(M2S_FIELD_OTHER, NULL, &use));

    CHECK(strcmp(m2s_http_error_code(405), "method_not_allowed") == 0);
    CHECK(strcmp(m2s_http_status_line(405), "405 Method Not Allowed") == 0);
    CHECK(strcmp(m2s_http_error_code(413), "body_too_large") == 0);
    CHECK(strcmp(m2s_http_error_code(503), "busy") == 0);
    CHECK(strcmp(m2s_http_error_code(999), "internal") == 0);
    CHECK(strcmp(m2s_http_status_line(999), "500 Internal Server Error") == 0);
}

int main(void)
{
    test_improv_wifi_settings();
    test_improv_bad_rpc();
    test_improv_not_improv();
    test_improv_build();
    test_hex();
    test_args();
    test_bearer();
    test_claim();
    test_api();
    printf("%d sprawdzeń, %d błędów\n", s_checks, s_failed);
    return s_failed ? 1 : 0;
}
