# Powiadomienia

Bramka może wysyłać wiadomości na telefon przez [Pushover](https://pushover.net), na przykład gdy czujnik wykryje wodę, pralka skończy pranie albo urządzenie przestanie odpowiadać. Otwórz zakładkę „Automatyzacje” (na telefonie „Akcje”) i wybierz odnośnik „Powiadomienia” u góry.

![Sekcja „Powiadomienia” w zakładce „Automatyzacje” (przykładowe dane)](../img/panel-powiadomienia.png)

**Stan sprawdzenia:** napisane i sprawdzone testami jednostkowymi z atrapą serwera Pushover (bez połączenia z Internetem) oraz wyrenderowaniem panelu na przykładowych danych. Prawdziwa wysyłka do Pushover z bramki jeszcze nie była wykonana.

## Konto Pushover

1. Zainstaluj aplikację Pushover na telefonie (płatna jednorazowo po okresie próbnym) i załóż konto. Na stronie Pushover po zalogowaniu widać **klucz użytkownika** (user key).
2. Na stronie Pushover utwórz aplikację („Create an Application/API Token”), np. o nazwie Matter2Supla - dostaniesz **klucz aplikacji** (API token).
3. W panelu rozwiń „Klucze Pushover” (bez zapisanych kluczy ta część jest rozwinięta od razu), wpisz oba klucze (po 30 znaków) i kliknij „Zapisz klucze”. Pole „Urządzenie Pushover” jest opcjonalne - wpisz nazwę telefonu z konta Pushover, jeśli wiadomości mają trafiać tylko na niego.
4. Kliknij „Wyślij wiadomość próbną”. Na telefonie powinna pojawić się „Wiadomość próbna z bramki Matter2Supla.”

Klucze są zapisane w pliku `config/pushover.json` (prawa tylko dla właściciela). Panel ich nie pokazuje - widać tylko 4 ostatnie znaki; puste pole przy zapisie oznacza „bez zmiany”. Klucze nie trafiają do dzienników ani do odpowiedzi panelu, a łącznik wysyła je wyłącznie do `api.pushover.net` i tylko wtedy, gdy są wpisane. „Usuń klucze” kasuje plik.

Pod przyciskami widać liczniki: wysłane, nieudane, pominięte (limit albo pełna kolejka) i wynik ostatniej próby.

## Zdarzenia bramki

| Zdarzenie | Wiadomość | Priorytet |
| --- | --- | --- |
| urządzenie niedostępne | „Urządzenie niedostępne od 30 min: Pralka” - jedna wiadomość dla wszystkich urządzeń, które przestały odpowiadać w tym samym czasie; czas ustawia się polem „Niedostępne dłużej niż (min)” (1-240). Przez 5 minut po starcie łącznika urządzenia dopiero się łączą, więc wtedy nie ma tych zgłoszeń | zwykły |
| powrót urządzenia | „Urządzenie znów dostępne: Pralka” (tylko po wcześniejszym zgłoszeniu niedostępności) | cichy |
| słaba bateria | „Słaba bateria: Czujnik zalania (12%)” przy progu z pola „Słaba bateria poniżej (%)” (1-90); ponownie dopiero po wymianie baterii (wzrost o 10 punktów ponad próg) | zwykły |
| nowa wersja | „Dostępna nowa wersja Matter2Supla: X.Y.Z…” - raz dla każdej wersji, tylko między 9:00 a 21:00 | cichy |
| zalanie | „Zalanie - łazienka: wykryto wodę” z każdego czujnika zalania (i „woda ustąpiła”) | wysoki (ustąpienie: cichy) |
| pudełko radiowe | pudełko zniknęło z sieci, znów odpowiada, odrzuca token bramki albo zostało zresetowane | zwykły, token: wysoki |
| błąd SUPLA | błąd konfiguracji SUPLA w łączniku (np. brak konta, konflikt kanałów), gdy trwa ponad 2 minuty | zwykły |
| uruchomienie łącznika | „Łącznik Matter2Supla uruchomiony (wersja …)” - domyślnie wyłączone | cichy |

Zdarzenia, progi i godziny ciszy są w rozwijanej części „Zdarzenia bramki i godziny ciszy”. Każde zdarzenie włącza się osobno; „Powiadomienia włączone” wyłącza wszystkie naraz (konto zostaje). Obserwowane są urządzenia przypisane do kanałów, członkowie grup świateł i piloty.

## Reguły powiadomień

Kliknij „Dodaj regułę powiadomienia”. W polu „Rodzaj” wybierz wyzwalacz i uzupełnij jego dane. Ustaw priorytet, wpisz własny tekst wiadomości, jeśli go potrzebujesz, i kliknij „Dodaj regułę”.

Reguła powiadomienia wysyła wiadomość, gdy:

- **zdarzenie czujnika** - kanał dwustanowy zmieni stan (np. „okno otwarte”, „wykryto ruch”, „gniazdko włączone”),
- **próg pomiaru** - pomiar przekroczy próg, opcjonalnie przez podaną liczbę minut (te same zasady i histereza co w [regułach progowych](akcje-lokalne.md#reguły-progowe)); do własnego tekstu dopisywana jest bieżąca wartość, np. „Pralka skończyła pranie (1,0 W)”,
- **gest pilota** - użyty zostanie wybrany gest (np. podwójne naciśnięcie jako dzwonek).

Bez własnego tekstu wiadomość opisuje zdarzenie, np. „Ruch - korytarz: wykryto ruch”. Jedna reguła wysyła najwyżej jedną wiadomość na minutę. Przycisk „Próba” wysyła wiadomość reguły z dopiskiem „(próba)”.

Priorytety Pushover:

| Priorytet | Działanie |
| --- | --- |
| cichy (-1) | bez dźwięku i wibracji |
| zwykły (0) | zwykłe powiadomienie |
| wysoki (1) | z dźwiękiem także w godzinach ciszy ustawionych w aplikacji Pushover |
| alarmowy (2) | powtarzany co minutę przez 30 minut, dopóki nie zostanie potwierdzony w aplikacji |

## Godziny ciszy

W godzinach ciszy (okno godzinowe z dniami tygodnia, [zasady jak w regułach](akcje-lokalne.md#okna-godzinowe)) wiadomości o zwykłym priorytecie przychodzą jako ciche. Wysoki i alarmowy - np. zalanie - przychodzą normalnie. Wiadomości próbne zawsze mają swój priorytet.

## Limity i błędy

- Najwyżej 240 wiadomości na godzinę; nadmiar jest pomijany, a następna wiadomość po przerwie zaczyna się od „Pominięto powiadomień: N (limit 240 na godzinę).”
- Kolejka mieści 8 wiadomości; gdy jest pełna, kolejne są pomijane.
- Wysyłka jest ponawiana 3 razy (po 5 s i po 30 s), gdy Pushover nie odpowiada albo zwraca błąd serwera.
- Gdy Pushover odrzuci wiadomość (zły klucz, przekroczony limit konta), wysyłka jest wstrzymana do zmiany kluczy albo udanej wiadomości próbnej; panel pokazuje wtedy czerwoną informację i treść błędu z Pushover.

## Różnice względem bramki ESP

- Dodane zdarzenia: zalanie z każdego czujnika bez osobnej reguły, pudełko radiowe, błąd konfiguracji SUPLA, uruchomienie łącznika (zamiast zgłoszenia restartu po awarii).
- Godziny ciszy (ESP ich nie ma).
- Do 48 reguł powiadomień (ESP: 24) i tekst do 160 znaków (ESP: 68 bajtów).
- Wiadomość o nowej wersji informuje o wydaniu. Aktualizację uruchamiasz samodzielnie na hoście (`sudo ./host/update.sh`) albo po włączeniu tej funkcji przyciskiem panelu ([Aktualizacje](aktualizacje.md#aktualizacja-z-panelu)).
