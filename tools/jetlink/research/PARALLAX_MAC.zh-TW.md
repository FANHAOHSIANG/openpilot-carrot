# Mac JetLink / Parallax V4.2.2 離線相容性研究

基準：Carrot 候選分支 `934b3be0218a5be92bc6f8a1ef3eb8a3aeb32a04`，JetLink App
`v0.11.1`（`4fc882e856374e70d81b66e6a8e8d687246007a4`）。另檢查官方 v0.11.2
的 Pinned.swift、ModelSpec.swift、Session.swift，同樣沒有 Parallax 專用協定。

## 結果

| 項目 | Mac 官方 App | Carrot Parallax |
|---|---|---|
| 通訊版本 | v3 | v2 |
| 專用 HELLO 能力 | 未實作 | 必須與指定模型契約匹配 |
| 推論額外感測資料 | 48 bytes（一般純量） | 33,948 bytes（含純量及 Parallax 資料） |
| 回覆資料量（同一 Parallax 圖） | 一般算法為 5,656 floats | 2,214 floats |
| 特殊 V4.2.2 權重與歷史處理 | 沒有相關 App 實作 | 已存在 Python host |

離線檢查初始化了真正的 V4.2.2 policy 與固定權重，並透過記憶體內的實際
Python Session greeting 確認六種協商情境。
其中只有 v2 加正確能力及契約才會回報支援；v3、缺少能力、錯誤契約、
NOO-only、混用能力均不會回報標準 Parallax 支援。
這些檢查沒有啟動伺服器、建立 USB 連線、產生實車控制訊息或改動任何行車參數。

## 使用

在研究環境、安裝 NumPy 後，指向檢出的官方 JetLink 原始碼：

```sh
python tools/jetlink/research/test_parallax_mac_preflight.py -v
python tools/jetlink/research/parallax_mac_preflight.py --jetlink-source /path/to/jetlink
```

可選 `--model /path/to/pinned.onnx` 驗證 SHA-256、大小及實際 ONNX 張量契約。
可選 `--probe-coreml` 只在 Apple Silicon 檢查 CoreML provider 是否存在；不執行模型。
研究輸出固定標記「未實車驗證」「未具備行車就緒條件」。

## 尚未完成

這不是可安裝的 Mac App，也不是實車功能啟用版。官方 App 尚需實現和驗證
專用協定與 policy。另一研究方向是評估 Carrot 已有 Python host 的 CoreML
後端能否在 Apple Silicon 正確編譯固定圖、符合時間預算、輸出同一契約。
必須先檢驗真實模型、硬體和斷連回退，不能只修改版本號或偽報能力。
本次 Linux 環境沒有 Apple Silicon／CoreML，不能證明 Mac 的實際推論或安全性。
原 C4 test、正式分支、Mac App、既有 JetLink 模型選擇器均保持原狀。

2026-12-22 Linux 驗證：7 個 unittest 通過；六種記憶體協商符合預期。
已取得官方 Parallax ONNX 766,236,295 bytes，SHA-256 與 pin 一致，
也由 ONNX 1.23.2 讀出完整模型輸入、輸出、slice、checkpoint 並比對一致；
實際圖尚未在 CoreML 編譯或推論。沒有修改任何現行 runtime。

## Apple Silicon 離線推論入口（第二階段）

`parallax_mac_coreml.py` 使用同一份固定 Parallax ONNX，走既有 Python
JetLink 的 macOS CoreML backend，而非修改官方 Swift App，也不啟動 JetLink
伺服器。先比對來源圖 hash 及完整張量契約，再於獨立暫存目錄編譯、載入，
以少量合成影像與狀態做 graph-only 檢查。驗證每個輸入與輸出張量名稱、
形狀、有限值及遞迴狀態回饋；僅回報統計，不輸出任何行車動作。不讀取
車輛影像、log、CAN、導航或麥克風，不連接 C4，不更改正式模型快取。
僅在真實 arm64 Mac 上允許 CoreML 路徑，Linux 不會偽報成功。

Linux 測試：

```sh
python tools/jetlink/research/test_parallax_mac_coreml.py -v
python tools/jetlink/research/test_parallax_mac_ort_smoke.py -v
```

後者需要 ONNX、ONNX Runtime；測試真正的 ORT 子程序與小型算術圖，不是
Parallax 或 Mac 實機。8 個邏輯及拒絕錯誤案例均通過，真正 ORT worker
算術圖 1 個整合測試通過；連同第一階段 7 個，共 16 個測試。
Apple Silicon/CoreML 實際編譯、分割放置、完整模型推論時間、官方 App
專用通訊協定與車輛回退均仍未驗證。本入口不是可部署的替代 JetLink App。

另在 Linux 使用下載後重新核驗的完整 766,236,295 bytes Parallax ONNX，
執行現有 CoreML backend 實際使用的圖重寫流程（`for_coreml=True`；
不含 Apple runtime），確認每個輸入/輸出名稱與形狀均未變動，再執行
ONNX checker，結果通過。這是完整圖的靜態準備驗證，不是 CoreML 編譯
或推論。可使用 `--prepare-check --model /path/to/pinned.onnx` 重複此檢查。

## 第三階段：同圖 CPU／CoreML 離線比較（2026-12-22）

新增 `parallax_mac_acceptance.py`，以同一份已驗證的 ONNX 和固定合成影像模式，
先取得獨立 CPU 參考，再比較 CoreML 開始三個量測幀內的每個輸出張量。
只輸出最大絕對差、RMSE、相對 L2 等統計，不保存原始張量。獨立遞迴狀態
持續更新；另記錄三次暖機後 20 幀的中位值、P95、最大值、超過 50ms 次數。
CPU 與 CoreML 均採獨立短期快取，完全不讀取／更動原 JetLink App 或快取。
CoreML provider 存在不等同完整 GPU 分配；數值比較不等同功能相同，
50ms 圖推論即使通過仍不是端到端通訊或安全認證。報告固定不宣稱行車就緒。

Mac 實機離線研究入口：在完整 Carrot 原始碼中執行
`tools/jetlink/research/Run-Parallax-Mac-Offline.command`（僅 Apple Silicon，
原生 Python 3.12）。需與車輛/C4 斷開。腳本使用獨立暫存 venv、
公開固定模型 766 MB（可選絕對路徑的既有相同 ONNX），驗證 SHA-256
後執行測試並把僅含統計的報告留在使用者家目錄。退出後清理本次暫存，
不修改 App 或正常模型，不開啟伺服器，不測 CAN/USB。若缺 Python、平台
不符或模型身份不符則停止。這不是新的 JetLink 安裝包。

雲端 Linux 已實際運行同一完整模型 CPU 路徑（3 個量測幀、1 暖機）：
全張量有限，median 683.656ms，max 872.548ms；新增 8 項單元測試通過。
此前 macos-15 arm64 GitHub 虛擬機完整模型 CoreML 路徑 3 幀中位
1311.955ms（不是實體 Mac 效能）。下一輪 CI 比較 CPU/CoreML 統計；
不能替代實體 Apple Silicon GPU 驗證。官方 Swift/native App 未移植與
未安裝，本階段不對外發布可行車版本。
