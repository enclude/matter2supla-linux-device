# Przeniesienie z bramki ESP

Kopię zapasową z [bramki ESP](https://enclude.github.io/matter2supla-esp/) (plik `.m2s` z jej panelu) można wczytać do świeżej instalacji wersji Linux. Po imporcie bramka Linux jest **tym samym urządzeniem SUPLA** (ten sam GUID i AUTHKEY, te same numery i typy kanałów - historia, nazwy, sceny i harmonogramy w SUPLA Cloud zostają) i **tym samym kontrolerem Matter** w tej samej sieci Thread, więc urządzeń nie paruje się od nowa.

Na telefonie wybierz [„Menu”](panel.md#zakładki) → „Ustawienia”.

!!! danger "Stan: nigdy nie uruchomione z prawdziwą kopią ani na sprzęcie"
    Import jest napisany i sprawdzony wyłącznie na **syntetycznych** kopiach: testy jednostkowe (wszystkie 19 rodzajów kanałów, grupy, piloty, reguły, powiadomienia, uszkodzone pliki), przejęcie wygenerowanego kontrolera przez prawdziwy obraz `matterjs-server` 1.6.1 w wyrzucanym kontenerze (bez radia i bez urządzeń) oraz przebieg `host/import-esp.sh` z atrapą Dockera. Import z panelu (2026-12-19) jest sprawdzony tak samo: testami łącznika, przeglądarką z atrapą hosta i przebiegiem `host/maintenance.sh` z atrapą Dockera - na prawdziwym hoście nie był uruchamiany. Nikt jeszcze nie przeniósł w ten sposób prawdziwej bramki - pierwsza próba to [etap 0](#co-musi-potwierdzić-pierwsza-próba). Zrób ją na bramce testowej, nie na domowej.

## Zanim zaczniesz

- **Świeża instalacja** wersji Linux ([Instalacja](../pierwsze-kroki/instalacja.md)) z gotowym radiem Thread - donglem USB albo [pudełkiem radiowym](../pierwsze-kroki/pudelko-radiowe.md). Bez kanałów i bez sparowanych urządzeń: import odmawia, gdy w `config/devices.yaml` są kanały albo kontroler Matter ma urządzenia.
- **Aktualna kopia z bramki ESP** - zrobiona tuż przed przeniesieniem, w panelu bramki (kopia zapasowa, pobranie pliku). Plik zawiera wszystkie sekrety bramki - przenoś go bezpiecznie i usuń, gdy nie będzie potrzebny.
- **Bramka ESP wyłączona na stałe** - odłączona od zasilania przed importem i już niewłączana. Dwie bramki z tą samą tożsamością SUPLA, tym samym kontrolerem Matter i tą samą siecią Thread przeszkadzałyby sobie nawzajem (SUPLA rozłącza poprzednie połączenie, urządzenia Matter rozmawiałyby z dwoma kontrolerami naraz).
- Wersja bramki ESP nie nowsza niż ta, którą zna importer (stała `KNOWN_FIRMWARE`, dziś 0.1.38). Kopię z nowszego firmware import odrzuca - wtedy najpierw aktualizacja bramki Linux.

Import można zrobić z panelu WWW albo poleceniem na hoście. Obie drogi kończą się tym samym skryptem `host/import-esp.sh`.

## Z panelu WWW

!!! note "Domyślnie wyłączone"
    Import z panelu działa przez te same zlecenia dla hosta co odtworzenie kopii: dopiero po dopisaniu `M2S_HOST_MAINTENANCE=1` do `.env` i `sudo ./host/install-backup-timer.sh --refresh` ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone)). Wymaga hasła panelu. Bez tego sekcja pokazuje, jak to włączyć, i polecenie do uruchomienia na hoście.

W zakładce „Ustawienia” → „System”, sekcja „Import z bramki ESP”:

1. Sekcja pokazuje warunki: hasło panelu, włączone zlecenia dla hosta, brak kanałów i urządzeń w `config/devices.yaml`, kontroler Matter działa i nie ma sparowanych urządzeń.
2. „Wybierz plik kopii (.m2s)…” wysyła plik do bramki (najwyżej 256 kB). Łącznik sprawdza go tymi samymi funkcjami co próba z konsoli (sygnatura, suma SHA-256, wersja firmware, rodzaje kanałów, tożsamość SUPLA, kontroler Matter, dataset Thread). Plik odrzucony - lista powodów i plik od razu usunięty.
3. Poprawny plik czeka na potwierdzenie (najwyżej 30 minut). Podgląd pokazuje wersję firmware, liczbę kanałów według rodzaju, kanały odłączone, liczbę urządzeń Matter, grup, pilotów, reguł i powiadomień, serwer SUPLA i e-mail częściowo ukryte, kanał sieci Thread i uwagi importera. GUID, AUTHKEY, klucze i hasła nie są pokazywane.
4. Zaznacz „Bramka ESP jest odłączona od zasilania i nie będzie już włączana” (bez tego przycisk „Importuj…” jest nieaktywny); jeśli kopia ma dane Wi-Fi, można zaznaczyć ich przeniesienie (`--with-wifi`). Potem „Importuj…” i potwierdzenie.
5. Panel zapisuje zlecenie dla hosta, a host uruchamia `sudo ./host/import-esp.sh --yes` na kopii pliku (przebieg niżej). Panel pokazuje etapy, dopóki łącznik działa; usługi stoją przez kilka minut. Po powrocie panel pokazuje wynik: liczbę przeniesionych węzłów, wynik rejestracji w SUPLA i polecenie wycofania - albo przyczynę błędu i informację, czy stan sprzed importu został przywrócony.

Plik zawiera wszystkie sekrety bramki ESP. Bramka trzyma go tylko na czas importu: host usuwa go przy każdym zleceniu (także nieudanym), panel - po anulowaniu („Anuluj i usuń plik”), po 30 minutach bez potwierdzenia i przy restarcie łącznika. Nie trafia do kopii zapasowych ani do raportów strony `/dev`.

Różnice wobec konsoli: z panelu nie ma `--force-empty-check` (gdy kontroler Matter nie odpowiada, import odmawia) ani `--rollback`. Po odrzuceniu urządzenia przez serwer SUPLA panel pokazuje polecenie wycofania do uruchomienia na hoście.

## Z konsoli

Skopiuj plik na serwer (np. `scp kopia.m2s <użytkownik>@<adres-serwera>:`), potem w katalogu projektu:

```bash
sudo ./host/import-esp.sh --dry-run ~/kopia.m2s     # tylko sprawdzenie i podsumowanie
sudo ./host/import-esp.sh ~/kopia.m2s               # import
```

Próba (`--dry-run`) niczego nie zmienia: sprawdza plik (sygnatura, suma SHA-256, wersja firmware) i pokazuje, co powstanie - listę kanałów z numerami i typami, liczbę węzłów Matter, nazwę i kanał sieci Thread, konto SUPLA (e-mail częściowo ukryty) i uwagi. Klucze, GUID, AUTHKEY, klucz sieci Thread i hasła nie są wypisywane nigdy.

Właściwy import po kolei:

1. ta sama próba co wyżej - błąd kończy skrypt bez zmian,
2. sprawdzenie instalacji: brak kanałów i urządzeń; pytanie, czy bramka ESP jest wyłączona,
3. pełna kopia zapasowa (`host/backup.sh`) do `backups-update/` i zatrzymanie usług,
4. dotychczasowe `data/matter`, `data/supla` i pliki z `config/`, które import zastępuje, trafiają do katalogu `pre-import-RRRRMMDD-GGMMSS/`,
5. import w kontenerze łącznika (`m2s-bridge import-esp`) - wszystko albo nic,
6. `MATTER_VENDOR_ID` i `MATTER_FABRIC_ID` kontrolera z kopii w `.env` (przed pierwszym startem kontrolera),
7. sieć Thread z kopii: na donglu przez `ot-ctl dataset set active`, na pudełku przez `m2s-bridge radio-dataset --set`,
8. start kontrolera Matter i łącznika; skrypt sprawdza w dzienniku kontrolera, że przejął kontroler z kopii, i liczy węzły,
9. kontrola konfiguracji SUPLA i dopiero na końcu start `supla`; skrypt czeka do 90 s na „Registered and ready”.

Import (poza `--dry-run`) i `--rollback` biorą wspólną blokadę hosta `logs/host.lock`: w trakcie kopii zapasowej, odtworzenia albo aktualizacji odmawiają.

Na końcu raport: ile węzłów przeniesiono i ile już odpowiada (urządzenia na baterii zgłaszają się później), wynik rejestracji w SUPLA, gdzie leżą podsumowanie (`data/esp-import/summary.txt`), stan sprzed importu i kopia.

Opcje:

| Opcja | Znaczenie |
| --- | --- |
| `--dry-run` | tylko sprawdzenie i podsumowanie |
| `--yes` | bez pytań (także o wyłączenie bramki ESP); z panelu ustawiane zawsze - pytanie zastępuje pole wyboru w panelu |
| `--with-wifi` | sieć Wi-Fi bramki ESP zapisana jako sieć dla [urządzeń Matter na Wi-Fi](../pierwsze-kroki/parowanie.md#urządzenia-matter-na-wi-fi) (`config/wifi.json`); bez tej opcji dane Wi-Fi są pomijane |
| `--force-empty-check` | przyjmij niepusty `data/matter`, gdy kontroler nie odpowiada i nie da się sprawdzić, że nie ma w nim urządzeń; kanały w `config/devices.yaml` blokują import zawsze, a dotychczasowe dane i tak trafiają do kopii i do `pre-import-*` |
| `--rollback <katalog>` | wycofanie importu (niżej) |

## Co jest przenoszone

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

Import odmawia (i niczego nie zapisuje), gdy plik jest uszkodzony albo z nowszego firmware, brakuje GUID/AUTHKEY, konta SUPLA, kontrolera Matter albo datasetu Thread, gdy kanał ma rodzaj nieznany wersji Linux, gdy grupa nie pasuje do kanału, gdy kanałów wirtualnych jest więcej niż 16, gdy reguła ma nieznaną akcję albo gdy wersja Linux zarejestrowałaby inny typ kanału SUPLA niż bramka ESP. Reguły odwołujące się do nieistniejących kanałów albo pilotów są pomijane z uwagą (w bramce ESP też nie działały).

!!! warning "`MATTER_VENDOR_ID` i `MATTER_FABRIC_ID` w `.env` muszą zostać"
    Kontroler przejęty z bramki ESP ma inny numer producenta niż domyślny. Bez tych dwóch linii w `.env` `matterjs-server` nie znajdzie swojego kontrolera i założy nowy, pusty - urządzenia przestaną odpowiadać. Pliki `data/matter/chip.json` i `data/matter/<numer>.json` też zostają (kontroler czyta je przy każdym starcie i dopisuje do drugiego zmiany listy węzłów). Wszystko to jest w zwykłej [kopii zapasowej](kopia-zapasowa.md).

## Gdy coś pójdzie nie tak

- **Błąd przed zmianami** (próba, sprawdzenie instalacji): nic nie zostało zmienione.
- **Błąd w trakcie importu** (kontroler nie przejął danych, brak datasetu, błąd konfiguracji SUPLA): skrypt sam przywraca stan sprzed importu z `pre-import-*`, przełącza dongle z powrotem na poprzednią sieć Thread i uruchamia usługi.
- **„Channel conflict” albo odrzucenie przez serwer SUPLA:** skrypt od razu zatrzymuje `supla` (żeby nie próbowało w kółko) i wypisuje polecenie wycofania. Niczego nie usuwaj w SUPLA Cloud - urządzenie z bramki ESP jest nietknięte.

Wycofanie (także później, ręcznie):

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
