# 外部 Navi / vNAVI 資料相容性（隔離驗證）

基底：`4cc0ab31aff296e394e44bc112e7369a4e1fe4dd`（官方 1.0 整合候選分支）。

## 範圍與現況

這一階段只有資料解析與來源選擇的離線驗證，不改行車控制、CAN 訊息、
導航控制參數、ATC 啟用條件或既有 OSM/PRE。不是可上車啟用的新控制功能。

| 項目 | 外部 Navi | 原廠 vNAVI |
|---|---|---|
| 轉彎方向／距離 | 7714 guidance_current/next；相容的既有外部導航輸入 | 相容的車輛導航 TBT／已選路線 ADASIS |
| 道路限速／測速／減速丘／區間 | 7714 speed 及 SDI（需資料供應者實際提供） | 原廠導航訊息（需車型、原廠導航與訊息支援） |
| 路線幾何 | 外部 route.polyline；仍保持原來源 | 原廠局部導航候選；不等同完整原廠路線 |
| ATC 設定 | 既有 Carrot Navi ATC 設定 | 可另使用原廠專用設定；預設不啟用原廠路線控制 |

外部 NAVI 與原廠 vNAVI 的顯示名稱不互換。外部連線且無目前提示時也不可
把舊原廠提示與外部路線混合。斷線後，依既有規則處理新的有效資料。導航
取消或偏航不能留下已取消的轉彎、測速或路線資料。當前路段明確有效的限速
與指定路線距離事件不同，解析器在 offRoute 時仍可保留前者。

## 執行結果

以候選分支的兩個原始模組（carrot_navi_control.py、navigation/source.py）
逐 byte 核對 Git blob SHA。原有 test_carrot_navi_control.py 七項及新增
test_external_navi_data_contract.py 九項，以 Python 3.12 直接逐一執行，共
16/16 通過，無實車、網路 Socket、CAN 或控制輸出。新增案例同時提供轉彎、
限速、固定測速、減速丘及區間資料，另驗證來源隔離、偏航、空指示、
斷線、重連、清除路線及無效資料。

這不是完整 CarrotMan 或車輛控制回歸。現有完整測試（test_waze_mapbox_navigation.py、
test_carrot_navi_serv.py、test_carrot_navi_route_bridge.py、
test_vehicle_navi_adasis_turn.py）需要相應執行依賴；本輪未執行。特別是
台灣外部導航程式是否真的提供正確的轉彎、測速、路段分類與路線資料未驗，
並非只要畫面出現 NAVI 就可認定功能都有效。原廠 IONIQ 5 實際導航訊息亦未確認。

不因此改變任何控制項目、正式分支或設備。來源資料和顯示可先核對；不要以
此文件或測試通過作為實車駕駛驗證。

## Carrot Web 設定整合（2026-12-22）

在「設定 → 導航連動 · NAVI／vNAVI → 外部 NAVI（高德）與共用設定」
可集中看到原有導航轉彎、測速、速限、減速帶、彎道與轉彎選項。原廠
vNAVI ATC 及原廠導航專用減速卡片不變。共用設定不代表外部專用，原廠
vNAVI 在未啟用專用 ATC 設定時仍沿用既有共用值。號誌與煞車燈留在駕駛控制。

這是選單移動，不新增參數、不改預設或現有儲存值、不改 CAN 或車控行為。
原廠專用高速公路及快速路 ATC 速度（VehicleNaviAtcHighwaySpeed）繼續保留；
外部對應的讀取名稱 AutoTurnControlHighwaySpeed 未註冊於原生參數清單、
也沒有既有 Web 設定。未經完整驗證，不將它偽裝為可用選項或借用原廠值。
