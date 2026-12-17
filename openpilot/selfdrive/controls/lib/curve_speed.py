"""Bank-corrected curve deceleration from openpilot 1.0 and Tony's Carrot AutoSpeed."""
import math

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY


class CurveSpeed:
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.offset = 0.
    self.last_stamp = 0

  def update(self, model, roll, stamp, now, enabled):
    times, speeds, yaw_rates = model.position.t, model.velocity.x, model.orientationRate.z
    if (not enabled or not math.isfinite(roll) or not 0 < stamp <= now or now - stamp > 200_000_000 or
        stamp < self.last_stamp or not len(times) or not len(times) == len(speeds) == len(yaw_rates)):
      self.reset()
      return 0.
    if stamp == self.last_stamp:
      return self.offset
    elapsed = stamp - self.last_stamp
    if elapsed > 200_000_000:
      self.reset()
    dt = min(elapsed * 1e-9, .1) if self.last_stamp else self.dt
    self.last_stamp = stamp

    target = 0.
    previous_t, previous_turn = -1., 0.
    for t, speed, yaw in zip(times, speeds, yaw_rates, strict=True):
      if not (math.isfinite(t) and math.isfinite(speed) and math.isfinite(yaw)) or t < 0. or t <= previous_t:
        self.reset()
        return 0.
      if t >= 6.:
        break
      turn = speed * yaw
      lateral = turn - ACCELERATION_DUE_TO_GRAVITY * roll
      if speed >= 3.:
        if turn * lateral > 0. and abs(lateral) >= 2.8:
          target = -.5
        # Tony's near-bend ramp requires two same-direction samples, and genuine turn motion.
        sustained_turn = math.copysign(min(abs(turn), abs(lateral)), turn) if turn * lateral > 0. else 0.
        if 0. <= previous_t and .1 <= t - previous_t <= 1. and t < 4. and sustained_turn * previous_turn > 0.:
          strength = max(0., min(1., (min(abs(sustained_turn), abs(previous_turn)) - 2.) / .8))
          target = min(target, -.5 * strength)
        previous_turn = sustained_turn
      else:
        previous_turn = 0.
      previous_t = t
    step = .5 * dt
    self.offset = max(self.offset - step, min(target, self.offset + step))
    return self.offset
