# Obsługiwane urządzenia

Typ urządzenia łącznik rozpoznaje sam po parowaniu: czyta listę klastrów każdego endpointu i dobiera kanały SUPLA. Urządzenie, którego typu nie zna, zostaje sparowane bez kanału, bo typu kanału SUPLA nie da się później zmienić ([Trwałość kanałów SUPLA](jak-to-dziala.md#trwałość-kanałów-supla)).

## Rodzaje kanałów

| Funkcja urządzenia (klaster Matter) | Typ | Kanał SUPLA | Stan sprawdzenia |
| --- | --- | --- | --- |
| OnOff (0x0006) bez LevelControl | `onoff` | przekaźnik (`CustomRelay`) | na sprzęcie (GRILLPLATS) |
| ElectricalPowerMeasurement (0x0090), ElectricalEnergyMeasurement (0x0091) | `meter` | licznik energii, jedna faza (`MatterMeter`); V, A, W, kWh | na sprzęcie (GRILLPLATS); licznik z samą energią oddaną (`CumulativeEnergyExported`, np. Sonoff S61) tylko testami |
| OnOff + LevelControl + ColorControl (temperatura barwowa) | `light_cct` | ściemniacz CCT (`MatterLight`) | na sprzęcie (KAJPLATS WS GU10 i E27); wymaga protokołu SUPLA 28 na serwerze |
| jak wyżej + barwa i nasycenie (ColorCapabilities, bit HS) | `light_rgb` | ściemniacz CCT + RGB (`MatterRgbLight`) | na sprzęcie (KAJPLATS CWS) |
| grupa z regulacją bieli albo grupa kolorowa | `light_group`, `light_rgb_group` | ściemniacz CCT albo ściemniacz CCT + RGB | grupę WS sprawdzono na czterech KAJPLATS GU10. Sterowanie grupą z aplikacji SUPLA pozostaje do potwierdzenia. |
| grupa świateł z samą jasnością | `light_dimmer_group` | ściemniacz (`MatterDimmer`) | na sprzęcie niesprawdzone |
| BooleanState (0x0045) na endpoincie typu „czujnik zalania” (0x0043) | `leak` | czujnik binarny (`BinaryParsed`), funkcję „czujnik zalania” ustawia się w Cloud | na sprzęcie (KLIPPBOK) |
| TemperatureMeasurement (0x0402) z RelativeHumidityMeasurement (0x0405) | `climate` | termometr z higrometrem (`ThermHygroMeterParsed`) | na sprzęcie (TIMMERFLOTTE, ALPSTUGA) |
| sama temperatura (0x0402) | `thermo` | termometr (`ThermometerParsed`) | tylko testy jednostkowe |
| CarbonDioxideConcentrationMeasurement (0x040D) | `co2` | ogólny kanał pomiarowy, ppm (`GeneralPurposeMeasurementParsed`) | na sprzęcie (ALPSTUGA) |
| Pm25ConcentrationMeasurement (0x042A) | `pm25` | ogólny kanał pomiarowy, µg/m³ (`GeneralPurposeMeasurementParsed`) | na sprzęcie (ALPSTUGA) |
| OccupancySensing (0x0406), bit 0 | `motion` | czujnik binarny (`BinaryParsed`), funkcja domyślna „ruch” | na sprzęcie (MYGGSPRAY, 2026-12-16) |
| BooleanState (0x0045) na endpoincie typu „kontaktron” (0x0015) | `contact` | czujnik binarny (`BinaryParsed`), funkcja domyślna „drzwi” | tylko testy jednostkowe |
| PowerSource (0x002F), poziom baterii | pole `battery` kanału czujnika | poziom baterii w stanie kanału | na sprzęcie (KLIPPBOK, TIMMERFLOTTE) |
| WindowCovering (0x0102) | `cover` | roleta (`MatterCover`) | testy i `supla-device` z lokalnym brokerem; bez prawdziwej rolety ([niżej](#roleta-matter)) |
| dwa endpointy OnOff, tylko na wyraźny wybór | `cover_relays` | roleta z czasem przejazdu (`MatterRelayCover`) | testy i `supla-device` z lokalnym brokerem; bez prawdziwego urządzenia ([niżej](#roleta-na-dwóch-przekaźnikach)) |
| OnOff + LevelControl bez regulacji bieli (typ urządzenia „ściemniane światło” 0x0101) | `light_dimmer` | ściemniacz (`MatterDimmer`) | tylko testy jednostkowe |
| AirQuality (0x005B), zamki, termostaty Matter i inne | - | bez kanału | nieobsługiwane, można sparować i pobrać zrzut diagnostyczny |

Kolumna „Typ” to typ urządzenia w `config/devices.yaml`, a w nawiasie przy kanale SUPLA jest typ kanału w `supla-device`. Kanały SUPLA bez urządzenia (przełącznik, ściemniacz, żarówki) opisuje [Kanały wirtualne](../instrukcja/kanaly.md#kanały-wirtualne). Jak urządzenia wyglądają w SUPLA Cloud i w aplikacji: [Widok w SUPLA](widok-w-supla.md). Format tematów MQTT każdego rodzaju: [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md).

## Sprawdzone urządzenia

Urządzenia sparowane z bramką na Raspberry Pi 4B (parowanie przez Bluetooth do własnej sieci Thread).

| Urządzenie | Kanały SUPLA | Co sprawdzono |
| --- | --- | --- |
| IKEA GRILLPLATS (gniazdko) | przekaźnik i licznik energii | sterowanie z panelu i z aplikacji SUPLA, przycisk na gniazdku widoczny w aplikacji, kanał offline po ok. 120 s od odłączenia, pomiary napięcia, prądu i mocy |
| IKEA KAJPLATS E27 WS globe 1521lm, KAJPLATS E27 WS G60 clear 470lm | ściemniacz CCT | jasność i biel z SUPLA Cloud i z panelu; żarówka 470 lm jako osobny kanał reaguje na polecenia (potwierdzone przez użytkownika) |
| IKEA KAJPLATS GU10 WS 575lm (cztery) | jedna grupa świateł (ściemniacz CCT) | parowanie prosto do grupy, stan w SUPLA, sterowanie i „Znajdź” z panelu |
| IKEA KAJPLATS CWS | ściemniacz CCT + RGB | rejestracja w SUPLA, kolory z panelu, biel i kolor z aplikacji SUPLA (potwierdzone przez użytkownika) |
| IKEA KLIPPBOK (czujnik zalania) | czujnik binarny z baterią | kanał i bateria w SUPLA Cloud; po zamoczeniu stan zmienia się w SUPLA (potwierdzone przez użytkownika) |
| IKEA TIMMERFLOTTE (temperatura i wilgotność) | termometr z higrometrem, bateria | odczyty z baterią w aplikacji SUPLA |
| IKEA ALPSTUGA (monitor jakości powietrza) | temperatura i wilgotność, CO2, PM2.5 | wszystkie trzy kanały w aplikacji SUPLA; indeksu jakości powietrza nie ma |
| IKEA MYGGSPRAY (czujnik ruchu) | czujnik binarny „ruch” | 2026-12-16: kanał dodany automatycznie, rejestracja w SUPLA bez konfliktu kanałów, wykryty ruch dotarł do kanału |

Niesprawdzone z wersją Linux: czujnik otwarcia (np. IKEA MYGGBETT), rolety, urządzenia Matter na Wi-Fi (moduł Sonoff MINI-RBS działał z [wersją ESP](https://enclude.github.io/matter2supla-esp/)), gniazdka z samą energią oddaną (np. Sonoff S61).

## Jak łącznik dobiera kanał

Gdy kontroler zgłosi nowy węzeł, łącznik szuka endpointów z klastrem OnOff:

- OnOff bez LevelControl → typ `onoff`, kanał SUPLA `CustomRelay`; przy `auto_add: true` dopisywany od razu z kolejnym numerem;
- OnOff + LevelControl + temperatura bieli → typ `light_cct`, kanał SUPLA `MatterLight` (ściemniacz CCT, własne rozszerzenie `supla-device`); przy `lights_as_channels: false` bez kanału, sterowanie tylko z panelu;
- OnOff + LevelControl + temperatura bieli + barwa i nasycenie (ColorCapabilities, bit HS) → typ `light_rgb`, kanał SUPLA `MatterRgbLight`;
- OnOff + LevelControl bez regulacji bieli na endpoincie typu „ściemniane światło” (0x0101) → typ `light_dimmer`, kanał SUPLA `MatterDimmer` (ściemniacz, sama jasność); inne światła → bez kanału, jeszcze nieobsługiwane;
- endpoint z pomiarem mocy lub energii → typ `meter`, kanał SUPLA `MatterMeter` (jednofazowy licznik energii, własne rozszerzenie `supla-device`); w panelu stoi pod swoim gniazdkiem, a jego nazwa wynika z nazwy gniazdka;
- czujnik zalania (BooleanState na endpoincie typu 0x0043) → typ `leak`, kanał SUPLA `BinaryParsed`; dopisywany od razu jak gniazdko (przy `auto_add: true`);
- temperatura (0x0402) razem z wilgotnością (0x0405) na jednym lub różnych endpointach → typ `climate`, kanał SUPLA `ThermHygroMeterParsed`; sama temperatura → typ `thermo`, kanał `ThermometerParsed`, ale dopiero gdy z listy klastrów węzła (Descriptor) wynika, że wilgotności nie ma - inaczej łącznik czeka, żeby nie zająć kanału złym typem;
- czujnik otwarcia (BooleanState na endpoincie typu 0x0015) → typ `contact`; czujnik ruchu (OccupancySensing 0x0406) → typ `motion`; oba jako kanał `BinaryParsed`;
- stężenie CO2 (0x040D) i pył PM2.5 (0x042A) → typy `co2` i `pm25`, kanały `GeneralPurposeMeasurementParsed` z domyślną jednostką ppm i µg/m³ (w SUPLA Cloud można ją zmienić). ALPSTUGA daje więc trzy kanały: `climate`, `co2`, `pm25`, a ich nazwy dostają dopisek rodzaju (temperatura i wilgotność, CO2, PM2.5). Endpoint czujnika z klastrem OnOff (ALPSTUGA ma go na endpoincie czujnika) nie jest traktowany jak gniazdko. Indeks jakości powietrza (AirQuality 0x005B) nie ma jeszcze kanału;
- endpoint z klastrem WindowCovering (0x0102, z listy klastrów Descriptor albo z atrybutów klastra) → typ `cover`, kanał SUPLA `MatterCover`; dopisywany od razu jak gniazdko. Taki endpoint nigdy nie jest traktowany jak gniazdko, nawet gdy ma też klaster OnOff (kanał SUPLA jest trwały, więc nie może powstać z błędnym typem). Roleta tylko z nachylaniem lameli (FeatureMap bez funkcji Lift) czeka bez kanału jako nieobsługiwana;
- dwa przekaźniki (OnOff bez LevelControl) jednego węzła → zawsze dwa kanały `onoff`; roleta na dwóch przekaźnikach (`cover_relays`, kanał `MatterRelayCover`) powstaje tylko na wyraźny wybór przy parowaniu albo z listy bez kanału, gdy oba przekaźniki nie mają jeszcze kanałów;
- pozostałe czujniki i węzły bez obsługiwanego klastra → lista „bez kanału”, tylko diagnostyka.

Wyjątki od automatu: endpointy z listy `no_channel` w `devices.yaml` (parowanie z wyborem „Bez kanału SUPLA”, światło wyjęte z grupy) oraz światła sparowane od razu do grupy.

Od wersji 0.9.0 typ grupy określa wspólny zakres sterowania. Grupa z samą jasnością przyjmuje światła `light_dimmer`, `light_cct` i `light_rgb`, grupa z regulacją bieli przyjmuje `light_cct` i `light_rgb`, a grupa kolorowa przyjmuje tylko `light_rgb`. Zasady są takie same dla Matter i Zigbee. [Grupy świateł](../instrukcja/kanaly.md#grupy-świateł).

Nazwa urządzenia powstaje z nazwy produktu i numeru węzła, np. `grillplats_plug_2`.

## Czujniki

Funkcję kanału zalania ustawia się w SUPLA Cloud; kanały ruchu i otwarcia dostają funkcję domyślną przy pierwszej rejestracji (w Cloud można ją zmienić, np. drzwi na okno). Typ `motion` jest sprawdzony na sprzęcie (2026-12-16): IKEA MYGGSPRAY sparowany przez Bluetooth na Raspberry Pi dostał automatycznie kanał ruchu, kanał zarejestrował się w SUPLA bez konfliktu kanałów, a wykryty ruch dotarł do kanału. Typy `thermo` i `contact` są sprawdzone tylko testami jednostkowymi na spreparowanych atrybutach, bez prawdziwego urządzenia i bez rejestracji w SUPLA. Kanały `...Parsed` nie przechodzą w offline przy braku danych (pomiar jest wtedy niedostępny). Licznik energii (`MatterMeter`, własne rozszerzenie) przechodzi w offline.

## Rolety

### Roleta Matter

Roleta (`cover`, klaster WindowCovering 0x0102) używa zwykłego tekstu. Pozycję, kierunek ruchu i kalibrację prowadzi samo urządzenie; łącznik tylko przekłada atrybuty. Pozycja ma w Matter i w SUPLA tę samą konwencję: 0 = otwarta, 100 = zamknięta.

Kanał SUPLA to `MatterCover` (własne rozszerzenie `supla-device`, klasa `RollerShutterInterface`): Cloud nie pyta o czasy przejazdu, a kalibracja z SUPLA jest odrzucana - kalibruje się w samym urządzeniu. Kanał przechodzi w offline po stanie `-1 -1 0 0` albo po wygaśnięciu stanu. Sprawdzone: testy jednostkowe na ręcznie zbudowanych atrybutach (nie ma zrzutu prawdziwej rolety), kompilacja rozszerzenia i uruchomienie `supla-device` z lokalnym brokerem (kanał przyjęty, online po stanie z pozycją, offline po `-1 -1 0 0`). Niesprawdzone: prawdziwa roleta Matter i rejestracja kanału na serwerze SUPLA.

Format tematów: [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md#roleta-matter).

### Roleta na dwóch przekaźnikach

Urządzenie z dwoma przekaźnikami (np. podwójny przekaźnik Sonoff) może sterować silnikiem rolety: jeden przekaźnik podnosi, drugi opuszcza. Taki kanał (`cover_relays`) powstaje **wyłącznie na wyraźny wybór** - przy parowaniu („Roleta na dwóch przekaźnikach”) albo z listy urządzeń bez kanału. Domyślnie każdy przekaźnik dostaje własny kanał, a kanału SUPLA nie da się potem zmienić, więc dwa istniejące kanały przekaźników nigdy nie są zamieniane w roletę.

Pozycję liczy **silnik czasowy `RollerShutter` z `supla-device`** (ten sam, co w zwykłych sterownikach rolet SUPLA): czasy otwierania i zamykania ustawia się w SUPLA Cloud, kalibracja to przejazd do krańca, działają opcje „odwrócony silnik” i margines czasu. Łącznik niczego nie liczy - raportuje stan przekaźników i wykonuje polecenia. Przekaźnik o niższym numerze endpointu to „góra”, następny to „dół” (odwrotne podłączenie poprawia się w Cloud opcją odwróconego silnika); kolejne przekaźniki urządzenia zostają osobnymi kanałami. W `devices.yaml` to jeden wpis: `endpoint` = góra, `endpoint_down` = dół.

Blokada wzajemna działa po obu stronach. Rozszerzenie włącza przekaźnik dopiero wtedy, gdy drugi potwierdził raportem, że jest wyłączony; bez potwierdzenia w ciągu 3 s ruch jest przerywany, a w czasie oczekiwania pozycja się nie zmienia (czas ruchu liczy się od faktycznego włączenia). Łącznik odrzuca `ON`, dopóki drugi przekaźnik nie jest zgłoszony jako wyłączony (nieznany stan też blokuje), a gdy urządzenie zgłosi oba włączone (np. przyciski bez własnej blokady) - sam wyłącza oba, także gdy `supla-device` nie działa. Przekaźnik włączony albo wyłączony poza bramką (przycisk na urządzeniu) jest traktowany jak ruch w tę stronę albo stop, więc pozycja dalej się liczy, a limit czasu ruchu wyłącza zapomniany przekaźnik. Do czasu ustawienia czasów roleta jedzie tylko do końca (otwórz / zamknij) i zatrzymuje się po 60 s. Przy utracie łączności w trakcie ruchu pozycja staje się nieznana (kalibracja przy następnym ruchu), a przekaźnik zostaje włączony, dopóki silnik nie zatrzyma się na wyłączniku krańcowym.

Pozycja i czasy przejazdu są zapisywane po zatrzymaniu w pliku `m2s_relay_cover_<kanał>.txt` w katalogu stanu `supla-device` (`data/supla`), więc restart nie wymaga kalibracji. Zapis stanu samego `supla-device` nie wystarcza: przepada po każdym dopisaniu kanału.

Kanał SUPLA to `MatterRelayCover` (własne rozszerzenie `supla-device`, podklasa `RollerShutter`). Typ, lista funkcji i flagi kanału są takie same jak dla tej rolety w wersji ESP (ta sama klasa bazowa i to samo ustawienie: bez przycisków SUPLA). Dokładność pozycji zależy od opóźnień Matter i MQTT (zwykle dziesiątki-setki ms). Silnik musi mieć wyłączniki krańcowe; jeśli urządzenie ma własną blokadę przekaźników albo automatyczne wyłączenie, warto je włączyć.

Sprawdzone: testy jednostkowe łącznika na ręcznie zbudowanych atrybutach (nie ma zrzutu prawdziwego podwójnego przekaźnika), kompilacja rozszerzenia i uruchomienie `supla-device` z lokalnym brokerem, bez serwera SUPLA, z czasami przejazdu wczytanymi z pliku stanu: polecenia `OPEN`/`CLOSE`/pozycja z tematu `cmd` dają właściwe komendy przekaźników, pozycja biegnie zgodnie z czasem, zmiana kierunku czeka na potwierdzenie wyłączenia (bez potwierdzenia ruch jest przerywany po 3 s), oba włączone są wyłączane, przekaźnik włączony z zewnątrz jest traktowany jak ruch, stan `-1 -1 -1` przełącza kanał w offline, a pozycja wraca po restarcie. Niesprawdzone: prawdziwe urządzenie, rejestracja kanału na serwerze SUPLA, czasy i kalibracja ustawiane z SUPLA Cloud oraz sterowanie z aplikacji SUPLA.

Format tematów: [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md#roleta-na-dwóch-przekaźnikach).

## Urządzenia Zigbee

Urządzenia Zigbee ([Zigbee](../instrukcja/zigbee.md)) przechodzą przez to samo rozpoznanie co urządzenia Matter: łącznik przekłada klastry ZCL urządzenia na postać Matter i dalej dobiera kanał jak wyżej. Klastry wspólne dla obu standardów (OnOff, LevelControl, ColorControl, WindowCovering, temperatura, wilgotność, obecność, Identify) mają te same numery i atrybuty, więc przechodzą bez zmian. Przeliczane są:

| Zigbee (ZCL) | Postać Matter | Typ i kanał SUPLA |
| --- | --- | --- |
| OnOff (0x0006) bez LevelControl | bez zmian | `onoff`, przekaźnik (`CustomRelay`) |
| OnOff + LevelControl na urządzeniu „ściemniane światło” (HA 0x0101, ZLL 0x0100) | typ urządzenia 0x0101 | `light_dimmer`, ściemniacz (`MatterDimmer`) |
| + ColorControl z temperaturą bieli | bez zmian | `light_cct` (`MatterLight`) |
| + ColorControl z barwą i nasyceniem | bez zmian | `light_rgb` (`MatterRgbLight`) |
| Metering (0x0702) w kWh, ElectricalMeasurement (0x0B04) | ElectricalEnergyMeasurement 0x0091 (mWh), ElectricalPowerMeasurement 0x0090 (mV, mA, mW) z mnożnikami i dzielnikami urządzenia | `meter` (`MatterMeter`) |
| IAS Zone (0x0500), typ „kontaktron” albo „klamka” | BooleanState 0x0045 na typie 0x0015 (alarm = otwarte, czyli `false`) | `contact` (`BinaryParsed`) |
| IAS Zone, typ „czujnik wody” | BooleanState 0x0045 na typie 0x0043 | `leak` (`BinaryParsed`) |
| IAS Zone, typ „czujnik ruchu” (gdy brak klastra OccupancySensing), także eWeLink MS01 bez odczytanego typu | OccupancySensing 0x0406 | `motion` (`BinaryParsed`) |
| TemperatureMeasurement (0x0402), RelativeHumidity (0x0405) | bez zmian | `climate` albo `thermo` |
| PowerConfiguration (0x0001), BatteryPercentageRemaining | PowerSource 0x002F/12 (ta sama skala 0,5 %) | pole `battery` kanału czujnika |
| WindowCovering (0x0102) | bez zmian | `cover` (`MatterCover`) |
| Basic (0x0000) | BasicInformation (producent, model, wersja) | opis w panelu |

Pozostałe urządzenia (piloty, przyciski, termostaty, urządzenia Tuya bez obsługi w `zha-quirks` itd.) zostają w sieci bez kanału, z diagnostyką. Zrzut diagnostyczny urządzenia Zigbee zawiera endpointy, klastry i atrybuty z pamięci biblioteki (bez klucza sieci).

**Stan sprawdzenia:** przekład i dobór kanałów sprawdzone testami jednostkowymi na zmyślonych urządzeniach (gniazdko z pomiarem, żarówka CCT, ściemniacz, czujnik otwarcia); żadne prawdziwe urządzenie Zigbee nie było jeszcze sparowane z łącznikiem.

## Klimatyzatory Midea po Wi-Fi

Od wersji 0.13.0 [integracja Midea](../instrukcja/midea.md) obsługuje klimatyzatory AC (`0xAC`) i CC (`0xCC`) z modułem LAN V2 lub V3 na porcie TCP 6444. Dostępne tryby wynikają z możliwości urządzenia. Integracja jest niezależna od obsługi termostatów Matter i Zigbee.

| Funkcja | Typ w bramce | Kanał SUPLA |
| --- | --- | --- |
| Tryb pracy i nastawa | `midea_ac` | termostat HVAC grzania i chłodzenia, obsługa ręczna i program tygodniowy |
| Pomiar temperatury w pokoju | `midea_temp` | termometr przypisany do termostatu |

Prędkość wentylatora ustawisz w panelu bramki, zależnie od modelu i trybu. Na sprzęcie potwierdzono wykrycie AC V3 po IP. [Zakres prób](../instrukcja/midea.md#stan-sprawdzenia) obejmuje też odczyty z atrap, panel i protokół SUPLA.

## Licznik DTSU przez HTTP

Od 0.13.1 [DTSU666CT](../instrukcja/dtsu.md) z adapterem zwracającym `data.tblDTSU` może dostarczać pomiary faz i częstotliwość do jednego kanału `dtsu_meter`. Funkcję włącza się w ustawieniach systemu. Obie sumy kWh widać w panelu. Po [włączeniu wysyłania energii do SUPLA](../instrukcja/dtsu.md#energia-w-supla) pojawiają się na tym samym kanale w polach L3.

## Urządzenia Matter na Wi-Fi

Urządzenia Matter na Wi-Fi (np. moduł rolet Sonoff MINI-RBS) paruje się przez Bluetooth tak jak urządzenia Thread, ale kontroler przekazuje im nazwę i hasło sieci Wi-Fi zapisane wcześniej w panelu. Muszą trafić do tej samej podsieci co host. Wymagania i stan sprawdzenia: [Parowanie](../pierwsze-kroki/parowanie.md#urządzenia-matter-na-wi-fi).

## Urządzenie nieobsługiwane

Urządzenie nieznanego typu można sparować: trafia na listę [Urządzenia bez kanału](../instrukcja/kanaly.md#urządzenia-bez-kanału) i nie zajmuje numeru kanału SUPLA. Jego zrzut diagnostyczny (przycisk „Diagnostyka” w panelu) jest punktem wyjścia do dopisania obsługi; dołącz go do [zgłoszenia](https://github.com/enclude/matter2supla-linux-device/issues). Jak dopisuje się nowy typ: [Testy i wydania](../dla-rozwijajacych/rozwoj.md#dopisywanie-obsługi-nowego-typu-urządzenia).

## Znane ograniczenia

- GRILLPLATS (fw 1.4.6) zgłasza częstotliwość w innej jednostce niż specyfikacja, więc łącznik jej nie przekazuje.
- Kanały czujników nie przechodzą w offline przy braku danych; pomiar jest wtedy tylko niedostępny ([Dostępność](jak-to-dziala.md#dostępność-offline)).
