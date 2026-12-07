"""Validation for display-only Mac HUD controls. Never changes vehicle control."""
import math

HUD_WARP_LIMITS = {
  "ClusterMacHudWarpStyle": (0, 2, 0),
  "ClusterMacHudWarpThresholdSource": (0, 1, 0),
  "ClusterMacHudWarpOnAccel": (5, 40, 18),  # tenths of m/s²
  "ClusterMacHudWarpOffAccel": (1, 39, 12),
  "ClusterMacHudWarpDwellMs": (300, 2000, 350),
}


def hud_integer(value):
  # UI sends integer values, Params may return decimal strings. Do not round.
  if isinstance(value, bool) or not isinstance(value, (str, int, float)):
    raise ValueError("HUD 特效設定必須是有限整數 / integer required")
  try:
    number = float(value)
  except (ValueError, OverflowError):
    raise ValueError("HUD 特效設定必須是有限整數 / integer required") from None
  if not math.isfinite(number) or not number.is_integer():
    raise ValueError("HUD 特效設定必須是有限整數 / integer required")
  return int(number)


def validate_hud_effect_update(name, value, read_values):
  """Validate before generic clamping; bad pairs do not silently change meaning."""
  if name not in HUD_WARP_LIMITS:
    return
  lo, hi, _ = HUD_WARP_LIMITS[name]
  number = hud_integer(value)
  if not lo <= number <= hi:
    raise ValueError(f"HUD 特效設定超出範圍 / outside range {lo}–{hi}")
  # Local/off selection remains available even when stored Web values are bad.
  check_pair = name in ("ClusterMacHudWarpOnAccel", "ClusterMacHudWarpOffAccel")
  if name == "ClusterMacHudWarpThresholdSource" and number == 1:
    check_pair = True
  if not check_pair:
    return
  keys = ("ClusterMacHudWarpOnAccel", "ClusterMacHudWarpOffAccel", "ClusterMacHudWarpDwellMs")
  defaults = {key: HUD_WARP_LIMITS[key][2] for key in keys}
  current = read_values(list(keys), defaults)
  current = {**current, name: number}
  parsed = {}
  for key in keys:
    v = hud_integer(current.get(key, defaults[key]))
    low, high, _ = HUD_WARP_LIMITS[key]
    if not low <= v <= high:
      raise ValueError("HUD Web 門檻不完整或超出範圍，請先修正 / invalid threshold group")
    parsed[key] = v
  if parsed[keys[1]] + 1 > parsed[keys[0]]:
    raise ValueError("退出加速度須比啟動值低至少 0.1 m/s²；降低啟動值前請先降低退出值 / release must be at least 0.1 below start")
