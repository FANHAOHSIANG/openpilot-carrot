# C4 與 iPhone 的 JetLink Wi-Fi 連線

1. 在支援 **Connect over Wi-Fi** 的 iPhone JetLink App 中，開啟開發者設定裡的這個選項。
2. 開啟 iPhone 個人熱點，讓 C4 加入該 Wi-Fi。
3. 在 C4 開啟 **Settings → Network → JetLink Wi-Fi**，然後重新啟動 C4。關閉開關並重新啟動可回到原有的有線或自動模式。

C4 主動連到 iPhone 熱點位址 `172.20.10.1:5599`，並沿用 iOS 的模型選擇與準備流程。Wi-Fi 模式不會占用 USB。

既有的 `/data/jetlink-transport` 設定在首次使用開關前仍有效。手動指定的 `JETLINK_TRANSPORT` 環境變數具有最高優先順序。

iPhone App 開啟此選項時會在其網路介面監聽。請在自己管理的個人熱點使用，使用完畢後可在 App 關閉選項。

- [iPhone 端上游改動](https://github.com/zoompilot/jetlink/commit/962e27888ca04c0a94720c8d3f1f64307237f5a6)
- [C4 端上游傳輸改動](https://github.com/zoompilot/jetlink/commit/cb97d5e82e3d5fd7f31a05f7f82e40c32a9fcd07)
