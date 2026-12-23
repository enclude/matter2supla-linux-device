# Kanały i grupy świateł

Kanały SUPLA bramki w zakładkach „Kanały” i „Grupy” panelu: sterowanie i szczegóły urządzeń, nazwy, grupy świateł, kanały wirtualne, urządzenia bez kanału, usuwanie kanału oraz wymiana urządzenia bez utraty kanału. Jakie urządzenia dostają jaki kanał: [Obsługiwane urządzenia](../informacje/urzadzenia.md).

!!! warning "Typ kanału SUPLA jest trwały"
    **Typu kanału nie da się zmienić.** Usunięcie kanału usuwa też jego historię. Kanały podurządzenia SUPLA usuwa się razem ([Usuwanie kanału](#usuwanie-kanału)). Nowy kanał dostaje zawsze kolejny numer, a urządzenie za kanałem można wymienić bez utraty kanału. Wyjaśnienie w [Trwałości kanałów SUPLA](../informacje/jak-to-dziala.md#trwałość-kanałów-supla).

## Lista kanałów

![Sekcja „Kanały SUPLA”: gniazdko z licznikiem, rozwinięte światło i grupa ze swoimi światłami](../img/panel-kanaly.png)

Nad listą wybierz filtr według funkcji lub dostępności. Przy kilku rodzajach połączeń zobaczysz też filtry **Matter**, **Zigbee** lub **Midea**. Grupa liczy się do rodzaju swoich świateł. Filtr „Offline” obejmuje też kanały bez urządzenia. Przeglądarka zapamiętuje wybór. Przy dłuższej liście pole „Szukaj” zawęża wyniki po nazwie, modelu, numerze węzła lub kanału i stanie (np. `wirtualny`, `wolny`, `odłączony`).

Każdy kanał to jeden wiersz z kolumnami **Nr**, **Kanał** i **Stan**:

- **Nr** - numer kanału SUPLA w zielonym kółku (szare kółko - kanał zależny, np. licznik; „-” - bez kanału).
- **Kanał** - nazwa i oznaczenie połączenia. Grupa świateł ma oznaczenia swoich świateł, a kanał wirtualny ma oznaczenie „wirtualny”. Kliknij nazwę, żeby sprawdzić szczegóły urządzenia.
- **Stan** - jak w aplikacji SUPLA: „włączone”, kolor światła i wartości przy suwakach, „zgaszone (2/2 online)” dla grupy, pomiary licznika, wartości czujnika, położenie rolety. Kanał niedostępny jest wyszarzony, a stan to czerwone „offline”.

Na telefonie w pierwszej linii jest numer, nazwa i przełącznik, niżej stan z przyciskami, a suwaki zajmują całą szerokość.

- **Przełącznik** - włącza i wyłącza urządzenie (dla grupy: wszystkie jej światła). Komenda idzie prosto do urządzenia; przełącznik i stan na liście pokazują to, co potwierdziło urządzenie.
- **Suwaki w wierszu** - światło ma pod nazwą suwaki **Jasność** i **Biel** (0% = ciepła, 100% = zimna; ściemniacz tylko jasność), światło kolorowe dodatkowo **Kolor** (barwa przy pełnym nasyceniu; koło kolorów, gotowe kolory i pole `#rrggbb` są w szczegółach). Polecenie idzie chwilę po zatrzymaniu suwaka (przy długim przesuwaniu co ok. 0,7 s), a w trakcie przesuwania lista się nie odświeża. Suwak jasności zgaszonego światła jest szary.
- **Znajdź** - urządzenie daje o sobie znać przez 15 s (żarówka pulsuje, gniazdko miga diodą); dla grupy robią to wszystkie jej światła. Przydaje się, gdy trzeba ustalić, która żarówka jest którym węzłem. Gdy przy starcie bramki urządzenie jest jeszcze offline, bramka zachowuje w konfiguracji SUPLA informację o obsłudze „Znajdź”. Przycisku w panelu użyjesz po powrocie urządzenia do sieci. Liczniki energii i czujniki tylko raportują stan, więc nie mają przełącznika ani przycisku „Znajdź”.
- **Wykres** - przy liczniku energii, otwiera jego wykres w zakładce Energia.
- **Roleta** - zamiast przełącznika ma w wierszu przyciski **▲ Otwórz**, **■ Stop** i **▼ Zamknij** oraz suwak **Zamknięcie** 0-100% (0 = otwarta, 100 = zamknięta, jak w SUPLA). Stan pokazuje położenie i ruch: „otwarta”, „zamknięta”, „zamknięta w 37%”, „otwiera się”, „zamyka się”, „kalibracja w toku” albo „pozycja nieznana”. Roleta, która nie zna swojej pozycji (bez funkcji Matter PA_LF), suwaka nie ma - tylko otwórz, zamknij i stop. Kalibruje się w samym urządzeniu, nie z panelu ani z SUPLA. Sprawdzone tylko testami - bez prawdziwej rolety.
- **Roleta (2 przekaźniki)** - te same przyciski i suwak, ale polecenia idą do silnika czasowego w `supla-device`, a nie prosto do przekaźników, więc pozycja liczy się tak samo jak przy poleceniach z SUPLA. Stan w wierszu pochodzi z raportu `supla-device`; bez niego („brak raportu z supla-device”, np. bez konta SUPLA albo przy zatrzymanym kontenerze `supla`) panel nie wysyła poleceń. Suwak pozycji działa dopiero po ustawieniu czasów otwierania i zamykania w SUPLA Cloud (do tego czasu stan ma dopisek „ustaw czasy w SUPLA Cloud”). W szczegółach są endpointy obu przekaźników i ich bieżący stan. Sprawdzone testami i na atrapie panelu - bez prawdziwego urządzenia.
- **Po powrocie zasilania** i inne ustawienia zapisywane w samym urządzeniu - w szczegółach, [niżej](#ustawienia-w-urządzeniu).
- **Szczegóły** - rozwija wiersz: rodzaj urządzenia, producent, model, wersja firmware, węzeł i endpoint Matter (dla Zigbee adres IEEE i dane sieci - [Zigbee](zigbee.md#szczegóły-urządzenia-zigbee)), kanał SUPLA, [data sparowania](panel.md#data-sparowania), grupy, do których światło należy, koło kolorów (światła kolorowe), ustawienia w urządzeniu, zapisany kod parowania urządzenia Matter („Kod parowania: zapisany <data>” z przyciskami Pokaż, Kopiuj, Zmień kod, Usuń zapisany kod albo „Dodaj kod” - [Zapisane kody parowania](../pierwsze-kroki/parowanie.md#zapisane-kody-parowania)), endpointy i klastry, oraz przyciski „Zmień nazwę” ([niżej](#nazwy-kanałów)), „Usuń z SUPLA…” ([niżej](#usuwanie-kanału)) i „Diagnostyka” ([Panel WWW](panel.md#zrzut-diagnostyczny)).

Licznik energii stoi pod swoim gniazdkiem jako wcięty wiersz „↳ licznik energii” z pomiarami. Pod grupą rozwiń „Żarówki w grupie (N)”, aby sterować każdym światłem osobno. Przy świetle bez własnego kanału zobaczysz przełącznik i suwaki, a jeśli pozwala na to konfiguracja, również przycisk „Dodaj kanał”. Przy świetle z własnym kanałem suwaki są w szczegółach i w wierszu kanału.

Bez hasła panelu przełączniki, suwaki i przyciski są wyłączone (panel tylko do podglądu).

Nowo sparowane urządzenie obsługiwanego typu pojawia się tu **samo** jako kolejny kanał, a `supla-device` restartuje się z nową konfiguracją. Automat można wyłączyć (`auto_add: false` w `config/devices.yaml`) - wtedy kanał dodaje się przyciskiem „Dodaj kanał” na liście urządzeń bez kanału.

Gdy przy przełączniku Zigbee pojawi się błąd, sprawdź [jak bramka potwierdza włączenie i wyłączenie](zigbee.md#co-oznacza-brak-potwierdzenia-po-kliknięciu-przełącznika).

## Gniazdko z licznikiem energii

W IKEA GRILLPLATS przekaźnik zajmuje EP 1, a pomiary EP 2. Każdy ma osobny numer kanału SUPLA. Gdy automatyczne dodawanie kanałów jest wyłączone, w wersji 0.9.0 i starszych dodaj oba osobno w „Kanały” → „Urządzenia bez kanału”. Jeśli gniazdko już jest na liście kanałów, wybierz tylko EP 2 tego samego węzła. Nie usuwaj istniejącego przekaźnika.

**Od wersji 0.9.1** przy GRILLPLATS wybierz **Dodaj z licznikiem**. Od wersji 0.10.2 gniazdko i jego wolny licznik są wtedy widoczne w jednym wpisie. Po potwierdzeniu powstaną dwa kanały. Przycisk pojawia się, gdy bramka wykryła wolny licznik i nie wykluczono go w panelu. Jeśli przekaźnik ma już kanał, użyj **Dodaj licznik**. Aktualizacja sama nie dopisuje brakujących liczników przy wyłączonym automatycznym dodawaniu.

Pod wspólnym nagłówkiem w SUPLA Cloud nadal widać dwa kanały. Od wersji 0.9.1 bramka przekazuje domyślne powiązanie, gdy urządzenie ma jeden przekaźnik i jeden licznik. Możesz je sprawdzić w ustawieniach przełącznika w Cloud w polu powiązanego kanału pomiarowego. Serwer zachowuje wcześniejszy wybór użytkownika.

## Podurządzenia SUPLA

Od wersji 0.7.0 nowe urządzenie Matter lub Zigbee z kanałem dostaje w SUPLA własne podurządzenie. Gniazdko i jego licznik energii mają osobne numery kanałów pod wspólnym nagłówkiem. Bramka przesyła nazwę podurządzenia i wersję oprogramowania, jeśli urządzenie ją podało. Numery seryjne pozostają poza SUPLA.

Nowy kanał otrzymuje jako podpis początkowy nazwę z panelu (od 0.15.0 każdego typu, wcześniej tylko przekaźniki i termostaty Midea). Kanał bez nazwy dostaje nazwę funkcji, np. „Ściemniacz”. Podpis już zarejestrowanego kanału edytuj w SUPLA Cloud. Nagłówek urządzenia z jednym kanałem (licznik się nie liczy) ma nazwę tego kanału, a przy kilku kanałach nazwę urządzenia. Zmiana nazwy w panelu trafia do SUPLA przy następnym wygenerowaniu konfiguracji, np. po restarcie łącznika. Jeśli zamiast nazwy podurządzenia widzisz tylko jego numer, odśwież stronę Cloud po rejestracji.

Zastane samodzielne kanały zachowują numery, nazwy w SUPLA i historię. Nowe funkcje dopisane do takiego urządzenia również dostają samodzielne kanały. Grupy świateł i kanały wirtualne mają własne kanały poza podurządzeniami.

Jeśli urządzenie obsługuje identyfikację, polecenie identyfikacji z SUPLA Cloud trafia do kanału, który ją obsługuje. Przykładowo żarówka może na chwilę zamigać. Po odłączeniu lub zamianie sprzętu na model bez tej funkcji przycisk w Cloud może pozostać widoczny. Bramka wtedy pomija polecenie. Nazwę podurządzenia możesz zmienić z panelu. Bramka przekaże ją przy rejestracji, a podpisy istniejących kanałów możesz nadal zmieniać w SUPLA.

![Szczegóły kanału światła należącego do podurządzenia](../img/panel-podurzadzenie.png)

**Stan sprawdzenia.** Rejestrację, metadane i przekazanie polecenia Identify sprawdzono w kontenerze z atrapą SUPLA i lokalnym MQTT. Widok szczegółów sprawdzono w Chromium na przykładowych danych.

## Ustawienia w urządzeniu

W szczegółach kanału, w bloku **Ustawienia w urządzeniu**, są ustawienia zapisywane w samym urządzeniu (nie w SUPLA ani w bramce) - tak samo dla Matter i Zigbee. Panel pokazuje tylko te, które urządzenie ma (Matter - z listy atrybutów klastra, Zigbee - z odczytu), z bieżącą wartością:

| Ustawienie | Wybór | Atrybut | Dla |
| --- | --- | --- | --- |
| **Po powrocie zasilania** | wyłączona / włączona / stan poprzedni / przełącz | OnOff `StartUpOnOff` | gniazdka, przekaźniki, światła |
| **Jasność po powrocie zasilania** | poprzednia / minimalna / wartość % | LevelControl `StartUpCurrentLevel` | światła |
| **Barwa po powrocie zasilania** | poprzednia / wartość 0-100 (0 = najcieplejsza; obok przybliżenie w kelwinach) | ColorControl `StartUpColorTemperatureMireds` | światła z regulacją bieli |
| **Jasność po włączeniu** | poprzednia / wartość % | LevelControl `OnLevel` | światła |
| **Czas włączania i wyłączania** | sekundy (0-60, co 0,1 s) | LevelControl `OnOffTransitionTime` | światła |

- Wybór z listy zapisuje się od razu; wartość liczbową zatwierdza „Zapisz” albo Enter. Po zapisie łącznik **odczytuje atrybut z urządzenia** i pokazuje wynik, np. „Po powrocie zasilania: wyłączona - potwierdzone odczytem z urządzenia”. Gdy urządzenie odrzuci zapis (np. wartość spoza zakresu), nie odpowie w ciągu 15 s albo po zapisie zgłasza inną wartość, panel mówi to wprost.
- **Grupa świateł** - zapis idzie do każdego jej światła, które ma to ustawienie, a wynik jest podany dla każdego z osobna („zapisano w 3 z 4 świateł grupy. Nie udało się: ...”). Gdy światła mają różne wartości, lista pokazuje „różne w światłach”.
- **Odczytaj z urządzenia** - odczyt wszystkich ustawień wprost z urządzenia, np. po zmianie w innej aplikacji.
- Urządzenie niedostępne albo uśpione (na baterii) nie przyjmie zapisu - panel pokazuje błąd zamiast czekać.
- Panel bez hasła pokazuje ustawienia, ale ich nie zmienia.

**Czas przejścia poleceń bramki** (tylko kanały świateł i grup) to ustawienie bramki, nie urządzenia: jak długo trwa płynna zmiana jasności i barwy po poleceniu z SUPLA albo panelu. Domyślnie 0,3 s; „Domyślny” wraca do tej wartości. Zapisuje się w `config/devices.yaml` (pole `transition`, w dziesiątych częściach sekundy) i nie restartuje `supla-device`. Samo włączenie i wyłączenie nie ma czasu przejścia w poleceniu - jego płynność ustawia „Czas włączania i wyłączania” w urządzeniu.

### Maksymalna jasność światła Zigbee

Ustaw **Maksymalną jasność**, gdy światło lub jego zasilacz nie działa stabilnie przy pełnej mocy. Wartość 10-100% dotyczy konkretnego urządzenia Zigbee, także gdy steruje nim grupa. Przy ustawieniu 96% polecenie 100% z SUPLA lub panelu daje 96% w urządzeniu, a niższe wartości są przeliczane proporcjonalnie. SUPLA i panel nadal pokazują 0-100%. „Jasność po włączeniu” i „Jasność po powrocie zasilania” używają tej samej skali.

- W szczegółach grupy każde światło Zigbee ma osobny wiersz. Światło bez ograniczenia zachowuje pełny zakres. Przy różnych ograniczeniach bramka wysyła polecenia jasności do każdego światła osobno.
- Jeśli światło świeci jaśniej niż nowe maksimum, bramka przyciemnia je raz, zaraz po zapisie. „Przywróć 100%” usuwa ograniczenie i nie zmienia bieżącej jasności.
- Pilot powiązany bezpośrednio z lampą omija to ustawienie. Jasność powyżej maksimum panel pokazuje jako 100% i jej nie koryguje.
- Zgaszone światło pamięta poprzednią jasność. Jeśli jest wyższa niż maksimum, zwykłe włączenie z SUPLA lub panelu ustawia jasność na maksimum. Jeśli „Jasność po włączeniu” lub „Jasność po powrocie zasilania” ma wpisaną wartość %, zapisz ją ponownie po ustawieniu ograniczenia.
- Światła Matter nie mają tej opcji.

Ustawienie zostaje po restarcie i jest w kopii zapasowej bramki. Usunięcie urządzenia z sieci Zigbee je kasuje. Sprawdzone testami na atrapie sieci Zigbee i w Chromium, na sprzęcie niesprawdzone.

### Stan sprawdzenia ustawień

**Stan sprawdzenia:** napisane i sprawdzone testami (atrapa kontrolera Matter na zrzutach prawdziwych żarówek KAJPLATS i gniazdka GRILLPLATS, atrapa sieci Zigbee: brak atrybutu, wartość „poprzednia”, odmowa zapisu, inna wartość po zapisie, brak odpowiedzi, grupa) oraz w prawdziwym Chromium na atrapie łącznika. **Na sprzęcie (2026-12-17, właściciel, żarówka Zigbee Adeo ZBEK-5):** „Po powrocie zasilania” działa w obie strony - ustawione „wyłączona”: po powrocie prądu żarówka zostaje zgaszona, ustawione „włączona”: zapala się; zapis potwierdzony odczytem w ok. 200 ms, żarówka wróciła do sieci w ciągu kilku sekund. Pozostałe ustawienia (jasność i barwa po powrocie zasilania, jasność po włączeniu, czas włączania i wyłączania) żarówka zwraca przy odczycie, ale ich działania nie sprawdzano. Urządzenia Matter i grupy niesprawdzone.

### Dlaczego jasność po włączeniu mogła spaść ze 100% do kilku procent?

Niektóre żarówki Zigbee zgłaszają jasność w trakcie rozjaśniania i pomijają raport końcowy. SUPLA mogła zapamiętać taką wartość na kolejne włączenie. W grupie o wskazaniu decyduje pierwsze świecące urządzenie.

Od wersji 0.13.1 bramka pokazuje zadaną jasność w czasie przejścia i przez dodatkowe 1,1 s. Jeśli raport nadal się różni, jeden raz pyta o jasność tylko tę żarówkę Zigbee. Pokazuje wynik odczytu, także gdy ktoś zmienił jasność pilotem. Przy braku odpowiedzi pozostawia wartość z polecenia do następnego raportu. Nowe polecenie jasności lub zgaszenie światła przerywa poprzednie sprawdzenie.

W żarówkach Zigbee **IKEA TRÅDFRI** zmiana bieli w trakcie rozjaśniania może zatrzymać lampę na kilku procentach jasności. Od wersji 0.13.2 bramka pomija powtórną komendę bieli w grupie z taką żarówką, gdy wszystkie lampy z tej grupy Zigbee są dostępne, pracują w trybie bieli i potwierdziły żądaną temperaturę. Gdy trzeba wysłać obie komendy, bramka ustawia biel lub kolor od razu, a jasność zmienia w wybranym czasie. Przy wspólnej ramce dotyczy to wszystkich lamp Zigbee w tej grupie. Światła Matter nadal dostają polecenia osobno.

Jeśli lampa nadal włącza się na zapamiętanym niskim poziomie, ustaw suwakiem żądaną jasność i sprawdź „Jasność po włączeniu” w ustawieniach urządzenia.

## Termostat i termometr Midea

Połącz [klimatyzator w zakładce „Midea”](midea.md) i wybierz „Dodaj do SUPLA…”. Termometr pokojowy jest opcjonalny. Pojawi się pod termostatem tego samego urządzenia. „Steruj w Midea” otwiera kartę z trybem i nastawą. Możesz używać tej karty również bez kanałów SUPLA.

Wyłączenie integracji lub zapomnienie klimatyzatora pozostawia kanały offline. Przycisk „Usuń z SUPLA…” usuwa całe podurządzenie wraz z historią. [Sprawdź zasady usuwania](#usuwanie-kanału).

## Licznik trójfazowy DTSU

Włącz [odczyt DTSU](dtsu.md) w „Ustawienia” → „System”. Gdy pojawi się świeży pomiar, w „Urządzenia bez kanału” wybierz „Dodaj kanał SUPLA”. Wszystkie fazy zajmują jeden numer. Oprócz pomiarów faz i częstotliwości możesz [przekazywać do SUPLA obie sumy w kWh](dtsu.md#energia-w-supla). Lokalną historię poboru i oddawania sprawdzisz w zakładce [Energia](energia.md).

## Nazwy kanałów

**Zmień nazwę** (w szczegółach kanału) zapisuje nazwę lokalną w panelu. Samodzielny kanał dostaje tę nazwę w SUPLA przy pierwszej rejestracji, np. po zmianie konta lub serwera. Dla podurządzenia bramka aktualizuje również wspólny nagłówek w SUPLA podczas rejestracji. Nazwać możesz też urządzenie bez kanału. Po dodaniu kanału bramka wykorzysta tę nazwę.

Nazwę można nadać już przy parowaniu (pole „Nazwa”, [Parowanie](../pierwsze-kroki/parowanie.md#pole-nazwa)). Nazwa zmieniona w SUPLA Cloud albo w aplikacji nie wraca do panelu.

## Grupy świateł

Panel zapamiętuje rozwinięte grupy, podgląd pasujących świateł oraz listy „Żarówki w grupie” w zakładce **Kanały**. Możesz odświeżyć stronę w tej samej karcie przeglądarki. Przed przeładowaniem zapisz zmiany składu grupy.

W podglądzie dostępnych świateł i w składzie grupy obok nazwy własnej zobaczysz model żarówki lub sterownika, jeśli urządzenie go podało. Gdy nazwa zawiera już model, panel go nie powtarza.

Przy tworzeniu grupy wybierz zakres wspólnego sterowania i rozwiń „Pasujące światła”. Podgląd pokazuje pasujące lampy, których urządzenia nie należą jeszcze do żadnej grupy, także gdy chwilowo są offline. Sam podgląd niczego nie zapisuje.

![Sekcja „Grupy świateł”](../img/panel-grupy.png)

Grupa to **jeden kanał SUPLA** dla jednego lub kilku świateł. Może łączyć Matter i Zigbee. Światło może zachować własny kanał lub należeć do grupy bez osobnego kanału.

- **Utwórz grupę** - tworzy pustą grupę, jeszcze bez kanału SUPLA. Kanał powstaje dopiero po dodaniu pierwszego światła (zaznaczeniem w składzie albo parowaniem z wyborem „Do grupy”), więc grupa utworzona na próbę niczego w SUPLA nie zajmuje. Raz nadany kanał zostaje, także gdy grupa znów będzie pusta.
- **Zmień nazwę** (od wersji 0.9.1) - rozwiń grupę w zakładce „Grupy”, wybierz **Zmień nazwę**, wpisz nową nazwę i wybierz **Zapisz nazwę**. Działa również dla pustej grupy. Zmiana zachowuje skład i numer kanału. Podpis już zarejestrowanego kanału zmienisz oddzielnie w SUPLA Cloud.
- **Skład** - po rozwinięciu grupy zaznacza się światła i zapisuje przyciskiem „Zapisz skład”. Lista składu pokazuje obecnych członków oraz pasujące lampy z urządzeń, które nie należą do innej grupy.
- Światło bez własnego kanału po wyjęciu z grupy trafia na listę urządzeń bez kanału.

![Zmiana nazwy grupy w panelu bramki](../img/panel-grupa-nazwa.png)

**Sterownik IKEA TRÅDFRI Driver 10W** obsługuje grupę WW (sama jasność). W „Grupy” rozwiń istniejącą grupę WW lub utwórz nową, zaznacz sterownik i zapisz skład. Nie musisz dodawać mu osobnego kanału.

Od wersji 0.9.1 możesz też zacząć w „Kanały” → „Urządzenia bez kanału”. Otwórz **Szczegóły** światła i wybierz **Przypisz do grupy**. Lista zawiera pasujące grupy i opcje utworzenia nowych. Dla sterownika z samą jasnością wybierz grupę WW lub **Nowa grupa WW**. Przed zapisem panel pokaże, czy powstanie kanał grupy.

![Tworzenie grupy WW dla sterownika bez własnego kanału](../img/panel-grupa-ww.png)

Od wersji 0.9.0 w grupie mogą być światła o różnych możliwościach. Każde musi obsługiwać pełny zakres regulacji grupy. Ta sama zasada obowiązuje przy zmianie składu i parowaniu z wyborem „Do grupy”, dla Matter i Zigbee. Urządzenie może należeć do jednej grupy. Jeśli ma kilka świateł, wszystkie przypisane endpointy muszą należeć do tej samej grupy.

Jeśli urządzenie już należy do kilku grup z wcześniejszej wersji, bramka zachowuje te przypisania. W edycji składu usuń je ręcznie z pozostałych grup. Aby przenieść urządzenie, usuń z dotychczasowej grupy wszystkie jego światła, a potem dodaj wybrane światła w nowej grupie.

| Rodzaj grupy | Pasujące światła | Kanał SUPLA | Wspólna regulacja |
| --- | --- | --- | --- |
| Sama jasność | WW, WS, CWS | ściemniacz (`MatterDimmer`) | jasność |
| Regulacja bieli (WS) | WS, CWS | ściemniacz CCT | jasność i temperatura bieli |
| Kolorowa (CWS) | CWS | ściemniacz CCT + RGB | jasność, temperatura bieli i kolor |

WW oznacza światło o stałej barwie bieli ze ściemnianiem. WS pozwala regulować temperaturę bieli, a CWS dodatkowo kolor. Rodzaj grupy wybierasz przy tworzeniu. Przy zmianie składu grupa zachowuje numer i typ kanału SUPLA, a światło zachowuje swój typ oraz wszystkie funkcje przy sterowaniu indywidualnym.

Zachowanie grupy:

- polecenie z SUPLA albo z panelu trafia do wszystkich dostępnych świateł grupy i obejmuje tylko funkcje wspólne dla tego rodzaju grupy;
- grupa jest „włączona”, gdy świeci którekolwiek światło. Jasność i pozostałe wartości właściwe dla rodzaju grupy pochodzą z pierwszego świecącego światła;
- grupa jest „niedostępna” dopiero wtedy, gdy nie odpowiada żadne światło.

Grupa z jednym światłem też ma sens: po wymianie żarówki podmienia się skład grupy, a kanał SUPLA z nazwą, harmonogramami i historią zostaje. Żarówka z własnym kanałem po wymianie traci kanał razem z historią (trzeba go usunąć albo podpiąć pod niego nową żarówkę).

## Kanały wirtualne

![Dodawanie wirtualnego przełącznika „Tryb wakacyjny”](../img/panel-wirtualne.png)

Pod listą kanałów jest sekcja „Kanały wirtualne”. Kanał wirtualny to kanał SUPLA bez urządzenia - stan trzyma bramka i przetrwa on restart; zmienia się go z aplikacji SUPLA, harmonogramem, sceną albo z panelu. Działa także wtedy, gdy kontroler Matter nie odpowiada. Rodzaje:

- **Przełącznik** - włącz / wyłącz (kanał przekaźnika w SUPLA);
- **Ściemniacz** - sama jasność;
- **Żarówka z regulacją bieli** - jasność i biel (kanał „ściemniacz CCT”);
- **Żarówka RGB** - jasność, biel i kolor (kanał „ściemniacz CCT + RGB”); jak prawdziwa żarówka świeci w danej chwili bielą albo kolorem.

Obsługa:

- **Dodaj kanał wirtualny** (rozwijane) → **Utwórz kanał wirtualny** - wybór rodzaju i nazwy (puste pole: nazwa z rodzaju i numeru, np. „Przełącznik wirtualny 1”). Licznik przy nagłówku pokazuje czynne kanały wirtualne; limit to 16, po jego osiągnięciu przycisk jest nieaktywny.
- Na liście kanałów kanał wirtualny ma etykietę **wirtualny**, a pod nazwą swój rodzaj zamiast modelu i węzła. Steruje się nim jak prawdziwym urządzeniem: przełącznikiem i suwakami w wierszu, a kolorem także kołem kolorów w szczegółach (te same elementy co dla świateł Matter). „Zmień nazwę” działa jak dla innych kanałów.
- **Usuń kanał wirtualny** (w szczegółach) - kanał SUPLA zostaje jako **wolny kanał (offline)**, bez zmian w SUPLA. Następny kanał wirtualny tego samego rodzaju przejmie jego numer (całkiem usuwa się kanał przyciskiem „Usuń z SUPLA…”, [niżej](#usuwanie-kanału)); przed utworzeniem panel mówi, czy powstanie nowy kanał, czy zostanie przejęty wolny. Przejęty kanał zaczyna jako wyłączony, a SUPLA zachowuje nazwę nadaną mu wcześniej w Cloud.

Szczegóły (tematy MQTT, typy kanałów, plik stanu): [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md#kanały-wirtualne). Panel sprawdzony wyrenderowaniem na przykładowych danych; sterowanie z aplikacji SUPLA niesprawdzone.

## Urządzenia bez kanału

Od czterech pozycji możesz przeszukać tę listę po nazwie, modelu lub adresie. „Kanały” i „Grupy” pokazują nazwę wyjścia Zigbee, a jeśli jej brakuje, nazwę urządzenia z importu Zigbee2MQTT. Przy kilku wyjściach numer endpointu pozwala je odróżnić. Istniejące kanały zachowują własne nazwy.

![Sekcja „Urządzenia bez kanału”](../img/panel-bez-kanalu.png)

Po [imporcie sieci i sparowań z ESP](import-z-esp.md) bramka może znać tylko nazwę urządzenia. **Offline** oznacza, że kontroler nie ma z nim kontaktu. Sprawdź zasilanie, a dla Thread także radio i trasę IPv6 w „Sieć” → „Radia”. **Online - bramka czeka na opis funkcji** oznacza, że urządzenie jest dostępne, ale brakuje jeszcze danych do dobrania kanału. Odczekaj kilka minut. Nie paruj urządzenia ponownie.

Od wersji 0.8.3 rozpoznanym urządzeniem możesz sterować lokalnie bez zakładania kanału SUPLA. Użyj przełącznika przy gniazdku, przekaźniku lub świetle, suwaków przy świetle albo przycisków rolety z własnym sterownikiem. **Dodaj kanał** wybierz, gdy chcesz udostępnić urządzenie w SUPLA. Nazwę, diagnostykę i opcje usuwania znajdziesz w „Szczegółach”.

Na liście mogą się też pojawić

- kilka czujników na jednym endpoincie (ALPSTUGA: temperatura i wilgotność, CO2, PM2.5): przy ręcznym dodawaniu przycisk dodaje ten kanał, na którym go naciśnięto, ale zdejmuje też blokadę „bez kanału” z całego endpointu, więc pozostałe czujniki dopiszą się wtedy same;
- typy jeszcze nieobsługiwane (np. zamki i termostaty Matter) - można je sparować i pobrać diagnostykę, na podstawie której dopisuje się obsługę;
- światła z regulacją bieli przy `lights_as_channels: false` ([ustawienia](../informacje/jak-to-dziala.md#plik-configdevicesyaml)) - bez kanału SUPLA, ale z przełącznikiem oraz suwakami jasności i bieli w wierszu. Domyślnie takie światło dostaje kanał „ściemniacz CCT” i te same suwaki są w sekcji kanałów. Światło kolorowe (KAJPLATS CWS) dostaje kanał „ściemniacz CCT + RGB”, a w szczegółach ma dodatkowo selektor koloru: koło barwy i nasycenia (kąt to barwa, odległość od środka to nasycenie, środek jest biały), osiem gotowych kolorów i pole `#rrggbb` z podglądem. Kolor trafia do żarówki po puszczeniu myszy lub palca (w trakcie przeciągania widać tylko podgląd, a odświeżanie listy jest wstrzymane), a jasność reguluje suwak w wierszu. Wybór koloru przełącza żarówkę na tryb koloru, suwak bieli z powrotem na biel. Żarówka kolorowa sparowana przed tą funkcją jest rozpoznawana jako światło z regulacją bieli bez kanału; po aktualizacji łącznika zmienia rodzaj na „światło kolorowe” i kanał można jej dodać przyciskiem „Dodaj kanał”.
- urządzenia sparowane z wyborem „Bez kanału SUPLA” - mają przycisk „Dodaj kanał”, a światła także suwaki w wierszu;
- dwa przekaźniki, np. TS0002 - domyślnie widzisz dwa niezależne przełączniki. Od wersji 0.9.1 opcja **Dodaj jako roletę** jest w szczegółach każdego z tych wyjść, dopóki oba są wolne. W 0.9.0 jest w osobnym wierszu. Użyj jej tylko dla napędu rolety.

Pod urządzeniem Matter jest wiersz „Kod parowania” - zapisany kod z naklejki (Pokaż, Kopiuj, Usuń) albo „Dodaj kod”, tak jak w szczegółach kanału: [Zapisane kody parowania](../pierwsze-kroki/parowanie.md#zapisane-kody-parowania).

Przycisk **Usuń z kontrolera** rozparowuje urządzenie bez kanału (kontroler wysyła do niego RemoveFabric, a gdy nie odpowiada - usuwa je tylko u siebie). Żeby użyć go ponownie, trzeba je zresetować i sparować od nowa. Przy urządzeniu Zigbee ten sam przycisk nazywa się **Usuń z sieci Zigbee** i wysyła polecenie opuszczenia sieci ([Zigbee](zigbee.md#parowanie)). Urządzenia z kanałem albo w grupie najpierw się odłącza.

Aby sterować pojedynczym światłem bez własnego kanału, rozwiń „Żarówki w grupie” pod kanałem grupy. W jego wierszu są przełącznik i suwaki odpowiednie dla tego światła. Kolor żarówki CWS ustawisz w jej „Szczegółach”, także w grupie z samą jasnością. Jeśli filtr ukryje grupę, znajdziesz światło w „Urządzeniach bez kanału”.

Kanał dla typu nieobsługiwanego powstaje dopiero po dodaniu obsługi danego typu, właśnie dlatego, że później nie da się go zmienić.

## Usuwanie kanału

!!! warning "Pozostaw przynajmniej jeden zarejestrowany kanał"
    Zanim usuniesz ostatnie podurządzenie lub ostatni kanał, dodaj inny kanał i poczekaj na jego rejestrację. Panel sprawdza ten warunek. Przy usuwaniu bezpośrednio w SUPLA Cloud sprawdź go samodzielnie. Po usunięciu ostatniego kanału serwer może zablokować dodawanie kolejnych.

Kanał samodzielny usuwa się pojedynczo. Dla podurządzenia SUPLA usunięcie obejmuje wszystkie jego kanały. Historia, sceny i harmonogramy usuniętych kanałów przepadają. Żeby kanał tylko schować, wyłącz w SUPLA Cloud przy kanale „Pokaż w urządzeniach klienckich”.

**Najpierw usuń w SUPLA Cloud.** Otwórz urządzenie bramki, wybierz kanał lub podurządzenie, kliknij „Usuń” i potwierdź. Przy kolejnym połączeniu serwer zgłasza brak usuniętych numerów. Łącznik aktualizuje konfigurację i bramka rejestruje się ponownie. Urządzenie zostaje sparowane. Jeśli nie ma już kanałów, trafia na listę urządzeń bez kanału. Aby ponownie udostępnić jego funkcje, wybierz „Dodaj kanał”.

**Z panelu.** W szczegółach kanału wybierz „Usuń z SUPLA…”. Dla podurządzenia potwierdzenie wymienia wszystkie numery, które zostaną wycofane. Gdy zatwierdzisz, bramka przestanie je wysyłać. **Bramka będzie w SUPLA offline**, dopóki nie usuniesz odpowiedniego kanału albo całego podurządzenia także w SUPLA Cloud. W Cloud przy brakującym kanale zobaczysz „Konflikt: Tego kanału brakuje na urządzeniu”.

![Potwierdzenie usunięcia obu kanałów podurządzenia](../img/panel-usun-podurzadzenie.png)

Co dzieje się z urządzeniem za kanałem:

- gniazdko i jego licznik w tym samym podurządzeniu znikają razem. Jeśli zostały wcześniej zarejestrowane jako samodzielne kanały, możesz usunąć jeden z nich;
- grupa świateł znika, a jej światła trafiają na listę bez kanału;
- kanał wirtualny i kanał odłączonego urządzenia po prostu znikają;
- roleta na dwóch przekaźnikach: oba przekaźniki trafiają na listę bez kanału.

Numery kanałów:

- usunięty numer nie wraca: nowy kanał dostaje najwyższy użyty numer + 1. Lista „Usunięte z SUPLA” pod kanałami pokazuje usunięte numery, kiedy i gdzie je usunięto. Numerów jest 128 (0-127); po ich wyczerpaniu dodanie kanału kończy się komunikatem błędu;
- zmiana typu kanału to usunięcie kanału i ponowne dodanie urządzenia (pod nowym numerem);
- kanał dopisany zaraz po usunięciu innego czeka do pierwszej udanej rejestracji (serwer do tego czasu nie przyjmuje nowych kanałów), potem dopisuje się sam.

Panel pokazuje też konflikty, których łącznik nie rozwiązuje sam: serwer ma kanał, którego bramka nie zna (np. po odtworzeniu starszej kopii) - usuń go w SUPLA Cloud albo odtwórz kopię z tym kanałem; kanał ma w SUPLA Cloud inny typ niż w bramce - usuń go w SUPLA Cloud i dodaj urządzenie ponownie. Stan rejestracji („Bramka w SUPLA: zarejestrowana”) jest w zakładce „Ustawienia” → „System”, pod kontem SUPLA. Jak to działa: [Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów).

**Stan sprawdzenia:** napisane i sprawdzone testami jednostkowymi oraz wyrenderowaniem panelu. Na prawdziwym serwerze SUPLA (Cloud 26.11.01) sprawdzona rejestracja osobnego urządzenia testowego z flagami usuwania kanałów; samo usuwanie kanału w SUPLA Cloud - w trakcie sprawdzania.

## Zamiana i odłączanie urządzeń

Urządzenie za kanałem można wymienić (np. gniazdko po awarii) albo odłączyć, a kanał w SUPLA zostaje z numerem, nazwą, historią i harmonogramami. Przyciski są w szczegółach kanału urządzenia Matter; każda zmiana pyta o potwierdzenie i kończy się komunikatem z wynikiem. Zasady dopasowania i rozpoznawania: [niżej](#zasady-zamiany-i-odłączania).

- **Odłącz urządzenie** - wszystkie kanały urządzenia (gniazdko razem z licznikiem) zostają w SUPLA jako offline, a światło wychodzi z grup. Drugie pytanie: „Usunąć też to urządzenie z kontrolera Matter?” - „Anuluj” zostawia je sparowane na liście urządzeń bez kanału (gotowe do ponownego podłączenia), „OK” je rozparowuje.
- **Odłączony kanał** ma na liście znacznik „odłączony”, stan „odłączony - offline w SUPLA”, zachowaną nazwę (można ją zmienić) i numer węzła, który go obsługiwał („był: węzeł N”). Nie ma przełącznika.
- **Zamień urządzenie / Podłącz urządzenie** - lista sparowanych urządzeń bez kanału, które pasują rodzajem (przekaźnik za przekaźnik, światło za takie samo światło, czujnik za taki sam czujnik); pozostałe są wymienione pod listą jako „nie pasują rodzajem”. Przy odłączonym kanale na liście jest też „to samo urządzenie”, jeśli nadal jest sparowane - to ponowne podłączenie. Wybrane urządzenie przejmuje wszystkie kanały i miejsca w grupach dotychczasowego; licznik energii przechodzi, gdy nowe urządzenie go ma, a inaczej zostaje odłączony. Dotychczasowe urządzenie trafia na listę bez kanału. Nowe urządzenie można też sparować od razu na miejsce starego: w zakładce „Urządzenia” wybierz „Po sparowaniu: zastąp urządzenie w kanale N” ([Parowanie](../pierwsze-kroki/parowanie.md#zamiana-urządzenia-i-ponowne-parowanie)).
- **Zamień w grupę** (samodzielny kanał pojedynczego światła) - kanał staje się grupą świateł z tym światłem. Numer, typ, nazwa i historia w SUPLA zostają. Do grupy można potem dołączać kolejne światła. Zmiana jest jednokierunkowa. Dla światła w podurządzeniu utwórz osobną grupę w zakładce „Grupy”.
- **Po resecie i ponownym parowaniu** (informacja w szczegółach) - czy łącznik zna już certyfikat urządzenia. Jeśli tak, urządzenie zresetowane i sparowane ponownie samo wraca do swoich kanałów, nazw i grup.

**Stan sprawdzenia panelu:** napisane, sprawdzone testami jednostkowymi i wyrenderowaniem panelu z atrapą kontrolera (lista, szczegóły, ponowne podłączenie przyciskiem); na prawdziwych urządzeniach i w SUPLA niesprawdzone.

### Zasady zamiany i odłączania

Typu kanału nie wolno zmienić, ale **urządzenie za kanałem można wymienić**: numer kanału, typ, nazwa, historia i ustawienia w SUPLA zostają, zmienia się tylko węzeł Matter, z którego kanał bierze stan. Zasady są przeniesione z wersji ESP.

**Odłączenie** dotyczy całego urządzenia (węzła), nie pojedynczego kanału: wszystkie jego kanały (np. gniazdko i licznik) dostają `detached: true` i zapamiętany węzeł (`former_node_id`, `former_endpoint`), są offline w SUPLA, nie przyjmują poleceń i zachowują nazwę. Światło wychodzi ze wszystkich grup. Węzeł domyślnie zostaje w kontrolerze jako urządzenie bez kanału (endpointy trafiają na listę `no_channel`, żeby automat nie założył mu nowych kanałów) - jak w wersji ESP, która urządzeń nie rozparowuje. Na życzenie kontroler usuwa go też ze swojej sieci (`remove_node`: polecenie RemoveFabric do urządzenia, a gdy nie odpowiada - usunięcie tylko po stronie kontrolera).

**Zamiana** (także ponowne podłączenie tego samego węzła do jego odłączonych kanałów) też działa na całe urządzenie: nowy węzeł przejmuje wszystkie kanały i miejsca w grupach starego. Warunki:

- nowy węzeł nie może mieć kanału ani być w grupie (wybiera się spośród urządzeń bez kanału albo paruje nowe z wyborem „zastąp urządzenie w kanale…”);
- rodzaje muszą się zgadzać, bo typ kanału SUPLA się nie zmienia: przekaźnik za przekaźnik, światło z regulacją bieli za takie samo, światło kolorowe za kolorowe, czujnik za taki sam czujnik, roleta za roletę, roleta na dwóch przekaźnikach za urządzenie z dwoma wolnymi przekaźnikami. Najpierw szukana jest funkcja na tym samym numerze endpointu, potem na dowolnym;
- brak którejkolwiek funkcji odrzuca całą zamianę (komunikat mówi, której brakuje; nic się nie zmienia). Wyjątek: **licznik energii** - gdy nowe gniazdko nie mierzy energii, kanał licznika zostaje odłączony (offline) i trzyma się nowego węzła, więc przy następnej zamianie na gniazdko z pomiarem wróci razem z resztą;
- pozostałe funkcje nowego urządzenia trafiają na listę bez kanału (można je dodać ręcznie), a stare urządzenie, jeśli nadal jest w kontrolerze, zostaje tam jako zapasowe, bez kanału;
- licznik i czujnik dostają listę pomiarów z nowego urządzenia (zmieniają się parametry kanału w `supla-device`, typ zostaje).

Tematy MQTT ([Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md)) zależą od numeru węzła, więc po zamianie łącznik generuje nową konfigurację `supla-device`, a ten się restartuje. Zgodność typów pilnuje jak zawsze `channels.lock.json`.

Samodzielny kanał pojedynczego światła może stać się grupą zawierającą to światło (`light_cct` → `light_group`, `light_rgb` → `light_rgb_group`, `light_dimmer` → `light_dimmer_group`). Każda para zachowuje swój typ kanału SUPLA (`MatterLight`, `MatterRgbLight` albo `MatterDimmer`) oraz numer, nazwę i historię. Kanał przechodzi na tematy MQTT grupy (`<prefix>/group/<nazwa>/...`). Zmiana jest jednokierunkowa.

### Rozpoznanie urządzenia sparowanego ponownie

Po resecie fabrycznym urządzenie dostaje przy parowaniu nowy numer węzła. Łącznik rozpoznaje je po certyfikacie atestacji urządzenia (DAC): każdy egzemplarz ma własny, a reset go nie zmienia. Certyfikat pobiera polecenie `CertificateChainRequest` (klaster Operational Credentials 0x003E, endpoint 0, `certificateType` 1), wysyłane przez `device_command` kontrolera; zapisywany jest tylko odcisk - pierwsze 8 bajtów SHA-256 certyfikatu (jak w wersji ESP) - w `config/fingerprints.json`, nigdy sam certyfikat.

- Odciski urządzeń sparowanych wcześniej zbiera zadanie w tle: co 30 s sprawdza dostępne węzły bez odcisku; po nieudanym odczycie węzeł czeka 10 minut. Urządzenie sparowane przed tą funkcją rozpozna się więc dopiero wtedy, gdy choć raz było dostępne po aktualizacji łącznika (w panelu: „Po resecie i ponownym parowaniu: rozpozna się samo”).
- Nowy węzeł, którego odcisk zgadza się z odciskiem węzła mającego kanały, miejsca w grupach albo odłączone kanały, przejmuje je jak przy zamianie. Nowe kanały nie powstają, a wybór z formularza parowania (kanał, grupa, bez kanału) i pole „Nazwa” są wtedy pomijane. Stary węzeł nie może już wrócić (reset skasował jego wpis, a ten sam egzemplarz nie może być w jednej sieci Matter dwa razy), więc łącznik usuwa go z kontrolera, a jego odcisk z pliku.
- Żeby nowe kanały nie powstały przed rozpoznaniem, automat czeka z kanałami nowego węzła, dopóki trwa odczyt (3 próby po najwyżej 10 s, co 3 s) - ale tylko wtedy, gdy jest w ogóle co przejąć (znany odcisk innego węzła z kanałami).
- **Bezpieczny powrót:** gdy odcisku nie da się odczytać (urządzenie nie odpowiada, kontroler odrzuca polecenie, odpowiedź bez certyfikatu), łącznik zachowuje się jak dotąd - nowe urządzenie dostaje nowe kanały. Gdy odcisk się zgadza, ale funkcje nie pasują do starych kanałów, urządzenie zostaje bez kanału (nic się nie zmienia), a komunikat podpowiada przypisanie w panelu.
- Identyfikator BasicInformation UniqueID (`0/40/18`) nie jest używany: specyfikacja pozwala na jego zmianę przy resecie fabrycznym. Numeru seryjnego (`0/40/15`) urządzenia IKEA w ogóle nie podają (sprawdzone w zrzutach z `bridge/tests/fixtures/`).

### Stan sprawdzenia

Napisane i sprawdzone testami jednostkowymi (odłączanie, zamiana, licznik za gniazdkiem, odrzucanie niezgodnych, grupy, światło w grupę, przejęcie po odcisku i powrót bez odcisku, spójność `channels.lock.json` po każdej operacji) oraz wyrenderowaniem panelu z atrapą kontrolera. Nazwy polecenia, pola zapytania (`certificateType`) i odpowiedzi (`certificate`, oddawane jako base64) sprawdzone w źródłach i modelu danych obrazu `matterjs-server` 1.6.1; uruchomiony lokalnie bez radia kontroler przyjmuje `device_command` z tymi argumentami i `remove_node` (odpowiada „węzeł nie istnieje”). **Na prawdziwych urządzeniach niesprawdzone:** odczyt certyfikatu z urządzeń IKEA, przejęcie po resecie i ponownym parowaniu, zamiana, odłączenie i usunięcie z kontrolera, zachowanie kanałów w SUPLA po zmianie tematów.
