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
from openpilot.selfdrive.modeld.jetlink.mac_px_app import AppPX, enabled


class Relay(h.Transport):
  protocol_version = 3

  def __init__(self, sock):
    self.sock = sock
    self.display = []

  def send(self, msg_type, seq, parts=(), flags=0, timeout=None):
    if msg_type in (0x4000, 0x4001):
      self.display.append(msg_type)
      return
    payload = b''.join(parts)
    self.sock.sendall(worker.HEADER.pack(msg_type, seq, len(payload)) + payload)

  def recv(self, timeout=None):
    kind, seq, size = worker.HEADER.unpack(worker.read_exact(self.sock, 12))
    return h.Message(kind, seq, 0, memoryview(worker.read_exact(self.sock, size)))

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
