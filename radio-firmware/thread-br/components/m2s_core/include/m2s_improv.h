// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Protokół Improv Wi-Fi przez port szeregowy (https://www.improv-wifi.com/serial/),
// napisany od zera według opisu protokołu i zachowania klienta `sdk-serial-js`
// (ESP Web Tools). Czysty C bez zależności od ESP-IDF - testowany na komputerze.
//
// Ramka: "IMPROV" | wersja (1) | typ | długość danych | dane | suma kontrolna,
// suma = młodszy bajt sumy wszystkich poprzednich bajtów (łącznie z "IMPROV").
// Klient po ramce wysyła jeszcze znak nowej linii; parser go pomija.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define IMPROV_SERIAL_VERSION 1
#define IMPROV_HEADER_LEN 9          // "IMPROV" + wersja + typ + długość
#define IMPROV_MAX_FRAME (IMPROV_HEADER_LEN + 255 + 1)

// Typy ramek
#define IMPROV_TYPE_CURRENT_STATE 0x01
#define IMPROV_TYPE_ERROR_STATE 0x02
#define IMPROV_TYPE_RPC 0x03
#define IMPROV_TYPE_RPC_RESULT 0x04

// Stany
#define IMPROV_STATE_READY 0x02          // „authorized” - przez port szeregowy zawsze
#define IMPROV_STATE_PROVISIONING 0x03
#define IMPROV_STATE_PROVISIONED 0x04

// Błędy
#define IMPROV_ERR_NONE 0x00
#define IMPROV_ERR_INVALID_RPC 0x01
#define IMPROV_ERR_UNKNOWN_RPC 0x02
#define IMPROV_ERR_UNABLE_TO_CONNECT 0x03
#define IMPROV_ERR_UNKNOWN 0xFF

// Polecenia RPC
#define IMPROV_CMD_WIFI_SETTINGS 0x01
#define IMPROV_CMD_GET_CURRENT_STATE 0x02
#define IMPROV_CMD_GET_DEVICE_INFO 0x03
#define IMPROV_CMD_GET_WIFI_NETWORKS 0x04
#define IMPROV_CMD_GET_NETWORK_STATE 0x07

// Flagi odpowiedzi na GET_NETWORK_STATE
#define IMPROV_NET_ONLINE 0x01
#define IMPROV_NET_WIFI 0x02
#define IMPROV_NET_THREAD 0x08

/**
 * Ocena początku bufora pod kątem ramki Improv.
 * @return  -1: to nie jest ramka Improv (bajty należą do zwykłej linii konsoli),
 *           0: potrzeba więcej bajtów,
 *          >0: pełna długość ramki (bufor ma co najmniej tyle bajtów).
 */
int improv_frame_need(const uint8_t *buf, size_t len);

typedef struct {
    uint8_t type;
    const uint8_t *data;   // wskazuje do bufora wejściowego
    uint8_t data_len;
} improv_frame_t;

/** Sprawdza wersję i sumę kontrolną pełnej ramki. Zwraca IMPROV_ERR_*. */
int improv_parse_frame(const uint8_t *frame, size_t len, improv_frame_t *out);

#define IMPROV_SSID_MAX 32
#define IMPROV_PASS_MAX 64

typedef struct {
    uint8_t command;
    char ssid[IMPROV_SSID_MAX + 1];
    char password[IMPROV_PASS_MAX + 1];
} improv_rpc_t;

/**
 * Rozbiera dane ramki RPC: polecenie | długość | dane. Dla WIFI_SETTINGS kopiuje
 * nazwę sieci (1-32 bajty) i hasło (0-64 bajty) z zakończeniem zerem.
 * Zwraca IMPROV_ERR_NONE albo IMPROV_ERR_INVALID_RPC.
 */
int improv_parse_rpc(const uint8_t *data, size_t len, improv_rpc_t *out);

/**
 * Buduje pełną ramkę (bez znaku nowej linii). Zwraca długość albo 0, gdy brak miejsca
 * lub dane są dłuższe niż 255 bajtów.
 */
size_t improv_build_frame(uint8_t *out, size_t cap, uint8_t type, const uint8_t *data, size_t data_len);

/**
 * Buduje dane wyniku RPC: polecenie | łączna długość | (długość, tekst)*.
 * Zwraca długość albo 0, gdy całość nie mieści się w 255 bajtach danych.
 */
size_t improv_build_rpc_result(uint8_t *out, size_t cap, uint8_t command, const char *const *strings, size_t count);

/** Czyści hasło z pamięci (żeby nie zostało w buforach). */
void improv_rpc_wipe(improv_rpc_t *rpc);

#ifdef __cplusplus
}
#endif
