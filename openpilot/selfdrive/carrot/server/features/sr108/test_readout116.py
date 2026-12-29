"""Read-only SR telemetry and expiry, independent of C4 hardware."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from .readout116 import Readout
from .test_scene116 import Samples


class ReadoutTest(TestCase):
  def setUp(self):
    self.reader = Readout(None, None)
    car = NS(canValid=True, canTimeout=False, cruiseState=NS(enabled=False), vCruise=87)
    self.sm = Samples(carControl=NS(latActive=True, longActive=False), controlsState=NS(steeringTargetSource='model'),
                      carState=car)
    self.reader.sm = self.sm

  def test_source(self):
    with patch(__package__+'.readout116.time.monotonic', return_value=100.1):
      for mode in ('lane', 'model', 'parallax', 'centering', 'off'):
        self.sm['controlsState'].steeringTargetSource = mode
        self.assertEqual(self.reader.meters()['steer'], mode)
      self.sm['controlsState'] = NS()
      self.assertNotIn('steer', self.reader.meters())
      self.sm['controlsState'] = NS(steeringTargetSource='unknown')
      self.assertNotIn('steer', self.reader.meters())
      self.sm['carControl'].latActive = False
      self.assertEqual(self.reader.meters()['steer'], 'off')
      for key in ('controlsState', 'carControl', 'carState'):
        self.sm.valid[key] = False
        self.assertNotIn('steer', self.reader.meters())
        self.sm.valid[key] = True
      self.sm['carState'].canTimeout = True
      self.assertNotIn('steer', self.reader.meters())

  def test_old_state(self):
    with patch(__package__+'.readout116.time.monotonic', return_value=100.4):
      self.assertNotIn('steer', self.reader.meters())
      self.assertEqual(self.reader.meters()['set'], 87)

  def test_gps(self):
    g = dict(hasFix=True, unixTimestampMillis=1000, latitude=24., longitude=121., speed=7.,
             bearingDeg=15., horizontalAccuracy=3., bearingAccuracyDeg=1.)
    self.reader.sm = sm = Samples(gpsLocation=NS(**g), gpsLocationExternal=NS(**g))
    sm.update = Mock()
    sm.logMonoTime['gpsLocation'] -= 100_000_000
    with patch(__package__+'.readout116.time.monotonic', return_value=100.2):
      self.assertEqual(self.reader.fix()['receiver'], 'gpsLocationExternal')
      sm.update.assert_called_once_with(0)
      sm['gpsLocationExternal'].latitude = float('nan')
      self.assertEqual(self.reader.fix()['ageMs'], 300)
      sm['gpsLocation'].hasFix = False
      self.assertIsNone(self.reader.fix())
      self.assertIsNone(self.reader.measured)
    with patch(__package__+'.readout116.time.monotonic', return_value=104.):
      sm['gpsLocation'].hasFix = True
      self.assertIsNone(self.reader.fix())
