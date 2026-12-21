# Licznik trójfazowy DTSU

Od wersji 0.13.1 bramka odczytuje licznik DTSU666CT przez adapter udostępniający pomiary przez HTTP w sieci lokalnej. Do podglądu wystarczy zapisać ustawienia. Kanał SUPLA możesz dodać później.

**Masz już kanał DTSU?** Przejdź do [Energii w SUPLA](#energia-w-supla). Możesz włączyć przesyłanie obu stanów licznika bez zmiany numeru kanału.

## 1. Skonfiguruj odczyt

1. Zaloguj się do panelu. Wybierz „Ustawienia” → „System” i zaznacz „Włącz licznik trójfazowy DTSU”. Opcja jest domyślnie wyłączona. Na telefonie znajdziesz „Ustawienia” w „Menu”.
2. W polu „Adres IPv4 w sieci lokalnej” wpisz prywatny adres adaptera. W polu „Ścieżka HTTP” zostaw domyślne `/public` lub podaj ścieżkę używaną przez adapter, zaczynającą się od `/`.
3. Wybierz „Profil faz (L1, L2, L3)”. Domyślne „A, B, C” przypisuje L1 do A, L2 do B i L3 do C. Jeśli przenosisz ustawienia ze starszego YAML z zamienionymi fazami B i C, wybierz „A, C, B (starszy YAML)”. Pozostałe profile pozwalają dopasować inne przypisania.
4. Kliknij „Sprawdź połączenie”. Podgląd jednego odczytu pokazuje model i stan licznika, czas i wiek próbki oraz napięcie, prąd, moc czynną i współczynnik mocy każdej fazy. Zobaczysz też moc łączną, częstotliwość oraz sumy poboru i oddawania. Próba pozostawia zapisane ustawienia bez zmian.
5. Kliknij „Zapisz”. Bramka sprawdzi odpowiedź i rozpocznie regularny odczyt. Przy sprawnym połączeniu odpytuje adapter co 5 sekund, także po zamknięciu panelu.

Adres na ilustracji jest przykładowy. Użyj adresu swojego adaptera i ścieżki bez nazwy serwera, portu ani parametrów. Bramka pobiera pomiary z `data.tblDTSU` w odpowiedzi JSON. Dane innego licznika, np. MEW, nie zastępują tej tabeli.

![Ustawienia licznika DTSU i podgląd odczytu w panelu na przykładowych danych](../img/panel-dtsu.png)

## 2. Dodaj kanał SUPLA

Po zapisie przejdź do „Kanały” → „Urządzenia bez kanału”. Gdy licznik będzie „Online”, kliknij przy nim „Dodaj kanał SUPLA” i potwierdź. Bramka przydzieli stały numer jednemu licznikowi trójfazowemu. W SUPLA zobaczysz napięcie, prąd, moc i współczynnik mocy poszczególnych faz oraz częstotliwość.

## Energia w SUPLA

W wersji rozwojowej możesz wysyłać na ten sam kanał również **energię czynną pobraną z sieci i oddaną do sieci**. W wersjach 0.13.1 i 0.13.2 oba wskazania w kWh są dostępne tylko w panelu bramki. Po aktualizacji opcja pozostaje domyślnie wyłączona.

1. W panelu otwórz „Ustawienia” → „System” → „Licznik trójfazowy DTSU”.
2. Zaznacz **„Przekazuj energię pobraną i oddaną do SUPLA (kWh)”** i kliknij „Zapisz”. Zostaw dotychczasowy profil faz. Bramka zacznie wysyłać oba stany przy kolejnym świeżym odczycie.
3. W „Kanały” rozwiń „Szczegóły” licznika. Zobaczysz oba wskazania oraz informację, czy wysyłanie kWh jest włączone.

![Oba stany licznika i informacja o wysyłaniu kWh w szczegółach kanału DTSU na telefonie](../img/panel-dtsu-kanal.png)

!!! note "Dlaczego cała energia jest na L3?"
    Adapter podaje dwa narastające stany dla całej instalacji. SUPLA sumuje liczniki poszczególnych faz, więc bramka przekazuje każdą sumę tylko raz, w polu L3. **Odczytuj sumę trzech faz.** Wartości 0 kWh na L1 i L2 oraz suma na L3 nie opisują zużycia poszczególnych faz. Moc w W, napięcie i prąd nadal odpowiadają rzeczywistym fazom. [Szczegóły mapowania](../dla-rozwijajacych/plan-licznik-dtsu.md#jak-przekazać-energię).

W aplikacji SUPLA otwórz licznik i sprawdź oba kierunki w „Ogólne”. Na liście kanałów możesz wyświetlać jedną wartość. Wybierz „Ustawienia” → „Wyświetlanie na liście kanałów” → „Wybrana wartość”.

| Co chcesz zobaczyć | Wybrana wartość | Zakres danych |
| --- | --- | --- |
| Pobór od początku pomiaru (kWh) | Energia czynna pobrana | Aktualny stan licznika |
| Oddawanie od początku pomiaru (kWh) | Energia czynna zwrócona | Aktualny stan licznika |
| Bieżąca suma mocy faz (W) | Moc czynna | - |

Bramka przekazuje bieżące stany licznika. Poprzednich odczytów z lokalnej historii nie wysyła do SUPLA. Wysyłanie kWh możesz wyłączyć nawet podczas awarii adaptera. Wystarczy odznaczyć opcję i zapisać ustawienia bez zmiany adresu, ścieżki ani profilu faz. Pomiary faz oraz lokalna historia działają dalej. Jeśli po wyłączeniu aplikacja nadal pokazuje na liście 0 kWh, wybierz „Moc czynna”.

## 3. Zobacz historię energii

Historia zaczyna się po dodaniu kanału. Pierwsze wskazania licznika służą jako punkt odniesienia do obliczania przyrostów. Wybierz „Wykres” przy liczniku w zakładce „Kanały” lub wybierz go z listy w zakładce „Energia”. Na telefonie znajdziesz „Energię” w „Menu”. Bramka pokazuje wykres mocy, osobne wykresy energii pobranej i oddanej oraz narastające wskazania licznika. Historię zapisuje lokalnie. Zakresy wykresów opisuje strona [Wykresy energii](energia.md#co-widać).

![Wykres mocy oraz osobne wykresy poboru i oddawania na przykładowych danych](../img/panel-dtsu-energia.png)

## Gdy licznik jest niedostępny

Po zapisie lub ponownym włączeniu bramka czeka, aż czas odczytu w odpowiedzi adaptera się zmieni. Próbka jest ważna przez 15 sekund. Po jej wygaśnięciu panel pokazuje „Offline” i blokuje dodanie kanału. Podczas przerwy bramka wstrzymuje przekazywanie pomiarów do SUPLA i zapis nowych próbek historii. Po powrocie świeżych danych odczyty wznawiają się automatycznie.

Jeśli problem się utrzymuje, wróć do ustawień licznika i wybierz „Sprawdź połączenie”. Sprawdź adres i ścieżkę HTTP, zasilanie adaptera oraz jego połączenie z siecią lokalną. Wyłączenie obsługi DTSU zatrzymuje odczyty. Dodany kanał przechodzi w stan offline, a jego numer i historia pozostają dostępne.
