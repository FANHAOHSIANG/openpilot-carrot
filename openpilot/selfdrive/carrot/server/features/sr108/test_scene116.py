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
