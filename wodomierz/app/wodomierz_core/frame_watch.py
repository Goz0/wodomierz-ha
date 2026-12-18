"""Stan odbioru ramek wybranego licznika (bez Qt): brak sygnału / trwa odbiór / odliczanie do następnej ramki.

Źródło danych: rejestr liczników (licznik ramek `frames` i czas `last_seen`), który wypełnia wątek odbiornika -
moduł niczego nie zmienia w torze radiowym ani w zapisie odczytów. Odstęp między ramkami licznik nadaje sam
(IZAR: co kilka-kilkanaście sekund), więc program go mierzy: mediana ostatnich odstępów (odporna na pojedynczą
zgubioną ramkę).

Zasięg: odsetek odebranych ramek z ostatnich kilku minut (ile ramek licznik nadał wg zmierzonego odstępu, a ile
dotarło) - to obiektywnie mówi, czy odbiornik jest w zasięgu. Dodatkowo poziom sygnału ramki z rtl_wmbus
(kolumna PACKET_RSSI) - wartość względna, nieskalibrowana (nie dBm): służy do porównywania miejsc ustawienia
odbiornika - im wyższa, tym silniejszy sygnał."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Deque, Optional

NONE, RECEIVING, COUNTDOWN, WAITING, LATE, LOST = "none", "receiving", "countdown", "waiting", "late", "lost"

RECEIVING_S = 3.0        # tyle sekund po ramce widać „Trwa odbiór ramki”
LOST_MIN_S = 120.0       # brak ramki dłużej niż max(3 x odstęp, 2 min) = brak sygnału
LOST_FACTOR = 3.0
MAX_GAP_S = 600.0        # dłuższe przerwy (np. wyłączony odbiornik) nie liczą się do odstępu
KEEP = 9                 # ostatnie przyjścia ramek do wyznaczenia odstępu
HISTORY = 31             # przyjścia ramek do oceny zasięgu (~4-5 min przy ramce co ~9 s)
MIN_FOR_RANGE = 4        # ocena zasięgu od tylu odebranych ramek
# progi zasięgu (odsetek odebranych ramek) -> liczba kresek 0..5
RANGE_LEVELS = ((0.9, 5), (0.75, 4), (0.5, 3), (0.25, 2), (0.0, 1))


@dataclass
class FrameState:
    kind: str                         # NONE / RECEIVING / COUNTDOWN / WAITING / LATE / LOST
    since_last: Optional[float]       # s od ostatniej ramki (None = brak ramek)
    interval: Optional[float]         # zmierzony odstęp między ramkami
    remaining: Optional[float] = None # s do następnej ramki (COUNTDOWN)
    late_by: Optional[float] = None   # s spóźnienia (LATE)
    waited: float = 0.0               # s oczekiwania od startu odbioru (NONE)
    received: int = 0                 # ocena zasięgu: odebrane ramki ...
    expected: int = 0                 # ... z tylu nadanych (0 = jeszcze nieznane)
    rssi: Optional[float] = None      # poziom sygnału ostatniej ramki (rtl_wmbus, względny)
    rssi_min: Optional[float] = None
    rssi_max: Optional[float] = None

    @property
    def ratio(self) -> Optional[float]:
        return min(1.0, self.received / self.expected) if self.expected else None

    @property
    def bars(self) -> Optional[int]:
        """Zasięg 0..5 kresek (None = jeszcze za mało ramek do oceny)."""
        if self.kind in (NONE, LOST):
            return 0
        r = self.ratio
        if r is None:
            return None
        return next(b for lim, b in RANGE_LEVELS if r >= lim)

    @property
    def progress(self) -> Optional[float]:
        """0..1 - postęp odliczania (do paska)."""
        if self.kind == COUNTDOWN and self.interval:
            return max(0.0, min(1.0, 1.0 - (self.remaining or 0.0) / self.interval))
        return None


class FrameWatch:
    def __init__(self):
        self.reset()

    def reset(self, now: Optional[float] = None):
        """Nowy licznik albo ponowny start odbioru: liczymy od nowa."""
        self._frames: Optional[int] = None
        self._arrivals: Deque[float] = deque(maxlen=HISTORY)
        self._rssi: Deque[float] = deque(maxlen=HISTORY)
        self._previous_seen: Optional[float] = None    # ostatnia ramka sprzed uruchomienia (z rejestru)
        self._started = now

    def observe(self, frames: Optional[int], last_seen: str = "", now: Optional[float] = None,
                rssi: Optional[float] = None) -> bool:
        """Odczyt rejestru. Zwraca True, gdy od poprzedniego odczytu doszła nowa ramka."""
        now = now if now is not None else datetime.now().timestamp()
        if self._started is None:
            self._started = now
        frames = frames or 0
        if self._frames is None:                         # pierwszy odczyt: tylko punkt odniesienia
            self._frames = frames
            if last_seen:
                try:
                    self._previous_seen = datetime.fromisoformat(last_seen).timestamp()
                except ValueError:
                    pass
            return False
        if frames > self._frames:
            self._frames = frames
            self._arrivals.append(now)
            if rssi is not None:
                self._rssi.append(rssi)
            return True
        self._frames = frames
        return False

    def interval(self) -> Optional[float]:
        a = list(self._arrivals)[-KEEP:]
        gaps = [b - x for x, b in zip(a, a[1:]) if 0.5 < b - x <= MAX_GAP_S]
        return median(gaps) if gaps else None

    def _range(self, now: float, iv: Optional[float]):
        """(odebrane, nadane) w oknie ostatnich ramek; nadane = wg zmierzonego odstępu, łącznie z trwającą ciszą."""
        a = self._arrivals
        if iv is None or len(a) < MIN_FOR_RANGE:
            return 0, 0
        end = now if now - a[-1] > 1.5 * iv else a[-1]
        expected = int(round((end - a[0]) / iv)) + 1
        return len(a), max(expected, len(a))

    def state(self, now: Optional[float] = None) -> FrameState:
        st = self._state(now if now is not None else datetime.now().timestamp())
        if self._rssi and st.kind not in (NONE, LOST):
            st.rssi, st.rssi_min, st.rssi_max = self._rssi[-1], min(self._rssi), max(self._rssi)
        return st

    def _state(self, now: float) -> FrameState:
        iv = self.interval()
        if not self._arrivals:
            since = now - self._previous_seen if self._previous_seen else None
            return FrameState(NONE, since, None, waited=max(0.0, now - (self._started or now)))
        since = now - self._arrivals[-1]
        lost_after = max(LOST_MIN_S, LOST_FACTOR * iv) if iv else LOST_MIN_S
        rec, exp = self._range(now, iv)
        if since > lost_after:
            return FrameState(LOST, since, iv)
        if since < RECEIVING_S:
            return FrameState(RECEIVING, since, iv, received=rec, expected=exp)
        if iv is None:
            return FrameState(WAITING, since, None)
        if since <= iv:
            return FrameState(COUNTDOWN, since, iv, remaining=iv - since, received=rec, expected=exp)
        return FrameState(LATE, since, iv, late_by=since - iv, received=rec, expected=exp)


def fmt_secs(s: Optional[float]) -> str:
    """Czas do wyświetlenia: 0:07, 1:35, 12:04 (min:s) albo 1:02:03 (h:min:s) - zrozumiałe w każdym języku."""
    s = int(round(max(0.0, s or 0.0)))
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"
