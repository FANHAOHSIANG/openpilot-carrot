"""Exit-only PRE schedule and separate diagnostic preview.

Only a confirmed exit on the selected route may retry a rejected advisory.
Neither a change in ego speed nor repeated controller ticks provide new votes.
No independent speed source is filtered here. Preview values are not commands.
"""
import math

from openpilot.selfdrive.carrot.exit_pre import ExitPre

NO_LIMIT_KPH = 250.0
DEFAULT_GAP_PERCENT = 20
MIN_GAP_PERCENT = 10
MAX_GAP_PERCENT = 20
GAP_LIMIT = DEFAULT_GAP_PERCENT / 100  # default for standalone preview callers
GAP_REJECTED = 'gap_over_limit'
GAP_KEY = 'PreSpeedGapPercent'


def normalized_gap_percent(value):
  # Only an unset key gets the default. Corrupt settings take the strictest threshold.
  if value is None:
    return DEFAULT_GAP_PERCENT
  if isinstance(value, bytes):
    if not value.isdigit():
      return MIN_GAP_PERCENT
    value = value.decode('ascii')
  if isinstance(value, str) and len(value) == 2 and value.isascii() and value.isdigit():
    value = int(value)
  if type(value) is int and MIN_GAP_PERCENT <= value <= MAX_GAP_PERCENT:
    return value
  return MIN_GAP_PERCENT


def read_gap_percent(params):
  # Snapshot at service start, never on a control tick. Typed Params.get() can
  # map both a malformed integer and an absent key to None. Distinguish them.
  try:
    if callable(getattr(params, 'get_param_path', None)):
      with open(params.get_param_path(GAP_KEY), 'rb') as f:
        return normalized_gap_percent(f.read(16))
    return normalized_gap_percent(params.get(GAP_KEY))
  except FileNotFoundError:
    return DEFAULT_GAP_PERCENT
  except Exception:
    return MIN_GAP_PERCENT


def _speed(value):
  return type(value) in (int, float) and math.isfinite(value) and value >= 0


class PreAdvisoryGuard:
  def __init__(self, percent=DEFAULT_GAP_PERCENT):
    self.percent = normalized_gap_percent(percent)
    self.session = None
    self.exit_key = None
    self.blocked = False
    self.retry_count = 0
    self.last_sample = None
    self.rejected_pair = None  # read-only diagnostic, never consulted by admit()
    self.reason = 'inactive'

  def select(self, session, ego_kph, native, shared, *, ramp=None):
    """Isolated map review. Without live exit evidence a rejected proposal stays blocked."""
    target = min(native, shared)
    if ramp is not None and target == NO_LIMIT_KPH and _speed(ramp) and _speed(ego_kph) and 10 <= ramp < ego_kph:
      target = ramp
    return target, self.admit(session, ego_kph, target)

  def interrupt(self):
    # A dropout cancels progress. Keep the rejected event and watermark so
    # that toggling a source or replaying a packet cannot release the block.
    self.retry_count = 0

  def _clear_block(self):
    self.blocked = False
    self.rejected_pair = self.last_sample = None
    self.interrupt()

  def _retry(self, sample):
    # Producers can advance asynchronously. Count a pair just once, after
    # BOTH streams have advanced past the last counted or rejected pair.
    if self.exit_key is None or not sample or not self.last_sample:
      return False
    deltas = tuple(x-y for x, y in zip(sample, self.last_sample, strict=True))
    if any(d < 0 for d in deltas):
      self.interrupt()
    elif all(d > 0 for d in deltas):
      self.last_sample = sample
      self.retry_count += 1
    return self.retry_count == 3

  def admit(self, session, ego_kph, target_kph, *, exit_key=None, sample=None, fresh=True):
    """Live callers supply evidence only after all route and proposal gates pass."""
    if not isinstance(session, str) or not session:
      self.interrupt()
      self.reason = 'no_session'
      return NO_LIMIT_KPH
    if not _speed(target_kph) or not 10 <= target_kph < NO_LIMIT_KPH:
      self.interrupt()
      self.reason = 'inactive'
      return NO_LIMIT_KPH
    if not _speed(ego_kph) or ego_kph <= 0:
      self.interrupt()
      self.reason = 'ego_unavailable'
      return NO_LIMIT_KPH
    if session != self.session or (exit_key is not None and exit_key != self.exit_key):
      self.session, self.exit_key = session, exit_key
      self._clear_block()
    if abs(target_kph - ego_kph) > self.percent / 100 * ego_kph + 1e-9:
      self.interrupt()
      if not self.blocked:
        self.rejected_pair = (ego_kph, target_kph)
        self.reason = GAP_REJECTED
      else:
        self.reason = 'session_latched'  # Keep the SR129 wire vocabulary.
      self.blocked = True
      if sample:
        self.last_sample = tuple(map(max, sample, self.last_sample)) if self.last_sample else sample
      return NO_LIMIT_KPH
    if self.blocked:
      self.reason = 'session_latched'
      if exit_key is None or target_kph >= ego_kph:
        self.interrupt()
        return NO_LIMIT_KPH
      if not fresh or not self._retry(sample):
        return NO_LIMIT_KPH
      self._clear_block()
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

  def __init__(self, percent=DEFAULT_GAP_PERCENT):
    self.tracker = RouteExit()
    self.split = self.last_split_remaining = None
    self.guard = PreAdvisoryGuard(percent)
    self.reason = 'inactive'
    self.clear_rate()

  def clear_rate(self):
    self.key = self.value = self.last_ns = None
    return NO_LIMIT_KPH

  def withdraw(self):
    self.guard.interrupt()
    return self.clear_rate()

  def update(self, sm, navi, enabled, now_ns):
    raw = self.tracker.observe(sm, navi, enabled, now_ns)
    self.reason = self.tracker.reason
    if raw == NO_LIMIT_KPH:
      return self.withdraw()
    # Require a validated highway road limit, never substitute it for a proposal.
    if navi.speed.road_limit_kph is None or navi.speed.road_limit_kph <= 85:
      self.reason = 'no_highway_limit'
      return self.withdraw()
    # The same navigation cue can span multiple fresh carState frames.
    ego = sm['carState'].vEgo * 3.6
    if raw == ego and self.key != self.tracker.last.key:
      self.reason = 'not_lower'
      return self.withdraw()
    # The tracker requires a named off-ramp, active guidance and three
    # consistent approaches. A current through instruction vetoes next.
    v = self.tracker.last
    # Repeated names can occur on the same route. After passing the old
    # split a newly confirmed downstream exit starts its own event.
    if self.split is None or self.split[0] != v.key or v.remaining < self.last_split_remaining - 5:
      self.split = (v.key, v.remaining - v.distance)
    self.last_split_remaining = v.remaining - v.distance
    meta = sm['carrotNavi'].speed.meta
    # Current and next have independent sequence counters. RouteExit checks
    # the cue sequence. Compare times across a next-to-current handoff.
    sample = (v.timestamp, v.received, meta.sequence, meta.sourceTimestampMillis,
              meta.receivedMonoTimeNanos, navi.speed.pre_adjust_deadline_ns)
    target = self.guard.admit(navi.session_id, ego, raw, exit_key=self.split, sample=sample)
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
