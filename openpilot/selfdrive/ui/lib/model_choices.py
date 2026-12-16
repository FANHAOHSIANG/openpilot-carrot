"""Native settings for the next-boot driving model shared with Carrot Web."""
import threading
import time

from openpilot.common import sunny_models as models

FIELDS = {'mode': ('下次開機', 'Next boot'), 'small': ('小模型', 'Small model'), 'large': ('大模型', 'Large model'),
          'primary': ('優先順序', 'GPU priority')}


class ModelChoices:
  def __init__(self, params, language=lambda: 'zh-CHT'):
    self.params = params
    self.language = language
    self.busy = False
    self.message = ''
    self.current = {}
    self.boot_mode = None
    self.live = {}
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
    current = {}
    self.boot_mode = None
    self.live = {}
    try:
      # Load the mode first. Restoring Carrot must work even with a damaged catalog.
      current['mode'] = 'drive' if models.driving_enabled() else 'stock'
      self.boot_mode = 'drive' if models.driving_enabled(boot=True) else 'stock'
      self.live = models.drive_status()
      if not self.names:
        items = models.model_items()
        previews = {key for key, row in models.jetlink_models().items() if row.get('preview')}
        items = [(big, key, f'{name} · Preview' if key in previews else name) for big, key, name in items]
        self.names = {field: {key: name for big, key, name in items if big == (field == 'large')} for field in ('small', 'large')}
      current.update(models.selection())
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
      self.current = current
      self.message = self.text('模型清單無法讀取', 'Catalog unavailable')
      return
    if current != self.current:
      self.message = ''
    self.current = current

  def options(self, field):
    if field == 'mode':
      return {'stock': self.text('Carrot 原設定', 'Carrot settings'), 'drive': self.text('自選駕駛模型', 'Custom models')}
    if field == 'primary':
      return {'auto': self.text('優先外接 GPU', 'Prefer external GPU'), 'internal': self.text('只用內建 GPU', 'Internal GPU only'),
              'jetlink': 'JetLink'}
    return self.names.get(field, {})

  def label(self, field):
    self.refresh(force=False)
    return self.options(field).get(self.current.get(field), '')

  def status(self):
    self.refresh(force=False)
    mode = self.options('mode').get(self.boot_mode, '—')
    state = {'running': self.text('使用中', 'Running'), 'fallback': self.text('已回退', 'Fallback'),
             'loading': self.text('載入中', 'Loading')}.get(self.live.get('state'))
    if not state:
      return mode + self.text(' · modeld 未回報', ' · No modeld report')
    return f"{mode} · {state} {self.live.get('id', '')}".strip()

  def details(self):
    return ' · '.join(filter(None, [self.status(), self.live.get('reason'), self.hint()]))

  def hint(self):
    if self.message:
      return self.message
    if self.current.get('mode') == 'drive':
      return self.text('變更於下次開機生效，會影響轉向和車速。', 'Changes affect steering and speed after reboot.')
    return self.text('先選模型與 GPU，再切換至自選駕駛模型。', 'Choose models and GPU, then enable custom models.')

  def profile(self, selection):
    return ' · '.join(self.options(field).get(selection.get(field), '—') for field in ('small', 'large', 'primary'))

  def enabled(self, field=None):
    can_restore = field == 'mode' and self.current.get('mode') == 'drive'
    return (can_restore or self.current.keys() == FIELDS.keys()) and not self.busy and models.parked(self.params)

  def choose(self, field, key, *, expected=None):
    if not self.enabled(field):
      return
    self.refresh()
    if not self.enabled(field):
      return
    if expected != self.current:
      self.message = self.text('設定已變更，請重選', 'Changed. Reselect')
      return
    if field == 'mode':
      if key == expected['mode']:
        return
      if key == 'stock' and 'small' not in expected:
        expected = None
    self.busy = True
    self.message = self.text('準備中', 'Preparing')

    def progress(phase, _, received, total):
      self.message = f'{received * 100 // total}%' if phase == 'downloading' and total else self.text('下載與驗證中', 'Verifying')

    def work():
      try:
        models.choose(field, key, lambda: models.parked(self.params), progress, expected=expected)
        self.refresh()
        if 'small' not in self.current:
          return
        if field == 'mode' or self.current.get('mode') == 'drive':
          self.message = self.text('下次開機生效', 'Applies after reboot')
        else:
          self.message = self.text('已儲存，請於「下次開機」啟用自選駕駛模型', 'Saved. Enable custom models under Next boot.')
      except Exception:
        self.message = self.text('未完成，請檢查停駛狀態與網路', 'Check parking and network')
      finally:
        self.busy = False

    threading.Thread(target=work, name='model-selection', daemon=True).start()


def device_items(params):
  from openpilot.system.ui.lib.application import gui_app, FontWeight
  from openpilot.system.ui.lib.multilang import multilang
  from openpilot.system.ui.widgets import DialogResult
  from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
  from openpilot.system.ui.widgets.list_view import button_item, text_item
  from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
  selector = ModelChoices(params, lambda: multilang.language)
  text = selector.text

  def title(field):
    return text('駕駛模型 · ', 'Driving / ') + text(*FIELDS[field])

  def show(field):
    selector.refresh()
    if not selector.enabled(field):
      return
    expected = selector.current.copy()
    selected = expected[field]
    options = selector.options(field)
    labels = {key: f'{i:02}  {name}' for i, (key, name) in enumerate(options.items(), 1)}

    # The stock dialog disables confirming the highlighted option. Give users
    # a distinct retry action for an interrupted download or missing cache.
    if field in ('small', 'large') and selected != 'cd210':
      labels[None] = text('驗證與修復目前模型', 'Verify and repair current model')

    def finish(result):
      if result != DialogResult.CONFIRM:
        return
      key = next(key for key, name in labels.items() if name == dialog.selection) or selected

      def apply(confirmation):
        if confirmation == DialogResult.CONFIRM:
          selector.choose(field, key, expected=expected)

      next_selection = {**expected, field: key}
      if next_selection['mode'] == 'drive':
        prompt = text('下次開機起，所選駕駛模型會影響實車轉向與車速。確認套用？',
                      'After reboot, these models will affect steering and speed. Apply?')
        profile = selector.profile(next_selection)
        gui_app.push_widget(ConfirmDialog(f'<p>{prompt}</p><p>{profile}</p>', text('確認套用', 'Apply'), rich=True, callback=apply))
      else:
        apply(result)

    dialog = MultiOptionDialog(title(field), list(labels.values()), labels.get(selected, ''),
                               option_font_weight=FontWeight.UNIFONT, callback=finish)
    gui_app.push_widget(dialog)

  def row(field):
    def compact_value():
      label = selector.label(field)
      if selector.busy or not label:
        return selector.message
      return label if len(label) <= 18 else label[:15] + '...'

    item = button_item(lambda: title(field), lambda: text('選擇', 'Select'),
                       lambda: selector.label(field) + '  ' + selector.hint(),
                       callback=lambda: show(field), enabled=lambda: selector.enabled(field))
    item.action_item.set_value(compact_value)
    return item

  status = text_item(lambda: text('本次開機', 'This boot'), selector.status, selector.details)
  return [status, *(row(field) for field in FIELDS)]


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
      heading = text(*FIELDS[field]) if field else text('本次開機', 'This boot')
      self.summary = BigButton('', heading, scroll=True)
      self.summary.set_enabled(False)
      for key, name in self.options.items():
        item = BigButton(name, '', scroll=True)
        item.set_enabled(lambda k=key: selector.enabled(field or k) and (field != 'mode' or k != selector.current.get('mode')))
        item.set_click_callback(lambda k=key: self.pick(k))
        self.rows.append(item)
      self._scroller.add_widgets([self.summary, *self.rows])
      self.last = None

    def pick(self, key):
      if not selector.enabled(self.field or key):
        return
      if not self.field:
        gui_app.push_widget(Menu(key))
      else:
        expected = selector.current.copy()
        if self.field == 'mode' and key == expected['mode']:
          return
        driving = {**expected, self.field: key}['mode'] == 'drive'
        if driving:
          prompt = text('重啟後影響\n實車轉向\n與車速', 'After reboot\nsteering &\nspeed change')
        elif self.field == 'mode':
          prompt = text('重啟後恢復\nCarrot', 'Restore Carrot\nafter reboot')
        else:
          prompt = text('儲存預選', 'Save preset')
        gui_app.push_widget(BigConfirmationDialog(prompt, icon, lambda: selector.choose(self.field, key, expected=expected), red=driving))

    def _update_state(self):
      super()._update_state()
      selector.refresh(force=False)
      state = (selector.message, selector.current, selector.boot_mode, selector.live, selector.busy)
      if self.last == state:
        return
      self.last = state
      if self.field is None:
        summary = selector.details()
      elif self.field == 'mode' and 'small' in selector.current and not selector.busy:
        summary = ' · '.join(filter(None, [selector.message, selector.profile(selector.current)]))
      else:
        summary = selector.hint()
      self.summary.set_text(summary)
      for key, button in zip(self.options, self.rows, strict=True):
        if self.field:
          selected = selector.current.get(self.field) == key
          button.set_value(selector.message if selector.busy else text('已選擇', 'Selected') if selected else text('選擇', 'Select'))
        else:
          # Only the primary line of a BigButton scrolls. Model names often exceed 40 characters.
          button.set_text(selector.label(key) or self.options[key])
          button.set_value(self.options[key])

  button = BigButton(text('駕駛模型', 'Driving models'), text('狀態與設定', 'Status & setup'), icon)
  button.set_click_callback(lambda: gui_app.push_widget(Menu()))
  return button
