"""Read the selected lateral target from one fresh controlsState event."""

import math

_UNKNOWN = ("--", (174, 186, 201))
_BADGES = {
  "parallax": ("PX", (92, 239, 160)),
  "model": ("MODEL", (109, 190, 255)),
  "centering": ("V1.5", (209, 159, 255)),
  "lane": ("LANE", (255, 215, 94)),
  "off": ("OFF", (225, 231, 238)),
}


def steering_badge(sm, started_frame, now_ns):
  key = "controlsState"
  if not (sm.valid[key] and sm.alive[key] and sm.recv_frame[key] >= started_frame
          and 0 < sm.logMonoTime[key] <= now_ns and now_ns - sm.logMonoTime[key] <= 200_000_000):
    return _UNKNOWN
  state = sm[key]
  if not getattr(state, "parallaxSteeringStatusValid", False):
    return _UNKNOWN
  # Do not guess from the cruise, lane mode or curve-centering enable flags.
  try:
    source = str(getattr(state, "steeringTargetSource", "unknown"))
  except RuntimeError:  # pycapnp cannot name an enum value from a newer schema
    return _UNKNOWN
  # Cross-check the same event only. A pending correction can coexist with PX.
  if getattr(state, "parallaxSteeringActive", None) != (source == "parallax"):
    return _UNKNOWN
  if source == "centering":
    delta = getattr(state, "modelCurveCenteringDelta", 0.0)
    if not delta or not math.isfinite(delta):
      return _UNKNOWN
  return _BADGES.get(source, _UNKNOWN)


_CLUSTER_COLORS = dict(_BADGES.values())


def cluster_steering_sample(sm, now_ns):
  """Keep the event timestamp so repeated draws cannot extend its lifetime."""
  try:
    label, _ = steering_badge(sm, 0, now_ns)
    return label, sm.logMonoTime["controlsState"] if label != "--" else 0
  except (AttributeError, KeyError, IndexError, TypeError, ValueError, RuntimeError, OverflowError):
    return "--", 0


def cluster_badge(sample, now_ns):
  if isinstance(sample, tuple) and len(sample) == 2:
    label, stamp = sample
    if (isinstance(label, str) and label in _CLUSTER_COLORS and type(stamp) is int
        and 0 < stamp <= now_ns <= stamp + 200_000_000):
      return label, _CLUSTER_COLORS[label]
  return _UNKNOWN
