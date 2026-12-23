# Jak działa bramka

Bramka to usługi w kontenerach Dockera na jednym hoście. Liczba usług zależy od wybranych radii. Ta strona opisuje, co która robi, kiedy kanał SUPLA jest offline, jak działa usuwanie kanałów oraz gdzie leżą pliki i jakie porty są otwarte. Format tematów MQTT między łącznikiem a `supla-device`: [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md).

## Usługi

| Usługa (`docker compose`) | Obraz | Rola |
| --- | --- | --- |
| `otbr` | `openthread/border-router` | border router Thread tylko w profilu `usb-thread`; rozmawia z donglem przez port szeregowy. Przy pudełku Thread router działa na płytce |
| `matter-server` | `ghcr.io/matter-js/matterjs-server:stable` | kontroler Matter z API WebSocket |
| `mqtt` | `eclipse-mosquitto:2` | broker dla lokalnych usług stosu |
| `bridge` | budowany z `bridge/` | łącznik Matter, Zigbee, Midea i DTSU ⇄ MQTT, generator konfiguracji SUPLA, panel WWW |
| `supla` | budowany z `supla-device/` | `supla-device` dla Linuksa - wirtualne urządzenie w SUPLA Cloud |
| `zigbee-serial`, `ziggurat` | obraz łącznika, `ghcr.io/zigpy/ziggurat-addon` | tylko z dodatkiem `docker-compose.zigbee-esp.yml`: port płytki ESP jako gniazdo TCP i stos radiowy Zigbee nad nim ([Zigbee](../instrukcja/zigbee.md)) |

Przepływ: urządzenie Matter ⇄ `matter-server` ⇄ `bridge` ⇄ MQTT ⇄ `supla` ⇄ SUPLA Cloud. Urządzenia Zigbee (dodatek) obsługuje sam `bridge`: radio ⇄ `bridge` ⇄ MQTT ⇄ `supla`.

Przy pudełku Zigbee `zigbee-ncp` sieć i koordynator działają na płytce, a `bridge` łączy się z nimi przez TLS (port 6639 pudełka) albo USB. Usługi `zigbee-serial` i `ziggurat` są potrzebne tylko w wariancie ESP `ot_rcp` po USB. Wybór: [Zigbee](../instrukcja/zigbee.md).

## Dostępność (offline)

Kanał SUPLA przechodzi w offline, gdy:

- węzeł Matter jest nieosiągalny albo `matter-server` nie działa → łącznik publikuje `{"state": -1}`;
- urządzenie Zigbee zasilane z sieci nie odpowiada na cztery pytania z rzędu (pierwsze po 180 s ciszy, następne co 90 s) → zwykle po ok. 7,5-8 min od odłączenia, urządzenie na baterii - po 6 h bez żadnej ramki ([Zigbee - Dostępność](../instrukcja/zigbee.md#dostępność)). Po powrocie łącznik najpierw odczytuje stan z urządzenia, potem przywraca kanał;
- łącznik został zatrzymany → przy zamykaniu publikuje `-1`;
- łącznik padł bez sprzątania → stan wygasa w `supla-device` po `state_expiration_sec` (łącznik w normalnej pracy ponawia publikację co `heartbeat_sec`).

Sprawdzone uruchomieniem `supla-device`: offline po `{"state": -1}` i po 120 s bez wiadomości. Na prawdziwym gniazdku: po krótkim odłączeniu kontroler uznaje węzeł za niedostępny dopiero po wygaśnięciu subskrypcji (ok. 1 min 44 s), więc kanał nie przechodzi w offline natychmiast. Po dłuższym odłączeniu gniazdka kanał przechodzi w SUPLA w offline po ok. 120 s (potwierdzone przez użytkownika 2026-11-26).

Restart `supla-device` nie wyłącza włączonego gniazdka (potwierdzone na GRILLPLATS).

Kanały czujników (`...Parsed`) zachowują się inaczej: przy braku danych pomiar jest niedostępny, ale sam kanał nie przechodzi w offline. Licznik energii (`MatterMeter`) przechodzi w offline przy nieważnych danych. Szczegóły dla każdego rodzaju: [Tematy MQTT](../dla-rozwijajacych/tematy-mqtt.md).

Z [DTSU](../instrukcja/dtsu.md) łącznik pobiera JSON co 5 s. Zmiana czasu próbki w danych źródłowych potwierdza świeżość odczytu. Po 15 s bez aktualnej próbki kanał jest offline. Użytkownik osobno zatwierdza dodanie kanału.

Łącznik odczytuje stan klimatyzatora Midea niezależnie od kontrolera Matter, co około 15 s. Gdy odczyt się nie uda, zgłasza niedostępność. Przy utracie połączenia z łącznikiem stan termostatu i termometru wygasa po 45 s. Brak samego pomiaru temperatury w pokoju wpływa tylko na termometr.

## Automatyczne kanały

Gdy kontroler zgłosi nowy węzeł, łącznik rozpoznaje jego funkcje i przy `auto_add: true` od razu dopisuje kanały na końcu listy. Po dopisaniu zapisuje `config/devices.yaml` i generuje `config/supla/supla-device.yaml`; kontener `supla` wykrywa zmianę pliku (sprawdza co 2 s) i restartuje `supla-device`. Jakie funkcje dostają jaki kanał: [Obsługiwane urządzenia](urzadzenia.md#jak-łącznik-dobiera-kanał).

W przypadku [Midea](../instrukcja/midea.md) nawet przy `auto_add: true` trzeba osobno potwierdzić dodanie kanałów. Samo połączenie klimatyzatora pozwala sterować nim z panelu.

## Trwałość kanałów SUPLA

Serwer SUPLA rozpoznaje kanał po numerze. **Pod numerem nie wolno zmienić typu kanału** - zmiana typu kończy się błędem „Channel conflict” (bramka offline w SUPLA). Nowe urządzenie dostaje zawsze kolejny numer `supla_channel`: najwyższy użyty + 1, także po numerach usuniętych (najwyżej 127). Przerwy w numeracji są dozwolone.

Zabezpieczenia:

- łącznik zapisuje `config/supla/channels.lock.json` i odmawia wygenerowania konfiguracji, w której kanał zmienił typ, zniknął bez usunięcia albo użyto numeru usuniętego kanału;
- urządzenie wyparowane z Matter zostaje jako kanał offline - nie usuwaj go z `devices.yaml`; kanał usuwa się w SUPLA Cloud albo w panelu ([Usuwanie kanałów](#usuwanie-kanałów));
- kanał bez źródła oznacza `detached: true` w `devices.yaml`: wpis bez węzła, z tym samym typem i numerem kanału, zawsze offline. Tak zostaje usunięty kanał wirtualny i kanał odłączonego urządzenia ([Zamiana i odłączanie urządzeń](../instrukcja/kanaly.md#zamiana-i-odłączanie-urządzeń));
- typy nieobsługiwane nie dostają kanału „na zapas”, żeby nie zająć numeru niewłaściwym typem.

## Usuwanie kanałów

Obsługa w panelu: [Usuwanie kanału](../instrukcja/kanaly.md#usuwanie-kanału). Mechanizm (sprawdzony w źródłach `supla-core`, `supla-cloud` i `supla-device`):

1. Rozszerzenie `supla-device/extensions/m2s_device` zgłasza przy rejestracji flagi urządzenia `ALWAYS_ALLOW_CHANNEL_DELETION` (0x1000) i `BLOCK_ADDING_CHANNELS_AFTER_DELETION` (0x2000). Pierwsza pozwala w SUPLA Cloud usunąć każdy kanał bramki (Cloud pokazuje wtedy przycisk „Usuń”). Druga sprawia, że po usunięciu kanału serwer nie dopisze go z powrotem przy następnej rejestracji jako nowego kanału bez historii, tylko odrzuci rejestrację - do pierwszej udanej. Serwer zapisuje flagi przy udanej rejestracji i dopisuje je do zapamiętanych (OR) - **raz przyjętych flag nie da się cofnąć**. Wysyłanie flag ustawia `M2S_CHANNEL_DELETION` w `.env`: `on` albo `off` (w pliku `supla-device.yaml`: `m2s: {channel_deletion: …}`). Bez tej zmiennej nowe instalacje wysyłają flagi, a instalacje założone w wersji 0.5.x lub starszej i przeniesione z bramki ESP - nie: ich urządzenie jest już w SUPLA zarejestrowane bez flag, a flag nie da się potem cofnąć. Łącznik rozpoznaje je po blokadzie kanałów w starym formacie (bez pola `version`) i zapisuje wybór w blokadzie (`channel_deletion: false`). Włączenie w takiej instalacji: `M2S_CHANNEL_DELETION=on` w `.env` i `docker compose up -d bridge`. Kanał usuwa się też bez flag: z panelu („Usuń z SUPLA…”), a potem w Cloud kanał oznaczony jako „Konflikt” (punkt 5).
2. Po usunięciu kanału w Cloud serwer rozłącza bramkę. Przy ponownej rejestracji odpowiada „Channel conflict” z raportem: jeden bajt na numer kanału (kanał istnieje na serwerze, inny typ). Rozszerzenie zapisuje fakty z raportu w `config/supla/conflict-report.json`, a po każdej udanej rejestracji numery wysłanych kanałów w `config/supla/supla-status.json`. Samo niczego nie usuwa.
3. Łącznik (`supla_status.py`) co 3 s czyta oba pliki. Kanał, którego brakuje na serwerze, a który serwer przyjął wcześniej (lista `registered` w blokadzie), uznaje za usunięty w Cloud: wycofuje jego numer, odłącza urządzenie od kanału i zapisuje nową konfigurację. `supla-device` restartuje się z nią i rejestruje bez konfliktu. Raport starszy niż bieżąca konfiguracja albo dla innego zestawu kanałów jest pomijany; kanał na serwerze, którego bramka nie zna, i kanał innego typu dają tylko wskazówkę w panelu.
4. Po usunięciu kanału serwer nie przyjmuje nowych kanałów do pierwszej udanej rejestracji, więc kanały jeszcze nieprzyjęte łącznik do tego czasu pomija w `supla-device.yaml` (`hold_new` w blokadzie), a po udanej rejestracji dopisuje je.
5. Usunięcie z panelu działa odwrotnie: łącznik od razu wycofuje numer, a serwer odrzuca rejestrację z kanałem „brakującym na urządzeniu” i oznacza go w Cloud jako „Konflikt” (taki kanał da się usunąć nawet bez flag). Po usunięciu go w Cloud rejestracja przechodzi.

Odrzucona rejestracja nie restartuje `supla-device`: ponawia on ją sam co 1, 5, 15, a potem co 60 s.

Format blokady (`channels.lock.json`, wersja 2): `channels` - aktywne kanały (ten sam kształt co w starszym formacie, który wczytuje się bez zmian), `retired` - numery usunięte (kiedy, w Cloud czy w panelu), `registered` - numery przyjęte przez serwer, `new` - numery jeszcze nieprzyjęte, `hold_new`, `awaiting_cloud` - usunięte w panelu, czekające na usunięcie w Cloud, `channel_deletion` - domyślne wysyłanie flag, gdy `.env` go nie ustala (`false` dla instalacji sprzed flag). Kanały ze starszego formatu mają nieznany stan rejestracji, dopóki bramka raz nie zarejestruje się po aktualizacji - do tego czasu łącznik niczego nie wycofuje sam.

Od 0.7.0 [podurządzenie SUPLA](../instrukcja/kanaly.md#podurządzenia-supla) łączy kanały nowego urządzenia fizycznego. Cloud zapisuje `SubDeviceId` przy tworzeniu kanału. Kanały zastane i kolejne funkcje tych urządzeń pozostają samodzielne. Blokada przechowuje opis w `subdevices` i przypisanie `subdevice_id` przy numerze kanału. Jeśli plik YAML zawiera podurządzenia, a brakuje blokady, przywróć pasującą kopię.

Cloud usuwa wszystkie kanały podurządzenia razem. Panel wymaga potwierdzenia aktualnej listy numerów. Poza nimi musi zostać przynajmniej jeden zarejestrowany kanał, żeby bramka mogła ponownie się zarejestrować bez dodawania nowych numerów.

Reset blokady - **wyłącznie po świadomym usunięciu całego urządzenia z SUPLA Cloud**:

```bash
docker compose run --rm bridge gen-supla-config --force --server '' --mail '<e-mail-konta>'
```

Polecenie `gen-supla-config` bierze e-mail i serwer z opcji albo ze zmiennych `SUPLA_MAIL` i `SUPLA_SERVER`. Pomija konto zapisane w panelu. W przykładzie `--server ''` włącza automatyczny wybór serwera dla SUPLA Cloud. Dla prywatnej instancji wpisz nazwę serwera w cudzysłowie. Procedura resetu nie była wykonywana na sprzęcie.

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
| `config/supla/account.json` | e-mail konta SUPLA i opcjonalna nazwa serwera (z panelu) | nie |
| `config/supla/supla-device.yaml` | wygenerowana konfiguracja `supla-device` - nie edytuj ręcznie | nie |
| `config/supla/channels.lock.json` | blokada kanałów: aktywne, usunięte i przyjęte przez serwer numery | nie |
| `config/supla/supla-status.json`, `conflict-report.json` | stan rejestracji i raport konfliktu kanałów od `supla-device` | nie |
| `config/radios.json` | przejęte pudełka, przypięte certyfikaty i tokeny dostępu | nie |
| `config/midea.json` | ustawienie integracji, adresy i dane dostępu LAN klimatyzatorów | nie |
| `config/wifi.json` | sieć Wi-Fi przekazywana urządzeniom Matter przy parowaniu | nie |
| `config/pairing-codes.json` | zapisane kody parowania Matter, jeśli włączono ich zapamiętywanie | nie |
| `config/virtual-state.json` | stan kanałów wirtualnych | nie |
| `config/fingerprints.json` | odciski certyfikatów urządzeń (rozpoznanie po ponownym parowaniu) | nie |
| `config/paired.json` | [daty sparowania](../instrukcja/panel.md#data-sparowania) urządzeń Zigbee | nie |
| `mosquitto/mosquitto.conf` | konfiguracja brokera (katalog roota, poza `config/`, który może zmieniać łącznik) | tak |
| `data/otbr` | sieć Thread przy donglu USB; przy pudełku sieć jest na płytce i w kopii bramki | nie |
| `data/matter` | tożsamość kontrolera Matter i parowania | nie |
| `data/supla` | GUID / AUTHKEY urządzenia SUPLA | nie |
| `data/bridge` | historia liczników energii `energy.db` ([Wykresy energii](../instrukcja/energia.md)) | nie |
| `data/zigbee` | sieć Zigbee: baza `zigbee.db` i kopia `coordinator_backup.json`, z kluczem sieci ([Zigbee](../instrukcja/zigbee.md)), oraz [maksymalna jasność świateł](../instrukcja/kanaly.md#maksymalna-jasność-światła-zigbee) w `level-limits.json` | nie |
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

Opcjonalna integracja Midea wysyła zapytania do urządzeń w sieci lokalnej przez UDP na porty `6445` i `20086` oraz łączy się z klimatyzatorem przez TCP na porcie `6444`. Nie wymaga przekierowania portów na routerze.

Żadnego z nich nie wystawiaj do Internetu. Dostęp zdalny do usług lokalnych: tunel SSH, np. `ssh -L 5580:127.0.0.1:5580 <użytkownik>@<adres-rpi>`.
