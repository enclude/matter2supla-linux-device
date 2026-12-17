# Zigbee

Bramka może obsługiwać także urządzenia Zigbee: gniazdka, żarówki, czujniki. Kontrolerem sieci Zigbee jest sam łącznik (`bridge`) - parowanie, sterowanie, grupy i mapa sieci są w tym samym panelu co urządzenia Matter, bez Zigbee2MQTT ani innego programu. Urządzenie Zigbee dostaje w SUPLA kanał tego samego typu co odpowiadające mu urządzenie Matter (gniazdko - przekaźnik, żarówka z regulacją bieli - ściemniacz CCT itd.).

!!! warning "Stan sprawdzenia: żarówka na sprzęcie, reszta testami"
    Moduł Zigbee sprawdzony od początku do końca na sprzęcie 2026-12-17 z płytką ESP32-C5 (`ot_rcp` po USB, Ziggurat): sieć utworzona z panelu na kanale 12, przetrwała restarty, żarówka Adeo ZBEK-5 (biel regulowana) sparowana w ok. 4 s, kanał SUPLA utworzony, sterowanie z panelu, SUPLA Cloud i aplikacji działa, stan zwrotny po ok. 50-100 ms. Niesprawdzone: grupy, przejęcie sieci z Zigbee2MQTT, dongle Sonoff po USB, urządzenia na baterii (uśpione). Wcześniej na tym samym sprzęcie (Raspberry Pi, dodatek `docker-compose.zigbee-esp.yml`): skan zakłóceń, otwarcie sieci na 60 s, kopia w `host/backup.sh`, praca obok Thread i urządzeń Matter. Reszta jest sprawdzona testami jednostkowymi (atrapa sieci i urządzeń), testami z prawdziwymi bibliotekami `zha` i `zigpy` bez radia oraz wyrenderowaniem panelu na przykładowych danych. Ustawienia w urządzeniu ([niżej](#ustawienia-w-urządzeniu)) są sprawdzone tylko testami.

Zigbee jest dodatkiem: bez niego bramka działa jak dotąd, a gdy radio Zigbee nie odpowiada, część Matter pracuje normalnie (łącznik ponawia start radia w tle).

## Radio

Do wyboru są dwa rodzaje radia. Oba podłącza się do hosta przez USB; radio Zigbee to **osobne urządzenie** - radia Thread (`/dev/thread-rcp`) nie da się użyć jednocześnie do Zigbee.

| Radio | Dodatek | Stan |
| --- | --- | --- |
| dongle **Sonoff ZBDongle-P** (CC2652P, Z-Stack), radio `znp` | `docker-compose.zigbee-usb.yml` | wybór dla przechodzących z Zigbee2MQTT (ten sam dongle, przejęcie sieci); niesprawdzone z łącznikiem |
| dongle z układem Silicon Labs (np. ZBDongle-E), radio `ezsp` | `docker-compose.zigbee-usb.yml` z `M2S_ZIGBEE_RADIO=ezsp` | biblioteka jest w obrazie; niesprawdzone |
| druga płytka **ESP32-C5 albo ESP32-C6** z tym samym firmware `ot_rcp` co radio Thread, stos radiowy [Ziggurat](https://github.com/zigpy/ziggurat) | `docker-compose.zigbee-esp.yml` | z łącznikiem sprawdzone na ESP32-C5 (2026-12-17): sieć, skan, otwarcie sieci, restart, parowanie i sterowanie żarówki |

Wariant z płytką ESP dodaje do stosu dwie małe usługi:

- `zigbee-serial` - udostępnia port szeregowy płytki jako gniazdo TCP `127.0.0.1:6638` (polecenie `m2s-bridge serial-tcp` z obrazu łącznika). Płytki z mostkiem CH340/CH343 przy zwykłym otwarciu portu restartują się, a nawet wchodzą w tryb programowania; ta usługa otwiera port bez ruszania linii DTR/RTS i raz resetuje radio,
- `ziggurat` - serwer Ziggurat (obraz `ghcr.io/zigpy/ziggurat-addon:0.5.1`). To tylko stos radiowy Zigbee nad radiem 802.15.4: nie ma własnej bazy urządzeń, panelu ani logiki - sieć, urządzenia, grupy i kopia są w łączniku. Serwer nie przechowuje stanu; przy każdym starcie łącznik wgrywa do niego sieć ze swojej bazy.

Firmware płytki wgrywa się tak samo jak dla radia Thread: [Radio Thread](../pierwsze-kroki/radio.md) albo [strona wgrywania](https://matter2supla.zjawa.tech/#zigbee) (wybór „Radio Zigbee po USB” - ten sam obraz `ot_rcp`, inna nazwa w okienku wgrywania).

## Instalacja

1. Podłącz radio Zigbee do hosta (port USB 2.0, najlepiej przez przedłużacz - z dala od portów USB 3.0 i routera Wi-Fi).
2. Ustaw stałą nazwę portu regułą udev według [`host/99-zigbee.rules.example`](https://github.com/enclude/matter2supla-linux-device/blob/main/host/99-zigbee.rules.example):
    - dongle Sonoff: `/dev/zigbee`, reguła po nazwie produktu (nie po numerze seryjnym),
    - płytka ESP: `/dev/zigbee-rcp`. Dwie **jednakowe** płytki (Thread i Zigbee) różnią się tylko gniazdem USB - wtedy obie reguły (`thread-rcp` i `zigbee-rcp`) pisze się po ścieżce gniazda (`ID_PATH`), a regułę `99-thread-rcp.rules` po identyfikatorach usuwa. Zamiana gniazd zamienia wtedy role płytek.
    - zamiast reguły można wpisać w `.env` stałą ścieżkę z `/dev/serial/by-id/`, np. `ZIGBEE_RCP_DEVICE=/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` - gdy płytki mają różne mostki USB (np. Zigbee na CH340, Thread na CH343). Mostek CH340 nie ma numeru seryjnego, więc ta nazwa jest jednoznaczna tylko przy jednej takiej płytce. Stara reguła `99-thread-rcp.rules` dla CH340 (`1a86:7523`) nie przeszkadza, dopóki `RCP_DEVICE` nie wskazuje `/dev/thread-rcp`.
3. Dopisz dodatek do `COMPOSE_FILE` w `.env`, np.:

    ```bash
    COMPOSE_FILE=docker-compose.yml:docker-compose.bluetooth.yml:docker-compose.zigbee-usb.yml
    ```

4. Uruchom stos: `docker compose up -d`.

Przy nowej instalacji kroki 2-3 wykona `sudo ./host/install.sh --zigbee=usb` (reguła dla Sonoff ZBDongle-P) albo `--zigbee=esp` (wymaga gotowych reguł obu płytek). Skrypt na istniejącej instalacji tylko dopisuje dodatek do `COMPOSE_FILE`.

Dane sieci Zigbee są w `data/zigbee/`: baza `zigbee.db` (sieć, urządzenia, grupy) i `coordinator_backup.json` (kopia sieci w formacie Open Coordinator Backup, odświeżana co 6 godzin i po zmianie kanału). Oba pliki zawierają klucz sieci.

## Pierwsze uruchomienie: przejęcie sieci albo nowa sieć

Przy pierwszym starcie łącznik nie uruchamia radia, tylko czeka na wybór w zakładce „Parowanie”, w sekcji „Sieć Zigbee”:

![Kreator sieci Zigbee (przykładowe dane)](../img/panel-zigbee-kreator.png)

### Przejęcie sieci z Zigbee2MQTT

Urządzenia zostają w dotychczasowej sieci - bez ponownego parowania, o ile przejęcie się uda.

1. **Zatrzymaj Zigbee2MQTT** i nie uruchamiaj go ponownie z tym samym radiem. Dwa koordynatory z tą samą siecią psują ją obu.
2. Skopiuj z katalogu danych Zigbee2MQTT plik `coordinator_backup.json` (Zigbee2MQTT zapisuje go sam). Opcjonalnie także `configuration.yaml` albo `devices.yaml` - z nich łącznik weźmie tylko nazwy urządzeń (`friendly_name`); hasła i klucze z tych plików nie są czytane ani zapisywane.
3. Przełóż dongle do hosta bramki (albo zostaw, jeśli to ten sam komputer) i w panelu wybierz „Przejęcie sieci z Zigbee2MQTT”, wskaż pliki, „Przejmij sieć”.

Łącznik sprawdza plik (format, klucz sieci, kanał, PAN), zapisuje sieć do radia i uruchamia ją. Nazwy z Zigbee2MQTT stają się nazwami lokalnymi urządzeń w panelu (nie nadpisują nazw nadanych wcześniej w panelu) i nazwami początkowymi kanałów SUPLA.

!!! warning "Przejęcie sieci to metoda nieoficjalna"
    Zwykle urządzenia zasilane z sieci odzywają się w ciągu kilku minut, a urządzenia na baterii po swoim pierwszym raporcie (czasem po naciśnięciu przycisku). Część urządzeń - zwłaszcza na baterii albo z nietypowym oprogramowaniem - może wymagać ponownego parowania. Przed przejęciem zrób kopię katalogu danych Zigbee2MQTT; powrót do niego jest możliwy, dopóki łącznik nie zmieni sieci (np. kanału).

### Nowa sieć

„Nowa sieć Zigbee” tworzy sieć z losowym kluczem i PAN na wybranym kanale. Urządzenia z innej sieci trzeba zresetować i sparować od nowa.

**Kanał** wybiera się świadomie: Zigbee i Wi-Fi 2,4 GHz dzielą pasmo. Kanały 15, 20 i 25 najmniej kolidują z kanałami Wi-Fi 1, 6 i 11; kanał 26 nie wszędzie jest dobrze obsługiwany przez urządzenia. Domyślną propozycję w kreatorze ustawia `M2S_ZIGBEE_CHANNEL` w `.env`.

## Parowanie

Gdy sieć działa, sekcja pokazuje stan w jednym wierszu (kanał, liczba urządzeń); radio, PAN ID, adres koordynatora i czas kopii sieci są pod „Szczegóły sieci”.

![Sekcja „Sieć Zigbee” (przykładowe dane)](../img/panel-zigbee.png)

1. W sekcji „Sieć Zigbee” rozwiń „Opcje”, wpisz opcjonalnie nazwę i wybierz, co ma się stać po sparowaniu - te same możliwości co przy parowaniu Matter: osobny kanał SUPLA, do grupy świateł, bez kanału SUPLA.
2. „Otwórz sieć na 60 s”, potem wprowadź urządzenie w tryb parowania według jego instrukcji (zwykle przytrzymanie przycisku albo kilkukrotne włączenie i wyłączenie zasilania).
3. Lista „Ostatnio dołączały” pokazuje postęp: dołącza, rozpoznawanie, gotowe. Rozpoznanie trwa zwykle kilkanaście sekund; urządzenie na baterii trzeba czasem budzić przyciskiem.

Kanał SUPLA powstaje dopiero wtedy, gdy rodzaj urządzenia jest pewny (kanału nie da się później zmienić). Urządzenie nieobsługiwane zostaje w sieci bez kanału, na liście [Urządzenia bez kanału](kanaly.md#urządzenia-bez-kanału), z przyciskiem „Diagnostyka”. Gdy w oknie parowania dołączy kilka urządzeń, wybór i nazwa (z kolejnym numerem) dotyczą wszystkich.

W zakładce „Kanały” urządzenia Zigbee mają oznaczenie **Zigbee**, a w szczegółach adres IEEE zamiast numeru węzła Matter:

![Kanał gniazdka Zigbee ze szczegółami (przykładowe dane)](../img/panel-kanaly-zigbee.png)

Wszystko inne działa jak dla urządzeń Matter: nazwy, „Znajdź” (klaster Identify), odłączenie i zamiana pod kanałem, wykresy energii. Urządzenie Zigbee po resecie i ponownym parowaniu rozpoznaje się samo - po stałym adresie IEEE - i zostaje na swoich kanałach. Kanał odłączony wcześniej w panelu podłącza się z powrotem ręcznie („Podłącz urządzenie” w szczegółach kanału).

**Usuń z sieci Zigbee** (na liście urządzeń bez kanału albo przy odłączaniu) wysyła do urządzenia polecenie opuszczenia sieci i usuwa je z bazy łącznika. Żeby użyć go ponownie, trzeba je sparować od nowa. Kanał SUPLA odłączonego urządzenia zostaje (offline), jak przy każdym odłączeniu.

## Szczegóły urządzenia Zigbee

W szczegółach kanału (zakładka „Kanały”, przycisk „Szczegóły”) urządzenie Zigbee ma, podobnie jak w Zigbee2MQTT:

- **Sieć Zigbee** - adres sieciowy (NWK), LQI i RSSI ostatniej ramki od urządzenia;
- **Rola i zasilanie** - router albo urządzenie końcowe, zasilanie sieciowe albo bateryjne; kod producenta i nazwa quirka `zha-quirks`, jeśli urządzenie go ma;
- **Ostatnio widziane** - także dla urządzenia dostępnego (czas ostatniego komunikatu);
- **Endpointy i klastry** (rozwijane) - klastry wejściowe i wyjściowe każdego endpointu;
- **Rozpoznaj ponownie** - odczyt opisu urządzenia, powiązania, raportowanie i atrybuty od nowa (jak „Interview” / „Reconfigure” w Zigbee2MQTT), do 2 minut. Przydaje się, gdy urządzenie po aktualizacji firmware albo nieudanym parowaniu nie raportuje stanu. Urządzenie na baterii trzeba obudzić tuż przed. Kanał SUPLA się nie zmienia. Przycisk jest też na liście urządzeń bez kanału.

## Ustawienia w urządzeniu

Zachowanie po powrocie zasilania, jasność po włączeniu i czas włączania ustawia się w szczegółach kanału, tak samo dla Zigbee i Matter - opis: [Ustawienia w urządzeniu](kanaly.md#ustawienia-w-urządzeniu). Dla Zigbee to standardowe atrybuty ZCL (On/Off `0x4003`, Level Control `0x0010`, `0x0011`, `0x4000`, Color Control `0x4010`), zapisywane wprost i potwierdzane odczytem. Przycisk **Odczytaj z urządzenia** pyta urządzenie o wszystkie te atrybuty - także o te, których łącznik jeszcze nie zna; których urządzenie nie ma, znikają z listy. Ustawienia producentów zapisane we własnych atrybutach (np. „power on state” w gniazdkach Tuya, opcje Aqara) nie są obsługiwane.

## Grupy świateł

Grupa świateł może łączyć żarówki Matter i Zigbee tego samego rodzaju (np. z regulacją bieli). Dla członków Zigbee łącznik zakłada dodatkowo **natywną grupę Zigbee** (nazwa `m2s:<nazwa grupy>`), więc gdy w grupie są co najmniej dwie żarówki Zigbee, dostają jedną ramkę grupową i reagują razem. Żarówki Matter dostają polecenie osobno, jak dotąd. Opis grup: [Grupy świateł](kanaly.md#grupy-świateł).

Sam ściemniacz Zigbee (bez regulacji bieli, typ `light_dimmer`) dostaje kanał „ściemniacz”, ale nie ma jeszcze rodzaju grupy dla takich świateł.

## Kanał radiowy i zakłócenia

W sekcji „Kanał radiowy i zakłócenia”:

- **Skanuj zakłócenia** - pomiar energii na kanałach 11-26 (kilka sekund, sieć działa dalej). Niższa wartość = ciszej; najcichsze kanały są zaznaczone na zielono, bieżący obwódką.
- **Przenieś sieć na ten kanał** - urządzenia dostają polecenie zmiany kanału. Urządzenia na baterii przechodzą dopiero po obudzeniu, część może wymagać ponownego parowania. Po zmianie łącznik od razu zapisuje kopię sieci.

Gdy radio nie może nadać ramki (np. silne Wi-Fi albo mikrofalówka w pobliżu - błąd „kanał radiowy zakłócony”), polecenie kończy się błędem w panelu, a ostatnie błędy nadawania są na liście „Błędy nadawania Zigbee”. W próbie na sprzęcie silne zakłócenia przy hoście czasem uniemożliwiały pracę na kanałach 14-26 - warto zacząć od skanu.

## Mapa sieci

Zakładka „Mapa sieci” ma przełącznik **Thread (Matter) / Zigbee**. Mapa Zigbee pokazuje koordynator, routery (urządzenia zasilane z sieci) i urządzenia na baterii pod ich rodzicem, z jakością łączy 0-3 wyliczoną z LQI (0-255) z tablic sąsiadów. „Odśwież” pyta tylko koordynator i routery - urządzeń na baterii nie budzi. Opis rysunku: [Mapa sieci](mapa-sieci.md).

![Mapa sieci Zigbee (przykładowe dane)](../img/panel-mapa-zigbee.png)

## Dostępność

Urządzenie Zigbee bez znaku życia przechodzi w stan „niedostępne”, a jego kanał w SUPLA w offline: urządzenie zasilane z sieci po 10 minutach, na baterii po 6 godzinach (zmienne `M2S_ZIGBEE_MAINS_TIMEOUT` i `M2S_ZIGBEE_BATTERY_TIMEOUT` w sekundach). Kanały czujników (`...Parsed`) - tak jak dla Matter - nie przechodzą w offline, tylko pokazują brak pomiaru ([Dostępność](../informacje/jak-to-dziala.md#dostępność-offline)).

## Kopia zapasowa

`host/backup.sh` zapisuje `data/zigbee/` razem z resztą `data/`; bazę `zigbee.db` kopiuje przez działający łącznik (`m2s-bridge zigbee-backup`), bez zatrzymywania. Przy radiu ESP (Ziggurat) baza łącznika jest **jedynym** miejscem, gdzie zapisana jest sieć. Odtworzenie: [Kopia zapasowa](kopia-zapasowa.md).

## Ustawienia

Zmienne w `.env` (dodatki compose ustawiają radio i ścieżkę same):

| Zmienna | Znaczenie |
| --- | --- |
| `M2S_ZIGBEE_RADIO` | `znp`, `ezsp` (dodatek usb) albo `ziggurat` (dodatek esp); puste = Zigbee wyłączone |
| `M2S_ZIGBEE_CHANNEL` | kanał proponowany w kreatorze nowej sieci (11-26) |
| `ZIGBEE_DEVICE`, `ZIGBEE_RCP_DEVICE` | port radia na hoście, domyślnie `/dev/zigbee` i `/dev/zigbee-rcp` |
| `M2S_ZIGBEE_MAINS_TIMEOUT`, `M2S_ZIGBEE_BATTERY_TIMEOUT` | czas bez znaku życia do stanu „niedostępne” (s), domyślnie 600 i 21600 |

## Licencje bibliotek Zigbee

Obraz łącznika zawiera biblioteki `zha`, `zha-quirks` i `zigpy-ziggurat` (Apache-2.0) oraz `zigpy`, `zigpy-znp` i `bellows` (GPL-3.0). Obraz jako całość podlega więc w praktyce GPL-3.0; pliki tego projektu zostają na licencji GPL-2.0-or-later. Serwer Ziggurat (Apache-2.0) jest osobnym, niezmienionym obrazem.
