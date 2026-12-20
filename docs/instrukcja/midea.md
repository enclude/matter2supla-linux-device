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

Panel pokazuje aktualny tryb, nastawę oraz temperatury w pokoju i na zewnątrz, jeśli moduł przekazuje te pomiary. Bramka odczytuje stan co około 15 s. „Odśwież stan” wykonuje odczyt od razu. Nazwę zmienisz w „Zarządzaj połączeniem”. Prędkość nawiewu i położenie żaluzji ustawiaj z pilota klimatyzatora.

![Dwa klimatyzatory w panelu, z kanałami SUPLA i bez kanałów](../img/panel-midea-sterowanie.png)

![Karta klimatyzatora z odczytem i sterowaniem na telefonie](../img/panel-midea-telefon.png){ width="390" }

## 4. Dodaj kanały SUPLA, jeśli ich potrzebujesz

Na karcie dostępnego klimatyzatora wybierz „Dodaj do SUPLA…”. Bramka utworzy termostat grzania i chłodzenia. Jeśli jest dostępny odczyt temperatury w pokoju, możesz dodać także „Termometr pokojowy”. Pole w oknie jest zaznaczone domyślnie. Odznacz je, jeśli na razie chcesz tylko termostat. Sprawdź swój wybór i potwierdź przyciskiem „Dodaj do SUPLA”. Bramka przydzieli stałe numery wybranych kanałów.

![Potwierdzenie dodania termostatu i termometru pokojowego](../img/panel-midea-potwierdzenie.png){ width="560" }

Termometr dodasz też później przyciskiem „Dodaj termometr do SUPLA…”. W „Kanałach” pojawi się pod termostatem i będzie jego głównym termometrem w SUPLA. Jeśli masz również kanały Matter lub Zigbee, użyj filtra „Midea”. „Steruj w Midea” otwiera kartę klimatyzatora, a „Zmień nazwę” w jego „Szczegółach” otwiera formularz nazwy.

![Termostat Midea i powiązany termometr na liście kanałów SUPLA](../img/panel-midea-kanaly.png)

Łącznik przekazuje do SUPLA dostępność, stan włączenia, tryb i nastawę po odczycie z klimatyzatora. Klimatyzator reguluje temperaturę według jednej nastawy. Gdy w trybie automatycznym SUPLA wyśle dwa progi, bramka obliczy średnią i zaokrągli ją do kroku 0,5°C. Bramka nie obsługuje programów tygodniowych ani poleceń czasowych termostatu.

## Gdy urządzenie nie odpowiada

- Jeśli lista jest pusta, sprawdź połączenie Wi-Fi klimatyzatora i wpisz jego adres IP. Automatyczne wyszukiwanie używa rozgłoszeń w sieci lokalnej. W osobnej sieci lub przy izolacji klientów Wi-Fi sprawdź dostęp bramki do urządzenia przez UDP na portach `6445` i `20086` oraz TCP na porcie `6444`.
- Wynik wyszukiwania jest ważny 5 minut. W razie potrzeby powtórz wyszukiwanie. Jeśli konto nie widzi urządzenia, sprawdź wybór aplikacji i powiązanie klimatyzatora w aplikacji producenta.
- Po nieudanym odczycie bramka oznacza urządzenie jako niedostępne i ponawia odczyty. Jeśli przestaną napływać komunikaty z łącznika, ważność ostatniego stanu w SUPLA wygasa po 45 s. Brak odczytu temperatury pokojowej dotyczy tylko termometru.

## Zmiana adresu, wyłączenie i dane dostępu

- **Nowy adres IP.** Wyszukaj klimatyzator ponownie, w razie potrzeby wpisując jego nowy adres. Wybierz „Autoryzuj ponownie” przy tym samym urządzeniu. Bramka zachowa numery jego kanałów.
- **Wyłączenie.** Odznacz „Włącz integrację Midea” w ustawieniach systemu. Kanały przejdą w stan offline do wznowienia odczytów. Odnośnik „Włącz Midea” prowadzi z kanału do ustawień. Przy ponownym włączeniu bramka użyje zapisanych danych połączenia.
- **Zapomnienie urządzenia.** W „Zarządzaj połączeniem” wybierz „Zapomnij klimatyzator…”. Bramka usunie lokalne dane dostępu. Kanały pozostaną offline. „Połącz ponownie” na liście kanałów prowadzi do wyszukiwania. Wybierz to samo urządzenie, aby wrócić do jego kanałów.

Sterowanie i odczyty działają w sieci lokalnej. Bramka zapisuje dane dostępu V3 w `config/midea.json`. Chroń ten plik i [kopie zapasowe](kopia-zapasowa.md) jak hasło.

## Stan sprawdzenia

20 grudnia 2026 r. klimatyzator AC V3 odpowiedział po IP z WSL i kontenera Proxmox LXC. Samo rozgłoszenie nie dało odpowiedzi w tej sieci. Wyszukiwanie w WSL z tym adresem na liście znanych urządzeń wykryło moduł w 3 s. Panel sprawdzono w Chromium z API bramki i atrapą klimatyzatora. Kanały sprawdzono z lokalnym brokerem MQTT i testowym serwerem protokołu SUPLA. Zrzuty pokazują dane przykładowe. Logowanie do rzeczywistego konta Midea, działanie pilota razem z bramką i sterowanie z aplikacji SUPLA wymagają potwierdzenia na sprzęcie.
