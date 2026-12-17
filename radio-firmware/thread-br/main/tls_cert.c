// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Klucz i certyfikat TLS pudełka. Przy pierwszym starcie (albo po kasowaniu pamięci) pudełko
// tworzy klucz ECDSA P-256 i certyfikat podpisany samym sobą (CN i SAN z nazwą pudełka),
// zapisuje oba w NVS (DER) i używa ich odtąd zawsze - także po OTA. Łącznik zapamiętuje skrót
// SHA-256 certyfikatu przy przejęciu i potem nie rozmawia z innym certyfikatem pod tym `id`.
// Nowy klucz powstaje tylko po kasowaniu NVS (`factory-reset yes`, wgranie z kasowaniem).
//
// Zasada „nie po cichu”: każda zmiana klucza zrywa przypięcie w łączniku, więc
//  - klucz i certyfikat są jednym wpisem NVS (`tls`, zapis atomowy) - nowy klucz powstaje tylko
//    wtedy, gdy tego wpisu nie ma (ESP_ERR_NVS_NOT_FOUND);
//  - każdy inny błąd odczytu albo wpis uszkodzony: wpis zostaje nietknięty, HTTPS się nie uruchamia,
//    konsola (`status`) pokazuje błąd; następny start próbuje odczytu od nowa;
//  - nieudany zapis nowego klucza: HTTPS się nie uruchamia (klucz z pamięci zmieniłby się przy
//    następnym starcie, a łącznik przypiąłby go w międzyczasie); następny start tworzy klucz od nowa.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bootloader_random.h"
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
#define BLOB "tls"  // [dł. klucza: 2 B LE][dł. certyfikatu: 2 B LE][klucz DER][certyfikat DER]
#define KEY_MAX 160
#define CRT_MAX 640
#define BLOB_MAX (4 + KEY_MAX + CRT_MAX)

static uint8_t s_key[KEY_MAX];
static size_t s_key_len;
static uint8_t s_crt[CRT_MAX];
static size_t s_crt_len;
static char s_fp_hex[M2S_SHA256_LEN * 2 + 1];
static tls_cert_state_t s_state = TLS_CERT_NONE;
static esp_err_t s_err = ESP_OK;

// Generator sprzętowy (esp_fill_random). Dokumentacja ESP-IDF v5.5 dla C6 i C5
// (docs/en/api-reference/system/random.rst): RNG daje liczby prawdziwie losowe, gdy działa
// podsystem radiowy (Wi-Fi po esp_wifi_start, 802.15.4 po esp_openthread_init) albo źródło
// entropii SAR ADC włączone przez bootloader_random_enable(); po starcie aplikacji, zanim radio
// ruszy, są tylko liczby pseudolosowe. Dlatego tworzenie klucza idzie przed Wi-Fi i Thread
// (main.c), w oknie bootloader_random_enable()/disable() - niezależnie od tego, czy pudełko ma
// już dane Wi-Fi (świeże pudełko ich nie ma, a właśnie wtedy powstaje klucz). Ta sama strona:
// bootloader_random_disable() trzeba wywołać przed włączeniem Wi-Fi/802.15.4 i ADC.
static int rng(void *ctx, unsigned char *buf, size_t len)
{
    (void)ctx;
    esp_fill_random(buf, len);
    return 0;
}

// Wpis jest poprawny, gdy klucz i certyfikat dają się odczytać i do siebie pasują.
static bool valid_pair(void)
{
    mbedtls_pk_context key;
    mbedtls_x509_crt crt;
    mbedtls_pk_init(&key);
    mbedtls_x509_crt_init(&crt);
    bool ok = mbedtls_pk_parse_key(&key, s_key, s_key_len, NULL, 0, rng, NULL) == 0 &&
              mbedtls_x509_crt_parse_der(&crt, s_crt, s_crt_len) == 0 &&
              mbedtls_pk_check_pair(&crt.pk, &key, rng, NULL) == 0;
    mbedtls_x509_crt_free(&crt);
    mbedtls_pk_free(&key);
    return ok;
}

static esp_err_t load(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READONLY, &h);
    if (err != ESP_OK) {
        return err;  // ESP_ERR_NVS_NOT_FOUND: przestrzeni nazw jeszcze nie ma - tak jak brak wpisu
    }
    uint8_t *blob = malloc(BLOB_MAX);
    if (!blob) {
        nvs_close(h);
        return ESP_ERR_NO_MEM;
    }
    size_t len = BLOB_MAX;
    err = nvs_get_blob(h, BLOB, blob, &len);
    nvs_close(h);
    if (err == ESP_OK && len < 4) {
        err = ESP_ERR_INVALID_SIZE;
    }
    if (err == ESP_OK) {
        size_t kl = blob[0] | (size_t)blob[1] << 8;
        size_t cl = blob[2] | (size_t)blob[3] << 8;
        if (kl == 0 || cl == 0 || kl > KEY_MAX || cl > CRT_MAX || 4 + kl + cl != len) {
            err = ESP_ERR_INVALID_SIZE;
        } else {
            memcpy(s_key, blob + 4, kl);
            memcpy(s_crt, blob + 4 + kl, cl);
            s_key_len = kl;
            s_crt_len = cl;
            if (!valid_pair()) {
                err = ESP_ERR_INVALID_CRC;
            }
        }
    }
    memset(blob, 0, BLOB_MAX);
    free(blob);
    if (err != ESP_OK) {
        memset(s_key, 0, sizeof(s_key));
        s_key_len = s_crt_len = 0;
    }
    return err;
}

static esp_err_t save(void)
{
    uint8_t *blob = malloc(BLOB_MAX);
    if (!blob) {
        return ESP_ERR_NO_MEM;
    }
    blob[0] = (uint8_t)s_key_len;
    blob[1] = (uint8_t)(s_key_len >> 8);
    blob[2] = (uint8_t)s_crt_len;
    blob[3] = (uint8_t)(s_crt_len >> 8);
    memcpy(blob + 4, s_key, s_key_len);
    memcpy(blob + 4 + s_key_len, s_crt, s_crt_len);
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err == ESP_OK) {
        err = nvs_set_blob(h, BLOB, blob, 4 + s_key_len + s_crt_len);
        if (err == ESP_OK) {
            err = nvs_commit(h);
        }
        nvs_close(h);
    }
    memset(blob, 0, BLOB_MAX);
    free(blob);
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
    esp_err_t err = load();
    if (err == ESP_ERR_NVS_NOT_FOUND) {
        ESP_LOGW(TAG, "brak certyfikatu TLS - tworzenie nowego klucza ECDSA P-256");
        bootloader_random_enable();  // źródło entropii SAR ADC na czas tworzenia klucza (wyżej)
        err = generate();
        bootloader_random_disable();  // przed startem Wi-Fi i 802.15.4
        if (err != ESP_OK) {
            s_state = TLS_CERT_GEN_FAILED;
        } else if ((err = save()) != ESP_OK) {
            s_state = TLS_CERT_SAVE_FAILED;
        } else {
            s_state = TLS_CERT_NEW;
        }
    } else if (err != ESP_OK) {
        s_state = TLS_CERT_LOAD_FAILED;
    } else {
        s_state = TLS_CERT_OK;
    }
    s_err = err;
    if (err != ESP_OK) {
        memset(s_key, 0, sizeof(s_key));
        s_key_len = s_crt_len = 0;
        s_fp_hex[0] = '\0';
        ESP_LOGE(TAG, "%s (%s) - API HTTPS wyłączone; następny start spróbuje ponownie, nowy klucz tylko "
                 "po `factory-reset yes`", tls_cert_state_text(), esp_err_to_name(err));
        return err;
    }
    uint8_t fp[M2S_SHA256_LEN];
    m2s_sha256(s_crt, s_crt_len, fp);
    m2s_hex_encode(fp, sizeof(fp), s_fp_hex, sizeof(s_fp_hex));
    char pretty[M2S_SHA256_LEN * 3];
    tls_cert_fingerprint_pretty(pretty, sizeof(pretty));
    ESP_LOGW(TAG, "odcisk certyfikatu (SHA-256): %s", pretty);
    return ESP_OK;
}

tls_cert_state_t tls_cert_state(void)
{
    return s_state;
}

esp_err_t tls_cert_error(void)
{
    return s_err;
}

const char *tls_cert_state_text(void)
{
    switch (s_state) {
    case TLS_CERT_OK:
        return "certyfikat TLS wczytany";
    case TLS_CERT_NEW:
        return "nowy certyfikat TLS utworzony i zapisany";
    case TLS_CERT_LOAD_FAILED:
        return "błąd odczytu certyfikatu TLS z NVS (wpis zostawiony bez zmian)";
    case TLS_CERT_GEN_FAILED:
        return "nie udało się utworzyć certyfikatu TLS";
    case TLS_CERT_SAVE_FAILED:
        return "nie udało się zapisać nowego certyfikatu TLS w NVS";
    case TLS_CERT_NONE:
    default:
        return "certyfikat TLS jeszcze nie wczytany";
    }
}

bool tls_cert_ready(void)
{
    return s_state == TLS_CERT_OK || s_state == TLS_CERT_NEW;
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
