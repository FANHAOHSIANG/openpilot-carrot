"""No device or vehicle. Fixtures do not stand in for acceptance of real NOO weights."""
import hashlib
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

import mac_noo_v8 as m
from jetlink.noo_math import LATERAL


class Session:
  def __init__(self, name, spec):
    if name == 'turn':
      self.ins = {k: spec.input_shapes[k] for k in (*m.TAPS, 'desire', 'traffic_convention', 'action_t')}
      self.ins.update(nav_map=(1, 1, 256, 256), navigation=(1, 47), stock_outputs=(1, spec.output_nelem),
                      view_39=(1, 16384), state_navigation_features_q=(4,), state_map_features_q=(4,))
      self.outs = dict(lateral_values=(166,), steering_candidate=(1, 1),
                       next_state_navigation_features_q=(4,), next_state_map_features_q=(4,))
    else:
      self.ins, self.outs = dict(plan_row=(1, 1412), navigation=(1, 47)), dict(delta_y=(1, 33))
    self.bad = False

  def get_inputs(self):
    return [NS(name=k, shape=s, type='tensor(uint8)' if k == 'nav_map' else 'tensor(float)') for k, s in self.ins.items()]

  def get_outputs(self):
    return [NS(name=k, shape=s, type='tensor(float)') for k, s in self.outs.items()]

  def run(self, keys, feed):
    results = {k: np.zeros(s, np.float32) for k, s in self.outs.items()}
    if 'plan_row' in feed:
      results['delta_y'].fill(-.1)
    else:
      results['lateral_values'].fill(.1)
      for k in m.HISTORY:
        results['next_' + k][:] = feed[k] + 1
    if self.bad:
      results[keys[0]].fill(np.nan)
    return [results[k] for k in keys]


class Stock:
  def __init__(self, spec):
    self.inputs = {n: np.zeros(s, np.float32) for n, s in spec.input_shapes.items()}
    self.outs = {n: np.zeros(s, np.float32) for n, s in spec.output_shapes.items()}
    self.outs['outputs'][0, [66, 74, 536, 544]] = -2.

  def host_input(self, key):
    return self.inputs[key]

  def run(self):
    return self.outs


def graphs():
  spec = m.pinned_spec()
  return spec, Stock(spec), *(m.Head(Session(name, spec), name, spec) for name in ('turn', 'curb'))


def test_full_sequence():
  s, stock, turn, curb = graphs()
  stats = m.measure(s, stock, turn, curb)
  assert stats['measured_frames'] == 40 and stats['turn_calls'] == 81 and stats['curb_calls'] == 20
  assert all(not turn.host_input(k).any() for k in m.HISTORY)


def test_wire_check_never_reports_inference():
  assert m.run(None, None) == dict(wire_cases=5, heads_executed=False, ready_for_driving=False, usb_tested=False)


def test_history_snapshot_and_route_expiry():
  s, stock, turn, curb = graphs()
  policy = m.MacNOO(s, stock, turn, curb)
  nav = m.Navigation()
  try:
    for i in range(2):
      packed = m.packet(nav, s, i, 7, 10, expired=bool(i))
      wire = packed[s.packed_nelem:]
      stock.inputs['traffic_convention'][0, 0] = 1.
      stock.inputs['state_feat_q'].fill(3)
      out, prepared = policy.run_stock(wire, stock.inputs)
      stock.inputs['state_feat_q'].fill(5)
      assert turn.host_input('state_feat_q')[0, 0, 0] == 3
      result = policy.reply(out['outputs'].reshape(-1), wire, stock.inputs, prepared=prepared)
      assert np.all(turn.host_input(m.HISTORY[0]) == i + 1)
      if not i:
        assert turn.host_input('nav_map').max() == 201
        assert result[LATERAL[0]] < .1 and policy.history[0] > 0
      else:
        assert not turn.host_input('nav_map').any()
        assert policy.last_route is None and policy.history[0] == 0
    assert curb.calls == 1
  finally:
    policy.close()


@pytest.mark.parametrize('key', ['navigation', 'state_feat_q', 'stock_outputs', 'next_state_map_features_q', 'lateral_values'])
def test_bad_shapes(key):
  spec = m.pinned_spec()
  session = Session('turn', spec)
  (session.ins if key in session.ins else session.outs)[key] = (3,)
  with pytest.raises(ValueError):
    m.Head(session, 'turn', spec)


@pytest.mark.parametrize('field, value', [(m.px.SPEED, -1.), (m.px.PIXELS.start, .5), (m.px.ROUTE.start, 65536),
                                          (m.px.COMMAND.start, np.inf), (m.px.ROUTE.start, np.nan)])
def test_bad_wire(field, value):
  s, stock, turn, curb = graphs()
  policy = m.MacNOO(s, stock, turn, curb)
  try:
    wire = m.packet(m.Navigation(), s, 0, 7, 10)[s.packed_nelem:]
    wire[field] = value
    with pytest.raises(ValueError):
      policy._stage_turn(wire, stock.inputs)
  finally:
    policy.close()


def test_nan_output():
  _, _, turn, _ = graphs()
  turn.session.bad = True
  with pytest.raises(ValueError, match='output'):
    turn.run()


def test_missing_or_altered_bundle(tmp_path):
  with pytest.raises(FileNotFoundError):
    m.read_heads(tmp_path)
  files = {k: k.encode() for k in m.FILES}
  (tmp_path / 'sha256.json').write_text(json.dumps({k: hashlib.sha256(v).hexdigest() for k, v in files.items()}))
  for k, v in files.items():
    (tmp_path / k).write_bytes(v)
  assert m.read_heads(tmp_path) == files
  (tmp_path / 'turn.onnx').write_bytes(b'wrong')
  with pytest.raises(ValueError, match='SHA-256'):
    m.read_heads(tmp_path)


def test_coreml_fallback_rejected(monkeypatch):
  import sys
  fake = NS(disable_telemetry_events=lambda: None, get_available_providers=lambda: ['CoreMLExecutionProvider'],
            InferenceSession=lambda *a, **k: NS(get_providers=lambda: ['CPUExecutionProvider']))
  monkeypatch.setitem(sys.modules, 'onnxruntime', fake)
  with pytest.raises(RuntimeError, match='CoreML'):
    m.ort_session(b'fixture')


@pytest.mark.parametrize('route, direction, expired', [(0, 0, False), (7, 10, False), (9, 15, False), (7, 10, True)])
def test_staging_matches_jetson_reference(monkeypatch, route, direction, expired):
  spec, stock, turn, curb = graphs()
  packed = m.packet(m.Navigation(), spec, 1, route, direction, expired=expired)
  wire = packed[spec.packed_nelem:]
  policy = m.MacNOO(spec, stock, turn, curb)
  try:
    stock.inputs['traffic_convention'][0, 0] = 1.
    actual = policy._stage_turn(wire, stock.inputs)
    observed = {k: v.copy() for k, v in turn.buffers.items()}
    for buf in turn.buffers.values():
      buf.fill(0)
    monkeypatch.setattr(m.px, 'WIRE', m.px.PIXELS.stop)
    expected = m.Policy._stage_turn(policy, wire, stock.inputs)
    assert actual == expected
    for key, value in observed.items():
      assert np.array_equal(value, turn.buffers[key])
  finally:
    policy.close()
