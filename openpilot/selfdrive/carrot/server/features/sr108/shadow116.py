"""Local observations on the selected Valhalla route, with no publishing interface."""
from bisect import bisect_right
import math

from openpilot.selfdrive.carrot.ramp_pre import ExitFix, RampPre
from openpilot.selfdrive.carrot.ramp_speed import calculate_current_speed


def compressed_edges(edges, n):
  # Retain gaps explicitly. A limit on the next road is not a ramp limit.
  slots = [(None, '', '')] * n
  for edge in edges:
    i, j = edge.get('begin_shape_index'), edge.get('end_shape_index')
    if type(i) is not int or type(j) is not int or not 0 <= i < j <= n:
      continue
    limit = edge.get('speed_limit')
    speed = limit if type(limit) is int and 5 <= limit <= 130 else None
    slots[i:j] = [(speed, str(edge.get('road_class', '')), str(edge.get('use', '')))] * (j-i)
  return [[i, *item] for i, item in enumerate(slots) if i == 0 or item != slots[i-1]]


def approach(distance, target, decel, end):
  # The measured fixed-target ATC distance law. This omits vehicle-specific overrides.
  return round(calculate_current_speed(distance-end*target/3.6, target, 2., decel), 1)


def curve_geometry(points, manoeuvres):
  """Subdivide consistent map arcs, never the original route used for guidance."""
  if not 5 <= len(points) <= 4096:
    return points
  scale = 111320*math.cos(math.radians(points[0][1]))
  edges = [((b[0]-a[0])*scale, (b[1]-a[1])*110900) for a, b in zip(points, points[1:])]
  lengths = [math.hypot(*e) for e in edges]
  def angle(u, v):
    return math.atan2(u[0]*v[1]-u[1]*v[0], u[0]*v[0]+u[1]*v[1])
  turns = [angle(a,b) for a,b in zip(edges, edges[1:])]
  protected = {s['at']+k for s in manoeuvres for k in (-1,0,1)}
  path = [points[0]]
  for i in range(1,len(points)-1):
    a, b, c = points[i-1:i+2]
    change = turns[i-1]
    # No interpolation across missing samples, steps, S-bends or sharp corners.
    if (i in protected or not 2 <= i <= len(points)-3 or
        not 0.02 <= abs(change) <= .40 or
        not all(4 <= x <= 60 for x in lengths[i-2:i+2]) or
        not all(.15 < x/change < 5 for x in (turns[i-2],turns[i]))):
      path.append(b)
      continue
    left, right = lengths[i-1:i+1]
    # Quadratic tangent blend: displacement at the vertex <= 0.65 metres.
    d = min(.44*left, .44*right, 1.30/math.sin(abs(change)/2))
    for j in range(5):
      t = j/4
      u, v = (1-t)**2*d/left, t*t*d/right
      path.append(tuple(y+u*(x-y)+v*(z-y) for x,y,z in zip(a,b,c,strict=True)))
  path.append(points[-1])
  return path if len(path) <= 4096 else points


class Shadow116:
  def __init__(self, plan, generation, ramp_pre=None, token=None):
    from openpilot.selfdrive.carrot.route_curve import RouteCurveSpeed
    from .guidance import Plan
    self.plan = Plan(plan)
    self.route_key = ("offline", token or self.plan.token)
    self.profile = plan.get('profile', [])
    self.indices = [p[0] for p in self.profile]
    self.latest = None
    self.arcs = {}
    self.pre = ramp_pre or RampPre()
    self.session = f"offline/{generation}"
    self.curve = RouteCurveSpeed()
    raw = [(q['longitude'],q['latitude']) for q in self.plan.points]
    geometry = curve_geometry(raw, self.plan.steps) if len(raw)==len(plan['path']) else raw
    self.curve.set_route(geometry, ('nav', generation))

  def edge(self, index):
    k = bisect_right(self.indices, index) - 1
    return self.profile[k][1:] if k >= 0 else (None, '', '')

  def evaluate(self, segment, fraction, fix, now, config, model=None, car=None):
    """All reports are time-local candidates. No fallback to external TBT or a guessed limit."""
    p = self.plan
    pos = p.metres[segment] + fraction*(p.metres[segment+1] - p.metres[segment])
    j = min(len(p.steps)-1, bisect_right(p.turns, pos+1.))
    step, dist = p.steps[j], max(0., p.turns[j]-pos)
    limit, road, use = self.edge(segment)
    post, _, new_use = self.edge(step['at'])
    kind, direction = step['type'], step.get('modifier','')
    ramp = kind == 'off ramp' and direction.endswith(('left','right'))
    out = dict(pre=None, preReason='not_exit', atc=None, curve=None, curveReason='no_model')
    if ramp:
      if dist > 800:
        out['preReason'] = 'outside_800m'
      elif road not in ('motorway','trunk') or use != 'road' or not limit or limit <= 85:
        out['preReason'] = 'unconfirmed_mainline'
      elif not post or new_use != 'ramp':
        out['preReason'] = 'missing_ramp_limit'
      elif post >= limit:
        out['preReason'] = 'no_lower_limit'
      else:
        out.update(pre=post, preReason='exit_limit')
    decel = config.get('AutoNaviSpeedDecelRate', 0) / 100.
    end = config.get('AutoTurnControlTurnEnd', -1)
    target = config.get('AutoTurnControlSpeedTurn', 0)
    if ramp:
      target = post if new_use == 'ramp' else None
    elif kind != 'turn' or direction not in ('left','right','sharp left','sharp right','uturn') or road in ('motorway','trunk'):
      target = None
    if (target and 5 <= target <= 130 and 0 < dist <= 800 and 0 < decel <= 5 and
        0 <= end <= 15 and config.get('AutoTurnControl') in (2,3)):
      out['atc'] = approach(dist, target, decel, end)
    if model is not None and car is not None:
      self.observe_curve(fix, now, config, model, car)
    if self.latest is not None and 0 <= now - self.latest[0] < .2:
      _, result = self.latest
      out['curveReason'] = result.reason
      if result.reason == 'matched' and 0 < result.speed_kph < 250:
        out['curve'] = round(result.speed_kph, 1)
    if out['pre'] is not None and out['atc'] is not None:
      from .ramp116 import bends, preview
      if j not in self.arcs:
        self.arcs[j] = bends(p.geometry, step, p.steps[j+1]['at']) if j+1 < len(p.steps) else []
      ego = (car.vEgo if car is not None else fix.speed)*3.6
      review = preview(dist, limit, post, self.arcs[j], self.pre.settings(config), ego)
      if (review and 0 <= now-fix.stamp < .8 and 0 < fix.accuracy <= 5 and
          (car is None or (car.canValid and not car.canTimeout and str(car.gearShifter) == 'drive'
                           and abs(car.vEgo-fix.speed) <= 4))):
        match = ExitFix(self.route_key, fix.stamp, p.metres[-1]-pos, tuple(p.geometry['path'][step['at']]), dist)
        decision = self.pre.choose(self.session, ego, review, source='offline', fix=match)
        if decision:
          out['rampPreview'] = decision
          out['preApproach'] = review['cap']
    if 'rampPreview' not in out:
      self.pre.interrupt()
    return out

  def observe_curve(self, fix, now, config, model, car):
    if model is None or car is None or not 0 < fix.accuracy <= 12:
      self.latest = None
      return
    if self.curve.last_model_time == model[0]:
      return
    result = self.curve.update(now=now, position=fix.point, heading=fix.bearing, position_time=fix.stamp,
        model=model[1], model_time=model[0], v_ego=car.vEgo, a_ego=car.aEgo, speed_ratio=car.vCluRatio,
        sensitivity=config.get('AutoCurveSpeedFactor',100)/100., map_factor=config.get('MapTurnSpeedFactor',100)/100.,
        lower_limit_kph=config.get('AutoCurveSpeedLowerLimit',30))
    self.latest = now, result
