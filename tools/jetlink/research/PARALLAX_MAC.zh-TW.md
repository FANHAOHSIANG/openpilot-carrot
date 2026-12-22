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
