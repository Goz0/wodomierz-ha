# Wodomierz – dodatek Home Assistant

Odczyt wodomierzy **Wireless M-Bus (T1)** – przede wszystkim **Diehl / Sappel IZAR** – odbiornikiem
**RTL-SDR** podłączonym do komputera z Home Assistant. Dodatek tworzy encje przez **MQTT** (automatycznie,
MQTT discovery): stan licznika i informacje o odbiorze, jak w programie Wodomierz na Windows.

Autor: **Krzysztof Woźny**.

## Encje (dla każdego licznika)

| Encja | Opis |
|---|---|
| **Stan licznika** | m³, klasa „woda” – nadaje się do panelu **Energia → Zużycie wody** |
| **Sygnał licznika** | włączony, gdy ramki z licznika docierają; wyłączony po dłuższej ciszy (3 × odstęp ramek, min. 2 min) albo przy problemie z odbiornikiem |
| **Zasięg** | % ramek odebranych z ostatnich ~4–5 minut (ile licznik nadał wg zmierzonego odstępu, a ile dotarło) – najpewniejsza miara, czy odbiornik jest w zasięgu |
| **Poziom sygnału** | liczba z rtl_wmbus (PACKET_RSSI) dla ostatniej ramki – wartość względna, **nie dBm**; im wyższa, tym silniejszy sygnał – do porównywania miejsc ustawienia anteny |
| **Odstęp ramek** | co ile sekund licznik nadaje (zmierzone; IZAR zwykle ok. 9 s) |
| **Ostatnia ramka** | czas ostatniej odebranej ramki |
| **Liczba ramek** | ramki odebrane od uruchomienia dodatku |

Urządzenie **Wodomierz – odbiornik**: **Stan odbiornika** (`listening` / `error` / `restarting`) i
**Słyszane liczniki** – liczba liczników w zasięgu, a w atrybutach ich numery, producent, ostatni stan
i poziom sygnału (stąd wziąć numer do ustawień).

## Dlaczego powstał ten dodatek

Licznik był wcześniej odczytywany dodatkiem **wmbusmeters** w Home Assistant. Ramki z licznika docierały,
ale w tej konfiguracji **dekoder `izar` nie odczytywał ich prawidłowo** (z doświadczenia autora, 2026).
Dodatek Wodomierz ma własny dekoder ramek IZAR, sprawdzony na ramkach tego licznika, oraz dodatkowe
informacje o odbiorze: sygnał, zasięg i poziom sygnału.

Dodatek nie wymaga wmbusmeters – oba nie mogą jednocześnie korzystać z tego samego odbiornika.

## Sprawdzony sprzęt

Dodatek powstał i jest używany z takim zestawem:

| | |
|---|---|
| **Odbiornik USB** | RTL-SDR na układzie **Realtek RTL2832U** z tunerem **Fitipower FC0013** (popularny tani odbiornik DVB-T w formie „pendrive'a”); identyfikator USB `0bda:2838` (Realtek RTL2838UHIDIR) |
| **Licznik** | wodomierz **Diehl Metering (Sappel)** z nadajnikiem radiowym **IZAR** – Wireless M-Bus, tryb **T1** (868,95 MHz), protokół PRIOS bez klucza AES; w Home Assistant / wmbusmeters sterownik `izar`; nadaje co ok. **9 s** |
| **Home Assistant** | Home Assistant OS w maszynie wirtualnej **Proxmox** (amd64), odbiornik przekazany do maszyny przez *Hardware → Add → USB Device* |

Uwagi do tunera **FC0013**: działa poprawnie na 868 MHz z biblioteką **librtlsdr 2.0.x** (steve-m/osmocom) –
tę samą wersję kompiluje dodatek. Starsze wersje biblioteki (0.9.x) dawały z FC0013 wyraźnie mniejszy zasięg.
Inne odbiorniki RTL2832U (np. z tunerem R820T/R828D, RTL-SDR Blog V3/V4) też powinny działać – nie były
testowane.

## Instalacja

1. Zainstaluj i uruchom dodatek **Mosquitto broker** oraz integrację **MQTT** (jeśli jeszcze ich nie masz).
2. **Ustawienia → Dodatki → Sklep z dodatkami → ⋮ → Repozytoria** → dodaj
   `https://github.com/Goz0/wodomierz-ha`.
3. Odśwież sklep, zainstaluj **Wodomierz** (pierwsza instalacja trwa kilka minut – dodatek kompiluje
   librtlsdr i rtl_wmbus).
4. **Zatrzymaj dodatek wmbusmeters**, jeśli używa tego samego odbiornika (jeden odbiornik = jeden program).
5. W zakładce **Konfiguracja** wpisz numer swojego licznika w **Liczniki** (8 znaków z naklejki).
6. Uruchom dodatek i otwórz **Log**: powinno pojawić się `Licznik XXXXXXXX: pierwszy odczyt …`.

Nie znasz numeru? Uruchom dodatek z pustą listą – po kilku minutach log pokaże
`Słyszane liczniki: …`, a encja **Słyszane liczniki** – ich listę.

## Ustawienia

| Opcja | Domyślnie | Opis |
|---|---|---|
| `meters` | pusta | numery liczników do odczytu |
| `all_meters` | `false` | encje dla wszystkich słyszanych liczników (także sąsiadów) |
| `frequency_mhz` | `868.625` | strojenie rtl_sdr; `rtl_wmbus -s` słucha kanału T1 868,95 MHz (jak dodatek wmbusmeters) |
| `gain` | `40` | wzmocnienie rtl_sdr |
| `ppm` | `0` | korekta częstotliwości odbiornika |
| `device_index` | `0` | który odbiornik RTL-SDR (gdy jest kilka) |
| `publish_interval` | `30` | co ile sekund odświeżać zasięg i sygnał |
| `language` | `pl` | język nazw encji (`pl` / `en`) |
| `log_level` | `info` | poziom logu |

## Rozwiązywanie problemów

- **`usb_claim_interface error` / „odbiornik zajęty”** – odbiornika używa inny dodatek (wmbusmeters,
  rtl_433) albo jest podłączony do innego komputera.
- **Brak odbiornika w logu („No supported devices”)** – Ustawienia → System → Sprzęt → ⋮ → Cały sprzęt:
  szukaj `RTL2838` / `0bda:2838`; przełóż do innego portu USB (najlepiej przez krótki przedłużacz);
  w maszynie wirtualnej przekaż urządzenie USB do HA.
- **Zasięg poniżej 75%** – przybliż odbiornik lub antenę do licznika, odsuń od komputera i zasilaczy.
- **Licznik słyszany, ale bez encji** – licznik zaszyfrowany kluczem AES albo innego typu niż obsługiwany
  (dodatek tworzy encje dla liczników z odczytanym stanem).

## Dane i prywatność

Dodatek nie wysyła niczego poza Twój Home Assistant: odczyty trafiają tylko do Twojego brokera MQTT.
Repozytorium zawiera wyłącznie kod – bez numerów liczników i odczytów.

## Licencje

Dekoder IZAR to port sterownika `izar` z [wmbusmeters](https://github.com/wmbusmeters/wmbusmeters)
(GPL-3.0-or-later). librtlsdr (GPL-2.0-or-later), rtl-wmbus (BSD-2-Clause) – kompilowane ze źródeł przy
instalacji dodatku. Kod dodatku: GPL-3.0-or-later.
