"""Offline reporting only: identify data still missing for vNAVI setting parity.

No Params reads/writes, CAN, desired speed, steering, or control activation.
A parsed NAVI payload is not proof of real-world source identity or event quality.
"""
from dataclasses import dataclass

from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control


@dataclass(frozen=True)
class Coverage:
  equivalent: tuple[str, ...]
  note: str
  data_required: str


# The names exactly match the original vNAVI camera and curve settings menu.
# Related settings are not necessarily numerically equivalent.
SETTINGS = {
  "VehicleNaviCanControl": Coverage(("AutoNaviSpeedCtrlMode",), "高德已有導航減速模式，但原廠 CAN 路徑匹配模式不等同。", "camera_or_bump"),
  "VehicleSpeedCameraControlMode": Coverage(("AutoNaviSpeedCtrlMode",), "高德使用外部測速資料；原車專屬油門覆蓋模式未共用。", "camera"),
  "VehicleSpeedCameraDistanceTime": Coverage((), "高德須使用實際回報距離；不可借用原廠虛擬距離公式。", "stock_distance"),
  "VehicleNaviSectionAvgControl": Coverage(("AutoNaviSpeedCtrlMode",), "高德可接收有效區間限速，但平均車速補償沒有相同的可靠區間身分與歷史。", "section"),
  "VehicleNaviSchoolZoneControl": Coverage(("AutoRoadSpeedLimitOffset",), "高德道路速限不等同原廠學區開始及結束訊號。", "school_zone"),
  "VehicleNaviDecelCancel": Coverage((), "高德未共用原廠減速中止事件及重新設定規則。", "cancel_event"),
  "VehicleNaviDecelCancelBox": Coverage((), "外部測速分類不等同原廠可中止箱式事件。", "cancel_event"),
  "VehicleNaviDecelCancelMobileZone": Coverage((), "高德移動測速事件不等同原廠可中止區間身分。", "cancel_event"),
  "VehicleNaviDecelCancelBump": Coverage(("AutoNaviSpeedBumpSpeed", "AutoNaviSpeedBumpTime", "AutoNaviSpeedDecelRate"), "高德減速帶已有共用速度及減速設定；原廠專屬中止事件未串接。", "bump"),
  "VehicleNaviDecelCancelUnknown": Coverage((), "未識別的高德事件不能推定為可中止測速種類。", "cancel_event"),
  "VehicleNaviDecelCancelEarlyWarning": Coverage((), "不可將原廠提前警告匹配修正套用到不同來源的高德事件。", "cancel_event"),
  "VehicleNaviCurveControl": Coverage(("TurnSpeedControlMode", "OsmCurveSpeedEnabled", "MapTurnSpeedFactor"), "外部路線與 OSM 走既有彎道邏輯；原廠 CAN 曲率與路徑獨立。", "route"),
  "VehicleNaviCurveMppControl": Coverage((), "高德未設目的地的預測路徑不等同原廠 ADASIS MPP。", "mpp"),
  "VehicleNaviRampCurveControl": Coverage((), "出口名稱、方向及路程是顯示資料，沒有已驗證的匝道曲率及路徑身分。", "ramp"),
  "VehicleNaviCurveSpeedFactor": Coverage(("MapTurnSpeedFactor", "AutoCurveSpeedLowerLimit"), "原廠彎道倍率與外部地圖轉向倍率分開；最低彎速是共用設定。", "route"),
  "VehicleNaviCurveCtrlEnd": Coverage(("AutoNaviSpeedDecelRate",), "導航減速效率可共用，原廠彎道提前完成時間沒有等價外部設定。", "route"),
  "VehicleNaviJunctionAssist": Coverage((), "高德未提供可驗證的合流分流類型、方向、車道和路徑身分。", "junction"),
}


def observed_data(payload, *, fresh: bool):
  """Return only presence flags; caller must separately establish freshness."""
  data = parse_carrot_navi_control(payload) if fresh else None
  flags = dict.fromkeys(("camera", "bump", "section", "route"), False)
  if data is not None and data.session_id and not data.off_route:
    speed = data.speed
    # These are presence checks, not event admission or permission to slow.
    camera_kinds = (0, 1, 2, 3, 4, 7, 8, 75, 76)
    flags["camera"] = bool(speed.sdi_present and speed.sdi_type in camera_kinds and
                           speed.sdi_speed_limit_kph > 0 and speed.sdi_distance_m > 0)
    flags["bump"] = bool((speed.sdi_present and speed.sdi_type == 22 and speed.sdi_distance_m > 0) or
                         (speed.secondary_sdi_present and speed.secondary_sdi_type == 22 and
                          speed.secondary_sdi_distance_m > 0))
    flags["section"] = bool(speed.section_active and speed.section_remaining_distance_m > 0)
    flags["route"] = bool(data.guidance_active and data.route.present and len(data.route.polyline) >= 2)
  flags["camera_or_bump"] = flags["camera"] or flags["bump"]
  # Absent raw stock event identity/classifier is never inferred from external
  # road speed, generic guidance, or even a displayed Amap exit name.
  return flags


def audit_settings(payload, *, fresh: bool):
  data = observed_data(payload, fresh=fresh)
  return {
    key: {"related_existing_settings": info.equivalent,
          "observed_candidate_data": data.get(info.data_required, False),
          "external_setting_wired": False,
          "note": info.note}
    for key, info in SETTINGS.items()
  }
