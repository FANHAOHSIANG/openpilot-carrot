"""Offline V1 and V1.5 curve-centering audit. Reads local logs only.

Run from repository root:
  python3 openpilot/tools/curve_centering_v2_audit.py --self-test
  python3 openpilot/tools/curve_centering_v2_audit.py local-rlog.zst > audit.json
Geometry-only audit: controlsd vetoes, consumed message IDs and actual vehicle
position are not reconstructed. Nonzero results are counterfactual, not actual.
"""
import argparse
from bisect import bisect_right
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


def synthetic(direction=1, probability=.95, offset=.35, curvature=.004):
  xs = list(range(61))
  c = [direction * .5 * curvature * x*x for x in xs]

  def line(values):
    return SimpleNamespace(x=xs, y=values)

  return SimpleNamespace(
    action=SimpleNamespace(desiredCurvature=direction * curvature),
    laneLines=[line(c), line([y-1.8 for y in c]), line([y+1.8 for y in c]), line(c)],
    laneLineProbs=[.95, probability, probability, .95],
    laneLineStds=[.1]*4,
    position=line([y+direction*offset*(x>0) for x,y in zip(xs,c)]),
  )



def geometry_metrics(model):
  """Read-only estimates at fixed distances; independent of the V1 gate."""
  distances = (0., 10., 20., 30.)
  try:
    left = v1._sample(model.laneLines[1], distances)
    right = v1._sample(model.laneLines[2], distances)
    path = v1._sample(model.position, distances)
    probs = [float(model.laneLineProbs[i]) for i in (1, 2)]
    stds = [float(model.laneLineStds[i]) for i in (1, 2)]
    if not all(math.isfinite(v) and 0 <= v <= .20 for v in stds):
      return None
    if any(not math.isfinite(p) or not 0 <= p <= 1 for p in probs):
      return None
    if left is None or right is None or path is None:
      return None
    widths = [r-l for l,r in zip(left,right,strict=True)]
    if not all(2.7 <= w <= 4.5 for w in widths) or max(widths)-min(widths) > .65:
      return None
    if not left[0] < 0 < right[0]:
      return None
    center = [(l+r)/2 for l,r in zip(left,right,strict=True)]
    slopes = [(center[i+1]-center[i])/10 for i in range(3)]
    curves = [(b-a)/(10*(1+((a+b)/2)**2)**1.5) for a,b in zip(slopes,slopes[1:])]
    curvature = statistics.mean(curves)
    bias = statistics.median([p-c for p,c in zip(path[1:],center[1:],strict=True)])
    if not all(math.isfinite(v) for v in [curvature,bias,*center,*widths]):
      return None
    # Research labels only. Reject inconsistent curvature direction.
    direction = ("right" if min(curves) >= .0003 else
                 "left" if max(curves) <= -.0003 else "uncertain")
    return dict(lane_probs=probs, lane_stds=stds, lane_curvature=curvature,
                direction=direction, model_bias_m=bias,
                inward_bias_m=bias*(1 if direction=="right" else -1) if direction!="uncertain" else None,
                midpoint_at_origin_m=center[0],
                large_radius_candidate=direction!="uncertain" and abs(curvature)<.001)
  except (AttributeError, IndexError, TypeError, ValueError, OverflowError):
    return None


def bend_episodes(rows):
  """Retrospective bend candidates; temporal thirds are not physical turn phases."""
  episodes, run = [], []

  def flush():
    if len(run)<2 or (run[-1]["t_ns"]-run[0]["t_ns"])<2_000_000_000:
      run.clear()
      return
    start, end = run[0]["t_ns"], run[-1]["t_ns"]
    span = end-start
    thirds = {}
    for i,label in enumerate(("early","middle","late")):
      selected = [r for r in run if min(2,3*(r["t_ns"]-start)//span)==i]
      vals = [r["geometry"]["inward_bias_m"] for r in selected]
      thirds[label] = dict(frames=len(vals),
                           median_inward_bias_cm=100*statistics.median(vals) if vals else None,
                           peak_inward_bias_cm=100*max(vals) if vals else None,
                           geometry_eligible_frames=sum(r["target_accel"]!=0 for r in selected),
                           nonzero_geometry_trim_frames=sum(r["geometry_only_delta"]!=0 for r in selected),
                           nonzero_v15_trim_frames=sum(r.get("v15_geometry_only_delta", 0.) != 0 for r in selected))
    episodes.append(dict(start_ns=start,end_ns=end,duration_s=span/1e9,
                         direction=run[0]["geometry"]["direction"],
                         frames=len(run), large_radius_fraction=sum(r["geometry"]["large_radius_candidate"] for r in run)/len(run),
                         thirds=thirds))
    run.clear()

  for row in rows:
    if row.get("input_discontinuity"):
      flush()
    g = row.get("geometry")
    if not g or g["direction"]=="uncertain" or min(g["lane_probs"])<.8:
      flush()
      continue
    if run and (g["direction"]!=run[-1]["geometry"]["direction"]
                or not 0 < row["t_ns"]-run[-1]["t_ns"] <= 200_000_000):
      flush()
    run.append(row)
  flush()
  return episodes


def episode_self_test():
  for direction in (-1,1):
    g=geometry_metrics(synthetic(direction))
    assert g and g["inward_bias_m"] > .34, g
    rows=[dict(t_ns=i*50_000_000,geometry=g,target_accel=0.,geometry_only_delta=0.) for i in range(801)]
    episodes=bend_episodes(rows)
    assert len(episodes)==1 and episodes[0]["duration_s"]==40
    assert sum(x["frames"] for x in episodes[0]["thirds"].values())==801
    assert all(x["median_inward_bias_cm"]>34 for x in episodes[0]["thirds"].values())
    assert len(bend_episodes(rows[:400]+rows[410:]))==2
    assert sustained_inward_events(rows)[0]["duration_s"] == 40
    assert len(sustained_inward_events(rows[:400]+rows[410:])) == 2
    interrupted = rows[:400] + [dict(rows[400], input_discontinuity=True)] + rows[401:]
    for segment in (bend_episodes, sustained_inward_events):
      before, after = segment(interrupted)
      assert before["end_ns"] == rows[399]["t_ns"]
      assert after["start_ns"] == rows[400]["t_ns"]
    low=dict(g,lane_probs=[.5,.95])
    assert not bend_episodes([dict(r,geometry=low) for r in rows])
  print("Bend episode checks passed: 40s mirrored curves, phase bins, gaps and low confidence")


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
    gentle = synthetic(d, curvature=.0006)
    v15 = v1.CurveCentering()
    v15_values = [v15.update(gentle, 20, gentle_bend_test=True) for _ in range(v1.CONFIRM_FRAMES)]
    assert all(x == 0 for x in v15_values[:-1]) and v15_values[-1] * d < 0
    assert all(observer.update(gentle, 20) == 0 for _ in range(v1.CONFIRM_FRAMES))
    v15.reset()
    assert v15.update(gentle, 20, gentle_bend_test=True) == 0
    v15.reset()
    assert [v15.update(model, 20, gentle_bend_test=True) for _ in range(v1.CONFIRM_FRAMES)] == values
  print("12 mirrored synthetic checks passed; no real-log or closed-loop evidence")
  episode_self_test()
  states = [(10, 1., True), (20, 2., True)]
  assert preceding_state(states, [10, 20], 9) is None
  assert preceding_state(states, [10, 20], 15) == states[0]
  assert preceding_state(states, [10, 20], 20) == states[1]
  g = geometry_metrics(synthetic())
  assert summarize_inward([dict(geometry=g, target_accel=0., raw=.0005)])["raw_curvature_outside_v1_range"] == 1


def preceding_state(states, stamps, timestamp):
  """Recorded preceding sample, not a proven consumed control input."""
  i = bisect_right(stamps, timestamp) - 1
  return states[i] if i >= 0 else None


def summarize_inward(rows):
  counts = Counter()
  for row in rows:
    g = row.get("geometry")
    if not g or g["direction"] == "uncertain" or min(g["lane_probs"]) < .8:
      continue
    if g["inward_bias_m"] <= v1.DEADBAND:
      continue
    counts["inward_frames"] += 1
    if g["large_radius_candidate"]:
      counts["large_radius_inward_frames"] += 1
    if row["target_accel"] != 0:
      counts["geometry_eligible"] += 1
    elif "raw" in row and not .001 <= abs(row["raw"]) <= .05:
      counts["raw_curvature_outside_v1_range"] += 1
    else:
      counts["other_geometry_exclusions"] += 1
  return dict(counts)


def sustained_inward_events(rows):
  """Find persistent model-path bias for offline review, never a control signal."""
  events, run = [], []
  def flush():
    if len(run) >= 2 and run[-1]["t_ns"]-run[0]["t_ns"] >= 2_000_000_000:
      events.append(dict(
        start_ns=run[0]["t_ns"], end_ns=run[-1]["t_ns"],
        duration_s=(run[-1]["t_ns"]-run[0]["t_ns"])/1e9,
        direction=run[0]["geometry"]["direction"], frames=len(run),
        median_inward_bias_cm=100*statistics.median(r["geometry"]["inward_bias_m"] for r in run),
        raw_curvature_excluded=sum("raw" in r and not .001<=abs(r["raw"])<=.05 for r in run),
        geometry_eligible=sum(r["target_accel"]!=0 for r in run)))
    run.clear()
  for row in rows:
    if row.get("input_discontinuity"):
      flush()
    g=row.get("geometry")
    if (not g or g["direction"]=="uncertain" or min(g["lane_probs"])<.8
        or g["inward_bias_m"]<=v1.DEADBAND):
      flush()
      continue
    if run and (g["direction"]!=run[-1]["geometry"]["direction"]
                or not 0<row["t_ns"]-run[-1]["t_ns"]<=200_000_000):
      flush()
    run.append(row)
  flush()
  return events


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
  states = sorted(
    (int(e.logMonoTime), float(e.carState.vEgo), bool(e.valid))
    for e in log.Event.read_multiple_bytes(raw) if e.which() == "carState"
  )
  stamps = [s[0] for s in states]
  observer = v1.CurveCentering()
  v15 = v1.CurveCentering()
  last_model = None
  last_frame = None
  input_discontinuity = False
  for event in log.Event.read_multiple_bytes(raw):
    kind = event.which()
    if kind == "modelV2":
      counts["model_frames"] += 1
      stamp = int(event.logMonoTime)
      car_state = preceding_state(states, stamps, stamp)
      frame = int(event.modelV2.frameId)
      if (not event.valid or car_state is None or not car_state[2]
          or not 0 <= stamp - car_state[0] <= 100_000_000
          or not math.isfinite(car_state[1])):
        counts["missing_or_stale_inputs"] += 1
        observer.reset()
        v15.reset()
        last_model = last_frame = None
        input_discontinuity = True
        continue
      if last_model is not None and (not 0 < stamp-last_model <= 200_000_000 or frame <= last_frame):
        observer.reset()
        v15.reset()
        counts["model_gap_or_repeat"] += 1
        last_model = last_frame = None
        input_discontinuity = True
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
      v15_delta = v15.update(event.modelV2, speed, gentle_bend_test=True)
      counts["nonzero_geometry_only_trim"] += bool(delta)
      counts["nonzero_v15_geometry_only_trim"] += bool(v15_delta)
      counts["v15_additional_trim_frames"] += delta == 0 and v15_delta != 0
      rows.append(dict(t_ns=stamp, frame=frame, speed_mps=speed,
                       geometry_only_delta=delta, v15_geometry_only_delta=v15_delta,
                       geometry=geometry_metrics(event.modelV2), input_discontinuity=input_discontinuity, **result))
      input_discontinuity = False
  return dict(name=Path(path).name, counts=dict(counts), blocked=dict(blocked),
              median_eligible_target_accel=statistics.median(eligible_accels) if eligible_accels else None,
              rows=rows, bend_episodes=bend_episodes(rows), inward_summary=summarize_inward(rows),
              sustained_inward_events=sustained_inward_events(rows))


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
