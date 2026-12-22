#!/bin/bash
# Research-only: not an installer; does not connect to any device or modify JetLink.
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "需要 Apple Silicon Mac（arm64 原生環境）。不會安裝任何項目。"
  exit 2
fi
if [[ ! -f parallax_mac_acceptance.py || ! -f ../../../third_party/jetlink/jetlink/server/session.py ]]; then
  echo "請從完整的 Carrot 研究原始碼目錄執行，不要只下載單一 command。"
  exit 2
fi
PYTHON="${PYTHON312:-python3.12}"
if ! command -v "$PYTHON" >/dev/null || ! "$PYTHON" -c 'import sys; assert sys.version_info[:2] == (3,12)'; then
  echo "需要 Python 3.12（arm64）。未更動任何系統套件。"
  exit 2
fi
if ! "$PYTHON" -c 'import platform; assert platform.machine() == "arm64"'; then
  echo "需要原生 arm64 Python，不支援 Rosetta。"
  exit 2
fi
tmp="$(mktemp -d "${TMPDIR:-/tmp}/parallax-offline.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
echo "只建立獨立暫存環境；不安裝或覆寫 JetLink。請與 C4 斷開連線。"
"$PYTHON" -m venv "$tmp/venv"
"$tmp/venv/bin/python" -m pip install --disable-pip-version-check 'numpy==2.5.5' 'onnx==1.23.2' 'onnxruntime==1.32.0'
if [[ $# -gt 1 ]]; then
  echo "只接受一個選用模型檔案路徑。"
  exit 2
fi
if [[ $# -eq 1 ]]; then
  model="$1"
  [[ -f "$model" ]] || { echo "模型檔案不存在。"; exit 2; }
else
  echo "下載已固定 SHA-256 的公開 766 MB 模型（不讀取本機 JetLink 模型）。"
  model="$tmp/parallax.onnx"
  curl --fail --show-error --location --retry 1 --max-time 300 \
    'https://upload.shind0.synology.me/models/carrot-parallax-v35-74830595ed4276e9/big_driving_supercombo.onnx' \
    --output "$model"
fi
actual="$(shasum -a 256 "$model" | cut -d ' ' -f 1)"
[[ "$actual" == '74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9' ]] || { echo "模型 SHA-256 不符，已停止。"; exit 2; }
echo "開始離線 CPU 對照及 CoreML 測試。"
"$tmp/venv/bin/python" -m unittest -q test_parallax_mac_preflight test_parallax_mac_coreml test_parallax_mac_acceptance
"$tmp/venv/bin/python" parallax_mac_acceptance.py --model "$model" --frames 20 --warmup 3 --reference-frames 3 > "$tmp/report.json"
result="$(mktemp "$HOME/Parallax-Mac-Offline.XXXXXXXX")"
mv -- "$tmp/report.json" "$result"
echo "完成：$result（僅統計，無車輛資料）"
echo "這是研究報告，不代表已可上車或替代 JetLink。"
