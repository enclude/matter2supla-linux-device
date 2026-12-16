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

Kanał SUPLA to `MatterCover` (własne rozszerzenie `supla-device`, klasa `RollerShutterInterface`): Cloud nie pyta o czasy przejazdu, a kalibracja z SUPLA jest odrzucana - kalibruje się w samym urządzeniu. Kanał przechodzi w offline po stanie `-1 -1 0 0` albo po wygaśnięciu stanu. Sprawdzone: testy jednostkowe na ręcznie zbudowanych atrybutach (nie ma zrzutu prawdziwej rolety), kompilacja rozszerzenia i uruchomienie `supla-device` z lokalnym brokerem (kanał przyjęty, online po stanie z pozycją, offline po `-1 -1 0 0`). Niesprawdzone: prawdziwa roleta Matter i rejestracja kanału na serwerze SUPLA. Roleta na dwóch przekaźnikach (silnik czasowy) to osobny, jeszcze nierozpoczęty temat.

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

  ![Panel WWW - kanały SUPLA](img/panel-kanaly.png)
- czujnik zalania (BooleanState na endpoincie typu 0x0043) → typ `leak`, kanał SUPLA `BinaryParsed`; dopisywany od razu jak gniazdko (przy `auto_add: true`);
- temperatura (0x0402) razem z wilgotnością (0x0405) na jednym lub różnych endpointach → typ `climate`, kanał SUPLA `ThermHygroMeterParsed`; sama temperatura → typ `thermo`, kanał `ThermometerParsed`, ale dopiero gdy z listy klastrów węzła (Descriptor) wynika, że wilgotności nie ma - inaczej łącznik czeka, żeby nie zająć kanału złym typem;
- czujnik otwarcia (BooleanState na endpoincie typu 0x0015) → typ `contact`; czujnik ruchu (OccupancySensing 0x0406) → typ `motion`; oba jako kanał `BinaryParsed`;
- stężenie CO2 (0x040D) i pył PM2.5 (0x042A) → typy `co2` i `pm25`, kanały `GeneralPurposeMeasurementParsed` z domyślną jednostką ppm i µg/m³ (w SUPLA Cloud można ją zmienić). ALPSTUGA daje więc trzy kanały: `climate`, `co2`, `pm25`, a ich nazwy dostają przyrostek („ — CO2” itd.). Endpoint czujnika z klastrem OnOff (ALPSTUGA ma go na endpoincie czujnika) nie jest traktowany jak gniazdko. Indeks jakości powietrza (AirQuality 0x005B) nie ma jeszcze kanału;
- endpoint z klastrem WindowCovering (0x0102, z listy klastrów Descriptor albo z atrybutów klastra) → typ `cover`, kanał SUPLA `MatterCover`; dopisywany od razu jak gniazdko. Taki endpoint nigdy nie jest traktowany jak gniazdko, nawet gdy ma też klaster OnOff (kanał SUPLA jest trwały, więc nie może powstać z błędnym typem). Roleta tylko z nachylaniem lameli (FeatureMap bez funkcji Lift) czeka bez kanału jako nieobsługiwana;
- pozostałe czujniki i węzły bez obsługiwanego klastra → lista „bez kanału”, tylko diagnostyka.

Wyjątki od automatu: endpointy z listy `no_channel` w `devices.yaml` (parowanie z wyborem „Bez kanału SUPLA”, światło wyjęte z grupy) oraz światła sparowane od razu do grupy.

Grupa świateł to wpis typu `light_group` (światła `light_cct`, kanał SUPLA `MatterLight`) albo `light_rgb_group` (światła `light_rgb`, kanał `MatterRgbLight`, format tematów jak dla pojedynczej żarówki kolorowej) z listą `members` (pary węzeł/endpoint) zamiast własnego węzła. Dla SUPLA jest zwykłym kanałem światła; tematy MQTT: `<prefix>/group/<nazwa>/state|set`. Łącznik rozsyła polecenie do wszystkich świateł grupy i składa z nich jeden stan. Opis w panelu: [panel-www.md](panel-www.md#grupy-świateł).

Po dopisaniu łącznik zapisuje `config/devices.yaml` i generuje `config/supla/supla-device.yaml`. Kontener `supla` wykrywa zmianę pliku (sprawdza co 2 s) i restartuje `supla-device`.

Nazwa urządzenia powstaje z nazwy produktu i numeru węzła, np. `grillplats_plug_2`.

## Trwałość kanałów SUPLA

Kolejność i typ kanałów w SUPLA są trwałe. **Wolno tylko dopisywać urządzenia z kolejnym `supla_channel`** (numery od 0, bez przerw, najwyżej 127). Usunięcie kanału lub zmiana typu kończy się w SUPLA błędem „Channel conflict” i koniecznością usunięcia urządzenia z SUPLA Cloud **razem z historią**.

Zabezpieczenia:

- łącznik zapisuje `config/supla/channels.lock.json` i odmawia wygenerowania konfiguracji, w której kanał zniknął albo zmienił typ;
- urządzenie wyparowane z Matter zostaje jako kanał offline - nie usuwaj go z `devices.yaml`;
- typy nieobsługiwane nie dostają kanału „na zapas”, żeby nie zająć numeru niewłaściwym typem.

Reset - **wyłącznie po świadomym usunięciu urządzenia z SUPLA Cloud**:

```bash
docker compose run --rm bridge gen-supla-config --force --server svrXX.supla.org --mail <e-mail-konta>
```

(`gen-supla-config` bierze serwer i e-mail z opcji albo ze zmiennych `SUPLA_SERVER` / `SUPLA_MAIL`; nie czyta konta zapisanego w panelu.) Procedura resetu nie była wykonywana na sprzęcie.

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
| `update_check` | `true` | raz na dobę pytanie do API GitHuba o najnowsze wydanie (tylko informacja w panelu, patrz [aktualizacja.md](aktualizacja.md)) |
| `web.enabled`, `web.host`, `web.port` | `true`, `127.0.0.1`, `8099` | panel WWW ([panel-www.md](panel-www.md)) |
| `devices` | `[]` | lista urządzeń; wypełnia ją łącznik |

Wpis na liście `devices`: `name` (litery, cyfry, `_`, `-`), opcjonalny `caption`, `node_id`, `endpoint`, `type`, `supla_channel`. Ręcznie wolno tylko dopisywać na końcu. Plik jest nadpisywany przez łącznik - komentarze dodane ręcznie nie przetrwają.

## Pliki instalacji

| Ścieżka | Zawartość | W repozytorium |
| --- | --- | --- |
| `.env` | interfejs, port dongla, hasło panelu | nie |
| `config/devices.yaml` | ustawienia łącznika i mapowanie kanałów | nie |
| `config/supla/account.json` | serwer i e-mail konta SUPLA (z panelu) | nie |
| `config/supla/supla-device.yaml` | wygenerowana konfiguracja `supla-device` - nie edytuj ręcznie | nie |
| `config/supla/channels.lock.json` | zapis trwałych kanałów | nie |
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
