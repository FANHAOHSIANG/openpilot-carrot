"""Live native PRE observation fields, separate from vehicle control."""


def native_pre_observation(record, now_ns):
  default = {"nativePreObserved": False, "nativePreOutputKph": 0,
             "nativePreTargetKph": 0, "nativePreRawLimitKph": 0,
             "nativePreRemainingM": 0, "nativePreState": "", "nativePreRouteGeneration": 0}
  value = record.get("value")
  item = value.get("native_pre_observation") if isinstance(value, dict) else None
  if not record.get("present") or not isinstance(item, dict) or item.get("schema") != 1 or item.get("control_input") is not False or item.get("scope") != "observation_only":
    return default
  generated, sent, received = item.get("generated_at_ms"), record.get("sent_at_ms"), record.get("received_mono_ns")
  if any(type(v) is not int or v <= 0 for v in (generated, sent, received, now_ns)):
    return default
  if not 0 <= sent - generated < 2000 or not 0 <= now_ns - received < (2000 - (sent - generated)) * 1_000_000:
    return default
  out, target, raw, distance, generation = (item.get(k) for k in ("output_kph", "target_kph", "raw_limit_kph", "remaining_distance_m", "route_generation"))
  if type(out) is not int or not 0 <= out <= 250 or type(raw) is not int or not 0 <= raw <= 250 or type(distance) is not int or not 0 <= distance <= 2_000_000 or type(generation) is not int or not 0 <= generation < 2**64:
    return default
  if target is not None and (type(target) is not int or not 0 <= target <= 250):
    return default
  state = item.get("transition_type")
  if state not in ("None", "RampProtection", "RampToMainline", "MainlineToRamp", "CurveHold", "WaitingForMainlineLimit", "WaitingForConfirmation", "RecoveryTimedOut"):
    return default
  return {"nativePreObserved": True, "nativePreOutputKph": out, "nativePreTargetKph": target or 0,
          "nativePreRawLimitKph": raw, "nativePreRemainingM": distance, "nativePreState": state,
          "nativePreRouteGeneration": generation}
