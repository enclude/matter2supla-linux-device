# Plan: koordynator Zigbee na ESP32 sterowany przez Wi-Fi

Stan na 2026-12-19. Na ESP32-C5 sprawdzono przejęcie sieci, kilkugodzinną pracę, sparowanie pilota E1743 przy koordynatorze i odbiór gestów także przez żarówkę. Osobną próbą pozostaje pierwsze dołączenie przez router. [Stan realizacji](#stan-realizacji). Uzasadnienie i źródła: [studium](zigbee-koordynator-na-esp.md).

## Cel

Radio Zigbee jako pudełko ESP32 w sieci Wi-Fi, bez urządzeń USB przy serwerze, działające pewnie także dla urządzeń na baterii (piloty, czujniki) i przy dołączaniu przez routery (żarówki).

## Dlaczego zmiana

Wycofane pudełko Zigbee (`zigbee-rcp`) przesyłało przez Wi-Fi ramki radia, a stos Zigbee (Ziggurat) działał na serwerze. Sprawdzone na sprzęcie 2026-12-18:

- sterowanie żarówką działa (mediana ok. 330 ms, po USB ok. 120 ms),
- pilot IKEA E1743 nie dał się sparować: bezpośrednio przy radiu odpowiedź na dołączenie nie trafia w okno czasowe urządzenia, przez żarówkę dołączanie odrzuca sam Ziggurat (błąd po jego stronie),
- łącze do pudełka zrywa się, w czasie parowania kilka razy w ciągu pół godziny,
- aktualizacja pudełka przez panel nie powiodła się przy aktywnym łączu radia,
- pomiar 2 h 10 min na Raspberry Pi bramki (od 09:51, polecenie do żarówki co 30 s): pierwsza godzina 107 ze 107 poleceń, cały pomiar 190 ze 193 (mediana 332 ms, p95 1,4 s, najdłuższe 8,1 s), odczyt ustawień 19 z 26, żarówka niedostępna w 59 z 252 próbek. W drugiej godzinie Ziggurat zapisał 19 razy „RCP unresponsive after 4 consecutive command timeouts”, 18 razy „RCP link failed”, 13 razy reset radia, 25 nieudanych nadań do żarówki i 2 razy zakończył się sam („RCP link lost, exiting”); łącze zrywało się co kilka minut,
- całodzienny podgląd obok (`monitor-day`): pudełko Thread przez cały czas liderem z dwójką dzieci, urządzenia Matter dostępne - kłopot dotyczył łącza radia Zigbee przez Wi-Fi, nie sieci domowej ani hosta.

Przyczyna: przez Wi-Fi idą ramki, które muszą trafić w okna rzędu milisekund.

## Decyzje właściciela (2026-12-18)

- Koordynatorem Zigbee zostaje ESP32; do bramki dochodzi tylko komunikacja ESP32 - bramka, nie ramki Zigbee.
- Wzorzec, że to możliwe: Z2S_Library (pojedynczy ESP32-C6 jako stabilny koordynator z Wi-Fi).
- Przejęcie istniejącej sieci nie jest wymagane - wszystko można sparować ponownie.
- Opóźnienia rzędu setek milisekund w sterowaniu są akceptowane.

## Kształt rozwiązania

- **Na układzie:** cały stos Zigbee poniżej obsługi typów urządzeń - radio, sieć, szyfrowanie, dołączanie, odpytywanie urządzeń uśpionych, trasowanie. Stos Espressifa (esp-zigbee-sdk 2.x).
- **W łączniku:** rozpoznawanie i obsługa urządzeń bez zmian (`zha`, `zha-quirks`, `zigbee_model.py`), przez nowy sterownik radia dla `zigpy`.
- **Przez Wi-Fi:** własny protokół po TLS - gotowe komunikaty aplikacyjne w obie strony, zdarzenia (dołączenie, opuszczenie), polecenia (otwarcie sieci, informacje o sieci, kopia). Limity czasu ustalamy sami.
- **Pudełko:** nowy rodzaj `zigbee-ncp` na dotychczasowym szkielecie pudełka (HTTPS, przypięty certyfikat, mDNS, OTA, przejęcie).
- **Nie robimy:** obsługi typów urządzeń na układzie (jak w Z2S) - oznaczałaby pisanie od nowa tego, co daje `zha-quirks`. Z Z2S bierzemy wiedzę, nie kod (brak licencji części Zigbee).

## Etapy i bramki decyzyjne

### Etap 0 - próba na gotowym firmware (bez pisania kodu)

1. Wgrać na wolną płytkę ESP32-C6 gotowy koordynator jednoukładowy z Wi-Fi (Z2S w wersji samodzielnej albo przykład z esp-zigbee-sdk 2.x z dołożonym Wi-Fi).
2. Sparować pilot IKEA E1743 i żarówkę Adeo ZBEK-5; pilot także przez żarówkę jako pośrednika.
3. Obciążyć Wi-Fi ruchem i mierzyć przez kilka godzin: udane dołączenia, zgubione polecenia pilota, restarty, dostępność żarówki.

**Bramka:** jeden układ wystarcza albo potrzebne dwa (S3 do Wi-Fi + C6/H2 do Zigbee po UART).

### Etap 1 - most komunikatów po USB i szkic sterownika

1. Firmware minimalne: stos Zigbee na układzie, surowe komunikaty aplikacyjne i zdarzenia przez port szeregowy.
2. Sterownik radia dla `zigpy` (11 metod `ControllerApplication`), na razie po USB.
3. Sprawdzić w SDK 2.x: surowe komunikaty w obie strony (także ZDO i te, które stos obsługuje sam), grupy i powiązania koordynatora.

**Bramka:** `zha` w łączniku obsługuje pilot i żarówkę przez ten sterownik.

### Etap 2 - protokół pudełka przez Wi-Fi

1. Rodzaj pudełka `zigbee-ncp`: trwałe połączenie TLS dla zdarzeń, bufor zdarzeń na czas zerwania Wi-Fi, uzgodnienie stanu po ponownym połączeniu.
2. Sieć Zigbee działa dalej na układzie, gdy Wi-Fi albo serwer znikną.
3. OTA pudełka także przy aktywnym połączeniu.
4. Kopia sieci pudełka (klucz, PAN, liczniki ramek, tablica urządzeń) - o ile SDK na to pozwala; inaczej wymiana płytki oznacza ponowne parowanie i trzeba to napisać wprost.
5. Panel, kreator, strona wgrywania, dokumentacja.

**Bramka:** kilkudniowa praca na RPi bez zerwań widocznych dla użytkownika; parowanie urządzeń na baterii i przez routery działa.

### Etap 3 - przejście

1. Ponowne sparowanie wszystkich urządzeń Zigbee na nowym pudełku.
2. Wycofanie `zigbee-rcp` przez Wi-Fi (zostaje najwyżej jako opcja po USB) i ostrzeżeń o nim ze strony wgrywania i kreatora.

## Do sprawdzenia przed etapem 1

- Czy stos 2.x udostępnia surowe komunikaty aplikacyjne tak, jak wymaga `zigpy`.
- Współdzielenie radia Wi-Fi i 802.15.4 na jednym układzie przy stałym nasłuchu koordynatora.
- Odczyt i zapis licznika ramek sieci oraz tablicy urządzeń (kopia pudełka).
- Zużycie pamięci na C6 i C5; czy C5 jest realnie wspierany.
- Warunki licencji biblioteki binarnej stosu przy naszym GPL-2.0-or-later (studium: jak przy bibliotece OpenThread w dzisiejszym pudełku - potwierdzić w tekście licencji).

## Stan przejściowy

Do 2026-12-18: urządzenia Zigbee zasilane z sieci mogły działać przez `zigbee-rcp` po Wi-Fi; urządzenia na baterii i parowanie wymagały radia po USB. Od 2026-12-18 nowym wyborem jest pudełko z koordynatorem; `zigbee-rcp` zostaje tylko dla instalacji, które już go używają.

## Stan realizacji

Decyzje właściciela do realizacji (2026-12-18): płytka ESP32-C5 z bramki testowej od razu (Zigbee może nie działać w trakcie, żarówkę wolno sparować ponownie), bez etapu 0 (od razu własny firmware na esp-zigbee-sdk), etapy 1-3 bez czekania na bramki, ale z uczciwą oceną każdej, wycofanie `zigbee-rcp` od razu (kod zostaje, `ot_rcp` po USB z Ziggurat zostaje wspierany).

| Punkt | Stan |
| --- | --- |
| [Ponowne skojarzenie na 2.1.1](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#ponowne-skojarzenie-na-211) | 2026-12-23, 0.15.0. Warianty z kluczami Zigbee2MQTT ponawiają klucz sieci. Próbna wersja na ESP32-C5 sparowała żarówkę i pilot IKEA. Wersję z repozytorium sprawdzono budową i atrapą stosu. XIAO ESP32-C6 bez próby na sprzęcie. Obrazy OTA obu wariantów są dołączane do wydania. |
| [Czujnik ruchu eWeLink MS01](../instrukcja/zigbee.md#czujnik-ruchu-ewelink-ms01) | Od 0.15.0 rozpoznanie po stanie strefy. Od 0.15.2 kanał ruchu także przed pierwszym raportem IAS. Testy z atrapami, bez sprzętu. |
| [Ponowienie rozpoznawania po wybudzeniu](../instrukcja/zigbee.md#gdy-parowanie-trwa-zbyt-długo) | 0.13.1 (`5c5c0b1`, `6169dce`, `b558df9`): świeży sygnał wznawia nieukończone rozpoznanie bez przerywania aktywnej próby, panel pokazuje ponowienie, logi rozróżniają JOIN, AUTH, ANNCE i zdarzenia z kolejki. Sprawdzone w symulacji zigpy/ZHA z atrapą radia; próba nowej wersji na sprzęcie pozostaje do wykonania. Historyczne wyniki E1743 na 2.0.5 i problemy 2.1.1 opisano osobno poniżej. |
| [Komendy włączania i wyłączania](../instrukcja/zigbee.md#co-oznacza-brak-potwierdzenia-po-kliknięciu-przełącznika) | 0.13.1. Na C5 obserwowano wynik wysyłki po upływie poprzedniego limitu 10 s. Łącznik czeka do 14 s na próbę. Po 0xD0 dopuszcza jedno ponowienie i ogranicza wyszukiwanie adresu do jednej próby na minutę w całej sieci. Testy zigpy z atrapą ZNCP i Chromium. |
| [Zmiana łącza M2S-ZNCP](../instrukcja/zmiana-polaczenia-radia.md) | 0.13.1. Przejęta płytka zachowuje firmware i sieć. `zigbee-checkpoint` i kontrola startu chronią przed utworzeniem nowej sieci i cofnięciem liczników. Sprawdzono na atrapach w obie strony. |
| Diagnostyka APS na C5 | [Pomiar priorytetów na C5](#priorytet-zigbee-na-c5). 2026-12-20. Sprawdzono OTA wariantu 2.1.1 z Wi-Fi 5 GHz, powrót sieci oraz odczyt liczników radia i statystyk poszczególnych urządzeń w łączniku. Dla radaru Tuya łącznik rozróżnia raporty i identyczne powtórzenia. |
| [Antena XIAO ESP32-C6](../pierwsze-kroki/pudelko-radiowe.md#antena-xiao-esp32-c6) | Po 0.8.0. Na XIAO z `zigbee-ncp` sprawdzono 2026-12-19 zmianę w obie strony przez HTTPS i powrót po 30 s bez potwierdzenia. Panel sprawdzono w Chromium z atrapą. Zasięgu Zigbee nie mierzono. |
| [Układ panelu](../instrukcja/panel.md#zakładki) | 2026-12-19. Parowanie Zigbee w „Urządzeniach”, konfiguracja sieci w „Sieć” → „Zigbee”. Na RPi 4B po wdrożeniu `014243d` sprawdzono usługi, rejestrację SUPLA i stronę logowania. Formularz z widocznym wyborem kanału i tabele parametrów sprawdzono w Chromium na danych przykładowych. W 0.8.4 na Proxmox LXC potwierdzono nazwy z Zigbee2MQTT na liście bez kanału i w grupach oraz opis zasilania sieciowego dla TS0011 `_TZ3000_gzvniqjb`. Bez zmiany kanałów. [Zrzuty na danych przykładowych](dokumentacja.md#zrzuty-panelu). |
| Etap 0 | pominięty (decyzja właściciela) |
| 1.1 Firmware | **na sprzęcie (ESP32-C5)**: rodzaj `zigbee-ncp` w `radio-firmware/thread-br` (esp-zigbee-lib 2.0.5 od 2026-12-19 - 2.1.x nie paruje urządzeń na baterii; binarna, Apache-2.0), protokół M2S-ZNCP przez TLS (port 6639) i port szeregowy; zbudowany też dla ESP32-C6 (nieuruchomiony). Ustalenia ze stosu (surowe APS i ZDO, PAN ID i licznik ramek utrwalane przez pudełko, klucze łącza, brak wpisu dzieci, pamięć) - [opis firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#ustalenia-ze-stosu-esp-zigbee-sdk-211). Testy czystego C: 2780 sprawdzeń (ramki, dekoder, parsery na złośliwych danych, kolejka zdarzeń) |
| 1.2 Sterownik `zigpy` | **na sprzęcie**: radio `m2s-ncp` (`zncp.py` - klient protokołu, `zncp_radio.py` - `ControllerApplication`), `zha` przez własną klasę bramki (`m2s-ncp` nie jest w `RadioType` biblioteki `zha`). Testy z atrapą pudełka (także przez prawdziwy TLS z przypiętym certyfikatem) |
| Bramka 1 | **zaliczona 2026-12-18** (przez port szeregowy): przejęcie działającej sieci bramki (kanał 12) bez ponownego parowania żarówki Adeo ZBEK-5, polecenia włącz/wyłącz/jasność/biel 18 z 18 (mediana 271 ms, p95 529 ms), raporty atrybutów, sprawdzanie dostępności. Parowanie nowego urządzenia i odłączenie żarówki od prądu - do zrobienia przez właściciela ([instrukcja próby](../instrukcja/zigbee.md#próba-urządzeń-na-baterii-i-dołączania-przez-router)) |
| Koegzystencja na ESP32-C5 | **znalezione na sprzęcie**: przy średnim priorytecie 802.15.4 (jak w `zigbee-rcp`) Wi-Fi nie łączyło się wcale (powód 2, potem 201); średni ustawiony po połączeniu - 8% strat pingu (średnio 122 ms); niski przez cały czas - 0 ze 120 strat, średnio 64 ms. Standardowy firmware zachowuje niski priorytet poza oknami specjalnymi. Na C5 z Wi-Fi 5 GHz przetestowano [średni priorytet ograniczony do nadawania](#priorytet-zigbee-na-c5). |
| 2.1 Pudełko przez Wi-Fi | **na sprzęcie**: HTTPS API 2, przypięty certyfikat, mDNS (`zp`, `net`), przejęcie z odciskiem, kolejka zdarzeń z numerami i wznowieniem po ponownym połączeniu, `install.sh --zigbee=ncp` na działającej bramce (dodatek `docker-compose.zigbee-ncp.yml`, osierocone kontenery Ziggurat usunięte), rodzaj pudełka zmieniony sam w `config/radios.json` po przewgraniu |
| 2.2 Sieć bez serwera | **na sprzęcie**: restart łącznika i aktualizacja obrazów przy działającej sieci - żarówka wraca bez ponownego parowania w kilka sekund. Strażnik łącza: PING bez odpowiedzi najpierw ponownie łączy z pudełkiem, kanały przechodzą w offline dopiero po 90 s bez radia (`M2S_ZIGBEE_OFFLINE_GRACE`); nieudana komenda w czasie przerwy w łączu nie oznacza urządzenia jako niedostępne |
| 2.3 OTA przy aktywnej sesji | **na sprzęcie**: z panelu przy połączonym łączniku - wysłanie 25 s, restart, łącznik połączony ponownie po ok. 35 s, stan żarówki odczytany |
| [Klucze łącza z Zigbee2MQTT na XIAO](../instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) | Wariant `M2S_Z2M_KEYS=1` z 2.1.1 sprawdza po zapisie klucz i oba liczniki. Zbudowano obraz OTA dla C6. Sterownik przesłał i odczytał 60 wpisów na atrapie. 2026-12-19 na XIAO ESP32-C6 z wariantem `z2m211` i Linux 0.8.3 odczytano 60 z 60 wpisów po imporcie z Zigbee2MQTT 2.14.2. Sprawdzono liczbę wpisów. Zgodność zawartości i trwałość po restarcie pozostają do sprawdzenia. Domyślne obrazy pozostają na 2.0.5. |
| 2.4 Kopia sieci | **na sprzęcie**: łącznik trzyma sieć (baza `zigbee.db`, `coordinator_backup.json` co 6 h i w kopii bramki) i wgrywa ją do pudełka bez sieci (FORM: kanał, PAN ID, ext PAN, klucz, licznik ramek, adres IEEE koordynatora, klucze łącza) - tak przeszła sieć z `ot_rcp` + Ziggurat. Pudełka z inną siecią łącznik nie nadpisuje (zha zgłasza niezgodność; z kodu `zha`, na płytce niesprawdzone) |
| 2.5 Panel, skrypty, strona, dokumentacja | panel (zakładka „Radia”: sieć Zigbee pudełka, wybór jako radio Zigbee; lista wszystkich urządzeń Zigbee w zakładce Zigbee), `install.sh --zigbee=ncp\|ncp-usb`, kreator, `radio-box.sh --zigbee`, rozpoznanie firmware z konsoli, strona wgrywania (`#pudelko-zigbee`, `/dev`), budowa i spis firmware (`firmware_tool.py`, `build-all.sh`, `firmware.yml`), dokumentacja. Kreator przejęcia z Zigbee2MQTT sprawdzono na XIAO ESP32-C6 (wariant `z2m211`). Kreator instalacji, `radio-box.sh` i strona wgrywania z tym rodzajem pozostają do sprawdzenia na sprzęcie. [Obsługa ZIP z Zigbee2MQTT w kreatorze](plan-esp-import-zigbee.md#stan-realizacji) jest częścią łącznika (3.4). |
| Bramka 2 | pomiar na Raspberry Pi bramki przez Wi-Fi (TLS), 2026-12-18 od 19:25, polecenie do żarówki co 30 s (włącz, jasność, biel, jasność+biel, wyłącz), stan po 3 s, stan kanału w MQTT: po 2 h 50 min 335 z 338 poleceń (mediana 218 ms, p95 555 ms, najdłużej 766 ms; samo włącz/wyłącz: mediana 192 ms, p95 330 ms), stan po 3 s zawsze zgodny, **ani razu offline kanału ani niedostępnej żarówki**, bez restartu Zigbee i pudełka. Trzy nieudane polecenia: jedno nadanie Zigbee bez potwierdzenia (19:42) i dwa w czasie jedynej przerwy Wi-Fi pudełka (19:48, rozłączenie przez punkt dostępowy, powód 6, Wi-Fi z powrotem po 25 s, łącznik po 40 s - teraz ponawia co najwyżej co 8 s). Ocena: dla urządzeń zasilanych z sieci zaliczona w zakresie kilku godzin (przerwa Wi-Fi widoczna jako nieudane polecenia, bez offline); kilkudniowa praca, urządzenia na baterii i dołączanie przez router - niesprawdzone (właściciel). Pomiar trwał dalej do ok. 00:25 |
| Urządzenia na baterii | **pilot IKEA E1743 sparowany przy pudełku 2026-12-19 na esp-zigbee-lib 2.0.5** (na 2.1.x pętla skojarzeń - [#951](https://github.com/espressif/esp-zigbee-sdk/issues/951), bez poprawki), firmware przypięte na 2.0.5. Tracimy klucze łącza urządzeń w kopii sieci. Naciśnięcia nie dochodziły, bo koordynator nie był w grupie Lightlink pilota - poprawione (tablica grup w pudełku przez funkcje wewnętrzne stosu, grupy koordynatora z łącznika), na sprzęcie do sprawdzenia. Średni priorytet 802.15.4 przy otwartej sieci (29% przerwanych nadań zamiast 55%, Wi-Fi bez strat). Dołączanie przez router - do sprawdzenia. [Opis firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#parowanie-urządzeń-na-baterii-2026-12-1819) |
| 3. Przejście | dokumentacja i panel wskazują pudełko z koordynatorem, opis ponownego parowania: [Zigbee](../instrukcja/zigbee.md#czy-trzeba-parować-od-nowa). `zigbee-rcp` wycofane z kreatora, pomocy skryptów i strony wgrywania (budowa, manifest i obsługa używanych pudełek zostają) |
| [Instalacja i wybór źródła sieci](../pierwsze-kroki/instalacja-www.md#1-punkt-wyjścia) | 2026-12-20, 0.12.0. Oba kreatory pytają o Z2S albo Zigbee2MQTT niezależnie od ESP. Z2S wymaga koordynatora przez Wi-Fi. Testy z atrapami i w Chromium obejmują wybór radia, zgodę na wgranie oraz otwarcie formularzy. Nowy przebieg ze sprzętem pozostaje do sprawdzenia. |
| Import kopii Z2S | 2026-12-19 na XIAO ESP32-C6 działa migracja przykładowego obrazu Espressifa 16 KiB do NVS 2.0.5. Na tym samym radiu sprawdzono import przez Wi-Fi, automatyczną kopię poprzedniej sieci i ręczny powrót. Na ESP32-C5 przez Wi-Fi odtworzono kopię Z2S 1.9.8 z XIAO ESP32-C6. Po odświeżeniu mapy żarówka IKEA TRÅDFRI wróciła bez parowania. SUPLA przyjęła kanał. Sterowania nie sprawdzano. [Wynik i plan dalszych prób](zigbee-koordynator-na-esp.md#8-import-z-kopii-z2s) |
| [Parowanie Zigbee z SUPLA Cloud](../instrukcja/zigbee.md#parowanie-z-supla-cloud) | 5 min, bez dodatkowego kanału. Matter pozostaje w panelu. 2026-12-19 na RPi potwierdzono zgłoszenie flagi i rejestrację. Otwieranie sieci sprawdzono z atrapami radia i SUPLA. |
| [Grupy świateł](../instrukcja/zigbee.md#grupy-świateł) | Od wersji 0.9.0 grupa z samą jasnością (kanał SUPLA `MatterDimmer`) przyjmuje WW, WS i CWS, grupa z regulacją bieli przyjmuje WS i CWS, a grupa kolorowa tylko CWS. Ta sama zgodność dotyczy Matter i Zigbee. Przypisanie do jednej grupy obowiązuje dla wszystkich endpointów urządzenia. [Porównanie 0.13.1 i 0.13.2 na ESP32-C5](#jasność-grupy-ikea-trådfri) obejmuje pięć żarówek GU10 WS. W wersji 0.9.1 zmianę nazwy grupy i przypisanie sterownika do grupy WW bez osobnego kanału sprawdzono w Chromium z atrapami. |
| Okno parowania | 5 min (otwarcie 254 s i jedno przedłużenie na resztę; wcześniej pod koniec okna łącznik otwierał sieć co sekundę), skanowanie kodu QR Matter na żywo 5 min, sesja Bluetooth telefonu 15 min, parowanie Matter 300 s |

## Jasność grupy IKEA TRÅDFRI

2026-12-21 na koordynatorze ESP32-C5 przez Wi-Fi sprawdziliśmy natywną grupę pięciu żarówek TRÅDFRI GU10 WS 345 lm z firmware `0x03000021`. Przed każdą próbą lampy były wyłączone. Przez API panelu zleciliśmy rozjaśnienie do 100% w 0,3 s.

| Wersja i polecenie | Co wysłała bramka | Co potwierdziły lampy |
| --- | --- | --- |
| 0.13.1, jasność i dotychczasowa biel | Dwie płynne zmiany z odstępem 9 ms | Po 2,6 s dwie lampy nadal zwracały poziomy 7 i 4 z 254. |
| 0.13.1, tylko jasność | Jedna zmiana jasności | Dwie lampy po pośrednim raporcie 85 zwróciły 254 w odczycie. Panel pokazał 100% dla całej piątki. |
| 0.13.2, jasność i dotychczasowa biel | Tylko `MoveToLevelWithOnOff`, bo wszystkie lampy potwierdziły wcześniej biel 350 miredów | Wszystkie pięć lamp zgłosiło poziom 254 z 254. |

W ostatniej próbie sprawdziliśmy też typ i czas zapisu `CurrentLevel` w bazie zigpy. Pozwala to odróżnić raporty i odczyty z urządzeń od poziomu przewidywanego przez bramkę po wysłaniu komendy grupowej. Próba dotyczyła zachowania tej samej bieli. Jednoczesną zmianę barwy i jasności na inne wartości sprawdziliśmy na atrapach. [Podobny problem przy nakładaniu przejść w Zigbee2MQTT](https://github.com/Koenkk/zigbee-herdsman-converters/blob/master/src/lib/utils.ts#L478-L488).

## Priorytet Zigbee na C5

20 grudnia 2026 r. sprawdzono na ESP32-C5 wariant Zigbee NCP z esp-zigbee-lib 2.1.1, kluczami z Zigbee2MQTT i Wi-Fi 5 GHz. W czasie pracy po Wi-Fi odczytywano przez konsolę USB liczniki `radio-stat`. Otwarcie portu CH340 resetowało tę płytkę. Wszystkie trzy próby wykonano w jednej sesji po ponownym połączeniu, bez przełączania świateł na potrzeby testu.

| Priorytet TX/RX | Próby nadawania przerwane przez koegzystencję | Błędy APS / wysyłki | Urządzenia dostępne na końcu |
| --- | ---: | ---: | ---: |
| Niski | 427/717 (59,6%) | 4/105 | 31/32 |
| Średni | 6/215 (2,8%) | 3/95 | 31/32 |
| Niski po automatycznym powrocie | 380/614 (61,9%) | 6/99 | 31/32 |

Każdy pomiar trwał około dwóch minut. Użyto różnic liczników `tx_coex_break` i `TX` oraz niezależnie `send_failed` i `aps_tx`. Odczyty z konsoli i przez HTTPS dzieliło kilka sekund. Polecenie `coex 4 2 3` działało przez 120 s. Połączenie Wi-Fi przetrwało próbę bez utraty sesji.

Przy średnim priorytecie stos rzadziej przerywał nadawanie Zigbee. Wiele przerwanych prób kończy się powodzeniem po ponowieniu. Tak krótki pomiar przy zmiennym ruchu nie pozwala określić długoterminowej skuteczności dostarczania ani przypisać wszystkich błędów APS współdzieleniu radia. Przy dalszych próbach zachowaj niski priorytet podczas łączenia z Wi-Fi i sprawdź zachowanie po utracie połączenia.

### Porównanie dwóch wersji firmware

20 grudnia 2026 r. na tej samej płytce i w tym samym miejscu porównano dwie wersje doświadczalne po OTA. Obie przez pierwszą minutę sesji ZNCP pozostawiają niski priorytet. Wersja `cb7f600` podnosiła go potem na stałe podczas nadawania i odbioru. W `7920a89` średni priorytet obowiązuje przy zwykłym nadawaniu do powrotu do odbioru, łącznie z oczekiwaniem na potwierdzenie MAC. [Warunki włączenia i liczniki](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#esp32-c5-z-wi-fi-5-ghz-i-kluczami-zigbee2mqtt).

| Wariant | Czas od startu | Błędy APS / wysyłki | Udane odczyty HTTPS | Mediana udanych odczytów | Dostępne na końcu |
| --- | ---: | ---: | ---: | ---: | ---: |
| Średni TX/RX po minucie | 42 min 57 s | 100/2229 (4,49%) | 10/21 | 1003 ms | 31/32 |
| Średni tylko podczas TX | 42 min 55 s | 114/2210 (5,16%) | 21/21 | 513 ms | 31/32 |

Błędy to `send_failed / aps_tx` od startu radia. Odczyty HTTPS pochodzą z 21 kolejnych próbek co 2 minuty dla każdej wersji. Na starszej wersji dwukrotnie przerwano sesję ZNCP po utracie odpowiedzi HTTPS. Obejmuje ona też okresy powrotu do niskiego priorytetu. Na nowszej sesja pozostała nieprzerwana. W obu przypadkach radio zgłosiło zero `aps_timeout` i zero `events_lost`. Te liczniki nie obejmują przerwy w pracy łącznika podczas restartu OTA.

Na `7920a89` przy niskim priorytecie podczas rozruchu przerwano 279/480 prób nadawania (58,13%). Po włączeniu mechanizmu było to 429/9131 prób objętych podniesieniem priorytetu (4,70%). Rozruch i zwykła praca mają inny profil ruchu. Liczba prób obejmuje ponowienia i ramki stosu radiowego.

**Wniosek.** Skrócenie czasu podniesionego priorytetu pozwoliło utrzymać dostęp do HTTPS w tym pomiarze. Odsetek błędów APS był wyższy o 0,67 punktu procentowego. Ruch generowały działające urządzenia, a zestaw wysyłanych poleceń zmieniał się w czasie. Decyzją właściciela z 20 grudnia 2026 r. nie stosujemy progu 1% jako warunku powodzenia. Przy ocenie stabilności sprawdzamy ciągłość sesji, dostępność urządzeń oraz wykonanie poleceń po ponowieniach. Wskaźnik APS obejmuje też próby, które stos może ponowić, oraz odpowiedzi na raporty czujników.

W osobnym oknie 41 min 21 s od aktywacji mechanizmu łącznik odnotował 63 błędy `0xA7` na 1787 odpowiedzi domyślnych oraz 50 błędów `0xD0` na 346 odczytów. Do jednego czujnika wysłano 1628 odpowiedzi domyślnych (27 błędów), a do wszystkich pozostałych urządzeń łącznie 159 (36 błędów). W dalszych pomiarach rozdzielaj brak potwierdzenia APS (`0xA7`) od nieudanego wyszukania trasy (`0xD0`) według [specyfikacji Zigbee, tabele statusów APS i NWK](https://csa-iot.org/wp-content/uploads/2023/04/05-3474-23-csg-zigbee-specification-compressed.pdf). Sam udział czujnika w ruchu nie wyjaśnia problemu.
