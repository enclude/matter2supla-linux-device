# Test parowania Zigbee i podurządzeń SUPLA

Uruchom z katalogu głównego repozytorium. Potrzebne są Docker, OpenSSL i Python 3 z `paho-mqtt` 2.x (jest w środowisku testowym łącznika).

```sh
docker build -t matter2supla-sd-pairing-test supla-device
python supla-device/tests/test_zigbee_pairing.py
```

Skrypt uruchamia obraz SUPLA, Mosquitto i atrapę serwera SUPLA przez SRPC z TLS we wspólnej przestrzeni sieciowej z samą pętlą zwrotną. Nie otwiera portów na hoście. Używa fikcyjnego konta i certyfikatu testowego, które usuwa wraz z kontenerami po sprawdzeniu. Potrzebuje obrazów `python:3.13-alpine` i `eclipse-mosquitto:2` (Docker pobierze je, jeśli ich nie ma).

Sprawdza flagę rejestracji, odmowę przy braku autoryzacji lub odpowiedzi łącznika, potwierdzenie otwarcia, zajęte okno, powtórne polecenie, sukces i timeout. Urządzenie Zigbee i łącznik zastępuje testowy klient MQTT.

Sprawdza też identyfikatory podurządzeń w rejestracji kanałów, flagi usuwania kanałów, nazwę i wersję przesłane oddzielnym komunikatem SRPC, puste pola kodu produktu i numeru seryjnego oraz odmowę uruchomienia przy powtórzonym kanale.

Polecenie Identify dowolnego kanału w obsługiwanej grupie trafia na MQTT z numerem wybranego kanału. Test sprawdza flagę kanału, brak retain, odmowę dla innych grup, brak autoryzacji i odrzucenie danych polecenia.

Test sprawdza też, czy opcja `m2s.meter_links` ustawia w ramce konfiguracji przekaźnika domyślny numer licznika. Obejmuje brak wpisu, błędne wskazanie czujnika i prawidłowe powiązanie z kanałem MatterMeter.

## Test termostatu i termometru Midea

```sh
docker build -t m2s-supla-midea:test supla-device
python supla-device/tests/test_midea_ac.py
```

Próba programu tygodniowego obejmuje wymianę konfiguracji, odmowę przy błędnej temperaturze lub numerze programu, przejście między trybami, restart z zachowaniem planu i powrót do poprzedniego ustawienia ręcznego. Granice kwadransów i zmianę czasu w strefie Europe/Warsaw sprawdzisz osobno w obrazie z kompilatorem.

```sh
docker build --target build -t m2s-supla-midea:build supla-device
docker run --rm --network none -v "$PWD/supla-device:/tests:ro" \
  --entrypoint sh m2s-supla-midea:build -c \
  'c++ -std=c++17 -I/src/supla-device/src /tests/tests/test_midea_schedule.cpp -o /tmp/test && /tmp/test'
```

Test integracyjny używa atrap klimatyzatora i serwera SUPLA oraz lokalnego Mosquitto w odizolowanej przestrzeni sieciowej. Sprawdza rejestrację, powiązanie z termometrem na kanale 0, pracę bez termometru, mapowanie trybów i nastaw, potwierdzanie stanu odczytem i brak retain dla poleceń. Obejmuje również odczyt temperatury, odmowę przy niedostępności, ignorowanie zachowanego stanu, wygaśnięcie danych oraz ponowne połączenie z brokerem.

## Test licznika DTSU

```sh
docker build -t m2s-supla-dtsu:integration-test supla-device
python supla-device/tests/test_dtsu_meter.py
```

Test odczytuje ramki rejestracji i pomiarów SRPC z tego samego obrazu, który przyjmuje dane z lokalnego Mosquitto. Sprawdza jeden kanał z trzema fazami, częstotliwość, pomiary ze znakiem i zakres prądu powyżej 65 A.

Przy wysyłaniu kWh sprawdza obie sumy na L3, flagi energii czynnej, krótką wartość kanału, zmianę samego eksportu oraz zera i granice zakresów. Po wyłączeniu wysyłania kWh sprawdza wyczyszczenie sum i flag przy zachowaniu pomiarów faz.

Niepełna próbka, komunikat `{"online":false}`, 15 s bez danych oraz krótki restart brokera powinny przełączyć kanał w stan offline. Powtórzenie tych samych liczb w nowej próbce przedłuża ich ważność. Po wyjęciu DTSU z konfiguracji test sprawdza zachowanie numerów i definicji pozostałych kanałów.

## Test automatycznego wyboru serwera SUPLA

Uruchom z katalogu głównego repozytorium.

```sh
docker build --target build -t m2s-supla-autodiscover:build supla-device
sh supla-device/tests/test_supla_autodiscover.sh
```

Budowa może pobrać zależności. Sam test uruchamia etap `build` w kontenerze bez sieci, na fikcyjnych danych. Sprawdza start klienta z samym e-mailem, użycie zapisanego wyniku po restarcie i odrzucenie go przy zmianie e-maila, GUID lub przejściu na serwer podany ręcznie. Wynik wyszukiwania podstawia przez natywne API zapisu SDK, dzięki czemu nie kontaktuje się z SUPLA Cloud.
