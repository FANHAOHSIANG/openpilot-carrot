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
