# Pułapki integracji

Przed zmianą obsługi urządzenia sprawdź zachowanie jego protokołu, sposób mapowania kanałów i ograniczenia sprzętu. Opisy odnoszą się do wersji używanych w projekcie w grudniu 2026 r.

## SUPLA i supla-device

- Serwer rozpoznaje kanał po numerze. **Pod numerem nie wolno zmienić typu** („Channel conflict”). Nowy kanał = najwyższy użyty numer + 1 (także po usuniętych). Blokada `config/supla/channels.lock.json` (format 2) - łącznik odmawia konfiguracji, która ją łamie. Typ nieobsługiwany nie dostaje kanału „na zapas”.
- Usuwanie kanałów: rozszerzenie `m2s_device` wysyła flagi 0x1000 + 0x2000 (`M2S_CHANNEL_DELETION=on|off`; puste = domyślne instalacji: nowe tak, z 0.5.x i z importu ESP nie). **Raz przyjętych flag serwer nie cofa.** Mechanizm: [jak-to-dziala.md, Usuwanie kanałów](../informacje/jak-to-dziala.md#usuwanie-kanałów). Serwer zapisuje `SubDeviceId` przy tworzeniu kanału. Zachowuj blokadę także przy zamianie sprzętu. Usunięcie podurządzenia wycofuje wszystkie jego kanały.
- Pułapka `qos`: `output.qos` w YAML i trzeci argument `LinuxMqttClient::publish` to flagi MQTT-C, nie numer QoS - `1` znaczy „retain”. Generator używa `qos: 2` (faktyczne QoS 1). Łącznik ignoruje polecenia z flagą retain.
- Obraz z przypiętego commita `main`, bo wydanie v26.9.2 nie ma `expiration_time_sec` dla źródła MQTT. Sekcja `mqtt` wymaga jawnego `use_ssl`. `CustomRelay` nie obsługuje `default_function` (funkcję ustawia się w Cloud); restart `supla-device` nie wyłącza włączonego gniazdka (sprawdzone).
- Własne typy, bo standardowe nie wystarczają: `MatterLight` / `MatterRgbLight` / `MatterDimmer` (`RgbCctParsed` na Linuksie to atrapa; do światła idą tylko polecenia z serwera, stan wraca z 3-sekundowym wstrzymaniem), `MatterMeter` (jednofazowy, offline przy nieważnych danych - `ElectricityMeterParsed` nie przechodzi w offline), `MatterCover`, `MatterRelayCover`. Kanały czujników `...Parsed` bez danych tracą pomiar, ale nie przechodzą w offline.
- Offline kanału: łącznik publikuje `{"state": -1}`; stan wygasa po 120 s bez publikacji. Tematy: [tematy-mqtt.md](tematy-mqtt.md).
- Nazwy kanałów są lokalne (`devices.yaml`); do SUPLA idą tylko jako `initial_caption` przy pierwszej rejestracji kanału. Licznik ma nazwę „<gniazdko> - licznik”.
- Rodzaj grupy świateł wyznacza typ jej kanału i zakres wspólnego sterowania. Od wersji 0.9.0 członkowie Matter i Zigbee mogą mieć różne typy, o ile zapewniają funkcje wymagane przez [rodzaj grupy](../instrukcja/kanaly.md#grupy-świateł); dla członków Zigbee łącznik zakłada natywną grupę Zigbee `m2s:<nazwa>`. Natywnych grup Matter nie używamy. Kanał grupy powstaje z pierwszym członkiem. Przypisanie do jednej grupy obowiązuje dla całego urządzenia (`node_id`), także gdy członkostwo opisuje konkretny endpoint. Wcześniejsze wielokrotne przypisania można usunąć ręcznie z edycji składu.

## Matter (`matterjs-server`)

- Obraz `ghcr.io/matter-js/matterjs-server:stable` (następca `python-matter-server`, to samo API), uid 1000. Własny klient `matter_client.py`, bez biblioteki klienckiej. Po połączeniu `server_info`; `start_listening` zwraca węzły; zdarzenia `attribute_updated` = `[node_id, "ep/klaster/atrybut", wartość]`, `node_added`, `node_updated`, `node_removed`, `node_event`. Pierwszy raport węzła po restarcie serwera przychodzi w `node_updated`.
- `VENDOR_ID`/`FABRIC_ID` (z `MATTER_VENDOR_ID`/`MATTER_FABRIC_ID`) muszą odpowiadać kopii ESP przy imporcie; bez nich serwer zakłada nowy kontroler.
- Komendy światła `MoveToLevelWithOnOff` i `MoveToColorTemperature` wymagają liczbowych `optionsMask`/`optionsOverride` (bit 1 = wykonaj przy zgaszonym).
- Rozpoznanie urządzenia po ponownym parowaniu: odcisk DAC (`config/fingerprints.json`) - przejmuje kanał, nazwę i grupy.
- Okna parowania: Matter 300 s, skanowanie QR na żywo 5 min, sesja Bluetooth telefonu 15 min. Chrome na Androidzie nie ma `maxWriteWithoutResponseSize` ani `watchAdvertisements` (segment BTP 20 B).

## Thread, porty, sprzęt

- Dongle `ot_rcp`: 460800 bodów; adres radia **musi** mieć `&uart-init-deassert` (inaczej DTR/RTS wprowadza ESP w tryb programowania i `otbr-agent` pada). Przedłużacz USB i port USB 2.0 (USB 3.0 zakłóca 2,4 GHz).
- Host to prawdziwy Linux w LAN (nie WSL2). NetworkManager ustawia `accept_ra=0` na interfejsie LAN i sam obsługuje RA; zły `INFRA_IF` = `matter-server` w pętli z „Unknown interface”.
- Otwieranie portów szeregowych (`radio-box.sh`, kreator): nigdy nie otwieraj portu w użyciu - porównanie `st_rdev` wszystkich deskryptorów (także w kontenerach), `flock`, porty z `.env` pomijane bez jawnego `--port`, najpierw zapytanie Spinel, tekst tylko do płytek, które nie odpowiedziały jak `ot_rcp`. Otwarcie zajętego portu spowodowało już 50-minutową przerwę w pracy Zigbee. W Windows ustaw `dtr=False, rts=False` przed `open()`.
- Bluetooth RPi 4 do urządzeń bywa niestabilny - parowanie po prostu ponawiać. Po resecie fabrycznym urządzenia ogłaszają się pod nowym adresem BT (kontroler najpierw próbuje starych).

## Zigbee

- Kontrolerem jest sam łącznik (`zha` + `zigpy`, wersje przypięte w `bridge/pyproject.toml`), bez Zigbee2MQTT. Radio `m2s-ncp` nie jest w `RadioType` biblioteki `zha` - własna klasa bramki. Menedżer OTA `zigpy` wyłączony.
- Pudełko `zigbee-ncp`: esp-zigbee-lib **przypięte na 2.0.5** (2.1.x nie paruje urządzeń na baterii, esp-zigbee-sdk #951); na 2.0.5 kopia sieci traci klucze łącza urządzeń. Wymiana TCLK niewymagana. Koegzystencja na jednym układzie: 802.15.4 normalnie z niskim priorytetem (średni = Wi-Fi się nie łączy), średni tylko przy otwartej sieci i ok. 20 s po skojarzeniu (`join-boost`), wysoki zagładza Wi-Fi. Osobny [wariant C5 z Wi-Fi 5 GHz i kluczami Z2M](plan-zigbee-koordynator-esp.md#priorytet-zigbee-na-c5) używa 2.1.1 i od `7920a89` podnosi priorytet na czas nadawania. Warianty z 2.1.1 ponawiają klucz sieci przy powtórnym skojarzeniu przez [zmianę w bibliotece](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#ponowne-skojarzenie-na-211), a budowa sprawdza sumy jej obiektów. Nie otwieraj CH340 do podglądu podczas pracy. Na sprawdzonej płytce już samo otwarcie resetowało ESP. Korzystaj z liczników przez HTTPS.
- Piloty IKEA: bez powiązania wysyłają na grupę 0x0000, której stos nie przyjmuje. Łącznik wiąże OnOff/LevelControl/Scenes pilota z grupą 0x0385 i dopisuje koordynator do tej grupy w pudełku (jak `default_bind_group` w Zigbee2MQTT).
- Dostępność: urządzenia zasilane z sieci łącznik pyta po 180 s ciszy, 4 nieudane = offline (ok. 7,5-8 min, `M2S_ZIGBEE_PING*`); na baterii - 6 h. Po powrocie najpierw odczyt stanu, potem przywrócenie kanału. Pudełko z koordynatorem: offline dopiero po 90 s bez radia (`M2S_ZIGBEE_OFFLINE_GRACE`). Okno parowania 5 min (254 s + jedno przedłużenie).
- Aktualizacje firmware urządzeń: tylko na żądanie, sprawdzanie w internecie domyślnie wyłączone; nie wysyłaj tej samej ani starszej wersji, nie używaj `force`.

## Urządzenia IKEA

VID 4476. [Rejestr modeli CSA DCL](https://on.dcl.csa-iot.org/dcl/model/models/4476).

- PID: 4096 GRILLPLATS; 36864-36868 KAJPLATS WS; 36869-36871 KAJPLATS CWS; 32773 TIMMERFLOTTE; 32774 KLIPPBOK; 32775/12290 MYGGBETT; 12288/12291 MYGGSPRAY; 12289/12292 ALPSTUGA; 32768/32769/8192/8193 BILRESA; 20480 LILJEBAGGE.
- GRILLPLATS: reset = ON/OFF ok. 10 s, tryb parowania 15 min po włożeniu do prądu. Pomiary na endpoincie 2 (klastry 144/145, mV, mA, mW, mWh). W `2/145/1` pole `0` to energia, pole `4` to czas od startu, nie energia. Częstotliwość `2/144/14` zgłaszana jako `50` zamiast mHz - łącznik jej nie przekazuje.
- Dopisywanie nowego typu urządzenia ze zrzutu diagnostycznego: [rozwoj.md](rozwoj.md#dopisywanie-obsługi-nowego-typu-urządzenia).
