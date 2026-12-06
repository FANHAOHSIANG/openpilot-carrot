"""Offline-only V1.5 hypothesis; not imported by controls or vehicle services.

Preserve the pinned V1 result on its original raw-curvature domain. Compare a
separate gentle-bend hypothesis against the same geometry and acceleration
bounds. Outputs are hypothetical diagnostic values, not applied commands.
Do not install this branch for driving. Full log gates and independent
closed-loop evidence are required before considering production integration.
"""
import importlib.util
import math
from bisect import bisect_right
from pathlib import Path
from types import SimpleNamespace

SOURCE = Path(__file__).resolve().parents[1] / "selfdrive/controls/lib/curve_centering.py"
spec = importlib.util.spec_from_file_location("v1_reference", SOURCE)
v1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v1)
MIN_SPEED, DEADBAND = v1.MIN_SPEED, v1.DEADBAND
MAX_ACCEL, MAX_DISPLACEMENT = v1.MAX_ACCEL, v1.MAX_DISPLACEMENT
_sample = v1._sample


def _gentle_bend_hypothesis(model, speed):
  raw = model.action.desiredCurvature
  if not (MIN_SPEED <= speed and math.isfinite(speed) and 0.0003 <= abs(raw) < 0.001):
    return 0.0
  if min(len(model.laneLines), len(model.laneLineProbs), len(model.laneLineStds)) < 3:
    return 0.0
  for i in (1, 2):
    if not (0.8 <= model.laneLineProbs[i] <= 1.0 and 0.0 <= model.laneLineStds[i] <= 0.20):
      return 0.0

  preview = min(26.0, max(12.0, 1.2 * speed))
  step = preview / 2.0
  distances = (0.0, step, preview, 3.0 * step)
  left = _sample(model.laneLines[1], distances)
  right = _sample(model.laneLines[2], distances)
  path = _sample(model.position, distances)
  if left is None or right is None or path is None or not (left[0] < 0.0 < right[0]):
    return 0.0

  widths = [r - l for l, r in zip(left, right, strict=True)]
  if not all(2.7 <= width <= 4.5 for width in widths) or max(widths) - min(widths) > 0.65:
    return 0.0
  centers = [(l + r) * 0.5 for l, r in zip(left, right, strict=True)]
  direction = math.copysign(1.0, raw)  # positive y and curvature point right
  # At x=0 the ego reference is y=0. Preserve turn-in if the car is already
  # outside the midpoint and the model is bringing it back toward the lane.
  if direction * (0.0 - centers[0]) < -DEADBAND:
    return 0.0
  slopes = [(centers[i + 1] - centers[i]) / step for i in range(3)]
  if any(abs(slope) > 0.65 for slope in slopes):
    return 0.0
  for first, second in zip(slopes, slopes[1:]):
    # Signed curvature of y(x). Demand agreement at two adjacent locations so
    # the current turn's correction is dropped on approach to an S-curve reversal.
    signed_curve = (second - first) / (step * (1.0 + ((first + second) * 0.5) ** 2) ** 1.5)
    if not (0.0003 <= direction * signed_curve < 0.001):
      return 0.0
    if not (0.5 <= abs(raw / signed_curve) <= 2.0):
      return 0.0

  curvature_limit = 0.2 * abs(raw)
  for i in (1, 2, 3):
    inward = direction * (path[i] - centers[i])
    if not inward > DEADBAND:
      return 0.0
    # Small corrections displace the forward path by ~0.5 * delta_k * x².
    # Bound each checked distance using only its excess inward displacement.
    margin = min(MAX_DISPLACEMENT, inward - DEADBAND)
    curvature_limit = min(curvature_limit, 2.0 * margin / distances[i] ** 2)
  return -direction * min(MAX_ACCEL, curvature_limit * speed ** 2)


def compare_geometry(model, speed):
  """Pure, offline comparison: no Params, sockets, CAN or live integration."""
  try:
    base = v1._target_accel(model, speed)
    raw = float(model.action.desiredCurvature)
    proposal = base
    if base == 0.0 and math.isfinite(raw) and .0003 <= abs(raw) < .001:
      proposal = _gentle_bend_hypothesis(model, speed)
    if not all(math.isfinite(x) for x in (base, proposal)):
      return {"v1": 0.0, "v15_hypothesis": 0.0, "valid": False}
    return {"v1": base, "v15_hypothesis": proposal, "valid": True}
  except (AttributeError, IndexError, TypeError, ValueError, OverflowError):
    return {"v1": 0.0, "v15_hypothesis": 0.0, "valid": False}


def synthetic(direction, raw=.0006, lane=.0006, bias=.30, prob=.95):
  xs = list(range(81))
  ys = [direction*.5*lane*x*x for x in xs]
  def line(values):
    return SimpleNamespace(x=xs, y=values)
  return SimpleNamespace(
    action=SimpleNamespace(desiredCurvature=direction*raw),
    laneLines=[line(ys),line([y-1.8 for y in ys]),line([y+1.8 for y in ys]),line(ys)],
    laneLineProbs=[.95,prob,prob,.95],laneLineStds=[.1]*4,
    position=line([y+direction*bias*(x>0) for x,y in zip(xs,ys)]))


def self_test():
  n=0
  for d in (-1,1):
    for speed in (10.,20.,30.):
      a=compare_geometry(synthetic(d),speed)
      assert a["v1"]==0 and 0 < -d*a["v15_hypothesis"] <= MAX_ACCEL, a
      assert abs(a["v15_hypothesis"]) <= .2*.0006*speed**2+1e-12
      n+=1
      for model in (synthetic(d,raw=.0002),synthetic(d,lane=-.0006),
                    synthetic(d,lane=0),synthetic(d,prob=.6),
                    synthetic(d,bias=0),synthetic(d,bias=-.3),
                    synthetic(d,raw=.0009,lane=.00031)):
        assert compare_geometry(model,speed)["v15_hypothesis"]==0
        n+=1
      for model in (synthetic(d,raw=.004,lane=.004),synthetic(d,raw=.004,lane=.004,prob=.6)):
        a=compare_geometry(model,speed)
        assert a["v15_hypothesis"]==a["v1"]
        n+=1
      assert compare_geometry(synthetic(d),5)["v15_hypothesis"]==0
      n+=1
  assert not compare_geometry(None,20)["valid"]
  print(f"{n+1} synthetic cases: PASS. Not road validation.")
  states = [(100_000_000, 20.0, True), (250_000_000, 20.0, False),
            (300_000_000, math.nan, True)]
  stamps = [state[0] for state in states]
  for stamp, valid, expected in (
    (99_999_999, True, None),
    (100_000_000, True, 20.0),
    (200_000_000, True, 20.0),
    (200_000_001, True, None),
    (250_000_000, True, None),
    (300_000_000, True, None),
    (100_000_000, False, None),
  ):
    assert matched_speed(states, stamps, stamp, valid) == expected
  print("7 synthetic timestamp and input-validity checks passed.")


def matched_speed(states, stamps, timestamp, model_valid):
  index = bisect_right(stamps, timestamp) - 1
  if not model_valid or index < 0:
    return None
  state_time, speed, state_valid = states[index]
  if state_valid and timestamp - state_time <= 100_000_000 and math.isfinite(speed):
    return speed
  return None


def replay(path):
  """Replay exact geometry from local log, without touching any live service."""
  import bz2
  from collections import Counter
  from openpilot.cereal import log
  import zstandard
  data = Path(path).read_bytes()
  if data[:4] == bytes.fromhex("28b52ffd"):
    with zstandard.ZstdDecompressor().stream_reader(data) as reader:
      data = reader.read()
  elif data[:3] == b"BZh":
    data = bz2.decompress(data)
  states = sorted((int(e.logMonoTime), float(e.carState.vEgo), bool(e.valid))
                  for e in log.Event.read_multiple_bytes(data)
                  if e.which() == "carState")
  stamps = [s[0] for s in states]
  counts = Counter()
  for e in log.Event.read_multiple_bytes(data):
    if e.which() != "modelV2":
      continue
    counts["model_frames"] += 1
    speed = matched_speed(states, stamps, int(e.logMonoTime), bool(e.valid))
    if speed is None:
      counts["stale_or_invalid"] += 1
      continue
    a = compare_geometry(e.modelV2, speed)
    if not a["valid"]:
      counts["invalid_geometry"] += 1
      continue
    counts["evaluated"] += 1
    raw = abs(float(e.modelV2.action.desiredCurvature))
    if not 0.0003 <= raw < 0.001 and a["v1"] != a["v15_hypothesis"]:
      raise AssertionError("V1.5 changed a frame outside the gentle-bend range")
    if a["v1"] != 0:
      counts["v1_geometry_nonzero"] += 1
    if a["v1"] == 0 and a["v15_hypothesis"] != 0:
      counts["v15_additional_geometry_candidates"] += 1
  return {"file":Path(path).name,"counts":dict(counts),
          "limitations":["Geometry-only comparison","No consumed input reconstruction",
                         "No controller or vehicle response prediction","Not deployment approval"]}


if __name__ == "__main__":
  import argparse
  import json
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("logs", nargs="*")
  args = parser.parse_args()
  if not args.logs:
    self_test()
  else:
    print(json.dumps({"mode":"offline_only","sources":[replay(p) for p in args.logs]},indent=2))
