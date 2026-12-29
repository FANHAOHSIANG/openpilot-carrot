"""PRE fork selection for SR comparisons. No connection to the vehicle's command path."""
import math

from openpilot.selfdrive.carrot.pre_advisory_guard import GAP_LIMIT, NO_LIMIT_KPH, PreAdvisoryGuard
from openpilot.selfdrive.carrot.ramp_speed import calculate_current_speed, map_fork_speed


def envelope(distance, main, limit, curves, config, ego):
  """Apply the official fork constraint at the ramp nose and the posted limit at the entry."""
  rate = config.get('AutoNaviSpeedDecelRate', 0)/100
  end = config.get('AutoTurnControlTurnEnd', -1)
  floor = config.get('AutoCurveSpeedLowerLimit', 30)
  curve_end = config.get('VehicleNaviCurveCtrlEnd', 3)
  factor = config.get('VehicleNaviCurveSpeedFactor', 100) / 100
  if factor <= 0:
    factor = 1.
  if (not 0 < distance <= 800 or not 0 < ego <= 160 or not 85 < main <= 130 or not 10 <= limit < main
      or config.get('AutoTurnControl') not in (2, 3) or config.get('AutoNaviSpeedCtrlMode', 1) <= 0
      or not 0 < rate <= 5 or not 0 <= end <= 15 or not 0 <= floor <= 100
      or not 0 <= curve_end <= 10 or not .5 <= factor <= 3):
    return None
  # Only use apexes on the chosen ramp. Never reuse a later exit or a mainline bend.
  targets = [(distance+d, max(v*factor, floor)) for d, r, v in curves
             if 0 < d and distance+d <= 800 and 25 <= r < 600 and 5 <= v <= 130]
  fork = limit
  apex = None
  if targets:
    # Keep separate constraints for the speed through the fork and each downstream curve.
    fork = min(limit, map_fork_speed(targets, main, distance, curve_end, rate))
    apex = min((calculate_current_speed(m, k, curve_end, rate), m, k) for m, k in targets)
  cap = calculate_current_speed(distance - end*fork/3.6, fork, 2., rate)
  basis = 'curve' if fork < limit else 'limit'
  if apex and apex[0] < cap:
    cap, basis = apex[0], 'curve'
  return dict(entryM=round(distance), limit=limit, forkKph=round(fork, 1), cap=round(min(main, cap), 1),
              lower=cap < min(main, ego), wideGap=ego-cap > GAP_LIMIT*ego + 1.e-9,
              basis=basis, curveKph=round(apex[2]) if apex else None, curveM=round(apex[1]) if apex else None)


class RampPre:
  """One guarded comparison stream per session. Never feeds back into another speed source."""
  def __init__(self):
    self.guard = PreAdvisoryGuard()

  def choose(self, session, ego, review, *, source, native=None):
    # Caller owns route freshness, explicit exit and agreement with the selected provider.
    if (not review or source not in ('amap', 'offline') or not session or not 0 < ego <= 160 or
        not 0 < review['entryM'] <= 800 or not math.isfinite(review['cap'])):
      return None
    if native is not None and (source != 'amap' or not 10 <= native < ego):
      return None
    _, admitted = self.guard.select(session, ego, native if native is not None else NO_LIMIT_KPH, NO_LIMIT_KPH,
                                    ramp=review['cap'] if review['lower'] else None)
    state = 'lower' if admitted < NO_LIMIT_KPH else self.guard.reason
    return dict(review, provider='native' if native is not None else source, decision=state,
                preKph=admitted if admitted < NO_LIMIT_KPH else None,
                wideGap=state in ('gap_over_20pct', 'session_latched'))
