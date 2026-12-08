# Codex 任務交接：C4 直連 HUD 儀表風格與雙款流光移植

日期：2026-12-08。管理者已要求先移植 C4 直連版本，儀表風格一起移植，並指定由 Codex 執行。本文件是待執行任務，不是已啟動 Codex、完成移植或實車驗收的證明。

## 1. 接續位置與已完成的準備

目標儲存庫：FANHAOHSIANG/openpilot-carrot。
唯一允許更新的既有分支：test/carrot-wip-upstream-20261104。
本交接前核對的分支 SHA：1753ca56182bc94a7ce7ca27053c7632d12388e1。
原 C4 runtime 基準：e6e91acdcb34f7109d18c29e5bcb0b48ba84bc1c。

Mac 顯示來源：FANHAOHSIANG/carrotMAC-HUD，test/tony-external-hud-20261130，固定 SHA c7632dcdbf9e51f6f779b164dc89d84d0f6251ee。Mac main 的 31777dacb38c09e6ee992dc91661cade9624900e 不含 c7632dc 的監控儀表避讓修正，不要拿較舊 main 代替本次來源。

1753ca5 只新增 .github/workflows/c4-hud-port-check.yml；來源蒐集 CI 47996365339 已成功，V2 唯讀回歸 47996365207 也成功。這不是 C4 runtime 移植測試通過。來源附件 artifact 16139490901，ZIP SHA256 e526b18210f89313d1b87bbc53b3942be69202ebec42a3afe502829ddeeda547，262 個來源檔案均已逐一核對 manifest。沒有字型檔或私人 Log。

開始前讀取適用 AGENTS.md、既有 HUD 文件與最新協作者修改，重新核對目標 HEAD、CI、PR 及 Release。不得 reset 回上述舊 SHA；若有人更新分支，從最新可驗證版本接續。CI 執行中不重複推送。不重做來源蒐集、不無限新增研究項目。

## 2. 本輪交付目標

將 Mac 已實作的原生儀表與卡片造型移植到 C4 renderer。優先黑金 premium、青藍 technology、BMW 鈷藍、Hyundai 薄荷像素、Tesla 石墨、Fusion 紫灰；保留 clarity 及其餘既有主題。先列出兩端所有主題與設定 ID 的對應，不擅改既有 ID，也不把 Mac 的設定編號直接當成 C4 的編號。

保留經典光條 classic 與連續後掠 sweep，一次選一種，不刪除其中一款、不疊加。兩款共用可設定的啟動、退出加速度與持續時間。預設仍為 1.8 m/s²、1.2 m/s²、0.35 秒；特效預設關閉。平緩加速與巡航不新觸發，不為了展示而降低門檻。

接入 Carrot Web 既有 C4 直連 HUD 設定區，與 Mac 外接 HUD 獨立。優先沿用已有開關／欄位；確定不存在才新增 C4 專用顯示參數。不要讓 ClusterMacHud* 參數控制 C4，不增加第二套重複設定頁。非法門檻、半組設定、來源過期必須明確拒絕或安全回退；關閉特效和切回原版要能立即生效。

## 3. 主要程式入口與移植邊界

C4：openpilot/selfdrive/carrot/cluster/cluster_renderer.py、cluster_models.py、cluster_live.py、cluster_config.py、cluster_display.py，以及既有 Web 設定目錄、服務與測試。

Mac 參考：MacVision/hud_signature.py、hud_style.py、hud_material.py、hud_route_trim.py、hud_motion_art.py、hud_road_flow.py、hud_warp.py；由 install.py／install_base.py 查閱顯示掛鉤及布局依賴。

不可直接在 C4 執行整套 MacVision 安裝器：它包含 Mac worker、辨識圖示、模型與使用者目錄等不同責任。本輪只接入經審查的顯示功能。不得把 ~/Library、appearance.json、CARROT_HUD_DIR 或 Mac snapshot 偏好讀取流程當成 C4 的設定來源。C4 依現有本機 Params／顯示狀態更新節奏取值，不增加逐幀磁碟讀取。

沿用原生數值、導航、警告、燈號與場景座標；不以假油量、假車輛、假導航或固定連線成功狀態填畫面。儀表裝飾環不是額外感測值。所有來源保留授權與來源註記，不散布字型檔。

不修改 JetLink 核心傳輸、模型推理、相機擷取、modeld、controlsd、規劃與車輛控制；不引入雙路 YOLO／Occupancy 或新增推理程序。不得停用 FCA／FCW／AEB 或其他安全保護。

## 4. C4 特別要驗證的地方

目前 C4 自動啟動程式的 USB HUD 設定是一般 10 FPS，UsbGpuActive 時 5 FPS。重新核對程式後保留現行政策，不因動畫不順就提高 FPS、放寬過期時限或降低主模型頻率。特效必須以真實經過時間推進，而不是每幀固定前進一格；檢查 5／10 FPS 的觸發累積、閃爍、淡出、掉一幀及凍結情境。

Mac WarpGate 有以 state 物件與時間判斷凍結的機制。移植前核對 C4 state 的生命週期與既有資料新鮮度，不能把重新建立物件誤認為收到新車況，也不能把重用有效 state 誤報為資料斷流。不得靠延長 TTL 把測試弄成通過。

原生車速、前車距離、導航、加速度表、胎壓及警示應受保護。導航／監控／左右布局交換／相機／環視／P-R 等模式分別核對剪裁座標、縮放、線寬及光暈；不可照搬導航版固定遮罩。警示、煞車、方向燈、雙黃燈、盲點、變道及資料失效等退讓沿用已審查邏輯。

## 5. 可直接接續的測試與證據

先跑既有 C4 HUD、Web／設定、安裝／回退及安全相容性測試，再新增移植測試。Mac 的測試成功不能直接算作 C4 成功。

使用來源 scripts/fixtures/hud-anonymous-guard-traces.json 與 scripts/replay_hud_guard_traces.py 的方法作為參考。case-1／case-2 的持續加速受到方向燈等旗標阻擋，預期不啟動；case-3 方向燈解除後重新累積，預期只啟動一次，啟動後略低於 1.8、仍高於 1.2 時不反覆閃爍。這些是已去識別化的實錄衍生值，不是原始雙鏡頭畫面。

在真正 C4 renderer 執行 11 主題切換與退讓回歸；六個優先主題提供 1920×462 PNG、兩款流光 GIF／MP4，以及同條件開／關與新／舊對照。不能用生成圖、Mac renderer 截圖或偽造遙測冒充移植成果。合成資料與實錄衍生資料分開標記。

保留繁中 glyph 檢查與警告文字；缺字不能跳過或移除字串來過測試。新增裝飾不得改變關鍵數值與警示區；保護區以實際 C4 版面逐像素核對。原版與關閉特效路徑應回復既有行為。

分開量測繪圖、讀回、編碼、輸出成本，報樣本數及中位數／P95／P99。Linux 軟體渲染與 PNG 讀回只能是離線成本，不能宣稱 C4 GPU、USB 面板光學 FPS 或 JetLink 並行負載已驗證。沒有實機就列待驗證，不安排公共道路急加速測試。

本輪不等待廣角影片；缺廣角影像不影響顯示移植。也不宣稱已完成雙鏡頭辨識、跨鏡頭去重或公尺深度。

## 6. 提交與完成條件

在目前工作區保留協作者修改，不新增分支、不強推、不合併 main／stable、不安裝到車輛。只以預期 SHA 保護更新指定既有分支。若 Codex 環境不能安全更新該分支，交付完整 diff 與測試證據，明列未推送，不自行另開遠端分支。

沿用或補強 .github/workflows/c4-hud-port-check.yml，將來源準備逐步升級成真正 C4 原生渲染與回歸驗證；不得把「沒有測試目錄所以略過」當成完成。失敗讀實際 logs，最小修復，不能只改測試預期掩蓋回歸。

交付必含負責人、實際修改檔案、完整 commit SHA、分支、PR／CI 狀態、原生圖片動畫與 SHA256、使用 fixture、測試結果、已知問題、停止／回退方式，以及實機待驗證清單。功能至少有實作與單元／離線證據；實機與正式發行成熟度不得跳級。

目標是完成可驗證的 C4 顯示移植，不只回報方案。沒有執行、沒有檔案或沒有成功 CI 的項目，明確寫未完成。完成本輪後停止擴張範圍。
