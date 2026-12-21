# Instalacja bramki skryptem

Kreator przygotuje system, połączy radia i uruchomi panel. Wybierz [USB](#oba-radia-przez-usb), [Wi-Fi](#oba-radia-przez-wi-fi) albo [połączenie mieszane](#thread-przez-usb-zigbee-przez-wi-fi). Do samego Matter over Wi-Fi możesz pominąć oba radia.

Wolisz ustawić bramkę na telefonie? Przy pierwszej instalacji możesz przejść przez te same ustawienia [w przeglądarce](instalacja-www.md). Od wersji 0.12.0 oba kreatory pytają o przeniesienie urządzeń.

## Zanim zaczniesz

- Przygotuj Raspberry Pi, komputer lub [maszynę wirtualną](proxmox-vm.md) z 64-bitowym Debianem, Ubuntu lub Raspberry Pi OS (amd64 albo arm64). Uruchom skrypt w terminalu Linuksa. Instalator odrzuca WSL i kontenery Dockera.
- Podłącz host do LAN, najlepiej kablem Ethernet. Pozostaw włączone IPv6 i multicast, w tym mDNS. Pudełka Wi-Fi i bramka muszą widzieć się w tej samej sieci lokalnej. Wyłącz izolację klientów w tej sieci.
- Jeśli w minimalnym systemie brakuje `curl`, zainstaluj go przez `sudo apt update && sudo apt install curl ca-certificates`. W konsoli roota pomiń `sudo`.
- Do równoczesnej obsługi Thread i Zigbee przygotuj [dwa osobne radia](sprzet.md). Do pierwszej konfiguracji pudełka Wi-Fi przyda się kabel USB z transmisją danych. W [kontenerze LXC na Proxmox VE](../instrukcja/zigbee.md#port-usb-w-kontenerze-lxc-na-proxmox-ve) najpierw przekaż wybrane porty do kontenera.

!!! warning "Sprawdź, kto korzysta z portów USB"
    Samo otwarcie portu CH340 może zrestartować radio. Zamknij monitor portu i zatrzymaj poprzednie oprogramowanie, zanim udostępnisz płytkę kreatorowi. Kreator pomija zajęte porty i porty tej instalacji. W LXC widzi tylko procesy wewnątrz kontenera, więc sprawdź porty również na hoście Proxmox i w innych kontenerach.

## Instalacja jednym poleceniem

Uruchom na hoście bramki. Skrypt pobierze najnowsze wydanie do `/opt/matter2supla` i otworzy [kreator](#kreator). Przy istniejącej instalacji zaproponuje aktualizację albo ponowną konfigurację. Wersję 0.5.x lub starszą przenieś według [instrukcji aktualizacji](../instrukcja/aktualizacje.md#aktualizacja-z-wersji-05x-i-starszych).

```bash
curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash
```

Polecenie uruchamia pobrany kod jako root. Jeśli chcesz najpierw przejrzeć [skrypt startowy](https://github.com/enclude/matter2supla-linux-device/blob/main/install.sh) albo z góry wybrać radia, **zamiast polecenia powyżej** pobierz plik i go przeczytaj.

```bash
curl -fsSLo m2s-install.sh https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh
less m2s-install.sh
```

Następnie uruchom `sudo bash m2s-install.sh` lub **jedno** z poleceń przy schematach poniżej. Opcje wybierają rodzaj połączenia. Kreator nadal zapyta o pozostałe ustawienia i pokaże podsumowanie.

## Przykłady połączeń

Jeśli działająca bramka ma korzystać z tej samej płytki przez inne łącze, zobacz [zmianę połączenia radia między Wi-Fi a USB](../instrukcja/zmiana-polaczenia-radia.md). Skrypt wykona kopię i zmieni konfigurację jednej płytki.

ESP32-C5 i ESP32-C6 sprawdzą się w obu rolach. Zobacz [który firmware wybrać do Matter przez Thread i do Zigbee](sprzet.md#który-firmware-wybrać).

Schematy pokazują połączenia po instalacji. Przy dwóch podobnych płytkach oznacz kable i gniazda przed wyborem. Dla radia na stałe przy USB wybierz unikatową nazwę w `/dev/serial/by-id/` lub ścieżkę w `/dev/serial/by-path/` związaną z gniazdem. Po restarcie `/dev/ttyUSB0` może wskazać inny port.

### Oba radia przez USB

![Dwa kable USB łączą host z radiem Thread i donglem Zigbee](../img/instalacja-usb.svg)

Podłącz radio Thread z `ot_rcp` i dongle Zigbee z firmware koordynatora. Dla Sonoff ZBDongle-P wybierz `znp`. Dla ZBDongle-E wybierz `ezsp`.

```bash
sudo bash m2s-install.sh \
  --thread=usb --zigbee=usb \
  --zigbee-radio=znp
```

Jeśli drugim radiem jest ESP32-C5 lub C6 z `zigbee-ncp`, użyj poniższego wariantu. Oba kable zostają przy hoście.

```bash
sudo bash m2s-install.sh \
  --thread=usb --zigbee=ncp-usb
```

Osobna opcja `--zigbee=esp` dotyczy płytki z `ot_rcp` i eksperymentalnym stosem Ziggurat na hoście. Zobacz [warianty radia Zigbee](../instrukcja/zigbee.md#radio).

### Oba radia przez Wi-Fi

![Host przez Ethernet i dwa pudełka przez Wi-Fi w tej samej sieci LAN](../img/instalacja-wifi.svg)

Przygotuj pudełko Thread (`thread-br`) i koordynator Zigbee (`zigbee-ncp`). Do Zigbee polecamy ESP32-C5. Standardowy firmware obsługuje Wi-Fi 2,4 i 5 GHz. [Wariant C5 z kluczami Zigbee2MQTT](sprzet.md#radio-zigbee) wymaga 5 GHz. ESP32-C6 łączy się z Wi-Fi w paśmie 2,4 GHz. Przy [przenoszeniu sieci z Zigbee2MQTT](../instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) sprawdź wymagania firmware **przed wgraniem**.

```bash
sudo bash m2s-install.sh \
  --thread=box --zigbee=ncp
```

Do przygotowania i przejęcia podłącz obie płytki do hosta przez USB. Po zakończeniu kreatora umieść je w zasięgu Wi-Fi i podłącz do osobnego zasilania. Jeśli pudełka mają już ustawione Wi-Fi, możesz je też przejąć później w panelu.

### Thread przez USB, Zigbee przez Wi-Fi

![Radio Thread po USB przy hoście i koordynator Zigbee w sieci Wi-Fi](../img/instalacja-mieszana.svg)

Pozostaw radio Thread z `ot_rcp` przy hoście. Płytkę Zigbee z `zigbee-ncp` podłącz do USB na czas konfiguracji.

```bash
sudo bash m2s-install.sh \
  --thread=usb --zigbee=ncp
```

W odwrotnym układzie wybierz `--thread=box` oraz `--zigbee=usb` dla dongla lub `--zigbee=ncp-usb` dla koordynatora ESP przy USB. Bez Thread wybierz `--thread=none`, a bez Zigbee wybierz `--zigbee=none`.

## Kreator

Naciśnij Enter, aby przyjąć proponowaną odpowiedź. Jeśli masz już zainstalowaną bramkę, możesz ponownie otworzyć kreator z katalogu `/opt/matter2supla` poleceniem `sudo ./host/wizard.sh`.

### Interfejs, panel i radia

1. Wskaż interfejs podłączony do LAN, np. `eth0`. Kreator proponuje interfejs trasy domyślnej.
2. Wybierz panel w LAN przez HTTPS, jeśli chcesz parować Matter telefonem. Przy dostępie lokalnym otworzysz panel na hoście lub przez tunel SSH. Ustaw własne hasło albo pozwól kreatorowi je wylosować.
3. Przy pierwszej instalacji odpowiedz osobno na pytania o [kopię Matter2Supla ESP](../instrukcja/import-z-esp.md) i sieć Zigbee. Jeśli zachowujesz obie sieci, wybierz `.m2s` oraz [Zigbee2MQTT](../instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) lub [Z2S](../instrukcja/zigbee.md#kopia-z-z2s-zigbee2supla). Przy ponownej konfiguracji istniejącej bramki kreator pomija te pytania.

[![Dwa niezależne pytania o import Matter2Supla ESP i źródło sieci Zigbee](../img/kreator-import.png)](../img/kreator-import.png)

Wybierz źródło radia Thread i sprawdź port. Potem powtórz wybór dla Zigbee. Przy migracji ESP odłóż tworzenie sieci Thread na pudełku i ustawianie konta SUPLA. Dla Z2S kreator wybiera koordynator Zigbee przez Wi-Fi. Dla Zigbee2MQTT wskaż docelowe radio.

[![Krok 3 kreatora. Radio Thread po USB, pudełko Wi-Fi lub instalacja bez Thread](../img/kreator-radio.png)](../img/kreator-radio.png)

*Zrzuty pokazują nową płytkę dla Thread i rozpoznany koordynator Zigbee na danych testowych. Kliknij obraz, aby go powiększyć.*

### Wykrywanie i przygotowanie radia przez USB

Od wersji 0.11.0 kreator może przygotować zgodną płytkę. Przy działającej bramce pyta, czy sprawdzić dodatkowe płytki. Na wolnym porcie ESP najpierw pyta o wersję przez Spinel. Jeśli nie rozpozna `ot_rcp`, wysyła `status` do konsoli.

- **Kreator rozpoznał właściwy firmware.** Wybierz port i zachowaj oprogramowanie płytki. Przy radiu na USB przejdź do [pozostałych ustawień](#pozostałe-ustawienia). Przy pudełku przejdź do [Wi-Fi i przejęcia](#wi-fi-i-przejęcie-pudełka).
- **Płytka jest nowa lub ma inny firmware.** Sprawdź rolę, port i propozycję wgrania. Brak odpowiedzi płytki nie potwierdza, że pamięć jest pusta. Na tym etapie jedynie planujesz wgranie. Możesz też przygotować radio wcześniej przez [stronę wgrywania](https://matter2supla.zjawa.tech).

[![Planowanie wgrania thread-br na wybranym porcie USB przed instalacją](../img/kreator-firmware.png)](../img/kreator-firmware.png)

W tym przykładzie wybierz pierwszą płytkę (`/dev/ttyACM0`) dla Thread. Drugą (`/dev/ttyUSB0`) kreator rozpoznał jako `zigbee-ncp`. W kroku „Zigbee” wybierz, czy koordynator zostanie przy USB, czy będzie pracował przez Wi-Fi. Na zrzucie domyślne jest Wi-Fi.

[![Krok 4 kreatora. Wybór między koordynatorem przy USB, donglem, Ziggurat i pudełkiem Zigbee w Wi-Fi](../img/kreator-zigbee.png)](../img/kreator-zigbee.png)

Obrazy pudełek wgrywane przez kreator udostępniają konsolę UART na ESP32-C5 i C6. Dla XIAO ESP32-C6 z natywnym USB użyj wariantu z USB Serial/JTAG i obsługą anteny albo zewnętrznego adaptera USB-UART na UART0. Dla `ot_rcp` dostępne są obrazy UART i USB Serial/JTAG na C5, C6 i H2.

### Wi-Fi i przejęcie pudełka

Wpisz dane sieci albo zachowaj dotychczasowe ustawienia Wi-Fi. Jeśli konfigurujesz dwa pudełka jednocześnie, kreator zaproponuje dla nich jedną sieć. Możesz też wybrać sieć zapisaną dla urządzeń Matter over Wi-Fi. Hasło wpisujesz bez echa. Kreator pomija je w dzienniku i argumentach poleceń.

Zdecyduj osobno dla każdego pudełka, czy bramka ma je przejąć po instalacji. Pozostaw kabel do końca przejęcia. Kreator odczyta odcisk certyfikatu przez USB i porówna go z certyfikatem urządzenia znalezionego przez mDNS. Po przejęciu bramka zapamięta ten certyfikat.

[![Wybór sieci Wi-Fi, zgoda na przejęcie i wybór sieci Thread](../img/kreator-wifi.png)](../img/kreator-wifi.png)

Dla pudełka Thread utwórz nową sieć tylko przy pierwszej instalacji bez migracji. Jeśli zmieniasz radio z USB na pudełko, przenieś dotychczasową sieć, aby zachować sparowane urządzenia. Możesz też odłożyć wybór do czasu konfiguracji w panelu.

Przejęcie możesz dokończyć w „Sieć” → „Radia” lub poleceniem `sudo ./host/radio-box.sh` (dodaj `--zigbee` dla koordynatora). Zobacz [przejęcie pudełka i diagnostykę](pudelko-radiowe.md#2-przejęcie-w-panelu).

### Pozostałe ustawienia

Wybierz [telefon z Androidem](parowanie.md#bluetooth-telefonu-zamiast-serwera) lub adapter Bluetooth hosta do parowania Matter. Możesz też pominąć Bluetooth.

W kroku „Konto SUPLA” wpisz **e-mail konta**. Dla SUPLA Cloud zostaw pole serwera puste. Klient ustali serwer przez HTTPS na podstawie e-maila i identyfikatora bramki (GUID). Dla prywatnej instancji wpisz nazwę jej serwera. Naciśnij Enter przy pustym polu e-maila, aby [skonfigurować konto później w panelu](pierwsze-uruchomienie.md#3-wpisz-konto-supla).

[![Pytania o e-mail konta SUPLA i opcjonalny serwer](../img/kreator-konto-supla.png)](../img/kreator-konto-supla.png)

| Funkcja | Nowa instalacja z kreatora | Jak zmienić |
| --- | --- | --- |
| Codzienna kopia zapasowa | 03:30 | `--backup=02:00` zmienia godzinę, `--backup=off` wyłącza harmonogram. |
| Informacja o wydaniach | Włączona | `--update-check=off` wyłącza codzienne sprawdzanie. |
| Przycisk „Aktualizuj” | Włączony | `--panel-update=off` ukrywa przycisk. Aktualizacja z panelu pobiera najnowsze oficjalne wydanie, robi kopię i przy błędzie przywraca poprzednią wersję. |
| Usuwanie kanałów SUPLA | `--channel-deletion=auto` | Zwykle pozostaw `auto`. SUPLA zapamiętuje przyjętą flagę na stałe. |
| Import `.m2s`, odtwarzanie i stan początkowy z panelu | Wyłączone | `--host-maintenance=on` włącza te trzy funkcje razem. |

!!! warning "Uprawnienia przy imporcie z ESP"
    Jeśli chcesz [wgrać kopię .m2s przez przeglądarkę](../instrukcja/import-z-esp.md), włącz import w kroku „Ustawienia dodatkowe”. Włączasz też odtwarzanie i stan początkowy. Te [uprawnienia panelu](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone) dają posiadaczowi hasła pełną kontrolę nad hostem.

### Podsumowanie i wgranie

Sprawdź interfejs, porty, role, kopie i planowane wgrania. Odpowiedz na „Zainstalować z tymi ustawieniami?”. Dopiero po zgodzie kreator zapisze ustawienia i wykona plan.

[![Podsumowanie kreatora przed rozpoczęciem instalacji](../img/kreator-podsumowanie.png)](../img/kreator-podsumowanie.png)

Jeśli zaplanowano wgranie, kreator rozpoznaje układ i sprawdza, czy cała pamięć flash jest pusta. Przygotowuje tymczasowe `esptool` i pobiera obraz ze stabilnego wydania. Sprawdza nagłówek, rozmiar i sumę SHA-256. Po zapisie weryfikuje zawartość i szuka tej samej płytki, także po zmianie numeru portu.

!!! warning "Wpisanie WGRYWAJ pozwala skasować całą pamięć płytki"
    To osobne potwierdzenie. Stracisz poprzednie ustawienia i parowania z pamięci płytki. Jeśli są potrzebne, anuluj wgranie klawiszem Enter i zrób kopię. W czasie wgrywania nie przepinaj płytek. Dwa identyczne mostki USB bez numeru seryjnego włożone kolejno do tego samego gniazda mogą wyglądać tak samo. Przerwanie instalacji po zapisie nie cofa zapisu.

### Jeśli przenosisz urządzenia

Wybór źródła kopii przygotowuje odnośnik do [formularzy w panelu](instalacja-www.md#przejdź-do-bramki). Skrypt nie odczytuje plików kopii. Dla `.m2s` włącz osobno import z panelu w ustawieniach dodatkowych albo użyj `host/import-esp.sh`. Najpierw przenieś Matter i Thread, a dopiero później Zigbee. Przed przejęciem sieci wyłącz poprzednią bramkę lub usługę Zigbee2MQTT.

## Sprawdzenie po instalacji

1. Otwórz adres z komunikatu „Gotowe”. Dla panelu w LAN to `https://<adres-hosta>:8099`. Przy dostępie lokalnym użyj `http://127.0.0.1:8099` na hoście albo polecenia tunelu wypisanego przez kreator. Kreator zapisuje wylosowane hasło w `.env`. W trybie interaktywnym pokazuje je też raz w terminalu. Zaufanie certyfikatowi ustaw według [instrukcji HTTPS](../instrukcja/panel.md#https).
2. Sprawdź znaczniki „MQTT” i „Matter” w nagłówku panelu. Możesz też odczytać stan usług przez `sudo docker compose ps` i dziennik łącznika przez `sudo docker compose logs --tail=80 bridge` z katalogu projektu.
3. Dla Thread sprawdź, czy kontroler otrzymał dataset. Jeśli używasz pudełka, sprawdź przejęcie i wybór sieci w „Sieć” → „Radia”. Dla Zigbee przejdź do „Sieć” → „Zigbee” i [wybierz nową sieć lub przejmij dotychczasową](../instrukcja/zigbee.md#pierwsze-uruchomienie-przejęcie-sieci-albo-nowa-sieć). Połączenie z koordynatorem i utworzenie sieci Zigbee to dwa kroki.
4. Przejdź do [pierwszego uruchomienia](pierwsze-uruchomienie.md), aby sprawdzić gotowość do parowania i uzupełnić konto SUPLA.

Kreator wskazuje krok przerwany błędem. Dziennik domyślnie zapisuje w `/var/log/matter2supla-install.log` z prawami 0600. Kody wyjścia to 0 (gotowe), 1 (błąd instalacji), 2 (błędne opcje lub brak wybranego radia), 3 (brak terminala lub nieobsługiwany system) i 4 (przerwanie).

## Opcje instalatora

[Skrypt startowy `install.sh`](https://github.com/enclude/matter2supla-linux-device/blob/main/install.sh) sprawdza system i architekturę, proponuje instalację brakujących pakietów (`git`, `python3`, `curl`, `ca-certificates`) i sprawdza pobrane pliki względem tagu wydania. Opcja `--version=X.Y.Z` wybiera wydanie, `--edge` gałąź rozwojową, `--dir=ŚCIEŻKA` katalog instalacji, a `--update` uruchamia aktualizację istniejącej bramki. Pozostałe opcje przechodzą do kreatora. W poleceniu z potokiem podaj je po `sudo bash -s --`. Kreator czyta odpowiedzi z terminala (`/dev/tty`).

Przy pierwszej instalacji od wersji 0.12.0 możesz podać `--import-esp=on` lub `--import-esp=off` i niezależnie `--import-zigbee=none`, `--import-zigbee=z2m` albo `--import-zigbee=z2s`. Bez pytań oba importy są domyślnie pominięte. Opcja `--host-maintenance=on` osobno włącza [uprawnienia do importu ESP, odtwarzania i resetu](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone). W trybie `--web` wszystkie te ustawienia wybierasz w przeglądarce.

### Bez pytań

Użyj `--yes` na hoście bez terminala. Kreator skorzysta z podanych opcji i uzupełni brakujące wartości wykrytymi lub domyślnymi. Ten tryb wymaga przygotowanego firmware. Poniższy przykład włącza Matter over Wi-Fi oraz parowanie telefonem, a pomija Thread i Zigbee. Wstaw nazwę interfejsu swojego hosta zamiast `eth0`.

```bash
cd /opt/matter2supla
sudo ./host/wizard.sh --yes --iface=eth0 --panel=lan --password=generate \
  --thread=none --zigbee=none --bluetooth=phone
```

Pełną listę opcji pokazuje `sudo ./host/wizard.sh --help`.

- Wskaż port radia Thread przez `--thread-port=PORT`, port konsoli pudełka Thread przez `--box-port=PORT`, a port radia Zigbee przez `--zigbee-port=PORT`.
- Opcja `--box-wifi=keep` zachowuje Wi-Fi pudełka, a `--box-wifi=matter` pobiera ustawienia zapisane dla Matter. Opcja `--no-adopt` odkłada przejęcie do czasu konfiguracji w panelu.
- Użyj `--box-thread=new` dla nowej sieci Thread, `--box-thread=move` przy przenoszeniu jej z dongla na pudełko lub `--box-thread=none`, aby pozostawić sieć bez zmian.
- Przekazuj hasła przez `--secrets-stdin` w wierszach `KLUCZ=wartość`. Obsługiwane klucze to `M2S_WEB_PASSWORD`, `SUPLA_SERVER`, `SUPLA_MAIL`, `BOX_WIFI_SSID` i `BOX_WIFI_PASSWORD`. Jeśli przekierowujesz wejście z pliku, ogranicz jego prawa do `0600`.
- Dla SUPLA Cloud wystarczy podać `SUPLA_MAIL`. Dla prywatnej instancji podaj też `SUPLA_SERVER`.

### Co robi instalator hosta { #silnik-instalacji-hostinstallsh }

[`host/install.sh`](https://github.com/enclude/matter2supla-linux-device/blob/main/host/install.sh) wykonuje instalację systemową. Doinstalowuje w razie potrzeby Dockera, Compose, Buildx i Pythona, konfiguruje sieć hosta oraz przygotowuje `.env` i katalogi danych. Uruchamia stos Compose, dobiera dodatki Zigbee i Bluetooth, włącza harmonogram kopii oraz ustawia dostęp do panelu. Dla Thread na USB uruchamia `otbr`, zachowuje istniejącą sieć lub tworzy nową i przekazuje jej dataset kontrolerowi. Przy pudełku tę część wybiera się w kreatorze lub panelu.

Kreator uruchamia ten skrypt po potwierdzeniu podsumowania. Możesz też uruchomić go z gotowego klonu, np. `sudo ./host/install.sh --lan eth0`, jeśli przygotowałeś radia osobno. `--lan` włącza HTTPS w LAN. Przy bezpośrednim wywołaniu `host/install.sh` na nowej instalacji przycisk „Aktualizuj” wymaga opcji `--panel-update=on`. Listę opcji znajdziesz na początku pliku. Katalog projektu i jego katalogi nadrzędne muszą spełniać [wymagania własności i praw zapisu](../informacje/bezpieczenstwo.md#katalog-projektu-należy-do-roota).

Przy ponownym uruchomieniu skrypt zachowuje `config/devices.yaml` i istniejącą sieć Thread. Uzupełnia brakujące ustawienia i wprowadza zmiany wynikające z podanych opcji. Gotowe obrazy `bridge` i `supla` pobiera z rejestru dla wersji z `M2S_VERSION`. Na hoście domyślnie działa [automatyczna aktualizacja](../instrukcja/aktualizacje.md#automatyczna-aktualizacja-bramki) w pierwszą środę miesiąca między 04:15 a 04:45 oraz [restart łącznika](../instrukcja/aktualizacje.md#cotygodniowy-restart-łącznika) we wtorki między 02:30 a 04:00. Aktualizacja automatyczna działa niezależnie od przycisku „Aktualizuj” i harmonogramu kopii.

## Stan sprawdzenia

- **Sprzęt.** Wcześniejszy `host/install.sh` uruchomiono ponownie na Raspberry Pi 4B. Zachował konfigurację, tożsamość w SUPLA i sieć Thread. Oddzielne próby pudełek opisują [Thread](pudelko-radiowe.md) i [Zigbee](../instrukcja/zigbee.md#pudełko-zigbee-z-koordynatorem).
- **Kontener i atrapy.** Na czystym Debianie 13 amd64 z systemd instalator hosta sprawdzono 17 grudnia 2026 r. w trybie pudełka oraz z atrapą dongla Thread. Testy kreatora obejmują m.in. wybór radia, wgranie z atrapą programatora i przejęcie z odciskiem odczytanym z konsoli. Zrzuty pokazują rzeczywisty kreator pracujący w izolacji.
- **Do sprawdzenia.** Pełne wdrożenie od skryptu pobranego z GitHuba przez kreator do zaprogramowania fizycznej płytki. Przykłady połączeń wynikają z opcji skryptów i nie stanowią osobnych prób na sprzęcie.

## Instalacja ręczna

Jeśli kreator zakończył pracę, [sprawdź bramkę](#sprawdzenie-po-instalacji). Poniższe kroki dotyczą ręcznej instalacji na Raspberry Pi 4B z Raspberry Pi OS (Debian 13, arm64) i siecią przewodową zarządzaną przez NetworkManager.

### Gotowe obrazy

`bridge` i `supla-device` są publikowane w GitHub Container Registry dla amd64 i arm64. Wydania mają tag wersji i `latest`, a gałąź `main` tag `edge`. `docker compose pull bridge supla` pobiera gotowe obrazy. Budowa lokalna: `docker compose build bridge supla` albo `M2S_BUILD=1 sudo ./host/init-thread.sh`. Patrz [Aktualizacje](../instrukcja/aktualizacje.md).

### 1. System

- System **64-bitowy** (Raspberry Pi OS 64-bit albo Ubuntu Server arm64): obrazy kontenerów są arm64.
- Raspberry Pi podłączone do sieci LAN, najlepiej kablem. W sieci musi działać IPv6 na łączu (nie może być wyłączone w systemie); router IPv6 w LAN nie jest wymagany.
- Nie WSL2 i nie kontener z NAT-em: wszystkie usługi pracują w sieci hosta, bo Matter wymaga IPv6, multicastu i mDNS.

### 2. Docker

Raspberry Pi OS / Debian:

```bash
sudo apt update
sudo apt install docker.io docker-compose docker-buildx
```

Ubuntu:

```bash
sudo apt install docker.io docker-compose-v2 docker-buildx
```

Dalsze polecenia mają postać `docker compose …` (wtyczka Compose). Uruchamiaj je jako root lub użytkownik z dostępem do Dockera.

### 3. Pobranie projektu

```bash
sudo git clone https://github.com/enclude/matter2supla-linux-device.git /opt/matter2supla
cd /opt/matter2supla
sudo git checkout "$(sudo git tag -l 'v*' --sort=-v:refname | head -1)"   # najnowsze wydanie
```

Ostatnie polecenie przełącza pliki na najnowsze wydanie (tag `vX.Y.Z`); `install.sh` wpisuje wtedy jego numer do `.env` (`M2S_VERSION`), więc obrazy `bridge` i `supla` są w tej samej wersji co skrypty i pliki compose. Bez tego zostaje gałąź `main` (wersja rozwojowa): skrypt ostrzeże i użyje obrazów `edge`, a na wydanie przejdziesz później przez `sudo ./host/update.sh`.

Projekt pobiera root do `/opt/matter2supla`: skrypty hosta działają jako root i wymagają, żeby nikt inny nie mógł zmieniać ich plików ([Bezpieczeństwo](../informacje/bezpieczenstwo.md)). Wszystkie dalsze polecenia wykonuj w tym katalogu. Skrypty potrzebują też `python3` (`host/install.sh` doinstaluje go, jeśli go nie ma).

### 4. Ustawienia sieci hosta (sysctl)

Odczytaj nazwę interfejsu, którym Raspberry Pi jest w LAN: zwykle `eth0` lub `end0`, przy Wi-Fi `wlan0`:

```bash
ip -br link
```

Uruchom skrypt z tą nazwą:

```bash
sudo ./host/setup-host.sh eth0
```

Po co: border router przekazuje ruch między siecią Thread a LAN, więc host musi mieć włączony forwarding IPv6/IPv4, a mimo to nadal przyjmować ogłoszenia routerów (RA). Skrypt zapisuje `/etc/sysctl.d/60-otbr.conf` (`accept_ra = 2`, `accept_ra_rt_info_max_plen = 64`, `net.ipv6.conf.all.forwarding = 1`, `net.ipv4.ip_forward = 1`) i ostrzega, jeśli brakuje `/dev/net/tun`.

Zaobserwowane na RPi: NetworkManager ustawia `accept_ra=0` na swoim interfejsie mimo pliku sysctl, bo sam obsługuje RA. W sieci bez routera IPv6 nie przeszkadzało to w działaniu; zachowanie w sieci z routerem IPv6 nie było sprawdzane.

### 5. Wi-Fi i Bluetooth

Jeśli RPi jest podłączone kablem, wyłącz Wi-Fi: dwa interfejsy w tej samej podsieci utrudniają pracę mDNS i routing do sieci Thread:

```bash
sudo nmcli radio wifi off
```

Przy parowaniu Matter przez adapter hosta zainstaluj BlueZ i odblokuj adapter (na RPi bywał zablokowany programowo). Przy [Bluetoothie telefonu](parowanie.md#bluetooth-telefonu-zamiast-serwera) ten krok nie jest potrzebny:

```bash
sudo apt install bluez
sudo rfkill unblock bluetooth
```

### 6. Stała nazwa portu dongla (udev)

Ten krok dotyczy tylko dongla Thread USB. Dla pudełka przejdź do [jego konfiguracji](pudelko-radiowe.md).

Wepnij dongle (port USB 2.0, przez przedłużacz) i sprawdź identyfikatory mostka USB-UART:

```bash
lsusb
```

Plik `host/99-thread-rcp.rules.example` zawiera regułę dla mostka CH340 (`1a86:7523`). Jeśli Twoja płytka ma inny mostek, po skopiowaniu popraw `idVendor` i `idProduct`:

```bash
sudo cp host/99-thread-rcp.rules.example /etc/udev/rules.d/99-thread-rcp.rules
sudo udevadm control --reload && sudo udevadm trigger
ls -l /dev/thread-rcp
```

Po co: `/dev/ttyUSB0` może zmienić numer po restarcie lub wpięciu innego urządzenia; `/dev/thread-rcp` jest stałe i tej nazwy używa `docker-compose.yml`.

### 7. Plik `.env` i katalogi

```bash
sudo install -m 600 .env.example .env
sudo mkdir -p config/supla data/otbr data/matter data/supla data/bridge data/zigbee
sudo cp devices.example.yaml config/devices.yaml
sudo chown -R 1000:1000 data/matter data/supla data/bridge data/zigbee config
```

Katalogu `config/` nie ma w repozytorium - należy do łącznika i zakłada się go przy instalacji. Kontenery `matter-server`, `bridge` i `supla` pracują jako użytkownik o uid 1000; bez `chown` nie zapiszą swoich danych. `data/` i `data/otbr` zostają własnością roota, a `.env` ma prawa `root 0600` - inaczej skrypty hosta odmówią pracy.

Uzupełnij `.env`:

| Zmienna | Znaczenie |
| --- | --- |
| `INFRA_IF` | interfejs LAN z kroku 4 (w przykładzie jest `ens18`; na RPi **zmień**, np. na `eth0`) |
| `RCP_DEVICE` | port dongla, domyślnie `/dev/thread-rcp` |
| `RCP_BAUDRATE` | prędkość portu, domyślnie `460800` |
| `SUPLA_MAIL` | e-mail konta SUPLA. Dane zapisane w panelu mają pierwszeństwo. |
| `SUPLA_SERVER` | zostaw pustą dla SUPLA Cloud. Dla prywatnej instancji wpisz nazwę jej serwera. |
| `M2S_WEB_PASSWORD` | hasło panelu; wymagane, gdy panel ma być dostępny z LAN ([Panel WWW](../instrukcja/panel.md#dostęp)) |
| `TZ` | strefa czasowa, domyślnie `Europe/Warsaw` |
| `MATTER_VENDOR_ID`, `MATTER_FABRIC_ID` | nie wpisuj ręcznie; dopisuje je [przeniesienie z bramki ESP](../instrukcja/import-z-esp.md) (kontroler Matter z bramki ESP) i od tej chwili muszą zostać - bez nich kontroler założyłby nowy, pusty fabric |

Dla parowania przez Bluetooth hosta dopisz do `.env` wiersz, który na stałe dołącza dodatek `docker-compose.bluetooth.yml`:

```bash
COMPOSE_FILE=docker-compose.yml:docker-compose.bluetooth.yml
```

Dodatek przekazuje kontrolerowi Matter magistralę D-Bus hosta (`/run/dbus`), przez którą rozmawia z BlueZ. Bez tego wiersza trzeba by każde polecenie `docker compose` pisać z `-f docker-compose.yml -f docker-compose.bluetooth.yml`.

Dla Bluetootha telefonu użyj zamiast niego dodatku `docker-compose.ble-proxy.yml` ([instrukcja](parowanie.md#bluetooth-telefonu-zamiast-serwera)). Zachowaj w `COMPOSE_FILE` także dodatki Zigbee, jeśli ich używasz.

Plik `.env` zawiera sekrety i nie trafia do repozytorium.

### 8. Sieć Thread

Poniższe polecenia dotyczą dongla USB (`COMPOSE_PROFILES=usb-thread` w `.env`). Dla pudełka pozostaw `COMPOSE_PROFILES=` puste i skonfiguruj sieć [na pudełku](pudelko-radiowe.md). Nie twórz nowej sieci, jeśli przenosisz dotychczasową.

Uruchom sam border router i utwórz nową sieć:

```bash
docker compose up -d otbr
docker exec otbr ot-ctl rcp version          # kontrola: border router widzi dongle
docker exec otbr ot-ctl dataset init new
docker exec otbr ot-ctl dataset commit active
docker exec otbr ot-ctl ifconfig up
docker exec otbr ot-ctl thread start
docker exec otbr ot-ctl state                # po chwili: leader
```

To robi się raz. Ustawienia sieci zapisują się w `data/otbr` i po restarcie border router sam wraca jako lider tej samej sieci (sprawdzone restartem RPi).

Jeśli `otbr` restartuje się w kółko: [Rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#border-router-nie-widzi-dongla-spinel_driver--init-failure).

### 9. Start całego stosu

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f bridge supla
```

Pierwsze budowanie obrazu `supla` (kompilacja `supla-device`) trwa na Raspberry Pi wyraźnie dłużej niż na PC.

Czego się spodziewać:

- `supla` wypisuje „czekam na /etc/supla-device/supla-device.yaml”: to normalne, dopóki nie ma konta SUPLA i pierwszego kanału;
- `bridge` loguje połączenie z brokerem MQTT i z `matter-server` oraz adres panelu WWW;
- jeśli `matter-server` restartuje się z błędem `Unknown interface`, w `.env` jest zła nazwa `INFRA_IF`.

### 10. Dataset Thread dla kontrolera

Polecenie poniżej jest dla dongla USB. Dla pudełka dataset przekazuje panel podczas [wyboru radia Thread](pudelko-radiowe.md). Przy samych urządzeniach Matter over Wi-Fi dataset nie jest potrzebny.

Kontroler Matter musi znać dane sieci Thread, żeby przekazać je urządzeniu podczas parowania przez Bluetooth:

```bash
docker compose run --rm bridge set-thread-dataset "$(docker exec otbr ot-ctl dataset active -x | head -1)"
docker compose run --rm bridge nodes
```

Drugie polecenie powinno pokazać `dataset Thread ustawiony: True` oraz `Bluetooth: True`. Dataset można też wkleić w panelu (rozwijana sekcja „Dataset sieci Thread” na dole zakładki „Urządzenia”). `host/install.sh` i `host/init-thread.sh` przekazują dataset kontrolerowi same.

!!! warning "Dataset to klucz do sieci Thread"
    Nie zapisuj go w repozytorium ani w notatkach dostępnych dla innych.

### 11. Dalej

Stos działa. Teraz wpisz konto SUPLA w panelu: [Pierwsze uruchomienie](pierwsze-uruchomienie.md).

## Aktualizacja

Aktualizację do nowego wydania wykonuje ręcznie uruchamiany skrypt - robi kopię zapasową, podmienia pliki projektu i obrazy, sprawdza wynik i w razie niepowodzenia wraca do poprzedniej wersji:

```bash
sudo ./host/update.sh --check     # czy jest nowsze wydanie
sudo ./host/update.sh
```

Szczegóły, cofanie i lista rzeczy, których skrypt nie zmienia: [Aktualizacje](../instrukcja/aktualizacje.md) (tam też stan sprawdzenia: aktualizacje 0.2.0 i 0.2.1 przeszły na Raspberry Pi 4B).

Instalacja z wersji 0.5.x lub starszej przechodzi na nowe wydanie raz, przeniesieniem danych do nowego klonu w `/opt/matter2supla`: [Aktualizacja z wersji 0.5.x i starszych](../instrukcja/aktualizacje.md#aktualizacja-z-wersji-05x-i-starszych).

Wersja rozwojowa z repozytorium, budowana na miejscu: `git pull`, potem `docker compose up -d --build`. Dane w `data/` i `config/` zostają; przed taką aktualizacją zrób kopię: `sudo ./host/backup.sh`.

Przy ręcznym wdrożeniu pobieraj obrazy z listą usług (`docker compose pull bridge supla`): samo `docker compose pull` aktualizuje też obce obrazy (`otbr`, `matter-server`, `mqtt`), co powinno być osobną decyzją ([Obrazy obcych usług](../instrukcja/aktualizacje.md#obrazy-obcych-usług)).

## Restart i autostart

Wszystkie usługi mają `restart: unless-stopped`, więc wracają po restarcie hosta bez ingerencji. Sprawdzone na RPi: po ok. minucie od startu działało wszystkie pięć usług, border router był liderem tej samej sieci, sparowane gniazdko było dostępne, a `supla-device` zarejestrowany w SUPLA Cloud.

## Zapisy na nośnik (karta SD, dysk)

Pomiar na działającej instalacji (RPi 4B, 2 urządzenia, 3 minuty): około 0,3 MB zapisów na 3 minuty poza jednorazowym pobraniem pliku aktualizacji firmware przez kontroler, czyli rząd 150 MB na dobę razem z systemem. Logi kontenerów to około 1 MB na dobę, a pliki w `data/` nie były w tym czasie zapisywane.

Co jest zrobione, żeby nie zużywać nośnika bez potrzeby:

- logi kontenerów mają limit rozmiaru (`docker-compose.yml`, 2 x 5 MB na usługę);
- broker MQTT nie zapisuje niczego na dysk (`persistence false`);
- łącznik zapisuje `config/` tylko przy zmianie listy urządzeń lub konta.

!!! warning "Katalogu `data/` nie przenoś do pamięci RAM"
    Zawiera tożsamość kontrolera Matter, klucze sieci Thread i identyfikator urządzenia SUPLA. Po utracie zasilania trzeba by parować wszystko od nowa.

Na karcie SD można dodatkowo ograniczyć zapisy systemu (np. dziennik systemowy w pamięci); to ustawienia systemu, poza tym projektem, nieuruchamiane tutaj.

