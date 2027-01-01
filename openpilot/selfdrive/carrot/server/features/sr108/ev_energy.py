"""Read-only IONIQ 5 CAN FD estimates for the existing paired SR display.

No requests to the vehicle, writes to Params, messaging publishers, route
coordinates or changes to CarState. Energy totals are scoped to a continuous
stream, not to an odometer. A new session means consumers must rebase.
"""
import binascii
from contextlib import nullcontext
import math
import struct
import threading
import time
import uuid

from .lights139 import DISPLAY_IDS, DisplaySignals, packet

BMS, PACK, DASH = 0x235, 0x2FA, 0x2B5
EXPIRY = .35


def supported(cp):
  return cp.brand == 'hyundai' and cp.carFingerprint == 'HYUNDAI_IONIQ_5'


def _valid(address, data):
  if len(data) != 32:
    return False
  # Hyundai CAN FD, 32 bytes. Same CRC as hyundaicanfd.hkg_can_fd_checksum.
  crc = binascii.crc_hqx(data[2:] + address.to_bytes(2, 'little'), 0) ^ 0x9F5B
  return crc == int.from_bytes(data[:2], 'little')


def fresh(row, now):
  if row is None:
    return None
  age = now - row['tMs'] / 1000
  if 0 <= age < EXPIRY:
    return dict(row, ageMs=int(age * 1000))
  return None


class Meter:
  def __init__(self):
    self.frames = {}
    self.row = self.counter = None
    self.at = self.km = self.draw = self.regen = 0.

  def reset(self):
    self.frames.clear()
    self.row = self.counter = None

  def push(self, src, address, data, stamp, speed_kph):
    if src != 0 or address not in (BMS, PACK, DASH):
      return
    if not _valid(address, data):
      if address == DASH:
        self.frames.pop(DASH, None)
        if self.row:
          self.row = {k: v for k, v in self.row.items() if k != 'rangeKm'}
      else:
        self.reset()
      return
    if not math.isfinite(stamp) or stamp <= 0 or not 0 <= speed_kph <= 300:
      self.reset()
      return
    if address in self.frames and stamp <= self.frames[address][0]:
      return
    self.frames[address] = stamp, data
    if address == DASH or PACK not in self.frames or BMS not in self.frames:
      return
    ta, a = self.frames[BMS]
    tb, b = self.frames[PACK]
    # Both packets have a shared counter in the recorded CAN FD stream.
    if a[2] != b[2] or abs(ta - tb) > .04:
      return
    stamp = max(ta, tb)
    if self.row and (stamp <= self.at or a[2] == self.counter):
      return
    volts = int.from_bytes(a[13:15], 'little') / 10
    amps = struct.unpack_from('<h', b, 8)[0] / 10
    if b[15] > 200 or not 350 <= volts <= 950 or abs(amps) > 1100:
      self.reset()
      return
    kw = volts * amps / 1000
    phase = (a[12] >> 2) & 3
    charging = phase in (1, 2) and speed_kph < 1.8
    dt = stamp - self.at
    # Never bridge stale samples, reconnects, repeated counters or charging.
    if (not self.row or self.row['charging'] != charging or not 0 < dt < EXPIRY
        or (a[2] - self.counter) % 256 not in (1, 2, 3)):
      self.session = uuid.uuid4().hex[:16]
      self.km = self.draw = self.regen = 0.
    elif not charging:
      pair = dt / 7200
      self.km += (self.row['speedKph'] + speed_kph) * pair
      self.draw += (max(0, self.row['kw']) + max(0, kw)) * pair
      self.regen += (max(0, -self.row['kw']) + max(0, -kw)) * pair
    self.at, self.counter = stamp, a[2]
    row = dict(v=1, tMs=int(stamp*1000), session=self.session, soc=b[15]/2,
               volts=volts, amps=amps, kw=round(kw, 4), speedKph=round(speed_kph, 3), charging=charging,
               dischargeKwh=round(self.draw, 7), regenKwh=round(self.regen, 7), km=round(self.km, 6))
    if a[10] <= 200:
      row['bms'] = a[10] / 2
    if 100 <= b[6] <= b[7] <= 230:
      row.update(cellMin=b[6]/50, cellMax=b[7]/50)
    low, high = struct.unpack_from('<bb', b, 10)
    if -45 <= low <= high <= 95:
      row.update(tempMin=low, tempMax=high)
    if 60 <= b[14] <= 180:
      row['aux'] = b[14] / 10
    if DASH in self.frames:
      ts, dash = self.frames[DASH]
      remaining = int.from_bytes(dash[8:10], 'little') & 1023
      if 0 <= stamp-ts <= .3 and 0 < remaining < 1023:
        row['rangeKm'] = remaining
    self.row = row


def _speed(state, now):
  if state is not None and state.valid and 0 <= now-state.logMonoTime*1e-9 < .2:
    car = state.carState
    if car.canValid and not car.canTimeout and -.5 <= car.vEgo <= 83:
      return max(0., car.vEgo * 3.6)
  return None


def _sample(meter, batch, speed, now, signals=None):
  stamp = batch.logMonoTime * 1e-9
  if speed is None or not batch.valid or not 0 <= now-stamp < EXPIRY:
    meter.reset()
    if signals is not None:
      signals.reset()
    return
  for frame in batch.can:
    # Avoid copying unrelated CAN payloads or calling a handler per bus frame.
    bus = frame.src
    if bus not in (0, 2):
      continue
    address = frame.address
    if bus == 0 and address in (BMS, PACK, DASH):
      meter.push(0, address, bytes(frame.dat), stamp, speed)
    elif signals is not None and address in DISPLAY_IDS:
      signals.frame(frame, stamp)


class EnergyReader:
  """One background subscriber per SR service. No CAN parsing on the web loop."""
  def __init__(self):
    self._lock = threading.Lock()
    self._closed = threading.Event()
    self._thread = self._latest = self._signals = self._park_stamp = None
    self._retry = 0.

  def read(self):
    now = time.monotonic()
    with self._lock:
      if self._closed.is_set():
        return None
      if (self._thread is None or not self._thread.is_alive()) and now >= self._retry:
        self._retry = now + 2.
        self._thread = threading.Thread(target=self._run, name='sr-energy', daemon=True)
        self._thread.start()
      return fresh(self._latest, now)

  def lights(self, *, corners=False):
    with self._lock:
      signals = self._signals
    return packet(signals, time.monotonic(), corners=corners)

  def parked(self):
    with self._lock:
      stamp = self._park_stamp
      return not self._closed.is_set() and stamp is not None and 0 <= time.monotonic() - stamp < .2

  def close(self):
    self._closed.set()
    with self._lock:
      self._latest = self._signals = self._park_stamp = None

  def _run(self):
    try:
      from openpilot.cereal import car, messaging
      from openpilot.common.params import Params
      self._collect(Params(), car.CarParams.from_bytes, messaging)
    except Exception:
      # Optional telemetry can fail independently of guidance and perception.
      return
    finally:
      with self._lock:
        self._latest = self._signals = self._park_stamp = None

  def _collect(self, params, deserialize, messaging):
    # No passive observer until a paired display first requests instruments.
    # Retain only totals and the current sample for this ignition session,
    # including when Android suspends the screen, never location or history.
    if not params.get_bool('IsOnroad'):
      return
    raw = params.get('CarParams')
    if not raw:
      return
    decoded = deserialize(raw)
    with decoded if hasattr(decoded, '__enter__') else nullcontext(decoded) as cp:
      if not supported(cp):
        return
    meter, state, signals = Meter(), None, DisplaySignals()
    can = messaging.sub_sock('can', conflate=False)
    cs = messaging.sub_sock('carState', conflate=True)
    next_check, next_fingerprint = 0., time.monotonic() + 5.
    while not self._closed.is_set():
      now = time.monotonic()
      if now >= next_check:
        if not params.get_bool('IsOnroad'):
          return
        next_check = now + .2
      if now >= next_fingerprint:
        if raw != params.get('CarParams'):
          return
        next_fingerprint = now + 5.
      latest = messaging.recv_one_or_none(cs)
      if latest is not None:
        state = latest
      speed = _speed(state, time.monotonic())
      park_stamp = None
      if speed is None:
        meter.reset()
        signals.reset()
      else:
        signals.car_state(state, time.monotonic())
        car = state.carState
        if (getattr(car, 'gearShifter', None) == 'park' and getattr(car, 'standstill', False) is True
            and abs(car.vEgo) < .05 and abs(getattr(car, 'vEgoRaw', math.inf)) < .05):
          park_stamp = state.logMonoTime * 1e-9
      # Bounded work; process every queued pack sample at its source time.
      for _ in range(32):
        batch = messaging.recv_one_or_none(can)
        if batch is None:
          break
        _sample(meter, batch, speed, time.monotonic(), signals)
      snapshot = signals.snapshot(time.monotonic())
      with self._lock:
        self._latest = meter.row
        self._signals = snapshot
        self._park_stamp = park_stamp
      self._closed.wait(.025)
