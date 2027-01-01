"""Passive IONIQ 5 display telemetry. No CAN requests, bus writes or history."""
import binascii
import math
import uuid

STALK, AMBIENT, CAMERA = 0x3C1, 0x41C, 0x11A
CORNERS = {0x1BA: 24, 0x1E5: 16}
_BODY = (STALK, AMBIENT, *CORNERS)
DISPLAY_IDS = frozenset((*_BODY, CAMERA))
_CRC = {16: 0x041D, 24: 0x819D}
_ACTUAL = -1
_TTL = .350
_STATE_TTL = .200


def _valid_fd(address, data, size):
  if len(data) != size:
    return False
  crc = binascii.crc_hqx(data[2:] + address.to_bytes(2, 'little'), 0) ^ _CRC[size]
  return crc == int.from_bytes(data[:2], 'little')


class DisplaySignals:
  """One observer per on-road interval. Only keep the latest value per source."""
  def __init__(self):
    self.session = uuid.uuid4().hex[:16]
    self.rows = {}

  def reset(self):
    self.rows.clear()

  def car_state(self, state, now):
    # Caller has already checked Event.valid, CAN validity and timeout.
    stamp = state.logMonoTime * 1e-9
    car = state.carState
    if not 0 <= now - stamp < _STATE_TTL or getattr(car, 'lightingStateValid', False) is not True:
      self.rows.pop(_ACTUAL, None)
      return
    low, high = getattr(car, 'lowBeamOn', None), getattr(car, 'highBeamOn', None)
    if type(low) is bool and type(high) is bool:
      self.rows[_ACTUAL] = stamp, dict(lowBeam=low, highBeam=high)
    else:
      self.rows.pop(_ACTUAL, None)

  def frame(self, frame, stamp):
    src, addr = frame.src, frame.address
    if not (src == 0 and addr in _BODY or src == 2 and addr == CAMERA):
      return
    if not math.isfinite(stamp) or stamp <= 0 or addr in self.rows and stamp <= self.rows[addr][0]:
      return
    data = bytes(frame.dat)
    value = None
    if addr in CORNERS:
      # The parking-assist pair 0x165/0x16A is unrelated to these sensors.
      if _valid_fd(addr, data, CORNERS[addr]):
        value = data
    elif addr == CAMERA:
      if _valid_fd(addr, data, 16):
        option, status = data[3] & 3, data[3] >> 2 & 7
        if option == 1 and status in (0, 1, 2):
          value = {'hba': status}
          if status in (1, 2):
            value['highBeam'] = status == 2
    elif len(data) == 8:
      # Only the raw switch code and ambient sensor have DBC definitions.
      # Neither is evidence that a particular headlamp is lit.
      if addr == STALK:
        value = dict(knob=data[2] >> 4 & 3, highForward=bool(data[2] & 4), highBackward=bool(data[3] & 4))
      elif addr == AMBIENT:
        value = dict(dark=bool(data[2] & 8), lightLevel=data[3] + ((data[4] & 3) << 8))
    if value is None:
      self.rows.pop(addr, None)
    else:
      self.rows[addr] = stamp, value

  def snapshot(self, now):
    # No cached raw frame survives a stale observer. Copy on the worker thread
    # so a client can filter by its actual send time without holding the lock.
    self.rows = {k: v for k, v in self.rows.items() if 0 <= now - v[0] < _TTL}
    return (self.session, self.rows.copy()) if self.rows else None


def packet(snapshot, now, *, corners=False):
  if not snapshot or not math.isfinite(now):
    return None
  session, rows = snapshot
  frames, values, ages = [], {}, {}
  newest = 0
  # A fresh explicit CarState wins over an automatic high-beam report.
  for addr in (CORNERS if corners else (STALK, AMBIENT, CAMERA, _ACTUAL)):
    if addr not in rows:
      continue
    stamp, data = rows[addr]
    age = int(now * 1000) - int(stamp * 1000)
    limit = _STATE_TTL if addr == _ACTUAL else _TTL
    if not 0 <= now - stamp < limit or age >= limit * 1000:
      continue
    newest = max(newest, int(stamp * 1000))
    if corners:
      frames.append([0, addr, age, data.hex()])
    else:
      values.update(data)
      ages.update({key: age for key in data})
  if not frames and not values:
    return None
  result = dict(v=1, session=session, tMs=newest, ageMs=int(now * 1000) - newest)
  if corners:
    return dict(result, count=len(frames), frames=frames)
  return dict(result, ages=ages, **values)
