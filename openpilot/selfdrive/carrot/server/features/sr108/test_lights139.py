"""Offline regressions for the existing paired SR display only."""
import base64
import binascii
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from . import Service, secure
from .ev_energy import Meter, _sample
from .lights139 import DisplaySignals, packet, STALK, AMBIENT, CAMERA, CORNERS


def frame(addr, data, bus=0):
  return NS(src=bus, address=addr, dat=bytes(data))


def fd(addr, value, bus=0):
  data = bytearray(CORNERS.get(addr, 16))
  data[3] = value
  crc = binascii.crc_hqx(data[2:] + addr.to_bytes(2, 'little'), 0) ^ {16: 0x041D, 24: 0x819D}[len(data)]
  data[:2] = crc.to_bytes(2, 'little')
  return frame(addr, data, bus)


class TestSignals(unittest.TestCase):
  def setUp(self):
    self.signals = DisplaySignals()

  def read(self, now=10.1, corners=False):
    return packet(self.signals.snapshot(now), now, corners=corners)

  def test_knob_is_not_a_headlamp(self):
    self.signals.frame(frame(STALK, [0, 0, 0x34, 4, 0, 0, 0, 0]), 10.)
    self.signals.frame(frame(AMBIENT, [0, 0, 8, 7, 1, 0, 0, 0]), 10.05)
    a = self.read()
    self.assertEqual((a['knob'],a['lightLevel']), (3,263))
    self.assertTrue(a['dark'] and a['highForward'] and a['highBackward'])
    self.assertNotIn('lowBeam', a)
    self.assertNotIn('highBeam', a)
    self.assertEqual(a['ages']['knob'], 100)
    self.assertEqual(a['ages']['dark'], 50)
    self.assertEqual(a['tMs'], 10050)
    self.assertNotIn('knob', self.read(10.36))
    self.assertIsNone(self.read(10.41))

  def test_camera_and_explicit_state(self):
    self.signals.frame(fd(CAMERA, 1 | (2 << 2), 2), 10.)
    self.assertTrue(self.read()['highBeam'])
    cs = NS(logMonoTime=10000000000, carState=NS(lightingStateValid=True, lowBeamOn=True, highBeamOn=False))
    self.signals.car_state(cs, 10.08)
    self.assertFalse(self.read()['highBeam'])
    self.assertTrue(self.read()['lowBeam'])
    self.assertNotIn('lowBeam', self.read(10.21))
    self.signals.car_state(cs, 10.11)
    cs.carState.lightingStateValid = False
    self.signals.car_state(cs, 10.12)
    self.assertNotIn('lowBeam', self.read(10.13))
    self.signals.frame(fd(CAMERA, 5, 2), 10.14)
    self.assertFalse(self.read(10.15)['highBeam'])
    self.signals.frame(fd(CAMERA, 1, 2), 10.16)
    self.assertNotIn('highBeam', self.read(10.17))
    self.signals.frame(fd(CAMERA, 29, 2), 10.18)
    self.assertIsNone(self.read(10.19))

  def test_reject_bad_bus_crc_dlc_and_old_samples(self):
    self.signals.frame(fd(CAMERA, 5), 10.)
    self.signals.frame(frame(STALK, bytes(8), 130), 10.)
    self.signals.frame(frame(AMBIENT, bytes(7)), 10.)
    invalid = fd(CAMERA, 9, 2)
    invalid.dat = invalid.dat[:-1] + b'1'
    self.signals.frame(invalid, 10.)
    self.assertIsNone(self.read())
    self.signals.frame(fd(CAMERA, 5, 2), 10.)
    self.signals.frame(fd(CAMERA, 9, 2), 9.99)
    self.assertFalse(self.read()['highBeam'])
    self.signals.frame(invalid, 10.11)
    self.assertIsNone(self.read(10.12))

  def test_only_fresh_verified_corner_frames(self):
    batch = NS(valid=True,logMonoTime=10000000000,
               can=[fd(0x1BA, 4),fd(0x1E5, 5),fd(0x1E5, 6, 130),fd(0x165, 7),fd(0x16A, 8)])
    _sample(Meter(),batch,0.,10.04,self.signals)
    self.assertIsNone(self.read())
    d = self.read(corners=True)
    self.assertEqual(d['count'], 2)
    self.assertEqual(d['frames'],[[0, f.address, 100, f.dat.hex()] for f in batch.can[:2]])
    self.signals.frame(frame(0x1BA, bytes(24)), 10.12)
    self.assertEqual(self.read(10.14, corners=True)['count'], 1)
    _sample(Meter(),batch,None,10.17,self.signals)
    self.assertIsNone(self.read(10.18, corners=True))
    batch.valid = False
    _sample(Meter(),batch,0.,10.19,self.signals)
    self.assertIsNone(self.read(10.20, corners=True))


class TestStream(unittest.IsolatedAsyncioTestCase):
  async def test_paired_and_rate_limited(self):
    with TemporaryDirectory() as root:
      app = web.Application()
      saved = dict(set=88)
      app['params'] = object()
      app['sr_preview_clients'] = {}
      app['sr_instruments'] = lambda: saved
      service = Service(Path(root))
      key = secrets.token_bytes(16)
      service.key_path = Path(root)/'pair'
      service.key_path.write_bytes(key)
      service.energy.read = Mock(return_value=None)
      service.energy.lights = Mock(side_effect=lambda corners=False: {'count': 1} if corners else {'dark': True})
      service.energy.parked = Mock(return_value=False)
      service.obd.read = Mock(return_value={'connected':True})
      app.router.add_get('/ws/sr110',service.connect)
      app.on_cleanup.append(service.shutdown)
      async with TestClient(TestServer(app)) as client:
        ws = await client.ws_connect('/ws/sr110', origin='http://localhost', protocols=(secure.PROTOCOL,))
        prefix = 'sr110/' + await ws.receive_str() + '/'
        challenge = secrets.token_hex(16)
        await ws.send_str(challenge)
        prefix += challenge + '/'

        async def request(n, **payload):
          raw = json.dumps(dict(id=n,**payload)).encode()
          await ws.send_str(base64.b64encode(secure.crypt(key,(prefix+f'c/{n}').encode(),raw,True)).decode())
          data = base64.b64decode(await ws.receive_str())
          return json.loads(secure.crypt(key,(prefix+f's/{n}').encode(),data,False))

        async def read(n, instruments, corners=False, diagnostics=False):
          return await request(n,op='gps116',instruments=instruments,corners139=corners,diagnostics139=diagnostics)

        self.assertNotIn('display',await read(1,False,True,True))
        service.energy.lights.assert_not_called()
        result = dict(saved,lights={'dark':True})
        self.assertEqual((await read(2,True))['display']['meters'],result)
        self.assertEqual((await read(3,True,True))['display']['meters'],dict(result,corners={'count':1}))
        self.assertEqual((await read(4,True,True))['display']['meters'],result)
        service.obd.read.assert_not_called()
        self.assertEqual((await read(5,True,diagnostics=True))['display']['meters'],dict(result,obd={'connected':True}))
        service.obd.read.assert_called_once_with(app['params'])
        service.energy.parked.assert_not_called()
        data = await request(6, op='dtc139',module='BMS')
        self.assertEqual(data['dtc'],dict(state='park',module='BMS',codes=[]))
        service.energy.parked.assert_called_once()
        self.assertEqual(saved,dict(set=88))
        await ws.close()
