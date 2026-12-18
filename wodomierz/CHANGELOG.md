# Zmiany

## 1.0.1 – 2026-12-18

- MQTT discovery: `default_entity_id` zamiast wycofanego w Home Assistant `object_id` (encje tworzone poprawnie w nowych wersjach HA).
- Log: wyraźna informacja, gdy lista liczników jest pusta albo licznik nie ma odczytanego stanu.

## 1.0.0 – 2026-12-18

- Pierwsza wersja: odbiór W-MBus T1 przez RTL-SDR (rtl_sdr | rtl_wmbus -s, 868,625 MHz), dekoder IZAR,
  encje MQTT: stan licznika, sygnał, zasięg, poziom sygnału, odstęp ramek, ostatnia ramka, liczba ramek;
  urządzenie odbiornika ze stanem i listą słyszanych liczników. Nazwy encji PL/EN.
