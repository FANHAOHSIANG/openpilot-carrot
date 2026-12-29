import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control
from openpilot.selfdrive.navigation.source import RouteSource

from . import Service, PROTOCOL, register
from .guidance import Plan, Feed, bounded
from .noo_replay import current
from .test_noo import fixture


def sample(sequence=1, generation=1, **kwargs):
  return dict(dict(op='progress', id=sequence, sequence=sequence, generation=generation,
                   state='active', segment=0, fraction=.25, ageMs=50), **kwargs)


class TestFeed(unittest.TestCase):
  def setUp(self):
    self.now = 1.
    self.feed = Feed(lambda: self.now)
    self.plan = Plan(fixture())
    self.owner = object()

  def test_large_routes(self):
    for count in (4096, 4097, 65000):
      path = [[120.1 + i/100000, 24.8] for i in range(count)]
      mid = count//2
      path[mid][1] += .0001
      shortened = bounded(path, [mid, mid+21])
      self.assertEqual(len(shortened), 4096)
      self.assertEqual(shortened, sorted(shortened))
      self.assertIn(path[mid], shortened)
      self.assertIn(path[mid+21], shortened)
      self.assertEqual((shortened[0], shortened[-1]), (path[0], path[-1]))
      plan = fixture()
      plan['path'] = path
      for step, point in zip(plan['steps'], [0, mid, mid+21, count-1], strict=True):
        step['at'] = point
      fields = Plan(plan).fields(mid-1, .9, 10, 1)
      parsed = parse_carrot_navi_control(fields['naviV2'])
      self.assertEqual(len(RouteSource().select(True, parsed)), 4096)
      self.assertEqual(fields['navInstructionCarrot']['maneuverType'], 'off ramp')

  def test_parser(self):
    a = self.plan.fields(0, 0., 1, 1)
    b = self.plan.fields(1, .25, 1, 2)
    parsed = parse_carrot_navi_control(a['naviV2'])
    self.assertTrue(parsed.guidance_active)
    self.assertEqual((parsed.current.turn_type, parsed.next.turn_type), (101, 7))
    self.assertFalse(parsed.vehicle.present)
    self.assertIsNone(parsed.speed.road_limit_kph)
    self.assertLess(b['navInstructionCarrot']['maneuverDistance'], a['navInstructionCarrot']['maneuverDistance'])
    self.assertLess(b['navInstructionCarrot']['timeRemaining'], a['navInstructionCarrot']['timeRemaining'])
    self.assertEqual(self.plan.fields(3, 0., 1, 3)['naviV2']['guidanceCurrent']['turnType'], 7)

  def test_no_fabricated_codes(self):
    plan = fixture()
    plan['steps'][1]['type'] = 'roundabout'
    fields = Plan(plan).fields(0, 0., 1, 1)
    self.assertFalse(parse_carrot_navi_control(fields['naviV2']).current.present)
    self.assertEqual(fields['navInstructionCarrot']['maneuverType'], 'roundabout')

  def test_ownership_and_expiry(self):
    other = object()
    update = self.feed.update
    self.assertEqual(update(self.owner, self.plan, 1, sample())['state'], 'active')
    self.assertEqual(update(other, self.plan, 2, sample(2, 2))['error'], 'occupied')
    self.assertEqual(update(self.owner, self.plan, 1, sample())['error'], 'stale')
    for i, state in enumerate(('waiting', 'off_route', 'replanning'), 2):
      update(self.owner, self.plan, 1, sample(i, state=state))
      self.assertNotIn('naviV2', self.feed.snapshot())
    self.feed.release(self.owner)
    update(other, self.plan, 2, sample(1, 2))
    self.feed.release(self.owner)
    self.assertEqual(self.feed.snapshot()['generation'], 2)
    self.now += 1.96
    self.assertEqual(self.feed.snapshot(), {'state':'expired'})
    self.assertEqual(update(other, self.plan, 2, sample(2, 2))['error'], 'stale')

  def test_reject_invalid(self):
    for segment, fraction in ((True, 0), (-1, 0), (5, 0), (0, float('nan')), (0, 2)):
      with self.assertRaises(ValueError):
        self.plan.fields(segment, fraction, 1, 1)
    self.feed.update(self.owner, self.plan, 1, sample(ageMs=2000))
    self.assertEqual(self.feed.snapshot()['state'], 'waiting')
    self.assertNotIn('navInstructionCarrot', self.feed.snapshot())


class TestLink(unittest.IsolatedAsyncioTestCase):
  async def test_socket(self):
    with TemporaryDirectory() as root:
      app = web.Application()
      register(app, Path(root))
      async with TestClient(TestServer(app)) as client:
        port = client.server.port
        for headers in ({}, {'Origin':'http://localhost', 'X-SR-Guidance':'1'}):
          self.assertEqual((await client.post('/api/sr108/guidance', headers=headers)).status, 403)
        for reason in ('end', 'arrived', 'amap', 'disconnected', 'invalid'):
          ws = await client.ws_connect('/ws/sr108', protocols=(PROTOCOL,), origin='http://localhost')
          with patch.object(Service, 'handle', return_value=fixture()):
            await ws.send_json(dict(id=30, op='route', sync=1))
            generation = (await ws.receive_json())['generation']
          self.assertNotEqual((await asyncio.to_thread(current, port))['state'], 'active')
          await ws.send_json(sample(1, generation))
          self.assertEqual((await ws.receive_json())['state'], 'active')
          saved = await asyncio.to_thread(current, port)
          self.assertEqual((saved['v2_turn'], saved['route_points']), (101, 6))
          if reason != 'disconnected':
            req = sample(2, generation, state=reason)
            if reason == 'invalid':
              req.update(state='active', fraction=42)
            await ws.send_json(req)
            await ws.receive_json()
          await ws.close()
          self.assertEqual(await asyncio.to_thread(current, port), {'state':reason})
        self.assertFalse(list(Path(root).iterdir()))
