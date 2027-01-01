"""USB transfer is opt-in and cannot change a running boot."""
import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import tempfile
import time
import unittest

from aiohttp import web
from openpilot.common import vault_link as vl
from openpilot.selfdrive.carrot.server import vault_api


class Samples(dict):
  def __init__(self):
    super().__init__(carState=NS(canValid=True, gearShifter='park', standstill=True, vEgo=0, vEgoRaw=0),
                     selfdriveState=NS(enabled=False, active=False), carControl=NS(enabled=False, latActive=False, longActive=False),
                     cameraOdometry=NS(), drivingModelData=NS(), modelV2=NS(modelExecutionTime=.029), deviceState=NS(memoryUsagePercent=63, thermalStatus='green'))
    self.valid = dict.fromkeys(self, True)
    self.logMonoTime = dict.fromkeys(self, time.monotonic_ns())


class TestVault(unittest.TestCase):
  def setUp(self):
    d = tempfile.TemporaryDirectory()
    self.addCleanup(d.cleanup)
    for obj, key, value in [(vl.library, 'storage', lambda: Path(d.name)), (vl.library, 'boot_id', lambda: 'one'),
                            (vl, 'LOCAL', Path(d.name)/'local'), (vl, 'HEART', Path(d.name)/'heart')]:
      p = patch.object(obj, key, value)
      p.start()
      self.addCleanup(p.stop)

  def test_boot(self):
    self.assertFalse(vl.active())
    vl.stage('transfer')
    self.assertEqual(vl.selection(), ('normal', 'transfer'))
    with patch.object(vl.library, 'boot_id', lambda: 'two'):
      self.assertTrue(vl.active())
      vl.local_started()
      vl.library.atomic_json(vl.HEART, dict(at=time.monotonic(), ready=True))
      self.assertTrue(vl.status()['ready'])
      vl.library.atomic_json(vl.HEART, dict(at=time.monotonic()-2, ready=True))
      self.assertFalse(vl.status()['ready'])
      vl.stage('normal')
      self.assertTrue(vl.active())
    with patch.object(vl.library, 'boot_id', lambda: 'three'):
      self.assertFalse(vl.active())
    with self.assertRaises(ValueError):
      vl.stage('other')

  def test_park(self):
    self.assertTrue(vl.parked(Samples()))
    for k, f, v in [('carState', 'vEgoRaw', 1), ('carState', 'gearShifter', 'drive'), ('carState', 'canValid', False),
                    ('selfdriveState', 'enabled', True), ('carControl', 'latActive', True), ('carControl', 'longActive', True)]:
      s = Samples()
      setattr(s[k], f, v)
      self.assertFalse(vl.parked(s))
    s = Samples()
    s.logMonoTime['carState'] = 0
    self.assertFalse(vl.parked(s))

  def test_health(self):
    p = NS(get_bool=lambda k: False)
    vl.local_started()
    self.assertTrue(vl.eligible(Samples(), p))
    for k, f, v in [('deviceState', 'thermalStatus', 'red'), ('deviceState', 'memoryUsagePercent', 90),
                    ('modelV2', 'modelExecutionTime', .06)]:
      s = Samples()
      setattr(s[k], f, v)
      self.assertFalse(vl.eligible(s, p))
    s = Samples()
    s.logMonoTime['modelV2'] = 0
    self.assertFalse(vl.eligible(s, p))

  def test_api(self):
    app = web.Application()
    vault_api.register(app)
    fn = next(r.handler for r in app.router.routes() if r.method == 'POST')
    req = NS(method='POST', host='192.168.60.1:7000', headers={'X-C4-Vault-Mode': 'transfer'},
             transport=NS(get_extra_info=lambda k: ('192.168.60.1' if k == 'sockname' else '192.168.60.5', 7000)))
    with patch('openpilot.common.forced_offroad.get_service', return_value=NS(status=lambda: dict(can_toggle=True, active=False))):
      with patch.object(vl, 'can_stage', return_value=False), self.assertRaises(web.HTTPConflict):
        asyncio.run(fn(req))
      with patch.object(vl, 'can_stage', return_value=True):
        self.assertEqual(asyncio.run(fn(req)).status, 200)
      self.assertEqual(vl.selection(), ('normal', 'transfer'))
      req.headers['Origin'] = 'https://example.com'
      with self.assertRaises(web.HTTPForbidden):
        asyncio.run(fn(req))
      req.transport = NS(get_extra_info=lambda k: ('172.20.10.3', 7000))
      self.assertFalse(vault_api.usb_only(req))


if __name__ == '__main__':
  unittest.main()
