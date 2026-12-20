# Pisanie dokumentacji

Dokumentacja jest w katalogu `docs/` repozytorium i powstaje w [Material for MkDocs](https://squidfunk.github.io/mkdocs-material/).

## Publikacja

Katalog `docs/` jest publikowany jako strona GitHub Pages (<https://enclude.github.io/matter2supla-linux-device/>) przez `.github/workflows/docs.yml`: Material for MkDocs, konfiguracja w `mkdocs.yml`. Workflow uruchamia się po zmianie `docs/` albo `mkdocs.yml` na gałęzi `main`. Jednorazowo w repozytorium trzeba ustawić Settings - Pages - Source: GitHub Actions.

## Wygląd

Strona wygląda tak samo jak dokumentacja wersji ESP (<https://enclude.github.io/matter2supla-esp/>): zielony nagłówek w stylu płytki drukowanej, miedziane akcenty, zakładki działów u góry, tryb jasny i ciemny według ustawień systemu. Wszystko, czego potrzebuje, leży w `docs/` i jest w repozytorium, więc budowa nie wymaga żadnego skryptu ani plików z innych repozytoriów:

- `docs/css/m2s.css` - kolory, kroje pisma i wygląd nagłówka, tabel, ramek i kart; kopia pliku z repozytorium wersji ESP. Zmiany wyglądu warto wprowadzać w obu repozytoriach.
- `docs/wspolne/fonts/` - kroje Chakra Petch (nagłówki), IBM Plex Sans (tekst) i IBM Plex Mono (kod) w formacie WOFF2, z licencjami SIL Open Font License 1.1 (`LICENSE-*.txt`, publikowane razem ze stroną). Strona nie ładuje krojów z zewnętrznych serwerów (`font: false` w `mkdocs.yml`).
- `docs/wspolne/favicon.svg` - logo w nagłówku i ikona karty przeglądarki.
- `docs/js/bez-tlumaczenia.js` - oznacza kod, polecenia i adresy jako nietłumaczone (`translate="no"`), żeby tłumacz w przeglądarce ich nie zmieniał.

W `mkdocs.yml` są też rozszerzenia Markdown takie jak w wersji ESP: ramki (`!!! note`), zwijane sekcje (`??? note`), atrybuty i Markdown wewnątrz HTML (np. karty `<div class="grid cards" markdown>`), klawisze (`++ctrl+c++`) i bloki `mermaid`.

## Budowa lokalna

Taka sama jak w workflow; martwy odnośnik albo ostrzeżenie kończy ją błędem. Środowisko wirtualne trzymaj poza `/mnt/c`, a stronę buduj poza repozytorium:

```bash
uv venv /tmp/m2s-docs-venv && uv pip install -p /tmp/m2s-docs-venv "mkdocs-material>=9.7.5,<10"
NO_MKDOCS_2_WARNING=true /tmp/m2s-docs-venv/bin/mkdocs build --strict -d /tmp/m2s-site
NO_MKDOCS_2_WARNING=true /tmp/m2s-docs-venv/bin/mkdocs serve     # podgląd pod http://127.0.0.1:8000
```

Budowa z `--strict` kończy się błędem przy martwym odnośniku między stronami albo do nagłówka, więc uruchom ją przed wypchnięciem zmian.

## Układ działów

Działy i ich kolejność są takie jak w dokumentacji [wersji ESP](https://enclude.github.io/matter2supla-esp/):

| Dział (`nav` w `mkdocs.yml`) | Katalog | Co tam trafia |
| --- | --- | --- |
| Start | `docs/index.md` | czym jest bramka, od czego zacząć, gdzie zgłaszać błędy |
| Pierwsze kroki | `docs/pierwsze-kroki/` | droga od zakupu sprzętu do pierwszego sparowanego urządzenia, po kolei; każda strona kończy się odnośnikiem „Dalej:” |
| Instrukcja | `docs/instrukcja/` | codzienna obsługa: panel, kanały i grupy, kopie, aktualizacje, rozwiązywanie problemów |
| Informacje | `docs/informacje/` | opisy do sprawdzania: obsługiwane urządzenia, widok w SUPLA, jak działa bramka, polecenia CLI |
| Dla rozwijających | `docs/dla-rozwijajacych/` | architektura, tematy MQTT, testy i wydania, ta strona oraz dokumenty wewnętrzne: plan prac (z tabelą „Stan realizacji”) i ustalenia o Zigbee |

Obrazki leżą w `docs/img/` (zrzuty panelu robi skrypt `docs/img/make_screenshots.py` na przykładowych danych), wygląd w `docs/css/`, `docs/js/` i `docs/wspolne/`.

## Zrzuty panelu

Uruchom generator z katalogu głównego repozytorium. Używa panelu łącznika na `127.0.0.1:18099`, przykładowego stanu i Chromium bez okna. Nie potrzebujesz konta SUPLA ani dostępu do działającej bramki. Dla formularza Bluetooth telefonu generator symuluje dostępność Web Bluetooth. Nie paruje urządzeń i nie wysyła raportu z `/dev`.

```bash
uv venv --python 3.12 /tmp/m2s-shot-venv
uv pip install -p /tmp/m2s-shot-venv -e './bridge[dev]' playwright
/tmp/m2s-shot-venv/bin/python -m playwright install chromium
/tmp/m2s-shot-venv/bin/python docs/img/make_screenshots.py
```

Aby odświeżyć tylko wybrane ilustracje, podaj nazwy bez `panel-` i `.png`. Jeśli masz własny Chromium, podaj jego ścieżkę przed `--only`.

```bash
/tmp/m2s-shot-venv/bin/python docs/img/make_screenshots.py --only kanaly,podurzadzenie,menu,ble-telefon,parowanie-zigbee
```

Zrzuty [integracji Midea](../instrukcja/midea.md) korzystają z przykładowych odpowiedzi API. Nie wymagają klimatyzatora ani konta producenta. Zostaw puste pola logowania, tokenu i klucza.

```bash
/tmp/m2s-shot-venv/bin/python docs/img/make_screenshots.py --only midea-ustawienia,midea-konto,midea-autoryzacja,midea-sterowanie,midea-telefon,midea-potwierdzenie,midea-kanaly
```

Okno potwierdzenia w `panel-usun-podurzadzenie.png` należy do przeglądarki. Zapisz je osobno w oknie Chromium na danych przykładowych z generatora. Przy gniazdku z licznikiem otwórz szczegóły i wybierz „Usuń z SUPLA…”. Uchwyć samo okno z oboma numerami, po czym anuluj operację.

Obejrzyj wygenerowane pliki w `docs/img/`. Sprawdź, czy sekcje mają dane, czy widać właściwe przyciski i czy ilustracje nie zawierają prywatnych informacji. Przy zmianie nazwy lub kolejności sekcji sprawdź selektory w [generatorze](https://github.com/enclude/matter2supla-linux-device/blob/main/docs/img/make_screenshots.py). Wybieraj sekcję po identyfikatorze lub charakterystycznym elemencie formularza.

## Zrzuty kreatora instalacji

Przygotuj środowisko z Playwright i Chromium jak w [instrukcji dla panelu](#zrzuty-panelu). Na Linuksie uruchom [generator kreatora](https://github.com/enclude/matter2supla-linux-device/blob/main/docs/img/make_wizard_screenshots.py) z katalogu głównego repozytorium jako zwykły użytkownik.

```bash
/tmp/m2s-shot-venv/bin/python docs/img/make_wizard_screenshots.py
/tmp/m2s-shot-venv/bin/python docs/img/make_web_installer_screenshots.py
```

Własną wersję przeglądarki wskaż opcją `--chromium /ścieżka/do/chromium`. Generator uruchamia `host/wizard.sh` w pseudoterminalu z atrapami z [testów kreatora](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/tests/test_wizard.py). Odmawia instalacji w podsumowaniu. Chromium renderuje zapis terminala po zastąpieniu katalogów testowych typowymi ścieżkami i adresu bramki symbolem.

[Generator instalatora WWW](https://github.com/enclude/matter2supla-linux-device/blob/main/docs/img/make_web_installer_screenshots.py) ładuje lokalne HTML, CSS i JavaScript z `host/`. Playwright przechwytuje wszystkie żądania i odpowiada z atrapy API pod adresem w domenie `.invalid`. Scenariusz łączy kopię ESP i Zigbee2MQTT, pudełko Thread przez Wi-Fi i dongle Zigbee przez USB. Symuluje zgodę na wgranie. Nie otwiera portów, nie łączy się z bramką i nie wgrywa obrazu. Hasła, kod i identyfikator sesji powstają na czas próby i nie powinny być widoczne na obrazach.

Opcja `--only` przyjmuje nazwy po spacji, np. `--only panel panel-telefon` dla kreatora WWW i `--only konto-supla podsumowanie` dla terminala.

Obejrzyj siedem plików `kreator-*.png` i schematy `instalacja-*.svg` na [stronie instalacji skryptem](../pierwsze-kroki/instalacja.md) oraz dziesięć plików `instalator-www-*.png` na [stronie instalacji WWW](../pierwsze-kroki/instalacja-www.md). Sprawdź też szerokość 412 pikseli i rozwijaną sekcję z telefonem. Po zmianie pytań zaktualizuj scenariusze generatorów. Nie korzystaj ze zrzutów prywatnej instalacji.

## Styl

- **Krótkie zdania**, jedna myśl w zdaniu. Część czytelników korzysta z tłumacza w przeglądarce.
- **Druga osoba, tryb rozkazujący** w instrukcjach („Wpisz serwer”, „Zapisz konto”); opisy działania w trzeciej osobie („Łącznik dopisuje kanał”).
- **Strona zaczyna się od jednego-dwóch zdań**, po co jest i czego dotyczy. Kroki numerowane nagłówkami (`## 1. ...`), gdy trzeba je wykonać po kolei.
- **Jedno słowo na jedną rzecz.** Jeśli strona mówi „kanał”, nie zamieniaj go dalej na „endpoint” ani „urządzenie”.
- **Napisy z panelu dokładnie jak na ekranie**: w cudzysłowie („Zrób kopię teraz”). Polecenia, pliki, zmienne i tematy MQTT jako kod (`host/update.sh`, `M2S_WEB_PASSWORD`).
- **Ostrzeżenia w ramkach** (`!!! warning "Tytuł"`), uwagi poboczne w `!!! note`, wskazówki w `!!! tip`.
- **Zaznaczaj stan sprawdzenia.** Pisz wprost, co było uruchomione na sprzęcie (na jakim i kiedy), co sprawdzone tylko testami albo uruchomieniem bez urządzeń, a co jest niesprawdzone. Przy dłuższym opisie wydziel to akapitem „**Stan sprawdzenia:**” albo sekcją „Stan sprawdzenia”.
- **Zwykły „-”**, nigdy długie łączniki, także w nagłówkach.
- **Strona jest publiczna:** bez adresów IP, nazw hostów, nazw sieci, kont i adresów e-mail. Używaj symboli zastępczych (`<adres-rpi>`, `svrXX.supla.org`, `<hasło>`).
- Otwarte pytania oznaczaj komentarzem HTML (`<!-- TODO: ... -->`); nie widać go na stronie.

## Nowa strona

1. Dodaj plik `.md` w katalogu działu, do którego należy (tabela wyżej). Nazwa pliku małymi literami, bez polskich znaków, słowa łączone `-` (np. `instrukcja/wykresy-energii.md`).
2. Dopisz go w `nav` w `mkdocs.yml`, w odpowiednim dziale. Tytuł w `nav` taki jak nagłówek `#` strony albo jego krótsza wersja.
3. Odnośniki między stronami pisz jako ścieżki względne do plików `.md` (np. `../instrukcja/kanaly.md#grupy-świateł`); działają i na stronie, i w podglądzie na GitHubie. Kotwice to nagłówek małymi literami, z polskimi znakami, spacje zamienione na `-`.
4. Odnośniki do plików spoza `docs/` (np. `README.md` projektu, skrypty) podawaj pełnym adresem na GitHubie; względne `../` wychodzące poza `docs/` nie działają na stronie.
5. Nową funkcję opisz tam, gdzie szuka jej użytkownik (np. zakładka panelu w [Panel WWW](../instrukcja/panel.md#zakładki), nowy rodzaj urządzenia w [Obsługiwane urządzenia](../informacje/urzadzenia.md)), a szczegóły techniczne w dziale „Dla rozwijających”. Popraw też tabelę stanu w `README.md` i tabelę „Stan realizacji” w [planie](plan-esp-import-zigbee.md#stan-realizacji).
6. Gdy przenosisz albo zmieniasz nazwę strony, popraw odnośniki w `README.md`, w innych plikach repozytorium i na innych stronach, potem zbuduj stronę z `--strict`.
