"""Dekoder IZAR (Diehl/Sappel PRIOS) - wierny port sterownika `izar` z wmbusmeters.

Źródło: wmbusmeters (GPL-3.0-or-later), pliki src/driver_izar.cc i
src/manufacturer_specificities.cc (Jacek Tomasiak, Fredrik Öhrström, Vincent Privat).
Port zweryfikowany względem binarki wmbusmeters (tests/test_izar.py): testy z driver_izar.cc,
ramki testowe porównane z wynikiem wmbusmeters.

Wejście: telegram W-MBus BEZ bajtów CRC, od pola L (tak jak wypisuje rtl_wmbus i wmbusmeters),
np. 1344304C...  (pole L, C, M, A, CI, dane).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

PRIOS_DEFAULT_KEY1 = "39BC8A10E66D83F8"
PRIOS_DEFAULT_KEY2 = "51728910E66D83F8"

MANUFACTURER_DME = 0x11A5
MANUFACTURER_EWT = 0x16F4
MANUFACTURER_HYD = 0x2324
MANUFACTURER_SAP = 0x4C30
MANUFACTURER_SPL = 0x4E0C
DIEHL_MANUFACTURERS = {MANUFACTURER_DME, MANUFACTURER_EWT, MANUFACTURER_HYD, MANUFACTURER_SAP, MANUFACTURER_SPL}


def manufacturer_code(m: int) -> str:
    return "".join(chr(((m >> s) & 0x1F) + 64) for s in (10, 5, 0))


def u32(data: bytes, off: int, reverse: bool = False) -> int:
    b = data[off:off + 4]
    return int.from_bytes(b, "little" if reverse else "big")


def convert_key(hex_key: str) -> int:
    b = bytes.fromhex(hex_key)
    return u32(b, 0) ^ u32(b, 4)


def default_keys(confidentiality_key: Optional[bytes] = None) -> List[int]:
    if confidentiality_key:
        return [u32(confidentiality_key, 0) ^ u32(confidentiality_key, 4)]
    return [convert_key(PRIOS_DEFAULT_KEY1), convert_key(PRIOS_DEFAULT_KEY2)]


def frame_interpretation(frame: bytes) -> str:
    """detectDiehlFrameInterpretation()."""
    if len(frame) < 15:
        return "NA"
    c_field, m_field, ci = frame[1], frame[3] << 8 | frame[2], frame[10]
    tpl_cfg = frame[14] << 8 | frame[13]
    if m_field not in DIEHL_MANUFACTURERS or c_field not in (0x44, 0x46):
        return "NA"
    if ci == 0x71:
        return "REAL_DATA"
    if ci == 0x7A:
        return "REAL_DATA" if ((tpl_cfg >> 8) & 0x10) == 0x10 else "OMS"
    if 0xA0 <= ci <= 0xA7:
        return "SAP_PRIOS" if m_field == MANUFACTURER_SAP else "PRIOS"
    if ci == 0xB0:
        return "SAP_PRIOS_STD" if m_field == MANUFACTURER_SAP else "RESERVED"
    if 0xA8 <= ci <= 0xAF or 0xB4 <= ci <= 0xB7:
        return "RESERVED"
    if 0xB1 <= ci <= 0xB3:
        return "PRIOS_SCR"
    return "OMS"


def transform_address(frame: bytes) -> bytes:
    """transformDiehlAddress(): wmbusmeters poprawia pole A przed dalszą analizą."""
    fi = frame_interpretation(frame)
    f = bytearray(frame)
    if fi in ("PRIOS", "PRIOS_SCR", "REAL_DATA"):
        version, typ = f[4], f[5]
        f[4:8] = f[6:10]
        f[8], f[9] = version, typ
    elif fi == "SAP_PRIOS":
        f[8], f[9] = 0x00, 0x07  # bajt wersji to u IZAR część numeru; typ = wodomierz
    return bytes(f)


def decode_lfsr(origin: bytes, frame: bytes, key: int, check_byte: int = 0x4B) -> bytes:
    """decodeDiehlLfsr(..., HEADER_1_BYTE, 0x4B)."""
    if len(frame) < 15 or len(origin) < 10:
        return b""
    key ^= u32(origin, 2)
    key ^= u32(origin, 6)
    key ^= u32(frame, 10)
    key &= 0xFFFFFFFF
    out = bytearray()
    for i in range(len(frame) - 15):
        for _ in range(8):
            bit = ((key & 0x2) != 0) ^ ((key & 0x4) != 0) ^ ((key & 0x800) != 0) ^ ((key & 0x80000000) != 0)
            key = ((key << 1) | bit) & 0xFFFFFFFF
        out.append(frame[i + 15] ^ (key & 0xFF))
        if out[0] != check_byte:
            return b""
    return bytes(out)


@dataclass
class IzarReading:
    meter_id: str
    manufacturer: str
    total_m3: Optional[float] = None
    last_month_total_m3: Optional[float] = None
    last_month_measure_date: Optional[str] = None
    remaining_battery_life_y: Optional[float] = None
    transmit_period_s: Optional[int] = None
    current_alarms: str = ""
    previous_alarms: str = ""
    prefix: Optional[str] = None
    serial_number: Optional[str] = None
    manufacture_year: Optional[str] = None
    decoded_hex: str = ""
    error: str = ""
    extra: Dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.error and self.total_m3 is not None


def meter_id_of(telegram: bytes) -> str:
    """ID jak 'id' w wmbusmeters: bajty 4..7 (little endian) po korekcie pola A Diehla."""
    if len(telegram) < 8:
        return ""
    return transform_address(telegram)[4:8][::-1].hex() if len(telegram) >= 15 else telegram[4:8][::-1].hex()


def _alarms(frame: bytes):
    g = frame[11] >> 7
    leak_now, leak_prev, blocked = frame[12] >> 7, frame[12] >> 6 & 1, frame[12] >> 5 & 1
    f13 = frame[13]
    cur = [n for n, v in (("leakage", leak_now), ("meter_blocked", blocked), ("back_flow", f13 >> 7),
                          ("underflow", f13 >> 6 & 1), ("overflow", f13 >> 5 & 1), ("submarine", f13 >> 4 & 1),
                          ("sensor_fraud", f13 >> 3 & 1), ("mechanical_fraud", f13 >> 1 & 1)) if v]
    prev = [n for n, v in (("leakage", leak_prev), ("sensor_fraud", f13 >> 2 & 1),
                           ("mechanical_fraud", f13 & 1)) if v]
    current = ("general_alarm" if g else ",".join(cur)) if cur else "no_alarm"
    return current, (",".join(prev) if prev else "no_alarm")


def decode(telegram: bytes, confidentiality_key: Optional[bytes] = None) -> IzarReading:
    origin = bytes(telegram)
    m = origin[3] << 8 | origin[2] if len(origin) >= 4 else 0
    r = IzarReading(meter_id=meter_id_of(origin), manufacturer=manufacturer_code(m) if m else "")
    if len(origin) < 15:
        r.error = f"za krótki telegram ({len(origin)} B)"
        return r
    frame = transform_address(origin)
    content = b""
    for key in default_keys(confidentiality_key):
        content = decode_lfsr(origin, frame, key)
        if content:
            break
    r.decoded_hex = content.hex()
    if not content:
        r.error = "dekodowanie PRIOS nieudane (bajt kontrolny != 0x4B)"
        return r
    if len(content) < 5:
        r.error = f"za mało zdekodowanych danych ({len(content)} B)"
        return r

    if frame_interpretation(frame) == "SAP_PRIOS":
        digits = "%08d" % int(str((origin[7] & 0x03) << 24 | origin[6] << 16 | origin[5] << 8 | origin[4]))
        yy = int(digits[0:2])
        r.manufacture_year = str(1900 + yy if yy > 70 else 2000 + yy)
        r.serial_number = "%06d" % int(digits[2:])
        supplier = chr(64 + (((origin[9] & 0x0F) << 1) | (origin[8] >> 7)))
        mtype = chr(64 + ((origin[8] & 0x7C) >> 2))
        diameter = chr(64 + (((origin[8] & 0x03) << 3) | (origin[7] >> 5)))
        r.prefix = "%c%02d%c%c" % (supplier, yy, mtype, diameter)

    r.remaining_battery_life_y = (frame[12] & 0x1F) / 2.0
    r.transmit_period_s = 1 << ((frame[11] & 0x0F) + 2)
    r.total_m3 = u32(content, 1, True) / 1000.0
    if len(content) > 8:
        r.last_month_total_m3 = u32(content, 5, True) / 1000.0
    if len(content) > 10:
        y = ((content[10] & 0xF0) >> 1) + ((content[9] & 0xE0) >> 5)
        y += 1900 if y > 80 else 2000
        r.last_month_measure_date = "%d-%02d-%02d" % (y, (content[10] & 0xF) % 99, (content[9] & 0x1F) % 99)
    r.current_alarms, r.previous_alarms = _alarms(frame)
    return r
