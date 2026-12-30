"""Localized JetLink badges at display boundaries; no status or transport changes."""
import re

_ZH_TW = {
  'USB 연결 준비 중': 'USB 連線準備中',
  'USB 통신 준비 중': 'USB 通訊準備中',
  '실행 프로그램 시작 중': '執行程式啟動中',
  '응답 대기 중': '等待回應',
  '응답 확인 중': '確認回應中',
  '연결 장치 확인 중': '確認連線裝置',
  '연결 대기': '等待連線',
  '모델 준비 대기 · USB 유지': '等待模型準備 · 保持 USB 連線',
  '시동 끄고 모델 준비 필요': '請熄火以準備模型',
  '모델 준비 보류': '模型準備暫停',
  '모델 준비 중': '模型準備中',
  '콤마 영상 준비 중': 'comma 影像準備中',
  '모델 전환 대기': '等待模型切換',
  '메모리 부족': 'C4 記憶體高',
  '기기 상태 대기': '等待裝置資料',
  '차량 정보 대기': '等待車況資料',
  '정차 대기': '等待停穩',
  'P단 재시도 대기': '等 P 檔重試',
  '제어 종료 대기': '輔助控制中',
  '호스트 응답 대기': '等待主機回應',
  '모델 불일치': '模型不符',
  '내장 모델 준비': '本機模型暖機',
  '추론 연결 중': '推論連線中',
  '재시도 대기': '等待重試',
  '메모리 재시도': '記憶體重試',
  '기기 정보 재시도': '裝置資料重試',
  '영상 재시도 중': '影像重試中',
  '재시도 한도 도달': '已達重試上限',
  '업데이트 필요 · 인터넷 연결 대기': '需要更新 · 等待網路',
  '업데이트 다운로드 중': '更新下載中',
  '업데이트 검증·적용 중': '驗證及套用更新中',
  '업데이트 실패 · 재시도 대기': '更新失敗 · 等待重試',
  '업데이트 확인 중': '檢查更新中',
  '사용 중': '使用中',
  'ERROR': '錯誤',
  'HOT': '溫度過高',
  'DATA?': '等待資料',
  'READY': '已就緒',
  'RETRY': '重試中',
  'Host not connected': '主機未連線',
  'Host connection unavailable': '主機連線無法使用',
}
_HOSTS = ('Jetson', 'jetSON', 'MAC', 'Jetlink', 'iOS Wi-Fi', 'iOS', 'Android')


def localize_jetlink_display(text: str, language: str) -> str:
  """Translate known display phrases only; preserve host, percent and unknown text."""
  if language.lower().replace('_', '-') not in ('zh-tw', 'zh-cht', 'main-zh-cht', 'zh-hant'):
    return text
  if text in _ZH_TW:
    return _ZH_TW[text]
  for host in _HOSTS:
    if text.startswith(host + ' '):
      suffix = text[len(host) + 1:]
      if suffix in _ZH_TW:
        return host + ' ' + _ZH_TW[suffix]
      detail = re.fullmatch(r'(메모리 부족|재시도 대기|메모리 재시도|기기 정보 재시도) (\d{1,3}[%s])', suffix)
      if detail:
        return f'{host} {_ZH_TW[detail[1]]} {detail[2]}'
      match = re.fullmatch(r'업데이트 다운로드 중 (\d{1,3}%)', suffix)
      if match:
        return host + ' 更新下載中 ' + match.group(1)
  return text
