import base64
import hashlib
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from openpilot.selfdrive.carrot import sr_pair
from . import discover, secure, Feed


class TestDiscovery(unittest.IsolatedAsyncioTestCase):
  def test_discovery(self):
    sent = []
    d = discover.Beacon()
    d.connection_made(SimpleNamespace(sendto=lambda *args: sent.append(args)))
    probe = b'BridgeSR111?'+b'1'*32
    for packet, ip in ((b'junk','192.168.1.2'), (probe,'8.8.8.8'), (probe,'192.168.1.2')):
      d.datagram_received(packet, (ip, 55999))
    self.assertEqual(sent, [(probe.replace(b'?', b'!'), ('192.168.1.2', 55999))])

  async def test_confirm(self):
    with TemporaryDirectory() as d:
      path = Path(d)/'key'
      req = Path(d)/'request'
      sr_pair.rotate(path)
      old = path.read_bytes()
      for action in ['deny','timeout','allow']:
        pair = discover.Pairing(SimpleNamespace(key_path=path, feed=Feed()), req)
        app = web.Application()
        app.router.add_post('/pair', pair.handle)
        async with TestClient(TestServer(app)) as client:
          async def post(**data):
            resp = await client.post('/pair', headers={'X-SR-Pair':'111'}, json=data)
            self.assertEqual(resp.status, 200)
            return await resp.json()

          self.assertEqual((await client.post('/pair', json={})).status,403)
          private = ec.generate_private_key(ec.SECP256R1())
          raw = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
          hello = await post(op='start', public=base64.b64encode(raw).decode())
          pub = base64.b64decode(hello['public'])
          material = HKDF(hashes.SHA256(),32,hashlib.sha256(raw+pub).digest(),b'CarrotBridge/SR111').derive(
            private.exchange(ec.ECDH(),serialization.load_der_public_key(pub)))
          poll = dict(op='check',id=hello['id'],proof=discover.mac(material,'check/'+hello['id']))
          self.assertEqual((await post(**poll))['state'],'pending')
          prompt = sr_pair.pending(req)
          self.assertEqual(prompt['id'],hello['id'])
          self.assertEqual(path.read_bytes(),old)
          if action == 'timeout':
            pair.session['until'] = time.monotonic()-1
          else:
            sr_pair.decide(prompt,action=='allow',req)
          answer = await post(**poll)
          self.assertEqual(answer['state'],dict(deny='denied',timeout='expired',allow='allowed')[action])
          self.assertEqual((await post(**poll))['state'],'expired')
          self.assertEqual(path.read_bytes(),material[:16] if action=='allow' else old)
          self.assertFalse(req.exists())
          if action == 'allow':
            nonce = secrets.token_hex(16)
            resp = await post(op='ping',nonce=nonce)
            self.assertEqual(secure.crypt(material[:16],('sr111/verify/'+nonce).encode(),base64.b64decode(resp['proof']),False),b'C4')
