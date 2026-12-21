# Zmiana połączenia radia między Wi-Fi a USB

Użyj `host/switch-radio.sh`, aby zmienić sposób połączenia tej samej płytki z działającą bramką. Wybierz jedno radio na raz. Wymagana jest bramka w wersji co najmniej 0.13.1 z działającą usługą `bridge`.

| Masz | Wybierz | Co przygotować |
| --- | --- | --- |
| Router brzegowy Thread przez Wi-Fi | `--radio=thread --to=usb` | ESP32-C5 lub ESP32-C6 z mostkiem USB-UART. Skrypt zastąpi `thread-br` obrazem `ot_rcp` UART (460800 bodów) i uruchomi OTBR na hoście. |
| Radio Thread `ot_rcp` podłączone do OTBR przez USB | `--radio=thread --to=wifi` | Ta sama płytka C5 lub C6 z mostkiem USB-UART, działający OTBR z `RCP_BAUDRATE=460800` i dane Wi-Fi. Skrypt wgra `thread-br` i przejmie pudełko według odcisku certyfikatu odczytanego po kablu. |
| Koordynator Zigbee `zigbee-ncp` przejęty już w tej bramce | `--radio=zigbee --to=usb` lub `--radio=zigbee --to=wifi` | Ta sama płytka M2S-ZNCP z dostępną konsolą USB, skonfigurowanym Wi-Fi i zachowanym przejęciem w bramce. Przy powrocie do Wi-Fi sprawdź, czy pudełko jest osiągalne w sieci. |

Do zmiany Thread potrzebujesz działającego kontrolera Matter i aktywnej sieci Thread na radiu źródłowym. Skrypt pobiera obraz firmware z najnowszego stabilnego wydania. Wymaga dostępu do internetu przy zmianie. Programator odrzuca natywne USB Serial/JTAG, ESP32-H2 i układy z aktywnym szyfrowaniem pamięci flash, Secure Boot lub ochroną trybu pobierania. W zależności od kierunku sprawdza tożsamość tej samej płytki na podstawie ID pudełka lub fabrycznego EUI-64 odczytanego przez Spinel.

Zmiana Zigbee przełącza łącze M2S-ZNCP między TLS przez Wi-Fi a USB bez wgrywania firmware i bez tworzenia sieci. Przed zmianą zamknij okno parowania. Skrypt wymaga bazy urządzeń i zapisanej kopii sieci Zigbee. W obu kierunkach potwierdza ID i przypięty odcisk certyfikatu po kablu.

!!! warning "Użyj tej samej płytki"

    Nie uruchamiaj procedury na drugim koordynatorze. Jeśli masz kopię koordynatora tej samej sieci Zigbee, trzymaj drugą płytkę odłączoną od zasilania.

## 1. Sprawdź port i plan

W systemie, w którym działa Docker bramki, przejdź do katalogu instalacji, np. `/opt/matter2supla`. Podłącz płytkę kablem USB z transmisją danych. Przy jednakowych adapterach sprawdź gniazda w `/dev/serial/by-path/`. Wyświetlenie dowiązań i planu nie otwiera konsoli radia.

```bash
ls -l /dev/serial/by-id/
sudo ./host/switch-radio.sh --plan
```

W Proxmox VE (PVE) przekaż port do kontenera LXC bramki (PCT) i uruchom skrypt wewnątrz kontenera. Skrypt musi widzieć port jako `/dev/ttyUSB*` lub `/dev/ttyACM*` i odczytać metadane USB z `/sys`. Zajętość portu sprawdź również na hoście PVE. Dla Thread przez USB przekaż do kontenera także `/dev/net/tun`, którego potrzebuje OTBR. [Przekazywanie portu do LXC](zigbee.md#port-usb-w-kontenerze-lxc-na-proxmox-ve).

!!! warning "Zaplanowana przerwa w działaniu"

    Samo otwarcie portu CH340 może zrestartować płytkę. Do podglądu użyj planu lub stanu w panelu. Zamknij dodatkowe monitory portu i sondy przed przełączeniem. Jeżeli port należy do działającej usługi tej bramki, pozostaw zwolnienie go skryptowi. Przy zmianie połączenia usługi mogą się zatrzymać lub uruchomić ponownie. Dotyczy to także kopii wykonywanej przez `host/backup.sh`.

## 2. Przełącz radio

Uruchom skrypt z uprawnieniami roota w interaktywnym terminalu. Wybierz radio. Przy przejściu z Wi-Fi wskaż port płytki. Przy przejściu z USB skrypt domyślnie wybiera port używany przez tę usługę i odrzuca pozostałe.

```bash
sudo ./host/switch-radio.sh
```

Możesz od razu podać radio, docelowe połączenie i port. Zastąp `<nazwa-portu>` nazwą urządzenia widoczną dla bramki. Jeśli brakuje stałego dowiązania, podaj ścieżkę urządzenia, np. `/dev/ttyUSB0`. Po przepięciu sprawdź, czy numer portu się nie zmienił.

```bash
sudo ./host/switch-radio.sh --radio=thread --to=usb --port='/dev/serial/by-id/<nazwa-portu>'
```

Sprawdź podsumowanie i wpisz `PRZELACZ`, aby rozpocząć. Przy przejściu Thread na Wi-Fi podaj dane Wi-Fi, gdy skrypt o nie poprosi. Przy zmianie Thread potwierdź pobranie programatora do prywatnego katalogu operacji. Po sprawdzeniu płytki i komunikatów wpisz `KOPIUJ`, aby odczytać całą pamięć flash. Po zweryfikowaniu kopii skrypt poprosi o `WGRYWAJ`. To potwierdzenie skasowania pamięci płytki i wgrania firmware dla nowego połączenia.

Bramka przenosi aktywne dane sieci Thread (dataset TLV) i zachowuje parowania Matter. Skrypt sprawdza dane sieci po zmianie i porównuje listę sparowanych urządzeń Matter. Jeśli przed zmianą odpowiadało urządzenie Matter z rolą routera Thread, skrypt wymaga ponownego odczytu z co najmniej jednego takiego urządzenia. Dla Zigbee sprawdza tożsamość koordynatora, parametry sieci i czy liczniki ramek się nie cofnęły.

## 3. Sprawdź wynik

W panelu sprawdź stan wybranego radia i dostępność wcześniej sparowanych urządzeń. Porównaj stan drugiego radia oraz dotychczasowych kanałów SUPLA. Przy Thread bez dostępnego wcześniej routera Matter porównanie parowań nie potwierdza odczytu na żywo. Sprawdź wtedy, czy z urządzeń wracają zwykłe odczyty. Przy Zigbee poczekaj na zwykłe raporty, także z urządzeń zasilanych z baterii.

## Odzyskiwanie po przerwaniu

Katalog `/var/backups/matter2supla-radio/<identyfikator>/` jest prywatny dla roota. Zawiera kopię hosta i konfiguracji. Przy zmianie Thread skrypt zapisuje tam też narzędzie do odzyskiwania flash bez internetu i kopię pamięci po zatwierdzeniu odczytu. Zachowaj katalog i nie udostępniaj jego zawartości. Kopie mogą zawierać dane sieci, klucze i dane logowania.

Jeśli skrypt zgłosi niedokończoną zmianę, pozostaw tę samą płytkę w tym samym gnieździe USB i uruchom odzyskiwanie. Skorzystaj z tego samego hosta, wersji Pythona i ścieżki portu USB. Pozostaw plik `.env` w stanie zapisanym przez skrypt. Po udanym przełączeniu kierunek zmienisz ponownie zwykłym uruchomieniem skryptu.

```bash
sudo ./host/switch-radio.sh --recover
```

Wpisz `WROC`, aby przywrócić poprzednie ustawienia i uruchomić usługi. Jeśli rozpoczęto zapis Thread, odzyskiwanie może wymagać przywrócenia całej pamięci flash. Sprawdź komunikat programu i wpisz `ODTWARZAJ`, aby potwierdzić skasowanie obecnej zawartości płytki i zapis kopii.

**Stan sprawdzenia.** Testy obejmują atrapy. Zmiany połączenia z przeprogramowaniem Thread i przełączenia Zigbee tym skryptem nie sprawdzano na fizycznej płytce.
