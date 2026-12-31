"""SR route checks. Only the paired auto worker can return a private N16 candidate to its parent."""
from contextlib import closing
from dataclasses import dataclass
import http.client
import json
import math
import os
import time

from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control
from openpilot.selfdrive.carrot.ramp_pre import RampPre
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.source import RouteSource

from . import ROOT
from .guidance import TURN
from .noo import Replay, finite
from .valhalla_tiles import ValhallaRenderer


@dataclass(frozen=True)
class Fix:
  point: list
  stamp: float
  accuracy: float
  bearing: float
  speed: float


def read(token, port=7000):
  with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=1)) as conn:
    conn.request('POST', '/api/sr108/guidance', headers={'X-SR-Guidance': '1', 'X-SR-Observe': token})
    response = conn.getresponse()
    if response.status != 200:
      raise ValueError('no guidance')
    raw = response.read(8_000_001)
    if len(raw) > 8_000_000:
      raise ValueError('oversized plan')
    return json.loads(raw)


def sensors(sm):
  sm.update(0)
  if not sm.valid['carrotMan'] or not sm.alive['carrotMan']:
    return 'waiting_carrot', None
  if sm['carrotMan'].externalRouteActive or (sm.alive['carrotNavi'] and sm.valid['carrotNavi'] and sm['carrotNavi'].connected):
    return 'external_navigation', None
  service = latest_gps_source(sm)
  if service is None:
    return 'waiting_gps', None
  gps = sm[service]
  return None, Fix([gps.longitude, gps.latitude], sm.logMonoTime[service]*1e-9,
                   gps.horizontalAccuracy, gps.bearingDeg, gps.speed)


def good_fix(fix, now):
  return (fix is not None and 0 <= now-fix.stamp < 1.5 and 0 < fix.accuracy <= 12
          and 0 <= fix.bearing <= 360 and finite(fix.speed) and fix.speed >= 0)


class Observer:
  """Compare two progress estimates on the selected plan. The caller decides whether to submit a verified pair."""
  def __init__(self, renderer):
    self.renderer = renderer
    self.ramp_pre = RampPre()
    self.clear()

  def clear(self):
    self.ramp_pre.interrupt()
    self.token = '-'
    self.route = None
    self.shadow = None
    self.sequence = 0

  def reject(self, reason, clear=True):
    if clear:
      self.clear()
    elif self.route is not None:
      self.route.encoder.reset()
    return {'status': reason, 'publishes': False}, {}

  def frame(self, data, fix, now):
    if data['state'] != 'active':
      return self.reject(data['state'])
    if not 0 < data['deadline']-now <= 2.:
      return self.reject('expired')
    if not good_fix(fix, now):
      return self.reject('gps_quality')
    generation, sequence = data['generation'], data['sequence']
    parsed = parse_carrot_navi_control(data['naviV2'])
    if (data['source'] != 'valhalla' or not parsed or parsed.session_id != f'sr-{generation}'
        or parsed.off_route or not parsed.guidance_active or not parsed.route.present
        or parsed.route.sequence != sequence or parsed.speed.present or parsed.vehicle.present):
      return self.reject('invalid_v2')
    if data['token'] != self.token:
      self.clear()
      points = RouteSource().select(True, parsed)
      plan = data['plan']
      if (len(points) < 2 or any([p['longitude'], p['latitude']] != plan['path'][i]
                                 for i, p in ((0, points[0]), (-1, points[-1])))):
        return self.reject('geometry')
      from .shadow116 import Shadow116
      self.route = Replay(plan, generation, self.renderer)
      self.shadow = Shadow116(plan, generation, self.ramp_pre, data['token'])
      self.token = data['token']
    if self.route.generation != generation or sequence < self.sequence:
      return self.reject('stale')
    self.sequence = sequence
    if not parsed.current.present:
      return self.reject('unsupported_turn', False)
    i, fraction = data['progress']
    track = self.route.track
    if type(i) is not int or not 0 <= i < len(track.distance)-1 or not finite(fraction) or not 0 <= fraction <= 1:
      return self.reject('invalid_progress')
    expected = track.distance[i] + fraction*(track.distance[i+1]-track.distance[i])
    previous = track.progress
    info, tensors = self.route.frame(fix.point, now, fix.stamp, fix.speed)
    if not tensors:
      return self.reject(info['status'], info['status'] != 'off_route')
    lon, lat, _ = track.pose(track.progress)
    lateral = math.hypot((fix.point[0]-lon)*111320*math.cos(math.radians(lat)), (fix.point[1]-lat)*110900)
    if lateral > min(12., max(6., 1.5*fix.accuracy)):
      track.progress = previous
      return self.reject('lateral_mismatch', False)
    ni = info['navInstructionCarrot']
    kind = ni['maneuverType'], ni['maneuverModifier']
    gap = abs(float(track.progress - expected))
    if gap > 20 or abs(ni['maneuverDistance'] - parsed.current.distance_m) > 21 + ni['maneuverDistance']*.003:
      track.progress = previous
      return self.reject('progress_mismatch', False)
    if fix.speed >= 3:
      bearing = track.pose(track.progress)[2]
      if abs((fix.bearing-bearing+180) % 360 - 180) > 65:
        track.progress = previous
        return self.reject('heading_mismatch', False)
    if parsed.current.sequence != sequence or TURN.get(kind) != parsed.current.turn_type:
      return self.reject('turn_mismatch', False)
    return dict(status=info['status'], generation=generation, sequence=sequence, gap_m=round(gap, 1),
                accuracy_m=round(fix.accuracy, 1), lateral_m=round(lateral, 1), v2_turn=parsed.current.turn_type, distance_m=round(ni['maneuverDistance']),
                n16_command=info['command'], publishes=False), tensors

  def poll(self, fetch, sample, clock=time.monotonic):
    data = fetch(self.token)
    if data['state'] != 'active':
      return self.reject(data['state'])
    reason, fix = sample()
    if reason:
      return self.reject(reason)
    report, tensors = self.frame(data, fix, clock())
    if not tensors:
      return report, {}
    # Cold tile loads may outlive a lease, a turn, a source switch or a replan.
    after = fetch(self.token)
    reason, latest = sample()
    now = clock()
    if reason or not good_fix(fix, now) or not good_fix(latest, now):
      return self.reject(reason or 'gps_quality')
    if (after['state'] != 'active' or after['token'] != self.token or
        after['sequence'] != self.sequence or now >= min(data['deadline'], after['deadline'])):
      return self.reject('changed', after.get('token') != self.token)
    return report, tensors


def main():
  import openpilot.cereal.messaging as messaging
  if hasattr(os, 'sched_getaffinity'):
    little = os.sched_getaffinity(0) & {0, 1, 2, 3}
    if little:
      os.sched_setaffinity(0, little)
  os.nice(15)
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'carrotMan', 'carrotNavi', 'carState', 'modelV2'])
  from openpilot.common.params import Params
  params = Params()
  from .ramp116 import read_config
  extra = ('AutoTurnControlSpeedTurn', 'AutoCurveSpeedFactor', 'MapTurnSpeedFactor')
  refresh = 0.
  observer = Observer(ValhallaRenderer(ROOT))
  print(json.dumps(dict(mode='live_shadow', publishes=False)), flush=True)
  auto = os.getenv('SR_AUTOCHECK') == '1'
  model_pipe = auto and os.getenv('SR_MODEL_PIPE') == '1'
  if model_pipe:
    from openpilot.selfdrive.navigation.sr_noo import candidate
    from .noo_replay import model_status
  parent = os.getppid()
  streak = 0
  last_stamp = last_progress = last_generation = None
  while not auto or (parent != 1 and os.getppid() == parent):
    started = time.monotonic()
    fast = False
    try:
      first = {}
      sample = []
      def fetch(token):
        data = read(token)
        if auto and not data.get('paired'):
          return {'state': 'withdrawn'}
        if not first:
          first.update(data)
        return data

      def capture():
        reason, fix = sensors(sm)
        sample.append(fix)
        return reason, fix

      report, tensors = observer.poll(fetch, capture)
      if auto and not first:
        return
      if started >= refresh:
        config = read_config(params, extra, review=observer.ramp_pre, sm=sm)
        refresh = started + 5.
      if auto:
        stamp = sample[0].stamp if sample and sample[0] else None
        if report['status'] not in ('paired', 'command_only') or last_generation != first.get('generation'):
          streak = 0
          last_stamp = last_progress = None
        if report['status'] in ('paired', 'command_only'):
          current = float(observer.route.track.progress)
          if last_stamp is not None and (stamp < last_stamp or stamp-last_stamp >= 1.5 or
              abs(current-last_progress) > 10 + (sample[0].speed+5)*(stamp-last_stamp)):
            report, _ = observer.reject('position_jump')
            streak = 0
          else:
            if last_stamp != stamp:
              streak += 1
            if streak < 3:
              report['status'] = 'checking'
          last_stamp, last_progress, last_generation = stamp, current, first['generation']
        if report['status'] == 'paired':
          report['speed_kph'] = round(3.6*sample[0].speed)
          if observer.shadow and sm.valid['carState'] and sm.alive['carState']:
            report['shadow'] = observer.shadow.evaluate(*first['progress'], sample[0], time.monotonic(), config, car=sm['carState'])
        if 'shadow' not in report:
          observer.ramp_pre.interrupt()
        if model_pipe and model_status() == 'n16':
          fast = True
          if report['status'] == 'paired':
            report['_n16'] = candidate(report, tensors, first, sample[0], time.monotonic())
        report.update(at=started, deadline=first.get('deadline', 0), generation=first.get('generation'), sequence=first.get('sequence'))
    except (ValueError, TypeError, OSError, KeyError, IndexError, RuntimeError, http.client.HTTPException) as exc:
      report, _ = observer.reject('unavailable_' + type(exc).__name__)
    print(json.dumps(report, allow_nan=False), flush=True)
    # Geometry validation requires four distinct model observations with <200 ms gaps.
    # Only a live N16 receiver needs more than the normal 2 Hz review cadence.
    until = max(time.monotonic() + .1, started + (.2 if fast else .5))
    while time.monotonic() < until:
      time.sleep(min(.055, max(0., until-time.monotonic())))
      if not auto or not observer.shadow or time.monotonic() >= report.get('deadline', 0):
        continue
      reason, point = sensors(sm)
      now = time.monotonic()
      if reason or not good_fix(point, now) or not all(sm.valid[k] and sm.alive[k] for k in ('carState','modelV2')):
        observer.shadow.latest = None
        continue
      observer.shadow.observe_curve(point, now, config, (sm.logMonoTime['modelV2']*1e-9, sm['modelV2']), sm['carState'])
