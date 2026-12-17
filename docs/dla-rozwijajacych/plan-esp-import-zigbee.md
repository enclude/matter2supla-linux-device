# Plan: funkcje z wersji ESP, import kopii `.m2s`, Zigbee, radia po sieci

Plan uzgodniony z użytkownikiem 2026-12-16. Ustalenia z badań pochodzą ze źródeł i dokumentacji projektów; nic z nich nie było uruchamiane, o ile nie napisano inaczej. Stan realizacji (aktualny na 2026-12-17) i przeglądy bezpieczeństwa są na końcu.

**Na sprzęcie sprawdzone są tylko:** radio Thread ESP32-C6 z `ot_rcp` po USB z OTBR, parowanie czujnika ruchu IKEA MYGGSPRAY i jego kanał w SUPLA, odczyt odcisku DAC z tego czujnika, sieć Zigbee na ESP32-C5 przez Ziggurat z żarówką Adeo ZBEK-5 (parowanie, kanał SUPLA, sterowanie z panelu, SUPLA Cloud i aplikacji), restart Raspberry Pi, a od 2026-12-17 także: wdrożenie `main` na Raspberry Pi z kontrolą układu katalogu (root), `host/post-update.sh`, Mosquitto bez roota z `mosquitto/`, HTTPS panelu z urzędem bramki, parowanie przez Bluetooth telefonu (MYGGSPRAY, kontroler w trybie pośrednika), przejęcie kanału po ponownym parowaniu (odcisk DAC), `host/backup.sh` jako prawdziwy root z samokontrolą archiwum, kopia ręczna z panelu, mapa Thread na prawdziwym OTBR i sprawdzanie aktualizacji urządzeń (bez aktualizacji). Wszystko inne w tabeli jest napisane i sprawdzone testami (jednostkowymi, z atrapami albo w wyrzucanych kontenerach), ale nie na urządzeniach.

## Kontekst

Wersja ESP (`matter2supla-esp`, firmware 0.1.38) wyprzedziła wersję Linux: ma rolety, kanały wirtualne, piloty, reguły, powiadomienia, wykresy, mapę Thread, aktualizacje urządzeń. Użytkownik chce:

1. dorobić na Linuksie funkcje, które są tylko w ESP,
2. móc odtworzyć kopię `.m2s` z bramki ESP na wersji Linux bez ponownego parowania, jako **to samo urządzenie w SUPLA** (decyzja użytkownika),
3. dodać Zigbee w łączniku, z użyciem posiadanego dongla Sonoff od Zigbee2MQTT; domyślnie **przejęcie istniejącej sieci**, z opcją nowej (decyzja użytkownika).

Kolejność (decyzja użytkownika): funkcje → import → Zigbee. Import z zachowaniem tożsamości SUPLA wymaga, żeby każdy rodzaj kanału z ESP istniał na Linuksie pod tym samym numerem i typem, dlatego funkcje idą pierwsze.

Ustalenia z badań (nic nie uruchomiono):

- `.m2s` to zrzut NVS: `CHIP_KVS`, `chip-config`, `openthread`, `supla`, `m2s`. Format i układ rekordów opisuje `matter2supla-esp/webflasher/site/file.js` (stałe `REC`, `KINDS`) i `gateway/main/m2s_backup.cpp`.
- `matterjs-server` (>= 1.5.1) przy starcie importuje dane starego kontrolera CHIP z `/data/chip.json` + `<compressedFabricId dziesiętnie>.json`. Obsługuje ICAC, zakłada domyślny IPK (ESP też go używa), wystawia sobie nowy NOC z tym samym node ID. ESP: node 112233, fabric 1, vendor 4891 (`app_main.cpp:271`), więc kontroler musi dostać `VENDOR_ID=4891`.
- Jeden fabric na katalog danych: import tylko na **świeżej instalacji** Linux (bez sparowanych urządzeń), jak odtwarzanie na ESP. Stara bramka ESP musi być wyłączona.
- Klucze CA w NVS mają nazwy skrócone do 15 znaków hex z SHA-1 (`ExampleOpCredsCAKey0` → `b40f613de4f4313`, `ExampleCARootCert0` → `beec47e4225cdcf`, `ExampleOpCredsICAKey0` → `cef6073abb6fe98`, `ExampleCAIntermediateCert0` → `fb5e39a3dffa5e8`); `f/1/n|i|r|m`, `g/fidx`, `f/1/k/0` wprost. Dataset Thread: `openthread` / `OT0100`.
- Zigbee: biblioteka `zha` 2.5.x + `zha-quirks` (Apache-2.0, bez Home Assistanta, Python >= 3.12 - obraz łącznika już jest na 3.12), radia `zigpy-znp` (ZBDongle-P) i `bellows` (ZBDongle-E), oba GPL-3.0 (obraz łącznika w praktyce na GPLv3; nasze pliki zostają GPL-2.0-or-later). Przejęcie sieci Z2M z `coordinator_backup.json` jest nieoficjalne i wymaga próby. ESP32-C6 jako koordynator: dziś tylko eksperymentalnie (Ziggurat, beta).

## Etap 0: próba wykonalności importu (przed etapem 1)

Krótka próba, bo od jej wyniku zależy kształt etapów 1 i 2. Skrypt jednorazowy poza repozytorium, na prawdziwej kopii z bramki testowej ESP (ESP wyłączona na czas próby), na maszynie innej niż produkcyjne RPi:

1. Parser `.m2s` → `chip.json` + plik węzłów → start `matterjs-server` z `VENDOR_ID=4891` → czy węzły wracają po mDNS i przyjmują komendę.
2. `ot-ctl dataset set active <OT0100>` → czy OTBR dołącza do tej samej sieci.
3. Rejestracja `supla-device` z GUID/AuthKey z kopii i kanałami w tej samej kolejności → czy serwer SUPLA przyjmuje bez „Konflikt kanałów”. To rozstrzyga, co serwer porównuje (sam typ kanału czy także funkcje i flagi).

Wynik próby dopisać do `docs/` i skorygować etapy 1-2.

## Etap 1: funkcje z ESP

Każdy punkt to osobny commit z testami (`bridge/tests`), w tej kolejności. Punkty 1.1-1.4 są warunkiem importu.

**1.1 Brakujące rodzaje czujników** - `sensor.py`, `config.py` (`DEVICE_TYPES`), `supla_config.py` (`SUPLA_TYPES`, `SENSOR_PARAMETERS`), `manager.py` (`endpoint_type`):
- `thermo` (0x0402 bez 0x0405) → `ThermometerParsed`,
- `motion` (0x0406/0, bit 0) i `contact` (0x0045/0 na typie 0x0015) → `BinaryParsed`,
- licznik: zapas `CumulativeEnergyExported` (0x0091/2), gdy brak Imported (`meter.py`).

**1.2 Rolety** - nowy `cover.py` + rozszerzenie `supla-device/extensions/matter_cover` (wzór: `matter_light`):
- roleta Matter (WindowCovering 0x0102; atrybuty i komendy jak w `m2s_matter.cpp:461-521`),
- roleta na dwóch przekaźnikach (silnik czasowy `RollerShutter` z supla-device, wyjście przez MQTT, blokada wzajemna).

**1.2a Matter over Wi-Fi** (np. Sonoff MINI-RBS, sprawdzony na bramce ESP) - `matter_client.py`, `manager.py`, `web.py`, `web_ui.html`:
- nazwa i hasło sieci Wi-Fi wpisywane w panelu, przekazywane kontrolerowi przed parowaniem (polecenie `set_wifi_credentials` - z pamięci, sprawdzić w `docs/websockets_api.md` serwera); hasło trzymane jak inne sekrety (`config/`, poza repozytorium, w kopii zapasowej, nie w logach),
- parowanie przez Bluetooth jak dla Thread (lokalny adapter albo pośrednik z etapu 4); istniejące „urządzenie już w sieci” zostaje,
- urządzenia Wi-Fi nie zależą od radia Thread: wymagają tej samej podsieci co serwer; opis w `docs/pierwsze-kroki/parowanie.md`.

**1.3 Kanały wirtualne** - nowy `virtual.py`: przełącznik, ściemniacz, żarówka CCT i RGB; stan trzyma łącznik (plik w `config/`), kanały `CustomRelay` / `MatterLight` / `MatterRgbLight` (ściemniacz: tryb DIMMER w `MatterLight`).

**1.4 Zamiana, odłączanie i ponowne parowanie** - `manager.py`, `web.py`, `web_ui.html`:
- odłączenie urządzenia (kanał zostaje, offline), zamiana węzła pod kanałem, światło → grupa na tym samym kanale,
- rozpoznanie ponownie sparowanego urządzenia po odcisku DAC (`CertificateChainRequest`, klaster 0x003E) - przejmuje kanały, nazwy, miejsca w grupach,
- pole „Nazwa” przy parowaniu.

**1.5 Piloty** - `matter_client.py` (zdarzenia `node_event` klastra Switch 0x003B; format potwierdzony w `matterjs-server` 1.6.1), nowy `remotes.py`: mapowanie gestów i akcje jak `m2s_remote.cpp:286-431`, zakładka „Akcje” w panelu.

**1.6 Reguły lokalne** - nowe `rules.py`, `window.py`: reguły czujników, reguły progowe z histerezą (`m2s_level.cpp:101-122` to czysta maszyna stanów), warunek „tylko gdy”, okna godzinowe (logika z `m2s_window.h`, strefa czasowa hosta).

**1.7 Powiadomienia Pushover** - nowy `notify.py` (aiohttp), limity i zdarzenia jak `m2s_notify.cpp`, zakładka w panelu.

**1.8 Wykresy energii** - nowy `energy.py`, trwałe w SQLite w `data/`, endpoint JSON i wykresy w panelu.

**1.9 Mapa Thread** - nowy `thread_map.py`. Źródło ustalone przy realizacji: atrybuty ThreadNetworkDiagnostics urządzeń Matter (tablice sąsiadów i tras) z kontrolera, bo łącznik nie ma dostępu do Dockera (`ot-ctl` odpada); REST OTBR tylko opcjonalnie, do rozpoznania border routera.

Decyzja użytkownika (2026-12-16): w panelu mają być mapy sieci dla obu radiów - Thread/Matter (1.9) i Zigbee (3.7) - oraz wykresy energii (1.8).

**1.10 Aktualizacje urządzeń** - wystawienie w panelu wbudowanego dostawcy OTA `matterjs-server` (API do sprawdzenia; kontroler już sam pobiera pliki do `data/matter/ota`). Bez osobnego modułu jak w ESP.

**1.11 Kopia w panelu** - odtworzenie przez wysłanie pliku i „stan początkowy” (mechanizm jak kopia ręczna: plik żądania + jednostka systemd, łącznik bez dostępu do Dockera); ochrona tożsamości SUPLA (nie startować `supla`, gdy jest konto, a brak `guid_auth.yaml`).

Poza zakresem (tylko ESP): pamięć, tryb ratunkowy, konfiguracja Wi-Fi, sprzęt radia, OTA firmware bramki, dzienniki startów, łatki BLE, licznik instalacji (ten ostatni: do decyzji użytkownika).

## Etap 2: import kopii `.m2s`

Nowy moduł `bridge/src/m2s_bridge/esp_import.py` (czyste funkcje, testy na spreparowanym pliku bez sekretów) + polecenie `m2s-bridge import-esp <plik>` + `host/import-esp.sh` (zatrzymuje stos, odmawia przy niepustym `data/matter`, robi kopię stanu, uruchamia import, startuje usługi). Później przycisk w panelu przez mechanizm z 1.11.

| Z kopii | Na Linuksie |
| --- | --- |
| nagłówek, SHA-256, wersja firmware | walidacja; odmowa dla firmware nowszego niż sprawdzone (stała jak `KNOWN_FIRMWARE`) |
| `CHIP_KVS`: CA, RCAC, ICAC, `f/1/*`, `g/fidx` | `data/matter/chip.json` (`{"sdk-config": {klucz: base64}}`, pełne nazwy kluczy) |
| lista węzłów z `m2s`: `devs`, `groups`, `remotes`, `spare`, `loose`, `devinfo` | `data/matter/<compressedFabricId>.json` (HKDF-SHA256 z klucza publicznego RCAC i fabric ID, sam `hashlib`/`hmac`); każdy węzeł z co najmniej jednym atrybutem (`0/40/2` z `devinfo`), bo inaczej serwer go pomija |
| vendor 4891 | `MATTER_VENDOR_ID` w `.env`, przekazane do `matter-server` w `docker-compose.yml` |
| `openthread` / `OT0100` | `data/otbr/dataset-active.txt` + `ot-ctl dataset set active` (rozszerzyć `host/init-thread.sh`, żeby brał gotowy dataset zamiast tworzyć sieć) |
| `supla`: `guid`, `authkey`, `suplaserver`, `email` | `guid_auth.yaml` w `data/supla`, `config/supla/account.json` |
| `m2s/devs` (16 B: węzeł, endpoint, rodzaj, flaga odłączenia) | `config/devices.yaml`: te same numery kanałów i odpowiadające typy; kanał odłączony = wpis bez węzła; `channels.lock.json` |
| `cn<nr>`, `groups`, `remotes`, `rules`, `lrules`, `rwin`, `lwin`, `pushr`, `push`, `vl<nr>`, `rc<nr>`, `vstate` | nazwy, grupy, piloty, reguły, okna, powiadomienia, stan kanałów wirtualnych i rolet |
| `nvs.net80211`, hasło panelu, `phy`, liczniki | pomijane |

Zasady: import jest jednokierunkowy (ESP → Linux); kopia z rodzajem kanału, którego Linux nie zna, jest odrzucana z listą powodów, bez zmian na dysku; sekrety z pliku nie trafiają do logów. Opis w `docs/instrukcja/kopia-zapasowa.md` (bez długich łączników).

Korekty po realizacji (2026-12-17, sprawdzone w źródłach `esp-matter` release-v1.6 / connectedhomeip, `matterjs-server` 1.6.1, `supla-device` i bramki ESP):

- Producent kontrolera nie jest stałą: importer czyta go z metadanych fabric (`f/<i>/m`, pole 0), a fabric ID i numer kontrolera z podmiotu NOC (`f/<i>/n`, pola 21 i 17); oba trafiają do `.env` jako `MATTER_VENDOR_ID` i `MATTER_FABRIC_ID` (w `docker-compose.yml` jako `VENDOR_ID` i `FABRIC_ID`, domyślnie wartości domyślne `matterjs-server`, więc instalacje bez importu działają jak dotąd). Uruchomienie kontrolera bez nich przed importem albo po nim zakłada nowy, pusty kontroler, a późniejsze przejęcie jest pomijane („Storage already holds a controller CA other than the legacy one”).
- Klucze CA na ESP to zestaw 0 (`ExampleOpCredsCAKey0` itd.), klucze jako 97 B (publiczny + prywatny P-256), certyfikaty CA w DER; skrót SHA-1 dotyczy nazw od 16 znaków. Fabric wybierany po zgodności klucza publicznego RCAC z kluczem CA.
- `devinfo` ma oprócz tekstów VID i PID: węzły dostają `0/40/1`, `0/40/2`, `0/40/3`, `0/40/4`, `0/40/10`; węzeł bez wpisu w `devinfo` dostaje pusty `0/40/3` (serwer pomija węzły bez atrybutów).
- `matterjs-server` czyta `chip.json` przy każdym starcie i dopisuje zmiany listy węzłów do pliku `<compressedFabricId>.json` - oba pliki zostają w `data/matter`.
- Dataset Thread ustawia sam `host/import-esp.sh` (dongle: `ot-ctl dataset set active`, pudełko: `m2s-bridge radio-dataset --set`), bez zmian w `host/init-thread.sh`.
- „Odmawia przy niepustym `data/matter`”: świeża instalacja ma tam już dane kontrolera, więc skrypt sprawdza w działającym kontrolerze, że nie ma węzłów (albo `--force-empty-check`), a dane odkłada do `pre-import-*`; kanały w `devices.yaml` blokują import zawsze.
- Po imporcie `auto_add: false`, żeby pełne opisy urządzeń odczytane przez kontroler nie założyły trwałych kanałów, których bramka ESP nie miała.
- Węzły kanałów odłączonych i dostawca OTA modułu radiowego ESP (`otaprov`) nie są przenoszone do kontrolera.

## Etap 3: Zigbee

**Dongle użytkownika (ustalone z `/dev/serial/by-id/`):** Sonoff Zigbee 3.0 USB Dongle Plus bez `V2` w nazwie, czyli **ZBDongle-P z układem CC2652P**. Radio w `zha`: `znp` (`zigpy-znp`), 115200 bodów, bez sterowania przepływem. Zigbee2MQTT używa dla niego adaptera `zstack` i zapisuje `coordinator_backup.json`, więc przejęcie sieci jest możliwe do wypróbowania. Pierwsza wersja wspiera i testuje tylko `znp`; `ezsp` (ZBDongle-E) zostaje w konfiguracji jako niesprawdzone. Reguła udev rozpoznaje dongle po nazwie produktu, numeru seryjnego nie wpisywać do repozytorium.

**Transport radia (decyzja użytkownika):** docelowo bez USB przy serwerze - radia jako samodzielne ESP32-C6 po Wi-Fi, znajdowane przez mDNS (szczegóły w etapie 4). Dongle Sonoff po USB zostaje jako **wspierana opcja**, głównie dla osób migrujących z Zigbee2MQTT (przejęcie sieci). Łącznik ma więc jeden moduł Zigbee z wymiennym adresem radia: port szeregowy albo adres sieciowy.

**Wynik próby na sprzęcie (2026-12-16, ESP32-C5 na Raspberry Pi, poza łącznikiem):** droga **Ziggurat** działa na płytce ESP32-C5 z niezmienionym firmware `ot_rcp` (tym samym, co dla Thread): `zha` 2.5.2, `zha-quirks` 2.5.1, `zigpy` 2.5.2, `zigpy-ziggurat` 1.3.0, serwer `ghcr.io/zigpy/ziggurat-addon:0.5.1` (wiele architektur, w tym arm64; zwykły Docker, sieć hosta, `SYS_NICE`), `zha.Gateway` z radiem `ziggurat` i adresem `ws://127.0.0.1:9999`. Sieć utworzona, parowanie otwarte, a po restarcie radia i serwera sieć wróciła wyłącznie z bazy `zigpy` (serwer nie ma stanu; `zigpy` podbija liczniki ramek o 1000) - baza `data/zigbee/zigbee.db` jest jedynym zapisem sieci i musi być w kopii. Dwa obejścia:

- płytki z mostkiem CH340/CH343 restartują się (nawet do trybu programowania) przy otwarciu portu, bo zmieniają się linie DTR/RTS, a serwer Ziggurat (tokio-serial) nie umie tego uniknąć - port otwiera osobny program (pyserial z `dtr=False; rts=False` przed `open()`, jeden impuls EN) i podaje surowe bajty po TCP; serwer łączy się z `tcp://127.0.0.1:6638` (w stosie: `m2s-bridge serial-tcp`, usługa `zigbee-serial`),
- stan sieci po stronie łącznika: przy każdym starcie `zigpy` wgrywa sieć z własnej bazy do bezstanowego serwera.

Ślepe uliczki (nie używać): `zigpy-espzb`, `zigpy-zboss` / `esp-coordinator` - niezgodne z aktualnym `zigpy`. W pobliżu hosta próby silne zakłócenia 2,4 GHz czasem uniemożliwiały pracę na kanałach 14-26 (błędy CCA), stąd jawny wybór kanału, skan zakłóceń i zmiana kanału w panelu oraz pokazywanie błędów nadawania.

**Konsekwencja dla „bez dodatkowej usługi”:** wariant ESP dokłada do stosu jedną usługę pomocniczą (serwer Ziggurat, plus mały `zigbee-serial` z obrazu łącznika). Ziggurat to tylko stos radiowy Zigbee nad radiem 802.15.4 - bez bazy urządzeń, panelu i logiki; parowanie, sterowanie, grupy, mapa i kopia sieci są w łączniku, więc decyzja użytkownika (bez Zigbee2MQTT) jest zachowana. Dongle Sonoff (`znp`) nie potrzebuje żadnej dodatkowej usługi.

**Decyzja użytkownika (2026-12-16):** Bluetooth do parowania Matter na razie zostaje w serwerze (na Raspberry Pi); pośrednik Bluetooth w pudełku radiowym (etap 4) jest odłożony. Uściślenie (2026-12-17): pośrednik Bluetooth, jeśli powstanie, tylko na **osobnym** ESP32 (sam Wi-Fi + BLE), nie na pudełku radiowym Thread/Zigbee - patrz 4.4.

**Licencje:** `zha`, `zha-quirks`, `zigpy-ziggurat` i Ziggurat - Apache-2.0; `zigpy`, `zigpy-znp`, `bellows` - GPL-3.0 (zaakceptowane dla obrazu łącznika; pliki projektu zostają GPL-2.0-or-later).

**3.1 Próba przejęcia sieci** na kopii `coordinator_backup.json` (Zigbee2MQTT zatrzymane): `zigpy radio <typ> <port> restore`, start łącznika, obserwacja powrotu urządzeń sieciowych i bateryjnych. Wynik decyduje, czy „przenieś” zostaje domyślne.

**3.2 Moduł** `bridge/src/m2s_bridge/zigbee.py` na `zha.Gateway`:
- baza `data/zigbee/zigbee.db`, okresowa kopia sieci w formacie Open Coordinator Backup (wchodzi do `host/backup.sh` razem z `data/`),
- port: `/dev/zigbee` (reguła udev w `host/install.sh`, rozpoznanie dongla) albo `socket://host:port` - koordynator sieciowy lub Sonoff wystawiony przez `ser2net`, co pozwala uruchomić łącznik w kontenerze bez przekazywania USB dla części Zigbee,
- pierwsze uruchomienie: wybór „przenieś sieć z Zigbee2MQTT” (wgranie `coordinator_backup.json`) albo „nowa sieć”.

**3.3 Wspólny model urządzeń** - `config.py`: wpis urządzenia dostaje `transport: matter|zigbee` i `ieee` zamiast `node_id`; `core.py`: stan i komendy za interfejsem źródła (dziś liczone wprost z atrybutów Matter), tematy MQTT i kanały `supla-device` bez zmian. Typy Zigbee mapowane z encji `zha` na istniejące `DEVICE_TYPES`; kanał dopiero przy pewnym typie.

**3.4 Panel** - parowanie Zigbee (otwarcie sieci na 60 s), lista, usuwanie, urządzenia bez kanału, zrzut diagnostyczny.

**3.5 Grupy** - grupa łącznika jak dla Matter (jednorodna co do rodzaju, może mieszać Zigbee i Matter); dla członków Zigbee dodatkowo natywna grupa Zigbee, żeby reagowali jedną ramką.

**3.6** Radia po sieci - patrz etap 4. Próbny koprocesor w `matter2supla-esp` zostaje bez zmian do czasu próby 4.0.

**3.7 Mapa sieci Zigbee** (decyzja użytkownika 2026-12-16) - w panelu, obok mapy Thread z 1.9: koordynator, routery i urządzenia końcowe z jakością łączy. Źródło danych w `zha`/`zigpy` do sprawdzenia.

## Etap 4: radia po sieci (serwer bez USB i bez Bluetooth)

Cel użytkownika: nic nie podłączać do serwera ani maszyny wirtualnej; radia jako pudełka ESP po Wi-Fi, znajdowane przez mDNS; łącznik ma działać także w kontenerze LXC.

Ustalenia z dokumentacji Espressifa i projektów (sprawdzone w źródłach 2026-12-16, nic nie uruchomiono):

- **Jeden C6 = Wi-Fi + router Thread albo koordynator Zigbee:** da się zbudować (przykład `ot_br` działa na samym C6), ale Espressif ocenia to jako „obsługiwane, wydajność niestabilna” i zaleca dwa układy. Jedna ścieżka radiowa: gdy radio obsługuje Wi-Fi, gubi ramki 802.15.4, a sam ruch do serwera generuje ten ruch Wi-Fi. ESP32-C5 z Wi-Fi na 5 GHz nie pomaga (ta sama ścieżka radiowa).
- **Dwa układy (S3 do Wi-Fi + C6 do 802.15.4):** droga zalecana przez Espressifa; `esp-thread-br` daje router graniczny z REST (`/node/dataset/active`), SRP i mDNS. To zestaw XIAO użytkownika.
- **Parowanie bez Bluetooth w serwerze:** `matterjs-server` ma tryb pośrednika (`BLE_PROXY=true`, WebSocket `/ble`, opisany protokół). Gotowego firmware ESP32 mówiącego tym protokołem nie ma - trzeba napisać (S3 ma Bluetooth).
- **Zigbee po sieci dziś:** dojrzałe są tylko koordynatory z CC2652/EFR32 wystawione przez TCP (SMLIGHT SLZB-06, Sonoff przez `ser2net`) - działają z `zha` bez zmian. Dla samego C6 nie ma firmware i biblioteki Pythona jakości produkcyjnej (`esp-coordinator` w trybie Wi-Fi jest oznaczony jako eksperymentalny, a jego biblioteka dla Pythona nie instaluje się z aktualnym `zigpy`; Ziggurat na C6 jest w wersji beta i bez Wi-Fi).
- **LXC:** `accept_ra=2` i `accept_ra_rt_info_max_plen` trzeba ustawić wewnątrz kontenera przy starcie.

**4.0 Próba na biurku (rozstrzyga kształt etapu):**
1. Sam XIAO C6 z `ot_br` + Wi-Fi: pomiar strat i stabilności roli routera przy 2-3 urządzeniach Thread, kontroler Matter na Linuksie bez `otbr`.
2. To samo na parze S3 + C6 (`esp-thread-br`) dla porównania.
3. Sam C6 jako koordynator Zigbee po Wi-Fi: która droga w ogóle łączy się z `zha` (Ziggurat przez mostek TCP, `esp-coordinator`); pomiar strat.
Wynik zapisać w `docs/`; wariant jednoukładowy wchodzi do wydania tylko, jeśli pomiar to uzasadni, i z oznaczeniem „eksperymentalne”.

**4.1 Thread po sieci - zastępuje dongle ESP32-C5/C6 po USB (decyzja użytkownika).** Docelowo radio Thread to pudełko w sieci, znajdowane automatycznie; dongle USB z `ot_rcp` i kontener `otbr` zostają tylko jako tryb zgodności dla istniejących instalacji.

Firmware (w `matter2supla-esp`, osobny cel budowy, strona wgrywania jak dla `ot_rcp`):
- pudełko = router graniczny Thread (S3 + C6; sam C6 według wyniku 4.0) na bazie `esp-thread-br`,
- pośrednik Bluetooth w pudełku: klient `/ble` serwera Matter (adres serwera pudełko znajduje przez mDNS albo dostaje z panelu),
- ustawienie Wi-Fi pudełka przez punkt dostępowy albo stronę wgrywania; bez konfiguracji po stronie serwera.

Automatyczne wykrywanie (nowy moduł łącznika `radios.py`):
- nasłuch mDNS: `_meshcop._udp` (standardowa usługa routerów granicznych Thread: nazwa sieci, rozszerzony PAN) oraz własna usługa pudełka, np. `_m2s-radio._tcp` (rodzaj radia, wersja firmware, port REST),
- panel: zakładka „Radia” - znalezione pudełka, stan, wersja, przycisk „Użyj”; przy jednym pudełku wybór bez pytania,
- adres zapamiętany po nazwie mDNS, nie po IP; zniknięcie pudełka = ostrzeżenie w panelu i w powiadomieniach.

Strona Linux:
- `docker-compose.yml`: usługa `otbr` przeniesiona do profilu `usb-thread`; domyślny stos bez urządzeń USB i bez `docker-compose.bluetooth.yml` (`BLE_PROXY=true`),
- dataset Thread: łącznik czyta i zapisuje go przez REST pudełka (`/node/dataset/active`) zamiast `ot-ctl`; zmiany w `host/init-thread.sh`, `host/install.sh` (bez wymogu dongla), `host/backup.sh` (dataset pobierany z pudełka do kopii), panelu,
- **przejście z dongla USB bez ponownego parowania:** łącznik wysyła do pudełka dotychczasowy dataset (z `data/otbr/dataset-active.txt` albo z kopii `.m2s`), zatrzymuje `otbr`; urządzenia zostają w tej samej sieci Thread. Stary dongle i pudełko nie pracują równocześnie jako ten sam router.
- import kopii `.m2s` (etap 2) zapisuje dataset tą samą drogą, gdy instalacja używa pudełka.

**4.2 Zigbee po sieci:**
- od razu wspierane: koordynator sieciowy z CC2652/EFR32 (adres `socket://`), wyszukiwanie przez mDNS w panelu,
- pudełko na ESP32-C6: według wyniku 4.0, pkt 3.

**4.4 Pośrednik Bluetooth do parowania (później, decyzja użytkownika 2026-12-17).** Na razie Bluetooth zostaje w serwerze. Gdy przyjdzie kolej na ten punkt: pośrednik tylko na **osobnym ESP32 z samym Wi-Fi + BLE** (np. ESP32-S3 albo C3), **nie** na pudełku radiowym Thread/Zigbee - tabela koegzystencji Espressifa nie wspiera skanowania BLE przy routerze Thread na jednym radiu ([ocena](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#pośrednik-bluetooth-do-parowania---ocena-nie-zaimplementowano)). Wymaga nowego firmware (klient protokołu `/ble` z `matterjs-server`, `BLE_PROXY=true`) oraz uwierzytelnionego pośrednika w łączniku: pudełko łączy się z punktem łącznika chronionym tokenem (przejęcie jak w `radios.py`), a łącznik przekazuje ruch do lokalnego `/ble` kontrolera, który zostaje na `127.0.0.1` bez uwierzytelniania.

**4.3 Instalacja w LXC:** opis i skrypt ustawiający sysctl w kontenerze, sprawdzenie mDNS i tras IPv6; dokumentacja w `docs/`.

Kolejność względem etapu 3: moduł Zigbee (3.2-3.5) powstaje i jest testowany na ZBDongle-P; próba 4.0 może iść równolegle, bo nie zależy od kodu łącznika.

## Strona wgrywania wersji Linux (decyzja użytkownika 2026-12-16)

Docelowo wersja Linux dostaje stronę wgrywania z podobnymi możliwościami jak strona wersji ESP (kroki instalacji, zakładka Debug z konsolą szeregową na żywo), ale **bez obsługi plików kopii `.m2s`** (bez przeglądarki i edytora kopii). Strona ma stać obok obecnej strony wgrywania, na tym samym serwerze, pod innym portem. Zakres ustalony 2026-12-17: radio Thread i radio Zigbee (`ot_rcp`), pudełko radiowe Thread z Wi-Fi, zakładka Konsola; stan w tabeli niżej.

## Dokumentacja przez GitHub Pages (decyzja użytkownika)

Dokumentacja z `docs/` ma być publikowana jako strona GitHub Pages. Robione na początku etapu 1, żeby każda kolejna funkcja od razu trafiała na stronę:

- `mkdocs.yml` w katalogu głównym (wzór: `matter2supla-esp/mkdocs.yml` i tamtejszy układ `docs/`), nawigacja z istniejących plików `docs/*.md`, `docs/README.md` jako strona startowa (`index.md`),
- nowy workflow `.github/workflows/docs.yml`: budowa `mkdocs build --strict` przy zmianach w `docs/` i `mkdocs.yml` na `main`, publikacja przez `actions/upload-pages-artifact` + `actions/deploy-pages`,
- po stronie użytkownika jednorazowo: w ustawieniach repozytorium Pages → źródło „GitHub Actions”,
- `README.md` dostaje odnośnik do strony; odnośniki względne między plikami `docs/` sprawdzone budową `--strict`,
- każdy punkt etapów 1-3 dopisuje swój opis do `docs/` (zwykły „-”, bez długich łączników; bez adresów i danych sieci użytkownika, bo strona jest publiczna).

## Weryfikacja

- Dokumentacja: lokalnie `mkdocs build --strict`; po wypchnięciu sprawdzić przebieg workflow i otwarcie strony Pages.

- Po każdym punkcie: `cd bridge && pytest` (venv poza `/mnt/c`), nowe testy na zrzutach z `bridge/tests/fixtures/`.
- Nowe typy kanałów i rozszerzenia: lokalny `supla-device` z brokerem (`M2S_TEST_MQTT`), rejestracja na testowym urządzeniu SUPLA.
- Sprzęt: wdrożenie na RPi i test na urządzeniach użytkownika; w dokumentacji rozdzielać „sprawdzone na sprzęcie” od „tylko napisane”.
- Import: etap 0, potem pełny przebieg na czystej instalacji z kopią bramki testowej (16 kanałów, piloty, grupy): urządzenia online bez parowania, ten sam GUID w SUPLA Cloud bez konfliktu, reguły i piloty działają.
- Zigbee: próba 3.1, potem parowanie, sterowanie, grupa, restart, odtworzenie kopii sieci.
- Commity bez stopek o Claude; nowe wydanie tylko po zgodzie użytkownika; danych sieci i kont nie wpisywać do repozytorium.

## Stan realizacji

| Punkt | Stan |
| --- | --- |
| Dokumentacja przez GitHub Pages | `mkdocs.yml` i workflow napisane, budowa lokalna `--strict` przechodzi; przebiegu workflow i strony Pages na GitHubie w tej pracy nie sprawdzano |
| 1.1 Brakujące rodzaje czujników | napisane, testy jednostkowe przechodzą. Czujnik ruchu (`motion`) sprawdzony na sprzęcie 2026-12-16: IKEA MYGGSPRAY sparowany przez Bluetooth na Raspberry Pi, automatyczny kanał ruchu zarejestrowany w SUPLA bez konfliktu kanałów, zdarzenie ruchu dotarło do kanału. Pozostałe typy (`thermo`, `contact`, licznik z `CumulativeEnergyExported`) na sprzęcie i w SUPLA niesprawdzone |
| 1.2 Rolety Matter | roleta Matter (WindowCovering): napisane, testy jednostkowe przechodzą, rozszerzenie `matter_cover` się kompiluje i `supla-device` przyjmuje kanał `MatterCover` (uruchomienie z lokalnym brokerem, bez serwera SUPLA); na prawdziwej rolecie i w SUPLA niesprawdzone. Roleta na dwóch przekaźnikach (`cover_relays`, rozszerzenie `matter_relay_cover`): napisane, testy jednostkowe przechodzą, rozszerzenie się kompiluje, a uruchomienie `supla-device` z lokalnym brokerem (bez serwera SUPLA, czasy przejazdu z pliku stanu) potwierdziło polecenia przekaźników, blokadę, liczenie pozycji i jej zapis; na prawdziwym urządzeniu i w SUPLA niesprawdzone. Oba warianty napisane, sprzęt niesprawdzony |
| 1.2a Matter over Wi-Fi | napisane, testy jednostkowe przechodzą: sieć Wi-Fi w panelu (zakładka Parowanie) i poleceniem `set-wifi-credentials`, plik `config/wifi.json` (0600, w kopii zapasowej, poza repozytorium), przekazanie kontrolerowi po połączeniu i po zmianie, usuwanie, hasło poza API i dziennikami. Sprawdzone na `matterjs-server` 1.6.1 uruchomionym lokalnie bez radia: `set_wifi_credentials` (`ssid`, `credentials`) zapisuje sieć trwale (przetrwała restart kontenera), `server_info` i `get_all_credentials` zwracają tylko nazwę sieci, dziennik kontrolera ma `<redacted>`, `remove_wifi_credentials` czyści wpis. Parowanie prawdziwego urządzenia Wi-Fi (MINI-RBS) z Linuksa niesprawdzone |
| 1.3 Kanały wirtualne | napisane, testy jednostkowe przechodzą: przełącznik (`CustomRelay`), ściemniacz (nowy typ `MatterDimmer` w rozszerzeniu `matter_light`), żarówka CCT (`MatterLight`) i RGB (`MatterRgbLight`) - typy, listy funkcji i flagi kanałów jak w ESP (porównane w źródłach `supla-device`); stan w `config/virtual-state.json`, limit 16, usunięty kanał zostaje jako `detached: true` (offline) i przejmuje go następny kanał tego samego rodzaju; panel (tworzenie, nazwa, sterowanie, usuwanie) sprawdzony wyrenderowaniem. Rozszerzenie się kompiluje; uruchomienie łącznika i `supla-device` z lokalnym brokerem, bez kontrolera Matter i bez serwera SUPLA: kanały online, polecenia wracają jako stan, wolny kanał offline, zatrzymanie łącznika = offline, stan wraca po restarcie. Rejestracja na serwerze SUPLA i sterowanie z aplikacji niesprawdzone. Znacznik `detached` jest ogólny (kanał bez źródła) - do użycia w 1.4 |
| 1.4 Zamiana, odłączanie i ponowne parowanie | pole „Nazwa” przy parowaniu: napisane, testy jednostkowe przechodzą, formularz sprawdzony wyrenderowaniem panelu; na prawdziwym parowaniu i w SUPLA niesprawdzone. Odłączenie (kanały `detached` z `former_node_id`, wyjście z grup, węzeł zostaje albo `remove_node`), zamiana i ponowne podłączenie całego urządzenia z kontrolą rodzaju (licznik opcjonalny, idzie za gniazdkiem), światło → grupa na tym samym kanale, cel parowania „zastąp urządzenie w kanale”, rozpoznanie po odcisku DAC (`CertificateChainRequest` przez `device_command`, odcisk w `config/fingerprints.json`, zbieranie w tle, przejęcie kanałów, nazw i grup, bezpieczny powrót bez odcisku): napisane, testy jednostkowe przechodzą (w tym `check_lock` po każdej operacji), panel sprawdzony wyrenderowaniem z atrapą kontrolera. Nazwy polecenia i pól sprawdzone w źródłach i modelu `matterjs-server` 1.6.1 oraz uruchomieniem kontrolera bez radia (polecenie przyjęte, „węzeł nie istnieje”). **Na sprzęcie sprawdzone:** odczyt odcisku DAC z czujnika MYGGSPRAY oraz (2026-12-17) przejęcie kanału po ponownym parowaniu - ten sam czujnik z nowym numerem węzła przejął dawny kanał SUPLA i nazwę, nowy kanał nie powstał, stary węzeł usunięty z kontrolera; odłączenie i zamiana na inne urządzenie na sprzęcie niesprawdzone |
| 1.5 Piloty | napisane, testy jednostkowe przechodzą (syntetyczne zdarzenia): [`remotes.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/remotes.py) i wspólny wykonawca [`actions.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/actions.py) - gesty Matter z `node_event` klastra Switch (automat przycisku podwójnego i pokrętła jak `m2s_remote.cpp`, dodatkowo „puszczenie” i układ N przycisków), piloty Zigbee z `zha_event` (rejestracja po pierwszym naciśnięciu), akcje jak w ESP oraz ustaw jasność / biel, rolety i kanały wirtualne, `config/remotes.json`, zakładka „Akcje” sprawdzona wyrenderowaniem. Format `node_event` sprawdzony w źródłach i skompilowanym `matterjs-server` 1.6.1 (konwerter uruchomiony w wyrzucanym kontenerze na syntetycznych danych); brak powtórki starych zdarzeń po restarcie wynika ze źródeł (`eventMin` z zapamiętanego numeru), łącznik i tak odrzuca powtórki po numerze i znaczniku czasu. Z prawdziwym pilotem (BILRESA, piloty Zigbee) niesprawdzone; zdarzenia urządzeń usypiających (ICD) po ponownym połączeniu niesprawdzone |
| 1.6 Reguły lokalne | napisane, testy jednostkowe przechodzą (wstrzykiwany zegar i czas lokalny): [`rules.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/rules.py), [`window.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/window.py) - reguły czujników z warunkiem, oknem i wyłączeniem po czasie (z przedłużaniem), reguły progowe (automat i histereza jak `m2s_level.cpp`), brak burzy po starcie (pierwszy odczyt = odniesienie), ponawianie 5 s / 2 min, wykrywanie pętli przy zapisie i limit 20 uruchomień na minutę, okna w strefie hosta (test zmiany czasu w obie strony), `config/rules.json`, panel sprawdzony wyrenderowaniem. Na sprzęcie niesprawdzone |
| 1.7 Powiadomienia Pushover | napisane, testy jednostkowe przechodzą z atrapą serwera Pushover na 127.0.0.1 (bez sieci): [`notify.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/notify.py) - zdarzenia jak `m2s_notify.cpp` (niedostępne zbiorczo z ciszą 5 min po starcie, powrót, bateria z ponownym uzbrojeniem +10, nowa wersja raz w godzinach 9-21), dodane: zalanie, pudełko radiowe (`radios.listeners`), błąd konfiguracji SUPLA, start; reguły powiadomień (czujnik, próg, gest), priorytety -1..2 (2 z `retry`/`expire`), godziny ciszy, odstęp 60 s na regułę, 240 na godzinę, kolejka 8, 3 próby, blokada po 4xx; klucze w `config/pushover.json` (0600, `logs.add_secret`, panel widzi 4 ostatnie znaki), ustawienia w `config/notify.json`; panel sprawdzony wyrenderowaniem. Prawdziwa wysyłka do Pushover niesprawdzona |
| Radio Thread ESP32-C6 po USB | **sprawdzone na sprzęcie** 2026-12-16: ESP32-C6 z `ot_rcp` w wariancie UART ze strony wgrywania, podłączony do serwera przez USB, działa jako radio Thread z OTBR (stan `leader` na odtworzonym datasecie) |
| Dokumentacja: układ działów jak w wersji ESP | 2026-12-16: działy Pierwsze kroki, Instrukcja, Informacje, Dla rozwijających (katalogi w `docs/`), nowe strony Wybierz sprzęt, Pierwsze uruchomienie, Kanały i grupy świateł, Obsługiwane urządzenia, Architektura, Tematy MQTT, Pisanie dokumentacji; budowa `--strict` przechodzi |
| 1.8 Wykresy energii | napisane, testy jednostkowe przechodzą: `energy.py` (SQLite w `data/bridge/energy.db`, próbki co 10 s, zapis paczką co 15 min, minuty 10 dni, godziny 2 lata, dni bez limitu, reset licznika, przerwy rozkładane na godziny, odrzucanie nieprawdopodobnych skoków, historia przypisana do kanału), API `/api/energy` i `/api/energy/<kanał>`, zakładka „Energia” (wykres mocy, słupki energii, zakresy 24 h / dzień / miesiąc / rok, kafelki, tabela; jasny i ciemny motyw, telefon) sprawdzona wyrenderowaniem na przykładowych danych. Kopia: `host/backup.sh` przez `m2s-bridge energy-backup`; `install.sh` i `update.sh` zakładają `data/bridge` (uid 1000) - pierwsza aktualizacja ze starszej wersji wymaga ręcznego `chown` ([Aktualizacje](../instrukcja/aktualizacje.md)). Na RPi z prawdziwymi gniazdkami niesprawdzone |
| 1.9 Mapa Thread | napisane, testy jednostkowe przechodzą: `thread_map.py` (model węzłów i łączy niezależny od rodzaju sieci, rodzic urządzeń na baterii, lider, urządzenia spoza kontrolera), odczyt na żądanie (`read_attribute`, bez budzenia urządzeń na baterii), opcjonalnie REST OTBR `GET /node`, API `/api/thread-map` i `POST /api/thread-map/refresh`, zakładka „Mapa sieci” (graf SVG, szczegóły urządzenia, tabela łączy) sprawdzona wyrenderowaniem na przykładowej sieci. Format pól tablic sprawdzony w definicji klastra (connectedhomeip, matter.js); zrzuty urządzeń IKEA mają te atrybuty, ale z usuniętymi wartościami - 2026-12-17 sprawdzona na RPi z prawdziwym OTBR (radio ESP32-C6 po USB) |
| 1.10 Aktualizacje urządzeń | 2026-12-17, napisane i sprawdzone testami z atrapą kontrolera, **bez aktualizacji prawdziwego urządzenia**: [`device_updates.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/device_updates.py) (`check_node_update`, `update_node`, postęp z atrybutów `0/42/2` i `0/42/3`, jedna aktualizacja naraz, utrata węzła i restart kontrolera, stan w `config/device-updates.json`), codzienne sprawdzanie tylko z informacją (plakietka, zdarzenie `device_update` w powiadomieniach), zakładka „Aktualizacje”. API sprawdzone na `matterjs-server` 1.6.1 (schemat 15) bez urządzeń; brak zdarzeń postępu w WebSocket. 2026-12-17 na RPi sprawdzone samo sprawdzanie aktualizacji prawdziwych urządzeń (żadnej aktualizacji nie uruchomiono). Zigbee: tylko interfejs `UpdateBackend` i opis potrzebnych kroków |
| 1.11 Kopia w panelu | 2026-12-17, napisane i sprawdzone testami, **na prawdziwym hoście nieuruchomione**: odtworzenie z listy i z wysłanego pliku, stan początkowy z wyborem tożsamości SUPLA i sieci Thread ([`maintenance.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/maintenance.py), [`host/maintenance.sh`](https://github.com/enclude/matter2supla-linux-device/blob/main/host/maintenance.sh), [`host/factory-reset.sh`](https://github.com/enclude/matter2supla-linux-device/blob/main/host/factory-reset.sh), [`host/lib-archive.sh`](https://github.com/enclude/matter2supla-linux-device/blob/main/host/lib-archive.sh), nowe opcje `restore.sh`, jednostki `m2s-maintenance` i `config/host-units`, `host/post-update.sh`); ochrona tożsamości SUPLA w [`supla-device/entrypoint.sh`](https://github.com/enclude/matter2supla-linux-device/blob/main/supla-device/entrypoint.sh) (odcisk GUID w `config/supla/identity.json`, odmowa startu, przyjęcie istniejącego pliku) sprawdzona też w zbudowanym obrazie z lokalnym brokerem. Skrypty hosta sprawdzone w katalogu tymczasowym z atrapami `docker`, `systemctl`, `chown`. Po przeglądach bezpieczeństwa odtwarzanie i stan początkowy z panelu są **domyślnie wyłączone** (`M2S_HOST_MAINTENANCE=1` w `.env` je włącza), odtworzenie jest transakcyjne, a kopia sprawdza sama siebie. 2026-12-17 na RPi sprawdzone: `host/backup.sh` po wzmocnieniu uruchomiony jako prawdziwy root (z samokontrolą archiwum) i kopia ręczna z panelu przez jednostkę `.path` z 10-minutowym odstępem; odtworzenie i stan początkowy z panelu nadal nieuruchomione na prawdziwym hoście |
| 2 Import kopii `.m2s` | 2026-12-17, napisane i sprawdzone, **nieuruchomione z prawdziwą kopią ani na sprzęcie**: [`esp_import.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/esp_import.py), `m2s-bridge import-esp`, [`host/import-esp.sh`](https://github.com/enclude/matter2supla-linux-device/blob/main/host/import-esp.sh) (próba, kontrola świeżej instalacji, kopia, dane na bok, import, `.env`, Thread, supla na końcu z zatrzymaniem przy konflikcie, `--rollback`), `VENDOR_ID`/`FABRIC_ID` w compose, strona [Przeniesienie z bramki ESP](../instrukcja/import-z-esp.md). Testy na syntetycznych kopiach budowanych jak `m2s_backup.cpp`: 19 rodzajów kanałów, kanały odłączone, grupy, piloty, reguły, okna, powiadomienia, uszkodzone pliki, nowszy firmware, odmowy, skrót kluczy KVS, wektor skróconego identyfikatora fabric (zgodny z `GlobalFabricId.compute` z matter.js w obrazie), dataset, odczyt plików przez `config`, `supla_config` z `check_lock`, piloty, reguły i powiadomienia. Sprawdzone w wyrzucanym kontenerze `matterjs-server` 1.6.1 (bez radia): kontroler wygenerowany przez matter.js w formacie ESP, zaimportowany z syntetycznej kopii, został przejęty („Installed the legacy CA”, „Added legacy fabric 1”, 18 węzłów wstrzykniętych), `start_listening` zwraca 18 węzłów z opisem, restart bez zmian; bez `VENDOR_ID` serwer pomija dane i zakłada nowy kontroler. `host/import-esp.sh` przećwiczony z atrapą Dockera (dongle, pudełko, konflikt SUPLA z wycofaniem, niepusty `data/matter`, `--force-empty-check`, `--dry-run`, zły plik). Do potwierdzenia w etapie 0: połączenie z prawdziwymi węzłami, sieć Thread z datasetu kopii, rejestracja w SUPLA bez konfliktu kanałów |
| 3.1 Próba przejęcia sieci z Zigbee2MQTT | nie wykonana (wymaga użytkownika i jego dongla); kreator przejęcia napisany (3.4) |
| 3.2 Moduł Zigbee | napisane, testy przechodzą: `zigbee.py` na `zha.Gateway` (start w tle z ponawianiem 5-120 s, Matter działa bez Zigbee), baza i kopia w `data/zigbee/` (`coordinator_backup.json` co 6 h i po zmianie kanału), radia `znp` / `ezsp` (niesprawdzone) / `ziggurat`, ustawienia `M2S_ZIGBEE_*`, polecenia `zigbee-backup` i `serial-tcp`; testy na atrapie bramki i z prawdziwymi `zha` 2.5.2 / `zigpy` 2.5.2 bez radia (konfiguracja, nazwy komend i atrybutów, maska kanałów, kopia sieci); obraz łącznika z dodatkiem `zigbee` zbudowany (amd64: 267 → 337 MB), wszystkie zależności mają koła arm64. **Na sprzęcie (2026-12-17, RPi, ESP32-C5 przez Ziggurat, w stosie):** nowa sieć z kreatora panelu (kanał 12), skan zakłóceń, otwarcie sieci na 60 s, kopia sieci (`coordinator_backup.json` i spójna kopia `zigbee.db` w `backup.sh`), ta sama sieć po restarcie łącznika oraz `zigbee-serial` i `ziggurat`; Matter i Thread działają obok. Moduł Zigbee sprawdzony od początku do końca na sprzęcie 2026-12-17 z płytką ESP32-C5 (`ot_rcp` po USB, Ziggurat): sieć utworzona z panelu na kanale 12, przetrwała restarty, żarówka Adeo ZBEK-5 (biel regulowana) sparowana w ok. 4 s, kanał SUPLA utworzony, sterowanie z panelu, SUPLA Cloud i aplikacji działa, stan zwrotny po ok. 50-100 ms. Niesprawdzone: grupy, przejęcie sieci z Zigbee2MQTT, dongle Sonoff po USB, urządzenia na baterii (uśpione). |
| 3.3 Wspólny model urządzeń | napisane, testy przechodzą: `transport` i `ieee` w `devices.yaml` (stare pliki bez zmian), tematy `<prefix>/zigbee/<ieee>/...`, przekład ZCL → Matter w `zigbee_model.py`, ten sam dobór kanałów, odłączanie, zamiana, nazwy i energia dla obu transportów; nowy typ `light_dimmer` (`MatterDimmer`) także dla Matter |
| 3.4 Panel Zigbee | napisane, testy API przechodzą, panel sprawdzony wyrenderowaniem na przykładowych danych: stan sieci, kreator (przejęcie z `coordinator_backup.json` i nazwy z `configuration.yaml`/`devices.yaml` Zigbee2MQTT albo nowa sieć z kanałem), parowanie 60 s z listą dołączających i wyborem „po sparowaniu”, oznaczenie Zigbee na liście kanałów, usuwanie z sieci, diagnostyka, skan zakłóceń, zmiana kanału, błędy nadawania. Nazwy z bazy `database.db` Zigbee2MQTT nie są importowane (tylko z plików YAML) |
| 3.5 Grupy | napisane, testy przechodzą: grupy łącznika mieszające Matter i Zigbee, natywna grupa Zigbee `m2s:<nazwa>` dla członków Zigbee (ramka grupowa od dwóch członków Zigbee, barwa tylko przy wspólnym zakresie). Brak rodzaju grupy dla `light_dimmer` |
| 3.7 Mapa sieci Zigbee | napisane, testy przechodzą, panel sprawdzony wyrenderowaniem: przełącznik Thread / Zigbee w zakładce „Mapa sieci”, dane z topologii `zigpy` (sąsiedzi, trasy, LQI), odczyt tylko z koordynatora i routerów |
| 3.8 Ustawienia urządzeń (jak w Zigbee2MQTT) | 2026-12-17, napisane i sprawdzone testami (atrapy Matter na zrzutach KAJPLATS/GRILLPLATS, atrapa sieci Zigbee, Chromium), **na urządzeniach niesprawdzone**: [`device_settings.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/device_settings.py) - po powrocie zasilania (`StartUpOnOff`, także „przełącz”), jasność i barwa po powrocie zasilania, jasność po włączeniu, czas włączania i wyłączania, dla Matter (`write_attribute` / `read_attribute`) i Zigbee (ZCL, 0xFF/0xFFFF = poprzednia), zapis z potwierdzeniem odczytem, grupy z wynikiem dla każdego światła, limit 15 s; czas przejścia poleceń bramki na kanał (`transition` w `devices.yaml`); szczegóły Zigbee (NWK, LQI, RSSI, rola, zasilanie, quirk, klastry) i „Rozpoznaj ponownie”. Celowo pominięte: OTA Zigbee, powiązania (binding), sceny, konsola klastrów, edytor raportowania, atrybuty producentów (Tuya, Aqara) |
| Stos Zigbee | napisane: `docker-compose.zigbee-usb.yml`, `docker-compose.zigbee-esp.yml` (sprawdzone `docker compose config`), `host/99-zigbee.rules.example` (bez numerów seryjnych; płytki ESP po gnieździe USB), `install.sh --zigbee=usb|esp`, Zigbee w `backup.sh` / `restore.sh` / `update.sh`. 2026-12-17 dodatek `docker-compose.zigbee-esp.yml` uruchomiony na RPi (płytka przez `ZIGBEE_RCP_DEVICE` ze ścieżką `/dev/serial/by-id/`) i `backup.sh` z Zigbee; `docker-compose.zigbee-usb.yml`, `install.sh --zigbee`, `restore.sh` i `update.sh` z Zigbee na sprzęcie niesprawdzone |
| Strona wgrywania wersji Linux | 2026-12-17, napisane i sprawdzone lokalnie, **nie wdrożone** na publiczny serwer (wdrożenie tylko z decyzji użytkownika, kroki w `webflasher/README.md`): wybór „Radio Thread po USB” / „Radio Zigbee po USB” (ten sam `ot_rcp`, osobny manifest) / „Pudełko radiowe Thread w sieci Wi-Fi” (firmware z `radio-firmware/`, Improv), wersje i pliki z sumami SHA-256, zakładka Konsola (Web Serial, polecenia pudełka, zapis z ukryciem kluczy), wygląd jak dokumentacja, bez kopii `.m2s`, zgłoszeń i statystyk. Obraz z obiema rodzinami firmware zbudowany lokalnie `docker compose build` (ESP-IDF przypięty skrótem, wersja pudełka z `git describe` albo z paczki `pack.sh`); manifesty i obrazy pobrane z kontenera (nagłówki ESP i sumy zgodne), strona wyrenderowana w Chromium (jasny, ciemny, telefon, przeglądarka bez Web Serial). Wgrywanie z nowej strony na płytce niesprawdzone; pudełko na płytce nieuruchomione |
| 4.1 Thread po sieci - strona Linux | 2026-12-17, napisane i sprawdzone testami, **nie uruchomione z prawdziwym pudełkiem** (firmware też nieuruchomiony): `radios.py` (mDNS `_m2s-radio._tcp` i `_meshcop._udp` przez python-zeroconf 0.154, klient API 2 wyłącznie przez HTTPS z certyfikatem pudełka przypiętym przy przejęciu, odcisk obowiązkowy także w API panelu, przejęcie z tokenem w `config/radios.json`, polskie komunikaty kodów błędów i OTA, osobne zgłoszenie pudełka widocznego w mDNS bez HTTPS, zdarzenia zniknięcia i odrzucenia tokenu, przełączanie radia Thread: nowa sieć / sieć pudełka / przeniesienie z `otbr` przez jego REST / z kopii, OTA), `host_net.py` (trasa do prefiksu OMR z `/proc/net/ipv6_route`, poprawka dla NetworkManagera, networkd i jądra - według źródeł), pudełko jako border router na mapie Thread, zakładka „Radia” (sprawdzona wyrenderowaniem), polecenia `radio-dataset` i `radio-status`; `otbr` w profilu `usb-thread` z migracją (`host/lib-thread-mode.sh` w `update.sh`, `install.sh --thread=usb|box`, `init-thread.sh`, `backup.sh`, `restore.sh`), `host/use-radio-box.sh`, `setup-host.sh --box`; `docker compose config` dla wszystkich dodatków z profilem i bez. Testy: atrapa pudełka HTTP (okno przejęcia, przejęcie wstępne, błędy kontraktu), przeniesienie sieci, nieujawnianie tokenu, trasy, mapa, panel, prawdziwy mDNS na komputerze (ogłoszenie i wykrycie przez zeroconf - działa w WSL2). Sprawdzone osobno na wyrzucanych kontenerach: kontener z wyłączonego profilu nie jest zatrzymywany przez `up -d`, `down` ani `--remove-orphans`, więc stary `update.sh` nie wyłącza `otbr`. Domyślny stos nadal z donglem (`.env.example`); Bluetooth zostaje przy serwerze. Lista testu na sprzęcie: [Pudełko radiowe](../pierwsze-kroki/pudelko-radiowe.md#lista-kontrolna-pierwszego-testu-na-sprzęcie) |
| Firmware pudełka radiowego (`radio-firmware/`) | 2026-12-17, napisane, **na płytce nieuruchomione**: router graniczny Thread na jednym układzie (C6, C5) z Wi-Fi, Improv i konsolą, mDNS, API 2 przez HTTPS (certyfikat ECDSA P-256 tworzony raz, błąd zapisu lub odczytu wyłącza HTTPS zamiast zmieniać klucz), przejęcie tokenem, OTA z potwierdzaniem, anty-rollback (numer bezpieczeństwa), opcjonalny podpis obrazów i odrzucanie zmiany trybu podpisu. Testy rdzenia w czystym C na komputerze (356 sprawdzeń, ASan/UBSan), budowa w Dockerze (`build-docker.sh`). Kontrakt: [radio-firmware/README.md](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md) |
| 4.4 Pośrednik Bluetooth | tylko ocena ([radio-firmware/README.md](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#pośrednik-bluetooth-do-parowania---ocena-nie-zaimplementowano)); pośrednik na ESP nie zaimplementowano. Ta sama droga po stronie łącznika (przekaźnik do `/ble` w sesji panelu) jest już używana przez telefon - wiersz „HTTPS panelu i Bluetooth telefonu” |
| HTTPS panelu i Bluetooth telefonu | 2026-12-17, **sprawdzone na sprzęcie**: HTTPS na porcie 8099 (`tls.py`, `panel_listener.py`; urząd bramki z ograniczeniami nazw albo własny certyfikat, przekierowanie zwykłego HTTP z sieci, `Secure`, `M2S_WEB_TLS=off`) - na RPi urząd i certyfikat utworzone, certyfikat weryfikuje się urzędem, HTTP z LAN przekierowany; parowanie przez Web Bluetooth telefonu jako klienta pośrednika `matterjs-server` (`BLE_PROXY`, `docker-compose.ble-proxy.yml`, `ble_phone.py`, strona w zakładce „Parowanie” z diagnostyką i próbą) - Chrome 159 na Androidzie, ostrzeżenie certyfikatu kliknięte bez instalowania urzędu, MYGGSPRAY sparowany za pierwszym razem w 86 s (PASE ok. 8 s, segment BTP 20 B, bo Chrome nie ma `maxWriteWithoutResponseSize` ani `watchAdvertisements`), ogłoszenie złożone z kodu przyjęte. RPi działa teraz na `main` w trybie pośrednika. Testy: protokół w źródłach 1.6.1, strona w Chromium bez okna z atrapą Web Bluetooth i atrapą `/ble`. Opis: [Parowanie](../pierwsze-kroki/parowanie.md#bluetooth-telefonu-zamiast-serwera), [Bluetooth telefonu](ble-przez-telefon.md#pomiary-na-sprzęcie-2026-12-17) |
| Skanowanie kodu QR na żywo | 2026-12-17, napisane i sprawdzone testami, **na telefonie niesprawdzone**: przycisk „Skanuj kod aparatem” w zakładce „Parowanie” (tylko w bezpiecznym kontekście), `BarcodeDetector` przeglądarki, a bez niego klatki co ok. 0,5 s do `/api/qr/frame` (limit rozmiaru i częstotliwości, dekodowanie w wątku, bez zapisu i bez kodu w dzienniku); kod sprawdzany tym samym odczytem co przy parowaniu przez telefon (`/api/qr/check`); aparat zwalniany po odczycie, zamknięciu, zmianie zakładki, przejściu w tło, zamknięciu strony i po minucie. Testy: jednostkowe i API, Chromium bez okna z atrapą aparatu (plik Y4M z kodem QR) - ścieżka przez łącznik od początku do końca, gałąź `BarcodeDetector` na atrapie. Opis: [Parowanie](../pierwsze-kroki/parowanie.md#skanowanie-kodu-qr-aparatem) |
| Restart Raspberry Pi | **sprawdzone na sprzęcie**: stos wraca sam po restarcie |
| Pozostałe punkty | nierozpoczęte: etap 0 (próba importu z prawdziwą kopią ESP), 3.1 (przejęcie sieci z Zigbee2MQTT), 4.0 (pomiary na biurku), 4.2 (wyszukiwanie koordynatorów sieciowych Zigbee przez mDNS), 4.3 (instalacja w LXC) |

## Przeglądy bezpieczeństwa (2026-12-17)

Trzy rundy przeglądu kodu łącznika, skryptów hosta i firmware pudełka; każda poprawka ma test regresji (drzewa w `/tmp`, atrapy poleceń, przestrzenie nazw użytkownika, bez prawdziwego roota). Na Raspberry Pi (2026-12-17) sprawdzone: kontrola układu katalogu przy wdrożeniu `main`, `host/post-update.sh`, Mosquitto bez roota z `mosquitto/` i `host/backup.sh` jako prawdziwy root; reszta tylko testami. Opis zabezpieczeń: [Bezpieczeństwo](../informacje/bezpieczenstwo.md).

- **Rundy 1 i 2:** katalog projektu tylko roota, wymiana plików między hostem a `config/` przez pomocnika bez podążania za dowiązaniami, katalogi kopii przejmowane przez roota, odtwarzanie tylko z własnej kopii roota sprawdzanej przed i po rozpakowaniu, kopie z panelu jako niezaufane, `.env` z kopii tylko z `--with-env`, limit logowań do panelu, ochrona przed DNS rebinding, import ESP w kontenerze jako uid 1000, pudełko radiowe wyłącznie przez HTTPS z przypiętym certyfikatem, poprawki reguł, energii i importu.
- **Runda 3:** pomocnik `host/lib-safe-io.py` sam zrzuca uprawnienia (bez debugowania przez uid 1000), drzewa bez rekurencji i z limitami, odtworzenie transakcyjne, jedna reguła nazw i samokontrola kopii, migracja przez nowy klon zamiast `--fix-owner`, `git` bez zapisu w `config/`, konfiguracja Mosquitto poza `config/`, kontenery `mqtt`, `supla` i `bridge` bez uprawnień jądra, kolejka logowań z limitem.

**Domyślnie włączone teraz:** skrypty hosta odmawiają pracy w katalogu, który może zmienić ktoś inny niż root; panel słucha na `127.0.0.1`, a bez hasła jest tylko do podglądu (pierwsze hasło tylko z tego urządzenia); zlecenia odtworzenia i stanu początkowego z panelu do hosta są **wyłączone** (włącza dokładnie `M2S_HOST_MAINTENANCE=1`); kopie codzienne i ręczne działają (ręczna najwyżej co 10 minut); przejęcie pudełka wymaga odcisku certyfikatu.
