# Dreamer Studio Pro 4.0 Beta 2 驗收紀錄

## 12 月 17 日安全更新

金鑰防護及歌詞任務互斥更新後，完整測試共 169 項通過，封裝版六項啟動自檢通過。已分別驗證從兩個按鈕啟動時另一項任務被停用。桌面版移除合併開關，批次腳本只傳入對齊參數。保留底層函式的相容介面。

本機 Git 歷史、暫存區與工作檔掃描未命中已知金鑰格式。另檢查兩版封裝的應用程式模組與文字檔、部分本機設定、日誌和搬家包 JSON。掃描範圍與限制見 [SECURITY.md](SECURITY.md)。

## 測試範圍

在 Windows 本機使用兩首完整歌曲，先以 Demucs 分離人聲，再分別執行已知歌詞逐字對齊和無提示聽寫。真人素材採用 [Fred Waring 合唱錄音及授權說明](https://commons.wikimedia.org/wiki/File:Star-spangled_banner.ogg)。中文歌曲由使用者確認為 AI 演唱。測試沒有呼叫付費生成服務。

| 素材 | 秒數 | 分鏡 | 歌詞行數 | 字詞時間標記 | 輸出影格 |
|---|---:|---:|---:|---:|---:|
| 真人英文合唱 | 85.11 | 43 | 8 | 80 | 2,043 |
| 中文 AI 演唱 | 199.20 | 100 | 36 | 364 | 4,781 |

每首以六段 2 秒短片反覆編排，混用往返、循環、定格及不同速度。兩個批次工作均完成。兩支 H.264／AAC 影片均為 1920 × 1080、24 fps，使用 FFmpeg 全片解碼通過。這次由 Python 批次程式呼叫正式渲染引擎，封裝版另做啟動自檢。

## 字幕品質

真人合唱未觸發對齊警告。中文歌曲移除 SRT 時間後，系統標記第 27、29、30、31 行。再與原始時間逐句比對，第 25 至 30 行實際提前約 23 至 36 秒。既有警告會漏報。保留首輪結果，另外以原始 SRT 的行時間重新輸出。校正版 36 行的開始和結束時間與原檔相符，行內字詞依時長等比例調整，仍需聽校。這項 SRT 比對與校正由驗收腳本執行。

整曲聽寫在非靜音、長度至少 30 秒、初次候選涵蓋低於 10% 時，支援的模型會關閉語音活動偵測重試一次。保留候選總時長較長的結果。局部補詞不觸發此流程。

| 無提示聽寫 | small 初版句數 | small 重試後句數 | large-v3-turbo 句數 | turbo 字元錯誤率 |
|---|---:|---:|---:|---:|
| 真人英文合唱 | 2 | 3 | 13 | 17.3% |
| 中文 AI 演唱 | 0 | 5 | 39 | 61.4% |

字元錯誤率以忽略空白、標點與大小寫後的編輯距離除以參考字元數。兩首樣本不足以推論其他歌曲。優先匯入原有字幕，無提示聽寫只供初稿。

## 資源及操作

每個渲染工作執行緒最多保留四個影片讀取器，反向跳轉時關閉退出程序的管線。批次介面顯示進度和預估時間，提供失敗重試並檢查重複輸出路徑。時間軸長檔名保留首尾。

每兩秒取樣一次，主程序 RSS 最高 362 MiB，含子程序的 RSS 加總最高 958 MiB。兩首完成後主程序分別為 214、218 MiB，控制代碼 291、293，子程序均歸零。量測不含獨立執行的語音模型，兩首測試無法證明長時運作完全無洩漏。

## 重現方式

使用新的輸出目錄。準備英文歌詞文字、中文 SRT、PNG 與 WebP 素材目錄。先備妥模型和 FFmpeg。

```powershell
python beta_voice_acceptance.py choir.wav words.txt run/human en
python beta_voice_acceptance.py song.wav song.srt run/local zh
python beta_batch_acceptance.py run choir.wav song.wav png-folder webp-folder
ffmpeg -v error -xerror -i run/batch/human.mp4 -f null -
ffmpeg -v error -xerror -i run/batch/local.mp4 -f null -
python -m unittest discover -s tests -v
```

SRT 輸入會保留 unanchored.json 供比較。align.json 使用原始行時間，若行數或文字不符會停止。初次無時間資訊的實驗可改用純文字歌詞重現。

## Windows 封裝

完整回歸測試 166 項全數通過，最後一輪用時 158.518 秒。首輪曾因先前測試初始化全域日誌而失敗，已在核心測試啟動時重新綁定隔離目錄，保留原有檢查。封面測試已改用上下文管理器關閉圖片，重測未出現資源警告。

Beta 2 獨立放在 dist/Beta-2/DreamerStudioPro。保留整個資料夾。使用 PyInstaller 完整建置後，依相同依賴清單更新 Python 模組和 EXE，核對 11,721 個封裝模組名稱一致。執行 DreamerStudioPro.exe --self-test，模組、Remotion、字型、FFmpeg、工作區及預設圖片模式均通過。尚未在另一台乾淨 Windows 主機驗證或簽章。

依賴檢查通過，已補入 TBB。建置仍有 pycparser 表格、scipy.special._cdflib 與動態 DLL 名稱警告，啟動自檢未觸發相關錯誤。

校正版影片完整解碼通過，共 4,781 影格，音軌 199.20 秒。

2026/12/17 重新核對 Google Cloud 帳單。兩專案使用同一個 TWD 計費帳戶。12/1 至 12/16 的服務報表顯示 Gemini API 與 Vertex AI 的費用均有等額優惠，合計淨額為零。每月抵免額減少數與優惠總額一致，AI Studio 預付餘額未變。報表按服務彙總，沒有逐次請求識別碼。Flow 未列入驗收或付款來源。
