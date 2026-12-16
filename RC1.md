# Dreamer Studio Pro 4.0 RC 1

## 範圍

本版凍結主要工作流程，集中處理 Windows 可攜版、升級相容性、長時渲染和發布檢查。保留 Beta 3 的歌詞對齊與補漏互斥、SRT 時間保護、圖片預設及生成預算限制。未執行付費生成或呼叫 Flow。

## 升級與隔離

測試先載入舊版僅含路徑的重複分鏡，檢查標題、備份、搬家包及憑證欄位過濾。版本比較涵蓋 3.x、Alpha、Beta、RC 及正式版順序。測試使用獨立目錄，不覆蓋使用者的 Beta 3 設定。

封裝改用隨附的 Node.js v26.4.0 直接呼叫本機 Remotion CLI，保留相符的 [Node.js 授權檔](third_party/node/LICENSE-v26.4.0.txt)。發行包包含程式、相依元件、手冊、授權、金鑰說明及 Verify-RC.ps1。請勿將使用過的工作目錄直接壓縮發布。

本機未提供 Windows Sandbox 或 Hyper-V。隔離測試使用含空格與中文的全新可寫目錄，清空子程序繼承的環境變數，僅恢復基本 Windows 設定。PATH 只含 Windows 及 System32，使用新的暫存、模型及設定目錄。仍使用本機已安裝的 Windows 元件、字型與驅動。尚未在全新 Windows 映像驗證。

## 實測紀錄

| 項目 | 結果 |
|---|---|
| 完整回歸 | 177 項測試全部通過，236.983 秒 |
| 原始碼版延伸自檢 | 12 項全部通過 |
| 隔離目錄中的 EXE | 12 項全部通過 |
| 最終 ZIP 解壓後 | 12 項全部通過，含實際產生 MP4 和 Remotion 圖片 |
| 封裝方式 | 沿用前版相依元件與模組清單，用目前原始碼重建程式，另加入 Node.js、授權及文件 |
| 封裝清單 | 共 25,978 個檔案，逐檔檢查 SHA-256，ZIP 內檔案與打包前一致 |
| 帳戶資訊 | 本機兩個生成專案與計費帳戶識別碼均未命中壓縮包內檔案或抽查的 Python 應用模組 |

以同一個 Python 程序連續渲染兩輪、四支完整 MV，涵蓋 286 個分鏡。取樣期間為 1,273 秒，共 21 分 13 秒。四支 1080p H.264／AAC 均通過 FFmpeg 全片解碼。兩輪各有 2,043 及 4,781 影格。主程序 RSS 最高 362 MiB，包含子程序最高 936 MiB。各工作完成時主程序 RSS 依序為 214、218、217、218 MiB，控制代碼為 291、293、291、293，子程序均歸零。此結果僅涵蓋這輪測試時間與素材，無法排除其他情況下的資源洩漏。

發行候選檔 DreamerStudioPro-4.0.0-rc.1-win64.zip 共 863,486,740 位元組。SHA-256 為 `1703184516cdf1efd9e322deba8174ebbf6007d29c9a5b081fabc005ab5b6173`。雜湊可用於比對完整性，未提供簽章。

文字檔與 Python 應用模組檢查使用已知憑證規則。兩個相依套件 WAV 檔必須與本機安裝來源的檔名及雜湊一致。已從候選包排除 dotenv 兩份含金鑰格式示例的 README。未對所有二進位內容、圖像或未取得的遠端歷史進行全面鑑識。

## 重現驗收

1. 在開發環境執行 `python -m unittest discover -s tests -v` 及 `python -I check_secrets.py --history`。
2. 用與 [Beta 2](BETA2.md) 相同的兩首完整素材和已校正的行時間進行批次測試。在 beta_batch_acceptance.py 原有五個位置參數後追加 `2`，讓同一程序連做兩輪。用 FFmpeg 的 `-xerror` 對每支成片做完整解碼。
3. 在本機準備已安裝相依套件的 remotion_renderer，確保 Node.js 版本與 third_party/node 授權檔相符。依 dreamer_studio.spec 建置可攜版。
4. 用以下指令檢查尚未啟動的發行資料夾並建立 ZIP。輸出路徑應在待檢查資料夾之外。若檔案清單已存在會核對內容，既有 ZIP 不會被覆寫。

    ~~~powershell
    python release_tools/package_rc.py dist/RC-1/DreamerStudioPro dist/RC-1/files.json --zip dist/RC-1/candidate.zip
    ~~~

5. 將 ZIP 解壓到新目錄，在程式旁執行 `./Verify-RC.ps1`。請保留腳本列出的報告。十二項檢查涵蓋模組存在、Remotion、字型、FFmpeg、工作區、預設圖片模式、舊版載入、歌詞任務互斥、復原備份、搬家包、MP4 產生與解碼、Remotion 靜態圖。

## 發布界線

本次未簽章或上傳。正式版前仍要在全新 Windows 環境重跑上述檢查，另行驗證模型首次下載、不同顯示卡及驅動。外部分發前需核對實際隨附的第三方元件、字型和引擎的授權與來源提供要求。請勿將本機候選版視為已完成公開發布的版本。
