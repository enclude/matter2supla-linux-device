# Webflasher - wgrywanie firmware radia z przeglądarki

Statyczna strona, z której przeglądarka (Chrome, Edge albo Opera na komputerze) wgrywa firmware na płytkę ESP32 przez Web Serial. Publiczna instancja: <https://matter2supla.zjawa.tech>.

## Co jest na stronie

Zakładka **Instalacja** (`site/index.html`, `site/flasher.js`) - jeden z trzech rodzajów firmware do wyboru (wybór zapamiętany w adresie: `#thread`, `#zigbee`, `#pudelko`, więc dokumentacja może linkować wprost do sekcji):

| Wybór | Firmware | Manifest | Układy |
| --- | --- | --- | --- |
| Radio Thread po USB | `ot_rcp` z ESP-IDF, bez zmian w kodzie | `firmware/ot-rcp/manifest.json` | ESP32-C5, C6, H2; każdy w wariancie dla mostka USB-UART (UART0, 460800 bodów) i dla wbudowanego portu USB (USB Serial/JTAG) |
| Radio Zigbee po USB | ten sam `ot_rcp` (stos Zigbee to Ziggurat na serwerze) | `firmware/ot-rcp/manifest-zigbee.json` - te same obrazy, inna nazwa w okienku wgrywania | jak wyżej; w opisie C5 i C6 |
| Pudełko radiowe Thread w sieci Wi-Fi | `radio-firmware/thread-br` z tego repozytorium | `firmware/thread-br/manifest.json` (Improv: po wgraniu okienko pyta o Wi-Fi, pytanie o kasowanie pamięci) | ESP32-C6, ESP32-C5 |

Przy każdym przycisku jest wersja z manifestu (dla `ot_rcp` wersja ESP-IDF, dla pudełka `git describe` i wersja ESP-IDF), a pod nim rozwijana lista plików z sumami SHA-256 (z `SHA256SUMS`) do ręcznego wgrania esptoolem. Wariant UART albo USB wybiera ESP Web Tools sam, według rozpoznanego gniazda (pole `serialType` w manifeście). Gdy obraz strony nie zawiera któregoś firmware, przycisk znika i zostaje napis „nie jest jeszcze opublikowany”. Przeglądarka bez Web Serial i bez WebUSB albo strona bez HTTPS dostaje u góry wyraźną informację. ESP Web Tools 10.5 bez Web Serial próbuje WebUSB z własnymi sterownikami mostków (np. Chrome na Androidzie z kablem OTG) - strona wtedy uprzedza, że ta droga nie była sprawdzana, a konsola strony jej nie obsługuje.

Zakładka **Konsola** (`site/konsola.html`, `site/console.js`) - konsola szeregowa na żywo przez Web Serial: wybór portu i prędkości (115200 albo 460800 bodów), reset płytki liniami RTS/DTR, wysyłanie poleceń (pole tekstowe z historią strzałkami i przyciski `help`, `status`, `ot state`, `ot neighbor table` dla pudełka radiowego), zapis do pliku z opcją ukrycia klucza sieci Thread, tokenu, datasetu, identyfikatora pudełka i adresów, ściąga z częstymi wierszami. Okienko ESP Web Tools ma też własną, prostszą konsolę („Logs & Console”).

Wygląd jak dokumentacja (`docs/css/m2s.css`): zielony nagłówek w stylu płytki drukowanej, miedziane akcenty, kroje Chakra Petch i IBM Plex, tryb jasny i ciemny według ustawień systemu. Kroje i ikona nie są kopiowane do `site/`: obraz bierze je z `docs/wspolne/` (adres `wspolne/` na stronie). HTML działa bez kroku budowy; otwarty z dysku pokaże się tylko bez krojów i firmware.

Strona nie ładuje niczego z innych serwerów i nie ma statystyk ani analityki. ESP Web Tools (przypięta wersja 10.5.2, najnowsza w chwili zmiany) pochodzi z rejestru npm ze sprawdzeniem sumy kontrolnej i leży w obrazie (`ewt/`). Nagłówki nginx (`nginx.conf`): CSP `default-src 'self'` bez skryptów w treści strony, `object-src`, `base-uri`, `form-action` zablokowane, `frame-ancestors 'none'`, `nosniff`, `no-referrer`.

Czego tu celowo nie ma w porównaniu ze stroną wgrywania wersji ESP: przeglądarki i edytora kopii `.m2s` (decyzja użytkownika), wysyłania zapisu konsoli autorom i podglądu na żywo (wymagają usługi po stronie serwera; strona jest czysto statyczna), licznika działających bramek (bramka Linux się nie zgłasza), automatycznej aktualizacji z wydań GitHub (firmware jest budowany z repozytorium) oraz wszystkiego, co dotyczy firmware bramki ESP32-S3 (schematy połączeń, kod parowania modułu aktualizacji).

## Stan sprawdzenia

- `ot_rcp`, ESP32-C5, wariant UART: wgranie przez stronę udane na płytce; w bramce pracuje ten sam firmware wgrany esptoolem.
- `ot_rcp`, ESP32-C6, wariant UART: płytka z firmware ze strony pracuje z border routerem w bramce (2026-12-16).
- `ot_rcp` jako radio Zigbee: droga radiowa (Ziggurat) sprawdzona próbą na ESP32-C5 (2026-12-16); z łącznikiem niesprawdzone.
- `ot_rcp` dla ESP32-H2 i warianty USB Serial/JTAG: tylko zbudowane.
- Pudełko radiowe: tylko zbudowane i sprawdzone testami na komputerze ([radio-firmware/README.md](../radio-firmware/README.md)); nieuruchomione na płytce, więc wgranie z tej strony i Improv też niesprawdzone.
- Strona: obraz zbudowany lokalnie poleceniem `docker compose build` (oba rodzaje firmware), wszystkie manifesty i obrazy pobrane z uruchomionego kontenera (kody 200, obrazy zaczynają się od nagłówka ESP pod właściwym adresem), strona wyrenderowana w Chromium bez okna w trybie jasnym, ciemnym i na szerokości telefonu. Samego wgrywania przez Web Serial nie da się sprawdzić bez płytki i prawdziwej przeglądarki - po zmianie strony nie było sprawdzane.

## Budowa

Kontekst budowy to **katalog główny repozytorium** (`context: ..` w `docker-compose.yml`), bo strona buduje też firmware z `radio-firmware/` i bierze kroje z `docs/wspolne/`. Co trafia do kontekstu, ustala `Dockerfile.dockerignore` (tylko `webflasher/`, `radio-firmware/`, `docs/wspolne/` i `.git`). Potrzebny BuildKit: `docker compose` w wersji 2 ma go wbudowanego; samo `docker build` wymaga wtyczki `buildx` (`docker build -f webflasher/Dockerfile .` z katalogu głównego).

```bash
cd webflasher
docker compose up -d --build     # pierwsza budowa pobiera obraz ESP-IDF (kilka GB) i trwa kilkanaście minut
```

Etapy `Dockerfile`:

1. `ot-rcp` - `build-firmware.sh` buduje niezmieniony `ot_rcp` dla trzech układów w dwóch wariantach (sześć budów), scala obrazy (`esptool merge_bin`, wgrywane od adresu 0) i zapisuje `manifest.json`, `manifest-zigbee.json`, `idf-version.txt`, `SHA256SUMS`.
2. `fw-version` - `fw-version.sh` ustala wersję firmware pudełka (niżej).
3. `thread-br` - firmware pudełka tym samym skryptem co budowa ręczna: `radio-firmware/build-docker.sh` w trybie `--inside` (testy czystego C, oba układy, kontrola wolnej RAM, scalone obrazy, obrazy OTA, `manifest.json`, `version.txt`, `idf-version.txt`, `SHA256SUMS`).
4. `webtools` - ESP Web Tools z npm.
5. nginx: `site/`, `docs/wspolne/` jako `wspolne/`, ESP Web Tools jako `ewt/`, firmware w `firmware/ot-rcp/` i `firmware/thread-br/`.

Obie rodziny firmware powstają w **tym samym obrazie ESP-IDF**, przypiętym skrótem w argumencie `IDF_IMAGE` (`espressif/idf:release-v5.5@sha256:...`). Zmiana ESP-IDF to świadoma zmiana tego wiersza. Etapy firmware są w cache Dockera: zmiana samej strony przebudowuje tylko ostatni etap (sekundy), zmiana `radio-firmware/` tylko pudełko (ok. 2 min), zmiana `build-firmware.sh` albo `IDF_IMAGE` także `ot_rcp` (kilka minut).

### Wersje

- **`ot_rcp`**: wersja ESP-IDF z obrazu (`git describe` w `$IDF_PATH`), np. `ESP-IDF v5.5.6-436-ga45de8ccca1`; pole `version` obu manifestów i `idf-version.txt`.
- **Pudełko radiowe**: `git describe --tags --always` **ostatniego commitu, który zmienił `radio-firmware/`**, z końcówką `-dirty`, gdy `radio-firmware/` ma niezatwierdzone zmiany. Liczona od ostatniej zmiany firmware, a nie od HEAD, żeby zmiana samej strony nie zmieniała wersji firmware (i nie przebudowywała go). Ta sama wartość trafia do firmware (rekord mDNS `fw`, `GET /api/status`) i na stronę. Uwaga: `radio-firmware/build-docker.sh` uruchomione ręcznie bierze `git describe` całego repozytorium (HEAD), więc dla tego samego kodu może podać inną nazwę wersji.

Skąd `fw-version.sh` bierze wersję (pierwsze, co jest dostępne):

1. argument budowy `M2S_FW_VERSION` (`M2S_FW_VERSION=v1.2.3 docker compose build` albo wpis w `webflasher/.env`),
2. katalog `.git` w kontekście budowy - przy budowie z klonu repozytorium wersja liczy się sama; etap montuje kontekst tylko na czas tego kroku (`RUN --mount=type=bind`), więc `.git` nie trafia do żadnej warstwy obrazu,
3. plik `webflasher/fw-version.txt` - zapisuje go `pack.sh` w paczce do wdrożenia bez `.git`,
4. inaczej budowa kończy się błędem: obraz z nieznaną wersją firmware nie powinien trafić na stronę.

## Uruchomienie u siebie

```bash
cd webflasher
docker compose up -d --build
```

Strona nasłuchuje na porcie 3001 (zmiana: `WEBFLASHER_PORT=8080 docker compose up -d`, albo wpis w `webflasher/.env`). Web Serial działa tylko w bezpiecznym kontekście, więc przed kontenerem musi stać serwer pośredniczący z certyfikatem HTTPS; bez niego strona zadziała wyłącznie pod `http://localhost:3001`. Kontener działa z systemem plików tylko do odczytu.

Sprawdzenie po starcie:

```bash
curl -s http://localhost:3001/firmware/ot-rcp/manifest.json
curl -s http://localhost:3001/firmware/thread-br/manifest.json
```

## Wdrożenie na serwerze strony

Serwer strony nie potrzebuje klonu repozytorium: dostaje paczkę z `pack.sh`. Poprzednie wersje strony miały w katalogu wdrożenia same pliki `webflasher/`; od tej wersji paczka ma układ repozytorium (`webflasher/`, `radio-firmware/`, `docs/wspolne/`), a `docker compose` uruchamia się z podkatalogu `webflasher/`. Stała nazwa projektu w `docker-compose.yml` (`matter2supla-webflasher`, taka sama jak dotychczasowa domyślna nazwa wynikająca z katalogu wdrożenia) sprawia, że nowy kontener zastępuje stary na tym samym porcie. Jeśli dotychczasowy katalog wdrożenia nazywał się inaczej niż `matter2supla-webflasher`, przed startem nowej wersji zatrzymaj starą: `docker compose down` w starym katalogu.

Na komputerze z repozytorium (zmiany zatwierdzone; paczka zawiera zatwierdzone pliki z HEAD):

```bash
./webflasher/pack.sh > /tmp/m2s-webflasher.tar        # wypisuje commit i wersję firmware pudełka
scp /tmp/m2s-webflasher.tar <użytkownik>@<serwer-strony>:/tmp/
```

Na serwerze strony (`<katalog>` to dotychczasowy katalog wdrożenia, np. `/opt/<nazwa>`):

```bash
docker tag matter2supla-webflasher:local matter2supla-webflasher:poprzednia   # obraz do ewentualnego powrotu
mv <katalog> <katalog>.poprzednia                                              # stare pliki zostają obok
mkdir <katalog> && tar -xf /tmp/m2s-webflasher.tar -C <katalog>
cp <katalog>.poprzednia/.env <katalog>/webflasher/.env 2>/dev/null || true     # np. WEBFLASHER_PORT, jeśli był ustawiony
cd <katalog>/webflasher
docker compose up -d --build        # pierwsza budowa ok. 10-20 min (sześć obrazów ot_rcp i dwa obrazy pudełka)
docker compose ps
curl -sI http://localhost:3001/ | head -1
curl -s http://localhost:3001/firmware/ot-rcp/manifest.json | head -5
curl -s http://localhost:3001/firmware/thread-br/manifest.json | head -5
```

Potem otworzyć publiczny adres strony w Chrome, sprawdzić wersje przy przyciskach i - najlepiej - wgrać `ot_rcp` na płytkę ESP32-C5 albo C6, która ma pracować jako radio. Serwer pośredniczący z HTTPS nie wymaga zmian (port i ścieżki główne się nie zmieniają; dawny adres `firmware/manifest.json` przekierowuje na `firmware/ot-rcp/manifest.json`).

Powrót do poprzedniej wersji:

```bash
cd <katalog>/webflasher && docker compose down
docker tag matter2supla-webflasher:poprzednia matter2supla-webflasher:local
rm -rf <katalog> && mv <katalog>.poprzednia <katalog>
cd <katalog> && docker compose -p matter2supla-webflasher up -d --no-build
```

Po udanym wdrożeniu `<katalog>.poprzednia` i obraz `matter2supla-webflasher:poprzednia` można usunąć.

## Aktualizacja firmware na stronie

- Nowa wersja pudełka: zatwierdzić zmiany w `radio-firmware/` i wdrożyć jak wyżej (przebuduje się tylko pudełko).
- Nowe ESP-IDF: zmienić skrót w `IDF_IMAGE` (`Dockerfile`) i wdrożyć - przebudują się oba rodzaje firmware.
- Nowe ESP Web Tools: `EWT_VERSION` i `EWT_SHA256` w `Dockerfile` (suma pliku `.tgz` z rejestru npm), potem sprawdzić wgrywanie na płytce.
