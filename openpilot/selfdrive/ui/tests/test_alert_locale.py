"""Exercise actual alert text methods without importing UI state or starting IPC."""
import ast
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyray as rl

from openpilot.common.hud_locale_zh_tw import localize_alert_zh_tw


@dataclass
class Alert:
  text1: str
  text2: str
  size: int = 2
  status: int = 2
  alert_type: str = "canError/immediateDisable"


def draw_method(relative):
  # The renderer module normally initializes a live UI SubMaster on import.
  # Use the full production method with the display-only dependencies.
  path = Path(__file__).resolve().parents[1] / relative
  tree = ast.parse(path.read_text())
  cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AlertRenderer")
  method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_draw_text")
  method.returns = None
  for arg in method.args.args:
    arg.annotation = None
  scope = {
    'rl': rl, 'replace': replace, 'multilang': SimpleNamespace(language='zh-CHT'),
    'tr': lambda s: s, 'localize_alert_zh_tw': localize_alert_zh_tw,
    'AlertSize': SimpleNamespace(small=1, mid=2, full=3),
    'ALERT_FONT_MEDIUM': 74, 'ALERT_FONT_BIG': 88, 'ALERT_FONT_SMALL': 66,
    'ALERT_LINE_SPACING': 45, 'DEBUG': False,
    'TextAlignment': SimpleNamespace(LEFT=0, RIGHT=1),
  }
  exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), 'exec'), scope)
  return scope['_draw_text']


def test_legacy_alert_text_localization_preserves_alert_object():
  drawn = []
  sink = SimpleNamespace(font_bold=None, font_regular=None,
                         _draw_centered=lambda text, *args, **kwargs: drawn.append(text))
  alert = Alert("TAKE CONTROL IMMEDIATELY", "CAN Bus Disconnected: Check Connections")
  draw_method("onroad/alert_renderer.py")(sink, rl.Rectangle(0, 0, 1920, 500), alert)
  assert drawn == ["請立刻接手控制", "CAN 匯流排中斷：請檢查連線"]
  assert alert.text1 == "TAKE CONTROL IMMEDIATELY" and alert.status == 2


def test_mici_alert_text_localization_keeps_acronyms_and_pretranslated_packets():
  first, second = MagicMock(), MagicMock()
  first.rect.y = 0
  first.get_content_height.return_value = 30
  sink = SimpleNamespace(_alert_text1_label=first, _alert_text2_label=second,
                         _alpha_filter=SimpleNamespace(x=1.))
  alert = Alert("請立刻接手控制", "CAN Bus Disconnected: Check Connections")
  layout = SimpleNamespace(icon=None, text_rect=rl.Rectangle(0, 0, 500, 240))
  draw_method("mici/onroad/alert_renderer.py")(sink, alert, layout)
  first.set_text.assert_called_once_with("請立刻接手控制")
  second.set_text.assert_called_once_with("CAN 匯流排中斷：請檢查連線")
  assert alert.text2 == "CAN Bus Disconnected: Check Connections"
  assert alert.alert_type == "canError/immediateDisable" and alert.status == 2
