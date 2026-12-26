"""Boot selection, worker fault isolation and model identity, without vehicle access."""
from types import SimpleNamespace
import sys
from unittest.mock import Mock
import zipfile

import numpy as np
import pytest

from openpilot.common import big_model_catalog as library, internal_models, openpilot10_models as op10, sunny_models as choices
from openpilot.selfdrive.modeld import big_model, internal_model_warmup, sunny_runner
from openpilot.selfdrive.modeld.driving_selection import DrivePlan, SelectedModel, set_speed_context
from openpilot.selfdrive.modeld.tests.test_driving_contract import sunny_output

CAMERA = SimpleNamespace(width=1928, height=1208)


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  monkeypatch.setattr(choices, 'STATUS', tmp_path / 'heartbeat')
  monkeypatch.setattr(library, 'boot_id', lambda: 'boot-1')
  monkeypatch.setitem(sys.modules, 'openpilot.common.swaglog', SimpleNamespace(cloudlog=Mock()))
  monkeypatch.setattr(choices.urllib.request, 'urlopen', lambda *a, **kw: pytest.fail('network used in modeld'))


def boot(small=op10.SCARAB, big=op10.SPRINGBOK, primary='auto', mode='drive'):
  library.atomic_json(choices.directory() / 'selection.json', dict(small=small, big=big, primary=primary, mode=mode))
  choices.freeze_boot()
  library.freeze_boot()
  return DrivePlan()


@pytest.mark.parametrize('mode', ['stock', None, 'observer'])
def test_observer_choices_cannot_be_promoted(mode):
  plan = boot(primary='internal', mode=mode)
  assert plan.small == 'cd210' and plan.legacy and plan.jetlink
  assert plan.external_path(lambda: 'stock cache') == 'stock cache'


def test_enable_requires_current_whole_profile_and_is_sticky():
  chosen = {**choices.selection(), 'mode': 'stock'}
  with pytest.raises(ValueError):
    choices.choose('mode', 'drive', lambda: True, expected='stock')
  choices.choose('primary', 'internal', lambda: True)
  with pytest.raises(ValueError):
    choices.choose('mode', 'drive', lambda: True, expected=chosen)
  chosen['primary'] = 'internal'
  choices.choose('mode', 'drive', lambda: True, expected=chosen)
  with pytest.raises(ValueError):
    choices.choose('primary', 'auto', lambda: True)
  library.select('flip-flop')
  choices.freeze_boot()
  assert choices.drive_selection() == {k: chosen[k] for k in ('small', 'large', 'primary')}


@pytest.mark.parametrize('small,big,primary', [(op10.SPRINGBOK, op10.SCARAB, 'auto'), ('unknown', 'n16', 'auto'),
                                              ('cd210', 'unknown', 'auto'), ('cd210', 'n16', 'oops')])
def test_corrupt_selection_never_arms(small, big, primary):
  assert boot(small, big, primary).profile is None


def test_internal_never_uses_legacy_or_jetlink():
  plan = boot(primary='internal')
  assert plan.internal_only and not plan.legacy and not plan.jetlink and plan.sunny_big is None
  assert plan.external_path(lambda: pytest.fail('stale legacy lookup')) is None and not plan.external_ready(None)


def test_sunny_never_reuses_old_egpu_path_or_single_camera():
  plan = boot()
  assert not plan.jetlink and plan.external_path(lambda: pytest.fail('legacy cache')) is None
  assert not plan.external_ready(None)
  choices.model_file(op10.SPRINGBOK).touch()
  assert plan.external_ready(None)
  with pytest.raises(ValueError, match='synchronized'):
    plan.load_big(CAMERA, False)


@pytest.mark.parametrize('requested', [False, True])
def test_auto_springbock_matches_boot_graph(monkeypatch, requested):
  from openpilot.selfdrive.modeld.parallax import PARALLAX_SHA
  monkeypatch.setattr(library, 'parallax_requested', lambda: requested)
  plan = boot(big='springbock')
  assert plan.profile['primary'] == 'auto' and plan.legacy and plan.jetlink
  stock = library.model_spec('springbock')['sha256']
  assert stock != PARALLAX_SHA
  assert plan.jetlink_sha == (PARALLAX_SHA if requested else stock)
  monkeypatch.setattr(library, 'parallax_requested', lambda: not requested)
  assert DrivePlan().jetlink_sha == plan.jetlink_sha


def test_legacy_uses_matching_production_manifest_only(monkeypatch):
  plan = boot(big='light-speed')
  assert plan.legacy and plan.jetlink and plan.jetlink_sha == library.model_spec('light-speed')['sha256']
  monkeypatch.setattr(big_model, 'selected_manifest', lambda: choices.legacy_model('n16'))
  assert plan.external_path(lambda: 'legacy') is None
  monkeypatch.setattr(big_model, 'selected_manifest', lambda: choices.legacy_model('light-speed'))
  assert plan.external_path(lambda: 'approved') == 'approved'
  joined = SimpleNamespace(active=True, spec=SimpleNamespace(sha256=plan.jetlink_sha))
  assert plan.source(joined, None) == 'light-speed'


def test_dual_failure_waits_for_fresh_camera_and_reports_actual_source(monkeypatch):
  plan = boot()
  warm, constructor = Mock(), Mock()
  stock = constructor.return_value
  monkeypatch.setattr(internal_model_warmup, 'warm_internal_model_from_camera', warm)
  large, small = Mock(), Mock()
  monkeypatch.setattr(sunny_runner, 'SunnyModelState', Mock(side_effect=[large, small]))
  external = plan.load_big(CAMERA, True)
  internal = plan.load_small(CAMERA, True, True, constructor)
  assert [call.args[-1] for call in sunny_runner.SunnyModelState.call_args_list] == [op10.SPRINGBOK, op10.SCARAB]
  constructor.assert_called_once_with(1928, 1208, False, enable_shadow=False)
  warm.assert_called_once_with(stock, CAMERA)
  large.run.side_effect = TimeoutError()
  with pytest.raises(TimeoutError):
    external.run({}, {}, {}, False)
  large.close.assert_called_once()
  assert choices.drive_status()['state'] == 'loading'
  small.run.return_value = sunny_output(55)
  assert internal.run({}, {}, {}, False) is small.run.return_value
  plan.published(plan.source(internal, internal), True)
  assert choices.drive_status()['id'] == op10.SCARAB and choices.drive_status()['state'] == 'fallback'
  small.run.return_value['plan'][0, 0, 0] = np.nan
  assert internal.run({}, {}, {}, False) is None
  stock.run.assert_not_called()
  small.close.assert_called_once()
  assert internal.run({'frame': 42}, {}, {}, False) is stock.run.return_value
  stock.run.assert_called_once_with({'frame': 42}, {}, {}, False)
  plan.published(plan.source(internal, internal), True)
  assert choices.drive_status()['id'] == 'cd210'


def test_single_camera_falls_back_to_warmed_stock(monkeypatch):
  plan = boot(primary='internal')
  warm, stock = Mock(), Mock()
  monkeypatch.setattr(internal_model_warmup, 'warm_internal_model_from_camera', warm)
  model = plan.load_small(CAMERA, False, False, stock)
  assert model is stock.return_value
  warm.assert_called_once_with(model, CAMERA)


def test_no_output_during_projection_wait_and_fault_on_reset():
  worker, stock = Mock(), Mock()
  worker.run.return_value = None
  model = SelectedModel(worker, op10.SCARAB, stock)
  assert model.run({}, {}, {}, False) is None and model.model is worker
  worker.reset.side_effect = TimeoutError()
  model.reset()
  assert model.model is stock and model.key == 'cd210'
  worker.close.assert_called_once()
  stock.run.assert_not_called()


def test_local_compiled_accepts_only_this_boot_and_digest(monkeypatch):
  boot('rebel', primary='internal')
  path = internal_models.artifact('rebel', '.pkl')
  path.parent.mkdir(parents=True)
  path.with_suffix('.pkl.chunkmanifest').write_text('2')
  path.with_suffix('.pkl.chunk01of02').write_bytes(b'one')
  path.with_suffix('.pkl.chunk02of02').write_bytes(b'two')
  monkeypatch.setattr(internal_models, 'compile_verified', lambda key: path)
  choices.prepare_internal()
  assert choices.compiled_internal('rebel') == path
  path.with_suffix('.pkl.chunk01of02').write_bytes(b'bad')
  with pytest.raises(ValueError):
    choices.compiled_internal('rebel')
  path.with_suffix('.pkl.chunk01of02').write_bytes(b'one')
  monkeypatch.setattr(library, 'boot_id', lambda: 'other')
  with pytest.raises(ValueError):
    choices.compiled_internal('rebel')


@pytest.mark.parametrize('enabled, width, radar', [(1, 162, True), (0, 162, False), (1, 1, False)])
def test_uses_planner_radar_mode(enabled, width, radar):
  model = SelectedModel(SimpleNamespace(speed_width=width), 'speed')
  set_speed_context((model, model), SimpleNamespace(brand='hyundai', radarUnavailable=False),
                    SimpleNamespace(get_int=lambda _: enabled), list)
  assert ('liveTracks' in model.speed_sm) is radar and model.vision_only is not radar


def test_no_stale_status_or_unverified_running_badge(monkeypatch):
  plan = boot(primary='internal')
  plan.published(op10.SCARAB, False)
  assert choices.drive_status()['state'] == 'loading'
  plan.published(op10.SCARAB, True)
  assert choices.drive_status() == dict(state='running', id=op10.SCARAB, reason='')
  data = library.read_json(choices.STATUS)
  library.atomic_json(choices.STATUS, {**data, 'at': data['at'] - 4})
  assert not choices.drive_status()
  library.atomic_json(choices.STATUS, {**data, 'pid': 0})
  assert not choices.drive_status()
  library.atomic_json(choices.STATUS, {**data, 'boot': 'other'})
  assert not choices.drive_status()
  monkeypatch.setattr(library, 'atomic_json', Mock(side_effect=OSError()))
  plan.published('cd210', True)


def test_worker_refuses_modified_runtime(tmp_path, monkeypatch):
  ref = choices.RUNTIME_REF
  archive = choices.directory() / (ref + '.zip')
  module = choices.runtime() / 'tinygrad/__init__.py'
  module.parent.mkdir(parents=True)
  module.write_bytes(b'pinned')
  with zipfile.ZipFile(archive, 'w') as package:
    package.writestr('tinygrad-' + ref + '/tinygrad/__init__.py', b'pinned')
  monkeypatch.setattr(choices, 'RUNTIME_SHA', choices.digest(archive))
  choices.verify_runtime()
  bad = module.with_name('bad.py')
  bad.touch()
  with pytest.raises(ValueError, match='Unexpected'):
    choices.verify_runtime()
  bad.unlink()
  module.write_bytes(b'edited')
  with pytest.raises(ValueError, match='Modified'):
    choices.verify_runtime()


@pytest.mark.parametrize('key', list(choices.jetlink_models()), ids=[r['name'] for r in choices.jetlink_models().values()])
def test_jetlink_owns_neither_legacy_nor_tony_usb_and_falls_back_on_selected_small(key):
  plan = boot(big=key, primary='jetlink')
  assert library.jetlink_enabled() and not library.legacy_external_enabled()
  assert plan.jetlink and not plan.legacy and plan.sunny_big is None
  assert plan.jetlink_sha == choices.jetlink_spec(plan.profile)['sha256']
  assert plan.external_path(lambda: pytest.fail('unexpected eGPU artifact lookup')) is None
  internal = SelectedModel(Mock(), op10.SCARAB)
  plan.published(plan.source(internal, internal), True)
  assert choices.drive_status()['id'] == op10.SCARAB and choices.drive_status()['state'] == 'fallback'
  peer_model = SimpleNamespace(active=True, spec=SimpleNamespace(sha256=plan.jetlink_sha))
  plan.published(plan.source(peer_model, internal), True)
  assert choices.drive_status()['id'] == key and choices.drive_status()['state'] == 'running'


def test_unmapped_jetlink_selection_cannot_be_armed():
  library.atomic_json(choices.directory() / 'selection.json',
                      dict(small=op10.SCARAB, big='n16', primary='jetlink', mode='stock'))
  expected = {**choices.selection(), 'mode': 'stock'}
  with pytest.raises(ValueError, match='does not support this transport'):
    choices.choose('mode', 'drive', lambda: True, expected=expected)
  assert not choices.driving_enabled()
