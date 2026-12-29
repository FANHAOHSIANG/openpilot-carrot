# Mac mini M4 與 C4 的 Parallax USB 台架測試

Mac 使用 1221 測試工具包。C4 可搭配已整合 V4.4.4 的 1221 HUD 或長期 Test。僅用於離線檢查或車輛完全斷開的實驗台。只測主機和通訊，沒有驗證轉向、接管、斷線後的實車行為或行車安全。請勿接車行駛。

## V4.4.4 配對

Mac 的 03 更新及 06 單機檢查使用同一份 V4.4.4。舊版需要重新安裝，不能混用。標準 Springbock 的 PX 套件使用 `carrot_parallax_v444_bsd`，權重摘要開頭為 `abd67d55d1fc`，回覆為 2,214 個浮點數。舊的 V4.2.2 與 NOO v8 不適用於 Mac 共用 USB。Mac 不提供 Navigation Alpha 地圖或 SideNet 結果。螢幕顯示版本只說明已安裝的軟體。請核對測試報告中的 profile、weights 和 late_frames。

## Mac 單機檢查

取得 [Mac 配套分支](https://github.com/FANHAOHSIANG/carrotMAC-HUD/tree/test/c4-hud-upstream-candidate-20261221)。先拔除 C4，雙擊 `06-Parallax-Mac.command`。這個獨立 Python 程式使用 Apple Silicon 的 CoreML 與 ONNX Runtime。首次會下載 766,236,295 bytes 的模型，並逐一檢查 SHA-256、輸入輸出形狀、標準 PX V4.4.4 權重和通訊格式。若想用自己的模型檔，將其路徑作為參數傳入，驗證標準相同。

以合成資料測試 81 幀。暖機後統計縱向與混合模式各 20 幀，另檢查退出巡航和重設是否清空輸出。報告中的 `late_frames` 是本機耗時達 50 ms 的次數。即使為零，也不含鏡頭、C4 排程、USB、控制器或行車延遲。CoreML provider 出現也無法證明每個算子都在 GPU 上。只保留本機統計和硬體型號，無車輛影像。報告中 `ready_for_driving` 固定為 false。

## 僅限與車輛隔離的 USB 實驗台

1. Mac 退出原本的 JetLink App，避免兩個程式佔用同一 USB。專用主機不接收 HUD、模型上傳或遠端關機命令。C4 必須是這個配套測試版本、使用 USB、處於 offroad 且已在開機時選定標準 Parallax。連線過程不代改模型或巡航設定。
2. 檢查開機時的 `parallax` 欄位符合 `signed_parallax()`，模型檔 SHA-256 為 `74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9`。在開機前選定外接 `springbock`（含 Auto 配置）及 Carrot 巡航 1、2 或 3。兩端必須使用相同的 PX 模型。一般 Springbok（`833d8f…`）、NOO v8 或 Tony 固定模型都不可替代。模式 1 僅縱向，模式 2 可提供混合輸出，模式 3 由 C4 依路段決定是否請求、僅減速或提供混合輸出。所有候選仍須通過 C4 的控制條件。
3. 在 Mac 解壓目錄執行 `bash 06-Parallax-Mac.command --usb-bench`。每次都重跑離線檢查。只允許可辨認的實體 Apple Silicon Mac、40 幀全部低於 50 ms 且重設成功時才會等候 USB，最長 60 秒。這只是進入實驗台的門檻。
4. 必須同時確認 v2、`carrot_mac_px_v1`、`carrot_parallax_v444_bsd`、權重和模型檔相符。C4 會檢查常駐模型並送 10 幀重設暖機。主機遇到無效值、逾時運算或斷線會中止，不重送上一幀。Ctrl-C 結束，重啟才會再連。握手欄位不提供裝置身分認證，僅限可信的隔離連線。

此分支未改動正式 App、HUD、CAN、控制器、轉向限制或系統安全檢查。要恢復一般 Mac 使用方式，結束此程式並啟動既有 JetLink App。一般更新工具不會啟動 PX。
