"""Observe only. No PubMaster, CAN, Params writes, network peers or inference on the vehicle."""
from contextlib import closing
from dataclasses import dataclass
import http.client
import json
import os
import time

from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control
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
  """Compare two progress estimates on the selected plan. Return navigation tensors to tests only."""
  def __init__(self, renderer):
    self.renderer = renderer
    self.clear()

  def clear(self):
    self.token = '-'
    self.route = None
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
      self.route = Replay(plan, generation, self.renderer)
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
                v2_turn=parsed.current.turn_type, distance_m=round(ni['maneuverDistance']),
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
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'carrotMan', 'carrotNavi'])
  observer = Observer(ValhallaRenderer(ROOT))
  print(json.dumps(dict(mode='live_shadow', publishes=False)), flush=True)
  while True:
    started = time.monotonic()
    try:
      report, _ = observer.poll(read, lambda: sensors(sm))
    except (ValueError, TypeError, OSError, KeyError, IndexError, RuntimeError, http.client.HTTPException) as exc:
      report, _ = observer.reject('unavailable_' + type(exc).__name__)
    print(json.dumps(report, allow_nan=False), flush=True)
    time.sleep(max(.1, .5 - (time.monotonic()-started)))
