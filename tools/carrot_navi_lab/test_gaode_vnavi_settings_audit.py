from pathlib import Path
import json
import unittest

from gaode_vnavi_settings_audit import SETTINGS, audit_settings


def sample():
  meta = {"present": True, "sequence": 1}
  return {
    "schemaVersion": 1, "connected": True, "sessionId": "synthetic",
    "speed": {"meta": meta, "roadLimitValid": True, "roadLimitKph": 30,
              "sdiPresent": True, "sdiType": 1, "sdiSpeedLimitKph": 50, "sdiDistanceM": 100,
              "secondarySdiPresent": True, "secondarySdiType": 22, "secondarySdiDistanceM": 80,
              "sectionPresent": True, "sectionActive": True, "sectionSpeedLimitKph": 50,
              "sectionRemainingDistanceM": 500},
    "navigationStatus": {"meta": meta, "guidanceActive": True},
    "route": {"meta": meta, "polyline": [{"latitude": 25, "longitude": 121},
                                          {"latitude": 25.0001, "longitude": 121}]},
    "guidanceCurrent": {"meta": meta, "distanceM": 100, "turnType": 12},
    "amapExitInfo": {"meta": meta, "fieldsJson": '{"EXIT_NAME_INFO":"synthetic"}'},
  }


class SettingAudit(unittest.TestCase):
  def test_covers_every_stock_parameter_and_known_counterparts(self):
    root = Path(__file__).resolve().parents[2]
    settings = json.loads((root / "openpilot/selfdrive/carrot_settings.json").read_text())
    stock = next(g for cat in settings["menu"] if cat["id"] == "DRIVING"
                 for g in cat["groups"] if g["id"] == "VNAVI")
    names = {p for group in stock["groups"] for p in group["params"]}
    self.assertEqual(names, set(SETTINGS))
    registered = {p["name"] for p in settings["params"]}
    for info in SETTINGS.values():
      self.assertLessEqual(set(info.equivalent), registered)

  def test_fresh_candidates_never_claim_new_control(self):
    result = audit_settings(sample(), fresh=True)
    for key in ("VehicleNaviCanControl", "VehicleNaviSectionAvgControl",
                "VehicleNaviDecelCancelBump", "VehicleNaviCurveControl"):
      self.assertTrue(result[key]["observed_candidate_data"])
    self.assertTrue(all(not item["external_setting_wired"] for item in result.values()))

  def test_30_limit_is_not_school_zone(self):
    result = audit_settings(sample(), fresh=True)
    self.assertFalse(result["VehicleNaviSchoolZoneControl"]["observed_candidate_data"])

  def test_exit_name_does_not_create_ramp_or_junction(self):
    result = audit_settings(sample(), fresh=True)
    for key in ("VehicleNaviRampCurveControl", "VehicleNaviJunctionAssist", "VehicleNaviCurveMppControl"):
      self.assertFalse(result[key]["observed_candidate_data"])

  def test_stale_disconnected_or_off_route(self):
    data = sample()
    for variant, fresh in ((data, False), ({**data, "connected": False}, True),
                           ({**data, "navigationStatus": {"meta": {"present": True}, "offRoute": True}}, True),
                           ({**data, "sessionId": ""}, True)):
      self.assertTrue(all(not item["observed_candidate_data"]
                          for item in audit_settings(variant, fresh=fresh).values()))

  def test_missing_or_suspended_section(self):
    data = sample()
    data["speed"]["sectionSuspended"] = True
    self.assertFalse(audit_settings(data, fresh=True)["VehicleNaviSectionAvgControl"]["observed_candidate_data"])

  def test_missing_real_distance_does_not_create_camera_candidate(self):
    data = sample()
    data["speed"]["sdiDistanceM"] = 0
    self.assertFalse(audit_settings(data, fresh=True)["VehicleSpeedCameraControlMode"]["observed_candidate_data"])
    self.assertFalse(audit_settings(data, fresh=True)["VehicleSpeedCameraDistanceTime"]["observed_candidate_data"])


if __name__ == "__main__":
  unittest.main()
