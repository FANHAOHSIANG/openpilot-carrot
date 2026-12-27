"""AEAD for the paired SR channel. Never accept plaintext on this endpoint."""
import base64
import json
import re
import secrets

from openpilot.selfdrive.carrot.sr_pair import KEY_FILE

PROTOCOL = 'carrot-sr110'


def read_key(path=KEY_FILE):
  try:
    key = path.read_bytes()
  except FileNotFoundError:
    return None
  if len(key) != 16:
    raise ValueError('invalid key')
  return key


def crypt(key, aad, data, encrypt):
  # Android Keystore AES/GCM/NoPadding uses a 96-bit IV and a 128-bit tag.
  iv = secrets.token_bytes(12) if encrypt else data[:12]
  if not encrypt and len(data) < 28:
    raise ValueError('short frame')
  try:
    from Crypto.Cipher import AES
  except ImportError:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    cipher = AESGCM(key)
    return iv + cipher.encrypt(iv, data, aad) if encrypt else cipher.decrypt(iv, data[12:], aad)
  ctx = AES.new(key, AES.MODE_GCM, nonce=iv)
  ctx.update(aad)
  if encrypt:
    ciphertext, tag = ctx.encrypt_and_digest(data)
    return iv + ciphertext + tag
  return ctx.decrypt_and_verify(data[12:-16], data[-16:])


class Channel:
  def __init__(self, key, server, client):
    if not all(re.fullmatch('[0-9a-f]{32}', x) for x in (server, client)):
      raise ValueError('invalid challenge')
    self.prefix = f'sr110/{server}/{client}/'
    self.key = key
    self.counter = 0

  def receive(self, frame):
    self.counter += 1
    data = base64.b64decode(frame, validate=True)
    raw = crypt(self.key, (self.prefix+f'c/{self.counter}').encode(), data, False)
    if len(raw) > 4096:
      raise ValueError('oversized request')
    return json.loads(raw)

  def reply(self, obj):
    raw = json.dumps(obj, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()
    return base64.b64encode(crypt(self.key, (self.prefix+f's/{self.counter}').encode(), raw, True)).decode()
