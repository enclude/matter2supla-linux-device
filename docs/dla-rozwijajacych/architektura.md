# Architektura

Jak zbudowana jest bramka, dla osób czytających albo zmieniających kod. Własnym kodem projektu jest łącznik w `bridge/` (Python 3.11 lub nowszy, asyncio) oraz rozszerzenia `supla-device` w `supla-device/extensions/`. Reszta to gotowe projekty uruchamiane w kontenerach.

## Usługi

```mermaid
flowchart LR
  D["Urządzenia Matter"] -- "Thread" --> R["radio ot_rcp (USB)"]
  R --> O["otbr<br/>border router"]
  O --> MS["matter-server<br/>kontroler Matter"]
  MS -- "WebSocket" --> B["bridge<br/>łącznik + panel WWW"]
  B -- "MQTT" --> Q["mqtt<br/>Mosquitto"]
  Q -- "MQTT" --> S["supla<br/>supla-device"]
  S --> C["SUPLA Cloud"]
  Z["Urządzenia Zigbee"] -. "802.15.4" .-> ZR["radio Zigbee (USB):<br/>dongle Z-Stack albo<br/>ESP ot_rcp + Ziggurat"]
  ZR -.-> B
  D -. "Thread" .-> PB["pudełko radiowe<br/>(ESP32, Wi-Fi)"]
  PB -. "LAN: trasa IPv6,<br/>API HTTP, mDNS" .-> MS
  PB -.-> B
```

Wszystkie usługi pracują w sieci hosta. Zigbee jest opcjonalnym dodatkiem (linie przerywane): kontrolerem sieci Zigbee jest sam łącznik (biblioteka `zha` na `zigpy`), bez osobnej usługi w rodzaju Zigbee2MQTT. Wariant z płytką ESP dokłada dwie usługi pomocnicze: `zigbee-serial` (port płytki jako gniazdo TCP, `m2s-bridge serial-tcp`) i `ziggurat` (stos radiowy Zigbee nad radiem 802.15.4, bez własnego stanu) - [Zigbee](../instrukcja/zigbee.md). Radiem Thread może być zamiast dongla i `otbr` [pudełko radiowe](../pierwsze-kroki/pudelko-radiowe.md) w sieci (też linie przerywane): router graniczny Thread na ESP32 z Wi-Fi. Kontener `otbr` jest wtedy wyłączony - jest w profilu compose `usb-thread` (`COMPOSE_PROFILES` w `.env`; skrypty `host/` dopisują brakującą linię przy aktualizacji, rozpoznając dongle po kontenerze `otbr`, `/dev/thread-rcp` albo danych w `data/otbr`). Kontroler Matter dociera do urządzeń przez trasę IPv6 ogłaszaną przez pudełko, a łącznik rozmawia z pudełkiem jego API HTTP (kontrakt: [`radio-firmware/README.md`](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#kontrakt-dla-łącznika-api-w-wersji-1)). Rola każdej usługi, porty i pliki: [Jak działa bramka](../informacje/jak-to-dziala.md). Format tematów MQTT między łącznikiem a `supla-device`: [Tematy MQTT](tematy-mqtt.md).

## Moduły łącznika (`bridge/src/m2s_bridge/`)

| Plik | Rola |
| --- | --- |
| `cli.py` | wiersz poleceń ([Polecenia CLI](../informacje/cli.md)) |
| `config.py` | wczytywanie, walidacja i zapis `devices.yaml`; urządzenia Zigbee mają `transport: zigbee` i `ieee`, a w pamięci klucz `2^64 + adres IEEE` (nie koliduje z numerami węzłów Matter) |
| `core.py` | logika urządzenia ⇄ MQTT, niezależna od transportu: jeden słownik węzłów w postaci Matter (`endpoint/klaster/atrybut`), komendy wysyłane przez źródło węzła (`sender_of`: klient Matter albo usługa Zigbee); grupy z członkami Zigbee wysyłają im jedną ramkę natywnej grupy |
| `matter_client.py` | cienki klient WebSocket kontrolera |
| `manager.py` | lista urządzeń, automatyczne kanały, parowanie, dane dla panelu |
| `runner.py` | połączenia z brokerem i kontrolerem, ponawianie |
| `supla_config.py` | generator `supla-device.yaml` i blokada kanałów (`channels.lock.json`: typy, numery usunięte, przyjęte przez serwer) |
| `supla_status.py` | stan rejestracji i raport konfliktu kanałów od rozszerzenia `m2s_device` (`config/supla/supla-status.json`, `conflict-report.json`); ocena, który kanał usunięto w SUPLA Cloud ([Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów)) |
| `topics.py` | nazwy tematów MQTT |
| `web.py`, `web_ui.html`, `web_login.html` | panel WWW |
| `sensor.py` | czujniki: rozpoznanie typu (zalanie, temperatura i wilgotność, CO2, PM2.5, ruch, otwarcie, bateria) i stan dla kanałów `...Parsed` |
| `wifi.py` | sieć Wi-Fi dla urządzeń Matter na Wi-Fi: zapis w `config/wifi.json` i przekazanie kontrolerowi |
| `logs.py` | dzienniki dla zakładki „Logi”: łącznik z pamięci, kontroler z pliku, wycinanie sekretów |
| `qr.py` | odczyt kodu `MT:…` ze zdjęcia (zxing-cpp + Pillow) |
| `diagnostics.py` | zrzut diagnostyczny węzła |
| `light.py` | przeliczenia dla świateł: poziom i miredy Matter ↔ skala SUPLA 0-100 |
| `meter.py` | licznik energii: wykrywanie pomiarów i przeliczenia jednostek |
| `cover.py` | rolety (WindowCovering): rozpoznanie endpointu, pozycja, kierunek, kalibracja, format tematów |
| `relay_cover.py` | roleta na dwóch przekaźnikach: format tematów (stan przekaźników, komendy, polecenia z panelu, raport pozycji), wybór endpointów |
| `virtual.py` | kanały wirtualne: rodzaje, stan i jego zapis w `config/virtual-state.json`, format tematów |
| `replace.py` | dopasowanie funkcji nowego urządzenia do kanałów starego (zamiana urządzenia pod kanałem) |
| `identity.py` | odcisk certyfikatu urządzenia (DAC) i jego zapis w `config/fingerprints.json` - rozpoznanie po ponownym parowaniu |
| `version.py` | wersja wbudowana w obraz i sprawdzanie najnowszego wydania na GitHubie |
| `energy.py` | historia liczników energii w SQLite (`data/bridge/energy.db`): próbki co 10 s zbierane w pamięci, zapis paczką co 15 minut, kubełki minutowe (10 dni), godzinowe (2 lata) i dzienne (bez limitu), obsługa resetu licznika i przerw, dane wykresów dla panelu, kopia bazy (`energy-backup`) |
| `zigbee.py` | sieć Zigbee na `zha.Gateway` (bez Home Assistanta): start w tle z ponawianiem, kreator (nowa sieć albo przejęcie z `coordinator_backup.json`), zdarzenia urządzeń, zrzuty dla core.py, komendy i zapis atrybutów, natywne grupy, parowanie, usuwanie, skan zakłóceń, zmiana kanału, skan topologii, kopia sieci; importuje `zha` dopiero przy starcie (dodatek `zigbee` w `pyproject.toml`) |
| `zigbee_model.py` | część Zigbee bez bibliotek radia: ustawienia z `M2S_ZIGBEE_*`, przekład klastrów ZCL na atrybuty Matter (IAS Zone, Metering, ElectricalMeasurement, PowerConfiguration, Basic), komendy i zapis ZCL, zrzut diagnostyczny, mapa sieci z tablic sąsiadów (LQI), kontrola pliku kopii, nazwy z plików Zigbee2MQTT |
| `serial_tcp.py` | port szeregowy radia jako gniazdo TCP dla serwera Ziggurat (otwarcie bez resetu płytek z CH340/CH343) |
| `radios.py` | pudełka radiowe: wykrywanie mDNS (`_m2s-radio._tcp`, a do informacji `_meshcop._udp` innych routerów granicznych) przez python-zeroconf, klient API pudełka (osobne połączenie na zapytanie, ponawianie `busy`), przejęcie z tokenem w `config/radios.json` (0600, zapis atomowy, token wycinany z dziennika), okresowy odczyt stanu i diagnostyki, zdarzenia „zniknęło / odrzuca token / zresetowane” (lista `listeners`, z niej korzysta `notify.py`), przełączanie radia Thread (nowa sieć, sieć pudełka, przeniesienie z `otbr` przez jego REST, z kopii) w tle, kontrola obrazu OTA; rodzaje inne niż `thread-br` są pokazywane jako nieobsługiwane |
| `host_net.py` | trasa serwera do sieci Thread za pudełkiem: odczyt `/proc/net/ipv6_route` i `/proc/sys/net/ipv6/conf/<if>/*` (łącznik pracuje w sieci hosta), ocena trasy do prefiksu OMR i poprawka dla NetworkManagera, systemd-networkd albo samego jądra |
| `actions.py` | wspólny wykonawca akcji pilotów i reguł: akcje dozwolone dla rodzaju kanału, jasność i biel z pamięcią 3 s (jak ESP), łączenie szybkich poleceń do jednego urządzenia, katalog kanałów dla panelu, dziennik „Ostatnie zdarzenia” |
| `remotes.py` | piloty: zdarzenia `node_event` klastra Switch (0x003B) z kontrolera i `zha_event` z `zigbee.py` przekładane na gesty (automat przycisku i pokrętła jak `m2s_remote.cpp`, powtarzanie przytrzymania), ochrona przed powtórką starych zdarzeń (numer zdarzenia, znacznik czasu urządzenia), przypisania w `config/remotes.json` |
| `rules.py` | reguły czujników (warunek, okno, wyłączenie po czasie, ponawianie, wykrywanie pętli, limit uruchomień) i progowe (automat progu z histerezą jak `m2s_level.cpp`), zapis w `config/rules.json`; logika z wstrzykiwanym zegarem, wywoływana przy każdej zmianie stanu (`core.change_listeners`) i co 0,1 s z `runner.py` |
| `window.py` | okna godzinowe (logika `m2s_window.h`): dni rozpoczęcia, przez północ, cała doba, strefa czasowa hosta i wskazanie zegara (zmiana czasu bez przesunięć) |
| `notify.py` | powiadomienia Pushover (aiohttp): zdarzenia bramki (dostępność, bateria, nowa wersja, zalanie, pudełka radiowe, błąd SUPLA, start), reguły powiadomień, godziny ciszy, limity i ponawianie jak `m2s_notify.cpp`; klucze w `config/pushover.json` (0600, wycinane z dziennika), ustawienia w `config/notify.json` |
| `device_updates.py` | aktualizacje firmware urządzeń Matter przez dostawcę OTA kontrolera (`check_node_update`, `update_node`): maszyna stanów jednej aktualizacji z postępem z atrybutów `0/42/2` i `0/42/3`, limity czasu, restart kontrolera, stan w `config/device-updates.json`, codzienne sprawdzanie tylko z informacją; interfejs `UpdateBackend` na drugie źródło (Zigbee) |
| `maintenance.py` | odtworzenie kopii i stan początkowy z panelu: kontrola archiwum bez rozpakowania, zlecenia dla hosta w `config/maintenance-request` (wykonuje je `host/maintenance.sh`), wynik z `config/maintenance-result.json`, kanały jako wolne po resecie (`factory-channels`) |
| `supla_identity.py` | ochrona tożsamości SUPLA - strona panelu: stan z `config/supla/identity-status.json` (zapisuje go `supla-device/entrypoint.sh`), ostrzeżenie o wstrzymanym starcie, zgoda na nową tożsamość (`config/supla/new-identity`) |
| `esp_import.py` | import kopii bramki ESP (`.m2s`, polecenie `import-esp`): kontrola pliku jak `m2s_backup.cpp`, rekordy NVS (układy jak edytor `file.js`), tożsamość kontrolera Matter z `CHIP_KVS` do `chip.json` (nazwy kluczy odtwarzane ze skrótów SHA-1, minimalny dekoder TLV, skrócony identyfikator fabric HKDF), dataset Thread, GUID/AUTHKEY, kanały z kontrolą typów SUPLA, grupy, piloty, reguły, powiadomienia, stany; plan jako czyste funkcje, zapis wszystko albo nic |
| `thread_map.py` | mapa sieci Thread: model węzłów i łączy (niezależny od rodzaju sieci, z myślą o Zigbee) z atrybutów ThreadNetworkDiagnostics (`0/53/1` rola, `0/53/7` sąsiedzi, `0/53/8` trasy, `0/53/13` lider, `0/53/64` RLOC16) i GeneralDiagnostics (`0/51/0` - własny adres rozszerzony); odczyt na żądanie przez `read_attribute`; border router z diagnostyki pudełka radiowego (z jego tablicami sąsiadów i routerów), a bez pudełka opcjonalnie z REST OTBR (`GET /node`) |

## Rozszerzenia supla-device

`supla-device/extensions/` zawiera własne typy kanałów dołączane przy budowie obrazu (`SUPLA_LINUX_EXTENSION_DIRS` w `supla-device/Dockerfile`). `matter_light` dodaje typ `MatterLight` - ściemniacz z regulacją bieli: przekazuje jasność i biel z SUPLA do łącznika i odbiera stan światła. Ten sam plik zawiera typ `MatterRgbLight` - żarówka kolorowa (ściemniacz CCT + RGB) z własnym formatem tematów (opis w [Tematy MQTT](tematy-mqtt.md#światła)). Wersja `supla-device` dla Linuksa ma dla świateł tylko klasę testową bez sterowania, stąd własne rozszerzenie.

`m2s_device` nie dodaje typu kanału: zgłasza flagi usuwania kanałów (gdy w `supla-device.yaml` jest `m2s: {channel_deletion: true}`), zapisuje raport konfliktu kanałów i stan rejestracji do `config/supla/` (ścieżki ze zmiennych `M2S_SUPLA_CONFIG` i `M2S_SUPLA_STATUS_DIR`, ustawianych w `supla-device/entrypoint.sh`). Opis: [Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów).

`matter_meter` dodaje typ `MatterMeter` - standardowy `ElectricityMeterParsed` zgłaszany jako jednofazowy, który przy nieważnych danych (urządzenie niedostępne, stan wygasł) przełącza kanał w offline.

`matter_cover` dodaje typ `MatterCover` - roletę (podklasa `RollerShutterInterface`), której pozycją, ruchem i kalibracją zarządza samo urządzenie Matter: kanał nie ma ustawień czasu przejazdu, kalibracja z SUPLA jest odrzucana, a do łącznika trafiają wyłącznie polecenia z serwera SUPLA (format tematów w [Tematy MQTT](tematy-mqtt.md#roleta-matter)). Sprawdzone kompilacją i uruchomieniem z lokalnym brokerem, bez serwera SUPLA i bez prawdziwej rolety.

`matter_relay_cover` dodaje typ `MatterRelayCover` - roletę na dwóch przekaźnikach Matter (podklasa `RollerShutter`): pozycję liczy silnik czasowy `supla-device` z czasów ustawionych w SUPLA Cloud, a zamiast GPIO idą do łącznika polecenia `UP ON` / `DOWN OFF` itd. z blokadą wzajemną. Logika silnika działa w głównym wątku (`iterateAlways`), nie w wątku zegara; pozycja i czasy są zapisywane we własnym pliku w katalogu stanu. Opis tematów: [Tematy MQTT](tematy-mqtt.md#roleta-na-dwóch-przekaźnikach). Sprawdzone kompilacją i uruchomieniem z lokalnym brokerem (bez serwera SUPLA, czasy wczytane z pliku stanu), bez prawdziwego urządzenia.
