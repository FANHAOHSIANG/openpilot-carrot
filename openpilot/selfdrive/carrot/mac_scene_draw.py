"""Rendering only. Right/forward are Mac ground contact estimates in metres."""
from openpilot.selfdrive.carrot.mac_scene import read_scene
from openpilot.selfdrive.carrot.scene_cells import paint_surface


def draw_world(rl, scene, state, scale_forward):
  points = read_scene()
  shift = scene.scene_shift_x_m
  paint_surface(rl, getattr(points, 'geometry', ((), ())), shift, lambda d: scale_forward(d, state))
  if not points:
    return
  native = [(v.center.x + shift, v.longitudinal_m) for v in scene.vehicles[1:] if v.longitudinal_m is not None]
  body = rl.Color(109, 174, 207, 255)
  glass = rl.Color(40, 67, 93, 255)
  bright = rl.Color(191, 235, 246, 255)
  for kind, right, forward in points:
    # Keep the native lead and its warning colour when the estimates overlap.
    if kind in ('car', 'truck', 'bus', 'motorcycle') and any(
        abs(right - x) < 1.15 and abs(forward - y) < min(4., 2. + .06 * forward) for x, y in native):
      continue
    x, y = right - shift, scale_forward(forward, state)

    def pos(dx, dy, z):
      return rl.Vector3(x + dx, y + dy, z)

    if kind == 'person':
      rl.draw_cylinder_ex(pos(0, 0, .1), pos(0, 0, 1.35), .15, .24, 8, bright)
      rl.draw_sphere(pos(0, 0, 1.55), .16, bright)
    elif kind == 'cone':
      rl.draw_cylinder_ex(pos(0, 0, .03), pos(0, 0, .65), .25, .03, 8, rl.ORANGE)
      rl.draw_cube(pos(0, 0, .3), .31, .31, .07, bright)
    elif kind == 'crosswalk':
      for i in range(-3, 4):
        rl.draw_cube(pos(.45*i, 0, .045), .24, 1.1, .04, bright)
    elif kind in ('bicycle', 'motorcycle'):
      for dy in (-.49, .49):
        rl.draw_cylinder_ex(pos(-.08, dy, .29), pos(.08, dy, .29), .29, .29, 10, glass)
      rl.draw_cube(pos(0, 0, .59), .41 if kind == 'motorcycle' else .12, 1., .33, body)
      rl.draw_sphere(pos(0, -.08, 1.35), .16, bright)
      rl.draw_cube(pos(0, 0, 1.), .33, .33, .48, bright)
    else:
      large = kind != 'car'
      width, length = (2., 5.) if large else (1.72, 3.65)
      rl.draw_cube(pos(0, length/2, .63), width, length, .95, body)
      if kind == 'truck':
        rl.draw_cube(pos(0, 2.1, 1.78), 1.97, 4.1, 1.42, bright)
      else:
        dz, h = (1.63, 1.23) if large else (1.32, .54)
        rl.draw_cube(pos(0, length/2, dz), width-.15, length*.72, h, glass)
        rl.draw_cube(pos(0, length/2, dz+h/2), width-.12, length*.73, .09, bright)
      for dx in (-.36, .36):
        rl.draw_cube(pos(dx*width, 0, .78), .28, .06, .12, bright)


_style_next = 0.
_light = False


def light_inset():
  global _style_next, _light
  import time
  now = time.monotonic()
  if now >= _style_next:
    _style_next = now + 1.
    try:
      from openpilot.common.params import Params
      _light = Params().get("ClusterC4HudStyle") == 4
    except (ImportError, RuntimeError, OSError, ValueError, KeyError, AttributeError):
      _light = False
  return _light


def draw_inset(rl, rect, font):
  """Small perspective map on the built-in display, independent of the video crop."""
  points = read_scene()
  cells, spans = getattr(points, 'geometry', ((), ()))
  if not (points or cells or spans) or rect.width < 450 or rect.height < 230:
    return
  x = int(rect.x + rect.width - 91)
  y = int(rect.y + rect.height * .32)
  light = light_inset()
  ink = rl.Color(28, 54, 85, 255) if light else rl.Color(178, 229, 242, 255)
  panel = rl.Color(236, 240, 245, 230) if light else rl.Color(8, 20, 33, 202)
  rl.draw_rectangle_rounded(rl.Rectangle(x, y, 84, 74), .22, 5, panel)
  if light:
    rl.draw_line_ex(rl.Vector2(x+42, y+65), rl.Vector2(x+42, y+21), 4., rl.Color(39,125,238,126))
  rl.draw_text_ex(font, f'M4  3D   {len(points)}', rl.Vector2(x+9, y+3), 13, 0, ink)
  for i in (-1, 1):
    rl.draw_line(x+42+i*12, y+19, x+42+i*36, y+70, rl.Color(96, 158, 178, 155))
  def project(right, forward):
    depth = 1. - (forward / 60.) ** .55
    return x+42+max(-38, min(38, round(right*(1.1+1.8*depth)))), y+23+round(depth*41)
  for right, distance, height in cells:
    u, v = project(right+.5, distance+.5)
    rl.draw_rectangle(u-1, v-1, 2, 2, rl.Color(22, 214, 236, 234 if height else 96))
  for a, b, _, c, d, _ in spans:
    rl.draw_line(*project(a,b), *project(c,d), rl.Color(190,145,248,210))
  rl.draw_rectangle(x+39, y+65, 7, 6, ink)
  for kind, right, forward in sorted(points, key=lambda item: -item[2]):
    depth = 1. - (forward / 60.) ** .55
    u = x + 42 + round(right * (1.1 + 1.8 * depth))
    v = y + 23 + round(depth * 41)
    r = 2 + round(2 * depth)
    if kind == 'person':
      rl.draw_circle(u, v-4, 2., ink)
      rl.draw_rectangle(u-1, v-2, 3, 5, ink)
    elif kind == 'cone':
      rl.draw_circle(u, v, 2., rl.ORANGE)
    elif kind == 'crosswalk':
      for i in (-1, 0, 1):
        rl.draw_rectangle(u+i*4-1, v, 2, 3, ink)
    elif kind in ('motorcycle', 'bicycle'):
      rl.draw_rectangle(u-1, v-3, 3, 6, rl.SKYBLUE)
    else:
      h = r+2 if kind == 'car' else r+4
      rl.draw_rectangle(u-r, v-h+2, 2*r, h, rl.SKYBLUE)
      rl.draw_rectangle(u-r+1, v-h+3, 2*r-2, 2, rl.DARKBLUE)
