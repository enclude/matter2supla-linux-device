# Pudełko radiowe Thread w sieci

Zamiast dongla USB przy serwerze radiem Thread może być **pudełko radiowe**: płytka ESP32-C6 albo ESP32-C5 z własnym firmware routera granicznego Thread, podłączona do domowej sieci Wi-Fi. Pudełko można postawić tam, gdzie radio ma najlepszy zasięg, a serwer nie potrzebuje wtedy żadnego urządzenia USB. Kontener `otbr` nie jest w tym trybie uruchamiany.

Jeśli chcesz użyć **tej samej płytki** raz przez Wi-Fi, raz przez USB z OTBR, przeczytaj [instrukcję zmiany połączenia radia](../instrukcja/zmiana-polaczenia-radia.md). Dla Thread potrzebna jest zmiana firmware i kopia danych sieci.

!!! warning "Pierwsze uruchomienie na sprzęcie: ESP32-C6, 2026-12-17"
    Sprawdzone na płytce ESP32-C6 przy bramce na Raspberry Pi: wgranie firmware, Wi-Fi z konsoli, wykrycie w panelu, przejęcie z odciskiem certyfikatu, przeniesienie działającej sieci Thread z dongla USB (dwa czujniki na baterii wróciły bez ponownego parowania po ok. 2 minutach), trasa do sieci Thread na serwerze (NetworkManager dodał ją sam), 26 minut pracy bez przerw i aktualizacja firmware z panelu. **Jeszcze niesprawdzone:** ESP32-C5 jako pudełko, wgranie przez stronę wgrywania (Improv), nowa sieć na pudełku i parowanie przez nie, praca przez wiele godzin i z urządzeniami zasilanymi z sieci, utrata zasilania pudełka, restart serwera w trybie pudełka. Wyniki pomiarów: [stan firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#zmierzone-na-sprzęcie). Dongle USB pozostaje drogą sprawdzoną dłużej.

```mermaid
flowchart LR
  D["Urządzenia Matter<br/>(Thread)"] -- "802.15.4" --> B["Pudełko radiowe<br/>ESP32-C6 / C5<br/>router graniczny Thread"]
  B -- "Wi-Fi" --> L(("sieć lokalna"))
  L -- "LAN" --> H["Serwer z Linuksem<br/>kontroler Matter, łącznik,<br/>supla-device<br/>(bez otbr)"]
  H -- "LAN" --> SUPLA["SUPLA Cloud"]
```

## Jeden układ, dwa radia - uwaga Espressifa

Pudełko obsługuje Wi-Fi i Thread **jednym układem z jedną anteną**. Espressif opisuje taki wariant jako możliwy, ale niezalecany: w dokumentacji `esp-thread-br` dla ESP32-C5 pisze, że Wi-Fi i Thread nie mogą odbierać pakietów jednocześnie, a użycie jednego układu do obu interfejsów nie jest zalecane. Zalecany przez Espressifa wariant to dwa układy (procesor z Wi-Fi i osobne radio RCP). Jak sprawdzi się to przy kilku-kilkunastu urządzeniach w domu - do zmierzenia; zakładka „Sieć” → „Radia” pokazuje liczniki radia (ponowienia, błędy), które pozwalają to ocenić.

## Bluetooth zostaje przy serwerze

Parowanie nowych urządzeń Matter odbywa się przez Bluetooth - **adapter Bluetooth serwera**, jak dotąd. Pudełko radiowe nie pośredniczy w parowaniu. Urządzenie w trybie parowania musi więc być w zasięgu Bluetootha serwera; dopiero po sparowaniu łączy się przez sieć Thread z pudełkiem.

## 1. Wgranie firmware i Wi-Fi

1. Na stronie **<https://matter2supla.zjawa.tech/#pudelko>** wybierz w sekcji „Radio Thread” opcję „Pudełko radiowe Wi-Fi” i wgraj firmware (Chrome albo Edge na komputerze; płytka podłączona kablem do portu UART). Strona pokazuje wersję firmware i numer bezpieczeństwa obrazu aktualizacji; obrazy nie są podpisane.
2. Zaraz po wgraniu strona zapyta o sieć Wi-Fi (lista sieci, hasło). Pudełko zapisuje dane dopiero po udanym połączeniu. Wi-Fi można też ustawić w zakładce „Konsola” poleceniem `wifi "nazwa sieci" "hasło"`.
3. Po połączeniu pudełko potrzebuje już tylko zasilania (np. ładowarka USB).

Pudełko musi być w **tej samej sieci lokalnej** co serwer (ta sama podsieć, bez izolacji klientów Wi-Fi w routerze): łącznik znajduje je przez mDNS, a serwer dostaje od niego trasę do sieci Thread komunikatami IPv6 Router Advertisement.

### Ustawienie przez kabel USB (kreator)

Zamiast punktów 1.2 i 2 pudełko z wgranym firmware można podłączyć kablem do **serwera bramki** - resztę zrobi [kreator instalacji](instalacja.md#kreator) (przy pierwszej instalacji) albo `sudo ./host/radio-box.sh` (kolejne pudełko, po instalacji):

1. wykrywa pudełko na porcie USB: najpierw zapytaniem Spinel o wersję (tylko odczyt - tak odpowiada dongle `ot_rcp`, który dostaje wyłącznie to zapytanie), a gdy nic nie odpowie jak `ot_rcp`, poleceniem `status` w konsoli. Pokazuje identyfikator, firmware i stan Wi-Fi. Porty zajęte przez inne programy i porty radiowe tej instalacji pomija (niżej);
2. pyta o sieć Wi-Fi (nazwa, hasło bez echa) albo proponuje sieć zapisaną dla urządzeń Matter over Wi-Fi; wysyła ją do konsoli pudełka poleceniem `wifi` i czeka na „Wi-Fi połączone i zapisane”. Dane sieci trafiają tylko do pudełka - skrypt ich nie zapisuje, nie ma ich w argumentach procesów ani w dzienniku;
3. odczytuje kablem odcisk certyfikatu TLS pudełka (wiersz `Certyfikat TLS (SHA-256)`);
4. po starcie usług czeka, aż łącznik zobaczy pudełko w sieci (mDNS), i przejmuje je przez panel z tym odciskiem. Jeśli okno przejęcia jest zamknięte, otwiera je kablem (`claim-window`);
5. w kreatorze: tworzy na pudełku nową sieć Thread albo przenosi na nie sieć z dongla USB (potem wyłącza `otbr` przez `host/use-radio-box.sh`); pudełko Zigbee (z koordynatorem albo już używane z samym radiem, [niżej](#pudełko-zigbee)) włącza jako radio Zigbee.

**Dlaczego odcisk z kabla:** przy przejęciu w panelu bramka ufa certyfikatowi, który zobaczy pod adresem z mDNS - i porównanie z konsolą jest opcjonalne (ramka niżej). Odcisk odczytany kablem z samego pudełka jest pewny (kabel to fizyczny dostęp do tego konkretnego urządzenia), więc skrypt robi to porównanie zawsze: jeśli łącznik widzi w sieci inny certyfikat niż ten z kabla, skrypt odmawia przejęcia (kod 5, „pudełko w sieci przedstawia się INNYM certyfikatem”) i niczego pudełku nie wysyła, a łącznik sam sprawdza zgodność jeszcze raz przy przejęciu. Pudełko przejęte z odciskiem z konsoli jest zapisane jako sprawdzone, co pozwala od razu przenieść na nie sieć Thread z dongla.

Do przejęcia skrypt potrzebuje hasła panelu: bierze je z `.env` (`M2S_WEB_PASSWORD`), a jeśli hasło ustawiono w samym panelu - pyta o nie. Z panelem rozmawia tylko pod adresem tego komputera (sprawdza to przed wysłaniem hasła). Płytki z innym firmware skrypt nie wgrywa - wskazuje stronę wgrywania.

!!! warning "Porty radiowe w użyciu nie są otwierane (grudzień 2026)"
    Wcześniejsza wersja skryptów otwierała także port radia Zigbee (płytka ESP z `ot_rcp`), którego używał kontener `zigbee-serial`: sprawdzenie „czy port jest zajęty” porównywało ścieżki, a proces w kontenerze ma urządzenie pod swoją nazwą (`/dev/zigbee-rcp`), której na serwerze nie ma. Skutek na sprzęcie: radio Zigbee zresetowane i przestawione na inną prędkość w trakcie pracy, a potem każda ramka Zigbee odrzucana, aż do ręcznego restartu usług Zigbee ([Rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#zigbee-przestaje-działać-po-uruchomieniu-skryptu-pudełka-albo-kreatora)).

    Teraz skrypty porównują samo urządzenie (numer urządzenia każdego otwartego pliku w `/proc/*/fd`, także procesów w kontenerach) i portu zajętego nie otwierają wcale - wypisują go jako „Pominięty: ... zajęty przez <program, pid, kontener>”. Pomijają też porty, których ta instalacja używa według `.env` (`RCP_DEVICE` przy profilu `usb-thread`, `ZIGBEE_RCP_DEVICE`, `ZIGBEE_DEVICE`) - nawet gdy usługa akurat nie działa; taki port sprawdzisz tylko, podając go jawnie (`--port=`, w kreatorze `--box-port=`). Bez roota nie da się zobaczyć wszystkich procesów, więc wtedy port też jest pomijany.

    **Czego nie da się uniknąć:** jądro Linuksa przy każdym otwarciu portu szeregowego włącza linie DTR i RTS. Skrypt wyłącza je natychmiast (pierwsza czynność po otwarciu, bez `HUPCL`), ale na płytkach z układem auto-resetu (np. ESP32-C5 z mostkiem CH340) już ten krótki impuls może zresetować płytkę. Dotyczy to wyłącznie wolnych portów, które skrypt sprawdza (każdy otwiera tylko raz). Płytki, która ma pracować bez przerwy, a nie jest jeszcze używana przez bramkę, nie zostawiaj przy kablu podczas wykrywania - albo podaj port pudełka jawnie (`--port=`).

Opcje `host/radio-box.sh`: `--port=PORT` (gdy przy kablu jest kilka pudełek), `--wifi=ask|matter|keep`, `--thread=new|none`, `--no-adopt` (tylko Wi-Fi), `--yes` (bez pytań; Wi-Fi wtedy z `--wifi=matter` albo dwa wiersze na standardowym wejściu: nazwa i hasło).

**Stan sprawdzenia:** testy z atrapą konsoli pudełka na pseudoterminalu i atrapą panelu. Na sprzęcie (2026-12-18) tylko wykrywanie: `sudo ./host/radio-box.sh --wifi=keep --thread=none --no-adopt --yes` znalazło pudełko ESP32-C6 przy kablu i pominęło port radia Zigbee używany przez kontener; ustawienie Wi-Fi i przejęcie kablem na prawdziwym pudełku niesprawdzone.

## 2. Przejęcie w panelu

Zakładka „Sieć” → „Radia” pokazuje pudełka znalezione w sieci (nazwa, układ, wersja firmware, rola w sieci Thread, siła Wi-Fi, właściciel).

![Zakładka „Sieć” → „Radia”](../img/panel-radia.png)

Na ilustracji bramka już przejęła pudełko Thread. Przycisk przy drugim pudełku dotyczy Zigbee. Ostrzeżenie o braku trasy dotyczy konfiguracji sieci na hoście.

Przy swoim pudełku **Thread** kliknij **Przejmij**. Pudełko bez właściciela przyjmuje nowego właściciela przez **15 minut od włączenia zasilania** (płytka z włączonym przyciskiem: dopiero po krótkim naciśnięciu przycisku); potem odpowiada już tylko bramce, która je przejęła. Bramka zapisuje token pudełka w `config/radios.json` (uprawnienia 0600, w kopii zapasowej, nigdy w odpowiedziach panelu ani w dzienniku) i rozpoznaje pudełko po identyfikatorze.

Pudełko rozmawia z bramką wyłącznie przez **HTTPS**. Przy pierwszym starcie tworzy własny klucz i certyfikat (zostają po restarcie i aktualizacji, nowe są dopiero po resecie fabrycznym). Okienko przejęcia pokazuje **odcisk certyfikatu** (SHA-256, np. `AB:CD:…`). Bramka zapamiętuje dokładnie ten certyfikat i od tej pory nie wyśle tokenu żadnemu urządzeniu z innym - pod żadnym adresem.

!!! tip "Porównanie odcisku (opcjonalne)"
    Dla pewności, że przejmujesz właśnie swoje pudełko, a nie urządzenie podszywające się pod nie w sieci lokalnej: podłącz pudełko kablem do komputera, otwórz konsolę (115200 bodów, np. zakładka „Konsola” na stronie wgrywania) i wpisz `status`. Wiersz `Certyfikat TLS (SHA-256): …` musi być identyczny z odciskiem w okienku przejęcia. Ten sam odcisk pudełko wypisuje przy każdym starcie. Gdy się różni - nie przejmuj, sprawdź sieć.

**Adres pudełka nie ma znaczenia dla bezpieczeństwa.** Bramka łączy się pod adresem z chwili przejęcia. Gdy pudełko zgłosi się pod nowym adresem (np. inny adres z routera), bramka sprawdza, czy pod nim odpowiada ten sam certyfikat - jeśli tak, przechodzi na nowy adres sama, bez Twojego udziału. Urządzenie z innym certyfikatem, które ogłasza się identyfikatorem Twojego pudełka, panel pokazuje jako ostrzeżenie; bramka nic mu nie wysyła i zostaje przy dotychczasowym adresie.

Sytuacje, które panel opisuje:

| Komunikat | Co zrobić |
| --- | --- |
| okno przejęcia jest zamknięte | odłącz i podłącz zasilanie pudełka (albo `claim-window` w konsoli) i przejmij je w ciągu 15 minut |
| pudełko ma innego właściciela | odzyskanie wymaga fizycznego dostępu: podłącz pudełko do komputera, w konsoli wpisz `unclaim yes` (albo przytrzymaj przycisk przez 5 s, jeśli płytka go ma, albo wgraj firmware z kasowaniem pamięci) i przejmij je ponownie. Uwaga: to kasuje sieć Thread pudełka (patrz niżej) |
| pudełko ma sieć Thread, więc nie da się go przejąć | pudełko z siecią Thread nigdy nie przyjmuje nowego właściciela przez sieć (inaczej ktoś w sieci lokalnej dostałby jej klucz). Wpisz `unclaim yes` w konsoli i przejmij je ponownie |
| pudełko odrzuca token tej bramki | ktoś je zresetował i przejął - jak wyżej |
| inny certyfikat niż przy przejęciu - może to być reset pudełka ALBO podszycie się pod nie | pudełko przedstawia inny certyfikat niż przy przejęciu: było zresetowane do ustawień fabrycznych albo pod jego adresem odpowiada inne urządzenie, które się pod nie podszywa. Bramka nic mu nie wysyła. Jeśli pudełko zresetowano: **Przejmij ponownie** - panel nie pokaże nowego odcisku, tylko poprosi o przepisanie go z konsoli szeregowej pudełka (polecenie `status`, wiersz z certyfikatem TLS, co najmniej 16 pierwszych znaków). Bez tego bramka nie wyśle pudełku sieci Thread |
| pudełko ma starszy firmware (bez HTTPS) | zaktualizuj firmware pudełka przez stronę wgrywania; bramka nie przejmuje pudełek bez HTTPS i nie wysyła im tokenu |
| pudełko przejęto jeszcze bez HTTPS | wpis z wcześniejszej wersji bramki: zaktualizuj firmware pudełka przez stronę wgrywania z kasowaniem pamięci i przejmij je ponownie |
| pudełko odrzuca zbyt częste zapytania | odczekaj kilka sekund i spróbuj ponownie |
| pudełko nie zapisało właściciela w pamięci | przejęcie się nie udało, pudełko zostało bez właściciela - spróbuj ponownie za chwilę (bramka sama ponawia kilka razy) |
| pudełko nie ma właściciela (zresetowane) | **Przejmij ponownie**. Ten sam komunikat jest wtedy, gdy po resecie ktoś właśnie przejmuje pudełko (przejęcie czeka na potwierdzenie najwyżej minutę) - jeśli to przejęcie się potwierdzi, komunikat zmieni się na „odrzuca token” |
| pudełko zniknęło z sieci | brak odpowiedzi od ponad 2,5 minuty (bramka odczytuje stan raz na minutę): zasilanie, Wi-Fi, zmiana sieci; bramka próbuje dalej pod ostatnim adresem i pod adresem z nowego ogłoszenia. Odpowiedź „zajęte” (stos Thread chwilowo nie odpowiedział) nie jest zniknięciem - panel zostawia ostatni stan |

**Zwolnij** zapomina token w bramce; samo pudełko zachowuje właściciela, dopóki nie wpiszesz `unclaim yes` w jego konsoli albo nie przytrzymasz jego przycisku przez 5 s.

!!! warning "Zwolnienie pudełka kasuje jego sieć Thread"
    `unclaim yes` (i przytrzymanie przycisku) zatrzymuje Thread, kasuje dataset z kluczem sieci, usuwa token i uruchamia pudełko ponownie z otwartym oknem przejęcia. Jeśli pudełko było jedynym routerem granicznym, urządzenia Thread zostają bez sieci, dopóki bramka nie przejmie pudełka ponownie i nie wgra sieci. Bramka trzyma kopię datasetu, który wgrała albo utworzyła na pudełku (`config/radios.json`, 0600, w kopii zapasowej) - po ponownym przejęciu wybierz **„Wgraj sieć z kopii bramki”**: ta sama sieć, bez parowania urządzeń od nowa.

Gdy w sieci są dwa pudełka, każde jest osobną kartą - przejmujesz to, które chcesz (nazwa zawiera końcówkę adresu MAC, widoczną też w konsoli pudełka).

### Antena XIAO ESP32-C6

Wariant firmware **XIAO** domyślnie używa anteny zewnętrznej. Podłącz ją do gniazda U.FL przed pierwszym uruchomieniem. Zwykły obraz ESP32-C6 nie obsługuje przełącznika. Przełącznik wymaga panelu od wersji 0.8.1 i specjalnego obrazu XIAO.

Po przejęciu pudełka otwórz **Sieć → Radia**. Na karcie XIAO zobaczysz aktywną antenę. Wybierz drugą i kliknij **Przełącz**. Zmiana dotyczy Wi-Fi oraz sieci obsługiwanej przez tę płytkę.

![Wybór anteny na karcie przejętego XIAO](../img/panel-antena.png)

Po 3 sekundach bramka ponownie łączy się z pudełkiem przez Wi-Fi i automatycznie potwierdza wybór. Jeśli potwierdzenie nie dotrze w ciągu 30 sekund, pudełko samo wróci do poprzedniej anteny. Po restarcie użyje ostatniej potwierdzonej anteny. Sprawdź osobno zasięg urządzeń Zigbee.

Do OTA używaj obrazu zgodnego z rolą i wariantem odczytanym w **Radiach**. Zwykły obraz C6 wyłączy obsługę przełącznika.

| Rola XIAO ESP32-C6 | Plik OTA |
| --- | --- |
| Matter przez Thread, router graniczny | `m2s-thread-br-esp32c6-xiao-ota.bin` |
| Zigbee, koordynator | `m2s-zigbee-ncp-esp32c6-xiao-ota.bin` |
| Zigbee, koordynator z kluczami Zigbee2MQTT | `m2s-zigbee-ncp-esp32c6-xiao-z2m211-ota.bin` |

Obraz z kluczami Zigbee2MQTT jest od wersji 0.15.0 [w plikach wydania](sprzet.md#radio-zigbee). Pozostałe warianty XIAO buduje się [osobno](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#xiao-esp32-c6). Dla routera Thread w poleceniu budowy ustaw `M2S_KINDS=thread-br` bez `M2S_Z2M_KEYS`. Wariant XIAO dla Thread skompilowano, ale nie sprawdzono go na płytce.

## 3. Pudełko jako radio Thread

Przy przejętym pudełku rozwiń **„Użyj tego pudełka jako radia Thread”** i wybierz jedną z dróg. Każda zmiana sieci Thread wymaga potwierdzenia, a bramka sama pyta drugi raz, gdy wybór odciąłby już sparowane urządzenia.

### Nowa instalacja: nowa sieć na pudełku

„Nowa sieć Thread na pudełku” - pudełko tworzy sieć (kanał 11-26 do wyboru, domyślnie wybiera pudełko), bramka czeka, aż pudełko zostanie liderem, i przekazuje dataset kontrolerowi Matter. Potem parujesz urządzenia jak zwykle.

### Przeniesienie sieci z dongla USB - bez ponownego parowania

Dla działającej instalacji z donglem. Urządzenia zostają w tej samej sieci (ten sam klucz, kanał i PAN ID), zmienia się tylko router graniczny.

1. W panelu: „Przenieś sieć z dongla USB”. Łącznik czyta dataset z działającego `otbr`, wysyła go do pudełka, czeka, aż pudełko dołączy do sieci, i przekazuje ten sam dataset kontrolerowi. Przez chwilę oba routery graniczne pracują w tej samej sieci - to normalne.
2. Na serwerze, w katalogu bramki:

    ```bash
    sudo ./host/use-radio-box.sh
    ```

    Skrypt sprawdza pudełko i trasę do sieci Thread (`m2s-bridge radio-status`). Gdy wszystko jest w porządku, wyłącza profil `usb-thread` w `.env`, zatrzymuje i usuwa kontener `otbr`. Gdy trasy nie ma, kończy bez zmian i pokazuje poprawkę. Dane `data/otbr` zostają.
3. Dongle można odłączyć. Powrót do dongla: `sudo ./host/use-radio-box.sh --usb`.

### Sieć, którą pudełko już ma

„Użyj sieci, którą pudełko już ma” - np. po ponownej instalacji serwera, gdy pudełko pracowało już z tą bramką.

### Sieć z kopii bramki

„Wgraj sieć z kopii bramki” - widoczne, gdy pudełko nie ma sieci, a bramka ma kopię sieci, którą wcześniej wgrała albo utworzyła na pudełku (np. po `unclaim yes`, przytrzymaniu przycisku albo wymianie pudełka na nowe). Ta sama sieć Thread, więc urządzeń nie trzeba parować od nowa.

### Odtworzenie z kopii zapasowej

„Odtwórz z kopii zapasowej” - wklej dataset z pliku `data/otbr/dataset-active.txt` z kopii. To samo bez panelu: `sudo ./host/use-radio-box.sh --push-dataset` (dataset z działającego `otbr` albo z tego pliku trafia do pudełka zapisanego w `config/radios.json`). Opis: [Kopia zapasowa](../instrukcja/kopia-zapasowa.md#pudełko-radiowe).

## 4. Trasa do sieci Thread na serwerze

To najczęstsza przeszkoda. Pudełko ogłasza w sieci lokalnej trasę do sieci Thread (prefiks OMR, opcja trasy RIO w komunikatach Router Advertisement). Serwer musi tę trasę przyjąć - inaczej kontroler Matter nie dotrze do urządzeń Thread, choć pudełko działa. Sekcja „Trasa do sieci Thread” w zakładce „Sieć” → „Radia” (i polecenie `m2s-bridge radio-status`) sprawdza tablicę tras serwera i podaje poprawkę dla tego, co zarządza siecią:

| Na serwerze | Poprawka | Skąd wiadomo |
| --- | --- | --- |
| NetworkManager (Raspberry Pi OS, Ubuntu Desktop) | `sudo nmcli connection modify <połączenie> ipv6.method auto ipv6.ignore-auto-routes no` i `sudo nmcli connection up <połączenie>` | NetworkManager sam obsługuje RA (w jądrze ustawia `accept_ra=0`) i instaluje trasy z opcji RIO od wersji 0.9.10, także od routera, który nie jest bramą domyślną - sprawdzone w źródłach NetworkManagera. Kontroler Matter wymaga NetworkManagera co najmniej 1.42 (wymagania `python-matter-server`); Debian 13 ma 1.52 |
| systemd-networkd (Ubuntu Server, Debian z networkd) | w pliku `.network` interfejsu `[Network] IPv6AcceptRA=yes` (i bez `UseRoutePrefix=no`), potem `sudo networkctl reload` | sprawdzone w źródłach systemd (obsługa RIO od wersji 235); networkd też ustawia w jądrze `accept_ra=0` |
| samo jądro (bez obu, także kontener LXC) | `sudo ./host/setup-host.sh --box <interfejs>`: `accept_ra = 2` i `accept_ra_rt_info_max_plen = 64` | dokumentacja jądra (`ip-sysctl`) i kod `ndisc.c`: domyślne `accept_ra_rt_info_max_plen = 0` odrzuca trasy /64 |

Uwagi:

- W trybie pudełka serwer **nie potrzebuje przekazywania pakietów** (`forwarding`); `setup-host.sh --box` go nie ustawia. Jeśli był włączony dla dongla, wyłączy się po ponownym uruchomieniu systemu.
- **Kontener LXC na Proxmoxie.** Od wersji 0.8.3 instalacja i aktualizacja w trybie pudełka ustawiają trasę wewnątrz kontenera. Skrypt wczytuje tylko `/etc/sysctl.d/60-otbr.conf`. Gdy aktywny profil `/etc/systemd/network/<interfejs>.network` ma `IPv6AcceptRA=false`, skrypt dodaje obok niego plik `<interfejs>.network.d/90-matter2supla-thread.conf`. Do restartu ogłoszenia przyjmuje jądro. Po restarcie obsłuży je networkd bez pobierania bramy domyślnej i DNS z ogłoszeń. Skrypt nie restartuje sieci. Zapora i sieć lokalna muszą przepuszczać ogłoszenia IPv6 i mDNS.
- Na PCT właściciela (2026-12-19) po ręcznym ustawieniu parametrów jądra pojawiła się trasa do radia i wróciła pierwsza żarówka Thread. Automatyczną konfigurację sprawdzono z atrapami. Po restarcie PCT trzeba jeszcze potwierdzić trasę w zakładce „Radia”.
- Na sprzęcie (2026-12-17): Raspberry Pi OS / Debian 13 z NetworkManagerem 1.52 przyjął trasę od pudełka bez żadnej poprawki (w jądrze `accept_ra=0`, trasę dodaje NetworkManager). Polecenia dla systemd-networkd i samego jądra sprawdzone tylko w źródłach i dokumentacji.

## Inne routery graniczne Thread w domu

Sekcja „Inne routery graniczne Thread w sieci” pokazuje urządzenia ogłaszające usługę Thread (`_meshcop._udp`): Apple TV i HomePod, Google Nest, IKEA DIRIGERA, inne bramki OpenThread - z nazwą sieci i oznaczeniem, czy to ta sama sieć co bramka. Bramka z nich nie korzysta; to tylko informacja (np. żeby nie wybrać kanału zajętego przez inną sieć).

## Aktualizacja firmware pudełka

Przycisk **Aktualizuj firmware…** wysyła plik `*-ota.bin` (z wydania, ze [strony wgrywania](https://matter2supla.zjawa.tech/#pudelko) - lista plików pod przyciskiem, z numerem bezpieczeństwa i sumą SHA-256 - albo z własnej budowy) do pudełka. Obrazy na stronie wgrywania i w wydaniach są dziś niepodpisane. Bramka najpierw sprawdza, czy plik jest firmware pudełka dla tego układu. Pudełko uruchamia się ponownie (sieć Thread znika na ok. minutę); jeśli nowa wersja nie połączy się z Wi-Fi w 10 minut, wraca samo do poprzedniej. Gdy pudełko wróci, bramka wysyła do niego jedno zapytanie z tokenem - to potwierdza nowy obraz od razu, bez czekania na kilkuminutowy okres próbny. Przy wersji firmware panel pokazuje numer API; firmware starszy albo nowszy niż oczekuje bramka jest oznaczony komunikatem. Pudełka z firmware sprzed HTTPS (API 1) bramka nie zaktualizuje - wgraj nowy firmware przez stronę wgrywania. Certyfikat pudełka przeżywa aktualizację, więc ponowne przejęcie nie jest potrzebne.

Firmware może być zbudowany z **podpisem obrazów**: wtedy pudełko przyjmuje przez sieć tylko obrazy podpisane kluczem właściciela projektu. Obraz bez podpisu odrzuca kodem `signature_mode_mismatch` („obraz jest podpisany, a firmware pudełka nie (albo odwrotnie)…”), a obraz podpisany innym kluczem - jako uszkodzony albo ze złym podpisem. Bez podpisu pudełko sprawdza tylko, czy plik jest firmware pudełka dla tego układu - kto ma token, może wgrać dowolny niepodpisany obraz. Opis dla budujących: [podpisane obrazy OTA](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#podpisane-obrazy-ota-opcja-budowy).

- **Przejście między firmware niepodpisanym a podpisanym** (w obie strony) wymaga jednorazowego wgrania przez USB (strona wgrywania albo esptool) - przez sieć pudełko takiego obrazu nie przyjmie, żeby obcy podpisany obraz nie odciął właściciela od aktualizacji.
- **Anty-rollback:** każdy obraz ma numer bezpieczeństwa. Pudełko nie przyjmuje przez sieć obrazu z numerem niższym niż działający firmware ani niż najwyższy już potwierdzony („za niski numer bezpieczeństwa”, kod `version_too_old`); obraz bez numeru, np. starszy firmware, też odrzuca (`no_security_version`). Numer podnosi się w wydaniu, które poprawia błąd bezpieczeństwa - starszych, podatnych wersji nie da się wtedy wgrać przez sieć. Wgranie przez USB tej kontroli nie podlega. Numer widać w poleceniu `status` konsoli pudełka.
- **Klucz TLS** pudełko tworzy raz, przy pierwszym starcie, i zachowuje przez restart, aktualizację, zwolnienie i zmianę Wi-Fi. Gdy nie może odczytać albo zapisać certyfikatu, nie tworzy po cichu nowego klucza (zerwałoby to przypięcie w bramce), tylko wyłącza API HTTPS. Pudełko jest wtedy widoczne w sieci, ale nie odpowiada - panel pokazuje „widoczne w sieci, ale nie odpowiada przez HTTPS” i odsyła do polecenia `status` w konsoli szeregowej, gdzie jest przyczyna. Nowy klucz powstaje dopiero po `factory-reset yes` (potem trzeba przejąć pudełko ponownie).

## Pudełko Zigbee

**Polecamy ESP32-C5 z Wi-Fi 5 GHz.** Zigbee pracuje wtedy w osobnym paśmie 2,4 GHz. ESP32-C6 łączy się z Wi-Fi tylko na 2,4 GHz. [Jak sprawdzić pasmo w panelu](../instrukcja/zigbee.md#pudełko-zigbee-z-koordynatorem).

Ten sam szkielet pudełka (Wi-Fi, HTTPS z przypiętym certyfikatem, mDNS, przejęcie z odciskiem, aktualizacja z anty-rollbackiem) ma rodzaj **`zigbee-ncp`** (pliki `m2s-zigbee-ncp-<układ>.bin`): płytka jest **koordynatorem Zigbee** - stos Zigbee Espressifa na płytce prowadzi sieć, a bramka dostaje przez Wi-Fi gotowe wiadomości urządzeń. Pełny opis, włączenie i ponowne parowanie: [Zigbee](../instrukcja/zigbee.md#pudełko-zigbee-z-koordynatorem). Pierwsze uruchomienie na ESP32-C5 2026-12-18. Różnice w zakładce „Sieć” → „Radia”:

- zamiast roli w sieci Thread pudełko pokazuje sieć Zigbee (kanał, PAN ID, liczba sąsiadów) i stan połączenia z łącznikiem,
- przycisk **Użyj jako radio Zigbee** (i **Przestań używać jako radia Zigbee**) zamiast kreatora sieci Thread; bramka używa jednego pudełka Zigbee naraz,
- pudełka z siecią Zigbee nie da się przejąć - najpierw `unclaim yes` w konsoli (kasuje sieć; bramka wgra swoją kopię),
- aktualizacja przyjmuje tylko plik `m2s-zigbee-ncp-<układ>-ota.bin`. Przejście z pudełka z samym radiem na koordynator: wgranie kablem i ponowne przejęcie (obraz scalony kasuje Wi-Fi, przejęcie i certyfikat); bramka z pamiętanym pudełkiem sama zauważa nowy rodzaj, gdy zgłosi go przypięta sesja.

Pudełko Zigbee i pudełko Thread to dwie osobne płytki.

### Wycofane: pudełko z samym radiem (`zigbee-rcp`)

!!! warning "Wycofane z kreatora i strony wgrywania 2026-12-18"
    Przez Wi-Fi pudełko z samym radiem steruje urządzeniami zasilanymi z sieci, ale urządzeń na baterii nie da się przez nie sparować, łącze zrywało się przy parowaniu, a aktualizacja pudełka w trakcie pracy radia nie przechodziła. Zastępuje je pudełko z koordynatorem (wyżej). Istniejące instalacje działają dalej dla urządzeń zasilanych z sieci; opis niżej zostaje dla nich.

Firmware w rodzaju `zigbee-rcp` (pliki `m2s-zigbee-rcp-<układ>.bin`) robi z płytki **radio Zigbee w sieci Wi-Fi**: pudełko jest tylko radiem 802.15.4, a stos i sieć Zigbee zostają na serwerze, jak przy płytce przy USB. Wgranie, Wi-Fi, przejęcie z odciskiem, aktualizacja i bezpieczeństwo - jak wyżej. Różnice w zakładce „Sieć” → „Radia”:

- zamiast roli w sieci Thread pudełko pokazuje stan strumienia radia (połączony klient, liczba sesji, resetów radia) i kanał Wi-Fi,
- przycisk **Użyj jako radio Zigbee** (i **Przestań używać jako radia Zigbee**) zamiast kreatora sieci Thread; bramka używa jednego pudełka Zigbee naraz,
- aktualizacja przyjmuje tylko plik `m2s-zigbee-rcp-<układ>-ota.bin` - plik pudełka Thread zostanie odrzucony (i odwrotnie).

Po wybraniu pudełka trzeba jeszcze włączyć dodatek `docker-compose.zigbee-box.yml` - opis w [Zigbee](../instrukcja/zigbee.md#wycofane-pudełko-z-samym-radiem-zigbee-rcp).

## Bezpieczeństwo

- API pudełka działa wyłącznie po **HTTPS** z certyfikatem pudełka, który bramka przypina przy przejęciu. Kto podsłuchuje sieć lokalną (zna hasło Wi-Fi), widzi tylko szyfrogram - tokenu ani klucza sieci Thread nie odczyta. Kto podszywa się pod pudełko (ogłoszenie z jego identyfikatorem, przejęty adres IP, pośrednik z własnym certyfikatem), nie dostaje od bramki żadnego zapytania.
- **Zaufanie przy pierwszym kontakcie:** w chwili przejęcia bramka przyjmuje certyfikat urządzenia, które odpowiada pod adresem z ogłoszenia. Kto w tym momencie podszyje się w sieci lokalnej pod pudełko, dostanie token zamiast niego. Dlatego przejmuj pudełko, które właśnie podłączyłeś, a dla pewności porównaj odcisk z konsolą pudełka (wyżej). Prostego pośrednika, który przekazuje odpowiedzi pudełka pod własnym certyfikatem, bramka wykrywa sama i przerywa przejęcie.
- Przez 15 minut po starcie pudełka bez właściciela (z przyciskiem: po jego naciśnięciu) każdy w sieci lokalnej może je przejąć jako pierwszy. Skutek jest widoczny (bramka dostaje „pudełko ma innego właściciela”), a pudełko w oknie przejęcia nigdy nie ma sieci Thread (nowe, albo zwolnione - zwolnienie kasuje sieć).
- Ktoś w sieci lokalnej może zobaczyć, że pudełko istnieje (ogłoszenie, stan bez tokenu: nazwa sieci Thread, kanał, odcisk certyfikatu) i utrudniać jego pracę (zalewanie połączeniami, zakłócanie Wi-Fi). Nie może zmienić sieci Thread, wgrać firmware ani przekierować bramki.
- Fizyczny dostęp do pudełka to pełny dostęp: konsola szeregowa pozwala odczytać klucz sieci Thread i hasło Wi-Fi, a z pamięci flash da się odczytać klucz certyfikatu.
- Token jest w `config/radios.json` i w kopii zapasowej - chroń kopię jak dotąd. Bez podpisu obrazów (wyżej) token pozwala też wgrać dowolny firmware.

## Lista kontrolna pierwszego testu na sprzęcie

Do wykonania przy pierwszym uruchomieniu z prawdziwym pudełkiem (poza krokami z [listy firmware](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#pierwszy-test-na-płytce)):

1. Panel, zakładka „Sieć” → „Radia”: pudełko widoczne w ciągu ok. 30 s od podłączenia do Wi-Fi; układ, wersja, rola, Wi-Fi zgodne z konsolą pudełka (`status`).
2. Przejęcie: odcisk w okienku przejęcia = odcisk z konsoli pudełka (`status`); „przejęte”, plik `config/radios.json` z uprawnieniami 0600 i polem `cert_sha256`; token nie występuje w `/api/state`, `/api/radios` ani w zakładce „Ustawienia” → „Logi”. Czas przejęcia (uzgodnienie TLS na pudełku) do zanotowania.
3. Restart łącznika (`docker compose restart bridge`): pudełko nadal „przejęte”. Zmiana adresu IP pudełka (np. rezerwacja DHCP): bramka przechodzi na nowy adres sama (w dzienniku „nowy adres … ten sam certyfikat”). `factory-reset yes` w konsoli pudełka: panel pokazuje „inny certyfikat niż przy przejęciu”, ponowne przejęcie działa po wpisaniu nowego odcisku z konsoli.
4. Przejęcie drugą bramką albo po `unclaim yes` w konsoli: komunikaty z tabeli wyżej; po ponownym przejęciu „Wgraj sieć z kopii bramki” przywraca tę samą sieć.
5. Nowa sieć na pudełku (instalacja testowa): rola `leader`, dataset w kontrolerze (`server_info`), sparowanie gniazdka przez Bluetooth serwera, sterowanie z SUPLA.
6. Trasa: `m2s-bridge radio-status` i sekcja w panelu; na Raspberry Pi OS z NetworkManagerem przed poprawką i po niej (`ip -6 route` pokazuje prefiks OMR przez adres `fe80::` pudełka).
7. Przeniesienie z dongla na działającej instalacji: urządzenia odpowiadają bez ponownego parowania; `host/use-radio-box.sh` zatrzymuje `otbr`; po restarcie serwera `otbr` nie wraca, urządzenia działają; `--usb` przywraca dongle.
8. Mapa sieci: pudełko jako router graniczny z sąsiadami.
9. Kopia zapasowa: `data/otbr/dataset-active.txt` z datasetem z pudełka; odtworzenie na czystej instalacji i „Odtwórz z kopii”.
10. OTA z panelu: nowa wersja, a przy celowo zepsutym Wi-Fi powrót do poprzedniej.
11. Odłączenie zasilania pudełka na 3 minuty: ostrzeżenie „zniknęło z sieci” w panelu i w dzienniku, po powrocie „znów odpowiada”.
12. Stabilność: kilka godzin pracy, liczniki radia (ponowienia, błędy CCA) i czasy odpowiedzi gniazdka w porównaniu z donglem USB.
