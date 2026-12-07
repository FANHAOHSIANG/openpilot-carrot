"""Read-only, bounded automatic-indicator presentation shared by all displays."""
import json
import math
from pathlib import Path
import time

PATH = Path('/dev/shm/carrot-indicator-display.json')
MAX_BYTES = 1024
MAX_AGE = .6
ORIGINS = {'turn': 'TBT 턴', 'lane': 'ATC 차선변경', 'tbt': 'TBT 우측',
           'manual': '운전자 차선접근', 'manual_turn': '운전자 수동 턴', 'model_path': '모델 경로',
           'model_desire': '모델 차선변경', 'model_turn': '모델 턴', 'bluetooth': 'BT 리모컨'}
REASONS = {'confirming': '조건 확인 중', 'approach': '턴 지점 접근', 'turning': '턴 진행 중',
           'boundary': '차선 경계 접근 중', 'waiting_conditions': '차선·주변 조건 대기',
           'front': '전방 거리·상대속도 조건 대기', 'bsd': '우측 BSD 감지',
           'admission': '송신 조건 확인 중', 'inputs': '입력 상태 대기', 'peer': '수신 장치 확인 대기',
           'completed': '완료', 'returned': '차선 안으로 복귀', 'geometry': '차선 위치 불확실',
           'relabel': '차선 위치 변경', 'driver_opposite': '운전자 반대 조향',
           'driver': '운전자 조작', 'driver_override': '운전자 조작',
           'route_or_distance': '경로·거리 조건 종료', 'route': '경로 조건 종료',
           'timeout': '유지 시간 종료', 'cancelled': '요청 종료', 'ended': '요청 종료',
           'disabled': '기능 꺼짐', 'start': '시작 조건 종료', 'atc': '다른 ATC 동작',
           'start_timeout': '차선변경 시작 대기 초과',
           'isolation': '이전 표시 깜박이 종료 대기',
           'turn_started': '턴 시작', 'maneuver': '차선변경 조건 종료',
           'interrupted': '차선변경 중단', 'route_jump': '경로 거리 변경',
           'invalid': '입력 무효', 'active': '유지 중', 'waiting': '시작 대기',
           'changing': '차선변경 중', 'finishing': '차선변경 마무리', 'trigger': '조건 충족'}
STATES = {'prepare': '준비', 'request': '점등 요청', 'confirmed': '점등 확인', 'ended': '종료'}


# Translate only the bounded presentation keys; keep the producer and wire values
# unchanged, including the independent actual lamp phase.
_ZH_TW_ORIGINS = {
  'turn': 'TBT 轉彎', 'lane': 'ATC 變換車道', 'tbt': 'TBT 右側',
  'manual': '駕駛靠近車道線', 'manual_turn': '駕駛手動轉彎', 'model_path': '模型路徑',
  'model_desire': '模型變換車道', 'model_turn': '模型轉彎', 'bluetooth': 'BT 遙控器',
}
_ZH_TW_REASONS = {
  'confirming': '確認條件中', 'approach': '接近轉彎處', 'turning': '轉彎中',
  'boundary': '接近車道邊界', 'waiting_conditions': '等待車道與周圍條件',
  'front': '等待前方距離與相對車速條件', 'bsd': '偵測右側 BSD',
  'admission': '確認傳送條件中', 'inputs': '等待輸入狀態', 'peer': '等待接收裝置確認',
  'completed': '完成', 'returned': '回到車道內', 'geometry': '車道位置不明確',
  'relabel': '車道位置變更', 'driver_opposite': '駕駛反向轉動方向盤',
  'driver': '駕駛操作', 'driver_override': '駕駛操作',
  'route_or_distance': '路線或距離條件結束', 'route': '路線條件結束',
  'timeout': '維持時間結束', 'cancelled': '請求結束', 'ended': '請求結束',
  'disabled': '功能關閉', 'start': '啟動條件結束', 'atc': '其他 ATC 作動',
  'start_timeout': '等待變換車道開始逾時',
  'isolation': '等待先前方向燈結束',
  'turn_started': '開始轉彎', 'maneuver': '變換車道條件結束',
  'interrupted': '變換車道中斷', 'route_jump': '路線距離變更',
  'invalid': '輸入無效', 'active': '維持中', 'waiting': '等待開始',
  'changing': '變換車道中', 'finishing': '變換車道即將完成', 'trigger': '符合條件',
}
_ZH_TW_STATES = {'prepare': '準備', 'request': '點燈請求', 'confirmed': '點燈已確認', 'ended': '結束'}
_ZH_TW_LAMPS = {'left': '左 ON', 'right': '右 ON', 'both': '雙側 ON', 'off': 'OFF', 'unknown': '未確認'}
ZH_TW_GLYPHS = frozenset(ord(c) for text in (
  *_ZH_TW_ORIGINS.values(), *_ZH_TW_REASONS.values(), *_ZH_TW_STATES.values(),
  *_ZH_TW_LAMPS.values(), '左右 ·  / 原車方向燈',
) for c in text)


_EN_ORIGINS = {
  'turn': 'TBT turn', 'lane': 'ATC lane change', 'tbt': 'TBT right',
  'manual': 'Driver lane approach', 'manual_turn': 'Driver manual turn',
  'model_path': 'Model path', 'model_desire': 'Model lane change',
  'model_turn': 'Model turn', 'bluetooth': 'BT remote',
}
_EN_REASONS = {
  'confirming': 'Checking conditions', 'approach': 'Approaching turn', 'turning': 'Turning',
  'boundary': 'Approaching lane boundary', 'waiting_conditions': 'Waiting for lane/traffic',
  'front': 'Waiting for front gap/relative speed', 'bsd': 'Right BSD detected',
  'admission': 'Checking send conditions', 'inputs': 'Waiting for inputs', 'peer': 'Waiting for receiver',
  'completed': 'Complete', 'returned': 'Returned to lane', 'geometry': 'Uncertain lane position',
  'relabel': 'Lane position changed', 'driver_opposite': 'Driver steered opposite',
  'driver': 'Driver input', 'driver_override': 'Driver input',
  'route_or_distance': 'Route/distance condition ended', 'route': 'Route condition ended',
  'timeout': 'Hold time ended', 'cancelled': 'Request ended', 'ended': 'Request ended',
  'disabled': 'Disabled', 'start': 'Start condition ended', 'atc': 'Other ATC active',
  'start_timeout': 'Lane change start timed out', 'isolation': 'Waiting for previous signal to end',
  'turn_started': 'Turn started', 'maneuver': 'Lane change condition ended',
  'interrupted': 'Lane change interrupted', 'route_jump': 'Route distance changed',
  'invalid': 'Invalid input', 'active': 'Holding', 'waiting': 'Waiting to start',
  'changing': 'Changing lane', 'finishing': 'Finishing lane change', 'trigger': 'Conditions met',
}
_EN_STATES = {'prepare': 'Prepare', 'request': 'Lamp requested', 'confirmed': 'Lamp confirmed', 'ended': 'Ended'}
_EN_LAMPS = {'left': 'L ON', 'right': 'R ON', 'both': 'Both ON', 'off': 'OFF', 'unknown': 'Unconfirmed'}


def _is_traditional_chinese(language):
  if isinstance(language, bytes):
    language = language.decode('utf-8', 'ignore')
  return str(language or '').strip().lower().removeprefix('main_') in ('zh-tw', 'zh-cht', 'zh-hant', 'zh_hant', 'zh_tw')


def clean(value, now):
  try:
    stamp = value['stamp']
    if (type(stamp) not in (int, float) or not math.isfinite(stamp) or not 0 <= now-stamp < MAX_AGE or
        value.get('version') != 1 or value['state'] not in STATES or value['origin'] not in ORIGINS or
        value['direction'] not in ('left', 'right') or value['reason'] not in REASONS or
        value['lamp'] not in ('left', 'right', 'both', 'off', 'unknown')):
      return None
    return {k: value[k] for k in ('version', 'stamp', 'state', 'origin', 'direction', 'reason', 'lamp')}
  except (KeyError, TypeError, ValueError):
    return None


class Reader:
  def __init__(self, path=PATH):
    self.path, self.next_read, self.value = path, 0., None

  def read(self, now=None):
    now = time.monotonic() if now is None else now
    if now >= self.next_read:
      self.next_read = now+.2
      try:
        with self.path.open('rb') as f:
          raw = f.read(MAX_BYTES+1)
        self.value = json.loads(raw) if len(raw) <= MAX_BYTES else None
      except (OSError, ValueError):
        self.value = None
    return clean(self.value, now)


_reader = Reader()


def current():
  return _reader.read()


def lines(value, language='ko'):
  if _is_traditional_chinese(language):
    direction = '左' if value['direction'] == 'left' else '右'
    return (f"{direction} · {_ZH_TW_ORIGINS[value['origin']]} · {_ZH_TW_STATES[value['state']]}",
            f"{_ZH_TW_REASONS[value['reason']]} / 原車方向燈 {_ZH_TW_LAMPS[value['lamp']]}")
  if str(language or '').strip().lower().removeprefix('main_') in ('en', 'eng', 'english'):
    direction = 'L' if value['direction'] == 'left' else 'R'
    return (f"{direction} · {_EN_ORIGINS[value['origin']]} · {_EN_STATES[value['state']]}",
            f"{_EN_REASONS[value['reason']]} / Vehicle lamp {_EN_LAMPS[value['lamp']]}")
  direction = '좌' if value['direction'] == 'left' else '우'
  lamp = {'left': '좌 ON', 'right': '우 ON', 'both': '양쪽 ON', 'off': 'OFF', 'unknown': '미확인'}[value['lamp']]
  return (f"{direction} · {ORIGINS[value['origin']]} · {STATES[value['state']]}",
          f"{REASONS[value['reason']]} / 차량 램프 {lamp}")


_widths = {}


def draw(x, y, width, font, size, *, language='ko'):
  value = current()
  if value is None:
    return
  import pyray as rl
  colors = {'prepare': (255, 200, 80), 'request': (120, 200, 255),
            'confirmed': (100, 240, 150), 'ended': (190, 190, 190)}
  color = rl.Color(*colors[value['state']], 255)
  rl.draw_rectangle(int(x), int(y), int(width), int(size*2.7), rl.Color(0, 0, 0, 180))
  for i, text in enumerate(lines(value, language)):
    # Keep the same bounded two-line badge on C3, C4 and the narrow USB panel.
    key = (id(font), text, size)
    if key not in _widths:
      if len(_widths) >= 128:
        _widths.clear()
      # Standalone Jetson HUD does not ship the system.ui runtime.
      _widths[key] = rl.measure_text_ex(font, text, size, 0).x  # noqa: TID251
    measured = _widths[key]
    fitted = min(size, size*(width-16)/max(measured, 1))
    rl.draw_text_ex(font, text, rl.Vector2(x+8, y+4+i*size*1.25), fitted, 0, color if i == 0 else rl.WHITE)
