#!/usr/bin/env python3
"""Exact-context source-only merge resolver; candidate only. No vehicle IO."""
import json, re, subprocess
from pathlib import Path

expected={
".github/workflows/tests.yaml":1,
"docs/user/en/settings.md":2,"docs/user/en/speed-deceleration.md":1,
"docs/user/ko/settings.md":2,"docs/user/ko/speed-deceleration.md":1,
"launch_chffrplus.sh":1,"openpilot/cereal/custom.capnp":1,
"openpilot/selfdrive/carrot/cluster/cluster_renderer.py":1,
"openpilot/selfdrive/carrot/web/generated/asset-manifest.json":1,
"openpilot/selfdrive/carrot/web/index.html":1,
"openpilot/selfdrive/carrot/web/js/generated/tools.js":24,
"openpilot/selfdrive/carrot/web/js/pages/navigation_map.js":1,
"openpilot/selfdrive/carrot/web/navigation.html":1,
"openpilot/selfdrive/carrot_settings.json":1,
"openpilot/selfdrive/ui/onroad/hud_renderer.py":1,
"openpilot/system/tests/test_launch_order.py":1,
"openpilot/system/tests/test_runtime_python_install.py":1,
"tools/docs/wiki_settings/tests/test_ci_check.py":1,
"tools/docs/wiki_settings/tests/test_generate.py":4}
pat=re.compile(r"(?ms)^<<<<<<<[^\n]*\n(.*?)^\|{7}[^\n]*\n(.*?)^=======\n(.*?)^>>>>>>>[^\n]*\n")
navi=("VehicleNaviCurveControl","VehicleNaviCurveMppControl","VehicleNaviRampCurveControl",
      "VehicleNaviCurveSpeedFactor","VehicleNaviCurveCtrlEnd","VehicleNaviJunctionAssist")
cmfields=("vehicleNaviCurveCurrentSpeed","vehicleNaviCurveIsRamp","vehicleNaviJunctionType","vehicleNaviJunctionSide","vehicleNaviJunctionDistance")
carfields=("vehicleNaviCurveDistance","vehicleNaviCurveSpeed","vehicleNaviCurveCurvature","vehicleNaviCurveRouteActive",
           "vehicleNaviCurveRouteState","vehicleNaviCurveTargetSpeed","vehicleNaviCurveIsRamp","vehicleNaviCurveRoadAllowed",
           "vehicleNaviJunctionType","vehicleNaviJunctionSide","vehicleNaviJunctionDistance","vehicleNaviJunctionLane","vehicleNaviFrwInfo")

def choice(path,i,ours,base,theirs):
  if path==".github/workflows/tests.yaml":
    if "test_launch_order.py" not in ours or "test_runtime_python_install.py" not in theirs:raise ValueError("Startup CI hunk mismatch")
    return theirs
  if path.endswith("/settings.md"):
    if i==0:
      if "24" not in ours:raise ValueError("Unexpected speed-setting heading")
      return "### 속도·감속 — 30개\n" if "/ko/" in path else "### Speed and deceleration — 30 settings\n"
    a=ours.strip("\n").splitlines()
    if len(a)!=1 or "ApplyModelSpeed" not in ours or not all(x in theirs for x in navi):raise ValueError("Unexpected table row")
    row=a[0].split("|")
    row[2]=row[2].rstrip()+", "+", ".join(chr(96)+n+chr(96) for n in navi)+" "
    row[3]=row[3].rstrip()+("; 순정 내비게이션 커브·분기 정보 포함 " if "/ko/" in path else "; includes stock navigation curve/junction information ")
    return "|".join(row)+"\n"
  if path.endswith("/speed-deceleration.md"):
    if "24" not in ours:raise ValueError("Unexpected speed guidance")
    return theirs
  if path=="launch_chffrplus.sh":
    if "serial.VTIMESerial" not in ours or "ensure_python_package serial pyserial" not in theirs:raise ValueError("Runtime serial contract changed")
    return ours
  if path=="openpilot/cereal/custom.capnp":
    if any(x not in theirs for x in cmfields) or "externalNavigationActive @37" not in ours:raise ValueError("CarrotMan field conflict changed")
    for j,name in enumerate(cmfields):
      s=f"{name} @{37+j}"
      if s not in theirs:raise ValueError(s)
      theirs=theirs.replace(s,f"{name} @{42+j}",1)
    return ours.rstrip("\n")+"\n"+theirs.lstrip("\n")
  if path.endswith("/cluster_renderer.py"):
    sign="if self.show_speed_limit_sign and (state.speed_limit_kph is not None or state.navi_debug is not None):"
    bare="if state.speed_limit_kph is not None or state.navi_debug is not None:"
    if sign not in ours or "vehicle_navi_junction_badge" not in theirs:raise ValueError("Cluster renderer mismatch")
    return theirs.replace(bare,sign)
  if path.endswith("/web/generated/asset-manifest.json") or path.endswith("/web/js/generated/tools.js"):
    # These two are built outputs. npm ci && npm run build must regenerate
    # reproducible assets using the fully merged source tree.
    return ours
  if path.endswith("/web/index.html"):
    if "compact_connection.js" not in ours or "vision_compact.js?v=027" not in theirs:raise ValueError("Realtime HTML mismatch")
    return ours.replace("vision_compact.js?v=026","vision_compact.js?v=027")
  if path.endswith("/web/js/pages/navigation_map.js"):
    if "直接輸入目的地座標" not in ours or "billingTitle" not in theirs:raise ValueError("Paid geocoding unexpectedly changed")
    return ours.rstrip("\n")+"\n"+'''
  $("billingTitle").textContent = "Mapbox 使用量與費用 / Usage and billing";
  $("billingUsage").textContent = "直接座標不呼叫付費地址搜尋；路線與底圖仍可能計費。 Coordinates avoid geocoding; route and map use may incur charges.";
  $("billingExternal").textContent = "外部導航引導不呼叫 Mapbox 搜尋；顯示 Mapbox 地圖仍可能計費。";
  $("billingPricing").textContent = "Mapbox 費用資訊 / Pricing";
'''
  if path.endswith("/web/navigation.html"):
    if 'id="latitude"' not in ours or 'id="longitude"' not in ours or 'id="query"' in ours:raise ValueError("Lost coordinate input")
    notice=re.search(r'<aside class="billing-warning".*?</aside>',theirs,re.S)
    if not notice or ours.count('<form id="form"')!=1:raise ValueError("Missing pricing notice")
    panel=re.sub(r'<p id="billingUsage">.*?</p>',
      '<p id="billingUsage">直接座標不呼叫付費地址搜尋；路線與底圖仍可能計費。 Coordinates avoid geocoding; route and map use may incur charges.</p>',
      notice.group(0),flags=re.S)
    return ours.replace('<form id="form"',panel+"\n<form id=\"form\"",1)
  if path=="openpilot/selfdrive/carrot_settings.json":
    if "ApplyModelSpeed" not in ours or not all(x in theirs for x in navi):raise ValueError("Setting menu changed")
    return ours.replace('"ApplyModelSpeed"','"ApplyModelSpeed",\n'+",\n".join("                "+json.dumps(x) for x in navi),1)
  if path=="openpilot/selfdrive/ui/onroad/hud_renderer.py":
    name="from openpilot.selfdrive.carrot.deceleration_source import deceleration_source_presentation"
    if name not in ours or "format_vehicle_navi_junction" not in theirs:raise ValueError("HUD imports changed")
    return ours.replace(name,"from openpilot.selfdrive.carrot.deceleration_source import (\n  deceleration_source_presentation,\n  format_vehicle_navi_junction,\n)")
  if path.endswith("/test_launch_order.py"):
    if "serial.VTIMESerial" not in ours:return ValueError("Unexpected startup test")
    return ours
  if path.endswith("/test_runtime_python_install.py"):
    if "pyserial==3.5 installed." not in ours:return ValueError("Missing original stronger runtime test")
    return ours
  if path.endswith("/test_ci_check.py") or path.endswith("/test_generate.py"):
    if "229" not in ours:return ValueError("Unexpected 229 source wiki count")
    return ours.replace("229","236")
  raise ValueError("Unknown conflict: "+path)

def verify():
  p=Path("openpilot/selfdrive/carrot_settings.json")
  names=[x["name"] for x in json.loads(p.read_text())["params"]]
  if len(names)!=236 or len(set(names))!=236 or any(n not in names for n in navi):raise ValueError("Settings inventory not intact")
  cm=Path("openpilot/cereal/custom.capnp").read_text().split("struct CarrotMan ",1)[1].split("\n}",1)[0]
  for i,n in enumerate(cmfields):
    if f"{n} @{42+i}" not in cm:raise ValueError("Missing shifted CarrotMan "+n)
  car=Path("opendbc_repo/opendbc/car/car.capnp").read_text().split("struct CarState {",1)[1].split("  struct TeslaTrafficControl",1)[0]
  for label,text in (("CarrotMan",cm),("CarState",car)):
    ords=[int(x) for x in re.findall(r"^\s*[a-zA-Z]\w* @(\d+)\s*:",text,re.M)]
    if len(ords)!=len(set(ords)):raise ValueError(label+" duplicates")
  for i,n in enumerate(carfields):
    if f"{n} @{129+i}" not in car:raise ValueError("Official CarState missing "+n)
  nav=Path("openpilot/selfdrive/carrot/web/navigation.html").read_text()
  if 'id="query"' in nav or 'id="latitude"' not in nav:raise ValueError("Paid Mapbox geocoding accidentally restored")
  for x in ("billingTitle","billingUsage","billingExternal","billingPricing"):
    if f'id="{x}"' not in nav:raise ValueError("Billing disclosure missing")
  for path in expected:
    if re.search(r"^(<<<<<<< |>>>>>>> |=======)",Path(path).read_text(),re.M):raise ValueError("Unresolved marker "+path)
  print("Merge text and schema allocations reviewed, vehicle and platform validation still required")

def main():
  paths=subprocess.check_output(["git","diff","--name-only","--diff-filter=U"],text=True).splitlines()
  if set(paths)!=set(expected):raise ValueError(f"New or missing merge conflicts {set(paths)^set(expected)}")
  for path,n in expected.items():
    file=Path(path);src=file.read_text();matches=list(pat.finditer(src))
    if len(matches)!=n:raise ValueError(f"{path}: expected {n} conflicts, got {len(matches)}")
    k=[-1]
    def resolve(m):
      k[0]+=1
      chosen=choice(path,k[0],m.group(1),m.group(2),m.group(3))
      if not isinstance(chosen,str):raise ValueError(f"Unsafe resolver type: {path}")
      return chosen
    file.write_text(pat.sub(resolve,src))
    print("Reviewed",path,n)
  # A non-textual three-way collision in CarState is easy to miss.
  fp=Path("opendbc_repo/opendbc/car/car.capnp")
  text=fp.read_text()
  for i,n in enumerate(carfields):
    patn=rf"(\b{n} @){120+i}(\s*:)"
    text,count=re.subn(patn,rf"\g<1>{129+i}\2",text)
    if count!=1:raise ValueError(f"Unexpected CarState original ID: {n}: {count}")
  a=text.index("  vehicleNaviCurveDistance @129")
  b=text.index("  lightingStateValid @120")
  c=text.index("  struct TeslaTrafficControl",b)
  if a>b:raise ValueError("CarState block order changed")
  current=text[b:c]
  official=text[a:b]
  fp.write_text(text[:a]+current.rstrip("\n")+"\n\n"+official.lstrip("\n")+text[c:])
  verify()

if __name__=="__main__":main()
