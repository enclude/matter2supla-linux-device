# matter2supla-linux-device

Bramka na Linuksie łączy urządzenia **Matter** (Thread i Wi-Fi), **Zigbee**, klimatyzatory **Midea** i licznik trójfazowy **DTSU** z SUPLA Cloud. Sterujesz nimi w aplikacji SUPLA i w lokalnym panelu WWW. Kanały należą do jednego urządzenia „Matter2Supla”.

**[Wydanie 0.15.1](docs/wydania/v0.15.1.md)** dodaje [maksymalną jasność światła Zigbee](docs/instrukcja/kanaly.md#maksymalna-jasność-światła-zigbee): 100% z SUPLA odpowiada wybranej jasności urządzenia, np. gdy zasilacz LED nie działa stabilnie przy pełnej mocy.

**[Wydanie 0.15.0](docs/wydania/v0.15.0.md)** pokazuje [datę sparowania urządzeń](docs/instrukcja/panel.md#data-sparowania), porządkuje listę [pilotów](docs/instrukcja/akcje-lokalne.md#piloty) naprawia kontrolę kopii zapasowych i daje czytelniejsze komunikaty przy parowaniu i aktualizacji. Dołącza też eksperymentalne obrazy koordynatora Zigbee dla ESP32-C5 i XIAO ESP32-C6 z poprawką parowania.

**[Wydanie 0.13.4](docs/wydania/v0.13.4.md)** zmienia krok przycisków „+” i „-” w [termostatach Midea w SUPLA](docs/instrukcja/midea.md#sterowanie-ręczne) na 1°C. Panel lokalny i program tygodniowy zachowują krok 0,5°C.

**[Wydanie 0.13.3](docs/wydania/v0.13.3.md)** pozwala wysyłać do SUPLA [energię pobraną i oddaną w kWh](docs/instrukcja/dtsu.md#energia-w-supla) na dotychczasowym kanale DTSU. Opcję włączysz w ustawieniach licznika.

**[Wydanie 0.13.2](docs/wydania/v0.13.2.md)** poprawia rozjaśnianie żarówek Zigbee IKEA TRÅDFRI przy zmianie barwy oraz zachowuje funkcję „Znajdź” w SUPLA podczas rozruchu bramki.

**[Wydanie 0.13.1](docs/wydania/v0.13.1.md)** dodaje [odczyt DTSU](docs/instrukcja/dtsu.md), [program tygodniowy Midea](docs/instrukcja/midea.md#program-tygodniowy) i [zmianę połączenia radia między Wi-Fi a USB](docs/instrukcja/zmiana-polaczenia-radia.md). Przy sterowaniu Zigbee panel pokazuje wynik obok przełącznika. Bramka sprawdza jasność po rozjaśnieniu lampy i ponawia rozpoznawanie pilota po wybudzeniu.

**[Wydanie 0.13.0](docs/wydania/v0.13.0.md)** dodaje [klimatyzatory Midea](docs/instrukcja/midea.md). Włącz opcję w ustawieniach, wyszukaj urządzenie w sieci i steruj nim lokalnie. Termostat i termometr pokojowy dodasz do SUPLA po osobnym potwierdzeniu. Przy [parowaniu Zigbee](docs/instrukcja/zigbee.md#gdy-parowanie-trwa-zbyt-długo) panel pokazuje, na którym etapie zatrzymało się rozpoznawanie urządzenia.

**[Wydanie 0.12.0](docs/wydania/v0.12.0.md)** dodaje [pierwszą instalację w przeglądarce](docs/pierwsze-kroki/instalacja-www.md), prowadzi przez przeniesienie Matter i Zigbee oraz pokazuje rodzaje wysyłek i ponowienia w diagnostyce Zigbee.

**[Wydanie 0.11.1](docs/wydania/v0.11.1.md)** rozpoznaje GLEDOPTO GL-SD-001P jako ściemniacz z regulacją jasności (WW).

**[Wydanie 0.11.0](docs/wydania/v0.11.0.md)** dodaje wykrywanie i przygotowanie radia USB w kreatorze instalacji. Panel pokazuje [błędy wysyłek do urządzeń Zigbee](docs/instrukcja/zigbee.md#dostępność). Łącznik sprawdza urządzenie po 180 s ciszy i oznacza je jako niedostępne po czterech nieudanych sprawdzeniach. Wtedy stopniowo wydłuża odstęp między pytaniami do 5 min. Na wiadomość z urządzenia reaguje od razu.

**[Wydanie 0.10.2](docs/wydania/v0.10.2.md)** pokazuje gniazdko IKEA GRILLPLATS i jego licznik w jednym wpisie w sekcji „Urządzenia bez kanału”.

**[Wydanie 0.10.1](docs/wydania/v0.10.1.md)** zachowuje rozwinięte grupy i zaznaczenie tekstu podczas odświeżania panelu. Ułatwia też kopiowanie grup i akcji pilotów do Markdown. Po aktualizacji przeładuj otwarte karty panelu.

**[Wydanie 0.10.0](docs/wydania/v0.10.0.md)** pokazuje model żarówki lub sterownika obok nazwy własnej w [grupach świateł](docs/instrukcja/kanaly.md#grupy-świateł).

**[Wydanie 0.9.2](docs/wydania/v0.9.2.md)** pokazuje [ostatni gest pilota](docs/instrukcja/akcje-lokalne.md#piloty), rozpoznaje IKEA E1743 po modelu i usuwa przyczynę zatrzymania kopii w kroku 3/6 aktualizacji z terminala.

**[Wydanie 0.9.1](docs/wydania/v0.9.1.md)** dodaje zmianę nazwy grupy, przypisanie światła bez kanału do grupy oraz [dodawanie gniazdka GRILLPLATS razem z licznikiem](docs/instrukcja/kanaly.md#gniazdko-z-licznikiem-energii).

**[Wydanie 0.9.0](docs/wydania/v0.9.0.md)** umożliwia tworzenie [grup świateł Matter i Zigbee o różnych możliwościach](docs/instrukcja/kanaly.md#grupy-świateł). Typ kanału grupy określa zakres wspólnego sterowania. Urządzenie można przypisać do jednej grupy. Każde światło zachowuje swoje funkcje przy sterowaniu indywidualnym.

**[Wydanie 0.8.4](docs/wydania/v0.8.4.md)** porządkuje [panel na komputerze i telefonie](docs/instrukcja/panel.md), pokazuje nazwy z Zigbee2MQTT w kanałach i grupach oraz dodaje aktywne wykrywanie urządzeń po nowym imporcie. Host domyślnie aktualizuje bramkę raz w miesiącu i restartuje łącznik we wtorki. [Harmonogram i wyłączanie automatycznej aktualizacji](docs/instrukcja/aktualizacje.md#automatyczna-aktualizacja-bramki).

**[Wydanie 0.8.3](docs/wydania/v0.8.3.md)** dodaje import ZIP z Zigbee2MQTT i sterowanie bez kanału SUPLA. Poprawia import z ESP i obsługę tras Thread w kontenerach Proxmox. Z wersji 0.8.0 i 0.8.1 przejdź na 0.10.2 [z konsoli hosta](docs/instrukcja/aktualizacje.md).

**[Wydanie 0.8.1](docs/wydania/v0.8.1.md)** pozwala [przenieść sieć Thread i sparowane urządzenia Matter](docs/instrukcja/import-z-esp.md#który-tryb-wybrać) także z ESP 0.1.39 i 0.1.40. Dodaje grupy świateł z samą regulacją jasności oraz wybór anteny na XIAO ESP32-C6 z odpowiednim firmware.

Aktualizacja z 0.6.0 i 0.7.0 działa z panelu lub przez `sudo ./host/update.sh`. Starsza instalacja wymaga [jednorazowego przeniesienia danych z wersji 0.5.x i starszych](docs/instrukcja/aktualizacje.md#aktualizacja-z-wersji-05x-i-starszych). Samo `host/update.sh` nie wystarczy.

```text
GRILLPLATS / KAJPLATS / czujniki
   │ Matter over Thread (802.15.4)
ESP32-C6 (pudełko Thread) ──Wi-Fi──┐
ESP32-C5 (pudełko Zigbee NCP) ─Wi-Fi──┼─ host Linux (Raspberry Pi)
                                    ├─ otbr (opcjonalnie) OpenThread Border Router
                                    ├─ matter-server  kontroler Matter (matterjs-server, WebSocket)
                                    ├─ bridge         łącznik Matter ⇄ MQTT + panel WWW (ten projekt)
                                    ├─ mqtt           Mosquitto
                                    └─ supla          supla-device dla Linuksa ⇄ SUPLA Cloud
```

Wszystkie usługi działają w kontenerach (`docker compose`) w sieci hosta - Matter wymaga IPv6, multicastu i mDNS. Powyżej pokazano bieżący układ poligonu RPi: radia Thread i Zigbee są pudełkami ESP po Wi-Fi. Obsługiwany jest także wariant z radiem Thread `ot_rcp` podłączonym przez USB oraz inne warianty Zigbee opisane w dokumentacji.

## Wymagania

- **Host:** Raspberry Pi z 64-bitowym systemem (sprawdzone na RPi 4B, Raspberry Pi OS / Debian 13 arm64), podłączony do LAN. Inny Linux też się nadaje, ale nie WSL2.
- **Radio Thread:** pudełko ESP32-C6/C5 po Wi-Fi albo płytka ESP32-C5/C6 z firmware `ot_rcp`, podłączona portem **UART** przez przedłużacz do USB 2.0.
- **Radio Zigbee przez Wi-Fi:** polecamy [ESP32-C5](docs/pierwsze-kroki/sprzet.md#radio-zigbee). Wi-Fi może działać na 5 GHz, a Zigbee na 2,4 GHz. Nawet przy różnych pasmach znaczenie ma priorytet radia. [Pomiary na C5](docs/dla-rozwijajacych/plan-zigbee-koordynator-esp.md#priorytet-zigbee-na-c5) obejmują eksperymentalny wariant, który podnosi go tylko podczas nadawania Zigbee.
- **Bluetooth:** adapter hosta albo telefon z Web Bluetooth w panelu; bieżący poligon RPi używa telefonu.
- Konto SUPLA z włączonym dodawaniem urządzeń (cloud.supla.org → „Moja SUPLA” → rejestracja urządzeń).

## Szybki start

**Nowa instalacja z telefonu lub komputera.** Uruchom [instalator WWW](docs/pierwsze-kroki/instalacja-www.md) na świeżym hoście z Linuksem.

```bash
curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash -s -- --web
```

W terminalu odczytaj adres HTTPS i jednorazowy kod. Porównaj odcisk certyfikatu z pokazanym w terminalu. W przeglądarce wybierzesz radia, ustawisz panel i zatwierdzisz instalację. Oba kreatory pytają o import z Matter2Supla ESP oraz z Zigbee2MQTT albo Z2S. Pliki wczytasz po zalogowaniu do zainstalowanej bramki.

[Instrukcja instalacji skryptem](docs/pierwsze-kroki/instalacja.md) zawiera zrzuty kreatora i schematy połączeń [przez USB](docs/pierwsze-kroki/instalacja.md#oba-radia-przez-usb), [przez Wi-Fi](docs/pierwsze-kroki/instalacja.md#oba-radia-przez-wi-fi) i [z jednym radiem przy hoście](docs/pierwsze-kroki/instalacja.md#thread-przez-usb-zigbee-przez-wi-fi).

1. **Radio.** Od wersji 0.11.0 [kreator](docs/pierwsze-kroki/instalacja.md#wykrywanie-i-przygotowanie-radia-przez-usb) wykrywa radia USB, proponuje użycie gotowej płytki lub wgranie firmware po potwierdzeniu. Możesz też wgrać potrzebny firmware na płytkę prosto z przeglądarki: **<https://matter2supla.zjawa.tech>**. Strona obsługuje radio Thread po USB, radio Zigbee i pudełko radiowe Thread lub Zigbee po Wi-Fi. Uwaga: wgranie kasuje dotychczasowy firmware płytki. Wybór płytki: [docs/pierwsze-kroki/sprzet.md](docs/pierwsze-kroki/sprzet.md); samodzielna budowa i wgranie przez esptool: [docs/pierwsze-kroki/radio.md](docs/pierwsze-kroki/radio.md).

2. **Instalacja.** Na Raspberry Pi (Debian, Ubuntu albo Raspberry Pi OS, 64-bit, w sieci lokalnej) jedno polecenie:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash
   ```

   Skrypt pobiera najnowsze wydanie jako root do `/opt/matter2supla` i uruchamia kreator: pyta o interfejs sieci, panel, radio Thread (pudełko w Wi-Fi albo dongle USB), Zigbee, Bluetooth i konto SUPLA, pokazuje podsumowanie i dopiero po potwierdzeniu instaluje Dockera, ustawia system, tworzy sieć Thread, uruchamia usługi i włącza codzienną kopię zapasową. Pudełku radiowemu podłączonemu kablem ustawia Wi-Fi i przejmuje je. Przy ponownym uruchomieniu sprawdź proponowane zmiany w podsumowaniu. Kto woli najpierw przeczytać skrypt, pobiera go `curl -fsSLo` i uruchamia `sudo bash m2s-install.sh`. Opis, pytania i opcje bez pytań: [docs/pierwsze-kroki/instalacja.md](docs/pierwsze-kroki/instalacja.md).

   Katalog projektu musi należeć do roota (skrypty hosta działają jako root i sprawdzają to przy każdym uruchomieniu); nie instaluj w katalogu domowym. Odtwarzanie i stan początkowy z panelu są domyślnie wyłączone (`M2S_HOST_MAINTENANCE=1` w `.env` je włącza); kopie działają zawsze. Opis: [docs/informacje/bezpieczenstwo.md](docs/informacje/bezpieczenstwo.md).

3. **Panel WWW.** [Wpisz konto SUPLA](docs/pierwsze-kroki/pierwsze-uruchomienie.md). Wybierz „Kanały” → „Dodaj urządzenie”. Dla [Matter](docs/pierwsze-kroki/parowanie.md) użyj kodu QR albo kodu numerycznego. Dla [Zigbee](docs/instrukcja/zigbee.md#parowanie) otwórz sieć i włącz tryb parowania w urządzeniu.

   ![Panel WWW - kanały SUPLA (przykładowe dane)](docs/img/panel-kanaly.png)

   Jak te urządzenia wyglądają w SUPLA (Cloud i aplikacja mobilna): [docs/informacje/widok-w-supla.md](docs/informacje/widok-w-supla.md).

4. **Kopia zapasowa** powstaje codziennie o 03:30; pobierz jedną od razu po pierwszym parowaniu i trzymaj poza urządzeniem: [docs/instrukcja/kopia-zapasowa.md](docs/instrukcja/kopia-zapasowa.md).

5. **Aktualizacja.** Host domyślnie instaluje nowsze oficjalne wydania w pierwszą środę miesiąca między 04:15 a 04:45, po wykonaniu kopii. Harmonogram możesz wyłączyć w panelu. Ręczna aktualizacja jest dostępna przez `sudo ./host/update.sh`. [Instrukcja aktualizacji](docs/instrukcja/aktualizacje.md#automatyczna-aktualizacja-bramki). Z wersji 0.5.x i starszych - raz przez przeniesienie danych do nowego klonu ([opis](docs/instrukcja/aktualizacje.md#aktualizacja-z-wersji-05x-i-starszych)).

## Najważniejsze ostrzeżenia

- **Typ kanału SUPLA jest trwały.** Nowe kanały dostają kolejne numery; kanał można usunąć pojedynczo w SUPLA Cloud (bramka dostosuje się sama) albo w panelu, razem z jego historią. Szczegóły: [docs/informacje/jak-to-dziala.md](docs/informacje/jak-to-dziala.md#trwałość-kanałów-supla).
- **Kopie zapasowe zawierają sekrety** (klucze sieci Thread, parowania Matter, tożsamość urządzenia SUPLA) - trzymaj je w bezpiecznym miejscu.
- **Panel tylko w sieci lokalnej.** Z sieci działa po HTTPS z certyfikatem lokalnego urzędu bramki (przeglądarka ostrzega, dopóki urzędu nie zainstalujesz - do parowania przez telefon wystarczy kliknąć ostrzeżenie; `M2S_WEB_TLS=off` wraca do HTTP). Nigdy nie wystawiaj go do Internetu; to samo dotyczy REST OTBR, WebSocket `matter-server` i brokera MQTT (domyślnie nasłuchują tylko na `127.0.0.1`).

## Stan projektu

Na Raspberry Pi 4B po wdrożeniu `014243d` (2026-12-19) sprawdzono uruchomienie usług, rejestrację SUPLA bez konfliktu kanałów i stronę logowania przez HTTPS. Widoki nowego panelu po zalogowaniu sprawdzono lokalnie w Chromium na atrapach.

Co obsługuje łącznik:

| Funkcja | Stan |
| --- | --- |
| [Trójfazowy licznik DTSU](docs/instrukcja/dtsu.md) | Jeden kanał SUPLA dla trzech faz. Od wersji 0.13.3 możesz też [włączyć przesyłanie obu stanów licznika w kWh](docs/instrukcja/dtsu.md#energia-w-supla). SUPLA pokazuje obie sumy całego licznika na L3. Sprawdzono odczyty z adaptera HTTP i przekazanie do testowego serwera SUPLA. |
| [Zmiana połączenia radia](docs/instrukcja/zmiana-polaczenia-radia.md) | `sudo ./host/switch-radio.sh --plan` pokazuje porty bez otwierania ich. Zmianę połączenia tej samej płytki Thread lub Zigbee w obie strony i powrót po błędzie sprawdzono na atrapach. |
| [Klimatyzatory Midea](docs/instrukcja/midea.md) | Opcja domyślnie wyłączona. Wykrywanie V3 po IP sprawdzono 20 grudnia 2026 r. na klimatyzatorze. Sterowanie, autoryzację, termostat i termometr pokojowy sprawdzono na atrapach z lokalnym MQTT i testowym serwerem SUPLA. |
| [Antena XIAO ESP32-C6](docs/pierwsze-kroki/pudelko-radiowe.md#antena-xiao-esp32-c6) | Od 0.8.1. Na XIAO z `zigbee-ncp` sprawdzono 2026-12-19 zmianę w obie strony przez HTTPS i powrót po 30 s bez potwierdzenia. Panel sprawdzono w Chromium z atrapą. Zasięgu Zigbee nie mierzono. |
| Gniazdko / przekaźnik (klaster OnOff) | GRILLPLATS na RPi 4B - sterowanie z SUPLA, przycisk, dostępność i licznik |
| [Nowy układ panelu](docs/instrukcja/panel.md#zakładki), krótsze karty kanałów i osobny wybór Matter lub Zigbee | napisane i sprawdzone w 24 testach Chromium z atrapami; na sprzęcie sprawdzono stronę logowania |
| [Panel WWW](docs/instrukcja/panel.md) - konto SUPLA, parowanie, sterowanie, diagnostyka i kopie | Na RPi sprawdzono zapis konta, parowanie kodem i zdjęciem QR, sterowanie, diagnostykę i kopię z panelu przed zmianą układu. Po aktualizacji do 0.8.4 na Proxmox LXC sprawdzono w Chromium wyszukiwanie, nazwy Zigbee, listy grup i tabele parametrów na komputerze i w emulacji telefonu. |
| Panel po HTTPS (urząd certyfikacji bramki albo własny certyfikat, przekierowanie HTTP z sieci) ([opis](docs/instrukcja/panel.md#https)) | działa na sprzęcie (2026-12-17, Raspberry Pi) |
| Parowanie przez Bluetooth telefonu (Chrome na Androidzie, kontroler w trybie pośrednika) zamiast adaptera serwera ([opis](docs/pierwsze-kroki/parowanie.md#bluetooth-telefonu-zamiast-serwera)) | działa na sprzęcie (2026-12-17): IKEA MYGGSPRAY sparowany za pierwszym razem w 86 s, na stronie z klikniętym ostrzeżeniem certyfikatu, bez instalowania urzędu |
| Skanowanie kodu QR na żywo aparatem w zakładce „Urządzenia” (panel po HTTPS) ([opis](docs/pierwsze-kroki/parowanie.md#skanowanie-kodu-qr-aparatem)) | napisane i sprawdzone testami (Chromium z atrapą aparatu); na telefonie niesprawdzone |
| Wersjonowane wydania i ręczna aktualizacja `host/update.sh` z kopią i wycofaniem | działa na sprzęcie; wycofanie sprawdzone tylko na atrapach |
| [Miesięczna aktualizacja bramki](docs/instrukcja/aktualizacje.md#automatyczna-aktualizacja-bramki) i [wtorkowy restart łącznika](docs/instrukcja/aktualizacje.md#cotygodniowy-restart-łącznika) | Na Proxmox LXC po aktualizacji do 0.8.4 obie jednostki są aktywne i mają wyznaczone terminy. Uruchomienie z harmonogramu sprawdzono tylko z atrapami. |
| [Aktualizacje urządzeń Matter](docs/instrukcja/aktualizacje.md#firmware-urządzeń-matter) i [Zigbee](docs/instrukcja/aktualizacje.md#firmware-urządzeń-zigbee) | Na RPi sprawdzono wyszukiwanie aktualizacji Matter (2026-12-17). Instalacja firmware urządzeń i obsługa OTA Zigbee sprawdzone na atrapach. |
| Odtworzenie kopii i stan początkowy z panelu (kontrola archiwum, zlecenie dla hosta, kopia przed zmianą), ochrona tożsamości SUPLA przed cichym utworzeniem nowego urządzenia ([opis](docs/instrukcja/kopia-zapasowa.md#odtworzenie-z-panelu)) | napisane i sprawdzone testami (także złośliwe archiwa), skryptami w katalogu tymczasowym z atrapą Dockera i próbą kontenera `supla` z lokalnym brokerem; na prawdziwym hoście nieuruchomione |
| Światła z regulacją bieli (KAJPLATS) jako kanał SUPLA „ściemniacz CCT”: jasność i temperatura bieli | działa na sprzęcie (GU10 i E27, w tym E27 G60 clear 470 lm jako osobny kanał - reaguje na polecenia, potwierdzone przez użytkownika); wymaga protokołu SUPLA 28 na serwerze |
| Światła kolorowe (KAJPLATS CWS) jako kanał SUPLA „ściemniacz CCT + RGB”: jasność, biel i kolor | kanał rejestruje się w SUPLA i działa jako „ściemniacz CCT i RGB”, kolory z panelu docierają do żarówki, stan wraca do Cloud ([zrzuty](docs/informacje/widok-w-supla.md)); sterowanie bielą i kolorem z aplikacji SUPLA działa (potwierdzone przez użytkownika) |
| Grupy świateł z regulacją bieli (WS), kolorowych (CWS) i z samą jasnością: jeden kanał SUPLA dla świateł zgodnych z zakresem regulacji grupy ([opis](docs/instrukcja/kanaly.md#grupy-świateł)) | Grupę WS sprawdzono na czterech KAJPLATS GU10: parowanie prosto do grupy, stan w SUPLA, sterowanie z panelu. Sterowanie z aplikacji SUPLA pozostaje do potwierdzenia. Na 0.13.2 pięć żarówek Zigbee IKEA TRÅDFRI GU10 WS zgłosiło pełną jasność po włączeniu grupy z dotychczasową bielą ([próba na ESP32-C5](docs/dla-rozwijajacych/plan-zigbee-koordynator-esp.md#jasność-grupy-ikea-trådfri)). Grupy z samą jasnością i grupy złożone ze świateł o różnych możliwościach pozostają do sprawdzenia na sprzęcie. W wersji 0.9.1 zmianę nazwy grupy i przypisanie sterownika do grupy WW bez osobnego kanału sprawdzono w Chromium z atrapami. |
| Maksymalna jasność światła Zigbee: 100% z SUPLA odpowiada wybranej jasności urządzenia, np. 96% ([opis](docs/instrukcja/kanaly.md#maksymalna-jasność-światła-zigbee)) | sprawdzone na atrapie sieci Zigbee i w Chromium, na sprzęcie niesprawdzone |
| Licznik energii gniazdka (napięcie, prąd, moc, energia) - kanał jednofazowy | działa na sprzęcie (GRILLPLATS) |
| Wykresy energii w panelu: moc i zużycie na godzinę, dzień i miesiąc, historia na dysku hosta ([opis](docs/instrukcja/energia.md)) | napisane i sprawdzone testami jednostkowymi oraz wyrenderowaniem panelu na przykładowych danych; na sprzęcie niesprawdzone |
| Mapa sieci Thread w panelu: role urządzeń, rodzice urządzeń na baterii, jakość łączy ([opis](docs/instrukcja/mapa-sieci.md)) | napisane i sprawdzone testami jednostkowymi oraz wyrenderowaniem panelu na przykładowej sieci; 2026-12-17 sprawdzona na RPi z prawdziwym OTBR |
| Czujnik zalania (KLIPPBOK) jako kanał SUPLA `BinaryParsed`, z poziomem baterii | działa na sprzęcie: kanał i poziom baterii widoczne w SUPLA Cloud ([zrzut](docs/informacje/widok-w-supla.md)); po zamoczeniu czujnik piszczy, a stan zmienia się w SUPLA (potwierdzone przez użytkownika) |
| Czujnik temperatury i wilgotności (TIMMERFLOTTE) jako kanał SUPLA `ThermHygroMeterParsed`, z poziomem baterii | działa na sprzęcie: odczyty widoczne w aplikacji SUPLA, z baterią (zrzuty: [widok-w-supla.md](docs/informacje/widok-w-supla.md)) |
| Monitor jakości powietrza (ALPSTUGA): trzy kanały - temperatura i wilgotność, CO2, PM2.5 | działa na sprzęcie: temperatura, wilgotność, CO2 i PM2.5 widoczne w aplikacji SUPLA (zrzuty: [widok-w-supla.md](docs/informacje/widok-w-supla.md)); bez indeksu jakości powietrza |
| Czujnik ruchu (OccupancySensing) jako kanał SUPLA `BinaryParsed` z funkcją „ruch” | działa na sprzęcie (2026-12-16): IKEA MYGGSPRAY sparowany przez Bluetooth na Raspberry Pi, kanał dodany automatycznie i zarejestrowany w SUPLA bez konfliktu kanałów, wykryty ruch dotarł do kanału |
| Czujnik otwarcia, sam termometr (kanały `BinaryParsed` i `ThermometerParsed`) | napisane i sprawdzone testami jednostkowymi; na sprzęcie i w SUPLA niesprawdzone |
| Licznik energii z gniazdek podających zużycie tylko jako energię oddaną (`CumulativeEnergyExported`, np. Sonoff S61) | napisane i sprawdzone testami jednostkowymi; na sprzęcie niesprawdzone |
| Rolety Matter (klaster WindowCovering) jako kanał SUPLA „roleta” (`MatterCover`): otwórz, zamknij, stop, pozycja, stan ruchu i kalibracji; przyciski i suwak w panelu | napisane i sprawdzone testami jednostkowymi oraz uruchomieniem `supla-device` z lokalnym brokerem; na prawdziwej rolecie i na serwerze SUPLA niesprawdzone |
| Roleta na dwóch przekaźnikach Matter (kanał `MatterRelayCover`, silnik czasowy `supla-device`, czasy przejazdu z SUPLA Cloud, blokada wzajemna przekaźników), tylko na wyraźny wybór przy parowaniu lub z listy bez kanału | napisane i sprawdzone testami jednostkowymi oraz uruchomieniem `supla-device` z lokalnym brokerem (czasy z pliku stanu); na prawdziwym urządzeniu i na serwerze SUPLA niesprawdzone |
| Urządzenia Matter na Wi-Fi (np. Sonoff MINI-RBS): sieć Wi-Fi zapisana w panelu lub poleceniem `set-wifi-credentials` i przekazywana kontrolerowi przed parowaniem przez Bluetooth; hasło tylko w `config/wifi.json` i w kontrolerze ([opis](docs/pierwsze-kroki/parowanie.md#urządzenia-matter-na-wi-fi)) | napisane i sprawdzone testami jednostkowymi; polecenia kontrolera sprawdzone na `matterjs-server` uruchomionym lokalnie bez radia; parowanie prawdziwego urządzenia Wi-Fi niesprawdzone |
| Pole „Nazwa” przy parowaniu: nazwa lokalna nowych kanałów i ich nazwa początkowa w SUPLA ([opis](docs/pierwsze-kroki/parowanie.md#pole-nazwa)) | napisane i sprawdzone testami jednostkowymi; na prawdziwym parowaniu i w SUPLA niesprawdzone |
| Kanały wirtualne (przełącznik, ściemniacz, żarówka z regulacją bieli i RGB): kanały SUPLA bez urządzenia, stan w bramce, sterowanie z SUPLA i z panelu, usunięty kanał zostaje wolny dla następnego tego samego rodzaju ([opis](docs/instrukcja/kanaly.md#kanały-wirtualne)) | napisane i sprawdzone testami jednostkowymi oraz uruchomieniem łącznika i `supla-device` z lokalnym brokerem (bez kontrolera Matter i bez serwera SUPLA); rejestracja na serwerze SUPLA i sterowanie z aplikacji niesprawdzone |
| Zamiana i odłączanie urządzeń: odłączenie (kanały offline, opcjonalnie usunięcie z kontrolera), zamiana i ponowne podłączenie z kontrolą rodzaju, światło w grupę na tym samym kanale, rozpoznanie urządzenia sparowanego ponownie po certyfikacie DAC ([opis](docs/instrukcja/kanaly.md#zamiana-i-odłączanie-urządzeń)) | rozpoznanie po DAC działa na sprzęcie (2026-12-17: ponownie sparowany MYGGSPRAY przejął swój kanał SUPLA i nazwę, bez nowego kanału); odłączenie i zamiana na inne urządzenie - napisane i sprawdzone testami, na sprzęcie niesprawdzone |
| [Parowanie Zigbee z SUPLA Cloud](docs/instrukcja/zigbee.md#parowanie-z-supla-cloud) | 5 min, bez dodatkowego kanału. Matter pozostaje w panelu. Testy z atrapą radia, do sprawdzenia na koncie SUPLA. |
| [Zigbee](docs/instrukcja/zigbee.md) - koordynator `zigbee-ncp` przez Wi-Fi lub USB, dongle Sonoff, ESP z Ziggurat | Na RPi sprawdzono ESP z Ziggurat oraz przejęcie sieci przez ESP32-C5 z `zigbee-ncp` przez Wi-Fi, żarówkę Adeo i aktualizację pudełka (2026-12-18). Na XIAO ESP32-C6 sprawdzono USB, Wi-Fi z TLS i [migrację próbki Espressifa](docs/dla-rozwijajacych/zigbee-koordynator-na-esp.md#8-import-z-kopii-z2s) (2026-12-19). Przejęcie z Zigbee2MQTT sprawdzono na XIAO w zakresie opisanym poniżej. Dongle Sonoff pozostaje do sprawdzenia. |
| [XIAO ESP32-C6 z obsługą kluczy łącza Zigbee2MQTT](radio-firmware/README.md#xiao-esp32-c6) | 2026-12-19, XIAO ESP32-C6 z wariantem `z2m211` i Linux 0.8.3. Po imporcie z Zigbee2MQTT 2.14.2 odczytano 60 z 60 wpisów kluczy. Sprawdzono liczbę wpisów. Zgodność zawartości i trwałość po restarcie pozostają do sprawdzenia. |
| [Czujnik ruchu eWeLink MS01](docs/instrukcja/zigbee.md#czujnik-ruchu-ewelink-ms01) | Kanał ruchu przed pierwszym raportem. Sprawdzone na atrapach, bez próby na sprzęcie. |
| [Czujnik obecności Tuya TS0601](docs/instrukcja/zigbee.md#czujnik-obecności-tuya-ts0601) | Wariant `_TZE204_sxm7l9xa`. Rozpoznanie obecności i jej braku po raporcie DP 105 sprawdzone z biblioteką ZHA na syntetycznych ramkach. Dla m2s-ncp panel pokazuje też raporty odległości i liczbę powtórzeń. |
| [Kreator przejęcia sieci z Zigbee2MQTT](docs/instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) | Przyjmuje ZIP do 8 MiB albo osobny plik kopii koordynatora i opcjonalny plik YAML z nazwami. Po imporcie na XIAO 7 urządzeń zgłosiło się samoczynnie. Aktywne wykrywanie podczas kolejnych importów sprawdzono w testach z atrapami. Funkcja dotyczy nowych importów od wersji 0.8.4. |
| [Eksperymentalny import sieci Z2S](docs/instrukcja/zigbee.md#kopia-z-z2s-zigbee2supla) na jednym koordynatorze Wi-Fi | 2026-12-19. Na ESP32-C5 przez Wi-Fi odtworzono kopię Z2S 1.9.8 z XIAO ESP32-C6. Po odświeżeniu mapy żarówka IKEA TRÅDFRI wróciła bez parowania. SUPLA przyjęła kanał. Sterowania nie sprawdzano. |
| [Podurządzenia SUPLA](docs/instrukcja/kanaly.md#podurządzenia-supla), identyfikacja i parowanie Zigbee z Cloud | Na RPi 4B (2026-12-19) potwierdzono rejestrację z flagą parowania i zachowanie wszystkich 17 kanałów. Grupowanie, identyfikację i otwieranie sieci sprawdzono z atrapą serwera SUPLA. |
| Licznik GRILLPLATS | 2026-12-19, dwa gniazdka na bramce Linux 0.8.4. Liczniki dodane osobno, potwierdzono rejestrację i pomiary. W wersji 0.9.1 wspólne dodanie w Chromium i domyślne powiązanie sprawdzone z atrapami. |
| Grupy świateł mieszające Matter i Zigbee, z natywną grupą Zigbee dla członków Zigbee; mapa sieci Zigbee w zakładce „Sieć” → „Mapa sieci” | napisane i sprawdzone testami jednostkowymi oraz wyrenderowaniem panelu; na sprzęcie niesprawdzone |
| Ściemniacz bez regulacji bieli (Matter i Zigbee), pojedynczy lub w grupie, jako kanał SUPLA „ściemniacz” (`MatterDimmer`) | Od 0.11.1 także GLEDOPTO GL-SD-001P (test ze zrzutem syntetycznym, bez próby na sprzęcie) |
| [Pudełko Thread](docs/pierwsze-kroki/pudelko-radiowe.md) - router graniczny na ESP32 w sieci Wi-Fi | Na RPi z ESP32-C6 sprawdzono wykrycie, przejęcie, przeniesienie sieci bez ponownego parowania i aktualizację firmware. |
| [Piloty Matter i Zigbee](docs/instrukcja/akcje-lokalne.md#piloty) | Na RPi z koordynatorem ESP32-C5 sprawdzono parowanie IKEA E1743 i odbiór gestów także przez żarówkę (2026-12-19). Sterowanie kanałem przez pilota sprawdzono tylko na atrapach. |
| Reguły lokalne: zdarzenia czujników (z warunkiem, oknem godzinowym i wyłączeniem po czasie) i progi pomiarów z histerezą, ochrona przed pętlą ([opis](docs/instrukcja/akcje-lokalne.md#reguły-czujników)) | napisane i sprawdzone testami jednostkowymi oraz wyrenderowaniem panelu; na sprzęcie niesprawdzone |
| Powiadomienia Pushover: urządzenie niedostępne i jego powrót, słaba bateria, zalanie, nowa wersja, pudełko radiowe, błąd SUPLA, reguły powiadomień, godziny ciszy ([opis](docs/instrukcja/powiadomienia.md)) | napisane i sprawdzone testami jednostkowymi z atrapą serwera Pushover oraz wyrenderowaniem panelu; prawdziwa wysyłka niesprawdzona |
| [Tylko sieć Thread i sparowania Matter](docs/instrukcja/import-z-esp.md) | Kopie do 0.1.40. Na PCT 2026-12-19 po ręcznym ustawieniu radia i trasy IPv6 kontroler zobaczył 21 węzłów i odczytał stan OnOff żarówki KAJPLATS bez ponownego parowania. Automatyczna konfiguracja trasy i wybór zaimportowanej sieci w panelu od wersji 0.8.3 przeszły testy z atrapami. |
| [Sterowanie bez kanału SUPLA](docs/instrukcja/kanaly.md) | Od wersji 0.8.3 światła, gniazdka, przekaźniki i rolety z własnym sterownikiem. Testy z atrapami i w Chromium. |
| Przeniesienie z bramki ESP: import kopii `.m2s` jako to samo urządzenie SUPLA (GUID, kanały) i ten sam kontroler Matter w tej samej sieci Thread, bez ponownego parowania ([opis](docs/instrukcja/import-z-esp.md)) | napisane i sprawdzone testami na syntetycznych kopiach, przejęciem wygenerowanego kontrolera przez `matterjs-server` 1.6.1 (bez radia) i przebiegiem skryptu z atrapą Dockera; z prawdziwą kopią i na sprzęcie nieuruchomione |
| Inne czujniki i typy urządzeń | nieobsługiwane - można sparować i pobrać zrzut diagnostyczny |

Radio Thread: sprawdzone na sprzęcie są ESP32-C5 (wariant UART) i ESP32-C6 (wariant UART ze strony wgrywania, 2026-12-16: OTBR jako `leader` na odtworzonym datasecie). Jeszcze niesprawdzone na sprzęcie: instalacja `host/install.sh` na czystym systemie, odtworzenie kopii zapasowej na drugim urządzeniu, ESP32-H2 i wariant dla wbudowanego portu USB jako dongle.

## Dokumentacja

Strona startowa: [docs/index.md](docs/index.md).

Ta sama dokumentacja jako strona: <https://enclude.github.io/matter2supla-linux-device/> (budowana z `docs/` przez GitHub Pages).

| Dział | Strony |
| --- | --- |
| Pierwsze kroki | [Wybierz sprzęt](docs/pierwsze-kroki/sprzet.md), [Radio Thread](docs/pierwsze-kroki/radio.md) (wgranie `ot_rcp`), [Pudełko radiowe w sieci](docs/pierwsze-kroki/pudelko-radiowe.md), [Instalacja w przeglądarce](docs/pierwsze-kroki/instalacja-www.md), [Instalacja bramki skryptem](docs/pierwsze-kroki/instalacja.md), [Maszyna wirtualna na Proxmox](docs/pierwsze-kroki/proxmox-vm.md), [Pierwsze uruchomienie](docs/pierwsze-kroki/pierwsze-uruchomienie.md), [Parowanie](docs/pierwsze-kroki/parowanie.md) |
| Instrukcja | [Panel WWW](docs/instrukcja/panel.md), [Kanały i grupy świateł](docs/instrukcja/kanaly.md), [Klimatyzatory Midea](docs/instrukcja/midea.md), [Licznik DTSU](docs/instrukcja/dtsu.md), [Wykresy energii](docs/instrukcja/energia.md), [Zmiana połączenia radia](docs/instrukcja/zmiana-polaczenia-radia.md), [Mapa sieci](docs/instrukcja/mapa-sieci.md), [Akcje lokalne](docs/instrukcja/akcje-lokalne.md), [Powiadomienia](docs/instrukcja/powiadomienia.md), [Zigbee](docs/instrukcja/zigbee.md), [Kopia zapasowa](docs/instrukcja/kopia-zapasowa.md), [Przeniesienie z bramki ESP](docs/instrukcja/import-z-esp.md), [Aktualizacje](docs/instrukcja/aktualizacje.md), [Rozwiązywanie problemów](docs/instrukcja/rozwiazywanie-problemow.md) |
| Informacje | [Obsługiwane urządzenia](docs/informacje/urzadzenia.md), [Widok w SUPLA](docs/informacje/widok-w-supla.md), [Jak działa bramka](docs/informacje/jak-to-dziala.md) (dostępność, trwałość kanałów, pliki, porty), [Polecenia CLI](docs/informacje/cli.md) |
| Dla rozwijających | [Architektura](docs/dla-rozwijajacych/architektura.md), [Tematy MQTT](docs/dla-rozwijajacych/tematy-mqtt.md), [Testy i wydania](docs/dla-rozwijajacych/rozwoj.md), [Pisanie dokumentacji](docs/dla-rozwijajacych/dokumentacja.md), [plan prac](docs/dla-rozwijajacych/plan-esp-import-zigbee.md), [plan licznika DTSU 3F](docs/dla-rozwijajacych/plan-licznik-dtsu.md), [Zigbee: ustalenia](docs/dla-rozwijajacych/zigbee-ustalenia.md) |

## Komponenty zewnętrzne

- [openthread/ot-br-posix](https://github.com/openthread/ot-br-posix) - obraz `openthread/border-router`
- [msmart-ng](https://github.com/mill1000/midea-msmart) - komunikacja lokalna z klimatyzatorami Midea
- [midea-local](https://github.com/midea-lan/midea-local) - pobranie danych dostępu z konta właściciela
- [matter-js/matterjs-server](https://github.com/matter-js/matterjs-server)
- [SUPLA/supla-device](https://github.com/SUPLA/supla-device) - `extras/examples/linux`
- ESP-IDF, przykład `examples/openthread/ot_rcp`
- [zigpy/zha](https://github.com/zigpy/zha), [zigpy](https://github.com/zigpy/zigpy), [zigpy/ziggurat](https://github.com/zigpy/ziggurat) - Zigbee (opcjonalnie)

## Licencja

Copyright © 2026 Zjawa.IT - Jarosław Zjawiński, <kontakt@zjawa.it>.

Projekt jest wolnym oprogramowaniem na licencji **GNU General Public License w wersji 2 lub (do wyboru) dowolnej późniejszej** (`GPL-2.0-or-later`) - pełny tekst w pliku [LICENSE](LICENSE). W skrócie: wolno używać, kopiować, zmieniać i rozpowszechniać, pod warunkiem zachowania informacji o autorze i licencji oraz udostępniania zmienionych wersji na tej samej licencji, razem z kodem źródłowym. Oprogramowanie jest dostarczane bez jakiejkolwiek gwarancji.

Obraz `matter2supla-supla-device` zawiera [supla-device](https://github.com/SUPLA/supla-device) (AC SOFTWARE SP. Z O.O., `GPL-2.0-or-later`) zbudowany z commita przypiętego w `supla-device/Dockerfile`, z rozszerzeniami z katalogu `supla-device/extensions/`. Obraz `matter2supla-bridge` zawiera biblioteki Zigbee: `zha`, `zha-quirks` i `zigpy-ziggurat` (Apache-2.0) oraz `zigpy`, `zigpy-znp` i `bellows` (GPL-3.0) - obraz jako całość podlega więc w praktyce GPL-3.0, a pliki tego projektu zostają na licencji GPL-2.0-or-later. Pozostałe komponenty (OTBR, matterjs-server, Mosquitto, serwer Ziggurat) są używane jako osobne, niezmienione obrazy na własnych licencjach.
