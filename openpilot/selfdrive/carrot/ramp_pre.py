"""PRE fork selection for SR comparisons. No connection to the vehicle's command path."""
from dataclasses import dataclass
import math

from openpilot.selfdrive.carrot.pre_advisory_guard import (
  GAP_KEY, GAP_REJECTED, NO_LIMIT_KPH, PreAdvisoryGuard, normalized_gap_percent,
)
from openpilot.selfdrive.carrot.ramp_speed import calculate_current_speed, map_fork_speed


def envelope(distance, main, limit, curves, config, ego):
  """Apply the official fork constraint at the ramp nose and the posted limit at the entry."""
  percent = normalized_gap_percent(config.get(GAP_KEY))
  lead = config.get('SR116RampLead', 0)
  ceiling = config.get('SR116RampSpeed', 0)
  if type(lead) is not int or not 0 <= lead <= 3 or type(ceiling) is not int or not 0 <= ceiling <= 120 or ceiling % 10:
    return None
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
  # An optional extra constraint must never displace a tighter posted or curve constraint.
  if ceiling and ceiling < fork:
    fork = ceiling
    cap = min(cap, calculate_current_speed(distance - end*fork/3.6, fork, 2., rate))
    basis = 'ceiling'
  # Round the corner where the descending limit crosses measured speed. The active
  # min(ego, cap) is C1 at both edges. Outside the band the original bound is intact.
  # Narrow the band near the fork. Never interpolate through a rejected advisory.
  width = min(3.6 * rate * lead, .75 * (ego - fork))
  if ego <= main and abs(cap - ego) < width:
    cap = min(ego, cap) - (width - abs(cap - ego))**2 / (4 * width)
  return dict(entryM=round(distance), limit=limit, forkKph=round(fork, 1), cap=round(min(main, cap), 1),
              rawKph=cap,
              lower=round(cap, 1) < min(main, round(ego, 1)) if lead else cap < min(main, ego),
              wideGap=ego-cap > percent/100*ego + 1.e-9,
              basis=basis, curveKph=round(apex[2]) if apex else None, curveM=round(apex[1]) if apex else None)


@dataclass(frozen=True)
class ExitFix:
  """Local route measurements only. No coordinates go into the review payload."""
  route: tuple
  stamp: float
  remaining: float
  nose: tuple
  distance: float

  @property
  def after(self):
    return self.remaining - self.distance

  def valid(self):
    x, y = self.nose
    return (self.route and math.isfinite(self.stamp) and self.stamp > 0 and
            118 <= x <= 123 and 21 <= y <= 27 and 0 < self.distance <= 800 and
            self.distance <= self.remaining < math.inf)

  def separation(self, other):
    return math.hypot((self.nose[0]-other.nose[0])*101000, (self.nose[1]-other.nose[1])*110900)


class RampPre:
  """One guarded comparison stream per session. Never feeds back into another speed source."""
  def __init__(self, percent=None):
    self.guard = PreAdvisoryGuard(percent=percent)
    self.percent = self.guard.percent if percent is not None else None
    self.blocked_at = self.pending = self.confirmed = None
    self.count = 0

  def bind(self, percent):
    # Freeze only the PRE gap for this observer. Refreshes of unrelated settings,
    # GPS interruptions and new exit confirmations must not reset its latch.
    if self.percent is None:
      if self.guard.session is None and self.guard.percent != normalized_gap_percent(percent):
        self.guard = PreAdvisoryGuard(percent=percent)
      self.percent = self.guard.percent
    return self.percent

  def settings(self, config):
    percent = self.bind(config.get(GAP_KEY))
    if config.get(GAP_KEY) == percent:
      return config
    return {**config, GAP_KEY: percent}

  def interrupt(self):
    # Loss of GPS or route agreement cancels confirmation, never the protection.
    self.pending = None
    self.count = 0

  def _later(self, fix, ego):
    old = self.blocked_at
    # A changed instruction or the fork after a ramp is not a new exit. Require
    # progress beyond the old nose and an independent split on the same plan.
    if (not fix or not old or fix.route != old.route or fix.stamp <= old.stamp or
        fix.remaining >= old.after - 50 or old.after - fix.after < 300 or
        fix.separation(old) < 150 or old.remaining - fix.remaining > 45*(fix.stamp-old.stamp) + 20):
      self.interrupt()
      return False
    p = self.pending
    if p and fix.stamp == p.stamp and fix.nose == p.nose and abs(fix.distance - p.distance) <= .01:
      return False
    if p:
      dt = fix.stamp - p.stamp
      moved = p.distance - fix.distance
      if (not 0 < dt < 1.5 or moved <= 0 or abs(moved - ego*dt/3.6) > 6 or p.separation(fix) > 12
          or abs(p.after - fix.after) > 35 or fix.remaining > p.remaining):
        self.interrupt()
        return False
    self.pending = fix
    self.count += 1
    return self.count >= 3

  def choose(self, session, ego, review, *, source, native=None, fix=None):
    # Caller owns route freshness, explicit exit and agreement with the selected provider.
    if (not review or source not in ('amap', 'offline') or not isinstance(session, str) or not session
        or not 0 < ego <= 160 or
        not 0 < review['entryM'] <= 800 or not math.isfinite(review['cap']) or
        (native is not None and (source != 'amap' or not 10 <= native < ego))):
      self.interrupt()
      return None
    if fix and (not fix.valid() or fix.route[0] != source or abs(fix.distance - review['entryM']) > 1):
      self.interrupt()
      return None
    if session != self.guard.session:
      self.interrupt()
      self.blocked_at = self.confirmed = None
    prior = self.confirmed
    if prior and (not fix or fix.route != prior.route or fix.stamp < prior.stamp or
                  fix.after > prior.after + 35 or fix.remaining > prior.remaining + 10):
      self.interrupt()
      return None
    if self.blocked_at and self._later(fix, ego):
      self.confirmed = fix
      self.blocked_at = None
      self.interrupt()
      self.guard = PreAdvisoryGuard(percent=self.guard.percent)  # Recheck the first target at the new exit.
    # Screen rounding must not authorize a value outside the gap in either precision.
    review = review.copy()
    proposal = min(review['cap'], review.pop('rawKph', review['cap']))
    _, admitted = self.guard.select(session, ego, native if native is not None else NO_LIMIT_KPH, NO_LIMIT_KPH,
                                    ramp=proposal if review['lower'] else None)
    if native is None and admitted < NO_LIMIT_KPH:
      admitted = review['cap']
    state = 'lower' if admitted < NO_LIMIT_KPH else self.guard.reason
    if state == GAP_REJECTED:
      self.blocked_at = fix
    elif self.blocked_at:
      state = 'checking_exit' if self.pending else 'exit_latched'
    return dict(review, provider='native' if native is not None else source, decision=state,
                preKph=admitted if admitted < NO_LIMIT_KPH else None,
                wideGap=self.guard.blocked)
