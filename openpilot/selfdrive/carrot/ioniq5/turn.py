"""Offline, one-step comparisons. Never called from the driving stack.

TurnInResponse from TonyBinheWu/sunnypilot 5d4fb5f94635 (MIT, see LICENSE).
Copyright (c) 2018, Comma.ai, Inc.
"""
import math
from openpilot.selfdrive.controls.lib.drive_helpers import laneless_curvature_smooth_tau, clip_curvature
from openpilot.selfdrive.controls.lib.hkg_phase1 import low_speed_response_tau, smooth_curvature
from openpilot.selfdrive.modeld.constants import ModelConstants


class TurnInResponse:
  """Shorten only an existing model filter during a sustained, tightening turn."""
  def __init__(self):
    self.reset()

  def reset(self):
    self.frame = None
    self.stamp = 0.
    self.direction = self.count = 0
    self.source = self.model_id = None
    self.first_seen = 0.
    self.weight = 0.

  def update(self, model, cs, previous, tau, stamp, now):
    target = model.action.desiredCurvature
    speed = cs.vEgo * 3.6
    if (not 5. < speed < 30. or not 0. <= now - stamp < .1 or not 0.015 < abs(target) <= .2
        or not 0. < previous / target < 1. or cs.standstill or cs.brakePressed
        or model.actionModelId == 'lat2v' or model.meta.laneChangeState != 'off' or model.actionModelSource not in ('internal', 'usbGpu')):
      self.reset()
      return tau

    # Model coordinates are positive to the right. Intent alone cannot add curvature.
    direction = 1 if target > 0. else -1
    if (model.meta.desire != ('turnRight' if direction > 0 else 'turnLeft')
        or (cs.leftBlinker if direction > 0 else cs.rightBlinker)):
      self.reset()
      return tau

    frame = model.frameId
    if self.frame is not None and (direction != self.direction or model.actionModelSource != self.source
                                   or model.actionModelId != self.model_id
                                   or (frame == self.frame and stamp != self.stamp)
                                   or (frame != self.frame and (frame != self.frame + 1 or not .02 <= stamp - self.stamp < .1))):
      self.reset()
    if frame != self.frame:
      yaw, velocity = model.orientationRate.z, model.velocity.x
      # Predictions at 0.24, 0.48 and 0.79 s must agree on direction and bend.
      if len(yaw) != ModelConstants.IDX_N or len(velocity) != ModelConstants.IDX_N or not all(
          1. < velocity[i] <= 12. and .01 <= direction * yaw[i] / velocity[i] <= .2 for i in (5, 7, 9)):
        self.reset()
        return tau
      self.frame, self.stamp, self.direction = frame, stamp, direction
      self.source, self.model_id = str(model.actionModelSource), model.actionModelId
      self.first_seen = now
      self.count = min(5, self.count + 1)

    # Taper both speed edges and avoid a step when a third model frame qualifies.
    strength = min(1., (speed - 5.) / 5., (30. - speed) / 8., (abs(target) - .015) / .030)
    # Do not steepen the initial step when a 20 Hz target changes. Reduce the
    # lag over the following four control ticks, fading out on a late frame.
    ramp = max(0., min(1., (now - self.first_seen) / .04, (.08 - (now - stamp)) / .03))
    self.weight = strength * max(0, self.count - 2) / 3. * ramp
    return tau * (1. - .4 * self.weight)


def finite(x):
  return type(x) in (float, int) and math.isfinite(x)


class TurnAudit:
  """Feed synchronized copies, never mutate a production model or reuse candidate feedback."""
  def __init__(self):
    self.response = TurnInResponse()

  def reject(self, out, reason):
    self.response.reset()
    return dict(out, reason=reason, eligible=False)

  def sample(self, model, cs, *, enabled=False, hkg=False, model_mode=False, valid=False,
             lat_active=False, limited=True, prev=None, delta=None, stamp=None, now=None, roll=None):
    out = dict(raw=None, centered=None, baseline=None, candidate=None, clipped_base=None,
               clipped_candidate=None, weight=0.)
    if not enabled:
      return self.reject(out, 'disabled')
    try:
      raw = model.action.desiredCurvature
      if not all(finite(v) for v in (raw, prev, delta, cs.vEgo, stamp, now, roll)) or stamp <= 0:
        return self.reject(out, 'missing_input')
      target = raw + delta
      out.update(raw=raw, centered=target)
      if not hkg or not model_mode or not lat_active:
        return self.reject(out, 'not_hkg_model')
      if not valid or not cs.canValid or cs.canTimeout or limited or cs.gearShifter != 'drive' or cs.standstill:
        return self.reject(out, 'unavailable')
      if cs.steerFaultTemporary or cs.steerFaultPermanent or cs.steeringPressed or cs.gasPressed or cs.brakePressed:
        return self.reject(out, 'fault_or_override')
      if not 0 <= now - stamp < .1:
        return self.reject(out, 'stale')
      tau = low_speed_response_tau(target, prev, cs.vEgo, laneless_curvature_smooth_tau(cs.vEgo, target, prev))
      base = smooth_curvature(target, prev, cs.vEgo, .01, tau)
      bounded = clip_curvature(cs.vEgo, prev, base, roll)[0]
      out.update(baseline=base, candidate=base, clipped_base=bounded, clipped_candidate=bounded)
      if not 5 < cs.vEgo*3.6 < 30:
        return self.reject(out, 'speed')
      if (getattr(model, 'actionModelSource', None) not in ('internal', 'usbGpu') or
          not isinstance(getattr(model, 'actionModelId', None), str) or
          not model.actionModelId.strip() or model.actionModelId.strip().lower() == 'lat2v'):
        return self.reject(out, 'unknown_model')
      if type(model.frameId) is not int or model.frameId < 0 or target*raw <= 0 or abs(target) <= abs(prev):
        return self.reject(out, 'direction_or_target')
      arrays = (model.orientationRate.z, model.velocity.x)
      if any(len(a) != ModelConstants.IDX_N or not all(finite(v) for v in a) for a in arrays):
        return self.reject(out, 'invalid_prediction')
      adjusted = self.response.update(model, cs, prev, tau, stamp, now)
      # Single pass from the same previous B output on both sides.
      value = smooth_curvature(target, prev, cs.vEgo, .01, adjusted)
      out.update(candidate=value, clipped_candidate=clip_curvature(cs.vEgo, prev, value, roll)[0],
                 weight=self.response.weight, eligible=self.response.weight > 0,
                 reason='shadow' if self.response.weight else ('qualifying' if self.response.count else 'veto'))
      return out
    except (AttributeError, IndexError, TypeError, ValueError, ArithmeticError):
      return self.reject(out, 'missing_input')

def observe_turn(audit, model, cs, state, stamp_ns, tick_ns, enabled):
  """Join control samples to the exact model message; never loop a candidate back."""
  if not enabled:
    return audit.sample(None, None)
  if not state.i5ModelFilter or state.activeLaneLine:
    return audit.reject({}, 'not_hkg_model')
  if (not stamp_ns or state.lateralPlanMonoTime != stamp_ns or not 0 < model.timestampEof <= stamp_ns
      or not 0 <= tick_ns - model.timestampEof <= 200_000_000):
    return audit.reject({}, 'unaligned')
  r = audit.sample(model, cs, enabled=True, hkg=True, model_mode=True, valid=True, lat_active=True,
                   limited=state.i5CurvatureLimited, prev=state.i5Previous, delta=state.modelCurveCenteringDelta,
                   stamp=stamp_ns*1e-9, now=tick_ns*1e-9, roll=state.i5Roll)
  # The state may contain newer sensor inputs than the model. Reject a mismatched reconstruction.
  if r['eligible'] and (not finite(state.desiredCurvature) or abs(state.desiredCurvature-r['clipped_base']) > 1e-6):
    return audit.reject({}, 'baseline_mismatch')
  return r
