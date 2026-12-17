# Dreamer Studio Pro 4.0 RC 4 發布前檢查

狀態為本機驗收候選版。仍有外部條件未驗證，請勿標記 Stable 或建立公開安裝包。

## 本次結果

- 最終 ZIP 含 25,990 個檔案，SHA-256 為 005fb60757b49056978d1af9fe99d347f4e35bc1b1075162b8764eb57b7bd8bf。解壓後 14 項驗收通過。
- 以合成音樂、預先定時字幕與重複使用的素材完成 6 分鏡專案，復原、重做、搬家包重載及橫式 1920×1080 主片（24 秒、576 幀）、直式 1080×1920 短片（8 秒、192 幀）輸出與解碼通過。
- 包含 Git 歷史的金鑰規則掃描未發現符合已知模式的憑證，這項檢查不保證排除所有類型的敏感資料。

## 本機重現

1. 使用相同版本的 Python 相依套件，執行 python -X utf8 -m unittest discover -s tests -v。這次共 184 項通過，包含自訂 Hugging Face 快取目錄與模型偵測優先序。時間軸裁切個案見 [RC 3](RC3.md)。
2. 在 Windows 11 家用版以同一台電腦的 Intel Iris Xe 執行 beta_gpu_acceptance.py。16 輪合成與釋放，每輪 24 幀。另使用套件內 FFmpeg 將 24 秒 1080p 素材分別以 h264_nvenc 與 h264_qsv 編碼，兩份成品均有 576 幀、24 秒音訊並通過完整解碼。此結果僅涵蓋實測的 Intel 與 NVIDIA MX550 環境。
3. 依 [封裝說明](RC1.md) 建置。此次沿用 RC 3 的 _internal 並更新 EXE，逐檔核對執行環境雜湊，另比對 13 個核心封裝模組與工作區程式碼。執行 python release_tools/component_inventory.py 指向成品資料夾，加入 [元件說明](THIRD_PARTY.md)、licenses、手冊、安全說明、LICENSE 和兩支驗收腳本，再以 release_tools/package_rc.py 建立 ZIP、逐檔清單及 SHA-256。
4. 在空白目錄解壓並執行 Verify-RC.ps1，核對應用版本及全部 14 項結果。此測試隔離使用者目錄及 PATH，並停用模型下載。即使通過也不能代替新 Windows 主機。
5. 執行 Verify-Model.ps1。以獨立暫存目錄和子程序首次下載公開 faster-whisper-small，檢查下載前無快取、下載後有快取，並做 CPU int8 靜音推論。第二個程序採離線設定，透過 Python audit hook 攔截 socket.connect 和 socket.getaddrinfo，再次載入及推論。兩次皆通過，測試 EXE 與清單的雜湊一致。此測試只驗證 small 的載入與實際推論，不衡量歌詞辨識品質，亦未對所有其他模型重做下載。
6. 以 python -I -X utf8 check_secrets.py --history 檢查工作區、索引與 Git 歷史。不得提交私鑰、個人金鑰、帳務識別碼、模型及本機驗收素材。

## 尚未完成

- 全新 Windows 主機。需在沒有開發套件、gcloud、模型快取或既有使用者設定的環境，從零解壓成品，執行上述兩支驗收腳本，另以 GUI 新建、儲存、重開並匯出專案。
- 計費。AI Studio 和 Vertex 專案綁定與模型查詢通過。個人金鑰路徑以記憶體內的受限金鑰查詢模型，未執行付費生成、未使用 Flow。缺少可核對的抵免匯出明細，連線成功不代表可扣抵。待有可核帳資料後，核對專案、服務、SKU、幣別、用量時間、抵免類別與實際淨額。
- 授權與來源。元件清單包含 48 份 Python dist-info、244 個已安裝 npm 項目及 608 份字型與原生檔案雜湊。npm 版本與鎖定檔相符。仍須完成未保留中繼資料之相依項目、原生元件的散布條件與相應原始碼提供安排，確認 Remotion 授權適用性。
- 數位簽章。此候選版未簽章。取得正式發布者憑證後，需先對 EXE 做 Authenticode 簽署及時間戳記驗證，再重新建立 ZIP 和清單並重跑解壓驗收。切勿將憑證私鑰加入儲存庫。
