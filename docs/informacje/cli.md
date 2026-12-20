# Polecenia CLI łącznika

Program `m2s-bridge` jest punktem wejścia kontenera `bridge`. Polecenia pomocnicze uruchamia się w osobnym, jednorazowym kontenerze:

```bash
docker compose run --rm bridge <polecenie> [opcje]
```

Bez polecenia (tak działa usługa `bridge`) wykonywane jest `run`.

## Polecenia

| Polecenie | Działanie |
| --- | --- |
| `run` | uruchamia łącznik i panel WWW (domyślne) |
| `nodes` | wypisuje wersję kontrolera, czy ustawiony jest dataset Thread i Bluetooth, oraz sparowane węzły (node_id, dostępność, VID/PID, nazwa, endpointy OnOff) |
| `commission [kod] [--network-only]` | paruje urządzenie kodem `MT:…` albo numerycznym; bez argumentu pyta o kod (nie trafia do historii powłoki); `--network-only` - bez Bluetootha, dla urządzenia będącego już w sieci |
| `set-thread-dataset [hex]` | przekazuje kontrolerowi dataset Thread; bez argumentu pyta o wartość |
| `set-wifi-credentials [ssid] [--remove]` | zapisuje sieć Wi-Fi dla urządzeń Matter na Wi-Fi w łączniku (`wifi.json` obok `devices.yaml`, uprawnienia 0600) i przekazuje ją kontrolerowi; hasło **zawsze z pytania** (nie trafia do historii powłoki ani na listę procesów); bez `ssid` pyta też o nazwę; `--remove` usuwa sieć z łącznika i kontrolera |
| `diagnostics <node_id> [--full]` | wypisuje zrzut diagnostyczny węzła (JSON); `--full` - bez usuwania numeru seryjnego i danych sieci |
| `gen-supla-config [--output plik] [--server adres] [--mail e-mail] [--force]` | generuje `supla-device.yaml` z `devices.yaml`; `--force` pomija kontrolę trwałości kanałów (tylko po usunięciu całego urządzenia z SUPLA Cloud; pojedyncze kanały usuwa się w Cloud albo w panelu) |
| `factory-channels` | stan początkowy z zachowaną tożsamością SUPLA: wszystkie kanały w `devices.yaml` stają się wolne (bez urządzeń, te same numery i typy, nazwy zostają, grupy puste); używa go `host/factory-reset.sh` ([Stan początkowy](../instrukcja/kopia-zapasowa.md#stan-początkowy)) |
| `energy-backup <plik>` | zapisuje spójną kopię historii energii (`energy.db` z katalogu `M2S_DATA_DIR`) do podanego pliku, także gdy łącznik działa; używa go `host/backup.sh` |
| `zigbee-backup <plik>` | to samo dla bazy sieci Zigbee (`zigbee.db` z katalogu `M2S_ZIGBEE_DATA`); używa go `host/backup.sh` |
| `radio-dataset [--set [--if-empty]]` | dataset sieci Thread pudełka radiowego, które jest radiem Thread bramki ([Pudełko radiowe](../pierwsze-kroki/pudelko-radiowe.md)): bez opcji wypisuje go (używa go `host/backup.sh`); z `--set` czyta dataset ze standardowego wejścia, wysyła do pudełka, czeka, aż dołączy do sieci (do 2 minut), i przekazuje go kontrolerowi (używa go `host/use-radio-box.sh --push-dataset`). Przy imporcie z ESP `--set --if-empty` odmawia zastąpienia innej sieci. Kod 1 przy błędzie |
| `radio-status` | stan pudełka będącego radiem Thread (rola, sieć, prefiks OMR) i ocena trasy serwera do sieci Thread z poprawką; kod 0 - pudełko w sieci i trasa jest, 1 - pudełko nie odpowiada, 2 - brak trasy albo pudełko poza siecią, 3 - żadne pudełko nie jest radiem Thread; używa go `host/use-radio-box.sh` |
| `import-esp <plik> [--dry-run] [--output-root katalog] [--replace] [--with-wifi]` | sprawdza kopię bramki ESP (`.m2s`) i zapisuje z niej pliki instalacji Linux: kanały, tożsamość SUPLA, kontroler Matter, sieć Thread, piloty, reguły, powiadomienia ([Przeniesienie z bramki ESP](../instrukcja/import-z-esp.md)); wszystko albo nic, sekrety tylko w plikach docelowych; `--output-root` - katalog z `config/` i `data/` (domyślnie `M2S_IMPORT_ROOT` albo bieżący), `--replace` - zastąp istniejące pliki. Odmawia, gdy `data/matter` zawiera dane kontrolera. Kod 3 - import niemożliwy (powody na wyjściu). Uruchamia go `host/import-esp.sh` |
| `serial-tcp [--device /dev/zigbee-rcp] [--baudrate 460800] [--listen 127.0.0.1:6638] [--no-reset]` | udostępnia port szeregowy radia jako gniazdo TCP dla serwera Ziggurat: otwiera port bez zmiany linii DTR/RTS (płytki z CH340/CH343 nie restartują się), raz resetuje radio impulsem RTS (EN), obsługuje jednego klienta naraz; tak działa usługa `zigbee-serial` z dodatku `docker-compose.zigbee-esp.yml` |

Przykłady:

```bash
docker compose run --rm bridge nodes
docker compose run --rm bridge commission
docker compose run --rm bridge commission --network-only
docker compose run --rm bridge set-thread-dataset "$(docker exec otbr ot-ctl dataset active -x | head -1)"
docker compose run --rm bridge set-wifi-credentials NazwaSieci
docker compose run --rm bridge diagnostics <node_id> > node.json
docker compose exec -T bridge m2s-bridge radio-status
```

Uwagi:

- `commission` czeka na wynik do 5 minut. Nie ma pola nazwy - nazwę kanałów nadaje się w panelu ([Parowanie](../pierwsze-kroki/parowanie.md#pole-nazwa)).
- `set-wifi-credentials` robi to samo co formularz sieci Wi-Fi w panelu; działający łącznik zauważa zmianę pliku sam (panel pokaże nową sieć przy najbliższym odświeżeniu).
- `gen-supla-config` w normalnej pracy nie jest potrzebne - łącznik generuje konfigurację sam. Opcji `--force` używa się **wyłącznie** po świadomym usunięciu urządzenia z SUPLA Cloud ([Jak działa bramka](jak-to-dziala.md#trwałość-kanałów-supla)).
- Pełnego zrzutu (`--full`) nie publikuj.

## Opcje globalne

Podaje się je przed nazwą polecenia.

| Opcja | Zmienna | Domyślnie |
| --- | --- | --- |
| `--config` | `M2S_CONFIG` | `/config/devices.yaml` |
| `--matter-url` | `M2S_MATTER_URL` | z pliku konfiguracyjnego (`ws://127.0.0.1:5580/ws`) |
| `--log-level` | `M2S_LOG_LEVEL` | `INFO` |
| `--version` | - | wypisuje wersję i commit wbudowane w obraz (`M2S_BUILD_VERSION`, `M2S_BUILD_REVISION`) i kończy |

## Pozostałe zmienne środowiskowe

| Zmienna | Znaczenie |
| --- | --- |
| `SUPLA_MAIL` | Początkowy e-mail konta SUPLA. Konto zapisane w panelu ma pierwszeństwo. |
| `SUPLA_SERVER` | Opcjonalny adres serwera. Pusta wartość z podanym e-mailem uruchamia automatyczny wybór serwera SUPLA Cloud. Dla prywatnej instancji podaj jej nazwę. |
| `M2S_WEB_PASSWORD` | hasło panelu WWW |
| `M2S_SUPLA_OUTPUT` | ścieżka wygenerowanej konfiguracji, domyślnie `/config/supla/supla-device.yaml` |
| `M2S_BACKUP_DIR` | katalog kopii udostępnianych w panelu, domyślnie `/backups` |
| `M2S_DATA_DIR` | katalog historii energii `energy.db`, domyślnie `/data` (na hoście `data/bridge`) |
| `M2S_OTBR_REST` | adres REST border routera dla mapy sieci i przeniesienia sieci na pudełko radiowe, domyślnie `http://127.0.0.1:8081`; pusta wartość wyłącza zapytania |
| `M2S_INFRA_IF` | interfejs LAN serwera do oceny trasy do sieci Thread za pudełkiem radiowym; `docker-compose.yml` przekazuje tu `INFRA_IF` z `.env` |
| `M2S_RADIOS_MDNS` | `0` wyłącza wykrywanie pudełek radiowych przez mDNS (przejęte pudełka są nadal obsługiwane pod ostatnim adresem) |
| `M2S_ZIGBEE_RADIO`, `M2S_ZIGBEE_PATH`, `M2S_ZIGBEE_BAUDRATE`, `M2S_ZIGBEE_FLOW_CONTROL`, `M2S_ZIGBEE_DATA`, `M2S_ZIGBEE_CHANNEL`, `M2S_ZIGBEE_MAINS_TIMEOUT`, `M2S_ZIGBEE_BATTERY_TIMEOUT` | Zigbee: radio (`znp`, `ezsp`, `ziggurat`; puste = wyłączone), port albo adres, prędkość, sterowanie przepływem, katalog bazy (domyślnie `/zigbee`), domyślny kanał nowej sieci, czasy do stanu „niedostępne”; ustawia je dodatek compose ([Zigbee](../instrukcja/zigbee.md#ustawienia)). Błędne ustawienie wyłącza tylko Zigbee |
| `TZ` | strefa czasowa granic godzin i dni na wykresach energii; `docker-compose.yml` bierze ją z `.env` (domyślnie `Europe/Warsaw`) |

`docker-compose.yml` przekazuje do kontenera z pliku `.env` tylko `SUPLA_SERVER`, `SUPLA_MAIL`, `M2S_WEB_PASSWORD`, `TZ` i `INFRA_IF` (jako `M2S_INFRA_IF`); pozostałe mają wartości domyślne dopasowane do wolumenów kontenera i zwykle nie trzeba ich zmieniać.

## Kody wyjścia

`0` - powodzenie; `1` - błąd połączenia z kontrolerem lub błąd Matter; `2` - błąd konfiguracji (w tym konflikt kanałów) albo błędne dane sieci Wi-Fi; `3` - `import-esp`: kopii nie da się zaimportować (nic nie zapisano).
