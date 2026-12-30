"""Synthetic C4 buffers, no real cameras, network, files or vehicle."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from . import mac116, mac_frames116 as mac


class Samples(dict):
  def update(self, timeout):  # SubMaster polls must be nonblocking
    assert timeout == 0


class PairedFrames(unittest.TestCase):
  def setUp(self):
    clock = NS(monotonic=lambda: 100.)
    self.enterContext(patch.object(mac, 'time', clock))
    self.enterContext(patch.object(mac.scene, 'time', clock))
    self.enterContext(patch.object(mac.scene, 'camera_clock', lambda: 112.))
    self.enterContext(patch.object(mac.scene, 'camera_geometry', self.geometry))
    sm = Samples(modelV2=NS(modelExecutionTime=.050, frameDropPerc=.001, timestampEof=111_893_000_000),
                 carState=NS(canValid=True, canTimeout=False, standstill=False),
                 deviceState=NS(started=True, thermalStatus='green', memoryUsagePercent=65, cpuUsagePercent=[95, 60, 80, 40]),
                 livePose=None)
    sm.alive = sm.valid = dict.fromkeys(sm, True)
    sm.valid['livePose'] = False
    sm.logMonoTime = dict.fromkeys(sm, 99_980_000_000)
    self.sm = sm
    cams = self.cams = mac.Cameras.__new__(mac.Cameras)
    cams.sm, cams.cores, cams.last_boot = sm, {1, 2, 3}, 0
    cams.lenses = []
    width, height = 1344, 760
    for name, eof in (('road', 111_949_000_000), ('wide', 111_961_000_000)):
      buf = NS(data=bytes([128]) * (width * height * 3 // 2), width=width, height=height,
               uv_offset=width * height, stride=width, frame_id=1)
      client = NS(is_connected=lambda: True, frame_id=1, timestamp_eof=eof, recv=Mock(return_value=buf))
      cams.lenses.append(mac.scene.Lens(name, client))
    self.road, self.wide = (lens.client for lens in cams.lenses)

  @staticmethod
  def geometry(sm, name, size, frame_id, boot_eof):
    # Level synthetic cameras with the C4 OS04C10 intrinsics.
    focal = 1141.5 if name == 'road' else 425.25
    w, h = size
    inverse = np.array([[0, 0, 1], [1/focal, 0, -w/2/focal], [0, 1/focal, -h/2/focal]])
    return inverse, (0.,) * (3 if name == 'road' else 6) + (1.5,), focal

  def test_projection_uses_exposure_geometry(self):
    pair = self.cams.capture()
    self.assertAlmostEqual(pair.stamp, 99.949)
    self.assertAlmostEqual(pair.boot, 111.949)
    for data in (pair.road, pair.wide):
      self.assertLessEqual(len(data), 100_000)
      image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
      self.assertEqual(image.shape, (362, 640, 3))
    self.assertTrue(all(f.image is None for f in pair.frames))
    self.road.recv.assert_called_once_with(timeout_ms=8)
    self.wide.recv.assert_called_once_with(timeout_ms=8)
    self.cams.close()

    def box(focal, d, y):
      return .45 + y / d * focal / 1344, .4 + 1.5 / d * focal / 760, .1, .1

    rows = pair.project([('truck', box(1141.5, 20, 0)), ('person', box(1141.5, 11, 2)),
                         ('person', (.45, .2, .1, .1)), ('car', (.45, .7, .1, .3))],
                        [('truck', box(425.25, 20, 0)), ('motorcycle', box(425.25, 10, -3)),
                         ('bus', box(425.25, 10, 8))])
    self.assertEqual([r[0] for r in rows], ['truck', 'person', 'motorcycle'])
    np.testing.assert_allclose([r[1:3] for r in rows], [(20., 0.), (11., 2.), (10., -3.)], atol=1e-6)
    self.assertEqual((pair.road, pair.wide), (b'', b''))
    with self.assertRaises(mac.Unavailable):
      self.cams.capture()

  def test_protects_driving_model_without_backend_fields(self):
    for service, field, bad in [('deviceState', 'thermalStatus', 'yellow'), ('deviceState', 'started', False),
                                ('deviceState', 'memoryUsagePercent', 85), ('deviceState', 'cpuUsagePercent', []),
                                ('deviceState', 'cpuUsagePercent', [0, 80, 90, 99]), ('carState', 'canTimeout', True),
                                ('modelV2', 'modelExecutionTime', .056), ('modelV2', 'frameDropPerc', .01),
                                ('modelV2', 'timestampEof', 111_700_000_000), ('modelV2', 'modelExecutionTime', float('nan'))]:
      with self.subTest(field=field), patch.object(self.sm[service], field, bad), self.assertRaises(mac.Busy):
        self.cams.capture()
    for service in ('deviceState', 'modelV2', 'carState'):
      with patch.dict(self.sm.logMonoTime, {service: 90_000_000_000}), self.assertRaises(mac.Busy):
        self.cams.capture()
      with patch.dict(self.sm.valid, {service: False}), self.assertRaises(mac.Busy):
        self.cams.capture()
    self.road.recv.assert_not_called()
    self.wide.recv.assert_not_called()

  def test_no_single_or_stale_pair(self):
    with patch.object(self.road, 'timestamp_eof', 111_880_000_000), self.assertRaises(mac.Unavailable):
      self.cams.capture()  # 81 ms skew
    with patch.object(mac.scene, 'camera_geometry', return_value=(None, (), 0.)), self.assertRaises(mac.Unavailable):
      self.cams.capture()
    with patch.object(self.wide, 'recv', return_value=None), self.assertRaises(mac.Unavailable):
      self.cams.capture()
    with patch.object(self.road, 'timestamp_eof', 110_800_000_000), self.assertRaises(mac.Unavailable):
      self.cams.capture()
    self.assertEqual(self.cams.capture().project([], []), [])
    with self.assertRaises(mac.Unavailable):
      self.cams.capture()  # duplicate

  def test_reopen_disconnected_camera(self):
    broker = mac116.Broker()
    old, reopened = Mock(), Mock()
    old.capture.side_effect = [mac.Unavailable]*3 + [mac.Busy] + [mac.Unavailable]*3
    with patch.object(mac, 'Cameras', side_effect=[old, reopened]) as factory:
      for _ in range(3):
        self.assertEqual(broker.capture(), 'unavailable')
      self.assertEqual(broker.capture(), 'busy')
      old.close.assert_not_called()
      for _ in range(3):
        self.assertEqual(broker.capture(), 'unavailable')
      old.close.assert_called_once()
      self.assertIs(broker.capture(), reopened.capture.return_value)
      self.assertEqual(factory.call_count, 2)
      broker.drop()
      reopened.close.assert_called_once()

  def test_oversized_encoder_output(self):
    with patch.object(cv2, 'imencode', return_value=(True, np.empty(100_001, dtype=np.uint8))), self.assertRaises(mac.Unavailable):
      self.cams.capture()
