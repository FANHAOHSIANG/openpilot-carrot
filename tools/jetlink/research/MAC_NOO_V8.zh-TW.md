# Springbock NOO v8 的 Mac 離線移植

此分支繼承 1221 測試版的 Parallax V4.2.2。受限於原始模型，現在能驗證 C4 封包並離線執行符合介面的 ONNX，尚未取得原版轉向與路緣模型，也未驗證與 Jetson 的數值一致性。未改動 C4 的控制、USB 協商、開機選模、HUD 或安全設定。請勿接車使用。

## 已核對的來源

- [comma.ai 的 Springbock 提交](https://github.com/commaai/openpilot/commit/83fa09bf8b2979aed56d5e638e4a0d2d3c0aadb8)更新了主模型。[官方導航分支](https://github.com/commaai/openpilot/commit/afbf2e547e9319e2eb9f515e1e4330af63705cec)是 N16。[官方 Parallax](https://github.com/commaai/openpilot/blob/2d80893ee10cbe6dfa98534ae668bf8ea59b9da6/openpilot/selfdrive/modeld/parallax/README.md)有自己的地圖輸入。這些來源未提供 Carrot NOO v8 的兩個附加 ONNX。
- [Carrot 的 v8 實作](https://github.com/ajouatom/openpilot/commit/2ad8b8436431b37c0295d35056ae74cb5845dbc9)包含導航打包、推論整合與讀取結果的邏輯。weights7.json 與 weights8.json 是校正係數，無法取代兩個模型。
- [已核對的發行包清單](https://github.com/FANHAOHSIANG/openpilot-carrot/actions/runs/51555875512)來自 1221 的 noo-release.json。先驗證大小和 SHA-256，再列出模型。其 turn.plan 和 curb.plan 是編譯後的 TensorRT 引擎。未發現對應的 .onnx。不要把引擎改名或拿引擎雜湊驗證 ONNX。

## 使用 Mac

[配套 Mac 分支](https://github.com/FANHAOHSIANG/carrotMAC-HUD/tree/test/mac-springbock-noo-v8-20261224)提供 07-Springbock-NOO-v8.command。需原生 arm64 Python 3.12、Git、Xcode 命令列工具與網路。預設用合成地圖測試沒有路線、兩種指令、路線過期與取消。僅回報封包檢查，heads_executed 為 false。沒有車輛連線或寫入。

只有取得可信來源的兩個自含式 ONNX 與作者提供的 SHA-256 時才進行下一步。資料夾內須有 turn.onnx、curb.onnx、sha256.json。JSON 以兩個完整檔名為鍵，各自對應 64 位小寫十六進位雜湊值。本機核對檔案完整性，無法自行認證發布者。

```bash
bash 07-Springbock-NOO-v8.command "/完整路徑/NOO模型資料夾"
```

可加第二個參數指定既有 Springbock 主模型。否則會自行下載約 766 MB 並檢查固定雜湊。兩個附加模型的張量名稱、大小、回饋資料型別、數值與輸入契約必須通過檢查。流程使用真實 C4 打包函式、精簡與還原的 NOO 地圖、更新前的影像和意圖歷史、Jetson 版本的路徑整合公式，以及 C4 的兩組校正。重設前後不沿用舊的 PX 預測。

81 幀合成序列中，預期 turn 執行 81 次，curb 執行 20 次。只統計第 41 到 80 幀的主機處理時間。CoreML provider 存在仍可能有部分 CPU 運算。通過不表示已核對原版權重、實體 M4 延遲、USB、斷線回退或車輛轉向。ready_for_driving 固定為 false。

## 開發驗證

- test_mac_noo_v8.py 用測試替身比對 C4 與 Jetson 的地圖和指令欄位、歷史順序、路線取消與錯誤處理。
- check_mac_noo_ort.py 只用於 CI。主模型為固定 SHA-256 的原始圖，turn 和 curb 是輸出常數的測試圖，不能取代原模型，也不會安裝到裝置。
- 正式接入前仍需同一批輸入的 Jetson 參考輸出，按幀核對兩個模型與最終校正、硬體延遲、失效處理及安全限制。本分支不會宣告 Mac 支援 NOO v8 的實車握手。
