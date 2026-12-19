# matter2supla-linux-device

Most **Matter over Thread → SUPLA** na Linuksie, opcjonalnie także dla urządzeń Zigbee. Urządzenia Matter (gniazdka, światła) są widoczne w SUPLA Cloud jako kanały jednego wirtualnego urządzenia SUPLA „Matter2Supla”, ze sterowaniem w obie strony.

```text
GRILLPLATS / KAJPLATS / czujniki
   │ Matter over Thread (802.15.4)
ESP32-C5 (firmware ot_rcp) ──USB── host Linux (Raspberry Pi)
                                    ├─ otbr           OpenThread Border Router
                                    ├─ matter-server  kontroler Matter (matterjs-server, WebSocket)
                                    ├─ bridge         łącznik Matter ⇄ MQTT + panel WWW (ten projekt)
                                    ├─ mqtt           Mosquitto
                                    └─ supla          supla-device dla Linuksa ⇄ SUPLA Cloud
```

Wszystkie usługi działają w kontenerach (`docker compose`) w sieci hosta - Matter wymaga IPv6, multicastu i mDNS. ESP32-C5 pracuje jako radio Thread na USB, z niezmienionym firmware `ot_rcp` z ESP-IDF.

## Wymagania

- **Host:** Raspberry Pi z 64-bitowym systemem i wbudowanym Bluetooth (sprawdzone na RPi 4B, Raspberry Pi OS / Debian 13 arm64), podłączony do LAN. Inny Linux też się nadaje, ale nie WSL2.
- **Radio Thread:** płytka ESP32-C5 albo ESP32-C6 z firmware `ot_rcp`, podłączona portem **UART** (mostek USB-UART) przez przedłużacz do portu USB 2.0.
- **Bluetooth w hoście** - potrzebny do parowania urządzeń bezpośrednio do własnej sieci Thread.
- Konto SUPLA z włączonym dodawaniem urządzeń (cloud.supla.org → „Moja SUPLA” → rejestracja urządzeń).

## Szybki start

Skrót dla Raspberry Pi; wersja krok po kroku, z wyjaśnieniami: [docs/pierwsze-kroki/instalacja.md](docs/pierwsze-kroki/instalacja.md).

1. **Dongle.** Wgraj firmware radia Thread (`ot_rcp`) na płytkę ESP32-C5 albo ESP32-C6 prosto z przeglądarki: **<https://matter2supla.zjawa.tech>** - podłącz płytkę kablem USB, wybierz „Radio Thread po USB”, kliknij „Wgraj radio Thread” i wybierz port (Chrome lub Edge na komputerze). Ta sama strona wgrywa radio Zigbee i pudełko radiowe Thread z Wi-Fi (nowe, na płytce jeszcze nieuruchomione) i ma konsolę płytki. Uwaga: wgranie kasuje dotychczasowy firmware płytki. Wybór płytki: [docs/pierwsze-kroki/sprzet.md](docs/pierwsze-kroki/sprzet.md); samodzielna budowa i wgranie przez esptool: [docs/pierwsze-kroki/radio.md](docs/pierwsze-kroki/radio.md).

2. **Instalacja.** Na Raspberry Pi (Debian, Ubuntu albo Raspberry Pi OS, 64-bit, w sieci lokalnej) jedno polecenie:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash
   ```

   Skrypt pobiera najnowsze wydanie jako root do `/opt/matter2supla` i uruchamia kreator: pyta o interfejs sieci, panel, radio Thread (pudełko w Wi-Fi albo dongle USB), Zigbee, Bluetooth i konto SUPLA, pokazuje podsumowanie i dopiero po potwierdzeniu instaluje Dockera, ustawia system, tworzy sieć Thread, uruchamia usługi i włącza codzienną kopię zapasową. Pudełku radiowemu podłączonemu kablem ustawia Wi-Fi i przejmuje je. Ponowne uruchomienie niczego nie nadpisuje. Kto woli najpierw przeczytać skrypt, pobiera go `curl -fsSLo` i uruchamia `sudo bash m2s-install.sh`. Opis, pytania i opcje bez pytań: [docs/pierwsze-kroki/instalacja.md](docs/pierwsze-kroki/instalacja.md).

   Katalog projektu musi należeć do roota (skrypty hosta działają jako root i sprawdzają to przy każdym uruchomieniu); nie instaluj w katalogu domowym. Odtwarzanie i stan początkowy z panelu są domyślnie wyłączone (`M2S_HOST_MAINTENANCE=1` w `.env` je włącza); kopie działają zawsze. Opis: [docs/informacje/bezpieczenstwo.md](docs/informacje/bezpieczenstwo.md).

3. **Panel WWW** - wpisz konto SUPLA i sparuj urządzenie kodem, skanowaniem kodu QR aparatem telefonu albo zdjęciem kodu: [docs/pierwsze-kroki/pierwsze-uruchomienie.md](docs/pierwsze-kroki/pierwsze-uruchomienie.md), [docs/pierwsze-kroki/parowanie.md](docs/pierwsze-kroki/parowanie.md), opis panelu: [docs/instrukcja/panel.md](docs/instrukcja/panel.md).

   ![Panel WWW - kanały SUPLA (przykładowe dane)](docs/img/panel-kanaly.png)

   Jak te urządzenia wyglądają w SUPLA (Cloud i aplikacja mobilna): [docs/informacje/widok-w-supla.md](docs/informacje/widok-w-supla.md).

4. **Kopia zapasowa** powstaje codziennie o 03:30; pobierz jedną od razu po pierwszym parowaniu i trzymaj poza urządzeniem: [docs/instrukcja/kopia-zapasowa.md](docs/instrukcja/kopia-zapasowa.md).

5. **Aktualizacja** - panel informuje o nowym wydaniu; aktualizuje się ręcznie: `sudo ./host/update.sh` ([docs/instrukcja/aktualizacje.md](docs/instrukcja/aktualizacje.md)). Z wersji 0.5.x i starszych - raz przez przeniesienie danych do nowego klonu ([opis](docs/instrukcja/aktualizacje.md#aktualizacja-z-wersji-05x-i-starszych)).

## Najważniejsze ostrzeżenia

- **Typ kanału SUPLA jest trwały.** Nowe kanały dostają kolejne numery; kanał można usunąć pojedynczo w SUPLA Cloud (bramka dostosuje się sama) albo w panelu, razem z jego historią. Szczegóły: [docs/informacje/jak-to-dziala.md](docs/informacje/jak-to-dziala.md#trwałość-kanałów-supla).
- **Kopie zapasowe zawierają sekrety** (klucze sieci Thread, parowania Matter, tożsamość urządzenia SUPLA) - trzymaj je w bezpiecznym miejscu.
- **Panel tylko w sieci lokalnej.** Z sieci działa po HTTPS z certyfikatem lokalnego urzędu bramki (przeglądarka ostrzega, dopóki urzędu nie zainstalujesz - do parowania przez telefon wystarczy kliknąć ostrzeżenie; `M2S_WEB_TLS=off` wraca do HTTP). Nigdy nie wystawiaj go do Internetu; to samo dotyczy REST OTBR, WebSocket `matter-server` i brokera MQTT (domyślnie nasłuchują tylko na `127.0.0.1`).

## Stan projektu

Co obsługuje łącznik:

| Funkcja | Stan |
| --- | --- |
| Gniazdko / przekaźnik (klaster OnOff): stan, sterowanie, dostępność | działa na sprzęcie (GRILLPLATS) |
| [Nowy układ panelu](docs/instrukcja/panel.md#zakładki), krótsze karty kanałów i osobny wybór Matter lub Zigbee | weryfikacja lokalna, bez próby na sprzęcie |
| Panel WWW: konto SUPLA, parowanie kodem i zdjęciem QR, kanały ze szczegółami i identyfikacją urządzenia („Znajdź”), lokalne nazwy, logi, diagnostyka, kopie | działa na sprzęcie |
| Panel po HTTPS (urząd certyfikacji bramki albo własny certyfikat, przekierowanie HTTP z sieci) ([opis](docs/instrukcja/panel.md#https)) | działa na sprzęcie (2026-12-17, Raspberry Pi) |
| Parowanie przez Bluetooth telefonu (Chrome na Androidzie, kontroler w trybie pośrednika) zamiast adaptera serwera ([opis](docs/pierwsze-kroki/parowanie.md#bluetooth-telefonu-zamiast-serwera)) | działa na sprzęcie (2026-12-17): IKEA MYGGSPRAY sparowany za pierwszym razem w 86 s, na stronie z klikniętym ostrzeżeniem certyfikatu, bez instalowania urzędu |
| Skanowanie kodu QR na żywo aparatem w zakładce „Urządzenia” (panel po HTTPS) ([opis](docs/pierwsze-kroki/parowanie.md#skanowanie-kodu-qr-aparatem)) | napisane i sprawdzone testami (Chromium z atrapą aparatu); na telefonie niesprawdzone |
| Wersjonowane wydania i ręczna aktualizacja `host/update.sh` z kopią i wycofaniem | działa na sprzęcie; wycofanie sprawdzone tylko na atrapach |
| Aktualizacje firmware urządzeń Matter z panelu: wersje, sprawdzanie w DCL, aktualizacja z potwierdzeniem (jedna naraz), postęp, wyniki, codzienna informacja bez samoczynnej aktualizacji ([opis](docs/instrukcja/aktualizacje.md#firmware-urządzeń-matter)) | napisane i sprawdzone testami z atrapą kontrolera; polecenia kontrolera sprawdzone na `matterjs-server` 1.6.1 bez urządzeń; na RPi sprawdzone samo sprawdzanie aktualizacji prawdziwych urządzeń (2026-12-17); aktualizacja prawdziwego urządzenia niesprawdzona; Zigbee - tylko miejsce na rozszerzenie |
| Odtworzenie kopii i stan początkowy z panelu (kontrola archiwum, zlecenie dla hosta, kopia przed zmianą), ochrona tożsamości SUPLA przed cichym utworzeniem nowego urządzenia ([opis](docs/instrukcja/kopia-zapasowa.md#odtworzenie-z-panelu)) | napisane i sprawdzone testami (także złośliwe archiwa), skryptami w katalogu tymczasowym z atrapą Dockera i próbą kontenera `supla` z lokalnym brokerem; na prawdziwym hoście nieuruchomione |
| Światła z regulacją bieli (KAJPLATS) jako kanał SUPLA „ściemniacz CCT”: jasność i temperatura bieli | działa na sprzęcie (GU10 i E27, w tym E27 G60 clear 470 lm jako osobny kanał - reaguje na polecenia, potwierdzone przez użytkownika); wymaga protokołu SUPLA 28 na serwerze |
| Światła kolorowe (KAJPLATS CWS) jako kanał SUPLA „ściemniacz CCT + RGB”: jasność, biel i kolor | kanał rejestruje się w SUPLA i działa jako „ściemniacz CCT i RGB”, kolory z panelu docierają do żarówki, stan wraca do Cloud ([zrzuty](docs/informacje/widok-w-supla.md)); sterowanie bielą i kolorem z aplikacji SUPLA działa (potwierdzone przez użytkownika) |
| Grupy świateł (z regulacją bieli oraz kolorowych - osobne rodzaje grup, kanały „ściemniacz CCT” i „CCT + RGB”): jeden kanał SUPLA dla kilku świateł tego samego rodzaju, obok zwykłych kanałów pojedynczych ([opis](docs/instrukcja/kanaly.md#grupy-świateł)) | działa na sprzęcie (cztery KAJPLATS GU10 w jednej grupie): parowanie prosto do grupy, stan w SUPLA, sterowanie z panelu; sterowanie grupą z aplikacji SUPLA do potwierdzenia |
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
| Zigbee w łączniku (bez Zigbee2MQTT): radio Sonoff ZBDongle-P (`znp`) albo druga płytka ESP z `ot_rcp` i stosem Ziggurat; kreator pierwszego uruchomienia (przejęcie sieci z Zigbee2MQTT z jej `coordinator_backup.json` i nazwami urządzeń albo nowa sieć z wyborem kanału), parowanie z panelu, te same kanały SUPLA co dla Matter, skan zakłóceń i zmiana kanału, błędy nadawania w panelu, kopia sieci ([opis](docs/instrukcja/zigbee.md)). Pudełko Zigbee po Wi-Fi (`zigbee-rcp`) wycofane z kreatora i strony wgrywania 2026-12-18: urządzeń na baterii nie da się przez nie sparować, więc do parowania potrzebne jest radio przy USB; istniejące instalacje działają dalej dla urządzeń zasilanych z sieci ([opis](docs/instrukcja/zigbee.md#pudełko-zigbee-w-sieci-wi-fi)) | napisane i sprawdzone testami jednostkowymi (atrapa sieci), testami z prawdziwymi bibliotekami `zha`/`zigpy` bez radia, budową obrazu i wyrenderowaniem panelu; z prawdziwym radiem i urządzeniami niesprawdzone. Droga radiowa ESP32-C5 + Ziggurat sprawdzona osobną próbą na sprzęcie (2026-12-16) |
| Grupy świateł mieszające Matter i Zigbee, z natywną grupą Zigbee dla członków Zigbee; mapa sieci Zigbee w zakładce „Sieć” → „Mapa sieci” | napisane i sprawdzone testami jednostkowymi oraz wyrenderowaniem panelu; na sprzęcie niesprawdzone |
| Ściemniacz bez regulacji bieli (Matter i Zigbee) jako kanał SUPLA „ściemniacz” (`MatterDimmer`) | napisane i sprawdzone testami jednostkowymi; na sprzęcie niesprawdzone; bez rodzaju grupy |
| Pudełko radiowe Thread w sieci (ESP32-C6/C5 z Wi-Fi) zamiast dongla USB: wykrywanie mDNS, przejęcie w panelu (zakładka „Sieć” → „Radia”), nowa sieć albo przeniesienie sieci z dongla bez ponownego parowania, kontrola trasy IPv6 serwera do sieci Thread, aktualizacja firmware, dataset w kopii zapasowej; `otbr` w profilu `usb-thread` ([opis](docs/pierwsze-kroki/pudelko-radiowe.md)) | napisane i sprawdzone testami (atrapa pudełka, prawdziwy mDNS na komputerze) oraz wyrenderowaniem panelu; z prawdziwym pudełkiem nieuruchomione, firmware pudełka na płytce też nie |
| Piloty Matter (np. IKEA BILRESA, klaster Switch) i Zigbee: gesty przycisków (krótko, podwójnie, przytrzymanie z powtarzaniem, puszczenie, pokrętło) jako akcje na kanałach bramki, wykonywane lokalnie bez SUPLA Cloud ([opis](docs/instrukcja/akcje-lokalne.md)) | napisane i sprawdzone testami jednostkowymi na syntetycznych zdarzeniach oraz wyrenderowaniem panelu; format zdarzeń sprawdzony w źródłach i obrazie `matterjs-server` 1.6.1 oraz w `zha` 2.5.2; z prawdziwymi pilotami niesprawdzone |
| Reguły lokalne: zdarzenia czujników (z warunkiem, oknem godzinowym i wyłączeniem po czasie) i progi pomiarów z histerezą, ochrona przed pętlą ([opis](docs/instrukcja/akcje-lokalne.md#reguły-czujników)) | napisane i sprawdzone testami jednostkowymi oraz wyrenderowaniem panelu; na sprzęcie niesprawdzone |
| Powiadomienia Pushover: urządzenie niedostępne i jego powrót, słaba bateria, zalanie, nowa wersja, pudełko radiowe, błąd SUPLA, reguły powiadomień, godziny ciszy ([opis](docs/instrukcja/powiadomienia.md)) | napisane i sprawdzone testami jednostkowymi z atrapą serwera Pushover oraz wyrenderowaniem panelu; prawdziwa wysyłka niesprawdzona |
| Przeniesienie z bramki ESP: import kopii `.m2s` jako to samo urządzenie SUPLA (GUID, kanały) i ten sam kontroler Matter w tej samej sieci Thread, bez ponownego parowania ([opis](docs/instrukcja/import-z-esp.md)) | napisane i sprawdzone testami na syntetycznych kopiach, przejęciem wygenerowanego kontrolera przez `matterjs-server` 1.6.1 (bez radia) i przebiegiem skryptu z atrapą Dockera; z prawdziwą kopią i na sprzęcie nieuruchomione |
| Inne czujniki i typy urządzeń | nieobsługiwane - można sparować i pobrać zrzut diagnostyczny |

Radio Thread: sprawdzone na sprzęcie są ESP32-C5 (wariant UART) i ESP32-C6 (wariant UART ze strony wgrywania, 2026-12-16: OTBR jako `leader` na odtworzonym datasecie). Jeszcze niesprawdzone na sprzęcie: instalacja `host/install.sh` na czystym systemie, odtworzenie kopii zapasowej na drugim urządzeniu, ESP32-H2 i wariant dla wbudowanego portu USB jako dongle.

## Dokumentacja

Strona startowa: [docs/index.md](docs/index.md).

Ta sama dokumentacja jako strona: <https://enclude.github.io/matter2supla-linux-device/> (budowana z `docs/` przez GitHub Pages).

| Dział | Strony |
| --- | --- |
| Pierwsze kroki | [Wybierz sprzęt](docs/pierwsze-kroki/sprzet.md), [Radio Thread](docs/pierwsze-kroki/radio.md) (wgranie `ot_rcp`), [Pudełko radiowe w sieci](docs/pierwsze-kroki/pudelko-radiowe.md), [Instalacja na Raspberry Pi](docs/pierwsze-kroki/instalacja.md), [Maszyna wirtualna na Proxmox](docs/pierwsze-kroki/proxmox-vm.md), [Pierwsze uruchomienie](docs/pierwsze-kroki/pierwsze-uruchomienie.md), [Parowanie](docs/pierwsze-kroki/parowanie.md) |
| Instrukcja | [Panel WWW](docs/instrukcja/panel.md), [Kanały i grupy świateł](docs/instrukcja/kanaly.md), [Wykresy energii](docs/instrukcja/energia.md), [Mapa sieci](docs/instrukcja/mapa-sieci.md), [Akcje lokalne](docs/instrukcja/akcje-lokalne.md), [Powiadomienia](docs/instrukcja/powiadomienia.md), [Zigbee](docs/instrukcja/zigbee.md), [Kopia zapasowa](docs/instrukcja/kopia-zapasowa.md), [Przeniesienie z bramki ESP](docs/instrukcja/import-z-esp.md), [Aktualizacje](docs/instrukcja/aktualizacje.md), [Rozwiązywanie problemów](docs/instrukcja/rozwiazywanie-problemow.md) |
| Informacje | [Obsługiwane urządzenia](docs/informacje/urzadzenia.md), [Widok w SUPLA](docs/informacje/widok-w-supla.md), [Jak działa bramka](docs/informacje/jak-to-dziala.md) (dostępność, trwałość kanałów, pliki, porty), [Polecenia CLI](docs/informacje/cli.md) |
| Dla rozwijających | [Architektura](docs/dla-rozwijajacych/architektura.md), [Tematy MQTT](docs/dla-rozwijajacych/tematy-mqtt.md), [Testy i wydania](docs/dla-rozwijajacych/rozwoj.md), [Pisanie dokumentacji](docs/dla-rozwijajacych/dokumentacja.md), [plan prac](docs/dla-rozwijajacych/plan-esp-import-zigbee.md), [Zigbee: ustalenia](docs/dla-rozwijajacych/zigbee-ustalenia.md) |

## Komponenty zewnętrzne

- [openthread/ot-br-posix](https://github.com/openthread/ot-br-posix) - obraz `openthread/border-router`
- [matter-js/matterjs-server](https://github.com/matter-js/matterjs-server)
- [SUPLA/supla-device](https://github.com/SUPLA/supla-device) - `extras/examples/linux`
- ESP-IDF, przykład `examples/openthread/ot_rcp`
- [zigpy/zha](https://github.com/zigpy/zha), [zigpy](https://github.com/zigpy/zigpy), [zigpy/ziggurat](https://github.com/zigpy/ziggurat) - Zigbee (opcjonalnie)

## Licencja

Copyright © 2026 Zjawa.IT - Jarosław Zjawiński, <kontakt@zjawa.it>.

Projekt jest wolnym oprogramowaniem na licencji **GNU General Public License w wersji 2 lub (do wyboru) dowolnej późniejszej** (`GPL-2.0-or-later`) - pełny tekst w pliku [LICENSE](LICENSE). W skrócie: wolno używać, kopiować, zmieniać i rozpowszechniać, pod warunkiem zachowania informacji o autorze i licencji oraz udostępniania zmienionych wersji na tej samej licencji, razem z kodem źródłowym. Oprogramowanie jest dostarczane bez jakiejkolwiek gwarancji.

Obraz `matter2supla-supla-device` zawiera [supla-device](https://github.com/SUPLA/supla-device) (AC SOFTWARE SP. Z O.O., `GPL-2.0-or-later`) zbudowany z commita przypiętego w `supla-device/Dockerfile`, z rozszerzeniami z katalogu `supla-device/extensions/`. Obraz `matter2supla-bridge` zawiera biblioteki Zigbee: `zha`, `zha-quirks` i `zigpy-ziggurat` (Apache-2.0) oraz `zigpy`, `zigpy-znp` i `bellows` (GPL-3.0) - obraz jako całość podlega więc w praktyce GPL-3.0, a pliki tego projektu zostają na licencji GPL-2.0-or-later. Pozostałe komponenty (OTBR, matterjs-server, Mosquitto, serwer Ziggurat) są używane jako osobne, niezmienione obrazy na własnych licencjach.
