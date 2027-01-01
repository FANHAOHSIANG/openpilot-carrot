"""Draw an experimental side-window marker only. No model dependencies in UI."""
import json
import time
from openpilot.selfdrive.vasm import MAX_AGE, STATE, requested

OFF = (False, False)


def remaining(now, path):
  try:
    ts, left, right, *stamps = json.loads(path.read_bytes()[:128])
    if not stamps:
      stamps = [ts,ts]
    if (type(ts) is int and 0 < ts <= now and len(stamps)==2 and
        type(left) is bool and type(right) is bool and all(type(t) is int and 0<=t<=ts for t in stamps)):
      return tuple(max(0,(MAX_AGE-now+t)//1_000_000) if active and t else 0
                   for active,t in zip((left,right),stamps))
  except (ValueError, TypeError, OSError):
    pass
  return 0,0


def read(now, path=STATE):
  return tuple(ms>0 for ms in remaining(now,path))


def boxes(x, y, w, h, sides):
  # Rounded dark tile, priority edge stripe and DM label. Relative to camera, not the sidebar.
  unit = max(1, round(h / 240))
  for i, active in enumerate(sides):
    if active:
      yield int(x + (14*unit if not i else w-48*unit)), int(y + .52*h), unit, i


def draw(rl, rect, car=None):
  try:
    if not STATE.is_file() or not requested():
      return
    sides = read(time.monotonic_ns())
    oem = (bool(getattr(car, 'leftBlindspot', False)), bool(getattr(car, 'rightBlindspot', False)))
    sides = tuple(a or b for a, b in zip(sides, oem))
    for x, y, u, i in boxes(rect.x, rect.y, rect.width, rect.height, sides):
      color = rl.Color(255, 65, 65, 255) if oem[i] else rl.Color(255, 153, 25, 255)
      rl.draw_rectangle_rounded(rl.Rectangle(x,y,34*u,20*u), .45, 6, rl.Color(5,25,39,230))
      rl.draw_rectangle(x+(29 if i else 3)*u, y+4*u, 2*u, 12*u, color)
      rl.draw_text('BS' if oem[i] else 'DM', x+(6 if i else 9)*u, y+4*u, 12*u, color)
  except (OSError, AttributeError, TypeError, ValueError, OverflowError):
    return


def packet():
  left,right = remaining(time.monotonic_ns(),STATE)
  if (left or right) and requested():
    # Legacy displays share one deadline. Use the earlier one.
    return [bool(left),bool(right),min(t for t in (left,right) if t)]
  return None
