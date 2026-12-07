import pytest
from openpilot.common.jetlink_display import localize_jetlink_display


@pytest.mark.parametrize(('source', 'expected'), [
  ('Jetson 업데이트 다운로드 중 42%', 'Jetson 更新下載中 42%'),
  ('Jetson 업데이트 실패 · 재시도 대기', 'Jetson 更新失敗 · 等待重試'),
  ('MAC USB 연결 준비 중', 'MAC USB 連線準備中'),
  ('iOS Wi-Fi 모델 준비 중', 'iOS Wi-Fi 模型準備中'),
  ('Android ERROR', 'Android 錯誤'),
  ('Jetlink READY', 'Jetlink 已就緒'),
  ('jetSON 사용 중', 'jetSON 使用中'),
  ('MAC', 'MAC'),
  ('MAC custom diagnostic 123', 'MAC custom diagnostic 123'),
  ('Host not connected', '主機未連線'),
])
def test_badge_translation(source, expected):
  for lang in ('zh-CHT', 'zh-TW'):
    assert localize_jetlink_display(source, lang) == expected
  for lang in ('en', 'ko', 'zh-CHS'):
    assert localize_jetlink_display(source, lang) == source
