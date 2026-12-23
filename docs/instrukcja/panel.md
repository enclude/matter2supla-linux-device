# Panel WWW

Panel jest częścią łącznika (`bridge`). Służy do wpisania konta SUPLA, parowania urządzeń, sterowania i podglądu kanałów, pobierania diagnostyki i kopii zapasowych. Odświeża się sam co 2 sekundy.

**Stan sprawdzenia.** Na Raspberry Pi 4B po wdrożeniu `cd993b2` (2026-12-19) potwierdzono działanie usług, rejestrację 17 kanałów SUPLA bez konfliktu, odpowiedź HTTPS i odczyt stanu po zalogowaniu. W wydaniu 0.8.4 na Proxmox LXC sprawdzono po zalogowaniu wyszukiwanie urządzeń bez kanału, listy świateł przy tworzeniu grup, formularz Zigbee i tabele radia. Użyto Chromium przy szerokości 1440 px oraz emulacji telefonu przy 412 px. Nie sprawdzano fizycznego telefonu ani rozszerzenia do eksportu Markdown. We wcześniejszym układzie na RPi sprawdzono też zapis konta, parowanie kodem i zdjęciem QR, sterowanie oraz kopie.

![Panel Matter2Supla - widok całości](../img/panel.png)

Zrzuty pokazują układ panelu z wersji 0.9.1 na [przykładowych danych](../dla-rozwijajacych/dokumentacja.md#zrzuty-panelu). W starszych wydaniach nazwy i położenie zakładek mogą się różnić.

## Kopiowanie do Markdown

Gdy zaznaczysz tekst do skopiowania, panel wstrzymuje automatyczne odświeżanie widoku. Kliknij lub dotknij pustego miejsca, aby usunąć zaznaczenie i zobaczyć bieżące dane. Bramka nadal obsługuje urządzenia.

Przy użyciu rozszerzenia **.MD This Page** rozwiń grupę. Dopisek „w grupie” wskazuje zapisanych członków także wtedy, gdy konwerter pomija pola wyboru. Po zmianie składu zapisz go przed eksportem. Przy pilocie rozwiń **Zapisane akcje w tabeli** i zamknij formularz przypisań. Tabela zawiera tylko zapisane gesty, kanały i akcje.

Przed skopiowaniem strony do Markdown rozwiń szczegóły interesującego Cię urządzenia. Panel pokazuje parametry i wartości w tabelach. Wtyczka przeglądarki może pominąć zamknięte sekcje, wykresy i pola formularza. Przed udostępnieniem tekstu sprawdź, czy nie zawiera kodów parowania, danych konta, adresów lub nazw prywatnych. Do zgłaszania problemów możesz też użyć zanonimizowanego raportu z diagnostyki `/dev`.

## Zakładki

Na szerokim ekranie zakładki znajdziesz po lewej. Na telefonie na górze znajdziesz „Kanały”, „Grupy” i „Akcje”. Pozostałe zakładki otworzysz przez „Menu”. Aby sparować sprzęt, w „Kanałach” wybierz „Dodaj urządzenie”.

![Rozwinięte menu telefonu z dostępem do Urządzeń, Sieci i Ustawień](../img/panel-menu.png){ width="390" }

| Zakładka | Co możesz zrobić |
| --- | --- |
| **Kanały** | [Steruj urządzeniami](kanaly.md), filtruj listę i twórz kanały wirtualne. Kliknij nazwę lub „Szczegóły”, żeby sprawdzić dane techniczne. |
| **Grupy** | [Połącz światła](kanaly.md#grupy-świateł) i zmieniaj skład grup. |
| **Automatyzacje** (na telefonie **Akcje**) | Skonfiguruj [piloty i reguły](akcje-lokalne.md) oraz [powiadomienia](powiadomienia.md). Sprawdź ostatnie zdarzenia. |
| **Energia** | Sprawdź [moc i zużycie energii](energia.md) dla wybranego okresu. |
| **Midea** | Wyszukaj klimatyzator, ustaw tryb, temperaturę i prędkość wentylatora obsługiwaną przez dany model lub dodaj kanały SUPLA. Zakładka pojawia się po włączeniu integracji w „Ustawienia” → „System”. [Instrukcja Midea](midea.md). |
| **Urządzenia** | Dodaj [urządzenie Matter](#parowanie-urządzenia) lub [Zigbee](zigbee.md), przejrzyj urządzenia i zapisane kody. |
| **Sieć** | Wybierz „Radia” i skonfiguruj [radio sieciowe](../pierwsze-kroki/pudelko-radiowe.md). W „Zigbee” utwórz lub przejmij sieć i sprawdź zakłócenia. Otwórz [mapę sieci](mapa-sieci.md), żeby sprawdzić jakość łączy. |
| **Ustawienia** | W widoku „System” skonfiguruj konto SUPLA i integracje, wykonaj kopię lub przenieś bramkę z ESP. Osobne widoki to „Aktualizacje” i „Logi”. [System](#ustawienia-system), [Aktualizacje](aktualizacje.md), [Logi](#logi). |

Zakładka „Energia” znika z menu, gdy bramka nie ma kanałów liczników. Odłączony licznik, którego kanał i historia zostały zachowane, nadal jest uwzględniany.

Lista „Radia” ukrywa pudełko po ponad 15 minutach bez kontaktu. Przypisanie pudełka pozostaje zapisane. Nagłówek i wykrzyknik przy zakładce ostrzegają o utracie kontaktu tylko z radiem wybranym do Thread lub Zigbee. Inne ostrzeżenia, np. o zmianie certyfikatu, obejmują też zapasowe radia.

Przy pierwszym uruchomieniu bez konta SUPLA panel pokazuje formularz konta. Po skonfigurowaniu konta otwiera „Kanały”. Adres z nazwą zakładki (np. `#grupy`) prowadzi od razu do wybranego widoku. Panel dostosowuje jasny lub ciemny motyw do ustawień systemu.

## Dostęp

### Domyślnie: tylko lokalnie

Panel nasłuchuje na `127.0.0.1:8099`. Bez hasła działa tylko do podglądu - u góry pokazuje baner, w którym ustawia się pierwsze hasło (tylko wprost z tego urządzenia, także przez tunel SSH niżej; przez pośrednika na tym samym hoście - nie). Banera nie ma przy dostępie z LAN: tam hasło zawsze pochodzi z `.env` (bez niego łącznik nie wystartuje), więc instalacja z LAN nie zostaje w trybie podglądu bez możliwości ustawienia hasła. Po ustawieniu hasła panel wymaga logowania. Hasło z `.env` (`M2S_WEB_PASSWORD`) ma pierwszeństwo ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#panel-www)). Z innego komputera otwórz panel przez tunel SSH:

```bash
ssh -L 8099:127.0.0.1:8099 <użytkownik>@<adres-rpi>
```

i wejdź na `http://localhost:8099`.

### Z sieci LAN - z hasłem

Potrzebne m.in. po to, żeby zrobić zdjęcie kodu QR telefonem. `host/install.sh --lan` robi te kroki sam (wylosowane hasło w `.env`, adres hosta w `web.host`).

1. W `.env` ustaw hasło:

   ```bash
   M2S_WEB_PASSWORD=<hasło>
   ```

2. W `config/devices.yaml` ustaw adres, na którym panel ma nasłuchiwać (adres hosta w LAN):

   ```yaml
   web:
     enabled: true
     host: <adres-rpi>
     port: 8099
   ```

3. Uruchom łącznik ponownie:

   ```bash
   docker compose up -d --force-recreate bridge
   ```

Panel będzie pod `https://<adres-rpi>:8099` (ostrzeżenie o certyfikacie znika po instalacji urzędu bramki - [HTTPS](#https)). Jeśli `web.host` jest inny niż `127.0.0.1`, a hasła nie ma, łącznik **nie wystartuje** (komunikat w `docker compose logs bridge`).

Panel odpowiada pod adresem IP, `localhost`, adresem z `web.host` i nazwą maszyny (także `<nazwa>.local`). Inną nazwę, np. z lokalnego DNS, dopisz w `.env` jako `M2S_WEB_HOSTS=bramka.dom.lan` (lista po przecinku) - bez tego panel odpowie błędem 421 ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#panel-www)). Pobieranie kopii, odtwarzanie i stan początkowy działają tylko wtedy, gdy hasło jest ustawione, także przy dostępie lokalnym.

Panel działa po HTTPS (niżej); stary adres `http://<adres-rpi>:8099` przekierowuje na `https://<adres-rpi>:8099`. Nie wystawiaj portu 8099 do Internetu.

Plik `config/devices.yaml` jest także zapisywany przez łącznik (przy dopisywaniu kanałów), a ręcznie dodane komentarze nie przetrwają. Żeby zmiana nie została nadpisana, edytuj go przy zatrzymanym łączniku (`docker compose stop bridge`).

### HTTPS

Od wersji z grudnia 2026 panel domyślnie działa po HTTPS na tym samym porcie 8099. Powody: hasło panelu i kody parowania nie idą już przez sieć otwartym tekstem, a przeglądarka udostępnia Bluetooth telefonu ([parowanie przez telefon](../pierwsze-kroki/parowanie.md#bluetooth-telefonu-zamiast-serwera)) tylko na stronach bezpiecznych.

Jak to działa:

- Na jednym porcie łącznik rozpoznaje po pierwszym bajcie połączenia, czy przeglądarka zaczyna HTTPS, czy zwykły HTTP. Zwykły HTTP **z sieci** dostaje przekierowanie (307) na `https://` pod tym samym adresem, więc stare zakładki działają. Zwykły HTTP **z tego urządzenia** (`127.0.0.1`, tunel SSH, skrypty na hoście, pośrednik na tym samym hoście) działa jak dawniej - ten ruch nie wychodzi do sieci.
- Ciasteczko sesji ustawione po HTTPS ma flagę `Secure` (przeglądarka nie wyśle go otwartym tekstem).
- `M2S_WEB_TLS=off` w `.env` wyłącza HTTPS - panel działa wtedy tylko po HTTP, jak przed zmianą. Zmiana wymaga `docker compose up -d bridge`.
- Istniejące instalacje po aktualizacji też dostają HTTPS (domyślnie `on`): przy pierwszym wejściu z sieci przeglądarka pokaże ostrzeżenie o certyfikacie, dopóki nie zainstalujesz urzędu bramki albo nie podasz własnego certyfikatu (niżej). Kto tego nie chce, ustawia `M2S_WEB_TLS=off`.
- Do parowania przez Bluetooth telefonu **wystarczy kliknąć ostrzeżenie** (sprawdzone 2026-12-17 w Chrome 159 na Androidzie, bez instalowania urzędu); urząd bramki i własny certyfikat są opcjonalne i usuwają samo ostrzeżenie. Zalecenia: [Bezpieczeństwo](../informacje/bezpieczenstwo.md#https-i-urząd-certyfikacji-bramki).

Skąd certyfikat, w kolejności:

1. **Własny certyfikat** - ścieżki w `.env`, widziane z kontenera (katalog `config/` hosta to `/config`):

    ```bash
    M2S_WEB_TLS_CERT=/config/certs/fullchain.pem
    M2S_WEB_TLS_KEY=/config/certs/privkey.pem
    ```

    Łącznik co godzinę sprawdza datę zmiany plików i wczytuje nowe bez restartu. Jeśli przy uruchomieniu zabraknie pliku albo klucz będzie nieprawidłowy, panel działa po HTTP. Komunikat zobaczysz na stronie „Diagnostyka” w sekcji „HTTPS i certyfikat” oraz w `docker compose logs bridge`.

2. **Domyślnie: urząd certyfikacji bramki.** Przy pierwszym starcie łącznik tworzy własny urząd (CA, ECDSA P-256, ważny 10 lat) w `data/bridge/tls/` (klucz `ca.key` z prawami 0600, w kopii zapasowej razem z resztą sekretów) i wystawia nim certyfikat panelu ważny 90 dni dla: wszystkich adresów prywatnych hosta (IPv4 i IPv6 ULA, bez interfejsów Thread i Dockera), `localhost`, `127.0.0.1`, `::1`, nazwy maszyny, `<nazwa>.local` i nazw z `M2S_WEB_HOSTS`. Certyfikat odnawia się sam na 30 dni przed końcem ważności i gdy host dostanie nowy adres lub nazwę (sprawdzanie co godzinę, bez restartu). Gdy zegar systemu nie jest jeszcze ustawiony (Raspberry Pi bez zegara z baterią, przed synchronizacją czasu), łącznik czeka z wystawieniem certyfikatu.

#### Certyfikat urzędu w telefonie i komputerze

Na dole zakładki „Ustawienia” → „System” kliknij „certyfikat HTTPS” albo otwórz `/dev#tls-section` pod adresem panelu. Gdy panel używa urzędu bramki, sekcja „HTTPS i certyfikat” pokazuje przyciski „Pobierz certyfikat urzędu (.crt)” (DER) i „Ten sam w formacie PEM” oraz odcisk SHA-256 urzędu. Ten sam odcisk łącznik zapisuje przy starcie w dzienniku. Odczytaj go na hoście.

![Sekcja „HTTPS i certyfikat” na stronie „Diagnostyka”](../img/panel-certyfikat.png)

```bash
docker compose logs bridge | grep odcisk
```

Porównaj oba, zanim zainstalujesz plik (zwłaszcza gdy pobierasz go na stronie z ostrzeżeniem - podstawiony plik miałby inny odcisk). Certyfikat urzędu można też pobrać przed zalogowaniem: odnośnik jest na stronie logowania.

- **Android (Chrome):** Ustawienia → Bezpieczeństwo i prywatność → Więcej ustawień zabezpieczeń → Szyfrowanie i dane logowania → Zainstaluj certyfikat → Certyfikat CA (nazwy menu zależą od producenta; wyszukaj w ustawieniach „certyfikat CA”) → potwierdź → wskaż pobrany plik `.crt`. Zamknij Chrome i otwórz panel ponownie. Usunięcie: Zaufane dane logowania → Użytkownik. **Chrome na Androidzie nie stosuje ograniczeń nazw tego urzędu** ([Bezpieczeństwo](../informacje/bezpieczenstwo.md#https-i-urząd-certyfikacji-bramki)) - zainstaluj go tylko na czas parowania albo użyj własnego certyfikatu.
- **Windows (Chrome, Edge):** otwórz plik `.crt` → Zainstaluj certyfikat → Bieżący użytkownik → Umieść wszystkie certyfikaty w następującym magazynie → Zaufane główne urzędy certyfikacji.
- **macOS:** otwórz plik `.crt` (Pęk kluczy, „login”), otwórz certyfikat → Zaufaj → „Zawsze ufaj”.
- **Linux (Chrome):** `chrome://certificate-manager` → certyfikaty lokalne → zaimportuj plik jako zaufany urząd.
- **Firefox (każdy system):** Ustawienia → Prywatność i bezpieczeństwo → Certyfikaty → Wyświetl certyfikaty → Organy certyfikacji → Importuj → zaznacz zaufanie przy identyfikacji witryn.
- **iPhone, iPad (dla kompletności):** otwórz odnośnik w Safari → pozwól pobrać profil → Ustawienia → Pobrano profil → Zainstaluj; potem Ustawienia → Ogólne → To urządzenie → Ustawienia zaufania certyfikatów → włącz pełne zaufanie. iOS nie ma Web Bluetooth, więc daje to tylko panel bez ostrzeżeń.

Nazwy menu pochodzą z dokumentacji systemów i mogą się różnić między wersjami; na prawdziwym telefonie tej instrukcji nie sprawdzano.

Gdy zmienisz nazwę hosta po utworzeniu urzędu, nowa nazwa może być poza jego ograniczeniami - panel pokaże ją jako „poza ograniczeniami urzędu”. Wtedy albo wejdź przez adres IP, albo utwórz nowy urząd: zatrzymaj łącznik, usuń `data/bridge/tls/` (jako root) i uruchom go ponownie - stary urząd trzeba wtedy usunąć z telefonów i zainstalować nowy.

#### Przykład: certyfikat Let's Encrypt dla nazwy w swojej domenie

Telefon nie potrzebuje wtedy żadnego urzędu, a ostrzeżeń nie ma. Wymaga domeny z DNS obsługiwanym przez klienta ACME (wyzwanie DNS-01 - bramka nie musi być widoczna z Internetu). Przykład z dowolnym klientem ACME obsługującym DNS-01 (np. `acme.sh`, `lego`, `certbot` z wtyczką DNS); bramka nie zawiera klienta ACME.

1. W DNS domeny dodaj rekord `A` dla nazwy, np. `bramka.<twoja-domena>`, wskazujący **adres bramki w LAN** (np. `<adres-rpi>`). Uwaga: część routerów blokuje odpowiedzi DNS z adresami prywatnymi (ochrona przed DNS rebinding) - wtedy dodaj nazwę w lokalnym DNS routera.
2. Na hoście wystaw certyfikat klientem ACME przez DNS-01 (token API dostawcy DNS według dokumentacji klienta), np. dla `acme.sh`:

    ```bash
    acme.sh --issue --dns <wtyczka-dostawcy> -d bramka.<twoja-domena> --keylength ec-256
    ```

3. Skopiuj pliki do `config/certs/` tak, żeby łącznik (uid 1000) mógł je czytać, i ustaw kopiowanie po każdym odnowieniu (np. `--install-cert` w `acme.sh`):

    ```bash
    sudo install -d -o 1000 -g 1000 -m 700 /opt/matter2supla/config/certs
    acme.sh --install-cert -d bramka.<twoja-domena> --ecc \
      --fullchain-file /opt/matter2supla/config/certs/fullchain.pem \
      --key-file /opt/matter2supla/config/certs/privkey.pem \
      --reloadcmd "chown 1000:1000 /opt/matter2supla/config/certs/*.pem; chmod 600 /opt/matter2supla/config/certs/privkey.pem"
    ```

4. W `.env`: `M2S_WEB_TLS_CERT=/config/certs/fullchain.pem`, `M2S_WEB_TLS_KEY=/config/certs/privkey.pem`, `M2S_WEB_HOSTS=bramka.<twoja-domena>`; potem `docker compose up -d bridge`.
5. Panel otwieraj pod `https://bramka.<twoja-domena>:8099`. Odnowione pliki łącznik wczyta sam (do godziny).

Ten przykład nie był uruchamiany; `<twoja-domena>` i `<wtyczka-dostawcy>` to miejsca do uzupełnienia.

### Logowanie

![Formularz logowania](../img/panel-logowanie.png)

- Formularz z samym hasłem; sesja trzymana w ciasteczku przez 180 dni i przedłużana przy każdym wejściu do panelu. Restart łącznika ani hosta nie wylogowuje: sesje są zapisane w `config/web-sessions.json` (same skróty, bez tokenów). Zmiana hasła panelu unieważnia wszystkie sesje. Sprawdzone na Raspberry Pi: po restarcie łącznika zalogowana przeglądarka nie musi podawać hasła ponownie. Przycisk „Wyloguj” jest w nagłówku.
- Dla skryptów działa też nagłówek HTTP Basic (nazwa użytkownika dowolna):

  ```bash
  curl -u m2s:<hasło> --cacert matter2supla-ca.pem https://<adres-rpi>:8099/api/state
  ```

  Na samym hoście certyfikat urzędu leży w `data/bridge/tls/ca.crt` (format PEM), więc nie trzeba go pobierać: `--cacert /opt/matter2supla/data/bridge/tls/ca.crt` (katalog `tls/` czyta tylko root i uid 1000 - w razie potrzeby `sudo curl`; z własnym certyfikatem `--cacert` jest zbędne). `-k` zamiast `--cacert` też działa, ale nie sprawdza, z kim się łączysz. Zwykły HTTP (`curl -u m2s:<hasło> http://127.0.0.1:8099/api/state`) działa tylko wtedy, gdy panel nasłuchuje na pętli zwrotnej (instalacja bez `--lan`, `web.host: 127.0.0.1`). Przy `--lan` panel nasłuchuje tylko na adresie z `web.host`: pod `127.0.0.1` nic nie odpowiada, a zwykły HTTP na adres LAN hosta dostaje przekierowanie 307 na `https://` (wyjątek dla HTTP dotyczy wyłącznie pętli zwrotnej, nie innych adresów tego hosta).

- Nieudane próby logowania (formularz i nagłówek Basic) są ograniczone: po 5 nieudanych próbach z jednego adresu (dla IPv6: z sieci /64) logowanie z niego jest wstrzymane na 30 s, a każda kolejna nieudana próba podwaja czas (najwyżej godzina). Próba liczy się, zanim panel przeczyta hasło. Ponad 50 nieudanych prób w 10 minut z dowolnych adresów nie blokuje logowania, tylko je spowalnia: próby idą po jednej, co 2 sekundy. Zalogowane już przeglądarki działają dalej, a restart łącznika zeruje liczniki. Liczy się adres połączenia, nie nagłówek `X-Forwarded-For` - za odwrotnym pośrednikiem wszystkie próby mają jego adres.
- Panel można wyłączyć: `web.enabled: false`.

## Nagłówek i komunikaty

Znaczniki „MQTT” i „Matter · wersja” pokazują połączenie łącznika z brokerem i kontrolerem. Żółty komunikat u góry informuje o problemie z konfiguracją SUPLA (np. brak konta albo konflikt kanałów).

W stopce widać wersję łącznika - nazwa z wersją jest odnośnikiem do repozytorium na GitHubie, a skrót rewizji w nawiasie do konkretnego commita. Gdy na GitHubie jest nowsze wydanie, u góry pojawia się komunikat „Dostępna wersja X” z odnośnikiem do opisu wydania. Przycisk „Aktualizuj…” w komunikacie i w zakładce „Ustawienia” → „Aktualizacje” wymaga zalogowania, potwierdzenia i ustawienia `M2S_PANEL_UPDATE=1` na hoście. Ręczną aktualizację możesz też uruchomić poleceniem `sudo ./host/update.sh`. [Aktualizacja z panelu](aktualizacje.md#aktualizacja-z-panelu).

W „Ustawienia” → „Aktualizacje” → „Wersja bramki” znajdziesz przełącznik „Automatycznie aktualizuj bramkę”. Domyślnie host sprawdza i instaluje nowsze wydanie w pierwszą środę miesiąca między 04:15 a 04:45. Informację o nowych wydaniach w panelu wyłączysz osobno przez `update_check: false`. [Automatyczna aktualizacja bramki](aktualizacje.md#automatyczna-aktualizacja-bramki).

### Gdzie są dawne zakładki?

| Dawniej | Teraz | Bezpośredni adres w panelu |
| --- | --- | --- |
| Parowanie | Urządzenia | `#parowanie` |
| Grupy świateł | Grupy | `#grupy` |
| Akcje | Automatyzacje (na telefonie Akcje) | `#akcje` |
| Radia | Sieć → Radia | `#radia` |
| Mapa sieci | Sieć → Mapa sieci | `#mapa` |
| Sieć Zigbee w Parowaniu | Sieć → Zigbee | `#zigbee` |
| System | Ustawienia → System | `#system` |
| Aktualizacje | Ustawienia → Aktualizacje | `#aktualizacje` |
| Logi | Ustawienia → Logi | `#logi` |

Dopisz końcówkę po ukośniku, np. `https://<adres-rpi>:8099/#logi`. Zapisane adresy zakładek nadal działają. Przy dodawaniu urządzenia Zigbee wybierz „Urządzenia”, a przy zmianie kanału radiowego „Sieć” → „Zigbee”.

## Lista urządzeń

Kliknij „Lista urządzeń Matter” w formularzu dodawania, aby przejść do sparowanych urządzeń Matter. Gniazdko z licznikiem ma jeden wiersz z odnośnikami do obu kanałów. Przy świetle możesz też przejść do jego grupy, a przy pilocie do przypisania przycisków. Od czterech urządzeń możesz wyszukiwać po nazwie, modelu lub numerze węzła.

![Urządzenia Matter z odnośnikami do kanałów gniazdka, licznika i grupy świateł](../img/panel-urzadzenia-matter.png)

Gdy działa sieć Zigbee, przycisk „Lista urządzeń Zigbee” przenosi do [sparowanych urządzeń Zigbee](zigbee.md#lista-urządzeń-zigbee), także tych bez kanału SUPLA. Ustawienia sieci i skan zakłóceń znajdziesz w „Sieć” → „Zigbee”.

### Data sparowania

Od wersji 0.14.0 wiersz „Sparowane” w szczegółach kanału i na liście urządzeń Zigbee pokazuje datę i godzinę parowania.

- **Matter** - datę podaje kontroler, także dla urządzeń sparowanych przed aktualizacją bramki.
- **Zigbee** - bramka zapisuje datę przy parowaniu z panelu, począwszy od wersji 0.14.0. Urządzenia sparowane wcześniej lub przejęte z inną siecią nie mają tego wiersza. Data pojawi się po ponownym sparowaniu.

Daty Zigbee są w pliku `config/paired.json` i trafiają do [kopii zapasowej](kopia-zapasowa.md). Usunięcie urządzenia z sieci usuwa jego datę.

## Parowanie urządzenia

W „Kanałach” wybierz „Dodaj urządzenie”. Domyślnie zobaczysz formularz „Dodaj urządzenie Matter”. Jeśli bramka obsługuje też Zigbee, wybierz „Zigbee”, aby przejść do formularza „Dodaj urządzenie Zigbee” i [otworzyć sieć](zigbee.md#parowanie). Okno Zigbee możesz również otworzyć [z SUPLA Cloud](zigbee.md#parowanie-z-supla-cloud).

![Dodawanie urządzenia Matter](../img/panel-parowanie.png)

Formularz przyjmuje kod `MT:…` albo kod numeryczny. Kod jest widoczny w polu (żeby dało się go sprawdzić przed parowaniem) i nie trafia do dziennika; po udanym parowaniu bramka zapisuje go przy urządzeniu, jeśli włączony jest przełącznik „Zapisz kod parowania urządzenia” (domyślnie tak; przycisk „i” obok wyjaśnia po co - [Zapisane kody parowania](../pierwsze-kroki/parowanie.md#zapisane-kody-parowania)). Kod można wpisać, zeskanować na żywo („Skanuj QR” - tylko po `https://`; podgląd z aparatu, kod odczytuje się sam: [Parowanie](../pierwsze-kroki/parowanie.md#skanowanie-kodu-qr-aparatem)) albo odczytać ze zdjęcia: „Zrób zdjęcie” (aparat telefonu) / „Wybierz z galerii”. Zdjęcie i klatki podglądu są dekodowane lokalnie w łączniku i nigdzie nie są zapisywane; limit rozmiaru zdjęcia to 12 MB (przeglądarka zmniejsza zdjęcie przed wysłaniem).

Pola „Nazwa (opcjonalnie)” i „Po sparowaniu” są widoczne od razu w formularzach Matter i Zigbee. W formularzu Matter szczegóły „Bluetooth” zawierają ustawienia parowania bez Bluetootha i filtrowania urządzeń przy parowaniu przez telefon. Panel pokazuje, czy do parowania użyje Bluetootha serwera czy telefonu.

Pole „Nazwa” (opcjonalne, do 100 znaków) nadaje urządzeniu nazwę w panelu. Dla nowego [podurządzenia SUPLA](kanaly.md#podurządzenia-supla) pojawia się ona w nagłówku wraz z producentem i modelem, jeśli bramka je zna. Kanały pod wspólnym nagłówkiem dostają krótkie podpisy funkcji, np. „Przełącznik” i „Licznik energii”. Jeśli zostawisz pole puste, bramka użyje dostępnych danych urządzenia.

Pole wyboru „Urządzenie jest już w sieci…” przełącza na parowanie bez Bluetootha. Jeśli kontroler nie ma Bluetootha, panel zaznacza je sam i wyświetla o tym informację.

Lista „Po sparowaniu” decyduje, co stanie się z nowym urządzeniem:

- **Osobny kanał SUPLA** (domyślnie) - urządzenie dostaje kanały swoich funkcji, np. przełącznik i licznik energii;
- **Do grupy: …** - światło trafia do wybranej grupy bez własnego kanału SUPLA, jeśli obsługuje jej zakres regulacji i urządzenie nie należy do innej grupy ([zgodność świateł z grupami](kanaly.md#grupy-świateł));
- **Roleta na dwóch przekaźnikach (góra/dół)** - dwa przekaźniki urządzenia (np. podwójny przekaźnik sterujący silnikiem rolety) dostają jeden kanał rolety zamiast dwóch kanałów przekaźników: niższy endpoint = góra, następny = dół; kolejne przekaźniki i licznik dostają kanały jak zwykle. Urządzenie bez dwóch przekaźników zostaje bez kanału, a panel pokazuje błąd ([opis rolety](../informacje/urzadzenia.md#roleta-na-dwóch-przekaźnikach));
- **Bez kanału SUPLA** - urządzenie jest tylko sparowane; kanał można dodać później przyciskiem „Dodaj kanał”;
- **Zastąp urządzenie w kanale…** / **Podłącz do odłączonego kanału…** - nowe urządzenie przejmuje kanały wskazanego urządzenia ([Zamiana i odłączanie urządzeń](kanaly.md#zamiana-i-odłączanie-urządzeń)).

Wybór ma znaczenie, bo kanał SUPLA jest trwały: światło sparowane z domyślnym ustawieniem dostaje własny kanał od razu. Do grupy można je dodać także później, ale kanał już zostanie.

W rozwijanej części „Sieć Wi-Fi dla urządzeń Matter over Wi-Fi” zapisuje się nazwę (SSID) i hasło sieci, którą kontroler przekaże przez Bluetooth urządzeniom Matter na Wi-Fi (np. Sonoff MINI-RBS). Panel pokazuje zapisaną nazwę sieci i to, czy kontroler ją ma, ale **hasła nigdy nie pokazuje ani nie odsyła** - pole hasła zostawione puste przy tej samej nazwie sieci zachowuje zapisane hasło. „Usuń zapisaną sieć” usuwa ją z łącznika i z kontrolera (wymaga połączenia z kontrolerem). Gdy kontroler jest niedostępny w chwili zapisu, łącznik zapamiętuje sieć i przekazuje ją po połączeniu. Wymagania (2,4 GHz, ta sama podsieć co serwer, Bluetooth w serwerze, radio Thread niepotrzebne): [Parowanie](../pierwsze-kroki/parowanie.md#urządzenia-matter-na-wi-fi).

W rozwijanej części „Zapisane kody parowania” jest lista wszystkich zapisanych kodów, także urządzeń, których bramka już nie ma, z przyciskami „Pokaż”, „Kopiuj”, „Usuń zapisany kod” i pobraniem listy do pliku JSON. Kody są dostępne tylko po zalogowaniu hasłem.

W rozwijanej części „Dataset sieci Thread” widać, czy kontroler ma zapisany dataset, i można go wkleić (wynik `docker exec otbr ot-ctl dataset active -x`).

Przebieg parowania, tryb parowania urządzeń i typowe niepowodzenia: [Parowanie](../pierwsze-kroki/parowanie.md).

## Zrzut diagnostyczny

Przycisk „Diagnostyka” pobiera plik `matter-node-<id>.json` z atrybutami węzła i listą klastrów na endpointach. To samo z wiersza poleceń:

```bash
docker compose run --rm bridge diagnostics <node_id> > node.json
```

Domyślnie ze zrzutu usuwane są: numer seryjny, identyfikator egzemplarza, etykieta i lokalizacja oraz klastry z danymi sieci i poświadczeniami. Pełny zrzut (`--full` w CLI albo `?full=1` w adresie `/api/nodes/<id>/diagnostics`) zawiera te dane - **nie publikuj go**.

Format pasuje do komendy `import_test_node` kontrolera, więc zrzut można wczytać jako węzeł testowy ([Testy i wydania](../dla-rozwijajacych/rozwoj.md#dopisywanie-obsługi-nowego-typu-urządzenia)).

## Diagnostyka (strona `/dev`)

Strona pod adresem `/dev` panelu (np. `https://<adres-rpi>:8099/dev`, odnośnik na dole zakładki „Ustawienia” → „System”) zbiera to, co przydaje się przy zgłaszaniu problemu - odpowiednik strony `/dev` bramki ESP. Wymaga tego samego logowania co panel.

- **HTTPS i certyfikat** - stan HTTPS, ważność certyfikatu panelu oraz odcisk i pliki do pobrania, gdy panel używa własnego urzędu certyfikacji bramki. [Instrukcja instalacji certyfikatu](#certyfikat-urzędu-w-telefonie-i-komputerze).
- **Stan bramki** - wersja i rewizja łącznika, czas pracy, Python i wersje bibliotek (także `zha` i `zigpy`, gdy są), pamięć łącznika, obciążenie i wolne miejsce, połączenie z kontrolerem Matter (wersja, schemat, fabric, dataset Thread, Wi-Fi, Bluetooth), rejestracja SUPLA (stan, usuwanie kanałów, konflikt, wycofane i wstrzymane numery), MQTT, radia (Thread, pudełka, Zigbee) i ustawienia (`devices.yaml`, zmienne `M2S_` bez haseł).
- **Dane diagnostyczne** - jeden plik tekstowy: stan bramki, kanały SUPLA, urządzenia (producent, model, wersja firmware, klastry - bez numerów seryjnych), endpointy bez kanału, blokada kanałów SUPLA, ostatni raport konfliktu kanałów z `supla-device`, pudełka radiowe, Zigbee, ostatnia mapa sieci Thread, aktualizacje urządzeń, automatyka i końcówki dzienników łącznika i kontrolera Matter (najnowsze wiersze, razem do ok. 480 KB). Opcjonalnie ze zrzutem atrybutów wybranego urządzenia. Przycisk „Przygotuj” pokazuje podgląd, „Pobierz plik” zapisuje dokładnie ten tekst, a „Wyślij do nas…” wysyła go po potwierdzeniu w okienku, które pokazuje cały wysyłany tekst; w odpowiedzi przychodzi numer zgłoszenia do podania przy opisie problemu.
- **Zrzut urządzenia** - atrybuty jednego urządzenia (jak „Diagnostyka” w zakładce „Kanały”) do podejrzenia, pobrania w formacie `import_test_node` albo wysłania samego zrzutu.
- **Podgląd na żywo** - dziennik łącznika (i kontrolera Matter) pod linkiem tylko do odczytu na stronie podglądu strony wgrywania. Przez cały czas udostępniania na górze strony jest czerwony pasek z przyciskiem „Zakończ udostępnianie”; udostępnianie kończy też zamknięcie karty i limit 2 godzin.
- **Tematy MQTT** - ostatnie stany opublikowane przez łącznik dla `supla-device`.
- **Dziennik łącznika** - przełącznik „Szczegółowy na 30 min” (poziom DEBUG dla łącznika, bez zapisu: wraca sam po 30 minutach i po restarcie). To jedyna zmiana stanu na tej stronie i wymaga hasła panelu.

![Przygotowanie zgłoszenia z wybranym urządzeniem na stronie diagnostyki](../img/panel-diagnostyka.png)

Pole **„Ukryj dane prywatne”** jest domyślnie zaznaczone. Ukrywanie robi łącznik, zanim tekst trafi do przeglądarki; hasła, tokeny, klucze i kody parowania są usuwane zawsze, także przy odznaczonym polu. Co dokładnie jest ukrywane i dokąd trafiają wysłane dane: [Dane diagnostyczne](../informacje/dane-diagnostyczne.md#panel-bramki-strona-dev). Łącznik sam niczego nie wysyła - zgłoszenie i podgląd na żywo wysyła przeglądarka.

## Logi

![Zakładka „Ustawienia” → „Logi”: dziennik kontrolera Matter w czasie parowania (przykładowe dane)](../img/panel-logi.png)

Zakładka pokazuje koniec dziennika, odświeżany co 2 s, gdy jest otwarta:

- **Kontroler Matter** - tu widać parowanie krok po kroku (wiersze „commissioning step”), próby połączenia Bluetooth i utratę łączności z urządzeniami;
- **Łącznik** - kanały, komendy, zapisy konfiguracji, start i wynik parowania.

Pole „Filtr” zostawia wiersze zawierające wpisany tekst (np. `commission` albo `@1:4` dla węzła 4), a „Tylko ostrzeżenia i błędy” ukrywa resztę. Odznaczenie „Odświeżaj i przewijaj” zatrzymuje widok, żeby dało się go spokojnie przeczytać. Kody parowania i długie ciągi szesnastkowe (certyfikaty, klucze) są w panelu ukrywane.

Dziennik kontrolera jest zapisywany do `data/matter/logs/` i nie trafia do kopii zapasowych. Kontroler (`matterjs-server` 1.6.1) obraca plik przy **każdym starcie** kontenera i co 24 godziny od startu, zostawiając 7 poprzednich plików (`matter-server.log.1` … `.7`); liczby plików ani okresu nie da się zmienić (w kodzie kontrolera są stałe, jedyna opcja to ścieżka `LOG_FILE`). Codzienna kopia zapasowa na chwilę zatrzymuje kontroler, więc w praktyce każdy plik obejmuje mniej więcej dobę od 03:30, a historia sięga ok. 7 dni - krócej, gdy kontroler był dodatkowo uruchamiany ponownie (kopia ręczna, aktualizacja, restart hosta). Zakładka pokazuje tylko bieżący plik, czyli zwykle czas od ostatniej nocnej kopii; starsze pliki są na hoście w `data/matter/logs/`. Dziennik Dockera (`docker compose logs matter-server`, do 2 × 5 MB) przetrwa zatrzymanie kontenera przez kopię, ale nie jego ponowne utworzenie. Po aktualizacji ze starszej wersji pojawi się dopiero po ponownym utworzeniu kontenerów (`docker compose up -d`), co robi też `host/update.sh`.

## Ustawienia / System { #ustawienia-system }

Wybierz „Ustawienia” → „System”. Tu wpiszesz e-mail konta SUPLA, a dla prywatnej instancji także nazwę serwera. W tej zakładce włączysz integrację klimatyzatorów Midea i skonfigurujesz odczyt licznika DTSU. [Konto SUPLA](../pierwsze-kroki/pierwsze-uruchomienie.md#3-wpisz-konto-supla), [Midea](midea.md), [Licznik DTSU](dtsu.md).

![Zakładka „Ustawienia” → „System” na przykładowych danych](../img/panel-system.png)

Na dole zakładki są odnośniki do strony „Diagnostyka” i bezpośrednio do sekcji „HTTPS i certyfikat” pod adresem `/dev#tls-section`. [Diagnostyka](#diagnostyka-strona-dev), [Instalacja certyfikatu](#certyfikat-urzędu-w-telefonie-i-komputerze).

### Kopie zapasowe

![Sekcja „Kopie zapasowe”](../img/panel-kopie.png)

Przycisk „Zrób kopię teraz” zleca kopię ręczną: na kilkanaście sekund zatrzymuje się kontroler Matter i połączenie z SUPLA, potem kopia pojawia się na liście. Kopie ręczne są tymczasowe - zostają najwyżej trzy i każda usuwa się sama po 3 dniach; przy każdej widać, kiedy zniknie. Wymaga jednostek systemd na hoście ([Kopia zapasowa](kopia-zapasowa.md#kopia-ręczna-z-panelu)).

Niżej widać trzy najnowsze kopie z przyciskami „Pobierz” i „Odtwórz…”. Rozwiń „Starsze kopie”, aby zobaczyć pozostałe. Lista pozostaje rozwinięta po automatycznym odświeżeniu panelu. Obejmuje kopie ręczne, z harmonogramu, sprzed aktualizacji i sprzed resetu lub odtworzenia (`backups-update/`). Kopie **zawierają sekrety** - pobieraj je tylko po HTTPS albo z tego urządzenia (z `M2S_WEB_TLS=off` idą przez sieć jawnym tekstem) i przechowuj jak hasła. [Kopia zapasowa](kopia-zapasowa.md).

### Odtworzenie i stan początkowy

![Sekcja „Przywracanie i reset”](../img/panel-odtworzenie.png)

- „Odtwórz…” przy kopii albo „Odtwórz z pliku kopii…” (plik z komputera) - zastępuje stan bramki kopią. Wymaga wpisania słowa `ODTWÓRZ`. `.env` tego hosta i zalogowane sesje zostają.
- „Stan początkowy…” - czyści bramkę. Domyślnie zostają tożsamość SUPLA i sieć Thread. Wymaga wpisania słowa `RESET`.

Przed każdą z tych operacji host robi kopię obecnego stanu. Usługi stoją przez kilka minut, a po powrocie panel pokazuje wynik. Bez jednostek systemd na hoście zamiast przycisków jest polecenie do uruchomienia. Opis: [Odtworzenie z panelu](kopia-zapasowa.md#odtworzenie-z-panelu), [Stan początkowy](kopia-zapasowa.md#stan-początkowy).

### Import z bramki ESP

Na świeżej instalacji w polu „Zakres importu” wybierz pełną migrację z SUPLA lub samą sieć Thread i sparowane urządzenia Matter. W drugim trybie konfigurujesz SUPLA i dodajesz kanały ręcznie. Po wysłaniu pliku `.m2s` sprawdź podgląd i potwierdź wyłączenie starej bramki. Import z panelu wymaga włączonych zleceń hosta (`M2S_HOST_MAINTENANCE=1`). [Instrukcja i zrzut ekranu](import-z-esp.md#z-panelu-www).

Panel ukrywa formularz, gdy rozpozna sparowane urządzenia Matter lub skonfigurowaną sieć Zigbee. Postęp trwającego importu pozostaje widoczny. Po powrocie panelu sprawdź wynik w sekcji „Przywracanie i reset”.

### Tożsamość SUPLA

Sekcja pojawia się, gdy kontener `supla` wstrzymał start, bo zniknął plik z identyfikatorem urządzenia SUPLA. Wtedy u góry panelu jest też czerwony komunikat. Wybór: odtworzenie samej tożsamości z kopii albo świadomie nowa tożsamość (słowo `NOWA`). Sekcja pojawia się też przez 7 dni po zmianie tożsamości przez odtworzoną kopię. Opis: [Ochrona tożsamości SUPLA](kopia-zapasowa.md#ochrona-tożsamości-supla).

## Zrzuty ekranu

Dane na zrzutach są przykładowe. Zrzuty poszczególnych części panelu są przy ich opisach: [kanały](kanaly.md#lista-kanałów), [grupy świateł](kanaly.md#grupy-świateł), [urządzenia bez kanału](kanaly.md#urządzenia-bez-kanału), [parowanie](#parowanie-urządzenia), [piloty i reguły](akcje-lokalne.md), [powiadomienia](powiadomienia.md), [logi](#logi), [kopie zapasowe](#kopie-zapasowe), [logowanie](../pierwsze-kroki/pierwsze-uruchomienie.md#2-otwórz-panel) i [konto SUPLA](../pierwsze-kroki/pierwsze-uruchomienie.md#3-wpisz-konto-supla).

Panel na telefonie (zakładka „Kanały”):

![Panel WWW na telefonie](../img/panel-telefon.png){ width="390" }

Parowanie w toku:

![Panel WWW - parowanie w toku](../img/panel-parowanie-trwa.png)
