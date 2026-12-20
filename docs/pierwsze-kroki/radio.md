# Radio Thread: wgraj firmware

Płytka ESP32-C5 albo ESP32-C6 pracuje jako **RCP** (Radio Co-Processor): samo radio 802.15.4, którym przez port szeregowy steruje border router (`otbr`) na hoście. Wgrywasz na nią niezmieniony przykład `examples/openthread/ot_rcp` z ESP-IDF; jest to wariant dongla USB. Dla pudełka w Wi-Fi użyj własnego firmware z tego repozytorium: [Pudełko radiowe Thread](pudelko-radiowe.md). Jaką płytkę wybrać i jak ją podłączyć: [Wybierz sprzęt](sprzet.md#radio-thread).

!!! warning "Wgranie kasuje płytkę"
    **Wgranie `ot_rcp` kasuje całą pamięć płytki**: dotychczasowy firmware i jego dane (np. parowania, jeśli płytka pracowała wcześniej jako samodzielna bramka). Tej operacji nie da się cofnąć.

## Z przeglądarki (zalecane)

Strona **<https://matter2supla.zjawa.tech>** wgrywa gotowy firmware jednym kliknięciem, bez Dockera, ESP-IDF i esptoola:

1. Otwórz stronę w Chrome albo Edge na komputerze. Przeglądarka musi mieć dostęp do portu szeregowego (Web Serial); strona sama ostrzega, gdy go nie ma.
2. Podłącz płytkę kablem USB do portu **UART** płytki.
3. W sekcji „Radio Thread” wybierz **„Dongle USB”**, kliknij „Wgraj radio Thread”, wybierz port z listy i poczekaj na komunikat o zakończeniu. Jeśli połączenie się nie udaje, przytrzymaj przycisk BOOT na płytce podczas startu wgrywania.

Strona sama rozpoznaje układ i rodzaj gniazda. Firmware to ten sam niezmieniony `ot_rcp` z ESP-IDF v5.5, budowany dla ESP32-C5, ESP32-C6 i ESP32-H2, w wariancie dla mostka USB-UART (UART0, 460800 bodów) i dla wbudowanego portu USB układu. Przy przycisku widać wersję ESP-IDF, z której powstał firmware, a pod nim listę plików z sumami SHA-256 do wgrania esptoolem. Wgrywanie dzieje się w przeglądarce; na serwer strona wysyła tylko zapis konsoli i tylko na Twoje kliknięcie ([Dane diagnostyczne](../informacje/dane-diagnostyczne.md)).

Na tej samej stronie są też:

- **„Radio Zigbee” - „Dongle USB”** - ten sam firmware `ot_rcp` na drugą płytkę, która pracuje jako radio Zigbee ([Zigbee](../instrukcja/zigbee.md)),
- **„Radio Thread” - „Pudełko radiowe Wi-Fi”** - firmware z tego repozytorium dla ESP32-C6 i C5 (router graniczny Thread z Wi-Fi, Wi-Fi ustawiane zaraz po wgraniu); pierwsze uruchomienie na ESP32-C6 2026-12-17, opis w [Pudełko radiowe w sieci](pudelko-radiowe.md),
- zakładka **„Konsola”** - podgląd tego, co wypisuje płytka, polecenia dla pudełka radiowego, wysłanie zapisu autorom i podgląd na żywo,
- strona **`/dev`** (odnośnik „dla rozwijających” w stopce) - wersja rozwojowa z gałęzi `main` obok wydania, wszystkie pliki z sumami i zestaw diagnostyczny pudełka.

- **„Radio Zigbee” - „Pudełko Zigbee Wi-Fi”** - koordynator Zigbee na płytce ESP32-C5 albo C6, w Wi-Fi albo przy USB; sieć Zigbee działa na płytce ([Zigbee](../instrukcja/zigbee.md#pudełko-zigbee-z-koordynatorem)).

Starsze pudełko Zigbee z samym radiem (`zigbee-rcp`) zostało wycofane ze strony 2026-12-18 ([Zigbee](../instrukcja/zigbee.md#wycofane-pudełko-z-samym-radiem-zigbee-rcp)).

Skąd strona bierze firmware: wydanie to pliki dołączone do wydania na GitHubie (budowane w GitHub Actions), a wersja rozwojowa jest budowana na serwerze strony z każdej zmiany firmware w `main`. Dopóki żadne wydanie nie zawiera firmware, strona główna pokazuje wersję rozwojową. Obrazy nie są podpisane.

**Stan sprawdzenia:**

- **ESP32-C5, wariant UART:** wgranie przez stronę zakończyło się powodzeniem, a po restarcie płytka startuje z wgranego firmware (log ROM kończy się na `entry ...`, potem cisza, bo `ot_rcp` nie wypisuje nic na UART). Praca tak wgranej płytki w bramce (odpowiedź `rcp version` w OTBR) nie była jeszcze sprawdzana. W bramce na sprzęcie sprawdzony jest ten sam firmware dla ESP32-C5 wgrany esptoolem (opis niżej).
- **ESP32-C6, wariant UART** (2026-12-16): płytka z firmware ze strony działa jako radio Thread po USB; border router pracował z nią jako `leader` na odtworzonym datasecie sieci Thread.
- **ESP32-H2 i wariant dla wbudowanego portu USB** nie były sprawdzane w bramce. Przy wbudowanym porcie USB dongle zgłasza się na hoście jako `/dev/ttyACM0`, a nie `/dev/ttyUSB0`.

Jak przejąć pudełko radiowe w panelu i przenieść na nie sieć Thread: [Pudełko radiowe w sieci](pudelko-radiowe.md).

Kod strony i sposób jej uruchomienia u siebie: [`webflasher/`](https://github.com/enclude/matter2supla-linux-device/blob/main/webflasher/README.md).

## Własna budowa w Dockerze

Nie wymaga instalowania ESP-IDF; potrzebny jest tylko Docker. Można to zrobić na dowolnym komputerze, niekoniecznie na docelowym hoście.

```bash
./host/build-rcp-docker.sh rcp-build
```

Skrypt uruchamia obraz `espressif/idf:release-v5.5`, buduje `ot_rcp` dla celu `esp32c5` i zapisuje w katalogu `rcp-build/` (jest w `.gitignore`) trzy pliki: `bootloader.bin`, `partition-table.bin`, `esp_ot_rcp.bin`. Na końcu wypisuje polecenia do wgrania.

Sprawdzone: budowa z ESP-IDF v5.5.6. Skrypt buduje tylko obraz dla ESP32-C5.

## Wgranie przez esptool

Potrzebny `esptool` w wersji 5 lub nowszej (`pip install esptool`). Wgrywać można z dowolnego systemu, w którym płytka ma port szeregowy: w Linuksie zwykle `/dev/ttyUSB0`, w Windows `COMx` (po instalacji sterownika mostka, np. CH340).

W katalogu z plikami `.bin`:

```bash
esptool --chip esp32c5 --port <PORT> erase-flash
esptool --chip esp32c5 --port <PORT> --baud 460800 write-flash --flash-mode dio --flash-freq 80m \
    --flash-size 2MB 0x2000 bootloader.bin 0x8000 partition-table.bin 0x10000 esp_ot_rcp.bin
```

Sprawdzone: wgranie z Windows przez port `COM`; po wgraniu RCP odpowiadał na zapytanie o wersję przy 460800 bodów. Wgrywanie z Linuksa tymi samymi poleceniami: nieuruchamiane.

## Alternatywa: zainstalowane ESP-IDF (nieuruchamiane)

Jeśli masz ESP-IDF 5.5.x, skrypt buduje i wgrywa jednym poleceniem:

```bash
source ~/esp/esp-idf/export.sh
./host/flash-rcp.sh /dev/ttyUSB0
```

Skrypt wykonuje `idf.py set-target esp32c5`, `idf.py build` i `idf.py -p <port> erase-flash flash`. Nie był uruchamiany.

## Sprawdzenie po podłączeniu do hosta

Po wpięciu dongla do hosta i uruchomieniu border routera ([Instalacja](instalacja.md)):

```bash
docker exec otbr ot-ctl rcp version
```

Polecenie powinno zwrócić wersję firmware RCP. Jeśli `otbr` nie widzi radia: [Rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#border-router-nie-widzi-dongla-spinel_driver--init-failure).

Przejdź do [instalacji bramki skryptem](instalacja.md).
