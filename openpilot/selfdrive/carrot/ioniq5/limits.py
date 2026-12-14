"""Offline IONIQ 5 eligibility and limiter comparison. Never edit controller params."""
from copy import copy
from math import isfinite
from opendbc.car import apply_driver_steer_torque_limits
from opendbc.car.hyundai.values import CAR, CarControllerParams, HyundaiFlags as F


def audit(cp, limits, *, enabled=False, verified=False, fresh=False, active=False, fault=True, override=True,
          request=None, previous=None, driver=None, host=None):
  def event(reason, candidate=None):
    return dict(reason=reason, request=request, host=host, candidate=candidate, panda=None)
  if not enabled:
    return event('disabled')
  if not verified or cp is None:
    return event('unknown_config')
  flags = cp.flags
  required = F.CANFD | F.CANFD_HDA2 | F.CAMERA_SCC
  if (cp.carFingerprint != CAR.HYUNDAI_IONIQ_5 or cp.steerControlType != 'torque' or
      flags & required != required or flags & F.ANGLE_CONTROL or cp.dashcamOnly or cp.notCar):
    return event('not_applicable')
  if not active or not fresh or fault or override:
    return event('unavailable')
  if (not all(type(x) is int for x in (request,previous,host)) or
      type(driver) not in (float,int) or not isfinite(driver)):
    return event('missing_sample')
  base, shadow = CarControllerParams(cp), copy(limits)
  for key in ('STEER_MAX','STEER_DELTA_UP','STEER_DELTA_DOWN'):
    current = getattr(limits, key)
    if type(current) is not int or current <= 0:
      return event('invalid_limit')
    setattr(shadow, key, min(current, getattr(base,key)))
  if abs(previous) > shadow.STEER_MAX:
    return event('prior_outside_bound')
  # Do not create greater magnitude, reverse a host command, or slow a safety reduction.
  value = apply_driver_steer_torque_limits(request,previous,driver,shadow)
  if abs(value) > abs(host) or value*host < 0:
    return event('retain_host',host)
  return event('bounded' if host != value else 'same',value)

def observe_snapshot(cp, raw, now, enabled):
  """Read LowSpeedSteerStatus only; do not recover config from a settings override."""
  from opendbc.car.hyundai.steering_observations import decode
  if not enabled:
    return {'reason':'disabled'}
  if cp is None or cp.brand != 'hyundai' or cp.carFingerprint != CAR.HYUNDAI_IONIQ_5:
    return {'reason':'unknown_config'}
  try:
    data = decode(raw, cp.carFingerprint)
    if not data or data.get('enabled') is not True:
      return {'reason':'missing_sample'}
    stamp = data['monotonic']
    if type(stamp) not in (int,float) or not 0 < stamp or not 0 <= now-stamp <= 1.25:
      return {'reason':'stale'}
    v = data['current']
    if v.get('usable') is not True or v['reason'] != 'demand':
      return {'reason':'unavailable'}
    if any(type(v[k]) is not int or abs(v[k]) > 100000 for k in ('base','up','down','requested','command','previous')):
      return {'reason':'missing_sample'}
    limits = CarControllerParams(cp)
    limits.STEER_MAX, limits.STEER_DELTA_UP, limits.STEER_DELTA_DOWN = v['base'],v['up'],v['down']
    return audit(cp, limits, enabled=True, verified=True, fresh=True, active=True, fault=False, override=False,
                 request=v['requested'], previous=v['previous'], driver=v['driver'], host=v['command'])
  except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
    return {'reason':'invalid'}
