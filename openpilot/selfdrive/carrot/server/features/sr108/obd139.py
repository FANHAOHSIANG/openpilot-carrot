"""Optional paired EV display fed only by the existing obdd live snapshot.

Never touch the diagnostic queue, BLE, ECUs, or persistent settings. Parse a
bounded regular file off-loop, and keep only explicitly allowed measurements.
"""
import asyncio
import json
import math
import os
import re
import stat
import time
import uuid

LIVE = '/dev/shm/obd_diag/live.json'
_MAX = 65536
_LIVE_MS = 3500
# Same source lifetimes as obdd.stale_after(period), including publication lag.
_FAST = 13000
_SLOW = 40000
_MODULE = 190000
_GROUPS = {
  '7E4:0101': (_FAST, {
    'socBms': (0, 100), 'packVoltage': (0, 1000), 'packCurrent': (-1200, 1200),
    'packPower': (-1000, 1000), 'battTempMin': (-60, 120), 'battTempMax': (-60, 120),
    'cellVoltageMin': (1, 5), 'cellVoltageMax': (1, 5), 'auxBatteryVoltage': (0, 25),
    'motorRpmRear': (-32000, 32000), 'motorRpmFront': (-32000, 32000),
    'cumEnergyCharged': (0, 429496730), 'cumEnergyDischarged': (0, 429496730),
  }),
  '7E4:0105': (_SLOW, {
    'socDisplay': (0, 100), 'soh': (0, 120), 'remainingEnergy': (0, 150),
    'availChargePower': (0, 656), 'availDischargePower': (0, 656), 'battHeaterTemp': (-60, 120),
  }),
  '7B3:0100': (_SLOW, {'indoorTemp': (-50, 90), 'outdoorTemp': (-50, 90)}),
}
# obdd merges two independent replies into each flat array. Split them back
# at their original boundaries for independent expiry and no zero padding.
_ARRAYS = (
  ('7E4:0101', _FAST, 'moduleTemps', 0, 5, -60, 120),
  ('7E4:0105', _SLOW, 'moduleTemps', 5, 16, -60, 120),
  ('7E4:0135', _MODULE, 'moduleDeterioration', 0, 16, 0, 120),
  ('7E4:0136', _MODULE, 'moduleDeterioration', 16, 32, 0, 120),
)


def _number(value, lo, hi):
  return type(value) in (int, float) and lo <= value <= hi and math.isfinite(value)


def _read_file():
  fd = os.open(LIVE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
  with os.fdopen(fd, 'rb') as stream:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX:
      return None
    data = stream.read(_MAX + 1)
    return json.loads(data) if len(data) <= _MAX else None


def _read(params):
  """connected is true, false, or None when the link cannot be verified."""
  if not params.get_bool('IsOnroad'):
    return None
  address = params.get('ObdBleAddress')
  if isinstance(address, bytes):
    address = address.decode('ascii')
  now = int(time.monotonic() * 1000)
  if address is None or (isinstance(address, str) and not address.strip()):
    return now, False, False, {}
  if not isinstance(address, str):
    return None
  address = address.strip().upper()
  if not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', address):
    return now, True, None, {}
  try:
    raw = _read_file()
  except (OSError, ValueError, RecursionError):
    raw = None
  if not isinstance(raw, dict) or not _number(raw.get('time'), 1, 1e12):
    return now, True, None, {}
  elapsed = (time.time() - raw['time']) * 1000  # noqa: TID251 obdd uses Unix seconds
  if not 0 <= elapsed < _LIVE_MS:
    return now, True, None, {}
  published = int(time.monotonic() * 1000) - math.ceil(elapsed)
  # obdd derives this local MAC from the BlueZ dev_AA_BB_... path. Its
  # release() clears that path before publishing an explicit failure or off.
  # Never send the identity, error text or any raw payload to the display.
  device, state, connected = raw.get('mac'), raw.get('state'), raw.get('connected')
  if not isinstance(device, str) or not isinstance(state, str) or (device and device.upper() != address):
    return published, True, None, {}
  if connected is False and (state in ('off', 'disconnected') or state.startswith('error:')):
    return published, True, False, {}
  # A verified classic RFCOMM link has no BlueZ path. Only obdd can
  # compare its live socket peer to the selected local address.
  if not device and raw.get('classicConfigured') is not True:
    return published, True, None, {}
  if connected is not True or state != 'polling' or raw.get('profile') != 'ev':
    return published, True, None, {}
  dids = raw.get('dids')
  fields = {}

  def keep(source, ttl, name, value):
    entry = dids.get(source) if isinstance(dids, dict) else None
    if (isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], str) and entry[0]
        and _number(entry[1], 0, ttl / 1000)):
      fields[name] = value, published - math.ceil(entry[1] * 1000), ttl

  for source, (ttl, ranges) in _GROUPS.items():
    for name, bounds in ranges.items():
      value = raw.get(name)
      if _number(value, *bounds):
        keep(source, ttl, name, value)
  for source, ttl, key, start, end, lo, hi in _ARRAYS:
    seq = raw.get(key)
    if isinstance(seq, list) and len(seq) >= end and all(_number(v, lo, hi) for v in seq[start:end]):
      keep(source, ttl, key + ('High' if start else ''), seq[start:end])
  tires = raw.get('tires')
  if (isinstance(tires, list) and len(tires) == 4 and
      all(isinstance(t, list) and len(t) == 2 and _number(t[0], 0, 80) and _number(t[1], -50, 130) for t in tires)):
    keep('7A0:C00B', _SLOW, 'tires', tires)
  return published, True, True, fields


class ObdReader:
  """Share one task per service; never make a GPS response wait for I/O."""
  def __init__(self):
    self.task = self.latest = None
    self.next_read = 0.
    self.session = uuid.uuid4().hex[:16]
    self.disconnected = None

  def read(self, params):
    if self.task and self.task.done():
      try:
        row = self.task.result()
      except Exception:
        row = None
      self.task = None
      if not row or not row[2]:
        self.disconnected = row[0] if row else int(time.monotonic() * 1000)
      elif not self.latest or not self.latest[2]:
        self.session = uuid.uuid4().hex[:16]
      self.latest = row
    now = time.monotonic()
    if not self.task and now >= self.next_read:
      self.next_read = now + .5
      self.task = asyncio.create_task(asyncio.to_thread(_read, params))
    if not self.latest:
      return None
    published, configured, connected, fields = self.latest
    ms = int(now * 1000)
    if not 0 <= ms - published < _LIVE_MS:
      return None
    data = dict(v=1, session=self.session, tMs=published, ageMs=ms-published, configured=configured,
                connected=connected, ages={})
    if connected:
      for name, (value, at, ttl) in fields.items():
        if 0 <= ms - at < ttl and (self.disconnected is None or at > self.disconnected):
          data[name] = value
          data['ages'][name] = ms - at
    return data

  async def close(self):
    if self.task:
      self.task.cancel()
      await asyncio.gather(self.task, return_exceptions=True)
    self.task = self.latest = None
