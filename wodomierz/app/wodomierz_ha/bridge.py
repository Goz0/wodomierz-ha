"""Most: telegramy z rtl_wmbus -> encje Home Assistant (MQTT discovery).

Bez MQTT i bez sprzętu - wejście to telegramy i czas, wyjście to wiadomości (topic, payload, retain),
dzięki czemu całość jest testowana bez odbiornika i bez brokera.

Encje na licznik (urządzenie „Wodomierz XXXXXXXX”):
  stan licznika [m³] (woda, total_increasing), sygnał (łączność: tak/nie), zasięg [%], poziom sygnału,
  odstęp ramek [s], ostatnia ramka (znacznik czasu), liczba ramek.
Urządzenie „Wodomierz – odbiornik”: stan odbiornika, liczba słyszanych liczników (lista w atrybutach).
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from wodomierz_core import __version__ as CORE_VERSION
from wodomierz_core import frame_watch as fw
from wodomierz_core.decoders import decode_any

log = logging.getLogger("wodomierz.ha")

ADDON_VERSION = "1.0.1"
BASE = "wodomierz"
AVAIL = f"{BASE}/status"
DEDUP_S = 2.0                  # rtl_wmbus podaje tę samą ramkę z dwóch algorytmów - jedna wystarczy
ACTIVE = (fw.RECEIVING, fw.COUNTDOWN, fw.WAITING, fw.LATE)

Message = Tuple[str, str, bool]          # topic, payload, retain

NAMES = {
    "pl": {"total": "Stan licznika", "signal": "Sygnał licznika", "range": "Zasięg", "rssi": "Poziom sygnału",
           "interval": "Odstęp ramek", "last_frame": "Ostatnia ramka", "frames": "Liczba ramek",
           "receiver": "Stan odbiornika", "heard": "Słyszane liczniki", "meter": "Wodomierz",
           "bridge": "Wodomierz – odbiornik"},
    "en": {"total": "Meter reading", "signal": "Meter signal", "range": "Range", "rssi": "Signal level",
           "interval": "Frame interval", "last_frame": "Last frame", "frames": "Frames received",
           "receiver": "Receiver state", "heard": "Meters heard", "meter": "Water meter",
           "bridge": "Water meter – receiver"},
}
MANUFACTURERS = {"SAP": "Diehl / Sappel (IZAR)", "DME": "Diehl Metering", "HYD": "Diehl / Hydrometer"}


def utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


@dataclass
class Options:
    meters: List[str] = field(default_factory=list)
    all_meters: bool = False
    frequency_mhz: float = 868.625
    gain: float = 40.0
    ppm: int = 0
    device_index: int = 0
    publish_interval: int = 30
    language: str = "pl"
    log_level: str = "info"

    @classmethod
    def from_dict(cls, d: dict) -> "Options":
        o = cls()
        for k in o.__dataclass_fields__:
            if k in d and d[k] is not None:
                setattr(o, k, d[k])
        o.meters = [str(m).strip().lower() for m in (o.meters or []) if str(m).strip()]
        if o.language not in NAMES:
            o.language = "pl"
        return o


@dataclass
class Meter:
    meter_id: str
    watch: fw.FrameWatch = field(default_factory=fw.FrameWatch)
    frames: int = 0
    total_m3: Optional[float] = None
    rssi: Optional[float] = None
    last_ts: Optional[float] = None
    manufacturer: str = ""
    media: str = ""
    status: str = ""
    discovered: bool = False


class Bridge:
    def __init__(self, opts: Options, publish: Callable[[str, str, bool], None], clock: Callable[[], float] = time.time):
        self.o = opts
        self.publish = publish
        self.clock = clock
        self.n = NAMES[opts.language]
        self.meters: Dict[str, Meter] = {}
        self.heard: Dict[str, dict] = {}          # wszystkie słyszane liczniki (do wyboru w konfiguracji)
        self._seen: Dict[str, float] = {}
        self.receiver_state = "starting"
        self.receiver_detail = ""
        self.frames_total = 0
        self._bridge_discovered = False

    # ------------------------------------------------------------ wybór liczników
    def wanted(self, meter_id: str) -> bool:
        return self.o.all_meters or meter_id.lower() in self.o.meters

    # ------------------------------------------------------------ wejście
    def handle_line_telegram(self, tg, now: Optional[float] = None) -> bool:
        """Telegram z rtl_wmbus (RtlWmbusTelegram). True = zaktualizowano licznik w HA."""
        now = self.clock() if now is None else now
        last = self._seen.get(tg.hex)
        if last is not None and now - last < DEDUP_S:
            return False
        self._seen[tg.hex] = now
        if len(self._seen) > 500:
            self._seen = {h: t for h, t in self._seen.items() if now - t < 60}
        res = decode_any(tg.data)
        mid = (res.meter_id or "").lower()
        if not mid:
            return False
        self.frames_total += 1
        h = self.heard.setdefault(mid, {"manufacturer": res.manufacturer, "media": res.media, "frames": 0})
        h["frames"] += 1
        h["last_seen"] = utc_iso(now)
        h["value"] = res.value if res.has_value else None
        h["rssi"] = tg.rssi
        if not self.wanted(mid):
            return False
        m = self.meters.get(mid)
        if m is None:
            if not res.has_value:          # zaszyfrowany / bez stanu - nie tworzymy encji
                if not h.get("warned"):
                    h["warned"] = True
                    log.warning("Licznik %s słyszany, ale bez odczytanego stanu (%s, %s) - encje nie powstaną",
                                mid.upper(), res.status, res.detail or res.driver or "nieznany typ")
                return False
            m = self.meters[mid] = Meter(mid)
            m.watch.reset(now)
            m.watch.observe(0, "", now)
            log.info("Licznik %s: pierwszy odczyt %.3f m³", mid.upper(), res.value)
        m.frames += 1
        m.rssi = tg.rssi
        m.last_ts = now
        m.watch.observe(m.frames, "", now, tg.rssi)
        m.manufacturer, m.media, m.status = res.manufacturer, res.media, res.status
        if res.has_value and (res.unit or "m3").lower().replace("³", "3") in ("m3", ""):
            m.total_m3 = round(float(res.value), 3)
        if not m.discovered:
            self._discover_meter(m)
        self._publish_meter(m, now)
        return True

    def set_receiver(self, state: str, detail: str = "") -> None:
        if (state, detail) != (self.receiver_state, self.receiver_detail):
            self.receiver_state, self.receiver_detail = state, detail
            self._publish_receiver()

    def tick(self, now: Optional[float] = None) -> None:
        """Co publish_interval: zasięg i sygnał spadają także wtedy, gdy ramki przestają przychodzić."""
        now = self.clock() if now is None else now
        for m in self.meters.values():
            self._publish_meter(m, now)
        self._publish_receiver()

    def online(self) -> List[Message]:
        """Wiadomości po (ponownym) połączeniu z brokerem: dostępność, discovery, ostatnie stany."""
        self._bridge_discovered = False
        self._discover_bridge()
        self.publish(AVAIL, "online", True)
        now = self.clock()
        for m in self.meters.values():
            m.discovered = False
            self._discover_meter(m)
            self._publish_meter(m, now)
        self._publish_receiver()
        return []

    # ------------------------------------------------------------ stan
    def meter_state(self, m: Meter, now: float) -> dict:
        st = m.watch.state(now)
        return {
            "total_m3": m.total_m3,
            "signal": "ON" if st.kind in ACTIVE and self.receiver_state == "listening" else "OFF",
            "range_pct": int(round(100 * st.ratio)) if st.ratio is not None and st.kind not in (fw.NONE, fw.LOST)
            else (0 if st.kind in (fw.NONE, fw.LOST) else None),
            "rssi": m.rssi if st.kind not in (fw.NONE, fw.LOST) else None,
            "interval_s": round(st.interval, 1) if st.interval else None,
            "last_frame": utc_iso(m.last_ts) if m.last_ts else None,
            "frames": m.frames,
            "state": st.kind,
            "received": st.received, "expected": st.expected,
            "manufacturer": m.manufacturer, "media": m.media,
        }

    def _publish_meter(self, m: Meter, now: float) -> None:
        self.publish(f"{BASE}/{m.meter_id}/state", json.dumps(self.meter_state(m, now), ensure_ascii=False), True)

    def _publish_receiver(self) -> None:
        if not self._bridge_discovered:
            self._discover_bridge()
        heard = {k.upper(): v for k, v in sorted(self.heard.items())}
        self.publish(f"{BASE}/receiver/state", json.dumps({
            "state": self.receiver_state, "detail": self.receiver_detail, "frames_total": self.frames_total,
            "heard_count": len(heard), "heard": heard,
            "frequency_mhz": self.o.frequency_mhz, "version": ADDON_VERSION}, ensure_ascii=False), True)

    # ------------------------------------------------------------ MQTT discovery
    def _device(self, m: Meter) -> dict:
        return {"identifiers": [f"wodomierz_{m.meter_id}"], "name": f"{self.n['meter']} {m.meter_id.upper()}",
                "manufacturer": MANUFACTURERS.get(m.manufacturer, m.manufacturer or "W-MBus"),
                "model": f"W-MBus T1 · {m.meter_id.upper()}", "serial_number": m.meter_id.upper(),
                "sw_version": ADDON_VERSION, "via_device": "wodomierz_receiver"}

    def _entity(self, comp: str, uid: str, name: str, value_tpl: str, dev: dict, state_topic: str, **extra) -> None:
        cfg = {"name": name, "unique_id": uid, "default_entity_id": f"{comp}.{uid}", "state_topic": state_topic,
               "value_template": value_tpl, "availability_topic": AVAIL, "device": dev,
               "origin": {"name": "Wodomierz (Home Assistant add-on)", "sw_version": ADDON_VERSION,
                          "support_url": "https://github.com/Goz0/wodomierz-ha"}}
        cfg.update(extra)
        self.publish(f"homeassistant/{comp}/{uid}/config", json.dumps(cfg, ensure_ascii=False), True)

    def _discover_meter(self, m: Meter) -> None:
        dev, n, t = self._device(m), self.n, f"{BASE}/{m.meter_id}/state"
        u = f"wodomierz_{m.meter_id}"
        self._entity("sensor", f"{u}_total", n["total"], "{{ value_json.total_m3 }}", dev, t,
                     device_class="water", state_class="total_increasing", unit_of_measurement="m³",
                     suggested_display_precision=3, icon="mdi:water")
        self._entity("binary_sensor", f"{u}_signal", n["signal"], "{{ value_json.signal }}", dev, t,
                     device_class="connectivity", json_attributes_topic=t,
                     json_attributes_template="{{ {'state': value_json.state, 'received': value_json.received, "
                                              "'expected': value_json.expected} | tojson }}")
        self._entity("sensor", f"{u}_range", n["range"], "{{ value_json.range_pct }}", dev, t,
                     unit_of_measurement="%", state_class="measurement", icon="mdi:signal-cellular-3",
                     entity_category="diagnostic")
        self._entity("sensor", f"{u}_rssi", n["rssi"], "{{ value_json.rssi }}", dev, t,
                     state_class="measurement", icon="mdi:signal", entity_category="diagnostic")
        self._entity("sensor", f"{u}_interval", n["interval"], "{{ value_json.interval_s }}", dev, t,
                     unit_of_measurement="s", device_class="duration", state_class="measurement",
                     icon="mdi:timer-outline", entity_category="diagnostic")
        self._entity("sensor", f"{u}_last_frame", n["last_frame"], "{{ value_json.last_frame }}", dev, t,
                     device_class="timestamp", entity_category="diagnostic")
        self._entity("sensor", f"{u}_frames", n["frames"], "{{ value_json.frames }}", dev, t,
                     state_class="total_increasing", icon="mdi:counter", entity_category="diagnostic")
        m.discovered = True

    def _discover_bridge(self) -> None:
        dev = {"identifiers": ["wodomierz_receiver"], "name": self.n["bridge"], "manufacturer": "Wodomierz",
               "model": f"RTL-SDR · rtl_sdr | rtl_wmbus · {self.o.frequency_mhz:g} MHz",
               "sw_version": ADDON_VERSION}
        t = f"{BASE}/receiver/state"
        self._entity("sensor", "wodomierz_receiver_state", self.n["receiver"], "{{ value_json.state }}", dev, t,
                     icon="mdi:radio-tower", json_attributes_topic=t,
                     json_attributes_template="{{ {'detail': value_json.detail, 'frames_total': "
                                              "value_json.frames_total, 'frequency_mhz': value_json.frequency_mhz} "
                                              "| tojson }}", entity_category="diagnostic")
        self._entity("sensor", "wodomierz_receiver_heard", self.n["heard"], "{{ value_json.heard_count }}", dev, t,
                     icon="mdi:access-point", json_attributes_topic=t,
                     json_attributes_template="{{ value_json.heard | tojson }}", entity_category="diagnostic")
        self._bridge_discovered = True

    def heard_summary(self) -> str:
        return ", ".join(f"{k.upper()} ({v.get('manufacturer', '')}, {v.get('frames', 0)} ramek)"
                         for k, v in sorted(self.heard.items())) or "brak"
