"""Offline source-level regression; no vehicle, CAN, or actuator interfaces."""
import ast
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "openpilot/selfdrive/controls/lib/latcontrol_torque.py"


def load_tuning_block():
  tree = ast.parse(SOURCE.read_text())
  cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LatControlTorque")
  fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "update")
  block = ast.Module(body=fn.body[:2], type_ignores=[])
  return compile(block, str(SOURCE), "exec")


class FakePid:
  def __init__(self):
    self._k_p = [[0, 10], [.3, .4]]
    self._k_i = [[0], [.05]]
    self._k_d = [[0], [0.]]
    self.k_f = 1.
    self.resets = 0

  def reset(self):
    self.resets += 1


class TestRestore(unittest.TestCase):
  def setUp(self):
    self.values = {"LateralTorqueCustom": 1, "LateralTorqueAccelFactor": 2000,
                   "LateralTorqueFriction": 100, "LateralTorqueKpV": 180,
                   "LateralTorqueKiV": 20, "LateralTorqueKf": 80, "LateralTorqueKd": 3}
    pid = FakePid()
    self.original = deepcopy((pid._k_p, pid._k_i, pid._k_d, pid.k_f))
    self.obj = SimpleNamespace(frame=9, params=SimpleNamespace(get_int=self.values.get, get_float=self.values.get),
                               pid=pid, _baseline_pid_gains=deepcopy(self.original),
                               lateralTorqueCustom=0, torque_params=SimpleNamespace(),
                               latAccelFactor_default=1.8, friction_default=.12, latAccelOffset_default=.01)

  def step(self, active):
    self.obj.frame = 9
    exec(load_tuning_block(), {"deepcopy": deepcopy}, {"self": self.obj, "active": active})

  def gains(self):
    p = self.obj.pid
    return p._k_p, p._k_i, p._k_d, p.k_f

  def test_disable_restores_all_gains(self):
    self.step(False)
    self.assertEqual(self.gains(), ([[0], [1.8]], [[0], [.2]], [[0], [.03]], .8))
    self.values["LateralTorqueCustom"] = 0
    self.step(False)
    self.assertEqual(self.gains(), self.original)
    self.assertEqual(self.obj.pid.resets, 1)
    self.assertEqual(self.obj.torque_params.latAccelFactor, 1.8)
    self.assertEqual(self.obj.torque_params.friction, .12)
    self.assertEqual(self.obj.torque_params.latAccelOffset, .01)

  def test_active_disable_is_deferred(self):
    self.step(False)
    custom = deepcopy(self.gains())
    self.values["LateralTorqueCustom"] = 0
    self.step(True)
    self.assertEqual(self.gains(), custom)
    self.assertEqual(self.obj.lateralTorqueCustom, 1)
    self.assertEqual(self.obj.pid.resets, 0)
    self.step(False)
    self.assertEqual(self.gains(), self.original)

  def test_repeated_toggles_and_no_repeated_reset(self):
    for _ in range(3):
      self.values["LateralTorqueCustom"] = 1
      self.step(False)
      self.values["LateralTorqueCustom"] = 0
      self.step(False)
      self.assertEqual(self.gains(), self.original)
      self.step(False)
    self.assertEqual(self.obj.pid.resets, 3)


if __name__ == "__main__":
  unittest.main()
