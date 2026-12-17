# Bezpieczeństwo

Ta strona opisuje granice zaufania w bramce: kto może co zmienić, co jest chronione, a co nie, i jak włączyć (domyślnie wyłączoną) ścieżkę od panelu WWW do odtwarzania na hoście.

**Stan sprawdzenia:** opisane zabezpieczenia są pokryte testami (atrapy poleceń, drzewa katalogów w `/tmp`, bez prawdziwego roota). Na Raspberry Pi nie były jeszcze uruchamiane w tej postaci.

## Granice zaufania

| Strefa | Kto w niej działa | Co może |
| --- | --- | --- |
| host (root) | skrypty `host/*.sh` uruchamiane przez systemd albo ręcznie, Docker | wszystko |
| kontener `bridge` (uid 1000) | łącznik i panel WWW | `config/`, `data/matter` (tylko odczyt), `data/supla`, `data/bridge`, `data/zigbee`; sterowanie wszystkimi urządzeniami; zlecenie kopii dla hosta, a przy `M2S_HOST_MAINTENANCE=1` także odtworzenia i stanu początkowego |
| kontener `supla` (uid 1000) | `supla-device` | konfiguracja pisana przez łącznik; kanały typu `Cmd` uruchamiają polecenia w tym kontenerze - ma więc te same prawa co łącznik i nie ma uprawnień jądra |
| kontener `mqtt` (uid 1883) | Mosquitto | konfiguracja w `mosquitto/` należy do roota (tylko do odczytu), system plików kontenera tylko do odczytu |
| użytkownik panelu | każdy, kto zna hasło panelu | to samo co łącznik, przez przeglądarkę |
| sieć lokalna | każde urządzenie w LAN | tylko panel WWW, gdy jest wystawiony (`--lan`) |

Konto o uid 1000 na hoście to zwykle pierwsze konto utworzone przy instalacji systemu - w Raspberry Pi OS z `sudo` bez hasła. Pliki, które może zmieniać łącznik, może więc zmieniać także to konto (i odwrotnie: kto przejmie łącznik, nie dostaje przez to tego konta, ale kto ma to konto, ma zwykle roota). Granica łącznik - root chroni przed przejętym kontenerem i jego plikami, nie przed właścicielem tego konta.

Z tego wynikają trzy zasady:

1. **Hasło panelu traktuj jak hasło roota.** Z panelu można pobrać kopię zapasową ze wszystkimi sekretami (dane sieci Matter i Thread, tożsamość SUPLA, `.env`), odtworzyć dowolną kopię i przywrócić stan początkowy. Skrypty hosta są napisane tak, żeby żadna z tych dróg nie dawała wykonania kodu jako root, ale nie warto na tym polegać.
2. **Łącznik nie jest zaufany przez hosta.** Wszystko, co łącznik zapisał (pliki w `config/` i katalogach danych, zlecenia, wysłane kopie, część każdej kopii zapasowej), host traktuje jak dane z zewnątrz.
3. **Pliki wykonywane przez roota zmienia tylko root.** Inaczej każdy, kto może je zmienić, ma roota.

## Katalog projektu należy do roota

Skrypty hosta działają jako root. Odmawiają pracy (z poleceniem naprawy), gdy:

- katalog projektu albo którykolwiek katalog nadrzędny aż do `/` nie należy do roota albo może go zmieniać grupa lub inni (katalogi z bitem sticky, jak `/tmp`, są dozwolone),
- `host/`, `lib-*.sh`, pliki `docker-compose*.yml`, `bridge/`, `supla-device/` albo `.git` nie należą do roota albo są zapisywalne dla grupy lub innych,
- `.env` nie ma właściciela `root:root` i praw 0600,
- `data/` albo `data/otbr` nie należą do roota albo są zapisywalne dla grupy lub innych,
- w kodzie (`host/`, `bridge/`, `supla-device/`, pliki w katalogu głównym) jest zwykły plik z kilkoma twardymi dowiązaniami (mógłby być tym samym plikiem co plik w katalogu łącznika),
- `.git/config` ma wpisy, przez które `git` uruchamia polecenia albo czyta inne pliki (`include`, `includeIf`, `core.fsmonitor`, `core.hooksPath`, `core.sshCommand`, filtry, aliasy i podobne), a `.git/hooks` zawiera coś poza przykładami `*.sample`,
- jest `docker-compose.override.yml` albo inny nieznany plik `docker-compose*.yml`.

**Naprawa: nowy klon, nie zmiana właściciela.** Samo przejęcie plików przez roota nie mówi, co ktoś zmienił, zanim należały do roota. Skrypt podaje polecenia przeniesienia samych danych (`config/`, `data/`, `.env`) do świeżej kopii repozytorium:

```bash
cd <stary katalog> && sudo docker compose down
sudo tar -C <stary katalog> -czf /root/m2s-migracja.tar.gz --exclude=data/matter/logs data config .env
sudo git clone https://github.com/enclude/matter2supla-linux-device.git /opt/matter2supla
cd /opt/matter2supla && sudo ./host/install.sh [--lan]
sudo ./host/restore.sh /root/m2s-migracja.tar.gz --force --with-env --start
```

`host/restore.sh` sprawdza archiwum jak każdą kopię (nazwy, typy, rozmiary, właściciele ustawiani według reguł, nie z archiwum). Dawna opcja `host/install.sh --fix-owner` została usunięta. Kontrola w czasie pracy wykrywa pomyłkę w konfiguracji - zmienionego skryptu nie da się zmusić, żeby sprawdził sam siebie. Właściwa bramka to instalacja (`host/install.sh`), instalacja jednostek systemd (`host/install-backup-timer.sh`) i aktualizacja (`host/update.sh`), które sprawdzają układ przed czymkolwiek innym.

Każdy, kto należy do grupy `docker`, ma w praktyce uprawnienia roota - nie dodawaj tam zwykłych kont.

## Wymiana plików między hostem a łącznikiem

Root nigdy nie otwiera po nazwie plików w katalogach, które może zmieniać łącznik. Robi to pomocnik `host/lib-safe-io.py`. Startuje jako root (`python3 -I -S`), zanim dotknie czegokolwiek, zamyka odziedziczone deskryptory, zakłada nową sesję (bez terminala roota), zrzuca grupy i przechodzi na uid i gid 1000, sprawdza, że powrót do roota się nie udaje, i ustawia `PR_SET_NO_NEW_PRIVS` oraz `PR_SET_DUMPABLE=0` - gdy którykolwiek krok się nie uda, odmawia pracy. Proces z uid 1000 nie może więc podłączyć się do niego debuggerem ani przejąć terminala roota. Wejście dostaje z `/dev/null` (albo z potoku przy zapisie), wyjście zawsze przez potoki, a każde wywołanie ma limit czasu. Dalej przechodzi ścieżkę od otwartego katalogu bez podążania za dowiązaniami, zapisuje przez nowy plik tymczasowy i podmianę w tym samym katalogu, czyta tylko zwykłe pliki z jednym dowiązaniem, a dane przekazuje przez potok. Dowiązanie albo twarde dowiązanie podłożone przez łącznik kończy się błędem albo pominięciem pliku, nie zapisem lub odczytem pliku roota. Drzewa przechodzi bez rekurencji i z limitami (głębokość, liczba plików, rozmiar, czas), poprawia prawa własnych katalogów bez dostępu (np. 000), więc katalog podłożony przez łącznik nie blokuje kopii, odtworzenia ani aktualizacji.

Każde `chown -R … 1000` skryptów hosta odmawia, gdy w drzewie jest plik z kilkoma twardymi dowiązaniami. Szczegóły: [Kopia zapasowa](../instrukcja/kopia-zapasowa.md#protokół-zleceń).

Dziennik zleceń z panelu jest w `logs/maintenance.log` (katalog tylko dla roota); do `config/maintenance.log` trafia tylko jego koniec, bez znaków sterujących.

## Kopie zapasowe i odtwarzanie

- Kopie powstają w katalogu roboczym roota i dopiero potem są przenoszone do `backups/` albo `backups-update/`. Dowiązania i pliki z kilkoma dowiązaniami w tych katalogach są usuwane przy przejęciu katalogu.
- Kopia stosuje tę samą regułę nazw co odtworzenie (drukowalne ASCII). Pliki o innych nazwach są pomijane i liczone, a gotowe archiwum przechodzi tę samą kontrolę co przy odtwarzaniu - kopia, której nie dałoby się odtworzyć, kończy się błędem. Panel pokazuje przy kopii „kopia niepełna: N pominiętych plików”.
- Odtworzenie najpierw wszystko sprawdza i przygotowuje obok, a dopiero potem podmienia `data/` i `config/` (przeniesienie całych katalogów). Błąd w trakcie podmiany przywraca poprzedni stan i ponownie uruchamia usługi, które działały.
- Odtworzenie ustawia właścicieli i prawa według stałych reguł, nie z archiwum.
- `.env` z kopii nie jest przenoszony bez opcji `--with-env` (tylko z konsoli; pokazuje różnice, pyta i przyjmuje wyłącznie znane klucze z poprawnymi wartościami). `COMPOSE_FILE` czy `RCP_DEVICE` decydują, jakie kontenery i z jakimi urządzeniami uruchamia root, a część każdej kopii pochodzi od łącznika.
- Pliki wysłane przez panel trafiają do `backups-upload/` i są odtwarzane tylko z `--untrusted-upload`: z `data/otbr` brany jest wtedy wyłącznie dataset Thread.

**Kopie sprzed tych zmian** (grudzień 2026) mogą zawierać w `data/otbr` pliki podłożone przez łącznik. Odtwarzaj je tylko, jeśli wiesz, skąd pochodzą.

## Panel WWW

- Domyślnie panel słucha tylko na `127.0.0.1`. Z sieci (`--lan`, `web.host` w `config/devices.yaml`) wymaga hasła `M2S_WEB_PASSWORD` - bez hasła łącznik nie uruchomi panelu na adresie innym niż pętla zwrotna.
- **Bez hasła panel jest tylko do podglądu**, także na `127.0.0.1`: każde konto na hoście mogłoby inaczej zmienić serwer SUPLA (bramka wysłałaby tam swój GUID i AuthKey), utworzyć nową tożsamość, zmienić Wi-Fi albo sieć Thread, przejąć lub zwolnić pudełko radiowe i zlecić kopię. Pierwsze hasło ustawia się w panelu (baner na górze), ale tylko wprost z tego urządzenia: adres i nazwa hosta z pętli zwrotnej, bez nagłówków pośrednika (`X-Forwarded-For` i podobnych). W `config/web-password.json` zapisywany jest skrót scrypt, nie hasło. `M2S_WEB_PASSWORD` w `.env` ma pierwszeństwo; panel w LAN nadal wymaga hasła w `.env`.
- Kto pierwszy ustawi hasło na panelu bez hasła, ten je zna - na hoście z obcymi kontami ustaw hasło w `.env` od razu (robi to `host/install.sh --lan`).
- **Nazwy hosta:** panel odpowiada tylko na żądania z nagłówkiem `Host` będącym adresem IP, `localhost`, adresem z `web.host`, nazwą maszyny (także `<nazwa>.local`) albo nazwą z `M2S_WEB_HOSTS` w `.env` (lista po przecinku, np. `M2S_WEB_HOSTS=bramka.dom.lan`). Inne dostają odpowiedź 421. To chroni przed atakiem DNS rebinding - stroną w przeglądarce, która podstawia pod swoją nazwę adres bramki.
- **Limit logowań:** po 5 nieudanych próbach z jednego adresu (dla IPv6: z sieci /64) blokada 30 s, dalej dwa razy dłuższa po każdej próbie, najwyżej godzina. Próba jest liczona, zanim panel przeczyta hasło i zanim stanie w kolejce, więc zerwane połączenia też się liczą. Przy zgadywaniu z wielu adresów (ponad 50 nieudanych prób w 10 minut) logowanie nie jest blokowane - próby idą po jednej, co 2 sekundy; w kolejce czekają najwyżej 4 próby i jedna z danego adresu, reszta dostaje od razu odpowiedź 429. Po odczekaniu w kolejce blokada adresu jest sprawdzana ponownie. Zalogowane sesje działają bez zmian.
- **Kopia ręczna** z panelu najwyżej raz na 10 minut, także po nieudanej próbie; ten sam odstęp pilnuje host (`host/backup.sh`, `logs/backup-manual.last`). Kopie wysłane z panelu: najwyżej 2 w `backups-upload/`.
- **Przejęcie pudełka radiowego** wymaga odcisku certyfikatu (także w API): panel przypina dokładnie ten certyfikat, który użytkownik mógł porównać z konsolą pudełka.
- Żądania zmieniające stan muszą mieć nagłówek `Origin` zgodny z adresem panelu (ochrona przed CSRF).
- Panel działa po HTTP. Hasło i ciasteczko sesji idą w sieci lokalnej otwartym tekstem - nie wystawiaj panelu do Internetu; zdalnie używaj tunelu SSH albo VPN.

## Czego bramka nie chroni

- Urządzeń w sieci lokalnej, które podsłuchują ruch HTTP do panelu.
- Przed użytkownikiem z hasłem panelu: może zniszczyć konfigurację (stan początkowy) albo cofnąć ją do starszej kopii. Kopia sprzed każdej takiej operacji trafia do `backups-update/`.
- Przed przejętym kontenerem `bridge`: ma te same możliwości co użytkownik panelu, w tym sterowanie urządzeniami i dostęp do danych sieci Matter i tożsamości SUPLA. Nie ma natomiast drogi do roota na hoście.
- Brokera MQTT, WebSocketu `matter-server` i REST border routera: słuchają na `127.0.0.1` bez hasła, więc korzystać z nich może każde konto na hoście ([Porty](jak-to-dziala.md#porty)). Nie wystawiaj ich do sieci i nie dawaj obcym kont na hoście.
- Kontenerów `matter-server`, `otbr` i Zigbee: działają z uprawnieniami potrzebnymi do sieci i urządzeń (np. `NET_ADMIN`) i nie zostały ograniczone tak jak `bridge`, `supla` i `mqtt`.

## Kontenery i ich katalogi

- `mqtt`: konfiguracja w `mosquitto/` (katalog projektu, należy do roota, podłączona tylko do odczytu). Dawniej leżała w `config/mosquitto`, który może zmieniać łącznik - a wpis `plugin` albo `include_dir` w konfiguracji Mosquitto ładuje dowolny kod. `host/post-update.sh` usuwa stary katalog. Broker działa jako uid 1883, bez uprawnień jądra, z systemem plików tylko do odczytu.
- `supla`: podłączony jest cały `config/` (wpis w katalogu roota), nie `config/supla` - łącznik mógłby podmienić `config/supla` na dowiązanie do dowolnego katalogu hosta, a Docker podłączyłby go jako root. Kontener działa jako uid 1000 bez uprawnień jądra; kanały `Cmd` w konfiguracji pisanej przez łącznik dają wykonanie poleceń w tym kontenerze, czyli nic ponad to, co łącznik już ma.
- `bridge`: uid 1000, bez uprawnień jądra, `no-new-privileges`.
- W repozytorium nie ma już plików w `config/` (wzór konfiguracji to `devices.example.yaml` w katalogu głównym), więc `git` uruchomiony przez roota przy aktualizacji niczego w `config/` nie zapisuje; `host/update.sh` na czas zmiany wersji odsuwa `config/` i wyłącza w `git` wszystko, co mogłoby uruchomić polecenie (`core.fsmonitor`, `core.hooksPath`, `core.sshCommand`, protokoły `ext` i `file`).

## Zlecenia z panelu do hosta (domyślnie wyłączone)

Odtwarzanie i stan początkowy z panelu działają przez jednostkę `m2s-maintenance.path`, która uruchamia `host/maintenance.sh` jako root. **Ta droga jest domyślnie wyłączona.** Włączenie:

```bash
echo 'M2S_HOST_MAINTENANCE=1' | sudo tee -a /opt/matter2supla/.env > /dev/null
sudo ./host/install-backup-timer.sh --refresh
```

Włącza tylko dokładnie `1` (odczyt jak w `docker compose`: cudzysłowy, spacje i komentarz po ` #` są dozwolone, liczy się ostatni wpis); każda inna wartość albo brak zmiennej to wyłączenie. Wyłączone: `host/install-backup-timer.sh` nie instaluje `m2s-maintenance.path` (i wyłącza ją, jeśli była), `host/maintenance.sh` odmawia pracy nawet uruchomiony ręcznie, a panel pokazuje polecenia do wykonania na hoście i sposób włączenia. W istniejących instalacjach `host/post-update.sh` wyłącza tę jednostkę przy aktualizacji, jeśli w `.env` nie ma `M2S_HOST_MAINTENANCE=1`, i wypisuje o tym komunikat. Codzienne i ręczne kopie działają zawsze; odtwarzanie i stan początkowy są dostępne z konsoli (`host/restore.sh`, `host/factory-reset.sh`).

Jednostki systemd bramki działają z `UMask=0077`, `NoNewPrivileges=yes` i `PrivateTmp=yes`. `ProtectHome` nie jest włączone, bo polecenie `docker` korzysta z `/root/.docker`. Usługi uruchamiane przez jednostki `.path` nie mają limitu startów (`StartLimitIntervalSec=0`), więc seria zleceń nie wyłączy jednostki `.path` na stałe.
