"""Syntetyczne ramki IZAR (PRIOS) dla testów - zmyślone numery liczników i stany, żadnych danych prawdziwych
liczników. Szyfr PRIOS to strumień LFSR (XOR), więc ta sama procedura szyfruje i odszyfrowuje."""
from wodomierz_core import izar

# szablon: nagłówek SAP PRIOS (L, C, M=SAP, A, CI=A0..); pole A i stan nadpisywane poniżej
_TEMPLATE = bytes.fromhex("1344304C" "00000000" "9801" "A001130013" "000000000000")


def _keystream(origin: bytes, frame: bytes, key: int, n: int) -> bytes:
    key ^= izar.u32(origin, 2)
    key ^= izar.u32(origin, 6)
    key ^= izar.u32(frame, 10)
    key &= 0xFFFFFFFF
    out = bytearray()
    for _ in range(n):
        for _ in range(8):
            bit = ((key & 0x2) != 0) ^ ((key & 0x4) != 0) ^ ((key & 0x800) != 0) ^ ((key & 0x80000000) != 0)
            key = ((key << 1) | bit) & 0xFFFFFFFF
        out.append(key & 0xFF)
    return bytes(out)


def make_frame(meter_id: str, m3: float) -> str:
    """Telegram (hex) licznika `meter_id` (8 znaków hex) ze stanem `m3`, jak wypisuje go rtl_wmbus."""
    origin = bytearray(_TEMPLATE)
    origin[4:8] = bytes.fromhex(meter_id)[::-1]
    frame = izar.transform_address(bytes(origin))
    plain = bytearray(len(origin) - 15)
    plain[0] = 0x4B
    plain[1:5] = int(round(m3 * 1000)).to_bytes(4, "little")
    key = izar.default_keys(None)[0]
    ks = _keystream(bytes(origin), frame, key, len(plain))
    origin[15:] = bytes(p ^ k for p, k in zip(plain, ks))
    return bytes(origin).hex()


def line(meter_id: str, m3: float, rssi: int = 40) -> str:
    return f"T1;1;1;2026-12-18 10:00:00.000000;{rssi};50;{meter_id.upper()};0x{make_frame(meter_id, m3)}"
