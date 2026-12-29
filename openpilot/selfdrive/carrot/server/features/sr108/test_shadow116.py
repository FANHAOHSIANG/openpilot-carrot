import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from . import data, search
from .live import Fix
from .shadow116 import Shadow116, compressed_edges, curve_geometry
from .test_noo import fixture


class TestRoadReview(unittest.TestCase):
  def setUp(self):
    self.plan = fixture()
    self.plan['profile'] = compressed_edges([
      dict(begin_shape_index=0, end_shape_index=2, road_class='motorway', use='road', speed_limit=110),
      dict(begin_shape_index=2, end_shape_index=4, road_class='trunk', use='ramp', speed_limit=40)
    ], len(self.plan['path']))
    self.fix = Fix(self.plan['path'][0], 5., 3., 90., 20.)
    self.config = dict(AutoTurnControl=2, AutoNaviSpeedDecelRate=120, AutoTurnControlTurnEnd=2, AutoTurnControlSpeedTurn=10)

  @unittest.skipUnless(os.getenv('SR108_TEST_DATA'), 'Taiwan data required')
  def test_address_suggestion(self):
    root = Path(os.environ['SR108_TEST_DATA'])
    real = search(root, '新竹市東區光復路二段101號', None)[0]
    typo = search(root, '新竹市東區光複路二段101號', None)[0]
    self.assertEqual(typo['place_name'], real['place_name'])
    self.assertEqual(typo['match_confidence'], 'spelling')
    self.assertEqual(real['match_confidence'], 'exact')
    self.assertNotEqual(typo['accuracy'], real['accuracy'])

  def test_preview(self):
    s = Shadow116(self.plan, 1)
    a = s.evaluate(0, 0, self.fix, 5., self.config)
    self.assertEqual(a['pre'], 40)
    self.assertGreater(a['atc'], 40)
    self.assertEqual(a['preApproach'], min(110, a['atc']))
    self.assertNotIn('preApproach', s.evaluate(0, 0, self.fix, 5., {}))
    self.assertIsNone(a['curve'])
    self.assertIsNone(s.evaluate(2, 0, self.fix, 5., self.config)['pre'])
    self.assertIsNone(s.evaluate(0, 0, self.fix, 5., {})['atc'])
    self.assertEqual(s.edge(4), [None,'',''])
    self.assertEqual(s.plan.geometry['profile'], self.plan['profile'])

  def test_arc_preserves_steps_and_curvature_reversals(self):
    raw = [(121 + .0001*i, 24 + .000005*i*i) for i in range(5)]
    arc = curve_geometry(raw, [])
    self.assertEqual(len(arc), len(raw) + 4)
    self.assertEqual((arc[0], arc[-1]), (raw[0], raw[-1]))
    self.assertEqual(curve_geometry(raw, [{'at': 2}]), raw)
    for tail in [(121.002, 24.001), (121.0004, 24.00001), raw[-2]]:
      changed = raw[:-1] + [tail]
      self.assertEqual(curve_geometry(changed, []), changed)

  def test_gap_and_non_exit(self):
    for first, last, kind in [(85, 40, 'off ramp'), (110, None, 'off ramp'), (90, 100, 'off ramp'), (110, 40, 'turn')]:
      self.plan['profile'][0][1], self.plan['profile'][1][1] = first, last
      self.plan['steps'][1]['type'] = kind
      s = Shadow116(self.plan, 1)
      self.assertIsNone(s.evaluate(0, 0, self.fix, 5., self.config)['pre'])

  def test_expire_curve(self):
    s = Shadow116(self.plan, 1)
    s.latest = 5., SimpleNamespace(reason='matched', speed_kph=45.)
    self.assertEqual(s.evaluate(0, 0, self.fix, 5.1, self.config)['curve'], 45.)
    self.assertIsNone(s.evaluate(0, 0, self.fix, 5.3, self.config)['curve'])
    s.observe_curve(self.fix, 5.1, self.config, None, None)
    self.assertIsNone(s.latest)


class TestUpdate(unittest.IsolatedAsyncioTestCase):
  def test_atomic(self):
    with TemporaryDirectory() as t:
      root = Path(t)
      d = data.NavigationData(root)
      for name in data.FILES.values():
        (root / name).write_bytes(b'previous')
      data.atomic_json(root / 'installed.json', {'built':'2026-12-01'})
      (root / '.roads.new').write_bytes(b'new')
      with self.assertRaises(FileNotFoundError):
        d.commit(['roads', 'places'], {})
      for name in data.FILES.values():
        self.assertEqual((root / name).read_bytes(), b'previous')
      self.assertEqual(d.saved()['built'], '2026-12-01')
      for kind in data.FILES:
        (root / f'.{kind}.new').write_bytes(b'new')
      d.commit(['roads', 'places'], {'built':'2026-12-25'})
      self.assertEqual((root / 'taiwan.tar').read_bytes(), b'new')
      self.assertEqual(d.saved()['built'], '2026-12-25')
      with self.assertRaises(ValueError):
        d.differences(dict(built='2026-11-10', files={}))

  def test_recover(self):
    with TemporaryDirectory() as t:
      root = Path(t)
      (root / '.taiwan.tar.old116').write_bytes(b'old')
      (root / 'taiwan.tar').write_bytes(b'partial')
      (root / 'taiwan.places').write_bytes(b'partial')
      (root / '.rollback116.json').write_text(json.dumps(dict(roads=True, places=False)))
      data.NavigationData(root)
      self.assertEqual((root / 'taiwan.tar').read_bytes(), b'old')
      self.assertFalse((root / 'taiwan.places').exists())

  async def test_changed_after_offer(self):
    with TemporaryDirectory() as t:
      d = data.NavigationData(Path(t))
      row = dict(name='tw.zst', bytes=2, size=9, sha256='b'*64)
      doc = dict(built='2026-12-25', files=dict(roads=row, places=row))
      d.manifest = AsyncMock(return_value=doc)
      reply = await d.check(None)
      self.assertEqual(reply['bytes'], 4)
      self.assertTrue(reply['offer'])
      doc['built'] = '2026-12-26'
      with self.assertLogs(data.__name__, level='ERROR'), patch.object(d, 'fetch_data') as download:
        await d.install(None, newer=True)
        download.assert_not_called()
        self.assertEqual(d.stage, 'failed')
