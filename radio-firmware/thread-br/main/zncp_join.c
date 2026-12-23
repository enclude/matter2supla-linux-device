// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Tylko warianty z esp-zigbee-lib 2.1.1 (CONFIG_M2S_ZB_JOIN_RESTART). Od 2.1.0 centrum zaufania pomija ponowne
// skojarzenie urządzenia, dopóki trwa wpis poprzedniej próby („decyzja 2”), i nie wysyła drugi raz klucza sieci.
// Urządzenie, które nie odebrało pierwszego klucza, nie dołącza (esp-zigbee-sdk #951). 2.0.5 klucz wysyła.
//
// Wywołania apsme_update_device_indication() z aps_commands.c.obj budowa kieruje tutaj (zigbee-join-patch.sh).
// Sam --wrap nie wystarcza, bo w tym obiekcie jest też słaba definicja tej funkcji. Poniższe deklaracje odtworzono
// z kodu biblioteki 2.1.1, jednakowego dla C5 i C6. Inny kod biblioteki przerywa budowę na sumie kontrolnej.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "esp_log.h"
#include "zncp_join.h"

typedef struct {
    uint8_t src[8];       // router, przez który urządzenie dołącza (albo koordynator)
    uint8_t dev[8];
    uint16_t short_addr;
    uint8_t status;       // 0 bezpieczny powrót, 1 dołączenie, 2 odejście, 3 powrót bez klucza
    const void *tlvs;
} update_device_ind_t;
_Static_assert(offsetof(update_device_ind_t, short_addr) == 16 && offsetof(update_device_ind_t, status) == 18,
               "układ APSME-UPDATE-DEVICE.indication");

// Wpis dołączającego (16 B, zdo_app_tc.c). Kroki wykonuje zdo_tc_perform_next_joiner_op() według maski: 0 klucz łącza,
// 1 negocjacja klucza (DLK, przed kluczem sieci), 4 klucz sieci, 5 oczekiwanie na wymianę klucza TC, 6 koniec.
//   skojarzenie (status 1)            maska 0x31, po wysłaniu klucza sieci czeka w kroku 5 z pustą maską
//   skojarzenie z negocjacją klucza   maska 0x5e/0x5f, czeka w kroku 1, po kluczu sieci od razu koniec
//   powrót przez TC (status 3)        maska 0x10/0x11, czeka w kroku 4, bit JOINER_ASSOCIATED wyzerowany
enum {
    JOINER_STEP = 8,        // bieżący krok
    JOINER_TODO = 9,        // maska kroków do wykonania
    JOINER_FLAGS = 14,
    JOINER_SUSPENDED = 0x01,
    JOINER_ASSOCIATED = 0x02,  // wpis powstał ze statusu 1
    STEP_WAIT_TCLK = 5,
};

// Wyszukiwanie klucza łącza (aps_secur_keys.c): maska stanów i rodzajów klucza.
typedef struct {
    const uint8_t *ieee;
    uint8_t states;       // 1 tymczasowy, 2 niepotwierdzony (wysłany na Request-Key), 4 potwierdzony
    uint8_t types;        // 1 własny, 2 wspólny
} key_query_t;
_Static_assert(offsetof(key_query_t, states) == sizeof(void *) && offsetof(key_query_t, types) == sizeof(void *) + 1,
               "układ zapytania o klucz łącza");

extern void apsme_update_device_indication(const update_device_ind_t *ind);
extern uint8_t *zdo_tc_joiner_list_find_by_extaddr(const uint8_t *ieee);
extern int zdo_app_tc_reject_joiner(const uint8_t *ieee);
extern bool nwk_is_permit_joining(void);
extern void *aps_secur_key_pair_find(const key_query_t *query);

void m2s_update_device_indication(const update_device_ind_t *ind);

const char m2s_zncp_join = 1;  // wciąga ten plik do linkowania (CMakeLists.txt)

// Ponowienia w bieżącym oknie parowania. Po wyczerpaniu limitu albo tablicy działa samo zachowanie biblioteki:
// urządzenie dostaje kolejną szansę dopiero po upływie czasu wpisu.
static struct {
    uint8_t ieee[8];
    uint8_t count;
} s_restarts[ZNCP_JOIN_DEVICES];

void zncp_join_window_closed(void)
{
    memset(s_restarts, 0, sizeof(s_restarts));
}

static bool restart_allowed(const uint8_t *ieee)
{
    for (size_t i = 0; i < ZNCP_JOIN_DEVICES; i++) {
        if (s_restarts[i].count == 0) {
            memcpy(s_restarts[i].ieee, ieee, 8);
        } else if (memcmp(s_restarts[i].ieee, ieee, 8) != 0) {
            continue;
        }
        if (s_restarts[i].count == ZNCP_JOIN_RESTARTS) {
            return false;
        }
        s_restarts[i].count++;
        return true;
    }
    return false;
}

/** Klucz sieci wysłany po skojarzeniu, a urządzenie nie zaczęło wymiany klucza z centrum zaufania. */
static bool stuck_after_network_key(const uint8_t *joiner, const uint8_t *ieee)
{
    if (joiner[JOINER_STEP] != STEP_WAIT_TCLK || joiner[JOINER_TODO] != 0 ||
        (joiner[JOINER_FLAGS] & (JOINER_SUSPENDED | JOINER_ASSOCIATED)) != JOINER_ASSOCIATED) {
        return false;
    }
    // Krok 5 trwa też podczas wymiany klucza. Request-Key tworzy klucz niepotwierdzony, Verify-Key go potwierdza,
    // a przy skojarzeniu krok 0 usuwa wszystkie klucze urządzenia poza tymczasowym.
    const key_query_t exchange = {.ieee = ieee, .states = 2 | 4, .types = 1 | 2};
    return aps_secur_key_pair_find(&exchange) == NULL;
}

// Zadanie stosu. Usuwa wpis poprzedniej próby, a oryginał zakłada nowy i wysyła klucz sieci od początku.
// Przy zamkniętej sieci bez zmian: oryginał i tak nie przyjmie nowego urządzenia.
void m2s_update_device_indication(const update_device_ind_t *ind)
{
    if (ind->status == 1 && nwk_is_permit_joining()) {
        uint8_t *joiner = zdo_tc_joiner_list_find_by_extaddr(ind->dev);
        if (joiner && stuck_after_network_key(joiner, ind->dev)) {
            if (restart_allowed(ind->dev)) {
                ESP_LOGW("m2s_zncp", "0x%04x: ponowne skojarzenie w trakcie dołączania - klucz sieci jeszcze raz",
                         ind->short_addr);
                // Odrzucenie wpisu w kroku powyżej 3 wysyła Remove Device i nowo dołączone urządzenie wychodzi
                // z sieci. Krok 0 daje samo usunięcie wpisu i sygnał nieudanej autoryzacji poprzedniej próby.
                joiner[JOINER_STEP] = 0;
                zdo_app_tc_reject_joiner(ind->dev);
            } else {
                ESP_LOGW("m2s_zncp", "0x%04x: limit ponowień klucza sieci w tym oknie parowania", ind->short_addr);
            }
        }
    }
    apsme_update_device_indication(ind);
}
