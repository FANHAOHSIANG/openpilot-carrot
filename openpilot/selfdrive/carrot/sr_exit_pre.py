"""Opt-in SR off-ramp PRE. Geometry comes from C4, never from display estimates."""
from contextlib import closing
import http.client
import json
import math
import threading
import time

from openpilot.selfdrive.carrot.pre_advisory_guard import DEFAULT_GAP_PERCENT, ExitSchedule, NO_LIMIT_KPH
from openpilot.selfdrive.carrot.ramp_speed import calculate_current_speed

_EXIT_REJECTS = ('no_route', 'unpaired', 'route_stale', 'off_route', 'replanning', 'waiting', 'no_exit',
                 'too_far', 'not_ramp', 'no_profile', 'road_type', 'invalid_limit', 'geometry')


def _measure(diag, name, value, scale=1):
  """Bounded, rounded observations only. Never feed these values into a gate."""
  if type(value) in (int, float) and 0 <= value < math.inf:
    diag[name] = round(min(65534, value*scale))


def read_exit():
  # No DNS, proxies, redirects, retries, persistent logs or destination storage.
  with closing(http.client.HTTPConnection('127.0.0.1', 7000, timeout=.12)) as conn:
    conn.request('POST', '/api/sr108/guidance', headers={'X-SR-Guidance': '1', 'X-SR-Exit': '1', 'X-SR-Exit-Diag': '1'})
    response = conn.getresponse()
    if response.status != 200:
      return None
    raw = response.read(8193)
    if len(raw) > 8192:
      return None
    return json.loads(raw)


class ExitReader:
  """The 20 Hz service never waits for a socket, map lookup or HTTP response."""
  def __init__(self):
    self.worker = None
    self.until = 0.
    self.latest = None

  def _run(self):
    while time.monotonic() < self.until:
      start = time.monotonic()
      try:
        item = read_exit()
      except (OSError, ValueError, http.client.HTTPException, RecursionError):
        item = None
      self.latest = (start, item)
      time.sleep(.12)
    self.latest = None

  def sample(self, now):
    self.until = now + .5
    if self.worker is None or not self.worker.is_alive():
      self.latest = None
      self.worker = threading.Thread(name='sr-exit', target=self._run, daemon=True)
      self.worker.start()
    entry = self.latest
    return entry[1] if entry and 0 <= now-entry[0] < .35 else None


def project(window, gps, diag=None):
  """Match the device fix independently of SR progress, including direction."""
  if diag is None:
    diag = {}
  diag['reason'] = 'geometry'
  if not 2 <= len(window) <= 81:
    return None
  x, y = gps.longitude, gps.latitude
  scale = 111320 * math.cos(math.radians(y))
  matches = []
  nearest = math.inf
  for (ax, ay, a), (bx, by, b) in zip(window, window[1:]):
    dx, dy = (bx-ax)*scale, (by-ay)*110900
    length = math.hypot(dx, dy)
    if not (.01 < length <= 500 and abs(b-a-length) < .5):
      return None
    u, v = (x-ax)*scale, (y-ay)*110900
    t = (u*dx+v*dy) / length**2
    # Do not clamp a vehicle beyond the split to the last mainline point.
    if not 0 <= t <= 1:
      continue
    error = math.hypot(u-t*dx, v-t*dy)
    angle = abs((math.degrees(math.atan2(dx, dy))-gps.bearingDeg+180) % 360-180)
    if error < nearest:
      nearest, nearest_angle = error, angle
    if error <= 7 and angle <= 15:
      matches.append(a+t*(b-a))
  # Report the nearest perpendicular projection, independent of whether the
  # original matching rule can use that segment. Never expose a route point.
  if nearest < math.inf:
    _measure(diag, 'lateralDm', nearest, 10)
    _measure(diag, 'headingDeg', nearest_angle)
  if not matches:
    diag['reason'] = 'no_projection' if nearest == math.inf else 'lateral' if nearest > 7 else 'heading'
    return None
  if max(matches)-min(matches) > 3:
    diag['reason'] = 'ambiguous'
    return None
  diag.pop('reason', None)
  return matches[0]


class SRExit:
  """Independent lease, confirmation, rate and gap protection for the selected SR exit."""
  def __init__(self, percent=DEFAULT_GAP_PERCENT):
    self.reader = ExitReader()
    self.schedule = ExitSchedule(percent)
    self.reset()

  def reset(self):
    self.diag = {'reason': 'inactive', 'count': 0}
    self.last = None
    self.count = 0
    self.distance = 0
    self.reason = 'inactive'
    # Cancel pending votes on loss of route, GPS, longitudinal control or ownership.
    return self.schedule.withdraw()

  def update(self, sm, service, now_ns, decel, end):
    # Keep a tick-local snapshot so that reset() can still clear all control
    # state without losing the reason why this particular sample was rejected.
    diag = {}
    try:
      value = self._update(sm, service, now_ns, decel, end, diag)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, ArithmeticError, RuntimeError):
      diag['reason'] = 'invalid_input'
      value = self.reset()
    diag.setdefault('reason', self.reason)
    diag['count'] = self.count
    self.diag = diag
    return value

  def _update(self, sm, service, now_ns, decel, end, diag):
    def reject(reason):
      diag['reason'] = reason
      return self.reset()

    now = now_ns * 1e-9
    car = sm['carState']
    if service not in ('gpsLocation', 'gpsLocationExternal'):
      return reject('no_gps')
    if not 0 < decel <= 5 or not 0 <= end <= 15:
      return reject('config')
    if not all(sm.valid[k] and sm.alive[k] and 0 <= now_ns-sm.logMonoTime[k] < 300_000_000
               for k in ('carState', 'carControl', 'selfdriveState')):
      return reject('car_stale')
    if not car.canValid or car.canTimeout:
      return reject('can')
    if str(car.gearShifter) != 'drive':
      return reject('gear')
    if car.standstill:
      return reject('standstill')
    if car.brakePressed:
      return reject('brake')
    if car.gasPressed:
      return reject('gas')
    if not sm['carControl'].longActive:
      return reject('long_inactive')
    if not sm['selfdriveState'].enabled:
      return reject('disengaged')
    if sm.alive['carrotNavi'] and sm.valid['carrotNavi'] and sm['carrotNavi'].connected:
      return reject('external_nav')
    gps, stamp = sm[service], sm.logMonoTime[service] * 1e-9
    speed = car.vEgo
    if not sm.valid[service] or not sm.alive[service] or not gps.hasFix:
      return reject('gps_invalid')
    _measure(diag, 'gpsAgeMs', now-stamp, 1000)
    if not 0 <= now-stamp < .8:
      return reject('gps_stale')
    if not 118 <= gps.longitude <= 123 or not 21 <= gps.latitude <= 27 or not 0 <= gps.bearingDeg <= 360:
      return reject('gps_invalid')
    _measure(diag, 'gpsAccDm', gps.horizontalAccuracy, 10)
    if not 0 < gps.horizontalAccuracy <= 5:
      return reject('gps_accuracy')
    if not 0 < gps.bearingAccuracyDeg <= 15:
      return reject('gps_heading')
    if not 0 < speed <= 160/3.6 or not 0 < gps.speed or not abs(speed-gps.speed) <= 3:
      return reject('gps_speed')
    row = self.reader.sample(now)
    if not isinstance(row, dict) or not row:
      return reject('no_data')
    if 'reject' in row:
      return reject(row['reject'] if row['reject'] in _EXIT_REJECTS else 'invalid_input')
    session, seq, observed = row['token'], row['seq'], row['stamp']
    main, limit, split = row['main'], row['limit'], row['exit']
    if (not isinstance(session, str) or len(session) != 32 or type(seq) is not int or seq <= 0
        or type(row['index']) is not int or row['index'] <= 0):
      return reject('invalid_input')
    if not 0 <= now-observed < 1.2:
      return reject('route_stale')
    if type(main) is not int or type(limit) is not int or not 85 < main <= 130 or not 10 <= limit < main or limit % 10:
      return reject('invalid_limit')
    if not 0 < split-row['pos'] <= 850:
      return reject('distance')
    # SR's progress estimate is distinct from independently projected distanceM.
    diag.update(mainKph=main, targetKph=limit, routeM=round(split-row['pos']))
    pos = project(row['window'], gps, diag)
    if pos is None:
      return self.reset()
    if not abs(pos-row['pos'] - speed*(stamp-observed)) <= 12:
      return reject('progress')
    distance = split-pos-speed*(now-stamp)
    if not 0 < distance <= 850:
      return reject('distance')
    diag['distanceM'] = round(distance)
    key = (session, row['index'], split, main, limit)
    previous = self.last
    record = True
    if not previous or previous[0] != key:
      self.reset()
      self.count = 1
    else:
      _, old_seq, old_time, old_pos, old_stamp, old_fix, old_speed = previous
      dt, ds = observed-old_time, stamp-old_stamp
      if (seq < old_seq or ds < 0 or ds > 1.2 or dt < 0 or dt > 1.2
          or (seq == old_seq and (dt or row['pos'] != old_pos))):
        return reject('timing')
      # One app heartbeat and one distinct matching device fix per vote.
      if seq > old_seq and ds > 0:
        moved = row['pos']-old_pos
        actual = pos-old_fix
        mean = .5*(speed+old_speed)
        if not .1 <= dt <= 1.2:
          return reject('timing')
        if moved <= 0 or actual <= 0 or abs(moved-mean*dt) > 6 or abs(actual-mean*ds) > 6:
          return reject('motion')
        self.count = min(3, self.count+1)
      else:
        record = False
    if record:
      self.last = (key, seq, observed, row['pos'], stamp, pos, speed)

    self.distance = round(distance)
    self.target_kph = limit  # Display the ramp sign separately from the evolving approach cap.
    self.reason = 'checking'
    if self.count < 3 or distance > 800 or split-row['pos'] > 800:
      if self.count >= 3:
        diag['reason'] = 'too_far'
      return self.schedule.withdraw()
    # The configured gap guard applies to the current distance-law proposal, not the
    # posted limit hundreds of metres ahead. Never reuse an old preview cap.
    ego = car.vEgo * 3.6
    # 0.65 m/s^2 = 2.34 km/h per second, leaving margin below the
    # shared 3 km/h/s slew for tracking lag on a long approach.
    raw = calculate_current_speed(distance-end*limit/3.6, limit, 2., min(.65, decel))
    if raw >= main or (raw >= ego and self.schedule.key != key):
      self.reason = 'not_lower'
      return self.schedule.withdraw()
    # exit_snapshot supplies only the selected plan's next explicit
    # off-ramp and matching road-to-ramp boundary. Sign changes cannot
    # establish a different split. Count only a new progress/fix pair.
    target = self.schedule.guard.admit(session, ego, raw, exit_key=key[:3], sample=(seq, observed, stamp), fresh=record)
    _measure(diag, 'proposalKph', raw)
    if ego > 0:
      _measure(diag, 'gapBp', abs(raw-ego)/ego, 10000)
    self.reason = self.schedule.guard.reason
    if target == NO_LIMIT_KPH:
      return self.schedule.clear_rate()
    self.reason = 'exit_rate'
    # A cap already tracking this split is still binding just below the
    # posted speed. Do not keep ratcheting it down with the cluster ratio,
    # or oscillate between the driver's set speed and the ramp speed.
    bound = ego if self.schedule.key != key else max(ego, target)
    return self.schedule.slew(key, now_ns, bound, target)
