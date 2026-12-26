## 1221 測試版 · M4 雙 HUD 立體物件

配對使用 [C4 1221](https://github.com/FANHAOHSIANG/openpilot-carrot/tree/test/c4-hud-upstream-candidate-20261221) 和 [Mac 1221](https://github.com/FANHAOHSIANG/carrotMAC-HUD/tree/test/c4-hud-upstream-candidate-20261221)。兩端都要更新。這是顯示實驗，尚未在實車、M4 或 TURZX 面板驗收。原有的 JetLink 駕駛模型不變。

1. 停車並退出 JetLink 和 HUD helper。C4 切到上述測試分支。在已裝有 CarrotMacHUD 的 Mac 解壓 [測試包](https://github.com/FANHAOHSIANG/carrotMAC-HUD/archive/refs/heads/test/c4-hud-upstream-candidate-20261221.zip)，先執行 `Vision-Options.command` 選擇功能，再執行根目錄的 `Start-IONIQ5-HUD.command`。首次安裝需要網路和辨識權重。重開 JetLink。
2. 保留 USB 連線。兩台裝置也要在可互通的私人 IPv4 區網，允許 Mac 本機網路權限。訪客網路、熱點隔離或 VPN 可能阻斷回傳。不需要設定路由器轉發。只接 USB 仍可用原有 Mac HUD。
3. 在「設定 → 顯示 → 外接 HUD」啟用 Mac HUD，接上面板並切到有 3D 車道的模式，例如模式七。使用 C4 直連面板時另開 C4 HUD，選預設 3D 視角。此版需要 Mac HUD 正在輸出 3D 場景，切成道路攝影機、停止 helper 或缺少校正就不會送出新位置。
4. 停妥並保持車機行車畫面啟動，由乘客核對。Mac 的 `~/Library/Application Support/CarrotMacVision/worker.log` 應有新鮮 ROAD 影格與 HUD 回報。有可定位物件時，C4 內建畫面會出現 M4 3D 小圖，C4 直連 HUD 則在 3D 車道上顯示。關閉區網後，C4 額外物件應隨資料過期消失，Mac 可繼續使用 USB。空畫面不代表前方淨空。
5. 要停用回傳，停止 Mac Vision 背景辨識並退出預覽。要還原，停車退出 JetLink 和 helper，改回原 C4 分支並以原 Mac 安裝包重新安裝 HUD。

### 1221 視覺選項

在 Mac 解壓縮資料夾執行 `Vision-Options.command`，按住 Command 複選。儲存後退出 JetLink 和 HUD helper，執行 `Start-IONIQ5-HUD.command`，重開 JetLink。設定留在 `~/Library/Application Support/CarrotMacVision/vision-options.json`。選單取消不變更設定。

| 選項 | 初始值 | 用途 |
|---|---|---|
| 前方物件辨識 | 開 | 車輛、行人、兩輪車、三角錐、斑馬線 |
| 雙鏡頭融合 | 關 | 需開啟物件辨識。窄角與廣角拍攝時間相差最多 80 ms，廣角只用校正可靠的中央範圍，重疊目標優先窄角。三角錐和斑馬線沿用窄角 |
| 3D 環境佔用 | 關 | 僅非商業研究。首次下載並核對約 36 MB [模型與授權](https://github.com/TonyBinheWu/sunnypilot/releases/tag/formosa-front-occupancy-research-v1)，只用窄角。青色地磚和線框為可見表面，紫線為估距區間 |
| M4 GPU 優先 | 開 | YOLO11n 使用 PyTorch MPS，失敗回退 CPU。斑馬線與佔用透過 Core ML 允許 CPU 和 GPU，三角錐維持 CPU。後端選擇不代表每一層都在 GPU 執行 |
| Mac HUD 顯示辨識結果 | 開 | 關閉時仍需保留 Mac 3D helper 與面板，供 C4 回傳投影 |
| 回傳至 C4 HUD | 開 | 同時控制 C4 內建透視小圖與直連 HUD 的新增圖層 |

Carrot Web「設定 → 顯示 → 外接 HUD」分別選擇 C4 和 Mac 的「類 Tesla」風格，切換成淺色道路、藍色路徑與俯視角度。這一版沿用原選項並更新樣式，其他主題不變。C4 內建螢幕保留小圖。未更改原廠儀表、轉向、方向燈或駕駛模型。

缺影格、時間差超標或校正不足時不融合。查 `worker.log` 的 YOLO 裝置、dual 配對時間與 occupancy 結果。漏判和錯位可能來自坡度、廣角邊緣、遮擋及校正。沒有格子時不可推定淨空。停車檢查延遲，若影響原有 JetLink，請停用額外推論。完整 Lat2V Edge 只在獨立研究分支。

USB HUD 快照帶有原始影格時間、相機參數與一次性回傳金鑰。Mac 回傳至 C4 的私人區網 UDP 封包上限 1200 bytes，含 HMAC、最多 16 個目標、72 個地面或離地格子與 8 段區間。無影像，未加密，請使用可信任網路。C4 排除錯序、重複或拍攝時間超過 750 ms 的封包。

