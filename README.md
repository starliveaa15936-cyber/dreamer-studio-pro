# Dreamer Studio Pro

AI 歌詞對齊與高質感 MV 自動剪輯工作室（Windows / PyQt6 / MoviePy / FFmpeg / Whisper `stable-ts`）。

## 主要功能

- **AI 強制歌詞對齊**：支援 `tiny` / `base` / `small` / `medium` / `large-v3-turbo` / `large-v3`、自動偵測 CUDA 與 VRAM 防呆（顯存不足或缺少 CUDA 執行庫時自動無縫退回 CPU）、內建 LRCLIB 線上抓詞、Suno 標籤清理與紅字未匹配句定位修正。
- **16:9 主片 ＋ 9:16 短影音雙重輸出**：支援即時畫布拖曳與磁吸對齊、獨立 9:16 排版與安全區、自動鎖定第一段副歌前 1 秒並對齊重拍（30～45 秒）。
- **電影級視覺與動態引擎**：
  - 多鏡位「圖片＋短片混剪」分鏡故事板（自動踩副歌／重拍或手動切點、無縫跨轉場播放）
  - 7 套差異化風格主題預設 ＋ 依背景圖自動取色配對主題配色
  - Apple Music 風格多行平滑滾動歌詞、卡拉 OK 逐字掃光、副歌高潮動態強化（支援句首 `[!]` / `★` 標記）
  - 2.35:1 電影寬銀幕黑邊、開場 4 秒歌名標題卡、自動產出 1280×720 YouTube 封面縮圖與 `.srt` 字幕檔
- **電影級片尾收束特效（主片 & 9:16 共用）**：
  - **CRT 電視關機 (`0.45s`)**：RGB 失鎖色差、掃描線、柔邊高壓電子束、十字星芒與中心餘暉消散
  - **中心漩渦坍縮 (`0.60s`)**：雙線性抗鋸齒流體螺旋、RGB 微色散、能量吸積光環與奇點星芒
  - 內建無爆音立體聲收束音效（亦支援自訂音效檔）＋透明磚牆限制器防削波 ＋ 16:9 選用 `2.5s` YouTube 片尾資訊卡純黑緩衝
- **輸出前自動健檢 ＋ 10 秒副歌試看**：匯出前自動檢查紅字歌詞、時間超時／重疊、遺失素材、亮背景對比度與 9:16 Shorts 介面遮擋區，每項皆附「跳到那裡」按鈕與預估耗時／檔案大小。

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

若另一台電腦配備 RTX 3060 / 4060 以上顯卡，可在 `.venv` 內補裝 CUDA 執行庫，AI 對齊即可自動啟用 `CUDA float16`（並可使用 `large-v3-turbo` 極速高精度對齊）：

```powershell
.venv\Scripts\python.exe -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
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

```powershell
python -m unittest discover -s tests -v
```
