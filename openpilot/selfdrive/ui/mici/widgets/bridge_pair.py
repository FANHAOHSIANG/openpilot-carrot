"""Physical approval only. Do not display or accept pairing while on-road."""
import time
import pyray as rl

from openpilot.selfdrive.carrot import sr_pair
from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialogBase
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight


def parked():
  return ui_state.is_offroad() and not (ui_state.ignition or ui_state.started or ui_state.engaged)


class PairPrompt(BigDialogBase):
  def __init__(self, request):
    super().__init__()
    self.request = request
    self.done = False
    self.press = None
    self.buttons = []
    self.ready = time.monotonic()+.8

  def finish(self, allow):
    if not self.done:
      self.done = True
      try:
        sr_pair.decide(self.request, allow and parked())
      except OSError:
        pass

  def hide_event(self):
    self.finish(False)
    super().hide_event()

  def _handle_mouse_press(self, pos):
    self.press = self.hit(pos) if time.monotonic() >= self.ready else None

  def hit(self, pos):
    for index, box in enumerate(self.buttons):
      if rl.check_collision_point_rec(pos, box):
        return index
    return None

  def _handle_mouse_release(self, pos):
    if self.press is not None and self.hit(pos) == self.press and not self.is_dismissing:
      self.finish(self.press == 1)
      self.dismiss()
    self.press = None

  def _render(self, rect):
    if not parked() or self.request['until'] <= time.monotonic():
      self.finish(False)
      self.dismiss()
      return
    font = gui_app.font(FontWeight.BOLD)
    w, h = rect.width, rect.height

    def label(text, x, y, size):
      width = rl.measure_text_ex(font, text, size, 1).x
      rl.draw_text_ex(font, text, rl.Vector2(rect.x+x-width/2, rect.y+y), size, 1, rl.WHITE)

    mac = self.request.get("role") == "mac116"
    label("Pair Mac Vision?" if mac else "Pair Carrot Bridge?", w*.5, h*.10, int(min(w/12, h*.14)))
    code = self.request['code']
    label(code[:4]+'  '+code[4:], w*.5, h*.26, int(min(w/7, h*.22)))
    label("Share ROAD + WIDE with Mac" if mac else "Match code to replace key", w*.5, h*.51, int(min(w/16, h*.105)))
    self.buttons = []
    for i, name in enumerate(('Deny', 'Allow')):
      x = (.25+.5*i)*w
      box = rl.Rectangle(rect.x+x-w*.22, rect.y+h*.67, w*.44, h*.27)
      self.buttons.append(box)
      rl.draw_rectangle_rounded(box, .4, 8, rl.Color(19, 122, 107, 255) if i else rl.DARKGRAY)
      label(name, x, h*.73, int(min(w/10, h*.15)))


class PairMonitor:
  def __init__(self):
    self.last = None
    self.next = 0.

  def poll(self, owner):
    if time.monotonic() < self.next:
      return
    self.next = time.monotonic()+.5
    if gui_app.get_active_widget() is not owner or not parked():
      return
    req = sr_pair.pending()
    if req and req['id'] != self.last:
      self.last = req['id']
      gui_app.push_widget(PairPrompt(req))
