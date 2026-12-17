# Wybierz sprzęt

Bramka składa się z **komputera z Linuksem** (dalej: host) i **radia Thread** podłączonego do niego przez USB. Na hoście w kontenerach Dockera działają border router Thread, kontroler Matter, broker MQTT, `supla-device` i łącznik z panelem WWW. Radio to płytka ESP32 z firmware `ot_rcp`: samo radio 802.15.4, którym steruje border router na hoście.

```mermaid
flowchart LR
  D["Urządzenia Matter<br/>(Thread)"] -- "802.15.4" --> R["ESP32-C5 albo C6<br/>ot_rcp (radio)"]
  W["Urządzenia Matter<br/>(Wi-Fi)"] -- "Wi-Fi (router domowy)" --> H
  R -- "USB (UART 460800)" --> H["Host z Linuksem<br/>OTBR, kontroler Matter,<br/>łącznik + panel WWW,<br/>supla-device"]
  H -- "LAN" --> SUPLA["SUPLA Cloud"]
```

## Zestawy

| Host | Radio Thread | Stan sprawdzenia |
| --- | --- | --- |
| Raspberry Pi 4B, Raspberry Pi OS (Debian 13, arm64), wbudowany Bluetooth, dysk SSD przez USB 3 | ESP32-C5 N16R8 z mostkiem USB-UART CH340, `ot_rcp` w wariancie UART | zestaw podstawowy: instalacja, parowanie przez Bluetooth, sterowanie z SUPLA, restart hosta i tworzenie kopii zapasowych sprawdzone na sprzęcie |
| ten sam Raspberry Pi 4B | ESP32-C6 z `ot_rcp` w wariancie UART ze [strony wgrywania](https://matter2supla.zjawa.tech) | sprawdzone 2026-12-16: border router pracuje z tym radiem jako `leader` na odtworzonym datasecie sieci Thread |
| maszyna wirtualna z Ubuntu 26.04 na Proxmox VE | ESP32-C5 przez USB passthrough | stos działał, parowanie nie (adapter Bluetooth hosta nie odbierał pakietów); wariant porzucony, opis: [Maszyna wirtualna na Proxmox](proxmox-vm.md) |
| inny komputer z Linuksem (amd64 albo arm64) | jak wyżej | powinien działać (obrazy są budowane dla obu architektur), niesprawdzone |

## Host

- **System 64-bitowy.** Obrazy kontenerów są dla amd64 i arm64; na Raspberry Pi potrzebny jest Raspberry Pi OS 64-bit albo Ubuntu Server arm64.
- **Prawdziwy Linux w sieci LAN**, najlepiej podłączony kablem. Wszystkie usługi pracują w sieci hosta, bo Matter wymaga IPv6, multicastu i mDNS. IPv6 na łączu musi działać (nie może być wyłączone w systemie); router IPv6 w LAN nie jest potrzebny.
- **Nie WSL2 i nie kontener z NAT-em**: NAT psuje mDNS i IPv6.
- **Bluetooth w hoście**, jeśli chcesz parować urządzenia bezpośrednio do własnej sieci Thread (droga sprawdzona na sprzęcie). Wbudowany Bluetooth Raspberry Pi 4B działa; przy pierwszym uruchomieniu był zablokowany programowo ([Instalacja, krok 5](instalacja.md#5-wi-fi-i-bluetooth)).
- **Nośnik:** bramka zapisuje niewiele, ok. 150 MB na dobę razem z systemem ([pomiar](instalacja.md#zapisy-na-nośnik-karta-sd-dysk)). Sprawdzona instalacja pracuje z dysku SSD na USB.

## Radio Thread

- **Płytka z ESP32-C5 albo ESP32-C6.** Sprawdzone: ESP32-C5 N16R8 (układ ESP32-C5HR8, flash 16 MB, PSRAM 8 MB) z mostkiem USB-UART **CH340** (`1a86:7523`) oraz płytka z ESP32-C6 (2026-12-16). Strona wgrywania ma też obraz dla ESP32-H2; nie był sprawdzany w bramce.
- **Kabel do portu UART** płytki (tego z mostkiem USB-UART), nie do natywnego portu USB. Firmware `ot_rcp` w wariancie UART komunikuje się przez UART0 z prędkością **460800 bodów**. Wariant dla wbudowanego portu USB układu jest na stronie wgrywania, ale nie był sprawdzany w bramce; dongle zgłasza się wtedy na hoście jako `/dev/ttyACM0`, a nie `/dev/ttyUSB0`.
- **Przedłużacz USB i port USB 2.0** hosta: porty i urządzenia USB 3.0 zakłócają pasmo 2,4 GHz.
- Inne mostki USB-UART (np. CP2102N `10c4:ea60`, CH343 `1a86:55d3`) wymagają tylko innych identyfikatorów w regule udev; nie były sprawdzane.

Płytka nie przechowuje żadnych ustawień bramki: sieć Thread, parowania i konto SUPLA są na hoście.

### Albo: pudełko radiowe w sieci (niesprawdzone na sprzęcie)

Zamiast dongla USB radiem Thread może być płytka **ESP32-C6 albo ESP32-C5 z własnym firmware routera granicznego**, połączona z domową siecią Wi-Fi: serwer nie potrzebuje wtedy żadnego urządzenia USB poza Bluetoothem do parowania. To wariant jednoukładowy, który Espressif uznaje za możliwy, ale niezalecany. Łącznik i panel obsługują go, ale **ani firmware, ani obsługa w bramce nie były jeszcze uruchomione z prawdziwym pudełkiem**. Opis: [Pudełko radiowe w sieci](pudelko-radiowe.md).

## Co jeszcze jest potrzebne

- konto w SUPLA Cloud (albo własny serwer SUPLA) z włączoną rejestracją nowych urządzeń,
- komputer z Chrome albo Edge do wgrania firmware radia,
- telefon, jeśli chcesz odczytywać kod QR aparatem (na żywo po HTTPS albo zdjęciem; panel musi być wtedy dostępny z sieci LAN); telefon z Androidem i Chrome może też zastąpić Bluetooth serwera przy parowaniu ([Bluetooth telefonu](parowanie.md#bluetooth-telefonu-zamiast-serwera)),
- urządzenia Matter: [Obsługiwane urządzenia](../informacje/urzadzenia.md).

Dalej: [Radio Thread](radio.md).
