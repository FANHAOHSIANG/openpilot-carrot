# Tony 大小模型選擇器

本分支將選擇器接入行車用的 `modeld`。基底為 `test/carrot-wip-upstream-20261104` 的 `9b471d83`，模型目錄和執行元件參考 [Tony 的 carrot-wip](https://github.com/TonyBinheWu/sunnypilot/tree/6ae97715b35a11a5a2455ca1f38faa9ae0664ffd)。保留 [sunnypilot 授權聲明](../openpilot/sunnypilot/modeld_v2/LICENSE.md)。

## 操作與判讀

1. 停駛後，在 Carrot Web 的「工具 → 大小模型選擇器」或車機「設定 → 裝置」選擇小模型、大模型和 GPU 優先順序。等候下載與驗證完成。行車中、輔助已啟用或強制停駛時，系統會拒絕變更。
2. 在 Web 選「所選模型」並按「儲存供下次開機套用」，或在車機選「下次開機 → 自選駕駛模型」，核對整組設定並確認。舊版的試跑設定不會自動啟用。啟用後，模型輸出會進入規劃與控制流程，可能影響轉向及車速。
3. 完整重開車機。啟動器會在 Web、外接模型準備和 `modeld` 啟動前固定這次使用的設定。重新啟動服務不會套用新選擇。選擇 Michael RL V2 或 Rebel Legion 時，車機會在啟動期間編譯並記錄檔案雜湊。
4. 在「即時推論」確認實際發布結果的模型。「本次開機」是開機時的選擇，「下次開機」是待套用設定。「載入中」或沒有回報無法證明模型已在行車。只有三種有效訊息均已發送，才顯示「使用中」或「已回退」。
5. 要恢復原有流程，停妥排入 P 檔或進入停駛狀態，在 Web 選「Carrot 原設定」，按同一個「儲存供下次開機套用」。確認「已儲存」再完整重開車機。原有外接及自選模型偏好都會保留。

## 模型接入與回退

「優先外接 GPU」先嘗試指定的大模型。外接 GPU 缺席、模型無法載入或推論失敗時，改用所選小模型。小模型失敗時由已預熱的 Carrot 原內建模型接手。「只用內建 GPU」會略過外接模型與 JetLink。選用原有外接模型時仍沿用原本的安裝、拒用標記和復原規則。選用 Tony 大模型時不會改用其他已快取的大模型。

Scarab、Springbok 與特殊視角模型需要前鏡頭和廣角鏡頭同時可用，且 `UseWideCamera` 已啟用。模型執行使用原有同步畫面及校正資料。推論逾時、必要輸出形狀錯誤或數值異常時，丟棄該幀，等下一組同步畫面才執行備援。回退不保證行車輔助持續可用。CAN、Panda 和致動器限制保持不變。

網頁的「試跑」可選用合成影像做獨立檢查，須有最新的點火關閉訊號。試跑結果不會送給控制器，也不影響啟用狀態。重新選取原模型並按「驗證與修復」可補下載損壞或缺少的權重。

## 驗證範圍

清單有 85 個小模型及 34 個大模型選項，包含別名和不同視角設定。型號能否執行仍取決於 GPU、攝影機、可用記憶體與供電。lat2v-2 標籤共用 ETCW 權重，未包含獨立 lat2v 的錄影回放或 Fusion TW v2 預覽。主機回放使用合成資料和模擬硬體，尚未驗證實體車機的推論時限、熱負載、硬體切換或封閉場控制。

## 離線複驗

在儲存庫根目錄使用有 ONNX Runtime 的 Python 3.12 環境執行以下測試。CPU 測試使用儲存庫內的 CD210 權重、兩種相機尺寸及合成影像。JetLink 測試需要可建立具名 Unix 通訊端的 Linux 環境。

```bash
PYTHONPATH=.:opendbc_repo:third_party/jetlink:tinygrad_repo python3 -m pytest -c /dev/null --noconftest -q -rs \
  openpilot/selfdrive/modeld/tests/test_driving*.py \
  openpilot/selfdrive/modeld/tests/test_observation*.py \
  openpilot/selfdrive/modeld/tests/test_jetlink.py \
  openpilot/selfdrive/carrot/server/tests/test_driving_models.py
node --test openpilot/selfdrive/carrot/web/tests/driving_models.test.mjs
```

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.

### 與 openpilot 1.0 移植合用

正式 `carrot-wip` 的「Carrot 原設定」保留既有內建模型和外接模型規則，不會自動改用 Scarab。要使用 Scarab，請先準備「Scarab (openpilot 1.0)」，選為小模型後儲存「所選模型」。需要同步道路／廣角畫面；載入或推論失敗時持續沿用原有內建模型的備援規則。

初版移植只包含模型選擇及推論接入。後續正式分支另帶入 1.0 前車軌跡預測與視覺彎道減速，保留既有跟車、OSM／導航減速及彎道置中路徑。未移植測試分支的 CAN 改動，不變更 Panda 安全參數或既有巡航啟用條件。原測試分支的實車紀錄不能代替正式分支的實車驗證。

### JetLink 官方模型的試驗路徑

- 車輛停妥並排入 P 檔時，保留已備妥的小模型，從標記支援 JetLink 的大模型選一款，行車優先順序選 **JetLink**，確認後下次開機才生效。「優先外接 GPU」仍是原有的 USB GPU 選項。
- 這個測試版只接已支援 JetLink protocol 3 的 Mac／手機 App。先在 App 端停駛準備並選同一個模型；車機不會替外接端上傳、切換模型或推送更新。尚未驗證 Jetson 或其他主機。
- 真正接上必須符合該款官方 ONNX 出檔的 SHA-256、輸入形狀和輸出欄位，並由兩路同步道路畫面送出有效結果。不符、未連線與外接推論失敗時保留所選小模型的備援路徑；不變更車輛接管條件。請勿將離線測試結果當成上路驗證。
- 來源：comma.ai 的 ONNX [f78ed37d-afad-4dbc-8050-40ea885eedde/12864](https://huggingface.co/commaai/openpilot_driving_models/tree/a9684c71d33ab16a6ecb235be05543cce29fc985/f78ed37d-afad-4dbc-8050-40ea885eedde/12864)，與 [JetLink 模型索引](https://github.com/zoompilot/jetlink-model-index) 核對。模型檔未納入程式庫。

- 測試分支固定官方模型清單的 2026-12-16 快照：27 款（含 1 款標記 Preview）。[官方來源](https://github.com/zoompilot/jetlink-model-index)。車機不會自動從網路更新支援名單。
- 27 款均以官方模型檔尾端的 ONNX I/O 與輸出切片建立規格，再核對官方索引的檔案識別及 I/O 資料。這只是離線契約驗證，並不代表每款都已在 Mac/iPhone 上實跑。兩端必須選相同模型；舊版 App 若不回報 Behavior Conditioning 的附加輸入，不會啟用該模型。新版使用官方已公布的固定值 1.0，不提供調校選項。
- Springbok (openpilot 1.0) 對應 JetLink App 的 Springbock Model (December 08, 2026)。兩個公開 comma 版本的編譯模型檔相同，但 Carrot 的車輛行為仍須獨立驗證。

### P 檔儲存供下次開機套用

車輛停妥並排入 P 檔，且輔助駕駛未啟用時，可在點火仍開啟的情況下選好大小模型與外接方式，按一次「儲存供下次開機套用」。恢復 Carrot 原設定也使用同一個按鈕，不會覆寫大小模型選擇或驗證自選模型檔案。看到「已儲存」再熄火，不必另外按啟用。車機本次開機與即時推論不變；程序重啟亦不套用，要等下一次完整開機。

儲存時車機需收到有效且未逾時的 P 檔、靜止訊號，並且已建立本次開機快照。寫入前會再檢查。P 檔流程只會驗證已備妥的模型檔案，不能下載、安裝、編譯或試跑；若缺檔或驗證失敗，需先在原本允許準備模型的停駛狀態完成準備。JetLink 大模型仍由外接 App 準備，且須通過原本的連線與模型驗證。
