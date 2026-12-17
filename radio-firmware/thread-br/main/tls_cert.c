// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Klucz i certyfikat TLS pudełka. Przy pierwszym starcie (albo po kasowaniu pamięci) pudełko
// tworzy klucz ECDSA P-256 i certyfikat podpisany samym sobą (CN i SAN z nazwą pudełka),
// zapisuje oba w NVS (DER) i używa ich odtąd zawsze - także po OTA. Łącznik zapamiętuje skrót
// SHA-256 certyfikatu przy przejęciu i potem nie rozmawia z innym certyfikatem pod tym `id`.
// Nowy klucz powstaje tylko po kasowaniu NVS (`factory-reset yes`, wgranie z kasowaniem).

#include <stdio.h>
#include <string.h>

#include "box.h"
#include "esp_log.h"
#include "esp_random.h"
#include "m2s_sha256.h"
#include "m2s_util.h"
#include "mbedtls/ecp.h"
#include "mbedtls/pk.h"
#include "mbedtls/x509_crt.h"
#include "nvs.h"

#define TAG "m2s_tls"
#define NS "m2s"
#define KEY_MAX 160
#define CRT_MAX 640

static uint8_t s_key[KEY_MAX];
static size_t s_key_len;
static uint8_t s_crt[CRT_MAX];
static size_t s_crt_len;
static char s_fp_hex[M2S_SHA256_LEN * 2 + 1];

// Generator sprzętowy; wywoływane po starcie Wi-Fi i 802.15.4, więc daje liczby losowe
// (dokumentacja ESP-IDF: RNG jest kryptograficznie bezpieczny przy włączonym radiu).
static int rng(void *ctx, unsigned char *buf, size_t len)
{
    (void)ctx;
    esp_fill_random(buf, len);
    return 0;
}

static esp_err_t load(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READONLY, &h);
    if (err != ESP_OK) {
        return err;
    }
    s_key_len = sizeof(s_key);
    s_crt_len = sizeof(s_crt);
    err = nvs_get_blob(h, "tls_key", s_key, &s_key_len);
    if (err == ESP_OK) {
        err = nvs_get_blob(h, "tls_crt", s_crt, &s_crt_len);
    }
    nvs_close(h);
    return err;
}

static esp_err_t save(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_blob(h, "tls_key", s_key, s_key_len);
    if (err == ESP_OK) {
        err = nvs_set_blob(h, "tls_crt", s_crt, s_crt_len);
    }
    if (err == ESP_OK) {
        err = nvs_commit(h);
    }
    nvs_close(h);
    return err;
}

static esp_err_t generate(void)
{
    mbedtls_pk_context pk;
    mbedtls_x509write_cert crt;
    mbedtls_pk_init(&pk);
    mbedtls_x509write_crt_init(&crt);
    unsigned char *buf = malloc(1024);
    esp_err_t result = ESP_FAIL;
    int r = buf ? 0 : -1;
    if (!r) {
        r = mbedtls_pk_setup(&pk, mbedtls_pk_info_from_type(MBEDTLS_PK_ECKEY));
    }
    if (!r) {
        r = mbedtls_ecp_gen_key(MBEDTLS_ECP_DP_SECP256R1, mbedtls_pk_ec(pk), rng, NULL);
    }
    if (!r) {
        int n = mbedtls_pk_write_key_der(&pk, buf, 1024);
        if (n <= 0 || n > KEY_MAX) {
            r = -1;
        } else {
            memcpy(s_key, buf + 1024 - n, n);
            s_key_len = (size_t)n;
        }
    }
    char name[80];
    snprintf(name, sizeof(name), "CN=%s,O=Matter2Supla,OU=%s", g_box.hostname, g_box.id);
    char dns[40];
    snprintf(dns, sizeof(dns), "%s.local", g_box.hostname);
    mbedtls_x509_san_list san = {
        .node = {.type = MBEDTLS_X509_SAN_DNS_NAME,
                 .san = {.unstructured_name = {.tag = 0, .len = strlen(dns), .p = (unsigned char *)dns}}},
        .next = NULL,
    };
    unsigned char serial[16];
    esp_fill_random(serial, sizeof(serial));
    serial[0] &= 0x7f;  // liczba dodatnia
    serial[0] |= 0x01;  // bez zera wiodącego
    if (!r) {
        mbedtls_x509write_crt_set_version(&crt, MBEDTLS_X509_CRT_VERSION_3);
        mbedtls_x509write_crt_set_md_alg(&crt, MBEDTLS_MD_SHA256);
        mbedtls_x509write_crt_set_subject_key(&crt, &pk);
        mbedtls_x509write_crt_set_issuer_key(&crt, &pk);
        r = mbedtls_x509write_crt_set_subject_name(&crt, name);
    }
    if (!r) {
        r = mbedtls_x509write_crt_set_issuer_name(&crt, name);
    }
    if (!r) {
        r = mbedtls_x509write_crt_set_serial_raw(&crt, serial, sizeof(serial));
    }
    if (!r) {
        // Ważność bez znaczenia dla łącznika (przypina skrót, nie sprawdza dat), ale musi być.
        r = mbedtls_x509write_crt_set_validity(&crt, "20260101000000", "20991231235959");
    }
    if (!r) {
        r = mbedtls_x509write_crt_set_basic_constraints(&crt, 0, -1);
    }
    if (!r) {
        r = mbedtls_x509write_crt_set_subject_alternative_name(&crt, &san);
    }
    if (!r) {
        int n = mbedtls_x509write_crt_der(&crt, buf, 1024, rng, NULL);
        if (n <= 0 || n > CRT_MAX) {
            r = -1;
        } else {
            memcpy(s_crt, buf + 1024 - n, n);
            s_crt_len = (size_t)n;
            result = ESP_OK;
        }
    }
    if (r) {
        ESP_LOGE(TAG, "nie udało się utworzyć certyfikatu: -0x%04x", (unsigned)-r);
    }
    if (buf) {
        memset(buf, 0, 1024);
        free(buf);
    }
    mbedtls_x509write_crt_free(&crt);
    mbedtls_pk_free(&pk);
    return result;
}

esp_err_t tls_cert_init(void)
{
    if (load() != ESP_OK || s_key_len == 0 || s_crt_len == 0) {
        ESP_LOGW(TAG, "brak certyfikatu TLS - tworzenie nowego klucza ECDSA P-256");
        if (generate() != ESP_OK) {
            return ESP_FAIL;
        }
        esp_err_t err = save();
        if (err != ESP_OK) {
            // Certyfikat działa do restartu; po restarcie powstałby nowy i łącznik by go odrzucił.
            ESP_LOGE(TAG, "nie udało się zapisać certyfikatu: %s", esp_err_to_name(err));
        }
    }
    uint8_t fp[M2S_SHA256_LEN];
    m2s_sha256(s_crt, s_crt_len, fp);
    m2s_hex_encode(fp, sizeof(fp), s_fp_hex, sizeof(s_fp_hex));
    char pretty[M2S_SHA256_LEN * 3];
    tls_cert_fingerprint_pretty(pretty, sizeof(pretty));
    ESP_LOGW(TAG, "odcisk certyfikatu (SHA-256): %s", pretty);
    return ESP_OK;
}

const uint8_t *tls_cert_der(size_t *len)
{
    *len = s_crt_len;
    return s_crt;
}

const uint8_t *tls_key_der(size_t *len)
{
    *len = s_key_len;
    return s_key;
}

const char *tls_cert_fingerprint_hex(void)
{
    return s_fp_hex;
}

void tls_cert_fingerprint_pretty(char *out, size_t cap)
{
    // Wielkie litery z dwukropkami, jak w przeglądarkach i `openssl x509 -fingerprint -sha256`.
    size_t pos = 0;
    for (size_t i = 0; s_fp_hex[2 * i] && pos + 3 < cap; i++) {
        if (i) {
            out[pos++] = ':';
        }
        for (int k = 0; k < 2; k++) {
            char c = s_fp_hex[2 * i + k];
            out[pos++] = (c >= 'a' && c <= 'f') ? (char)(c - 'a' + 'A') : c;
        }
    }
    out[pos] = '\0';
}
