# Dane diagnostyczne

Strona wgrywania (<https://matter2supla.zjawa.tech>) pozwala wysłać autorom zapis konsoli płytki albo udostępnić go na żywo, a strona `/dev` panelu bramki - dane diagnostyczne bramki i jej dzienniki. Ta strona opisuje, co dokładnie wychodzi z przeglądarki, gdzie trafia i jak długo jest przechowywane.

## Kiedy coś jest wysyłane

Tylko po kliknięciu jednego z przycisków i potwierdzeniu w okienku:

- **„Wyślij do nas”** (zakładka „Konsola”, strona `/dev`) - jednorazowe zgłoszenie z zapisem konsoli,
- **„Wyślij zestaw do nas”** (strona `/dev`) - zestaw diagnostyczny pudełka radiowego: odpowiedzi na polecenia tylko do odczytu (`status`, w pudełku Thread także stan sieci, liczniki radia, tabele sąsiadów, dane sieci i adresy),
- **„Udostępnij podgląd na żywo”** - zapis konsoli przesyłany co ok. 1,5 s do czasu zakończenia udostępniania,
- **„Wyślij do nas…”** i **„Wyślij sam zrzut…”** (panel bramki, strona `/dev`) - dane diagnostyczne bramki albo zrzut atrybutów jednego urządzenia ([niżej](#panel-bramki-strona-dev)),
- **„Udostępnij podgląd na żywo…”** (panel bramki, strona `/dev`) - nowe wiersze dzienników łącznika i kontrolera Matter co ok. 1,5 s.

Bramka (łącznik) sama niczego nie wysyła: wszystko wysyła przeglądarka, po kliknięciu i potwierdzeniu.

Samo wgrywanie firmware, konsola i zapis do pliku działają wyłącznie w przeglądarce. Strona nie ma statystyk ani analityki i nie ładuje niczego z innych serwerów.

## Co zawiera zgłoszenie

- nagłówek: znacznik zgłoszenia, źródło (konsola strony albo `/dev`), godzina, identyfikator USB mostka płytki (producent:model, np. `1a86:7523`) i prędkość portu, informacja, czy włączono ukrywanie, opis wpisany przez Ciebie (najwyżej 500 znaków),
- zapis konsoli: to, co płytka wypisała od połączenia, i polecenia, które wpisałeś (najwyżej ok. 480 KB najnowszej części).

Usługa zgłoszeń nie zapisuje adresu IP ani nagłówków przeglądarki (serwer strony nie prowadzi dziennika dostępu dla tych adresów).

## Ukrywanie danych prywatnych

**Zawsze, bez względu na ustawienia:** hasło Wi-Fi (z formularza „Ustaw Wi-Fi” i z wpisanego polecenia `wifi`), klucz sieci Thread, PSKc i dataset w postaci szesnastkowej są usuwane z każdego wiersza konsoli, zanim strona go zapamięta - nie ma ich na ekranie, w pliku, zgłoszeniu ani podglądzie na żywo. Formularz „Ustaw Wi-Fi” wysyła hasło tylko do płytki.

Pole „ukryj dane prywatne” jest domyślnie zaznaczone i dotyczy pliku, zgłoszenia i podglądu na żywo. Przeglądarka przed wysłaniem zastępuje:

| Dane | Zastąpienie |
| --- | --- |
| nazwa sieci Wi-Fi, hasło i nazwa sieci z wpisanego polecenia `wifi` | `[sieć Wi-Fi]`, `[ukryte]` |
| nazwa sieci Thread (z `status` i `ot dataset active`) | `[sieć Thread]` |
| klucz sieci Thread, PSKc, dataset i inne długie ciągi szesnastkowe | `[klucz]`, `[dane]` |
| rozszerzony PAN ID, adresy 802.15.4 (16 znaków szesnastkowych) | `[id]` |
| identyfikator i nazwa pudełka (`m2s-radio-xxxxxx`) | `[id]`, `m2s-radio-xxxxxx` |
| adresy MAC | zostają 3 pierwsze bajty (producent układu) |
| adresy IPv4 | zostają 2 pierwsze liczby |
| adresy IPv6, prefiksy sieci Thread | `[adres IPv6]` |
| odcisk certyfikatu TLS pudełka | zostają 4 pierwsze bajty |
| adresy e-mail | `[e-mail]` |

Pudełko radiowe nigdy nie wypisuje tokenu właściciela ani hasła Wi-Fi (polecenie `wifi` wraca z hasłem zastąpionym gwiazdkami). Odcisk certyfikatu nie jest tajny - zna go każdy w sieci lokalnej - ale identyfikuje pudełko, stąd skrócenie. Ukrywanie działa na znanych wzorcach, więc przed wysłaniem przejrzyj zapis (zestaw diagnostyczny ma podgląd).

## Gdzie trafia i jak długo jest przechowywane

- **Zgłoszenia** zapisuje osobna usługa na serwerze strony (`webflasher/diag/diag_server.py`) jako pliki tekstowe. Przegląda je tylko autor, z sieci lokalnej serwera (osobny port, niedostępny z Internetu). Zgłoszenia są usuwane po **90 dniach**. Limity: 512 KB na zgłoszenie, 30 zgłoszeń na godzinę dla całej strony, najwyżej 1000 plików i 200 MB łącznie (najstarsze są usuwane).
- **Podgląd na żywo** jest trzymany wyłącznie w pamięci usługi, nigdy na dysku: najwyżej 512 KB najnowszego tekstu na sesję, sesja trwa najwyżej **2 godziny** i znika **10 minut** po zakończeniu albo ostatnim fragmencie. Link (`podglad.html#<id>`) pozwala tylko czytać; zna go osoba, której go wyślesz. Nadawca ma osobny tajny klucz, który zostaje w karcie przeglądarki. Jednocześnie działa najwyżej 5 podglądów, nowych najwyżej 20 na godzinę.

Treść zgłoszeń jest traktowana jako niezaufana: usługa przyjmuje tylko zwykły tekst ze znacznikiem zgłoszenia, sama nadaje nazwy plików, a przeglądarka zgłoszeń podaje je jako tekst (bez HTML).

## Panel bramki (strona `/dev`)

Strona `/dev` panelu ([Panel WWW](../instrukcja/panel.md#diagnostyka-strona-dev)) przygotowuje tekst w łączniku, a przeglądarka pokazuje go przed wysłaniem. Wysyłane jest dokładnie to, co widać w podglądzie i w okienku potwierdzenia, plus opis problemu, jeśli go wpiszesz (trafia bez ukrywania, najwyżej 2000 znaków).

**Zawartość:** znacznik zgłoszenia, czas, wersja łącznika, informacja o ukrywaniu; stan bramki (wersje, połączenia, rejestracja SUPLA, radia, ustawienia bez haseł), kanały SUPLA z typami i numerami węzłów, urządzenia (producent, model, VID/PID, wersja firmware, klastry na endpointach), endpointy bez kanału, blokada kanałów SUPLA, ostatni raport konfliktu kanałów z `supla-device`, pudełka radiowe, Zigbee, ostatnia mapa sieci Thread (role, adresy, jakość łączy), aktualizacje urządzeń, liczba pilotów i reguł, stan powiadomień, końcówki dzienników łącznika i kontrolera Matter (najnowsze wiersze; całość do ok. 480 KB), opcjonalnie zrzut atrybutów jednego urządzenia (bez numeru seryjnego, identyfikatora egzemplarza, etykiety, miejsca i klastrów z danymi sieci i poświadczeniami - jak przycisk „Diagnostyka” w zakładce „Kanały”).

**Zawsze usuwane** (w łączniku, bez względu na pole „Ukryj dane prywatne”): hasło panelu, hasło brokera MQTT, hasło sieci Wi-Fi, tokeny pudełek radiowych, klucze Pushover, dataset Thread zapisany w bramce, wartości przy kluczach w rodzaju `password`, `token`, `authkey`, `network key`, `pskc`, `passcode`, `credentials`, `dataset` w dowolnym wierszu, nagłówki `Authorization`, ciasteczko sesji panelu, bloki PEM (klucze prywatne i certyfikaty), kody parowania Matter (`MT:...` i kody ręczne 11 albo 21 cyfr ze zgodną cyfrą kontrolną), ciągi szesnastkowe od 32 znaków (GUID i AuthKey SUPLA, klucz sieci Thread, PSKc, klucze) i długie ciągi base64 (klucze fabric).

**Przy zaznaczonym „Ukryj dane prywatne”** (domyślnie) łącznik zastępuje także:

| Dane | Zastąpienie |
| --- | --- |
| nazwa sieci Wi-Fi (bramki dla urządzeń Matter, kontrolera, pudełek) | `[sieć Wi-Fi]` |
| nazwa sieci Thread, `OpenThread-xxxx` | `[sieć Thread]` |
| serwer i e-mail konta SUPLA, inne adresy e-mail | `[serwer SUPLA]`, `[e-mail]` |
| nazwy kanałów, nazwy lokalne, etykiety i miejsca z urządzeń, nazwy pilotów | `[nazwa 1]`, `[nazwa 2]`... (ta sama nazwa - ten sam numer) |
| numery seryjne i identyfikatory egzemplarza urządzeń | `[nr seryjny 1]`... |
| adresy IEEE urządzeń Zigbee (także w postaci numeru węzła łącznika i końcówki `zb...` nazwy technicznej kanału) | `[IEEE 1]`... (ten sam adres - ten sam numer) |
| nazwa hosta, nazwy `.local`, końcówka nazwy pudełka radiowego (`m2s-radio-...`, „Matter2Supla Radio ...”) | `[host]`, `xxxxxx` |
| PAN ID, rozszerzony PAN ID, identyfikatory pudełek i inne identyfikatory 16-znakowe | `[PAN ID]`, `[id]`, `[id pudełka]` |
| skrócony identyfikator fabric Matter, odcisk tożsamości SUPLA | `[fabric]`, `[id]` |
| adresy IPv4 | zostają 2 pierwsze liczby (`192.168.x.x`); pętla zwrotna bez zmian |
| adresy IPv6 | `[adres IPv6]` |
| adresy MAC | zostają 3 pierwsze bajty (producent karty) |
| odciski certyfikatów | zostają 4 pierwsze bajty |

Ukrywanie działa na znanych wartościach i wzorcach - przejrzyj podgląd przed wysłaniem. Pobrany plik (pełny albo z ukrytymi danymi) zostaje u Ciebie, dopóki sam go komuś nie przekażesz; pełne dane zawierają adresy w sieci, nazwy i konto SUPLA.

**Podgląd na żywo z panelu:** każdy wiersz przechodzi przez to samo ukrywanie w łączniku (pseudonimy są stałe przez całą sesję), a przeglądarka dosyła nowe wiersze do usługi podglądu jak strona wgrywania - z tymi samymi limitami (wyżej). Sesja ma osobny tajny klucz nadawcy, który zostaje w karcie panelu. Panel jest pod innym adresem niż usługa, więc usługa zezwala na połączenia z innych stron (CORS `*`, bez ciasteczek) przy wysyłaniu fragmentów i kończeniu sesji, tak jak przy jednorazowych zgłoszeniach (`/api/diag`); dopisać do sesji może tylko ten, kto ma jej klucz. Odczyt podglądu nie jest dostępny dla skryptów innych stron - link otwiera się na stronie podglądu. Gdy usługa nie odpowiada, panel pokazuje komunikat „Usługa podglądu ... nie przyjęła połączenia” i kończy udostępnianie.

Strona `/dev` ma w polityce CSP jeden dodatkowy adres dla połączeń: `https://matter2supla.zjawa.tech` (pozostałe strony panelu łączą się tylko z samym panelem). Dzienniki do przejrzenia na miejscu są też w zakładce „Ustawienia” → „Logi”, a zrzut atrybutów - w poleceniu `m2s-bridge diagnostics`.
