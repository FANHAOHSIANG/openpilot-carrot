"""PX V4.4.6 inside an explicitly negotiated JetLink App USB v3 connection.

Only the PX engine RPCs carry v2 payloads. The USB owner always frames v3.
HUD and navigation stay on their normal silent App extension channels.
"""
import json

from jetlink import parallax_wire as px, protocol as P
from jetlink.transport.base import LinkError, Message
from openpilot.common.jetlink_peer import standard_px_only

CAP = 'carrot_mac_px_app_v1'


def enabled(mode, spec, params):
  return (mode == 'usb' and not px.V8 and spec.sha256 == px.MODEL_SHA
          and params.get_int('ClusterMacPxApp') == 1)


class AppPX:
  protocol_version = 2  # The inner contract, never written to the USB transport.

  def __init__(self, transport):
    if transport.protocol_version != 3 or px.V8:
      raise LinkError('PX App requires USB protocol 3 and standard PX')
    self.transport = transport
    self.ready = False
    self.hello_seq = None

  def __getattr__(self, name):
    return getattr(self.transport, name)

  def send_json(self, msg_type, seq, obj, flags=0):
    if msg_type == P.Msg.HELLO_REQ:
      self.ready = False
      self.hello_seq = None
      client = obj.get('client') if isinstance(obj, dict) else None
      if (not standard_px_only(client, px, request=True) or client.get(CAP, px.WEIGHTS_SHA) != px.WEIGHTS_SHA
          or type(seq) is not int or not 0 <= seq <= 0xffffffff):
        raise LinkError('Missing or conflicting PX contract')
      self.transport.send_json(msg_type, seq, {'client': {**client, CAP: px.WEIGHTS_SHA}}, flags)
      self.hello_seq = seq
      return
    elif not self.ready or msg_type not in (P.Msg.ENGINE_REQ, P.Msg.STATE_REQ, P.Msg.PING):
      raise LinkError('Unexpected PX App request')
    self.transport.send_json(msg_type,seq,obj,flags)

  def send(self, msg_type, seq, parts=(), flags=0, timeout=None):
    if not self.ready or msg_type not in (P.Msg.INFER_REQ, P.Msg.PING, 0x4000, 0x4001):
      raise LinkError('Unexpected PX App payload')
    self.transport.send(msg_type,seq,parts,flags,timeout=timeout)

  def recv(self, timeout=None):
    msg = self.transport.recv(timeout=timeout)
    if msg.msg_type != P.Msg.HELLO_RESP:
      if not self.ready and msg.msg_type != P.Msg.ERROR:
        raise LinkError('PX App not negotiated')
      return msg
    expected, self.hello_seq = self.hello_seq, None
    self.ready = False
    if expected is None or type(msg.seq) is not int or msg.seq != expected:
      raise LinkError('Unexpected PX App hello')
    try:
      outer = json.loads(bytes(msg.payload))
      inner = outer[CAP]
      if (set(outer) != {'protocol', CAP} or type(outer['protocol']) is not int or outer['protocol'] != 3
          or not standard_px_only(inner, px) or type(inner['protocol']) is not int or inner['protocol'] != 2
          or inner.get(CAP) is not True or inner['carrot_mac_px_v1'] != px.WEIGHTS_SHA or inner['loaded'] != px.MODEL_SHA
          or inner['carrot_host'] != 'mac' or inner['carrot_hud_v1'] is not True or inner['stateful_v2'] is not True):
        raise ValueError
    except (TypeError, KeyError, ValueError, RecursionError) as e:
      raise LinkError('Check the paired V4.4.6 JetLink App and isolated PX bench preflight') from e
    self.ready = True
    return Message(msg.msg_type, msg.seq, msg.flags, memoryview(json.dumps(inner).encode()))


class ExchangeWindow:
  """One local connection. Measure full exchanges including overlapping HUD sends."""
  def __init__(self, session):
    self.session = session
    self.frames = self.late = self.samples = self.peak_us = self.max_us = 0

  def add(self, elapsed):
    us = round(elapsed * 1e6)
    self.frames += 1
    self.late += int(elapsed >= .050)
    self.samples += 1
    self.peak_us = max(self.peak_us, us)
    self.max_us = max(self.max_us, us)

  def publish(self):
    data = dict(session=self.session, frames=self.frames, late=self.late, samples=self.samples,
                peak_us=self.peak_us, max_us=self.max_us)
    self.samples = self.peak_us = 0
    return data
