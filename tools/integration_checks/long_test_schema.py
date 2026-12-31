"""Check Long Test wire compatibility locally with the capnp CLI.

Run directly to exercise stored old messages and all new union alternatives.
Pass --baseline /path/to/5bc4acaaf6 checkout for the reverse direction.
All examples are synthetic serialized values. No services or devices are used.
"""
import argparse
import base64
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]
OLD = {
  "carState": {
    "lightingStateValid": True, "lowBeamOn": True, "highBeamOn": False, "speedLimitClusterKph": 80,
    "vehicleNaviCurveDistance": 51.25, "vehicleNaviCurveRouteActive": False, "vehicleNaviCurveIsRamp": False,
    "vehicleNaviJunctionType": 2, "stockFcaFault": True, "stockFcaFaultConfirmed": False, "parallaxAutoState": 6,
  },
  "controlsState": {
    "modelCurveCenteringEnabled": True, "modelCurveCenteringDelta": 0.25, "parallaxSteeringActive": False,
    "parallaxSteeringStatusValid": True, "steeringTargetSource": "centering",
  },
  "carrotMan": {
    "externalNavigationActive": True, "atcFixedTargetKph": 55, "vehicleNaviCurveCurrentSpeed": 42,
    "vehicleNaviJunctionType": 1, "preHud": {"source": "sr", "distanceM": 800, "targetKph": 60},
    "preDiag": {"v": 1, "reason": "sample", "gapBp": 1000, "limitBp": 2000, "latchedGapBp": 65535},
  },
  "modelV2": {"nooReadout": {"present": True, "baseBefore": 0.125, "parallaxActive": False}},
  "longitudinalPlan": {"signalObservationColor": 2, "signalAssistAction": 1},
}

# capnp convert json:packed using Long Test 5bc4acaaf6, independently of the current checkout.
LEGACY = {
  "carState": "EC9QAgEAAAEVUB0OABRgA1AAAQxNQgAAAQIAAGACBgAN",
  "controlsState": "ECRQAgEAAAEGUBkHAAoCoAAKwIA+AQUABg==",
  "carrotMan": "ECxQAgEAAAFpUBAMAAkDEAEAAQxcQgAADChCAAlRBAEBUQwFAwcgAzwRARoDc3IBAQABwBf8Ay/4AAARBToAAD9zYW1wbGU=",
  "modelV2": "ECJQAgEAAAFJUAYVABkQA4EBPgAB",
  "longitudinalPlan": "ECFQAgEAAAEXUBYHABQDAgEABg==",
}

ADDED = {
  "carState": {"parallaxCrossingTrackId": 47, "kickIndicatorMaskMonoTime": "1234567890123"},
  "carrotMan": {"xSpdPostedKph": 90},
  "longitudinalPlan": {"signalFollowGreen": True},
  "modelV2": {"readyForecast": {"present": True, "sourceFrame": 51, "parkedTest": True}},
}
DEFAULTS = {
  "carState": {"parallaxCrossingTrackId": -1, "kickLaneRequest": 0, "kickIndicatorMaskMonoTime": "0"},
  "carrotMan": {"xSpdPostedKph": 0},
  "longitudinalPlan": {"signalFollowGreen": False},
}
NEW_EVENTS = {
  "carrotButtons": {"attention": [{"id": "fixture", "time": 12.5, "repeat": False}]},
  "carrotAssistant": {"speed": {"value": -1, "cancelled": "fixture"}},
  "carrotIndicator": {"mode": 2},
  "carrotKickIndicator": {"fingerprint": "fixture"},
  "carrotKick": {"ok": False, "origin": "fixture"},
  "carrotKickFeedback": {"available": False, "state": "fixture"},
  "xiaogeVision": {"leftBlindspot": True, "leftBlindspotReceivedNanos": "12345"},
  "carrotNativeSignal": {"id": "fixture", "confirmed": False},
}


def convert(root, fmt, data):
  return subprocess.run(["capnp", "convert", "-Iopendbc_repo/opendbc/car", fmt,
                         "openpilot/cereal/log.capnp", "Event"], cwd=root, input=data,
                        stdout=subprocess.PIPE, check=True).stdout


def encode(root, name, fields):
  return convert(root, "json:packed", json.dumps({name: fields}).encode())


def check(actual, expected, path):
  if isinstance(expected, dict):
    for key, value in expected.items():
      check(actual[key], value, f"{path}.{key}")
  elif isinstance(expected, list):
    for i, (item, value) in enumerate(zip(actual, expected, strict=True)):
      check(item, value, f"{path}[{i}]")
  elif actual != expected or isinstance(expected, bool) != isinstance(actual, bool):
    raise AssertionError(f"{path}: {actual!r} != {expected!r}")


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--baseline", type=Path, help="older Long Test repository root")
  parser.add_argument("--root", type=Path, default=ROOT, help="candidate repository root")
  args = parser.parse_args()
  for name, fields in OLD.items():
    legacy = base64.b64decode(LEGACY[name], validate=True)
    prior = json.loads(convert(args.root, "packed:json", legacy))[name]
    check(prior, fields | DEFAULTS.get(name, {}), name)
    if name == "modelV2" and prior.get("readyForecast", {}).get("present", False):
      raise AssertionError("an old log cannot contain a ready forecast")

    combined = fields | ADDED.get(name, {})
    wire = encode(args.root, name, combined)
    check(json.loads(convert(args.root, "packed:json", wire))[name], combined, name)
    if args.baseline:
      check(json.loads(convert(args.baseline, "packed:json", wire))[name], fields, name)
      old_wire = encode(args.baseline, name, fields)
      check(json.loads(convert(args.root, "packed:json", old_wire))[name], fields | DEFAULTS.get(name, {}), name)

  for name, fields in NEW_EVENTS.items():
    wire = encode(args.root, name, fields)
    check(json.loads(convert(args.root, "packed:json", wire))[name], fields, name)

  print(f"OK: {len(OLD)} legacy and extended messages, {len(NEW_EVENTS)} new event alternatives")
  if args.baseline:
    print("OK: old reader with new writer and new reader with old writer")


if __name__ == "__main__":
  main()
