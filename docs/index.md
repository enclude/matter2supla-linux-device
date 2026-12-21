# Matter2Supla Linux

Matter2Supla Linux łączy urządzenia **Matter** (Thread i Wi-Fi), **Zigbee**, klimatyzatory **Midea** i licznik **DTSU** z [SUPLA](https://www.supla.org). Działa na komputerze z Linuksem w sieci domowej. Możesz użyć radia przy USB albo osobnego pudełka w sieci Wi-Fi.

[Co nowego w wersji 0.13.4](wydania/v0.13.4.md) · [Aktualizacja działającej bramki](instrukcja/aktualizacje.md)

## Co robi bramka

- Obsługuje [parowanie Matter](pierwsze-kroki/parowanie.md) przez Bluetooth serwera lub telefonu. W sieci Thread routerem granicznym jest pudełko ESP albo serwer z radiem USB.
- Obsługuje [Zigbee](instrukcja/zigbee.md) bez Zigbee2MQTT. W panelu dodasz urządzenia, sprawdzisz stan sieci i przypiszesz działania do przycisków pilota.
- Udostępnia obsługiwane funkcje jako [kanały](instrukcja/kanaly.md) jednego urządzenia SUPLA „Matter2Supla”. Piloty działają bez własnego kanału.
- Działa w obie strony: stany i pomiary idą do SUPLA, a włączanie, ściemnianie, biel i kolor wracają do urządzenia.
- Ma własny panel WWW: parowanie kodem, skanowaniem kodu QR aparatem albo zdjęciem kodu, także przez Bluetooth telefonu, lista kanałów ze sterowaniem, grupy świateł, kanały wirtualne, zamiana i odłączanie urządzeń, dziennik, diagnostyka i kopie zapasowe.
- Codziennie tworzy [kopię zapasową](instrukcja/kopia-zapasowa.md). [Aktualizację bramki](instrukcja/aktualizacje.md) uruchomisz na serwerze lub po włączeniu tej funkcji w panelu.
- Składa się z gotowych, otwartych projektów (OpenThread Border Router, `matterjs-server`, Mosquitto, `supla-device`) uruchamianych w Dockerze. Własny jest łącznik między nimi i panel.

![Panel: kanały SUPLA (przykładowe dane)](img/panel-kanaly.png)

## Od czego zacząć

<div class="grid cards" markdown>

- **Pierwszy raz?** Zacznij od [Wybierz sprzęt](pierwsze-kroki/sprzet.md), potem idź po kolei przez dział „Pierwsze kroki”.
- **Masz już sprzęt?** Wybierz [instalację w przeglądarce](pierwsze-kroki/instalacja-www.md) (od wersji 0.12.0) albo [kreator w terminalu](pierwsze-kroki/instalacja.md). Obie instrukcje pokazują połączenia USB i Wi-Fi oraz kolejne kroki na zrzutach ekranu.
- **Zmieniasz połączenie radia?** Zobacz, jak [przełączyć tę samą płytkę między Wi-Fi a USB](instrukcja/zmiana-polaczenia-radia.md) z zachowaniem sieci.
- **Masz licznik DTSU z adapterem HTTP?** [Skonfiguruj pomiary trzech faz](instrukcja/dtsu.md) i sprawdź odczyty w panelu.
- **Masz klimatyzator Midea?** [Połącz go w sieci lokalnej](instrukcja/midea.md) i steruj nim z panelu. Możesz też dodać termostat do SUPLA.
- **Czy moje urządzenie jest obsługiwane?** Sprawdź [Obsługiwane urządzenia](informacje/urzadzenia.md): rodzaje kanałów i stan sprawdzenia każdego z nich.
- **Coś nie działa?** Sprawdź „Ustawienia” → [„Logi”](instrukcja/panel.md#logi) i zajrzyj do [Rozwiązywania problemów](instrukcja/rozwiazywanie-problemow.md).

</div>

## Pomoc i zgłoszenia

- Wgrywanie firmware radia Thread, radia Zigbee i pudełka radiowego z przeglądarki, konsola płytki: [matter2supla.zjawa.tech](https://matter2supla.zjawa.tech).
- Błędy i brakujące urządzenia: [zgłoszenia GitHub](https://github.com/enclude/matter2supla-linux-device/issues). Do zgłoszenia nowego urządzenia dołącz jego zrzut diagnostyczny z panelu (przycisk „Diagnostyka”; domyślny zrzut nie zawiera numeru seryjnego ani danych sieci, opis w [Panel WWW](instrukcja/panel.md#zrzut-diagnostyczny)).
- Obrazy kontenerów i opisy zmian: [wydania GitHub](https://github.com/enclude/matter2supla-linux-device/releases).
- Przegląd projektu, wymagania i tabela stanu prac: [README projektu](https://github.com/enclude/matter2supla-linux-device/blob/main/README.md).
- Wersja bez Linuksa, na dwóch płytkach ESP32: [Matter2Supla ESP](https://enclude.github.io/matter2supla-esp/).

## Konwencje w tej dokumentacji

- Polecenia uruchamiasz w katalogu projektu na komputerze z bramką (tam, gdzie leży `docker-compose.yml`), o ile nie napisano inaczej.
- `<adres-rpi>`, `<hasło>`, `svrXX.supla.org`, `<VMID>` itp. to symbole zastępcze: wstaw własne wartości.
- Przy opisach zaznaczamy, co było **uruchomione na sprzęcie** (i na jakim), co tylko **sprawdzone testami** albo uruchomieniem bez urządzeń, a co jest **niesprawdzone**.
- Zrzuty panelu pokazują przykładowe dane, nie prawdziwą instalację.
- [Wydanie 0.8.0](wydania/v0.8.0.md) pozwala [przenieść samą sieć Thread i sparowane urządzenia Matter](instrukcja/import-z-esp.md#który-tryb-wybrać) z kopii bramki ESP.
- [Wydanie 0.7.0](wydania/v0.7.0.md) wprowadza [podurządzenia SUPLA](instrukcja/kanaly.md#podurządzenia-supla), parowanie Zigbee z Cloud i [import sieci Z2S](instrukcja/zigbee.md#kopia-z-z2s-zigbee2supla).
- Nowy układ [panelu](instrukcja/panel.md#zakładki) obowiązuje od [wydania 0.6.0](wydania/v0.6.0.md). W starszych wersjach część funkcji ma osobne zakładki.

!!! note "Skąd ten układ dokumentacji"
    Układ działów (Pierwsze kroki, Instrukcja, Informacje, Dla rozwijających) jest taki sam jak w dokumentacji [Matter2Supla ESP](https://enclude.github.io/matter2supla-esp/), żeby obie wersje bramki czytało się podobnie.

!!! tip "Reading in another language"
    Dokumentacja jest po polsku. Przeglądarka może ją przetłumaczyć (Chrome, Edge: prawy przycisk → **Przetłumacz**). Nazwy z panelu i polecenia zostają bez tłumaczenia, bo panel też jest po polsku.
