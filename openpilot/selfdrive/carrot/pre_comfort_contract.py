"""Offline PRE arbitration contract; not connected to longitudinal control.

A single existing PRE limit is not evidence of a separate comfort target
and a necessary ramp speed ceiling. Unknown mandatory caps must not be
replaced with a more permissive smoothed value.
"""
import math


def _speed(v):
  return type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 250


def preview_arbitration(raw_pre, comfort_preview, mandatory_pre_cap, other_cap):
  """Return a diagnostic comparison, never a vehicle command.

  mandatory_pre_cap must come from an independently established ramp
  constraint; the current Navi v2 payload does not supply that constraint.
  None means unseparated/unknown, not 'no restriction'.
  """
  if not _speed(raw_pre) or not _speed(other_cap):
    return None
  split_available = _speed(mandatory_pre_cap)
  fallback = min(raw_pre, other_cap)
  if not split_available or not _speed(comfort_preview):
    return {"preview_kph": fallback, "original_kph": fallback,
            "reason": "no_independent_cap_or_preview", "control_usable": False}
  preview = min(comfort_preview, mandatory_pre_cap, other_cap)
  return {"preview_kph": preview, "original_kph": fallback,
          "reason": "separate_cap_candidate", "control_usable": False}


def road_class(road_limit_kph):
  """Use road limit alone; this is a policy classification, not ramp evidence."""
  if type(road_limit_kph) is not int or not 10 <= road_limit_kph <= 200:
    return "unknown"
  return "highway" if road_limit_kph > 85 else "ordinary"
