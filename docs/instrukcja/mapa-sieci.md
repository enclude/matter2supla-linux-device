# Mapa sieci

Zakładka „Sieć” → „Mapa sieci” w panelu pokazuje, jak urządzenia Matter over Thread łączą się ze sobą i z border routerem oraz jak dobre są te łącza. Pomaga znaleźć urządzenie ze słabym zasięgiem albo miejsce, w którym przyda się kolejne urządzenie zasilane z sieci.

Na telefonie wybierz [„Menu”](panel.md#zakładki) → „Sieć”.

![Zakładka „Sieć” → „Mapa sieci” (przykładowe dane)](../img/panel-mapa.png)

**Stan sprawdzenia:** mapa Thread sprawdzona na Raspberry Pi z prawdziwym OTBR, a 2026-12-17 także z pudełkiem Thread ESP32-C6 jako border routerem. Budowa mapy i API mają testy jednostkowe; zrzut na tej stronie pochodzi z przykładowych danych. Mapa Zigbee pozostaje sprawdzona testami i wyrenderowaniem przykładowej sieci.

## Co widać

- **Border router** (pudełko Thread albo serwer z donglem i OTBR) - w środku.
- **Routery** - urządzenia zasilane z sieci (gniazdka, żarówki). Przekazują dane innych urządzeń, więc łączą się z wieloma sąsiadami.
- **Urządzenia końcowe i na baterii** (czujniki) - stoją zaraz za swoim routerem-rodzicem, połączone z nim jedną linią.
- **Linie** - kolor to jakość łącza: zielona dobra, pomarańczowa średnia, czerwona przerywana słaba, szara kropkowana nieznana. Grubsze linie łączą rodzica z dzieckiem, cieńsze routery między sobą. Przełącznik „łącza między routerami” ukrywa te drugie, gdy mapa jest gęsta.
- **Czerwony przerywany okrąg** - urządzenie nie odpowiada; jego łącza i rola nie są pokazywane, bo byłyby nieaktualne (w szczegółach rola ma dopisek „ostatnio: …, nieaktualne”, a niedostępne urządzenie nigdy nie jest pokazywane jako lider sieci).

Kliknięcie urządzenia zostawia na mapie tylko jego łącza i pokazuje pod mapą szczegóły: rolę w sieci, router-rodzica, adresy Thread (adres rozszerzony i RLOC16) oraz listę łączy z jakością i siłą sygnału. Niżej jest tabela „Łącza” z tymi samymi danymi dla wszystkich urządzeń - wygodniejsza na telefonie.

### Jakość łącza

Jakość jest w skali 0-3, jak w Thread (3 = najlepsza), osobno dla obu kierunków: „3/2” znaczy, że to urządzenie odbiera drugie z jakością 3, a drugie odbiera je z jakością 2. Kolor linii odpowiada słabszemu kierunkowi. Sygnał (RSSI) podawany jest w dBm (np. -60 dBm jest lepsze niż -85 dBm), też osobno dla obu kierunków: „odbiór tutaj / po drugiej stronie”. Każde urządzenie mierzy tylko to, co samo odbiera (pola AverageRssi i LastRssi jego tablicy sąsiadów), więc kierunki mogą się wyraźnie różnić - np. gdy radio border routera nadaje mocniej niż czujnik na baterii.

Łącza z border routerem mają po jego stronie „?”: łącznik zna tylko to, co podają urządzenia Matter, a border router nie jest urządzeniem Matter (wyjątek: pudełko radiowe, które podaje własne tablice). Sygnał przy urządzeniu to więc odbiór w urządzeniu od border routera. `docker exec otbr ot-ctl neighbor table` pokazuje kierunek odwrotny (odbiór w border routerze), więc jego „Avg RSSI” nie musi się zgadzać z mapą.

## Odświeżanie

Kontroler Matter sam odczytuje tablice sąsiadów raz na dobę. Przy pierwszym otwarciu zakładki po starcie łącznika i po naciśnięciu „Odśwież” łącznik odczytuje je od razu z urządzeń zasilanych z sieci. Trwa to kilka sekund, najwyżej 45. Obok przycisku widać godzinę odczytu i ile urządzeń odpowiedziało.

Urządzeń na baterii łącznik nie budzi: ich łącze z rodzicem wynika z tablicy rodzica. Kolejne odświeżenie wcześniej niż po 20 sekundach pokazuje poprzedni wynik.

Sieć Thread sama zmienia trasy, więc mapa to obraz z chwili odczytu, nie stały plan.

## Border router

Po przejęciu pudełka i wybraniu go jako radia Thread łącznik pobiera jego dane i tablice przez przypięte HTTPS. Pudełko ma pierwszeństwo przed OTBR. Przy donglu łącznik pyta border router (OTBR) o jego adres przez lokalny REST, domyślnie `http://127.0.0.1:8081`. Gdy REST nie odpowiada, a są już urządzenia Thread, border router może pojawić się na mapie jako „Lider sieci spoza kontrolera” albo „Router spoza kontrolera” - z adresu, który podają urządzenia. Adres REST zmienia zmienna `M2S_OTBR_REST` w kontenerze `bridge`; pusta wartość wyłącza zapytania.

Inne border routery w domu (np. DIRIGERA, Apple TV) i urządzenia sparowane z innym kontrolerem też mogą być widoczne jako urządzenia „spoza kontrolera”, jeśli są w tej samej sieci Thread.

## Sieć Zigbee

Gdy włączone jest [Zigbee](zigbee.md), nad mapą jest przełącznik **Thread (Matter) / Zigbee**. Mapa Zigbee ma ten sam wygląd: w środku koordynator (radio Zigbee łącznika), wokół routery (urządzenia zasilane z sieci), za nimi urządzenia na baterii przy swoim rodzicu. Jakość łącza 0-3 wynika z LQI (0-255) zapisanego w tablicach sąsiadów koordynatora i routerów (od 170 dobra, od 85 średnia, niżej słaba), osobno dla obu kierunków, gdy obie strony podają wpis. W szczegółach urządzenia są adres IEEE i adres sieciowy (NWK).

„Odśwież” pyta o tablice sąsiadów i tras tylko koordynator i routery (do 3 minut); urządzeń na baterii nie budzi, a urządzenia niedostępne są pokazywane bez łączy. Mapa Zigbee jest sprawdzona tylko testami jednostkowymi i wyrenderowaniem panelu na przykładowej sieci.
