# Plan licznika DTSU 3F przez HTTP

Bramka odczytuje trójfazowy licznik DTSU666CT z lokalnego serwera HTTP. Pomiary pokazuje w panelu i pozwala dodać jeden kanał licznika energii w SUPLA. [Instrukcja obsługi](../instrukcja/dtsu.md) opisuje funkcję od wersji 0.13.1.

## Stan realizacji

| Obszar | Stan |
| --- | --- |
| Odczyt i ustawienia | Osobny moduł `dtsu.py` i plik `config/dtsu.json`. Panel udostępnia próbny odczyt, zapis źródła i podgląd bieżących pomiarów. |
| SUPLA | Jeden kanał `DtsuMeter` dodawany po potwierdzeniu przy świeżej próbce. Pomiary trzech faz i częstotliwość. W wersji rozwojowej opcjonalnie [oba stany energii czynnej na L3](#jak-przekazać-energię). |
| Historia | Panel pokazuje moc oraz osobno energię pobraną i oddaną. Historia rozpoczyna się po dodaniu kanału. |
| Adapter HTTP | 20 grudnia 2026 sprawdzono odczyty DTSU666CT z WSL co 5 s w profilu A, C, B. 21 grudnia pobrano trzy kolejne świeże próbki z dodatnimi stanami obu liczników. W czasie próby instalacja pobierała energię. |
| Testy lokalne | Wiadomości z tych trzech próbek odtworzono przez Mosquitto w izolowanym kontenerze. Klient SUPLA przekazał do atrapy SRPC v27 obie sumy na L3, poprawną krótką wartość kanału i moce trzech faz. Na danych testowych sprawdzono też przyrost oddawania, wyłączenie kWh, utratę i powrót sesji MQTT. |
| Do sprawdzenia | Wyświetlanie i historia na osobnym koncie SUPLA oraz skala przyrostów `em_ExpEp` przy rzeczywistym oddawaniu energii. |

## Konfiguracja

1. W sekcji „Menu → Ustawienia → System” użytkownik włącza „Licznik trójfazowy DTSU”. Domyślnie opcja jest wyłączona. Konfiguracja pozostaje dostępna także wtedy, gdy bramka ukrywa zakładkę „Energia”.
2. Użytkownik wpisuje prywatny adres IPv4 w sieci lokalnej i ścieżkę (domyślnie `/public`). Wybiera kolejność faz. Domyślna kolejność to A, B, C. Profil zgodny ze starszym plikiem YAML to **A, C, B**.
3. „Sprawdź połączenie” pokazuje model, stan, wiek próbki, tabelę L1-L3, częstotliwość, moc łączną oraz osobno pobraną i oddaną energię. Próba nie zapisuje ustawień i nie przydziela kanału.
4. „Zapisz” uruchamia odczyt **co 5 s**. Bramka pobiera pomiary także po zamknięciu przeglądarki. Licznik pojawia się też na liście „Urządzenia bez kanału”.
5. Osobne „Dodaj kanał SUPLA” wymaga potwierdzenia. Dopiero wtedy powstaje jeden licznik trójfazowy i staje się dostępna jego [historia energii](../instrukcja/energia.md).

Wyłączenie opcji zatrzymuje odczyty. Istniejący kanał przechodzi w stan offline, zachowuje numer i historię. Po ponownym włączeniu bramka czeka na świeżą próbkę.

## Jak często zmieniają się dane

20 grudnia 2026 sprawdzono jeden serwer. W `data.tblDTSU` zwracał jeden wiersz z 38 polami tekstowymi i modelem `em_Type` równym `DTSU666CT`. Sam format nie rozstrzyga, czy serwerem jest mbtranslator, czy pvterm.

| Odstęp między żądaniami HTTP | Wynik obserwacji |
| --- | --- |
| 275 ms | 116 odpowiedzi w 31,6 s. Licznik `em_Queries` wzrósł o 58. Moc łączna `em_Pt` zmieniła się 52 razy. Mediana odstępu między zmianami wyniosła 0,55 s. |
| 1 s | 152 odpowiedzi w 151 s. Przyrost `em_Queries` o 280 odpowiada średnio jednemu zapytaniu urządzenia co 0,54 s. |
| 5 s | 258 odpowiedzi w 21 min 25 s. Między odpowiedziami urządzenie odnotowywało 9 lub 10 własnych zapytań. Mediana czasu odpowiedzi HTTP wyniosła 31 ms. |

Wszystkie 526 odpowiedzi w trzech seriach miały stan `OK`. Liczba błędów `em_TotErr` nie wzrosła. `em_Queries` zlicza zapytania urządzenia. Kolejne wyniki mogą być identyczne. `em_RdTime` ma rozdzielczość sekundy.

Przy odczycie co 5 s na jedną próbkę historii (10 s) przypadają dwie próby pobrania danych. Historia trafia do SQLite partiami co 15 minut. Krótkie skoki mocy mogą umknąć, dlatego zużycie trzeba liczyć z przyrostów rejestru energii.

## Dane z DTSU

Łącznik wykonuje jedno żądanie `GET http://<adres-IP-licznika>/public` dla wszystkich faz. W pierwszej wersji wymaga dokładnie jednego wiersza w `data.tblDTSU`. Pusta lista i wiele wierszy wymagają czytelnego komunikatu. Nazwy pól poniżej odnoszą się do tego wiersza.

| Pomiar | Pola w kolejności A, B, C |
| --- | --- |
| Napięcie (V) | `em_Ua`, `em_Ub`, `em_Uc` |
| Prąd (A) | `em_Ia`, `em_Ib`, `em_Ic` |
| Moc czynna (W) | `em_Pa`, `em_Pb`, `em_Pc` |
| Współczynnik mocy | `em_PFa`, `em_PFb`, `em_PFc` |

Przy zamianie faz przestawiaj wszystkie cztery pomiary razem. W profilu **L1 = A, L2 = C, L3 = B** faza L2 korzysta z pól `em_Uc`, `em_Ic`, `em_Pc` i `em_PFc`. Zachowuj znaki mocy i współczynnika mocy.

| Pole wspólne | Znaczenie |
| --- | --- |
| `em_Freq` | Częstotliwość w Hz, raz na licznik |
| `em_Pt` | Łączna moc czynna w W, ze znakiem |
| `em_ImpEp` | Narastająca energia czynna pobrana w kWh, cały licznik |
| `em_ExpEp` | Narastająca energia czynna oddana w kWh, cały licznik |

[Instrukcja CHINT, strony 13-14 PDF](https://www.chintglobal.com/content/dam/chint/global/product-center/instruments-meters/electricity-meter/din-rail-meter/dtsu666-ct/manual/DTSU666%20DSSU666%20User%20Manual.pdf#page=13) rozróżnia rejestry całego licznika (`ImpEp`, `ExpEp`), faz (`ImpEpA`, `ImpEpB`, `ImpEpC` i odpowiedniki dla oddawania) oraz energii netto (`NetImpEp`, `NetExpEp`). Badany serwer w `/public` udostępnia tylko pierwszą parę dla energii czynnej. Pola `em_ImpEq` i `em_ExpEq` dotyczą [energii biernej](https://www.chintglobal.com/global/en/products/instruments-meters/electricity-meter/dtsu666-ct.html). Pomiń je przy wyznaczaniu kWh.

Porównaj `em_Pt` z sumą mocy faz oraz wartość bezwzględną mocy każdej fazy z `U × I × |PF|`. W badanych seriach suma mocy faz różniła się od `em_Pt` najwyżej o 3 W. Wyniki były spójne bez dodatkowego mnożenia przez `em_CT`. Nie stosuj przekładni ponownie. Sam znak współczynnika mocy nie wyznacza kierunku przepływu energii.

## Odczyt i utrata łączności

- „Sprawdź połączenie” i zapis ustawień wymagają ustawionego hasła panelu i zalogowania. Użyj `POST` do obu operacji. Panel w trybie podglądu nie może wywoływać żądań do wskazanego adresu.
- Przyjmuj osobno prywatny adres IPv4 i ścieżkę zaczynającą się od pojedynczego `/`. Odrzucaj adresy własne bramki, pętlę zwrotną, adresy link-local i pełne URL w polu ścieżki.
- Odczyt wykonuje łącznik przez `aiohttp` na porcie 80, bez przekierowań, pośrednika i danych logowania. Proponowane limity to 3 s i 64 KiB. Unikaj nakładających się żądań. Przy kolejnych błędach wydłużaj odstęp do 60 s.
- Wymagaj HTTP 200, poprawnego JSON, zgodnego modelu i `em_Status` równego `OK`. Liczby bywają tekstem. Sprawdź całą wartość, jednostki i zakresy. Brak pola, pusty tekst, `NaN` lub nieskończoność unieważniają próbkę. Nie zastępuj ich zerem.
- Sprawdzaj, czy zmienił się `em_RdTime`. Sam wzrost `em_Queries` nie potwierdza udanego pomiaru. Przy pierwszym połączeniu pokaż podgląd, a przed publikacją poczekaj na zmianę czasu odczytu. Wiek próbki mierz zegarem monotonicznym bramki. Uwzględnij północ i reset licznika zapytań. Wzrost `em_TotErr` pokaż w diagnostyce.
- Po 15 s bez świeżych danych pokaż stan offline oraz czas ostatniego sukcesu. Wstrzymaj publikację pomiarów i zapis historii. Nie odświeżaj ważności danymi z pamięci. Przy zmianie ustawień anuluj poprzednie zadanie i odrzuć spóźnione odpowiedzi.
- Zapisuj tylko potrzebne pola. Pomiń sekcję `info` z danymi instalacji. W logach i raportach diagnostycznych pomijaj surowy JSON oraz adres źródła.

## Jeden kanał SUPLA

Łącznik używa tej samej sprawdzonej próbki w panelu, historii i lokalnym [MQTT](tematy-mqtt.md). Temat przy domyślnym prefiksie to `m2s/dtsu/state`. Kanał odbiera wszystkie fazy w jednym komunikacie bez `retain`, z ważnością 15 s. Zmiana pomiarów nie wymaga przepisywania pliku YAML ani restartu usługi.

W kontenerze bez sieci sprawdzono `ElectricityMeterParsed` z [wersji supla-device użytej przez projekt](https://github.com/SUPLA/supla-device/blob/4e7240ccceb4ec4e49cc8c455eb1f0d9166aed0f/extras/porting/linux/supla/sensor/electricity_meter_parsed.cpp). Syntetyczny JSON z pliku i ścieżki takie jak `/data/tblDTSU/0/em_Ua` dały poprawne wartości wszystkich trzech faz w kolejności A, C, B, w tym ujemną moc. Próba nie obejmowała SUPLA Cloud.

W osobnej próbie z lokalnym brokerem Mosquitto ponowne dostarczenie tych samych liczb przedłużyło ich ważność. Po wygaśnięciu danych lub przy pustym obiekcie JSON standardowy parser zwrócił zero pomiarów (`m_count = 0`), a kanał pozostał online. Po szybkim restarcie brokera klient odczytał jeszcze ważny komunikat z własnej pamięci.

W teście z dodatkową kontrolą odbiornika zadziałały dwie reguły.

1. Przy braku ważnych pomiarów jawnie ustaw stan offline.
2. Po wykrytym rozłączeniu zapamiętaj numer ostatniego komunikatu MQTT (`revision`). Przywróć stan online dopiero po otrzymaniu nowego, poprawnego komunikatu, nawet gdy pomiary mają te same wartości.

Test sprawdzał połączenie co 250 ms. Standardowy licznik robi to co 5 s. Zmianę sesji trzeba więc wykrywać w kliencie MQTT, aby krótka przerwa nie umknęła między odczytami. Sprawdź restart brokera trwający poniżej 5 s. Po upływie 15 s ważności odbiornik rozpozna brak danych przy kolejnym odczycie.

### Jak przekazać energię

W 0.13.1 i 0.13.2 obie sumy są dostępne lokalnie. W wersji rozwojowej [ustawienie w panelu](../instrukcja/dtsu.md#energia-w-supla) zapisuje `energy_on_l3` w głównym obiekcie `config/dtsu.json`. Brak pola oznacza `false`. Żądania `POST /api/dtsu/check` i `POST /api/dtsu/save` przyjmują wartość logiczną. Gdy starszy panel pomija pole, API zachowuje dotychczasowe ustawienie. Zmiana samej opcji zachowuje numer kanału, `source_revision`, wiek dotychczasowej próbki i historię. Powtórzony `em_RdTime` nie odświeża danych w MQTT.

Po włączeniu opcji łącznik przesyła `em_ImpEp` i `em_ExpEp` w parze przez [MQTT](tematy-mqtt.md#licznik-trójfazowy-dtsu). W [protokole SUPLA](https://github.com/SUPLA/supla-core/blob/18abf34ca321b3bdad247dc5a92500791fc07ef5/supla-common/proto.h#L2056-L2103) zwykłe liczniki energii są przypisane do faz. `DtsuMeter` zaokrągla stany do 0,00001 kWh i wywołuje `setFwdActEnergy(2, ...)` oraz `setRvrActEnergy(2, ...)`. Daje to poprawne sumy i taki sam widok jak w starszym YAML. Obie sumy całego licznika widać na L3. L1 i L2 pokazują po 0 kWh. Profil faz przestawia tylko V, A, W i PF.

Zwykłe flagi poboru i oddawania udostępniają oba kierunki do wyboru na liście kanałów w [Androidzie](https://github.com/SUPLA/supla-android/blob/v26.09.01/app/src/main/java/org/supla/android/data/model/settings/eletricitymeter/ElectricityMeterMeasurementType.kt#L76-L85) i [iOS](https://github.com/SUPLA/supla-ios/blob/v26.11/SUPLA/Model/Settings/ElectricityMeterMeasurementType.swift#L31-L61). Osobne pola `BALANCED` są przeznaczone dla bilansu wektorowego. Znaczenie `em_ImpEp` i `em_ExpEp` przy przeciwnych kierunkach przepływu na różnych fazach wymaga jeszcze pomiaru, więc pola bilansu pozostają puste.

[Krótka wartość kanału](https://github.com/SUPLA/supla-device/blob/4e7240ccceb4ec4e49cc8c455eb1f0d9166aed0f/src/supla/channels/channel.cpp#L279-L296) zawiera sumę poboru jako `uint32` w setnych kWh. Powyżej 42 949 672,95999 kWh łącznik zgłasza przekroczenie zakresu i pomija parę przy wysyłce. Wskazania lokalne i pomiary faz pozostają dostępne. Przy wyłączeniu kWh lub przejściu offline odbiornik czyści oba liczniki i ich flagi, żeby poprzedni pobór nie pozostał w krótkiej wartości.

## Historia i skokowe przyrosty

W serii odczytów co 5 s `em_ImpEp` wzrósł siedem razy po około **0,15 kWh**. Sześć pełnych odstępów między zmianami trwało od 100 do 230 s. W tym czasie przyrost licznika różnił się od energii oszacowanej z `em_Pt` o około 0,5%. Wynik jest zgodny z przyjętą skalą poboru dla tego adaptera. W czasie obserwacji `em_ExpEp` nie zmienił się. Skalę eksportu trzeba sprawdzić przy oddawaniu energii.

[Filtr historii z wersji 0.12.0](https://github.com/enclude/matter2supla-linux-device/blob/v0.12.0/bridge/src/m2s_bridge/energy.py#L255-L282) przy 25 kW dopuszcza około 0,079 kWh w 10 s. Każda identyczna próbka przesuwa czas odniesienia. W lokalnym odtworzeniu co drugiej próbki filtr odrzucił wszystkie siedem przyrostów. W teście syntetycznym skok o 0,150 kWh po 450 s dał **0 Wh** w historii. Taki sam pobór rozłożony równomiernie dał prawidłowe **150 Wh**.

Gdy do historii trafiały tylko zmiany licznika, odzyskano pełne 150 Wh, także po ponownym otwarciu bazy. Jednak skok po pierwszych 10 s nadal został odrzucony. Licznik mógł być tuż przed zmianą wskazania w chwili uruchomienia bramki.

### Filtr dla DTSU

Zostaw margines najwyżej jednego kroku rejestru. Wykorzystany margines odbudowuje się w miarę upływu czasu. Dzięki temu seria szybkich skoków nie dostaje pełnego dodatkowego kroku przy każdej próbce.

1. Dla każdego kierunku ustal pierwszy stan bez doliczania go do historii. Początkowy margines to krok rejestru w kWh. Potwierdź krok dla danego adaptera i limit mocy całej instalacji w W.
2. Oblicz `limit = margines + moc_maks_W × czas_od_poprzedniej_próbki_s / 3 600 000`.
3. Jeżeli przyrost mieści się między zerem a limitem, dolicz go raz. Zapisz `margines = min(krok, limit - przyrost)`. Spadek, zmianę źródła i przekroczenie limitu obsłuż oddzielnie. Nie zwiększaj globalnego limitu dla gniazdek.

W osobnej symulacji filtr przyjął zarejestrowane przyrosty oraz 960 poprawnych przebiegów syntetycznych. Dla kroku 150 Wh i limitu 25 kW zaakceptował pierwszy skok po 10 s i odrzucił drugi po kolejnych 10 s. To próba algorytmu poza bramką.

Zapisuj stan, czas i pozostały margines osobno dla poboru i oddawania w jednej transakcji z historią. W symulacji z SQLite ponowne otwarcie bazy między skokami zachowało pozostały margines. Powtórz ten test przy restarcie łącznika.

W historii rozróżnij stałe wskazanie i przerwę w łączności. Do wykresu mocy używaj `em_Pt`. Baza wymaga osobnego zapisu dla energii oddanej. Pomiary poszczególnych faz można najpierw pokazać na żywo.

## Pierwotna kolejność realizacji i sprawdzenia

Poniższa lista opisuje założenia sprzed implementacji. Bieżące ustawienia źródła są w osobnym pliku `config/dtsu.json`.

### 1. Łącznik i panel

- W `config.py` dodaj osobną sekcję dla źródła ze stałym identyfikatorem niezależnym od IP. Zwykłe wpisy z `NO_CHANNEL` pomija `config_to_raw`.
- W `runner.py` i `manager.py` uruchamiaj odczyt niezależnie od kontrolerów Matter i Zigbee. W `web.py` i `web_ui.html` dodaj formularz i podgląd.
- Sprawdź restart przed dodaniem kanału, błędne odpowiedzi, powtarzający się wiersz, północ i stałą moc przy świeżych danych.

### 2. SUPLA

- Dodaj odrębny typ w `supla_config.py` i rozszerzenie oparte na `ElectricityMeterParsed`. Obecny `MatterMeter` jest jednofazowy.
- Zachowaj blokadę `channels.lock.json`. Po potwierdzeniu przydziel najwyższy dotąd użyty numer plus jeden, także po usuniętych kanałach.
- Sprawdź wygaśnięcie danych MQTT, restart brokera, powrót online i mapowanie energii.

### 3. Historia i trwałość

- Rozszerz `record_energy`, `energy_meters` i `energy_view` o źródło bez węzła radiowego. Uwzględnij kopię, odtworzenie i reset konfiguracji.
- Sprawdź przyrost 150 Wh po serii identycznych próbek, spadek licznika, przerwę w łączności, zmianę urządzenia i restart.
- Sprawdź brak zmian istniejących kanałów i wykresów gniazdek.
