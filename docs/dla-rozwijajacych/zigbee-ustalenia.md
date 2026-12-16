# Zigbee: ustalenia z rozmowy 2026-12-16

**Uwaga:** część ustaleń poniżej jest nieaktualna - zweryfikowane informacje o bibliotekach, model dongla, wynik próby na sprzęcie i decyzja o radiach po sieci są w [planie](plan-esp-import-zigbee.md), a opis gotowej obsługi Zigbee w [Zigbee](../instrukcja/zigbee.md).

Zapis burzy mózgów o dołożeniu Zigbee do bramki Matter2Supla. Rozmowa zaczęła się w repozytorium wersji ESP (`matter2supla-esp`) i tam powstał kod próbny; wniosek końcowy dotyczy tego repozytorium. W tym repozytorium nie zmieniono żadnego kodu.

Przy każdej informacji jest zaznaczone, skąd pochodzi: **sprawdzone** (w kodzie, nagłówkach albo budową), **z pamięci** (do weryfikacji przed użyciem) albo **decyzja użytkownika**.

## Stan na koniec rozmowy

- **Decyzja użytkownika:** Zigbee ma trafić do wersji Linux. Użytkownik ma już działające Zigbee2MQTT z donglem.
- **Decyzja użytkownika:** bez dodatkowej usługi w rodzaju Zigbee2MQTT. Całe parowanie i sterowanie urządzeniami Zigbee, w tym łączenie w grupy, ma odbywać się w naszej bramce: łącznik `bridge` sam jest kontrolerem Zigbee i rozmawia z donglem bezpośrednio.
- **Decyzja użytkownika:** MQTT między `bridge` a `supla-device` zostaje bez zmian.
- Nic z Zigbee nie zostało uruchomione na sprzęcie, w żadnym z repozytoriów.

## Wariant przyjęty: Zigbee bezpośrednio w łączniku

```text
urządzenia Zigbee ── dongle ── bridge (stos Zigbee w procesie łącznika) ─┐
urządzenia Matter ── matter-server ── bridge ─────────────────────────────┴─ MQTT ── supla-device ── SUPLA Cloud
```

Wymagania użytkownika dla tego wariantu:

- parowanie urządzeń Zigbee z panelu bramki (otwarcie sieci, lista, usuwanie),
- sterowanie i stan przez te same kanały SUPLA co urządzenia Matter,
- grupy (np. kilka świateł jako jeden kanał) tworzone w panelu bramki, tak jak dzisiejsze grupy świateł Matter,
- żadnej osobnej usługi ani panelu do obsługi Zigbee.

Tego wariantu rozmowa nie zdążyła przeanalizować. Punkty wyjścia, wszystkie **z pamięci**:

- Łącznik jest w Pythonie (asyncio), więc naturalnym kandydatem jest biblioteka `zigpy` z biblioteką radia dla posiadanego dongla (`zigpy-znp` dla układów Texas Instruments CC2652, `bellows` dla Silicon Labs EFR32) oraz `zha-quirks` dla urządzeń niestandardowych. Istnieje też samodzielna biblioteka `zha` wydzielona z Home Assistanta.
- Baza urządzeń niestandardowych (zwłaszcza Tuya) jest w `zha-quirks` mniejsza niż w Zigbee2MQTT.
- Jeden dongle obsługuje jeden program naraz. Przejęcie dongla przez łącznik oznacza wyłączenie Zigbee2MQTT albo drugi dongle i drugą sieć.
- `zigpy` potrafi odtworzyć sieć z kopii koordynatora w formacie używanym przez Zigbee2MQTT (`coordinator_backup.json`), więc przeniesienie sieci bez ponownego parowania może być możliwe.

Do sprawdzenia przed startem prac:

1. Model dongla użytkownika i układ w nim (od tego zależy biblioteka radia).
2. Czy sieć z Zigbee2MQTT ma zostać przeniesiona, czy ma powstać nowa.
3. Stan i licencje bibliotek `zigpy`, `zha`, `zha-quirks` (projekt jest na GPL-2.0-or-later).
4. Grupy: czy mają być grupami Zigbee (jedna ramka do wszystkich świateł, równoczesna reakcja), czy grupami łącznika jak dla Matter (polecenie do każdego światła osobno), i czy grupa może mieszać urządzenia Zigbee i Matter.

## Wariant odrzucony przez użytkownika: przez Zigbee2MQTT

Analizowany tuż przed decyzją; zostaje jako punkt odniesienia.

```text
urządzenia Zigbee ── dongle ── zigbee2mqtt ──┐
urządzenia Matter ── matter-server ── bridge ─┴─ MQTT (Mosquitto) ── supla-device ── SUPLA Cloud
```

- Zigbee2MQTT publikuje na brokerze, którego stos już używa, a `bridge` jest klientem MQTT.
- Ujednolica urządzenia w opisie `exposes`, łącznie z niestandardowymi urządzeniami Tuya.
- Przy istniejącej instalacji Zigbee2MQTT nie trzeba nowego sprzętu ani ponownego parowania. Gdy działa na innej maszynie, `bridge` potrzebuje drugiego połączenia MQTT albo mostka między brokerami.
- **Z pamięci:** ESP32-C6 jako koordynator ma w Zigbee2MQTT obsługę tylko eksperymentalną; typowe adaptery to układy CC2652 i EFR32.

## Co trzeba zmienić w tym repozytorium (oba warianty)

Ocena z przejrzenia struktury i dokumentacji; plików `core.py` i `manager.py` nie czytano w całości.

| Część | Zakres |
| --- | --- |
| Tożsamość urządzenia w `devices.yaml` | dziś `node_id` + `endpoint`; Zigbee wymaga adresu IEEE |
| Drugie źródło stanu w `core.py` | stan jest liczony z atrybutów Matter (`endpoint/klaster/atrybut`) |
| Rozpoznanie typu w `manager.py` | mapowanie urządzenia Zigbee na typy z `DEVICE_TYPES` |
| Panel | parowanie Zigbee (otwarcie sieci), lista, urządzenia bez kanału |
| Kopia zapasowa | klucz sieci Zigbee i baza urządzeń |
| Instalacja | rozpoznanie dongla, stała nazwa portu (reguła udev), opcjonalny plik compose |

Bez zmian mogą zostać kanały `supla-device` i jego rozszerzenia: łącznik tłumaczy stan Zigbee na istniejące tematy `m2s/.../onoff|light_cct|light_rgb|meter|climate|leak/state`.

Zasada trwałości kanałów SUPLA obowiązuje tak samo: urządzenie Zigbee dostaje kanał dopiero, gdy jego typ jest pewny.

## Przebieg rozmowy

### 1. Zigbee w wersji ESP (S3 + C6)

Punkt wyjścia: bramka ESP to ESP32-S3 (kontroler Matter, router graniczny Thread, klient SUPLA, panel) i ESP32-C6 albo C5 jako radio Thread (`ot_rcp`, Spinel po UART 460800).

Trzy warianty:

| | A. Jedno C6, dwie sieci | B. Drugie C6 jako radio Zigbee | C. Drugie C6 z pełnym stosem Zigbee |
| --- | --- | --- | --- |
| Sprzęt | bez zmian | + C6, 2 przewody | + C6, 2 przewody |
| Stos Zigbee | na S3 | na S3 | na C6 |
| Kanał radiowy | wspólny z Thread | niezależny | niezależny |
| Koszt pamięci S3 | duży | duży | mały |
| Stan sieci Zigbee | S3 | S3 | C6 |

- **Sprawdzone** (obraz `espressif/idf:release-v5.5`): ESP-IDF ma opcje `OPENTHREAD_MULTIPAN_HOST_ENABLE`, `OPENTHREAD_MULTIPAN_RCP_ENABLE` i `IEEE802154_MULTI_PAN_ENABLE` (do 4 interfejsów), a `esp_radio_spinel.h` osobne indeksy dla Zigbee i OpenThread. W kodzie hosta jest komentarz „TZ-563: Implement the function… for multipan rcp”, więc tryb wygląda na niedokończony.
- **Sprawdzone** (dokumentacja pamięci wersji ESP): minimum wolnej pamięci wewnętrznej S3 to ok. 111-117 KB, największy blok 72-78 KB, PSRAM prawie pusta.
- Rekomendacja dla ESP: wariant C. Stos Zigbee poza S3, niezależny kanał, awaria Zigbee nie dotyka Matter.

### 2. Dlaczego nie wspólny UART dla dwóch C6

- Wyjścia TX są typu push-pull; dwa na jednej linii zwierają się, gdy jedno nadaje zero, a drugie trzyma stan spoczynkowy.
- Oba radia nadają w dowolnej chwili, a UART nie ma arbitrażu ani wykrywania kolizji.
- Protokoły nie mają adresowania urządzeń; każdy układ widziałby cudze ramki jako błędy.
- S3 ma trzy UART-y i używa jednego, więc drugie radio dostaje własny UART2.

### 3. Jedno C6 dla Thread i Zigbee

- Radio wystarcza przepustowością, ale obie sieci muszą pracować na tym samym kanale, a skanowanie jednego stosu chwilowo zagłusza drugą sieć.
- Ryzyko jest w oprogramowaniu hosta (patrz „TZ-563”) i w pamięci S3, bo stos Zigbee działa wtedy na S3.
- Każdy użytkownik musiałby ponownie wgrać radio.
- Ocena: nadaje się na eksperyment, nie na funkcję dla użytkowników.

### 4. Skala zmiany w wersji ESP

- Szacunek: 4-6 tys. nowych wierszy przy ok. 20 tys. istniejących; dokładanie, nie przebudowa.
- **Sprawdzone:** warstwa Matter jest tam oddzielona wąskim interfejsem zdarzeń i komend (węzeł 64-bitowy + endpoint), a moduły SUPLA, reguł, pilotów i powiadomień nie odwołują się bezpośrednio do bibliotek Matter.
- Największe ryzyko: rejestr urządzeń zakłada jeden transport.

### 5. Z2S_Library (`github.com/lsroka76/Z2S_Library`)

Przejrzane 2026-12-16 (commit `b3090c1`): struktura repozytorium, nagłówek protokołu, przykład koprocesora, nagłówki licencyjne. Implementacji hosta nie czytano.

- **Sprawdzone:** projekt ma gotowy układ S3 (host) + C6 (koprocesor Zigbee) z własnym protokołem po UART („Gemini”, ok. 70 typów komunikatów, 2 Mb/s), w tym odczyt i zapis pamięci stosu Zigbee (kopia sieci) oraz aktualizację koprocesora przez UART.
- **Sprawdzone:** to Arduino (rdzeń ESP32 3.3.6), duże pliki (baza urządzeń ok. 400 KB, lista ponad 800 wierszy obsługiwanych urządzeń).
- **Sprawdzone:** w repozytorium nie ma pliku LICENSE. Pliki pochodzące z `supla-device` mają nagłówki GPL-2.0-or-later; pliki autora (protokół, baza urządzeń, punkty danych Tuya) nie mają informacji o licencji.
- Wniosek: brać rozwiązania i wiedzę o urządzeniach, nie kod. Kopiowanie wymaga zgody autora albo dodania licencji.

### 6. Projekt próby na biurku w wersji ESP

Powstał w `matter2supla-esp`, zestaw XIAO ESP32-S3 + XIAO ESP32-C6 (Thread) + XIAO ESP32-C6 (Zigbee). Zmiany są tam w katalogu roboczym, bez commita.

| Część | Miejsce w `matter2supla-esp` |
| --- | --- |
| Firmware koprocesora (koordynator Zigbee, wiersze tekstu po UART i USB) | `zigbee-coprocessor/` |
| Łącze w bramce (UART2, ping co 10 s, liczniki) | `gateway/main/m2s_zigbee.cpp` |
| Polecenie konsoli `m2s zb` i sekcja w danych diagnostycznych | `m2s_console.cpp`, `m2s_web.cpp` |
| Skrypt budowania i instrukcja próby | `scripts/build-zigbee-coprocessor.sh`, `zigbee-coprocessor/README.md` |

- Połączenie: S3 D8 (GPIO7, TX) do C6 D8 (GPIO19, RX), S3 D9 (GPIO8, RX) do C6 D9 (GPIO20, TX), 115200 bodów. Numery GPIO z rozkładu pinów Seeed, bez pomiaru.
- **Sprawdzone budową:** koprocesor na ESP-IDF 5.5.6 i `esp-zigbee-lib` 2.1.1 (aplikacja 652 KB), bramka z modułem (aplikacja 3 358 112 B, 17% wolnego w slocie XIAO).
- **Sprawdzone:** `esp-zigbee-lib` 2.x ma nowe API (`ezbee`), niezgodne ze starszymi przykładami.
- Moduł w bramce jest domyślnie wyłączony (włączenie poleceniem, zapis w NVS).
- Zakres: parowanie, rozpoznanie endpointów, włącznik, jasność, odczyt atrybutu. Bez kanałów SUPLA, bez kopii stanu sieci w bramce, bez sum kontrolnych.
- Na sprzęcie nie uruchomiono niczego.

### 7. Inny procesor zamiast S3

- **Raspberry Pi Pico:** odpada. Mniej pamięci (264 KB, Pico 2: 520 KB, bez PSRAM), a ESP-Matter działa tylko na układach Espressifa. **Z pamięci:** w oficjalnym SDK Matter nie ma platformy dla RP2040/RP2350.
- **ESP32-P4:** jedyna sensowna alternatywa w rodzinie ESP (768 KB pamięci wewnętrznej, do 32 MB PSRAM), ale bez radia, więc Wi-Fi i Bluetooth idą przez dodatkowy C6. Stan wsparcia w ESP-Matter niesprawdzony.
- Pomiary wersji ESP nie pokazują dziś braku pamięci; ciasno byłoby dopiero ze stosem Zigbee na S3.

### 8. Przejście na wersję Linux

- Pierwsza ocena („firmware od zera”) była błędna, bo nie uwzględniała tego repozytorium. SUPLA i Matter na Linuksie już tu działają.
- Zigbee pasuje tu lepiej niż do ESP: jest zapas pamięci, osobne procesy i gotowe biblioteki z bazami urządzeń.
- Obecnego radia Thread (ESP32-C5 z `ot_rcp`) nie da się użyć do Zigbee: jest zajęte przez router graniczny Thread.
- Gotowej bramki producenta (IKEA Dirigera, Tuya, Philips Hue) też nie: stos Zigbee potrzebuje bezpośredniego dostępu do radia.

## Otwarte sprawy

1. Grupy Zigbee czy grupy łącznika; grupy mieszane Zigbee i Matter.
2. Model dongla Zigbee użytkownika.
3. Przeniesienie istniejącej sieci z Zigbee2MQTT albo nowa sieć.
4. Wybór biblioteki Zigbee dla łącznika i weryfikacja punktów oznaczonych „z pamięci”.
5. Los próby w `matter2supla-esp`: zmiany leżą niezacommitowane na `main`; propozycja przeniesienia na osobną gałąź czeka na odpowiedź.
6. Czy wersja ESP w ogóle ma dostać Zigbee. Rekomendacja z rozmowy: najpierw wersja Linux, próbę ESP odłożyć.
