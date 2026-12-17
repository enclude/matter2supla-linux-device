# Matter2Supla Linux

Matter2Supla Linux to bramka między urządzeniami **Matter** (przez Thread i przez Wi-Fi) a systemem [SUPLA](https://www.supla.org). Działa na komputerze z Linuksem w sieci domowej (sprawdzona na Raspberry Pi 4B), a radiem Thread jest płytka **ESP32-C5** albo **ESP32-C6** podłączona przez USB. Nie potrzebujesz huba producenta.

## Co robi bramka

- Jest kontrolerem Matter i border routerem Thread: urządzenia parujesz przez Bluetooth komputera prosto do własnej sieci Thread, nie z hubem producenta.
- Tworzy kanał SUPLA dla każdej funkcji urządzenia. Wszystkie kanały należą do jednego urządzenia SUPLA „Matter2Supla”, więc gniazdko, żarówka albo czujnik wyglądają w aplikacji SUPLA jak każde inne urządzenie SUPLA.
- Działa w obie strony: stany i pomiary idą do SUPLA, a włączanie, ściemnianie, biel i kolor wracają do urządzenia.
- Ma własny panel WWW: parowanie kodem, skanowaniem kodu QR aparatem albo zdjęciem kodu, także przez Bluetooth telefonu, lista kanałów ze sterowaniem, grupy świateł, kanały wirtualne, zamiana i odłączanie urządzeń, dziennik, diagnostyka i kopie zapasowe.
- Codziennie robi kopię zapasową. Panel informuje o nowym wydaniu, a aktualizację uruchamiasz jednym poleceniem na komputerze, bez kasowania ustawień.
- Składa się z gotowych, otwartych projektów (OpenThread Border Router, `matterjs-server`, Mosquitto, `supla-device`) uruchamianych w Dockerze. Własny jest łącznik między nimi i panel.

![Panel: kanały SUPLA (przykładowe dane)](img/panel-kanaly.png)

## Od czego zacząć

<div class="grid cards" markdown>

- **Pierwszy raz?** Zacznij od [Wybierz sprzęt](pierwsze-kroki/sprzet.md), potem idź po kolei przez dział „Pierwsze kroki”.
- **Czy moje urządzenie jest obsługiwane?** Sprawdź [Obsługiwane urządzenia](informacje/urzadzenia.md): rodzaje kanałów i stan sprawdzenia każdego z nich.
- **Coś nie działa?** Zajrzyj do [Rozwiązywanie problemów](instrukcja/rozwiazywanie-problemow.md) albo do zakładki „Logi” w [panelu](instrukcja/panel.md#logi).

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

!!! note "Skąd ten układ dokumentacji"
    Układ działów (Pierwsze kroki, Instrukcja, Informacje, Dla rozwijających) jest taki sam jak w dokumentacji [Matter2Supla ESP](https://enclude.github.io/matter2supla-esp/), żeby obie wersje bramki czytało się podobnie.

!!! tip "Reading in another language"
    Dokumentacja jest po polsku. Przeglądarka może ją przetłumaczyć (Chrome, Edge: prawy przycisk → **Przetłumacz**). Nazwy z panelu i polecenia zostają bez tłumaczenia, bo panel też jest po polsku.
