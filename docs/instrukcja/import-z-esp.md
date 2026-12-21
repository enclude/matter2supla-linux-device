# Przeniesienie z bramki ESP

Kopię zapasową z [bramki ESP](https://enclude.github.io/matter2supla-esp/) (plik `.m2s` z jej panelu) można wczytać do świeżej instalacji wersji Linux. Od wersji 0.8.0 wybierasz zakres importu.

Od wersji 0.12.0 przy pierwszej instalacji zaznacz [kopię ESP w kreatorze WWW](../pierwsze-kroki/instalacja-www.md#1-punkt-wyjścia) lub [odpowiedz na pytania w terminalu](../pierwsze-kroki/instalacja.md#interfejs-panel-i-radia). Dla importu w przeglądarce włącz także dostęp do odtwarzania z panelu. Plik wybierzesz dopiero po zalogowaniu do zainstalowanej bramki.

## Który tryb wybrać

| Co chcesz zachować | Pełna migracja (domyślna) | Tylko sieć Thread i sparowane urządzenia Matter |
| --- | --- | --- |
| Sieć Thread, kontroler Matter i lista sparowanych urządzeń | Tak | Tak |
| Sparowanie pilotów i urządzeń należących do grup | Tak | Tak |
| Konto i tożsamość urządzenia SUPLA z ESP | Tak | Pominięte |
| Kanały, nazwy i grupy z ESP | Tak | Pominięte |
| Reguły, akcje pilotów i powiadomienia | Tak | Pominięte |
| Ustawienia Wi-Fi z ESP | Opcjonalnie | Pominięte |

**Pełna migracja** zachowuje numery i typy kanałów, a dzięki tej samej tożsamości SUPLA także historię, nazwy, sceny i harmonogramy w Cloud.

**Tylko sieć Thread i sparowane urządzenia Matter** pozwala skonfigurować SUPLA od początku. Konto i tożsamość SUPLA zainstalowane lokalnie pozostają bez zmian. Jeśli ich nie było, po imporcie skonfiguruj konto i wybierz „Dodaj kanał” przy urządzeniach, które chcesz udostępnić. Automatyczne dodawanie kanałów jest wyłączone. Nowe kanały mają własne numery i historię. Urządzenia na baterie mogą pojawić się dopiero po wybudzeniu.

Jeśli przenosisz też sieć Zigbee z [Z2S](zigbee.md#kopia-z-z2s-zigbee2supla) lub [Zigbee2MQTT](zigbee.md#przejęcie-sieci-z-zigbee2mqtt), zacznij od pliku `.m2s`. Sprawdź urządzenia Matter, a potem wykonaj import Zigbee. Wcześniejszy zapis nazw lub dodanie kanałów Zigbee może zablokować import `.m2s`.

Na telefonie wybierz [„Menu”](panel.md#zakładki) → „Ustawienia”.

!!! warning "Zakres sprawdzenia"
    Na PCT z wersją 0.8.2 zaimportowano 21 węzłów. Po ręcznym ustawieniu sieci na ESP32-C6 i trasy IPv6 kontroler odczytał stan żarówki KAJPLATS bez ponownego parowania. Nowy przebieg bez ręcznego kopiowania sieci sprawdzono z atrapami i w Chromium.

    W próbie z 2026-12-19 odizolowany `matterjs-server` przyjął testowy kontroler z kopii bez danych SUPLA. Po imporcie samej sieci i sparowań jego API zwróciło 18 węzłów. Panel sprawdzono w Chromium, a skrypty hosta z atrapą Dockera. Powrót wszystkich urządzeń z rzeczywistej kopii ESP pozostaje [do sprawdzenia](#co-musi-potwierdzić-pierwsza-próba).

## Zanim zaczniesz

- **Świeża instalacja** wersji Linux ([Instalacja](../pierwsze-kroki/instalacja.md)) z radiem Thread - donglem USB albo [pudełkiem radiowym](../pierwsze-kroki/pudelko-radiowe.md). Od wersji 0.8.3 pudełko można wybrać także po imporcie. Bez kanałów i bez sparowanych urządzeń: import odmawia, gdy w `config/devices.yaml` są kanały albo kontroler Matter ma urządzenia.
- **Aktualna kopia z bramki ESP** - zrobiona tuż przed przeniesieniem, w panelu bramki (kopia zapasowa, pobranie pliku). Plik zawiera wszystkie sekrety bramki - przenoś go bezpiecznie i usuń, gdy nie będzie potrzebny.
- **Przed importem odłącz bramkę ESP i pozostaw ją wyłączoną.** W obu trybach obie bramki miałyby tę samą tożsamość kontrolera Matter. Przy pełnej migracji używałyby również tej samej tożsamości SUPLA.
- **Wersja kopii ESP.** Pełna migracja obsługuje firmware do 0.1.38. Od 0.1.39 ESP zapisuje także numery kanałów usuniętych z SUPLA. Od wersji Linux 0.8.1 dla kopii 0.1.39 i 0.1.40 wybierz **Tylko sieć Thread i sparowane urządzenia Matter**. Ten tryb nie przenosi kanałów SUPLA.

Import można zrobić z panelu WWW albo poleceniem na hoście. Obie drogi kończą się tym samym skryptem `host/import-esp.sh`.

## Z panelu WWW

!!! note "Domyślnie wyłączone"
    W kreatorze instalacji włącz import .m2s, odtwarzanie i stan początkowy z panelu. Możesz też włączyć te funkcje po instalacji przez dopisanie `M2S_HOST_MAINTENANCE=1` do `.env` i `sudo ./host/install-backup-timer.sh --refresh` ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone)). Wymaga hasła panelu. Bez tego sekcja pokazuje, jak to włączyć, i polecenie do uruchomienia na hoście.

Na świeżej instalacji otwórz „Ustawienia” → „System” i znajdź sekcję „Import z bramki ESP”. Panel ukrywa formularz po rozpoznaniu sparowanych urządzeń Matter lub skonfigurowanej sieci Zigbee. Postęp trwającego importu pozostaje widoczny.

1. Sekcja pokazuje warunki: hasło panelu, włączone zlecenia dla hosta, brak kanałów i urządzeń w `config/devices.yaml`, kontroler Matter działa i nie ma sparowanych urządzeń.
2. W polu **„Zakres importu”** wybierz tryb, potem kliknij „Wybierz plik kopii (.m2s)…” (maksymalnie 256 kB). Gdy drugi tryb jest niedostępny, zaktualizuj także skrypty hosta i wykonaj `sudo ./host/install-backup-timer.sh --refresh`.
3. Sprawdź podgląd. Przy imporcie samej sieci i sparowań zobaczysz wersję firmware, kanał Thread i liczbę urządzeń Matter. Pełny import pokazuje też dane o kanałach i konfiguracji SUPLA. Aby zmienić zakres, anuluj podgląd i wyślij plik ponownie.
4. Zaznacz „Bramka ESP jest odłączona od zasilania i nie będzie już włączana”. Tylko przy pełnej migracji możesz przenieść dane Wi-Fi, jeśli są w kopii. Wybierz „Importuj…” i potwierdź zakres.
5. Host wykona kopię dotychczasowego stanu i na kilka minut zatrzyma usługi. Po ich uruchomieniu sprawdź wynik w sekcji „Przywracanie i reset” oraz liczbę przejętych urządzeń. Zapisz polecenie wycofania.
6. Od wersji 0.8.3, jeśli wynik prosi o wybór radia, otwórz **Radia**. Przejmij pudełko Thread, jeśli jeszcze nie należy do bramki. Rozwiń **Wgraj sieć Thread z kopii ESP**, sprawdź nazwę i kanał sieci, wybierz **Wykonaj** i potwierdź. Zastąpienie innej sieci wymaga dodatkowego potwierdzenia. Po dołączeniu sprawdź sekcję **Trasa do sieci Thread**. Nie musisz kopiować klucza sieci ani ponawiać importu.
7. Otwórz **Kanały → Urządzenia bez kanału**. Sprawdź liczbę urządzeń online i wypróbuj [sterowanie lokalne](kanaly.md). Poczekaj na odczyt funkcji urządzeń, zanim zdecydujesz, które dodać do SUPLA.

Po aktualizacji instalacji z wcześniejszym importem ESP i bez przypisanego radia bramka może zaoferować zapisaną sieć w zakładce **Radia**. Wymaga to zachowanych danych importu i zgodności z aktualnym kontrolerem. Jeśli radio już działa, pozostaw jego ustawienia bez zmian.

![Podgląd importu samej sieci Thread i urządzeń Matter na przykładowych danych](../img/panel-import-esp.png)

Plik zawiera wszystkie sekrety bramki ESP. Bramka trzyma go tylko na czas importu: host usuwa go przy każdym zleceniu (także nieudanym), panel - po anulowaniu („Anuluj i usuń plik”), po 30 minutach bez potwierdzenia i przy restarcie łącznika. Nie trafia do kopii zapasowych ani do raportów strony `/dev`.

Różnice wobec konsoli: z panelu nie ma `--force-empty-check` (gdy kontroler Matter nie odpowiada, import odmawia) ani `--rollback`. Po odrzuceniu urządzenia przez serwer SUPLA panel pokazuje polecenie wycofania do uruchomienia na hoście.

## Z konsoli

Skopiuj plik na serwer (np. `scp kopia.m2s <użytkownik>@<adres-serwera>:`), potem wybierz jeden wariant w katalogu projektu.

**Tylko sieć Thread i sparowane urządzenia Matter**

```bash
sudo ./host/import-esp.sh --network-only --dry-run ~/kopia.m2s
sudo ./host/import-esp.sh --network-only ~/kopia.m2s
```

**Pełna migracja**

```bash
sudo ./host/import-esp.sh --dry-run ~/kopia.m2s     # tylko sprawdzenie i podsumowanie
sudo ./host/import-esp.sh ~/kopia.m2s               # import
```

Próba (`--dry-run`) niczego nie zmienia: sprawdza plik (sygnatura, suma SHA-256, wersja firmware) i pokazuje liczbę urządzeń oraz kanał Thread. Pełna migracja pokazuje też listę kanałów z numerami i typami, liczbę węzłów Matter, nazwę i kanał sieci Thread, konto SUPLA (e-mail częściowo ukryty) i uwagi. Klucze, GUID, AUTHKEY, klucz sieci Thread i hasła nie są wypisywane nigdy.

Właściwy import po kolei:

1. ta sama próba co wyżej - błąd kończy skrypt bez zmian,
2. sprawdzenie instalacji: brak kanałów i urządzeń; pytanie, czy bramka ESP jest wyłączona,
3. pełna kopia zapasowa (`host/backup.sh`) do `backups-update/` i zatrzymanie usług,
4. dotychczasowe `data/matter`, przy pełnej migracji także `data/supla` i pliki z `config/`, które import zastępuje, trafiają do katalogu `pre-import-RRRRMMDD-GGMMSS/`,
5. import w kontenerze łącznika (`m2s-bridge import-esp`) - wszystko albo nic,
6. `MATTER_VENDOR_ID` i `MATTER_FABRIC_ID` kontrolera z kopii w `.env` (przed pierwszym startem kontrolera),
7. sieć Thread z kopii: na donglu przez `ot-ctl dataset set active`, na przypisanym pudełku przez `m2s-bridge radio-dataset --set --if-empty` (od wersji 0.8.3). Gdy brakuje radia, nie odpowiada ono lub ma inną sieć, bramka zapisuje sieć do wyboru w panelu. Plik `config/esp-thread.txt` zawiera klucz sieci, ma prawa 0600 i jest usuwany po udanym wgraniu w panelu,
8. start kontrolera Matter i łącznika; skrypt sprawdza w dzienniku kontrolera, że przejął kontroler z kopii, i liczy węzły,
9. przy imporcie samej sieci i urządzeń usługa SUPLA czeka na konfigurację kanałów. Przy pełnej migracji następuje kontrola konfiguracji SUPLA i dopiero na końcu start `supla`; skrypt czeka do 90 s na „Registered and ready”.

Import (poza `--dry-run`) i `--rollback` biorą wspólną blokadę hosta `logs/host.lock`: w trakcie kopii zapasowej, odtworzenia albo aktualizacji odmawiają.

Na końcu raport: ile węzłów przeniesiono i ile już odpowiada (urządzenia na baterii zgłaszają się później), wynik rejestracji w SUPLA przy pełnej migracji, gdzie leżą podsumowanie (`data/esp-import/summary.txt`), stan sprzed importu i kopia.

Opcje:

| Opcja | Znaczenie |
| --- | --- |
| `--dry-run` | tylko sprawdzenie i podsumowanie |
| `--yes` | bez pytań (także o wyłączenie bramki ESP); z panelu ustawiane zawsze - pytanie zastępuje pole wyboru w panelu |
| `--network-only` | tylko Thread i sparowania Matter, bez kanałów i danych SUPLA z ESP. Wymaga braku `config/supla/supla-device.yaml`. Nie łącz z `--with-wifi`. |
| `--with-wifi` | sieć Wi-Fi bramki ESP zapisana jako sieć dla [urządzeń Matter na Wi-Fi](../pierwsze-kroki/parowanie.md#urządzenia-matter-na-wi-fi) (`config/wifi.json`); bez tej opcji dane Wi-Fi są pomijane |
| `--force-empty-check` | przyjmij niepusty `data/matter`, gdy kontroler nie odpowiada i nie da się sprawdzić, że nie ma w nim urządzeń; kanały w `config/devices.yaml` blokują import zawsze, a dotychczasowe dane i tak trafiają do kopii i do `pre-import-*` |
| `--rollback <katalog>` | wycofanie importu (niżej) |

## Co jest przenoszone

Tabela opisuje **pełną migrację**. Przy `--network-only` z kopii przechodzą tylko kontroler Matter, węzły i sieć Thread. Skrypt zapisuje też ustawienia kontrolera w `.env` i pustą listę kanałów z `auto_add: false`.

| Z bramki ESP | W wersji Linux |
| --- | --- |
| GUID, AUTHKEY, serwer i e-mail SUPLA | `data/supla/guid_auth.yaml`, `config/supla/account.json` - to samo urządzenie w SUPLA Cloud |
| kanały w kolejności rejestru (numer kanału = pozycja) | `config/devices.yaml` z tymi samymi numerami i typami kanałów SUPLA; `config/supla/channels.lock.json` |
| kanały odłączone i usunięte kanały wirtualne | wpisy `detached: true` (kanał zostaje, offline) |
| nazwy kanałów | nazwy w panelu (do SUPLA trafiają tylko przy pierwszej rejestracji, więc w Cloud nic się nie zmienia); licznik dostaje nazwę od swojego gniazdka, jak zawsze w wersji Linux |
| grupy świateł | grupy łącznika (`light_group`, `light_rgb_group`) z tymi samymi członkami |
| żarówki bez kanału | lista `no_channel` |
| kontroler Matter (klucze CA, certyfikaty, fabric) | `data/matter/chip.json` - `matterjs-server` przejmuje go przy pierwszym starcie (ta sama ścieżka co migracja z `python-matter-server`) |
| lista węzłów (kanały, członkowie grup, żarówki i urządzenia bez kanału, piloty) z opisem z bramki | `data/matter/<skrócony identyfikator fabric>.json`; resztę atrybutów kontroler odczyta sam po połączeniu |
| sieć Thread | `data/otbr/dataset-active.txt` i radio Thread bramki |
| stany kanałów wirtualnych | `config/virtual-state.json` (żarówka RGB świecąca bielą i kolorem naraz wraca jako biel) |
| kalibracja rolet na dwóch przekaźnikach | `data/supla/m2s_relay_cover_<nr>.txt` |
| odciski certyfikatów urządzeń | `config/fingerprints.json` (rozpoznanie urządzenia po ponownym parowaniu) |
| piloty i przypisania gestów | `config/remotes.json` |
| reguły czujników i progowe z oknami godzinowymi | `config/rules.json` |
| powiadomienia: konto Pushover, zdarzenia, reguły | `config/pushover.json` (0600), `config/notify.json` |

**Nie jest przenoszone:** hasło panelu bramki ESP (panel Linux ma własne, z `.env`), ustawienia radia i kalibracja PHY, liczniki, dzienniki restartów, ustawienia kanałów z SUPLA Cloud (serwer przyśle je sam), dane Wi-Fi (chyba że `--with-wifi`), węzeł dostawcy aktualizacji modułu radiowego ESP (zostaje sparowany z siecią, ale nikt się z nim nie łączy), węzły kanałów odłączonych, powiadomienie o restarcie po awarii (nie ma odpowiednika).

**Zmienia się:** automatyczne dopisywanie kanałów jest wyłączone (`auto_add: false` w `config/devices.yaml`) - po imporcie kontroler odczyta pełne opisy urządzeń i mógłby założyć trwałe kanały dla funkcji, których bramka ESP nie używała. Urządzenia bez kanału dodaje się przyciskiem „Dodaj kanał” ([Kanały](kanaly.md)); automat można włączyć z powrotem, gdy lista „bez kanału” jest sprawdzona.

Pełny import odmawia (i niczego nie zapisuje), gdy plik jest uszkodzony albo z nowszego firmware, brakuje GUID/AUTHKEY, konta SUPLA, kontrolera Matter albo datasetu Thread, gdy kanał ma rodzaj nieznany wersji Linux, gdy grupa nie pasuje do kanału, gdy kanałów wirtualnych jest więcej niż 16, gdy reguła ma nieznaną akcję albo gdy wersja Linux zarejestrowałaby inny typ kanału SUPLA niż bramka ESP. Reguły odwołujące się do nieistniejących kanałów albo pilotów są pomijane z uwagą (w bramce ESP też nie działały).

!!! warning "`MATTER_VENDOR_ID` i `MATTER_FABRIC_ID` w `.env` muszą zostać"
    Kontroler przejęty z bramki ESP ma inny numer producenta niż domyślny. Bez tych dwóch linii w `.env` `matterjs-server` nie znajdzie swojego kontrolera i założy nowy, pusty - urządzenia przestaną odpowiadać. Pliki `data/matter/chip.json` i `data/matter/<numer>.json` też zostają (kontroler czyta je przy każdym starcie i dopisuje do drugiego zmiany listy węzłów). Wszystko to jest w zwykłej [kopii zapasowej](kopia-zapasowa.md).

## Gdy coś pójdzie nie tak

- **Błąd przed zmianami** (próba, sprawdzenie instalacji): nic nie zostało zmienione.
- **„Nie można odczytać /import/kopia.m2s” i „No such file or directory” w wersji 0.8.2.** Usługa panelu zapisuje plik w prywatnym katalogu tymczasowym, którego Docker nie widzi. Od wersji 0.8.3 importer korzysta z osobnego katalogu w katalogu projektu i usuwa go po próbie. Po aktualizacji wyślij plik ponownie. Nie trzeba zmieniać uprawnień pliku ani wyłączać izolacji usługi.
- **Błąd w trakcie importu** (kontroler nie przejął danych, brak datasetu, błąd konfiguracji SUPLA): skrypt sam przywraca stan sprzed importu z `pre-import-*`, przełącza dongle z powrotem na poprzednią sieć Thread i uruchamia usługi.
- **„Channel conflict” albo odrzucenie przez serwer SUPLA:** skrypt od razu zatrzymuje `supla` (żeby nie próbowało w kółko) i wypisuje polecenie wycofania. Niczego nie usuwaj w SUPLA Cloud - urządzenie z bramki ESP jest nietknięte.

Przy imporcie samej sieci i sparowań sprawdź wynik **przed dodaniem kanałów**. Wycofanie przywraca kontroler i konfigurację urządzeń sprzed importu, pozostawiając lokalne dane SUPLA bez zmian. Nie cofnie zmian dokonanych później w Cloud.

Wycofanie na hoście:

```bash
sudo ./host/import-esp.sh --rollback pre-import-RRRRMMDD-GGMMSS
```

Stan po imporcie trafia do `failed-import-*/` (zawiera sekrety - usuń po wyjaśnieniu problemu), wraca stan sprzed importu i `.env`, dongle wraca do sieci Thread sprzed importu (przy pudełku radiowym trzeba to zrobić w panelu, zakładka „Sieć” → „Radia”). Po wycofaniu bramka Linux nie używa już tożsamości bramki ESP - bramkę ESP można włączyć z powrotem. Ostateczna droga powrotu to pełna kopia z `backups-update/` i `host/restore.sh` ([Kopia zapasowa](kopia-zapasowa.md#odtworzenie-na-innym-urządzeniu)).

Jeśli kontroler Matter wystartował choć raz bez `MATTER_VENDOR_ID` (np. ręczne `docker compose up` przed końcem importu), założył już własny kontroler i przejęcie z kopii nie nastąpi („Storage already holds a controller CA other than the legacy one” w `docker logs matter-server`). Wtedy: wycofanie i import od nowa.

## Co musi potwierdzić pierwsza próba

Etap 0 planu ([plan prac](../dla-rozwijajacych/plan-esp-import-zigbee.md#etap-0-próba-wykonalności-importu-przed-etapem-1)) - na bramce testowej ESP i maszynie innej niż domowa:

1. **Kontroler Matter:** czy `matterjs-server` przejmuje prawdziwy kontroler bramki ESP (w dzienniku „Installed the legacy CA”, „Added legacy fabric”, „Injecting node”), czy węzły wracają przez mDNS (`m2s-bridge nodes`: `dostępny=tak`) i przyjmują komendy. Sprawdzone tylko na wygenerowanym kontrolerze: przejęcie i lista węzłów działają, połączenie z prawdziwym urządzeniem nie było możliwe.
2. **Sieć Thread:** czy `ot-ctl dataset set active` z datasetem z kopii daje tę samą sieć (`leader`), a urządzenia do niej wracają, i to samo z pudełkiem radiowym.
3. **SUPLA:** czy serwer przyjmuje `supla-device` dla Linuksa z GUID i AUTHKEY bramki ESP i tymi samymi kanałami bez „Channel conflict”. Typy kanałów są dobrane według klas bazowych w źródłach obu wersji. Serwer przy rejestracji porównuje tylko numer i typ każdego kanału oraz liczbę kanałów; listy funkcji i flagi dopisuje do zapamiętanych, a nazwę i wersję oprogramowania nadpisuje (sprawdzone w źródłach `supla-core` i `supla-cloud`, nie na serwerze).
4. **Szczegóły:** zachowanie rolet z przeniesioną kalibracją, rozpoznanie urządzeń po przeniesionych odciskach certyfikatów, piloty, reguły i powiadomienia po przeniesieniu.

Wynik próby trafi do tej strony i do planu prac.
