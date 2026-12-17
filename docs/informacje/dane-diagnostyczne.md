# Dane diagnostyczne

Strona wgrywania (<https://matter2supla.zjawa.tech>) pozwala wysłać autorom zapis konsoli płytki albo udostępnić go na żywo. Ta strona opisuje, co dokładnie wychodzi z przeglądarki, gdzie trafia i jak długo jest przechowywane.

## Kiedy coś jest wysyłane

Tylko po kliknięciu jednego z przycisków i potwierdzeniu w okienku:

- **„Wyślij do nas”** (zakładka „Konsola”, strona `/dev`) - jednorazowe zgłoszenie z zapisem konsoli,
- **„Wyślij zestaw do nas”** (strona `/dev`) - zestaw diagnostyczny pudełka radiowego: odpowiedzi na polecenia tylko do odczytu (`status`, w pudełku Thread także stan sieci, liczniki radia, tabele sąsiadów, dane sieci i adresy),
- **„Udostępnij podgląd na żywo”** - zapis konsoli przesyłany co ok. 1,5 s do czasu zakończenia udostępniania.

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

## Panel bramki

Panel bramki na Linuksie nie wysyła dziś niczego autorom. Dziennik łącznika i zrzut atrybutów urządzeń są w panelu (zakładki „Logi” i „Kanały”) i w poleceniu `m2s-bridge diagnostics` - można je pobrać i przesłać samodzielnie.
