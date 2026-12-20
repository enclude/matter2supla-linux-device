# Instalacja w przeglądarce

Na nowym hoście uruchom jedno polecenie. Potem na telefonie lub komputerze wybierz radia, ustaw hasło i zainstaluj bramkę. Jeśli przenosisz urządzenia, po instalacji panel otworzy odpowiednie formularze importu.

!!! info "Dostępność"
    Instalator WWW jest dostępny od [wersji 0.12.0](../wydania/v0.12.0.md). Możesz też użyć [kreatora w terminalu](instalacja.md). Na działającej bramce użyj [zwykłego panelu](../instrukcja/panel.md) lub [aktualizacji](../instrukcja/aktualizacje.md).

## Uruchom instalator

1. Przygotuj [host z Linuksem](instalacja.md#zanim-zaczniesz) w swojej sieci lokalnej. Do instalacji potrzebujesz internetu. Przeglądarkę możesz uruchomić na innym urządzeniu w tej samej sieci.
2. W terminalu **na hoście bramki** uruchom poniższe polecenie. W konsoli roota pomiń `sudo`.

    ```bash
    curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash -s -- --web
    ```

    [Skrypt startowy](https://github.com/enclude/matter2supla-linux-device/blob/main/install.sh) działa jako root. Pobierze najnowsze wydanie do `/opt/matter2supla` i w razie potrzeby doinstaluje pakiety potrzebne do uruchomienia kreatora. Jeśli masz już świeży klon wersji z instalatorem WWW, wystarczy w jego katalogu uruchomić `sudo ./host/wizard.sh --web`.

3. **Zostaw terminal otwarty.** Przepisz do przeglądarki pokazany adres `https://<adres-bramki>:8098/`. Instalator ma tymczasowy certyfikat. Przed zaakceptowaniem go porównaj odcisk SHA-256 w szczegółach certyfikatu z odciskiem w terminalu. Gdy się różnią, przerwij.
4. Wpisz 12 cyfr z terminala i wybierz **Rozpocznij konfigurację**. Kod jest jednorazowy i ważny przez 15 minut. Nie udostępniaj go ani zrzutu terminala innym osobom.

[![Logowanie jednorazowym kodem do instalatora Matter2Supla](../img/instalator-www-logowanie.png)](../img/instalator-www-logowanie.png)

## 1. Punkt wyjścia

Przy nowej sieci pozostaw ustawienia domyślne i wybierz **Dalej**. Jeżeli masz już urządzenia, wybierz źródło ich konfiguracji. Możesz połączyć kopię Matter2Supla ESP z **jedną** kopią Zigbee. Na tym etapie wystarczy zaznaczyć wybór.

| Skąd przenosisz urządzenia | Co przygotować do późniejszego importu |
| --- | --- |
| [Matter2Supla ESP](../instrukcja/import-z-esp.md) | Plik `.m2s`. W panelu wybierzesz pełną migrację albo tylko sieć Thread i sparowane urządzenia Matter. |
| [Zigbee2MQTT](../instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) | Archiwum ZIP z kopią lub `coordinator_backup.json` i opcjonalnie plik z nazwami urządzeń. |
| [Zigbee2Supla (Z2S)](../instrukcja/zigbee.md#kopia-z-z2s-zigbee2supla) | Obraz `zb_storage` o rozmiarze 16 KiB oraz [adres IEEE starego koordynatora](../instrukcja/zigbee.md#jak-odczytać-ieee-koordynatora-z2s-na-esp32-c6). Import jest eksperymentalny. |

[![Wybór kopii ESP i Zigbee2MQTT z osobną zgodą na import ESP](../img/instalator-www-import.png)](../img/instalator-www-import.png)

!!! warning "Dostęp do hosta"
    Dla `.m2s` zaznacz osobno **Zezwalam na import z panelu**. Włączysz też odtwarzanie kopii i przywracanie stanu początkowego. Posiadacz hasła panelu uzyska pełną kontrolę nad hostem. Jeśli chcesz przenieść wyłącznie Zigbee, zostaw tę opcję wyłączoną. [Jak wyłączyć ją po imporcie](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone).

## 2. Radia

Dla Thread i Zigbee wybierz osobno sposób połączenia. Schemat obok formularza pokazuje, które kable będą potrzebne **po instalacji**.

| Twój zestaw | Co wybrać |
| --- | --- |
| Wyłącznie urządzenia Matter przez Wi-Fi | Pomiń Thread i Zigbee. |
| Jeden ESP32-C5 lub C6 do Matter przez Thread | Dla Thread wybierz **Pudełko przez Wi-Fi** lub **Radio przy USB**. Pomiń Zigbee. |
| Jeden ESP32-C5 lub C6 do Zigbee oraz urządzenia Matter przez Wi-Fi | Pomiń Thread. Dla Zigbee wybierz **Pudełko przez Wi-Fi** lub **Radio przy USB** i **Płytka ESP z zigbee-ncp**. |
| Dongle Zigbee i brak Thread | Pomiń Thread. Dla Zigbee wybierz **Radio przy USB** i typ dongla. |
| Pudełko Thread i dongle Zigbee | Dla Thread wybierz **Pudełko przez Wi-Fi**, dla Zigbee **Radio przy USB**. Taki przykład pokazują zrzuty. |
| Dwa radia | Użyj dwóch oddzielnych urządzeń. Zobacz schematy [USB](instalacja.md#oba-radia-przez-usb), [Wi-Fi](instalacja.md#oba-radia-przez-wi-fi) i [połączenia mieszanego](instalacja.md#thread-przez-usb-zigbee-przez-wi-fi). |

[![Wybór radia Thread przez Wi-Fi i koordynatora Zigbee na USB](../img/instalator-www-radia.png)](../img/instalator-www-radia.png)

??? example "Tak wygląda ten krok na telefonie"
    [![Pionowy układ opcji i schematu na ekranie o szerokości 412 pikseli](../img/instalator-www-radia-telefon.png)](../img/instalator-www-radia-telefon.png)

Przy imporcie z Z2S kreator wybiera [pudełko Zigbee przez Wi-Fi](../instrukcja/zigbee.md#pudełko-zigbee-z-koordynatorem). Sprawdź [który firmware wybrać](sprzet.md#który-firmware-wybrać). Dla Zigbee2MQTT możesz pozostawić dotychczasowy zgodny dongle.

## 3. Podłączenie

1. Wskaż połączenie z siecią lokalną, zwykle `eth0`. Do obsługi Thread potrzebne jest IPv6.
2. Podłącz radia do **hosta bramki**. Na Proxmoxie [przekaż porty do kontenera](../instrukcja/zigbee.md#port-usb-w-kontenerze-lxc-na-proxmox-ve). **Odśwież listę** wyszukuje urządzenia bez otwierania portów.
3. Jeśli konfigurujesz ESP, zatrzymaj inne programy korzystające z płytek. Sprawdź to również na hoście Proxmox. **Sprawdź firmware** odpytuje wolne płytki ESP i może zrestartować płytkę z mostkiem CH340.
4. Wybierz port dla każdego radia. Zachowaj zgodny firmware. Dla nowej lub nierozpoznanej płytki możesz zaplanować wgranie. Sam brak odpowiedzi nie oznacza pustej pamięci. [Sprawdź obsługiwane płytki i rodzaje USB](instalacja.md#wykrywanie-i-przygotowanie-radia-przez-usb).
5. Dla pudełka Wi-Fi wpisz dane sieci lub zachowaj działające ustawienia. ESP32-C6 potrzebuje 2,4 GHz. Standardowy ESP32-C5 działa w obu pasmach. Przy dobrym zasięgu wybierz 5 GHz. [Wariant C5 z kluczami Zigbee2MQTT](sprzet.md#radio-zigbee) wymaga 5 GHz. Pozostaw kabel do zakończenia przejęcia. Jeśli pudełko jest już skonfigurowane w sieci, możesz wybrać **Przejmę później w panelu**.

[![Dwa rozpoznane porty, plan wgrania na ESP oraz ustawienia Wi-Fi i przejęcia](../img/instalator-www-porty.png)](../img/instalator-www-porty.png)

## 4. Panel i konto

Pozostaw **W sieci lokalnej · HTTPS**, aby korzystać z panelu na telefonie. Wpisz hasło albo wybierz **Wylosuj hasło** i zachowaj je w menedżerze haseł. Do parowania Matter możesz użyć [telefonu z Androidem](parowanie.md#bluetooth-telefonu-zamiast-serwera) lub dostępnego adaptera Bluetooth.

Wpisz **e-mail konta SUPLA**. Dla SUPLA Cloud zostaw pole **Serwer SUPLA (opcjonalny)** puste. Klient ustali serwer przez HTTPS na podstawie e-maila i identyfikatora bramki (GUID). Dla prywatnej instancji wpisz nazwę jej serwera.

[![Ustawienia dostępu do panelu, Bluetooth i konta SUPLA z pustym polem serwera](../img/instalator-www-panel.png)](../img/instalator-www-panel.png)

??? example "Tak wygląda ten krok na telefonie"
    [![Pola e-maila i opcjonalnego serwera na ekranie o szerokości 412 pikseli](../img/instalator-www-panel-telefon.png)](../img/instalator-www-panel-telefon.png)

Konto możesz też [uzupełnić później w panelu](pierwsze-uruchomienie.md#3-wpisz-konto-supla). Przy pełnej migracji ESP konto pochodzi z kopii. Jeśli przeniesiesz tylko sieć i urządzenia, wpiszesz je w panelu po imporcie.

W **Ustawieniach zaawansowanych** zmienisz godzinę codziennej kopii, dostęp do odtwarzania i aktualizacji oraz sposób usuwania kanałów SUPLA. Zwykle wystarczą [ustawienia domyślne](instalacja.md#pozostałe-ustawienia).

## 5. Sprawdzenie i instalacja

W podsumowaniu porównaj role i porty płytek. Sprawdź też uprawnienia panelu. Możesz wrócić do każdego ustawienia przyciskiem **Zmień**. Jeśli wszystko się zgadza, wybierz **Zainstaluj bramkę**.

[![Podsumowanie importu, połączeń, dostępu i planowanego wgrania firmware](../img/instalator-www-podsumowanie.png)](../img/instalator-www-podsumowanie.png)

Jeśli zaplanowano wgranie, sprawdź port, model, pamięć i nazwę firmware. **Wgranie kasuje całą pamięć płytki**. Tylko gdy masz pewność, że to właściwa płytka, wpisz `WGRYWAJ` i wybierz **Wgraj firmware**. Każda płytka wymaga osobnego potwierdzenia w ciągu 5 minut. Anulowanie zatrzyma instalację. Płytki zaprogramowane wcześniej zachowają nowy firmware.

[![Osobne potwierdzenie wgrania na jedną płytkę po sprawdzeniu jej pamięci](../img/instalator-www-firmware.png)](../img/instalator-www-firmware.png)

Instalator przygotuje Dockera, skonfiguruje host i uruchomi usługi. Pierwsze pobranie obrazów może potrwać kilka minut. Nie odłączaj zasilania.

## Przejdź do bramki

[![Gotowa bramka z odnośnikiem do formularzy importu w panelu](../img/instalator-www-gotowe.png)](../img/instalator-www-gotowe.png)

Wybierz **Otwórz panel**. Zapamiętaj adres panelu na porcie **8099**. Ma on [własny certyfikat](../instrukcja/panel.md#https). Zaloguj się hasłem z kroku 4. Instalator na porcie 8098 zamknie się sam po 10 minutach od zakończenia pracy.

- **Bez kopii** przejdź do [pierwszego uruchomienia](pierwsze-uruchomienie.md) i parowania urządzeń.
- **Z kopią** panel poprowadzi Cię przez wybrane formularze. Przed importem wyłącz poprzednią bramkę lub zatrzymaj Zigbee2MQTT i jego automatyczny start. Nie uruchamiaj dwóch koordynatorów tej samej sieci.
- **Z dwiema kopiami** najpierw zaimportuj `.m2s`. Jeśli panel o to poprosi, wgraj sieć Thread z kopii na przejęte pudełko. Dopiero potem przenieś Zigbee. Wcześniejszy zapis nazw urządzeń Zigbee lub dodanie kanałów może zablokować import ESP.

Każdy import zatwierdzasz oddzielnie. Samo otwarcie odnośnika nie zmienia sieci. Kopie zawierają poufne dane, przechowuj je prywatnie.

## Gdy instalator nie rusza

| Co widzisz | Co zrobić |
| --- | --- |
| Kod wygasł lub karta została zamknięta przed instalacją | Zakończ oczekujący kreator w terminalu i uruchom ponownie `sudo ./host/wizard.sh --web` z katalogu projektu. Kod działa w jednej sesji. |
| Terminal pokazuje `127.0.0.1` | Na swoim komputerze otwórz tunel `ssh -L 8098:127.0.0.1:8098 <użytkownik>@<adres-bramki>`. Otwórz `https://127.0.0.1:8098/`. |
| Wgranie anulowano lub wystąpił błąd przed utworzeniem konfiguracji | Wybierz **Popraw ustawienia**. Wskaż płytki ponownie i wpisz hasła. Każde wgranie wymaga nowej zgody. |
| Panel jeszcze nie odpowiedział | Poczekaj na start usług i ponów otwarcie panelu. Sprawdź `/var/log/matter2supla-install.log` na hoście. |
| Kreator znalazł istniejącą konfigurację | Otwórz panel na porcie 8099 lub uruchom `sudo ./host/wizard.sh` w katalogu projektu. Zachowaj dotychczasowe dane. |

Zrzuty pochodzą z Chromium z przykładowymi danymi. Przebieg sprawdzono na lokalnym serwerze HTTPS, z symulowanym sprzętem i usługami.
