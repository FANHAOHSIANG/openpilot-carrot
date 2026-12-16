import ast
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed


def model(yaws, times=(0., .5, 1.), speed=15.):
  return NS(position=NS(t=times), velocity=NS(x=[speed]*len(times)), orientationRate=NS(z=yaws))


@pytest.mark.parametrize('direction', [-1, 1])
def test_bend_entry_exit_and_no_double_count_on_radar_clock(direction):
  curve = CurveSpeed(.05)
  bend, straight = model([direction*.2]*3), model([0.]*3)
  stamp = 1_000_000_000
  for i in range(20):
    stamp += 50_000_000
    target = curve.update(bend, 0., stamp, stamp, True)
    assert target == pytest.approx(-.025*(i+1))
    assert curve.update(bend, 0., stamp, stamp+25_000_000, True) == target
  for i in range(20):
    stamp += 50_000_000
    assert curve.update(straight, 0., stamp, stamp, True) == pytest.approx(-.5+.025*(i+1))


def test_bank_sustained_preview_and_horizon():
  curve, stamp = CurveSpeed(.05), 1_000_000_000
  def run(scene, roll=0.):
    curve.reset()
    return curve.update(scene, roll, stamp, stamp, True)
  assert run(model([0., .16, .16])) < 0.
  assert run(model([0., .16, 0.])) == 0.
  assert run(model([.2]*3), roll=.14) == 0.
  assert run(model([0.]*3), roll=.4) == 0.
  assert run(model([0., 0., .3], times=(0., 5., 6.))) == 0.


def test_invalid_and_driver_veto_clear_history():
  curve, stamp = CurveSpeed(.05), 1_000_000_000
  bend = model([.2]*3)
  assert curve.update(bend, 0., stamp, stamp, True) < 0.
  assert curve.update(bend, 0., stamp, stamp, False) == 0.
  for invalid in (model([.2]), model([float('nan')]*3), model([.2]*3, times=(.0, .5, .25))):
    assert curve.update(invalid, 0., stamp, stamp, True) == 0.
  assert curve.update(bend, 0., stamp, stamp+200_000_001, True) == 0.


@pytest.mark.parametrize('current_target,pedal,valid,want,source', [
  (1., None, True, -.025, 'e2e'), (-1.5, None, True, -1.5, 'lead0'),
  (1., 'gasPressed', True, 1., 'lead0'), (1., 'brakePressed', True, 1., 'lead0'),
  (1., None, False, 1., 'lead0')])
def test_planner_arbitrates_curve_against_existing_targets(current_target, pedal, valid, want, source):
  # Exercise the actual arbitration between MPC/E2E selection and the coasting controller.
  planner = Path(__file__).parents[1] / 'lib/longitudinal_planner.py'
  tree = ast.parse(planner.read_text())
  update = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'update')
  start = next(i for i, n in enumerate(update.body) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == 'curve_enabled')
  stop = next(i for i, n in enumerate(update.body) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == 'self.output_a_target_base')
  code = compile(ast.Module(body=update.body[start:stop], type_ignores=[]), str(planner), 'exec')
  class Messages(dict):
    def all_checks(self, services):
      return valid
  sm = Messages(modelV2=model([.2]*3), liveParameters=NS(roll=0.), carControl=NS(longActive=True),
                selfdriveState=NS(enabled=True), carState=NS(gasPressed=pedal == 'gasPressed', brakePressed=pedal == 'brakePressed'))
  state = NS(CP=NS(openpilotLongitudinalControl=True), scene_curve=CurveSpeed(.05), mpc=NS(source='lead0'), dt=.05)
  env = dict(self=state, np=np, sm=sm, time=NS(monotonic_ns=lambda: 1_000_000_000), model_stamp=1_000_000_000,
             reset_state=False, force_slow_decel=False, v_ego=15., v_cruise=13., output_a_target_e2e=0., ACCEL_MIN=-3.5,
             output_a_target=current_target, output_v_target_now=13.5, coasting_turn_blocked=False)
  exec(code, env)
  assert env['output_a_target'] == pytest.approx(want)
  assert state.mpc.source == source
  assert env['output_v_target_now'] == (13. if source == 'e2e' else 13.5)
  assert env['coasting_turn_blocked'] == (valid and pedal is None)
