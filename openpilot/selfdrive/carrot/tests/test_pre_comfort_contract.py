"""Contract tests; these do not exercise real vehicle control."""
import unittest
from openpilot.selfdrive.carrot.pre_comfort_contract import preview_arbitration, road_class


class PreComfortContractTests(unittest.TestCase):
  def test_unknown_cap_keeps_original(self):
    self.assertEqual(preview_arbitration(90, 98, None, 110)["preview_kph"], 90)

  def test_mandatory_cap_takes_priority(self):
    self.assertEqual(preview_arbitration(90, 98, 65, 110)["preview_kph"], 65)

  def test_other_cap_takes_priority(self):
    self.assertEqual(preview_arbitration(90, 98, 100, 36)["preview_kph"], 36)

  def test_comfort_preview_when_lower(self):
    self.assertEqual(preview_arbitration(100, 95, 110, 110)["preview_kph"], 95)

  def test_invalid_values(self):
    self.assertIsNone(preview_arbitration(float("nan"), 98, 90, 110))
    self.assertEqual(preview_arbitration(90, 98, True, 110)["preview_kph"], 90)
    self.assertEqual(preview_arbitration(90, None, 100, 110)["preview_kph"], 90)

  def test_never_control(self):
    self.assertFalse(preview_arbitration(90, 98, 100, 110)["control_usable"])

  def test_road_threshold(self):
    for v in (60, 80, 85):
      self.assertEqual(road_class(v), "ordinary")
    for v in (86, 90, 110):
      self.assertEqual(road_class(v), "highway")
    for v in (None, True, 0, 250):
      self.assertEqual(road_class(v), "unknown")


if __name__ == "__main__":
  unittest.main()
