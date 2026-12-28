import asyncio
import base64
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from aiohttp import web, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.carrot.sr_pair import rotate
from . import secure, register, Service, PROTOCOL
from .test_guidance import sample
from .test_noo import fixture
from .live import Fix, Observer


class Secure(unittest.IsolatedAsyncioTestCase):
  async def test_channel(self):
    with TemporaryDirectory() as tmp:
      key_path = Path(tmp)/'private/key'
      key = bytes.fromhex(rotate(key_path))
      self.assertEqual(key_path.stat().st_mode & 0o777, 0o600)
      app = web.Application()
      measured = Mock(return_value={'receiver': 'gpsLocation', 'ageMs': 180})
      app['sr_measured_fix'] = measured
      app['sr_instruments'] = lambda: dict(gap=3, set=98)
      with patch.object(secure, 'KEY_FILE', key_path):
        register(app, Path(tmp))
      async with TestClient(TestServer(app)) as client:
        with self.assertRaises(WSServerHandshakeError):
          await client.ws_connect('/ws/sr108', origin='http://localhost', protocols=(PROTOCOL,))
        async def open_session():
          ws = await client.ws_connect('/ws/sr110', origin='http://localhost', protocols=(secure.PROTOCOL,))
          s = await ws.receive_str()
          c = secrets.token_hex(16)
          await ws.send_str(c)
          return ws, f'sr110/{s}/{c}/'

        def pack(prefix, n, req, k=key):
          return base64.b64encode(secure.crypt(k, (prefix+'c/'+str(n)).encode(), json.dumps(req).encode(), True)).decode()

        async def exchange(ws, prefix, n, req):
          await ws.send_str(pack(prefix, n, req))
          raw = base64.b64decode(await ws.receive_str())
          return json.loads(secure.crypt(key, (prefix+'s/'+str(n)).encode(), raw, False))

        ws, prefix = await open_session()
        sample_reply = await exchange(ws, prefix, 1, dict(id=1, op='gps116'))
        self.assertEqual(sample_reply['fix'], measured.return_value)
        measured.assert_called_once_with()
        self.assertNotIn('display', sample_reply)
        richer = await exchange(ws, prefix, 2, dict(id=2, op='gps116', instruments=True, scene=True, space=True))
        self.assertEqual(richer['display'], dict(meters=dict(gap=3, set=98), status='disabled'))
        self.assertEqual(richer['fix'], measured.return_value)
        refused = await exchange(ws, prefix, 3, dict(id=3, op='mapUpdate116', confirm=True, offer='stale'))
        self.assertEqual(refused['error'], 'confirm')
        await ws.close()

        status = dict(id=1, op='status')
        ws, prefix = await open_session()
        replay = pack(prefix, 1, status)
        self.assertIn('ready', await exchange(ws, prefix, 1, status))
        await ws.send_str(replay)
        self.assertEqual((await ws.receive()).type, web.WSMsgType.CLOSE)
        for attack in ('old_session', 'wrong_key', 'plaintext', 'tampered'):
          ws, prefix = await open_session()
          frame = pack(prefix, 1, status, secrets.token_bytes(16))
          if attack == 'tampered':
            frame = pack(prefix, 1, status)
            frame = ('A' if frame[0] != 'A' else 'B') + frame[1:]
          await ws.send_str({'old_session': replay, 'plaintext': json.dumps(status)}.get(attack, frame))
          self.assertEqual((await ws.receive()).type, web.WSMsgType.CLOSE)
        ws, prefix = await open_session()
        with patch.object(Service, 'handle', return_value=fixture()):
          result = await exchange(ws, prefix, 1, dict(id=1, op='route', sync=1))
        g = result['generation']
        with patch('asyncio.create_subprocess_exec') as spawn:
          process = spawn.return_value
          process.returncode = None
          process.terminate = Mock()
          started = asyncio.Event()
          async def wait():
            started.set()
            await asyncio.sleep(2)
          process.stdout.readline.side_effect = wait
          res = await exchange(ws, prefix, 2, sample(1, g))
          self.assertEqual(res['check']['status'], 'checking')
          await asyncio.wait_for(started.wait(), 2.)
          await exchange(ws, prefix, 3, sample(2, g))
          spawn.assert_awaited_once()
          self.assertIn('--live', spawn.await_args.args)
          rotate(key_path)
          await ws.send_str(pack(prefix, 4, sample(3, g)))
          self.assertEqual((await ws.receive()).type, web.WSMsgType.CLOSE)
          await asyncio.sleep(.7)
          process.terminate.assert_called_once()

  def test_lateral(self):
    from .guidance import Plan
    plan = fixture()
    p = Plan(plan)
    data = dict(p.fields(0, 0., 1, 1), token=p.token, deadline=2., plan=plan, progress=[0, 0.])
    lon, lat = plan['path'][0]
    report, tensors = Observer(None).frame(data, Fix([lon, lat+.00013], 1., 4., 90., 9.), 1.)
    self.assertEqual(report['status'], 'lateral_mismatch')
    self.assertFalse(tensors)
