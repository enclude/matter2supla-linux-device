# Jak działa bramka

Bramka to pięć usług w kontenerach Dockera na jednym hoście. Ta strona opisuje, co która robi, kiedy kanał SUPLA jest offline, dlaczego kanałów nie da się usuwać oraz gdzie leżą pliki i jakie porty są otwarte. Format tematów MQTT między łącznikiem a `supla-device`: [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md).

## Usługi

| Usługa (`docker compose`) | Obraz | Rola |
| --- | --- | --- |
| `otbr` | `openthread/border-router` | border router Thread; rozmawia z donglem przez port szeregowy |
| `matter-server` | `ghcr.io/matter-js/matterjs-server:stable` | kontroler Matter z API WebSocket |
| `mqtt` | `eclipse-mosquitto:2` | broker dla lokalnych usług stosu |
| `bridge` | budowany z `bridge/` | łącznik Matter ⇄ MQTT, generator konfiguracji SUPLA, panel WWW |
| `supla` | budowany z `supla-device/` | `supla-device` dla Linuksa - wirtualne urządzenie w SUPLA Cloud |
| `zigbee-serial`, `ziggurat` | obraz łącznika, `ghcr.io/zigpy/ziggurat-addon` | tylko z dodatkiem `docker-compose.zigbee-esp.yml`: port płytki ESP jako gniazdo TCP i stos radiowy Zigbee nad nim ([Zigbee](../instrukcja/zigbee.md)) |

Przepływ: urządzenie Matter ⇄ `matter-server` ⇄ `bridge` ⇄ MQTT ⇄ `supla` ⇄ SUPLA Cloud. Urządzenia Zigbee (dodatek) obsługuje sam `bridge`: radio ⇄ `bridge` ⇄ MQTT ⇄ `supla`.

## Dostępność (offline)

Kanał SUPLA przechodzi w offline, gdy:

- węzeł Matter jest nieosiągalny albo `matter-server` nie działa → łącznik publikuje `{"state": -1}`;
- łącznik został zatrzymany → przy zamykaniu publikuje `-1`;
- łącznik padł bez sprzątania → stan wygasa w `supla-device` po `state_expiration_sec` (łącznik w normalnej pracy ponawia publikację co `heartbeat_sec`).

Sprawdzone uruchomieniem `supla-device`: offline po `{"state": -1}` i po 120 s bez wiadomości. Na prawdziwym gniazdku: po krótkim odłączeniu kontroler uznaje węzeł za niedostępny dopiero po wygaśnięciu subskrypcji (ok. 1 min 44 s), więc kanał nie przechodzi w offline natychmiast. Po dłuższym odłączeniu gniazdka kanał przechodzi w SUPLA w offline po ok. 120 s (potwierdzone przez użytkownika 2026-11-26).

Restart `supla-device` nie wyłącza włączonego gniazdka (potwierdzone na GRILLPLATS).

Kanały czujników (`...Parsed`) zachowują się inaczej: przy braku danych pomiar jest niedostępny, ale sam kanał nie przechodzi w offline. Licznik energii (`MatterMeter`) przechodzi w offline przy nieważnych danych. Szczegóły dla każdego rodzaju: [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md).

## Automatyczne kanały

Gdy kontroler zgłosi nowy węzeł, łącznik rozpoznaje jego funkcje i przy `auto_add: true` od razu dopisuje kanały na końcu listy. Po dopisaniu zapisuje `config/devices.yaml` i generuje `config/supla/supla-device.yaml`; kontener `supla` wykrywa zmianę pliku (sprawdza co 2 s) i restartuje `supla-device`. Jakie funkcje dostają jaki kanał: [Obsługiwane urządzenia](urzadzenia.md#jak-łącznik-dobiera-kanał).

## Trwałość kanałów SUPLA

Kolejność i typ kanałów w SUPLA są trwałe. **Wolno tylko dopisywać urządzenia z kolejnym `supla_channel`** (numery od 0, bez przerw, najwyżej 127). Usunięcie kanału lub zmiana typu kończy się w SUPLA błędem „Channel conflict” i koniecznością usunięcia urządzenia z SUPLA Cloud **razem z historią**.

Zabezpieczenia:

- łącznik zapisuje `config/supla/channels.lock.json` i odmawia wygenerowania konfiguracji, w której kanał zniknął albo zmienił typ;
- urządzenie wyparowane z Matter zostaje jako kanał offline - nie usuwaj go z `devices.yaml`;
- kanał bez źródła oznacza `detached: true` w `devices.yaml`: wpis bez węzła, z tym samym typem i numerem kanału, zawsze offline. Tak zostaje usunięty kanał wirtualny i kanał odłączonego urządzenia ([Zamiana i odłączanie urządzeń](../instrukcja/kanaly.md#zamiana-i-odłączanie-urządzeń));
- typy nieobsługiwane nie dostają kanału „na zapas”, żeby nie zająć numeru niewłaściwym typem.

Reset - **wyłącznie po świadomym usunięciu urządzenia z SUPLA Cloud**:

```bash
docker compose run --rm bridge gen-supla-config --force --server svrXX.supla.org --mail <e-mail-konta>
```

(`gen-supla-config` bierze serwer i e-mail z opcji albo ze zmiennych `SUPLA_SERVER` / `SUPLA_MAIL`; nie czyta konta zapisanego w panelu.) Procedura resetu nie była wykonywana na sprzęcie.

## Plik `config/devices.yaml`

Wzór: `devices.example.yaml` w katalogu projektu. Jeśli pliku nie ma, łącznik startuje z ustawieniami domyślnymi i tworzy go przy pierwszym dopisaniu urządzenia.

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
| `update_check` | `true` | raz na dobę pytanie do API GitHuba o najnowsze wydanie (tylko informacja w panelu, [Aktualizacje](../instrukcja/aktualizacje.md)) |
| `web.enabled`, `web.host`, `web.port` | `true`, `127.0.0.1`, `8099` | panel WWW ([Panel WWW](../instrukcja/panel.md#dostęp)) |
| `devices` | `[]` | lista urządzeń; wypełnia ją łącznik |

Wpis na liście `devices`: `name` (litery, cyfry, `_`, `-`), opcjonalny `caption`, `node_id`, `endpoint`, `type`, `supla_channel`. Kanał wirtualny (`virtual_switch`, `virtual_dimmer`, `virtual_cct`, `virtual_rgb`) i kanał bez źródła (`detached: true`) nie mają `node_id` ani `endpoint`; kanał odłączonego urządzenia ma zamiast nich `former_node_id` i `former_endpoint` (węzeł, który go obsługiwał - nie jest celem poleceń). Kanał światła i grupa świateł mogą mieć `transition` - czas przejścia poleceń jasności i barwy w dziesiątych częściach sekundy (0-600; brak = 3, czyli 0,3 s; [Ustawienia w urządzeniu](../instrukcja/kanaly.md#ustawienia-w-urządzeniu)). Ręcznie wolno tylko dopisywać na końcu. Plik jest nadpisywany przez łącznik - komentarze dodane ręcznie nie przetrwają.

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
| `mosquitto/mosquitto.conf` | konfiguracja brokera (katalog roota, poza `config/`, który może zmieniać łącznik) | tak |
| `data/otbr` | sieć Thread | nie |
| `data/matter` | tożsamość kontrolera Matter i parowania | nie |
| `data/supla` | GUID / AUTHKEY urządzenia SUPLA | nie |
| `data/bridge` | historia liczników energii `energy.db` ([Wykresy energii](../instrukcja/energia.md)) | nie |
| `data/zigbee` | sieć Zigbee: baza `zigbee.db` i kopia `coordinator_backup.json`, z kluczem sieci ([Zigbee](../instrukcja/zigbee.md)) | nie |
| `backups/` | kopie zapasowe | nie |

## Porty

Wszystkie usługi pracują w sieci hosta i domyślnie nasłuchują **tylko na `127.0.0.1`**:

| Port | Usługa |
| --- | --- |
| 5580 | WebSocket i dashboard `matter-server` |
| 1883 | Mosquitto (bez uwierzytelniania) |
| 8081, 8080 | REST i WWW border routera (z REST korzysta mapa sieci w panelu) |
| 8099 | panel łącznika (z LAN dopiero po ustawieniu `web.host` i hasła) |
| 6638, 9999 | tylko z dodatkiem Zigbee ESP: port płytki jako TCP (`zigbee-serial`) i WebSocket serwera Ziggurat |

Żadnego z nich nie wystawiaj do Internetu. Dostęp zdalny do usług lokalnych: tunel SSH, np. `ssh -L 5580:127.0.0.1:5580 <użytkownik>@<adres-rpi>`.
