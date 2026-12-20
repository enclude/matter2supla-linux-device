# Rozwiązywanie problemów

Objawy i rozwiązania z rzeczywistych uruchomień (maszyna wirtualna z Ubuntu 26.04 na Proxmox oraz Raspberry Pi 4B), chyba że zaznaczono inaczej. Każdy przypadek ma objaw, przyczynę i rozwiązanie.

Na telefonie dziennik bramki znajdziesz w „Menu” → „Ustawienia” → [„Logi”](panel.md#logi).

## Od czego zacząć

```bash
docker compose ps                               # matter-server, mqtt, bridge, supla; otbr tylko z donglem USB
docker compose logs --tail 50 <usługa>
docker exec otbr ot-ctl state                   # tylko dongle USB: oczekiwane leader albo router
docker compose run --rm bridge nodes            # kontroler: dataset, Bluetooth, sparowane węzły
```

W panelu znaczniki „MQTT” i „Matter” w nagłówku pokazują, czy łącznik ma połączenie z brokerem i kontrolerem.

![Panel WWW - widok całości](../img/panel.png)

## `docker compose logs` kończy się błędem `invalid character '\x00'`

**Objaw:** po odcięciu zasilania (bez zamknięcia systemu) `docker compose logs bridge` (albo innej usługi) przerywa się z błędem `invalid character '\x00' looking for beginning of value` albo pokazuje tylko wpisy sprzed awarii. Zaobserwowane dwa razy na Raspberry Pi.

**Przyczyna:** system plików nie zdążył zapisać końca pliku dziennika Dockera - zostaje blok zer, a nowe wpisy trafiają za niego. Bramka działa normalnie; to tylko dziennik Dockera. Zakładka „Ustawienia” → „Logi” panelu go nie używa (dziennik łącznika jest w pamięci, a kontrolera w pliku `data/matter/logs/`).

**Rozwiązanie:** utworzyć kontener na nowo (nowy plik dziennika, dane zostają):

```bash
cd /opt/matter2supla && sudo docker compose up -d --force-recreate bridge   # albo inna usługa
```

Sterownik dziennika `local` zamiast `json-file` nie pomaga: w próbie z blokiem zer w środku pliku (Docker 29) oba sterowniki pokazały tylko wpisy sprzed bloku, więc konfiguracja zostaje bez zmian.

## Border router nie widzi dongla: `spinel_driver … Init() Failure`

**Objaw:** `otbr` kończy pracę i restartuje się, w logach `spinel_driver … Init() Failure`.

**Przyczyna:** otwarcie portu szeregowego ustawia linie DTR/RTS, a układ auto-resetu płytki wprowadza wtedy ESP32 w tryb programowania - RCP nie odpowiada.

**Rozwiązanie:** adres radia musi zawierać opcję `uart-init-deassert`. W `docker-compose.yml` jest ona ustawiona na stałe:

```text
spinel+hdlc+uart:///dev/ttyRCP?uart-baudrate=460800&uart-init-deassert
```

Jeśli zmieniano `OT_RCP_DEVICE`, przywróć tę opcję. Sprawdzone na mostku CH340.

Inne rzeczy do sprawdzenia przy tym objawie: czy istnieje `/dev/thread-rcp` (reguła udev, właściwe `idVendor`/`idProduct`), czy `RCP_BAUDRATE` to 460800, czy na płytkę faktycznie wgrano `ot_rcp` ([Radio Thread](../pierwsze-kroki/radio.md)).

## `matter-server` restartuje się z błędem `Unknown interface`

**Przyczyna:** zła nazwa interfejsu w `INFRA_IF` (plik `.env`). Wartość z `.env.example` to `eth0`; host może używać innej nazwy, zwłaszcza w maszynie wirtualnej.

**Rozwiązanie:** odczytaj nazwę (`ip -br link`), popraw `.env`, potem `docker compose up -d`.

## `docker compose` zgłasza „ustaw INFRA_IF w pliku .env”

Brakuje pliku `.env` albo zmiennej `INFRA_IF`: [Instalacja, krok 7](../pierwsze-kroki/instalacja.md#7-plik-env-i-katalogi).

## Kontroler nie ma Bluetootha

**Objaw:** panel pisze „Bluetooth w kontrolerze jest wyłączony” i że dostępne tylko parowanie urządzeń będących już w sieci; `bridge nodes` pokazuje `Bluetooth: False`.

Sprawdź po kolei:

1. Czy stos działa z dodatkiem Bluetooth: w `.env` musi być `COMPOSE_FILE=docker-compose.yml:docker-compose.bluetooth.yml`, a po zmianie `docker compose up -d`.
2. Czy na hoście jest BlueZ (`sudo apt install bluez`).
3. Czy adapter nie jest zablokowany ([niżej](#bluetooth-zablokowany-rfkill)).

## Bluetooth zablokowany (`rfkill`)

**Objaw (RPi):** wbudowany Bluetooth jest „soft blocked” i nie skanuje.

**Rozwiązanie:**

```bash
sudo rfkill unblock bluetooth
```

Po odblokowaniu skan z Raspberry Pi widział urządzenia w otoczeniu.

## Kontroler pada przy parowaniu: `write EPIPE` (AppArmor a D-Bus)

**Objaw (Ubuntu 26.04):** `matter-server` kończy pracę z `write EPIPE` przy pierwszym użyciu Bluetootha.

**Przyczyna:** domyślny profil AppArmor Dockera blokuje kontenerowi dostęp do D-Bus hosta, przez który kontroler rozmawia z BlueZ.

**Rozwiązanie:** `docker-compose.bluetooth.yml` ustawia dla `matter-server` `security_opt: apparmor=unconfined`; nie usuwaj tego wpisu. Na sprawdzanym Raspberry Pi OS AppArmor nie był aktywny, więc problem tam nie występował.

## „No commissionable device was discovered”

Kontroler nie znalazł urządzenia przez Bluetooth.

- Urządzenie nie jest w trybie parowania albo jest już sparowane z innym systemem: [Parowanie](../pierwsze-kroki/parowanie.md#tryb-parowania-urządzenia).
- Urządzenie jest za daleko od hosta.
- **Adapter Bluetooth nie odbiera pakietów.** Tak było w wariancie z VM: adapter hosta Proxmox przekazany do VM działał programowo (kontroler zgłaszał włączony Bluetooth), ale trzy skany nie wykryły żadnego urządzenia - prawdopodobnie brak podłączonych anten ([Maszyna wirtualna na Proxmox](../pierwsze-kroki/proxmox-vm.md#znane-ograniczenia)). Sprawdź, czy skan Bluetooth na hoście widzi cokolwiek w otoczeniu (np. narzędziem `bluetoothctl` z pakietu BlueZ); jeśli nie, problem leży w adapterze, a nie w konfiguracji. Rozwiązaniem był host z działającym Bluetooth (Raspberry Pi).

## Parowanie przerywa się: `le-connection-abort-by-local` (HCI 0x3e)

**Objaw (RPi 4):** połączenie BLE z urządzeniem jest nawiązywane tylko w części prób; parowanie kończy się błędem po kilku próbach kontrolera.

**Rozwiązanie:** ponowić parowanie tym samym kodem; urządzenie trzymać blisko Raspberry Pi i upewnić się, że nadal jest w trybie parowania. W testach gniazdko sparowało się przy drugim podejściu. Przyczyna niestabilności nie została ustalona.

## Urządzenie nie reaguje po odłączeniu z prądu

**Objaw:** po krótkim wyjęciu gniazdka i ponownym włożeniu komendy z panelu kończą się błędem „komenda nie została wykonana”.

**Wyjaśnienie:** urządzenie wraca do sieci Thread samo, ale kontroler odnawia sesję dopiero po ok. 1-2 minutach. W tym czasie komendy padają. Kanał nie przechodzi od razu w offline, bo subskrypcja kontrolera wygasa dopiero po ok. 1 min 44 s.

**Rozwiązanie:** odczekać 2 minuty. Ponowne parowanie nie jest potrzebne. Po dłuższym odłączeniu kanał przechodzi w SUPLA w offline po ok. 120 s (potwierdzone przez użytkownika 2026-11-26).

## `supla` pisze „czekam na /etc/supla-device/supla-device.yaml”

To stan normalny do czasu, aż istnieje konto SUPLA **i** pierwszy kanał. Wpisz konto w panelu i sparuj urządzenie obsługiwanego typu.

## `supla` pisze „ODMOWA STARTU - tożsamość SUPLA tej bramki jest zapamiętana”

Kontener `supla` wstrzymał start, bo zniknął albo jest uszkodzony plik `data/supla/guid_auth.yaml`, a bramka miała już tożsamość w SUPLA (odcisk w `config/supla/identity.json`). Start bez pliku utworzyłby nowe urządzenie w SUPLA Cloud. W panelu widać czerwony komunikat „Połączenie z SUPLA wstrzymane”.

- Masz kopię zapasową: zakładka „Ustawienia” → „System” → przycisk „Tylko tożsamość” przy kopii albo „Odtwórz tożsamość z pliku kopii…”. Z konsoli: `sudo ./host/restore.sh backups/m2s-backup-….tar.gz --identity-only`. Kontener sam zauważy plik w ciągu kilku sekund.
- Nie masz kopii: „Utwórz nową tożsamość…” i słowo `NOWA`. W SUPLA Cloud trzeba będzie dodać nowe urządzenie, a stare usunąć.

Szczegóły: [Ochrona tożsamości SUPLA](kopia-zapasowa.md#ochrona-tożsamości-supla).

## Odtworzenie albo stan początkowy z panelu nie rusza

- Panel pokazuje polecenie zamiast przycisków: sprawdź, czy w `.env` jest `M2S_HOST_MAINTENANCE=1`. Następnie odśwież jednostki na hoście: `sudo ./host/install-backup-timer.sh --refresh` (albo `sudo ./host/post-update.sh`). Funkcja wymaga także hasła panelu.
- „Host nie podjął zlecenia”: sprawdź `systemctl status m2s-maintenance.path m2s-maintenance.service`.
- Błąd po wykonaniu: dziennik jest w `logs/maintenance.log` (koniec także w `config/maintenance.log`), a poprzedni stan w katalogu `pre-restore-…` i w kopii `backups-update/m2s-reset-…`.

### Jak sprawdzić czas importu lub odtworzenia z panelu

W dzienniku systemd zobaczysz datę i godzinę również dla starszych wersji bramki, o ile system zachował wpisy.

```bash
sudo journalctl -u m2s-maintenance.service -n 50 -o short-iso --no-pager
```

Od wersji 0.8.3 każdy nowy wiersz w `logs/maintenance.log` i jego kopii w `config/maintenance.log` zaczyna się od czasu lokalnego hosta z przesunięciem względem UTC, np. `[2026-12-19 19:41:21 +0100]`. Starsze wpisy w pliku pozostają bez daty. Aby śledzić kolejną próbę na żywo, uruchom na hoście

```bash
sudo tail -n 50 -F /opt/matter2supla/logs/maintenance.log
```

## Żółty komunikat w panelu o koncie lub konflikcie kanałów

- „Nie podano konta SUPLA…” - w sekcji „Konto SUPLA” wpisz e-mail konta. Dla prywatnej instancji podaj też nazwę serwera.
- „zmiana złamałaby trwałość kanałów SUPLA…” - w `config/devices.yaml` usunięto urządzenie, zmieniono jego typ albo użyto numeru usuniętego kanału. Przywróć poprzednią treść pliku (np. z kopii zapasowej). Kanał usuwa się w SUPLA Cloud albo przyciskiem „Usuń z SUPLA…” w panelu, nie w pliku. Wyjaśnienie: [Jak działa bramka](../informacje/jak-to-dziala.md#trwałość-kanałów-supla).

## Bramka offline w SUPLA: konflikt kanałów

Czerwony komunikat nad listą kanałów „SUPLA odrzuca rejestrację bramki (konflikt kanałów)”, w logu `supla` „Channel conflict!” i „M2S: channel conflict report”. Panel podaje przyczynę i numer kanału:

- **kanał usunięty w panelu, a nadal istnieje w SUPLA Cloud** - usuń go w Cloud: urządzenie bramki, kanał o podanym numerze (czerwony napis „Konflikt”), „Usuń”. Bramka zarejestruje się sama w ciągu minuty;
- **serwer ma kanał, którego bramka nie zna** (np. po odtworzeniu starszej kopii) - usuń ten kanał w Cloud albo odtwórz kopię, w której jest;
- **kanał ma w Cloud inny typ** - usuń go w Cloud; łącznik wycofa numer, a urządzenie dodasz ponownie pod nowym numerem;
- **na serwerze brakuje kanału, a łącznik nie wie, czy go kiedyś przyjął** (zdarza się tylko przed pierwszą udaną rejestracją po aktualizacji) - jeśli usunięto go w Cloud, usuń go też w panelu („Usuń z SUPLA…”).

Kanał usunięty w SUPLA Cloud łącznik obsługuje sam - bez komunikatu o konflikcie, z zielonym potwierdzeniem nad listą. Całego urządzenia z Cloud nie trzeba usuwać. Szczegóły: [Usuwanie kanału](kanaly.md#usuwanie-kanału).

## Urządzenie nie pojawia się w SUPLA Cloud

- Sprawdź logi: `docker compose logs supla`.
- Czy w SUPLA Cloud włączone jest dodawanie (rejestracja) urządzeń.
- Sprawdź e-mail konta w „Ustawienia” → „System”. Przy pustym polu serwera klient SUPLA wyszukuje serwer publicznej chmury przez HTTPS. Jeżeli sieć blokuje połączenie z `iot.autodiscover.supla.org`, wpisz nazwę serwera ze swojego konta. Dla prywatnej instancji zawsze wpisz jej serwer.
- Dopisanie kanału do już zarejestrowanego urządzenia nie wymaga włączonej rejestracji urządzeń (serwer sprawdza ją tylko dla nowego urządzenia - w źródłach `supla-core`).

## Łącznik nie startuje po ustawieniu `web.host`

W logach `bridge`: „panel dostępny z sieci wymaga hasła” z poleceniem: „ustaw M2S_WEB_PASSWORD w .env”. Ustaw hasło i uruchom `docker compose up -d --force-recreate bridge`.

## Kontenery nie mogą zapisać danych

`matter-server`, `bridge` i `supla` pracują jako uid 1000:

```bash
sudo chown -R 1000:1000 data/matter data/supla data/bridge config
```

## Pudełko radiowe: urządzenia Thread niedostępne, choć pudełko działa

Najczęściej serwer nie przyjął trasy do sieci Thread ogłaszanej przez pudełko. Sprawdź sekcję „Trasa do sieci Thread” w zakładce „Sieć” → „Radia” albo:

```bash
docker compose exec -T bridge m2s-bridge radio-status
ip -6 route | grep fe80
```

Prawidłowo w tablicy tras jest prefiks OMR pudełka (`fdxx:…::/64`) przez jego adres `fe80::…`. Poprawka zależy od tego, co zarządza siecią serwera (NetworkManager, systemd-networkd albo samo jądro) - opis: [Pudełko radiowe, trasa](../pierwsze-kroki/pudelko-radiowe.md#4-trasa-do-sieci-thread-na-serwerze). Na Raspberry Pi z NetworkManagerem i pudełkiem Thread ESP32-C6 (2026-12-17) trasa pojawiła się bez poprawek. Polecenia naprawcze dla pozostałych konfiguracji nie były sprawdzane na sprzęcie.

## Pudełko radiowe nie pojawia się w zakładce „Sieć” → „Radia”

Otwórz „Sieć” → „Radia” i sprawdź:

- pudełko musi być w tej samej sieci lokalnej (podsieci) co serwer; router Wi-Fi nie może izolować klientów,
- komunikat „Wykrywanie mDNS nie działa” w zakładce: port 5353 albo multicast zablokowany na serwerze. Łącznik współpracuje z avahi (oba otwierają port 5353 ze współdzieleniem), ale avahi nie może mieć `disallow-other-stacks=yes` w `/etc/avahi/avahi-daemon.conf`,
- konsola pudełka (strona wgrywania, zakładka „Konsola”, polecenie `status`) pokazuje, czy pudełko ma Wi-Fi i adres.

## Zigbee przestaje działać po uruchomieniu skryptu pudełka albo kreatora

Objaw: zaraz po `sudo ./host/radio-box.sh` albo `sudo ./host/wizard.sh` urządzenia Zigbee przestają odpowiadać i zostają niedostępne. W `docker compose logs ziggurat` najpierw `radio error: radio command timed out`, potem przy każdej ramce `unexpected transmit failure: Failed`.

Przyczyna (wersje skryptów sprzed 18 grudnia 2026): wykrywanie pudełek otworzyło port płytki radia Zigbee, choć używał go kontener `zigbee-serial`. Otwarcie portu zresetowało płytkę (impuls DTR/RTS), zmiana prędkości portu (ustawienia portu są wspólne dla wszystkich, którzy go mają otwartego) zagłuszyła jej komunikat o restarcie, a Ziggurat dalej wysyłał ramki do radia, które po restarcie nie miało ustawień sieci. Samo z tego nie wychodzi.

Naprawa - ponowne uruchomienie usług Zigbee (sieć i parowania zostają, łącznik ustawia radio od nowa):

```bash
cd /opt/matter2supla
sudo docker compose restart zigbee-serial ziggurat bridge
```

Obecne skrypty portów zajętych nie otwierają (opis: [Pudełko radiowe, ustawienie przez kabel](../pierwsze-kroki/pudelko-radiowe.md#ustawienie-przez-kabel-usb-kreator)). To samo dotyczy dongla Thread używanego przez `otbr`.

## Po aktualizacji `otbr` nie startuje albo `docker compose up -d` go pomija

Od wersji z pudełkami radiowymi `otbr` jest w profilu compose `usb-thread`. Instalacje z donglem dostają przy aktualizacji (`host/update.sh`) linię `COMPOSE_PROFILES=usb-thread` w `.env`. Jeśli jej brak (np. pliki projektu zaktualizowane ręcznie), działający kontener `otbr` pracuje dalej, ale po jego usunięciu `docker compose up -d` nie utworzy go ponownie. Dopisz linię ręcznie albo uruchom `sudo ./host/init-thread.sh` - dopisze ją sama, gdy rozpozna dongle.

## Niesprawdzone wskazówki dla VM

Zapora Proxmox (conntrack) i `multicast_snooping` mostu: [Maszyna wirtualna na Proxmox](../pierwsze-kroki/proxmox-vm.md#zapora-i-multicast).
