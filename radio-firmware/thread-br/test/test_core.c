// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Testy na komputerze dla czystego C z components/m2s_core (Improv, hex, argumenty, przejęcie,
// Host/Origin, SHA-256/HMAC, dowód tokenu, potwierdzanie OTA).
// Uruchomienie: ./test/run-host-tests.sh

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "m2s_api.h"
#include "m2s_claim.h"
#include "m2s_improv.h"
#include "m2s_net.h"
#include "m2s_prove.h"
#include "m2s_sha256.h"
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
    uint8_t h1[M2S_HASH_LEN], h2[M2S_HASH_LEN], h3[M2S_HASH_LEN];
    memset(h1, 0x11, sizeof(h1));
    memset(h2, 0x22, sizeof(h2));
    memset(h3, 0x33, sizeof(h3));
    uint8_t pa[M2S_ADDR_LEN] = {0}, pb[M2S_ADDR_LEN] = {0}, pc[M2S_ADDR_LEN] = {0};
    pa[15] = 1;
    pb[15] = 2;
    pc[15] = 3;
    m2s_claim_t c;

    // Bez właściciela: okno otwarte przez 600 s od startu
    m2s_claim_init(&c, false, NULL, 1000, 600000);
    CHECK(m2s_claim_window_open(&c, 1000));
    CHECK(m2s_claim_window_left_s(&c, 1000) == 600);
    CHECK(m2s_claim_check(&c, 2000, NULL) == M2S_AUTH_UNCLAIMED);
    CHECK(!m2s_claim_is_claimed(&c, 2000));

    // Pudełko z siecią Thread nie daje się przejąć
    CHECK(m2s_claim_begin(&c, 2000, h1, 60000, pa, true) == M2S_CLAIM_HAS_NETWORK);
    CHECK(!m2s_claim_is_pending(&c, 2000));

    // Przejęcie wstępne
    CHECK(m2s_claim_begin(&c, 2000, h1, 60000, pa, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_is_claimed(&c, 2001));
    CHECK(m2s_claim_is_pending(&c, 2001));
    CHECK(m2s_claim_window_open(&c, 2001));   // zamyka je dopiero potwierdzenie
    CHECK(!m2s_claim_is_pending(&c, 62000));  // wygasa po 60 s
    // Ten sam adres za szybko - odrzucone; po 5 s nowy token zastępuje stary
    CHECK(m2s_claim_begin(&c, 4000, h2, 60000, pa, false) == M2S_CLAIM_RATE_LIMITED);
    CHECK(m2s_claim_begin(&c, 7000, h2, 60000, pa, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_check(&c, 7001, h1) == M2S_AUTH_DENIED);
    CHECK(m2s_claim_check(&c, 7001, NULL) == M2S_AUTH_DENIED);
    // Inne adresy dostają własne miejsca - jeden host nie blokuje okna
    CHECK(m2s_claim_begin(&c, 7002, h3, 60000, pb, false) == M2S_CLAIM_OK);
    uint8_t px[M2S_ADDR_LEN] = {0};
    px[15] = 9;
    CHECK(m2s_claim_begin(&c, 7003, h1, 60000, pc, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 7004, h1, 60000, px, false) == M2S_CLAIM_OK);
    px[15] = 10;
    CHECK(m2s_claim_begin(&c, 7005, h1, 60000, px, false) == M2S_CLAIM_BUSY);  // 4 miejsca zajęte
    // Sprawdzenie nie zmienia stanu; potwierdzenie zamyka okno i kasuje pozostałe przejęcia
    CHECK(m2s_claim_check(&c, 7010, h3) == M2S_AUTH_OK_COMMIT);
    CHECK(!c.claimed);
    CHECK(m2s_claim_check(&c, 7011, h3) == M2S_AUTH_OK_COMMIT);  // np. po nieudanym zapisie NVS
    m2s_claim_confirm(&c, h3);
    CHECK(c.claimed);
    CHECK(!m2s_claim_is_pending(&c, 7012));
    CHECK(!m2s_claim_window_open(&c, 7012));
    CHECK(m2s_claim_check(&c, 7013, h3) == M2S_AUTH_OK);
    CHECK(m2s_claim_check(&c, 7013, h2) == M2S_AUTH_DENIED);  // przejęcie innego adresu przepadło
    CHECK(m2s_claim_begin(&c, 7014, h1, 60000, pa, false) == M2S_CLAIM_ALREADY);

    // Wygasłe miejsca zwalniają się
    m2s_claim_init(&c, false, NULL, 0, 600000);
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        px[15] = (uint8_t)(20 + i);
        CHECK(m2s_claim_begin(&c, 100, h1, 60000, px, false) == M2S_CLAIM_OK);
    }
    CHECK(m2s_claim_begin(&c, 200, h2, 60000, pa, false) == M2S_CLAIM_BUSY);
    CHECK(m2s_claim_begin(&c, 60100, h2, 60000, pa, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_check(&c, 60101, h1) == M2S_AUTH_DENIED);  // stare tokeny wygasły
    // Przejęcie wstępne nie przedłuża okna: okno zamknięte, ale wydany token da się potwierdzić
    m2s_claim_init(&c, false, NULL, 0, 10000);
    CHECK(m2s_claim_begin(&c, 9000, h1, 60000, pa, false) == M2S_CLAIM_OK);
    CHECK(!m2s_claim_window_open(&c, 10000));
    CHECK(m2s_claim_begin(&c, 15000, h2, 60000, pb, false) == M2S_CLAIM_CLOSED);
    CHECK(m2s_claim_check(&c, 20000, h1) == M2S_AUTH_OK_COMMIT);
    CHECK(m2s_claim_check(&c, 70000, h1) == M2S_AUTH_UNCLAIMED);  // po 60 s już nie

    // Po restarcie z właścicielem okno się nie otwiera
    m2s_claim_t d;
    m2s_claim_init(&d, true, h2, 0, 600000);
    CHECK(!m2s_claim_window_open(&d, 1));
    CHECK(m2s_claim_check(&d, 1, h2) == M2S_AUTH_OK);
    m2s_claim_open_window(&d, 1, 600000);
    CHECK(!m2s_claim_window_open(&d, 2));

    // Reset: brak właściciela i nowe okno
    m2s_claim_reset(&d, 10, 600000);
    CHECK(!d.claimed && m2s_claim_window_open(&d, 11));
    CHECK(m2s_claim_check(&d, 12, h2) == M2S_AUTH_UNCLAIMED);

    // Okno zamknięte po czasie
    m2s_claim_t e;
    m2s_claim_init(&e, false, NULL, 0, 1000);
    CHECK(m2s_claim_begin(&e, 1000, h1, 60000, pa, false) == M2S_CLAIM_CLOSED);
    // Okno wyłączone (0)
    m2s_claim_init(&e, false, NULL, 0, 0);
    CHECK(!m2s_claim_window_open(&e, 0));
}

static bool hex_eq(const uint8_t *b, size_t n, const char *hex)
{
    char out[129];
    m2s_hex_encode(b, n, out, sizeof(out));
    return strcmp(out, hex) == 0;
}

static void test_sha256(void)
{
    uint8_t d[32];
    m2s_sha256("", 0, d);
    CHECK(hex_eq(d, 32, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"));
    m2s_sha256("abc", 3, d);
    CHECK(hex_eq(d, 32, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"));
    const char *two = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    m2s_sha256(two, strlen(two), d);
    CHECK(hex_eq(d, 32, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"));
    // Dane podawane po kawałku (granice bloków)
    m2s_sha256_t c;
    m2s_sha256_init(&c);
    for (int i = 0; i < 1000; i++) {
        m2s_sha256_update(&c, "a", 1);
    }
    m2s_sha256_final(&c, d);
    CHECK(hex_eq(d, 32, "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3"));

    // RFC 4231, przypadki 1, 2 i 6 (klucz dłuższy niż blok)
    uint8_t k1[20];
    memset(k1, 0x0b, sizeof(k1));
    m2s_hmac_sha256(k1, sizeof(k1), "Hi There", 8, d);
    CHECK(hex_eq(d, 32, "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"));
    m2s_hmac_sha256((const uint8_t *)"Jefe", 4, "what do ya want for nothing?", 28, d);
    CHECK(hex_eq(d, 32, "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"));
    uint8_t k6[131];
    memset(k6, 0xaa, sizeof(k6));
    const char *m6 = "Test Using Larger Than Block-Size Key - Hash Key First";
    m2s_hmac_sha256(k6, sizeof(k6), m6, strlen(m6), d);
    CHECK(hex_eq(d, 32, "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"));
}

static void test_prove(void)
{
    char n[M2S_PROVE_NONCE_MAX + 1];
    CHECK(m2s_prove_nonce("000102030405060708090a0b0c0d0e0f", n, sizeof(n)));
    CHECK(m2s_prove_nonce("FFEEDDCCBBAA99887766554433221100ffeeddccbbaa99887766554433221100", n, sizeof(n)));
    CHECK(strcmp(n, "ffeeddccbbaa99887766554433221100ffeeddccbbaa99887766554433221100") == 0);
    CHECK(!m2s_prove_nonce("000102030405060708090a0b0c0d0e", n, sizeof(n)));    // 30 znaków
    CHECK(!m2s_prove_nonce("000102030405060708090a0b0c0d0e0f0", n, sizeof(n)));  // nieparzysta
    CHECK(!m2s_prove_nonce("000102030405060708090a0b0c0d0e0g", n, sizeof(n)));
    CHECK(!m2s_prove_nonce("00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff00", n, sizeof(n)));
    CHECK(!m2s_prove_nonce(NULL, n, sizeof(n)));
    CHECK(!m2s_prove_nonce("000102030405060708090a0b0c0d0e0f", n, 10));

    // Wektor kontrolny (ten sam w README): skrót tokenu jak w NVS, potem HMAC
    const char *tok = "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff";
    uint8_t key[32];
    m2s_sha256(tok, strlen(tok), key);
    CHECK(hex_eq(key, 32, "2a8abfa8cb9906290437854193ca6bca41d4d4e26d1d454bd66a35158095e737"));
    char proof[M2S_PROVE_HEX_LEN + 1];
    m2s_prove_compute(key, "a1b2c3d4e5f6", "000102030405060708090a0b0c0d0e0f", proof);
    CHECK(strcmp(proof, "d2f4aa15096ca721ce14d8bc14ab4c6618e1a4e3f2ff83395940bc708c847556") == 0);
    CHECK(m2s_prove_nonce("FFEEDDCCBBAA99887766554433221100ffeeddccbbaa99887766554433221100", n, sizeof(n)));
    m2s_prove_compute(key, "a1b2c3d4e5f6", n, proof);
    CHECK(strcmp(proof, "7bf09a8a3474bb5dc0ce51bba5abbc7be8535df3a407448062957ddbf7a88fa4") == 0);
}

static void test_net(void)
{
    uint8_t a[16];
    CHECK(m2s_parse_ip4("192.168.1.5", 11, a) && a[0] == 192 && a[3] == 5);
    CHECK(m2s_parse_ip4("0.0.0.0", 7, a));
    CHECK(!m2s_parse_ip4("192.168.1", 9, a));
    CHECK(!m2s_parse_ip4("192.168.1.256", 13, a));
    CHECK(!m2s_parse_ip4("192.168.01.5", 12, a));
    CHECK(!m2s_parse_ip4("192.168.1.5.", 12, a));
    CHECK(!m2s_parse_ip4("1.2.3.4.5", 9, a));
    CHECK(!m2s_parse_ip4("1..3.4", 6, a));

    CHECK(m2s_parse_ip6("::", 2, a) && a[0] == 0 && a[15] == 0);
    CHECK(m2s_parse_ip6("::1", 3, a) && a[15] == 1 && a[14] == 0);
    CHECK(m2s_parse_ip6("fe80::1", 7, a) && a[0] == 0xfe && a[1] == 0x80 && a[15] == 1);
    CHECK(m2s_parse_ip6("FE80::A:b", 9, a) && a[13] == 0x0a && a[15] == 0x0b);
    const char *full = "2001:db8:0:0:0:0:0:1";
    CHECK(m2s_parse_ip6(full, strlen(full), a) && a[1] == 0x01 && a[3] == 0xb8 && a[15] == 1);
    const char *v4 = "::ffff:192.168.1.5";
    CHECK(m2s_parse_ip6(v4, strlen(v4), a) && a[10] == 0xff && a[11] == 0xff && a[12] == 192 && a[15] == 5);
    CHECK(m2s_parse_ip6("1::", 3, a) && a[1] == 1 && a[15] == 0);
    CHECK(!m2s_parse_ip6(":1", 2, a));
    CHECK(!m2s_parse_ip6("1:", 2, a));
    CHECK(!m2s_parse_ip6("1::2::3", 7, a));
    CHECK(!m2s_parse_ip6("12345::", 7, a));
    CHECK(!m2s_parse_ip6("1:2:3:4:5:6:7", 13, a));
    CHECK(!m2s_parse_ip6("1:2:3:4:5:6:7:8:9", 17, a));
    CHECK(!m2s_parse_ip6("1:2:3:4:5:6:7:8::", 17, a));
    CHECK(!m2s_parse_ip6("g::1", 4, a));
    CHECK(!m2s_parse_ip6("", 0, a));
    CHECK(!m2s_parse_ip6("1.2.3.4", 7, a));

    m2s_net_ids_t ids = {.hostname = "m2s-radio-a1b2c3", .port = 80, .has_ip4 = true, .ip4 = {192, 168, 1, 5}};
    m2s_parse_ip6("fe80::1234:56ff:fe78:9abc", strlen("fe80::1234:56ff:fe78:9abc"), ids.ip6[0]);
    m2s_parse_ip6("fd00::5", 7, ids.ip6[1]);
    ids.ip6_count = 2;

    CHECK(m2s_host_ok("192.168.1.5", &ids));
    CHECK(m2s_host_ok("192.168.1.5:80", &ids));
    CHECK(!m2s_host_ok("192.168.1.5:8080", &ids));
    CHECK(!m2s_host_ok("192.168.1.5:", &ids));
    CHECK(!m2s_host_ok("192.168.1.6", &ids));
    CHECK(!m2s_host_ok("192.168.1.5.nip.io", &ids));
    CHECK(m2s_host_ok("m2s-radio-a1b2c3.local", &ids));
    CHECK(m2s_host_ok("M2S-Radio-A1B2C3.LOCAL.", &ids));
    CHECK(m2s_host_ok("m2s-radio-a1b2c3.local:80", &ids));
    CHECK(m2s_host_ok("m2s-radio-a1b2c3", &ids));
    CHECK(!m2s_host_ok("m2s-radio-a1b2c3.local.evil.com", &ids));
    CHECK(!m2s_host_ok("evil.com", &ids));
    CHECK(!m2s_host_ok("m2s-radio-a1b2c3.locals", &ids));
    CHECK(!m2s_host_ok("x2s-radio-a1b2c3.local", &ids));
    CHECK(m2s_host_ok("[fe80::1234:56ff:fe78:9abc]", &ids));
    CHECK(m2s_host_ok("[fe80::1234:56ff:fe78:9abc%25wlan0]:80", &ids));
    CHECK(m2s_host_ok("[FE80:0:0:0:1234:56FF:FE78:9ABC%eth0]", &ids));
    CHECK(m2s_host_ok("[fd00::5]:80", &ids));
    CHECK(!m2s_host_ok("[fd00::6]", &ids));
    CHECK(!m2s_host_ok("[fd00::5]:81", &ids));
    CHECK(!m2s_host_ok("[fd00::5]x", &ids));
    CHECK(!m2s_host_ok("[fd00::5", &ids));
    CHECK(!m2s_host_ok("fd00::5", &ids));
    CHECK(!m2s_host_ok("", &ids));
    CHECK(!m2s_host_ok(NULL, &ids));
    // Bez adresu IPv4 (np. tuż po utracie Wi-Fi) adres IPv4 nie przechodzi
    ids.has_ip4 = false;
    CHECK(!m2s_host_ok("192.168.1.5", &ids));
    CHECK(!m2s_host_ok("0.0.0.0", &ids));
    ids.has_ip4 = true;

    CHECK(m2s_origin_ok("http://192.168.1.5", &ids));
    CHECK(m2s_origin_ok("HTTP://m2s-radio-a1b2c3.local", &ids));
    CHECK(m2s_origin_ok("http://[fd00::5]:80", &ids));
    CHECK(m2s_origin_ok("http://192.168.1.5/", &ids));
    CHECK(!m2s_origin_ok("https://192.168.1.5", &ids));
    CHECK(!m2s_origin_ok("http://evil.com", &ids));
    CHECK(!m2s_origin_ok("http://192.168.1.5.evil.com", &ids));
    CHECK(!m2s_origin_ok("http://evil.com@192.168.1.5", &ids));
    CHECK(!m2s_origin_ok("http://192.168.1.5/x", &ids));
    CHECK(!m2s_origin_ok("null", &ids));
    CHECK(!m2s_origin_ok("http://", &ids));
    CHECK(!m2s_origin_ok(NULL, &ids));
}

static void test_guards(void)
{
    const char *flat = "{\"channel\": 15, \"network_name\": \"[[[[[[\"}";
    CHECK(m2s_json_depth_ok(flat, strlen(flat), 4));
    const char *esc = "{\"a\": \"\\\"[[[[[[\"}";
    CHECK(m2s_json_depth_ok(esc, strlen(esc), 4));
    CHECK(m2s_json_depth_ok("[[[[]]]]", 8, 4));
    CHECK(!m2s_json_depth_ok("[[[[[]]]]]", 10, 4));
    CHECK(!m2s_json_depth_ok("{\"a\":{\"a\":{\"a\":{\"a\":{}}}}}", 26, 4));
    CHECK(m2s_json_depth_ok("[][][][][][]", 12, 1));
    char deep[1024];
    memset(deep, '[', sizeof(deep));
    CHECK(!m2s_json_depth_ok(deep, sizeof(deep), 4));

    m2s_rate_t r = {0};
    int ok = 0;
    for (int i = 0; i < 20; i++) {
        ok += m2s_rate_take(&r, 1000, 10, 500);
    }
    CHECK(ok == 10);
    CHECK(!m2s_rate_take(&r, 1499, 10, 500));
    CHECK(m2s_rate_take(&r, 1500, 10, 500));
    CHECK(!m2s_rate_take(&r, 1600, 10, 500));
    ok = 0;
    for (int i = 0; i < 20; i++) {
        ok += m2s_rate_take(&r, 100000, 10, 500);
    }
    CHECK(ok == 10);  // nie więcej niż pojemność po długiej przerwie

    // Potwierdzanie OTA: min 60 s, próba 180 s, termin 600 s
    const int64_t MU = 60000, SOAK = 180000, DL = 600000;
    m2s_ota_inputs_t in = {.now_ms = 30000, .local_ok = true, .wifi_configured = true,
                           .wifi_up_since_ms = 5000, .owner_request_seen = true};
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_WAIT);      // za wcześnie
    in.now_ms = 60000;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_CONFIRM);   // Wi-Fi + zapytanie właściciela
    in.owner_request_seen = false;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_WAIT);
    in.now_ms = 185000;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_CONFIRM);   // 180 s ciągłego Wi-Fi
    in.wifi_up_since_ms = 100000;                                    // połączenie zerwane i odnowione
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_WAIT);
    in.local_ok = false;
    in.owner_request_seen = true;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_WAIT);      // stos Thread nie odpowiada
    in.local_ok = true;
    in.owner_request_seen = false;
    in.wifi_up_since_ms = -1;
    in.now_ms = 599999;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_WAIT);
    in.now_ms = 600000;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_ROLLBACK);  // Wi-Fi ustawione, a sieci brak
    // Wi-Fi nieustawione: potwierdzenie po próbie, nigdy wycofanie z powodu braku sieci
    in.wifi_configured = false;
    in.now_ms = 100000;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_WAIT);
    in.now_ms = 180000;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_CONFIRM);
    in.now_ms = 900000;
    CHECK(m2s_ota_decide(&in, MU, SOAK, DL) == M2S_OTA_CONFIRM);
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
    CHECK(strcmp(m2s_http_error_code(421), "bad_host") == 0);
    CHECK(strcmp(m2s_http_status_line(429), "429 Too Many Requests") == 0);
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
    test_sha256();
    test_prove();
    test_net();
    test_guards();
    printf("%d sprawdzeń, %d błędów\n", s_checks, s_failed);
    return s_failed ? 1 : 0;
}
