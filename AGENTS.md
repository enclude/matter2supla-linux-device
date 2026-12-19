# AGENTS.md - brief dla agentów

Stan na 2026-12-19. Brief dla każdego agenta pracującego w tym repozytorium. Gdy coś tu przeczy kodowi, rację ma kod. Bieżący stan prac jest w tabeli „Stan realizacji” w [docs/dla-rozwijajacych/plan-esp-import-zigbee.md](docs/dla-rozwijajacych/plan-esp-import-zigbee.md) i [plan-zigbee-koordynator-esp.md](docs/dla-rozwijajacych/plan-zigbee-koordynator-esp.md). Przeczytaj je przed nową funkcją i popraw je po każdym skończonym punkcie.

## 1. Projekt

Bramka na Linuksie: urządzenia **Matter** (Thread i Wi-Fi) oraz **Zigbee** widoczne w SUPLA Cloud jako kanały jednego urządzenia SUPLA, ze sterowaniem w obie strony. Do tego panel WWW (parowanie, kanały, grupy, akcje pilotów, reguły, energia, mapy sieci, kopie, aktualizacje, `/dev`). Następca firmware ESP (`matter2supla-esp`). Kopię `.m2s` z bramki ESP da się przenieść bez ponownego parowania ([import-z-esp.md](docs/instrukcja/import-z-esp.md)).

Kontekst: projekt `krzychunh/Matter2Supla` (ESP32-C5) wycofał źródła i nie miał licencji. **Nie odtwarzaj ani nie kopiuj jego kodu.** To samo dotyczy części Zigbee biblioteki Z2S: bierzemy wiedzę, nie kod.

## 2. Architektura

Przepływ: urządzenie Matter <-> `matter-server` (WebSocket `127.0.0.1:5580`) <-> `bridge` <-> MQTT (`127.0.0.1:1883`) <-> `supla` <-> SUPLA Cloud. Urządzenia Zigbee obsługuje sam `bridge` (radio <-> `bridge` <-> MQTT). Panel WWW: `bridge`, port 8099 (HTTPS).

- Usługi (`docker-compose.yml`, wszystkie w sieci hosta): `otbr` (tylko w profilu `usb-thread`), `matter-server`, `mqtt`, `bridge`, `supla`. Opis: [jak-to-dziala.md](docs/informacje/jak-to-dziala.md), [architektura.md](docs/dla-rozwijajacych/architektura.md).
- **Radio Thread:** pudełko ESP32-C6/C5 w Wi-Fi (`radio-firmware/`, router graniczny na układzie, `COMPOSE_PROFILES=` puste) albo dongle `ot_rcp` po USB z `otbr` (`COMPOSE_PROFILES=usb-thread`).
- **Radio Zigbee** (dodatki compose w `COMPOSE_FILE`): pudełko z koordynatorem `zigbee-ncp` przez Wi-Fi (`docker-compose.zigbee-ncp.yml`, protokół M2S-ZNCP po TLS, port 6639) albo po USB (`...zigbee-ncp-usb.yml`); dongle Sonoff ZBDongle-P, radio `znp` (`...zigbee-usb.yml`); płytka ESP z `ot_rcp` i Ziggurat (`...zigbee-esp.yml`, usługi `zigbee-serial`, `ziggurat`). `...zigbee-box.yml` (`zigbee-rcp` przez Wi-Fi) wycofany, zostaje dla instalacji, które go używają.
- **Bluetooth do parowania Matter:** adapter serwera (`docker-compose.bluetooth.yml`) albo Web Bluetooth telefonu przez pośrednika kontrolera (`docker-compose.ble-proxy.yml`, nie razem z poprzednim).
- Docelowo przy serwerze żadnych urządzeń USB (radia jako pudełka znajdowane przez mDNS). Dongle USB zostają wspierane.

## 3. Mapa repozytorium

| Ścieżka | Zawartość |
| --- | --- |
| `bridge/src/m2s_bridge/` | łącznik (Python 3.11+, asyncio); rola modułów: [architektura.md](docs/dla-rozwijajacych/architektura.md#moduły-łącznika-bridgesrcm2s_bridge) |
| `bridge/tests/` | pytest; atrapy kontrolera, MQTT, `zha` (`zigbee_fakes.py`), pudełka (`radio_fakes.py`, `zncp_fakes.py`); zrzuty urządzeń IKEA w `fixtures/` |
| `supla-device/` | obraz z przypiętego commita `main` SUPLA/supla-device, `entrypoint.sh` (restart po zmianie pliku, ochrona tożsamości), `extensions/`: `m2s_device`, `matter_light`, `matter_meter`, `matter_cover`, `matter_relay_cover` |
| `host/` | skrypty hosta uruchamiane jako root (instalacja i kreator, aktualizacja, kopie i odtworzenie, zlecenia z panelu, import ESP, pudełka radiowe, `lib-safe-io.py`), reguły udev `*.rules.example` |
| `install.sh` | instalacja jednym poleceniem (`curl ... \| sudo bash`) z kreatorem |
| `mosquitto/` | konfiguracja brokera (katalog roota, tylko odczyt) |
| `radio-firmware/` | firmware pudełek (Thread BR, `zigbee-ncp`, wycofany `zigbee-rcp`); kontrakt API i protokołów: `radio-firmware/README.md` |
| `webflasher/` | strona wgrywania `https://matter2supla.zjawa.tech` i jej automat; opis: `webflasher/README.md` |
| `docs/`, `mkdocs.yml` | dokumentacja (GitHub Pages), działy jak w wersji ESP |
| `.github/workflows/` | `docker.yml` (testy, obrazy amd64/arm64), `docs.yml`, `firmware.yml`, `webflasher.yml` |
| `.env.example`, `devices.example.yaml` | wzory; `.env`, `data/`, `config/`, `backups*/`, `logs/` są poza repozytorium |

## 4. Twarde zasady

- **Repozytorium jest publiczne.** Adresy IP, nazwy hostów, nazwy plików kluczy SSH, sieci Wi-Fi i Thread, numery seryjne, adresy IEEE, konto i serwer SUPLA - tylko jako symbole (`<adres-rpi>`, `<nazwa-hosta-rpi>`, `<klucz-ssh>`, `svrXX`, `<e-mail-konta>`). Prawdziwe wartości są w prywatnych notatkach poza repozytorium; jeśli ich nie masz, zapytaj właściciela. Przed każdym commitem przejrzyj zmiany pod tym kątem.
- **Sekrety nigdy w repozytorium ani w zrzutach:** dataset Thread, `data/matter` (fabric), GUID/AUTHKEY SUPLA, kody `MT:...`, klucze sieci Zigbee, tokeny pudełek, hasła.
- **Nie wystawiaj do sieci:** REST OTBR, WebSocketu `matter-server`, brokera MQTT (wszystko na `127.0.0.1`).
- **Commity:** małe, po polsku, bez stopek o AI i współautorach. Push samodzielnie po większym kawałku pracy. Dodawaj pliki po nazwie, nie `git add -A`. Tag wydania i nowe wydanie **tylko za wyraźną zgodą właściciela**.
- **Licencja:** GPL-2.0-or-later. Nowe pliki źródłowe dostają nagłówek SPDX jak istniejące: `SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>` i `SPDX-License-Identifier: GPL-2.0-or-later`.
- **Dokumentacja:** po polsku, w stylu dokumentacji wersji ESP ([dokumentacja.md](docs/dla-rozwijajacych/dokumentacja.md)), poprawiana na bieżąco razem z kodem. Zwykły „-” zamiast długich łączników (także w kodzie i komentarzach). Odnośniki z `docs/` do plików spoza `docs/` pełnym adresem na GitHubie (budowa `--strict`).
- **Uczciwy raport:** zawsze rozdzielaj „sprawdzone na sprzęcie (na czym, kiedy)” od „sprawdzone testami / atrapą / w wyrzucanym kontenerze” i „tylko napisane”.
- Właściciel **nie zgadza się** na pośrednika Bluetooth (`matter-ble-proxy`) na swoim Windows.
- Kanałów SUPLA nie zmieniaj „na próbę” - typ pod numerem jest ostateczny (pkt 7).

## 5. Model bezpieczeństwa

Pełny opis: [bezpieczenstwo.md](docs/informacje/bezpieczenstwo.md). Zasady, których nie wolno osłabić:

1. Kod w `/opt/matter2supla` należy do roota. Skrypty hosta odmawiają pracy w innym układzie. Naprawa przez nowy klon i `host/restore.sh`, nie przez zmianę właściciela (`--fix-owner` usunięte).
2. Łącznik (uid 1000) nie jest zaufany. Wszystko z `config/` i katalogów danych łącznika to dane z zewnątrz. `mqtt`, `supla`, `bridge` bez uprawnień jądra. Łącznik nie dostaje dostępu do Dockera.
3. Każda wymiana plików host <-> `config/` przez `host/lib-safe-io.py` (sam zrzuca uprawnienia, bez dowiązań, z limitami).
4. Zlecenia panel -> host: kopie działają zawsze; odtworzenie, stan początkowy i import ESP tylko przy `M2S_HOST_MAINTENANCE=1`; aktualizacja z panelu tylko przy `M2S_PANEL_UPDATE=1` (tylko najnowsze wydanie, tylko w górę). Wspólna blokada `logs/host.lock`. Panel bez hasła jest tylko do podglądu, pierwsze hasło tylko z pętli zwrotnej.
5. Pudełko radiowe tylko przez HTTPS/TLS z certyfikatem przypiętym przy przejęciu; odcisk obowiązkowy.

Strona `/dev`: ukrywanie danych w łączniku (`redact.py`) zanim tekst trafi do przeglądarki; wysyła przeglądarka, nie łącznik.

## 6. Jak sprawdzać zmiany

- **Testy łącznika:** środowiska poza `/mnt/c`: `/tmp/m2s-venv` (`.[dev]`) i `/tmp/m2s-venv-zigbee` (`.[dev,zigbee]`); `cd bridge && /tmp/m2s-venv/bin/pytest`, potem drugim środowiskiem - jedna sesja pytest naraz. Testy `*_browser.py` wymagają Playwright i Chromium (`M2S_CHROMIUM`), bez nich są pomijane. Test z brokerem: `M2S_TEST_MQTT=host:port`. Szczegóły: [rozwoj.md](docs/dla-rozwijajacych/rozwoj.md).
- **Dokumentacja:** `NO_MKDOCS_2_WARNING=true /tmp/m2s-docs-venv/bin/mkdocs build --strict -d /tmp/m2s-site` (strona poza repozytorium).
- **Compose:** `INFRA_IF=eth0 docker compose config -q` dla bazy i każdego dodatku (z profilem i bez).
- **Firmware:** `radio-firmware/thread-br/test/run-host-tests.sh` (testy czystego C) i `radio-firmware/build-docker.sh`.
- **Skrypty hosta:** tylko w drzewach w `/tmp` z atrapami (`docker`, `systemctl`, `chown`), nigdy jako prawdziwy root na swojej maszynie (`bridge/tests/test_host_scripts.py`, `test_wizard.py`).
- **supla-device / rozszerzenia:** lokalny kontener z brokerem; rejestracja tylko na osobnym urządzeniu testowym SUPLA, nigdy na produkcyjnym GUID.
- Maszyna deweloperska to WSL2: nadaje się do kodu i testów (mDNS zeroconf też działa), nie do uruchomienia stosu z radiem.

## 7. Fakty techniczne i pułapki

**SUPLA i supla-device**

- Serwer rozpoznaje kanał po numerze. **Pod numerem nie wolno zmienić typu** („Channel conflict”). Nowy kanał = najwyższy użyty numer + 1 (także po usuniętych). Blokada `config/supla/channels.lock.json` (format 2) - łącznik odmawia konfiguracji, która ją łamie. Typ nieobsługiwany nie dostaje kanału „na zapas”.
- Usuwanie kanałów: rozszerzenie `m2s_device` wysyła flagi 0x1000 + 0x2000 (`M2S_CHANNEL_DELETION=on|off`; puste = domyślne instalacji: nowe tak, z 0.5.x i z importu ESP nie). **Raz przyjętych flag serwer nie cofa.** Mechanizm: [jak-to-dziala.md, Usuwanie kanałów](docs/informacje/jak-to-dziala.md#usuwanie-kanałów). `SubDeviceId` celowo nieużywane.
- Pułapka `qos`: `output.qos` w YAML i trzeci argument `LinuxMqttClient::publish` to flagi MQTT-C, nie numer QoS - `1` znaczy „retain”. Generator używa `qos: 2` (faktyczne QoS 1). Łącznik ignoruje polecenia z flagą retain.
- Obraz z przypiętego commita `main`, bo wydanie v26.9.2 nie ma `expiration_time_sec` dla źródła MQTT. Sekcja `mqtt` wymaga jawnego `use_ssl`. `CustomRelay` nie obsługuje `default_function` (funkcję ustawia się w Cloud); restart `supla-device` nie wyłącza włączonego gniazdka (sprawdzone).
- Własne typy, bo standardowe nie wystarczają: `MatterLight` / `MatterRgbLight` / `MatterDimmer` (`RgbCctParsed` na Linuksie to atrapa; do światła idą tylko polecenia z serwera, stan wraca z 3-sekundowym wstrzymaniem), `MatterMeter` (jednofazowy, offline przy nieważnych danych - `ElectricityMeterParsed` nie przechodzi w offline), `MatterCover`, `MatterRelayCover`. Kanały czujników `...Parsed` bez danych tracą pomiar, ale nie przechodzą w offline.
- Offline kanału: łącznik publikuje `{"state": -1}`; stan wygasa po 120 s bez publikacji. Tematy: [tematy-mqtt.md](docs/dla-rozwijajacych/tematy-mqtt.md).
- Nazwy kanałów są lokalne (`devices.yaml`); do SUPLA idą tylko jako `initial_caption` przy pierwszej rejestracji kanału. Licznik ma nazwę „<gniazdko> - licznik”.
- Grupy świateł są jednorodne (jeden rodzaj kanału na grupę, mieszanie odrzuca `_check_members`), mogą łączyć Matter i Zigbee; dla członków Zigbee łącznik zakłada natywną grupę Zigbee `m2s:<nazwa>`. Natywnych grup Matter nie używamy. Kanał grupy powstaje z pierwszym członkiem.

**Matter (`matterjs-server`)**

- Obraz `ghcr.io/matter-js/matterjs-server:stable` (następca `python-matter-server`, to samo API), uid 1000. Własny klient `matter_client.py`, bez biblioteki klienckiej. Po połączeniu `server_info`; `start_listening` zwraca węzły; zdarzenia `attribute_updated` = `[node_id, "ep/klaster/atrybut", wartość]`, `node_added`, `node_updated`, `node_removed`, `node_event`. Pierwszy raport węzła po restarcie serwera przychodzi w `node_updated`.
- `VENDOR_ID`/`FABRIC_ID` (z `MATTER_VENDOR_ID`/`MATTER_FABRIC_ID`) muszą odpowiadać kopii ESP przy imporcie; bez nich serwer zakłada nowy kontroler.
- Komendy światła `MoveToLevelWithOnOff` i `MoveToColorTemperature` wymagają liczbowych `optionsMask`/`optionsOverride` (bit 1 = wykonaj przy zgaszonym).
- Rozpoznanie urządzenia po ponownym parowaniu: odcisk DAC (`config/fingerprints.json`) - przejmuje kanał, nazwę i grupy.
- Okna parowania: Matter 300 s, skanowanie QR na żywo 5 min, sesja Bluetooth telefonu 15 min. Chrome na Androidzie nie ma `maxWriteWithoutResponseSize` ani `watchAdvertisements` (segment BTP 20 B).

**Thread, porty, sprzęt**

- Dongle `ot_rcp`: 460800 bodów; adres radia **musi** mieć `&uart-init-deassert` (inaczej DTR/RTS wprowadza ESP w tryb programowania i `otbr-agent` pada). Przedłużacz USB i port USB 2.0 (USB 3.0 zakłóca 2,4 GHz).
- Host to prawdziwy Linux w LAN (nie WSL2). NetworkManager ustawia `accept_ra=0` na interfejsie LAN i sam obsługuje RA; zły `INFRA_IF` = `matter-server` w pętli z „Unknown interface”.
- Otwieranie portów szeregowych (`radio-box.sh`, kreator): nigdy portu w użyciu - porównanie `st_rdev` wszystkich deskryptorów (także w kontenerach), `flock`, porty z `.env` pomijane bez jawnego `--port`, najpierw zapytanie Spinel, tekst tylko do płytek, które nie odpowiedziały jak `ot_rcp`. Otwarcie portu radia używanego przez Ziggurat raz położyło Zigbee na 50 min. Na Windows otwieraj port z `dtr=False, rts=False` ustawionymi przed `open()`.
- Bluetooth RPi 4 do urządzeń bywa niestabilny - parowanie po prostu ponawiać. Po resecie fabrycznym urządzenia ogłaszają się pod nowym adresem BT (kontroler najpierw próbuje starych).

**Zigbee**

- Kontrolerem jest sam łącznik (`zha` + `zigpy`, wersje przypięte w `bridge/pyproject.toml`), bez Zigbee2MQTT. Radio `m2s-ncp` nie jest w `RadioType` biblioteki `zha` - własna klasa bramki. Menedżer OTA `zigpy` wyłączony.
- Pudełko `zigbee-ncp`: esp-zigbee-lib **przypięte na 2.0.5** (2.1.x nie paruje urządzeń na baterii, esp-zigbee-sdk #951); na 2.0.5 kopia sieci traci klucze łącza urządzeń. Wymiana TCLK niewymagana. Koegzystencja na jednym układzie: 802.15.4 normalnie z niskim priorytetem (średni = Wi-Fi się nie łączy), średni tylko przy otwartej sieci i ok. 20 s po skojarzeniu (`join-boost`), wysoki zagładza Wi-Fi.
- Piloty IKEA: bez powiązania wysyłają na grupę 0x0000, której stos nie przyjmuje. Łącznik wiąże OnOff/LevelControl/Scenes pilota z grupą 0x0385 i dopisuje koordynator do tej grupy w pudełku (jak `default_bind_group` w Zigbee2MQTT).
- Dostępność: urządzenia zasilane z sieci łącznik pyta po 60 s ciszy, 2 nieudane = offline (ok. 1,5-2 min, `M2S_ZIGBEE_PING*`); na baterii - 6 h. Po powrocie najpierw odczyt stanu, potem przywrócenie kanału. Pudełko z koordynatorem: offline dopiero po 90 s bez radia (`M2S_ZIGBEE_OFFLINE_GRACE`). Okno parowania 5 min (254 s + jedno przedłużenie).
- Aktualizacje firmware urządzeń: tylko na żądanie, sprawdzanie w internecie domyślnie wyłączone; nie wysyłaj tej samej ani starszej wersji, nie używaj `force`.

**Urządzenia IKEA** (VID 4476; rejestr CSA DCL `https://on.dcl.csa-iot.org/dcl/model/models/4476`)

- PID: 4096 GRILLPLATS; 36864-36868 KAJPLATS WS; 36869-36871 KAJPLATS CWS; 32773 TIMMERFLOTTE; 32774 KLIPPBOK; 32775/12290 MYGGBETT; 12288/12291 MYGGSPRAY; 12289/12292 ALPSTUGA; 32768/32769/8192/8193 BILRESA; 20480 LILJEBAGGE.
- GRILLPLATS: reset = ON/OFF ok. 10 s, tryb parowania 15 min po włożeniu do prądu. Pomiary na endpoincie 2 (klastry 144/145, mV, mA, mW, mWh). W `2/145/1` pole `0` to energia, pole `4` to czas od startu, nie energia. Częstotliwość `2/144/14` zgłaszana jako `50` zamiast mHz - łącznik jej nie przekazuje.
- Dopisywanie nowego typu urządzenia ze zrzutu diagnostycznego: [rozwoj.md](docs/dla-rozwijajacych/rozwoj.md#dopisywanie-obsługi-nowego-typu-urządzenia).

## 8. Wdrożenie na host testowy

Host testowy: Raspberry Pi 4B (`root@<adres-rpi>`, Debian 13 arm64, LAN `eth0`, projekt w `/opt/matter2supla`). To poligon właściciela, ale **wdrożenie tylko na jego słowo**, a reset fabryczny RPi tylko na jego wyraźne polecenie. Bramki ESP właściciela nie ruszaj bez prośby.

- Wydania: `sudo ./host/update.sh` (tylko tagi wydań). Wersja z `main` (obrazy `edge`):
  1. Kopia zapasowa na hoście (`host/backup.sh`).
  2. Poczekaj, aż workflow `docker.yml` zbuduje obrazy dla tego commita.
  3. `git archive <commit> | ssh ... "tar -x --no-overwrite-dir -C /opt/matter2supla"` - bez `--no-overwrite-dir` tar zmienia właściciela `config/` (ma być uid 1000) i łącznik nie zapisze `devices.yaml`.
  4. Kontrola układu katalogu (root, `.env` 0600), potem `sudo ./host/post-update.sh` i `docker compose pull && up -d`.
  5. Sprawdź dziennik łącznika, rejestrację SUPLA bez konfliktu kanałów, dostępność urządzeń. Przed podmianą obrazów oznacz poprzednie tagiem `:rollback-<commit>`.
- Bieżący układ RPi: radio Thread = pudełko ESP32-C6 przez Wi-Fi (bez `otbr`), Zigbee = pudełko `zigbee-ncp` na ESP32-C5 przez Wi-Fi, parowanie Matter przez Bluetooth telefonu, `M2S_CHANNEL_DELETION=off` do końca testu usuwania kanałów na prawdziwym serwerze.

## 9. Sprawdzone na sprzęcie i tylko napisane

Szczegóły i pomiary: tabele stanu w planach (link na górze). W skrócie:

**Sprawdzone na sprzęcie (RPi):** GRILLPLATS (sterowanie z aplikacji SUPLA, przycisk, offline po ok. 120 s, licznik), KAJPLATS (DIMMER_CCT z Cloud, grupa GU10, „Znajdź”), MYGGSPRAY (kanał ruchu, odcisk DAC, przejęcie kanału po ponownym parowaniu); restart RPi; kopie z `backup.sh` jako root i ręczna z panelu; HTTPS panelu i parowanie Bluetooth telefonu; mapa Thread; pudełko Thread ESP32-C6 (przejęcie, przeniesienie sieci bez parowania, OTA); Zigbee przez `ot_rcp` + Ziggurat (Adeo ZBEK-5, „Po powrocie zasilania”); `zigbee-ncp` na ESP32-C5 (przejęcie sieci, OTA w sesji, kilka godzin bez offline, 2026-12-18); pilot E1743 sparowany przy pudełku (2026-12-19, jego naciśnięcia dochodzą przez grupę 0x0385 jako gesty w „Akcjach”, także gdy rodzicem pilota jest żarówka); strona `/dev` na prawdziwych danych; wgrywanie `ot_rcp` ze strony wgrywania na C5.

**Tylko napisane (testy, atrapy, wyrzucane kontenery):** import `.m2s` z prawdziwą kopią; odtworzenie, stan początkowy i aktualizacja z panelu; instalacja jednym poleceniem na czystym systemie; rolety, Matter over Wi-Fi i kanały wirtualne na serwerze SUPLA; reguły, Pushover, energia z prawdziwymi gniazdkami; aktualizacje firmware urządzeń; dostępność Zigbee przy awarii radia; grupy Zigbee, przejęcie z Zigbee2MQTT, dongle Sonoff; świeże dołączanie urządzenia na baterii przez router, akcja pilota Zigbee sterująca kanałem; `zigbee-ncp` na C6 i praca wielodniowa; Improv, podpis i wycofanie OTA pudełka; usuwanie kanałów w Cloud na prawdziwym serwerze (w trakcie); skanowanie QR na żywo na telefonie.

## 10. Otwarte decyzje właściciela

Nic z tej listy bez jego słowa: tag wydania 0.6.0 (opis gotowy w `docs/wydania/v0.6.0.md`, ostatni tag v0.5.1); klucz podpisu obrazów OTA pudełek (czy i jaki); reset fabryczny RPi przed próbą importu prawdziwej kopii ESP; włączenie flag usuwania kanałów na RPi po teście; czy w domu działa inny border router Thread.

## 11. Zasady pracy od właściciela

- Sesja główna koordynuje, a pracę zleca subagentom na najmocniejszym modelu - właściciel chce subagentów na Opus. Zlecenie ma mieć cel, pliki do przeczytania i zakres.
- Małe commity po każdym kroku, push po większym kawałku, wydania i tagi tylko za zgodą.
- Diagnozując problem zgłoszony przez właściciela, najpierw sprawdź jego przypuszczenie, zanim je odrzucisz rozumowaniem.
- Dokumentację w `docs/` poprawiaj razem z kodem; po zmianie stanu popraw tabele w planach i w `README.md`.

## 12. Historia w skrócie

- 2026-11: start od zera po wycofaniu źródeł Matter2Supla; VM na Proxmox porzucona (Bluetooth hosta nie odbierał pakietów), hostem testowym jest RPi z prawdziwymi kanałami na koncie SUPLA właściciela - stąd ostrożność z numerami kanałów.
- 2026-12-18: `zigbee-rcp` przez Wi-Fi wycofane (ramki radia z oknami rzędu milisekund nie znoszą Wi-Fi); w jego miejsce koordynator Zigbee na układzie (`zigbee-ncp`). Uzasadnienie: [zigbee-koordynator-na-esp.md](docs/dla-rozwijajacych/zigbee-koordynator-na-esp.md).
