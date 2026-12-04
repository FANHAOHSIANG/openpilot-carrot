"""Rate-limited read-only curve diagnostics; never publishes vehicle commands."""
import math
import os
import statistics
import time

from openpilot.selfdrive.controls.lib.curve_centering import _sample

KEY = "CurveCenteringV2Observe"
EVENT = "curveCenteringV2Observe"
SERVICES = ("modelV2", "carState", "controlsState")
DISTANCES = (0., 10., 20., 30.)


def geometry(model):
  try:
    probs = [float(model.laneLineProbs[i]) for i in (1, 2)]
    stds = [float(model.laneLineStds[i]) for i in (1, 2)]
    if not all(.8 <= v <= 1. for v in probs) or not all(0 <= v <= .20 for v in stds):
      return {"reason": "lane_confidence"}
    left = _sample(model.laneLines[1], DISTANCES)
    right = _sample(model.laneLines[2], DISTANCES)
    path = _sample(model.position, DISTANCES)
    if any(x is None for x in (left, right, path)):
      return {"reason": "geometry_missing"}
    widths = [r-l for l, r in zip(left, right, strict=True)]
    if not left[0] < 0 < right[0] or not all(2.7 <= w <= 4.5 for w in widths) or max(widths)-min(widths) > .65:
      return {"reason": "lane_geometry"}
    centers = [(l+r)/2 for l,r in zip(left,right,strict=True)]
    slopes = [(b-a)/10 for a,b in zip(centers,centers[1:])]
    if any(abs(s) > .65 for s in slopes):
      return {"reason": "lane_slope"}
    curves = [(b-a)/(10*(1+((a+b)/2)**2)**1.5) for a,b in zip(slopes,slopes[1:])]
    raw = float(model.action.desiredCurvature)
    if not all(math.isfinite(v) for v in [raw,*curves,*path,*centers]):
      return {"reason": "nonfinite"}
    direction = 1 if min(curves) >= .0003 else -1 if max(curves) <= -.0003 else 0
    bias = statistics.median(p-c for p,c in zip(path[1:],centers[1:],strict=True))
    return {"reason":"curve" if direction else "straight_or_uncertain",
            "direction":direction,"raw_curvature":raw,"lane_curvature":statistics.mean(curves),
            "large_radius_candidate":bool(direction and abs(statistics.mean(curves))<.001),
            "model_inward_bias_m":direction*bias if direction else None,
            "ego_midpoint_offset_m":-centers[0],"lane_probs":probs,
            "raw_outside_v1_range":not .001<=abs(raw)<=.05}
  except (AttributeError, IndexError, TypeError, ValueError, OverflowError, RuntimeError):
    return {"reason":"invalid_geometry"}


def main():
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  try:
    os.nice(15)
  except OSError:
    pass
  params = Params()
  sm = messaging.SubMaster(list(SERVICES), poll="modelV2")
  last = -1
  while params.get_bool(KEY):
    # At most 2 samples/s; no realtime scheduling, CAN or control publisher.
    time.sleep(.5)
    try:
      sm.update(100)
      now = time.monotonic_ns()
      stamps = {k:int(sm.logMonoTime[k]) for k in SERVICES}
      if not all(sm.valid[k] and 0 <= now-stamps[k] <= 250_000_000 for k in SERVICES):
        continue
      md, cs, st = sm["modelV2"], sm["carState"], sm["controlsState"]
      if stamps["modelV2"] <= last:
        continue
      last = stamps["modelV2"]
      speed = float(cs.vEgo)
      delta = float(st.modelCurveCenteringDelta)
      if not math.isfinite(speed) or speed < 8.33 or not math.isfinite(delta):
        continue
      result = geometry(md)
      # Existing applied V1 diagnostic is a nearby recorded sample, not an
      # assertion that the same model frame was consumed by controlsd.
      cloudlog.event(EVENT, version=2, mode="observe_only",
                     source_ns=stamps, frame_id=int(md.frameId), speed_mps=speed,
                     v1_enabled=bool(st.modelCurveCenteringEnabled),
                     recorded_v1_delta=delta,
                     v15_test_requested=params.get_bool("ModelCurveCenteringV15ClosedCourse"), **result)
    except (AttributeError, IndexError, TypeError, ValueError, OverflowError, RuntimeError, OSError):
      continue


def self_test():
  from types import SimpleNamespace
  def model(d, bias=.25, prob=.95, curve=.0006):
    xs=list(range(81))
    ys=[d*.5*curve*x*x for x in xs]
    def line(v): return SimpleNamespace(x=xs,y=v)
    return SimpleNamespace(action=SimpleNamespace(desiredCurvature=d*curve),
      laneLineProbs=[.95,prob,prob,.95],laneLineStds=[.1]*4,
      laneLines=[line(ys),line([y-1.8 for y in ys]),line([y+1.8 for y in ys]),line(ys)],
      position=line([y+d*bias*(x>0) for x,y in zip(xs,ys)]))
  for d in (-1,1):
    g=geometry(model(d))
    assert g["direction"]==d and g["large_radius_candidate"] and g["model_inward_bias_m"]>.24
    assert geometry(model(d,prob=.5))["reason"]=="lane_confidence"
    assert geometry(model(d,curve=0))["direction"]==0
    assert geometry(model(d,bias=-.25))["model_inward_bias_m"]<0
  assert geometry(None)["reason"]=="invalid_geometry"
  print("V2 read-only geometry smoke tests passed")


if __name__ == "__main__":
  import sys
  if "--self-test" in sys.argv:
    self_test()
  else:
    main()
