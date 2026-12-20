# Pierwsze uruchomienie

Jeśli w [instalatorze WWW](instalacja-www.md) lub [kreatorze w terminalu](instalacja.md) zaznaczyłeś migrację, otwórz odnośnik z końca instalacji. Zaloguj się i [dokończ import](instalacja-www.md#przejdź-do-bramki) przed dodaniem urządzeń i kanałów. W razie przerwy wróć do tego samego adresu. Przycisk **Otwórz panel** w widoku „Pierwsze uruchomienie” pozwala wyjść bez wczytywania kopii.

Przy nowej sieci i donglu USB instalator zakłada sieć Thread. Jeśli odłożyłeś przejęcie pudełka, [wybierz je jako radio Thread](pudelko-radiowe.md). Poniżej sprawdzisz połączenie z SUPLA i gotowość do parowania.

## 1. Pozwól na nowe urządzenia w SUPLA Cloud

SUPLA Cloud przyjmuje nowe urządzenie tylko wtedy, gdy włączona jest rejestracja nowych urządzeń. Zaloguj się do [SUPLA Cloud](https://cloud.supla.org) i włącz ją („Moja SUPLA” → rejestracja urządzeń), zanim przejdziesz dalej.

Zanotuj przy okazji **adres serwera SUPLA** (np. `svrXX.supla.org`); widać go w SUPLA Cloud i w aplikacji, w ustawieniach konta. Przyda się w kroku 3.

## 2. Otwórz panel

`host/install.sh` na końcu wypisuje adres panelu:

- **z opcją `--lan`:** `https://<adres-rpi>:8099`; hasło jest w pliku `.env` w katalogu projektu (zmienna `M2S_WEB_PASSWORD`). Przeglądarka ostrzeże o certyfikacie, dopóki nie zainstalujesz urzędu bramki (pobranie: zakładka „Ustawienia” → „System” → HTTPS i certyfikat albo odnośnik na stronie logowania; opis: [HTTPS](../instrukcja/panel.md#https)). Stary adres `http://` przekierowuje na `https://`,
- **bez `--lan`:** panel działa tylko na samym hoście (`127.0.0.1:8099`); dopóki nie ustawisz hasła (baner u góry panelu), jest tylko do podglądu. Z innego komputera otwórz go przez tunel SSH: `ssh -L 8099:127.0.0.1:8099 <użytkownik>@<adres-rpi>` i wejdź na `http://localhost:8099`.

Panel z sieci LAN pyta o hasło (formularz z samym hasłem). Zalogowana przeglądarka pamięta sesję przez 180 dni.

![Panel: logowanie](../img/panel-logowanie.png)

Jak włączyć dostęp z LAN później, jak działa logowanie i dostęp ze skryptów: [Panel WWW](../instrukcja/panel.md#dostęp).

!!! warning "Tylko w sieci lokalnej"
    Panel z sieci działa po HTTPS z certyfikatem urzędu bramki ([HTTPS](../instrukcja/panel.md#https)). Z `M2S_WEB_TLS=off` w `.env` działa po HTTP - hasło, kody parowania i pobierane kopie zapasowe idą wtedy przez sieć jawnym tekstem. W obu przypadkach **nie wystawiaj portu 8099 do Internetu**.

## 3. Wpisz konto SUPLA

Bez wpisanego konta panel otwiera się na zakładce „Ustawienia” → „System”, na formularzu „Konto SUPLA”.

![Sekcja „Konto SUPLA”](../img/panel-konto-supla.png)

Wpisz **serwer** (np. `svrXX.supla.org`, bez `https://` i portu) oraz **e-mail konta**, potem „Zapisz konto”.

- Dane trafiają do `config/supla/account.json` (uprawnienia 600, poza repozytorium) i mają pierwszeństwo przed `SUPLA_SERVER` / `SUPLA_MAIL` z `.env`.
- Po zapisie `supla-device` uruchamia się ponownie z nowymi danymi. Konfiguracja SUPLA powstaje dopiero, gdy istnieje co najmniej jeden kanał, więc do pierwszego parowania kontener `supla` czeka (w dzienniku: „czekam na /etc/supla-device/supla-device.yaml”).
- Po pierwszym połączeniu w SUPLA Cloud pojawi się urządzenie **„Matter2Supla”**. Funkcję kanału (np. „włącznik zasilania”) ustawia się w Cloud.

Konto albo serwer zmienia się później tym samym formularzem. Nazwy kanałów z panelu trafiają do SUPLA jako nazwy początkowe przy pierwszej rejestracji kanału, także po zmianie konta albo serwera ([Nazwy kanałów](../instrukcja/kanaly.md#nazwy-kanałów)).

## 4. Sprawdź gotowość do parowania

W nagłówku panelu znaczniki „MQTT” i „Matter · wersja” pokazują połączenie łącznika z brokerem i kontrolerem.

![Panel: widok całości](../img/panel.png)

To samo z wiersza poleceń:

```bash
docker compose run --rm bridge nodes
```

Przy parowaniu Matter over Thread kontroler powinien mieć `dataset Thread ustawiony: True`. `Bluetooth: True` dotyczy adaptera serwera; przy Bluetoothie telefonu sprawdź w formularzu parowania „Bluetooth: ten telefon” i tryb pośrednika ([instrukcja](parowanie.md#bluetooth-telefonu-zamiast-serwera)). Przy samym Matter over Wi-Fi dataset nie jest potrzebny, a przy samym Zigbee żaden z tych dwóch warunków nie jest wymagany. Jeśli konfigurujesz parowanie przez adapter serwera:

- dataset: [Instalacja, krok 10](instalacja.md#10-dataset-thread-dla-kontrolera),
- Bluetooth: [Instalacja, kroki 5 i 7](instalacja.md#5-wi-fi-i-bluetooth) oraz [Rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#kontroler-nie-ma-bluetootha).

Codzienna kopia zapasowa jest już włączona. Po pierwszym parowaniu pobierz jedną kopię i trzymaj ją poza urządzeniem ([Kopia zapasowa](../instrukcja/kopia-zapasowa.md)).

Dalej: [Parowanie](parowanie.md).
