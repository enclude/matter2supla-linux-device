# Jak to działa

## Usługi

| Usługa (`docker compose`) | Obraz | Rola |
| --- | --- | --- |
| `otbr` | `openthread/border-router` | border router Thread; rozmawia z donglem przez port szeregowy |
| `matter-server` | `ghcr.io/matter-js/matterjs-server:stable` | kontroler Matter z API WebSocket |
| `mqtt` | `eclipse-mosquitto:2` | broker dla lokalnych usług stosu |
| `bridge` | budowany z `bridge/` | łącznik Matter ⇄ MQTT, generator konfiguracji SUPLA, panel WWW |
| `supla` | budowany z `supla-device/` | `supla-device` dla Linuksa - wirtualne urządzenie w SUPLA Cloud |

Przepływ: urządzenie Matter ⇄ `matter-server` ⇄ `bridge` ⇄ MQTT ⇄ `supla` ⇄ SUPLA Cloud.

## Tematy MQTT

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

Światło z regulacją bieli (`light_cct`) używa zwykłego tekstu, w skali SUPLA:

| Kierunek | Temat | Treść |
| --- | --- | --- |
| Matter → SUPLA | `m2s/<node>/<endpoint>/light_cct/state` (retained) | `S B T` - `S`: 1 świeci, 0 zgaszone, -1 niedostępne; `B`: jasność 1–100; `T`: biel 0 (ciepła) – 100 (zimna) |
| SUPLA → Matter | `m2s/<node>/<endpoint>/light_cct/set` | `B T` - `B`: 0 = zgaś, 1–100 = jasność; `T`: 0–100 albo -1 = bez zmiany |

Światło kolorowe (`light_rgb`, np. KAJPLATS CWS) ma ten sam układ tematów z typem `light_rgb`, ale dłuższy komunikat. Matter ma jedną jasność i jeden tryb naraz, więc świeci albo biel, albo kolor:

| Kierunek | Temat | Treść |
| --- | --- | --- |
| Matter → SUPLA | `m2s/<node>/<endpoint>/light_rgb/state` (retained) | `S M B T R G Bl` - `S`: 1 świeci, 0 zgaszone, -1 niedostępne; `M`: 1 biel, 2 kolor; `B`: jasność 1–100; `T`: biel 0–100; `R G Bl`: kolor 0–255 (ostatni ustawiony, także gdy świeci biel) |
| SUPLA → Matter | `m2s/<node>/<endpoint>/light_rgb/set` | `M B T R G Bl` - `M`: 0 = zgaś, 1 = biel (`B`, `T`), 2 = kolor (`B`, `R G Bl`) |

Kolor idzie do żarówki jako barwa i nasycenie (`MoveToHueAndSaturation`), a przy żarówce w trybie XY stan jest przeliczany ze współrzędnych XY. Kanał SUPLA to `MatterRgbLight` (ściemniacz CCT + RGB). W aplikacji SUPLA biel i kolor mają osobne suwaki, ale żarówka świeci tylko jednym trybem naraz: o trybie decyduje ta część, którą ostatnio zmieniono.

Licznik energii (`meter`) publikuje na `m2s/<node>/<endpoint>/meter/state` (retained) JSON z pomiarami, np. `{"voltage": 230.0, "current": 8.002, "power": 1840.5, "energy": 2.5}` (V, A, W, kWh), albo pusty komunikat, gdy urządzenie jest niedostępne. Licznik nie ma tematu komend.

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

Funkcję kanału zalania ustawia się w SUPLA Cloud; kanały ruchu i otwarcia dostają funkcję domyślną przy pierwszej rejestracji (w Cloud można ją zmienić, np. drzwi na okno). Typy `thermo`, `motion` i `contact` są sprawdzone tylko testami jednostkowymi na spreparowanych atrybutach, bez prawdziwego urządzenia i bez rejestracji w SUPLA. Kanały `...Parsed` nie przechodzą w offline przy braku danych (pomiar jest wtedy niedostępny), podobnie jak licznik energii.

Roleta (`cover`, klaster WindowCovering 0x0102) używa zwykłego tekstu. Pozycję, kierunek ruchu i kalibrację prowadzi samo urządzenie; łącznik tylko przekłada atrybuty. Pozycja ma w Matter i w SUPLA tę samą konwencję: 0 = otwarta, 100 = zamknięta.

| Kierunek | Temat | Treść |
| --- | --- | --- |
| Matter → SUPLA | `m2s/<node>/<endpoint>/cover/state` (retained) | `S P D C` - `S`: 1 dostępna, -1 niedostępna; `P`: pozycja 0-100 albo -1 = nieznana; `D`: 0 stoi, 1 otwiera się, 2 zamyka się; `C`: 1 = kalibracja w toku. Niedostępna: `-1 -1 0 0` |
| SUPLA → Matter | `m2s/<node>/<endpoint>/cover/set` | `OPEN`, `CLOSE`, `STOP` albo pozycja `1`-`99`; łącznik przyjmuje też `0` (= `OPEN`) i `100` (= `CLOSE`) |

Skąd wartości: pozycja z atrybutu CurrentPositionLiftPercent100ths (0-10000, zaokrąglona do procentu), a gdy urządzenie go nie ma - z CurrentPositionLiftPercentage; `null` oznacza pozycję nieznaną (np. roleta nieskalibrowana). Kierunek z OperationalStatus (bity podnoszenia, a gdy są zerowe - bity całości). Kalibracja w toku: atrybut Mode z bitem CalibrationMode albo ConfigStatus bez bitu Operational. Komendy Matter: `UpOrOpen`, `DownOrClose`, `StopMotion` i `GoToLiftPercentage` (pole `liftPercent100thsValue`). Pozycję pośrednią łącznik wysyła tylko roletom z funkcją PA_LF (FeatureMap, bit 2) - inne znają wyłącznie otwórz, zamknij i stop; gdy FeatureMap brak, łącznik zakłada, że pozycjonowanie działa.

Kanał SUPLA to `MatterCover` (własne rozszerzenie `supla-device`, klasa `RollerShutterInterface`): Cloud nie pyta o czasy przejazdu, a kalibracja z SUPLA jest odrzucana - kalibruje się w samym urządzeniu. Kanał przechodzi w offline po stanie `-1 -1 0 0` albo po wygaśnięciu stanu. Sprawdzone: testy jednostkowe na ręcznie zbudowanych atrybutach (nie ma zrzutu prawdziwej rolety), kompilacja rozszerzenia i uruchomienie `supla-device` z lokalnym brokerem (kanał przyjęty, online po stanie z pozycją, offline po `-1 -1 0 0`). Niesprawdzone: prawdziwa roleta Matter i rejestracja kanału na serwerze SUPLA.

### Roleta na dwóch przekaźnikach

Urządzenie z dwoma przekaźnikami (np. podwójny przekaźnik Sonoff) może sterować silnikiem rolety: jeden przekaźnik podnosi, drugi opuszcza. Taki kanał (`cover_relays`) powstaje **wyłącznie na wyraźny wybór** - przy parowaniu („Roleta na dwóch przekaźnikach”) albo z listy urządzeń bez kanału. Domyślnie każdy przekaźnik dostaje własny kanał, a kanału SUPLA nie da się potem zmienić, więc dwa istniejące kanały przekaźników nigdy nie są zamieniane w roletę.

Pozycję liczy **silnik czasowy `RollerShutter` z `supla-device`** (ten sam, co w zwykłych sterownikach rolet SUPLA): czasy otwierania i zamykania ustawia się w SUPLA Cloud, kalibracja to przejazd do krańca, działają opcje „odwrócony silnik” i margines czasu. Łącznik niczego nie liczy - raportuje stan przekaźników i wykonuje polecenia. Przekaźnik o niższym numerze endpointu to „góra”, następny to „dół” (odwrotne podłączenie poprawia się w Cloud opcją odwróconego silnika); kolejne przekaźniki urządzenia zostają osobnymi kanałami. W `devices.yaml` to jeden wpis: `endpoint` = góra, `endpoint_down` = dół.

| Kierunek | Temat `m2s/<node>/<endpoint góra>/cover_relays/...` | Treść |
| --- | --- | --- |
| łącznik → supla-device | `state` (retained) | `S U D` - `S`: 1 dostępne, -1 niedostępne; `U`, `D`: przekaźnik góra / dół: 1 włączony, 0 wyłączony, -1 nieznany. Niedostępne: `-1 -1 -1` |
| supla-device → łącznik | `set` | `UP ON`, `UP OFF`, `DOWN ON`, `DOWN OFF` |
| łącznik → supla-device | `cmd` (bez retain) | polecenia z panelu: `OPEN`, `CLOSE`, `STOP` albo pozycja `0`-`100`; trafiają do silnika czasowego tak jak polecenia z SUPLA; starsze niż 5 s są pomijane |
| supla-device → łącznik | `position` (bez retain, po zmianie i co 15 s) | `P D C T` - pozycja 0-100 albo -1, kierunek 0/1/2 jak wyżej, `C`: kalibracja w toku, `T`: 1 = czasy przejazdu ustawione; tylko do pokazania w panelu |

Blokada wzajemna działa po obu stronach. Rozszerzenie włącza przekaźnik dopiero wtedy, gdy drugi potwierdził raportem, że jest wyłączony; bez potwierdzenia w ciągu 3 s ruch jest przerywany, a w czasie oczekiwania pozycja się nie zmienia (czas ruchu liczy się od faktycznego włączenia). Łącznik odrzuca `ON`, dopóki drugi przekaźnik nie jest zgłoszony jako wyłączony (nieznany stan też blokuje), a gdy urządzenie zgłosi oba włączone (np. przyciski bez własnej blokady) - sam wyłącza oba, także gdy `supla-device` nie działa. Przekaźnik włączony albo wyłączony poza bramką (przycisk na urządzeniu) jest traktowany jak ruch w tę stronę albo stop, więc pozycja dalej się liczy, a limit czasu ruchu wyłącza zapomniany przekaźnik. Do czasu ustawienia czasów roleta jedzie tylko do końca (otwórz / zamknij) i zatrzymuje się po 60 s. Przy utracie łączności w trakcie ruchu pozycja staje się nieznana (kalibracja przy następnym ruchu), a przekaźnik zostaje włączony, dopóki silnik nie zatrzyma się na wyłączniku krańcowym.

Pozycja i czasy przejazdu są zapisywane po zatrzymaniu w pliku `m2s_relay_cover_<kanał>.txt` w katalogu stanu `supla-device` (`data/supla`), więc restart nie wymaga kalibracji. Zapis stanu samego `supla-device` nie wystarcza: przepada po każdym dopisaniu kanału.

Kanał SUPLA to `MatterRelayCover` (własne rozszerzenie `supla-device`, podklasa `RollerShutter`). Typ, lista funkcji i flagi kanału są takie same jak dla tej rolety w wersji ESP (ta sama klasa bazowa i to samo ustawienie: bez przycisków SUPLA). Dokładność pozycji zależy od opóźnień Matter i MQTT (zwykle dziesiątki-setki ms). Silnik musi mieć wyłączniki krańcowe; jeśli urządzenie ma własną blokadę przekaźników albo automatyczne wyłączenie, warto je włączyć.

Sprawdzone: testy jednostkowe łącznika na ręcznie zbudowanych atrybutach (nie ma zrzutu prawdziwego podwójnego przekaźnika), kompilacja rozszerzenia i uruchomienie `supla-device` z lokalnym brokerem, bez serwera SUPLA, z czasami przejazdu wczytanymi z pliku stanu: polecenia `OPEN`/`CLOSE`/pozycja z tematu `cmd` dają właściwe komendy przekaźników, pozycja biegnie zgodnie z czasem, zmiana kierunku czeka na potwierdzenie wyłączenia (bez potwierdzenia ruch jest przerywany po 3 s), oba włączone są wyłączane, przekaźnik włączony z zewnątrz jest traktowany jak ruch, stan `-1 -1 -1` przełącza kanał w offline, a pozycja wraca po restarcie. Niesprawdzone: prawdziwe urządzenie, rejestracja kanału na serwerze SUPLA, czasy i kalibracja ustawiane z SUPLA Cloud oraz sterowanie z aplikacji SUPLA.

## Kanały wirtualne

Kanał wirtualny to kanał SUPLA bez urządzenia: jego stan trzyma łącznik, a zmienia się go z aplikacji SUPLA (także harmonogramem i sceną) albo z panelu ([panel-www.md](../instrukcja/panel.md#kanały-wirtualne)). Później posłuży też regułom lokalnym jako źródło, warunek i cel. Rodzaje, typy kanałów SUPLA i tematy (`m2s` to domyślny prefiks):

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

Usunięcie kanału wirtualnego nie usuwa kanału SUPLA (patrz [Trwałość kanałów SUPLA](#trwałość-kanałów-supla)): wpis zostaje w `devices.yaml` z `detached: true`, kanał przechodzi w offline, a jego stan jest kasowany. Następny kanał wirtualny **tego samego rodzaju** przejmuje najniższy taki wolny numer (inny rodzaj dostaje nowy kanał na końcu, bo typu kanału nie wolno zmienić) i zaczyna jako wyłączony. Usunięcie i przejęcie nie zmieniają konfiguracji `supla-device` (ten sam kanał, te same tematy), więc nie restartują go. Nazwa nowego kanału trafia do SUPLA tylko jako nazwa początkowa, czyli serwer zostawia nazwę nadaną wcześniej w Cloud.

Sprawdzone: testy jednostkowe (stan, trwałość po restarcie, polecenia z MQTT i panelu, wolny kanał i jego przejęcie, konfiguracja `supla-device` i blokada kanałów), kompilacja rozszerzenia oraz uruchomienie łącznika i `supla-device` z lokalnym brokerem, bez kontrolera Matter i bez serwera SUPLA: kanały wirtualne przechodzą w `supla-device` w online, polecenia na tematach `set` wracają jako stan i są przyjmowane przez `MatterDimmer`, `MatterLight` i `MatterRgbLight`, wolny kanał zostaje offline i odrzuca polecenia, zatrzymanie łącznika przełącza kanały w offline, a po ponownym starcie stan wraca z pliku. Niesprawdzone: rejestracja kanałów na serwerze SUPLA (w tym to, czy serwer przyjmie je bez konfliktu przy imporcie kopii ESP), sterowanie z aplikacji SUPLA, harmonogramy i sceny.

## Dostępność (offline)

Kanał SUPLA przechodzi w offline, gdy:

- węzeł Matter jest nieosiągalny albo `matter-server` nie działa → łącznik publikuje `{"state": -1}`;
- łącznik został zatrzymany → przy zamykaniu publikuje `-1`;
- łącznik padł bez sprzątania → stan wygasa w `supla-device` po `state_expiration_sec` (łącznik w normalnej pracy ponawia publikację co `heartbeat_sec`).

Sprawdzone uruchomieniem `supla-device`: offline po `{"state": -1}` i po 120 s bez wiadomości. Na prawdziwym gniazdku: po krótkim odłączeniu kontroler uznaje węzeł za niedostępny dopiero po wygaśnięciu subskrypcji (ok. 1 min 44 s), więc kanał nie przechodzi w offline natychmiast. Dłuższe odłączenie → offline w aplikacji SUPLA - niesprawdzone.

Restart `supla-device` nie wyłącza włączonego gniazdka (potwierdzone na GRILLPLATS).

## Automatyczne kanały

Gdy kontroler zgłosi nowy węzeł, łącznik szuka endpointów z klastrem OnOff:

- OnOff bez LevelControl → typ `onoff`, kanał SUPLA `CustomRelay`; przy `auto_add: true` dopisywany od razu z kolejnym numerem;
- OnOff + LevelControl + temperatura bieli → typ `light_cct`, kanał SUPLA `MatterLight` (ściemniacz CCT, własne rozszerzenie `supla-device`); przy `lights_as_channels: false` bez kanału, sterowanie tylko z panelu;
- OnOff + LevelControl + temperatura bieli + barwa i nasycenie (ColorCapabilities, bit HS) → typ `light_rgb`, kanał SUPLA `MatterRgbLight`; mogą należeć do grup typu `light_rgb_group`, ale nie do `light_group` (grupa obejmuje światła jednego rodzaju);
- inne światła (np. sam ściemniacz bez regulacji bieli) → bez kanału, jeszcze nieobsługiwane;
- endpoint z pomiarem mocy lub energii → typ `meter`, kanał SUPLA `MatterMeter` (jednofazowy licznik energii, własne rozszerzenie `supla-device`); w panelu stoi pod swoim gniazdkiem, a jego nazwa wynika z nazwy gniazdka;

  ![Panel WWW - kanały SUPLA](../img/panel-kanaly.png)
- czujnik zalania (BooleanState na endpoincie typu 0x0043) → typ `leak`, kanał SUPLA `BinaryParsed`; dopisywany od razu jak gniazdko (przy `auto_add: true`);
- temperatura (0x0402) razem z wilgotnością (0x0405) na jednym lub różnych endpointach → typ `climate`, kanał SUPLA `ThermHygroMeterParsed`; sama temperatura → typ `thermo`, kanał `ThermometerParsed`, ale dopiero gdy z listy klastrów węzła (Descriptor) wynika, że wilgotności nie ma - inaczej łącznik czeka, żeby nie zająć kanału złym typem;
- czujnik otwarcia (BooleanState na endpoincie typu 0x0015) → typ `contact`; czujnik ruchu (OccupancySensing 0x0406) → typ `motion`; oba jako kanał `BinaryParsed`;
- stężenie CO2 (0x040D) i pył PM2.5 (0x042A) → typy `co2` i `pm25`, kanały `GeneralPurposeMeasurementParsed` z domyślną jednostką ppm i µg/m³ (w SUPLA Cloud można ją zmienić). ALPSTUGA daje więc trzy kanały: `climate`, `co2`, `pm25`, a ich nazwy dostają przyrostek („ — CO2” itd.). Endpoint czujnika z klastrem OnOff (ALPSTUGA ma go na endpoincie czujnika) nie jest traktowany jak gniazdko. Indeks jakości powietrza (AirQuality 0x005B) nie ma jeszcze kanału;
- endpoint z klastrem WindowCovering (0x0102, z listy klastrów Descriptor albo z atrybutów klastra) → typ `cover`, kanał SUPLA `MatterCover`; dopisywany od razu jak gniazdko. Taki endpoint nigdy nie jest traktowany jak gniazdko, nawet gdy ma też klaster OnOff (kanał SUPLA jest trwały, więc nie może powstać z błędnym typem). Roleta tylko z nachylaniem lameli (FeatureMap bez funkcji Lift) czeka bez kanału jako nieobsługiwana;
- dwa przekaźniki (OnOff bez LevelControl) jednego węzła → zawsze dwa kanały `onoff`; roleta na dwóch przekaźnikach (`cover_relays`, kanał `MatterRelayCover`) powstaje tylko na wyraźny wybór przy parowaniu albo z listy bez kanału, gdy oba przekaźniki nie mają jeszcze kanałów;
- pozostałe czujniki i węzły bez obsługiwanego klastra → lista „bez kanału”, tylko diagnostyka.

Wyjątki od automatu: endpointy z listy `no_channel` w `devices.yaml` (parowanie z wyborem „Bez kanału SUPLA”, światło wyjęte z grupy) oraz światła sparowane od razu do grupy.

Grupa świateł to wpis typu `light_group` (światła `light_cct`, kanał SUPLA `MatterLight`) albo `light_rgb_group` (światła `light_rgb`, kanał `MatterRgbLight`, format tematów jak dla pojedynczej żarówki kolorowej) z listą `members` (pary węzeł/endpoint) zamiast własnego węzła. Dla SUPLA jest zwykłym kanałem światła; tematy MQTT: `<prefix>/group/<nazwa>/state|set`. Łącznik rozsyła polecenie do wszystkich świateł grupy i składa z nich jeden stan. Opis w panelu: [panel-www.md](../instrukcja/panel.md#grupy-świateł).

Po dopisaniu łącznik zapisuje `config/devices.yaml` i generuje `config/supla/supla-device.yaml`. Kontener `supla` wykrywa zmianę pliku (sprawdza co 2 s) i restartuje `supla-device`.

Nazwa urządzenia powstaje z nazwy produktu i numeru węzła, np. `grillplats_plug_2`.

## Trwałość kanałów SUPLA

Kolejność i typ kanałów w SUPLA są trwałe. **Wolno tylko dopisywać urządzenia z kolejnym `supla_channel`** (numery od 0, bez przerw, najwyżej 127). Usunięcie kanału lub zmiana typu kończy się w SUPLA błędem „Channel conflict” i koniecznością usunięcia urządzenia z SUPLA Cloud **razem z historią**.

Zabezpieczenia:

- łącznik zapisuje `config/supla/channels.lock.json` i odmawia wygenerowania konfiguracji, w której kanał zniknął albo zmienił typ;
- urządzenie wyparowane z Matter zostaje jako kanał offline - nie usuwaj go z `devices.yaml`;
- kanał bez źródła oznacza `detached: true` w `devices.yaml`: wpis bez węzła, z tym samym typem i numerem kanału, zawsze offline. Tak zostaje usunięty kanał wirtualny i kanał odłączonego urządzenia ([niżej](#zamiana-i-odłączanie-urządzeń));
- typy nieobsługiwane nie dostają kanału „na zapas”, żeby nie zająć numeru niewłaściwym typem.

Reset - **wyłącznie po świadomym usunięciu urządzenia z SUPLA Cloud**:

```bash
docker compose run --rm bridge gen-supla-config --force --server svrXX.supla.org --mail <e-mail-konta>
```

(`gen-supla-config` bierze serwer i e-mail z opcji albo ze zmiennych `SUPLA_SERVER` / `SUPLA_MAIL`; nie czyta konta zapisanego w panelu.) Procedura resetu nie była wykonywana na sprzęcie.

## Zamiana i odłączanie urządzeń

Kanału nie wolno usunąć ani zmienić jego typu, ale **urządzenie za kanałem można wymienić**: numer kanału, typ, nazwa, historia i ustawienia w SUPLA zostają, zmienia się tylko węzeł Matter, z którego kanał bierze stan. Zasady są przeniesione z wersji ESP. Obsługa w panelu: [panel-www.md](../instrukcja/panel.md#zamiana-i-odłączanie-urządzeń).

**Odłączenie** dotyczy całego urządzenia (węzła), nie pojedynczego kanału: wszystkie jego kanały (np. gniazdko i licznik) dostają `detached: true` i zapamiętany węzeł (`former_node_id`, `former_endpoint`), są offline w SUPLA, nie przyjmują poleceń i zachowują nazwę. Światło wychodzi ze wszystkich grup. Węzeł domyślnie zostaje w kontrolerze jako urządzenie bez kanału (endpointy trafiają na listę `no_channel`, żeby automat nie założył mu nowych kanałów) - jak w wersji ESP, która urządzeń nie rozparowuje. Na życzenie kontroler usuwa go też ze swojej sieci (`remove_node`: polecenie RemoveFabric do urządzenia, a gdy nie odpowiada - usunięcie tylko po stronie kontrolera).

**Zamiana** (także ponowne podłączenie tego samego węzła do jego odłączonych kanałów) też działa na całe urządzenie: nowy węzeł przejmuje wszystkie kanały i miejsca w grupach starego. Warunki:

- nowy węzeł nie może mieć kanału ani być w grupie (wybiera się spośród urządzeń bez kanału albo paruje nowe z wyborem „zastąp urządzenie w kanale…”);
- rodzaje muszą się zgadzać, bo typ kanału SUPLA się nie zmienia: przekaźnik za przekaźnik, światło z regulacją bieli za takie samo, światło kolorowe za kolorowe, czujnik za taki sam czujnik, roleta za roletę, roleta na dwóch przekaźnikach za urządzenie z dwoma wolnymi przekaźnikami. Najpierw szukana jest funkcja na tym samym numerze endpointu, potem na dowolnym;
- brak którejkolwiek funkcji odrzuca całą zamianę (komunikat mówi, której brakuje; nic się nie zmienia). Wyjątek: **licznik energii** - gdy nowe gniazdko nie mierzy energii, kanał licznika zostaje odłączony (offline) i trzyma się nowego węzła, więc przy następnej zamianie na gniazdko z pomiarem wróci razem z resztą;
- pozostałe funkcje nowego urządzenia trafiają na listę bez kanału (można je dodać ręcznie), a stare urządzenie, jeśli nadal jest w kontrolerze, zostaje tam jako zapasowe, bez kanału;
- licznik i czujnik dostają listę pomiarów z nowego urządzenia (zmieniają się parametry kanału w `supla-device`, typ zostaje).

Tematy MQTT zależą od numeru węzła, więc po zamianie łącznik generuje nową konfigurację `supla-device`, a ten się restartuje. Zgodność typów pilnuje jak zawsze `channels.lock.json`.

**Światło w grupę:** kanał pojedynczego światła może stać się grupą świateł z tym jednym światłem (`light_cct` → `light_group`, `light_rgb` → `light_rgb_group`). Obie strony mają w SUPLA ten sam typ kanału (`MatterLight` albo `MatterRgbLight`), więc numer, nazwa i historia zostają; zmieniają się tylko tematy MQTT (`<prefix>/group/<nazwa>/...`). Zmiana jest jednokierunkowa.

**Rozpoznanie urządzenia sparowanego ponownie.** Po resecie fabrycznym urządzenie dostaje przy parowaniu nowy numer węzła. Łącznik rozpoznaje je po certyfikacie atestacji urządzenia (DAC): każdy egzemplarz ma własny, a reset go nie zmienia. Certyfikat pobiera polecenie `CertificateChainRequest` (klaster Operational Credentials 0x003E, endpoint 0, `certificateType` 1), wysyłane przez `device_command` kontrolera; zapisywany jest tylko odcisk - pierwsze 8 bajtów SHA-256 certyfikatu (jak w wersji ESP) - w `config/fingerprints.json`, nigdy sam certyfikat.

- Odciski urządzeń sparowanych wcześniej zbiera zadanie w tle: co 30 s sprawdza dostępne węzły bez odcisku; po nieudanym odczycie węzeł czeka 10 minut. Urządzenie sparowane przed tą funkcją rozpozna się więc dopiero wtedy, gdy choć raz było dostępne po aktualizacji łącznika (w panelu: „Po resecie i ponownym parowaniu: rozpozna się samo”).
- Nowy węzeł, którego odcisk zgadza się z odciskiem węzła mającego kanały, miejsca w grupach albo odłączone kanały, przejmuje je jak przy zamianie. Nowe kanały nie powstają, a wybór z formularza parowania (kanał, grupa, bez kanału) i pole „Nazwa” są wtedy pomijane. Stary węzeł nie może już wrócić (reset skasował jego wpis, a ten sam egzemplarz nie może być w jednej sieci Matter dwa razy), więc łącznik usuwa go z kontrolera, a jego odcisk z pliku.
- Żeby nowe kanały nie powstały przed rozpoznaniem, automat czeka z kanałami nowego węzła, dopóki trwa odczyt (3 próby po najwyżej 10 s, co 3 s) - ale tylko wtedy, gdy jest w ogóle co przejąć (znany odcisk innego węzła z kanałami).
- **Bezpieczny powrót:** gdy odcisku nie da się odczytać (urządzenie nie odpowiada, kontroler odrzuca polecenie, odpowiedź bez certyfikatu), łącznik zachowuje się jak dotąd - nowe urządzenie dostaje nowe kanały. Gdy odcisk się zgadza, ale funkcje nie pasują do starych kanałów, urządzenie zostaje bez kanału (nic się nie zmienia), a komunikat podpowiada przypisanie w panelu.
- Identyfikator BasicInformation UniqueID (`0/40/18`) nie jest używany: specyfikacja pozwala na jego zmianę przy resecie fabrycznym. Numeru seryjnego (`0/40/15`) urządzenia IKEA w ogóle nie podają (sprawdzone w zrzutach z `bridge/tests/fixtures/`).

**Stan sprawdzenia:** napisane i sprawdzone testami jednostkowymi (odłączanie, zamiana, licznik za gniazdkiem, odrzucanie niezgodnych, grupy, światło w grupę, przejęcie po odcisku i powrót bez odcisku, spójność `channels.lock.json` po każdej operacji) oraz wyrenderowaniem panelu z atrapą kontrolera. Nazwy polecenia, pola zapytania (`certificateType`) i odpowiedzi (`certificate`, oddawane jako base64) sprawdzone w źródłach i modelu danych obrazu `matterjs-server` 1.6.1; uruchomiony lokalnie bez radia kontroler przyjmuje `device_command` z tymi argumentami i `remove_node` (odpowiada „węzeł nie istnieje”). **Na prawdziwych urządzeniach niesprawdzone:** odczyt certyfikatu z urządzeń IKEA, przejęcie po resecie i ponownym parowaniu, zamiana, odłączenie i usunięcie z kontrolera, zachowanie kanałów w SUPLA po zmianie tematów.

## Plik `config/devices.yaml`

Wzór: `config/devices.example.yaml`. Jeśli pliku nie ma, łącznik startuje z ustawieniami domyślnymi i tworzy go przy pierwszym dopisaniu urządzenia.

| Klucz | Domyślnie | Znaczenie |
| --- | --- | --- |
| `matter.url` | `ws://127.0.0.1:5580/ws` | adres WebSocket kontrolera |
| `mqtt.host`, `mqtt.port` | `127.0.0.1`, `1883` | broker |
| `mqtt.username`, `mqtt.password` | brak | opcjonalne; dołączony Mosquitto przyjmuje połączenia anonimowe z localhosta |
| `mqtt.topic_prefix` | `m2s` | prefiks tematów |
| `heartbeat_sec` | `30` | co ile łącznik ponawia publikację stanów |
| `state_expiration_sec` | `120` | po jakim czasie bez wiadomości `supla-device` uznaje stan za nieważny; co najmniej 2× `heartbeat_sec`, `0` = bez wygasania |
| `auto_add` | `true` | automatyczne dopisywanie kanałów |
| `lights_as_channels` | `true` | światła z regulacją bieli jako kanał SUPLA „ściemniacz CCT”; `false` = sterowanie tylko z panelu |
| `update_check` | `true` | raz na dobę pytanie do API GitHuba o najnowsze wydanie (tylko informacja w panelu, patrz [aktualizacja.md](../instrukcja/aktualizacje.md)) |
| `web.enabled`, `web.host`, `web.port` | `true`, `127.0.0.1`, `8099` | panel WWW ([panel-www.md](../instrukcja/panel.md)) |
| `devices` | `[]` | lista urządzeń; wypełnia ją łącznik |

Wpis na liście `devices`: `name` (litery, cyfry, `_`, `-`), opcjonalny `caption`, `node_id`, `endpoint`, `type`, `supla_channel`. Kanał wirtualny (`virtual_switch`, `virtual_dimmer`, `virtual_cct`, `virtual_rgb`) i kanał bez źródła (`detached: true`) nie mają `node_id` ani `endpoint`; kanał odłączonego urządzenia ma zamiast nich `former_node_id` i `former_endpoint` (węzeł, który go obsługiwał - nie jest celem poleceń). Ręcznie wolno tylko dopisywać na końcu. Plik jest nadpisywany przez łącznik - komentarze dodane ręcznie nie przetrwają.

## Pliki instalacji

| Ścieżka | Zawartość | W repozytorium |
| --- | --- | --- |
| `.env` | interfejs, port dongla, hasło panelu | nie |
| `config/devices.yaml` | ustawienia łącznika i mapowanie kanałów | nie |
| `config/supla/account.json` | serwer i e-mail konta SUPLA (z panelu) | nie |
| `config/supla/supla-device.yaml` | wygenerowana konfiguracja `supla-device` - nie edytuj ręcznie | nie |
| `config/supla/channels.lock.json` | zapis trwałych kanałów | nie |
| `config/virtual-state.json` | stan kanałów wirtualnych | nie |
| `config/fingerprints.json` | odciski certyfikatów urządzeń (rozpoznanie po ponownym parowaniu) | nie |
| `config/mosquitto/mosquitto.conf` | konfiguracja brokera | tak |
| `data/otbr` | sieć Thread | nie |
| `data/matter` | tożsamość kontrolera Matter i parowania | nie |
| `data/supla` | GUID / AUTHKEY urządzenia SUPLA | nie |
| `backups/` | kopie zapasowe | nie |

## Porty

Wszystkie usługi pracują w sieci hosta i domyślnie nasłuchują **tylko na `127.0.0.1`**:

| Port | Usługa |
| --- | --- |
| 5580 | WebSocket i dashboard `matter-server` |
| 1883 | Mosquitto (bez uwierzytelniania) |
| 8081, 8080 | REST i WWW border routera |
| 8099 | panel łącznika (z LAN dopiero po ustawieniu `web.host` i hasła) |

Żadnego z nich nie wystawiaj do Internetu. Dostęp zdalny do usług lokalnych: tunel SSH, np. `ssh -L 5580:127.0.0.1:5580 <użytkownik>@<adres-rpi>`.
