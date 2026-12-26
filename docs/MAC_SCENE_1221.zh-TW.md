## 1221 測試版 · M4 雙 HUD 立體物件

配對使用 [C4 1221](https://github.com/FANHAOHSIANG/openpilot-carrot/tree/test/c4-hud-upstream-candidate-20261221) 和 [Mac 1221](https://github.com/FANHAOHSIANG/carrotMAC-HUD/tree/test/c4-hud-upstream-candidate-20261221)。兩端都要更新。這是顯示實驗，尚未在實車、M4 或 TURZX 面板驗收。原有的 JetLink 駕駛模型不變。

1. 停車並退出 JetLink 和 HUD helper。C4 切到上述測試分支。在已裝有 CarrotMacHUD 的 Mac 解壓 [測試包](https://github.com/FANHAOHSIANG/carrotMAC-HUD/archive/refs/heads/test/c4-hud-upstream-candidate-20261221.zip)，執行根目錄的 `Start-IONIQ5-HUD.command`。首次安裝需要網路和辨識權重。重開 JetLink。
2. 保留 USB 連線。兩台裝置也要在可互通的私人 IPv4 區網，允許 Mac 本機網路權限。訪客網路、熱點隔離或 VPN 可能阻斷回傳。不需要設定路由器轉發。只接 USB 仍可用原有 Mac HUD。
3. 在「設定 → 顯示 → 外接 HUD」啟用 Mac HUD，接上面板並切到有 3D 車道的模式，例如模式七。使用 C4 直連面板時另開 C4 HUD，選預設 3D 視角。此版需要 Mac HUD 正在輸出 3D 場景，切成道路攝影機、停止 helper 或缺少校正就不會送出新位置。
4. 停妥並保持車機行車畫面啟動，由乘客核對。Mac 的 `~/Library/Application Support/CarrotMacVision/worker.log` 應有新鮮 ROAD 影格與 HUD 回報。有可定位物件時，C4 內建畫面會出現 M4 3D 小圖，C4 直連 HUD 則在 3D 車道上顯示。關閉區網後，C4 額外物件應隨資料過期消失，Mac 可繼續使用 USB。空畫面不代表前方淨空。
5. 要停用回傳，停止 Mac Vision 背景辨識並退出預覽。要還原，停車退出 JetLink 和 helper，改回原 C4 分支並以原 Mac 安裝包重新安裝 HUD。

Mac 以既有 YOLO11n、三角錐和斑馬線模型在 CPU 上辨識。Mac HUD 依 ROAD 接地點、相機校正和平地假設估算位置，沿用路緣過濾及前車配對。坡道、遮擋或校正誤差會造成錯位。C4 用簡化模型繪製，與原生前車重疊時保留原生車模。涵蓋汽車、卡車、公車、機車、自行車、行人、三角錐和斑馬線。沒有環境佔用網格、環景、車輛方向估測、方向燈控制或 lat2v 推論。

USB HUD 快照提供每幀的驗證金鑰和 C4 動態 UDP 埠。Mac 僅回傳幀號、最近 16 個目標的類別和右方／前方公尺數及 HMAC 驗證碼。區網回傳無加密，請使用可信任網路。C4 排除重複、錯序和超過 750 毫秒的結果，依據原始 C4 拍攝時間判定。這些資料只進入 HUD。
