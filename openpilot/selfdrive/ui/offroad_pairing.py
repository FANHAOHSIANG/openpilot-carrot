"""Long Test device safeguards around the upstream opt-in pairing client."""
from openpilot.selfdrive.ui.discord_pairing import DiscordPairing


class _Identity:
  def __init__(self, params):
    self.params = params

  def get(self, key):
    try:
      value = self.params.get(key)
      if isinstance(value, bytes):
        return value.decode("ascii")
      return value if isinstance(value, str) else ""
    except (UnicodeError, KeyError, OSError, RuntimeError):
      return ""


def pairing_client(params, is_offroad):
  def allowed():
    # Checked by both the dialog and the worker, including after a state change.
    try:
      return is_offroad() and params.get_bool("IsOffroad") and not any(
        params.get_bool(key) for key in ("IsOnroad", "ForceOffroad", "ForceOffroadActive", "ForceOffroadObserver")
      )
    except Exception:
      return False

  return DiscordPairing(_Identity(params), allowed)


def pairing_text(status, language):
  if language == "zh-CHT":
    return {"": "配對碼", "검토 대기": "待審核", "Check code": "請檢查配對碼", "Use photo": "請改用照片",
            "Wait 1 min": "請稍候 1 分鐘", "Try again": "請重試", "Checking...": "確認中",
            "6 digits only": "請輸入六位數字"}.get(status, status)
  if language == "ko-KR":
    return status or "코드 입력"
  return "Pending" if status == "검토 대기" else status or "Pair"


def pairing_hint(language):
  if language == "zh-CHT":
    return "傳送六位碼與裝置 ID 至 g4nas.my"
  if language == "ko-KR":
    return "g4nas.my에 코드 6자리·ID 전송"
  return "Send code + device ID to g4nas.my"
