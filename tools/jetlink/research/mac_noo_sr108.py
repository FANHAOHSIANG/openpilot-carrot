"""Read only the paired navigation fields of an offline SR108 export."""
import json
import math
from pathlib import Path
import time
import zipfile

import numpy as np

from mac_noo_v8 import px


CLEAR = {'command_only', 'fix', 'clock', 'off_route', 'arrived', 'ended', 'stopped'}


def events(folder):
  instructions = Path(folder) / 'instructions.jsonl'
  if instructions.is_symlink() or not instructions.is_file() or not 0 < instructions.stat().st_size <= 32 << 20:
    raise ValueError('Missing or invalid SR108 instructions')
  rows = []
  generation, last_time, ended = 0, -math.inf, False
  with instructions.open(encoding='utf-8') as f:
    for i, line in enumerate(f):
      row = json.loads(line)
      status, current = row['status'], row['generation']
      if type(current) is not int or not generation <= current < 2**64 or current < 1:
        raise ValueError('Invalid route generation')
      if current != generation:
        ended = False
        generation = current
      if status == 'stopped':
        rows.append((status, current, None))
        if f.read(1):
          raise ValueError('Data after stop')
        break
      if type(row['frame']) is not int or row['frame'] != i or (status != 'paired' and status not in CLEAR):
        raise ValueError('Invalid frame sequence or status')
      if row['map_valid'] is not (status == 'paired') or (ended and status != 'ended'):
        raise ValueError('Inconsistent or stale SR108 route')
      t = row['t']
      if status != 'clock':
        if type(t) not in (int, float) or not math.isfinite(t) or t <= last_time:
          raise ValueError('Invalid SR108 time')
        last_time = t
      ended = status in ('arrived', 'ended')
      rows.append((status, current, row.get('command')))
  if not rows:
    raise ValueError('Empty SR108 export')
  return rows


def inputs(folder, index, expected):
  path = Path(folder) / f'frame-{index:06d}.npz'
  if path.is_symlink() or not path.is_file() or path.stat().st_size > 1 << 20:
    raise ValueError('Missing or invalid SR108 pair')
  with zipfile.ZipFile(path) as archive:
    names = archive.namelist()
    if len(names) != len(set(names)) or sum(e.file_size for e in archive.infolist()) > 1 << 20:
      raise ValueError('Ambiguous or oversized SR108 pair')
    def load(name, shape):
      with archive.open(name + '.npy') as f:
        if np.lib.format.read_magic(f) != (1, 0):
          raise ValueError('Unsupported SR108 tensor format')
        layout, fortran, dtype = np.lib.format.read_array_header_1_0(f)
        if layout != shape or dtype != np.float32:
          raise ValueError('Invalid SR108 tensor layout')
        data = np.frombuffer(f.read(), dtype).reshape(shape, order='F' if fortran else 'C')
      if not np.isfinite(data).all():
        raise ValueError('Invalid SR108 tensor')
      return data
    pixels = load('nav_map', (1, 1, 256, 256))[0, 0]
    command = load('navigation', (1, 47))[0]
  if pixels.min() < 0 or pixels.max() > 255 or not pixels.any() or not np.array_equal(pixels, np.floor(pixels)):
    raise ValueError('Invalid map pixels')
  onehot = np.zeros(46, np.float32)
  if expected is not None:
    if type(expected) is not int or expected not in range(46):
      raise ValueError('Invalid command number')
    onehot[expected] = 1
  if not np.array_equal(command[:-1], onehot) or not 0 <= command[-1] <= 30 or (expected is None and command[-1]):
    raise ValueError('Mismatched navigation command')
  return pixels, command


def packet(nav, spec, index, row, folder):
  status, generation, cmd = row
  paired = status == 'paired'
  nav.views['nav_map'].fill(0)
  nav.views['navigation'].fill(0)
  if paired:
    pixels, command = inputs(folder, index, cmd)
    nav.views['nav_map'][:] = pixels
    nav.views['navigation'][:] = command
  packed = np.zeros(spec.packed_nelem + px.PIXELS.stop, np.float32)
  wire = packed[spec.packed_nelem:]
  # This is a sequence of sampled instructions, not synchronized camera or motion data.
  stamp = 1_000_000_000 + index * 50_000_000
  wire[:px.MOTION] = px.motion(0, 0., 0., False, False, index, stamp)
  metadata = (generation, 0, time.monotonic_ns() + 1_000_000_000) if paired else None
  nav.pack(wire, metadata, (index, stamp, 0., 0.))
  if paired:
    actual = wire[px.PIXELS].astype('<u2').view('u1').reshape(256, 256)
    route = sum(int(part) << shift for part, shift in zip(wire[px.ROUTE], (48, 32, 16, 0), strict=True))
    if route != generation or not np.array_equal(pixels, actual) or not np.array_equal(command, wire[px.COMMAND]):
      raise ValueError('SR108 payload changed')
    expected = (generation, cmd) if cmd in (10, 15) and command[-1] <= 1 else None
    if nav.route != expected:
      raise ValueError('Incorrect turn eligibility')
  elif wire[px.SPEED:].any() or nav.route is not None:
    raise ValueError('Stale command after route loss')
  return packed
