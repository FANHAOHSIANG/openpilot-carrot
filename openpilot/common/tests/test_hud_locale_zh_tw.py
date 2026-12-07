"""Offline translation contract; no device, IPC, or vehicle commands."""
import ast
from collections import Counter
import json
from pathlib import Path
from string import Formatter

import pytest

from openpilot.common.hud_locale_zh_tw import ALERT_TRANSLATIONS, localize_alert_zh_tw
from openpilot.selfdrive.ui.translations.potools import extract_strings, parse_po

ROOT = Path(__file__).resolve().parents[3]
UI = ROOT / 'openpilot/selfdrive/ui'
EVENTS = 'openpilot/selfdrive/selfdrived/events.py'


def fields(text):
  return Counter((name, spec, conversion) for _, name, spec, conversion in Formatter().parse(text) if name is not None)


def test_all_alert_sources_and_offroad_templates_have_translations():
  tree = ast.parse((UI / 'update_translations.py').read_text())
  node = next(n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'ALERT_TRANSLATION_CALL_ARGS' for t in n.targets))
  call_args = ast.literal_eval(node.value)
  _, entries = parse_po(UI / 'translations/app_zh-CHT.po')
  catalog = {entry.msgid: entry for entry in entries}
  assert len(catalog) == len(entries)
  for entry in extract_strings([EVENTS], str(ROOT), call_args):
    translated = catalog[entry.msgid]
    if entry.is_plural:
      assert translated.msgstr_plural[0]
      assert fields(entry.msgid) == fields(translated.msgstr_plural[0])
      assert ALERT_TRANSLATIONS[entry.msgid] == ALERT_TRANSLATIONS[entry.msgid_plural] == translated.msgstr_plural[0]
    else:
      assert translated.msgstr
      assert fields(entry.msgid) == fields(translated.msgstr)
      assert ALERT_TRANSLATIONS[entry.msgid] == translated.msgstr
  for entry in json.loads((ROOT / 'openpilot/selfdrive/selfdrived/alerts_offroad.json').read_text()).values():
    source = entry['text']
    target = catalog[source].msgstr
    assert target and source.count('%1') == target.count('%1')
    assert fields(source) == fields(target)
  assert all(e.msgstr or e.msgstr_plural.get(0) for e in entries)


@pytest.mark.parametrize(('raw', 'expected'), [
  ('CAN Bus Disconnected: Check Connections', 'CAN 匯流排中斷：請檢查連線'),
  ('전방 물체 주의', '注意前方物體'),
  ('전방을 확인하고 감속을 준비하세요', '請確認前方並準備減速'),
  ('Angle offset too high (Offset: -2.1°)', '方向盤角度偏移過大（偏移：-2.1°）'),
  ('Drive Above 30 km/h', '請以高於 30 km/h 的速度行駛'),
  ('Steer Assist Unavailable Below 20 mph', '車速低於 20 mph 時無法使用轉向輔助'),
  ('Recalibrating: 42%', '重新校正中：42%'),
  ('Driving Personality: Standard', '駕駛風格：標準'),
  ('駕駛風格：Morerelaxed', '駕駛風格：更舒緩'),
  ('1 second remaining. Press again to save early.', '剩餘 1 秒，再按一次可提前儲存。'),
  ('3 seconds remaining. Press again to save early.', '剩餘 3 秒，再按一次可提前儲存。'),
  ('BRAKE! Tesla CAN Red Light', '請煞車！Tesla CAN 紅燈'),
  ('Dashcam mode: reboot in 5s', '5 秒後重新啟動至行車記錄器模式'),
  ('CAN 匯流排中斷：請檢查連線', 'CAN 匯流排中斷：請檢查連線'),
  ('Unknown CAN code E-123', 'Unknown CAN code E-123'),
  ('Drive Above unknown payload', 'Drive Above unknown payload'),
])
def test_c4_mac_alert_payloads_and_numeric_formats(raw, expected):
  assert localize_alert_zh_tw(raw) == expected
  assert localize_alert_zh_tw(expected) == expected


def test_all_exact_alert_translations_are_idempotent_and_keep_format_fields():
  for raw, translated in ALERT_TRANSLATIONS.items():
    assert fields(raw) == fields(translated)
    assert localize_alert_zh_tw(raw) == translated
    assert localize_alert_zh_tw(translated) == translated
