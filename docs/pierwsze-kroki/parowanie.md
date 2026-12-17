# Parowanie

Urządzenie Matter parujesz w panelu, kodem z naklejki albo zdjęciem kodu QR. Są trzy drogi; sprawdzona na sprzęcie jest pierwsza.

| Droga | Wymaga | Stan |
| --- | --- | --- |
| **Bezpośrednio do własnej sieci Thread** | Bluetooth w hoście, dataset Thread zapisany w kontrolerze | sprawdzone na RPi 4B (GRILLPLATS, KAJPLATS, czujniki IKEA, w tym MYGGSPRAY 2026-12-16) |
| **Bezpośrednio, Bluetooth telefonu** zamiast adaptera serwera ([niżej](#bluetooth-telefonu-zamiast-serwera)) | Chrome na Androidzie, panel po HTTPS, kontroler w trybie pośrednika | **niesprawdzone na telefonie** - napisane, sprawdzone testami z atrapą kontrolera i stroną w Chromium bez okna |
| **Urządzenie Matter na Wi-Fi** (np. Sonoff MINI-RBS) | Bluetooth w hoście, sieć Wi-Fi zapisana w panelu ([niżej](#urządzenia-matter-na-wi-fi)) | **niesprawdzone na sprzęcie** - napisane; polecenie kontrolera sprawdzone na uruchomionym lokalnie kontrolerze bez radia |
| **Urządzenie jest już w sieci** (udostępnione z innej aplikacji, np. IKEA) | kod wygenerowany w tamtej aplikacji | **niesprawdzone**; urządzenie zostaje w sieci Thread tamtego huba, dongle nie bierze udziału |

## Przed pierwszym parowaniem

Bramka musi mieć konto SUPLA, dataset Thread w kontrolerze i Bluetooth: sprawdzisz to w [Pierwsze uruchomienie, krok 4](pierwsze-uruchomienie.md#4-sprawdź-gotowość-do-parowania). Bez konta SUPLA kanał nie powstanie do czasu jego zapisania ([krok 3](pierwsze-uruchomienie.md#3-wpisz-konto-supla)).

## Tryb parowania urządzenia

Urządzenie musi być w trybie parowania i **nie może być sparowane z innym systemem** (wtedy najpierw reset fabryczny), a podczas parowania powinno znajdować się blisko hosta - Bluetooth ma mały zasięg.

**IKEA GRILLPLATS** (wg instrukcji IKEA):

- reset: przytrzymanie przycisku ON/OFF przez ok. 10 s;
- po włożeniu do gniazdka urządzenie jest w trybie parowania przez 15 minut (w części wersji dopiero po naciśnięciu ON/OFF).

Dla innych urządzeń sposób wejścia w tryb parowania i resetu podaje instrukcja producenta.

## Parowanie w panelu

![Parowanie w toku (przykładowe dane)](../img/panel-parowanie-trwa.png)

1. Otwórz panel i przejdź do zakładki „Parowanie”.

   ![Panel WWW - parowanie](../img/panel-parowanie.png)
2. Podaj kod: wpisz `MT:…` / kod numeryczny albo użyj „Zrób zdjęcie kodu QR” (telefon; panel musi być dostępny z LAN: [Panel WWW](../instrukcja/panel.md#z-sieci-lan---z-hasłem)). Kod QR jest na naklejce urządzenia.
3. Opcjonalnie wpisz **„Nazwa”** (np. „Lampa salon”) - [niżej](#pole-nazwa).
4. Pole „Urządzenie jest już w sieci…” zostaw **odznaczone** (parowanie przez Bluetooth).
5. Wybierz w polu „Po sparowaniu”, co ma się stać z urządzeniem: osobny kanał SUPLA (domyślnie), dodanie światła do [grupy świateł](../instrukcja/kanaly.md#grupy-świateł), roleta na dwóch przekaźnikach, brak kanału albo zastąpienie urządzenia w istniejącym kanale ([niżej](#zamiana-urządzenia-i-ponowne-parowanie)). Kanał SUPLA jest trwały, więc światło przeznaczone tylko do grupy i podwójny przekaźnik sterujący roletą trzeba wskazać tu, przed parowaniem - z domyślnym wyborem każdy przekaźnik dostanie własny kanał i rolety z nich już nie będzie. Urządzenie sparowane „bez kanału” można zamienić w roletę później, z listy urządzeń bez kanału ([roleta na dwóch przekaźnikach](../informacje/urzadzenia.md#roleta-na-dwóch-przekaźnikach)).
6. „Sparuj”. Parowanie trwa do kilku minut (limit: 5 minut); wynik pojawi się pod formularzem.

Po udanym parowaniu urządzenie obsługiwanego typu samo pojawia się w „Kanały SUPLA”, a `supla-device` restartuje się z nową konfiguracją. Sprawdź działanie przyciskami Włącz/Wyłącz, potem ustaw funkcję kanału w SUPLA Cloud.

### Pole „Nazwa”

Pole jest opcjonalne (do 100 znaków, jak przy zmianie nazwy w panelu; spacje na początku i końcu są obcinane). Wpisana nazwa staje się lokalną nazwą nowych kanałów, a przez to ich **nazwą początkową w SUPLA** - serwer SUPLA ustawia ją tylko kanałowi, który nie ma jeszcze nazwy, czyli przy jego pierwszej rejestracji ([nazwy są lokalne](../instrukcja/kanaly.md#nazwy-kanałów)):

- gniazdko lub przekaźnik dostaje samą nazwę, a jego licznik energii tę nazwę z dopiskiem „licznik” (tak samo jak przy późniejszej zmianie nazwy gniazdka);
- kolejne przekaźniki, światła i rolety tego samego urządzenia dostają numer: „Garaż”, „Garaż 2”;
- czujnik dający kilka kanałów (np. ALPSTUGA) - nazwę z dopiskiem rodzaju, jak dotąd z nazwą modelu (temperatura i wilgotność, CO2, PM2.5); pojedynczy czujnik - samą nazwę;
- roleta na dwóch przekaźnikach - samą nazwę;
- światło dodawane do grupy albo urządzenie „bez kanału SUPLA” - nazwę lokalną w panelu (grupa zachowuje swoją nazwę); gdy urządzenie dostanie później własny kanał, kanał przejmie tę nazwę.

Puste pole: kanały dostają nazwę z modelu urządzenia, jak dotąd. Kanały nowego urządzenia powstają dopiero po zapisaniu nazwy, więc nazwa trafia do SUPLA już przy pierwszej rejestracji. Nazwę zmienia się potem w panelu; kanału, który już jest w SUPLA, to nie przemianuje - wtedy zmień nazwę w aplikacji SUPLA.

**Stan:** napisane i sprawdzone testami jednostkowymi oraz wyglądem formularza; na prawdziwym parowaniu i w SUPLA niesprawdzone.

## Bluetooth telefonu zamiast serwera

Serwer nie musi mieć Bluetootha: radiem przy parowaniu może być telefon z Androidem, na którym otwarty jest panel. Kontroler (`matterjs-server`) działa wtedy jako pośrednik Bluetooth i zleca operacje stronie panelu w Chrome (Web Bluetooth), a łącznik przekazuje je przez zalogowaną sesję panelu. Sieć Thread i Wi-Fi przekazuje urządzeniu kontroler, jak zwykle. Szczegóły techniczne: [Bluetooth telefonu: protokół i projekt](../dla-rozwijajacych/ble-przez-telefon.md).

**Stan: niesprawdzone na telefonie i z prawdziwym urządzeniem.** Sprawdzone tylko testami: atrapa kontrolera z poleceniami w kolejności jak przy prawdziwym parowaniu i strona panelu w Chromium bez okna z atrapą Web Bluetooth.

Wymagania:

- Chrome na Androidzie (iPhone i Firefox nie mają Web Bluetooth);
- panel otwarty po `https://` ([Panel WWW, HTTPS](../instrukcja/panel.md#https)) - przeglądarka udostępnia Bluetooth tylko bezpiecznym stronom;
- kontroler w trybie pośrednika: w `.env` `COMPOSE_FILE=docker-compose.yml:docker-compose.ble-proxy.yml` **zamiast** `docker-compose.bluetooth.yml` i `docker compose up -d`. Kontroler nie używa naraz pośrednika i Bluetootha serwera - w tym trybie adapter serwera jest nieużywany. Powrót: z powrotem `docker-compose.bluetooth.yml` w `COMPOSE_FILE` i `docker compose up -d`. Sparowane urządzenia zostają w obu przypadkach.

Parowanie: zakładka „Parowanie” pokazuje „Bluetooth: ten telefon”. Wpisz kod (albo zrób zdjęcie kodu QR), „Sparuj”, a w oknie Chrome wybierz urządzenie - często jako „Nieznane urządzenie” albo bez nazwy; to, które właśnie włączyłeś do prądu, zwykle jest na górze listy (najsilniejszy sygnał). Trzymaj telefon przy urządzeniu, nie wygaszaj ekranu (panel prosi o blokadę wygaszania) i nie przełączaj aplikacji do końca parowania. Pole „Na liście pokaż tylko urządzenia ogłaszające usługę Matter” zawęża listę - jeśli po jego zaznaczeniu urządzenia nie ma, odznacz je (część urządzeń nie podaje usługi w ogłoszeniu w formie, którą Chrome filtruje).

Panel parowania przez telefon prowadzi jedna osoba naraz; druga dostaje komunikat, że parowanie trwa.

### Pierwszy test na telefonie (lista dla właściciela)

Po kolei; przy każdym kroku zapisz „działa” albo dokładny komunikat. Kroki 1-3 trwają ok. 2 minuty i nie wymagają zmiany trybu kontrolera.

1. **Próba bez instalowania urzędu.** Na telefonie otwórz `http://<adres-rpi>:8099` - ma przekierować na `https://`. Chrome pokaże ostrzeżenie o certyfikacie: Zaawansowane → Przejdź do strony. Zaloguj się.
2. Zakładka „Parowanie” → „Bluetooth tego telefonu - diagnostyka”: zanotuj wszystkie wiersze (bezpieczne połączenie, Web Bluetooth, Bluetooth włączony, watchAdvertisements, maxWriteWithoutResponseSize, Wake Lock).
3. „Próba Bluetooth”: czy pojawia się okno wyboru urządzeń? Wybierz urządzenie IKEA po resecie fabrycznym (w trybie parowania): czy wynik pokazuje `gatt: połączono`, `matter_service: jest (FFF6)` i jaką liczbę `max_write`? Wynik jest też w zakładce „Logi” (dziennik łącznika, „bluetooth telefonu: próba”). **To odpowiada na pytanie, czy Chrome pozwala na Web Bluetooth na stronie z klikniętym ostrzeżeniem certyfikatu.**
4. Jeśli w kroku 3 okna wyboru nie było: zainstaluj certyfikat urzędu bramki (System → HTTPS i certyfikat, porównaj odcisk z `docker compose logs bridge | grep odcisk`), otwórz panel ponownie (bez ostrzeżenia) i powtórz krok 3.
5. Przełącz kontroler w tryb pośrednika (`docker-compose.ble-proxy.yml` w `COMPOSE_FILE`, `docker compose up -d`). W panelu „Parowanie” ma być „Bluetooth: ten telefon”, a w diagnostyce „Kontroler w trybie pośrednika: tak”.
6. Sparuj urządzenie (zresetowane gniazdko albo żarówka IKEA) z telefonu, telefon blisko urządzenia. Obserwuj komunikaty pod formularzem i zakładkę „Logi” (łącznik: „bluetooth telefonu: kontroler zleca …”, kontroler: „commissioning step”). Zanotuj czas parowania i to, czy lista w oknie wyboru była czytelna (nazwa urządzenia, ile innych urządzeń).
7. Powtórz z zaznaczonym „Na liście pokaż tylko urządzenia ogłaszające usługę Matter” - czy urządzenie jest na liście?
8. W trakcie drugiego parowania wygaś ekran na kilka sekund: czy parowanie przetrwało, jaki komunikat?
9. Na koniec wróć do Bluetootha serwera (`docker-compose.bluetooth.yml`) albo zostaw tryb telefonu - decyzja po teście. Jeśli urząd był instalowany tylko na próbę: usuń go z telefonu (Zaufane dane logowania → Użytkownik).

## Zamiana urządzenia i ponowne parowanie

**Nowe urządzenie w miejsce starego** (np. zepsutego gniazdka): w polu „Po sparowaniu” wybierz „Zastąp urządzenie w kanale N” albo - dla kanału wcześniej odłączonego - „Podłącz do odłączonego kanału N”. Po sparowaniu nowe urządzenie przejmuje wszystkie kanały i miejsca w grupach starego, a numery, nazwy i historia w SUPLA zostają. Rodzaj musi się zgadzać (przekaźnik za przekaźnik, światło za takie samo światło, czujnik za taki sam czujnik, roleta za roletę); licznik energii przechodzi, gdy nowe gniazdko go ma, a inaczej zostaje odłączony. Gdy rodzaj się nie zgadza, nic się nie zmienia, a nowe urządzenie zostaje sparowane bez kanału (komunikat pod formularzem). Pole „Nazwa” jest wtedy pomijane - kanały mają już nazwy. Urządzenie sparowane wcześniej bez kanału podpina się tak samo, bez parowania: [Zamiana i odłączanie urządzeń](../instrukcja/kanaly.md#zamiana-i-odłączanie-urządzeń).

**To samo urządzenie sparowane ponownie** (po resecie fabrycznym, zwykłym „Sparuj”): łącznik rozpoznaje je po certyfikacie urządzenia i samo przejmuje swoje dawne kanały, nazwy i miejsca w grupach; komunikat: „To urządzenie było już sparowane jako węzeł N: przejęło swoje dotychczasowe kanały…”. Nowe kanały nie powstają, a wybór z pola „Po sparowaniu” i „Nazwa” są pomijane. Stary numer węzła łącznik usuwa z kontrolera. Działa to tylko dla urządzenia, którego certyfikat łącznik zdążył wcześniej odczytać (w szczegółach kanału: „Po resecie i ponownym parowaniu: rozpozna się samo”) - urządzenia sparowane przed tą funkcją muszą być choć raz dostępne po aktualizacji łącznika. Gdy certyfikatu nie da się odczytać, urządzenie dostaje nowe kanały jak dotąd. Rozpoznanie działa także dla urządzenia sparowanego poza panelem (np. z wiersza poleceń).

Szczegóły i zasady: [Kanały: zamiana i odłączanie](../instrukcja/kanaly.md#zasady-zamiany-i-odłączania).

**Stan:** napisane i sprawdzone testami jednostkowymi; na prawdziwym parowaniu i w SUPLA niesprawdzone. Odczyt certyfikatu z urządzeń IKEA nie był jeszcze próbowany.

## Urządzenia Matter na Wi-Fi

Urządzenia Matter na Wi-Fi (np. moduł rolet Sonoff MINI-RBS) paruje się przez Bluetooth tak samo jak urządzenia Thread, ale w trakcie parowania kontroler musi przekazać im nazwę i hasło sieci Wi-Fi. Dlatego przed pierwszym takim parowaniem:

1. W zakładce „Parowanie” rozwiń „Sieć Wi-Fi dla urządzeń Matter over Wi-Fi”, wpisz nazwę sieci (SSID) i hasło, „Zapisz sieć Wi-Fi”. Łącznik zapisuje je u siebie i od razu przekazuje kontrolerowi Matter; później przekazuje je po każdym swoim uruchomieniu i zawsze, gdy kontroler ich nie ma (np. po odtworzeniu kontrolera od zera).
2. Paruj jak zwykle (kod, „Sparuj”), z odznaczonym „Urządzenie jest już w sieci…”.

Wymagania:

- **Bluetooth w hoście** jest potrzebny jak przy urządzeniach Thread - przez niego idzie parowanie. Kontroler przekazuje sieć Wi-Fi tylko przy parowaniu przez Bluetooth; przy „Urządzenie jest już w sieci” jej nie używa.
- **Sieć 2,4 GHz** - te urządzenia zwykle nie obsługują 5 GHz. Sieci otwarte (bez hasła) nie są obsługiwane; hasło ma 8-64 znaki.
- **Ta sama podsieć co serwer.** Po sparowaniu kontroler znajduje urządzenie przez mDNS i rozmawia z nim bezpośrednio po IPv6, więc urządzenie musi trafić do tej samej sieci lokalnej (podsieci) co host z łącznikiem. Sieć gości albo osobna sieć dla IoT za routerem zwykle to uniemożliwia.
- **Radio Thread nie jest potrzebne** - urządzenia Wi-Fi nie korzystają z dongla ani z `otbr`; można je parować także bez sieci Thread.

Zapisana sieć jest jedna (taka, jaką dostaje każde nowo parowane urządzenie Wi-Fi). Zmiana albo usunięcie sieci w panelu nie dotyczy urządzeń już sparowanych - zostają w sieci, którą dostały przy parowaniu. Hasła panel nie pokazuje: by zmienić samą nazwę sieci, trzeba wpisać hasło ponownie; zapis tej samej nazwy z pustym hasłem zostawia zapisane hasło.

Gdzie leżą dane: nazwa i hasło są w pliku `config/wifi.json` (uprawnienia 0600, poza repozytorium, w [kopii zapasowej](../instrukcja/kopia-zapasowa.md#co-zawiera-kopia)). Kontroler Matter trzyma własną kopię w `data/matter`. Hasło nie trafia do dziennika łącznika i nie wraca w żadnej odpowiedzi panelu ani kontrolera (panel dostaje tylko nazwę sieci i informację, że hasło jest zapisane); zakładka „Logi” wycina je także z dziennika kontrolera.

**Stan:** napisane i sprawdzone testami jednostkowymi; polecenia kontrolera (`set_wifi_credentials`, `remove_wifi_credentials`) sprawdzone na `matterjs-server` 1.6.1 uruchomionym lokalnie bez radia i bez Bluetootha. Parowanie prawdziwego urządzenia Wi-Fi z Linuksa niesprawdzone (moduł MINI-RBS działał z wersją ESP).

## Parowanie z wiersza poleceń

```bash
docker compose run --rm bridge commission
```

Polecenie zapyta o kod (dzięki temu kod nie trafia do historii powłoki). Wariant bez Bluetootha, dla urządzenia udostępnionego z innej aplikacji:

```bash
docker compose run --rm bridge commission --network-only
```

Sieć Wi-Fi dla urządzeń Matter na Wi-Fi (hasło zawsze z pytania, nie z wiersza poleceń):

```bash
docker compose run --rm bridge set-wifi-credentials NazwaSieci
docker compose run --rm bridge set-wifi-credentials --remove
```

Nazwę kanałów z wiersza poleceń ustawia się po parowaniu w panelu - `commission` nie ma pola nazwy.

## Ile to trwa i jak to śledzić

Udane parowanie przez Bluetooth trwa ok. 2 minut na urządzenie: dane idą małymi porcjami, a kroków jest kilkanaście (uwierzytelnienie kodem, sprawdzenie certyfikatów, przekazanie sieci Thread, ponowne połączenie już przez Thread). Postęp widać w panelu w zakładce „Logi” (źródło „Kontroler Matter”, filtr `commissioning step`).

![Panel WWW - logi](../img/panel-logi.png)

Jeśli urządzenie nie jest w trybie parowania, kontroler szuka go przez 3 minuty i dopiero wtedy zgłasza błąd. Po fabrycznym resecie urządzenie rozgłasza się pod nowym adresem Bluetooth; kontroler najpierw próbuje starego (w dzienniku „interface not found in proxy object”), a po chwili znajduje nowy - to nie jest błąd do naprawiania.

## Gdy parowanie się nie uda

Parowanie przez Bluetooth Raspberry Pi 4 bywa zawodne. W testach połączenie BLE z gniazdkiem udawało się w części prób (błąd `le-connection-abort-by-local`, kod HCI 0x3e); pierwsze parowanie nie powiodło się po trzech próbach kontrolera, drugie się udało. Żarówka sparowała się za pierwszym razem.

Co robić:

1. **Ponów.** Kliknij „Sparuj” jeszcze raz z tym samym kodem - to zwykle wystarcza.
2. Sprawdź, czy urządzenie jest nadal w trybie parowania (GRILLPLATS: 15 minut od włożenia do prądu). Jeśli nie - wyjmij i włóż ponownie albo zresetuj.
3. Zbliż urządzenie do Raspberry Pi na czas parowania.
4. Jeśli błąd brzmi „No commissionable device was discovered” przy każdej próbie - kontroler w ogóle nie widzi urządzenia przez Bluetooth: [Rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#no-commissionable-device-was-discovered).

Komunikat błędu jest w panelu oraz w logach: `docker compose logs bridge matter-server`.

## Sekrety

Kody parowania `MT:…`, dataset Thread i hasło sieci Wi-Fi są sekretami - nie zapisuj ich w repozytorium, zgłoszeniach ani zrzutach ekranu. Panel pokazuje wpisany kod parowania (także odczytany ze zdjęcia), żeby dało się go sprawdzić, ale nie zapisuje go ani nie wypisuje w dzienniku; dataset Thread i hasło Wi-Fi ukrywa jak hasła.
