#!/bin/bash
# Local research only. No C4 connection, no controls, no log upload.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
echo '彎道置中 V2 — 僅離線回放。請停車、拔除 C4 USB 並退出 Jetlink/HUD。'
read -r -p '確認後輸入 OFFLINE：' confirm
[[ "$confirm" == "OFFLINE" ]] || { echo '已取消'; exit 1; }
PY=""
for c in python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; assert (3,10)<=sys.version_info[:2]<=(3,12)' 2>/dev/null; then PY="$c"; break; fi
done
[[ -n "$PY" ]] || { echo '需要 Python 3.10–3.12（建議 3.12）；未安裝任何依賴。'; exit 2; }
ZIP="${1:-}"
if [[ -z "$ZIP" && "$(uname)" == Darwin ]]; then
  ZIP="$(osascript -e 'POSIX path of (choose file with prompt "選擇 Dot 打包的 Carrot 行車紀錄 ZIP")')" || exit 1
fi
[[ -f "$ZIP" ]] || { echo '請提供本機 ZIP 檔案路徑。'; exit 2; }
ZIP="$(cd "$(dirname "$ZIP")" && pwd)/$(basename "$ZIP")"
WORK="$HOME/Library/Application Support/CarrotCurveCenteringOffline"
mkdir -p "$WORK"
VENV="$WORK/venv"
[[ -x "$VENV/bin/python" ]] || "$PY" -m venv "$VENV"
P="$VENV/bin/python"
"$P" -m pip install --disable-pip-version-check 'pycapnp==2.1.0' 'zstandard==0.23.0'
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
"$P" -c 'from openpilot.cereal import log; print("cereal schema loaded:", log.Event.schema.node.displayName)'
"$P" openpilot/tools/curve_centering_v2_audit.py --self-test
OUT="$(mktemp -d "$WORK/run-XXXXXXXX")"
"$P" - "$ZIP" "$OUT" <<'PYTHON'
import hashlib
import json
from pathlib import Path
import sys
import zipfile
archive, out = Path(sys.argv[1]), Path(sys.argv[2])
seen, total = set(), 0
with zipfile.ZipFile(archive) as z:
    members = [i for i in z.infolist() if not i.is_dir() and i.filename.endswith("--rlog.zst")]
    if not members or len(members) > 100:
        raise SystemExit("ZIP must contain 1–100 rlog.zst files")
    for member in members:
        name = Path(member.filename).name
        if name in seen or member.file_size > 256*1024*1024:
            raise SystemExit("Duplicate or oversized log: "+name)
        total += member.file_size
        if total > 2*1024**3:
            raise SystemExit("Log data exceeds 2 GiB")
        seen.add(name)
        with z.open(member) as f:
            data = f.read()
        (out/name).write_bytes(data)
    (out/"inputs.json").write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*--rlog.zst"))},indent=2))
print("Local rlogs:",len(seen))
PYTHON
# A failed replay does not leave a report marked complete.
"$P" openpilot/tools/curve_centering_v2_audit.py "$OUT"/*--rlog.zst > "$OUT/audit.tmp"
mv "$OUT/audit.tmp" "$OUT/audit.json"
cp openpilot/tools/curve_centering_v2_viewer.html "$OUT/viewer.html"
"$P" - "$OUT/audit.json" <<'PYTHON'
import json,sys
r=json.load(open(sys.argv[1]))
for s in r["sources"]:
    print(s["name"], "frames", s["counts"].get("audited_frames",0), "bends",len(s.get("bend_episodes",[])))
PYTHON
echo "報告：$OUT/audit.json"
echo "請開啟 viewer.html，選擇同資料夾 audit.json。"
echo "這是幾何估計，不代表實車控車結果。"
if [[ "$(uname)" == Darwin ]]; then open "$OUT/viewer.html"; open "$OUT"; fi
