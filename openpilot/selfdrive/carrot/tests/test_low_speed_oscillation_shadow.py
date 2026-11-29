import math
import unittest
from openpilot.selfdrive.carrot.low_speed_oscillation_shadow import Shadow, finite, indexed_prefix


class TestShadow(unittest.TestCase):
  def test_bypass_and_reset(self):
    s = Shadow()
    self.assertEqual(s.sample(1., .001, ""), (.001, "initial"))
    self.assertEqual(s.sample(1.05, -.001, "driver_or_fault"), (-.001, "driver_or_fault"))
    self.assertEqual(s.sample(1.1, .001, ""), (.001, "initial"))

  def test_20hz_candidate(self):
    s = Shadow()
    s.sample(1., .001, "")
    out, reason = s.sample(1.05, -.001, "")
    self.assertEqual(reason, "shadow_applied")
    self.assertAlmostEqual(out, .001 + (1 - math.exp(-.5)) * -.002)

  def test_gap_and_large_change(self):
    s = Shadow()
    s.sample(1., .001, "")
    self.assertEqual(s.sample(1.2, -.001, ""), (-.001, "gap"))
    self.assertEqual(s.sample(1.25, .01, ""), (.01, "large_change"))

  def test_invalid_and_nonfinite(self):
    s = Shadow()
    self.assertEqual(s.sample(1., math.nan, ""), (None, "nonfinite"))
    self.assertIsNone(finite(math.inf))
    self.assertEqual(s.sample(1.1, .001, ""), (.001, "initial"))

  def test_turn_bypass(self):
    s = Shadow()
    s.sample(1., .001, "")
    self.assertEqual(s.sample(1.05, .002, "turn_proxy"), (.002, "turn_proxy"))

  def test_capnp_style_integer_only_list(self):
    class IntegerOnly:
      def __len__(self):
        return 20

      def __getitem__(self, index):
        if not isinstance(index, int):
          raise TypeError("integer index required")
        return index * .01

    with self.assertRaises(TypeError):
      IntegerOnly()[:17]
    self.assertEqual(indexed_prefix(IntegerOnly(), 17), [i * .01 for i in range(17)])
    self.assertEqual(indexed_prefix([], 17), [])
    self.assertEqual(indexed_prefix([.1], 17), [.1])

  def test_real_capnp_model_orientation(self):
    from openpilot.cereal import messaging
    msg = messaging.new_message("modelV2")
    msg.modelV2.orientation.z = [float(i) for i in range(33)]
    reader = msg.as_reader().modelV2.orientation.z
    self.assertEqual(indexed_prefix(reader, 17), [float(i) for i in range(17)])

  def test_no_control_publisher(self):
    import inspect
    from openpilot.selfdrive.carrot import low_speed_oscillation_shadow as mod
    source = inspect.getsource(mod)
    for forbidden in ("PubMaster(", "pub_sock(", "sendcan", "actuators.torque ="):
      self.assertNotIn(forbidden, source)


if __name__ == "__main__":
  unittest.main()
