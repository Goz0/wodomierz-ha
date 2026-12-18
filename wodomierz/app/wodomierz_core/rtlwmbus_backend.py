"""Odbiór W-MBus tym samym łańcuchem co Home Assistant / wmbusmeters:

    rtl_sdr -d 0 -f 868.625M -g 40 -s 1600000 - | rtl_wmbus -s

rtl_sdr.exe  - z tej samej zweryfikowanej kompilacji librtlsdr v0.9.0 co deps/rtl-sdr/librtlsdr.dll
rtl_wmbus.exe - xaelsouth/rtl-wmbus 1.1.0 skompilowany dla Windows x64 (deps/rtl-wmbus/SOURCE.md)

Strumień IQ płynie między procesami jako surowe bajty (potok systemowy, bez dekodowania tekstu).
Tekst czytamy tylko z wyjścia rtl_wmbus (linie "T1;1;1;...;0x<hex>") i komunikatów rtl_sdr na
stderr - zawsze jako bajty dekodowane UTF-8 z errors='replace'.
Uwaga (sprawdzone na sprzęcie): na Windows rtl_sdr buforuje stderr przy przekierowaniu do potoku,
więc jego komunikaty mogą nie pojawiać się na bieżąco, choć próbki IQ płyną normalnie.

Parser linii to port checkRTLWMBUSFrame() z wmbusmeters (src/wmbus_rtlwmbus.cc):
akceptowane są tylko linie T1/C1/S1 z CRC_OK=1 i 3OUTOF6_OK=1.
"""
from __future__ import annotations

import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Union

from . import paths

log = logging.getLogger(__name__)
EXE = ".exe" if os.name == "nt" else ""


class BackendError(RuntimeError):
    pass


# ---------------------------------------------------------------- narzędzia
def tool_dirs(name: str) -> List[Path]:
    a = paths.app_dir()
    sub = {"rtl_sdr": "rtl-sdr", "rtl_wmbus": "rtl-wmbus"}[name]
    return [a / "deps" / sub, a / "_internal" / "deps" / sub, a / "deps", a]


def find_tool(name: str) -> Optional[Path]:
    env = os.environ.get(f"OW_{name.upper()}")
    if env and Path(env).is_file():
        return Path(env)
    for d in tool_dirs(name):
        p = d / (name + EXE)
        if p.is_file():
            return p
    w = shutil.which(name)
    return Path(w) if w else None


_logged_tools: set = set()


def log_rtl_sdr_library(exe: Optional[Path]) -> None:
    """Raz na proces: która librtlsdr faktycznie obsługuje rtl_sdr.exe (DLL obok exe albo kod wkompilowany)."""
    if not exe or str(exe) in _logged_tools:
        return
    _logged_tools.add(str(exe))
    try:
        from . import native_info
        from .rtl_receiver import pe_info
        info = pe_info(exe)
        uses_dll = bool(info and any(i.lower() == "librtlsdr.dll" for i in info.imports))
        lib = native_info.rtl_sdr_library(exe) if uses_dll else Path(exe)
        if uses_dll and lib is None:
            log.error("rtl_sdr: %s wymaga librtlsdr.dll w tym samym folderze - brak pliku", exe)
            return
        native_info.log_library(lib, None, f"librtlsdr dla rtl_sdr ({'DLL obok exe' if uses_dll else 'wkompilowana'})")
    except Exception as e:  # noqa: BLE001
        log.debug("Opis biblioteki rtl_sdr niedostępny: %s", e)


# ---------------------------------------------------------------- próbkowanie
# Sprawdzone: librtlsdr (RTL2832U) przyjmuje 225001-300000 i 900001-3200000 S/s; dekoder rtl_wmbus
# (decymacja do ~800 kHz, -d N) poprawnie odbierał ramkę T1 przy wartościach oznaczonych jako dostępne.
SAMPLE_RATES = {  # S/s: (decymacja rtl_wmbus -d, dostępne, powód niedostępności)
    250_000: (1, False, "dekoder rtl_wmbus nie odbiera (za mało próbek na symbol T1)"),
    500_000: (1, False, "nieobsługiwane przez RTL2832U/librtlsdr (dozwolone 225-300 kS/s i 900-3200 kS/s)"),
    1_000_000: (1, True, ""),
    1_024_000: (1, True, ""),          # wartość z konfiguracji SDR++ użytkownika; dekoder odebrał 5/5
    1_600_000: (2, True, ""),
    2_000_000: (2, True, ""),
    2_400_000: (3, True, ""),
}
DEFAULT_SAMPLE_RATE = 1_600_000


def decimation_for(sample_rate: int) -> int:
    return SAMPLE_RATES.get(int(sample_rate), (max(1, round(sample_rate / 800_000)), False, ""))[0]


def supported_sample_rate(sample_rate: int) -> bool:
    return bool(SAMPLE_RATES.get(int(sample_rate), (0, False, ""))[1])


# ---------------------------------------------------------------- protokół (tryb W-MBus)
# rtl_wmbus 1.1.0 nie ma przełącznika "tryb": ma dwa łańcuchy dekodera - T1/C1 (wspólny; C1 rozpoznawany po
# słowie synchronizacji, linia wyjścia "C1;...") i S1. "-p S" wyłącza łańcuch S1, "-p T" wyłącza T1/C1.
# Rozróżnienie T1 / C1 - filtrowanie linii wyjściowych po prefiksie. T2 - brak dekodera w rtl_wmbus.
PROTOCOLS = {  # nazwa: (opcje rtl_wmbus, przyjmowane tryby z wyjścia, częstotliwość kanału [Hz], dostępny, opis)
    "T1-HA": (["-s"], {"T1", "C1", "S1"}, 868_625_000, True,
              "T1 jak w Home Assistant - strojenie 868.625 MHz + rtl_wmbus -s (T1 868.950 przez przesunięcie "
              "+325 kHz, S1 868.300 przez -325 kHz); Sample Rate 1.6 lub 2.4 MS/s (domyślny)"),
    "T1": (["-p", "S"], {"T1"}, 868_950_000, True, "T1 - 868.950 MHz, 100 kcps"),
    "C1": (["-p", "S"], {"C1"}, 868_950_000, True, "C1 - 868.950 MHz, 100 kcps"),
    "T1+C1": (["-p", "S"], {"T1", "C1"}, 868_950_000, True, "T1 i C1 jednocześnie - 868.950 MHz"),
    "S1": (["-p", "T"], {"S1"}, 868_300_000, True, "S1 - 868.300 MHz, 32.768 kcps (wymaga strojenia na 868.300)"),
    "T2": ([], set(), 868_950_000, False, "T2 - nieobsługiwany przez dekoder rtl_wmbus"),
}
DEFAULT_PROTOCOL = "T1-HA"


def explain_wmbus_options(opts: List[str]) -> str:
    """Opis opcji rtl_wmbus 1.1.0 wg `rtl_wmbus -h` i rtl_wmbus.c:
    -p S wyłącza łańcuch S1 (zostaje T1/C1), -p T wyłącza T1/C1 (zostaje S1),
    -d N to decymacja (nie numer urządzenia; urządzenie wybiera rtl_sdr -d)."""
    parts = []
    if "-s" in opts:
        parts.append("-s: odbiór jak w Home Assistant - strojenie 868.625 MHz, dekoder przesuwa +325 kHz na T1/C1 "
                     "(868.950) i -325 kHz na S1 (868.300)")
    elif "-p" in opts and opts.index("-p") + 1 < len(opts):
        v = opts[opts.index("-p") + 1].upper()
        parts.append({"S": "-p S: wyłączony dekoder S1, aktywny dekoder T1/C1",
                      "T": "-p T: wyłączony dekoder T1/C1, aktywny dekoder S1"}.get(v, f"-p {v}"))
    else:
        parts.append("bez -p: aktywne dekodery T1/C1 i S1")
    d = opts[opts.index("-d") + 1] if "-d" in opts and opts.index("-d") + 1 < len(opts) else "2"
    parts.append(f"-d {d}: współczynnik decymacji dobrany do Sample Rate"
                 f"{'' if '-d' in opts else ' (domyślny)'}, nie numer urządzenia")
    return "; ".join(parts)


def protocol_frequency(protocol: str) -> int:
    """Częstotliwość strojenia rtl_sdr dla protokołu (dla T1-HA: 868.625 MHz, kanał T1 = +325 kHz)."""
    return PROTOCOLS.get(protocol, PROTOCOLS[DEFAULT_PROTOCOL])[2]


def protocol_sample_rate_ok(protocol: str, sample_rate: int) -> bool:
    """rtl_wmbus -s wymaga Sample Rate będącego wielokrotnością 800 kHz (1.6 / 2.4 MS/s)."""
    if "-s" in PROTOCOLS.get(protocol, PROTOCOLS[DEFAULT_PROTOCOL])[0]:
        return int(sample_rate) % 800_000 == 0
    return True


# ---------------------------------------------------------------- parametry
@dataclass
class ReceiverParams:
    tuner_frequency_hz: int = 868_625_000
    sample_rate: int = 1_600_000
    gain: Union[float, str] = 40.0          # jak "rtl_sdr -g 40" w HA; "auto" = bez -g
    ppm: int = 0
    device_index: int = 0
    rtl_wmbus_options: List[str] = field(default_factory=lambda: ["-s"])
    protocol: str = DEFAULT_PROTOCOL       # T1 / C1 / T1+C1 / S1 - przekazywany do rtl_wmbus (-p) + filtr wyjścia

    @property
    def accepted_modes(self) -> set:
        return PROTOCOLS.get(self.protocol, PROTOCOLS[DEFAULT_PROTOCOL])[1]

    def validate(self) -> None:
        pr = PROTOCOLS.get(self.protocol)
        if pr is None or not pr[3]:
            raise BackendError(f"Protokół {self.protocol} nie jest obsługiwany: "
                               f"{pr[4] if pr else 'nieznany'}.")
        eff = self.wmbus_options()
        if "-s" in self.rtl_wmbus_options and self.protocol not in ("T1", "C1", "T1+C1", "T1-HA"):
            raise BackendError("Tryb rtl_wmbus -s (868.625 MHz) dotyczy kanału T1/C1.")
        if not supported_sample_rate(self.sample_rate):
            reason = SAMPLE_RATES.get(int(self.sample_rate), (0, False, "wartość spoza listy"))[2]
            raise BackendError(f"Próbkowanie {self.sample_rate} S/s nie jest obsługiwane: {reason}.")
        if "-s" in eff and self.sample_rate % 800_000:
            raise BackendError("rtl_wmbus -s (868.650 MHz) wymaga próbkowania będącego wielokrotnością 800 kHz "
                               "(1.6 lub 2.4 MS/s).")
        if "-s" in eff and not 868_500_000 <= self.tuner_frequency_hz <= 868_700_000:
            # rtl_wmbus -s przesuwa o +/-325 kHz; poza tym zakresem kanał T1 868.95 wypada poza filtr
            raise BackendError("rtl_wmbus -s wymaga strojenia rtl_sdr w pobliżu 868.625 MHz (868.500-868.700).")

    def rtl_sdr_args(self, exe: Path) -> List[str]:
        a = [str(exe), "-d", str(self.device_index), "-f", str(int(self.tuner_frequency_hz)),
             "-s", str(int(self.sample_rate))]
        if self.gain not in ("auto", None, 0, "0"):
            a += ["-g", f"{float(self.gain):g}"]
        if self.ppm:
            a += ["-p", str(int(self.ppm))]
        return a + ["-"]

    def wmbus_options(self) -> List[str]:
        opts = list(self.rtl_wmbus_options)
        if "-p" not in opts:  # wybór protokołu przekazany do procesu dekodera
            opts += [o for o in PROTOCOLS.get(self.protocol, PROTOCOLS[DEFAULT_PROTOCOL])[0] if o not in opts]
        d = decimation_for(self.sample_rate)
        if d != 2 and "-d" not in opts:  # 2 = domyślna decymacja rtl_wmbus (1.6 MS/s)
            opts += ["-d", str(d)]
        return opts

    def rtl_wmbus_args(self, exe: Path) -> List[str]:
        return [str(exe)] + self.wmbus_options()

    def command_line(self) -> str:
        sdr = " ".join(self.rtl_sdr_args(Path("rtl_sdr"))[1:])
        return f"rtl_sdr {sdr} | rtl_wmbus {' '.join(self.wmbus_options())}"

    def t1_channel_hz(self) -> int:
        """Częstotliwość, na której faktycznie słuchamy T1/C1."""
        return self.tuner_frequency_hz + (325_000 if "-s" in self.wmbus_options() else 0)


# ---------------------------------------------------------------- parser linii rtl_wmbus
@dataclass
class RtlWmbusTelegram:
    mode: str
    crc_ok: bool
    ok_3of6: bool
    timestamp: str
    rssi: Optional[float]
    hex: str
    line: str

    @property
    def data(self) -> bytes:
        return bytes.fromhex(self.hex)


_HEXRE = re.compile(r"0x([0-9a-fA-F]+)")


def parse_rtlwmbus_line(line: str) -> List[RtlWmbusTelegram]:
    """Linia z rtl_wmbus -> telegramy. Linie tekstowe (komunikaty) -> []. Błędne CRC/3z6 -> [] (jak wmbusmeters)."""
    s = line.strip()
    if len(s) < 10:
        return []
    if not s.startswith("0x"):
        if s[:2] not in ("T1", "C1", "S1"):
            return []
        parts = s.split(";")
        if len(parts) < 8 or parts[1] != "1" or parts[2] != "1":
            return []
        mode, ts = parts[0], parts[3]
        try:
            rssi = float(parts[4]) if len(parts[4]) < 5 else None
        except ValueError:
            rssi = None
        rest = ";".join(parts[7:])
    else:
        mode, ts, rssi, rest = "?", "", None, s
    out = []
    for h in _HEXRE.findall(rest):
        if len(h) % 2:
            h = h[:-1]  # wmbusmeters: nieparzysta liczba znaków -> obetnij ostatni
        b = bytearray.fromhex(h)
        if b and b[0] != len(b) - 1:  # wmbusmeters: "dll_len adjusted"
            b[0] = (len(b) - 1) & 0xFF
        out.append(RtlWmbusTelegram(mode, True, True, ts, rssi, bytes(b).hex().upper(), s))
    return out


# ---------------------------------------------------------------- stan rtl_sdr (z komunikatów stderr)
_STATUS = [
    ("tuner", re.compile(r"Found (.+?) tuner")),
    ("device", re.compile(r"Using device \d+: (.+)")),
    ("sample_rate", re.compile(r"Sampling at (\d+) S/s")),
    ("tuned", re.compile(r"Tuned to ([\d.]+) (MHz|Hz)")),
    ("gain", re.compile(r"Tuner gain set to (automatic|[-\d.]+ dB)")),
    ("ppm", re.compile(r"Tuner error set to (-?\d+) ppm")),
    ("reading", re.compile(r"Reading samples in (a?sync) mode")),
]
_FATAL = re.compile(r"No supported devices found|Failed to open rtlsdr|usb_claim_interface error|"
                    r"No supported tuner found|Short write|samples lost", re.I)


@dataclass
class SdrStatus:
    values: dict = field(default_factory=dict)
    lines: List[str] = field(default_factory=list)

    def feed(self, line: str) -> Optional[str]:
        self.lines.append(line)
        for k, rx in _STATUS:
            m = rx.search(line)
            if m:
                self.values[k] = m.group(1) if k != "tuned" else f"{m.group(1)} {m.group(2)}"
        return line if _FATAL.search(line) else None


# ---------------------------------------------------------------- uruchomienie łańcucha
@dataclass
class Event:
    kind: str            # "telegram" | "bad" | "other_mode" | "sdr" | "wmbus" | "error" | "exit"
    text: str = ""
    telegram: Optional[RtlWmbusTelegram] = None
    t: float = field(default_factory=time.monotonic)


class RtlWmbusPipeline:
    def __init__(self, params: ReceiverParams, rtl_sdr: Optional[Path] = None, rtl_wmbus: Optional[Path] = None,
                 source_cmd: Optional[List[str]] = None):
        """source_cmd: zamiast rtl_sdr dowolne polecenie wypisujące IQ na stdout (testy bez sprzętu)."""
        self.p = params
        self.rtl_sdr = rtl_sdr or find_tool("rtl_sdr")
        self.rtl_wmbus = rtl_wmbus or find_tool("rtl_wmbus")
        self.source_cmd = source_cmd
        self.events: "queue.Queue[Event]" = queue.Queue()
        self.status = SdrStatus()
        self._procs: List[subprocess.Popen] = []
        self._threads: List[threading.Thread] = []

    def start(self) -> None:
        self.p.validate()
        if self.source_cmd is None and not self.rtl_sdr:
            raise BackendError("Brak rtl_sdr" + EXE + " (oczekiwany w deps\\rtl-sdr\\).")
        if not self.rtl_wmbus:
            raise BackendError("Brak rtl_wmbus" + EXE + " (oczekiwany w deps\\rtl-wmbus\\).")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        src = self.source_cmd or self.p.rtl_sdr_args(self.rtl_sdr)
        log.info("Łańcuch odbioru: %s | %s", " ".join(src), " ".join(self.p.rtl_wmbus_args(self.rtl_wmbus)))
        if self.source_cmd is None:
            log_rtl_sdr_library(self.rtl_sdr)
        try:
            p1 = subprocess.Popen(src, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  creationflags=flags, bufsize=0)
            p2 = subprocess.Popen(self.p.rtl_wmbus_args(self.rtl_wmbus), stdin=p1.stdout, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, creationflags=flags, bufsize=0)
        except OSError as e:
            self.stop()
            raise BackendError(f"Nie można uruchomić łańcucha odbioru: {e}") from e
        p1.stdout.close()  # potok należy teraz tylko do rtl_wmbus
        self._procs = [p1, p2]
        self._spawn(self._read_lines, p1.stderr, "sdr", "rx-rtl_sdr-stderr")
        self._spawn(self._read_lines, p2.stderr, "wmbus", "rx-rtl_wmbus-stderr")
        self._spawn(self._read_telegrams, p2.stdout, "rx-rtl_wmbus-stdout")
        self._spawn(self._watch, p1, p2, "rx-watch")

    def _spawn(self, fn, *args):
        name = args[-1]
        t = threading.Thread(target=self._guard, args=(fn,) + args[:-1], name=name, daemon=True)
        self._threads.append(t)
        t.start()

    def _guard(self, fn, *args):
        """Każdy wyjątek wątku trafia do kolejki zdarzeń - bez tracebacku na konsoli."""
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001
            self.events.put(Event("error", f"{threading.current_thread().name}: {type(e).__name__}: {e}"))

    def _read_lines(self, stream, kind):
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if not line:
                continue
            if kind == "sdr":
                fatal = self.status.feed(line)
                self.events.put(Event("error" if fatal else "sdr", line))
            else:
                self.events.put(Event("wmbus", line))

    def _read_telegrams(self, stream):
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            tg = parse_rtlwmbus_line(line)
            if tg:
                for t in tg:
                    if t.mode in self.p.accepted_modes or t.mode == "?":
                        self.events.put(Event("telegram", line, t))
                    else:
                        self.events.put(Event("other_mode", line, t))  # np. C1 przy wybranym T1 - pomijane
            elif line[:2] in ("T1", "C1", "S1"):
                self.events.put(Event("bad", line))  # ramka z błędem CRC / 3z6 - do oceny jakości odbioru
            elif line.strip():
                self.events.put(Event("wmbus", line))

    def _watch(self, p1, p2):
        rc1 = p1.wait()
        rc2 = p2.wait()
        self.events.put(Event("exit", f"rtl_sdr zakończony (kod {rc1}), rtl_wmbus zakończony (kod {rc2})"))

    def stop(self) -> None:
        for p in self._procs:
            try:
                if p.poll() is None:
                    p.terminate()
            except Exception:
                pass
        for p in self._procs:
            try:
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
