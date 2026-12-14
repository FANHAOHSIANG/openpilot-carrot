"""Isolated Sunny DEC hypothesis, not the active Carrot planner.
Adapted from TonyBinheWu/sunnypilot 5d4fb5f94635 sunny_longitudinal and upstream_planner.
Copyright (c) 2021-, rav4kumar, Haibin Wen, sunnypilot and contributors (MIT, see LICENSE).
"""
import math


def dec_coast_limit(previous_upper, upper, allow_throttle):
  limit = min(previous_upper + .05, max(previous_upper - .05, upper))
  return limit if allow_throttle else min(limit, 0.)


class CoastAudit:
  def __init__(self):
    self.previous = self.last = None

  def sample(self, *, enabled=False, planner=None, dec=False, experimental=False, active=False, fresh=False,
             reset=True, forced=False, override=False, mono=None, speed=None, gas=None, upper=None,
             accel=None, stop=None, pitch=None, pose_age=None):
    if not enabled or planner not in ('sunnyRelease', 'sunnyVision') or not dec or not experimental:
      self.previous = self.last = None
      return dict(reason='disabled' if not enabled else 'unsupported_planner', candidate=None, allow=None,
                  stop=stop if type(stop) is bool else None)
    return self.compare_policy(active=active, fresh=fresh, reset=reset, forced=forced, override=override,
                               mono=mono, speed=speed, gas=gas, upper=upper, accel=accel, stop=stop,
                               pitch=pitch, pose_age=pose_age)

  def compare_policy(self, *, active, fresh, reset, forced, override, mono, speed, gas, upper,
                     accel, stop, pitch=None, pose_age=None):
    def result(reason, value=None, allow=None):
      if value is None:
        self.previous = self.last = None
      return dict(reason=reason, candidate=value, allow=allow, stop=stop if type(stop) is bool else None)

    if not active or not fresh or reset or forced or override:
      return result('inactive_or_reset')
    if (type(stop) is not bool or not all(type(x) in (float,int) and math.isfinite(x)
                                          for x in (mono,speed,gas,upper,accel))
        or not 0 <= gas <= 1 or speed < 0 or mono <= 0):
      return result('invalid')
    if self.last is not None and not .025 <= mono-self.last <= .075:
      return result('clock')
    self.last = mono
    previous = self.previous if self.previous is not None else upper
    allow = gas > .4 or speed <= 2.5
    if not allow:
      pose_ok = (all(type(x) in (float,int) and math.isfinite(x) for x in (pitch,pose_age))
                 and 0 <= pose_age <= .15)
      coast = -5.65*math.sin(pitch)-.3 if pose_ok else 0.
      upper = min(upper, upper + min(1., (speed-2.5)/2.5)*(max(-4.,coast)-upper))
    self.previous = dec_coast_limit(previous, upper, allow)
    # Preserve any lower signed B target, including a negative lead/stop constraint.
    value = min(accel, self.previous, 0. if stop else math.inf)
    reason = 'existing_stop' if stop else 'veto' if not allow else 'recovery' if value < accel else 'allowed'
    return result(reason, value, allow and not stop)

  def observe_carrot(self, plan, stamp_ns, enabled):
    """Compare only the isolated probability rule. Carrot has no Sunny DEC state.
    Never substitute a synthetic planner, model probability, or pitch for missing evidence.
    """
    trace = plan.i5Trace
    active = bool(enabled and trace.valid and trace.engaged)
    if not enabled or not trace.valid or not 0 <= trace.gasProbability <= 1:
      self.sample()
      return dict(reason='disabled' if not enabled else 'no_trace', hypothetical=None, dec_active=None)
    obs = self.compare_policy(active=active, fresh=trace.modelValid, reset=trace.reset, forced=trace.forced,
                              override=trace.override, mono=stamp_ns*1e-9, speed=trace.speed, gas=trace.gasProbability,
                              upper=trace.upper, accel=plan.aTarget, stop=plan.shouldStop)
    return dict(reason=obs['reason'], hypothetical=obs['candidate'], dec_active=None, gas=trace.gasProbability,
                actual=plan.aTarget if math.isfinite(plan.aTarget) else None, stop=plan.shouldStop)
