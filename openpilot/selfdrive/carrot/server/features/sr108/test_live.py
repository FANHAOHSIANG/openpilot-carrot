import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.navigation.renderer import MapRenderer
from . import PROTOCOL, Service, register
from .guidance import Feed, Plan
from .live import Fix, Observer, read, sensors
from .noo_replay import CachedRoads
from .test_guidance import sample
from .test_noo import fixture, road_file


class Live(unittest.TestCase):
  def setUp(self):
    self.now = 10.
    self.plan = fixture()
    self.fix = Fix(self.plan['path'][0], self.now, 4., 90., 10.)
    self.feed = Feed(lambda: self.now)
    self.owner = object()
    self.route = Plan(self.plan)
    self.feed.update(self.owner, self.route, 1, sample(fraction=0))
    self.observer = Observer(None)

  def check(self, reason, fix=None):
    self.now += .01
    report, tensors = self.observer.poll(self.feed.observe, lambda: (None, fix or self.fix), lambda: self.now)
    self.assertEqual(report['status'], reason)
    self.assertFalse(report['publishes'])
    if reason != 'command_only':
      self.assertFalse(tensors)
    return report

  def test_sensor_priority(self):
    class Sub(dict):
      def update(self, timeout):
        assert timeout == 0
    now = time.monotonic()
    sm = Sub(carrotMan=SimpleNamespace(externalRouteActive=False), carrotNavi=SimpleNamespace(connected=False),
             gpsLocation=SimpleNamespace(hasFix=True, longitude=121., latitude=24., bearingDeg=15., speed=12., horizontalAccuracy=5.))
    sm.valid = sm.alive = dict(carrotMan=True, carrotNavi=True, gpsLocation=True, gpsLocationExternal=False)
    sm.recv_time = dict(gpsLocation=now)
    sm.logMonoTime = dict(gpsLocation=int(now*1e9))
    self.assertEqual(sensors(sm)[1].point, [121., 24.])
    sm['carrotNavi'].connected = True
    self.assertEqual(sensors(sm)[0], 'external_navigation')
    sm['carrotNavi'].connected = False
    sm['carrotMan'].externalRouteActive = True
    self.assertEqual(sensors(sm)[0], 'external_navigation')
    sm['carrotMan'].externalRouteActive = False
    sm['gpsLocation'].hasFix = False
    self.assertEqual(sensors(sm)[0], 'waiting_gps')

  def test_pair_and_replan(self):
    self.assertEqual(self.check('command_only')['v2_turn'], 101)
    self.assertNotIn('plan', self.feed.observe(self.observer.token))
    self.assertNotIn('polyline', self.feed.observe(self.observer.token)['naviV2']['route'])
    self.assertIn('polyline', self.feed.snapshot()['naviV2']['route'])
    self.feed.update(self.owner, self.route, 1, sample(2, state='replanning'))
    self.check('replanning')
    self.feed.update(self.owner, Plan(self.plan), 2, sample(1, 2, segment=3, fraction=0))
    report = self.check('command_only', replace(self.fix, point=self.plan['path'][3]))
    self.assertEqual((report['v2_turn'], report['generation']), (7, 2))
    self.now += 2
    self.check('expired')
    self.assertIsNone(self.feed.plan)

  def test_position_and_turn(self):
    self.check('gps_quality', replace(self.fix, accuracy=90))
    self.check('gps_quality', replace(self.fix, stamp=8))
    self.check('off_route', replace(self.fix, point=[121., 24.]))
    self.check('progress_mismatch', replace(self.fix, point=self.plan['path'][1]))
    self.check('heading_mismatch', replace(self.fix, bearing=270.))
    self.check('command_only')
    self.feed.data['naviV2']['guidanceCurrent']['turnType'] = 12
    self.check('turn_mismatch')
    self.feed.data['naviV2']['guidanceCurrent']['meta'] = {'present': False}
    self.check('unsupported_turn')

  def test_withdraw_during_render(self):
    for state in ('amap', 'off_route', 'replanning', 'arrived', 'end', 'disconnected', 'expired', 'external_navigation'):
      with self.subTest(state=state):
        self.setUp()
        def fetch(token):
          if token != '-':
            if state == 'disconnected':
              self.feed.release(self.owner)
            elif state == 'expired':
              self.now += 2
            elif state != 'external_navigation':
              self.feed.update(self.owner, self.route, 1, sample(2, state=state))
          return self.feed.observe(token)
        def sample_fix():
          if self.observer.token != '-' and state == 'external_navigation':
            return state, None
          return None, self.fix
        report, tensors = self.observer.poll(fetch, sample_fix, lambda: self.now)
        self.assertFalse(tensors)
        self.assertIn(report['status'], ('changed', 'gps_quality', 'external_navigation'))


class LiveLink(unittest.IsolatedAsyncioTestCase):
  async def test_selected_ws_plan_to_model_inputs(self):
    with TemporaryDirectory() as temp:
      root = Path(temp)
      road_file(root)
      app = web.Application()
      register(app, root)
      async with TestClient(TestServer(app)) as client:
        ws = await client.ws_connect('/ws/sr108', protocols=(PROTOCOL,), origin='http://localhost')
        plan = fixture()
        with patch.object(Service, 'handle', return_value=plan):
          await ws.send_json(dict(id=30, op='route', sync=1))
          gen = (await ws.receive_json())['generation']
        await ws.send_json(sample(1, gen, fraction=0))
        self.assertEqual((await ws.receive_json())['state'], 'active')
        observer = Observer(MapRenderer(CachedRoads(root)))
        def poll():
          return observer.poll(lambda token: read(token, client.server.port),
                               lambda: (None, Fix(plan['path'][0], time.monotonic(), 4., 90., 10.)))
        for _ in range(2):
          report, tensors = await asyncio.to_thread(poll)
          self.assertEqual(report['status'], 'paired')
          self.assertEqual(tensors['navigation'].shape, (1, 47))
          self.assertEqual(tensors['nav_map'].shape, (1, 1, 256, 256))
          self.assertIn('k_navigation', tensors)
        await ws.send_json(sample(2, gen, state='amap'))
        await ws.receive_json()
        self.assertEqual((await asyncio.to_thread(poll))[0]['status'], 'amap')
        await ws.close()
