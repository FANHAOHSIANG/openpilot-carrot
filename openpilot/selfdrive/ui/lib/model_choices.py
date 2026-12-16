"""Native entry points for the same offroad observation profiles used by Carrot Web."""
import threading
import time

from openpilot.common import sunny_models as models

FIELDS = {'small': ('小模型', 'Small model'), 'large': ('大模型', 'Large model'), 'primary': ('優先順序', 'GPU priority')}


class ModelChoices:
  def __init__(self, params, language=lambda: 'zh-CHT'):
    self.params = params
    self.language = language
    self.busy = False
    self.message = ''
    self.current = {}
    self.names = {}
    self.next_refresh = 0.
    self.refresh()

  def text(self, zh, en):
    # Inter has no Chinese glyphs on a device using a Latin locale.
    return zh if self.language().startswith('zh') else en

  def refresh(self, *, force=True):
    # Mobile and Web share one preferences file. Avoid parsing the model catalog
    # from every row's render callback and pick up external edits while visible.
    now = time.monotonic()
    if not force and (self.busy or now < self.next_refresh):
      return
    self.next_refresh = now + 1.
    try:
      if not self.names:
        items = models.model_items()
        self.names = {field: {key: name for big, key, name in items if big == (field == 'large')} for field in ('small', 'large')}
      current = models.selection()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
      # Broken optional metadata must not prevent access to the device settings.
      self.current = {}
      self.message = self.text('模型清單無法讀取', 'Catalog unavailable')
      return
    if current != self.current:
      self.message = self.text('僅供觀察', 'Observer only')
    self.current = current

  def options(self, field):
    if field == 'primary':
      return {'auto': self.text('優先外接 GPU', 'Prefer external GPU'), 'internal': self.text('只用內建 GPU', 'Internal GPU only')}
    return self.names.get(field, {})

  def label(self, field):
    self.refresh(force=False)
    return self.options(field).get(self.current.get(field), '')

  def enabled(self):
    return bool(self.current) and not self.busy and models.parked(self.params)

  def choose(self, field, key, *, expected=None):
    if not self.enabled():
      return
    self.refresh()
    if not self.enabled():
      return
    if expected is not None and expected != self.current.get(field):
      self.message = self.text('設定已變更，請重選', 'Changed. Reselect')
      return
    self.busy = True
    self.message = self.text('準備中', 'Preparing')

    def progress(phase, _, received, total):
      self.message = f'{received * 100 // total}%' if phase == 'downloading' and total else self.text('下載與驗證中', 'Verifying')

    def work():
      try:
        models.choose(field, key, lambda: models.parked(self.params), progress, expected=expected)
        self.refresh()
        if self.current:
          self.message = self.text('下次開機觀察', 'Next boot only')
      except Exception:
        self.message = self.text('未完成，請檢查停駛狀態與網路', 'Check parking and network')
      finally:
        self.busy = False

    threading.Thread(target=work, name='model-selection', daemon=True).start()


def device_items(params):
  from openpilot.system.ui.lib.application import gui_app, FontWeight
  from openpilot.system.ui.lib.multilang import multilang
  from openpilot.system.ui.widgets import DialogResult
  from openpilot.system.ui.widgets.list_view import button_item
  from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
  selector = ModelChoices(params, lambda: multilang.language)
  text = selector.text

  def title(field):
    return text('觀察 · ', 'Observer / ') + text(*FIELDS[field])

  def show(field):
    selector.refresh()
    if not selector.enabled():
      return
    expected = selector.current[field]
    options = selector.options(field)
    labels = {key: f'{i:02}  {name}' for i, (key, name) in enumerate(options.items(), 1)}

    # The stock dialog disables confirming the highlighted option. Give users
    # a distinct retry action for an interrupted download or missing cache.
    retry = text('驗證與修復目前模型', 'Verify and repair current model')
    if field != 'primary' and expected != 'cd210':
      labels[None] = retry

    def finish(result):
      if result == DialogResult.CONFIRM:
        key = next(key for key, name in labels.items() if name == dialog.selection)
        selector.choose(field, key or expected, expected=expected)

    dialog = MultiOptionDialog(title(field), list(labels.values()), labels.get(expected, ''),
                               option_font_weight=FontWeight.UNIFONT, callback=finish)
    gui_app.push_widget(dialog)

  def row(field):
    def compact_value():
      label = selector.label(field)
      if selector.busy or not label:
        return selector.message
      return label if len(label) <= 18 else label[:15] + '...'

    item = button_item(lambda: title(field), lambda: text('選擇', 'Select'),
                       lambda: selector.label(field) + '  ' + selector.message,
                       callback=lambda: show(field), enabled=selector.enabled)
    item.action_item.set_value(compact_value)
    return item

  return [row(field) for field in FIELDS]


def mici_button(params):
  from openpilot.selfdrive.ui.mici.widgets.button import BigButton
  from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.system.ui.lib.multilang import multilang
  from openpilot.system.ui.widgets.scroller import NavScroller

  selector = ModelChoices(params, lambda: multilang.language)
  text = selector.text
  icon = gui_app.texture('icons_mici/settings/device/info.png', 64, 64)

  class Menu(NavScroller):
    def __init__(self, field=None):
      super().__init__()
      selector.refresh()
      self.rows = []
      self.field = field
      self.options = selector.options(field) if field else {k: text(*v) for k, v in FIELDS.items()}
      heading = text(*FIELDS[field]) if field else text('大小模型', 'Models')
      self.summary = BigButton(selector.message, heading, scroll=True)
      self.summary.set_enabled(False)
      for key, name in self.options.items():
        item = BigButton(name, '', scroll=True)
        item.set_enabled(selector.enabled)
        item.set_click_callback(lambda k=key: self.pick(k))
        self.rows.append(item)
      self._scroller.add_widgets([self.summary, *self.rows])
      self.last = None

    def pick(self, key):
      if not selector.enabled():
        return
      if not self.field:
        gui_app.push_widget(Menu(key))
      else:
        expected = selector.current[self.field]
        gui_app.push_widget(BigConfirmationDialog(text('儲存觀察設定', 'Save for test'), icon,
                                                  lambda: selector.choose(self.field, key, expected=expected)))

    def _update_state(self):
      super()._update_state()
      selector.refresh(force=False)
      state = (selector.message, selector.current, selector.busy)
      if self.last == state:
        return
      self.last = state
      self.summary.set_text(selector.message)
      for key, button in zip(self.options, self.rows, strict=True):
        if self.field:
          selected = selector.current.get(self.field) == key
          button.set_value(selector.message if selector.busy else text('下次開機', 'Next boot') if selected else text('選擇', 'Select'))
        else:
          # Only the primary line of a BigButton scrolls. Model names often exceed 40 characters.
          button.set_text(selector.label(key) or self.options[key])
          button.set_value(self.options[key])

  button = BigButton(text('大小模型', 'Models'), text('僅供觀察', 'Observer only'), icon)
  button.set_enabled(selector.enabled)
  button.set_click_callback(lambda: gui_app.push_widget(Menu()))
  return button
