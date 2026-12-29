"""PX V4.4.4 inside an explicitly negotiated JetLink App USB v3 connection.

Only the PX engine RPCs carry v2 payloads. The USB owner always frames v3.
HUD and navigation stay on their normal silent App extension channels.
"""
import json

from jetlink import parallax_wire as px, protocol as P
from jetlink.transport.base import LinkError, Message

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
      self.hello_seq = seq
      client = obj['client']
      if client.get(px.STANDARD_CAPABILITY) != px.SPEC_SHA or px.NOO_CAPABILITY in client:
        raise LinkError('Missing PX contract')
      obj = {'client': {**client, CAP: px.WEIGHTS_SHA}}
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
    if self.hello_seq is None or msg.seq != self.hello_seq:
      raise LinkError('Unexpected PX App hello')
    self.hello_seq = None
    try:
      outer = json.loads(bytes(msg.payload))
      inner = outer[CAP]
      if (outer['protocol'] != 3 or inner['protocol'] != 2 or inner['carrot_mac_px_v1'] != px.WEIGHTS_SHA
          or px.NOO_CAPABILITY in inner or inner['loaded'] != px.MODEL_SHA or inner[px.STANDARD_CAPABILITY] != px.SPEC_SHA
          or inner['carrot_host'] != 'mac' or inner['carrot_hud_v1'] is not True or inner['stateful_v2'] is not True):
        raise ValueError
    except (TypeError, KeyError, ValueError) as e:
      raise LinkError('Update the paired V4.4.4 JetLink App and wait for PX preflight while parked') from e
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
