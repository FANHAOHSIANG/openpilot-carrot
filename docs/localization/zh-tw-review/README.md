# 繁體中文化離線驗收（2026-12-07）

基準：`test/carrot-wip-upstream-20261104` / `376c54c6b7208f5e9253d5a45843c758e6c2658d`。
範圍：顯示用語、預設語言及 Web 翻譯；不調整控制、警告判定、傳輸、原始 Log 或車輛設定。保留明確選擇的英文與韓文。

- C4 / cluster / JetLink / DM：本次指定 pytest 套件 205 passed（略過 repo conftest 的三個設定警告）；使用隔離 Linux、原生 IPC/Params、鎖定 Raylib post103、合成訊號。四種減速來源實際 draw call 驗證、靜態接管警告及 JetLink 準備提示。C4 1080×540（50% 縮放），無實際道路相機。
- C4 直連 HUD：本次 14 張 P/R 合成畫面，深淺色、倒車、天氣、左右轉向、警告。未連接實體 USB；本次未重跑獨立基準的逐像素比較。倒車軌跡是既有示意，不代表安全測距。
- Carrot Web：npm run check 890 passed。隔離唯讀 mock 的桌面五個主分頁可展開；手機直式畫面仍有 mini HUD 覆蓋，設定資料空白，不能宣告全部視覺通過。原始 API/終端機指令、診斷代碼保留。此前藍牙/eGPU/導航有獨立 mock 渲染。
- Mac HUD：另庫草稿 PR #13，dd342327d7f3d6ba5231e2fb1637254210b607b8，三個 PR workflow success。本次以 Linux helper 渲染 11 個風格及 5 個 JetLink 狀態，僅確認合成顯示，不驗證 Mac/iPhone 真實連線或警告嚴重度。其他協作者設計保留。
- 未驗收：所有動態文字/警告組合、完整設定資料、手機 Web 部分頁面、C4 實機字型圖集/畫面/FPS、實體 Mac/USB/HUD。未知錯誤原文保留。不合併、不部署實車。

以下 JPG 由原始 Raylib PNG 縮放拼接，僅合成測試資料，並非 AI 示意圖或真實行車照片。原始 PNG 與紀錄保存在 Box /workspace/carrot-research/ui-preview/ 與 localization-progress/。

## C4 行車
![C4 行車畫面](c4-onroad.jpg)

## C4 直連 HUD 停車與倒車
![直連 HUD](c4-direct-hud.jpg)

## Mac 外接 HUD 代表風格
![Mac HUD](mac-hud-themes.jpg)

## Carrot Web 手機版與設定目錄（run10）

本輪在既有模擬器中，以實際設定目錄及預設值建立唯讀 API 測試資料；使用既有 `mini_hud=off` 選項驗證一般頁面、`mini_hud=force` 驗證迷你 HUD。未改變迷你 HUD 模式切換規則。10 張一般分頁及 4 張迷你 HUD PNG 已保存。兩種寬度的五個主分頁均可展開，截取的可見文字無韓文、頁面寬度未溢出；仍保留技術代碼、標準速限標誌及少量英文診斷標籤，並未驗證每個設定詳情與動態狀態。以實際畫面目視確認手機設定、vTurn 及 PRE。
設定目錄 238 項；本輪轉換／校訂 732 筆以上中文顯示字串，結構化比對確認除 zh/cgroup/ctitle/cdescr/tgroup/ttitle/tdescr 外資料完全相同。Web 892/892、設定 schema 60/60（3 個既有 pytest 設定警告）。僅更新兩個原本寫死簡體中文的測試字串，保留數值及安全斷言。所有測試使用模擬資料，無實車驗證。

![手機 Web 與迷你 HUD](web-mobile.jpg)

## 管理者最新顯示規範（run11）

行車功能來源短標籤保留英文：vTurn、PRE、GAS、ROUTE、ATC、ATC2、OSM、NOO、TBT。一般設定說明、警告及其他文字維持繁體中文。原有來源分類、一般 turn 與 ATC 的映射、控制與安全機制不變。此前中文減速標籤截圖為歷史驗證，非目前標籤規範。C4 模擬渲染 vTurn/PRE/GAS/ROUTE/OSM/NOO 及繁中接管警告，69 項指定 Python 測試、892 項 Web 測試通過。Mac 更新補丁已在隔離 fixture 與協作者複本驗證可套用、還原及保留九種縮寫；待新版本實際渲染與遠端 CI。未部署實車。
