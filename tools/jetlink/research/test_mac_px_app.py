"""In-memory App framing tests. Only the model computation and Swift routing are fixtures."""
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np

import mac_px_app_worker as worker
from mac_px_app_worker import h
from jetlink.transport.base import StreamTransport
from openpilot.selfdrive.modeld.jetlink.mac_px_app import AppPX, enabled


class Wire(StreamTransport):
  """Loop a v3 byte stream through the real framer, including USB padding."""
  def __init__(self, align=0):
    super().__init__(protocol_version=3)
    self.tx_align = self.rx_align = align
    self.pending = bytearray()

  def _write(self, bufs):
    data = b''.join(bufs)
    self.pending.extend(data)
    return len(data)

  def _read_into(self, dest, timeout):
    n = min(len(dest), len(self.pending), 32768)
    dest[:n] = self.pending[:n]
    del self.pending[:n]
    return n

  def close(self):
    pass


class Relay(h.Transport):
  protocol_version = 3

  def __init__(self, sock):
    self.sock = sock
    self.display = []
    self.up = Wire(h.P.GADGET_TX_ALIGN)
    self.down = Wire()

  def send(self, msg_type, seq, parts=(), flags=0, timeout=None):
    self.up.send(msg_type, seq, parts, flags, timeout)
    msg = self.up.recv(timeout=1.)
    if (msg.msg_type, msg.seq) != (msg_type, seq):
      raise AssertionError('unexpected frame')
    if msg_type in (0x4000, 0x4001):
      self.display.append(msg_type)
      return
    payload = msg.payload
    self.sock.sendall(worker.HEADER.pack(msg_type, seq, len(payload)) + payload)

  def recv(self, timeout=None):
    kind, seq, size = worker.HEADER.unpack(worker.read_exact(self.sock, 12))
    self.down.send(kind, seq, (worker.read_exact(self.sock, size),))
    return self.down.recv(timeout=timeout)

  def close(self):
    self.sock.close()


def synthetic(session, msg):
  fid, flags = h.P.unpack_infer_req(msg.payload)
  parts = [h.P.pack_infer_resp(fid, h.P.Status.OK, 1, 1, 1000), np.zeros(h.px.REPLY, np.float32)]
  if flags & h.P.Flag.WANT_STATE:
    parts.append(json.dumps(session.telemetry.read()).encode())
  session._send(h.P.Msg.INFER_RESP, msg.seq, parts)


class TestApp(unittest.TestCase):
  def test_shared_session(self):
    spec = h.pinned_spec()
    reset = NS(reset=lambda: None)
    host = NS(backend=NS(describe=lambda: dict(device='coreml-Apple_M4', backend='ort')),
              loaded=NS(spec=spec, queues=reset, policy=reset), loaded_sha=lambda: spec.sha256,
              cache=NS(inventory=lambda: []), telemetry=NS(read=dict), lock=threading.Lock(), session=None,
              sleep_after=0, status=lambda *_: dict(state='ready', spec=spec.to_dict()))
    left, right = socket.socketpair()
    with tempfile.TemporaryDirectory() as folder, patch.object(worker, 'HUD', Path(folder)), left, right, \
         patch.object(h.MacSession, 'on_infer', synthetic):
      left.settimeout(2.)
      runner = threading.Thread(target=worker.serve, args=(host, right), daemon=True)
      runner.start()
      try:
        self.assertEqual(worker.read_exact(left, 4), b'P446')
        link = Relay(left)
        client = h.JetlinkClient(AppPX(link), allow_output_projection=False)
        self.assertTrue(client.hello()['carrot_hud_v1'])
        self.assertFalse(client.state()['carrot_hud_connected'])
        client.ensure_engine(spec.sha256, spec.nbytes, frame_skip=spec.frame_skip)
        status = Path(folder)/'status.json'
        status.write_text(json.dumps(dict(connected=True, updated_epoch=time.time())))
        for index in range(3):
          seq = client.infer_begin(np.zeros(spec.warped_shape, np.uint8), np.zeros(spec.wire_packed_nelem, np.float32),
                                   index, reset=index == 0, want_state=True)
          for kind in (0x4000, 0x4001):
            client.t.send(kind, client._next_seq(), [b'{}'])
          self.assertEqual(client.infer_end(seq).size, h.px.REPLY)
          self.assertTrue(client.last_state['carrot_hud_connected'])
        self.assertEqual(link.display, [0x4000, 0x4001] * 3)
        status.write_text(json.dumps(dict(connected=True, updated_epoch=time.time()-5)))
        self.assertFalse(client.state()['carrot_hud_connected'])
        with self.assertRaises(h.LinkError):
          client.t.send(h.P.Msg.UPLOAD_CHUNK, 30)
        self.assertEqual(client.hello()['loaded'], spec.sha256)
      finally:
        left.close()
        runner.join(2)
        self.assertFalse(runner.is_alive())

  def test_gate(self):
    spec = h.pinned_spec()
    for mode, flag in [('auto', 1), ('wifi', 1), ('usb', 0), ('usb', 1)]:
      self.assertEqual(enabled(mode, spec, NS(get_int=lambda _: flag)), mode == 'usb' and flag == 1)
    with self.assertRaises(h.LinkError):
      AppPX(NS(protocol_version=2))
    app = AppPX(NS(protocol_version=3, recv=lambda **_: h.Message(2, 1, 0, memoryview(b'{"protocol":3}'))))
    app.hello_seq = 1
    with self.assertRaises(h.LinkError):
      app.recv()
    self.assertFalse(app.ready)


class TestUSBLoad(unittest.TestCase):
  def test_deadline_and_coverage(self):
    from openpilot.selfdrive.modeld.jetlink.mac_px_app import ExchangeWindow
    from mac_px_usb_soak import Coverage
    window = ExchangeWindow(15)
    samples = Coverage()
    work = dict(objects=1, dual=2, occupancy=3, level=0, pid=10)
    status = dict(updated=10., telemetry_updated=10., telemetry=dict(carrot_hud_connected=True, px_vision=work))
    window.add(.041)
    window.add(.050)
    status['px_usb'] = window.publish()
    samples.update(status, 10.)
    self.assertEqual(samples.usb['late'], 1)
    self.assertEqual(samples.usb['peak_us'], 50000)
    self.assertEqual(window.publish()['samples'], 0)
    samples.update(status, 10.1)
    self.assertEqual(samples.windows, 1)
    for t in (11., 12., 15.):
      window.add(.037)
      status.update(updated=t, px_usb=window.publish())
      status['telemetry']['px_vision'] = dict(work, objects=2, dual=3, occupancy=4)
      samples.update(status, t)
    self.assertEqual((samples.combined, samples.wide), (1, 1))
    self.assertEqual((samples.usb['peak_us'], samples.usb['max_us']), (37000, 50000))
    status['px_usb']['session'] = 22
    with self.assertRaises(RuntimeError):
      samples.update(status, 15.)

  def test_telemetry_discards_stale_or_invalid_counters(self):
    with tempfile.TemporaryDirectory() as folder, patch.object(worker, 'HUD', Path(folder)):
      info = worker.DisplayTelemetry(NS(read=dict))
      for stamp, count, good in [(time.time(), 2, True), (time.time()-4, 3, False), (time.time(), True, False)]:
        record = dict(updated_epoch=stamp, objects=count, dual=0, occupancy=0, level=1, pid=14)
        (Path(folder)/'vision-work.json').write_text(json.dumps(record))
        self.assertEqual('px_vision' in info.read(), good)

  def test_long_bench_with_synthetic_clock_and_ignition_loss(self):
    import mac_px_usb_soak as bench
    from openpilot.selfdrive.modeld.jetlink.mac_px_app import CAP
    spec = h.pinned_spec()
    peer = dict(carrot_host='mac', carrot_hud_v1=True, carrot_mac_px_v1=h.px.WEIGHTS_SHA, **{CAP: True})
    clock = NS(t=10.)
    clock.monotonic = lambda: clock.t
    clock.monotonic_ns = lambda: int(clock.t*1e9)
    clock.sleep = lambda seconds: setattr(clock, 't', clock.t+seconds)

    def infer(images, packed, i, reset):
      self.assertEqual(reset, i == 0)
      row = np.zeros(h.px.REPLY, np.float32)
      if i >= 40:
        row[h.px.PREFIX] = packed[spec.packed_nelem]
      clock.t += .051 if i == 101 else .034
      return row

    params = NS(get_bool=lambda name: name == 'IsOffroad', get_int=lambda name: 1)
    client = NS(spec=spec, peer=peer, infer=infer, timings=(30000, 250, 31500))
    with patch.object(bench, 'time', clock), patch.object(bench.link, 'STATUS', NS(read_text=lambda: '{}')):
      result = {}
      bench.run(client, params, 600, result)
      self.assertEqual(result['frames'], 12000)
      self.assertEqual(result['c4_ipc_usb_roundtrip']['late_frames'], 1)
      self.assertFalse(result['timing_pass'] or result['concurrent_load_observed'])
      until = clock.t + .5
      params.get_bool = lambda name: name == 'IsOffroad' and clock.t < until
      result = {}
      with self.assertRaises(RuntimeError):
        bench.run(client, params, 10, result)
      self.assertLess(result['frames'], 15)
      self.assertFalse(result['timing_pass'])


class TestPX446Pair(unittest.TestCase):
  def test_app_rejects_incompatible_or_ambiguous_hello(self):
    self.assertEqual(h.px.STANDARD_CAPABILITY, 'carrot_parallax_v446_ready1')
    self.assertEqual(h.px.WEIGHTS_SHA, 'b339df9b9a148a5cd162af8d749e124679d18f6e7848a74629746888d76ce60a')
    self.assertEqual(h.px.REPLY, 2214)
    good = {'protocol': 2, 'carrot_mac_px_v1': h.px.WEIGHTS_SHA, 'loaded': h.px.MODEL_SHA,
            h.px.STANDARD_CAPABILITY: h.px.SPEC_SHA, 'carrot_host': 'mac',
            'carrot_hud_v1': True, 'stateful_v2': True, worker.CAP: True}
    old = dict(good)
    old['carrot_parallax_v422_bsd'] = old.pop(h.px.STANDARD_CAPABILITY)
    for inner in (old, {**good, worker.CAP: False}, {**good, 'carrot_mac_px_v1': '0' * 64}, {**good, h.px.NOO_CAPABILITY: h.px.SPEC_SHA},
                  {**good, 'loaded': '0' * 64}, {**good, h.px.STANDARD_CAPABILITY: 'wrong'}):
      payload = json.dumps({'protocol': 3, worker.CAP: inner}).encode()
      msg = h.Message(h.P.Msg.HELLO_RESP, 7, 0, memoryview(payload))
      app = AppPX(NS(protocol_version=3, recv=lambda **_: msg))
      app.hello_seq = 7
      with self.assertRaises(h.LinkError):
        app.recv()
      self.assertFalse(app.ready)
