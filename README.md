# Wodomierz – dodatki Home Assistant

[![Dodaj repozytorium do Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FGoz0%2Fwodomierz-ha)

| Dodatek | Opis |
|---|---|
| [**Wodomierz**](wodomierz/) | Odczyt wodomierzy Wireless M-Bus (Diehl/Sappel IZAR, T1) odbiornikiem RTL-SDR. Encje MQTT: stan licznika [m³], sygnał, zasięg [%], poziom sygnału, odstęp i czas ostatniej ramki. |

## Instalacja

1. **Ustawienia → Dodatki → Sklep z dodatkami → ⋮ → Repozytoria** → dodaj
   `https://github.com/Goz0/wodomierz-ha` (albo kliknij przycisk powyżej).
2. Zainstaluj **Wodomierz**, wpisz numer licznika w konfiguracji i uruchom.

Sprawdzony sprzęt: odbiornik **RTL-SDR RTL2832U z tunerem Fitipower FC0013** (USB `0bda:2838`) i wodomierz
**Diehl Metering (Sappel) z nadajnikiem IZAR** (W-MBus T1, sterownik `izar`), Home Assistant OS w Proxmox.

Wcześniej licznik był odczytywany dodatkiem wmbusmeters, ale jego dekoder `izar` nie odczytywał prawidłowo
ramek tego licznika – stąd własny dekoder w tym dodatku.

Wymagane: odbiornik RTL-SDR (RTL2832U) podłączony do komputera z Home Assistant OS (amd64 lub aarch64),
dodatek **Mosquitto broker** i integracja **MQTT**. Instrukcja: [wodomierz/DOCS.md](wodomierz/DOCS.md).

Autor: Krzysztof Woźny · licencja GPL-3.0-or-later (dekoder IZAR na podstawie wmbusmeters).

## Dla programisty

```
pip install pytest paho-mqtt
python -m pytest tests          # testy bez sprzętu (ramki testowe są syntetyczne)
```
