"""Isolated NOO v8 adapter for Apple Silicon. No device, socket or control output."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import tempfile
import time

import numpy as np

from mac_px_host import MacEngine, check_engine, machine_report, pinned_spec, px, report_progress, verify_model_metadata
from jetlink.noo_host import Policy
from jetlink.queues import make_queues
from openpilot.selfdrive.modeld.jetlink.noo_v8 import Navigation

TAPS = ('state_feat_q', 'state_desire_q')
HISTORY = ('state_map_features_q', 'state_navigation_features_q')
TYPES = {'tensor(float)': np.float32, 'tensor(float16)': np.float16, 'tensor(uint8)': np.uint8}
FILES = ('turn.onnx', 'curb.onnx')


def read_heads(folder):
  # Operator-supplied checksums ensure file integrity, not publisher identity.
  pins = json.loads((folder / 'sha256.json').read_text())
  if not isinstance(pins, dict) or set(pins) != set(FILES):
    raise ValueError('Expected independent hashes for turn.onnx and curb.onnx')
  result = {}
  for name in FILES:
    path = folder / name
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 512 * 1024**2:
      raise ValueError(f'Invalid head file: {name}')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pins[name]:
      raise ValueError(f'Incorrect SHA-256: {name}')
    result[name] = data
  return result


def ort_session(data):
  import onnxruntime as ort
  ort.disable_telemetry_events()
  core = 'CoreMLExecutionProvider'
  if core not in ort.get_available_providers():
    raise RuntimeError('No CoreML provider')
  session = ort.InferenceSession(data, providers=[(core, {'ModelFormat': 'MLProgram', 'MLComputeUnits': 'CPUAndGPU'}),
                                                  'CPUExecutionProvider'])
  if core not in session.get_providers():
    raise RuntimeError('CoreML provider not loaded')
  return session


def contract(nodes):
  fields = {}
  for node in nodes:
    shape = tuple(node.shape)
    if (not shape or any(type(n) is not int or n <= 0 for n in shape) or math.prod(shape) > 8_388_608
        or node.type not in TYPES or node.name in fields):
      raise ValueError(f'Invalid static tensor: {node.name}')
    fields[node.name] = (shape, np.dtype(TYPES[node.type]))
  return fields


class Head:
  def __init__(self, session, name, spec):
    self.session = session
    self.ins = contract(session.get_inputs())
    self.outs = contract(session.get_outputs())
    self.calls = 0
    if name == 'turn':
      sizes = {'stock_outputs': spec.output_nelem, 'view_39': 16384, 'navigation': 47, 'nav_map': 65536,
               'desire': 8, 'traffic_convention': 2, 'action_t': 2}
      if (set(self.ins) != set(sizes) | set(TAPS + HISTORY)
          or any(math.prod(self.ins[k][0]) != n for k, n in sizes.items())
          or any(self.ins[k][0] != tuple(spec.input_shapes[k]) for k in TAPS)
          or set(self.outs) != {'lateral_values', 'steering_candidate', *('next_' + k for k in HISTORY)}
          or any(self.ins[k] != self.outs['next_' + k] for k in HISTORY)
          or math.prod(self.outs['lateral_values'][0]) != 166 or self.outs['steering_candidate'][0] != (1, 1)):
        raise ValueError('Incompatible NOO turn contract')
    elif name == 'curb':
      if ({k: v[0] for k, v in self.ins.items()} != {'plan_row': (1, 1412), 'navigation': (1, 47)}
          or set(self.outs) != {'delta_y'} or self.outs['delta_y'][0] != (1, 33)):
        raise ValueError('Incompatible NOO curb contract')
    else:
      raise ValueError('Unknown head')
    if any(dtype == np.uint8 and k != 'nav_map' for k, (_, dtype) in self.ins.items()) or any(
        dtype == np.uint8 for _, dtype in self.outs.values()):
      raise ValueError('Invalid numeric tensor type')
    self.buffers = {k: np.zeros(shape, dtype) for k, (shape, dtype) in self.ins.items()}

  def host_input(self, key):
    return self.buffers[key]

  def put(self, key, value):
    dest = self.buffers[key]
    with np.errstate(over='raise', invalid='raise'):
      np.copyto(dest, value.reshape(dest.shape), casting='same_kind')

  def run(self, names=None, feed=None):
    if feed is not None:
      if set(feed) != set(self.ins):
        raise ValueError('Missing head inputs')
      for key, value in feed.items():
        self.put(key, value)
    if not all(np.isfinite(v).all() for v in self.buffers.values()):
      raise ValueError('Invalid head input')
    values = self.session.run(list(self.outs), self.buffers)
    out = dict(zip(self.outs, values, strict=True))
    for k, v in out.items():
      if (v.shape, v.dtype) != self.outs[k] or not np.isfinite(v).all():
        raise ValueError(f'Invalid head output: {k}')
    self.calls += 1
    return [out['delta_y']] if feed is not None else out


class MacNOO(Policy):
  """Reuse the pinned Jetson policy math. Take CPU snapshots before graph feedback."""
  def __init__(self, spec, stock, turn, curb):
    self.stock, self.turn, self.curb = stock, turn, curb
    self.px = px.HostPolicy(spec)
    self.history = np.zeros(1, np.float32)
    self.reset()
    self.executor = ThreadPoolExecutor(1, thread_name_prefix='mac-noo')

  def close(self):
    self.executor.shutdown(wait=True)
    self.reset()

  def _stage_turn(self, wire, inputs):
    # Independent offline payload length. The production Mac HELLO stays v4.2.2.
    if wire.shape != (px.PIXELS.stop,) or not np.isfinite(wire).all() or wire[px.SPEED] < 0:
      raise ValueError('Invalid NOO payload')
    pixels, cmd, route = wire[px.PIXELS], wire[px.COMMAND], wire[px.ROUTE]
    for field in (pixels, route):
      if field.min() < 0 or field.max() > 65535 or not np.array_equal(field, np.floor(field)):
        raise ValueError('Invalid NOO integer field')
    if pixels.any() and not route.any():
      raise ValueError('NOO pixels without route')
    for key in ('desire', 'traffic_convention', 'action_t'):
      self.turn.put(key, inputs[key])
    self.turn.put('nav_map', pixels.astype('<u2').view(np.uint8))
    self.turn.put('navigation', cmd)
    if (np.count_nonzero(cmd[:-1]) == 1 and max(cmd[10], cmd[15]) == 1 and
        0 <= cmd[-1] <= 1 and pixels.any() and route.any()):
      return tuple(route), int(np.argmax(cmd[:-1]))
    return None

  def run_stock(self, wire, inputs):
    for key in TAPS:
      if self.turn.host_input(key).shape != inputs[key].shape:
        raise ValueError('Invalid recurrent input')
      self.turn.put(key, inputs[key])
    return super().run_stock(wire, inputs)


def packet(nav, spec, index, route, direction, *, expired=False):
  packed = np.zeros(spec.packed_nelem + px.PIXELS.stop, np.float32)
  fields = np.split(packed[:spec.packed_nelem], np.cumsum(spec.packed_sizes[:-1]))
  scalar = dict(zip(spec.packed_shapes, fields, strict=True))
  scalar['traffic_convention'][:] = (1., 0.)
  scalar['action_t'][:] = (.48, .375)
  wire = packed[spec.packed_nelem:]
  stamp = 1_000_000_000 + index * 50_000_000
  wire[:px.MOTION] = px.motion(2, 8., 0., False, False, index, stamp)
  nav.views['nav_map'].fill(0)
  nav.views['navigation'].fill(0)
  if route:
    nav.views['nav_map'][32:220, 120:130] = 201
    nav.views['navigation'][direction] = 1.
    nav.views['navigation'][-1] = .5
  nav.pack(wire, (route, 0, 0 if expired else time.monotonic_ns() + 1_000_000_000), (index, stamp, 8., 0.))
  compact = b''.join(px.compact_noo(memoryview(packed).cast('B'), spec))
  expanded = np.frombuffer(px.expand_noo(compact, spec), np.float32)
  if not np.array_equal(packed, expanded):
    raise ValueError('NOO wire roundtrip failed')
  return expanded


def wire_check(spec):
  nav = Navigation()
  cases = ((0, 0, False), (0x123456789abcdef0, 10, False), (2, 15, False), (3, 10, True), (0, 0, False))
  for index, (route, direction, expired) in enumerate(cases):
    wire = packet(nav, spec, index, route, direction, expired=expired)[spec.packed_nelem:]
    expected = (route, direction) if route and not expired else None
    if nav.route != expected or bool(wire[px.PIXELS].any()) != bool(expected):
      raise ValueError('Stale or lost navigation data')
  return {'wire_cases': len(cases), 'heads_executed': False, 'usb_tested': False, 'ready_for_driving': False}


def measure(spec, engine, turn, curb):
  inputs = {k: engine.host_input(k) for k in spec.input_shapes}
  queues = make_queues(spec, inputs)
  policy = MacNOO(spec, engine, turn, curb)
  nav = Navigation()
  rng = np.random.default_rng(1221)
  image = rng.integers(0, 256, spec.warped_shape, dtype=np.uint8)
  durations = []
  try:
    for i in range(81):
      if i in (0, 80):
        queues.reset()
        policy.reset()
        nav = Navigation()
      route, cmd = (1, 10) if 40 <= i < 60 else (2, 15) if 60 <= i < 75 else (0, 0)
      start = time.perf_counter()
      packed = packet(nav, spec, i, route, cmd)
      wire = packed[spec.packed_nelem:]
      image[0, 0, :, :] = i
      queues.step_into(image, packed[:spec.packed_nelem], inputs)
      out, prepared = policy.run_stock(wire, inputs)
      queues.feedback(out)
      row = np.asarray(out['outputs'], np.float32).reshape(-1)
      with np.errstate(over='raise', invalid='raise'):
        reply = policy.reply(row, wire, inputs, prepared=prepared)
      nav.predict(reply)
      duration = (time.perf_counter() - start) * 1000
      if i in (0, 80) and reply[px.PREFIX:].any():
        raise ValueError('Stale PX prediction')
      if 40 <= i < 80:
        if reply[px.PREFIX] != 2:
          raise ValueError('Missing PX prediction')
        durations.append(duration)
    if turn.calls != 81 or curb.calls != 20:
      raise ValueError('Incomplete NOO execution')
    return {'heads_executed': True, 'turn_calls': turn.calls, 'curb_calls': curb.calls, 'measured_frames': len(durations),
            'median_ms': float(np.median(durations)), 'max_ms': max(durations), 'late_frames': sum(t >= 50 for t in durations)}
  finally:
    policy.close()
    queues.reset()


def run(model, folder, *, execute=measure):
  spec = pinned_spec()
  data = wire_check(spec)
  if folder is None:
    return data
  if not model:
    raise ValueError('Missing Springbock base graph')
  machine = machine_report()
  if (machine['os'], machine['architecture']) != ('Darwin', 'arm64'):
    raise RuntimeError('CoreML requires native arm64 macOS')
  heads = read_heads(folder)
  verify_model_metadata(model, spec)
  turn, curb = [Head(ort_session(heads[name]), name[:-5], spec) for name in FILES]
  from jetlink.server.backends.ort import OrtBackend
  backend = OrtBackend(device='coreml')
  with tempfile.TemporaryDirectory(prefix='noo-mac-') as tmp:
    artifact = Path(tmp) / 'stock.ortcache'
    backend.build(model, artifact, report=report_progress)
    engine = backend.load(artifact, report=report_progress)
    try:
      check_engine(engine, spec)
      if not engine.providers or any('CoreMLExecutionProvider' not in s for s in engine.providers):
        raise RuntimeError('Stock provider unavailable')
      engine.warm()
      data.update(machine=machine, synthetic=True, base_sha256=spec.sha256, px_sha256=px.WEIGHTS_SHA,
                  head_sha256={n: hashlib.sha256(v).hexdigest() for n, v in heads.items()},
                  **execute(spec, MacEngine(engine, spec), turn, curb))
    finally:
      engine.close()
  return data


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--bundle', type=Path)
  parser.add_argument('--model', type=Path)
  parser.add_argument('--report', type=Path)
  args = parser.parse_args()
  if (args.bundle is None) != (args.model is None):
    parser.error('Supply both --bundle and --model, or neither for the wire test')
  result = json.dumps(run(args.model, args.bundle), indent=2, allow_nan=False)
  if args.report:
    with args.report.open('x') as f:
      f.write(result + '\n')
  print(result)
