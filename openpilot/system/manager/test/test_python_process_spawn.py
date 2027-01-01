"""Exercise the production PythonProcess without importing device-only services."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock  # noqa: TID251 - use pytest with stdlib call assertions

import pytest


@pytest.fixture
def factories():
  path = Path(__file__).parents[1] / 'process.py'
  tree = ast.parse(path.read_text(encoding='utf-8'))
  definition = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'PythonProcess')
  default, spawned = Mock(), Mock()
  namespace = {'ManagerProcess': type('Base', (), {'proc': None, 'shutting_down': False}),
               'Process': default, 'get_context': Mock(return_value=SimpleNamespace(Process=spawned)),
               'launcher': Mock(), 'cloudlog': Mock()}
  exec(compile(ast.Module(body=[definition], type_ignores=[]), str(path), 'exec'), namespace)
  return namespace, default, spawned


@pytest.mark.parametrize('spawn', [False, True])
def test_start_uses_selected_context_and_does_not_duplicate_child(factories, spawn):
  ns, default, spawned = factories
  process = ns['PythonProcess']('worker', 'worker.module', lambda *_: True, spawn=spawn)
  process.start()
  process.start()
  selected, unused = (spawned, default) if spawn else (default, spawned)
  selected.assert_called_once_with(name='worker', target=ns['launcher'], args=('worker.module', 'worker'))
  selected.return_value.start.assert_called_once_with()
  unused.assert_not_called()
  if spawn:
    ns['get_context'].assert_called_once_with('spawn')
  else:
    ns['get_context'].assert_not_called()


def test_deferred_and_restart_sensitive_services_select_spawn():
  path = Path(__file__).parents[1] / 'process_config.py'
  calls = [n for n in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
           if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'PythonProcess']
  selected = [n.args[0].value for n in calls if any(k.arg == 'spawn' and ast.literal_eval(k.value) for k in n.keywords)]
  assert selected == ['vasm_shadow', 'signalcolord', 'low_speed_oscillation_shadow', 'curve_centering_v2_observe', 'qcomgpsd',
                      'carrot_man', 'osmd', 'iphone_led_bridge', 'xiaoge_data', 'obdd']


@pytest.mark.parametrize('tici', [False, True])
@pytest.mark.parametrize('started,token_exists', [(False, False), (False, True), (True, False), (True, True)])
def test_led_bridge_requires_device_onroad_and_local_token(tici, started, token_exists):
  path = Path(__file__).parents[1] / 'process_config.py'
  call = next(n for n in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'PythonProcess'
              and n.args[0].value == 'iphone_led_bridge')
  isfile = Mock(return_value=token_exists)
  capture = Mock()
  namespace = {'PythonProcess': capture, 'TICI': tici, 'os': SimpleNamespace(path=SimpleNamespace(isfile=isfile))}
  eval(compile(ast.Expression(call), str(path), 'eval'), namespace)
  args, options = capture.call_args
  assert args[1] == 'openpilot.selfdrive.carrot.iphone_led_bridge'
  assert options['enabled'] == tici
  assert options['spawn'] and options['restart_if_crash']
  assert bool(args[2](started, None, None)) == (started and token_exists)
  if started:
    isfile.assert_called_once_with('/data/iphone-led/token')
  else:
    isfile.assert_not_called()


@pytest.mark.parametrize('legacy_fork', [False, True])
@pytest.mark.parametrize('service', ['carrot_man', 'qcomgpsd'])
def test_real_crash_restart_and_supervisor_responsiveness(tmp_path, legacy_fork, service):
  if legacy_fork and not hasattr(os, 'fork'):
    pytest.skip('fork comparison requires POSIX')
  probe = Path(__file__).with_name('process_lifecycle_probe.py')
  result = subprocess.run([sys.executable, str(probe), str(tmp_path), str(int(legacy_fork)), service],
                          capture_output=True, text=True, timeout=20)
  assert result.returncode == 0, result.stdout + result.stderr
  data = json.loads(result.stdout)
  assert data['pids'][0] != data['pids'][1]
  assert data['crash_exitcode'] != 0
  assert data['max_supervision_s'] < 2.0
  assert data['fork_callbacks'] == (2 if legacy_fork else 0)
  assert data['inherited_parent_state'] == [legacy_fork, legacy_fork]
  assert data['stopped']


def test_vasm_only_onroad_opted_in_ioniq5(monkeypatch):
  path = Path(__file__).parents[1] / 'process_config.py'
  tree = ast.parse(path.read_text())
  func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'vasm_observer')
  service = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == 'PythonProcess' and n.args[0].value == 'vasm_shadow')
  assert service.args[1].value == 'openpilot.selfdrive.vasm.daemon'
  assert service.args[2].id == func.name
  ns = {}
  exec('from __future__ import annotations\n' + ast.unparse(func), ns)
  opt = Mock(return_value=False)
  monkeypatch.setitem(sys.modules, 'openpilot.selfdrive.vasm', SimpleNamespace(requested=opt))
  car = SimpleNamespace(brand='hyundai', notCar=False, carFingerprint='HYUNDAI_IONIQ_5')
  observe = ns[func.name]
  assert not observe(True, None, car)
  opt.return_value = True
  assert observe(True, None, car)
  assert not observe(False, None, car)
  car.notCar = True
  assert not observe(True, None, car)
  car.notCar = False
  car.carFingerprint = 'KIA_EV6'
  assert not observe(True, None, car)
