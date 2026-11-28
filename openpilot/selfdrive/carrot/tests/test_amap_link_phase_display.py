import unittest
from openpilot.selfdrive.carrot.amap_link_phase_display import link_phase_payload

NOW = 1_000_000_000
def snapshot(raw=2):
  return {"connected":True,"items":{
    "navigation_status":{"present":True,"value":{"guidance_active":True,"off_route":False}},
    "traffic_signal":{"present":True,"sent_at_ms":2000,"source_timestamp_ms":1950,"received_mono_ns":NOW,
      "value":{"visible":True,"source":"amap_link","ui_counter":{"remain_sec":20},
        "experimental_link_phase":{"version":1,"scope":"display_preview_only","color_verified":False,
          "control_input":False,"status_raw":raw,"phase_candidate":{2:"green_candidate",4:"red_candidate"}.get(raw,"unknown"),
          "generated_at_ms":1900,"remain_sec":20}}}}}

class TestLinkPhaseDisplay(unittest.TestCase):
  def test_valid(self):
    for raw in (2,4):
      self.assertEqual(link_phase_payload(snapshot(raw),NOW)["experimentalPhaseRaw"],raw)
  def test_expired(self):
    self.assertEqual(link_phase_payload(snapshot(),NOW+900_000_000)["experimentalPhaseRaw"],-1)
  def test_unknown(self):
    self.assertEqual(link_phase_payload(snapshot(3),NOW)["experimentalPhaseRaw"],-1)
  def test_counter_mismatch(self):
    s=snapshot();s["items"]["traffic_signal"]["value"]["ui_counter"]["remain_sec"]=19
    self.assertEqual(link_phase_payload(s,NOW)["experimentalPhaseRaw"],-1)
  def test_off_route(self):
    s=snapshot();s["items"]["navigation_status"]["value"]["off_route"]=True
    self.assertEqual(link_phase_payload(s,NOW)["experimentalPhaseRaw"],-1)
  def test_no_control_flag(self):
    s=snapshot();s["items"]["traffic_signal"]["value"]["experimental_link_phase"]["control_input"]=True
    self.assertEqual(link_phase_payload(s,NOW)["experimentalPhaseRaw"],-1)
  def test_disconnected(self):
    s=snapshot();s["connected"]=False
    self.assertEqual(link_phase_payload(s,NOW)["experimentalPhaseRaw"],-1)
  def test_other_source(self):
    s=snapshot();s["items"]["traffic_signal"]["value"]["source"]="amap_auto"
    self.assertEqual(link_phase_payload(s,NOW)["experimentalPhaseRaw"],-1)
