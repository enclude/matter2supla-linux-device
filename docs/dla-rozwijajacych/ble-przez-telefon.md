# Bluetooth telefonu przy parowaniu: protokół i projekt

Strona opisuje, jak telefon z przeglądarką (Web Bluetooth) zastępuje adapter Bluetooth serwera przy parowaniu urządzeń Matter. Instrukcja dla użytkownika: [Parowanie, Bluetooth telefonu](../pierwsze-kroki/parowanie.md#bluetooth-telefonu-zamiast-serwera).

**Stan (2026-12-17):** protokół sprawdzony w źródłach `matterjs-server` 1.6.1 (to jest dziś `:stable`) i Chromium; łącznik i strona sprawdzone testami z atrapą kontrolera i skryptowanym „telefonem” na poziomie protokołu oraz **na sprzęcie**: prawdziwe parowanie czujnika IKEA MYGGSPRAY przez Chrome 159 na Androidzie udało się za pierwszym razem ([pomiary niżej](#pomiary-na-sprzęcie-2026-12-17)).

## Skąd telefon w parowaniu

`matterjs-server` ma tryb pośrednika Bluetooth (`BLE_PROXY=true`, opcja `--ble-proxy`): kontroler nie używa wtedy własnego adaptera, tylko zleca operacje Bluetooth klientowi połączonemu przez WebSocket `/ble`. Klientem może być cokolwiek, co ma radio i potrafi wykonać te polecenia - u nas strona panelu otwarta na telefonie.

```text
urządzenie Matter ~~BLE~~ telefon (Chrome, Web Bluetooth)
                            │ wss://<bramka>:8099/api/ble-phone/ws  (sesja panelu, HTTPS)
                          łącznik (bridge)  - przekazuje ramki bez zmian
                            │ ws://127.0.0.1:5580/ble  (tylko pętla zwrotna)
                          matterjs-server (BLE_PROXY=true)
```

WebSocket kontrolera nie ma uwierzytelniania („rely on network-level security”, `docs/ble-proxy-protocol.md`), więc nigdy nie wystawiamy go do sieci. Telefon rozmawia wyłącznie z łącznikiem, w sesji panelu po HTTPS.

## Tryb pośrednika a Bluetooth serwera

Źródła: [`MatterServer.ts`](https://github.com/matter-js/matterjs-server/blob/v1.6.1/packages/matter-server/src/MatterServer.ts), [`ProxyBleClient.ts`](https://github.com/matter-js/matterjs-server/blob/v1.6.1/packages/ble-proxy/src/ProxyBleClient.ts).

- **Pośrednik i lokalny adapter wykluczają się.** Przy obu ustawieniach kontroler pisze „--ble-proxy and --bluetooth-adapter are mutually exclusive. Using --ble-proxy.” i nie ładuje D-Bus/noble.
- Dlatego są dwa dodatki compose, do wyboru jeden: `docker-compose.bluetooth.yml` (Bluetooth serwera, jak dotąd na RPi) albo `docker-compose.ble-proxy.yml` (telefon). Zmiana wymaga ponownego utworzenia kontenera `matter-server`; dane fabric i sparowane urządzenia zostają.
- Klientów może być kilku naraz: polecenie skanowania idzie do wszystkich, a urządzenie „należy” do klienta, który pierwszy je zgłosił (przez 15 min). Gdyby ktoś chciał zachować także Bluetooth serwera, mógłby obok telefonu uruchomić na hoście klienta `matter-ble-proxy` (Python, bleak) - **nie robimy tego i nie było to sprawdzane**.
- Bez połączonego klienta kontroler czeka na niego do 30 s przy starcie skanowania, potem zgłasza błąd. Dlatego strona łączy się z pośrednikiem **przed** wysłaniem `commission_with_code`.
- `server_info` kontrolera ma pole `ble_proxy_enabled`; łącznik pokazuje je w panelu (`server.ble_proxy`).

## Protokół `/ble` (wersja 1)

Źródło: [`docs/ble-proxy-protocol.md`](https://github.com/matter-js/matterjs-server/blob/v1.6.1/docs/ble-proxy-protocol.md) i typy w [`BleProxyProtocol.ts`](https://github.com/matter-js/matterjs-server/blob/v1.6.1/packages/ble-proxy/src/BleProxyProtocol.ts). Między 1.6.1 a `main` (2026-12-17) protokół się nie zmienił.

**Ramki.** Tekstowe: jeden obiekt JSON. Binarne: `[kod u8][uchwyt połączenia u16, big-endian][dane]`, co najmniej 3 bajty:

| Kod | Kierunek | Znaczenie |
| --- | --- | --- |
| `0x01` WRITE_DATA | kontroler → klient | zapis do charakterystyki z ostatniego `write_and_subscribe` (C1), zawsze z potwierdzeniem (ATT Write Request) |
| `0x02` NOTIFICATION | klient → kontroler | wskazanie z subskrybowanej charakterystyki (C2) |
| `0x03` READ_RESPONSE | klient → kontroler | opcjonalna binarna odpowiedź na odczyt |

**Powitanie.** Klient wysyła w ciągu 10 s `{"type":"hello","version":1}`, kontroler odpowiada `{"type":"hello_response","version":1}` (przy złej wersji dodaje `"error":"unsupported_version"` i zamyka). Potem kontroler wysyła ping co 15 s i rozłącza po 45 s ciszy; na każde polecenie czeka najwyżej 60 s.

**Koperty:**

```ts
interface CommandMessage { id: number; command: string; args?: Record<string, unknown>; }        // kontroler → klient
interface SuccessResponseMessage { id: number; success: true; result?: Record<string, unknown>; }
interface ErrorResponseMessage { id: number; success: false; error: string; message: string; }
interface EventMessage { event: string; data: Record<string, unknown>; }                          // klient → kontroler
```

**Polecenia (wysyłane przez kontroler w czasie parowania):**

| Polecenie | Argumenty | Wynik |
| --- | --- | --- |
| `start_scan` | `{"service_uuids":["fff6"],"allow_duplicates":false}` | `{}`; ponowny `start_scan` w trakcie skanu też sukces |
| `stop_scan` | - | `{}` |
| `connect` | `{"address": "..."}` | `{"connection_handle": n, "mtu": m}` - `mtu` to ATT MTU; „report 23 when unknown, never more than the link carries” |
| `discover_services` | `{connection_handle}` | `{"services":[{"uuid":"..."}]}` - musi być `fff6` (dowolny zapis UUID) |
| `discover_characteristics` | `{connection_handle, service_uuid}` | `{"characteristics":[{"uuid", "properties": ["read"\|"write"\|"write-without-response"\|"notify"\|"indicate"]}]}` - C1 i C2 obowiązkowe |
| `read_characteristic` | `{connection_handle, characteristic_uuid}` | `{"value": base64}` - tylko C3 i tylko gdy ogłoszenie ma bajt dodatkowych danych ≠ 0 |
| `write_and_subscribe` | `{connection_handle, write_uuid: C1, write_value: base64, write_response: true, subscribe_uuid: C2}` | `{}` - najpierw zapis z potwierdzeniem, potem włączenie wskazań C2, dopiero potem odpowiedź; wskazanie (odpowiedź uzgadniania BTP) może przyjść ramką `0x02` przed odpowiedzią JSON |
| `unsubscribe_characteristic` | `{connection_handle, characteristic_uuid}` | `{}` - tylko przy jednorazowym powrocie do segmentów 20 B (niżej) |
| `disconnect` | `{connection_handle}` | `{}` |

Kontroler nigdy nie wysyła `request_mtu`, `write_characteristic` ani `subscribe_characteristic` (są w protokole dla innych klientów).

**Zdarzenia klienta:** `device_discovered {address, name?, rssi?, connectable, service_data?: {uuid: base64}, manufacturer_data?, service_uuids?}`, `disconnected {connection_handle, reason?}`, `scan_stopped {reason}`, `characteristic_notification {connection_handle, characteristic_uuid, value}` (zamiennik ramki `0x02`).

**Kody błędów:** `bluetooth_unavailable`, `device_not_found`, `connection_failed`, `already_connected`, `not_connected` (kontroler traktuje jak rozłączenie), `timeout`, `service_not_found`, `characteristic_not_found`, `read_failed`, `write_failed`, `subscribe_failed`, `not_subscribed`, `notify_not_supported`, `internal_error` i inne z listy w specyfikacji.

**UUID:** usługa `fff6`; C1 `18EE2EF5-263D-4559-959F-4F9C429F9D11` (zapis), C2 `18EE2EF5-263D-4559-959F-4F9C429F9D12` (wskazania), C3 `64630238-8772-45F2-B87D-748A83218F04` (dodatkowe dane; tabela w specyfikacji błędnie podaje `...9D13`, właściwa wartość jest w `BleConsts.ts` matter.js).

### Co kontroler sprawdza w ogłoszeniu

Źródło: `ProxyBleClient.ts` (`#handleDeviceDiscovered`), matter.js `BleScanner` i `BtpCodec.decodeBleAdvertisementServiceData`.

- `connectable` musi być `true`, a dane usługi `fff6` mieć **dokładnie 8 bajtów** (little-endian): bajt 0 = `0x00`, wyróżnik `u16` (12 bitów, bity wersji = 0), VID `u16`, PID `u16`, bajt dodatkowych danych.
- `address` jest tylko kluczem - kontroler nie sprawdza, czy to adres MAC.
- Kod QR szuka po pełnym 12-bitowym wyróżniku, kod ręczny po 4-bitowym krótkim (`(D >> 8) & 0xF`). Przy kodzie z VID/PID (QR, 21 cyfr) VID i PID z ogłoszenia muszą się zgadzać z kodem; brak identyfikatorów nie odrzuca.
- Właściwym dowodem tożsamości jest PASE (kod parowania): wybór złego urządzenia kończy się nieudanym PASE, nie szkodą.

### Rozmiar segmentu BTP

- Segment BTP = `clamp(mtu - 3, 20, 244)` z `mtu` z odpowiedzi na `connect`; uzgodnienie BTP proponuje ten rozmiar, okno 255, wersję 4, a sesja bierze minimum z propozycji urządzenia.
- Jeśli urządzenie milknie po uzgodnieniu z segmentem > 20 B, kontroler raz wysyła `unsubscribe_characteristic` (C2) i drugie `write_and_subscribe` z 20 B.
- MTU przechodzi wyłącznie w wyniku `connect`. Za duża wartość jest groźniejsza niż za mała.

## Przeglądarka: co Web Bluetooth daje, a czego nie

Źródła: kod Chromium (`main`, 2026-12-17) na chromium.googlesource.com, lista blokad [WebBluetoothCG/registries `gatt_blocklist.txt`](https://github.com/WebBluetoothCG/registries/blob/master/gatt_blocklist.txt).

| Wymaganie kontrolera | Web Bluetooth | Rozwiązanie |
| --- | --- | --- |
| skanowanie i ogłoszenia z danymi `fff6` | `requestDevice` pokazuje okno wyboru; filtr `services` dopasowuje listę UUID z ogłoszenia i usługi GATT, **nie klucze danych usługi**, a filtra `serviceData` nie ma (TODO crbug 707635). `watchAdvertisements()` (z `serviceData`) jest **eksperymentalne** - tylko z flagą „Experimental Web Platform features” | strona składa `device_discovered` sama: `address` = `BluetoothDevice.id`, dane `fff6` z kodu parowania (`POST /api/ble-phone/advert`); gdy flaga jest włączona i ogłoszenie przyjdzie - prawdziwe dane |
| wybór urządzenia | filtr `fff6` może pominąć urządzenia, które nie mają `fff6` na liście UUID (przykład connectedhomeip dla ESP32 ma tylko dane usługi) | domyślnie `acceptAllDevices: true` + `optionalServices: [0xFFF6]` (bez tego `getPrimaryService` jest zabronione); przełącznik „tylko urządzenia z usługą Matter” do sprawdzenia, czy urządzenia IKEA mają `fff6` na liście |
| C1/C2/C3 | nie ma ich na liście blokad (ani w Chromium) | - |
| zapis z potwierdzeniem | `writeValueWithResponse` | kolejka: Chromium pozwala na jedną operację naraz na charakterystyce („GATT operation already in progress”) |
| wskazania C2 | `startNotifications()` na Androidzie zapisuje CCCD `0x0002`, gdy charakterystyka ma tylko INDICATE | - |
| MTU | brak API; Chrome na Androidzie sam prosi o MTU 517. Nowe `BluetoothRemoteGATTServer.maxWriteWithoutResponseSize` (= MTU - 3) jest w kodzie Chromium oznaczone jako stabilne, ale **Chrome 159 na Androidzie go nie ma** (sprawdzone 2026-12-17) | `mtu = maxWriteWithoutResponseSize + 3`, gdy właściwość jest, inaczej 23 (segment 20 B: wolniej, ale działa - parowanie 86 s) |
| rozłączenie | zdarzenie `gattserverdisconnected` | zdarzenie `disconnected` do kontrolera |

Dodatkowo:

- `requestDevice` wymaga bezpiecznego kontekstu (HTTPS albo `localhost`) i gestu użytkownika - strona wywołuje je jako pierwsze w obsłudze przycisku „Sparuj”, przed jakimkolwiek zapytaniem sieciowym.
- Okno wyboru Chrome samo prosi o brakujące uprawnienia Androida (Urządzenia w pobliżu, na starszych wersjach Lokalizacja).
- Ekran: Wake Lock (`navigator.wakeLock`, stabilne, tylko bezpieczny kontekst) trzyma ekran włączony; przejście do innej aplikacji może zerwać połączenie, a łącznik rozłącza kontroler po 15 s bez odpowiedzi telefonu (heartbeat WebSocket).
- iOS: Safari i Chrome na iOS (WebKit) nie mają Web Bluetooth. Przeglądarki typu Bluefy - niesprawdzone.
- **Certyfikat z ostrzeżeniem:** w kodzie Chromium bezpieczny kontekst zależy od schematu, a Web Bluetooth nie sprawdza stanu certyfikatu. **Sprawdzone 2026-12-17:** w Chrome 159 na Androidzie Web Bluetooth działa na stronie panelu po kliknięciu ostrzeżenia o certyfikacie urzędu bramki, bez instalowania urzędu (inne funkcje bywają przy błędzie certyfikatu zablokowane, np. rejestracja Service Workera - panel ich nie używa). Urząd bramki albo certyfikat publiczny ([Panel WWW, HTTPS](../instrukcja/panel.md#https)) usuwają samo ostrzeżenie.

## Łącznik

- [`ble_phone.py`](https://github.com/enclude/matter2supla-linux-device/blob/main/bridge/src/m2s_bridge/ble_phone.py): odczyt kodu parowania (QR base38, kod ręczny 11/21 cyfr z cyfrą kontrolną Verhoeffa) i 8 bajtów danych `fff6`; przekaźnik ramek.
- `GET /api/ble-phone/ws` (WebSocket): wymaga zalogowanej sesji, hasła panelu, nagłówka `Origin` zgodnego z adresem panelu (połączenie WebSocket to GET, więc strażnik CSRF go nie obejmuje) i trybu pośrednika w kontrolerze. Jedna sesja naraz (druga dostaje 409), najwyżej 15 minut, heartbeat 15 s.
- Ramki przechodzą bez zmian; od telefonu łącznik przyjmuje tylko obiekty JSON i ramki binarne `0x02`/`0x03` (≤ 64 KB) - inna ramka kończy sesję. Do dziennika trafiają tylko nazwy poleceń (`start_scan`, `connect`, ...), bez treści.
- `POST /api/ble-phone/advert {code}` zwraca dane `fff6` z kodu; stan sesji w `/api/state` (`ble_phone`).
- `ble_phone.lost` oznacza Bluetooth zerwany nie na polecenie kontrolera: zdarzenie `disconnected` bez wcześniejszego `disconnect` albo koniec sesji telefonu. Udane ponowne `connect` i nowe parowanie zerują pole. Panel używa go tylko w trakcie parowania.
- Thread dataset i Wi-Fi przekazuje urządzeniu kontroler, jak przy Bluetooth serwera - przez kanał PASE, którego przeglądarka nie odczyta.

## Strona (zakładka „Parowanie”)

Kolejność po „Sparuj” w trybie telefonu: `requestDevice` (gest) → Wake Lock → dane `fff6` z kodu → WebSocket do łącznika → `hello` → `POST /api/commission` → obsługa poleceń kontrolera → po zakończeniu parowania (stan `commission.running = false`) rozłączenie GATT i WebSocketu.

- Odpowiedzi na `start_scan`: sukces, potem `device_discovered` od razu i co 2 s do `stop_scan`.
- `connect`: tylko adres wybranego urządzenia (inny = `device_not_found`), uchwyt 1.
- `write_and_subscribe`: najpierw nasłuch `characteristicvaluechanged` na C2, potem zapis C1, potem `startNotifications()`, potem odpowiedź.
- Ramki `0x01`: kolejka zapisów C1 jeden po drugim; błąd zapisu = rozłączenie i zdarzenie `disconnected`.
- `gattserverdisconnected` bez polecenia `disconnect`: strona od razu pokazuje zerwanie i czeka na wynik kontrolera, niczego nie przerywa. Zerwanie po przekazaniu danych sieci bywa normalne. W `ControllerCommissioningFlow` z matter.js (sprawdzone w obrazie `matterjs-server`) utrata BLE przy `connectNetwork` prowadzi do kroku `Reconnect`, w którym kontroler do 5 minut szuka urządzenia już przez sieć (CASE). Strona nie wie, na którym etapie jest kontroler, więc komunikat obejmuje oba przypadki.
- Wiersz diagnostyki: bezpieczny kontekst, Web Bluetooth, `getAvailability()`, `watchAdvertisements`, `maxWriteWithoutResponseSize`, Wake Lock.

## Pomiary na sprzęcie (2026-12-17)

Telefon z Androidem, Chrome 159; panel po HTTPS z certyfikatem urzędu bramki, ostrzeżenie kliknięte, urząd **niezainstalowany**; kontroler `matterjs-server` w trybie pośrednika (`docker-compose.ble-proxy.yml`) na Raspberry Pi; radio Thread ESP32-C6 z `ot_rcp` po USB; urządzenie: czujnik ruchu IKEA MYGGSPRAY po resecie fabrycznym.

| Co | Wynik |
| --- | --- |
| Web Bluetooth na stronie z klikniętym ostrzeżeniem certyfikatu | działa (okno wyboru urządzeń, połączenie GATT) |
| `watchAdvertisements()` | niedostępne (bez flagi eksperymentalnej) - kontroler dostaje ogłoszenie złożone z kodu parowania |
| `maxWriteWithoutResponseSize` | niedostępne - strona zgłasza ATT MTU 23, segment BTP 20 B |
| ogłoszenie złożone z kodu (`POST /api/ble-phone/advert`) | kontroler je przyjął i połączył się z wybranym urządzeniem |
| PASE (uwierzytelnienie kodem) | ok. 8 s |
| całe parowanie | 86 s, za pierwszym razem; wolno przez segmenty 20 B |
| sieć Thread | czujnik dołączył do sieci Thread radia ESP32-C6 |
| sprawdzenie unieważnień w DCL | przekroczony czas; kontroler przyjął atestację bez niego (zachowanie kontrolera, niegroźne ostrzeżenie w dzienniku) |

Na tym samym sprzęcie sprawdzone też rozpoznanie urządzenia po odcisku DAC przy ponownym parowaniu (nowy numer węzła przejął dawny kanał SUPLA i nazwę, bez nowego kanału, stary węzeł usunięty z kontrolera) - [Parowanie](../pierwsze-kroki/parowanie.md#zamiana-urządzenia-i-ponowne-parowanie).

## Ryzyka i rzeczy niesprawdzone

- Zaufanie Chrome na Androidzie do urzędu dodanego przez użytkownika i jego ograniczeń nazw (do parowania niepotrzebne - wystarcza kliknięcie ostrzeżenia).
- Stabilność połączenia BLE telefon ↔ urządzenie przy innych urządzeniach niż MYGGSPRAY (na RPi 4 z gniazdkiem GRILLPLATS bywało niestabilne) i wybór urządzenia z listy bez filtra przy wielu urządzeniach w pobliżu.
- Czy urządzenia IKEA mają `fff6` na liście UUID (wtedy filtr zadziała) i jaką nazwę pokazują w oknie wyboru.
- Czy nowsze wersje Chrome dodadzą `maxWriteWithoutResponseSize`; strona użyje go sama (segment do 244 B, parowanie szybsze).
- Zachowanie przy wygaszeniu ekranu i przełączeniu aplikacji w trakcie parowania.
- Czy nieudane skanowanie przez pośrednika przerywa całe parowanie, czy tylko gałąź Bluetooth wykrywania (nieprześledzone w źródłach).
