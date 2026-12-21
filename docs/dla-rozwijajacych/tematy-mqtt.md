# Tematy MQTT i kanały supla-device

Łącznik (`bridge`) i `supla-device` rozmawiają przez lokalny broker Mosquitto. Łącznik publikuje stan każdego kanału na temacie `.../state`, a `supla-device` wysyła polecenia z SUPLA na temat `.../set`. Ta strona opisuje format tematów i typy kanałów `supla-device` dla każdego rodzaju urządzenia; przydaje się przy dopisywaniu nowego typu i przy diagnozie. Zasady dostępności (kiedy kanał jest offline): [Jak działa bramka](../informacje/jak-to-dziala.md#dostępność-offline).

`m2s` to domyślny prefiks tematów (`mqtt.topic_prefix`), `<node>` to numer węzła Matter, a `<endpoint>` numer endpointu.

Urządzenia Zigbee mają te same tematy i formaty, tylko zamiast numeru węzła jest stały adres IEEE bez dwukropków, poprzedzony słowem `zigbee`: `m2s/zigbee/<ieee>/<endpoint>/<typ>/...`, np. `m2s/zigbee/00124b0000000a01/1/onoff/state`. Numer węzła Matter nigdy nie zawiera liter, więc tematy obu rodzajów się nie mieszają. Grupy i kanały wirtualne nie zależą od transportu (`m2s/group/...`, `m2s/virtual/...`).

## Parowanie Zigbee z SUPLA Cloud

Dodatki Compose dla Zigbee ustawiają w usłudze `supla` zmienną `M2S_ZIGBEE_PAIRING=1`. Przy lokalnym brokerze `127.0.0.1:1883` rozszerzenie `m2s_device` zgłasza flagę urządzenia `SUPLA_DEVICE_FLAG_CALCFG_SUBDEVICE_PAIRING` (`0x0200`). Polecenie `START_SUBDEVICE_PAIRING` dotyczy całej bramki. Nie wywołuje kontrolera Matter.

Oba tematy są stałe, niezależne od `mqtt.topic_prefix`. Wiadomości mają QoS 0 bez retain. Identyfikator `<id>` to 16 małych cyfr szesnastkowych losowanych dla pojedynczej próby.

| Temat | Treść | Znaczenie |
| --- | --- | --- |
| `m2s/bridge/zigbee/pair/request` | `<id>` | Otwórz sieć na 300 s z domyślnym przypisaniem kanałów. |
| `m2s/bridge/zigbee/pair/result` | `<id> started` | Radio potwierdziło otwarcie. |
| jak wyżej | `<id> busy` lub `<id> unavailable` | Trwa inne parowanie albo sieć nie jest gotowa. |
| jak wyżej | `<id> success` lub `<id> timeout` | Pierwsze nowe urządzenie gotowe albo okno zamknięte bez wyniku. |
| `m2s/bridge/zigbee/pair/request` | `<id> received` | Rozszerzenie przetworzyło wynik sukcesu. |

Zapis konfiguracji nowych kanałów powoduje restart `supla-device`. Przed zapisem łącznik czeka na `received` najwyżej sekundę, aby rozszerzenie zdążyło wysłać wynik do SUPLA. Potwierdzenie dotyczy obsługi przez rozszerzenie, bez gwarancji dostarczenia do Cloud.

## Identyfikacja podurządzenia

Na stały temat `m2s/bridge/subdevice/identify` rozszerzenie wysyła lokalny numer kanału zapisany dziesiętnie w ASCII (QoS 0, bez retain). Łącznik przyjmuje polecenia tylko na lokalnym brokerze. Pomija zapamiętane wiadomości i sprawdza numer, nazwę, przypisanie do podurządzenia, obsługę identyfikacji i aktualne powiązanie ze sprzętem. Wykonuje tę samą operację co „Znajdź” w panelu.

## Przekaźnik i gniazdko

Dla gniazdka (typ `onoff`); `m2s` to domyślny `mqtt.topic_prefix`:

| Kierunek | Temat | Treść |
| --- | --- | --- |
| Matter → SUPLA | `m2s/<node>/<endpoint>/onoff/state` (retained) | `{"state": 1}`, `{"state": 0}`, `{"state": -1}` = niedostępne |
| SUPLA → Matter | `m2s/<node>/<endpoint>/onoff/set` | `ON` / `OFF` (także `TOGGLE`, `1`, `0`, `TRUE`, `FALSE`) |
| stan łącznika | `m2s/bridge/status` (retained, LWT) | `online` / `offline` |

Zasady:

- Stan zmienia się dopiero po potwierdzeniu z urządzenia - łącznik nie „zgaduje” wyniku komendy. Gdy komenda się nie powiedzie, łącznik publikuje ponownie faktyczny stan.
- Komendy z flagą retain są ignorowane (to polecenia sprzed restartu).
- Komenda do urządzenia niedostępnego jest odrzucana.

## Światła

Światło z regulacją bieli (`light_cct`) używa zwykłego tekstu, w skali SUPLA:

| Kierunek | Temat | Treść |
| --- | --- | --- |
| Matter → SUPLA | `m2s/<node>/<endpoint>/light_cct/state` (retained) | `S B T` - `S`: 1 świeci, 0 zgaszone, -1 niedostępne; `B`: jasność 1-100; `T`: biel 0 (ciepła) - 100 (zimna) |
| SUPLA → Matter | `m2s/<node>/<endpoint>/light_cct/set` | `B T` - `B`: 0 = zgaś, 1-100 = jasność; `T`: 0-100 albo -1 = bez zmiany |

Światło kolorowe (`light_rgb`, np. KAJPLATS CWS) ma ten sam układ tematów z typem `light_rgb`, ale dłuższy komunikat. Matter ma jedną jasność i jeden tryb naraz, więc świeci albo biel, albo kolor:

| Kierunek | Temat | Treść |
| --- | --- | --- |
| Matter → SUPLA | `m2s/<node>/<endpoint>/light_rgb/state` (retained) | `S M B T R G Bl` - `S`: 1 świeci, 0 zgaszone, -1 niedostępne; `M`: 1 biel, 2 kolor; `B`: jasność 1-100; `T`: biel 0-100; `R G Bl`: kolor 0-255 (ostatni ustawiony, także gdy świeci biel) |
| SUPLA → Matter | `m2s/<node>/<endpoint>/light_rgb/set` | `M B T R G Bl` - `M`: 0 = zgaś, 1 = biel (`B`, `T`), 2 = kolor (`B`, `R G Bl`) |

Kolor idzie do żarówki jako barwa i nasycenie (`MoveToHueAndSaturation`), a przy żarówce w trybie XY stan jest przeliczany ze współrzędnych XY. Kanał SUPLA to `MatterRgbLight` (ściemniacz CCT + RGB). W aplikacji SUPLA biel i kolor mają osobne suwaki, ale żarówka świeci tylko jednym trybem naraz: o trybie decyduje ta część, którą ostatnio zmieniono.

Ściemniacz bez regulacji bieli (`light_dimmer`, Matter i Zigbee) ma ten sam format co ściemniacz wirtualny:

| Kierunek | Temat | Treść |
| --- | --- | --- |
| urządzenie → SUPLA | `m2s/<node>/<endpoint>/light_dimmer/state` (retained) | `S B` - `S`: 1 świeci, 0 zgaszone, -1 niedostępne; `B`: jasność 1-100 |
| SUPLA → urządzenie | `m2s/<node>/<endpoint>/light_dimmer/set` | `B` - 0 = zgaś, 1-100 = jasność |

Kanał SUPLA to `MatterDimmer` (ściemniacz z rozszerzenia `matter_light`).

### Grupy świateł

Grupa ma listę `members` w `devices.yaml`. Członek to `{node_id: N, endpoint: E}` dla Matter albo `{ieee: "aa:bb:...", endpoint: E}` dla Zigbee. Grupa publikuje stan na `<prefix>/group/<nazwa>/state` i przyjmuje polecenia na `<prefix>/group/<nazwa>/set`. Używa formatu komunikatów pojedynczego światła tego samego rodzaju.

Tabela opisuje zgodność od wersji 0.9.0. Typ grupy wyznacza format komunikatów i typ kanału SUPLA także po zmianie składu.

| Typ grupy | Dozwolone typy członków | Kanał SUPLA | Stan / polecenie |
| --- | --- | --- | --- |
| `light_group` | `light_cct`, `light_rgb` | `MatterLight` | `S B T` / `B T` |
| `light_rgb_group` | `light_rgb` | `MatterRgbLight` | `S M B T R G Bl` / `M B T R G Bl` |
| `light_dimmer_group` | `light_dimmer`, `light_cct`, `light_rgb` | `MatterDimmer` | `S B` / `B` |

Łącznik rozsyła polecenie do dostępnych świateł grupy i składa z nich jeden stan. Zgodność typu dotyczy zarówno Matter, jak i Zigbee. Oba protokoły mogą występować w jednej grupie. Nowy endpoint można dodać, jeśli żaden endpoint tego urządzenia nie należy do innej grupy. Wcześniejsze wielokrotne przypisania pozostają w konfiguracji i można je usunąć przez edycję składu. Gdy są w niej co najmniej dwa dostępne światła Zigbee, dostają jedną ramkę natywnej grupy Zigbee (`m2s:<nazwa>`). Światła Matter dostają polecenia pojedynczo. Instrukcja obsługi w panelu jest w rozdziale [Grupy świateł](../instrukcja/kanaly.md#grupy-świateł).

## Klimatyzatory Midea

`<id>` to stały skrót identyfikatora urządzenia (12 znaków szesnastkowych). [Połączenie z klimatyzatorem](../instrukcja/midea.md) działa także bez kanałów. Dopiero po potwierdzeniu dodania kanałów łącznik używa poniższych tematów. Temperatury w komunikatach to setne części stopnia Celsjusza.

| Temat | Typ w `supla-device` | Kierunek i przykład |
| --- | --- | --- |
| `m2s/midea/<id>/midea_ac/state` | `MideaThermostat` | Z łącznika. `1 COOL 2350` oznacza chłodzenie z nastawą 23,5°C. Przy wyłączonym klimatyzatorze np. `1 OFF 2200`. |
| `m2s/midea/<id>/midea_ac/set` | `MideaThermostat` | Do łącznika. `ON`, `OFF`, `FAN`, `DRY`, `HEAT`, `COOL` lub `AUTO`. Ostatnie trzy tryby przyjmują też nastawę, np. `HEAT 2150`. Sama zmiana nastawy to `TEMP 2150`. |
| `m2s/midea/<id>/midea_temp/state` | `MideaThermometer` | Z łącznika. `1 2250` oznacza temperaturę 22,5°C w pokoju. |

- Stan `-1` oznacza brak odczytu. Brak temperatury pokojowej unieważnia wyłącznie stan termometru. Odczyty co około 15 s, ważność 45 s. Okresowe publikowanie stanów pozostałych kanałów nie przedłuża ważności pomiaru Midea.
- Obie strony odrzucają zapamiętane wiadomości z flagą `retain`. Łącznik publikuje stan po odczycie z urządzenia (QoS 1). Rozszerzenie wysyła polecenie jednokrotnie (QoS 0). Nie zapisuj danych dostępu w brokerze.
- Polecenia ustawienia temperatury wymagają trybu z nastawą i kroku 0,5°C w zakresie 16-30°C ograniczonym do możliwości modułu. Stan może zawierać inną nastawę z pilota. W trybie AUTO dwa progi z SUPLA dają jedną nastawę po uśrednieniu i zaokrągleniu.
- Po dodaniu termometru `thermometer_channel` w konfiguracji termostatu zawiera jego numer. Usunięcie powiązania nie zmienia numeru termostatu. Procedurę testu MQTT i SRPC opisuje [instrukcja testów rozszerzeń](https://github.com/enclude/matter2supla-linux-device/blob/main/supla-device/tests/README.md).

### Polecenia termostatu

W kanale HVAC (`422`) `Mode=0` oznacza zmianę nastawy. Dla aktywnego trybu i obydwu flag (`Flags=3`) poprawna temperatura chłodzenia przy zerowej temperaturze grzania wybiera `COOL`. Odwrotna para wybiera `HEAT`. Przy tym samym trybie służy do tego `TEMP`. Dla wyłączonego urządzenia sama nastawa jest odrzucana.

Konfiguracja typu 2 przenosi cztery programy i 672 kwadranse. `Mode=9` włącza program tygodniowy, `Mode=10` przywraca ostatni tryb ręczny. Plan i poprzednie ustawienie są w pamięci trwałej klienta SUPLA, związane z numerem kanału i tematem poleceń. Program korzysta z tych samych poleceń MQTT. Flaga programu opisuje wybór sterowania, a tryb i temperaturę potwierdza klimatyzator. Po utracie sesji MQTT wymagany jest nowy odczyt. Prędkość nawiewu ustawia bezpośrednio łącznik przez LAN.

## Licznik trójfazowy DTSU

Po dodaniu kanału `DtsuMeter` łącznik publikuje na `m2s/dtsu/state` jeden obiekt JSON na pomiar, bez `retain`. Zawiera `frequency` w Hz i pola `voltage_N` (V), `current_N` (A), `power_active_N` (W) i `power_factor_N` dla N od 1 do 3, z uwzględnieniem wybranego profilu faz. [Opis pomiarów](plan-licznik-dtsu.md#dane-z-dtsu).

Po włączeniu `energy_on_l3` w tej samej wiadomości pojawiają się dwie liczby. `import_kwh` to narastająca energia czynna pobrana, a `export_kwh` to narastająca energia czynna oddana. Obie dotyczą całego licznika. [Odbiornik SUPLA](plan-licznik-dtsu.md#jak-przekazać-energię) wpisuje je raz na L3. Gdy wiadomość zawiera wyłącznie pomiary faz i częstotliwość, odbiornik czyści oba pola i flagi energii. Wartość zero jest poprawnym stanem licznika. Brak jednego z dwóch pól, liczba ujemna lub tekst zamiast liczby unieważniają całą próbkę.

Wiadomość `{"online":false}`, niepełna próbka, utrata sesji MQTT albo upływ 15 s bez nowej próbki powodują przejście w stan offline. Powrót wymaga pomiaru z bieżącej sesji. Ten kanał służy wyłącznie do odczytu.

## Licznik energii

Licznik energii (`meter`) publikuje na `m2s/<node>/<endpoint>/meter/state` (retained) JSON z pomiarami, np. `{"voltage": 230.0, "current": 8.002, "power": 1840.5, "energy": 2.5}` (V, A, W, kWh), albo pusty komunikat, gdy urządzenie jest niedostępne. Licznik nie ma tematu komend.

## Czujniki

Czujniki (`leak` i kolejne typy) działają tak samo jak licznik: kanał `...Parsed` w `supla-device` czyta z brokera `m2s/<node>/<endpoint>/<typ>/state` (retained) - JSON z wartościami albo pusty komunikat, gdy czujnik jest niedostępny. Nie mają tematu komend. Poziom baterii (`battery`, 0-100, z klastra PowerSource) trafia do stanu tylko wtedy, gdy urządzenie go podaje; decyzja zapada przy dodaniu kanału i jest zapisana w `measurements: [battery]`.

| Typ | Urządzenie | Kanał SUPLA | Stan |
| --- | --- | --- | --- |
| `leak` | czujnik zalania (KLIPPBOK, BooleanState, typ urządzenia 0x0043) | `BinaryParsed` | `{"state": 1, "battery": 100}` - `state` 1 = wykryto wodę |
| `co2` | stężenie CO2 (ALPSTUGA, klaster 0x040D) | `GeneralPurposeMeasurementParsed` | `{"value": 393.0}` - ppm; jednostka z urządzenia jest przeliczana (ppb, ppt), inna = niedostępne |
| `pm25` | pył PM2.5 (ALPSTUGA, klaster 0x042A) | `GeneralPurposeMeasurementParsed` | `{"value": 6.0}` - µg/m³ (przeliczane z mg/m³ i ng/m³) |
| `thermo` | sama temperatura (klaster 0x0402 na węźle bez klastra wilgotności 0x0405) | `ThermometerParsed` | `{"temperature": 21.5}` - °C |
| `motion` | czujnik ruchu (OccupancySensing 0x0406, bit 0 atrybutu Occupancy) | `BinaryParsed`, funkcja domyślna „ruch” | `{"state": 1}` - 1 = wykryto ruch |
| `contact` | czujnik otwarcia (BooleanState, typ urządzenia 0x0015) | `BinaryParsed`, funkcja domyślna „drzwi” | `{"state": 1}` - 1 = zamknięte |
| `climate` | temperatura i wilgotność (TIMMERFLOTTE, ALPSTUGA; klastry 0x0402 i 0x0405, mogą leżeć na różnych endpointach) | `ThermHygroMeterParsed` | `{"temperature": 22.99, "humidity": 35.93, "battery": 100}` - °C i % |

Funkcję kanału zalania ustawia się w SUPLA Cloud; kanały ruchu i otwarcia dostają funkcję domyślną przy pierwszej rejestracji (w Cloud można ją zmienić, np. drzwi na okno). Typ `motion` jest sprawdzony na sprzęcie (2026-12-16): IKEA MYGGSPRAY sparowany przez Bluetooth na Raspberry Pi dostał automatycznie kanał ruchu, kanał zarejestrował się w SUPLA bez konfliktu kanałów, a wykryty ruch dotarł do kanału. Typy `thermo` i `contact` są sprawdzone tylko testami jednostkowymi na spreparowanych atrybutach, bez prawdziwego urządzenia i bez rejestracji w SUPLA. Kanały `...Parsed` nie przechodzą w offline przy braku danych (pomiar jest wtedy niedostępny). Licznik energii (`MatterMeter`, własne rozszerzenie) przechodzi w offline.

## Roleta Matter

Roleta (`cover`, klaster WindowCovering 0x0102) używa zwykłego tekstu. Pozycję, kierunek ruchu i kalibrację prowadzi samo urządzenie; łącznik tylko przekłada atrybuty. Pozycja ma w Matter i w SUPLA tę samą konwencję: 0 = otwarta, 100 = zamknięta.

| Kierunek | Temat | Treść |
| --- | --- | --- |
| Matter → SUPLA | `m2s/<node>/<endpoint>/cover/state` (retained) | `S P D C` - `S`: 1 dostępna, -1 niedostępna; `P`: pozycja 0-100 albo -1 = nieznana; `D`: 0 stoi, 1 otwiera się, 2 zamyka się; `C`: 1 = kalibracja w toku. Niedostępna: `-1 -1 0 0` |
| SUPLA → Matter | `m2s/<node>/<endpoint>/cover/set` | `OPEN`, `CLOSE`, `STOP` albo pozycja `1`-`99`; łącznik przyjmuje też `0` (= `OPEN`) i `100` (= `CLOSE`) |

Skąd wartości: pozycja z atrybutu CurrentPositionLiftPercent100ths (0-10000, zaokrąglona do procentu), a gdy urządzenie go nie ma - z CurrentPositionLiftPercentage; `null` oznacza pozycję nieznaną (np. roleta nieskalibrowana). Kierunek z OperationalStatus (bity podnoszenia, a gdy są zerowe - bity całości). Kalibracja w toku: atrybut Mode z bitem CalibrationMode albo ConfigStatus bez bitu Operational. Komendy Matter: `UpOrOpen`, `DownOrClose`, `StopMotion` i `GoToLiftPercentage` (pole `liftPercent100thsValue`). Pozycję pośrednią łącznik wysyła tylko roletom z funkcją PA_LF (FeatureMap, bit 2) - inne znają wyłącznie otwórz, zamknij i stop; gdy FeatureMap brak, łącznik zakłada, że pozycjonowanie działa.

Kanał SUPLA `MatterCover` i stan sprawdzenia: [Obsługiwane urządzenia](../informacje/urzadzenia.md#roleta-matter).

## Roleta na dwóch przekaźnikach

| Kierunek | Temat `m2s/<node>/<endpoint góra>/cover_relays/...` | Treść |
| --- | --- | --- |
| łącznik → supla-device | `state` (retained) | `S U D` - `S`: 1 dostępne, -1 niedostępne; `U`, `D`: przekaźnik góra / dół: 1 włączony, 0 wyłączony, -1 nieznany. Niedostępne: `-1 -1 -1` |
| supla-device → łącznik | `set` | `UP ON`, `UP OFF`, `DOWN ON`, `DOWN OFF` |
| łącznik → supla-device | `cmd` (bez retain) | polecenia z panelu: `OPEN`, `CLOSE`, `STOP` albo pozycja `0`-`100`; trafiają do silnika czasowego tak jak polecenia z SUPLA; starsze niż 5 s są pomijane |
| supla-device → łącznik | `position` (bez retain, po zmianie i co 15 s) | `P D C T` - pozycja 0-100 albo -1, kierunek 0/1/2 jak wyżej, `C`: kalibracja w toku, `T`: 1 = czasy przejazdu ustawione; tylko do pokazania w panelu |

Opis działania (silnik czasowy, blokada wzajemna, zapis pozycji, stan sprawdzenia): [Obsługiwane urządzenia](../informacje/urzadzenia.md#roleta-na-dwóch-przekaźnikach).

## Kanały wirtualne

Kanał wirtualny to kanał SUPLA bez urządzenia: jego stan trzyma łącznik, a zmienia się go z aplikacji SUPLA (także harmonogramem i sceną) albo z panelu ([Kanały wirtualne](../instrukcja/kanaly.md#kanały-wirtualne)). Później posłuży też regułom lokalnym jako źródło, warunek i cel. Rodzaje, typy kanałów SUPLA i tematy (`m2s` to domyślny prefiks):

| Rodzaj (`type`) | Kanał w `supla-device` | Stan (`m2s/virtual/<nazwa>/state`, retained) | Polecenie (`m2s/virtual/<nazwa>/set`) |
| --- | --- | --- | --- |
| przełącznik (`virtual_switch`) | `CustomRelay` | `{"state": 1}` / `{"state": 0}` | `ON` / `OFF` / `TOGGLE` |
| ściemniacz (`virtual_dimmer`) | `MatterDimmer` | `S B` - `S`: 1/0, `B`: jasność 1-100 | `B` - 0 = wyłącz, 1-100 = jasność |
| żarówka z regulacją bieli (`virtual_cct`) | `MatterLight` | `S B T` jak `light_cct` | `B T` jak `light_cct` |
| żarówka RGB (`virtual_rgb`) | `MatterRgbLight` | `S M B T R G B` jak `light_rgb` | `M B T R G B` jak `light_rgb` |

Zasady:

- Kanał wirtualny nie zależy od kontrolera Matter: jest dostępny zawsze, gdy działa łącznik. Przy zatrzymaniu łącznik publikuje dla niego stan niedostępny (`{"state": -1}`, `-1 ...`), a gdy łącznik padnie, stan wygasa w `supla-device` po `state_expiration_sec`, jak dla każdego kanału.
- Polecenie z tematu `set` zmienia zapisany stan i od razu wraca jako stan (potwierdzenie dla `supla-device`). Polecenia z flagą retain są ignorowane.
- Stan jest zapisywany w `config/virtual-state.json` (zapis atomowy przez plik tymczasowy, tylko przy zmianie) i wraca po restarcie łącznika. Wyłączone światło pamięta ostatnią jasność: do niej wraca „włącz”. Żarówka RGB świeci w danej chwili bielą albo kolorem (jak prawdziwa żarówka Matter); wybór koloru przy zgaszonej żarówce jej nie zapala.
- Najwyżej 16 czynnych kanałów wirtualnych (jak w wersji ESP); wolne kanały się nie liczą.

Typy kanałów są takie same jak w wersji ESP, bo import kopii z bramki ESP ma zachować numery i typy kanałów:

- przełącznik: ESP rejestruje `VirtualRelay`; `CustomRelay` w `supla-device` dla Linuksa to podklasa `VirtualRelay` z tym samym konstruktorem `Relay`, więc kanał ma ten sam typ (`SUPLA_CHANNELTYPE_RELAY`), tę samą listę funkcji (`0xFF` bez sterowania roletą), te same flagi (`COUNTDOWN_TIMER_SUPPORTED`, `RUNTIME_CHANNEL_CONFIG_UPDATE`) i brak funkcji domyślnej (sprawdzone w źródłach `supla-device` z przypiętego commita i z commita używanego przez ESP);
- ściemniacz: rozszerzenie `MatterDimmer` (tryb klasy `MatterLight` w `supla-device/extensions/matter_light`) powtarza ustawienia ściemniacza wirtualnego ESP: klasa bazowa `LightingPwmBase`, potem typ `SUPLA_CHANNELTYPE_DIMMER` i funkcja domyślna `SUPLA_CHANNELFNC_DIMMER`. Lista funkcji zostaje domyślna z `LightingPwmBase` (ściemniacz, RGB, ściemniacz i RGB, CCT, CCT i RGB) - tak samo jak w ESP, choć zwykły `DimmerBase` z `supla-device` ma listę pustą;
- żarówki: te same klasy co prawdziwe światła (`MatterLight`: ściemniacz i CCT, domyślnie CCT; `MatterRgbLight`: pięć funkcji, domyślnie CCT i RGB) - ustawione tak samo jak żarówki wirtualne w ESP.

Usunięcie kanału wirtualnego nie usuwa kanału SUPLA (do tego służy „Usuń z SUPLA…”, [Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów)): wpis zostaje w `devices.yaml` z `detached: true`, kanał przechodzi w offline, a jego stan jest kasowany. Następny kanał wirtualny **tego samego rodzaju** przejmuje najniższy taki wolny numer (inny rodzaj dostaje nowy kanał na końcu, bo typu kanału nie wolno zmienić) i zaczyna jako wyłączony. Usunięcie i przejęcie nie zmieniają konfiguracji `supla-device` (ten sam kanał, te same tematy), więc nie restartują go. Nazwa nowego kanału trafia do SUPLA tylko jako nazwa początkowa, czyli serwer zostawia nazwę nadaną wcześniej w Cloud.

Sprawdzone: testy jednostkowe (stan, trwałość po restarcie, polecenia z MQTT i panelu, wolny kanał i jego przejęcie, konfiguracja `supla-device` i blokada kanałów), kompilacja rozszerzenia oraz uruchomienie łącznika i `supla-device` z lokalnym brokerem, bez kontrolera Matter i bez serwera SUPLA: kanały wirtualne przechodzą w `supla-device` w online, polecenia na tematach `set` wracają jako stan i są przyjmowane przez `MatterDimmer`, `MatterLight` i `MatterRgbLight`, wolny kanał zostaje offline i odrzuca polecenia, zatrzymanie łącznika przełącza kanały w offline, a po ponownym starcie stan wraca z pliku. Niesprawdzone: rejestracja kanałów na serwerze SUPLA (w tym to, czy serwer przyjmie je bez konfliktu przy imporcie kopii ESP), sterowanie z aplikacji SUPLA, harmonogramy i sceny.
