# Dreamer Studio Pro 4.0.0-beta.1

## 本機重跑

在工作區使用已安裝相依套件的 Python 3.11，執行下列命令。擷取實際視窗需 Windows 桌面，驗收腳本另需 PATH 中的 ffprobe。輸出請指定新的資料夾。

```powershell
python -X utf8 -X faulthandler -m unittest discover -s tests -v
python -X utf8 beta_acceptance.py first.png second.png beta-output/new-run
python app.py --self-test
```

## 實戰驗收

- 前兩次已生成的兩張 1K 圖片，搭配本機合成的 24 秒旋律、六句定時歌詞、兩秒推鏡影片。沒有觸發付費 API。此場景驗證有時間碼的歌詞，沒有用真人演唱測語音辨識。
- 以工作室匯入四份素材，建立六鏡，影片重用三次，測試來回循環、倒放、變速、定格、鏡像、運鏡、復原及重做。輸出 ZIP 後解壓並用還原的素材渲染，壓縮檔 CRC 正常。
- 主片為 1920×1080、24 fps、24 秒、576 幀。直式取第 6 至 14 秒，1080×1920、24 fps、8 秒、192 幀。另輸出兩種尺寸封面、六句與三句 SRT。FFprobe 音視訊長度吻合，FFmpeg 全片解碼無錯誤。兩片每幀亮度都有變化，每秒音訊均有訊號。
- 真實桌面 Qt 視窗以 1600×960、1366×768、1120×740 擷取，預覽、素材及時間軸均顯示。回歸套件另涵蓋 Remotion 輸出、GPU、專案相容、循環、排程及匯出。
- 本機驗收檔位於 beta-output/verified，排除於版本控制與應用程式封裝。

## 素材庫

搜尋支援檔名與群組，附清除鍵、符合筆數、空結果提示。群組改名或刪除後選單會同步。縮圖由繪製中的卡片請求，按路徑回填。更新分鏡時重用檔案狀態，只重寫已變動的標籤。手動完整刷新仍會重新檢查檔案。

在同一台機器以 285×560 的素材庫測量 21 次中位數。2,000 個不存在的測試路徑，重繪由 11.84 降至 1.42 ms，重套篩選由 20.02 降至 1.10 ms。原先每次編輯完整刷新 141.17 ms，現在沿編輯路徑更新 8.14 ms。這些數字沒有測量影片編碼速度。另以 2,000 張實際 PNG 測量，首屏只請求 8 張，重繪 1.23 ms、更新使用次數 8.08 ms、重套篩選 1.15 ms。

## 打包前條件

使用獨立 Python 環境，先安裝 requirements.txt、Demucs 4.1.0 及 PyInstaller 6。Remotion 需 Node.js 和 npx，在 remotion_renderer 內使用 npm ci 還原鎖定版本。打包單檔EXE.bat 沿用舊檔名，實際產物為 onedir，需保留整個 DreamerStudioPro 資料夾。安裝流程會在套件安裝失敗時停止。

打包設定會加入三套字型及 Remotion 專案，排除使用者暫存作業、快取、.npmrc 與 .env。完成後執行 --self-test，在暫存設定目錄啟動工作室，檢查 FFmpeg、字型、Node 渲染環境、AI 模組是否存在及圖片預設。結果寫入 %TEMP%/dreamer-beta-check.json。GPU 驅動、Node、雲端登入與 AI 模型權重仍依賴執行機器。自檢不執行付費請求，也不下載模型。

## Windows 試包實測

- 164 項測試全部通過，無跳過，耗時 198.840 秒，退出碼 0。Remotion 的 TypeScript 檢查與 npm ls 通過。既有 MoviePy 資源釋放、Pillow 棄用警告仍需追蹤。
- 本機沒有 .venv。此次使用 Windows Python 3.11.2、PyInstaller 6.22.3 及隔離的 ModernGL／glcontext 套件，直接依 spec 建置，沒有覆蓋既有成品。打包後目錄 dist/Beta-1/DreamerStudioPro 約 2.00 GB。掃描未發現應用設定、工作階段、AI 資料庫或 Google 登入設定檔。
- DreamerStudioPro.exe --self-test 通過，退出碼 0。另以 Python 呼叫封裝內 Remotion 專案，輸出 1080×1920 靜態海報，public 內作業暫存已清理。可執行檔 SHA-256 為 A85382808113D576F760B490717EC52D5759F80DA065A8D4082FEA45D701B4E9。
- 原始碼端已跑主片和直式輸出，EXE 已做工作室啟動自檢。尚未在第二台乾淨機器上驗證。系統 Python 的 pip check 提示 httpx2 需要 idna >= 3.18，現有 3.16。本次沒有更動共用環境。PyInstaller 仍有 pycparser、SciPy 隱藏匯入及 Numba 的 tbb12.dll 警告，不能據此推定所有選用運算後端均已驗證。試包未簽章，未對外發行。
