"""Isolated tests using the real v2 session, inference queues and V4 head."""
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

import mac_px_host as h
from openpilot.selfdrive.modeld.jetlink import mac


class SyntheticEngine:
  last_gpu_us = 0

  def __init__(self, spec):
    self.inputs = {n: np.zeros(shape, np.float16) for n, shape in spec.input_shapes.items()}
    self.outputs = {n: np.zeros(shape, np.float16) for n, shape in spec.output_shapes.items()}

  def host_input(self, name):
    return self.inputs[name]

  def warm(self):
    return 'synthetic'

  def run(self):
    return self.outputs

  def close(self):
    pass


@pytest.fixture
def host(tmp_path, monkeypatch):
  spec = h.pinned_spec()
  monkeypatch.setattr(mac, 'JETSON_SPEC', spec)
  backend = NS(describe=lambda: dict(device='coreml-Apple_M4', backend='ort', runtime_version='fixture'))
  server = h.EngineHost(h.EngineCache(tmp_path, backend))
  try:
    server.loaded = server._warm(h.MacEngine(SyntheticEngine(spec), spec), spec)
    yield server
  finally:
    server.close()


def connect(host):
  link = h.MemoryLink(host)
  client = h.JetlinkClient(link)
  return client, client.hello()


def prepare(client, peer, parked=True, mode='usb'):
  return mac.prepare(client, peer, lambda: parked, lambda: True, lambda *_: None, mode=mode)


def test_80_frames_and_recurrent_reset(host):
  result = h.benchmark(host, paced=False)
  assert result['measured_frames'] == 40 and result['reset_verified']
  assert not result['ready_for_driving']
  assert host.loaded.policy.runner.context.last_frame_id is None


def test_mac_handshake_and_reconnect(host):
  client, peer = connect(host)
  spec = prepare(client, peer)
  assert spec.to_dict() == host.loaded.spec.to_dict()
  packed = np.zeros(spec.wire_packed_nelem, np.float32)
  packed[8] = 1.
  packed[spec.packed_nelem:] = h.px.motion(2, 10., 0., False, False, 1, 10_000_000_000)
  row = client.infer(np.zeros(spec.warped_shape, np.uint8), packed, 1, reset=True)
  assert row.shape == (2214,) and not row[h.px.PREFIX:].any()
  assert host.loaded.policy.runner.context.last_frame_id == 1
  client.hello()
  assert host.loaded.policy.runner.context.last_frame_id is None
  assert client.t.session.request is None


@pytest.mark.parametrize('change', [
  {'carrot_host': 'jetson'}, {'protocol': 3}, {'loaded': 'bad'}, {'stateful_v2': False},
  {'carrot_mac_px_v1': 'old'}, {h.px.CAPABILITY: 'wrong'}, {h.px.NOO_CAPABILITY: h.px.SPEC_SHA},
  {'device': 'cpu-Apple_M4'}, {'backend': 'trt'}])
def test_mismatch(host, change):
  client, peer = connect(host)
  with pytest.raises(ValueError):
    prepare(client, {**peer, **change})
  assert client.spec is None


def test_no_live_setup(host):
  client, peer = connect(host)
  with pytest.raises(mac.PreparationDeferred):
    prepare(client, peer, parked=False)
  with pytest.raises(ValueError):
    prepare(client, peer, mode='wifi')
  assert client.spec is None


@pytest.mark.parametrize('kind', [h.P.Msg.UPLOAD_CHUNK, h.P.Msg.UPLOAD_DONE, h.P.Msg.SHUTDOWN_REQ])
def test_no_remote_writes(host, kind):
  client, peer = connect(host)
  with pytest.raises(h.LinkError):
    client.t.send(kind, 2)


def test_wrong_engine_and_malformed_frame(host):
  client, peer = connect(host)
  with pytest.raises(h.LinkError):
    client.ensure_engine('a'*64, 30, frame_skip=4)
  prepare(client, peer)
  with pytest.raises(h.LinkError):
    client.t.send(h.P.Msg.INFER_REQ, 100, (b'x',))
  assert client.t.session.request is None


def test_nan_and_loss(host):
  client, peer = connect(host)
  spec = prepare(client, peer)
  host.loaded.engine.outputs['outputs'][0, 0] = np.nan
  with pytest.raises(h.LinkError):
    client.infer(np.zeros(spec.warped_shape, np.uint8), np.zeros(spec.wire_packed_nelem, np.float32), 1)
  client.t.close()
  assert host.loaded.policy.runner.context.last_frame_id is None


@pytest.mark.parametrize('real,late', [(False, 0), (True, 1)])
def test_usb_gate(real, late):
  with pytest.raises(RuntimeError):
    h.serve_bench(None, dict(measured_frames=40, late_frames=late, reset_verified=True),
                  dict(physical_mac_confirmed=real))


def test_unknown_hello(host):
  link = h.MemoryLink(host)
  with pytest.raises(h.LinkError):
    link.send(h.P.Msg.HELLO_REQ, 1, (json.dumps({'client': {}}).encode(),))


@pytest.mark.parametrize('dtype, value, valid', [
  (np.float16, .5, True), (np.uint8, 255., True), (np.uint8, .5, False), (np.uint8, 256., False),
  (np.float16, np.nan, False), (np.float16, .33333, False), (np.float16, 1e8, False), (np.int64, 1., False)])
def test_ort_feedback(dtype, value, valid):
  original = {'next': np.array([value], np.float32)}
  engine = NS(host_input=lambda name: np.zeros(1, dtype), run=lambda: original)
  wrapper = h.MacEngine(engine, NS(state_pairs={'prev': 'next'}))
  if valid:
    out = wrapper.run()
    assert out['next'].dtype == dtype and out['next'][0] == value
    assert original['next'].dtype == np.float32
  else:
    with pytest.raises((ValueError, FloatingPointError)):
      wrapper.run()


def test_usb_late_frame_dropped(host):
  sent = []
  session = h.MacSession(NS(protocol_version=2, send=lambda *args: sent.append(args)), host)
  with pytest.raises(h.LinkError, match='budget'):
    session._send(h.P.Msg.INFER_RESP, 9, (h.P.pack_infer_resp(1, h.P.Status.OK, 1, 1, 50000),
                                          np.zeros(h.px.REPLY, np.float32)))
  assert not sent and session.request is None


def test_daemon_warmup(host):
  client, peer = connect(host)
  spec = prepare(client, peer)
  for i in range(10):
    row = client.infer(np.zeros(spec.warped_shape, np.uint8), np.zeros(spec.wire_packed_nelem, np.float32), i, reset=True)
    assert not row[h.px.PREFIX:].any()


def test_fragmented_bulk_roundtrip(host, monkeypatch):
  """Use the real USB host transport with fragmented reads over a local socket pair."""
  import socket
  import sys
  from concurrent.futures import ThreadPoolExecutor
  from jetlink.transport.tcp import TcpTransport
  from jetlink.transport.usbbulk import UsbBulkTransport

  a, b = socket.socketpair()
  b.settimeout(4.)
  monkeypatch.setitem(sys.modules, 'usb1', NS(USBErrorTimeout=TimeoutError, USBError=OSError))

  def write(ep, data, timeout):
    return b.send(data[:128])

  handle = NS(bulkRead=lambda ep, n, timeout: b.recv(min(8192, n)), bulkWrite=write, close=b.close)
  transport = UsbBulkTransport(handle)
  transport._zero_copy_reads = False
  dev = TcpTransport(a)
  dev.tx_align = h.P.GADGET_TX_ALIGN
  dev.protocol_version = transport.protocol_version = 2
  client = h.JetlinkClient(dev, deadline=4.)
  session = h.MacSession(transport, host, offline=True)

  def server():
    try:
      while True:
        msg = transport.recv(timeout=4.)
        session.handle(msg)
        if msg.msg_type == h.P.Msg.INFER_REQ:
          break
    finally:
      session.close()
      transport.close()

  with ThreadPoolExecutor(max_workers=1) as pool:
    future = pool.submit(server)
    try:
      spec = prepare(client, client.hello())
      row = client.infer(np.zeros(spec.warped_shape, np.uint8), np.zeros(spec.wire_packed_nelem, np.float32), 42, reset=True)
      assert row.shape == (2214,) and np.isfinite(row).all()
    finally:
      dev.close()
      future.result(timeout=6)
  assert host.loaded.policy.runner.context.last_frame_id is None
