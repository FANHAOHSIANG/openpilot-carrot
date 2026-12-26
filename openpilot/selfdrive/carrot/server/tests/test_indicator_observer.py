import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from openpilot.selfdrive.carrot.server import indicator_observer as diag

from openpilot.selfdrive.carrot.server.indicator_observer import LIMIT, Monitor, Observer, decode


def sample(obs, ms, *frames, valid=True):
  data = [SimpleNamespace(address=addr, dat=payload, src=bus) for addr, payload, bus in frames]
  obs.ingest(SimpleNamespace(can=data, valid=valid, logMonoTime=ms*1_000_000), ms)


class TestIndicatorObserver(unittest.TestCase):
  def test_frames(self):
    self.assertEqual(decode(0x413, bytes([0, 0, 80, 0, 0, 0, 0, 0])), ("lamp", "both"))
    self.assertEqual(decode(0x3c1, bytes([0, 0, 0, 64, 0, 0, 0, 0])), ("lever", "left"))
    self.assertIsNone(decode(0x413, bytes(7)))
    self.assertIsNone(decode(0x48d, bytes(8)))
    obs = Observer()
    sample(obs, 0, (0x165, bytes(24), 130), (0x413, bytes(8), 2))
    self.assertEqual(obs.live(0), {})
    sample(obs, 1, (0x165, bytes(24), 0))
    self.assertEqual(obs.live(1), {"spas1": 0})
    self.assertEqual(obs.live(800), {})

  def test_timeline(self):
    obs = Observer()
    for ms in range(0, 4000, 100):
      sample(obs, ms, (0x4d8, bytes([0, 0, 0, 240, 0, 0, 0, 0]), 0))
    obs.change(3900, "gear", "drive", 3900)
    obs.change(3900, "stopped", True, 3900)
    sample(obs, 4000, (0x4d8, bytes([0, 0, 0, 96, 0, 0, 0, 0]), 0))
    obs.advance(4060)
    obs.change(4060, "request", "right", 4060)
    obs.advance(4070)
    obs.change(4070, "lamp", "right", 4070)
    for ms in range(4100, 9100, 100):
      sample(obs, ms)
    self.assertEqual(len(obs.events), 1)
    item = obs.events[0]
    self.assertFalse(item["partial"])
    self.assertEqual(item["trigger"], "cluster")
    self.assertEqual([c[0] for c in item["changes"]], [-100, -100, 0, 60, 70])
    self.assertEqual(item["after_ms"], 5000)
    self.assertNotIn("right", item["state"].values())

  def test_dropouts_and_bounds(self):
    obs = Observer()
    for i in range(30):
      sample(obs, 2000*i, (0x7b9, bytes.fromhex("037f282200000000"), 0))
      sample(obs, 2000*i+20, valid=False)
    self.assertEqual(len(obs.events), LIMIT)
    self.assertTrue(all(e["partial"] and e["trigger"] == "reply" for e in obs.events))
    self.assertFalse(obs.live(58000))

  def test_archive(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "state/events.json"
      m = Monitor(path)
      sample(m.observer, 50, (0x413, bytes([0, 0, 80, 0, 0, 0, 0, 0]), 0))
      m.observer.finish()
      m.publish("waiting")
      self.assertEqual(json.loads(path.read_text())[0]["trigger"], "lamp")
      self.assertEqual(path.stat().st_mode & 0o777, 0o600)
      second = Monitor(path)
      second.run(SimpleNamespace(is_set=lambda: True), None)
      self.assertEqual(m.history, second.history)

  def test_monitor(self):
    from threading import Event
    from time import monotonic_ns
    stop = Event()
    params = SimpleNamespace(get_bool=lambda key: False)
    self.assertEqual(diag.vehicle_mode(params), "waiting")
    stamp = monotonic_ns()
    frame = SimpleNamespace(address=0x413, dat=bytes([0, 0, 64, 0, 0, 0, 0, 0]), src=0)
    cs = SimpleNamespace(canValid=True, gearShifter="drive", brakePressed=True, standstill=True)
    subs = []

    def receive(sock):
      self.assertEqual(sock, "can")
      stop.set()
      return SimpleNamespace(valid=True, logMonoTime=stamp, can=[frame])

    def state(sock):
      self.assertEqual(sock, "carState")
      return SimpleNamespace(valid=True, logMonoTime=stamp, carState=cs)

    messaging = SimpleNamespace(sub_sock=lambda key, **kw: subs.append(key) or key,
                                recv_one=receive, recv_one_or_none=state)
    with tempfile.TemporaryDirectory() as d, patch.object(diag, "vehicle_mode", return_value="live"), \
         patch.dict("sys.modules", {"openpilot.cereal": SimpleNamespace(messaging=messaging)}):
      monitor = Monitor(Path(d) / "events.json")
      monitor.listen(stop, params)
      self.assertEqual(subs, ["can", "carState"])
      self.assertEqual(monitor.status()["signals"], {"lamp": "right", "gear": "drive", "brake": True, "stopped": True})
      monitor.observer.finish()
      monitor.publish("waiting")
      self.assertFalse(monitor.status()["signals"])
      self.assertTrue(monitor.history[0]["partial"])
