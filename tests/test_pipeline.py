"""Prawdziwy rtl_wmbus (zbudowany ze źródeł jak w Dockerfile) na próbkach IQ z repozytorium rtl-wmbus."""
import os
import shutil
import threading
from pathlib import Path

import pytest

from wodomierz_core.rtlwmbus_backend import ReceiverParams, RtlWmbusPipeline
from wodomierz_ha import main as app
from wodomierz_ha.bridge import Bridge, Options

RTL_WMBUS = os.environ.get("RTL_WMBUS") or shutil.which("rtl_wmbus")
SAMPLES = os.environ.get("RTL_WMBUS_SAMPLES")


@pytest.mark.skipif(not (RTL_WMBUS and SAMPLES), reason="brak rtl_wmbus / próbek (RTL_WMBUS, RTL_WMBUS_SAMPLES)")
def test_real_rtl_wmbus_output_reaches_bridge(monkeypatch):
    sample = Path(SAMPLES) / "rtlsdr_868.950M_1M6_samples2.cu8"
    msgs = []
    b = Bridge(Options.from_dict({"all_meters": True, "publish_interval": 5}), lambda *m: msgs.append(m))
    stop = threading.Event()

    def factory(p):
        p = ReceiverParams(tuner_frequency_hz=868_950_000, sample_rate=1_600_000, rtl_wmbus_options=[],
                           protocol="T1")
        return RtlWmbusPipeline(p, rtl_wmbus=Path(RTL_WMBUS), source_cmd=["cat", str(sample)])

    monkeypatch.setattr(app, "RESTART_S", 0.1)
    t = threading.Thread(target=app.run, args=(stop, b.o, b, factory), daemon=True)
    t.start()
    for _ in range(100):
        if b.heard:
            break
        stop.wait(0.1)
    stop.set(); t.join(5)
    assert b.heard, "rtl_wmbus nie przekazał żadnego telegramu"
    assert any(m[0] == "wodomierz/receiver/state" for m in msgs)


def test_params_like_home_assistant():
    p = app.params_from(Options())
    assert p.command_line() == "rtl_sdr -d 0 -f 868625000 -s 1600000 -g 40 - | rtl_wmbus -s"
    p.validate()
    assert p.t1_channel_hz() == 868_950_000
