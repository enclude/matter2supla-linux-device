# Bezpieczeństwo

Ta strona opisuje granice zaufania w bramce: kto może co zmienić, co jest chronione, a co nie, i jak wyłączyć ścieżkę od panelu WWW do skryptów hosta.

**Stan sprawdzenia:** opisane zabezpieczenia są pokryte testami (atrapy poleceń, drzewa katalogów w `/tmp`, bez prawdziwego roota). Na Raspberry Pi nie były jeszcze uruchamiane w tej postaci.

## Granice zaufania

| Strefa | Kto w niej działa | Co może |
| --- | --- | --- |
| host (root) | skrypty `host/*.sh` uruchamiane przez systemd albo ręcznie, Docker | wszystko |
| kontener `bridge` (uid 1000) | łącznik i panel WWW | `config/`, `data/matter` (tylko odczyt), `data/supla`, `data/bridge`, `data/zigbee`; sterowanie wszystkimi urządzeniami; zlecenia dla hosta (kopia, odtworzenie, stan początkowy) |
| użytkownik panelu | każdy, kto zna hasło panelu | to samo co łącznik, przez przeglądarkę |
| sieć lokalna | każde urządzenie w LAN | tylko panel WWW, gdy jest wystawiony (`--lan`) |

Z tego wynikają trzy zasady:

1. **Hasło panelu traktuj jak hasło roota.** Z panelu można pobrać kopię zapasową ze wszystkimi sekretami (dane sieci Matter i Thread, tożsamość SUPLA, `.env`), odtworzyć dowolną kopię i przywrócić stan początkowy. Skrypty hosta są napisane tak, żeby żadna z tych dróg nie dawała wykonania kodu jako root, ale nie warto na tym polegać.
2. **Łącznik nie jest zaufany przez hosta.** Wszystko, co łącznik zapisał (pliki w `config/` i katalogach danych, zlecenia, wysłane kopie, część każdej kopii zapasowej), host traktuje jak dane z zewnątrz.
3. **Pliki wykonywane przez roota zmienia tylko root.** Inaczej każdy, kto może je zmienić, ma roota.

## Katalog projektu należy do roota

Skrypty hosta działają jako root. Odmawiają pracy (z poleceniem naprawy), gdy:

- katalog projektu albo którykolwiek katalog nadrzędny aż do `/` nie należy do roota albo może go zmieniać grupa lub inni (katalogi z bitem sticky, jak `/tmp`, są dozwolone),
- `host/`, `lib-*.sh`, pliki `docker-compose*.yml`, `bridge/`, `supla-device/` albo `.git` nie należą do roota albo są zapisywalne dla grupy lub innych,
- `.env` nie ma właściciela `root:root` i praw 0600,
- `data/` albo `data/otbr` nie należą do roota albo są zapisywalne dla grupy lub innych.

Naprawa: `sudo ./host/install.sh --fix-owner`. Projekt w katalogu domowym trzeba najpierw przenieść (`sudo mv … /opt/matter2supla`), bo katalog domowy należy do użytkownika. Kontrola w czasie pracy wykrywa pomyłkę w konfiguracji - zmienionego skryptu nie da się zmusić, żeby sprawdził sam siebie. Właściwa bramka to instalacja (`host/install.sh`), instalacja jednostek systemd (`host/install-backup-timer.sh`) i aktualizacja (`host/update.sh`), które sprawdzają układ przed czymkolwiek innym.

Każdy, kto należy do grupy `docker`, ma w praktyce uprawnienia roota - nie dodawaj tam zwykłych kont.

## Wymiana plików między hostem a łącznikiem

Root nigdy nie otwiera po nazwie plików w katalogach, które może zmieniać łącznik. Robi to pomocnik `host/lib-safe-io.py` uruchamiany z prawami łącznika (uid 1000, bez grup i uprawnień): przechodzi ścieżkę od otwartego katalogu bez podążania za dowiązaniami, zapisuje przez nowy plik tymczasowy i podmianę w tym samym katalogu, czyta tylko zwykłe pliki z jednym dowiązaniem, a dane przekazuje przez potok. Dowiązanie albo twarde dowiązanie podłożone przez łącznik kończy się błędem albo pominięciem pliku, nie zapisem lub odczytem pliku roota. Szczegóły: [Kopia zapasowa](../instrukcja/kopia-zapasowa.md#protokół-zleceń).

Dziennik zleceń z panelu jest w `logs/maintenance.log` (katalog tylko dla roota); do `config/maintenance.log` trafia tylko jego koniec, bez znaków sterujących.

## Kopie zapasowe i odtwarzanie

- Kopie powstają w katalogu roboczym roota i dopiero potem są przenoszone do `backups/` albo `backups-update/`. Dowiązania i pliki z kilkoma dowiązaniami w tych katalogach są usuwane przy przejęciu katalogu.
- Odtworzenie ustawia właścicieli i prawa według stałych reguł, nie z archiwum.
- `.env` z kopii nie jest przenoszony bez opcji `--with-env` (tylko z konsoli; pokazuje różnice, pyta i przyjmuje wyłącznie znane klucze z poprawnymi wartościami). `COMPOSE_FILE` czy `RCP_DEVICE` decydują, jakie kontenery i z jakimi urządzeniami uruchamia root, a część każdej kopii pochodzi od łącznika.
- Pliki wysłane przez panel trafiają do `backups-upload/` i są odtwarzane tylko z `--untrusted-upload`: z `data/otbr` brany jest wtedy wyłącznie dataset Thread.

**Kopie sprzed tych zmian** (grudzień 2026) mogą zawierać w `data/otbr` pliki podłożone przez łącznik. Odtwarzaj je tylko, jeśli wiesz, skąd pochodzą.

## Panel WWW

- Domyślnie panel słucha tylko na `127.0.0.1`. Z sieci (`--lan`, `web.host` w `config/devices.yaml`) wymaga hasła `M2S_WEB_PASSWORD` - bez hasła łącznik nie uruchomi panelu na adresie innym niż pętla zwrotna.
- **Kopie, odtwarzanie i stan początkowy wymagają hasła** także na `127.0.0.1`: bez hasła panel odrzuca pobranie kopii, wysłanie kopii, odtworzenie i stan początkowy z komunikatem, że trzeba ustawić hasło.
- **Nazwy hosta:** panel odpowiada tylko na żądania z nagłówkiem `Host` będącym adresem IP, `localhost`, adresem z `web.host`, nazwą maszyny (także `<nazwa>.local`) albo nazwą z `M2S_WEB_HOSTS` w `.env` (lista po przecinku, np. `M2S_WEB_HOSTS=bramka.dom.lan`). Inne dostają odpowiedź 421. To chroni przed atakiem DNS rebinding - stroną w przeglądarce, która podstawia pod swoją nazwę adres bramki.
- **Limit logowań:** po 5 nieudanych próbach z jednego adresu (dla IPv6: z sieci /64) blokada 30 s, dalej dwa razy dłuższa po każdej próbie, najwyżej godzina. Próba jest liczona, zanim panel przeczyta hasło, więc zerwane połączenia też się liczą. Przy zgadywaniu z wielu adresów (ponad 50 nieudanych prób w 10 minut) logowanie nie jest blokowane - próby idą po jednej, co 2 sekundy. Zalogowane sesje działają bez zmian.
- Żądania zmieniające stan muszą mieć nagłówek `Origin` zgodny z adresem panelu (ochrona przed CSRF).
- Panel działa po HTTP. Hasło i ciasteczko sesji idą w sieci lokalnej otwartym tekstem - nie wystawiaj panelu do Internetu; zdalnie używaj tunelu SSH albo VPN.

## Czego bramka nie chroni

- Urządzeń w sieci lokalnej, które podsłuchują ruch HTTP do panelu.
- Przed użytkownikiem z hasłem panelu: może zniszczyć konfigurację (stan początkowy) albo cofnąć ją do starszej kopii. Kopia sprzed każdej takiej operacji trafia do `backups-update/`.
- Przed przejętym kontenerem `bridge`: ma te same możliwości co użytkownik panelu, w tym sterowanie urządzeniami i dostęp do danych sieci Matter i tożsamości SUPLA. Nie ma natomiast drogi do roota na hoście.
- Brokera MQTT, WebSocketu `matter-server` i REST border routera: słuchają na `127.0.0.1` bez hasła, więc korzystać z nich może każde konto na hoście ([Porty](jak-to-dziala.md#porty)). Nie wystawiaj ich do sieci i nie dawaj obcym kont na hoście.

## Wyłączenie zleceń z panelu do hosta

Odtwarzanie i stan początkowy z panelu działają przez jednostkę `m2s-maintenance.path`, która uruchamia `host/maintenance.sh` jako root. Żeby wyłączyć tę drogę na stałe:

```bash
echo 'M2S_HOST_MAINTENANCE=0' | sudo tee -a /opt/matter2supla/.env > /dev/null
sudo ./host/install-backup-timer.sh
```

`host/install-backup-timer.sh` nie instaluje wtedy `m2s-maintenance.path` (i wyłącza ją, jeśli była), a `host/maintenance.sh` odmawia pracy nawet uruchomiony ręcznie. Panel pokazuje polecenia do wykonania na hoście zamiast przycisków. Codzienne i ręczne kopie działają dalej; odtwarzanie i stan początkowy są dostępne z konsoli (`host/restore.sh`, `host/factory-reset.sh`).

Jednostki systemd bramki działają z `UMask=0077`, `NoNewPrivileges=yes` i `PrivateTmp=yes`. `ProtectHome` nie jest włączone, bo polecenie `docker` korzysta z `/root/.docker`. Usługi uruchamiane przez jednostki `.path` nie mają limitu startów (`StartLimitIntervalSec=0`), więc seria zleceń nie wyłączy jednostki `.path` na stałe.
