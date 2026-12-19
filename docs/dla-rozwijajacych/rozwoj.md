# Testy i wydania

Do pracy nad łącznikiem nie potrzeba sprzętu: testy używają atrap kontrolera Matter i brokera MQTT, a zrzuty prawdziwych urządzeń służą jako węzły testowe. Budowa kodu: [Architektura](architektura.md).

## Testy jednostkowe

```bash
cd bridge
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Pracując w WSL na dysku Windows (`/mnt/c/…`), trzymaj środowisko wirtualne poza nim, np. `uv venv /tmp/m2s-venv`.

Testy używają atrap kontrolera Matter i MQTT (`tests/conftest.py`).

Testy Zigbee działają bez bibliotek radia: `tests/zigbee_fakes.py` to atrapa bramki `zha` ze zmyślonymi urządzeniami (gniazdko z pomiarem, żarówka CCT, ściemniacz, czujnik otwarcia). Testy z prawdziwymi bibliotekami (`tests/test_zigbee_zha.py`: nazwy komend i atrybutów `zigpy`, konfiguracja `zha`, maska kanałów, kopia sieci) wymagają Pythona 3.12 i dodatku `zigbee` i bez niego są pomijane:

```bash
.venv/bin/pip install -e ".[dev,zigbee]"
.venv/bin/pytest
```

Pipeline (`.github/workflows/docker.yml`) uruchamia testy dwa razy: bez bibliotek Zigbee (łącznik ma działać bez nich) i z nimi. Wersje `zha`, `zigpy` i bibliotek radia są przypięte w `pyproject.toml`, bo API `zha` zmienia się między wersjami.

## Testy panelu w Chromium

W katalogu `bridge/`, w środowisku z dodatkiem `dev`, doinstaluj Playwright i Chromium. Testy używają lokalnego serwera z atrapami.

```bash
.venv/bin/python -m pip install playwright
.venv/bin/python -m playwright install chromium
.venv/bin/pytest -rs tests/*_browser.py
```

Dla własnego pliku wykonywalnego ustaw `M2S_CHROMIUM`. Bez Playwright lub dostępnej przeglądarki testy mogą zostać pominięte. Sprawdź podsumowanie `-rs`. Po zmianie panelu [odśwież jego zrzuty](dokumentacja.md#zrzuty-panelu).

## Test z prawdziwym brokerem

```bash
docker run -d --rm -p 127.0.0.1:18883:1883 eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf
M2S_TEST_MQTT=127.0.0.1:18883 .venv/bin/pytest tests/test_e2e_mqtt.py
```

Bez zmiennej `M2S_TEST_MQTT` ten test jest pomijany.

## Dopisywanie obsługi nowego typu urządzenia

1. Sparuj urządzenie - trafi na listę „bez kanału” i nie zajmie numeru kanału SUPLA.
2. Pobierz zrzut diagnostyczny (panel → „Diagnostyka”, albo `docker compose run --rm bridge diagnostics <node_id> > node.json`). Domyślny zrzut nie zawiera numeru seryjnego ani danych sieci.
3. Zrzut ma format komendy `import_test_node` kontrolera - można go wczytać do `matter-server` jako węzeł testowy i rozwijać obsługę bez urządzenia. Ograniczenie: kontroler nie wykonuje komend na węzłach testowych.
4. Przykładowe zrzuty leżą w `bridge/tests/fixtures/` (gniazdko GRILLPLATS, żarówki KAJPLATS E27 WS, E27 CWS i GU10 WS, czujniki KLIPPBOK i TIMMERFLOTTE, monitor ALPSTUGA).
5. Nowy typ dopisuje się w `config.py` (`DEVICE_TYPES`), `manager.py` (rozpoznanie endpointu), `core.py` (stan i komendy) oraz `supla_config.py` (typ kanału `supla-device`), a dla czujników także w `sensor.py`. Opisz go w [Obsługiwane urządzenia](../informacje/urzadzenia.md) i w [Tematy MQTT](tematy-mqtt.md).

Pamiętaj o trwałości kanałów: typ kanału SUPLA przypisany urządzeniu jest ostateczny, więc nowy typ włączaj dopiero, gdy jego kanał działa na koncie SUPLA.

## Budowa obrazów

- `bridge/Dockerfile` - `python:3.12-slim`, proces jako uid 1000.
- `supla-device/Dockerfile` - buduje `supla-device` z **przypiętego commita** gałęzi `main` repozytorium SUPLA/supla-device (argument `SUPLA_DEVICE_REF`), bo wydanie v26.9.2 nie ma `expiration_time_sec` dla źródła MQTT. Do budowy dołączane są rozszerzenia z `supla-device/extensions/`.
- Oba obrazy przyjmują argumenty budowy `M2S_BUILD_VERSION` (domyślnie `dev`) i `M2S_BUILD_REVISION`; ustawia je pipeline. Wydawanie wersji: [niżej](#wydawanie-nowej-wersji); wersje i tagi obrazów: [Aktualizacje](../instrukcja/aktualizacje.md#wersje-i-tagi-obrazów).
- `supla-device/entrypoint.sh` - czeka na konfigurację i restartuje `supla-device` po każdej zmianie pliku.

Budowa obu obrazów była sprawdzona na x86-64 i na arm64 (Raspberry Pi 4B).

## Wydawanie nowej wersji

Tag i wydanie wymagają wyraźnej zgody właściciela. Poniżej `X.Y.Z` oznacza uzgodniony nowy numer.

1. Podnieś `version` w `bridge/pyproject.toml` (i `__version__` w `bridge/src/m2s_bridge/__init__.py`).
2. Opis wydania dla użytkowników (co trzeba zrobić przy aktualizacji, zmiany zachowania) zapisz w `docs/wydania/vX.Y.Z.md` - pipeline wstawi go na początek notatek wydania, a panel prowadzi do nich z komunikatu „Dostępna wersja”. Bez pliku wydanie ma same notatki automatyczne. Wzór: `docs/wydania/v0.6.0.md` (przejście z 0.5.x).
3. Utwórz i wypchnij tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.
4. Pipeline uruchamia testy, buduje oba obrazy dla amd64 i arm64, publikuje tagi `X.Y.Z` i `latest`, a na końcu tworzy wydanie z notatkami. Dopiero wtedy panel i `update.sh` widzą nową wersję - obrazy są już wtedy dostępne.

Tag spoza schematu `vX.Y.Z` (np. `vX.Y.Z-rc1`) buduje obrazy tylko z tagiem commita, bez `latest` i bez wydania.

## Zasady

- Sekrety (dataset Thread, `data/`, konto SUPLA, kody `MT:…`) nie trafiają do repozytorium ani do zrzutów dołączanych do zgłoszeń.
- Opisując zmianę, zaznaczaj uczciwie, co zostało uruchomione na sprzęcie, a co tylko napisane lub przetestowane na atrapach.

Strona dokumentacji i jej budowa: [Pisanie dokumentacji](dokumentacja.md).
