# wide.91 Link 號誌候選接收

新增獨立 experimentalPhaseRaw / experimentalPhaseDeadlineMonoTimeNanos；只供 HUD 診斷標示 MAP? G/R，保留原中性倒數及燈態。未確認的 2/4 不會寫入 redOn/greenOn、起步或煞車控制。候選限時 1 秒，須現有 guidance active、來源及秒數相符。舊 App 不提供新欄位時維持原顯示。
本修改不包含原生 PRE 控車或線性控制解鎖；wide.91 的 PRE 仍記錄本機診斷。新增獨立接收單元測試；完整 C4 schema 建置與實機驗收尚未執行。