// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Pudełko Zigbee z koordynatorem na układzie (rodzaj zigbee-ncp): protokół M2S-ZNCP między pudełkiem
// a łącznikiem. Czysty C bez ESP-IDF, testowany na komputerze (test/test_core.c). Opis protokołu:
// radio-firmware/README.md, „Protokół M2S-ZNCP”.
//
// Ramka (wszystkie liczby little-endian):
//   A5 5A | len:u16 | type:u8 cmd:u8 id:u32 dane... | crc:u16
// `len` = długość części od `type` do końca danych (6..M2S_ZNCP_MAX_BODY), `crc` = CRC-16/CCITT-FALSE
// tej samej części. Ta sama ramka idzie przez TLS i przez port szeregowy (tam znacznik i CRC pozwalają
// pominąć wtrącone linie dziennika: tekst ASCII nigdy nie zawiera bajtu 0xA5).
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Tylko dla wariantu C5 5 GHz. Wiek sesji i czas od PING w ms (-1: brak PING).
static inline bool m2s_zncp_medium_allowed(int64_t connected_ms, int64_t ping_age_ms,
                                            bool active_tls, int wifi_channel)
{
    return active_tls && wifi_channel > 14 && connected_ms >= 60000 &&
           ping_age_ms >= 0 && ping_age_ms < 65000 && ping_age_ms <= connected_ms;
}

#define M2S_ZNCP_PROTO 1
#define M2S_ZNCP_SYNC0 0xA5
#define M2S_ZNCP_SYNC1 0x5A
#define M2S_ZNCP_HDR 6                // type, cmd, id
#define M2S_ZNCP_MAX_BODY 1024        // nagłówek + dane
#define M2S_ZNCP_MAX_PAYLOAD (M2S_ZNCP_MAX_BODY - M2S_ZNCP_HDR)
#define M2S_ZNCP_OVERHEAD 6           // znacznik (2), długość (2), CRC (2)
#define M2S_ZNCP_MAX_FRAME (M2S_ZNCP_MAX_BODY + M2S_ZNCP_OVERHEAD)
#define M2S_ZNCP_MAX_ASDU 256         // największe dane APS w poleceniu SEND i zdarzeniu APS_IND

// Typy ramek.
enum {
    M2S_ZNCP_REQ = 0x01,  // łącznik -> pudełko, `id` = numer zapytania (dowolny, wraca w odpowiedzi)
    M2S_ZNCP_RSP = 0x02,  // pudełko -> łącznik, `id` = numer zapytania
    M2S_ZNCP_EVT = 0x03,  // pudełko -> łącznik, `id` = kolejny numer zdarzenia (od 1, bez przerw)
};

// Polecenia (REQ/RSP).
enum {
    M2S_ZNCP_HELLO = 0x01,
    M2S_ZNCP_NET_INFO = 0x02,
    M2S_ZNCP_FORM = 0x03,
    M2S_ZNCP_RESET = 0x04,
    M2S_ZNCP_PERMIT = 0x05,
    M2S_ZNCP_SEND = 0x06,
    M2S_ZNCP_GROUP = 0x07,
    M2S_ZNCP_PING = 0x08,
    M2S_ZNCP_KEYS_GET = 0x09,
    M2S_ZNCP_KEY_SET = 0x0A,
    M2S_ZNCP_NEIGHBORS = 0x0B,
    M2S_ZNCP_ENERGY_SCAN = 0x0C,
    M2S_ZNCP_LEAVE_DEVICE = 0x0D,
};

// Zdarzenia (EVT). Pierwsze 4 bajty danych każdego zdarzenia: czas pudełka w ms od startu (u32).
enum {
    M2S_ZNCP_EV_APS = 0x81,
    M2S_ZNCP_EV_JOIN = 0x82,
    M2S_ZNCP_EV_ANNCE = 0x83,
    M2S_ZNCP_EV_LEAVE = 0x84,
    M2S_ZNCP_EV_PERMIT = 0x85,
    M2S_ZNCP_EV_NET = 0x86,
    M2S_ZNCP_EV_AUTH = 0x87,
};

// Pierwszy bajt każdej odpowiedzi.
enum {
    M2S_ZNCP_OK = 0,
    M2S_ZNCP_E_INVALID = 1,     // złe dane zapytania
    M2S_ZNCP_E_NO_MEM = 2,
    M2S_ZNCP_E_BUSY = 3,        // za dużo zapytań w toku albo stos zajęty
    M2S_ZNCP_E_STACK = 4,       // stos odrzucił wywołanie
    M2S_ZNCP_E_NO_NETWORK = 5,
    M2S_ZNCP_E_TIMEOUT = 6,     // stos nie potwierdził nadania w czasie
    M2S_ZNCP_E_DELIVERY = 7,    // potwierdzenie APS z błędem (drugi bajt: kod stosu)
    M2S_ZNCP_E_UNKNOWN = 8,     // nieznane polecenie
    M2S_ZNCP_E_VERSION = 9,     // nieobsługiwana wersja protokołu
    M2S_ZNCP_E_NOT_FOUND = 10,
};

// Tryb adresu w SEND i APS_IND (jak APS: 1 grupa, 2 adres krótki, 3 adres IEEE). Rozgłoszenie to tryb 2
// z adresem 0xFFF8..0xFFFF.
enum {
    M2S_ZNCP_ADDR_GROUP = 1,
    M2S_ZNCP_ADDR_NWK = 2,
    M2S_ZNCP_ADDR_IEEE = 3,
};

// Opcje nadania w SEND (bity jak APSDE-DATA.request TxOptions).
#define M2S_ZNCP_TX_SECURITY 0x01  // szyfrowanie APS kluczem łącza
#define M2S_ZNCP_TX_ACK 0x04       // potwierdzenie APS
#define M2S_ZNCP_TX_FRAG 0x08      // fragmentacja dozwolona

uint16_t m2s_zncp_crc16(const uint8_t *data, size_t n);

/** Koduje ramkę; zwraca długość albo 0 (brak miejsca, za długie dane). */
size_t m2s_zncp_encode(uint8_t *out, size_t cap, uint8_t type, uint8_t cmd, uint32_t id, const uint8_t *payload,
                       size_t len);

typedef struct {
    uint8_t type;
    uint8_t cmd;
    uint32_t id;
    const uint8_t *payload;  // wskazuje do bufora dekodera - ważne do następnego wywołania feed
    size_t len;
} m2s_zncp_frame_t;

typedef struct {
    uint8_t buf[M2S_ZNCP_MAX_FRAME];
    size_t len;
    uint32_t bad_frames;     // zła suma kontrolna albo długość (po nich szukanie następnego znacznika)
    uint32_t skipped_bytes;  // bajty spoza ramek (np. dziennik na porcie szeregowym)
    size_t consume;          // długość ramki oddanej w poprzednim wywołaniu (usuwana na początku następnego)
} m2s_zncp_dec_t;

void m2s_zncp_dec_init(m2s_zncp_dec_t *d);

/**
 * Podaje bajty dekoderowi. Zwraca true, gdy powstała ramka (w `*f`); `*used` = ile bajtów z `data`
 * zużyto - resztę podać w kolejnym wywołaniu. false = wszystkie bajty zużyte, ramki brak.
 */
bool m2s_zncp_dec_feed(m2s_zncp_dec_t *d, const uint8_t *data, size_t n, size_t *used, m2s_zncp_frame_t *f);

// ---- odczyt i zapis danych z kontrolą granic ----
typedef struct {
    const uint8_t *p;
    size_t len;
    size_t pos;
    bool err;  // próba odczytu poza końcem - wszystkie dalsze odczyty dają zera
} m2s_rd_t;

void m2s_rd_init(m2s_rd_t *r, const uint8_t *p, size_t len);
uint8_t m2s_rd_u8(m2s_rd_t *r);
uint16_t m2s_rd_u16(m2s_rd_t *r);
uint32_t m2s_rd_u32(m2s_rd_t *r);
void m2s_rd_bytes(m2s_rd_t *r, uint8_t *out, size_t n);
/** true = odczytano dokładnie wszystkie dane bez przekroczenia. */
bool m2s_rd_done(const m2s_rd_t *r);

typedef struct {
    uint8_t *p;
    size_t cap;
    size_t len;
    bool err;  // brak miejsca
} m2s_wr_t;

void m2s_wr_init(m2s_wr_t *w, uint8_t *p, size_t cap);
void m2s_wr_u8(m2s_wr_t *w, uint8_t v);
void m2s_wr_u16(m2s_wr_t *w, uint16_t v);
void m2s_wr_u32(m2s_wr_t *w, uint32_t v);
void m2s_wr_bytes(m2s_wr_t *w, const uint8_t *data, size_t n);

// ---- polecenie SEND ----
typedef struct {
    uint8_t dst_mode;
    uint16_t dst_short;  // grupa albo adres krótki
    uint8_t dst_ieee[8];
    uint8_t dst_ep;
    uint8_t src_ep;
    uint16_t profile;
    uint16_t cluster;
    uint8_t tx_options;
    uint8_t radius;
    uint16_t asdu_len;
    const uint8_t *asdu;  // wskazuje do danych zapytania
} m2s_zncp_send_t;

/** Sprawdza i rozkłada dane SEND. false = złe dane (tryb, długość, nadmiarowe bajty). */
bool m2s_zncp_parse_send(const uint8_t *p, size_t len, m2s_zncp_send_t *out);

/**
 * Czy potwierdzenie stosu (pola jak w nadaniu) dotyczy tego nadania. Stos oddaje adres odbiorcy w tej samej
 * postaci, w jakiej go dostał, więc tryb, adres i oba punkty końcowe muszą się zgadzać.
 */
bool m2s_zncp_confirm_matches(const m2s_zncp_send_t *sent, const m2s_zncp_send_t *confirm);

// ---- licznik ramek NWK w NVS ----
// Zapisany licznik rezerwuje MARGIN kolejnych wartości: po restarcie pudełko zaczyna za nimi (tak samo firmware do
// 0.13.4, więc powrót do niego nie cofa licznika). Nowy zapis powstaje po STEP ramkach. Bez niego pudełko nadaje
// jeszcze do LIMIT i wstrzymuje stos. Reszta zakresu to zapas na ramki wysłane między sprawdzeniami.
#define M2S_ZNCP_FC_STEP 1024
#define M2S_ZNCP_FC_MARGIN 2048
#define M2S_ZNCP_FC_LIMIT 1536
/** Licznik po starcie: nie niższy niż bieżący, zadany i koniec zapisanej rezerwacji. */
uint32_t m2s_zncp_fc_start(uint32_t now, uint32_t at_least, bool known, uint32_t saved);
/** Czy zapisać licznik (nowa rezerwacja). */
bool m2s_zncp_fc_due(bool known, uint32_t saved, uint32_t now);
/** Czy wstrzymać nadawanie do udanego zapisu. */
bool m2s_zncp_fc_spent(bool known, uint32_t saved, uint32_t now);
// ---- wstrzymanie stosu ----
typedef enum {
    M2S_ZNCP_RUN,
    M2S_ZNCP_DISABLED,        // stos nie wystartował: pamięć nieczytelna albo niedokończona zmiana sieci
    M2S_ZNCP_PAUSE_COUNTER,   // brak trwałej rezerwacji licznika ramek NWK
    M2S_ZNCP_PAUSE_EXHAUSTED, // licznik ramek NWK u kresu
    M2S_ZNCP_PAUSE_ADOPT,     // FORM sprzed aktualizacji: po potwierdzeniu OTA restart i dokończenie
    M2S_ZNCP_PAUSE_CONFLICT,  // FORM sprzed aktualizacji, a stara sieć nadal istnieje: rozstrzyga właściciel
} m2s_zncp_pause_t;
/**
 * Czy wstrzymanie pozwala zatwierdzić firmware po OTA. Błąd pamięci nie, bo może go powodować nowy firmware (po
 * czasie próby wraca poprzedni). Pozostałe powody zastał on w NVS i powrót by zaszkodził: poprzedni firmware użyłby
 * ponownie wartości licznika albo nadał starej sieci PAN ID nowej. ADOPT czeka na samo zatwierdzenie.
 */
bool m2s_zncp_ota_ok(m2s_zncp_pause_t pause);

/** false = licznik u kresu, nie mieści się już cała rezerwacja (dalej 32 bity by się przepełniły). */
bool m2s_zncp_fc_fits(uint32_t now);

// ---- polecenie FORM ----
typedef struct {
    uint8_t channel;
    uint16_t pan_id;
    uint8_t ext_pan[8];
    uint8_t key[16];
    uint8_t key_seq;
    uint32_t frame_counter;
    uint8_t ieee[8];  // same zera = adres fabryczny układu
    uint8_t update_id;
} m2s_zncp_form_t;

#define M2S_ZNCP_FORM_LEN 41
bool m2s_zncp_parse_form(const uint8_t *p, size_t len, m2s_zncp_form_t *out);
size_t m2s_zncp_build_form(const m2s_zncp_form_t *f, uint8_t *out, size_t cap);

// ---- kolejka zdarzeń z numerami (bufor cykliczny rekordów zmiennej długości) ----
// Pudełko trzyma ostatnie zdarzenia, żeby po zerwaniu łącza dosłać łącznikowi te, których nie dostał.
// Gdy brakuje miejsca, wypadają najstarsze. Rekord: id:u32, len:u16, dane (gotowa ramka EVT).
typedef struct {
    uint8_t *buf;
    size_t cap;
    size_t head;       // pierwszy bajt najstarszego rekordu
    size_t used;       // zajęte bajty (razem z wypełnieniem na końcu bufora)
    size_t wrap_pad;   // niezajęty ogon bufora przed zawinięciem (rekord nie dzieli się na dwie części)
    uint32_t oldest;   // numer najstarszego rekordu (0 = pusto)
    uint32_t next;     // numer następnego zdarzenia (od 1)
    uint32_t count;
    uint32_t dropped;  // zdarzenia usunięte, zanim ktoś je odczytał (licznik od startu)
} m2s_evq_t;

void m2s_evq_init(m2s_evq_t *q, uint8_t *buf, size_t cap);
/** Dopisuje rekord z numerem q->next (zwraca go; 0 = rekord większy niż cały bufor). */
uint32_t m2s_evq_push(m2s_evq_t *q, const uint8_t *data, size_t len);
/**
 * Kopiuje do `out` rekord o numerze `id`. Zwraca długość, 0 = brak takiego rekordu (jeszcze nie ma
 * albo już wypadł), SIZE_MAX = za mały `out`.
 */
size_t m2s_evq_get(const m2s_evq_t *q, uint32_t id, uint8_t *out, size_t cap);

/**
 * Od którego zdarzenia zacząć wysyłanie po HELLO z ostatnim odebranym numerem `last` (0 = łącznik nie ma
 * nic). `*resumed` = czy łącznik dostanie wszystko po `last` bez luki.
 */
uint32_t m2s_evq_resume_from(const m2s_evq_t *q, uint32_t last, bool *resumed);

// ---- pierwsza linia połączenia TLS: „M2S-ZNCP 1 <token>” ----
#define M2S_ZNCP_HELLO_PREFIX "M2S-ZNCP 1 "

#ifdef __cplusplus
}
#endif
