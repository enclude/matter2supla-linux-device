# Zigbee: koordynator na ESP32 sterowany przez Wi-Fi (studium)

Studium pomysłu właściciela z 2026-12-18: pudełko Zigbee przestaje być samym radiem 802.15.4 (RCP) dla stosu Ziggurat na serwerze i staje się **pełnym koordynatorem Zigbee** na ESP32 (sieć, dołączanie, bezpieczeństwo, trasowanie, kolejki dla urządzeń uśpionych - wszystko na układzie). Między pudełkiem a bramką przez Wi-Fi idzie wtedy tylko nasz protokół aplikacyjny, a nie ramki Zigbee. Punktem wyjścia jest [Z2S_Library](https://github.com/lsroka76/Z2S_Library) (Zigbee2Supla: ESP32-C6 jako koordynator).

To jest tylko studium: **żadnego kodu nie napisano ani nie uruchomiono**. Przy każdej informacji jest zaznaczone, skąd pochodzi: **sprawdzone w źródle** (z odnośnikiem albo ścieżką w przejrzanym repozytorium) albo **z pamięci / do sprawdzenia**.

Przejęcie sieci niewymagane, decyzja właściciela 2026-12-18 (gotowość do ponownego parowania wszystkich urządzeń).

## Podsumowanie i zalecenie

TODO

## Skąd problem: dlaczego RCP przez Wi-Fi nie wystarcza

Dzisiejsze pudełko `zigbee-rcp` ([opis](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#pudełko-zigbee-rodzaj-zigbee-rcp)) przenosi przez TLS strumień Spinel: na płytce jest tylko radio (nadawanie, CSMA, potwierdzenia MAC, filtr adresów, tabela oczekujących ramek), a cały stos Zigbee (MAC wyższego poziomu, NWK, APS, ZDO, bezpieczeństwo, dołączanie) działa w Ziggurat na serwerze. Zmierzone na sprzęcie (2026-12-17/18, [pomiary](https://github.com/enclude/matter2supla-linux-device/blob/main/radio-firmware/README.md#zmierzone-na-sprzęcie-esp32-c5-2026-12-17)):

- opóźnienie łącza średnio ok. 135 ms, szczyty 0,6-0,9 s; polecenie do żarówki - mediana ok. 330 ms (przez USB ok. 120 ms), ogon do kilku sekund,
- urządzenia uśpione nie dołączają: odpowiedź na Association Request i ramki pośrednie (indirect) muszą być gotowe w radiu w ciągu ułamka sekundy od zapytania urządzenia, a decyzję podejmuje stos na serwerze,
- dołączanie przez routery zawodzi (błąd po stronie Ziggurat),
- łącze stoi sekundami i pod obciążeniem zrywa się kilka razy na godzinę.

Pomoc Ziggurat mówi wprost, że połączenie TCP jest przewidziane dla Ethernetu, a Wi-Fi nie jest obsługiwane (ustalenie z wcześniejszej sesji; do ponownego sprawdzenia w dokumentacji Ziggurat). Zigbee2MQTT ma to samo zalecenie dla wszystkich koordynatorów sieciowych: przez Wi-Fi, WAN albo VPN „not supported for normal operation”, bo protokoły szeregowe „do not have enough robustness, resilience, or fault-tolerance to handle packet loss and latency delays” (sprawdzone w źródle: [zigbee2mqtt.io, Connect to a remote adapter](https://www.zigbee2mqtt.io/advanced/remote-adapter/connect_to_a_remote_adapter.html)).

Wniosek: przez Wi-Fi nie wolno przenosić niczego, co ma zależności czasowe poziomu MAC/NWK. Z tym pomysł właściciela trafia w sedno - pytanie brzmi tylko, **gdzie postawić granicę** między pudełkiem a serwerem.

## 1. Z2S_Library

TODO

## 2. Strona Espressifa (esp-zigbee-sdk, ZBOSS)

TODO

## 3. Warianty

TODO

## 4. Granica protokołu a nasz łącznik

TODO

## 5. Transport i bezpieczeństwo protokołu pudełka

TODO

## 6. Sprzęt

TODO

## 7. Ryzyka i plan etapami

TODO

## Do sprawdzenia

TODO
