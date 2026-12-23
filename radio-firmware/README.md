# Pudełko radiowe Thread (router graniczny z Wi-Fi)

Firmware dla ESP32-C6 i ESP32-C5, które zamienia płytkę w samodzielny **router graniczny Thread** podłączony do sieci domowej przez **Wi-Fi**. Serwer z Matter2Supla nie potrzebuje wtedy żadnego urządzenia USB ani kontenera `otbr`: łącznik znajduje pudełko przez mDNS, a kontroler Matter dociera do urządzeń Thread trasami IPv6, które pudełko ogłasza w sieci lokalnej (Router Advertisement z opcją trasy do prefiksu OMR).

To realizacja punktu 4.1 planu (`docs/plan-esp-import-zigbee.md`). Dongle USB z `ot_rcp` i kontener `otbr` zostają jako tryb zgodności.

Ten sam kod buduje się też jako **pudełko Zigbee z koordynatorem** (rodzaj `zigbee-ncp`): stos Zigbee Espressifa na płytce prowadzi sieć, a łącznik dostaje przez Wi-Fi tylko ramki APS i zdarzenia - opis w [Pudełko Zigbee z koordynatorem](#pudełko-zigbee-z-koordynatorem-rodzaj-zigbee-ncp). Starszy rodzaj `zigbee-rcp` (samo radio 802.15.4 dla stosu Ziggurat na serwerze, [opis](#pudełko-zigbee-rodzaj-zigbee-rcp)) jest wycofany z menu - przy parowaniu urządzeń na baterii nie działał.

## Stan: co uruchomiono, a co tylko napisano

Uruchomione (2026-12-16, ponownie 2026-12-17 po poprawkach API i dwóch przeglądach bezpieczeństwa):

- budowa obu celów (`esp32c6`, `esp32c5`) skryptem `build-docker.sh` w obrazie `espressif/idf:release-v5.5` (ESP-IDF v5.5.6 z gałęzi release/v5.5): kompilacja i linkowanie bez ostrzeżeń w naszym kodzie, tabela partycji i rozmiary sprawdzone przez ESP-IDF, scalone obrazy i manifest powstają;
- dodatkowe kompilacje sprawdzające (poza wydaniem, jeszcze przed przejściem na HTTPS): dioda WS2812 + przycisk na ESP32-C6 (z przejęciem tylko przyciskiem), zwykła dioda na ESP32-C5, wariant dwuukładowy na ESP32-S3 z radiem RCP przez UART;
- rozstrzygnięcie opcji podpisu obrazów (`M2S_SIGNING_KEY`) przez `idf.py set-target` dla obu układów - bez klucza, bez budowy podpisanego obrazu;
- testy na komputerze czystego C (`thread-br/test/run-host-tests.sh`, gcc z ASan/UBSan): parser i budowanie ramek Improv (m.in. przykład z opisu protokołu i dekodowanie tak, jak robi to klient `sdk-serial-js`), hex, dzielenie argumentów konsoli, nagłówek `Authorization`, logika przejęcia tokenem (w tym stan przejęcia wstępnego), walidacja pól `POST /api/thread/form` (kanał, nazwa sieci w bajtach UTF-8), kody i linie statusu błędów serwera HTTP, kilka przejęć wstępnych z limitem na klienta (adres IPv4 albo sieć /64 IPv6), odmowa przejęcia pudełka z siecią, zatwierdzenie dopiero po zapisie, nagłówki Host i Origin (IPv4, IPv6 ze strefą, nazwa `.local`, port 443, tylko `https://`), SHA-256 i HMAC-SHA256 (wektory FIPS 180 i RFC 4231), limit zagnieżdżenia JSON, reguła potwierdzania OTA, próby napastnika na miejsca przejęć (tysiące adresów z jednej /64, zapełnienie miejsc, zastąpienie tokenu przed potwierdzeniem, IPv4 a IPv6 z zerową /64, link-local, wygasanie na granicy), numer bezpieczeństwa obrazu, CRC32 i rozpoznawanie bloku podpisu Secure Boot V2 - 356 sprawdzeń. Obsługa HTTPS, certyfikat TLS (generowanie, zapis i odczyt z NVS, zachowanie przy błędach), entropia przy tworzeniu klucza, odczyt numeru bezpieczeństwa i bloku podpisu z wgrywanego obrazu, decyzje pod blokadą OpenThread (503 `busy`, `dataset_exists`, `has_network`), kasowanie sieci przy `unclaim` i odczyt adresów gniazda są w kodzie zależnym od ESP-IDF i nie mają testów na komputerze;
- strona łącznika (`bridge/src/m2s_bridge/radios.py`): testy z atrapą pudełka, która jest prawdziwym serwerem HTTPS z jednorazowym certyfikatem ECDSA P-256 (TLS 1.2 jak w firmware) - przypinanie odcisku, podszycie pod nowym adresem, pośrednik kończący TLS i pośrednik przekazujący surowe TCP, reset fabryczny (nowy certyfikat), firmware bez HTTPS.

**Pierwsze uruchomienie na płytce (2026-12-17, ESP32-C6 na Raspberry Pi bramki)** - szczegóły w „Zmierzone na sprzęcie” niżej: start, tworzenie certyfikatu, Wi-Fi z konsoli, mDNS, API HTTPS, przejęcie z panelu, przeniesienie działającej sieci Thread z dongla USB (dwa czujniki uśpione wróciły bez ponownego parowania), trasa na hoście, 26 minut próby stabilności i OTA tej samej wersji z panelu działają. Niesprawdzone nadal: ESP32-C5 jako pudełko, Improv ze strony wgrywania, dioda i przycisk, zachowanie przy błędzie NVS, `unclaim` / `factory-reset` / zmiana adresu na płytce, wycofanie OTA, podpisane obrazy, nowa sieć na pudełku i parowanie przez nie, praca przez wiele godzin i z urządzeniami zasilanymi z sieci (routerami), utrata zasilania pudełka, restart serwera w trybie pudełka. Lista kroków pierwszego testu jest na końcu.

### Zmierzone na sprzęcie

ESP32-C6 (QFN40, rev. v0.2, 4 MB flash, mostek USB-UART CH343), firmware `v0.5.1-169-gc3a9e70`, wgrany scalony obraz z kasowaniem (esptool 5.7, ok. 30 s przy 460800 bodów). Pudełko leżało przy Raspberry Pi bramki; sieć Thread na kanale 16 z dwoma czujnikami IKEA na baterii (ruch, temperatura).

- **Start:** od bootloadera do `API HTTPS na porcie 443` 0,86 s. Pierwszy start (klucz ECDSA P-256 przy `bootloader_random_enable()`, certyfikat, zapis w NVS, odcisk): ok. 40 ms według znaczników dziennika (535 -> 575 ms). Po restarcie ten sam odcisk, bez tworzenia klucza. Żadnych restartów, `panic` ani `brownout`.
- **Błąd znaleziony na płytce i poprawiony:** `esp_efuse_mac_get_default()` na C6/C5 zwraca 8 bajtów (EUI-64 z wstawionym FF:FE), a firmware czytał go do bufora 6 bajtów - przepełnienie i `id` `e8f60afffefb` / nazwa `m2s-radio-fffefb` (końcówka wspólna dla wielu płytek). Teraz `esp_read_mac(..., ESP_MAC_BASE)`: `id` = bazowy MAC, nazwa `m2s-radio-` + trzy ostatnie bajty.
- **Wi-Fi z konsoli** (`wifi "..." "..."`): połączone i zapisane po 6,6 s; echo w konsoli bez nazwy sieci i hasła. RSSI -71 do -79 dBm (mediana -77,5). Ping IPv4 z serwera 60-114 ms (mediana 81 ms) - oszczędzanie energii Wi-Fi, wymagane przy koegzystencji z 802.15.4.
- **mDNS:** łącznik znalazł pudełko ok. 8 s po połączeniu Wi-Fi; nazwa `.local` rozwiązuje się na serwerze.
- **HTTPS:** uzgodnienie TLS z serwera 0,44-0,53 s (raz 1,57 s), całe `GET /api/status` 0,53-0,64 s. Odcisk z konsoli = `openssl s_client` = panel. `Host: example.com` -> 421, HTTP na porcie 80 zamknięty.
- **Sterta:** wolne ok. 157 KB, najmniej wolnej 151 KB przez cały test (lider Thread z dwójką dzieci, łącznik odpytuje co minutę).
- **Przejęcie z panelu** z odciskiem: działa, `config/radios.json` z uprawnieniami 0600, tokenu nie ma w `/api/radios` ani `/api/state`.
- **Przeniesienie sieci z dongla:** dataset z `data/otbr/dataset-active.txt` przez panel („Odtwórz z kopii zapasowej”, bo ta sama płytka była wcześniej donglem); pudełko liderem po ok. 10 s. Oba czujniki dołączyły jako dzieci i zarejestrowały usługi SRP ok. 95 s później; pierwszy odczyt temperatury w łączniku 1 min 49 s po zostaniu liderem. Trasa: NetworkManager 1.52 (Debian 13) sam dodał trasę do prefiksu OMR przez adres `fe80::` pudełka - bez poprawek. `host/use-radio-box.sh` przeszedł sprawdzenia i usunął `otbr`.
- **Stabilność (26 min, próbka co minutę):** rola `leader` przez cały czas, 2 dzieci, bez restartu; odczyt atrybutu z każdego czujnika przez kontroler Matter 52/52 udanych, 0,2-14 s (mediana 5-10 s - czujniki uśpione odbierają przy odpytywaniu rodzica). Liczniki MAC w 28 min: 304 nadania, 124 z 126 unicastów potwierdzonych, `tx_retry` 0, `tx_err_cca` 89 (ok. 29% prób - kanał zajęty, najpewniej przez własne Wi-Fi), `tx_indirect_max_retry_expiry` 2, bez zmian ról. Porównania z donglem USB na tym samym kanale nie zrobiono.
- **OTA tej samej wersji z panelu:** wysłanie i zapis 11 s, restart, Wi-Fi po 7 s, lider po 16,5 s od startu, dzieci odtworzone z ustawień, potwierdzenie po 61,5 s zapytaniem łącznika z tokenem; czujniki dostępne.
- **Kopia zapasowa w trybie pudełka:** `host/backup.sh` zapisał dataset z pudełka - ten sam co z dongla.
- W tej sieci LAN działa jeszcze jeden router graniczny Thread innej sieci (opcja trasy z innym prefiksem OMR) - pudełko i serwer to widzą, nic z tym nie robią.

## Jeden układ: co mówi Espressif

Firmware używa wbudowanego radia 802.15.4 obok Wi-Fi na tym samym układzie (`CONFIG_OPENTHREAD_RADIO_NATIVE=y`, `CONFIG_ESP_COEX_SW_COEXIST_ENABLE=y`, wywołanie `esp_coex_wifi_i154_enable()` po starcie stosu - jak w przykładzie ESP-IDF). Sprawdzone w źródłach ESP-IDF v5.5:

- README przykładu `examples/openthread/ot_br`: *"In order to run the example on single SoC which supports both Wi-Fi and Thread, the option `CONFIG_ESP_COEX_SW_COEXIST_ENABLE` and option `CONFIG_OPENTHREAD_RADIO_NATIVE` should be enabled. The two options are enabled by default for ESP32-C6 target."* oraz: *"since there is only one RF path in ESP32-C6, which means Wi-Fi and Thread can't receive simultaneously, it has a significant impact on performance. Hence the two SoCs solution is recommended."*
- `docs/en/api-guides/coexist.rst`, tabela Wi-Fi + 802.15.4: Wi-Fi STA (skanowanie, łączenie, połączone) z Thread jako **routerem** = **C1: "supported but the performance is unstable"**; SoftAP z Thread jako routerem = **X: "not supported"**. Uwaga pod tabelą: *"Routers in Thread and Zigbee networks maintain unsynchronized links with their neighbors, requiring continuous signal reception. With only a single RF path, increased Wi-Fi or BLE traffic may lead to higher packet loss rates for Thread and Zigbee communications. To build a Wi-Fi based Thread Border Router or Zigbee Gateway product, we recommend using a dual-SoC solution (e.g., ESP32-S3 + ESP32-H2) with separate antennas."*
- Ten sam dokument: zwykły odbiór 802.15.4 ma najniższy priorytet - Wi-Fi zabiera radio, kiedy go potrzebuje.
- `espressif/esp-thread-br`, `examples/basic_thread_border_router/README_standalone_RCP.md` o ESP32-C5: *"there is only one antenna on the ESP32-C5, and Wi-Fi and thread cannot receive packets at the same time. Using a single chip to handle both Wi-Fi and Thread interfaces is not recommended."* Wi-Fi 5 GHz w ESP32-C5 nic tu nie zmienia - tor radiowy jest jeden.

Wniosek: wariant jednoukładowy jest **eksperymentalny**; o tym, czy wejdzie do wydania, decyduje pomiar (punkt 4.0 planu). Do pomiaru służą liczniki MAC i MLE w `GET /api/thread/diagnostics` (np. `tx_retry`, `tx_direct_max_retry_expiry`, `rx_err_*`, zmiany ról). Wi-Fi zostaje w domyślnym trybie oszczędzania energii (`WIFI_PS_MIN_MODEM`, jak w przykładzie) - przy uśpionym modemie radio jest częściej wolne dla 802.15.4, kosztem opóźnienia multicastu Wi-Fi do najbliższego DTIM.

Wariant dwuukładowy (ESP32-S3 do Wi-Fi + ESP32-C6/H2 z `ot_rcp` przez UART) jest przygotowany w kodzie: przy `CONFIG_OPENTHREAD_RADIO_SPINEL_UART=y` firmware używa RCP na porcie i pinach z menu „Radio RCP na UART” (domyślnie UART1, RX 4, TX 5, 460800 bodów). Kompiluje się dla `esp32s3`; nie jest budowany przez skrypt ani sprawdzany.

## Pudełko Zigbee (rodzaj `zigbee-rcp`)

Ten sam firmware zbudowany jako rodzaj `zigbee-rcp` (`-DM2S_BOX_KIND=zigbee-rcp`, plik `sdkconfig.defaults.zigbee-rcp`) zamienia płytkę w **radio 802.15.4 dla stosu Zigbee na serwerze**, dostępne przez Wi-Fi zamiast USB. Na pudełku nie ma stosu Zigbee ani Thread: radio pracuje jako OpenThread RCP - to samo, co przykład `ot_rcp` w ESP-IDF, który przy dodatku `docker-compose.zigbee-esp.yml` siedzi na płytce przy USB. Stos radiowy [Ziggurat](https://github.com/zigpy/ziggurat) i sieć Zigbee (baza `zha`/`zigpy`) zostają na serwerze bez zmian - pudełko zastępuje tylko kabel.

Wspólne z pudełkiem Thread: Wi-Fi (konsola, Improv), certyfikat TLS i przypinanie, przejęcie z tokenem, API HTTPS (`GET /api/status`, `GET`/`POST /api/claim`, `POST /api/ota`, `POST /api/reboot`, `GET /`), mDNS `_m2s-radio._tcp`, OTA z wycofaniem i numerem bezpieczeństwa, konsola. Ścieżek `/api/thread/*` w tym rodzaju nie ma (404 `not_found`), `unclaim` nie kasuje niczego poza właścicielem (pudełko nie przechowuje sieci Zigbee - klucz sieci jest na serwerze) i zrywa bieżącą sesję strumienia.

### Jak to działa (źródła ESP-IDF v5.5)

- `CONFIG_OPENTHREAD_RADIO=y` (tryb RCP) z `CONFIG_OPENTHREAD_RCP_UART=y` - tylko po to, żeby skompilował się koder ramek HDLC (`components/openthread/src/ncp/` i `ncp_hdlc.cpp` OpenThread). Stos startuje z `HOST_CONNECTION_MODE_NONE`, więc sterownik UART nie jest instalowany (`esp_openthread_uart.c` nie działa), a linker podmienia `otPlatUartSend` na naszą funkcję (`-Wl,--wrap=otPlatUartSend` w `main/CMakeLists.txt`): bajty HDLC idą do bufora sesji TLS (16 KB, `CONFIG_M2S_SPINEL_TX_BUFFER`), a `otPlatUartSendDone()` jest wołane od razu.
- W drugą stronę zadanie pompy podaje odebrane bajty do `otPlatUartReceived()` pod `esp_openthread_lock`, a potem woła `otTaskletsSignalPending()`. **Bez tego nadawanie stało sekundami** (błąd znaleziony na płytce): pętla OpenThread liczy czas uśpienia w `select()` z liczników (`esp_openthread_alarm_update`) przed zaśnięciem, więc licznik ustawiony z innego zadania - np. odstęp CSMA przed nadaniem ramki w SubMac - czekał na najbliższe inne zdarzenie. Ziggurat zgłaszał wtedy co minutę „RCP unresponsive after 4 consecutive command timeouts”. Sygnał zapisuje eventfd kolejki zadań (`esp_openthread_task_queue.c`), co budzi pętlę.
- Koegzystencja: `esp_coex_wifi_i154_enable()` jak w przykładach `ot_br` i `esp_zigbee_gateway`, oraz `esp_ieee802154_set_coex_config()` z priorytetem **średnim** dla nadawania i odbioru ramki (`txrx`, `txrx_at` = `IEEE802154_MIDDLE`; nasłuch bez ramki bez priorytetu). Domyślne `txrx = IEEE802154_LOW` (`esp_ieee802154_util.c`) dawało na ESP32-C5 z Wi-Fi 2,4 GHz 17-18 nieudanych nadań na 20 (`CCA_FAILURE`, także przy progu CCA -45 i -30 dBm, czyli odmowa systemu koegzystencji, a nie zajęty kanał); średni priorytet - 20 na 20. Średni priorytet nadaje ESP-IDF urządzeniom Thread bez stałego nasłuchu (`esp_openthread_state.c`). Wysoki (`HIGH`) zagłodził Wi-Fi - pudełko traciło połączenie. Polecenie konsoli `coex IDLE TXRX TXRX_AT` (1 wysoki, 2 średni, 3 niski, 4 bez priorytetu) zmienia to do restartu.
- Rozłączenie klienta: pudełko wstrzykuje do RCP ramkę Spinel `CMD_RESET` (`7E 80 01 02 EA F0 7E`) - stan radia (kanał, adresy, tablice) jest czyszczony przed następnym klientem, jak przy ponownym otwarciu portu USB. Odpowiedź radia na reset trafia do nikogo (licznik „z radia bez klienta”).

### Strumień Spinel przez TLS

| | |
| --- | --- |
| Port | 6638 (`CONFIG_M2S_SPINEL_PORT`), w TXT `sp` |
| Szyfrowanie | TLS 1.2 z certyfikatem pudełka - tym samym co API HTTPS (łącznik przypina ten sam odcisk) |
| Pierwsza linia klienta | `M2S-SPINEL 1 <token: 64 małe cyfry hex>\n` |
| Odpowiedź | `OK <wersja firmware>\n` - dalej surowy strumień Spinel w ramkach HDLC w obie strony; albo `ERR unauthorized` / `ERR unclaimed` / `ERR bad_request` / `ERR storage_failed` i zamknięcie |
| Klienci | jeden; nowy (po poprawnym tokenie) zastępuje poprzedniego |
| Czas | uzgodnienie TLS i pierwsza linia razem do 10 s; po nieudanej próbie 1 s przerwy (ograniczenie zgadywania i zalewania) |
| Martwe połączenie | keepalive TCP (15 s bezczynności, 3 próby co 5 s) zamiast limitu bezczynności: łącze Spinel bywa ciche, gdy w sieci Zigbee nic się nie dzieje, a zerwanie zdrowej sesji resetowałoby radio |
| Przepełnienie | gdy klient nie odbiera i bufor 16 KB się zapełni - rozłączenie (urwana ramka zepsułaby strumień) |

Strumień nie jest nigdy dostępny bez TLS i tokenu: zwykłe połączenie TCP na port 6638 kończy się na uzgodnieniu TLS.

### Kontrakt: różnice względem rodzaju `thread-br`

- **mDNS TXT:** `kind=zigbee-rcp`, `sp` (port strumienia), `link` (`1` = klient połączony); bez `role`, `net`, `xp`, `ch`. Nie ma ogłoszenia `_meshcop._udp`.
- **`GET /api/status`:** zamiast `thread` obiekt `rcp`: `{"port": 6638, "connected": bool, "client": "<adres>"|null, "connected_s": int, "sessions": int, "rejected": int, "resets": int, "overflows": int, "last_end": "<przyczyna>"|null}`; w `wifi` dodatkowo `channel` i `power_save` (oba rodzaje).
- **OTA:** nazwa projektu w obrazie to `m2s_zigbee_rcp` (pudełko Thread: `m2s_thread_br`) - obraz innego rodzaju pudełko odrzuca jako `wrong_project`, a łącznik jeszcze przed wysłaniem.
- **Konsola:** `status` pokazuje stan strumienia; dodatkowo `wifi-ps none|min`, `wifi-band 2g|5g|auto` (tylko ESP32-C5) i `coex` - wszystkie do restartu, do prób.

### Strona serwera

Dodatek [`docker-compose.zigbee-box.yml`](https://github.com/enclude/matter2supla-linux-device/blob/main/docker-compose.zigbee-box.yml) zamiast `docker-compose.zigbee-esp.yml`: kontener `zigbee-link` (obraz łącznika, polecenie `m2s-bridge radio-link`) czyta `config/radios.json` tylko do odczytu, łączy się z pudełkiem wybranym w panelu („Użyj jako radio Zigbee”) przez TLS z przypiętym odciskiem, wysyła token i udostępnia strumień Ziggurat na `127.0.0.1:6638` (inny adres niż pętla zwrotna tylko z `M2S_RADIO_LINK_ANY_HOST=1`). Odcisk sprawdza przed wysłaniem tokenu. Po zerwaniu ponawia co 1-30 s; zmianę pudełka w panelu podchwytuje w ciągu 5 s. Kontener bez uprawnień jądra, z systemem plików tylko do odczytu.

### Zmierzone na sprzęcie (ESP32-C5, 2026-12-17)

Płytka ESP32-C5HR8 (16 MB flash, 8 MB PSRAM, mostek CH340) przy Raspberry Pi bramki, Wi-Fi z tego samego punktu dostępowego co serwer, sieć Zigbee bramki na kanale 12 z jedną żarówką Adeo ZBEK-5 (router). Ta sama płytka była wcześniej radiem Zigbee przez USB (`ot_rcp`, dodatek `docker-compose.zigbee-esp.yml`) - dla porównania: polecenie z panelu do żarówki ok. 120 ms.

- **Budowa:** rodzaj `zigbee-rcp` dla C6 i C5 bez ostrzeżeń; aplikacja C5 1 190 944 B, C6 ok. 1,12 MB (statycznie zajęta wewnętrzna RAM: C5 56%, C6 41%). Rodzaj `thread-br` bez zmian rozmiaru.
- **Wgranie i Wi-Fi:** esptool 21,7 s; Wi-Fi z konsoli. Pudełko łączy się z Wi-Fi ok. 24-27 s po starcie. Pasmo 2,4 GHz (kanał 11, potem 1 - punkt dostępowy zmienił kanał), RSSI -55 do -65 dBm.
- **Przejęcie, wybór jako radio Zigbee i przejście z płytki przy USB:** działa; odcisk z konsoli = panel. **Żarówka wróciła bez ponownego parowania** (dostępna ok. 3 minuty po starcie Ziggurat, gdy `zha` ją odpytał).
- **Błąd znaleziony na płytce i poprawiony:** budzenie pętli OpenThread po poleceniu z sieci (wyżej) - przed poprawką odpowiedzi na nadanie przychodziły po sekundach, a Ziggurat co minutę zrywał łącze.
- **Koegzystencja:** z domyślnym priorytetem 17-18 z 20 nadań kończyło się `CCA_FAILURE` (niezależnie od progu CCA), ze średnim - 20 z 20 na kanałach 12 i 20. Wi-Fi 5 GHz (`wifi-band 5g`, kanał 48) - gorzej: połączenia ze strumieniem zrywały się po kilku sekundach.
- **Opóźnienie łącza:** zapytanie Spinel o właściwość przez TLS i Wi-Fi (10 na sekundę przez 90 s, 705 prób): 0 utraconych, mediana 9 ms, p90 75 ms, p99 121 ms, najwięcej 312 ms.
- **Polecenia do żarówki z panelu (32 na pomiar, co 2 s):** z oszczędzaniem energii Wi-Fi (domyślnie) mediana 355 ms, p90 1,3 s, najwięcej 4,6 s; bez oszczędzania (`wifi-ps none`) mediana 254 ms, p90 0,97 s, najwięcej 1,2 s. Tą samą metodą przez USB (ta sama płytka z `ot_rcp`, po próbie): mediana 121 ms, p90 170 ms, najwięcej 173 ms - pudełko jest 2-3 razy wolniejsze, z ogonem do kilku sekund.
- **Stabilność (20 min, bez oszczędzania energii, polecenie co minutę; żarówka zasilana przez cały czas):** 19 z 20 poleceń wykonanych, mediana 416 ms, 7 z 20 powyżej 1 s, najdłuższe 10 s. Raz Ziggurat uznał radio za niedostępne („RCP unresponsive after 4 consecutive command timeouts”) i połączył się ponownie (radio zresetowane) - w tej chwili przypadło jedyne nieudane polecenie; poza tym 3 nadania z przekroczonym czasem polecenia radia. Bez przepełnień bufora, pudełko bez restartu, sterta: najmniej 8,35 MB wolnej (z PSRAM). Pudełko Thread (ESP32-C6) obok przez cały czas liderem z dwójką dzieci. Ten sam test przez USB (po próbie): 20 z 20, mediana 120 ms, najdłuższe 155 ms, żadnego błędu ani ostrzeżenia Ziggurat.
- **Restart pudełka z panelu:** strumień wrócił po 19 s, ale 20 s później punkt dostępowy rozłączył pudełko (powód 6) i Wi-Fi wróciło po kolejnych 25 s; żarówka sterowalna ok. 90 s po restarcie.
- **OTA z panelu:** pięć razy (kolejne poprawki), zapis 18-21 s, nowy obraz potwierdzony ok. 63 s po starcie.

- **2026-12-18, druga próba (ta sama płytka i firmware z `main`, oszczędzanie energii Wi-Fi domyślne):** pierwsza godzina - 107 z 107 poleceń (mediana 332 ms, p95 1,3 s, najdłuższe 4,6 s), 0 zerwań łącza (jedna sesja), 5 ostrzeżeń Ziggurat o przekroczonym czasie polecenia radia, RSSI -50 do -66 dBm, sterta min. 8,37 MB. Pudełko zostaje radiem Zigbee bramki testowej.

**Wniosek (2026-12-17):** działa, ale wyraźnie gorzej niż płytka przy USB - zgodnie z uwagą Espressifa o jednym układzie z Wi-Fi i 802.15.4. Po próbie płytka wróciła do `ot_rcp` przy USB. Rodzaj `zigbee-rcp` zostaje jako eksperymentalny; lepszy wynik powinien dać wariant dwuukładowy (radio bez Wi-Fi na tym samym układzie) - niesprawdzone. Niesprawdzone też: ESP32-C6 jako pudełko Zigbee, Improv, parowanie nowego urządzenia przez pudełko, urządzenia uśpione, praca przez wiele godzin.

## Pudełko Zigbee z koordynatorem (rodzaj `zigbee-ncp`)

Rodzaj `zigbee-ncp` (`-DM2S_BOX_KIND=zigbee-ncp`, `sdkconfig.defaults.zigbee-ncp`, nazwa projektu `m2s_zigbee_ncp`) to **koordynator Zigbee na płytce**: stos Zigbee Espressifa ([esp-zigbee-sdk](https://github.com/espressif/esp-zigbee-sdk), biblioteka `esp-zigbee-lib` 2.0.5, binarna, Apache-2.0 - nie 2.1.x, [niżej](#parowanie-urządzeń-na-baterii-2026-12-1819)) prowadzi całą sieć - radio, MAC, NWK, APS, ZDO, bezpieczeństwo, dołączanie urządzeń, trasy i kolejki ramek dla urządzeń uśpionych. Wszystko, co zależy od czasu (odpowiedź na zapytanie urządzenia uśpionego w kilkadziesiąt milisekund), dzieje się na płytce, a nie po drugiej stronie Wi-Fi. Do łącznika idą tylko ramki APS (ZCL w środku) i zdarzenia, w protokole M2S-ZNCP; obsługa urządzeń (wywiad, ZCL, quirki, grupy, kanały SUPLA) zostaje w łączniku (`zigpy`/`zha`, radio `m2s-ncp` - `bridge/src/m2s_bridge/zncp_radio.py`). Kod: `main/zncp.c` (stos, polecenia, łącza) i `components/m2s_core/m2s_zncp.c` (ramki, dekoder, parsery, kolejka zdarzeń - czyste C z testami na komputerze).

Wspólne z pozostałymi rodzajami: Wi-Fi (konsola, Improv), certyfikat TLS i przypinanie, przejęcie z tokenem, API HTTPS (`/api/status`, `/api/claim`, `/api/ota`, `/api/reboot`, `/`), mDNS `_m2s-radio._tcp`, OTA z wycofaniem i numerem bezpieczeństwa, konsola. Ścieżek `/api/thread/*` nie ma.

Pudełko **przechowuje sieć** (klucz sieci, PAN ID, tablice) w partycji `zb_nvs` (128 KB, `partitions-zigbee-ncp.csv`), jak pudełko Thread swój dataset. Dlatego: przejęcie tylko bez sieci (`has_network`, jak w `thread-br`), `unclaim` i `factory-reset` kasują sieć, a łącznik trzyma jej kopię (baza `zigbee.db`, `coordinator_backup.json`) i po ponownym przejęciu wgrywa ją z powrotem (FORM z kopii).

### Ustalenia ze stosu (esp-zigbee-sdk 2.1.1)

Ustalenia z 2.1.1 dotyczą też 2.0.5, na której pudełko jest budowane od 2026-12-19; różnice - w opisie [parowania urządzeń na baterii](#parowanie-urządzeń-na-baterii-2026-12-1819).

| Pytanie | Wynik | Skąd |
| --- | --- | --- |
| Surowe APS w obie strony | `ezb_apsde_data_request()`, `ezb_apsde_data_indication_handler_register()` (zwrot `true` = obsłużone przez aplikację), `ezb_apsde_data_confirm_handler_register()` (potwierdzenie bez numeru - dopasowanie po treści, obu punktach końcowych i adresie, który stos oddaje w postaci z żądania; drugie takie samo nadanie w toku dostaje status 3) | `ezbee/aps.h`; na płytce: ZCL (odczyt, polecenia, raporty) i ZDO (`Node_Desc_req` z punktu 0, profil 0) działają |
| ZDO do łącznika | ramki ZDO przychodzą do wywołania APS; pudełko przekazuje kopię, a odpowiada stos (zwrot `false` dla punktu 0) | na płytce: `Node_Desc_rsp` od żarówki dotarł |
| Tablica grup | `ezb_aps_group_table_add/remove()`; w 2.0.5 nie ma ich w API, pudełko woła funkcje wewnętrzne `aps_group_table_add/remove()`, które w 2.1.1 te publiczne tylko wywołują (kod obu funkcji w bibliotekach 2.0.5 i 2.1.1 identyczny, sprawdzone `objdump`) | `ezbee/aps.h`, biblioteki |
| Parametry sieci z kopii | kanał (`ezb_bdb_set_primary_channel_set`), ext PAN (`ezb_aps_set_use_extended_panid`), klucz sieci (`ezb_secur_set_network_key`), adres IEEE (`ezb_set_extended_address`) - przyjęte przy tworzeniu sieci. **PAN ID** - stos losuje własny (nie ma ustawienia „użyj tego PAN ID”); `ezb_nwk_set_panid()` po utworzeniu działa, ale nie przetrwa restartu, więc pudełko zapisuje zadany PAN ID w NVS i ustawia go po każdym starcie | na płytce |
| Licznik ramek NWK | `ezb_nwk_set_frame_counter()` działa do restartu; po restarcie stos wraca do swojego (zaobserwowane 1024) i urządzenia odrzucają ramki. Pudełko zapisuje licznik samo i po starcie ustawia co najmniej zapisany + 2048. Zapis rezerwuje więc 2048 wartości z góry, a następny powstaje po 1024 ramkach (sprawdzane co sekundę, także podczas ciągłego ruchu). Błąd zapisu trafia do dziennika i jest ponawiany co sekundę. Po 1536 ramkach bez udanego zapisu, przy nieudanym zapisie po starcie oraz przy wyczerpaniu 32 bitów pudełko wstrzymuje stos, żeby licznik nie cofnął się po restarcie | na płytce |
| Klucze łącza urządzeń | `ezb_secur_set/get_device_key_pair()`, `ezb_secur_get_next_device_key_pair()` (z licznikami) | `ezbee/secur.h`; zapis i odczyt na płytce |
| Tablica sąsiadów i dzieci | `ezb_nwk_get_next_neighbor()` (relacja, LQI, RSSI, głębokość); dzieci z kopii nie da się wpisać (brak API) - urządzenia końcowe dołączają ponownie same | `ezbee/nwk.h` |
| ESP32-C5 | biblioteki `lib/esp32c5` (koordynator i router, radio wbudowane) | pakiet komponentu |
| Pamięć | aplikacja C5 1,42 MB, C6 1,35 MB (partycja 1,92 MB); statycznie zajęta wewnętrzna RAM: C5 53%, C6 39% | `build-docker.sh` |

Przejęcie sieci z innego radia sprawdzone na płytce (2026-12-18): sieć z kopii bramki (Ziggurat, kanał 12) wgrana poleceniem FORM, żarówka Adeo ZBEK-5 (router) bez ponownego parowania widziana jako sąsiad po ok. 60 s, raporty atrybutów (OnOff, jasność, barwa) przychodzą, polecenia ZCL z potwierdzeniem APS w ok. 210-250 ms przez port szeregowy 115200.

### XIAO ESP32-C6 z wbudowaną anteną (2026-12-19)

Na ESP32-C6FH4 z 4 MB flash uruchomiono `zigbee-ncp` z konsolą na natywnym USB. W osobnym katalogu budowy w `sdkconfig.defaults` zastąpiono `CONFIG_ESP_CONSOLE_UART_DEFAULT=y` ustawieniami `CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y` i `CONFIG_ESP_CONSOLE_SECONDARY_NONE=y`. Standardowy obraz 0.6.0 dla C6 używa UART0. Wgranie go przez OTA zmieni też port konsoli.

Test regresji na płytce z RPi polegał na wysłaniu `status` zaraz po otwarciu portu, bez czekania na rozruch. Wcześniej konsola mogła odczytać nieustawione pole `link` przed inicjalizacją koordynatora i wywołać restart. Po przesunięciu startu konsoli za inicjalizację radia trzy kolejne próby przeszły bez awarii.

Po [próbie migracji danych Espressifa](../docs/dla-rozwijajacych/zigbee-koordynator-na-esp.md#8-import-z-kopii-z2s) wgrano czysty obraz z konsolą USB. Sprawdzono `HELLO`, `NET_INFO` i `PING` przez USB (3/3) i Wi-Fi z przypiętym certyfikatem TLS (10/10 bez wznowienia połączenia). Płytka była dodatkowym radiem bez sieci Zigbee. Nie mierzono pracy z urządzeniami końcowymi.

W kolejnej próbie na XIAO ESP32-C6 sprawdzono OTA, import przez Wi-Fi i powrót do poprzedniej sieci. Przy tworzeniu sieci (FORM) na C6 firmware daje 802.15.4 wysoki priorytet na maksymalnie 5 s. Zwykły restart z zapisaną siecią nie wymaga tego okna.

### Import sieci z Z2S przez Wi-Fi

Dostępne od `zigbee-ncp` 0.7.0. [Procedura w panelu](../docs/instrukcja/zigbee.md#kopia-z-z2s-zigbee2supla) obejmuje też kopię dotychczasowej sieci po stronie łącznika. Samo radio takiej kopii nie wykonuje.

Uwierzytelniony `POST /api/zigbee/import-z2s` przez HTTPS przyjmuje dokładnie 16 397 bajtów (`application/octet-stream`).

| Przesunięcie | Dane |
| --- | --- |
| 0 | Niezerowy identyfikator operacji, uint32 big-endian |
| 4 | Jeden bajt, 0 dla pustego radia, 1 ze zgodą na zastąpienie sieci |
| 5 | Dawny adres IEEE koordynatora, 8 bajtów little-endian |
| 13 | Surowe `zb_storage` 16 KiB |

Firmware sprawdza wolny obszar przed `ota_0`, zapisuje źródło i zleca restart. Odpowiedź `{"ok":true}` oznacza przyjęcie danych. Po restarcie migrator przenosi sieć do `zb_nvs`. Firmware kasuje źródło. Nie wgrywaj pliku bezpośrednio do `zb_nvs`.

W `GET /api/status` pole `zigbee.z2s` przyjmuje wartości `ready`, `pending`, `ok` lub `failed`. Łącznik sprawdza, czy `zigbee.z2s_id` odpowiada żądaniu (8 cyfr szesnastkowych), wynik to `ok`, sieć jest uruchomiona i token nadal działa. Po utracie odpowiedzi nie ponawia zapisu. Nie rozpoczynaj importu podczas OTA ani przy otwartym parowaniu.

### Zmierzone na sprzęcie (ESP32-C5, 2026-12-18)

ESP32-C5HR8 (16 MB flash, 8 MB PSRAM, mostek CH340) przy Raspberry Pi bramki testowej, firmware z `main` (wersja `dev`), sieć Zigbee na kanale 12 z jedną żarówką Adeo ZBEK-5 (router), Wi-Fi 2,4 GHz na kanale 11 (RSSI ok. -55 dBm).

- **Port szeregowy (bramka 1):** polecenia do żarówki (włącz, wyłącz, jasność, biel) 18 z 18, mediana 271 ms, p95 529 ms, najkrócej 242 ms; raporty atrybutów i sprawdzanie dostępności działają.
- **Koegzystencja Wi-Fi:** przy średnim priorytecie 802.15.4 (`coex 4 2 2`, domyślnie w `zigbee-rcp`) płytka nie łączyła się z Wi-Fi wcale (powód rozłączenia 2 - wygasłe uwierzytelnienie, potem 201); `4 4 4` i `4 3 3` - połączenie od razu. Średni priorytet ustawiony już po połączeniu: ping z serwera 8% strat, średnio 122 ms; niski przez cały czas: 0 ze 120 strat, średnio 64 ms, a polecenia Zigbee bez zmian. Firmware ustawia `IDLE/LOW/LOW` po starcie stosu (polecenie `coex` w konsoli dalej zmienia to do restartu).
- **TLS przez Wi-Fi:** łącznik połączony z pudełkiem po przełączeniu dodatku, rodzaj pudełka w `config/radios.json` zmieniony sam (`zigbee-rcp` -> `zigbee-ncp`).
- **OTA z panelu przy aktywnej sesji:** wysłanie i zapis 25 s, restart, ponowne połączenie łącznika po ok. 35 s od restartu, stan żarówki odczytany ponownie.
- **Restart pudełka (otwarcie portu na płytce z CH340):** łącznik zauważył brak odpowiedzi, połączył się ponownie i odświeżył stan bez restartu Zigbee i bez offline kanału.
- **Pomiar przez Wi-Fi (TLS), 2 h 50 min:** polecenie do żarówki co 30 s - 335 z 338 (mediana 218 ms, p95 555 ms, najdłużej 766 ms), żadnego offline ani restartu; jedna przerwa Wi-Fi pudełka (powód 6, 25 s) z dwoma nieudanymi poleceniami, jedno nadanie Zigbee bez potwierdzenia.
- **Zawieszone sesje TLS:** dwa razy w ciągu ok. 30 min po świeżym starcie łącznika pudełko nie odpowiedziało na PING przez 10 s (bez restartu pudełka); od tego czasu łącznik łączy się wtedy ponownie ze wznowieniem zdarzeń (30 s, „bez luki w zdarzeniach”), bez offline kanałów. Przyczyna po stronie pudełka nieustalona - konsola nie była wtedy podłączona.

### Protokół M2S-ZNCP (wersja 1)

**Ramka** (little-endian, w obie strony, na obu łączach tak samo):

```text
A5 5A | długość treści u16 | typ u8 | polecenie u8 | id u32 | dane ... | CRC-16 u16
        \------------------------- treść --------------------------/
```

- CRC-16/CCITT-FALSE (wielomian 0x1021, początek 0xFFFF, bez odbicia i końcowego XOR) z treści. Długość treści 6-1024 B; danych najwyżej 1018 B; ASDU najwyżej 256 B.
- Typ: 1 zapytanie (łącznik -> pudełko), 2 odpowiedź (to samo polecenie i `id`), 3 zdarzenie (pudełko -> łącznik, `id` = numer zdarzenia).
- Odbiorca szuka `A5 5A`, sprawdza długość i CRC; bajty spoza ramek pomija (na porcie szeregowym to dziennik konsoli), zła ramka = przesunięcie o jeden bajt. Pudełko po złej ramce przez TLS zrywa sesję; przez port szeregowy liczy ją i czeka dalej.
- Pierwszy bajt danych odpowiedzi to status: 0 OK, 1 nieprawidłowe zapytanie, 2 brak pamięci, 3 zajęte, 4 błąd stosu, 5 brak sieci, 6 brak potwierdzenia w czasie, 7 nadanie nieudane (drugi bajt - kod stosu, np. 0xA7 brak potwierdzenia APS), 8 nieznane polecenie, 9 niezgodna wersja, 10 nie znaleziono.

**Polecenia:**

| Nr | Polecenie | Dane zapytania | Dane odpowiedzi (po statusie) |
| --- | --- | --- | --- |
| 1 | HELLO | wersja u16, boot_id u32, ostatnie zdarzenie u32 | wersja u16, boot_id u32, wznowione u8, następne zdarzenie u32, czas pudełka ms u32, stan sieci u8, IEEE 8 B, dł. u8 + wersja firmware |
| 2 | NET_INFO | - | stan u8 (0 brak, 1 tworzenie, 2 działa), kanał u8, PAN u16, ext PAN 8 B, NWK u16, IEEE 8 B, klucz 16 B, nr klucza u8, licznik ramek u32, update_id u8, moc i8, otwarte jeszcze s u8, dzieci u8 |
| 3 | FORM | kanał u8 (11-26), PAN u16 (nie 0xFFFF), ext PAN 8 B, klucz 16 B, nr klucza u8, licznik ramek u32, IEEE 8 B (zera = fabryczny), update_id u8 - razem 41 B | - (pudełko zapisuje parametry jednym wpisem i uruchamia się ponownie, a starą sieć kasuje przy starcie; po zaniku zasilania działa cała stara sieć albo zmiana jest dokańczana). Status 3 w czasie próby po OTA, przed odczytem sieci i w trakcie jej tworzenia |
| 4 | RESET | 0 restart, 1 kasowanie sieci i restart | - |
| 5 | PERMIT | czas s u8 (0 zamyka, najwyżej 254) | - |
| 6 | SEND | tryb u8 (1 grupa, 2 NWK, 3 IEEE), adres (u16 albo 8 B), ep odbiorcy u8, ep nadawcy u8, profil u16, klaster u16, opcje u8 (0x01 szyfrowanie APS, 0x04 potwierdzenie APS, 0x08 fragmentacja), promień u8, dł. u16, ASDU | kod stosu u8; odpowiedź po potwierdzeniu APS (do 30 s), dla grupy i rozgłoszenia od razu |
| 7 | GROUP | 1 dodaj / 0 usuń u8, grupa u16, ep u8 | - |
| 8 | PING | - | czas ms u32, stos żyje u8, stan sieci u8, wolna sterta u32 |
| 9 | KEYS_GET | od u8 | liczba u8, są dalsze u8, wpisy: IEEE 8 B, klucz 16 B, licznik wych. u32, licznik przych. u32, atrybut u8 (do 16) |
| 10 | KEY_SET | IEEE 8 B, klucz 16 B, licznik wych. u32, licznik przych. u32 | - |
| 11 | NEIGHBORS | od u8 | liczba u8, są dalsze u8, wpisy: IEEE 8 B, NWK u16, typ u8, odbiornik stale u8, relacja u8, LQI u8, RSSI i8, głębokość u8 (do 40) |
| 12 | ENERGY_SCAN | - | w wersji 1 nieobsługiwane (status 8) |
| 13 | LEAVE_DEVICE | IEEE 8 B, NWK u16 | - (Mgmt_Leave do urządzenia, klucz łącza usuwany) |

**Zdarzenia** (dane zaczynają się od czasu pudełka w ms u32):

| Nr | Zdarzenie | Dane po czasie |
| --- | --- | --- |
| 0x81 | APS | tryb nadawcy u8 (2 NWK u16 / 3 IEEE 8 B), tryb odbiorcy u8 (1 grupa / 2 NWK) + u16, ep odbiorcy, ep nadawcy, profil u16, klaster u16, LQI u8, RSSI i8, bezpieczeństwo u8, dł. u16, ASDU |
| 0x82 | JOIN | IEEE, NWK u16, rodzic u16, stan u8 (0 ponowne bezpieczne, 1 nowe, 2 odszedł, 3 ponowne przez TC), akcja TC u8 |
| 0x83 | ANNCE | IEEE, NWK u16, możliwości u8 |
| 0x84 | LEAVE | IEEE, NWK u16, rodzaj u8 |
| 0x85 | PERMIT | czas s u8 |
| 0x86 | NET | stan sieci u8 |
| 0x87 | AUTH | IEEE, NWK u16, rodzaj u8, stan u8 |

**Łącza.** TLS po Wi-Fi: port 6639 (`CONFIG_M2S_ZNCP_PORT`, w TXT `zp`), ten sam certyfikat co API HTTPS (przypięty odcisk), pierwsza linia `M2S-ZNCP 1 <token>\n`, odpowiedź `OK <wersja>\n` albo `ERR unauthorized|unclaimed|bad_request|storage_failed` - jak strumień Spinel. Keepalive TCP 15 s + 3 x 5 s. Jeden klient TLS; nowy zastępuje poprzedniego. Port szeregowy konsoli (115200): ramka zaczyna się od `A5` na początku linii; dziennik idzie obok, całe ramki pudełko pisze jednym wywołaniem (dziennik nie wchodzi w środek ramki). Na płytkach z mostkiem CH340 otwarcie portu restartuje pudełko (DTR/RTS) - sieć jest w pamięci pudełka i wraca sama.

**Aktywne łącze i zdarzenia.** Zdarzenia idą na łącze, które ostatnio wysłało HELLO. Pudełko trzyma je w kolejce (64 KB w PSRAM na C5, 16 KB bez PSRAM) z kolejnymi numerami; przy HELLO łącznik podaje `boot_id` i numer ostatniego odebranego zdarzenia. Ten sam `boot_id` i numer wciąż w kolejce = pudełko dosyła zaległe (`wznowione` = 1). Inny `boot_id` (restart pudełka) albo numer, który wypadł z kolejki = luka: łącznik odświeża stan urządzeń z sieci. Odpowiedzi nie są dosyłane - przerwane zapytanie kończy się po stronie łącznika błędem i zigpy je ponawia.

**Sieć bez serwera.** Rozłączenie łącznika nie zmienia niczego w sieci Zigbee: urządzenia działają, routery przekazują ramki, a raporty i zdarzenia czekają w kolejce. Polecenia klastrów (np. przyciski pilota) dosłane po przerwie i starsze niż 10 s łącznik pomija - nie wolno wykonać ich z opóźnieniem; raporty atrybutów i ZDO przechodzą.

**Ograniczenia i założenia bezpieczeństwa.** Łącznik nie ufa pudełku bez reszty i odwrotnie: każda ramka ma sprawdzaną długość i CRC, każde pole - zakres (parsery w `m2s_zncp.c` z testami na złośliwych danych: za krótkie i za długie ramki, nieznane opcje nadania, nadmiarowe bajty, zły kanał i PAN ID), a odpowiedź w złym formacie kończy tylko jedno zapytanie. Do pudełka dociera tylko ktoś z tokenem przez TLS z przypiętym certyfikatem, albo z fizycznym dostępem do portu szeregowego (który i tak pozwala wgrać dowolny firmware). Klucz sieci wychodzi z pudełka tylko w odpowiedzi NET_INFO i KEYS_GET - wyłącznie do uwierzytelnionego klienta. Limity: kolejka poleceń 12, nadania czekające na potwierdzenie 16 (więcej = status „zajęte”), bufor wysyłki na łącze 8 KB (pełny = odpowiedź przepada, łącznik ponawia po czasie).

**Wersje.** Pole wersji w HELLO; niezgodna wersja = status 9 i łącznik pokazuje błąd zamiast zgadywać. Nowe polecenia i zdarzenia można dodawać bez zmiany wersji (nieznane polecenie = status 8, nieznane zdarzenie łącznik pomija); zmiana układu istniejących pól wymaga wersji 2.

### Kontrakt: różnice względem rodzaju `thread-br`

- **mDNS TXT:** `kind=zigbee-ncp`, `zp` (port protokołu), `link` (`1` = łącznik połączony), `net` (`1` = sieć Zigbee działa); bez `role`, `xp`, `ch`.
- **`GET /api/status`:** zamiast `thread` obiekt `zigbee`: `port`, `listening`, `connected`, `client`, `link` (`tls`/`serial`), `connected_s`, `sessions`, `rejected`, `events`, `events_lost`, `event_buffer`, `aps_rx`, `aps_tx`, `send_failed`, `last_end`, `paused` (powód wstrzymania stosu: `storage` - nieczytelne ustawienia albo niedokończona zmiana sieci, stos nie wystartował, `frame_counter` - brak zapisu licznika ramek, `frame_counter_end` - licznik wyczerpany, `form_finish` - zmiana sieci sprzed aktualizacji czeka na potwierdzenie OTA, `form_conflict` - zmiana sieci zaczęta przed aktualizacją, a w pamięci jest już sieć; zwykle pusty). Przy `storage` i `frame_counter` pudełko nie zatwierdza nowego firmware po OTA, `network` (`none`/`forming`/`up`), `permit_s`, a przy działającej sieci `channel`, `panid`, `ext_panid`, `neighbors`, `children`. Klucza sieci API HTTPS nie zwraca.
- **Konsola:** `status` (stan sieci i łącza), `wifi-ps`, `wifi-band` jak w `zigbee-rcp`; `coex IDLE TXRX TXRX_AT` - ręczna zmiana wraca sama po 120 s i po utracie Wi-Fi; `join-boost SEK [TXRX]` - priorytet 802.15.4 przy otwartej sieci i przez SEK po skojarzeniu urządzenia (domyślnie 20 s, średni; 0 wyłącza). Bez Wi-Fi obowiązuje priorytet domyślny, a po powrocie Wi-Fi podwyższenie wraca, jeśli sieć jest nadal otwarta. Gdy nie da się uruchomić zegara, który je cofa, priorytet zostaje bez zmian; `radio-stat [clear]` - liczniki ramek 802.15.4 z przerwaniami przez Wi-Fi (`tx_coex_break`, `rx_coex_break`); `radio-rec` - ostatnie ramki i przerwania; `aps-log SEK` - każda ramka APS w dzienniku przez SEK s (najwyżej 1800); `unclaim yes` i `factory-reset yes` kasują też sieć Zigbee.

### Parowanie urządzeń na baterii (2026-12-18/19)

**Wynik:** na esp-zigbee-lib 2.0.5 pilot IKEA E1743 sparował się przy pudełku 2026-12-19 (skojarzenie powtórzone po 2 s, oba przyjęte, autoryzacja udana po 7 s, wywiad zigpy i konfiguracja zha zakończone po ok. 70 s, jeden adres). Dlatego firmware jest przypięte na 2.0.5 (`zigbee-components/m2s_zigbee/idf_component.yml`); 2.1.1 nie ma poprawki, a nowszego wydania nie ma (stan 2026-12-19). Warianty budowane z 2.1.1 mają [własną poprawkę](#ponowne-skojarzenie-na-211). Na 2.0.5 **tracimy**: odczyt i zapis kluczy łącza urządzeń (API `ezbee/secur_keys.h` dopiero w 2.1) - kopia sieci jest bez nich, a przy wgrywaniu kopii (np. przejęcie z Zigbee2MQTT) łącznik je pomija; urządzenia z domyślnym kluczem centrum zaufania działają dalej, urządzenie z własnym kluczem (po wymianie TCLK) trzeba sparować ponownie. Rozmiaru tablicy grup nie da się ustawić (domyślny stosu). Tablica grup działa przez funkcje wewnętrzne (tabela wyżej).

Naciśnięcia pilota po sparowaniu nie dochodziły. Pilot IKEA bez powiązania wysyła je na grupę 0x0000, a tej grupy stos nie przyjmuje do tablicy grup (funkcja zwraca błąd argumentu; zha dopisuje do niej koordynator, gdy pilot nie poda swoich grup) - pudełko ją odrzuca. Dlatego łącznik po sparowaniu pilota i przy „Rozpoznaj ponownie” wiąże jego klastry OnOff, LevelControl i Scenes z grupą 0x0385 (jak `default_bind_group` 901 w Zigbee2MQTT), dopisuje koordynator do tej grupy w tablicy pudełka, czyta tablicę powiązań pilota (Mgmt_Bind_req) i usuwa zdublowane powiązanie unicast z koordynatorem. Pilot śpi, więc zapytania są ponawiane przez 90 s - w tym czasie trzeba co 2-3 s naciskać jego przycisk; wynik jest w komunikacie panelu i w dzienniku łącznika. Grupy koordynatora wracają do pudełka po restarcie łącznika i pudełka. Konsola: `aps-log SEK` zapisuje każdą ramkę APS (także odrzuconą przez stos, ze statusem) przez SEK sekund, najwyżej 30 min; ramki na grupę pudełko zapisuje zawsze (najwyżej raz na sekundę). Liczników błędów zabezpieczeń NWK/APS publiczne API stosu nie udostępnia.

Przebieg na 2.1.1: pilot IKEA E1743 przy pudełku (żarówki wyłączone, dołączenie bezpośrednio do koordynatora) nie dołączał: centrum zaufania przyjmuje skojarzenie (w konsoli `urządzenie 0x.... (rodzic 0x0000): stan 1, decyzja 0`), pilot ok. 2 s później kojarzy się od nowa (`decyzja 2` = pominięte), wywiad zigpy nie dostaje odpowiedzi, po kilkunastu sekundach kolejna próba z nowym adresem. Ustalone:

- **Stos 2.1.x:** od esp-zigbee-lib 2.1.0 centrum zaufania celowo pomija powtórne skojarzenie urządzenia w trakcie dołączania i nie wysyła ponownie klucza sieci; 1.6.x i 2.0.5 wysyłają i urządzenie dołącza ([esp-zigbee-sdk #951](https://github.com/espressif/esp-zigbee-sdk/issues/951), ten sam przebieg z innym urządzeniem uśpionym, Espressif rozważa przywrócenie). Sygnał `DEVICE_UPDATE` dochodzi do aplikacji ok. 2,6 s po skojarzeniu - już po powtórnym, więc obejście w aplikacji przez publiczne API się spóźnia.
- **Koegzystencja (zmierzone, `radio-stat`):** przy niskim priorytecie 802.15.4 Wi-Fi przerwało 11 z 20 nadań w minutę (55%, w drugim pomiarze 15 z 25), a odbiór - ok. 11 razy na sekundę (co ramkę beacon punktu dostępowego). Ramka do urządzenia uśpionego musi wyjść zaraz po jego zapytaniu (Data Request), więc przerwane nadanie to zwykle stracona ramka. Średni priorytet `txrx` w oknie parowania: 4 z 14 przerwanych, Wi-Fi bez strat (ping 100/100, średnio 113 ms). Wysoki zagłodził Wi-Fi (pudełko zniknęło z sieci na 4 min, wróciło po `coex 4 3 3`). Zwykły odbiór 802.15.4 używa priorytetu `txrx`, potwierdzenia MAC mają stały średni, `txrx_at` dotyczy tylko nadań o zadanym czasie, których stos Zigbee nie używa (źródła ESP-IDF 5.5, `esp_ieee802154_util.c`, `esp_ieee802154_dev.c`). Dokumentacja ESP-IDF (`coexist.rst`) ocenia Wi-Fi STA z routerem Zigbee na jednym układzie jako „supported but the performance is unstable” i zaleca dwa układy.
- **Z2S (SUPLA, ESP32-C6, Arduino):** te same ustawienia koegzystencji i Wi-Fi co u nas (MIN_MODEM, priorytety domyślne ESP-IDF), ale stos 1.6.8 (ZBOSS) z `zb_bdb_set_legacy_device_support(1)` - czyli bez zmiany z 2.1.0.
- **Zmiany:** bez wymaganej wymiany klucza TCLK (`ezb_secur_set_tclk_exchange_required(false)`, odpowiednik obsługi starszych urządzeń), średni priorytet 802.15.4 przy otwartej sieci i po skojarzeniu, łącznik nie zaczyna wywiadu od nowa przy pominiętym skojarzeniu. Kod kompiluje się z esp-zigbee-lib 2.0.5 i 2.1.1 (`__has_include("ezbee/secur_keys.h")`). Firmware na 2.0.5 wczytało sieć zapisaną przez 2.1.1 (ten sam PAN, kanał, sąsiedzi) bez ponownego parowania żarówki.

#### Ponowne skojarzenie na 2.1.1

Warianty `M2S_Z2M_KEYS=1` ponawiają klucz sieci, gdy urządzenie po jego wysłaniu milczy i kojarzy się drugi raz. [`zncp_join.c`](thread-br/main/zncp_join.c) usuwa wpis poprzedniej próby, a stos zaczyna dołączanie od nowa. Wszystkie warunki muszą być spełnione:

- sieć jest otwarta, a zgłoszenie dotyczy niezabezpieczonego skojarzenia (status 1),
- istniejący wpis też powstał ze skojarzenia i czeka w kroku 5 bez dalszych kroków, czyli klucz sieci został wysłany. Powrót przez centrum zaufania kończy w kroku 4, a negocjacja klucza przed kluczem sieci trwa w kroku 1, więc nie są przerywane,
- urządzenie nie ma niepotwierdzonego ani potwierdzonego klucza łącza. Taki klucz oznacza trwającą wymianę z centrum zaufania (Request-Key albo Verify-Key), podczas której wpis nadal stoi w kroku 5,
- w tym oknie parowania urządzenie miało mniej niż 5 ponowień. Pamiętanych jest 16 urządzeń, kolejne nie dostają ponowień. Liczniki zeruje zamknięcie sieci, a przedłużenie okna nie.

W konsoli widać wtedy `ponowne skojarzenie w trakcie dołączania - klucz sieci jeszcze raz`, a po nim `decyzja 0`. Wpis „autoryzacja nieudana” dotyczy porzuconej próby. W pozostałych przypadkach zachowanie stosu się nie zmienia.

- **Sprawdzone na sprzęcie (2026-12-23, ESP32-C5 z Wi-Fi 5 GHz):** próbna wersja tej poprawki sparowała żarówkę TRADFRI E27 i pilot TRADFRI, które wcześniej wpadały w pętlę skojarzeń. Po OTA zgadzało się 61 kluczy łącza. Obecne warunki wynikają z analizy kodu biblioteki. Sprawdzono je budową i testem z atrapą stosu, bez próby na płytce. Wariantu XIAO ESP32-C6 z poprawką nie uruchamiano.
- **Zależność od biblioteki.** Stos nie ma do tego publicznego API. [`zigbee-join-patch.sh`](thread-br/zigbee-join-patch.sh) zmienia w pobranej bibliotece cel wywołań `apsme_update_device_indication`, a `zncp_join.c` korzysta z funkcji wewnętrznych i bajtów 8, 9 i 14 wpisu dołączającego (krok, maska dalszych kroków, flagi). Odrzucenie wpisu w kroku powyżej 3 wysyła Remove Device i wyrzuca urządzenie z sieci, dlatego krok jest najpierw zerowany.
- **Kontrole budowy.** Skrypt porównuje sumy SHA-256 pięciu użytych obiektów biblioteki (jednakowe dla C5 i C6), a [kontrola ELF](thread-br/test/check-join-elf.py) sprawdza po linkowaniu, że wywołują ją tylko `apsme_update_device_request` i `aps_handle_cmd`. Inny kod biblioteki przerywa budowę. Przed wpisaniem nowych sum sprawdź w `objdump` sygnatury, układ wpisu i warunek Remove Device w `zdo_tc_auth_joiner`. Jeśli Espressif przywróci ponawianie klucza ([#951](https://github.com/espressif/esp-zigbee-sdk/issues/951)), usuń poprawkę.

Zwykłe obrazy z 2.0.5 nie zawierają tej zmiany.

## Sprzęt

| Płytka | Flash | PSRAM | Mostek USB-UART | Uwagi |
| --- | --- | --- | --- | --- |
| ESP32-C6 | 4 MB | - | CH343 | cel `esp32c6` |
| ESP32-C5 (ESP32-C5HR8) | 16 MB | 8 MB | CH340 | cel `esp32c5`; używane pierwsze 4 MB, PSRAM na bufory TLS i dużą stertę (niżej) |

- Kabel do portu z mostkiem USB-UART (UART0). Tędy działa konsola i Improv (115200 bodów). Po ustawieniu Wi-Fi pudełko potrzebuje już tylko zasilania.
- Sieć Wi-Fi 2,4 GHz albo 5 GHz (ESP32-C5) z WPA2/WPA3 albo otwarta. Router Wi-Fi musi przepuszczać multicast (mDNS, IPv6 ND) między pudełkiem a serwerem; izolacja klientów („AP isolation”) uniemożliwi pracę.
- Dioda stanu i przycisk są domyślnie wyłączone (`idf.py menuconfig` → „Matter2Supla - pudełko radiowe Thread”): numerów GPIO nie zgadujemy, trzeba je sprawdzić w schemacie konkretnej płytki. Obsługiwana zwykła dioda na GPIO albo jedna dioda WS2812.

## Budowa

Potrzebny tylko Docker:

```bash
./radio-firmware/build-docker.sh /tmp/m2s-radio-out
```

Skrypt uruchamia testy czystego C, potem buduje oba rodzaje (`thread-br`, `zigbee-rcp`) dla obu celów w kontenerze - wybór zmiennymi `M2S_KINDS` i `M2S_TARGETS`, np. `M2S_KINDS=zigbee-rcp M2S_TARGETS=esp32c5` (katalogi budowy w `/tmp` kontenera, nic nie trafia do repozytorium). Komponenty `espressif/mdns` i `espressif/led_strip` pobiera przy budowie menedżer komponentów ESP-IDF w przypiętych wersjach. Wersja firmware to wynik `git describe --tags --always --dirty` repozytorium (zmienna `M2S_FW_VERSION`).

Wynik w katalogu wyjściowym:

| Plik | Zawartość |
| --- | --- |
| `m2s-thread-br-esp32c6.bin`, `m2s-thread-br-esp32c5.bin` | scalony obraz do wgrania od adresu 0 (bootloader, tabela partycji, dane OTA, aplikacja) |
| `m2s-thread-br-<układ>-ota.bin` | sama aplikacja - do aktualizacji przez `POST /api/ota` |
| `m2s-zigbee-rcp-<układ>.bin`, `m2s-zigbee-rcp-<układ>-ota.bin` | to samo dla pudełka Zigbee |
| `manifest.json`, `manifest-zigbee-rcp.json` | manifesty ESP Web Tools (z Improv, `new_install_improv_wait_time: 15`, pytanie o kasowanie przy instalacji) |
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

Rozmiary z budowy 2026-12-17 (z HTTPS, numerem bezpieczeństwa i kontrolą trybu podpisu; w nawiasach budowa sprzed HTTPS z tego samego dnia):

| | ESP32-C6 | ESP32-C5 |
| --- | --- | --- |
| aplikacja (`-ota.bin`) | 1 566 256 B, 20% wolnego w partycji (1 541 280 B) | 1 625 616 B, 17% wolnego (1 591 344 B) |
| scalony obraz | 1 697 328 B | 1 756 688 B |
| bootloader | 0x56c0 B (32% wolnego) | 0x5680 B (10% wolnego - na C5 bootloader stoi pod 0x2000) |
| statycznie zajęta wewnętrzna RAM | 44,7% DIRAM; ok. 250 KB zostaje na stertę (44,5%) | 61,4% HP SRAM; ok. 124 KB na stertę (59,9%) |

4 MB flash wystarcza na dwie kopie aplikacji. Skrypt budowy przerywa pracę, jeśli statyczne zajęcie wewnętrznej RAM przekroczy 75% - próg bez zmian, oba cele mają zapas. Ile sterty zostaje po starcie Wi-Fi i Thread, pokaże dopiero `heap.min_free` na sprzęcie.

**Koszt HTTPS** (szacunek z konfiguracji, niemierzony): bufory mbedTLS mają stały rozmiar, bo dynamicznych (`MBEDTLS_DYNAMIC_BUFFER`) ESP-IDF nie pozwala włączyć razem z DTLS, którego potrzebuje OpenThread. Bufor odbioru 16 KB (klienci typu OpenSSL wysyłają pełne rekordy TLS, mniejszy bufor zrywałby połączenie), bufor wysyłki 4 KB (`MBEDTLS_ASYMMETRIC_CONTENT_LEN`), bez biletów sesji i bez TLS 1.3. Jedna otwarta sesja to ok. 23 KB sterty, w czasie uzgodnienia ok. 6 KB więcej; najwięcej sesji naraz: `CONFIG_M2S_TLS_MAX_SESSIONS` (domyślnie 2, czyli ok. 50 KB). Na ESP32-C6 mieści się to w ok. 250 KB wolnej SRAM. Uzgodnienie ECDHE-ECDSA P-256 korzysta ze sprzętowego ECC układu; szacunkowo 0,1-0,3 s obliczeń plus kilka przejść przez Wi-Fi współdzielone z Thread - poniżej sekundy, do zmierzenia na sprzęcie. Łącznik trzyma jedno połączenie otwarte (keep-alive) i odczytuje stan raz na minutę, więc uzgodnienie zdarza się rzadko.

**PSRAM na ESP32-C5** jest włączone (`CONFIG_SPIRAM`, bez przerywania startu, gdy płytka go nie ma): `malloc` kładzie bloki większe niż 4 KB w PSRAM, więc bufory TLS i duże bloki sterty nie zajmują wewnętrznej SRAM. Bufory wiadomości OpenThread zostają w SRAM w liczbie 65 (`CONFIG_OPENTHREAD_PLATFORM_MALLOC_CAP_SPIRAM=n`, `CONFIG_OPENTHREAD_NUM_MESSAGE_BUFFERS=65`) - z samym `CONFIG_SPIRAM` OpenThread zwiększa ich liczbę do 1024 i umieszcza je w wewnętrznej SRAM (zajęte było 99%). Na płytce C5 bez PSRAM firmware też wystartuje, ale wszystko idzie do ok. 124 KB SRAM - wtedy warto zbudować z `CONFIG_M2S_TLS_MAX_SESSIONS=1`.

### XIAO ESP32-C6

Z katalogu repozytorium zbuduj osobny wariant dla płytki z podłączoną anteną U.FL. Użyj osobnego katalogu wyjściowego ze względu na manifesty.

```bash
M2S_XIAO=1 M2S_KINDS=zigbee-ncp bash radio-firmware/build-docker.sh /tmp/m2s-xiao
```

Obraz `m2s-zigbee-ncp-esp32c6-xiao.bin` jest do pierwszego wgrania od adresu 0, a `m2s-zigbee-ncp-esp32c6-xiao-ota.bin` do OTA. Konsola używa USB Serial/JTAG. Według [instrukcji Seeed](https://wiki.seeedstudio.com/xiao_esp32c6_getting_started/) GPIO3 w stanie niskim włącza przełącznik. Po 100 ms GPIO14 wybiera antenę zewnętrzną (1, domyślnie) lub wewnętrzną (0). W zwykłym obrazie przełącznik jest wyłączony.

Do prób migracji z Zigbee2MQTT z indywidualnymi kluczami łącza służy osobny wariant XIAO z esp-zigbee-lib 2.1.1. Zbuduj go do osobnego katalogu. Zwykłe wydanie pozostaje przy 2.0.5 z powodu problemów z dołączaniem urządzeń bateryjnych na 2.1.x ([esp-zigbee-sdk #951](https://github.com/espressif/esp-zigbee-sdk/issues/951)). Ten wariant ma [poprawkę ponownych skojarzeń](#ponowne-skojarzenie-na-211), na C6 jeszcze niesprawdzoną na płytce.

```bash
M2S_Z2M_KEYS=1 M2S_XIAO=1 M2S_KINDS=zigbee-ncp bash radio-firmware/build-docker.sh /tmp/m2s-xiao-z2m211
```

Przez OTA wgraj wyłącznie `m2s-zigbee-ncp-esp32c6-xiao-z2m211-ota.bin`. Przed importem sprawdź końcówkę wersji `-xiao-z2m211`. W tym wariancie KEY_SET potwierdza wpis po odczycie klucza i sprawdzeniu obu liczników w stosie. Na czas podmiany kopia poprzedniego klucza leży w NVS pudełka. Po błędzie zapisu albo zaniku zasilania klucz wraca od razu, przy następnym starcie albo przed kolejnym KEY_SET. Dla tego samego klucza liczniki się nie cofają. Nie wracaj na 2.0.5 z działającą siecią bez osobnej kopii i planu przejścia.

Wariant XIAO dodaje do `GET /api/status` obiekt `antenna` z polami `active`, `pending`, `remaining_s` i `trial_id` (0 poza próbą). Oba polecenia wymagają tokenu przejętego pudełka i HTTPS z przypiętym odciskiem.

1. `POST /api/antenna` z `{"active":"internal","trial_id":123}` rozpoczyna próbę zmiany. Dozwolone wartości to `internal` i `external`. Łącznik losuje numer od 1 do 2147483647.
2. Po 3 s łącznik otwiera nowe połączenie, sprawdza stan i numer próby. Wysyła `POST /api/antenna/confirm` z `{"trial_id":123}`. Dopiero wtedy pudełko zapisuje wybór w NVS. Błędny lub wygasły numer daje HTTP 409. Brak potwierdzenia przez 30 s lub restart w czasie próby przywraca poprzedni wybór.

### ESP32-C5 z Wi-Fi 5 GHz i kluczami Zigbee2MQTT

Osobny wariant dla C5 z UART używa esp-zigbee-lib 2.1.1 i przy starcie wybiera wyłącznie Wi-Fi 5 GHz. Wymaga działającego połączenia z tym pasmem. Ma [poprawkę ponownych skojarzeń](#ponowne-skojarzenie-na-211) potrzebną do parowania urządzeń na baterii. Przy tworzeniu sieci Zigbee dostaje pierwszeństwo na 5 s.

Od `7920a89` wariant doświadczalny podnosi priorytet **tylko na czas zwykłego nadawania** (`IEEE802154_SCENE_TX`). Wybiera średni priorytet przed oceną zajętości kanału i utrzymuje go na czas oczekiwania na potwierdzenie MAC. Każda ponowna próba nadania dostaje własne okno. Przy kolejnym przejściu do odbioru sterownik stosuje zwykły niski priorytet, także po błędzie TX. Oczekiwanie na odpowiedź APS nie wydłuża okna. Pozostałe tryby sterownika, w tym nadawanie o wyznaczonym czasie, zachowują ustawienia ESP-IDF.

Warunkiem jest 60 s aktywnej sesji TLS z łącznikiem, odebrany PING i działające Wi-Fi 5 GHz. Zamknięcie sesji, przejście na port szeregowy, utrata Wi-Fi lub 65 s bez PING wyłączają automatyczne podnoszenie priorytetu. Ręczne polecenia `coex`, tworzenie sieci i dołączanie urządzeń mają własne ustawienia.

W `GET /api/status` w sekcji `zigbee` dostępne są dodatkowe dane.

| Pole | Znaczenie |
| --- | --- |
| `coex_medium` | Gotowość do podniesienia priorytetu przy następnym zwykłym nadaniu. |
| `coex_tx_active` | Ostatni wybór trybu w sterowniku objęto automatycznym podniesieniem priorytetu. Przy odbiorze zwykle `false`, także gdy `coex_medium` ma wartość `true`. |
| `coex_tx_total`, `coex_tx_boosted` | Liczba prób nadawania (w tym zaplanowanych) oraz prób z automatycznie podniesionym priorytetem. |
| `coex_tx_break`, `coex_tx_boosted_break` | Przerwania nadawania przez koegzystencję oraz podzbiór podczas prób z podniesionym priorytetem. |

Liczniki 32-bitowe działają od uruchomienia ESP niezależnie od `radio-stat clear`. Dziel przyrost `coex_tx_boosted_break` przez przyrost `coex_tx_boosted` z tego samego okresu bez restartu, o ile wystąpiły nadania. Wynik dotyczy prób radiowych. Osobno licz błędy APS. [Wyniki porównania na C5](../docs/dla-rozwijajacych/plan-zigbee-koordynator-esp.md#priorytet-zigbee-na-c5).

**Zależność od ESP-IDF.** Publiczne ustawienie `txrx` jest wspólne dla obu kierunków. [Kod wariantu C5](thread-br/main/zncp_tx.c) korzysta z mechanizmu linkera `--wrap` dla dwóch wewnętrznych funkcji sterownika IEEE 802.15.4. Po zmianie IDF sprawdź miejsca wywołań przed nadawaniem i powrotu do odbioru. [Kontrola ELF](thread-br/test/check-tx-elf.py) przerywa budowę, gdy nie odnajduje oczekiwanych wywołań. Zwykłe obrazy C5 i C6 nie używają tego mechanizmu.

```bash
M2S_Z2M_KEYS=1 M2S_TARGETS=esp32c5 M2S_KINDS=zigbee-ncp bash radio-firmware/build-docker.sh /tmp/m2s-c5-5g
```

W panelu do aktualizacji OTA wybierz `m2s-zigbee-ncp-esp32c5-z2m211-5g-ota.bin`. Przed zmianą zachowaj kopię sieci. Od 0.14.0 wydanie GitHub ma ten plik i `m2s-zigbee-ncp-esp32c6-xiao-z2m211-ota.bin` obok standardowych obrazów (z sumami w `SHA256SUMS-z2m211`), zbudowane w osobnym zadaniu [firmware.yml](../.github/workflows/firmware.yml), które przed publikacją sprawdza układ, rolę, wersję i sumy (`firmware_tool.py verify-z2m`). Strona wgrywania ich nie proponuje.

W `GET /api/status` sekcja `zigbee` zlicza od startu radia poprawne potwierdzenia (`aps_confirmed`), potwierdzenia z błędem (`send_failed`, ostatni kod w `last_aps_error`), brak potwierdzenia w terminie (`aps_timeout`) i odrzucenia przy przekazaniu do stosu (`aps_rejected`). Nie wszystkie wysyłki wymagają potwierdzenia. Oddzielne statystyki w panelu dotyczą wysyłek do znanych urządzeń od startu kontrolera w łączniku.

## Wgranie

- **Przez przeglądarkę (ESP Web Tools):** strona wgrywania (`webflasher/`, <https://matter2supla.zjawa.tech>) publikuje obrazy z wydań i z gałęzi `main` - opis w `webflasher/README.md`. Po wgraniu ESP Web Tools sam zapyta przez Improv o sieć Wi-Fi. Przy pierwszej instalacji warto zgodzić się na kasowanie (czyści stare dane, np. po `ot_rcp`); przy aktualizacji kasowanie usuwa Wi-Fi, token i sieć Thread.
- **Nowy rodzaj pudełka na stronie wgrywania** (jak `zigbee-ncp` 2026-12-18): poza budową (`radio-firmware/build-docker.sh`, `webflasher/build-inside.sh`) dopisać rodzaj w `webflasher/firmware_tool.py` (wzorce nazw, projekt, manifest, lista wymaganych rodzajów) i przycisk w `webflasher/site/`, a potem **ręcznie wdrożyć automat na serwerze strony** (`webflasher/README.md`, „Wdrożenie”, lista kontrolna). Serwer sprawdza zestaw swoją wdrożoną kopią `firmware_tool.py`, więc bez tego kroku budowa przechodzi, ale stara kopia odrzuca zestaw i strona zostaje na poprzedniej wersji; przypomina o tym dziennik serwera i ramka na `/dev`, a przycisk nowego rodzaju do czasu publikacji jest nieaktywny („jeszcze nieopublikowane”).
- Obraz podpisany (niżej, „Podpisane obrazy OTA”) trzeba wgrać pierwszy raz w ten sam sposób - przez przeglądarkę albo esptool.
- **esptool** (wersja 5 lub nowsza), w katalogu z obrazami:

  ```bash
  esptool --chip esp32c6 --port <PORT> erase-flash        # tylko przy pierwszej instalacji
  esptool --chip esp32c6 --port <PORT> --baud 460800 write-flash 0x0 m2s-thread-br-esp32c6.bin
  ```

  Dla ESP32-C5 `--chip esp32c5` i obraz `m2s-thread-br-esp32c5.bin` - też od adresu 0 (scalony obraz zawiera bootloader pod właściwym adresem).

## Ustawienie Wi-Fi

Bez serwera i bez aplikacji:

1. **Improv przez port szeregowy** - ESP Web Tools po wgraniu pokazuje listę sieci (pudełko skanuje) i pyta o hasło. Pudełko próbuje się połączyć (do 25 s); dane trafiają do NVS **dopiero po udanym połączeniu**, w przeciwnym razie zostają poprzednie. Po sukcesie Improv zwraca adres `https://<adres-IPv4>/` (prosta strona stanu; przeglądarka ostrzeże o certyfikacie samopodpisanym - to oczekiwane, odcisk można porównać z konsolą).
2. **Konsola** (dowolny terminal szeregowy, 115200 bodów; pudełko nie odsyła znaków - włącz lokalne echo): `wifi "nazwa sieci" "hasło"`. Cudzysłowy są potrzebne przy spacjach; `\"` i `\\` wewnątrz cudzysłowu.

Hasło nie jest wypisywane ani w dzienniku, ani w echu polecenia; biblioteka Wi-Fi ma obniżony poziom dziennika, żeby nie wypisywała też nazwy sieci. Punkt dostępowy z portalem konfiguracyjnym (SoftAP) celowo pominięto: według tabeli koegzystencji Espressifa SoftAP razem z routerem Thread jest „not supported”.

Po utracie Wi-Fi pudełko ponawia połączenie co 1, 2, 4 ... 60 s. Sieć Thread działa dalej (urządzenia Thread rozmawiają między sobą), tylko serwer ich wtedy nie widzi.

## Kontrakt dla łącznika (API w wersji 2)

Wszystko poniżej jest stabilne w ramach `api=2`. Zmiany niezgodne wstecz podniosą numer `api`. API 1 (zwykły HTTP, dowód tokenu `GET /api/prove`) zostało usunięte w całości: łącznik nie przejmuje pudełek z API 1 i nie wysyła im tokenu - takie pudełko trzeba zaktualizować przez stronę wgrywania.

### mDNS

- Nazwa hosta: `m2s-radio-<6 cyfr hex>.local` (ostatnie 3 bajty adresu MAC).
- Usługa: **`_m2s-radio._tcp`**, nazwa instancji `Matter2Supla Radio <6 cyfr hex>`, port z rekordu SRV = port HTTPS (domyślnie 443).
- Rekordy TXT:

| Klucz | Wartość | Uwagi |
| --- | --- | --- |
| `txtvers` | `1` | wersja układu TXT |
| `kind` | `thread-br` / `zigbee-rcp` | rodzaj pudełka; `zigbee-rcp` opisano w „Pudełko Zigbee” niżej |
| `fw` | wersja firmware, np. `v0.6.0-12-gabc1234` | z `git describe` |
| `chip` | `esp32c6` / `esp32c5` | |
| `id` | 12 cyfr hex (małe litery) bazowego adresu MAC | stały identyfikator pudełka - po nim (a nie po IP) łącznik zapamiętuje pudełko |
| `api` | `2` | wersja API |
| `proto` | `https` | API przez HTTPS z certyfikatem pudełka |
| `port` | `443` | port API HTTPS (to samo co w SRV) |
| `claimed` | `0` / `1` | `1` = pudełko ma właściciela **albo trwa przejęcie wstępne** (patrz „Przejęcie”) |
| `role` | `disabled` / `detached` / `child` / `router` / `leader`; `unknown` tylko przez pierwsze sekundy po starcie | rola w sieci Thread |
| `net` | nazwa sieci Thread | tylko gdy pudełko ma dataset |
| `xp` | rozszerzony PAN ID, 16 cyfr hex | tylko gdy pudełko ma dataset |
| `ch` | kanał Thread (11-26) | tylko gdy pudełko ma dataset |

mDNS nie jest zaufanym źródłem - ogłoszenie może nadać każdy w sieci lokalnej. Dlatego odcisku certyfikatu w TXT nie ma, a łącznik traktuje adres z ogłoszenia tylko jako podpowiedź (patrz „Certyfikat TLS i przypinanie”).

TXT odświeża się co 5 s, jeśli coś się zmieniło. Gdy stos OpenThread jest chwilowo zajęty (nie oddał blokady w 3 s), TXT **zostaje bez zmian** - przejściowa niedostępność stosu nigdy nie usuwa `net`/`xp`/`ch` ani nie zmienia roli na `unknown`. Brak `net`/`xp`/`ch` oznacza więc naprawdę brak datasetu (albo pierwsze sekundy po starcie, gdy `role=unknown`). Gdy pudełko jest w sieci Thread, stos OpenThread ogłasza też standardowe **`_meshcop._udp`** (ta sama nazwa instancji) - z niego korzysta m.in. diagnostyka sieci Thread w `matterjs-server`. Ogłoszenia urządzeń Thread (SRP) pudełko powinno przekazywać do mDNS w sieci lokalnej (serwer SRP i proxy reklam w bibliotece routera granicznego ESP-IDF - wynika z jej konfiguracji i symboli, niesprawdzone), tak żeby kontroler Matter znajdował urządzenia jak przy `otbr`.

### Certyfikat TLS i przypinanie

- Przy pierwszym starcie pudełko generuje klucz **ECDSA P-256** i samopodpisany certyfikat X.509: CN `m2s-radio-xxxxxx`, O `Matter2Supla`, OU = `id`, SAN DNS `m2s-radio-xxxxxx.local`, losowy numer seryjny (16 B), ważność 2026-01-01 - 2099-12-31, `CA:FALSE`. Klucz i certyfikat są jednym wpisem NVS (`m2s`/`tls`: długości, klucz DER, certyfikat DER), zapisywanym w całości.
- **Entropia.** Według dokumentacji ESP-IDF v5.5 dla C6 i C5 (`docs/en/api-reference/system/random.rst`) generator sprzętowy daje liczby prawdziwie losowe tylko przy włączonym radiu (Wi-Fi po `esp_wifi_start`, 802.15.4 po `esp_openthread_init`) albo przy źródle entropii SAR ADC włączonym przez `bootloader_random_enable()`; po starcie aplikacji, zanim radio ruszy, są tylko liczby pseudolosowe. Świeże pudełko - jedyne, które tworzy klucz - nie ma jeszcze Wi-Fi ani sieci Thread, więc firmware nie polega na radiu: certyfikat jest wczytywany albo tworzony w `app_main` przed Wi-Fi i Thread, a samo tworzenie klucza odbywa się między `bootloader_random_enable()` a `bootloader_random_disable()` (wyłączenie przed startem radia, jak wymaga ta sama strona).
- Certyfikat **przeżywa restart, OTA, `unclaim yes` i zmianę Wi-Fi**. Nowy powstaje tylko wtedy, gdy wpisu w NVS nie ma (`ESP_ERR_NVS_NOT_FOUND`), czyli po skasowaniu NVS: `factory-reset yes` albo wgranie z kasowaniem pamięci.
- **Błędy nigdy nie zmieniają klucza po cichu** (zmiana klucza zrywa przypięcie w łączniku):
  - inny błąd odczytu niż brak wpisu albo wpis uszkodzony (zła długość, klucz lub certyfikat nie dają się odczytać, klucz nie pasuje do certyfikatu): wpis zostaje nietknięty, API HTTPS się nie uruchamia, następny start próbuje odczytu od nowa;
  - nieudany zapis nowego klucza: API HTTPS się nie uruchamia (klucz tylko w pamięci zmieniłby się przy następnym starcie, a łącznik zdążyłby go przypiąć); następny start tworzy klucz od nowa i znów próbuje zapisu;
  - w obu przypadkach pudełko działa dalej (Wi-Fi, Thread, konsola, mDNS), a w dzienniku i w poleceniu `status` jest opis stanu, np. `Certyfikat TLS: błąd odczytu certyfikatu TLS z NVS (wpis zostawiony bez zmian) (ESP_ERR_...) - API HTTPS wyłączone`. Łącznik widzi wtedy pudełko w mDNS, ale nie może się z nim połączyć. Nowy klucz tylko po `factory-reset yes` (potem ponowne przejęcie).
- **Odcisk** = SHA-256 postaci DER certyfikatu. Pudełko wypisuje go w dzienniku przy starcie i w poleceniu konsoli `status` (`Certyfikat TLS (SHA-256): AB:CD:…`, wielkie litery z dwukropkami, jak `openssl x509 -fingerprint -sha256`), a `GET /api/status` podaje go jako `cert_sha256` (64 małe cyfry hex). Pole w `GET /api/status` jest tylko informacją: łącznik ufa wyłącznie certyfikatowi z uzgodnienia TLS.
- **Przejęcie (zaufanie przy pierwszym kontakcie):** łącznik odczytuje certyfikat z uzgodnienia TLS pod adresem z mDNS (bez wysyłania danych), pokazuje odcisk w panelu, a po kliknięciu „Przejmij” wysyła `GET /api/status` i `POST /api/claim` w sesji TLS z dokładnie tym certyfikatem. Zapisuje odcisk razem z tokenem. Gdy `cert_sha256` w odpowiedzi różni się od certyfikatu połączenia (naiwny pośrednik kończący TLS), przejęcie jest przerywane. Porównanie odcisku z panelu z konsolą pudełka jest opcjonalne - wyklucza podszycie w chwili przejęcia.
- **Po przejęciu** łącznik przyjmuje wyłącznie przypięty certyfikat - pod dowolnym adresem. Odcisk jest sprawdzany zaraz po uzgodnieniu TLS, zanim cokolwiek zostanie wysłane, więc token nigdy nie wychodzi poza sesję TLS z tym pudełkiem. Nazwa hosta i urzędy certyfikacji nie mają znaczenia. Nowy adres z mDNS łącznik przyjmuje sam, gdy pod nim przypięty certyfikat daje poprawny `GET /api/status`; inny certyfikat pod nowym adresem jest ignorowany (panel pokazuje ostrzeżenie).
- **Inny certyfikat pod znanym adresem** = pudełko po resecie fabrycznym ALBO cudze urządzenie, które się pod nie podszywa - łącznik tego nie rozróżni. Nic mu nie wysyła i pokazuje „inny certyfikat niż przy przejęciu”. Odcisk przypięty dla danego identyfikatora łącznik pamięta także po zwolnieniu (`previous_pins` w `config/radios.json`): przejęcie tego identyfikatora z innym certyfikatem wymaga odcisku przepisanego z konsoli szeregowej pudełka (`console_fingerprint` w `POST /api/radios/<id>/adopt`, cały albo co najmniej 16 pierwszych znaków; panel nowego odcisku nie podpowiada). Pudełko przejęte inaczej (wpis sprzed tej zmiany) nie dostanie klucza sieci Thread z kopii bramki ani z dongla (tryby `saved`, `move`, `restore`).

### HTTPS

HTTPS (TLS 1.2, `esp_https_server`) na porcie z TXT, domyślnie 443 (`CONFIG_M2S_HTTPS_PORT`). Zwykłego HTTP nie ma. Najwięcej `CONFIG_M2S_TLS_MAX_SESSIONS` połączeń naraz (domyślnie 2); przy próbie otwarcia kolejnego serwer zamyka najdawniej używane. Połączenia mogą być utrzymywane (keep-alive) - łącznik trzyma jedno.

**Host i Origin.** Każde zapytanie (także bez tokenu i `GET /`) musi mieć nagłówek `Host` równy adresowi, na który przyszło połączenie (IPv4 `a.b.c.d`, IPv6 w nawiasach `[...]`, strefa `%eth0` / `%25eth0` jest pomijana), albo nazwie pudełka `m2s-radio-xxxxxx` / `m2s-radio-xxxxxx.local` (wielkość liter dowolna, dozwolona kropka na końcu). Port w `Host`, jeśli jest, musi być portem HTTPS. Inaczej 421 `bad_host`. Nagłówek `Origin`, jeśli jest, musi mieć postać `https://<to samo, co dozwolone w Host>` (bez ścieżki), inaczej 403 `bad_origin`; `Origin: null` i `http://` są odrzucane. Łącznik (aiohttp, `curl`) wysyła `Host` z adresu w URL i nie wysyła `Origin`, więc nic nie musi zmieniać, o ile łączy się adresem z mDNS albo nazwą `.local`. Nazwa DNS inna niż `.local` (np. wpis w routerze) i dostęp przez przekierowanie portu nie zadziałają - to celowe. Skutek uboczny: pośrednik w sieci lokalnej, który przekazuje surowe TCP do pudełka, ma wprawdzie jego certyfikat, ale zapytania przez niego niosą `Host` z adresem pośrednika i dostają 421.

Wszystkie odpowiedzi poza `GET /` to JSON (`Content-Type: application/json`, `Cache-Control: no-store`), błędy jako `{"error": "<kod>"}` - także błędy zgłaszane przez sam serwer HTTP (niżej). Token w nagłówku `Authorization: Bearer <token>`; token = 64 małe cyfry hex. `Content-Type` zapytań nie jest sprawdzany: treść `PUT`/`POST` z JSON-em jest zawsze czytana jako JSON, a treść `POST /api/ota` jako obraz - zalecane nagłówki podano w tabeli.

| Metoda i ścieżka | Token | Treść zapytania | Odpowiedź |
| --- | --- | --- | --- |
| `GET /api/status` | nie | - | 200, stan (niżej); 503 `busy` |
| `GET /api/claim` | opcjonalnie | - | 200 `{"claimed": bool, "claim_pending": bool, "claim_window_s": int, "token_valid": bool \| null}` - `null`, gdy nie podano tokenu |
| `POST /api/claim` | nie | - (pusta) | 200 `{"token": "<64 hex>", "confirm_within_s": 60}`; 409 `already_claimed`; 409 `claim_pending` (4 przejęcia wstępne od innych klientów naraz); 409 `has_network` (pudełko ma sieć Thread - patrz „Przejęcie”); 429 `rate_limited` (ten sam klient ponawia przejęcie szybciej niż co 5 s); 403 `claim_window_closed`; 503 `busy` |
| `GET /api/thread/dataset` | tak | - | 200 `{"active_tlvs": "<hex>"}`; 404 `no_dataset`; 503 `busy` |
| `PUT /api/thread/dataset` | tak | `{"active_tlvs": "<hex>"}`, najwyżej 1023 B | 200 `{"changed": bool, "role": "<rola>"}`; 400 `invalid_json` / `invalid_hex` / `invalid_tlvs` / `incomplete_dataset` / `receive_failed`; 413 `body_too_large`; 503 `busy`; 500 `ot_error` |
| `POST /api/thread/form` | tak | pusta albo obiekt JSON (niżej), najwyżej 1023 B | 200 `{"active_tlvs": "<hex>", "role": "<rola>"}`; 409 `dataset_exists`; 400 `invalid_json` / `invalid_channel` / `invalid_network_name` / `invalid_replace` / `receive_failed`; 413 `body_too_large`; 503 `busy`; 500 `ot_error` |
| `GET /api/thread/diagnostics` | tak | - | 200, diagnostyka (niżej); 503 `busy` |
| `POST /api/ota` | tak | surowy plik `m2s-thread-br-<układ>-ota.bin` (zalecany `Content-Type: application/octet-stream`, niesprawdzany), wymagany `Content-Length` | 200 `{"version": "<nowa>", "rebooting": true}` i restart po ok. 1,5 s; 400 `image_too_small` / `image_too_large` / `not_an_app_image` / `wrong_chip` / `wrong_project` / `no_security_version` (obraz bez numeru bezpieczeństwa, np. starszy firmware) / `version_too_old` (numer bezpieczeństwa za niski, patrz „Anty-rollback”) / `signature_mode_mismatch` (obraz podpisany, a firmware nie, albo odwrotnie) / `image_invalid` (także zły podpis w firmware podpisanym) / `receive_failed` / `write_failed` / `no_ota_partition` / `no_memory` / `ota_begin_failed` / `ota_end_failed` / `set_boot_failed` |
| `POST /api/reboot` | tak | - | 200 `{"rebooting": true}` |
| `GET /` | nie | - | prosta strona HTML ze stanem (dla ludzi) |

Wspólne błędy ścieżek z tokenem: **500** `storage_failed` - token z przejęcia wstępnego był poprawny, ale zapis jego skrótu do NVS się nie udał; pudełko **nie** ma właściciela (przejęcie wstępne trwa do wygaśnięcia, można ponowić zapytanie). **401** `unauthorized` (brak albo zły token; nagłówek `WWW-Authenticate: Bearer`), **403** `unclaimed` - tylko gdy pudełko nie ma właściciela **ani przejęcia wstępnego**. W czasie przejęcia wstępnego (60 s po `POST /api/claim`) pudełko ma już „prawie właściciela”: zły albo brakujący token dostaje 401 `unauthorized`, nie 403. 503 `busy` - stos OpenThread nie oddał blokady w 3 s (ponowić po chwili); dotyczy też `GET /api/status`, który **nigdy nie zgłasza `has_dataset: false` tylko dlatego, że stos był zajęty**.

Błędy zgłaszane przez sam serwer HTTP, zanim zapytanie dotrze do obsługi: 404 `not_found` (nieznana ścieżka - także `GET /api/prove` z API 1), 405 `method_not_allowed` (znana ścieżka, inna metoda, np. `GET /api/thread/form`), a także 400 `bad_request`, 408 `request_timeout`, 411 `length_required`, 414 `uri_too_long`, 431 `header_too_large` (nagłówki ponad 1024 B), 500 `internal`, 501 `not_implemented`, 505 `http_version_not_supported`. Po 404 i 405 połączenie zostaje otwarte, po pozostałych serwer je zamyka.

`POST /api/thread/form` - pola treści (wszystkie opcjonalne; pusta treść = same wartości domyślne):

| Pole | Dozwolone | Brak albo `null` | Inaczej |
| --- | --- | --- | --- |
| `channel` | liczba całkowita 11-26 | kanał wybiera stos | 400 `invalid_channel` (także `"15"` jako tekst, `15.5`, `0`) |
| `network_name` | tekst 1-16 **bajtów** UTF-8 (np. 16 liter ASCII albo 8 liter „ż”) | `OpenThread-xxxx` | 400 `invalid_network_name` (także pusty tekst albo liczba) |
| `replace` | `true` / `false` | `false` | 400 `invalid_replace` |

Pudełko z datasetem bez `"replace": true` odpowiada 409 `dataset_exists`. Sprawdzenie, czy dataset jest, i jego podmiana zachodzą pod tą samą blokadą stosu OpenThread - zajęty stos daje 503 `busy`, nigdy nadpisanie istniejącej sieci. `role` w odpowiedziach `form` i `PUT` to rola tuż po (re)starcie Thread, zwykle jeszcze `detached` - na `leader`/`router`/`child` trzeba poczekać, odpytując `GET /api/status`.

Treści JSON (`PUT /api/thread/dataset`, `POST /api/thread/form`) o zagnieżdżeniu tablic i obiektów większym niż 4 są odrzucane jako 400 `invalid_json` przed parsowaniem (ochrona stosu zadania HTTP przed rekurencją cJSON).

`active_tlvs` to dataset w postaci TLV zapisany szesnastkowo - **ten sam format co `ot-ctl dataset active -x`** i to, co łącznik przekazuje kontrolerowi (`set_thread_dataset`). `PUT` przyjmuje tylko pełny dataset (klucz sieci, kanał, PAN ID, rozszerzony PAN ID, prefiks mesh-local, znacznik czasu); ten sam dataset co obecny daje `changed: false` i tylko upewnia się, że Thread działa. Inny dataset: Thread jest zatrzymywany, dataset podmieniany, Thread uruchamiany ponownie. `POST /api/thread/form` tworzy losowy dataset (OpenThread `otDatasetCreateNewNetwork`: losowy klucz, PAN ID, rozszerzony PAN ID, prefiks mesh-local; nazwa domyślnie `OpenThread-xxxx`, kanał wybrany przez stos, jeśli nie podano).

`GET /api/status` (przykład wartości):

```json
{
  "api": 2, "kind": "thread-br", "fw": "v0.6.0-12-gabc1234", "chip": "esp32c6",
  "id": "a1b2c3d4e5f6", "hostname": "m2s-radio-d4e5f6", "uptime_s": 3600,
  "reset_reason": "poweron", "claimed": true, "claim_pending": false, "claim_window_s": 0,
  "cert_sha256": "<64 hex>",
  "wifi": {"configured": true, "connected": true, "rssi": -58, "ip": "<adres IPv4>"},
  "thread": {"role": "leader", "has_dataset": true, "br_started": true, "channel": 15, "panid": 4660,
             "ext_panid": "1122334455667788", "network_name": "OpenThread-1234", "rloc16": 1024,
             "partition_id": 123456789, "leader_router_id": 1, "neighbors": 3, "children": 2,
             "routers": 2, "omr_prefix": "fdxx:xxxx:xxxx:1::/64"},
  "heap": {"free": 120000, "min_free": 90000},
  "ota": {"running": "ota_0", "pending_verify": false, "security_version": 1}
}
```

`channel`, `panid`, `ext_panid`, `network_name` są tylko przy `has_dataset: true`. `omr_prefix` jest **zawsze** obecny - pusty tekst `""`, gdy pudełko nie ogłasza prefiksu OMR (np. przed dołączeniem do sieci). `claimed` jest `true` także w czasie przejęcia wstępnego; wtedy `claim_pending: true`. `cert_sha256` - odcisk certyfikatu (tylko informacyjnie, patrz wyżej). `reset_reason`: `poweron`, `external`, `software`, `panic`, `int_wdt`, `task_wdt`, `wdt`, `deepsleep`, `brownout`, `other`. Gdy stos nie oddał blokady w 3 s, zamiast tej odpowiedzi jest 503 `busy`.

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

1. Pudełko bez właściciela otwiera **okno przejęcia na 15 minut od startu** (`claim_window_s` w `GET /api/status` i `GET /api/claim`; `claimed=0` w TXT). Okno otwiera też `unclaim yes` w konsoli (po restarcie), `claim-window` w konsoli i przycisk (jeśli włączony). Z przyciskiem i opcją `CONFIG_M2S_CLAIM_BUTTON_REQUIRED` (domyślna, gdy przycisk jest włączony) okno **nie** otwiera się samo po starcie - trzeba krótko nacisnąć przycisk (fizyczne potwierdzenie). Bez przycisku innego fizycznego potwierdzenia nie ma, więc wtedy zostaje okno po starcie.
2. **Pudełko, które ma sieć Thread (dataset), nie daje się przejąć**: `POST /api/claim` = 409 `has_network`. Przez API dataset może zapisać tylko właściciel, więc taki stan powstaje tylko przez konsolę (`ot dataset ...`), uszkodzenie wpisu z tokenem w NVS albo `unclaim` w starszym firmware. Wyjście: `unclaim yes` albo `factory-reset yes` w konsoli.
3. Łącznik przypina certyfikat z uzgodnienia TLS (patrz „Certyfikat TLS i przypinanie”), w tej sesji wysyła `POST /api/claim` i dostaje token. To **przejęcie wstępne** - trzymane tylko w RAM.
4. Łącznik w ciągu 60 s wykonuje dowolne zapytanie z tokenem (zalecane `GET /api/claim` i sprawdzenie `token_valid: true`). Pierwsze takie zapytanie zapisuje skrót SHA-256 tokenu w NVS i **dopiero po udanym zapisie** zatwierdza przejęcie; okno się zamyka. Nieudany zapis = 500 `storage_failed`, pudełko zostaje bez właściciela.
5. Przejęć wstępnych może być naraz 4, najwyżej jedno na klienta; klient to adres IPv4 albo **sieć /64** adresu IPv6 (host z IPv6 może zmieniać adres w obrębie swojej /64 - prywatne adresy tymczasowe - i zająłby inaczej wszystkie miejsca). Nowe `POST /api/claim` od tego samego klienta zastępuje jego poprzedni token (nie częściej niż co 5 s, inaczej 429 `rate_limited`). Wygrywa pierwsze zatwierdzone, pozostałe tokeny przepadają. Jeden host w LAN, który co chwilę wysyła `POST /api/claim`, nie zablokuje więc okna innym. Przejęcie wstępne wygasa po 60 s i nie przedłuża okna (token wydany tuż przed końcem okna da się jeszcze zatwierdzić w swoich 60 s). W czasie przejęcia wstępnego: `claimed` jest `true` (w TXT `claimed=1`), `claim_pending` jest `true`, a zapytania ze złym tokenem dostają 401 `unauthorized` (nie 403 `unclaimed`). Łącznik, który dostał 401 przy `claimed: true` i `claim_pending: true`, nie powinien uznawać tokenu za odrzucony na stałe - po 60 s przejęcie cudze wygasa albo zostaje zatwierdzone (wtedy `claim_pending: false`).
6. Token jest ważny do `unclaim yes`, przytrzymania przycisku, `factory-reset yes` albo wgrania z kasowaniem pamięci. Restart i OTA go nie usuwają. Łącznik powinien trzymać token w swojej kopii zapasowej - bez niego odzyskanie dostępu wymaga fizycznego dostępu do pudełka. Token przechodzi wyłącznie wewnątrz sesji TLS z przypiętym certyfikatem.

**Zwolnienie pudełka kasuje jego sieć Thread.** `unclaim yes` w konsoli i przytrzymanie przycisku przez 5 s zatrzymują Thread, kasują trwałe dane OpenThread (dataset z kluczem sieci, tablice), usuwają token i restartują pudełko z otwartym oknem przejęcia. Bez tego nowy właściciel (albo ktokolwiek w LAN w czasie okna) dostałby klucz sieci przez `GET /api/thread/dataset`. Skutek dla użytkownika: urządzenia Thread działają dalej tylko wtedy, gdy w sieci jest inny router graniczny albo router Thread; jeśli pudełko było jedynym, po zwolnieniu urządzenia zostają bez sieci, dopóki łącznik nie przejmie pudełka ponownie i nie wgra datasetu z kopii (`PUT /api/thread/dataset`, ten sam dataset = ta sama sieć, bez ponownego parowania). Łącznik trzyma dataset w swojej kopii zapasowej. Gdy stos Thread jest zajęty, zwolnienie nic nie zmienia i trzeba je powtórzyć; gdy samo kasowanie danych OpenThread się nie uda, pudełko z powrotem włącza Thread i IPv6 (sieć działa dalej, token zostaje) i zgłasza błąd - nie zostaje bez sieci do odłączenia zasilania. `factory-reset yes` kasuje całą partycję NVS (w niej także dane OpenThread), więc daje ten sam skutek plus utratę Wi-Fi.

Gdy łącznik dostanie 409 `already_claimed` dla pudełka, którego nie zna, powinien pokazać w panelu: „pudełko ma innego właściciela - podłącz je do komputera i wpisz `unclaim yes` w konsoli (to skasuje też jego sieć Thread)”.

Przeniesienie sieci z dongla USB **bez ponownego parowania urządzeń**: przejąć pudełko (świeże albo zwolnione - bez sieci), `PUT /api/thread/dataset` z datasetem z `otbr` (`data/otbr/dataset-active.txt` albo `ot-ctl dataset active -x`), poczekać na rolę `child`/`router`/`leader`, zatrzymać `otbr`. Pudełko z tym samym datasetem dołącza do istniejącej sieci jako kolejny router (dwa routery graniczne w jednej sieci Thread to normalna sytuacja), a po zatrzymaniu `otbr` przejmuje jego rolę. Nowa sieć: `POST /api/thread/form`, a zwrócony dataset przekazać kontrolerowi.

### Model zagrożeń

- **Transport: HTTPS z certyfikatem pudełka przypiętym w łączniku.** Kto podsłuchuje ruch w sieci lokalnej (zna hasło Wi-Fi, ma kopię ruchu z przełącznika), widzi tylko szyfrogram - tokenu i datasetu nie odczyta. Kto podszywa się pod pudełko (ogłoszenie mDNS z cudzym `id`, przejęty adres IP, pośrednik kończący TLS własnym certyfikatem), nie dostaje od łącznika żadnego zapytania: odcisk jest sprawdzany po uzgodnieniu TLS, przed wysłaniem czegokolwiek. Pośrednik przekazujący surowe TCP do prawdziwego pudełka widzi tylko szyfrogram, a pudełko i tak odrzuca zapytania z jego adresem w `Host`.
- **Zaufanie przy pierwszym kontakcie zostaje.** Kto w chwili przejęcia podszyje się w sieci lokalnej pod pudełko w oknie przejęcia (fałszywe ogłoszenie mDNS z tym samym `id` i własnym certyfikatem), dostanie token zamiast pudełka - łącznik przypnie wtedy jego certyfikat. Skutek jest widoczny (prawdziwe pudełko zostaje bez właściciela, a łącznik nie może nim sterować) i nie daje klucza żadnej istniejącej sieci (pudełko w oknie przejęcia nie ma sieci Thread), ale napastnik, któremu łącznik potem wgra dataset (np. „Wgraj sieć z kopii bramki”), dostałby klucz sieci. Ochrona: porównać odcisk w okienku przejęcia z konsolą pudełka (`status`) - opcjonalne, opisane w panelu i w dokumentacji. Naiwnego pośrednika kończącego TLS łącznik wykrywa sam (`cert_sha256` w odpowiedzi ≠ certyfikat połączenia); zręczny poprawi i to pole.
- **Ktoś w LAN bez tokenu** może: czytać `GET /api/status` i TXT (nazwa sieci Thread, rozszerzony PAN ID, kanał, rola - te dane i tak rozgłasza `_meshcop._udp` i sama sieć Thread; odcisk certyfikatu), zobaczyć, że pudełko istnieje, i atakować dostępność: zajmować sesje TLS (najwięcej 2, najdawniej używana jest zamykana przy nowym połączeniu - łącznik wtedy łączy się ponownie), zalewać uzgodnieniami TLS (każde to kilkaset ms obliczeń ECC pudełka), ogłaszać fałszywe adresy w mDNS (łącznik ich nie przyjmie, ale ponawia sprawdzenie co 5 min), zakłócać Wi-Fi. **Nie może**: odczytać klucza sieci Thread, zmienić datasetu, utworzyć nowej sieci, wgrać firmware, zrestartować pudełka, przekierować łącznika na inny adres.
- **Strony w przeglądarce (DNS rebinding, CSRF):** strona z Internetu otwarta na komputerze w LAN mogłaby wysyłać zapytania do pudełka (przeglądarka zatrzyma się zwykle już na certyfikacie samopodpisanym). Przy DNS rebinding przeglądarka wysyła `Host` z nazwą domeny napastnika - pudełko odrzuca to (421 `bad_host`), bo przyjmuje tylko swój adres IP i nazwę `.local`. Zapytanie z obcej strony bez rebindingu (np. formularz `POST /api/claim` na adres IP) niesie `Origin` tej strony - odrzucane (403 `bad_origin`). Odpowiedzi nie mają nagłówków CORS, więc przeglądarka i tak nie pokaże ich obcej stronie.
- **Wyścig o przejęcie:** w oknie przejęcia każdy w LAN może przejąć pudełko bez właściciela jako pierwszy. Skutek jest widoczny (łącznik dostaje `already_claimed` i to zgłasza), a pudełko w oknie **nigdy nie ma sieci Thread** (świeże albo zwolnione - zwolnienie kasuje sieć; pudełko z siecią odmawia przejęcia, 409 `has_network`), więc napastnik nie dostaje klucza istniejącej sieci. Zablokowanie okna wieloma `POST /api/claim` nie działa ani z jednego adresu, ani z rotowanych adresów IPv6 jednej sieci /64 (jedno miejsce na klienta, limit 5 s, przejęcie wstępne nie przedłuża okna); napastnik z wieloma adresami IPv4 albo sieciami /64 w LAN może zająć 4 miejsca - wtedy pomaga ponowienie po 60 s albo przycisk. Grupowanie po /64 ma koszt: wszystkie hosty łączące się z tej samej /64 (adresy link-local `fe80::/64` albo globalny prefiks domowej sieci) dzielą jedno miejsce, więc napastnik w LAN, który co 5 s ponawia przejęcie po IPv6, może utrudniać przejęcie łącznikowi łączącemu się po IPv6 z tej samej /64 (łącznik ma przez 5 s po swoim przejęciu gwarancję, że nikt go nie zastąpi). Łącznik łączy się adresem IPv4 z mDNS i ma własne miejsce. Adresy IPv4 (`::ffff:a.b.c.d`) i IPv6 są zawsze różnymi klientami, także IPv6 z zerową /64. Okno można skrócić albo wyłączyć (`CONFIG_M2S_CLAIM_WINDOW_MIN=0`: okno otwiera tylko konsola albo przycisk), a z przyciskiem fizyczne potwierdzenie jest domyślne (`CONFIG_M2S_CLAIM_BUTTON_REQUIRED`).
- **Fizyczny dostęp do pudełka = pełny dostęp (poza zakresem ochrony):** konsola szeregowa ma `unclaim`, `factory-reset` i polecenia OpenThread (`ot networkkey`, `ot dataset active -x` wypisują klucz, `ot dataset ...` może zapisać dataset bez właściciela - przejęcie przez sieć i tak jest wtedy zablokowane). Flash nie jest szyfrowany; NVS zawiera hasło Wi-Fi, skrót tokenu, dataset i **klucz prywatny TLS** w postaci jawnej - kto odczyta flash, może podszyć się pod pudełko z jego certyfikatem. Bootloader nie sprawdza podpisu (bez Secure Boot), więc przez port szeregowy da się wgrać dowolny obraz.
- Token jest losowy (256 bitów z generatora sprzętowego `esp_fill_random`), w NVS jest tylko jego skrót SHA-256, porównanie skrótów w stałym czasie (także ze wszystkimi przejęciami wstępnymi naraz, bez wczesnego wyjścia).
- **OTA bez podpisu (domyślnie):** pudełko sprawdza nagłówek obrazu (układ, nazwa projektu, numer bezpieczeństwa - łatwe do podrobienia) i poprawność obrazu (`esp_ota_end`), więc **kto ma token, może wgrać dowolny firmware** i na stałe przejąć pudełko (także po ponownym przejęciu). Token daje i tak klucz sieci Thread, ale wgrany firmware może np. ukrycie przekazywać ruch dalej. Z podpisem (niżej) wgrać przez sieć da się tylko obraz podpisany kluczem właściciela. Powrót do poprzedniej wersji: patrz „Nadzór”.
- **Zablokowanie właściciela przez obraz z obcym podpisem (firmware niepodpisany):** gdyby niepodpisany firmware przyjął obraz podpisany cudzym kluczem, od tej chwili przez OTA przechodziłyby już tylko obrazy z tym kluczem - właściciel mógłby wrócić tylko przez port szeregowy. Dlatego pudełko odrzuca obraz, którego tryb podpisu różni się od działającego firmware (400 `signature_mode_mismatch`; blok podpisu rozpoznawany po bajcie 0xE7, wersji 2/3 i CRC32 w ostatnim sektorze 4 KB). To zamyka tylko najprostszą drogę: kto ma token, nadal może wgrać własny niepodpisany firmware, który robi cokolwiek (patrz punkt wyżej) - przed tym chroni dopiero budowa z podpisem.
- Treść JSON jest ograniczona do 1023 B i zagnieżdżenia 4 przed parsowaniem, więc nawet właściciel tokenu nie przepełni stosu zadania HTTP rekurencją cJSON.

### Podpisane obrazy OTA (opcja budowy)

Domyślnie wyłączone - włącza je dopiero klucz podany przy budowie. O tym, czy i kto trzyma klucz, decyduje właściciel projektu; w repozytorium nie ma i nie będzie żadnego klucza.

**Anty-rollback.** Każdy obraz niesie numer bezpieczeństwa (`CONFIG_M2S_FW_SECURITY_VERSION`, domyślnie 1) w opisie `m2s_fw_desc_t` zaraz po `esp_app_desc_t` (sekcja `.rodata_custom_desc`, offset 288 w pliku, znacznik `M2SV`). Przy `POST /api/ota` pudełko - zanim cokolwiek skasuje - wymaga numeru nie mniejszego niż numer działającego firmware i niż najwyższy potwierdzony numer w NVS (`m2s`/`fw_minsec`, podnoszony tylko w górę, gdy działający obraz jest potwierdzony; inaczej 400 `version_too_old`, obraz bez opisu: 400 `no_security_version`). Numer podnosi się w wydaniu, które poprawia błąd bezpieczeństwa: starsze, podatne obrazy - także poprawnie podpisane - przestają być przyjmowane. Ograniczenia: dotyczy tylko OTA (bootloader numeru nie sprawdza; anty-rollback ESP-IDF z wypalaniem eFuse celowo pominięty), wgranie przez USB omija kontrolę, `factory-reset yes` kasuje zapis w NVS (zostaje próg działającego firmware), a automatyczny powrót do poprzedniej wersji przy nieudanym potwierdzeniu nowego obrazu nadal działa (to bootloader). Numer widać w `GET /api/status` (`ota.security_version`) i w `status` konsoli.

Co robi: `M2S_SIGNING_KEY=/ścieżka/poza/repo/m2s-signing.pem ./radio-firmware/build-docker.sh <katalog>` montuje klucz tylko do odczytu w kontenerze i dodaje `CONFIG_SECURE_SIGNED_APPS_NO_SECURE_BOOT`, `CONFIG_SECURE_SIGNED_ON_UPDATE_NO_SECURE_BOOT` i podpisywanie obrazów przy budowie (schemat Secure Boot V2 z RSA-3072, ustawiony jawnie w skrypcie; rozstrzygnięcie opcji dla C6 i C5 sprawdzone przez `idf.py set-target`, podpisanego obrazu jeszcze nie zbudowano). Skrypt odmawia klucza leżącego w repozytorium albo w katalogu wyjściowym, sprawdza, że opcja trafiła do `sdkconfig`, a w `version.txt` dopisuje `signed`. Działający podpisany firmware przy `POST /api/ota` sprawdza podpis nowego obrazu kluczem publicznym z bloku podpisu **obecnego** obrazu; obraz bez podpisu albo podpisany innym kluczem kończy się 400 `image_invalid`. Bootloader podpisu nie sprawdza (to wymagałoby Secure Boot z nieodwracalnym wypaleniem eFuse - celowo pominięte).

Co musi zrobić właściciel:

1. Wygenerować klucz na zaufanym komputerze, poza repozytorium, np. w obrazie ESP-IDF: `docker run --rm -v "$HOME/m2s-keys:/k" espressif/idf:release-v5.5 espsecure.py generate_signing_key --version 2 --scheme rsa3072 /k/m2s-signing.pem` (albo `openssl genrsa -out m2s-signing.pem 3072`).
2. Przechowywać go offline (zaszyfrowany nośnik, menedżer haseł) z co najmniej jedną kopią zapasową. Utrata klucza = każde pudełko z podpisanym firmware da się zaktualizować już tylko przez port szeregowy (wgranie z kasowaniem, potem ponowne przejęcie). Wyciek klucza = każdy z tokenem może znów wgrać dowolny obraz; wymiana klucza też wymaga wgrania przez port szeregowy.
3. Budować podpisane wydania lokalnie z `M2S_SIGNING_KEY` i dopiero gotowy katalog wyjściowy publikować: na stronie wgrywania (obraz strony powstaje na jej hoście, nie w GitHub Actions) i jako pliki `-ota.bin` wydania. Klucza nie umieszczać w sekretach CI, chyba że właściciel świadomie tak zdecyduje.
4. Pierwszy podpisany obraz wgrać przez stronę wgrywania albo esptool - przez OTA się nie da: pudełko z niepodpisanym firmware odrzuca obraz podpisany (`signature_mode_mismatch`, ochrona przed zablokowaniem właściciela opisana w modelu zagrożeń), a z podpisanego nie da się przez OTA wrócić do niepodpisanego. Wydania podpisane i niepodpisane trzeba więc publikować osobno albo zdecydować się na jedną drogę.

## Konsola szeregowa

115200 bodów, linia zakończona Enter (pudełko nie odsyła znaków; terminal z lokalnym echem). Polecenia:

| Polecenie | Działanie |
| --- | --- |
| `help` | lista poleceń |
| `status` | wersja, id, Wi-Fi, Thread, właściciel, okno przejęcia, numer bezpieczeństwa i tryb podpisu OTA, odcisk certyfikatu TLS (do porównania z panelem przy przejęciu) albo opis błędu certyfikatu i informacja, że API HTTPS jest wyłączone |
| `wifi "nazwa" ["hasło"]` | ustawia Wi-Fi (zapis po udanym połączeniu) |
| `wifi-forget` | usuwa dane Wi-Fi |
| `unclaim yes` | zwalnia pudełko: kasuje sieć Thread (dataset z kluczem) i token, restart z otwartym oknem przejęcia; samo `unclaim` tylko pyta o potwierdzenie |
| `claim-window` | otwiera okno (gdy pudełko nie ma właściciela); ostrzega, jeśli pudełko ma sieć Thread - wtedy przejęcie i tak jest zablokowane |
| `reboot` | restart |
| `factory-reset yes` | kasuje partycję NVS (Wi-Fi, token, sieć Thread, klucz i certyfikat TLS - po restarcie powstaje nowy) i restartuje |
| `ot <polecenie>` | polecenie OpenThread CLI, np. `ot state`, `ot dataset active`, `ot router table` |

Ten sam port obsługuje ramki Improv - rozpoznawane po nagłówku `IMPROV`, więc nie przeszkadzają konsoli.

## Nadzór

- Watchdog zadań z restartem (`CONFIG_ESP_TASK_WDT_PANIC`, 20 s); zadanie nadzoru jest pod watchdogiem.
- Co 5 s sprawdzenie, czy zadanie OpenThread oddaje blokadę; dwa kolejne braki (po 8 s) = restart.
- Wi-Fi: ponawianie połączenia z odstępem do 60 s; Thread nie zależy od Wi-Fi.
- Dioda (jeśli włączona): szybkie miganie / czerwony - brak danych Wi-Fi; wolne miganie / żółty - łączenie z Wi-Fi; podwójne mignięcie / niebieski - Wi-Fi działa, pudełko poza siecią Thread; świeci / zielony - wszystko działa.
- Przycisk (jeśli włączony, `CONFIG_M2S_CLAIM_BUTTON`, wciśnięty = stan niski, próbkowanie co 100 ms): krótkie naciśnięcie (do 3 s) otwiera okno przejęcia pudełka bez właściciela; przytrzymanie 5 s = `unclaim yes`. Na płytkach DevKit przycisk BOOT (C6: GPIO9, C5: GPIO28) nadaje się, byle nie trzymać go przy włączaniu zasilania (tryb programowania).
- Po OTA nowy obraz jest w stanie „czeka na sprawdzenie”. Awaria, watchdog albo restart w tym stanie = bootloader wraca do poprzedniej wersji. Reguła potwierdzenia (sprawdzana co 5 s, `m2s_ota_decide`, testy na komputerze):
  - nic przed upływem `CONFIG_M2S_OTA_MIN_UPTIME_S` (60 s) od startu;
  - zawsze wymagane: stos OpenThread oddał blokadę w ostatniej próbie i serwer HTTP działa;
  - Wi-Fi ustawione: potwierdzenie, gdy Wi-Fi ma adres IPv4 i (od startu było zapytanie z poprawnym tokenem właściciela albo Wi-Fi jest połączone bez przerwy od `CONFIG_M2S_OTA_SOAK_S`, 180 s). Bez tego po `CONFIG_M2S_OTA_VERIFY_MIN` (10 min) od startu - powrót do poprzedniej wersji (np. nowy firmware nie łączy się z Wi-Fi). Jeśli w tym czasie po prostu nie działa punkt dostępowy, pudełko wraca do poprzedniej wersji, która jest już potwierdzona - pętli nie ma, a aktualizację można powtórzyć;
  - Wi-Fi nieustawione: potwierdzenie po 180 s pracy (sieci nie ma, więc nie ma na co czekać - takie pudełko nie wraca w kółko do starego obrazu);
  - brak poprawnej poprzedniej wersji (np. pierwsza partycja wyczyszczona): obecna zostaje i jest potwierdzana.
  Łącznik po OTA powinien wykonać zapytanie z tokenem (np. `GET /api/claim`), żeby potwierdzenie przyszło po 60 s, a nie po 180 s.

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
- Pobierane przy budowie (nie ma ich w repozytorium): `espressif/mdns` 1.16.0 i `espressif/led_strip` 3.1.1 (oba Apache-2.0); w rodzaju `zigbee-ncp` także `espressif/esp-zigbee-lib` 2.0.5 (stos Zigbee w postaci binarnej, Apache-2.0 według pliku `LICENSE` komponentu; pobierany przez komponent `zigbee-components/m2s_zigbee`, tylko w tym rodzaju).
- Budowa sterownika `m2s-ncp` w łączniku wzorowana na sterowniku zigpy-ziggurat (Apache-2.0); żaden plik nie jest skopiowany.
- Kolejność startu i konfiguracja OpenThread wzorowane na przykładzie ESP-IDF `examples/openthread/ot_br` (CC0) i `espressif/esp-thread-br` (Apache-2.0); żaden plik nie jest skopiowany. Serwer WWW/REST z `esp-thread-br` (`esp_ot_br_server`) nie jest używany - jego REST (`/node/dataset/active` itd.) nie ma uwierzytelniania, a zwraca klucz sieci.
- Protokół Improv zaimplementowany od zera według opisu na `improv-wifi.com/serial` i zachowania klienta `improv-wifi/sdk-serial-js`.
- Uwaga: Apache-2.0 jest zgodna z GPL-3.0, ale nie z GPL-2.0-only; gotowy obraz firmware łączy nasz kod z kodem Apache-2.0 i binarnymi bibliotekami Espressifa, więc przy rozpowszechnianiu obrazów nasz kod korzysta z opcji „or later” (GPL-3.0). Do ewentualnej konsultacji przy wydaniu.

## Pierwszy test na płytce

Po kolei; każdy krok zapisać jako „sprawdzone” albo z opisem błędu.

1. Wgrać `m2s-thread-br-esp32c6.bin` (albo C5) z kasowaniem. W konsoli (115200) widać: wersję, `id`, `brak certyfikatu TLS - tworzenie nowego klucza`, `odcisk certyfikatu (SHA-256): …`, ostrzeżenie o braku Wi-Fi, `brak sieci Thread`, `API HTTPS na porcie 443`, `konsola gotowa`. Zmierzyć czas od startu do odcisku (generowanie klucza). Po restarcie odcisk ten sam, bez tworzenia klucza. Odporność na błędy (raz, na płytce testowej): zmienić jeden bajt wpisu `tls` (np. `nvs_partition_gen` albo program testowy) - po restarcie `status` pokazuje błąd odczytu, API HTTPS nie działa, a odcisk po przywróceniu wpisu jest ten sam. Brak restartów w pętli (`reset_reason`). Na C5: w dzienniku widać PSRAM (albo jego brak - start mimo to).
2. Improv: stroną z ESP Web Tools (manifest z tego katalogu) albo stroną `improv-wifi.com` - lista sieci, podanie hasła, wynik „połączono” i adres. Sprawdzić też złe hasło: błąd, a po restarcie pudełko nie ma zapisanych złych danych.
3. Konsola: `status`, `wifi "..." "..."`, `ot state`. Echo nie pokazuje hasła; w dzienniku nie ma hasła ani nazwy sieci.
4. mDNS z serwera: `avahi-browse -rt _m2s-radio._tcp` - TXT jak w tabeli; `getent hosts m2s-radio-xxxxxx.local` albo `avahi-resolve`.
5. API bez tokenu: `curl -k https://<pudełko>/api/status` (`-k`: certyfikat samopodpisany); `GET /api/thread/dataset` = 403 `unclaimed`; `curl http://<pudełko>/` nie działa (brak HTTP). Odcisk: `openssl s_client -connect <pudełko>:443 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256` = odcisk z konsoli = `cert_sha256`. Czas uzgodnienia: `curl -k -o /dev/null -w '%{time_appconnect}\n' https://<pudełko>/api/status` (kilka razy, także w czasie ruchu Thread). Host i Origin: `curl -k -H "Host: example.com" https://<pudełko>/api/status` = 421 `bad_host`; `curl -k -H "Origin: https://example.com" ...` = 403 `bad_origin`; `curl -k https://m2s-radio-xxxxxx.local/api/status` = 200; to samo przez adres IPv6 link-local (`curl -k -g "https://[fe80::...%eth0]/api/status"`). Trzy równoczesne połączenia `openssl s_client` - trzecie zamyka najstarsze, pudełko nie restartuje się; `heap.min_free` przed i po.
6. Przejęcie: `POST /api/claim` → token; drugie `POST /api/claim` z tego samego hosta przed 5 s = 429, po 5 s nowy token (stary przestaje działać); `GET /api/claim` z tokenem → `token_valid: true`; TXT `claimed=1`; kolejne `POST /api/claim` = 409 `already_claimed`; po restarcie pudełka token nadal działa, okno zamknięte. Przejęcie z panelu: odcisk w okienku = odcisk z konsoli; po OTA i po `unclaim yes` odcisk bez zmian, po `factory-reset yes` nowy, a panel pokazuje „inny certyfikat niż przy przejęciu” i przy ponownym przejęciu prosi o odcisk z konsoli.
6a. Zwolnienie: po utworzeniu sieci (krok 7) `unclaim yes` w konsoli → restart, `ot dataset active` pusty, `ot state` = `disabled`, okno otwarte, TXT bez `net`/`xp`/`ch`; `POST /api/claim` działa. Sieć wgrana z konsoli (`ot dataset init new`, `ot dataset commit active`) na pudełku bez właściciela → `POST /api/claim` = 409 `has_network`. Wariant z przyciskiem: krótkie naciśnięcie otwiera okno, przytrzymanie 5 s zwalnia pudełko.
7. Wariant A (próba, bez ruszania działającej sieci): `POST /api/thread/form` z kanałem innym niż sieć domowa; rola `leader` w ok. 10 s; `_meshcop._udp` widoczne w `avahi-browse`. Na serwerze: `ip -6 route` pokazuje trasę do prefiksu OMR przez adres link-local pudełka (wymaga `accept_ra=2` i `accept_ra_rt_info_max_plen=64`; przy NetworkManagerze sprawdzić, czy on przyjmuje opcję trasy z RA). `ping` adresu OMR pudełka z serwera.
8. Wariant B (przeniesienie, gdy A działa): `PUT /api/thread/dataset` z datasetem z `otbr`, rola `router`/`child`, potem zatrzymanie `otbr` i sterowanie gniazdkiem z panelu. Kontroler Matter na Linuksie bez `otbr` musi odnowić sesje z urządzeniami (CASE przez trasę z RA).
9. Wi-Fi off: wyłączyć AP na 2-3 min - pudełko zostaje w roli w sieci Thread (konsola `ot state`), po powrocie AP łączy się samo, urządzenia znów osiągalne z serwera.
10. Stabilność jednego radia (punkt 4.0 planu): kilka godzin pracy z 2-3 urządzeniami, co kilka minut `GET /api/thread/diagnostics` - przyrost `tx_retry`, `tx_direct_max_retry_expiry`, `rx_err_*`, zmiany ról w `mle_counters`, `heap.min_free`; porównać czasy odpowiedzi gniazdka z donglem USB.
11. OTA: zbudować drugą wersję, `curl -k -X POST -H "Authorization: Bearer <token>" -H "Content-Type: application/octet-stream" --data-binary @m2s-thread-br-esp32c6-ota.bin https://<pudełko>/api/ota` → nowa `fw` w TXT, `ota.running` zmienia partycję, `pending_verify: true` przez co najmniej 60 s; po zapytaniu z tokenem potwierdzenie ok. 60 s od startu, bez zapytań po 180 s, potem `pending_verify: false`. Restart (`reboot` w konsoli) przed potwierdzeniem → pudełko wraca do poprzedniej wersji. Próba wgrania obrazu dla złego układu → 400 `wrong_chip`. Anty-rollback: obraz zbudowany z `CONFIG_M2S_FW_SECURITY_VERSION=2` → działa, po potwierdzeniu `status` pokazuje najwyższy potwierdzony 2; potem obraz z numerem 1 → 400 `version_too_old` bez kasowania partycji. Firmware niepodpisany i obraz podpisany → 400 `signature_mode_mismatch`. Wersja podpisana: obraz niepodpisany → 400 `signature_mode_mismatch`, podpisany innym kluczem → 400 `image_invalid`; podpisany właściwym → działa.
12. Restart zasilania: Wi-Fi, rola Thread, token i dataset wracają bez ingerencji.
