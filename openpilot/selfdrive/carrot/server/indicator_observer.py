"""Read-only observations for the 2023 IONIQ 5 ECAN layout. No DBC writes or vehicle commands."""
from collections import deque
import json
import os
from pathlib import Path
import tempfile
import time

LIMIT = 24
PRE_MS = 3000
POST_MS = 5000
SIZES = {0x165: 24, 0x16A: 32, 0x3C1: 8, 0x413: 8, 0x4D8: 8, 0x7B9: 8}


def decode(address, data):
  """Return categorical values only. Do not attach semantics to unnamed cluster bits."""
  if len(data) != SIZES.get(address):
    return None
  if address == 0x165:
    return "spas1", data[3]
  if address == 0x16A:
    return "request", {0: "off", 1: "hazard", 2: "backlight", 3: "left", 4: "right"}.get(data[16] >> 5, "other")
  if address == 0x4D8:
    return "cluster", {0xf0: "A", 0x60: "B"}.get(data[3], "other")
  if address == 0x7B9:
    return ("reply", "conditions") if data[:4] == bytes.fromhex("037f2822") else None
  if address == 0x413:
    left, right = (data[7] & 8, data[7] & 32) if data[7] & 64 else (data[2] & 16, data[2] & 64)
  else:
    left, right = data[3] & 64, data[4] & 1
  return ("lamp" if address == 0x413 else "lever"), ("off", "left", "right", "both")[bool(left) + 2 * bool(right)]


class Observer:
  """One reader thread owns all mutable signal history. Timestamps are monotonic milliseconds."""
  def __init__(self):
    self.events = deque(maxlen=LIMIT)
    self.revision = 0
    self.clear_live()

  def clear_live(self):
    self.last = {}
    self.changes = deque(maxlen=256)
    self.pending = deque()
    self.start = self.tick = None
    self.last_lit = -10000

  def live(self, now):
    return {name: value for name, (ts, value) in self.last.items() if 0 <= now-ts <= (1800 if name == "reply" else 650)}

  def advance(self, now):
    if self.tick is not None and (now < self.tick or now-self.tick > 650):
      self.finish()
    if self.start is None:
      self.start = now
    self.tick = now
    while self.pending and now-self.pending[0][0] >= POST_MS:
      self._save(False)

  def _save(self, cut):
    t, item = self.pending.popleft()
    item["partial"] |= cut
    item["after_ms"] = min(POST_MS, self.tick-t)
    self.events.append(item)
    self.revision += 1

  def finish(self):
    while self.pending:
      self._save(True)
    self.clear_live()

  def change(self, now, key, value, wall_ms):
    previous = self.last.get(key)
    fresh = previous is not None and now-previous[0] <= 650
    self.last[key] = (now, value)
    first_light = key == "lamp" and value != "off" and now-self.last_lit > 1200
    if key == "lamp" and value != "off":
      self.last_lit = now
    if fresh and previous[1] == value and key != "reply":
      return
    trigger = (key == "reply" or first_light or (key == "cluster" and fresh and value == "B")
               or (key in ("lever", "request") and value in ("left", "right", "both", "hazard")))
    while self.changes and self.changes[0][0] < now-PRE_MS:
      self.changes.popleft()
    self.changes.append((now, key, value))
    for t, event in self.pending:
      if len(event["changes"]) < 256:
        event["changes"].append([now-t, key, value])
      else:
        event["partial"] = True
    if trigger and (not self.pending or now-self.pending[-1][0] >= 1200):
      self.pending.append((now, {
        "at": wall_ms, "trigger": key, "state": self.live(now),
        "partial": now-self.start < PRE_MS or len(self.changes) == self.changes.maxlen,
        "changes": [[ts-now, k, val] for ts, k, val in self.changes],
      }))

  def ingest(self, event, wall_ms):
    now = event.logMonoTime // 1_000_000
    self.advance(now)
    if not event.valid:
      self.finish()
      return
    for frame in event.can:
      address = frame.address
      if address in SIZES and frame.src == 0:  # exclude forwarded buses and TX echoes
        result = decode(address, frame.dat)
        if result:
          self.change(now, *result, wall_ms)


def persist(path, events):
  path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
  with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as tmp:
    try:
      json.dump(list(events), tmp, separators=(",", ":"), allow_nan=False)
      tmp.close()
      os.replace(tmp.name, path)
    finally:
      Path(tmp.name).unlink(missing_ok=True)


class Monitor:
  def __init__(self, path):
    self.path = Path(path)
    self.observer = Observer()
    self.history = ()
    self.live = {}
    self.mode = "waiting"
    self.storage_ok = True
    self.stamp = self.saved = self.retry = 0

  def publish(self, mode):
    obs = self.observer
    self.mode = mode
    self.stamp = time.monotonic()
    self.live = obs.live(round(self.stamp*1000)) if mode == "live" else {}
    if obs.revision != self.saved:
      self.history = tuple(obs.events)
      if self.stamp >= self.retry:
        try:
          persist(self.path, self.history)
          self.saved, self.storage_ok = obs.revision, True
        except OSError:
          self.storage_ok, self.retry = False, self.stamp + 15

  def status(self):
    stale = self.mode == "live" and time.monotonic()-self.stamp > 1
    return {"mode": "waiting" if stale else self.mode, "signals": {} if stale else self.live,
            "revision": self.observer.revision, "count": len(self.history), "storage": self.storage_ok,
            "latest": self.history[-1].get("at") if self.history else None}

  def run(self, stop, params):
    try:
      if self.path.is_file() and self.path.stat().st_size <= 1024 * 1024:
        items = json.loads(self.path.read_text())
        if isinstance(items, list):
          self.observer.events.extend(x for x in items[-LIMIT:] if isinstance(x, dict) and isinstance(x.get("changes"), list))
          self.history = tuple(self.observer.events)
    except (OSError, ValueError):
      self.storage_ok = False
    while not stop.is_set():
      try:
        mode = vehicle_mode(params)
        if mode == "live":
          self.listen(stop, params)
          self.observer.finish()
          self.publish("waiting")
        else:
          self.publish(mode)
      except Exception:
        self.observer.finish()
        self.publish("error")
      stop.wait(2)

  def listen(self, stop, params):
    from openpilot.cereal import messaging
    can = messaging.sub_sock("can", timeout=200)
    state = messaging.sub_sock("carState", conflate=True)
    check = update = context = 0
    obs = self.observer
    while not stop.is_set():
      ev = messaging.recv_one(can)
      now = time.monotonic()
      if now >= check:
        if vehicle_mode(params) != "live":
          break
        check = now+2
      if ev is None or abs(now-ev.logMonoTime/1e9) > .65:
        if obs.tick is not None and now*1000-obs.tick > 650:
          obs.finish()
      else:
        ms = ev.logMonoTime // 1_000_000
        wall = round((time.time()-now)*1000) + ms
        obs.ingest(ev, wall)
        if ev.valid and now >= context:
          context = now+.05
          msg = messaging.recv_one_or_none(state)
          if msg is not None and msg.valid and msg.carState.canValid and abs(msg.logMonoTime-ev.logMonoTime) < 150_000_000:
            cs = msg.carState
            for key, value in (("gear", str(cs.gearShifter)), ("brake", cs.brakePressed), ("stopped", cs.standstill)):
              obs.change(ms, key, value, wall)
      if now >= update:
        self.publish("live" if obs.tick is not None else "waiting")
        update = now+.15


def vehicle_mode(params):
  if params is None or not params.get_bool("IsOnroad"):
    return "waiting"
  raw = params.get("CarParams")
  if not raw:
    return "waiting"
  from opendbc.car.structs import CarParams
  with CarParams.from_bytes(raw) as cp:
    return "live" if cp.carFingerprint == "HYUNDAI_IONIQ_5" else "unsupported"
