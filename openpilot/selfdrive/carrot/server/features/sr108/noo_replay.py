"""Local, read-only N16 preflight. Never publish a message, select a model or connect to a vehicle."""
import argparse
from contextlib import closing, ExitStack
import http.client
import json
import os
from pathlib import Path
import time

import numpy as np

from openpilot.selfdrive.navigation.jetlink_demand import jetlink_map_demand, STATUS
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.renderer import MapRenderer

from . import ROOT, directions, valid_xy
from .noo import Replay, n16_spec
from .offline_route import OfflineRouter, STYLES, network
from .valhalla_tiles import ValhallaRenderer


class FileSource:
  def __init__(self, path):
    self.file = path.open('rb')
    self.size = os.fstat(self.file.fileno()).st_size

  def read(self, offset, length):
    return os.pread(self.file.fileno(), length, offset)

  def close(self):
    self.file.close()


class CachedRoads:
  """Reuse fresh Mapbox Streets tiles without network, writes, eviction or an API key."""
  min_zoom, max_zoom = 0, 16

  def __init__(self, root):
    self.root = root

  def get(self, zoom, x, y):
    path = self.root / str(zoom) / str(x) / f'{y}.mvt'
    try:
      stat = path.stat()
      if stat.st_size <= 2 * 1024 * 1024 and 0 <= time.time() - stat.st_mtime < 30 * 86400:
        return path.read_bytes()
    except OSError:
      pass
    return None


def model_status(path=STATUS):
  if not jetlink_map_demand(path):
    return 'no_fresh_nav_host'
  try:
    return 'n16' if json.loads(path.read_text())['sha256'] == n16_spec().sha256 else 'other_nav_model'
  except (OSError, KeyError, TypeError, ValueError):
    return 'unknown'


def current(port=7000):
  with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=3)) as conn:
    conn.request('POST', '/api/sr108/guidance', headers={'X-SR-Guidance': '1'})
    response = conn.getresponse()
    if response.status != 200:
      raise ValueError(f'guidance HTTP {response.status}')
    data = json.loads(response.read(1_000_000))
  if data.get('state') != 'active':
    return {'state': data['state']}
  from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control
  from openpilot.selfdrive.navigation.source import RouteSource
  parsed = parse_carrot_navi_control(data['naviV2'])
  if parsed is None or not parsed.route.present or not parsed.guidance_active:
    raise ValueError('invalid Navi V2 snapshot')
  coords = RouteSource().select(True, parsed)
  ni = data['navInstructionCarrot']
  return dict(state='active', source=data['source'], generation=data['generation'], sequence=data['sequence'],
              route_points=len(coords), turn=ni['maneuverType'], modifier=ni['maneuverModifier'],
              distance_m=round(ni['maneuverDistance']), remaining_m=parsed.route.remaining_distance_m,
              v2_turn=parsed.current.turn_type if parsed.current.present else None, publishes=False)


def read_next(port=7000):
  # Explicit loopback, no redirects or environment proxy.
  with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=65)) as conn:
    conn.request('POST', '/api/sr108/next-plan', headers={'X-SR-Replay': '1'})
    response = conn.getresponse()
    if response.status != 200:
      raise ValueError(f'next-plan HTTP {response.status} (408: no new route, 409: already waiting)')
    return json.loads(response.read(5_000_001))


def log_fixes(events):
  """Use the original fused position time. Compare against the recorded external source only."""
  fix = instruction = None
  external = False
  for ev in events:
    t = ev.logMonoTime * 1e-9
    if ev.which() == 'carrotMan':
      cm = ev.carrotMan
      external = ev.valid and getattr(cm, 'externalRouteActive', False)
      if not external:
        instruction = None
      fix = None
      if (ev.valid and cm.positionFixMonoTime > 0 and (not cm.positionSource or cm.positionHeadingValid)):
        fix = (cm.positionMonoTime * 1e-9, cm.positionFixMonoTime * 1e-9, [cm.xPosLon, cm.xPosLat], cm.xPosSpeed / 3.6)
    elif ev.which() == 'navInstructionCarrot':
      if ev.valid and external:
        ni = ev.navInstructionCarrot
        instruction = (t, ni.maneuverType, ni.maneuverModifier, ni.maneuverDistance)
      else:
        instruction = None
      if fix and 0 <= t - fix[0] < .5:
        yield dict(t=t, fix=fix[1], point=fix[2], speed=fix[3], reference=instruction)


def simulated(route):
  # Sample route points at <=50 m spacing, with shorter intervals at turns.
  for distance in np.unique(np.r_[np.arange(0, route.at[-1], 50.), route.at]):
    point = [float(np.interp(distance, route.track.distance, x)) for x in route.track.route.T]
    yield dict(point=point, t=float(distance / 15.), speed=15.)
    if route.ended:
      break


def run(plan, renderer, fixes=None, out=None):
  generation = 1
  route = Replay(plan, generation, renderer)
  def save_plan():
    if out:
      (out / f'route-{generation}.json').write_text(json.dumps(route.nav_route()))
  save_plan()
  if fixes is None:
    fixes = simulated(route)
  for n, fix in enumerate(fixes):
    if fix.get('stop'):
      yield {'status': 'stopped', 'generation': generation}
      break
    if 'replan' in fix:
      generation += 1
      route = Replay(fix['replan'], generation, renderer)
      save_plan()
    t = fix['t']
    info, tensors = route.frame(fix['point'], t, fix.get('fix', t), fix.get('speed', 0.))
    info.update(frame=n, t=t)
    ref = fix.get('reference')
    if ref and 'navInstructionCarrot' in info and 0 <= t-ref[0] < 2:
      ni = info['navInstructionCarrot']
      info.update(same_turn=(ni['maneuverType'], ni['maneuverModifier']) == tuple(ref[1:3]),
                  distance_delta_m=round(ni['maneuverDistance'] - ref[3], 1))
    if out and tensors:
      np.savez_compressed(out / f'frame-{n:06d}.npz', **tensors)
    yield info


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  source = parser.add_mutually_exclusive_group(required=True)
  source.add_argument('--live', action='store_true', help='check active SR109 against independent C4 GPS in a read-only process')
  source.add_argument('--current', action='store_true', help='inspect the current SR109 snapshot through the existing Navi V2 parser')
  source.add_argument('--wait', action='store_true', help='observe just the next SR108 plan within 60 s')
  source.add_argument('--plan', type=Path, help='local SR108 JSON response')
  source.add_argument('--points', type=float, nargs=4, metavar=('LON', 'LAT', 'END_LON', 'END_LAT'))
  source.add_argument('--check', action='store_true', help='check the selected JetLink SHA and N16 contract only')
  parser.add_argument('--style', choices=STYLES, default='fast')
  tiles = parser.add_mutually_exclusive_group()
  tiles.add_argument('--pmtiles', type=Path, help='local Protomaps .pmtiles instead of SR108 roads')
  tiles.add_argument('--cached', action='store_true', help='read existing C4 tile cache instead of SR108 roads')
  parser.add_argument('--out', type=Path, help='new private directory for route, frames and instructions')
  traces = parser.add_mutually_exclusive_group()
  traces.add_argument('--trace', type=Path, help='JSONL position samples, replan or stop events')
  traces.add_argument('--rlog', type=Path, help='local rlog with external nav and fused fixes')
  args = parser.parse_args()
  if args.live:
    if any((args.trace, args.rlog, args.pmtiles, args.cached, args.out)):
      parser.error('--live uses C4 GPS and local SR roads only, without disk output')
    from .live import main as observe
    observe()
    return
  if args.current:
    print(json.dumps(current(), ensure_ascii=False))
    return
  spec = n16_spec()
  print(json.dumps(dict(host=model_status(), target=spec.sha256, packed_bytes=spec.packed_nbytes,
                        mode='offline_replay', publishes=False)), flush=True)
  if args.check:
    return
  if args.wait:
    print('等待 SR108 下一次算路，限 60 秒。只回放該次規劃，不追蹤導航狀態。', flush=True)
    plan = read_next()
  elif args.plan:
    plan = json.loads(args.plan.read_text())
  else:
    points = [args.points[:2], args.points[2:]]
    if not all(map(valid_xy, points)):
      parser.error('expected two Taiwan longitude/latitude pairs')
    with closing(OfflineRouter(ROOT)) as router:
      plan = directions(router, points, None, args.style)
  with ExitStack() as stack:
    if args.pmtiles:
      renderer = MapRenderer(stack.enter_context(closing(PMTiles(FileSource(args.pmtiles)))))
    elif not args.cached and network(ROOT):
      renderer = ValhallaRenderer(ROOT)
    else:
      renderer = MapRenderer(CachedRoads(Path(os.getenv('CARROT_MAP_TILE_CACHE') or '/data/media/0/carrot/map_tiles')))
    print('Road source:', type(renderer.archive).__name__)
    fixes = None
    if args.rlog:
      from openpilot.tools.lib.logreader import LogReader
      fixes = log_fixes(LogReader(str(args.rlog.resolve(strict=True)), sort_by_time=True))
    elif args.trace:
      fixes = map(json.loads, stack.enter_context(args.trace.open()))
    report = None
    if args.out:
      args.out.mkdir(mode=0o700)
      report = stack.enter_context((args.out / 'instructions.jsonl').open('x'))
    counts = dict(frames=0, paired=0, commands=0, compared=0, same_turn=0)
    for info in run(plan, renderer, fixes, args.out):
      counts['frames'] += 1
      counts['paired'] += int(info.get('map_valid', False))
      counts['commands'] += int(info.get('command') is not None)
      counts['compared'] += int('same_turn' in info)
      counts['same_turn'] += int(info.get('same_turn', False))
      if report:
        print(json.dumps(info, allow_nan=False), file=report)
    print(json.dumps(counts))
    if not counts['frames']:
      raise SystemExit('No usable samples')
    if not counts['paired']:
      raise SystemExit('No valid road tiles/pose pairs. Navigation map unavailable.')


if __name__ == '__main__':
  main()
