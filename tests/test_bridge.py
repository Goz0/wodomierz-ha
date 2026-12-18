"""Most telegramy -> encje HA: discovery, stan licznika, sygnał, zasięg, poziom, wybór liczników."""
import json

from wodomierz_core.rtlwmbus_backend import parse_rtlwmbus_line
from wodomierz_ha.bridge import AVAIL, Bridge, Options

from izar_frames import line

# zmyślone liczniki (dane testowe bez prawdziwych liczników)
OUR = line("12345678", 123.456, rssi=56)
OUR2 = line("12345678", 124.5, rssi=34)
OTHER = line("87654321", 77.0, rssi=50)


def tg(line):
    return parse_rtlwmbus_line(line)[0]


class Sink:
    def __init__(self):
        self.msgs = []

    def __call__(self, topic, payload, retain=False):
        self.msgs.append((topic, payload, retain))

    def last(self, topic):
        for t, p, _ in reversed(self.msgs):
            if t == topic:
                return json.loads(p) if p.startswith("{") else p
        return None

    def topics(self, prefix=""):
        return [t for t, _, _ in self.msgs if t.startswith(prefix)]


def make(**kw):
    kw.setdefault("meters", ["12345678"])
    s = Sink()
    b = Bridge(Options.from_dict(kw), s, clock=lambda: 1000.0)
    b.set_receiver("listening")
    return b, s


def test_discovery_and_state_for_chosen_meter():
    b, s = make(meters=["12345678"])
    assert b.handle_line_telegram(tg(OUR), 1000.0)
    cfgs = {t: json.loads(p) for t, p, r in s.msgs if t.startswith("homeassistant/") and r}
    total = cfgs["homeassistant/sensor/wodomierz_12345678_total/config"]
    assert total["device_class"] == "water" and total["state_class"] == "total_increasing"
    assert total["unit_of_measurement"] == "m³" and total["availability_topic"] == AVAIL
    assert total["device"]["name"] == "Wodomierz 12345678" and total["name"] == "Stan licznika"
    assert total["default_entity_id"] == "sensor.wodomierz_12345678_total" and "object_id" not in total
    assert {c.split("/")[2] for c in cfgs} >= {"wodomierz_12345678_signal", "wodomierz_12345678_range",
                                               "wodomierz_12345678_rssi", "wodomierz_12345678_last_frame",
                                               "wodomierz_receiver_state", "wodomierz_receiver_heard"}
    st = s.last("wodomierz/12345678/state")
    assert st["total_m3"] == 123.456 and st["signal"] == "ON" and st["rssi"] == 56 and st["frames"] == 1


def test_other_meters_only_listed_as_heard():
    b, s = make(meters=["12345678"])
    assert not b.handle_line_telegram(tg(OTHER), 1000.0)
    assert not s.topics("homeassistant/sensor/wodomierz_87654321")
    assert "87654321" in b.heard
    assert s.last("wodomierz/receiver/state")["heard_count"] == 1 or b.tick(1001) is None


def test_all_meters_option():
    b, s = make(all_meters=True)
    b.handle_line_telegram(tg(OUR), 1000.0)
    b.handle_line_telegram(tg(OTHER), 1000.5)
    assert set(b.meters) == {"12345678", "87654321"}


def test_duplicate_frame_from_second_algorithm_ignored():
    b, s = make()
    assert b.handle_line_telegram(tg(OUR), 1000.0)
    assert not b.handle_line_telegram(tg(OUR), 1000.3)
    assert b.meters["12345678"].frames == 1


def test_signal_range_and_level_over_time():
    b, s = make()
    t = 1000.0
    for i in range(10):
        b.handle_line_telegram(tg(OUR if i % 2 == 0 else OUR2), t + 9 * i)
    st = s.last("wodomierz/12345678/state")
    assert st["range_pct"] == 100 and st["interval_s"] == 9.0 and st["total_m3"] == 124.5
    assert st["rssi"] == 34 and st["signal"] == "ON"
    b.tick(t + 81 + 30)                                   # 3 ramki zgubione - zasięg spada
    st = s.last("wodomierz/12345678/state")
    assert st["signal"] == "ON" and st["range_pct"] < 100
    b.tick(t + 81 + 300)                                  # długa cisza - brak sygnału
    st = s.last("wodomierz/12345678/state")
    assert st["signal"] == "OFF" and st["range_pct"] == 0 and st["rssi"] is None
    assert st["total_m3"] == 124.5                       # ostatni stan zostaje


def test_receiver_error_turns_signal_off():
    b, s = make()
    b.handle_line_telegram(tg(OUR), 1000.0)
    b.set_receiver("error", "usb_claim_interface error -6")
    b.tick(1005.0)
    assert s.last("wodomierz/12345678/state")["signal"] == "OFF"
    assert s.last("wodomierz/receiver/state")["state"] == "error"


def test_reconnect_republishes_discovery_and_availability():
    b, s = make()
    b.handle_line_telegram(tg(OUR), 1000.0)
    s.msgs.clear()
    b.online()
    assert ("wodomierz/status", "online", True) in s.msgs
    assert "homeassistant/sensor/wodomierz_12345678_total/config" in s.topics()
    assert s.last("wodomierz/12345678/state")["total_m3"] == 123.456


def test_english_names():
    b, s = make(language="en")
    b.handle_line_telegram(tg(OUR), 1000.0)
    cfg = json.loads(next(p for t, p, _ in s.msgs if t.endswith("_total/config")))
    assert cfg["name"] == "Meter reading" and cfg["device"]["name"] == "Water meter 12345678"


def test_options_normalised():
    o = Options.from_dict({"meters": [" 12345678 ", ""], "language": "xx"})
    assert o.meters == ["12345678"] and o.language == "pl"
