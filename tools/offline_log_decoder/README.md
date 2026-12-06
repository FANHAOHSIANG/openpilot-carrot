# CarrotPilot 離線 Log 解碼器

使用固定版本的完整 Cereal `Event` schema，從一個或多個 ZIP 讀取所有路徑末端為 `rlog.zst` 的成員。解碼時只讀取本機 ZIP，不解壓縮原始檔到磁碟，也不載入 OpenPilot、opendbc 執行環境或車輛服務。可以將本目錄整個複製到另一台電腦使用。

## 安裝

使用 **64 位元 Python 3.12**。固定版本為 pycapnp 2.1.0、zstandard 0.25.0 和 NumPy 2.3.5。Windows 使用 x64 Python，macOS 使用對應 Apple Silicon 或 Intel 的 Python。

在倉庫根目錄執行下列指令。輸出目錄需使用新的名稱。可以將任意數量的 ZIP 路徑放在 `-o` 前。

**macOS**

```sh
cd tools/offline_log_decoder
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
.venv/bin/python decode.py "V15 run.zip" "V2 run.zip" -o exports
.venv/bin/python -m unittest -v
```

**Windows PowerShell**

```powershell
cd tools/offline_log_decoder
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.\.venv\Scripts\python.exe decode.py "V15 run.zip" "V2 run.zip" -o exports
.\.venv\Scripts\python.exe -m unittest -v
```

要在沒有網路的電腦安裝，可先在同作業系統、相同架構及 Python 版本的電腦執行 `python -m pip download --only-binary=:all: -r requirements.txt -d wheels`。將 `wheels` 目錄一併複製過去，安裝時加上 `--no-index --find-links wheels`。安裝完成後，解碼和測試均可離線執行。

## 匯出與比對

| 檔案 | 內容 |
| --- | --- |
| `events.jsonl` | 每筆訊息一行，含服務名稱、相對時間、有效旗標、Params 快照及分析欄位。 |
| `events.csv` | 同一批資料的平面表格。巢狀欄位用點號表示，陣列與物件以 JSON 存在儲存格。空值為空白。 |
| `report.json` | 各服務樣本數、有效樣本數、有效樣本中開關或踏板／轉向介入為真的次數，以及模型時間、曲率、Delta、方向盤角度和 V2 指標的有效樣本統計。每個片段列出 Params 快照與來源 build 核對狀態。 |

| 資料來源 | 主要欄位 |
| --- | --- |
| `modelV2` | Frame ID、額外相機 Frame ID、模型執行時間（秒）、模型曲率（rad/m）、車身座標內的路徑、車道線與道路邊界、機率及標準差。 |
| `carState` | 車速（m/s）、加速度、方向盤角度（度）、轉速（度/秒）、扭矩及 `steeringPressed`、`gasPressed`、`brakePressed`。 |
| `controlsState` | 車輛模型曲率、控制器目標曲率、`modelCurveCenteringEnabled`、`modelCurveCenteringDelta`。 |
| `carControl` | 橫向／縱向啟用狀態、曲率及方向盤角度命令、扭矩與加速度。 |
| `lateralPlan`、`longitudinalPlan` | 規劃曲率和曲率變化率、車道寬度、縱向加速度／速度／jerk 序列，以及規劃時間資訊。 |
| `curveCenteringV2Observe` | 從 `logMessage` 的 `msg.event` 取出已記錄的觀測，包括來源時間、Frame ID、車道曲率、向彎內偏移與鄰近的 V1 Delta。 |
| `initData.params` | `ModelCurveCentering`、`CurveCenteringV2Observe`、`ModelCurveCenteringV15ClosedCourse` 三個設定快照。 |

- `archive_id` 從 1 起，對應命令列中的 ZIP 順序。`segment_id` 從 1 起，對應每個 ZIP 中按原始排列找到的 `rlog.zst`。`event_index` 為成員內原始訊息順序，從 0 起。
- `relative_ns` 以各片段第一筆匯出的事件為零點。對齊時先按 `archive_id` 和 `segment_id` 分組。用規劃訊息的 `modelMonoTime_relative_ns` 對齊 `modelV2.relative_ns`，用 `controlsState` 的兩個 Plan 時戳對齊對應規劃，或用 V2 的 `source_relative_ns` 取回三個來源樣本。來源值為 0 時匯出空值。有效的相對參照可為負值，或落在片段中未錄到的時間。各片段時間獨立歸零。
- 比較 `carState`、`carControl` 和模型時，沒有明確來源參照的訊息可在片段內以時間近鄰配對，並自行設定可接受的時間差。V2 觀測內的 V1 Delta 取自鄰近的控制樣本，時間相近不足以證明控制器使用了同一模型幀。
- Snapshot 僅接受實際記錄的 `0`／`1`。缺項、缺快照或其他值會得到 JSON `null`。指定 commit 的 V1.5 實驗在離線工具中，`ModelCurveCenteringV15ClosedCourse` 是封閉場地測試分支的鍵。設定快照代表 logger 記錄的值，當次模型實際狀態請參照控制訊息。V2 開關為真時，觀測事件仍可能因速度、訊息有效性或記錄頻率而缺席。
- `build_commit` 依 `initData.gitSrcCommit`（或 `gitCommit`）回報 `matches`、`differs` 或 `unknown`。不同 build 可嘗試解碼，結果須以欄位相容性驗證為準。未識別的 union 記在 `unknown_union_events`。較舊的 wire schema 如果少了某個 scalar，Cap’n Proto 可能回傳預設的 0 或 false。
- 匯出僅包含白名單欄位及匿名順序編號。ZIP 檔名、成員路徑、GPS、裝置與車輛識別碼、絕對時間、任意 log 字串和原始模型資料不進入輸出。保留的局部道路幾何與駕駛操作仍屬行車遙測。
- `valid=false` 的列保留供排查，但不計入有效樣本統計。損毀片段會記入 `errors`，且該片段不產生 CSV／JSONL 資料。程式繼續解碼其他片段，完成後傳回狀態碼 1。全批次沒有可匯出資料時也傳回 1。初始化或輸出失敗傳回 2。

## Schema 來源與驗證結果

固定版本為 [`665a0d6e3ee26c92e7939bc136e2d048a35189e7`](https://github.com/FANHAOHSIANG/openpilot-carrot/commit/665a0d6e3ee26c92e7939bc136e2d048a35189e7)。`schema/` 中的 `log.capnp`、`custom.capnp`、`deprecated.capnp` 和 `include/c++.capnp` 取自該版 `openpilot/cereal/`。`car.capnp` 取自同版 `opendbc_repo/opendbc/car/`，放在 schema 根目錄以解析原有的 `/car.capnp` 匯入。五個檔案均保留原始位元組，啟動時驗證 SHA-256。

實測環境為 Linux x86-64、Python 3.12.14。執行 `python -m unittest -v` 共通過 3 項測試，涵蓋下列案例。

- 用固定 schema 寫入合成 Cap’n Proto 訊息，再壓縮成 `rlog.zst` 並放入兩份 ZIP。成功解出三個片段、21 列，六種 Cereal 服務和一種 V2 觀測各有 3 列。驗證多段 Cap’n Proto、串接 Zstandard frames、Frame ID 對齊、開關缺值、無效訊息和資料白名單。
- 壓縮資料截斷及 Cap’n Proto 訊息截斷的片段都被辨識，匯出只保留同一 ZIP 中完整的片段。
- 超過單次壓縮讀取緩衝區的模型訊息可完整解出。
- 已確認九個相依套件 wheel 可供 Python 3.12 下載，涵蓋 macOS Apple Silicon、macOS Intel、Windows x64。解碼測試在 Linux 執行。此環境沒有實車 ZIP，因此尚未驗證實車錄製的服務覆蓋率或比較 V1.5 與 V2 的行車結果。
