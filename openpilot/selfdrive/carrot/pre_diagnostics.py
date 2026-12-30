"""Bounded observation of PRE arbitration, after speed selection. No GPS points or route identifiers."""
import math

from openpilot.selfdrive.carrot.pre_advisory_guard import GAP_REJECTED, MAX_GAP_PERCENT, MIN_GAP_PERCENT, NO_LIMIT_KPH

REASONS = frozenset("""
  inactive invalid_input no_gps config car_stale can gear standstill brake gas long_inactive disengaged external_nav
  gps_invalid gps_stale gps_accuracy gps_heading gps_speed no_data no_route unpaired route_stale off_route replanning
  waiting no_exit too_far not_ramp no_profile road_type invalid_limit geometry no_projection lateral heading ambiguous
  progress distance timing motion checking not_lower no_session session_latched ego_unavailable exit_rate disabled
  mode_off sync stationary no_policy no_highway_limit proposal within_gap unknown
""".split()) | {GAP_REJECTED}
SOURCES = frozenset("""
  none pre road route vturn atc atc2 turn cam bump gas other section police waze hda_atc hda_section hda
  hda_bump hda_ramp hda_curve school
""".split())
FIELDS = dict(egoKph=249, distanceM=1200, routeM=850, targetKph=249, proposalKph=249, mainKph=249,
              capKph=249, desiredKph=249, lateralDm=65534, gpsAccDm=65534, gpsAgeMs=65534,
              headingDeg=180, count=3, gapBp=65534, limitBp=10000, latchedGapBp=65534)


def _gap(ego, proposal):
  return min(65534, round(10000 * abs(proposal-ego) / ego))


def _external(serv, ego):
  schedule = serv.exit_schedule
  tracker = schedule.tracker
  data = {'reason': schedule.reason, 'count': tracker.count}
  if tracker.distance:
    data['distanceM'] = tracker.distance
  # Never treat a rejected/stale navigation policy as a real target.
  if tracker.reason == 'proposal' and serv.carrot_navi_active:
    speed = serv.carrot_navi_control.speed
    candidate = speed.pre_adjust_kph
    data.update(targetKph=candidate, proposalKph=candidate, mainKph=speed.road_limit_kph)
    if ego > 0:
      data['gapBp'] = _gap(ego, candidate)
  return data, schedule.guard


def publish_diag(serv, man, sm, pre_speed):
  """Write one versioned payload. Failure to observe must not interrupt the service."""
  external = bool(serv.external_navigation_active)
  enabled = bool(getattr(serv, 'sr_exit_enabled', False))
  mode = int(serv.autoNaviSpeedCtrlMode)
  ego = sm['carState'].vEgo * 3.6 if sm.valid['carState'] and sm.alive['carState'] else None
  guard = None
  if not external and not enabled:
    data = {'reason': 'disabled'}
  elif mode <= 0:
    data = {'reason': 'mode_off'}
  elif external:
    data, guard = _external(serv, ego or 0)
  else:
    data, guard = dict(serv.sr_exit.diag), serv.sr_exit.schedule.guard
  # A single rejected frame may fall between SR polls. Carry the original
  # gap on later latched ticks only, never as a fresh proposal for a new trip.
  if guard and guard.blocked and data['reason'] in (GAP_REJECTED, 'session_latched') and guard.rejected_pair:
    data['latchedGapBp'] = _gap(*guard.rejected_pair)
    data['count'] = guard.retry_count  # During a block, report fresh exit votes, not tracker warm-up.
  percent = (guard or serv.exit_schedule.guard).percent
  data.update(limitBp=percent * 100, egoKph=ego, desiredKph=man.desiredSpeed, capKph=pre_speed)
  selected = man.desiredSource if man.desiredSpeed < NO_LIMIT_KPH else 'none'
  row = man.init('preDiag')
  row.source = 'amap' if external else 'sr'
  row.selected = selected if selected in SOURCES else 'other'
  row.reason = data['reason'] if data['reason'] in REASONS else 'unknown'
  row.enabled = enabled
  row.mode = max(0, min(255, mode))
  if sm.valid.get('carControl') and sm.alive.get('carControl'):
    row.longState = 2 if sm['carControl'].longActive else 1
  for name, maximum in FIELDS.items():
    value = data.get(name)
    if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= maximum:
      setattr(row, name, round(value))
  row.v = 1  # last write commits a complete record


def read_diag(man):
  """An old, incomplete or malformed message cannot supply a fresh diagnostic."""
  row = man.preDiag
  if (row.v != 1 or row.source not in ('sr', 'amap') or row.reason not in REASONS or
      row.selected not in SOURCES or row.longState > 2 or row.limitBp % 100 or
      not MIN_GAP_PERCENT * 100 <= row.limitBp <= MAX_GAP_PERCENT * 100):
    return None
  result = dict(v=1, source=row.source, reason=row.reason, selected=row.selected, enabled=row.enabled, mode=row.mode)
  if row.longState:
    result['longActive'] = row.longState == 2
  for name, maximum in FIELDS.items():
    value = getattr(row, name)
    if value != 65535:
      if not 0 <= value <= maximum:
        return None
      result[name] = value
  return result
