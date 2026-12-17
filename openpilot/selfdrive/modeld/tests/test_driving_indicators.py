"""Check the shared C3/mici HUD state without opening graphics or IPC."""
import ast
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from openpilot.common import big_model_catalog, jetlink_status, sunny_models


@pytest.fixture
def indicators(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  source = Path(__file__).parents[2] / 'ui/ui_state.py'
  tree = ast.parse(source.read_text())
  method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'update_params')
  flags = {'UsbGpuPresent'}
  params = SimpleNamespace(get=lambda _: None, get_bool=flags.__contains__, get_int=lambda _: 0)
  state = SimpleNamespace(params=params, _legacy_external=None)
  reads = []

  def read(key, value):
    reads.append(key)
    return value

  monkeypatch.setattr(jetlink_status, 'badge', lambda: read('jetlink', 'jetlink'))
  namespace = {
    'time': time, 'jetlink_enabled': big_model_catalog.jetlink_enabled, 'legacy_external_enabled': lambda: read('owner', big_model_catalog.legacy_external_enabled()),
    'active_usbgpu_compiled_path': lambda: read('compiled', None), 'usbgpu_compile_pending': lambda: read('pending', True),
    'delivery_badge': lambda value: value, 'read_big_model_status': lambda _: read('delivery', 'delivery'), 'model_cache_dir': lambda: tmp_path,
    'recovery_badge': lambda value: value, 'read_egpu_recovery': lambda: read('recovery', 'recovery'),
  }
  exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), namespace)
  return state, flags, reads, lambda: namespace['update_params'](state)


@pytest.mark.parametrize('primary,large', [('internal', 'n16'), ('auto', sunny_models.ETCW)])
def test_nonlegacy_ignores_unrelated_cache_and_badges(indicators, primary, large):
  state, flags, reads, update = indicators
  big_model_catalog.atomic_json(sunny_models.directory() / 'selection.json',
                                {'mode': 'drive', 'small': 'cd210', 'big': large, 'primary': primary})
  sunny_models.freeze_boot()
  flags.add('UsbGpuLoading')
  update()
  assert state.usbgpu_present and state.usbgpu_loading and not state.usbgpu_active
  assert not state.usbgpu_compile_pending and not state.usbgpu_compiled
  assert state.usbgpu_delivery_badge is state.usbgpu_recovery_badge is state.jetlink_badge is None

  flags.remove('UsbGpuLoading')
  flags.add('UsbGpuActive')
  update()
  assert state.usbgpu_active and state.usbgpu_compiled and not state.usbgpu_compile_pending
  flags.remove('UsbGpuActive')
  flags.add('UsbGpuStartupFailed')
  update()
  assert state.usbgpu_startup_failed and not state.usbgpu_active and not state.usbgpu_compiled
  assert reads == ['owner']


def test_stock_keeps_delivery_compile_and_recovery_indicators(indicators):
  state, _, reads, update = indicators
  sunny_models.freeze_boot()
  update()
  assert state.usbgpu_compile_pending and not state.usbgpu_compiled
  assert (state.usbgpu_delivery_badge, state.usbgpu_recovery_badge, state.jetlink_badge) == ('delivery', 'recovery', 'jetlink')
  assert reads.count('owner') == 1


def test_broken_catalog_keeps_modeld_flags_visible(indicators, monkeypatch):
  state, flags, reads, update = indicators

  def missing():
    raise FileNotFoundError

  monkeypatch.setattr(big_model_catalog, 'legacy_external_enabled', missing)
  flags.add('UsbGpuActive')
  update()
  assert state.usbgpu_active and not state.usbgpu_compile_pending and not reads
