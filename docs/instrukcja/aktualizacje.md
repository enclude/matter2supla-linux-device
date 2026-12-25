# Aktualizacje

Nowe wersje bramki to obrazy kontenerów `bridge` i `supla-device` w GitHub Container Registry. Host może instalować je [automatycznie raz w miesiącu](#automatyczna-aktualizacja-bramki). Możesz też uruchomić aktualizację poleceniem `sudo ./host/update.sh` lub [z panelu](#aktualizacja-z-panelu).

**Masz już działającą bramkę?** Użyj zwykłej aktualizacji. Nowy [instalator WWW](../pierwsze-kroki/instalacja-www.md) służy wyłącznie do pierwszej instalacji. Aktualizacja nie włącza go ani nie rozpoczyna importu.

**Wersja [0.15.3](../wydania/v0.15.3.md)** zmienia układ przypisań pokrętła BILRESA. Po aktualizacji odśwież panel. Zapisane przypisania zostają bez zmian.

**Wersja [0.15.2](../wydania/v0.15.2.md)** rozpoznaje eWeLink MS01 przed pierwszym raportem. Przy włączonym automatycznym dodawaniu sparowany czujnik bez kanału może otrzymać nowy kanał ruchu. Wystarczy zwykła aktualizacja bramki.

**Wersja [0.15.1](../wydania/v0.15.1.md)** dodaje [maksymalną jasność światła Zigbee](kanaly.md#maksymalna-jasność-światła-zigbee). Wystarczy zwykła aktualizacja bramki. Kanały i firmware radia pozostają bez zmian. Po aktualizacji odśwież otwarte strony panelu.

**Wersja [0.15.0](../wydania/v0.15.0.md)** pokazuje [datę sparowania](panel.md#data-sparowania) naprawia fałszywe błędy kontroli kopii i upraszcza stronę aktualizacji. Wystarczy zwykła aktualizacja bramki. Nie zmienia ona firmware radia. Jeśli używasz koordynatora w wariancie `z2m211`, osobno wgraj przez OTA [nowy obraz](../pierwsze-kroki/sprzet.md#radio-zigbee).

**Wersja [0.13.4](../wydania/v0.13.4.md)** zmienia krok [ręcznej regulacji temperatury Midea w SUPLA](midea.md#sterowanie-ręczne) na 1°C. Wystarczy zwykła aktualizacja bramki. Zachowaj istniejący kanał termostatu.

**Wersja [0.13.3](../wydania/v0.13.3.md)** pozwala przekazywać do SUPLA [energię pobraną i oddaną w kWh](dtsu.md#energia-w-supla). Zwykła aktualizacja obejmuje obie wymagane usługi. Odśwież panel i włącz opcję w ustawieniach DTSU, jeśli chcesz widzieć te wartości w SUPLA. Dotychczasowy kanał i profil faz pozostają bez zmian.

**Wersja [0.13.2](../wydania/v0.13.2.md)** poprawia [rozjaśnianie IKEA TRÅDFRI](kanaly.md#dlaczego-jasność-po-włączeniu-mogła-spaść-ze-100-do-kilku-procent) i zachowuje w SUPLA funkcję „Znajdź” dla urządzeń chwilowo niedostępnych podczas startu. Wystarczy zaktualizować bramkę. Możesz zostawić dotychczasowe grupy i firmware radia.

**Wersja [0.13.1](../wydania/v0.13.1.md)** dodaje program tygodniowy dla termostatów Midea i opcjonalny [odczyt licznika DTSU](dtsu.md). Po aktualizacji odśwież strony panelu otwarte w przeglądarce. Dotychczasowy sposób połączenia radia pozostaje bez zmian. [Przełączenie między Wi-Fi a USB](zmiana-polaczenia-radia.md) uruchamiasz osobno.

**Od wersji [0.13.0](../wydania/v0.13.0.md)** możesz włączyć [klimatyzatory Midea](midea.md) w „Ustawienia” → „System”. Aktualizacja pozostawia integrację wyłączoną przy pierwszym uruchomieniu. Nie musisz zmieniać firmware radia ani dodawać kanałów.

**Przejście z 0.8.0 lub 0.8.1 na 0.15.3.** Jeśli panel zgłasza „Host nie podjął zlecenia aktualizacji”, w konsoli hosta jako root wykonaj `cd /opt/matter2supla && ./host/update.sh --yes 0.15.3 </dev/null`. Skrypt wykona kopię i odświeży jednostki systemd. W poprzednich wydaniach skrypt aktualizacji z panelu nie miał prawa wykonywania.

**Przejście z 0.6.0 na [0.7.0](../wydania/v0.7.0.md).** Użyj zwykłej aktualizacji. Zachowaj kopię z plikiem `config/supla/channels.lock.json`. Dotychczasowe kanały zachowają numery i układ w Cloud. [Podurządzenia](kanaly.md#podurządzenia-supla) pojawią się przy dodawaniu nowych urządzeń. Do [importu Z2S](zigbee.md#kopia-z-z2s-zigbee2supla) potrzebujesz też firmware koordynatora Wi-Fi z obsługą importu. Aktualizacja hosta nie wgrywa go na radio.

Na telefonie wybierz [„Menu”](panel.md#zakładki) → „Ustawienia”.

**Proxmox LXC, 19 grudnia 2026 r.** Aktualizacja z 0.8.3 do 0.8.4 przez `./host/update.sh --yes 0.8.4` utworzyła kopię stanu i archiwum projektu. Po aktualizacji pliki `devices.yaml` i `channels.lock.json` były identyczne z kopiami, SUPLA potwierdziła rejestrację, a bramka odzyskała łączność z urządzeniami Matter i Zigbee. Oba harmonogramy systemd były aktywne. Nie czekano na pierwsze planowe wykonanie.

**Sprawdzone na Raspberry Pi 4B (2026-12-19).** Polecenie `sudo ./host/update.sh --yes 0.7.0` przełączyło instalację z `edge` na wydanie z tej samej rewizji. Skrypt wykonał kopię i sprawdził działanie usług. SUPLA potwierdziła rejestrację wszystkich 17 dotychczasowych kanałów. Żarówka z sieci przeniesionej z Z2S była ponownie dostępna.

**Wcześniejsze próby na Raspberry Pi 4B.** Pipeline wydał `v0.2.0` (obrazy `0.2.0` i `latest`, wydanie w GitHubie), a `sudo ./host/update.sh --yes` zaktualizował działającą instalację z obrazów zbudowanych lokalnie (katalog bez repozytorium git) w ok. 1,5 minuty - kopia trafiła do `backups-update/`, `.env` zmienił się tylko o linię `M2S_VERSION`, `config/`, tożsamość urządzenia SUPLA i sieć Thread zostały bez zmian, kanały wróciły same, panel pokazuje wersję. Po wydaniu `v0.2.1` panel na wersji 0.2.0 zgłosił dostępną aktualizację, a drugie uruchomienie skryptu przeniosło instalację z 0.2.0 na 0.2.1 z tym samym wynikiem. Bieżący skrypt (2026-12-17) sprawdzony w kontenerze testowym z systemd i prawdziwym Dockerem, z lokalnym rejestrem obrazów i lokalnym repozytorium w miejsce GitHuba: aktualizacja repozytorium git należącego do roota 0.6.0 -> 0.7.0 z uruchomieniem `host/post-update.sh` oraz wycofanie, gdy łącznik nowej wersji restartuje się w kółko (pliki, `.env` i obrazy wróciły, usługi działają w poprzedniej wersji). Przejście z wersji 0.5.x: [niżej](#aktualizacja-z-wersji-05x-i-starszych).

## Automatyczna aktualizacja bramki

Host domyślnie włącza miesięczną aktualizację zarówno przy nowej instalacji, jak i po przejściu na wersję bramki z obsługą harmonogramu. Timer działa także przy wyłączonych kopiach okresowych. W pierwszą środę miesiąca między 04:15 a 04:45 czasu lokalnego hosta sprawdza najnowsze oficjalne wydanie. Jeśli jest nowsze od zainstalowanego, host najpierw tworzy kopię stanu, a potem instaluje wydanie. Przy błędzie próbuje wycofać zmiany. Przez część aktualizacji bramka jest niedostępna.

Harmonogram dotyczy instalacji z wydania. Wersje `edge` i `dev` aktualizuj z konsoli. Gdy host wykonuje już inną operację pod blokadą `logs/host.lock`, timer pomija tę próbę. Pominiętego uruchomienia z czasu wyłączenia hosta systemd nie nadrabia po starcie.

Aby wyłączyć automatyczną aktualizację, zaloguj się do panelu i przejdź do „Ustawienia” → „Aktualizacje” → „Wersja bramki”. Wyłącz „Automatycznie aktualizuj bramkę”. Zmiana zapisuje się po przełączeniu pola. Możesz też wyłączyć harmonogram na hoście. W pliku `.env` ustaw `M2S_AUTO_UPDATE=0`, a potem uruchom poniższe polecenie w katalogu projektu.

```bash
sudo ./host/install-backup-timer.sh --refresh
```

Wyłączenie w panelu przetrwa odtworzenie kopii i przywrócenie stanu początkowego tej bramki. Ustawienie `M2S_AUTO_UPDATE=0` blokuje zmianę w panelu. Harmonogram działa niezależnie od przycisku „Aktualizuj” (`M2S_PANEL_UPDATE`) i od [sprawdzania wersji w panelu](#powiadomienie-w-panelu). Firmware [urządzeń Matter](#firmware-urządzeń-matter), [urządzeń Zigbee](#firmware-urządzeń-zigbee) i [pudełek radiowych](../pierwsze-kroki/pudelko-radiowe.md) aktualizujesz osobno na żądanie.

## Cotygodniowy restart łącznika

Host restartuje działający kontener `bridge` we wtorek o losowej porze między 02:30 a 04:00 czasu lokalnego. Jeśli kontener jest zatrzymany, pozostaje zatrzymany. Przy zajętej blokadzie `logs/host.lock` host pomija restart. Systemd nie nadrabia restartu pominiętego podczas wyłączenia hosta.

Sprawdź strefę czasową hosta i terminy obu zadań. Kontener LXC może działać w UTC, nawet gdy przeglądarka pokazuje czas polski.

```bash
date "+%F %T %Z (%z)"
systemctl list-timers m2s-auto-update.timer m2s-bridge-restart.timer
journalctl -u m2s-auto-update.service -u m2s-bridge-restart.service
```

## Wersje i tagi obrazów

Obrazy `ghcr.io/enclude/matter2supla-bridge` i `ghcr.io/enclude/matter2supla-supla-device` buduje pipeline `.github/workflows/docker.yml`:

| Zdarzenie | Tagi obrazów | Wbudowana wersja |
| --- | --- | --- |
| tag gita `vX.Y.Z` | `X.Y.Z` i `latest`; powstaje też wydanie (GitHub Release) z automatycznymi notatkami | `X.Y.Z` |
| zmiana w gałęzi `main` | `edge` oraz `sha-<commit>` | `edge` |
| pull request | bez publikacji (sama budowa) | - |
| budowa lokalna (`docker compose build`) | - | `dev` |

- `latest` oznacza więc **ostatnie wydanie**, a nie stan gałęzi `main`; wersja rozwojowa ma tag `edge`.
- Którą wersję uruchamia `docker compose`, wybiera zmienna `M2S_VERSION` w `.env` (tag obrazu; bez niej `latest`). `host/update.sh` wpisuje tam konkretny numer.
- Każdy obraz ma w sobie numer wersji i commit: zmienne `M2S_BUILD_VERSION` i `M2S_BUILD_REVISION`. Odczyt:

  ```bash
  docker exec bridge m2s-bridge --version
  docker exec supla printenv M2S_BUILD_VERSION
  ```

  Obrazy zbudowane przed wprowadzeniem wersjonowania tych zmiennych nie mają - skrypt aktualizacji pokazuje wtedy wersję „nieznana”.

## Powiadomienie w panelu

Łącznik minutę po starcie, a potem raz na dobę pyta API GitHuba o najnowsze wydanie projektu (`https://api.github.com/repos/enclude/matter2supla-linux-device/releases/latest`). Żądanie nie zawiera żadnych danych użytkownika ani instalacji - tylko ogólny nagłówek `User-Agent: matter2supla`. Błąd sieci, brak wydań albo limit zapytań niczego nie zmienia w pracy łącznika (ślad jest tylko w logu na poziomie `DEBUG`).

- W stopce panelu widać zainstalowaną wersję i skrót commita.
- Gdy istnieje wydanie o wyższym numerze, u góry pojawia się komunikat „Dostępna wersja X” z odnośnikiem do opisu wydania. Przy włączonej [aktualizacji z panelu](#aktualizacja-z-panelu) ma przycisk „Aktualizuj…”, bez niej - polecenie dla hosta.

  ![Panel WWW - widok całości](../img/panel.png)
- Wersje `dev` i `edge` nie są porównywane z wydaniami - komunikat się wtedy nie pojawia.

Wyłączenie sprawdzania - w `config/devices.yaml` (edytuj przy zatrzymanym łączniku, patrz [Panel WWW](panel.md)):

```yaml
update_check: false
```

Po `docker compose up -d bridge` łącznik przestaje okresowo odpytywać o wydania. Host nadal sprawdza wydanie w terminie [automatycznej aktualizacji](#automatyczna-aktualizacja-bramki), jeśli jest włączona. Przycisk „Sprawdź teraz” w zakładce „Ustawienia” → „Aktualizacje” pyta GitHuba jednorazowo także przy wyłączonym sprawdzaniu (najwyżej raz na minutę).

## Aktualizacja z panelu

![Wersja bramki i aktualizacja z panelu (przykładowe dane)](../img/panel-wersja.png)

Zakładka „Ustawienia” → „Aktualizacje”, sekcja **„Wersja bramki”**: zainstalowana wersja, najnowsze wydanie, przyciski „Aktualizuj do X…” i „Sprawdź teraz”, postęp, wynik, dziennik ostatniej aktualizacji i zwinięta lista „Ostatnie aktualizacje bramki”. Pod spodem działa ten sam `host/update.sh` co z konsoli - z kopią zapasową przed zmianami i samoczynnym wycofaniem przy błędzie.

**Stan sprawdzenia:** napisane i sprawdzone testami - łącznik (zlecenie, warunki przycisku, wrogi plik stanu), skrypty hosta w drzewach w `/tmp` z atrapami (`docker`, `curl`, `git`, `systemctl`, bez prawdziwego roota), przebieg w panelu w Chromium (okno potwierdzenia, postęp, zniknięcie łącznika w trakcie, powrót w nowej wersji). **Na prawdziwym hoście nieuruchomione** - wymaga instalacji z wydania i nowszego wydania do zainstalowania.

Gdy nie ma nowszego wydania, zamiast przycisku „Aktualizuj” jest jedna linia, np. „Bramka jest aktualna (0.9.1)”, z datą ostatniej aktualizacji. Komunikat o udanej aktualizacji widać tylko na stronie otwartej w jej trakcie. Potem wynik i nazwę kopii znajdziesz na liście. Komunikat o nieudanej lub odrzuconej aktualizacji pozostaje widoczny.

![Wersja bramki bez dostępnej aktualizacji (przykładowe dane)](../img/panel-wersja-aktualna.png)

### Włączenie

Ręczne zlecanie aktualizacji z panelu jest domyślnie wyłączone także po aktualizacji istniejącej instalacji. Kreator nowej instalacji (`host/wizard.sh`) proponuje włączenie ([Instalacja](../pierwsze-kroki/instalacja.md)). Na hoście, w katalogu projektu:

```bash
echo 'M2S_PANEL_UPDATE=1' | sudo tee -a .env > /dev/null
sudo ./host/install-backup-timer.sh --refresh
```

Włącza tylko dokładnie `1` (zasady odczytu jak dla `M2S_HOST_MAINTENANCE`). Wymaga zainstalowanych jednostek kopii zapasowej (`host/install-backup-timer.sh`, robi to instalacja) - `--refresh` dokłada wtedy `m2s-update.path` i `m2s-update.service`. Wyłączenie: usuń linię z `.env` i znów `--refresh`. To osobny wyłącznik od odtwarzania i stanu początkowego z panelu (`M2S_HOST_MAINTENANCE`) - powód: [Bezpieczeństwo](../informacje/bezpieczenstwo.md#aktualizacja-z-panelu).

Przycisk działa, gdy:

- panel ma hasło i jesteś zalogowany (panel bez hasła tylko do podglądu),
- host ma włączoną aktualizację z panelu (inaczej panel pokazuje polecenie włączenia),
- zainstalowana wersja jest wydaniem `X.Y.Z` - instalacje `edge` i `dev` (np. drzewo wdrożone z gałęzi `main`) aktualizuje się z konsoli; pierwsze `sudo ./host/update.sh` przenosi je na wydanie,
- jest nowsze wydanie (komunikat „Dostępna wersja”), nic nie czeka ani nie trwa, a od poprzedniej próby minęło 15 minut.

### Przebieg

1. **Potwierdzenie.** Okno podaje skok wersji (np. 0.6.0 → 0.7.0) z odnośnikiem do opisu wydania, mówi, że najpierw powstanie kopia, a bramka (panel, sterowanie z SUPLA, urządzenia) będzie niedostępna przez około minutę (z pobieraniem obrazów do kilku minut), i że przy błędzie host wróci do poprzedniej wersji.
2. **Zlecenie.** Łącznik zapisuje `config/update-request` z trzema polami: `action=update`, `target=X.Y.Z` (wersja z okna), `requested=<czas>`. Nic więcej - żadnego adresu, gałęzi ani opcji.
3. **Host.** Jednostka `m2s-update.path` uruchamia `host/panel-update.sh` jako root. Skrypt zdejmuje zlecenie, sprawdza je (wyłącznik, format, wiek do godziny, odstęp 15 minut liczony przez hosta, blokada wspólna z kopią, odtworzeniem i stanem początkowym) i uruchamia `host/update.sh --yes --expect=X.Y.Z`.
4. **`update.sh --expect`** sam odczytuje najnowsze wydanie z GitHuba i kończy się błędem bez zmian, gdy najnowszym wydaniem nie jest X.Y.Z, gdy X.Y.Z nie jest nowsze od zainstalowanego albo gdy zainstalowana wersja nie jest wydaniem. Dalej jak z konsoli: kopia, pliki, obrazy, sprawdzenie, wycofanie przy błędzie, `host/post-update.sh` z nowej wersji. Tagi w repozytorium git pobiera z adresu wpisanego w skrypt (`https://github.com/enclude/matter2supla-linux-device.git`), nie z `origin`.
5. **Postęp.** Host zapisuje stan w `config/update-status.json`: etap („3/6 Kopia zapasowa…”), wersje, czasy, nazwę kopii sprzed aktualizacji, krótki opis błędu. Łącznik zostaje w trakcie uruchomiony ponownie (nowe obrazy) - panel pokazuje wtedy „łącznik uruchamia się ponownie” i sam wraca, a plik stanu przetrwał restart.
6. **Wynik.** „Zaktualizowano 0.6.0 → 0.7.0” z nazwą kopii i przyciskiem „Odśwież stronę” (strona w przeglądarce jest jeszcze ze starej wersji), albo „nie powiodła się - host wrócił do wersji 0.6.0. Przyczyna: …”, albo „nie powiodła się - nic nie zmieniono” (np. w międzyczasie wyszło jeszcze nowsze wydanie). Odrzucone zlecenie (np. za wcześnie po poprzedniej próbie) jest pokazane osobno i nie zmienia historii. Lista pokazuje 5 ostatnich prób; dziennik ostatniej - „Dziennik ostatniej aktualizacji”.

Pliki na hoście: dziennik `logs/panel-update.log` (poprzedni: `.1`), historia `logs/panel-update.history`, stan próby w toku `logs/panel-update.state` (katalog tylko dla roota); do `config/update.log` trafia oczyszczony koniec dziennika. Gdy systemd przerwie skrypt (limit 60 minut, zatrzymanie jednostki), `update.sh` dostaje sygnał i wycofuje zmiany, a próba trafia do historii jako przerwana.

Odstęp między próbami (15 minut) liczy host od startu poprzedniej próby, także nieudanej; odrzucone zlecenia go nie zużywają.

## Aktualizacja: `host/update.sh`

!!! warning "Instalacje z wersji 0.5.x i starszych: najpierw jednorazowe przeniesienie"
    Z wersji 0.5.1 i starszych nie aktualizuj samym `host/update.sh` - wykonaj jednorazowe przeniesienie z [Aktualizacja z wersji 0.5.x i starszych](#aktualizacja-z-wersji-05x-i-starszych). Kolejne wydania instaluje już zwykłe `sudo ./host/update.sh`.

```bash
cd /opt/matter2supla
sudo ./host/update.sh --check     # tylko pokaż wersję zainstalowaną i najnowsze wydanie
sudo ./host/update.sh             # porównuje wersję z najnowszym wydaniem; aktualizuje tylko gdy jest nowsze (z pytaniem)
sudo ./host/update.sh 0.3.0       # konkretna wersja (także powrót do starszej)
sudo ./host/update.sh --yes       # bez pytania
sudo ./host/update.sh --without-backup   # tylko gdy kopia stanu się nie udaje, a aktualizacja jest pilna
```

### Kiedy kopia zatrzymuje się na odczycie sieci Thread

Przy ręcznej aktualizacji z terminala w wersjach do 0.9.1 włącznie Docker może zatrzymać się w kroku 3/6 na „odczytuję sieć Thread”. Sprawdź w drugim terminalu `ps -eo pid,stat,tty,comm | grep -E "timeout|docker-compose"`. Stan `T` oznacza wstrzymanie procesu. Jeśli zatrzymał się także `timeout`, limit czasu nie zadziała.

Przed rozpoczęciem kolejnej aktualizacji upewnij się, że poprzednia już nie działa. Możesz zlecić aktualizację z panelu lub wykonać poniższe polecenie po sprawdzeniu wersji przez `sudo ./host/update.sh --check`. Opcja `--yes` zatwierdza najnowsze wydanie bez pytania. Przekierowanie wejścia odłącza terminal i zachowuje kopię zapasową.

```bash
cd /opt/matter2supla && sudo ./host/update.sh --yes </dev/null
```

Od wersji 0.9.2 skrypt kopii sam odłącza wejście terminala. Na hoście Proxmox LXC 20 grudnia 2026 r. sprawdzono przejście z 0.8.4 do 0.9.0 bez terminala, z kopią stanu i archiwum projektu.

### Pominięcie kopii

**Pominięcie kopii z konsoli** jest dostępne od wersji 0.8.3. Opcję musi obsługiwać skrypt już zainstalowany na hoście. Możesz to sprawdzić poleceniem `./host/update.sh --help`.

```bash
sudo ./host/update.sh --skip-backup
```

W kroku 3/6 skrypt pomija kopię danych i konfiguracji oraz trwałe archiwum projektu. Przy błędzie nadal próbuje przywrócić kod, plik `.env` i obrazy. W instalacji z archiwum przechowuje tymczasową kopię kodu do końca próby. **Do odtworzenia danych potrzebujesz wcześniejszej kopii.** Aktualizacja z panelu i aktualizacja automatyczna zawsze tworzą kopię.

Gdy kopia stanu przed aktualizacją się nie uda, skrypt kończy pracę, niczego nie zmieniając. `--without-backup` pozwala mimo to zaktualizować (głośne ostrzeżenie; kopia plików projektu i tak powstaje, więc kod i obrazy da się wycofać). Aktualizacja nie zmienia `data/` ani `config/`: w repozytorium nie ma plików w `config/`, a na czas zmiany wersji `git` dostaje odsunięty `config/` i ustawienia wyłączające wszystko, co mogłoby uruchomić polecenie.

!!! note "Instalacje sprzed wersji 0.2.0"
    Nie mają jeszcze tego skryptu. Jednorazowo trzeba go dograć ręcznie: skopiować `host/update.sh` z repozytorium do katalogu `host/` na urządzeniu i nadać prawo wykonywania (`chmod +x host/update.sh`); w repozytorium git wystarczy `git pull`.

!!! note "Po aktualizacji do wersji z odtworzeniem kopii w panelu"
    Uruchom raz `sudo ./host/post-update.sh` - odświeża jednostki systemd (z zachowaniem harmonogramu kopii) i dodaje obsługę odtworzenia i stanu początkowego z panelu ([Kopia zapasowa](kopia-zapasowa.md#odtworzenie-z-panelu)). Kolejne aktualizacje robią to same: `host/update.sh` po udanej aktualizacji uruchamia `host/post-update.sh` z nowej wersji.

!!! note "Po aktualizacji do wersji z poprawkami bezpieczeństwa skryptów hosta (grudzień 2026)"
    `host/update.sh` uruchamia na końcu `host/post-update.sh` z nowej wersji, a ten ponownie instaluje jednostki systemd (nowy `ExecStopPost` kopii ręcznej bez zapisu roota przez `config/`), ustawia właściciela `backups/` i `backups-update/` na `root:1000` (0750, kopie 0640) oraz `data/` i `data/otbr` na roota. Jeśli aktualizacja szła inaczej (np. `git pull`), uruchom raz `sudo ./host/post-update.sh`. Skrypty hosta potrzebują `python3` (instaluje go `host/install.sh`).

!!! warning "Katalog projektu musi należeć do roota (grudzień 2026)"
    Skrypty hosta działają jako `root` i odmawiają pracy, gdy katalog projektu, jego katalogi nadrzędne albo pliki wykonywane przez roota (`host/`, pliki Compose, `bridge/`, `supla-device/`, `.git`) może zmienić ktoś inny niż root, a `.env` nie ma praw `root:root 0600` (pełna lista: [Bezpieczeństwo](../informacje/bezpieczenstwo.md#katalog-projektu-należy-do-roota)).

    Naprawa to **nowy klon repozytorium w `/opt/matter2supla` i przeniesienie samych danych** (`config/`, `data/`, `.env`) przez `host/restore.sh` - komunikat skryptu podaje gotowe polecenia, a pełny opis jest w [Aktualizacja z wersji 0.5.x i starszych](#aktualizacja-z-wersji-05x-i-starszych). Zmiana właściciela starego katalogu (dawne `--fix-owner`, usunięte) nie wystarcza: nie wiadomo, co w nim zmieniono, póki nie należał do roota. Skrypty potrzebują też `python3` (instaluje go `host/install.sh`). Repozytorium git w katalogu roota jest aktualizowane jako root (`safe.directory`); dawna ścieżka z repozytorium należącym do zwykłego użytkownika została usunięta. Kopie wysłane wcześniej z panelu (`backups/m2s-upload-…`) `host/post-update.sh` przenosi do `backups-upload/`.

!!! warning "Odtwarzanie z panelu domyślnie wyłączone (grudzień 2026)"
    Zlecenia odtworzenia i stanu początkowego z panelu do hosta (`m2s-maintenance.path`) są teraz włączane jawnie: `M2S_HOST_MAINTENANCE=1` w `.env`. Przy aktualizacji `host/post-update.sh` wyłącza tę jednostkę, jeśli zmiennej nie ma albo ma inną wartość niż `1`, i wypisuje o tym komunikat. Włączenie: [Bezpieczeństwo](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone). Kopie (codzienne i „Zrób kopię teraz”) działają bez zmian.

    Przy tej samej aktualizacji konfiguracja brokera przenosi się z `config/mosquitto/` do `mosquitto/` w katalogu projektu (należy do roota), a wzór `config/devices.example.yaml` do `devices.example.yaml`; `host/post-update.sh` usuwa stare pliki z `config/`. Własne zmiany w `config/mosquitto/mosquitto.conf` trzeba przenieść ręcznie do `mosquitto/mosquitto.conf`.

!!! note "Po aktualizacji z wersji 0.4.0 lub starszej"
    Uruchom raz `sudo ./host/install-backup-timer.sh` - instaluje jednostki systemd potrzebne przyciskowi „Zrób kopię teraz” w panelu ([Kopia zapasowa](kopia-zapasowa.md#kopia-ręczna-z-panelu)). Harmonogram codziennych kopii zostaje bez zmian.

### Postęp aktualizacji

Od wersji 0.8.3 skrypt pokazuje procent całej aktualizacji i bieżącego kroku, np. `3/6 [41% całości, 50% kroku] Kopia zapasowa - kompresuję dane`. Każdy z sześciu kroków ma równą wagę. Procent zmienia się po wykonaniu czynności, więc nie określa pozostałego czasu ani liczby przesłanych bajtów. Przy tworzeniu kopii zobaczysz oddzielnie przygotowanie baz, pakowanie, kompresję i sprawdzanie archiwum. Podczas obserwacji usług skrypt podaje też liczbę sekund. Panel pobiera te same komunikaty z dziennika.

### Co robi, krok po kroku

1. **Wersje.** Zainstalowaną odczytuje z działającego kontenera `bridge`, docelową z argumentu albo z listy wydań na GitHubie. Jeśli są równe, kończy bez zmian.
2. **Potwierdzenie i kontrole wstępne - jeszcze bez zmian.** Sprawdza `.env`, przygotowuje pliki nowej wersji (niżej) i pobiera obrazy `bridge` i `supla` w wersji docelowej. Gdy wydania albo obrazów nie ma, kończy się tutaj i niczego nie zmienia.
3. **Domyślnie kopia zapasowa do osobnego katalogu** `backups-update/` (inny niż `backups/`, więc rotacja codziennych kopii jej nie usunie):
   - `m2s-backup-….tar.gz` - pełna kopia stanu, wykonana przez `host/backup.sh` (na kilkanaście sekund zatrzymuje `matter-server` i `supla`), w tym samym formacie co kopie codzienne - odtwarza ją `host/restore.sh`;
   - `m2s-project-….tar.gz` - dotychczasowe pliki projektu (bez `data/`, `.env`, `config/`, katalogów kopii, dzienników i `.git`).

   Zostaje 5 ostatnich kopii każdego rodzaju. Dotychczasowe obrazy `bridge` i `supla` dostają tag `przed-aktualizacja`.
4. **Pliki projektu w nowej wersji:**
   - katalog jest repozytorium git bez lokalnych zmian → `git fetch --tags` i przejście na tag `vX.Y.Z` (stan „detached HEAD”); potem sprawdzenie, że `HEAD` to dokładnie commit tagu;
   - repozytorium git z lokalnymi zmianami → skrypt przerywa już w kroku 2 i wypisuje listę zmienionych plików;
   - katalog bez `.git` (projekt skopiowany archiwum) → pobranie `https://github.com/enclude/matter2supla-linux-device/archive/refs/tags/vX.Y.Z.tar.gz` i nałożenie plików na katalog projektu (właściciel root, bez praw zapisu dla grupy i innych; pliki z repozytorium w `config/`, np. `mosquitto/`, są zapisywane z prawami łącznika). Pliki, których w nowej wersji już nie ma, zostają na dysku (nie przeszkadzają - obrazy są pobierane gotowe).
   - w obu przypadkach nowe pliki przechodzą kontrolę układu katalogu ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#katalog-projektu-należy-do-roota), kontrolą z nowej wersji); problem = wycofanie.
5. **Obrazy i start:** wpisuje `M2S_VERSION=X.Y.Z` do `.env` (dopisuje albo podmienia tę jedną linię), potem `docker compose pull bridge supla` i `docker compose up -d`. Przed startem zakłada katalog `data/bridge` (historia energii) z właścicielem uid 1000, jeśli go nie ma.
6. **Sprawdzenie:** przez ok. minutę obserwuje, czy wszystkie usługi, które działały przed aktualizacją, działają bez restartów, i czy `bridge` oraz `supla` zgłaszają wersję docelową. Na końcu wypisuje wersję przed i po oraz ścieżki kopii.

### Czego skrypt nie rusza

- `.env` poza linią `M2S_VERSION` (i dopisaniem brakującej `COMPOSE_PROFILES` w instalacjach sprzed pudełek radiowych), `data/` (poza założeniem brakującego `data/bridge`), `config/devices.yaml`, `config/supla/`, katalogów `backups/` i `backups-update/`;
- **obrazów obcych usług** - `otbr` (`openthread/border-router`), `matter-server` (`ghcr.io/matter-js/matterjs-server`) i `mqtt` (`eclipse-mosquitto`) zostają w wersjach już pobranych. Ich aktualizacja to osobna, świadoma decyzja: [niżej](#obrazy-obcych-usług).

!!! note "Aktualizacja do wersji z wykresami energii"
    Skrypt wykonuje się w wersji sprzed aktualizacji, a starsze wersje nie zakładały `data/bridge`. Wtedy katalog zakłada Docker jako `root` i zakładka „Energia” pokazuje, że historia nie jest zapisywana na dysku. Wystarczy raz: `sudo mkdir -p data/bridge && sudo chown 1000:1000 data/bridge && docker compose restart bridge` ([Wykresy energii](energia.md#historia-nie-jest-zapisywana-na-dysku)).

Uwaga: jeśli nowa wersja projektu zmienia w `docker-compose.yml` ustawienia którejś z obcych usług, `docker compose up -d` utworzy jej kontener ponownie (z tym samym obrazem).

### Obrazy obcych usług

`host/update.sh` celowo nie ma opcji aktualizacji obcych obrazów. Kontroler Matter przy starcie nowszej wersji może przepisać swoje dane w `data/matter` na nowy format, a wycofanie samego obrazu tego nie cofa - powrót wymagałby odtworzenia kopii. Taka aktualizacja potrzebuje więc osobnej kopii i obserwacji jednej usługi naraz, a nie wspólnego wycofania z aktualizacją bramki.

!!! warning "Samo `docker compose pull` pobiera wszystko"
    Bez listy usług `docker compose pull` (i `docker compose up -d --pull always`) pobiera też nowsze obce obrazy - `openthread/border-router:latest` i `matterjs-server:stable` zmieniają się bez zmiany nazwy tagu. Przy ręcznym wdrożeniu podawaj zawsze usługi: `docker compose pull bridge supla`. Zwykłe `docker compose up -d` pobiera tylko obrazy, których na dysku jeszcze nie ma.

Świadoma aktualizacja jednej obcej usługi, np. `matter-server`:

```bash
cd /opt/matter2supla
sudo ./host/backup.sh                                                # kopia przed zmianą
OLD=$(docker inspect -f '{{.Image}}' $(docker compose ps -q matter-server))
docker tag "$OLD" ghcr.io/matter-js/matterjs-server:przed-aktualizacja   # poprzedni obraz zostaje pod stałym tagiem
docker compose pull matter-server && docker compose up -d matter-server
docker compose logs -f matter-server                                 # czy wstaje bez błędów
```

Powrót: `docker tag ghcr.io/matter-js/matterjs-server:przed-aktualizacja ghcr.io/matter-js/matterjs-server:stable` i `docker compose up -d matter-server`; gdy nowsza wersja zdążyła zmienić dane kontrolera, dodatkowo odtworzenie kopii (`host/restore.sh`, [Kopia zapasowa](kopia-zapasowa.md)). Obraz `ziggurat-addon` (dodatek Zigbee na płytce ESP) ma w pliku compose stały numer wersji i zmienia się tylko z nową wersją bramki.

### Zmienne

| Zmienna | Domyślnie | Znaczenie |
| --- | --- | --- |
| `M2S_UPDATE_BACKUP_DIR` | `./backups-update` | katalog kopii sprzed aktualizacji |
| `M2S_UPDATE_KEEP` | `5` | ile kopii sprzed aktualizacji zostawić |
| `M2S_UPDATE_WAIT` | `45` | ile sekund obserwować usługi po starcie (po 10 s rozruchu) |

`host/update.sh` nie startuje, gdy na hoście trwa kopia zapasowa, odtworzenie, stan początkowy albo druga aktualizacja (blokada `logs/host.lock`); kopia z harmonogramu czeka w tym czasie do 30 minut.

Kopie w `backups-update/` zawierają te same sekrety co kopie codzienne ([Kopia zapasowa](kopia-zapasowa.md)). Panel pokazuje je na liście kopii („sprzed aktualizacji”) i pozwala je pobrać albo odtworzyć.

## Aktualizacja z wersji 0.5.x i starszych

Wydanie 0.6.0 zmienia sposób instalacji, więc z wersji 0.5.1 i starszych przechodzi się **raz, przeniesieniem danych do nowego klonu repozytorium**. Potem kolejne wydania instaluje zwykłe `sudo ./host/update.sh`.

Dlaczego nie samo `host/update.sh`: w 0.5.x skrypt aktualizacji jest jeszcze w starej wersji i nie zna nowych zasad - katalog projektu należący do roota, konfiguracja brokera w `mosquitto/`, profil `usb-thread` dla dongla, nowe jednostki systemd. Sprawdzone: stary skrypt kończy się „Aktualizacja zakończona”, usługi działają, a parowania, sieć Thread i urządzenie SUPLA zostają, ale instalacja zostaje w stanie przejściowym:

- panel działa tylko po HTTP, a historia energii nie jest zapisywana na dysku (Docker zakłada `data/bridge` jako root);
- **codzienna kopia zapasowa przestaje się wykonywać**, bo nowe skrypty hosta odmawiają pracy w katalogu, który należy do zwykłego użytkownika albo ma pliki z prawem zapisu dla grupy (tak rozpakowuje się archiwum z GitHuba);
- `sudo ./host/post-update.sh` i każde następne `sudo ./host/update.sh` kończą się komunikatem z poleceniami przeniesienia.

Jeśli stary skrypt już to zrobił, wykonaj przeniesienie tak samo - działa z obu stanów.

### Przeniesienie krok po kroku

Potrzebne: dostęp do konsoli hosta (SSH), ok. 10 minut przerwy w działaniu bramki, dongle podłączony jak dotąd. Zamiast `0.6.0` wpisz numer wydania, do którego przechodzisz (strona wydań na GitHubie albo komunikat „Dostępna wersja” w panelu).

```bash
STARY=~/matter2supla        # katalog dotychczasowej instalacji, np. /home/pi/matter2supla albo /opt/matter2supla
cd "$STARY" && sudo docker compose --profile usb-thread down
sudo tar -C "$STARY" -czf /root/m2s-migracja.tar.gz --exclude=data/matter/logs data config .env
```

Tylko gdy dotychczasowy katalog to `/opt/matter2supla` (np. projekt skopiowany archiwum), odsuń go:

```bash
sudo mv /opt/matter2supla /opt/matter2supla-stary && STARY=/opt/matter2supla-stary
```

Dalej, w każdym przypadku:

```bash
sudo git clone --branch v0.6.0 https://github.com/enclude/matter2supla-linux-device.git /opt/matter2supla
cd /opt/matter2supla
sudo ./host/restore.sh /root/m2s-migracja.tar.gz --with-env    # pokaże ustawienia z .env - odpowiedz: tak
sudo ./host/install.sh --lan                                   # bez --lan, jeśli panel był tylko na tym urządzeniu
```

Co robią te polecenia:

1. `docker compose --profile usb-thread down` zatrzymuje wszystkie usługi, także `otbr`, jeśli stary skrypt zdążył już podmienić pliki compose (wtedy `otbr` jest w profilu).
2. `tar` pakuje tylko dane: `data/` (kontroler Matter, sieć Thread, tożsamość SUPLA), `config/` (kanały, konto SUPLA, ustawienia panelu) i `.env`. Kod nie jest przenoszony.
3. `restore.sh` sprawdza archiwum jak każdą kopię zapasową (tylko zwykłe pliki w `data/`, `config/` i `.env`), rozkłada dane z właściwymi właścicielami i przenosi z `.env` tylko znane ustawienia ze sprawdzonymi wartościami: interfejs, port dongla, konto SUPLA, hasło panelu, `COMPOSE_FILE` (np. dodatek Bluetooth), strefę czasową. Wersji obrazów (`M2S_VERSION`) nie przenosi.
4. `install.sh` widzi istniejący `.env` i dane: dopisuje `M2S_VERSION` zgodne z pobranym wydaniem i `COMPOSE_PROFILES=usb-thread` (dongle), **nie tworzy nowej sieci Thread** („Sieć Thread już istnieje - zostaje bez zmian”), uruchamia usługi i przenosi jednostki systemd kopii zapasowej na `/opt/matter2supla`.

Sprawdzenie po przeniesieniu:

```bash
cd /opt/matter2supla
sudo docker compose ps                        # pięć usług: otbr, matter-server, mqtt, bridge, supla
sudo docker exec bridge m2s-bridge --version  # numer nowego wydania
sudo ./host/backup.sh                         # kopia w nowym katalogu działa
```

Panel jest teraz pod `https://<adres>:8099` (przeglądarka ostrzeże o certyfikacie, dopóki nie zainstalujesz urzędu bramki - [HTTPS](panel.md#https)), z tym samym hasłem co dotąd. W SUPLA Cloud bramka jest tym samym urządzeniem z tymi samymi kanałami.

Na koniec:

- **Usuń stary katalog** (zawiera sekrety, a `docker compose` uruchomione w nim działałoby na kontenerach nowej instalacji, bo mają te same nazwy): `sudo rm -rf "$STARY"`. Wcześniejsze kopie z `"$STARY"/backups` możesz najpierw przenieść: `sudo cp "$STARY"/backups/m2s-backup-*.tar.gz /opt/matter2supla/backups/`.
- Archiwum `/root/m2s-migracja.tar.gz` to dodatkowa kopia stanu sprzed przeniesienia; usuń je, gdy wszystko działa.
- Własne zmiany w konfiguracji brokera (dawniej `config/mosquitto/mosquitto.conf`) przenieś do `mosquitto/mosquitto.conf`.
- Odtwarzanie i stan początkowy z panelu są wyłączone, dopóki nie ustawisz `M2S_HOST_MAINTENANCE=1` ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone)).

!!! note "Usuwanie kanałów w SUPLA Cloud zostaje wyłączone"
    Nowe wydanie umie zgłaszać serwerowi SUPLA flagi, dzięki którym każdy kanał bramki da się usunąć w SUPLA Cloud ([Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów)). **Serwer pamięta raz przyjęte flagi na zawsze**, więc w instalacjach z wersji 0.5.x (i po imporcie z bramki ESP) łącznik ich domyślnie nie wysyła - urządzenie jest już zarejestrowane bez nich. Kanał nadal usuniesz z panelu („Usuń z SUPLA…”), a potem w Cloud. Włączenie flag to świadoma, nieodwracalna decyzja: `M2S_CHANNEL_DELETION=on` w `.env`, potem `sudo docker compose up -d bridge`.

Wycofanie przed usunięciem starego katalogu: zatrzymaj nową instalację i uruchom starą z jej danymi (nie były zmieniane):

```bash
cd /opt/matter2supla && sudo docker compose --profile usb-thread down
cd "$STARY" && sudo docker compose up -d && sudo ./host/install-backup-timer.sh daily 14
```

**Stan sprawdzenia:** przeniesienie, stary skrypt aktualizacji i wycofanie po nieudanej aktualizacji sprawdzone w kontenerze testowym (Debian 13 z systemd, Docker 26.1.5, Compose 2.26.1) na instalacjach założonych ich własnym `install.sh`: 0.5.1 i 0.2.1 sklonowane przez zwykłego użytkownika do katalogu domowego oraz 0.5.1 skopiowana przez roota do `/opt/matter2supla` bez `.git`. Tożsamość SUPLA (GUID), kanały i sieć Thread zostały bez zmian, blokada kanałów przeszła na nowy format z wyłączonymi flagami usuwania. Atrapy: dongle i border router (sieć Thread bez radia), lokalny rejestr obrazów w miejsce ghcr.io, lokalne repozytorium i wydanie zamiast GitHuba, nieistniejący serwer SUPLA. Na Raspberry Pi z prawdziwym radiem i kontem SUPLA ta droga nie była wykonywana (właściciel przeniósł swoją bramkę ręcznie).

## Cofanie

### Samoczynne - gdy aktualizacja się nie powiedzie

Jeśli po rozpoczęciu zmian cokolwiek zawiedzie (pobranie obrazów, start, restartująca się usługa, zła wersja w obrazie, przerwanie skryptu), skrypt przywraca poprzednie pliki projektu, plik `.env` i poprzednie obrazy, uruchamia usługi ponownie i kończy się błędem, wypisując, gdzie leżą kopie. Danych w `data/` i `config/` aktualizacja nie zmienia, więc nie są przy tym odtwarzane.

### Ręczne - gdy nowa wersja działa, ale chcesz wrócić

Do poprzedniego wydania:

```bash
sudo ./host/update.sh 0.2.0
```

Do obrazów sprzed ostatniej aktualizacji (także wtedy, gdy nie miały numeru wersji):

```bash
cd /opt/matter2supla
sudo tar -xzpf backups-update/m2s-project-RRRRMMDD-GGMMSS.tar.gz --no-overwrite-dir   # poprzednie pliki projektu
sudo sed -i 's|^M2S_VERSION=.*|M2S_VERSION=przed-aktualizacja|' .env
sudo docker compose up -d
```

Tag `przed-aktualizacja` wskazuje zawsze obrazy sprzed **ostatniej** aktualizacji.

Stan instalacji (parowania, sieć Thread, tożsamość SUPLA) odtwarza się tylko wtedy, gdy rzeczywiście został uszkodzony - z kopii `backups-update/m2s-backup-….tar.gz` skryptem `host/restore.sh` ([Kopia zapasowa](kopia-zapasowa.md)).

Jak wydaje się nową wersję: [Testy i wydania](../dla-rozwijajacych/rozwoj.md#wydawanie-nowej-wersji).

## Firmware urządzeń Matter

Zakładka „Ustawienia” → „Aktualizacje” w panelu pokazuje wersję firmware każdego urządzenia Matter i pozwala je zaktualizować. Korzysta z dostawcy OTA wbudowanego w kontroler `matterjs-server`. Bramka niczego nie pobiera sama: pliki firmware pobiera kontroler z rejestru DCL organizacji CSA, do `data/matter/ota`.

**Stan sprawdzenia:** polecenia `check_node_update` i `update_node` sprawdzone na kontrolerze `matterjs-server` 1.6.1 (schemat 15) w kontenerze testowym, bez urządzeń: są dostępne, a dla nieistniejącego węzła zwracają błąd 5. Ścieżka łącznika sprawdzona testami z atrapą kontrolera. **Aktualizacja prawdziwego urządzenia nie była wykonywana.**

![Panel WWW - aktualizacje urządzeń](../img/panel-aktualizacje.png)

- **Sprawdzanie.** Przycisk „Sprawdź” przy urządzeniu albo „Sprawdź wszystkie”. Łącznik pyta kontroler (`check_node_update`). Wynik to wersja dostępna w DCL, nowsza od zainstalowanej, z odnośnikiem do opisu wersji, jeśli producent go podał. Raz na dobę (pierwszy raz 15 min po starcie) łącznik sprawdza wszystkie urządzenia sam i **tylko informuje**: plakietka na zakładce i powiadomienie „aktualizacje urządzeń” ([Powiadomienia](powiadomienia.md)), raz dla każdej nowej wersji. Wyłącznik jest ten sam co dla wersji bramki: `update_check: false`.
- **Stan w jednej linii.** Obok „Sprawdź wszystkie” panel podaje liczbę dostępnych aktualizacji albo „brak nowszych wersji”. Osobno liczy urządzenia bez wyniku sprawdzenia.
- **Aktualizacja.** Przycisk „Aktualizuj” i potwierdzenie. Okno ostrzega, że urządzenie może być niedostępne przez kilka minut, a urządzenia na baterii aktualizują się wolno (do kilku godzin) i przy słabej baterii mogą przerwać. Łącznik wysyła `update_node`. Kontroler sam z siebie nie aktualizuje niczego: domyślnie nie ogłasza się urządzeniom jako dostawca i czeka na zgodę.

  ![Panel WWW - potwierdzenie aktualizacji](../img/panel-aktualizacje-potwierdzenie.png)
- **Postęp.** Kontroler nie wysyła zdarzeń o postępie. Łącznik czyta atrybuty urządzenia z klastra OTA Software Update Requestor: stan `0/42/2` (pobieranie, instalacja, oczekiwanie, wycofanie) i postęp w procentach `0/42/3`. Wersję czyta z `0/40/9` i `0/40/10`. Panel pokazuje etap i pasek postępu.
- **Wynik.** Sukces, gdy urządzenie zgłosi wersję docelową albo nowszą. Błąd, gdy:
    - urządzenie przez 15 min nie zaczęło aktualizacji,
    - po rozpoczęciu wróciło do stanu bezczynności bez nowej wersji (po 3 min),
    - było niedostępne dłużej niż 30 min,
    - zostało usunięte,
    - minęły 3 godziny.

    Wynik trafia do zwiniętej listy „Ostatnie aktualizacje” i do powiadomień. Lista rozwija się sama po nowym wyniku i wtedy, gdy ostatnia aktualizacja się nie powiodła.
- **Jedna naraz.** Łącznik nie zleci drugiej aktualizacji, dopóki trwa pierwsza. Nie zleci jej też, gdy inne urządzenie samo pobiera albo instaluje firmware.
- **Restart w trakcie.** Bieżąca aktualizacja jest zapisana w `config/device-updates.json`, więc restart łącznika jej nie gubi. Po utracie połączenia z kontrolerem łącznik czeka na powrót i dalej śledzi urządzenie: restart kontrolera nie przerywa aktualizacji po stronie urządzenia.

Pliki z własnego źródła, poza DCL (`initiate_ota_upload`), nie są obsługiwane. Kontroler przyjmuje je tylko z opcją `--enable-test-net-dcl`, która luzuje też sprawdzanie certyfikatów urządzeń.

## Firmware urządzeń Zigbee

Ta sama zakładka pokazuje urządzenia Zigbee (oznaczenie „Zigbee”). Rozwiązanie jest takie jak w Zigbee2MQTT, zbudowane na bibliotece `zigpy`: jej dostawcy plików firmware (indeksy producentów i społeczności) i jej przesyłanie pliku przez klaster OTA Upgrade (`0x0019`). Zasady są te same co dla Matter: **nic nie instaluje się samo**, aktualizacja rusza tylko po „Aktualizuj” i potwierdzeniu, naraz jedna w sieci Zigbee.

**Stan sprawdzenia:** sprawdzanie, przesyłanie, przerwanie, ponowne próby, plik właściciela i zakładka panelu sprawdzone testami (prawdziwe klasy dostawców `zigpy` z indeksem na lokalnym serwerze, atrapa urządzenia, Chromium z CSP panelu). Na bramce testowej z żarówką Zigbee (Ziggurat, ESP32-C5 po USB) sprawdzone: zapytanie urządzenia o wersję (Image Notify -> Query Next Image) i sprawdzenie wszystkich źródeł - dla tej żarówki żadne źródło nie ma pliku. **Przesyłanie pliku do prawdziwego urządzenia nie było wykonane** (brak nowszego pliku dla posiadanego urządzenia).

### Ustawienie: skąd brać pliki

Nad listą urządzeń jest przełącznik **„Sprawdzaj aktualizacje urządzeń Zigbee”** - domyślnie **wyłączony**. Wyłączony: łącznik w sprawie aktualizacji Zigbee nie łączy się z internetem; „Sprawdź” odczytuje tylko wersję z urządzenia, a plik można wgrać samemu. Po włączeniu wybierasz źródła (zapis w `config/zigbee-updates.json`):

| Źródło | Co to jest | Domyślnie |
| --- | --- | --- |
| serwery producentów | IKEA (`fw.ota.homesmart.ikea.com`, certyfikat IKEA), Ledvance (`api.update.ledvance.com`), Sonoff (`zigbee-ota.sonoff.tech`) - indeks i pliki od producenta; pytany jest tylko serwer producenta danego urządzenia | zaznaczone |
| indeks zigpy-ota | lista prowadzona przez autorów `zigpy` (z niej korzysta ZHA w Home Assistant), pliki na GitHubie | nie |
| indeks Zigbee2MQTT | `Koenkk/zigbee-OTA` - pliki zebrane przez społeczność Zigbee2MQTT, kopie na GitHubie (część z serwerów producentów) | nie |

Inni producenci nie mają serwera obsługiwanego przez `zigpy` - ich pliki są tylko w indeksach społeczności albo u producenta do pobrania ręcznie. Raz na dobę (pierwszy raz 20 min po starcie) łącznik sprawdza wszystkie urządzenia sam i tylko informuje (plakietka, powiadomienie „aktualizacje urządzeń”) - przy włączonym przełączniku i przy `update_check: true`.

### Sprawdzanie

„Sprawdź” przy urządzeniu zasilanym z sieci wysyła mu Image Notify; urządzenie odpowiada zapytaniem Query Next Image z kodem producenta, typem obrazu i bieżącą wersją pliku (`zigpy` odpowiada mu zawsze „brak obrazu” i zapamiętuje zapytanie w bazie `zigbee.db`). Urządzeniu na baterii łącznik nie wysyła nic - korzysta z ostatniego zapytania, które urządzenie samo wysłało; bez niego trzeba je obudzić przyciskiem i sprawdzić ponownie. Potem łącznik pyta wybrane źródła (indeks pobiera najwyżej raz na godzinę) i wybiera nowszą wersję dla tego producenta i typu obrazu (zgodność z wersją sprzętu, modelem i producentem, jeśli indeks je podaje). Wiersz pokazuje:

- wersję zainstalowaną (wersja pliku z zapytania urządzenia, np. `0x21116770`, oraz `sw_build_id` z klastra Basic, jeśli jest),
- dostępną wersję ze źródłem, rozmiarem, opisem zmian lub odnośnikiem (gdy indeks je podaje) i oznaczeniem „społeczność” dla indeksów społeczności,
- uwagi: kod producenta i typ obrazu, błędy źródeł (np. „indeks Zigbee2MQTT: przekroczony czas”), najnowszą znaną wersję, gdy nie jest nowsza,
- „nie obsługuje aktualizacji” dla urządzeń bez klastra OTA, a dla urządzeń na baterii ostrzeżenie, że aktualizacja trwa długo i wymaga budzenia.

Pliki z indeksów społeczności i serwerów IKEA, Ledvance i Sonoff `zigpy` pobiera już przy sprawdzaniu, żeby porównać nagłówek pliku z urządzeniem; plik z indeksu zigpy-ota dopiero przy aktualizacji. Pobrane pliki są w `data/bridge/zigbee-ota/cache` (najwyżej 64 MB, najdłużej 30 dni, bez kopii zapasowej).

### Własny plik

„Plik…” wgrywa plik OTA od producenta (`.ota`, `.zigbee`, do 5 MB). Łącznik czyta nagłówek i odrzuca plik, gdy nie jest plikiem OTA Zigbee, jest dla innego producenta, innego typu obrazu, innej wersji sprzętu, innego egzemplarza (plik z adresem IEEE) albo nie jest nowszy od zainstalowanego. Pasujący plik zostaje w `data/bridge/zigbee-ota/local` (jeden na urządzenie, prawa 0600), a wiersz pokazuje jego wersję, producenta, typ obrazu, rozmiar i tekst nagłówka. „Aktualizuj z pliku” pyta o zgodę jeszcze raz; po udanej aktualizacji plik jest usuwany. Łącznik nie sprawdza, kto przygotował plik - wgrywaj tylko pliki od producenta.

### Aktualizacja

Okno potwierdzenia podaje źródło, rozmiar i szacowany czas (urządzenie zasilane z sieci: zwykle 10-60 minut, na baterii nawet kilka godzin), ostrzega, żeby nie wyłączać zasilania urządzenia ani bramki, i że sieć Zigbee działa w tym czasie wolniej (bloki pliku mają niższy priorytet niż polecenia). Potem:

- **Postęp.** Urządzenie samo prosi o kolejne bloki pliku (`zigpy` wysyła najwyżej 50 B na blok); panel pokazuje procent, przesłane kilobajty, prędkość i szacowany czas do końca przesyłania. Po ostatnim bloku urządzenie sprawdza plik, wgrywa go i uruchamia się ponownie; `zigpy` odczytuje nową wersję i rozpoznaje urządzenie ponownie.
- **Wynik.** Sukces, gdy urządzenie potwierdzi aktualizację (Upgrade End) i zgłosi nowszą wersję. Błąd z opisem, gdy urządzenie nie zaczęło pobierać, przestało pobierać przy N%, przerwało, odrzuciło plik (np. zły podpis) albo nie przyjęło pliku (ma już tę wersję albo potrzebuje innego obrazu). Gdy cały plik został wysłany, a nowej wersji nie udało się odczytać, wynik mówi, żeby sprawdzić wersję później.
- **Odporność.** Pojedynczy brak odpowiedzi nie przerywa przesyłania: urządzenie ponawia prośbę o blok, a łącznik czeka do 60 s bez postępu (w `zigpy` domyślnie 30 s - dłużej ze względu na pudełko Zigbee w Wi-Fi, które miewa przerwy w łączu). Przerwane w połowie przesyłanie łącznik ponawia jeszcze dwa razy (po 20 s, od początku pliku); gdy sieć Zigbee przestała działać, czeka na nią do 5 minut.
- **Przerwanie.** „Przerwij” działa do końca przesyłania: łącznik kończy wysyłanie, a na kolejną prośbę o blok `zigpy` odpowiada urządzeniu ABORT - urządzenie porzuca pobrany fragment i zostaje przy dotychczasowej wersji. Po przesłaniu całego pliku przerwać się już nie da.
- **Restart łącznika w trakcie.** Działa tak samo jak przerwanie: nowy proces nie przesyła pliku, więc urządzenie dostaje ABORT i zostaje przy starej wersji. Zlecenie zapisane w `config/zigbee-updates.json` trafia po starcie do historii jako przerwane; aktualizację trzeba uruchomić ponownie (`zigpy` nie wznawia przesyłania - zaczyna od pierwszego bloku, o który poprosi urządzenie).
- **Jedna naraz.** Drugiej aktualizacji Zigbee łącznik nie zleci, dopóki trwa pierwsza (przycisk jest nieaktywny). Aktualizacja Matter może trwać w tym samym czasie - to inna sieć radiowa.

**Ta sama wersja i starsze.** Łącznik nie wysyła pliku o wersji równej zainstalowanej ani starszej. `zigpy` ma opcję wymuszenia (`force`), ale podmienia wtedy wersję w nagłówku pliku na `0xFFFFFFFE` - łącznik jej nie używa.

**Czy `zigpy` wyśle plik bez zgody?** Nie. Menedżer OTA aplikacji `zigpy` jest wyłączony (`ota.enabled: false` w `zigbee.py`), więc sam nie pyta internetu i nie rozgłasza Image Notify. Na zapytanie urządzenia o nowy obraz klaster OTA w `zigpy` zawsze odpowiada „brak obrazu”; plik idzie do urządzenia wyłącznie w trakcie `Device.update_firmware`, które łącznik wywołuje tylko po „Aktualizuj”. Encja aktualizacji biblioteki `zha` korzysta z tej samej drogi i nikt jej nie wywołuje.
