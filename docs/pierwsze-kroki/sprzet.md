# Wybierz sprzęt

Bramka składa się z **komputera z Linuksem** (dalej: host) i radia dla wybranej sieci. Dla Matter over Thread może to być [pudełko Thread w Wi-Fi](pudelko-radiowe.md) albo dongle USB z `ot_rcp`. Dla Zigbee używa się osobnego koordynatora: [pudełka Zigbee z koordynatorem](../instrukcja/zigbee.md#pudełko-zigbee-z-koordynatorem) albo wspieranego radia USB. Urządzenia Matter over Wi-Fi nie wymagają radia Thread.

Na hoście w kontenerach Dockera działają kontroler Matter, broker MQTT, `supla-device` i łącznik z panelem WWW. Border router `otbr` na hoście jest potrzebny tylko dla dongla Thread USB. Przy pudełku Thread router graniczny działa na płytce.

```mermaid
flowchart LR
  D["Matter over Thread"] -- "802.15.4" --> R["Pudełko Thread<br/>ESP32-C6 / C5"]
  Z["Urządzenia Zigbee"] -- "802.15.4" --> N["Pudełko Zigbee<br/>zigbee-ncp"]
  W["Matter over Wi-Fi"] -- "sieć lokalna" --> H
  R -- "Wi-Fi" --> H["Host z Linuksem<br/>kontroler Matter, MQTT,<br/>łącznik + panel WWW,<br/>supla-device"]
  N -- "Wi-Fi / TLS" --> H
  H -- "LAN" --> SUPLA["SUPLA Cloud"]
```

## Który firmware wybrać

**Masz ESP32-C6?** Możesz go użyć do Matter przez Thread albo do Zigbee. Jeśli potrzebujesz obu sieci, użyj dwóch płytek, na przykład dwóch C6. Urządzeniami Matter przez Wi-Fi steruje bezpośrednio kontroler na Linuksie.

[Kreator WWW](instalacja-www.md#2-radia) dobierze obraz na podstawie wybranej sieci i sposobu połączenia. Poniżej znajdziesz pliki z [najnowszego wydania](https://github.com/enclude/matter2supla-linux-device/releases/latest) dla standardowych płytek z co najmniej 4 MB pamięci flash i mostkiem USB-UART na UART0.

!!! warning "Sprawdź wariant przed wgraniem"
    **Pierwsze wgranie kasuje pamięć płytki.** Do aktualizacji wybierz nowszy plik `-ota.bin` dla tego samego układu, roli i wariantu. Wersję sprawdzisz w zakładce **Radia**.

    W nagłówkach obrazów z [wydania 0.12.0](https://github.com/enclude/matter2supla-linux-device/releases/tag/v0.12.0) podano obsługiwane rewizje układu **1.0-1.99 dla ESP32-C5** i **0.0-0.99 dla ESP32-C6**. Rewizja układu i numer wersji firmware to dwie różne informacje.

    [XIAO z przełącznikiem anteny](pudelko-radiowe.md#antena-xiao-esp32-c6) i [warianty z kluczami Zigbee2MQTT](../instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) wymagają osobnych plików spoza tabeli.

| Płytka i sieć | Pierwsze wgranie (USB) | Tylko OTA |
| --- | --- | --- |
| **C5** - Matter przez Thread | [Thread C5](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-thread-br-esp32c5.bin) | [Thread C5 OTA](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-thread-br-esp32c5-ota.bin) |
| **C5** - Zigbee | [Zigbee C5](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-zigbee-ncp-esp32c5.bin) | [Zigbee C5 OTA](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-zigbee-ncp-esp32c5-ota.bin) |
| **C6** - Matter przez Thread | [Thread C6](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-thread-br-esp32c6.bin) | [Thread C6 OTA](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-thread-br-esp32c6-ota.bin) |
| **C6** - Zigbee | [Zigbee C6](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-zigbee-ncp-esp32c6.bin) | [Zigbee C6 OTA](https://github.com/enclude/matter2supla-linux-device/releases/latest/download/m2s-zigbee-ncp-esp32c6-ota.bin) |

Jeśli radio **Thread zostaje podłączone do hosta przez USB**, wybierz [`ot_rcp` w wariancie UART lub USB](radio.md). Wtedy router graniczny działa na Linuksie. Dla pudełka Thread przez Wi-Fi służy `thread-br`. Koordynator Zigbee z `zigbee-ncp` może pracować przez Wi-Fi albo USB.

## Zestawy

| Host | Radia | Stan sprawdzenia |
| --- | --- | --- |
| Raspberry Pi 4B, Raspberry Pi OS (Debian 13, arm64), wbudowany Bluetooth, dysk SSD przez USB 3 | ESP32-C5 N16R8 z mostkiem USB-UART CH340, `ot_rcp` w wariancie UART | zestaw podstawowy: instalacja, parowanie przez Bluetooth, sterowanie z SUPLA, restart hosta i tworzenie kopii zapasowych sprawdzone na sprzęcie |
| ten sam Raspberry Pi 4B | pudełko Thread ESP32-C6 w Wi-Fi oraz osobne pudełko Zigbee ESP32-C5 (`zigbee-ncp`) | sprawdzone na sprzęcie 2026-12-17-19: Thread, przeniesienie sieci i OTA; Zigbee: żarówka i pilot E1743. Wielodniowa praca Zigbee i świeże dołączanie przez router pozostają niesprawdzone |
| ten sam Raspberry Pi 4B | ESP32-C6 z `ot_rcp` w wariancie UART ze [strony wgrywania](https://matter2supla.zjawa.tech) | sprawdzone 2026-12-16: border router pracuje z tym radiem jako `leader` na odtworzonym datasecie sieci Thread |
| maszyna wirtualna z Ubuntu 26.04 na Proxmox VE | ESP32-C5 przez USB passthrough | stos działał, parowanie nie (adapter Bluetooth hosta nie odbierał pakietów); wariant porzucony, opis: [Maszyna wirtualna na Proxmox](proxmox-vm.md) |
| inny komputer z Linuksem (amd64 albo arm64) | jak wyżej | powinien działać (obrazy są budowane dla obu architektur), niesprawdzone |

## Host

- **System 64-bitowy.** Obrazy kontenerów są dla amd64 i arm64; na Raspberry Pi potrzebny jest Raspberry Pi OS 64-bit albo Ubuntu Server arm64.
- **Prawdziwy Linux w sieci LAN**, najlepiej podłączony kablem. Wszystkie usługi pracują w sieci hosta, bo Matter wymaga IPv6, multicastu i mDNS. IPv6 na łączu musi działać (nie może być wyłączone w systemie); router IPv6 w LAN nie jest potrzebny.
- **Nie WSL2 i nie kontener z NAT-em**: NAT psuje mDNS i IPv6.
- **Bluetooth do parowania Matter:** adapter hosta albo telefon z Androidem i Chrome ([parowanie telefonem](parowanie.md#bluetooth-telefonu-zamiast-serwera), sprawdzone na sprzęcie 2026-12-17). Wbudowany Bluetooth Raspberry Pi 4B działa; przy pierwszym uruchomieniu był zablokowany programowo ([Instalacja, krok 5](instalacja.md#5-wi-fi-i-bluetooth)).
- **Nośnik:** bramka zapisuje niewiele, ok. 150 MB na dobę razem z systemem ([pomiar](instalacja.md#zapisy-na-nośnik-karta-sd-dysk)). Sprawdzona instalacja pracuje z dysku SSD na USB.

## Radio Thread

- **Płytka z ESP32-C5 albo ESP32-C6.** Sprawdzone: ESP32-C5 N16R8 (układ ESP32-C5HR8, flash 16 MB, PSRAM 8 MB) z mostkiem USB-UART **CH340** (`1a86:7523`) oraz płytka z ESP32-C6 (2026-12-16). Strona wgrywania ma też obraz dla ESP32-H2; nie był sprawdzany w bramce.
- **Kabel USB do transmisji danych.** Dla `ot_rcp` w wariancie UART podłącz go do mostka USB-UART. Firmware komunikuje się przez UART0 z prędkością **460800 bodów**. Dla wariantu USB użyj natywnego portu USB Serial/JTAG. Ten wariant jest na stronie wgrywania. W bramce sprawdzono sprzętowo wariant UART.
- **Przedłużacz USB i port USB 2.0** hosta: porty i urządzenia USB 3.0 zakłócają pasmo 2,4 GHz.
- Inne mostki USB-UART (np. CP2102N `10c4:ea60`, CH343 `1a86:55d3`) wymagają tylko innych identyfikatorów w regule udev; nie były sprawdzane.

Dongle z `ot_rcp` nie przechowuje ustawień bramki: sieć Thread, parowania i konto SUPLA są na hoście. Pudełko z routerem granicznym przechowuje własną sieć Thread.

### Albo: pudełko radiowe w sieci

Zamiast dongla USB radiem Thread może być płytka **ESP32-C6 albo ESP32-C5 z firmware routera granicznego**, połączona z domową siecią Wi-Fi. ESP32-C6 sprawdzono na sprzęcie 2026-12-17: przejęcie, przeniesienie sieci bez ponownego parowania i OTA. ESP32-C5 jako pudełko Thread pozostaje niesprawdzone. Szczegóły: [Pudełko radiowe w sieci](pudelko-radiowe.md).

Pudełko potrzebuje zasilania i tej samej sieci lokalnej co host. Gdy do parowania używasz Bluetootha telefonu, przy serwerze nie potrzeba żadnego urządzenia USB.

## Radio Zigbee

**Do Zigbee przez Wi-Fi polecamy [ESP32-C5](https://www.espressif.com/en/products/socs/esp32-c5).** Zigbee pracuje na 2,4 GHz. Pasmo Wi-Fi zależy od płytki i firmware. Przy połączeniu przez USB pasmo Wi-Fi nie ma znaczenia.

| Koordynator | Wi-Fi 2,4 GHz | Wi-Fi 5 GHz |
| --- | --- | --- |
| ESP32-C5 ze standardowym firmware | Tak | Tak, zalecane przy dobrym zasięgu |
| ESP32-C5 z wariantem `-z2m211-5g` | Tylko testowo do restartu | Wymagane przy starcie |
| ESP32-C6 | Tak | Nie |

W zakładce **Radia** sprawdź wersję firmware i kanał Wi-Fi. [Wariant C5 z kluczami Zigbee2MQTT](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#esp32-c5-z-wi-fi-5-ghz-i-kluczami-zigbee2mqtt) uruchamia się wyłącznie w paśmie 5 GHz. Gdy zabraknie zasięgu, sam nie przełączy się na 2,4 GHz, nawet jeśli oba pasma mają tę samą nazwę. Zmiana pasma w konsoli serwisowej działa do restartu i przerywa bieżące połączenie.

Do aktualizacji tego wariantu przez OTA używaj pliku z końcówką `-z2m211-5g-ota.bin`. Od wydania 0.14.0 jest wśród plików [wydania na GitHubie](https://github.com/enclude/matter2supla-linux-device/releases) razem z obrazem `m2s-zigbee-ncp-esp32c6-xiao-z2m211-ota.bin` dla XIAO ESP32-C6. Sumy obu plików zawiera `SHA256SUMS-z2m211`. Są to obrazy eksperymentalne, wyłącznie do OTA. Strona wgrywania ich nie proponuje. Po minucie aktywnego połączenia z bramką ten wariant może podnosić [priorytet Zigbee](../dla-rozwijajacych/plan-zigbee-koordynator-esp.md#priorytet-zigbee-na-c5) na czas nadawania.

Zigbee wymaga osobnego radia; jedna płytka nie obsługuje jednocześnie sieci Thread i Zigbee. Dostępne warianty, wymagane dodatki Compose i stan sprawdzenia opisuje [instrukcja Zigbee](../instrukcja/zigbee.md). Pudełko `zigbee-ncp` na ESP32-C5 sprawdzono z żarówką i pilotem E1743 (2026-12-18-19). Na XIAO ESP32-C6 sprawdzono [przejęcie sieci z Zigbee2MQTT](../instrukcja/zigbee.md#przejęcie-sieci-z-zigbee2mqtt) ze specjalnym firmware.

## Co jeszcze jest potrzebne

- konto w SUPLA Cloud (albo własny serwer SUPLA) z włączoną rejestracją nowych urządzeń,
- komputer z Chrome albo Edge do wgrania firmware radia,
- telefon, jeśli chcesz odczytywać kod QR aparatem (na żywo po HTTPS albo zdjęciem; panel musi być wtedy dostępny z sieci LAN); telefon z Androidem i Chrome może też zastąpić Bluetooth serwera przy parowaniu ([Bluetooth telefonu](parowanie.md#bluetooth-telefonu-zamiast-serwera)),
- urządzenia Matter: [Obsługiwane urządzenia](../informacje/urzadzenia.md).

Dalej: [Radio Thread](radio.md).
