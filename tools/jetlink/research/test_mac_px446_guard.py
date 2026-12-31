"""Boundary cases for the USB bench. Clock and transport fault injection, no Apple or vehicle hardware."""
from types import SimpleNamespace

import numpy as np
import pytest

from jetlink import parallax_wire as px
from openpilot.selfdrive.modeld.jetlink import px_mac_bench as bench
from parallax_mac_preflight import pinned_spec


class Fixture:
  def __init__(self, fault=None, delay=1_000_000):
    self.spec = pinned_spec()
    self.state = {'IsOffroad': True, 'IsOnroad': False}
    self.connected = True
    self.fault, self.delay = fault, delay
    self.clock = self.count = 0

  def infer(self, image, packed, frame, *, reset, want_state):
    assert frame == self.count and reset == (frame in (0, 80))
    self.count += 1
    self.clock += self.delay if frame == 39 else 1_000_000
    reply = np.zeros(px.REPLY, np.float32)
    reply[px.PREFIX] = packed[self.spec.packed_nelem]
    if frame == 39:
      if self.fault == 'disconnect':
        self.connected = False
      if self.fault == 'onroad':
        self.state['IsOnroad'] = True
      if self.fault == 'ambiguous':
        self.state['IsOffroad'] = False
      if self.fault == 'nonfinite':
        reply[5] = np.nan
      if self.fault == 'wrong-mode':
        reply[px.PREFIX] = 6
      if self.fault == 'lateral':
        reply[px.PREFIX + 2] = .01
      if self.fault == 'length':
        return reply[:-1]
    if frame == 80 and self.fault == 'stale':
      reply[-1] = 1.
    return reply

  def run(self):
    params = SimpleNamespace(get_bool=self.state.get)
    return bench.measure(self, params, lambda: self.connected, clock=lambda: self.clock, sleep=lambda _: None)


@pytest.mark.parametrize('delay,late', [(49_999_999, 0), (50_000_000, 1), (50_000_001, 1)])
def test_round_trip_threshold(delay, late):
  report = Fixture(delay=delay).run()
  assert report['late_frames'] == late and report['timing_pass'] is (late == 0)
  assert report['measured'] == 40 and report['ready_for_driving'] is False


@pytest.mark.parametrize('fault', ['disconnect', 'onroad', 'ambiguous'])
def test_parked_throughout(fault):
  device = Fixture(fault)
  with pytest.raises(RuntimeError, match='offroad'):
    device.run()
  assert device.count == 40


@pytest.mark.parametrize('fault', ['length', 'nonfinite', 'wrong-mode', 'lateral', 'stale'])
def test_bad_or_stale_response(fault):
  with pytest.raises(ValueError):
    Fixture(fault).run()


@pytest.mark.parametrize('kind', ['auto', 'wifi', 'ios'])
def test_no_automatic_transport(kind):
  peer = dict(backend='ort', device='coreml-Apple_M4', protocol=2, loaded=px.MODEL_SHA, carrot_host='mac',
              stateful_v2=True, carrot_mac_px_v1=px.WEIGHTS_SHA, **{px.STANDARD_CAPABILITY: px.SPEC_SHA})
  bench.check_peer(peer, 'usb')
  with pytest.raises(ValueError):
    bench.check_peer(peer, kind)
