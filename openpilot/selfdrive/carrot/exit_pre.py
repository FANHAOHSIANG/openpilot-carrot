"""Validate a named upcoming Amap exit for native PRE only.

An absent turn must stay absent for driving directions, ATC, lanes and steering.
Only the provider's existing short-lived, authorized native advisory can be used.
"""
from __future__ import annotations

import math
from typing import NamedTuple

from openpilot.selfdrive.carrot.carrot_pre_adjust import MAX_AGE_MS, NO_LIMIT_KPH, valid_target

OFF_RAMPS = frozenset((101, 102, 104, 105, 111, 112, 114, 115, 1006, 1007))


class Evidence(NamedTuple):
  key: tuple
  seq: int
  timestamp: int
  received: int
  distance: int
  remaining: int
  speed: float


class ExitPre:
  # The base tracker is next-only. Explicit subclasses may also accept a current exit.
  review_current = False
  allow_equal = False

  def __init__(self):
    self.reset()

  def reset(self):
    self.last = None
    self.count = 0
    self.distance = 0
    self.reason = 'no_exit'
    return NO_LIMIT_KPH

  @classmethod
  def _evidence(cls, msg, now_ns, ego):
    if (msg.schemaVersion != 1 or not msg.connected or not msg.sessionId or
        not msg.navigationStatus.guidanceActive or msg.navigationStatus.offRoute or
        not msg.navigationStatus.routePresent or (msg.guidanceCurrent.meta.present and not cls.review_current)):
      return None
    step = msg.guidanceCurrent if msg.guidanceCurrent.meta.present else msg.guidanceNext
    route, lane, car = msg.route, msg.laneCurrent, msg.vehicle
    if (step.turnType not in OFF_RAMPS or not 0 < step.distanceM <= 1200 or not lane.roadCategoryValid or
        lane.roadCategory not in (0, 1) or car.virtualGps or not 0 < ego <= 160 or
        not math.isfinite(car.speedKph) or abs(car.speedKph-ego) > 12):
      return None
    name = step.roadName.strip()
    if (not name or name != step.nearDirection.strip() or name not in step.mainText or
        not any(k in name for k in ('交流道', '出口', '匝道')) or
        not step.distanceM <= route.remainingDistanceM <= route.totalDistanceM):
      return None
    for item in (step, route, lane, msg.navigationStatus, car):
      meta = item.meta
      if (not meta.present or meta.sequence <= 0 or meta.sourceTimestampMillis <= 0 or
          meta.receivedMonoTimeNanos <= 0 or not 0 <= now_ns-meta.receivedMonoTimeNanos < 1_500_000_000):
        return None
    stamp = step.meta.sourceTimestampMillis
    key = (msg.sessionId, route.totalDistanceM, step.turnType, name)
    return Evidence(key, step.meta.sequence, stamp, step.meta.receivedMonoTimeNanos,
                    step.distanceM, route.remainingDistanceM, ego)

  def observe(self, sm, navi, enabled, now_ns):
    try:
      return self._observe(sm, navi, enabled, now_ns)
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
      return self.reset()

  def _observe(self, sm, navi, enabled, now_ns):
    if not enabled or navi is None or (navi.current.present and not self.review_current):
      return self.reset()
    cue = navi.current if navi.current.present else navi.next
    if (not cue.present or
        not navi.vehicle.present or not navi.guidance_active or navi.off_route or not navi.route.present or
        not all(sm.valid[s] and sm.alive[s] for s in ('carState', 'carrotNavi'))):
      return self.reset()
    car, msg = sm['carState'], sm['carrotNavi']
    if (not car.canValid or car.canTimeout or str(car.gearShifter) != 'drive' or
        not 0 <= now_ns-sm.logMonoTime['carrotNavi'] < 1_500_000_000 or
        not 0 <= now_ns-sm.logMonoTime['carState'] < 300_000_000):
      return self.reset()
    v = self._evidence(msg, now_ns, car.vEgo*3.6)
    if (v is None or navi.session_id != msg.sessionId or navi.current.present != msg.guidanceCurrent.meta.present or
        cue.sequence != v.seq or cue.turn_type != v.key[2] or cue.distance_m != v.distance):
      return self.reset()
    if any(abs(item.meta.sourceTimestampMillis-v.timestamp) > 500 for item in (msg.route, msg.navigationStatus)):
      # Navi V2 streams may arrive on adjacent ticks. Retain evidence for
      # at most 200 ms of assembly, never the previous speed or distance.
      if (self.last and v.key == self.last.key and v.seq > self.last.seq and
          0 <= now_ns-v.received < 200_000_000):
        self.distance, self.reason = 0, 'sync'
        return NO_LIMIT_KPH
      return self.reset()
    p = self.last
    if p is None or v.key != p.key:
      self.count = 1
    elif v.seq == p.seq:
      if v[:-1] != p[:-1]:
        return self.reset()
    else:
      dt = (v.timestamp-p.timestamp)/1000
      moved = p.distance-v.distance
      if 0 < dt <= 1.5 and v.seq > p.seq and v.received > p.received and moved == 0 and p.remaining == v.remaining:
        self.distance, self.reason = 0, 'stationary'
        return NO_LIMIT_KPH
      if (v.seq < p.seq or not .1 <= dt <= 2.4 or not 0 < v.received-p.received <= 2_400_000_000 or
          abs((p.remaining-v.remaining)-moved) > 5 or moved <= 0 or
          abs(moved-dt*(v.speed+p.speed)/7.2) > max(6., .25*moved)):
        return self.reset()
      self.count = min(3, self.count+1)
    if not p or v.seq != p.seq or v.key != p.key:
      self.last = v
    self.distance = v.distance if self.count >= 3 and v.distance <= 800 else 0
    if not self.distance:
      self.reason = 'checking'
      return NO_LIMIT_KPH
    self.reason = 'no_policy'
    speed = navi.speed
    target = speed.pre_adjust_kph
    # No road-limit substitution, guessed ramp speed, or revival of withdrawn permission.
    meta = msg.speed.meta
    if (not speed.present or not meta.present or not valid_target(target) or not msg.speed.preAdjustValid or
        meta.sequence <= 0 or meta.sourceTimestampMillis <= 0 or not 0 < meta.receivedMonoTimeNanos <= now_ns or
        speed.pre_adjust_deadline_ns != msg.speed.preAdjustDeadlineMonoTimeNanos or
        speed.pre_adjust_deadline_ns-meta.receivedMonoTimeNanos > MAX_AGE_MS*1_000_000 or
        msg.speed.preAdjustKph != target or meta.sequence != speed.sequence or
        not 0 < speed.pre_adjust_deadline_ns-now_ns <= MAX_AGE_MS*1_000_000 or
        abs(meta.sourceTimestampMillis-v.timestamp) >= MAX_AGE_MS):
      return NO_LIMIT_KPH
    # The mainline policy often stays at 110. Never accelerate to follow it.
    if (target > v.speed or (target == v.speed and not self.allow_equal) or
        (speed.road_limit_kph is not None and (speed.road_limit_kph <= 85 or target >= speed.road_limit_kph))):
      self.reason = 'not_lower'
      return NO_LIMIT_KPH
    self.reason = 'proposal'
    return float(target)
