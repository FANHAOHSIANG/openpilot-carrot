"""Read the selected lateral target from one fresh Long Test controlsState event."""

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
  return _BADGES.get(source, _UNKNOWN)
