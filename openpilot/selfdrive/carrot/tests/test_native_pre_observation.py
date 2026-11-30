import unittest
from openpilot.selfdrive.carrot.native_pre_observation import native_pre_observation

def record(**kwargs):
  sample = dict(schema=1, control_input=False, scope="observation_only", generated_at_ms=1000,
                output_kph=90, target_kph=60, raw_limit_kph=110, remaining_distance_m=480,
                route_generation=9, transition_type="MainlineToRamp")
  sample.update(kwargs)
  return dict(present=True, sent_at_ms=1100, received_mono_ns=1_000_000_000,
              value={"native_pre_observation": sample})

class NativePreTests(unittest.TestCase):
  def test_valid(self):
    r = native_pre_observation(record(), 1_100_000_000)
    self.assertTrue(r["nativePreObserved"])
    self.assertEqual((r["nativePreOutputKph"], r["nativePreTargetKph"], r["nativePreRawLimitKph"], r["nativePreRemainingM"]), (90,60,110,480))
  def test_missing(self):
    self.assertFalse(native_pre_observation({}, 1_100_000_000)["nativePreObserved"])
  def test_expired(self):
    self.assertFalse(native_pre_observation(record(), 2_900_000_000)["nativePreObserved"])
  def test_future(self):
    self.assertFalse(native_pre_observation(record(generated_at_ms=1101), 1_100_000_000)["nativePreObserved"])
  def test_scope(self):
    for kwargs in (dict(control_input=True), dict(scope="control"), dict(schema=2)):
      self.assertFalse(native_pre_observation(record(**kwargs), 1_100_000_000)["nativePreObserved"])
  def test_invalid(self):
    for kwargs in (dict(raw_limit_kph=True), dict(output_kph=251), dict(target_kph=999), dict(remaining_distance_m=-1), dict(route_generation=-1), dict(transition_type="unknown")):
      self.assertFalse(native_pre_observation(record(**kwargs), 1_100_000_000)["nativePreObserved"])
  def test_old_sender(self):
    self.assertFalse(native_pre_observation(dict(present=True,value={"pre_adjust":{"target_kph":60}}),1_100_000_000)["nativePreObserved"])
if __name__ == "__main__":
  unittest.main()
