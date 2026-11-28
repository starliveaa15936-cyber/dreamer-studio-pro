# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — PyQt6 現代影音剪輯工作室主程式
參考 CapCut Pro × Suno Studio × Linear 三區專業剪輯檯架構：
- 頂部極簡指令列（品牌徽章 + 風格存讀 + 右上角極速／高畫質雙核心匯出鍵）
- 中左檢視器（圓角膠囊分頁：素材歌詞 / 視覺風格 / 排版微調 / 9:16 短片）
- 中右沉浸電影預覽檯（大畫面 16:9 / 9:16 即時切換 + 元件直接拖曳吸附 + 精簡播控與渲染列）
- 底部全寬多軌剪輯時間軸（時間尺規 + 漸層音訊波形 + 逐句可點擊試聽歌詞色塊 + 9:16 綠框區間拉桿）
"""

from datetime import datetime
import json
import multiprocessing
import os
import subprocess
import sys
import threading
import warnings
from typing import Dict, List, Optional, Set, Tuple

import numpy as np
from PIL import Image, ImageFont
from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QCursor, QFont, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

warnings.filterwarnings("ignore")

try:
    from moviepy import AudioFileClip, VideoClip, VideoFileClip
except ImportError:
    from moviepy.editor import AudioFileClip, VideoClip, VideoFileClip

try:
    from proglog import ProgressBarLogger as BASE_LOGGER
except Exception:
    class BASE_LOGGER:
        def __init__(self):
            self.state = {}
        def callback(self, **changes):
            pass

try:
    import lyrics_aligner
    HAS_ALIGNER = True
except Exception:
    lyrics_aligner = None
    HAS_ALIGNER = False

from mv_renderer import (
    ASPECT_PRESETS,
    BG_MOTION_STYLES,
    BUILT_IN_PRESETS,
    CD_SIZE_MAP,
    COLOR_THEMES,
    ENDING_EFFECTS,
    PARTICLE_STYLES,
    SHORT_CTA_STYLES,
    SHORT_CTA_TIMINGS,
    STORYBOARD_TRANSITIONS,
    SUBTITLE_BACKDROPS,
    SUBTITLE_EFFECTS,
    WAVE_STYLES,
    AudioPreviewPlayer,
    PeakHoldTracker,
    SubtitleLayerCache,
    apply_background_treatment,
    apply_ending_effect_to_frame,
    blend_storyboard_frames,
    build_atmosphere_overlay,
    build_vinyl_cd_assets,
    compute_log_spectrum,
    cover_resize,
    create_default_studio_backdrop,
    draw_beat_particles_on_overlay,
    draw_cd_on_overlay,
    draw_cinema_letterbox_on_overlay,
    draw_intro_title_card_on_overlay,
    draw_progress_bar_on_overlay,
    draw_short_cta_on_overlay,
    draw_subtitle_on_overlay,
    draw_watermark_on_overlay,
    draw_waveform_on_overlay,
    get_canvas_size,
    get_default_layout_positions,
    get_ending_effect_duration,
    get_theme_colors,
    load_font,
    prepare_animated_bg_base,
    prepare_watermark_asset,
    render_animated_bg_frame,
)
from ui_widgets import (
    STUDIO_QSS,
    BatchQueueDialog,
    CinemaPreviewCanvas,
    ColorSwatchWidget,
    DropLineEdit,
    GeminiStudioDialog,
    InsertLyricDialog,
    LrclibSearchDialog,
    LyricsCodeEditor,
    MissingLyricsDialog,
    PreflightDialog,
    ProjectManagerDialog,
    SessionChoiceDialog,
    StoryboardEditorDialog,
    StudioTimelineWidget,
    ToggleSwitch,
    WordTimingEditorDialog,
    make_card,
)


from core.beat_analyzer import (
    analyze_audio_rhythm,
    plan_storyboard_schedule,
    sample_rhythm_at,
    sample_storyboard_blend,
    suggest_preview_10s_range,
    suggest_short_chorus_range,
)
from core.color_matcher import suggest_theme_from_image
from core.history import UndoRedoStack
from core.preflight import run_export_preflight
from core.projects import BatchRenderQueue, ProjectLibrary
from core.updater import APP_VERSION, check_github_update
from core.config import (
    clamp_element_offset,
    format_offset_px,
    get_config_paths,
    get_default_desktop_dir,
    is_bg_motion_static,
    label_to_key,
    load_gemini_api_key_secret,
    load_json_safe,
    match_font_size_label,
    resolve_valid_output_dir,
    save_gemini_api_key_secret,
    migrate_config_for_ui,
    normalize_aspect_key,
    normalize_bg_motion_key,
    normalize_color_key,
    normalize_config_for_save,
    normalize_ending_effect_key,
    normalize_particle_style_key,
    normalize_short_cta_style_key,
    normalize_short_cta_timing_key,
    normalize_storyboard_transition_key,
    normalize_sub_backdrop_key,
    normalize_subtitle_effect_key,
    normalize_wave_style_key,
    parse_font_size_int,
    parse_fps_value,
    parse_offset_px,
    save_json_atomic,
)
from core.hardware import choose_align_device_and_compute
from core.logging_utils import get_logger, setup_logging
from core.lyrics_ops import (
    build_word_timing_map,
    clean_filename,
    format_mmss_short,
    parse_lyrics_with_cache,
    parse_time_str,
    slice_export_lines_for_range,
    slice_subtitles_and_words,
    sort_lyrics_chronologically,
    strip_line_timestamp,
)
from core.render_engine import render_mv_video
from core.thumbnail import generate_youtube_thumbnail

logger = get_logger("studio_app")

CONFIG_FILE, SESSION_FILE = get_config_paths(os.path.dirname(os.path.abspath(__file__)))


class _GuiLogger(BASE_LOGGER):
    def __init__(self, callback):
        super().__init__()
        self._cb = callback

    def callback(self, **changes):
        for _, v in self.state.get("bars", {}).items():
            total = v.get("total", 0)
            index = v.get("index", 0)
            if total > 0:
                self._cb(index, total, (index / total) * 100.0)


class _WorkerSignals(QObject):
    progress = pyqtSignal(float, str, str)  # pct, text, color_hex
    alignDone = pyqtSignal(dict)
    alignError = pyqtSignal(str)
    alignCancelled = pyqtSignal()
    missingLyricsDone = pyqtSignal(dict)
    missingLyricsError = pyqtSignal(str)
    renderDone = pyqtSignal(str, list)  # title, outputs
    renderError = pyqtSignal(str, str)  # title, err
    renderCancelled = pyqtSignal(str)
    workerFinished = pyqtSignal(str)  # "align" or "render"


class DreamerStudioWindow(QMainWindow):
    def __init__(self, prompt_session: Optional[bool] = None):
        super().__init__()
        self.setWindowTitle("Dreamer Studio Pro — AI 音樂歌詞 MV 工作室")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowSystemMenuHint
        )
        self.setMinimumSize(1120, 740)

        # 自適應寬螢幕尺寸（1920x1080 下為寬敞 1440x900）
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            w = min(1440, max(1140, geo.width() - 60))
            h = min(900, max(760, geo.height() - 48))
            self.resize(w, h)
            self.move(geo.x() + (geo.width() - w) // 2, geo.y() + (geo.height() - h) // 2)
        else:
            self.resize(1400, 880)

        self._drag_win_pos: Optional[QPoint] = None
        self._signals = _WorkerSignals()
        self._connect_worker_signals()

        # ==================== 狀態與快取 ====================
        self.preview_mode = "main"  # "main" 或 "short"
        self.audio_duration: float = 0.0
        self.preview_time: float = 0.0
        self.cached_sr: int = 22050
        self.cached_audio_data: Optional[np.ndarray] = None
        self.cached_wave_envelope: Optional[np.ndarray] = None

        self.cached_bg_raw: Optional[Image.Image] = None
        self.cached_bg_size: Optional[Tuple[int, int]] = None
        self.cached_short_bg_raw: Optional[Image.Image] = None
        self.cached_short_bg_size: Optional[Tuple[int, int]] = None
        self.cached_bg_treated_key = None
        self.cached_bg_treated_prev: Optional[Image.Image] = None
        self.rhythm_data: Optional[dict] = None
        self.storyboard_paths: List[str] = []
        self.storyboard_items: List[dict] = []  # [{"path": str, "start_sec": Optional[float]}]
        self.cached_storyboard_raws: List[Image.Image] = []
        self.cached_storyboard_treated: List[Image.Image] = []
        self.cached_storyboard_key = None
        self.storyboard_schedule: List[Tuple[float, float, int]] = []
        self.cached_default_bg: Optional[Image.Image] = None
        self.cached_default_bg_size: Optional[Tuple[int, int]] = None
        self.cached_atmo_key = None
        self.cached_atmo_overlay: Optional[Image.Image] = None
        self.cached_cd_key = None
        self.cached_cd_assets = None
        self._font_cache: Dict = {}

        # 動態背景影片預覽器
        self._preview_vid_clip = None
        self._preview_vid_path: Optional[str] = None
        self._preview_vid_dur: float = 1.0
        self._preview_vid_last_bucket: int = -1
        self._preview_vid_frame_rgba: Optional[Image.Image] = None

        # 歌詞與未匹配追蹤
        self.aligned_lines_cache: List[dict] = []
        self._cached_subs_text: Optional[str] = None
        self._cached_subs_cache_id: Optional[int] = None
        self._cached_subs: List[Tuple[float, float, str]] = []
        self._cached_subs_with_ln: List[Tuple[float, float, str, int]] = []
        self._cached_word_map: Dict = {}
        self.unmatched_lines: Set[int] = set()
        self.supplemented_lines: Set[int] = set()
        self.last_highlighted_line: Optional[int] = None

        # 主片與 9:16 短片獨立偏移座標
        self.cd_offset_x_val = 0
        self.cd_offset_y_val = 0
        self.wave_offset_y_val = 0
        self.pb_offset_x_val = 0
        self.pb_offset_y_val = 0
        self.sub_offset_x_val = 0
        self.sub_offset_y_val = 0

        self.short_cd_offset_x_val = 0
        self.short_cd_offset_y_val = 0
        self.short_wave_offset_y_val = 0
        self.short_pb_offset_x_val = 0
        self.short_pb_offset_y_val = 0
        self.short_sub_offset_x_val = 0
        self.short_sub_offset_y_val = 0
        self.short_cta_offset_x_val = 0
        self.short_cta_offset_y_val = 0
        self.short_cta_sub_offset_x_val = 0
        self.short_cta_sub_offset_y_val = 0
        self.watermark_offset_x_val = 0
        self.watermark_offset_y_val = 0
        self.short_watermark_offset_x_val = 0
        self.short_watermark_offset_y_val = 0

        self.last_sub_bbox = None
        self.last_cd_bbox = None
        self.last_pb_bbox = None
        self.last_wave_bbox = None
        self.last_cta_like_bbox = None
        self.last_cta_sub_bbox = None
        self.last_watermark_bbox = None
        self._watermark_preview_cache_key = None
        self._watermark_preview_cache_img = None
        self.undo_stack = UndoRedoStack(max_depth=50)
        self._pre_drag_snapshot = None
        self._undo_applying = False
        self.project_library = ProjectLibrary()
        self.batch_queue = BatchRenderQueue()
        self.dragging_target: Optional[str] = None
        self.hover_target: Optional[str] = None
        self.drag_start_canvas = (0, 0)
        self.snap_guide_v = False
        self.snap_guide_h = False

        # 音訊播放與渲染執行緒控制
        self.preview_sub_cache = SubtitleLayerCache(max_items=32)
        self.preview_peak_tracker = PeakHoldTracker(72)
        self.audio_player = AudioPreviewPlayer()
        self.is_aligning = False
        self.is_rendering = False
        self.cancel_render_event = threading.Event()
        self.cancel_align_event = threading.Event()
        self._scrub_was_playing = False
        self._snippet_stop_at: Optional[float] = None
        self.gemini_api_key: str = ""
        self.gemini_use_vertexai: bool = True
        self.gemini_gcp_project: str = ""
        self.gemini_gcp_location: str = "global"
        self._suppress_ui_events = False
        self.session_rendered: bool = False
        self.session_rendered_at: str = ""
        self._last_preview_error_sig: Optional[str] = None
        self._pending_startup_session: Optional[dict] = None
        self._prompt_session_enabled: bool = (
            bool(prompt_session)
            if prompt_session is not None
            else (os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen")
        )

        # 25fps 播放定時器 & 預覽節流計時器
        self._play_timer = QTimer(self)
        self._play_timer.setInterval(40)
        self._play_timer.timeout.connect(self._on_playback_tick)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(120)
        self._debounce_timer.timeout.connect(self._on_debounced_lyrics_change)

        self._build_ui()
        self._setup_shortcuts()
        self.load_last_config()
        self._prepare_startup_session()
        self._refresh_color_swatch()
        self._refresh_dual_short_ui()
        QTimer.singleShot(60, self.update_live_preview)
        if self._pending_startup_session is not None:
            QTimer.singleShot(90, self._prompt_startup_session_dialog)

    # ==================== 建構整體三區現代剪輯檯 UI ====================
    def _build_ui(self):
        shell = QWidget()
        shell.setObjectName("RootShell")
        self.setCentralWidget(shell)
        root_lay = QVBoxLayout(shell)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # 1. 頂部極簡指令列 (CapCut / Figma 模式)
        root_lay.addWidget(self._build_title_bar())

        # 2. 中央雙欄可調工作區（左檢視器 + 右電影監看舞台）
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        self.inspector_pane = self._build_inspector_pane()
        self.stage_pane = self._build_stage_pane()
        splitter.addWidget(self.inspector_pane)
        splitter.addWidget(self.stage_pane)
        splitter.setStretchFactor(0, 44)
        splitter.setStretchFactor(1, 56)
        splitter.setSizes([590, 840])
        root_lay.addWidget(splitter, 1)

        # 3. 底部全寬多軌剪輯時間軸 (CapCut Pro 靈魂區)
        timeline_dock = QFrame()
        timeline_dock.setObjectName("TimelineDock")
        tl_lay = QVBoxLayout(timeline_dock)
        tl_lay.setContentsMargins(0, 0, 0, 0)
        tl_lay.setSpacing(0)

        self.timeline = StudioTimelineWidget()
        self.timeline.scrubStarted.connect(self._on_timeline_scrub_start)
        self.timeline.scrubMoved.connect(self._on_timeline_scrub_move)
        self.timeline.scrubReleased.connect(self._on_timeline_scrub_release)
        self.timeline.lyricClipClicked.connect(self._on_timeline_clip_clicked)
        self.timeline.lyricClipRangeChanged.connect(self._on_timeline_clip_range_changed)
        self.timeline.contextInsertRequested.connect(self.open_insert_lyric_dialog)
        self.timeline.contextStampCursorRequested.connect(self._stamp_cursor_line_to_time)
        self.timeline.contextDetectMissingRequested.connect(self.start_missing_lyrics_at_time)
        self.timeline.contextEditClipRequested.connect(self._edit_lyric_line_text)
        self.timeline.contextDeleteClipRequested.connect(self._delete_lyric_line_by_no)
        self.timeline.shortRangeChanged.connect(self._on_timeline_short_range_dragged)
        tl_lay.addWidget(self.timeline)

        # 底部極細狀態列 + 右下角縮放握把
        foot = QFrame()
        foot.setFixedHeight(22)
        foot.setStyleSheet("background-color: #090B10; border-top: 1px solid #181E2D;")
        f_lay = QHBoxLayout(foot)
        f_lay.setContentsMargins(12, 0, 4, 0)
        f_lay.setSpacing(12)
        lbl_tip = QLabel("Space 播放/暫停  ·  Ctrl+I 插入歌詞  ·  滾輪縮放時間軸  ·  拖曳色塊左右邊緣可縮短／拉長（自動防重疊）  ·  右鍵快速編輯")
        lbl_tip.setStyleSheet("color: #55617D; font-size: 10px;")
        f_lay.addWidget(lbl_tip)
        f_lay.addStretch()
        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        f_lay.addWidget(grip, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        tl_lay.addWidget(foot)

        root_lay.addWidget(timeline_dock, 0)

    def _build_title_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("TitleBar")
        bar.setFixedHeight(48)
        bar.installEventFilter(self)
        self._title_bar = bar

        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 0, 0, 0)
        lay.setSpacing(6)

        badge = QLabel("✦ PRO")
        badge.setObjectName("BrandBadge")
        lay.addWidget(badge)

        title = QLabel("Dreamer Studio")
        title.setObjectName("BrandTitle")
        lay.addWidget(title)

        sub = QLabel("AI 歌詞對軸 · 雙重輸出 MV")
        sub.setObjectName("BrandSub")
        lay.addWidget(sub)

        lay.addSpacing(4)
        audio_pill = QLabel(f"🔊 {self.audio_player.backend_name}")
        audio_pill.setObjectName("StatusPill")
        lay.addWidget(audio_pill)

        lay.addStretch()

        # 全域復原 / 重做 (Ctrl+Z / Ctrl+Y)
        self.btn_undo = QPushButton("↶")
        self.btn_undo.setProperty("variant", "ghost")
        self.btn_undo.setFixedSize(28, 26)
        self.btn_undo.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700;")
        self.btn_undo.setToolTip("復原上一步 (Ctrl+Z)")
        self.btn_undo.setEnabled(False)
        self.btn_undo.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_undo.clicked.connect(self.perform_undo)
        lay.addWidget(self.btn_undo)

        self.btn_redo = QPushButton("↷")
        self.btn_redo.setProperty("variant", "ghost")
        self.btn_redo.setFixedSize(28, 26)
        self.btn_redo.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700;")
        self.btn_redo.setToolTip("重做下一步 (Ctrl+Y)")
        self.btn_redo.setEnabled(False)
        self.btn_redo.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_redo.clicked.connect(self.perform_redo)
        lay.addWidget(self.btn_redo)

        # Gemini AI 雲端創作助理（翻譯 / 聽歌補詞 / 校字 / 生成背景圖 / YouTube 文案）
        btn_gemini_top = QPushButton("✨ Gemini AI")
        btn_gemini_top.setProperty("variant", "indigo")
        btn_gemini_top.setStyleSheet("padding: 4px 8px; font-size: 11.5px;")
        btn_gemini_top.setToolTip("開啟 Google Gemini AI 創作助理：雙語翻譯、聽歌補詞、智慧校字、生成 MV 視覺圖與 YouTube 文案")
        btn_gemini_top.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_gemini_top.clicked.connect(lambda: self.open_gemini_studio_dialog(0))
        lay.addWidget(btn_gemini_top)

        # 批次佇列渲染快捷鍵
        btn_batch = QPushButton("📦 佇列")
        btn_batch.setProperty("variant", "ghost")
        btn_batch.setStyleSheet("padding: 4px 8px; font-size: 11.5px;")
        btn_batch.setToolTip("開啟多曲批次佇列渲染：一次排入多首 MV 依序自動算完")
        btn_batch.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_batch.clicked.connect(self.open_batch_queue_dialog)
        lay.addWidget(btn_batch)

        # 收納式「📁 專案 ▾」功能選單（避免 1120px / 1280px 視窗頂部按鈕擠扁截斷！）
        btn_proj_menu = QPushButton("📁 專案 ▾")
        btn_proj_menu.setProperty("variant", "ghost")
        btn_proj_menu.setStyleSheet("padding: 4px 8px; font-size: 11.5px;")
        btn_proj_menu.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        proj_menu = QMenu(btn_proj_menu)
        proj_menu.setStyleSheet(
            "QMenu { background-color: #141926; color: #E2E8F0; border: 1px solid #2A3550; border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 6px 16px; border-radius: 5px; }"
            "QMenu::item:selected { background-color: #1E293B; color: #38BDF8; }"
            "QMenu::separator { height: 1px; background: #25304A; margin: 4px 8px; }"
        )
        proj_menu.addAction("📁 多歌曲專案庫 (.dsp.json)", self.open_project_manager_dialog)
        proj_menu.addAction("✨ 開啟全新工作區（保留風格）", lambda: self.start_new_workspace(confirm=True, keep_style=True, persist=True))
        proj_menu.addSeparator()
        proj_menu.addAction("💾 儲存目前風格設定", self.save_preset)
        proj_menu.addAction("📂 載入風格設定", self.load_preset)
        proj_menu.addSeparator()
        proj_menu.addAction(f"🔄 檢查版本更新 (v{APP_VERSION})", self.check_for_updates_action)
        btn_proj_menu.setMenu(proj_menu)
        lay.addWidget(btn_proj_menu)

        lay.addSpacing(4)

        # 視窗控制按鈕
        for txt, variant, fn in [
            ("─", "winCtrl", self.showMinimized),
            ("□", "winCtrl", self._toggle_maximize),
            ("✕", "winClose", self.close),
        ]:
            b = QPushButton(txt)
            b.setProperty("variant", variant)
            b.setFixedSize(42, 48)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(fn)
            if txt == "□":
                self.btn_max = b
            lay.addWidget(b)

        return bar

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
            self.btn_max.setText("□")
        else:
            self.showMaximized()
            self.btn_max.setText("❐")

    def eventFilter(self, obj, event):
        if obj is getattr(self, "_title_bar", None):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if not self.isMaximized():
                    self._drag_win_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            elif event.type() == QEvent.Type.MouseMove and self._drag_win_pos is not None:
                self.move(event.globalPosition().toPoint() - self._drag_win_pos)
                return True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_win_pos = None
                return True
            elif event.type() == QEvent.Type.MouseButtonDblClick:
                self._toggle_maximize()
                return True
        return super().eventFilter(obj, event)

    # ==================== 左欄：現代膠囊分頁檢視器 ====================
    def _build_inspector_pane(self) -> QFrame:
        pane = QFrame()
        pane.setObjectName("InspectorPane")
        pane.setMinimumWidth(470)
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(9)

        # 膠囊分頁切換列
        strip = QFrame()
        strip.setObjectName("TabStrip")
        s_lay = QHBoxLayout(strip)
        s_lay.setContentsMargins(3, 3, 3, 3)
        s_lay.setSpacing(4)

        self._tab_btns: Dict[str, QPushButton] = {}
        tabs_meta = [
            ("studio", "🎵 素材與歌詞"),
            ("visual", "✨ 視覺與特效"),
            ("layout", "🎛️ 排版與微調"),
            ("shorts", "📱 9:16 短片"),
        ]
        for idx, (tid, text) in enumerate(tabs_meta):
            btn = QPushButton(text)
            btn.setProperty("tabBtn", True)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.clicked.connect(lambda _=False, k=tid, i=idx: self._switch_tab(k, i))
            s_lay.addWidget(btn, 1)
            self._tab_btns[tid] = btn
        lay.addWidget(strip)

        self.tab_stack = QStackedWidget()
        self.tab_stack.addWidget(self._build_tab_studio())
        self.tab_stack.addWidget(self._build_tab_visual())
        self.tab_stack.addWidget(self._build_tab_layout())
        self.tab_stack.addWidget(self._build_tab_shorts())
        # 讓左欄檢視器內所有下拉選單自適應卡片欄寬，徹底消除任何欄位撐破橫向捲軸
        for cb in self.tab_stack.findChildren(QComboBox):
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
            cb.setMinimumWidth(90)
        lay.addWidget(self.tab_stack, 1)

        self._switch_tab("studio", 0)
        return pane

    def _switch_tab(self, tab_id: str, index: int):
        self.tab_stack.setCurrentIndex(index)
        for tid, btn in self._tab_btns.items():
            btn.setProperty("active", tid == tab_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _make_file_row(self, placeholder: str, file_filter: str, on_pick, clear_cb=None) -> Tuple[QHBoxLayout, DropLineEdit]:
        row = QHBoxLayout()
        row.setSpacing(5)
        ent = DropLineEdit(placeholder=placeholder, read_only=True)
        ent.fileDropped.connect(on_pick)
        row.addWidget(ent, 1)

        btn_b = QPushButton("瀏覽")
        btn_b.setFixedHeight(28)
        btn_b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_b.clicked.connect(lambda: self._browse_file(file_filter, on_pick))
        row.addWidget(btn_b)

        if clear_cb:
            btn_c = QPushButton("✕")
            btn_c.setFixedSize(28, 28)
            btn_c.setProperty("variant", "danger")
            btn_c.setStyleSheet("padding: 0px; font-size: 12px;")
            btn_c.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_c.clicked.connect(clear_cb)
            row.addWidget(btn_c)
        return row, ent

    # ---------- Tab 1: 素材與 AI 歌詞 ----------
    def _build_tab_studio(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(9)

        # Card 1: 素材檔案
        c_media, m_lay = make_card("📁 素材檔案與歌名", "支援直接拖放檔案至輸入框")

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(5)

        lbl_a = QLabel("音樂本體")
        lbl_a.setObjectName("FieldLabel")
        r_a, self.ent_audio = self._make_file_row(
            "拖入或選擇 .mp3 / .wav / .flac / .mp4",
            "音訊或影片 (*.mp3 *.wav *.flac *.m4a *.mp4)",
            self._on_audio_selected,
        )
        g.addWidget(lbl_a, 0, 0)
        g.addLayout(r_a, 0, 1)

        lbl_v = QLabel("背景圖影")
        lbl_v.setObjectName("FieldLabel")
        r_v, self.ent_visual = self._make_file_row(
            "拖入或選擇 .mp4 / .jpg / .png（留空用預設極光）",
            "影片或圖片 (*.mp4 *.mov *.avi *.mkv *.jpg *.png *.jpeg *.webp)",
            self._on_visual_selected,
        )
        g.addWidget(lbl_v, 1, 0)
        g.addLayout(r_v, 1, 1)

        # CD 封面與歌名並排
        sub_row = QHBoxLayout()
        sub_row.setSpacing(8)

        cd_col = QVBoxLayout()
        cd_col.setSpacing(3)
        l_cd = QLabel("CD 封面 (選填)")
        l_cd.setObjectName("FieldLabel")
        cd_col.addWidget(l_cd)
        r_cd, self.ent_cd_cover = self._make_file_row(
            "留空自動取背景圖",
            "圖片 (*.jpg *.png *.jpeg *.webp)",
            self._on_cd_cover_selected,
            clear_cb=self._clear_cd_cover,
        )
        cd_col.addLayout(r_cd)

        name_col = QVBoxLayout()
        name_col.setSpacing(3)
        l_nm = QLabel("歌曲名稱 (顯示於黑膠與檔名)")
        l_nm.setObjectName("FieldLabel")
        name_col.addWidget(l_nm)
        self.ent_song_title = QLineEdit()
        self.ent_song_title.setPlaceholderText("輸入歌名（載入音樂自動帶入）")
        self.ent_song_title.textChanged.connect(lambda: self._debounce_timer.start())
        name_col.addWidget(self.ent_song_title)

        sub_row.addLayout(cd_col, 1)
        sub_row.addLayout(name_col, 1)

        m_lay.addLayout(g)
        m_lay.addLayout(sub_row)

        # 多圖／短片分鏡故事板 + 節拍副歌偵測摘要列
        sb_row = QHBoxLayout()
        sb_row.setSpacing(5)
        lbl_sb_t = QLabel("🎞️ 分鏡故事板")
        lbl_sb_t.setObjectName("FieldLabel")
        sb_row.addWidget(lbl_sb_t)

        self.lbl_storyboard_info = QLabel("單鏡模式（可加圖／短片踩副歌平滑切換）")
        self.lbl_storyboard_info.setStyleSheet("color: #94A3B8; font-size: 11px;")
        sb_row.addWidget(self.lbl_storyboard_info, 1)

        btn_sb_add = QPushButton("＋ 加圖影")
        btn_sb_add.setProperty("variant", "chip")
        btn_sb_add.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_sb_add.setToolTip("加入 1~7 個額外圖片或短片，自動依副歌／重拍平滑淡入淡出切換")
        btn_sb_add.clicked.connect(self.add_storyboard_images)
        sb_row.addWidget(btn_sb_add)

        btn_sb_edit = QPushButton("編輯分鏡")
        btn_sb_edit.setProperty("variant", "chip")
        btn_sb_edit.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_sb_edit.setToolTip("開啟分鏡時間軸編輯器：支援圖片與短片混剪、排序、手動指定每鏡切入時間")
        btn_sb_edit.clicked.connect(self.open_storyboard_editor)
        sb_row.addWidget(btn_sb_edit)

        btn_sb_clr = QPushButton("清空")
        btn_sb_clr.setProperty("variant", "chip")
        btn_sb_clr.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_sb_clr.clicked.connect(self.clear_storyboard_images)
        sb_row.addWidget(btn_sb_clr)
        m_lay.addLayout(sb_row)

        lay.addWidget(c_media)

        # Card 2: AI 強制對齊與歌詞工作室
        c_lrc, l_lay = make_card("✨ AI 強制對齊 & 歌詞時間軸", "雙語以 || 分隔 · 雙擊句即聽對軸")

        # AI 模型參數列
        ai_row1 = QHBoxLayout()
        ai_row1.setSpacing(5)
        self.cb_align_model = QComboBox()
        self.cb_align_model.addItems(self._build_model_choices())
        idx_small = next((i for i in range(self.cb_align_model.count()) if self.cb_align_model.itemText(i).startswith("small")), 0)
        self.cb_align_model.setCurrentIndex(idx_small)
        self.cb_align_model.setMinimumWidth(116)
        self.cb_align_model.currentIndexChanged.connect(self._refresh_align_device_badge)
        ai_row1.addWidget(self.cb_align_model, 1)

        self.cb_align_lang = QComboBox()
        self.cb_align_lang.addItems(["自動偵測", "zh (中文)", "en (英文)", "ja (日文)", "ko (韓文)"])
        self.cb_align_lang.setFixedWidth(92)
        ai_row1.addWidget(self.cb_align_lang)

        self.sw_voice_filter = ToggleSwitch("濾波", accent="#06B6D4")
        self.sw_voice_filter.setChecked(True)
        self.sw_voice_filter.setToolTip("只保留人聲頻段進行對齊")
        ai_row1.addWidget(self.sw_voice_filter)

        self.sw_vocal_sep = ToggleSwitch("分離", accent="#F59E0B")
        self.sw_vocal_sep.setChecked(False)
        self.sw_vocal_sep.setToolTip("使用 HTDemucs AI 剝離重鼓點與重金屬伴奏（對齊更準，多耗約 15~30 秒）")
        ai_row1.addWidget(self.sw_vocal_sep)

        self.sw_auto_missing = ToggleSwitch("掃漏詞", accent="#2DD4BF")
        self.sw_auto_missing.setChecked(True)
        self.sw_auto_missing.setToolTip(
            "對齊後共用同一個 AI 模型自動掃描空白時段人聲，把漏唱歌詞以青綠色標註進編輯框與時間軸供審核（歌詞框留空時自動全曲聽寫）"
        )
        self.sw_auto_missing.toggled.connect(self._sync_align_button_label)
        ai_row1.addWidget(self.sw_auto_missing)
        l_lay.addLayout(ai_row1)

        # 硬體推論裝置徽章列（清楚告知目前跑 GPU CUDA 或 CPU 防呆）
        dev_row = QHBoxLayout()
        dev_row.setSpacing(6)
        self.lbl_align_device = QLabel("")
        self.lbl_align_device.setStyleSheet("color: #38BDF8; font-size: 10.5px; font-weight: 600;")
        dev_row.addWidget(self.lbl_align_device)
        dev_row.addStretch()
        l_lay.addLayout(dev_row)
        self._refresh_align_device_badge()

        # 主動作列（合一「AI 對齊＆掃漏詞」+ Gemini 雲端助理，拆兩排不擠壓）
        ai_row2 = QHBoxLayout()
        ai_row2.setSpacing(6)
        self.btn_ai_align = QPushButton("✨ AI 對齊＆掃漏詞")
        self.btn_ai_align.setProperty("variant", "cyan")
        self.btn_ai_align.setStyleSheet("padding: 5px 10px; font-size: 11.5px;")
        self.btn_ai_align.setToolTip("一鍵對齊歌詞並自動掃描空白段落漏唱人聲（補入句以青綠色標註供保留或刪除；歌詞框留空時自動全曲 AI 聽寫）")
        self.btn_ai_align.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_ai_align.clicked.connect(self.start_ai_align_thread)
        ai_row2.addWidget(self.btn_ai_align, 2)

        btn_gemini_lrc = QPushButton("✨ Gemini 助理")
        btn_gemini_lrc.setProperty("variant", "indigo")
        btn_gemini_lrc.setStyleSheet("padding: 5px 10px; font-size: 11.5px;")
        btn_gemini_lrc.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_gemini_lrc.setToolTip("開啟 Gemini AI 助理（雙語翻譯 / 聽歌校字 / 雲端聽寫 / 生成視覺圖 / YouTube 文案）")
        btn_gemini_lrc.clicked.connect(lambda: self.open_gemini_studio_dialog(0))
        ai_row2.addWidget(btn_gemini_lrc, 1)
        l_lay.addLayout(ai_row2)

        lrc_tool_row = QHBoxLayout()
        lrc_tool_row.setSpacing(5)
        btn_lrclib = QPushButton("🌐 抓歌詞")
        btn_lrclib.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_lrclib.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_lrclib.setToolTip("從 LRCLIB 免費公開庫依歌名搜尋同步或純文字歌詞")
        btn_lrclib.clicked.connect(self.open_lrclib_search_dialog)
        lrc_tool_row.addWidget(btn_lrclib)

        btn_imp = QPushButton("📂 匯入")
        btn_imp.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_imp.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_imp.clicked.connect(self.import_lyrics_file)
        lrc_tool_row.addWidget(btn_imp)

        btn_cln = QPushButton("🧹 清標籤")
        btn_cln.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_cln.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_cln.clicked.connect(self.clean_suno_tags_action)
        lrc_tool_row.addWidget(btn_cln)

        btn_wt = QPushButton("🔤 逐字")
        btn_wt.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_wt.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_wt.setToolTip("微調卡拉 OK 逐字掃光的單字起迄秒數（0.01s 精度）")
        btn_wt.clicked.connect(self.open_word_timing_editor)
        lrc_tool_row.addWidget(btn_wt)

        lrc_tool_row.addStretch()

        lbl_ex = QLabel("匯出")
        lbl_ex.setObjectName("MutedHint")
        lrc_tool_row.addWidget(lbl_ex)
        for fmt in ("srt", "lrc", "ass"):
            b = QPushButton(fmt.upper())
            b.setProperty("variant", "chip")
            b.setStyleSheet("padding: 3px 6px; font-size: 10.5px;")
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(lambda _=False, f=fmt: self.export_subtitles_file(f))
            lrc_tool_row.addWidget(b)
        l_lay.addLayout(lrc_tool_row)

        # 全體時間軸微調條
        shift_row = QHBoxLayout()
        shift_row.setSpacing(3)
        lbl_sh = QLabel("偏移")
        lbl_sh.setObjectName("FieldLabel")
        lbl_sh.setToolTip("全體歌詞時間軸統一提前／延後（單位：秒）")
        shift_row.addWidget(lbl_sh)
        for lab, d in [("-0.5", -0.5), ("-0.2", -0.2), ("-0.1", -0.1), ("+0.1", 0.1), ("+0.2", 0.2), ("+0.5", 0.5)]:
            b = QPushButton(lab)
            b.setProperty("variant", "chip")
            b.setStyleSheet("padding: 3px 4px; font-size: 10px;")
            b.setToolTip(f"全體歌詞時間軸偏移 {lab} 秒")
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(lambda _=False, delta=d: self.shift_all_timestamps(delta))
            shift_row.addWidget(b)
        shift_row.addStretch()
        btn_f2 = QPushButton("📍 打點")
        btn_f2.setProperty("variant", "indigo")
        btn_f2.setStyleSheet("padding: 4px 7px; font-size: 11px;")
        btn_f2.setToolTip("將游標所在歌詞行設為目前預覽時間並跳至下一行 [F2]")
        btn_f2.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_f2.clicked.connect(self.stamp_cursor_line_time)
        shift_row.addWidget(btn_f2)
        l_lay.addLayout(shift_row)

        # 紅字未匹配動態檢核列（有紅字時自動顯示）
        self.unmatched_bar = QFrame()
        self.unmatched_bar.setObjectName("UnmatchedBar")
        ub_lay = QHBoxLayout(self.unmatched_bar)
        ub_lay.setContentsMargins(9, 5, 9, 5)
        ub_lay.setSpacing(5)
        self.lbl_unmatched_info = QLabel("⚠️ 紅字未匹配：0 句")
        self.lbl_unmatched_info.setStyleSheet("color: #FDA4AF; font-weight: 700; font-size: 11px;")
        ub_lay.addWidget(self.lbl_unmatched_info)
        ub_lay.addStretch()

        for text, variant, fn in [
            ("⬇ 下個紅字", "danger", self.jump_next_unmatched),
            ("🗑 刪此行", "danger", self.delete_cursor_lyric_line),
            ("✔ 標正常", "teal", self.clear_cursor_unmatched_mark),
            ("🗑 刪全紅", "danger", self.delete_all_unmatched_lines),
        ]:
            b = QPushButton(text)
            b.setProperty("variant", variant)
            b.setStyleSheet("padding: 3px 7px; font-size: 11px;")
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(fn)
            ub_lay.addWidget(b)
        self.unmatched_bar.hide()
        l_lay.addWidget(self.unmatched_bar)

        # 青綠字 AI 補詞審核列（有 AI 自動補入的候選句時自動顯示，邊聽歌邊一鍵保留或刪除）
        self.supplemented_bar = QFrame()
        self.supplemented_bar.setObjectName("SupplementedBar")
        sb_l_lay = QHBoxLayout(self.supplemented_bar)
        sb_l_lay.setContentsMargins(8, 4, 8, 4)
        sb_l_lay.setSpacing(4)
        self.lbl_supplemented_info = QLabel("✨ AI 補詞：0 句")
        self.lbl_supplemented_info.setStyleSheet("color: #5EEAD4; font-weight: 700; font-size: 11px;")
        sb_l_lay.addWidget(self.lbl_supplemented_info)
        sb_l_lay.addStretch()

        for text, variant, tip, fn in [
            ("⬇ 下個", "indigo", "跳轉至下一句 AI 補詞並即時播放試聽", self.jump_next_supplemented),
            ("✔ 保留", "teal", "確認保留目前游標所在的 AI 補詞（解除青綠標記）", self.accept_cursor_supplemented_line),
            ("🗑 刪除", "danger", "刪除目前游標所在的 AI 補詞", self.delete_cursor_supplemented_line),
            ("✔ 全留", "teal", "一次確認保留全部 AI 補詞", self.accept_all_supplemented_lines),
            ("🗑 全刪", "danger", "一次刪除全部尚未確認的 AI 補詞", self.delete_all_supplemented_lines),
        ]:
            b = QPushButton(text)
            b.setProperty("variant", variant)
            b.setStyleSheet("padding: 3px 6px; font-size: 10.5px;")
            b.setToolTip(tip)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(fn)
            sb_l_lay.addWidget(b)
        self.supplemented_bar.hide()
        l_lay.addWidget(self.supplemented_bar)

        # 專業附行號歌詞編輯器
        self.txt_lyrics = LyricsCodeEditor()
        self.txt_lyrics.setPlaceholderText("貼上 Suno 純歌詞（每行一句）後點上方「✨ AI 強制對齊歌詞」...\n也支援直接貼入 SRT / LRC 格式，或雙語格式：中文歌詞 || English Subtitle")
        self.txt_lyrics.textChanged.connect(lambda: self._debounce_timer.start())
        self.txt_lyrics.lineDoubleClicked.connect(self._on_lyrics_line_double_clicked)
        l_lay.addWidget(self.txt_lyrics, 1)

        lay.addWidget(c_lrc, 1)
        return w

    # ---------- Tab 2: 視覺與特效 ----------
    def _build_tab_visual(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(9)

        # 1. 一鍵風格預設集（2 欄排版確保每個按鈕充裕寬度、絕不超出邊框）
        c_tpl, tpl_lay = make_card("✨ 一鍵視覺風格主題（去模板感）", "可勾選保留目前比例／聲浪／排版，換主題不洗掉已調設定")
        self.sw_preset_keep_layout = ToggleSwitch("🔒 保留比例、聲浪與排版位置（僅套用配色與特效）", accent="#22D3EE")
        self.sw_preset_keep_layout.setChecked(True)
        self.sw_preset_keep_layout.setToolTip(
            "開啟時：點下方主題只會套用配色、字幕動畫、底框與背景氛圍，絕不覆蓋你已調好的畫面比例、聲浪樣式、元件開關與畫布位置。\n"
            "關閉時：完整覆蓋成該主題的預設比例與排版。"
        )
        tpl_lay.addWidget(self.sw_preset_keep_layout)
        tpl_grid = QGridLayout()
        tpl_grid.setSpacing(6)
        for idx_p, pname in enumerate(BUILT_IN_PRESETS.keys()):
            b = QPushButton(pname)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.setStyleSheet("padding: 6px 8px; font-size: 11px;")
            b.clicked.connect(lambda _=False, n=pname: self.apply_builtin_preset(n))
            tpl_grid.addWidget(b, idx_p // 2, idx_p % 2)
        tpl_lay.addLayout(tpl_grid)
        lay.addWidget(c_tpl)

        # 2. 畫布、主題色彩與聲浪
        c_th, th_lay = make_card("🎨 畫布比例、雙色主題與聲浪樣式")
        g1 = QGridLayout()
        g1.setHorizontalSpacing(10)
        g1.setVerticalSpacing(6)

        l1 = QLabel("畫面比例")
        l1.setObjectName("FieldLabel")
        self.cb_aspect = QComboBox()
        self.cb_aspect.addItems(list(ASPECT_PRESETS.keys()))
        self.cb_aspect.currentTextChanged.connect(self._on_aspect_changed)
        g1.addWidget(l1, 0, 0)
        g1.addWidget(self.cb_aspect, 1, 0)

        col_hdr = QHBoxLayout()
        col_hdr.setSpacing(6)
        l2 = QLabel("主題雙色漸層")
        l2.setObjectName("FieldLabel")
        self.color_swatch = ColorSwatchWidget()
        btn_auto_col = QPushButton("🎨 自動取色")
        btn_auto_col.setProperty("variant", "chip")
        btn_auto_col.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_auto_col.setToolTip("從目前主背景圖自動擷取主色調，推薦最搭的雙色漸層主題")
        btn_auto_col.clicked.connect(lambda: self.auto_match_theme_from_background(quiet=False))
        col_hdr.addWidget(l2)
        col_hdr.addStretch()
        col_hdr.addWidget(btn_auto_col)
        col_hdr.addWidget(self.color_swatch)
        self.cb_color = QComboBox()
        self.cb_color.addItems(list(COLOR_THEMES.keys()))
        self.cb_color.currentTextChanged.connect(self._on_color_changed)
        g1.addLayout(col_hdr, 0, 1)
        g1.addWidget(self.cb_color, 1, 1)

        l3 = QLabel("音訊聲浪視覺樣式")
        l3.setObjectName("FieldLabel")
        self.cb_wave_style = QComboBox()
        self.cb_wave_style.addItems(WAVE_STYLES)
        self.cb_wave_style.currentTextChanged.connect(lambda: self.update_live_preview())
        g1.addWidget(l3, 2, 0)
        g1.addWidget(self.cb_wave_style, 3, 0)

        l4 = QLabel("黑膠 CD 唱片尺寸")
        l4.setObjectName("FieldLabel")
        self.cb_cd_size = QComboBox()
        self.cb_cd_size.addItems(list(CD_SIZE_MAP.keys()))
        self.cb_cd_size.setCurrentText("標準 (200px)")
        self.cb_cd_size.currentTextChanged.connect(self._on_cd_visual_changed)
        g1.addWidget(l4, 2, 1)
        g1.addWidget(self.cb_cd_size, 3, 1)

        th_lay.addLayout(g1)
        lay.addWidget(c_th)

        # 3. 字幕動畫與字體美術
        c_sub, sub_lay = make_card("📝 字幕動畫、底框與字體")
        g2 = QGridLayout()
        g2.setHorizontalSpacing(10)
        g2.setVerticalSpacing(6)

        ls1 = QLabel("字幕動畫模式")
        ls1.setObjectName("FieldLabel")
        self.cb_sub_effect = QComboBox()
        self.cb_sub_effect.addItems(SUBTITLE_EFFECTS)
        self.cb_sub_effect.currentTextChanged.connect(lambda: self.update_live_preview())
        g2.addWidget(ls1, 0, 0)
        g2.addWidget(self.cb_sub_effect, 1, 0)

        ls2 = QLabel("字幕底框風格")
        ls2.setObjectName("FieldLabel")
        self.cb_sub_backdrop = QComboBox()
        self.cb_sub_backdrop.addItems(SUBTITLE_BACKDROPS)
        self.cb_sub_backdrop.currentTextChanged.connect(lambda: self.update_live_preview())
        g2.addWidget(ls2, 0, 1)
        g2.addWidget(self.cb_sub_backdrop, 1, 1)

        ls3 = QLabel("主字幕字級大小")
        ls3.setObjectName("FieldLabel")
        self.cb_font_size = QComboBox()
        self.cb_font_size.addItems(["34 (小)", "42 (適中)", "50 (標準)", "56 (大)", "68 (特大)"])
        self.cb_font_size.setCurrentText("50 (標準)")
        self.cb_font_size.currentTextChanged.connect(lambda: self.update_live_preview())
        g2.addWidget(ls3, 2, 0)
        g2.addWidget(self.cb_font_size, 3, 0)

        self.sw_glow = ToggleSwitch("✨ 字幕高斯柔光發光", accent="#7C6BF5")
        self.sw_glow.setChecked(True)
        self.sw_glow.toggled.connect(lambda: self.update_live_preview())
        g2.addWidget(self.sw_glow, 3, 1, Qt.AlignmentFlag.AlignVCenter)

        self.sw_kinetic_chorus = ToggleSwitch("🔥 副歌高潮動態強化（字級放大＋重拍微震）", accent="#F59E0B")
        self.sw_kinetic_chorus.setChecked(True)
        self.sw_kinetic_chorus.setToolTip("進入偵測到的副歌高能量段（或在歌詞句首手動加 [!]）時，自動觸發字體放大彈出、強化霓虹光暈與重拍微震")
        self.sw_kinetic_chorus.toggled.connect(lambda: self.update_live_preview())
        g2.addWidget(self.sw_kinetic_chorus, 4, 0, 1, 2)
        sub_lay.addLayout(g2)

        lf = QLabel("自訂字體檔 (.ttf / .otf / .ttc，留空預設微軟正黑體)")
        lf.setObjectName("FieldLabel")
        sub_lay.addWidget(lf)
        r_f, self.ent_font = self._make_file_row(
            "拖入或選擇字體檔",
            "字體檔 (*.ttf *.otf *.ttc)",
            self._on_font_selected,
            clear_cb=self._clear_custom_font,
        )
        sub_lay.addLayout(r_f)
        lay.addWidget(c_sub)

        # 4. 電影感背景氛圍與靜態圖動態循環
        c_atmo, a_lay = make_card("🎬 背景電影氛圍 & 靜態圖動態循環", "讓圖片像 MV 般呼吸律動，不死板")

        mot_row = QHBoxLayout()
        mot_row.setSpacing(8)
        lm = QLabel("靜態背景動態效果")
        lm.setObjectName("FieldLabel")
        self.cb_bg_motion = QComboBox()
        self.cb_bg_motion.addItems(BG_MOTION_STYLES)
        self.cb_bg_motion.setCurrentText("呼吸微縮放 (推薦)")
        self.cb_bg_motion.setToolTip("套用於靜態 JPG/PNG/WebP 背景（含主片與 9:16 短片），播放預覽即時可見！")
        self.cb_bg_motion.currentTextChanged.connect(lambda: [setattr(self, "cached_bg_treated_key", None), self.update_live_preview()])
        mot_row.addWidget(lm)
        mot_row.addWidget(self.cb_bg_motion, 1)
        a_lay.addLayout(mot_row)

        fx2_grid = QGridLayout()
        fx2_grid.setSpacing(8)
        lp_fx = QLabel("節拍反應粒子")
        lp_fx.setObjectName("FieldLabel")
        self.cb_particle_style = QComboBox()
        self.cb_particle_style.addItems(PARTICLE_STYLES)
        self.cb_particle_style.setCurrentText("無粒子")
        self.cb_particle_style.setToolTip("於背景上疊加隨重拍加速與發光的飄雪、火星、櫻花花瓣或電影光斑（支援 6 核平行無縫渲染）")
        self.cb_particle_style.currentTextChanged.connect(lambda: self.update_live_preview())

        lt_fx = QLabel("分鏡卡點轉場")
        lt_fx.setObjectName("FieldLabel")
        self.cb_storyboard_transition = QComboBox()
        self.cb_storyboard_transition.addItems(STORYBOARD_TRANSITIONS)
        self.cb_storyboard_transition.setCurrentText("柔和淡入淡出")
        self.cb_storyboard_transition.setToolTip("多張分鏡圖片／影片切換時的卡點轉場效果（淡入淡出／閃白／縮放／橫移推鏡）")
        self.cb_storyboard_transition.currentTextChanged.connect(lambda: self.update_live_preview())

        fx2_grid.addWidget(lp_fx, 0, 0)
        fx2_grid.addWidget(self.cb_particle_style, 1, 0)
        fx2_grid.addWidget(lt_fx, 0, 1)
        fx2_grid.addWidget(self.cb_storyboard_transition, 1, 1)
        a_lay.addLayout(fx2_grid)

        sl_grid = QGridLayout()
        sl_grid.setHorizontalSpacing(14)

        dim_hdr = QHBoxLayout()
        ld = QLabel("背景壓暗強度")
        ld.setObjectName("FieldLabel")
        self.lbl_dim_val = QLabel("20%")
        self.lbl_dim_val.setStyleSheet("color: #22D3EE; font-family: Consolas; font-weight: 700;")
        dim_hdr.addWidget(ld)
        dim_hdr.addStretch()
        dim_hdr.addWidget(self.lbl_dim_val)
        self.sl_dim = QSlider(Qt.Orientation.Horizontal)
        self.sl_dim.setRange(0, 70)
        self.sl_dim.setValue(20)
        self.sl_dim.valueChanged.connect(self._on_atmo_changed)
        sl_grid.addLayout(dim_hdr, 0, 0)
        sl_grid.addWidget(self.sl_dim, 1, 0)

        blur_hdr = QHBoxLayout()
        lb = QLabel("背景景深模糊")
        lb.setObjectName("FieldLabel")
        self.lbl_blur_val = QLabel("0 px")
        self.lbl_blur_val.setStyleSheet("color: #22D3EE; font-family: Consolas; font-weight: 700;")
        blur_hdr.addWidget(lb)
        blur_hdr.addStretch()
        blur_hdr.addWidget(self.lbl_blur_val)
        self.sl_blur = QSlider(Qt.Orientation.Horizontal)
        self.sl_blur.setRange(0, 12)
        self.sl_blur.setValue(0)
        self.sl_blur.valueChanged.connect(self._on_atmo_changed)
        sl_grid.addLayout(blur_hdr, 0, 1)
        sl_grid.addWidget(self.sl_blur, 1, 1)
        a_lay.addLayout(sl_grid)

        tog_a = QHBoxLayout()
        tog_a.setSpacing(16)
        self.sw_scrim = ToggleSwitch("底部漸層護眼暗幕", accent="#06B6D4")
        self.sw_scrim.setChecked(True)
        self.sw_scrim.toggled.connect(self._on_atmo_changed)
        self.sw_vignette = ToggleSwitch("電影感四周暗角", accent="#7C6BF5")
        self.sw_vignette.setChecked(True)
        self.sw_vignette.toggled.connect(self._on_atmo_changed)
        tog_a.addWidget(self.sw_scrim)
        tog_a.addWidget(self.sw_vignette)
        tog_a.addStretch()
        a_lay.addLayout(tog_a)

        tog_b = QHBoxLayout()
        tog_b.setSpacing(10)
        self.sw_letterbox = ToggleSwitch("🎬 2.35:1 寬銀幕", accent="#38BDF8")
        self.sw_letterbox.setChecked(False)
        self.sw_letterbox.setToolTip("在 16:9 橫式畫面加入 2.35:1 電影上下黑邊，搭配隱藏 CD 立即呈現電影級 MV 質感")
        self.sw_letterbox.toggled.connect(lambda: self.update_live_preview())
        self.sw_intro_card = ToggleSwitch("✨ 開場 4s 標題卡", accent="#10B981")
        self.sw_intro_card.setChecked(True)
        self.sw_intro_card.setToolTip("影片前 4 秒自動優雅淡入歌名與分隔線標題卡，提升原創作品完整度")
        self.sw_intro_card.toggled.connect(lambda: self.update_live_preview())
        tog_b.addWidget(self.sw_letterbox)
        tog_b.addWidget(self.sw_intro_card)
        tog_b.addStretch()
        a_lay.addLayout(tog_b)
        lay.addWidget(c_atmo)

        # 5. 片尾收束特效（CRT 電視關機 / 中心漩渦坍縮）
        c_end, end_lay = make_card("📺 片尾收束特效（主片 & 短片共用）", "CRT 關機 (0.45s) / 漩渦坍縮 (0.60s)＋音效同步")

        end_row = QHBoxLayout()
        end_row.setSpacing(8)
        le_fx = QLabel("收束特效模式")
        le_fx.setObjectName("FieldLabel")
        self.cb_ending_effect = QComboBox()
        self.cb_ending_effect.addItems(ENDING_EFFECTS)
        self.cb_ending_effect.setToolTip("於影片最後 0.45s (CRT) 或 0.60s (漩渦) 收束至純黑，並自動讓主音樂最後 0.5s 平滑淡出避讓")
        self.cb_ending_effect.currentTextChanged.connect(lambda txt: self._on_ending_effect_changed(txt, source="main"))
        end_row.addWidget(le_fx)
        end_row.addWidget(self.cb_ending_effect, 1)
        end_lay.addLayout(end_row)

        tog_e = QHBoxLayout()
        tog_e.setSpacing(10)
        self.sw_ending_sfx = ToggleSwitch("🔊 片尾音效", accent="#06B6D4")
        self.sw_ending_sfx.setChecked(True)
        self.sw_ending_sfx.setToolTip("於收束特效起始點精準混入音效；下方留空時自動套用內建 CRT 放電／漩渦吸音合成音效")
        self.sw_end_black_tail = ToggleSwitch("📺 16:9 留 2.5s 黑屏", accent="#7C6BF5")
        self.sw_end_black_tail.setChecked(False)
        self.sw_end_black_tail.setToolTip("僅套用於 16:9 橫式長片：收束黑屏後保留 2.5 秒純黑供 YouTube 掛載片尾資訊卡（9:16 短片自動略過）")
        tog_e.addWidget(self.sw_ending_sfx)
        tog_e.addWidget(self.sw_end_black_tail)
        tog_e.addStretch()
        end_lay.addLayout(tog_e)

        le_sfx = QLabel("自訂片尾音效檔（留空自動使用內建合成音效）")
        le_sfx.setObjectName("FieldLabel")
        end_lay.addWidget(le_sfx)
        r_sfx, self.ent_ending_sfx = self._make_file_row(
            "拖入或選擇自訂片尾音效（留空用內建）",
            "音訊檔 (*.wav *.mp3 *.m4a *.ogg *.flac)",
            self._on_ending_sfx_selected,
            clear_cb=self._clear_ending_sfx,
        )
        end_lay.addLayout(r_sfx)
        lay.addWidget(c_end)

        # 6. 頻道 Logo / 浮水印層（16:9 與 9:16 各自獨立可拖曳）
        c_wm, wm_lay = make_card("🏷️ 頻道 Logo / 浮水印", "支援透明 PNG / WebP，預覽畫面可直接拖曳位置")

        wm_top = QHBoxLayout()
        wm_top.setSpacing(10)
        self.sw_watermark = ToggleSwitch("啟用頻道浮水印", accent="#38BDF8")
        self.sw_watermark.setChecked(False)
        self.sw_watermark.toggled.connect(lambda: self.update_live_preview())
        wm_top.addWidget(self.sw_watermark)
        wm_top.addStretch()
        btn_wm_reset = QPushButton("↺ 重置位置")
        btn_wm_reset.setProperty("variant", "ghost")
        btn_wm_reset.setFixedHeight(24)
        btn_wm_reset.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_wm_reset.clicked.connect(self._reset_watermark_offset)
        wm_top.addWidget(btn_wm_reset)
        wm_lay.addLayout(wm_top)

        r_wm, self.ent_watermark = self._make_file_row(
            "拖入或選擇頻道 Logo（推薦透明背景 PNG）",
            "圖片檔 (*.png *.webp *.jpg *.jpeg)",
            self._on_watermark_selected,
            clear_cb=self._clear_watermark,
        )
        wm_lay.addLayout(r_wm)

        wm_sl_grid = QGridLayout()
        wm_sl_grid.setSpacing(6)
        l_ws = QLabel("尺寸比例")
        l_ws.setObjectName("FieldLabel")
        self.sl_wm_size = QSlider(Qt.Orientation.Horizontal)
        self.sl_wm_size.setRange(6, 28)
        self.sl_wm_size.setValue(12)
        self.sl_wm_size.valueChanged.connect(self._on_watermark_param_changed)
        self.lbl_wm_size_val = QLabel("12%")
        self.lbl_wm_size_val.setFixedWidth(40)
        self.lbl_wm_size_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_wm_size_val.setStyleSheet("color: #38BDF8; font-weight: 700; font-size: 11px;")

        l_wo = QLabel("透明度")
        l_wo.setObjectName("FieldLabel")
        self.sl_wm_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sl_wm_opacity.setRange(15, 100)
        self.sl_wm_opacity.setValue(75)
        self.sl_wm_opacity.valueChanged.connect(self._on_watermark_param_changed)
        self.lbl_wm_opacity_val = QLabel("75%")
        self.lbl_wm_opacity_val.setFixedWidth(40)
        self.lbl_wm_opacity_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_wm_opacity_val.setStyleSheet("color: #A78BFA; font-weight: 700; font-size: 11px;")

        wm_sl_grid.addWidget(l_ws, 0, 0)
        wm_sl_grid.addWidget(self.sl_wm_size, 0, 1)
        wm_sl_grid.addWidget(self.lbl_wm_size_val, 0, 2)
        wm_sl_grid.addWidget(l_wo, 1, 0)
        wm_sl_grid.addWidget(self.sl_wm_opacity, 1, 1)
        wm_sl_grid.addWidget(self.lbl_wm_opacity_val, 1, 2)
        wm_lay.addLayout(wm_sl_grid)
        lay.addWidget(c_wm)

        lay.addStretch()
        scroll.setWidget(inner)
        return scroll

    # ---------- Tab 3: 排版與微調 ----------
    def _build_tab_layout(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(9)

        c_mod, mod_lay = make_card("🧩 主片視覺模組開關", "自由組合黑膠唱片、聲浪與時間進度條")
        m_row = QHBoxLayout()
        m_row.setSpacing(10)
        self.sw_cd = ToggleSwitch("💿 黑膠 CD", accent="#7C6BF5")
        self.sw_cd.setChecked(True)
        self.sw_cd.toggled.connect(lambda: self.update_live_preview())
        self.sw_wave = ToggleSwitch("🌊 動態聲浪", accent="#06B6D4")
        self.sw_wave.setChecked(True)
        self.sw_wave.toggled.connect(lambda: self.update_live_preview())
        self.sw_pb = ToggleSwitch("⏱️ 進度條", accent="#10B981")
        self.sw_pb.setChecked(True)
        self.sw_pb.toggled.connect(lambda: self.update_live_preview())
        m_row.addWidget(self.sw_cd)
        m_row.addWidget(self.sw_wave)
        m_row.addWidget(self.sw_pb)
        m_row.addStretch()
        mod_lay.addLayout(m_row)
        lay.addWidget(c_mod)

        c_pos, pos_lay = make_card("📐 元件精準座標微調", "也可直接在右側預覽畫面滑鼠拖曳")
        pg = QGridLayout()
        pg.setHorizontalSpacing(8)
        pg.setVerticalSpacing(6)
        offset_vals = ["-300px", "-200px", "-100px", "0 (預設)", "+100px", "+200px", "+300px"]

        def _make_offset_cb(row, col, label, handler):
            lb = QLabel(label)
            lb.setObjectName("FieldLabel")
            cb = QComboBox()
            cb.setEditable(True)
            cb.addItems(offset_vals)
            cb.setCurrentText("0 (預設)")
            cb.currentTextChanged.connect(handler)
            pg.addWidget(lb, row * 2, col)
            pg.addWidget(cb, row * 2 + 1, col)
            return cb

        self.cb_cd_x = _make_offset_cb(0, 0, "CD X 偏移", self._on_offset_ui_changed)
        self.cb_cd_y = _make_offset_cb(0, 1, "CD Y 偏移", self._on_offset_ui_changed)
        self.cb_sub_x = _make_offset_cb(1, 0, "字幕 X 偏移", self._on_offset_ui_changed)
        self.cb_sub_y = _make_offset_cb(1, 1, "字幕 Y 偏移", self._on_offset_ui_changed)
        self.cb_pb_x = _make_offset_cb(2, 0, "進度條 X 偏移", self._on_offset_ui_changed)
        self.cb_pb_y = _make_offset_cb(2, 1, "進度條 Y 偏移", self._on_offset_ui_changed)
        self.cb_wave_y = _make_offset_cb(3, 0, "聲浪 Y 偏移", self._on_offset_ui_changed)
        pos_lay.addLayout(pg)

        t_row = QHBoxLayout()
        t_row.setSpacing(6)
        self.sw_snap = ToggleSwitch("🧲 拖曳吸附中線", accent="#22D3EE")
        self.sw_snap.setToolTip("拖曳元件靠近畫布中線 (±14px) 時自動吸附對齊")
        self.sw_snap.setChecked(True)
        t_row.addWidget(self.sw_snap)
        t_row.addStretch()
        btn_rst = QPushButton("↺ 重置主片位置")
        btn_rst.setProperty("variant", "danger")
        btn_rst.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_rst.clicked.connect(self.reset_all_positions)
        t_row.addWidget(btn_rst)
        pos_lay.addLayout(t_row)
        lay.addWidget(c_pos)

        c_key, key_lay = make_card("⌨️ 工作室效率快捷鍵")
        guides = [
            ("Space", "播放 / 暫停全曲即時對軸預覽（非輸入狀態）"),
            ("← / →", "時間軸快退 / 快進 2 秒"),
            ("F2", "將游標所在歌詞行設為目前時間並自動跳下一行"),
            ("雙擊歌詞 / 點擊色塊", "提前 0.3 秒進點並立刻播音確認對軸"),
            ("時間軸綠框拉桿", "直接拖曳 9:16 短片切片起終點"),
        ]
        for k, d in guides:
            r = QHBoxLayout()
            kb = QLabel(k)
            kb.setFixedWidth(122)
            kb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            kb.setStyleSheet("background-color: #1B2236; color: #93C5FD; border: 1px solid #2C3754; border-radius: 5px; padding: 3px 6px; font-family: Consolas; font-size: 11px; font-weight: 700;")
            kd = QLabel(d)
            kd.setStyleSheet("color: #CBD5E1; font-size: 11px;")
            r.addWidget(kb)
            r.addWidget(kd, 1)
            key_lay.addLayout(r)
        lay.addWidget(c_key)

        lay.addStretch()
        scroll.setWidget(inner)
        return scroll

    # ---------- Tab 4: 9:16 短片雙重輸出 ----------
    def _build_tab_shorts(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(9)

        c_src, s_lay = make_card("📱 雙重輸出 & 直版視覺素材", "一次導出整首 MV + 9:16 短影音切片")
        self.sw_dual_short = ToggleSwitch("啟用雙重輸出（合成時同步產出 9:16 短片）", accent="#10B981")
        self.sw_dual_short.setToolTip("開啟後，按「合成高畫質 MV」或「極速純字幕直壓」時，將自動同步產出 9:16 短片")
        self.sw_dual_short.toggled.connect(lambda: self._refresh_dual_short_ui())
        s_lay.addWidget(self.sw_dual_short)

        ls = QLabel("專屬直版圖片 / 影片（留空自動智慧裁切主背景）")
        ls.setObjectName("FieldLabel")
        s_lay.addWidget(ls)
        r_sv, self.ent_short_visual = self._make_file_row(
            "拖入或選擇直版 .mp4 / .jpg / .png",
            "影片或圖片 (*.mp4 *.mov *.avi *.mkv *.jpg *.png *.jpeg *.webp)",
            self._on_short_visual_selected,
            clear_cb=self._clear_short_visual,
        )
        s_lay.addLayout(r_sv)
        lay.addWidget(c_src)

        c_rng, r_lay = make_card("⏱️ 短影音切片區間 (START ~ END)", "也可直接拖曳底部時間軸綠框左右拉桿")
        st_row = QHBoxLayout()
        st_row.setSpacing(6)
        l_st = QLabel("切片起點")
        l_st.setObjectName("FieldLabel")
        l_st.setFixedWidth(56)
        self.ent_short_start = QLineEdit("00:30.0")
        self.ent_short_start.setStyleSheet("color: #38BDF8; font-family: Consolas; font-weight: 700;")
        self.ent_short_start.textChanged.connect(lambda: self._refresh_dual_short_ui())
        btn_set_s = QPushButton("📍 設為目前時間")
        btn_set_s.setProperty("variant", "indigo")
        btn_set_s.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_set_s.clicked.connect(lambda: self._set_short_boundary("start"))
        st_row.addWidget(l_st)
        st_row.addWidget(self.ent_short_start, 1)
        st_row.addWidget(btn_set_s)
        r_lay.addLayout(st_row)

        ed_row = QHBoxLayout()
        ed_row.setSpacing(6)
        l_ed = QLabel("切片終點")
        l_ed.setObjectName("FieldLabel")
        l_ed.setFixedWidth(56)
        self.ent_short_end = QLineEdit("01:00.0")
        self.ent_short_end.setStyleSheet("color: #F472B6; font-family: Consolas; font-weight: 700;")
        self.ent_short_end.textChanged.connect(lambda: self._refresh_dual_short_ui())
        btn_set_e = QPushButton("📍 設為目前時間")
        btn_set_e.setProperty("variant", "danger")
        btn_set_e.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_set_e.clicked.connect(lambda: self._set_short_boundary("end"))
        ed_row.addWidget(l_ed)
        ed_row.addWidget(self.ent_short_end, 1)
        ed_row.addWidget(btn_set_e)
        r_lay.addLayout(ed_row)

        dur_row = QHBoxLayout()
        dur_row.setSpacing(4)
        btn_auto_chorus = QPushButton("✨ 自動抓副歌")
        btn_auto_chorus.setProperty("variant", "cyan")
        btn_auto_chorus.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_auto_chorus.setToolTip("自動抓第一段副歌前 1 秒開始、長度 30～45 秒，並對齊到重拍")
        btn_auto_chorus.clicked.connect(lambda: self.auto_select_short_chorus_range(quiet=False))
        dur_row.addWidget(btn_auto_chorus)

        for sec in (15, 30, 45, 60):
            b = QPushButton(f"+{sec}s")
            b.setProperty("variant", "chip")
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(lambda _=False, s=sec: self._set_short_duration_from_start(s))
            dur_row.addWidget(b)
        dur_row.addStretch()
        r_lay.addLayout(dur_row)

        self.lbl_short_summary = QLabel("切片長度：30.0 秒")
        self.lbl_short_summary.setStyleSheet("color: #34D399; font-weight: 700; font-size: 11px;")
        r_lay.addWidget(self.lbl_short_summary)
        lay.addWidget(c_rng)

        c_st, st_lay = make_card("🎨 9:16 直式專屬排版與安全區", "已內建 Reels / Shorts / TikTok 避開按鈕區排版")
        t1 = QHBoxLayout()
        t1.setSpacing(14)
        self.sw_short_cd = ToggleSwitch("💿 黑膠 CD", accent="#7C6BF5")
        self.sw_short_cd.setChecked(True)
        self.sw_short_cd.toggled.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        self.sw_short_wave = ToggleSwitch("🌊 動態聲浪", accent="#06B6D4")
        self.sw_short_wave.setChecked(True)
        self.sw_short_wave.toggled.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        self.sw_short_pb = ToggleSwitch("⏱️ 進度條", accent="#10B981")
        self.sw_short_pb.setChecked(True)
        self.sw_short_pb.toggled.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        t1.addWidget(self.sw_short_cd)
        t1.addWidget(self.sw_short_wave)
        t1.addWidget(self.sw_short_pb)
        t1.addStretch()
        st_lay.addLayout(t1)

        t2 = QHBoxLayout()
        t2.setSpacing(8)
        self.sw_short_fade = ToggleSwitch("🌅 頭尾 0.8s 淡入淡出", accent="#10B981")
        self.sw_short_fade.setToolTip("在 9:16 短片開頭與結尾套用 0.8 秒音畫淡入淡出")
        self.sw_short_fade.setChecked(True)
        self.sw_short_loop = ToggleSwitch("🔁 區間循環試聽", accent="#22D3EE")
        self.sw_short_loop.setToolTip("於 9:16 預覽模式下自動循環播放切片區間")
        self.sw_short_loop.setChecked(True)
        t2.addWidget(self.sw_short_fade)
        t2.addWidget(self.sw_short_loop)
        t2.addStretch()
        st_lay.addLayout(t2)

        # 右側按讚＋左下訂閱動態引導設定（對應 YT Shorts 手機版按鈕位置，支援畫布各自拖曳微調）
        cta_row_sw = QHBoxLayout()
        cta_row_sw.setSpacing(8)
        self.sw_short_cta = ToggleSwitch("👍 YT 手機版按讚＋訂閱引導", accent="#F43F5E")
        self.sw_short_cta.setToolTip("對應 YouTube Shorts 手機版按鈕位置：右側「👍 按讚 »」指原生讚鈕、左下「🔔 訂閱頻道 ⌄」指左下訂閱鈕，兩者皆可獨立拖曳")
        self.sw_short_cta.setChecked(True)
        self.sw_short_cta.toggled.connect(lambda: self.update_live_preview() if (self.preview_mode == "short" or normalize_aspect_key(self.cb_aspect.currentText()) == "9:16") else None)
        self.sw_short_yt_guide = ToggleSwitch("📐 預覽按鈕參考框", accent="#38BDF8")
        self.sw_short_yt_guide.setToolTip("於 9:16 預覽畫布顯示半透明 YouTube Shorts 手機介面按鈕位置（僅預覽參考，絕不輸出到影片）")
        self.sw_short_yt_guide.setChecked(True)
        self.sw_short_yt_guide.toggled.connect(lambda checked: self.canvas.set_yt_shorts_guide(checked) if hasattr(self, "canvas") else None)
        cta_row_sw.addWidget(self.sw_short_cta)
        cta_row_sw.addWidget(self.sw_short_yt_guide)
        cta_row_sw.addStretch()
        st_lay.addLayout(cta_row_sw)

        cta_grid = QGridLayout()
        cta_grid.setHorizontalSpacing(10)
        l_cs = QLabel("引導視覺風格")
        l_cs.setObjectName("FieldLabel")
        self.cb_short_cta_style = QComboBox()
        self.cb_short_cta_style.addItems(SHORT_CTA_STYLES)
        self.cb_short_cta_style.setCurrentText("🔴 YouTube 經典紅白")
        self.cb_short_cta_style.currentTextChanged.connect(lambda: self.update_live_preview() if (self.preview_mode == "short" or normalize_aspect_key(self.cb_aspect.currentText()) == "9:16") else None)
        cta_grid.addWidget(l_cs, 0, 0)
        cta_grid.addWidget(self.cb_short_cta_style, 1, 0)

        l_ct = QLabel("引導出現時機")
        l_ct.setObjectName("FieldLabel")
        self.cb_short_cta_timing = QComboBox()
        self.cb_short_cta_timing.addItems(SHORT_CTA_TIMINGS)
        self.cb_short_cta_timing.setCurrentText("僅在結尾提示 (最後 4 秒)")
        self.cb_short_cta_timing.setToolTip("結尾 4 秒提示在暫停預覽時仍會顯示方便拖曳排版，按下播放或輸出影片時依實際時機平滑滑入")
        self.cb_short_cta_timing.currentTextChanged.connect(lambda: self.update_live_preview() if (self.preview_mode == "short" or normalize_aspect_key(self.cb_aspect.currentText()) == "9:16") else None)
        cta_grid.addWidget(l_ct, 0, 1)
        cta_grid.addWidget(self.cb_short_cta_timing, 1, 1)
        st_lay.addLayout(cta_grid)

        sg = QGridLayout()
        sg.setHorizontalSpacing(10)
        lsf = QLabel("直式字幕字級")
        lsf.setObjectName("FieldLabel")
        self.cb_short_fsize = QComboBox()
        self.cb_short_fsize.addItems(["42 (適中)", "50 (標準)", "56 (大)", "64 (特大)"])
        self.cb_short_fsize.setCurrentText("56 (大)")
        self.cb_short_fsize.currentTextChanged.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        sg.addWidget(lsf, 0, 0)
        sg.addWidget(self.cb_short_fsize, 1, 0)

        lsb = QLabel("直式字幕底框")
        lsb.setObjectName("FieldLabel")
        self.cb_short_backdrop = QComboBox()
        self.cb_short_backdrop.addItems(SUBTITLE_BACKDROPS)
        self.cb_short_backdrop.setCurrentText("微霧膠囊底框")
        self.cb_short_backdrop.currentTextChanged.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        sg.addWidget(lsb, 0, 1)
        sg.addWidget(self.cb_short_backdrop, 1, 1)
        st_lay.addLayout(sg)

        wave_s_row = QHBoxLayout()
        wave_s_row.setSpacing(8)
        l_sws = QLabel("直式聲浪樣式")
        l_sws.setObjectName("FieldLabel")
        self.cb_short_wave_style = QComboBox()
        self.cb_short_wave_style.addItems(["跟隨主片樣式"] + list(WAVE_STYLES))
        self.cb_short_wave_style.setCurrentText("跟隨主片樣式")
        self.cb_short_wave_style.setToolTip("可單獨為 9:16 短片指定專屬聲浪樣式（不受主片與切換主題影響），或維持「跟隨主片樣式」")
        self.cb_short_wave_style.currentTextChanged.connect(
            lambda: self.update_live_preview() if self.preview_mode == "short" else None
        )
        wave_s_row.addWidget(l_sws)
        wave_s_row.addWidget(self.cb_short_wave_style, 1)
        st_lay.addLayout(wave_s_row)

        end_s_row = QHBoxLayout()
        end_s_row.setSpacing(8)
        l_se = QLabel("9:16 片尾收束特效")
        l_se.setObjectName("FieldLabel")
        self.cb_short_ending_effect = QComboBox()
        self.cb_short_ending_effect.addItems(ENDING_EFFECTS)
        self.cb_short_ending_effect.setToolTip("與「視覺風格」頁片尾收束特效即時同步：支援 CRT 關機 (0.45s) 與 中心漩渦坍縮 (0.60s)＋內建收束音效")
        self.cb_short_ending_effect.currentTextChanged.connect(lambda txt: self._on_ending_effect_changed(txt, source="short"))
        end_s_row.addWidget(l_se)
        end_s_row.addWidget(self.cb_short_ending_effect, 1)
        st_lay.addLayout(end_s_row)

        # 9:16 專屬聲浪上下位置微調滑桿（也可直接在 9:16 預覽畫布上直接上下拖曳聲浪！）
        sw_hdr = QHBoxLayout()
        l_swy = QLabel("直式聲浪上下位置偏移（也可直接在右側預覽拖曳聲浪）")
        l_swy.setObjectName("FieldLabel")
        self.lbl_short_wave_y = QLabel("0 px")
        self.lbl_short_wave_y.setStyleSheet("color: #22D3EE; font-family: Consolas; font-weight: 700;")
        sw_hdr.addWidget(l_swy)
        sw_hdr.addStretch()
        sw_hdr.addWidget(self.lbl_short_wave_y)
        st_lay.addLayout(sw_hdr)

        self.sl_short_wave_y = QSlider(Qt.Orientation.Horizontal)
        self.sl_short_wave_y.setRange(-650, 550)
        self.sl_short_wave_y.setValue(0)
        self.sl_short_wave_y.valueChanged.connect(self._on_short_wave_slider_changed)
        st_lay.addWidget(self.sl_short_wave_y)

        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.btn_toggle_short_prev = QPushButton("👁️ 切換 9:16 預覽")
        self.btn_toggle_short_prev.setProperty("variant", "indigo")
        self.btn_toggle_short_prev.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_toggle_short_prev.setToolTip("切換至 9:16 直式預覽畫布，可直接拖曳各元件位置")
        self.btn_toggle_short_prev.clicked.connect(lambda: self.set_preview_mode("main" if self.preview_mode == "short" else "short"))
        act_row.addWidget(self.btn_toggle_short_prev, 1)

        btn_rst_s = QPushButton("↺ 重置直式座標")
        btn_rst_s.setProperty("variant", "danger")
        btn_rst_s.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_rst_s.clicked.connect(self.reset_short_positions)
        act_row.addWidget(btn_rst_s)
        st_lay.addLayout(act_row)

        self.btn_export_short_only = QPushButton("📱 單獨輸出 9:16 短片")
        self.btn_export_short_only.setProperty("variant", "teal")
        self.btn_export_short_only.setFixedHeight(32)
        self.btn_export_short_only.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_export_short_only.clicked.connect(self.start_short_only_thread)
        st_lay.addWidget(self.btn_export_short_only)
        lay.addWidget(c_st)

        lay.addStretch()
        scroll.setWidget(inner)
        return scroll

    # ==================== 右欄：沉浸式電影預覽舞台 & 精簡輸出條 ====================
    def _build_stage_pane(self) -> QFrame:
        pane = QFrame()
        pane.setObjectName("StagePane")
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(8)

        # 1. 舞台頂列：純粹監看控制（主片 / 9:16 預覽切換膠囊 + 畫布解析度 + 操作提示）
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        seg = QFrame()
        seg.setObjectName("ModeSegment")
        seg_lay = QHBoxLayout(seg)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)
        self.btn_mon_main = QPushButton("🖥️ 主片預覽")
        self.btn_mon_main.setProperty("segBtn", True)
        self.btn_mon_main.setProperty("active", "main")
        self.btn_mon_main.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_mon_main.clicked.connect(lambda: self.set_preview_mode("main"))
        self.btn_mon_short = QPushButton("📱 9:16 短片預覽")
        self.btn_mon_short.setProperty("segBtn", True)
        self.btn_mon_short.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_mon_short.clicked.connect(lambda: self.set_preview_mode("short"))
        seg_lay.addWidget(self.btn_mon_main)
        seg_lay.addWidget(self.btn_mon_short)
        top_bar.addWidget(seg)

        self.lbl_res_pill = QLabel("1920 × 1080")
        self.lbl_res_pill.setStyleSheet("background-color: #141926; border: 1px solid #232B3E; border-radius: 7px; color: #94A3B8; font-family: Consolas; font-size: 11px; padding: 3px 9px;")
        top_bar.addWidget(self.lbl_res_pill)

        top_bar.addStretch()

        lbl_stage_hint = QLabel("💡 可直接拖曳畫面元件排版")
        lbl_stage_hint.setObjectName("MutedHint")
        lbl_stage_hint.setToolTip("可直接在預覽畫面拖曳字幕、黑膠 CD、進度條、聲浪與 9:16 互動提示調整排版")
        top_bar.addWidget(lbl_stage_hint)

        lay.addLayout(top_bar)

        # 2. 超大沉浸式電影監看畫布
        self.canvas = CinemaPreviewCanvas()
        self.canvas.dragStarted.connect(self._on_canvas_drag_start)
        self.canvas.dragMoved.connect(self._on_canvas_drag_move)
        self.canvas.dragReleased.connect(self._on_canvas_drag_stop)
        self.canvas.hovered.connect(self._on_canvas_hover)
        self.canvas.leftCanvas.connect(self._on_canvas_leave)
        lay.addWidget(self.canvas, 1)

        # 3. 置中極簡播控列 (NLE Transport Bar)
        trans_card = QFrame()
        trans_card.setObjectName("StudioCard")
        tr_lay = QHBoxLayout(trans_card)
        tr_lay.setContentsMargins(8, 5, 8, 5)
        tr_lay.setSpacing(4)

        self.lbl_timecode = QLabel("00:00.0")
        self.lbl_timecode.setStyleSheet("color: #22D3EE; font-family: Consolas; font-size: 13px; font-weight: 800;")
        self.lbl_duration = QLabel("/ 00:00.0")
        self.lbl_duration.setStyleSheet("color: #64748B; font-family: Consolas; font-size: 11px;")
        tr_lay.addWidget(self.lbl_timecode)
        tr_lay.addWidget(self.lbl_duration)
        tr_lay.addStretch()

        b_prev = QPushButton("⏮ 上句")
        b_prev.setStyleSheet("padding: 4px 6px; font-size: 11px;")
        b_prev.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_prev.clicked.connect(lambda: self.jump_adjacent_lyric(-1))
        tr_lay.addWidget(b_prev)

        b_rew = QPushButton("-3s")
        b_rew.setProperty("variant", "chip")
        b_rew.setStyleSheet("padding: 3px 5px; font-size: 10.5px;")
        b_rew.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_rew.clicked.connect(lambda: self.seek_relative(-3.0))
        tr_lay.addWidget(b_rew)

        self.btn_play = QPushButton("▶")
        self.btn_play.setProperty("variant", "playBtn")
        self.btn_play.setFixedSize(34, 34)
        self.btn_play.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_play.setToolTip("播放 / 暫停即時音畫對軸預覽 [Space]")
        self.btn_play.clicked.connect(self.toggle_preview_playback)
        tr_lay.addWidget(self.btn_play)

        b_fwd = QPushButton("+3s")
        b_fwd.setProperty("variant", "chip")
        b_fwd.setStyleSheet("padding: 3px 5px; font-size: 10.5px;")
        b_fwd.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_fwd.clicked.connect(lambda: self.seek_relative(3.0))
        tr_lay.addWidget(b_fwd)

        b_next = QPushButton("⏭ 下句")
        b_next.setStyleSheet("padding: 4px 6px; font-size: 11px;")
        b_next.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_next.clicked.connect(lambda: self.jump_adjacent_lyric(1))
        tr_lay.addWidget(b_next)

        tr_lay.addStretch()

        b_ins = QPushButton("➕ 插入歌詞")
        b_ins.setProperty("variant", "cyan")
        b_ins.setStyleSheet("padding: 4px 6px; font-size: 11px;")
        b_ins.setToolTip("在目前預覽時間點插入新歌詞，或指定既有歌詞（含紅字）移到這個時間 [Ctrl+I]")
        b_ins.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_ins.clicked.connect(lambda: self.open_insert_lyric_dialog())
        tr_lay.addWidget(b_ins)

        b_stamp = QPushButton("📍 打點")
        b_stamp.setProperty("variant", "indigo")
        b_stamp.setStyleSheet("padding: 4px 6px; font-size: 11px;")
        b_stamp.setToolTip("將左側歌詞框游標所在行，直接設為目前預覽時間並跳下一行 [F2]")
        b_stamp.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_stamp.clicked.connect(self.stamp_cursor_line_time)
        tr_lay.addWidget(b_stamp)

        lay.addWidget(trans_card)

        # 4. 整合式輸出與渲染控制台（輸出位置 + 畫質參數 + 雙核心合成按鈕 + 進度條全部集中在此！）
        exp_card = QFrame()
        exp_card.setObjectName("StudioCardAlt")
        ec_lay = QVBoxLayout(exp_card)
        ec_lay.setContentsMargins(12, 9, 12, 9)
        ec_lay.setSpacing(7)

        # Row 1: 輸出資料夾 + FPS + 畫質 + GPU
        cfg_row = QHBoxLayout()
        cfg_row.setSpacing(7)

        lbl_out = QLabel("輸出資料夾")
        lbl_out.setObjectName("FieldLabel")
        cfg_row.addWidget(lbl_out)

        desktop_dir = get_default_desktop_dir()
        self.ent_output_dir = QLineEdit(desktop_dir)
        self.ent_output_dir.setReadOnly(True)
        self.ent_output_dir.setFixedHeight(27)
        cfg_row.addWidget(self.ent_output_dir, 1)

        btn_od = QPushButton("變更")
        btn_od.setFixedHeight(27)
        btn_od.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_od.clicked.connect(self.browse_output_dir)
        cfg_row.addWidget(btn_od)

        btn_open_od = QPushButton("📂")
        btn_open_od.setFixedSize(30, 27)
        btn_open_od.setStyleSheet("padding: 0px;")
        btn_open_od.setToolTip("開啟輸出資料夾")
        btn_open_od.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_open_od.clicked.connect(self.open_output_dir)
        cfg_row.addWidget(btn_open_od)

        sep_e = QFrame()
        sep_e.setFixedSize(1, 18)
        sep_e.setStyleSheet("background-color: #28324B;")
        cfg_row.addWidget(sep_e)

        self.cb_fps = QComboBox()
        self.cb_fps.addItems(["24fps (輕量)", "30fps (推薦)", "60fps (超順)"])
        self.cb_fps.setCurrentText("30fps (推薦)")
        self.cb_fps.setFixedWidth(132)
        cfg_row.addWidget(self.cb_fps)

        self.cb_quality = QComboBox()
        self.cb_quality.addItems(["高畫質 (小檔清晰)", "極速渲染"])
        self.cb_quality.setFixedWidth(158)
        cfg_row.addWidget(self.cb_quality)

        self.sw_gpu = ToggleSwitch("⚡ GPU", accent="#10B981")
        self.sw_gpu.setChecked(True)
        self.sw_gpu.setToolTip("啟用 NVIDIA NVENC 硬體加速編碼（若無獨顯自動無縫退回 CPU）")
        cfg_row.addWidget(self.sw_gpu)

        ec_lay.addLayout(cfg_row)

        # Row 2: 雙核心輸出按鈕 + 10秒試看 + 取消鍵
        act_row = QHBoxLayout()
        act_row.setSpacing(7)

        self.btn_convert = QPushButton("🚀 合成高畫質 MV")
        self.btn_convert.setProperty("variant", "primary")
        self.btn_convert.setFixedHeight(34)
        self.btn_convert.setToolTip("完整合成高畫質 MV（黑膠 CD + 聲浪 + 氛圍 + 動態字幕；支援同步輸出 9:16 短片）")
        self.btn_convert.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_convert.clicked.connect(self.start_processing_thread)
        act_row.addWidget(self.btn_convert, 3)

        self.btn_preview_10s = QPushButton("🎬 10秒試看")
        self.btn_preview_10s.setProperty("variant", "cyan")
        self.btn_preview_10s.setFixedHeight(34)
        self.btn_preview_10s.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_preview_10s.setToolTip("自動挑副歌 10 秒快速渲染試看並立即播放，滿意再輸出整首")
        self.btn_preview_10s.clicked.connect(lambda: self.start_preview_10s_thread())
        act_row.addWidget(self.btn_preview_10s, 1)

        self.btn_fast_burn = QPushButton("⚡ 極速直壓字幕")
        self.btn_fast_burn.setProperty("variant", "teal")
        self.btn_fast_burn.setFixedHeight(34)
        self.btn_fast_burn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_fast_burn.setToolTip("FFmpeg 硬壓字幕（約 10~20 秒完工，不含 CD/聲浪；支援同步輸出 9:16 短片）")
        self.btn_fast_burn.clicked.connect(self.start_fast_burn_thread)
        act_row.addWidget(self.btn_fast_burn, 2)

        self.btn_cancel = QPushButton("⏹ 取消")
        self.btn_cancel.setProperty("variant", "danger")
        self.btn_cancel.setFixedSize(72, 34)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.cancel_current_render)
        act_row.addWidget(self.btn_cancel)

        ec_lay.addLayout(act_row)

        # Row 3: 進度條 + 狀態文字 + 雙重輸出啟用膠囊
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(7)
        ec_lay.addWidget(self.progress_bar)

        stat_row = QHBoxLayout()
        stat_row.setSpacing(8)
        self.lbl_status = QLabel("就緒 — 拖入音樂與背景，或直接調整視覺風格預覽")
        self.lbl_status.setStyleSheet("color: #CBD5E1; font-size: 11px;")
        stat_row.addWidget(self.lbl_status, 1)

        self.sw_loudnorm = ToggleSwitch("🔊 -14 LUFS", accent="#10B981")
        self.sw_loudnorm.setChecked(True)
        self.sw_loudnorm.setToolTip("輸出時自動將音軌響度標準化至 YouTube / Spotify 標準 (-14 LUFS / -1.5 dBTP)")
        stat_row.addWidget(self.sw_loudnorm)

        self.sw_export_extras = ToggleSwitch("🖼️ 附縮圖+SRT", accent="#38BDF8")
        self.sw_export_extras.setChecked(True)
        self.sw_export_extras.setToolTip("輸出 MV 時自動在同資料夾一併產生 1280×720 YouTube 縮圖與 .srt 字幕檔")
        stat_row.addWidget(self.sw_export_extras)

        self.lbl_dual_badge = QLabel("")
        self.lbl_dual_badge.setObjectName("DualBadge")
        self.lbl_dual_badge.hide()
        stat_row.addWidget(self.lbl_dual_badge)

        ec_lay.addLayout(stat_row)

        lay.addWidget(exp_card)
        return pane

    def _setup_shortcuts(self):
        sc_space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        sc_space.activated.connect(self._on_space_shortcut)

        sc_f2 = QShortcut(QKeySequence(Qt.Key.Key_F2), self)
        sc_f2.activated.connect(self.stamp_cursor_line_time)

        sc_ins = QShortcut(QKeySequence("Ctrl+I"), self)
        sc_ins.activated.connect(lambda: self.open_insert_lyric_dialog())

        sc_left = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        sc_left.activated.connect(lambda: self._on_arrow_shortcut(-2.0))

        sc_right = QShortcut(QKeySequence(Qt.Key.Key_Right), self)
        sc_right.activated.connect(lambda: self._on_arrow_shortcut(2.0))

        sc_undo = QShortcut(QKeySequence("Ctrl+Z"), self)
        sc_undo.activated.connect(self._on_undo_shortcut)

        sc_redo = QShortcut(QKeySequence("Ctrl+Y"), self)
        sc_redo.activated.connect(self._on_redo_shortcut)

        sc_redo2 = QShortcut(QKeySequence("Ctrl+Shift+Z"), self)
        sc_redo2.activated.connect(self.perform_redo)

    def _on_undo_shortcut(self):
        if self._is_typing_widget():
            fw = QApplication.focusWidget()
            if hasattr(fw, "undo"):
                fw.undo()
            return
        self.perform_undo()

    def _on_redo_shortcut(self):
        if self._is_typing_widget():
            fw = QApplication.focusWidget()
            if hasattr(fw, "redo"):
                fw.redo()
            return
        self.perform_redo()

    def _is_typing_widget(self) -> bool:
        fw = QApplication.focusWidget()
        return isinstance(fw, (QLineEdit, LyricsCodeEditor))

    def _on_space_shortcut(self):
        if self._is_typing_widget():
            return
        self.toggle_preview_playback()

    def _on_arrow_shortcut(self, delta: float):
        if self._is_typing_widget():
            return
        self.seek_relative(delta)

    # ==================== Worker 信號連結 ====================
    def _connect_worker_signals(self):
        self._signals.progress.connect(self._on_worker_progress)
        self._signals.alignDone.connect(self._on_align_done)
        self._signals.alignError.connect(self._on_align_error)
        self._signals.alignCancelled.connect(self._on_align_cancelled)
        self._signals.missingLyricsDone.connect(self._on_missing_lyrics_done)
        self._signals.missingLyricsError.connect(self._on_missing_lyrics_error)
        self._signals.renderDone.connect(self._on_render_done)
        self._signals.renderError.connect(self._on_render_error)
        self._signals.renderCancelled.connect(self._on_render_cancelled)
        self._signals.workerFinished.connect(self._on_worker_finished)

    def _set_status(self, text: str, color: str = "#CBD5E1"):
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _align_btn_idle_label(self) -> str:
        if hasattr(self, "sw_auto_missing") and self.sw_auto_missing.isChecked():
            return "✨ AI 對齊＆掃漏詞"
        return "✨ AI 強制對齊"

    def _sync_align_button_label(self, *_args):
        if hasattr(self, "btn_ai_align") and not self.is_aligning:
            self.btn_ai_align.setText(self._align_btn_idle_label())

    def _set_busy(self, busy: bool):
        self.btn_ai_align.setEnabled(not busy)
        self.btn_ai_align.setText("⏳ AI 處理中..." if self.is_aligning else self._align_btn_idle_label())
        if hasattr(self, "btn_ai_missing"):
            self.btn_ai_missing.setEnabled(not busy)
        self.btn_convert.setEnabled(not busy)
        if hasattr(self, "btn_preview_10s"):
            self.btn_preview_10s.setEnabled(not busy)
        self.btn_fast_burn.setEnabled(not busy)
        self.btn_export_short_only.setEnabled(not busy)
        self.btn_cancel.setEnabled(self.is_rendering or self.is_aligning)

    def _on_worker_progress(self, pct: float, msg: str, color: str):
        self.progress_bar.setValue(int(max(0.0, min(100.0, pct)) * 10))
        self._set_status(msg, color)

    def _on_worker_finished(self, kind: str):
        if kind == "align":
            self.is_aligning = False
        else:
            self.is_rendering = False
        self._set_busy(self.is_aligning or self.is_rendering)

    def _build_model_choices(self) -> List[str]:
        specs = [
            ("tiny", "極速"),
            ("base", "輕量"),
            ("small", "推薦"),
            ("medium", "高精度"),
            ("large-v3-turbo", "頂規極速"),
            ("large-v3", "旗艦"),
        ]
        out = []
        for sz, tag in specs:
            cached = HAS_ALIGNER and lyrics_aligner.is_whisper_model_cached(sz)
            status = "已快取" if cached else "需下載"
            out.append(f"{sz} ({tag}・{status})")
        return out

    def _refresh_align_device_badge(self):
        if not hasattr(self, "lbl_align_device") or not hasattr(self, "cb_align_model"):
            return
        model_sz = self.cb_align_model.currentText().split()[0].strip() if self.cb_align_model.currentText() else "small"
        dev, _, badge = choose_align_device_and_compute(model_sz)
        color = "#34D399" if dev == "cuda" else "#94A3B8"
        self.lbl_align_device.setText(f"推論引擎：{badge}")
        self.lbl_align_device.setStyleSheet(f"color: {color}; font-size: 10.5px; font-weight: 600;")

    def open_lrclib_search_dialog(self):
        init_q = self.ent_song_title.text().strip()
        dlg = LrclibSearchDialog(initial_query=init_q, parent=self)
        if dlg.exec() == dlg.DialogCode.Accepted and dlg.selected_lyrics:
            self.session_rendered = False
            self.aligned_lines_cache = []
            self._apply_unmatched_marks([])
            self._apply_supplemented_marks([])
            self.txt_lyrics.setPlainText(dlg.selected_lyrics)
            if not self.ent_song_title.text().strip() and dlg.selected_title:
                self.ent_song_title.setText(dlg.selected_title)
            self._sync_timeline()
            self.update_live_preview()
            self._set_status(f"🌐 已從 LRCLIB 匯入歌詞（{len(dlg.selected_lyrics.splitlines())} 行）", "#34D399")

    def add_storyboard_images(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "加入多鏡位分鏡素材（可多選圖片或 .mp4 短片）",
            "",
            "圖片與影片 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov *.avi *.mkv *.webm)",
        )
        if not paths:
            return
        # 若 storyboard_items 尚未初始化且已有主背景，自動把主背景放為鏡位 1
        main_v = self.ent_visual.text().strip()
        if not self.storyboard_items and main_v and os.path.exists(main_v):
            self.storyboard_items.append({"path": main_v, "start_sec": 0.0})
        existing_abs = {os.path.abspath(it["path"]) for it in self.storyboard_items if it.get("path")}
        added = 0
        for p in paths:
            if len(self.storyboard_items) >= 8:
                break
            ap = os.path.abspath(p)
            if ap not in existing_abs and os.path.exists(p):
                self.storyboard_items.append({"path": p, "start_sec": None})
                existing_abs.add(ap)
                added += 1
        if added > 0:
            self.storyboard_paths = [it["path"] for it in self.storyboard_items]
            self._reload_storyboard_cache()
            self._refresh_storyboard_schedule()
            self.update_live_preview()
            self._set_status(f"🎞️ 已加入 {added} 個分鏡素材（共 {len(self.storyboard_items)} 鏡），自動平滑淡入淡出切換", "#34D399")

    def open_storyboard_editor(self):
        seed_items = list(self.storyboard_items)
        main_v = self.ent_visual.text().strip()
        if not seed_items and main_v and os.path.exists(main_v):
            seed_items = [{"path": main_v, "start_sec": 0.0}]
        dlg = StoryboardEditorDialog(
            items=seed_items,
            rhythm_data=self.rhythm_data,
            duration=self.audio_duration,
            parent=self,
        )
        if dlg.exec() == dlg.DialogCode.Accepted:
            self.storyboard_items = [it for it in dlg.result_items if it.get("path") and os.path.exists(it["path"])]
            self.storyboard_paths = [it["path"] for it in self.storyboard_items]
            if self.storyboard_items and not self.ent_visual.text().strip():
                self.ent_visual.setText(self.storyboard_items[0]["path"])
                self.load_visual_cache(self.storyboard_items[0]["path"])
            self._reload_storyboard_cache()
            self._refresh_storyboard_schedule()
            self.update_live_preview()
            self._set_status(f"🎞️ 分鏡時間軸已更新（共 {len(self.storyboard_items)} 個鏡位）", "#34D399")

    def clear_storyboard_images(self):
        self.storyboard_items = []
        self.storyboard_paths = []
        self.cached_storyboard_raws = []
        self.cached_storyboard_treated = []
        self.cached_storyboard_key = None
        self.storyboard_schedule = []
        self._refresh_storyboard_info_label()
        self.update_live_preview()
        self._set_status("🎞️ 已切回單鏡背景模式", "#CBD5E1")

    def _reload_storyboard_cache(self):
        self.cached_storyboard_raws = []
        self.cached_storyboard_treated = []
        self.cached_storyboard_key = None
        W, H = get_canvas_size(normalize_aspect_key(self.cb_aspect.currentText()))
        valid_items = []
        for it in self.storyboard_items:
            p = it.get("path", "") if isinstance(it, dict) else str(it)
            if p and os.path.exists(p):
                try:
                    if p.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                        vc = VideoFileClip(p)
                        arr = vc.get_frame(min(0.5, float(vc.duration or 0.0) * 0.2))
                        vc.close()
                        raw = Image.fromarray(arr).convert("RGBA")
                    else:
                        raw = Image.open(p).convert("RGBA")
                    self.cached_storyboard_raws.append(cover_resize(raw, W, H, resample=Image.BILINEAR))
                    valid_items.append(it if isinstance(it, dict) else {"path": p, "start_sec": None})
                except Exception:
                    logger.warning("讀取分鏡素材失敗：%s", p, exc_info=True)
        self.storyboard_items = valid_items
        self.storyboard_paths = [it["path"] for it in valid_items]

    def _refresh_storyboard_schedule(self):
        dur = self.audio_duration if self.audio_duration > 1.0 else 180.0
        n_items = len(self.storyboard_items)
        if n_items >= 2:
            manual_starts = [it.get("start_sec") for it in self.storyboard_items]
            self.storyboard_schedule = plan_storyboard_schedule(n_items, dur, self.rhythm_data, manual_starts=manual_starts)
        else:
            self.storyboard_schedule = []
        self._refresh_storyboard_info_label()

    def _refresh_storyboard_info_label(self):
        if not hasattr(self, "lbl_storyboard_info"):
            return
        n_items = len(self.storyboard_items)
        r_parts = []
        if self.rhythm_data:
            bpm = self.rhythm_data.get("bpm", 0)
            c_cnt = len(self.rhythm_data.get("chorus_ranges") or [])
            if bpm > 0:
                r_parts.append(f"{bpm:.0f} BPM")
            if c_cnt > 0:
                r_parts.append(f"{c_cnt} 段副歌")
        r_txt = f" · {' / '.join(r_parts)}" if r_parts else ""
        if n_items >= 2:
            has_manual = any(it.get("start_sec") is not None for it in self.storyboard_items[1:])
            mode_txt = "手動切點" if has_manual else "副歌自動"
            self.lbl_storyboard_info.setText(f"已啟用 {n_items} 鏡混剪（{mode_txt}）{r_txt}")
            self.lbl_storyboard_info.setStyleSheet("color: #34D399; font-size: 11px; font-weight: 600;")
        else:
            self.lbl_storyboard_info.setText(f"單鏡模式{r_txt}（可加圖／短片做多鏡分鏡）")
            self.lbl_storyboard_info.setStyleSheet("color: #94A3B8; font-size: 11px;")

    # ==================== 播控與底部多軌時間軸同步 ====================
    def _update_timecode(self, cur_sec: float):
        m, s = int(cur_sec // 60), cur_sec % 60
        tm, ts = int(self.audio_duration // 60), self.audio_duration % 60
        self.lbl_timecode.setText(f"{m:02d}:{s:04.1f}")
        self.lbl_duration.setText(f"/ {tm:02d}:{ts:04.1f}")

    def _sync_timeline(self):
        c1, c2, _ = get_theme_colors(self.cb_color.currentText())
        self._get_cached_subtitles()
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        show_short = self.preview_mode == "short" or self.sw_dual_short.isChecked()
        self.timeline.set_data(
            duration=self.audio_duration,
            cur_time=self.preview_time,
            envelope=self.cached_wave_envelope,
            subtitles=self._cached_subs_with_ln,
            unmatched_lines=self.unmatched_lines,
            supplemented_lines=self.supplemented_lines,
            c1=c1,
            c2=c2,
            show_short_band=show_short,
            short_start=s_t,
            short_end=e_t,
        )

    def seek_relative(self, delta: float):
        if self.audio_duration <= 0:
            return
        self.seek_to(max(0.0, min(self.audio_duration, self.preview_time + delta)))

    def seek_to(self, target_sec: float):
        target_sec = max(0.0, min(self.audio_duration, float(target_sec))) if self.audio_duration > 0 else max(0.0, float(target_sec))
        self.preview_time = target_sec
        self._update_timecode(target_sec)
        self.timeline.set_current_time(target_sec)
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
        if self.audio_duration <= 0 or not self.ent_audio.text().strip():
            QMessageBox.information(self, "尚未載入音樂", "請先在左上角拖入或選擇音樂檔，即可即時播放對軸預覽！")
            return
        cur_t = self.preview_time
        if cur_t >= self.audio_duration - 0.1:
            cur_t = 0.0
            self.preview_time = 0.0
        ok = self.audio_player.play(cur_t)
        if not ok:
            QMessageBox.warning(self, "播音失敗", "無法啟動本機音訊播放，請確認喇叭裝置正常或執行「安裝進階套件.bat」。")
            return
        self.btn_play.setText("⏸")
        self.btn_play.setProperty("playing", True)
        self.btn_play.style().unpolish(self.btn_play)
        self.btn_play.style().polish(self.btn_play)
        self._play_timer.start()
        self.update_live_preview()

    def stop_preview_playback(self):
        self._play_timer.stop()
        self._snippet_stop_at = None
        if self.audio_player.is_playing:
            cur_t = self.audio_player.current_time()
            self.audio_player.stop()
            self.preview_time = cur_t
            self._update_timecode(cur_t)
            self.timeline.set_current_time(cur_t)
            self.update_live_preview()
        self.btn_play.setText("▶")
        self.btn_play.setProperty("playing", False)
        self.btn_play.style().unpolish(self.btn_play)
        self.btn_play.style().polish(self.btn_play)

    def _on_playback_tick(self):
        if not self.audio_player.is_playing:
            self._play_timer.stop()
            return
        cur_t = self.audio_player.current_time()
        if self._snippet_stop_at is not None:
            if cur_t >= self._snippet_stop_at:
                self.preview_time = self._snippet_stop_at
                self._update_timecode(self.preview_time)
                self.timeline.set_current_time(self.preview_time)
                self.update_live_preview()
                self.stop_preview_playback()
                return
        elif self.preview_mode == "short" and self.sw_short_loop.isChecked():
            s_rng, e_rng = self._get_short_time_range(self.audio_duration)
            if cur_t >= e_rng - 0.06:
                self.audio_player.play(s_rng)
                cur_t = s_rng

        if cur_t >= self.audio_duration - 0.05:
            self.preview_time = self.audio_duration
            self._update_timecode(self.audio_duration)
            self.timeline.set_current_time(self.audio_duration)
            self.update_live_preview()
            self.stop_preview_playback()
            return

        self.preview_time = cur_t
        self._update_timecode(cur_t)
        self.timeline.set_current_time(cur_t)
        self.update_live_preview()
        self._highlight_active_lyric_line(cur_t)

    def _preview_frame_only(self, target_sec: float):
        self.preview_time = max(0.0, min(self.audio_duration, float(target_sec))) if self.audio_duration > 0 else max(0.0, float(target_sec))
        self._update_timecode(self.preview_time)
        self.timeline.set_current_time(self.preview_time)
        self.update_live_preview()
        self._highlight_active_lyric_line(self.preview_time)

    def _on_timeline_scrub_start(self, t: float):
        self._scrub_was_playing = self.audio_player.is_playing
        if self._scrub_was_playing:
            self._play_timer.stop()
            self.audio_player.stop()
        self._preview_frame_only(t)

    def _on_timeline_scrub_move(self, t: float):
        self._preview_frame_only(t)

    def _on_timeline_scrub_release(self, t: float):
        was_playing = self._scrub_was_playing
        self._scrub_was_playing = False
        self._preview_frame_only(t)
        if was_playing:
            self.start_preview_playback()

    def _on_timeline_clip_clicked(self, start_sec: float, line_no: int):
        self.txt_lyrics.scroll_to_line(line_no)
        pre_roll = max(0.0, start_sec - 0.30)
        self.seek_to(pre_roll)
        if self.audio_duration > 0 and not self.audio_player.is_playing:
            self.start_preview_playback()
        ts_txt = lyrics_aligner.format_timestamp_mmss(start_sec, True) if HAS_ALIGNER else self._format_mmss_short(start_sec)
        self._set_status(f"🎧 即時試聽第 {line_no} 句 ({ts_txt}) 音畫對軸中...", "#34D399")

    def _on_timeline_short_range_dragged(self, s_t: float, e_t: float):
        self._suppress_ui_events = True
        try:
            self.ent_short_start.setText(self._format_mmss_short(s_t))
            self.ent_short_end.setText(self._format_mmss_short(e_t))
        finally:
            self._suppress_ui_events = False
        self._refresh_dual_short_ui(sync_tl=False)

    def jump_adjacent_lyric(self, direction: int):
        if not HAS_ALIGNER:
            return
        lines = self.txt_lyrics.toPlainText().splitlines()
        cues = []
        for i, ln in enumerate(lines, start=1):
            ts = lyrics_aligner.extract_line_timestamp(ln)
            if ts is not None:
                cues.append((ts, i))
        if not cues:
            self._set_status("⚠ 歌詞框尚無時間軸，請先執行 AI 對齊或載入字幕", "#F59E0B")
            return
        cues.sort(key=lambda x: x[0])
        cur_t = self.preview_time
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
        self.txt_lyrics.scroll_to_line(ln_no)
        arrow = "⏭ 下一句" if direction > 0 else "⏮ 上一句"
        self._set_status(f"{arrow}：第 {ln_no} 行 ({lyrics_aligner.format_timestamp_mmss(ts_target, True)})", "#38BDF8")

    # ==================== 歌詞編輯、高亮與紅字未匹配校對 ====================
    def _on_debounced_lyrics_change(self):
        if not self._suppress_ui_events:
            self.session_rendered = False
        self._sync_timeline()
        self._refresh_dual_short_ui(sync_tl=False)
        self.update_live_preview()

    def _on_lyrics_line_double_clicked(self, line_num: int):
        if not HAS_ALIGNER:
            return
        blk = self.txt_lyrics.document().findBlockByNumber(line_num - 1)
        if not blk.isValid():
            return
        ts = lyrics_aligner.extract_line_timestamp(blk.text())
        if ts is not None:
            if self.audio_duration > 0 and self.ent_audio.text().strip():
                self.seek_to(max(0.0, ts - 0.30))
                if not self.audio_player.is_playing:
                    self.start_preview_playback()
                self._set_status(f"🎧 即時試聽第 {line_num} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)}) 對軸中...", "#34D399")
            else:
                self.seek_to(ts + 0.12)
                self._set_status(f"🎯 已跳轉至第 {line_num} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)})", "#38BDF8")

    def _highlight_active_lyric_line(self, cur_t: float):
        if not HAS_ALIGNER:
            return
        lines = self.txt_lyrics.toPlainText().splitlines()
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
        self.txt_lyrics.set_highlights(best_line, self.unmatched_lines, self.supplemented_lines)

    def _apply_unmatched_marks(self, line_numbers: List[int]):
        total = self.txt_lyrics.blockCount()
        self.unmatched_lines = {int(n) for n in (line_numbers or []) if 1 <= int(n) <= total}
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_unmatched_bar()
        self._sync_timeline()

    def _apply_supplemented_marks(self, line_numbers: List[int]):
        total = self.txt_lyrics.blockCount()
        self.supplemented_lines = {int(n) for n in (line_numbers or []) if 1 <= int(n) <= total}
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_supplemented_bar()
        self._sync_timeline()

    def _refresh_unmatched_bar(self):
        cnt = len(self.unmatched_lines)
        if cnt > 0:
            self.lbl_unmatched_info.setText(f"⚠️ 紅字未匹配：{cnt} 句")
            self.unmatched_bar.show()
        else:
            self.unmatched_bar.hide()

    def _refresh_supplemented_bar(self):
        cnt = len(self.supplemented_lines)
        if cnt > 0:
            self.lbl_supplemented_info.setText(f"✨ AI 補詞：{cnt} 句")
            self.supplemented_bar.show()
        else:
            self.supplemented_bar.hide()

    def jump_next_supplemented(self):
        if not self.supplemented_lines:
            self._refresh_supplemented_bar()
            return
        cur_ln = self.txt_lyrics.textCursor().blockNumber() + 1
        sorted_s = sorted(self.supplemented_lines)
        target = next((n for n in sorted_s if n > cur_ln), sorted_s[0])
        self.txt_lyrics.scroll_to_line(target)
        blk = self.txt_lyrics.document().findBlockByNumber(target - 1)
        if blk.isValid() and HAS_ALIGNER:
            ts = lyrics_aligner.extract_line_timestamp(blk.text())
            if ts is not None:
                self.seek_to(max(0.0, ts - 0.30))
                if self.audio_duration > 0 and not self.audio_player.is_playing:
                    self.start_preview_playback()
                self._set_status(f"✨ 試聽審核 AI 補詞第 {target} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)})", "#5EEAD4")

    def accept_cursor_supplemented_line(self):
        ln = self.txt_lyrics.textCursor().blockNumber() + 1
        if ln not in self.supplemented_lines:
            if self.supplemented_lines:
                self.jump_next_supplemented()
            return
        self.supplemented_lines.discard(ln)
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self.save_session_state()
        rem = len(self.supplemented_lines)
        if rem > 0:
            self._set_status(f"✔ 已保留第 {ln} 行 AI 補詞（尚有 {rem} 句待審）", "#34D399")
            self.jump_next_supplemented()
        else:
            self._set_status(f"✔ 已保留第 {ln} 行，全部 AI 補詞審核完成！", "#34D399")

    def delete_cursor_supplemented_line(self):
        ln = self.txt_lyrics.textCursor().blockNumber() + 1
        if ln not in self.supplemented_lines:
            if self.supplemented_lines:
                self.jump_next_supplemented()
            return
        self.delete_cursor_lyric_line()
        self.save_session_state()

    def accept_all_supplemented_lines(self):
        if not self.supplemented_lines:
            return
        self._push_undo_snapshot("保留全部 AI 補詞")
        cnt = len(self.supplemented_lines)
        self.supplemented_lines.clear()
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self.save_session_state()
        self._set_status(f"✔ 已一次保留全部 {cnt} 句 AI 補詞！", "#34D399")

    def delete_all_supplemented_lines(self):
        if not self.supplemented_lines:
            return
        cnt = len(self.supplemented_lines)
        ans = QMessageBox.question(self, "刪除全部 AI 補詞", f"確定要一次刪除全部 {cnt} 句尚未確認的青綠字 AI 補詞嗎？")
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._push_undo_snapshot(f"刪除全部 {cnt} 句 AI 補詞")
        lines = self.txt_lyrics.toPlainText().splitlines()
        kept: List[str] = []
        new_unmatched: Set[int] = set()
        for i, l in enumerate(lines, start=1):
            if i in self.supplemented_lines:
                continue
            kept.append(l)
            if i in self.unmatched_lines:
                new_unmatched.add(len(kept))
        self.txt_lyrics.setPlainText("\n".join(kept))
        self.unmatched_lines = new_unmatched
        self.supplemented_lines.clear()
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_unmatched_bar()
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self.update_live_preview()
        self.save_session_state()
        self._set_status(f"🗑 已一次刪除 {cnt} 句 AI 補詞", "#F59E0B")

    def jump_next_unmatched(self):
        if not self.unmatched_lines:
            self._refresh_unmatched_bar()
            return
        cur_ln = self.txt_lyrics.textCursor().blockNumber() + 1
        sorted_u = sorted(self.unmatched_lines)
        target = next((n for n in sorted_u if n > cur_ln), sorted_u[0])
        self.txt_lyrics.scroll_to_line(target)
        blk = self.txt_lyrics.document().findBlockByNumber(target - 1)
        if blk.isValid() and HAS_ALIGNER:
            ts = lyrics_aligner.extract_line_timestamp(blk.text())
            if ts is not None:
                self.seek_to(max(0.0, ts - 0.30))
                if self.audio_duration > 0 and not self.audio_player.is_playing:
                    self.start_preview_playback()
                self._set_status(f"🔴 檢核紅字第 {target} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)})", "#FDA4AF")

    def clear_cursor_unmatched_mark(self):
        ln = self.txt_lyrics.textCursor().blockNumber() + 1
        if ln in self.unmatched_lines:
            self._push_undo_snapshot(f"標記第 {ln} 行為正常")
            self.unmatched_lines.discard(ln)
            self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
            self._refresh_unmatched_bar()
            self._sync_timeline()
            self._set_status(f"✔ 已將第 {ln} 行標記為正常字幕", "#34D399")

    def delete_cursor_lyric_line(self):
        cur = self.txt_lyrics.textCursor()
        ln = cur.blockNumber() + 1
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not (1 <= ln <= len(lines)):
            return
        self._push_undo_snapshot(f"刪除第 {ln} 行歌詞")
        del lines[ln - 1]
        new_unmatched = {(u - 1 if u > ln else u) for u in self.unmatched_lines if u != ln}
        new_supp = {(s - 1 if s > ln else s) for s in self.supplemented_lines if s != ln}
        self.txt_lyrics.setPlainText("\n".join(lines))
        self.unmatched_lines = new_unmatched
        self.supplemented_lines = new_supp
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_unmatched_bar()
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self.update_live_preview()
        self._set_status(f"🗑 已刪除第 {ln} 行歌詞", "#F59E0B")

    def delete_all_unmatched_lines(self):
        if not self.unmatched_lines:
            return
        cnt = len(self.unmatched_lines)
        ans = QMessageBox.question(self, "刪除全部紅字歌詞", f"確定要一次刪除全部 {cnt} 句紅字標註的未匹配歌詞嗎？")
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._push_undo_snapshot(f"刪除全部 {cnt} 句紅字歌詞")
        lines = self.txt_lyrics.toPlainText().splitlines()
        kept: List[str] = []
        new_supp: Set[int] = set()
        for i, l in enumerate(lines, start=1):
            if i in self.unmatched_lines:
                continue
            kept.append(l)
            if i in self.supplemented_lines:
                new_supp.add(len(kept))
        self.txt_lyrics.setPlainText("\n".join(kept))
        self.unmatched_lines.clear()
        self.supplemented_lines = new_supp
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_unmatched_bar()
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self.update_live_preview()
        self._set_status(f"🗑 已一次刪除 {cnt} 句未匹配歌詞", "#34D399")

    def _strip_line_timestamp(self, line: str) -> str:
        return strip_line_timestamp(line)

    def _sort_lyrics_with_marks(
        self,
        lines: List[str],
        unmatched_set: Set[int],
        supplemented_set: Set[int],
        focus_idx_0: Optional[int] = None,
    ) -> Tuple[List[str], Set[int], Set[int], Optional[int]]:
        """依時間軸先後重排歌詞行，同步維護紅字未匹配與青綠 AI 補詞行號，回傳焦點行新 1-based 行號。"""
        entries = []
        for idx0, txt in enumerate(lines):
            ts = lyrics_aligner.extract_line_timestamp(txt) if HAS_ALIGNER else None
            sort_key = (0, ts, idx0) if ts is not None else (1, 1e9, idx0)
            entries.append((
                sort_key,
                txt,
                (idx0 + 1) in unmatched_set,
                (idx0 + 1) in supplemented_set,
                idx0 == focus_idx_0,
            ))
        entries.sort(key=lambda e: e[0])
        new_lines = [e[1] for e in entries]
        new_unmatched = {i + 1 for i, e in enumerate(entries) if e[2]}
        new_supp = {i + 1 for i, e in enumerate(entries) if e[3] and (i + 1) not in new_unmatched}
        new_focus = next((i + 1 for i, e in enumerate(entries) if e[4]), None)
        return new_lines, new_unmatched, new_supp, new_focus

    def _sort_lyrics_chronologically(
        self,
        lines: List[str],
        unmatched_set: Set[int],
        focus_idx_0: Optional[int] = None,
    ) -> Tuple[List[str], Set[int], Optional[int]]:
        """依時間軸先後重排歌詞行，同步維護紅字未匹配行號並回傳焦點行的新 1-based 行號。"""
        new_lines, new_unmatched, _, new_focus = self._sort_lyrics_with_marks(
            lines, unmatched_set, set(), focus_idx_0=focus_idx_0
        )
        return new_lines, new_unmatched, new_focus

    def _apply_lines_and_refresh(
        self,
        lines: List[str],
        unmatched_set: Set[int],
        focus_line_1: Optional[int] = None,
        status_msg: str = "",
        status_col: str = "#34D399",
        supplemented_set: Optional[Set[int]] = None,
    ):
        self.txt_lyrics.setPlainText("\n".join(lines))
        self.unmatched_lines = set(unmatched_set)
        if supplemented_set is not None:
            self.supplemented_lines = set(supplemented_set) - self.unmatched_lines
        self._cached_subs_text = None
        if focus_line_1 is not None and 1 <= focus_line_1 <= len(lines):
            self.txt_lyrics.scroll_to_line(focus_line_1)
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_unmatched_bar()
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self._refresh_dual_short_ui(sync_tl=False)
        self.update_live_preview()
        self.save_session_state()
        if status_msg:
            self._set_status(status_msg, status_col)

    def open_insert_lyric_dialog(self, target_sec: Optional[float] = None):
        """在目前預覽時間點插入新歌詞，或指定既有歌詞（紅字優先）移到此時間！"""
        if not HAS_ALIGNER:
            return
        was_playing = self.audio_player.is_playing
        if target_sec is None:
            t_use = self.audio_player.current_time() if was_playing else self.preview_time
        else:
            t_use = float(target_sec)
        if was_playing:
            self.stop_preview_playback()

        lines = self.txt_lyrics.toPlainText().splitlines()
        existing_items: List[Tuple[int, str, bool]] = []
        for idx, ln in enumerate(lines, start=1):
            clean = self._strip_line_timestamp(ln)
            if clean:
                existing_items.append((idx, clean, idx in self.unmatched_lines))

        time_str = lyrics_aligner.format_timestamp_mmss(t_use, True)
        dlg = InsertLyricDialog(time_str=time_str, existing_items=existing_items, parent=self)
        if dlg.exec() != InsertLyricDialog.DialogCode.Accepted:
            return

        parsed_t = self._parse_time_str(dlg.result_time_str)
        if self.audio_duration > 0:
            parsed_t = max(0.0, min(self.audio_duration, parsed_t))
        ts_formatted = lyrics_aligner.format_timestamp_mmss(parsed_t, True)

        if dlg.result_mode == "move" and dlg.result_line_no is not None:
            ln_no = dlg.result_line_no
            if 1 <= ln_no <= len(lines):
                lines[ln_no - 1] = lyrics_aligner.set_line_timestamp(lines[ln_no - 1], parsed_t)
                new_u = set(self.unmatched_lines)
                new_u.discard(ln_no)
                sorted_lines, sorted_u, sorted_s, new_ln = self._sort_lyrics_with_marks(
                    lines, new_u, set(self.supplemented_lines), focus_idx_0=ln_no - 1
                )
                self._apply_lines_and_refresh(
                    sorted_lines, sorted_u, focus_line_1=new_ln,
                    status_msg=f"📌 已將歌詞移至 {ts_formatted}（第 {new_ln} 行）並自動排好順序！",
                    supplemented_set=sorted_s,
                )
                self.seek_to(parsed_t + 0.12)
        else:
            new_txt = dlg.result_text.strip()
            if not new_txt:
                return
            new_line = f"{ts_formatted}, {new_txt}"
            lines.append(new_line)
            sorted_lines, sorted_u, sorted_s, new_ln = self._sort_lyrics_with_marks(
                lines, set(self.unmatched_lines), set(self.supplemented_lines), focus_idx_0=len(lines) - 1
            )
            self._apply_lines_and_refresh(
                sorted_lines, sorted_u, focus_line_1=new_ln,
                status_msg=f"➕ 已在 {ts_formatted} 插入歌詞「{new_txt[:18]}」（第 {new_ln} 行）！",
                supplemented_set=sorted_s,
            )
            self.seek_to(parsed_t + 0.12)

    def _on_timeline_clip_range_changed(self, line_no: int, new_s: float, new_e: float, mode: str):
        """拖曳色塊本體移動或拖曳左右邊緣縮短／拉長時，精準寫入起終時間並自動防重疊排序！"""
        if not HAS_ALIGNER:
            return
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not (1 <= line_no <= len(lines)):
            return
        self._push_undo_snapshot(f"調整時間軸第 {line_no} 句")
        old_line = lines[line_no - 1]
        old_s, _ = lyrics_aligner.extract_line_range(old_line)
        clean_txt = self._strip_line_timestamp(old_line)

        lines[line_no - 1] = lyrics_aligner.set_line_range(old_line, new_s, new_e)

        # 若使用者透過 Rolling Edit 把邊界拉進緊鄰的前一句／後一句，自動同步退讓鄰句邊界避免任何重疊！
        for other_i, other_ln in enumerate(lines):
            if other_i == line_no - 1:
                continue
            os_t, oe_t = lyrics_aligner.extract_line_range(other_ln)
            if os_t is None:
                continue
            if mode == "left" and os_t < new_s and oe_t is not None and oe_t > new_s:
                lines[other_i] = lyrics_aligner.set_line_range(other_ln, os_t, max(os_t + 0.25, new_s))
            elif mode == "right" and os_t >= new_s and os_t < new_e:
                # 鄰句開頭被右緣推過 -> 順勢把鄰句開頭往後退讓
                eff_oe = oe_t if (oe_t is not None and oe_t > new_e + 0.25) else (new_e + 1.5)
                lines[other_i] = lyrics_aligner.set_line_range(other_ln, new_e, max(new_e + 0.25, eff_oe))

        # 同步縮放 aligned_lines_cache 對應句的逐字時間，讓卡拉 OK 掃光完美貼合新長度！
        if old_s is not None and self.aligned_lines_cache:
            for item in self.aligned_lines_cache:
                if abs(float(item.get("start", -99)) - old_s) <= 0.08 and str(item.get("text", "")).strip() == clean_txt:
                    old_d = max(0.15, float(item.get("end", old_s + 1.0)) - float(item.get("start", old_s)))
                    new_d = max(0.20, new_e - new_s)
                    if item.get("words"):
                        for w in item["words"]:
                            rel_s = (float(w["start"]) - float(item["start"])) / old_d
                            rel_e = (float(w["end"]) - float(item["start"])) / old_d
                            w["start"] = round(new_s + max(0.0, min(1.0, rel_s)) * new_d, 3)
                            w["end"] = round(max(w["start"] + 0.02, new_s + max(0.0, min(1.0, rel_e)) * new_d), 3)
                    item["start"] = round(new_s, 2)
                    item["end"] = round(new_e, 2)
                    break

        new_u = set(self.unmatched_lines)
        new_u.discard(line_no)
        sorted_lines, sorted_u, sorted_s, new_ln = self._sort_lyrics_with_marks(
            lines, new_u, set(self.supplemented_lines), focus_idx_0=line_no - 1
        )
        s_str = lyrics_aligner.format_timestamp_mmss(new_s, True)
        e_str = lyrics_aligner.format_timestamp_mmss(new_e, True)
        act_lbl = {"left": "調整開頭", "right": "縮短／拉長結尾", "body": "移動位置"}.get(mode, "調整時間")
        self._apply_lines_and_refresh(
            sorted_lines, sorted_u, focus_line_1=new_ln,
            status_msg=f"🎯 第 {new_ln} 行已{act_lbl}：{s_str} → {e_str}（{new_e - new_s:.1f}s）",
            status_col="#22D3EE",
            supplemented_set=sorted_s,
        )
        # 拉右緣時預覽結尾附近，其餘預覽開頭附近
        preview_t = max(new_s + 0.12, new_e - 0.15) if mode == "right" else (new_s + 0.12)
        self.seek_to(preview_t)

    def _stamp_cursor_line_to_time(self, target_sec: float):
        if not HAS_ALIGNER:
            return
        cur = self.txt_lyrics.textCursor()
        ln = cur.blockNumber() + 1
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not lines or not (1 <= ln <= len(lines)):
            return
        lines[ln - 1] = lyrics_aligner.set_line_timestamp(lines[ln - 1], target_sec)
        new_u = set(self.unmatched_lines)
        new_u.discard(ln)
        sorted_lines, sorted_u, sorted_s, new_ln = self._sort_lyrics_with_marks(
            lines, new_u, set(self.supplemented_lines), focus_idx_0=ln - 1
        )
        ts_str = lyrics_aligner.format_timestamp_mmss(target_sec, True)
        self._apply_lines_and_refresh(
            sorted_lines, sorted_u, focus_line_1=new_ln,
            status_msg=f"📍 已將游標行移至 {ts_str}（第 {new_ln} 行）",
            supplemented_set=sorted_s,
        )
        self.seek_to(target_sec + 0.12)

    def _edit_lyric_line_text(self, line_no: int):
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not (1 <= line_no <= len(lines)):
            return
        orig_line = lines[line_no - 1]
        clean = self._strip_line_timestamp(orig_line)
        ts = lyrics_aligner.extract_line_timestamp(orig_line) if HAS_ALIGNER else None
        new_txt, ok = QInputDialog.getText(self, f"編輯第 {line_no} 行歌詞", "歌詞內容（雙語以 || 分隔）：", text=clean)
        if not ok or not new_txt.strip():
            return
        if ts is not None and HAS_ALIGNER:
            lines[line_no - 1] = f"{lyrics_aligner.format_timestamp_mmss(ts, True)}, {new_txt.strip()}"
        else:
            lines[line_no - 1] = new_txt.strip()
        self._apply_lines_and_refresh(
            lines, self.unmatched_lines, focus_line_1=line_no,
            status_msg=f"✏️ 已更新第 {line_no} 行歌詞文字",
            supplemented_set=self.supplemented_lines,
        )

    def _delete_lyric_line_by_no(self, line_no: int):
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not (1 <= line_no <= len(lines)):
            return
        del lines[line_no - 1]
        new_u = {(u - 1 if u > line_no else u) for u in self.unmatched_lines if u != line_no}
        new_s = {(s - 1 if s > line_no else s) for s in self.supplemented_lines if s != line_no}
        self._apply_lines_and_refresh(
            lines, new_u, focus_line_1=min(len(lines), line_no) if lines else None,
            status_msg=f"🗑 已刪除第 {line_no} 行歌詞",
            status_col="#F59E0B",
            supplemented_set=new_s,
        )

    def stamp_cursor_line_time(self):
        if not HAS_ALIGNER:
            return
        cur = self.txt_lyrics.textCursor()
        ln = cur.blockNumber() + 1
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not lines or not (1 <= ln <= len(lines)):
            return
        now_t = self.audio_player.current_time() if self.audio_player.is_playing else self.preview_time
        new_line = lyrics_aligner.set_line_timestamp(lines[ln - 1], now_t)
        lines[ln - 1] = new_line
        self.unmatched_lines.discard(ln)
        self.txt_lyrics.setPlainText("\n".join(lines))
        next_ln = min(len(lines), ln + 1)
        self.txt_lyrics.scroll_to_line(next_ln)
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._refresh_unmatched_bar()
        self._sync_timeline()
        self.update_live_preview()
        self._set_status(f"📍 第 {ln} 行已打點為 {lyrics_aligner.format_timestamp_mmss(now_t, True)}", "#34D399")

    def shift_all_timestamps(self, delta: float):
        if not HAS_ALIGNER:
            return
        raw = self.txt_lyrics.toPlainText().strip()
        if not raw:
            return
        self._push_undo_snapshot(f"全體平移 {delta:+.1f}s")
        shifted = lyrics_aligner.shift_lyrics_text(raw, delta)
        self.txt_lyrics.setPlainText(shifted)
        for item in self.aligned_lines_cache:
            item["start"] = max(0.0, float(item["start"]) + delta)
            item["end"] = max(item["start"] + 0.15, float(item["end"]) + delta)
            for w in item.get("words") or []:
                w["start"] = max(0.0, float(w["start"]) + delta)
                w["end"] = max(w["start"] + 0.02, float(w["end"]) + delta)
        self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
        self._sync_timeline()
        self.update_live_preview()
        sign = "+" if delta > 0 else ""
        self._set_status(f"⏱️ 全體歌詞已平移 {sign}{delta:.1f} 秒", "#22D3EE")

    def clean_suno_tags_action(self):
        if not HAS_ALIGNER:
            return
        raw = self.txt_lyrics.toPlainText().strip()
        if not raw:
            return
        self._push_undo_snapshot("清理 Suno 標籤")
        cleaned = lyrics_aligner.clean_suno_tags_preserve_timestamps(raw)
        self.txt_lyrics.setPlainText(cleaned)
        self._sync_timeline()
        self.update_live_preview()
        self._set_status("🧹 已清理 Suno 結構標籤（[Verse] / [Chorus] 等）與空行", "#34D399")

    def import_lyrics_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "匯入字幕或歌詞檔", "", "字幕/歌詞 (*.srt *.lrc *.txt)")
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                content = f.read()
        except Exception:
            with open(path, "r", encoding="cp950", errors="ignore") as f:
                content = f.read()
        if HAS_ALIGNER and path.lower().endswith((".srt", ".lrc")):
            parsed = lyrics_aligner.parse_any_subtitles(content)
            if parsed:
                lines_obj = [{"start": s, "end": e, "text": t, "words": []} for s, e, t in parsed]
                content = lyrics_aligner.format_for_app(lines_obj)
                self.aligned_lines_cache = lines_obj
        self.txt_lyrics.setPlainText(content)
        self.unmatched_lines.clear()
        self.supplemented_lines.clear()
        self._refresh_unmatched_bar()
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self.update_live_preview()
        self._set_status(f"📂 已匯入歌詞：{os.path.basename(path)}", "#34D399")

    # ==================== 檔案選擇與快取 ====================
    def _browse_file(self, file_filter: str, on_pick):
        path, _ = QFileDialog.getOpenFileName(self, "選擇檔案", "", file_filter)
        if path:
            on_pick(path)

    def auto_select_short_chorus_range(self, quiet: bool = False):
        """依副歌與節拍偵測結果，自動將 9:16 短片區間設為「第一段副歌前 1 秒開始、30～45 秒、對齊重拍」。"""
        if self.audio_duration <= 1.0:
            if not quiet:
                self._set_status("⚠️ 請先載入音樂檔案，才能自動偵測第一段副歌區間", "#F59E0B")
            return
        s_t, e_t = suggest_short_chorus_range(self.rhythm_data, self.audio_duration)
        self._suppress_ui_events = True
        try:
            self.ent_short_start.setText(self._format_mmss_short(s_t))
            self.ent_short_end.setText(self._format_mmss_short(e_t))
        finally:
            self._suppress_ui_events = False
        self._refresh_dual_short_ui(sync_tl=True)
        if not quiet:
            self._set_status(
                f"✨ 已自動對齊第一段副歌重拍：{self._format_mmss_short(s_t)} ~ {self._format_mmss_short(e_t)}（{e_t - s_t:.1f}s）",
                "#22D3EE",
            )

    def auto_match_theme_from_background(self, quiet: bool = False):
        """從目前背景圖自動取色，推薦並套用最協調的雙色主題漸層。"""
        src = self.cached_bg_raw if self.cached_bg_raw is not None else self.ent_visual.text().strip()
        if not src:
            if not quiet:
                self._set_status("⚠️ 請先選擇背景圖片或影片，再使用自動取色配對", "#F59E0B")
            return
        res = suggest_theme_from_image(src)
        label = str(res.get("theme_label") or "")
        reason = str(res.get("reason") or "")
        if label and self.cb_color.findText(label) >= 0:
            self.cb_color.setCurrentText(label)
            if not quiet:
                self._set_status(f"🎨 已依背景主色自動推薦主題「{label}」— {reason}", "#22D3EE")

    def _on_audio_selected(self, path: str):
        self.session_rendered = False
        self.ent_audio.setText(path)
        if not self.ent_song_title.text().strip():
            self.ent_song_title.setText(os.path.splitext(os.path.basename(path))[0])
        self.load_audio_cache(path)
        # 載入新音訊時自動把 9:16 短片區間對齊到第一段副歌重拍！
        extra_note = ""
        if self.audio_duration > 5.0:
            self.auto_select_short_chorus_range(quiet=True)
            s_t, e_t = self._get_short_time_range(self.audio_duration)
            extra_note = f"（短片已自動鎖定副歌 {self._format_mmss_short(s_t)}~{self._format_mmss_short(e_t)}）"
        self._set_status(f"🎵 已載入音訊：{os.path.basename(path)}{extra_note}", "#34D399")
        self._refresh_dual_short_ui()
        self.update_live_preview()

    def _on_visual_selected(self, path: str):
        self.ent_visual.setText(path)
        self.load_visual_cache(path)
        self.cached_cd_key = None
        self.cached_bg_treated_key = None
        self.cached_storyboard_key = None
        self._refresh_storyboard_schedule()
        # 載入新背景圖時自動取色推薦最搭主題配色！
        theme_note = ""
        if self.cached_bg_raw is not None:
            res = suggest_theme_from_image(self.cached_bg_raw)
            lbl = str(res.get("theme_label") or "")
            if lbl and self.cb_color.findText(lbl) >= 0:
                self.cb_color.setCurrentText(lbl)
                theme_note = f"｜已自動配對主題「{lbl}」"
        self._set_status(f"🖼️ 已載入視覺背景：{os.path.basename(path)}{theme_note}", "#34D399")
        self.update_live_preview()

    def _on_short_visual_selected(self, path: str):
        self.ent_short_visual.setText(path)
        self.load_short_visual_cache(path)
        self.cached_bg_treated_key = None
        self._refresh_dual_short_ui()
        self.set_preview_mode("short")
        self._set_status(f"📱 已載入直版短影音素材：{os.path.basename(path)}（已切換 9:16 預覽）", "#34D399")

    def _clear_short_visual(self):
        self.ent_short_visual.clear()
        self.cached_short_bg_raw = None
        self.cached_short_bg_size = None
        self.cached_bg_treated_key = None
        self._refresh_dual_short_ui()
        self.update_live_preview()

    def _on_cd_cover_selected(self, path: str):
        self.ent_cd_cover.setText(path)
        self.cached_cd_key = None
        self.update_live_preview()

    def _clear_cd_cover(self):
        self.ent_cd_cover.clear()
        self.cached_cd_key = None
        self.update_live_preview()

    def _on_font_selected(self, path: str):
        self.ent_font.setText(path)
        self._font_cache.clear()
        self.preview_sub_cache.clear()
        self.update_live_preview()

    def _clear_custom_font(self):
        self.ent_font.clear()
        self._font_cache.clear()
        self.preview_sub_cache.clear()
        self.update_live_preview()

    def _on_ending_sfx_selected(self, path: str):
        self.ent_ending_sfx.setText(path)
        self._set_status(f"🔊 已指定片尾收束音效：{os.path.basename(path)}", "#34D399")

    def _clear_ending_sfx(self):
        self.ent_ending_sfx.clear()
        self._set_status("🔊 已清除自訂音效，將自動使用內建 CRT／漩渦合成音效", "#CBD5E1")

    def _on_ending_effect_changed(self, text: str, source: str = "main"):
        if self._suppress_ui_events:
            return
        self._suppress_ui_events = True
        try:
            if source == "main" and hasattr(self, "cb_short_ending_effect"):
                if self.cb_short_ending_effect.currentText() != text:
                    self.cb_short_ending_effect.setCurrentText(text)
            elif source == "short" and hasattr(self, "cb_ending_effect"):
                if self.cb_ending_effect.currentText() != text:
                    self.cb_ending_effect.setCurrentText(text)
        finally:
            self._suppress_ui_events = False
        self.update_live_preview()

    def _get_valid_output_dir(self, create_if_missing: bool = True) -> str:
        """取得有效輸出資料夾；若為舊版不存在的 ~/Desktop 則自動修復為系統真實桌面並同步更新欄位。"""
        raw = self.ent_output_dir.text().strip()
        resolved = resolve_valid_output_dir(raw, create_if_missing=create_if_missing)
        if resolved and resolved != raw:
            self.ent_output_dir.setText(resolved)
        return resolved

    def browse_output_dir(self):
        cur_dir = self._get_valid_output_dir(create_if_missing=False)
        folder = QFileDialog.getExistingDirectory(self, "選擇輸出資料夾", cur_dir)
        if folder:
            self.ent_output_dir.setText(folder)

    def open_output_dir(self):
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        if out_dir and os.path.isdir(out_dir):
            if sys.platform == "win32":
                os.startfile(out_dir)
            else:
                subprocess.Popen(["xdg-open", out_dir])

    def load_audio_cache(self, path: str):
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
            self.preview_time = 0.0
            self._update_timecode(0.0)

            raw_sound = clip.to_soundarray(fps=self.cached_sr)
            mono = raw_sound.mean(axis=1).astype(np.float32) if raw_sound.ndim > 1 else raw_sound.astype(np.float32)
            self.cached_audio_data = mono
            self.audio_player.set_audio_data(path, mono, self.cached_sr, self.audio_duration)

            n_bins = 240
            if len(mono) >= n_bins:
                chunk_sz = len(mono) // n_bins
                trimmed = np.abs(mono[: chunk_sz * n_bins]).reshape(n_bins, chunk_sz)
                env = trimmed.max(axis=1)
                peak = float(env.max()) or 1.0
                self.cached_wave_envelope = np.power(env / peak, 0.72)
            else:
                self.cached_wave_envelope = None
            try:
                self.rhythm_data = analyze_audio_rhythm(mono, sr=self.cached_sr, duration=self.audio_duration)
            except Exception:
                logger.warning("節拍與副歌分析失敗，改用基本能量律動", exc_info=True)
                self.rhythm_data = None
            self._refresh_storyboard_schedule()
            self._sync_timeline()
        except Exception:
            self.audio_duration = 0.0
            self.cached_audio_data = None
            self.cached_wave_envelope = None
            self.rhythm_data = None
            self._refresh_storyboard_schedule()
            self._sync_timeline()
        finally:
            try:
                if clip is not None:
                    clip.close()
                if temp_v is not None:
                    temp_v.close()
            except Exception:
                pass

    def load_visual_cache(self, path: str):
        try:
            W, H = get_canvas_size(self.cb_aspect.currentText())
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

    def load_short_visual_cache(self, path: str):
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

    # ==================== 視覺風格與排版回調 ====================
    def _refresh_color_swatch(self):
        c1, c2, _ = get_theme_colors(self.cb_color.currentText())
        self.color_swatch.set_colors(c1, c2)

    def _on_aspect_changed(self):
        self.cached_atmo_key = None
        self.cached_bg_treated_key = None
        v_path = self.ent_visual.text().strip()
        if v_path and os.path.exists(v_path):
            self.load_visual_cache(v_path)
        self._update_res_pill()
        self.update_live_preview()

    def _on_color_changed(self):
        self._refresh_color_swatch()
        self.cached_cd_key = None
        self._sync_timeline()
        self.update_live_preview()

    def _on_cd_visual_changed(self):
        self.cached_cd_key = None
        self.update_live_preview()

    def _on_atmo_changed(self):
        self.lbl_dim_val.setText(f"{self.sl_dim.value()}%")
        self.lbl_blur_val.setText(f"{self.sl_blur.value()} px")
        self.cached_atmo_key = None
        self.cached_bg_treated_key = None
        self.update_live_preview()

    def _get_effective_wave_style_key(self, is_short: bool = False) -> str:
        """取得目前作用中的聲浪樣式 key（9:16 若已指定獨立樣式則優先採用，否則跟隨主片）。"""
        if is_short and hasattr(self, "cb_short_wave_style"):
            sws = self.cb_short_wave_style.currentText().strip()
            if sws and "跟隨" not in sws:
                return normalize_wave_style_key(sws)
        return normalize_wave_style_key(self.cb_wave_style.currentText())

    def apply_builtin_preset(self, preset_name: str, force_full: bool = False):
        cfg = BUILT_IN_PRESETS.get(preset_name)
        if not cfg:
            return
        self._push_undo_snapshot(f"套用主題：{preset_name}")
        keep_layout = (
            (not force_full)
            and hasattr(self, "sw_preset_keep_layout")
            and self.sw_preset_keep_layout.isChecked()
        )
        aspect_changed = False
        self._suppress_ui_events = True
        try:
            # 配色、字幕特效、底框、背景氛圍與動態效果一律套用（9:16 保持獨立底框與字級）
            self.cb_color.setCurrentText(cfg["wave_color"])
            self.cb_sub_effect.setCurrentText(cfg["subtitle_effect"])
            self.cb_sub_backdrop.setCurrentText(cfg["sub_backdrop"])
            if "bg_motion" in cfg and self.cb_bg_motion.findText(cfg["bg_motion"]) >= 0:
                self.cb_bg_motion.setCurrentText(cfg["bg_motion"])
            self.sw_glow.setChecked(bool(cfg.get("enable_glow", True)))
            self.sl_dim.setValue(int(cfg.get("bg_dim", 20)))
            self.sl_blur.setValue(int(cfg.get("bg_blur", 0)))
            self.sw_vignette.setChecked(bool(cfg.get("enable_vignette", True)))
            self.sw_scrim.setChecked(bool(cfg.get("enable_scrim", True)))
            self.sw_letterbox.setChecked(bool(cfg.get("enable_letterbox", False)))
            self.sw_intro_card.setChecked(bool(cfg.get("enable_intro_card", True)))
            self.sw_kinetic_chorus.setChecked(bool(cfg.get("enable_kinetic_chorus", True)))

            # 僅在「未鎖定排版」或強制重設時，才覆蓋比例、聲浪樣式、字級、元件開關與座標偏移
            if not keep_layout:
                if "aspect_ratio" in cfg and self.cb_aspect.findText(cfg["aspect_ratio"]) >= 0:
                    if self.cb_aspect.currentText() != cfg["aspect_ratio"]:
                        self.cb_aspect.setCurrentText(cfg["aspect_ratio"])
                        aspect_changed = True
                self.cb_wave_style.setCurrentText(cfg["wave_style"])
                if "font_size" in cfg:
                    f_int = parse_font_size_int(cfg["font_size"], 50)
                    labels = [self.cb_font_size.itemText(i) for i in range(self.cb_font_size.count())]
                    matched_f = match_font_size_label(f_int, labels)
                    if self.cb_font_size.findText(matched_f) >= 0:
                        self.cb_font_size.setCurrentText(matched_f)
                if "cd_size_label" in cfg and self.cb_cd_size.findText(cfg["cd_size_label"]) >= 0:
                    self.cb_cd_size.setCurrentText(cfg["cd_size_label"])
                self.sw_cd.setChecked(bool(cfg.get("enable_cd", True)))
                self.sw_wave.setChecked(bool(cfg.get("enable_wave", True)))
                self.sw_pb.setChecked(bool(cfg.get("enable_pb", True)))
                self.cd_offset_x_val = self.cd_offset_y_val = 0
                self.sub_offset_x_val = self.sub_offset_y_val = 0
                self.pb_offset_x_val = self.pb_offset_y_val = 0
                self.wave_offset_y_val = 0
        finally:
            self._suppress_ui_events = False
        if not keep_layout:
            self._sync_offset_combos()
        if aspect_changed:
            v_path = self.ent_visual.text().strip()
            if v_path and os.path.exists(v_path):
                self.load_visual_cache(v_path)
            self._update_res_pill()
        self._refresh_color_swatch()
        self._on_atmo_changed()
        self.cached_cd_key = None
        self._sync_timeline()
        self.update_live_preview()
        if keep_layout:
            self._set_status(f"✨ 已套用「{preset_name}」配色與特效（保留原有比例、聲浪與排版位置）", "#22D3EE")
        else:
            self._set_status(f"✨ 已完整套用風格模板：{preset_name}", "#22D3EE")

    def _parse_offset(self, text: str) -> int:
        return parse_offset_px(text)

    def _format_offset(self, val: int) -> str:
        return format_offset_px(val)

    def _on_offset_ui_changed(self):
        if self._suppress_ui_events:
            return
        self.cd_offset_x_val = self._parse_offset(self.cb_cd_x.currentText())
        self.cd_offset_y_val = self._parse_offset(self.cb_cd_y.currentText())
        self.sub_offset_x_val = self._parse_offset(self.cb_sub_x.currentText())
        self.sub_offset_y_val = self._parse_offset(self.cb_sub_y.currentText())
        self.pb_offset_x_val = self._parse_offset(self.cb_pb_x.currentText())
        self.pb_offset_y_val = self._parse_offset(self.cb_pb_y.currentText())
        self.wave_offset_y_val = self._parse_offset(self.cb_wave_y.currentText())
        self.update_live_preview()

    def _sync_offset_combos(self):
        self._suppress_ui_events = True
        try:
            self.cb_cd_x.setCurrentText(self._format_offset(self.cd_offset_x_val))
            self.cb_cd_y.setCurrentText(self._format_offset(self.cd_offset_y_val))
            self.cb_sub_x.setCurrentText(self._format_offset(self.sub_offset_x_val))
            self.cb_sub_y.setCurrentText(self._format_offset(self.sub_offset_y_val))
            self.cb_pb_x.setCurrentText(self._format_offset(self.pb_offset_x_val))
            self.cb_pb_y.setCurrentText(self._format_offset(self.pb_offset_y_val))
            self.cb_wave_y.setCurrentText(self._format_offset(self.wave_offset_y_val))
        finally:
            self._suppress_ui_events = False

    def reset_all_positions(self):
        self.cd_offset_x_val = self.cd_offset_y_val = 0
        self.sub_offset_x_val = self.sub_offset_y_val = 0
        self.pb_offset_x_val = self.pb_offset_y_val = 0
        self.wave_offset_y_val = 0
        self._sync_offset_combos()
        self.update_live_preview()
        self._set_status("↺ 已重置主片全部元件位置", "#34D399")

    def _on_short_wave_slider_changed(self, val: int):
        self.short_wave_offset_y_val = int(val)
        self.lbl_short_wave_y.setText(f"{val:+d} px" if val != 0 else "0 px")
        if not self._suppress_ui_events and self.preview_mode == "short":
            self.update_live_preview()

    def reset_short_positions(self):
        self.short_cd_offset_x_val = self.short_cd_offset_y_val = 0
        self.short_sub_offset_x_val = self.short_sub_offset_y_val = 0
        self.short_pb_offset_x_val = self.short_pb_offset_y_val = 0
        self.short_wave_offset_y_val = 0
        self.short_cta_offset_x_val = self.short_cta_offset_y_val = 0
        self.short_cta_sub_offset_x_val = self.short_cta_sub_offset_y_val = 0
        self._suppress_ui_events = True
        try:
            self.sl_short_wave_y.setValue(0)
            self.lbl_short_wave_y.setText("0 px")
        finally:
            self._suppress_ui_events = False
        self.update_live_preview()
        self._set_status("↺ 已重置 9:16 直式短片所有元件位置", "#34D399")

    # ==================== 9:16 短片區間與雙重模式切換 ====================
    def _parse_time_str(self, val_str: str) -> float:
        return parse_time_str(val_str)

    def _format_mmss_short(self, sec: float) -> str:
        return format_mmss_short(sec)

    def _get_short_time_range(self, total_dur: float = 0.0) -> Tuple[float, float]:
        s_t = self._parse_time_str(self.ent_short_start.text())
        e_t = self._parse_time_str(self.ent_short_end.text())
        if total_dur > 0:
            s_t = min(max(0.0, s_t), max(0.0, total_dur - 1.0))
            e_t = min(max(s_t + 1.0, e_t), total_dur)
        elif e_t <= s_t:
            e_t = s_t + 30.0
        return round(s_t, 2), round(e_t, 2)

    def _set_short_boundary(self, which: str):
        cur_t = max(0.0, self.preview_time)
        txt = self._format_mmss_short(cur_t)
        if which == "start":
            self.ent_short_start.setText(txt)
            e_t = self._parse_time_str(self.ent_short_end.text())
            if e_t <= cur_t + 1.0:
                new_e = min(self.audio_duration, cur_t + 30.0) if self.audio_duration > 0 else (cur_t + 30.0)
                self.ent_short_end.setText(self._format_mmss_short(new_e))
        else:
            self.ent_short_end.setText(txt)
        self._refresh_dual_short_ui()

    def _set_short_duration_from_start(self, add_sec: int):
        s_t = self._parse_time_str(self.ent_short_start.text())
        e_t = s_t + float(add_sec)
        if self.audio_duration > 0:
            e_t = min(self.audio_duration, e_t)
        self.ent_short_end.setText(self._format_mmss_short(e_t))
        self._refresh_dual_short_ui()

    def _refresh_dual_short_ui(self, *_args, sync_tl: bool = True):
        if self._suppress_ui_events:
            return
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        dur = max(0.0, e_t - s_t)
        subs, _ = self._get_cached_subtitles()
        in_range = sum(1 for (ss, ee, _) in subs if ee > s_t and ss < e_t)
        self.lbl_short_summary.setText(f"切片長度：{dur:.1f} 秒 ｜ 涵蓋 {in_range} 句歌詞")

        if self.sw_dual_short.isChecked():
            src_note = "自訂直版圖影" if self.ent_short_visual.text().strip() else "智慧裁切主背景"
            self.lbl_dual_badge.setText(f"📱 雙重輸出：{self._format_mmss_short(s_t)}~{self._format_mmss_short(e_t)} ({src_note})")
            self.lbl_dual_badge.show()
        else:
            self.lbl_dual_badge.hide()

        if sync_tl:
            self._sync_timeline()

    def _update_res_pill(self):
        aspect = "9:16 直式 (1080x1920)" if self.preview_mode == "short" else self.cb_aspect.currentText()
        W, H = get_canvas_size(aspect)
        self.lbl_res_pill.setText(f"{W} × {H}")

    def set_preview_mode(self, mode: str):
        mode = "short" if mode == "short" else "main"
        self.preview_mode = mode
        if mode == "short":
            sv = self.ent_short_visual.text().strip()
            if sv and os.path.exists(sv):
                self.load_short_visual_cache(sv)
            s_t, e_t = self._get_short_time_range(self.audio_duration)
            if self.audio_duration > 0 and (self.preview_time < s_t or self.preview_time > e_t):
                self.preview_time = s_t
                self._update_timecode(s_t)
                if self.audio_player.is_playing:
                    self.audio_player.play(s_t)
            self.btn_mon_main.setProperty("active", "")
            self.btn_mon_short.setProperty("active", "short")
            self.btn_toggle_short_prev.setText("↩ 切回主片畫布預覽")
            self._set_status(f"📱 9:16 短片預覽模式（起點 {self._format_mmss_short(s_t)}，可直接拖曳元件與綠框拉桿）", "#34D399")
        else:
            self.btn_mon_main.setProperty("active", "main")
            self.btn_mon_short.setProperty("active", "")
            self.btn_toggle_short_prev.setText("👁️ 切換 9:16 預覽 (可獨立拖曳)")
            self._set_status("🖥️ 已切回主片預覽模式", "#22D3EE")

        for b in (self.btn_mon_main, self.btn_mon_short):
            b.style().unpolish(b)
            b.style().polish(b)

        self.cached_bg_treated_key = None
        self.cached_cd_key = None
        self._update_res_pill()
        self._sync_timeline()
        self.update_live_preview()

    # ==================== 畫布直接拖曳元件 & 磁吸對齊 ====================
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
                self.sw_short_cd.isChecked(),
                self.sw_short_wave.isChecked(),
                self.sw_short_pb.isChecked(),
            )
        return (
            self.cb_aspect.currentText(),
            self.cd_offset_x_val,
            self.cd_offset_y_val,
            self.pb_offset_x_val,
            self.pb_offset_y_val,
            self.sub_offset_x_val,
            self.sub_offset_y_val,
            self.wave_offset_y_val,
            self.sw_cd.isChecked(),
            self.sw_wave.isChecked(),
            self.sw_pb.isChecked(),
        )

    def _widget_to_canvas_xy(self, wx: int, wy: int) -> Optional[Tuple[int, int]]:
        rect = self.canvas.get_image_rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return None
        if not rect.contains(wx, wy):
            return None
        aspect = self._get_active_aspect_and_offsets()[0]
        W, H = get_canvas_size(aspect)
        cx = int(round((wx - rect.x()) * W / rect.width()))
        cy = int(round((wy - rect.y()) * H / rect.height()))
        return cx, cy

    def _hit_test(self, cx: int, cy: int) -> Optional[str]:
        if self.last_sub_bbox:
            x1, y1, x2, y2 = self.last_sub_bbox
            if x1 - 16 <= cx <= x2 + 16 and y1 - 14 <= cy <= y2 + 14:
                return "sub"
        if self.last_cd_bbox:
            x1, y1, x2, y2 = self.last_cd_bbox
            if x1 - 12 <= cx <= x2 + 12 and y1 - 12 <= cy <= y2 + 12:
                return "cd"
        if self.last_pb_bbox:
            x1, y1, x2, y2 = self.last_pb_bbox
            if x1 - 12 <= cx <= x2 + 12 and y1 - 16 <= cy <= y2 + 16:
                return "pb"
        if self.last_cta_like_bbox:
            x1, y1, x2, y2 = self.last_cta_like_bbox
            if x1 - 12 <= cx <= x2 + 12 and y1 - 12 <= cy <= y2 + 12:
                return "cta_like"
        if self.last_cta_sub_bbox:
            x1, y1, x2, y2 = self.last_cta_sub_bbox
            if x1 - 12 <= cx <= x2 + 12 and y1 - 12 <= cy <= y2 + 12:
                return "cta_sub"
        if self.last_watermark_bbox:
            x1, y1, x2, y2 = self.last_watermark_bbox
            if x1 - 10 <= cx <= x2 + 10 and y1 - 10 <= cy <= y2 + 10:
                return "watermark"
        if self.last_wave_bbox:
            x1, y1, x2, y2 = self.last_wave_bbox
            if x1 <= cx <= x2 and y1 - 14 <= cy <= y2 + 14:
                return "wave"
        return None

    def _update_canvas_guides(self):
        target = self.dragging_target or self.hover_target
        bbox = None
        label = ""
        color = "#22D3EE"
        if target == "sub" and self.last_sub_bbox:
            bbox, label, color = self.last_sub_bbox, "字幕（拖曳調整）", "#38BDF8"
        elif target == "cd" and self.last_cd_bbox:
            bbox, label, color = self.last_cd_bbox, "黑膠 CD（拖曳調整）", "#A78BFA"
        elif target == "pb" and self.last_pb_bbox:
            bbox, label, color = self.last_pb_bbox, "進度條（拖曳調整）", "#34D399"
        elif target == "cta_like" and self.last_cta_like_bbox:
            bbox, label, color = self.last_cta_like_bbox, "右側按讚引導（拖曳調整）", "#FB7185"
        elif target == "cta_sub" and self.last_cta_sub_bbox:
            bbox, label, color = self.last_cta_sub_bbox, "左下訂閱引導（拖曳調整）", "#F43F5E"
        elif target == "watermark" and self.last_watermark_bbox:
            bbox, label, color = self.last_watermark_bbox, "頻道浮水印（拖曳調整）", "#38BDF8"
        elif target == "wave" and self.last_wave_bbox:
            bbox, label, color = self.last_wave_bbox, "動態聲浪（上下拖曳調整）", "#22D3EE"
        self.canvas.set_guides(
            bbox, label, color, self.snap_guide_v, self.snap_guide_h,
            is_dragging=bool(self.dragging_target),
        )

    def _on_canvas_hover(self, wx: int, wy: int):
        pt = self._widget_to_canvas_xy(wx, wy)
        t = self._hit_test(*pt) if pt else None
        if t != self.hover_target:
            self.hover_target = t
            self.canvas.setCursor(QCursor(Qt.CursorShape.OpenHandCursor if t else Qt.CursorShape.ArrowCursor))
            self._update_canvas_guides()

    def _on_canvas_leave(self):
        if not self.dragging_target:
            self.hover_target = None
            self.canvas.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            self._update_canvas_guides()

    def _on_canvas_drag_start(self, wx: int, wy: int):
        pt = self._widget_to_canvas_xy(wx, wy)
        if not pt:
            return
        hit = self._hit_test(*pt)
        if hit:
            self._pre_drag_snapshot = self._capture_undo_state()
            self.dragging_target = hit
            self.drag_start_canvas = pt
            self.canvas.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
            self._update_canvas_guides()

    def _on_canvas_drag_move(self, wx: int, wy: int):
        if not self.dragging_target:
            return
        pt = self._widget_to_canvas_xy(wx, wy)
        if not pt:
            return
        dx = pt[0] - self.drag_start_canvas[0]
        dy = pt[1] - self.drag_start_canvas[1]
        self.drag_start_canvas = pt

        is_short = self.preview_mode == "short"
        snap_on = self.sw_snap.isChecked()
        self.snap_guide_v = False
        self.snap_guide_h = False

        canvas_aspect = "9:16 直式 (1080x1920)" if is_short else self.cb_aspect.currentText()
        W, H = get_canvas_size(canvas_aspect)
        cd_diam = CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200)

        snap_tol = 16 if snap_on else 3

        def _snap_to_center(cur_offset: int, base_center: int, target_center: int) -> Tuple[int, bool]:
            dist = (base_center + cur_offset) - target_center
            if abs(dist) <= snap_tol:
                return (target_center - base_center if snap_on else cur_offset), True
            return cur_offset, False

        if self.dragging_target == "sub":
            sub_base_y = int(H * (0.61 if H > W else (0.76 if H == W else 0.80)))
            if is_short:
                nx, ny = clamp_element_offset("sub", W, H, self.short_sub_offset_x_val + dx, self.short_sub_offset_y_val + dy, cd_diam)
                nx, self.snap_guide_v = _snap_to_center(nx, W // 2, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, sub_base_y, H // 2)
                self.short_sub_offset_x_val, self.short_sub_offset_y_val = nx, ny
            else:
                nx, ny = clamp_element_offset("sub", W, H, self.sub_offset_x_val + dx, self.sub_offset_y_val + dy, cd_diam)
                nx, self.snap_guide_v = _snap_to_center(nx, W // 2, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, sub_base_y, H // 2)
                self.sub_offset_x_val, self.sub_offset_y_val = nx, ny
                self._sync_offset_combos()
        elif self.dragging_target == "cd":
            b_cd_x, b_cd_y, *_ = get_default_layout_positions(W, H, 0, 0, 0, 0, 0, cd_diameter=cd_diam)
            cd_base_cx = b_cd_x + cd_diam // 2
            cd_base_cy = b_cd_y + cd_diam // 2
            if is_short:
                nx, ny = clamp_element_offset("cd", W, H, self.short_cd_offset_x_val + dx, self.short_cd_offset_y_val + dy, cd_diam)
                nx, self.snap_guide_v = _snap_to_center(nx, cd_base_cx, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, cd_base_cy, H // 2)
                self.short_cd_offset_x_val, self.short_cd_offset_y_val = nx, ny
            else:
                nx, ny = clamp_element_offset("cd", W, H, self.cd_offset_x_val + dx, self.cd_offset_y_val + dy, cd_diam)
                nx, self.snap_guide_v = _snap_to_center(nx, cd_base_cx, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, cd_base_cy, H // 2)
                self.cd_offset_x_val, self.cd_offset_y_val = nx, ny
                self._sync_offset_combos()
        elif self.dragging_target == "pb":
            _, _, b_pb_x1, b_pb_y, b_pb_w, _, _ = get_default_layout_positions(W, H, 0, 0, 0, 0, 0, cd_diameter=cd_diam)
            pb_base_cx = b_pb_x1 + b_pb_w // 2
            if is_short:
                nx, ny = clamp_element_offset("pb", W, H, self.short_pb_offset_x_val + dx, self.short_pb_offset_y_val + dy, cd_diam)
                nx, self.snap_guide_v = _snap_to_center(nx, pb_base_cx, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, b_pb_y, H // 2)
                self.short_pb_offset_x_val, self.short_pb_offset_y_val = nx, ny
            else:
                nx, ny = clamp_element_offset("pb", W, H, self.pb_offset_x_val + dx, self.pb_offset_y_val + dy, cd_diam)
                nx, self.snap_guide_v = _snap_to_center(nx, pb_base_cx, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, b_pb_y, H // 2)
                self.pb_offset_x_val, self.pb_offset_y_val = nx, ny
                self._sync_offset_combos()
        elif self.dragging_target == "cta_like":
            nx, ny = clamp_element_offset(
                "cta_like", W, H, self.short_cta_offset_x_val + dx, self.short_cta_offset_y_val + dy, cd_diam
            )
            like_base_cx = W - int(round(272 * (min(W, H) / 1080.0)))
            like_base_cy = int(round(H * 0.52))
            nx, self.snap_guide_v = _snap_to_center(nx, like_base_cx, W // 2)
            ny, self.snap_guide_h = _snap_to_center(ny, like_base_cy, H // 2)
            if (not self.snap_guide_v) and snap_on and abs(nx) <= 10:
                nx = 0
            self.short_cta_offset_x_val, self.short_cta_offset_y_val = nx, ny
        elif self.dragging_target == "cta_sub":
            nx, ny = clamp_element_offset(
                "cta_sub", W, H, self.short_cta_sub_offset_x_val + dx, self.short_cta_sub_offset_y_val + dy, cd_diam
            )
            sub_cta_base_cx = int(round(W * 0.35))
            sub_cta_base_cy = int(round(H * 0.755))
            nx, self.snap_guide_v = _snap_to_center(nx, sub_cta_base_cx, W // 2)
            ny, self.snap_guide_h = _snap_to_center(ny, sub_cta_base_cy, H // 2)
            if (not self.snap_guide_v) and snap_on and abs(nx) <= 10:
                nx = 0
            self.short_cta_sub_offset_x_val, self.short_cta_sub_offset_y_val = nx, ny
        elif self.dragging_target == "watermark":
            if is_short:
                nx = max(-W, min(W, self.short_watermark_offset_x_val + dx))
                ny = max(-H, min(H, self.short_watermark_offset_y_val + dy))
                self.short_watermark_offset_x_val, self.short_watermark_offset_y_val = int(nx), int(ny)
            else:
                nx = max(-W, min(W, self.watermark_offset_x_val + dx))
                ny = max(-H, min(H, self.watermark_offset_y_val + dy))
                self.watermark_offset_x_val, self.watermark_offset_y_val = int(nx), int(ny)
        elif self.dragging_target == "wave":
            _, _, _, _, _, b_wave_cy, b_wave_bot_y = get_default_layout_positions(W, H, 0, 0, 0, 0, 0, cd_diameter=cd_diam)
            w_key = self._get_effective_wave_style_key(is_short)
            wave_ref_cy = (b_wave_bot_y - 60) if w_key == "bottom_spectrum" else b_wave_cy
            if is_short:
                _, ny = clamp_element_offset("wave", W, H, 0, self.short_wave_offset_y_val + dy, cd_diam)
                ny, self.snap_guide_h = _snap_to_center(ny, wave_ref_cy, H // 2)
                self.short_wave_offset_y_val = max(-650, min(550, ny))
                self._suppress_ui_events = True
                try:
                    self.sl_short_wave_y.setValue(self.short_wave_offset_y_val)
                    v = self.short_wave_offset_y_val
                    self.lbl_short_wave_y.setText(f"{v:+d} px" if v != 0 else "0 px")
                finally:
                    self._suppress_ui_events = False
            else:
                _, ny = clamp_element_offset("wave", W, H, 0, self.wave_offset_y_val + dy, cd_diam)
                ny, self.snap_guide_h = _snap_to_center(ny, wave_ref_cy, H // 2)
                self.wave_offset_y_val = max(-450, min(450, ny))
                self._sync_offset_combos()

        self.update_live_preview()
        self._update_canvas_guides()

    def _on_canvas_drag_stop(self):
        if self.dragging_target and self._pre_drag_snapshot is not None:
            cur_snap = self._capture_undo_state()
            if self.undo_stack._fingerprint(cur_snap) != self.undo_stack._fingerprint(self._pre_drag_snapshot):
                self.undo_stack.push(f"拖曳調整 {self.dragging_target}", self._pre_drag_snapshot)
                self._refresh_undo_buttons()
        self._pre_drag_snapshot = None
        self.dragging_target = None
        self.snap_guide_v = False
        self.snap_guide_h = False
        self.canvas.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
        self._update_canvas_guides()

    # ==================== 頻道浮水印與全域 Undo / Redo ====================
    def _on_watermark_selected(self, path: str):
        self._push_undo_snapshot("更換頻道浮水印")
        self.ent_watermark.setText(path)
        self.sw_watermark.setChecked(True)
        self._watermark_preview_cache_key = None
        self.update_live_preview()

    def _clear_watermark(self):
        self._push_undo_snapshot("清除頻道浮水印")
        self.ent_watermark.clear()
        self.sw_watermark.setChecked(False)
        self._watermark_preview_cache_key = None
        self._watermark_preview_cache_img = None
        self.update_live_preview()

    def _on_watermark_param_changed(self):
        self.lbl_wm_size_val.setText(f"{self.sl_wm_size.value()}%")
        self.lbl_wm_opacity_val.setText(f"{self.sl_wm_opacity.value()}%")
        self._watermark_preview_cache_key = None
        self.update_live_preview()

    def _reset_watermark_offset(self):
        self._push_undo_snapshot("重置浮水印位置")
        if self.preview_mode == "short":
            self.short_watermark_offset_x_val = 0
            self.short_watermark_offset_y_val = 0
        else:
            self.watermark_offset_x_val = 0
            self.watermark_offset_y_val = 0
        self.update_live_preview()

    def _capture_undo_state(self) -> dict:
        return {
            "lyrics_text": self.txt_lyrics.toPlainText(),
            "aligned_lines_cache": list(self.aligned_lines_cache),
            "unmatched_lines": sorted(self.unmatched_lines),
            "supplemented_lines": sorted(self.supplemented_lines),
            "song_title": self.ent_song_title.text(),
            "offsets": {
                "cd_x": self.cd_offset_x_val, "cd_y": self.cd_offset_y_val,
                "pb_x": self.pb_offset_x_val, "pb_y": self.pb_offset_y_val,
                "sub_x": self.sub_offset_x_val, "sub_y": self.sub_offset_y_val,
                "wave_y": self.wave_offset_y_val,
                "wm_x": self.watermark_offset_x_val, "wm_y": self.watermark_offset_y_val,
                "s_cd_x": self.short_cd_offset_x_val, "s_cd_y": self.short_cd_offset_y_val,
                "s_pb_x": self.short_pb_offset_x_val, "s_pb_y": self.short_pb_offset_y_val,
                "s_sub_x": self.short_sub_offset_x_val, "s_sub_y": self.short_sub_offset_y_val,
                "s_wave_y": self.short_wave_offset_y_val,
                "s_cta_x": self.short_cta_offset_x_val, "s_cta_y": self.short_cta_offset_y_val,
                "s_ctas_x": self.short_cta_sub_offset_x_val, "s_ctas_y": self.short_cta_sub_offset_y_val,
                "s_wm_x": self.short_watermark_offset_x_val, "s_wm_y": self.short_watermark_offset_y_val,
            },
            "style": {
                "aspect": self.cb_aspect.currentText(),
                "wave_style": self.cb_wave_style.currentText(),
                "color": self.cb_color.currentText(),
                "font_size": self.cb_font_size.currentText(),
                "sub_effect": self.cb_sub_effect.currentText(),
                "sub_backdrop": self.cb_sub_backdrop.currentText(),
                "bg_motion": self.cb_bg_motion.currentText(),
            "particle_style": self.cb_particle_style.currentText(),
            "storyboard_transition": self.cb_storyboard_transition.currentText(),
                "ending_effect": self.cb_ending_effect.currentText(),
                "bg_dim": self.sl_dim.value(),
                "bg_blur": self.sl_blur.value(),
                "enable_wm": self.sw_watermark.isChecked(),
                "wm_path": self.ent_watermark.text(),
                "wm_size": self.sl_wm_size.value(),
                "wm_opacity": self.sl_wm_opacity.value(),
            },
        }

    def _restore_undo_state(self, snap: dict):
        self._undo_applying = True
        self._suppress_ui_events = True
        try:
            self.ent_song_title.setText(str(snap.get("song_title") or ""))
            self.txt_lyrics.setPlainText(str(snap.get("lyrics_text") or ""))
            self.aligned_lines_cache = list(snap.get("aligned_lines_cache") or [])
            self._apply_unmatched_marks(snap.get("unmatched_lines") or [])
            self._apply_supplemented_marks(snap.get("supplemented_lines") or [])

            off = snap.get("offsets") or {}
            self.cd_offset_x_val = int(off.get("cd_x", 0))
            self.cd_offset_y_val = int(off.get("cd_y", 0))
            self.pb_offset_x_val = int(off.get("pb_x", 0))
            self.pb_offset_y_val = int(off.get("pb_y", 0))
            self.sub_offset_x_val = int(off.get("sub_x", 0))
            self.sub_offset_y_val = int(off.get("sub_y", 0))
            self.wave_offset_y_val = int(off.get("wave_y", 0))
            self.watermark_offset_x_val = int(off.get("wm_x", 0))
            self.watermark_offset_y_val = int(off.get("wm_y", 0))
            self.short_cd_offset_x_val = int(off.get("s_cd_x", 0))
            self.short_cd_offset_y_val = int(off.get("s_cd_y", 0))
            self.short_pb_offset_x_val = int(off.get("s_pb_x", 0))
            self.short_pb_offset_y_val = int(off.get("s_pb_y", 0))
            self.short_sub_offset_x_val = int(off.get("s_sub_x", 0))
            self.short_sub_offset_y_val = int(off.get("s_sub_y", 0))
            self.short_wave_offset_y_val = int(off.get("s_wave_y", 0))
            self.short_cta_offset_x_val = int(off.get("s_cta_x", 0))
            self.short_cta_offset_y_val = int(off.get("s_cta_y", 0))
            self.short_cta_sub_offset_x_val = int(off.get("s_ctas_x", 0))
            self.short_cta_sub_offset_y_val = int(off.get("s_ctas_y", 0))
            self.short_watermark_offset_x_val = int(off.get("s_wm_x", 0))
            self.short_watermark_offset_y_val = int(off.get("s_wm_y", 0))
            self._sync_offset_combos()

            st = snap.get("style") or {}
            for cb, k in (
                (self.cb_aspect, "aspect"),
                (self.cb_wave_style, "wave_style"),
                (self.cb_color, "color"),
                (self.cb_font_size, "font_size"),
                (self.cb_sub_effect, "sub_effect"),
                (self.cb_sub_backdrop, "sub_backdrop"),
                (self.cb_bg_motion, "bg_motion"),
                (self.cb_ending_effect, "ending_effect"),
            ):
                if k in st and cb.findText(str(st[k])) >= 0:
                    cb.setCurrentText(str(st[k]))
            if "bg_dim" in st:
                self.sl_dim.setValue(int(st["bg_dim"]))
                self.lbl_dim_val.setText(f"{self.sl_dim.value()}%")
            if "bg_blur" in st:
                self.sl_blur.setValue(int(st["bg_blur"]))
                self.lbl_blur_val.setText(f"{self.sl_blur.value()} px")
            if "enable_wm" in st:
                self.sw_watermark.setChecked(bool(st["enable_wm"]))
            if "wm_path" in st:
                self.ent_watermark.setText(str(st["wm_path"] or ""))
            if "wm_size" in st:
                self.sl_wm_size.setValue(int(st["wm_size"]))
                self.lbl_wm_size_val.setText(f"{self.sl_wm_size.value()}%")
            if "wm_opacity" in st:
                self.sl_wm_opacity.setValue(int(st["wm_opacity"]))
                self.lbl_wm_opacity_val.setText(f"{self.sl_wm_opacity.value()}%")
            self._watermark_preview_cache_key = None
        finally:
            self._suppress_ui_events = False
            self._undo_applying = False
        self._cached_subs_text = None
        self.preview_sub_cache.clear()
        self._sync_timeline()
        self.update_live_preview()

    def _push_undo_snapshot(self, label: str = "編輯"):
        if self._undo_applying or self._suppress_ui_events:
            return
        self.undo_stack.push(label, self._capture_undo_state())
        self._refresh_undo_buttons()

    def _refresh_undo_buttons(self):
        if hasattr(self, "btn_undo"):
            self.btn_undo.setEnabled(self.undo_stack.can_undo)
            tip_u = f"復原：{self.undo_stack.undo_label} (Ctrl+Z)" if self.undo_stack.can_undo else "復原上一步 (Ctrl+Z)"
            self.btn_undo.setToolTip(tip_u)
        if hasattr(self, "btn_redo"):
            self.btn_redo.setEnabled(self.undo_stack.can_redo)
            tip_r = f"重做：{self.undo_stack.redo_label} (Ctrl+Y)" if self.undo_stack.can_redo else "重做下一步 (Ctrl+Y)"
            self.btn_redo.setToolTip(tip_r)

    def perform_undo(self):
        res = self.undo_stack.undo(self._capture_undo_state())
        if not res:
            return
        label, prev_state = res
        self._restore_undo_state(prev_state)
        self._refresh_undo_buttons()
        self._set_status(f"↶ 已復原：{label}", "#38BDF8")

    def perform_redo(self):
        res = self.undo_stack.redo(self._capture_undo_state())
        if not res:
            return
        label, next_state = res
        self._restore_undo_state(next_state)
        self._refresh_undo_buttons()
        self._set_status(f"↷ 已重做：{label}", "#38BDF8")

    # ==================== Phase 3：多專案庫 / 批次佇列渲染 / 逐字時間軸微調 ====================
    def _build_session_snapshot_dict(self) -> dict:
        return {
            "audio_path": self.ent_audio.text().strip(),
            "visual_path": self.ent_visual.text().strip(),
            "cd_cover_path": self.ent_cd_cover.text().strip(),
            "song_title": self.ent_song_title.text().strip(),
            "lyrics_text": self.txt_lyrics.toPlainText(),
            "aligned_lines_cache": list(self.aligned_lines_cache),
            "unmatched_lines": sorted(self.unmatched_lines),
            "supplemented_lines": sorted(self.supplemented_lines),
            "storyboard_paths": list(self.storyboard_paths),
            "storyboard_items": [dict(it) for it in self.storyboard_items],
        }

    def _enqueue_current_workspace_job(self) -> Optional[dict]:
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        if not a_path or not os.path.exists(a_path) or not v_path or not os.path.exists(v_path):
            QMessageBox.warning(self, "素材不完整", "請先選擇有效的音樂與背景素材後再加入批次佇列。")
            return None
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        s_title = self.ent_song_title.text().strip() or "MV_Rendered"
        clean_title = self._clean_filename(s_title)
        style_cfg = self._collect_render_style_cfg()
        subs, _ = self._get_cached_subtitles()
        short_job = None
        if self.sw_dual_short.isChecked():
            spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short")
            short_job = {
                "visual_path": spec["visual_path"],
                "output_path": spec["output_path"],
                "style_cfg": self._build_short_style_cfg(style_cfg, spec),
                "start_sec": spec["start_sec"],
                "end_sec": spec["end_sec"],
            }
        return self.batch_queue.add_job(
            title=s_title,
            audio_path=a_path,
            visual_path=v_path,
            cd_cover_path=self.ent_cd_cover.text().strip(),
            lyrics_text=self.txt_lyrics.toPlainText(),
            output_path=os.path.join(out_dir, f"{clean_title}_rendered.mp4"),
            style_cfg=style_cfg,
            subtitles=list(subs),
            short_job=short_job,
        )

    def _enqueue_project_doc(self, doc: dict):
        sess = doc.get("session") or {}
        proj_cfg = doc.get("settings") or {}
        a_path = str(sess.get("audio_path") or "").strip()
        v_path = str(sess.get("visual_path") or "").strip()
        if not a_path or not os.path.exists(a_path) or not v_path or not os.path.exists(v_path):
            QMessageBox.warning(self, "專案素材遺失", f"專案「{doc.get('name', '')}」的音樂或背景檔已不存在。")
            return
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        s_title = str(sess.get("song_title") or doc.get("name") or "MV_Rendered").strip()
        clean_title = self._clean_filename(s_title)
        base_cfg = self._collect_render_style_cfg()
        base_cfg["aligned_lines_cache"] = list(sess.get("aligned_lines_cache") or [])
        base_cfg["storyboard_paths"] = list(sess.get("storyboard_paths") or [])
        base_cfg["storyboard_items"] = list(sess.get("storyboard_items") or [])
        lrc_txt = str(sess.get("lyrics_text") or "")
        subs = parse_lyrics_with_cache(lrc_txt, base_cfg["aligned_lines_cache"])

        # 若專案原本啟用 9:16 雙重輸出，加入批次佇列時同步帶入 9:16 短片任務
        short_job = None
        if bool(proj_cfg.get("enable_dual_short", self.sw_dual_short.isChecked())):
            sv = str(proj_cfg.get("short_visual_path") or "").strip()
            eff_sv = sv if (sv and os.path.exists(sv)) else v_path
            spec = self._build_short_job_spec(eff_sv, out_dir, clean_title, suffix="short")
            s_str = str(proj_cfg.get("short_start_str") or "").strip()
            e_str = str(proj_cfg.get("short_end_str") or "").strip()
            ps = self._parse_mmss_to_sec(s_str)
            pe = self._parse_mmss_to_sec(e_str)
            if ps is not None and pe is not None and pe > ps + 1.0:
                spec["start_sec"] = ps
                spec["end_sec"] = pe
                tag = f"{int(ps//60):02d}m{int(ps%60):02d}s-{int(pe//60):02d}m{int(pe%60):02d}s"
                spec["output_path"] = os.path.join(out_dir, f"{clean_title}_short_{tag}.mp4")
            short_job = {
                "visual_path": spec["visual_path"],
                "output_path": spec["output_path"],
                "style_cfg": self._build_short_style_cfg(base_cfg, spec),
                "start_sec": spec["start_sec"],
                "end_sec": spec["end_sec"],
            }

        self.batch_queue.add_job(
            title=s_title,
            audio_path=a_path,
            visual_path=v_path,
            cd_cover_path=str(sess.get("cd_cover_path") or ""),
            lyrics_text=lrc_txt,
            output_path=os.path.join(out_dir, f"{clean_title}_rendered.mp4"),
            style_cfg=base_cfg,
            subtitles=list(subs),
            short_job=short_job,
        )

    def open_project_manager_dialog(self):
        def _save_cur(name: str):
            return self.project_library.save_project(
                name=name,
                session_payload=self._build_session_snapshot_dict(),
                settings_payload=normalize_config_for_save(self._collect_settings_dict()),
            )

        def _load_proj(doc: dict):
            self._push_undo_snapshot(f"載入專案：{doc.get('name', '')}")
            if doc.get("settings"):
                self._apply_settings_dict(doc["settings"])
            if doc.get("session"):
                self.load_session_state(preloaded=doc["session"])
            self._set_status(f"📁 已載入專案：{doc.get('name', '')}", "#34D399")

        dlg = ProjectManagerDialog(
            library=self.project_library,
            current_title=self.ent_song_title.text().strip(),
            on_save_current=_save_cur,
            on_load_project=_load_proj,
            on_enqueue_project=self._enqueue_project_doc,
            parent=self,
        )
        dlg.exec()

    def open_batch_queue_dialog(self):
        if self.is_rendering or self.is_aligning:
            QMessageBox.warning(self, "任務進行中", "主視窗目前正在渲染或 AI 對齊中，請等待完成或取消後再開啟批次佇列。")
            return
        dlg = BatchQueueDialog(
            queue=self.batch_queue,
            render_fn=render_mv_video,
            on_add_current=self._enqueue_current_workspace_job,
            parent=self,
        )
        dlg.exec()

    def open_word_timing_editor(self):
        if not any(it.get("words") for it in (self.aligned_lines_cache or [])):
            QMessageBox.information(self, "尚無逐字時間軸", "請先執行「✨ AI 對齊歌詞」產生逐字時間戳後，再開啟逐字微調視窗。")
            return
        dlg = WordTimingEditorDialog(
            aligned_lines=self.aligned_lines_cache,
            preview_cb=lambda s, e: self._play_preview_snippet(s, e),
            parent=self,
        )
        if dlg.exec() == WordTimingEditorDialog.DialogCode.Accepted and dlg.updated_lines is not None:
            self._push_undo_snapshot("逐字時間軸微調")
            by_key = {(round(float(x["start"]), 2), x["text"]): x["words"] for x in dlg.updated_lines}
            for it in self.aligned_lines_cache:
                k = (round(float(it.get("start", 0.0)), 2), str(it.get("text") or ""))
                if k in by_key:
                    it["words"] = by_key[k]
            self._cached_subs_text = None
            self.preview_sub_cache.clear()
            self.save_session_state()
            self.update_live_preview()
            self._set_status("🔤 已套用卡拉 OK 逐字時間軸微調", "#34D399")

    def check_for_updates_action(self):
        self._set_status("🔄 正在檢查 GitHub 最新版本...", "#38BDF8")

        def _worker():
            res = check_github_update(APP_VERSION)
            QTimer.singleShot(0, lambda r=res: self._on_update_check_done(r))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_check_done(self, res: dict):
        msg = str(res.get("message") or "")
        self._set_status(msg, "#34D399" if res.get("ok") else "#FB7185")
        if res.get("has_update"):
            ans = QMessageBox.question(
                self,
                "發現新版本",
                f"{msg}\n\n是否開啟瀏覽器前往 GitHub 下載頁面？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                import webbrowser
                webbrowser.open(res.get("url") or "")
        else:
            QMessageBox.information(self, "檢查更新", msg)

    # ==================== 即時影音預覽渲染引擎 (25fps 零幽靈字幕) ====================
    def _build_word_timing_map(self, cache_list) -> Dict:
        return build_word_timing_map(cache_list)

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
        raw_txt = self.txt_lyrics.toPlainText().strip()
        cache_id = id(self.aligned_lines_cache)
        if raw_txt != self._cached_subs_text or cache_id != self._cached_subs_cache_id:
            subs = self.parse_lyrics_text(raw_txt)
            self._cached_subs = subs
            # 建立附行號的色塊陣列供底部時間軸顯示
            with_ln = []
            if HAS_ALIGNER and raw_txt:
                lines = self.txt_lyrics.toPlainText().splitlines()
                line_entries = []
                for idx_l, ln in enumerate(lines, start=1):
                    ts = lyrics_aligner.extract_line_timestamp(ln)
                    if ts is not None:
                        line_entries.append((round(ts, 2), self._strip_line_timestamp(ln), idx_l))
                used_idx = set()
                for s_sec, e_sec, ly_txt in subs:
                    matched_ln = 1
                    # 先以「時間＋文字」精準配對，避免亂序或紅字行對應錯行號！
                    found = False
                    for j, (lts, ltxt, lno) in enumerate(line_entries):
                        if j not in used_idx and abs(lts - round(s_sec, 2)) <= 0.06 and ltxt == ly_txt.strip():
                            matched_ln = lno
                            used_idx.add(j)
                            found = True
                            break
                    if not found:
                        for j, (lts, _, lno) in enumerate(line_entries):
                            if j not in used_idx and abs(lts - round(s_sec, 2)) <= 0.06:
                                matched_ln = lno
                                used_idx.add(j)
                                break
                    with_ln.append((s_sec, e_sec, ly_txt, matched_ln))
            else:
                with_ln = [(s, e, t, i + 1) for i, (s, e, t) in enumerate(subs)]
            self._cached_subs_with_ln = with_ln
            self._cached_word_map = self._build_word_timing_map(self.aligned_lines_cache)
            self._cached_subs_text = raw_txt
            self._cached_subs_cache_id = cache_id
        return self._cached_subs, self._cached_word_map

    def _get_preview_video_frame(self, video_path: str, t: float, PW: int, PH: int):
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
                arr = self._preview_vid_clip.get_frame(t_bg)
                raw = Image.fromarray(arr).convert("RGBA")
                self._preview_vid_frame_rgba = cover_resize(raw, PW, PH, resample=Image.BILINEAR)
                self._preview_vid_last_bucket = bucket
            return self._preview_vid_frame_rgba
        except Exception:
            return None

    def _get_preview_cd_assets(self, disc_diameter: int, accent_rgb):
        cd_src = self.ent_cd_cover.text().strip() or self.ent_visual.text().strip()
        key = (cd_src, disc_diameter, accent_rgb)
        if self.cached_cd_key == key and self.cached_cd_assets is not None:
            return self.cached_cd_assets
        cover_img = None
        try:
            if self.ent_cd_cover.text().strip() and os.path.exists(self.ent_cd_cover.text().strip()):
                cover_img = Image.open(self.ent_cd_cover.text().strip()).convert("RGBA")
            elif self.cached_bg_raw is not None:
                cover_img = self.cached_bg_raw
        except Exception:
            cover_img = None
        self.cached_cd_assets = build_vinyl_cd_assets(cover_img, disc_diameter=disc_diameter, accent_rgb=accent_rgb)
        self.cached_cd_key = key
        return self.cached_cd_assets

    def _compute_preview_spectrum(self, t: float, num_bars: int = 72):
        """計算即時預覽的音訊頻譜與峰值（未載入音訊時回傳動態示範波形）。"""
        if self.cached_audio_data is not None and len(self.cached_audio_data) > 2048:
            f_idx = int(t * self.cached_sr)
            chunk = self.cached_audio_data[f_idx : f_idx + 2048]
            target_h = compute_log_spectrum(chunk, self.cached_sr, num_bars, scale=1.0)
            if self.audio_player.is_playing:
                return self.preview_peak_tracker.update(target_h, gravity=0.95)
            return target_h, np.clip(target_h + 6.0, 0.0, 100.0)

        xs = np.linspace(0.0, np.pi * 4.0, num_bars)
        env_demo = np.sin(np.linspace(0.08, np.pi - 0.08, num_bars)) ** 0.7
        wave_demo = (
            38.0
            + 28.0 * np.abs(np.sin(xs * 1.15 + t * 2.2))
            + 22.0 * np.abs(np.cos(xs * 2.7 - t * 1.4))
        ) * env_demo
        cur_h = np.clip(wave_demo, 6.0, 96.0).astype(np.float32)
        cur_p = np.clip(cur_h + 10.0, 0.0, 102.0).astype(np.float32)
        return cur_h, cur_p

    def _render_preview_background(
        self,
        is_short_prev: bool,
        t: float,
        PW: int,
        PH: int,
        r_scale: float,
        blur_val: int,
        bass_energy: float,
        c_primary: Tuple[int, int, int],
        beat_pulse: float = 0.0,
        is_chorus: bool = False,
    ) -> Image.Image:
        """取得即時預覽背景幀（影片自動略過圖片動態，靜態圖片支援多圖故事板跨段落平滑轉場與副歌律動）。"""
        active_vid_path = None
        if is_short_prev:
            sv = self.ent_short_visual.text().strip()
            if sv and os.path.exists(sv) and sv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                active_vid_path = sv
        if active_vid_path is None:
            mv = self.ent_visual.text().strip()
            if mv and os.path.exists(mv) and mv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                if not (is_short_prev and self.cached_short_bg_raw is not None):
                    active_vid_path = mv

        vid_rgba = self._get_preview_video_frame(active_vid_path, t, PW, PH) if active_vid_path else None
        if vid_rgba is not None:
            blur_scaled = max(0, int(round(blur_val * r_scale)))
            return apply_background_treatment(vid_rgba, blur_radius=blur_scaled, atmosphere_overlay=self.cached_atmo_overlay)

        bg_motion_key = normalize_bg_motion_key(self.cb_bg_motion.currentText())
        is_static_only = is_bg_motion_static(bg_motion_key)
        blur_scaled = max(0, int(round(blur_val * r_scale)))

        # 若主畫面已啟用多鏡位分鏡故事板（圖片與短片混剪 >= 2 鏡），即時預覽同步展示平滑 Crossfade 切換！
        if (not is_short_prev) and len(self.cached_storyboard_raws) >= 2 and self.storyboard_schedule:
            all_raws = self.cached_storyboard_raws
            sb_key = (PW, PH, tuple(id(im) for im in all_raws), blur_val, is_static_only)
            if self.cached_storyboard_key != sb_key or len(self.cached_storyboard_treated) != len(all_raws):
                treated_list = []
                for src in all_raws:
                    if is_static_only:
                        bf = cover_resize(src, PW, PH, resample=Image.BILINEAR)
                        treated_list.append(apply_background_treatment(bf, blur_radius=blur_scaled, atmosphere_overlay=None))
                    else:
                        treated_list.append(prepare_animated_bg_base(src, PW, PH, blur_radius=blur_scaled, overscan=1.14))
                self.cached_storyboard_treated = treated_list
                self.cached_storyboard_key = sb_key

            idx_a, idx_b, blend_a = sample_storyboard_blend(self.storyboard_schedule, t, crossfade_sec=0.95)
            img = render_animated_bg_frame(
                overscan_bg=self.cached_storyboard_treated[idx_a % len(self.cached_storyboard_treated)],
                W=PW, H=PH, t=t, motion_style=bg_motion_key,
                atmosphere_overlay=self.cached_atmo_overlay, bass_energy=bass_energy,
                accent_rgb=c_primary, beat_pulse=beat_pulse, is_chorus=is_chorus,
            )
            if idx_b is not None and blend_a > 0.01:
                img_b = render_animated_bg_frame(
                    overscan_bg=self.cached_storyboard_treated[idx_b % len(self.cached_storyboard_treated)],
                    W=PW, H=PH, t=t, motion_style=bg_motion_key,
                    atmosphere_overlay=self.cached_atmo_overlay, bass_energy=bass_energy,
                    accent_rgb=c_primary, beat_pulse=beat_pulse, is_chorus=is_chorus,
                )
                img = blend_storyboard_frames(
                    img, img_b, blend_a,
                    transition=normalize_storyboard_transition_key(self.cb_storyboard_transition.currentText()),
                )
            return img

        bg_source = None
        bg_id = "default"
        if is_short_prev and self.cached_short_bg_raw is not None:
            bg_source = self.cached_short_bg_raw
            bg_id = f"short_{id(self.cached_short_bg_raw)}"
        elif self.cached_bg_raw is not None:
            bg_source = self.cached_bg_raw
            bg_id = f"main_{id(self.cached_bg_raw)}"

        treated_key = (PW, PH, bg_id, blur_val, is_static_only)
        if self.cached_bg_treated_key != treated_key or self.cached_bg_treated_prev is None:
            if bg_source is not None:
                raw_src = bg_source
            else:
                if self.cached_default_bg is None or self.cached_default_bg_size != (PW, PH):
                    self.cached_default_bg = create_default_studio_backdrop(PW, PH)
                    self.cached_default_bg_size = (PW, PH)
                raw_src = self.cached_default_bg
            if is_static_only:
                base_fit = cover_resize(raw_src, PW, PH, resample=Image.BILINEAR)
                self.cached_bg_treated_prev = apply_background_treatment(base_fit, blur_radius=blur_scaled, atmosphere_overlay=None)
            else:
                self.cached_bg_treated_prev = prepare_animated_bg_base(raw_src, PW, PH, blur_radius=blur_scaled, overscan=1.14)
            self.cached_bg_treated_key = treated_key

        return render_animated_bg_frame(
            overscan_bg=self.cached_bg_treated_prev,
            W=PW,
            H=PH,
            t=t,
            motion_style=bg_motion_key,
            atmosphere_overlay=self.cached_atmo_overlay,
            bass_energy=bass_energy,
            accent_rgb=c_primary,
            beat_pulse=beat_pulse,
            is_chorus=is_chorus,
        )

    def _draw_preview_overlays(
        self,
        overlay: Image.Image,
        W: int,
        H: int,
        PW: int,
        PH: int,
        r_scale: float,
        t: float,
        is_short_prev: bool,
        color_key: str,
        c_primary: Tuple[int, int, int],
        c_glow: Tuple[int, int, int],
        current_heights: np.ndarray,
        current_peaks: np.ndarray,
        offsets: Tuple[int, int, int, int, int, int, int],
        flags: Tuple[bool, bool, bool],
        is_chorus: bool = False,
        beat_pulse: float = 0.0,
    ) -> None:
        """在透明圖層繪製寬銀幕黑邊、聲浪、旋轉 CD、進度條、開場標題卡與即時字幕，並更新拖曳命中框。"""
        off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_sub_x, off_sub_y, off_wave_y = offsets
        use_cd, use_wave, use_pb = flags

        if (not is_short_prev) and hasattr(self, "sw_letterbox") and self.sw_letterbox.isChecked():
            draw_cinema_letterbox_on_overlay(overlay, PW, PH, accent_rgb=c_primary)

        cd_diam_full = CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200)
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
            w_key = self._get_effective_wave_style_key(is_short_prev)
            draw_waveform_on_overlay(
                overlay=overlay,
                W=PW,
                H=PH,
                heights=current_heights,
                wave_style=w_key,
                color_label=color_key,
                cd_center_x=cd_x + cd_diam_s // 2,
                cd_center_y=cd_y + cd_diam_s // 2,
                cd_diameter=cd_diam_s,
                enable_cd=use_cd,
                wave_cy=wave_cy,
                wave_bot_y=wave_bot_y,
                peaks=current_peaks,
            )
            if w_key == "circular_cd":
                self.last_wave_bbox = None
            elif w_key == "bottom_spectrum":
                self.last_wave_bbox = (int(W * 0.05), max(0, wave_bot_y_f - 150), int(W * 0.95), min(H, wave_bot_y_f + 26))
            else:
                self.last_wave_bbox = (int(W * 0.05), max(0, wave_cy_f - 90), int(W * 0.95), min(H, wave_cy_f + 90))
        else:
            self.last_wave_bbox = None

        if use_cd:
            cd_assets = self._get_preview_cd_assets(cd_diam_s, c_primary)
            s_title = self.ent_song_title.text().strip() or "Dreamer Studio"
            f_title = self._get_cached_font(self.ent_font.text().strip(), max(11, int(round(26 * r_scale))))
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
                color_label=color_key,
                font_time=font_time,
            )
            self.last_pb_bbox = tuple(int(round(v / r_scale)) for v in pb_bbox_s)
        else:
            self.last_pb_bbox = None

        subtitles, word_map = self._get_cached_subtitles()
        f_sz_txt = self.cb_short_fsize.currentText() if is_short_prev else self.cb_font_size.currentText()
        f_size_full = parse_font_size_int(f_sz_txt, 50)
        f_size_s = max(13, int(round(f_size_full * r_scale)))
        font_main = self._get_cached_font(self.ent_font.text().strip(), f_size_s)
        font_sub = self._get_cached_font(self.ent_font.text().strip(), max(10, int(round(f_size_s * 0.62))))
        font_prev = self._get_cached_font(self.ent_font.text().strip(), max(10, int(round(f_size_s * 0.72))))
        bd_key = normalize_sub_backdrop_key(
            self.cb_short_backdrop.currentText() if is_short_prev else self.cb_sub_backdrop.currentText()
        )
        eff_key = normalize_subtitle_effect_key(self.cb_sub_effect.currentText())

        # 播放中、或已有字幕且時間已離開 0 秒起點時，100% 依真實時間軸顯示（零幽靈字幕！）
        show_sub_fallback = (not self.audio_player.is_playing) and (not subtitles or t < 0.05)

        if hasattr(self, "sw_intro_card") and self.sw_intro_card.isChecked():
            t_intro = t if t > 0.05 else 1.5
            if t <= 4.3:
                draw_intro_title_card_on_overlay(
                    overlay=overlay,
                    W=PW,
                    H=PH,
                    t=t_intro,
                    song_title=self.ent_song_title.text().strip() or "Dreamer Studio",
                    font_title=font_main,
                    font_sub=font_sub,
                    accent_rgb=c_primary,
                    glow_rgb=c_glow,
                )

        kinetic_on = hasattr(self, "sw_kinetic_chorus") and self.sw_kinetic_chorus.isChecked()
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
            subtitle_effect=eff_key,
            enable_glow=self.sw_glow.isChecked(),
            accent_rgb=c_primary,
            sub_offset_x=int(round(off_sub_x * r_scale)),
            sub_offset_y=int(round(off_sub_y * r_scale)),
            cache=self.preview_sub_cache,
            is_live_preview=show_sub_fallback,
            sub_backdrop=bd_key,
            glow_rgb_override=c_glow,
            is_chorus=(is_chorus and kinetic_on),
            beat_pulse=(beat_pulse if kinetic_on else 0.0),
        )
        self.last_sub_bbox = tuple(int(round(v / r_scale)) for v in sub_bbox_s) if sub_bbox_s else None

        # 9:16 直式右側「訂閱／按讚」動態引導（暫停預覽時一律顯示以便拖曳排版；播放時依實際時機平滑滑入）
        if H > W and hasattr(self, "sw_short_cta") and self.sw_short_cta.isChecked():
            if is_short_prev:
                s_rng, e_rng = self._get_short_time_range(self.audio_duration)
                cta_t = max(0.0, t - s_rng)
                cta_dur = max(1.0, e_rng - s_rng)
            else:
                cta_t = t
                cta_dur = self.audio_duration if self.audio_duration > 0 else 30.0
            font_cta = self._get_cached_font(self.ent_font.text().strip(), max(11, int(round(28 * r_scale))))
            cta_bboxes_s = draw_short_cta_on_overlay(
                overlay=overlay,
                W=PW,
                H=PH,
                t=cta_t,
                duration=cta_dur,
                font_cta=font_cta,
                cta_style=normalize_short_cta_style_key(self.cb_short_cta_style.currentText()),
                cta_timing=normalize_short_cta_timing_key(self.cb_short_cta_timing.currentText()),
                accent_rgb=c_primary,
                glow_rgb=c_glow,
                offset_x=int(round(self.short_cta_offset_x_val * r_scale)),
                offset_y=int(round(self.short_cta_offset_y_val * r_scale)),
                sub_offset_x=int(round(self.short_cta_sub_offset_x_val * r_scale)),
                sub_offset_y=int(round(self.short_cta_sub_offset_y_val * r_scale)),
                beat_pulse=beat_pulse,
                is_live_preview=(not self.audio_player.is_playing),
            )
            if cta_bboxes_s:
                self.last_cta_like_bbox = tuple(int(round(v / r_scale)) for v in cta_bboxes_s["like"])
                self.last_cta_sub_bbox = tuple(int(round(v / r_scale)) for v in cta_bboxes_s["sub"])
            else:
                self.last_cta_like_bbox = None
                self.last_cta_sub_bbox = None
        else:
            self.last_cta_like_bbox = None
            self.last_cta_sub_bbox = None

        # 頻道 Logo / 浮水印（16:9 與 9:16 各自獨立可拖曳）
        wm_path = self.ent_watermark.text().strip() if hasattr(self, "ent_watermark") else ""
        if hasattr(self, "sw_watermark") and self.sw_watermark.isChecked() and wm_path and os.path.isfile(wm_path):
            wm_pct = self.sl_wm_size.value()
            wm_op = self.sl_wm_opacity.value()
            wm_tw = max(24, int(round(min(PW, PH) * (wm_pct / 100.0))))
            wm_key = (wm_path, wm_tw, wm_op)
            if self._watermark_preview_cache_key != wm_key:
                self._watermark_preview_cache_img = prepare_watermark_asset(wm_path, target_width=wm_tw, opacity_pct=wm_op)
                self._watermark_preview_cache_key = wm_key
            wm_ox = int(round((self.short_watermark_offset_x_val if is_short_prev else self.watermark_offset_x_val) * r_scale))
            wm_oy = int(round((self.short_watermark_offset_y_val if is_short_prev else self.watermark_offset_y_val) * r_scale))
            wm_bbox_s = draw_watermark_on_overlay(
                overlay=overlay, W=PW, H=PH, watermark_img=self._watermark_preview_cache_img,
                offset_x=wm_ox, offset_y=wm_oy,
            )
            self.last_watermark_bbox = tuple(int(round(v / r_scale)) for v in wm_bbox_s) if wm_bbox_s else None
        else:
            self.last_watermark_bbox = None

    def update_live_preview(self):
        try:
            (
                aspect_str,
                off_cd_x,
                off_cd_y,
                off_pb_x,
                off_pb_y,
                off_sub_x,
                off_sub_y,
                off_wave_y,
                use_cd,
                use_wave,
                use_pb,
            ) = self._get_active_aspect_and_offsets()
            is_short_prev = self.preview_mode == "short"
            W, H = get_canvas_size(normalize_aspect_key(aspect_str))

            box_w = max(460, self.canvas.width() - 20)
            box_h = max(270, self.canvas.height() - 20)
            r_scale = min(0.55, max(min(box_w / W, box_h / H), 0.36))
            PW = max(160, int(round(W * r_scale)))
            PH = max(160, int(round(H * r_scale)))

            t = float(self.preview_time)
            dim_val = self.sl_dim.value()
            blur_val = self.sl_blur.value()
            vig_on = self.sw_vignette.isChecked()
            scrim_on = self.sw_scrim.isChecked()
            color_key = normalize_color_key(self.cb_color.currentText())
            c_primary, _, c_glow = get_theme_colors(color_key)

            atmo_key = (PW, PH, dim_val, vig_on, scrim_on)
            if self.cached_atmo_key != atmo_key or self.cached_atmo_overlay is None:
                self.cached_atmo_overlay = build_atmosphere_overlay(PW, PH, bg_dim_pct=dim_val, enable_vignette=vig_on, enable_scrim=scrim_on)
                self.cached_atmo_key = atmo_key

            beat_pulse, is_chorus = sample_rhythm_at(self.rhythm_data, t)
            current_heights, current_peaks = self._compute_preview_spectrum(t, num_bars=72)
            if is_chorus:
                current_heights = np.clip(current_heights * (1.16 + 0.06 * beat_pulse), 0.0, 100.0)
                current_peaks = np.clip(current_peaks * 1.12, 0.0, 102.0)
            bass_energy = float(np.mean(current_heights[:9]))

            img = self._render_preview_background(
                is_short_prev, t, PW, PH, r_scale, blur_val, bass_energy, c_primary,
                beat_pulse=beat_pulse, is_chorus=is_chorus,
            )
            overlay = Image.new("RGBA", (PW, PH), (0, 0, 0, 0))
            if hasattr(self, "cb_particle_style"):
                p_key = normalize_particle_style_key(self.cb_particle_style.currentText())
                if p_key != "none":
                    draw_beat_particles_on_overlay(
                        overlay=overlay, W=PW, H=PH, t=t, particle_style=p_key,
                        accent_rgb=c_primary, glow_rgb=c_glow, beat_pulse=beat_pulse, is_chorus=is_chorus,
                    )
            self._draw_preview_overlays(
                overlay=overlay,
                W=W,
                H=H,
                PW=PW,
                PH=PH,
                r_scale=r_scale,
                t=t,
                is_short_prev=is_short_prev,
                color_key=color_key,
                c_primary=c_primary,
                c_glow=c_glow,
                current_heights=current_heights,
                current_peaks=current_peaks,
                offsets=(off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_sub_x, off_sub_y, off_wave_y),
                flags=(use_cd, use_wave, use_pb),
                is_chorus=is_chorus,
                beat_pulse=beat_pulse,
            )

            composed = Image.alpha_composite(img, overlay).convert("RGB")
            # 若時間遊標進入最後 0.45s / 0.60s，即時預覽真實 CRT 電視關機／中心漩渦坍縮動畫！
            if hasattr(self, "cb_ending_effect"):
                end_fx_key = normalize_ending_effect_key(self.cb_ending_effect.currentText())
                end_fx_dur = get_ending_effect_duration(end_fx_key)
                if end_fx_dur > 0.0:
                    if is_short_prev:
                        _, clip_end = self._get_short_time_range(self.audio_duration)
                    else:
                        clip_end = float(self.audio_duration)
                    if clip_end > end_fx_dur and t >= (clip_end - end_fx_dur):
                        fx_arr = apply_ending_effect_to_frame(
                            np.array(composed), t=t, effect_start=(clip_end - end_fx_dur), ending_effect=end_fx_key
                        )
                        composed = Image.fromarray(fx_arr)
            self.canvas.set_frame_pil(composed, (W, H), is_short_mode=is_short_prev)
            self._last_preview_error_sig = None
        except Exception as exc:
            # 同一種錯誤在 25fps 預覽下只記錄一次完整 traceback，防止洗爆 dreamer.log
            sig = f"{type(exc).__name__}:{exc}"
            if self._last_preview_error_sig != sig:
                self._last_preview_error_sig = sig
                logger.exception("即時預覽畫面渲染失敗（相同錯誤僅記錄一次）")

    # ==================== 字幕解析 & 匯出 ====================
    def parse_lyrics_text(self, text: str) -> List[Tuple[float, float, str]]:
        if HAS_ALIGNER:
            return parse_lyrics_with_cache(text, self.aligned_lines_cache)
        return []

    def _build_export_lines(self) -> List[dict]:
        subs, word_map = self._get_cached_subtitles()
        out = []
        for s_sec, e_sec, txt in subs:
            words = word_map.get((round(float(s_sec), 2), txt.strip()), [])
            out.append({"start": float(s_sec), "end": float(e_sec), "text": txt, "words": words})
        return out

    def _get_ass_font_name(self) -> str:
        fp = self.ent_font.text().strip()
        if fp and os.path.exists(fp):
            try:
                f = ImageFont.truetype(fp, 32)
                name = f.getname()[0]
                if name:
                    return name
            except Exception:
                pass
        return "Microsoft JhengHei"

    def export_subtitles_file(self, fmt: str = "srt"):
        if not HAS_ALIGNER:
            QMessageBox.critical(self, "模組缺少", "找不到 lyrics_aligner.py 模組。")
            return
        export_lines = self._build_export_lines()
        if not export_lines:
            QMessageBox.warning(self, "沒有時間軸", "目前歌詞欄中沒有有效時間軸！請先貼上歌詞並點擊「✨ AI 強制對齊歌詞」。")
            return
        default_name = (self.ent_song_title.text().strip() or "lyrics") + f".{fmt}"
        path, _ = QFileDialog.getSaveFileName(self, f"匯出 {fmt.upper()} 字幕檔", default_name, f"{fmt.upper()} 字幕檔 (*.{fmt})")
        if not path:
            return
        if fmt == "srt":
            content = lyrics_aligner.format_srt(export_lines)
        elif fmt == "lrc":
            content = lyrics_aligner.format_lrc(export_lines)
        else:
            W, H = get_canvas_size(self.cb_aspect.currentText())
            _, _, c_glow = get_theme_colors(self.cb_color.currentText())
            content = lyrics_aligner.format_ass(
                export_lines,
                width=W,
                height=H,
                font_name=self._get_ass_font_name(),
                font_size=int(self.cb_font_size.currentText().split()[0]),
                accent_rgb=c_glow,
                enable_glow=self.sw_glow.isChecked(),
                subtitle_effect=normalize_subtitle_effect_key(self.cb_sub_effect.currentText()),
                sub_offset_x=self.sub_offset_x_val,
                sub_offset_y=self.sub_offset_y_val,
            )
        with open(path, "w", encoding="utf-8-sig" if fmt == "ass" else "utf-8") as f:
            f.write(content)
        QMessageBox.information(self, "匯出成功", f"已成功匯出 {fmt.upper()} 字幕檔：\n{path}")

    # ==================== AI 強制對齊背景任務 ====================
    def cancel_current_render(self):
        if self.is_rendering:
            self.cancel_render_event.set()
            self._set_status("⏹ 正在中止渲染任務...", "#F59E0B")
        if self.is_aligning:
            self.cancel_align_event.set()
            self._set_status("⏹ 正在中止 AI 對齊任務...", "#F59E0B")

    def start_ai_align_thread(self):
        if not HAS_ALIGNER:
            QMessageBox.critical(self, "模組缺少", "找不到 lyrics_aligner.py 或未安裝 stable-ts。")
            return
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        raw_lyrics = self.txt_lyrics.toPlainText().strip()
        if not a_path or not os.path.exists(a_path):
            QMessageBox.critical(self, "素材缺少", "請先在左上角選擇音樂檔！")
            return
        auto_missing = self.sw_auto_missing.isChecked() if hasattr(self, "sw_auto_missing") else False
        if not raw_lyrics and not auto_missing:
            QMessageBox.critical(
                self,
                "歌詞空白",
                "請先在歌詞編輯區貼上純文字歌詞（每行一句），或開啟上方「掃漏詞」開關讓 AI 直接全曲聽寫！",
            )
            return

        self.stop_preview_playback()
        model_size = self.cb_align_model.currentText().split()[0].strip()
        lang_raw = self.cb_align_lang.currentText().strip()
        language = "auto" if lang_raw == "自動偵測" else lang_raw.split()[0].strip()
        only_voice_freq = self.sw_voice_filter.isChecked()
        vocal_sep = self.sw_vocal_sep.isChecked()

        self.cancel_align_event.clear()
        self.is_aligning = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        if not raw_lyrics and auto_missing:
            self._set_status("🎙️ 歌詞欄空白，啟動 AI 全曲人聲聽寫（可隨時點「⏹ 取消」）...", "#2DD4BF")
        elif auto_missing:
            self._set_status("✨ 啟動 AI 強制對齊＋同步掃描漏詞（可隨時點「⏹ 取消」）...", "#F59E0B")
        else:
            self._set_status("準備啟動 AI 強制對齊引擎（可隨時點「⏹ 取消」）...", "#F59E0B")

        threading.Thread(
            target=self._run_ai_align,
            args=(a_path, raw_lyrics, language, model_size, only_voice_freq, vocal_sep, auto_missing),
            daemon=True,
        ).start()

    def _run_ai_align(self, audio_path, raw_lyrics, language, model_size, only_voice_freq, vocal_sep, auto_missing=False):
        def _on_prog(pct, msg):
            self._signals.progress.emit(float(pct), msg, "#F59E0B" if pct < 100 else "#34D399")

        try:
            res = lyrics_aligner.align_lyrics(
                media_path=audio_path,
                raw_lyrics=raw_lyrics,
                language=language,
                model_size=model_size,
                only_voice_freq=only_voice_freq,
                vocal_separation=vocal_sep,
                detect_missing=bool(auto_missing),
                cancel_event=self.cancel_align_event,
                progress_callback=_on_prog,
            )
            self._signals.alignDone.emit(res)
        except InterruptedError:
            self._signals.alignCancelled.emit()
        except Exception as e:
            logger.exception("AI 強制對齊執行緒發生錯誤")
            self._signals.alignError.emit(str(e))
        finally:
            self._signals.workerFinished.emit("align")

    def _on_align_done(self, res: dict):
        aligned_lines = res["lines"]
        formatted_text = lyrics_aligner.format_for_app(aligned_lines)
        self.aligned_lines_cache = aligned_lines
        self.txt_lyrics.setPlainText(formatted_text)
        self.progress_bar.setValue(1000)
        unmatched = res.get("unmatched_indices") or []
        supplemented = res.get("supplemented_indices") or []
        recovered = bool(res.get("recovered"))
        self._apply_unmatched_marks(unmatched)
        self._apply_supplemented_marks(supplemented)

        detail_blocks = [
            f"✨ 完成歌詞處理共 {len(aligned_lines)} 句（語言：{res['language']}，模型：{res['model']}）！"
        ]
        if supplemented:
            s_nums = "、".join(str(n) for n in supplemented[:8])
            if len(supplemented) > 8:
                s_nums += f" 等共 {len(supplemented)} 句"
            detail_blocks.append(
                f"🟦 【AI 自動補詞 {len(supplemented)} 句】第 {s_nums} 行已在歌詞框與時間軸以「青綠色」標註：\n"
                f"  • 點上方「⬇ 下個」或雙擊該行即可直接試聽原音\n"
                f"  • 正確要留 → 點「✔ 保留」或「✔ 全留」\n"
                f"  • 誤辨／雜音 → 點「🗑 刪除」或「🗑 全刪」"
            )
        if unmatched:
            u_nums = "、".join(str(n) for n in unmatched[:8])
            if len(unmatched) > 8:
                u_nums += f" 等共 {len(unmatched)} 句"
            extra_rec = "（已啟動防斷鏈續接後面全部歌詞）" if recovered else ""
            detail_blocks.append(
                f"🔴 【疑似未匹配 {len(unmatched)} 句】第 {u_nums} 行以「紅色」標註{extra_rec}：\n"
                f"  • 多貼／沒唱到 → 點「🗑 刪此行」\n"
                f"  • 伴奏太重沒對準 → 邊聽邊按「F2」重新打點"
            )
        if not supplemented and not unmatched:
            detail_blocks.append("小技巧：點擊底部時間軸任一字幕色塊、或雙擊左側歌詞行，立刻聽音確認音畫是否對上！")

        if supplemented:
            self.txt_lyrics.scroll_to_line(supplemented[0])
            self._set_status(
                f"✨ 對齊完成共 {len(aligned_lines)} 句 · 🟦 AI 補詞 {len(supplemented)} 句待審（點上方「⬇ 下個」試聽確認）"
                + (f" · 🔴 紅字 {len(unmatched)} 句" if unmatched else ""),
                "#5EEAD4",
            )
        elif unmatched:
            self.txt_lyrics.scroll_to_line(unmatched[0])
            extra_rec = "（已啟動防斷鏈續接後面全部歌詞）" if recovered else ""
            self._set_status(
                f"⚠️ 對齊完成！共 {len(aligned_lines)} 句，已用紅字標出 {len(unmatched)} 句疑似未匹配{extra_rec}",
                "#FDA4AF",
            )
        else:
            self._set_status(f"✨ AI 完美對齊完成！共 {len(aligned_lines)} 句（點下方色塊或按空白鍵即可確認對軸）", "#34D399")

        self.save_session_state()
        self._refresh_dual_short_ui()
        self.update_live_preview()
        QMessageBox.information(self, "AI 對齊＆掃漏詞完成", "\n\n".join(detail_blocks))

    def _on_align_cancelled(self):
        self.progress_bar.setValue(0)
        self._set_status("⏹ 已取消 AI 強制對齊", "#F59E0B")

    def _on_align_error(self, err: str):
        self._set_status("AI 對齊失敗", "#F43F5E")
        QMessageBox.critical(self, "AI 強制對齊失敗", err)

    # ==================== AI 人聲辨識補漏詞 / 空檔聽寫任務 ====================
    def start_missing_lyrics_at_time(self, t_click: float):
        """從底部時間軸右鍵觸發：自動找出點擊處所屬的空白區段並進行高速局部人聲辨識。"""
        if self.audio_duration <= 0.2:
            QMessageBox.warning(self, "尚未載入音訊", "請先載入音樂檔，再使用時間軸 AI 局部補詞。")
            return
        subs, _ = self._get_cached_subtitles()
        dur = float(self.audio_duration)
        t_c = max(0.0, min(dur, float(t_click)))

        # 找出包圍 t_c 的相鄰歌詞空檔 [prev_e, next_s]
        prev_e = 0.0
        next_s = dur
        for s_t, e_t, _ in subs:
            if e_t <= t_c + 0.15:
                prev_e = max(prev_e, float(e_t))
            elif s_t >= t_c - 0.15:
                next_s = min(next_s, float(s_t))
                break

        if next_s - prev_e >= 1.2:
            ws = max(0.0, prev_e - 0.25)
            we = min(dur, next_s + 0.25)
            # 若空檔很長（例如 > 25s），以點擊點為中心取 20s 範圍保持高速回應
            if we - ws > 24.0:
                ws = max(ws, t_c - 8.0)
                we = min(we, t_c + 12.0)
        else:
            ws = max(0.0, t_c - 5.0)
            we = min(dur, t_c + 9.0)

        self.start_missing_lyrics_thread(time_window=(round(ws, 2), round(we, 2)))

    def start_missing_lyrics_thread(self, time_window: Optional[Tuple[float, float]] = None):
        if not HAS_ALIGNER:
            QMessageBox.critical(self, "模組缺少", "找不到 lyrics_aligner.py 或未安裝 stable-ts。")
            return
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        if not a_path or not os.path.exists(a_path):
            QMessageBox.critical(self, "素材缺少", "請先在左上角選擇音樂檔！")
            return

        raw_lyrics = self.txt_lyrics.toPlainText().strip()
        existing_subs, _ = self._get_cached_subtitles()

        # 若使用者貼了純文字歌詞但還沒跑過時間軸對齊，提示先執行強制對齊再掃漏詞
        if time_window is None and raw_lyrics and not existing_subs:
            QMessageBox.information(
                self,
                "請先產生時間軸",
                "目前歌詞框內有純文字歌詞但尚未對齊時間軸。\n\n"
                "• 建議先點擊「✨ AI 強制對齊」，對齊完成後再按「🎙️ AI 補漏詞」掃描空白漏掉的段落。\n"
                "• 若想直接整首歌由 AI 從零聽寫歌詞，請先清空歌詞框後再按「🎙️ AI 補漏詞」。",
            )
            return

        self.stop_preview_playback()
        model_size = self.cb_align_model.currentText().split()[0].strip()
        lang_raw = self.cb_align_lang.currentText().strip()
        language = "auto" if lang_raw == "自動偵測" else lang_raw.split()[0].strip()
        vocal_sep = self.sw_vocal_sep.isChecked()

        self.cancel_align_event.clear()
        self.is_aligning = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        if time_window is not None:
            self._set_status(
                f"🎙️ 啟動 AI 局部人聲補漏詞（{self._format_mmss_short(time_window[0])} ~ {self._format_mmss_short(time_window[1])}）...",
                "#38BDF8",
            )
        elif existing_subs:
            self._set_status("🎙️ 正在掃描空白段落人聲並辨識漏掉的歌詞（可隨時按取消）...", "#38BDF8")
        else:
            self._set_status("🎙️ 歌詞欄空白，啟動全曲 AI 人聲聽寫模式（可隨時按取消）...", "#38BDF8")

        threading.Thread(
            target=self._run_missing_lyrics_detect,
            args=(a_path, list(existing_subs), language, model_size, vocal_sep, time_window),
            daemon=True,
        ).start()

    def _run_missing_lyrics_detect(self, audio_path, existing_subs, language, model_size, vocal_sep, time_window):
        def _on_prog(pct, msg):
            self._signals.progress.emit(float(pct), msg, "#38BDF8" if pct < 100 else "#34D399")

        try:
            res = lyrics_aligner.detect_missing_lyrics(
                media_path=audio_path,
                existing_subtitles=existing_subs,
                language=language,
                model_size=model_size,
                vocal_separation=vocal_sep,
                time_window=time_window,
                cancel_event=self.cancel_align_event,
                progress_callback=_on_prog,
            )
            self._signals.missingLyricsDone.emit(res)
        except InterruptedError:
            self._signals.alignCancelled.emit()
        except Exception as e:
            logger.exception("AI 人聲補漏詞執行緒發生錯誤")
            self._signals.missingLyricsError.emit(str(e))
        finally:
            self._signals.workerFinished.emit("align")

    def _preview_missing_lyric_snippet(self, s_t: float, e_t: float):
        """供 MissingLyricsDialog 內按「▶ 試聽」即時定位並播放該段原音核對（不與 9:16 循環衝突，播完自動停）。"""
        if self.audio_duration <= 0 or not self.ent_audio.text().strip():
            return
        pre = max(0.0, float(s_t) - 0.25)
        stop_at = min(float(self.audio_duration), max(pre + 0.6, float(e_t) + 0.35))
        self.seek_to(pre)
        self._snippet_stop_at = stop_at
        self.start_preview_playback()
        self._set_status(f"🎧 試聽 AI 辨識句（{self._format_mmss_short(s_t)} ~ {self._format_mmss_short(e_t)}）", "#34D399")

    def _insert_detected_missing_lyrics(
        self,
        chosen_items: List[dict],
        mark_as_review: bool = True,
        mark_as_supplemented: bool = False,
    ):
        """將 AI 辨識漏詞依時間順序寫入歌詞框，精準保留既有紅字與青綠補詞標記並更新逐字快取。"""
        if not chosen_items:
            return

        orig_all = self.txt_lyrics.toPlainText().splitlines()
        raw_lines: List[str] = []
        existing_unmatched: Set[int] = set()
        existing_supp: Set[int] = set()
        for old_ln, ln in enumerate(orig_all, start=1):
            if ln.strip():
                raw_lines.append(ln)
                if old_ln in self.unmatched_lines:
                    existing_unmatched.add(len(raw_lines))
                if old_ln in self.supplemented_lines:
                    existing_supp.add(len(raw_lines))
        new_unmatched_set: Set[int] = set()
        new_supp_set: Set[int] = set()

        new_cache_entries: List[dict] = list(self.aligned_lines_cache or [])
        for it in chosen_items:
            s_t = max(0.0, float(it["start"]))
            e_t = max(s_t + 0.25, float(it["end"]))
            txt = str(it["text"]).strip()
            if not txt:
                continue
            ts_s = lyrics_aligner.format_timestamp_mmss(s_t, with_ms=True)
            ts_e = lyrics_aligner.format_timestamp_mmss(e_t, with_ms=True)
            raw_lines.append(f"{ts_s}-{ts_e}, {txt}")
            new_ln_no = len(raw_lines)
            if mark_as_supplemented:
                new_supp_set.add(new_ln_no)
            elif mark_as_review:
                new_unmatched_set.add(new_ln_no)
            new_cache_entries.append({
                "start": round(s_t, 2),
                "end": round(e_t, 2),
                "text": txt,
                "words": list(it.get("words") or []),
                "unmatched": bool(mark_as_review and not mark_as_supplemented),
                "supplemented": bool(mark_as_supplemented),
            })

        combined_unmatched = existing_unmatched | new_unmatched_set
        combined_supp = existing_supp | new_supp_set
        sorted_lines, remapped_unmatched, remapped_supp, _ = self._sort_lyrics_with_marks(
            raw_lines, combined_unmatched, combined_supp
        )
        new_cache_entries.sort(key=lambda x: float(x.get("start", 0.0)))

        self.aligned_lines_cache = new_cache_entries
        self.session_rendered = False
        self.txt_lyrics.setPlainText("\n".join(sorted_lines))
        self._apply_unmatched_marks(sorted(remapped_unmatched))
        self._apply_supplemented_marks(sorted(remapped_supp))
        self._sync_timeline()
        self.save_session_state()
        self._refresh_dual_short_ui(sync_tl=False)
        self.update_live_preview()

        if mark_as_supplemented and remapped_supp:
            first_new = min(remapped_supp)
            self.txt_lyrics.scroll_to_line(first_new)
            self._set_status(f"✨ 已直接補入 {len(chosen_items)} 句青綠標註 AI 補詞（點上方「⬇ 下個」試聽保留或刪除）", "#5EEAD4")
        else:
            if mark_as_review and remapped_unmatched:
                first_new = min(remapped_unmatched)
                self.txt_lyrics.scroll_to_line(first_new)
            self._set_status(f"🎙️ 已成功補入 {len(chosen_items)} 句 AI 辨識歌詞並依時間排序！", "#34D399")

    def _on_missing_lyrics_done(self, res: dict):
        self.progress_bar.setValue(1000)
        candidates = res.get("candidates") or []
        if not candidates:
            self._set_status("🎙️ 掃描完成：沒有在空白段落偵測到漏掉的人聲歌詞", "#34D399")
            QMessageBox.information(
                self,
                "沒有偵測到漏詞",
                "AI 已掃描空白時段，未偵測到漏掉的人聲歌詞！\n\n"
                "若確定某段有歌聲但伴奏太重沒聽清楚，建議開啟「分離 (Demucs)」或改用 medium / large-v3-turbo 模型再掃描一次。",
            )
            return

        # 方式 B：不跳視窗打斷，直接依時間順序插入編輯框與時間軸並標上「青綠色 AI 補詞」供即時試聽保留／刪除！
        self._insert_detected_missing_lyrics(candidates, mark_as_review=False, mark_as_supplemented=True)
        first_s = float(candidates[0].get("start", 0.0))
        if self.audio_duration > 0:
            self.seek_to(max(0.0, first_s - 0.30))

    def _on_missing_lyrics_error(self, err: str):
        self._set_status("AI 補漏詞失敗", "#F43F5E")
        QMessageBox.critical(self, "AI 補漏詞失敗", err)

    # ==================== Google Gemini API 雲端創作助理整合 ====================
    def open_gemini_studio_dialog(self, initial_tab: int = 0):
        """開啟 Gemini AI 創作助理對話框（翻譯、校詞、雲端聽歌補詞、生成 MV 視覺圖與 YouTube 文案）。"""
        self.stop_preview_playback()
        existing_subs, _ = self._get_cached_subtitles()
        lang_raw = self.cb_align_lang.currentText().strip()
        lang_hint = "auto" if lang_raw == "自動偵測" else lang_raw.split()[0].strip()

        def _on_key_changed(new_key: str):
            self.gemini_api_key = new_key

        def _on_vertex_changed(use_vx: bool, proj: str, loc: str):
            self.gemini_use_vertexai = bool(use_vx)
            self.gemini_gcp_project = proj.strip()
            self.gemini_gcp_location = loc.strip() or "global"

        def _on_apply_lyrics(new_text: str, label: str):
            self.session_rendered = False
            self.txt_lyrics.setPlainText(new_text)
            self._sync_timeline()
            self.save_session_state()
            self._refresh_dual_short_ui(sync_tl=False)
            self.update_live_preview()
            self._set_status(f"✨ 已套用 Gemini {label}至歌詞編輯框", "#34D399")

        def _on_apply_artwork(img_path: str, aspect_tag: str):
            if aspect_tag == "9:16":
                self._on_short_visual_selected(img_path)
                self.set_preview_mode("short")
            elif aspect_tag == "1:1":
                self.ent_cd_cover.setText(img_path)
                self.cached_cd_key = None
                self.update_live_preview()
            else:
                self._on_visual_selected(img_path)
                self.set_preview_mode("main")
            try:
                with Image.open(img_path) as im:
                    sug = suggest_theme_from_image(im)
                if sug and sug.get("theme_label") and self.cb_color.findText(sug["theme_label"]) >= 0:
                    self.cb_color.setCurrentText(sug["theme_label"])
            except Exception:
                pass
            self.save_session_state()
            self._set_status(f"🎨 已套用 Gemini 生成視覺圖（{aspect_tag}）：{os.path.basename(img_path)}", "#34D399")

        dlg = GeminiStudioDialog(
            api_key=self.gemini_api_key,
            use_vertexai=self.gemini_use_vertexai,
            gcp_project=self.gemini_gcp_project,
            gcp_location=self.gemini_gcp_location,
            song_title=self.ent_song_title.text().strip(),
            raw_lyrics=self.txt_lyrics.toPlainText(),
            audio_path=self.ent_audio.text().strip(),
            existing_subtitles=list(existing_subs),
            output_dir=self.ent_output_dir.text().strip(),
            language_hint=lang_hint,
            on_key_changed=_on_key_changed,
            on_vertex_changed=_on_vertex_changed,
            on_apply_lyrics=_on_apply_lyrics,
            on_transcribe_ready=self._on_missing_lyrics_done,
            on_apply_artwork=_on_apply_artwork,
            initial_tab=initial_tab,
            parent=self,
        )
        dlg.exec()
        self.save_last_config()

    # ==================== 雙重輸出：FFmpeg 極速燒錄 & MoviePy 完整高畫質合成 ====================
    def _clean_filename(self, name: str) -> str:
        return clean_filename(name)

    def _slice_subtitles_and_words(self, subtitles, word_map, start_t: float, end_t: float):
        return slice_subtitles_and_words(subtitles, word_map, start_t, end_t)

    def _slice_export_lines_for_range(self, export_lines, start_t: float, end_t: float):
        return slice_export_lines_for_range(export_lines, start_t, end_t)

    def _build_short_job_spec(self, main_v_path: str, out_dir: str, clean_title: str, suffix: str = "short") -> dict:
        sv = self.ent_short_visual.text().strip()
        short_v = sv if (sv and os.path.exists(sv)) else main_v_path
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        tag = f"{int(s_t // 60):02d}m{int(s_t % 60):02d}s-{int(e_t // 60):02d}m{int(e_t % 60):02d}s"
        return {
            "visual_path": short_v,
            "start_sec": s_t,
            "end_sec": e_t,
            "output_path": os.path.join(out_dir, f"{clean_title}_{suffix}_{tag}.mp4"),
            "font_size": int(self.cb_short_fsize.currentText().split()[0]),
            "sub_backdrop": self.cb_short_backdrop.currentText(),
            "enable_cd": self.sw_short_cd.isChecked(),
            "enable_wave": self.sw_short_wave.isChecked(),
            "wave_style": self._get_effective_wave_style_key(True),
            "enable_pb": self.sw_short_pb.isChecked(),
            "enable_short_cta": self.sw_short_cta.isChecked(),
            "short_cta_style": normalize_short_cta_style_key(self.cb_short_cta_style.currentText()),
            "short_cta_timing": normalize_short_cta_timing_key(self.cb_short_cta_timing.currentText()),
            "short_cta_offset_x": self.short_cta_offset_x_val,
            "short_cta_offset_y": self.short_cta_offset_y_val,
            "short_cta_sub_offset_x": self.short_cta_sub_offset_x_val,
            "short_cta_sub_offset_y": self.short_cta_sub_offset_y_val,
            "fade_sec": 0.8 if self.sw_short_fade.isChecked() else 0.0,
            "cd_offset_x": self.short_cd_offset_x_val,
            "cd_offset_y": self.short_cd_offset_y_val,
            "pb_offset_x": self.short_pb_offset_x_val,
            "pb_offset_y": self.short_pb_offset_y_val,
            "sub_offset_x": self.short_sub_offset_x_val,
            "sub_offset_y": self.short_sub_offset_y_val,
            "wave_offset_y": self.short_wave_offset_y_val,
        }

    def _collect_render_style_cfg(self) -> dict:
        fps = parse_fps_value(self.cb_fps.currentText(), 30)
        return {
            "aspect_ratio": normalize_aspect_key(self.cb_aspect.currentText()),
            "wave_style": normalize_wave_style_key(self.cb_wave_style.currentText()),
            "wave_color": normalize_color_key(self.cb_color.currentText()),
            "font_size": parse_font_size_int(self.cb_font_size.currentText(), 50),
            "custom_font": self.ent_font.text().strip(),
            "subtitle_effect": normalize_subtitle_effect_key(self.cb_sub_effect.currentText()),
            "sub_backdrop": normalize_sub_backdrop_key(self.cb_sub_backdrop.currentText()),
            "enable_glow": self.sw_glow.isChecked(),
            "enable_gpu": self.sw_gpu.isChecked(),
            "enable_loudnorm": self.sw_loudnorm.isChecked(),
            "enable_watermark": self.sw_watermark.isChecked(),
            "watermark_path": self.ent_watermark.text().strip(),
            "watermark_size_pct": self.sl_wm_size.value(),
            "watermark_opacity": self.sl_wm_opacity.value(),
            "watermark_offset_x": self.watermark_offset_x_val,
            "watermark_offset_y": self.watermark_offset_y_val,
            "enable_cd": self.sw_cd.isChecked(),
            "cd_diameter": CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200),
            "enable_wave": self.sw_wave.isChecked(),
            "enable_pb": self.sw_pb.isChecked(),
            "enable_short_cta": self.sw_short_cta.isChecked(),
            "short_cta_style": normalize_short_cta_style_key(self.cb_short_cta_style.currentText()),
            "short_cta_timing": normalize_short_cta_timing_key(self.cb_short_cta_timing.currentText()),
            "short_cta_offset_x": self.short_cta_offset_x_val,
            "short_cta_offset_y": self.short_cta_offset_y_val,
            "short_cta_sub_offset_x": self.short_cta_sub_offset_x_val,
            "short_cta_sub_offset_y": self.short_cta_sub_offset_y_val,
            "bg_dim": self.sl_dim.value(),
            "bg_blur": self.sl_blur.value(),
            "bg_motion": normalize_bg_motion_key(self.cb_bg_motion.currentText()),
            "particle_style": normalize_particle_style_key(self.cb_particle_style.currentText()),
            "storyboard_transition": normalize_storyboard_transition_key(self.cb_storyboard_transition.currentText()),
            "enable_vignette": self.sw_vignette.isChecked(),
            "enable_scrim": self.sw_scrim.isChecked(),
            "enable_letterbox": self.sw_letterbox.isChecked(),
            "enable_intro_card": self.sw_intro_card.isChecked(),
            "enable_kinetic_chorus": self.sw_kinetic_chorus.isChecked(),
            "ending_effect": normalize_ending_effect_key(self.cb_ending_effect.currentText()),
            "enable_ending_sfx": self.sw_ending_sfx.isChecked(),
            "ending_sfx_path": self.ent_ending_sfx.text().strip(),
            "enable_end_black_tail": self.sw_end_black_tail.isChecked(),
            "cd_offset_x": self.cd_offset_x_val,
            "cd_offset_y": self.cd_offset_y_val,
            "wave_offset_y": self.wave_offset_y_val,
            "pb_offset_x": self.pb_offset_x_val,
            "pb_offset_y": self.pb_offset_y_val,
            "sub_offset_x": self.sub_offset_x_val,
            "sub_offset_y": self.sub_offset_y_val,
            "fps": fps,
            "quality_mode": label_to_key("quality_mode", self.cb_quality.currentText(), "hq"),
            "aligned_lines_cache": list(self.aligned_lines_cache),
            "storyboard_paths": list(self.storyboard_paths),
            "storyboard_items": [dict(it) for it in self.storyboard_items],
        }

    def _build_short_style_cfg(self, base_cfg: dict, spec: dict) -> dict:
        sc = dict(base_cfg)
        sc["aspect_ratio"] = "9:16"
        sc["font_size"] = spec["font_size"]
        sc["sub_backdrop"] = normalize_sub_backdrop_key(spec["sub_backdrop"])
        sc["enable_cd"] = spec["enable_cd"]
        sc["enable_wave"] = spec["enable_wave"]
        if spec.get("wave_style"):
            sc["wave_style"] = normalize_wave_style_key(spec["wave_style"])
        sc["enable_pb"] = spec["enable_pb"]
        sc["enable_short_cta"] = spec.get("enable_short_cta", True)
        sc["short_cta_style"] = spec.get("short_cta_style", "youtube_red")
        sc["short_cta_timing"] = spec.get("short_cta_timing", "ending")
        sc["short_cta_offset_x"] = spec.get("short_cta_offset_x", 0)
        sc["short_cta_offset_y"] = spec.get("short_cta_offset_y", 0)
        sc["short_cta_sub_offset_x"] = spec.get("short_cta_sub_offset_x", 0)
        sc["short_cta_sub_offset_y"] = spec.get("short_cta_sub_offset_y", 0)
        sc["fade_sec"] = spec.get("fade_sec", 0.0)
        sc["cd_offset_x"] = spec.get("cd_offset_x", 0)
        sc["cd_offset_y"] = spec.get("cd_offset_y", 0)
        sc["wave_offset_y"] = spec.get("wave_offset_y", 0)
        sc["pb_offset_x"] = spec.get("pb_offset_x", 0)
        sc["pb_offset_y"] = spec.get("pb_offset_y", 0)
        sc["sub_offset_x"] = spec.get("sub_offset_x", 0)
        sc["sub_offset_y"] = spec.get("sub_offset_y", 0)
        sc["watermark_offset_x"] = self.short_watermark_offset_x_val
        sc["watermark_offset_y"] = self.short_watermark_offset_y_val
        return sc

    def _execute_preflight_jump(self, action: str, payload):
        """依輸出健檢對話框的「跳到那裡」指令，直接跳轉到出錯的歌詞行、分頁或 9:16 預覽。"""
        tab_idx_map = {"studio": 0, "visual": 1, "layout": 2, "shorts": 3}
        if action == "lyric_line" and payload is not None:
            ln = int(payload)
            self._switch_tab("studio", 0)
            self.txt_lyrics.scroll_to_line(ln)
            blk = self.txt_lyrics.document().findBlockByNumber(ln - 1)
            if blk.isValid() and HAS_ALIGNER:
                ts = lyrics_aligner.extract_line_timestamp(blk.text())
                if ts is not None:
                    self.seek_to(max(0.0, ts - 0.30))
            self._set_status(f"🎯 已跳至第 {ln} 行歌詞位置供檢核修正", "#22D3EE")
        elif action == "short_preview":
            self._switch_tab("shorts", 3)
            self.set_preview_mode("short")
            self._set_status("📱 已切換至 9:16 短片預覽，可直接拖曳元件回到安全區", "#34D399")
        elif action == "storyboard_editor":
            self._switch_tab("studio", 0)
            self.open_storyboard_editor()
        elif action == "tab":
            t_key = str(payload or "studio")
            self._switch_tab(t_key, tab_idx_map.get(t_key, 0))
            self._set_status("🎯 已跳至對應設定分頁供調整", "#22D3EE")

    def _run_preflight_and_confirm(
        self,
        include_main: bool,
        include_short: bool,
        fast_burn: bool = False,
    ) -> str:
        """執行輸出前自動健檢並彈出 PreflightDialog；回傳 'proceed' 或 'cancel'。"""
        self._get_cached_subtitles()
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        sv_path = self.ent_short_visual.text().strip()
        effective_v = (sv_path if (sv_path and os.path.exists(sv_path)) else v_path) if (include_short and not include_main) else v_path

        style_cfg = self._collect_render_style_cfg()
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        short_cfg = None
        if include_short:
            spec = self._build_short_job_spec(v_path, self.ent_output_dir.text().strip(), "check", suffix="short")
            short_cfg = self._build_short_style_cfg(style_cfg, spec)

        bg_img = self.cached_short_bg_raw if (include_short and not include_main and self.cached_short_bg_raw is not None) else self.cached_bg_raw
        report = run_export_preflight(
            audio_path=a_path,
            visual_path=effective_v,
            audio_duration=float(self.audio_duration),
            subtitles_with_ln=self._cached_subs_with_ln,
            unmatched_lines=self.unmatched_lines,
            style_cfg=style_cfg,
            cd_cover_path=self.ent_cd_cover.text().strip(),
            short_visual_path=sv_path,
            storyboard_items=self.storyboard_items,
            include_main=include_main,
            include_short=include_short,
            short_range=(s_t, e_t),
            short_cfg=short_cfg,
            bg_preview_image=bg_img,
            fast_burn=fast_burn,
        )

        dlg = PreflightDialog(report, allow_10s_preview=(not fast_burn), parent=self)
        if dlg.exec() != PreflightDialog.DialogCode.Accepted:
            return "cancel"
        if dlg.result_action == "jump" and dlg.jump_spec:
            self._execute_preflight_jump(*dlg.jump_spec)
            return "cancel"
        if dlg.result_action == "preview10s":
            self.start_preview_10s_thread(force_short=(include_short and not include_main))
            return "cancel"
        return "proceed" if dlg.result_action == "proceed" else "cancel"

    def start_preview_10s_thread(self, force_short: Optional[bool] = None):
        """自動挑選第一段副歌 10 秒精華，快速渲染試看檔並直接開啟播放！"""
        if self.is_aligning or self.is_rendering:
            return
        use_short = (self.preview_mode == "short") if force_short is None else bool(force_short)
        a_path = self.ent_audio.text().strip()
        sv = self.ent_short_visual.text().strip()
        v_path = (sv if (use_short and sv and os.path.exists(sv)) else self.ent_visual.text().strip())
        if not a_path or not os.path.exists(a_path):
            QMessageBox.critical(self, "素材缺少", "請先選擇有效的音樂檔案！")
            return
        if not v_path or not os.path.exists(v_path):
            QMessageBox.critical(self, "素材缺少", "請先選擇有效的背景圖片或影片！")
            return

        self.stop_preview_playback()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)

        import tempfile
        s_title = self.ent_song_title.text().strip()
        clean_title = self._clean_filename(s_title if s_title else "MV_Preview")
        base_cfg = self._collect_render_style_cfg()

        if use_short:
            s_rng, e_rng = self._get_short_time_range(self.audio_duration)
            ps, pe = suggest_preview_10s_range(self.rhythm_data, self.audio_duration, clip_start=s_rng, clip_end=e_rng, preview_len=10.0)
            spec = self._build_short_job_spec(v_path, tempfile.gettempdir(), clean_title, suffix="preview10s")
            cfg = self._build_short_style_cfg(base_cfg, spec)
            mode_tag = "9:16 副歌"
        else:
            ps, pe = suggest_preview_10s_range(self.rhythm_data, self.audio_duration, clip_start=0.0, clip_end=None, preview_len=10.0)
            cfg = dict(base_cfg)
            mode_tag = "主片副歌"

        cfg["quality_mode"] = "fast"
        cfg["enable_end_black_tail"] = False
        out_path = os.path.join(tempfile.gettempdir(), f"Dreamer_10s試看_{clean_title}.mp4")

        self._set_status(
            f"🎬 正在快速渲染 10 秒{mode_tag}試看（{self._format_mmss_short(ps)} ~ {self._format_mmss_short(pe)}）...",
            "#22D3EE",
        )
        threading.Thread(
            target=self._process_jobs_worker,
            args=(a_path, self.ent_cd_cover.text().strip(), s_title, self.txt_lyrics.toPlainText().strip(), [
                {
                    "label": f"🎬 10秒{mode_tag}試看",
                    "visual_path": v_path,
                    "output_path": out_path,
                    "style_cfg": cfg,
                    "start_sec": ps,
                    "end_sec": pe,
                    "prog_range": (0.0, 100.0),
                    "is_preview_10s": True,
                }
            ]),
            daemon=True,
        ).start()

    def start_fast_burn_thread(self):
        if not HAS_ALIGNER or self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        if self._run_preflight_and_confirm(include_main=True, include_short=self.sw_dual_short.isChecked(), fast_burn=True) != "proceed":
            return
        export_lines = self._build_export_lines()
        if not export_lines:
            QMessageBox.critical(self, "沒有時間軸", "歌詞欄還沒有時間軸！請先按「✨ AI 強制對齊歌詞」。")
            return

        self.stop_preview_playback()
        self.save_last_config()
        W, H = get_canvas_size(self.cb_aspect.currentText())
        fps = int(self.cb_fps.currentText().replace("fps", "").split()[0])
        clean_title = self._clean_filename(self.ent_song_title.text().strip() or "MV_Subtitled")
        output_path = os.path.join(out_dir, f"{clean_title}_fastsub.mp4")

        _, _, c_glow = get_theme_colors(self.cb_color.currentText())
        ass_content = lyrics_aligner.format_ass(
            export_lines,
            width=W,
            height=H,
            font_name=self._get_ass_font_name(),
            font_size=int(self.cb_font_size.currentText().split()[0]),
            accent_rgb=c_glow,
            enable_glow=self.sw_glow.isChecked(),
            subtitle_effect=self.cb_sub_effect.currentText(),
            sub_offset_x=self.sub_offset_x_val,
            sub_offset_y=self.sub_offset_y_val,
        )

        short_fast_job = None
        if self.sw_dual_short.isChecked():
            spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short_fastsub")
            sliced_lines = self._slice_export_lines_for_range(export_lines, spec["start_sec"], spec["end_sec"])
            short_ass = lyrics_aligner.format_ass(
                sliced_lines,
                width=1080,
                height=1920,
                font_name=self._get_ass_font_name(),
                font_size=spec["font_size"],
                accent_rgb=c_glow,
                enable_glow=self.sw_glow.isChecked(),
                subtitle_effect=normalize_subtitle_effect_key(self.cb_sub_effect.currentText()),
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
        self._set_busy(True)
        self.progress_bar.setValue(0)
        self._set_status("🚀 啟動雙重極速燒錄（整首主片 + 9:16 短影音）..." if short_fast_job else "🚀 啟動 FFmpeg 極速燒錄引擎...", "#F59E0B")

        threading.Thread(
            target=self._run_fast_burn,
            args=(
                a_path,
                v_path,
                output_path,
                ass_content,
                W,
                H,
                fps,
                label_to_key("quality_mode", self.cb_quality.currentText(), "hq"),
                self.sw_gpu.isChecked(),
                self.sl_dim.value(),
                normalize_bg_motion_key(self.cb_bg_motion.currentText()),
                short_fast_job,
                self.sw_loudnorm.isChecked(),
            ),
            daemon=True,
        ).start()

    def _run_fast_burn(self, a_path, v_path, output_path, ass_content, W, H, fps, quality_mode, use_gpu, bg_dim, bg_motion="呼吸微縮放 (推薦)", short_fast_job=None, enable_loudnorm=False):
        has_short = short_fast_job is not None

        def _on_main(pct, msg):
            mapped = pct * 0.65 if has_short else pct
            prefix = "[1/2 主片] " if has_short else ""
            self._signals.progress.emit(mapped, f"{prefix}{msg}", "#34D399")

        def _on_short(pct, msg):
            self._signals.progress.emit(65.0 + pct * 0.35, f"[2/2 9:16短片] {msg}", "#38BDF8")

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
                bg_motion=bg_motion,
                enable_loudnorm=enable_loudnorm,
                cancel_event=self.cancel_render_event,
                progress_callback=_on_main,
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
                    bg_motion=bg_motion,
                    start_sec=short_fast_job["start_sec"],
                    clip_dur=short_fast_job["clip_dur"],
                    fade_sec=short_fast_job.get("fade_sec", 0.0),
                    enable_loudnorm=enable_loudnorm,
                    cancel_event=self.cancel_render_event,
                    progress_callback=_on_short,
                )
                outputs.append(short_fast_job["output_path"])
            title_ok = "雙重極速直壓完成" if len(outputs) > 1 else "極速直壓完成"
            self._signals.renderDone.emit(title_ok, outputs)
        except InterruptedError:
            self._signals.renderCancelled.emit("⏹ 已取消極速壓製")
        except Exception as e:
            logger.exception("FFmpeg 極速燒錄失敗")
            self._signals.renderError.emit("壓製失敗", str(e))
        finally:
            self._signals.workerFinished.emit("render")

    def start_short_only_thread(self):
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        sv = self.ent_short_visual.text().strip()
        v_path = sv if (sv and os.path.exists(sv)) else self.ent_visual.text().strip()
        if self._run_preflight_and_confirm(include_main=False, include_short=True, fast_burn=False) != "proceed":
            return

        self.stop_preview_playback()
        self.save_last_config()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        self._set_status("📱 啟動 9:16 直式短影音切片渲染...", "#38BDF8")

        s_title = self.ent_song_title.text().strip()
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        clean_title = self._clean_filename(s_title if s_title else "MV_Rendered")
        base_cfg = self._collect_render_style_cfg()
        spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short")
        short_cfg = self._build_short_style_cfg(base_cfg, spec)

        threading.Thread(
            target=self._process_jobs_worker,
            args=(a_path, self.ent_cd_cover.text().strip(), s_title, self.txt_lyrics.toPlainText().strip(), [
                {
                    "label": "📱 9:16 短影音切片",
                    "visual_path": spec["visual_path"],
                    "output_path": spec["output_path"],
                    "style_cfg": short_cfg,
                    "start_sec": spec["start_sec"],
                    "end_sec": spec["end_sec"],
                    "prog_range": (0.0, 100.0),
                    "is_short_only": True,
                }
            ]),
            daemon=True,
        ).start()

    def start_processing_thread(self):
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        cd_path = self.ent_cd_cover.text().strip()
        s_title = self.ent_song_title.text().strip()
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        lyrics_text = self.txt_lyrics.toPlainText().strip()
        dual_on = self.sw_dual_short.isChecked()

        if self._run_preflight_and_confirm(include_main=True, include_short=dual_on, fast_burn=False) != "proceed":
            return

        self.stop_preview_playback()
        self.save_last_config()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)

        clean_title = self._clean_filename(s_title if s_title else "MV_Rendered")
        style_cfg = self._collect_render_style_cfg()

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

        self._set_status("⚡ 啟動雙重高畫質渲染（整首主片 + 9:16 短片）..." if dual_on else "⚡ 啟動高畫質渲染引擎中...", "#F59E0B")
        threading.Thread(
            target=self._process_jobs_worker,
            args=(a_path, cd_path, s_title, lyrics_text, jobs),
            daemon=True,
        ).start()

    def _process_jobs_worker(self, audio_path, cd_cover_path, song_title, lyrics_text, jobs):
        full_subtitles = self.parse_lyrics_text(lyrics_text)
        outputs = []
        is_preview_10s = bool(jobs and all(j.get("is_preview_10s") for j in jobs))
        is_short_only = bool(jobs and all(j.get("is_short_only") for j in jobs))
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
            if is_preview_10s:
                title_ok = "10秒副歌試看完成"
            elif is_short_only:
                title_ok = "9:16 短片合成完成"
            else:
                title_ok = "雙重輸出合成完成" if len(outputs) > 1 else "影片合成完成"
            self._signals.renderDone.emit(title_ok, outputs)
        except InterruptedError:
            self._signals.renderCancelled.emit("⏹ 已取消高畫質合成")
        except Exception as e:
            logger.exception("高畫質 MV 渲染任務失敗")
            self._signals.renderError.emit("合成失敗", str(e))
        finally:
            self._signals.workerFinished.emit("render")

    def _on_render_done(self, title: str, outputs: list):
        self.progress_bar.setValue(1000)
        if title == "10秒副歌試看完成":
            prev_path = outputs[0] if outputs else ""
            self._set_status(f"🎬 10 秒副歌試看已產出並開啟播放！滿意即可點擊「🚀 合成高畫質 MV」輸出整首", "#22D3EE")
            if prev_path and os.path.exists(prev_path):
                try:
                    if sys.platform == "win32":
                        os.startfile(prev_path)
                    else:
                        subprocess.Popen(["xdg-open", prev_path])
                except Exception:
                    QMessageBox.information(self, title, f"🎬 10 秒副歌試看已完成：\n{prev_path}")
            return

        self.session_rendered = True
        self.session_rendered_at = datetime.now().strftime("%Y-%m-%d %H:%M")

        extra_outputs: List[str] = []
        if hasattr(self, "sw_export_extras") and self.sw_export_extras.isChecked():
            out_dir = self.ent_output_dir.text().strip()
            s_title = self.ent_song_title.text().strip() or "MV_Rendered"
            clean_title = self._clean_filename(s_title)
            is_short_only = (title == "9:16 短片合成完成")
            main_aspect = normalize_aspect_key(self.cb_aspect.currentText())
            use_portrait_thumb = is_short_only or (main_aspect == "9:16")

            if out_dir and os.path.isdir(out_dir):
                # 1. 依實際輸出比例自動產出封面縮圖（9:16 直式 -> 720×1280 Reels/Shorts 封面；橫式 -> 1280×720 YouTube 縮圖）
                try:
                    if use_portrait_thumb:
                        thumb_path = os.path.join(out_dir, f"{clean_title}_short_cover.jpg")
                        sv = self.ent_short_visual.text().strip()
                        v_src = (sv if (is_short_only and sv and os.path.exists(sv)) else (self.ent_cd_cover.text().strip() or self.ent_visual.text().strip()))
                        tw, th = 720, 1280
                    else:
                        thumb_path = os.path.join(out_dir, f"{clean_title}_thumb.jpg")
                        v_src = self.ent_cd_cover.text().strip() or self.ent_visual.text().strip()
                        tw, th = 1280, 720
                    generate_youtube_thumbnail(
                        visual_path=v_src,
                        output_path=thumb_path,
                        song_title=s_title,
                        color_key=normalize_color_key(self.cb_color.currentText()),
                        custom_font_path=self.ent_font.text().strip(),
                        width=tw,
                        height=th,
                    )
                    extra_outputs.append(thumb_path)
                except Exception:
                    logger.warning("自動產生封面縮圖失敗", exc_info=True)

                # 2. 自動存出對應長度的 .srt 字幕檔（單獨輸出 9:16 短片時自動裁切並歸零時間軸！）
                if HAS_ALIGNER:
                    try:
                        exp_lines = self._build_export_lines()
                        if is_short_only and exp_lines:
                            s_t, e_t = self._get_short_time_range(self.audio_duration)
                            exp_lines = self._slice_export_lines_for_range(exp_lines, s_t, e_t)
                            srt_name = f"{clean_title}_short.srt"
                        else:
                            srt_name = f"{clean_title}.srt"
                        if exp_lines:
                            srt_path = os.path.join(out_dir, srt_name)
                            with open(srt_path, "w", encoding="utf-8") as f:
                                f.write(lyrics_aligner.format_srt(exp_lines))
                            extra_outputs.append(srt_path)
                    except Exception:
                        logger.warning("自動匯出 .srt 字幕檔失敗", exc_info=True)

        self.save_session_state()
        all_out = list(outputs) + extra_outputs
        self._set_status(f"✨ {title}（共輸出 {len(all_out)} 個檔案）！", "#34D399")
        summary = "\n".join(all_out)
        QMessageBox.information(self, title, f"✨ {title}！\n已儲存至：\n{summary}")

    def _on_render_cancelled(self, msg: str):
        self.progress_bar.setValue(0)
        self._set_status(msg, "#F59E0B")

    def _on_render_error(self, title: str, err: str):
        self._set_status(title, "#F43F5E")
        QMessageBox.critical(self, title, f"{title}：{err}")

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
        return render_mv_video(
            audio_path=audio_path,
            visual_path=visual_path,
            cd_cover_path=cd_cover_path,
            song_title=song_title,
            output_path=output_path,
            full_subtitles=full_subtitles,
            style_cfg=style_cfg,
            start_sec=start_sec,
            end_sec=end_sec,
            stage_label=stage_label,
            prog_range=prog_range,
            cancel_event=self.cancel_render_event,
            progress_callback=lambda pct, msg, color: self._signals.progress.emit(pct, msg, color),
            enable_parallel=True,
        )

    # ==================== 設定與工作進度自動記憶（100% 相容舊檔） ====================
    def _collect_settings_dict(self) -> dict:
        return {
            "aspect_ratio": self.cb_aspect.currentText(),
            "wave_style": self.cb_wave_style.currentText(),
            "wave_color": self.cb_color.currentText(),
            "font_size": self.cb_font_size.currentText(),
            "custom_font_path": self.ent_font.text().strip(),
            "subtitle_effect": self.cb_sub_effect.currentText(),
            "sub_backdrop": self.cb_sub_backdrop.currentText(),
            "enable_glow": self.sw_glow.isChecked(),
            "enable_gpu": self.sw_gpu.isChecked(),
            "enable_cd": self.sw_cd.isChecked(),
            "cd_size_label": self.cb_cd_size.currentText(),
            "enable_wave": self.sw_wave.isChecked(),
            "enable_pb": self.sw_pb.isChecked(),
            "bg_dim": self.sl_dim.value(),
            "bg_blur": self.sl_blur.value(),
            "bg_motion": self.cb_bg_motion.currentText(),
            "particle_style": self.cb_particle_style.currentText(),
            "storyboard_transition": self.cb_storyboard_transition.currentText(),
            "enable_vignette": self.sw_vignette.isChecked(),
            "enable_scrim": self.sw_scrim.isChecked(),
            "enable_letterbox": self.sw_letterbox.isChecked(),
            "enable_intro_card": self.sw_intro_card.isChecked(),
            "enable_kinetic_chorus": self.sw_kinetic_chorus.isChecked(),
            "ending_effect": self.cb_ending_effect.currentText(),
            "enable_ending_sfx": self.sw_ending_sfx.isChecked(),
            "ending_sfx_path": self.ent_ending_sfx.text().strip(),
            "enable_end_black_tail": self.sw_end_black_tail.isChecked(),
            "enable_snap": self.sw_snap.isChecked(),
            "cd_offset_x": self.cb_cd_x.currentText(),
            "cd_offset_y": self.cb_cd_y.currentText(),
            "wave_offset_y": self.cb_wave_y.currentText(),
            "pb_offset_x": self.cb_pb_x.currentText(),
            "pb_offset_y": self.cb_pb_y.currentText(),
            "sub_offset_x": self.cb_sub_x.currentText(),
            "sub_offset_y": self.cb_sub_y.currentText(),
            "output_dir": self.ent_output_dir.text().strip(),
            "output_fps": self.cb_fps.currentText(),
            "quality_mode": self.cb_quality.currentText(),
            "align_model": self.cb_align_model.currentText(),
            "align_lang": self.cb_align_lang.currentText(),
            "align_voice_filter": self.sw_voice_filter.isChecked(),
            "align_vocal_sep": self.sw_vocal_sep.isChecked(),
            "align_auto_missing": self.sw_auto_missing.isChecked(),
            "enable_dual_short": self.sw_dual_short.isChecked(),
            "enable_loudnorm": self.sw_loudnorm.isChecked(),
            "export_extras": self.sw_export_extras.isChecked(),
            "enable_watermark": self.sw_watermark.isChecked(),
            "watermark_path": self.ent_watermark.text().strip(),
            "watermark_size_pct": self.sl_wm_size.value(),
            "watermark_opacity": self.sl_wm_opacity.value(),
            "watermark_offset_x_val": self.watermark_offset_x_val,
            "watermark_offset_y_val": self.watermark_offset_y_val,
            "short_watermark_offset_x_val": self.short_watermark_offset_x_val,
            "short_watermark_offset_y_val": self.short_watermark_offset_y_val,
            "short_visual_path": self.ent_short_visual.text().strip(),
            "short_start_str": self.ent_short_start.text().strip(),
            "short_end_str": self.ent_short_end.text().strip(),
            "short_font_size": self.cb_short_fsize.currentText(),
            "short_sub_backdrop": self.cb_short_backdrop.currentText(),
            "short_wave_style": (
                "follow"
                if "跟隨" in self.cb_short_wave_style.currentText()
                else normalize_wave_style_key(self.cb_short_wave_style.currentText())
            ),
            "preset_keep_layout": self.sw_preset_keep_layout.isChecked(),
            "short_enable_cd": self.sw_short_cd.isChecked(),
            "short_enable_wave": self.sw_short_wave.isChecked(),
            "short_enable_pb": self.sw_short_pb.isChecked(),
            "short_enable_fade": self.sw_short_fade.isChecked(),
            "short_loop_preview": self.sw_short_loop.isChecked(),
            "short_enable_cta": self.sw_short_cta.isChecked(),
            "short_show_yt_guide": self.sw_short_yt_guide.isChecked(),
            "short_cta_style": self.cb_short_cta_style.currentText(),
            "short_cta_timing": self.cb_short_cta_timing.currentText(),
            "short_cd_offset_x_val": self.short_cd_offset_x_val,
            "short_cd_offset_y_val": self.short_cd_offset_y_val,
            "short_pb_offset_x_val": self.short_pb_offset_x_val,
            "short_pb_offset_y_val": self.short_pb_offset_y_val,
            "short_sub_offset_x_val": self.short_sub_offset_x_val,
            "short_sub_offset_y_val": self.short_sub_offset_y_val,
            "short_wave_offset_y_val": self.short_wave_offset_y_val,
            "short_cta_offset_x_val": self.short_cta_offset_x_val,
            "short_cta_offset_y_val": self.short_cta_offset_y_val,
            "short_cta_sub_offset_x_val": self.short_cta_sub_offset_x_val,
            "short_cta_sub_offset_y_val": self.short_cta_sub_offset_y_val,
            "gemini_use_vertexai": bool(self.gemini_use_vertexai),
            "gemini_gcp_project": self.gemini_gcp_project,
            "gemini_gcp_location": self.gemini_gcp_location,
        }

    def _apply_settings_dict(self, data: dict):
        data = migrate_config_for_ui(data)
        self._suppress_ui_events = True
        try:
            def _set_cb(cb: QComboBox, key: str):
                if key in data and cb.findText(str(data[key])) >= 0:
                    cb.setCurrentText(str(data[key]))

            def _set_font_cb(cb: QComboBox, key: str):
                if key not in data:
                    return
                val = data[key]
                if cb.findText(str(val)) >= 0:
                    cb.setCurrentText(str(val))
                    return
                f_int = parse_font_size_int(val, 50)
                labels = [cb.itemText(i) for i in range(cb.count())]
                matched = match_font_size_label(f_int, labels)
                if cb.findText(matched) >= 0:
                    cb.setCurrentText(matched)

            _set_cb(self.cb_aspect, "aspect_ratio")
            _set_cb(self.cb_wave_style, "wave_style")
            _set_cb(self.cb_color, "wave_color")
            _set_font_cb(self.cb_font_size, "font_size")
            _set_cb(self.cb_sub_effect, "subtitle_effect")
            _set_cb(self.cb_sub_backdrop, "sub_backdrop")
            _set_cb(self.cb_cd_size, "cd_size_label")
            _set_cb(self.cb_fps, "output_fps")
            _set_cb(self.cb_quality, "quality_mode")
            _set_cb(self.cb_align_lang, "align_lang")
            _set_font_cb(self.cb_short_fsize, "short_font_size")
            _set_cb(self.cb_short_backdrop, "short_sub_backdrop")
            if "short_wave_style" in data and hasattr(self, "cb_short_wave_style"):
                raw_sws = str(data.get("short_wave_style") or "").strip()
                if not raw_sws or raw_sws == "follow" or "跟隨" in raw_sws:
                    self.cb_short_wave_style.setCurrentText("跟隨主片樣式")
                else:
                    from core.config import key_to_label
                    lbl_sws = key_to_label("wave_style", raw_sws, "")
                    if lbl_sws and self.cb_short_wave_style.findText(lbl_sws) >= 0:
                        self.cb_short_wave_style.setCurrentText(lbl_sws)
            _set_cb(self.cb_short_cta_style, "short_cta_style")
            _set_cb(self.cb_short_cta_timing, "short_cta_timing")
            _set_cb(self.cb_bg_motion, "bg_motion")
            _set_cb(self.cb_particle_style, "particle_style")
            _set_cb(self.cb_storyboard_transition, "storyboard_transition")
            _set_cb(self.cb_ending_effect, "ending_effect")
            if hasattr(self, "cb_short_ending_effect"):
                self.cb_short_ending_effect.setCurrentText(self.cb_ending_effect.currentText())

            if "align_model" in data:
                saved_key = str(data["align_model"]).split()[0].strip()
                for i in range(self.cb_align_model.count()):
                    if self.cb_align_model.itemText(i).startswith(saved_key + " "):
                        self.cb_align_model.setCurrentIndex(i)
                        break

            if "custom_font_path" in data:
                self.ent_font.setText(str(data["custom_font_path"] or ""))
            if "ending_sfx_path" in data and (not data["ending_sfx_path"] or os.path.exists(data["ending_sfx_path"])):
                self.ent_ending_sfx.setText(str(data["ending_sfx_path"] or ""))
            if "watermark_path" in data and (not data["watermark_path"] or os.path.exists(data["watermark_path"])):
                self.ent_watermark.setText(str(data["watermark_path"] or ""))
            if "watermark_size_pct" in data:
                self.sl_wm_size.setValue(max(6, min(28, int(data["watermark_size_pct"]))))
                self.lbl_wm_size_val.setText(f"{self.sl_wm_size.value()}%")
            if "watermark_opacity" in data:
                self.sl_wm_opacity.setValue(max(15, min(100, int(data["watermark_opacity"]))))
                self.lbl_wm_opacity_val.setText(f"{self.sl_wm_opacity.value()}%")
            if "output_dir" in data:
                self.ent_output_dir.setText(resolve_valid_output_dir(str(data.get("output_dir") or ""), create_if_missing=False))
            else:
                self.ent_output_dir.setText(get_default_desktop_dir())
            if "short_visual_path" in data and (not data["short_visual_path"] or os.path.exists(data["short_visual_path"])):
                self.ent_short_visual.setText(str(data["short_visual_path"] or ""))
            if "short_start_str" in data:
                self.ent_short_start.setText(str(data["short_start_str"]))
            if "short_end_str" in data:
                self.ent_short_end.setText(str(data["short_end_str"]))
            if "gemini_api_key" in data:
                self.gemini_api_key = str(data.get("gemini_api_key") or "").strip()
            if "gemini_use_vertexai" in data:
                self.gemini_use_vertexai = bool(data.get("gemini_use_vertexai"))
            if "gemini_gcp_project" in data:
                self.gemini_gcp_project = str(data.get("gemini_gcp_project") or "").strip()
            if "gemini_gcp_location" in data:
                self.gemini_gcp_location = str(data.get("gemini_gcp_location") or "global").strip() or "global"

            for sw, key in [
                (self.sw_glow, "enable_glow"),
                (self.sw_gpu, "enable_gpu"),
                (self.sw_cd, "enable_cd"),
                (self.sw_wave, "enable_wave"),
                (self.sw_pb, "enable_pb"),
                (self.sw_vignette, "enable_vignette"),
                (self.sw_scrim, "enable_scrim"),
                (self.sw_letterbox, "enable_letterbox"),
                (self.sw_intro_card, "enable_intro_card"),
                (self.sw_kinetic_chorus, "enable_kinetic_chorus"),
                (self.sw_ending_sfx, "enable_ending_sfx"),
                (self.sw_end_black_tail, "enable_end_black_tail"),
                (self.sw_snap, "enable_snap"),
                (self.sw_voice_filter, "align_voice_filter"),
                (self.sw_vocal_sep, "align_vocal_sep"),
                (self.sw_auto_missing, "align_auto_missing"),
                (self.sw_dual_short, "enable_dual_short"),
                (self.sw_loudnorm, "enable_loudnorm"),
                (self.sw_watermark, "enable_watermark"),
                (self.sw_export_extras, "export_extras"),
                (self.sw_short_cd, "short_enable_cd"),
                (self.sw_short_wave, "short_enable_wave"),
                (self.sw_short_pb, "short_enable_pb"),
                (self.sw_short_fade, "short_enable_fade"),
                (self.sw_short_loop, "short_loop_preview"),
                (self.sw_short_cta, "short_enable_cta"),
                (self.sw_short_yt_guide, "short_show_yt_guide"),
                (self.sw_preset_keep_layout, "preset_keep_layout"),
            ]:
                if key in data:
                    sw.setChecked(bool(data[key]))

            if "bg_dim" in data:
                self.sl_dim.setValue(int(data["bg_dim"]))
            if "bg_blur" in data:
                self.sl_blur.setValue(int(data["bg_blur"]))

            for cb, key in [
                (self.cb_cd_x, "cd_offset_x"),
                (self.cb_cd_y, "cd_offset_y"),
                (self.cb_wave_y, "wave_offset_y"),
                (self.cb_pb_x, "pb_offset_x"),
                (self.cb_pb_y, "pb_offset_y"),
                (self.cb_sub_x, "sub_offset_x"),
                (self.cb_sub_y, "sub_offset_y"),
            ]:
                if key in data:
                    cb.setCurrentText(str(data[key]))

            for attr in (
                "short_cd_offset_x_val", "short_cd_offset_y_val",
                "short_pb_offset_x_val", "short_pb_offset_y_val",
                "short_sub_offset_x_val", "short_sub_offset_y_val",
                "short_wave_offset_y_val",
                "short_cta_offset_x_val", "short_cta_offset_y_val",
                "short_cta_sub_offset_x_val", "short_cta_sub_offset_y_val",
                "watermark_offset_x_val", "watermark_offset_y_val",
                "short_watermark_offset_x_val", "short_watermark_offset_y_val",
            ):
                if attr in data:
                    setattr(self, attr, int(data[attr]))
        finally:
            self._suppress_ui_events = False

        W_main, H_main = get_canvas_size(normalize_aspect_key(self.cb_aspect.currentText()))
        cd_diam = CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200)

        self.cd_offset_x_val, self.cd_offset_y_val = clamp_element_offset(
            "cd", W_main, H_main, self._parse_offset(self.cb_cd_x.currentText()), self._parse_offset(self.cb_cd_y.currentText()), cd_diam
        )
        self.sub_offset_x_val, self.sub_offset_y_val = clamp_element_offset(
            "sub", W_main, H_main, self._parse_offset(self.cb_sub_x.currentText()), self._parse_offset(self.cb_sub_y.currentText()), cd_diam
        )
        self.pb_offset_x_val, self.pb_offset_y_val = clamp_element_offset(
            "pb", W_main, H_main, self._parse_offset(self.cb_pb_x.currentText()), self._parse_offset(self.cb_pb_y.currentText()), cd_diam
        )
        _, raw_wy = clamp_element_offset("wave", W_main, H_main, 0, self._parse_offset(self.cb_wave_y.currentText()), cd_diam)
        self.wave_offset_y_val = max(-450, min(450, raw_wy))
        self._sync_offset_combos()

        self.short_cd_offset_x_val, self.short_cd_offset_y_val = clamp_element_offset(
            "cd", 1080, 1920, self.short_cd_offset_x_val, self.short_cd_offset_y_val, cd_diam
        )
        self.short_sub_offset_x_val, self.short_sub_offset_y_val = clamp_element_offset(
            "sub", 1080, 1920, self.short_sub_offset_x_val, self.short_sub_offset_y_val, cd_diam
        )
        self.short_pb_offset_x_val, self.short_pb_offset_y_val = clamp_element_offset(
            "pb", 1080, 1920, self.short_pb_offset_x_val, self.short_pb_offset_y_val, cd_diam
        )
        _, raw_swy = clamp_element_offset("wave", 1080, 1920, 0, self.short_wave_offset_y_val, cd_diam)
        self.short_wave_offset_y_val = max(-650, min(550, raw_swy))
        self.short_cta_offset_x_val, self.short_cta_offset_y_val = clamp_element_offset(
            "cta_like", 1080, 1920, self.short_cta_offset_x_val, self.short_cta_offset_y_val, cd_diam
        )
        self.short_cta_sub_offset_x_val, self.short_cta_sub_offset_y_val = clamp_element_offset(
            "cta_sub", 1080, 1920, self.short_cta_sub_offset_x_val, self.short_cta_sub_offset_y_val, cd_diam
        )
        if hasattr(self, "canvas") and hasattr(self, "sw_short_yt_guide"):
            self.canvas.set_yt_shorts_guide(self.sw_short_yt_guide.isChecked())

        self.lbl_dim_val.setText(f"{self.sl_dim.value()}%")
        self.lbl_blur_val.setText(f"{self.sl_blur.value()} px")
        swy = self.short_wave_offset_y_val
        self.sl_short_wave_y.setValue(swy)
        self.lbl_short_wave_y.setText(f"{swy:+d} px" if swy != 0 else "0 px")
        self._update_res_pill()

    def save_last_config(self):
        cfg_v2 = normalize_config_for_save(self._collect_settings_dict())
        save_json_atomic(CONFIG_FILE, cfg_v2, compact=False)
        # API Key 一律以 Windows DPAPI 加密存於 OneDrive 之外的 %LOCALAPPDATA%\DreamerStudioPro\secrets.json
        save_gemini_api_key_secret(self.gemini_api_key)

    def load_last_config(self):
        data = load_json_safe(CONFIG_FILE)
        had_legacy_plain_key = False
        legacy_plain_key = ""
        if data:
            if "gemini_api_key" in data:
                had_legacy_plain_key = True
                legacy_plain_key = str(data.get("gemini_api_key") or "").strip()
            try:
                self._apply_settings_dict(data)
            except Exception:
                logger.exception("套用設定檔失敗：%s", CONFIG_FILE)

        # 優先從本機加密機密檔載入 API Key；若偵測到舊版明文 Key 殘留在 dreamer_config.json，立即遷移並抹除
        sec_key = load_gemini_api_key_secret()
        if sec_key:
            self.gemini_api_key = sec_key
        elif legacy_plain_key:
            self.gemini_api_key = legacy_plain_key
            save_gemini_api_key_secret(legacy_plain_key)

        if had_legacy_plain_key and data is not None:
            cleaned = normalize_config_for_save(data)
            save_json_atomic(CONFIG_FILE, cleaned, compact=False)

    def _has_meaningful_session(self, data: Optional[dict]) -> bool:
        if not isinstance(data, dict):
            return False
        return bool(
            str(data.get("audio_path") or "").strip()
            or str(data.get("lyrics_text") or "").strip()
            or str(data.get("song_title") or "").strip()
        )

    def _prepare_startup_session(self):
        """啟動時檢查上次工作區：若有內容且在互動模式下，改由啟動對話框詢問是否開全新工作區。"""
        data = load_json_safe(SESSION_FILE)
        if not self._has_meaningful_session(data):
            return
        if self._prompt_session_enabled:
            self._pending_startup_session = data
        else:
            self.load_session_state(preloaded=data)

    def _prompt_startup_session_dialog(self):
        data = self._pending_startup_session
        self._pending_startup_session = None
        if not data:
            return
        audio_path = str(data.get("audio_path") or "").strip()
        audio_name = os.path.basename(audio_path) if audio_path else ""
        song_title = str(data.get("song_title") or "").strip()
        raw_lrc = str(data.get("lyrics_text") or "").strip()
        lyric_count = len([ln for ln in raw_lrc.splitlines() if ln.strip()]) if raw_lrc else 0
        last_rendered = bool(data.get("last_rendered", False))
        last_rendered_at = str(data.get("last_rendered_at") or "").strip()

        dlg = SessionChoiceDialog(
            song_title=song_title,
            lyric_count=lyric_count,
            audio_name=audio_name,
            last_rendered=last_rendered,
            last_rendered_at=last_rendered_at,
            parent=self,
        )
        res = dlg.exec()
        if res == dlg.DialogCode.Accepted and dlg.result_action == "new":
            self.start_new_workspace(confirm=False, keep_style=dlg.keep_style, persist=True)
        else:
            self.load_session_state(preloaded=data)

    def start_new_workspace(self, confirm: bool = True, keep_style: bool = True, persist: bool = True):
        """清空目前歌曲素材、歌詞、對齊快取與時間軸，開啟乾淨的全新工作區。"""
        if self.is_aligning or self.is_rendering:
            QMessageBox.warning(self, "任務進行中", "請先等待或取消目前的對齊／渲染任務，再開啟新工作區。")
            return

        has_unsaved = bool(
            (self.ent_audio.text().strip() or self.txt_lyrics.toPlainText().strip())
            and not self.session_rendered
        )
        if confirm and has_unsaved:
            reply = QMessageBox.question(
                self,
                "開啟全新工作區",
                "目前工作區尚未輸出影片，確定要清空素材與歌詞並開啟全新工作區嗎？\n（你的字體、色系與排版風格設定都會保留）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        self.stop_preview_playback()
        self._close_preview_video()
        if self.txt_lyrics.toPlainText().strip() or self.ent_song_title.text().strip():
            self._push_undo_snapshot("開啟全新工作區")

        self._suppress_ui_events = True
        try:
            self.ent_audio.clear()
            self.ent_visual.clear()
            self.ent_short_visual.clear()
            self.ent_cd_cover.clear()
            self.ent_song_title.clear()
            self.txt_lyrics.clear()
            self.ent_short_start.setText("00:00.0")
            self.ent_short_end.setText("00:30.0")
        finally:
            self._suppress_ui_events = False

        self.audio_duration = 0.0
        self.preview_time = 0.0
        self.cached_audio_data = None
        self.cached_wave_envelope = None
        self.cached_bg_raw = None
        self.cached_bg_size = None
        self.cached_short_bg_raw = None
        self.cached_short_bg_size = None
        self.cached_bg_treated_key = None
        self.cached_bg_treated_prev = None
        self.rhythm_data = None
        self.storyboard_items = []
        self.storyboard_paths = []
        self.cached_storyboard_raws = []
        self.cached_storyboard_treated = []
        self.cached_storyboard_key = None
        self.storyboard_schedule = []
        self.cached_cd_key = None
        self.cached_cd_assets = None

        self.aligned_lines_cache = []
        self._cached_subs_text = None
        self._cached_subs_cache_id = None
        self._cached_subs = []
        self._cached_subs_with_ln = []
        self._cached_word_map = {}
        self.unmatched_lines = set()
        self.supplemented_lines = set()
        self.last_highlighted_line = None
        self.session_rendered = False
        self.session_rendered_at = ""
        self._apply_unmatched_marks([])
        self._apply_supplemented_marks([])
        self.audio_player.set_audio_data("", None, self.cached_sr, 0.0)

        if not keep_style:
            self.apply_builtin_preset(next(iter(BUILT_IN_PRESETS.keys())), force_full=True)
            self.reset_all_positions()
            self.reset_short_positions()

        self.set_preview_mode("main")
        self._update_timecode(0.0)
        self._refresh_storyboard_info_label()
        self._sync_timeline()
        self._refresh_dual_short_ui()
        self.update_live_preview()
        if persist:
            self.save_session_state()
        self._set_status("✨ 已開啟全新工作區（視覺風格設定已保留）" if keep_style else "✨ 已開啟全新工作區（已重設預設風格）", "#34D399")

    def save_session_state(self):
        payload = {
            "audio_path": self.ent_audio.text().strip(),
            "visual_path": self.ent_visual.text().strip(),
            "cd_cover_path": self.ent_cd_cover.text().strip(),
            "song_title": self.ent_song_title.text().strip(),
            "lyrics_text": self.txt_lyrics.toPlainText().strip(),
            "aligned_lines_cache": self.aligned_lines_cache,
            "unmatched_lines": sorted(self.unmatched_lines),
            "supplemented_lines": sorted(self.supplemented_lines),
            "last_rendered": bool(self.session_rendered),
            "last_rendered_at": self.session_rendered_at,
            "storyboard_paths": list(self.storyboard_paths),
            "storyboard_items": [dict(it) for it in self.storyboard_items],
        }
        save_json_atomic(SESSION_FILE, payload, compact=True)

    def load_session_state(self, preloaded: Optional[dict] = None):
        data = preloaded if preloaded is not None else load_json_safe(SESSION_FILE)
        if not data:
            return
        try:
            self._suppress_ui_events = True
            try:
                self.session_rendered = bool(data.get("last_rendered", False))
                self.session_rendered_at = str(data.get("last_rendered_at") or "").strip()
                if data.get("song_title"):
                    self.ent_song_title.setText(data["song_title"])
                if data.get("cd_cover_path") and os.path.exists(data["cd_cover_path"]):
                    self.ent_cd_cover.setText(data["cd_cover_path"])
                if data.get("visual_path") and os.path.exists(data["visual_path"]):
                    self.ent_visual.setText(data["visual_path"])
                    self.load_visual_cache(data["visual_path"])
                if data.get("audio_path") and os.path.exists(data["audio_path"]):
                    self.ent_audio.setText(data["audio_path"])
                    self.load_audio_cache(data["audio_path"])
                if data.get("aligned_lines_cache"):
                    self.aligned_lines_cache = data["aligned_lines_cache"]
                if data.get("lyrics_text"):
                    self.txt_lyrics.setPlainText(data["lyrics_text"])
                    if data.get("unmatched_lines"):
                        self._apply_unmatched_marks(data["unmatched_lines"])
                    if data.get("supplemented_lines"):
                        self._apply_supplemented_marks(data["supplemented_lines"])
                sv = self.ent_short_visual.text().strip()
                if sv and os.path.exists(sv):
                    self.load_short_visual_cache(sv)
                sb_items_saved = data.get("storyboard_items") or []
                sb_saved = data.get("storyboard_paths") or []
                if sb_items_saved:
                    self.storyboard_items = [
                        it for it in sb_items_saved
                        if isinstance(it, dict) and it.get("path") and os.path.exists(it["path"])
                    ][:8]
                    self.storyboard_paths = [it["path"] for it in self.storyboard_items]
                    self._reload_storyboard_cache()
                    self._refresh_storyboard_schedule()
                elif sb_saved:
                    self.storyboard_items = [
                        {"path": p, "start_sec": None} for p in sb_saved if p and os.path.exists(p)
                    ][:8]
                    self.storyboard_paths = [it["path"] for it in self.storyboard_items]
                    self._reload_storyboard_cache()
                    self._refresh_storyboard_schedule()
                else:
                    self._refresh_storyboard_info_label()
            finally:
                self._suppress_ui_events = False
            self._sync_timeline()
            self._refresh_dual_short_ui()
            self.update_live_preview()
        except Exception:
            logger.exception("載入工作進度檔失敗：%s", SESSION_FILE)

    def save_preset(self):
        path, _ = QFileDialog.getSaveFileName(self, "儲存風格設定檔", "dreamer_preset.json", "JSON 風格設定檔 (*.json)")
        if path:
            cfg_v2 = normalize_config_for_save(self._collect_settings_dict())
            # 匯出可分享的風格預設集時，嚴格剔除本機私密 API Key，避免外洩！
            cfg_v2.pop("gemini_api_key", None)
            if save_json_atomic(path, cfg_v2, compact=False):
                QMessageBox.information(self, "成功", "風格預設集已成功儲存！")
            else:
                QMessageBox.critical(self, "錯誤", "風格預設集寫入失敗，詳見 dreamer.log。")

    def load_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, "載入風格設定檔", "", "JSON 風格設定檔 (*.json)")
        if path and os.path.exists(path):
            try:
                data = load_json_safe(path)
                if not data:
                    raise ValueError("無法解析 JSON 設定檔內容")
                # 匯入外部風格檔時絕不覆寫本機自己的 Gemini API Key
                data.pop("gemini_api_key", None)
                self._apply_settings_dict(data)
                self._refresh_color_swatch()
                self._on_aspect_changed()
                self._refresh_dual_short_ui()
                QMessageBox.information(self, "成功", "風格預設集載入完成！")
            except Exception as e:
                logger.exception("載入風格預設集失敗：%s", path)
                QMessageBox.critical(self, "錯誤", f"設定檔載入失敗：{str(e)}")

    def closeEvent(self, event):
        self.cancel_render_event.set()
        self.cancel_align_event.set()
        self.stop_preview_playback()
        self._close_preview_video()
        if self.txt_lyrics.toPlainText().strip() or self.ent_song_title.text().strip():
            self._push_undo_snapshot("開啟全新工作區")
        self.audio_player.cleanup()
        self.save_last_config()
        self.save_session_state()
        super().closeEvent(event)


def launch_studio_app():
    multiprocessing.freeze_support()
    setup_logging()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STUDIO_QSS)
    win = DreamerStudioWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    launch_studio_app()
