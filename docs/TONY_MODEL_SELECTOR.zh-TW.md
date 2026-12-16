# Tony 大小模型選擇器

本測試分支將觀察設定與行車使用的模型庫分開。基底為 `test/carrot-wip-upstream-20261104` 的 `9b471d83`，模型目錄和執行元件參考 [Tony 的 carrot-wip](https://github.com/TonyBinheWu/sunnypilot/tree/6ae97715b35a11a5a2455ca1f38faa9ae0664ffd)。保留 [sunnypilot 授權聲明](../openpilot/sunnypilot/modeld_v2/LICENSE.md)。

## 操作與判讀

1. 在 Carrot Web 的「工具 → 大小模型選擇器」或車機「設定 → 裝置」分別選擇小模型、大模型和 GPU 優先順序。行車中、輔助已啟用或強制停駛時，系統會拒絕變更。
2. 等候下載和雜湊驗證完成。兩個介面共用設定。檔案遺失時，重新選取原模型並按「驗證與修復」。模型與執行環境按需下載，部分檔案需要數百 MB 或更多可用空間。
3. 在網頁按「試跑已儲存設定」，可直接驗證剛才的選擇。「本次開機」保留開機當下的設定，僅重新啟動服務不會更新這份紀錄。選擇器不會在開機時自動下載或試跑。
4. 試跑須取得有效且最新的點火關閉訊號。若訊號過期、點火開啟或離開停駛狀態，試跑就會停止。試跑使用合成 NV12 影像，不讀取實車攝影機影像。
5. 「優先外接 GPU」在偵測到相容的外接 GPU 時先測大模型。如果缺檔、執行失敗或找不到外接 GPU，會嘗試小模型，最後才是內附的 CD210。「只用內建 GPU」略過大模型。請以結果最後列出的名稱確認哪個模型實際通過。三次推論的時間僅代表本次試跑。

## 範圍

清單有 85 個小模型選項及 34 個大模型選項，包含使用同一組權重的別名和不同視角設定。列入清單不代表檔案已下載、符合硬體條件或通過推論。部分型號需要指定的 GPU、執行環境或既有供電設定。獨立 lat2v 的錄影回放與 Fusion TW v2 預覽不在這次移植範圍。

觀察結果不傳送給行車控制。原有的外接模型庫、JetLink 與行車用 modeld 維持原設定，測試快取與失敗標記放在獨立的 model-observer 目錄。這項驗證未涵蓋車機 GPU 的效能、道路安全或實車控制。

## 離線複驗

在儲存庫根目錄使用有 ONNX Runtime 的 Python 3.12 環境執行以下測試。CPU 測試使用儲存庫內的 CD210 權重、兩種相機尺寸及合成影像。JetLink 測試需要可建立具名 Unix 通訊端的 Linux 環境。

```bash
PYTHONPATH=.:opendbc_repo:third_party/jetlink:tinygrad_repo python3 -m pytest -c /dev/null --noconftest -q -rs \
  openpilot/selfdrive/modeld/tests/test_observation*.py \
  openpilot/selfdrive/modeld/tests/test_jetlink.py \
  openpilot/selfdrive/carrot/server/tests/test_driving_models.py
node --test openpilot/selfdrive/carrot/web/tests/driving_models.test.mjs
```

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.
