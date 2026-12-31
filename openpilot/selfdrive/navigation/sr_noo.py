"""Paired offline navigation for JetLink N16. No CAN, route publisher or speed interface."""
import base64
from bisect import bisect_left
import os
from pathlib import Path
import stat
import struct
import time
import weakref

import numpy as np

from openpilot.selfdrive.carrot.sr_pair import replace
from openpilot.selfdrive.navigation.helpers import MAX_NAVIGATION_DISTANCE_M, valhalla_type

# Do not accept other models based only on matching tensor dimensions.
N16 = '01effc679eb46d6036ce0302673a87fe2dcfcc95a679daeeb929679e53c3647a'
ENDPOINT = Path('/dev/shm/carrot-sr-n16/input')
# One atomic tmpfs snapshot per consistent pair. No destination, raw position, route or key.
HEADER = struct.Struct('<4sQQQQQIf')
PIXELS = 256 * 256
COMMANDS = frozenset((9, 10, 11, 13, 14, 15, 16, 20, 21, 23, 24))
MAX_AGE_NS = 500_000_000


def enabled():
  try:
    from openpilot.common.params import Params
    return Params().get_bool('SROfflineNoo') is True
  except Exception:
    return False


def private_directory(path):
  path.parent.mkdir(mode=0o700, exist_ok=True)
  info = path.parent.lstat()
  if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
    raise PermissionError('Private SR runtime directory required')


def candidate(report, tensors, snapshot, fix, now):
  """Only the authenticated automatic worker can hand this to its parent process."""
  if not (report.get('status') == 'paired' and snapshot.get('paired') is True and fix
          and 0 <= now - fix.stamp < .5 and 0 < fix.accuracy <= 5 and 0 <= fix.speed <= 50
          and report['gap_m'] <= 10 and report['lateral_m'] <= 6):
    return None
  current = snapshot['navInstructionCarrot']
  cmd = valhalla_type(current['maneuverType'], current['maneuverModifier'])
  vector, image = tensors['navigation'], tensors['nav_map']
  if (cmd not in COMMANDS or report.get('n16_command') != cmd or vector.shape != (1, 47)
      or np.count_nonzero(vector[0, :-1]) != 1 or vector[0, cmd] != 1
      or image.shape != (1, 1, 256, 256) or not np.isfinite(image).all() or not 0 <= image.min() <= image.max() <= 255):
    return None
  distance = float(vector[0, -1]) * 100.
  if not 0 < distance <= MAX_NAVIGATION_DISTANCE_M or abs(current['maneuverDistance'] - distance) > 11:
    return None
  pixels = image.astype(np.uint8)
  if not pixels.any():
    return None
  return dict(stamp=fix.stamp, distance=distance, speed=fix.speed,
              pixels=base64.b64encode(pixels.tobytes()).decode('ascii'))


class Sender:
  """The SR server is the sole owner. Re-check the live plan after every render."""
  def __init__(self, path=ENDPOINT):
    self.path = path
    private_directory(path)
    self.path.unlink(missing_ok=True)
    self.current = None
    self.last = None
    self.good = 0

  def _send(self, payload):
    try:
      private_directory(self.path)
      if payload:
        replace(self.path, payload)
      else:
        self.path.unlink(missing_ok=True)
      return True
    except OSError:
      return False

  def clear(self):
    if self.current is not None:
      self._send(b'')
    self.current = self.last = None
    self.good = 0

  def close(self):
    self.clear()

  def changed(self, feed):
    if self.last is None:
      return
    snap = feed.snapshot()
    if (feed.owner is None or feed.plan is None or snap.get('paired') is not True or
        snap.get('state') != 'active' or self.last[0] != self._step_key(feed)):
      self.clear()

  @staticmethod
  def _step_key(feed):
    # Match Plan.fields, including the 1 m boundary. Consecutive turns can share a command.
    plan = feed.plan
    i, fraction = feed.progress
    pos = plan.metres[i] + fraction * (plan.metres[i+1] - plan.metres[i])
    step = min(len(plan.steps)-1, bisect_left(plan.turns, pos+1, lo=1))
    return plan.token, feed.latest, step

  def accept(self, feed, token, report, item, now):
    try:
      self._accept(feed, token, report, item, now)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError, struct.error):
      self.clear()

  def _accept(self, feed, token, report, item, now):
    self.changed(feed)
    data = feed.snapshot()
    if (not item or feed.owner is None or feed.plan is None or token != feed.plan.token or
        data.get('paired') is not True or data.get('state') != 'active' or data.get('source') != 'valhalla'
        or report['status'] != 'paired' or report['generation'] != feed.latest or report['sequence'] != feed.sequence
        or not 1.2 < feed.deadline - now <= 2 or not 0 <= now - report['at'] < .5):
      self.clear()
      return
    turn = data['navInstructionCarrot']
    cmd = valhalla_type(turn['maneuverType'], turn['maneuverModifier'])
    distance, speed, stamp = item['distance'], item['speed'], item['stamp']
    if (cmd not in COMMANDS or cmd != report['n16_command'] or report['v2_turn'] != data['naviV2']['guidanceCurrent']['turnType']
        or not 0 < distance <= MAX_NAVIGATION_DISTANCE_M or not 0 <= speed <= 50
        or not abs(turn['maneuverDistance'] - distance) <= 11 or not 0 <= now - stamp < .5):
      self.clear()
      return
    # Neither duplicate heartbeats nor repeated GPS fixes contribute a confirmation.
    # Expiration uses the original GPS and route timestamps, never arrival at modeld.
    key = self._step_key(feed)
    if self.last:
      last_key, seq, fix = self.last
      if key != last_key or seq > feed.sequence or not 0 <= stamp - fix < 1.2:
        self.clear()
      elif seq == feed.sequence or stamp == fix:
        return
    self.last = (key, feed.sequence, stamp)
    self.good += 1
    if self.good < 3:
      return
    image = base64.b64decode(item['pixels'], validate=True)
    if len(image) != PIXELS or not any(image):
      self.clear()
      return
    route = int(token[:16], 16) | (1 << 63)
    expiry = min(feed.deadline - 1.2, stamp + .5, report['at'] + .5)
    if expiry <= now:
      self.clear()
      return
    header = HEADER.pack(b'SRN1', route, feed.sequence, int(stamp*1e9), int(report['at']*1e9),
                         int(expiry*1e9), cmd, distance)
    if self._send(header + image):
      self.current = key
    else:
      self.clear()


class Receiver:
  """Read one complete private tmpfs snapshot. Never wait for a producer."""
  def __init__(self, path=ENDPOINT):
    private_directory(path)
    self.directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    self._close = weakref.finalize(self, os.close, self.directory)
    self.name = path.name
    self.frame = self.identity = None
    self.status = 'waiting'
    self.watermark = time.monotonic_ns()

  def close(self):
    self._close()
    self.directory = -1

  def _read(self):
    try:
      fd = os.open(self.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=self.directory)
    except FileNotFoundError:
      self.identity = None
      return b'' if self.frame else None
    try:
      st = os.fstat(fd)
      if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077 or
          st.st_size != HEADER.size + PIXELS):
        return b''
      identity = st.st_ino, st.st_mtime_ns
      if self.identity == identity:
        return None
      self.identity = identity
      return os.read(fd, HEADER.size + PIXELS)
    finally:
      os.close(fd)

  def update(self, sm, now, eligible):
    try:
      if not eligible:
        self.frame, self.status = None, 'model'
        self.watermark = now
        return
      if not all(sm.valid[k] and sm.alive[k] and 0 <= now - sm.logMonoTime[k] < 250_000_000
                 for k in ('carrotMan', 'carState')):
        self.frame, self.status, self.watermark = None, 'stale', now
        return
      car, cm = sm['carState'], sm['carrotMan']
      if (not car.canValid or car.canTimeout or str(car.gearShifter) != 'drive' or not 0 <= car.vEgo <= 50
          or cm.externalRouteActive or cm.externalNavigationActive or cm.vehicleNaviActive
          or sm.valid['navInstructionCarrot'] or (sm.valid['navRoute'] and len(sm['navRoute'].coordinates))):
        self.frame, self.status, self.watermark = None, 'other_source_or_vehicle', now
        return
      raw = self._read()
      if raw is not None:
        self.frame = None
        if not raw:
          self.watermark = now
        if len(raw) == HEADER.size + PIXELS:
          magic, route, seq, fix, start, end, cmd, distance = HEADER.unpack_from(raw)
          if (magic == b'SRN1' and route and seq and cmd in COMMANDS and 0 < distance <= MAX_NAVIGATION_DISTANCE_M
              and self.watermark < start <= now < end <= min(start, fix) + MAX_AGE_NS and fix <= now):
            image = np.frombuffer(raw, np.uint8, count=PIXELS, offset=HEADER.size).reshape(256, 256)
            if image.any():
              self.frame = (route, fix, start, end, cmd, distance, image, float(car.vEgo))
              self.watermark = start
      if self.frame and now >= self.frame[3]:
        self.frame = None
      self.status = 'paired' if self.frame else 'waiting'
    except (OSError, KeyError, ValueError, TypeError, AttributeError, ArithmeticError, struct.error):
      self.frame, self.status, self.watermark = None, 'unavailable', now

  def select(self, inputs, now):
    if not self.frame or any(k in inputs for k in ('nav_map', 'navigation', 'k_navigation')):
      return inputs, None
    route, fix, start, end, cmd, distance, image, speed = self.frame
    remaining = distance - speed * (now - fix) * 1e-9
    if not max(start, fix) <= now < end or remaining <= 0:
      return inputs, None
    vector = np.zeros(47, dtype=np.float32)
    vector[cmd], vector[-1] = 1., remaining / 100.
    return dict(inputs, nav_map=image, navigation=vector), (route, start, end)


def open_receiver():
  if enabled():
    try:
      return Receiver()
    except OSError:
      pass
  return None
