# AGENTS.md - Matter2Supla Linux

Wspólne instrukcje dla Claude, Fable, Astry i pozostałych agentów. Bramka łączy Matter (Thread i Wi-Fi) i Zigbee z kanałami jednego urządzenia SUPLA. Kod i testy opisują bieżące zachowanie. Rozbieżność z zasadami bezpieczeństwa lub decyzją właściciela zgłoś jako problem.

## Organizacja pracy

- Zacznij od `git status -sb`. Zachowaj zmiany właściciela i innych agentów. Przy diagnozie najpierw sprawdź przypuszczenie właściciela.
- Sesja główna odpowiada za plan, integrację, przegląd zmian i wynik. Do wyszukiwania, inwentaryzacji, prostych poprawek i powtarzalnych sprawdzeń wybieraj tańszy dostępny model. Złożoną diagnozę, projektowanie i decyzje o dużych skutkach zostaw sesji głównej lub mocniejszemu modelowi, np. 6.3 Astra. Uwzględnij wybór użytkownika i modele dostępne w danym narzędziu.
- Zlecaj niezależne części większej pracy równolegle. Przekaż cel, pliki do przeczytania, granice edycji i oczekiwane sprawdzenie. Przydziel rozłączne pliki. Poproś o krótki wynik z dowodami i brakami. Unikaj kosztu ponownego czytania całej historii. Małą, samodzielną poprawkę wykonaj bez dodatkowej koordynacji.
- Przed nową funkcją przeczytaj właściwe wiersze tabel „Stan realizacji” w [planie bramki](docs/dla-rozwijajacych/plan-esp-import-zigbee.md#stan-realizacji) i [planie koordynatora](docs/dla-rozwijajacych/plan-zigbee-koordynator-esp.md#stan-realizacji). Po zamknięciu punktu popraw odpowiednie tabele i `README.md`. Dokumentację aktualizuj razem z kodem.
- Małe commity po polsku, bez stopek o AI lub współautorach. Dodawaj pliki po nazwie. Przed każdym commitem obejrzyj `git diff --cached` i sprawdź prywatność, także na zrzutach. Uwzględniaj wyłącznie swój zakres. Sesja główna robi push po większym kawałku pracy. **Tag i wydanie tylko na wyraźne polecenie właściciela.**
- W raporcie rozdziel sprzęt (co, na czym i kiedy), testy z atrapami lub w kontenerze oraz rzeczy tylko napisane. Wymień istotne pominięcia. Historyczny test urządzenia nie potwierdza działania nowej wersji.

## Lokalne notatki między sesjami

- Po `git status -sb` odczytaj `.local-notes/status.md`, jeśli istnieje. Ścieżkę licz od katalogu głównego klonu. W dodatkowym drzewie pracy (`git worktree`) użyj tego samego pliku przy głównym drzewie z pierwszego wpisu `git worktree list --porcelain`. Jeżeli narzędzie nie wczytuje `AGENTS.md` automatycznie, wskaż mu oba pliki na początku sesji.
- Gdy zmieni się stan pracy, uzupełnij `.local-notes/status.md`. Zapisz datę, decyzje właściciela, wyniki sprawdzeń i otwarte sprawy potrzebne kolejnej sesji. Przed zapisem przeczytaj plik ponownie i zachowaj bieżące wpisy innych agentów. Podaj gałąź lub commit, gdy wynik zależy od wersji. Jeśli pliku brakuje, utwórz go przy pierwszej aktualizacji.
- `.local-notes/` jest ignorowany przez Git i dostępny w tym lokalnym klonie. Wspólne notatki zapisuj bez sekretów i z symbolami zamiast danych instalacji. Dane instalacji pozostają w oddzielnych prywatnych notatkach właściciela.
- Trwałe informacje dla użytkowników i rozwijających zapisuj w `README.md` i `docs/`. Stan lokalnej instalacji oraz informacje do przekazania kolejnej sesji zapisuj w `.local-notes/`.

## Granice zmian

- Repozytorium jest publiczne. W plikach i zrzutach używaj symboli, np. `<adres-rpi>`, `<nazwa-hosta-rpi>`, `<klucz-ssh>`, `svrXX`, `<e-mail-konta>`. Dotyczy też sieci Wi-Fi i Thread, numerów seryjnych i adresów IEEE. Dane instalacji pobieraj z prywatnych notatek właściciela, a gdy ich brak, zapytaj.
- Nigdy nie publikuj haseł, tokenów, datasetu Thread, fabric (`data/matter`), GUID/AUTHKEY SUPLA, kodów parowania ani kluczy Zigbee. Strona `/dev` ukrywa dane w łączniku (`redact.py`) przed przekazaniem do przeglądarki. Dane wysyła przeglądarka.
- **Nie zmieniaj typu kanału pod użytym numerem.** Nowy numer to najwyższy dotąd użyty + 1, także po usuniętych. Zachowaj blokadę `config/supla/channels.lock.json`. Nie przydzielaj kanałów na zapas ani na próbę. Przyjętych flag usuwania SUPLA nie cofa. Zmiana flag wymaga decyzji właściciela.
- **Nie otwieraj zajętego portu szeregowego**, także w kontenerze. Przed pracą z radiem przeczytaj [zasady portów](docs/dla-rozwijajacych/pulapki.md#thread-porty-sprzęt). Nie instaluj `matter-ble-proxy` na Windows właściciela. Aktualizacje urządzeń tylko na żądanie, bez `force`, tej samej lub starszej wersji.
- Nie kopiuj ani nie odtwarzaj kodu wycofanego projektu `krzychunh/Matter2Supla` ani części Zigbee biblioteki Z2S. Licencja projektu GPL-2.0-or-later. Nowe źródła mają nagłówki `SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>` i `SPDX-License-Identifier: GPL-2.0-or-later`.

## Bezpieczeństwo hosta

Pełny [model bezpieczeństwa](docs/informacje/bezpieczenstwo.md) obowiązuje przy każdej zmianie.

- Kod w `/opt/matter2supla` należy do roota, bez zapisu dla grupy i innych. Wadliwa instalacja wymaga nowego klonu i `host/restore.sh`. Nie przywracaj `--fix-owner`.
- Łącznik (uid 1000), `config/` i dane łącznika są niezaufane. Wymiana plików hosta z `config/` wyłącznie przez `host/lib-safe-io.py`. Bez dostępu łącznika do Dockera i bez uprawnień jądra dla `bridge`, `supla`, `mqtt`.
- REST OTBR, WebSocket kontrolera Matter i MQTT pozostają na `127.0.0.1`. Panel bez hasła tylko do podglądu, pierwsze hasło z pętli zwrotnej. Pudełka sieciowe wyłącznie przez HTTPS/TLS z przypiętym odciskiem certyfikatu.
- Zlecenia hosta współdzielą `logs/host.lock`. Kopie działają zawsze. Odtworzenie, reset i import ESP z panelu wymagają `M2S_HOST_MAINTENANCE=1`, aktualizacja `M2S_PANEL_UPDATE=1` (tylko najnowsze wydanie, tylko w górę).

## Pierwsza instalacja

- Utrzymuj zgodność [kreatora WWW](docs/pierwsze-kroki/instalacja-www.md) i [terminala](docs/pierwsze-kroki/instalacja.md). Skrypt `install.sh` pobiera wersję, `host/wizard.sh` zbiera lub przyjmuje opcje, a `host/install.sh` konfiguruje host. Po zmianie pytań sprawdź też tryb `--yes`, ponowne uruchomienie na istniejącej instalacji i generatory zrzutów.
- `--web` uruchamia tymczasowy instalator HTTPS tylko na świeżym hoście. Oddziel proces WWW bez uprawnień od wykonawcy. Wykonawca sprawdza sesję, opcje i tożsamość wykrytych portów. Nie przekazuj z przeglądarki poleceń, ścieżek, adresów obrazów ani dowolnych argumentów skryptu. Kod jednorazowy wyświetlaj tylko w terminalu, sekrety przekazuj potokiem.
- Odczyt firmware wykonuj świadomie, tylko na wolnych portach. Po przygotowaniu obrazu w tej samej sesji ROM pokaż stan pamięci i wymagaj osobnego `WGRYWAJ` dla każdej płytki. Sprawdź odmowę, zmianę płytki i utratę połączenia. `--yes` nie programuje płytek.
- Przy pierwszej instalacji pytaj niezależnie o Matter2Supla ESP i źródło Zigbee. Importuj najpierw `.m2s`, potem Z2S lub Zigbee2MQTT. Same nazwy z Zigbee mogą zablokować import ESP. Wybór źródła i otwarcie odnośnika `#start-…` nie stanowią zgody na import, odtwarzanie ani zmianę sieci. Pliki obsługują istniejące formularze zwykłego panelu.

## Pomiary Zigbee

- Przy porównaniu C5 zapisuj wersję i wariant firmware, czas od startu, liczbę sesji ZNCP, dostępność urządzeń i odpowiedzi HTTPS. Wykorzystaj zwykły ruch i porównywalne przedziały. Liczniki porównuj tylko w obrębie jednego uruchomienia. [Wyniki i definicje](docs/dla-rozwijajacych/plan-zigbee-koordynator-esp.md#priorytet-zigbee-na-c5).
- Decyzja właściciela z 2026-12-20. Nie stosuj progu 1% APS jako kryterium powodzenia. Rozróżniaj przerwane próby radiowe, błędy APS, ponowienia i końcowy wynik polecenia. Jeśli liczniki nie potwierdzają wykonania polecenia, zaznacz to w raporcie. Wariant C5 z dynamicznym priorytetem TX i Wi-Fi 5 GHz jest eksperymentalny. Zwykłe wydanie nie przełącza na niego urządzeń.

## Gdzie czytać i jak sprawdzać

Dobierz sprawdzenie do zmiany. Najpierw uruchom testy zmienianego obszaru. WSL2 nadaje się do kodu i atrap, a stos z radiem wymaga Linuksa w LAN.

| Obszar | Źródła i sprawdzenie |
| --- | --- |
| Łącznik i panel | [Mapa modułów](docs/dla-rozwijajacych/architektura.md), [pułapki integracji](docs/dla-rozwijajacych/pulapki.md), [tematy MQTT](docs/dla-rozwijajacych/tematy-mqtt.md). Python 3.11+, z Zigbee 3.12. Z `bridge/` uruchamiaj kolejno `/tmp/m2s-venv/bin/pytest` i `/tmp/m2s-venv-zigbee/bin/pytest`. Jedna sesja pytest naraz. [Chromium i broker](docs/dla-rozwijajacych/rozwoj.md). |
| Dokumentacja | [Styl, budowa i zrzuty](docs/dla-rozwijajacych/dokumentacja.md). Po polsku, zwykłe łączniki `-` także w kodzie. Z `docs/` do plików poza nim pełny URL GitHuba. `NO_MKDOCS_2_WARNING=true /tmp/m2s-docs-venv/bin/mkdocs build --strict -d /tmp/m2s-site`. |
| Host i Compose | Testy skryptów w drzewach w `/tmp` z atrapami, nigdy jako prawdziwy root na komputerze deweloperskim. `bridge/tests/test_host_scripts.py`, `test_wizard.py`. `INFRA_IF=eth0 docker compose config -q` dla bazy i dodatków z profilem i bez. |
| Instalator WWW | `host/web-installer.*`, `host/lib-web-setup.py`, `host/flash-usb.py`. Z `bridge/` uruchom `pytest tests/test_web_installer.py tests/test_first_start_browser.py tests/test_flash_usb.py tests/test_wizard.py` z Playwright i Chromium. Sprawdź, czy testy przeglądarkowe się wykonały. Zrzuty obu kreatorów odświeżaj [na atrapach](docs/dla-rozwijajacych/dokumentacja.md#zrzuty-kreatora-instalacji), także w szerokości telefonu. |
| SUPLA | `supla-device/extensions/` w lokalnym kontenerze z brokerem. Rejestracja wyłącznie na osobnym urządzeniu testowym, nigdy na produkcyjnym GUID. |
| Firmware i wgrywanie | [Kontrakt radia](radio-firmware/README.md), [strona wgrywania](webflasher/README.md). `radio-firmware/thread-br/test/run-host-tests.sh`, `radio-firmware/build-docker.sh /tmp/m2s-firmware`. Pełna budowa i weryfikacja w [firmware.yml](.github/workflows/firmware.yml). |

## Publikacja wydania

- Po wyraźnym zleceniu wydania zastosuj [procedurę wydania](docs/dla-rozwijajacych/rozwoj.md#wydawanie-nowej-wersji). Uzgodnij numer w `bridge/pyproject.toml`, `bridge/src/m2s_bridge/__init__.py`, `docs/wydania/vX.Y.Z.md`, `mkdocs.yml` i odnośnikach w instrukcjach. W przykładach stabilnego instalatora stosuj `--web` bez `--edge`.
- Po wypchnięciu sprawdź zgodność commitu i tagu, publikację GitHub Release, oba obrazy dla amd64 i arm64, zestaw firmware z `firmware.json` oraz działające odnośniki GitHub Pages. Wydanie projektu i wdrożenie na sprzęcie to osobne czynności.
- Przy przekazywaniu [firmware C5 i C6](docs/pierwsze-kroki/sprzet.md#który-firmware-wybrać) rozdziel pierwsze wgranie, OTA i radio Thread USB (`ot_rcp`). Porównaj `firmware.json` i sumy SHA-256 z wydaniem. Dla pary obrazów sprawdź układ, minimalną rewizję, rolę, wersję i zgodność aplikacji w partycji `ota_0` z plikiem OTA. Kompilacje XIAO i Z2M opisz osobno, z wymaganiami dotyczącymi anteny i pasma Wi-Fi.

## Wdrożenie

**RPi tylko na polecenie właściciela.** Reset fabryczny wymaga odrębnego wyraźnego polecenia. Nie ruszaj bramki ESP bez prośby. Nie ustalaj samodzielnie klucza podpisu OTA ani założeń o innych routerach Thread.

Wydania obsługuje `sudo ./host/update.sh` (sprawdź [migrację starszych instalacji](docs/instrukcja/aktualizacje.md)). Dla wersji `main` z obrazami `edge`:

1. Ustal bieżące wersje, dostępność urządzeń i stan SUPLA. Wykonaj `host/backup.sh` na hoście. Potwierdź sukces budowy obrazów w `docker.yml` dla wdrażanej rewizji. Commit wyłącznie dokumentacyjny zwykle nie buduje obrazów.
2. Przed pobraniem otaguj działające obrazy `bridge` i `supla` jako `:rollback-<poprzedni-commit>` w ich repozytoriach. Po `docker compose pull bridge supla` sprawdź etykietę `org.opencontainers.image.revision` obu obrazów.
3. Przenieś kod z prawami 0644/0755. Użyj `git -c tar.umask=0022 archive <commit> | ssh <host> "umask 022; tar -x --no-same-permissions --no-overwrite-dir -C /opt/matter2supla"`. Sprawdź wynik obu stron potoku, właściciela kodu (root), `.env` (root, 0600) i `config/` (uid 1000).
4. Na hoście wykonaj `sudo ./host/post-update.sh`, sprawdź `docker compose config -q` i uruchom zaktualizowane usługi przez `docker compose up -d --pull never`. Sprawdź rewizje, dziennik łącznika, panel HTTPS, rejestrację SUPLA bez konfliktu i dostępność urządzeń względem stanu sprzed operacji.
