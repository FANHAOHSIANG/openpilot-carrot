"""Exit-only PRE schedule and separate diagnostic preview.

The connection session is not a route identity. A rejected advisory cannot be
re-authorized just because ego speed changes; keep the latch for that session.
No independent speed source is filtered here. Preview values are not commands.
"""
import math

from openpilot.selfdrive.carrot.exit_pre import ExitPre

NO_LIMIT_KPH = 250.0
GAP_LIMIT = 0.17
GAP_REJECTED = 'gap_over_17pct'


def _speed(value):
  return type(value) in (int, float) and math.isfinite(value) and value >= 0


class PreAdvisoryGuard:
  def __init__(self):
    self.session = None
    self.blocked = False
    self.reason = 'inactive'

  def select(self, session, ego_kph, native, shared, *, ramp=None):
    """Pass the PRE winner through one session latch. Only the isolated review supplies a map proposal."""
    target = min(native, shared)
    if ramp is not None and target == NO_LIMIT_KPH and _speed(ramp) and _speed(ego_kph) and 10 <= ramp < ego_kph:
      target = ramp
    return target, self.admit(session, ego_kph, target)

  def admit(self, session, ego_kph, target_kph):
    if not isinstance(session, str) or not session:
      self.reason = 'no_session'
      return NO_LIMIT_KPH
    if session != self.session:
      self.session, self.blocked = session, False
    if not _speed(target_kph) or not 10 <= target_kph < NO_LIMIT_KPH:
      self.reason = 'inactive'
      return NO_LIMIT_KPH
    if self.blocked:
      self.reason = 'session_latched'
      return NO_LIMIT_KPH
    if not _speed(ego_kph) or ego_kph <= 0:
      self.reason = 'ego_unavailable'
      return NO_LIMIT_KPH
    if abs(target_kph - ego_kph) > GAP_LIMIT * ego_kph + 1e-9:
      self.blocked = True
      self.reason = GAP_REJECTED
      return NO_LIMIT_KPH
    self.reason = 'within_gap'
    return float(target_kph)


class RouteExit(ExitPre):
  # Current has priority. Accept next only when there is no current cue.
  review_current = True
  allow_equal = True


class ExitSchedule:
  """Rate-limit an eligible exit advisory in km/h using monotonic nanoseconds."""
  DOWN_PER_SEC = 3.0
  UP_PER_SEC = 2.0

  def __init__(self):
    self.tracker = RouteExit()
    self.guard = PreAdvisoryGuard()
    self.reason = 'inactive'
    self.clear_rate()

  def clear_rate(self):
    self.key = self.value = self.last_ns = None
    return NO_LIMIT_KPH

  def update(self, sm, navi, enabled, now_ns):
    raw = self.tracker.observe(sm, navi, enabled, now_ns)
    self.reason = self.tracker.reason
    if raw == NO_LIMIT_KPH:
      return self.clear_rate()
    # Require a validated highway road limit, never substitute it for a proposal.
    if navi.speed.road_limit_kph is None or navi.speed.road_limit_kph <= 85:
      self.reason = 'no_highway_limit'
      return self.clear_rate()
    # The same navigation cue can span multiple fresh carState frames.
    ego = sm['carState'].vEgo * 3.6
    if raw == ego and self.key != self.tracker.last.key:
      self.reason = 'not_lower'
      return self.clear_rate()
    target = self.guard.admit(navi.session_id, ego, raw)
    self.reason = self.guard.reason
    if target == NO_LIMIT_KPH:
      return self.clear_rate()
    return self.slew(self.tracker.last.key, now_ns, ego, target)

  def slew(self, key, now_ns, ego, target):
    """Apply the same rate law to independently authorized PRE sources."""
    if key != self.key or not 0 <= now_ns - self.last_ns <= 1_000_000_000:
      self.value = ego
    else:
      dt = (now_ns - self.last_ns) / 1e9
      self.value = min(ego, self.value + self.UP_PER_SEC * dt,
                       max(target, self.value - self.DOWN_PER_SEC * dt))
    self.key, self.last_ns = key, now_ns
    self.reason = 'exit_rate'
    return self.value


class PreTransitionPreview:
  """Non-actuating reference: never prolong a withdrawn PRE or relax another cap.

  Rates are illustrative replay parameters, not calibrated vehicle settings.
  """
  def __init__(self):
    self.key = self.value = self.last_ns = None

  def reset(self):
    self.key = self.value = self.last_ns = None

  def step(self, key, now_ns, ego_kph, target_kph, other_cap):
    if (not key or type(now_ns) is not int or now_ns <= 0
        or not all(_speed(v) for v in (ego_kph, target_kph, other_cap))
        or not 10 <= target_kph < NO_LIMIT_KPH):
      self.reset()
      return None
    if key != self.key or self.last_ns is None or not 0 < now_ns - self.last_ns <= 1_000_000_000:
      self.key, self.value, self.last_ns = key, min(ego_kph, other_cap), now_ns
      return self.value
    dt = (now_ns - self.last_ns) / 1e9
    self.value = min(other_cap, min(self.value + 2 * dt, max(self.value - 3 * dt, target_kph)))
    self.last_ns = now_ns
    return self.value
