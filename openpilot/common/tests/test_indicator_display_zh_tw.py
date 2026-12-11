from itertools import product
import re

import pytest

from openpilot.common import indicator_display as display


def sample(**changes):
  return dict(version=1, stamp=10., state='prepare', origin='manual_turn',
              direction='left', reason='confirming', lamp='off') | changes


@pytest.mark.parametrize('language', ['zh-TW', 'zh-CHT', 'main_zh-CHT', 'zh-Hant', b'zh-TW'])
def test_photo_messages(language):
  assert display.lines(sample(), language) == (
    '左 · 駕駛手動轉彎 · 準備', '確認條件中 / 原車方向燈 OFF')
  assert display.lines(sample(origin='manual', state='ended', reason='admission'), language) == (
    '左 · 駕駛靠近車道線 · 結束', '確認傳送條件中 / 原車方向燈 OFF')


def test_all_bounded_keys_and_lamp_phases_preserved():
  assert set(display.ORIGINS) == set(display._ZH_TW_ORIGINS)
  assert set(display.REASONS) == set(display._ZH_TW_REASONS)
  assert set(display.STATES) == set(display._ZH_TW_STATES)
  assert set(display.ORIGINS) == set(display._EN_ORIGINS)
  assert set(display.REASONS) == set(display._EN_REASONS)
  assert set(display.STATES) == set(display._EN_STATES)
  lamp_labels = {'left': '左 ON', 'right': '右 ON', 'both': '雙側 ON', 'off': 'OFF', 'unknown': '未確認'}
  for origin, reason, state, direction, lamp in product(
      display.ORIGINS, display.REASONS, display.STATES, ('left', 'right'), lamp_labels):
    value = sample(origin=origin, reason=reason, state=state, direction=direction, lamp=lamp)
    before = value.copy()
    assert display.clean(value, 10.1) == before
    first, second = display.lines(value, 'zh-TW')
    assert not re.search(r'[\uac00-\ud7a3]', first + second)
    assert first.startswith('左' if direction == 'left' else '右')
    assert second.endswith('原車方向燈 ' + lamp_labels[lamp])
    assert all(ord(c) in display.ZH_TW_GLYPHS for c in first + second)
    assert value == before


def test_other_languages_keep_legacy_behavior_and_source_is_not_faked():
  value = sample(state='confirmed', origin='lane', reason='changing')
  assert display.lines(value) == display.lines(value, 'ko')
  assert display.lines(value, 'en') == ('L · ATC lane change · Lamp confirmed', 'Changing lane / Vehicle lamp OFF')
  first, second = display.lines(value, 'zh-TW')
  assert 'ATC' in first and '點燈已確認' in first and second.endswith('OFF')
  assert 'TBT' in display.lines(sample(origin='turn'), 'zh-TW')[0]
  assert display.clean(sample(stamp=9.), 10.1) is None
