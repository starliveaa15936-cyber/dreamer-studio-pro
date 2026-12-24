# Dreamer Studio 介面改版交接

整理日期：2026-12-24。起點：主線 `master`，提交 `1b7f1a5`（4.0 RC 6，已合併並推送）。

**目前進度：五個階段的程式都已完成並合併到 `master`。剩下真人試用，見第 8 節。**

- 可操作的示意稿：<https://claude.ai/artifact/PExhhynTxyNfuLwmuhVsMx>（私人連結，需用同一個 Claude 帳號開啟）
- 打不開連結時看 `docs/ui-redesign/`：改版前後截圖，以及示意稿原始碼（供 Claude 對照尺寸、文字和互動，不能直接用瀏覽器開）
- 目標：達到主流剪輯軟體約八成的易用程度。驗收標準見第 8 節。

## 1. 在家裡的電腦接著做

第一次下載：

```powershell
git clone https://github.com/starliveaa15936-cyber/dreamer-studio-pro.git
```

```powershell
cd dreamer-studio-pro
```

已經有這個專案，就在專案資料夾內依序執行：

```powershell
git fetch origin
```

```powershell
git switch master
```

```powershell
git pull
```

改版在新分支上做，主線隨時保持可用：

```powershell
git switch -c ui-redesign
```

接著執行 `安裝進階套件.bat`，再用 `啟動_DreamerStudio.bat` 開啟。若要使用 Remotion 版型，需另外在 `remotion_renderer` 資料夾執行 `npm ci`。

歌曲、圖片、專案檔和個人設定不在 GitHub。需要時先在原本那台電腦用「專案 ▾ → 打包專案與素材搬家」匯出，回家再匯入。

請 Claude 接手時，可以直接貼這段：

> 請先讀 `UI改版交接.md` 和 `docs/ui-redesign/` 裡的截圖，從階段 1 開始做。遵守第 7 節的注意事項，功能不可減少。每個階段完成後跑完整測試、附上改版前後截圖，再問我要不要進下一階段。

## 2. 現在的問題

以 1600×900 實際開啟程式量測。數字含捲動後才看得到的項目，不含捲軸。

| 問題 | 目前狀況 |
|---|---|
| 一打開就太多 | 73 個控制項，其中 63 個按鈕 |
| 「視覺」頁過長 | 約 100 個控制項，內容約是可見高度的 3.5 倍 |
| 位置沒有規律 | 左側 8 個按鈕，只有「素材」開左邊，其餘 7 個換右邊的內容 |
| 功能重複 | 「匯出」在左側和右上角各一個 |
| 沒選片段也顯示屬性 | 「片段」頁直接列出一整排數字欄 |
| 時間軸上方太擠 | 兩排工具列，幾乎全是文字按鈕 |
| 看不到效果 | 9 個風格都是文字按鈕，沒有縮圖 |
| 視覺不統一 | 介面程式寫死 246 種顏色（含部分影片用色）、11 種字級，另有 162 處各自設定樣式；圖示與表情符號混用 |

## 3. 新版配置

```
┌──────────────────────────────────────────────────────────┐
│ ☰ 專案名稱  已儲存     [橫式主片|直式短片]      ↶ ↷  [匯出] │
├───────────────┬──────────────────────────┬───────────────┤
│ 素材 歌詞      │                          │ 選到的東西     │
│ 風格 元素      │          預覽畫面         │ 常用 2～4 項   │
│               │                          │               │
│ （分頁內容）    │      上一句  ▶  下一句     │ ▸ 進階設定     │
├───────────────┴──────────────────────────┴───────────────┤
│ 分割 刪除 複製 [依節拍自動編排]                吸附  縮放 ━━ │
│ 歌詞 │ 畫面 │ 音樂（有內容時才多出覆蓋、音效軌）              │
└──────────────────────────────────────────────────────────┘
```

四條規則，遇到沒寫到的情況就照這個判斷：

1. **左邊是「要加什麼」**，右邊是「調整選到的東西」。
2. **沒選到的東西不顯示它的設定。** 什麼都沒選時，右側顯示整支影片的設定。
3. **外面只放常用的 2～4 項**，其餘收進「進階設定」。
4. **一個功能只有一個主要入口**，右鍵選單和快捷鍵可以重複。

## 4. 每個現有功能搬到哪裡

括號內是程式裡的名稱。搬的是原本的元件，不要重做一個新的，原因見第 7 節。

### 上方列與主選單

| 現在 | 新位置 |
|---|---|
| 復原、重做（`btn_undo`、`btn_redo`） | 上方列，改用圖示 |
| 主片預覽／9:16 短片（`btn_mon_main`、`btn_mon_short`） | 上方中央切換 |
| 第幾支短片（`cb_mon_short_slot`） | 切到直式且超過一支時，顯示在切換鈕旁 |
| 製作步驟（`step_button`） | 改成空白專案的引導；遺失素材時才跳出提醒 |
| 匯出 | 只留右上角一個，開啟匯出視窗 |
| 批次佇列、合輯、專案庫、打包與匯入搬家包、YouTube 文案、復原備份、重新連結素材、全新工作區、儲存與載入風格、檢查更新 | ☰ 主選單，分成「專案」「製作」「說明」三組 |
| 單獨輸出無聲前奏、單獨匯出封面 | 匯出視窗 |
| DS 標誌、版本號 | ☰ 主選單的「關於」 |

### 左側四個分頁

| 分頁 | 內容 |
|---|---|
| 素材 | 匯入、資料夾、搜尋（`media_bin.search`）、分類（`media_bin.categories`）、生成圖片（`media_bin.gen_button`）、循環群組（`media_bin.saved`）。匯入與資料夾合成一個按鈕加下拉 |
| 歌詞 | 歌詞編輯框（`txt_lyrics`）、抓歌詞、匯入。主要按鈕是「自動對時」（`btn_ai_align`）。插入歌詞、打點 F2（`lyric_tools`）固定在分頁底部。補漏詞（`btn_missing_lyrics`）、翻譯、時間軸選單、匯出字幕、保留字幕時間（`keep_srt`）放在「⋯」。對齊設定（`align_advanced`、`cb_align_model`、`cb_align_lang`、`sw_voice_filter`、`sw_vocal_sep`）收進進階。紅字與候選句的審核列只在有待審內容時出現 |
| 風格 | 9 個風格縮圖。「保留比例與排版」（`sw_preset_keep_layout`）放在分頁底部。主題配色（`cb_color`）與取色放在縮圖下方 |
| 元素 | 每項一列，右邊是開關：黑膠（`sw_cd`）、聲浪（`sw_wave`）、進度條（`sw_pb`）、歌詞（`sw_subtitles`）、節拍粒子、開場標題卡（`sw_intro_card`）、海報文字（`sw_poster_overlay`）、頻道 Logo（`sw_watermark`）、電影前奏（`sw_prelude`）、片頭片尾、按讚訂閱引導（`sw_short_cta`，只在直式出現） |

### 右側：依選到的東西切換

| 選到 | 外面常用 | 進階設定 |
|---|---|---|
| 沒選（整支影片） | 比例（`cb_aspect`）、調色（`cb_color_grade`）、壓暗（`sl_dim`） | 模糊（`sl_blur`）、底部漸層（`sw_scrim`）、暗角（`sw_vignette`）、寬銀幕（`sw_letterbox`）、重拍色差（`sw_beat_chroma`）、背景動態（`cb_bg_motion`）、預設轉場（`cb_storyboard_transition`、`btn_clip_transitions`、`btn_preview_transition`）、循環方式（`cb_video_loop`）、背景與歌名（`ent_visual`、`ent_song_title`）、分鏡（自動加鏡、編輯、清空）、Remotion（`sw_remotion_renderer`、`cb_remotion_template`、`cb_remotion_font`）、主片起訖（`ent_main_trim_start`、`ent_main_trim_end`、`trim_lock`、全曲）、拖曳吸附中線（`sw_snap`）、重置位置 |
| 歌詞 | 大小（`cb_font_size`）、出現方式（`cb_sub_effect`）、底框（`cb_sub_backdrop`） | 發光（`sw_glow`）、副歌放大（`sw_kinetic_chorus`）、段落風格（`sw_section_styles`）、譯文顏色（`cb_bilingual_color`）、字體檔（`ent_font`）、襯線字（`sw_serif_font`）、位置（`cb_sub_x`、`cb_sub_y`） |
| 畫面片段 | 亮度、播放速度、運鏡（`clip.camera`）、轉場（`clip.transition`） | 起訖與長度、原片 In／Out、循環（`clip.loop`）、接縫（`clip.fade`）、倒放（`clip.reverse`）、縮放（`clip.zoom`）、運鏡幅度與時長（`clip.travel`、`clip.period`）、鏡像（`clip.mx`、`clip.my`）、其他調色、LUT（`clip.lut_btn`、`clip.lut_clear`、`clip.lut_strength`）、追色與套用全部（`clip.match_btn`、`clip.copy_look_btn`、`clip.reset_look_btn`） |
| 音樂 | 人聲（`sl_mix_vocal`、`btn_mute_vocal`）、伴奏（`sl_mix_inst`、`btn_mute_inst`）、分離（`btn_sep_stems`） | 換歌（`ent_audio`）、延長（`btn_extend_audio`）、環境音（`cb_ambient_preset`、`btn_pick_ambient`、`sl_mix_ambient`）、背景片原音（`sw_bg_video_audio`、`sl_bg_video_audio`）、音量曲線（`sw_vol_curve_edit`、`cb_vol_curve_track`）、重置。原本的展開鈕（`btn_toggle_mix_panel`）移除 |
| 黑膠 | 大小（`cb_cd_size`）、封面（`ent_cd_cover`） | 位置（`cb_cd_x`、`cb_cd_y`） |
| 聲浪 | 樣式（`cb_wave_style`）、寬度（`sl_wave_width`） | 位置（`cb_wave_y`） |
| 進度條 | 開關 | 位置（`cb_pb_x`、`cb_pb_y`） |
| 節拍粒子 | 樣式（`cb_particle_style`） | 無 |
| 開場標題、海報文字 | 副標（`ent_poster_subtitle`） | 四角品牌字（`ent_poster_brand_left`、`ent_poster_brand_right`） |
| 頻道 Logo | 圖片（`ent_watermark`）、大小（`sl_wm_size`）、透明度（`sl_wm_opacity`） | 重置位置 |
| 電影前奏 | 樣式（`cb_prelude_style`）、圖片資料夾（`ent_prelude`） | 首句間隔（`sp_prelude_gap`）、從歌曲開頭播放（`prelude_start_zero`） |
| 片頭片尾 | 片頭（`ent_intro_video`）、片尾（`ent_outro_video`）、片尾效果（`cb_ending_effect`） | 片尾音效（`sw_ending_sfx`、`ent_ending_sfx`）、留黑（`sw_end_black_tail`） |
| 覆蓋片段、音效片段 | 沿用 `overlay_lane.inspector`、`sound_lane.inspector` 的現有欄位，挑 2～4 項放外面 | 其餘欄位 |

### 切到直式短片時

右側改讀直式專用的設定，不影響橫式。

| 選到 | 使用的設定 |
|---|---|
| 沒選（整支短片） | 起訖（`ent_short_start`、`ent_short_end`，附「設為目前時間」與 +15／30／45／60 秒）、自動抓副歌、直版素材（`ent_short_visual`）、平台安全區（`cb_short_platform`、`sw_short_yt_guide`）。進階：循環試聽（`sw_short_loop`）、淡入淡出（`sw_short_fade`）、多支短片（`btn_add_extra_short`、`btn_clear_extra_shorts`、多段精華、加入與清空排程）、Remotion（`sw_short_remotion`、`cb_short_remotion_template`、`cb_short_remotion_font`、`sl_short_remotion_blur`）、品牌字與 Logo（`ent_short_brand_left`、`ent_short_brand_right`、`ent_short_subtitle`、`ent_short_brand_logo`）、重置座標 |
| 歌詞 | `cb_short_fsize`、`cb_short_backdrop` |
| 黑膠、進度條 | `sw_short_cd`、`sw_short_pb` |
| 聲浪 | `sw_short_wave`、`cb_short_wave_style`、`sl_short_wave_y` |
| 開場標題 | `sl_short_intro_y` |
| 按讚訂閱引導 | `cb_short_cta_style`、`cb_short_cta_timing` |

### 時間軸

| 現在 | 新位置 |
|---|---|
| 分割、複製、刪除 | 圖示按鈕，滑鼠停留時顯示快捷鍵 |
| 智慧編排 | 工具列唯一的文字按鈕，改名「依節拍自動編排」 |
| 吸附（`video_lane.snap`） | 工具列右側；示意稿預設開啟，現在的程式預設關閉，實作時先維持關閉 |
| 貼上、鎖定、群組、解散、循環填滿 | 右鍵選單和快捷鍵（右鍵選單裡已經都有） |
| 移動／覆寫／滾動修剪（`video_lane.mode`） | 工具列「⋯」選單，非預設模式時要顯示目前模式 |
| 主片起訖列（`trim_bar`） | 時間軸兩端拖曳、尺規右鍵「設為起點／終點」；數字欄放右側進階 |
| 播放（`btn_play`）、上一句、下一句 | 預覽下方，改用圖示 |
| 播放位置與跳轉（`jump_time`） | 直接點播放器的時間輸入 |
| −3 秒、+3 秒 | 只留快捷鍵 ← →（目前快捷鍵是 2 秒，維持不變） |
| 覆蓋軌、音效軌 | 有內容或拖曳素材時才出現 |
| 底部操作提示列 | 移除，內容放到提示文字和 ☰ 的快捷鍵表 |

### 匯出視窗

先選要做什麼，再按一個主要按鈕。

| 選項 | 對應 |
|---|---|
| 橫式 MV | `btn_convert`，附縮圖與字幕檔（`sw_export_extras`） |
| 直式短片 | `sw_dual_short`；只選這項時等同 `btn_export_short_only` |
| 伴奏版 | `sw_ktv_instrumental` |
| 封面圖 | 現有「封面 ▾」選單的六項 |
| 其他 | 無聲前奏（`btn_export_prelude`）、Spotify Canvas |
| 進階設定 | 幀率（`cb_fps`）、畫質（`cb_quality`）、GPU（`sw_gpu`）、響度（`sw_loudnorm`）、極速直壓字幕（`btn_fast_burn`） |
| 永遠可見 | 輸出資料夾（`ent_output_dir`）、進度、取消（`btn_cancel`） |

### 合輯

整頁移成獨立視窗：`ent_comp_title`、曲目清單、`cb_comp_mode`、`sl_comp_trans`、`cb_comp_loop`、`sw_comp_loudnorm`、`sw_comp_gpu`、`sw_comp_write_chapters`、複製章節、`btn_render_compilation`。

## 5. 外觀規格

全部寫進 `studio/workspace.py`（或新開 `studio/theme.py`），其他檔案只取用名稱，不再寫色碼。

| 用途 | 顏色 |
|---|---|
| 視窗底色／最深處 | `#17181A`／`#101113` |
| 面板／凸起／按鈕 | `#1F2023`／`#2A2B2F`／`#303136` |
| 分隔線 | `#44464C` |
| 文字／次要／提示 | `#ECECEE`／`#C9CACE`／`#A3A5AB` |
| 主色／主色上的字 | `#FF8A66`／`#26100A` |
| 已選取的底／字 | `#54352C`／`#FFC4B0` |
| 歌詞軌／音樂軌／波形 | `#5B4A7D`／`#1F4A45`／`#6FC7BA` |

- 主色只給「匯出」、目前分頁、滑桿和選取狀態。一個畫面最多一個實心主色按鈕。
- 字級只留三種：13、14、16px。數字使用等寬數字。
- 按鈕高度 36px，工具圖示 38px。間距只用 4、8、12、16px。圓角 8px，面板 10px。
- 圖示統一用線條 SVG，沿用 `studio/workspace.py` 的 `PATHS` 作法。
- 面板寬度：左 236～324px，右 232～304px。目前右側最小寬度寫死 470px，需要放寬。

## 6. 分階段執行

每個階段結束時，程式都要能正常使用，並單獨提交。建議 1、2 一起做：只換顏色不會解決「太複雜」。

### 階段 1：統一外觀

- [x] 建立顏色、字級、間距與按鈕樣式的單一來源
- [x] 逐檔移除寫死的樣式：`studio_app.py` 76 處、`ui_widgets.py` 67 處、`studio/` 19 處
- [x] 介面文字移除表情符號，改用同一套圖示
- [x] 加一項測試：主題檔以外的介面程式不可新增色碼（影片用色列入例外清單）

主題在最上層的 `ui_theme.py`（放進 `studio/` 會和 `ui_widgets.py` 互相匯入）。測試是 `tests/test_ui_theme.py`。

### 階段 2：重排主畫面

- [x] 上方列與 ☰ 主選單
- [x] 左側四分頁取代原本的八個按鈕
- [x] 時間軸合成一排工具列，空的覆蓋軌與音效軌先隱藏
- [x] 匯出視窗
- [x] 還沒拆的設定先完整留在右側，不能暫時消失

階段 2 備註：右側暫時保留「歌曲、畫面、位置、短片、片段」五頁，長合輯從 ☰ 開啟，階段 3、5 再拆。右側最小寬 446px，等設定拆開後才能縮到規格的 232–304px。匯出視窗一次只跑一個工作，橫式、短片與伴奏版會在同一次依序輸出；封面、前奏與 Spotify Canvas 仍各自執行。

### 階段 3：右側隨選取切換（風險最高）

- [x] 建立單一「目前選取」狀態：無、歌詞、片段、音樂、各元素、覆蓋、音效
- [x] 點預覽畫面選取：沿用 `_hit_test`，它已能辨識標題、歌詞、黑膠、進度條、聲浪、浮水印和訂閱引導
- [x] 沒打到元件時，選取播放位置的畫面片段
- [x] 「視覺」「排版」「片段」的內容依第 4 節拆到各面板
- [x] 分開「點一下選取」和「按住拖曳」，單純點選不可產生復原紀錄

階段 3 備註：

- 選取狀態是 `self.selection`，一律經過 `select(kind)` 改變；各面板在 `studio/settings_panels.py`。時間軸各軌的選取會跟著同步，同一時間只有一個。
- 按下後移動不到 4px 算點選，超過才算拖曳。拖曳結束後才切換面板，避免畫面在拖曳途中移位。
- 設定面板收起時，在畫面或時間軸點選不會自動打開它；點左側元素或「設定」才會。
- 開啟時的控制項從 59 個降到 33 個，目標 30 個留給階段 4。右側寬 304px，可縮到 264px。
- 直式短片當時仍是一整頁，已在階段 5 拆開。長合輯暫留右側。
- `_switch_tab` 保留為舊名稱的轉接，新程式請用 `select(kind)` 或 `reveal(控制項)`。

### 階段 4：縮圖與首次使用

- [x] 風格縮圖用目前專案的畫面產生，在背景執行並快取
- [x] 轉場、字幕動畫、運鏡的小縮圖
- [x] 空白專案只顯示三步：放音樂、放畫面、加歌詞

階段 4 備註：

- 縮圖由 `core/thumbs.py` 繪製（只收一般數值，不碰介面），`studio/pictures.py` 在背景單一執行緒產生並快取。快取只在記憶體，最多 240 組；播放中不產生。
- 風格縮圖用輸出影片的同一組繪圖函式。字放大 1.5 倍，否則縮圖上看不清楚。「保留比例與排版」開著時，縮圖也只顯示實際會改變的部分。
- `thumbs.styled()` 必須和 `apply_builtin_preset()` 得到相同設定，改其中一個就要改另一個；`tests/test_pictures.py` 會逐一比對 9 個風格。
- 小縮圖在下拉選單展開時才出現，指到的那一項會播放。關閉的選單和存檔文字都沒有改變。運鏡在縮圖裡刻意放大，實際影片較輕微。
- 空白專案由 `studio/start_guide.py` 顯示三步，編輯畫面整個隱藏。`sync_guide()` 在啟動、開新工作區和載入專案後判斷是否空白；已有任何素材就不顯示。
- 開啟時的控制項為 12 個；從引導直接進入編輯畫面時約 36 個。

### 階段 5：短片與合輯

- [x] 右側依橫式／直式切換對應設定
- [x] 合輯移到獨立視窗
- [x] 更新 `MANUAL.md` 與截圖

階段 5 備註：

- 直式專用面板在 `studio/short_panels.py`。`SHORT_PAGES` 列出直式時要換面板的項目：整支短片、歌詞、聲浪、標題；訂閱引導只在直式出現。控制項名稱都沒有改。
- 其他項目（黑膠、粒子、Logo、片頭片尾、音樂、片段）和橫式共用同一份設定，直式時面板上方會註明「兩邊會一起改變」。
- `reveal(控制項)` 會先切到該控制項所屬的畫面（橫式或直式），再打開面板。
- 長合輯是 `studio/compilation_mixin.py` 的 `CompilationDialog`，第一次從 ☰ 開啟時才建立，關閉後保留清單。進度列同一時間只能在一個視窗，所以它和匯出視窗不會同時開著。
- 合輯完成後不再重新輸出目前這首歌的封面與 `.srt`。以前會覆蓋同名檔案。
- 手冊截圖在 `docs/manual/`，內容是虛構的示範專案。打包時會一起複製。
- 背景執行緒或延後執行的動作，要考慮視窗已經關閉：PyQt 遇到沒有處理的錯誤會直接結束程式。延後一刻執行請用 `studio/workspace.py` 的 `later()`。
- `_switch_tab` 還有輸出健檢在用，保留為轉接。

## 7. 注意事項

1. **搬移元件，不要重建。** 存檔、復原和輸出都直接讀 `self.cb_xxx`、`self.sw_xxx`。名稱要保留，同一個元件也不能同時放在兩個面板。
2. **有些顯示文字就是存檔的內容。** 風格名稱（`BUILT_IN_PRESETS`）含表情符號，也是程式查找用的鍵；許多下拉選單用文字存取。移除表情符號時只改顯示，或加上舊名稱對照，否則舊專案會讀不到設定。
3. **`_switch_tab(名稱, 編號)` 和 `tab_stack` 仍被引用。** 輸出健檢的「跳到那裡」（`studio/render_mixin.py`）、製作步驟選單和 `tests/` 內三個檔案都依賴它。先保留成轉接，全部改完再移除。
4. **視窗寬度低於 1320px 會進入精簡模式**（`_fit_workspace`），左右面板不會同時顯示。新版面板變窄後要重新決定這個門檻。
5. **現有快捷鍵不可改變：** 空白鍵、F2、Ctrl+I、← →、Ctrl+Z、Ctrl+Y、Ctrl+Shift+Z、Ctrl+B、Ctrl+C、Ctrl+V、Del、Ctrl+L、Ctrl+G、Ctrl+Shift+G、Alt+← →、Ctrl+A、Esc。Ctrl+D 在畫面軌、覆蓋軌與音效軌都是在後方再製一份。
6. **輸出、對齊進行中的鎖定狀態要保留**，換了入口也不能重複觸發。

### 示意稿中目前還沒有的功能

照畫面實作時會發現程式沒有對應功能。第一輪先不做，需要再另外決定：

- 黑膠的「靜止／隨節拍」選項
- 手寫字體選項（黑體與襯線字已有）
- 一次勾選多項並依序輸出：目前只有「橫式＋直式」能一次完成，伴奏版和封面要分開執行。做法是把勾選項目依序送進現有佇列
- 歌詞大小的連續滑桿：目前是五段下拉選單

## 8. 驗收標準

2026-12-24 結果：

- 開啟時 12 個控制項；跳過引導直接進入編輯畫面時約 36 個。
- 1366×768 與 1120×740 逐頁檢查，兩種模式都沒有裁切或橫向捲軸。
- 用 RC 6 存的專案分別以舊版和新版開啟，343 項設定與 6 張預覽畫面完全相同。
- 第 4 節列出的功能都找得到，只有文件指定移除或合併的 5 個名稱不在。
- 自動測試 435 項全過，內建發行檢查全過。
- 用一首 3 分 20 秒的測試歌（電腦語音加合成伴奏）從介面走完：匯入、自動對時、匯出主片＋短片＋伴奏版、長合輯、重新開啟專案。成品都能完整解碼。
- 「新手 5 分鐘完成」與「真人試用」還沒做，需要找人測。
- 2026-12-25 修完審查確認屬實的問題後重新封裝：自動測試 503 項全過，成品的 14 項離線驗收、機密掃描與開窗都通過。以下在 ZIP 解壓後的成品內執行：
  - 自動測試 495 項通過，其餘 8 項要讀原始碼檔案，只能在原始碼上執行。測試用的 QtTest 與執行器另外放入，不在成品內。
  - 合輯 3 首循環 2 次，交叉淡化 GPU 與 CPU 都是 930 格、31 秒，全片解碼無錯誤。
  - 人聲分離 8 秒片段，兩軌相加與原音的相關係數 0.9994。
  - Remotion 實際輸出 3 支；凍結全部子程序後取消，0.38 秒停止，沒有殘留程序或半成品。
- 批次驗收（原始碼）：2 首各 2 輪，4 支全部完成。歌曲是電腦語音加合成伴奏。GPU 與批次腳本的記憶體數字由自寫的 psutil 替代模組讀取，虛擬環境沒有安裝 psutil。
- 2026-12-25 加入「依歌詞檔名排片」：比對與排片在 `core/lyric_match.py`，視窗在 `studio/lyric_match_dialog.py`，入口在時間軸工具列。從原始碼執行，自動測試 524 項通過，並用真的 mp4 確認位置、循環、復原與重新載入。這個功能加入後還沒有重新打包驗收。

「八成」沒有業界公認的算法，這是為本專案訂的標準。

| 項目 | 標準 |
|---|---|
| 開啟時的控制項 | 從 73 個降到 30 個以下，不計風格縮圖、素材與時間軸片段 |
| 新手完成一支影片 | 不看說明，5 分鐘內從匯入做到開始匯出 |
| 小螢幕 | 1366×768 不裁切、不出現橫向捲軸 |
| 真人試用 | 找 3～5 位用過剪映的人做同樣任務，至少八成能自己完成 |
| 功能不減少 | 第 4 節每一項都找得到 |
| 舊專案 | 改版前存的專案打開後，設定與畫面一致 |
| 自動測試 | 全部通過；RC 6 為 369 項 |

完整測試：

```powershell
$env:PYTHONUTF8 = '1'; python -m unittest discover -s tests
```

計算控制項數量，在專案資料夾執行，不會跳出視窗：

```powershell
@'
import os, sys, tempfile
os.environ["DREAMER_CONFIG_DIR"] = tempfile.mkdtemp()
import studio_app as sa
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (QApplication, QWidget, QAbstractButton, QComboBox,
    QAbstractSlider, QAbstractSpinBox, QLineEdit, QScrollBar)
app = QApplication.instance() or QApplication(sys.argv)
app.setStyle(sa.StudioProxyStyle("Fusion")); app.setStyleSheet(sa.STUDIO_QSS)
w = sa.DreamerStudioWindow(prompt_session=False)
w.save_last_config = w.save_session_state = lambda *a, **k: None
w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
w.resize(1600, 900); w.show(); QTest.qWait(800)
kinds = (QAbstractButton, QComboBox, QAbstractSlider, QAbstractSpinBox, QLineEdit)
n = sum(isinstance(x, kinds) and not isinstance(x, QScrollBar) and x.isVisibleTo(w)
        and x.objectName() != "qt_spinbox_lineedit" for x in w.findChildren(QWidget))
print("visible controls:", n, flush=True); os._exit(0)
'@ | python -
```

## 9. 還沒確認的事

- 主流軟體只查過公開資料，沒有安裝實測。
- 示意稿還沒給真人試用。26 項互動用程式檢查過，沒有在真正的產品裡驗證。
- 顏色與版面還沒由你定案，想換主色只要改第 5 節一處。

參考資料：[CapCut 桌面版教學](https://www.capcut.com/resource/capcut-desktop-tutorial)、[CapCut 工具圖示說明](https://techpp.com/2025/05/27/capcut-desktop-icons-symbols-meaning/)、[Premiere Pro 介面改版](https://blog.adobe.com/en/publish/2021/06/22/premiere-pro-gets-a-cutting-edge-refresh-for-todays-creator)
