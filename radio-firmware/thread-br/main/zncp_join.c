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

#include "esp_log.h"

typedef struct {
    uint8_t src[8];       // router, przez który urządzenie dołącza (albo koordynator)
    uint8_t dev[8];
    uint16_t short_addr;
    uint8_t status;       // 0 bezpieczny powrót, 1 dołączenie, 2 odejście, 3 powrót bez klucza
    const void *tlvs;
} update_device_ind_t;
_Static_assert(offsetof(update_device_ind_t, short_addr) == 16 && offsetof(update_device_ind_t, status) == 18,
               "układ APSME-UPDATE-DEVICE.indication");

#define JOINER_STEP 8     // bajt wpisu z numerem bieżącego kroku dołączania

extern void apsme_update_device_indication(const update_device_ind_t *ind);
extern uint8_t *zdo_tc_joiner_list_find_by_extaddr(const uint8_t *ieee);
extern int zdo_app_tc_reject_joiner(const uint8_t *ieee);
extern bool nwk_is_permit_joining(void);

void m2s_update_device_indication(const update_device_ind_t *ind);

const char m2s_zncp_join = 1;  // wciąga ten plik do linkowania (CMakeLists.txt)

// Zadanie stosu. Usuwa wpis poprzedniej próby, a oryginał zakłada nowy i wysyła klucz sieci od początku.
// Przy zamkniętej sieci bez zmian: oryginał i tak nie przyjmie nowego urządzenia.
void m2s_update_device_indication(const update_device_ind_t *ind)
{
    uint8_t *joiner = NULL;
    if (ind->status == 1 && nwk_is_permit_joining()) {
        joiner = zdo_tc_joiner_list_find_by_extaddr(ind->dev);
    }
    if (joiner) {
        ESP_LOGW("m2s_zncp", "0x%04x: ponowne skojarzenie w trakcie dołączania - klucz sieci jeszcze raz",
                 ind->short_addr);
        // Odrzucenie wpisu w kroku powyżej 3 wysyła Remove Device i nowo dołączone urządzenie wychodzi z sieci.
        // Krok 0 daje samo usunięcie wpisu i sygnał nieudanej autoryzacji poprzedniej próby.
        joiner[JOINER_STEP] = 0;
        zdo_app_tc_reject_joiner(ind->dev);
    }
    apsme_update_device_indication(ind);
}
