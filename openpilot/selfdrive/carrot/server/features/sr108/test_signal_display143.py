"""Run this file directly. No vehicle, camera or network dependencies."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch


def load(name, source):
  spec = importlib.util.spec_from_file_location(name, Path(__file__).parent / source)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


scene = load('sr108.scene116', 'scene116.py')
with patch.dict(sys.modules, {'pressure144': load('pressure144', '../pressure144.py')}):
  vision = load('cockpit_vision', '../cockpit_vision.py')


class Sample(dict):
  valid = {'carState': True}
  logMonoTime = {'carState': 10_000_000_000}


class SignalDisplay(unittest.TestCase):
  def setUp(self):
    self.car = SimpleNamespace(canValid=True, canTimeout=False, gearShifter='drive',
                               vCruise=0, cruiseState=SimpleNamespace(enabled=False))
    self.sm = Sample(carState=self.car)
    self.sm.valid = Sample.valid.copy()
    self.viewer = Mock()
    self.viewer.diagnostics.return_value = {}
    self.broker = Mock(hold130='')
    self.broker.view.return_value = ('waiting', None)
    self.flags = {'IsOnroad': True, 'IsOffroad': False, 'CarrotVisionEnabled': True}
    self.app = {'params': SimpleNamespace(get_bool=self.flags.get), 'cockpit_vision': self.viewer,
                'sr_instruments': lambda: scene.instruments(self.sm, 10.05)}
    self.request = dict(instruments=True, scene=True, space=False, lampDetail131=True,
                        signalDrive143=True, visionMode='auto')

  def snapshot(self, at=10.125, **extra):
    with patch.dict(sys.modules, {'cockpit_vision': vision}), \
         patch.object(scene, 'time', SimpleNamespace(monotonic=lambda: at)), \
         patch.object(scene, 'observations', return_value={'objects': [], 'lamps': []}):
      result = scene.snapshot(self.app, {**self.request, **extra}, self.broker, 'test')
    self.assertNotIn('_signalDriveUntil143', result.get('meters', {}))
    return result

  def test_cached_onroad(self):
    cached = scene.instruments(self.sm, 10.05)
    self.app['sr_instruments'] = lambda: cached
    self.assertEqual(self.snapshot(macProbe130=True)['signalDriveMs143'], 375)
    self.viewer.request_heads.assert_not_called()
    self.assertEqual(self.snapshot(10.25)['signalDriveMs143'], 250)
    self.viewer.request_heads.assert_called_once()
    self.assertEqual(self.snapshot(10.5)['signalDriveMs143'], 0)
    self.viewer.request_heads.assert_called_once()
    self.assertNotIn('signalDriveMs143', self.snapshot(signalDrive143=False))
    self.assertEqual(cached['_signalDriveUntil143'], 10.5)

  def test_no_proof(self):
    for gear, valid, timeout in [('park', True, False), ('drive', False, False),
                                 ('drive', True, True), ('drive', None, False), ('drive', True, None)]:
      self.car.gearShifter, self.car.canValid, self.car.canTimeout = gear, valid, timeout
      self.assertEqual(self.snapshot()['signalDriveMs143'], 0)
    self.sm.valid['carState'] = False
    self.assertEqual(self.snapshot()['signalDriveMs143'], 0)
    self.app['sr_instruments'] = lambda: {}
    self.assertEqual(self.snapshot()['signalDriveMs143'], 0)
    self.viewer.request_heads.assert_not_called()

  def test_holds_permission_and_modes(self):
    self.broker.view.return_value = ('busy', None)
    self.broker.hold130 = 'heat'
    self.assertEqual(self.snapshot()['macHold130'], 'heat')
    self.flags['CarrotVisionEnabled'] = False
    self.assertEqual(self.snapshot()['status'], 'disabled')
    self.flags['CarrotVisionEnabled'] = True
    self.flags['IsOffroad'] = True
    self.assertEqual(self.snapshot()['reason'], 'offroad')
    self.flags['IsOffroad'] = False
    self.assertNotIn('signalDriveMs143', self.snapshot(visionMode='android'))
    self.viewer.request_heads.assert_not_called()
    for mode in ('dual', 'c4'):
      self.assertNotIn('signalDriveMs143', self.snapshot(visionMode=mode))
    self.assertEqual(self.viewer.request_heads.call_count, 2)


if __name__ == '__main__':
  unittest.main()
