# Parowanie

Urządzenie Matter parujesz w panelu kodem z naklejki: wpisanym, odczytanym na żywo aparatem telefonu albo ze zdjęcia kodu QR. Drogi są cztery; na sprzęcie sprawdzone są dwie pierwsze.

| Droga | Wymaga | Stan |
| --- | --- | --- |
| **Bezpośrednio do własnej sieci Thread** | Bluetooth w hoście, dataset Thread zapisany w kontrolerze | sprawdzone na RPi 4B (GRILLPLATS, KAJPLATS, czujniki IKEA, w tym MYGGSPRAY 2026-12-16) |
| **Bezpośrednio, Bluetooth telefonu** zamiast adaptera serwera ([niżej](#bluetooth-telefonu-zamiast-serwera)) | Chrome na Androidzie, panel po HTTPS, kontroler w trybie pośrednika | sprawdzone na telefonie 2026-12-17 (Chrome 159 na Androidzie, IKEA MYGGSPRAY, za pierwszym razem) |
| **Urządzenie Matter na Wi-Fi** (np. Sonoff MINI-RBS) | Bluetooth w hoście, sieć Wi-Fi zapisana w panelu ([niżej](#urządzenia-matter-na-wi-fi)) | **niesprawdzone na sprzęcie** - napisane; polecenie kontrolera sprawdzone na uruchomionym lokalnie kontrolerze bez radia |
| **Urządzenie jest już w sieci** (udostępnione z innej aplikacji, np. IKEA) | kod wygenerowany w tamtej aplikacji | **niesprawdzone**; urządzenie zostaje w sieci Thread tamtego huba, dongle nie bierze udziału |

## Przed pierwszym parowaniem

Do parowania Matter over Thread przez Bluetooth bramka musi mieć konto SUPLA, dataset Thread w kontrolerze oraz Bluetooth hosta albo telefonu: sprawdzisz to w [Pierwsze uruchomienie, krok 4](pierwsze-uruchomienie.md#4-sprawdź-gotowość-do-parowania). Bez konta SUPLA kanał nie powstanie do czasu jego zapisania ([krok 3](pierwsze-uruchomienie.md#3-wpisz-konto-supla)).

## Tryb parowania urządzenia

Urządzenie musi być w trybie parowania i **nie może być sparowane z innym systemem** (wtedy najpierw reset fabryczny), a podczas parowania powinno znajdować się blisko hosta - Bluetooth ma mały zasięg.

**IKEA GRILLPLATS** (wg instrukcji IKEA):

- reset: przytrzymanie przycisku ON/OFF przez ok. 10 s;
- po włożeniu do gniazdka urządzenie jest w trybie parowania przez 15 minut (w części wersji dopiero po naciśnięciu ON/OFF).

Dla innych urządzeń sposób wejścia w tryb parowania i resetu podaje instrukcja producenta.

## Parowanie w panelu

![Parowanie w toku (przykładowe dane)](../img/panel-parowanie-trwa.png)

1. W „Kanałach” kliknij „Dodaj urządzenie”. Jeśli widzisz wybór rodzaju urządzenia, zaznacz „Matter”. Pojawi się formularz „Dodaj urządzenie Matter”.

   ![Panel WWW - parowanie](../img/panel-parowanie.png)
2. Podaj kod: wpisz `MT:…` / kod numeryczny, naciśnij „Skanuj QR” ([niżej](#skanowanie-kodu-qr-aparatem); panel po `https://`) albo „Zrób zdjęcie” (telefon; panel musi być dostępny z LAN: [Panel WWW](../instrukcja/panel.md#z-sieci-lan---z-hasłem)). Kod QR jest na naklejce urządzenia.
3. Wpisz nazwę urządzenia w polu „Nazwa (opcjonalnie)”, np. „Lampa salon”. Więcej opisuje [pole „Nazwa”](#pole-nazwa).
4. W polu „Po sparowaniu” wybierz, co ma się stać z urządzeniem. Dostępne są osobny kanał SUPLA (domyślnie), dodanie światła do [grupy świateł](../instrukcja/kanaly.md#grupy-świateł), roleta na dwóch przekaźnikach, brak kanału i [zastąpienie urządzenia w istniejącym kanale](#zamiana-urządzenia-i-ponowne-parowanie). Numer i typ kanału SUPLA są trwałe. Wybierz grupę przed parowaniem światła, jeśli ma działać wyłącznie w grupie. Wybierz roletę przed parowaniem podwójnego przekaźnika, aby nie powstały osobne kanały przekaźników. Urządzenie sparowane „Bez kanału SUPLA” można zamienić w roletę później, z listy urządzeń bez kanału. [Roleta na dwóch przekaźnikach](../informacje/urzadzenia.md#roleta-na-dwóch-przekaźnikach).
5. Jeśli parujesz przez Bluetooth, zostaw odznaczone pole „Urządzenie jest już w sieci…” w szczegółach „Bluetooth”.
6. Przełącznik **„Zapisz kod parowania urządzenia”** (nad przyciskiem „Sparuj”, domyślnie włączony) zostaw włączony, jeśli bramka ma zapamiętać kod - [niżej](#zapisane-kody-parowania).
7. „Sparuj”. Parowanie trwa do kilku minut (limit: 5 minut); wynik pojawi się pod formularzem.

Kliknij „Lista urządzeń Matter”, aby sprawdzić, czy urządzenie jest sparowane. Jeśli wybrałeś „Osobny kanał SUPLA” i typ urządzenia jest obsługiwany, jego kanały pojawią się w „Kanały SUPLA”, a `supla-device` uruchomi się ponownie z nową konfiguracją. Sprawdź działanie przyciskami „Włącz” i „Wyłącz”, a następnie ustaw funkcję kanału w SUPLA Cloud.

### Skanowanie kodu QR aparatem

Przycisk „Skanuj QR” jest widoczny, gdy panel jest otwarty po `https://` (także z klikniętym ostrzeżeniem o certyfikacie) i przeglądarka udostępnia aparat. Otwiera podgląd z tylnego aparatu: wystarczy skierować telefon na kod QR z naklejki (z odległości ok. 10-20 cm), a kod odczyta się sam - bez robienia zdjęcia. Przy pierwszym użyciu przeglądarka pyta o zgodę na aparat. Gdy telefon ma latarkę dostępną dla przeglądarki, obok jest przycisk „Latarka”.

- Odczytany kod trafia do pola „Kod parowania” (komunikat „Rozpoznano kod parowania Matter”), telefon krótko wibruje, a aparat się wyłącza.
- Przyjmowany jest tylko poprawny kod Matter (`MT:…`); inny kod QR (np. adres strony z opakowania) daje podpowiedź „to nie jest kod Matter”, a skanowanie trwa dalej.
- Aparat wyłącza się też po „Zamknij aparat”, przejściu do innej zakładki panelu, przełączeniu aplikacji lub wygaszeniu ekranu i po 5 minutach bez odczytu (wtedy podpowiedź, by zrobić zdjęcie albo wpisać kod).
- Kod odczytuje przeglądarka, jeśli ma wbudowany czytnik kodów (`BarcodeDetector` - według dokumentacji Chrome na Androidzie z usługami Google Play; Chrome na Windows i Linuksie, Firefox i Safari go nie mają). W pozostałych przeglądarkach panel co ok. pół sekundy wysyła zmniejszoną klatkę podglądu do łącznika, który odczytuje ją tak samo jak zdjęcie (lokalnie, bez zapisywania, bez wpisu kodu do dziennika).
- Po zwykłym `http://` przycisku nie ma - przeglądarki dają aparat tylko bezpiecznym stronom. Wtedy działa „Zrób zdjęcie” (aparat) i „Wybierz z galerii”, jak dotąd; obie drogi zostają też przy `https://`, np. gdy aparat nie łapie ostrości z bliska.

**Stan:** napisane i sprawdzone testami (Chromium bez okna z atrapą aparatu: odczyt przez łącznik od początku do końca, gałąź z wbudowanym czytnikiem na atrapie, zwalnianie aparatu); na telefonie jeszcze niesprawdzone.

### Pole „Nazwa”

Pole jest opcjonalne (do 100 znaków, jak przy zmianie nazwy w panelu; spacje na początku i końcu są obcinane). Wpisana nazwa staje się lokalną nazwą nowych kanałów, a przez to ich **nazwą początkową w SUPLA** - serwer SUPLA ustawia ją tylko kanałowi, który nie ma jeszcze nazwy, czyli przy jego pierwszej rejestracji ([nazwy są lokalne](../instrukcja/kanaly.md#nazwy-kanałów)):

- gniazdko lub przekaźnik dostaje samą nazwę, a jego licznik energii tę nazwę z dopiskiem „licznik” (tak samo jak przy późniejszej zmianie nazwy gniazdka);
- kolejne przekaźniki, światła i rolety tego samego urządzenia dostają numer: „Garaż”, „Garaż 2”;
- czujnik dający kilka kanałów (np. ALPSTUGA) - nazwę z dopiskiem rodzaju, jak dotąd z nazwą modelu (temperatura i wilgotność, CO2, PM2.5); pojedynczy czujnik - samą nazwę;
- roleta na dwóch przekaźnikach - samą nazwę;
- światło dodawane do grupy albo urządzenie „bez kanału SUPLA” - nazwę lokalną w panelu (grupa zachowuje swoją nazwę); gdy urządzenie dostanie później własny kanał, kanał przejmie tę nazwę.

Puste pole: kanały dostają nazwę z modelu urządzenia, jak dotąd. Kanały nowego urządzenia powstają dopiero po zapisaniu nazwy, więc nazwa trafia do SUPLA już przy pierwszej rejestracji. Nazwę zmienia się potem w panelu; kanału, który już jest w SUPLA, to nie przemianuje - wtedy zmień nazwę w aplikacji SUPLA.

**Stan:** napisane i sprawdzone testami jednostkowymi oraz wyglądem formularza; na prawdziwym parowaniu i w SUPLA niesprawdzone.

## Zapisane kody parowania

Naklejka z kodem ginie, a urządzenie po resecie fabrycznym trzeba sparować ponownie - z tą bramką albo z nową. Dlatego po **udanym** parowaniu bramka zapisuje użyty kod przy urządzeniu: kod QR (`MT:…`) i kod numeryczny (wyliczany z kodu QR), albo sam kod numeryczny, jeśli tylko taki wpisano. Nieudane parowanie niczego nie zapisuje.

- **Przełącznik** „Zapisz kod parowania urządzenia” w zakładce „Urządzenia”, domyślnie włączony. Ustawienie zapisuje bramka (to samo na telefonie i komputerze); wyłączone - kody nowych urządzeń nie są zapisywane, a zapisane wcześniej zostają. Przycisk „i” obok wyjaśnia, do czego służy kod.
- **Gdzie jest kod:** w szczegółach urządzenia - w liście kanałów („Szczegóły”) i pod urządzeniem w „Urządzeniach bez kanału”: wiersz „Kod parowania: zapisany <data>” z przyciskami „Pokaż” (kod numeryczny i kod QR do zeskanowania telefonem albo inną bramką; znika sam po 2 minutach), „Kopiuj” (kod numeryczny do schowka; schowek działa tylko po `https://`), „Zmień kod” i „Usuń zapisany kod”. Obraz kodu QR tworzy bramka, bez usług z internetu.
- **Urządzenia sparowane wcześniej** (przed tą funkcją albo z wiersza poleceń): „Dodaj kod” w tym samym miejscu. Kod jest sprawdzany jak przy parowaniu (cyfra kontrolna, poprawność kodu QR), a kod QR innego modelu niż urządzenie jest odrzucany.
- **Lista wszystkich kodów:** „Zapisane kody parowania” w zakładce „Urządzenia”, także urządzeń, których bramka już nie ma; „Pobierz listę z kodami (JSON)” zapisuje je do pliku (nazwa, producent, model, kod numeryczny, kod QR, data).
- **Usunięcie urządzenia z kontrolera nie usuwa kodu** - po to jest zapisany. Kod usuwa się tylko przyciskiem „Usuń zapisany kod”. To samo urządzenie sparowane ponownie (ten sam kod albo, po odczycie, ten sam certyfikat urządzenia) aktualizuje swój wpis zamiast dopisywać nowy.
- Kody są w pliku `config/pairing-codes.json` (prawa 0600) i trafiają do [kopii zapasowej](../instrukcja/kopia-zapasowa.md#co-zawiera-kopia); [stan początkowy](../instrukcja/kopia-zapasowa.md#stan-początkowy) ich nie usuwa. Odtworzenie kopii zastępuje listę tą z kopii.
- **Bezpieczeństwo:** sam kod nie daje kontroli nad sparowanym urządzeniem - działa tylko, gdy urządzenie jest w trybie parowania (po resecie fabrycznym albo w otwartym oknie parowania). Kto ma kod i dostęp do urządzenia, może je przejąć - tak samo jak z naklejką. Panel pokazuje kody tylko po zalogowaniu hasłem (bez hasła panel jest do podglądu i kodów nie daje), nie ma ich w stanie odświeżanym co 2 s ani w dzienniku; więcej: [Bezpieczeństwo](../informacje/bezpieczenstwo.md).
- Dotyczy tylko Matter (Thread i Wi-Fi, przez Bluetooth serwera, Bluetooth telefonu i „Urządzenie jest już w sieci”). Urządzenia Zigbee parują się bez kodu (kody instalacyjne Zigbee są rzadkie i nie są obsługiwane). Kopia z bramki ESP (`.m2s`) nie zawiera kodów parowania, więc import ich nie przenosi.

**Stan:** napisane i sprawdzone testami (jednostkowe, API panelu, Chromium bez okna pod CSP: przełącznik, „i”, „Pokaż” z obrazem QR, „Dodaj kod”, panel bez hasła); na prawdziwym parowaniu niesprawdzone.

Urządzenia Zigbee dodaje się bez kodu w „Urządzeniach” po wybraniu „Zigbee” i otwarciu sieci na 5 minut. Wymaga to skonfigurowanego radia Zigbee, bez datasetu Thread i bez Bluetootha. Szczegóły: [Parowanie Zigbee](../instrukcja/zigbee.md).

## Bluetooth telefonu zamiast serwera

Serwer nie musi mieć Bluetootha: radiem przy parowaniu może być telefon z Androidem, na którym otwarty jest panel. Kontroler (`matterjs-server`) działa wtedy jako pośrednik Bluetooth i zleca operacje stronie panelu w Chrome (Web Bluetooth), a łącznik przekazuje je przez zalogowaną sesję panelu. Sieć Thread i Wi-Fi przekazuje urządzeniu kontroler, jak zwykle. Szczegóły techniczne: [Bluetooth telefonu: protokół i projekt](../dla-rozwijajacych/ble-przez-telefon.md).

**Stan: sprawdzone na sprzęcie 2026-12-17.** Chrome 159 na Androidzie, czujnik ruchu IKEA MYGGSPRAY, kontroler w trybie pośrednika, radio Thread ESP32-C6 po USB: parowanie udało się za pierwszym razem i trwało 86 s (uwierzytelnienie kodem ok. 8 s), czujnik dołączył do sieci Thread bramki. Bluetooth działał na stronie z klikniętym ostrzeżeniem o certyfikacie, **bez instalowania urzędu bramki**. Wyniki pomiarów: [Bluetooth telefonu: protokół i projekt](../dla-rozwijajacych/ble-przez-telefon.md#pomiary-na-sprzęcie-2026-12-17).

Wymagania:

- Chrome na Androidzie (iPhone i Firefox nie mają Web Bluetooth);
- panel otwarty po `https://` ([Panel WWW, HTTPS](../instrukcja/panel.md#https)) - przeglądarka udostępnia Bluetooth tylko bezpiecznym stronom. Certyfikat:
    1. **wystarczy kliknąć ostrzeżenie** (Zaawansowane → Przejdź do strony) - sprawdzone; przy pierwszym wejściu warto porównać odcisk SHA-256 urzędu (w szczegółach certyfikatu w przeglądarce: certyfikat na górze łańcucha) z odciskiem z `docker compose logs bridge | grep odcisk` ([dlaczego](../informacje/bezpieczenstwo.md#https-i-urząd-certyfikacji-bramki));
    2. opcjonalnie: urząd bramki zainstalowany w telefonie - ostrzeżenie znika ([instrukcja](../instrukcja/panel.md#certyfikat-urzędu-w-telefonie-i-komputerze));
    3. opcjonalnie: własny certyfikat publiczny dla nazwy w swojej domenie - bez ostrzeżenia i bez urzędu w telefonie ([przykład](../instrukcja/panel.md#przykład-certyfikat-lets-encrypt-dla-nazwy-w-swojej-domenie));
- kontroler w trybie pośrednika: w `.env` `COMPOSE_FILE=docker-compose.yml:docker-compose.ble-proxy.yml` **zamiast** `docker-compose.bluetooth.yml` i `docker compose up -d`. Jeśli używasz dodatków Zigbee, zachowaj je w `COMPOSE_FILE`. Kontroler nie używa naraz pośrednika i Bluetootha serwera - w tym trybie adapter serwera jest nieużywany. Powrót: z powrotem `docker-compose.bluetooth.yml` w `COMPOSE_FILE` i `docker compose up -d`. Sparowane urządzenia zostają w obu przypadkach.

Parowanie:

1. Otwórz panel na telefonie (`https://<adres-bramki>:8099`, zaloguj się) i wybierz „Dodaj urządzenie”. Jeśli widzisz wybór rodzaju urządzenia, zaznacz „Matter”. Ma być „Bluetooth: ten telefon”; w razie wątpliwości rozwiń „Bluetooth tego telefonu - diagnostyka” (wiersz „Kontroler w trybie pośrednika: tak”).
2. Wprowadź urządzenie w tryb parowania (po resecie fabrycznym) i połóż telefon obok niego.
3. Podaj kod: „Skanuj QR”, zdjęcie albo wpisanie ręczne.
4. Kliknij „Sparuj”, a w oknie Chrome wybierz urządzenie. Może się pojawić jako „Nieznane urządzenie” albo bez nazwy. Urządzenie, które właśnie włączyłeś do prądu, zwykle jest na górze listy (najsilniejszy sygnał). Pole „Pokaż tylko urządzenia z usługą Matter” w szczegółach „Bluetooth” zawęża listę. Jeśli po jego zaznaczeniu urządzenia nie ma, odznacz je.
5. Do końca parowania (ok. 1,5 minuty) trzymaj telefon przy urządzeniu, nie wygaszaj ekranu (panel prosi o blokadę wygaszania) i nie przełączaj aplikacji. Postęp jest pod formularzem i w zakładce „Ustawienia” → „Logi”.

![Formularz Matter w widoku telefonu z komunikatem „Bluetooth: ten telefon” (atrapa Web Bluetooth)](../img/panel-ble-telefon.png){ width="390" }

Parowanie przez telefon jest wolniejsze niż przez adapter serwera: Chrome nie podaje stronie rozmiaru pakietu Bluetooth, więc dane idą porcjami po 20 bajtów. Ostrzeżenie kontrolera o przekroczonym czasie sprawdzania unieważnionych certyfikatów (DCL) jest niegroźne - kontroler przyjmuje wtedy certyfikat urządzenia bez tego sprawdzenia.

**Zerwany Bluetooth.** Gdy połączenie z urządzeniem zerwie się w trakcie parowania, panel od razu to napisze, a na przycisku pojawi się „Czekanie na kontroler…”. Bramka nie przerywa wtedy parowania. Jeśli urządzenie dostało już dane sieci Thread lub Wi-Fi, może się samo rozłączyć i dokończyć parowanie przez sieć. Jeśli Bluetooth zerwał się wcześniej, kontroler ponowi połączenie albo zgłosi błąd. Poczekaj na wynik, zanim spróbujesz jeszcze raz. Komunikat sprawdzono w Chromium z atrapą Bluetootha, bez próby na telefonie.

![Komunikat o zerwanym połączeniu Bluetooth (przykładowe dane)](../img/panel-ble-przerwane.png){ width="390" }

Panel parowania przez telefon prowadzi jedna osoba naraz; druga dostaje komunikat, że parowanie trwa.

Niesprawdzone: filtr „tylko urządzenia ogłaszające usługę Matter” na urządzeniach IKEA, wygaszenie ekranu w trakcie parowania, inne urządzenia niż MYGGSPRAY.

## Zamiana urządzenia i ponowne parowanie

**Nowe urządzenie w miejsce starego** (np. zepsutego gniazdka): w polu „Po sparowaniu” wybierz „Zastąp urządzenie w kanale N” albo - dla kanału wcześniej odłączonego - „Podłącz do odłączonego kanału N”. Po sparowaniu nowe urządzenie przejmuje wszystkie kanały i miejsca w grupach starego, a numery, nazwy i historia w SUPLA zostają. Rodzaj musi się zgadzać (przekaźnik za przekaźnik, światło za takie samo światło, czujnik za taki sam czujnik, roleta za roletę); licznik energii przechodzi, gdy nowe gniazdko go ma, a inaczej zostaje odłączony. Gdy rodzaj się nie zgadza, nic się nie zmienia, a nowe urządzenie zostaje sparowane bez kanału (komunikat pod formularzem). Pole „Nazwa” jest wtedy pomijane - kanały mają już nazwy. Urządzenie sparowane wcześniej bez kanału podpina się tak samo, bez parowania: [Zamiana i odłączanie urządzeń](../instrukcja/kanaly.md#zamiana-i-odłączanie-urządzeń).

**To samo urządzenie sparowane ponownie** (po resecie fabrycznym, zwykłym „Sparuj”): łącznik rozpoznaje je po certyfikacie urządzenia i samo przejmuje swoje dawne kanały, nazwy i miejsca w grupach; komunikat: „To urządzenie było już sparowane jako węzeł N: przejęło swoje dotychczasowe kanały…”. Nowe kanały nie powstają, a wybór z pola „Po sparowaniu” i „Nazwa” są pomijane. Stary numer węzła łącznik usuwa z kontrolera. Działa to tylko dla urządzenia, którego certyfikat łącznik zdążył wcześniej odczytać (w szczegółach kanału: „Po resecie i ponownym parowaniu: rozpozna się samo”) - urządzenia sparowane przed tą funkcją muszą być choć raz dostępne po aktualizacji łącznika. Gdy certyfikatu nie da się odczytać, urządzenie dostaje nowe kanały jak dotąd. Rozpoznanie działa także dla urządzenia sparowanego poza panelem (np. z wiersza poleceń).

Szczegóły i zasady: [Kanały: zamiana i odłączanie](../instrukcja/kanaly.md#zasady-zamiany-i-odłączania).

**Stan:** rozpoznanie ponownie sparowanego urządzenia **sprawdzone na sprzęcie 2026-12-17**: czujnik IKEA MYGGSPRAY po resecie i ponownym parowaniu (nowy numer węzła) przejął swój dawny kanał SUPLA i nazwę, nowy kanał nie powstał, a stary węzeł został usunięty z kontrolera. Zamiana na inne urządzenie i podłączanie do odłączonego kanału: napisane i sprawdzone testami jednostkowymi, na sprzęcie niesprawdzone.

## Urządzenia Matter na Wi-Fi

Urządzenia Matter na Wi-Fi (np. moduł rolet Sonoff MINI-RBS) paruje się przez Bluetooth tak samo jak urządzenia Thread, ale w trakcie parowania kontroler musi przekazać im nazwę i hasło sieci Wi-Fi. Dlatego przed pierwszym takim parowaniem:

1. W zakładce „Urządzenia” rozwiń „Wi-Fi dla urządzeń Matter”, wpisz nazwę sieci (SSID) i hasło, „Zapisz sieć Wi-Fi”. Łącznik zapisuje je u siebie i od razu przekazuje kontrolerowi Matter; później przekazuje je po każdym swoim uruchomieniu i zawsze, gdy kontroler ich nie ma (np. po odtworzeniu kontrolera od zera).
2. Paruj jak zwykle (kod, „Sparuj”). W szczegółach „Bluetooth” zostaw odznaczone pole „Urządzenie jest już w sieci…”.

Wymagania:

- **Bluetooth hosta albo telefonu** jest potrzebny jak przy urządzeniach Thread - przez niego idzie parowanie. Kontroler przekazuje sieć Wi-Fi tylko przy parowaniu przez Bluetooth; przy „Urządzenie jest już w sieci” jej nie używa.
- **Sieć 2,4 GHz** - te urządzenia zwykle nie obsługują 5 GHz. Sieci otwarte (bez hasła) nie są obsługiwane; hasło ma 8-64 znaki.
- **Ta sama podsieć co serwer.** Po sparowaniu kontroler znajduje urządzenie przez mDNS i rozmawia z nim bezpośrednio po IPv6, więc urządzenie musi trafić do tej samej sieci lokalnej (podsieci) co host z łącznikiem. Sieć gości albo osobna sieć dla IoT za routerem zwykle to uniemożliwia.
- **Radio Thread nie jest potrzebne** - urządzenia Wi-Fi nie korzystają z dongla ani z `otbr`; można je parować także bez sieci Thread.

Zapisana sieć jest jedna (taka, jaką dostaje każde nowo parowane urządzenie Wi-Fi). Zmiana albo usunięcie sieci w panelu nie dotyczy urządzeń już sparowanych - zostają w sieci, którą dostały przy parowaniu. Hasła panel nie pokazuje: by zmienić samą nazwę sieci, trzeba wpisać hasło ponownie; zapis tej samej nazwy z pustym hasłem zostawia zapisane hasło.

Gdzie leżą dane: nazwa i hasło są w pliku `config/wifi.json` (uprawnienia 0600, poza repozytorium, w [kopii zapasowej](../instrukcja/kopia-zapasowa.md#co-zawiera-kopia)). Kontroler Matter trzyma własną kopię w `data/matter`. Hasło nie trafia do dziennika łącznika i nie wraca w żadnej odpowiedzi panelu ani kontrolera (panel dostaje tylko nazwę sieci i informację, że hasło jest zapisane); zakładka „Ustawienia” → „Logi” wycina je także z dziennika kontrolera.

**Stan:** napisane i sprawdzone testami jednostkowymi; polecenia kontrolera (`set_wifi_credentials`, `remove_wifi_credentials`) sprawdzone na `matterjs-server` 1.6.1 uruchomionym lokalnie bez radia i bez Bluetootha. Parowanie prawdziwego urządzenia Wi-Fi z Linuksa niesprawdzone (moduł MINI-RBS działał z wersją ESP).

## Parowanie z wiersza poleceń

```bash
docker compose run --rm bridge commission
```

Polecenie zapyta o kod (dzięki temu kod nie trafia do historii powłoki). Wariant bez Bluetootha, dla urządzenia udostępnionego z innej aplikacji:

```bash
docker compose run --rm bridge commission --network-only
```

Sieć Wi-Fi dla urządzeń Matter na Wi-Fi (hasło zawsze z pytania, nie z wiersza poleceń):

```bash
docker compose run --rm bridge set-wifi-credentials NazwaSieci
docker compose run --rm bridge set-wifi-credentials --remove
```

Nazwę kanałów z wiersza poleceń ustawia się po parowaniu w panelu - `commission` nie ma pola nazwy.

## Ile to trwa i jak to śledzić

Udane parowanie przez Bluetooth trwa ok. 1,5-2 minut na urządzenie (przez telefon zmierzone 86 s): dane idą małymi porcjami, a kroków jest kilkanaście (uwierzytelnienie kodem, sprawdzenie certyfikatów, przekazanie sieci Thread, ponowne połączenie już przez Thread). Postęp widać w panelu w zakładce „Ustawienia” → „Logi” (źródło „Kontroler Matter”, filtr `commissioning step`).

![Panel WWW - logi](../img/panel-logi.png)

Jeśli urządzenie nie jest w trybie parowania, kontroler szuka go przez 3 minuty i dopiero wtedy zgłasza błąd. Po fabrycznym resecie urządzenie rozgłasza się pod nowym adresem Bluetooth; kontroler najpierw próbuje starego (w dzienniku „interface not found in proxy object”), a po chwili znajduje nowy - to nie jest błąd do naprawiania.

## Gdy parowanie się nie uda

Parowanie przez Bluetooth Raspberry Pi 4 bywa zawodne. W testach połączenie BLE z gniazdkiem udawało się w części prób (błąd `le-connection-abort-by-local`, kod HCI 0x3e); pierwsze parowanie nie powiodło się po trzech próbach kontrolera, drugie się udało. Żarówka sparowała się za pierwszym razem.

Co robić:

1. **Ponów.** Kliknij „Sparuj” jeszcze raz z tym samym kodem - to zwykle wystarcza.
2. Sprawdź, czy urządzenie jest nadal w trybie parowania (GRILLPLATS: 15 minut od włożenia do prądu). Jeśli nie - wyjmij i włóż ponownie albo zresetuj.
3. Zbliż urządzenie do Raspberry Pi na czas parowania.
4. Jeśli błąd brzmi „No commissionable device was discovered” przy każdej próbie - kontroler w ogóle nie widzi urządzenia przez Bluetooth: [Rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#no-commissionable-device-was-discovered).

Komunikat błędu jest w panelu oraz w logach: `docker compose logs bridge matter-server`.

## Sekrety

Kody parowania `MT:…`, dataset Thread i hasło sieci Wi-Fi są sekretami - nie zapisuj ich w repozytorium, zgłoszeniach ani zrzutach ekranu. Panel pokazuje wpisany kod parowania (także odczytany ze zdjęcia), żeby dało się go sprawdzić, i nie wypisuje go w dzienniku. Kod zapisuje tylko po udanym parowaniu i przy włączonym przełączniku ([Zapisane kody parowania](#zapisane-kody-parowania)); dataset Thread i hasło Wi-Fi ukrywa jak hasła.
