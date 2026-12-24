# -*- coding: utf-8 -*-
"""The settings on the right: one panel for the thing that is selected, or for the whole video when nothing is.

``self.selection`` is the only record of what is selected. Everything that selects goes through ``select``.
"""

import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QSlider, QStackedWidget, QVBoxLayout)

import ui_theme as theme
from core.ambient_sfx import AMBIENT_PRESETS
from core.config import BILINGUAL_COLOR_KEY_TO_LABEL, COLOR_GRADE_KEY_TO_LABEL, FONT_SIZES, parse_fps_value
from mv_renderer import (ASPECT_PRESETS, BG_MOTION_STYLES, CD_SIZE_MAP, COLOR_THEMES, ENDING_EFFECTS, PARTICLE_STYLES,
                         STORYBOARD_TRANSITIONS, SUBTITLE_BACKDROPS, SUBTITLE_EFFECTS, WAVE_STYLES)
from studio.media_bin import MediaBin
from studio.workspace import SelectionPanel, hint, later, line, stacked
from ui_widgets import ColorSwatchWidget, PlainComboBox, ToggleSwitch

TITLES = {
    "video": "整支影片", "lyrics": "歌詞", "clip": "畫面片段", "music": "音樂", "cd": "黑膠唱片", "wave": "聲浪",
    "progress": "進度條", "particles": "節拍粒子", "title": "開場標題與海報文字", "logo": "頻道 Logo",
    "prelude": "電影前奏", "ending": "片頭與片尾", "cta": "按讚訂閱引導", "overlay": "覆蓋片段", "sound": "音效片段",
}
# The vertical short keeps its own values for these, on panels of their own (see short_panels).
SHORT_PAGES = {"video": "short_video", "lyrics": "short_lyrics", "wave": "short_wave", "title": "short_title"}
# What the pointer can hit in the picture, and what that selects.
PICTURE_PARTS = {"intro_card": "title", "sub": "lyrics", "cd": "cd", "pb": "progress", "cta_like": "cta",
                 "cta_sub": "cta", "watermark": "logo", "wave": "wave"}
OLD_TABS = {"studio": "music", "visual": "video", "layout": "video", "shorts": "short_video"}
PANEL_WIDTH = 304


def _switch(text, on=False, tip=""):
    s = ToggleSwitch(text)
    s.setChecked(on)
    s.setToolTip(tip)
    return s


def _combo(items, current=None, tip=""):
    cb = PlainComboBox()
    cb.addItems(items)
    if current is not None:
        cb.setCurrentText(current)
    cb.setToolTip(tip)
    return cb


def _slider(low, high, value, tip=""):
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(low, high)
    s.setValue(value)
    s.setToolTip(tip)
    return s


def _button(text, action, tip="", variant=None, icon=None):
    b = QPushButton(text)
    if icon:
        theme.set_icon(b, icon)
    if variant:
        b.setProperty("variant", variant)
    b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
    b.setToolTip(tip)
    b.clicked.connect(lambda: action())
    return b


def _value(text, tone=theme.TEXT_2):
    label = QLabel(text)
    label.setStyleSheet(theme.text(tone, bold=True, numbers=True))
    label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return label


def _twin(text, switch):
    """A second handle for a switch that lives in the element list."""
    twin = _switch(text, switch.isChecked())
    twin.toggled.connect(switch.setChecked)
    switch.toggled.connect(twin.setChecked)
    return twin


class SettingsPanels:
    """Mixin for the main window."""

    selection = "video"

    # ==================== selection ====================
    def select(self, kind, reopen=False):
        """Make ``kind`` the selected thing and show its settings.

        A plain click leaves a panel that was hidden on purpose alone; ``reopen`` brings it back.
        """
        self.selection = kind
        for name, lane in self._lanes().items():
            if name != kind and lane.has_selection():
                lane.clear_selection()
        self._show_selection()
        if reopen:
            self._unfold_settings()

    def _lanes(self):
        return {"clip": self.video_lane, "overlay": self.overlay_lane, "sound": self.sound_lane} if "sound" in self._pages else {}

    def lane_changed(self, lane):
        """A timeline lane has a new selection, or lost it (deleted, Esc, undo, another project)."""
        kind = next((k for k, v in self._lanes().items() if v is lane), None)
        if kind is None:
            return
        if lane.has_selection():
            if self.selection != kind:
                self.select(kind)
        elif self.selection == kind:
            self.select("video")

    def _show_selection(self):
        kind, short = self.selection, self.preview_mode == "short"
        own = short and kind in SHORT_PAGES
        page = self._pages[SHORT_PAGES[kind] if own else kind]
        whole = "整支短片" if short else TITLES["video"]
        self.panel_title.setText(whole if kind == "video" else TITLES[kind] + ("（直式）" if own else ""))
        self.btn_whole_video.setText(whole)
        self.btn_whole_video.setToolTip(f"取消選取，回到{whole}的設定 (Esc)")
        self.btn_whole_video.setVisible(kind != "video")
        self.shared_note.setVisible(short and not own and kind not in ("cta", "progress"))
        if isinstance(page, SelectionPanel):
            page.set_mode(self.preview_mode)
        self.tab_stack.setCurrentWidget(page)
        if kind == "prelude":
            self._refresh_prelude()
        for mode, twin in self._progress_twins.items():
            twin.setVisible(mode == self.preview_mode)
        for row in getattr(self, "element_rows", {}).values():
            row.set_selected(row.kind == kind)
        if hasattr(self, "canvas"):
            self._update_canvas_guides()

    def _scroll_to(self, page, widget):
        def go():
            page.widget().layout().activate()
            page.ensureWidgetVisible(widget, 0, 80)
        later(page, go)

    def reveal(self, widget):
        """Open the settings at one control, wherever it lives, in the picture it belongs to."""
        name, page = next((k, p) for k, p in self._pages.items() if p.isAncestorOf(widget))
        kind = next((k for k, own in SHORT_PAGES.items() if own == name), name)
        if kind != name or name == "cta":
            mode = "short"
        elif name in SHORT_PAGES or name == "prelude" or (isinstance(page, SelectionPanel) and page.is_wide_only(widget)):
            mode = "main"
        else:
            mode = self.preview_mode
        if mode != self.preview_mode:
            self.set_preview_mode(mode)
        self.select(kind, reopen=True)
        if isinstance(page, SelectionPanel) and page.holds_more(widget):
            page.unfold()
        self._scroll_to(page, widget)

    def _switch_tab(self, tab_id, index=None):
        """Older callers name a page of settings. ``index`` is accepted for them."""
        if tab_id in ("export", "render"):
            self.open_export(advanced=tab_id == "render")
        elif tab_id == "compilation":
            self.open_compilation()
        elif tab_id == "layout":
            self.reveal(self.ent_main_trim_start)
        else:
            name = OLD_TABS.get(tab_id, tab_id)
            if name in SHORT_PAGES.values():
                self.set_preview_mode("short")
            self.select(next((k for k, own in SHORT_PAGES.items() if own == name), name), reopen=True)

    def open_music(self):
        """The music track was clicked; without a song this is where one is chosen."""
        if os.path.isfile(self.ent_audio.text().strip()):
            self.select("music")
        else:
            self.reveal(self.ent_audio)

    # ==================== the panel ====================
    def _build_inspector_pane(self) -> QFrame:
        pane = self.inspector_pane = QFrame()
        pane.setObjectName("InspectorPane")
        pane.setMinimumWidth(264)
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(12, 8, 8, 8)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(4)
        self.panel_title = QLabel()
        self.panel_title.setProperty("heading", True)
        self.panel_title.setWordWrap(True)
        head.addWidget(self.panel_title, 1)
        self.btn_whole_video = _button("整支影片", lambda: self.select("video"), "取消選取，回到整支影片的設定 (Esc)", "ghost")
        head.addWidget(self.btn_whole_video)
        fold = theme.icon_only(QPushButton(), "chevron-right", "收合設定面板", size=16)
        fold.setProperty("variant", "ghost")
        fold.setFixedSize(theme.CONTROL_H, theme.CONTROL_H)
        fold.clicked.connect(self._fold_settings)
        head.addWidget(fold)
        lay.addLayout(head)
        self.shared_note = hint("這裡的設定跟橫式主片共用，兩邊會一起改變。")
        self.shared_note.hide()
        lay.addWidget(self.shared_note)

        self._pages = {}
        self.tab_stack = QStackedWidget()
        self._build_shared_controls()
        self._build_short_switches()
        for name, build in (("music", self._build_music_panel), ("prelude", self._build_prelude_panel),
                            ("video", self._build_video_panel), ("lyrics", self._build_lyrics_panel),
                            ("cd", self._build_cd_panel), ("wave", self._build_wave_panel),
                            ("progress", self._build_progress_panel), ("particles", self._build_particles_panel),
                            ("title", self._build_title_panel), ("logo", self._build_logo_panel),
                            ("ending", self._build_ending_panel), ("cta", self._build_cta_panel),
                            ("short_video", self._build_short_video_panel), ("short_lyrics", self._build_short_lyrics_panel),
                            ("short_wave", self._build_short_wave_panel), ("short_title", self._build_short_title_panel)):
            self._add_page(name, build())
        lay.addWidget(self.tab_stack, 1)
        return pane

    def _add_page(self, name, page):
        self._pages[name] = page
        for cb in page.findChildren(QComboBox):  # Long choices are cut off instead of widening the panel.
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
            cb.setMinimumWidth(90)
        self.tab_stack.addWidget(page)

    def _fold_settings(self):
        self.inspector_pane.hide()
        self.btn_show_settings.show()

    def _unfold_settings(self):
        self.show_guide(False)
        if self.inspector_pane.isHidden():
            self.inspector_pane.show()
            sizes = self.columns.sizes()
            self.columns.setSizes([sizes[0], max(340, sizes[1] + sizes[2] - PANEL_WIDTH), PANEL_WIDTH])
        self._reopen(self.inspector_pane, 2, PANEL_WIDTH)
        self.btn_show_settings.hide()

    # ==================== controls shown in the left panel ====================
    def _build_shared_controls(self):
        redraw = lambda *_: self.update_live_preview()
        self.sw_preset_keep_layout = _switch("保留比例、聲浪與排版位置", True, (
            "開啟時：套用風格只會改配色、字幕動畫、底框與背景氛圍，絕不覆蓋你已調好的畫面比例、聲浪樣式、元件開關與畫布位置。\n"
            "關閉時：完整覆蓋成該風格的預設比例與排版。"))
        self.color_swatch = ColorSwatchWidget()
        self.cb_color = _combo(list(COLOR_THEMES))
        self.cb_color.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_color.setMinimumContentsLength(8)
        self.cb_color.currentTextChanged.connect(self._on_color_changed)
        self.sw_prelude = _switch("主片啟用前奏動畫")
        self.sw_cd = _switch("黑膠 CD", True)
        self.sw_wave = _switch("動態聲浪", True)
        self.sw_pb = _switch("進度條", True)
        self.sw_subtitles = _switch("顯示歌詞", True, (
            "控制主片是否將歌詞燒錄在畫面上；關閉則輸出純淨畫面，搭配 .srt 上傳 YouTube CC（不影響 9:16 短片顯示歌詞）。"
            "關閉時仍會匯出 .srt 字幕檔"))
        self.sw_poster_overlay = _switch("啟用海報常駐歌名＆四角品牌字", False, (
            "開啟後以全程常駐的無黑邊柔光雙語歌名與左上直排／右上橫排品牌字取代 4 秒標題卡（畫布可直接拖曳歌名位置）"))
        self.sw_intro_card = _switch("開場 4s 標題卡", True, "影片前 4 秒自動優雅淡入歌名與分隔線標題卡，提升原創作品完整度")
        self.sw_watermark = _switch("啟用頻道浮水印")
        for s in (self.sw_cd, self.sw_wave, self.sw_pb, self.sw_subtitles, self.sw_poster_overlay, self.sw_intro_card,
                  self.sw_watermark):
            s.toggled.connect(redraw)

    # ==================== whole video ====================
    def _build_video_panel(self):
        p = SelectionPanel()
        redraw = lambda *_: self.update_live_preview()
        self.cb_aspect = _combo(list(ASPECT_PRESETS))
        self.cb_aspect.currentTextChanged.connect(self._on_aspect_changed)
        p.add(stacked("畫面比例", self.cb_aspect))
        self.cb_color_grade = _combo(list(COLOR_GRADE_KEY_TO_LABEL.values()))
        self.cb_color_grade.currentTextChanged.connect(redraw)
        p.add(stacked("電影調色濾鏡", self.cb_color_grade))
        self.lbl_dim_val = _value("20%")
        self.sl_dim = _slider(0, 70, 20)
        self.sl_dim.valueChanged.connect(self._on_atmo_changed)
        p.add(stacked("背景壓暗強度", self.sl_dim, value=self.lbl_dim_val))

        self.ent_song_title = QLineEdit()
        self.ent_song_title.setPlaceholderText("輸入歌名（載入音樂自動帶入）")
        self.ent_song_title.textChanged.connect(lambda: self._debounce_timer.start())
        row, self.ent_visual = self._make_file_row(
            "留空用預設極光", "影片或圖片 (*.mp4 *.mov *.avi *.mkv *.jpg *.png *.jpeg *.webp)", self._on_visual_selected)
        self.ent_visual.setToolTip("拖入或選擇 .mp4 / .jpg / .png（留空用預設極光）")
        p.add_more(stacked("歌曲名稱（顯示於黑膠與檔名）", self.ent_song_title), stacked("主背景圖片或影片", row), title="作品")

        self.lbl_blur_val = _value("0 px")
        self.sl_blur = _slider(0, 12, 0)
        self.sl_blur.valueChanged.connect(self._on_atmo_changed)
        self.cb_bg_motion = _combo(BG_MOTION_STYLES, "呼吸微縮放 (推薦)", "套用於靜態 JPG/PNG/WebP 背景（含主片與 9:16 短片），播放預覽即時可見！")
        self.cb_bg_motion.currentTextChanged.connect(
            lambda: [setattr(self, "cached_bg_treated_key", None), self.update_live_preview()])
        self.cb_video_loop = _combo(["無縫柔化循環 (Crossfade)", "來回無縫循環 (Ping-Pong)", "標準從頭重播 (Loop)", "定格延伸 (Freeze)"],
                                    tip="專案預設播放方式。點選影像軌可為單一影片分開設定。")
        self.cb_video_loop.currentIndexChanged.connect(lambda: self._debounce_timer.start())
        self.sw_scrim = _switch("底部漸層護眼暗幕", True)
        self.sw_scrim.toggled.connect(self._on_atmo_changed)
        self.sw_vignette = _switch("電影感四周暗角", True)
        self.sw_vignette.toggled.connect(self._on_atmo_changed)
        self.sw_letterbox = _switch("2.35:1 寬銀幕黑邊", False, "在 16:9 橫式畫面加入 2.35:1 電影上下黑邊，搭配隱藏 CD 立即呈現電影級 MV 質感")
        self.sw_letterbox.toggled.connect(redraw)
        self.sw_beat_chroma = _switch("副歌重拍色差", False, "副歌重拍瞬間於 GPU Shader 加入電影感微色差衝擊")
        self.sw_beat_chroma.toggled.connect(redraw)
        p.add_more(stacked("背景景深模糊", self.sl_blur, value=self.lbl_blur_val), stacked("靜態背景動態效果", self.cb_bg_motion),
                   stacked("短片背景循環", self.cb_video_loop), self.sw_scrim, self.sw_vignette, self.sw_letterbox,
                   self.sw_beat_chroma, title="背景")

        self.lbl_storyboard_info = hint("單鏡模式（可加圖／短片踩副歌平滑切換）")
        self.media_bin = MediaBin(self)
        self.media_bin.setObjectName("MediaShelf")
        self.cb_storyboard_transition = _combo(STORYBOARD_TRANSITIONS, "柔和淡入淡出", (
            "控制「跟隨專案」的分鏡。影像軌底部金色短線為轉場區間，個別效果請點選下一鏡設定。"))
        self.cb_storyboard_transition.currentTextChanged.connect(redraw)
        self.btn_preview_transition = _button("預覽轉場", lambda: self.video_lane.preview_transition(),
                                              "暫停並定位到最近的轉場中點，切換效果即可比較畫面。")
        self.btn_clip_transitions = _button("套用至相鄰片段", lambda: self.video_lane.enable_clip_transitions(),
                                            "將相鄰圖片與影片之間的硬切改成專案轉場，略過鎖定片段。可用 Ctrl+Z 復原。")
        p.add_more(self.lbl_storyboard_info,
                   line(_button("自動加鏡", self.add_storyboard_images, "加入額外圖片或短片，自動依副歌／重拍平滑淡入淡出切換"),
                        _button("編輯", self.open_storyboard_editor,
                                "開啟分鏡時間軸編輯器：支援圖片與短片混剪、排序、手動指定每鏡切入時間"),
                        _button("清空", self.clear_storyboard_images)),
                   stacked("分鏡卡點轉場", self.cb_storyboard_transition),
                   line(self.btn_preview_transition, self.btn_clip_transitions), title="分鏡")

        self.ent_main_trim_start = QLineEdit("00:00.0")
        self.ent_main_trim_end = QLineEdit()
        self.ent_main_trim_end.setPlaceholderText("歌曲結尾")
        self.trim_controls = []
        self._accepted_trim = ("00:00.0", "", False)
        rows = []
        for title, field, key in (("起點", self.ent_main_trim_start, "start"), ("終點", self.ent_main_trim_end, "end")):
            field.editingFinished.connect(self._refresh_prelude)
            field.setToolTip("輸入秒數或分:秒，按 Enter 確認")
            field.editingFinished.connect(self._accept_trim)
            here = _button("取播放位置", lambda k=key: self._set_main_trim_from_playhead(k))
            rows.append(stacked(title, field, here))
            self.trim_controls += [field, here]
        whole = _button("全曲", self._reset_main_trim)
        self.trim_controls.append(whole)
        self.trim_lock = QPushButton("鎖定範圍")
        self.trim_lock.setCheckable(True)
        self.trim_lock.clicked.connect(self._accept_trim)
        p.add_more(hint("也可以拖曳時間尺兩端的標記，或在時間尺上按右鍵"), *rows, line(whole, self.trim_lock), title="主片範圍")

        self.sw_remotion_renderer = _switch("使用 Remotion 商業排版", False, (
            "襯線字＋絲線音浪。開啟後主預覽畫布即刻切換為 Remotion 商業排版即時顯示，輸出時由本機 Remotion (Chromium/SVG/CSS3) 算圖"))
        self.sw_remotion_renderer.toggled.connect(redraw)
        self.cb_remotion_template = _combo(["✨ 奢華金框播放卡（動態字舞台＋滾動歌詞）", "🌸 全螢幕日系海報"])
        self.cb_remotion_template.currentIndexChanged.connect(redraw)
        self.cb_remotion_font = _combo(["日系商業明朝 (Shippori Mincho)", "古風書法文楷 (霞鶩文楷)"])
        self.cb_remotion_font.currentIndexChanged.connect(redraw)
        p.add_more(self.sw_remotion_renderer, stacked("模板", self.cb_remotion_template),
                   stacked("藝術字體", self.cb_remotion_font), title="Remotion")

        self.sw_snap = _switch("拖曳吸附中線", True, "拖曳元件靠近畫布中線 (±14px) 時自動吸附對齊")
        p.add_more(self.sw_snap, _button("重置主片位置", self.reset_all_positions, icon="reset"), title="預覽畫面拖曳")
        return p

    # ==================== lyrics ====================
    def _build_lyrics_panel(self):
        p = SelectionPanel()
        redraw = lambda *_: self.update_live_preview()
        self.cb_font_size = _combo(FONT_SIZES, "50 (標準)")
        self.cb_sub_effect = _combo(SUBTITLE_EFFECTS)
        self.cb_sub_backdrop = _combo(SUBTITLE_BACKDROPS)
        p.add(stacked("字級大小", self.cb_font_size), stacked("字幕動畫", self.cb_sub_effect), stacked("底框風格", self.cb_sub_backdrop))

        self.sw_glow = _switch("柔光發光", True)
        self.sw_kinetic_chorus = _switch("副歌字級放大", False, (
            "進入偵測到的副歌高能量段（或在歌詞句首手動加 [!]）時，自動觸發字體放大彈出與重拍微震"))
        self.sw_section_styles = _switch("段落動態風格", False, (
            "自動偵測口白（「…」）切為暖金電影對白、副歌自動升級掃光／跳字，主歌維持柔和敘事"))
        self.cb_bilingual_color = _combo(list(BILINGUAL_COLOR_KEY_TO_LABEL.values()))
        for cb in (self.cb_font_size, self.cb_sub_effect, self.cb_sub_backdrop, self.cb_bilingual_color):
            cb.currentTextChanged.connect(redraw)
        for s in (self.sw_glow, self.sw_kinetic_chorus, self.sw_section_styles):
            s.toggled.connect(redraw)
        p.add_more(self.sw_glow, self.sw_kinetic_chorus, self.sw_section_styles,
                   stacked("雙語譯文配色", self.cb_bilingual_color), title="效果")
        row, self.ent_font = self._make_file_row("留空用微軟正黑體", "字體檔 (*.ttf *.otf *.ttc)", self._on_font_selected,
                                                 clear_cb=self._clear_custom_font)
        self.ent_font.setToolTip("拖入或選擇 .ttf / .otf / .ttc，留空預設微軟正黑體")
        self.sw_serif_font = _switch("明朝／宋體襯線字風", False, (
            "開啟後，若未手動指定字體檔，自動套用系統內建思源宋體／游明朝等日系襯線字體"))
        self.sw_serif_font.toggled.connect(lambda: [self.preview_sub_cache.clear(), self.update_live_preview()])
        p.add_more(stacked("自訂字體檔", row), self.sw_serif_font, title="字體")
        self.cb_sub_x, self.cb_sub_y = self._offset(p, "水平位置", "垂直位置")
        return p

    def _offset(self, panel, *labels):
        """Exact positions for the wide video. Usually the thing is dragged in the picture instead."""
        boxes = []
        for _ in labels:
            cb = _combo(["-300px", "-200px", "-100px", "0 (預設)", "+100px", "+200px", "+300px"], "0 (預設)", "也可以直接在預覽畫面拖曳")
            cb.setEditable(True)
            cb.setCurrentText("0 (預設)")
            cb.currentTextChanged.connect(self._on_offset_ui_changed)
            boxes.append(cb)
        panel.add_more(line(*(stacked(label, cb) for label, cb in zip(labels, boxes))), wide_only=True)
        return boxes

    # ==================== music ====================
    def _build_music_panel(self):
        p = SelectionPanel()
        self.btn_sep_stems = _button("分離人聲與伴奏", self.start_separate_stems_action, (
            "使用本機 Demucs 分離人聲軌與背景伴奏軌（自動快取），分離後可各自調整音量與段落曲線"), "strong")
        self.lbl_stems_status = QLabel("未分離")
        self.lbl_stems_status.setStyleSheet(theme.text(theme.HINT))
        p.add(self.btn_sep_stems, self.lbl_stems_status)
        for key, title in (("vocal", "人聲音量"), ("inst", "伴奏音量")):
            level = _slider(-240, 120, 0)  # -24.0 ~ +12.0 dB (0.1 dB 精度)
            value = _value("0.0 dB")
            mute = QPushButton("靜音")
            mute.setCheckable(True)
            mute.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            for w in (level, mute):  # Need separated stems first.
                w.setEnabled(False)
            level.valueChanged.connect(self._on_mix_slider_changed)
            level.sliderReleased.connect(self._apply_audio_mix_to_preview)
            mute.toggled.connect(self._on_mix_mute_toggled)
            setattr(self, f"sl_mix_{key}", level)
            setattr(self, f"lbl_mix_{key}", value)
            setattr(self, f"btn_mute_{key}", mute)
            box = stacked(title, level, mute, value=value)
            p.add(box)

        row, self.ent_audio = self._make_file_row(
            "拖入或選擇音樂檔", "音訊或影片 (*.mp3 *.wav *.flac *.m4a *.mp4)", self._on_audio_selected)
        self.ent_audio.setToolTip("拖入或選擇 .mp3 / .wav / .flac / .mp4")
        self.btn_extend_audio = _button("延長結尾", self.open_audio_extend_dialog, (
            "結尾被 Suno 突兀截斷時，可再加入一段音檔無縫拼接延長（支援等功率交叉淡化、裁切與結尾淡出）"))
        p.add_more(stacked("主音樂", row), self.btn_extend_audio, title="音樂檔案")

        self.cb_ambient_preset = PlainComboBox()
        for key, title in AMBIENT_PRESETS:
            self.cb_ambient_preset.addItem(title, key)
        self.cb_ambient_preset.setToolTip("為整首歌疊加自然背景環境音（細雨、黑膠、粉紅／白噪音或自訂音檔），即時預覽與正式匯出同步混音")
        self.cb_ambient_preset.currentIndexChanged.connect(self._on_ambient_preset_changed)
        self.btn_pick_ambient = _button("選檔", self._pick_custom_ambient_file, (
            "匯入自訂背景環境音檔（.mp3 / .wav / .flac / .m4a / .ogg），將自動無縫循環對齊整首歌"))
        self.btn_pick_ambient.setVisible(False)
        self.sl_mix_ambient = _slider(-400, -40, -220, "調整背景環境音音量（建議 -26 dB ~ -18 dB 維持自然氛圍不搶人聲）")
        self.sl_mix_ambient.setEnabled(False)
        self.sl_mix_ambient.valueChanged.connect(self._on_ambient_slider_changed)
        self.sl_mix_ambient.sliderReleased.connect(self._apply_audio_mix_to_preview)
        self.lbl_mix_ambient = _value("-22.0 dB", theme.OK)
        self.sw_bg_video_audio = _switch("背景片原音", False, (
            "背景圖影為 MP4/MOV 等影片時，開啟此開關可保留背景影片原本的環境音並自動循環混入（預設靜音）"))
        self.sw_bg_video_audio.toggled.connect(self._on_bg_video_audio_toggled)
        self.sl_bg_video_audio = _slider(-300, 60, -120, "調整背景影片原音音量（建議 -18 dB ~ -8 dB 避免蓋過人聲）")
        self.sl_bg_video_audio.setEnabled(False)
        self.sl_bg_video_audio.valueChanged.connect(self._on_bg_video_audio_slider_changed)
        self.sl_bg_video_audio.sliderReleased.connect(self._apply_audio_mix_to_preview)
        self.lbl_bg_video_audio = _value("關閉")
        p.add_more(stacked("環境音", self.cb_ambient_preset, self.btn_pick_ambient),
                   stacked("環境音量", self.sl_mix_ambient, value=self.lbl_mix_ambient), self.sw_bg_video_audio,
                   stacked("背景片音量", self.sl_bg_video_audio, value=self.lbl_bg_video_audio), title="背景聲音")

        self.sw_vol_curve_edit = _switch("編輯音量曲線", False, "開啟後在底部音訊波形軌點一下新增音量節點、上下拖曳調 dB、右鍵或雙擊刪除節點")
        self.sw_vol_curve_edit.toggled.connect(self._on_vol_curve_edit_toggled)
        self.cb_vol_curve_track = _combo(["整體 (Master)", "人聲 (Vocals)", "伴奏 (Inst)"])
        self.cb_vol_curve_track.currentIndexChanged.connect(self._on_vol_curve_track_changed)
        self.lbl_vol_curve_hint = hint("波形軌點一下加節點 · 上下拖調 dB · 雙擊或右鍵刪節點")
        p.add_more(self.sw_vol_curve_edit, line(self.cb_vol_curve_track, _button("清空", self._clear_current_vol_curve)),
                   self.lbl_vol_curve_hint,
                   _button("重置混音", self._reset_all_audio_mix, "重設人聲／伴奏音量與所有時間軸音量曲線為 0 dB", icon="reset"),
                   title="音量曲線")
        return p

    # ==================== picture elements ====================
    def _build_cd_panel(self):
        p = SelectionPanel()
        self.cb_cd_size = _combo(list(CD_SIZE_MAP), "標準 (200px)")
        self.cb_cd_size.currentTextChanged.connect(self._on_cd_visual_changed)
        row, self.ent_cd_cover = self._make_file_row("留空自動取背景圖", "圖片 (*.jpg *.png *.jpeg *.webp)",
                                                     self._on_cd_cover_selected, clear_cb=self._clear_cd_cover)
        p.add(stacked("唱片尺寸", self.cb_cd_size), stacked("封面圖片", row))
        self.cb_cd_x, self.cb_cd_y = self._offset(p, "水平位置", "垂直位置")
        return p

    def _build_wave_panel(self):
        p = SelectionPanel()
        self.cb_wave_style = _combo(WAVE_STYLES)
        self.cb_wave_style.currentTextChanged.connect(lambda: self.update_live_preview())
        self.sl_wave_width = _slider(40, 100, 86, "調整極細紡錘白絲線的橫向長度與中間律動區寬度（40% ~ 100%）")
        self.lbl_wave_width_val = _value("86%")
        self.sl_wave_width.valueChanged.connect(
            lambda v: (self.lbl_wave_width_val.setText(f"{v}%"), self.update_live_preview()))
        p.add(stacked("聲浪樣式", self.cb_wave_style), stacked("寬度（白絲線長度）", self.sl_wave_width, value=self.lbl_wave_width_val))
        self.cb_wave_y, = self._offset(p, "垂直位置")
        return p

    def _build_progress_panel(self):
        p = SelectionPanel()
        self._progress_twins = {"main": _twin("顯示進度條", self.sw_pb), "short": _twin("顯示進度條", self.sw_short_pb)}
        p.add(*self._progress_twins.values())
        self.cb_pb_x, self.cb_pb_y = self._offset(p, "水平位置", "垂直位置")
        return p

    def _build_particles_panel(self):
        p = SelectionPanel()
        self.cb_particle_style = _combo(PARTICLE_STYLES, "無粒子", "於背景上疊加隨重拍加速與發光的飄雪、火星、櫻花花瓣或電影光斑（支援 6 核平行無縫渲染）")
        self.cb_particle_style.currentTextChanged.connect(lambda: self.update_live_preview())
        p.add(stacked("粒子樣式", self.cb_particle_style))
        return p

    def _build_title_panel(self):
        p = SelectionPanel()
        fields = []
        for text in ("選填（或於歌名加 || 分隔）", "留空不顯示", "留空不顯示"):
            field = QLineEdit("")
            field.setPlaceholderText(text)
            field.textChanged.connect(lambda: self.update_live_preview())
            fields.append(field)
        self.ent_poster_subtitle, self.ent_poster_brand_left, self.ent_poster_brand_right = fields
        p.add(stacked("歌名下方副標", self.ent_poster_subtitle))
        p.add_more(stacked("左上直排品牌", self.ent_poster_brand_left), stacked("右上橫排外文", self.ent_poster_brand_right))
        return p

    def _build_logo_panel(self):
        p = SelectionPanel()
        row, self.ent_watermark = self._make_file_row("推薦透明背景 PNG", "圖片檔 (*.png *.webp *.jpg *.jpeg)",
                                                      self._on_watermark_selected, clear_cb=self._clear_watermark)
        self.sl_wm_size, self.lbl_wm_size_val = _slider(6, 28, 12), _value("12%")
        self.sl_wm_opacity, self.lbl_wm_opacity_val = _slider(15, 100, 75), _value("75%")
        for s in (self.sl_wm_size, self.sl_wm_opacity):
            s.valueChanged.connect(self._on_watermark_param_changed)
        p.add(stacked("Logo 圖片", row), stacked("尺寸比例", self.sl_wm_size, value=self.lbl_wm_size_val),
              stacked("透明度", self.sl_wm_opacity, value=self.lbl_wm_opacity_val))
        p.add_more(_button("重置位置", self._reset_watermark_offset, icon="reset"))
        return p

    def _build_ending_panel(self):
        p = SelectionPanel()
        for key, title in (("intro", "片頭"), ("outro", "片尾")):
            def chosen(path, key=key, title=title):
                getattr(self, f"ent_{key}_video").setText(path)
                self._set_status(f"已指定固定{title}：{os.path.basename(path)}", theme.OK)

            def cleared(key=key, title=title):
                getattr(self, f"ent_{key}_video").clear()
                self._set_status(f"已清除固定{title}影片", theme.TEXT_2)
            row, field = self._make_file_row("留空不拼接", "影片檔 (*.mp4 *.mov *.mkv *.webm *.avi)", chosen, clear_cb=cleared)
            field.setToolTip(f"固定頻道{title}影片 (.mp4/.mov)，只接在主片")
            setattr(self, f"ent_{key}_video", field)
            p.add(stacked(f"固定{title}影片（僅主片）", row))
        self.cb_ending_effect = _combo(ENDING_EFFECTS, tip=(
            "於影片最後 0.45s (CRT) 或 0.60s (漩渦) 收束至純黑，並自動讓主音樂最後 0.5s 平滑淡出避讓"))
        self.cb_ending_effect.currentTextChanged.connect(lambda txt: self._on_ending_effect_changed(txt, source="main"))
        p.add(stacked("片尾收束特效", self.cb_ending_effect))
        self.sw_ending_sfx = _switch("片尾音效", True, (
            "於收束特效起始點精準混入音效；下方留空時自動套用內建 CRT 放電／漩渦吸音合成音效"))
        row, self.ent_ending_sfx = self._make_file_row("留空用內建音效", "音訊檔 (*.wav *.mp3 *.m4a *.ogg *.flac)",
                                                       self._on_ending_sfx_selected, clear_cb=self._clear_ending_sfx)
        self.sw_end_black_tail = _switch("16:9 留 2.5s 黑屏", False, (
            "僅套用於 16:9 橫式長片：收束黑屏後保留 2.5 秒純黑供 YouTube 掛載片尾資訊卡（9:16 短片自動略過）"))
        p.add_more(self.sw_ending_sfx, stacked("自訂片尾音效檔", row), self.sw_end_black_tail)
        return p

    # ==================== cinematic opener ====================
    def _build_prelude_panel(self):
        from core.cinematic.jobs import STYLES
        from core.cinematic.palette import COLOURS
        from core.cinematic.weather import WEATHER
        p = SelectionPanel()
        self.cb_prelude_style = PlainComboBox()
        self.cb_prelude_style.setAccessibleName("前奏動畫風格")
        for key, title in STYLES.items():
            self.cb_prelude_style.addItem(title, key)
        self.cb_prelude_colour, self.cb_prelude_weather = PlainComboBox(), PlainComboBox()
        for box, name, choices in ((self.cb_prelude_colour, "前奏配色", COLOURS),
                                   (self.cb_prelude_weather, "前奏天氣效果", WEATHER)):
            box.setAccessibleName(name)
            for key, title in choices.items():
                box.addItem(title, key)
        self.cb_prelude_weather.setToolTip("飄在前奏畫面最前面，開頭漸入，回到 MV 前淡出")
        self.ent_prelude = QLineEdit()
        self.ent_prelude.setClearButtonEnabled(True)
        self.ent_prelude.setPlaceholderText("留空自動取圖")
        self.ent_prelude.setToolTip("留空用歌曲旁的「圖片」資料夾或現有分鏡圖")

        def choose_prelude():
            folder = QFileDialog.getExistingDirectory(self, "選擇前奏圖片資料夾", self.ent_prelude.text())
            if folder:
                self.ent_prelude.setText(folder)
                self.sw_prelude.setChecked(True)

        def edit_subjects():
            from core.cinematic.prelude import images_for
            from studio.subject_dialog import SubjectDialog
            cfg = self._prelude_settings()
            cfg["storyboard_items"] = [s for s in self.storyboard_items if not s.get("fill")]
            cfg["storyboard_paths"] = list(self.storyboard_paths)
            try:
                paths = images_for(cfg, self.ent_audio.text().strip(), self.ent_visual.text().strip())
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "主角位置", str(exc))
                return
            dialog = SubjectDialog(self, paths, self.prelude_marks)
            if dialog.exec() and dialog.marks != self.prelude_marks:
                self._push_undo_snapshot("主角位置")
                self.prelude_marks = dialog.marks
                self._refresh_prelude()
                self._set_status("已更新主角位置，前奏預覽會重新製作。", theme.OK)
        self.ent_prelude_credit = QLineEdit()
        self.ent_prelude_credit.setMaxLength(60)
        self.ent_prelude_credit.setClearButtonEnabled(True)
        self.ent_prelude_credit.setPlaceholderText("例如：演唱 歌手名　詞曲 作者名")
        self.prelude_marks = {}
        self.btn_prelude_subjects = _button("查看與修正", edit_subjects)
        self.prelude_recommendation = QLabel()
        self.prelude_recommendation.setWordWrap(True)
        self.prelude_recommendation.setObjectName("Notice")
        self.prelude_recommendation.setToolTip("經典最多 20 張，OP1、OP2 最多 23 張。建議不會更改選圖或分鏡。")
        self.prelude_tip = hint()
        self.prelude_state = hint()
        self.prelude_state.hide()
        p.add(hint("在左側「元素」開啟。只覆蓋主片開頭，保留原曲和分鏡時間，啟用後不另拼固定片頭。"),
              stacked("動畫風格", self.cb_prelude_style),
              stacked("配色", self.cb_prelude_colour), stacked("天氣效果", self.cb_prelude_weather),
              stacked("圖片資料夾", self.ent_prelude, _button("選擇", choose_prelude)),
              stacked("主角位置", self.btn_prelude_subjects), self.prelude_recommendation, self.prelude_tip, self.prelude_state)

        self.sp_prelude_gap = QDoubleSpinBox()
        self.sp_prelude_gap.setRange(0.0, 60.0)
        self.sp_prelude_gap.setDecimals(2)
        self.sp_prelude_gap.setSingleStep(0.25)
        self.sp_prelude_gap.setValue(1.0)
        self.sp_prelude_gap.setSuffix(" 秒")

        def reset_prelude_start():
            self.ent_main_trim_start.setText("00:00.0")
            self._accept_trim()
        self.prelude_start_zero = _button("從歌曲開頭播放", reset_prelude_start, "主片起點改回 0 秒，保留結尾裁切")
        p.add_more(stacked("歌名下的小字", self.ent_prelude_credit),
                   stacked("首句歌詞前，先回到 MV", self.sp_prelude_gap), self.prelude_start_zero)

        def refresh_prelude(*_):
            from core.cinematic.prelude import first_lyric_time, frames_before_lyrics, recommended_images
            subs = self.parse_lyrics_text(self.txt_lyrics.toPlainText())
            first = first_lyric_time(subs)
            start, end = self._get_main_trim_range() if hasattr(self, "ent_main_trim_start") else (0., None)
            fps = parse_fps_value(self.cb_fps.currentText(), 30) if hasattr(self, "cb_fps") else 30
            gap = self.sp_prelude_gap.value()
            frames = frames_before_lyrics(subs, gap, fps, start, end)
            self.prelude_start_zero.setVisible(start > 0 and self.sw_prelude.isChecked())
            if start > 0:
                self.prelude_start_zero.setEnabled(not self.trim_lock.isChecked())
            note = f"主片從第 {start:g} 秒開始。 " if start > 0 else ""
            if first is None:
                label = "推薦張數待計算"
                detail = "請匯入帶時間碼的歌詞，或先完成歌詞對齊。"
            elif not frames:
                label = "無可用前奏 · 不需準備圖片"
                detail = f"首句在第 {first:.2f} 秒。請檢查主片範圍及預留間隔。"
            else:
                n = recommended_images(frames, fps)
                label = f"推薦準備 {n} 張圖片"
                detail = f"首句在第 {first:.2f} 秒，扣除 {gap:g} 秒間隔後，前奏約 {first-start-gap:.2f} 秒。"
            style = self.cb_prelude_style.currentData()
            self.btn_prelude_subjects.setText(
                f"查看與修正（手動 {len(self.prelude_marks)} 張）" if self.prelude_marks else "查看與修正")
            self.ent_prelude_credit.setEnabled(style == "quiet")
            self.ent_prelude_credit.setToolTip(
                "可以寫歌手、詞曲或製作名單，留空就不顯示" if style == "quiet" else "只有「安靜」風格會顯示這行字")
            self.cb_prelude_colour.setToolTip(
                ("歌名帶一點圖片的主色" if style == "quiet" else "把風格原本的紅色換成圖片的主色")
                + "。圖片接近黑白時沿用原色")
            self.btn_prelude_subjects.setEnabled(style != "classic")
            self.btn_prelude_subjects.setToolTip(
                "看每張圖的鏡頭對準哪裡，並可用滑鼠點選修正" if style != "classic" else "「經典」是整頁漫畫，沒有對準主角的鏡頭")
            if style in ("op1", "op2"):
                if frames:
                    label += "（最多 23 張）"
                effect = "電影運鏡、刀光與立體歌名" if style == "op1" else "赤黑漫畫分格、逐字出場"
                detail = effect + "。輸出時自動依原曲鼓點卡拍，節拍不明顯時沿用原節奏。最後回到第一張圖。\n" + detail
            elif style == "quiet":
                if frames:
                    from core.cinematic.quiet import plan
                    label = f"會用到 {len(set(plan(frames / fps, 20)[1]))} 張圖片"
                detail = "慢鏡頭和細字歌名，適合抒情歌。最後停在第一張圖，再慢慢融入 MV。\n" + detail
            else:
                detail = "翻頁對準原曲的拍子，歌名落在最強的一拍。節拍不明顯時沿用原節奏。\n" + detail
            self.prelude_recommendation.setText(label)
            self.prelude_tip.setText(note + detail)
        self.sw_prelude.toggled.connect(refresh_prelude)
        self.cb_prelude_style.currentIndexChanged.connect(refresh_prelude)
        self.sp_prelude_gap.valueChanged.connect(refresh_prelude)
        self.txt_lyrics.textChanged.connect(refresh_prelude)
        self._refresh_prelude = refresh_prelude
        refresh_prelude()
        return p
