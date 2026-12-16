from dataclasses import replace
from unittest.mock import Mock

import pytest
from jetlink.spec import ModelSpec
from openpilot.common import sunny_models
from openpilot.selfdrive.modeld.jetlink.mac import PreparationDeferred
from openpilot.selfdrive.modeld.jetlink.tony_resident import use_resident


@pytest.fixture
def pin():
  return sunny_models.jetlink_spec({'primary': 'jetlink', 'large': sunny_models.JETLINK_CINQUE_V3})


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
