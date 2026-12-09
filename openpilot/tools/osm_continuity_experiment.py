"""Read-only OSM source-switch audit and synthetic bend-evidence comparison.

Offline research ONLY. No speed output, control integration or actuator changes.
Inputs for the audit are allowlisted segment-relative telemetry; the synthetic
experiment is not a reconstruction of unlogged OSM bend identities.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path

CURVE = {'osm', 'vturn', 'atc', 'atc2', 'hda_curve', 'hda_ramp'}


def finite(x):
  return type(x) in (int, float) and math.isfinite(x)


def source(r):
  s = r.get('source')
  return ('osm' if r.get('geometry') == 'osm' else 'route_unknown') if s == 'route' else s


def audit(rows):
  """One segment only; count samples, not independent events or failures."""
  # Preserve arrival order and invalid samples as barriers; never sort across a discontinuity.
  rows = [r for r in rows if r.get('kind') == 'speed']
  out = Counter()
  for a, b in zip(rows, rows[1:]):
    if not (a.get('valid') is True and b.get('valid') is True and finite(a.get('t')) and finite(b.get('t')) and 0 <= a['t'] < b['t'] and b['t'] - a['t'] <= .20):
      continue
    x, y = source(a), source(b)
    if x == y or x not in CURVE or y not in CURVE:
      continue
    out['curve_switch'] += 1
    if not all(finite(r.get('target')) for r in (a, b)):
      out['unknown_target'] += 1
      continue
    big = abs(b['target'] - a['target']) >= 10
    if big:
      out['curve_large_jump'] += 1
    if {x, y} != {'osm', 'vturn'}:
      continue
    out['osm_vturn_switch'] += 1
    if big:
      out['osm_vturn_large_jump'] += 1
    p, q = a.get('route'), b.get('route')
    if a.get('geometry') != 'osm' or b.get('geometry') != 'osm' or not all(finite(v) and 0 <= v <= 250 for v in (p, q)):
      label = 'unknown_route'
    elif p < 250 <= q:
      label = 'withdrawal'
    elif q < 250 <= p:
      label = 'reappearance'
    elif max(p, q) < 250:
      label = 'both_finite'
    else:
      label = 'both_unavailable'
    out[label] += 1
    if big:
      out[label + '_large_jump'] += 1
      if label == 'both_finite' and a.get('reason') == b.get('reason') == 'matched':
        out['both_finite_matched_large_jump'] += 1
  return dict(out)


class FixedBins:
  """Isolated reference of the pinned fixed-key evidence accounting."""
  def __init__(self):
    self.evidence = {}

  def step(self, now, stations):
    keys = {(math.floor(s / 10), sign) for s, sign in stations}
    self.evidence = {k: v for k, v in self.evidence.items() if now - v[1] <= .20}
    confirmed = False
    for k in keys:
      first, _, n = self.evidence.get(k, (now, now, 0))
      self.evidence[k] = (first, now, n + 1)
      confirmed |= now - first >= .30 - 1e-9 and n + 1 >= 4
    return confirmed


class ContinuousEvidence:
  """Synthetic shadow hypothesis: bounded station association, not a speed cap.

  Keep only fresh current observations in a single known route, with consistent
  direction. Require an unambiguous one-to-one match in both directions and a
  bounded displacement from the initial anchor (no chained drift). Missing,
  stale, duplicated or changed-route observations clear the evidence. A single
  continuous track is not proof of a safe curve or of actual map correctness.
  """
  def __init__(self, radius=2.5):
    if not finite(radius) or not 0 < radius <= 2.5:
      raise ValueError('invalid experiment radius')
    self.radius = radius
    self.reset()

  def reset(self):
    self.route = None
    self.last = None
    self.tracks = []

  def step(self, t, route, stations, *, fresh=True):
    if (fresh is not True or not finite(t) or t < 0 or type(route) is not str or not route.strip()
        or not isinstance(stations, (list, tuple)) or not stations
        or any(not isinstance(pair, (list, tuple)) or len(pair) != 2
               or not finite(pair[0]) or type(pair[1]) is not int or pair[1] not in (-1, 1) for pair in stations)):
      self.reset()
      return False
    if self.last is not None and (t <= self.last or t - self.last > .20 or route != self.route):
      self.reset()
    self.route, self.last = route, t
    stations = [tuple(pair) for pair in stations]
    if len(set(stations)) != len(stations):
      self.reset()
      return False
    eligible = [[i for i, (anchor, previous, sign, first, n) in enumerate(self.tracks)
                 if sign == d and abs(s - previous) <= self.radius and abs(s - anchor) <= self.radius]
                for s, d in stations]
    counts = Counter(i for matches in eligible for i in matches)
    new = []
    for (s, d), matches in zip(stations, eligible):
      if len(matches) == 1 and counts[matches[0]] == 1:
        anchor, _, _, first, n = self.tracks[matches[0]]
        new.append((anchor, s, d, first, n + 1))
      else:
        new.append((s, s, d, t, 1))
    self.tracks = new
    return any(t - first >= .30 - 1e-9 and n >= 4 for _, _, _, first, n in new)


def synthetic():
  # Ten distinct samples at 20 Hz: a small station displacement straddles a
  # fixed-bin edge. Ground truth identity is stipulated for this toy scenario.
  cases = {
    'stable': [(0.05*i, 'A', [(9.8, 1)], True) for i in range(10)],
    'bin_edge': [(0.05*i, 'A', [(9.8 if i < 4 else 10.2, 1)], True) for i in range(10)],
    'direction_change': [(0.05*i, 'A', [(9.8, 1 if i < 5 else -1)], True) for i in range(10)],
    'route_change': [(0.05*i, 'A' if i < 5 else 'B', [(9.8, 1)], True) for i in range(10)],
    'dropout': [(0.05*i, 'A', [(9.8, 1)] if i != 5 else [], i != 5) for i in range(10)],
    'drift': [(0.05*i, 'A', [(9.8+i*.65, 1)], True) for i in range(10)],
    'ambiguous': [(0.05*i, 'A', [(9.8, 1)] if i < 5 else [(9.7, 1), (9.9, 1)], True) for i in range(10)],
  }
  result = {}
  for name, samples in cases.items():
    a, b, prior = FixedBins(), ContinuousEvidence(), None
    ref, shadow = [], []
    for t, route, obs, fresh in samples:
      # The surrounding production route logic resets on route changes and
      # invalid geometry; do not misrepresent the fixed-key comparison.
      if route != prior or not fresh or not obs:
        a = FixedBins()
      prior = route
      ref.append(a.step(t, obs) if fresh else False)
      shadow.append(b.step(t, route, obs, fresh=fresh))
    result[name] = {'fixed_confirmed': sum(ref), 'shadow_confirmed': sum(shadow),
                    'frames': len(samples), 'fixed_trace': ref, 'shadow_trace': shadow}
  return result


def self_test():
  r = synthetic()
  assert r['stable']['fixed_trace'] == r['stable']['shadow_trace']
  assert r['bin_edge']['shadow_confirmed'] > r['bin_edge']['fixed_confirmed']
  for name in ('direction_change', 'route_change', 'dropout', 'drift', 'ambiguous'):
    assert not any(r[name]['shadow_trace']), name
  c = ContinuousEvidence()
  for i in range(7): c.step(i*.05, 'A', [(9.8, 1)])
  assert not c.step(.30, 'A', [(9.8, 1)])  # duplicate time
  assert not c.step(.60, 'A', [(9.8, 1)])  # stale gap
  assert not c.step(.65, 'A', [(9.8, 1)], fresh=False)
  assert not c.step(.70, 'A', [(float('nan'), 1)])
  assert not c.step(.75, 'A', [(9.8, 1), (9.8, 1)])
  a = dict(kind='speed', t=0., valid=True, source='route', geometry='osm', route=60., target=60, reason='matched')
  b = dict(a, t=.05, source='vturn', route=250., target=90, reason='bend_unconfirmed')
  assert audit([a, b])['withdrawal_large_jump'] == 1
  assert audit([a, dict(b, valid=False)]) == {}
  assert audit([a, dict(b, t=.5)]) == {}
  assert audit([a, dict(b, geometry='nav')])['unknown_route_large_jump'] == 1
  assert audit([a, dict(a, t=float('nan'), valid=False), b]) == {}
  assert audit([b, a]) == {}
  for bad in ([(9.8, True)], [(9.8,)], [(9.8, 1.0)]):
    c = ContinuousEvidence()
    assert not any(c.step(i*.05, 'A', bad) for i in range(10))
  assert not ContinuousEvidence().step(-1, 'A', [(9.8, 1)])
  assert not ContinuousEvidence().step(0, ['A'], [(9.8, 1)])
  print('23 checks passed (synthetic and audit; no vehicle control)')


def main():
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument('inputs', nargs='*', type=Path, help='one allowlisted JSONL per segment; deduplicate before use')
  p.add_argument('--self-test', action='store_true')
  p.add_argument('--synthetic', action='store_true')
  a = p.parse_args()
  if a.self_test: self_test()
  if a.synthetic: print(json.dumps(synthetic(), indent=2, allow_nan=False))
  if a.inputs:
    total = Counter()
    for path in a.inputs:
      with path.open(encoding='utf-8') as f: total.update(audit([json.loads(line) for line in f if line.strip()]))
    print(json.dumps(dict(total), indent=2, allow_nan=False))
  if not (a.self_test or a.synthetic or a.inputs): p.error('choose an input or experiment')


if __name__ == '__main__':
  main()
