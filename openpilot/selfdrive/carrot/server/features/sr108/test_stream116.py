"""One SR125 session on loopback, using only synthetic paired exposures and a temporary key."""
import base64
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.carrot.sr_pair import rotate
from openpilot.selfdrive.ui.onroad import scene_objects as scene, scene_occupancy as occ
from . import discover, register, scene116, secure, wide116
if __package__ == 'sr108':
  import cockpit_vision as worker
else:
  from .. import cockpit_vision as worker


async def no_discovery(_app):
  # Do not open a UDP discovery listener during a loopback test.
  yield


class PairedCameraStream(unittest.IsolatedAsyncioTestCase):
  async def test_continuous_dual_camera(self):
    root = Path(self.enterContext(TemporaryDirectory()))
    key_path = root / 'pair' / 'key'
    key = bytes.fromhex(rotate(key_path))
    flags = {'IsOnroad', 'CarrotVisionEnabled'}
    params = NS(get_bool=flags.__contains__)
    viewer = Mock(spec=worker.Vision)
    gps = Mock(return_value={'receiver': 'gpsLocation', 'ageMs': 40})
    meters = Mock(return_value={'gap': 3, 'set': 90})
    app = web.Application()
    app.update(params=params, cockpit_vision=viewer, sr_measured_fix=gps, sr_instruments=meters)
    with patch.object(secure, 'KEY_FILE', key_path), patch.object(discover, 'beacon', no_discovery):
      register(app, root)

    # Advance only the exposure and display clocks. Leave asyncio's clock alone.
    now = 100.
    self.enterContext(patch.object(scene116, 'time', NS(monotonic=lambda: now)))
    self.enterContext(patch.object(scene, 'camera_clock', lambda: now + 12.))
    self.enterContext(patch.object(scene, 'PACKET', root / 'objects.json'))
    self.enterContext(patch.object(worker, 'ROAD_READY', root / 'pending.json'))
    self.enterContext(patch.object(occ, 'PACKET', root / 'surface.json'))
    self.enterContext(patch.object(wide116, 'WIDE', root / 'wide.json'))

    def publish(i, empty=False):
      def frame(name, age):
        return NS(name=name, frame=i, stamp=now-age, boot_eof=round((now+12.-age)*1e9))

      road = [('truck', 20. + i/10, 0., None)]
      wide = [('person', 8., -3., None), ('motorcycle', 10., 3., None)]
      pair = [(frame('road', .095), [] if empty else road, {}),
              (frame('wide', .080), [] if empty else wide, {})]
      worker.publish(scene.PACKET, scene.combine(pair))

    async with TestClient(TestServer(app, host='127.0.0.1')) as client:
      ws = await client.ws_connect('/ws/sr110', origin='http://localhost', protocols=(secure.PROTOCOL,))
      server = await ws.receive_str(timeout=5)
      nonce = secrets.token_hex(16)
      await ws.send_str(nonce)
      prefix = f'sr110/{server}/{nonce}/'
      serial = 0

      async def poll():
        nonlocal serial
        serial += 1
        req = dict(id=serial, op='gps116', instruments=True, scene=True, space=True)
        frame = secure.crypt(key, f'{prefix}c/{serial}'.encode(), json.dumps(req).encode(), True)
        await ws.send_str(base64.b64encode(frame).decode())
        raw = base64.b64decode(await ws.receive_str(timeout=5))
        reply = json.loads(secure.crypt(key, f'{prefix}s/{serial}'.encode(), raw, False))
        self.assertEqual(reply['id'], serial)
        self.assertNotIn('error', reply)
        self.assertEqual(reply['fix'], None if gps.side_effect else gps.return_value)
        display = reply['display']
        self.assertEqual(display.get('meters') or {}, {} if meters.side_effect else meters.return_value)
        return display

      def check_pair(display, i):
        self.assertEqual(display['status'], 'ok')
        self.assertCountEqual(display['lenses'], ['road', 'wide'])
        self.assertTrue(0 < display['ttl'] <= 555)
        self.assertEqual([row[0] for row in display['objects']], ['truck', 'person', 'motorcycle'])
        self.assertEqual(display['objects'][0][1], 20. + i/10)

      # Forty successive SR125 polls span six simulated seconds on the same socket.
      for i in range(40):
        now += .15
        publish(i)
        check_pair(await poll(), i)
      self.assertEqual(viewer.watch.call_count, 40)
      viewer.watch.assert_called_with(params, space=True)

      now += .15
      publish(40, empty=True)
      empty = await poll()
      self.assertCountEqual(empty['lenses'], ['road', 'wide'])
      self.assertEqual(empty['objects'], [])
      self.assertGreater(empty['ttl'], 0)

      publish(41)
      check_pair(await poll(), 41)
      now += .6
      stale = await poll()
      self.assertEqual((stale['lenses'], stale['objects'], stale['ttl']), ([], [], 0))
      publish(42)
      check_pair(await poll(), 42)

      flags.remove('CarrotVisionEnabled')
      count = viewer.watch.call_count
      disabled = await poll()
      self.assertEqual(disabled['status'], 'disabled')
      self.assertNotIn('objects', disabled)
      self.assertEqual(viewer.watch.call_count, count)
      flags.add('CarrotVisionEnabled')
      for i, fault in enumerate(('meters', 'gps', 'diagnostics', 'recovered'), 43):
        with self.subTest(fault=fault):
          now += .15
          meters.side_effect = OSError('synthetic meter failure') if fault == 'meters' else None
          gps.side_effect = OSError('synthetic GPS failure') if fault == 'gps' else None
          viewer.diagnostics.side_effect = OSError() if fault == 'diagnostics' else None
          publish(i)
          check_pair(await poll(), i)
      self.assertEqual(viewer.watch.call_count, serial-1)
      await ws.close()
