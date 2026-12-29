from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest
from jetlink.spec import ModelSpec
from jetlink.client import _protocol3_packed
from openpilot.selfdrive.modeld.jetlink.contracts import BEHAVIOR_SHA256, parse_outputs, validate_model_spec
from openpilot.selfdrive.modeld.jetlink.inputs import fill_inputs
from openpilot.selfdrive.modeld.parse_model_outputs import Parser
from openpilot.common import sunny_models
from openpilot.selfdrive.modeld.jetlink.mac import PreparationDeferred
from openpilot.selfdrive.modeld.jetlink.tony_resident import use_resident


@pytest.fixture(params=list(sunny_models.jetlink_models()), ids=[r['name'] for r in sunny_models.jetlink_models().values()])
def pin(request):
  return sunny_models.jetlink_spec({'primary': 'jetlink', 'large': request.param})


@pytest.mark.parametrize(('mode', 'device'), [('usb', 'ane-Apple-M1'), ('ios', 'coreml-Apple-A19')])
def test_exact_prepared_model_is_accepted_without_upload(pin, mode, device):
  spec = ModelSpec.from_dict(pin)
  peer = dict(protocol=3, backend='ort', device=device, loaded=spec.sha256)
  client = Mock()
  client.state.return_value = {'loaded': spec.sha256}
  client.ensure_engine.return_value = spec
  assert use_resident(client, peer, pin, mode) is spec
  client.ensure_engine.assert_called_once_with(spec.sha256, 0, frame_skip=4, build_timeout=5)


@pytest.mark.parametrize('mismatch', ['old_protocol', 'wrong_model', 'changed_model', 'unsupported_device'])
def test_never_asks_for_engine_if_peer_not_ready_or_not_supported(pin, mismatch):
  spec = ModelSpec.from_dict(pin)
  peer = dict(protocol=3, backend='ort', device='ane-Apple-M1', loaded=spec.sha256)
  client = Mock()
  client.state.return_value = {'loaded': spec.sha256}
  if mismatch == 'old_protocol':
    peer['protocol'] = 2
  elif mismatch == 'wrong_model':
    peer['loaded'] = '0' * 64
  elif mismatch == 'changed_model':
    client.state.return_value['loaded'] = None
  else:
    peer['device'] = 'Orin'
  with pytest.raises(PreparationDeferred):
    use_resident(client, peer, pin, 'usb')
  client.ensure_engine.assert_not_called()


def test_malformed_contract_is_never_exposed_to_daemon(pin):
  spec = ModelSpec.from_dict(pin)
  peer = dict(protocol=3, backend='ort', device='ane-Apple-M1', loaded=spec.sha256)
  client = Mock()
  client.state.return_value = {'loaded': spec.sha256}
  client.ensure_engine.return_value = replace(spec, checkpoint='not-the-reviewed-checkpoint')
  with pytest.raises(ValueError, match='contract mismatch'):
    use_resident(client, peer, pin, 'usb')
  assert client.spec is None


def test_curated_catalog_is_unique_and_includes_the_v1_0_release():
  rows = sunny_models.jetlink_registry()
  assert len(rows) == len({r['sha256'] for r in rows}) == len({r['id'] for r in rows}) == 28
  assert len(sunny_models.jetlink_models()) == 28
  assert sum(r['preview'] for r in rows) == 2
  spring = sunny_models.jetlink_spec({'primary': 'jetlink', 'large': sunny_models.op10.SPRINGBOK})
  assert spring['sha256'] == '833d8f965c5db6dcfdf4ef6a5ac29e1470283b3e10bb6c0fd9094c3cca5b6432'
  assert not sunny_models.supported_transport({'primary': 'jetlink', 'large': 'n16'})


def test_catalog_contract_parses_driving_outputs_and_packs_protocol_3(pin):
  spec = validate_model_spec(ModelSpec.from_dict(pin))
  raw = np.random.default_rng(34).normal(0., .1, spec.output_nelem).astype(np.float32)
  parsed = parse_outputs(Parser(), spec, raw)
  assert parsed['plan'].shape == (1, 33, 15) and parsed['pose'].shape == (1, 6)
  packet = np.full(spec.packed_nelem, np.nan, np.float32)
  views = {name: part.reshape(shape) for (name, shape), part in zip(
    spec.packed_shapes.items(), np.split(packet, np.cumsum(spec.packed_sizes[:-1])), strict=True)}
  fill_inputs(views, {'desire_pulse': np.zeros(8), 'traffic_convention': np.ones((1, 2)),
                      'action_t': np.full((1, 2), .2), 'behavior_cond': np.array([999.])}, np.zeros(8))
  wire = np.frombuffer(_protocol3_packed(spec, memoryview(packet).cast('B')), np.float32)
  assert wire.size == (13 if spec.sha256 == BEHAVIOR_SHA256 else 12)
  assert np.isfinite(wire).all()
  if spec.sha256 == BEHAVIOR_SHA256:
    assert wire[-1] == 1.0
    no_cap = replace(spec, extra_inputs=())
    with pytest.raises(ValueError, match='did not negotiate'):
      validate_model_spec(no_cap)


def test_behavior_peer_without_explicit_extra_input_is_rejected():
  row = next(r for r in sunny_models.jetlink_registry() if r['sha256'] == BEHAVIOR_SHA256)
  pin = sunny_models.jetlink_spec({'primary': 'jetlink', 'large': row['id']})
  spec = ModelSpec.from_dict(pin)
  peer = dict(protocol=3, backend='ort', device='ane-Apple-M1', loaded=spec.sha256)
  client = Mock()
  client.state.return_value = {'loaded': spec.sha256}
  client.ensure_engine.return_value = replace(spec, extra_inputs=())
  with pytest.raises(ValueError, match='contract mismatch'):
    use_resident(client, peer, pin, 'usb')
  assert client.spec is None


def test_jetlink_only_profile_never_uses_usb_or_downloads_from_carrot(monkeypatch, tmp_path):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  monkeypatch.setattr(sunny_models, 'prepare_catalog_model', lambda *a: pytest.fail('unexpected preparation'))
  boot = ['one']
  monkeypatch.setattr(sunny_models.library, 'boot_id', lambda: boot[0])
  sunny_models.freeze_boot()
  row = next(r for r in sunny_models.jetlink_registry() if sunny_models.jetlink_only(r['id']))
  chosen = dict(small='cd210', large=row['id'], primary='jetlink')
  expected = dict(sunny_models.selection(), mode='stock')
  assert sunny_models.valid_park_profile(chosen)
  assert not sunny_models.valid_park_profile(dict(chosen, primary='auto'))
  sunny_models.verify_park_profile(chosen)
  sunny_models.save_park_profile(chosen, expected, lambda: True)
  assert sunny_models.drive_selection() is None
  boot[0] = 'two'
  sunny_models.freeze_boot()
  assert sunny_models.drive_selection() == chosen
  assert not sunny_models.use_legacy_external()


def test_lat2v3_mac_matches_the_published_jetlink_export_only():
  sha = 'eaa9ced0ec733f4cb79b105ff5ac8c02f6fa87d86c5ad69734c36dbc94c76f2c'
  original_r3 = '346bbacddbf466d11821a3c315871ab4b5a62b78791f06690a0f4506705027b2'
  key = 'jetlink-' + sha
  chosen = dict(small='cd210', large=key, primary='jetlink')
  assert sunny_models.valid_park_profile(chosen)
  assert not sunny_models.valid_park_profile(dict(chosen, primary='auto'))
  assert not sunny_models.available('small', key)
  pin = sunny_models.jetlink_spec(chosen)
  spec = validate_model_spec(ModelSpec.from_dict(pin))
  assert (spec.sha256, spec.nbytes) == (sha, 768835510)
  assert spec.checkpoint.endswith('lat2v-3-edge-two-front-offline-r3-fp32compute-jetlink-u8-v1')
  assert spec.output_slices['action'] == slice(2062, 2066)
  assert spec.stateful and spec.input_shapes['new_img'] == (2, 6, 128, 256)
  assert not spec.extra_inputs and 'nav_map' not in spec.input_shapes
  peer = dict(protocol=3, backend='ort', device='coreml-Apple_M4', loaded=sha)
  client = Mock()
  with pytest.raises(PreparationDeferred):
    use_resident(client, dict(peer, loaded=original_r3), pin, 'usb')
  client.ensure_engine.assert_not_called()
  client.state.return_value = {'loaded': sha}
  client.ensure_engine.return_value = spec
  assert use_resident(client, peer, pin, 'usb') == spec
  client.ensure_engine.assert_called_once_with(sha, 0, frame_skip=4, build_timeout=5)
