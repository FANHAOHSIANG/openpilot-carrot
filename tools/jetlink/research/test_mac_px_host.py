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


def test_81_frames_and_recurrent_reset(host):
  result = h.benchmark(host, paced=False)
  assert result['measured_frames'] == 40 and result['reset_verified']
  assert (result["mode1_frames"], result["mode2_frames"]) == (20, 20) and result["disengage_verified"]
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


def test_cruise_over_v2(host, monkeypatch):
  """Round-trip real C4 requests, V4 head, parsed actions and control eligibility."""
  from openpilot.cereal import log
  from openpilot.selfdrive.car.parallax_auto import SECTION, CROSSING, CURVE, STOPPED_LEAD, READY
  from openpilot.selfdrive.controls.lib import carrot_cruise as cruise
  from openpilot.selfdrive.modeld.jetlink.contracts import parse_outputs
  from openpilot.selfdrive.modeld.parallax import policy
  from openpilot.selfdrive.modeld.parse_model_outputs import Parser
  from openpilot.selfdrive.modeld.tests.test_carrot_parallax import state
  from tools.jetlink.hud_wifi import publisher

  client, peer = connect(host)
  assert publisher(client, peer, lambda **kw: pytest.fail('unexpected HUD traffic')) is None
  spec = prepare(client, peer)
  sm = state()
  cs = sm['carState']
  cs.steeringPressed = cs.cruiseCancelState = cs.brakeHoldActive = cs.parkingBrake = cs.standstill = False
  cs.canValid, cs.activateCruise = True, 0
  sm['longitudinalPlan'] = NS(fcw=False, shouldStop=False, trafficState=0, signalAssistAction=0, signalObservationColor=0, aTarget=0.)
  packed = np.zeros(spec.wire_packed_nelem, np.float32)
  packed[8] = 1.
  image = np.zeros(spec.warped_shape, np.uint8)
  monkeypatch.setattr(policy, 'time', NS(monotonic=lambda: now))
  cases = [(1, READY, 0)] * 30 + [(1, READY, 1), (2, READY, 2), (3, SECTION, 2), (3, CROSSING, 2),
                                  (3, CURVE, 1), (3, STOPPED_LEAD, 1), (3, READY, 0), (2, READY, 0), (2, READY, 0)]
  for i, (mode, section, wire) in enumerate(cases):
    ts = 20_000_000_000 + i * 50_000_000
    now = ts * 1e-9 + .04
    sm.tick(now - .01)
    cs.carrotCruise, cs.parallaxAutoState = int(mode != 3), section
    cs.gasPressed, cs.brakePressed = i == 37, i == 38
    meta = NS(frame_id=i, timestamp_eof=ts, timestamp_sof=ts)
    packed[spec.packed_nelem:] = policy.request(mode, sm, meta, meta, True, now)
    row = client.infer(image, packed, i, reset=i == 0)
    assert row[h.px.PREFIX] == wire
    outputs = parse_outputs(Parser(), spec, row)
    sm['modelV2'] = log.ModelDataV2.new_message(timestampEof=ts)
    action = sm['modelV2'].action
    policy.publish(outputs, action, mode, sm, meta, meta, True, now - .035)
    assert action.parallaxMode == (mode if wire else 0)
    assert cruise.uses_steering(action) == (wire == 2)
    params = NS(get_int=lambda _: mode)
    allowed = bool(wire)
    if mode == 3 and wire == 1:
      assert cruise.decel_only(action) and not action.parallaxShouldStop and not action.parallaxCurvature
      allowed = action.parallaxAcceleration < 0.
    assert (cruise.candidate(sm, cs, True, now, params) is not None) == allowed
    assert cruise.candidate(sm, cs, True, now + .21, params) is None
    late = log.ModelDataV2.Action()
    policy.publish(parse_outputs(Parser(), spec, row), late, mode, sm, meta, meta, True, now - .051)
    assert late.parallaxMode == 0
  client.t.close()


def test_idle_link_resets_history_without_an_explicit_reset(host, monkeypatch):
  client, peer = connect(host)
  spec = prepare(client, peer)
  session = client.t.session
  session.offline = False
  monkeypatch.setattr(h, 'time', NS(monotonic=lambda: now))
  image = np.zeros(spec.warped_shape, np.uint8)
  packet = np.zeros(spec.wire_packed_nelem, np.float32)
  packet[8] = 1.
  for i in range(33):
    now = 10. + i * .05 + (.2 if i == 32 else 0.)
    packet[spec.packed_nelem:] = h.px.motion(2, 13., 0., False, False, i, 20_000_000_000 + i * 50_000_000)
    row = client.infer(image, packet, i, reset=i == 0)
    if i == 31:
      assert row[h.px.PREFIX] == 2
  assert not row[h.px.PREFIX:].any()
  client.t.close()


def test_overlap_preserves_all_outputs(host, monkeypatch):
  frames = []
  original = h.JetlinkClient.infer

  def collect(*args, **kwargs):
    row = original(*args, **kwargs)
    frames.append(row.copy())
    return row

  monkeypatch.setattr(h.JetlinkClient, 'infer', collect)
  engine = host.loaded.engine
  assert not h.benchmark(host, paced=False)['policy_overlap']
  expected = frames.copy()
  frames.clear()
  engine.engine.run_overlapped = lambda callback: (engine.engine.run(), callback())
  engine.prepare_px_overlap = True
  assert h.benchmark(host, paced=False)['policy_overlap']
  np.testing.assert_array_equal(frames, expected)


def test_preparation_failure_drains_the_same_ort_request():
  from jetlink.server.backends.ort.engine import OrtEngine
  order = []
  engine = NS(_submit=lambda: order.append('submit'), _complete=lambda: order.append('complete'))

  def fail():
    order.append('prepare')
    raise ValueError('bad motion')

  with pytest.raises(ValueError, match='bad motion'):
    OrtEngine.run_overlapped(engine, fail)
  assert order == ['submit', 'prepare', 'complete']


@pytest.mark.parametrize('same,median,p95,late,use', [
  (True, 35., 39., 0, True), (True, 35., 47., 0, False), (True, 35., 39., 1, False),
  (True, 46., 46., 0, False), (False, 35., 39., 0, False)])
def test_calibration_rejects_regressions(monkeypatch, same, median, p95, late, use):
  def bench(host, rows):
    overlap = host.loaded.engine.prepare_px_overlap
    rows.extend([np.array([int(overlap and not same)])] * 81)
    return dict(median_ms=median if overlap else 45., p95_ms=p95 if overlap else 46.,
                late_frames=late if overlap else 0, policy_overlap=overlap)

  engine = NS(prepare_px_overlap=True)
  monkeypatch.setattr(h, 'benchmark', bench)
  result = h.calibrate(NS(loaded=NS(engine=engine)))
  assert result['outputs_equal'] is same
  assert engine.prepare_px_overlap is result['policy_overlap'] is use


@pytest.mark.parametrize('bad', [
  {'carrot_noo_v8_map_ref_v1': True, h.px.STANDARD_CAPABILITY: h.px.SPEC_SHA},
  {'carrot_mac_px_app_v2': h.px.WEIGHTS_SHA, h.px.STANDARD_CAPABILITY: h.px.SPEC_SHA},
  {}, [], None, {'carrot_parallax_v444_bsd': h.px.SPEC_SHA},
  {'carrot_parallax_v444_bsd': h.px.SPEC_SHA, h.px.STANDARD_CAPABILITY: h.px.SPEC_SHA},
  {'carrot_springbock_noo_v8_px444_bsd': h.px.SPEC_SHA, h.px.STANDARD_CAPABILITY: h.px.SPEC_SHA},
  {h.px.NOO_CAPABILITY: h.px.SPEC_SHA, h.px.STANDARD_CAPABILITY: h.px.SPEC_SHA},
])
def test_nonstandard_hello_cancels_previous_engine(host, bad):
  client, peer = connect(host)
  prepare(client, peer)
  with pytest.raises(h.LinkError):
    client.t.send(h.P.Msg.HELLO_REQ, 5, (json.dumps({'client': bad}).encode(),))
  assert client.t.session.request is None and not client.t.session._parallax_negotiated
  with pytest.raises(h.LinkError):
    client.t.send(h.P.Msg.STATE_REQ, 6)


def test_446_weights_cannot_be_replaced_with_previous_release(host, monkeypatch):
  previous = 'abd67d55d1fc6c13bcdf71e20ba3ebe463a65edcfcb9d232c4d21ff6d53753b1'
  monkeypatch.setattr(h.px, 'WEIGHTS_SHA', previous)
  with pytest.raises(ValueError, match='weights'):
    h.px.HostPolicy(host.loaded.spec)
