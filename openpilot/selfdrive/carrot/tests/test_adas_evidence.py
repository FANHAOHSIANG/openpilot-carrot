from types import SimpleNamespace as S

from openpilot.selfdrive.carrot.adas_evidence import firmware_report, log_report

def cp(ecu="adas", address=0x730, version=b"NE ADAS", brand="hyundai"):
  return S(brand=brand, carFingerprint="HYUNDAI_IONIQ_5", carFw=[
    S(ecu=ecu, address=address, fwVersion=version, bus=0, responseAddress=0x738)])

def test_firmware_requires_address_type_brand_and_payload():
  assert firmware_report(cp())["verdict"] == "firmware_recorded"
  assert firmware_report(cp(ecu="fwdCamera"))["verdict"] == "unknown"
  assert firmware_report(cp(address=0x738))["verdict"] == "unknown"
  assert firmware_report(cp(version=b""))["verdict"] == "unknown"
  assert firmware_report(cp(brand="toyota"))["verdict"] == "unknown"
  assert firmware_report(S(brand="hyundai", carFingerprint="x", carFw=[]))["verdict"] == "unknown"

def test_rx_tx_and_echo_remain_separate():
  def event(kind, src):
    return S(which=lambda: kind, **{kind: [S(address=0x160, src=src)]})
  r = log_report([event("can", 0), event("can", 128), event("sendcan", 0)])
  assert {x["source_kind"] for x in r["frames"]} == {"rx_candidate", "flagged_or_echo", "tx_requested"}
  assert r["firmware_reports"] == []
  assert r["event_counts"] == {"can": 2, "sendcan": 1}
