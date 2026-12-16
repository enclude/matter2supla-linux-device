# Rozwój i testy

Własnym kodem projektu jest łącznik w `bridge/` (Python ≥ 3.11, asyncio) oraz rozszerzenia `supla-device` w `supla-device/extensions/`. Do pracy nad łącznikiem nie potrzeba sprzętu.

## Struktura `bridge/src/m2s_bridge/`

| Plik | Rola |
| --- | --- |
| `cli.py` | wiersz poleceń ([cli.md](../informacje/cli.md)) |
| `config.py` | wczytywanie, walidacja i zapis `devices.yaml` |
| `core.py` | logika Matter ⇄ MQTT, niezależna od transportu |
| `matter_client.py` | cienki klient WebSocket kontrolera |
| `manager.py` | lista urządzeń, automatyczne kanały, parowanie, dane dla panelu |
| `runner.py` | połączenia z brokerem i kontrolerem, ponawianie |
| `supla_config.py` | generator `supla-device.yaml` i kontrola trwałości kanałów |
| `topics.py` | nazwy tematów MQTT |
| `web.py`, `web_ui.html`, `web_login.html` | panel WWW |
| `qr.py` | odczyt kodu `MT:…` ze zdjęcia (zxing-cpp + Pillow) |
| `diagnostics.py` | zrzut diagnostyczny węzła |
| `light.py` | przeliczenia dla świateł: poziom i miredy Matter ↔ skala SUPLA 0–100 |
| `meter.py` | licznik energii: wykrywanie pomiarów i przeliczenia jednostek |
| `cover.py` | rolety (WindowCovering): rozpoznanie endpointu, pozycja, kierunek, kalibracja, format tematów |
| `relay_cover.py` | roleta na dwóch przekaźnikach: format tematów (stan przekaźników, komendy, polecenia z panelu, raport pozycji), wybór endpointów |
| `virtual.py` | kanały wirtualne: rodzaje, stan i jego zapis w `config/virtual-state.json`, format tematów |
| `replace.py` | dopasowanie funkcji nowego urządzenia do kanałów starego (zamiana urządzenia pod kanałem) |
| `identity.py` | odcisk certyfikatu urządzenia (DAC) i jego zapis w `config/fingerprints.json` - rozpoznanie po ponownym parowaniu |
| `version.py` | wersja wbudowana w obraz i sprawdzanie najnowszego wydania na GitHubie |

## Testy jednostkowe

```bash
cd bridge
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Pracując w WSL na dysku Windows (`/mnt/c/…`), trzymaj środowisko wirtualne poza nim, np. `uv venv /tmp/m2s-venv`.

Testy używają atrap kontrolera Matter i MQTT (`tests/conftest.py`).

## Test z prawdziwym brokerem

```bash
docker run -d --rm -p 127.0.0.1:18883:1883 eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf
M2S_TEST_MQTT=127.0.0.1:18883 .venv/bin/pytest tests/test_e2e_mqtt.py
```

Bez zmiennej `M2S_TEST_MQTT` ten test jest pomijany.

## Dopisywanie obsługi nowego typu urządzenia

1. Sparuj urządzenie - trafi na listę „bez kanału” i nie zajmie numeru kanału SUPLA.
2. Pobierz zrzut diagnostyczny (panel → „Diagnostyka”, albo `docker compose run --rm bridge diagnostics <node_id> > node.json`). Domyślny zrzut nie zawiera numeru seryjnego ani danych sieci.

   ![Panel WWW - urządzenia bez kanału](../img/panel-bez-kanalu.png)
3. Zrzut ma format komendy `import_test_node` kontrolera - można go wczytać do `matter-server` jako węzeł testowy i rozwijać obsługę bez urządzenia. Ograniczenie: kontroler nie wykonuje komend na węzłach testowych.
4. Przykładowe zrzuty leżą w `bridge/tests/fixtures/` (gniazdko GRILLPLATS, żarówka KAJPLATS E27 WS).
5. Nowy typ dopisuje się w `config.py` (`DEVICE_TYPES`), `manager.py` (rozpoznanie endpointu), `core.py` (stan i komendy) oraz `supla_config.py` (typ kanału `supla-device`).

Pamiętaj o trwałości kanałów: typ kanału SUPLA przypisany urządzeniu jest ostateczny, więc nowy typ włączaj dopiero, gdy jego kanał działa na koncie SUPLA.

## Obrazy

- `bridge/Dockerfile` - `python:3.12-slim`, proces jako uid 1000.
- `supla-device/Dockerfile` - buduje `supla-device` z **przypiętego commita** gałęzi `main` repozytorium SUPLA/supla-device (argument `SUPLA_DEVICE_REF`), bo wydanie v26.9.2 nie ma `expiration_time_sec` dla źródła MQTT. Do budowy dołączane są rozszerzenia z `supla-device/extensions/`.
- Oba obrazy przyjmują argumenty budowy `M2S_BUILD_VERSION` (domyślnie `dev`) i `M2S_BUILD_REVISION`; ustawia je pipeline. Wydawanie wersji: [aktualizacja.md](../instrukcja/aktualizacje.md).
- `supla-device/entrypoint.sh` - czeka na konfigurację i restartuje `supla-device` po każdej zmianie pliku.

Budowa obu obrazów była sprawdzona na x86-64 i na arm64 (Raspberry Pi 4B).

## Rozszerzenia supla-device

`supla-device/extensions/` zawiera własne typy kanałów dołączane przy budowie obrazu (`SUPLA_LINUX_EXTENSION_DIRS` w `supla-device/Dockerfile`). `matter_light` dodaje typ `MatterLight` - ściemniacz z regulacją bieli: przekazuje jasność i biel z SUPLA do łącznika i odbiera stan światła. Ten sam plik zawiera typ `MatterRgbLight` - żarówka kolorowa (ściemniacz CCT + RGB) z własnym formatem tematów (opis w [jak-to-dziala.md](../informacje/jak-to-dziala.md)). Wersja `supla-device` dla Linuksa ma dla świateł tylko klasę testową bez sterowania, stąd własne rozszerzenie.

`matter_meter` dodaje typ `MatterMeter` - standardowy `ElectricityMeterParsed` zgłaszany jako jednofazowy, który przy nieważnych danych (urządzenie niedostępne, stan wygasł) przełącza kanał w offline.

`matter_cover` dodaje typ `MatterCover` - roletę (podklasa `RollerShutterInterface`), której pozycją, ruchem i kalibracją zarządza samo urządzenie Matter: kanał nie ma ustawień czasu przejazdu, kalibracja z SUPLA jest odrzucana, a do łącznika trafiają wyłącznie polecenia z serwera SUPLA (format tematów w [jak-to-dziala.md](../informacje/jak-to-dziala.md)). Sprawdzone kompilacją i uruchomieniem z lokalnym brokerem, bez serwera SUPLA i bez prawdziwej rolety.

`matter_relay_cover` dodaje typ `MatterRelayCover` - roletę na dwóch przekaźnikach Matter (podklasa `RollerShutter`): pozycję liczy silnik czasowy `supla-device` z czasów ustawionych w SUPLA Cloud, a zamiast GPIO idą do łącznika polecenia `UP ON` / `DOWN OFF` itd. z blokadą wzajemną. Logika silnika działa w głównym wątku (`iterateAlways`), nie w wątku zegara; pozycja i czasy są zapisywane we własnym pliku w katalogu stanu. Opis tematów: [jak-to-dziala.md](../informacje/jak-to-dziala.md#roleta-na-dwóch-przekaźnikach). Sprawdzone kompilacją i uruchomieniem z lokalnym brokerem (bez serwera SUPLA, czasy wczytane z pliku stanu), bez prawdziwego urządzenia.

## Znane ograniczenia

- GRILLPLATS (fw 1.4.6) zgłasza częstotliwość w innej jednostce niż specyfikacja, więc łącznik jej nie przekazuje.
- Nazwa kanału nadana w panelu trafia do SUPLA tylko przy pierwszej rejestracji kanału; późniejsze zmiany w panelu i w Cloud są od siebie niezależne.

## Zasady

- Sekrety (dataset Thread, `data/`, konto SUPLA, kody `MT:…`) nie trafiają do repozytorium ani do zrzutów dołączanych do zgłoszeń.
- Opisując zmianę, zaznaczaj uczciwie, co zostało uruchomione na sprzęcie, a co tylko napisane lub przetestowane na atrapach.

## Strona dokumentacji

Katalog `docs/` jest publikowany jako strona GitHub Pages (<https://enclude.github.io/matter2supla-linux-device/>) przez `.github/workflows/docs.yml`: Material for MkDocs, konfiguracja w `mkdocs.yml`. Workflow uruchamia się po zmianie `docs/` albo `mkdocs.yml` na gałęzi `main`. Jednorazowo w repozytorium trzeba ustawić Settings - Pages - Source: GitHub Actions.

### Wygląd

Strona wygląda tak samo jak dokumentacja wersji ESP (<https://enclude.github.io/matter2supla-esp/>): zielony nagłówek w stylu płytki drukowanej, miedziane akcenty, zakładki działów u góry, tryb jasny i ciemny według ustawień systemu. Wszystko, czego potrzebuje, leży w `docs/` i jest w repozytorium, więc budowa nie wymaga żadnego skryptu ani plików z innych repozytoriów:

- `docs/css/m2s.css` - kolory, kroje pisma i wygląd nagłówka, tabel, ramek i kart; kopia pliku z repozytorium wersji ESP. Zmiany wyglądu warto wprowadzać w obu repozytoriach.
- `docs/wspolne/fonts/` - kroje Chakra Petch (nagłówki), IBM Plex Sans (tekst) i IBM Plex Mono (kod) w formacie WOFF2, z licencjami SIL Open Font License 1.1 (`LICENSE-*.txt`, publikowane razem ze stroną). Strona nie ładuje krojów z zewnętrznych serwerów (`font: false` w `mkdocs.yml`).
- `docs/wspolne/favicon.svg` - logo w nagłówku i ikona karty przeglądarki.
- `docs/js/bez-tlumaczenia.js` - oznacza kod, polecenia i adresy jako nietłumaczone (`translate="no"`), żeby tłumacz w przeglądarce ich nie zmieniał.

W `mkdocs.yml` są też rozszerzenia Markdown takie jak w wersji ESP: ramki (`!!! note`), zwijane sekcje (`??? note`), atrybuty i Markdown wewnątrz HTML (np. karty `<div class="grid cards" markdown>`), klawisze (`++ctrl+c++`) i bloki `mermaid`.

### Budowa lokalna

Taka sama jak w workflow; martwy odnośnik albo ostrzeżenie kończy ją błędem. Środowisko wirtualne trzymaj poza `/mnt/c`, a stronę buduj poza repozytorium:

```bash
uv venv /tmp/m2s-docs-venv && uv pip install -p /tmp/m2s-docs-venv "mkdocs-material>=9.7.5,<10"
NO_MKDOCS_2_WARNING=true /tmp/m2s-docs-venv/bin/mkdocs build --strict -d /tmp/m2s-site
NO_MKDOCS_2_WARNING=true /tmp/m2s-docs-venv/bin/mkdocs serve     # podgląd pod http://127.0.0.1:8000
```

- Nowy plik w `docs/` dopisz do `nav` w `mkdocs.yml`.
- Odnośniki do plików spoza `docs/` (np. `README.md` projektu) podawaj pełnym adresem na GitHubie; względne `../` nie działają na stronie.
- Strona jest publiczna: bez adresów, nazw hostów i danych kont.
