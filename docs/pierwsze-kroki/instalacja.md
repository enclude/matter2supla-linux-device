# Instalacja na Raspberry Pi

Instalacja odpowiada wdrożeniu uruchomionemu na **Raspberry Pi 4B z Raspberry Pi OS (Debian 13, arm64)**, z siecią przewodową zarządzaną przez NetworkManager. Na innych modelach i dystrybucjach kroki powinny być takie same, ale nie były sprawdzane. Różnice dla maszyny wirtualnej: [Maszyna wirtualna na Proxmox](proxmox-vm.md).

Zanim zaczniesz, wybierz [sprzęt](sprzet.md). Dla dongla Thread wgraj [firmware `ot_rcp`](radio.md), a dla pudełka Wi-Fi - [firmware routera granicznego Thread](pudelko-radiowe.md). Samo Matter over Wi-Fi nie wymaga radia Thread.

## Instalacja jednym poleceniem

Na świeżym Debianie, Ubuntu albo Raspberry Pi OS (64-bit, w sieci lokalnej):

```bash
curl -fsSL https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh | sudo bash
```

Skrypt `install.sh` z repozytorium:

1. sprawdza system: Debian, Ubuntu albo Raspberry Pi OS, amd64 albo arm64; odmawia w WSL (NAT w WSL2 psuje mDNS, multicast i IPv6, bez których Matter nie działa) i w kontenerze;
2. doinstalowuje `git`, `python3`, `curl` i `ca-certificates`, jeśli ich brakuje (po pokazaniu planu i potwierdzeniu);
3. ustala najnowsze wydanie (API GitHuba, awaryjnie lista tagów), pobiera repozytorium jako root do `/opt/matter2supla`, przełącza je na ten tag, sprawdza, że pliki odpowiadają tagowi, i wypisuje numer commita;
4. uruchamia kreator `host/wizard.sh` z pobranej wersji.

Pytania czyta z terminala (`/dev/tty`), nie ze standardowego wejścia, więc działa także przy `curl ... | sudo bash`. Bez terminala (np. z crona) odmawia, chyba że dostanie `--yes`. Jeśli bramka jest już zainstalowana, niczego nie nadpisuje: proponuje aktualizację (`host/update.sh`) albo ponowne uruchomienie kreatora (`.env`, dane i parowania zostają). Instalacji 0.5.x i starszych nie rusza - te przechodzą na nową wersję raz, przeniesieniem danych ([Aktualizacje](../instrukcja/aktualizacje.md#aktualizacja-z-wersji-05x-i-starszych)).

!!! note "Najpierw przeczytać, potem uruchomić"
    `curl ... | sudo bash` uruchamia kod z sieci jako root. Kto woli go najpierw obejrzeć:
    `curl -fsSLo m2s-install.sh https://raw.githubusercontent.com/enclude/matter2supla-linux-device/main/install.sh`, potem `less m2s-install.sh` i `sudo bash m2s-install.sh`. Cały skrypt jest w funkcji wywoływanej w ostatnim wierszu, więc przerwane pobieranie niczego nie wykona w połowie.

Opcje dla `install.sh` (`curl ... | sudo bash -s -- OPCJE`): `--edge` (gałąź `main` zamiast wydania), `--version=X.Y.Z`, `--dir=ŚCIEŻKA` (domyślnie `/opt/matter2supla`), `--update` (istniejąca instalacja: od razu aktualizacja), `--yes`; pozostałe opcje przechodzą do kreatora. Kreator jest od wersji 0.6.0 - jeśli najnowsze wydanie jest starsze, skrypt to powie i zaproponuje `--edge`.

### Kreator

`sudo ./host/wizard.sh` (w katalogu projektu) pyta po polsku, z wykrytymi wartościami domyślnymi w nawiasach (Enter = domyślna), a na końcu pokazuje podsumowanie. **Do potwierdzenia podsumowania niczego nie zmienia.** Pytania:

| Pytanie | Domyślnie |
| --- | --- |
| Interfejs LAN | ten z trasy domyślnej; lista pokazuje adresy, Wi-Fi i wyłączone IPv6 (ostrzeżenie) |
| Panel WWW: w sieci lokalnej (HTTPS) czy tylko na tym urządzeniu | w sieci lokalnej |
| Hasło panelu: wylosować czy wpisać | wylosować; pokazane raz, na końcu, tylko na terminalu |
| Radio Thread: pudełko w sieci Wi-Fi, dongle USB z `ot_rcp`, na razie bez radia | dongle, jeśli jest wykryty, w przeciwnym razie pudełko |
| Zigbee: bez, [pudełko Zigbee z koordynatorem](../instrukcja/zigbee.md#pudełko-zigbee-z-koordynatorem) w Wi-Fi albo przy USB, dongle USB (ZBDongle-P `znp`, ZBDongle-E `ezsp`), płytka ESP z `ot_rcp` przy USB (pudełko z samym radiem tylko w instalacji, która już go używa - [wycofane 2026-12-18](../instrukcja/zigbee.md#wycofane-pudełko-z-samym-radiem-zigbee-rcp)) | pudełko z koordynatorem, jeśli jest przy kablu; inaczej bez (dongle, jeśli wykryty po nazwie produktu) |
| Wi-Fi dla pudełek (tylko gdy pudełko jest przy kablu): nazwa i hasło albo sieć zapisana dla urządzeń Matter over Wi-Fi | - |
| Sieć Thread na pudełku: nowa albo przeniesiona z dongla | nowa (przy przejściu z dongla - przeniesiona) |
| Bluetooth do parowania: telefon, adapter tego komputera, bez | telefon przy panelu w LAN |
| Konto SUPLA (serwer i e-mail) | później w panelu |
| Import .m2s, odtwarzanie i stan początkowy z panelu (osobne pytanie od wersji 0.8.3) | wyłączone w nowej instalacji. Wybierz „tak”, jeśli chcesz [przenieść urządzenia z ESP](../instrukcja/import-z-esp.md) przez przeglądarkę. Hasło panelu daje wtedy pełną kontrolę nad hostem. |
| Kopia zapasowa, aktualizacja z panelu, informacja o wydaniach, usuwanie kanałów | codziennie 03:30, włączona (w istniejącej instalacji - bez zmian), tak, automatycznie |

### Wykrywanie i przygotowanie radia przez USB

Od wersji 0.11.0 interaktywny kreator potrafi przygotować płytkę bezpośrednio na hoście. Możesz też użyć [strony wgrywania](https://matter2supla.zjawa.tech).

Kreator pokazuje porty widoczne w `/dev`, rozpoznaje mostki USB i dongle Sonoff oraz szuka stałych nazw w `/dev/serial/`. W LXC najpierw [przekaż port do kontenera](../instrukcja/zigbee.md#port-usb-w-kontenerze-lxc-na-proxmox-ve) i upewnij się, że nie używa go host ani inny kontener. Kreator widzi tylko procesy dostępne w jego przestrzeni PID.

- Na istniejącej bramce kreator pyta o zgodę na sprawdzenie firmware dodatkowych płytek. Otwarcie portu CH340 może zrestartować radio. Porty zajęte i używane według `.env` są pomijane. Na wolnych portach ESP kreator pyta najpierw o wersję przez Spinel, a dopiero gdy nie rozpozna `ot_rcp`, wysyła `status` do konsoli.
- Najpierw wybierz połączenie USB lub Wi-Fi. Dla radia Thread na USB potrzebujesz `ot_rcp`, dla routera Thread po Wi-Fi - `thread-br`. Koordynator Zigbee korzysta z `zigbee-ncp` w obu trybach. Gotowe radio USB wystarczy przypisać do roli. Pudełko Wi-Fi można przejąć z odciskiem certyfikatu odczytanym przez kabel. Kreator nie wymaga do tego ponownego wgrania programu.
- Jeśli płytka nie odpowiada, jej stan pozostaje nieznany. Po wybraniu wgrywania i potwierdzeniu podsumowania kreator uruchamia tryb programowania, identyfikuje układ i sprawdza, czy cała pamięć flash jest pusta. W tym celu przygotowuje tymczasowe środowisko Pythona z `esptool` i pobiera z GitHub Releases obraz z najnowszego stabilnego wydania. Sprawdza nagłówek, rozmiar i sumę SHA-256.
- **Wpisanie `WGRYWAJ` kasuje całą pamięć płytki**, również zapisane sieci i parowania. Enter anuluje operację. Nie przepinaj płytek w trakcie pracy. Dwóch identycznych mostków bez numeru seryjnego włożonych kolejno do tego samego gniazda nie da się rozróżnić po danych USB. Po zapisie kreator weryfikuje zawartość i odnajduje ten sam port nawet po zmianie numeru. Tryb `--yes` nie wgrywa firmware.

Obrazy pudełek z wydania obsługują konsolę UART na ESP32-C5 i C6. Dla XIAO z natywnym USB i przełącznikiem anteny potrzebny jest dedykowany wariant. Dla `ot_rcp` dostępne są obrazy UART i USB Serial/JTAG na C5, C6 i H2. Standardowy obraz Zigbee z wydania nie zastępuje eksperymentalnych wariantów do migracji sieci.

Sekrety (hasła panelu i Wi-Fi, e-mail) nie trafiają do argumentów procesów ani do dziennika: hasła wpisuje się bez echa, a do `host/install.sh` i pomocnika konsoli idą potokiem. Dziennik instalacji: `/var/log/matter2supla-install.log` (prawa 0600). Przy błędzie kreator podaje krok, w którym przerwał; ponowne uruchomienie jest bezpieczne.

Kody wyjścia: 0 gotowe, 1 błąd w kroku instalacji, 2 złe opcje (albo brak wybranego radia), 3 brak terminala bez `--yes` albo system nieobsługiwany, 4 przerwane.

### Bez pytań

Każdą odpowiedź można podać opcją; z `--yes` reszta to wartości wykryte i domyślne. Sekrety tylko przez standardowe wejście (`--secrets-stdin`, wiersze `KLUCZ=wartość`: `M2S_WEB_PASSWORD`, `SUPLA_SERVER`, `SUPLA_MAIL`, `BOX_WIFI_SSID`, `BOX_WIFI_PASSWORD`):

```bash
sudo ./host/wizard.sh --yes --iface=eth0 --thread=box --bluetooth=phone --secrets-stdin < sekrety.txt
```

Pełna lista: `sudo ./host/wizard.sh --help` - m.in. `--panel=lan|local`, `--password=generate|keep`, `--thread=box|usb|none`, `--thread-port=`, `--box-port=`, `--box-wifi=ask|matter|keep|skip`, `--box-thread=new|move|none`, `--no-adopt`, `--zigbee=none|ncp|ncp-usb|usb|esp`, `--zigbee-port=`, `--zigbee-radio=znp|ezsp`, `--bluetooth=phone|host|none`, `--backup=GG:MM|off`, `--host-maintenance=on|off`, `--panel-update=on|off`, `--update-check=on|off`, `--channel-deletion=auto|on|off`, `--log=`.

### Silnik instalacji: `host/install.sh`

Kreator sam niczego nie instaluje - wywołuje `host/install.sh`, który można uruchomić też bezpośrednio, bez pytań (np. z gotowym klonem):

```bash
sudo ./host/install.sh --lan [interfejs]
```

- `--lan`: panel WWW dostępny z sieci lokalnej, z wylosowanym hasłem (zapisanym w `.env`); bez tej opcji panel działa tylko na samym urządzeniu;
- `interfejs`: interfejs LAN; domyślnie ten, przez który wychodzi trasa domyślna;
- opcje kreatora: `--thread=usb|box`, `--thread-device=PORT`, `--zigbee=ncp|ncp-usb|usb|esp|none` (`box` - wycofane pudełko Zigbee po Wi-Fi - działa w istniejących instalacjach z ostrzeżeniem), `--zigbee-device=PORT`, `--zigbee-radio=znp|ezsp`, `--bluetooth=host|phone|none`, `--backup=GG:MM|off`, `--host-maintenance=on|off`, `--panel-update=on|off`, `--update-check=on|off`, `--channel-deletion=auto|on|off`, `--secrets-stdin` (hasło panelu i konto SUPLA). Każda zmienia tylko swoje ustawienie; bez nich istniejąca konfiguracja zostaje.

Skrypt wykonuje punkty 2 oraz 4-10 tej instrukcji i włącza codzienną kopię zapasową. Jest bezpieczny do ponownego uruchomienia: `config/devices.yaml` nie zmienia, w istniejącym `.env` dopisuje najwyżej brakujące ustawienia (`M2S_VERSION`, `COMPOSE_PROFILES`, hasło panelu przy `--lan`) i te podane opcjami, a sieci Thread, która już istnieje, nie tworzy od nowa. Radio wybiera sam: dongle, gdy podłączony jest dokładnie jeden adapter szeregowy USB (albo istnieje `/dev/thread-rcp`), w przeciwnym razie pudełko radiowe w sieci ([Pudełko radiowe](pudelko-radiowe.md)); wybór wymusza `--thread=usb` albo `--thread=box`. Z `--thread-device` zapisuje podany port (np. `/dev/serial/by-id/...`) jako `RCP_DEVICE` zamiast tworzyć regułę udev.

Katalog projektu musi należeć do roota i nie może być zapisywalny dla innych - łącznie z katalogami nadrzędnymi. Skrypt sprawdza to na początku i odmawia pracy np. w katalogu domowym zwykłego użytkownika, podając polecenia przeniesienia danych do nowego klonu w `/opt/matter2supla`. Powód: [Bezpieczeństwo](../informacje/bezpieczenstwo.md#katalog-projektu-należy-do-roota).

Odtwarzanie i stan początkowy z panelu są po instalacji wyłączone (kopie działają); włączenie: [Bezpieczeństwo](../informacje/bezpieczenstwo.md#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone) albo `--host-maintenance=on`. Przycisk „Aktualizuj” w panelu `install.sh` też zostawia wyłączony; włącza go `--panel-update=on` ([Aktualizacje](../instrukcja/aktualizacje.md#aktualizacja-z-panelu)).

Host domyślnie uruchamia [automatyczną aktualizację bramki](../instrukcja/aktualizacje.md#automatyczna-aktualizacja-bramki) w pierwszą środę miesiąca między 04:15 a 04:45. Działa ona także bez planowych kopii i przy wyłączonym przycisku „Aktualizuj”. We wtorek między 02:30 a 04:00 host [uruchamia ponownie działający łącznik](../instrukcja/aktualizacje.md#cotygodniowy-restart-łącznika).

**Aktualizacja z panelu w kreatorze.** Kreator pyta „Włączyć aktualizację bramki z panelu?” i w nowej instalacji proponuje „tak”: przycisk instaluje tylko najnowsze oficjalne wydanie, z kopią i wycofaniem, więc dla osoby bez wprawy w konsoli jest bezpieczniejszy niż odkładanie aktualizacji, a przejęty panel nie może nim wskazać innej wersji ani źródła ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#aktualizacja-z-panelu)). W istniejącej instalacji kreator zostawia dotychczasowe ustawienie (bez wpisu - wyłączone).

Na końcu skrypt wypisuje adres panelu i miejsce hasła: z `--lan` „Gotowe. Panel: https://...:8099” (panel działa po HTTPS, przeglądarka ostrzeże o certyfikacie, dopóki nie zainstalujesz urzędu bramki - [HTTPS](../instrukcja/panel.md#https)), bez `--lan` `http://127.0.0.1:8099` i polecenie tunelu SSH. Przy `--lan` skrypt losuje hasło panelu, jeśli w `.env` go nie ma (także w istniejącym pliku) - panel w LAN bez hasła w `.env` nie wystartuje.

**Stan sprawdzenia:** `install.sh`, kreator i nowe opcje `host/install.sh` są sprawdzone tylko testami w drzewach tymczasowych z atrapami (Docker, systemd, udev, konsola pudełka na pseudoterminalu, panel łącznika); na prawdziwym systemie, z prawdziwym pudełkiem i przez `curl ... | sudo bash` z GitHuba jeszcze nie były uruchamiane. Wcześniejszy `host/install.sh`: ponowne uruchomienie na działającej instalacji było sprawdzone (Raspberry Pi 4B: konfiguracja, tożsamość urządzenia i sieć Thread bez zmian). Pełna instalacja na czystym systemie sprawdzona 2026-12-17 w kontenerze testowym z systemd (Debian 13 amd64, bez Dockera i Pythona na starcie - skrypt doinstalował `docker.io`, `docker-compose`, `docker-buildx` i `python3`): bez dongla i bez `--lan` (tryb pudełka radiowego, panel na `127.0.0.1`, pierwsze hasło z banera) oraz z atrapą dongla i border routera i z `--lan` (panel po HTTPS z hasłem z `.env`, przekierowanie z HTTP). Sprawdzone też: jednostki systemd kopii (codzienna, ręczna z panelu, sprzątanie), kopia i odtworzenie. Ten sprawdzian znalazł błąd (brak `config/` w świeżym klonie przerywał `install.sh` bez komunikatu), poprawiony. Na Raspberry Pi z prawdziwym donglem czysta instalacja nie była wykonywana. Poniższe punkty opisują te same kroki wykonywane ręcznie i służą też do zrozumienia, co skrypt robi.

Sam krok tworzenia sieci Thread i startu usług można powtórzyć osobno: `sudo ./host/init-thread.sh`.

### Gotowe obrazy

`bridge` i `supla-device` są publikowane w GitHub Container Registry przez pipeline `.github/workflows/docker.yml` (amd64 i arm64; numer wersji i `latest` dla tagów `vX.Y.Z`, `edge` dla gałęzi `main`, opis w [Aktualizacje](../instrukcja/aktualizacje.md)). `docker compose pull bridge supla` pobiera je zamiast budować; wersję wybiera zmienna `M2S_VERSION` w `.env`. Budowa lokalna: `docker compose build bridge supla` albo `M2S_BUILD=1 sudo ./host/init-thread.sh`.

## 1. System

- System **64-bitowy** (Raspberry Pi OS 64-bit albo Ubuntu Server arm64): obrazy kontenerów są arm64.
- Raspberry Pi podłączone do sieci LAN, najlepiej kablem. W sieci musi działać IPv6 na łączu (nie może być wyłączone w systemie); router IPv6 w LAN nie jest wymagany.
- Nie WSL2 i nie kontener z NAT-em: wszystkie usługi pracują w sieci hosta, bo Matter wymaga IPv6, multicastu i mDNS.

## 2. Docker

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

## 3. Pobranie projektu

```bash
sudo git clone https://github.com/enclude/matter2supla-linux-device.git /opt/matter2supla
cd /opt/matter2supla
sudo git checkout "$(sudo git tag -l 'v*' --sort=-v:refname | head -1)"   # najnowsze wydanie
```

Ostatnie polecenie przełącza pliki na najnowsze wydanie (tag `vX.Y.Z`); `install.sh` wpisuje wtedy jego numer do `.env` (`M2S_VERSION`), więc obrazy `bridge` i `supla` są w tej samej wersji co skrypty i pliki compose. Bez tego zostaje gałąź `main` (wersja rozwojowa): skrypt ostrzeże i użyje obrazów `edge`, a na wydanie przejdziesz później przez `sudo ./host/update.sh`.

Projekt pobiera root do `/opt/matter2supla`: skrypty hosta działają jako root i wymagają, żeby nikt inny nie mógł zmieniać ich plików ([Bezpieczeństwo](../informacje/bezpieczenstwo.md)). Wszystkie dalsze polecenia wykonuj w tym katalogu. Skrypty potrzebują też `python3` (`host/install.sh` doinstaluje go, jeśli go nie ma).

## 4. Ustawienia sieci hosta (sysctl)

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

## 5. Wi-Fi i Bluetooth

Jeśli RPi jest podłączone kablem, wyłącz Wi-Fi: dwa interfejsy w tej samej podsieci utrudniają pracę mDNS i routing do sieci Thread:

```bash
sudo nmcli radio wifi off
```

Przy parowaniu Matter przez adapter hosta zainstaluj BlueZ i odblokuj adapter (na RPi bywał zablokowany programowo). Przy [Bluetoothie telefonu](parowanie.md#bluetooth-telefonu-zamiast-serwera) ten krok nie jest potrzebny:

```bash
sudo apt install bluez
sudo rfkill unblock bluetooth
```

## 6. Stała nazwa portu dongla (udev)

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

## 7. Plik `.env` i katalogi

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
| `SUPLA_SERVER`, `SUPLA_MAIL` | opcjonalne; wygodniej wpisać konto w panelu (dane z panelu mają pierwszeństwo) |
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

## 8. Sieć Thread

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

## 9. Start całego stosu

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

## 10. Dataset Thread dla kontrolera

Polecenie poniżej jest dla dongla USB. Dla pudełka dataset przekazuje panel podczas [wyboru radia Thread](pudelko-radiowe.md). Przy samych urządzeniach Matter over Wi-Fi dataset nie jest potrzebny.

Kontroler Matter musi znać dane sieci Thread, żeby przekazać je urządzeniu podczas parowania przez Bluetooth:

```bash
docker compose run --rm bridge set-thread-dataset "$(docker exec otbr ot-ctl dataset active -x | head -1)"
docker compose run --rm bridge nodes
```

Drugie polecenie powinno pokazać `dataset Thread ustawiony: True` oraz `Bluetooth: True`. Dataset można też wkleić w panelu (rozwijana sekcja „Dataset sieci Thread” na dole zakładki „Urządzenia”). `host/install.sh` i `host/init-thread.sh` przekazują dataset kontrolerowi same.

!!! warning "Dataset to klucz do sieci Thread"
    Nie zapisuj go w repozytorium ani w notatkach dostępnych dla innych.

## 11. Dalej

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

