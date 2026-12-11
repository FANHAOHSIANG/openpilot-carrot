"""Closed-course candidate unit regression, not vehicle or closed-loop validation."""
import math
from openpilot.selfdrive.controls.lib.curve_centering import CurveCentering, MAX_ACCEL, ACCEL_STEP, CONFIRM_FRAMES
from openpilot.tools.curve_centering_v15_experiment import synthetic, compare_geometry


def responses(model, speed, enabled, frames=40):
  helper = CurveCentering()
  return [helper.update(model, speed, gentle_bend_test=enabled) for _ in range(frames)]


def main():
  cases = 0
  for speed in (10., 20., 30.):
    for side in (-1, 1):
      gentle = synthetic(side)
      old = responses(gentle, speed, False)
      new = responses(gentle, speed, True)
      assert old == [0.] * len(old)
      assert new[:CONFIRM_FRAMES-1] == [0.] * (CONFIRM_FRAMES-1)
      assert side * new[-1] < 0
      assert all(abs(x)*speed**2 <= MAX_ACCEL + 1e-10 for x in new)
      assert all(abs(x) <= .2 * abs(gentle.action.desiredCurvature)+1e-12 for x in new)
      assert all(abs(b-a)*speed**2 <= ACCEL_STEP+1e-10 for a,b in zip(new,new[1:]))
      expected = compare_geometry(gentle, speed)["v15_hypothesis"]
      assert abs(new[-1]*speed**2-expected)<1e-10
      cases += 1
      for raw in (.001, .002, .004, .009):
        normal = synthetic(side, raw=raw, lane=raw)
        assert responses(normal,speed,False)==responses(normal,speed,True)
        cases += 1
      for invalid in (synthetic(side,raw=0.), synthetic(side,raw=.0002),
                      synthetic(side,lane=0.), synthetic(side,lane=-.0006),
                      synthetic(side,prob=.5), synthetic(side,bias=0.),
                      synthetic(side,bias=-.3), synthetic(side,raw=.0009,lane=.00031),
                      synthetic(side,raw=math.nan)):
        h=CurveCentering()
        for _ in range(40):
          x=h.update(gentle,speed,gentle_bend_test=True)
        assert x != 0
        assert h.update(invalid,speed,gentle_bend_test=True)==0.
        assert all(h.update(gentle,speed,gentle_bend_test=True)==0. for _ in range(CONFIRM_FRAMES-1))
        cases += 1
      h=CurveCentering()
      for _ in range(40):
        h.update(gentle,speed,gentle_bend_test=True)
      reverse = synthetic(-side)
      assert all(h.update(reverse,speed,gentle_bend_test=True)==0. for _ in range(CONFIRM_FRAMES-1))
      assert side*h.update(reverse,speed,gentle_bend_test=True)>0
      assert h.update(reverse,float("nan"),gentle_bend_test=True)==0.
      cases += 1
  print(f"{cases} stateful closed-course candidate regression cases passed; no road approval.")


if __name__ == "__main__":
  main()
