"""Exercise the vehicle launcher's frozen selection without starting device services."""
import ast
from contextlib import nullcontext
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from openpilot.common import big_model_catalog as library, sunny_models as models

ROOT = library.ROOT
MANAGER = ROOT / 'openpilot/system/manager'


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  library.select('light-speed')


def save(mode='drive', primary='auto', big='flip-flop'):
  library.atomic_json(models.directory() / 'selection.json',
                      {'mode': mode, 'primary': primary, 'small': 'cd210', 'big': big})


def test_override_is_boot_scoped_and_restores_original_preference(monkeypatch):
  save()
  models.freeze_boot()
  save('stock')  # A Web edit between freezes only applies next boot.
  assert library.freeze_boot() == 'flip-flop'
  assert library.preferences()['selected'] == 'light-speed'
  models.freeze_boot()
  assert library.freeze_boot() == 'flip-flop'
  monkeypatch.setattr(library, 'boot_id', lambda: 'new-boot')
  models.freeze_boot()
  assert library.freeze_boot() == 'light-speed'
  assert models.drive_selection() is None and library.legacy_external_enabled()


def test_never_overwrite_a_valid_legacy_boot_on_same_boot_upgrade():
  assert library.freeze_boot() == 'light-speed'
  save()
  models.freeze_boot()
  assert library.freeze_boot() == 'light-speed'
  assert not library.legacy_external_enabled()


@pytest.mark.parametrize('failure', ['module', 'catalog'])
def test_missing_selector_preserves_stock_when_freezing(monkeypatch, failure):
  save()
  models.freeze_boot()
  if failure == 'module':
    monkeypatch.setattr(library, '_selector', lambda: None)
  else:
    def missing():
      raise FileNotFoundError
    monkeypatch.setattr(models, 'catalog', missing)
  assert library.freeze_boot() == 'light-speed'
  assert library.legacy_external_enabled()


def check_optional_backends(legacy, jetlink):
  # Run the real build entry point with compiler calls replaced by probes.
  build = MANAGER / 'build.py'
  entry = ast.parse(build.read_text()).body[-1]
  events = []
  context = {'__name__': '__main__', 'Spinner': lambda: nullcontext(SimpleNamespace(update_progress=lambda *args: None)), 'AGNOS': True,
             'get_build_metadata': lambda: SimpleNamespace(openpilot=SimpleNamespace(is_dirty=False)),
             'build': lambda *args, **kwargs: events.append('base'),
             'build_usbgpu_model': lambda *args: events.append('external')}
  exec(compile(ast.Module(body=[entry], type_ignores=[]), str(build), 'exec'), context)
  assert events == (['base', 'external'] if legacy else ['base'])

  config = MANAGER / 'process_config.py'
  tree = ast.parse(config.read_text())
  proc = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and node.args
              and isinstance(node.args[0], ast.Constant) and node.args[0].value == 'jetlinkd')
  enabled = next(kw.value for kw in proc.keywords if kw.arg == 'enabled')
  assert eval(compile(ast.Expression(enabled), str(config), 'eval'),
              {'TICI': True, 'jetlink_enabled': library.jetlink_enabled}) is jetlink


@pytest.mark.parametrize('mode,primary,big,legacy,jetlink,effective', [
  ('stock', 'internal', models.ETCW, True, True, 'light-speed'),
  ('drive', 'auto', 'flip-flop', True, True, 'flip-flop'),
  ('drive', 'auto', models.ETCW, False, False, 'light-speed'),
  ('drive', 'internal', 'flip-flop', False, False, 'light-speed'),
  ('drive', 'internal', models.ETCW, False, False, 'light-speed'),
  ('drive', 'jetlink', models.JETLINK_CINQUE_V3, False, True, 'light-speed'),
])
def test_launcher_build_and_jetlink_agree(tmp_path, mode, primary, big, legacy, jetlink, effective):
  if not (bash := shutil.which('bash')):
    pytest.skip('Vehicle launcher uses bash')
  save(mode, primary, big)
  source = (ROOT / 'launch_chffrplus.sh').read_text()
  functions = source[source.index('function prepare_big_model_if_needed'):source.index('function invalidate_native_build_if_needed')]
  launch = source[source.index('function launch {'):]
  freeze_start = launch.index('  python3 -m openpilot.common.sunny_models')
  freeze_end = launch.index('  # Export in the parent')
  freeze = launch[freeze_start:freeze_end]
  assert launch.index('bash "$DIR/scripts/ensure_params_build.sh"') < freeze_start < freeze_end < launch.index('  start_carrot_web')
  assert launch.index('  start_carrot_web') < launch.index('  prepare_big_model_if_needed') < launch.index('run_startup_command ./build.py')
  assert launch.index('run_startup_command ./build.py') < launch.index('--prepare-internal') < launch.index('run_startup_command start_manager')
  # Stub hardware detection and background updater probes. The real freeze
  # commands run in separate interpreters and read the temporary catalog.
  script = functions + '''
set -eu
flock() { shift; "$@"; }
python3() {
  if [[ "$*" == *usbgpu_present* ]]; then touch probed; return 1; fi
  command python3 "$@"
}
pgrep() { touch updater; return 0; }
boot() {
''' + freeze + '''
  prepare_big_model_if_needed
  start_big_model_update
}
boot
'''
  env = {**os.environ, 'PYTHONPATH': str(ROOT) + os.pathsep + os.getenv('PYTHONPATH', '')}
  subprocess.run([bash, '-c', script], cwd=tmp_path, env=env, check=True, timeout=10)
  assert library.effective_id() == effective
  assert (tmp_path / 'probed').exists() is legacy
  assert (tmp_path / 'updater').exists() is legacy
  check_optional_backends(legacy, jetlink)


@pytest.mark.parametrize('prep_rc,params_rc', [(0, 0), (1, 0), (0, 1), (1, 1)])
def test_internal_build_can_fall_back_but_params_must_pass(prep_rc, params_rc):
  if not (bash := shutil.which('bash')):
    pytest.skip('Vehicle launcher uses bash')
  source = (ROOT / 'launch_chffrplus.sh').read_text()
  launch = source[source.index('function launch {'):]
  tail = launch[launch.index('  finish_build_marker\n'):launch.index('  # Also release')]
  script = f'''
set -eu
DIR=/mock
finish_build_marker() {{ :; }}
python3() {{
  if [[ "$*" == *--prepare-internal* ]]; then echo internal; return {prep_rc}; fi
  [[ "$*" == *params_check.py ]] || exit 2
  echo params
  return {params_rc}
}}
run_startup_command() {{ "$@"; }}
show_startup_failure() {{ echo failure; exit 1; }}
start_big_model_update() {{ echo update; }}
start_manager() {{ echo manager; }}
''' + tail
  result = subprocess.run([bash, '-c', script], capture_output=True, text=True, timeout=5)
  assert result.returncode == params_rc
  events = [s for s in result.stdout.splitlines() if s in ('internal', 'params', 'update', 'manager', 'failure')]
  assert events == ['internal', 'params'] + (['failure'] if params_rc else ['update', 'manager'])
