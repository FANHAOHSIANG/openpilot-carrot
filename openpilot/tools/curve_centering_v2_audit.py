"""Offline V1 curve-centering audit. Reads local logs; never sends control commands.

Run from repository root:
  python3 openpilot/tools/curve_centering_v2_audit.py --self-test
  python3 openpilot/tools/curve_centering_v2_audit.py local-rlog.zst > audit.json
Geometry-only audit: controlsd vetoes, consumed message IDs and actual vehicle
position are not reconstructed. Nonzero results are counterfactual, not actual.
"""
import argparse
from collections import Counter
import importlib.util
import inspect
import json
import math
from pathlib import Path
import statistics
import sys
from types import SimpleNamespace

SOURCE = Path(__file__).resolve().parents[1] / "selfdrive/controls/lib/curve_centering.py"
spec = importlib.util.spec_from_file_location("curve_centering_v1", SOURCE)
v1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v1)
SOURCE_LINES, FIRST_LINE = inspect.getsourcelines(v1._target_accel)


def audit_target(model, speed):
  """Trace the original function, preserving all its thresholds."""
  result = {}

  def local_trace(frame, event, arg):
    if event == "return":
      i = frame.f_lineno - FIRST_LINE
      result["return_line"] = frame.f_lineno
      result["guard"] = " ".join(s.strip() for s in SOURCE_LINES[max(0, i - 2):i + 1])
      for name in ("raw", "inward", "curvature_limit"):
        x = frame.f_locals.get(name)
        if isinstance(x, (int, float)) and math.isfinite(x):
          result[name] = x
    return local_trace

  def trace(frame, event, arg):
    return local_trace if frame.f_code is v1._target_accel.__code__ else None

  previous = sys.gettrace()
  sys.settrace(trace)
  try:
    target = v1._target_accel(model, speed)
  finally:
    sys.settrace(previous)
  result["target_accel"] = target
  return result


def synthetic(direction=1, probability=.95, offset=.35):
  xs = list(range(61))
  c = [direction * .002 * x*x for x in xs]

  def line(values):
    return SimpleNamespace(x=xs, y=values)

  return SimpleNamespace(
    action=SimpleNamespace(desiredCurvature=direction * .004),
    laneLines=[line(c), line([y-1.8 for y in c]), line([y+1.8 for y in c]), line(c)],
    laneLineProbs=[.95, probability, probability, .95],
    laneLineStds=[.1]*4,
    position=line([y+direction*offset*(x>0) for x,y in zip(xs,c)]),
  )


def self_test():
  for d in (-1, 1):
    model = synthetic(d)
    a = audit_target(model, 20)
    assert a["target_accel"] * d < 0, a
    assert audit_target(synthetic(d, .5), 20)["target_accel"] == 0
    assert audit_target(synthetic(d, offset=0), 20)["target_accel"] == 0
    assert audit_target(model, 5)["target_accel"] == 0
    observer = v1.CurveCentering()
    values = [observer.update(model, 20) for _ in range(v1.CONFIRM_FRAMES)]
    assert all(x == 0 for x in values[:-1]) and values[-1]*d < 0, values
    assert observer.update(synthetic(d, .5), 20) == 0
  print("12 mirrored synthetic checks passed; no real-log or closed-loop evidence")


def replay(path):
  from openpilot.cereal import log
  import bz2
  import zstandard

  raw = Path(path).read_bytes()
  if raw[:4] == bytes.fromhex("28b52ffd"):
    raw = zstandard.ZstdDecompressor().stream_reader(raw).read()
  elif raw[:3] == b"BZh":
    raw = bz2.decompress(raw)
  counts, blocked, eligible_accels = Counter(), Counter(), []
  rows = []
  car_state = None
  observer = v1.CurveCentering()
  last_model = None
  last_frame = None
  for event in log.Event.read_multiple_bytes(raw):
    kind = event.which()
    if kind == "carState":
      car_state = (event.logMonoTime, float(event.carState.vEgo), bool(event.valid))
    elif kind == "modelV2":
      counts["model_frames"] += 1
      stamp = int(event.logMonoTime)
      frame = int(event.modelV2.frameId)
      if (not event.valid or car_state is None or not car_state[2]
          or not 0 <= stamp - car_state[0] <= 100_000_000
          or not math.isfinite(car_state[1])):
        counts["missing_or_stale_inputs"] += 1
        observer.reset()
        last_model = last_frame = None
        continue
      if last_model is not None and (not 0 < stamp-last_model <= 200_000_000 or frame <= last_frame):
        observer.reset()
        counts["model_gap_or_repeat"] += 1
        last_model = last_frame = None
        continue
      last_model, last_frame = stamp, frame
      speed = car_state[1]
      result = audit_target(event.modelV2, speed)
      counts["audited_frames"] += 1
      target = result["target_accel"]
      if target == 0:
        blocked[result["guard"]] += 1
      else:
        counts["geometry_eligible"] += 1
        eligible_accels.append(abs(target))
      delta = observer.update(event.modelV2, speed)
      counts["nonzero_geometry_only_trim"] += bool(delta)
      rows.append(dict(t_ns=stamp, frame=frame, speed_mps=speed,
                       geometry_only_delta=delta, **result))
  return dict(name=Path(path).name, counts=dict(counts), blocked=dict(blocked),
              median_eligible_target_accel=statistics.median(eligible_accels) if eligible_accels else None,
              rows=rows)


def main():
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("logs", nargs="*")
  p.add_argument("--self-test", action="store_true")
  args = p.parse_args()
  if args.self_test:
    self_test()
    return
  if not args.logs:
    p.error("provide local logs or --self-test")
  print(json.dumps(dict(mode="offline_geometry_only", source=str(SOURCE.name),
                        limitations=["No controls veto reconstruction", "No actual trim measurement",
                                     "No independently measured vehicle path", "No control output"],
                        sources=[replay(p) for p in args.logs]), allow_nan=False))


if __name__ == "__main__":
  main()
