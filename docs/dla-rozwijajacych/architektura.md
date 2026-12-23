# Architektura

Łącznik w `bridge/` obsługuje urządzenia i panel WWW. Z kontrolerem Matter łączy się przez WebSocket, z radiem Zigbee bezpośrednio lub przez Ziggurat. Polecenia SUPLA i stany kanałów przechodzą przez MQTT. Przed zmianą obsługi sprzętu sprawdź [pułapki integracji](pulapki.md).

## Usługi

```mermaid
flowchart LR
  D["Matter przez Thread"] <-->|802.15.4| R["ESP z ot_rcp przy USB"]
  R <--> O["otbr"]
  O <-->|IPv6| MS["matter-server"]
  D <-->|802.15.4| PB["Pudełko Thread"]
  PB <-->|IPv6 przez LAN| MS
  W["Matter przez Wi-Fi"] <-->|IPv6 przez LAN| MS
  MS <-->|WebSocket| B["bridge i panel WWW"]
  A["Klimatyzator Midea"] <-->|LAN| B
  DT["Adapter DTSU"] -->|HTTP w LAN| B
  PB <-->|HTTPS| B
  B <-->|MQTT| Q["mqtt"]
  Q <-->|MQTT| S["supla"]
  S <--> C["SUPLA Cloud"]
  Z["Urządzenia Zigbee"] <--> N["ESP z zigbee-ncp"]
  N <-->|TLS lub USB| B
  Z <--> U["Dongle Zigbee"]
  U <-->|USB| B
  Z <--> E["ESP z ot_rcp i Ziggurat"]
  E <--> B
```

Schemat pokazuje warianty. Dla każdej sieci wybierz jedno radio. Usługi Compose pracują w sieci hosta.

- **Thread.** [Pudełko Thread](../pierwsze-kroki/pudelko-radiowe.md) samo pełni rolę routera granicznego. Kontroler korzysta z ogłoszonej trasy IPv6, a łącznik wykrywa pudełko przez mDNS i zarządza nim przez HTTPS z przypiętym certyfikatem. Przy donglu USB profil `usb-thread` uruchamia kontener `otbr`.
- **Zigbee.** Łącznik używa `zha` i `zigpy`. Koordynator `zigbee-ncp` prowadzi sieć na płytce. Protokół M2S-ZNCP działa przez TLS na porcie 6639 lub łącze szeregowe USB. Dla ESP z `ot_rcp` przy USB dodatek Compose uruchamia `zigbee-serial` i `ziggurat`. [Warianty Zigbee](../instrukcja/zigbee.md#radio).
- **DTSU.** Moduł `dtsu.py` obsługuje [lokalny licznik trójfazowy](../instrukcja/dtsu.md). Jeden odczyt zasila panel i po dodaniu kanału także historię energii i rozszerzenie `dtsu_meter` przez [lokalny MQTT](tematy-mqtt.md#licznik-trójfazowy-dtsu).
- **Midea.** [Integracja opcjonalna](../instrukcja/midea.md) komunikuje się bezpośrednio z klimatyzatorem. Po połączeniu panel działa również bez MQTT i bez kontrolera Matter. Bramka łączy się z usługą producenta tylko na żądanie przy autoryzacji V3 przez konto.
- **Parowanie Matter.** Dodatki Compose dla Bluetooth serwera i [Bluetooth telefonu](ble-przez-telefon.md) wzajemnie się wykluczają. Przy udostępnianiu urządzenia już obecnego w sieci lokalnej można pominąć Bluetooth.

Zobacz też [usługi, porty i pliki](../informacje/jak-to-dziala.md), [tematy MQTT](tematy-mqtt.md) i [kontrakt firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md).

## Moduły łącznika (`bridge/src/m2s_bridge/`)

| Plik | Rola |
| --- | --- |
| `cli.py` | wiersz poleceń ([Polecenia CLI](../informacje/cli.md)) |
| `config.py` | wczytywanie, walidacja i zapis `devices.yaml`; urządzenia Zigbee mają `transport: zigbee` i `ieee`, a w pamięci klucz `2^64 + adres IEEE` (nie koliduje z numerami węzłów Matter) |
| `core.py` | logika urządzenia ⇄ MQTT, niezależna od transportu: jeden słownik węzłów w postaci Matter (`endpoint/klaster/atrybut`), komendy wysyłane przez źródło węzła (`sender_of`: klient Matter albo usługa Zigbee); grupy z członkami Zigbee wysyłają im jedną ramkę natywnej grupy |
| `midea_lan.py` | wykrywanie V2/V3, autoryzacja własnego urządzenia, odczyt i potwierdzanie poleceń w LAN |
| `midea.py` | włączenie integracji, konfiguracja dostępu, osobne odczyty klimatyzatorów, formaty stanów i poleceń |
| `matter_client.py` | cienki klient WebSocket kontrolera |
| `manager.py` | lista urządzeń, automatyczne kanały, parowanie, dane dla panelu |
| `runner.py` | połączenia z brokerem i kontrolerem, ponawianie |
| `supla_config.py` | generator `supla-device.yaml` i blokada kanałów (`channels.lock.json`: typy, numery usunięte, przyjęte przez serwer) |
| `supla_status.py` | stan rejestracji i raport konfliktu kanałów od rozszerzenia `m2s_device` (`config/supla/supla-status.json`, `conflict-report.json`); ocena, który kanał usunięto w SUPLA Cloud ([Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów)) |
| `topics.py` | nazwy tematów MQTT |
| `web.py`, `web_ui.html`, `web_login.html` | API, logowanie i panel WWW |
| `panel_listener.py`, `tls.py` | rozpoznanie HTTP i HTTPS na jednym porcie, certyfikat serwera i lokalny urząd certyfikacji |
| `web_dev.html`, `dev_report.py`, `redact.py` | [diagnostyka](../instrukcja/panel.md#diagnostyka-strona-dev), raport i ukrywanie danych przed przekazaniem do przeglądarki |
| `ble_phone.py`, `pairing_codes.py` | pośrednik Web Bluetooth oraz zapis i odczyt kodów parowania Matter |
| `device_settings.py` | ustawienia zapisywane w urządzeniach Matter i Zigbee |
| `esp_upload.py`, `gateway_update.py` | obsługa importu z panelu i zlecanie aktualizacji bramki hostowi |
| `sensor.py` | czujniki: rozpoznanie typu (zalanie, temperatura i wilgotność, CO2, PM2.5, ruch, otwarcie, bateria) i stan dla kanałów `...Parsed` |
| `wifi.py` | sieć Wi-Fi dla urządzeń Matter na Wi-Fi: zapis w `config/wifi.json` i przekazanie kontrolerowi |
| `logs.py` | dzienniki dla zakładki „Logi”: łącznik z pamięci, kontroler z pliku, wycinanie sekretów |
| `qr.py` | odczyt kodu `MT:…` ze zdjęcia i klatek aparatu (zxing-cpp + Pillow) |
| `diagnostics.py` | zrzut diagnostyczny węzła |
| `light.py` | przeliczenia dla świateł: poziom i miredy Matter ↔ skala SUPLA 0-100 |
| `meter.py` | licznik energii: wykrywanie pomiarów i przeliczenia jednostek |
| `cover.py` | rolety (WindowCovering): rozpoznanie endpointu, pozycja, kierunek, kalibracja, format tematów |
| `relay_cover.py` | roleta na dwóch przekaźnikach: format tematów (stan przekaźników, komendy, polecenia z panelu, raport pozycji), wybór endpointów |
| `virtual.py` | kanały wirtualne: rodzaje, stan i jego zapis w `config/virtual-state.json`, format tematów |
| `replace.py` | dopasowanie funkcji nowego urządzenia do kanałów starego (zamiana urządzenia pod kanałem) |
| `identity.py` | odcisk certyfikatu urządzenia (DAC) i jego zapis w `config/fingerprints.json` - rozpoznanie po ponownym parowaniu |
| `pairing_dates.py` | daty sparowania urządzeń Zigbee w `config/paired.json`; dla Matter panel pokazuje `date_commissioned` z kontrolera |
| `version.py` | wersja wbudowana w obraz i sprawdzanie najnowszego wydania na GitHubie |
| `energy.py` | historia liczników energii w SQLite (`data/bridge/energy.db`): próbki co 10 s zbierane w pamięci, zapis paczką co 15 minut, kubełki minutowe (10 dni), godzinowe (2 lata) i dzienne (bez limitu), obsługa resetu licznika i przerw, dane wykresów dla panelu, kopia bazy (`energy-backup`) |
| `zigbee.py` | sieć Zigbee na `zha.Gateway` (bez Home Assistanta): start w tle z ponawianiem, kreator (nowa sieć albo przejęcie z `coordinator_backup.json`), zdarzenia urządzeń, zrzuty dla core.py, komendy i zapis atrybutów, maksymalna jasność świateł (przeliczenie poziomu: core.py zna logiczny, radio, pamięć `zigpy` i diagnostyka - surowy), natywne grupy, parowanie, usuwanie, skan zakłóceń, zmiana kanału, skan topologii, kopia sieci; importuje `zha` dopiero przy starcie (dodatek `zigbee` w `pyproject.toml`) |
| `z2s.py` | [Import sieci Z2S](../instrukcja/zigbee.md#kopia-z-z2s-zigbee2supla), walidacja pliku i potwierdzeń, przesyłanie do wybranego radia przez HTTPS, sprawdzenie wyniku po restarcie |
| `zigbee_z2s.py` | zapis stanu importu, prywatna kopia sieci i plików bazy Zigbee, odtworzenie plików po powrocie do poprzedniej sieci |
| `zigbee_zip.py` | odczyt kopii koordynatora i opcjonalnych plików z archiwum Zigbee2MQTT w pamięci, z kontrolą rozmiaru. Plik YAML dostarcza nazwy, a `database.db` pomaga dobrać urządzenia do aktywnego wykrywania |
| `zigbee_model.py` | część Zigbee bez bibliotek radia: ustawienia z `M2S_ZIGBEE_*`, przekład klastrów ZCL na atrybuty Matter (IAS Zone, Metering, ElectricalMeasurement, PowerConfiguration, Basic), komendy i zapis ZCL, zrzut diagnostyczny, mapa sieci z tablic sąsiadów (LQI), kontrola pliku kopii, nazwy z plików Zigbee2MQTT |
| `box_link.py` | połączenie z pudełkiem Zigbee przez TLS i obsługa starszego pośrednika `radio-link` dla Ziggurat |
| `zncp.py`, `zncp_radio.py` | protokół M2S-ZNCP, wznawianie połączenia i sterownik `m2s-ncp` dla `zigpy` |
| `zigbee_updates.py`, `zigbee_ota.py` | ustawienia, dobór i przesyłanie firmware urządzeń Zigbee na żądanie przez `zigpy` |
| `serial_tcp.py` | port szeregowy radia jako gniazdo TCP dla serwera Ziggurat (otwarcie bez resetu płytek z CH340/CH343) |
| `radios.py` | wykrywanie Thread i Zigbee przez mDNS, HTTPS z przypięciem certyfikatu, przejęcie i wybór pudełka, przeniesienie sieci Thread, diagnostyka i aktualizacja pudełka |
| `host_net.py` | trasa serwera do sieci Thread za pudełkiem: odczyt `/proc/net/ipv6_route` i `/proc/sys/net/ipv6/conf/<if>/*` (łącznik pracuje w sieci hosta), ocena trasy do prefiksu OMR i poprawka dla NetworkManagera, systemd-networkd albo samego jądra |
| `actions.py` | wspólny wykonawca akcji pilotów i reguł: akcje dozwolone dla rodzaju kanału, jasność i biel z pamięcią 3 s (jak ESP), łączenie szybkich poleceń do jednego urządzenia, katalog kanałów dla panelu, dziennik „Ostatnie zdarzenia” |
| `remotes.py` | piloty: zdarzenia `node_event` klastra Switch (0x003B) z kontrolera i `zha_event` z `zigbee.py` przekładane na gesty (automat przycisku i pokrętła jak `m2s_remote.cpp`, powtarzanie przytrzymania), ochrona przed powtórką starych zdarzeń (numer zdarzenia, znacznik czasu urządzenia), przypisania w `config/remotes.json` |
| `rules.py` | reguły czujników (warunek, okno, wyłączenie po czasie, ponawianie, wykrywanie pętli, limit uruchomień) i progowe (automat progu z histerezą jak `m2s_level.cpp`), zapis w `config/rules.json`; logika z wstrzykiwanym zegarem, wywoływana przy każdej zmianie stanu (`core.change_listeners`) i co 0,1 s z `runner.py` |
| `window.py` | okna godzinowe (logika `m2s_window.h`): dni rozpoczęcia, przez północ, cała doba, strefa czasowa hosta i wskazanie zegara (zmiana czasu bez przesunięć) |
| `notify.py` | powiadomienia Pushover (aiohttp): zdarzenia bramki (dostępność, bateria, nowa wersja, zalanie, pudełka radiowe, błąd SUPLA, start), reguły powiadomień, godziny ciszy, limity i ponawianie jak `m2s_notify.cpp`; klucze w `config/pushover.json` (0600, wycinane z dziennika), ustawienia w `config/notify.json` |
| `device_updates.py` | aktualizacje firmware urządzeń Matter przez dostawcę OTA kontrolera (`check_node_update`, `update_node`): maszyna stanów jednej aktualizacji z postępem z atrybutów `0/42/2` i `0/42/3`, limity czasu, restart kontrolera, stan w `config/device-updates.json`, codzienne sprawdzanie tylko z informacją; obsługa Zigbee w oddzielnych modułach |
| `maintenance.py` | odtworzenie kopii i stan początkowy z panelu: kontrola archiwum bez rozpakowania, zlecenia dla hosta w `config/maintenance-request` (wykonuje je `host/maintenance.sh`), wynik z `config/maintenance-result.json`, kanały jako wolne po resecie (`factory-channels`) |
| `supla_identity.py` | ochrona tożsamości SUPLA - strona panelu: stan z `config/supla/identity-status.json` (zapisuje go `supla-device/entrypoint.sh`), ostrzeżenie o wstrzymanym starcie, zgoda na nową tożsamość (`config/supla/new-identity`) |
| `esp_import.py` | dwa tryby (pełny lub `--network-only` bez konfiguracji SUPLA), import kopii bramki ESP (`.m2s`, polecenie `import-esp`): kontrola pliku jak `m2s_backup.cpp`, rekordy NVS (układy jak edytor `file.js`), tożsamość kontrolera Matter z `CHIP_KVS` do `chip.json` (nazwy kluczy odtwarzane ze skrótów SHA-1, minimalny dekoder TLV, skrócony identyfikator fabric HKDF), dataset Thread, GUID/AUTHKEY, kanały z kontrolą typów SUPLA, grupy, piloty, reguły, powiadomienia, stany; plan jako czyste funkcje, zapis wszystko albo nic |
| `thread_map.py` | mapa sieci Thread: model węzłów i łączy (niezależny od rodzaju sieci, z myślą o Zigbee) z atrybutów ThreadNetworkDiagnostics (`0/53/1` rola, `0/53/7` sąsiedzi, `0/53/8` trasy, `0/53/13` lider, `0/53/64` RLOC16) i GeneralDiagnostics (`0/51/0` - własny adres rozszerzony); odczyt na żądanie przez `read_attribute`; border router z diagnostyki pudełka radiowego (z jego tablicami sąsiadów i routerów), a bez pudełka opcjonalnie z REST OTBR (`GET /node`) |

## Rozszerzenia supla-device

`supla-device/extensions/` zawiera własne typy kanałów dołączane przy budowie obrazu (`SUPLA_LINUX_EXTENSION_DIRS` w `supla-device/Dockerfile`). `matter_light` dodaje typ `MatterLight` - ściemniacz z regulacją bieli: przekazuje jasność i biel z SUPLA do łącznika i odbiera stan światła. Ten sam plik zawiera typ `MatterRgbLight` - żarówka kolorowa (ściemniacz CCT + RGB) z własnym formatem tematów (opis w [Tematy MQTT](tematy-mqtt.md#światła)). Wersja `supla-device` dla Linuksa ma dla świateł tylko klasę testową bez sterowania, stąd własne rozszerzenie.

Rozszerzenie `midea_ac` rejestruje termostat HVAC i opcjonalny termometr pokojowy, oba pod tym samym identyfikatorem podurządzenia. [Polecenia i stany](tematy-mqtt.md#klimatyzatory-midea) mają osobne tematy. Łącznik używa [msmart-ng](https://github.com/mill1000/midea-msmart) do komunikacji z urządzeniem i [midea-local](https://github.com/midea-lan/midea-local) do jednorazowego logowania.

Punkty odniesienia to [MDV2Supla](https://github.com/nonflammable/MDV2Supla) dla mapowania klimatyzatora na termostat SUPLA oraz [Midea Smart AC](https://github.com/mill1000/midea-ac-py) dla wyszukiwania i sterowania lokalnego. W Matter2Supla Linux użytkownik może wprowadzić posiadaną parę token i klucz lub zalogować się na własne konto producenta. Bramka nie ma wbudowanego konta.

`subdevices.py` dobiera trwały identyfikator dla kanałów nowego urządzenia fizycznego. Zapisuje nazwę i opis w blokadzie. Generator przekazuje listę `m2s.subdevices` do rozszerzenia `m2s_device`, które rejestruje podurządzenia i obsługuje [identyfikację przez MQTT](tematy-mqtt.md#identyfikacja-podurządzenia).

`m2s_device` nie dodaje typu kanału: zgłasza flagi usuwania kanałów (gdy w `supla-device.yaml` jest `m2s: {channel_deletion: true}`), zapisuje raport konfliktu kanałów i stan rejestracji do `config/supla/` (ścieżki ze zmiennych `M2S_SUPLA_CONFIG` i `M2S_SUPLA_STATUS_DIR`, ustawianych w `supla-device/entrypoint.sh`). Opis: [Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów). Przy włączonym Zigbee to rozszerzenie obsługuje też [parowanie z SUPLA Cloud](tematy-mqtt.md#parowanie-zigbee-z-supla-cloud) przez lokalny broker.

`matter_meter` dodaje typ `MatterMeter` - standardowy `ElectricityMeterParsed` zgłaszany jako jednofazowy, który przy nieważnych danych (urządzenie niedostępne, stan wygasł) przełącza kanał w offline.

`matter_cover` dodaje typ `MatterCover` - roletę (podklasa `RollerShutterInterface`), której pozycją, ruchem i kalibracją zarządza samo urządzenie Matter: kanał nie ma ustawień czasu przejazdu, kalibracja z SUPLA jest odrzucana, a do łącznika trafiają wyłącznie polecenia z serwera SUPLA (format tematów w [Tematy MQTT](tematy-mqtt.md#roleta-matter)). Sprawdzone kompilacją i uruchomieniem z lokalnym brokerem, bez serwera SUPLA i bez prawdziwej rolety.

`matter_relay_cover` dodaje typ `MatterRelayCover` - roletę na dwóch przekaźnikach Matter (podklasa `RollerShutter`): pozycję liczy silnik czasowy `supla-device` z czasów ustawionych w SUPLA Cloud, a zamiast GPIO idą do łącznika polecenia `UP ON` / `DOWN OFF` itd. z blokadą wzajemną. Logika silnika działa w głównym wątku (`iterateAlways`), nie w wątku zegara; pozycja i czasy są zapisywane we własnym pliku w katalogu stanu. Opis tematów: [Tematy MQTT](tematy-mqtt.md#roleta-na-dwóch-przekaźnikach). Sprawdzone kompilacją i uruchomieniem z lokalnym brokerem (bez serwera SUPLA, czasy wczytane z pliku stanu), bez prawdziwego urządzenia.
