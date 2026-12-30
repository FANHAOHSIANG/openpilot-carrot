"""SR/Mac paired observer loopback with simulated exposures and independent clocks."""
import asyncio
import base64
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from aiohttp import web, WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.carrot import sr_pair
from . import discover, mac116, register, scene116, secure
from .test_stream116 import no_discovery, worker


class Peer:
  def __init__(self, ws, key):
    self.ws, self.key, self.i = ws, key, 0

  async def open(self):
    server = await self.ws.receive_str(timeout=2)
    nonce = secrets.token_hex(16)
    await self.ws.send_str(nonce)
    self.prefix = f'sr110/{server}/{nonce}/'
    return self

  async def send(self, op, **kw):
    self.i += 1
    d = json.dumps(dict(id=self.i, op=op, **kw)).encode()
    frame = secure.crypt(self.key, f'{self.prefix}c/{self.i}'.encode(), d, True)
    await self.ws.send_str(base64.b64encode(frame).decode())

  async def poll(self, op='macVision116', **kw):
    await self.send(op, **kw)
    frame = base64.b64decode(await self.ws.receive_str(timeout=2))
    d = json.loads(secure.crypt(self.key, f'{self.prefix}s/{self.i}'.encode(), frame, False))
    assert d.pop('id') == self.i
    return d


class TestMac(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    root = Path(self.enterContext(TemporaryDirectory()))
    self.key = bytes.fromhex(sr_pair.rotate(root/'key'))
    self.mk = bytes.fromhex(sr_pair.rotate(root/'sr-mac116.key'))
    self.now, self.suspend = 100., 10.
    self.flags = {'CarrotVisionEnabled', 'IsOnroad'}
    self.viewer = Mock(spec=worker.Vision)
    self.params = NS(get_bool=self.flags.__contains__)
    app = self.app = web.Application()
    app.update(params=self.params, cockpit_vision=self.viewer, sr_measured_fix=lambda: {'ageMs': 12},
               sr_instruments=lambda: {'gap': 3})
    with patch.object(secure, 'KEY_FILE', root/'key'), patch.object(discover, 'beacon', no_discovery):
      register(app, root)
    self.enterContext(patch.object(mac116, 'time', NS(monotonic=lambda: self.now, CLOCK_BOOTTIME=0,
                                                     clock_gettime=lambda _: self.now+self.suspend)))
    self.capture = self.enterContext(patch.object(mac116.Broker, 'capture', side_effect=self.frame))
    self.enterContext(patch.object(scene116, 'observations', return_value=None, side_effect=lambda *_: dict(
      ttl=400, lenses=['road'], objects=[['car', 10, 2, None]], lamps=['local'], lampMs=124, bikes=[[0, 2, []]], bikeMs=100)))
    self.client = await self.enterAsyncContext(TestClient(TestServer(app, host='127.0.0.1')))
    self.sr = await self.peer(self.key, secure.PROTOCOL)
    self.mac = await self.peer(self.mk, mac116.PROTOCOL)

  async def peer(self, key, protocol):
    ws = await self.client.ws_connect('/ws/sr110', origin='http://localhost', protocols=(protocol,))
    return await Peer(ws, key).open()

  def frame(self):
    return NS(stamp=self.now-.04, boot=self.now+self.suspend-.04, road=b'R', wide=b'W',
              project=lambda r, w: [[k, 11, -2, None] for k, _ in r+w])

  async def display(self, mode='auto', scene=True):
    d = await self.sr.poll('gps116', instruments=True, visionMode=mode, scene=scene, space=True)
    self.assertEqual(d['fix'], {'ageMs': 12})
    self.assertEqual(d['display']['meters'], {'gap': 3})
    return d['display']

  async def send_pair(self, empty=False):
    self.now += .26
    data = (await self.mac.poll(ready=True))['pair']
    self.assertEqual(base64.b64decode(data['road']), b'R')
    self.assertEqual(base64.b64decode(data['wide']), b'W')
    self.now += .08
    self.result = dict(ticket=data['ticket'], road=[] if empty else [['truck', .4, .4, .1, .2, .9]],
                       wide=[] if empty else [['motorcycle', .3, .4, .1, .1, .8]])
    return await self.mac.poll(ready=True, result=self.result)

  async def test_takeover_and_resume(self):
    self.assertEqual(await self.mac.poll(ready=True), {'macState':'idle'})
    self.capture.assert_not_called()
    self.assertEqual((await self.display())['visionSource'], 'c4')
    for i in range(6):
      await self.send_pair()
      d = await self.display()
      self.assertEqual(d['visionSource'], 'c4' if i < 5 else 'mac')
      self.assertEqual((await self.display('mac'))['visionSource'], 'c4' if i == 0 else 'mac')
    self.assertEqual(d['lenses'], ['road','wide'])
    self.assertEqual([r[0] for r in d['objects']], ['truck','motorcycle'])
    self.assertEqual(d['lamps'], ['local'])
    self.assertNotIn('bikes', d)
    self.assertEqual(d['macResultMs'], 120)
    self.assertTrue(500 < d['ttl'] <= 530)
    self.viewer.watch.assert_called_with(self.params, space=True, auxiliary=True)
    await self.send_pair(empty=True)
    self.assertEqual((await self.display())['objects'], [])
    await self.mac.ws.close()
    d = await self.display()
    self.assertEqual((d['visionSource'], d['objects'][0][0]), ('c4', 'car'))
    self.viewer.watch.assert_called_with(self.params, space=True)

  async def test_worker_priority(self):
    with TemporaryDirectory() as d, patch.object(worker, 'DEMAND', Path(d)/'local'), patch.object(worker, 'AUX', Path(d)/'aux'):
      viewer = worker.Vision()
      with patch.object(worker.asyncio, 'create_subprocess_exec', return_value=NS(returncode=None)) as start:
        viewer.watch(self.params, auxiliary=True)
        await viewer.start
        self.assertTrue(worker.wanted(self.params))
        self.assertFalse(worker.active(worker.DEMAND))
        viewer.watch(self.params)
        self.assertTrue(worker.active(worker.DEMAND))
        self.assertEqual(start.call_count, 1)
        self.flags.remove('CarrotVisionEnabled')
        self.assertFalse(worker.wanted(self.params))

  async def test_clock_deadline_and_recovery(self):
    await self.display('mac')
    await self.send_pair()
    await self.send_pair()
    self.assertEqual((await self.display('mac'))['visionSource'], 'mac')
    self.now += .19
    pair = (await self.mac.poll(ready=True))['pair']
    self.now += .32
    self.result.update(ticket=pair['ticket'])
    self.assertEqual((await self.mac.poll(ready=True, result=self.result))['macState'], 'stale')
    self.assertEqual((await self.display('mac'))['visionSource'], 'c4')
    await self.send_pair()
    self.assertEqual((await self.display('mac'))['visionSource'], 'c4')
    await self.send_pair()
    self.assertEqual((await self.display('mac'))['visionSource'], 'mac')
    self.now += .7
    self.assertEqual((await self.display('mac'))['visionSource'], 'c4')

  async def test_no_viewer_no_camera(self):
    for mode in ('off', 'android', 'dual', 'c4', None):
      await self.display(mode)
      self.assertEqual((await self.mac.poll(ready=True))['macState'], 'idle')
    await self.display()
    self.now += 1.2
    self.assertEqual((await self.mac.poll(ready=True))['macState'], 'idle')
    await self.display()
    self.flags.remove('CarrotVisionEnabled')
    self.assertEqual((await self.mac.poll(ready=True))['macState'], 'idle')
    self.assertEqual((await self.display())['status'], 'disabled')
    self.capture.assert_not_called()

  async def test_untrusted_inputs(self):
    await self.display()
    await self.send_pair()
    self.assertEqual((await self.mac.poll(ready=True, result=self.result))['macState'], 'stale')
    self.now += .3
    pair = (await self.mac.poll(ready=True))['pair']
    self.suspend += 2
    self.result.update(ticket=pair['ticket'])
    self.assertEqual((await self.mac.poll(ready=True, result=self.result))['macState'], 'stale')
    self.assertEqual((await self.display('mac'))['visionSource'], 'c4')
    await self.send_pair()
    self.assertEqual((await self.mac.poll(ready=False))['macState'], 'busy')
    self.assertEqual((await self.display('mac'))['visionSource'], 'c4')
    self.capture.side_effect = lambda: 'busy'
    self.now += .3
    self.assertEqual((await self.mac.poll(ready=True))['macState'], 'busy')
    for rows in (None, [['car', 0, 0, 1, 1, float('nan')]], [['truck', .2, .1, .9, .1, .8]],
                 [['traffic light', 0, 0, 1, 1, .9]], [['car', 0, 0, .1, .1, .9]]*21):
      with self.assertRaises(ValueError):
        mac116.boxes(rows)
    self.assertEqual(mac116.boxes([['truck', .3, .2, .5, .1, .34]]), [])

  async def test_mac_does_not_displace_navigation(self):
    # The GPS connection in setUp and three SR clients exhaust the SR budget.
    peers = [await self.peer(self.key, secure.PROTOCOL) for _ in range(3)]
    with self.assertRaises(WSServerHandshakeError):
      await self.peer(self.key, secure.PROTOCOL)
    await self.display()
    self.assertIn('pair', await self.mac.poll(ready=True))
    reconnect = await self.peer(self.mk, mac116.PROTOCOL)
    self.assertEqual(await reconnect.poll(ready=True), {'macState': 'busy'})
    with self.assertRaises(WSServerHandshakeError):
      await self.peer(self.mk, mac116.PROTOCOL)
    await reconnect.ws.close()
    for peer in peers:
      self.assertEqual((await peer.poll('gps116'))['fix'], {'ageMs': 12})
      await peer.ws.close()
    self.capture.assert_called_once()

  async def test_isolated_keys_and_ops(self):
    for key, protocol in ((self.key, mac116.PROTOCOL), (self.mk, secure.PROTOCOL)):
      wrong = await self.peer(key, protocol)
      await wrong.send('macVision116', ready=True)
      self.assertEqual((await wrong.ws.receive(timeout=2)).type, WSMsgType.CLOSE)
    await self.mac.send('gps116', instruments=True)
    self.assertEqual((await self.mac.ws.receive(timeout=2)).type, WSMsgType.CLOSE)
    self.assertNotIn('pair', await self.sr.poll(ready=True))
    self.capture.assert_not_called()

  async def test_revocation_during_capture(self):
    import threading
    gate = threading.Event()
    started = asyncio.Event()
    loop = asyncio.get_running_loop()

    def read():
      loop.call_soon_threadsafe(started.set)
      gate.wait(2.)
      return self.frame()

    await self.display()
    self.capture.side_effect = read
    attempt = asyncio.create_task(self.mac.poll(ready=True))
    await asyncio.wait_for(started.wait(), 1.)
    await self.display('off', False)
    gate.set()
    self.assertEqual(await attempt, {'macState': 'idle'})
