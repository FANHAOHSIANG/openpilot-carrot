"""Draw an experimental side-window marker only. No model dependencies in UI."""
import json
import time
from openpilot.selfdrive.vasm import MAX_AGE, STATE, requested

OFF = (False, False)


def read(now, path=STATE):
  try:
    with path.open('rb') as f:
      stamp, left, right = json.loads(f.read(128))
    if (type(stamp) is int and type(left) is bool and type(right) is bool and
        0 < stamp <= now and now - stamp < MAX_AGE):
      return left, right
  except (ValueError, TypeError, OSError):
    pass
  return OFF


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
  """Only positive observations, with remaining lifetime in milliseconds."""
  try:
    ts, left, right = json.loads(STATE.read_bytes()[:128])
    age = time.monotonic_ns()-ts
    if (type(ts) is int and 0 <= age < MAX_AGE and type(left) is bool and type(right) is bool
        and (left or right) and requested()):
      return [left, right, (MAX_AGE-age)//1_000_000]
  except (OSError, TypeError, ValueError, OverflowError):
    pass
  return None
