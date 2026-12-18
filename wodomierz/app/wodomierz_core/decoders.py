"""Uniwersalne rozpoznawanie ramek W-MBus (telegram bez CRC, od pola L).

Kolejność:
  1. Diehl/Sappel PRIOS (CI 0xA0-0xA7)        -> sterownik izar (port wmbusmeters)
  2. OMS / EN 13757-3 (CI 0x7A, 0x72, 0x78)    -> nagłówek TPL; jeśli bez szyfrowania - rekordy DIF/VIF
                                                 (objętość m3, energia kWh/MJ, ...); szyfrowanie -> ZASZYFROWANA
  3. pozostałe                                  -> NIEROZPOZNANA (ramka jest zapisywana, nie odrzucana)
Każdy wynik zawiera ID, producenta, wersję, typ urządzenia, medium, wartość, jednostkę, sterownik i status.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from . import izar

OK, ENCRYPTED, UNKNOWN = "OK", "ZASZYFROWANA", "NIEROZPOZNANA"
MEDIA = {0x00: "inny", 0x01: "olej", 0x02: "energia el.", 0x03: "gaz", 0x04: "ciepło", 0x05: "para",
         0x06: "ciepła woda", 0x07: "woda", 0x08: "podzielnik ciepła", 0x09: "sprężone powietrze",
         0x0A: "chłodzenie", 0x0B: "chłodzenie", 0x0C: "ciepło", 0x0D: "ciepło/chłodzenie", 0x0E: "magistrala",
         0x15: "ciepła woda", 0x16: "zimna woda", 0x17: "woda (2 taryfy)", 0x18: "ciśnienie", 0x1A: "czujnik dymu",
         0x1B: "czujnik", 0x1C: "czujnik gazu", 0x25: "licznik pomocniczy", 0x28: "ścieki", 0x31: "konwerter OMS",
         0x37: "konwerter radiowy"}
_DATA_LEN = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 4, 6: 6, 7: 8, 8: 0, 9: 1, 0xA: 2, 0xB: 3, 0xC: 4, 0xE: 6}
_BCD = {0x9, 0xA, 0xB, 0xC, 0xE}


@dataclass
class DecodeResult:
    meter_id: str
    manufacturer: str
    version: int
    device_type: int
    media: str
    value: Optional[float] = None
    unit: str = ""
    driver: str = ""
    status: str = UNKNOWN
    detail: str = ""
    raw_hex: str = ""

    @property
    def has_value(self) -> bool:
        return self.status == OK and self.value is not None and self.value > 0


def header(t: bytes) -> Tuple[str, str, int, int]:
    """(id, producent, wersja, typ) - dla ramek Diehla po korekcie pola A, jak w wmbusmeters."""
    f = izar.transform_address(t) if len(t) >= 15 else t
    m = t[3] << 8 | t[2]
    return f[4:8][::-1].hex(), izar.manufacturer_code(m), f[8], f[9]


def _bcd(b: bytes) -> Optional[int]:
    v = 0
    for x in reversed(b):
        hi, lo = x >> 4, x & 0xF
        if hi > 9 or lo > 9:
            return None
        v = v * 100 + hi * 10 + lo
    return v


def _vif_unit(vif: int) -> Optional[Tuple[str, float]]:
    """Primarne VIF EN 13757-3: (jednostka, mnożnik) dla wielkości licznikowych."""
    v = vif & 0x7F
    if v <= 0x07:
        return "kWh", 10.0 ** ((v & 7) - 3) / 1000.0     # Wh * 10^(n-3) -> kWh
    if 0x08 <= v <= 0x0F:
        return "MJ", 10.0 ** ((v & 7)) / 1e6               # J * 10^n -> MJ
    if 0x10 <= v <= 0x17:
        return "m³", 10.0 ** ((v & 7) - 6)
    if 0x18 <= v <= 0x1F:
        return "kg", 10.0 ** ((v & 7) - 3)
    return None


def parse_records(d: bytes, pos: int) -> Optional[Tuple[float, str]]:
    """Pierwszy rekord bieżący (storage 0) z wielkością licznikową -> (wartość, jednostka)."""
    while pos + 1 < len(d):
        dif = d[pos]
        if dif in (0x2F,):            # wypełnienie
            pos += 1
            continue
        if dif in (0x0F, 0x1F):       # dane producenta - koniec rekordów standardowych
            return None
        data_code, storage0 = dif & 0x0F, (dif & 0x40) == 0
        pos += 1
        while dif & 0x80 and pos < len(d):   # DIFE
            dif = d[pos]
            storage0 = storage0 and (dif & 0x0F) == 0
            pos += 1
        if pos >= len(d):
            return None
        vif = d[pos]
        pos += 1
        first = vif
        while vif & 0x80 and pos < len(d):   # VIFE
            vif = d[pos]
            pos += 1
        ln = _DATA_LEN.get(data_code)
        if ln is None or pos + ln > len(d):
            return None
        raw = d[pos:pos + ln]
        pos += ln
        u = _vif_unit(first) if (first & 0x7F) != 0x7D else None
        if u and storage0 and ln:
            n = _bcd(raw) if data_code in _BCD else int.from_bytes(raw, "little")
            if n is None:
                return None
            return round(n * u[1], 6), u[0]
    return None


def decode_any(t: bytes) -> DecodeResult:
    t = bytes(t)
    if len(t) < 11:
        return DecodeResult("", "", 0, 0, "", status=UNKNOWN, detail=f"za krótka ramka ({len(t)} B)", raw_hex=t.hex().upper())
    mid, man, ver, typ = header(t)
    r = DecodeResult(mid, man, ver, typ, MEDIA.get(typ, f"typ 0x{typ:02X}"), raw_hex=t.hex().upper())
    ci = t[10]
    fi = izar.frame_interpretation(t)
    if fi in ("SAP_PRIOS", "PRIOS"):
        z = izar.decode(t)
        r.driver = "izar"
        if z.ok:
            r.value, r.unit, r.status = z.total_m3, "m³", OK
            r.detail = f"bateria {z.remaining_battery_life_y} lat, alarmy {z.current_alarms}"
        else:
            r.status, r.detail = UNKNOWN, f"izar: {z.error}"
        return r
    if ci in (0x7A, 0x72, 0x78):
        if ci == 0x7A and len(t) >= 15:
            cfg, pos = t[13] | t[14] << 8, 15
        elif ci == 0x72 and len(t) >= 23:
            cfg, pos = t[21] | t[22] << 8, 23
        elif ci == 0x78:
            cfg, pos = 0, 11
        else:
            r.detail = "niepełny nagłówek TPL"
            return r
        mode = (cfg >> 8) & 0x1F
        r.driver = "oms"
        if mode:
            r.status = ENCRYPTED
            r.detail = f"szyfrowanie tryb {mode}" + (" (AES-128-CBC, wymaga klucza)" if mode == 5 else "")
            return r
        v = parse_records(t, pos)
        if v:
            r.value, r.unit, r.status = v[0], v[1], OK
        else:
            r.detail = "brak rekordu licznikowego"
        return r
    r.detail = f"nieobsługiwane pole CI 0x{ci:02X}"
    return r
