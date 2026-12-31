# Mac mini M4 與 C4 的 Parallax V4.4.6 台架測試

這個候選版使用 **Springbock PX 視覺模型和 Parallax V4.4.6 預測模型**。兩端都要用相符的測試分支。僅限合成資料與完全斷開車輛的 C4 實驗台，不接車行駛。此流程未驗證控制、接管、斷線後的實車行為或行車安全。

| 裝置 | 對應分支 |
| --- | --- |
| Mac | [PX 446 測試工具包](https://github.com/FANHAOHSIANG/carrotMAC-HUD/tree/test/px446-springbock-mac-bench-20261231) |
| C4，選其一 | [1221 HUD 候選](https://github.com/FANHAOHSIANG/openpilot-carrot/tree/test/px446-springbock-1221-bench-20261231) 或 [長期 Test 候選](https://github.com/FANHAOHSIANG/openpilot-carrot/tree/test/px446-springbock-long-bench-20261231) |

## 核對模型

| 項目 | 預期值 |
| --- | --- |
| 標準 Springbock PX 視覺 ONNX | `74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9` |
| V4.4.6 預測模型權重 | `b339df9b9a148a5cd162af8d749e124679d18f6e7848a74629746888d76ce60a` |
| 連線識別 | `carrot_parallax_v446_ready1` |
| 回覆 | 2,214 個浮點數 |

V4.4.4 與 V4.4.6 共用視覺 ONNX，預測模型權重和連線識別各自不同。選用標準 Springbock PX。一般 Springbok、N16、NOO v8、舊版 PX 均不適用。這個 Mac 配對不傳入 Navigation Alpha 地圖，不提供 NOO v8 導航。

## Mac 單機預檢

先拔除 C4，在 Apple Silicon Mac 用原生 Python 3.12 執行配套工具包的 `06-Parallax-Mac.command`。首次執行會下載或核對 766,236,295 bytes 的固定 ONNX，再檢查檔案雜湊、張量、權重及 CoreML。報告存於家目錄下的 `Parallax-Mac446.XXXXXXXX/report.json`，尾碼每次不同。

預檢每輪使用 81 幀合成輸入。暖機後統計兩種模式各 20 幀，再檢查退出與重設。支援運算重疊時，只有循序與並行的輸出逐值相等、中位數及 P95 都改善且逾時沒有增加，才選用並行。請核對 `profile`、`weights` 和 `late_frames`。40 幀都必須低於 50 ms，任何一幀達到 50 ms 都算逾時。這些數據不含 USB、鏡頭或車輛控制延遲。預檢報告的 `ready_for_driving` 固定為 false。

## 隔離的 USB 連線檢查

C4 須已選定標準 Springbock PX 與 USB，確認 `IsOffroad` 為真、`IsOnroad` 為假。每次只使用一個 Mac 主機。

- 共用 App 測試請使用配套測試版的 `03-Update.command`。採用 USB 外層 v3 和內層 PX v2。App 內的 PX 工作程序使用 `P446`。日誌存於 `~/Library/Logs/CarrotMacPX446/worker.log`，預檢報告存於同目錄下的 `bench.XXXXXXXX/report.json`。
- 獨立 USB 測試請完全退出 JetLink App，執行 `bash 06-Parallax-Mac.command --usb-bench`。主機重新執行預檢，通過後最多等候 60 秒。當次測試完成即結束專用主機。

配對成功後，C4 的 PX 候選程序僅測合成資料，不提供一般 modeld 的 PX 推論或原本的 HUD 負載測試。檢查 `/dev/shm/carrot-jetlink.json` 的狀態是否為 `px-bench-complete`，並核對 `px_bench` 內的 `profile`、`weights`、`late_frames`、`max_ms` 和 `timing_pass`。中途斷線、狀態改變或未完成時均不得判為通過。握手欄位只能檢查版本配對，請使用可信任的隔離連線。
