# Parowanie urządzeń

Są trzy drogi. Sprawdzona na sprzęcie jest pierwsza.

| Droga | Wymaga | Stan |
| --- | --- | --- |
| **Bezpośrednio do własnej sieci Thread** | Bluetooth w hoście, dataset Thread zapisany w kontrolerze | sprawdzone na RPi 4B (GRILLPLATS, KAJPLATS) |
| **Urządzenie Matter na Wi-Fi** (np. Sonoff MINI-RBS) | Bluetooth w hoście, sieć Wi-Fi zapisana w panelu ([niżej](#urządzenia-matter-na-wi-fi)) | **niesprawdzone na sprzęcie** - napisane; polecenie kontrolera sprawdzone na uruchomionym lokalnie kontrolerze bez radia |
| **Urządzenie jest już w sieci** (udostępnione z innej aplikacji, np. IKEA) | kod wygenerowany w tamtej aplikacji | **niesprawdzone**; urządzenie zostaje w sieci Thread tamtego huba, dongle nie bierze udziału |

## Przed pierwszym parowaniem

Sprawdź w panelu (znaczniki w nagłówku) albo poleceniem:

![Panel WWW - widok całości](../img/panel.png)

```bash
docker compose run --rm bridge nodes
```

Pierwszy wiersz powinien zawierać `dataset Thread ustawiony: True` i `Bluetooth: True`. Jeśli nie:

- dataset - [instalacja, krok 10](instalacja.md#10-dataset-thread-dla-kontrolera);
- Bluetooth - [instalacja, kroki 5 i 7](instalacja.md#5-wi-fi-i-bluetooth) oraz [rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#kontroler-nie-ma-bluetootha).

Warto też mieć już wpisane konto SUPLA ([panel-www.md](../instrukcja/panel.md#konto-supla)) - bez niego kanał nie powstanie do czasu jego zapisania.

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
2. Podaj kod: wpisz `MT:…` / kod numeryczny albo użyj „Zrób zdjęcie kodu QR” (telefon; panel musi być dostępny z LAN - [panel-www.md](../instrukcja/panel.md#z-sieci-lan---z-hasłem)). Kod QR jest na naklejce urządzenia.
3. Opcjonalnie wpisz **„Nazwa”** (np. „Lampa salon”) - [niżej](#pole-nazwa).
4. Pole „Urządzenie jest już w sieci…” zostaw **odznaczone** (parowanie przez Bluetooth).
5. Wybierz w polu „Po sparowaniu”, co ma się stać z urządzeniem: osobny kanał SUPLA (domyślnie), dodanie światła do [grupy świateł](../instrukcja/panel.md#grupy-świateł), roleta na dwóch przekaźnikach, brak kanału albo zastąpienie urządzenia w istniejącym kanale ([niżej](#zamiana-urządzenia-i-ponowne-parowanie)). Kanał SUPLA jest trwały, więc światło przeznaczone tylko do grupy i podwójny przekaźnik sterujący roletą trzeba wskazać tu, przed parowaniem - z domyślnym wyborem każdy przekaźnik dostanie własny kanał i rolety z nich już nie będzie. Urządzenie sparowane „bez kanału” można zamienić w roletę później, z listy urządzeń bez kanału ([roleta na dwóch przekaźnikach](../informacje/jak-to-dziala.md#roleta-na-dwóch-przekaźnikach)).
6. „Sparuj”. Parowanie trwa do kilku minut (limit: 5 minut); wynik pojawi się pod formularzem.

Po udanym parowaniu urządzenie obsługiwanego typu samo pojawia się w „Kanały SUPLA”, a `supla-device` restartuje się z nową konfiguracją. Sprawdź działanie przyciskami Włącz/Wyłącz, potem ustaw funkcję kanału w SUPLA Cloud.

### Pole „Nazwa”

Pole jest opcjonalne (do 100 znaków, jak przy zmianie nazwy w panelu; spacje na początku i końcu są obcinane). Wpisana nazwa staje się lokalną nazwą nowych kanałów, a przez to ich **nazwą początkową w SUPLA** - serwer SUPLA ustawia ją tylko kanałowi, który nie ma jeszcze nazwy, czyli przy jego pierwszej rejestracji ([nazwy są lokalne](../instrukcja/panel.md#kanały-supla)):

- gniazdko lub przekaźnik dostaje samą nazwę, a jego licznik energii tę nazwę z dopiskiem „licznik” (tak samo jak przy późniejszej zmianie nazwy gniazdka);
- kolejne przekaźniki, światła i rolety tego samego urządzenia dostają numer: „Garaż”, „Garaż 2”;
- czujnik dający kilka kanałów (np. ALPSTUGA) - nazwę z dopiskiem rodzaju, jak dotąd z nazwą modelu (temperatura i wilgotność, CO2, PM2.5); pojedynczy czujnik - samą nazwę;
- roleta na dwóch przekaźnikach - samą nazwę;
- światło dodawane do grupy albo urządzenie „bez kanału SUPLA” - nazwę lokalną w panelu (grupa zachowuje swoją nazwę); gdy urządzenie dostanie później własny kanał, kanał przejmie tę nazwę.

Puste pole: kanały dostają nazwę z modelu urządzenia, jak dotąd. Kanały nowego urządzenia powstają dopiero po zapisaniu nazwy, więc nazwa trafia do SUPLA już przy pierwszej rejestracji. Nazwę zmienia się potem w panelu; kanału, który już jest w SUPLA, to nie przemianuje - wtedy zmień nazwę w aplikacji SUPLA.

**Stan:** napisane i sprawdzone testami jednostkowymi oraz wyglądem formularza; na prawdziwym parowaniu i w SUPLA niesprawdzone.

## Zamiana urządzenia i ponowne parowanie

**Nowe urządzenie w miejsce starego** (np. zepsutego gniazdka): w polu „Po sparowaniu” wybierz „Zastąp urządzenie w kanale N” albo - dla kanału wcześniej odłączonego - „Podłącz do odłączonego kanału N”. Po sparowaniu nowe urządzenie przejmuje wszystkie kanały i miejsca w grupach starego, a numery, nazwy i historia w SUPLA zostają. Rodzaj musi się zgadzać (przekaźnik za przekaźnik, światło za takie samo światło, czujnik za taki sam czujnik, roleta za roletę); licznik energii przechodzi, gdy nowe gniazdko go ma, a inaczej zostaje odłączony. Gdy rodzaj się nie zgadza, nic się nie zmienia, a nowe urządzenie zostaje sparowane bez kanału (komunikat pod formularzem). Pole „Nazwa” jest wtedy pomijane - kanały mają już nazwy. Urządzenie sparowane wcześniej bez kanału podpina się tak samo, bez parowania: [panel-www.md](../instrukcja/panel.md#zamiana-i-odłączanie-urządzeń).

**To samo urządzenie sparowane ponownie** (po resecie fabrycznym, zwykłym „Sparuj”): łącznik rozpoznaje je po certyfikacie urządzenia i samo przejmuje swoje dawne kanały, nazwy i miejsca w grupach; komunikat: „To urządzenie było już sparowane jako węzeł N: przejęło swoje dotychczasowe kanały…”. Nowe kanały nie powstają, a wybór z pola „Po sparowaniu” i „Nazwa” są pomijane. Stary numer węzła łącznik usuwa z kontrolera. Działa to tylko dla urządzenia, którego certyfikat łącznik zdążył wcześniej odczytać (w szczegółach kanału: „Po resecie i ponownym parowaniu: rozpozna się samo”) - urządzenia sparowane przed tą funkcją muszą być choć raz dostępne po aktualizacji łącznika. Gdy certyfikatu nie da się odczytać, urządzenie dostaje nowe kanały jak dotąd. Rozpoznanie działa także dla urządzenia sparowanego poza panelem (np. z wiersza poleceń).

Szczegóły i zasady: [jak-to-dziala.md](../informacje/jak-to-dziala.md#zamiana-i-odłączanie-urządzeń).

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
4. Jeśli błąd brzmi „No commissionable device was discovered” przy każdej próbie - kontroler w ogóle nie widzi urządzenia przez Bluetooth: [rozwiązywanie problemów](../instrukcja/rozwiazywanie-problemow.md#no-commissionable-device-was-discovered).

Komunikat błędu jest w panelu oraz w logach: `docker compose logs bridge matter-server`.

## Sekrety

Kody parowania `MT:…`, dataset Thread i hasło sieci Wi-Fi są sekretami - nie zapisuj ich w repozytorium, zgłoszeniach ani zrzutach ekranu. Panel pokazuje wpisany kod parowania (także odczytany ze zdjęcia), żeby dało się go sprawdzić, ale nie zapisuje go ani nie wypisuje w dzienniku; dataset Thread i hasło Wi-Fi ukrywa jak hasła.
