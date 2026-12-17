# Panel WWW

Panel jest częścią łącznika (`bridge`). Służy do wpisania konta SUPLA, parowania urządzeń, sterowania i podglądu kanałów, pobierania diagnostyki i kopii zapasowych. Odświeża się sam co 2 sekundy.

**Stan sprawdzenia:** na Raspberry Pi sprawdzone są dostęp z LAN z logowaniem, zapis konta SUPLA, parowanie kodem i zdjęciem QR z telefonu, sterowanie gniazdkiem i światłami oraz pobieranie kopii. Funkcje sprawdzone tylko testami albo na atrapie mają to zaznaczone przy opisie.

![Panel Matter2Supla - widok całości](../img/panel.png)

Zrzuty ekranu pokazują panel na przykładowych danych (skrypt [`docs/img/make_screenshots.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/docs/img/make_screenshots.py)), nie prawdziwą instalację. Na telefonie panel układa się w jedną kolumnę ([zrzut](#zrzuty-ekranu)).

## Zakładki

| Zakładka | Co jest w środku |
| --- | --- |
| **Kanały** | lista kanałów SUPLA ze sterowaniem i szczegółami (urządzenia Zigbee z oznaczeniem „Zigbee”), kanały wirtualne, urządzenia bez kanału, zamiana i odłączanie urządzeń; opis: [Kanały i grupy świateł](kanaly.md). Liczba przy zakładce to liczba kanałów, a dopisek `+N` oznacza urządzenia czekające bez kanału |
| **Grupy świateł** | tworzenie grup i zmiana ich składu: [Grupy świateł](kanaly.md#grupy-świateł) |
| **Energia** | moc i zużycie energii liczników na wykresach (24 h, dzień, miesiąc, rok): [Wykresy energii](energia.md) |
| **Mapa sieci** | urządzenia Thread albo Zigbee, ich role i jakość łączy między nimi: [Mapa sieci](mapa-sieci.md) |
| **Akcje** | piloty (gesty przycisków → akcje na kanałach), reguły czujników i reguły progowe z oknami godzinowymi, powiadomienia Pushover i ostatnie zdarzenia: [Akcje lokalne](akcje-lokalne.md), [Powiadomienia](powiadomienia.md). Napisane i sprawdzone testami, bez prawdziwych pilotów |
| **Parowanie** | formularz parowania (kod albo zdjęcie kodu QR, nazwa, cel parowania), sieć Wi-Fi dla urządzeń Matter na Wi-Fi, dataset sieci Thread, sieć Zigbee (gdy włączona: stan, kreator, parowanie, kanał radiowy - [Zigbee](zigbee.md)): [niżej](#parowanie-urządzenia) |
| **Radia** | pudełka radiowe Thread w sieci: przejęcie, wybór radia Thread (nowa sieć, przeniesienie z dongla, kopia), trasa do sieci Thread na serwerze, aktualizacja firmware, inne routery graniczne Thread w domu: [Pudełko radiowe w sieci](../pierwsze-kroki/pudelko-radiowe.md). Wykrzyknik przy zakładce oznacza problem z przejętym pudełkiem (zniknęło z sieci, odrzuca token). Napisane i sprawdzone testami, bez prawdziwego pudełka |
| **Aktualizacje** | wersje firmware urządzeń Matter, sprawdzanie i aktualizacja z potwierdzeniem, postęp i wyniki: [Aktualizacje](aktualizacje.md#firmware-urządzeń-matter). Liczba przy zakładce to liczba dostępnych aktualizacji, „…” - aktualizacja w toku |
| **System** | konto SUPLA ([Pierwsze uruchomienie](../pierwsze-kroki/pierwsze-uruchomienie.md#3-wpisz-konto-supla)), kopie zapasowe, odtworzenie, stan początkowy i tożsamość SUPLA ([niżej](#kopie-zapasowe)) |
| **Logi** | dziennik kontrolera Matter i łącznika: [niżej](#logi) |

Wybrana zakładka jest zapisana w adresie strony (np. `#grupy`), więc odświeżenie jej nie zmienia. Gdy adres nie wskazuje zakładki, panel wybiera ją sam przy otwarciu: bez wpisanego konta SUPLA „System” (tam jest formularz konta), z kontem na telefonie (ekran dotykowy, wąskie okno) „Parowanie”, a na komputerze „Kanały”. Dopóki konta nie ma, zakładka „Parowanie” pokazuje żółtą informację, że kanały pojawią się w SUPLA dopiero po jego wpisaniu.

## Dostęp

### Domyślnie: tylko lokalnie

Panel nasłuchuje na `127.0.0.1:8099`. Bez hasła działa tylko do podglądu - u góry pokazuje baner, w którym ustawia się pierwsze hasło (tylko wprost z tego urządzenia, także przez tunel SSH niżej; przez pośrednika na tym samym hoście - nie). Po ustawieniu hasła panel wymaga logowania. Hasło z `.env` (`M2S_WEB_PASSWORD`) ma pierwszeństwo ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#panel-www)). Z innego komputera otwórz panel przez tunel SSH:

```bash
ssh -L 8099:127.0.0.1:8099 <użytkownik>@<adres-rpi>
```

i wejdź na `http://localhost:8099`.

### Z sieci LAN - z hasłem

Potrzebne m.in. po to, żeby zrobić zdjęcie kodu QR telefonem. `host/install.sh --lan` robi te kroki sam (wylosowane hasło w `.env`, adres hosta w `web.host`).

1. W `.env` ustaw hasło:

   ```bash
   M2S_WEB_PASSWORD=<hasło>
   ```

2. W `config/devices.yaml` ustaw adres, na którym panel ma nasłuchiwać (adres hosta w LAN):

   ```yaml
   web:
     enabled: true
     host: <adres-rpi>
     port: 8099
   ```

3. Uruchom łącznik ponownie:

   ```bash
   docker compose up -d --force-recreate bridge
   ```

Panel będzie pod `http://<adres-rpi>:8099`. Jeśli `web.host` jest inny niż `127.0.0.1`, a hasła nie ma, łącznik **nie wystartuje** (komunikat w `docker compose logs bridge`).

Panel odpowiada pod adresem IP, `localhost`, adresem z `web.host` i nazwą maszyny (także `<nazwa>.local`). Inną nazwę, np. z lokalnego DNS, dopisz w `.env` jako `M2S_WEB_HOSTS=bramka.dom.lan` (lista po przecinku) - bez tego panel odpowie błędem 421 ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#panel-www)). Pobieranie kopii, odtwarzanie i stan początkowy działają tylko wtedy, gdy hasło jest ustawione, także przy dostępie lokalnym.

!!! warning "Połączenie nie jest szyfrowane"
    Panel działa po HTTP. Hasło, kody parowania i pobierane kopie zapasowe idą przez sieć jawnym tekstem. Używaj panelu tylko w zaufanej sieci LAN i nie wystawiaj portu 8099 do Internetu.

Plik `config/devices.yaml` jest także zapisywany przez łącznik (przy dopisywaniu kanałów), a ręcznie dodane komentarze nie przetrwają. Żeby zmiana nie została nadpisana, edytuj go przy zatrzymanym łączniku (`docker compose stop bridge`).

### Logowanie

![Formularz logowania](../img/panel-logowanie.png)

- Formularz z samym hasłem; sesja trzymana w ciasteczku przez 180 dni i przedłużana przy każdym wejściu do panelu. Restart łącznika ani hosta nie wylogowuje: sesje są zapisane w `config/web-sessions.json` (same skróty, bez tokenów). Zmiana hasła panelu unieważnia wszystkie sesje. Sprawdzone na Raspberry Pi: po restarcie łącznika zalogowana przeglądarka nie musi podawać hasła ponownie. Przycisk „Wyloguj” jest w nagłówku.
- Dla skryptów działa też nagłówek HTTP Basic (nazwa użytkownika dowolna):

  ```bash
  curl -u m2s:<hasło> http://<adres-rpi>:8099/api/state
  ```

- Nieudane próby logowania (formularz i nagłówek Basic) są ograniczone: po 5 nieudanych próbach z jednego adresu (dla IPv6: z sieci /64) logowanie z niego jest wstrzymane na 30 s, a każda kolejna nieudana próba podwaja czas (najwyżej godzina). Próba liczy się, zanim panel przeczyta hasło. Ponad 50 nieudanych prób w 10 minut z dowolnych adresów nie blokuje logowania, tylko je spowalnia: próby idą po jednej, co 2 sekundy. Zalogowane już przeglądarki działają dalej, a restart łącznika zeruje liczniki. Liczy się adres połączenia, nie nagłówek `X-Forwarded-For` - za odwrotnym pośrednikiem wszystkie próby mają jego adres.
- Panel można wyłączyć: `web.enabled: false`.

## Nagłówek i komunikaty

Znaczniki „MQTT” i „Matter · wersja” pokazują połączenie łącznika z brokerem i kontrolerem. Żółty komunikat u góry informuje o problemie z konfiguracją SUPLA (np. brak konta albo konflikt kanałów).

W stopce widać wersję łącznika - nazwa z wersją jest odnośnikiem do repozytorium na GitHubie, a skrót rewizji w nawiasie do konkretnego commita. Gdy na GitHubie jest nowsze wydanie, u góry pojawia się komunikat „Dostępna wersja X” z odnośnikiem do opisu wydania; panel niczego sam nie aktualizuje - robi się to poleceniem `sudo ./host/update.sh` na hoście. Sprawdzanie można wyłączyć (`update_check: false`); szczegóły: [Aktualizacje](aktualizacje.md).

## Parowanie urządzenia

![Sekcja „Parowanie urządzenia”](../img/panel-parowanie.png)

Formularz przyjmuje kod `MT:…` albo kod numeryczny. Kod jest widoczny w polu (żeby dało się go sprawdzić przed parowaniem), nie trafia do dziennika ani do zapisanych plików. Kod można wpisać, albo odczytać ze zdjęcia: „Zrób zdjęcie kodu QR” (aparat telefonu) / „Wybierz zdjęcie z galerii”. Zdjęcie jest dekodowane lokalnie w łączniku i nigdzie nie jest zapisywane; limit rozmiaru to 12 MB (przeglądarka zmniejsza zdjęcie przed wysłaniem).

Pole „Nazwa” (opcjonalne, do 100 znaków) nadaje nowym kanałom nazwę lokalną, która jest też ich nazwą początkową w SUPLA: gniazdko dostaje samą nazwę, licznik tę nazwę z dopiskiem „licznik”, kolejne przekaźniki numer, czujniki kilku rodzajów dopisek rodzaju; światło dodawane do grupy albo urządzenie bez kanału dostaje ją jako nazwę w panelu. Puste pole - nazwa z modelu urządzenia. Szczegóły: [Parowanie](../pierwsze-kroki/parowanie.md#pole-nazwa).

Pole wyboru „Urządzenie jest już w sieci…” przełącza na parowanie bez Bluetootha. Jeśli kontroler nie ma Bluetootha, panel zaznacza je sam i wyświetla o tym informację.

Lista „Po sparowaniu” decyduje, co stanie się z nowym urządzeniem:

- **Osobny kanał SUPLA** (domyślnie) - urządzenie dostaje własny kanał, jak dotąd;
- **Do grupy: …** - światło trafia do wybranej [grupy świateł](kanaly.md#grupy-świateł) i nie dostaje własnego kanału;
- **Roleta na dwóch przekaźnikach (góra/dół)** - dwa przekaźniki urządzenia (np. podwójny przekaźnik sterujący silnikiem rolety) dostają jeden kanał rolety zamiast dwóch kanałów przekaźników: niższy endpoint = góra, następny = dół; kolejne przekaźniki i licznik dostają kanały jak zwykle. Urządzenie bez dwóch przekaźników zostaje bez kanału, a panel pokazuje błąd ([opis rolety](../informacje/urzadzenia.md#roleta-na-dwóch-przekaźnikach));
- **Bez kanału SUPLA** - urządzenie jest tylko sparowane; kanał można dodać później przyciskiem „Dodaj kanał”;
- **Zastąp urządzenie w kanale…** / **Podłącz do odłączonego kanału…** - nowe urządzenie przejmuje kanały wskazanego urządzenia ([Zamiana i odłączanie urządzeń](kanaly.md#zamiana-i-odłączanie-urządzeń)).

Wybór ma znaczenie, bo kanał SUPLA jest trwały: światło sparowane z domyślnym ustawieniem dostaje własny kanał od razu. Do grupy można je dodać także później, ale kanał już zostanie.

W rozwijanej części „Sieć Wi-Fi dla urządzeń Matter over Wi-Fi” zapisuje się nazwę (SSID) i hasło sieci, którą kontroler przekaże przez Bluetooth urządzeniom Matter na Wi-Fi (np. Sonoff MINI-RBS). Panel pokazuje zapisaną nazwę sieci i to, czy kontroler ją ma, ale **hasła nigdy nie pokazuje ani nie odsyła** - pole hasła zostawione puste przy tej samej nazwie sieci zachowuje zapisane hasło. „Usuń zapisaną sieć” usuwa ją z łącznika i z kontrolera (wymaga połączenia z kontrolerem). Gdy kontroler jest niedostępny w chwili zapisu, łącznik zapamiętuje sieć i przekazuje ją po połączeniu. Wymagania (2,4 GHz, ta sama podsieć co serwer, Bluetooth w serwerze, radio Thread niepotrzebne): [Parowanie](../pierwsze-kroki/parowanie.md#urządzenia-matter-na-wi-fi).

W rozwijanej części „Dataset sieci Thread” widać, czy kontroler ma zapisany dataset, i można go wkleić (wynik `docker exec otbr ot-ctl dataset active -x`).

Przebieg parowania, tryb parowania urządzeń i typowe niepowodzenia: [Parowanie](../pierwsze-kroki/parowanie.md).

## Zrzut diagnostyczny

Przycisk „Diagnostyka” pobiera plik `matter-node-<id>.json` z atrybutami węzła i listą klastrów na endpointach. To samo z wiersza poleceń:

```bash
docker compose run --rm bridge diagnostics <node_id> > node.json
```

Domyślnie ze zrzutu usuwane są: numer seryjny, identyfikator egzemplarza, etykieta i lokalizacja oraz klastry z danymi sieci i poświadczeniami. Pełny zrzut (`--full` w CLI albo `?full=1` w adresie `/api/nodes/<id>/diagnostics`) zawiera te dane - **nie publikuj go**.

Format pasuje do komendy `import_test_node` kontrolera, więc zrzut można wczytać jako węzeł testowy ([Testy i wydania](../dla-rozwijajacych/rozwoj.md#dopisywanie-obsługi-nowego-typu-urządzenia)).

## Logi

![Zakładka „Logi”: dziennik kontrolera Matter w czasie parowania (przykładowe dane)](../img/panel-logi.png)

Zakładka pokazuje koniec dziennika, odświeżany co 2 s, gdy jest otwarta:

- **Kontroler Matter** - tu widać parowanie krok po kroku (wiersze „commissioning step”), próby połączenia Bluetooth i utratę łączności z urządzeniami;
- **Łącznik** - kanały, komendy, zapisy konfiguracji, start i wynik parowania.

Pole „Filtr” zostawia wiersze zawierające wpisany tekst (np. `commission` albo `@1:4` dla węzła 4), a „Tylko ostrzeżenia i błędy” ukrywa resztę. Odznaczenie „Odświeżaj i przewijaj” zatrzymuje widok, żeby dało się go spokojnie przeczytać. Kody parowania i długie ciągi szesnastkowe (certyfikaty, klucze) są w panelu ukrywane.

Dziennik kontrolera jest zapisywany do `data/matter/logs/` (rotacja dobowa, 7 plików) i nie trafia do kopii zapasowych. Po aktualizacji ze starszej wersji pojawi się dopiero po ponownym utworzeniu kontenerów (`docker compose up -d`), co robi też `host/update.sh`.

## Kopie zapasowe

![Sekcja „Kopie zapasowe”](../img/panel-kopie.png)

Przycisk „Zrób kopię teraz” zleca kopię ręczną: na kilkanaście sekund zatrzymuje się kontroler Matter i połączenie z SUPLA, potem kopia pojawia się na liście. Kopie ręczne są tymczasowe - zostają najwyżej trzy i każda usuwa się sama po 3 dniach; przy każdej widać, kiedy zniknie. Wymaga jednostek systemd na hoście ([Kopia zapasowa](kopia-zapasowa.md#kopia-ręczna-z-panelu)).

Niżej lista kopii z przyciskami „Pobierz” i „Odtwórz…”. Na liście są kopie ręczne, z harmonogramu, sprzed aktualizacji i sprzed resetu lub odtworzenia (`backups-update/`). Kopie **zawierają sekrety**, a panel nie szyfruje połączenia - pobieraj je i wysyłaj tylko w zaufanej sieci. Szczegóły: [Kopia zapasowa](kopia-zapasowa.md).

### Odtworzenie i stan początkowy

![Sekcja „Odtworzenie i stan początkowy”](../img/panel-odtworzenie.png)

- „Odtwórz…” przy kopii albo „Odtwórz z pliku kopii…” (plik z komputera) - zastępuje stan bramki kopią. Wymaga wpisania słowa `ODTWÓRZ`. `.env` tego hosta i zalogowane sesje zostają.
- „Stan początkowy…” - czyści bramkę. Domyślnie zostają tożsamość SUPLA i sieć Thread. Wymaga wpisania słowa `RESET`.

Przed każdą z tych operacji host robi kopię obecnego stanu. Usługi stoją przez kilka minut, a po powrocie panel pokazuje wynik. Bez jednostek systemd na hoście zamiast przycisków jest polecenie do uruchomienia. Opis: [Odtworzenie z panelu](kopia-zapasowa.md#odtworzenie-z-panelu), [Stan początkowy](kopia-zapasowa.md#stan-początkowy).

### Tożsamość SUPLA

Sekcja pojawia się, gdy kontener `supla` wstrzymał start, bo zniknął plik z identyfikatorem urządzenia SUPLA. Wtedy u góry panelu jest też czerwony komunikat. Wybór: odtworzenie samej tożsamości z kopii albo świadomie nowa tożsamość (słowo `NOWA`). Sekcja pojawia się też przez 7 dni po zmianie tożsamości przez odtworzoną kopię. Opis: [Ochrona tożsamości SUPLA](kopia-zapasowa.md#ochrona-tożsamości-supla).

## Zrzuty ekranu

Dane na zrzutach są przykładowe. Zrzuty poszczególnych części panelu są przy ich opisach: [kanały](kanaly.md#lista-kanałów), [grupy świateł](kanaly.md#grupy-świateł), [urządzenia bez kanału](kanaly.md#urządzenia-bez-kanału), [parowanie](#parowanie-urządzenia), [piloty i reguły](akcje-lokalne.md), [powiadomienia](powiadomienia.md), [logi](#logi), [kopie zapasowe](#kopie-zapasowe), [logowanie](../pierwsze-kroki/pierwsze-uruchomienie.md#2-otwórz-panel) i [konto SUPLA](../pierwsze-kroki/pierwsze-uruchomienie.md#3-wpisz-konto-supla).

Panel na telefonie (zakładka „Parowanie”):

![Panel WWW na telefonie](../img/panel-telefon.png)

Parowanie w toku:

![Panel WWW - parowanie w toku](../img/panel-parowanie-trwa.png)
