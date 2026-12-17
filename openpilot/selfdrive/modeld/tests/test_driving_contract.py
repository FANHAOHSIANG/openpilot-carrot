"""Exercise the real decoders and Cap'n Proto publishers without a camera or GPU."""
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.cereal import log
from openpilot.selfdrive.modeld import driving_contract, fill_model_msg as publisher, openpilot10
from openpilot.selfdrive.modeld.driving_contract import validate_output
from openpilot.selfdrive.modeld.fill_model_msg import PublishState, fill_driving_model_data, fill_model_msg, fill_pose_msg
from openpilot.selfdrive.modeld.parse_model_outputs import Parser
from openpilot.sunnypilot.modeld_v2.inference import Inference


@pytest.fixture(autouse=True)
def raw_disabled(monkeypatch):
  monkeypatch.delenv('SEND_RAW_PRED', raising=False)
  monkeypatch.setattr(driving_contract, 'SEND_RAW_PRED', None)
  monkeypatch.setattr(publisher, 'SEND_RAW_PRED', None)


def sunny_output(width):
  # Exercise both the historical five-plan/two-lead hypotheses and direct heads.
  widths = dict(openpilot10.HEADS, meta=width)
  if width != 55:
    widths.pop('action')
    widths.update(plan=4955, lead=102, desired_curvature=2)
  slices, offset = {}, 0
  for name, size in widths.items():
    slices[name] = slice(offset, offset + size)
    offset += size
  raw = np.zeros(offset, dtype=np.float32)
  adapter = SimpleNamespace(_combined_model_type='supercombo', _desire_key='desire', _road_key='road', _wide_key='wide',
                            is_native=False, vision_output_slices=slices, copy_frames=lambda frames: None,
                            numpy_inputs={'desire': np.zeros(8), 'tfm': np.eye(3), 'big_tfm': np.eye(3)},
                            run=lambda: SimpleNamespace(numpy=lambda: raw))
  engine = Inference(adapter, {'big': False, 'generation': 4 if width != 55 else 11})
  return engine.run({}, {'img': np.eye(3), 'big_img': np.eye(3)}, {'desire_pulse': np.zeros(8)})


def publish(output):
  validate_output(output)
  msg, pose, driving = (log.Event.new_message() for _ in range(3))
  msg.init('modelV2')
  pose.init('cameraOdometry')
  driving.init('drivingModelData')
  action = log.ModelDataV2.Action(desiredVelocity=11.5, shouldStop=False)
  state = PublishState()
  fill_model_msg(msg, output, action, state, 40, 40, 40, 0., 123, .025, True)
  fill_driving_model_data(driving, msg)
  fill_pose_msg(pose, output, 40, 0, 123, True)
  assert driving.drivingModelData.action.desiredVelocity == 11.5
  assert len(msg.modelV2.laneLineProbs) == 4 and len(msg.modelV2.leadsV3) == 3
  assert len(pose.cameraOdometry.transStd) == 3
  if publisher.SEND_RAW_PRED:
    assert msg.modelV2.rawPredictions == output['raw_pred'].tobytes()
  assert all(event.valid and event.to_bytes() for event in (msg, pose, driving))
  return msg.modelV2.meta.disengagePredictions, state


@pytest.mark.parametrize('width', [48, 53, 55])
def test_sunny_meta_publication(width):
  output = sunny_output(width)
  legacy = width != 55
  if legacy:
    assert output['_sunny_legacy_meta'] and output['_sunny_curvature'] == 0.
  else:
    assert output['action'].shape == (1, 2)
  data = output['meta'][0]
  data[:] = np.arange(width) / 100
  predictions, state = publish(output)
  step = 7 if legacy else 6
  gas, brake, steer, hard3, hard4, hard5 = [data[i:i + 5 * step:step] for i in range(1, 7)]
  np.testing.assert_allclose(predictions.gasDisengageProbs, gas)
  np.testing.assert_allclose(predictions.brakeDisengageProbs, brake)
  np.testing.assert_allclose(predictions.steerOverrideProbs, steer)
  np.testing.assert_allclose(predictions.brake3MetersPerSecondSquaredProbs, hard3)
  np.testing.assert_allclose(predictions.brake4MetersPerSecondSquaredProbs, hard4)
  np.testing.assert_allclose(predictions.brake5MetersPerSecondSquaredProbs, hard5)
  np.testing.assert_allclose(predictions.gasPressProbs, data[7:36:7] if legacy else data[31:55:4])
  np.testing.assert_allclose(predictions.brakePressProbs, [] if legacy else data[32:55:4])
  assert state.prev_brake_5ms2_probs[-1] == hard5[0] and state.prev_brake_3ms2_probs[-1] == hard3[0]
  p = 1 - (1 - gas) * (1 - brake) * (1 - steer)
  np.testing.assert_allclose(state.disengage_buffer[-5:], np.r_[p[0], np.diff(p) / (1 - p[:-1])], atol=1e-6)


@pytest.mark.parametrize('count', [2580, 18452])
def test_openpilot10_raw_actions(count):
  output = openpilot10.decode(Parser(), np.zeros((1, count), np.float32), count)
  assert output['action'].shape == (1, 4)
  publish(output)


def test_plan_only_stock_parser():
  heads = {k: np.zeros((1, v), np.float16) for k, v in openpilot10.HEADS.items() if k != 'action'}
  publish(Parser().parse_outputs(heads))


def test_reject_missing_malformed_or_nonfinite_heads():
  output = sunny_output(55)
  for key, value in output.items():
    if key != 'action':
      with pytest.raises(ValueError, match=key):
        validate_output({k: v for k, v in output.items() if k != key})
    for bad in (value.ravel(), value.astype(object), np.full_like(value, np.nan), np.full_like(value, np.inf)):
      with pytest.raises(ValueError, match=key):
        validate_output({**output, key: bad})


@pytest.mark.parametrize(('key', 'bad'), [
  ('action', np.zeros((1, 3))), ('meta', np.zeros((1, 54))), ('_sunny_legacy_meta', True),
  ('desired_curvature', np.zeros((1, 2))), ('_sunny_curvature', np.nan), ('_sunny_curvature', np.zeros(1)),
  ('lane_lines_prob', np.full((1, 8), 1.1)), ('plan_stds', np.full((1, 33, 15), -.01)),
])
def test_reject_incompatible_values(key, bad):
  with pytest.raises(ValueError, match='meta' if key == '_sunny_legacy_meta' else key):
    validate_output({**sunny_output(55), key: bad})


def test_raw_predictions_required_when_published(monkeypatch):
  monkeypatch.setenv('SEND_RAW_PRED', '1')
  monkeypatch.setattr(driving_contract, 'SEND_RAW_PRED', '1')
  monkeypatch.setattr(publisher, 'SEND_RAW_PRED', '1')
  output = sunny_output(48)
  publish(output)
  output.pop('raw_pred')
  with pytest.raises(ValueError, match='raw_pred'):
    validate_output(output)
