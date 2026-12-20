# Bezpieczeństwo

Ta strona opisuje granice zaufania w bramce: kto może co zmienić, co jest chronione, a co nie, i jak włączyć (domyślnie wyłączoną) ścieżkę od panelu WWW do odtwarzania na hoście.

**Stan sprawdzenia:** opisane zabezpieczenia są pokryte testami (atrapy poleceń, drzewa katalogów w `/tmp`, bez prawdziwego roota). Na Raspberry Pi nie były jeszcze uruchamiane w tej postaci.

## Granice zaufania

| Strefa | Kto w niej działa | Co może |
| --- | --- | --- |
| host (root) | skrypty `host/*.sh` uruchamiane przez systemd albo ręcznie, Docker | wszystko |
| kontener `bridge` (uid 1000) | łącznik i panel WWW | `config/`, `data/bridge`, `data/zigbee` (z dodatkiem Zigbee), tylko odczyt: `data/matter`, `backups/`, `backups-update/`; sterowanie wszystkimi urządzeniami; zlecenie kopii dla hosta, przy `M2S_PANEL_UPDATE=1` aktualizacji do najnowszego wydania, a przy `M2S_HOST_MAINTENANCE=1` także odtworzenia, stanu początkowego i importu kopii bramki ESP |
| kontener `supla` (uid 1000) | `supla-device` | konfiguracja pisana przez łącznik; kanały typu `Cmd` uruchamiają polecenia w tym kontenerze - ma więc te same prawa co łącznik i nie ma uprawnień jądra |
| kontener `mqtt` (uid 1883) | Mosquitto | konfiguracja w `mosquitto/` należy do roota (tylko do odczytu), system plików kontenera tylko do odczytu |
| użytkownik panelu | każdy, kto zna hasło panelu | to samo co łącznik, przez przeglądarkę |
| konto na hoście | każdy, kto ma powłokę na hoście (także bez `sudo`) | pełne sterowanie bramką przez usługi bez hasła na `127.0.0.1` - [niżej](#konta-na-hoście) |
| sieć lokalna | każde urządzenie w LAN | tylko panel WWW, gdy jest wystawiony (`--lan`) |

Konto o uid 1000 na hoście to zwykle pierwsze konto utworzone przy instalacji systemu - w Raspberry Pi OS z `sudo` bez hasła. Pliki, które może zmieniać łącznik, może więc zmieniać także to konto (i odwrotnie: kto przejmie łącznik, nie dostaje przez to tego konta, ale kto ma to konto, ma zwykle roota). Granica łącznik - root chroni przed przejętym kontenerem i jego plikami, nie przed właścicielem tego konta.

### Konta na hoście

Panel bez hasła tylko do podglądu chroni przed siecią lokalną i przed stronami w przeglądarce, **nie przed kontami na hoście**. Usługi na pętli zwrotnej nie mają uwierzytelniania, więc każde konto z powłoką (także zwykłe, bez `sudo`) może przez nie zrobić to samo co łącznik:

- WebSocket kontrolera Matter `127.0.0.1:5580` - parowanie, usuwanie i sterowanie urządzeniami Matter, odczyt danych sieci,
- broker MQTT `127.0.0.1:1883` (anonimowy) - sterowanie każdym kanałem, podszycie się pod stan urządzeń w SUPLA i otwarcie parowania Zigbee przy włączonym dodatku Zigbee,
- REST border routera `127.0.0.1:8081` - odczyt i zmiana sieci Thread (w tym klucza sieci),
- z dodatkiem Zigbee: serwer Ziggurat `127.0.0.1:9999` i port radia `127.0.0.1:6638` (płytka przy USB albo przekaźnik do pudełka Zigbee) - bezpośredni dostęp do radia Zigbee.

Nie dawaj więc obcym kont na hoście bramki.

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
- Pliki wysłane przez panel trafiają do `backups-upload/` i są odtwarzane tylko z `--untrusted-upload`: z `data/otbr` brany jest wtedy wyłącznie dataset Thread, a `data/bridge/tls` (urząd certyfikacji panelu i jego klucz) jest pomijany - łącznik tworzy nowy urząd, więc telefony z zainstalowanym starym urzędem trzeba skonfigurować ponownie. Inaczej wysłany plik mógłby podłożyć urząd, którego klucz zna nadawca.
- Kopia zapisuje tylko zwykłe prawa dostępu (bez bitów setuid, setgid i sticky) i pomija pliki, których odtworzenie by się nie udało: ścieżki dłuższe niż 1024 znaki albo nazwy dłuższe niż 255 bajtów (liczone jak inne pominięte pliki). Limity kopii (liczba plików, rozmiar) są mniejsze niż limity odtworzenia, więc każdą zrobioną kopię da się odtworzyć.
- **Token pudełka radiowego jest w każdej kopii** (`config/radios.json`). Przy firmware bez podpisu obrazów (domyślnie) kto ma token, może wgrać do pudełka dowolny firmware - a pudełko trzyma klucz sieci Thread. Kopie przechowuj jak hasło; po utracie kopii zwolnij pudełko i przejmij je ponownie (nowy token).

**Kopie sprzed tych zmian** (grudzień 2026) mogą zawierać w `data/otbr` pliki podłożone przez łącznik. Odtwarzaj je tylko, jeśli wiesz, skąd pochodzą.

## Tymczasowy instalator WWW

[Tryb `--web`](../pierwsze-kroki/instalacja-www.md) działa wyłącznie przy pierwszej instalacji, w katalogu bez `.env`, `config/` i `data/`. Skrypt wymaga aktywnego terminala. Uruchamiaj go w zaufanej sieci. Nie przekierowuj portu 8098 z internetu.

- Na czas instalacji program nasłuchuje na jednym prywatnym adresie IPv4 hosta, a przy braku takiego adresu na `127.0.0.1`. Sam tworzy tymczasowy certyfikat HTTPS. Przed wpisaniem kodu sprawdź jego odcisk SHA-256 w terminalu. Zwykły panel na porcie 8099 używa osobnego certyfikatu.
- Jednorazowy kod w terminalu jest ważny 15 minut. Po pięciu błędnych próbach kolejne logowanie jest blokowane na 30 sekund. Kod otwiera jedną sesję. Przeglądarka trzyma jej identyfikator w `sessionStorage` tej karty. Ustawienia i hasła z formularza nie trafiają do pamięci trwałej przeglądarki przez skrypt instalatora.
- Po 30 minutach bezczynności przed instalacją lub 10 minutach po sukcesie serwer kończy pracę. W trakcie instalacji nie przerywa programowania z powodu rozłączenia przeglądarki. Na potwierdzenie każdego wgrania czeka 5 minut. Brak potwierdzenia oznacza rezygnację.
- Proces HTTPS działa bez uprawnień roota, sprawdza adres i pochodzenie żądań. Do wykonawcy przekazuje przez gniazdo lokalne wyłącznie komunikaty JSON. Wykonawca sprawdza sesję, dozwolone opcje i porty, korzysta z blokady `logs/host.lock`. Hasła przekazuje skryptowi przez standardowe wejście. Do przeglądarki odsyła opisy kroków, dziennik instalacji pozostaje na hoście.
- `Odśwież listę` nie otwiera portów. Dopiero `Sprawdź firmware` odpytuje wolne płytki ESP. W LXC sprawdź zajętość również poza kontenerem. Przed kasowaniem wykonawca sprawdza tożsamość portu i wymaga zgody dla konkretnej płytki.
- Instalator nie przyjmuje kopii bramki. Odnośnik `#start-…` tylko ustawia kolejność zwykłych formularzy po zalogowaniu na porcie 8099. Dla ESP nadal obowiązuje [osobna zgoda na zlecenia hosta](#zlecenia-z-panelu-do-hosta-domyślnie-wyłączone).

## Panel WWW

- Domyślnie panel słucha tylko na `127.0.0.1`. Z sieci (`--lan`, `web.host` w `config/devices.yaml`) wymaga hasła `M2S_WEB_PASSWORD` - bez hasła łącznik nie uruchomi panelu na adresie innym niż pętla zwrotna.
- **Bez hasła panel jest tylko do podglądu**, także na `127.0.0.1`: każde konto na hoście mogłoby inaczej zmienić serwer SUPLA (bramka wysłałaby tam swój GUID i AuthKey), utworzyć nową tożsamość, zmienić Wi-Fi albo sieć Thread, przejąć lub zwolnić pudełko radiowe i zlecić kopię. Pierwsze hasło ustawia się w panelu (baner na górze), ale tylko wprost z tego urządzenia: adres i nazwa hosta z pętli zwrotnej, bez nagłówków pośrednika (`X-Forwarded-For` i podobnych). W `config/web-password.json` zapisywany jest skrót scrypt, nie hasło. `M2S_WEB_PASSWORD` w `.env` ma pierwszeństwo; panel w LAN nadal wymaga hasła w `.env`.
- Kto pierwszy ustawi hasło na panelu bez hasła, ten je zna - na hoście z obcymi kontami ustaw hasło w `.env` od razu (robi to `host/install.sh --lan`).
- **Nazwy hosta:** panel odpowiada tylko na żądania z nagłówkiem `Host` będącym adresem IP, `localhost`, adresem z `web.host`, nazwą maszyny (także `<nazwa>.local`) albo nazwą z `M2S_WEB_HOSTS` w `.env` (lista po przecinku, np. `M2S_WEB_HOSTS=bramka.dom.lan`). Inne dostają odpowiedź 421. To chroni przed atakiem DNS rebinding - stroną w przeglądarce, która podstawia pod swoją nazwę adres bramki.
- **Limit logowań:** po 5 nieudanych próbach z jednego adresu (dla IPv6: z sieci /64) blokada 30 s, dalej dwa razy dłuższa po każdej próbie, najwyżej godzina. Próba jest liczona, zanim panel przeczyta hasło i zanim stanie w kolejce, więc zerwane połączenia też się liczą. Przy zgadywaniu z wielu adresów (ponad 50 nieudanych prób w 10 minut) logowanie nie jest blokowane - próby idą po jednej, co 2 sekundy; w kolejce czekają najwyżej 4 próby i jedna z danego adresu, reszta dostaje od razu odpowiedź 429. Po odczekaniu w kolejce blokada adresu jest sprawdzana ponownie. Zalogowane sesje działają bez zmian.
- **Kopia ręczna** z panelu najwyżej raz na 10 minut, także po nieudanej próbie; ten sam odstęp pilnuje host (`host/backup.sh`, `logs/backup-manual.last`). Kopie wysłane z panelu: najwyżej 2 w `backups-upload/`.
- **Przejęcie pudełka radiowego** wymaga odcisku certyfikatu (także w API): panel przypina dokładnie ten certyfikat, który użytkownik mógł porównać z konsolą pudełka. Odcisk zostaje zapamiętany także po zwolnieniu pudełka. Gdy pod tym samym identyfikatorem pojawi się inny certyfikat (problem „inny certyfikat niż przy przejęciu”), może to być reset pudełka **albo** inne urządzenie, które się pod nie podszywa - panel nie podpowiada wtedy nowego odcisku, tylko prosi o przepisanie go z konsoli szeregowej pudełka (polecenie `status`, co najmniej 16 pierwszych znaków). Bez tego potwierdzenia bramka nie wyśle pudełku klucza sieci Thread.
- **Połączenia z panelem:** najwyżej 64 połączenia w trakcie nawiązywania i 256 otwartych, z jednego adresu (dla IPv6: z sieci /64) 8 i 32; pętla zwrotna ma osobną pulę. Połączenie musi przysłać pierwszy bajt w 5 s, dokończyć TLS w 10 s i nagłówki żądania w 20 s od otwarcia; bezczynne połączenie keep-alive jest zamykane po 75 s. Kilka wolnych połączeń z jednego urządzenia nie blokuje więc panelu innym.
- **Nagłówki bezpieczeństwa:** każda odpowiedź ma `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff` i `Referrer-Policy: same-origin` (nie `no-referrer` - wtedy przeglądarka wysyła `Origin: null` i kontrola CSRF odrzucałaby własne żądania panelu), a strony panelu politykę CSP: skrypty i style tylko z jednorazowym kluczem (nonce) strony, połączenia tylko z tym samym adresem, bez osadzania w ramkach, bez wtyczek. Inne odpowiedzi mają CSP `default-src 'none'`.
- **Strona diagnostyczna `/dev`** ([Dane diagnostyczne](dane-diagnostyczne.md#panel-bramki-strona-dev)): to samo logowanie co panel; wszystko tylko do odczytu poza przełącznikiem szczegółowego dziennika (POST jak każda zmiana, wraca sam po 30 minutach). Tekst powstaje w łączniku, który przed oddaniem go przeglądarce zawsze usuwa hasła, tokeny, klucze, dataset Thread i kody parowania, a domyślnie także dane prywatne. Łącznik nie łączy się z usługą zgłoszeń - wysyła przeglądarka, po potwierdzeniu; tylko ta strona ma w CSP dodatkowy adres `https://matter2supla.zjawa.tech` w `connect-src`, a żądania idą bez ciasteczek i bez nagłówka `Referer`. Panel bez hasła (tylko do podglądu) pokazuje także pełną wersję danych - jak resztę panelu.
- Treść żądań JSON z `NaN` albo `Infinity` dostaje odpowiedź 400.
- Żądania zmieniające stan muszą mieć nagłówek `Origin` zgodny z adresem panelu (ochrona przed CSRF).
- Panel działa domyślnie po HTTPS ([niżej](#https-i-urząd-certyfikacji-bramki)); zwykły HTTP z sieci dostaje przekierowanie na `https://`, a z pętli zwrotnej (tunel SSH, skrypty na hoście) działa bez zmian. Ciasteczko sesji ustawione po HTTPS ma flagę `Secure`. Z `M2S_WEB_TLS=off` hasło i ciasteczko idą w sieci lokalnej otwartym tekstem. Nie wystawiaj panelu do Internetu; zdalnie używaj tunelu SSH albo VPN.
- **Parowanie przez Bluetooth telefonu** (`/api/ble-phone/ws`): wymaga zalogowanej sesji, hasła panelu i nagłówka `Origin` zgodnego z adresem panelu (połączenie WebSocket to żądanie GET, więc zwykła kontrola CSRF go nie obejmuje). Łącznik przekazuje ramki do WebSocketu `/ble` kontrolera na `127.0.0.1`, który sam nie ma żadnego uwierzytelniania i nigdy nie jest wystawiany do sieci. Jedna sesja naraz, najwyżej 15 minut; od telefonu przechodzą tylko obiekty JSON i ramki danych z urządzenia. Kto ma hasło panelu, i tak może parować - ta droga nie daje nic ponad to.
- **Skanowanie kodu QR na żywo** (`/api/qr/frame`, `/api/qr/check`): zalogowana sesja jak każda zmiana; klatka najwyżej 1,5 MB i 4 Mpx (sprawdzane przed rozpakowaniem), najwyżej jedna klatka na 0,2 s z jednej sesji i dwie dekodowane naraz (w wątkach, poza pętlą zdarzeń), reszta dostaje 429. Zdjęcie kodu (`/api/qr`): najwyżej 30 MB i 50 Mpx (sprawdzane przed rozpakowaniem), dekodowane w wątku, gdy trwa inne - 429. Klatki nie są zapisywane, a odczytany kod nie trafia do dziennika. Panel nie wysyła nagłówka `Permissions-Policy`, więc dostęp do aparatu dla własnej strony rozstrzyga zgoda użytkownika w przeglądarce.
- **Zapisane kody parowania** (`config/pairing-codes.json`, prawa 0600, [Parowanie](../pierwsze-kroki/parowanie.md#zapisane-kody-parowania)): kody nie trafiają do `/api/state` (tam tylko nazwa urządzenia i data zapisu) ani do dziennika (tylko numer wpisu). Kod, obraz kodu QR i lista do pobrania są dostępne wyłącznie przez żądania POST (hasło panelu, zalogowana sesja, zgodny `Origin`, JSON, odpowiedź `no-store`); panel bez hasła ich nie daje. Obraz QR generuje łącznik, bez usług zewnętrznych. Plik jest w każdej kopii zapasowej i zostaje po stanie początkowym. Sam kod nie daje kontroli nad sparowanym urządzeniem - działa tylko w trybie parowania (po resecie fabrycznym albo w oknie parowania), ale kto ma kod i fizyczny dostęp do urządzenia, może je zresetować i przejąć, tak samo jak z naklejką. Plik pobrany z panelu przechowuj jak naklejki z kodami.

### Lokalny odczyt DTSU

Po włączeniu [DTSU](../instrukcja/dtsu.md) łącznik odpytuje adapter przez HTTP na porcie 80 w zaufanej sieci lokalnej. Ten odczyt nie jest szyfrowany. Ustaw prywatny adres IPv4 adaptera i ścieżkę bez parametrów. Łącznik przed każdym odczytem wyklucza własne adresy hosta. Pomija serwery pośredniczące, ciasteczka i przekierowania. Limit odpowiedzi wynosi 64 KiB, a limit czasu 3 s. Adres i profil faz są w `config/dtsu.json` i kopii zapasowej.

### Dostęp do klimatyzatorów Midea

Do przekazania hasła konta lub pary token i klucz użyj panelu przez HTTPS. Połączenie HTTP przy autoryzacji jest dopuszczalne tylko na pętli zwrotnej. Przy logowaniu do aplikacji producenta łącznik sprawdza, czy wybrany klimatyzator należy do tego konta. Odczyty i polecenia wykonuje w LAN. Nie zapisuje loginu ani hasła do aplikacji.

Plik `config/midea.json` (prawa `0600`) zawiera adresy IP i identyfikatory urządzeń, a dla V3 także tokeny i klucze LAN. Kto ma te dane i dostęp do sieci, może sterować klimatyzatorem. „Zapomnij klimatyzator…” usuwa wpis z bieżącej konfiguracji. Stare [kopie zapasowe](../instrukcja/kopia-zapasowa.md) wciąż mogą go zawierać.

Wyszukiwanie z pustym polem IP wysyła zapytanie UDP do sieci lokalnej oraz na adresy zapisanych klimatyzatorów. Po wpisaniu adresu bramka pyta wyłącznie ten adres. Przed otwarciem połączenia TCP łącznik sprawdza, czy pod danym adresem zgłasza się zapamiętany klimatyzator. To pomaga po zmianie adresów przez DHCP. Odpowiedzi UDP można podrobić, dlatego używaj integracji w zaufanej sieci domowej.

## Czego bramka nie chroni

- Urządzeń w sieci lokalnej, które podsłuchują ruch do panelu, gdy HTTPS jest wyłączone (`M2S_WEB_TLS=off`) albo gdy ktoś klika ostrzeżenie o certyfikacie, nie sprawdzając odcisku (aktywny atak w sieci).
- Telefonu z zainstalowanym urzędem bramki przed tym, kto zdobędzie klucz urzędu ([niżej](#https-i-urząd-certyfikacji-bramki)).
- Przed użytkownikiem z hasłem panelu: może zniszczyć konfigurację (stan początkowy) albo cofnąć ją do starszej kopii. Kopia sprzed każdej takiej operacji trafia do `backups-update/`.
- Przed przejętym kontenerem `bridge`: ma te same możliwości co użytkownik panelu, w tym sterowanie urządzeniami i dostęp do danych sieci Matter i tożsamości SUPLA. Nie ma natomiast drogi do roota na hoście. Przy włączonej aktualizacji z panelu może zlecić instalację najnowszego oficjalnego wydania ([niżej](#aktualizacja-z-panelu)).
- Brokera MQTT, WebSocketu `matter-server`, REST border routera i usług Zigbee: słuchają na `127.0.0.1` bez hasła, więc korzystać z nich może każde konto na hoście ([wyżej](#konta-na-hoście), [Porty](jak-to-dziala.md#porty)). Nie wystawiaj ich do sieci i nie dawaj obcym kont na hoście. Adres REST i WWW border routera jest ustawiony w `docker-compose.yml` jawnie na `127.0.0.1` (zmienne `OT_REST_LISTEN_ADDR`, `OT_WEB_LISTEN_ADDR`), a nie tylko przez domyślne wartości obrazu; sam obraz `openthread/border-router:latest` nie jest przypięty do wersji (decyzja właściciela).
- Kontenerów `matter-server`, `otbr` i `ziggurat`: działają z uprawnieniami potrzebnymi do sieci i urządzeń (np. `NET_ADMIN`, `SYS_NICE`) i nie zostały ograniczone tak jak `bridge`, `supla` i `mqtt`. Kontenery pomocnicze dodatków Zigbee na obrazie łącznika (`zigbee-serial`, `zigbee-link`) działają jak łącznik: uid 1000, bez uprawnień jądra, `no-new-privileges`; port szeregowy otwierają dzięki grupie `dialout`.

## Pudełko Zigbee w sieci

### Pudełko z koordynatorem (`zigbee-ncp`)

Przy dodatkach `docker-compose.zigbee-ncp.yml` (Wi-Fi) i `docker-compose.zigbee-ncp-usb.yml` (kabel) siecią Zigbee zarządza stos na płytce, a łącznik rozmawia z nim protokołem M2S-ZNCP ([opis protokołu](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#protokół-m2s-zncp-wersja-1)). Inaczej niż przy pudełku z samym radiem **pudełko przechowuje klucz sieci Zigbee** (partycja `zb_nvs`) - kradzież pudełka daje klucz sieci, Wi-Fi z NVS i klucz certyfikatu. Kto ma sesję M2S-ZNCP, może: wysyłać dowolne polecenia do urządzeń, otwierać sieć, usuwać urządzenia, odczytać klucz sieci i klucze łącza (NET_INFO, KEYS_GET) i nadpisać sieć (FORM). Dlatego:

- przez Wi-Fi protokół idzie tylko przez TLS na porcie 6639 z tym samym certyfikatem pudełka co API HTTPS; łącznik łączy się sam (bez pośredniczącego kontenera), sprawdza przypięty odcisk **zanim** wyśle token w pierwszej linii, a pudełko bez poprawnego tokenu odpowiada `ERR` i zamyka połączenie,
- przejęcie tylko pudełka bez sieci (jak pudełka Thread): pudełka z siecią nie da się przejąć bez `unclaim yes` w konsoli, które kasuje sieć - obcy w sieci lokalnej nie przejmie pracującego koordynatora,
- obie strony nie ufają sobie bez reszty: każda ramka ma długość i CRC, każde pole sprawdzany zakres (parsery firmware z testami na złośliwych danych), zła ramka przez TLS kończy sesję, limity kolejek w pudełku (polecenia 12, nadania 16, bufor wysyłki 8 KB) i ograniczony rozmiar zdarzeń w łączniku,
- przez kabel (dodatek USB) granicą jest dostęp do portu szeregowego hosta: kontener `bridge` dostaje tylko to jedno urządzenie i grupę `dialout`; port szeregowy i tak pozwala wgrać dowolny firmware, więc tokenu tam nie ma,
- klucz sieci nie wychodzi przez API HTTPS (`/api/status` pokazuje kanał, PAN ID i liczniki), w konsoli `status` - bez klucza.

Ten sam token pozwala wgrać pudełku firmware (bez podpisu obrazów - dowolny), jak przy pudełku Thread.

### Wycofane pudełko z samym radiem (`zigbee-rcp`)

Przy dodatku `docker-compose.zigbee-box.yml` radio Zigbee jest pudełkiem w sieci Wi-Fi ([radio-firmware/README.md](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#pudełko-zigbee-rodzaj-zigbee-rcp)). Strumień radia (Spinel) to pełna władza nad radiem: kto go ma, może nadawać dowolne ramki i odbierać ruch sieci Zigbee (zaszyfrowany kluczem sieci, który jest na serwerze, nie w pudełku). Dlatego:

- strumień idzie tylko przez TLS z certyfikatem pudełka i tylko po podaniu tokenu przejęcia w pierwszej linii; zwykłe TCP na porcie 6638 pudełka kończy się na uzgodnieniu TLS, a próby bez tokenu dostają `ERR` i sekundę przerwy,
- kontener `zigbee-link` sprawdza odcisk certyfikatu przypięty przy przejęciu, **zanim** wyśle token - podszyte pudełko albo pośrednik z innym certyfikatem tokenu nie dostanie,
- `zigbee-link` czyta `config/radios.json` tylko do odczytu (uid 1000 jak łącznik, bez uprawnień jądra, system plików tylko do odczytu) i udostępnia strumień wyłącznie na `127.0.0.1:6638`; adres spoza pętli zwrotnej wymaga jawnego `M2S_RADIO_LINK_ANY_HOST=1`,
- pudełko obsługuje jednego klienta; po rozłączeniu resetuje radio, więc następny klient nie przejmuje stanu poprzedniego.

Ten sam token pozwala wgrać pudełku firmware (bez podpisu obrazów - dowolny), jak przy pudełku Thread. Pudełko nie przechowuje klucza sieci Zigbee, więc jego kradzież daje tylko Wi-Fi z NVS i klucz certyfikatu.

## Połączenia z internetem i firmware urządzeń

Łącznik, klient SUPLA i kontroler Matter używają HTTPS w poniższych sytuacjach. Automatyczne sprawdzanie aktualizacji można wyłączyć.

| Po co | Dokąd | Domyślnie | Wyłącznik |
| --- | --- | --- | --- |
| ustalenie serwera SUPLA Cloud | `iot.autodiscover.supla.org` otrzymuje e-mail i GUID bramki | gdy podasz e-mail i zostawisz pole serwera puste | wpisz nazwę serwera, zwłaszcza dla prywatnej instancji |
| dostęp do [klimatyzatora Midea V3](../instrukcja/midea.md) | serwery SmartHome lub NetHome Plus w domenach `appsmb.com`, `smartmidea.net` i `midea.com` | **wyłączone**, tylko przy łączeniu przez własne konto | wybierz „Token i klucz (lokalnie)” |
| informacja o nowym wydaniu bramki | `api.github.com` | raz na dobę | `update_check: false` |
| firmware urządzeń Matter | rejestr DCL organizacji CSA (pyta kontroler `matterjs-server`, nie łącznik) | raz na dobę i przy „Sprawdź” | `update_check: false` (codzienne sprawdzanie) |
| firmware urządzeń Zigbee | wybrane w panelu: serwery IKEA, Ledvance, Sonoff; `raw.githubusercontent.com` i `github.com` (indeksy zigpy-ota i Koenkk/zigbee-OTA oraz ich pliki) | **wyłączone** | przełącznik „Sprawdzaj aktualizacje urządzeń Zigbee” (`config/zigbee-updates.json`); codzienne sprawdzanie także `update_check: false` |

Do tego dochodzi ruch usług, którymi łącznik nie steruje (SUPLA Cloud z `supla-device`, kontroler Matter). Zgłoszenia diagnostyczne i podgląd dziennika na żywo ze strony `/dev` wysyła przeglądarka (do `matter2supla.zjawa.tech`), nie łącznik, i tylko po kliknięciu i potwierdzeniu.

**Pobieranie dla Zigbee.** Indeksy i pliki pobiera łącznik (nie `zigpy` - jego pobieranie nie ma limitów): tylko `https://`, także po przekierowaniu (najwyżej 5), bez ciasteczek, z nagłówkiem `User-Agent: matter2supla`, indeks do 8 MB i 20 000 pozycji (60 s), plik do 5 MB (180 s), bez danych o instalacji. Indeks i plik to dane z zewnątrz: indeks sprawdza schemat JSON w `zigpy`, plik - rozmiar i suma kontrolna z indeksu, potem parser nagłówka OTA `zigpy` (na danych już ograniczonych rozmiarem). Pobrane pliki leżą w `data/bridge/zigbee-ota/cache` (64 MB, 30 dni), poza kopią zapasową.

**Co chroni przed złym plikiem firmware** (i czego nie ma):

- Suma kontrolna z indeksu (Koenkk: SHA-512 i rozmiar, zigpy-ota: SHA3-256 i rozmiar, IKEA: SHA3-256 albo sumy bloków w kontenerze podpisanym przez IKEA, Ledvance: SHA-256 i rozmiar, Sonoff: tylko rozmiar) wiąże plik z indeksem. Indeks i plik pochodzą zwykle z tego samego miejsca, więc kto może zmienić jedno, może zmienić oba - suma chroni przed uszkodzeniem w drodze, nie przed złym autorem.
- Zgodność z urządzeniem: kod producenta i typ obrazu z zapytania urządzenia, zakres wersji sprzętu, nazwy producenta i modelu (jeśli indeks je podaje), wersja nowsza od zainstalowanej. `zigpy` porównuje wartości z indeksu; łącznik dodatkowo odrzuca plik, którego nagłówek różni się od indeksu albo od urządzenia, a `zigpy` pomija wersje, dla których źródła podają różne pliki.
- Ostatnia linia obrony jest w urządzeniu: część producentów podpisuje firmware i bootloader odrzuca obcy plik (np. IKEA, Philips Hue, układy Silicon Labs z włączonym bezpiecznym startem), wiele tańszych urządzeń sprawdza tylko sumę CRC. Zły plik o pasującym producencie i typie może takie urządzenie uszkodzić.
- Indeksy społeczności (Koenkk/zigbee-OTA, zigpy-ota) to pliki zebrane przez ludzi spoza firm-producentów i trzymane na GitHubie; panel oznacza je jako „społeczność”. Serwer producenta jest domyślnym i zalecanym źródłem.
- Plik wgrany w panelu („Plik…”, do 5 MB): łącznik sprawdza nagłówek, producenta, typ obrazu, wersję sprzętu, adres docelowy i wersję - nie autentyczność. Plik leży w `data/bridge/zigbee-ota/local` (0600) i znika po udanej aktualizacji.

Aktualizację zleca tylko zalogowany użytkownik panelu (panel bez hasła tylko podgląd), zawsze z potwierdzeniem; `zigpy` nie wysyła pliku urządzeniu bez tego zlecenia ([Aktualizacje](../instrukcja/aktualizacje.md#firmware-urządzeń-zigbee)).

## Kontenery i ich katalogi

- `mqtt`: konfiguracja w `mosquitto/` (katalog projektu, należy do roota, podłączona tylko do odczytu). Dawniej leżała w `config/mosquitto`, który może zmieniać łącznik - a wpis `plugin` albo `include_dir` w konfiguracji Mosquitto ładuje dowolny kod. `host/post-update.sh` usuwa stary katalog. Broker działa jako uid 1883, bez uprawnień jądra, z systemem plików tylko do odczytu.
- `supla`: podłączony jest cały `config/` (wpis w katalogu roota), nie `config/supla` - łącznik mógłby podmienić `config/supla` na dowiązanie do dowolnego katalogu hosta, a Docker podłączyłby go jako root. Kontener działa jako uid 1000 bez uprawnień jądra; kanały `Cmd` w konfiguracji pisanej przez łącznik dają wykonanie poleceń w tym kontenerze, czyli nic ponad to, co łącznik już ma.
- `bridge`: uid 1000, bez uprawnień jądra, `no-new-privileges`.
- Pliki `config/supla/conflict-report.json` i `config/supla/supla-status.json` zapisuje kontener `supla` (raport konfliktu kanałów i stan rejestracji). Łącznik czyta je jak dane z zewnątrz: najwyżej 64 KB, bez dowiązań, każde pole sprawdzane, listy kanałów liczone z surowego raportu, raporty starsze niż bieżąca konfiguracja pomijane. Na ich podstawie łącznik może sam tylko wycofać numer kanału, który serwer wcześniej przyjął, a teraz zgłasza jako brakujący - czyli odłączyć urządzenie od kanału, nic więcej. Sfałszowany raport mógłby tak odłączyć kanały, ale kontener `supla` ma i tak zapis w całym `config/` i połączenie z SUPLA w swoich rękach.
- Lista kanałów, które serwer SUPLA przyjął (`registered` w `channels.lock.json`), jest związana z serwerem i tożsamością urządzenia: `supla-device` dopisuje do obu plików skrót `identity` (pierwsze 8 bajtów SHA-256 z nazwy serwera i GUID). Zmiana e-maila lub serwera w panelu, nowa tożsamość albo raport z innym skrótem zerują tę listę, więc raport z innego serwera nie wycofa kanałów przyjętych gdzie indziej. Czasy w raportach z przyszłości (ponad 5 minut) są odrzucane.
- Usunąć kanał z SUPLA mogą: właściciel konta w SUPLA Cloud (każdy kanał bramki, gdy bramka zgłosiła flagi usuwania - domyślnie tak, a serwer pamięta je na zawsze) i użytkownik panelu z hasłem („Usuń z SUPLA…”, z potwierdzeniem; bez hasła panel jest tylko do podglądu). Historia usuniętego kanału przepada w SUPLA, a kopia zapasowa bramki jej nie zawiera.
- W repozytorium nie ma już plików w `config/` (wzór konfiguracji to `devices.example.yaml` w katalogu głównym), więc `git` uruchomiony przez roota przy aktualizacji niczego w `config/` nie zapisuje; `host/update.sh` na czas zmiany wersji odsuwa `config/` i wyłącza w `git` wszystko, co mogłoby uruchomić polecenie (`core.fsmonitor`, `core.hooksPath`, `core.sshCommand`, protokoły `ext` i `file`).

## Zlecenia z panelu do hosta (domyślnie wyłączone)

Odtwarzanie i stan początkowy z panelu działają przez jednostkę `m2s-maintenance.path`, która uruchamia `host/maintenance.sh` jako root. **Ta droga jest domyślnie wyłączona.** Włączenie:

```bash
echo 'M2S_HOST_MAINTENANCE=1' | sudo tee -a /opt/matter2supla/.env > /dev/null
sudo ./host/install-backup-timer.sh --refresh
```

Po imporcie możesz ponownie ograniczyć dostęp. Ustaw `M2S_HOST_MAINTENANCE=0` w `/opt/matter2supla/.env` i z katalogu projektu uruchom `sudo ./host/install-backup-timer.sh --refresh`.

Włącza tylko dokładnie `1` (odczyt jak w `docker compose`: cudzysłowy, spacje i komentarz po ` #` są dozwolone, liczy się ostatni wpis); każda inna wartość albo brak zmiennej to wyłączenie. Wyłączone: `host/install-backup-timer.sh` nie instaluje `m2s-maintenance.path` (i wyłącza ją, jeśli była), `host/maintenance.sh` odmawia pracy nawet uruchomiony ręcznie, a panel pokazuje polecenia do wykonania na hoście i sposób włączenia. W istniejących instalacjach `host/post-update.sh` wyłącza tę jednostkę przy aktualizacji, jeśli w `.env` nie ma `M2S_HOST_MAINTENANCE=1`, i wypisuje o tym komunikat. Codzienne i ręczne kopie działają zawsze; odtwarzanie i stan początkowy są dostępne z konsoli (`host/restore.sh`, `host/factory-reset.sh`).

Aktualizacja z panelu ma osobny wyłącznik i osobny opis - [wyżej](#aktualizacja-z-panelu).

### Import kopii bramki ESP z panelu

Trzecie zlecenie tej samej drogi (`action=esp_import`, ten sam wyłącznik `M2S_HOST_MAINTENANCE=1`, ta sama jednostka, blokada `logs/host.lock` i plik wyniku). Panel przyjmuje plik `.m2s` (najwyżej 256 kB) tylko od zalogowanego użytkownika z hasłem panelu, po sprawdzeniu `Origin` i typu treści, i zapisuje go w `config/esp-import-upload.m2s` (0600). Łącznik sprawdza plik tylko po to, żeby od razu pokazać podgląd i powody odrzucenia; zlecenie zawiera `action`, `with_wifi=0|1`, czas oraz opcjonalne `network_only=1`. Ten tryb wymaga `esp_import=2` w `config/host-units`. Panel sprawdza zgodność z podglądem, a host odrzuca łączenie z `with_wifi=1`. Nawet w tym trybie przesyłany plik zawiera wszystkie sekrety starej bramki.

Host niczego od łącznika nie przyjmuje na wiarę:

- plik czyta przez `host/lib-safe-io.py` (bez dowiązań, zwykły plik z jednym dowiązaniem, limit 256 kB) do katalogu roboczego roota i sprawdza sygnaturę; oryginał w `config/` usuwa przy każdym przebiegu `host/maintenance.sh` - także po błędzie, przy innym zleceniu, przy wyłączonych zleceniach i w `--finish`,
- całą kontrolę robi od nowa `host/import-esp.sh`: próba importu w kontenerze łącznika z obrazu (kod obrazu należy do roota, nie do łącznika), świeża instalacja (kanały w `config/devices.yaml` blokują zawsze, kontroler Matter musi działać i nie mieć urządzeń - z panelu bez `--force-empty-check`), dataset Thread jako liczba szesnastkowa, `MATTER_VENDOR_ID` i `MATTER_FABRIC_ID` w `.env` tylko jako liczby,
- przed zmianami robi pełną kopię stanu, a przy błędzie przywraca stan sprzed importu.

**Dlaczego `--yes`.** Skrypt z konsoli pyta tylko o jedno: czy bramka ESP jest wyłączona na stałe. Host i tak nie umie tego sprawdzić, więc z panelu to pytanie zastępuje obowiązkowe pole wyboru (bez niego łącznik nie zapisze zlecenia) i okno potwierdzenia. Przejęty łącznik mógłby oczywiście to pole pominąć - ale niczego więcej `--yes` nie wyłącza.

**Co może przejęty łącznik (albo ktoś z hasłem panelu) przy włączonych zleceniach:** na świeżej instalacji (bez kanałów i bez urządzeń) podstawić tożsamość SUPLA, kontroler Matter i sieć Thread z dowolnej poprawnej kopii `.m2s`. To mniej niż odtworzenie wysłanej kopii zapasowej, które ta sama droga już dopuszcza; jedyna nowa rzecz to dataset Thread ustawiany radiu (sprawdzany jako liczba szesnastkowa, `ot-ctl dataset set active`) - odtworzenie wysłanej kopii też przyjmuje dataset z archiwum. Na instalacji z kanałami albo sparowanymi urządzeniami import odmawia.

Jednostki systemd bramki działają z `UMask=0077`, `NoNewPrivileges=yes` i `PrivateTmp=yes`. `ProtectHome` nie jest włączone, bo polecenie `docker` korzysta z `/root/.docker`. Usługi uruchamiane przez jednostki `.path` nie mają limitu startów (`StartLimitIntervalSec=0`), więc seria zleceń nie wyłączy jednostki `.path` na stałe.

## Automatyczna aktualizacja i restart łącznika

Jednostka `m2s-auto-update.timer` uruchamia miesięczną aktualizację na hoście. Host sam ustala najnowsze oficjalne wydanie. Do instalacji dochodzi tylko z wydania na nowsze wydanie i po udanej kopii stanu. Panel pozwala zmieniać ustawienie harmonogramu. Tryb ręcznego zlecania z panelu ma własny wyłącznik `M2S_PANEL_UPDATE`. Ustawienie `M2S_AUTO_UPDATE=0` w pliku `.env` hosta ma pierwszeństwo przed ustawieniem z panelu. [Automatyczna aktualizacja bramki](../instrukcja/aktualizacje.md#automatyczna-aktualizacja-bramki).

Miesięczna aktualizacja i wtorkowy restart łącznika współdzielą blokadę `logs/host.lock` z pozostałymi operacjami hosta. Gdy blokada jest zajęta, pomijają dane uruchomienie. [Cotygodniowy restart łącznika](../instrukcja/aktualizacje.md#cotygodniowy-restart-łącznika).

## Aktualizacja z panelu

Przycisk „Aktualizuj” ([Aktualizacje](../instrukcja/aktualizacje.md#aktualizacja-z-panelu)) to druga ścieżka od panelu do roota: łącznik zapisuje `config/update-request`, jednostka `m2s-update.path` uruchamia `host/panel-update.sh`, a ten `host/update.sh`. **Domyślnie wyłączona** (`M2S_PANEL_UPDATE=1` w `.env`, potem `sudo ./host/install-backup-timer.sh --refresh`); aktualizacja istniejącej instalacji jej nie włącza, kreator nowej instalacji ją proponuje.

**Osobny wyłącznik, nie `M2S_HOST_MAINTENANCE`.** Odtworzenie przyjmuje archiwum (także wysłane z przeglądarki), a stan początkowy kasuje konfigurację - to drogi o dużej sile, które łączą się z treścią kontrolowaną przez panel. Aktualizacja z panelu nie przyjmuje żadnej treści: zlecenie zawiera tylko numer wersji. Kto chce przycisku aktualizacji, nie musi więc włączać odtwarzania - i odwrotnie.

**Co może przejęty łącznik (albo ktoś z hasłem panelu) przy włączonej aktualizacji:**

- zlecić instalację **najnowszego wydania z oficjalnego repozytorium** - tego samego, które właściciel zainstalowałby poleceniem `sudo ./host/update.sh`; najwyżej raz na 15 minut (liczone przez hosta) i tylko, gdy jest nowsze od zainstalowanego,
- przez to spowodować przerwę w działaniu bramki na ok. minutę (kopia, restart usług) i aktualizację wcześniej, niż chciał właściciel.

**Czego nie może:**

- wskazać innej wersji, gałęzi, commita, adresu repozytorium, pliku ani opcji `update.sh` - host przyjmuje wyłącznie klucze `action=update`, `target=X.Y.Z`, `requested=<czas>` (wartości z listy znaków, powtórzony albo nieznany klucz - odrzucenie), sam odczytuje najnowsze wydanie z `api.github.com` i aktualizuje tylko, gdy to jest właśnie `target`,
- cofnąć bramki do starszej wersji ani zainstalować ponownie tej samej (`--expect` dopuszcza wyłącznie wersję nowszą od zainstalowanej; zainstalowaną odczytuje z obrazu działającego kontenera),
- pominąć kopii stanu (`--without-backup` nie łączy się z `--expect`) ani wycofania przy błędzie,
- przenieść instalacji `edge`/`dev` na wydanie (zainstalowana wersja musi być wydaniem),
- podłożyć hostowi pliku do odczytu albo zapisu: zlecenie, stan i dziennik idą przez `host/lib-safe-io.py` jak przy innych zleceniach, a prawdziwy stan i historia są w `logs/` (tylko root) - plik stanu w `config/` host tylko zapisuje,
- zablokować aktualizacji na stałe: zlecenie jest zdejmowane przy każdym uruchomieniu, a jednostka `.path` nie ma limitu startów.

**Skąd pochodzą pliki.** W repozytorium git tagi są pobierane z adresu wpisanego w skrypt (`https://github.com/enclude/matter2supla-linux-device.git`), nie z `origin` w `.git/config`; po przejściu na tag `update.sh` sprawdza, że `HEAD` to dokładnie commit tagu. Bez `.git` - archiwum tagu z tego samego repozytorium. Obrazy: `ghcr.io/enclude/matter2supla-*:X.Y.Z`. Wszystko po HTTPS. Nowe pliki przechodzą kontrolę układu katalogu (kontrolą z nowej wersji) przed startem usług. **Bramka nie sprawdza podpisów** - ufa kontu `enclude` na GitHubie tak samo jak przy aktualizacji z konsoli; kto przejmie to konto albo repozytorium, może wydać złośliwą wersję, a przycisk tylko przyspiesza jej instalację.

**Blokada.** Aktualizacja (z panelu i z konsoli), kopia zapasowa, odtworzenie i stan początkowy biorą wspólną blokadę `logs/host.lock` (`flock`; skrypty wywołane przez skrypt, który ją ma, dziedziczą ją). Zlecenie z panelu w trakcie innej pracy jest odrzucane bez zużycia limitu prób; kopia z harmonogramu czeka do 30 minut.

**Skrypt podmienia sam siebie.** `host/panel-update.sh` najpierw kopiuje siebie i pomocnika wymiany plików do katalogu roboczego roota (`.m2s-panel-update.*`) i działa z tej kopii; `host/update.sh` ma całą logikę w funkcjach wczytanych przed zmianą plików. `host/post-update.sh` z nowej wersji odświeża jednostki systemd w trakcie działania `m2s-update.service` (bez jej zatrzymywania). Zatrzymanie jednostki (`KillMode=mixed`) wysyła sygnał tylko skryptowi, który przekazuje go `update.sh` - ten wycofuje zmiany.

## HTTPS i urząd certyfikacji bramki

Domyślnie łącznik tworzy własny urząd certyfikacji (CA) i nim wystawia certyfikat panelu ([Panel WWW, HTTPS](../instrukcja/panel.md#https)). Instalacja urzędu w telefonie albo komputerze to decyzja o zaufaniu, więc uczciwie:

- **Kto ma klucz urzędu, może wystawić certyfikat, któremu zaufa każde urządzenie z zainstalowanym urzędem.** Klucz leży w `data/bridge/tls/ca.key` (0600, uid 1000), czyli w katalogu łącznika, który nie jest zaufany (patrz [granice zaufania](#granice-zaufania)), i trafia do każdej kopii zapasowej. Zdobywa go więc: przejęty kontener `bridge`, ktoś z kopią zapasową, ktoś z rootem na hoście.
- **Ograniczenia nazw (Name Constraints, rozszerzenie krytyczne).** Urząd może podpisywać tylko: `localhost`, nazwy w `*.local`, `*.home.arpa`, `*.internal`, `*.lan`, nazwę hosta i nazwy z `M2S_WEB_HOSTS` z chwili utworzenia urzędu oraz adresy z sieci prywatnych (`10/8`, `172.16/12`, `192.168/16`, `127/8`, `169.254/16`, `100.64/10`, `fc00::/7`, `fe80::/10`, `::1`). Do tego `pathlen 0` (bez urzędów pośrednich) i przeznaczenie tylko do uwierzytelniania serwerów. Przy przeglądarce, która ograniczenia stosuje, klucz urzędu nie pozwala podszyć się pod bank czy pocztę - ale nadal pozwala podszyć się pod inne urządzenia z adresami prywatnymi w sieci (np. panel routera po HTTPS) i pod nazwy `.local`.
- **Kto stosuje ograniczenia urzędu dodanego przez użytkownika** (według kodu Chromium `main` z 2026-12-17, bez testu na urządzeniach): Chrome na Linuksie (NSS), Windows i macOS dodaje zaufane lokalnie urzędy z `WithEnforceAnchorConstraints()` - **stosuje**. Chrome na Androidzie wczytuje urzędy dodane przez użytkownika przez `TrustStoreInMemory::AddTrustAnchor`, czyli `CertificateTrust::ForTrustAnchor()` bez tej opcji, a weryfikator BoringSSL sprawdza ograniczenia kotwicy tylko z nią - **nie stosuje** ([`trust_store_android.cc`](https://chromium.googlesource.com/chromium/src/+/main/net/cert/internal/trust_store_android.cc), [`trust_store_nss.cc`](https://chromium.googlesource.com/chromium/src/+/main/net/cert/internal/trust_store_nss.cc), [`verify_certificate_chain.cc`](https://boringssl.googlesource.com/boringssl/+/main/pki/verify_certificate_chain.cc)). Firefox i iOS - niesprawdzone. OpenSSL (łącznik, `curl`) stosuje - sprawdzone testem (`bridge/tests/test_tls.py`: certyfikat dla obcej nazwy podpisany kluczem urzędu jest odrzucany).
- **Wniosek dla telefonu z Androidem:** zainstalowany urząd bramki daje temu, kto zdobędzie jego klucz, możliwość podszycia się w Chrome pod dowolną stronę. Na szczęście do parowania urząd nie jest potrzebny: **Web Bluetooth działa na stronie z klikniętym ostrzeżeniem** (sprawdzone 2026-12-17, Chrome 159 na Androidzie). Zalecana kolejność: (1) kliknięcie ostrzeżenia, bez instalowania urzędu - przy pierwszym wejściu z porównaniem odcisku urzędu z logiem łącznika (`docker compose logs bridge | grep odcisk`), bo bez tego nie odróżnisz panelu od strony podstawionej w sieci; (2) opcjonalnie urząd bramki - tylko gdy ostrzeżenie przeszkadza, ze świadomością powyższego ryzyka (można go zainstalować na czas parowania i usunąć po nim); (3) opcjonalnie własny certyfikat publiczny dla nazwy w swojej domenie (Let's Encrypt DNS-01, [przykład](../instrukcja/panel.md#przykład-certyfikat-lets-encrypt-dla-nazwy-w-swojej-domenie)) - bez ostrzeżenia i bez urzędu w telefonie, ale wymaga domeny.
- Certyfikat serwera jest ważny 90 dni (przeglądarki odrzucają dłuższe niż 398 dni) i odnawia się sam; urząd jest ważny 10 lat. Uszkodzony urząd łącznik odkłada (`ca.key.broken-<czas>`) i tworzy nowy - wtedy telefony trzeba skonfigurować ponownie.
- Certyfikat urzędu (sam certyfikat, bez klucza) można pobrać bez logowania - to dane publiczne, a telefon ma go zainstalować, zanim ktokolwiek wpisze hasło na stronie z ostrzeżeniem.
- Własny certyfikat z `M2S_WEB_TLS_CERT` / `M2S_WEB_TLS_KEY`: klucz leży w `config/`, katalogu łącznika - przejęty łącznik może go odczytać, tak samo jak klucz urzędu. Certyfikat publiczny dla jednej nazwy daje jednak tylko podszycie się pod tę nazwę.
