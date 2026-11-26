import json
import multiprocessing
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageTk

# 自動載入 FFmpeg
try:
    import imageio_ffmpeg
    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
    os.environ["IMAGEIO_FFMPEG_EXE"] = ffmpeg_path
except Exception:
    pass

try:
    from moviepy.editor import AudioFileClip, VideoClip, VideoFileClip
except ModuleNotFoundError:
    from moviepy import AudioFileClip, VideoClip, VideoFileClip

try:
    import proglog
    BASE_LOGGER = proglog.ProgressBarLogger
except ImportError:
    BASE_LOGGER = object

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False

try:
    import lyrics_aligner
    HAS_ALIGNER = True
except Exception:
    lyrics_aligner = None
    HAS_ALIGNER = False

from mv_renderer import (
    ASPECT_PRESETS,
    BUILT_IN_PRESETS,
    CD_SIZE_MAP,
    COLOR_MAP,
    COLOR_THEMES,
    SUBTITLE_BACKDROPS,
    SUBTITLE_EFFECTS,
    WAVE_STYLES,
    AudioPreviewPlayer,
    PeakHoldTracker,
    SubtitleLayerCache,
    apply_background_treatment,
    build_atmosphere_overlay,
    build_vinyl_cd_assets,
    compute_log_spectrum,
    cover_resize,
    create_default_studio_backdrop,
    draw_cd_on_overlay,
    draw_progress_bar_on_overlay,
    draw_subtitle_on_overlay,
    draw_waveform_on_overlay,
    get_canvas_size,
    get_default_layout_positions,
    get_theme_colors,
    load_font,
)


CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dreamer_config.json")
SESSION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dreamer_session.json")


class GuiLogger(BASE_LOGGER):
    def __init__(self, callback):
        super().__init__()
        self.gui_callback = callback

    def callback(self, **changes):
        for _, v in self.state.get("bars", {}).items():
            total = v.get("total", 0)
            index = v.get("index", 0)
            if total > 0:
                pct = (index / total) * 100
                self.gui_callback(index, total, pct)


class MusicVideoMakerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Dreamer Studio Pro — AI 音樂歌詞 MV 工作室")
        self.root.overrideredirect(True)

        # Obsidian Studio 深空曜石色系
        self.COLOR_BG = "#090B12"
        self.COLOR_HEADER = "#10131F"
        self.COLOR_SURFACE = "#131726"
        self.COLOR_CARD = "#161B2B"
        self.COLOR_CARD_ALT = "#1B2135"
        self.COLOR_CARD_BORDER = "#262E47"
        self.COLOR_INPUT = "#0C0F1A"
        self.COLOR_TEXT_MAIN = "#F8FAFC"
        self.COLOR_TEXT_SUB = "#CBD5E1"
        self.COLOR_TEXT_MUTED = "#8B95B8"
        self.COLOR_PRIMARY = "#6366F1"
        self.COLOR_PRIMARY_HOVER = "#4F46E5"
        self.COLOR_ACCENT = "#10B981"
        self.COLOR_ACCENT_HOVER = "#059669"
        self.COLOR_WARN = "#F59E0B"
        self.COLOR_DANGER = "#EF4444"
        self.COLOR_BTN_SEC = "#232A40"
        self.COLOR_BTN_SEC_HOVER = "#303A59"

        self.root.configure(bg=self.COLOR_BG)
        # 讓 Combobox 下拉選單也完全融入深色主題
        self.root.option_add("*TCombobox*Listbox.background", self.COLOR_SURFACE)
        self.root.option_add("*TCombobox*Listbox.foreground", self.COLOR_TEXT_MAIN)
        self.root.option_add("*TCombobox*Listbox.selectBackground", self.COLOR_PRIMARY)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        self.root.option_add("*TCombobox*Listbox.font", ("Microsoft JhengHei UI", 9))

        # 寬螢幕自適應置中（在 1920x1080 下為舒適 1380x880，免捲動）
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.win_width = min(1380, max(1080, screen_width - 80))
        self.win_height = min(880, max(720, screen_height - 80))
        x = (screen_width // 2) - (self.win_width // 2)
        y = (screen_height // 2) - (self.win_height // 2) - 10
        self.root.geometry(f"{self.win_width}x{self.win_height}+{max(0, x)}+{max(0, y)}")

        self.is_maximized = False
        self.prev_geometry = f"{self.win_width}x{self.win_height}+{max(0, x)}+{max(0, y)}"
        self._resize_start = None

        # ==================== 狀態變數 ====================
        self.audio_path = tk.StringVar()
        self.visual_path = tk.StringVar()
        self.cd_cover_path = tk.StringVar()
        self.song_title = tk.StringVar()

        # 視覺與風格
        self.aspect_ratio = tk.StringVar(value="16:9 橫式 (1920x1080)")
        self.wave_style = tk.StringVar(value="對稱霓虹光柱")
        self.wave_color = tk.StringVar(value="賽博藍粉")
        self.font_size = tk.StringVar(value="50 (標準)")
        self.custom_font_path = tk.StringVar()
        self.subtitle_effect = tk.StringVar(value="卡拉OK 逐字掃光")
        self.sub_backdrop = tk.StringVar(value="無底框 (純淨柔光)")
        self.enable_glow = tk.BooleanVar(value=True)
        self.enable_gpu = tk.BooleanVar(value=True)
        self.output_fps = tk.StringVar(value="30fps (推薦)")
        self.quality_mode = tk.StringVar(value="高畫質 (小檔清晰)")

        # 背景氛圍控制（新增）
        self.bg_dim = tk.IntVar(value=20)
        self.bg_blur = tk.IntVar(value=0)
        self.enable_vignette = tk.BooleanVar(value=True)
        self.enable_scrim = tk.BooleanVar(value=True)

        # CD 模組
        self.enable_cd = tk.BooleanVar(value=True)
        self.cd_size_label = tk.StringVar(value="標準 (200px)")
        self.cd_offset_x_val = 0
        self.cd_offset_y_val = 0
        self.cd_offset_x = tk.StringVar(value="0 (預設)")
        self.cd_offset_y = tk.StringVar(value="0 (預設)")

        # 聲浪模組
        self.enable_wave = tk.BooleanVar(value=True)
        self.wave_offset_y_val = 0
        self.wave_offset_y = tk.StringVar(value="0 (預設)")

        # 進度條模組
        self.enable_pb = tk.BooleanVar(value=True)
        self.pb_offset_x_val = 0
        self.pb_offset_y_val = 0
        self.pb_offset_x = tk.StringVar(value="0 (預設)")
        self.pb_offset_y = tk.StringVar(value="0 (預設)")

        # 字幕位置與吸附對齊
        self.sub_offset_x_val = 0
        self.sub_offset_y_val = 0
        self.sub_offset_x = tk.StringVar(value="0 (預設)")
        self.sub_offset_y = tk.StringVar(value="0 (預設)")
        self.enable_snap = tk.BooleanVar(value=True)
        self.last_sub_bbox = None
        self.last_cd_bbox = None
        self.last_pb_bbox = None
        self.snap_guide_v = False
        self.snap_guide_h = False

        # 短影音切片 & 雙重輸出變數（含獨立 9:16 座標與音畫淡入淡出）
        self.enable_dual_short = tk.BooleanVar(value=False)
        self.short_visual_path = tk.StringVar()
        self.short_start_str = tk.StringVar(value="00:30.0")
        self.short_end_str = tk.StringVar(value="01:00.0")
        self.short_font_size = tk.StringVar(value="56 (大)")
        self.short_sub_backdrop = tk.StringVar(value="微霧膠囊底框")
        self.short_enable_cd = tk.BooleanVar(value=True)
        self.short_enable_wave = tk.BooleanVar(value=True)
        self.short_enable_pb = tk.BooleanVar(value=True)
        self.short_enable_fade = tk.BooleanVar(value=True)
        self.short_loop_preview = tk.BooleanVar(value=True)
        self.short_cd_offset_x_val = 0
        self.short_cd_offset_y_val = 0
        self.short_pb_offset_x_val = 0
        self.short_pb_offset_y_val = 0
        self.short_sub_offset_x_val = 0
        self.short_sub_offset_y_val = 0
        self.short_wave_offset_y_val = 0
        self.preview_mode = "main"  # "main" 或 "short"（即時切換預覽直式切片）
        self.cached_short_bg_raw = None
        self.cached_short_bg_size = None
        # 動態背景影片預覽器（讓 .mp4 背景在預覽播放時也能跟著動！）
        self._preview_vid_clip = None
        self._preview_vid_path = None
        self._preview_vid_dur = 1.0
        self._preview_vid_last_bucket = -1
        self._preview_vid_frame_rgba = None

        # AI 對齊設定
        self.align_model = tk.StringVar(value="small (推薦)")
        self.align_lang = tk.StringVar(value="自動偵測")
        self.align_voice_filter = tk.BooleanVar(value=True)
        self.align_vocal_sep = tk.BooleanVar(value=False)
        self.aligned_lines_cache = []
        self.is_aligning = False
        self.is_rendering = False
        self.cancel_render_event = threading.Event()
        self.cancel_align_event = threading.Event()
        self.last_highlighted_line = None

        # 拖曳與預覽快取（獨立低解析度預覽快取 → 25fps 極速影音同步！）
        self.dragging_target = None
        self.hover_target = None
        self.drag_start_x = 0
        self.drag_start_y = 0
        self.preview_disp_w = 588
        self.preview_disp_h = 330
        self.preview_pad_x = 0
        self.preview_pad_y = 0

        self.audio_duration = 0.0
        self.preview_time = tk.DoubleVar(value=0.0)
        self.cached_audio_data = None
        self.cached_wave_envelope = None
        self.cached_sr = 22050
        self.cached_bg_raw = None
        self.cached_bg_size = None
        self.cached_bg_treated_key = None
        self.cached_bg_treated_prev = None
        self.cached_default_bg = None
        self.cached_default_bg_size = None
        self.cached_atmo_key = None
        self.cached_atmo_overlay = None
        self.cached_cd_key = None
        self.cached_cd_assets = None
        self._font_cache = {}
        self._cached_subs_text = None
        self._cached_subs_cache_id = None
        self._cached_subs = []
        self._cached_word_map = {}
        self.preview_sub_cache = SubtitleLayerCache(max_items=32)
        self.preview_peak_tracker = PeakHoldTracker(72)
        self.audio_player = AudioPreviewPlayer()
        self._play_loop_id = None
        self._preview_debounce_id = None

        desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop")
        self.output_dir = tk.StringVar(value=desktop_dir)
        self.preview_image_tk = None

        # 分頁狀態
        self.active_tab = "studio"
        self.tab_frames = {}
        self.tab_buttons = {}

        self.setup_custom_title_bar()
        self.setup_styles()
        self.setup_ui()
        self.load_last_config()
        self.load_session_state()
        self._refresh_color_swatch()

        # 全域快捷鍵
        self.root.bind("<space>", self.on_space_key)
        self.root.bind("<F2>", self.on_f2_key)
        self.root.bind("<Left>", lambda e: self.on_arrow_seek(e, -2.0))
        self.root.bind("<Right>", lambda e: self.on_arrow_seek(e, 2.0))
        self.root.protocol("WM_DELETE_WINDOW", self.on_app_close)

        # 啟動即顯示精緻預覽畫面與波形軌道
        self.root.after(80, self._initial_render)

    def _initial_render(self):
        self._refresh_dual_short_ui()
        self.redraw_scrubber()
        self.update_live_preview()

    def on_app_close(self):
        self.cancel_render_event.set()
        self.cancel_align_event.set()
        self.stop_preview_playback()
        self._close_preview_video()
        self.audio_player.cleanup()
        self.save_last_config()
        self.save_session_state()
        self.root.destroy()

    def _close_preview_video(self):
        if self._preview_vid_clip is not None:
            try:
                self._preview_vid_clip.close()
            except Exception:
                pass
            self._preview_vid_clip = None
        self._preview_vid_path = None
        self._preview_vid_last_bucket = -1
        self._preview_vid_frame_rgba = None

    def _build_model_choices(self):
        specs = [
            ("tiny", "極速"),
            ("small", "推薦"),
            ("medium", "高精度"),
            ("base", "輕量"),
        ]
        out = []
        for sz, tag in specs:
            cached = HAS_ALIGNER and lyrics_aligner.is_whisper_model_cached(sz)
            status = "已快取" if cached else "需下載"
            out.append(f"{sz} ({tag}・{status})")
        return out

    # ==================== 自訂高質感標題列 ====================
    def setup_custom_title_bar(self):
        title_bar = tk.Frame(self.root, bg=self.COLOR_HEADER, height=46)
        title_bar.pack(fill="x", side="top")
        title_bar.pack_propagate(False)

        # 底部分隔細線
        tk.Frame(self.root, bg=self.COLOR_CARD_BORDER, height=1).pack(fill="x", side="top")

        brand_frame = tk.Frame(title_bar, bg=self.COLOR_HEADER)
        brand_frame.pack(side="left", padx=16)

        badge = tk.Label(
            brand_frame,
            text="✦ PRO STUDIO",
            font=("Segoe UI", 8, "bold"),
            fg="#34D399",
            bg="#064E3B",
            padx=8,
            pady=2,
        )
        badge.pack(side="left", padx=(0, 10))

        app_title = tk.Label(
            brand_frame,
            text="Dreamer Studio",
            font=("Segoe UI", 11, "bold"),
            fg=self.COLOR_TEXT_MAIN,
            bg=self.COLOR_HEADER,
        )
        app_title.pack(side="left")

        app_sub = tk.Label(
            brand_frame,
            text="  |  AI 歌詞強制對齊 & MV 視覺工作室",
            font=("Microsoft JhengHei UI", 9),
            fg=self.COLOR_TEXT_MUTED,
            bg=self.COLOR_HEADER,
        )
        app_sub.pack(side="left")

        # 右側視窗控制按鈕
        btn_close = tk.Button(
            title_bar, text="✕", font=("Segoe UI", 11), fg="#94A3B8", bg=self.COLOR_HEADER,
            activeforeground="#FFFFFF", activebackground=self.COLOR_DANGER,
            relief="flat", bd=0, width=4, cursor="hand2", command=self.on_app_close,
        )
        btn_close.pack(side="right", fill="y")
        self._bind_hover(btn_close, self.COLOR_HEADER, self.COLOR_DANGER, "#94A3B8", "#FFFFFF")

        self.btn_max = tk.Button(
            title_bar, text="□", font=("Segoe UI", 11), fg="#94A3B8", bg=self.COLOR_HEADER,
            activeforeground="#FFFFFF", activebackground="#262E47",
            relief="flat", bd=0, width=4, cursor="hand2", command=self.toggle_maximize,
        )
        self.btn_max.pack(side="right", fill="y")
        self._bind_hover(self.btn_max, self.COLOR_HEADER, "#262E47", "#94A3B8", "#FFFFFF")

        btn_min = tk.Button(
            title_bar, text="─", font=("Segoe UI", 10), fg="#94A3B8", bg=self.COLOR_HEADER,
            activeforeground="#FFFFFF", activebackground="#262E47",
            relief="flat", bd=0, width=4, cursor="hand2", command=self.minimize_window,
        )
        btn_min.pack(side="right", fill="y")
        self._bind_hover(btn_min, self.COLOR_HEADER, "#262E47", "#94A3B8", "#FFFFFF")

        # 標題列快捷工具（風格存檔/載入 + 播音狀態徽章）
        header_tools = tk.Frame(title_bar, bg=self.COLOR_HEADER)
        header_tools.pack(side="right", padx=10)

        btn_load_p = self._make_pill_button(header_tools, "📂 載入風格", self.load_preset, bg=self.COLOR_BTN_SEC, hover=self.COLOR_BTN_SEC_HOVER, padx=9, pady=3)
        btn_load_p.pack(side="right", padx=(4, 0))
        btn_save_p = self._make_pill_button(header_tools, "💾 儲存風格", self.save_preset, bg=self.COLOR_BTN_SEC, hover=self.COLOR_BTN_SEC_HOVER, padx=9, pady=3)
        btn_save_p.pack(side="right", padx=(4, 0))

        audio_badge_txt = f"🔊 {self.audio_player.backend_name}"
        tk.Label(
            header_tools,
            text=audio_badge_txt,
            font=("Microsoft JhengHei UI", 8),
            fg="#A5B4FC",
            bg="#1A1F36",
            padx=8,
            pady=3,
        ).pack(side="right", padx=(0, 8))

        for widget in (title_bar, brand_frame, app_title, app_sub, badge):
            widget.bind("<ButtonPress-1>", self.start_move)
            widget.bind("<B1-Motion>", self.do_move)
            widget.bind("<Double-Button-1>", lambda e: self.toggle_maximize())

    def _bind_hover(self, widget, normal_bg, hover_bg, normal_fg=None, hover_fg=None):
        def _on_enter(_):
            if str(widget.cget("state")) == "disabled":
                return
            widget.config(bg=hover_bg)
            if hover_fg:
                widget.config(fg=hover_fg)

        def _on_leave(_):
            if str(widget.cget("state")) == "disabled":
                return
            widget.config(bg=normal_bg)
            if normal_fg:
                widget.config(fg=normal_fg)

        widget.bind("<Enter>", _on_enter)
        widget.bind("<Leave>", _on_leave)

    def _make_pill_button(self, parent, text, command, bg, hover, fg="#FFFFFF", font=("Microsoft JhengHei UI", 8, "bold"), padx=10, pady=4):
        btn = tk.Button(
            parent,
            text=text,
            font=font,
            bg=bg,
            fg=fg,
            activebackground=hover,
            activeforeground=fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=padx,
            pady=pady,
            command=command,
        )
        self._bind_hover(btn, bg, hover)
        return btn

    def toggle_maximize(self):
        if not self.is_maximized:
            self.prev_geometry = self.root.geometry()
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            self.root.geometry(f"{sw}x{sh}+0+0")
            self.btn_max.config(text="❐")
            self.is_maximized = True
        else:
            self.root.geometry(self.prev_geometry)
            self.btn_max.config(text="□")
            self.is_maximized = False
        self.root.after(40, self.redraw_scrubber)

    def start_move(self, event):
        self.x = event.x_root - self.root.winfo_x()
        self.y = event.y_root - self.root.winfo_y()

    def do_move(self, event):
        if self.is_maximized:
            return
        nx = event.x_root - self.x
        ny = event.y_root - self.y
        self.root.geometry(f"+{nx}+{ny}")

    def minimize_window(self):
        self.root.update_idletasks()
        self.root.overrideredirect(False)
        self.root.iconify()
        self._restore_bind_id = self.root.bind("<Map>", self.on_restore)

    def on_restore(self, event):
        if event.widget is self.root:
            self.root.overrideredirect(True)
            if hasattr(self, "_restore_bind_id") and self._restore_bind_id:
                try:
                    self.root.unbind("<Map>", self._restore_bind_id)
                except Exception:
                    pass
                self._restore_bind_id = None

    def setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Studio.Horizontal.TProgressbar",
            thickness=8,
            troughcolor=self.COLOR_INPUT,
            background=self.COLOR_ACCENT,
            bordercolor=self.COLOR_INPUT,
            lightcolor=self.COLOR_ACCENT,
            darkcolor=self.COLOR_ACCENT,
        )
        style.configure(
            "Vertical.TScrollbar",
            background="#2B3452",
            troughcolor=self.COLOR_INPUT,
            bordercolor=self.COLOR_INPUT,
            arrowcolor="#94A3B8",
            gripcount=0,
        )
        style.map("Vertical.TScrollbar", background=[("active", "#3E4B73")])

        style.configure(
            "Studio.TCombobox",
            fieldbackground=self.COLOR_INPUT,
            background="#232A40",
            foreground="#FFFFFF",
            arrowcolor="#A5B4FC",
            bordercolor=self.COLOR_CARD_BORDER,
            lightcolor=self.COLOR_CARD_BORDER,
            darkcolor=self.COLOR_CARD_BORDER,
            padding=(6, 4),
        )
        style.map(
            "Studio.TCombobox",
            fieldbackground=[("readonly", self.COLOR_INPUT), ("focus", "#12172A")],
            foreground=[("readonly", "#FFFFFF")],
            bordercolor=[("focus", self.COLOR_PRIMARY)],
            arrowcolor=[("active", "#FFFFFF")],
        )

    # ==================== 主版面佈局 ====================
    def setup_ui(self):
        main_layout = tk.Frame(self.root, bg=self.COLOR_BG)
        main_layout.pack(fill="both", expand=True, padx=14, pady=(12, 10))

        # ==================== 左欄：三頁籤專業主控區 ====================
        left_panel = tk.Frame(main_layout, bg=self.COLOR_BG)
        left_panel.pack(side="left", fill="both", expand=True, padx=(0, 12))

        # 分頁切換膠囊列
        tab_bar = tk.Frame(left_panel, bg=self.COLOR_SURFACE, highlightbackground=self.COLOR_CARD_BORDER, highlightthickness=1)
        tab_bar.pack(fill="x", pady=(0, 10))

        tabs_meta = [
            ("studio", "🎵 素材與歌詞"),
            ("visual", "🎨 視覺與特效"),
            ("layout", "🎛️ 排版與微調"),
            ("shorts", "📱 短影音雙重輸出"),
        ]
        for tid, label in tabs_meta:
            btn_wrap = tk.Frame(tab_bar, bg=self.COLOR_SURFACE)
            btn_wrap.pack(side="left", fill="x", expand=True)
            btn = tk.Button(
                btn_wrap,
                text=label,
                font=("Microsoft JhengHei UI", 9, "bold"),
                bg=self.COLOR_SURFACE,
                fg=self.COLOR_TEXT_MUTED,
                activebackground=self.COLOR_CARD_ALT,
                activeforeground="#FFFFFF",
                relief="flat",
                bd=0,
                cursor="hand2",
                pady=8,
                command=lambda k=tid: self.switch_tab(k),
            )
            btn.pack(fill="x")
            indicator = tk.Frame(btn_wrap, bg=self.COLOR_SURFACE, height=3)
            indicator.pack(fill="x")
            self.tab_buttons[tid] = (btn, indicator)

        # 分頁內容容器
        self.tab_content_host = tk.Frame(left_panel, bg=self.COLOR_BG)
        self.tab_content_host.pack(fill="both", expand=True)

        self._build_tab_studio()
        self._build_tab_visual()
        self._build_tab_layout()
        self._build_tab_shorts()
        self.switch_tab("studio")

        # ==================== 右欄：超大預覽監視器 + 導出控制台 ====================
        right_width = 620 if self.win_width >= 1280 else 510
        right_col = tk.Frame(main_layout, bg=self.COLOR_BG, width=right_width)
        right_col.pack(side="right", fill="y")
        right_col.pack_propagate(False)

        # 1. 即時影音預覽監視器卡片（標題列直接內建「主片 / 9:16 短片」一鍵切換膠囊）
        card_monitor = tk.Frame(right_col, bg=self.COLOR_CARD, highlightbackground=self.COLOR_CARD_BORDER, highlightthickness=1)
        card_monitor.pack(fill="x", pady=(0, 9))

        mon_hdr = tk.Frame(card_monitor, bg=self.COLOR_CARD)
        mon_hdr.pack(fill="x", padx=12, pady=(8, 4))
        tk.Label(mon_hdr, text="👁️  即時影音預覽監視器", font=("Microsoft JhengHei UI", 9, "bold"), fg="#A5B4FC", bg=self.COLOR_CARD).pack(side="left")

        mode_pill = tk.Frame(mon_hdr, bg=self.COLOR_INPUT, highlightbackground=self.COLOR_CARD_BORDER, highlightthickness=1)
        mode_pill.pack(side="right")
        self.btn_mon_main = tk.Button(
            mode_pill, text="🖥️ 主片預覽", font=("Microsoft JhengHei UI", 8, "bold"),
            bg=self.COLOR_PRIMARY, fg="#FFFFFF", activebackground=self.COLOR_PRIMARY_HOVER, activeforeground="#FFFFFF",
            relief="flat", bd=0, cursor="hand2", padx=9, pady=2, command=lambda: self.set_preview_mode("main"),
        )
        self.btn_mon_main.pack(side="left")
        self.btn_mon_short = tk.Button(
            mode_pill, text="📱 9:16 短片預覽", font=("Microsoft JhengHei UI", 8, "bold"),
            bg=self.COLOR_INPUT, fg=self.COLOR_TEXT_MUTED, activebackground="#059669", activeforeground="#FFFFFF",
            relief="flat", bd=0, cursor="hand2", padx=9, pady=2, command=lambda: self.set_preview_mode("short"),
        )
        self.btn_mon_short.pack(side="left")

        self.monitor_box_w = right_width - 28
        self.monitor_box_h = int(round(self.monitor_box_w * 9 / 16))
        monitor_bezel = tk.Frame(card_monitor, bg="#040509", highlightbackground="#2E3654", highlightthickness=1)
        monitor_bezel.pack(padx=12, pady=(4, 6))

        self.canvas_monitor = tk.Canvas(
            monitor_bezel,
            bg="#05070D",
            height=self.monitor_box_h,
            width=self.monitor_box_w,
            highlightthickness=0,
            bd=0,
        )
        self.canvas_monitor.pack()

        self.canvas_monitor.bind("<ButtonPress-1>", self.on_preview_drag_start)
        self.canvas_monitor.bind("<B1-Motion>", self.on_preview_drag_motion)
        self.canvas_monitor.bind("<ButtonRelease-1>", self.on_preview_drag_stop)
        self.canvas_monitor.bind("<Motion>", self.on_preview_hover)
        self.canvas_monitor.bind("<Leave>", self.on_preview_leave)

        # 自訂高顏值波形進度軌道
        self.canvas_scrubber = tk.Canvas(
            card_monitor,
            bg=self.COLOR_INPUT,
            height=34,
            highlightbackground=self.COLOR_CARD_BORDER,
            highlightthickness=1,
            cursor="hand2",
        )
        self.canvas_scrubber.pack(fill="x", padx=12, pady=(0, 6))
        self.canvas_scrubber.bind("<ButtonPress-1>", self.on_scrubber_press)
        self.canvas_scrubber.bind("<B1-Motion>", self.on_scrubber_motion)
        self.canvas_scrubber.bind("<ButtonRelease-1>", self.on_scrubber_release)
        self.canvas_scrubber.bind("<Configure>", lambda e: self.redraw_scrubber())

        # 播放器控制按鈕列（專為全曲即時音畫對軸檢查設計）
        play_ctrl = tk.Frame(card_monitor, bg=self.COLOR_CARD)
        play_ctrl.pack(fill="x", padx=12, pady=(0, 10))

        self._make_pill_button(play_ctrl, "⏮ 上句", lambda: self.jump_adjacent_lyric(-1), self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=7, pady=4).pack(side="left", padx=(0, 4))
        self._make_pill_button(play_ctrl, "-3s", lambda: self.seek_relative(-3.0), self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=7, pady=4).pack(side="left", padx=(0, 4))

        self.btn_play_preview = self._make_pill_button(
            play_ctrl,
            "▶  播放預覽",
            self.toggle_preview_playback,
            self.COLOR_PRIMARY,
            self.COLOR_PRIMARY_HOVER,
            padx=12,
            pady=4,
        )
        self.btn_play_preview.pack(side="left", padx=(0, 4))

        self._make_pill_button(play_ctrl, "+3s", lambda: self.seek_relative(3.0), self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=7, pady=4).pack(side="left", padx=(0, 4))
        self._make_pill_button(play_ctrl, "⏭ 下句", lambda: self.jump_adjacent_lyric(1), self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=7, pady=4).pack(side="left", padx=(0, 4))
        self._make_pill_button(play_ctrl, "📍 打點 [F2]", self.stamp_cursor_line_time, "#312E81", "#4338CA", fg="#E0E7FF", padx=8, pady=4).pack(side="left")

        self.lbl_preview_time = tk.Label(
            play_ctrl,
            text="00:00.0 / 00:00.0",
            font=("Consolas", 9, "bold"),
            fg=self.COLOR_ACCENT,
            bg=self.COLOR_CARD,
        )
        self.lbl_preview_time.pack(side="right")

        # 2. 導出與影片合成控制台（填滿右欄剩餘空間）
        card_export = self.create_card(right_col, "🚀  導出與影片合成控制台", expand=True)

        # 輸出資料夾 + 一鍵開啟
        tk.Label(card_export, text="輸出資料夾", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(anchor="w", padx=12, pady=(2, 2))
        out_row = tk.Frame(card_export, bg=self.COLOR_CARD)
        out_row.pack(fill="x", padx=12, pady=(0, 8))
        out_entry = tk.Entry(out_row, textvariable=self.output_dir, font=("Microsoft JhengHei UI", 9), bg=self.COLOR_INPUT, fg="#FFFFFF", relief="flat", bd=4)
        out_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        out_entry.bind("<Key>", lambda e: "break")
        self._make_pill_button(out_row, "瀏覽", self.browse_output_dir, self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=10, pady=3).pack(side="left", padx=(0, 4))
        self._make_pill_button(out_row, "📂 開啟", self.open_output_dir, self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=8, pady=3).pack(side="left")

        # 單行輸出參數（FPS + 畫質 + GPU）
        exp_row = tk.Frame(card_export, bg=self.COLOR_CARD)
        exp_row.pack(fill="x", padx=12, pady=(0, 10))

        fps_col = tk.Frame(exp_row, bg=self.COLOR_CARD)
        fps_col.pack(side="left", padx=(0, 10))
        tk.Label(fps_col, text="輸出幀率", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(anchor="w")
        ttk.Combobox(fps_col, style="Studio.TCombobox", textvariable=self.output_fps, values=["24fps (輕量)", "30fps (推薦)", "60fps (超順)"], state="readonly", width=13).pack(pady=(2, 0))

        qual_col = tk.Frame(exp_row, bg=self.COLOR_CARD)
        qual_col.pack(side="left", padx=(0, 12))
        tk.Label(qual_col, text="編碼畫質檔位", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(anchor="w")
        ttk.Combobox(qual_col, style="Studio.TCombobox", textvariable=self.quality_mode, values=["高畫質 (小檔清晰)", "極速渲染"], state="readonly", width=16).pack(pady=(2, 0))

        gpu_col = tk.Frame(exp_row, bg=self.COLOR_CARD)
        gpu_col.pack(side="left", anchor="s", pady=(0, 2))
        tk.Checkbutton(
            gpu_col,
            text=" ⚡ NVENC GPU 加速",
            variable=self.enable_gpu,
            font=("Microsoft JhengHei UI", 8, "bold"),
            fg="#34D399",
            bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD,
            activeforeground="#34D399",
            selectcolor=self.COLOR_INPUT,
            relief="flat",
            bd=0,
            cursor="hand2",
        ).pack(anchor="w")

        # 進度條與狀態列 + 取消鍵
        prog_box = tk.Frame(card_export, bg=self.COLOR_SURFACE, highlightbackground=self.COLOR_CARD_BORDER, highlightthickness=1)
        prog_box.pack(fill="x", padx=12, pady=(0, 10))

        self.progress_bar = ttk.Progressbar(prog_box, style="Studio.Horizontal.TProgressbar", orient="horizontal", mode="determinate")
        self.progress_bar.pack(fill="x", padx=10, pady=(8, 6))

        status_row = tk.Frame(prog_box, bg=self.COLOR_SURFACE)
        status_row.pack(fill="x", padx=10, pady=(0, 8))

        self.lbl_status = tk.Label(
            status_row,
            text="就緒 — 請拖入音樂與背景，或直接調整右側風格預覽",
            font=("Microsoft JhengHei UI", 8),
            fg=self.COLOR_TEXT_SUB,
            bg=self.COLOR_SURFACE,
            wraplength=right_width - 135,
            justify="left",
            anchor="w",
        )
        self.lbl_status.pack(side="left", fill="x", expand=True)

        self.btn_cancel = self._make_pill_button(
            status_row,
            "⏹ 取消",
            self.cancel_current_render,
            "#3F1D2B",
            self.COLOR_DANGER,
            fg="#FCA5A5",
            padx=8,
            pady=2,
        )
        self.btn_cancel.config(state="disabled")
        self.btn_cancel.pack(side="right", padx=(6, 0))

        # 雙重輸出即時狀態徽章（啟用時自動顯示於合成鈕上方）
        self.lbl_dual_badge = tk.Label(
            card_export,
            text="",
            font=("Microsoft JhengHei UI", 8, "bold"),
            fg="#34D399",
            bg="#082F26",
            padx=8,
            pady=3,
            anchor="w",
        )

        # 雙核心導出按鈕
        self.btn_convert = self._make_pill_button(
            card_export,
            "⚡  合成高畫質 MV 影片（黑膠 CD + 聲浪 + 氛圍 + 字幕）",
            self.start_processing_thread,
            self.COLOR_PRIMARY,
            self.COLOR_PRIMARY_HOVER,
            font=("Microsoft JhengHei UI", 10, "bold"),
            padx=12,
            pady=10,
        )
        self.btn_convert.pack(fill="x", padx=12, pady=(0, 7))

        self.btn_fast_burn = self._make_pill_button(
            card_export,
            "🚀  極速純字幕直壓（FFmpeg 約 10~20 秒完工，不含 CD/聲浪）",
            self.start_fast_burn_thread,
            "#0F766E",
            "#0D9488",
            fg="#ECFDF5",
            font=("Microsoft JhengHei UI", 9, "bold"),
            padx=12,
            pady=7,
        )
        self.btn_fast_burn.pack(fill="x", padx=12, pady=(0, 10))

        # 右下角視窗縮放握把
        grip = tk.Label(self.root, text="◢", font=("Segoe UI", 8), fg="#3A4466", bg=self.COLOR_BG, cursor="size_nw_se")
        grip.place(relx=1.0, rely=1.0, anchor="se")
        grip.bind("<ButtonPress-1>", self._start_resize)
        grip.bind("<B1-Motion>", self._do_resize)

    def _start_resize(self, event):
        if self.is_maximized:
            return
        self._resize_start = (event.x_root, event.y_root, self.root.winfo_width(), self.root.winfo_height())

    def _do_resize(self, event):
        if not self._resize_start or self.is_maximized:
            return
        sx, sy, sw, sh = self._resize_start
        nw = max(1060, sw + (event.x_root - sx))
        nh = max(700, sh + (event.y_root - sy))
        self.root.geometry(f"{nw}x{nh}")

    # ==================== 分頁 1：素材與 AI 歌詞工作室 ====================
    def _build_tab_studio(self):
        frame = tk.Frame(self.tab_content_host, bg=self.COLOR_BG)
        self.tab_frames["studio"] = frame

        # 01 素材來源（緊湊高效率設計）
        card_media = self.create_card(frame, "📁  素材檔案與歌名", subtitle="支援直接拖放音訊 / 影片 / 圖片到輸入框")
        self.create_input_field(card_media, "音樂本體 (.mp3 / .wav / .flac / .mp4)", self.audio_path, [("音訊/影片", "*.mp3 *.wav *.flac *.m4a *.mp4")])
        self.create_input_field(card_media, "背景視覺 / 封面 (.mp4 / .jpg / .png)", self.visual_path, [("影片或圖片", "*.mp4 *.mov *.avi *.mkv *.jpg *.png *.jpeg *.webp")])

        # CD 封面 + 歌名並排省高度
        dual_row = tk.Frame(card_media, bg=self.COLOR_CARD)
        dual_row.pack(fill="x", padx=12, pady=(1, 8))

        left_sub = tk.Frame(dual_row, bg=self.COLOR_CARD)
        left_sub.pack(side="left", fill="x", expand=True, padx=(0, 10))
        tk.Label(left_sub, text="CD 封面圖 (選填，留空取背景)", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(anchor="w")
        cd_in = tk.Frame(left_sub, bg=self.COLOR_CARD)
        cd_in.pack(fill="x", pady=(2, 0))
        cd_ent = tk.Entry(cd_in, textvariable=self.cd_cover_path, font=("Microsoft JhengHei UI", 9), bg=self.COLOR_INPUT, fg="#FFFFFF", relief="flat", bd=3)
        cd_ent.pack(side="left", fill="x", expand=True, padx=(0, 4))
        cd_ent.bind("<Key>", lambda e: "break")
        if HAS_DND:
            cd_ent.drop_target_register(DND_FILES)
            cd_ent.dnd_bind("<<Drop>>", lambda e: self.on_drop(e, self.cd_cover_path))
        self._make_pill_button(cd_in, "選圖", lambda: self.browse_file(self.cd_cover_path, [("圖片", "*.jpg *.png *.jpeg *.webp")]), self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=7, pady=2).pack(side="left", padx=(0, 3))
        self._make_pill_button(cd_in, "✕", self._clear_cd_cover, "#333A52", self.COLOR_DANGER, padx=5, pady=2).pack(side="left")

        right_sub = tk.Frame(dual_row, bg=self.COLOR_CARD)
        right_sub.pack(side="left", fill="x", expand=True)
        tk.Label(right_sub, text="歌曲名稱 (顯示於黑膠下方與輸出檔名)", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(anchor="w")
        entry_title = tk.Entry(right_sub, textvariable=self.song_title, font=("Microsoft JhengHei UI", 9), bg=self.COLOR_INPUT, fg="#FFFFFF", insertbackground="#FFFFFF", relief="flat", bd=3)
        entry_title.pack(fill="x", pady=(2, 0))
        entry_title.bind("<KeyRelease>", lambda e: self._schedule_preview_update())

        # 02 AI 強制對齊與歌詞編輯器（自動吃滿左欄剩餘所有高度！）
        card_lyrics = self.create_card(frame, "✨  AI 強制對齊 & 歌詞時間軸工作室", expand=True)

        # AI 參數列
        ai_cfg_row = tk.Frame(card_lyrics, bg=self.COLOR_CARD)
        ai_cfg_row.pack(fill="x", padx=12, pady=(2, 6))

        tk.Label(ai_cfg_row, text="模型", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(side="left")
        model_opts = self._build_model_choices()
        if self.align_model.get() not in model_opts:
            self.align_model.set(next((m for m in model_opts if "small" in m), model_opts[0]))
        ttk.Combobox(ai_cfg_row, style="Studio.TCombobox", textvariable=self.align_model, values=model_opts, state="readonly", width=15).pack(side="left", padx=(4, 10))

        tk.Label(ai_cfg_row, text="語言", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(side="left")
        ttk.Combobox(ai_cfg_row, style="Studio.TCombobox", textvariable=self.align_lang, values=["自動偵測", "zh (中文)", "en (英文)", "ja (日文)", "ko (韓文)"], state="readonly", width=9).pack(side="left", padx=(4, 10))

        tk.Checkbutton(
            ai_cfg_row, text=" 人聲濾波", variable=self.align_voice_filter,
            font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MAIN, bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground="#FFFFFF", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
        ).pack(side="left", padx=(0, 8))

        tk.Checkbutton(
            ai_cfg_row, text=" 🎤 深度人聲分離", variable=self.align_vocal_sep,
            font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_WARN, bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground=self.COLOR_WARN, selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
        ).pack(side="left")

        # 主動作工具列
        ai_btn_row = tk.Frame(card_lyrics, bg=self.COLOR_CARD)
        ai_btn_row.pack(fill="x", padx=12, pady=(0, 6))

        self.btn_ai_align = self._make_pill_button(
            ai_btn_row,
            "✨  AI 強制對齊歌詞",
            self.start_ai_align_thread,
            self.COLOR_ACCENT,
            self.COLOR_ACCENT_HOVER,
            fg="#052E16",
            font=("Microsoft JhengHei UI", 9, "bold"),
            padx=12,
            pady=4,
        )
        self.btn_ai_align.pack(side="left", padx=(0, 6))

        self._make_pill_button(ai_btn_row, "📂 匯入", self.import_lyrics_file, self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=8, pady=4).pack(side="left", padx=(0, 4))
        self._make_pill_button(ai_btn_row, "🧹 清標籤", self.clean_suno_tags_action, self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=8, pady=4).pack(side="left", padx=(0, 8))

        # 匯出按鈕靠右排齊
        self._make_pill_button(ai_btn_row, "ASS", lambda: self.export_subtitles_file("ass"), "#262F4A", "#38456B", fg="#C7D2FE", padx=7, pady=4).pack(side="right", padx=(3, 0))
        self._make_pill_button(ai_btn_row, "LRC", lambda: self.export_subtitles_file("lrc"), "#262F4A", "#38456B", fg="#C7D2FE", padx=7, pady=4).pack(side="right", padx=(3, 0))
        self._make_pill_button(ai_btn_row, "SRT", lambda: self.export_subtitles_file("srt"), "#262F4A", "#38456B", fg="#C7D2FE", padx=7, pady=4).pack(side="right", padx=(3, 0))
        tk.Label(ai_btn_row, text="匯出:", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(side="right", padx=(0, 3))

        # 時間軸微調工具列
        shift_row = tk.Frame(card_lyrics, bg=self.COLOR_SURFACE, highlightbackground=self.COLOR_CARD_BORDER, highlightthickness=1)
        shift_row.pack(fill="x", padx=12, pady=(0, 6))
        shift_inner = tk.Frame(shift_row, bg=self.COLOR_SURFACE)
        shift_inner.pack(fill="x", padx=8, pady=4)

        tk.Label(shift_inner, text="全體微調:", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_SURFACE).pack(side="left", padx=(0, 5))
        for label, delta in [("-0.5s", -0.5), ("-0.2s", -0.2), ("-0.1s", -0.1), ("+0.1s", 0.1), ("+0.2s", 0.2), ("+0.5s", 0.5)]:
            self._make_pill_button(
                shift_inner,
                label,
                lambda d=delta: self.shift_all_timestamps(d),
                "#1E253B",
                "#334066",
                fg="#E2E8F0",
                font=("Consolas", 8, "bold"),
                padx=6,
                pady=2,
            ).pack(side="left", padx=(0, 3))

        self._make_pill_button(
            shift_inner,
            "📍 游標行設為目前時間 [F2]",
            self.stamp_cursor_line_time,
            "#312E81",
            "#4338CA",
            fg="#E0E7FF",
            padx=8,
            pady=2,
        ).pack(side="right")

        # 互動提示
        tk.Label(
            card_lyrics,
            text="💡 貼上 Suno 純詞點對齊 ｜ 雙擊任意歌詞行直接跳轉預覽時間 ｜ 紅字代表疑似未匹配 ｜ 雙語用 || 分隔",
            font=("Microsoft JhengHei UI", 8),
            fg="#94A3B8",
            bg=self.COLOR_CARD,
        ).pack(anchor="w", padx=12, pady=(0, 4))

        # 紅字未匹配專屬檢核列（偵測到未匹配行時自動展開，處理完自動收起）
        self.unmatched_bar = tk.Frame(card_lyrics, bg="#2B1420", highlightbackground="#9F1239", highlightthickness=1)
        ub_inner = tk.Frame(self.unmatched_bar, bg="#2B1420")
        ub_inner.pack(fill="x", padx=8, pady=4)
        self.lbl_unmatched_info = tk.Label(
            ub_inner,
            text="⚠️ 紅字未匹配：0 句",
            font=("Microsoft JhengHei UI", 8, "bold"),
            fg="#FDA4AF",
            bg="#2B1420",
        )
        self.lbl_unmatched_info.pack(side="left")

        self._make_pill_button(ub_inner, "🗑 刪全部紅字", self.delete_all_unmatched_lines, "#5B1428", "#BE123C", fg="#FFE4E6", padx=6, pady=2).pack(side="right", padx=(4, 0))
        self._make_pill_button(ub_inner, "✔ 標為正常", self.clear_cursor_unmatched_mark, "#1E3A2F", "#059669", fg="#D1FAE5", padx=6, pady=2).pack(side="right", padx=(4, 0))
        self._make_pill_button(ub_inner, "🗑 刪除此行", self.delete_cursor_lyric_line, "#4C1D24", "#E11D48", fg="#FFE4E6", padx=6, pady=2).pack(side="right", padx=(4, 0))
        self._make_pill_button(ub_inner, "⬇ 下一個紅字", self.jump_next_unmatched, "#43142B", "#9F1239", fg="#FECDD3", padx=7, pady=2).pack(side="right")

        # 大型歌詞編輯框
        self.lrc_frame = tk.Frame(card_lyrics, bg=self.COLOR_INPUT, highlightbackground=self.COLOR_CARD_BORDER, highlightthickness=1)
        self.lrc_frame.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        self.txt_lyrics = tk.Text(
            self.lrc_frame,
            font=("Microsoft JhengHei UI", 10),
            height=10,
            bg=self.COLOR_INPUT,
            fg="#F1F5F9",
            insertbackground="#38BDF8",
            selectbackground=self.COLOR_PRIMARY,
            selectforeground="#FFFFFF",
            relief="flat",
            bd=6,
            spacing1=3,
            spacing3=3,
            undo=True,
        )
        self.txt_lyrics.pack(fill="both", expand=True, side="left")
        self.txt_lyrics.tag_configure("unmatched_line", foreground="#FB7185", background="#2B1420")
        self.txt_lyrics.tag_configure("active_line", background="#1E294E", foreground="#38BDF8")
        # 確保紅字在非播放狀態醒目，播放掃過時仍保留暗紅提示層級
        self.txt_lyrics.tag_raise("active_line", "unmatched_line")

        scrollbar = ttk.Scrollbar(self.lrc_frame, command=self.txt_lyrics.yview)
        scrollbar.pack(side="right", fill="y")
        self.txt_lyrics.config(yscrollcommand=scrollbar.set)
        self.txt_lyrics.bind("<KeyRelease>", self.on_lyrics_key_release)
        self.txt_lyrics.bind("<Double-Button-1>", self.on_lyrics_double_click)

    # ==================== 分頁 2：視覺與氛圍特效 ====================
    def _build_tab_visual(self):
        frame = tk.Frame(self.tab_content_host, bg=self.COLOR_BG)
        self.tab_frames["visual"] = frame

        # 一鍵風格模板卡片
        card_tpl = self.create_card(frame, "✨  一鍵視覺風格模板", subtitle="點擊立即套用協調配色、聲浪、字幕動畫與背景氛圍")
        tpl_row = tk.Frame(card_tpl, bg=self.COLOR_CARD)
        tpl_row.pack(fill="x", padx=12, pady=(2, 10))
        for idx, preset_name in enumerate(BUILT_IN_PRESETS.keys()):
            btn = self._make_pill_button(
                tpl_row,
                preset_name,
                lambda pn=preset_name: self.apply_builtin_preset(pn),
                self.COLOR_CARD_ALT,
                self.COLOR_PRIMARY,
                fg="#E2E8F0",
                font=("Microsoft JhengHei UI", 8, "bold"),
                padx=8,
                pady=7,
            )
            btn.pack(side="left", fill="x", expand=True, padx=(0 if idx == 0 else 6, 0))

        # 畫布、主題色彩與聲浪卡片
        card_theme = self.create_card(frame, "🎨  畫布比例、色彩與聲浪樣式")
        g1 = tk.Frame(card_theme, bg=self.COLOR_CARD)
        g1.pack(fill="x", padx=12, pady=(2, 8))
        g1.columnconfigure(0, weight=1)
        g1.columnconfigure(1, weight=1)

        tk.Label(g1, text="畫面比例 (橫式 / 直式 / 方形)", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=0, column=0, sticky="w")
        cb_aspect = ttk.Combobox(g1, style="Studio.TCombobox", textvariable=self.aspect_ratio, values=list(ASPECT_PRESETS.keys()), state="readonly")
        cb_aspect.grid(row=1, column=0, sticky="ew", padx=(0, 12), pady=(2, 8))
        cb_aspect.bind("<<ComboboxSelected>>", self.on_aspect_change)

        # 主題配色 + 即時雙色預覽圓點
        color_hdr = tk.Frame(g1, bg=self.COLOR_CARD)
        color_hdr.grid(row=0, column=1, sticky="ew")
        tk.Label(color_hdr, text="主題雙色漸層配色", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(side="left")
        self.canvas_swatch = tk.Canvas(color_hdr, width=42, height=14, bg=self.COLOR_CARD, highlightthickness=0)
        self.canvas_swatch.pack(side="right")

        cb_color = ttk.Combobox(g1, style="Studio.TCombobox", textvariable=self.wave_color, values=list(COLOR_THEMES.keys()), state="readonly")
        cb_color.grid(row=1, column=1, sticky="ew", pady=(2, 8))
        cb_color.bind("<<ComboboxSelected>>", self.on_color_change)

        tk.Label(g1, text="音訊聲浪視覺樣式", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=2, column=0, sticky="w")
        cb_wave = ttk.Combobox(g1, style="Studio.TCombobox", textvariable=self.wave_style, values=WAVE_STYLES, state="readonly")
        cb_wave.grid(row=3, column=0, sticky="ew", padx=(0, 12), pady=(2, 4))
        cb_wave.bind("<<ComboboxSelected>>", lambda e: self.update_live_preview())

        tk.Label(g1, text="黑膠 CD 唱片尺寸", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=2, column=1, sticky="w")
        cb_cd_sz = ttk.Combobox(g1, style="Studio.TCombobox", textvariable=self.cd_size_label, values=list(CD_SIZE_MAP.keys()), state="readonly")
        cb_cd_sz.grid(row=3, column=1, sticky="ew", pady=(2, 4))
        cb_cd_sz.bind("<<ComboboxSelected>>", self.on_cd_visual_change)

        # 字幕視覺美術卡片
        card_sub = self.create_card(frame, "📝  字幕動畫與排版美術")
        g2 = tk.Frame(card_sub, bg=self.COLOR_CARD)
        g2.pack(fill="x", padx=12, pady=(2, 6))
        g2.columnconfigure(0, weight=1)
        g2.columnconfigure(1, weight=1)

        tk.Label(g2, text="字幕動畫模式", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=0, column=0, sticky="w")
        cb_eff = ttk.Combobox(g2, style="Studio.TCombobox", textvariable=self.subtitle_effect, values=SUBTITLE_EFFECTS, state="readonly")
        cb_eff.grid(row=1, column=0, sticky="ew", padx=(0, 12), pady=(2, 8))
        cb_eff.bind("<<ComboboxSelected>>", lambda e: self.update_live_preview())

        tk.Label(g2, text="字幕底框風格", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=0, column=1, sticky="w")
        cb_bd = ttk.Combobox(g2, style="Studio.TCombobox", textvariable=self.sub_backdrop, values=SUBTITLE_BACKDROPS, state="readonly")
        cb_bd.grid(row=1, column=1, sticky="ew", pady=(2, 8))
        cb_bd.bind("<<ComboboxSelected>>", lambda e: self.update_live_preview())

        tk.Label(g2, text="主字幕字級大小", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=2, column=0, sticky="w")
        cb_fsize = ttk.Combobox(g2, style="Studio.TCombobox", textvariable=self.font_size, values=["34 (小)", "42 (適中)", "50 (標準)", "56 (大)", "68 (特大)"], state="readonly")
        cb_fsize.grid(row=3, column=0, sticky="ew", padx=(0, 12), pady=(2, 4))
        cb_fsize.bind("<<ComboboxSelected>>", lambda e: self.update_live_preview())

        glow_cell = tk.Frame(g2, bg=self.COLOR_CARD)
        glow_cell.grid(row=3, column=1, sticky="w", pady=(2, 4))
        tk.Checkbutton(
            glow_cell, text=" ✨ 開啟字幕高斯柔光發光", variable=self.enable_glow,
            font=("Microsoft JhengHei UI", 9, "bold"), fg="#FFFFFF", bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground="#FFFFFF", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
            command=self.update_live_preview,
        ).pack(anchor="w")

        self.create_input_field(card_sub, "自訂字體檔 (.ttf / .otf / .ttc，留空預設微軟正黑體)", self.custom_font_path, [("字體檔", "*.ttf *.otf *.ttc")], is_optional=True)

        # 背景電影感氛圍處理卡片
        card_atmo = self.create_card(frame, "🎬  背景電影氛圍與可讀性增強", subtitle="讓亮色或複雜背景上的歌詞與聲浪更加立體清晰", expand=True)

        atmo_sliders = tk.Frame(card_atmo, bg=self.COLOR_CARD)
        atmo_sliders.pack(fill="x", padx=12, pady=(2, 6))
        atmo_sliders.columnconfigure(0, weight=1)
        atmo_sliders.columnconfigure(1, weight=1)

        # 背景壓暗滑桿
        dim_box = tk.Frame(atmo_sliders, bg=self.COLOR_CARD)
        dim_box.grid(row=0, column=0, sticky="ew", padx=(0, 14))
        dim_hdr = tk.Frame(dim_box, bg=self.COLOR_CARD)
        dim_hdr.pack(fill="x")
        tk.Label(dim_hdr, text="背景壓暗強度", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(side="left")
        self.lbl_dim_val = tk.Label(dim_hdr, text="20%", font=("Consolas", 8, "bold"), fg="#A5B4FC", bg=self.COLOR_CARD)
        self.lbl_dim_val.pack(side="right")
        tk.Scale(
            dim_box, from_=0, to=70, orient="horizontal", variable=self.bg_dim, showvalue=False,
            bg=self.COLOR_CARD, fg="#FFFFFF", troughcolor=self.COLOR_INPUT, activebackground=self.COLOR_PRIMARY,
            highlightthickness=0, bd=0, sliderrelief="flat", command=self.on_atmo_change,
        ).pack(fill="x", pady=(2, 0))

        # 背景景深模糊滑桿
        blur_box = tk.Frame(atmo_sliders, bg=self.COLOR_CARD)
        blur_box.grid(row=0, column=1, sticky="ew")
        blur_hdr = tk.Frame(blur_box, bg=self.COLOR_CARD)
        blur_hdr.pack(fill="x")
        tk.Label(blur_hdr, text="背景景深模糊 (靜態圖最佳)", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(side="left")
        self.lbl_blur_val = tk.Label(blur_hdr, text="0 px", font=("Consolas", 8, "bold"), fg="#A5B4FC", bg=self.COLOR_CARD)
        self.lbl_blur_val.pack(side="right")
        tk.Scale(
            blur_box, from_=0, to=12, orient="horizontal", variable=self.bg_blur, showvalue=False,
            bg=self.COLOR_CARD, fg="#FFFFFF", troughcolor=self.COLOR_INPUT, activebackground=self.COLOR_PRIMARY,
            highlightthickness=0, bd=0, sliderrelief="flat", command=self.on_atmo_change,
        ).pack(fill="x", pady=(2, 0))

        atmo_chks = tk.Frame(card_atmo, bg=self.COLOR_CARD)
        atmo_chks.pack(fill="x", padx=12, pady=(4, 10))
        tk.Checkbutton(
            atmo_chks, text=" 底部漸層護眼暗幕 (讓字幕超清晰)", variable=self.enable_scrim,
            font=("Microsoft JhengHei UI", 8, "bold"), fg="#FFFFFF", bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground="#FFFFFF", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
            command=self.on_atmo_change,
        ).pack(side="left", padx=(0, 18))
        tk.Checkbutton(
            atmo_chks, text=" 電影感四周暗角 (Vignette)", variable=self.enable_vignette,
            font=("Microsoft JhengHei UI", 8, "bold"), fg="#FFFFFF", bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground="#FFFFFF", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
            command=self.on_atmo_change,
        ).pack(side="left")

    # ==================== 分頁 3：元件排版與座標微調 ====================
    def _build_tab_layout(self):
        frame = tk.Frame(self.tab_content_host, bg=self.COLOR_BG)
        self.tab_frames["layout"] = frame

        # 元件顯示總開關
        card_toggles = self.create_card(frame, "🧩  畫面視覺模組開關", subtitle="自由組合黑膠唱片、動態聲浪與時間進度條")
        tog_row = tk.Frame(card_toggles, bg=self.COLOR_CARD)
        tog_row.pack(fill="x", padx=12, pady=(4, 10))

        for txt, var in [
            (" 💿 擬真黑膠旋轉 CD", self.enable_cd),
            (" 🌊 動態音訊聲浪", self.enable_wave),
            (" ⏱️ 圓角時間進度條", self.enable_pb),
        ]:
            tk.Checkbutton(
                tog_row, text=txt, variable=var,
                font=("Microsoft JhengHei UI", 9, "bold"), fg="#FFFFFF", bg=self.COLOR_CARD,
                activebackground=self.COLOR_CARD, activeforeground="#FFFFFF", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
                command=self.update_live_preview,
            ).pack(side="left", padx=(0, 20))

        # 精準座標微調卡片
        card_pos = self.create_card(frame, "📐  元件精準座標微調 (也可直接在右側預覽拖曳)")
        pos_grid = tk.Frame(card_pos, bg=self.COLOR_CARD)
        pos_grid.pack(fill="x", padx=12, pady=(4, 10))
        for c in range(4):
            pos_grid.columnconfigure(c, weight=1)

        offset_vals = ["-300px", "-200px", "-100px", "0 (預設)", "+100px", "+200px", "+300px"]

        def _add_coord(row, col, label, var, cb_fn):
            tk.Label(pos_grid, text=label, font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=row * 2, column=col, sticky="w", padx=(0, 8))
            cb = ttk.Combobox(pos_grid, style="Studio.TCombobox", textvariable=var, values=offset_vals, width=12)
            cb.grid(row=row * 2 + 1, column=col, sticky="ew", padx=(0, 8), pady=(2, 10))
            cb.bind("<<ComboboxSelected>>", cb_fn)
            cb.bind("<KeyRelease>", cb_fn)
            return cb

        self.combo_cd_x = _add_coord(0, 0, "CD X 軸偏移", self.cd_offset_x, self.on_combo_cd_offset_change)
        self.combo_cd_y = _add_coord(0, 1, "CD Y 軸偏移", self.cd_offset_y, self.on_combo_cd_offset_change)
        self.combo_sub_x = _add_coord(0, 2, "字幕 X 軸偏移", self.sub_offset_x, self.on_combo_sub_offset_change)
        self.combo_sub_y = _add_coord(0, 3, "字幕 Y 軸偏移", self.sub_offset_y, self.on_combo_sub_offset_change)

        self.combo_pb_x = _add_coord(1, 0, "進度條 X 軸偏移", self.pb_offset_x, self.on_combo_pb_offset_change)
        self.combo_pb_y = _add_coord(1, 1, "進度條 Y 軸偏移", self.pb_offset_y, self.on_combo_pb_offset_change)
        self.combo_wave_y = _add_coord(1, 2, "聲浪 Y 軸偏移", self.wave_offset_y, self.on_combo_wave_offset_change)

        # 吸附與一鍵重置工具列
        tool_row = tk.Frame(card_pos, bg=self.COLOR_CARD)
        tool_row.pack(fill="x", padx=12, pady=(0, 10))
        tk.Checkbutton(
            tool_row, text=" 🧲 預覽拖曳時自動吸附畫布中線 (±14px)", variable=self.enable_snap,
            font=("Microsoft JhengHei UI", 8, "bold"), fg="#38BDF8", bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground="#38BDF8", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
        ).pack(side="left")

        self._make_pill_button(
            tool_row,
            "↺  一鍵重置所有元件位置",
            self.reset_all_positions,
            "#3B2335",
            "#9F1239",
            fg="#FECDD3",
            padx=12,
            pady=4,
        ).pack(side="right")

        # 快捷鍵指南卡片
        card_keys = self.create_card(frame, "⌨️  工作室效率快捷鍵與操作指南", expand=True)
        guide_lines = [
            ("Space 空白鍵", "播放 / 暫停即時對軸預覽（非文字輸入狀態下）"),
            ("← / → 方向鍵", "預覽時間軸快退 / 快進 2 秒"),
            ("F2 功能鍵", "將歌詞游標所在行立即標記為目前預覽時間並跳至下一行"),
            ("雙擊歌詞行", "立刻跳轉預覽畫面與音訊到該句歌詞起始時間"),
            ("預覽畫布拖曳", "直接用滑鼠拖動黑膠 CD、字幕、進度條與聲浪，支援中線吸附"),
            ("雙語字幕語法", "在歌詞行內輸入「中文主歌詞 || English Subtitle」自動雙層排版"),
        ]
        for key_txt, desc in guide_lines:
            row = tk.Frame(card_keys, bg=self.COLOR_CARD)
            row.pack(fill="x", padx=12, pady=3)
            tk.Label(
                row, text=key_txt, font=("Consolas", 8, "bold"), fg="#A5B4FC", bg="#1E2540",
                width=16, anchor="center", pady=2,
            ).pack(side="left", padx=(0, 10))
            tk.Label(row, text=desc, font=("Microsoft JhengHei UI", 8), fg=self.COLOR_TEXT_SUB, bg=self.COLOR_CARD, anchor="w").pack(side="left", fill="x")

    # ==================== 分頁 4：直式短影音切片 & 雙重輸出 ====================
    def _build_tab_shorts(self):
        frame = tk.Frame(self.tab_content_host, bg=self.COLOR_BG)
        self.tab_frames["shorts"] = frame

        # 01 雙重輸出開關 + 額外直版視覺素材
        card_src = self.create_card(frame, "📱  雙重輸出設定 & 專屬直版素材", subtitle="一次導出「整首歌曲 MV」＋「9:16 直式短影音切片」")

        chk_dual = tk.Checkbutton(
            card_src,
            text=" ✅ 啟用「雙重輸出」：按右側合成或極速直壓時，自動同步產出 9:16 直式短影音切片",
            variable=self.enable_dual_short,
            font=("Microsoft JhengHei UI", 9, "bold"),
            fg="#34D399",
            bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD,
            activeforeground="#34D399",
            selectcolor=self.COLOR_INPUT,
            relief="flat",
            bd=0,
            cursor="hand2",
            command=self._refresh_dual_short_ui,
        )
        chk_dual.pack(anchor="w", padx=12, pady=(2, 6))

        self.create_input_field(
            card_src,
            "短影音專屬直版圖片 / 影片 (.mp4 / .jpg / .png，留空則自動沿用主背景)",
            self.short_visual_path,
            [("影片或圖片", "*.mp4 *.mov *.avi *.mkv *.jpg *.png *.jpeg *.webp")],
            is_optional=True,
        )

        # 02 切片時間軸區間設定
        card_range = self.create_card(frame, "⏱️  指定短影音切片時間軸 (START ~ END)", subtitle="可先在右側拖曳預覽時間軸，再一鍵帶入起終點")

        rng_grid = tk.Frame(card_range, bg=self.COLOR_CARD)
        rng_grid.pack(fill="x", padx=12, pady=(2, 6))
        rng_grid.columnconfigure(0, weight=1)
        rng_grid.columnconfigure(1, weight=1)

        # 起點
        s_box = tk.Frame(rng_grid, bg=self.COLOR_CARD)
        s_box.grid(row=0, column=0, sticky="ew", padx=(0, 12))
        tk.Label(s_box, text="切片起點 (分:秒)", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(anchor="w")
        s_row = tk.Frame(s_box, bg=self.COLOR_CARD)
        s_row.pack(fill="x", pady=(2, 0))
        ent_s = tk.Entry(s_row, textvariable=self.short_start_str, font=("Consolas", 10, "bold"), bg=self.COLOR_INPUT, fg="#38BDF8", insertbackground="#FFFFFF", relief="flat", bd=4, width=10)
        ent_s.pack(side="left", fill="x", expand=True, padx=(0, 5))
        ent_s.bind("<KeyRelease>", lambda e: self._refresh_dual_short_ui())
        self._make_pill_button(s_row, "📍 設為目前時間", lambda: self._set_short_boundary("start"), "#1E3A5F", "#2563EB", fg="#DBEAFE", padx=8, pady=3).pack(side="left")

        # 終點
        e_box = tk.Frame(rng_grid, bg=self.COLOR_CARD)
        e_box.grid(row=0, column=1, sticky="ew")
        tk.Label(e_box, text="切片終點 (分:秒)", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(anchor="w")
        e_row = tk.Frame(e_box, bg=self.COLOR_CARD)
        e_row.pack(fill="x", pady=(2, 0))
        ent_e = tk.Entry(e_row, textvariable=self.short_end_str, font=("Consolas", 10, "bold"), bg=self.COLOR_INPUT, fg="#F472B6", insertbackground="#FFFFFF", relief="flat", bd=4, width=10)
        ent_e.pack(side="left", fill="x", expand=True, padx=(0, 5))
        ent_e.bind("<KeyRelease>", lambda e: self._refresh_dual_short_ui())
        self._make_pill_button(e_row, "📍 設為目前時間", lambda: self._set_short_boundary("end"), "#4C1D4B", "#9D174D", fg="#FCE7F3", padx=8, pady=3).pack(side="left")

        # 快速長度 + 摘要列
        dur_row = tk.Frame(card_range, bg=self.COLOR_CARD)
        dur_row.pack(fill="x", padx=12, pady=(2, 8))
        tk.Label(dur_row, text="從起點快速加長:", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).pack(side="left", padx=(0, 6))
        for sec in (15, 30, 45, 60):
            self._make_pill_button(
                dur_row, f"+{sec}s", lambda d=sec: self._set_short_duration_from_start(d),
                self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, font=("Consolas", 8, "bold"), padx=7, pady=2,
            ).pack(side="left", padx=(0, 4))

        self.lbl_short_summary = tk.Label(dur_row, text="切片長度：30.0 秒", font=("Microsoft JhengHei UI", 8, "bold"), fg="#A5B4FC", bg=self.COLOR_CARD)
        self.lbl_short_summary.pack(side="right")

        # 03 直式短片專屬視覺 & 單獨預覽／輸出
        card_style = self.create_card(frame, "🎨  直式 9:16 短片專屬排版 & 即時預覽", expand=True)

        st_togs = tk.Frame(card_style, bg=self.COLOR_CARD)
        st_togs.pack(fill="x", padx=12, pady=(2, 4))
        for txt, var in [
            (" 💿 顯示黑膠 CD", self.short_enable_cd),
            (" 🌊 顯示動態聲浪", self.short_enable_wave),
            (" ⏱️ 顯示進度條", self.short_enable_pb),
        ]:
            tk.Checkbutton(
                st_togs, text=txt, variable=var,
                font=("Microsoft JhengHei UI", 8, "bold"), fg="#FFFFFF", bg=self.COLOR_CARD,
                activebackground=self.COLOR_CARD, activeforeground="#FFFFFF", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
                command=lambda: self.update_live_preview() if self.preview_mode == "short" else None,
            ).pack(side="left", padx=(0, 14))

        st_togs2 = tk.Frame(card_style, bg=self.COLOR_CARD)
        st_togs2.pack(fill="x", padx=12, pady=(0, 8))
        tk.Checkbutton(
            st_togs2, text=" 🌅 切片頭尾 0.8s 音畫淡入淡出（自然不突兀）", variable=self.short_enable_fade,
            font=("Microsoft JhengHei UI", 8, "bold"), fg="#34D399", bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground="#34D399", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
        ).pack(side="left", padx=(0, 14))
        tk.Checkbutton(
            st_togs2, text=" 🔁 預覽區間循環試聽", variable=self.short_loop_preview,
            font=("Microsoft JhengHei UI", 8, "bold"), fg="#38BDF8", bg=self.COLOR_CARD,
            activebackground=self.COLOR_CARD, activeforeground="#38BDF8", selectcolor=self.COLOR_INPUT, relief="flat", bd=0,
        ).pack(side="left")

        st_grid = tk.Frame(card_style, bg=self.COLOR_CARD)
        st_grid.pack(fill="x", padx=12, pady=(0, 8))
        st_grid.columnconfigure(0, weight=1)
        st_grid.columnconfigure(1, weight=1)

        tk.Label(st_grid, text="直式主字幕字級", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=0, column=0, sticky="w")
        cb_sfs = ttk.Combobox(st_grid, style="Studio.TCombobox", textvariable=self.short_font_size, values=["42 (適中)", "50 (標準)", "56 (大)", "64 (特大)"], state="readonly")
        cb_sfs.grid(row=1, column=0, sticky="ew", padx=(0, 12), pady=(2, 0))
        cb_sfs.bind("<<ComboboxSelected>>", lambda e: self.update_live_preview() if self.preview_mode == "short" else None)

        tk.Label(st_grid, text="直式字幕底框風格", font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=0, column=1, sticky="w")
        cb_sbd = ttk.Combobox(st_grid, style="Studio.TCombobox", textvariable=self.short_sub_backdrop, values=SUBTITLE_BACKDROPS, state="readonly")
        cb_sbd.grid(row=1, column=1, sticky="ew", pady=(2, 0))
        cb_sbd.bind("<<ComboboxSelected>>", lambda e: self.update_live_preview() if self.preview_mode == "short" else None)

        # 即時切換直式預覽 + 重置直式座標 + 單獨導出短片
        act_row = tk.Frame(card_style, bg=self.COLOR_CARD)
        act_row.pack(fill="x", padx=12, pady=(4, 8))

        self.btn_toggle_short_prev = self._make_pill_button(
            act_row,
            "👁️  預覽 9:16 直式切片 (可獨立拖曳)",
            self.toggle_short_preview_mode,
            "#312E81",
            "#4338CA",
            fg="#E0E7FF",
            font=("Microsoft JhengHei UI", 8, "bold"),
            padx=10,
            pady=7,
        )
        self.btn_toggle_short_prev.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self._make_pill_button(
            act_row,
            "↺ 重置直式位置",
            self.reset_short_positions,
            "#3B2335",
            "#9F1239",
            fg="#FECDD3",
            font=("Microsoft JhengHei UI", 8, "bold"),
            padx=9,
            pady=7,
        ).pack(side="left", padx=(0, 6))

        self.btn_export_short_only = self._make_pill_button(
            act_row,
            "📱  單獨輸出此 9:16 短片",
            self.start_short_only_thread,
            "#065F46",
            "#059669",
            fg="#ECFDF5",
            font=("Microsoft JhengHei UI", 8, "bold"),
            padx=10,
            pady=7,
        )
        self.btn_export_short_only.pack(side="left", fill="x", expand=True)

        tk.Label(
            card_style,
            text="💡 切換到 9:16 預覽模式後，可直接在右側拖曳調整直式專屬 CD／字幕／進度條位置（不影響主片 16:9 排版）。",
            font=("Microsoft JhengHei UI", 8),
            fg="#94A3B8",
            bg=self.COLOR_CARD,
            wraplength=640,
            justify="left",
        ).pack(anchor="w", padx=12, pady=(0, 6))

    def switch_tab(self, tab_id: str):
        self.active_tab = tab_id
        for tid, frame in self.tab_frames.items():
            btn, ind = self.tab_buttons[tid]
            if tid == tab_id:
                frame.pack(fill="both", expand=True)
                btn.config(bg=self.COLOR_CARD_ALT, fg="#FFFFFF")
                ind.config(bg=self.COLOR_PRIMARY)
            else:
                frame.pack_forget()
                btn.config(bg=self.COLOR_SURFACE, fg=self.COLOR_TEXT_MUTED)
                ind.config(bg=self.COLOR_SURFACE)

    # ==================== 通用 UI 元件 ====================
    def create_card(self, parent, title, subtitle=None, expand=False):
        card = tk.Frame(parent, bg=self.COLOR_CARD, highlightbackground=self.COLOR_CARD_BORDER, highlightthickness=1)
        card.pack(fill="both" if expand else "x", expand=expand, pady=(0, 9))

        hdr = tk.Frame(card, bg=self.COLOR_CARD)
        hdr.pack(fill="x", padx=12, pady=(8, 4))
        tk.Label(hdr, text=title, font=("Microsoft JhengHei UI", 9, "bold"), fg="#A5B4FC", bg=self.COLOR_CARD).pack(side="left")
        if subtitle:
            tk.Label(hdr, text=subtitle, font=("Microsoft JhengHei UI", 8), fg="#64748B", bg=self.COLOR_CARD).pack(side="right")
        return card

    def create_input_field(self, parent, label_text, var, file_types, is_folder=False, is_optional=False):
        lbl = tk.Label(parent, text=label_text, font=("Microsoft JhengHei UI", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD)
        lbl.pack(anchor="w", padx=12, pady=(1, 1))

        box_frame = tk.Frame(parent, bg=self.COLOR_CARD)
        box_frame.pack(fill="x", padx=12, pady=(0, 5))

        entry = tk.Entry(box_frame, textvariable=var, font=("Microsoft JhengHei UI", 9), bg=self.COLOR_INPUT, fg="#FFFFFF", insertbackground="#FFFFFF", relief="flat", bd=3)
        entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        entry.bind("<Key>", lambda e: "break")

        cmd = self.browse_output_dir if is_folder else lambda: self.browse_file(var, file_types)
        self._make_pill_button(box_frame, "瀏覽", cmd, self.COLOR_BTN_SEC, self.COLOR_BTN_SEC_HOVER, padx=10, pady=2).pack(side="right", padx=(0, 4 if is_optional else 0))

        if is_optional:
            self._make_pill_button(box_frame, "✕", lambda: [var.set(""), self.update_live_preview()], "#333A52", self.COLOR_DANGER, padx=6, pady=2).pack(side="right")

        if HAS_DND and not is_folder:
            entry.drop_target_register(DND_FILES)
            entry.dnd_bind("<<Drop>>", lambda e: self.on_drop(e, var))

    def _clear_cd_cover(self):
        self.cd_cover_path.set("")
        self.cached_cd_key = None
        self.update_live_preview()

    def _refresh_color_swatch(self):
        if not hasattr(self, "canvas_swatch"):
            return
        c1, c2, _ = get_theme_colors(self.wave_color.get())
        hex1 = f"#{c1[0]:02x}{c1[1]:02x}{c1[2]:02x}"
        hex2 = f"#{c2[0]:02x}{c2[1]:02x}{c2[2]:02x}"
        self.canvas_swatch.delete("all")
        self.canvas_swatch.create_oval(2, 2, 13, 13, fill=hex1, outline="#FFFFFF", width=1)
        self.canvas_swatch.create_oval(16, 2, 27, 13, fill=hex2, outline="#FFFFFF", width=1)
        self.canvas_swatch.create_rectangle(31, 4, 41, 11, fill=hex1, outline="")

    def on_color_change(self, event=None):
        self._refresh_color_swatch()
        self.cached_cd_key = None
        self.update_live_preview()
        self.redraw_scrubber()

    def on_cd_visual_change(self, event=None):
        self.cached_cd_key = None
        self.update_live_preview()

    def on_atmo_change(self, _=None):
        self.lbl_dim_val.config(text=f"{self.bg_dim.get()}%")
        self.lbl_blur_val.config(text=f"{self.bg_blur.get()} px")
        self.cached_atmo_key = None
        self._schedule_preview_update(35)

    def _schedule_preview_update(self, delay_ms: int = 40):
        if self._preview_debounce_id is not None:
            try:
                self.root.after_cancel(self._preview_debounce_id)
            except Exception:
                pass
        self._preview_debounce_id = self.root.after(delay_ms, self.update_live_preview)

    # ==================== 快捷鍵與互動播放 ====================
    def on_space_key(self, event):
        focused = self.root.focus_get()
        if isinstance(focused, (tk.Text, tk.Entry, ttk.Combobox)):
            return
        self.toggle_preview_playback()
        return "break"

    def on_f2_key(self, event):
        self.stamp_cursor_line_time()
        return "break"

    def on_arrow_seek(self, event, delta: float):
        focused = self.root.focus_get()
        if isinstance(focused, (tk.Text, tk.Entry, ttk.Combobox)):
            return
        self.seek_relative(delta)
        return "break"

    def seek_relative(self, delta: float):
        if self.audio_duration <= 0:
            return
        target = max(0.0, min(self.audio_duration, float(self.preview_time.get()) + delta))
        self.seek_to(target)

    def seek_to(self, target_sec: float):
        if self.audio_duration > 0:
            target_sec = max(0.0, min(self.audio_duration, float(target_sec)))
        else:
            target_sec = max(0.0, float(target_sec))
        self.preview_time.set(target_sec)
        self._update_time_label(target_sec)
        self.redraw_scrubber()
        if self.audio_player.is_playing:
            self.audio_player.play(target_sec)
        self.update_live_preview()
        self._highlight_active_lyric_line(target_sec)

    def toggle_preview_playback(self):
        if self.audio_player.is_playing:
            self.stop_preview_playback()
        else:
            self.start_preview_playback()

    def start_preview_playback(self):
        if self.audio_duration <= 0 or not self.audio_path.get():
            messagebox.showinfo("尚未載入音樂", "請先在「素材與 AI 歌詞」選擇音樂檔，即可播放同步對軸預覽！")
            return
        cur_t = float(self.preview_time.get())
        if cur_t >= self.audio_duration - 0.1:
            cur_t = 0.0
            self.preview_time.set(0.0)
        ok = self.audio_player.play(cur_t)
        if not ok:
            messagebox.showwarning("播音失敗", "無法啟動本機音訊播放，請確認系統喇叭裝置正常或執行「安裝進階套件.bat」。")
            return
        self.btn_play_preview.config(text="⏸  暫停預覽", bg=self.COLOR_DANGER)
        self._schedule_playback_tick()

    def stop_preview_playback(self):
        if self._play_loop_id is not None:
            try:
                self.root.after_cancel(self._play_loop_id)
            except Exception:
                pass
            self._play_loop_id = None
        if self.audio_player.is_playing:
            cur_t = self.audio_player.current_time()
            self.audio_player.stop()
            self.preview_time.set(cur_t)
            self._update_time_label(cur_t)
            self.redraw_scrubber()
            self.update_live_preview()
        if hasattr(self, "btn_play_preview"):
            self.btn_play_preview.config(text="▶  播放預覽", bg=self.COLOR_PRIMARY)

    def _schedule_playback_tick(self):
        if not self.audio_player.is_playing:
            return
        cur_t = self.audio_player.current_time()

        # 9:16 短片預覽區間循環試聽（挑副歌起終點超直覺）
        if self.preview_mode == "short" and self.short_loop_preview.get():
            s_rng, e_rng = self._get_short_time_range(self.audio_duration)
            if cur_t >= e_rng - 0.06:
                self.audio_player.play(s_rng)
                cur_t = s_rng

        if cur_t >= self.audio_duration - 0.05:
            self.preview_time.set(self.audio_duration)
            self._update_time_label(self.audio_duration)
            self.redraw_scrubber()
            self.update_live_preview()
            self.stop_preview_playback()
            return

        self.preview_time.set(cur_t)
        self._update_time_label(cur_t)
        self.redraw_scrubber()
        self.update_live_preview()
        self._highlight_active_lyric_line(cur_t)
        self._play_loop_id = self.root.after(40, self._schedule_playback_tick)

    def _update_time_label(self, cur_sec: float):
        m, s = int(cur_sec // 60), cur_sec % 60
        tm, ts = int(self.audio_duration // 60), self.audio_duration % 60
        self.lbl_preview_time.config(text=f"{m:02d}:{s:04.1f} / {tm:02d}:{ts:04.1f}")

    # ==================== 自訂波形進度軌道 ====================
    def redraw_scrubber(self):
        if not hasattr(self, "canvas_scrubber"):
            return
        c = self.canvas_scrubber
        w = c.winfo_width()
        h = c.winfo_height()
        if w < 20 or h < 10:
            return
        c.delete("all")

        c1, c2, _ = get_theme_colors(self.wave_color.get())
        hex_main = f"#{c1[0]:02x}{c1[1]:02x}{c1[2]:02x}"
        hex_played = "#6366F1" if c1 == (255, 255, 255) else hex_main

        pad = 10
        usable_w = max(1, w - pad * 2)
        ratio = min(max(float(self.preview_time.get()) / max(0.1, self.audio_duration), 0.0), 1.0) if self.audio_duration > 0 else 0.0
        play_x = pad + ratio * usable_w
        cy = h // 2

        # 若啟用雙重輸出或在 9:16 短片預覽模式，在波形軌道上標示切片區間高亮帶
        if self.audio_duration > 0 and (self.preview_mode == "short" or self.enable_dual_short.get()):
            s_rng, e_rng = self._get_short_time_range(self.audio_duration)
            x_s = pad + (s_rng / self.audio_duration) * usable_w
            x_e = pad + (e_rng / self.audio_duration) * usable_w
            c.create_rectangle(x_s, 2, x_e, h - 2, fill="#0D2F2A", outline="#10B981", width=1)

        # 繪製音訊波形輪廓（若有載入音樂）
        if self.cached_wave_envelope is not None and len(self.cached_wave_envelope) > 0:
            bins = self.cached_wave_envelope
            n = len(bins)
            step = usable_w / n
            for i, amp in enumerate(bins):
                bx = pad + i * step
                bh = max(2, int(amp * (h * 0.40)))
                col = hex_played if bx <= play_x else "#2A3352"
                c.create_line(bx, cy - bh, bx, cy + bh, fill=col, width=max(1, int(step * 0.55)))
        else:
            # 尚未載入音樂時顯示細緻中線軌道
            c.create_line(pad, cy, w - pad, cy, fill="#242C47", width=4, capstyle="round")

        # 在波形軌道頂部繪製每句歌詞的進點刻度（一眼對照波形起伏與歌詞進場！）
        if self.audio_duration > 0 and hasattr(self, "txt_lyrics"):
            try:
                subs_marks, _ = self._get_cached_subtitles()
                for s_sec, _, _ in subs_marks:
                    if 0.0 <= s_sec <= self.audio_duration:
                        mx = pad + (s_sec / self.audio_duration) * usable_w
                        tick_col = "#34D399" if mx <= play_x else "#38BDF8"
                        c.create_line(mx, 2, mx, 6, fill=tick_col, width=1)
            except Exception:
                pass

        # 已播放高亮軌道線與播頭
        if play_x > pad + 1:
            c.create_line(pad, cy, play_x, cy, fill=hex_played, width=3, capstyle="round")
        c.create_oval(play_x - 6, cy - 6, play_x + 6, cy + 6, fill="#FFFFFF", outline=hex_played, width=2)

    def _scrubber_x_to_sec(self, x: float) -> float:
        w = self.canvas_scrubber.winfo_width()
        pad = 10
        usable_w = max(1, w - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / usable_w))
        return ratio * self.audio_duration

    def _preview_frame_only(self, target_sec: float):
        target_sec = max(0.0, min(self.audio_duration, float(target_sec))) if self.audio_duration > 0 else max(0.0, float(target_sec))
        self.preview_time.set(target_sec)
        self._update_time_label(target_sec)
        self.redraw_scrubber()
        self.update_live_preview()
        self._highlight_active_lyric_line(target_sec)

    def on_scrubber_press(self, event):
        if self.audio_duration <= 0:
            return
        self._scrub_was_playing = self.audio_player.is_playing
        if self._scrub_was_playing:
            if self._play_loop_id is not None:
                try:
                    self.root.after_cancel(self._play_loop_id)
                except Exception:
                    pass
                self._play_loop_id = None
            self.audio_player.stop()
        self._preview_frame_only(self._scrubber_x_to_sec(event.x))

    def on_scrubber_motion(self, event):
        if self.audio_duration <= 0:
            return
        self._preview_frame_only(self._scrubber_x_to_sec(event.x))

    def on_scrubber_release(self, event):
        if self.audio_duration <= 0:
            return
        target = self._scrubber_x_to_sec(event.x)
        was_playing = getattr(self, "_scrub_was_playing", False)
        self._scrub_was_playing = False
        self._preview_frame_only(target)
        if was_playing:
            self.start_preview_playback()

    def jump_adjacent_lyric(self, direction: int):
        """快速跳至上一句／下一句歌詞抽查全曲對軸（播放中保留 0.3s 前導聽人聲進點，暫停時直顯該句畫面）。"""
        if not HAS_ALIGNER:
            return
        lines = self.txt_lyrics.get("1.0", tk.END).splitlines()
        cues = []
        for i, ln in enumerate(lines, start=1):
            ts = lyrics_aligner.extract_line_timestamp(ln)
            if ts is not None:
                cues.append((ts, i))
        if not cues:
            self.lbl_status.config(text="⚠ 歌詞框尚無時間軸，請先執行 AI 對齊或載入字幕", fg=self.COLOR_WARN)
            return
        cues.sort(key=lambda x: x[0])
        cur_t = float(self.preview_time.get())
        playing = self.audio_player.is_playing

        chosen = None
        if direction > 0:
            thresh = cur_t + (0.45 if playing else 0.05)
            for ts, ln_no in cues:
                if ts > thresh:
                    chosen = (ts, ln_no)
                    break
            if chosen is None:
                chosen = cues[-1]
        else:
            thresh = cur_t - (0.45 if playing else 0.15)
            for ts, ln_no in reversed(cues):
                if ts < thresh:
                    chosen = (ts, ln_no)
                    break
            if chosen is None:
                chosen = cues[0]

        ts_target, ln_no = chosen
        seek_t = max(0.0, ts_target - 0.30) if playing else (ts_target + 0.12)
        self.seek_to(seek_t)
        self.txt_lyrics.see(f"{ln_no}.0")
        arrow = "⏭ 下一句" if direction > 0 else "⏮ 上一句"
        self.lbl_status.config(
            text=f"{arrow}：第 {ln_no} 行 ({lyrics_aligner.format_timestamp_mmss(ts_target, True)})",
            fg="#38BDF8",
        )

    # ==================== 歌詞互動：雙擊即聽對軸 & 播放跟隨高亮 ====================
    def on_lyrics_double_click(self, event):
        if not HAS_ALIGNER:
            return
        idx = self.txt_lyrics.index(f"@{event.x},{event.y}")
        line_num = idx.split(".")[0]
        line_text = self.txt_lyrics.get(f"{line_num}.0", f"{line_num}.end")
        ts = lyrics_aligner.extract_line_timestamp(line_text)
        if ts is not None:
            # 雙擊某句歌詞時，提前 0.3 秒進點並直接開始播音，立刻聽音確認字幕有沒有對上！
            if self.audio_duration > 0 and self.audio_path.get():
                pre_roll = max(0.0, ts - 0.30)
                self.seek_to(pre_roll)
                if not self.audio_player.is_playing:
                    self.start_preview_playback()
                self.lbl_status.config(
                    text=f"🎧 即時試聽第 {line_num} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)}) 對軸中...",
                    fg="#34D399",
                )
            else:
                self.seek_to(ts + 0.12)
                self.lbl_status.config(text=f"🎯 已跳轉至第 {line_num} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)})", fg="#38BDF8")
            return "break"

    def _highlight_active_lyric_line(self, cur_t: float):
        if not HAS_ALIGNER:
            return
        lines = self.txt_lyrics.get("1.0", tk.END).splitlines()
        best_line = None
        best_ts = -1.0
        for i, ln in enumerate(lines, start=1):
            ts = lyrics_aligner.extract_line_timestamp(ln)
            if ts is not None and ts <= cur_t + 0.05 and ts >= best_ts:
                best_ts = ts
                best_line = i

        if best_line == self.last_highlighted_line:
            return
        self.last_highlighted_line = best_line
        self.txt_lyrics.tag_remove("active_line", "1.0", tk.END)
        if best_line is not None:
            self.txt_lyrics.tag_add("active_line", f"{best_line}.0", f"{best_line}.end+1c")
            self.txt_lyrics.see(f"{best_line}.0")

    def clean_suno_tags_action(self):
        if not HAS_ALIGNER:
            return
        raw = self.txt_lyrics.get("1.0", tk.END).strip()
        if not raw:
            return
        cleaned = lyrics_aligner.clean_suno_tags_preserve_timestamps(raw)
        self.txt_lyrics.delete("1.0", tk.END)
        self.txt_lyrics.insert("1.0", cleaned)
        self.lbl_status.config(text="🧹 已清理 Suno 結構標籤（如 [Verse] / [Chorus]）與空行", fg=self.COLOR_ACCENT)
        self.update_live_preview()

    # ==================== 預覽拖曳 & 智慧吸附對齊（支援主片與 9:16 短片獨立座標） ====================
    def _get_cd_diameter(self) -> int:
        return CD_SIZE_MAP.get(self.cd_size_label.get(), 200)

    def _get_active_aspect_and_offsets(self):
        if self.preview_mode == "short":
            return (
                "9:16 直式 (1080x1920)",
                self.short_cd_offset_x_val,
                self.short_cd_offset_y_val,
                self.short_pb_offset_x_val,
                self.short_pb_offset_y_val,
                self.short_sub_offset_x_val,
                self.short_sub_offset_y_val,
                self.short_wave_offset_y_val,
                self.short_enable_cd.get(),
                self.short_enable_wave.get(),
                self.short_enable_pb.get(),
            )
        return (
            self.aspect_ratio.get(),
            self.cd_offset_x_val,
            self.cd_offset_y_val,
            self.pb_offset_x_val,
            self.pb_offset_y_val,
            self.sub_offset_x_val,
            self.sub_offset_y_val,
            self.wave_offset_y_val,
            self.enable_cd.get(),
            self.enable_wave.get(),
            self.enable_pb.get(),
        )

    def _event_to_canvas_xy(self, event):
        aspect_label = "9:16 直式 (1080x1920)" if self.preview_mode == "short" else self.aspect_ratio.get()
        W, H = get_canvas_size(aspect_label)
        scale_ratio = self.preview_disp_w / max(1, W)
        mx = (event.x - self.preview_pad_x) / max(1e-6, scale_ratio)
        my = (event.y - self.preview_pad_y) / max(1e-6, scale_ratio)
        return mx, my, W, H, scale_ratio

    def _hit_test_target(self, mx, my, W, H):
        cd_diam = self._get_cd_diameter()
        _, cd_ox, cd_oy, pb_ox, pb_oy, _, _, w_oy, en_cd, en_wave, en_pb = self._get_active_aspect_and_offsets()
        cd_x, cd_y, pb_x1, pb_y, pb_w, wave_cy, _ = get_default_layout_positions(
            W, H, cd_ox, cd_oy, pb_ox, pb_oy, w_oy, cd_diameter=cd_diam
        )
        if en_cd and (cd_x <= mx <= cd_x + cd_diam) and (cd_y <= my <= cd_y + cd_diam + 30):
            return "cd"
        if en_pb and (pb_x1 - 20 <= mx <= pb_x1 + pb_w + 20) and (pb_y - 55 <= my <= pb_y + 25):
            return "pb"
        if self.last_sub_bbox and (self.last_sub_bbox[0] <= mx <= self.last_sub_bbox[2]) and (self.last_sub_bbox[1] <= my <= self.last_sub_bbox[3]):
            return "sub"
        if en_wave and (wave_cy - 90 <= my <= wave_cy + 90):
            return "wave"
        return None

    def on_preview_hover(self, event):
        if self.dragging_target:
            return
        mx, my, W, H, _ = self._event_to_canvas_xy(event)
        target = self._hit_test_target(mx, my, W, H)
        if target != self.hover_target:
            self.hover_target = target
            self._draw_preview_guides()
        if target in ("cd", "pb", "sub"):
            self.canvas_monitor.config(cursor="fleur")
        elif target == "wave":
            self.canvas_monitor.config(cursor="sb_v_double_arrow")
        else:
            self.canvas_monitor.config(cursor="")

    def on_preview_leave(self, _):
        if not self.dragging_target and self.hover_target is not None:
            self.hover_target = None
            self._draw_preview_guides()

    def on_preview_drag_start(self, event):
        mx, my, W, H, _ = self._event_to_canvas_xy(event)
        target = self._hit_test_target(mx, my, W, H)
        if target:
            self.dragging_target = target
            self.drag_start_x, self.drag_start_y = event.x, event.y
            self.snap_guide_v = False
            self.snap_guide_h = False

    def on_preview_drag_motion(self, event):
        if not self.dragging_target:
            return
        _, _, W, H, scale_ratio = self._event_to_canvas_xy(event)
        dx = (event.x - self.drag_start_x) / max(1e-6, scale_ratio)
        dy = (event.y - self.drag_start_y) / max(1e-6, scale_ratio)
        snap = self.enable_snap.get()
        snap_th = 14
        self.snap_guide_v = False
        self.snap_guide_h = False
        cd_diam = self._get_cd_diameter()
        is_short = self.preview_mode == "short"

        if self.dragging_target == "cd":
            cx_v = self.short_cd_offset_x_val if is_short else self.cd_offset_x_val
            cy_v = self.short_cd_offset_y_val if is_short else self.cd_offset_y_val
            cx_v = int(np.clip(cx_v + dx, -1400, 1400))
            cy_v = int(np.clip(cy_v + dy, -1400, 1400))
            if snap:
                base_cd_x, base_cd_y, *_ = get_default_layout_positions(W, H, 0, 0, 0, 0, 0, cd_diameter=cd_diam)
                if abs((base_cd_x + cx_v + cd_diam // 2) - W // 2) <= snap_th:
                    cx_v = (W // 2 - cd_diam // 2) - base_cd_x
                    self.snap_guide_v = True
                if abs((base_cd_y + cy_v + cd_diam // 2) - H // 2) <= snap_th:
                    cy_v = (H // 2 - cd_diam // 2) - base_cd_y
                    self.snap_guide_h = True
            self.drag_start_x, self.drag_start_y = event.x, event.y
            if is_short:
                self.short_cd_offset_x_val, self.short_cd_offset_y_val = cx_v, cy_v
            else:
                self.cd_offset_x_val, self.cd_offset_y_val = cx_v, cy_v
                self.cd_offset_x.set(f"{cx_v:+d}px" if cx_v != 0 else "0 (預設)")
                self.cd_offset_y.set(f"{cy_v:+d}px" if cy_v != 0 else "0 (預設)")

        elif self.dragging_target == "pb":
            px_v = self.short_pb_offset_x_val if is_short else self.pb_offset_x_val
            py_v = self.short_pb_offset_y_val if is_short else self.pb_offset_y_val
            px_v = int(np.clip(px_v + dx, -1200, 1400))
            py_v = int(np.clip(py_v + dy, -1400, 400))
            if snap:
                _, _, base_pb_x1, _, pb_w, _, _ = get_default_layout_positions(W, H, 0, 0, 0, 0, 0, cd_diameter=cd_diam)
                if abs((base_pb_x1 + px_v + pb_w // 2) - W // 2) <= snap_th:
                    px_v = (W // 2 - pb_w // 2) - base_pb_x1
                    self.snap_guide_v = True
            self.drag_start_x, self.drag_start_y = event.x, event.y
            if is_short:
                self.short_pb_offset_x_val, self.short_pb_offset_y_val = px_v, py_v
            else:
                self.pb_offset_x_val, self.pb_offset_y_val = px_v, py_v
                self.pb_offset_x.set(f"{px_v:+d}px" if px_v != 0 else "0 (預設)")
                self.pb_offset_y.set(f"{py_v:+d}px" if py_v != 0 else "0 (預設)")

        elif self.dragging_target == "sub":
            sx_v = self.short_sub_offset_x_val if is_short else self.sub_offset_x_val
            sy_v = self.short_sub_offset_y_val if is_short else self.sub_offset_y_val
            sx_v = int(np.clip(sx_v + dx, -800, 800))
            sy_v = int(np.clip(sy_v + dy, -1200, 400))
            if snap and abs(sx_v) <= snap_th:
                sx_v = 0
                self.snap_guide_v = True
            self.drag_start_x, self.drag_start_y = event.x, event.y
            if is_short:
                self.short_sub_offset_x_val, self.short_sub_offset_y_val = sx_v, sy_v
            else:
                self.sub_offset_x_val, self.sub_offset_y_val = sx_v, sy_v
                self.sub_offset_x.set(f"{sx_v:+d}px" if sx_v != 0 else "0 (預設)")
                self.sub_offset_y.set(f"{sy_v:+d}px" if sy_v != 0 else "0 (預設)")

        elif self.dragging_target == "wave":
            wy_v = self.short_wave_offset_y_val if is_short else self.wave_offset_y_val
            wy_v = int(np.clip(wy_v + dy, -700, 700))
            if snap and abs(wy_v) <= snap_th:
                wy_v = 0
                self.snap_guide_h = True
            self.drag_start_y = event.y
            if is_short:
                self.short_wave_offset_y_val = wy_v
            else:
                self.wave_offset_y_val = wy_v
                self.wave_offset_y.set(f"{wy_v:+d}px" if wy_v != 0 else "0 (預設)")

        self.update_live_preview()

    def on_preview_drag_stop(self, event):
        self.dragging_target = None
        self.snap_guide_v = False
        self.snap_guide_h = False
        self._draw_preview_guides()

    def _draw_preview_guides(self):
        """在預覽畫布上繪製輕量元件提示框、中線吸附參考線與拖曳座標 HUD。"""
        c = self.canvas_monitor
        c.delete("guide")
        target = self.dragging_target or self.hover_target
        if not target:
            return

        aspect_label, cd_ox, cd_oy, pb_ox, pb_oy, sub_ox, sub_oy, w_oy, *_ = self._get_active_aspect_and_offsets()
        W, H = get_canvas_size(aspect_label)
        s = self.preview_disp_w / max(1, W)

        def _to_disp(x, y):
            return self.preview_pad_x + x * s, self.preview_pad_y + y * s

        # 吸附對齊輔助線
        if self.dragging_target:
            if self.snap_guide_v:
                cx, _ = _to_disp(W / 2, 0)
                c.create_line(cx, self.preview_pad_y, cx, self.preview_pad_y + self.preview_disp_h, fill="#22D3EE", dash=(4, 4), width=1, tags="guide")
            if self.snap_guide_h:
                _, cy = _to_disp(0, H / 2)
                c.create_line(self.preview_pad_x, cy, self.preview_pad_x + self.preview_disp_w, cy, fill="#22D3EE", dash=(4, 4), width=1, tags="guide")

        # 目標元素柔和虛線框 + 標籤
        label_map = {"cd": "💿 黑膠 CD", "sub": "📝 字幕區", "pb": "⏱️ 進度條", "wave": "🌊 動態聲浪"}
        bbox = None
        if target == "cd":
            bbox = self.last_cd_bbox
        elif target == "sub":
            bbox = self.last_sub_bbox
        elif target == "pb":
            bbox = self.last_pb_bbox
        elif target == "wave":
            _, _, _, _, _, wcy, _ = get_default_layout_positions(W, H, cd_ox, cd_oy, pb_ox, pb_oy, w_oy, self._get_cd_diameter())
            bbox = (40, wcy - 65, W - 40, wcy + 65)

        if bbox:
            x1, y1 = _to_disp(bbox[0], bbox[1])
            x2, y2 = _to_disp(bbox[2], bbox[3])
            outline_col = "#22D3EE" if self.dragging_target else "#818CF8"
            c.create_rectangle(x1, y1, x2, y2, outline=outline_col, dash=(4, 3), width=1, tags="guide")
            c.create_text(x1 + 4, max(self.preview_pad_y + 10, y1 - 10), text=label_map.get(target, ""), fill=outline_col, font=("Microsoft JhengHei UI", 8, "bold"), anchor="w", tags="guide")

        # 拖曳即時座標 HUD
        if self.dragging_target:
            prefix = "直式 " if self.preview_mode == "short" else ""
            hud_map = {
                "cd": f"{prefix}CD X:{cd_ox:+d} Y:{cd_oy:+d}",
                "sub": f"{prefix}字幕 X:{sub_ox:+d} Y:{sub_oy:+d}",
                "pb": f"{prefix}進度條 X:{pb_ox:+d} Y:{pb_oy:+d}",
                "wave": f"{prefix}聲浪 Y:{w_oy:+d}",
            }
            hud_txt = hud_map.get(self.dragging_target, "")
            hx = self.preview_pad_x + self.preview_disp_w - 8
            hy = self.preview_pad_y + 14
            c.create_rectangle(hx - 154, hy - 10, hx + 4, hy + 10, fill="#090B12", outline="#38BDF8", tags="guide")
            c.create_text(hx - 75, hy, text=hud_txt, fill="#E0F2FE", font=("Consolas", 8, "bold"), tags="guide")

    def reset_short_positions(self):
        self.short_cd_offset_x_val = self.short_cd_offset_y_val = 0
        self.short_pb_offset_x_val = self.short_pb_offset_y_val = 0
        self.short_sub_offset_x_val = self.short_sub_offset_y_val = 0
        self.short_wave_offset_y_val = 0
        self.lbl_status.config(text="↺ 已重置 9:16 直式短影音專屬元件位置", fg=self.COLOR_ACCENT)
        if self.preview_mode == "short":
            self.update_live_preview()

    def reset_all_positions(self):
        self.cd_offset_x_val = self.cd_offset_y_val = 0
        self.pb_offset_x_val = self.pb_offset_y_val = 0
        self.sub_offset_x_val = self.sub_offset_y_val = 0
        self.wave_offset_y_val = 0
        for var in (self.cd_offset_x, self.cd_offset_y, self.pb_offset_x, self.pb_offset_y, self.sub_offset_x, self.sub_offset_y, self.wave_offset_y):
            var.set("0 (預設)")
        self.lbl_status.config(text="↺ 已重置所有元件為預設居中座標", fg=self.COLOR_ACCENT)
        self.update_live_preview()

    def on_combo_cd_offset_change(self, event=None):
        self.cd_offset_x_val = self.parse_offset(self.cd_offset_x.get())
        self.cd_offset_y_val = self.parse_offset(self.cd_offset_y.get())
        self.update_live_preview()

    def on_combo_wave_offset_change(self, event=None):
        self.wave_offset_y_val = self.parse_offset(self.wave_offset_y.get())
        self.update_live_preview()

    def on_combo_pb_offset_change(self, event=None):
        self.pb_offset_x_val = self.parse_offset(self.pb_offset_x.get())
        self.pb_offset_y_val = self.parse_offset(self.pb_offset_y.get())
        self.update_live_preview()

    def on_combo_sub_offset_change(self, event=None):
        self.sub_offset_x_val = self.parse_offset(self.sub_offset_x.get())
        self.sub_offset_y_val = self.parse_offset(self.sub_offset_y.get())
        self.update_live_preview()

    def parse_offset(self, val_str):
        try:
            cleaned = val_str.replace("px", "").replace("(預設)", "").replace("+", "").strip()
            return int(cleaned)
        except Exception:
            return 0

    # ==================== 檔案與快取載入 ====================
    def on_aspect_change(self, event=None):
        self.cached_atmo_key = None
        v_path = self.visual_path.get()
        if v_path and os.path.exists(v_path):
            self.load_visual_cache(v_path)
        self.update_live_preview()

    def browse_file(self, var, file_types):
        path = filedialog.askopenfilename(filetypes=file_types)
        if path:
            self._handle_file_selected(var, path)

    def on_drop(self, event, var):
        path = event.data.strip("{}")
        if os.path.exists(path):
            self._handle_file_selected(var, path)

    def _handle_file_selected(self, var, path):
        var.set(path)
        if var == self.audio_path:
            # 歌名空白時自動填入音樂檔名
            if not self.song_title.get().strip():
                stem = os.path.splitext(os.path.basename(path))[0]
                self.song_title.set(stem)
            self.load_audio_cache(path)
            self.lbl_status.config(text=f"🎵 已載入音訊：{os.path.basename(path)}", fg=self.COLOR_ACCENT)
        elif var == self.visual_path:
            self.load_visual_cache(path)
            self.cached_cd_key = None
            self.lbl_status.config(text=f"🖼️ 已載入視覺背景：{os.path.basename(path)}", fg=self.COLOR_ACCENT)
        elif var == self.short_visual_path:
            self.load_short_visual_cache(path)
            self.lbl_status.config(text=f"📱 已載入短影音直版素材：{os.path.basename(path)}（已自動切換為 9:16 短片預覽）", fg=self.COLOR_ACCENT)
            self.set_preview_mode("short")
            return
        elif var == self.cd_cover_path:
            self.cached_cd_key = None
        self.cached_bg_treated_key = None
        self._refresh_dual_short_ui()
        self.update_live_preview()

    def browse_output_dir(self):
        folder = filedialog.askdirectory()
        if folder:
            self.output_dir.set(folder)

    def open_output_dir(self):
        out_dir = self.output_dir.get().strip()
        if out_dir and os.path.isdir(out_dir):
            if sys.platform == "win32":
                os.startfile(out_dir)
            else:
                subprocess.Popen(["xdg-open", out_dir])

    def load_audio_cache(self, path):
        self.stop_preview_playback()
        temp_v = None
        clip = None
        try:
            try:
                clip = AudioFileClip(path)
            except Exception:
                temp_v = VideoFileClip(path)
                clip = temp_v.audio

            self.audio_duration = float(clip.duration or 0.0)
            self.preview_time.set(0.0)
            self._update_time_label(0.0)

            raw_sound = clip.to_soundarray(fps=self.cached_sr)
            mono = raw_sound.mean(axis=1).astype(np.float32) if raw_sound.ndim > 1 else raw_sound.astype(np.float32)
            self.cached_audio_data = mono
            self.audio_player.set_audio_data(path, mono, self.cached_sr, self.audio_duration)

            # 計算 160 格波形輪廓給預覽軌道
            n_bins = 160
            if len(mono) >= n_bins:
                chunk_sz = len(mono) // n_bins
                trimmed = np.abs(mono[: chunk_sz * n_bins]).reshape(n_bins, chunk_sz)
                env = trimmed.max(axis=1)
                peak = float(env.max()) or 1.0
                self.cached_wave_envelope = np.power(env / peak, 0.75)
            else:
                self.cached_wave_envelope = None
            self.redraw_scrubber()
        except Exception:
            self.audio_duration = 0.0
            self.cached_audio_data = None
            self.cached_wave_envelope = None
            self.redraw_scrubber()
        finally:
            try:
                if clip is not None:
                    clip.close()
                if temp_v is not None:
                    temp_v.close()
            except Exception:
                pass

    def load_visual_cache(self, path):
        try:
            W, H = get_canvas_size(self.aspect_ratio.get())
            if path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                clip = VideoFileClip(path)
                frame = clip.get_frame(0)
                clip.close()
                raw_img = Image.fromarray(frame).convert("RGBA")
            else:
                raw_img = Image.open(path).convert("RGBA")
            self.cached_bg_raw = cover_resize(raw_img, W, H, resample=Image.BILINEAR)
            self.cached_bg_size = (W, H)
        except Exception:
            self.cached_bg_raw = None
            self.cached_bg_size = None

    def load_short_visual_cache(self, path):
        try:
            W, H = 1080, 1920
            if path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                clip = VideoFileClip(path)
                frame = clip.get_frame(0)
                clip.close()
                raw_img = Image.fromarray(frame).convert("RGBA")
            else:
                raw_img = Image.open(path).convert("RGBA")
            self.cached_short_bg_raw = cover_resize(raw_img, W, H, resample=Image.BILINEAR)
            self.cached_short_bg_size = (W, H)
        except Exception:
            self.cached_short_bg_raw = None
            self.cached_short_bg_size = None

    # ==================== 短影音切片時間軸與雙重預覽輔助 ====================
    def _parse_time_str(self, val_str: str) -> float:
        s = str(val_str or "").strip()
        if not s:
            return 0.0
        try:
            parts = s.split(":")
            if len(parts) == 2:
                return max(0.0, int(parts[0]) * 60 + float(parts[1]))
            if len(parts) == 3:
                return max(0.0, int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2]))
            return max(0.0, float(s))
        except Exception:
            return 0.0

    def _format_mmss_short(self, sec: float) -> str:
        sec = max(0.0, float(sec))
        return f"{int(sec // 60):02d}:{sec % 60:04.1f}"

    def _get_short_time_range(self, total_dur: float = 0.0):
        s_t = self._parse_time_str(self.short_start_str.get())
        e_t = self._parse_time_str(self.short_end_str.get())
        if total_dur > 0:
            s_t = min(max(0.0, s_t), max(0.0, total_dur - 1.0))
            e_t = min(max(s_t + 1.0, e_t), total_dur)
        else:
            if e_t <= s_t:
                e_t = s_t + 30.0
        return round(s_t, 2), round(e_t, 2)

    def _set_short_boundary(self, which: str):
        cur_t = max(0.0, float(self.preview_time.get()))
        txt = self._format_mmss_short(cur_t)
        if which == "start":
            self.short_start_str.set(txt)
            # 若終點小於起點，自動把終點設在起點後 30 秒
            e_t = self._parse_time_str(self.short_end_str.get())
            if e_t <= cur_t + 1.0:
                new_e = cur_t + 30.0
                if self.audio_duration > 0:
                    new_e = min(self.audio_duration, new_e)
                self.short_end_str.set(self._format_mmss_short(new_e))
        else:
            self.short_end_str.set(txt)
        self._refresh_dual_short_ui()

    def _set_short_duration_from_start(self, add_sec: int):
        s_t = self._parse_time_str(self.short_start_str.get())
        e_t = s_t + float(add_sec)
        if self.audio_duration > 0:
            e_t = min(self.audio_duration, e_t)
        self.short_end_str.set(self._format_mmss_short(e_t))
        self._refresh_dual_short_ui()

    def _refresh_dual_short_ui(self):
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        dur = max(0.0, e_t - s_t)
        subs, _ = self._get_cached_subtitles() if hasattr(self, "txt_lyrics") else ([], {})
        in_range = sum(1 for (ss, ee, _) in subs if ee > s_t and ss < e_t)
        if hasattr(self, "lbl_short_summary"):
            self.lbl_short_summary.config(text=f"切片長度：{dur:.1f} 秒 ｜ 涵蓋 {in_range} 句歌詞")
        self.redraw_scrubber()

        if hasattr(self, "lbl_dual_badge") and hasattr(self, "btn_convert"):
            if self.enable_dual_short.get():
                src_note = "自訂直版圖影" if self.short_visual_path.get().strip() else "自動裁切主背景"
                self.lbl_dual_badge.config(
                    text=f"📱 雙重輸出已開啟：同步產出 9:16 短片 ({self._format_mmss_short(s_t)}~{self._format_mmss_short(e_t)}・{src_note})"
                )
                if not self.lbl_dual_badge.winfo_ismapped():
                    self.lbl_dual_badge.pack(before=self.btn_convert, fill="x", padx=12, pady=(0, 6))
            else:
                if self.lbl_dual_badge.winfo_ismapped():
                    self.lbl_dual_badge.pack_forget()

    def set_preview_mode(self, mode: str):
        mode = "short" if mode == "short" else "main"
        self.preview_mode = mode
        if mode == "short":
            sv = self.short_visual_path.get().strip()
            if sv and os.path.exists(sv):
                self.load_short_visual_cache(sv)
            s_t, _ = self._get_short_time_range(self.audio_duration)
            if self.audio_duration > 0:
                cur_t = float(self.preview_time.get())
                _, e_t = self._get_short_time_range(self.audio_duration)
                if cur_t < s_t or cur_t > e_t:
                    self.preview_time.set(s_t)
                    self._update_time_label(s_t)
                    if self.audio_player.is_playing:
                        self.audio_player.play(s_t)
            if hasattr(self, "btn_mon_main"):
                self.btn_mon_main.config(bg=self.COLOR_INPUT, fg=self.COLOR_TEXT_MUTED)
                self.btn_mon_short.config(bg="#059669", fg="#FFFFFF")
            if hasattr(self, "btn_toggle_short_prev"):
                self.btn_toggle_short_prev.config(text="↩  切回主片畫布預覽", bg="#7C2D12")
            self.lbl_status.config(text=f"📱 9:16 短片預覽模式（起點 {self._format_mmss_short(s_t)}，可獨立拖曳元件、按空白鍵循環試聽）", fg="#34D399")
        else:
            if hasattr(self, "btn_mon_main"):
                self.btn_mon_main.config(bg=self.COLOR_PRIMARY, fg="#FFFFFF")
                self.btn_mon_short.config(bg=self.COLOR_INPUT, fg=self.COLOR_TEXT_MUTED)
            if hasattr(self, "btn_toggle_short_prev"):
                self.btn_toggle_short_prev.config(text="👁️  預覽 9:16 直式切片 (可獨立拖曳)", bg="#312E81")
            self.lbl_status.config(text="🖥️ 已切回主片預覽模式", fg=self.COLOR_ACCENT)
        self.cached_bg_treated_key = None
        self.cached_cd_key = None
        self.redraw_scrubber()
        self.update_live_preview()

    def toggle_short_preview_mode(self):
        self.set_preview_mode("short" if self.preview_mode == "main" else "main")

    def _slice_subtitles_and_words(self, subtitles, word_map, start_t: float, end_t: float):
        clip_dur = max(0.5, end_t - start_t)
        sliced_subs = []
        sliced_wmap = {}
        for s_sec, e_sec, ly_text in subtitles:
            if e_sec <= start_t or s_sec >= end_t:
                continue
            ns = round(max(0.0, s_sec - start_t), 2)
            ne = round(min(clip_dur, e_sec - start_t), 2)
            if ne <= ns + 0.08:
                continue
            sliced_subs.append((ns, ne, ly_text))
            orig_words = word_map.get((round(float(s_sec), 2), ly_text.strip()))
            if orig_words:
                nw = []
                for w in orig_words:
                    ws = max(0.0, float(w["start"]) - start_t)
                    we = min(clip_dur, float(w["end"]) - start_t)
                    if we > ws + 0.01:
                        nw.append({"word": w["word"], "start": round(ws, 3), "end": round(we, 3)})
                if nw:
                    sliced_wmap[(round(ns, 2), ly_text.strip())] = nw
        return sliced_subs, sliced_wmap

    def _slice_export_lines_for_range(self, export_lines, start_t: float, end_t: float):
        clip_dur = max(0.5, end_t - start_t)
        out = []
        for item in export_lines:
            s_t = float(item["start"])
            e_t = float(item["end"])
            if e_t <= start_t or s_t >= end_t:
                continue
            ns = max(0.0, s_t - start_t)
            ne = min(clip_dur, e_t - start_t)
            if ne <= ns + 0.08:
                continue
            nw = []
            for w in item.get("words") or []:
                ws = max(0.0, float(w["start"]) - start_t)
                we = min(clip_dur, float(w["end"]) - start_t)
                if we > ws + 0.01:
                    nw.append({"word": w["word"], "start": ws, "end": we})
            out.append({"start": ns, "end": max(ns + 0.15, ne), "text": item["text"], "words": nw})
        return out

    def _get_preview_cd_assets(self, disc_diameter: int, accent_rgb):
        cd_src = self.cd_cover_path.get().strip() or self.visual_path.get().strip()
        key = (cd_src, disc_diameter, accent_rgb)
        if self.cached_cd_key == key and self.cached_cd_assets is not None:
            return self.cached_cd_assets

        cover_img = None
        try:
            if self.cd_cover_path.get().strip() and os.path.exists(self.cd_cover_path.get().strip()):
                cover_img = Image.open(self.cd_cover_path.get().strip()).convert("RGBA")
            elif self.cached_bg_raw is not None:
                cover_img = self.cached_bg_raw
        except Exception:
            cover_img = None

        self.cached_cd_assets = build_vinyl_cd_assets(cover_img, disc_diameter=disc_diameter, accent_rgb=accent_rgb)
        self.cached_cd_key = key
        return self.cached_cd_assets

    # ==================== 預設集 & 自動記憶設定 ====================
    def _collect_settings_dict(self):
        return {
            "aspect_ratio": self.aspect_ratio.get(),
            "wave_style": self.wave_style.get(),
            "wave_color": self.wave_color.get(),
            "font_size": self.font_size.get(),
            "custom_font_path": self.custom_font_path.get(),
            "subtitle_effect": self.subtitle_effect.get(),
            "sub_backdrop": self.sub_backdrop.get(),
            "enable_glow": self.enable_glow.get(),
            "enable_gpu": self.enable_gpu.get(),
            "enable_cd": self.enable_cd.get(),
            "cd_size_label": self.cd_size_label.get(),
            "enable_wave": self.enable_wave.get(),
            "enable_pb": self.enable_pb.get(),
            "bg_dim": self.bg_dim.get(),
            "bg_blur": self.bg_blur.get(),
            "enable_vignette": self.enable_vignette.get(),
            "enable_scrim": self.enable_scrim.get(),
            "enable_snap": self.enable_snap.get(),
            "cd_offset_x": self.cd_offset_x.get(),
            "cd_offset_y": self.cd_offset_y.get(),
            "wave_offset_y": self.wave_offset_y.get(),
            "pb_offset_x": self.pb_offset_x.get(),
            "pb_offset_y": self.pb_offset_y.get(),
            "sub_offset_x": self.sub_offset_x.get(),
            "sub_offset_y": self.sub_offset_y.get(),
            "output_dir": self.output_dir.get(),
            "output_fps": self.output_fps.get(),
            "quality_mode": self.quality_mode.get(),
            "align_model": self.align_model.get(),
            "align_lang": self.align_lang.get(),
            "align_voice_filter": self.align_voice_filter.get(),
            "align_vocal_sep": self.align_vocal_sep.get(),
            "enable_dual_short": self.enable_dual_short.get(),
            "short_visual_path": self.short_visual_path.get(),
            "short_start_str": self.short_start_str.get(),
            "short_end_str": self.short_end_str.get(),
            "short_font_size": self.short_font_size.get(),
            "short_sub_backdrop": self.short_sub_backdrop.get(),
            "short_enable_cd": self.short_enable_cd.get(),
            "short_enable_wave": self.short_enable_wave.get(),
            "short_enable_pb": self.short_enable_pb.get(),
            "short_enable_fade": self.short_enable_fade.get(),
            "short_loop_preview": self.short_loop_preview.get(),
            "short_cd_offset_x_val": self.short_cd_offset_x_val,
            "short_cd_offset_y_val": self.short_cd_offset_y_val,
            "short_pb_offset_x_val": self.short_pb_offset_x_val,
            "short_pb_offset_y_val": self.short_pb_offset_y_val,
            "short_sub_offset_x_val": self.short_sub_offset_x_val,
            "short_sub_offset_y_val": self.short_sub_offset_y_val,
            "short_wave_offset_y_val": self.short_wave_offset_y_val,
        }

    def _apply_settings_dict(self, data: dict):
        if "aspect_ratio" in data and data["aspect_ratio"] in ASPECT_PRESETS:
            self.aspect_ratio.set(data["aspect_ratio"])
        if "wave_style" in data and data["wave_style"] in WAVE_STYLES:
            self.wave_style.set(data["wave_style"])
        if "wave_color" in data and data["wave_color"] in COLOR_THEMES:
            self.wave_color.set(data["wave_color"])
        if "font_size" in data:
            self.font_size.set(data["font_size"])
        if "custom_font_path" in data:
            self.custom_font_path.set(data["custom_font_path"])
        if "subtitle_effect" in data:
            self.subtitle_effect.set(data["subtitle_effect"])
        if "sub_backdrop" in data:
            self.sub_backdrop.set(data["sub_backdrop"])
        if "enable_glow" in data:
            self.enable_glow.set(bool(data["enable_glow"]))
        if "enable_gpu" in data:
            self.enable_gpu.set(bool(data["enable_gpu"]))
        if "enable_cd" in data:
            self.enable_cd.set(bool(data["enable_cd"]))
        if "cd_size_label" in data and data["cd_size_label"] in CD_SIZE_MAP:
            self.cd_size_label.set(data["cd_size_label"])
        if "enable_wave" in data:
            self.enable_wave.set(bool(data["enable_wave"]))
        if "enable_pb" in data:
            self.enable_pb.set(bool(data["enable_pb"]))
        if "bg_dim" in data:
            self.bg_dim.set(int(data["bg_dim"]))
        if "bg_blur" in data:
            self.bg_blur.set(int(data["bg_blur"]))
        if "enable_vignette" in data:
            self.enable_vignette.set(bool(data["enable_vignette"]))
        if "enable_scrim" in data:
            self.enable_scrim.set(bool(data["enable_scrim"]))
        if "enable_snap" in data:
            self.enable_snap.set(bool(data["enable_snap"]))

        for attr_name in ("cd_offset_x", "cd_offset_y", "wave_offset_y", "pb_offset_x", "pb_offset_y", "sub_offset_x", "sub_offset_y"):
            if attr_name in data:
                getattr(self, attr_name).set(data[attr_name])

        if data.get("output_dir") and os.path.isdir(data["output_dir"]):
            self.output_dir.set(data["output_dir"])
        if "output_fps" in data:
            self.output_fps.set(data["output_fps"])
        if "quality_mode" in data:
            self.quality_mode.set(data["quality_mode"])
        if "align_model" in data:
            saved_key = str(data["align_model"]).split()[0].strip()
            opts = self._build_model_choices()
            matched = next((o for o in opts if o.startswith(saved_key + " ")), opts[1] if len(opts) > 1 else opts[0])
            self.align_model.set(matched)
        if "align_lang" in data:
            self.align_lang.set(data["align_lang"])
        if "align_voice_filter" in data:
            self.align_voice_filter.set(bool(data["align_voice_filter"]))
        if "align_vocal_sep" in data:
            self.align_vocal_sep.set(bool(data["align_vocal_sep"]))
        if "enable_dual_short" in data:
            self.enable_dual_short.set(bool(data["enable_dual_short"]))
        if "short_visual_path" in data and (not data["short_visual_path"] or os.path.exists(data["short_visual_path"])):
            self.short_visual_path.set(data["short_visual_path"])
        if "short_start_str" in data:
            self.short_start_str.set(data["short_start_str"])
        if "short_end_str" in data:
            self.short_end_str.set(data["short_end_str"])
        if "short_font_size" in data:
            self.short_font_size.set(data["short_font_size"])
        if "short_sub_backdrop" in data:
            self.short_sub_backdrop.set(data["short_sub_backdrop"])
        if "short_enable_cd" in data:
            self.short_enable_cd.set(bool(data["short_enable_cd"]))
        if "short_enable_wave" in data:
            self.short_enable_wave.set(bool(data["short_enable_wave"]))
        if "short_enable_pb" in data:
            self.short_enable_pb.set(bool(data["short_enable_pb"]))
        if "short_enable_fade" in data:
            self.short_enable_fade.set(bool(data["short_enable_fade"]))
        if "short_loop_preview" in data:
            self.short_loop_preview.set(bool(data["short_loop_preview"]))
        for k_attr in (
            "short_cd_offset_x_val", "short_cd_offset_y_val",
            "short_pb_offset_x_val", "short_pb_offset_y_val",
            "short_sub_offset_x_val", "short_sub_offset_y_val",
            "short_wave_offset_y_val",
        ):
            if k_attr in data:
                try:
                    setattr(self, k_attr, int(data[k_attr]))
                except Exception:
                    pass

        self.cd_offset_x_val = self.parse_offset(self.cd_offset_x.get())
        self.cd_offset_y_val = self.parse_offset(self.cd_offset_y.get())
        self.wave_offset_y_val = self.parse_offset(self.wave_offset_y.get())
        self.pb_offset_x_val = self.parse_offset(self.pb_offset_x.get())
        self.pb_offset_y_val = self.parse_offset(self.pb_offset_y.get())
        self.sub_offset_x_val = self.parse_offset(self.sub_offset_x.get())
        self.sub_offset_y_val = self.parse_offset(self.sub_offset_y.get())

        self.cached_atmo_key = None
        self.cached_cd_key = None
        if hasattr(self, "lbl_dim_val"):
            self.lbl_dim_val.config(text=f"{self.bg_dim.get()}%")
            self.lbl_blur_val.config(text=f"{self.bg_blur.get()} px")
        self._refresh_color_swatch()

    def apply_builtin_preset(self, preset_name: str):
        preset = BUILT_IN_PRESETS.get(preset_name)
        if not preset:
            return
        self._apply_settings_dict(preset)
        self.on_aspect_change()
        self.redraw_scrubber()
        self.lbl_status.config(text=f"✨ 已套用視覺風格模板：{preset_name}", fg=self.COLOR_ACCENT)

    def save_last_config(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self._collect_settings_dict(), f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def load_last_config(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    self._apply_settings_dict(json.load(f))
            except Exception:
                pass

    def save_session_state(self):
        """自動記住上次的工作進度（音訊、背景、直版素材、歌名、已對齊歌詞與紅字標記），重開免重做。"""
        try:
            state = {
                "audio_path": self.audio_path.get().strip(),
                "visual_path": self.visual_path.get().strip(),
                "cd_cover_path": self.cd_cover_path.get().strip(),
                "short_visual_path": self.short_visual_path.get().strip(),
                "song_title": self.song_title.get().strip(),
                "lyrics_text": self.txt_lyrics.get("1.0", tk.END).rstrip("\n"),
                "aligned_lines_cache": self.aligned_lines_cache,
                "unmatched_lines": self._get_unmatched_line_numbers(),
            }
            with open(SESSION_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def load_session_state(self):
        if not os.path.exists(SESSION_FILE):
            return
        try:
            with open(SESSION_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
            restored_any = False
            if state.get("song_title"):
                self.song_title.set(state["song_title"])
            if state.get("cd_cover_path") and os.path.exists(state["cd_cover_path"]):
                self.cd_cover_path.set(state["cd_cover_path"])
            if state.get("visual_path") and os.path.exists(state["visual_path"]):
                self.visual_path.set(state["visual_path"])
                self.load_visual_cache(state["visual_path"])
                restored_any = True
            if state.get("short_visual_path") and os.path.exists(state["short_visual_path"]):
                self.short_visual_path.set(state["short_visual_path"])
                self.load_short_visual_cache(state["short_visual_path"])
            if state.get("audio_path") and os.path.exists(state["audio_path"]):
                self.audio_path.set(state["audio_path"])
                self.load_audio_cache(state["audio_path"])
                restored_any = True
            if state.get("lyrics_text"):
                self.txt_lyrics.delete("1.0", tk.END)
                self.txt_lyrics.insert("1.0", state["lyrics_text"])
                restored_any = True
            if isinstance(state.get("aligned_lines_cache"), list):
                self.aligned_lines_cache = state["aligned_lines_cache"]
            if state.get("unmatched_lines"):
                self._apply_unmatched_marks(state["unmatched_lines"])
            if restored_any:
                t_name = self.song_title.get().strip() or "上次歌曲"
                self.lbl_status.config(text=f"♻️ 已自動復原上次工作進度（{t_name}）", fg=self.COLOR_ACCENT)
        except Exception:
            pass

    def save_preset(self):
        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON 風格設定檔", "*.json")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._collect_settings_dict(), f, ensure_ascii=False, indent=4)
            messagebox.showinfo("成功", "風格預設集已成功儲存！")

    def load_preset(self):
        path = filedialog.askopenfilename(filetypes=[("JSON 風格設定檔", "*.json")])
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self._apply_settings_dict(json.load(f))
                self.on_aspect_change()
                self.redraw_scrubber()
                messagebox.showinfo("成功", "風格預設集載入完成！")
            except Exception as e:
                messagebox.showerror("錯誤", f"設定檔載入失敗：{str(e)}")

    # ==================== 即時畫面預覽渲染（高速預覽解析度 + 完整快取 → 25fps 零延遲同步） ====================
    def _build_word_timing_map(self, cache_list):
        wmap = {}
        for item in cache_list or []:
            key = (round(float(item.get("start", 0.0)), 2), str(item.get("text", "")).strip())
            if item.get("words"):
                wmap[key] = item["words"]
        return wmap

    def _get_cached_font(self, font_path: str, size: int):
        size = max(10, int(size))
        key = (font_path or "", size)
        f = self._font_cache.get(key)
        if f is None:
            f = load_font(font_path, size)
            if len(self._font_cache) > 64:
                self._font_cache.clear()
            self._font_cache[key] = f
        return f

    def _get_cached_subtitles(self):
        raw_txt = self.txt_lyrics.get("1.0", tk.END).strip()
        cache_id = id(self.aligned_lines_cache)
        if raw_txt != self._cached_subs_text or cache_id != self._cached_subs_cache_id:
            self._cached_subs = self.parse_lyrics_text(raw_txt)
            self._cached_word_map = self._build_word_timing_map(self.aligned_lines_cache)
            self._cached_subs_text = raw_txt
            self._cached_subs_cache_id = cache_id
        return self._cached_subs, self._cached_word_map

    def _get_preview_video_frame(self, video_path: str, t: float, PW: int, PH: int):
        """為 .mp4 動態背景影片提供 10fps 節流動態預覽影格（兼顧動態感與高幀率播放）。"""
        try:
            if self._preview_vid_path != video_path or self._preview_vid_clip is None:
                self._close_preview_video()
                self._preview_vid_clip = VideoFileClip(video_path).without_audio()
                self._preview_vid_dur = max(0.1, float(self._preview_vid_clip.duration or 1.0))
                self._preview_vid_path = video_path
                self._preview_vid_last_bucket = -1
            t_bg = t % self._preview_vid_dur
            bucket = int(t_bg * 10.0)
            if bucket != self._preview_vid_last_bucket or self._preview_vid_frame_rgba is None or self._preview_vid_frame_rgba.size != (PW, PH):
                frame = self._preview_vid_clip.get_frame(t_bg)
                raw = Image.fromarray(frame).convert("RGBA")
                self._preview_vid_frame_rgba = cover_resize(raw, PW, PH, resample=Image.BILINEAR)
                self._preview_vid_last_bucket = bucket
            return self._preview_vid_frame_rgba
        except Exception:
            return None

    def update_live_preview(self):
        is_short_prev = self.preview_mode == "short"
        (
            aspect_label,
            off_cd_x, off_cd_y,
            off_pb_x, off_pb_y,
            off_sub_x, off_sub_y,
            off_wave_y,
            use_cd, use_wave, use_pb,
        ) = self._get_active_aspect_and_offsets()
        W, H = get_canvas_size(aspect_label)

        if is_short_prev:
            sv_path = self.short_visual_path.get().strip()
            active_v_path = sv_path if (sv_path and os.path.exists(sv_path)) else self.visual_path.get().strip()
            if sv_path and os.path.exists(sv_path):
                if self.cached_short_bg_raw is None or self.cached_short_bg_size != (W, H):
                    self.load_short_visual_cache(sv_path)
                raw_bg_src = self.cached_short_bg_raw
            else:
                if self.cached_bg_raw is None and active_v_path and os.path.exists(active_v_path):
                    self.load_visual_cache(active_v_path)
                raw_bg_src = cover_resize(self.cached_bg_raw, W, H, resample=Image.BILINEAR) if self.cached_bg_raw is not None else None
        else:
            active_v_path = self.visual_path.get().strip()
            if self.cached_bg_raw is None or self.cached_bg_size != (W, H):
                if active_v_path and os.path.exists(active_v_path):
                    self.load_visual_cache(active_v_path)
            raw_bg_src = self.cached_bg_raw if self.cached_bg_size == (W, H) else None

        # 以預覽解析度直接渲染（比 1080p 少 8 倍像素 → 單幀 ~13ms，絲滑音畫同步！）
        disp_scale = min(self.monitor_box_w / W, self.monitor_box_h / H)
        r_scale = max(disp_scale, 0.34)
        PW = max(160, int(round(W * r_scale)))
        PH = max(160, int(round(H * r_scale)))

        t = float(self.preview_time.get())
        is_active_video = bool(active_v_path) and os.path.exists(active_v_path) and active_v_path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm"))

        if is_active_video:
            vid_small = self._get_preview_video_frame(active_v_path, t, PW, PH)
            if vid_small is not None:
                atmo_key = (PW, PH, self.bg_dim.get(), self.enable_vignette.get(), self.enable_scrim.get())
                if self.cached_atmo_key != atmo_key:
                    self.cached_atmo_overlay = build_atmosphere_overlay(PW, PH, self.bg_dim.get(), self.enable_vignette.get(), self.enable_scrim.get())
                    self.cached_atmo_key = atmo_key
                blur_scaled = max(0, int(round(self.bg_blur.get() * r_scale))) if self.bg_blur.get() > 0 else 0
                img = apply_background_treatment(vid_small, blur_radius=blur_scaled, atmosphere_overlay=self.cached_atmo_overlay)
            else:
                img = create_default_studio_backdrop(PW, PH)
        else:
            bg_src_key = (self.preview_mode, active_v_path, W, H)
            treated_key = (bg_src_key, PW, PH, self.bg_dim.get(), self.bg_blur.get(), self.enable_vignette.get(), self.enable_scrim.get())
            if self.cached_bg_treated_key != treated_key or self.cached_bg_treated_prev is None:
                if raw_bg_src is not None:
                    base_small = raw_bg_src.resize((PW, PH), Image.BILINEAR)
                else:
                    if self.cached_default_bg is None or self.cached_default_bg_size != (PW, PH):
                        self.cached_default_bg = create_default_studio_backdrop(PW, PH)
                        self.cached_default_bg_size = (PW, PH)
                    base_small = self.cached_default_bg
                atmo_small = build_atmosphere_overlay(PW, PH, self.bg_dim.get(), self.enable_vignette.get(), self.enable_scrim.get())
                blur_scaled = max(0, int(round(self.bg_blur.get() * r_scale))) if self.bg_blur.get() > 0 else 0
                self.cached_bg_treated_prev = apply_background_treatment(base_small, blur_radius=blur_scaled, atmosphere_overlay=atmo_small)
                self.cached_bg_treated_key = treated_key
            img = self.cached_bg_treated_prev.copy()

        try:
            overlay = Image.new("RGBA", (PW, PH), (0, 0, 0, 0))

            num_bars = 72 if W >= H else 54
            if self.cached_audio_data is not None and len(self.cached_audio_data) > 0:
                frame_idx = int(t * self.cached_sr)
                chunk = self.cached_audio_data[frame_idx:frame_idx + 2048]
                target_heights = compute_log_spectrum(chunk, self.cached_sr, num_bars, scale=r_scale)
            else:
                phase = (t * 2.4 + 1.2) % (2 * np.pi)
                x_arr = np.linspace(0, 3.6 * np.pi, num_bars, dtype=np.float32)
                target_heights = (
                    np.abs(np.sin(x_arr + phase)) * 0.55
                    + np.abs(np.cos(x_arr * 2.2 - phase * 1.3)) * 0.30
                    + np.abs(np.sin(x_arr * 0.5 + phase * 0.7)) * 0.15
                ) * (52.0 * r_scale) + (6.0 * r_scale)

            current_heights, current_peaks = self.preview_peak_tracker.update(target_heights, gravity=0.85 * r_scale)

            color_label = self.wave_color.get()
            c_primary, _, c_glow = get_theme_colors(color_label)
            cd_diam_full = self._get_cd_diameter()
            cd_diam_s = max(48, int(round(cd_diam_full * r_scale)))

            cd_x_f, cd_y_f, pb_x1_f, pb_y_f, pb_w_f, wave_cy_f, wave_bot_y_f = get_default_layout_positions(
                W, H, off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_wave_y, cd_diameter=cd_diam_full
            )
            cd_x = int(round(cd_x_f * r_scale))
            cd_y = int(round(cd_y_f * r_scale))
            pb_x1 = int(round(pb_x1_f * r_scale))
            pb_y = int(round(pb_y_f * r_scale))
            pb_w = max(60, int(round(pb_w_f * r_scale)))
            wave_cy = int(round(wave_cy_f * r_scale))
            wave_bot_y = int(round(wave_bot_y_f * r_scale))

            if use_wave:
                draw_waveform_on_overlay(
                    overlay=overlay,
                    W=PW,
                    H=PH,
                    heights=current_heights,
                    wave_style=self.wave_style.get(),
                    color_label=color_label,
                    cd_center_x=cd_x + cd_diam_s // 2,
                    cd_center_y=cd_y + cd_diam_s // 2,
                    cd_diameter=cd_diam_s,
                    enable_cd=use_cd,
                    wave_cy=wave_cy,
                    wave_bot_y=wave_bot_y,
                    peaks=current_peaks,
                )

            if use_cd:
                cd_assets = self._get_preview_cd_assets(cd_diam_s, c_primary)
                s_title = self.song_title.get().strip() or "Dreamer Studio"
                f_title = self._get_cached_font(self.custom_font_path.get(), max(11, int(round(26 * r_scale))))
                cd_bbox_s = draw_cd_on_overlay(
                    overlay=overlay,
                    cd_x=cd_x,
                    cd_y=cd_y,
                    disc_diameter=cd_diam_s,
                    t=t,
                    disc_assets=cd_assets,
                    song_title=s_title,
                    font_title=f_title,
                    accent_rgb=c_primary,
                )
                self.last_cd_bbox = tuple(int(round(v / r_scale)) for v in cd_bbox_s)
            else:
                self.last_cd_bbox = None

            if use_pb:
                font_time = self._get_cached_font("arialbd.ttf", max(11, int(round(30 * r_scale))))
                if is_short_prev:
                    s_rng, e_rng = self._get_short_time_range(self.audio_duration)
                    pb_t_show = max(0.0, t - s_rng)
                    pb_dur_show = max(1.0, e_rng - s_rng)
                else:
                    pb_t_show = t if self.audio_duration > 0 else 74.0
                    pb_dur_show = self.audio_duration if self.audio_duration > 0 else 210.0
                pb_bbox_s = draw_progress_bar_on_overlay(
                    overlay=overlay,
                    pb_x1=pb_x1,
                    pb_y=pb_y,
                    pb_w=pb_w,
                    t=pb_t_show,
                    duration=pb_dur_show,
                    color_label=color_label,
                    font_time=font_time,
                )
                self.last_pb_bbox = tuple(int(round(v / r_scale)) for v in pb_bbox_s)
            else:
                self.last_pb_bbox = None

            subtitles, word_map = self._get_cached_subtitles()
            f_size_full = int((self.short_font_size.get() if is_short_prev else self.font_size.get()).split()[0])
            f_size_s = max(13, int(round(f_size_full * r_scale)))
            font_main = self._get_cached_font(self.custom_font_path.get(), f_size_s)
            font_sub = self._get_cached_font(self.custom_font_path.get(), max(10, int(round(f_size_s * 0.62))))
            font_prev = self._get_cached_font(self.custom_font_path.get(), max(10, int(round(f_size_s * 0.72))))
            use_backdrop = self.short_sub_backdrop.get() if is_short_prev else self.sub_backdrop.get()

            # 播放中、或已有字幕且時間點已離開 0 秒起點時，100% 依真實時間軸顯示（前奏/間奏/空檔絕不殘留首句！）
            show_sub_fallback = (not self.audio_player.is_playing) and (not subtitles or t < 0.05)

            sub_bbox_s = draw_subtitle_on_overlay(
                overlay=overlay,
                W=PW,
                H=PH,
                t=t,
                subtitles=subtitles,
                word_timing_map=word_map,
                font_main=font_main,
                font_sub=font_sub,
                font_preview=font_prev,
                subtitle_effect=self.subtitle_effect.get(),
                enable_glow=self.enable_glow.get(),
                accent_rgb=c_primary,
                sub_offset_x=int(round(off_sub_x * r_scale)),
                sub_offset_y=int(round(off_sub_y * r_scale)),
                cache=self.preview_sub_cache,
                is_live_preview=show_sub_fallback,
                sub_backdrop=use_backdrop,
                glow_rgb_override=c_glow,
            )
            self.last_sub_bbox = tuple(int(round(v / r_scale)) for v in sub_bbox_s) if sub_bbox_s else None

            composed = Image.alpha_composite(img, overlay).convert("RGB")
            disp_w = max(1, int(round(W * disp_scale)))
            disp_h = max(1, int(round(H * disp_scale)))
            self.preview_disp_w = disp_w
            self.preview_disp_h = disp_h
            self.preview_pad_x = (self.monitor_box_w - disp_w) // 2
            self.preview_pad_y = (self.monitor_box_h - disp_h) // 2

            thumb = composed if (PW == disp_w and PH == disp_h) else composed.resize((disp_w, disp_h), Image.BILINEAR)
            self.preview_image_tk = ImageTk.PhotoImage(thumb)
            self.canvas_monitor.delete("all")
            self.canvas_monitor.create_image(self.preview_pad_x, self.preview_pad_y, anchor="nw", image=self.preview_image_tk)
            if is_short_prev:
                self.canvas_monitor.create_rectangle(8, 8, 146, 28, fill="#082F26", outline="#10B981")
                self.canvas_monitor.create_text(77, 18, text="📱 9:16 短片預覽模式", fill="#34D399", font=("Microsoft JhengHei UI", 8, "bold"))
            self._draw_preview_guides()
        except Exception:
            pass

    def update_progress(self, index, total, pct):
        def _update():
            self.progress_bar["value"] = pct
            self.lbl_status.config(text=f"⚡ 高畫質合成中... {pct:.1f}% (第 {index}/{total} 幀)", fg=self.COLOR_ACCENT)
        self.root.after(0, _update)

    # ==================== 歌詞匯入/匯出/時間軸微調/AI 對齊 ====================
    def import_lyrics_file(self):
        path = filedialog.askopenfilename(title="選擇歌詞或字幕檔", filetypes=[("歌詞/字幕檔", "*.txt *.lrc *.srt"), ("所有檔案", "*.*")])
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                content = f.read()
        except UnicodeDecodeError:
            with open(path, "r", encoding="cp950", errors="replace") as f:
                content = f.read()
        self.txt_lyrics.delete("1.0", tk.END)
        self.txt_lyrics.insert("1.0", content)
        self.txt_lyrics.tag_remove("unmatched_line", "1.0", tk.END)
        self._refresh_unmatched_bar()
        self.aligned_lines_cache = []
        self.lbl_status.config(text=f"📂 已匯入歌詞：{os.path.basename(path)}", fg=self.COLOR_ACCENT)
        self.update_live_preview()

    # ==================== 紅字未匹配標註與快速檢核工具 ====================
    def on_lyrics_key_release(self, event=None):
        self._refresh_unmatched_bar()
        self._schedule_preview_update()

    def _get_unmatched_line_numbers(self):
        ranges = self.txt_lyrics.tag_ranges("unmatched_line")
        line_nums = set()
        for i in range(0, len(ranges), 2):
            s_ln = int(str(ranges[i]).split(".")[0])
            e_idx = str(ranges[i + 1])
            e_ln, e_col = map(int, e_idx.split("."))
            last_ln = e_ln - 1 if (e_col == 0 and e_ln > s_ln) else e_ln
            for ln in range(s_ln, last_ln + 1):
                if self.txt_lyrics.get(f"{ln}.0", f"{ln}.end").strip():
                    line_nums.add(ln)
        return sorted(line_nums)

    def _apply_unmatched_marks(self, line_numbers):
        self.txt_lyrics.tag_remove("unmatched_line", "1.0", tk.END)
        total_lines = int(self.txt_lyrics.index("end-1c").split(".")[0])
        for ln in line_numbers:
            if 1 <= ln <= total_lines:
                if self.txt_lyrics.get(f"{ln}.0", f"{ln}.end").strip():
                    self.txt_lyrics.tag_add("unmatched_line", f"{ln}.0", f"{ln}.end")
        self._refresh_unmatched_bar()

    def _refresh_unmatched_bar(self):
        if not hasattr(self, "unmatched_bar"):
            return
        nums = self._get_unmatched_line_numbers()
        if nums:
            preview = "、".join(str(n) for n in nums[:6])
            if len(nums) > 6:
                preview += "..."
            self.lbl_unmatched_info.config(text=f"⚠️ 紅字未匹配：{len(nums)} 句 (第 {preview} 行)")
            if not self.unmatched_bar.winfo_ismapped():
                self.unmatched_bar.pack(before=self.lrc_frame, fill="x", padx=12, pady=(0, 5))
        else:
            if self.unmatched_bar.winfo_ismapped():
                self.unmatched_bar.pack_forget()

    def jump_next_unmatched(self):
        nums = self._get_unmatched_line_numbers()
        if not nums:
            self._refresh_unmatched_bar()
            return
        cur_ln = int(self.txt_lyrics.index(tk.INSERT).split(".")[0])
        target_ln = next((n for n in nums if n > cur_ln), nums[0])
        self.txt_lyrics.focus_set()
        self.txt_lyrics.mark_set(tk.INSERT, f"{target_ln}.0")
        self.txt_lyrics.see(f"{target_ln}.0")
        line_text = self.txt_lyrics.get(f"{target_ln}.0", f"{target_ln}.end")
        if HAS_ALIGNER:
            ts = lyrics_aligner.extract_line_timestamp(line_text)
            if ts is not None:
                self.seek_to(max(0.0, ts - 0.5))
        self.lbl_status.config(text=f"🔍 已定位到第 {target_ln} 行紅字未匹配歌詞（可按空白鍵試聽、刪除此行或按 F2 重新打點）", fg="#FDA4AF")

    def clear_cursor_unmatched_mark(self):
        cur_ln = int(self.txt_lyrics.index(tk.INSERT).split(".")[0])
        self.txt_lyrics.tag_remove("unmatched_line", f"{cur_ln}.0", f"{cur_ln}.end+1c")
        self._refresh_unmatched_bar()
        self.lbl_status.config(text=f"✔ 第 {cur_ln} 行已標記為正常歌詞", fg=self.COLOR_ACCENT)

    def delete_cursor_lyric_line(self):
        cur_ln = int(self.txt_lyrics.index(tk.INSERT).split(".")[0])
        self.txt_lyrics.tag_remove("unmatched_line", f"{cur_ln}.0", f"{cur_ln}.end+1c")
        total_lines = int(self.txt_lyrics.index("end-1c").split(".")[0])
        if total_lines <= 1:
            self.txt_lyrics.delete("1.0", tk.END)
        elif cur_ln < total_lines:
            self.txt_lyrics.delete(f"{cur_ln}.0", f"{cur_ln + 1}.0")
        else:
            self.txt_lyrics.delete(f"{cur_ln - 1}.end", f"{cur_ln}.end")
        self._refresh_unmatched_bar()
        self.lbl_status.config(text=f"🗑 已刪除第 {cur_ln} 行歌詞", fg=self.COLOR_WARN)
        self.update_live_preview()

    def delete_all_unmatched_lines(self):
        nums = self._get_unmatched_line_numbers()
        if not nums:
            return
        ok = messagebox.askyesno("確認刪除全部紅字行", f"確定要一次刪除全部 {len(nums)} 句紅字未匹配歌詞嗎？\n（提示：按 Ctrl+Z 仍可復原）")
        if not ok:
            return
        for ln in reversed(nums):
            self.txt_lyrics.tag_remove("unmatched_line", f"{ln}.0", f"{ln}.end+1c")
            total_lines = int(self.txt_lyrics.index("end-1c").split(".")[0])
            if total_lines <= 1:
                self.txt_lyrics.delete("1.0", tk.END)
            elif ln < total_lines:
                self.txt_lyrics.delete(f"{ln}.0", f"{ln + 1}.0")
            else:
                self.txt_lyrics.delete(f"{ln - 1}.end", f"{ln}.end")
        self._refresh_unmatched_bar()
        self.lbl_status.config(text=f"🗑 已一次清除 {len(nums)} 句紅字未匹配歌詞", fg=self.COLOR_ACCENT)
        self.update_live_preview()

    def shift_all_timestamps(self, delta_sec: float):
        if not HAS_ALIGNER:
            return
        cur_txt = self.txt_lyrics.get("1.0", tk.END).rstrip("\n")
        if not cur_txt.strip():
            return
        prev_unmatched = self._get_unmatched_line_numbers()
        shifted_txt = lyrics_aligner.shift_lyrics_text(cur_txt, delta_sec)
        self.aligned_lines_cache = lyrics_aligner.shift_aligned_cache(self.aligned_lines_cache, delta_sec)
        self.txt_lyrics.delete("1.0", tk.END)
        self.txt_lyrics.insert("1.0", shifted_txt)
        if prev_unmatched:
            self._apply_unmatched_marks(prev_unmatched)
        self.lbl_status.config(text=f"⏱️ 已將全部歌詞時間軸平移 {delta_sec:+.1f} 秒", fg=self.COLOR_ACCENT)
        self.update_live_preview()

    def stamp_cursor_line_time(self):
        if not HAS_ALIGNER:
            return
        cur_t = float(self.preview_time.get())
        line_idx = self.txt_lyrics.index(tk.INSERT).split(".")[0]
        line_start = f"{line_idx}.0"
        line_end = f"{line_idx}.end"
        old_line = self.txt_lyrics.get(line_start, line_end)
        if not old_line.strip():
            return
        new_line = lyrics_aligner.set_line_timestamp(old_line, cur_t)
        self.txt_lyrics.delete(line_start, line_end)
        self.txt_lyrics.insert(line_start, new_line)
        # 手動重新打點後自動解除該行紅字未匹配標記
        self.txt_lyrics.tag_remove("unmatched_line", line_start, f"{line_idx}.end+1c")
        self._refresh_unmatched_bar()
        next_line = int(line_idx) + 1
        self.txt_lyrics.mark_set(tk.INSERT, f"{next_line}.0")
        self.txt_lyrics.see(f"{next_line}.0")
        self.lbl_status.config(text=f"📍 第 {line_idx} 行已標記為 {lyrics_aligner.format_timestamp_mmss(cur_t, True)}（已解除紅字）", fg=self.COLOR_ACCENT)
        self.update_live_preview()

    def _build_export_lines(self):
        text = self.txt_lyrics.get("1.0", tk.END).strip()
        parsed = self.parse_lyrics_text(text)
        if not parsed:
            return []
        wmap = self._build_word_timing_map(self.aligned_lines_cache)
        out = []
        for s, e, t in parsed:
            words = wmap.get((round(float(s), 2), t.strip()), [])
            out.append({"start": s, "end": e, "text": t, "words": words})
        return out

    def _get_ass_font_name(self) -> str:
        fp = self.custom_font_path.get().strip()
        if fp and os.path.exists(fp):
            try:
                f = ImageFont.truetype(fp, 32)
                name = f.getname()[0]
                if name:
                    return name
            except Exception:
                pass
        return "Microsoft JhengHei"

    def export_subtitles_file(self, fmt="srt"):
        if not HAS_ALIGNER:
            messagebox.showerror("模組缺少", "找不到 lyrics_aligner.py 模組。")
            return
        export_lines = self._build_export_lines()
        if not export_lines:
            messagebox.showwarning("沒有時間軸", "目前歌詞欄中沒有有效時間軸！請先貼上歌詞並點擊「✨ AI 強制對齊歌詞」。")
            return

        default_name = (self.song_title.get().strip() or "lyrics") + f".{fmt}"
        ext_map = {"srt": "SRT 字幕檔", "lrc": "LRC 歌詞檔", "ass": "ASS 特效字幕檔"}
        path = filedialog.asksaveasfilename(defaultextension=f".{fmt}", initialfile=default_name, filetypes=[(ext_map.get(fmt, "字幕檔"), f"*.{fmt}")])
        if not path:
            return

        if fmt == "srt":
            content = lyrics_aligner.format_srt(export_lines)
        elif fmt == "lrc":
            content = lyrics_aligner.format_lrc(export_lines)
        else:
            W, H = get_canvas_size(self.aspect_ratio.get())
            _, _, c_glow = get_theme_colors(self.wave_color.get())
            content = lyrics_aligner.format_ass(
                export_lines,
                width=W,
                height=H,
                font_name=self._get_ass_font_name(),
                font_size=int(self.font_size.get().split()[0]),
                accent_rgb=c_glow,
                enable_glow=self.enable_glow.get(),
                subtitle_effect=self.subtitle_effect.get(),
                sub_offset_x=self.sub_offset_x_val,
                sub_offset_y=self.sub_offset_y_val,
            )

        with open(path, "w", encoding="utf-8-sig" if fmt == "ass" else "utf-8") as f:
            f.write(content)
        messagebox.showinfo("匯出成功", f"已成功匯出 {fmt.upper()} 字幕檔：\n{path}")

    def _set_busy_buttons(self, busy: bool):
        state = "disabled" if busy else "normal"
        self.btn_ai_align.config(
            state=state,
            text="⏳ AI 對齊中..." if self.is_aligning else "✨  AI 強制對齊歌詞",
            bg="#262E47" if busy else self.COLOR_ACCENT,
            fg="#94A3B8" if busy else "#052E16",
        )
        self.btn_convert.config(
            state=state,
            bg="#262E47" if busy else self.COLOR_PRIMARY,
            fg="#7E88AD" if busy else "#FFFFFF",
        )
        self.btn_fast_burn.config(
            state=state,
            bg="#262E47" if busy else "#0F766E",
            fg="#7E88AD" if busy else "#ECFDF5",
        )
        if hasattr(self, "btn_export_short_only"):
            self.btn_export_short_only.config(state=state)
        self.btn_cancel.config(state="normal" if (self.is_rendering or self.is_aligning) else "disabled")

    def cancel_current_render(self):
        if self.is_rendering:
            self.cancel_render_event.set()
            self.lbl_status.config(text="⏹ 正在中止渲染任務...", fg=self.COLOR_WARN)
        if self.is_aligning:
            self.cancel_align_event.set()
            self.lbl_status.config(text="⏹ 正在中止 AI 對齊任務...", fg=self.COLOR_WARN)

    def start_ai_align_thread(self):
        if not HAS_ALIGNER:
            messagebox.showerror("模組缺少", "找不到 lyrics_aligner.py 或未安裝 stable-ts。")
            return
        if self.is_aligning or self.is_rendering:
            return

        a_path = self.audio_path.get().strip()
        raw_lyrics = self.txt_lyrics.get("1.0", tk.END).strip()
        if not a_path or not os.path.exists(a_path):
            messagebox.showerror("素材缺少", "請先在「素材檔案與歌名」選擇音樂檔！")
            return
        if not raw_lyrics:
            messagebox.showerror("歌詞空白", "請先在歌詞編輯區貼上純文字歌詞（每行一句）！")
            return

        self.stop_preview_playback()
        model_size = self.align_model.get().split()[0].strip()
        lang_raw = self.align_lang.get().strip()
        language = "auto" if lang_raw == "自動偵測" else lang_raw.split()[0].strip()
        only_voice_freq = self.align_voice_filter.get()
        vocal_sep = self.align_vocal_sep.get()

        self.cancel_align_event.clear()
        self.is_aligning = True
        self._set_busy_buttons(True)
        self.progress_bar["value"] = 0
        self.lbl_status.config(text="準備啟動 AI 強制對齊引擎（可隨時點「⏹ 取消」）...", fg=self.COLOR_WARN)

        threading.Thread(
            target=self._run_ai_align,
            args=(a_path, raw_lyrics, language, model_size, only_voice_freq, vocal_sep),
            daemon=True,
        ).start()

    def _run_ai_align(self, audio_path, raw_lyrics, language, model_size, only_voice_freq, vocal_sep):
        def _on_progress(pct, msg):
            self.root.after(0, lambda: [self.progress_bar.config(value=pct), self.lbl_status.config(text=msg, fg=self.COLOR_WARN if pct < 100 else self.COLOR_ACCENT)])

        try:
            res = lyrics_aligner.align_lyrics(
                media_path=audio_path,
                raw_lyrics=raw_lyrics,
                language=language,
                model_size=model_size,
                only_voice_freq=only_voice_freq,
                vocal_separation=vocal_sep,
                cancel_event=self.cancel_align_event,
                progress_callback=_on_progress,
            )
            aligned_lines = res["lines"]
            formatted_text = lyrics_aligner.format_for_app(aligned_lines)

            def _apply_result():
                self.aligned_lines_cache = aligned_lines
                self.txt_lyrics.delete("1.0", tk.END)
                self.txt_lyrics.insert("1.0", formatted_text)
                self.progress_bar["value"] = 100
                unmatched = res.get("unmatched_indices") or []
                recovered = bool(res.get("recovered"))
                self._apply_unmatched_marks(unmatched)

                if unmatched:
                    preview_nums = "、".join(str(n) for n in unmatched[:8])
                    if len(unmatched) > 8:
                        preview_nums += f" 等共 {len(unmatched)} 句"
                    # 自動捲動並定位到第一個紅字行方便立刻檢核
                    self.txt_lyrics.mark_set(tk.INSERT, f"{unmatched[0]}.0")
                    self.txt_lyrics.see(f"{unmatched[0]}.0")
                    extra_rec = "（已啟動防斷鏈續接後面全部歌詞）" if recovered else ""
                    status_msg = f"⚠️ 對齊完成！共 {len(aligned_lines)} 句，已用紅字標出 {len(unmatched)} 句疑似未匹配{extra_rec}"
                    detail_msg = (
                        f"✨ 成功對齊 {len(aligned_lines)} 句歌詞（語言：{res['language']}，模型：{res['model']}）！\n\n"
                        f"🔴 系統偵測到第 {preview_nums} 句疑似未匹配，已直接在歌詞框用「紅字」標註出來{extra_rec}。\n\n"
                        f"你可以點上方紅色檢核列的「⬇ 下一個紅字」逐句試聽：\n"
                        f"  • 若是歌詞多貼／沒唱到 → 點「🗑 刪除此行」直接刪除\n"
                        f"  • 若是伴奏太重沒對準 → 邊聽邊按「F2」重新打點（自動解除紅字）"
                    )
                else:
                    status_msg = f"✨ AI 完美對齊完成！共 {len(aligned_lines)} 句（雙擊歌詞行即可跳轉試聽）"
                    detail_msg = (
                        f"✨ 成功強制對齊 {len(aligned_lines)} 句歌詞（語言：{res['language']}，模型：{res['model']}）！\n\n"
                        f"小技巧：按右側「▶ 播放對軸預覽」或雙擊任意歌詞行即可試聽核對；邊聽邊按 F2 可即時修正單行時間點！"
                    )
                self.lbl_status.config(text=status_msg, fg="#FDA4AF" if unmatched else self.COLOR_ACCENT)
                self.save_session_state()
                self._refresh_dual_short_ui()
                self.update_live_preview()
                messagebox.showinfo("AI 強制對齊完成", detail_msg)

            self.root.after(0, _apply_result)
        except InterruptedError:
            self.root.after(0, lambda: [self.progress_bar.config(value=0), self.lbl_status.config(text="⏹ 已取消 AI 強制對齊", fg=self.COLOR_WARN)])
        except Exception as e:
            err_msg = str(e)
            self.root.after(0, lambda: [self.lbl_status.config(text="AI 對齊失敗", fg=self.COLOR_DANGER), messagebox.showerror("AI 強制對齊失敗", err_msg)])
        finally:
            def _restore():
                self.is_aligning = False
                self._set_busy_buttons(False)
            self.root.after(0, _restore)

    # ==================== FFmpeg 極速純字幕直壓（支援雙重輸出：主片 + 9:16 短影音） ====================
    def _build_short_job_spec(self, main_v_path: str, out_dir: str, clean_title: str, suffix: str = "short"):
        sv = self.short_visual_path.get().strip()
        short_v = sv if (sv and os.path.exists(sv)) else main_v_path
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        tag = f"{int(s_t // 60):02d}m{int(s_t % 60):02d}s-{int(e_t // 60):02d}m{int(e_t % 60):02d}s"
        short_out = os.path.join(out_dir, f"{clean_title}_{suffix}_{tag}.mp4")
        return {
            "visual_path": short_v,
            "start_sec": s_t,
            "end_sec": e_t,
            "output_path": short_out,
            "font_size": int(self.short_font_size.get().split()[0]),
            "sub_backdrop": self.short_sub_backdrop.get(),
            "enable_cd": self.short_enable_cd.get(),
            "enable_wave": self.short_enable_wave.get(),
            "enable_pb": self.short_enable_pb.get(),
            "fade_sec": 0.8 if self.short_enable_fade.get() else 0.0,
            "cd_offset_x": self.short_cd_offset_x_val,
            "cd_offset_y": self.short_cd_offset_y_val,
            "pb_offset_x": self.short_pb_offset_x_val,
            "pb_offset_y": self.short_pb_offset_y_val,
            "sub_offset_x": self.short_sub_offset_x_val,
            "sub_offset_y": self.short_sub_offset_y_val,
            "wave_offset_y": self.short_wave_offset_y_val,
        }

    def start_fast_burn_thread(self):
        if not HAS_ALIGNER or self.is_aligning or self.is_rendering:
            return
        a_path = self.audio_path.get().strip()
        v_path = self.visual_path.get().strip()
        out_dir = self.output_dir.get().strip()
        if not a_path or not os.path.exists(a_path):
            messagebox.showerror("素材缺少", "請選擇有效的音樂檔案！")
            return
        if not v_path or not os.path.exists(v_path):
            messagebox.showerror("素材缺少", "請選擇有效的背景影片或圖片！")
            return
        export_lines = self._build_export_lines()
        if not export_lines:
            messagebox.showerror("沒有時間軸", "歌詞欄還沒有時間軸！請先按「✨ AI 強制對齊歌詞」。")
            return

        self.stop_preview_playback()
        self.save_last_config()
        W, H = get_canvas_size(self.aspect_ratio.get())
        fps = int(self.output_fps.get().replace("fps", "").split()[0])
        clean_title = self._clean_filename(self.song_title.get().strip() or "MV_Subtitled")
        output_path = os.path.join(out_dir, f"{clean_title}_fastsub.mp4")

        _, _, c_glow = get_theme_colors(self.wave_color.get())
        ass_content = lyrics_aligner.format_ass(
            export_lines,
            width=W,
            height=H,
            font_name=self._get_ass_font_name(),
            font_size=int(self.font_size.get().split()[0]),
            accent_rgb=c_glow,
            enable_glow=self.enable_glow.get(),
            subtitle_effect=self.subtitle_effect.get(),
            sub_offset_x=self.sub_offset_x_val,
            sub_offset_y=self.sub_offset_y_val,
        )

        short_fast_job = None
        if self.enable_dual_short.get():
            spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short_fastsub")
            sliced_lines = self._slice_export_lines_for_range(export_lines, spec["start_sec"], spec["end_sec"])
            short_ass = lyrics_aligner.format_ass(
                sliced_lines,
                width=1080,
                height=1920,
                font_name=self._get_ass_font_name(),
                font_size=spec["font_size"],
                accent_rgb=c_glow,
                enable_glow=self.enable_glow.get(),
                subtitle_effect=self.subtitle_effect.get(),
                sub_offset_x=spec["sub_offset_x"],
                sub_offset_y=spec["sub_offset_y"],
            )
            short_fast_job = {
                "visual_path": spec["visual_path"],
                "output_path": spec["output_path"],
                "ass_content": short_ass,
                "start_sec": spec["start_sec"],
                "clip_dur": max(1.0, spec["end_sec"] - spec["start_sec"]),
                "fade_sec": spec["fade_sec"],
            }

        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy_buttons(True)
        self.progress_bar["value"] = 0
        self.lbl_status.config(
            text="🚀 啟動雙重極速燒錄（整首主片 + 9:16 短影音）..." if short_fast_job else "🚀 啟動 FFmpeg 極速燒錄引擎...",
            fg=self.COLOR_WARN,
        )

        threading.Thread(
            target=self._run_fast_burn,
            args=(a_path, v_path, output_path, ass_content, W, H, fps, self.quality_mode.get(), self.enable_gpu.get(), self.bg_dim.get(), short_fast_job),
            daemon=True,
        ).start()

    def _run_fast_burn(self, a_path, v_path, output_path, ass_content, W, H, fps, quality_mode, use_gpu, bg_dim, short_fast_job=None):
        has_short = short_fast_job is not None

        def _on_main_prog(pct, msg):
            mapped = pct * 0.65 if has_short else pct
            prefix = "[1/2 主片] " if has_short else ""
            self.root.after(0, lambda: [self.progress_bar.config(value=mapped), self.lbl_status.config(text=f"{prefix}{msg}", fg=self.COLOR_ACCENT)])

        def _on_short_prog(pct, msg):
            mapped = 65.0 + pct * 0.35
            self.root.after(0, lambda: [self.progress_bar.config(value=mapped), self.lbl_status.config(text=f"[2/2 9:16短片] {msg}", fg="#38BDF8")])

        try:
            lyrics_aligner.fast_burn_subtitles_ffmpeg(
                audio_path=a_path,
                visual_path=v_path,
                output_path=output_path,
                ass_content=ass_content,
                width=W,
                height=H,
                fps=fps,
                quality_mode=quality_mode,
                use_gpu=use_gpu,
                bg_dim_pct=bg_dim,
                cancel_event=self.cancel_render_event,
                progress_callback=_on_main_prog,
            )
            outputs = [output_path]
            if short_fast_job:
                lyrics_aligner.fast_burn_subtitles_ffmpeg(
                    audio_path=a_path,
                    visual_path=short_fast_job["visual_path"],
                    output_path=short_fast_job["output_path"],
                    ass_content=short_fast_job["ass_content"],
                    width=1080,
                    height=1920,
                    fps=fps,
                    quality_mode=quality_mode,
                    use_gpu=use_gpu,
                    bg_dim_pct=bg_dim,
                    start_sec=short_fast_job["start_sec"],
                    clip_dur=short_fast_job["clip_dur"],
                    fade_sec=short_fast_job.get("fade_sec", 0.0),
                    cancel_event=self.cancel_render_event,
                    progress_callback=_on_short_prog,
                )
                outputs.append(short_fast_job["output_path"])

            summary = "\n".join(outputs)
            title_ok = "雙重極速直壓完成" if len(outputs) > 1 else "極速直壓完成"
            self.root.after(0, lambda: [
                self.progress_bar.config(value=100),
                self.lbl_status.config(text=f"🚀 {title_ok}（共 {len(outputs)} 支影片）！", fg=self.COLOR_ACCENT),
                messagebox.showinfo(title_ok, f"🚀 已完成輸出！\n儲存位置：\n{summary}"),
            ])
        except InterruptedError:
            self.root.after(0, lambda: [self.progress_bar.config(value=0), self.lbl_status.config(text="⏹ 已取消極速壓製", fg=self.COLOR_WARN)])
        except Exception as e:
            err = str(e)
            self.root.after(0, lambda: [self.lbl_status.config(text="極速壓製失敗", fg=self.COLOR_DANGER), messagebox.showerror("壓製失敗", err)])
        finally:
            def _restore():
                self.is_rendering = False
                self._set_busy_buttons(False)
            self.root.after(0, _restore)

    # ==================== 完整高畫質 MV 合成（支援整首＋9:16短影音雙重輸出 & 單獨輸出短片） ====================
    def _clean_filename(self, name: str) -> str:
        for ch in ['\\', '/', ':', '*', '?', '"', '<', '>', '|']:
            name = name.replace(ch, "")
        return name.strip() or "MV_Rendered"

    def _collect_render_style_cfg(self):
        fps = int(self.output_fps.get().replace("fps", "").split()[0])
        return {
            "aspect_ratio": self.aspect_ratio.get(),
            "wave_style": self.wave_style.get(),
            "wave_color": self.wave_color.get(),
            "font_size": int(self.font_size.get().split()[0]),
            "custom_font": self.custom_font_path.get(),
            "subtitle_effect": self.subtitle_effect.get(),
            "sub_backdrop": self.sub_backdrop.get(),
            "enable_glow": self.enable_glow.get(),
            "enable_gpu": self.enable_gpu.get(),
            "enable_cd": self.enable_cd.get(),
            "cd_diameter": self._get_cd_diameter(),
            "enable_wave": self.enable_wave.get(),
            "enable_pb": self.enable_pb.get(),
            "bg_dim": self.bg_dim.get(),
            "bg_blur": self.bg_blur.get(),
            "enable_vignette": self.enable_vignette.get(),
            "enable_scrim": self.enable_scrim.get(),
            "cd_offset_x": self.cd_offset_x_val,
            "cd_offset_y": self.cd_offset_y_val,
            "wave_offset_y": self.wave_offset_y_val,
            "pb_offset_x": self.pb_offset_x_val,
            "pb_offset_y": self.pb_offset_y_val,
            "sub_offset_x": self.sub_offset_x_val,
            "sub_offset_y": self.sub_offset_y_val,
            "fps": fps,
            "quality_mode": self.quality_mode.get(),
            "aligned_lines_cache": list(self.aligned_lines_cache),
        }

    def _build_short_style_cfg(self, base_cfg: dict, spec: dict) -> dict:
        sc = dict(base_cfg)
        sc["aspect_ratio"] = "9:16 直式 (1080x1920)"
        sc["font_size"] = spec["font_size"]
        sc["sub_backdrop"] = spec["sub_backdrop"]
        sc["enable_cd"] = spec["enable_cd"]
        sc["enable_wave"] = spec["enable_wave"]
        sc["enable_pb"] = spec["enable_pb"]
        sc["fade_sec"] = spec.get("fade_sec", 0.0)
        sc["cd_offset_x"] = spec.get("cd_offset_x", 0)
        sc["cd_offset_y"] = spec.get("cd_offset_y", 0)
        sc["wave_offset_y"] = spec.get("wave_offset_y", 0)
        sc["pb_offset_x"] = spec.get("pb_offset_x", 0)
        sc["pb_offset_y"] = spec.get("pb_offset_y", 0)
        sc["sub_offset_x"] = spec.get("sub_offset_x", 0)
        sc["sub_offset_y"] = spec.get("sub_offset_y", 0)
        return sc

    def start_short_only_thread(self):
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.audio_path.get().strip()
        sv_path = self.short_visual_path.get().strip()
        v_path = sv_path if (sv_path and os.path.exists(sv_path)) else self.visual_path.get().strip()
        if not a_path or not os.path.exists(a_path):
            messagebox.showerror("素材缺少", "請先在「素材與歌詞」選擇音樂檔案！")
            return
        if not v_path or not os.path.exists(v_path):
            messagebox.showerror("素材缺少", "請上傳短影音直版圖／影片，或先設定主背景視覺！")
            return

        self.stop_preview_playback()
        self.save_last_config()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy_buttons(True)
        self.progress_bar["value"] = 0
        self.lbl_status.config(text="📱 啟動 9:16 直式短影音切片渲染...", fg="#38BDF8")

        s_title = self.song_title.get().strip()
        out_dir = self.output_dir.get()
        clean_title = self._clean_filename(s_title if s_title else "MV_Rendered")
        base_cfg = self._collect_render_style_cfg()
        spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short")
        short_cfg = self._build_short_style_cfg(base_cfg, spec)

        threading.Thread(
            target=self._process_jobs_worker,
            args=(a_path, self.cd_cover_path.get(), s_title, self.txt_lyrics.get("1.0", tk.END).strip(), [
                {
                    "label": "📱 9:16 短影音切片",
                    "visual_path": spec["visual_path"],
                    "output_path": spec["output_path"],
                    "style_cfg": short_cfg,
                    "start_sec": spec["start_sec"],
                    "end_sec": spec["end_sec"],
                    "prog_range": (0.0, 100.0),
                }
            ]),
            daemon=True,
        ).start()

    def start_processing_thread(self):
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.audio_path.get().strip()
        v_path = self.visual_path.get().strip()
        cd_path = self.cd_cover_path.get().strip()
        s_title = self.song_title.get().strip()
        out_dir = self.output_dir.get().strip()
        lyrics_text = self.txt_lyrics.get("1.0", tk.END).strip()

        if not a_path or not os.path.exists(a_path):
            messagebox.showerror("素材缺少", "請選擇有效的音樂檔案！")
            return
        if not v_path or not os.path.exists(v_path):
            messagebox.showerror("素材缺少", "請選擇有效的背景影片或圖片！")
            return

        self.stop_preview_playback()
        self.save_last_config()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy_buttons(True)
        self.progress_bar["value"] = 0

        clean_title = self._clean_filename(s_title if s_title else "MV_Rendered")
        style_cfg = self._collect_render_style_cfg()
        dual_on = self.enable_dual_short.get()

        jobs = [
            {
                "label": "[1/2 整首主片]" if dual_on else "高畫質 MV",
                "visual_path": v_path,
                "output_path": os.path.join(out_dir, f"{clean_title}_rendered.mp4"),
                "style_cfg": style_cfg,
                "start_sec": 0.0,
                "end_sec": None,
                "prog_range": (0.0, 72.0) if dual_on else (0.0, 100.0),
            }
        ]
        if dual_on:
            spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short")
            jobs.append({
                "label": "[2/2 9:16短片]",
                "visual_path": spec["visual_path"],
                "output_path": spec["output_path"],
                "style_cfg": self._build_short_style_cfg(style_cfg, spec),
                "start_sec": spec["start_sec"],
                "end_sec": spec["end_sec"],
                "prog_range": (72.0, 100.0),
            })

        self.lbl_status.config(
            text="⚡ 啟動雙重高畫質渲染（整首主片 + 9:16 直式短片）..." if dual_on else "⚡ 啟動高畫質渲染引擎中...",
            fg=self.COLOR_WARN,
        )

        threading.Thread(
            target=self._process_jobs_worker,
            args=(a_path, cd_path, s_title, lyrics_text, jobs),
            daemon=True,
        ).start()

    def _process_jobs_worker(self, audio_path, cd_cover_path, song_title, lyrics_text, jobs):
        full_subtitles = self.parse_lyrics_text(lyrics_text)
        outputs = []
        try:
            for job in jobs:
                if self.cancel_render_event.is_set():
                    raise InterruptedError("使用者已取消合成。")
                self._render_single_mv(
                    audio_path=audio_path,
                    visual_path=job["visual_path"],
                    cd_cover_path=cd_cover_path,
                    song_title=song_title,
                    output_path=job["output_path"],
                    full_subtitles=full_subtitles,
                    style_cfg=job["style_cfg"],
                    start_sec=job["start_sec"],
                    end_sec=job["end_sec"],
                    stage_label=job["label"],
                    prog_range=job["prog_range"],
                )
                outputs.append(job["output_path"])

            summary = "\n".join(outputs)
            title_ok = "雙重輸出合成完成" if len(outputs) > 1 else "影片合成完成"
            self.root.after(0, lambda: [
                self.progress_bar.config(value=100),
                self.lbl_status.config(text=f"✨ {title_ok}（共 {len(outputs)} 支影片）！", fg=self.COLOR_ACCENT),
                messagebox.showinfo(title_ok, f"✨ {title_ok}！\n已儲存至：\n{summary}"),
            ])
        except InterruptedError:
            self.root.after(0, lambda: [self.progress_bar.config(value=0), self.lbl_status.config(text="⏹ 已取消高畫質合成", fg=self.COLOR_WARN)])
        except Exception as e:
            err_msg = str(e)
            self.root.after(0, lambda: [self.lbl_status.config(text="渲染失敗", fg=self.COLOR_DANGER), messagebox.showerror("錯誤", f"合成失敗：{err_msg}")])
        finally:
            def _restore():
                self.is_rendering = False
                self._set_busy_buttons(False)
            self.root.after(0, _restore)

    def _render_single_mv(
        self,
        audio_path,
        visual_path,
        cd_cover_path,
        song_title,
        output_path,
        full_subtitles,
        style_cfg,
        start_sec=0.0,
        end_sec=None,
        stage_label="高畫質 MV",
        prog_range=(0.0, 100.0),
    ):
        raw_audio_clip = None
        audio_clip = None
        bg_video_clip = None
        try:
            clean_title = self._clean_filename(song_title if song_title else "MV_Rendered")
            try:
                raw_audio_clip = AudioFileClip(audio_path)
            except Exception:
                temp_v = VideoFileClip(audio_path)
                raw_audio_clip = temp_v.audio

            full_dur = float(raw_audio_clip.duration)
            full_word_map = self._build_word_timing_map(style_cfg.get("aligned_lines_cache", []))

            if end_sec is not None:
                s_t = max(0.0, min(float(start_sec), max(0.0, full_dur - 0.5)))
                e_t = min(full_dur, max(s_t + 0.5, float(end_sec)))
                audio_clip = raw_audio_clip.subclipped(s_t, e_t) if hasattr(raw_audio_clip, "subclipped") else raw_audio_clip.subclip(s_t, e_t)
                subtitles, word_timing_map = self._slice_subtitles_and_words(full_subtitles, full_word_map, s_t, e_t)
                duration = float(e_t - s_t)
            else:
                audio_clip = raw_audio_clip
                subtitles = full_subtitles
                word_timing_map = full_word_map
                duration = full_dur

            fade_sec = float(style_cfg.get("fade_sec", 0.0) or 0.0)
            if fade_sec > 0.05 and duration > fade_sec * 2.0 + 0.4:
                fd = min(fade_sec, duration * 0.25)
                try:
                    # MoviePy 2.x 優先使用 afx；相容 MoviePy 1.x audio_fadein/audio_fadeout
                    from moviepy.audio.fx import AudioFadeIn, AudioFadeOut
                    if hasattr(audio_clip, "with_effects"):
                        audio_clip = audio_clip.with_effects([AudioFadeIn(fd), AudioFadeOut(fd)])
                    else:
                        audio_clip = audio_clip.audio_fadein(fd).audio_fadeout(fd)
                except Exception:
                    try:
                        if hasattr(audio_clip, "audio_fadein"):
                            audio_clip = audio_clip.audio_fadein(fd).audio_fadeout(fd)
                    except Exception:
                        pass
            else:
                fd = 0.0

            W, H = get_canvas_size(style_cfg["aspect_ratio"])

            atmo_overlay = build_atmosphere_overlay(
                W, H,
                bg_dim_pct=style_cfg["bg_dim"],
                enable_vignette=style_cfg["enable_vignette"],
                enable_scrim=style_cfg["enable_scrim"],
            )

            is_bg_video = visual_path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm"))
            bg_static_treated = None
            bg_duration = 1.0

            if is_bg_video:
                bg_video_clip = VideoFileClip(visual_path).without_audio()
                bg_duration = max(0.1, float(bg_video_clip.duration))
            else:
                img_raw = Image.open(visual_path).convert("RGBA")
                bg_resized = cover_resize(img_raw, W, H, resample=Image.LANCZOS)
                bg_static_treated = apply_background_treatment(bg_resized, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=atmo_overlay)

            enable_cd = style_cfg["enable_cd"]
            enable_wave = style_cfg["enable_wave"]
            enable_pb = style_cfg["enable_pb"]
            cd_diam = style_cfg["cd_diameter"]

            cd_x, cd_y, pb_x1, pb_y, pb_w, wave_cy, wave_bot_y = get_default_layout_positions(
                W, H,
                style_cfg["cd_offset_x"],
                style_cfg["cd_offset_y"],
                style_cfg["pb_offset_x"],
                style_cfg["pb_offset_y"],
                style_cfg["wave_offset_y"],
                cd_diameter=cd_diam,
            )

            color_label = style_cfg["wave_color"]
            c_primary, _, c_glow = get_theme_colors(color_label)

            cd_assets = None
            if enable_cd:
                if cd_cover_path and os.path.exists(cd_cover_path):
                    cover_img = Image.open(cd_cover_path).convert("RGBA")
                elif is_bg_video:
                    cover_img = Image.fromarray(bg_video_clip.get_frame(0)).convert("RGBA")
                else:
                    cover_img = Image.open(visual_path).convert("RGBA")
                cd_assets = build_vinyl_cd_assets(cover_img, disc_diameter=cd_diam, accent_rgb=c_primary)

            sr_vis = 22050
            num_bars = 84 if W >= H else 60
            raw_sound_vis = audio_clip.to_soundarray(fps=sr_vis)
            y_vis = raw_sound_vis.mean(axis=1) if raw_sound_vis.ndim > 1 else raw_sound_vis

            f_size = style_cfg["font_size"]
            font_main = load_font(style_cfg["custom_font"], f_size)
            font_sub = load_font(style_cfg["custom_font"], max(22, int(f_size * 0.62)))
            font_prev = load_font(style_cfg["custom_font"], max(22, int(f_size * 0.72)))
            font_title = load_font(style_cfg["custom_font"], 26)
            font_time = load_font("arialbd.ttf", 30)

            render_sub_cache = SubtitleLayerCache(max_items=32)
            peak_tracker = PeakHoldTracker(num_bars)
            display_title = song_title if song_title else clean_title

            def make_frame(t):
                if self.cancel_render_event.is_set():
                    raise InterruptedError("使用者已取消合成。")

                frame_idx = int(t * sr_vis)
                chunk = y_vis[frame_idx:frame_idx + 2048]
                target_heights = compute_log_spectrum(chunk, sr_vis, num_bars, scale=1.0)
                current_heights, current_peaks = peak_tracker.update(target_heights, gravity=0.95)

                if is_bg_video:
                    t_bg = t % bg_duration
                    frame = bg_video_clip.get_frame(t_bg)
                    raw_bg = Image.fromarray(frame).convert("RGBA")
                    bg_fit = cover_resize(raw_bg, W, H, resample=Image.BILINEAR) if raw_bg.size != (W, H) else raw_bg
                    img = apply_background_treatment(bg_fit, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=atmo_overlay)
                else:
                    img = bg_static_treated.copy()

                overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))

                if enable_wave:
                    draw_waveform_on_overlay(
                        overlay=overlay,
                        W=W,
                        H=H,
                        heights=current_heights,
                        wave_style=style_cfg["wave_style"],
                        color_label=color_label,
                        cd_center_x=cd_x + cd_diam // 2,
                        cd_center_y=cd_y + cd_diam // 2,
                        cd_diameter=cd_diam,
                        enable_cd=enable_cd,
                        wave_cy=wave_cy,
                        wave_bot_y=wave_bot_y,
                        peaks=current_peaks,
                    )

                if enable_cd and cd_assets:
                    draw_cd_on_overlay(
                        overlay=overlay,
                        cd_x=cd_x,
                        cd_y=cd_y,
                        disc_diameter=cd_diam,
                        t=t,
                        disc_assets=cd_assets,
                        song_title=display_title,
                        font_title=font_title,
                        accent_rgb=c_primary,
                    )

                if enable_pb:
                    draw_progress_bar_on_overlay(
                        overlay=overlay,
                        pb_x1=pb_x1,
                        pb_y=pb_y,
                        pb_w=pb_w,
                        t=t,
                        duration=duration,
                        color_label=color_label,
                        font_time=font_time,
                    )

                draw_subtitle_on_overlay(
                    overlay=overlay,
                    W=W,
                    H=H,
                    t=t,
                    subtitles=subtitles,
                    word_timing_map=word_timing_map,
                    font_main=font_main,
                    font_sub=font_sub,
                    font_preview=font_prev,
                    subtitle_effect=style_cfg["subtitle_effect"],
                    enable_glow=style_cfg["enable_glow"],
                    accent_rgb=c_primary,
                    sub_offset_x=style_cfg["sub_offset_x"],
                    sub_offset_y=style_cfg["sub_offset_y"],
                    cache=render_sub_cache,
                    is_live_preview=False,
                    sub_backdrop=style_cfg["sub_backdrop"],
                    glow_rgb_override=c_glow,
                )

                frame_rgb = np.array(Image.alpha_composite(img, overlay).convert("RGB"))
                if fd > 0.05:
                    if t < fd:
                        f_mul = max(0.0, min(1.0, t / fd))
                        frame_rgb = (frame_rgb.astype(np.float32) * f_mul).astype(np.uint8)
                    elif t > duration - fd:
                        f_mul = max(0.0, min(1.0, (duration - t) / fd))
                        frame_rgb = (frame_rgb.astype(np.float32) * f_mul).astype(np.uint8)
                return frame_rgb

            visualizer_clip = VideoClip(make_frame, duration=duration)
            final_clip = visualizer_clip.with_audio(audio_clip) if hasattr(visualizer_clip, "with_audio") else visualizer_clip.set_audio(audio_clip)

            p0, p1 = prog_range

            def _stage_prog(idx_f, tot_f, pct):
                mapped = p0 + (pct / 100.0) * (p1 - p0)
                self.root.after(0, lambda: [
                    self.progress_bar.config(value=mapped),
                    self.lbl_status.config(text=f"⚡ {stage_label} 合成中... {pct:.1f}% (第 {idx_f}/{tot_f} 幀)", fg=self.COLOR_ACCENT),
                ])

            logger = GuiLogger(_stage_prog)
            cpu_threads = max(2, multiprocessing.cpu_count() - 1)
            selected_codec = "h264_nvenc" if style_cfg["enable_gpu"] else "libx264"
            is_hq = "高畫質" in style_cfg.get("quality_mode", "高畫質")
            x264_preset = "veryfast" if is_hq else "ultrafast"
            x264_params = ["-crf", "19", "-pix_fmt", "yuv420p", "-movflags", "+faststart"] if is_hq else ["-crf", "23", "-pix_fmt", "yuv420p"]
            nvenc_params = ["-cq", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"] if is_hq else ["-cq", "25", "-pix_fmt", "yuv420p"]

            try:
                final_clip.write_videofile(
                    output_path,
                    fps=style_cfg["fps"],
                    codec=selected_codec,
                    audio_codec="aac",
                    audio_bitrate="192k",
                    preset="p4" if selected_codec == "h264_nvenc" else x264_preset,
                    ffmpeg_params=nvenc_params if selected_codec == "h264_nvenc" else x264_params,
                    threads=cpu_threads,
                    logger=logger,
                )
            except InterruptedError:
                raise
            except Exception:
                if self.cancel_render_event.is_set():
                    raise InterruptedError("使用者已取消合成。")
                final_clip.write_videofile(
                    output_path,
                    fps=style_cfg["fps"],
                    codec="libx264",
                    audio_codec="aac",
                    audio_bitrate="192k",
                    preset=x264_preset,
                    ffmpeg_params=x264_params,
                    threads=cpu_threads,
                    logger=logger,
                )
        finally:
            try:
                if audio_clip and audio_clip is not raw_audio_clip:
                    audio_clip.close()
                if raw_audio_clip:
                    raw_audio_clip.close()
                if bg_video_clip:
                    bg_video_clip.close()
            except Exception:
                pass

    def parse_lyrics_text(self, text):
        if HAS_ALIGNER:
            parsed = lyrics_aligner.parse_any_subtitles(text)
            if parsed and self.aligned_lines_cache:
                end_map = {
                    (round(float(item["start"]), 2), item["text"].strip()): float(item["end"])
                    for item in self.aligned_lines_cache
                }
                refined = []
                for idx, (s_sec, e_sec, ly_text) in enumerate(parsed):
                    ai_end = end_map.get((round(float(s_sec), 2), ly_text.strip()))
                    if ai_end is not None:
                        next_start = parsed[idx + 1][0] if idx + 1 < len(parsed) else ai_end + 0.3
                        target_end = max(s_sec + 0.2, ai_end + 0.15)
                        e_sec = min(next_start, target_end) if next_start > s_sec + 0.15 else target_end
                    refined.append((s_sec, max(s_sec + 0.15, e_sec), ly_text))
                return refined
            return parsed

        subtitles = []
        raw_list = []
        for line in text.splitlines():
            line = line.strip()
            if not line or ("," not in line and "，" not in line):
                continue
            sep = "," if "," in line else "，"
            parts = line.split(sep, 1)
            ts_str, ly_text = parts[0].strip(), parts[1].strip()
            try:
                m, s = ts_str.split(":")
                raw_list.append((int(m) * 60 + float(s), ly_text))
            except Exception:
                continue

        raw_list.sort(key=lambda x: x[0])
        for i, (start_sec, ly_text) in enumerate(raw_list):
            end_sec = raw_list[i + 1][0] if i + 1 < len(raw_list) else start_sec + 10.0
            subtitles.append((start_sec, end_sec, ly_text))
        return subtitles


if __name__ == "__main__":
    # 優先啟動現代 PyQt6 剪輯工作室介面（CapCut Pro × Suno Studio 風格），若環境缺 PyQt6 則自動退回 Tkinter
    try:
        from studio_app import launch_studio_app
        launch_studio_app()
    except Exception:
        root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
        app = MusicVideoMakerApp(root)
        root.mainloop()
