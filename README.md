# Dreamer Studio Pro (v2.10.3)

AI 歌詞對齊、自動掃漏詞、雲端創作助理與高質感 MV 雙重輸出剪輯工作室（Windows / PyQt6 / MoviePy 2 / FFmpeg / Whisper `stable-ts` / Google `google-genai` Vertex AI）。

## 主要功能

- **✨ 合一「AI 對齊＆掃漏詞」＋ 雙色即時審核列**：
  - 支援 `tiny` / `base` / `small` / `medium` / `large-v3-turbo` / `large-v3`，自動偵測 NVIDIA CUDA 12（`cublas`/`cudnn`）與 VRAM 防呆（RTX 3070 Ti 等 6GB+ 顯卡自動啟用 `CUDA float16`，缺庫或低顯存自動無縫退回 CPU）。
  - 開啟 **`掃漏詞`** 後，強制對齊完成直接共用同一個 Whisper 模型掃描空白段落漏唱人聲（歌詞框留空則自動全曲 AI 聽寫），自動轉台灣繁體並濾除間奏幻覺。
  - 編輯框與底部時間軸雙色區隔：**🔴 紅字**（原本歌詞未對上）vs **🟦 青綠字**（AI 自動補入候選句），支援浮動審核列一鍵 `⬇ 下個試聽`、`✔ 保留`、`🗑 刪除`、`✔ 全留`、`🗑 全刪`，時間軸右鍵亦可針對任意空檔單點補辨識。
  - 內建 LRCLIB 線上抓詞、Suno 結構標籤清理與 `pythonw.exe` 無主控台穩定防呆。
- **☁️ Gemini / Vertex AI 雲端創作助理（選用）**：
  - 預設走 **Vertex AI (`vertexai=True` + `gcloud ADC`)** 直接吃 GCP 抵免額（自動偵測 `gcloud` 預設專案），亦可切換 AI Studio API Key 模式；未設定不影響任何本機離線功能。
  - 四大功能分頁：**一鍵雙語翻譯（保留時間軸）＆ 聽歌智慧校詞**、**多模態雲端聽歌補詞**、**Nano Banana 2.1 2K MV 背景／1:1 黑膠封面生成**（自動配對主題配色）、**YouTube / Shorts 爆款標題／簡介／Hashtags／置頂留言**。
- **📱 16:9 主片 ＋ 9:16 短影音雙重輸出**：
  - 畫布全元件即時拖曳，拖曳時自動顯示三分線與中央十字置中磁吸雷射線（水平青線／垂直粉線）。
  - **9:16 YouTube Shorts 手機版雙點「按讚＋訂閱」動態引導**：對應手機介面原生按讚／訂閱按鈕位置，支援 3 款風格（預設 YouTube 經典紅白）、3 種出現時機（預設結尾 7 秒）、畫布獨立拖曳與「僅預覽顯示」的半透明手機按鈕參考框。
  - 9:16 獨立字級、獨立字幕底框、**獨立直式聲浪樣式**（支援「跟隨主片」或個別指定）、自動鎖定第一段副歌前 1 秒並對齊重拍（30～45 秒）。
- **🎬 電影級視覺與動態引擎**：
  - 多鏡位「圖片＋短片混剪」分鏡故事板（自動踩副歌／重拍或手動切點、無縫跨轉場播放）。
  - 7 套差異化風格主題預設 ＋ **`🔒 保留比例、聲浪與排版位置`** 開關（預設開啟，換主題只換配色與特效，不洗掉已調排版）＋ 依背景圖自動取色配對主題配色。
  - Apple Music 風格多行平滑滾動歌詞、卡拉 OK 逐字掃光、副歌高潮動態強化（支援句首 `[!]` / `★` 標記）。
  - 2.35:1 電影寬銀幕黑邊、開場 4 秒歌名標題卡、自動產出 1280×720 YouTube 封面縮圖與 `.srt` 字幕檔。
- **🎞️ 電影級片尾收束特效（主片 & 9:16 共用）**：
  - **CRT 電視關機 (`0.45s`)** 與 **中心漩渦坍縮 (`0.60s`)**，內建無爆音立體聲收束音效（亦支援自訂音效檔）＋ 透明磚牆限制器防削波 ＋ 16:9 選用 `2.5s` YouTube 片尾資訊卡純黑緩衝。
- **🛡️ 輸出前自動健檢 ＋ 10 秒副歌試看**：匯出前自動檢查紅字歌詞、時間超時／重疊、遺失素材、亮背景對比度與 9:16 Shorts 介面遮擋區，每項皆附「跳到那裡」按鈕與預估耗時／檔案大小。

---

## 新電腦 3 步驟安裝指南（Windows）

> 事前需求：安裝 **Python 3.10 或 3.11**（安裝時請勾選 `Add python.exe to PATH`）與 **Git**。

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

## 啟用 Vertex AI 雲端助理（選用，吃 GCP 抵免額）

若要在「✨ Gemini AI」直接使用 Google Cloud 抵免額（免 AI Studio 預付池）：

```powershell
winget install --id Google.CloudSDK --exact
gcloud auth application-default login
gcloud config set project <你的GCP專案ID>
gcloud auth application-default set-quota-project <你的GCP專案ID>
```

---

## 日常同步最新版（多台電腦切換用）

- **在另一台電腦更新程式**：直接雙擊 `更新_DreamerStudio.bat`，會自動 `git pull` 拉取最新版（若 `requirements.txt` 有更新也會提示同步套件）。
- **在這台電腦把新改動推上 GitHub**：
  ```powershell
  git add -A
  git commit -m "你的更新說明"
  git push
  ```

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

## 執行單元測試

使用專案 `.venv` 執行（測試透過 `DREAMER_CONFIG_DIR` 自動隔離，不會覆蓋你的真實設定與工作階段檔）：

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 版本摘要 (`v2.10.3`)

- **v2.10.3**：修復 `pythonw.exe` 無主控台下 `tqdm` 進度條 `NoneType.write` 異常（涵蓋 `stable-ts` 與 HuggingFace 模型下載）。
- **v2.10.0 – v2.10.2**：主題切換預設保留比例／聲浪／排版開關、9:16 獨立聲浪樣式選單、16:9 與 9:16 字幕字級與底框維持獨立可調、補齊 `SubtitleLayerCache.clear()`、強化 Windows CUDA 12 `PATH` 自動註冊。
- **v2.9.0 – v2.9.2**：Gemini 助理預設升級為 Vertex AI (`vertexai=True` + `gcloud ADC`)，自動偵測預設專案、音訊 inline base64 自動轉檔、Nano Banana 2.1 2K 生圖透過 `models.generate_content` 實測通過。
- **v2.8.0**：合一「AI 對齊＆掃漏詞」共用模型引擎 ＋ 方式 B 編輯框與時間軸青綠字審核列。
- **v2.6.0 – v2.7.2**：9:16 YT Shorts 雙點按讚／訂閱引導、中央十字磁吸格線、Gemini 雲端助理整合與自動備援、非最大化視窗零按鈕擠壓排版、測試設定隔離。
