"""Link discovery is carried by the Mac JetLink HUD only. No public listener."""
import json
import os
from pathlib import Path
import socket
import tempfile
import time
from .wire import RESULT, SIZE, local, receive, seal

DIR = Path('/dev/shm')
OFFER = DIR/'vasm-mac-offer.json'
LINK = DIR/'vasm-mac-link.json'
STATS = DIR/'vasm-stats.json'


def write(path, obj):
  with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as f:
    json.dump(obj, f, allow_nan=False)
  try:
    os.replace(f.name, path)
  finally:
    Path(f.name).unlink(missing_ok=True)


def fresh(path, ttl):
  try:
    stamp, value = json.loads(path.read_bytes()[:2048])
    if 0 <= time.monotonic()-stamp < ttl:
      return value
  except (OSError, ValueError, TypeError):
    pass
  return None


def advertise(builder, record):
  now = time.monotonic()
  ip = record.get('vehicle_network_address')
  if not builder.mac_display or not local(ip):
    if getattr(builder, '_dm_last', 0):
      LINK.unlink(missing_ok=True)
      builder._dm_last = 0
    return
  if now-getattr(builder, '_dm_last', 0) >= .25:
    write(LINK, [now, ip])
    builder._dm_last = now
  offer = fresh(OFFER, 1.5)
  if isinstance(offer, list) and offer[0] == ip:
    record['dmCompute'] = offer


class Remote:
  def __init__(self):
    self.listener = self.conn = self.ip = None
    self.retry = self.posted = 0.
    self.reason = 'local'
    self.infer_ms = 0.

  def close(self):
    for sock in (self.conn, self.listener):
      if sock:
        sock.close()
    self.conn = self.listener = self.ip = None
    try:
      OFFER.unlink(missing_ok=True)
    except OSError:
      pass

  def reset(self):
    self.close()
    self.retry = time.monotonic()+3
    self.reason = 'timeout'

  def ready(self):
    try:
      ip = fresh(LINK, .85)
      now = time.monotonic()
      if self.ip and self.ip != ip:
        self.close()
      if not ip or not local(ip):
        self.reason = 'local'
        return False
      if now < self.retry:
        return False
      if self.listener is None:
        self.key = os.urandom(32)
        self.listener = socket.socket()
        self.listener.bind((ip,0))
        self.listener.listen(1)
        self.listener.setblocking(False)
        self.ip, self.posted = ip, 0
      if now-self.posted > .35:
        write(OFFER, [now, [ip, self.listener.getsockname()[1], self.key.hex()]])
        self.posted = now
      if not self.conn:
        self.reason = 'waiting'
        try:
          self.conn,_ = self.listener.accept()
        except BlockingIOError:
          return False
        self.conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.conn.settimeout(.075)
        self.challenge = os.urandom(16)
        self.conn.sendall(seal(self.key, b'hello', self.challenge))
        receive(self.conn,self.key,b'ready'+self.challenge,0,time.monotonic()+.075)
        self.seq = 0
      return True
    except Exception:
      self.reset()
      return False

  def predict(self, raw, stamp):
    if len(raw) != SIZE or fresh(LINK,.85) != self.ip:
      raise ValueError()
    self.seq += 1
    ident = self.challenge + self.seq.to_bytes(8,'big')
    deadline = min(time.monotonic()+.19,stamp/1e9+.26)
    if deadline <= time.monotonic():
      raise TimeoutError()
    self.conn.settimeout(deadline-time.monotonic())
    self.conn.sendall(seal(self.key,b'image'+ident,raw))
    a,b,ms = RESULT.unpack(receive(self.conn,self.key,b'result'+ident,RESULT.size,deadline))
    if not (0 <= a <= 1 and 0 <= b <= 1 and 0 <= ms < 260 and time.monotonic() < deadline and fresh(LINK,.85)==self.ip):
      raise ValueError()
    self.reason,self.infer_ms = 'active',ms
    return a,b
