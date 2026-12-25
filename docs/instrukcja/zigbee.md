# Zigbee

Bramka może obsługiwać także urządzenia Zigbee: gniazdka, żarówki, czujniki. Kontrolerem sieci Zigbee jest sam łącznik (`bridge`) - parowanie, sterowanie, grupy i mapa sieci są w tym samym panelu co urządzenia Matter, bez Zigbee2MQTT ani innego programu. Urządzenie Zigbee dostaje w SUPLA kanał tego samego typu co odpowiadające mu urządzenie Matter (gniazdko - przekaźnik, żarówka z regulacją bieli - ściemniacz CCT itd.).

!!! warning "Stan sprawdzenia: żarówka na sprzęcie, reszta testami"
    Pudełko Zigbee z koordynatorem (`zigbee-ncp`) sprawdzone na sprzęcie 2026-12-18 z płytką ESP32-C5 - zakres [niżej](#pudełko-zigbee-z-koordynatorem). Moduł Zigbee sprawdzony od początku do końca na sprzęcie 2026-12-17 z płytką ESP32-C5 (`ot_rcp` po USB, Ziggurat): sieć utworzona z panelu na kanale 12, przetrwała restarty, żarówka Adeo ZBEK-5 (biel regulowana) sparowana w ok. 4 s, kanał SUPLA utworzony, sterowanie z panelu, SUPLA Cloud i aplikacji działa, stan zwrotny po ok. 50-100 ms. Do sprawdzenia pozostają grupy, dongle Sonoff po USB i uśpione urządzenia na baterii. Zakres próby przejęcia sieci jest opisany w [instrukcji importu z Zigbee2MQTT](#przejęcie-sieci-z-zigbee2mqtt). Tego samego dnia właściciel sprawdził na tej żarówce ustawienie „Po powrocie zasilania” ([niżej](#ustawienia-w-urządzeniu)). Wcześniej na tym samym sprzęcie (Raspberry Pi, dodatek `docker-compose.zigbee-esp.yml`): skan zakłóceń, otwarcie sieci na 60 s, kopia w `host/backup.sh`, praca obok Thread i urządzeń Matter. Reszta jest sprawdzona testami jednostkowymi (atrapa sieci i urządzeń), testami z prawdziwymi bibliotekami `zha` i `zigpy` bez radia oraz wyrenderowaniem panelu na przykładowych danych. Szybkie wykrywanie niedostępności ([Dostępność](#dostępność)) jest napisane i sprawdzone testami; na sprzęcie niesprawdzone.

Zigbee jest dodatkiem: bez niego bramka działa jak dotąd, a gdy radio Zigbee nie odpowiada, część Matter pracuje normalnie (łącznik ponawia start radia w tle).

## Radio

Do wyboru są: **pudełko Zigbee z koordynatorem** (płytka ESP w sieci Wi-Fi albo przy USB, sieć Zigbee działa na płytce - [niżej](#pudełko-zigbee-z-koordynatorem)) oraz radia podłączane do hosta przez USB: dongle albo płytka ESP z `ot_rcp`. Starsze pudełko z samym radiem (`zigbee-rcp`) jest wycofane (2026-12-18, [niżej](#wycofane-pudełko-z-samym-radiem-zigbee-rcp)). Radio Zigbee to zawsze **osobne urządzenie** - radia Thread (dongla `/dev/thread-rcp` ani pudełka Thread) nie da się użyć jednocześnie do Zigbee.

| Radio | Dodatek | Stan |
| --- | --- | --- |
| **pudełko Zigbee z koordynatorem** - płytka ESP32-C5 albo ESP32-C6 z firmware `zigbee-ncp`, stos Zigbee Espressifa na płytce, radio `m2s-ncp` | `docker-compose.zigbee-ncp.yml` (Wi-Fi) albo `docker-compose.zigbee-ncp-usb.yml` (ta sama płytka przy USB) | **nowe 2026-12-18**, sprawdzone na ESP32-C5: przejęcie sieci bez ponownego parowania, sterowanie żarówką - [niżej](#pudełko-zigbee-z-koordynatorem) |
| dongle **Sonoff ZBDongle-P** (CC2652P, Z-Stack), radio `znp` | `docker-compose.zigbee-usb.yml` | wybór dla przechodzących z Zigbee2MQTT (ten sam dongle, przejęcie sieci); niesprawdzone z łącznikiem |
| dongle z układem Silicon Labs (np. ZBDongle-E), radio `ezsp` | `docker-compose.zigbee-usb.yml` z `M2S_ZIGBEE_RADIO=ezsp` | biblioteka jest w obrazie; niesprawdzone |
| druga płytka **ESP32-C5 albo ESP32-C6** z tym samym firmware `ot_rcp` co radio Thread, stos radiowy [Ziggurat](https://github.com/zigpy/ziggurat) | `docker-compose.zigbee-esp.yml` | z łącznikiem sprawdzone na ESP32-C5 (2026-12-17): sieć, skan, otwarcie sieci, restart, parowanie i sterowanie żarówki |
| **pudełko Zigbee** - płytka ESP32-C5 albo ESP32-C6 z firmware pudełka radiowego w rodzaju `zigbee-rcp`, w sieci Wi-Fi, stos Ziggurat na serwerze | `docker-compose.zigbee-box.yml` | **wycofane z kreatora i strony wgrywania 2026-12-18**: urządzenia zasilane z sieci działają (polecenia 2-3 razy wolniejsze niż przez USB), urządzeń na baterii nie da się sparować - [niżej](#wycofane-pudełko-z-samym-radiem-zigbee-rcp) |

Wariant z płytką ESP dodaje do stosu dwie małe usługi:

- `zigbee-serial` - udostępnia port szeregowy płytki jako gniazdo TCP `127.0.0.1:6638` (polecenie `m2s-bridge serial-tcp` z obrazu łącznika). Płytki z mostkiem CH340/CH343 przy zwykłym otwarciu portu restartują się, a nawet wchodzą w tryb programowania; ta usługa otwiera port bez ruszania linii DTR/RTS i raz resetuje radio,
- `ziggurat` - serwer Ziggurat (obraz `ghcr.io/zigpy/ziggurat-addon:0.5.1`). To tylko stos radiowy Zigbee nad radiem 802.15.4: nie ma własnej bazy urządzeń, panelu ani logiki - sieć, urządzenia, grupy i kopia są w łączniku. Serwer nie przechowuje stanu; przy każdym starcie łącznik wgrywa do niego sieć ze swojej bazy.

Firmware płytki wgrywa się tak samo jak dla radia Thread: [Radio Thread](../pierwsze-kroki/radio.md) albo [strona wgrywania](https://matter2supla.zjawa.tech/#zigbee) (wybór „Radio Zigbee po USB” - ten sam obraz `ot_rcp`, inna nazwa w okienku wgrywania).

### Pudełko Zigbee z koordynatorem

**Do pracy przez Wi-Fi polecamy ESP32-C5.** Wybierz Wi-Fi 5 GHz, jeśli przy koordynatorze jest dobry zasięg. Wtedy Wi-Fi płytki i Zigbee (2,4 GHz) korzystają z różnych pasm. ESP32-C6 obsługuje tylko Wi-Fi 2,4 GHz.

Jeśli oba pasma mają tę samą nazwę, C5 ze standardowym firmware może wybrać 2,4 GHz. [Wariant z końcówką `-z2m211-5g`](../pierwsze-kroki/sprzet.md#radio-zigbee) przy starcie korzysta wyłącznie z 5 GHz. W panelu otwórz „Radia” i sprawdź wiersz „Wi-Fi” na karcie koordynatora. Przykładowo kanał 48 oznacza 5 GHz, a kanał 11 oznacza 2,4 GHz. Jeśli router udostępnia osobną nazwę sieci dla 5 GHz, wybierz ją podczas konfiguracji płytki.

!!! info "Nowe 2026-12-18 - sprawdzone na ESP32-C5"
    Na Raspberry Pi bramki testowej z płytką ESP32-C5: przejęcie działającej sieci Zigbee (wcześniej na `ot_rcp` z Ziggurat) **bez ponownego parowania** żarówki Adeo ZBEK-5, sterowanie (włącz, wyłącz, jasność, biel) przez kabel: 18 z 18 poleceń, mediana 271 ms, p95 529 ms; Wi-Fi płytki obok sieci Zigbee bez strat; przez Wi-Fi (TLS) w pomiarze 2 h 50 min 335 z 338 poleceń (mediana 218 ms, p95 555 ms), bez żadnego offline kanału - trzy nieudane polecenia to jedna przerwa Wi-Fi pudełka i jedno nadanie bez potwierdzenia. Szczegóły - [opis firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#pudełko-zigbee-z-koordynatorem-rodzaj-zigbee-ncp). Na ESP32-C5 sprawdzono również parowanie pilota E1743 przy koordynatorze. Do sprawdzenia pozostają dołączanie przez routery (instrukcja próby [niżej](#próba-urządzeń-na-baterii-i-dołączania-przez-router)), praca przez wiele dni.

Na XIAO ESP32-C6 z wbudowaną anteną sprawdzono 2026-12-19 połączenie USB i Wi-Fi z bramką. Próba używała specjalnej kompilacji z konsolą USB Serial/JTAG. Standardowy obraz wydania 0.6.0 ma konsolę na UART0. Później na XIAO z firmware `z2m211` sprawdzono [import z Zigbee2MQTT](#przejęcie-sieci-z-zigbee2mqtt).

Płytka z firmware `m2s-zigbee-ncp-<układ>.bin` jest **koordynatorem Zigbee**: stos Zigbee Espressifa (esp-zigbee-lib) na płytce prowadzi sieć - radio, dołączanie, klucze, trasy, kolejkę ramek dla urządzeń uśpionych i liczniki ramek. Łącznik (`zha`, `zigpy`) dalej rozpoznaje urządzenia i obsługuje ich klastry, przez własny sterownik radia `m2s-ncp`. Między nimi idą tylko gotowe wiadomości urządzeń, zdarzenia (dołączenie, opuszczenie sieci) i polecenia (otwarcie sieci, kopia sieci) - protokołem M2S-ZNCP przez TLS z przypiętym certyfikatem pudełka i tokenem albo przez kabel ([opis protokołu](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#protokół-m2s-zncp-wersja-1)). Okna czasowe rzędu milisekund (odpowiedź na dołączenie, ramka dla budzącego się urządzenia) obsługuje płytka, więc Wi-Fi ich nie psuje.

Czym różni się od pudełka z samym radiem i od płytki z `ot_rcp`:

- **sieć działa bez serwera** - restart łącznika, aktualizacja bramki albo wyłączony serwer nie zatrzymują sieci: urządzenia przekazują ramki dalej, powiązania (np. pilot sterujący żarówką bezpośrednio) działają, a raporty czekają w kolejce pudełka. Przyciski pilota dosłane po przerwie i starsze niż 10 s łącznik pomija (nie wykonuje ich z opóźnieniem);
- **sieć jest zapisana w pudełku** - łącznik trzyma jej kopię (`data/zigbee/`, kopia bramki) i wgrywa ją przy przejęciu nowej płytki albo po skasowaniu pudełka;
- ta sama płytka działa przez **Wi-Fi** (dodatek `docker-compose.zigbee-ncp.yml`) albo przy **USB** (`docker-compose.zigbee-ncp-usb.yml`, port szeregowy 115200, bez usług `zigbee-serial` i `ziggurat`);
- bez kontenerów `ziggurat`, `zigbee-serial` i `zigbee-link`.

**Wi-Fi i Zigbee na jednym układzie.** ESP32-C5 i ESP32-C6 mają jedną ścieżkę radiową, a o tym, które radio nadaje, decyduje koegzystencja. Zmierzone 2026-12-18 na ESP32-C5: przy średnim priorytecie Zigbee (tak pracowało pudełko z samym radiem) płytka **nie łączyła się z Wi-Fi wcale** (uwierzytelnienie wygasało), a ustawiony po połączeniu - ping gubił 8% pakietów (średnio 122 ms). Przy niskim priorytecie Zigbee: połączenie od razu, 0 ze 120 pakietów zgubionych, średnio 64 ms, a polecenia Zigbee bez zmian. Firmware ustawia dlatego niski priorytet na stałe. Ostrzeżenia samego pudełka (np. utrata Wi-Fi) łącznik przy połączeniu kablem zapisuje w swoim dzienniku.

#### Włączenie

1. Wgraj firmware ze [strony wgrywania](https://matter2supla.zjawa.tech/#pudelko-zigbee) (wybór „Pudełko Zigbee Wi-Fi”) i ustaw Wi-Fi. Płytka po pudełku z samym radiem (`zigbee-rcp`) też tylko kablem - aktualizacja przez sieć nie zmienia rodzaju (pudełko przyjmuje wyłącznie obraz swojego rodzaju). Obraz scalony kasuje przy wgraniu ustawienia płytki (Wi-Fi, przejęcie, certyfikat), więc potem krok 2 od nowa; jeśli bramka znała to pudełko, „Zwolnij” w zakładce „Sieć” → „Radia” przed przejęciem. Płytka po `ot_rcp` przy USB: najpierw `docker compose stop zigbee-serial ziggurat`, potem wgranie kablem.
2. Z płytką przy kablu: `sudo ./host/radio-box.sh --wifi=matter --zigbee --yes` (Wi-Fi z `config/wifi.json`, przejęcie z odciskiem odczytanym kablem i wybór jako radio Zigbee) - albo ręcznie: zakładka „Sieć” → „Radia”, **Przejmij**, **Użyj jako radio Zigbee**.
3. `sudo ./host/install.sh --zigbee=ncp` - wpisuje dodatek `docker-compose.zigbee-ncp.yml` do `COMPOSE_FILE` w miejsce poprzedniego dodatku Zigbee i uruchamia usługi (osierocone kontenery `ziggurat`, `zigbee-serial`, `zigbee-link` są usuwane). Przy płytce zostawionej przy USB: `--zigbee=ncp-usb` (opcjonalnie `--zigbee-device=/dev/serial/by-id/...`). Kreator (`host/wizard.sh`) proponuje pudełko z koordynatorem sam, gdy takie jest na kablu.
4. Przy starcie łącznik porównuje sieć w pudełku ze swoją kopią. Pudełko bez sieci dostaje sieć bramki. Pudełka z inną siecią łącznik nie nadpisuje: zgłasza w sekcji „Sieć Zigbee” niezgodność sieci („not compatible with most recent backup”) i nie uruchamia Zigbee - wtedy w konsoli pudełka `unclaim yes` (kasuje sieć i właściciela) i przejęcie od nowa. Pudełka z siecią nie da się zresztą przejąć (panel odmawia), więc dotyczy to tylko płytki przeniesionej z innej bramki z zachowanym tokenem. Bramka bez sieci Zigbee: utwórz ją w „Sieć” → „Zigbee” ([Nowa sieć](#nowa-sieć)).

#### Czy trzeba parować od nowa

Zwykle **nie**. Łącznik wgrywa do pudełka sieć ze swojej bazy razem z adresem koordynatora, kluczem sieci i licznikiem ramek - dla urządzeń to ten sam koordynator. Kluczy łącza poszczególnych urządzeń pudełko na obecnej wersji stosu nie przyjmuje: urządzenia z domyślnym kluczem (większość) działają dalej, urządzenie z własnym kluczem trzeba sparować ponownie. Tak przeszła żarówka bramki testowej z płytki `ot_rcp` przy USB. Urządzenia zasilane z sieci odzywają się w ciągu kilku minut, urządzenia na baterii po swoim pierwszym raporcie albo po naciśnięciu przycisku (stos nie przyjmuje listy „dzieci” z kopii, więc dołączają ponownie same).

Parowanie od nowa jest potrzebne, gdy:

- bramka nie ma kopii tej sieci (np. sieć była tylko w starym pudełku, a `data/zigbee/` przepadło) - wtedy nowa sieć i reset urządzeń,
- poprzedni koordynator miał własny klucz centrum zaufania (inny niż standardowy `ZigBeeAlliance09`; łącznik zapisze wtedy ostrzeżenie w dzienniku) - urządzenia dołączone z takim kluczem trzeba sparować ponownie,
- urządzenie mimo kilku minut zasilania i naciśnięć przycisku nie wraca (zdarza się przy urządzeniach z nietypowym oprogramowaniem).

Jak sparować ponownie: zresetuj urządzenie według jego instrukcji (np. żarówki IKEA i Adeo - sześć razy wyłączyć i włączyć zasilanie, pilot IKEA E1743 - cztery razy szybko przycisk parowania), w panelu „Otwórz sieć na 5 min”. Urządzenie wraca na **swoje kanały SUPLA** samo - rozpoznaje się po stałym adresie IEEE.

#### Próba urządzeń na baterii i dołączania przez router

!!! warning "Stan 2026-12-19: pilot na baterii sparowany, przyciski w trakcie sprawdzania"
    Pilot IKEA E1743 sparował się przy pudełku z koordynatorem po przejściu firmware na starszą wersję stosu Zigbee Espressifa (2.0.5; w 2.1 urządzenie na baterii nie kończy dołączania). Naciśnięcia przycisków po sparowaniu nie dochodziły do łącznika - pilot wysyła je na swoją grupę, a koordynator nie był do niej dopisany; poprawione, sprawdzenie na sprzęcie w toku. Pilot sparowany przed poprawką: na liście urządzeń Zigbee „Rozpoznaj ponownie” i w trakcie kilka razy naciśnij przycisk pilota (budzi go). Dołączanie przez router jeszcze niesprawdzone. Szczegóły i pomiary - [opis firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#parowanie-urządzeń-na-baterii-2026-12-1819).

Do sprawdzenia przez właściciela (wymaga rąk przy urządzeniach); wynik warto zapisać razem z godziną, żeby dało się porównać z dziennikiem łącznika:

1. **Urządzenie na baterii bezpośrednio przy pudełku:** żarówki w pobliżu wyłączone z prądu, pilot (np. IKEA E1743) w odległości 1-2 m od pudełka, „Otwórz sieć na 5 min”, reset pilota. Oczekiwane: na liście „Ostatnio dołączały” w ciągu kilkunastu sekund „gotowe”, potem naciśnięcie przycisku pilota widoczne w panelu (lista urządzeń Zigbee - „ostatnio widziane”).
2. **Dołączenie przez router:** żarówka zasilona, pilot daleko od pudełka i blisko żarówki (albo pudełko za ścianą), ten sam przebieg. W szczegółach urządzenia na [mapie sieci](#mapa-sieci) rodzicem pilota powinna być żarówka.
3. **Uśpienie:** po 10-15 minutach bez naciskania - naciśnięcie przycisku ma dalej dojść w ciągu sekundy (urządzenie uśpione budzi się samo, pudełko trzyma dla niego ramki).
4. **Sieć bez serwera:** `docker compose stop bridge` na minutę - żarówka ma dalej reagować na pilota powiązanego bezpośrednio (jeśli powiązanie jest ustawione), a po `docker compose start bridge` kanały wracają bez ponownego parowania.

### Wycofane pudełko z samym radiem (`zigbee-rcp`)

!!! warning "Wycofane z kreatora i strony wgrywania 2026-12-18 - zastępuje je pudełko z koordynatorem"
    Na sprzęcie pudełko steruje urządzeniami zasilanymi z sieci (mediana ok. 330 ms), ale pilota IKEA E1743 (urządzenie na baterii) nie dało się sparować, dołączanie przez routery się nie udaje (Ziggurat), łącze zrywało się kilka razy na pół godziny parowania, a aktualizacja pudełka przy aktywnej sesji radia nie przeszła w żadnej z trzech prób. **Urządzenia na baterii i parowanie wymagają radia przy USB** (`ot_rcp` po USB albo dongle). Istniejące instalacje z pudełkiem działają dalej dla urządzeń zasilanych z sieci - opis niżej zostaje dla nich; kreator pokazuje pudełko tylko tam, gdzie jest już używane, a `install.sh --zigbee=box` działa z ostrzeżeniem. Pliki firmware (także `-ota`) są dalej budowane i leżą na [liście plików strony wgrywania](https://matter2supla.zjawa.tech/dev). Tę samą płytkę można przewgrać kablem na [pudełko z koordynatorem](#pudełko-zigbee-z-koordynatorem) bez ponownego parowania urządzeń.

Pomiar 2026-12-18 na Raspberry Pi bramki, od 09:51 przez 2 godziny 10 minut (polecenie do żarówki co 30 s): w pierwszej godzinie 107 z 107 poleceń, w całym pomiarze 190 ze 193 (mediana 332 ms, p95 1,4 s, najdłuższe 8,1 s), odczyt ustawień z żarówki 19 z 26 (mediana 2,1 s), w 59 z 252 próbek żarówka była niedostępna. W drugiej godzinie łącze zrywało się co kilka minut: Ziggurat zapisał 19 razy „RCP unresponsive after 4 consecutive command timeouts”, 13 razy reset radia, 25 nieudanych nadań do żarówki i dwa razy zakończył się sam („RCP link lost, exiting”). Całodzienny podgląd obok pokazał, że pudełko Thread w tym czasie było liderem z dwójką dzieci, a urządzenia Matter dostępne - problem dotyczył łącza radia Zigbee przez Wi-Fi, nie sieci domowej.

Płytka ESP32-C5 albo ESP32-C6 z firmware pudełka radiowego zbudowanym jako rodzaj `zigbee-rcp` (pliki `m2s-zigbee-rcp-<układ>.bin`) jest radiem 802.15.4 dla Ziggurat, dostępnym przez Wi-Fi zamiast kabla. Wi-Fi, przejęcie w zakładce „Sieć” → „Radia” z odciskiem certyfikatu i aktualizacja firmware działają jak przy [pudełku Thread](../pierwsze-kroki/pudelko-radiowe.md#pudełko-zigbee). Sieć Zigbee, urządzenia i klucz sieci zostają na serwerze, więc przejście z płytki przy USB na pudełko (i z powrotem) **nie wymaga ponownego parowania** - pod warunkiem, że to ta sama płytka albo sieć jest przenoszona z kopii (adres koordynatora wynika z płytki).

1. Wgraj firmware `m2s-zigbee-rcp-<układ>.bin` (esptool od adresu 0; plik z listy na stronie `/dev` strony wgrywania). Jeśli płytka była radiem przy USB, zatrzymaj najpierw `zigbee-serial` i `ziggurat` (`docker compose stop zigbee-serial ziggurat`).
2. Z płytką przy kablu: `sudo ./host/radio-box.sh --wifi=matter --zigbee --yes` - Wi-Fi z `config/wifi.json`, przejęcie z odciskiem odczytanym kablem i wybór jako radio Zigbee (albo ręcznie: Wi-Fi z konsoli, zakładka „Sieć” → „Radia”, **Użyj jako radio Zigbee**).
3. `sudo ./host/install.sh --zigbee=box` - zamienia dodatek w `COMPOSE_FILE` na `docker-compose.zigbee-box.yml` i uruchamia usługi (bez kontenera `zigbee-serial`).
4. Wpisy płytki przy USB nie są już potrzebne: `ZIGBEE_RCP_DEVICE`, `ZIGBEE_RCP_BAUDRATE` w `.env` i reguła udev `/dev/zigbee-rcp` (albo `/dev/thread-rcp`, jeśli była). Od tej chwili pudełku wystarcza zasilacz USB.

Kontener `zigbee-link` łączy Ziggurat z pudełkiem przez TLS z przypiętym certyfikatem i tokenem ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#pudełko-zigbee-w-sieci)). Uwaga Espressifa o jednym układzie z Wi-Fi i 802.15.4 ([Pudełko radiowe](../pierwsze-kroki/pudelko-radiowe.md#jeden-układ-dwa-radia---uwaga-espressifa)) dotyczy też Zigbee: polecenia przez pudełko są wyraźnie wolniejsze niż przez USB. 2026-12-18 na Raspberry Pi bramki: od 09:51 przez pierwszą godzinę 107 z 107 poleceń do żarówki wykonanych (mediana 332 ms, p95 1,3 s, najdłuższe 4,6 s; przez USB ok. 120 ms), odczyt ustawień z żarówki 11 z 11 (mediana 2 s), żadnego zerwania łącza, żarówka cały czas dostępna, kanał SUPLA bez zmian (dalszy przebieg wyżej). Pomiary są w [opisie firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#zmierzone-na-sprzęcie-esp32-c5-2026-12-17).

## Instalacja

1. Podłącz radio Zigbee do hosta (port USB 2.0, najlepiej przez przedłużacz - z dala od portów USB 3.0 i routera Wi-Fi).
2. Ustaw stałą nazwę portu regułą udev według [`host/99-zigbee.rules.example`](https://github.com/enclude/matter2supla-linux-device/blob/main/host/99-zigbee.rules.example):
    - dongle Sonoff: `/dev/zigbee`, reguła po nazwie produktu (nie po numerze seryjnym),
    - płytka ESP: `/dev/zigbee-rcp`. Dwie **jednakowe** płytki (Thread i Zigbee) różnią się tylko gniazdem USB - wtedy obie reguły (`thread-rcp` i `zigbee-rcp`) pisze się po ścieżce gniazda (`ID_PATH`), a regułę `99-thread-rcp.rules` po identyfikatorach usuwa. Zamiana gniazd zamienia wtedy role płytek.
    - zamiast reguły można wpisać w `.env` stałą ścieżkę z `/dev/serial/by-id/`, np. `ZIGBEE_RCP_DEVICE=/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` - gdy płytki mają różne mostki USB (np. Zigbee na CH340, Thread na CH343). Mostek CH340 nie ma numeru seryjnego, więc ta nazwa jest jednoznaczna tylko przy jednej takiej płytce. Stara reguła `99-thread-rcp.rules` dla CH340 (`1a86:7523`) nie przeszkadza, dopóki `RCP_DEVICE` nie wskazuje `/dev/thread-rcp`.
3. Dopisz dodatek do `COMPOSE_FILE` w `.env`, np.:

    ```bash
    COMPOSE_FILE=docker-compose.yml:docker-compose.bluetooth.yml:docker-compose.zigbee-usb.yml
    ```

4. Uruchom stos: `docker compose up -d`.

Przy nowej instalacji kroki 2-3 wykona `sudo ./host/install.sh --zigbee=usb` (reguła dla Sonoff ZBDongle-P) albo `--zigbee=esp` (wymaga gotowych reguł obu płytek). Skrypt na istniejącej instalacji tylko dopisuje dodatek do `COMPOSE_FILE`.

Dane sieci Zigbee są w `data/zigbee/`: baza `zigbee.db` (sieć, urządzenia, grupy) i `coordinator_backup.json` (kopia sieci w formacie Open Coordinator Backup, odświeżana co 6 godzin i po zmianie kanału). Oba pliki zawierają klucz sieci.

### Port USB w kontenerze LXC na Proxmox VE

Na hoście PVE sprawdź port poleceniem `ls -l /dev/serial/by-id/`. Jeśli używasz kilku jednakowych mostków USB, sprawdź też `/dev/serial/by-path/`. Nie otwieraj portu zajętego przez inną usługę. Na płytce z CH340 samo otwarcie może spowodować restart.

1. W [Proxmox VE od 8.2](https://forum.proxmox.com/threads/device-passthrought-on-lxc.148292/) wybierz kontener bramki i **Resources → Add → Device Passthrough**. Wskaż port szeregowy hosta, np. `/dev/ttyUSB0`. Sprawdź uprawnienia do odczytu i zapisu dla grupy `dialout` łącznika.
2. W kontenerze LXC sprawdź urządzenie przez `ls -l /dev/ttyUSB0`. Po ponownym podłączeniu sprawdź, czy numer portu się nie zmienił.
3. Jeśli bramka korzysta już z tej płytki `zigbee-ncp` przez Wi-Fi, w katalogu instalacji uruchom `sudo ./host/switch-radio.sh --plan`. Następnie [przełącz to samo radio na USB](zmiana-polaczenia-radia.md). Skrypt ustawia `ZIGBEE_DEVICE` i zmienia dodatek w `COMPOSE_FILE`. Sieć pozostaje w pamięci płytki. Przy połączeniu szeregowym firmware nadal uruchamia Wi-Fi.
4. Sprawdź dziennik `docker compose logs --tail=80 bridge` i dostępność urządzeń.

Sonoff ZBDongle-P używa dodatku `docker-compose.zigbee-usb.yml`. Zmiana koordynatora wymaga osobnego przeniesienia bieżącego stanu sieci. Nigdy nie zasilaj jednocześnie dwóch koordynatorów tej samej sieci.

## Pierwsze uruchomienie: przejęcie sieci albo nowa sieć

Przy pierwszym starcie łącznik nie uruchamia radia, tylko czeka na wybór w panelu „Sieć” → „Zigbee”:

![Kreator sieci Zigbee (przykładowe dane)](../img/panel-zigbee-kreator.png)

### Kopia z Z2S (Zigbee2Supla)

**Funkcja eksperymentalna dostępna od wersji 0.7.0.** Potrzebujesz łącznika i firmware `zigbee-ncp` z obsługą importu oraz koordynatora podłączonego przez Wi-Fi.

**Stan sprawdzenia na sprzęcie (2026-12-19).** Na ESP32-C5 zaimportowano rzeczywistą kopię partycji `zb_storage` 16 KiB z Z2S 1.9.8 na XIAO ESP32-C6 (4 MB). Sieć wróciła na kanale 20. Po odświeżeniu mapy w Matter2Supla pojawiła się dostępna żarówka IKEA TRADFRI bulb E27 WW 806lm bez otwierania okna parowania. SUPLA potwierdziła kanał żarówki. Sterowania w tej próbie nie sprawdzano. W osobnej próbie na XIAO ESP32-C6 sprawdzono import próbki Espressifa przez Wi-Fi i przywracanie poprzedniej sieci.

**Import zastąpi całą sieć Zigbee.** Na jednym koordynatorze działa jedna sieć. Urządzenia należące do dotychczasowej sieci bramki stracą z nią łączność. Jeśli chcesz mieć je w sieci Z2S, trzeba będzie je do niej dołączyć. Import nie zmienia Matter ani Thread. Nie przenosi z Z2S konta SUPLA, kanałów, nazw, grup ani akcji.

1. W Z2S wybierz „Gateway Update Center” → „Partition Backup” → „Backup All Partitions”. Zachowaj wszystkie pliki, w tym `spiffs`. Zapisz adres IEEE **koordynatora Zigbee** (w zestawie S3 + C6 chodzi o C6). Adres MAC Wi-Fi nie wystarczy. Kopie zawierają klucze sieci. Przechowuj je prywatnie.
2. **Wyłącz stary koordynator Z2S i pozostaw go wyłączonego.** Nie resetuj go ani urządzeń. Dwa koordynatory z tą samą tożsamością mogą zakłócić pracę sieci.
3. Zakończ parowanie i aktualizacje Zigbee. Zaloguj się do panelu przez HTTPS. Wybierz „Sieć” → „Zigbee” → „Import sieci z Z2S (eksperymentalny)”.
4. Wskaż obraz `zb_storage` o rozmiarze dokładnie **16 384 bajtów**. Wariant 64 KiB jest nieobsługiwany. Nie skracaj pliku. Wpisz dawny adres IEEE jako 16 cyfr szesnastkowych bez separatorów i potwierdź wyłączenie Z2S.
5. Jeśli masz już sieć, wpisz `ZASTĄP`. Wybierz „Importuj sieć Z2S”. Bramka przed zmianą automatycznie zapisze kopię dotychczasowej sieci i lokalnej bazy Zigbee. Zaczekaj na restart radia i wynik w panelu.
6. Odśwież mapę Zigbee i sprawdź listę urządzeń. Wybudź urządzenia bateryjne. Sprawdź odczyty czujników, przyciski pilotów i sterowanie. Uruchomienie sieci nie gwarantuje powrotu wszystkich urządzeń. Część może wymagać ponownego parowania.

![Import Z2S na bramce z działającą siecią Zigbee (przykładowe dane)](../img/panel-zigbee-z2s.png)

**Powrót po zmianie lub przerwanym imporcie.** W tej samej sekcji na tym samym radiu wpisz `PRZYWRÓĆ` i wybierz „Przywróć poprzednią sieć Zigbee”. Jeśli radio było puste, wróci do stanu bez sieci. Możesz cofnąć tylko ostatni import. Kopia nie obejmuje indywidualnych kluczy łącza urządzeń ani zmian w samych urządzeniach. Powrót nie cofa liczników ramek w urządzeniach. Nie uruchamiaj ponownie starej bramki Z2S z tą samą siecią.

[Co zawiera kopia i co sprawdzono na sprzęcie](../dla-rozwijajacych/zigbee-koordynator-na-esp.md#8-import-z-kopii-z2s).

#### Jak odczytać IEEE koordynatora Z2S na ESP32-C6

W Z2S 1.9.8 pole „Network extended PAN ID” identyfikuje sieć. Do importu potrzebujesz adresu radia, które utworzyło tę sieć. Sam plik `zb_storage` nie pozwala go wiarygodnie ustalić.

Jeśli Z2S używało fabrycznego adresu, odczytaj [EUI-64 z układu](https://docs.espressif.com/projects/esp-idf/en/latest/esp32c6/api-reference/system/misc_system_api.html#mac-address). W zestawie S3 + C6 potrzebujesz dostępu do portu programowania C6. Odczyt przerywa pracę bramki, ale nie kasuje pamięci.

1. Zamknij monitor portu i upewnij się, że port jest wolny. Na oryginalnym C6 przytrzymaj BOOT podczas podłączania USB, potem puść przycisk. W ten sposób płytka uruchomi się w trybie programowania.
2. W Windows sprawdź numer portu w Menedżerze urządzeń. W PowerShellu zastąp `COM7` właściwym portem i wykonaj poniższe polecenia.

    ```powershell
    py -m pip install "esptool>=5,<6"
    py -m esptool --port COM7 --no-stub --after no-reset read-mac
    ```

3. Odszukaj wiersz `MAC` z **8 parami cyfr szesnastkowych**. Usuń dwukropki, zachowując kolejność wszystkich 16 znaków. Pomiń `BASE MAC` (6 par) i `MAC_EXT` (2 pary). Odłącz płytkę.

Jeśli adres koordynatora został kiedyś nadpisany, odczyt fabryczny może być inny. Wtedy potwierdź używany IEEE w dokumentacji poprzedniej instalacji lub w tablicy powiązań urządzenia, które wysyłało raporty bezpośrednio do koordynatora.

### Przejęcie sieci z Zigbee2MQTT

Urządzenia zostają w dotychczasowej sieci - bez ponownego parowania, o ile przejęcie się uda.

!!! warning "Zmiana koordynatora na ESP32"
    Firmware `zigbee-ncp` ze stosem 2.0.5 nie zapisuje indywidualnych kluczy łącza z kopii. Część urządzeń może wymagać ponownego parowania. Jeśli zależy Ci na zachowaniu sparowań, wybierz dotychczasowy obsługiwany dongle.

    Dla ESP32-C5 z mostkiem USB-UART istnieje [eksperymentalny wariant z obsługą kluczy](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#esp32-c5-z-wi-fi-5-ghz-i-kluczami-zigbee2mqtt). Przed importem sprawdź, czy w miejscu montażu działa Wi-Fi **5 GHz**. Wersja `-z2m211-5g` wymaga tego pasma przy każdym starcie. Jeśli masz tylko Wi-Fi 2,4 GHz, zachowaj obsługiwany dongle USB. Od wydania 0.15.0 wariant zawiera poprawkę parowania urządzeń, które kojarzą się z siecią kilka razy.

    Dla XIAO ESP32-C6 dostępny jest [eksperymentalny wariant z obsługą kluczy](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#xiao-esp32-c6). Wersję z końcówką `-xiao-z2m211` wgraj przed importem. Od wydania 0.15.0 zawiera poprawkę parowania urządzeń na baterii, jeszcze niesprawdzoną na XIAO. Zgodność zapisanych wartości i trwałość tabeli po restarcie wymagają potwierdzenia na sprzęcie.

    Oba obrazy OTA są [w plikach wydania](../pierwsze-kroki/sprzet.md#radio-zigbee).

1. Pobierz aktualną kopię ZIP z Zigbee2MQTT do **8 MiB**. Jeśli używasz osobnych plików, po zatrzymaniu Zigbee2MQTT skopiuj z katalogu danych `coordinator_backup.json` i opcjonalnie `configuration.yaml` albo `devices.yaml`.
2. **Zatrzymaj Zigbee2MQTT** i wyłącz automatyczne uruchamianie. Nie uruchamiaj dwóch koordynatorów tej samej sieci.
3. Jeśli używasz tego samego dongla, udostępnij go hostowi bramki (w Proxmoxie przekaż go do kontenera). Jeśli przechodzisz na pudełko Wi-Fi, odłącz stary dongle bez resetowania go i wybierz pudełko bez sieci w „Radiach”.
4. Zaloguj się do panelu przez HTTPS i wybierz „Sieć” → „Zigbee” → „Przejęcie sieci z Zigbee2MQTT”. W polu „Format kopii” wybierz „Archiwum ZIP z Zigbee2MQTT” albo „Osobne pliki z katalogu danych”. Wskaż kopię i wybierz „Przejmij sieć”.

Przeglądarka wysyła cały wybrany ZIP do bramki. Archiwum może zawierać hasła i klucze, więc przechowuj je prywatnie. Łącznik odczytuje w pamięci `coordinator_backup.json` oraz opcjonalne pliki z tego samego katalogu - `devices.yaml` lub `configuration.yaml` z nazwami i `database.db` z listą urządzeń. Każdy z odczytywanych plików może mieć do **2 MiB** po rozpakowaniu. Z pliku YAML łącznik pobiera tylko adresy urządzeń i przypisane im nazwy (`friendly_name`). Archiwum nie jest zapisywane na dysku.

Łącznik sprawdza plik (format, klucz sieci, kanał, PAN), zapisuje sieć do radia i uruchamia ją. Nazwy z Zigbee2MQTT stają się nazwami lokalnymi urządzeń w panelu (nie nadpisują nazw nadanych wcześniej w panelu) i nazwami początkowymi kanałów SUPLA.

!!! note "Próba na sprzęcie"
    2026-12-19 na XIAO ESP32-C6 z wariantem `z2m211` i Matter2Supla Linux 0.8.3 przejęto sieć z kopii Zigbee2MQTT 2.14.2. Po imporcie odczytano 60 z 60 wpisów kluczy łącza. Sprawdzono liczbę wpisów. Zgodność zawartości i trwałość po restarcie pozostają do sprawdzenia. Samoczynnie zgłosiło się 7 urządzeń.

!!! note "Aktywne wykrywanie od wersji 0.8.4"
    30 sekund po uruchomieniu przejętej sieci łącznik zaczyna pytać w tle o aktualne adresy urządzeń z kopii (do 256). Wysyła jedno zapytanie ZDO co 5 sekund i pomija urządzenia, które już się zgłosiły. Podczas parowania wstrzymuje zapytania. Wykrywanie rusza tylko raz po imporcie. Restart kończy tę próbę. Urządzenie pojawia się na liście po wykryciu przez łącznik.

    Jeśli ZIP zawiera opcjonalny plik `database.db`, łącznik ogranicza zapytania do adresów IEEE występujących także w `coordinator_backup.json` i najpierw odpytuje routery. Jeśli pliku brakuje lub nie można go odczytać, używa listy z `coordinator_backup.json`. Funkcję sprawdzono w testach z atrapami. Aktualizacja bramki z wcześniej przejętą siecią nie uruchamia wykrywania.

!!! warning "Przejęcie sieci to metoda nieoficjalna"
    Zwykle urządzenia zasilane z sieci odzywają się w ciągu kilku minut, a urządzenia na baterii po swoim pierwszym raporcie (czasem po naciśnięciu przycisku). Część urządzeń - zwłaszcza na baterii albo z nietypowym oprogramowaniem - może wymagać ponownego parowania. Przed przejęciem zrób kopię katalogu danych Zigbee2MQTT; powrót do niego jest możliwy, dopóki łącznik nie zmieni sieci (np. kanału).

### Nowa sieć

„Nowa sieć Zigbee” tworzy sieć z losowym kluczem i PAN na wybranym kanale. Urządzenia z innej sieci trzeba zresetować i sparować od nowa.

**Kanał** wybiera się świadomie: Zigbee i Wi-Fi 2,4 GHz dzielą pasmo. Kanały 15, 20 i 25 najmniej kolidują z kanałami Wi-Fi 1, 6 i 11; kanał 26 nie wszędzie jest dobrze obsługiwany przez urządzenia. Domyślną propozycję w kreatorze ustawia `M2S_ZIGBEE_CHANNEL` w `.env`.

## Parowanie

Wybierz „Sieć” → „Zigbee”, żeby sprawdzić kanał i liczbę urządzeń. Pod „Szczegóły sieci” znajdziesz radio, PAN ID, adres koordynatora i czas kopii sieci.

![Formularz dodawania urządzenia Zigbee](../img/panel-parowanie-zigbee.png)

1. Wybierz „Kanały” → „Dodaj urządzenie” → „Zigbee”. W formularzu „Dodaj urządzenie Zigbee” opcjonalnie wpisz nazwę. W polu „Po sparowaniu” wybierz, co ma się stać po dołączeniu urządzenia, np. „Osobny kanał SUPLA”, dodanie do grupy świateł albo „Bez kanału SUPLA”.
2. „Otwórz sieć na 5 min”, potem wprowadź urządzenie w tryb parowania według jego instrukcji (zwykle przytrzymanie przycisku albo kilkukrotne włączenie i wyłączenie zasilania).
   Przycisk odlicza czas do końca okna; „Zamknij sieć” kończy je wcześniej. Jedno otwarcie sieci w Zigbee trwa najwyżej 254 s, więc dłuższe okno łącznik przedłuża sam - otwiera sieć ponownie 30 s przed końcem poprzedniego otwarcia.
3. Obserwuj listę „Ostatnio dołączały”. Poczekaj na „gotowe”, potem kliknij „Lista urządzeń Zigbee” i sprawdź model.

### Gdy parowanie trwa zbyt długo

Adres IEEE oznacza, że bramka odebrała zgłoszenie urządzenia. Potrzebuje jeszcze jego opisu, żeby rozpoznać model i funkcje.

- **Po 45 s nadal brak potwierdzenia rozpoznania** - bramka czeka na wynik.
- **Nie udało się odczytać opisu urządzenia** - pierwsza próba odczytu opisu węzła (`Node Descriptor`) nie powiodła się.
- **Nie udało się zakończyć rozpoznawania** - bramka zna już opis węzła. Sprawdź szczegóły urządzenia, jeśli jest na liście.
- **Trwa to dłużej niż zwykle** - urządzenie od ponad 45 s dołącza albo jest rozpoznawane. Panel liczy czas od pierwszego zgłoszenia, także gdy urządzenie co chwilę dołącza od nowa.

Najpierw sprawdź, czy urządzenia nie ma już na liście. Potem zastosuj wskazówkę z panelu.

- **Urządzenie na baterii** (pilot, czujnik) - wybudź je krótkim naciśnięciem przycisku.
- **Urządzenie zasilane z sieci** (żarówka, gniazdko) - zresetuj je według instrukcji producenta. Spróbuj ponownie bliżej radia Zigbee, przy otwartej sieci.

Rodzaj zasilania podaje samo urządzenie, gdy ogłasza się w sieci, oraz w opisie węzła. Jeśli bramka nie ma jeszcze tej informacji albo jest ona niejednoznaczna, panel pokazuje obie wskazówki. Wskazówki sprawdzono testami z atrapą radia, bez próby na sprzęcie.

Od 0.13.1 świeży sygnał od nierozpoznanego urządzenia może wznowić odczyt opisu. Panel pokazuje wtedy „odebrano sygnał - ponowne rozpoznawanie…”. Łącznik nie przerywa już trwającej próby. Dokończenie rozpoznawania nie wymaga ponownego otwierania sieci; samo zgłoszenie bez `Node Descriptor` nie potwierdza jeszcze zakończonego parowania. Dotyczy to zwłaszcza modeli na baterii, które szybko zasypiają.

Po 10 min bez postępu wpis znika z historii parowania. Bramka nadal może odebrać spóźnioną odpowiedź. Ukrycie wpisu nie usuwa urządzenia z sieci.

**Pilot IKEA TRÅDFRI E1743** działa bez osobnego kanału SUPLA. Przy parowaniu wybierz „Bez kanału SUPLA”. Jeśli pilot nie został rozpoznany, najpierw naciśnij krótko przedni przycisk. Jeśli po wybudzeniu nadal nie ma opisu i potrzebne jest ponowne parowanie, otwórz sieć, zresetuj pilot jeden raz i postępuj według [instrukcji E1743](https://www.zigbee2mqtt.io/devices/E1743.html). Cztery szybkie naciśnięcia przycisku przy baterii resetują pilot. W trakcie rozpoznawania wybudzaj go krótkimi naciśnięciami z przodu. Nie powtarzaj resetu podczas rozpoznawania. Po sparowaniu naciśnij przycisk i sprawdź ostatni gest w [Akcje → Piloty](akcje-lokalne.md#piloty). Naciśnięcie wybudzające w trakcie rozpoznawania może jeszcze nie pojawić się jako gest.

W dzienniku łącznika dla `m2s-ncp` odróżniaj zgłoszenie `JOIN` (adres, rodzic, stan i decyzja centrum zaufania), wynik `AUTH` („autoryzacja: udana”, „przekroczony czas” lub „nieudana”) oraz `ANNCE` („ogłoszenie urządzenia”). Decyzja `0` przyjmuje skojarzenie, `2` je pomija; pominięte zgłoszenie nie rozpoczyna nowej próby rozpoznania. Dopisek „z kolejki” oznacza starsze zdarzenie odtworzone po połączeniu, a nie świeże wybudzenie. Udana autoryzacja nie potwierdza odczytu opisu. Szukaj następnie „urządzenie znów nadaje, ponowne rozpoznawanie” i końcowego „gotowe”; „brak Node Descriptor” oznacza brak odpowiedzi na pierwszy etap odczytu.

Ponowienia z 0.13.1 sprawdzono w symulacji z rzeczywistymi bibliotekami zigpy/ZHA i atrapą radia, bez potwierdzenia na sprzęcie. Historyczne sparowanie E1743 na stosie 2.0.5 z 19 grudnia 2026 r. oraz problemy dołączania na 2.1.1 opisuje [dokumentacja firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#parowanie-urządzeń-na-baterii-2026-12-1819). Te próby nie potwierdzają działania ponowień w nowej wersji.

### Starsze radio Ziggurat

Poniższe uwagi dotyczą wyłącznie **Ziggurat** (płytka ESP z `ot_rcp` przy USB albo wycofane pudełko z samym radiem). W tym wariancie paruj urządzenia na baterii obok bramki, przy wyłączonych routerach Zigbee w pobliżu (np. żarówkach wyjętych z prądu). Zaobserwowane 2026-12-18 przy pilocie IKEA TRADFRI E1743 i pudełku Zigbee:

- dołączenie przez router (żarówkę) się nie udaje - Ziggurat 0.5.1 (najnowszy obraz) odrzuca niezaszyfrowane zgłoszenie dołączenia od routera, który ma własny klucz łącza (`Dropping unencrypted Update-Device from router ... that holds a unique link key`), a router po chwili zgłasza `IndirectTransactionExpiry`. To otwarty błąd stosu Ziggurat (zgłoszenie [zigpy/ziggurat#164](https://github.com/zigpy/ziggurat/issues/164), dotyczy routerów różnych producentów), bez ustawienia, które by go wyłączało; łącznik nie ma na to wpływu;
- dołączenie bezpośrednio do koordynatora kończyło się `Association response ... was not extracted: indirect transaction expired before ... polled`: urządzenie uśpione pyta o odpowiedź ok. 0,5 s po zgłoszeniu i patrzy na bit „ramka czeka” w potwierdzeniu, a wpis, który ten bit włącza, przychodził od serwera przez Wi-Fi za późno. Od firmware pudełka `v0.5.1-286` pudełko samo dopisuje adres z każdego zgłoszenia (Association Request) do tabeli oczekujących ramek, zanim prześle ramkę do serwera (w konsoli płytki: `Association Request od ... - adres w tabeli oczekujących ramek`). Wdrożone na bramce testowej; skuteczność przy pilocie jeszcze niesprawdzona. Zostaje drugie ograniczenie: ramkę dla urządzenia uśpionego serwer wysyła dopiero po zobaczeniu jego zapytania, a urządzenie czeka na nią zwykle kilkadziesiąt milisekund. Przez pudełko droga w tę stronę trwa ok. 100-600 ms (ping z bramki: średnio 135 ms z oszczędzaniem energii Wi-Fi, 132 ms bez), przez USB kilka. Dlatego urządzenia uśpione mogą nie działać z pudełkiem Zigbee bezpośrednio przy koordynatorze także po tej poprawce - autor Ziggurat opisuje połączenie `tcp://` jako przeznaczone do łącza przewodowego, Wi-Fi jako niezalecane. Przy płytce ESP przy USB tego ograniczenia nie ma.

### Po sparowaniu

Kanał SUPLA powstaje dopiero wtedy, gdy rodzaj urządzenia jest pewny (kanału nie da się później zmienić). Urządzenie nieobsługiwane zostaje w sieci bez kanału, na liście [Urządzenia bez kanału](kanaly.md#urządzenia-bez-kanału) i na [liście urządzeń Zigbee](#lista-urządzeń-zigbee), z przyciskiem „Diagnostyka”. Gdy w oknie parowania dołączy kilka urządzeń, wybór i nazwa (z kolejnym numerem) dotyczą wszystkich.

W zakładce „Kanały” urządzenia Zigbee mają fioletowe oznaczenie **Zigbee** (urządzenia Matter - **Matter**), a w szczegółach adres IEEE zamiast numeru węzła Matter:

![Kanał gniazdka Zigbee ze szczegółami (przykładowe dane)](../img/panel-kanaly-zigbee.png)

Wszystko inne działa jak dla urządzeń Matter: nazwy, „Znajdź” (klaster Identify), odłączenie i zamiana pod kanałem, wykresy energii. Urządzenie Zigbee po resecie i ponownym parowaniu rozpoznaje się samo - po stałym adresie IEEE - i zostaje na swoich kanałach. Kanał odłączony wcześniej w panelu podłącza się z powrotem ręcznie („Podłącz urządzenie” w szczegółach kanału).

**Usuń z sieci Zigbee** (na liście urządzeń bez kanału albo przy odłączaniu) wysyła do urządzenia polecenie opuszczenia sieci i usuwa je z bazy łącznika. Żeby użyć go ponownie, trzeba je sparować od nowa. Kanał SUPLA odłączonego urządzenia zostaje (offline), jak przy każdym odłączeniu.

### Parowanie z SUPLA Cloud

Jeśli bramka ma włączony dodatek Zigbee i jest już zarejestrowana w SUPLA, otwórz **Moja SUPLA** i wybierz bramkę. W szczegółach urządzenia kliknij przycisk parowania nowych urządzeń lub czujników. W ciągu 5 minut wprowadź urządzenie Zigbee w tryb parowania. Przycisk jest dostępny przy połączonej bramce i nie zajmuje kanału SUPLA.

Bramka otwiera wyłącznie sieć Zigbee. **Matter** nadal parujesz z panelu bramki. Jeśli chcesz nadać nazwę, wskazać grupę, zastąpić urządzenie lub pominąć tworzenie kanału, rozpocznij parowanie w panelu. Polecenie z Cloud nie zmienia opcji trwającego parowania.

Cloud dostaje wynik po rozpoznaniu pierwszego nowego urządzenia Zigbee. Sieć pozostaje otwarta do końca odliczania. Możesz zamknąć ją wcześniej przyciskiem „Zamknij sieć” w panelu. Jeśli po udanym parowaniu nie widzisz kanału, sprawdź [listę urządzeń Zigbee](#lista-urządzeń-zigbee). Nie każdy model udostępnia funkcję obsługiwaną przez SUPLA.

Obsługiwane funkcje nowego urządzenia są widoczne w SUPLA pod [wspólnym nagłówkiem podurządzenia](kanaly.md#podurządzenia-supla). Na Raspberry Pi 4B (2026-12-19) potwierdzono rejestrację bramki z flagą parowania. Przebieg parowania z SUPLA Cloud sprawdzono z lokalną atrapą serwera SUPLA i radia.

## Szczegóły urządzenia Zigbee

W szczegółach kanału (zakładka „Kanały”, przycisk „Szczegóły”) urządzenie Zigbee ma, podobnie jak w Zigbee2MQTT:

- **Sieć Zigbee** - adres sieciowy (NWK), LQI i RSSI ostatniej ramki od urządzenia;
- **Rola i zasilanie** - router albo urządzenie końcowe, zasilanie sieciowe albo bateryjne; kod producenta i nazwa quirka `zha-quirks`, jeśli urządzenie go ma;
- **Ostatnio widziane** - także dla urządzenia dostępnego (czas ostatniego komunikatu);
- **Endpointy i klastry** (rozwijane) - klastry wejściowe i wyjściowe każdego endpointu;
- **Rozpoznaj ponownie** - odczyt opisu urządzenia, powiązania, raportowanie i atrybuty od nowa (jak „Interview” / „Reconfigure” w Zigbee2MQTT), do 2 minut. Przydaje się, gdy urządzenie po aktualizacji firmware albo nieudanym parowaniu nie raportuje stanu. Urządzenie na baterii trzeba obudzić tuż przed. Kanał SUPLA się nie zmienia. Przycisk jest też na liście urządzeń bez kanału.

## Lista urządzeń Zigbee

![Kanały gniazdka i czujnika oraz pilot bez własnego kanału](../img/panel-urzadzenia-zigbee.png)

Sekcja **Urządzenia Zigbee** (zakładka „Urządzenia”, gdy sieć działa) pokazuje wszystkie urządzenia sparowane w sieci - także te bez kanału SUPLA: nieobsługiwane, ustawione „bez kanału”, piloty i urządzenia, których rozpoznanie się nie skończyło (oznaczenie „nierozpoznane”). Koordynatora na liście nie ma.

W wierszu:

- numer w kółku - kanał SUPLA urządzenia (przy kilku - numery albo pierwszy i liczba pozostałych), „-” - urządzenie bez własnego kanału;
- nazwa (z kanału, nazwa lokalna albo model), rola i zasilanie, adres IEEE, producent, model i firmware;
- kanały i grupy jako odnośniki - przejście do rozwiniętego wiersza w zakładce „Kanały” - albo powód braku kanału: ten sam co na liście [Urządzenia bez kanału](kanaly.md#urządzenia-bez-kanału) („typ urządzenia jeszcze nieobsługiwany”, „bez kanału SUPLA (wybór w panelu)”, „pilot…”), a także „rozpoznanie niedokończone” i „czeka na wybór z okna parowania”;
- stan: dostępne / offline według łącznika (jego pytania do urządzeń zasilanych z sieci mają pierwszeństwo przed biblioteką zha - patrz [Dostępność](#dostępność)), LQI i „widziane” (ostatni komunikat).

„Szczegóły” rozwijają [datę sparowania](panel.md#data-sparowania), adres sieciowy (NWK), LQI i RSSI, quirk, stan rozpoznania, dostępność według łącznika i zha, sposób sprawdzania (pytania bramki albo tylko komunikaty urządzenia na baterii) i endpointy. Przyciski - tylko te, które panel ma także w innych miejscach: **Znajdź** (gdy urządzenie ma klaster Identify i jest kanałem albo światłem sterowanym z panelu), **Dodaj kanał** (dla obsługiwanego endpointu bez kanału), **Zmień nazwę** (urządzenie bez kanału - nazwę kanału zmienia się w zakładce „Kanały”), **Rozpoznaj ponownie**, **Diagnostyka** i **Usuń z sieci Zigbee** (tylko urządzenie bez kanału i spoza grup). Bez hasła panelu lista jest tylko do podglądu.

Lista pochodzi z `GET /api/zigbee/devices` (tylko odczyt, bez klucza sieci) i odświeża się co 2 s, gdy zakładka jest otwarta.

### Czujnik ruchu eWeLink MS01

Bramka rozpoznaje eWeLink MS01 (SONOFF SNZB-03) po producencie, modelu i klastrze IAS Zone. Przy włączonym automatycznym dodawaniu kanał ruchu powstaje także wtedy, gdy czujnik zasnął przed pierwszym odczytem. Przy wyłączonym dodaj go z listy [Urządzenia bez kanału](kanaly.md#urządzenia-bez-kanału).

Do pierwszego odczytu stan jest nieznany. Przejdź przed czujnikiem, żeby go wybudzić. Bramka pyta o brakujący typ lub stan strefy po wybudzeniu czujnika ruchu, otwarcia lub zalania. Gdy przejście przed czujnikiem nic nie zmienia, sprawdź baterię i sparuj go ponownie blisko bramki. Obsługa sprawdzona testami z atrapami, jeszcze nie na sprzęcie.

### Czujnik obecności Tuya TS0601

Wariant `_TZE204_sxm7l9xa` przekazuje obecność jako raport Tuya DP 105. Po otrzymaniu pierwszego raportu bramka rozpoznaje go jako czujnik ruchu. Dopóki raport nie nadejdzie, stan pozostaje nieznany. Inne urządzenia z oznaczeniem TS0601 mogą mieć inne funkcje.

W **Parowanie → Urządzenia Zigbee → Szczegóły** z radiem `m2s-ncp` widać liczbę raportów odległości (DP 109), obecności (DP 105), światła (DP 104) i innych ramek Tuya od startu obsługi Zigbee. Identyczne powtórzenia to kolejne ramki o tej samej treści i numerze w odstępie poniżej 10 sekund. Wliczają się do sumy. Dużo raportów odległości nie oznacza wielu wykryć ruchu.

[Ustawienia tego wariantu](https://www.zigbee2mqtt.io/devices/ZY-M100-S_1.html) nie przewidują zmiany interwału raportowania. Opóźnienie wykrycia i czas zaniku dotyczą obecności.

Eksperymentalnie można ograniczyć odpowiedzi bramki na niezmienioną odległość. Domyślnie bramka odpowiada normalnie. W katalogu instalacji z dodatkiem NCP wykonaj `docker compose exec -T bridge touch /zigbee/limit-tuya-dp109 && docker compose restart bridge`. Żeby wyłączyć, zamień `touch` na `rm -f` i wykonaj polecenie ponownie. Restart na chwilę przerywa pracę łącznika.

Po 20 sekundach bez identycznych powtórzeń bramka może pomijać przez 10 sekund kolejne odpowiedzi ZCL o sukcesie dla tej samej odległości po udanej wysyłce. Wszystkie raporty nadal trafiają do ZHA. Potwierdzenia APS pozostają bez zmian. Czujnik może ponowić transmisję, gdy nie dostanie odpowiedzi ZCL. Jeśli wróci numer pominiętego raportu w ciągu 10 sekund, bramka wraca do pełnych odpowiedzi dla tego czujnika do restartu obsługi Zigbee.

## Ustawienia w urządzeniu

Zachowanie po powrocie zasilania, jasność po włączeniu i czas włączania ustawia się w szczegółach kanału, tak samo dla Zigbee i Matter - opis: [Ustawienia w urządzeniu](kanaly.md#ustawienia-w-urządzeniu). Dla Zigbee to standardowe atrybuty ZCL (On/Off `0x4003`, Level Control `0x0010`, `0x0011`, `0x4000`, Color Control `0x4010`), zapisywane wprost i potwierdzane odczytem. Przycisk **Odczytaj z urządzenia** pyta urządzenie o wszystkie te atrybuty - także o te, których łącznik jeszcze nie zna; których urządzenie nie ma, znikają z listy. Ustawienia producentów zapisane we własnych atrybutach (np. „power on state” w gniazdkach Tuya, opcje Aqara) nie są obsługiwane.

Światłu Zigbee możesz też ustawić [maksymalną jasność](kanaly.md#maksymalna-jasność-światła-zigbee), np. gdy zasilacz LED nie wyrabia przy 100%.

**Sprawdzone na sprzęcie (2026-12-17, właściciel, żarówka Zigbee Adeo ZBEK-5):** „Po powrocie zasilania” działa w obie strony - ustawione „wyłączona”: po odłączeniu i ponownym włączeniu prądu żarówka zostaje zgaszona; ustawione „włączona”: po powrocie prądu się zapala. Zapis potwierdzony odczytem z urządzenia w ok. 200 ms, żarówka po powrocie zasilania wróciła do sieci w ciągu kilku sekund. Pozostałe ustawienia (jasność i barwa po powrocie zasilania, jasność po włączeniu, czas włączania i wyłączania) żarówka zwraca przy odczycie, ale ich działania jeszcze nie sprawdzano. Na urządzeniach Matter niesprawdzone.

## Grupy świateł

Od wersji 0.11.1 [GLEDOPTO GL-SD-001P](https://www.zigbee2mqtt.io/devices/GL-SD-001P.html) jest rozpoznawany jako ściemniacz (WW). Można go włączać, wyłączać i zmieniać jasność. Wybierz grupę z regulacją jasności. Urządzenie zgłasza klaster koloru, choć nie reguluje temperatury bieli.

Grupa świateł może łączyć żarówki Matter i Zigbee. Od wersji 0.9.0 grupa z samą jasnością przyjmuje światła WW, WS i CWS, grupa z regulacją bieli przyjmuje WS i CWS, a grupa kolorowa tylko CWS. Dla członków Zigbee łącznik zakłada dodatkowo **natywną grupę Zigbee** (nazwa `m2s:<nazwa grupy>`), więc co najmniej dwie żarówki dodane do tej grupy dostają wspólną ramkę dla danego polecenia. Jasność i biel to dwie osobne komendy. Przy różnych zakresach temperatury bieli lub różnej maksymalnej jasności bramka może sterować lampami osobno. Żarówki Matter zawsze dostają własne polecenia. [Zasady dobierania świateł do grup](kanaly.md#grupy-świateł).

Grupa steruje wspólnymi funkcjami świateł. Przy sterowaniu pojedynczą żarówką dostępne są wszystkie jej funkcje. Na koordynatorze ESP32-C5 sprawdziliśmy rozjaśnianie i gaszenie grupy pięciu żarówek IKEA TRÅDFRI GU10 WS. [Dlaczego jasność po włączeniu mogła spaść do kilku procent](kanaly.md#dlaczego-jasność-po-włączeniu-mogła-spaść-ze-100-do-kilku-procent).

## Kanał radiowy i zakłócenia

![Sieć Zigbee z wynikiem skanu i przykładowym błędem nadawania](../img/panel-zigbee.png)

Wybierz „Sieć” → „Zigbee” i rozwiń „Kanał radiowy i zakłócenia”.

- **Skanuj zakłócenia** - pomiar energii na kanałach 11-26 (kilka sekund, sieć działa dalej). Niższa wartość = ciszej; najcichsze kanały są zaznaczone na zielono, bieżący obwódką.
- **Przenieś sieć na ten kanał** - urządzenia dostają polecenie zmiany kanału. Urządzenia na baterii przechodzą dopiero po obudzeniu, część może wymagać ponownego parowania. Po zmianie łącznik od razu zapisuje kopię sieci.

Gdy radio nie może nadać ramki (np. silne Wi-Fi albo mikrofalówka w pobliżu - błąd „kanał radiowy zakłócony”), polecenie kończy się błędem w panelu, a ostatnie błędy nadawania są na liście „Błędy nadawania Zigbee”. W próbie na sprzęcie silne zakłócenia przy hoście czasem uniemożliwiały pracę na kanałach 14-26 - warto zacząć od skanu.

## Mapa sieci

Zakładka „Sieć” → „Mapa sieci” ma przełącznik **Thread (Matter) / Zigbee**. Mapa Zigbee pokazuje koordynator, routery (urządzenia zasilane z sieci) i urządzenia na baterii pod ich rodzicem, z jakością łączy 0-3 wyliczoną z LQI (0-255) z tablic sąsiadów. „Odśwież” pyta tylko koordynator i routery - urządzeń na baterii nie budzi. Opis rysunku: [Mapa sieci](mapa-sieci.md).

![Mapa sieci Zigbee (przykładowe dane)](../img/panel-mapa-zigbee.png)

## Dostępność

Urządzenie Zigbee bez znaku życia przechodzi w stan „niedostępne”, a jego kanał w SUPLA w offline. Kanały czujników (`...Parsed`) - tak jak dla Matter - nie przechodzą w offline, tylko pokazują brak pomiaru ([Dostępność](../informacje/jak-to-dziala.md#dostępność-offline)).

**Urządzenia zasilane z sieci** (gniazdka, żarówki, przekaźniki - w sieci Zigbee to routery) łącznik sprawdza sam:

- każda ramka od urządzenia (raport, odpowiedź, ogłoszenie) to znak życia;
- urządzenie, które milczy 180 s (`M2S_ZIGBEE_PING`), dostaje pytanie - odczyt jednego atrybutu (wersja ZCL z klastra Basic, a gdy go nie ma - stan On/Off). Gniazdko, które samo raportuje np. moc co kilka sekund, nie dostaje pytań wcale;
- bez odpowiedzi łącznik ponawia pytanie co 90 s. **Po czterech nieudanych pytaniach z rzędu** (`M2S_ZIGBEE_PING_FAILURES`) oznacza urządzenie jako niedostępne. Przy domyślnych ustawieniach i bez poleceń trwa to zwykle około 7,5-8 minut od ostatniej ramki;
- po nieudanej komendzie, zapisie lub odczycie łącznik od razu zleca dodatkowe sprawdzenie. Liczy się ono jak jedno pytanie. Błąd polecenia widać od razu. Odpowiedź urządzenia z odmową to znak życia;
- po oznaczeniu urządzenia jako niedostępnego łącznik sprawdza je po minucie, potem po kolejnych 2 i 4 min, a następnie co 5 min. Każde takie sprawdzenie to jedno pytanie bez ponowień przez zigpy. Jeśli urządzenie wróci bez wysłania żadnej wiadomości, wykrycie powrotu może więc potrwać około 5 min. Łącznik odrzuca komendy do niedostępnego urządzenia od razu;
- **powrót:** urządzenie po powrocie zasilania ogłasza się w sieci (w dzienniku zigpy „Device 0x... joined the network”). Łącznik po ok. 1 s odczytuje wprost z urządzenia jego stan (włączone/wyłączone, jasność, barwa, pozycja rolety - te atrybuty, które urządzenie już zgłaszało) i dopiero ze świeżym stanem przywraca kanał, zwykle w 1-2 s. To ważne przy ustawieniu „Po powrocie zasilania”: żarówka mogła się zapalić albo zgasić inaczej, niż pamięta łącznik. Ten sam odczyt jest po każdym ponownym dołączeniu, także gdy łącznik nie zdążył uznać urządzenia za niedostępne (krótka przerwa w zasilaniu). W dzienniku: „stan odczytany po ponownym dołączeniu”.

Łącznik rozpoczyna najwyżej pięć sprawdzeń w ciągu 5 s, po jednym na sekundę. Jednocześnie mogą trwać dwa. Odstęp przed pierwszym pytaniem wynosi co najmniej tyle sekund, ile urządzeń podlega sprawdzaniu. Kolejne próby przed oznaczeniem urządzenia jako niedostępnego mają o połowę krótszy odstęp.

W **Parowanie → Urządzenia Zigbee → Szczegóły** dla koordynatora `m2s-ncp` pojawia się wiersz **Wysyłki do urządzenia** po pierwszej zakończonej wysyłce do znanego urządzenia. Liczniki dotyczą bieżącego uruchomienia kontrolera Zigbee w łączniku. Obejmują też pytania o dostępność. Wewnętrzne ponowienia po zajętości radia liczą się jako jedna wysyłka. Ruch grupowy i rozgłoszeniowy jest pomijany. Przy błędzie widać ostatni kod APS, ZNCP lub opis problemu z połączeniem oraz czas zdarzenia. Wyniki odebrane z radia po zakończeniu oczekiwania przez łącznik są wliczone do wysyłek i dodatkowo pokazane osobno. Taki wynik może oznaczać zarówno sukces, jak i błąd. Sam błąd wysyłki nie przesądza o niedostępności urządzenia.

Przy błędach zobaczysz też liczniki według rodzaju wysyłki. **Odczyt Basic** obejmuje m.in. pytania o dostępność. **Odpowiedź domyślna ZCL** to odpowiedź bramki np. na raport urządzenia. Kod `0xA7` oznacza brak potwierdzenia APS, a `0xD0` nieudaną próbę znalezienia trasy. Przy porównywaniu wyników zestawiaj tę samą kategorię w równych przedziałach czasu. Pojedyncze polecenie może skutkować kilkoma wysyłkami.

**Urządzenia na baterii** (czujniki, piloty) śpią i budzą się tylko na chwilę, więc pytanie i tak by do nich nie doszło - łącznik ich nie pyta. Zostaje im czas biblioteki `zha`: niedostępne po 6 godzinach bez żadnej ramki (`M2S_ZIGBEE_BATTERY_TIMEOUT`). Krótszego progu celowo nie ustawiamy: wiele czujników odzywa się tylko przy zdarzeniu albo raporcie co godzinę lub rzadziej, więc krótszy próg dawałby fałszywe „niedostępne”.

Biblioteka `zha` sama też sprawdza urządzenia zasilane z sieci, ale ostrożnie: dopiero po `M2S_ZIGBEE_MAINS_TIMEOUT` ciszy (u nas 600 s, w `zha` domyślnie 2 godziny), potem co 30-45 s dwa pytania, więc w praktyce po kilkunastu minutach. Zostaje to jako zabezpieczenie, a przy `M2S_ZIGBEE_PING=0` (sprawdzanie łącznika wyłączone) jest jedynym mechanizmem.

**Radio, które przestało nadawać.** Zdarzyło się na sprzęcie (grudzień 2026): płytka radia Zigbee (`ot_rcp`) zresetowała się pod pracującym serwerem Ziggurat, a ten nie zauważył restartu - działał dalej, ale każda ramka kończyła się `unexpected transmit failure: Failed` i wszystkie urządzenia zostały niedostępne do ręcznego restartu usług. Łącznik pilnuje tego sam: gdy **wszystkie** urządzenia zasilane z sieci są niedostępne, a radio od 5 minut nie odebrało żadnej ramki, łącznik najpierw pyta samo radio (Ziggurat: krótki skan zakłóceń na kanale sieci, który wymaga płytki; dongle i pudełko z koordynatorem: zwykłe pytanie do układu). Gdy radio odpowiada, to urządzenia milczą (np. jedyne gniazdko wyjęte z prądu) - łącznik zapisuje to w dzienniku i nic nie zmienia. Dopiero gdy radio nie odpowiada w 20 s, łącznik łączy się z nim od nowa (przy połączeniu serwer Ziggurat ustawia płytkę od początku). Kolejne próby co 15 min, 30 min, 1 h, ... najwyżej co 4 h, nigdy w trakcie parowania ani zmiany kanału; pierwsza ramka od urządzenia kończy liczenie. Panel (zakładka „Sieć” → „Zigbee”) pokazuje wtedy ostrzeżenie z godziną i poleceniem ręcznej naprawy właściwym dla trybu radia, np. przy płytce ESP z Zigguratem:

```bash
sudo docker compose restart zigbee-serial ziggurat bridge
```

Przy donglu po USB wystarczy `sudo docker compose restart bridge`, a przy pudełku z koordynatorem - ponowne uruchomienie pudełka w zakładce „Sieć” → „Radia”. Usługi do polecenia podaje dodatek compose (`M2S_ZIGBEE_SERVICES`).

**Pudełko z koordynatorem: przerwy w łączu.** Sieć działa w pudełku także bez łącznika, więc przerwa w łączu z pudełkiem nie jest awarią urządzeń. Łącznik pyta pudełko co 30 s; gdy nie odpowie w 10 s (np. sesja TLS zawieszona przez Wi-Fi), łączy się z nim od nowa ze wznowieniem zdarzeń i pyta drugi raz - dopiero potem uznaje radio za utracone i uruchamia Zigbee od nowa. Kanały urządzeń Zigbee przechodzą w offline dopiero, gdy radio nie wróci w 90 s (`M2S_ZIGBEE_OFFLINE_GRACE` w `.env`, 0-600 s; przy innych radiach domyślnie 0 - offline od razu). W tym czasie SUPLA pokazuje ostatni stan, a polecenia są odrzucane.

Przy prawdziwej awarii prądu wszystkich urządzeń próby są nieszkodliwe (kilka sekund ponownego łączenia z radiem). Napisane i sprawdzone testami; samo ponowne połączenie łącznika z serwerem Ziggurat na sprzęcie - opis w [planie prac](../dla-rozwijajacych/plan-esp-import-zigbee.md#stan-realizacji). Najczęstszą przyczynę - skrypt hosta otwierający port radia w użyciu - usunięto ([Rozwiązywanie problemów](rozwiazywanie-problemow.md#zigbee-przestaje-działać-po-uruchomieniu-skryptu-pudełka-albo-kreatora)).

Grupa świateł jest dostępna, dopóki odpowiada choć jedno jej światło (tak samo jak dla Matter); polecenie grupy trafia tylko do dostępnych świateł. Ramka do natywnej grupy Zigbee nie ma potwierdzenia, więc nie wykrywa niedostępnych członków - robi to sprawdzanie każdego światła z osobna.

### Co oznacza brak potwierdzenia po kliknięciu przełącznika?

W zakładce „Kanały” przełącznik pokazuje ostatni znany stan urządzenia. Podczas wysyłania zobaczysz „Włączanie…” albo „Wyłączanie…”. Poczekaj na wynik. Możesz w tym czasie korzystać z innych urządzeń. Komunikat dotyczy także urządzeń bez kanału SUPLA.

![Przykładowy błąd trasy do gniazdka w panelu na telefonie](../img/panel-zigbee-brak-trasy.png){ width="396" }

Na koordynatorze M2S-ZNCP bramka czeka na odpowiedź urządzenia. Gdy wysyłka się nie powiedzie, sprawdza nowy raport stanu lub próbuje odczytać stan bezpośrednio z urządzenia. Po błędzie trasy (`0xD0`) może wyszukać adres urządzenia i ponowić polecenie **jeden raz**. Po samym braku potwierdzenia (`0xA7`) sprawdza stan bez powtarzania polecenia. Całość może potrwać ponad 30 sekund. Dotyczy to przycisków włączania i wyłączania pojedynczego urządzenia z panelu.

Brak odpowiedzi nie przesądza, czy lampa zgasła. Sprawdź ją na miejscu lub poczekaj na nowy raport. Na [mapie](mapa-sieci.md) sprawdź też, czy router pośredniczący ma zasilanie i jest dostępny. Mapa może pokazywać ostatnio znaną trasę. Świeże „Ostatnio widziane” oznacza, że do bramki dotarła wiadomość. Urządzenie mogło w niej przesłać inne dane niż stan przełącznika.

## Aktualizacje firmware

Urządzenia Zigbee z klastrem OTA są w zakładce „Ustawienia” → „Aktualizacje” obok urządzeń Matter (oznaczenie „Zigbee”). Sprawdzanie w internecie jest domyślnie wyłączone; po włączeniu wybierasz źródła plików: serwery producentów (IKEA, Ledvance, Sonoff), indeks zigpy-ota albo indeks społeczności Zigbee2MQTT. Własny plik od producenta wgrywa się przyciskiem „Plik…”. Nic nie instaluje się samo, naraz trwa jedna aktualizacja Zigbee, a przesyłanie można przerwać. Szczegóły: [Aktualizacje - firmware urządzeń Zigbee](aktualizacje.md#firmware-urządzeń-zigbee).

Przy pudełku Zigbee w Wi-Fi przesyłanie jest wolniejsze i znosi przerwy w łączu do 60 s; przy dłuższych łącznik ponawia przesyłanie (dwa razy).

## Kopia zapasowa

`host/backup.sh` zapisuje `data/zigbee/` razem z resztą `data/`; bazę `zigbee.db` kopiuje przez działający łącznik (`m2s-bridge zigbee-backup`), bez zatrzymywania. Przy radiu ESP (Ziggurat) baza łącznika jest **jedynym** miejscem, gdzie zapisana jest sieć. Odtworzenie: [Kopia zapasowa](kopia-zapasowa.md).

## Ustawienia

Zmienne w `.env` (dodatki compose ustawiają radio i ścieżkę same):

| Zmienna | Znaczenie |
| --- | --- |
| `M2S_ZIGBEE_RADIO` | `znp`, `ezsp` (dodatek usb) albo `ziggurat` (dodatek esp); puste = Zigbee wyłączone |
| `M2S_ZIGBEE_CHANNEL` | kanał proponowany w kreatorze nowej sieci (11-26) |
| `ZIGBEE_DEVICE`, `ZIGBEE_RCP_DEVICE` | port radia na hoście, domyślnie `/dev/zigbee` i `/dev/zigbee-rcp` |
| `M2S_ZIGBEE_PING` | cisza (s), po której łącznik pyta urządzenie zasilane z sieci; domyślnie 180, 30-3600, `0` wyłącza ([Dostępność](#dostępność)) |
| `M2S_ZIGBEE_PING_FAILURES` | nieudane pytania z rzędu do stanu „niedostępne”, domyślnie 4 (1-10) |
| `M2S_ZIGBEE_MAINS_TIMEOUT`, `M2S_ZIGBEE_BATTERY_TIMEOUT` | czas bez znaku życia do stanu „niedostępne” według biblioteki `zha` (s), domyślnie 600 (zabezpieczenie dla zasilanych z sieci) i 21600 (na baterii) |

## Licencje bibliotek Zigbee

Obraz łącznika zawiera biblioteki `zha`, `zha-quirks` i `zigpy-ziggurat` (Apache-2.0) oraz `zigpy`, `zigpy-znp` i `bellows` (GPL-3.0). Obraz jako całość podlega więc w praktyce GPL-3.0; pliki tego projektu zostają na licencji GPL-2.0-or-later. Serwer Ziggurat (Apache-2.0) jest osobnym, niezmienionym obrazem.

## Przekaźnik Tongou TO-Q-SY1-ZT

Model Zigbee `TS0011` o identyfikatorze producenta `_TZ3000_gzvniqjb` ma zasilanie sieciowe. Panel pokazuje je prawidłowo mimo flagi urządzenia sugerującej baterię. W sieci Zigbee urządzenie pozostaje węzłem końcowym (`EndDevice`), a bramka ustala jego dostępność na podstawie odebranych komunikatów. Przekaźnik można włączać i wyłączać z zakładki **Kanały** w sekcji **Urządzenia bez kanału**. [Instrukcja producenta](https://www.tongou.com/de/wp-content/uploads/2024/07/SY1-SY2-Din-Rail-Smart-Switch-Operating-Manual-1.pdf#page=3), [identyfikatory Zigbee modelu](https://dresden-elektronik.github.io/deconz-rest-doc/devices/tuya/_TZ3000_gzvniqjb_din_rail_switch/).
