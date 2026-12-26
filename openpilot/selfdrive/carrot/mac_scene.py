"""One-way ROAD display results. No cereal publishers or control inputs."""
import hashlib
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import secrets
import socket
import struct
import tempfile
import time

from openpilot.selfdrive.carrot.scene_cells import unpack_surface

PATH = Path('/dev/shm/carrot-mac-scene-v1.json')
TTL = .75
KINDS = ('person', 'crosswalk', 'cone', 'motorcycle', 'bicycle', 'car', 'bus', 'truck')
NETWORKS = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def valid(points):
  return isinstance(points, list) and len(points) <= 16 and all(
    isinstance(p, list) and len(p) == 3 and p[0] in KINDS and
    all(type(n) in (int, float) and math.isfinite(n) for n in p[1:]) and
    abs(p[1]) <= 12 and 1 <= p[2] <= 60 for p in points)


class Scene(list):
  def __init__(self, payload):
    if isinstance(payload, dict):
      if set(payload) != {'p', 'v'} or not isinstance(payload['v'], str):
        raise ValueError("invalid scene fields")
      points, self.geometry = payload['p'], unpack_surface(payload['v'])
    else:
      points, self.geometry = payload, ((), ())
    if not valid(points):
      raise ValueError("invalid objects")
    super().__init__(points)


class SceneReceiver:
  """Runs only in the HUD snapshot subprocess. Each ROAD capture gets one reply."""
  def __init__(self, path=PATH):
    self.path = path
    self.sock = None
    self.pending = {}
    self.last = -1.

  def close(self):
    if self.sock is not None:
      self.sock.close()
      self.sock = None
      try:
        self.path.unlink(missing_ok=True)
      except OSError:
        pass
    self.pending.clear()
    self.last = -1.

  def update(self, record, enabled, now):
    try:
      address = record.get('vehicle_network_address')
      if not enabled or not address or not any(ipaddress.IPv4Address(address) in net for net in NETWORKS):
        self.close()
        return
      if self.sock is None or self.sock.getsockname()[0] != address:
        self.close()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.sock.bind((address, 0))
      self.pending = {k: v for k, v in self.pending.items() if 0 <= now - v[0] < TTL}
      for _ in range(8):
        try:
          data = self.sock.recv(1201)
        except BlockingIOError:
          break
        self.accept(data, now)
      road = record['cameras'].get('road')
      if not road:
        return
      fid, capture = road['frame'], road['capture_time']
      if not (0 <= now - capture < .4 and capture > self.last and 0 <= fid < 2**32):
        return
      if fid not in self.pending:
        self.pending[fid] = capture, secrets.token_bytes(32)
      stamp, key = self.pending[fid]
      if stamp == capture:
        record['mac_scene_v1'] = [self.sock.getsockname()[1], key.hex()]
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
      self.close()

  def accept(self, data, now):
    if not 38 <= len(data) <= 1200:
      return
    fid, = struct.unpack_from('!I', data)
    if fid not in self.pending:
      return
    stamp, key = self.pending[fid]
    if stamp <= self.last or not 0 <= now - stamp < TTL:
      return
    if not hmac.compare_digest(data[-32:], hmac.digest(key, data[:-32], hashlib.sha256)):
      return
    try:
      points = json.loads(data[4:-32])
      Scene(points)  # validate before publishing even when the scene has no objects
      with tempfile.NamedTemporaryFile('w', dir=self.path.parent, delete=False) as f:
        json.dump([stamp, fid, points], f, allow_nan=False)
      try:
        os.replace(f.name, self.path)
      finally:
        Path(f.name).unlink(missing_ok=True)
      self.last = stamp
      del self.pending[fid]
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
      return


def read_scene(path=PATH):
  try:
    with path.open('rb') as f:
      stamp, fid, points = json.loads(f.read(2049))
    age = time.monotonic() - stamp
    if 0 <= age < TTL and type(fid) is int:
      return Scene(points)
  except (OSError, ValueError, TypeError, OverflowError, RecursionError):
    pass
  return []
