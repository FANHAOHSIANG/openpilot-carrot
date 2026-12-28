"""Isolated display contracts. No hardware, data downloads, CAN or image upload."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.ui.onroad import scene_depth, scene_objects as scene, scene_occupancy as occ
if __package__ == 'sr108':  # Standalone SR replay, without the vehicle server
  import cockpit_vision as worker, environment_model
else:
  from .. import cockpit_vision as worker, environment_model
from .scene116 import instruments, observations, snapshot


class Samples(dict):
  def __init__(self, **kw):
    super().__init__(kw)
    self.valid = dict.fromkeys(kw, True)
    self.logMonoTime = dict.fromkeys(kw, 100_000_000_000)


class Scene(unittest.TestCase):
  def test_dashboard(self):
    sm = Samples(carState=NS(canValid=True, canTimeout=False, vCruise=93., cruiseState=NS(enabled=False)),
                 selfdriveState=NS(personality=NS(raw=2)), carControl=NS(longActive=True),
                 navInstruction=NS(speedLimit=80/3.6))
    self.assertEqual(instruments(sm, 100.1), dict(active=True, set=93, gap=3, limit=80))
    sm['carState'].vCruise = 255
    sm['selfdriveState'].personality.raw = 4
    self.assertEqual(instruments(sm, 100.1), dict(active=True, limit=80))
    self.assertEqual(instruments(sm, 103), {})
    n = NS(connected=True, schemaVersion=1, sessionId='demo',
           speed=NS(meta=NS(receivedMonoTimeNanos=99_900_000_000, present=True), roadLimitValid=True, roadLimitKph=90))
    self.assertEqual(instruments(Samples(carrotNavi=n), 100.1), dict(limit=90))
    n.speed.meta.receivedMonoTimeNanos = 0
    self.assertFalse(instruments(Samples(carrotNavi=n), 100.1))

  def test_selected_speed_source(self):
    sm = Samples(carrotMan=NS(desiredSource='road'))
    self.assertEqual(instruments(sm, 100.1), {'selected': 'road'})
    sm['carrotMan'].desiredSource = 'pre'
    self.assertEqual(instruments(sm, 100.1), {'selected': 'pre'})
    self.assertFalse(instruments(sm, 100.4))
    self.assertFalse(instruments(sm, 99.9))
    sm.valid['carrotMan'] = False
    self.assertFalse(instruments(sm, 100.1))

  def test_activation(self):
    app = dict(params=NS(get_bool={'IsOnroad','CarrotVisionEnabled'}.__contains__), cockpit_vision=Mock())
    self.assertEqual(snapshot(app, {}), {})
    app['cockpit_vision'].watch.assert_not_called()
    p = dict(scene=True, space=True)
    with patch(__package__+'.scene116.observations', return_value={}):
      self.assertEqual(snapshot(app, p)['status'], 'ok')
    app['cockpit_vision'].watch.assert_called_once_with(app['params'], space=True)
    for flags in ({'CarrotVisionEnabled'}, {'IsOnroad'}, {'IsOffroad','IsOnroad','CarrotVisionEnabled'}):
      app['params'] = NS(get_bool=flags.__contains__)
      self.assertEqual(snapshot(app, p)['status'], 'disabled')
    self.assertEqual(app['cockpit_vision'].watch.call_count, 1)

  def test_exposure_pairing_and_expiry(self):
    now, eof = time.monotonic(), round(occ.camera_clock()*1e9)
    def frame(k, ms):
      return NS(name=k, frame=13, boot_eof=eof-ms*10**6, stamp=now-ms/1000, ego=(0.,0.),
                signals=[(25.,.4,4.,True,'red',.18)])
    main = frame('road', 25), [('car',22.,.3,None)], {}
    wide = frame('wide', 65), [('car',22.2,.34,None),('person',5.,3.,None)], {}
    both = scene.combine([main, wide])
    self.assertEqual(len(both['objects']), 2)
    late = scene.combine([main, (frame('wide',120), *wide[1:])])
    self.assertEqual(list(late['sources']), ['road'])
    with TemporaryDirectory() as tmp, patch.object(scene, 'PACKET', Path(tmp)/'obs'), patch.object(occ, 'PACKET', Path(tmp)/'space'):
      worker.publish(scene.PACKET, both)
      worker.publish(occ.PACKET, dict(frame=1, stamp=now, bootEof=eof, cells=[[10,1,1]], ground=[[7,-1,.1]], motion=[10.,0.]))
      data = observations(now+.1, True)
      self.assertEqual(data['cells'], [[9,1]])
      self.assertEqual(data['ground'], [[6,-1]])
      self.assertLessEqual(data['spaceMs'], 300)
      self.assertEqual(len(data['lamps']), 1)
      self.assertEqual(data['lamps'][0][4], 'red')
      self.assertNotIn('cells', observations(now+.1, False))
      self.assertNotIn('cells', observations(now+.5, True))
      self.assertFalse(observations(now+.6, True)['lamps'])
      self.assertFalse(observations(now+.7, True)['objects'])
      self.assertNotIn('image', json.dumps(data))

  def test_ground_requires_visible_first_surface(self):
    occmap = np.zeros((1,43,36,64))
    free = np.zeros_like(occmap)
    occmap[0, 7, 1, 3] = .65
    camera = np.array([[0.,0.,1.],[.01,0.,0.],[0.,.1,0.]])
    ground = []
    args = occmap, free, camera, 1.43, (0,0,64,36)
    scene_depth.reconstruct(*args, ground=ground)
    self.assertEqual(ground, [])
    free[0, :7, 1, 3] = .85
    scene_depth.reconstruct(*args, ground=ground)
    self.assertEqual(len(ground), 1)
    self.assertEqual(ground[0][0], 9.5)
    self.assertFalse(scene_depth.Surface(1, 1, ground=tuple(ground), expires=8.).display(9.).ground)


class CockpitSignals(unittest.TestCase):
  def test_dark_proposal_is_not_a_lamp(self):
    image = np.zeros((330, 526, 3), np.uint8)
    image[18:30, 195:207, 2] = 245
    detector = worker.CockpitDetector(Mock())
    self.assertFalse(detector._dark_halo_candidate(image))
    image[21:27, 198:204] = 255
    self.assertTrue(detector._dark_halo_candidate(image))
    self.assertFalse(detector._dark_halo_candidate(np.full_like(image, 230)))
    detector.spare = True
    detector.detector.detect.return_value = []
    for delay, passes in ((.02, 3), (.11, 2), (.18, 1)):
      detector.detector.reset_mock()
      row = NS(name='road', image=image, frame=1, stamp=2., boot_eof=2_000_000_000)
      with patch.object(worker.time, 'monotonic', return_value=2. + delay):
        self.assertFalse(detector.detect_frame(row))
        self.assertEqual(detector.detector.detect.call_count, passes)

  def test_gate_and_simultaneous_colours(self):
    # Pixel-level unit fixtures only. No source images are stored in the repo.
    image = np.zeros((100, 160, 3), np.uint8)
    image[20:26, 35:41, 2] = 210
    image[34:63, 35:40, 2] = 230
    gate = (.15, .1, .17, .6)
    self.assertIsNone(worker.lamp_box(image, gate))
    image[34:63] = 0
    self.assertEqual(worker.lamp_box(image, gate), gate)
    housing = (.15, .1, .5, .3)
    self.assertFalse(worker.mixed_lamp(image, housing))
    image[19:28, 78:87, 1] = 230
    self.assertTrue(worker.mixed_lamp(image, housing))
    detector = worker.CockpitDetector(NS(detect=lambda _: [('car', gate), ('traffic light', housing)]))
    frame = NS(name='road', image=image, stamp=time.monotonic())
    self.assertEqual(detector.detect_frame(frame), [('car', gate)])
    self.assertTrue(frame.mixed_lamp)
    self.assertNotIn('road', detector.anchors)

  def test_template_needs_new_pixels_and_matching_clocks(self):
    image = np.zeros((100, 160, 3), np.uint8)
    image[9:23, 24:68] = 55
    image[12:19, 57:64, 1] = 240
    house = ('traffic light', (.15, .09, .275, .14))
    detector = worker.CockpitDetector(Mock())
    detector.spare = True
    def expose(lens, frame, stamp, boot, data, found):
      detector.detector.detect.side_effect = [[house]] if found else [[], []]
      row = NS(name=lens, image=data.copy(), frame=frame, stamp=stamp, boot_eof=round(boot*1e9))
      with patch.object(worker.time, 'monotonic', return_value=stamp+.01):
        return detector.detect_frame(row)
    self.assertTrue(expose('road', 1, 10, 10, image, True))
    self.assertFalse(expose('wide', 2, 10.05, 10.05, image, False))
    self.assertTrue(expose('road', 3, 10.2, 10.2, image, False))
    # A template match cannot renew the original 320 ms lifetime.
    self.assertFalse(expose('road', 4, 10.33, 10.33, image, False))
    expose('road', 5, 11, 11, image, True)
    self.assertFalse(expose('road', 6, 11.1, 12.1, image, False))
    expose('road', 7, 13, 13, image, True)
    self.assertFalse(expose('road', 8, 13.1, 13.1, np.zeros_like(image), False))
    self.assertFalse(expose('road', 9, 13.2, 13.2, image, False))
    self.assertTrue(expose('wide', 10, 14, 14, image, True))
    self.assertFalse(expose('road', 11, 14.05, 14.05, image, False))
    self.assertTrue(expose('wide', 12, 14.2, 14.2, image, False))
    self.assertFalse(expose('wide', 13, 14.33, 14.33, image, False))

  def test_mixed_uses_capture_time_and_pair_window(self):
    now = 31.
    def frame(name, stamp, mixed):
      return NS(name=name, frame=1, stamp=stamp, boot_eof=round(stamp*1e9), ego=(0.,0.), mixed_lamp=mixed,
                signals=() if mixed else [(20., .2, 4., True, 'green', .8)]), [], {}
    road, wide = frame('road', now, False), frame('wide', now-.03, True)
    self.assertNotIn('mixedLamp', scene.combine([road, frame('wide', now-.10, True)]))
    with TemporaryDirectory() as d, patch.object(scene, 'PACKET', Path(d)/'packet.json'), patch.object(scene, 'camera_clock', return_value=now):
      worker.publish(scene.PACKET, scene.combine([road, wide]))
      data = observations(now+.12, False)
      self.assertFalse(data['lamps'])
      self.assertTrue(190 <= data['mixedMs'] <= 201)
      self.assertFalse(observations(now+.36, False).get('mixedMs'))
      self.assertFalse(observations(now+.7, False).get('mixedMs'))


class Cache(unittest.IsolatedAsyncioTestCase):
  async def test_only_local_head_for_active_viewer(self):
    with TemporaryDirectory() as tmp:
      model = Path(tmp)/'model'
      model.write_bytes(b'fixture')
      app = web.Application()
      environment_model.register(app)
      with patch.object(environment_model,'MODEL',model), patch.object(environment_model,'verified',return_value=True):
        async with TestClient(TestServer(app)) as client:
          path = '/api/vision/occupancy/model'
          self.assertEqual((await client.head(path)).status, 403)
          self.assertEqual((await client.get(path)).status, 405)
          with patch.object(environment_model,'space_wanted',return_value=True):
            self.assertEqual((await client.head(path)).status, 204)
