"""Offline-only event audit of allowlisted, segment-relative JSONL telemetry.

No command output, Params, messaging or vehicle integration. Thresholds select
review samples only; they are not vehicle control settings. Missing data is
unknown, not a negative observation. Run with --self-test for synthetic tests.
"""
import argparse
from bisect import bisect_right
from collections import Counter
import json
import math
import re
from pathlib import Path

CURVE = frozenset(('atc', 'route', 'vturn', 'hda_curve', 'hda_ramp'))
FLAGS = ('gas', 'brake', 'steer')
GATES = ('session_latched', 'gap_over_20pct', 'inactive', 'ego_unavailable', 'no_session', 'within_gap_not_exit_verified')
# seconds: causal pairing freshness by message family
AGE = {'control': .10, 'speed': .20, 'model': .20, 'radar': .20}


def number(v):
  return type(v) in (int, float) and math.isfinite(v)


def stream(rows, kind):
  return sorted((r for r in rows if r.get('kind') == kind and number(r.get('t'))), key=lambda r: r['t'])


def sampler(rows):
  ts = [r['t'] for r in rows]
  def get(t, age):
    i = bisect_right(ts, t) - 1
    if i < 0 or t - ts[i] > age or rows[i].get('valid') is not True:
      return {}
    return rows[i]
  return get


def gate_name(value):
  # Older carrot_serv appended route= without a separating space.
  return next((g for g in GATES if value in (g, g + 'route')), '')


def parse_speed_debug(debug):
  gate = re.search(r'pre_gate=(\w+)', debug)
  route = re.search(r'route=([\d.]+) rc=(?:osm/([^/]+)/)?([^:/ ]+):(-?\d+)m/', debug)
  return {'pre_gate': gate_name(gate[1]) if gate else '',
          'geometry': ('osm' if route[2] else 'nav') if route else None,
          'reason': route[3] if route else None}


def known_source(r):
  src = r.get('source')
  if src == 'route':
    return 'osm' if r.get('geometry') == 'osm' else 'nav_route' if r.get('geometry') == 'nav' else 'route_unknown'
  return src if src in CURVE or src in ('road', 'gas', 'pre', 'sdi', 'school') else 'unknown'


def lane_proxy(r):
  vals = [r.get(k) for k in ('center5', 'width5', 'pl', 'pr')]
  if all(number(v) for v in vals) and 2.7 <= vals[1] <= 4.5 and min(vals[2:]) >= .8 and max(vals[2:]) <= 1 and r.get('lane_change') == 0:
    return abs(vals[0])
  return None


def audit(rows):
  """One segment only. No inference across a missing segment boundary."""
  car = stream(rows, 'car')
  other = {k: sampler(stream(rows, k)) for k in AGE}
  events = []
  gates = Counter()
  statuses = Counter()
  switches = Counter()
  prev = None
  for r in stream(rows, 'speed'):
    if r.get('valid') is not True:
      prev = None
      continue
    gate = gate_name(r.get('pre_gate'))
    if gate:
      gates[gate] += 1
    if r.get('geometry') == 'osm' and isinstance(r.get('reason'), str):
      reason = r['reason']
      if reason in ('matched', 'no_route', 'model_mismatch', 'bend_unconfirmed', 'bend_confirming', 'coarse_straight', 'coarse_route', 'repeated_model', 'short_route', 'short_model', 'stale_position', 'stale_model', 'confirming', 'off_road', 'ambiguous_road'):
        statuses[reason] += 1
      else:
        statuses['other'] += 1
    src = known_source(r)
    if prev and 0 < r['t'] - prev['t'] <= .20 and src != known_source(prev):
      old = known_source(prev)
      if src in ('osm', 'nav_route', 'atc', 'vturn', 'hda_curve', 'hda_ramp') and old in ('osm', 'nav_route', 'atc', 'vturn', 'hda_curve', 'hda_ramp'):
        switches[f'{old}->{src}'] += 1
    prev = r
  for flag in FLAGS:
    runs = []
    start = end = prev_t = None
    for r in car:
      t = r['t']
      # A known False may be a brief release within a burst; missing/unknown
      # samples and invalid telemetry must never bridge two observed presses.
      observed = r.get('valid') is True and type(r.get(flag)) is bool
      gap = prev_t is not None and t - prev_t > .10
      prev_t = t
      if not observed or gap or (end is not None and t - end > .25):
        if start is not None:
          runs.append((start, end))
        start = end = None
      if observed and r.get(flag) is True:
        if start is None:
          start = t
        end = t
    if start is not None:
      runs.append((start, end))
    # A burst of short pedal/steering applications is counted once.
    for start, end in runs:
      if end - start < .12:
        continue
      before = [r for r in car if start - 1.0 <= r['t'] < start]
      if (not before or start - before[0]['t'] < .8 or start - before[-1]['t'] > .10
          or any(r.get('valid') is not True or r.get(flag) is not False for r in before)
          or any(b['t'] - a['t'] > .10 for a, b in zip(before, before[1:]))):
        # A held pedal at the segment boundary or unknown onset is not an intervention.
        continue
      pre = before[-1]
      ctl = other['control'](pre['t'], AGE['control'])
      spd = other['speed'](pre['t'], AGE['speed'])
      active = ctl.get('lat' if flag == 'steer' else 'long')
      if active is not True:
        continue
      ego, yaw, target = pre.get('ego'), pre.get('yaw'), spd.get('target')
      curve = number(ego) and ego >= 10 and number(yaw) and abs(yaw) * ego / 3.6 >= .35
      src = known_source(spd)
      if not curve and src not in ('osm', 'nav_route', 'atc', 'vturn', 'hda_curve', 'hda_ramp'):
        continue
      radar = other['radar'](pre['t'], AGE['radar'])
      lead = radar.get('lead') if type(radar.get('lead')) is bool else None
      cmd = ctl.get('cmd')
      model0 = lane_proxy(other['model'](pre['t'], AGE['model']))
      model1 = lane_proxy(other['model'](end + .5, AGE['model'])) if car and end + .5 <= car[-1]['t'] else None
      gap = ego - target if number(ego) and number(target) else None
      label = 'curve_' + flag
      if flag == 'gas' and number(cmd) and cmd < -.3 and number(gap) and gap >= 5:
        label = 'gas_during_decel'
      ego, target, cmd = (v if number(v) else None for v in (ego, target, cmd))
      events.append({'t': round(start, 3), 'duration': round(end-start, 3), 'kind': flag, 'label': label,
                     'ego': ego, 'target': target, 'source': src, 'cmd': cmd, 'lead': lead,
                     'lane_proxy_before_m': model0, 'lane_proxy_after_m': model1})
  return {'events': sorted(events, key=lambda e: e['t']), 'pre_gates': dict(gates), 'osm_reasons': dict(statuses), 'curve_source_switches': dict(switches)}


def self_test():
  assert sampler([{'t': 1., 'valid': True, 'x': 1}, {'t': 2., 'valid': True, 'x': 2}])(1.9, .2) == {}
  assert sampler([{'t': 1., 'valid': True}, {'t': 1.1, 'valid': False}])(1.11, .2) == {}
  assert known_source({'source': 'route', 'geometry': 'osm'}) == 'osm'
  assert known_source({'source': 'route'}) == 'route_unknown'
  assert lane_proxy({'center5': .4, 'width5': 3.5, 'pl': .9, 'pr': .9, 'lane_change': 0}) == .4
  assert lane_proxy({'center5': .4, 'width5': 3.5, 'pl': .1, 'pr': .9, 'lane_change': 0}) is None
  rows = []
  for i in range(201):
    t = i / 100
    rows.extend([{'kind': 'car', 't': t, 'valid': True, 'gas': 1 <= t < 1.3, 'brake': False, 'steer': False, 'ego': 70., 'yaw': .03},
                 {'kind': 'control', 't': t, 'valid': True, 'long': True, 'lat': True, 'cmd': -1.},
                 {'kind': 'speed', 't': t, 'valid': True, 'source': 'route', 'geometry': 'osm', 'target': 55., 'pre_gate': 'session_latched'}])
  out = audit(rows)
  assert len(out['events']) == 1 and out['events'][0]['label'] == 'gas_during_decel'
  assert out['events'][0]['lead'] is None and out['pre_gates']['session_latched'] == 201
  assert not audit([r for r in rows if r['kind'] != 'control'])['events']
  assert not audit([dict(r, gas=True) if r['kind'] == 'car' else r for r in rows])['events']
  assert not audit([r for r in rows if r['kind'] != 'car' or r['t'] >= .8])['events']
  assert parse_speed_debug('pre_gate=session_latchedroute=250.0 rc=osm/road_matched/no_route:0m/250kph/e0.0') == {'pre_gate': 'session_latched', 'geometry': 'osm', 'reason': 'no_route'}
  assert parse_speed_debug(' pre_gate=session_latched route=250.0 rc=osm/road_matched/no_route:0m/250kph/e0.0')['pre_gate'] == 'session_latched'
  # No evidence from the future, stale controls or invalid controls.
  for predicate in (lambda r: r['t'] >= 1.0, lambda r: r['t'] < .8):
    assert not audit([r for r in rows if r['kind'] != 'control' or predicate(r)])['events']
  assert not audit([dict(r, valid=False) if r['kind'] == 'control' else r for r in rows])['events']
  assert not audit([dict(r, long=False) if r['kind'] == 'control' else r for r in rows])['events']
  assert not audit([r for r in rows if r['kind'] != 'car' or not .65 <= r['t'] <= .8])['events']
  assert not audit([dict(r, gas=None) if r['kind'] == 'car' and .9 <= r['t'] < 1 else r for r in rows])['events']
  # Two short true intervals separated by unknown or missing telemetry must
  # not fabricate a continuous qualifying intervention.
  assert not audit([dict(r, gas=None) if r['kind'] == 'car' and 1.1 <= r['t'] < 1.2 else r for r in rows])['events']
  assert not audit([r for r in rows if r['kind'] != 'car' or not 1.1 <= r['t'] < 1.2])['events']
  # A short, actually observed release is still a single burst.
  assert len(audit([dict(r, gas=False) if r['kind'] == 'car' and 1.1 <= r['t'] < 1.2 else r for r in rows])['events']) == 1
  print('22 synthetic assertions passed; offline only')


def interpolate5(line):
  xs, ys = list(line.x), list(line.y)
  for x0, x1, y0, y1 in zip(xs, xs[1:], ys, ys[1:]):
    if all(number(v) for v in (x0, x1, y0, y1)) and x0 <= 5 <= x1 and x1 > x0:
      return y0 + (y1-y0)*(5-x0)/(x1-x0)
  return None


def from_rlog(path):
  # Import only in a configured openpilot offline environment, not in a daemon.
  from openpilot.tools.lib.logreader import LogReader
  rows = []
  origin = None
  for msg in LogReader(str(path.resolve()), sort_by_time=True):
    kind = msg.which()
    if kind not in ('carState', 'carControl', 'carrotMan', 'radarState', 'modelV2'):
      continue
    if origin is None:
      origin = msg.logMonoTime
    r = {'t': (msg.logMonoTime-origin)/1e9, 'valid': bool(msg.valid)}
    if kind == 'carState':
      c = msg.carState
      r.update(kind='car', ego=c.vEgo*3.6, yaw=c.yawRate, gas=c.gasPressed, brake=c.brakePressed, steer=c.steeringPressed)
    elif kind == 'carControl':
      c = msg.carControl
      r.update(kind='control', lat=c.latActive, long=c.longActive, cmd=c.actuators.accel)
    elif kind == 'carrotMan':
      c = msg.carrotMan
      r.update(kind='speed', source=c.desiredSource, target=c.desiredSpeed, **parse_speed_debug(c.szPosRoadName))
    elif kind == 'radarState':
      r.update(kind='radar', lead=msg.radarState.leadOne.status)
    else:
      m = msg.modelV2
      r.update(kind='model')
      if len(m.laneLines) >= 3 and len(m.laneLineProbs) >= 3:
        left, right = interpolate5(m.laneLines[1]), interpolate5(m.laneLines[2])
        if left is not None and right is not None:
          r.update(center5=(left+right)/2, width5=right-left, pl=m.laneLineProbs[1], pr=m.laneLineProbs[2], lane_change=0 if str(m.meta.laneChangeState) == 'off' else 1)
    rows.append(r)
  return rows


def main():
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument('input', nargs='?', type=Path, help='allowlisted segment-relative JSONL, one segment per file')
  p.add_argument('--self-test', action='store_true')
  p.add_argument('--rlog', type=Path, help='single local rlog.zst; requires openpilot environment')
  args = p.parse_args()
  if args.self_test:
    self_test()
  elif args.rlog:
    if not args.rlog.is_file():
      p.error('--rlog requires a local file')
    print(json.dumps(audit(from_rlog(args.rlog)), allow_nan=False, indent=2))
  elif args.input:
    with args.input.open(encoding='utf-8') as f:
      print(json.dumps(audit([json.loads(line) for line in f if line.strip()]), allow_nan=False, indent=2))
  else:
    p.error('input, --rlog or --self-test required')


if __name__ == '__main__':
  main()
