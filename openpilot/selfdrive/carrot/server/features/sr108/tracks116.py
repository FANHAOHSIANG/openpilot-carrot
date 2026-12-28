"""Short-lived associations for the SR viewer only. No images or remembered lamp colours."""
from dataclasses import dataclass
import math

from openpilot.selfdrive.ui.onroad.scene_motion import SceneMotion
from openpilot.selfdrive.ui.onroad.scene_signals import signal_motion


@dataclass
class Lamp:
  x: float  # right / forward
  up: float  # up / forward
  horizontal: bool
  distance: float | None
  lenses: frozenset
  color: str
  paired: bool = False
  handoff: bool = False

  def moved(self, speed, rate, elapsed):
    # Do not extrapolate a ray of unknown depth through a nearby junction.
    if self.distance is None and speed*elapsed > 4:
      return None
    a = rate*elapsed
    c, s = math.cos(a), math.sin(a)
    d = speed*elapsed/self.distance if self.distance else 0.
    z = c + s*self.x - d*math.cos(a/2)
    if z < .6:
      return None
    return Lamp((c*self.x-s+d*math.sin(a/2))/z, self.up/z, self.horizontal,
                self.distance*z if self.distance else None, self.lenses, 'unknown')

  def near(self, other):
    return (other is not None and self.horizontal == other.horizontal and
            abs(self.x-other.x) < .023 and abs(self.up-other.up) < .023 and
            (not self.distance or not other.distance or abs(self.distance-other.distance) < 2+.15*self.distance))


def heads(frame, stamp):
  if frame is None or not frame.calibration or frame.inverse is None:
    return []
  ego = signal_motion(frame)
  dt = stamp-frame.stamp
  if ego is None or not (0 <= dt <= .081 and 0 <= ego[0] < 65 and abs(ego[1]) < 1.5):
    return []
  result = []
  for d, x, h, horizontal, color, _, *extra in frame.signals[:12]:
    if d == 'bearing' and len(extra) == 1:
      distance = None
    elif isinstance(d, (int, float)) and 2 < d < 95:
      distance, x, h = d, x/d, (h-frame.calibration[-1])/d
    else:
      continue  # uncalibrated image coordinates never link across lenses
    if not (math.isfinite(x) and math.isfinite(h)):
      continue
    row = Lamp(x, h, horizontal, distance, frozenset((frame.name,)), color)
    projected = row.moved(*ego, dt)
    if projected is not None:
      projected.color = color
      result.append(projected)
  return result


def unique_pairs(left, right):
  edges = [(i,j) for i,a in enumerate(left) for j,b in enumerate(right) if a.near(b)]
  return [(i,j) for i,j in edges if sum(i==k or j==l for k,l in edges) == 1]


def linked_lamps(frames, now, previous, delta, ego):
  road, wide = (heads(frames.get(name), now) for name in ('road','wide'))
  # Avoid silently choosing the first lens colour when matching is ambiguous.
  conflict = any(a.near(b) and a.color != b.color and 'unknown' not in (a.color, b.color) for a in road for b in wide)
  if conflict:
    return [], 'conflict'
  used = set()
  for i, j in unique_pairs(road, wide):
    a, b = road[i], wide[j]
    a.lenses |= b.lenses
    used.add(j)
  current = road + [b for j,b in enumerate(wide) if j not in used]
  state = ''
  if previous and 0 < delta <= .55:
    moved = [old.moved(*ego, delta) for old in previous]
    for i, j in unique_pairs(current, moved):
      cur, old = current[i], previous[j]
      if len(cur.lenses) == 2:
        cur.paired = True
        state = 'paired'
      elif old.paired and cur.lenses < old.lenses:
        cur.handoff = True
        state = state or 'handoff'
  # Only geometry survives. Each lens confirms the current colour independently.
  for head in current:
    head.color = 'unknown'
  return current, state


def lateral_trail(track):
  # SceneMotion has already compensated for our measured speed and yaw, and
  # resets ambiguous assignments. Reject noise, stopped targets and reversals.
  rows = track.samples[-5:]
  if len(rows) >= 4 and rows[-1][0]-rows[0][0] < .55:
    rows = track.samples
  if len(rows) < 4 or track.forward > 36 or abs(track.right) > 10:
    return None
  duration = rows[-1][0]-rows[0][0]
  if not .55 <= duration <= 2.5:
    return None
  avg_t = sum(r[0]-rows[0][0] for r in rows)/len(rows)
  avg_y = sum(r[2] for r in rows)/len(rows)
  offsets = [t-rows[0][0]-avg_t for t, _, _ in rows]
  slope = sum(a*(r[2]-avg_y) for a,r in zip(offsets,rows,strict=True))/sum(a*a for a in offsets)
  error = max(abs(r[2]-avg_y-a*slope) for a,r in zip(offsets,rows,strict=True))
  if not (.5 < abs(slope) < 12 and abs(slope)*duration > .40+.014*track.forward+3*error):
    return None
  if any((b[2]-a[2])*math.copysign(1, slope) < -.08 for a,b in zip(rows, rows[1:])):
    return None
  if (rows[-1][2]-rows[-2][2])*slope <= .15*(rows[-1][0]-rows[-2][0])*slope**2:
    return None
  return [round(slope, 2), [[round(x, 2), round(y, 2)] for _,x,y in rows[-5:]]]


class DisplayTracks:
  def __init__(self):
    self.reset()

  def reset(self):
    self.motion = SceneMotion()
    self.previous = []
    self.last = None
    self.calib = {}
    self.numbers = {}
    self.bike_source = None

  def annotate(self, packet, frames):
    active = {f.name:f for f in frames if packet['sources'].get(f.name) == [f.frame, f.boot_eof]}
    if not active:
      self.reset()
      return
    latest = max(active.values(), key=lambda f: f.boot_eof)
    stamp = latest.stamp
    ego = signal_motion(latest)
    if not ego or not (0 <= ego[0] < 65 and abs(ego[1]) < 1.5) or not latest.calibration:
      self.reset()
      return
    delta = stamp-self.last[0] if self.last else 0.
    if self.last and (not .04 <= delta <= .85 or abs(delta-(latest.boot_eof-self.last[1])*1e-9) > .04):
      self.reset()
    for name, f in active.items():
      old = self.calib.get(name)
      if old and (f.frame <= self.numbers[name] or len(old) != len(f.calibration) or
                  any(abs(a-b) > .004 for a,b in zip(old, f.calibration, strict=True))):
        self.reset()
        break
    self.calib.update({k: f.calibration for k,f in active.items()})
    self.numbers.update({k: f.frame for k,f in active.items()})
    self.last = stamp, latest.boot_eof
    if packet.get('mixedLamp'):
      self.previous = []
    else:
      self.previous, state = linked_lamps(active, stamp, self.previous, delta, ego)
      if state:
        packet['srLamp'] = state
    # Never turn a baseline shift from an unmatched camera into a cut-in.
    source = tuple(sorted(active))
    if source != self.bike_source:
      self.motion = SceneMotion()
      self.bike_source = source
    bikes = [(i, row[:3]) for i, row in enumerate(packet['objects']) if row[0] == 'motorcycle']
    if bikes and self.motion.stamp is not None and stamp-self.motion.stamp < .08:
      # A 20 Hz replay can be faster than the on-device detector. Never
      # duplicate a trail into an unprocessed frame or ignore missing bikes.
      return
    self.motion.update([r for _,r in bikes], stamp, ego)
    trails = [[i, *trail] for (i,_), t in zip(bikes, self.motion.tracks, strict=True) if (trail := lateral_trail(t))]
    if trails:
      packet['srBikeTrails'] = trails[:8]
