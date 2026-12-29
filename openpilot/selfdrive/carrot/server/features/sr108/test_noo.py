import asyncio
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.navigation.renderer import MapRenderer

from . import PROTOCOL, Service, directions, register
from .noo import Replay, n16_spec
from .noo_replay import CachedRoads, log_fixes, model_status, read_next, run, simulated


def fixture():
  # Synthetic local road at the center of a z15 tile in Taiwan.
  z = 2**15
  x, y = 27398, 14043
  lon = (x + .5) * 360 / z - 180
  lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y+.5) / z))))
  path = [[lon + i*.0003, lat] for i in range(6)]
  steps = []
  for start, end, kind, mod in [(0, 2, 'depart', ''), (2, 4, 'off ramp', 'slight right'),
                                 (4, 5, 'fork', 'left'), (5, 5, 'arrive', '')]:
    steps.append(dict(geometry={'coordinates': path[start:end+1]}, maneuver={'type': kind, 'modifier': mod},
                      name='test', duration=(end-start)*2))
  raw = {'routes': [dict(legs=[dict(steps=steps)], duration=10, distance=153)]}
  return directions(SimpleNamespace(route=lambda *a, **k: raw), [path[0], path[-1]], None, 'fast')


def road_file(root):
  # MVT linestring across the tile centre, tagged road/class=primary.
  def field(tag, data):
    return bytes([tag*8+2, len(data)]) + data
  feature = field(2, bytes([0, 0])) + bytes([24, 2]) + field(4, bytes([9, 0, 128, 32, 10, 128, 64, 0]))
  layer = field(1, b'road') + field(2, feature) + field(3, b'class') + field(4, field(1, b'primary')) + bytes([120, 2])
  tile = root / '15/27398/14043.mvt'
  tile.parent.mkdir(parents=True)
  tile.write_bytes(field(3, layer))
  return tile


class TestNoo(unittest.TestCase):
  def setUp(self):
    self.plan = fixture()
    self.p = self.plan['path']

  def test_off_ramp_and_fork(self):
    r = Replay(self.plan, 1)
    self.assertEqual(len(r.nav_route()['coordinates']), 6)
    info, data = r.frame(self.p[0], 1., 1.)
    self.assertEqual(info['command'], 20)
    self.assertEqual(info['navInstructionCarrot']['maneuverModifier'], 'slight right')
    self.assertAlmostEqual(info['navInstructionCarrot']['timeRemaining'], 10.)
    self.assertNotIn('nav_map', data)
    self.assertEqual(data['navigation'].shape, (1, 47))
    self.assertAlmostEqual(float(data['k_navigation'][0,-1]), math.log1p(float(data['navigation'][0,-1])), places=5)
    second, _ = r.frame(self.p[1], 2., 2.)
    self.assertLess(second['distance_m'], info['distance_m'])
    self.assertEqual(r.frame(self.p[3], 3., 3.)[0]['command'], 24)
    self.assertEqual(r.frame(self.p[5], 4., 4.)[0]['status'], 'arrived')
    self.assertEqual(r.frame(self.p[0], 5., 5.)[1], {})

  def test_renderer_to_real_jetlink_views(self):
    with TemporaryDirectory() as tmp:
      root = Path(tmp)
      tile = road_file(root)
      r = Replay(self.plan, 1, MapRenderer(CachedRoads(root)))
      info, data = r.frame(self.p[0], 5., 5.)
      self.assertEqual(info['status'], 'paired')
      self.assertEqual(r.spec.packed_nbytes, 262380)
      self.assertEqual(data['nav_map'].shape, (1, 1, 256, 256))
      self.assertEqual(data['nav_map'].dtype, np.float32)
      self.assertTrue({0, 128, 255}.issubset(np.unique(data['nav_map'])))
      self.assertEqual(data['navigation'][0,20], 1)
      tile.unlink()
      r = Replay(self.plan, 2, MapRenderer(CachedRoads(root)))
      self.assertNotIn('nav_map', r.frame(self.p[1], 6., 6.)[1])

  def test_stale_off_route_reverse_time(self):
    r = Replay(self.plan, 1)
    self.assertEqual(r.frame(self.p[0], 2, 0)[1], {})
    self.assertEqual(r.frame(self.p[1], 1, 1)[1], {})
    self.assertEqual(r.frame([121, 22], 3, 3)[0]['status'], 'off_route')
    self.assertEqual(r.frame([121, math.nan], 4, 4)[1], {})
    self.assertEqual(r.frame(self.p[0], 5, 5)[0]['command'], 20)

  def test_replan_and_stop(self):
    new = fixture()
    new['steps'][1]['modifier'] = 'left'
    fixes = [dict(t=1, point=self.p[0], reference=[1, 'off ramp', 'slight right', 60]),
             dict(t=2, point=self.p[0], replan=new, reference=[0, 'off ramp', 'left', 50]),
             dict(stop=True), dict(t=4, point=self.p[1])]
    with TemporaryDirectory() as tmp:
      rows = list(run(self.plan, None, fixes, Path(tmp)))
      self.assertEqual([r.get('command') for r in rows], [20, 21, None])
      self.assertEqual(rows[1]['generation'], 2)
      self.assertTrue(rows[0]['same_turn'])
      self.assertNotIn('same_turn', rows[1])
      self.assertEqual(json.loads((Path(tmp)/'route-2.json').read_text())['carrotRouteId'], 2)
      with np.load(Path(tmp)/'frame-000001.npz') as data:
        self.assertEqual(data['navigation'][0,20], 0)

  def test_bad_data(self):
    for key, value in [('at', -2), ('at', True), ('modifier', 'unknown'), ('type', 'fake'), ('seconds', math.inf)]:
      plan = fixture()
      plan['steps'][1][key] = value
      with self.assertRaises(ValueError):
        Replay(plan, 1)

  def test_simulated(self):
    route = Replay(self.plan, 1)
    self.assertTrue(list(simulated(route)))
    self.assertEqual(list(run(self.plan, None))[-1]['status'], 'arrived')

  def test_log_reference(self):
    cm = SimpleNamespace(externalRouteActive=True, positionFixMonoTime=1000000000, positionMonoTime=1000000000,
                         positionHeadingValid=True, positionSource='gps', xPosLon=self.p[0][0], xPosLat=self.p[0][1], xPosSpeed=36)
    ni = SimpleNamespace(maneuverType='off ramp', maneuverModifier='slight right', maneuverDistance=60.)
    a = SimpleNamespace(which=lambda: 'carrotMan', logMonoTime=1000000000, valid=True, carrotMan=cm)
    b = SimpleNamespace(which=lambda: 'navInstructionCarrot', logMonoTime=1100000000, valid=True, navInstructionCarrot=ni)
    self.assertTrue(next(run(self.plan, None, log_fixes([a, b])))['same_turn'])
    cm.externalRouteActive = False
    self.assertNotIn('same_turn', next(run(self.plan, None, log_fixes([a, b]))))

  def test_host(self):
    with TemporaryDirectory() as tmp:
      p = Path(tmp)/'model.json'
      for sha, age, status in [(n16_spec().sha256, 0, 'n16'), ('other', 0, 'other_nav_model'),
                               (n16_spec().sha256, 3, 'no_fresh_nav_host')]:
        p.write_text(json.dumps(dict(active=True, nav_model=True, sha256=sha, updated=time.monotonic()-age)))
        self.assertEqual(model_status(p), status)


class TestNextPlan(unittest.IsolatedAsyncioTestCase):
  async def test_local_only_once(self):
    with TemporaryDirectory() as tmp:
      app = web.Application()
      register(app, Path(tmp))
      async with TestClient(TestServer(app)) as client:
        url = '/api/sr108/next-plan'
        self.assertEqual((await client.post(url)).status, 403)
        self.assertEqual((await client.post(url, headers={'X-SR-Replay':'1', 'Origin':'http://localhost'})).status, 403)
        waiter = asyncio.create_task(asyncio.to_thread(read_next, client.server.port))
        service = next(r.handler.__self__ for r in app.router.routes() if r.method == 'POST')
        async with asyncio.timeout(3):
          while service.waiter is None:
            await asyncio.sleep(.01)
        self.assertEqual((await client.post(url, headers={'X-SR-Replay':'1'})).status, 409)
        ws = await client.ws_connect('/ws/sr108', protocols=(PROTOCOL,), origin='http://localhost')
        with patch.object(Service, 'handle', return_value=fixture()):
          await ws.send_json({'op':'route','id':2})
          reply = await ws.receive_json()
        self.assertEqual(reply.pop('id'), 2)
        self.assertEqual(await waiter, reply)
        self.assertIsNone(service.waiter)
        self.assertFalse(list(Path(tmp).iterdir()))
        await ws.close()
