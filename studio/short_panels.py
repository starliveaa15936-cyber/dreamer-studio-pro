# -*- coding: utf-8 -*-
"""The settings the vertical short keeps for itself. They never change the wide video.

Each selection that differs in the short has its own panel here; the rest is shared with the wide video.
"""

import os

from PyQt6.QtWidgets import QFileDialog, QLabel, QLineEdit, QVBoxLayout, QWidget

import ui_theme as theme
from core.config import normalize_aspect_key
from mv_renderer import SHORT_CTA_STYLES, SHORT_CTA_TIMINGS, SUBTITLE_BACKDROPS, WAVE_STYLES
from studio.settings_panels import _button, _combo, _slider, _switch, _twin, _value
from studio.workspace import SelectionPanel, hint, stacked


class ShortPanels:
    """Mixin for the main window."""

    def _redraw_short(self, *_):
        if self.preview_mode == "short":
            self.update_live_preview()

    def _redraw_cta(self, *_):
        """A wide video set to 9:16 shows the guide as well."""
        if self.preview_mode == "short" or normalize_aspect_key(self.cb_aspect.currentText()) == "9:16":
            self.update_live_preview()

    def _build_short_switches(self):
        """These are shown in the element list."""
        self.sw_short_cd = _switch("黑膠 CD", True)
        self.sw_short_wave = _switch("動態聲浪", True)
        self.sw_short_pb = _switch("進度條", True)
        for s in (self.sw_short_cd, self.sw_short_wave, self.sw_short_pb):
            s.toggled.connect(self._redraw_short)
        self.sw_short_cta = _switch("按讚＋訂閱引導", False, (
            "對應 YouTube Shorts 手機版按鈕位置：右側「按讚 »」指原生讚鈕、左下「訂閱頻道 ⌄」指左下訂閱鈕，兩者皆可獨立拖曳"))
        self.sw_short_cta.toggled.connect(self._redraw_cta)

    # ==================== whole short ====================
    def _build_short_video_panel(self):
        p = SelectionPanel()
        self.lbl_short_first = hint("這裡是第 1 支短片，其他幾支在「進階設定」裡。")
        self.lbl_short_first.hide()
        p.add(self.lbl_short_first)
        for key, title, start in (("start", "起點", "00:30.0"), ("end", "終點", "01:00.0")):
            field = QLineEdit(start)
            field.setToolTip("也可以拖曳時間軸上的短片範圍")
            field.textChanged.connect(lambda: self._refresh_dual_short_ui())
            setattr(self, f"ent_short_{key}", field)
            p.add(stacked(title, field, _button("設為目前時間", lambda k=key: self._set_short_boundary(k))))
        lengths = [_button(str(sec), lambda s=sec: self._set_short_duration_from_start(s), f"從起點算 {sec} 秒")
                   for sec in (15, 30, 45, 60)]
        for b in lengths:
            b.setAccessibleName(b.toolTip())
        self.lbl_short_summary = QLabel("切片長度：30.0 秒")
        self.lbl_short_summary.setStyleSheet(theme.text(theme.OK, bold=True))
        self.lbl_short_summary.setWordWrap(True)
        self.btn_short_chorus = _button("自動抓副歌", lambda: self.auto_select_short_chorus_range(quiet=False), (
            "自動抓第一段副歌前 1 秒開始、長度 30～45 秒，並對齊到重拍"), "strong")
        p.add(stacked("長度（秒）", *lengths), self.lbl_short_summary, self.btn_short_chorus)

        row, self.ent_short_visual = self._make_file_row(
            "留空自動裁切主背景", "影片或圖片 (*.mp4 *.mov *.avi *.mkv *.jpg *.png *.jpeg *.webp)",
            self._on_short_visual_selected, clear_cb=self._clear_short_visual)
        self.ent_short_visual.setToolTip("拖入或選擇直版 .mp4 / .jpg / .png")
        self.cb_short_platform = _combo(["YouTube Shorts", "TikTok", "IG Reels"])
        self.cb_short_platform.currentTextChanged.connect(lambda t: self.canvas.set_short_platform(t))
        self.sw_short_yt_guide = _switch("在預覽顯示安全區", False, "顯示平台按鈕會蓋住的範圍，只供參考，不會輸出到影片")
        self.sw_short_yt_guide.toggled.connect(lambda on: self.canvas.set_yt_shorts_guide(on))
        p.add(stacked("直版圖片或影片", row), stacked("平台安全區", self.cb_short_platform), self.sw_short_yt_guide)

        self.sw_short_loop = _switch("循環試聽這一段", True, "看短片預覽時，自動循環播放起點到終點")
        self.sw_short_fade = _switch("頭尾 0.8 秒淡入淡出", True, "短片開頭與結尾的聲音和畫面淡入淡出")
        p.add_more(self.sw_short_loop, self.sw_short_fade, title="播放")

        self.lbl_multi_shorts = hint("目前輸出 1 支短片。")
        self.btn_add_extra_short = _button("新增第 2 支短片", self._add_new_extra_short_timeline, (
            "最多共 5 支，每支有自己的時間範圍與背景，也可以在時間軸上拖曳"))
        self.btn_clear_extra_shorts = _button("只留第 1 支", self._clear_multi_shorts, "移除第 2 支以後的短片")
        self.btn_clear_extra_shorts.hide()
        self.extra_shorts_container = QWidget()
        self.extra_shorts_layout = QVBoxLayout(self.extra_shorts_container)
        self.extra_shorts_layout.setContentsMargins(0, 0, 0, 0)
        self.extra_shorts_layout.setSpacing(8)
        p.add_more(self.lbl_multi_shorts, self.extra_shorts_container, self.btn_add_extra_short,
                   _button("加入目前的起訖範圍", self._add_current_range_to_multi_shorts, "用上方的起點與終點再加一支短片"),
                   _button("自動抓 2～3 段精華", self._auto_detect_multi_shorts, "依副歌自動排好幾支短片，會取代現在的範圍"),
                   self.btn_clear_extra_shorts, title="多支短片")

        self.sw_short_remotion = _switch("使用 Remotion 商業排版", False, (
            "開啟後直接在短片預覽顯示（16:9 圓角封面＋動態字舞台＋滾動歌詞），不影響橫式主片"))

        def remotion_toggled(on):
            if on and not self._suppress_ui_events and self.preview_mode != "short":
                self.set_preview_mode("short")
            else:
                self.update_live_preview()
        self.sw_short_remotion.toggled.connect(remotion_toggled)
        self.cb_short_remotion_template = _combo(["✨ 奢華金框播放卡（16:9 圓角卡＋動態字舞台＋滾動歌詞）", "🌸 全螢幕日系海報"])
        self.cb_short_remotion_font = _combo(["日系商業明朝 (Shippori Mincho)", "古風書法文楷 (霞鶩文楷)"])
        for cb in (self.cb_short_remotion_template, self.cb_short_remotion_font):
            cb.currentIndexChanged.connect(self._redraw_short)
        self.lbl_short_remotion_blur = _value("18 px")
        self.sl_short_remotion_blur = _slider(0, 50, 18, "商業排版背景的模糊強度（0 = 不模糊，預設 18 px）")
        self.sl_short_remotion_blur.valueChanged.connect(
            lambda v: (self.lbl_short_remotion_blur.setText(f"{v} px"), self._redraw_short()))
        p.add_more(self.sw_short_remotion, stacked("模板", self.cb_short_remotion_template),
                   stacked("藝術字體", self.cb_short_remotion_font),
                   stacked("背景模糊度", self.sl_short_remotion_blur, value=self.lbl_short_remotion_blur), title="Remotion")

        rows = []
        for name, title, example, tip in (
            ("ent_short_brand_left", "左上角標籤", "留空自動顯示 BPM", "例如：國風搖滾 || 140 BPM（|| 前後為主標與副標）"),
            ("ent_short_brand_right", "右上角頻道文字", "留空沿用橫式主片", "支援 主標||副標，可搭配下方 Logo 一起顯示"),
            ("ent_short_subtitle", "歌名下方副標", "留空自動顯示", "留空時顯示：頻道名 • 曲風標籤"),
            ("ent_short_brand_logo", "右上角 Logo", "推薦透明背景 PNG", "自動等比縮放，顯示於短片右上角"),
        ):
            field = QLineEdit("")
            field.setPlaceholderText(example)
            field.setToolTip(tip)
            field.textChanged.connect(self._redraw_short)
            setattr(self, name, field)
            extra = ()
            if name == "ent_short_brand_logo":
                clear = theme.icon_only(_button("", field.clear), "close", "清除 Logo", size=14)
                clear.setFixedSize(theme.CONTROL_H, theme.CONTROL_H)
                extra = (_button("瀏覽", self._pick_short_brand_logo), clear)
            rows.append(stacked(title, field, *extra))
        p.add_more(*rows, title="品牌字與 Logo")
        p.add_more(_button("重置短片位置", self.reset_short_positions, "把短片裡拖曳過的元件放回預設位置", icon="reset"),
                   title="預覽畫面拖曳")
        return p

    def _pick_short_brand_logo(self):
        start = os.path.dirname(self.ent_short_brand_logo.text().strip()) or self.last_dir
        path, _ = QFileDialog.getOpenFileName(self, "選擇右上角頻道 Logo 圖片", start,
                                              "圖片檔案 (*.png *.webp *.jpg *.jpeg *.bmp);;所有檔案 (*.*)")
        if path:
            self.last_dir = os.path.dirname(path)
            self.ent_short_brand_logo.setText(path)

    # ==================== parts of the short ====================
    def _build_short_lyrics_panel(self):
        p = SelectionPanel()
        self.cb_short_fsize = _combo(["42 (適中)", "50 (標準)", "56 (大)", "64 (特大)"], "56 (大)")
        self.cb_short_backdrop = _combo(SUBTITLE_BACKDROPS, "微霧膠囊底框")
        for cb in (self.cb_short_fsize, self.cb_short_backdrop):
            cb.currentTextChanged.connect(self._redraw_short)
        p.add(stacked("字級大小", self.cb_short_fsize), stacked("底框風格", self.cb_short_backdrop),
              hint("字幕動畫、字體和譯文配色跟橫式主片共用，請切到「橫式主片」調整。"))
        return p

    def _build_short_wave_panel(self):
        p = SelectionPanel()
        self.cb_short_wave_style = _combo(["跟隨主片樣式"] + list(WAVE_STYLES), "跟隨主片樣式", (
            "可單獨為短片指定聲浪樣式（不受主片與切換風格影響），或維持「跟隨主片樣式」"))
        self.cb_short_wave_style.currentTextChanged.connect(self._redraw_short)
        self.lbl_short_wave_y = _value("0 px")
        self.sl_short_wave_y = _slider(-650, 550, 0, "也可以直接在預覽畫面上下拖曳聲浪")
        self.sl_short_wave_y.valueChanged.connect(self._on_short_wave_slider_changed)
        p.add(stacked("聲浪樣式", self.cb_short_wave_style),
              stacked("上下位置", self.sl_short_wave_y, value=self.lbl_short_wave_y))
        return p

    def _build_short_title_panel(self):
        p = SelectionPanel()
        self.lbl_short_intro_y = _value("0 px")
        self.sl_short_intro_y = _slider(-380, 960, 0, "往左移上、往右移下；也可以直接在預覽畫面拖曳")
        self.sl_short_intro_y.valueChanged.connect(self._on_short_intro_slider_changed)
        p.add(stacked("開場歌名上下位置", self.sl_short_intro_y, value=self.lbl_short_intro_y),
              hint("短片的副標與品牌字在「整支短片」的進階設定裡。"))
        return p

    def _build_cta_panel(self):
        p = SelectionPanel()
        self.cb_short_cta_style = _combo(SHORT_CTA_STYLES, "🔴 YouTube 經典紅白")
        self.cb_short_cta_timing = _combo(SHORT_CTA_TIMINGS, "僅在結尾提示 (最後 4 秒)", (
            "結尾 4 秒提示在暫停預覽時仍會顯示方便拖曳排版，按下播放或輸出影片時依實際時機平滑滑入"))
        p.add(_twin("顯示按讚訂閱引導", self.sw_short_cta))
        for title, cb in (("引導視覺風格", self.cb_short_cta_style), ("引導出現時機", self.cb_short_cta_timing)):
            cb.currentTextChanged.connect(self._redraw_cta)
            cb.setEnabled(self.sw_short_cta.isChecked())
            self.sw_short_cta.toggled.connect(cb.setEnabled)
            p.add(stacked(title, cb))
        return p
