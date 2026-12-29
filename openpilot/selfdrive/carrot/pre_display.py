"""Read one coherent PRE frame. No route, GPS or preview fallback."""
from typing import NamedTuple


class PreFrame(NamedTuple):
  source: str
  distanceM: int
  capKph: int
  targetKph: int
  progressPct: int


def read_pre(man):
  try:
    if man is None or man.desiredSource != 'pre':
      return None
    data = man.preHud
    frame = PreFrame(data.source, data.distanceM, man.desiredSpeed, data.targetKph, data.progressPct)
    if (frame.source in ('sr', 'amap') and all(type(x) is int for x in frame[1:])
        and 0 < frame.distanceM <= 800 and 0 < frame.capKph <= 160
        and 10 <= frame.targetKph <= 160 and 0 <= frame.progressPct <= 100):
      return frame
  except (AttributeError, ValueError, TypeError):
    pass
  return None


def live_pre(sm, now):
  """Use local receipt time, including the clock adjustment in the JetLink helper."""
  try:
    if sm.valid['carrotMan'] and sm.alive['carrotMan']:
      stamp = sm.recv_time['carrotMan']
      if stamp > 0 and 0 <= now-stamp < .35:
        frame = read_pre(sm['carrotMan'])
        if frame is not None:
          return stamp + .35, frame
  except (AttributeError, KeyError, TypeError, ValueError):
    pass
  return None


def paint_pre(item, now, box, text):
  """300 x 68 design units, painted outside persistent overlays. Fixed metric units."""
  if not item or not 0 < item[0]-now <= .351:
    return
  p = item[1]
  accent = (255, 184, 77, 255)
  white = (248, 251, 255, 255)
  box(0, 0, 300, 68, 11, (11, 23, 37, 245))
  text('PRE   SR' if p.source == 'sr' else 'PRE   AMap', 65, 15, 17, accent)
  text(f'{p.distanceM} m', 164, 15, 18, white)
  text(f'{p.progressPct}%', 255, 15, 17, accent)
  text(str(p.capKph), 62, 41, 29, white)
  text('>', 119, 41, 21, (162, 186, 209, 255))
  text(str(p.targetKph), 174, 41, 29, accent)
  text('km/h', 252, 42, 16, white)
  box(12, 59, 276, 5, 2, (57, 74, 92, 255))
  if p.progressPct:
    box(12, 59, 2.76*p.progressPct, 5, 2, accent)


def publish_pre(serv, man, ego):
  """Decorate only the winning published limit. No speed, control or navigation writes."""
  key = None
  try:
    if man.desiredSource != 'pre' or not 0 < man.desiredSpeed <= 160 or not 0 < ego <= 160:
      return
    if serv.external_navigation_active:
      schedule = serv.exit_schedule
      source = 'amap'
      distance = schedule.tracker.distance
      target = serv.carrot_navi_control.speed.pre_adjust_kph
    else:
      source = 'sr'
      schedule = serv.sr_exit.schedule
      distance = serv.sr_exit.distance
      target = serv.sr_exit.target_kph
    if (schedule.key is None or type(distance) is not int or not 0 < distance <= 800
        or not isinstance(target, (float, int)) or not 10 <= target <= 160 or int(target) != target):
      return
    key = (source, schedule.key)
    if key != getattr(serv, '_pre_hud_key', None):
      serv._pre_hud_start = ego
    start = serv._pre_hud_start
    # Track measured speed, never the distance-law cap. Reaching (or passing)
    # the current goal completes the bar even if integer rounding lags a frame.
    fraction = 1. if ego <= target else (start-ego)/(start-target) if start > target else 0.
    pct = min(100, max(0, round(100*fraction)))
    hud = man.init('preHud')
    hud.distanceM = distance
    hud.targetKph = int(target)
    hud.progressPct = pct
    hud.source = source
  except Exception:  # Isolate the display extension, including capnp schema errors.
    # Older fixtures and display-only readers may lack the extension.
    key = None
  finally:
    serv._pre_hud_key = key


def draw_device_pre(rl, rect, font, sm, now, panel_offset):
  sample = live_pre(sm, now)
  if not sample:
    return
  scale = min(1.5, rect.width / 850, rect.height / 475)
  x = rect.x + 16
  y = rect.y + rect.height - panel_offset - 77 * scale
  if y >= rect.y + 10:
    def box(dx, dy, w, h, radius, color):
      area = rl.Rectangle(x + dx*scale, y + dy*scale, w*scale, h*scale)
      rl.draw_rectangle_rounded(area, min(1., 2*radius/min(w, h)), 8, rl.Color(*color))

    def label(value, dx, dy, size, color):
      font_size = max(10, int(size*scale))
      extent = rl.measure_text_ex(font, value, font_size, 0)
      rl.draw_text_ex(font, value, rl.Vector2(x + dx*scale - extent.x/2, y + dy*scale - extent.y/2),
                      font_size, 0, rl.Color(*color))

    paint_pre(sample, now, box, label)
