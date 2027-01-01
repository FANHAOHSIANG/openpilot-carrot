"""Regression test for SR139.P on a loopback C4 web service with synthetic inputs only."""
import base64
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from aiohttp import web, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.vasm import hud
from . import PROTOCOL, Service, ev_energy, obd139, scene116, secure
from .lights139 import DisplaySignals
from .test_ev_energy import send
from .test_lights139 import fd


class TestSR139Transport(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    root = Path(self.enterContext(TemporaryDirectory()))
    self.key = secrets.token_bytes(16)
    self.sr = Service(root)
    self.sr.key_path = root / 'pair'
    self.sr.key_path.write_bytes(self.key)
    self.sr.mac_key_path = root / 'mac'
    self.cached = dict(gap=3, set=93)
    self.fix = dict(receiver='gpsLocation', ageMs=45)
    app = web.Application()
    app['sr_preview_clients'] = {}
    app['sr_instruments'] = lambda: self.cached
    app['sr_measured_fix'] = lambda: self.fix
    mac = 'AA:00:00:00:00:01'
    app['params'] = NS(get_bool=lambda _: True, get=lambda _: mac)
    self.live = root / 'live.json'
    self.live.write_text(json.dumps(dict(time=100., connected=True, mac=mac, profile='ev',
      state='polling', packPower=-12.3, dids={'7E4:0101': ['XX', 1]}, vin='not-for-sr')))
    self.enterContext(patch.object(obd139, 'LIVE', str(self.live)))
    # Keep the web event loop on real time but freeze synthetic sensor clocks.
    self.now = 10.05
    clock = NS(monotonic=lambda: self.now, time=lambda: 90. + self.now,
               monotonic_ns=lambda: int(self.now * 1e9))
    for module in (hud, ev_energy, obd139):
      self.enterContext(patch.object(module, 'time', clock))
    self.enterContext(patch.object(hud, 'requested', return_value=True))
    self.enterContext(patch.object(hud, 'STATE', root / 'dm.json'))
    hud.STATE.write_text(json.dumps([10_000_000_000, True, False]))
    reader = self.sr.energy
    reader._retry = float('inf')  # Never start a vehicle subscriber.
    reader._latest = send(ev_energy.Meter(), 7)
    signals = DisplaySignals()
    signals.car_state(NS(logMonoTime=10_000_000_000,
                          carState=NS(lightingStateValid=True, lowBeamOn=True, highBeamOn=False)), 10.)
    for addr in (0x1BA, 0x1E5):
      signals.frame(fd(addr, 9), 10.)
    reader._signals = signals.snapshot(10.)
    app.router.add_get('/ws/sr110', self.sr.connect)
    app.router.add_get('/ws/sr108', self.sr.connect)
    app.on_cleanup.append(self.sr.shutdown)
    self.client = await self.enterAsyncContext(TestClient(TestServer(app)))

  async def session(self):
    ws = await self.client.ws_connect('/ws/sr110', origin='http://localhost', protocols=(secure.PROTOCOL,))
    self.addAsyncCleanup(ws.close)
    server = await ws.receive_str()
    client = secrets.token_hex(16)
    await ws.send_str(client)
    prefix = f'sr110/{server}/{client}/'
    count = 0

    async def send(**options):
      nonlocal count
      count += 1
      req = dict(id=count, op='gps116', instruments=True, diagnostics139=True, corners139=True)
      req.update(options)
      request = secure.crypt(self.key, (prefix+f'c/{count}').encode(), json.dumps(req).encode(), True)
      await ws.send_str(base64.b64encode(request).decode())
      wire = base64.b64decode(await ws.receive_str(timeout=3))
      result = json.loads(secure.crypt(self.key, (prefix+f's/{count}').encode(), wire, False))
      self.assertEqual(result['id'], count)
      self.assertEqual(result['fix'], self.fix)
      return result
    return send

  async def test_paired_combined_and_expiry(self):
    request = await self.session()
    # Warm the real asynchronous OBD reader without suppressing the first corner sample.
    first = await request(corners139=False)
    self.assertNotIn('corners', first['display']['meters'])
    await self.sr.obd.task
    full = await request()
    self.assertEqual(full['dmWindow'], [True, False, 250])
    meters = full['display']['meters']
    self.assertEqual(set(meters), {'set', 'gap', 'ev', 'obd', 'lights', 'corners'})
    self.assertEqual(meters['ev']['soc'], 76)
    self.assertEqual(meters['obd']['packPower'], -12.3)
    self.assertTrue(meters['obd']['connected'])
    self.assertTrue(meters['lights']['lowBeam'])
    self.assertFalse(meters['lights']['highBeam'])
    self.assertEqual([row[1] for row in meters['corners']['frames']], [0x1BA, 0x1E5])
    self.assertNotIn('AA:00', json.dumps(full))
    self.assertNotIn('not-for-sr', json.dumps(full))
    self.assertEqual(self.cached, dict(gap=3, set=93))
    self.assertNotIn('display', await request(instruments=False))
    self.now += 4
    stale = await request()
    self.assertNotIn('dmWindow', stale)
    self.assertEqual(stale['display']['meters'], self.cached)

  async def test_optional_failures_do_not_interrupt_gps(self):
    request = await self.session()
    with patch.object(self.sr.energy, 'read', side_effect=OSError), patch.object(self.sr.obd, 'read', side_effect=OSError):
      result = await request()
      self.assertIn('dmWindow', result)
      self.assertEqual(set(result['display']['meters']), {'set', 'gap', 'lights', 'corners'})
    with patch.object(self.sr.energy, 'lights', side_effect=OSError), patch.object(hud, 'packet', side_effect=OSError):
      result = await request()
      self.assertNotIn('dmWindow', result)
      self.assertEqual(set(result['display']['meters']), {'set', 'gap', 'ev'})
    await self.sr.obd.task
    with patch.object(scene116, 'snapshot', side_effect=RuntimeError):
      result = await request()
      self.assertEqual(result['display']['status'], 'unavailable')
      self.assertIn('dmWindow', result)
      self.assertTrue({'ev', 'lights', 'obd'}.issubset(result['display']['meters']))
    result = await request(diagnostics139=False, corners139=False)
    self.assertEqual(set(result['display']['meters']), {'set', 'gap', 'ev', 'lights'})

  async def test_no_diagnostics_on_unpaired_channel(self):
    with self.assertRaises(WSServerHandshakeError):
      await self.client.ws_connect('/ws/sr108', origin='http://localhost', protocols=(PROTOCOL,))
    self.sr.key_path.unlink()
    with self.assertRaises(WSServerHandshakeError):
      await self.client.ws_connect('/ws/sr110', origin='http://localhost', protocols=(secure.PROTOCOL,))
    self.sr.energy.read = Mock()
    self.sr.energy.lights = Mock()
    self.sr.obd.read = Mock()
    with patch.object(self.sr.fault_reader, 'read') as fault, patch.object(hud, 'packet') as dm:
      ws = await self.client.ws_connect('/ws/sr108', origin='http://localhost', protocols=(PROTOCOL,))
      for req in (dict(op='gps116', instruments=True, corners139=True, diagnostics139=True),
                  dict(op='dtc139', module='BMS')):
        await ws.send_json(dict(id=7, **req))
        self.assertEqual(await ws.receive_json(timeout=3), dict(id=7, error='unknown'))
      await ws.close()
      fault.assert_not_awaited()
      dm.assert_not_called()
    self.sr.energy.read.assert_not_called()
    self.sr.energy.lights.assert_not_called()
    self.sr.obd.read.assert_not_called()
