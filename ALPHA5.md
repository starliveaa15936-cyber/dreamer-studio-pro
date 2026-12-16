# Dreamer Studio Pro 4.0 Alpha 5

## 建立一張圖片

1. 在「專案素材」點「Gen AI · 生成圖片／影片」。每次開啟預設為圖片、16:9、1K。輸入自訂提示詞，例如「雨後的海邊車站，暮色，窗上細雨，遠方燈塔亮起，電影底片質感」。
2. 選 Google AI Studio 付費 API 或 Vertex AI。「測試連線」只讀取計費專案和模型資料，不送出生成請求。
3. 到 [Cloud Billing](https://console.cloud.google.com/billing) 核對帳戶、抵免效期、適用服務與餘額。使用 [AI Studio](https://aistudio.google.com/spend) 時確認付費層與付款方式。若是預付制，[Google 計費說明](https://ai.google.dev/gemini-api/docs/billing) 要求預付餘額為正，合格的 Cloud 抵免才能生效。
4. 輸入願意使用的可用抵免額，設定本機月預算，確認資格後送出。沒有確認時不能生成。預設本機月預算 US$1，可調整。每次送出後清空可用額，避免誤認為 Google 即時餘額。
5. 完成後素材自動加入目前專案。關閉視窗，雙擊預覽或多次拖到時間軸。歷史紀錄可沿用提示詞與規格，或重新加入已下載的檔案。

[圖片模式](docs/alpha5-0.png) · [影片模式](docs/alpha5-1.png)（畫面使用示範專案識別碼）

## 影片與費用

切換影片後選橫式或直式、4／6／8 秒。每次只生成一支，送出前需另行確認。不同來源不會自動切換。未使用 Flow 或瀏覽器登入資料。

| 項目 | Google AI Studio | Vertex AI |
|---|---|---|
| 圖片 | Gemini 3.1 Flash Image | Gemini 3.1 Flash Image，global |
| 圖片輸出估算 | 1K / 2K / 4K 約 US$0.067 / 0.101 / 0.151 | 採相同估算，4K 向上取值 |
| 影片 | Gemini Omni 1.2 Flash，720p | Veo 3.1 Fast，us-central1，720p 含音訊 |
| 4 秒輸出估算 | US$0.28 | US$0.40 |

依 [AI Studio 定價](https://ai.google.dev/gemini-api/docs/pricing) 與 [Vertex 定價](https://cloud.google.com/vertex-ai/generative-ai/pricing) 作本機估算。輸入、思考、額外輸出、費率變動和其他程式的使用量可能造成差異。Google 決定最終抵扣。此工具不能設定「抵免用盡即由雲端停用」，無法保證零自費，未確認資格時請勿送出。

本機以日曆月合併兩個來源的預估額，送出前先預留。自 Alpha 6 起，AI Studio 明確回覆 HTTP 402 時會釋放預留額。其餘失敗或逾時保留預估額，以免重複扣款，不會自動重送。Vertex 影片取得任務 ID 後若查詢中斷，可選該筆按「續查 Vertex 影片」，不另建立任務。其他待核帳項目請先查看 Google 帳單。

## 本機資料與設定

- Windows 使用已登入的 Google Cloud CLI。專案、計費帳戶與媒體保存在 %LOCALAPPDATA%\DreamerStudio\GenAI。歷史資料庫 usage.sqlite 包含提示詞、設定、模型、估價、檔案位置與 API 回傳的用量。不要分享含私人提示詞的資料庫。
- projects.json 使用以下格式。此電腦已設定。更換電腦時填入實際識別碼。不要放 API 金鑰。

```json
{
  "account": "billingAccounts/XXXXXX-XXXXXX-XXXXXX",
  "studio": "studio-project-id",
  "vertex": "vertex-project-id"
}
```

- 每次送出前都重新核對專案綁定的帳戶。AI Studio 從該專案讀取唯一名為 Gemini API Key 且指定 generativelanguage.googleapis.com 的金鑰，Vertex 使用 gcloud OAuth。金鑰及權杖僅在記憶體中使用，不寫進專案。請勿將密碼等敏感資料放入提示詞。
- 生成時將提示詞及輸出設定送至所選 Google 服務。既有素材、音訊和歌詞不會自動上傳。

## Alpha 5 驗收

- 160 項測試全部通過，未跳過，耗時 190.450 秒。GPU 沿用隔離測試套件。第一次回歸時卡片預覽超過 80 ms 門檻，加入按像素區分的背景快取後通過原門檻，並驗證畫面修改不會污染下一幀。
- 本機以真實登入唯讀核對兩個計費專案及四組模型，皆可取得模型資訊。未發出付費生成請求，也未使用 Flow。即時餘額、付費層狀態、實際抵扣與雲端生成結果仍未驗證。
- 模擬 API 回傳 PNG 和真實編碼的測試 MP4，檢查雙來源請求、影片二次確認、預算攔截、斷線續查、歷史紀錄、素材入庫及同圖放入三個時間點。測試期間仍有 MoviePy 資源釋放與 Pillow 棄用警告。

## 後續雲端實測

Vertex AI 與 AI Studio 各生成一張 1376 × 768 PNG，圖像輸出各為 1120 tokens。AI Studio 初次回覆 HTTP 402，預付餘額入帳後再試成功。雲端實際抵免仍需核對費用報表。詳見 [Alpha 6](ALPHA6.md)。
