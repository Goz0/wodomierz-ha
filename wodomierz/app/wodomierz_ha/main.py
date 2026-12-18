"""Dodatek Home Assistant „Wodomierz”: rtl_sdr | rtl_wmbus -> dekoder IZAR -> MQTT (discovery).

Tor odbioru jak w programie Wodomierz 1.0 i w dodatku wmbusmeters: rtl_sdr -f 868.625M -g 40 -s 1600000 - |
rtl_wmbus -s (kanał T1 868,95 MHz). Konfiguracja: /data/options.json (Supervisor), broker: zmienne MQTT_*
z run.sh (usługa MQTT z Supervisora).
"""
from __future__ import annotations

import json
import logging
import os
import queue
import signal
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

from wodomierz_core.rtlwmbus_backend import BackendError, ReceiverParams, RtlWmbusPipeline

from .bridge import AVAIL, ADDON_VERSION, Bridge, Options

log = logging.getLogger("wodomierz")
OPTIONS = Path(os.environ.get("WODOMIERZ_OPTIONS", "/data/options.json"))
RESTART_S = 10
HEARD_LOG_S = 300


def load_options() -> Options:
    try:
        return Options.from_dict(json.loads(OPTIONS.read_text(encoding="utf-8")))
    except FileNotFoundError:
        log.warning("Brak %s - ustawienia domyślne", OPTIONS)
        return Options()


class Mqtt:
    def __init__(self, bridge_ref):
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"wodomierz-{os.getpid()}")
        user, pw = os.environ.get("MQTT_USER") or None, os.environ.get("MQTT_PASSWORD") or None
        if user:
            self.c.username_pw_set(user, pw)
        if os.environ.get("MQTT_SSL", "false").lower() == "true":
            self.c.tls_set()
        self.c.will_set(AVAIL, "offline", qos=1, retain=True)
        self.c.on_connect = self._on_connect
        self.c.on_disconnect = lambda *a, **k: log.warning("MQTT: rozłączono - ponawiam połączenie")
        self.c.reconnect_delay_set(1, 60)
        self.bridge_ref = bridge_ref
        self.host = os.environ.get("MQTT_HOST", "core-mosquitto")
        self.port = int(os.environ.get("MQTT_PORT", "1883"))

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0 or getattr(reason_code, "value", 1) == 0:
            log.info("MQTT: połączono z %s:%s", self.host, self.port)
            b = self.bridge_ref()
            if b:
                b.online()
        else:
            log.error("MQTT: odmowa połączenia (%s) - sprawdź dodatek Mosquitto i integrację MQTT", reason_code)

    def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        self.c.publish(topic, payload, qos=1, retain=retain)

    def start(self) -> None:
        self.c.connect_async(self.host, self.port, keepalive=60)
        self.c.loop_start()

    def stop(self) -> None:
        try:
            self.c.publish(AVAIL, "offline", qos=1, retain=True).wait_for_publish(3)
        except Exception:  # noqa: BLE001
            pass
        self.c.loop_stop()
        self.c.disconnect()


def params_from(o: Options) -> ReceiverParams:
    return ReceiverParams(tuner_frequency_hz=int(round(o.frequency_mhz * 1e6)), sample_rate=1_600_000,
                          gain=o.gain, ppm=int(o.ppm), device_index=int(o.device_index),
                          rtl_wmbus_options=["-s"], protocol="T1-HA")


def run(stop: threading.Event, o: Options, bridge: Bridge, pipeline_factory=RtlWmbusPipeline) -> None:
    """Pętla odbioru z ponownym uruchomieniem łańcucha po awarii (np. odłączony odbiornik)."""
    p = params_from(o)
    next_tick = time.time() + o.publish_interval
    next_heard = time.time() + 60
    while not stop.is_set():
        pl = pipeline_factory(p)
        try:
            pl.start()
        except BackendError as e:
            log.error("Odbiornik: %s", e)
            bridge.set_receiver("error", str(e))
            stop.wait(RESTART_S)
            continue
        bridge.set_receiver("listening", p.command_line())
        log.info("Nasłuch: %s (kanał T1 %.3f MHz)", p.command_line(), p.t1_channel_hz() / 1e6)
        try:
            while not stop.is_set():
                now = time.time()
                if now >= next_tick:
                    bridge.tick(now)
                    next_tick = now + o.publish_interval
                if now >= next_heard:
                    log.info("Słyszane liczniki: %s", bridge.heard_summary())
                    next_heard = now + HEARD_LOG_S
                try:
                    ev = pl.events.get(timeout=0.5)
                except queue.Empty:
                    continue
                if ev.kind == "telegram":
                    bridge.handle_line_telegram(ev.telegram, now)
                elif ev.kind == "error":
                    busy = "usb_claim_interface" in ev.text or "Failed to open" in ev.text
                    log.warning("Odbiornik: %s%s", ev.text,
                                " - odbiornik zajęty (np. przez dodatek wmbusmeters) albo odłączony" if busy else "")
                    bridge.set_receiver("error", ev.text)
                elif ev.kind == "exit":
                    log.warning("Łańcuch odbioru zakończony: %s - ponowne uruchomienie za %d s", ev.text, RESTART_S)
                    bridge.set_receiver("restarting", ev.text)
                    break
                elif ev.kind in ("sdr", "wmbus"):
                    log.debug("%s: %s", ev.kind, ev.text)
        finally:
            pl.stop()
        stop.wait(RESTART_S)


def main() -> int:
    o = load_options()
    logging.basicConfig(level=getattr(logging, o.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S", stream=sys.stdout)
    log.info("Wodomierz – dodatek Home Assistant %s · autor: Krzysztof Woźny", ADDON_VERSION)
    log.info("Liczniki: %s", "wszystkie słyszane" if o.all_meters else ", ".join(m.upper() for m in o.meters) or "brak")
    if not o.all_meters and not o.meters:
        log.warning("Lista liczników jest pusta - encje nie zostaną utworzone. Wpisz numer licznika w Konfiguracji "
                    "(pole Liczniki) albo włącz „Wszystkie słyszane liczniki”. Słyszane liczniki pojawią się w logu.")
    holder = {}
    m = Mqtt(lambda: holder.get("b"))
    bridge = Bridge(o, m.publish)
    holder["b"] = bridge
    m.start()
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    try:
        run(stop, o, bridge)
    finally:
        m.stop()
        log.info("Zatrzymano")
    return 0


if __name__ == "__main__":
    sys.exit(main())
