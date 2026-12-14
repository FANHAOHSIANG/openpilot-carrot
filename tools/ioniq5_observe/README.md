# IONIQ 5 ｜Tony 五項增量移植 · 僅供觀察

本分支以 [長期 test 的 b393db52](https://github.com/FANHAOHSIANG/openpilot-carrot/commit/b393db52fed211eee238f85b38e59c543bdd2309) 為基底，參考 [Tony 原作者 carrot-wip 的 5d4fb5f9](https://github.com/TonyBinheWu/sunnypilot/tree/5d4fb5f94635434fcbe0bbc67a524b79247d9aa0)。本次只整合交接書五項，未合併整套 Sunny。2026-12-15 離線驗證。

**目前不具裝車或封閉場地驗收資格。** 原有 Hyundai CAN-FD 安全測試仍有 325 項失敗，涉及駕駛施力、轉向請求、煞車及轉送等案例。實際車型配置、Panda 韌體對應和保護狀態均未由本車資料確認。未修改 Panda、EPS、AEB、FCA、主機扭力設定、車型識別、MPC 或 CAN 發送程式。

## 功能與入口

在桌面測試環境開啟 Carrot Web → 工具 → IONIQ 5 觀察與回放，頁面為 /ioniq5-observe.html。開始連線前不訂閱。低速入彎與 DEC 兩個開關各自預設關閉，只記住本瀏覽器偏好。關閉頁面或停止連線會停止觀察訂閱。原有 HkgPhase1Assist 和 LowSpeedSteerObserveOnly 的儲存值保持原狀。無須為查看報告變更車輛設定。

| 提交 | 內容 | 已驗證 | 限制 |
|---|---|---|---|
| [1/5](https://github.com/FANHAOHSIANG/openpilot-carrot/commit/02d8a7eb1e1a5c087da0a81498bc8247a1f6adcf) | modeld、controlsState 與 ioniq5/turn.py。按本幀實際執行的模型區分內建、USB GPU 與 JetLink。沿用置中後的目標及原有曲率限制 | 26 + 19 項。讀取器、來源變化、對時、模型分支、接管及故障 | 未知模型、JetLink、重用的推論、資料過期或基準不符時不採候選。內建模型使用 artifact 名稱，未證明其檔案雜湊 |
| [2/5](https://github.com/FANHAOHSIANG/openpilot-carrot/commit/d46bdaa69de933df5cca59d6cb5efdf914110295) | longitudinal_planner、plan_trace.py 和 curve.py。發布既有 HKG 上限與原因，依訊息時間對應 Route、PRE、vTurn、前車、停車、巡航及當下規劃目標 | 18 + 15 項。另有 500 幀上限與原函式對照 | PRE 原始建議尚未代表採用。reference 是重建的較低上限，target_now 是規劃器輸出。兩者都無法證明車身實際減速度 |
| [3/5](https://github.com/FANHAOHSIANG/openpilot-carrot/commit/d8716bec96f15d212051cdb980c09ab442961f27) | coast.py 對照模型油門機率、既有加速度上界和規劃目標。顯示禁止正加速與恢復的假設結果 | 25 + 11 項。反覆否決、重設、停車、減速、低速起步 | Carrot 未選用 Sunny DEC，真實 DEC 狀態保持未知。線上只比較獨立規則，不代入假設的車身俯仰角或推定啟用 |
| [4/5](https://github.com/FANHAOHSIANG/openpilot-carrot/commit/7d1fbfc5d3e5ab78e5197674fef6b1fe1eb95af6) | steering_observations.py 與 limits.py。沿用現有自願開啟的低速觀察狀態，在暫存快照加入前一幀和駕駛施力，限制用副本比較 | 21 + 10 項。包含實際主機程式、合成車型、不同手動上限、駕駛接管與封包對照 | 限已確認 IONIQ 5 CAN-FD HDA2、CAMERA_SCC、扭力型且非角度控制。快照約 1 Hz，逾 1.25 秒失效。無法推斷 Panda 放行或 EPS 反應 |
| 5/5 | observer.py、stream.py、server/features/ws.py 與 Carrot Web。額外唯讀訂閱僅限同源單一連線，匯出只含指定診斷欄位 | 12 項 Python 與 21 項 Chromium。包含本機 WebSocket、重連、過期、獨立開關及匿名匯出 | 訊息匯流排以測試替身供應。未執行實體 C4 效能與時序驗證 |

觀察器訂閱 carState、controlsState、modelV2、longitudinalPlan 和 carrotMan。沿用既有輸出，新增訊息欄位僅供診斷。既有 76 個直接欄位的型別、位移和識別值比對相同。診斷每秒最多 5 筆，保留最新 600 筆。輸出 i5.live.v2 採相對單調毫秒，轉彎曲率為 1/m，速度為 m/s 或明列 km/h，加速度為 m/s²，扭力為主機指令值。欄位空白代表未確認。原始導航字串、路線、影像、座標、模型識別及裝置識別均不列入匯出。啟用瀏覽器觀察不會回寫設定或命令。

## 回歸

| 桌面回歸組 | 基底通過／失敗／跳過 | 移植版通過／失敗／跳過 | 結果改變 |
|---|---|---|---|
| 置中、控制、主機、駕駛讓步 | 374／0／0 | 374／0／0 | 0 |
| PRE、路線與彎速 | 278／3／0 | 278／3／0 | 0 |
| Hyundai CAN-FD 原生安全 | 353／325／245 | 353／325／245 | 0 |
| 合計 | 1,005／328／245 | 1,005／328／245 | 0 |

三項路線案例缺少 deviceState 測試輸入。沒有變更既有斷言或跳過條件。另計 157 項 Python 與 21 項瀏覽器檢查，全數通過。300 個控制時點和三組各 240 個主機時點在固定輸入的基底及候選版本中，所選控制值與記憶體內主機封包的雜湊相同。這些輸入為合成資料，仍缺本車同趟資料、硬體和完整建置驗證。

## 重新執行

使用兩份乾淨的 Linux 桌面工作樹，分別為固定基底與候選。測試依賴 Python 3.12、GCC、NumPy、pytest、pycapnp、CFFI、parameterized、aiohttp、Playwright 與 Chromium。CHROME_BIN 可指定既有 Chromium。執行腳本會在各自獨立的工作樹編譯桌面用 libsafety.so，遇到已有的檔案會先退出。本次是以 Git 物件驗證過的稀疏工作樹和桌面替身執行。完整環境可能另載入其他車型的跨模式測試。

```bash
# BASE_TREE、PORT_TREE 和 OUT 均使用絕對路徑。兩次執行分開檢查各組狀態。
bash "$PORT_TREE/tools/ioniq5_observe/checks/run.sh" "$BASE_TREE" "$OUT/base" baseline
bash "$PORT_TREE/tools/ioniq5_observe/checks/run.sh" "$PORT_TREE" "$OUT/port" candidate
```

查看各組 XML、log，以及候選版 metrics.json 與 summary.json。summary.json 可匯入本頁做合成回放。若任一組 pytest 有失敗，腳本跑完其他組後仍回傳非零。基底及本分支都會因上述已知失敗回傳非零。兩個結果逐案一致不代表風險解除。

## 回退

五筆提交依 1 至 5 排列。只在獨立工作樹使用 git format-patch -5 匯出，或以 git revert 由第 5 筆逆序撤回。第 5 筆的整合頁與測試依賴其他項目，單獨撤回前先退第 5 筆。若僅需停止觀察，關閉兩個觀察選項並停止連線即可，不清除任何原有設定。
