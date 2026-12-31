"""Exercise C4's App negotiation with in-memory HELLO messages, no USB or vehicle."""
import json
import unittest

from jetlink import parallax_wire as px, protocol as P
from jetlink.client import JetlinkClient
from jetlink.transport.base import LinkError, Message
from openpilot.selfdrive.modeld.jetlink.mac_px_app import AppPX, CAP

STANDARD = 'carrot_parallax_v446_ready1'
PREVIOUS = 'carrot_parallax_v444_bsd'
NOO = 'carrot_springbock_noo_v8_px446_ready1'
NOO_PREVIOUS = 'carrot_springbock_noo_v8_px444_bsd'
WEIGHTS = 'b339df9b9a148a5cd162af8d749e124679d18f6e7848a74629746888d76ce60a'
GRAPH = '74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9'
SPEC = '50f643820370cb61799f1c871b71ee3753ba517cc5e00a5813b1065a84cd2900'


def reply():
  return {'protocol': 3, CAP: {'protocol': 2, 'carrot_mac_px_v1': WEIGHTS, 'loaded': GRAPH, STANDARD: SPEC,
                              'device': 'coreml-Apple_M4', 'backend': 'ort',
                              'carrot_host': 'mac', 'carrot_hud_v1': True, 'stateful_v2': True,
                              'carrot_navi_v1': True, CAP: True}}


class AppHello:
  protocol_version = 3

  def __init__(self):
    self.request = self.seq = None
    self.response = reply()

  def send_json(self, kind, seq, obj, flags=0):
    if kind != P.Msg.HELLO_REQ:
      raise AssertionError('Unexpected payload')
    self.request, self.seq = obj, seq

  def recv(self, timeout=None):
    body = self.response if isinstance(self.response, bytes) else json.dumps(self.response).encode()
    return Message(P.Msg.HELLO_RESP, self.seq, 0, memoryview(body))


class TestPX446Handshake(unittest.TestCase):
  def test_pair(self):
    peer = AppHello()
    app = AppPX(peer)
    client = JetlinkClient(app, allow_output_projection=False)
    self.assertEqual(CAP, 'carrot_mac_px_app_v1')
    self.assertEqual((px.STANDARD_CAPABILITY, px.MODEL_SHA, px.WEIGHTS_SHA, px.SPEC_SHA, px.REPLY),
                     (STANDARD, GRAPH, WEIGHTS, SPEC, 2214))
    greeting = client.hello()
    self.assertEqual(greeting['protocol'], 2)
    self.assertEqual(greeting['loaded'], GRAPH)
    self.assertEqual(peer.request['client'][CAP], WEIGHTS)
    self.assertEqual(peer.request['client'][STANDARD], SPEC)
    self.assertNotIn(NOO, peer.request['client'])
    self.assertTrue(app.ready and client._parallax_negotiated)

  def test_malformed_and_mixed_offers_never_forwarded(self):
    offers = [None, [], {}, {'client': None}, {'client': []}, {'client': {PREVIOUS: SPEC}},
              {'client': {STANDARD: 'wrong'}}]
    offers += [{'client': {STANDARD: SPEC, extra: SPEC}} for extra in (PREVIOUS, NOO, NOO_PREVIOUS)]
    for offer in offers:
      with self.subTest(offer=offer):
        peer = AppHello()
        app = AppPX(peer)
        with self.assertRaises(LinkError):
          app.send_json(P.Msg.HELLO_REQ, 17, offer)
        self.assertIsNone(peer.request)
        self.assertFalse(app.ready)

  def test_incompatible_peer_never_becomes_ready(self):
    bad = [b'{', b'\xff', None, [], {}, {'protocol': 3, CAP: []}, {**reply(), 'protocol': 2}]
    inner = reply()[CAP]
    for key, value in ((PREVIOUS, SPEC), (NOO, SPEC), (NOO_PREVIOUS, SPEC), (STANDARD, 'wrong'),
                       ('protocol', 3), ('loaded', '0' * 64), ('stateful_v2', False), ('carrot_host', 'jetson'),
                       ('carrot_hud_v1', False), ('carrot_mac_px_v1', 'abd67d55d1fc6c13bcdf71e20ba3ebe463a65edcfcb9d232c4d21ff6d53753b1')):
      bad.append({'protocol': 3, CAP: {**inner, key: value}})
    for i, response in enumerate(bad):
      with self.subTest(case=i):
        peer = AppHello()
        peer.response = response
        app = AppPX(peer)
        with self.assertRaises(LinkError):
          JetlinkClient(app).hello()
        self.assertFalse(app.ready)
        with self.assertRaises(LinkError):
          app.send(P.Msg.INFER_REQ, 18)

  def test_wrong_and_repeated_sequence_close_gate(self):
    for repeat in (False, True):
      with self.subTest(repeat=repeat):
        peer = AppHello()
        app = AppPX(peer)
        app.send_json(P.Msg.HELLO_REQ, 17, {'client': {STANDARD: SPEC}})
        if repeat:
          app.recv()
          self.assertTrue(app.ready)
        else:
          peer.seq += 1
        with self.assertRaises(LinkError):
          app.recv()
        self.assertFalse(app.ready)
        with self.assertRaises(LinkError):
          app.send(P.Msg.INFER_REQ, 18)
