"""Apple Silicon PX 4.4.6 host. Default to a self-contained, disconnected benchmark."""
import argparse
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from parallax_mac_preflight import pinned_spec, verify_model_metadata
from parallax_mac_coreml import check_engine, report_progress
from parallax_mac_acceptance import machine_report
from jetlink import parallax_wire as px, protocol as P
from jetlink.client import JetlinkClient
from jetlink.server.cache import EngineCache
from jetlink.server.session import EngineHost, Session
from jetlink.transport.base import LinkError, LinkTimeout, Message, Transport
from openpilot.common.jetlink_peer import is_mac_peer, standard_px_only

MAC_CAP = 'carrot_mac_px_v1'
BUDGET_MS = 50.
ALLOWED = frozenset((P.Msg.HELLO_REQ, P.Msg.STATE_REQ, P.Msg.PING, P.Msg.ENGINE_REQ, P.Msg.INFER_REQ))


class MacEngine:
  """ORT transports outputs as float32. Recover graph state only when lossless."""
  def __init__(self, engine, spec):
    self.engine = engine
    self.prepare_px_overlap = callable(getattr(engine, "run_overlapped", None))
    self.targets = {out: engine.host_input(name).dtype for name, out in spec.state_pairs.items()}

  def __getattr__(self, name):
    return getattr(self.engine, name)

  def run(self):
    return self._feedback(self.engine.run())

  def run_px(self, prepare):
    outputs, prepared = self.engine.run_overlapped(prepare)
    return self._feedback(outputs), prepared

  def _feedback(self, outputs):
    result = outputs.copy()
    for name, target in self.targets.items():
      src = result[name]
      if src.dtype == target:
        continue  # StatefulQueues validates shape and finiteness before copying.
      if src.dtype != np.float32 or target not in (np.float16, np.uint8):
        raise ValueError(f'Unexpected state dtype for {name}')
      with np.errstate(invalid='raise', over='raise'):
        value = src.astype(target)
      if not np.array_equal(value, src):
        raise ValueError(f'Lossy state feedback for {name}')
      result[name] = value
    return result


class MacSession(Session):
  """One preloaded model. Never accept host configuration, upload, or power commands."""
  def __init__(self, transport, host, *, offline=False):
    super().__init__(transport, host)
    self.offline = offline
    self.last_infer = None

  def handle(self, msg):
    if msg.msg_type not in ALLOWED:
      raise LinkError('Unsupported Mac PX request')
    if msg.msg_type == P.Msg.HELLO_REQ:
      self.clear_history()
      self._parallax_negotiated = False
      try:
        client = json.loads(bytes(msg.payload))['client']
      except (KeyError, TypeError, ValueError, RecursionError) as e:
        raise LinkError('Malformed Mac PX greeting') from e
      if not standard_px_only(client, px, request=True):
        raise LinkError('Expected only the standard V4.4.6 PX contract')
    elif not self._parallax_negotiated:
      raise LinkError('Missing Parallax handshake')
    elif msg.msg_type == P.Msg.INFER_REQ:
      if self.request is None:
        raise LinkError('Mac PX engine not selected')
      now = time.monotonic()
      if not self.offline and self.last_infer is not None and now - self.last_infer >= .15:
        # An idle USB link can still answer state requests. Discard both histories
        # before the next camera frame even if its reset flag was lost.
        self._policy = None  # Session._infer resets queues and policy on change.
      self.last_infer = now
    return super().handle(msg)

  def clear_history(self):
    self.host.loaded.queues.reset()
    self.host.loaded.policy.reset()
    self._policy = None
    self.request = None
    self.last_infer = None

  def close(self):
    self.clear_history()
    super().close()

  def on_hello(self, msg):
    if px.V8 or self.t.protocol_version != 2 or not self._parallax_negotiated:
      raise LinkError('Standard Parallax V4.4.6 and JetLink v2 required')
    super().on_hello(msg)

  def _send_json(self, msg_type, seq, obj, flags=0):
    if msg_type == P.Msg.HELLO_RESP:
      obj = {**obj, 'carrot_host': 'mac', MAC_CAP: px.WEIGHTS_SHA}
    super()._send_json(msg_type, seq, obj, flags)

  def on_engine_req(self, msg):
    d = json.loads(bytes(msg.payload))
    spec = self.host.loaded.spec
    if (d.get('sha256'), d.get('nbytes'), d.get('frame_skip')) != (spec.sha256, spec.nbytes, spec.frame_skip):
      raise LinkError('Mac PX model identity mismatch')
    self.clear_history()
    self.request = SimpleNamespace(sha256=spec.sha256, frame_skip=spec.frame_skip)
    self._respond_engine(msg.seq)

  def _send(self, msg_type, seq, parts=(), flags=0):
    if msg_type == P.Msg.INFER_RESP:
      _, status, _, _, total_us = P.unpack_infer_resp(parts[0])
      if not self.offline and total_us >= BUDGET_MS * 1000:
        self.clear_history()
        raise LinkError('Mac PX computation exceeded frame budget')
      if (status != P.Status.OK or len(parts) < 2 or parts[1].size != px.REPLY
          or not np.all(np.isfinite(parts[1]))):
        self.clear_history()
        raise LinkError('Invalid PX frame')
    super()._send(msg_type, seq, parts, flags)


class MemoryLink(Transport):
  """Real client and server with message boundaries, with no device or network."""
  protocol_version = 2

  def __init__(self, host):
    self.reply = None
    self.session = MacSession(SimpleNamespace(protocol_version=2, send=self.capture), host, offline=True)

  def capture(self, kind, seq, parts, flags):
    self.reply = Message(kind, seq, flags, memoryview(b''.join(parts)))

  def send(self, msg_type, seq, parts=(), flags=0, timeout=None):
    self.reply = None
    self.session.handle(Message(msg_type, seq, flags, memoryview(b''.join(parts))))

  def recv(self, timeout=None):
    if self.reply is None:
      raise LinkTimeout('Missing in-memory response')
    reply, self.reply = self.reply, None
    return reply

  def close(self):
    self.session.close()


def benchmark(host, *, paced=True, rows=None):
  """Exercise a full frame including the V4 policy after history fill and after reset."""
  spec = host.loaded.spec
  link = MemoryLink(host)
  client = JetlinkClient(link, deadline=10)
  try:
    peer = client.hello()
    if (peer.get('protocol') != 2 or peer.get('backend') != 'ort' or peer.get('carrot_host') != 'mac'
        or peer.get(MAC_CAP) != px.WEIGHTS_SHA or not standard_px_only(peer, px)):
      raise ValueError('Unrecognized Mac backend')
    px.validate(client.ensure_engine(spec.sha256, spec.nbytes, frame_skip=spec.frame_skip))
    rng = np.random.default_rng(1221)
    image = rng.integers(0, 256, spec.warped_shape, np.uint8)
    packed = np.zeros(spec.wire_packed_nelem, np.float32)
    start = 0
    for name, length in zip(spec.packed_shapes, spec.packed_sizes, strict=True):
      if name == 'traffic_convention':
        packed[start] = 1.
      start += length
    durations = []
    graph_ms = []
    counts = {1: 0, 2: 0}
    for i in range(81):
      image[0, 0, :, :] = i
      # History only while disengaged, then exercise both C4 wire modes.
      # Automatic sections use the same two modes, selected on the C4.
      mode = 0 if i < 39 or i == 79 else 1 if i < 59 else 2
      sample = px.motion(mode, 15., 0., False, False, i, 10_000_000_000 + i * 50_000_000)
      px.add_sensors(sample, rng.integers(0, 256, (2, 80, 80), np.uint8), None)
      packed[spec.packed_nelem:] = sample
      before = time.monotonic_ns()
      row = client.infer(image, packed, i, reset=i in (0, 80), want_state=i % 20 == 0)
      ms = (time.monotonic_ns() - before) / 1e6
      if row.shape != (px.REPLY,) or not np.isfinite(row).all():
        raise ValueError('Invalid projected frame')
      if rows is not None:
        rows.append(row.copy())
      if i in (0, 80) and row[px.PREFIX:].any():
        raise ValueError('Stale prediction after reset')
      if not mode and row[px.PREFIX:].any():
        raise ValueError('Unexpected prediction while disengaged')
      if 39 <= i < 79:
        if row[px.PREFIX] != mode or (mode == 1 and row[px.PREFIX + 2] != 0.):
          raise ValueError(f'Invalid mode {mode} prediction after warmup')
        counts[mode] += 1
        durations.append(ms)
        graph_ms.append(client.last_timings[0] / 1000.)
      if paced:
        time.sleep(max(0., (BUDGET_MS - ms) / 1000))
    return {'measured_frames': len(durations), 'median_ms': float(np.median(durations)),
            'graph_median_ms': float(np.median(graph_ms)), 'p95_ms': float(np.percentile(durations, 95)),
            'policy_overlap': host.loaded.engine.prepare_px_overlap,
            'max_ms': max(durations), 'late_frames': sum(ms >= BUDGET_MS for ms in durations),
            'mode1_frames': counts[1], 'mode2_frames': counts[2], 'disengage_verified': True,
            'reset_verified': True, 'usb_latency_tested': False, 'ready_for_driving': False}
  finally:
    link.close()


def calibrate(host):
  """Compare equal inputs before starting a session. Never change strategy on a live stream."""
  engine = host.loaded.engine
  if not engine.prepare_px_overlap:
    return benchmark(host)
  serial_rows, overlap_rows = [], []
  engine.prepare_px_overlap = False
  serial = benchmark(host, rows=serial_rows)
  engine.prepare_px_overlap = True
  parallel = benchmark(host, rows=overlap_rows)
  equal = len(serial_rows) == len(overlap_rows) == 81 and np.array_equal(serial_rows, overlap_rows)
  engine.prepare_px_overlap = bool(equal and parallel['late_frames'] <= serial['late_frames']
                                   and parallel['p95_ms'] < serial['p95_ms']
                                   and parallel['median_ms'] < serial['median_ms'])
  chosen = parallel if engine.prepare_px_overlap else serial
  return {**chosen, 'outputs_equal': equal, 'serial': serial, 'overlapped': parallel}


def require_bench(host, metrics, machine):
  if (not machine['physical_mac_confirmed'] or metrics['late_frames'] or
      metrics['measured_frames'] != 40 or not metrics['reset_verified'] or
      not metrics.get('disengage_verified') or (metrics.get('mode1_frames'), metrics.get('mode2_frames')) != (20, 20)):
    raise RuntimeError('USB bench unavailable: physical Mac and all 40 local frames below 50 ms required')
  if not is_mac_peer({**host.backend.describe(), 'protocol': 2, 'carrot_host': 'mac'}):
    raise RuntimeError('Unrecognized Mac hardware for USB')


def serve_bench(host, metrics, machine):
  require_bench(host, metrics, machine)
  from jetlink.transport.usbbulk import UsbBulkTransport
  print('Waiting up to 60 seconds for an isolated C4 bench.', flush=True)
  until = time.monotonic() + 60
  while not UsbBulkTransport.present():
    if time.monotonic() >= until:
      raise LinkError('No USB bench found')
    time.sleep(.5)
  transport = UsbBulkTransport.open()
  try:
    transport.protocol_version = 2
    session = MacSession(transport, host)
    try:
      print('USB bench connected. Press Ctrl-C to stop.', flush=True)
      while True:
        try:
          msg = transport.recv(timeout=1.)
        except LinkTimeout:
          continue
        session.handle(msg)
    finally:
      session.close()
  finally:
    transport.close()


def run(model, report, usb, *, app_serve=None):
  if app_serve is not None and usb:
    raise ValueError("Only one USB owner allowed")
  machine = machine_report()
  if (machine['os'], machine['architecture']) != ('Darwin', 'arm64') or px.V8:
    raise RuntimeError('Standard Parallax requires an arm64 macOS host')
  spec = pinned_spec()
  verify_model_metadata(model, spec)
  from jetlink.server.backends.ort import OrtBackend
  backend = OrtBackend(device='coreml')
  with tempfile.TemporaryDirectory(prefix='mac-px-') as tmp:
    host = EngineHost(EngineCache(tmp, backend))
    try:
      artifact = Path(tmp) / 'px.ortcache'
      backend.build(model, artifact, report=report_progress)
      engine = backend.load(artifact, report=report_progress)
      try:
        if not engine.providers or any('CoreMLExecutionProvider' not in s for s in engine.providers):
          raise RuntimeError('CoreML unavailable')
        check_engine(engine, spec)
        host.loaded = host._warm(MacEngine(engine, spec), spec)
      except BaseException:
        engine.close()
        raise
      metrics = calibrate(host)
      data = json.dumps({'model': spec.sha256, 'weights': px.WEIGHTS_SHA, 'profile': px.STANDARD_CAPABILITY, 'machine': machine,
                         'providers': engine.providers, 'synthetic': True, 'bench_only': True, **metrics}, indent=2, allow_nan=False)
      print(data, flush=True)
      with report.open('x') as output:
        output.write(data + '\n')
      if app_serve is not None:
        require_bench(host, metrics, machine)
        app_serve(host)
      elif usb:
        serve_bench(host, metrics, machine)
    finally:
      host.close()


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--model', type=Path, required=True)
  parser.add_argument('--report', type=Path, required=True)
  parser.add_argument('--usb-bench', action='store_true', help='Isolated bench only. No vehicle.')
  opts = parser.parse_args()
  run(opts.model, opts.report, opts.usb_bench)
