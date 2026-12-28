"""Read-only ramp review. No publisher, write access to Params, or vehicle commands."""
from bisect import bisect_right
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading

from openpilot.selfdrive.carrot.pre_advisory_guard import GAP_LIMIT
from .guidance import Plan
from .shadow116 import approach

RIGHT = (101, 104, 111, 114, 1007)
LEFT = (102, 105, 112, 115, 1006)
CONFIG = ('AutoTurnControl', 'AutoTurnControlTurnEnd', 'AutoNaviSpeedDecelRate', 'AutoCurveSpeedLowerLimit')


def limits(route, step):
  """Take a posted limit only from the first segment of the chosen off-ramp."""
  i = step['at']
  profile = route.get('profile', [])
  if not 0 < i < len(route['path'])-1 or step['type'] != 'off ramp':
    return None
  k = bisect_right([row[0] for row in profile], i)-1
  if k <= 0 or profile[k][0] != i:
    return None
  _, main, rank, use = profile[k-1]
  _, ramp, _, link = profile[k]
  if (rank not in ('trunk', 'motorway') or use != 'road' or link != 'ramp' or
      type(main) is not int or type(ramp) is not int or not 85 < main <= 130 or not 10 <= ramp < main):
    return None
  return main, ramp


def bends(route, step, stop):
  """Use C4's native 30 m window and curvature table on ramp edges only."""
  import numpy as np
  from openpilot.selfdrive.carrot.route_speed import V_CURVE_LOOKUP_BP, V_CRUVE_LOOKUP_VALS
  from openpilot.selfdrive.navigation.vehicle_navi_route import route_curves
  start = step['at']
  for at, _, _, use in route.get('profile', []):
    if at > start and use != 'ramp':
      stop = min(stop, at)
      break
  pts = np.asarray(route['path'][start:stop+1], dtype=float)
  if len(pts) < 4:
    return []
  xy = (pts-pts[0])*[111320*math.cos(math.radians(pts[0,1])), 110900]
  return [(round(d, 1), round(r, 1), round(float(np.interp(1/r, V_CURVE_LOOKUP_BP, V_CRUVE_LOOKUP_VALS)), 1))
          for d, r, _ in route_curves(xy) if r >= 25 and d <= 800]


def preview(distance, main, limit, curves, config, ego):
  """Independent position of entry and each apex. Never treat an entry speed as an immediate setpoint."""
  rate = config.get('AutoNaviSpeedDecelRate', 0)/100
  end = config.get('AutoTurnControlTurnEnd', -1)
  floor = config.get('AutoCurveSpeedLowerLimit', 30)
  if (not 0 < distance <= 800 or not 0 < ego <= 160 or not 85 < main <= 130 or not 10 <= limit < main
      or config.get('AutoTurnControl') not in (2, 3) or not 0 < rate <= 5 or not 0 <= end <= 15 or not 0 <= floor <= 100):
    return None
  entry = approach(distance, limit, rate, end)
  choices = [(approach(distance+d, max(v, floor), rate, end), d, r, max(v, floor))
             for d, r, v in curves if 0 < d and distance+d <= 800 and 25 <= r < 600 and 5 <= v <= 130]
  apex = min(choices, default=None)
  cap = min(entry, apex[0]) if apex else entry
  # A diagnostic of the approach envelope, never a demand to slow for a mainline overspeed.
  return dict(entryM=round(distance), limit=limit, cap=min(main, cap),
              lower=cap < min(main, ego), wideGap=ego-cap > GAP_LIMIT*ego + 1.e-9,
              basis='curve' if cap < entry else 'limit',
              curveKph=round(apex[3]) if apex else None, curveM=round(distance+apex[1]) if apex else None)


def candidate(route, name, direction, reported):
  """The external distance can refer to the first named fork after the ramp nose."""
  p = Plan(route)
  if len(p.steps) < 3:
    return None
  step = p.steps[1]
  pair = limits(route, step)
  if (not pair or step.get('road') != name or not step.get('modifier', '').endswith(direction)
      or not 0 < p.turns[1] <= 800 or len(route['path']) > 512):
    return None
  fork = p.steps[2]
  offset = p.turns[2]-p.turns[1]
  stop = fork['at']
  if abs(p.turns[1]-reported) <= 35:
    offset = 0.
  elif (fork['type'] == 'fork' and fork.get('road') == name and fork.get('modifier', '').endswith(direction)
        and 70 <= offset <= 260 and abs(p.turns[2]-reported) <= 35):
    stop = p.steps[3]['at']
  else:
    return None
  return dict(path=route['path'][:step['at']+1], main=pair[0], limit=pair[1], offset=offset,
              curves=bends(route, step, stop), extent=p.metres[stop]-p.turns[1])


def resolve(rows):
  if not rows:
    return None
  best = max(rows, key=lambda r:r['extent'])
  for row in rows:
    a, b = row['path'][-1], best['path'][-1]
    if (math.hypot((a[0]-b[0])*101000, (a[1]-b[1])*110900) > 12 or
        row['limit'] != best['limit'] or row['main'] != best['main'] or abs(row['offset']-best['offset']) > 15):
      return None
  # Discard arcs that disagree where multiple routes have overlapping coverage.
  if any(abs(d-e) < 45 and abs(v-w) > 10 for row in rows for d, _, v in row['curves'] for e, _, w in best['curves']):
    return None
  return best


def lookup(renderer, fix, name, turn, distance):
  """Only the current fix and upcoming name/side/distance enter this local search."""
  import numpy as np
  from . import directions
  from .offline_route import compute
  class Local:
    def route(self, *args, **kwargs):
      return compute(renderer.actor, *args, **kwargs)
  if turn not in RIGHT+LEFT or not 0 < distance <= 800 or not name:
    return None
  x, y, heading = fix
  side = 'right' if turn in RIGHT else 'left'
  h = math.radians(heading)
  scale = 111320*math.cos(math.radians(y))
  roads, complete = renderer.view_roads(x+math.sin(h)*distance/scale, y+math.cos(h)*distance/110900)
  if not complete:
    return None
  probes = []
  for pts, road in roads:
    if not road.detail.endswith('_link'):
      continue
    xy = np.c_[pts[:,0]*360-180, np.degrees(np.arctan(np.sinh(math.pi*(1-2*pts[:,1]))))]
    for p in xy[[0,len(xy)//2,-1]]:
      dx, dy = (p-[x,y])*[scale,110900]
      front = dx*math.sin(h)+dy*math.cos(h)
      lateral = (dx*math.cos(h)-dy*math.sin(h))*(1 if side=='right' else -1)
      if (max(0, distance-240) < front < distance+470 and -240 < lateral < 390
          and not any(math.hypot((p[0]-q[0])*scale, (p[1]-q[1])*110900) < 60 for q in probes)):
        probes.append(p)
        if len(probes) > 32:
          return None
  matches = []
  for dest in probes:
    try:
      plan = directions(Local(), [[x,y], dest.tolist()], heading, 'fast')
      item = candidate(plan, name, side, distance)
      if item:
        matches.append(item)
    except (RuntimeError, ValueError, KeyError, IndexError):
      continue
  return resolve(matches)


def project(path, fix):
  x, y, course = fix
  sx = 111320*math.cos(math.radians(y))
  remaining = 0.
  best = None
  for a, b in reversed(list(zip(path, path[1:]))):
    dx, dy = (b[0]-a[0])*sx, (b[1]-a[1])*110900
    length = math.hypot(dx, dy)
    if length < .01:
      continue
    u, v = (x-a[0])*sx, (y-a[1])*110900
    fraction = max(0., min(1., (u*dx+v*dy)/length**2))
    error = math.hypot(u-dx*fraction, v-dy*fraction)
    angle = abs((math.degrees(math.atan2(dx, dy))-course+180)%360-180)
    if best is None or error < best[0]:
      best = error, angle, remaining+(1-fraction)*length
    remaining += length
  return best


class CrossCheck:
  """A separate diagnostic. Does not relax route or N16 matching tolerances."""
  def __init__(self):
    self.reset()

  def reset(self):
    self.last, self.count = None, 0

  def update(self, result, fix, stamp, now, accuracy, reported, config, speed):
    hit = project(result['path'], fix) if result and 0 <= now-stamp < .8 and 0 < accuracy <= 5 else None
    if (not hit or hit[0] > 10 or hit[1] > 15 or not 0 < reported <= 800 or
        abs(reported-result['offset']-hit[2]) > 45 or hit[2] < 2):
      self.reset()
      return None
    distance = hit[2]
    if self.last:
      dt = stamp-self.last[0]
      move = self.last[1]-distance
      if not 0 <= dt < 1.5 or abs(move-speed*dt/3.6) > 6 or (dt == 0 and abs(move) > .01):
        self.reset()
        return None
      if dt > 0 and move > 0:
        self.count = min(3, self.count+1)
    else:
      self.count = 1
    self.last = stamp, distance
    if self.count >= 3:
      return preview(distance, result['main'], result['limit'], result['curves'], config, speed)
    return None


def request(root, query):
  # The Valhalla extension runs in its own short-lived, low priority process.
  # Only a bounded local lookup enters its stdin. Never put fixes on the command line.
  features = Path(__file__).resolve().parents[1]
  env = dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1',
             PYTHONPATH=os.pathsep.join([str(features), str(features.parents[4]), os.environ.get('PYTHONPATH','')]))
  run = subprocess.run([sys.executable, '-m', 'sr108.ramp116', str(root)], env=env, check=True, timeout=6,
                       input=json.dumps(query).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
  return json.loads(run.stdout)


class ExitReview:
  """Single outstanding lookup. No route/file retained across a session or a map swap."""
  def __init__(self, root):
    self.root = Path(root)
    self.worker = None
    self.mailbox = None
    self.check = CrossCheck()
    self.reset()

  def reset(self):
    self.epoch = object()
    self.key = self.geometry = None
    self.retry = getattr(self, 'retry', 0.)
    self.check.reset()

  def _run(self, epoch, query):
    try:
      result = request(self.root, query)
    except (ValueError, OSError, subprocess.SubprocessError):
      result = None
    self.mailbox = (epoch, result)

  def sample(self, evidence, measured, car, now, config):
    if not evidence.last or not measured or not config:
      self.reset()
      return None
    stamp, gps = measured
    fix = [gps['longitude'],gps['latitude'],gps['bearingDeg']]
    if (not car.canValid or car.canTimeout or str(car.gearShifter) != 'drive' or not 0 < car.vEgo <= 45 or
        not 0 <= now-stamp < .8 or not 0 < gps['horizontalAccuracy'] <= 5 or not 0 < gps['bearingAccuracyDeg'] <= 15
        or not 0 <= fix[2] <= 360 or not 118 <= fix[0] <= 123 or not 21 <= fix[1] <= 27 or
        not abs(gps['speed']-car.vEgo) <= 4 or not 0 <= now-evidence.last.received*1e-9 < 1.5):
      self.reset()
      return None
    _, _, turn, name = evidence.last.key
    if not evidence.distance and self.key is None:
      return None
    path = self.root / 'taiwan.tar'
    try:
      info = path.stat()
    except OSError:
      self.reset()
      return None
    key = (evidence.last.key, info.st_ino, info.st_mtime_ns)
    if key != self.key:
      self.reset()
      self.key = key
    if not evidence.distance or evidence.reason != 'not_lower':
      # A withdrawn policy or an assembling packet cannot supply a suggestion.
      self.check.reset()
      return None
    if self.mailbox:
      epoch, result = self.mailbox
      self.mailbox = None
      if epoch is self.epoch:
        self.geometry = result
    if not self.geometry and now >= self.retry and not (self.worker and self.worker.is_alive()):
      self.retry = now+3.
      query = dict(fix=fix, name=name, turn=turn, distance=evidence.distance)
      self.worker = threading.Thread(target=self._run, args=(self.epoch, query), daemon=True)
      self.worker.start()
    return self.check.update(self.geometry, fix, stamp, now, gps['horizontalAccuracy'], evidence.distance,
                             config, car.vEgo*3.6)


if __name__ == '__main__':
  from .valhalla_tiles import ValhallaRenderer
  os.nice(12)
  answer = os.fdopen(os.dup(1), 'w')
  os.dup2(2, 1)
  with answer:
    json.dump(lookup(ValhallaRenderer(Path(sys.argv[1])), **json.load(sys.stdin)), answer, allow_nan=False)
