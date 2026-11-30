import json
import unittest
from openpilot.selfdrive.carrot.hkg_observation_status import public_status

def packet(**kwargs):
  raw = dict(version=1, control="torque", enabled=True, monotonic=100., fingerprint="private",
             stats={"samples":3}, current={"reason":"demand","requested":12,"command":10,"base":270,"ceiling":270,"angleRate":None,"private":"redact"})
  raw.update(kwargs)
  return raw

class HkgStatus(unittest.TestCase):
  def test_fresh_and_redacted(self):
    out=public_status(json.dumps(packet()),101.,True)
    self.assertTrue(out["recording"])
    self.assertEqual(out["samples"],3)
    self.assertNotIn("fingerprint",out)
    self.assertNotIn("private",out["current"])
    self.assertEqual(out["scope"],"observe_only")
  def test_stale_and_off(self):
    self.assertFalse(public_status(packet(),104.,True)["recording"])
    self.assertFalse(public_status(packet(),99.,True)["recording"])
    self.assertFalse(public_status(packet(),100.,False)["recording"])
  def test_bad(self):
    for raw in (None, "bad", packet(enabled=False), packet(stats={"samples":True}), packet(current={"reason":"demand","command":float("nan")})):
      self.assertFalse(public_status(raw,101.,True)["recording"])
