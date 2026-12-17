# Pudełko radiowe Thread (router graniczny z Wi-Fi)

Firmware dla ESP32-C6 i ESP32-C5, które zamienia płytkę w samodzielny **router graniczny Thread** podłączony do sieci domowej przez **Wi-Fi**. Serwer z Matter2Supla nie potrzebuje wtedy żadnego urządzenia USB ani kontenera `otbr`: łącznik znajduje pudełko przez mDNS, a kontroler Matter dociera do urządzeń Thread trasami IPv6, które pudełko ogłasza w sieci lokalnej (Router Advertisement z opcją trasy do prefiksu OMR).

To realizacja punktu 4.1 planu (`docs/plan-esp-import-zigbee.md`). Dongle USB z `ot_rcp` i kontener `otbr` zostają jako tryb zgodności.

## Stan: co uruchomiono, a co tylko napisano

Uruchomione (2026-12-16, ponownie 2026-12-17 po poprawkach API):

- budowa obu celów (`esp32c6`, `esp32c5`) skryptem `build-docker.sh` w obrazie `espressif/idf:release-v5.5` (ESP-IDF v5.5.6 z gałęzi release/v5.5): kompilacja i linkowanie bez ostrzeżeń w naszym kodzie, tabela partycji i rozmiary sprawdzone przez ESP-IDF, scalone obrazy i manifest powstają;
- dodatkowe kompilacje sprawdzające (poza wydaniem): dioda WS2812 + przycisk na ESP32-C6, zwykła dioda na ESP32-C5, wariant dwuukładowy na ESP32-S3 z radiem RCP przez UART;
- testy na komputerze czystego C (`thread-br/test/run-host-tests.sh`, gcc z ASan/UBSan): parser i budowanie ramek Improv (m.in. przykład z opisu protokołu i dekodowanie tak, jak robi to klient `sdk-serial-js`), hex, dzielenie argumentów konsoli, nagłówek `Authorization`, logika przejęcia tokenem (w tym stan przejęcia wstępnego), walidacja pól `POST /api/thread/form` (kanał, nazwa sieci w bajtach UTF-8), kody i linie statusu błędów serwera HTTP - 155 sprawdzeń. Obsługa HTTP i decyzje pod blokadą OpenThread (503 `busy`, `dataset_exists`) są w kodzie zależnym od ESP-IDF i nie mają testów na komputerze.

**Nic nie było uruchomione na układzie.** Niesprawdzone są więc: start firmware, praca Wi-Fi i Thread na jednym radiu, ustawienie Wi-Fi przez Improv i konsolę, mDNS, API HTTP, OTA i wycofanie, dioda, watchdog, przeniesienie sieci z dongla USB, osiągalność urządzeń Thread z kontrolera Matter na Linuksie. Lista kroków pierwszego testu jest na końcu.

## Jeden układ: co mówi Espressif

Firmware używa wbudowanego radia 802.15.4 obok Wi-Fi na tym samym układzie (`CONFIG_OPENTHREAD_RADIO_NATIVE=y`, `CONFIG_ESP_COEX_SW_COEXIST_ENABLE=y`, wywołanie `esp_coex_wifi_i154_enable()` po starcie stosu - jak w przykładzie ESP-IDF). Sprawdzone w źródłach ESP-IDF v5.5:

- README przykładu `examples/openthread/ot_br`: *"In order to run the example on single SoC which supports both Wi-Fi and Thread, the option `CONFIG_ESP_COEX_SW_COEXIST_ENABLE` and option `CONFIG_OPENTHREAD_RADIO_NATIVE` should be enabled. The two options are enabled by default for ESP32-C6 target."* oraz: *"since there is only one RF path in ESP32-C6, which means Wi-Fi and Thread can't receive simultaneously, it has a significant impact on performance. Hence the two SoCs solution is recommended."*
- `docs/en/api-guides/coexist.rst`, tabela Wi-Fi + 802.15.4: Wi-Fi STA (skanowanie, łączenie, połączone) z Thread jako **routerem** = **C1: "supported but the performance is unstable"**; SoftAP z Thread jako routerem = **X: "not supported"**. Uwaga pod tabelą: *"Routers in Thread and Zigbee networks maintain unsynchronized links with their neighbors, requiring continuous signal reception. With only a single RF path, increased Wi-Fi or BLE traffic may lead to higher packet loss rates for Thread and Zigbee communications. To build a Wi-Fi based Thread Border Router or Zigbee Gateway product, we recommend using a dual-SoC solution (e.g., ESP32-S3 + ESP32-H2) with separate antennas."*
- Ten sam dokument: zwykły odbiór 802.15.4 ma najniższy priorytet - Wi-Fi zabiera radio, kiedy go potrzebuje.
- `espressif/esp-thread-br`, `examples/basic_thread_border_router/README_standalone_RCP.md` o ESP32-C5: *"there is only one antenna on the ESP32-C5, and Wi-Fi and thread cannot receive packets at the same time. Using a single chip to handle both Wi-Fi and Thread interfaces is not recommended."* Wi-Fi 5 GHz w ESP32-C5 nic tu nie zmienia - tor radiowy jest jeden.

Wniosek: wariant jednoukładowy jest **eksperymentalny**; o tym, czy wejdzie do wydania, decyduje pomiar (punkt 4.0 planu). Do pomiaru służą liczniki MAC i MLE w `GET /api/thread/diagnostics` (np. `tx_retry`, `tx_direct_max_retry_expiry`, `rx_err_*`, zmiany ról). Wi-Fi zostaje w domyślnym trybie oszczędzania energii (`WIFI_PS_MIN_MODEM`, jak w przykładzie) - przy uśpionym modemie radio jest częściej wolne dla 802.15.4, kosztem opóźnienia multicastu Wi-Fi do najbliższego DTIM.

Wariant dwuukładowy (ESP32-S3 do Wi-Fi + ESP32-C6/H2 z `ot_rcp` przez UART) jest przygotowany w kodzie: przy `CONFIG_OPENTHREAD_RADIO_SPINEL_UART=y` firmware używa RCP na porcie i pinach z menu „Radio RCP na UART” (domyślnie UART1, RX 4, TX 5, 460800 bodów). Kompiluje się dla `esp32s3`; nie jest budowany przez skrypt ani sprawdzany.

## Sprzęt

| Płytka | Flash | PSRAM | Mostek USB-UART | Uwagi |
| --- | --- | --- | --- | --- |
| ESP32-C6 | 4 MB | - | CH343 | cel `esp32c6` |
| ESP32-C5 (ESP32-C5HR8) | 16 MB | 8 MB | CH340 | cel `esp32c5`; używane pierwsze 4 MB, PSRAM nieużywane (niżej) |

- Kabel do portu z mostkiem USB-UART (UART0). Tędy działa konsola i Improv (115200 bodów). Po ustawieniu Wi-Fi pudełko potrzebuje już tylko zasilania.
- Sieć Wi-Fi 2,4 GHz albo 5 GHz (ESP32-C5) z WPA2/WPA3 albo otwarta. Router Wi-Fi musi przepuszczać multicast (mDNS, IPv6 ND) między pudełkiem a serwerem; izolacja klientów („AP isolation”) uniemożliwi pracę.
- Dioda stanu i przycisk są domyślnie wyłączone (`idf.py menuconfig` → „Matter2Supla - pudełko radiowe Thread”): numerów GPIO nie zgadujemy, trzeba je sprawdzić w schemacie konkretnej płytki. Obsługiwana zwykła dioda na GPIO albo jedna dioda WS2812.

## Budowa

Potrzebny tylko Docker:

```bash
./radio-firmware/build-docker.sh /tmp/m2s-radio-out
```

Skrypt uruchamia testy czystego C, potem buduje oba cele w kontenerze (katalogi budowy w `/tmp` kontenera, nic nie trafia do repozytorium). Komponenty `espressif/mdns` i `espressif/led_strip` pobiera przy budowie menedżer komponentów ESP-IDF w przypiętych wersjach. Wersja firmware to wynik `git describe --tags --always --dirty` repozytorium (zmienna `M2S_FW_VERSION`).

Wynik w katalogu wyjściowym:

| Plik | Zawartość |
| --- | --- |
| `m2s-thread-br-esp32c6.bin`, `m2s-thread-br-esp32c5.bin` | scalony obraz do wgrania od adresu 0 (bootloader, tabela partycji, dane OTA, aplikacja) |
| `m2s-thread-br-<układ>-ota.bin` | sama aplikacja - do aktualizacji przez `POST /api/ota` |
| `manifest.json` | manifest ESP Web Tools (z Improv, `new_install_improv_wait_time: 15`, pytanie o kasowanie przy instalacji) |
| `partitions-<układ>.csv`, `size-<układ>.txt` | układ partycji i rozmiary sekcji |
| `version.txt`, `idf-version.txt`, `SHA256SUMS` | wersje i sumy kontrolne |

Układ partycji (ten sam dla obu celów, flash 4 MB):

| Partycja | Adres | Rozmiar | Zawartość |
| --- | --- | --- | --- |
| (bootloader) | 0x0 (C6) / 0x2000 (C5) | do 0x8000 | bootloader z obsługą wycofania OTA |
| (tabela partycji) | 0x8000 | 0x1000 | |
| `nvs` | 0x9000 | 64 KB | Wi-Fi, skrót tokenu, dane OpenThread (dataset, ramki liczników) |
| `otadata` | 0x19000 | 8 KB | która partycja aplikacji startuje |
| `phy_init` | 0x1b000 | 4 KB | |
| `ota_0` | 0x20000 | 1920 KB | aplikacja |
| `ota_1` | 0x200000 | 1920 KB | aplikacja (druga kopia na OTA) |

Rozmiary z budowy 2026-12-17:

| | ESP32-C6 | ESP32-C5 |
| --- | --- | --- |
| aplikacja (`-ota.bin`) | 1 533 184 B (22% wolnego w partycji) | 1 583 248 B (19% wolnego) |
| scalony obraz | 1 664 256 B | 1 714 320 B |
| bootloader | 0x56c0 B (32% wolnego) | 0x5680 B (10% wolnego - na C5 bootloader stoi pod 0x2000) |
| statycznie zajęta wewnętrzna RAM | 44% DIRAM (ok. 245 KB zostaje na stertę) | 60% HP SRAM (ok. 126 KB na stertę) |

4 MB flash wystarcza na dwie kopie aplikacji. Skrypt budowy przerywa pracę, jeśli statyczne zajęcie wewnętrznej RAM przekroczy 75%. Ile sterty zostaje po starcie Wi-Fi i Thread, pokaże dopiero `heap.min_free` na sprzęcie - na ESP32-C5 zapas jest wyraźnie mniejszy.

PSRAM na ESP32-C5 jest celowo wyłączone: z `CONFIG_SPIRAM` OpenThread domyślnie zwiększa liczbę buforów wiadomości do 1024 i (bez dodatkowej opcji przenoszącej je do PSRAM) umieszcza je w wewnętrznej SRAM - zajęte było 99%. Firmware bez PSRAM działa też na płytkach C5 bez pamięci zewnętrznej.

## Wgranie

- **Przez przeglądarkę (ESP Web Tools):** opublikować zawartość katalogu wyjściowego tak jak firmware `ot_rcp` w `webflasher/` i wskazać `manifest.json`. Po wgraniu ESP Web Tools sam zapyta przez Improv o sieć Wi-Fi. Przy pierwszej instalacji warto zgodzić się na kasowanie (czyści stare dane, np. po `ot_rcp`); przy aktualizacji kasowanie usuwa Wi-Fi, token i sieć Thread. Strona `webflasher/` nie była jeszcze zmieniana.
- **esptool** (wersja 5 lub nowsza), w katalogu z obrazami:

  ```bash
  esptool --chip esp32c6 --port <PORT> erase-flash        # tylko przy pierwszej instalacji
  esptool --chip esp32c6 --port <PORT> --baud 460800 write-flash 0x0 m2s-thread-br-esp32c6.bin
  ```

  Dla ESP32-C5 `--chip esp32c5` i obraz `m2s-thread-br-esp32c5.bin` - też od adresu 0 (scalony obraz zawiera bootloader pod właściwym adresem).

## Ustawienie Wi-Fi

Bez serwera i bez aplikacji:

1. **Improv przez port szeregowy** - ESP Web Tools po wgraniu pokazuje listę sieci (pudełko skanuje) i pyta o hasło. Pudełko próbuje się połączyć (do 25 s); dane trafiają do NVS **dopiero po udanym połączeniu**, w przeciwnym razie zostają poprzednie. Po sukcesie Improv zwraca adres `http://<adres-IPv4>/` (prosta strona stanu).
2. **Konsola** (dowolny terminal szeregowy, 115200 bodów; pudełko nie odsyła znaków - włącz lokalne echo): `wifi "nazwa sieci" "hasło"`. Cudzysłowy są potrzebne przy spacjach; `\"` i `\\` wewnątrz cudzysłowu.

Hasło nie jest wypisywane ani w dzienniku, ani w echu polecenia; biblioteka Wi-Fi ma obniżony poziom dziennika, żeby nie wypisywała też nazwy sieci. Punkt dostępowy z portalem konfiguracyjnym (SoftAP) celowo pominięto: według tabeli koegzystencji Espressifa SoftAP razem z routerem Thread jest „not supported”.

Po utracie Wi-Fi pudełko ponawia połączenie co 1, 2, 4 ... 60 s. Sieć Thread działa dalej (urządzenia Thread rozmawiają między sobą), tylko serwer ich wtedy nie widzi.

## Kontrakt dla łącznika (API w wersji 1)

Wszystko poniżej jest stabilne w ramach `api=1`. Zmiany niezgodne wstecz podniosą numer `api`.

### mDNS

- Nazwa hosta: `m2s-radio-<6 cyfr hex>.local` (ostatnie 3 bajty adresu MAC).
- Usługa: **`_m2s-radio._tcp`**, nazwa instancji `Matter2Supla Radio <6 cyfr hex>`, port z rekordu SRV (domyślnie 80).
- Rekordy TXT:

| Klucz | Wartość | Uwagi |
| --- | --- | --- |
| `txtvers` | `1` | wersja układu TXT |
| `kind` | `thread-br` | rodzaj pudełka (w przyszłości np. `zigbee-coordinator`) |
| `fw` | wersja firmware, np. `v0.6.0-12-gabc1234` | z `git describe` |
| `chip` | `esp32c6` / `esp32c5` | |
| `id` | 12 cyfr hex (małe litery) bazowego adresu MAC | stały identyfikator pudełka - po nim (a nie po IP) łącznik zapamiętuje pudełko |
| `api` | `1` | wersja API HTTP |
| `port` | `80` | port API (to samo co w SRV) |
| `claimed` | `0` / `1` | `1` = pudełko ma właściciela **albo trwa przejęcie wstępne** (patrz „Przejęcie”) |
| `role` | `disabled` / `detached` / `child` / `router` / `leader`; `unknown` tylko przez pierwsze sekundy po starcie | rola w sieci Thread |
| `net` | nazwa sieci Thread | tylko gdy pudełko ma dataset |
| `xp` | rozszerzony PAN ID, 16 cyfr hex | tylko gdy pudełko ma dataset |
| `ch` | kanał Thread (11-26) | tylko gdy pudełko ma dataset |

TXT odświeża się co 5 s, jeśli coś się zmieniło. Gdy stos OpenThread jest chwilowo zajęty (nie oddał blokady w 3 s), TXT **zostaje bez zmian** - przejściowa niedostępność stosu nigdy nie usuwa `net`/`xp`/`ch` ani nie zmienia roli na `unknown`. Brak `net`/`xp`/`ch` oznacza więc naprawdę brak datasetu (albo pierwsze sekundy po starcie, gdy `role=unknown`). Gdy pudełko jest w sieci Thread, stos OpenThread ogłasza też standardowe **`_meshcop._udp`** (ta sama nazwa instancji) - z niego korzysta m.in. diagnostyka sieci Thread w `matterjs-server`. Ogłoszenia urządzeń Thread (SRP) pudełko powinno przekazywać do mDNS w sieci lokalnej (serwer SRP i proxy reklam w bibliotece routera granicznego ESP-IDF - wynika z jej konfiguracji i symboli, niesprawdzone), tak żeby kontroler Matter znajdował urządzenia jak przy `otbr`.

### HTTP

Zwykły HTTP na porcie z TXT. Wszystkie odpowiedzi poza `GET /` to JSON (`Content-Type: application/json`, `Cache-Control: no-store`), błędy jako `{"error": "<kod>"}` - także błędy zgłaszane przez sam serwer HTTP (niżej). Token w nagłówku `Authorization: Bearer <token>`; token = 64 małe cyfry hex. `Content-Type` zapytań nie jest sprawdzany: treść `PUT`/`POST` z JSON-em jest zawsze czytana jako JSON, a treść `POST /api/ota` jako obraz - zalecane nagłówki podano w tabeli.

| Metoda i ścieżka | Token | Treść zapytania | Odpowiedź |
| --- | --- | --- | --- |
| `GET /api/status` | nie | - | 200, stan (niżej); 503 `busy` |
| `GET /api/claim` | opcjonalnie | - | 200 `{"claimed": bool, "claim_pending": bool, "claim_window_s": int, "token_valid": bool \| null}` - `null`, gdy nie podano tokenu |
| `POST /api/claim` | nie | - (pusta) | 200 `{"token": "<64 hex>", "confirm_within_s": 60}`; 409 `already_claimed`; 409 `claim_pending`; 403 `claim_window_closed` |
| `GET /api/thread/dataset` | tak | - | 200 `{"active_tlvs": "<hex>"}`; 404 `no_dataset`; 503 `busy` |
| `PUT /api/thread/dataset` | tak | `{"active_tlvs": "<hex>"}`, najwyżej 1023 B | 200 `{"changed": bool, "role": "<rola>"}`; 400 `invalid_json` / `invalid_hex` / `invalid_tlvs` / `incomplete_dataset` / `receive_failed`; 413 `body_too_large`; 503 `busy`; 500 `ot_error` |
| `POST /api/thread/form` | tak | pusta albo obiekt JSON (niżej), najwyżej 1023 B | 200 `{"active_tlvs": "<hex>", "role": "<rola>"}`; 409 `dataset_exists`; 400 `invalid_json` / `invalid_channel` / `invalid_network_name` / `invalid_replace` / `receive_failed`; 413 `body_too_large`; 503 `busy`; 500 `ot_error` |
| `GET /api/thread/diagnostics` | tak | - | 200, diagnostyka (niżej); 503 `busy` |
| `POST /api/ota` | tak | surowy plik `m2s-thread-br-<układ>-ota.bin` (zalecany `Content-Type: application/octet-stream`, niesprawdzany), wymagany `Content-Length` | 200 `{"version": "<nowa>", "rebooting": true}` i restart po ok. 1,5 s; 400 `image_too_small` / `image_too_large` / `not_an_app_image` / `wrong_chip` / `wrong_project` / `image_invalid` / `receive_failed` / `write_failed` / `no_ota_partition` / `no_memory` / `ota_begin_failed` / `ota_end_failed` / `set_boot_failed` |
| `POST /api/reboot` | tak | - | 200 `{"rebooting": true}` |
| `GET /` | nie | - | prosta strona HTML ze stanem (dla ludzi) |

Wspólne błędy ścieżek z tokenem: **401** `unauthorized` (brak albo zły token; nagłówek `WWW-Authenticate: Bearer`), **403** `unclaimed` - tylko gdy pudełko nie ma właściciela **ani przejęcia wstępnego**. W czasie przejęcia wstępnego (60 s po `POST /api/claim`) pudełko ma już „prawie właściciela”: zły albo brakujący token dostaje 401 `unauthorized`, nie 403. 503 `busy` - stos OpenThread nie oddał blokady w 3 s (ponowić po chwili); dotyczy też `GET /api/status`, który **nigdy nie zgłasza `has_dataset: false` tylko dlatego, że stos był zajęty**.

Błędy zgłaszane przez sam serwer HTTP, zanim zapytanie dotrze do obsługi: 404 `not_found` (nieznana ścieżka), 405 `method_not_allowed` (znana ścieżka, inna metoda, np. `GET /api/thread/form`), a także 400 `bad_request`, 408 `request_timeout`, 411 `length_required`, 414 `uri_too_long`, 431 `header_too_large` (nagłówki ponad 1024 B), 500 `internal`, 501 `not_implemented`, 505 `http_version_not_supported`. Po 404 i 405 połączenie zostaje otwarte, po pozostałych serwer je zamyka.

`POST /api/thread/form` - pola treści (wszystkie opcjonalne; pusta treść = same wartości domyślne):

| Pole | Dozwolone | Brak albo `null` | Inaczej |
| --- | --- | --- | --- |
| `channel` | liczba całkowita 11-26 | kanał wybiera stos | 400 `invalid_channel` (także `"15"` jako tekst, `15.5`, `0`) |
| `network_name` | tekst 1-16 **bajtów** UTF-8 (np. 16 liter ASCII albo 8 liter „ż”) | `OpenThread-xxxx` | 400 `invalid_network_name` (także pusty tekst albo liczba) |
| `replace` | `true` / `false` | `false` | 400 `invalid_replace` |

Pudełko z datasetem bez `"replace": true` odpowiada 409 `dataset_exists`. Sprawdzenie, czy dataset jest, i jego podmiana zachodzą pod tą samą blokadą stosu OpenThread - zajęty stos daje 503 `busy`, nigdy nadpisanie istniejącej sieci. `role` w odpowiedziach `form` i `PUT` to rola tuż po (re)starcie Thread, zwykle jeszcze `detached` - na `leader`/`router`/`child` trzeba poczekać, odpytując `GET /api/status`.

`active_tlvs` to dataset w postaci TLV zapisany szesnastkowo - **ten sam format co `ot-ctl dataset active -x`** i to, co łącznik przekazuje kontrolerowi (`set_thread_dataset`). `PUT` przyjmuje tylko pełny dataset (klucz sieci, kanał, PAN ID, rozszerzony PAN ID, prefiks mesh-local, znacznik czasu); ten sam dataset co obecny daje `changed: false` i tylko upewnia się, że Thread działa. Inny dataset: Thread jest zatrzymywany, dataset podmieniany, Thread uruchamiany ponownie. `POST /api/thread/form` tworzy losowy dataset (OpenThread `otDatasetCreateNewNetwork`: losowy klucz, PAN ID, rozszerzony PAN ID, prefiks mesh-local; nazwa domyślnie `OpenThread-xxxx`, kanał wybrany przez stos, jeśli nie podano).

`GET /api/status` (przykład wartości):

```json
{
  "api": 1, "kind": "thread-br", "fw": "v0.6.0-12-gabc1234", "chip": "esp32c6",
  "id": "a1b2c3d4e5f6", "hostname": "m2s-radio-d4e5f6", "uptime_s": 3600,
  "reset_reason": "poweron", "claimed": true, "claim_pending": false, "claim_window_s": 0,
  "wifi": {"configured": true, "connected": true, "rssi": -58, "ip": "<adres IPv4>"},
  "thread": {"role": "leader", "has_dataset": true, "br_started": true, "channel": 15, "panid": 4660,
             "ext_panid": "1122334455667788", "network_name": "OpenThread-1234", "rloc16": 1024,
             "partition_id": 123456789, "leader_router_id": 1, "neighbors": 3, "children": 2,
             "routers": 2, "omr_prefix": "fdxx:xxxx:xxxx:1::/64"},
  "heap": {"free": 120000, "min_free": 90000},
  "ota": {"running": "ota_0", "pending_verify": false}
}
```

`channel`, `panid`, `ext_panid`, `network_name` są tylko przy `has_dataset: true`. `omr_prefix` jest **zawsze** obecny - pusty tekst `""`, gdy pudełko nie ogłasza prefiksu OMR (np. przed dołączeniem do sieci). `claimed` jest `true` także w czasie przejęcia wstępnego; wtedy `claim_pending: true` (`claim_pending` dodano w tej wersji `api=1` - starsze kopie firmware go nie mają, brak pola = `false`). `reset_reason`: `poweron`, `external`, `software`, `panic`, `int_wdt`, `task_wdt`, `wdt`, `deepsleep`, `brownout`, `other`. Gdy stos nie oddał blokady w 3 s, zamiast tej odpowiedzi jest 503 `busy`.

`GET /api/thread/diagnostics`:

```json
{
  "self": {"role": "leader", "rloc16": 1024, "ext_addr": "<16 hex>", "partition_id": 1, "leader_router_id": 1,
           "router_id": 1, "channel": 15},
  "neighbors": [{"ext_addr": "<16 hex>", "rloc16": 2048, "is_child": false, "rx_on_when_idle": true,
                 "full_thread_device": true, "avg_rssi": -60, "last_rssi": -61, "link_quality_in": 3,
                 "link_margin": 40, "age_s": 5, "frame_error_rate": 0, "message_error_rate": 0, "version": 5}],
  "children": [{"ext_addr": "<16 hex>", "rloc16": 1025, "child_id": 1, "timeout_s": 240, "age_s": 10,
                "rx_on_when_idle": false, "full_thread_device": false, "avg_rssi": -70, "last_rssi": -71,
                "link_quality_in": 2, "supervision_interval_s": 0, "queued_messages": 0, "version": 5}],
  "routers": [{"router_id": 2, "rloc16": 2048, "ext_addr": "<16 hex>", "next_hop": 2, "path_cost": 1,
               "link_quality_in": 3, "link_quality_out": 3, "age_s": 5, "link_established": true}],
  "mac_counters": {"tx_total": 0, "tx_unicast": 0, "tx_broadcast": 0, "tx_ack_requested": 0, "tx_acked": 0,
                   "tx_retry": 0, "tx_direct_max_retry_expiry": 0, "tx_indirect_max_retry_expiry": 0,
                   "tx_err_cca": 0, "tx_err_abort": 0, "tx_err_busy_channel": 0, "rx_total": 0,
                   "rx_unicast": 0, "rx_broadcast": 0, "rx_duplicated": 0, "rx_err_no_frame": 0,
                   "rx_err_unknown_neighbor": 0, "rx_err_invalid_src_addr": 0, "rx_err_sec": 0,
                   "rx_err_fcs": 0, "rx_err_other": 0},
  "mle_counters": {"detached_role": 0, "child_role": 0, "router_role": 0, "leader_role": 1,
                   "attach_attempts": 0, "partition_id_changes": 0, "parent_changes": 0},
  "uptime_s": 3600
}
```

`ext_addr` sąsiadów i dzieci to adresy rozszerzone 802.15.4 - łącznik dopasuje je do węzłów Matter przez ich diagnostykę Thread (klaster ThreadNetworkDiagnostics), co wystarczy do przyszłej mapy sieci. Liczniki są narastające od startu pudełka.

### Przejęcie (claim) i token

Dataset zawiera klucz sieci Thread, więc odczyt i zapis datasetu (oraz OTA, restart, diagnostyka) wymagają tokenu. Przejęcie nie wymaga przepisywania niczego ręcznie:

1. Pudełko bez właściciela otwiera **okno przejęcia na 15 minut od startu** (`claim_window_s` w `GET /api/status` i `GET /api/claim`; `claimed=0` w TXT). Okno otwiera też polecenie `unclaim` w konsoli albo przytrzymanie przycisku (jeśli włączony).
2. Łącznik wysyła `POST /api/claim` i dostaje token. To **przejęcie wstępne** - trzymane tylko w RAM.
3. Łącznik w ciągu 60 s wykonuje dowolne zapytanie z tokenem (zalecane `GET /api/claim` i sprawdzenie `token_valid: true`). Pierwsze takie zapytanie zatwierdza przejęcie: skrót SHA-256 tokenu trafia do NVS, okno się zamyka.
4. Jeśli łącznik nie potwierdzi (zgubiona odpowiedź, restart), przejęcie wstępne wygasa po 60 s i można je powtórzyć, dopóki okno jest otwarte. W czasie przejęcia wstępnego: `claimed` jest `true` (w TXT `claimed=1`), `claim_pending` jest `true`, inne `POST /api/claim` dostają 409 `claim_pending`, a zapytania ze złym tokenem 401 `unauthorized` (nie 403 `unclaimed`). Łącznik, który dostał 401 przy `claimed: true` i `claim_pending: true`, nie powinien uznawać tokenu za odrzucony na stałe - po 60 s przejęcie cudze wygasa albo zostaje zatwierdzone (wtedy `claim_pending: false`).
5. Token jest ważny do `unclaim`, `factory-reset` albo wgrania z kasowaniem pamięci. Restart i OTA go nie usuwają. Łącznik powinien trzymać token w swojej kopii zapasowej - bez niego odzyskanie dostępu wymaga fizycznego dostępu do pudełka (`unclaim`).

Gdy łącznik dostanie 409 `already_claimed` dla pudełka, którego nie zna, powinien pokazać w panelu: „pudełko ma innego właściciela - podłącz je do komputera i wpisz `unclaim` w konsoli”.

Przeniesienie sieci z dongla USB **bez ponownego parowania urządzeń**: przejąć pudełko, `PUT /api/thread/dataset` z datasetem z `otbr` (`data/otbr/dataset-active.txt` albo `ot-ctl dataset active -x`), poczekać na rolę `child`/`router`/`leader`, zatrzymać `otbr`. Pudełko z tym samym datasetem dołącza do istniejącej sieci jako kolejny router (dwa routery graniczne w jednej sieci Thread to normalna sytuacja), a po zatrzymaniu `otbr` przejmuje jego rolę. Nowa sieć: `POST /api/thread/form`, a zwrócony dataset przekazać kontrolerowi.

### Model zagrożeń

- **Transport to zwykły HTTP w sieci lokalnej.** Ktoś, kto podsłuchuje ruch w LAN (np. zna hasło Wi-Fi i przechwyci ruch, albo ma dostęp do portu przełącznika z kopią ruchu), zobaczy token i dataset przy każdym zapytaniu, które je przenosi. Szyfrowania (HTTPS) nie ma - na ESP32 wymagałoby certyfikatu i zarządzania nim, a nie chroniłoby przed kimś, kto już przejął LAN. Zakładamy, że sieć domowa jest zaufana w zakresie podsłuchu.
- **Ktoś w LAN bez tokenu** może: czytać `GET /api/status` i TXT (nazwa sieci Thread, rozszerzony PAN ID, kanał, rola - te dane i tak rozgłasza `_meshcop._udp` i sama sieć Thread), wysyłać zapytania (atak na dostępność: zalewanie serwera HTTP z 4 gniazdami). **Nie może**: odczytać klucza sieci Thread, zmienić datasetu, utworzyć nowej sieci, wgrać firmware, zrestartować pudełka.
- **Wyścig o przejęcie:** przez 15 minut po starcie pudełka bez właściciela (albo po `unclaim`) każdy w LAN może je przejąć jako pierwszy. Skutek jest widoczny (łącznik dostaje `already_claimed` / `claim_pending` i to zgłasza), a świeże pudełko nie ma jeszcze datasetu, więc napastnik nie dostaje klucza istniejącej sieci. Ryzykowny jest scenariusz „pudełko z datasetem po `unclaim`” - wtedy `unclaim` robić, gdy łącznik jest gotowy do natychmiastowego przejęcia. Okno można skrócić albo wyłączyć (`CONFIG_M2S_CLAIM_WINDOW_MIN=0`: tylko `unclaim` z konsoli otwiera okno).
- **Fizyczny dostęp do pudełka = pełny dostęp:** konsola szeregowa ma `unclaim`, `factory-reset` i polecenia OpenThread (`ot networkkey`, `ot dataset active -x` wypisują klucz). Flash nie jest szyfrowany; NVS zawiera hasło Wi-Fi i dataset w postaci jawnej.
- Token jest losowy (256 bitów z generatora sprzętowego `esp_fill_random`), w NVS jest tylko jego skrót SHA-256, porównanie skrótów w stałym czasie.
- OTA sprawdza nagłówek obrazu (układ, nazwa projektu) i poprawność obrazu (`esp_ota_end`), ale **nie** podpis - kto ma token, może wgrać dowolny firmware tego projektu. Bootloader wraca do poprzedniej wersji, jeśli nowa nie połączy się z Wi-Fi i nie uruchomi API w 10 minut.

## Konsola szeregowa

115200 bodów, linia zakończona Enter (pudełko nie odsyła znaków; terminal z lokalnym echem). Polecenia:

| Polecenie | Działanie |
| --- | --- |
| `help` | lista poleceń |
| `status` | wersja, id, Wi-Fi, Thread, właściciel, okno przejęcia |
| `wifi "nazwa" ["hasło"]` | ustawia Wi-Fi (zapis po udanym połączeniu) |
| `wifi-forget` | usuwa dane Wi-Fi |
| `unclaim` | usuwa właściciela (token) i otwiera okno przejęcia |
| `claim-window` | ponownie otwiera okno (gdy pudełko nie ma właściciela, a okno minęło) |
| `reboot` | restart |
| `factory-reset yes` | kasuje partycję NVS (Wi-Fi, token, sieć Thread) i restartuje |
| `ot <polecenie>` | polecenie OpenThread CLI, np. `ot state`, `ot dataset active`, `ot router table` |

Ten sam port obsługuje ramki Improv - rozpoznawane po nagłówku `IMPROV`, więc nie przeszkadzają konsoli.

## Nadzór

- Watchdog zadań z restartem (`CONFIG_ESP_TASK_WDT_PANIC`, 20 s); zadanie nadzoru jest pod watchdogiem.
- Co 5 s sprawdzenie, czy zadanie OpenThread oddaje blokadę; dwa kolejne braki (po 8 s) = restart.
- Wi-Fi: ponawianie połączenia z odstępem do 60 s; Thread nie zależy od Wi-Fi.
- Dioda (jeśli włączona): szybkie miganie / czerwony - brak danych Wi-Fi; wolne miganie / żółty - łączenie z Wi-Fi; podwójne mignięcie / niebieski - Wi-Fi działa, pudełko poza siecią Thread; świeci / zielony - wszystko działa.
- Po OTA: potwierdzenie nowej wersji, gdy działa Wi-Fi i API; brak potwierdzenia w 10 min = powrót do poprzedniej.

## Pośrednik Bluetooth do parowania - ocena (nie zaimplementowano)

`matterjs-server` z `BLE_PROXY=true` udostępnia WebSocket `/ble` obok `/ws` (`docs/ble-proxy-protocol.md` w repozytorium `matter-js/matterjs-server`, wersja protokołu 1): klient łączy się z serwerem, wysyła `hello`, a serwer zleca mu polecenia JSON (`start_scan`, `connect`, `discover_services`, `write_and_subscribe`, `request_mtu` ...) i wymienia dane BTP w ramkach binarnych (`opcode | uchwyt połączenia | dane`). Ping co 15 s, rozłączenie po 45 s ciszy. Protokół nie ma uwierzytelniania („rely on network-level security”).

Ocena dla jednego C6/C5 z Wi-Fi i routerem Thread:

- **Radio:** tabela koegzystencji Espressifa dla 802.15.4 + BLE: Thread jako router + **skanowanie BLE = X („not supported”)**; router + połączenie BLE = Y. Wykrycie urządzenia do parowania wymaga skanowania, więc na czas skanowania (kilka-kilkanaście sekund) trzeba by zatrzymać Thread na pudełku. Urządzenia już w sieci przeżyją krótką przerwę (inne routery, limit czasu dzieci zwykle minuty), ale jeśli pudełko jest jedynym routerem, uśpione czujniki mogą się odłączyć. Dla trójki Wi-Fi + BLE + 802.15.4 Espressif nie podaje tabeli - to obszar nieopisany. Samo połączenie BLE (PASE, przesłanie datasetu) jest wspierane razem z routerem Thread, ale dzieli to samo radio z Wi-Fi.
- **Pamięć:** stos NimBLE w roli centralnej to dodatkowe kilkadziesiąt KB RAM i ok. 150-250 KB flash (szacunek z pamięci, niemierzony); flash wystarcza (20% zapasu w partycji ≈ 380 KB, przy ciasnym zapasie można zmniejszyć inne części), RAM trzeba zmierzyć na sprzęcie (`heap.min_free` w `GET /api/status` po teście).
- **Sieć i bezpieczeństwo:** WebSocket `matterjs-server` (z `/ble`) nasłuchuje dziś tylko na `127.0.0.1` i nie ma uwierzytelniania - wystawienie go do LAN oddaje każdemu w sieci pełną kontrolę nad fabric Matter. Pudełko nie powinno więc łączyć się z `matterjs-server` bezpośrednio; bezpieczniej, żeby łącznik wystawił własny, uwierzytelniony tokenem punkt (np. `ws://<serwer>/radio/ble`) i przekazywał ruch do lokalnego `/ble`.
- **Praca:** klient WebSocket (`esp_websocket_client`), JSON, mapowanie poleceń na GATT NimBLE, przełączanie Thread na czas skanu - szacunkowo 1000-1500 linii i dużo testów na sprzęcie (ESPHome wymaga do tego ESP-IDF 6.0.1).

Wniosek: technicznie możliwe, ale na jednym układzie z ograniczeniem „skanowanie BLE przy routerze Thread nie jest wspierane” i z niepewną stabilnością. Rozsądniej: pośrednik BLE na osobnym ESP32 (np. ESP32-S3 albo C3 tylko z Wi-Fi + BLE, gdzie Wi-Fi + skanowanie BLE = Y) albo w wariancie dwuukładowym na układzie S3 obok RCP.

## Licencje i komponenty zewnętrzne

- Nasze pliki: GPL-2.0-or-later (nagłówki SPDX).
- ESP-IDF (Apache-2.0), w tym biblioteka routera granicznego dostarczana przez Espressif w postaci binarnej (`components/openthread/lib/<układ>/libopenthread_br.a`, Apache-2.0 według `lib/README.rst`) oraz binarne biblioteki Wi-Fi/PHY Espressifa.
- Pobierane przy budowie (nie ma ich w repozytorium): `espressif/mdns` 1.16.0 i `espressif/led_strip` 3.1.1 (oba Apache-2.0).
- Kolejność startu i konfiguracja OpenThread wzorowane na przykładzie ESP-IDF `examples/openthread/ot_br` (CC0) i `espressif/esp-thread-br` (Apache-2.0); żaden plik nie jest skopiowany. Serwer WWW/REST z `esp-thread-br` (`esp_ot_br_server`) nie jest używany - jego REST (`/node/dataset/active` itd.) nie ma uwierzytelniania, a zwraca klucz sieci.
- Protokół Improv zaimplementowany od zera według opisu na `improv-wifi.com/serial` i zachowania klienta `improv-wifi/sdk-serial-js`.
- Uwaga: Apache-2.0 jest zgodna z GPL-3.0, ale nie z GPL-2.0-only; gotowy obraz firmware łączy nasz kod z kodem Apache-2.0 i binarnymi bibliotekami Espressifa, więc przy rozpowszechnianiu obrazów nasz kod korzysta z opcji „or later” (GPL-3.0). Do ewentualnej konsultacji przy wydaniu.

## Pierwszy test na płytce

Po kolei; każdy krok zapisać jako „sprawdzone” albo z opisem błędu.

1. Wgrać `m2s-thread-br-esp32c6.bin` (albo C5) z kasowaniem. W konsoli (115200) widać: wersję, `id`, ostrzeżenie o braku Wi-Fi, `brak sieci Thread`, `API HTTP na porcie 80`, `konsola gotowa`. Brak restartów w pętli (`reset_reason`).
2. Improv: stroną z ESP Web Tools (manifest z tego katalogu) albo stroną `improv-wifi.com` - lista sieci, podanie hasła, wynik „połączono” i adres. Sprawdzić też złe hasło: błąd, a po restarcie pudełko nie ma zapisanych złych danych.
3. Konsola: `status`, `wifi "..." "..."`, `ot state`. Echo nie pokazuje hasła; w dzienniku nie ma hasła ani nazwy sieci.
4. mDNS z serwera: `avahi-browse -rt _m2s-radio._tcp` - TXT jak w tabeli; `getent hosts m2s-radio-xxxxxx.local` albo `avahi-resolve`.
5. API bez tokenu: `curl http://<pudełko>/api/status`; `GET /api/thread/dataset` = 403 `unclaimed`.
6. Przejęcie: `POST /api/claim` → token; `GET /api/claim` z tokenem → `token_valid: true`; TXT `claimed=1`; drugie `POST /api/claim` = 409; po restarcie pudełka token nadal działa, okno zamknięte. `unclaim` w konsoli → okno otwarte.
7. Wariant A (próba, bez ruszania działającej sieci): `POST /api/thread/form` z kanałem innym niż sieć domowa; rola `leader` w ok. 10 s; `_meshcop._udp` widoczne w `avahi-browse`. Na serwerze: `ip -6 route` pokazuje trasę do prefiksu OMR przez adres link-local pudełka (wymaga `accept_ra=2` i `accept_ra_rt_info_max_plen=64`; przy NetworkManagerze sprawdzić, czy on przyjmuje opcję trasy z RA). `ping` adresu OMR pudełka z serwera.
8. Wariant B (przeniesienie, gdy A działa): `PUT /api/thread/dataset` z datasetem z `otbr`, rola `router`/`child`, potem zatrzymanie `otbr` i sterowanie gniazdkiem z panelu. Kontroler Matter na Linuksie bez `otbr` musi odnowić sesje z urządzeniami (CASE przez trasę z RA).
9. Wi-Fi off: wyłączyć AP na 2-3 min - pudełko zostaje w roli w sieci Thread (konsola `ot state`), po powrocie AP łączy się samo, urządzenia znów osiągalne z serwera.
10. Stabilność jednego radia (punkt 4.0 planu): kilka godzin pracy z 2-3 urządzeniami, co kilka minut `GET /api/thread/diagnostics` - przyrost `tx_retry`, `tx_direct_max_retry_expiry`, `rx_err_*`, zmiany ról w `mle_counters`, `heap.min_free`; porównać czasy odpowiedzi gniazdka z donglem USB.
11. OTA: zbudować drugą wersję, `curl -X POST -H "Authorization: Bearer <token>" -H "Content-Type: application/octet-stream" --data-binary @m2s-thread-br-esp32c6-ota.bin http://<pudełko>/api/ota` → nowa `fw` w TXT, `ota.running` zmienia partycję, po potwierdzeniu `pending_verify: false`. Próba wgrania obrazu dla złego układu → 400 `wrong_chip`.
12. Restart zasilania: Wi-Fi, rola Thread, token i dataset wracają bez ingerencji.
