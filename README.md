# Dreamer Studio Pro 4.0 RC 6

[操作手冊](MANUAL.md) 包含首次啟動、舊版專案升級、分鏡循環、字幕對齊、生成預算和工作區復原。

![編輯畫面](docs/manual/main.png)

### 使用個人 Gemini API 金鑰

1. 在[Google AI Studio](https://aistudio.google.com/api-keys) 建立自己的金鑰，確認所屬專案已開通所選模型及所需計費。
2. 在「素材」按「AI 生成」，選「個人 Gemini API 金鑰」，貼入遮罩欄位。此模式免裝 Google Cloud CLI，無需 projects.json。預設僅供本次視窗使用。「加密儲存」可讓此 Windows 帳戶下次沿用。「忘記金鑰」僅移除本機副本。
3. 按「測試連線」查詢模型權限。此步驟不生圖，也無法確認抵免資格。選圖片、尺寸與比例，輸入提示詞，設定月預算及本次上限，兩者須留足畫面顯示的緩衝金額。
4. 勾選費用確認後生成，成功後圖片會加入素材庫。上限是本機送出前的估算檢查，實際費用由金鑰所屬專案結算。失敗時不切換帳戶，也不使用 Flow。

[RC 6 變更與驗收](RC6.md) 列出本版變更、實測結果和尚未驗收的項目。

[RC 5 時間軸操作與驗收](RC5.md) 說明主片範圍、播放位置、單側修剪和滾動修剪。

[RC 4 發布前檢查](RC4.md) 列出本機驗收結果及尚未通過的發布條件。

[RC 3 整合驗收與已知限制](RC3.md) 記錄預覽、成品時間同步與 Windows 可攜版測試。此版本供本機驗收，尚未正式發布。

[Beta 3 操作與驗收紀錄](BETA3.md) 涵蓋拖曳落點預覽、批次調整、字幕時間保留、生成預算與工作區復原。

[開源版金鑰防護與提交檢查](SECURITY.md)

[Beta 2 實戰驗收紀錄](BETA2.md) 包含雙曲批次輸出、逐字對齊、離線聽寫、記憶體量測與 Windows 封裝檢查。

[Beta 1 驗收與打包檢查](BETA.md) 包含橫直雙輸出、素材庫搜尋與更新效能、封裝啟動自檢及已知限制。

[Alpha 6 工具視窗與素材重用](ALPHA6.md) 分鏡與封面都能選用專案素材，付款被拒時會釋放本機預算。

[Alpha 5 生成素材與計費說明](ALPHA5.md) 從素材庫開啟 Gen AI，自訂提示詞生成圖片或影片。

[Alpha 4 使用與驗收紀錄](ALPHA4.md) 包含片段循環、倒放、獨立運鏡、群組重複與智慧分鏡。點選影像片段可設定循環，從時間軸工具列開啟「循環填滿或重複」或「依節拍自動編排」。

使用原本的 `啟動_DreamerStudio.bat` 開啟工作室。全新專案會先引導放音樂、放畫面、加歌詞。之後從素材庫拖曳至影像軌，同一素材可以重複使用。點選片段可調整時間與影片裁切。Ctrl 拖曳會複製並覆寫目的區間，Ctrl+Z 可復原。

詳見 [Alpha 3 操作與驗收紀錄](ALPHA3.md)。若要保留相容 V3.5 的舊檔，請將編輯後的專案另存新檔。

## V3.5.0 既有功能

核心功能可純本機免費離線執行（LRCLIB 抓詞與 GitHub 檢查更新需連網）：AI 歌詞對齊、自動掃漏詞與 OpenGL 3.3 全 GPU 統一預覽／FFmpeg 直寫渲染 MV 雙重輸出剪輯工作室（Windows / PyQt6 / ModernGL / FFmpeg / Whisper `stable-ts`）。

## 主要功能

- **✨ 自動對時、AI 補漏詞與雙色審核列**
  - 支援 `tiny` / `base` / `small` / `medium` / `large-v3-turbo` / `large-v3`，自動偵測 NVIDIA CUDA 12（`cublas`/`cudnn`）與 VRAM 防呆（RTX 3070 Ti 等 6GB+ 顯卡自動啟用 `CUDA float16`，缺庫或低顯存自動無縫退回 CPU）。
  - 先按「自動對時」處理既有歌詞。完成後有需要才按「AI 補漏詞」掃描空白段落。歌詞框留空時，補漏詞會執行全曲聽寫。兩個任務互斥。
  - 編輯框與底部時間軸雙色區隔：**🔴 紅字**（原本歌詞未對上）vs **🟦 青綠字**（AI 自動補入候選句），支援浮動審核列一鍵 `⬇ 下個試聽`、`✔ 保留`、`🗑 刪除`、`✔ 全留`、`🗑 全刪`，時間軸右鍵亦可針對任意空檔單點補辨識。
  - 內建 LRCLIB 免費抓詞、**本機免費防跑版雙語翻譯（直連 Ollama / LM Studio，滑動視窗＋ID 嚴格校驗＋對半拆批重試，零時間軸錯位）**、Suno 結構標籤清理與 `pythonw.exe` 無主控台穩定防呆。
- **📱 16:9 主片 ＋ 9:16 短影音雙重輸出**：
  - 畫布全元件即時拖曳，拖曳時自動顯示三分線與中央十字置中磁吸雷射線（水平青線／垂直粉線）。
  - **9:16 YouTube Shorts 手機版雙點「按讚＋訂閱」動態引導**：對應手機介面原生按讚／訂閱按鈕位置，支援 3 款風格（預設 YouTube 經典紅白）、3 種出現時機（預設結尾 7 秒）、畫布獨立拖曳與「僅預覽顯示」的半透明手機按鈕參考框。
  - 9:16 獨立字級、獨立字幕底框、**獨立直式聲浪樣式**（支援「跟隨主片」或個別指定）、自動鎖定第一段副歌前 1 秒並對齊重拍（30～45 秒）。
- **🎬 電影級視覺與全 GPU Shader 動態引擎（v3.1）**：
  - **ModernGL OpenGL 3.3 單 Pass GPU 合成**：背景運鏡、雙紋理分鏡卡點轉場（淡入淡出／閃白／縮放／推鏡）、4 款節拍粒子（飄雪／火星／花瓣／電影光斑）與 5 款 O(1) SDF 雙色霓虹聲浪於 GPU 原生繪製；無獨顯環境自動退回 Pillow CPU 管線。
  - 多鏡位「圖片＋短片混剪」分鏡故事板（自動踩副歌／重拍或手動切點、無縫跨轉場播放）。
  - 13 套差異化風格主題預設（含直書詩箋、滿版大字、打字機版面） ＋ **`🔒 保留比例、聲浪與排版位置`** 開關（預設開啟，換主題只換配色與特效，不洗掉已調排版）＋ 依背景圖自動取色配對主題配色。
  - Apple Music 風格多行平滑滾動歌詞、卡拉 OK 逐字掃光、**逐字時間軸微調編輯器**、彈性跳字字幕、副歌高潮動態強化（支援句首 `[!]` / `★` 標記）。
  - 2.35:1 電影寬銀幕黑邊、開場 4 秒歌名標題卡、**可拖曳頻道浮水印圖層（16:9 / 9:16 獨立位置）**、自動產出 1280×720 YouTube 封面縮圖與 `.srt` 字幕檔。
- **🔊 DAW 音訊雙軌混音、音量曲線與母帶級輸出**：
  - **Demucs 人聲／伴奏雙軌分離混音 ＋ 環境音與背景影片原音**：一鍵分離並快取人聲與背景伴奏軌，獨立調整人聲／伴奏增益（`-24 ~ +12 dB`）與靜音；內建背景環境音（細雨／黑膠／粉紅噪／白噪音／自訂音檔）與 **`背景片原音` 開關及音量滑桿**（匯入 MP4 作為背景圖影時可選擇保留原音並自動無縫循環混入，預設靜音）；另支援一鍵匯出 **純伴奏 KTV 版** MV。
  - **時間軸可拖曳音量關鍵影格折線**：在底部波形軌點一下新增節點、上下拖曳調整段落音量（支援 `整體 / 人聲 / 伴奏` 三軌獨立曲線、`±0.6 dB` 自動磁吸回 `0 dB`、雙擊／右鍵刪除節點），即時預覽混音試聽，正式匯出以 **48 kHz 立體聲＋柔順防爆音軟限幅** 渲染。
  - **EBU R128 `-14 LUFS` Two-Pass 線性響度標準化（48 kHz 輸出）**（符合 YouTube / Spotify 串流規範，含透明磚牆限制器防削波）。
  - **多專案管理庫（`.dsp.json`）與可攜式 ZIP 專案打包**、**批次渲染佇列**（支援 16:9＋9:16 連續輸出與檔名衝突保護）、**全域 `Ctrl+Z` / `Ctrl+Y` 復原與重做**、GitHub 自動檢查更新與 PyInstaller 獨立打包腳本（`打包單檔EXE.bat`）。
- **🎞️ 電影級片尾收束特效（主片 & 9:16 共用）**：
  - **CRT 電視關機 (`0.45s`)** 與 **中心漩渦坍縮 (`0.60s`)**，內建無爆音立體聲收束音效（亦支援自訂音效檔）＋ 透明磚牆限制器防削波 ＋ 16:9 選用 `2.5s` YouTube 片尾資訊卡純黑緩衝。
- **🛡️ 輸出前自動健檢**：匯出前自動檢查紅字歌詞、時間超時／重疊、遺失素材、亮背景對比度與 9:16 Shorts 介面遮擋區，每項皆附「跳到那裡」按鈕與預估耗時／檔案大小。

---

## 新電腦 3 步驟安裝指南（Windows）

> 事前需求：安裝 **Python 3.11**（3.10 裝不了目前固定的 numpy 版本）（安裝時請勾選 `Add python.exe to PATH`）與 **Git**。

1. **下載專案**
   ```powershell
   git clone https://github.com/starliveaa15936-cyber/dreamer-studio-pro.git
   cd dreamer-studio-pro
   ```
2. **一鍵安裝套件（只需執行一次）**
   - 滑鼠雙擊 `安裝進階套件.bat`，按 `Enter` 建立獨立虛擬環境 `.venv` 並自動安裝所有套件。
3. **啟動工作室**
   - 滑鼠雙擊 `啟動_DreamerStudio.bat`（使用 `pythonw.exe` 啟動，無黑色命令列視窗）。

---

## 更新到最新版

直接雙擊 `更新_DreamerStudio.bat`，會自動 `git pull` 拉取最新版（若 `requirements.txt` 有更新也會提示同步套件）。

GitHub 專案不公開時，第一次執行會要求登入 GitHub，請用有權限的帳號。程式 ☰ 選單的「檢查版本更新」也使用這份 git 登入。

---

## 高階 NVIDIA 顯卡（6GB+ VRAM）開啟 GPU 加速對齊（選用）

若電腦配備 RTX 3060 / 3070 Ti / 4060 以上顯卡，可在 `.venv` 內補裝 CUDA 12 執行庫，AI 對齊即可自動啟用 `CUDA float16`（並可使用 `large-v3-turbo` 極速高精度對齊）：

```powershell
.venv\Scripts\python.exe -m pip install -U nvidia-cublas-cu12 nvidia-cudnn-cu12
```

---

## 常用快捷鍵

| 快捷鍵 | 功能 |
| :--- | :--- |
| `Space` | 播放 / 暫停即時音畫對軸預覽 |
| `←` / `→` | 時間軸快退 / 快進 2 秒 |
| `F2` | 將歌詞游標行設為目前時間並跳下一行 |
| `Ctrl + I` | 於目前時間點插入新歌詞或移動既有歌詞 |
| 雙擊歌詞 / 點時間軸色塊 | 提前 0.3 秒進點並立即試聽對軸 |

---

## 無頭自動化 CLI（免開視窗、批次無人值守產線、品管分流與合輯組裝）

可直接透過 `cli.py`（或雙擊 `自動批次出片_DreamerStudio.bat`）在背景執行單曲渲染、本機免費翻譯、資料夾級批次出片與長片合輯組裝。全程 100% 本機執行、**絕不自動上傳 YouTube**，僅於本機產出待人工審核的 `_youtube_kit.txt` 標題／時間軸章節／資訊欄文案與縮圖供手動核對上架（支援 `--json` 輸出供外部腳本串接）：

```powershell
# 1. 單曲無頭渲染（套用 GUI 頻道模板 + 背景自動取色 + 16:9 主片 + 9:16 副歌短片 + SRT + 縮圖 + 待審上架文案包）
.venv\Scripts\python.exe cli.py render --audio song.mp3 --bg cover.jpg --lyrics song.lrc --preset my_preset.json --auto-theme --out out.mp4 --short --srt --thumb --yt-kit

# 2. 本機免費防跑版雙語翻譯（直連 Ollama / LM Studio）
.venv\Scripts\python.exe cli.py translate --input song.lrc --output song_bi.lrc --model qwen2.5:7b

# 3. 資料夾級無人值守滿血產線（支援斷點續跑帳本、無詞全曲聽寫、有紅字自動轉存 needs_review/*.dsp.json、完成後自動組裝長合輯）
.venv\Scripts\python.exe cli.py batch --input-dir D:\Songs --output-dir D:\MV_Out --align --auto-theme --short --srt --thumb --yt-kit --register-review --auto-compile --compile-title "精選歌單合輯"

# 批次對齊預設與工作室相同：中文、large-v3、人聲分離。其他語言加 --language en / ja / ko / auto，不分離人聲加 --no-vocal-sep
# 同名不同格式的歌（歌.mp3、歌.wav）會分開輸出，第二首檔名為「歌 (wav)_MV.mp4」
# 「歌名_圖片」資料夾（或每首歌自己一個資料夾）裡以歌詞命名的圖片和影片，會自動排到對應的句子
# 圖片檔名全都對不上歌詞時（1.png、2.png…），會照歌曲段落輪流放
# 加 --watch 會一直監控資料夾，放進新歌就自動出片（Ctrl+C 結束）。結果寫在輸出資料夾的「批次總結.txt」
# 有 1 句紅字（歌詞沒對上），或有 1 句聽不出從哪裡開始唱，就會轉到 needs_review
# 沒有歌詞檔的歌由 AI 聽寫，寫出來的歌詞要先看過，所以也會轉過去（加 --allow-ai-lyrics 就直接出片）。沒聽到人聲就當成純音樂出片
# 每一句都有時間的 .lrc 和 .srt 會照檔案的時間。想讓 AI 重新對時，把歌詞存成 .txt
# 待審的歌在工作室 ☰ 的「待審中心」逐句修好、存好後，重跑同一行指令就會直接用那份專案出片（不採用就加 --ignore-reviews）
# 做好的歌會跳過；影片損壞、素材或設定換過會重做，只少縮圖就只補縮圖
# 要放行幾句就加 --max-unmatched 2 或 --max-onset-doubts 2（後者需要人聲分離才會檢查）

# 4. 獨立將資料夾內多支單曲主片組裝為長片歌單合輯（自動排除 *_shorts.mp4，產出合輯 MP4 + 合併總 SRT + 精準章節時間軸文案包）
.venv\Scripts\python.exe cli.py compile --input-dir D:\MV_Out --out D:\MV_Out\深夜作業用歌單.mp4 --title "深夜作業用歌單" --thumb --yt-kit
```

---

## 執行單元測試

使用專案 `.venv` 執行（測試透過 `DREAMER_CONFIG_DIR` 自動隔離，不會覆蓋你的真實設定與工作階段檔）：

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 版本摘要 (`v3.5.0`)

- **v3.5.0**：
  - **🎚️ DAW 人聲／伴奏雙軌混音與時間軸音量曲線**：本機 Demucs 一次分離並快取人聲與伴奏，支援獨立增益（`-24 ~ +12 dB`）／靜音、底部波形軌可拖曳音量關鍵影格折線（Master / Vocals / Instrumental 三軌獨立、即時混音試聽、48kHz 立體聲防爆音軟限幅匯出）與 `.dsp.json` 自動存讀。
  - **🎬 MV 輕量剪輯套件與多平台短影音**：時間軸重拍刻度與分鏡切點標記、片頭／片尾影片串接、單曲多段 Shorts 精華批次剪輯、多平台安全區參考框（YouTube Shorts / TikTok / IG Reels）、一鍵匯出 Spotify Canvas（8 秒 9:16 無聲無縫循環）與 Demucs 純伴奏 KTV 版輸出。
  - **✨ 字幕與色彩視覺升級**：TikTok 逐字高亮、雙語副字幕獨立配色、GPU 電影調色濾鏡與重拍色彩閃爍。
  - **⚡ 極速啟動與介面精簡**：延遲載入 MoviePy / sounddevice 搭配即時啟動畫面、`9:16 短片` 面板精簡重構（進階切片選單收納、按讚／訂閱引導預設關閉）、`素材與歌詞` 分頁捲動容器與可收合 DAW 混音卡片、可攜式專案 ZIP 打包匯入／匯出。
  - **📜 正式開源**：新增 GNU GPL-3.0 `LICENSE` 與第三方商標免責聲明（單元測試 97/97 全數通過）。
- **v3.3.0 – v3.4.2**：
  - 啟動速度優化（約 2 秒開窗）、滑鼠滾輪防誤觸保護（`WheelGuard`）、HDR→SDR 自動校色與暫存清理、雙重輸出同步產出 9:16 Shorts 封面圖、封面歌名防裁切與快速關閉穩定性修正。
- **v3.2.0**：
  - **架構重構**：拆解 `studio_app.py`（瘦身 40%）為 `studio/` 四大領域模組（專案設定、渲染佇列、AI 對齊、即時預覽）。
  - **統一 GPU Shader 預覽管線**：即時預覽與正式匯出共用同一份 ModernGL OpenGL 3.3 GLSL Shader（背景／分鏡轉場／暗角／節拍粒子／SDF 聲浪），達成所見即所得。
  - **FFmpeg rawvideo 直寫渲染**：單進程與多核心分段渲染皆改由 Python 直接 pipe 餵幀至 FFmpeg 並無損封裝音軌，略過 MoviePy `VideoClip.write_videofile` 中間層與暫存檔開銷，支援逐幀即時取消。
  - **穩定性加固**：補齊 `requirements.txt`（`moderngl`/`glcontext`）與 `dreamer_studio.spec`、NVENC 平行編碼併發上限（≤ 3）、Two-Pass 線性 `-14 LUFS` 48 kHz 響度標準化、CPU/GPU 環形聲浪統一規則與 MoviePy 管線句柄安全關閉（單元測試 51/51 全過、0 資源警告）。
- **v3.1.0**：ModernGL OpenGL 3.3 單 Pass 原生 GLSL 節拍粒子（4 款）與 O(1) SDF 雙色聲浪（5 款）。
- **v3.0.0 – v3.0.2**：ModernGL GPU Shader 雙紋理分鏡轉場與影片背景合成、全域 Undo/Redo 完整掛鉤、GitHub 自動檢查更新、PyInstaller 打包腳本與 1120px 視窗防擠壓。
- **v2.13.0**：多專案管理庫（`.dsp.json`）、批次渲染佇列、卡拉 OK 逐字時間微調編輯器。
- **v2.11.0 – v2.12.0**：`-14 LUFS` 響度標準化、可拖曳頻道浮水印、全域 Undo/Redo、節拍反應粒子、分鏡卡點轉場與彈性跳字字幕。
- **v2.10.4 – v2.10.8**：DPAPI 本機機密隔離（移出 OneDrive）、Silero VAD 防 Whisper 幻覺與片尾工作人員表濾除、OneDrive 真實桌面路徑偵測、Shorts 片尾 CTA 調整為最後 4 秒。
- **v2.10.3**：修復 `pythonw.exe` 無主控台下 `tqdm` 進度條 `NoneType.write` 異常（涵蓋 `stable-ts` 與 HuggingFace 模型下載）。
- **v2.10.0 – v2.10.2**：主題切換預設保留比例／聲浪／排版開關、9:16 獨立聲浪樣式選單、16:9 與 9:16 字幕字級與底框維持獨立可調、補齊 `SubtitleLayerCache.clear()`、強化 Windows CUDA 12 `PATH` 自動註冊。
- **v2.9.0 – v2.9.2**：Gemini 助理預設升級為 Vertex AI (`vertexai=True` + `gcloud ADC`)，自動偵測預設專案、音訊 inline base64 自動轉檔、Nano Banana 2.1 2K 生圖透過 `models.generate_content` 實測通過。
- **v2.8.0**：合一「AI 對齊＆掃漏詞」共用模型引擎 ＋ 方式 B 編輯框與時間軸青綠字審核列。
- **v2.6.0 – v2.7.2**：9:16 YT Shorts 雙點按讚／訂閱引導、中央十字磁吸格線、Gemini 雲端助理整合與自動備援、非最大化視窗零按鈕擠壓排版、測試設定隔離。

---

## 授權條款與免責聲明

- 本專案採用 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 授權開源。你可以免費使用、修改與散佈，惟修改後對外發佈時須同樣以 GPL-3.0 公開原始碼並保留授權聲明。
- 介面與說明中提及之 YouTube Shorts、TikTok、Instagram Reels、Spotify Canvas、Apple Music 等名稱均屬其各自權利人之商標，僅用於說明輸出規格與安全區相容性，本專案與上述平台無任何官方關聯或背書關係。
- 本軟體以「現狀（AS IS）」提供，不附帶任何明示或默示擔保；使用本工具處理之音訊、影像與歌詞素材版權責任由使用者自行承擔。
