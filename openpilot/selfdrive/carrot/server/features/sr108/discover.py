"""SR111 local discovery. UDP replies are hints only. Pairing needs physical approval."""
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import time

from aiohttp import web
from openpilot.selfdrive.carrot import sr_pair
from . import secure

PORT = 37711
PREFIX = b'BridgeSR111?'
DIGITS = re.compile('[0-9a-f]{32}')


def local(host):
  try:
    addr = ipaddress.ip_address(host)
    return (addr.is_private or addr.is_link_local) and not addr.is_unspecified and not addr.is_multicast
  except ValueError:
    return False


class Beacon(asyncio.DatagramProtocol):
  def connection_made(self, transport):
    self.transport = transport
    self.next = 0.

  def datagram_received(self, data, peer):
    if (time.monotonic() >= self.next and local(peer[0]) and
        re.fullmatch(rb'BridgeSR111\?[0-9a-f]{32}', data)):
      self.next = time.monotonic()+.05
      self.transport.sendto(b'BridgeSR111!'+data[len(PREFIX):], peer)


async def beacon(app):
  transport = None
  try:
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(Beacon, local_addr=('0.0.0.0', PORT))
  except OSError:
    pass  # A saved address or manual entry remains usable.
  try:
    yield
  finally:
    if transport:
      transport.close()


def agree(client, mac_vision=False):
  """P-256 ephemeral ECDH with HKDF-SHA256. Bind both encoded public keys."""
  info = b'CarrotBridge/SR111/mac116' if mac_vision else b'CarrotBridge/SR111'
  raw = base64.b64decode(client, validate=True)
  if len(raw) != 91:
    raise ValueError('public key')
  try:
    from Crypto.PublicKey import ECC
    from Crypto.Protocol.DH import key_agreement
    from Crypto.Protocol.KDF import HKDF
    from Crypto.Hash import SHA256
  except ImportError:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    peer = serialization.load_der_public_key(raw)
    if not isinstance(peer, ec.EllipticCurvePublicKey) or not isinstance(peer.curve, ec.SECP256R1):
      raise ValueError('curve')
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    material = HKDF(algorithm=hashes.SHA256(), length=32, salt=hashlib.sha256(raw+public).digest(),
                    info=info).derive(private.exchange(ec.ECDH(), peer))
  else:
    peer = ECC.import_key(raw)
    if peer.has_private() or peer.curve != 'NIST P-256':
      raise ValueError('curve')
    private = ECC.generate(curve='P-256')
    public = private.public_key().export_key(format='DER')
    material = key_agreement(eph_priv=private, eph_pub=peer,
      kdf=lambda z: HKDF(z, 32, hashlib.sha256(raw+public).digest(), SHA256, context=info))
  return base64.b64encode(public).decode(), material


def mac(material, name):
  return hmac.digest(material[16:], name.encode(), 'sha256').hex()


class Pairing:
  def __init__(self, service, path=sr_pair.PENDING):
    self.service, self.path = service, path
    self.session = None
    self.next_start = 0.

  async def handle(self, request):
    if (not local(request.remote) or request.headers.get('Origin') or request.headers.get('X-SR-Pair') != '111'
        or request.content_length is None or request.content_length > 768):
      raise web.HTTPForbidden()
    try:
      data = await request.json()
      if not isinstance(data, dict) or not isinstance(data.get('op'), str):
        raise ValueError('invalid request')
      result = self.process(data, request.remote)
    except (TypeError, ValueError, KeyError, IndexError, OSError):
      raise web.HTTPBadRequest() from None
    return web.json_response(result, headers={'Cache-Control':'no-store'})

  def expire(self, token):
    if self.session and self.session['id'] == token and time.monotonic() >= self.session['until']:
      self.clear()

  def process(self, data, peer):
    now = time.monotonic()
    op = data['op']
    role = data.get('role', 'sr111')
    if role not in ('sr111', 'mac116'):
      raise ValueError('role')
    if op == 'ping' and role == 'sr111':
      challenge = data['nonce']
      if not DIGITS.fullmatch(challenge):
        raise ValueError('nonce')
      key = secure.read_key(self.service.key_path)
      if key is None:
        return {'state':'new'}
      proof = secure.crypt(key, ('sr111/verify/'+challenge).encode(), b'C4', True)
      return {'state':'known', 'proof':base64.b64encode(proof).decode()}
    if self.session and self.session['until'] <= now:
      self.clear()
    if op == 'start':
      if self.session or now < self.next_start or self.service.feed.snapshot()['state'] == 'active':
        return {'state':'busy'}
      self.next_start = now + 2
      public, material = agree(data['public'], role == 'mac116')
      token = secrets.token_hex(16)
      self.session = dict(id=token, role=role, peer=peer, material=material, until=now+8, shown=False)
      asyncio.get_running_loop().call_later(8.1, self.expire, token)
      return {'state':'compare', 'id':token, 'public':public}
    s = self.session
    if not s or op != 'check' or s['role'] != role or s['peer'] != peer or data['id'] != s['id']:
      return {'state':'expired'}
    secret = s['material']
    if not hmac.compare_digest(mac(secret, 'check/'+s['id']), data['proof']):
      raise ValueError('proof')
    if not s['shown']:
      code = str(int(mac(secret, 'display')[:8], 16) % 100000000).zfill(8)
      s.update(until=now+55, shown=True)
      asyncio.get_running_loop().call_later(55.1, self.expire, s['id'])
      self.path.with_name('answer').unlink(missing_ok=True)
      sr_pair.replace(self.path, json.dumps(dict(id=s['id'], until=s['until'], code=code, role=role)).encode())
    try:
      answer = self.path.with_name('answer').read_text()
    except FileNotFoundError:
      return {'state':'pending'}
    if answer == s['id']+'/yes' and self.service.feed.snapshot()['state'] != 'active':
      sr_pair.replace(self.service.mac_key_path if role == 'mac116' else self.service.key_path, secret[:16])
      self.clear()
      return {'state':'allowed', 'proof':mac(secret, 'allowed/'+s['id'])}
    self.clear()
    return {'state':'denied'}

  def clear(self):
    self.session = None
    self.path.unlink(missing_ok=True)
    self.path.with_name('answer').unlink(missing_ok=True)
