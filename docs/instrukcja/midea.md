# Klimatyzatory Midea

Od wersji 0.13.0 bramka steruje klimatyzatorami Midea z lokalnym protokołem V2 lub V3. Możesz używać samego panelu albo dodać termostat i termometr pokojowy do SUPLA. Klimatyzator łączy się z bramką przez domową sieć IP. Nie potrzebujesz radia Thread ani Zigbee do tego połączenia.

## 1. Włącz integrację

Integracja jest domyślnie wyłączona. Zaloguj się do [panelu WWW](panel.md#https) przez HTTPS. Wybierz „Ustawienia” → „System” i zaznacz „Włącz integrację Midea”. Panel otworzy zakładkę „Midea” i rozpocznie wyszukiwanie. Na telefonie znajdziesz ją w „Menu”.

![Przełącznik Midea w ustawieniach systemu](../img/panel-midea-ustawienia.png)

## 2. Połącz swój klimatyzator

Wybierz „Szukaj” z pustym polem adresu. Bramka wyśle zapytanie do sieci lokalnej i sprawdzi IP zapisanych klimatyzatorów. Pokaże tylko urządzenia, które odpowiedziały.

**Pusta lista przy pierwszym połączeniu?** Wpisz prywatny adres IPv4 klimatyzatora w polu „Adres IP (opcjonalnie)” i wybierz „Szukaj”. Znajdziesz go np. na liście klientów Wi-Fi routera. Niektóre moduły odpowiadają tylko na zapytanie po IP. Po połączeniu bramka zapamięta adres i sprawdzi go przy kolejnych wyszukiwaniach.

W wynikach odszukaj własne urządzenie, wybierz „Połącz…” i wpisz nazwę. Samo wyszukiwanie działa lokalnie.

| Protokół | Jak połączyć urządzenie |
| --- | --- |
| V2 | Wybierz „Połącz”. Bramka łączy się lokalnie bez danych konta. |
| V3 | W polu „Autoryzacja” wybierz konto SmartHome lub NetHome Plus, z którym masz powiązany klimatyzator. Jeśli masz już token i klucz tego urządzenia, wybierz „Token i klucz (lokalnie)”. |

### Pobranie danych dostępu z konta

Wpisz login i hasło do aplikacji producenta. Wybierz „Połącz”. Bramka sprawdzi, czy na koncie jest wybrany klimatyzator. Pobierze dla niego token i klucz, a następnie sprawdzi dostęp przez odczyt stanu w sieci lokalnej. Zapisze tylko działającą parę oraz dane urządzenia. Hasło konta służy wyłącznie do tego logowania.

![Wybór konta SmartHome po wykryciu klimatyzatora V3](../img/panel-midea-konto.png)

**Co z regionem z Home Assistant?** W [Midea Smart AC dla Home Assistant (HACS)](https://github.com/mill1000/midea-ac-py#note-on-cloud-usage) można wybrać regionalny serwer dla wbudowanego konta integracji. W Matter2Supla wybierasz aplikację i używasz własnego konta. Serwer regionalny SmartHome dobiera usługa Midea. W instalacji łącznika na Pythonie 3.11 dla V3 dostępna jest metoda ręczna.

### Ręczne wprowadzenie tokenu i klucza

![Wyniki wykrywania i formularz ręcznej autoryzacji własnego urządzenia V3 z pustymi polami](../img/panel-midea-autoryzacja.png)

Wklej posiadaną parę w formacie szesnastkowym. Token ma 64 lub 128 znaków, a klucz 64. Możesz użyć danych pokazanych przy dodawaniu własnego klimatyzatora w Midea Smart AC. Wybierz „Połącz”. W tym wariancie bramka sprawdza dostęp wyłącznie w LAN.

Autoryzacja zapisuje dostęp do sterowania w panelu. Nowe kanały SUPLA powstaną dopiero po osobnym potwierdzeniu.

## 3. Steruj w panelu

Wybierz „Tryb pracy” i naciśnij „Zastosuj”. W trybie automatycznym, ogrzewaniu i chłodzeniu możesz też zmienić „Temperaturę zadaną (°C)” co 0,5°C. Zakres mieści się w 16-30°C i zależy od klimatyzatora. Dostępne tryby wynikają z możliwości urządzenia.

Panel pokazuje aktualny tryb, nastawę oraz temperatury w pokoju i na zewnątrz, jeśli moduł przekazuje te pomiary. Bramka odczytuje stan co około 15 s. „Odśwież stan” wykonuje odczyt od razu. Nazwę zmienisz w „Zarządzaj połączeniem”. Położenie żaluzji ustawisz z pilota.

**Prędkość wentylatora** wybierzesz w panelu, jeśli klimatyzator udostępnia regulację w wybranym trybie. Lista pokazuje biegi rozpoznane dla danego modelu. Jeśli dostępna jest opcja „Własna (%)”, wybierz ją i wpisz od 1 do 100. Kliknij „Zastosuj” i sprawdź wynik w tabeli nad formularzem. Wyłączenie i osuszanie nie udostępniają zmiany obrotów. Do sterowania nawiewem wystarczy panel bramki. Termostat SUPLA nie ma osobnego suwaka prędkości.

![Prędkość wentylatora z listy biegów i w procentach dla dwóch klimatyzatorów](../img/panel-midea-sterowanie.png)

![Karta klimatyzatora z odczytem i sterowaniem na telefonie](../img/panel-midea-telefon.png){ width="390" }

## 4. Dodaj kanały SUPLA, jeśli ich potrzebujesz

Na karcie dostępnego klimatyzatora wybierz „Dodaj do SUPLA…”. Bramka utworzy termostat grzania i chłodzenia. Jeśli jest dostępny odczyt temperatury w pokoju, możesz dodać także „Termometr pokojowy”. Pole w oknie jest zaznaczone domyślnie. Odznacz je, jeśli na razie chcesz tylko termostat. Sprawdź swój wybór i potwierdź przyciskiem „Dodaj do SUPLA”. Bramka przydzieli stałe numery wybranych kanałów.

![Potwierdzenie dodania termostatu i termometru pokojowego](../img/panel-midea-potwierdzenie.png){ width="560" }

Termometr dodasz też później przyciskiem „Dodaj termometr do SUPLA…”. W „Kanałach” pojawi się pod termostatem i będzie jego głównym termometrem w SUPLA. Jeśli masz również kanały Matter lub Zigbee, użyj filtra „Midea”. „Steruj w Midea” otwiera kartę klimatyzatora, a „Zmień nazwę” w jego „Szczegółach” otwiera formularz nazwy.

![Termostat Midea i powiązany termometr na liście kanałów SUPLA](../img/panel-midea-kanaly.png)

Łącznik przekazuje do SUPLA dostępność, stan włączenia, tryb i nastawę po odczycie z klimatyzatora. Klimatyzator reguluje temperaturę według jednej nastawy. Gdy w trybie automatycznym SUPLA wyśle dwa progi, bramka obliczy średnią i zaokrągli ją do kroku 0,5°C. Od wersji 0.13.1 termostat obsługuje tryb ręczny i program tygodniowy. Polecenia z czasem działania (timer) są odrzucane.

### Sterowanie ręczne

W wersji rozwojowej jedno naciśnięcie „+” lub „-” w SUPLA zmienia nastawę o **1°C** w granicach 16-30°C. Na przykład z 22,5°C przejdziesz do 23,5°C lub 21,5°C. Przed kolejnym naciśnięciem poczekaj na odczyt z klimatyzatora.

SUPLA przekazuje bramce temperaturę docelową. Bramka rozpoznaje naciśnięcie po różnicy 0,1°C względem ostatniej potwierdzonej nastawy w tym samym trybie. Tak samo potraktuje ręcznie wpisaną zmianę o 0,1°C z Cloud. Panel lokalny i program tygodniowy zachowują krok 0,5°C.

Wybierz tryb pracy i temperaturę. Jeśli w SUPLA Cloud zmieniasz **same nastawy** włączonego urządzenia, wypełnij pole odpowiadające wybranemu trybowi.

| Nastawa grzania | Nastawa chłodzenia | Co zrobi bramka, gdy Cloud prześle obydwa pola |
| --- | --- | --- |
| 0 | 23°C | Wybierze chłodzenie i 23°C. |
| 21°C | 0 | Wybierze grzanie i 21°C. |
| 21°C | 25°C | Zachowa tryb. Przy grzaniu wybierze 21°C, przy chłodzeniu 25°C, w automatycznym 23°C. |
| 0 | 0 | Odrzuci polecenie zmiany temperatury. |

Zero oznacza tu puste pole wysłane przez Cloud. Sama zmiana temperatury nie uruchomi wyłączonego klimatyzatora. Włącz go osobnym poleceniem lub wybierz tryb pracy. Gdy wysyłasz pojedynczą nastawę bez drugiego pola, dopasuj ją do bieżącego trybu.

### Program tygodniowy

1. W SUPLA otwórz termostat i wybierz „Tydzień”. Ustaw do czterech programów grzania, chłodzenia lub pracy automatycznej. Przypisz je do kwadransów poszczególnych dni.
2. Zapisz plan. Samo zapisanie planu w trybie ręcznym nie włącza automatycznego sterowania.
3. Na ekranie ogólnym wybierz „Program”. **Pusty kwadrans oznacza wyłączenie.** Nowy plan ma wszystkie kwadranse puste. Przed włączeniem sprawdź zwłaszcza bieżącą godzinę.
4. Wybierz „Ręczny”, żeby wrócić do ostatniego zapamiętanego trybu i nastawy sprzed programu. Gdy takiego ustawienia jeszcze nie ma, bramka wyśle polecenie włączenia. Bezpośrednia zmiana trybu lub temperatury przez SUPLA również kończy pracę według planu.

Program wykonuje usługa `supla` według strefy `TZ` z pliku `.env` (domyślnie `Europe/Warsaw`). Po restarcie czeka na świeży stan jednostki i stosuje bieżący kwadrans. Zmiana na pilocie klimatyzatora lub bezpośrednio w panelu bramki nie wyłącza programu SUPLA. Przy kolejnej zmianie ustawień w planie program może ją zastąpić.

## Gdy urządzenie nie odpowiada

- Jeśli z panelu i SUPLA Cloud można sterować, a aplikacja stale ładuje „Ogólne”, sprawdź wersję usługi `supla` i otwórz termostat ponownie po rejestracji bramki. Od 0.13.1 bramka przekazuje konfigurację termostatu i tygodnia. „Historia” wymaga też powiązanego termometru i pomiarów zapisanych w chmurze.
- Jeśli lista jest pusta, sprawdź połączenie Wi-Fi klimatyzatora i wpisz jego adres IP. Automatyczne wyszukiwanie używa rozgłoszeń w sieci lokalnej. W osobnej sieci lub przy izolacji klientów Wi-Fi sprawdź dostęp bramki do urządzenia przez UDP na portach `6445` i `20086` oraz TCP na porcie `6444`.
- Wynik wyszukiwania jest ważny 5 minut. W razie potrzeby powtórz wyszukiwanie. Jeśli konto nie widzi urządzenia, sprawdź wybór aplikacji i powiązanie klimatyzatora w aplikacji producenta.
- Po nieudanym odczycie bramka oznacza urządzenie jako niedostępne i ponawia odczyty. Jeśli przestaną napływać komunikaty z łącznika, ważność ostatniego stanu w SUPLA wygasa po 45 s. Brak odczytu temperatury pokojowej dotyczy tylko termometru.

## Zmiana adresu, wyłączenie i dane dostępu

- **Nowy adres IP.** Wyszukaj klimatyzator ponownie, w razie potrzeby wpisując jego nowy adres. Wybierz „Autoryzuj ponownie” przy tym samym urządzeniu. Bramka zachowa numery jego kanałów.
- **Wyłączenie.** Odznacz „Włącz integrację Midea” w ustawieniach systemu. Kanały przejdą w stan offline do wznowienia odczytów. Odnośnik „Włącz Midea” prowadzi z kanału do ustawień. Przy ponownym włączeniu bramka użyje zapisanych danych połączenia.
- **Zapomnienie urządzenia.** W „Zarządzaj połączeniem” wybierz „Zapomnij klimatyzator…”. Bramka usunie lokalne dane dostępu. Kanały pozostaną offline. „Połącz ponownie” na liście kanałów prowadzi do wyszukiwania. Wybierz to samo urządzenie, aby wrócić do jego kanałów.

Sterowanie i odczyty działają w sieci lokalnej. Bramka zapisuje dane dostępu V3 w `config/midea.json`. Chroń ten plik i [kopie zapasowe](kopia-zapasowa.md) jak hasło.

## Stan sprawdzenia

20 grudnia 2026 r. klimatyzator AC V3 odpowiedział po IP z WSL i kontenera Proxmox LXC. Samo rozgłoszenie nie dało odpowiedzi w tej sieci. Wyszukiwanie w WSL z tym adresem na liście znanych urządzeń wykryło moduł w 3 s. Panel sprawdzono w Chromium z API bramki i atrapą klimatyzatora. Kanały sprawdzono z lokalnym brokerem MQTT i testowym serwerem protokołu SUPLA. Na działającej bramce z 0.13.0 i poprawką wymiany konfiguracji potwierdzono odczyty dwóch klimatyzatorów oraz włączanie i wyłączanie jednego z SUPLA Cloud. Wersję 0.13.1 sprawdzono na symulowanych poleceniach SUPLA, w tym obie nastawy z zerem, zapis tygodnia, restart usługi i powrót do ręcznej nastawy. Zrzuty pokazują dane przykładowe. Sterowanie z telefonu, nawiew i wykonanie tygodnia na rzeczywistym klimatyzatorze wymagają jeszcze potwierdzenia.
