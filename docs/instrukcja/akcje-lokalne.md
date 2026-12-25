# Akcje lokalne: piloty i reguły

Zakładka „Automatyzacje” (na telefonie „Akcje”) łączy urządzenia ze sobą bez SUPLA Cloud: przycisk pilota zapala światło, czujnik ruchu włącza lampę na 2 minuty, czujnik zalania wyłącza pralkę, a spadek mocy gniazdka oznacza koniec prania. Akcje wykonuje sam łącznik na hoście, więc działają także bez Internetu. Zasady są przeniesione z bramki Matter2Supla na ESP32, z kilkoma rozszerzeniami (lista na końcu strony).

Odnośniki u góry zakładki prowadzą do sekcji „Piloty”, „Zmiana stanu”, „Progi pomiaru”, „Powiadomienia” i „Ostatnie zdarzenia”.

![Odnośniki do sekcji i lista pilotów w zakładce „Akcje” na telefonie](../img/panel-akcje-telefon.png){ width="390" }

**Stan sprawdzenia:** napisane i sprawdzone testami jednostkowymi na syntetycznych zdarzeniach oraz wyrenderowaniem panelu na przykładowych danych (zrzuty na tej stronie). Format zdarzeń przycisków Matter (`node_event`) sprawdzony w źródłach i w obrazie `matterjs-server` 1.6.1, a zdarzenia pilotów Zigbee - w bibliotece `zha` 2.5.2. Na Raspberry Pi z pudełkiem `zigbee-ncp` ESP32-C5 (2026-12-19) sprawdzone dochodzenie gestów pilota IKEA E1743 do panelu, także gdy rodzicem pilota jest żarówka. Wykonanie przypisanej akcji na prawdziwym urządzeniu oraz reguły z prawdziwymi czujnikami pozostają niesprawdzone.

## Piloty

![Piloty IKEA BILRESA i E1743 (przykładowe dane)](../img/panel-akcje.png)

**Ostatni gest** pokazuje gest odebrany od pilota i czas według zegara przeglądarki. Wpis odświeża się także podczas edycji przypisań. „Próba” wykonuje zapisaną akcję. Po restarcie łącznika pole czeka na kolejny gest.

Po przeniesieniu sieci z Zigbee2MQTT naciśnij krótko przycisk, żeby wybudzić pilot. Sam adres w kopii koordynatora nie pozwala określić modelu. Po odczytaniu modelu IKEA E1743 bramka pokazuje pięć gestów, nawet jeśli nie odebrała jeszcze żadnego z nich.

Pilot paruje się jak każde urządzenie - Matter (np. IKEA BILRESA) przez „Urządzenia”, Zigbee przez otwarcie sieci Zigbee. Pilot **nie dostaje kanału SUPLA**: w zakładce „Kanały” stoi na liście urządzeń bez kanału z dopiskiem „pilot” i odnośnikiem „Przypisz przyciski”.

- **Pilot Matter** (klaster Switch) pojawia się w zakładce „Automatyzacje” od razu po sparowaniu. Układ wynika z liczby przycisków: dwa przyciski to „przycisk podwójny (I / O)”, dziewięć (pilot z pokrętłem, np. BILRESA scroll wheel: trzy części po obrót w prawo, w lewo i naciśnięcie) to „pokrętło”, inna liczba to lista przycisków.
- **Pilot Zigbee** pojawia się zaraz po sparowaniu (urządzenie, które wysyła polecenia włącz/wyłącz, a samo nie jest światłem ani gniazdkiem), a najpóźniej po pierwszym naciśnięciu dowolnego przycisku. Gesty znanych pilotów (IKEA E1743: włącz, wyłącz, jaśniej i ciemniej - przytrzymanie, puszczenie) są do wyboru od razu; u innych każdy gest dopisuje się do listy, gdy go użyjesz (np. „włącz”, „jaśniej - przytrzymanie”, „scena 2”).

Gesty przycisku Matter:

| Gest | Kiedy |
| --- | --- |
| krótko | jedno krótkie naciśnięcie (po odczekaniu, czy nie będzie drugiego) |
| podwójnie | dwa szybkie naciśnięcia |
| przytrzymanie | przytrzymanie przycisku; akcje „jaśniej”, „ciemniej”, „cieplej”, „zimniej” powtarzają się co 0,4 s, najwyżej przez 10 s |
| puszczenie po przytrzymaniu | puszczenie przycisku po przytrzymaniu |

Pokrętło (osobno dla każdej z trzech części): obrót w prawo i w lewo (każdy ząbek to krok 4%), naciśnięcie, podwójne naciśnięcie, przytrzymanie i puszczenie.

W edytorze przypisań pokrętła BILRESA każdy z trzech kanałów ma własną kolumnę. Gesty w tym samym wierszu odpowiadają sobie. Na wąskim ekranie kanały są jeden pod drugim. Po wybraniu kanału celu pojawia się lista akcji. Przycisk „Próba” dotyczy zapisanej akcji.

Rozwiń „Przypisania”. Przy wybranym geście ustaw **Kanał celu**, **Akcję** i wartość procentową, jeśli akcja jej wymaga. Kliknij „Zapisz przypisania”. Lista akcji zależy od rodzaju kanału:

| Kanał | Akcje |
| --- | --- |
| gniazdko, przekaźnik, kanał wirtualny przełącznik | włącz, wyłącz, przełącz |
| światło, grupa świateł, ściemniacz | jak wyżej oraz jaśniej, ciemniej, pełna jasność, ustaw jasność (%), a dla świateł z regulacją bieli także cieplej, zimniej, następna biel (ciepła → neutralna → zimna) i ustaw biel (%) |
| roleta | otwórz, zamknij, stop, ustaw pozycję (%) |
| gniazdka, światła, rolety Matter | także „znajdź” (urządzenie mruga albo piszczy) |

„Jaśniej” i „ciemniej” zmieniają jasność o 10% (pokrętło o 4%) i nie schodzą poniżej 1%; „ciemniej” nie zapala zgaszonego światła. Szybkie kolejne naciśnięcia liczą od jasności zadanej poprzednim krokiem, nawet gdy światło jeszcze jej nie zgłosiło.

„Zapisane akcje w tabeli” pokazują gest, działanie i kanał docelowy. Przed skopiowaniem strony do Markdown, np. rozszerzeniem .MD This Page, otwórz tę tabelę i zwiń formularz przypisań.

Kliknięcie nazwy pilota zwija i rozwija jego opcje. Dostępność, bateria i ostatni gest pozostają widoczne. Przeglądarka zapamiętuje zwinięte piloty.

Pilot Zigbee bez własnej nazwy przejmuje nazwę urządzenia z bramki, np. z Zigbee2MQTT. Gdy jej nie ma, widać model. Nazwa nadana w „Zarządzaj pilotem” ma pierwszeństwo, a wyczyszczenie pola przywraca nazwę urządzenia.

W „Zarządzaj pilotem” zmienisz nazwę, skopiujesz przypisania z pilota o tym samym układzie lub usuniesz pilota z listy. Usunięcie kasuje przypisania, a urządzenie pozostaje w sieci Matter albo Zigbee. Wybierz „Przywróć” w sekcji „Pominięte piloty”, aby ponownie pokazać je na liście.

## Reguły czujników

W sekcji „Zmiana stanu kanału” wybierz „Dodaj regułę”. W panelu „Wyzwalacz” wybierz kanał źródłowy i jego zdarzenie. W panelu „Działanie” ustaw kanał celu i akcję. Po zapisie użyj przełącznika przy regule, aby ją włączyć albo wyłączyć. „Edytuj” otwiera tę samą konfigurację, a „Próba” zleca wykonanie akcji od razu.

![Reguły czujników: ruch zapala światło w nocy z wyłączeniem po 2 minutach, zalanie wyłącza pralkę (przykładowe dane)](../img/panel-reguly.png)

Reguła czujnika: **gdy kanał zgłosi zdarzenie, wykonaj akcję na innym kanale**. Źródłem może być każdy kanał dwustanowy: czujnik zalania (woda / sucho), ruchu (ruch / brak ruchu), otwarcia (zamknięte / otwarte), a także gniazdko, światło i kanał wirtualny (włączony / wyłączony).

„Dodatkowe warunki” zawierają trzy opcje.

- **Tylko gdy kanał** i **Stan kanału** - warunek sprawdzany w chwili zdarzenia, np. „tylko gdy kanał wirtualny Tryb nocny jest włączony”.
- **Tylko w godzinach** - okno godzinowe (niżej).
- **Wyłącz cel po (s)** - po wykonaniu akcji cel zostanie wyłączony po podanym czasie. Każde kolejne wyzwolenie liczy czas od nowa, a dopóki źródło trwa w stanie wyzwalającym (np. czujnik nadal widzi ruch), wyłączenie czeka. Akcja reguły nie może wtedy być „wyłącz”.

Zachowanie:

- **Po starcie łącznika nic się nie dzieje samo.** Pierwszy odczyt każdego kanału jest punktem odniesienia; reguła reaguje dopiero na zmianę.
- **Kanał niedostępny** nie wyzwala reguł. Po jego powrocie nowa wartość jest porównywana z ostatnią znaną, więc np. okno otwarte w czasie, gdy czujnik nie odpowiadał, wyzwoli regułę po powrocie.
- Zdarzenie poza oknem godzinowym albo przy niespełnionym warunku **przepada** - nie czeka na otwarcie okna.
- **Nieudana akcja** (urządzenie celu nie odpowiada) jest ponawiana co 5 s przez 2 minuty; zmiana stanu źródła anuluje ponawianie.
- **Ochrona przed pętlą:** reguły, które mogłyby wyzwalać się nawzajem w kółko (np. kanał wirtualny A włącza B, a B wyłącza A), są odrzucane przy zapisie. Reguła uruchomiona 20 razy w ciągu minuty jest wstrzymywana na 10 minut (wpis w „Ostatnich zdarzeniach”).

## Reguły progowe

![Reguła progowa: moc pralki poniżej 5 W przez 3 minuty (przykładowe dane)](../img/panel-progi.png)

W sekcji „Reguły progowe” wybierz „Dodaj regułę progową”. W „Wyzwalaczu” ustaw kanał, pomiar, próg i czas. W „Działaniu” wybierz kanał celu i akcję.

Reguła progowa: **gdy pomiar jest powyżej (albo poniżej) progu - opcjonalnie przez podaną liczbę minut - wykonaj akcję**. Pomiary: temperatura, wilgotność, CO2, PM2.5 oraz moc, napięcie i prąd z liczników.

- Reguła działa **raz na przekroczenie**. Następne zadziałanie jest możliwe dopiero, gdy wartość wróci za próg z zapasem (histereza): 0,5 °C dla temperatury, 2 punkty procentowe dla wilgotności, 50 ppm dla CO2, 2 µg/m³ dla PM2.5, 5% progu dla mocy (najmniej 1 W), 1% progu dla napięcia (najmniej 1 V), 5% progu dla prądu (najmniej 0,05 A).
- „Przez N minut” wymaga, żeby wartość była za progiem nieprzerwanie; brak danych z urządzenia przerywa odliczanie.
- Przekroczenie trwające już przy starcie łącznika (albo przy zapisie reguły) nie wyzwala akcji - trzeba najpierw wrócić za próg.
- Próg można wpisać z przecinkiem (`22,5`).

Przykład: „Pralka - licznik: moc czynna poniżej 5 W przez 3 min → Tryb nocny: wyłącz”.

## Okna godzinowe

Okno ma godzinę początku, godzinę końca i dni tygodnia:

- koniec jest **już poza oknem** (22:00-6:00 obejmuje 5:59, ale nie 6:00),
- okno przez północ jest dozwolone (22:00-6:00); dni oznaczają dzień, w którym okno **się zaczyna** - okno „pn-pt 22:00-6:00” obejmuje noc z piątku na sobotę, ale nie z niedzieli na poniedziałek,
- równe godziny początku i końca oznaczają całą dobę,
- czas jest liczony w strefie czasowej łącznika (`TZ` w pliku `.env`, domyślnie `Europe/Warsaw`) i według wskazania zegara, więc zmiana czasu letniego niczego nie przesuwa: w nocy zmiany na czas letni godziny 2:00-2:59 nie istnieją, a przy powrocie na zimowy występują dwa razy (i dwa razy są w oknie),
- gdy zegar hosta nie jest ustawiony (rok przed 2025), reguły z oknem nie działają.

## Ostatnie zdarzenia i pliki

Sekcja „Ostatnie zdarzenia” pokazuje do 50 ostatnich akcji pilotów i reguł (także nieudanych, porzuconych i wstrzymanych) od startu łącznika.

![Ostatnie zdarzenia w zakładce „Akcje” na telefonie, na przykładowych danych](../img/panel-akcje-zdarzenia.png){ width="390" }

Piloty są zapisane w `config/remotes.json`, reguły w `config/rules.json` (oba w [kopii zapasowej](kopia-zapasowa.md)). Usunięcie kanału wirtualnego usuwa reguły i przypisania, które go używały; odłączenie albo zamiana urządzenia pod kanałem ich nie zmienia - reguła dotyczy kanału SUPLA, nie konkretnego urządzenia.

## Różnice względem bramki ESP

- Wyższe limity: 32 piloty, 64 reguły czujników, 32 reguły progowe (ESP: 8, 32, 16).
- Piloty Zigbee i piloty z dowolną liczbą przycisków; dodatkowy gest „puszczenie po przytrzymaniu”.
- Dodatkowe akcje: ustaw jasność, ustaw biel, rolety (otwórz, zamknij, stop, pozycja).
- Wyłączenie celu po czasie w regułach czujników.
- Źródłem reguły czujnika mogą być też gniazdka i światła; zamiast zakazu łączenia kanałów wirtualnych jest wykrywanie pętli i limit 20 uruchomień na minutę.
- Okna godzinowe w strefie czasowej hosta (ESP: stała strefa polska).
- Błędne przypisanie (np. akcja niedostępna dla kanału) jest odrzucane z komunikatem zamiast cichego pominięcia.
