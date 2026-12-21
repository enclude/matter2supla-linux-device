# Wykresy energii

„Energia” w panelu pokazuje moc i zużycie energii każdego kanału licznika (np. gniazdka IKEA GRILLPLATS). Historię zapisuje sam łącznik na dysku hosta, niezależnie od SUPLA Cloud.

[Licznik DTSU](dtsu.md) pokazuje moc trzech faz łącznie. Dodatnia oznacza pobór, ujemna oddawanie. Dla energii pobranej i oddanej zobaczysz osobne wykresy. Ich historia rozpoczyna się po dodaniu kanału i działa niezależnie od [wysyłania kWh do SUPLA](dtsu.md#energia-w-supla). Same bieżące wskazania sprawdzisz wcześniej w „Ustawienia” → „System”.

Na telefonie wybierz [„Menu”](panel.md#zakładki) → „Energia”.

![Zakładka „Energia”: moc z ostatnich 24 godzin i energia na godzinę (przykładowe dane)](../img/panel-energia.png)

**Stan sprawdzenia:** zapis historii, przeliczenia i API sprawdzone testami jednostkowymi, a zakładka - wyrenderowaniem panelu na przykładowych danych (zrzuty na tej stronie). Na Raspberry Pi z prawdziwymi gniazdkami jeszcze nie działało.

## Co widać

- **Licznik** - lista u góry; każdy kanał licznika SUPLA osobno. Przycisk „Wykres” w szczegółach licznika w zakładce „Kanały” otwiera od razu jego wykres.
- **Zakres** - „24 h” (ostatnie 24 godziny), „Dzień”, „Miesiąc”, „Rok”. Strzałki obok daty przechodzą do poprzedniego i następnego okresu.
- **Kafelki** - moc teraz, energia dziś i w tym miesiącu, suma wybranego okresu oraz stan licznika urządzenia w kWh.
- **Moc** (zakresy „24 h” i „Dzień”) - średnia co 5 minut; dla dni starszych niż 10 dni średnia co godzinę. Przerwa w linii oznacza, że urządzenie w tym czasie nie odpowiadało.
- **Energia** - słupki na godzinę („24 h”, „Dzień”), na dzień („Miesiąc”) albo na miesiąc („Rok”). Jaśniejszy słupek to bieżący, jeszcze niepełny okres.
- **Tabela** - te same liczby co na słupkach, z największą mocą w każdym okresie.

Najechanie na wykres (na telefonie dotknięcie) pokazuje dokładne wartości. Godziny i granice dni są w strefie czasowej łącznika (`TZ` w pliku `.env`, domyślnie `Europe/Warsaw`), także gdy panel otwierasz z innego kraju.

![Zakres „Miesiąc”: energia na dzień](../img/panel-energia-miesiac.png)

??? note "Zakładka „Energia” na telefonie"
    ![Zakładka „Energia” na telefonie](../img/panel-energia-telefon.png){ width="320" }

## Skąd są liczby

Energia pochodzi z licznika w urządzeniu (energia narastająco, klaster Matter ElectricalEnergyMeasurement albo pomiary energii urządzenia Zigbee). Łącznik co 10 sekund odczytuje bieżące pomiary i dopisuje przyrost licznika do właściwej godziny.

- **Reset licznika w urządzeniu** (np. po przywróceniu ustawień fabrycznych) - łącznik zauważa spadek i liczy dalej od zera. Historia zostaje.
- **Przerwa w odczytach** (urządzenie niedostępne, restart hosta) - energia zużyta w tym czasie trafia po powrocie urządzenia do godzin przerwy, rozłożona po równo. Po przerwie dłuższej niż 31 dni cały przyrost trafia do chwili powrotu.
- **Nieprawdopodobny skok** licznika (jakby przez cały czas szło ponad 25 kW) - łącznik go pomija i zapisuje ostrzeżenie w dzienniku.
- **Zamiana urządzenia pod kanałem** - historia należy do kanału SUPLA, więc wykres jest dalej ten sam, a nowe urządzenie liczy od swojego stanu licznika.

SUPLA Cloud prowadzi własną historię licznika; obie mogą się nieznacznie różnić, np. po przerwach w połączeniu.

## Jak długo trwa historia

| Dane | Okres przechowywania |
| --- | --- |
| moc co 5 minut (z kubełków minutowych) | 10 dni |
| energia i moc co godzinę | 2 lata |
| energia na dzień | bez limitu |

Łącznik trzyma dane w pliku `data/bridge/energy.db` (SQLite). Bieżące odczyty zbiera w pamięci i zapisuje na dysk paczką raz na 15 minut, więc w spoczynku prawie nie obciąża nośnika. Po awarii zasilania przepada najwyżej 15 minut mocy; energia z tego czasu wraca z licznika urządzenia jak przy przerwie w odczytach. Plik zajmuje około 2 MB na licznik i rośnie o kilkanaście kB na rok.

Historia jest w kopii zapasowej: `host/backup.sh` robi spójną kopię bazy przez działający łącznik (polecenie `energy-backup`), bez jego zatrzymywania.

## „Historia nie jest zapisywana na dysku”

Ten żółty komunikat znaczy, że łącznik nie może pisać do `data/bridge` i trzyma historię tylko w pamięci - zniknie przy restarcie. Zwykle katalog założył Docker jako `root`, np. po aktualizacji ze starszej wersji. Na hoście, w katalogu projektu:

```bash
sudo mkdir -p data/bridge && sudo chown 1000:1000 data/bridge && docker compose restart bridge
```
