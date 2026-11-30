"""Read-only view of existing HKG steering observations. No control or Params writes."""
import json
import math

_FIELDS = ("requested", "command", "targetAngle", "angle", "angleRate", "base", "ceiling", "up", "down")
_REASONS = frozenset(("off", "inactive", "can", "fault", "driver", "stationary", "gear", "factory", "model",
                      "invalid", "demand", "qualifying", "following", "taper", "ceiling", "request_cut", "rate_or_yield"))

def finite(value):
  return type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1e12

def public_status(raw, now, enabled):
  out = {"recording": False, "current": {}, "samples": None, "scope": "observe_only"}
  if not enabled:
    return out
  try:
    if isinstance(raw, (str, bytes)):
      if len(raw) > 8192:
        return out
      raw = json.loads(raw)
    if not isinstance(raw, dict) or raw.get("version") != 1 or raw.get("control") != "torque" or raw.get("enabled") is not True:
      return out
    stamp = raw.get("monotonic")
    if not finite(now) or not finite(stamp) or not 0 <= now - stamp <= 3:
      return out
    current, stats = raw.get("current"), raw.get("stats")
    if not isinstance(current, dict) or not isinstance(stats, dict):
      return out
    samples = stats.get("samples")
    if type(samples) is not int or not 0 <= samples <= 2**31-1:
      return out
    reason = current.get("reason")
    if not isinstance(reason, str) or reason not in _REASONS:
      return out
    values = {key: current[key] for key in _FIELDS if finite(current.get(key))}
    if not all(key in values for key in ("requested", "command", "base", "ceiling")):
      return out
    return {**out, "recording": True, "current": {"reason": reason, **values}, "samples": samples}
  except (TypeError, ValueError, OverflowError):
    return out
