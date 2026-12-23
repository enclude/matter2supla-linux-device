# Kopia zapasowa

Stanu instalacji nie da się odtworzyć z repozytorium. Utrata katalogu `data/` oznacza ponowne parowanie wszystkich urządzeń, nową sieć Thread i nowe urządzenie w SUPLA Cloud (bez historii starego). Kopia zapasowa pozwala po awarii albo wymianie hosta odtworzyć bramkę bez ponownego parowania.

Na telefonie wybierz [„Menu”](panel.md#zakładki) → „Ustawienia”.

**Stan sprawdzenia:** na Raspberry Pi sprawdzone są tworzenie kopii, harmonogram, pobieranie z panelu i rozpakowanie kopii z porównaniem zawartości. **Pełne odtworzenie na drugim urządzeniu nie było wykonywane.** Odtworzenie i stan początkowy z panelu, nowe opcje `restore.sh`, `factory-reset.sh` i ochrona tożsamości SUPLA (2026-12-17) są sprawdzone testami skryptów w katalogu tymczasowym z atrapą `docker` oraz próbą kontenera `supla` z lokalnym brokerem MQTT - **na prawdziwym hoście jeszcze nie były uruchamiane**.

## Co zawiera kopia

Plik `backups/m2s-backup-RRRRMMDD-GGMMSS.tar.gz`:

| Ścieżka | Zawartość |
| --- | --- |
| `data/matter` | tożsamość kontrolera Matter i parowania |
| `data/otbr` | ustawienia sieci Thread oraz `dataset-active.txt` - dataset zapisany czytelnie, żeby sieć dało się odtworzyć także na innym donglu albo na pudełku radiowym; przy pudełku radiowym (bez `otbr`) dataset odczytuje z pudełka łącznik (`m2s-bridge radio-dataset`) |
| `data/supla` | GUID i AuthKey urządzenia SUPLA oraz lokalnie zapisane harmonogramy tygodniowe termostatów Midea |
| `data/bridge` | historia liczników energii (`energy.db`, [Wykresy energii](energia.md)); gdy łącznik działa, kopia bazy powstaje przez niego (`energy-backup`), bez zatrzymywania |
| `data/zigbee` | sieć Zigbee, jeśli używana: `zigbee.db` (sieć, urządzenia, grupy; przy radiu ESP z Ziggurat to jedyne miejsce zapisu sieci) i `coordinator_backup.json`; gdy łącznik działa, kopia bazy powstaje przez niego (`zigbee-backup`) ([Zigbee](zigbee.md#kopia-zapasowa)) |
| `config/` | `devices.yaml` (mapowanie kanałów), `supla/` (konto, wygenerowana konfiguracja, `channels.lock.json`), `wifi.json` (nazwa i hasło sieci Wi-Fi dla urządzeń Matter na Wi-Fi, jeśli zapisane), `midea.json` (ustawienia integracji, adresy klimatyzatorów i dane dostępu LAN), `dtsu.json` (ustawienia odczytu licznika DTSU), `virtual-state.json` (stan kanałów wirtualnych), `fingerprints.json` (odciski certyfikatów urządzeń do rozpoznania po ponownym parowaniu), `paired.json` (daty sparowania urządzeń Zigbee), `pairing-codes.json` (zapisane kody parowania urządzeń Matter, prawa 0600 - [Zapisane kody parowania](../pierwsze-kroki/parowanie.md#zapisane-kody-parowania)), `radios.json` (przejęte pudełka radiowe i ich tokeny - bez nich odzyskanie pudełka wymaga dostępu do jego konsoli), `remotes.json` (piloty i przypisania gestów), `rules.json` (reguły czujników i progowe), `notify.json` (ustawienia i reguły powiadomień), `pushover.json` (klucze Pushover, prawa 0600) |
| `.env` | ustawienia, w tym hasło panelu |

Po imporcie z ESP skrypt może wypisać ostrzeżenie „pomijam data/esp-import”. Jeśli są tam tylko `import.env` i `summary.txt`, chodzi o pliki pomocnicze zakończonego importu. Parowania i aktywna sieć Thread trafiają do kopii z `data/matter` i `data/otbr`. Ostrzeżenia o pominięciu tych katalogów wymagają sprawdzenia przed odtworzeniem.

Kod projektu i konfiguracja brokera w `mosquitto/` nie są kopiowane - pochodzą z repozytorium.

Kopia z bramki ESP (plik `.m2s`) to inny format - przenosi się ją osobno, z panelu (sekcja „Import z bramki ESP”) albo skryptem `host/import-esp.sh`: [Przeniesienie z bramki ESP](import-z-esp.md).

!!! warning "Kopia zawiera wszystkie sekrety instalacji"
    Kto ją ma, może przejąć kontrolę nad urządzeniami Matter i podszyć się pod urządzenie SUPLA. Przechowuj ją poza tym urządzeniem, w miejscu z ograniczonym dostępem.

## Kopia na żądanie

```bash
sudo ./host/backup.sh
```

Na czas pakowania skrypt zatrzymuje `matter-server` i `supla` (od kilku do kilkunastu sekund), żeby pliki były spójne; border router pracuje bez przerwy. Potem usługi startują ponownie, a skrypt sprawdza, czy archiwum da się odczytać, i usuwa najstarsze kopie ponad limit.

Zmienne środowiskowe:

| Zmienna | Domyślnie | Znaczenie |
| --- | --- | --- |
| `M2S_BACKUP_DIR` | `./backups` | katalog docelowy |
| `M2S_BACKUP_KEEP` | `14` | ile najnowszych kopii zostawić |

Tych samych zmiennych używa `host/update.sh`, który przed aktualizacją zapisuje kopię do osobnego katalogu `backups-update/` ([Aktualizacje](aktualizacje.md)) - rotacja codziennych kopii jej nie obejmuje.

Przy donglu dataset pochodzi z działającego `otbr`, a przy pudełku radiowym - z jego API przez łącznik. Gdy żadna z tych dróg nie odpowiada, skrypt wypisze ostrzeżenie o braku odczytu datasetu; przed przeniesieniem bramki upewnij się, że kopia zawiera aktualny `dataset-active.txt`.

### Kopia ręczna z panelu

W panelu, w zakładce „Ustawienia” → „System”, przycisk „Zrób kopię teraz” zleca kopię bez logowania się na host - np. tuż przed parowaniem kilku urządzeń albo zmianą konta. Kopie ręczne są tymczasowe i nie mieszają się z kopiami z harmonogramu:

- mają nazwy `m2s-manual-…` i leżą w tym samym katalogu;
- zostają najwyżej trzy - czwarta zastępuje najstarszą (`M2S_MANUAL_KEEP`);
- każda usuwa się sama po 3 dniach od utworzenia (`M2S_MANUAL_DAYS`; sprawdza to co godzinę timer `m2s-backup-prune.timer`);
- można ją zlecić najwyżej raz na 10 minut, także po nieudanej próbie - pilnuje tego panel i niezależnie host (`M2S_MANUAL_GAP_MIN`, plik `logs/backup-manual.last`).

Każda kopia (ręczna i z harmonogramu) jest po utworzeniu sprawdzana tak samo jak przy odtwarzaniu (niżej, „Kontrola archiwum”); kopia, której nie dałoby się odtworzyć, kończy się błędem i nie trafia do katalogu kopii. Pliki o nazwach, których odtworzenie by nie przyjęło (np. ze znakiem nowego wiersza albo spoza ASCII), są pomijane i liczone: skrypt wypisuje wtedy „KOPIA NIEPEŁNA - pominięto N”, a panel pokazuje przy kopii „kopia niepełna: N pominiętych plików” (lista w `config/backup-status`).

Jak to działa: panel zapisuje plik `config/backup-request`, a jednostka systemd `m2s-backup-manual.path` na hoście uruchamia wtedy `host/backup.sh`. Kontener panelu nie dostaje dostępu do Dockera; w katalogu `data/` zapisuje tylko własny `data/bridge` (historia energii), a `data/matter` ma do odczytu (dziennik kontrolera). Jednostki instaluje `host/install-backup-timer.sh` (robi to też `host/install.sh`); **po aktualizacji ze starszej wersji trzeba uruchomić go raz ręcznie** - bez tego panel po 2 minutach pokaże, że host nie podjął zlecenia. Kopię ręczną można też zrobić z konsoli: `sudo M2S_BACKUP_KIND=manual ./host/backup.sh`.

## Harmonogram

```bash
sudo ./host/install-backup-timer.sh daily 14     # codziennie o 03:30, 14 ostatnich kopii
sudo ./host/install-backup-timer.sh weekly 8     # albo: w niedzielę o 03:30, 8 kopii
```

Skrypt tworzy jednostki systemd `m2s-backup.service` i `m2s-backup.timer` i włącza timer, a także jednostki kopii ręcznej z panelu (`m2s-backup-manual.path`, `m2s-backup-manual.service`, `m2s-backup-prune.timer`) oraz - tylko przy `M2S_HOST_MAINTENANCE=1` w `.env` - zleceń odtworzenia i stanu początkowego z panelu (`m2s-maintenance.path`, `m2s-maintenance.service`; domyślnie wyłączone, [Bezpieczeństwo](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone)). Zapisuje też plik `config/host-units` - po nim panel poznaje, że jednostki są zainstalowane. Kontrola:

```bash
systemctl list-timers m2s-backup.timer
```

Odświeżenie jednostek bez zmiany harmonogramu i liczby kopii (np. po aktualizacji ze starszej wersji):

```bash
sudo ./host/install-backup-timer.sh --refresh    # albo: sudo ./host/post-update.sh
```

Po udanej aktualizacji `host/update.sh` uruchamia `host/post-update.sh` z nowej wersji. Skrypt odświeża jednostki, zachowując harmonogram kopii. Jeśli po aktualizacji starszej instalacji panel prosi o odświeżenie jednostek, wykonaj `sudo ./host/post-update.sh`. Ponowne `sudo ./host/install.sh` też instaluje jednostki z domyślnym harmonogramem kopii.

Kopię możesz wykonać z konsoli także przy wyłączonych kopiach okresowych. Host nadal wykonuje kopię przed każdą [automatyczną aktualizacją bramki](aktualizacje.md#automatyczna-aktualizacja-bramki).

## Wyniesienie kopii poza urządzenie

Kopia leżąca na tej samej karcie SD nie chroni przed jej awarią. Możliwości:

- W **panelu WWW** otwórz „Ustawienia” → „System” → „Kopie zapasowe”. Wybierz „Pobierz” przy jednej z trzech najnowszych kopii lub rozwiń „Starsze kopie”. Korzystaj z HTTPS, bo plik zawiera sekrety.

  ![Panel WWW - kopie zapasowe](../img/panel-kopie.png)
- skopiowanie pliku z katalogu `backups/` własnym sposobem (np. `scp`). Katalog należy do roota, grupa 1000 (łącznik) może go tylko czytać: katalog 0750, kopie 0640. Do kopiowania potrzebny jest `root` albo członkostwo w grupie o gid 1000.

## Odtworzenie z panelu

!!! note "Domyślnie wyłączone"
    Odtwarzanie i stan początkowy z panelu działają dopiero po dopisaniu `M2S_HOST_MAINTENANCE=1` do `.env` i `sudo ./host/install-backup-timer.sh --refresh`. Bez tego panel pokazuje polecenia do uruchomienia na hoście i sposób włączenia ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone)).

    Kopia, odtworzenie, stan początkowy i aktualizacja nie biegną naraz (wspólna blokada `logs/host.lock`): odtworzenie i stan początkowy w trakcie innej pracy odmawiają, a kopia czeka do 30 minut.

W zakładce „Ustawienia” → „System”:

- W sekcji „Kopie zapasowe” kliknij „Odtwórz…” przy wybranej kopii. Jeśli nie ma jej wśród trzech najnowszych, rozwiń „Starsze kopie”. Lista obejmuje kopie z `backups/` oraz z `backups-update/` (sprzed aktualizacji, resetu i odtworzenia).
- sekcja „Przywracanie i reset” → „Odtwórz z pliku kopii…” wysyła plik `m2s-…tar.gz` z komputera (z tej albo innej bramki).

![Panel WWW - odtworzenie i stan początkowy](../img/panel-odtworzenie.png)

Przed odtworzeniem panel wyjaśnia, co zostanie zastąpione, i prosi o wpisanie słowa `ODTWÓRZ`:

![Panel WWW - potwierdzenie odtworzenia](../img/panel-odtworzenie-potwierdzenie.png)

Co się dzieje po potwierdzeniu:

1. Łącznik sprawdza archiwum bez rozpakowania (niżej, „Kontrola archiwum”). Wysyłany plik zapisuje strumieniowo do `config/restore-upload.tar.gz`, z limitem 512 MB (zmienna `M2S_RESTORE_MAX_MB` w środowisku łącznika) i kontrolą wolnego miejsca. Naraz można wysyłać jeden plik.
2. Łącznik zapisuje zlecenie w `config/maintenance-request`, a jednostka `m2s-maintenance.path` uruchamia na hoście `host/maintenance.sh`.
3. Host sprawdza zlecenie, kopiuje archiwum (z prawami łącznika, uid 1000) do własnego katalogu roboczego, do którego łącznik nie ma dostępu, i dalej pracuje wyłącznie na tej kopii: sprawdza ją, robi kopię obecnego stanu do `backups-update/` (`m2s-reset-…`) i odtwarza ją (`restore.sh --force --keep-env --start`). Wysłany plik usuwa z `config/`, a sprawdzoną kopię zapisuje w osobnym katalogu `backups-upload/m2s-upload-….tar.gz` (tylko root; usuwa się sama po 3 dniach, jak kopie ręczne, i zostają najwyżej 2 najnowsze). Panel nie pokazuje tych plików na liście kopii. Zmiana pliku w `config/` albo w katalogu kopii po kontroli nie ma już wpływu na to, co zostanie odtworzone.
4. Panel przez kilka minut jest niedostępny. Po powrocie pokazuje wynik z `config/maintenance-result.json`; pełny dziennik jest w `logs/maintenance.log` (katalog tylko dla roota), a jego koniec - z usuniętymi znakami sterującymi - w `config/maintenance.log`.

Odtworzenie zawsze zostawia plik `.env` tego hosta (interfejs sieci, hasło panelu, profile Compose) i zalogowane sesje. `.env` z kopii trafia do katalogu `pre-restore-…/.env.z-kopii`. Przeniesienie ustawień z kopii jest możliwe tylko z konsoli, opcją `--with-env` (niżej).

Plik wysłany z panelu jest traktowany jako niezaufany: pochodzi z przeglądarki, a łącznik mógł go podmienić. `restore.sh` przyjmuje go tylko z opcją `--untrusted-upload` (ustawia ją `host/maintenance.sh`), a wtedy z `data/otbr` bierze wyłącznie zapisany dataset Thread po sprawdzeniu, że to liczba szesnastkowa.

Panel bez hasła działa tylko do podglądu: nie pozwala pobierać kopii, zlecać kopii, odtwarzać ani przywracać stanu początkowego ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#panel-www)).

Bez zainstalowanych jednostek (także gdy zlecenia są wyłączone) panel pokazuje polecenie do uruchomienia na hoście zamiast przycisków.

### Protokół zleceń

Plik `config/maintenance-request` to wiersze `klucz=wartość`:

| Zlecenie | Klucze |
| --- | --- |
| odtworzenie kopii z listy | `action=restore`, `source=backups` albo `update`, `archive=<nazwa>`, `scope=full` albo `identity` |
| odtworzenie wysłanego pliku | `action=restore`, `source=upload`, `archive=upload`, `scope=full` albo `identity` |
| stan początkowy | `action=factory`, `keep_identity=0` albo `1`, `keep_thread=0` albo `1` |
| import kopii bramki ESP | `action=esp_import`, `with_wifi=0` albo `1`, opcjonalne `network_only=1` tylko przy `with_wifi=0`; plik w `config/esp-import-upload.m2s` ([Przeniesienie z bramki ESP](import-z-esp.md#z-panelu-www)) |

Każde zlecenie ma też `requested=<czas uniksowy>`. `host/maintenance.sh` czyta najwyżej 1 kB i odrzuca zlecenie, gdy:

- wiersz nie pasuje do `klucz=[A-Za-z0-9._-]` albo klucz jest spoza listy,
- nazwa kopii nie pasuje do wzorca `m2s-(backup|manual|reset|upload)-RRRRMMDD-GGMMSS.tar.gz`,
- kopii nie ma w `backups/` albo `backups-update/` (pliki `m2s-upload-…` nie są przyjmowane z listy), nie jest zwykłym plikiem z jednym dowiązaniem albo nie da się jej odczytać z prawami łącznika (uid 1000),
- zlecenie jest starsze niż godzina.

Żadna wartość ze zlecenia nie jest wykonywana jako polecenie ani używana jako ścieżka. Zlecenie jest usuwane przed wykonaniem, więc wykonuje się raz. Wysłana kopia bramki ESP (`config/esp-import-upload.m2s`) jest usuwana przy każdym przebiegu `host/maintenance.sh` - także przy innym zleceniu, po błędzie i po przerwaniu (`--finish`); przy imporcie host czyta ją najpierw (najwyżej 256 kB, z prawami łącznika) do własnego katalogu roboczego.

Skrypty hosta działają jako `root`, a `config/` i katalogi danych łącznika (`data/matter`, `data/supla`, `data/bridge`, `data/zigbee`) może zmieniać łącznik. Dlatego host nigdy nie otwiera w nich plików po nazwie. Każdy odczyt, zapis, usunięcie i pakowanie idzie przez pomocnika `host/lib-safe-io.py` (`python3`). Pomocnik startuje jako root i sam, zanim cokolwiek otworzy, przechodzi na prawa łącznika: nowa sesja bez terminala roota, bez grup, uid i gid 1000, `PR_SET_NO_NEW_PRIVS`, `PR_SET_DUMPABLE=0` (proces łącznika nie podłączy się do niego debuggerem); przy błędzie któregokolwiek kroku odmawia pracy. Każde wywołanie ma limit czasu. Pomocnik:

- przechodzi ścieżkę katalog po katalogu od otwartego katalogu (`openat` z `O_NOFOLLOW`) - dowiązanie w dowolnym miejscu ścieżki kończy się błędem,
- zapisuje do nowego pliku tymczasowego (`O_EXCL`) i podmienia go `rename` w tym samym katalogu,
- czyta tylko zwykłe pliki z jednym dowiązaniem (twarde dowiązanie do cudzego pliku jest odrzucane),
- dane przekazuje rootowi wyłącznie przez potok - proces z prawami łącznika nie dostaje żadnego pliku otwartego przez roota,
- drzewa (usuwanie, pakowanie) przechodzi bez rekurencji, z jednym otwartym katalogiem naraz i z limitami głębokości, liczby plików, rozmiaru i czasu; katalogom łącznika bez praw (np. 000) przywraca prawa właściciela, więc podłożone drzewo nie blokuje kopii ani odtworzenia.

Przy tworzeniu kopii katalogi łącznika pakuje ten sam pomocnik (pomija dowiązania, pliki specjalne i pliki z kilkoma dowiązaniami), a root sprawdza jego archiwum przed dołączeniem. Root sam pakuje tylko `.env` i katalogi, w których pisze wyłącznie on (`data/otbr`). Katalogi `backups/`, `backups-update/` i `backups-upload/` należą do roota; przy przejęciu katalogu host usuwa z niego dowiązania, pliki z kilkoma dowiązaniami i podkatalogi, a każda kopia powstaje w katalogu roboczym roota i jest dopiero potem przenoszona na miejsce.

### Kontrola archiwum

Łącznik (`maintenance.py`) i host (`host/lib-archive.sh`) sprawdzają archiwum tymi samymi regułami, przed rozpakowaniem:

- tylko zwykłe pliki i katalogi - bez dowiązań symbolicznych i twardych, urządzeń i FIFO,
- tylko `data/…`, `config/…` i plik `.env`,
- bez ścieżek bezwzględnych, elementów `.` i `..` i pustych elementów. Nazwy mogą mieć tylko drukowalne znaki ASCII,
- bez bitów setuid, setgid i sticky,
- najwyżej 200 000 elementów i 4 GB po rozpakowaniu,
- archiwum musi mieć katalogi `data/` i `config/`.

Z archiwum nic nie jest uruchamiane.

`restore.sh` rozpakowuje archiwum najpierw do własnego katalogu roboczego (w katalogu bramki, dostęp tylko dla roota) i przed przeniesieniem czegokolwiek na miejsce sprawdza rozpakowane drzewo jeszcze raz: tylko zwykłe pliki i katalogi, bez bitów setuid/setgid/sticky, bez twardych dowiązań, tylko `data/`, `config/` i `.env`. Właściciele i prawa są ustawiane według stałych reguł, nie z archiwum (rozpakowanie z `--no-same-owner --no-same-permissions` i maską 077): `data/` i `data/otbr` - root, `data/matter`, `data/supla`, `data/bridge`, `data/zigbee` i `config/` - uid 1000, bez praw dla grupy i innych; `.env` - root, 0600. Nieznane katalogi w `data/` są pomijane.

## Odtworzenie na innym urządzeniu

1. Wykonaj tylko kroki 1-6 [instalacji ręcznej](../pierwsze-kroki/instalacja.md#instalacja-ręczna). Przygotuj Dockera i katalog projektu z repozytorium, uruchom `sudo ./host/setup-host.sh <interfejs>` i ustaw regułę udev dla dongla. **Pomiń** tworzenie pliku `.env`, katalogów danych i sieci Thread. Odtworzysz je z kopii.
2. **Wyłącz starą instalację** (`docker compose down` na starym hoście), jeśli jeszcze działa.
3. Odtwórz:

   ```bash
   sudo ./host/restore.sh /ścieżka/m2s-backup-RRRRMMDD-GGMMSS.tar.gz --with-env
   ```

   `--with-env` przenosi ustawienia z kopii (hasło panelu, profile Compose) po pokazaniu różnic.

4. Popraw `INFRA_IF` w `.env` oraz `web.host` w `config/devices.yaml`, jeśli nowe urządzenie ma inny interfejs lub adres IP.
5. Uruchom:

   ```bash
   docker compose up -d --build
   ```

!!! warning "Nie uruchamiaj jednocześnie starej i odtworzonej instalacji"
    Miałyby tę samą tożsamość w Matter, Thread i SUPLA.

### Zachowanie `restore.sh`

```bash
sudo ./host/restore.sh <kopia.tar.gz> [--force] [--with-env] [--identity-only] [--start] [--untrusted-upload]
```

| Opcja | Znaczenie |
| --- | --- |
| `--force` | zastąp istniejące dane. Bez tej opcji skrypt odmawia, gdy w `data/` coś jest |
| `--with-env` | przenieś ustawienia z `.env` kopii: skrypt pokazuje różnice i pyta (wymaga terminala); przyjmuje tylko znane klucze z poprawnymi wartościami (m.in. `INFRA_IF`, `M2S_WEB_PASSWORD`, `COMPOSE_FILE` z istniejącymi plikami `docker-compose*.yml`). Bez tej opcji `.env` tego hosta zostaje (dawne `--keep-env` jest domyślne), a `.env` z kopii trafia do `pre-restore-…/.env.z-kopii` |
| `--untrusted-upload` | wymagane dla kopii z `backups-upload/` (wysłanych przez panel); z `data/otbr` bierze tylko dataset Thread. Nie łączy się z `--with-env` |
| `--identity-only` | odtwórz tylko tożsamość SUPLA (`data/supla/guid_auth.yaml`), patrz [Ochrona tożsamości SUPLA](#ochrona-tożsamości-supla) |
| `--start` | po odtworzeniu `docker compose up -d` |

- Najpierw kopiuje archiwum do swojego katalogu roboczego i sprawdza tę kopię (jak wyżej, „Kontrola archiwum”), potem rozpakowuje ją tam i sprawdza rozpakowane drzewo. Odrzucona kopia niczego nie zmienia. Dawna opcja `--no-check` jest ignorowana - kontroli nie da się wyłączyć.
- Wszystkie kontrole i przygotowanie nowego `data/` i `config/` odbywają się w katalogu roboczym, zanim cokolwiek zmieni się na miejscu. Dopiero potem zatrzymuje stos (`docker compose down`) i podmienia katalogi przeniesieniem: dotychczasowe `data/` i `config/` (całe, bez kopiowania ich zawartości) oraz kopia `.env` trafiają do `pre-restore-RRRRMMDD-GGMMSS/` (tylko root), a przygotowane wchodzą na ich miejsce. Błąd w trakcie podmiany przywraca poprzednie katalogi i uruchamia ponownie usługi, które działały przed odtworzeniem. Zawartość starego `config/` nie jest przy tym czytana ani pakowana, więc podłożone tam drzewo nie zatrzyma odtworzenia.
- `config/` pochodzi z kopii (pliki dodane po jej zrobieniu, np. reguły, znikają). Z dotychczasowego `config/` przechodzą tylko: `web-sessions.json`, `web-password.json`, `host-units`, `backup-status` i pliki obsługi zleceń panelu. Tych plików nie nadpisuje też rozpakowanie.
- Zakłada `data/bridge` i `data/zigbee` z właścicielem uid 1000, jeśli kopia ich nie ma.

## Stan początkowy

Przywrócenie stanu początkowego usuwa z bramki następujące dane.

- sieć Matter (kontroler i parowania),
- sieć Zigbee,
- reguły, piloty i powiadomienia,
- historię energii,
- ustawienia integracji Midea i DTSU,
- zapisane dane Wi-Fi.

Kod projektu, plik `.env`, sesje panelu, kopie zapasowe i zapisane kody parowania Matter (`config/pairing-codes.json`) zostają. W „Ustawienia” → „System” otwórz sekcję „Przywracanie i reset”, kliknij „Stan początkowy…” i wpisz `RESET`. W terminalu użyj poniższego polecenia.

```bash
sudo ./host/factory-reset.sh [--drop-identity] [--new-thread] [--yes] [--start]
```

![Panel WWW - stan początkowy](../img/panel-stan-poczatkowy.png)

Tożsamość SUPLA i sieć Thread możesz zachować niezależnie.

| Wybór | Domyślnie | Skutek |
| --- | --- | --- |
| tożsamość SUPLA | **zostaje** | W SUPLA Cloud to nadal to samo urządzenie z historią. Zostają `data/supla` (w tym harmonogramy termostatów), konto SUPLA i `channels.lock.json`. W `devices.yaml` kanały stają się odłączone, zachowują numery, typy i nazwy, a grupy są puste. Przy parowaniu możesz wybrać „Podłącz do odłączonego kanału” lub dodać kanał z kolejnym numerem. Numeru usuniętego kanału nie używa się ponownie. Z `--drop-identity` skrypt czyści `data/supla`, usuwa `config/supla/` i `devices.yaml` oraz czyści `SUPLA_SERVER` i `SUPLA_MAIL` w `.env`. Po ponownym skonfigurowaniu konta i kanałów w SUPLA Cloud powstanie nowe urządzenie. Stare możesz usunąć w Cloud. [Usuwanie kanału](kanaly.md#usuwanie-kanału). |
| sieć Thread | **zostaje** | Skrypt zachowuje `data/otbr`. Jeśli używasz Thread przez pudełko radiowe, zachowuje też zapisane pudełka w `config/radios.json`. Po starcie dataset trafia do kontrolera Matter. Opcja `--new-thread` czyści zapis sieci Thread na hoście oraz listę pudełek. Nową sieć z donglem ustawisz skryptem `host/init-thread.sh`, a z pudełkiem przez „Sieć” → „Radia”. |

Host wykonuje reset w trzech krokach.

1. Kopia zapasowa do `backups-update/m2s-reset-RRRRMMDD-GGMMSS.tar.gz`. Ma osobną rotację (5 kopii, `M2S_RESET_KEEP`), więc codzienne kopie jej nie usuną. Bez udanej kopii skrypt niczego nie usuwa.
2. `docker compose down`, wyczyszczenie danych i konfiguracji według wyborów.
3. Z opcją `--start` host uruchamia usługi. Przy donglu używa `host/init-thread.sh` bez pobierania obrazów. Przy pudełku wykonuje `docker compose up -d` i przekazuje kontrolerowi zachowany dataset, jeśli jest dostępny.

Aby wrócić do stanu sprzed resetu, odtwórz kopię `m2s-reset-…` z listy w panelu albo wykonaj `sudo ./host/restore.sh backups-update/m2s-reset-….tar.gz --force --start`.

!!! warning "Urządzenia pamiętają starą sieć"
    Stan początkowy czyści tylko bramkę. Urządzenia Matter i Zigbee zostają sparowane po swojej stronie. Przed ponownym parowaniem każde trzeba zresetować fabrycznie według instrukcji producenta. Dongle Zigbee może mieć starą sieć w swojej pamięci; po resecie łącznik czeka na wybór sieci w panelu ([Zigbee](zigbee.md)).

## Ochrona tożsamości SUPLA

Bez pliku `data/supla/guid_auth.yaml` supla-device po cichu tworzy nowy GUID i AuthKey, czyli nowe urządzenie w SUPLA Cloud, bez historii, nazw, scen i powiadomień starego. Plik może zniknąć np. przez utracony wolumen albo nieudane odtworzenie. Dlatego kontener `supla` (`supla-device/entrypoint.sh`) pamięta tożsamość:

- Po pierwszym ustaleniu tożsamości zapisuje jej odcisk w `config/supla/identity.json`: 16 znaków SHA-256 z GUID, bez AuthKey. Plik leży w `config/`, nie w `data/`, więc utrata `data/supla` go nie usuwa. Dlatego `config/supla` jest teraz podłączony do kontenera `supla` do zapisu.
- Stan dla panelu zapisuje w `config/supla/identity-status.json`.

| Sytuacja | Zachowanie |
| --- | --- |
| pierwsze uruchomienie, brak odcisku i brak `guid_auth.yaml` | jak dotąd: supla-device tworzy tożsamość, kontener zapisuje odcisk |
| `guid_auth.yaml` jest, odcisku brak (dotychczasowe instalacje, odtworzenie starej kopii, [import kopii z ESP](import-z-esp.md)) | plik jest przyjmowany, odcisk zapisany |
| odcisk zgodny z plikiem | zwykły start |
| plik z inną tożsamością niż zapamiętana (odtworzona albo zaimportowana kopia) | plik jest przyjmowany, odcisk zmieniony. Panel przez 7 dni przypomina o zmianie |
| odcisk jest, a `guid_auth.yaml` brak albo jest uszkodzony | **supla-device nie startuje**. W logu kontenera jest `ODMOWA STARTU`, w panelu czerwone ostrzeżenie. Kontener co kilka sekund sprawdza, czy plik wrócił |

![Panel WWW - wstrzymana tożsamość SUPLA](../img/panel-tozsamosc.png)

Wyjścia z odmowy:

- **odtworzenie tożsamości z kopii** - przycisk „Tylko tożsamość” przy kopii na liście, „Odtwórz tożsamość z pliku kopii…” albo `sudo ./host/restore.sh <kopia> --identity-only`. Odtwarzany jest tylko `guid_auth.yaml`, reszta bramki zostaje bez zmian. Gdy w kopii jest inna tożsamość niż zapamiętana, kontener ją przyjmie i oznaczy jako zmienioną.
- **świadoma nowa tożsamość** - „Utwórz nową tożsamość…” i wpisanie `NOWA`. Panel zapisuje `config/supla/new-identity` z odciskiem porzucanej tożsamości. Kontener przyjmuje to zlecenie tylko w stanie odmowy i tylko z tym odciskiem. Uszkodzony plik zostaje obok jako `guid_auth.yaml.uszkodzony-…`.

Gdy katalog `config/supla` jest tylko do odczytu (stary `docker-compose.yml` z `:ro`), kontener startuje jak dawniej i wypisuje ostrzeżenie, że ochrona nie działa.

### Inny dongle niż przy tworzeniu kopii

Plik ustawień border routera jest przypisany do konkretnego dongla. Z innym donglem border router nie znajdzie swoich ustawień - przywróć wtedy sieć Thread z zapisanego datasetu (skrypt wypisuje tę podpowiedź):

```bash
docker exec otbr ot-ctl dataset set active $(cat data/otbr/dataset-active.txt)
docker exec otbr ot-ctl ifconfig up && docker exec otbr ot-ctl thread start
```

Ta ścieżka nie była sprawdzana z kopią zapasową. Przy przejściu na radio ESP32-C6 (2026-12-16) border router pracował z nowym donglem jako `leader` na odtworzonym datasecie sieci Thread.

### Pudełko radiowe

Przy [pudełku radiowym](../pierwsze-kroki/pudelko-radiowe.md) zamiast dongla kopia zawiera token pudełka (`config/radios.json`) i dataset sieci Thread odczytany z pudełka (`data/otbr/dataset-active.txt`). Po odtworzeniu:

- **to samo pudełko, nadal z siecią:** nic więcej nie trzeba - bramka zna je po identyfikatorze i ma jego token; sprawdzenie: `docker compose exec -T bridge m2s-bridge radio-status`,
- **pudełko zresetowane albo inne:** przejmij je w panelu (zakładka „Sieć” → „Radia”) i wybierz „Odtwórz z kopii zapasowej”, wklejając zawartość `data/otbr/dataset-active.txt` - albo, gdy pudełko jest już zapisane jako radio Thread, `sudo ./host/use-radio-box.sh --push-dataset`,
- **zamiast pudełka dongle USB:** `sudo ./host/use-radio-box.sh --usb`, potem polecenia `ot-ctl` z sekcji wyżej.

`restore.sh` rozpoznaje tryb radia z `COMPOSE_PROFILES` w `.env` i wypisuje właściwą podpowiedź. Napisane, nie sprawdzone z prawdziwym pudełkiem.
