"""Pure Carrot ramp functions shared by native ATC and isolated PRE calculations."""
import math

import numpy as np


CURVE_LOOKUP_BP = (
  0.0, 1.0 / 800.0, 1.0 / 670.0, 1.0 / 560.0, 1.0 / 440.0, 1.0 / 360.0,
  1.0 / 265.0, 1.0 / 190.0, 1.0 / 135.0, 1.0 / 85.0, 1.0 / 55.0, 1.0 / 30.0, 1.0 / 25.0,
)
CURVE_LOOKUP_VALS = (300.0, 150.0, 120.0, 110.0, 100.0, 90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 15.0, 5.0)


def curve_speed_for_radius(radius_m):
  return float(np.interp(1.0 / max(radius_m, 1.0), CURVE_LOOKUP_BP, CURVE_LOOKUP_VALS))


def calculate_current_speed(left_dist, safe_speed_kph, safe_time, safe_decel_rate):
  safe_speed = safe_speed_kph / 3.6
  safe_dist = safe_speed * safe_time
  decel_dist = left_dist - safe_dist

  if decel_dist <= 0:
    return safe_speed_kph

  # v_i^2 = v_f^2 + 2ad
  temp = safe_speed**2 + 2 * safe_decel_rate * decel_dist  # 공식에서 감속 적용

  if temp < 0:
    speed_mps = safe_speed
  else:
    speed_mps = math.sqrt(temp)
  return max(safe_speed_kph, min(250, speed_mps * 3.6))


def map_fork_speed(curves, approach_kph, turn_distance, curve_end, decel, calculate=calculate_current_speed):
  """Speed at the split which still allows each subsequent apex target to be met."""
  targets = [target for _, target in curves]
  at_fork = min(calculate(max(0.0, dist - turn_distance), target, curve_end, decel)
                for dist, target in curves)
  return min(max(approach_kph, min(targets)), at_fork)
