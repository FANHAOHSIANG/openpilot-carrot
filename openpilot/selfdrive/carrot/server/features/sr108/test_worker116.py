"""Deterministic, device-free regression checks for paired SR camera delivery."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from openpilot.selfdrive.ui.onroad import scene_objects as scene
from . import scene116
if __package__ == 'sr108':
  import cockpit_vision as worker
else:
  from .. import cockpit_vision as worker


class CameraWorker(unittest.IsolatedAsyncioTestCase):
  def setUp(self):
    self.tmp = Path(self.enterContext(TemporaryDirectory()))
    self.now = 100.
    self.flags = {'IsOnroad', 'CarrotVisionEnabled'}
    self.params = NS(get_bool=self.flags.__contains__)
    self.enterContext(patch.object(worker, 'time', NS(monotonic=lambda: self.now)))
    self.enterContext(patch.object(scene, 'camera_clock', lambda: self.now + 12.))
    self.enterContext(patch.object(scene, 'PACKET', self.tmp / 'merged'))
    for key in ('SPACE', 'DEMAND', 'AUX', 'ROAD_READY', 'HEALTH'):
      self.enterContext(patch.object(worker, key, self.tmp / key))

  def test_atomic_renewal(self):
    for path in (worker.SPACE, worker.DEMAND):
      worker.atomic_text(path, '99')
    replaced = []
    replace = Path.replace

    def before_swap(tmp, path):
      self.assertTrue(worker.wanted(self.params))
      self.assertTrue(worker.space_wanted(self.params))
      self.assertEqual(tmp.parent, path.parent)
      replaced.append(path)
      return replace(tmp, path)

    with patch.object(Path, 'replace', before_swap):
      for path in (worker.DEMAND, worker.SPACE):
        worker.atomic_text(path, '100')
    self.assertEqual(replaced, [worker.DEMAND, worker.SPACE])
    self.assertEqual(set(self.tmp.iterdir()), set(replaced))

    def renew():
      self.now += .01
      return str(self.now)

    self.assertTrue(worker.active(NS(read_text=renew)))
    self.now += 4.
    self.assertFalse(worker.wanted(self.params))
    for bad in ('', 'nan', 'inf', '999'):
      worker.atomic_text(worker.DEMAND, bad)
      self.assertFalse(worker.wanted(self.params))

  async def test_return_after_idle_and_crash_backoff(self):
    viewer = worker.Vision()
    with patch.object(worker.asyncio, 'create_subprocess_exec', return_value=NS(returncode=0)) as start:
      viewer.watch(self.params)
      await viewer.start
      self.now += 5
      viewer.watch(self.params)
      await viewer.start
      self.assertEqual(start.call_count, 2)
      viewer.child.returncode = 1
      self.now += 5
      viewer.watch(self.params)
      await viewer.start
      self.assertEqual(start.call_count, 2)
      self.now += 11
      viewer.watch(self.params)
      await viewer.start
      self.assertEqual(start.call_count, 3)
      self.flags.remove('CarrotVisionEnabled')
      self.now += 16
      viewer.watch(self.params)
      self.assertFalse(worker.wanted(self.params))
      self.assertEqual(start.call_count, 3)

  def test_real_backend_and_admission(self):
    class Samples(dict):
      valid = {'deviceState': True}
      logMonoTime = {'deviceState': 100 * 10**9}
    sm = Samples(deviceState=NS(cpuUsagePercent=[0, 25, 25]))
    budget = scene.SceneCpuBudget([1, 2])
    d = worker.CockpitDetector(NS(last_backend=scene.RoadDetector.last_backend))
    worker.finish_cycle(budget, d, 100., 100.16)
    self.assertEqual(worker.camera_budget(sm, budget, 100.36), 'spare')
    worker.finish_cycle(budget, d, 100.36, 100.64)
    self.assertEqual(worker.camera_budget(sm, budget, 100.84), 'cooldown')
    self.assertEqual(worker.camera_budget(sm, budget, 101.20), 'spare')
    self.assertEqual(worker.camera_budget(sm, budget, 101.6), 'cpu_sample')
    sm['deviceState'].cpuUsagePercent = []
    self.assertEqual(worker.camera_budget(sm, budget, 101.21), 'cpu_sample')
    sm['deviceState'].cpuUsagePercent = [0, 48, 56]
    self.assertEqual(worker.camera_budget(sm, budget, 101.22), 'objects')
    sm['deviceState'].cpuUsagePercent = [0, 90, 90]
    self.assertEqual(worker.camera_budget(sm, budget, 101.23), 'busy')
    sm['deviceState'].cpuUsagePercent = [0, 20, 20]
    self.assertEqual(worker.camera_budget(sm, budget, 101.24), 'cooldown')

  def test_road_first_then_real_pair_and_expiry(self):
    def exposure(name, dt):
      return NS(name=name, stamp=100.-dt, boot_eof=round((112.-dt)*1e9), frame=80)
    road, wide = exposure('road', .030), exposure('wide', .040)
    trucks = [('truck', 28., -2., None)]
    obs = [(road, trucks, {}), (wide, [('person', 9., 2., None)], {})]
    worker.road_ready(road, trucks, self.now)
    self.assertFalse(worker.ROAD_READY.exists())
    self.now += .22
    worker.road_ready(road, trucks, self.now)
    data = scene116.observations(self.now, False)
    self.assertEqual(data['lenses'], ['road'])
    self.assertEqual(data['objects'], trucks)
    self.assertTrue(data['pendingWide'])
    self.assertTrue(398 <= data['ttl'] <= 400)
    self.assertFalse(data['lamps'])
    self.now += .14
    worker.publish(scene.PACKET, scene.combine(obs))
    pair = scene116.observations(self.now, False)
    self.assertEqual(pair['lenses'], ('road', 'wide'))
    self.assertNotIn('pendingWide', pair)
    self.assertEqual(len(pair['objects']), 2)
    self.assertLess(pair['ttl'], data['ttl'])
    with patch.object(scene, 'camera_clock', return_value=115.):
      self.assertFalse(scene116.observations(self.now, False)['lenses'])
    self.now += .35
    self.assertFalse(scene116.observations(self.now, False)['lenses'])
    self.assertFalse(scene116.observations(self.now, False)['objects'])

  def test_late_pair_does_not_hide_newer_road_or_discard_live_lamps(self):
    road = NS(name='road', stamp=99.78, boot_eof=111780000000)
    worker.road_ready(road, [('truck', 19., 1., None)], self.now)
    pair = [('person', 9., -2., None)]
    with patch.object(scene, 'cockpit_classifications') as read:
      read.return_value = (pair, 400, [], 0, ['road', 'wide'])
      self.assertEqual(scene116.observations(self.now, False)['objects'], pair)
      read.return_value = (pair, 28, [], 0, ['road', 'wide'])
      self.assertTrue(scene116.observations(self.now, False)['pendingWide'])
      read.return_value = (pair, 28, [('image', .5, .25, True, 'red', .2)], 60, ['road', 'wide'])
      self.assertNotIn('pendingWide', scene116.observations(self.now, False))

  def test_failures_are_local(self):
    stats = worker.StreamStats()
    with self.assertLogs(level='ERROR'):
      self.assertIsNone(worker.per_camera(NS(name='wide'), stats, Mock(side_effect=RuntimeError())))
    self.assertEqual(worker.per_camera(NS(name='road'), stats, lambda: 'fresh'), 'fresh')
    stats.note('published', ['road'])
    self.now += 1.
    stats.note('published', ['road', 'wide'])
    viewer = worker.Vision()
    viewer.watch = Mock()
    app = dict(params=self.params, cockpit_vision=viewer)
    with patch.object(scene, 'cockpit_classifications', return_value=([('person', 4., 1., None)], 300, [], 0, ['road'])), \
         patch.object(scene116, '_wide', side_effect=OSError()), patch.object(scene116, '_front', side_effect=ValueError()):
      data = scene116.snapshot(app, dict(scene=True, space=True))
      self.assertEqual(data['objects'][0][0], 'person')
      self.assertEqual(data['visionHealth'], dict(road=2, wide=1, paired=1, late=0, misses=0, faults=1, state='published'))
      self.flags.clear()
      self.assertNotIn('visionHealth', scene116.snapshot(app, dict(scene=True)))
    self.now += 4.
    self.assertIsNone(viewer.diagnostics())
    worker.publish(worker.HEALTH, dict(stamp=self.now, state='unknown', private='ignore'))
    self.assertIsNone(worker.Vision().diagnostics())
