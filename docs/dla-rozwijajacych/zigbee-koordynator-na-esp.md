# Zigbee: koordynator na ESP32 sterowany przez Wi-Fi (studium)

Studium pomysłu właściciela z 2026-12-18: pudełko Zigbee przestaje być samym radiem 802.15.4 (RCP) dla stosu Ziggurat na serwerze i staje się **pełnym koordynatorem Zigbee** na ESP32 (sieć, dołączanie, bezpieczeństwo, trasowanie, kolejki dla urządzeń uśpionych - wszystko na układzie). Między pudełkiem a bramką przez Wi-Fi idzie wtedy tylko nasz protokół aplikacyjny, a nie ramki Zigbee. Punktem wyjścia jest [Z2S_Library](https://github.com/lsroka76/Z2S_Library) (Zigbee2Supla: ESP32-C6 jako koordynator).

**Wynik (2026-12-18):** wariant (b) jest zrobiony - firmware rodzaju `zigbee-ncp`, protokół M2S-ZNCP i radio `m2s-ncp` w łączniku, uruchomione na ESP32-C5 bramki testowej. Stan, pomiary i odpowiedzi na pytania z listy „Do sprawdzenia”: [plan](plan-zigbee-koordynator-esp.md#stan-realizacji) i [opis firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#ustalenia-ze-stosu-esp-zigbee-sdk-211). Treść niżej to studium sprzed pisania kodu - zostaje jako uzasadnienie.

Studium powstało przed pisaniem kodu: **wtedy żadnego kodu nie napisano ani nie uruchomiono**. Przy każdej informacji jest zaznaczone, skąd pochodzi: **sprawdzone w źródle** (z odnośnikiem albo ścieżką w przejrzanym repozytorium) albo **z pamięci / do sprawdzenia**.

Przejęcie sieci niewymagane, decyzja właściciela 2026-12-18 (gotowość do ponownego parowania wszystkich urządzeń).

## Podsumowanie i zalecenie

**Zalecenie: tak - koordynator Zigbee na ESP32, ale jako NCP („wszystko poniżej ZCL na układzie”), a nie jako koordynator z obsługą urządzeń w stylu Z2S.** Pudełko prowadzi sieć (MAC, NWK, APS, ZDO, bezpieczeństwo, dołączanie, kolejki dla uśpionych, trasy) na stosie Zigbee Espressifa, a przez Wi-Fi i TLS wymienia z łącznikiem tylko ramki APS, zdarzenia (dołączenie, odejście) i polecenia sterujące (otwarcie sieci, kopia sieci). Na serwerze zostaje `zigpy` + `zha` + `zha-quirks` z całą dzisiejszą obsługą urządzeń; dochodzi nowy sterownik radia `zigpy` dla pudełka (wariant (b) w części 3).

Co za tym przemawia:

- Opóźnienie Wi-Fi przestaje dotykać sieci Zigbee - dotyka tylko poleceń z serwera, a setki milisekund są dla `zha` bez znaczenia. To usuwa przyczynę dzisiejszych problemów (uśpione urządzenia, dołączanie przez routery, zrywanie łącza RCP).
- Koordynator „pod klucz” (Z2S) oznaczałby napisanie od nowa obsługi urządzeń (w Z2S to ok. 15 tys. wierszy C++ obsługi urządzeń i ok. 9 tys. wierszy bazy urządzeń) i porzucenie `zha-quirks`; kodu Z2S nie wolno też kopiować (brak licencji w części Zigbee).
- Gotowa droga Espressifa (firmware NCP „ZNSP” + `zigpy-espzb`) jest dziś martwa albo niedojrzała: w `esp-zigbee-sdk` 2.x nie ma już przykładu NCP, a `zigpy-espzb` to projekt zewnętrzny „in very early development”. Protokół trzeba zaprojektować samemu - i dobrze, bo wtedy limity czasu są pod naszą kontrolą.
- Stos: `esp-zigbee-sdk` 2.x (własny stos Espressifa, biblioteki binarne na Apache-2.0) - ta sama sytuacja licencyjna co dzisiejsze firmware pudełka z binarną biblioteką OpenThread. Starszego ZBOSS (`esp-zboss-lib`) unikać: jego licencja zakazuje m.in. dekompilacji, co gryzie się z GPL.

Największe niewiadome: (1) koegzystencja Wi-Fi i 802.15.4 na jednym układzie przy koordynatorze, który musi słuchać ciągle - Espressif dla bram Wi-Fi + Zigbee zaleca dwa układy, choć Z2S na jednym ESP32-C6 działa u użytkowników; (2) czy stos Espressifa wypuści na zewnątrz surowe APS tak, jak oczekuje `zigpy` (ZDO, wiązania, grupy koordynatora). Obie rzeczy rozstrzyga tania próba na biurku (część 7, etap 0) przed pisaniem firmware.

Przejęcie dzisiejszej sieci nie jest potrzebne (ponowne parowanie dopuszczone), więc brak w SDK funkcji do wgrania obcej sieci nie blokuje żadnego wariantu.

## Skąd problem: dlaczego RCP przez Wi-Fi nie wystarcza

Dzisiejsze pudełko `zigbee-rcp` ([opis](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#pudełko-zigbee-rodzaj-zigbee-rcp)) przenosi przez TLS strumień Spinel: na płytce jest tylko radio (nadawanie, CSMA, potwierdzenia MAC, filtr adresów, tabela oczekujących ramek), a cały stos Zigbee (MAC wyższego poziomu, NWK, APS, ZDO, bezpieczeństwo, dołączanie) działa w Ziggurat na serwerze. Zmierzone na sprzęcie (2026-12-17/18, [pomiary](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#zmierzone-na-sprzęcie-esp32-c5-2026-12-17)):

- opóźnienie łącza średnio ok. 135 ms, szczyty 0,6-0,9 s; polecenie do żarówki - mediana ok. 330 ms (przez USB ok. 120 ms), ogon do kilku sekund,
- urządzenia uśpione nie dołączają: odpowiedź na Association Request i ramki pośrednie (indirect) muszą być gotowe w radiu w ciągu ułamka sekundy od zapytania urządzenia, a decyzję podejmuje stos na serwerze,
- dołączanie przez routery zawodzi (błąd po stronie Ziggurat),
- łącze stoi sekundami i pod obciążeniem zrywa się kilka razy na godzinę.

Pomoc Ziggurat mówi wprost, że połączenie TCP jest przewidziane dla Ethernetu, a Wi-Fi nie jest obsługiwane (ustalenie z wcześniejszej sesji; do ponownego sprawdzenia w dokumentacji Ziggurat). Zigbee2MQTT ma to samo zalecenie dla wszystkich koordynatorów sieciowych: przez Wi-Fi, WAN albo VPN „not supported for normal operation”, bo protokoły szeregowe „do not have enough robustness, resilience, or fault-tolerance to handle packet loss and latency delays” (sprawdzone w źródle: [zigbee2mqtt.io, Connect to a remote adapter](https://www.zigbee2mqtt.io/advanced/remote-adapter/connect_to_a_remote_adapter.html)).

Wniosek: przez Wi-Fi nie wolno przenosić niczego, co ma zależności czasowe poziomu MAC/NWK. Z tym pomysł właściciela trafia w sedno - pytanie brzmi tylko, **gdzie postawić granicę** między pudełkiem a serwerem.

## 1. Z2S_Library

Przejrzane 2026-12-18 (płytki klon, commit `7fa9a68` z 2026-12-18). Wcześniejszy przegląd (commit `b3090c1`) jest w [ustaleniach](zigbee-ustalenia.md), pkt 5.

- **Licencja (sprawdzone w źródle):** w repozytorium nadal nie ma pliku `LICENSE`. Nagłówki GPL-2.0-or-later (z prawem autorskim AC SOFTWARE) mają tylko pliki przeniesione z `supla-device` (`src/Z2S_control/`, `src/Z2S_sensor/` i kilka w `examples/Z2S_Gateway/`). Cała część Zigbee - `src/ZigbeeCore.*`, `src/ZigbeeGateway.*`, `src/ZigbeeHandlers.cpp`, `src/ZigbeeEP.*`, protokół `src/GeminiProtocol.*`, baza urządzeń `src/z2s_devices_database.h`, `src/TuyaDatapoints.*` - **nie ma żadnej informacji o licencji**. Bez licencji domyślnie obowiązują wszystkie prawa autorskie, więc tego kodu nie wolno kopiować do naszego repozytorium (GPL-2.0-or-later) bez zgody autora. Nazwy i struktura `ZigbeeCore`/`ZigbeeEP` wskazują na przeróbkę biblioteki Zigbee z `arduino-esp32` (Apache-2.0) - z pamięci, do sprawdzenia; jeśli tak, oryginał z `arduino-esp32` można brać na zasadach Apache-2.0 (zgodna z GPL-3.0, z GPL-2.0 tylko przez „or-later”). Wniosek bez zmian: brać wiedzę (jakie wywołania SDK, jakie ustawienia, jakie pułapki), nie kod; ewentualnie zapytać autora o licencję.
- **Podstawa (sprawdzone w źródle):** Arduino, rdzeń `esp32:esp32@3.3.6` (`.github/workflows/unified.yml`), czyli Zigbee z bibliotek dołączonych do tego rdzenia (która wersja `esp-zigbee-lib` - nie sprawdzone; wywołania wewnętrznych funkcji ZBOSS sugerują jeszcze stos 1.x na ZBOSS); wywołania `esp_zb_*` bezpośrednio, a do tego wewnętrzne funkcje ZBOSS (`zb_bdb_set_legacy_device_support`, `zb_set_ed_node_descriptor` w `src/ZigbeeCore.cpp`) - korzysta więc z rzeczy spoza publicznego API SDK.
- **Układy (sprawdzone w źródle):** ESP32-C6 sam (4 MB bez OTA, 8 MB i więcej z OTA) albo ESP32-S3 (host z PSRAM) + ESP32-C6 jako koprocesor Zigbee (`docs/getting-started/hardware.md`). ESP32-H2 i ESP32-C5 nie występują w dokumentacji ani w warunkach kompilacji (`CONFIG_IDF_TARGET_ESP32C5` w kodzie brak).
- **Jeden układ z Wi-Fi (sprawdzone w źródle):** w wersji „C6 standalone” jeden C6 robi Wi-Fi, połączenie z SUPLA, panel WWW i koordynatora Zigbee; dokumentacja projektu poleca „C6 standalone, 8 MB” jako wariant dla „Most users”, a S3 + C6 dla dużych instalacji (powodem jest pamięć, nie radio). Po starcie stosu wołane jest `esp_coex_wifi_i154_enable()` (`examples/Z2S_Gateway/Z2S_Gateway.ino`), jak w przykładach Espressifa. Ile osób używa tego na co dzień i z jaką stabilnością - z forum SUPLA, nie sprawdzone.
- **Koprocesor (sprawdzone w źródle):** protokół „Gemini” po UART 2 Mb/s, wersja 3 (`src/GeminiProtocol.h`). To **protokół poziomu ZCL i ZDO**, nie NCP w stylu EZSP/ZNP: polecenia `G_CMD_ON_OFF`, `G_CMD_LEVEL_MOVE`, `G_CMD_READ_ATTR`, `G_CMD_WRITE_ATTR`, `G_CMD_CONFIG_REPORT`, `G_CMD_BIND_CLUSTER`, `G_CMD_OPEN_NETWORK`, `G_CMD_IC_ADD` (kody instalacyjne), zdarzenia `G_EVT_ATTR_REPORT`, `G_EVT_DEVICE_ANNCE`, `G_EVT_NEW_DEVICE_JOINED`, `G_EVT_IAS_STATUS_CHANGE`; do tego furtka `G_CMD_APSDE_RAW_REQ` (surowe APS) oraz odczyt i zapis pamięci stosu (`G_CMD_ZB_STORAGE_*`), aktualizacja koprocesora (`G_CMD_NCP_OTA_*`) i bicie serca (`G_CMD_NCP_HEARTBEAT`). Dowodzi, że rozdział „stos na C6, aplikacja gdzie indziej” działa w praktyce - ale przy łączu kablowym, nie przez Wi-Fi.
- **Pamięć sieci (sprawdzone w źródle):** sieć Zigbee w partycji `zb_storage` (NVRAM ZBOSS, 16-64 KB) i `zb_fct`; urządzenia i kanały w LittleFS i NVS. Kopia sieci to surowa kopia partycji `zb_storage` (`docs/user-guide/backup-identity.md`), odtwarzana na płytkę - format ZBOSS, nieprzenośny do innych stosów.
- **Limity (sprawdzone w źródle):** koordynator `max_children = 64` (`src/ZigbeeCore.h`), `esp_zb_overall_network_size_set(128)`, bufory `esp_zb_io_buffer_size_set(128)`, kolejka harmonogramu 254 (`src/ZigbeeCore.cpp`); w aplikacji `Z2S_DEVICES_MAX_NUMBER = 64` urządzeń i 128 kanałów (`src/Z2S_StorageManager.h`).
- **Obsługa urządzeń (sprawdzone w źródle):** ZCL robiony ręcznie w C++: baza urządzeń jako tablica (`src/z2s_devices_database.h`), osobne moduły na typy (`z2s_device_*.cpp`), punkty danych Tuya, własne klastry (Salus); lista obsługiwanych urządzeń ma 835 wierszy (`supported-devices.md`). To odpowiednik `zha` + `zha-quirks` napisany od zera dla jednego projektu.
- **OTA (sprawdzone w źródle):** serwer OTA Zigbee na koordynatorze (`esp_zb_zcl_ota_upgrade_server_variable_t` w `src/ZigbeeGateway.cpp`), obrazy podawane z hosta kawałkami (`G_EVT_OTA_CHUNK_REQ`).
- Związek z SUPLA nas nie interesuje - z projektu przydaje się wiedza o koordynatorze na ESP32-C6 i dowód, że da się go utrzymać na jednym układzie z Wi-Fi.

## 2. Strona Espressifa (esp-zigbee-sdk)

Zebrane 2026-12-18 ze źródeł (WebSearch/WebFetch); cytaty przez streszczenie narzędzia pobierającego.

- **Wersje (sprawdzone w źródle):** najnowsze `esp-zigbee-sdk` 2.1.1 (2026-12-08); 2.0.0 (2026-04) **usunęło zależność od ZBOSS** - stos Zigbee jest teraz własny Espressifa (API `ezb_*`/`esp_zigbee_*`, warstwa zgodności dla starych nazw, pamięć sieci w NVS zamiast partycji `zb_storage`); 1.x (ostatnie 1.6.8, 2025-11) to LTS z samymi poprawkami ([RELEASE_NOTES.md](https://github.com/espressif/esp-zigbee-sdk/blob/main/RELEASE_NOTES.md), [przewodnik migracji v2](https://docs.espressif.com/projects/esp-zigbee-sdk/en/latest/esp32/migration-guide/v2.x/overview.html)). Jest przykład `nvram_migration` (przeniesienie pamięci z 1.x).
- **Licencje (sprawdzone w źródle):** repozytorium SDK - Apache-2.0; `esp-zigbee-lib` (stos 2.x, tylko biblioteki binarne) - Apache-2.0 ([licencja](https://components.espressif.com/components/espressif/esp-zigbee-lib/license)); `esp-zboss-lib` (ZBOSS 1.x, binarnie) - licencja w stylu BSD z zakazem „reverse engineered, decompiled, modified and/or disassembled” ([licencja](https://components.espressif.com/components/espressif/esp-zboss-lib/license)). Źródeł stosu nie ma w żadnej wersji.
- **Licencje - wniosek (nie porada prawna):** zakaz dekompilacji w `esp-zboss-lib` to dodatkowe ograniczenie, którego GPL nie dopuszcza - ZBOSS 1.x do firmware GPL się nie nadaje. Stos 2.x (Apache-2.0, binarnie) stawia nas w tej samej sytuacji co dzisiejsze pudełko z binarną biblioteką OpenThread i bibliotekami Wi-Fi (opis w [radio-firmware/README.md](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#licencje-i-komponenty-zewnętrzne): obraz korzysta z opcji „or later”, do konsultacji przy wydaniu). Wymóg pełnych źródeł przy binarnym stosie to ta sama otwarta sprawa co dziś.
- **Układy (sprawdzone w źródle):** sprzęt odniesienia: ESP32-H2, ESP32-C6, ESP32-C5 ([README](https://github.com/espressif/esp-zigbee-sdk)); w 2.0.2 zapowiedzi kolejnych układów. ESP32-C5 jest więc obsługiwany przez SDK (Z2S go nie obsługuje).
- **Przykład bramy (sprawdzone w źródle):** `examples/zigbee_gateway` to **dwa układy**: układ z Wi-Fi (S3, C6, C5 i inne) prowadzi stos, a układ 802.15.4 (H2 albo C6) z `ot_rcp` jest radiem po UART, z 3-przewodowym PTA do koegzystencji; płytka odniesienia S3 + H2; Wi-Fi tylko jako łączność, „Wi-Fi-interaction gateway functions will be added in future updates” ([przykład](https://github.com/espressif/esp-zigbee-sdk/tree/main/examples/zigbee_gateway)). Ten sam układ ma przykład `Zigbee_Gateway` w `arduino-esp32` ([opis](https://docs.espressif.com/projects/arduino-esp32/en/latest/libraries/zigbee/ep_gateway.html)).
- **Jeden układ (sprawdzone w źródle):** wydanie 0.5.4 (2023) zapowiadało „Zigbee gateway with Wi-Fi and Zigbee coexistence on a single C6 chip”; później nikt o tym nie pisze. Przewodnik koegzystencji ESP-IDF zaleca dla „Zigbee Gateway” dwa układy z osobnymi antenami, a odbiór 802.15.4 ma najniższy priorytet ([coexist, ESP32-C6](https://docs.espressif.com/projects/esp-idf/en/v5.5.6/esp32c6/api-guides/coexist.html)). Oficjalnie: działa, ale niezalecane - tak samo jak dla Thread.
- **NCP / ZNSP (sprawdzone w źródle):** w 1.x był przykład `esp_zigbee_ncp` (firmware) i `esp_zigbee_host` (S3), protokół ZNSP (ramki SLIP po UART/SPI, CRC16) ([opis NCP 1.x](https://docs.espressif.com/projects/esp-zigbee-sdk/en/release-v1.0/esp32c6/user-guide/ncp.html)). W gałęzi `main` (2.x) przykładów NCP/host/RCP **nie ma**, a strony NCP w najnowszej dokumentacji zwracają 404 - NCP wygląda na porzucone w 2.x (wniosek, bez wyraźnej zapowiedzi).
- **`zigpy-espzb` (sprawdzone w źródle):** repozytorium zewnętrzne [lhespress/zigpy-espzb](https://github.com/lhespress/zigpy-espzb) (GPL-3.0, kilkanaście commitów, bez wydań, otwarte zgłoszenia), README: „still in very early development”, firmware NCP do zbudowania samemu, tylko H2/C6 jako koordynator po porcie szeregowym; w PyPI 0.0.1. Na liście radiów `zha` - nie znaleziono.
- **Limity (sprawdzone w źródle):** 2.x: `ezb_nwk_set_max_children()` ([NWK](https://docs.espressif.com/projects/esp-zigbee-sdk/en/latest/esp32/api-reference/esp_zigbee_core/nwk.html)); 1.x: `esp_zb_overall_network_size_set()` (domyślnie 64), `esp_zb_scheduler_queue_size_set()`. Górnej granicy Espressif nie podaje; Z2S używa 64 dzieci i rozmiaru sieci 128.
- **Kopia i parametry sieci (sprawdzone w źródle):** 2.x ma ustawianie PAN ID, rozszerzonego PAN ID, adresu krótkiego, klucza sieci (także zmiana i rozgłoszenie), par kluczy urządzeń z licznikiem ramek (`ezb_secur_set_device_key_pair`) ([security](https://docs.espressif.com/projects/esp-zigbee-sdk/en/latest/esp32/api-reference/esp_zigbee_core/security.html)). Nie znaleziono: ustawienia własnego licznika ramek NWK koordynatora ani wgrania tablic dzieci/sąsiadów. Przejęcia obcej sieci (Ziggurat, Zigbee2MQTT) więc nie ma - i nie jest potrzebne (decyzja właściciela). Kopia własnej sieci pudełka: przez pamięć NVS układu (do sprawdzenia: czy odtworzenie na innej płytce działa, skoro adres IEEE koordynatora wynika z płytki - można go chyba nadpisać, do sprawdzenia).
- **OTA, kody instalacyjne, Touchlink, Green Power (sprawdzone w źródle):** serwer OTA Zigbee jest (`examples/ota_upgrade`, [opis](https://docs.espressif.com/projects/esp-zigbee-sdk/en/latest/esp32/user-guide/zcl_ota_upgrade.html)); kody instalacyjne (`ezb_secur_ic_add` i pokrewne); Touchlink (`examples/touchlink`); Green Power w 2.x tylko jako Proxy Basic na routerach (2.1.0), bez śladu odbiornika (sink) na koordynatorze. Przy wariancie (b) OTA i tak robi `zigpy` na serwerze przez zwykłe ramki APS - serwer OTA na układzie nie jest potrzebny.

## 3. Warianty

Trzy drogi, wszystkie z tym samym łącznikiem i SUPLA za nim. „Pudełko” = płytka ESP w sieci Wi-Fi z naszym firmware (HTTPS, przypięty certyfikat, mDNS, OTA - jak dziś). Oceny pracochłonności i ryzyka to szacunki autora studium.

| | (a) Koordynator „pod klucz” na ESP (styl Z2S) | (b) NCP na ESP, `zha` na serwerze (zalecane) | (c) Stan dzisiejszy: RCP + Ziggurat |
| --- | --- | --- | --- |
| Na układzie | cały stos Zigbee **i** ZCL: obsługa urządzeń, raporty, wiązania, grupy, OTA | cały stos Zigbee: MAC, NWK, APS, ZDO, bezpieczeństwo, dołączanie, kolejki dla uśpionych, trasy; bez wiedzy o urządzeniach | tylko radio 802.15.4 (RCP) |
| Na serwerze | nasz model urządzeń; `zha`/`zha-quirks` wypada | `zigpy` + `zha` + `zha-quirks` bez zmian, nowy sterownik radia `zigpy` dla pudełka | `zigpy` + `zha` + Ziggurat |
| Przez Wi-Fi | zdarzenia i polecenia poziomu aplikacji | ramki APS (ZCL w środku) + zdarzenia ZDO/NWK + polecenia sterujące | ramki MAC (Spinel) z wymaganiami czasowymi radia |
| Odporność na opóźnienie Wi-Fi | pełna | pełna dla sieci; opóźnienie dokłada się tylko do poleceń i odpowiedzi ZCL | brak - źródło dzisiejszych problemów |
| Uśpione urządzenia, dołączanie przez routery | stos na układzie | stos na układzie | zależy od Ziggurat i opóźnienia - dziś zawodzi |
| Obsługa nowych urządzeń | pisana od zera w C (Z2S: 835 wierszy listy urządzeń po latach pracy) | z `zha-quirks` jak dziś | jak (b) |
| Praca | bardzo duża: firmware + baza urządzeń + nowy model w łączniku | średnia: firmware NCP (most APS <-> TLS) + sterownik `zigpy` (rząd wielkości jak `zigpy_ziggurat/zigbee/application.py`, ok. 1000 wierszy) | zrobione |
| Ryzyko | duże: utrata obsługi urządzeń z `zha`, dwie implementacje do utrzymania | średnie: zgodność stosu Espressifa z oczekiwaniami `zigpy` (surowe APS, wiązania, grupy, kopia), koegzystencja na jednym układzie | znane: działa przez USB, przez Wi-Fi nie |

Odmiana wariantu (b) bez własnego protokołu - firmware NCP Espressifa (ZNSP) i `zigpy-espzb`, strumień ZNSP w TLS - odpada: NCP zniknął z `esp-zigbee-sdk` 2.x, `zigpy-espzb` jest we wczesnej fazie, a przenoszenie protokołu szeregowego z krótkimi limitami czasu przez Wi-Fi to dokładnie to, przed czym ostrzega Zigbee2MQTT. Może służyć najwyżej jako ściąga (jakie wywołania stosu, jak `zigpy-espzb` mapuje `send_packet` i zdarzenia) - przy GPL-3.0 tego projektu tylko jako wiedza albo z zachowaniem GPL-3.0 dla przejętego kodu w łączniku.

## 4. Granica protokołu a nasz łącznik

Dziś `bridge/src/m2s_bridge/zigbee.py` stoi na `zha`: baza urządzeń i `zha-quirks`, obsługa klastrów, grupy z natywną grupą Zigbee, OTA przez `zigpy` (`zigbee_ota.py`, `zigbee_updates.py`), własna logika dostępności (pytanie urządzeń po 180 s ciszy), mapa sieci, a `zigbee_model.py` tłumaczy ZCL na nasz model podobny do Matter. Wariant (a) wyrzuca to wszystko albo wymaga, żeby pudełko było przezroczyste dla ZCL - a wtedy jest już wariantem (b).

**Proponowana granica: pudełko = NCP, czyli wszystko poniżej ZCL.** Sterownik radia dla `zigpy` musi dostarczyć (sprawdzone w kodzie `zigpy` 2.5.2: metody abstrakcyjne `zigpy.application.ControllerApplication`):

| Metoda `zigpy` | Co robi pudełko |
| --- | --- |
| `connect`, `disconnect` | sesja TLS z pudełkiem (token, przypięty odcisk - jak `radio-link`) |
| `start_network` | uruchomienie koordynatora, odczyt stanu, rejestracja punktów końcowych |
| `load_network_info`, `write_network_info`, `reset_network_info` | odczyt i zapis parametrów sieci (kanał, PAN ID, rozszerzony PAN ID, klucz sieci i licznik ramek, klucze łączy, dzieci) - podstawa kopii `zigpy` |
| `send_packet` | nadanie ramki APS (adres krótki/IEEE/grupa/rozgłoszenie, punkty końcowe, profil, klaster, TSN, potwierdzenie APS, promień, dane); odpowiedź: wynik po potwierdzeniu APS albo błąd |
| `add_endpoint` | punkt końcowy koordynatora (profil HA, klastry klienta/serwera potrzebne `zha`) |
| `permit_ncp`, `permit_with_link_key` | otwarcie sieci na koordynatorze (także z kodem instalacyjnym) |
| `force_remove` | wyrzucenie urządzenia (Leave) |
| zdarzenia do `packet_received`, `handle_join`, `handle_leave`, `handle_relays` | odebrane ramki APS z LQI/RSSI, dołączenie (NWK, IEEE, rodzic), odejście, trasy źródłowe |
| opcjonalnie `energy_scan`, `_move_network_to_channel`, liczniki | skan kanałów, zmiana kanału, statystyki do panelu |

To wystarcza, żeby `zha` (wywiad urządzenia, wiązania, konfiguracja raportów, grupy, OTA, quirki) działało bez zmian. Groupcast idzie jako `send_packet` z adresem grupy; przynależność samego koordynatora do grup wymaga osobnego polecenia - do sprawdzenia, jak robią to `zigpy-znp` i `bellows`.

Na granicy **nie ma** ramek MAC ani decyzji z limitem czasu poniżej kilku sekund. `send_packet` czeka na wynik, który stos na układzie ustala sam (z własnymi powtórzeniami); limity czasu po stronie serwera ustawiamy z zapasem na Wi-Fi - to nasza biblioteka, więc w przeciwieństwie do EZSP/ZNP/ZNSP mamy na nie wpływ.

Zmiany w łączniku: nowe radio (np. `m2s-box`) obok `znp`, `ezsp`, `ziggurat`, wybór jak dziś; reszta `zigbee.py` bez zmian. Logika dostępności zostaje.

Wariant (a) miałby sens tylko wtedy, gdyby serwer miał zniknąć (pudełko samo w SUPLA) - a bramka Linux zostaje środkiem systemu.

## 5. Transport i bezpieczeństwo protokołu pudełka

- **Ramy z dzisiejszego pudełka (sprawdzone w naszym kodzie):** HTTPS API 2, certyfikat przypięty przy przejęciu, token, mDNS `_m2s-radio._tcp`, OTA z wycofaniem i numerem bezpieczeństwa, konsola, jeden klient strumienia przez TLS ([kontrakt](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#kontrakt-dla-łącznika-api-w-wersji-2)). Nowy rodzaj pudełka (np. `zigbee-ncp`) przejmuje to wszystko; zmienia się zawartość strumienia (inna pierwsza linia, np. `M2S-ZNCP 1 <token>`, inna nazwa projektu w obrazie OTA).
- **Ramki strumienia:** długość + typ + numer + dane (stały układ binarny albo CBOR). Żądania z identyfikatorem i odpowiedzią; zdarzenia z kolejnym numerem, żeby wykryć lukę. TCP i TLS dają kolejność i brak strat - bez HDLC i bez własnych powtórzeń.
- **Gdy Wi-Fi zniknie:** sieć Zigbee działa dalej na układzie (urządzenia, uśpione dzieci i trasy żyją). Pudełko trzyma zdarzenia (ramki APS, dołączenia, odejścia) w buforze pierścieniowym z licznikiem zgubionych. Po powrocie klient podaje ostatni numer; pudełko wysyła zaległe albo zgłasza lukę - wtedy łącznik robi to, co dziś po restarcie radia: odczytuje stan urządzeń zasilanych z sieci przed przywróceniem kanałów. Zaległe raporty starsze niż kilkadziesiąt sekund lepiej oznaczać jako stare (sterowanie i reguły nie powinny reagować na nie jak na świeże). Polecenia z SUPLA w czasie przerwy kończą się błędem, kanały po dłuższej przerwie przechodzą w offline jak dziś.
- **Rozłączenie klienta nie resetuje sieci** (inaczej niż dziś przy RCP, gdzie pudełko wysyła `CMD_RESET`). Stan sieci należy do pudełka; serwer po połączeniu sprawdza tylko, czy pudełko ma tę sieć, której się spodziewa (rozszerzony PAN ID, adres koordynatora), i odmawia przy niezgodności.
- **Bezpieczeństwo:** klucz sieci Zigbee mieszka teraz w pudełku (dziś tylko na serwerze). Kopia sieci wychodzi wyłącznie przez uwierzytelniony TLS. Ktoś z fizycznym dostępem odczyta klucz z flash bez szyfrowania - do opisania w [Bezpieczeństwie](../informacje/bezpieczenstwo.md) albo do rozważenia szyfrowanie flash/NVS (z pamięci: ESP-IDF to umożliwia; do sprawdzenia ze stosem Zigbee).
- **Kopia i wymiana pudełka:** przejęcie sieci z Ziggurat/`zha`/Zigbee2MQTT niewymagane (decyzja właściciela 2026-12-18). Kopia własnej sieci pudełka jest jednak potrzebna, żeby wymiana płytki nie oznaczała ponownego parowania: przez `load_network_info`/`write_network_info` (kopia `zigpy` w bazie łącznika, jak przy dzisiejszych radiach) w zakresie, na jaki pozwala API stosu (część 2: klucze i PAN ID tak, własny licznik ramek NWK i tablice dzieci - nie znaleziono), a zapasowo surowa kopia pamięci stosu (jak `zb_storage` w Z2S, w 2.x - NVS) przez API pudełka. Bez licznika ramek odtworzona sieć musi zacząć od licznika wyższego niż stary, inaczej urządzenia odrzucą ramki - do sprawdzenia przy próbie.

## 6. Sprzęt

- **ESP32-C6 (jeden układ):** wariant używany w Z2S („C6 standalone”, w dokumentacji projektu „Most users”), więc koordynator z Wi-Fi na C6 działa w praktyce. Espressif zaleca dla bram Wi-Fi + Zigbee dwa układy; rola z ciągłym nasłuchem przy połączonym Wi-Fi to „C1: supported but the performance is unstable” (cytaty w [opisie firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#jeden-układ-co-mówi-espressif)). Różnica względem dzisiejszego RCP: straty ramek przez koegzystencję zostają, ale powtórzenia MAC/APS i odpowiedzi dla uśpionych robi stos na układzie bez czekania na Wi-Fi.
- **ESP32-C5 (jeden układ):** `esp-zigbee-sdk` wymienia C5 wśród układów odniesienia; jedna antena dla Wi-Fi i 802.15.4 jak w C6. Na płytce właściciela 8 MB PSRAM - wygodne na bufor zdarzeń. W Z2S brak C5, więc nie ma cudzych doświadczeń.
- **Pamięć:** C6 ma 512 KB SRAM bez PSRAM; Z2S mieści na nim koordynatora, Wi-Fi, TLS do SUPLA i panel WWW, więc NCP z jednym TLS się zmieści (szacunek, do sprawdzenia budową). Flash: 4 MB bez OTA, 8 MB z OTA (jak Z2S); płytki właściciela mają więcej.
- **Dwa układy (S3 + C6/H2, np. XIAO ESP32S3 + XIAO ESP32C6):** układ zalecany i pokazany przez Espressifa (`zigbee_gateway`: stos na układzie z Wi-Fi, radio `ot_rcp` po UART, PTA). Dla nas lepiej odwrotnie niż w przykładzie: **stos Zigbee na C6/H2** (bez Wi-Fi), S3 tylko jako most Wi-Fi/TLS - wtedy nawet zawieszenie Wi-Fi nie dotyka stosu, a UART jest kablem bez opóźnień (jak Gemini w Z2S). Drugi krok, jeśli pomiary jednego układu będą złe; protokół do serwera bez zmian.

## 7. Ryzyka i plan etapami

Ryzyka:

1. Koegzystencja na jednym układzie przy ciągłym nasłuchu koordynatora. Z2S pokazuje, że da się z tym żyć; ile tracimy - zmierzyć.
2. Stos Espressifa jest zamknięty (biblioteki binarne): błędy poprawia tylko Espressif; stos 2.x jest młody (pierwsze wydanie 2026-04).
3. Zgodność z oczekiwaniami `zigpy`: surowe APS w obie strony, także dla ramek, które stos obsługuje sam (ZDO, odpowiedzi domyślne ZCL), wiązania na koordynatorze, grupy koordynatora, klucze łączy z kodów instalacyjnych, kopia sieci.
4. Praca: firmware + sterownik `zigpy`; przy kłopotach z (3) - dużo czasu na obejścia.

Plan:

- **Etap 0 - tania próba, bez naszego kodu (1-2 dni):** wgrać na ESP32-C6 gotowy koordynator z Wi-Fi na jednym układzie (firmware Z2S „C6 standalone” z jego strony wgrywania albo przykład koordynatora z `esp-zigbee-sdk` 2.x z dołożonym Wi-Fi), utworzyć sieć, sparować pilota IKEA E1743 (uśpiony) i żarówkę Adeo ZBEK-5, sparować pilota przez żarówkę (dołączanie przez router), obciążyć Wi-Fi (ruch przez płytkę albo w tej samej sieci) i przez kilka godzin mierzyć: skuteczność dołączania, odbiór naciśnięć pilota, czas odpowiedzi żarówki, restarty. **Bramka:** uśpione dołączają, naciśnięcia dochodzą przy obciążonym Wi-Fi - idziemy w jeden układ; jeśli nie, od razu dwa układy w etapie 2.
- **Etap 1 - próba granicy APS:** minimalny firmware na `esp-zigbee-sdk` 2.x z mostem „surowe APS + zdarzenia” po USB/UART i szkic sterownika `zigpy` (można podpatrzyć `zigpy-espzb`), żeby sprawdzić ryzyko 3: czy `zha` przeprowadza pełny wywiad, wiązania, raporty, grupy i OTA żarówki i pilota. **Bramka:** `zha` obsługuje oba urządzenia jak przez Ziggurat.
- **Etap 2 - nasz protokół przez Wi-Fi:** rodzaj pudełka `zigbee-ncp` w `radio-firmware/` (wspólne Wi-Fi, TLS, OTA, przejęcie), strumień z numerami zdarzeń i buforem, sterownik w łączniku, kopia sieci, ewentualnie wariant S3 + C6. Pomiar jak w etapie 0 i porównanie z USB.
- **Etap 3 - wdrożenie:** ponowne parowanie urządzeń bramki testowej (przejęcie sieci niewymagane), opis w `docs/`, decyzja o wycofaniu rodzaju `zigbee-rcp`.

## Do sprawdzenia

Rozstrzygnięte przy budowie (2026-12-18, szczegóły w [opisie firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#ustalenia-ze-stosu-esp-zigbee-sdk-211)): surowe APS w obie strony i ZDO - tak; licznik ramek NWK i PAN ID - stos ich nie utrwala, pudełko robi to samo; adres IEEE koordynatora z kopii - tak; tablicy dzieci nie da się wpisać (urządzenia końcowe dołączają ponownie same); grupy koordynatora - tak; pamięć - aplikacja C5 1,42 MB, C6 1,35 MB, statycznie zajęta wewnętrzna RAM C5 53%, C6 39%; koegzystencja Wi-Fi na ESP32-C5 wymaga niskiego priorytetu 802.15.4 (przy średnim Wi-Fi nie łączy się). Nierozstrzygnięte: rdzeń Arduino w Z2S, `zigpy-espzb`, szyfrowanie NVS, stabilność Z2S u użytkowników (nie były potrzebne). Lista z czasu studium:

- Która wersja stosu jest w rdzeniu Arduino 3.3.6 używanym przez Z2S (ZBOSS 1.x czy 2.x) i czy Z2S przechodzi na 2.x.
- Pomoc Ziggurat o TCP tylko dla Ethernetu - cytat i odnośnik.
- Czy stos 2.x daje surowe APS w obie strony (indykacje dla wszystkich klastrów i ZDO, także tych obsługiwanych przez stos) - podstawa wariantu (b).
- Czy `zigpy-espzb` obsługuje `socket://` i jak mapuje `send_packet` / `write_network_info` (wiedza do etapu 1).
- Kopia sieci w 2.x: własny licznik ramek NWK, tablice dzieci, nadpisanie adresu IEEE koordynatora przy odtworzeniu na innej płytce.
- Grupy koordynatora (żeby odbierać ramki grupowe) i wiązania na koordynatorze w API 2.x.
- Szyfrowanie NVS/flash ze stosem Zigbee na C6/C5.
- Stabilność Z2S na jednym C6 w praktyce (forum SUPLA) - nie czytano.
- Zużycie RAM na C6 (budowa próbna) i limity sieci w 2.x (dzieci, rozmiar tablic).
- Licencja części Zigbee Z2S - ewentualnie zapytać autora, jeśli chcielibyśmy coś przejąć.

## 8. Import z kopii Z2S

**Stan na 2026-12-19.** Od wersji 0.7.0 działa [eksperymentalny import przez Wi-Fi](../instrukcja/zigbee.md#kopia-z-z2s-zigbee2supla). Sprawdzono [Z2S_Library 1.9.8](https://github.com/lsroka76/Z2S_Library/tree/9454a153108a8e13322deb570b146e1c0b044740) i esp-zigbee-lib 2.0.5.

Przeniesienie zachowuje jedną sieć. Urządzenia z dwóch niezależnych sieci nie zaczną działać razem po dopisaniu ich adresów do bazy. Przejęcie Z2S na używanym koordynatorze zastępuje jego dotychczasową sieć. Import tożsamości SUPLA, numerów kanałów, grup i akcji pozostaje poza zakresem.

### Co zachować przed zmianą bramki

W Z2S wybierz **Gateway Update Center → Partition Backup → Backup All Partitions**. Sprawdź komplet plików. Zapisz wersję Z2S, wariant płytki i adres IEEE koordynatora Zigbee, jeśli jest dostępny. W zestawie S3 + C6 chodzi o radio C6. Adres MAC Wi-Fi hosta nie wystarcza. Zachowaj oryginalną bramkę bez zmian do końca próby. Kopie przechowuj prywatnie, poza repozytorium i zgłoszeniami.

| Plik | Znaczenie dla importu |
| --- | --- |
| `*_zb_storage_backup.bin` | Obraz pamięci sieci Zigbee. Wymagany do proponowanej migracji. [Samodzielny C6](https://github.com/lsroka76/Z2S_Library/blob/9454a153108a8e13322deb570b146e1c0b044740/partitions/custom_zigbee_zczr.csv#L6) ma tu 16 KiB. [Gemini](https://github.com/lsroka76/Z2S_Library/blob/9454a153108a8e13322deb570b146e1c0b044740/src/GeminiProtocol.cpp#L2056-L2085) rozróżnia obrazy 16 i 64 KiB, z innym rozmieszczeniem stron. Sam rozmiar nie potwierdza zgodności. |
| `*_spiffs_backup.bin` | LittleFS z [indeksem i rekordami urządzeń](https://github.com/lsroka76/Z2S_Library/blob/9454a153108a8e13322deb570b146e1c0b044740/src/Z2S_StorageManager.h#L60-L115). Ułatwia odtworzenie nazw i porównanie urządzeń po IEEE. Krótki adres może się zmienić. Plik zawiera też dane dostępowe SUPLA. Importer powinien czytać tylko potrzebne rekordy urządzeń. |
| `*_nvs_backup.bin` | Ustawienia Z2S przydatne do odtworzenia oryginału. Nie wgrywać do NVS pudełka Matter2Supla. |

[Instrukcja Z2S](https://github.com/lsroka76/Z2S_Library/blob/9454a153108a8e13322deb570b146e1c0b044740/docs/user-guide/backup-identity.md#L9-L25) i [obsługa pobierania](https://github.com/lsroka76/Z2S_Library/blob/9454a153108a8e13322deb570b146e1c0b044740/examples/Z2S_Gateway/z2s_web_gui.cpp#L6604-L6685) pokazują osobne obrazy partycji. S3 bez koprocesora C6 nie oferuje tej kopii Zigbee. Z2S [zapisuje adres koordynatora w czujnikach IAS](https://github.com/lsroka76/Z2S_Library/blob/9454a153108a8e13322deb570b146e1c0b044740/src/Z2S_configure.cpp#L276-L296), dlatego po zmianie płytki samo odtworzenie kanału i identyfikatorów sieci może nie wystarczyć.

### Dlaczego kreator Zigbee2MQTT nie wystarczy

[Kreator przejęcia](../instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) przyjmuje Open Coordinator Backup v1 w JSON przy pierwszej konfiguracji. Z2S dostarcza surowy obraz pamięci stosu 1.x. Nawet przy dostępnym eksporcie JSON [zapis sieci przez nasz sterownik](https://github.com/enclude/matter2supla-linux-device/blob/v0.6.0/bridge/src/m2s_bridge/zncp_radio.py#L300-L341) na stosie 2.0.5 pomija indywidualne klucze łącza i używa domyślnego klucza centrum zaufania. Urządzenia z własnymi kluczami mogą wymagać ponownego parowania. Zakres zachowania tych kluczy przez bezpośrednią migrację Espressifa trzeba zmierzyć osobno.

### Czy prototyp wymaga USB?

**Sprawdzone na [XIAO ESP32-C6](https://wiki.seeedstudio.com/xiao_esp32c6_getting_started/) z 4 MB flash.** Pierwsze wgranie na pustą płytkę wymaga kabla. Późniejsze wersje aplikacji `zigbee-ncp` mogą korzystać z OTA. W firmware 0.6.0 nie ma funkcji importu.

Sprawdzono obie tabele `partitions-zigbee-ncp-esp32c5.csv` i `partitions-zigbee-ncp-esp32c6.csv` z [wydania 0.6.0](https://github.com/enclude/matter2supla-linux-device/releases/tag/v0.6.0). Między końcem `phy_init` a początkiem `ota_0` jest dokładnie **16 KiB** bez przypisanej partycji (od `0x1c000` do `0x20000` bez ostatniego adresu). W [ESP-IDF 5.5](https://github.com/espressif/esp-idf/blob/release/v5.5/components/esp_partition/partition.c) można zarejestrować obszar w czasie pracy przez `esp_partition_register_external()`. [Przykład Espressifa](https://github.com/espressif/esp-zigbee-sdk/blob/9787e9b2727afbc67923f6f55d407a441cc45e29/examples/nvram_migration/main/main.c#L164-L175) używa tej funkcji dla partycji docelowej. Na XIAO migrator przyjął tak zarejestrowane **źródło**. Obie partycje aplikacji OTA zachowały rozmiar i położenie.

### Implementacja od wersji 0.7.0

Łącznik identyfikuje aktywne radio po identyfikatorze i przypiętym certyfikacie. Przed zastąpieniem sieci pobiera z radia świeżą kopię Open Coordinator Backup (OCB), zatrzymuje obsługę Zigbee i archiwizuje pliki bazy oraz konfiguracji Zigbee. Plik `z2s-state.json` wiąże archiwum z radiem. Przy przerwanej operacji łącznik czeka na ręczne przywrócenie. Przy udanym imporcie uruchamia sieć z radia bez ponownego `FORM`. Kolejny import zastępuje punkt powrotu.

Firmware sprawdza układ pamięci i wolne miejsce, zapisuje źródło w luce przed `ota_0`, a fazę operacji w NVS. Po restarcie konwertuje dane przed inicjalizacją stosu. [Kontrakt HTTPS i potwierdzenie wyniku](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#import-sieci-z-z2s-przez-wi-fi). Obraz 64 KiB wymaga innego układu partycji.

Przywrócenie na tym samym radiu odtwarza poprzednią sieć z OCB i lokalne pliki. Jeśli przed importem sieci nie było, usuwa sieć z radia. To nie jest pełna kopia pamięci koordynatora. Ograniczenia kluczy opisane wyżej dotyczą także powrotu.

### Wynik próby na XIAO ESP32-C6 (2026-12-19)

Na osobnej płytce ESP32-C6FH4 z 4 MB flash i anteną wewnętrzną sprawdzono eksperymentalną kompilację `zigbee-ncp` z esp-zigbee-lib 2.0.5. Użyto [próbki Espressifa](https://github.com/espressif/esp-zigbee-sdk/blob/9787e9b2727afbc67923f6f55d407a441cc45e29/examples/nvram_migration/zb_storage.legacy.bin) i adresu koordynatora z tego samego przykładu. Plik wgrano kablem do wolnego obszaru. Kod eksperymentu był poza firmware wydania.

- Migrator przeniósł dane do `zb_nvs`. Koordynator wczytał sieć na kanale 13. PAN ID i rozszerzony PAN ID odpowiadały próbce, dołączanie było zamknięte.
- Po migracji skasowano źródło. Odczyt wszystkich 16 384 bajtów potwierdził stan wymazany. Sieć wróciła po ponownym uruchomieniu bez ponownej konwersji.
- Na koniec wgrano czysty obraz z konsolą USB. Potwierdzono brak sieci testowej. Nie przełączano czynnego koordynatora bramki.

W kolejnym teście wgrano firmware przez OTA. Osobna instancja łącznika na Raspberry Pi, bez połączenia z SUPLA, obsługiwała tylko XIAO. Przez API panelu wczytano próbkę przez Wi-Fi i przywrócono puste radio. Następnie na radiu z siecią testową na kanale 25 sprawdzono odmowę bez potwierdzenia, automatyczną kopię, import na kanał 13 i powrót na kanał 25. Po odtworzeniu łącznik sprawdził tożsamość koordynatora, parametry sieci, klucz i licznik ramek.

Przy niskim priorytecie 802.15.4 tworzenie sieci na XIAO zatrzymało się na kanałach 20 i 25. Odroczenie do czasu połączenia z Wi-Fi nie pomogło. Na kanale 25 pomogło przyznanie 802.15.4 wysokiego priorytetu na maksymalnie 5 s przy tworzeniu sieci. Zmiana dotyczy tylko C6.

### Próba z rzeczywistą kopią Z2S (2026-12-19)

Na ESP32-C5 przez Wi-Fi odtworzono kopię Z2S 1.9.8 z XIAO ESP32-C6. Po odświeżeniu mapy żarówka IKEA TRÅDFRI wróciła bez parowania. SUPLA przyjęła kanał. Sterowania nie sprawdzano. Przed importem wyłączono źródłowy koordynator. Potwierdzono zgodność tożsamości koordynatora i parametrów sieci. Wynik dotyczy jednej żarówki. Do sprawdzenia pozostały indywidualne klucze łącza, raporty i urządzenia na baterie.

### Plan dalszych prób z kopią Z2S

1. **Osobna płytka i testowa sieć Z2S.** Zacząć od C6 z kopią 16 KiB, żarówką lub gniazdkiem, czujnikiem IAS i pilotem na baterii. Zrobić świeżą kopię po ostatnich zmianach, wyłączyć stary koordynator przed uruchomieniem nowego. Nie uruchamiać obu z tą samą tożsamością. Cofnięcie liczników ramek może uniemożliwić także powrót do starej bramki.
2. **Próbny firmware.** Powtórzyć próbę na kopii testowej Z2S. Użyć obszaru opisanego wyżej. Nie zapisywać surowego pliku w `zb_nvs`. Do testu użyć wyłącznie lokalnych plików. Nie wysyłać kopii do zewnętrznej usługi.
3. **Konwersja na ESP.** Po inicjalizacji docelowej partycji NVS, przed `esp_zigbee_init()`, wywołać `esp_zigbee_nvram_migrate()` ze źródłem `zb_storage`, celem `zb_nvs` i zweryfikowanym dawnym IEEE. Zachować IEEE również przy kolejnych startach. Zapisać znacznik udanej migracji, nie tworzyć nowej sieci po błędzie. [Przewodnik Espressifa](https://docs.espressif.com/projects/esp-zigbee-sdk/en/latest/esp32/migration-guide/v2.x/overview.html#nvram-data-migration) i [przykład producenta](https://github.com/espressif/esp-zigbee-sdk/tree/main/examples/nvram_migration) potwierdzają mechanizm dla danych przykładowych. Obsługa układu Gemini 64 KiB wymaga oddzielnej próby.
4. **Przejęcie działającego radia.** Użyć pustej instancji łącznika bez rejestracji SUPLA. Odczytać sieć z radia, sprawdzić IEEE, PAN, rozszerzony PAN, kanał i ciągłość liczników. Nie wywoływać ponownie `FORM`. Sprawdzić zachowanie po restarcie i zapisać kopię sieci. Lista sąsiadów koordynatora nie obejmuje wszystkich urządzeń za routerami.
5. **Pomiar wyniku.** Porównać adresy IEEE z LittleFS z urządzeniami rozpoznanymi przez zigpy. Sprawdzić sterowanie, rzeczywiste raporty czujnika, przyciski pilota i powrót po uśpieniu, także za routerem. Wybudzenie i ponowne odczytanie funkcji urządzenia nie wymaga resetu fabrycznego. Osobno policzyć urządzenia działające od razu, wymagające odświeżenia powiązań i wymagające ponownego parowania.
