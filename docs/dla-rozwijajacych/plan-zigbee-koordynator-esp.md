# Plan: koordynator Zigbee na ESP32 sterowany przez Wi-Fi

Stan na 2026-12-18. Plan do realizacji, nic z niego nie jest jeszcze zrobione. Uzasadnienie i źródła: [studium](zigbee-koordynator-na-esp.md).

## Cel

Radio Zigbee jako pudełko ESP32 w sieci Wi-Fi, bez urządzeń USB przy serwerze, działające pewnie także dla urządzeń na baterii (piloty, czujniki) i przy dołączaniu przez routery (żarówki).

## Dlaczego zmiana

Dzisiejsze pudełko Zigbee (`zigbee-rcp`) przesyła przez Wi-Fi ramki radia, a stos Zigbee (Ziggurat) działa na serwerze. Sprawdzone na sprzęcie 2026-12-18:

- sterowanie żarówką działa (mediana ok. 330 ms, po USB ok. 120 ms),
- pilot IKEA E1743 nie dał się sparować: bezpośrednio przy radiu odpowiedź na dołączenie nie trafia w okno czasowe urządzenia, przez żarówkę dołączanie odrzuca sam Ziggurat (błąd po jego stronie),
- łącze do pudełka zrywa się, w czasie parowania kilka razy w ciągu pół godziny,
- aktualizacja pudełka przez panel nie powiodła się przy aktywnym łączu radia.

Przyczyna: przez Wi-Fi idą ramki, które muszą trafić w okna rzędu milisekund.

## Decyzje właściciela (2026-12-18)

- Koordynatorem Zigbee zostaje ESP32; do bramki dochodzi tylko komunikacja ESP32 - bramka, nie ramki Zigbee.
- Wzorzec, że to możliwe: Z2S_Library (pojedynczy ESP32-C6 jako stabilny koordynator z Wi-Fi).
- Przejęcie istniejącej sieci nie jest wymagane - wszystko można sparować ponownie.
- Opóźnienia rzędu setek milisekund w sterowaniu są akceptowane.

## Kształt rozwiązania

- **Na układzie:** cały stos Zigbee poniżej obsługi typów urządzeń - radio, sieć, szyfrowanie, dołączanie, odpytywanie urządzeń uśpionych, trasowanie. Stos Espressifa (esp-zigbee-sdk 2.x).
- **W łączniku:** rozpoznawanie i obsługa urządzeń bez zmian (`zha`, `zha-quirks`, `zigbee_model.py`), przez nowy sterownik radia dla `zigpy`.
- **Przez Wi-Fi:** własny protokół po TLS - gotowe komunikaty aplikacyjne w obie strony, zdarzenia (dołączenie, opuszczenie), polecenia (otwarcie sieci, informacje o sieci, kopia). Limity czasu ustalamy sami.
- **Pudełko:** nowy rodzaj `zigbee-ncp` na dotychczasowym szkielecie pudełka (HTTPS, przypięty certyfikat, mDNS, OTA, przejęcie).
- **Nie robimy:** obsługi typów urządzeń na układzie (jak w Z2S) - oznaczałaby pisanie od nowa tego, co daje `zha-quirks`. Z Z2S bierzemy wiedzę, nie kod (brak licencji części Zigbee).

## Etapy i bramki decyzyjne

### Etap 0 - próba na gotowym firmware (bez pisania kodu)

1. Wgrać na wolną płytkę ESP32-C6 gotowy koordynator jednoukładowy z Wi-Fi (Z2S w wersji samodzielnej albo przykład z esp-zigbee-sdk 2.x z dołożonym Wi-Fi).
2. Sparować pilot IKEA E1743 i żarówkę Adeo ZBEK-5; pilot także przez żarówkę jako pośrednika.
3. Obciążyć Wi-Fi ruchem i mierzyć przez kilka godzin: udane dołączenia, zgubione polecenia pilota, restarty, dostępność żarówki.

**Bramka:** jeden układ wystarcza albo potrzebne dwa (S3 do Wi-Fi + C6/H2 do Zigbee po UART).

### Etap 1 - most komunikatów po USB i szkic sterownika

1. Firmware minimalne: stos Zigbee na układzie, surowe komunikaty aplikacyjne i zdarzenia przez port szeregowy.
2. Sterownik radia dla `zigpy` (11 metod `ControllerApplication`), na razie po USB.
3. Sprawdzić w SDK 2.x: surowe komunikaty w obie strony (także ZDO i te, które stos obsługuje sam), grupy i powiązania koordynatora.

**Bramka:** `zha` w łączniku obsługuje pilot i żarówkę przez ten sterownik.

### Etap 2 - protokół pudełka przez Wi-Fi

1. Rodzaj pudełka `zigbee-ncp`: trwałe połączenie TLS dla zdarzeń, bufor zdarzeń na czas zerwania Wi-Fi, uzgodnienie stanu po ponownym połączeniu.
2. Sieć Zigbee działa dalej na układzie, gdy Wi-Fi albo serwer znikną.
3. OTA pudełka także przy aktywnym połączeniu.
4. Kopia sieci pudełka (klucz, PAN, liczniki ramek, tablica urządzeń) - o ile SDK na to pozwala; inaczej wymiana płytki oznacza ponowne parowanie i trzeba to napisać wprost.
5. Panel, kreator, strona wgrywania, dokumentacja.

**Bramka:** kilkudniowa praca na RPi bez zerwań widocznych dla użytkownika; parowanie urządzeń na baterii i przez routery działa.

### Etap 3 - przejście

1. Ponowne sparowanie wszystkich urządzeń Zigbee na nowym pudełku.
2. Wycofanie `zigbee-rcp` przez Wi-Fi (zostaje najwyżej jako opcja po USB) i ostrzeżeń o nim ze strony wgrywania i kreatora.

## Do sprawdzenia przed etapem 1

- Czy stos 2.x udostępnia surowe komunikaty aplikacyjne tak, jak wymaga `zigpy`.
- Współdzielenie radia Wi-Fi i 802.15.4 na jednym układzie przy stałym nasłuchu koordynatora.
- Odczyt i zapis licznika ramek sieci oraz tablicy urządzeń (kopia pudełka).
- Zużycie pamięci na C6 i C5; czy C5 jest realnie wspierany.
- Warunki licencji biblioteki binarnej stosu przy naszym GPL-2.0-or-later (studium: jak przy bibliotece OpenThread w dzisiejszym pudełku - potwierdzić w tekście licencji).

## Stan przejściowy

Do czasu nowego pudełka: urządzenia Zigbee zasilane z sieci mogą działać przez `zigbee-rcp` po Wi-Fi; urządzenia na baterii i parowanie wymagają radia po USB.
