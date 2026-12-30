"""The shared PRE slider must not change an active drive or bypass the typed registry."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from openpilot.selfdrive.carrot.server.services import params, settings


KEY = "PreSpeedGapPercent"
ROOT = Path(__file__).resolve().parents[3]


class TestPreGapSetting(unittest.TestCase):
  def setUp(self):
    self.flags = {"IsOffroad": True, "IsOnroad": False}
    self.store = Mock()
    self.store.get.side_effect = self.flags.get
    self.store.get_bool.side_effect = lambda k: self.flags.get(k, False)
    self.enter_patch = patch.multiple(params, HAS_PARAMS=True, Params=lambda: self.store)
    self.enter_patch.start()
    self.addCleanup(self.enter_patch.stop)

  def test_menu_and_registry(self):
    data = json.loads((ROOT / "selfdrive/carrot_settings.json").read_text(encoding="utf8"))
    _, by_name, _ = settings.group_index(data)
    menu = settings.build_menu_categories(data, by_name)
    slots = [(c["id"], g["id"], s["id"]) for c in menu for g in c["groups"] for s in g["sections"] if KEY in s["items"]]
    self.assertEqual(slots, [("ATC", "ATC_GENERAL", "PRE_SPEED_GAP")])
    slider = by_name[KEY]
    self.assertEqual([slider[k] for k in ("min", "max", "unit", "default")], [10, 20, 1, 20])
    self.assertEqual([slider[k] for k in ("control", "display_unit", "risk")], ["slider", "percent", "high"])
    registry = (ROOT / "common/params_keys.h").read_text(encoding="utf8")
    self.assertEqual(registry.count('{"PreSpeedGapPercent", {PERSISTENT, INT, "20"}}'), 1)

  def test_parked_typed_write(self):
    for value in (*range(10, 21), "17", "20"):
      params.set_param_value(KEY, value)
      self.store.put_int.assert_called_with(KEY, int(value))
    self.assertEqual(self.store.put_int.call_count, 13)

  def test_invalid_values(self):
    for value in (0, 9, 21, -10, 10.5, None, True, "0", "17.5", "-19", "20%", "", "abc"):
      with self.subTest(value=value), self.assertRaises(ValueError):
        params.set_param_value(KEY, value)
    self.store.put_int.assert_not_called()

  def test_offroad_only(self):
    for state in ({"IsOnroad": True}, {"IsOffroad": False}, {"IsOnroad": None}, {"IsOffroad": None},
                  {"ForceOffroad": True}, {"ForceOffroadActive": True}, {"ForceOffroadObserver": True}):
      with self.subTest(state=state), patch.dict(self.flags, state), self.assertRaises(PermissionError):
        params.set_param_value(KEY, 19)
    with patch.object(params, "HAS_PARAMS", False), self.assertRaises(PermissionError):
      params.set_param_value(KEY, 20)
    self.store.get.side_effect = OSError
    with self.assertRaises(PermissionError):
      params.set_param_value(KEY, 10)
    self.store.put_int.assert_not_called()

  def test_restore_cannot_bypass_offroad_check(self):
    self.flags.update(IsOffroad=False, IsOnroad=True)
    types = Mock()
    self.store.get_type.return_value = types.INT
    with patch.object(params, "ParamKeyType", types):
      result = params.restore_param_values_from_backup({KEY: "20"})
    self.assertEqual((result["ok_cnt"], result["fail_cnt"]), (0, 1))
    self.assertIn("offroad", result["fails"][0]["err"])
    self.store.put_int.assert_not_called()


if __name__ == "__main__":
  unittest.main()
