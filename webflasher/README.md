# Webflasher - wgrywanie firmware radia z przeglądarki

Strona, z której przeglądarka (Chrome albo Edge na komputerze) wgrywa firmware radia na płytkę ESP32 przez Web Serial, z konsolą płytki, zgłoszeniami diagnostycznymi i podglądem konsoli na żywo. Publiczna instancja: <https://matter2supla.zjawa.tech>. Wzorem jest strona wgrywania wersji ESP (`matter2supla-esp/webflasher`, ten sam autor i licencja); część kodu (konsola, usługa zgłoszeń, podgląd) jest stamtąd przeniesiona i dopasowana.

## Co jest na stronie

**Instalacja** (`site/index.html`, `site/flasher.js`, `site/fw.js`) - najpierw rodzaj radia, potem sposób podłączenia; wybór jest w adresie (`#thread`, `#pudelko`, `#pudelko-zigbee`, `#zigbee`), więc dokumentacja linkuje wprost do sekcji:

| Wybór | Firmware | Manifest (w `firmware/current/`) | Układy |
| --- | --- | --- | --- |
| Radio Thread - dongle USB | `ot_rcp` z ESP-IDF bez zmian | `manifest-ot-rcp.json` | ESP32-C5, C6, H2; wariant UART (mostek USB-UART, 460800 bodów) i USB (USB Serial/JTAG), wybierany przez ESP Web Tools według gniazda (`serialType`) |
| Radio Thread - pudełko radiowe Wi-Fi | `radio-firmware/thread-br`, rodzaj `thread-br` | `manifest-thread-br.json` (Improv, pytanie o kasowanie) | ESP32-C6, C5 |
| Radio Zigbee - pudełko Zigbee Wi-Fi | `radio-firmware/thread-br`, rodzaj `zigbee-ncp` (koordynator Zigbee na płytce, esp-zigbee-lib) | `manifest-zigbee-ncp.json` (Improv, pytanie o kasowanie) | ESP32-C5, C6 |
| Radio Zigbee - dongle USB | ten sam `ot_rcp` (stos Zigbee to Ziggurat na serwerze) | `manifest-ot-rcp-zigbee.json` - te same obrazy, inna nazwa w okienku | jak dongle Thread |

**Pudełko Zigbee z samym radiem (rodzaj `zigbee-rcp`) wycofane ze strony 2026-12-18; od tego samego dnia jego miejsce zajmuje pudełko z koordynatorem (`zigbee-ncp`)** - z wyboru na stronie instalacji i z przycisków wgrania na `/dev`. Powód: przez Wi-Fi steruje urządzeniami zasilanymi z sieci, ale urządzeń na baterii nie da się przez nie sparować, łącze zrywa się przy parowaniu, a aktualizacja pudełka przy aktywnej sesji Spinel nie przechodziła. Budowa, manifest `manifest-zigbee-rcp.json` i `firmware_tool.py verify` zostają bez zmian (pliki są na liście wszystkich plików na `/dev`, m.in. obrazy `-ota` dla już używanych pudełek).

Przy każdym przycisku jest wersja i kanał (wydanie albo wersja rozwojowa), a pod nim lista plików z rozmiarem, sumą SHA-256 i - dla obrazów `-ota` - numerem bezpieczeństwa (anti-rollback). Sekcja „Co dalej” mówi, co zrobić w panelu bramki: zakładka „Radia”, „Przejmij” i porównanie odcisku certyfikatu z konsolą, a przy ponownym przejęciu po resecie - przepisanie odcisku z konsoli (bramka tego wymaga). Przycisk instalacji pojawia się dopiero, gdy strona sprawdzi, że manifest odpowiada i wskazuje wyłącznie obrazy ze spisu kanału (`site/fw.js`, `manifestReady`); do tego czasu, a także gdy kanał nie ma któregoś firmware, w jego miejscu stoi nieaktywny przycisk „... - jeszcze nieopublikowane”. Tak samo na `/dev`.

**Konsola** (`site/konsola.html`, `site/console.js`) - konsola szeregowa przez Web Serial (115200 albo 460800 bodów; otwarcie portu zwalnia DTR i RTS, żeby płytka nie została w resecie ani w trybie wgrywania; reset impulsem RTS), polecenia pudełka z historią, zapis do pliku, **„Ustaw Wi-Fi”** dla pudełka (formularz: najpierw `status` sprawdza, że to pudełko, potem polecenie `wifi` z tymi samymi zasadami cudzysłowów co `host/lib-radio-box.py`, wynik i odcisk certyfikatu z `status` ze wskazówką do zakładki „Radia”), **„Wyślij do nas”** (zgłoszenie) i **„Udostępnij podgląd na żywo”** (link do `podglad.html#<id>`, tylko do odczytu). Hasło Wi-Fi, klucz sieci Thread, PSKc i dataset są usuwane z każdego wiersza, zanim trafi do pamięci strony (`site/redact.js`, test: `node webflasher/test/redact-test.js`, workflow `webflasher.yml`), więc nie ma ich ani na ekranie, ani w pliku, zgłoszeniu czy podglądzie - także przy wyłączonej anonimizacji. Pozostałe ukrywanie (nazwy sieci, adresy, identyfikatory) domyślnie włączone; zasady w [Dane diagnostyczne](https://enclude.github.io/matter2supla-linux-device/informacje/dane-diagnostyczne/).

**`/dev`** (`site/dev.html`, `site/dev.js`, adres bez rozszerzenia, `noindex`) - dla rozwijających i testujących:

- porównanie kanałów: wersja, commit (odnośnik do GitHuba), data budowy, ESP-IDF, numery bezpieczeństwa, podpis,
- stan automatu na serwerze (`firmware/automat.json`, niżej): automat starszy niż repozytorium, nieudana albo trwająca budowa wersji rozwojowej, brak sygnału od automatu,
- wgranie z wybranego kanału (`dev-manifest-*.json`, zawsze z pytaniem o kasowanie),
- wszystkie pliki kanału z sumami, `firmware.json` i `SHA256SUMS`,
- konsola z dodatkowym przyciskiem „Tryb wgrywania” (sekwencja DTR/RTS jak w esptool) i prędkością 921600,
- **zestaw diagnostyczny pudełka**: strona wysyła po kolei polecenia tylko do odczytu (`status`, w pudełku Thread także `ot state`, liczniki MAC, tabele, `netdata`, adresy), składa odpowiedzi w raport z ukrytymi danymi, pokazuje podgląd i pozwala go pobrać albo wysłać.

Panel bramki na Linuksie ma własną stronę `/dev` (dane diagnostyczne bramki, zrzut urządzenia, podgląd dzienników na żywo; `bridge/src/m2s_bridge/dev_report.py`, `redact.py`, `web_dev.html`). Usługa zgłoszeń przyjmuje z niej zgłoszenia z innego pochodzenia (CORS) ze znacznikiem `=== Matter2Supla Linux: dane diagnostyczne ===`. Podgląd na żywo z panelu też idzie z innego pochodzenia: `send` i `end` mają CORS `*` (także `X-Live-Key` w odpowiedzi `OPTIONS`), odczyt podglądu (`view`) zostaje bez CORS.

Wygląd jak dokumentacja (`docs/css/m2s.css`); kroje i ikona z `docs/wspolne/` (adres `wspolne/`). Strona nie ładuje niczego z innych serwerów i nie ma statystyk. ESP Web Tools (przypięta 10.5.2) pochodzi z npm ze sprawdzeniem sumy i leży w obrazie (`ewt/`). Nagłówki nginx: CSP `default-src 'self'` bez skryptów w treści, `frame-ancestors 'none'`, `nosniff`, `no-referrer`.

Celowo nie ma: przeglądarki i edytora kopii `.m2s`, licznika bramek (bramka Linux się nie zgłasza) i wszystkiego, co dotyczy firmware bramki ESP32-S3.

## Skąd strona bierze firmware

Firmware nie jest częścią obrazu strony. Leży w katalogu `FIRMWARE_DIR` (domyślnie `webflasher/firmware/`), podłączonym do nginx tylko do odczytu:

```text
firmware/
  releases/stable-v0.6.0-20261218.../   zestaw: obrazy, partitions-*.csv, firmware.json, SHA256SUMS, manifesty
  releases/edge-v0.5.1-240-g.../
  stable -> releases/stable-...         wydanie (najnowsze wydanie na GitHubie, które ma firmware)
  edge   -> releases/edge-...           wersja rozwojowa (gałąź main)
  current -> stable                     strona główna; dopóki żadne wydanie nie ma firmware: current -> edge
```

Dowiązania są podmieniane atomowo (`firmware_tool.py install`), na kanał zostają dwa ostatnie zestawy. Stare adresy (`firmware/manifest.json`, `firmware/ot_rcp-*.bin`, `firmware/ot-rcp/...`, `firmware/thread-br/...`) nginx kieruje wewnętrznie do `current/`.

**Spis `firmware.json`** (`firmware_tool.py assemble`): wersja, commit, kanał, czas budowy, ESP-IDF, podpis, a dla każdego pliku rodzaj, układ, wariant, typ (`full`, `ota`, `partitions`), rozmiar, SHA-256 oraz dla obrazów pudełka wersja aplikacji, nazwa projektu i numer bezpieczeństwa odczytane z samego obrazu. `verify` sprawdza każdy plik: nazwę (tylko znane wzorce), rozmiar, sumę, nagłówek obrazu ESP i identyfikator układu (scalony obraz pod adresem bootloadera danego układu), opis aplikacji (`esp_app_desc_t`: projekt `m2s_thread_br`/`m2s_zigbee_ncp`/`m2s_zigbee_rcp`, wersja równa wersji zestawu) i rekord `M2SV` z numerem bezpieczeństwa w obrazie OTA.

### Wydanie (kanał stable)

1. Tag `vX.Y.Z` uruchamia `.github/workflows/firmware.yml`: `build-all.sh` w obrazie ESP-IDF przypiętym skrótem (`idf-image.txt`) buduje `ot_rcp` (sześć obrazów) i trzy rodzaje pudełka (`thread-br`, `zigbee-ncp`, `zigbee-rcp`) dla C6 i C5 z wersją równą tagowi, `firmware_tool.py verify` sprawdza zestaw, a zadanie `release` dołącza pliki do wydania (tworzy je `docker.yml`; `firmware.yml` czeka na nie do 100 minut) i sprawdza, że `firmware.json` ma wersję tagu.
2. `auto-update.sh` na serwerze strony co 10 minut pobiera `releases/latest/download/firmware.json`; przy nowej wersji `fetch-release.sh` pobiera pliki ze spisu, sprawdza `SHA256SUMS` i cały zestaw (`verify`) wdrożoną kopią `firmware_tool.py` i podmienia kanał `stable`.

Wydania sprzed tego workflow nie mają plików firmware (`firmware.json` zwraca 404) - wtedy kanał `stable` jest pusty, a strona główna pokazuje wersję rozwojową.

### Wersja rozwojowa (kanał edge)

`update-edge.sh` (z `auto-update.sh`) trzyma na serwerze strony klon publicznego repozytorium bez plików (`git clone --bare --filter=blob:none`, tylko HTTPS, bez kluczy i tokenów, z kontrolą adresu repozytorium) i co 10 minut sprawdza ostatni commit gałęzi `main`, który zmienił firmware (`radio-firmware/` i skrypty budowy - lista `FW_PATHS`, ta sama w `fw-version.sh` i w filtrze `paths` workflow). Gdy jest nowy, wypakowuje go (`git archive`) i buduje `build-all.sh` w kontenerze: bez uprawnień poza `CHOWN` i `DAC_OVERRIDE`, z `no-new-privileges`, limitem procesów, 4 procesorów i 3 GB pamięci, z kodem tylko do odczytu. Wynik sprawdza i instaluje wdrożona kopia `firmware_tool.py`, a nie kod z budowanego commitu. Dziennik: `webflasher/logs/edge-<commit>.log` (5 ostatnich). Nieudana budowa albo zestaw odrzucony przy sprawdzeniu (`firmware_tool.py install`) nie są ponawiane dla tego samego commitu, dopóki nie zmieni się wdrożona kopia automatu: znacznik `state/edge-failed` to commit i odcisk plików automatu (`automat_id` w `lib-repo.sh`), więc ponowienie następuje po nowym commicie z firmware albo po ręcznym wdrożeniu automatu (ręcznie od razu: `./update-edge.sh --force`). To samo dla wydania (`state/stable-failed`). Do 2026-12-18 odrzucenie przy sprawdzeniu nie zapisywało znacznika i ten sam commit był budowany co 40 minut (test: `webflasher/test/automat-test.sh`). Wersja to `git describe --tags --always` tego commitu, np. `v0.5.1-238-gdf0b002`.

Dlaczego nie wydanie wstępne „edge” na GitHubie: strona wersji ESP takiego nie robi, artefakty Actions wymagają tokenu do pobrania, osobna gałąź z obrazami powiększałaby każdy klon, a pakiety w GHCR są domyślnie prywatne (zmiana widoczności to decyzja właściciela). Budowa `ot_rcp` na serwerze strony to też praktyka strony ESP. Push do `main` uruchamia `firmware.yml` tylko jako sprawdzenie budowy (artefakt w Actions), bez publikacji.

### Podpis

Obrazy są **niepodpisane**: klucza podpisu obrazów OTA pudełka jeszcze nie ma (decyzja właściciela). Pudełko przyjmuje przez sieć tylko obraz swojego rodzaju i układu, z numerem bezpieczeństwa nie niższym niż obecny. Po wprowadzeniu podpisu `version.txt` pudełka ma końcówkę ` signed`, a `firmware.json` pole `signed: true`.

## Automatyczne wdrażanie strony

Zmiana w `main` dochodzi na stronę bez ręcznych kroków. Serwer strony jest w sieci prywatnej, więc wszystko działa na zasadzie pobierania przez serwer (bez dostępu z zewnątrz i bez sekretów na GitHubie); `auto-update.sh` z crona co 10 minut robi po kolei:

| Krok | Co sprawdza | Co robi | Ile trwa |
| --- | --- | --- | --- |
| `update-page.sh` | ostatni commit `main` zmieniający `webflasher/site/`, `nginx.conf`, `Dockerfile`, `Dockerfile.dockerignore`, `diag/`, `docs/wspolne/` | wypakowuje ten commit, buduje obrazy strony i `diag` (`docker compose build` z wdrożonym `docker-compose.yml`, kontekst = wypakowany commit), restartuje kontenery, sprawdza odpowiedź strony i `/api/diag`; przy błędzie wraca do obrazów `:poprzednia` | ok. 1 min |
| wydanie | `releases/latest/download/firmware.json` | `fetch-release.sh` | ok. 1 min |
| `update-edge.sh` | ostatni commit `main` zmieniający firmware | budowa firmware w kontenerze ESP-IDF | ok. 30 min |

Zmiana strony jest więc publicznie widoczna najpóźniej ok. 11 minut po wypchnięciu do `main`, zmiana firmware - ok. 40 minut. Dziennik: `/var/log/matter2supla-webflasher.log` (wpisy tylko przy zmianach i błędach), szczegóły budów w `webflasher/logs/`, stan (wdrożone commity, nieudane próby) w `webflasher/state/`.

**Granica zaufania.** Z repozytorium pochodzi wyłącznie treść obrazów i firmware; budowy idą w kontenerach (BuildKit, kontener ESP-IDF bez uprawnień). Polecenia wykonywane na serwerze jako root - `docker-compose.yml` (porty, wolumeny, ograniczenia kontenerów: tylko do odczytu, `cap_drop: ALL` z minimum dla nginx, `no-new-privileges`) i skrypty automatu (`HOST_FILES` w `lib-repo.sh`: także `build-all.sh` i `firmware_tool.py`) - są brane z wdrożonej kopii, nie z repozytorium. Nadpisanie gałęzi `main` (np. przejęte konto) daje więc najwyżej inną treść strony i firmware, a nie wykonanie poleceń na serwerze. Zmian tych plików automat nigdy nie wdraża sam; wdraża się je ręcznie (niżej).

**Automat starszy niż repozytorium.** `update-page.sh` w każdym cyklu porównuje wdrożone pliki automatu z gałęzią `main` (identyfikatory blobów, bez pobierania plików). Dopóki się różnią: w dzienniku raz na dobę wpis `UWAGA: automat na serwerze starszy niż repozytorium od <czas> (pliki: ...)`, a strona `/dev` pokazuje czerwoną ramkę z listą plików. Stan dla strony to `firmware/automat.json` (publiczny: tylko nazwy plików automatu, skróty commitów i czasy; zapisuje go `write_status` w `lib-repo.sh`, także przy budowie edge). Po ręcznym wdrożeniu wpis i ramka znikają same w następnym cyklu.

**Wstrzymanie:** `touch <katalog>/webflasher/state/pause` (wznowienie: `rm` tego pliku). **Powrót strony do poprzedniej wersji:** `touch state/pause`, potem `docker tag matter2supla-webflasher:poprzednia matter2supla-webflasher:local`, to samo dla `matter2supla-webflasher-diag`, i `docker compose up -d --no-build`. **Powrót firmware:** dowiązanie kanału (`firmware/edge`, `firmware/stable`) na poprzedni katalog w `firmware/releases/`. Ponowienie nieudanej budowy: `./update-page.sh --force` albo `./update-edge.sh --force`. Dane usługi `diag` (wolumen `diag-data`) i katalog firmware przeżywają każdą aktualizację.

Dlaczego nie obraz budowany w GitHub Actions i pobierany z GHCR: nowe pakiety w GHCR na koncie użytkownika są domyślnie prywatne (zmiana widoczności to krok właściciela), a granica zaufania jest ta sama - obraz z CI też zawiera dowolny kod z `main`, a o tym, co wolno kontenerowi, decyduje wdrożony `docker-compose.yml`. Jeśli właściciel zechce, `update-page.sh` można zastąpić pobieraniem obrazu `ghcr.io/...` po skrócie - reszta automatu się nie zmienia.

## Zgłoszenia diagnostyczne i podgląd na żywo

Usługa `diag` (`diag/diag_server.py`, sama biblioteka standardowa Pythona, kontener tylko do odczytu, bez uprawnień, użytkownik 65534) za nginx:

| Adres | Limit nginx | Usługa |
| --- | --- | --- |
| `POST /api/diag` | 6 na minutę (seria 5), 600 KB, bez dziennika dostępu, CORS `*` | zwykły tekst ze znacznikiem w pierwszych 4 KB, najwyżej 512 KB, 30 na godzinę, nazwa pliku nadawana przez usługę, plik 0600; 1000 plików i 200 MB łącznie, usuwanie po 90 dniach |
| `POST /api/live/send`, `/api/live/end`, `GET /api/live/view/<id>` | 600 na minutę (seria 60), 100 KB, bez dziennika dostępu; CORS `*` tylko dla `send` i `end` (bez ciasteczek, `X-Live-Key` dozwolony) | sesje tylko w pamięci: najwyżej 5 naraz, 20 nowych na godzinę, 512 KB tekstu, 2 h, znika 10 min po ostatnim fragmencie; identyfikator podglądu to skrót klucza nadawcy (klucz zostaje w przeglądarce) |

Przeglądarka zgłoszeń: osobny serwer nginx w tym samym kontenerze, port `DIAG_VIEW_PORT` (domyślnie 3005), dostęp tylko z adresów prywatnych (`allow` 10/8, 172.16/12, 192.168/16, pętla zwrotna, fc00::/7), lista katalogu i pliki jako `text/plain`, CSP `default-src 'none'`. Nie podpinać go pod serwer pośredniczący. Dziennik usługi nie zawiera adresów klientów ani identyfikatorów podglądu.

## Pliki

| Plik | Rola |
| --- | --- |
| `site/` | strona (HTML, CSS, JS bez kroku budowy) |
| `nginx.conf`, `Dockerfile`, `Dockerfile.dockerignore`, `docker-compose.yml` | obraz strony (nginx + ESP Web Tools), usługa `diag` |
| `diag/` | usługa zgłoszeń i podglądu |
| `idf-image.txt` | obraz ESP-IDF przypięty skrótem - jedno miejsce dla CI i serwera |
| `build-firmware.sh` | budowa `ot_rcp` (trzy układy, dwa warianty) |
| `build-inside.sh`, `build-all.sh` | cały zestaw w kontenerze ESP-IDF (CI i serwer) |
| `firmware_tool.py` | `assemble`, `verify`, `install`, odczyt pól spisu |
| `fw-version.sh` | wersja do budów ręcznych: `git describe` ostatniego commitu z firmware |
| `auto-update.sh`, `update-page.sh`, `fetch-release.sh`, `update-edge.sh`, `lib-repo.sh` | automat na serwerze strony |
| `pack.sh` | paczka do wdrożenia (`webflasher/` i `docs/wspolne/`) |

## Uruchomienie u siebie

```bash
cd webflasher
docker compose up -d --build                  # strona na :3001, przeglądarka zgłoszeń na :3005
./auto-update.sh                              # strona z main, wydanie (jeśli ma firmware) i pierwsza budowa edge (ok. 30 min, obraz ESP-IDF ok. 12 GB)
```

Web Serial działa tylko przez HTTPS (wyjątek: `http://localhost`). Bez sieci i budowy można wgrać własny zestaw: `build-all.sh <repozytorium> <pusty-katalog> <wersja>` i `firmware_tool.py install --src <katalog> --root firmware --channel edge`.

## Wdrożenie na serwerze strony

Układ na serwerze: `<katalog>/webflasher/` (ten katalog), `<katalog>/docs/wspolne/`, `<katalog>/edge-src/` (klon do budów), firmware w `<katalog>/webflasher/firmware/`, stan automatu w `<katalog>/webflasher/state/`. Ręcznie wdraża się tylko pierwsza instalacja i zmiany skryptów automatu lub `docker-compose.yml`; zmiany strony i firmware przychodzą same. Potrzebne: Docker z compose v2, `git`, `curl`, `flock`, `python3`.

```bash
# na komputerze z repozytorium (zatwierdzone zmiany)
./webflasher/pack.sh > /tmp/m2s-webflasher.tar
scp /tmp/m2s-webflasher.tar root@<host-strony>:/tmp/

# na serwerze strony
tar -czf /root/m2s-webflasher-przed-$(date +%Y%m%d%H%M).tgz -C /opt <katalog>   # kopia
docker tag matter2supla-webflasher:local matter2supla-webflasher:poprzednia
tar -xf /tmp/m2s-webflasher.tar -C <katalog>
cd <katalog>/webflasher && docker compose up -d --build
./auto-update.sh                                                    # pierwsze wypełnienie firmware
echo '*/10 * * * * root <katalog>/webflasher/auto-update.sh >> /var/log/matter2supla-webflasher.log 2>&1' > /etc/cron.d/matter2supla-webflasher
```

**Kiedy wdrażać ręcznie (lista kontrolna):**

- [ ] zmiana któregokolwiek pliku z `HOST_FILES` (`docker-compose.yml`, `auto-update.sh`, `update-page.sh`, `update-edge.sh`, `lib-repo.sh`, `fetch-release.sh`, `build-all.sh`, `firmware_tool.py`) - przypomni o tym dziennik i `/dev`, ale nie czekaj na przypomnienie,
- [ ] **nowy rodzaj firmware** (nowy wzorzec nazwy, projekt albo manifest w `firmware_tool.py`): bez ręcznego wdrożenia nowego `firmware_tool.py` budowa edge przechodzi, ale wdrożona kopia odrzuca zestaw (`niedozwolona albo powtórzona nazwa pliku ...`) i strona zostaje na starym zestawie - tak było 2026-12-18 z `zigbee-ncp`; wdrożyć zaraz po wypchnięciu takiej zmiany,
- [ ] po wdrożeniu: `./auto-update.sh` (albo poczekać na cron) i sprawdzenie, że `firmware/edge/firmware.json` ma nowy commit, a `firmware/automat.json` - puste `outdated` i `edge_failed: null`.

Sprawdzenie: `curl -s http://localhost:3001/firmware/current/firmware.json`, `curl -sI http://localhost:3001/dev`, `curl -s -X POST --data-binary 'x' http://localhost:3001/api/diag` (oczekiwane 400 „to nie są dane diagnostyczne”), `curl -sI http://localhost:3005/` z sieci lokalnej. Zmiana skryptów automatu albo `docker-compose.yml`: kopia (`tar -czf /root/m2s-webflasher-przed-<czas>.tgz ...` jak wyżej), `touch state/pause`, nowa paczka z `pack.sh` (z commitu wypchniętego do `main` - inaczej porównanie z gałęzią nadal pokaże różnicę) rozpakowana na miejscu (`firmware/`, `state/`, `logs/` i `.env` nie są w paczce, więc zostają), przy zmianie `docker-compose.yml` także `docker compose up -d`, na koniec `rm state/pause`. Trwająca budowa edge może zostać: uruchomione skrypty bash czytają swoją (starą) kopię, a `firmware_tool.py` jest wczytywany dopiero przy sprawdzeniu, więc zestaw sprawdzi już nowa kopia.

Powrót do poprzedniej wersji: `docker compose down` w `<katalog>/webflasher`, przywrócenie kopii z `/root/`, `docker tag matter2supla-webflasher:poprzednia matter2supla-webflasher:local` i `docker compose up -d --no-build` w przywróconym katalogu; usunąć `/etc/cron.d/matter2supla-webflasher`, jeśli stara wersja go nie miała. Firmware można cofnąć bez tego: dowiązanie kanału na poprzedni katalog w `firmware/releases/`.

## Stan sprawdzenia

- Wgrywanie z tej strony: `ot_rcp` na ESP32-C5 (UART) i C6 (UART) - płytki pracują jako radio (C6 z border routerem 2026-12-16). Pudełko Thread na ESP32-C6 i pudełko Zigbee na ESP32-C5 uruchomione na sprzęcie (2026-12-17), ale wgrane esptoolem; wgranie pudełka z tej strony z Improv - niesprawdzone. H2 i warianty USB - tylko zbudowane.
- Nowa strona, zgłoszenia, podgląd na żywo, `/dev` i zestaw diagnostyczny: sprawdzone w Chromium bez okna (wygląd, brak błędów JavaScriptu) i z prawdziwą usługą `diag`; z płytką przez Web Serial niesprawdzone.
- Budowa zestawu (`build-all.sh`) i `firmware_tool.py` (`assemble`, `verify`, `install`): sprawdzone lokalnie na pełnej budowie.
- Wdrożenie na serwerze strony 2026-12-17: pierwsza budowa wersji rozwojowej na serwerze trwała ok. 31 minut (6 obrazów `ot_rcp` i 4 obrazy pudełek, limit 4 procesorów), `update-page.sh` zbudował i uruchomił stronę z `main` w ok. 15 s, `auto-update.sh` bez zmian kończy się po ok. 2 s bez wpisów. Wszystkie 18 plików pobrane z publicznego adresu mają rozmiary i sumy zgodne ze spisem (`firmware_tool.py verify`); `/api/diag` i `/api/live/` odpowiadają przez publiczny adres, przeglądarka zgłoszeń tylko z sieci lokalnej.
- 2026-12-18: rodzaj `zigbee-ncp` doszedł do repozytorium bez ręcznego wdrożenia automatu - budowy edge od `deedc23` przechodziły, ale wdrożony `firmware_tool.py` odrzucał zestaw, a ten sam commit był budowany co 40 minut. Po wdrożeniu automatu zestaw `v0.5.1-330-g7eb7e36` (24 pliki, w tym `m2s-zigbee-ncp-esp32c5/c6` i ich `-ota`) opublikowany; z publicznego adresu wszystkie pliki mają rozmiary i sumy zgodne ze spisem i `SHA256SUMS`, każdy manifest z `index.html` i `/dev` odpowiada i wskazuje tylko obrazy ze spisu, stare adresy (`firmware/manifest.json`, `firmware/ot-rcp/...`, `firmware/thread-br/...`) działają. Nowa wersja automatu na serwerze: `automat.json` z pustym `outdated` po wdrożeniu, stan budowy na `/dev`; przyciski i ramka stanu sprawdzone w Chromium bez okna (także na atrapach: brak manifestu, manifest z obrazem spoza spisu).
- Formularz „Ustaw Wi-Fi” i ukrywanie hasła: sprawdzone w Chromium na atrapie portu szeregowego (wysłany wiersz zgodny z zasadami cudzysłowów, hasła nie ma na ekranie ani w żadnym wysłanym zgłoszeniu i fragmencie podglądu, także przy wyłączonej anonimizacji); z prawdziwym pudełkiem niesprawdzone.
