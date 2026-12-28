"""Disconnected NOO v8 replay using JetLink v3 framing and the Mac App worker socket.

The live PX and Jetson greetings are intentionally incompatible with this test.
Without both heads the only result is a NOT_READY receipt, never predictions.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np

import mac_noo_v8 as m
import mac_noo_sr108 as sr
from mac_noo_v8 import px
from jetlink import protocol as P
from jetlink.client import JetlinkClient
from jetlink.transport.base import LinkError, StreamTransport, Transport

CAP = 'carrot_mac_noo_v8_replay_v1'
HEADER = struct.Struct('<III')
HELLO, ENGINE, INFER, STATE = P.Msg.HELLO_REQ, P.Msg.ENGINE_REQ, P.Msg.INFER_REQ, P.Msg.STATE_REQ
LIMITS = {HELLO: 65536, ENGINE: 65536, INFER: 4 << 20, STATE: 0}
WARMUP_FRAMES = 41


def exact(sock, size):
  buf = bytearray(size)
  view = memoryview(buf)
  while view:
    n = sock.recv_into(view)
    if not n:
      raise EOFError('Replay peer disconnected')
    view = view[n:]
  return buf


def encode(data):
  return json.dumps(data, allow_nan=False, separators=(',', ':')).encode()


def offer():
  return {'client': {CAP: px.WEIGHTS_SHA, px.NOO_CAPABILITY: px.SPEC_SHA}}


def identity(spec):
  return dict(sha256=spec.sha256, nbytes=spec.nbytes, frame_skip=spec.frame_skip)


def digest(image, packed):
  check = hashlib.sha256(image)
  check.update(packed)
  return check.digest()


def decode_frame(spec, data):
  offset = P.INFER_REQ_SIZE + spec.warped_nbytes
  if len(data) < offset:
    raise LinkError('Missing image')
  frame, flags = P.unpack_infer_req(data)
  if flags & ~int(P.Flag.RESET_QUEUES):
    raise LinkError('Unknown frame flags')
  image = np.frombuffer(data, np.uint8, spec.warped_nbytes, P.INFER_REQ_SIZE).reshape(spec.warped_shape)
  packed = np.frombuffer(px.expand_noo(memoryview(data)[offset:], spec), '<f4')
  wire = packed[spec.packed_nelem:]
  route = wire[px.ROUTE]
  if (not np.isfinite(packed).all() or wire[px.SPEED] < 0 or (route < 0).any() or (route > 65535).any()
      or not np.array_equal(route, np.floor(route)) or (not route.any() and wire[px.COMMAND].any())):
    raise LinkError('Invalid navigation or stale command')
  if wire[:px.MOTION].any():
    if (wire[4] != frame >> 16 or wire[5] != frame & 65535 or wire[0] not in (0, 1, 2)
        or wire[1] < 0 or wire[3] not in range(16)):
      raise LinkError('Invalid motion or mismatched frame')
    px.sensors(wire[:px.MOTION])
  return frame, bool(flags), image, packed


class LocalSession:
  def __init__(self, spec, engine=None, turn=None, curb=None):
    px.validate(spec)
    self.spec = spec
    self.policy = None
    if engine is not None:
      if turn is None or curb is None:
        raise ValueError('Both heads required')
      self.inputs = {k: engine.host_input(k) for k in spec.input_shapes}
      self.queues = m.make_queues(spec, self.inputs)
      self.policy = m.MacNOO(spec, engine, turn, curb)
    self.total = self.last_seq = 0
    self.warm_counts = (0, 0, 0)
    self.reset()

  def reset(self):
    self.greeted = self.selected = False
    self.previous = None
    if self.policy:
      self.queues.reset()
      self.policy.reset()

  def close(self):
    self.reset()
    if self.policy:
      self.policy.close()

  def warm_worker(self):
    """Prepare the local worker before PX42, then discard every synthetic prediction."""
    if self.total or self.last_seq or self.greeted:
      raise LinkError('Preflight must precede HELLO')
    if self.policy is None:
      return
    spec, nav = self.spec, m.Navigation()
    image = np.zeros(spec.warped_shape, np.uint8)
    try:
      for i in range(WARMUP_FRAMES):
        packed = m.packet(nav, spec, i, 1 if i >= 35 else 0, 10 if i >= 35 else 0)
        header = P.pack_infer_req(i, int(P.Flag.RESET_QUEUES) if i == 0 else 0)
        response = self.infer(b''.join((header, image, *px.compact_noo(memoryview(packed).cast('B'), spec))))
        row = np.frombuffer(response, '<f4', offset=P.INFER_RESP_SIZE)
        if i == WARMUP_FRAMES - 1 and row[px.PREFIX] != 2:
          raise LinkError('No forecast during preflight')
      self.warm_counts = self.total, self.policy.turn.calls, self.policy.curb.calls
      if self.warm_counts != (WARMUP_FRAMES, WARMUP_FRAMES, WARMUP_FRAMES - 35):
        raise LinkError('Incomplete worker preflight')
    finally:
      self.reset()

  def handle(self, kind, seq, payload):
    try:
      if kind not in LIMITS or len(payload) > LIMITS[kind] or seq <= self.last_seq:
        raise LinkError('Invalid replay RPC or sequence')
      self.last_seq = seq
      if kind == HELLO:
        self.reset()
        if json.loads(payload) != offer():
          raise LinkError('Expected the isolated NOO v8 replay profile')
        self.greeted = True
        return encode({'protocol': 3, CAP: {'protocol': 2, 'replay_only': True, **offer()['client']}})
      if not self.greeted:
        raise LinkError('Missing greeting')
      if kind == ENGINE:
        if json.loads(payload) != identity(self.spec):
          raise LinkError('Model mismatch')
        self.reset()
        self.greeted = self.selected = True
        return encode({'mode': 'heads' if self.policy else 'wire', **identity(self.spec)})
      if not self.selected:
        raise LinkError('Engine request required')
      if kind == STATE:
        frames, turn, curb = self.warm_counts
        return encode(dict(frames=self.total - frames, turn=self.policy.turn.calls - turn if self.policy else 0,
                           curb=self.policy.curb.calls - curb if self.policy else 0, ready_for_driving=False))
      return self.infer(payload)
    except Exception:
      self.reset()
      raise

  def infer(self, payload):
    start = time.perf_counter_ns()
    frame, reset, image, packed = decode_frame(self.spec, payload)
    if not reset and (self.previous is None or frame != (self.previous + 1) % (1 << 32)):
      raise LinkError('Frame discontinuity requires a reset')
    self.previous = frame
    self.total += 1
    if not self.policy:
      return P.pack_infer_resp(frame, P.Status.NOT_READY, 0, 0, 0) + digest(image, packed)
    if reset:
      self.queues.reset()
      self.policy.reset()
    n = self.spec.packed_nelem
    self.queues.step_into(image, packed[:n], self.inputs)
    queued = (time.perf_counter_ns() - start) // 1000
    with np.errstate(over='raise', invalid='raise'):
      outputs, prepared = self.policy.run_stock(packed[n:], self.inputs)
      row = np.asarray(outputs['outputs'], np.float32).reshape(-1)
      if row.size != self.spec.output_nelem or not np.isfinite(row).all():
        raise ValueError('Invalid stock prediction')
      self.queues.feedback(outputs)
      reply = self.policy.reply(row, packed[n:], self.inputs, prepared=prepared)
      if reply.shape != (px.REPLY,) or not np.isfinite(reply).all():
        raise ValueError('Invalid NOO prediction')
    elapsed = (time.perf_counter_ns() - start) // 1000
    return P.pack_infer_resp(frame, P.Status.OK, 0, queued, elapsed) + reply.astype('<f4', copy=False).tobytes()


def serve(sock, session, *, preflight=False):
  try:
    if sock.family != socket.AF_UNIX or sock.type != socket.SOCK_STREAM:
      raise LinkError('Local stream required')
    sock.settimeout(60.)
    if preflight:
      session.warm_worker()
    sock.sendall(b'PX42')  # Process readiness only. NOO has its own HELLO.
    while True:
      kind, seq, size = HEADER.unpack(exact(sock, HEADER.size))
      if kind not in LIMITS or size > LIMITS[kind]:
        raise LinkError('Invalid App request')
      data = session.handle(kind, seq, exact(sock, size))
      sock.sendall(HEADER.pack(kind + 1, seq, len(data)) + data)
  except EOFError:
    pass
  finally:
    session.close()


class Wire(StreamTransport):
  """In-memory fragmented v3 stream, including the gadget's burst padding."""
  def __init__(self, align=0):
    super().__init__(protocol_version=3)
    self.tx_align = self.rx_align = align
    self.data = bytearray()

  def _write(self, bufs):
    data = b''.join(bufs)
    self.data.extend(data)
    return len(data)

  def _read_into(self, dest, timeout):
    n = min(len(dest), len(self.data), 32768)
    dest[:n] = self.data[:n]
    del self.data[:n]
    return n

  def close(self):
    self.data.clear()


class AppLink(Transport):
  protocol_version = 3

  def __init__(self, sock):
    self.sock = sock
    self.up, self.down = Wire(P.GADGET_TX_ALIGN), Wire()
    self.expected = None

  def send(self, msg_type, seq, parts=(), flags=0, timeout=None):
    if self.expected or msg_type not in LIMITS or flags:
      raise LinkError('Unexpected App request')
    self.up.send(msg_type, seq, parts)
    msg = self.up.recv(timeout=2.)
    if (msg.msg_type, msg.seq) != (msg_type, seq) or len(msg.payload) > LIMITS[msg_type]:
      raise LinkError('Invalid JetLink frame')
    self.expected = msg_type + 1, seq
    self.sock.sendall(HEADER.pack(msg_type, seq, len(msg.payload)))
    if msg.payload:
      self.sock.sendall(msg.payload)

  def recv(self, timeout=None):
    self.sock.settimeout(timeout or 10.)
    kind, seq, size = HEADER.unpack(exact(self.sock, HEADER.size))
    if (kind, seq) != self.expected or size > 524288:
      raise LinkError('Unexpected worker response')
    self.expected = None
    self.down.send(kind, seq, (exact(self.sock, size),))
    return self.down.recv(timeout=timeout)

  def close(self):
    self.sock.close()


def replay(sock, spec, *, models=False, sr108=None):
  if models and sr108 is not None:
    raise ValueError('SR108 has no matching camera stream')
  samples = sr.events(sr108) if sr108 is not None else None
  client = JetlinkClient(AppLink(sock), deadline=15., name='noo-offline')
  client.spec = spec
  nav = m.Navigation()
  image = np.random.default_rng(1221).integers(0, 256, spec.warped_shape, np.uint8)
  times = []

  def rpc(kind, data=b''):
    seq = client._next_seq()
    client.t.send(kind, seq, (data,))
    return json.loads(bytes(client._expect(kind + 1, seq, 620. if kind == HELLO else 15.).payload))

  frames = len(samples) if samples else 81 if models else 9
  routes = eligible = greetings = 0
  for i in range(frames):
    reset = (i == 0 or samples[i][1] != samples[i-1][1]) if samples else i in (0, frames - 1)
    if reset:
      greetings += 1
      hello = rpc(HELLO, encode(offer()))
      if hello != {'protocol': 3, CAP: {'protocol': 2, 'replay_only': True, **offer()['client']}}:
        raise LinkError('Replay profile not acknowledged')
      if rpc(ENGINE, encode(identity(spec))) != {'mode': 'heads' if models else 'wire', **identity(spec)}:
        raise LinkError('Wrong inference mode')
      nav = m.Navigation()
    if samples:
      packed = sr.packet(nav, spec, i, samples[i], sr108)
    else:
      if models:
        route, cmd = (1, 10) if 40 <= i < 60 else (2, 15) if 60 <= i < 76 else (0, 0)
        expired = i == 75
      else:
        route, cmd = [(0, 0), (1, 10), (1, 10), (3, 15), (3, 15), (0, 0), (4, 10), (5, 15), (0, 0)][i]
        expired = i == 4
      packed = m.packet(nav, spec, i, route, cmd, expired=expired)
      if nav.route != ((route, cmd) if route and not expired else None):
        raise ValueError('Unexpected route freshness')
    wire = packed[spec.packed_nelem:]
    if not wire[px.ROUTE].any():
      # Navigation.pack may retain a direction in the no-map case.
      wire[px.COMMAND] = 0
    routes += int(wire[px.ROUTE].any())
    eligible += int(nav.route is not None)
    image[0, 0] = i & 255
    now = time.perf_counter()
    seq = client._next_seq()
    flags = int(P.Flag.RESET_QUEUES) if reset else 0
    parts = (P.pack_infer_req(i, flags), image, *px.compact_noo(memoryview(packed).cast('B'), spec))
    client.t.send(INFER, seq, parts)
    if models:
      client._infer_frame_id, client._infer_started, client._infer_flags = i, time.monotonic(), flags
      reply = client.infer_end(seq)
      nav.predict(reply)
      if reset and reply[px.PREFIX:].any():
        raise ValueError('Stale prediction after reconnect')
      if 40 <= i < 80:
        if reply[px.PREFIX] != 2:
          raise ValueError('Missing Parallax prediction')
        times.append((time.perf_counter() - now) * 1000)
    else:
      receipt = client._expect(P.Msg.INFER_RESP, seq, 10.)
      if bytes(receipt.payload) != P.pack_infer_resp(i, P.Status.NOT_READY, 0, 0, 0) + digest(image, packed):
        raise LinkError('Wire-only receipt mismatch')
  state = rpc(STATE)
  if state != dict(frames=frames, turn=81 if models else 0, curb=20 if models else 0, ready_for_driving=False):
    raise LinkError('Incomplete replay')
  report = dict(frames=frames, map_frames=routes, no_map_frames=frames-routes, outer_protocol=3, inner_protocol=2,
                heads_executed=models, turn_calls=state['turn'], curb_calls=state['curb'], usb_tested=False,
                replay_only=True, ready_for_driving=False, reconnect_checked=greetings > 1, measured_frames=len(times),
                navigation_source='sr108' if samples else 'synthetic', eligible_turn_frames=eligible, synthetic_camera=True)
  if times:
    report.update(median_ms=float(np.median(times)), p95_ms=float(np.percentile(times, 95)),
                  max_ms=max(times), late_frames=sum(t >= 50. for t in times))
  return report


def loopback(spec, *graphs, sr108=None):
  with ThreadPoolExecutor(1) as pool, local_pair() as pair:
    client, server = pair
    def task():
      with server:
        serve(server, LocalSession(spec, *graphs))
    worker = pool.submit(task)
    try:
      if exact(client, 4) != b'PX42':
        raise LinkError('Worker unavailable')
      return replay(client, spec, models=bool(graphs), sr108=sr108)
    finally:
      client.close()
      worker.result(timeout=15)


@contextmanager
def local_pair():
  a, b = socket.socketpair()
  with a, b:
    a.settimeout(15.)
    b.settimeout(15.)
    yield a, b


def external(relay, model, folder, sr108=None):
  args = [sys.executable, str(Path(__file__).resolve()), '--worker']
  if folder:
    m.read_heads(folder)
    args += ['--bundle', str(folder.resolve()), '--model', str(model.resolve())]
  with tempfile.TemporaryDirectory() as tmp, local_pair() as (sock, child):
    launcher = Path(tmp) / 'noo-worker.command'
    launcher.write_text('#!/bin/bash\nset -eu\n[[ "$1" == --app-worker ]]\nexec ' + shlex.join(args) + '\n')
    launcher.chmod(0o700)
    child.setblocking(True)  # FileHandle reads on the Swift side are blocking.
    process = subprocess.Popen([relay, launcher], stdin=child)
    child.close()
    try:
      result = replay(sock, m.pinned_spec(), models=folder is not None, sr108=sr108)
      result['worker_warmup_frames'] = WARMUP_FRAMES if folder else 0
      sock.sendall(HEADER.pack(0, 0, 0))
      if process.wait(timeout=10):
        raise LinkError('Relay did not exit cleanly')
      return result
    finally:
      if process.poll() is None:
        process.kill()
        process.wait()


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  group = parser.add_mutually_exclusive_group()
  group.add_argument('--worker', action='store_true')
  group.add_argument('--relay', type=Path)
  parser.add_argument('--model', type=Path)
  parser.add_argument('--bundle', type=Path)
  parser.add_argument('--sr108', type=Path, help='Use paired SR108 maps and commands for receipt checks only')
  parser.add_argument('--report', type=Path)
  args = parser.parse_args()
  if args.sr108 and (args.bundle or args.worker):
    parser.error('SR108 is for wire checks only')
  if (args.model is None) != (args.bundle is None):
    parser.error('Expected both model and bundle')
  if args.worker:
    with socket.socket(fileno=0) as sock:
      def work(spec, *graphs):
        serve(sock, LocalSession(spec, *graphs), preflight=True)
        return {}
      if args.bundle:
        m.run(args.model, args.bundle, execute=work)
      else:
        work(m.pinned_spec())
    return
  if args.relay:
    result = external(args.relay, args.model, args.bundle, sr108=args.sr108)
  elif args.bundle:
    result = m.run(args.model, args.bundle, execute=loopback)
  else:
    result = loopback(m.pinned_spec(), sr108=args.sr108)
  result.update(swift_relay=bool(args.relay), synthetic_inputs=True, stock_sha256=px.MODEL_SHA,
                px_sha256=px.WEIGHTS_SHA, machine=m.machine_report())
  if args.bundle:
    result['head_sha256'] = {k: hashlib.sha256(v).hexdigest() for k, v in m.read_heads(args.bundle).items()}
  text = json.dumps(result, allow_nan=False, indent=2)
  if args.report:
    with args.report.open('x') as f:
      f.write(text + '\n')
  print(text)


if __name__ == '__main__':
  main()
