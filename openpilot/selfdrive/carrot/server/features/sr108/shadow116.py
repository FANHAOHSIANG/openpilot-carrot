"""Local observations on the selected Valhalla route, with no publishing interface."""
from bisect import bisect_right
import math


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
  v = target / 3.6
  left = max(0., distance - (end + 2.) * v)
  return round(3.6 * math.sqrt(v*v + 2*decel*left), 1)


class Shadow116:
  def __init__(self, plan, generation):
    from openpilot.selfdrive.carrot.route_curve import RouteCurveSpeed
    from .guidance import Plan
    self.plan = Plan(plan)
    self.profile = plan.get('profile', [])
    self.indices = [p[0] for p in self.profile]
    self.latest = None
    self.curve = RouteCurveSpeed()
    self.curve.set_route([(q['longitude'], q['latitude']) for q in self.plan.points], ('nav', generation))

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
      elif road not in ('motorway','trunk') or use == 'ramp' or not limit or limit <= 85:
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
