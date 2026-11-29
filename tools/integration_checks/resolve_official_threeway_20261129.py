#!/usr/bin/env python3
"""Exact-context resolution of the 2026-11-29 Test x official three-way conflicts.

This script is ONLY for an isolated candidate after git merge --no-commit.
It never starts actuators or sends CAN frames, and does not push any ref.
Unknown conflicts or assumptions fail closed. Full regression/ABI checks still required.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

EXPECTED = {
  "docs/user/en/settings.md": 2,
  "docs/user/en/speed-deceleration.md": 1,
  "docs/user/ko/settings.md": 2,
  "docs/user/ko/speed-deceleration.md": 1,
  "openpilot/cereal/custom.capnp": 1,
  "openpilot/selfdrive/carrot/cluster/cluster_renderer.py": 1,
  "openpilot/selfdrive/carrot/web/js/pages/navigation_map.js": 1,
  "openpilot/selfdrive/carrot/web/navigation.html": 1,
  "tools/docs/wiki_settings/tests/test_ci_check.py": 1,
  "tools/docs/wiki_settings/tests/test_generate.py": 5,
}
PATTERN = re.compile(r"^<<<<<<<[^\n]*\n(.*?)^\|{7}[^\n]*\n(.*?)^=======\n(.*?)^>>>>>>>[^\n]*\n", re.MULTILINE | re.DOTALL)
OFFICIAL_VEHICLE_FIELDS = (
  "vehicleNaviCurveCurrentSpeed",
  "vehicleNaviCurveIsRamp",
  "vehicleNaviJunctionType",
  "vehicleNaviJunctionSide",
  "vehicleNaviJunctionDistance",
)
OFFICIAL_SETTINGS = (
  "VehicleNaviCurveControl", "VehicleNaviCurveMppControl", "VehicleNaviRampCurveControl",
  "VehicleNaviCurveSpeedFactor", "VehicleNaviCurveCtrlEnd", "VehicleNaviJunctionAssist",
)
TEST_SETTINGS = (
  "LowSpeedOscillationShadow", "AutoTurnControlAdaptiveSpeed", "ModelCurveCentering",
  "HkgPhase1Assist", "LowSpeedSteerObserveOnly", "OsmCurveSpeedEnabled",
  "ClusterHudFloatingArrows", "ClusterHudSpeedLimitSign",
)

def only_line(segment: str) -> str:
  lines = [x for x in segment.strip("\n").splitlines() if x.strip()]
  if len(lines) != 1:
    raise ValueError(f"Expected exactly one nonempty line, got {len(lines)}")
  return lines[0]

def curve_row(ours: str, theirs: str, language: str) -> str:
  source = only_line(ours)
  upstream = only_line(theirs)
  if "Curves and turns" not in source and "[커브·턴]" not in source:
    raise ValueError("Unexpected documentation row")
  columns = source.split("|")
  if len(columns) < 5:
    raise ValueError("Malformed table")
  names = re.findall(r"\x60([^\x60]+)\x60", upstream)
  ours_names = re.findall(r"\x60([^\x60]+)\x60", columns[2])
  missing = [n for n in names if n not in ours_names]
  if tuple(missing) != OFFICIAL_SETTINGS:
    raise ValueError(f"Official curve settings changed: {missing!r}")
  columns[2] = columns[2].rstrip() + ", " + ", ".join("\x60" + x + "\x60" for x in missing) + " "
  columns[3] = columns[3].rstrip() + ("; includes stock-navigation curve and junction data " if language == "en" else "; 순정 내비게이션 커브·분기 정보 포함 ")
  return "|".join(columns) + "\n"

def docs_settings(path: str, idx: int, ours: str, theirs: str) -> str:
  is_korean = "/ko/" in path
  if idx == 0:
    if "### Speed and deceleration" not in ours and "### 속도·감속" not in ours:
      raise ValueError("Unexpected docs heading")
    return ("### 속도·감속 — 30개\n" if is_korean else "### Speed and deceleration — 30 settings\n")
  if idx == 1:
    return curve_row(ours, theirs, "ko" if is_korean else "en")
  raise ValueError("Unexpected documentation hunk")

def docs_speed(ours: str, theirs: str) -> str:
  if "24" not in ours or ("speed and deceleration settings" not in theirs and "속도·감속 설정" not in theirs):
    raise ValueError("Unexpected speed explanation")
  # Official removes a stale hardcoded count, preserving other existing Test paragraphs.
  return theirs

def schema(ours: str, theirs: str) -> str:
  if any(f not in theirs for f in OFFICIAL_VEHICLE_FIELDS):
    raise ValueError("Official vehicle message fields incomplete")
  for i,name in enumerate(("externalNavigationActive","atcFixedTargetKph","atcCurveCandidateKph","atcAdaptiveTargetKph","atcBroadCurveCandidateKph")):
    if not re.search(rf"\b{re.escape(name)} @\s*{37+i}\s*:",ours):
      raise ValueError(f"Deployed Test cereal ordinal missing: {name}@{37+i}")
  def shift(match: re.Match[str]) -> str:
    idx = int(match.group(1))
    if idx not in range(37,42):
      raise ValueError(f"Unrecognized official field ordinal {idx}")
    return f"@{idx+5}{match.group(2)}"
  remapped = re.sub(r"@(\d+)(\s*:)",shift,theirs)
  if sum(1 for x in OFFICIAL_VEHICLE_FIELDS if x in remapped) != 5:
    raise ValueError("Failed remapping official schema fields")
  # Keep existing Test @37-41 stable for Mac/Jetlink peers; new official
  # stock-navigation telemetry is assigned free Test ordinals @42-46.
  return ours.rstrip("\n") + "\n" + remapped.lstrip("\n")

def cluster(ours: str, theirs: str) -> str:
  sign = "if self.show_speed_limit_sign and (state.speed_limit_kph is not None or state.navi_debug is not None):"
  vanilla = "if state.speed_limit_kph is not None or state.navi_debug is not None:"
  if sign not in ours or theirs.count(vanilla) != 1 or "vehicle_navi_junction_badge" not in theirs:
    raise ValueError("Unexpected cluster HUD conflict")
  return theirs.replace(vanilla,sign)

def nav_js(ours: str, theirs: str) -> str:
  if "直接輸入目的地座標" not in ours or '$(\"billingTitle\")' not in theirs:
    raise ValueError("Unexpected paid-search vs coordinate navigation conflict")
  # The paid geocoding search remains disabled. Display the official cost
  # warning for route generation and base-map use only.
  notice = '''
  $("billingTitle").textContent = "Mapbox 使用量與費用 / Usage and billing";
  $("billingUsage").textContent = "直接輸入座標不呼叫 Mapbox 地址搜尋；但路線規劃與背景地圖可能計費。 Direct coordinates avoid geocoding; routes and map tiles may incur charges.";
  $("billingExternal").textContent = "外部導航的引導資料接收不使用 Mapbox 搜尋；使用 Mapbox 底圖仍可能產生費用。";
  $("billingPricing").textContent = "Mapbox 費用說明 / Pricing";
'''
  return ours.rstrip("\n") + "\n" + notice.lstrip("\n")

def nav_html(ours: str, theirs: str) -> str:
  if 'id="latitude"' not in ours or 'id="longitude"' not in ours or 'id="query"' in ours:
    raise ValueError("Coordinate-only navigation form missing")
  match = re.search(r'<aside class="billing-warning".*?</aside>',theirs,re.DOTALL)
  if not match:
    raise ValueError("Official pricing warning panel missing")
  aside = match.group(0)
  aside = re.sub(r'<p id="billingUsage">.*?</p>',
    '<p id="billingUsage">直接輸入座標不呼叫 Mapbox 地址搜尋；路線規劃與背景地圖可能計費。 Direct coordinates avoid geocoding; routes and map tiles may incur charges.</p>',
    aside, flags=re.DOTALL)
  if ours.count('<form id="form"') != 1:
    raise ValueError("Unexpected navigation form count")
  return ours.replace('<form id="form"',aside + '\n<form id="form"',1)

def generate_test(ours: str, theirs: str, idx: int) -> str:
  if idx == 1:
    if "LowSpeedOscillationShadow" not in ours or "VehicleNaviCurveControl" not in theirs:
      raise ValueError("Missing Test or official settings assertions")
    return ours.rstrip("\n") + "\n" + theirs.lstrip("\n")
  if "225" not in ours:
    raise ValueError(f"Missing pinned Test count in hunk {idx}")
  return ours.replace("225", "231")

def resolve(path: str, idx: int, ours: str, base: str, theirs: str) -> str:
  if path.endswith("/settings.md"):
    return docs_settings(path,idx,ours,theirs)
  if path.endswith("/speed-deceleration.md"):
    return docs_speed(ours,theirs)
  if path == "openpilot/cereal/custom.capnp":
    return schema(ours,theirs)
  if path.endswith("/cluster_renderer.py"):
    return cluster(ours,theirs)
  if path.endswith("/navigation_map.js"):
    return nav_js(ours,theirs)
  if path.endswith("/navigation.html"):
    return nav_html(ours,theirs)
  if path.endswith("/test_ci_check.py"):
    if 'stored["result"]["settings"]' not in ours:
      raise ValueError("Unexpected wiki settings count assertion")
    return ours.replace("225", "231")
  if path.endswith("/test_generate.py"):
    return generate_test(ours,theirs,idx)
  raise ValueError(f"Unrecognized conflict path {path}")

def verify():
  schema_path = Path("openpilot/cereal/custom.capnp").read_text()
  start = schema_path.find("struct CarrotMan ")
  end = schema_path.find("\n}",start)
  if start < 0 or end < 0:
    raise ValueError("CarrotMan struct not found")
  sub = schema_path[start:end]
  ordinals = [int(n) for n in re.findall(r"@(\d+)\s*:",sub)]
  if len(ordinals) != len(set(ordinals)) or set(ordinals) != set(range(47)):
    raise ValueError(f"CarrotMan ordinal collision or gap: {ordinals!r}")
  for name in OFFICIAL_VEHICLE_FIELDS:
    if not re.search(rf"\b{re.escape(name)} @\s*(4[2-6])\s*:",sub):
      raise ValueError(f"Official field not moved to extension range: {name}")
  catalog = json.loads(Path("openpilot/selfdrive/carrot_settings.json").read_text())["params"]
  names = [p["name"] for p in catalog]
  if len(names) != 231 or len(set(names)) != 231:
    raise ValueError(f"Expected 231 merged settings, got {len(names)} entries / {len(set(names))} unique")
  for name in TEST_SETTINGS + OFFICIAL_SETTINGS:
    if name not in names:
      raise ValueError(f"Lost custom or official setting: {name}")
  js = Path("openpilot/selfdrive/carrot/web/js/pages/navigation_map.js").read_text()
  html = Path("openpilot/selfdrive/carrot/web/navigation.html").read_text()
  if 'id="query"' in html or 'id="latitude"' not in html or 'id="longitude"' not in html:
    raise ValueError("Disabled paid address search was accidentally restored")
  for ident in ("billingTitle","billingUsage","billingExternal","billingPricing"):
    if f'id="{ident}"' not in html or ident not in js:
      raise ValueError(f"Mapbox billing disclosure incomplete: {ident}")
  serv = Path("openpilot/selfdrive/carrot/carrot_serv.py").read_text()
  for marker in ("PreAdvisoryGuard", "PreTransitionPreview", "shared_pre_adjust_candidate"):
    if marker not in serv:
      raise ValueError(f"Lost Test PRE safety helper: {marker}")
  for path in EXPECTED:
    if re.search(r"^(<<<<<<< |=======|>>>>>>> )",Path(path).read_text(),re.M):
      raise ValueError(f"Conflict marker left in {path}")

def main():
  unmerged = subprocess.check_output(["git","diff","--name-only","--diff-filter=U"],text=True).splitlines()
  if set(unmerged) != set(EXPECTED):
    raise ValueError(f"Unreviewed merge conflicts: missing={set(EXPECTED)-set(unmerged)}, extra={set(unmerged)-set(EXPECTED)}")
  for path in sorted(EXPECTED):
    original = Path(path).read_text()
    matches = list(PATTERN.finditer(original))
    if len(matches) != EXPECTED[path]:
      raise ValueError(f"{path}: expected {EXPECTED[path]} conflicts, got {len(matches)}")
    index = [-1]
    def sub(m: re.Match[str]) -> str:
      index[0] += 1
      return resolve(path,index[0],m.group(1),m.group(2),m.group(3))
    result = PATTERN.sub(sub,original)
    Path(path).write_text(result)
    print(f"Resolved {path}: {len(matches)} exact-context hunk(s)")
  verify()
  print("Candidate-only validation passed: no conflict markers, no duplicated schema ordinals, custom settings retained.")
  print("WARNING: vehicle safety, binary cross-version compatibility, and platform builds remain UNVERIFIED.")

if __name__ == "__main__":
  main()
