// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Testy na komputerze dla czystego C z components/m2s_core (Improv, hex, argumenty, przejęcie,
// Host/Origin, SHA-256/HMAC, potwierdzanie OTA, strumień Spinel pudełka Zigbee) i części main/ z atrapami.
// Uruchomienie: ./test/run-host-tests.sh

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../main/antenna_trial.h"
#include "../main/zncp_form.h"
#include "../main/zncp_join.h"
#include "../main/zncp_keys.h"
#include "../main/zncp_tx.h"
#include "esp_ieee802154_util.h"
#include "ezbee/nwk.h"
#include "m2s_api.h"
#include "m2s_claim.h"
#include "m2s_fw.h"
#include "m2s_improv.h"
#include "m2s_net.h"
#include "m2s_sha256.h"
#include "m2s_spinel.h"
#include "m2s_util.h"
#include "m2s_zncp.h"
#include "nvs.h"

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

static void test_copy_field(void)
{
    // Nazwa sieci z 32 bajtów i klucz PSK z 64 znaków mieszczą się w całości (strlcpy obcinał ostatni znak).
    uint8_t ssid[32], pass[64];
    char name[33], psk[65];
    memset(name, 'n', 32);
    name[32] = 0;
    memset(psk, 'a', 64);
    psk[64] = 0;
    CHECK(m2s_copy_field(ssid, sizeof(ssid), name) && memcmp(ssid, name, 32) == 0);
    CHECK(m2s_copy_field(pass, sizeof(pass), psk) && memcmp(pass, psk, 64) == 0);
    CHECK(m2s_copy_field(ssid, sizeof(ssid), "Dom") && memcmp(ssid, "Dom\0\0", 5) == 0 && ssid[31] == 0);
    char longer[34];
    memset(longer, 'x', 33);
    longer[33] = 0;
    CHECK(!m2s_copy_field(ssid, sizeof(ssid), longer) && ssid[0] == 0);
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
    // Adresy IPv4 klientów (::ffff:10.0.0.x)
    pa[10] = pa[11] = pb[10] = pb[11] = pc[10] = pc[11] = 0xff;
    pa[12] = pb[12] = pc[12] = 10;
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
    px[10] = px[11] = 0xff;
    px[12] = 10;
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

    // IPv6: adresy z tej samej /64 to jeden klient (adresy tymczasowe nie zajmą wszystkich miejsc)
    m2s_claim_init(&c, false, NULL, 0, 600000);
    uint8_t v6a[M2S_ADDR_LEN] = {0x20, 0x01, 0x0d, 0xb8, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1};
    uint8_t v6b[M2S_ADDR_LEN] = {0x20, 0x01, 0x0d, 0xb8, 0, 0, 0, 1, 0xaa, 0xbb, 0, 0, 0, 0, 0, 2};
    uint8_t v6c[M2S_ADDR_LEN] = {0x20, 0x01, 0x0d, 0xb8, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 1};
    CHECK(m2s_claim_begin(&c, 100, h1, 60000, v6a, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 200, h2, 60000, v6b, false) == M2S_CLAIM_RATE_LIMITED);
    CHECK(m2s_claim_begin(&c, 300, h2, 60000, v6c, false) == M2S_CLAIM_OK);
    // IPv4 (::ffff:a.b.c.d): liczy się pełny adres, nie /64
    uint8_t v4a[M2S_ADDR_LEN] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff, 192, 168, 1, 10};
    uint8_t v4b[M2S_ADDR_LEN] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff, 192, 168, 1, 11};
    CHECK(m2s_claim_begin(&c, 400, h1, 60000, v4a, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 500, h1, 60000, v4b, false) == M2S_CLAIM_OK);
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

static void set_v6(uint8_t a[M2S_ADDR_LEN], uint16_t net, uint16_t iid)
{
    static const uint8_t base[M2S_ADDR_LEN] = {0x20, 0x01, 0x0d, 0xb8};
    memcpy(a, base, M2S_ADDR_LEN);
    a[6] = (uint8_t)(net >> 8);
    a[7] = (uint8_t)net;
    a[14] = (uint8_t)(iid >> 8);
    a[15] = (uint8_t)iid;
}

static void set_v4(uint8_t a[M2S_ADDR_LEN], uint8_t last)
{
    memset(a, 0, M2S_ADDR_LEN);
    a[10] = a[11] = 0xff;
    a[12] = 10;
    a[15] = last;
}

static int used_slots(const m2s_claim_t *c)
{
    int n = 0;
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        n += c->slots[i].used;
    }
    return n;
}

// Próby zajęcia albo przejęcia miejsc przez napastnika w LAN.
static void test_claim_adversarial(void)
{
    uint8_t h[8][M2S_HASH_LEN];
    for (int i = 0; i < 8; i++) {
        memset(h[i], 0x40 + i, M2S_HASH_LEN);
    }
    uint8_t a[M2S_ADDR_LEN], b[M2S_ADDR_LEN];
    m2s_claim_t c;

    // 1. Tysiące adresów z jednej /64 (adresy tymczasowe, losowe IID) to jedno miejsce; co 5 s
    //    nowy token zastępuje poprzedni, ale reszta miejsc zostaje wolna dla innych.
    m2s_claim_init(&c, false, NULL, 0, 600000);
    int ok = 0, limited = 0;
    for (int i = 0; i < 2000; i++) {
        set_v6(a, 1, (uint16_t)(i * 7919));
        m2s_claim_result_t r = m2s_claim_begin(&c, 1000 + (int64_t)i * 100, h[0], 60000, a, false);
        ok += r == M2S_CLAIM_OK;
        limited += r == M2S_CLAIM_RATE_LIMITED;
    }
    CHECK(used_slots(&c) == 1);
    CHECK(ok == 40 && limited == 1960);  // 200 s co 100 ms: nowy token najwyżej co 5 s
    for (int i = 0; i < M2S_CLAIM_SLOTS - 1; i++) {
        set_v4(b, (uint8_t)(1 + i));
        CHECK(m2s_claim_begin(&c, 201000, h[1 + i], 60000, b, false) == M2S_CLAIM_OK);
    }
    CHECK(used_slots(&c) == M2S_CLAIM_SLOTS);

    // 2. Cztery różne /64 zajmują wszystkie miejsca; piąta dostaje BUSY, ale adres z /64,
    //    która już ma miejsce, nie jest blokowany (po 5 s zastępuje własny token).
    m2s_claim_init(&c, false, NULL, 0, 600000);
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        set_v6(a, (uint16_t)(10 + i), 1);
        CHECK(m2s_claim_begin(&c, 100, h[i], 60000, a, false) == M2S_CLAIM_OK);
    }
    set_v6(a, 99, 1);
    CHECK(m2s_claim_begin(&c, 200, h[5], 60000, a, false) == M2S_CLAIM_BUSY);
    set_v6(a, 10, 0xbeef);
    CHECK(m2s_claim_begin(&c, 200, h[5], 60000, a, false) == M2S_CLAIM_RATE_LIMITED);
    CHECK(m2s_claim_begin(&c, 5100, h[5], 60000, a, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_check(&c, 5101, h[0]) == M2S_AUTH_DENIED);  // zastąpiony token przepadł
    CHECK(m2s_claim_check(&c, 5101, h[5]) == M2S_AUTH_OK_COMMIT);
    CHECK(m2s_claim_check(&c, 5101, h[1]) == M2S_AUTH_OK_COMMIT);

    // 3. Zastąpienie przed potwierdzeniem: zatwierdzić da się tylko nowy token.
    m2s_claim_init(&c, false, NULL, 0, 600000);
    set_v4(a, 7);
    CHECK(m2s_claim_begin(&c, 100, h[0], 60000, a, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 5100, h[1], 60000, a, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_check(&c, 5200, h[0]) == M2S_AUTH_DENIED);
    CHECK(m2s_claim_check(&c, 5200, h[1]) == M2S_AUTH_OK_COMMIT);
    // ... a przez 5 s po wydaniu nikt z tego samego adresu (ani /64) go nie zastąpi
    CHECK(m2s_claim_begin(&c, 10099, h[2], 60000, a, false) == M2S_CLAIM_RATE_LIMITED);

    // 4. IPv4 i IPv6 z zerową /64 to różni klienci, w obie strony (::ffff:a.b.c.d też zaczyna
    //    się ośmioma zerami). Dawniej `::1` w miejscu blokował wszystkie adresy IPv4.
    m2s_claim_init(&c, false, NULL, 0, 600000);
    uint8_t z6[M2S_ADDR_LEN] = {0};
    z6[15] = 1;  // ::1
    set_v4(a, 1);
    CHECK(m2s_claim_begin(&c, 100, h[0], 60000, z6, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 101, h[1], 60000, a, false) == M2S_CLAIM_OK);
    set_v4(a, 2);
    CHECK(m2s_claim_begin(&c, 102, h[2], 60000, a, false) == M2S_CLAIM_OK);
    CHECK(used_slots(&c) == 3);
    m2s_claim_init(&c, false, NULL, 0, 600000);
    set_v4(a, 1);
    CHECK(m2s_claim_begin(&c, 100, h[0], 60000, a, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 101, h[1], 60000, z6, false) == M2S_CLAIM_OK);
    // Zera (nieudany getpeername) i `::1` dzielą jedno miejsce - celowo, to jedna „nieznana” grupa.
    uint8_t zero[M2S_ADDR_LEN] = {0};
    CHECK(m2s_claim_begin(&c, 102, h[2], 60000, zero, false) == M2S_CLAIM_RATE_LIMITED);
    // IPv4: każdy adres osobno, także sąsiednie
    for (int i = 0; i < 2; i++) {
        set_v4(b, (uint8_t)(100 + i));
        CHECK(m2s_claim_begin(&c, 103, h[3 + i], 60000, b, false) == M2S_CLAIM_OK);
    }
    set_v4(b, 102);
    CHECK(m2s_claim_begin(&c, 104, h[5], 60000, b, false) == M2S_CLAIM_BUSY);

    // 5. Adresy link-local (fe80::/64) wszystkich hostów to jedna grupa (znane ograniczenie:
    //    hosty w tej samej /64 dzielą miejsce, więc łącznik powinien przejmować pudełko po IPv4).
    m2s_claim_init(&c, false, NULL, 0, 600000);
    uint8_t ll1[M2S_ADDR_LEN] = {0xfe, 0x80, 0, 0, 0, 0, 0, 0, 0x02, 0x11, 0x22, 0xff, 0xfe, 0x33, 0x44, 0x55};
    uint8_t ll2[M2S_ADDR_LEN] = {0xfe, 0x80, 0, 0, 0, 0, 0, 0, 0x02, 0xaa, 0xbb, 0xff, 0xfe, 0xcc, 0xdd, 0xee};
    CHECK(m2s_claim_begin(&c, 100, h[0], 60000, ll1, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 200, h[1], 60000, ll2, false) == M2S_CLAIM_RATE_LIMITED);
    // ULA tego samego hosta to inna /64 - osobne miejsce
    uint8_t ula[M2S_ADDR_LEN] = {0xfd, 0x12, 0x34, 0x56, 0x78, 0x9a, 0, 1, 0x02, 0x11, 0x22, 0xff, 0xfe, 0x33, 0x44, 0x55};
    CHECK(m2s_claim_begin(&c, 300, h[2], 60000, ula, false) == M2S_CLAIM_OK);

    // 6. Wygasanie: miejsce wraca po `pending_ms`, granica dokładnie w until_ms; wygasły token
    //    nie zatwierdza; wygaśnięcie nie omija ograniczenia częstotliwości nowego klienta.
    m2s_claim_init(&c, false, NULL, 0, 600000);
    for (int i = 0; i < M2S_CLAIM_SLOTS; i++) {
        set_v4(b, (uint8_t)(1 + i));
        CHECK(m2s_claim_begin(&c, 1000, h[i], 60000, b, false) == M2S_CLAIM_OK);
    }
    set_v4(a, 50);
    CHECK(m2s_claim_begin(&c, 60999, h[5], 60000, a, false) == M2S_CLAIM_BUSY);
    CHECK(m2s_claim_check(&c, 60999, h[0]) == M2S_AUTH_OK_COMMIT);
    CHECK(m2s_claim_check(&c, 61000, h[0]) == M2S_AUTH_UNCLAIMED);
    CHECK(m2s_claim_begin(&c, 61000, h[5], 60000, a, false) == M2S_CLAIM_OK);
    CHECK(used_slots(&c) == 1);
    set_v4(b, 1);  // ten sam klient co wygasły - nie jest ograniczany starym issued_ms
    CHECK(m2s_claim_begin(&c, 61001, h[6], 60000, b, false) == M2S_CLAIM_OK);

    // 7. Po potwierdzeniu jednego wszystkie pozostałe przepadają; brak tokenu i pusty token nie
    //    zatwierdzają; zatwierdzenie zamyka okno, więc nowe przejęcie zwraca ALREADY.
    m2s_claim_init(&c, false, NULL, 0, 600000);
    set_v4(a, 1);
    set_v4(b, 2);
    CHECK(m2s_claim_begin(&c, 100, h[0], 60000, a, false) == M2S_CLAIM_OK);
    CHECK(m2s_claim_begin(&c, 100, h[1], 60000, b, false) == M2S_CLAIM_OK);
    uint8_t zeros[M2S_HASH_LEN] = {0};
    CHECK(m2s_claim_check(&c, 101, NULL) == M2S_AUTH_DENIED);
    CHECK(m2s_claim_check(&c, 101, zeros) == M2S_AUTH_DENIED);
    m2s_claim_confirm(&c, h[1]);
    CHECK(used_slots(&c) == 0);
    CHECK(m2s_claim_check(&c, 102, h[0]) == M2S_AUTH_DENIED);
    CHECK(m2s_claim_check(&c, 102, h[1]) == M2S_AUTH_OK);
    CHECK(m2s_claim_begin(&c, 103, h[2], 60000, a, false) == M2S_CLAIM_ALREADY);
    CHECK(m2s_claim_begin(&c, 103, h[2], 60000, b, true) == M2S_CLAIM_ALREADY);

    // 8. Pudełko z siecią Thread: żadne miejsce się nie zajmuje (także przy BUSY nic nie wycieka).
    m2s_claim_init(&c, false, NULL, 0, 600000);
    for (int i = 0; i < 10; i++) {
        set_v4(a, (uint8_t)i);
        CHECK(m2s_claim_begin(&c, 100 + i, h[0], 60000, a, true) == M2S_CLAIM_HAS_NETWORK);
    }
    CHECK(used_slots(&c) == 0);
}

static void test_fw(void)
{
    // CRC32 jak zlib.crc32
    CHECK(m2s_crc32((const uint8_t *)"123456789", 9) == 0xCBF43926U);
    CHECK(m2s_crc32((const uint8_t *)"", 0) == 0);

    // Numer bezpieczeństwa
    uint8_t d[16] = {0x4D, 0x32, 0x53, 0x56, 5, 0, 0, 0};
    uint32_t v = 99;
    CHECK(m2s_fw_check_secver(d, sizeof(d), 5, &v) == M2S_FW_OK && v == 5);
    CHECK(m2s_fw_check_secver(d, sizeof(d), 1, &v) == M2S_FW_OK);
    CHECK(m2s_fw_check_secver(d, sizeof(d), 6, &v) == M2S_FW_TOO_OLD && v == 5);
    d[5] = 1;  // 261
    CHECK(m2s_fw_check_secver(d, sizeof(d), 256, &v) == M2S_FW_OK && v == 261);
    CHECK(m2s_fw_check_secver(d, 7, 0, &v) == M2S_FW_NO_SECVER);   // za krótko
    CHECK(m2s_fw_check_secver(NULL, 16, 0, &v) == M2S_FW_NO_SECVER);
    d[0] = 0;  // brak opisu (starszy firmware) - odrzucany nawet przy progu 0
    CHECK(m2s_fw_check_secver(d, sizeof(d), 0, &v) == M2S_FW_NO_SECVER && v == 0);
    CHECK(sizeof(m2s_fw_desc_t) == 16);

    // Blok podpisu SBV2
    static uint8_t sec[M2S_SBV2_CHECK_LEN];
    memset(sec, 0x5A, sizeof(sec));
    sec[0] = 0xE7;
    sec[1] = 0x02;
    uint32_t crc = m2s_crc32(sec, 1196);
    sec[1196] = (uint8_t)crc;
    sec[1197] = (uint8_t)(crc >> 8);
    sec[1198] = (uint8_t)(crc >> 16);
    sec[1199] = (uint8_t)(crc >> 24);
    CHECK(m2s_fw_has_sbv2_sector(65536 * 20, sec, sizeof(sec)));
    CHECK(!m2s_fw_has_sbv2_sector(65536 * 20 + 16, sec, sizeof(sec)));  // niewyrównany
    CHECK(!m2s_fw_has_sbv2_sector(4096, sec, sizeof(sec)));             // sam sektor podpisu
    CHECK(!m2s_fw_has_sbv2_sector(65536, sec, sizeof(sec) - 1));
    CHECK(!m2s_fw_has_sbv2_sector(65536, NULL, sizeof(sec)));
    sec[1] = 0x03;  // ECDSA v2 - CRC obejmuje bajt wersji, więc trzeba przeliczyć
    CHECK(!m2s_fw_has_sbv2_sector(65536, sec, sizeof(sec)));
    crc = m2s_crc32(sec, 1196);
    sec[1196] = (uint8_t)crc;
    sec[1197] = (uint8_t)(crc >> 8);
    sec[1198] = (uint8_t)(crc >> 16);
    sec[1199] = (uint8_t)(crc >> 24);
    CHECK(m2s_fw_has_sbv2_sector(65536, sec, sizeof(sec)));
    sec[1] = 0x01;
    CHECK(!m2s_fw_has_sbv2_sector(65536, sec, sizeof(sec)));
    sec[1] = 0x03;
    sec[0] = 0xE6;
    CHECK(!m2s_fw_has_sbv2_sector(65536, sec, sizeof(sec)));
    sec[0] = 0xE7;
    sec[500] ^= 1;  // uszkodzony blok
    CHECK(!m2s_fw_has_sbv2_sector(65536, sec, sizeof(sec)));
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

    ids.port = 443;
    CHECK(m2s_host_ok("192.168.1.5:443", &ids));
    CHECK(!m2s_host_ok("192.168.1.5:80", &ids));
    CHECK(m2s_origin_ok("https://192.168.1.5", &ids));
    CHECK(m2s_origin_ok("HTTPS://m2s-radio-a1b2c3.local", &ids));
    CHECK(m2s_origin_ok("https://[fd00::5]:443", &ids));
    CHECK(m2s_origin_ok("https://192.168.1.5/", &ids));
    CHECK(!m2s_origin_ok("http://192.168.1.5", &ids));
    CHECK(!m2s_origin_ok("https://evil.com", &ids));
    CHECK(!m2s_origin_ok("https://192.168.1.5.evil.com", &ids));
    CHECK(!m2s_origin_ok("https://evil.com@192.168.1.5", &ids));
    CHECK(!m2s_origin_ok("https://192.168.1.5/x", &ids));
    CHECK(!m2s_origin_ok("https://192.168.1.5:80", &ids));
    CHECK(!m2s_origin_ok("null", &ids));
    CHECK(!m2s_origin_ok("https://", &ids));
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

// Dekoder HDLC jak w OpenThread (src/lib/hdlc/hdlc.cpp): FCS liczone po treści i polu FCS ma dać 0xF0B8.
static size_t hdlc_decode(const uint8_t *in, size_t n, uint8_t *out, size_t cap, int *fcs_ok)
{
    size_t pos = 0;
    int esc = 0;
    uint16_t fcs = 0xffff;
    *fcs_ok = 0;
    for (size_t i = 1; i < n; i++) {
        uint8_t b = in[i];
        if (b == 0x7e) {
            *fcs_ok = (fcs == 0xf0b8) && pos >= 2;
            return pos >= 2 ? pos - 2 : 0;
        }
        if (b == 0x7d) {
            esc = 1;
            continue;
        }
        if (esc) {
            b ^= 0x20;
            esc = 0;
        }
        if (pos < cap) {
            out[pos++] = b;
        }
        fcs ^= b;
        for (int k = 0; k < 8; k++) {
            fcs = (fcs & 1) ? (uint16_t)((fcs >> 1) ^ 0x8408) : (uint16_t)(fcs >> 1);
        }
    }
    return 0;
}

static void test_spinel(void)
{
    // FCS: wektor CRC-16/X.25 „123456789” = 0x906E.
    CHECK(m2s_hdlc_fcs((const uint8_t *)"123456789", 9) == 0x906e);

    uint8_t out[64];
    size_t n = m2s_spinel_reset_stack_frame(out, sizeof(out));
    static const uint8_t reset[] = {0x7e, 0x80, 0x01, 0x02, 0xea, 0xf0, 0x7e};
    CHECK(n == sizeof(reset) && memcmp(out, reset, n) == 0);
    CHECK(m2s_spinel_reset_stack_frame(out, 6) == 0);

    // Znaki ucieczki: wszystkie pięć i dekodowanie z poprawnym FCS.
    static const uint8_t raw[] = {0x7e, 0x7d, 0x11, 0x13, 0xf8, 0x00, 0xff, 0x20};
    n = m2s_hdlc_encode(raw, sizeof(raw), out, sizeof(out));
    CHECK(n > sizeof(raw) + 4);
    int escapes = 0;
    for (size_t i = 1; i + 1 < n; i++) {
        CHECK(out[i] != 0x7e);
        escapes += out[i] == 0x7d;
    }
    CHECK(escapes >= 5);
    uint8_t back[64];
    int ok = 0;
    size_t m = hdlc_decode(out, n, back, sizeof(back), &ok);
    CHECK(ok && m == sizeof(raw) && memcmp(back, raw, m) == 0);
    for (size_t cap = 0; cap < n; cap++) {
        CHECK(m2s_hdlc_encode(raw, sizeof(raw), out, cap) == 0);
    }

    // Bufor cykliczny: wszystko albo nic, zawijanie, ciągłe fragmenty.
    uint8_t store[8];
    m2s_ring_t r;
    m2s_ring_init(&r, store, sizeof(store));
    const uint8_t *p = NULL;
    CHECK(m2s_ring_peek(&r, &p) == 0 && p == NULL);
    CHECK(m2s_ring_put(&r, (const uint8_t *)"abcdef", 6));
    CHECK(!m2s_ring_put(&r, (const uint8_t *)"xyz", 3) && r.len == 6);
    CHECK(m2s_ring_peek(&r, &p) == 6 && memcmp(p, "abcdef", 6) == 0);
    m2s_ring_consume(&r, 4);
    CHECK(m2s_ring_free(&r) == 6);
    CHECK(m2s_ring_put(&r, (const uint8_t *)"ghijkl", 6));
    CHECK(r.len == 8 && m2s_ring_free(&r) == 0);
    size_t k = m2s_ring_peek(&r, &p);
    CHECK(k == 4 && memcmp(p, "efgh", 4) == 0);
    m2s_ring_consume(&r, k);
    k = m2s_ring_peek(&r, &p);
    CHECK(k == 4 && memcmp(p, "ijkl", 4) == 0);
    m2s_ring_consume(&r, 100);
    CHECK(r.len == 0 && m2s_ring_peek(&r, &p) == 0);
    CHECK(m2s_ring_put(&r, (const uint8_t *)"", 0));
    // Długi przebieg: losowe porcje, kolejność bajtów zachowana.
    uint8_t big[257];
    m2s_ring_init(&r, big, sizeof(big));
    unsigned seed = 7, wrote = 0, readn = 0, bad = 0;
    for (int it = 0; it < 20000; it++) {
        seed = seed * 1103515245u + 12345u;
        uint8_t chunk[64];
        size_t c = (seed >> 16) % sizeof(chunk);
        for (size_t i = 0; i < c; i++) {
            chunk[i] = (uint8_t)(wrote + i);
        }
        if (m2s_ring_put(&r, chunk, c)) {
            wrote += (unsigned)c;
        }
        size_t take = (seed >> 8) % 80;
        while (take && r.len) {
            size_t got = m2s_ring_peek(&r, &p);
            size_t use = got < take ? got : take;
            for (size_t i = 0; i < use; i++) {
                bad += p[i] != (uint8_t)(readn + i);
            }
            readn += (unsigned)use;
            m2s_ring_consume(&r, use);
            take -= use;
        }
    }
    CHECK(bad == 0 && wrote - readn == r.len);

    // Pierwsza linia klienta.
    char tok[M2S_SPINEL_TOKEN_LEN + 1];
    size_t line = 0;
    char hello[160];
    const char *t64 = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    snprintf(hello, sizeof(hello), "M2S-SPINEL 1 %s\n\x7e\x80", t64);
    CHECK(m2s_spinel_hello_parse(hello, strlen(hello), tok, &line) == M2S_HELLO_OK);
    CHECK(strcmp(tok, t64) == 0 && line == 13 + 64 + 1 && hello[line] == 0x7e);
    snprintf(hello, sizeof(hello), "M2S-SPINEL 1 %s\r\n", t64);
    CHECK(m2s_spinel_hello_parse(hello, strlen(hello), tok, &line) == M2S_HELLO_OK && line == strlen(hello));
    // Niepełna linia: czekać dalej; już widoczne śmieci: od razu odmowa.
    CHECK(m2s_spinel_hello_parse("M2S-SP", 6, tok, &line) == M2S_HELLO_INCOMPLETE);
    snprintf(hello, sizeof(hello), "M2S-SPINEL 1 %s", t64);
    CHECK(m2s_spinel_hello_parse(hello, strlen(hello), tok, &line) == M2S_HELLO_INCOMPLETE);
    CHECK(m2s_spinel_hello_parse("GET / HTTP/1.1\r\n", 16, tok, &line) == M2S_HELLO_BAD);
    CHECK(m2s_spinel_hello_parse("\x7e\x80\x01", 3, tok, &line) == M2S_HELLO_BAD);
    snprintf(hello, sizeof(hello), "M2S-SPINEL 2 %s\n", t64);
    CHECK(m2s_spinel_hello_parse(hello, strlen(hello), tok, &line) == M2S_HELLO_BAD);
    snprintf(hello, sizeof(hello), "M2S-SPINEL 1 %.63s\n", t64);
    CHECK(m2s_spinel_hello_parse(hello, strlen(hello), tok, &line) == M2S_HELLO_BAD);
    snprintf(hello, sizeof(hello), "M2S-SPINEL 1 %sa\n", t64);
    CHECK(m2s_spinel_hello_parse(hello, strlen(hello), tok, &line) == M2S_HELLO_BAD);
    snprintf(hello, sizeof(hello), "M2S-SPINEL 1 %.63sA\n", t64);  // wielka litera
    CHECK(m2s_spinel_hello_parse(hello, strlen(hello), tok, &line) == M2S_HELLO_BAD && tok[0] == '\0');
    char longline[200];
    memset(longline, 'a', sizeof(longline));
    memcpy(longline, "M2S-SPINEL 1 ", 13);
    CHECK(m2s_spinel_hello_parse(longline, M2S_SPINEL_HELLO_MAX, tok, &line) == M2S_HELLO_BAD);
    CHECK(m2s_spinel_hello_parse(longline, M2S_SPINEL_HELLO_MAX - 1, tok, &line) == M2S_HELLO_INCOMPLETE);
    CHECK(m2s_spinel_hello_parse("", 0, tok, &line) == M2S_HELLO_INCOMPLETE);

    // Association Request: FCF 0xc823 (polecenie, ACK, adres docelowy krótki, źródło długie, wersja 2003),
    // PAN docelowy 0xc915, koordynator 0x0000, PAN źródła 0xffff, adres długi, polecenie 0x01, capability, FCS.
    const uint8_t assoc[] = {0x23, 0xc8, 0x7b, 0x15, 0xc9, 0x00, 0x00, 0xff, 0xff,
                             0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x01, 0x80, 0xaa, 0xbb};
    const uint8_t want[8] = {0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88};
    uint8_t ext[8] = {0};
    CHECK(m2s_mac_assoc_request_src(assoc, sizeof(assoc), ext) && memcmp(ext, want, 8) == 0);
    CHECK(m2s_mac_assoc_request_src(assoc, sizeof(assoc) - 2, ext));          // bez FCS też
    CHECK(!m2s_mac_assoc_request_src(assoc, 17, ext));                        // ucięta przed poleceniem
    uint8_t other[sizeof(assoc)];
    memcpy(other, assoc, sizeof(assoc));
    other[17] = 0x04;                                                         // Data Request
    CHECK(!m2s_mac_assoc_request_src(other, sizeof(other), ext));
    memcpy(other, assoc, sizeof(assoc));
    other[0] = 0x21;                                                          // ramka danych
    CHECK(!m2s_mac_assoc_request_src(other, sizeof(other), ext));
    memcpy(other, assoc, sizeof(assoc));
    other[0] = 0x2b;                                                          // z zabezpieczeniem
    CHECK(!m2s_mac_assoc_request_src(other, sizeof(other), ext));
    memcpy(other, assoc, sizeof(assoc));
    other[1] = 0x88;                                                          // źródło krótkie
    CHECK(!m2s_mac_assoc_request_src(other, sizeof(other), ext));
    CHECK(!m2s_mac_assoc_request_src(NULL, 0, ext));
}

// ---------------- protokół M2S-ZNCP (pudełko zigbee-ncp) ----------------

static void test_zncp_frames(void)
{
    uint8_t frame[64];
    const uint8_t data[] = {1, 2, 3};
    size_t n = m2s_zncp_encode(frame, sizeof(frame), M2S_ZNCP_REQ, M2S_ZNCP_PING, 0x01020304, data, 3);
    CHECK(n == 3 + M2S_ZNCP_HDR + M2S_ZNCP_OVERHEAD);
    CHECK(frame[0] == 0xA5 && frame[1] == 0x5A && frame[2] == 9 && frame[3] == 0);
    CHECK(m2s_zncp_encode(frame, 10, M2S_ZNCP_REQ, 1, 1, data, 3) == 0);  // za mały bufor
    CHECK(m2s_zncp_crc16((const uint8_t *)"123456789", 9) == 0x29B1);   // wartość kontrolna CRC-16/CCITT-FALSE

    // Ramka przemieszana z tekstem dziennika, podawana po jednym bajcie.
    uint8_t stream[200];
    size_t sl = 0;
    const char *log1 = "I (123) m2s: tekst dziennika\r\n";
    memcpy(stream, log1, strlen(log1));
    sl = strlen(log1);
    memcpy(stream + sl, frame, n);
    sl += n;
    memcpy(stream + sl, "xx", 2);
    sl += 2;
    memcpy(stream + sl, frame, n);
    sl += n;
    m2s_zncp_dec_t d;
    m2s_zncp_dec_init(&d);
    m2s_zncp_frame_t f;
    int frames = 0;
    for (size_t i = 0; i < sl; i++) {
        size_t off = 0;
        while (off < 1) {
            size_t used = 0;
            if (m2s_zncp_dec_feed(&d, stream + i + off, 1 - off, &used, &f)) {
                frames++;
                CHECK(f.type == M2S_ZNCP_REQ && f.cmd == M2S_ZNCP_PING && f.id == 0x01020304);
                CHECK(f.len == 3 && memcmp(f.payload, data, 3) == 0);
            }
            off += used;
            if (used == 0 && off < 1) {
                continue;  // ramka oddana bez zużycia bajtu - podać go ponownie
            }
        }
    }
    CHECK(frames == 2);
    CHECK(d.bad_frames == 0);
    CHECK(d.skipped_bytes == strlen(log1) + 2);

    // Cały strumień naraz, z uszkodzoną pierwszą ramką.
    uint8_t bad[200];
    memcpy(bad, frame, n);
    bad[12] ^= 0xFF;
    memcpy(bad + n, frame, n);
    m2s_zncp_dec_init(&d);
    frames = 0;
    size_t pos = 0;
    for (int guard = 0; guard < 10; guard++) {
        size_t used = 0;
        bool got = m2s_zncp_dec_feed(&d, bad + pos, 2 * n - pos, &used, &f);
        pos += used;
        if (got) {
            frames++;
        } else if (pos >= 2 * n) {
            break;
        }
    }
    CHECK(frames == 1);
    CHECK(d.bad_frames == 1);

    // Długość spoza zakresu: odrzucona bez czekania na 64 KB danych.
    const uint8_t huge[] = {0xA5, 0x5A, 0xFF, 0xFF, 0xA5, 0x5A, 0x00, 0x00};
    m2s_zncp_dec_init(&d);
    size_t used = 0;
    CHECK(!m2s_zncp_dec_feed(&d, huge, sizeof(huge), &used, &f));
    CHECK(used == sizeof(huge) && d.bad_frames == 2);
}

static void test_zncp_send_form(void)
{
    uint8_t p[300];
    m2s_wr_t w;
    m2s_wr_init(&w, p, sizeof(p));
    m2s_wr_u8(&w, M2S_ZNCP_ADDR_NWK);
    m2s_wr_u16(&w, 0x1234);
    m2s_wr_u8(&w, 1);
    m2s_wr_u8(&w, 1);
    m2s_wr_u16(&w, 0x0104);
    m2s_wr_u16(&w, 0x0006);
    m2s_wr_u8(&w, M2S_ZNCP_TX_ACK);
    m2s_wr_u8(&w, 30);
    m2s_wr_u16(&w, 3);
    m2s_wr_bytes(&w, (const uint8_t *)"\x01\x02\x01", 3);
    CHECK(!w.err);
    m2s_zncp_send_t s;
    CHECK(m2s_zncp_parse_send(p, w.len, &s));
    CHECK(s.dst_short == 0x1234 && s.profile == 0x0104 && s.cluster == 6 && s.asdu_len == 3 && s.asdu[2] == 1);
    CHECK(!m2s_zncp_parse_send(p, w.len - 1, &s));  // urwane dane
    p[w.len] = 0;
    CHECK(!m2s_zncp_parse_send(p, w.len + 1, &s));  // nadmiarowy bajt
    p[0] = 9;
    CHECK(!m2s_zncp_parse_send(p, w.len, &s));      // zły tryb adresu
    p[0] = M2S_ZNCP_ADDR_NWK;
    p[9] = 0x80;
    CHECK(!m2s_zncp_parse_send(p, w.len, &s));      // nieznana opcja nadania
    p[9] = M2S_ZNCP_TX_ACK;
    p[12] = 0x01;                                   // długość 259 > M2S_ZNCP_MAX_ASDU
    CHECK(!m2s_zncp_parse_send(p, w.len, &s));
    // Adres IEEE.
    m2s_wr_init(&w, p, sizeof(p));
    m2s_wr_u8(&w, M2S_ZNCP_ADDR_IEEE);
    m2s_wr_bytes(&w, (const uint8_t *)"ABCDEFGH", 8);
    m2s_wr_bytes(&w, (const uint8_t *)"\x00\x00\x00\x00\x13\x00\x00\x00\x00\x00", 10);
    CHECK(m2s_zncp_parse_send(p, w.len, &s) && s.dst_ieee[7] == 'H' && s.cluster == 0x13 && s.asdu == NULL);

    m2s_zncp_form_t f = {.channel = 15, .pan_id = 0x1A62, .key_seq = 0, .frame_counter = 70000, .update_id = 3};
    memcpy(f.ext_pan, "\xDD\xDD\xDD\xDD\xDD\xDD\xDD\xDD", 8);
    memset(f.key, 0x42, 16);
    uint8_t fb[64];
    size_t fl = m2s_zncp_build_form(&f, fb, sizeof(fb));
    CHECK(fl == M2S_ZNCP_FORM_LEN);
    m2s_zncp_form_t g;
    CHECK(m2s_zncp_parse_form(fb, fl, &g));
    CHECK(g.pan_id == 0x1A62 && g.frame_counter == 70000 && g.key[15] == 0x42 && g.update_id == 3);
    fb[0] = 27;
    CHECK(!m2s_zncp_parse_form(fb, fl, &g));  // kanał spoza 11-26
    fb[0] = 15;
    CHECK(!m2s_zncp_parse_form(fb, fl - 1, &g));
}

static void test_zncp_evq(void)
{
    uint8_t buf[64];
    m2s_evq_t q;
    m2s_evq_init(&q, buf, sizeof(buf));
    uint8_t out[64];
    bool resumed;
    CHECK(m2s_evq_resume_from(&q, 0, &resumed) == 1 && !resumed);
    CHECK(m2s_evq_push(&q, (const uint8_t *)"aaaaaaaaaa", 10) == 1);  // rekord 16 B
    CHECK(m2s_evq_push(&q, (const uint8_t *)"bbbbbbbbbb", 10) == 2);
    CHECK(m2s_evq_push(&q, (const uint8_t *)"cccccccccc", 10) == 3);
    CHECK(m2s_evq_push(&q, (const uint8_t *)"dddddddddd", 10) == 4);  // bufor pełny (64 B)
    CHECK(q.count == 4 && q.dropped == 0);
    CHECK(m2s_evq_get(&q, 2, out, sizeof(out)) == 10 && out[0] == 'b');
    CHECK(m2s_evq_resume_from(&q, 2, &resumed) == 3 && resumed);
    CHECK(m2s_evq_resume_from(&q, 4, &resumed) == 5 && resumed);
    CHECK(m2s_evq_resume_from(&q, 9, &resumed) == 5 && !resumed);  // numer z przyszłości (inne uruchomienie)
    // Większy rekord wypycha najstarsze i zawija się.
    CHECK(m2s_evq_push(&q, (const uint8_t *)"eeeeeeeeeeeeeeeeeeee", 20) == 5);  // 26 B
    CHECK(q.oldest == 3 && q.dropped == 2);
    CHECK(m2s_evq_get(&q, 1, out, sizeof(out)) == 0);
    CHECK(m2s_evq_get(&q, 5, out, sizeof(out)) == 20 && out[19] == 'e');
    CHECK(m2s_evq_get(&q, 3, out, sizeof(out)) == 10 && out[0] == 'c');
    CHECK(m2s_evq_resume_from(&q, 1, &resumed) == 6 && !resumed);  // luka - zdarzenie 2 wypadło
    CHECK(m2s_evq_resume_from(&q, 2, &resumed) == 3 && resumed);
    CHECK(m2s_evq_get(&q, 5, out, 5) == (size_t)-1);
    // Wiele zapisów różnej długości: zawsze ciągłe numery i poprawna treść.
    for (int i = 0; i < 500; i++) {
        uint8_t rec[40];
        size_t len = 1 + (size_t)(i * 7) % 39;  // zdarzenia nigdy nie są puste (0 = brak rekordu)
        memset(rec, (int)(i & 0xFF), len);
        uint32_t id = m2s_evq_push(&q, rec, len);
        CHECK(id == (uint32_t)(6 + i));
        CHECK(q.oldest + q.count == q.next);
        size_t got = m2s_evq_get(&q, id, out, sizeof(out));
        CHECK(got == len && out[len - 1] == (uint8_t)(i & 0xFF));
        if (q.count > 1) {
            CHECK(m2s_evq_get(&q, q.oldest, out, sizeof(out)) != 0);
        }
        CHECK(q.used <= q.cap);
    }
    CHECK(m2s_evq_push(&q, out, 60) == 0);  // większy niż cały bufor
}

static void test_zncp_hello(void)
{
    char tok[M2S_SPINEL_TOKEN_LEN + 1];
    size_t ll = 0;
    char line[160];
    snprintf(line, sizeof(line), "M2S-ZNCP 1 %064d\n", 0);
    CHECK(m2s_hello_parse(M2S_ZNCP_HELLO_PREFIX, line, strlen(line), tok, &ll) == M2S_HELLO_OK);
    CHECK(ll == strlen(line));
    CHECK(m2s_hello_parse(M2S_ZNCP_HELLO_PREFIX, "M2S-SPINEL 1 ", 13, tok, &ll) == M2S_HELLO_BAD);
    CHECK(m2s_spinel_hello_parse(line, strlen(line), tok, &ll) == M2S_HELLO_BAD);
}

static void test_antenna_trial(void)
{
    antenna_state_t state = {.saved_external = true};
    CHECK(antenna_external(&state));
    CHECK(!antenna_begin(&state, 0, 1000));
    CHECK(!antenna_can_confirm(&state, 0, 1000));
    CHECK(antenna_begin(&state, 7, 1000));
    CHECK(!antenna_external(&state) && state.saved_external);
    CHECK(antenna_seconds_left(&state, 1000) == 30);
    CHECK(!antenna_begin(&state, 8, 2000));
    CHECK(!antenna_can_confirm(&state, 8, 2000));
    CHECK(antenna_seconds_left(&state, 30999) == 1);
    CHECK(antenna_can_confirm(&state, 7, 30999));
    CHECK(!antenna_can_confirm(&state, 7, 31000));
    CHECK(antenna_seconds_left(&state, 31000) == 0);
    antenna_finish(&state, false);
    CHECK(antenna_external(&state) && state.id == 0);
    CHECK(antenna_begin(&state, 9, 32000));
    CHECK(!antenna_can_confirm(&state, 7, 32000));
    CHECK(antenna_can_confirm(&state, 9, 32001));
    antenna_finish(&state, true);
    CHECK(!antenna_external(&state) && !state.saved_external && state.id == 0);
    CHECK(antenna_begin(&state, UINT32_MAX, 33000));
    CHECK(antenna_external(&state));
    antenna_finish(&state, false);
    CHECK(!antenna_external(&state) && !state.saved_external);
}

static void test_zncp_medium(void)
{
    CHECK(!m2s_zncp_medium_allowed(59999, 0, true, 48));
    CHECK(!m2s_zncp_medium_allowed(60000, -1, true, 48));
    CHECK(m2s_zncp_medium_allowed(60000, 30000, true, 48));
    CHECK(m2s_zncp_medium_allowed(90000, 64999, true, 36));
    CHECK(!m2s_zncp_medium_allowed(90000, 65000, true, 36));
    CHECK(!m2s_zncp_medium_allowed(90000, 1000, false, 48));
    CHECK(!m2s_zncp_medium_allowed(90000, 1000, true, 0));
    CHECK(!m2s_zncp_medium_allowed(90000, 1000, true, 11));
    CHECK(!m2s_zncp_medium_allowed(60000, 61000, true, 48));
}

static void test_zncp_tx(void)
{
    // Jeszcze bez PING. Zwykła próba i jej przerwanie trafiają do statystyk IDF.
    CHECK(!zncp_tx_status().ready);
    ieee802154_set_txrx_pti(IEEE802154_SCENE_TX);
    CHECK(stub_priority == IEEE802154_LOW && stub_calls == 1);
    ieee802154_tx_break_coex_nums_update();
    CHECK(stub_breaks == 1 && zncp_tx_status().breaks == 1);
    zncp_tx_set_link(true);
    CHECK(zncp_tx_status().ready && !zncp_tx_status().medium);
    ieee802154_set_txrx_pti(IEEE802154_SCENE_TX);
    CHECK(stub_priority == IEEE802154_MIDDLE && stub_calls == 1 && zncp_tx_status().medium);
    ieee802154_set_txrx_pti(IEEE802154_SCENE_RX);
    CHECK(stub_priority == IEEE802154_LOW && stub_calls == 2 && !zncp_tx_status().medium);

    // Utrata łącza w trakcie TX nie zmienia statystyk wcześniejszej decyzji.
    ieee802154_set_txrx_pti(IEEE802154_SCENE_TX);
    zncp_tx_set_link(false);
    ieee802154_tx_break_coex_nums_update();
    CHECK(stub_breaks == 2 && zncp_tx_status().boosted_breaks == 1);
    ieee802154_set_txrx_pti(IEEE802154_SCENE_RX);
    ieee802154_set_txrx_pti(IEEE802154_SCENE_TX);
    CHECK(stub_priority == IEEE802154_LOW && !zncp_tx_status().medium);

    // Tworzenie sieci, parowanie i ręczna zmiana zachowują własne ustawienie.
    zncp_tx_reserve(true);
    zncp_tx_set_link(true);
    CHECK(!zncp_tx_status().ready);
    stub_config = IEEE802154_HIGH;
    ieee802154_set_txrx_pti(IEEE802154_SCENE_TX);
    CHECK(stub_priority == IEEE802154_HIGH && !zncp_tx_status().medium);
    stub_config = IEEE802154_LOW;
    zncp_tx_reserve(false);
    CHECK(zncp_tx_status().ready);
    const ieee802154_txrx_scene_t other[] = {
        IEEE802154_SCENE_RX, IEEE802154_SCENE_IDLE, IEEE802154_SCENE_TX_AT, IEEE802154_SCENE_RX_AT,
    };
    for (size_t i = 0; i < sizeof(other) / sizeof(*other); ++i) {
        ieee802154_set_txrx_pti(IEEE802154_SCENE_TX);
        CHECK(stub_priority == IEEE802154_MIDDLE && zncp_tx_status().medium);
        ieee802154_set_txrx_pti(other[i]);
        CHECK(stub_scene == other[i] && stub_priority == IEEE802154_LOW && !zncp_tx_status().medium);
    }
    zncp_tx_status_t st = zncp_tx_status();
    CHECK(st.total == 10 && st.boosted == 6 && st.breaks == 2 && st.boosted_breaks == 1);
    // Ciągłe ponowienia bez potwierdzeń APS. Każdy nasłuch wraca na niski.
    for (unsigned i = 0; i < 1000; ++i) {
        ieee802154_set_txrx_pti(IEEE802154_SCENE_TX);
        if (i % 5 == 0) {
            ieee802154_tx_break_coex_nums_update();
        }
        ieee802154_set_txrx_pti(IEEE802154_SCENE_RX);
        CHECK(stub_priority == IEEE802154_LOW && !zncp_tx_status().medium);
    }
    st = zncp_tx_status();
    CHECK(st.total == 1010 && st.boosted == 1006 && st.breaks == 202 && st.boosted_breaks == 201);
    CHECK(stub_breaks == st.breaks);
}

// Atrapa centrum zaufania esp-zigbee-lib 2.1.1: jeden wpis dołączającego. Bajty 8 (krok), 9 (maska kroków),
// 11 (rodzaj) i 14 (flagi) jak w zdo_app_tc.c.obj; stany klucza łącza jak w aps_secur_keys.c.obj.
typedef struct {
    uint8_t src[8], dev[8];
    uint16_t short_addr;
    uint8_t status;
    const void *tlvs;
} stub_update_t;
typedef struct {
    const uint8_t *ieee;
    uint8_t states, types;
} stub_key_query_t;
void m2s_update_device_indication(const stub_update_t *ind);
static uint8_t s_joiner[16], s_joiner_ieee[8];
static uint8_t s_joiner_keys;  // maska stanów kluczy urządzenia: 1 tymczasowy, 2 niepotwierdzony, 4 potwierdzony
static bool s_joiner_used, s_permit;
static unsigned s_keys_sent, s_removed, s_rejected, s_indications;

bool nwk_is_permit_joining(void)
{
    return s_permit;
}

uint8_t *zdo_tc_joiner_list_find_by_extaddr(const uint8_t *ieee)
{
    return s_joiner_used && memcmp(ieee, s_joiner_ieee, 8) == 0 ? s_joiner : NULL;
}

void *aps_secur_key_pair_find(const stub_key_query_t *q)
{
    return memcmp(q->ieee, s_joiner_ieee, 8) == 0 && (q->states & s_joiner_keys) && q->types == 3 ? &s_joiner_keys
                                                                                                    : NULL;
}

int zdo_app_tc_reject_joiner(const uint8_t *ieee)
{
    if (!zdo_tc_joiner_list_find_by_extaddr(ieee)) {
        return 5;
    }
    s_removed += s_joiner[8] > 3;
    s_joiner_used = false;
    s_rejected++;
    return 0;
}

void apsme_update_device_indication(const stub_update_t *ind)
{
    s_indications++;
    if (ind->status == 2) {  // odejście z sieci kończy dołączanie
        s_joiner_used = s_joiner_used && memcmp(ind->dev, s_joiner_ieee, 8) != 0;
        return;
    }
    if (s_joiner_used || !((ind->status == 1 && s_permit) || ind->status == 3)) {
        return;
    }
    s_joiner_used = true;
    memcpy(s_joiner_ieee, ind->dev, 8);
    memset(s_joiner, 0, sizeof(s_joiner));
    s_joiner[10] = 15;
    if (ind->status == 1) {  // maska 0x31: klucz łącza, klucz sieci, oczekiwanie w kroku 5
        s_joiner_keys = 1;
        s_joiner[8] = 5;
        s_joiner[11] = 1;
        s_joiner[14] = 2;
    } else {                 // maska 0x11: klucz sieci w kroku 4 i koniec
        s_joiner[8] = 4;
    }
    s_keys_sent++;
}

static void test_zncp_join(void)
{
    stub_update_t a = {.dev = {1, 2, 3, 4, 5, 6, 7, 8}, .short_addr = 0x1234, .status = 1};
    stub_update_t b = {.dev = {9}, .short_addr = 0x4321, .status = 1};
    s_permit = true;
    m2s_update_device_indication(&a);
    CHECK(s_keys_sent == 1 && s_rejected == 0);
    // Klucz sieci wysłany, urządzenie milczy i kojarzy się ponownie: nowy klucz, bez Remove Device.
    m2s_update_device_indication(&a);
    CHECK(s_keys_sent == 2 && s_rejected == 1 && s_removed == 0 && s_joiner_used);
    // Inne urządzenie, zabezpieczony powrót i powrót przez TC nie ruszają trwającej próby.
    m2s_update_device_indication(&b);
    a.status = 0;
    m2s_update_device_indication(&a);
    a.status = 3;
    m2s_update_device_indication(&a);
    a.status = 1;
    s_permit = false;
    m2s_update_device_indication(&a);
    CHECK(s_keys_sent == 2 && s_rejected == 1 && s_joiner[8] == 5 && s_joiner_used);
    CHECK(s_indications == 6);  // oryginał dostaje każde zgłoszenie dokładnie raz
    s_permit = true;
    // Odejście usuwa wpis, następne skojarzenie jest zwykłym nowym dołączeniem.
    a.status = 2;
    m2s_update_device_indication(&a);
    CHECK(!s_joiner_used && s_rejected == 1);
    a.status = 1;
    m2s_update_device_indication(&a);
    CHECK(s_joiner_used && s_rejected == 1 && s_keys_sent == 3);

    // Trwająca wymiana klucza TC: Request-Key (klucz niepotwierdzony), potem Verify-Key (potwierdzony).
    s_joiner_keys = 1 | 2;
    m2s_update_device_indication(&a);
    s_joiner_keys = 4;
    m2s_update_device_indication(&a);
    CHECK(s_rejected == 1 && s_joiner[8] == 5);
    s_joiner_keys = 1;

    // Wstrzymany wpis, niewykonane kroki i każdy inny krok, w tym negocjacja klucza przed kluczem sieci (krok 1).
    s_joiner[14] = 2 | 1;
    m2s_update_device_indication(&a);
    s_joiner[14] = 2;
    s_joiner[9] = 0x10;
    m2s_update_device_indication(&a);
    s_joiner[9] = 0;
    for (uint8_t step = 0; step <= 6; ++step) {
        if (step != 5) {
            s_joiner[8] = step;
            m2s_update_device_indication(&a);
            CHECK(s_joiner[8] == step);
        }
    }
    CHECK(s_rejected == 1 && s_keys_sent == 3);

    // Wcześniejszy powrót przez centrum zaufania, a potem zgłoszenie skojarzenia.
    s_joiner_used = false;
    a.status = 3;
    m2s_update_device_indication(&a);
    CHECK(s_keys_sent == 4 && s_joiner[8] == 4 && s_joiner[14] == 0);
    a.status = 1;
    m2s_update_device_indication(&a);
    s_joiner[8] = 5;  // sam numer kroku nie wystarcza bez bitu pierwotnego skojarzenia
    m2s_update_device_indication(&a);
    CHECK(s_keys_sent == 4 && s_rejected == 1);

    // Limit ponowień: jedno zużyte wyżej. Flagi inne niż dwa sprawdzane (TLV) nie przeszkadzają.
    s_joiner_used = false;
    m2s_update_device_indication(&a);
    s_joiner[14] |= 4;
    for (unsigned i = 1; i < ZNCP_JOIN_RESTARTS + 3; ++i) {
        m2s_update_device_indication(&a);
    }
    CHECK(s_rejected == ZNCP_JOIN_RESTARTS && s_joiner_used);
    zncp_join_window_closed();
    m2s_update_device_indication(&a);
    CHECK(s_rejected == ZNCP_JOIN_RESTARTS + 1);
    // Każde urządzenie ma własny licznik, ale liczba urządzeń w oknie też jest ograniczona.
    s_rejected = 0;
    for (uint8_t dev = 1; dev < ZNCP_JOIN_DEVICES + 3; ++dev) {
        b.dev[0] = 100 + dev;
        s_joiner_used = false;
        m2s_update_device_indication(&b);
        m2s_update_device_indication(&b);
    }
    CHECK(s_rejected == ZNCP_JOIN_DEVICES - 1 && s_removed == 0);
    zncp_join_window_closed();
}

static void test_zncp_confirm(void)
{
    const uint8_t data[] = {1, 2, 3}, other[] = {1, 2, 4};
    const m2s_zncp_send_t sent = {.dst_mode = M2S_ZNCP_ADDR_NWK, .dst_short = 0x1234, .dst_ep = 1, .src_ep = 1,
                                  .profile = 0x0104, .cluster = 6, .asdu_len = 3, .asdu = data};
    m2s_zncp_send_t c = sent;
    c.radius = 9;  // potwierdzenie nie ma promienia ani opcji
    CHECK(m2s_zncp_confirm_matches(&sent, &c));
    c.dst_ep = 2;
    CHECK(!m2s_zncp_confirm_matches(&sent, &c));
    c = sent;
    c.dst_short = 0x1235;
    CHECK(!m2s_zncp_confirm_matches(&sent, &c));
    c = sent;
    c.src_ep = 2;
    CHECK(!m2s_zncp_confirm_matches(&sent, &c));
    c = sent;
    c.asdu = other;
    CHECK(!m2s_zncp_confirm_matches(&sent, &c));
    c.asdu = NULL;  // stos bez pamięci na kopię danych
    CHECK(!m2s_zncp_confirm_matches(&sent, &c));
    c = sent;
    c.dst_mode = M2S_ZNCP_ADDR_IEEE;
    CHECK(!m2s_zncp_confirm_matches(&sent, &c));
    m2s_zncp_send_t ieee = {.dst_mode = M2S_ZNCP_ADDR_IEEE, .dst_ieee = {1, 2}, .dst_ep = 1};
    c = ieee;
    c.dst_short = 5;  // bez znaczenia w tym trybie
    CHECK(m2s_zncp_confirm_matches(&ieee, &c));
    c.dst_ieee[7] = 1;
    CHECK(!m2s_zncp_confirm_matches(&ieee, &c));
}

static void test_zncp_frame_counter(void)
{
    CHECK(m2s_zncp_fc_start(1024, 0, false, 0) == 1024);
    CHECK(m2s_zncp_fc_start(1024, 70000, false, 0) == 70000);
    CHECK(m2s_zncp_fc_start(1024, 0, true, 5000) == 5000 + M2S_ZNCP_FC_MARGIN);
    CHECK(m2s_zncp_fc_start(9000, 0, true, 5000) == 9000);
    CHECK(m2s_zncp_fc_start(1, 0, true, UINT32_MAX - 5) == UINT32_MAX);
    CHECK(m2s_zncp_fc_due(false, 0, 1) && !m2s_zncp_fc_due(true, 100, 100) && !m2s_zncp_fc_due(true, 100, 50));
    // Ciągły ruch, 300 ramek między sprawdzeniami, zanik zasilania w dowolnej chwili: nic nie cofa licznika.
    uint32_t saved = 5000, writes = 0;
    for (uint32_t fc = saved; fc < 305000; fc += 300) {
        CHECK(m2s_zncp_fc_start(1024, 0, true, saved) > fc);
        if (m2s_zncp_fc_due(true, saved, fc)) {
            saved = fc;
            writes++;
        }
    }
    CHECK(writes <= 300000 / M2S_ZNCP_FC_STEP);

    // Pojedynczy błąd zapisu nie zatrzymuje nadawania, trwały zatrzymuje je w zapisanym zakresie.
    CHECK(m2s_zncp_fc_spent(false, 0, 0) && !m2s_zncp_fc_spent(true, 5000, 4000));
    CHECK(!m2s_zncp_fc_spent(true, 5000, 5000 + M2S_ZNCP_FC_STEP + 300));
    uint32_t sent = 5000;
    while (!m2s_zncp_fc_spent(true, 5000, sent)) {
        sent += 300;
    }
    CHECK(sent < m2s_zncp_fc_start(1024, 0, true, 5000));
    // Kres licznika: ostatnia rezerwacja mieści się cała, potem żadnej, a nasycony start też jej nie dostanie.
    CHECK(m2s_zncp_fc_fits(UINT32_MAX - M2S_ZNCP_FC_MARGIN) && !m2s_zncp_fc_fits(UINT32_MAX - M2S_ZNCP_FC_MARGIN + 1));
    CHECK(!m2s_zncp_fc_fits(m2s_zncp_fc_start(1024, 0, true, UINT32_MAX - M2S_ZNCP_FC_MARGIN)));
    CHECK(m2s_zncp_fc_spent(true, UINT32_MAX - M2S_ZNCP_FC_MARGIN, UINT32_MAX));
}

// Start pudełka: 1 = działa sieć 1 (stara), 2 = sieć 2 (nowa), 0 = brak.
static int form_boot(void)
{
    m2s_zncp_form_t f;
    zncp_form_state_t st;
    if (zncp_form_boot(&f, &st) != ESP_OK) {
        return -1;
    }
    if (stub_zb_network == 0 && st == ZNCP_FORM_READY) {
        stub_zb_network = 2;
    }
    return stub_zb_network;
}

static bool nvs_has(const char *key, const void *want, size_t want_len)
{
    uint8_t buf[64];
    size_t len = sizeof(buf);
    nvs_handle_t h;
    nvs_open("", NVS_READONLY, &h);
    bool found = nvs_get_blob(h, key, buf, &len) == ESP_OK;
    return want ? found && len == want_len && memcmp(buf, want, len) == 0 : !found;
}

static void test_zncp_form(void)
{
    const m2s_zncp_form_t f = {.channel = 15, .pan_id = 0x2222, .ext_pan = {2}, .key = {2}, .frame_counter = 77,
                               .ieee = {2, 2, 2, 2, 2, 2, 2, 2}, .update_id = 1};
    const uint8_t old_ieee[8] = {1};
    const uint16_t old_pan = 0x1111;
    const uint32_t old_fc = 1000;
    uint8_t params[M2S_ZNCP_FORM_LEN];
    CHECK(m2s_zncp_build_form(&f, params, sizeof(params)) == sizeof(params));
    m2s_zncp_form_t got;
    zncp_form_state_t pending = ZNCP_FORM_READY;
    stub_nvs_reset();
    CHECK(zncp_form_boot(&got, &pending) == ESP_OK && pending == ZNCP_FORM_NONE);

    // Zanik zasilania po każdej liczbie zapisów. Zawsze albo cała stara sieć, albo cała nowa.
    int olds = 0;
    for (int writes = 0; writes < 14; ++writes) {
        stub_nvs_reset();
        stub_zb_network = 1;
        nvs_set_blob(1, "pan", &old_pan, 2);
        nvs_set_blob(1, "ieee", old_ieee, 8);
        nvs_set_blob(1, "fc", &old_fc, 4);
        stub_nvs_writes_left = writes;
        bool accepted = zncp_form_save(params) == ESP_OK;
        form_boot();
        stub_nvs_writes_left = -1;
        int net = form_boot();
        if (net == 1) {
            CHECK(!accepted && nvs_has("pan", &old_pan, 2) && nvs_has("ieee", old_ieee, 8) &&
                  nvs_has("fc", &old_fc, 4) && nvs_has("form", NULL, 0));
            olds++;
        } else {
            CHECK(net == 2 && nvs_has("pan", &f.pan_id, 2) && nvs_has("ieee", f.ieee, 8) && nvs_has("fc", NULL, 0));
            // Parametry zostały mimo utworzenia sieci: kolejne starty jej nie kasują.
            CHECK(zncp_form_boot(&got, &pending) == ESP_OK && pending == ZNCP_FORM_READY && stub_zb_network == 2);
            CHECK(got.frame_counter == 77 && got.pan_id == 0x2222);
            zncp_form_clear();
            CHECK(zncp_form_boot(&got, &pending) == ESP_OK && pending == ZNCP_FORM_NONE && stub_zb_network == 2);
        }
    }
    CHECK(olds == 1);
    // Po poleceniu FORM wrócił starszy firmware: pominął wpis i uruchomił starą sieć (każdy start zapisuje licznik).
    const uint32_t used_fc = old_fc + 2048;
    for (int had_fc = 0; had_fc < 2; ++had_fc) {
        stub_nvs_reset();
        stub_zb_network = 1;
        if (had_fc) {
            nvs_set_blob(1, "fc", &old_fc, 4);
        }
        CHECK(zncp_form_save(params) == ESP_OK);
        uint8_t v014[M2S_ZNCP_FORM_LEN];
        size_t len = sizeof(v014);
        CHECK(nvs_get_blob(1, "form", v014, &len) != ESP_OK);
        nvs_set_blob(1, "fc", &used_fc, 4);
        CHECK(form_boot() == 1 && nvs_has("form", NULL, 0) && nvs_has("fc", &used_fc, 4));
    }

    // Błąd odczytu to nie brak wpisu, a nieznany wpis nie jest pomijany. Nic nie jest kasowane.
    stub_nvs_reset();
    stub_zb_network = 1;
    CHECK(zncp_form_save(params) == ESP_OK);
    stub_nvs_read_error = true;
    CHECK(form_boot() == -1 && stub_zb_network == 1);
    stub_nvs_read_error = false;
    CHECK(form_boot() == 2);
    uint8_t strange[M2S_ZNCP_FORM_LEN + 20] = {0};
    memcpy(strange, params, sizeof(params));
    const size_t lens[] = {10, M2S_ZNCP_FORM_LEN + 1, sizeof(strange)};
    for (size_t i = 0; i < 3; ++i) {
        stub_nvs_reset();
        stub_zb_network = 1;
        nvs_set_blob(1, "form", strange, lens[i]);
        CHECK(form_boot() == -1 && stub_zb_network == 1 && !nvs_has("form", NULL, 0));
    }

    // Wpis firmware do 0.13.4, zapisywany kolejno: form, pan, ieee, potem kasowanie starej sieci.
    // Przerwany przed PAN ID: polecenie nie doszło do skutku, stara sieć ma swoje ustawienia.
    stub_nvs_reset();
    stub_zb_network = 1;
    nvs_set_blob(1, "form", params, sizeof(params));
    nvs_set_blob(1, "pan", &old_pan, 2);
    nvs_set_blob(1, "ieee", old_ieee, 8);
    CHECK(form_boot() == 1 && nvs_has("form", NULL, 0) && nvs_has("pan", &old_pan, 2) &&
          nvs_has("ieee", old_ieee, 8));
    // Nowy PAN ID już zapisany, a zapis adresu się udał albo nie: rozstrzyga stos. Kolejne starty nie ruszają ani
    // sieci, ani wpisu, więc PAN ID nowej sieci nigdy nie trafi do starej.
    for (int ieee_written = 0; ieee_written < 2; ++ieee_written) {
        nvs_set_blob(1, "form", params, sizeof(params));
        nvs_set_u16(1, "pan", f.pan_id);
        nvs_set_blob(1, "ieee", ieee_written ? f.ieee : old_ieee, 8);
        nvs_set_blob(1, "fc", &old_fc, 4);
        for (int boots = 0; boots < 2; ++boots) {
            CHECK(zncp_form_boot(&got, &pending) == ESP_OK && pending == ZNCP_FORM_PROBE);
            CHECK(stub_zb_network == 1 && nvs_has("form", params, sizeof(params)) && nvs_has("fc", &old_fc, 4));
        }
        // Stos nie ma sieci: zmiana kończy się z kompletem nowych ustawień, także po zaniku zasilania.
        for (int writes = 0; writes < 8; ++writes) {
            stub_nvs_reset();
            nvs_set_blob(1, "form", params, sizeof(params));
            nvs_set_u16(1, "pan", f.pan_id);
            nvs_set_blob(1, "ieee", ieee_written ? f.ieee : old_ieee, 8);
            nvs_set_blob(1, "fc", &old_fc, 4);
            stub_nvs_writes_left = writes;
            (void)zncp_form_adopt();
            stub_nvs_writes_left = -1;
            CHECK(zncp_form_boot(&got, &pending) == ESP_OK && pending != ZNCP_FORM_NONE);
            if (pending == ZNCP_FORM_PROBE) {
                CHECK(zncp_form_adopt() == ESP_OK);
            }
            CHECK(form_boot() == 2 && nvs_has("pan", &f.pan_id, 2) && nvs_has("ieee", f.ieee, 8) &&
                  nvs_has("fc", NULL, 0));
            CHECK(zncp_form_adopt() != ESP_OK);
        }
        stub_nvs_reset();
        stub_zb_network = 1;
    }
    stub_nvs_reset();
}

static void test_zncp_ota(void)
{
    // Błąd pamięci: bez zatwierdzenia mimo Wi-Fi i zapytania właściciela, po czasie próby powrót.
    // Pozostałe powody: zatwierdzenie, bo poprzedni firmware zaszkodziłby sieci albo czeka na nie dokończenie FORM.
    const struct {
        m2s_zncp_pause_t pause;
        bool confirm;
    } cases[] = {{M2S_ZNCP_RUN, true},           {M2S_ZNCP_DISABLED, false},   {M2S_ZNCP_PAUSE_COUNTER, false},
                 {M2S_ZNCP_PAUSE_EXHAUSTED, true}, {M2S_ZNCP_PAUSE_ADOPT, true}, {M2S_ZNCP_PAUSE_CONFLICT, true}};
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        m2s_ota_inputs_t in = {.now_ms = 300000, .local_ok = m2s_zncp_ota_ok(cases[i].pause), .wifi_configured = true,
                               .wifi_up_since_ms = 5000, .owner_request_seen = true};
        CHECK(m2s_ota_decide(&in, 60000, 180000, 600000) == (cases[i].confirm ? M2S_OTA_CONFIRM : M2S_OTA_WAIT));
        in.now_ms = 600000;
        CHECK(m2s_ota_decide(&in, 60000, 180000, 600000) == (cases[i].confirm ? M2S_OTA_CONFIRM : M2S_OTA_ROLLBACK));
    }
}

// Tablica kluczy z jednym wpisem. Zapis przy istniejącym wpisie i błąd NVS jak w secur_key_api.c.obj.
static ezb_secur_device_key_pair_info_t s_key_entry;
static bool s_key_used;
static int s_key_failures;

ezb_err_t ezb_secur_set_device_key_pair(const ezb_secur_device_key_pair_info_t *key)
{
    if (s_key_used) {
        return EZB_ERR_EXISTED;
    }
    if (s_key_failures > 0) {
        s_key_failures--;
        return EZB_ERR_NO_MEM;
    }
    if (!stub_nvs_powered()) {
        return EZB_ERR_NO_MEM;
    }
    s_key_entry = *key;
    s_key_used = true;
    return EZB_ERR_NONE;
}

ezb_err_t ezb_secur_get_device_key_pair(const ezb_extaddr_t *ieee, ezb_secur_device_key_pair_info_t *key)
{
    if (!s_key_used || memcmp(ieee, &s_key_entry.device_address, 8) != 0) {
        return EZB_ERR_NOT_FOUND;
    }
    *key = s_key_entry;
    return EZB_ERR_NONE;
}

ezb_err_t ezb_secur_remove_device_key_pair(const ezb_extaddr_t *ieee)
{
    if (!s_key_used || memcmp(ieee, &s_key_entry.device_address, 8) != 0) {
        return EZB_ERR_NOT_FOUND;
    }
    if (stub_nvs_powered()) {
        s_key_used = false;
    }
    return EZB_ERR_NONE;
}

static uint8_t s_key_pan;

void ezb_nwk_get_extended_panid(ezb_extpanid_t *out)
{
    memset(out, s_key_pan, sizeof(*out));
}

static void test_zncp_keys(void)
{
    stub_nvs_reset();
    const ezb_secur_device_key_pair_info_t a = {.device_address = {{1}}, .outgoing_frame_cntr = 10, .key_attr = 2,
                                                .link_key = {1}};
    ezb_secur_device_key_pair_info_t b = a;
    b.link_key[0] = 2;
    b.outgoing_frame_cntr = 5;
    s_key_failures = 1;
    CHECK(!zncp_key_replace(&a) && !s_key_used);
    CHECK(zncp_key_replace(&a) && s_key_entry.link_key[0] == 1);
    s_key_failures = 1;
    CHECK(!zncp_key_replace(&b));
    CHECK(s_key_used && s_key_entry.link_key[0] == 1 && s_key_entry.outgoing_frame_cntr == 10);
    CHECK(zncp_key_replace(&b) && s_key_entry.link_key[0] == 2 && s_key_entry.outgoing_frame_cntr == 5);
    CHECK(nvs_has("keyold", NULL, 0));
    // Ten sam klucz: liczniki nie cofają się, a bez zmian nie ma zapisu.
    b.outgoing_frame_cntr = 3;
    b.incoming_frame_cntr = 7;
    CHECK(zncp_key_replace(&b) && s_key_entry.outgoing_frame_cntr == 5 && s_key_entry.incoming_frame_cntr == 7);
    stub_nvs_writes_left = 0;
    CHECK(zncp_key_replace(&b));
    // Bez kopii poprzedniego klucza nie wolno go usunąć.
    CHECK(!zncp_key_replace(&a) && s_key_used && s_key_entry.link_key[0] == 2);
    stub_nvs_writes_left = -1;

    // Dwa błędy z rzędu: kopia czeka w NVS i wraca przy następnej okazji, także przed kluczem innego urządzenia.
    s_key_failures = 2;
    CHECK(!zncp_key_replace(&a) && !s_key_used && !nvs_has("keyold", NULL, 0));
    s_key_failures = 1;
    CHECK(!zncp_key_recover() && !nvs_has("keyold", NULL, 0));
    CHECK(zncp_key_recover() && s_key_used && s_key_entry.link_key[0] == 2 && nvs_has("keyold", NULL, 0));

    // Zanik zasilania po każdym zapisie: po starcie urządzenie zawsze ma stary albo nowy klucz.
    int kept = 0;
    for (int writes = 0; writes < 8; ++writes) {
        stub_nvs_reset();
        s_key_entry = b;
        s_key_used = true;
        stub_nvs_writes_left = writes;
        bool ok = zncp_key_replace(&a);
        stub_nvs_writes_left = -1;
        CHECK(zncp_key_recover() && s_key_used && nvs_has("keyold", NULL, 0));
        CHECK(!ok || s_key_entry.link_key[0] == 1);
        kept += s_key_entry.link_key[0] == 2;
    }
    CHECK(kept > 0 && kept < 8);

    // Kopia z poprzedniej sieci nie trafia do nowej.
    s_key_entry = b;
    s_key_failures = 2;
    CHECK(!zncp_key_replace(&a) && !s_key_used);
    s_key_pan = 1;
    CHECK(zncp_key_recover() && !s_key_used && nvs_has("keyold", NULL, 0));
    stub_nvs_reset();
}

int main(void)
{
    test_zncp_medium();
    test_zncp_tx();
    test_zncp_join();
    test_zncp_confirm();
    test_zncp_frame_counter();
    test_zncp_form();
    test_zncp_ota();
    test_zncp_keys();
    test_antenna_trial();
    test_improv_wifi_settings();
    test_improv_bad_rpc();
    test_improv_not_improv();
    test_improv_build();
    test_hex();
    test_copy_field();
    test_args();
    test_bearer();
    test_claim();
    test_claim_adversarial();
    test_fw();
    test_api();
    test_sha256();
    test_net();
    test_guards();
    test_spinel();
    test_zncp_frames();
    test_zncp_send_form();
    test_zncp_evq();
    test_zncp_hello();
    printf("%d sprawdzeń, %d błędów\n", s_checks, s_failed);
    return s_failed ? 1 : 0;
}
