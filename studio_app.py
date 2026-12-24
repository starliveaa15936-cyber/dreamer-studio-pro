# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — PyQt6 現代影音剪輯工作室主程式
參考 CapCut Pro × Suno Studio × Linear 三區專業剪輯檯架構：
- 頂部極簡指令列（品牌徽章 + 風格存讀 + 右上角極速／高畫質雙核心匯出鍵）
- 左側加入素材、歌詞、風格與元素，右側只顯示目前選取對象的設定（studio/settings_panels.py）
- 中右沉浸電影預覽檯（大畫面 16:9 / 9:16 即時切換 + 元件直接拖曳吸附 + 精簡播控與渲染列）
- 底部全寬多軌剪輯時間軸（時間尺規 + 漸層音訊波形 + 逐句可點擊試聽歌詞色塊 + 9:16 綠框區間拉桿）
"""

from datetime import datetime
import json
from copy import deepcopy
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
    QLineEdit, QAbstractSpinBox,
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

# 僅過濾已知第三方套件棄用雜訊，保留專案本身與資源類警告
warnings.filterwarnings("ignore", category=UserWarning, module=r"torch|torchaudio|whisper|faster_whisper|ctranslate2|moviepy")

def VideoFileClip(*args, **kwargs):
    try:
        from moviepy import VideoFileClip as _VFC
    except ImportError:
        from moviepy.editor import VideoFileClip as _VFC
    from core.video_reader import guard_reader
    return guard_reader(_VFC(*args, **kwargs))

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

import ui_theme as theme
from mv_renderer import (
    BUILT_IN_PRESETS,
    CD_SIZE_MAP,
    SHORT_CTA_STYLES,
    SHORT_CTA_TIMINGS,
    SUBTITLE_BACKDROPS,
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
    WheelGuard,
    install_wheel_guard,
    AudioExtendDialog,
    BatchQueueDialog,
    CinemaPreviewCanvas,
    DropLineEdit,
    InsertLyricDialog,
    LrclibSearchDialog,
    LyricsCodeEditor,
    MissingLyricsDialog,
    PlainComboBox,
    PreflightDialog,
    ProjectManagerDialog,
    SessionChoiceDialog,
    StoryboardEditorDialog,
    StudioProxyStyle,
    StudioTimelineWidget,
    ToggleSwitch,
    WordTimingEditorDialog,
    make_card,
)


from core.audio_io import load_audio_mono_ffmpeg, separate_stems_demucs
from core.audio_mixer import (
    default_audio_mix_config,
    has_active_ambient,
    is_mix_active,
    is_video_file_path,
    mix_audio_arrays,
    needs_stems,
    normalize_audio_mix_config,
    normalize_volume_curve,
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
from core.preview_video import proxies
from core.projects import BatchRenderQueue, ProjectLibrary
from core.updater import APP_VERSION, check_github_update
from core.config import (
    clamp_element_offset,
    format_offset_px,
    get_config_paths,
    get_default_desktop_dir,
    is_bg_motion_static,
    label_to_key,
    load_json_safe,
    match_font_size_label,
    resolve_valid_output_dir,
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
    onsetDone = pyqtSignal(dict)
    alignError = pyqtSignal(str)
    alignCancelled = pyqtSignal()
    missingLyricsDone = pyqtSignal(dict)
    missingLyricsError = pyqtSignal(str)
    realignSingleDone = pyqtSignal(int, dict)
    realignSingleError = pyqtSignal(str)
    renderDone = pyqtSignal(str, list)  # title, outputs
    renderError = pyqtSignal(str, str)  # title, err
    renderCancelled = pyqtSignal(str)
    remotionPreviewDone = pyqtSignal(str)
    remotionPreviewError = pyqtSignal(str)
    previewFrameReady = pyqtSignal()
    workerFinished = pyqtSignal(str)  # "align" or "render"


from studio import AlignMixin, CompilationMixin, PreviewMixin, ProjectMixin, RenderMixin


from studio.pictures import PictureStore, StyleGrid, add_choice_pictures
from studio.settings_panels import PICTURE_PARTS, SettingsPanels
from studio.start_guide import StartGuide
from studio.workspace import ElementRow, nav_button
from studio.export_dialog import ExportDialog
from studio.prelude_preview import PreludePreview
from studio.video_lane import VideoLane
from studio.extra_tracks import OverlayLane, SoundLane


class DreamerStudioWindow(SettingsPanels, CompilationMixin, ProjectMixin, RenderMixin, AlignMixin, PreviewMixin, QMainWindow):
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
        self.extra_short_clips: List[dict] = []  # [{"start": float, "end": float, "label": str, "visual_path": str}, ...]
        self.active_short_index: int = 0  # 0=S1 主切片, 1=S2 第一支額外切片, ...
        self._extra_short_rows: List[dict] = []
        self._cached_short_bg_path: str = ""
        self.local_translate_url: str = "http://localhost:11434/v1"
        self.local_translate_model: str = "qwen2.5:7b"
        self.local_translate_lang: str = "繁體中文（台灣慣用語）"
        self.local_translate_bilingual: bool = True
        self.preview_time: float = 0.0
        self.cached_sr: int = 22050
        self.cached_audio_data: Optional[np.ndarray] = None
        self.cached_wave_envelope: Optional[np.ndarray] = None

        self.cached_bg_raw: Optional[Image.Image] = None
        self.cached_bg_orig: Optional[Image.Image] = None
        self.cached_bg_size: Optional[Tuple[int, int]] = None
        self.cached_short_bg_raw: Optional[Image.Image] = None
        self.cached_short_bg_orig: Optional[Image.Image] = None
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
        self.intro_card_offset_x_val = 0
        self.intro_card_offset_y_val = 0
        self.short_intro_card_offset_x_val = 0
        self.short_intro_card_offset_y_val = 0

        self.last_sub_bbox = None
        self.last_cd_bbox = None
        self.last_pb_bbox = None
        self.last_wave_bbox = None
        self.last_cta_like_bbox = None
        self.last_cta_sub_bbox = None
        self.last_watermark_bbox = None
        self.last_intro_card_bbox = None
        self._opener_shown = False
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
        self.pictures = PictureStore(self)
        self.preview_sub_cache = SubtitleLayerCache(max_items=32)
        self.preview_peak_tracker = PeakHoldTracker(72)
        self.audio_player = AudioPreviewPlayer()
        self.audio_mix_cfg: dict = default_audio_mix_config()
        self.overlay_items: List[dict] = []
        self.sfx_items: List[dict] = []
        self.stems_source_path: str = ""
        self.stems_vocals_path: str = ""
        self.stems_inst_path: str = ""
        self.cached_vocals_mono: Optional[np.ndarray] = None
        self.cached_inst_mono: Optional[np.ndarray] = None
        self.cached_bg_audio_path: str = ""
        self.cached_bg_audio_mono: Optional[np.ndarray] = None
        self._is_separating_stems: bool = False
        self._remotion_preview_cancel = threading.Event()
        self._curve_gesture = False
        self._stems_cancel = threading.Event()
        self.is_aligning = False
        self.is_rendering = False
        self._close_confirmed = False
        self._scrubbing = False
        proxies.busy = lambda: self.is_rendering or self.is_aligning
        self.cancel_render_event = threading.Event()
        self.cancel_align_event = threading.Event()
        self._scrub_was_playing = False
        self._snippet_stop_at: Optional[float] = None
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

        # 30fps 播放定時器 & 預覽節流計時器
        self.prelude_preview = PreludePreview(self)
        self._mix_timer = QTimer(self)
        self._mix_timer.setSingleShot(True)
        self._mix_timer.setInterval(180)
        self._mix_timer.timeout.connect(self._apply_audio_mix_to_preview)
        self._play_timer = QTimer(self)
        self._play_timer.setInterval(33)
        self._play_timer.timeout.connect(self._on_playback_tick)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(120)
        self._debounce_timer.timeout.connect(self._on_debounced_lyrics_change)

        self._gpu_info_ready = False  # 建 UI 時「推論引擎」先顯示偵測中，不在主執行緒載入 ctranslate2/torch
        install_wheel_guard()  # 捲動面板時，滑過下拉選單／滑桿不會誤改數值（需先點選才吃滾輪）
        self._build_ui()
        WheelGuard.guard_existing(self)
        self._start_background_gpu_detection()
        self._setup_shortcuts()
        # 載入使用者設定前先留一份出廠預設，供批次佇列補齊舊專案缺少的欄位
        self._default_settings = normalize_config_for_save(self._collect_settings_dict())
        self.load_last_config()
        self._prepare_startup_session()
        self.sync_guide()
        self._update_steps()
        self._show_missing()
        for field in (self.ent_audio, self.ent_visual, self.ent_song_title):
            field.textChanged.connect(self._update_steps)
        self.txt_lyrics.textChanged.connect(self._update_steps)
        self.recovery_timer = QTimer(self)
        self.recovery_timer.setInterval(30000)
        self.recovery_timer.timeout.connect(self._checkpoint)
        self.recovery_timer.timeout.connect(self._show_missing)
        self.recovery_timer.start()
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

        self.vertical_split = QSplitter(Qt.Orientation.Vertical)
        self.vertical_split.setChildrenCollapsible(False)
        root_lay.addWidget(self.vertical_split, 1)
        workspace = QWidget()
        row = QHBoxLayout(workspace)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(1)
        # Lyrics first: other pages read the lyric box while they are being built.
        lyrics = self._build_lyrics_page()
        self._build_inspector_pane()
        self.stage_pane = self._build_stage_pane()
        self.left_pane = self._build_left_pane(lyrics)
        self.columns = QSplitter(Qt.Orientation.Horizontal)
        self.columns.setChildrenCollapsible(False)
        row.addWidget(self.columns, 1)
        self.columns.addWidget(self.left_pane)
        self.columns.addWidget(self.stage_pane)
        self.columns.addWidget(self.inspector_pane)
        # Either side can be dragged shut to give the picture more room.
        self.columns.setCollapsible(0, True)
        self.columns.setCollapsible(2, True)
        self.columns.setStretchFactor(1, 1)
        self.columns.setSizes([308, 844, 304])
        self.vertical_split.addWidget(workspace)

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
        self.timeline.musicClicked.connect(self.open_music)
        self.timeline.lyricClipRangeChanged.connect(self._on_timeline_clip_range_changed)
        self.timeline.trimRequested.connect(self._set_main_trim)
        self.timeline.contextInsertRequested.connect(self.open_insert_lyric_dialog)
        self.timeline.contextStampCursorRequested.connect(self._stamp_cursor_line_to_time)
        self.timeline.contextDetectMissingRequested.connect(self.start_missing_lyrics_at_time)
        self.timeline.contextEditClipRequested.connect(self._edit_lyric_line_text)
        self.timeline.contextRealignClipRequested.connect(self.start_realign_single_line)
        self.timeline.contextDeleteClipRequested.connect(self._delete_lyric_line_by_no)
        self.timeline.shortRangeChanged.connect(self._on_timeline_short_range_dragged)
        self.timeline.extraShortRangeChanged.connect(self._on_timeline_extra_short_range_dragged)
        self.timeline.shortSlotClicked.connect(self._on_timeline_short_slot_clicked)
        self.timeline.volumeCurveChanged.connect(self._on_timeline_vol_curve_changed)
        self.timeline.volumeCurveFinished.connect(self._on_timeline_vol_curve_finished)
        self.video_lane = VideoLane(self)
        self.overlay_lane, self.sound_lane = OverlayLane(self), SoundLane(self)
        for name, lane in (("clip", self.video_lane), ("overlay", self.overlay_lane), ("sound", self.sound_lane)):
            self._add_page(name, lane.inspector)
        add_choice_pictures(self)
        tl_lay.addWidget(self.video_lane.toolbar)
        tl_lay.addWidget(self.overlay_lane)
        tl_lay.addWidget(self.video_lane)
        tl_lay.addWidget(self.sound_lane)
        tl_lay.addWidget(self.timeline)

        self.vertical_split.addWidget(timeline_dock)
        self.vertical_split.setStretchFactor(0, 1)
        self.vertical_split.setSizes([650, 275])
        self.guide = StartGuide(self)
        root_lay.addWidget(self.guide, 1)
        self.show_guide(False)
        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(16, 16)
        self._show_left("素材")
        self.select("video")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.select("video")
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "grip"):
            self.grip.move(self.width() - 16, self.height() - 16)
            self.grip.raise_()

    def _show_left(self, name):
        """Open one of the four pages for adding things: 素材, 歌詞, 風格 or 元素."""
        self.show_guide(False)
        self._reopen(self.left_pane, 0, 308)
        self.left_stack.setCurrentWidget(self._left_pages[name])
        for key, btn in self._left_btns.items():
            btn.setChecked(key == name)

    def show_guide(self, on):
        """An empty project shows three steps instead of the editor."""
        if on:
            self.guide.refresh()
        if on == self.guide.isVisibleTo(self) and on != self.vertical_split.isVisibleTo(self):
            return
        for part in (self.vertical_split, self.mode_segment, self.btn_go_export):
            part.setVisible(not on)
        self.guide.setVisible(on)
        if not on:
            QTimer.singleShot(0, self.update_live_preview)  # The canvas has a size again.

    def sync_guide(self):
        """Another project is open: guide the way if there is nothing in it yet."""
        self.show_guide(not (
            self.ent_audio.text().strip() or self.ent_visual.text().strip() or self.txt_lyrics.toPlainText().strip()
            or self.storyboard_items or self.overlay_items or self.sfx_items or self.media_bin.paths))

    def finish_guide(self):
        self._show_left("歌詞")
        self.select("video")
        if not self._get_cached_subtitles()[0]:
            QTimer.singleShot(0, lambda: self._set_status(  # After the message about the file that was just added.
                "歌詞還沒有時間，按左側的「自動對時」就會跟著音樂出現", theme.INFO))

    def _reopen(self, pane, index, width):
        """Bring back a side panel that was hidden or dragged shut."""
        pane.show()
        if hasattr(self, "columns") and self.isVisible() and self.columns.sizes()[index] == 0:
            sizes = self.columns.sizes()
            sizes[index], sizes[1] = width, max(340, sizes[1] - width)
            self.columns.setSizes(sizes)

    def _update_steps(self):
        audio = bool(self.ent_audio.text().strip())
        visual = bool(self.ent_visual.text().strip() or self.storyboard_items)
        lyrics = bool(self.txt_lyrics.toPlainText().strip())
        self.step_menu.setTitle("製作步驟  ·  " + ("選音樂" if not audio else "放畫面" if not visual else "校對" if lyrics else "加歌詞"))
        title = self.ent_song_title.text().strip() or "未命名作品"
        self.project_name.setText(self.project_name.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 220))
        self.project_name.setToolTip(title)
        if self.guide.isVisibleTo(self) and not self._suppress_ui_events:
            self.guide.refresh()

    def _show_missing(self):
        missing = len(self.media_bin.missing_paths())
        self.btn_missing_media.setText(f"找不到 {missing} 個素材")
        self.btn_missing_media.setVisible(bool(missing))

    def _show_steps(self):
        self.step_menu.clear()
        def choose_audio():
            self.reveal(self.ent_audio)
            self._browse_file("音訊 (*.mp3 *.wav *.flac *.m4a *.ogg *.aac)", self._on_audio_selected)
        def show_media():
            self._show_left("素材")
            self.media_bin.choose()
        missing = self.media_bin.missing_paths()
        if missing:
            self.step_menu.addAction(f"需重連 {len(missing)} 個檔案…", self.media_bin.relink_folder)
        steps = [
            ("選擇主音樂", os.path.isfile(self.ent_audio.text()), choose_audio),
            ("匯入圖片與影片，拖到時間軸", bool(self.storyboard_items or self.ent_visual.text()), show_media),
            ("編輯歌詞與對齊（選用）", bool(self.txt_lyrics.toPlainText().strip()), lambda: self._show_left("歌詞")),
            ("預覽並檢查切點", False, self.toggle_preview_playback),
            ("設定輸出與執行健檢", self.session_rendered, self.open_export),
        ]
        for i, (label, done, callback) in enumerate(steps, 1):
            action = self.step_menu.addAction(label if done else f"{i}   {label}", callback)
            if done:
                action.setIcon(theme.icon("check", theme.OK))
            action.setEnabled(not (self.is_aligning or self.is_rendering))
        self.step_menu.addSeparator()
        self.step_menu.addAction("復原最近備份…", self.recover_workspace)

    def _build_title_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("TitleBar")
        bar.setFixedHeight(48)
        bar.installEventFilter(self)
        self._title_bar = bar

        lay = QHBoxLayout(bar)
        lay.setContentsMargins(8, 0, 0, 0)
        lay.setSpacing(8)

        btn_menu = theme.icon_only(QPushButton(), "menu", "主選單")
        btn_menu.setProperty("variant", "ghost")
        btn_menu.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        btn_menu.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_menu.setMenu(self._build_main_menu(btn_menu))
        lay.addWidget(btn_menu)
        self.project_name = QLabel("未命名作品")
        self.project_name.setObjectName("BrandTitle")
        lay.addWidget(self.project_name)
        self.save_state = QLabel("")
        self.save_state.setObjectName("MutedHint")
        self.save_state.setToolTip("每 30 秒檢查一次，有變更就自動備份")
        lay.addWidget(self.save_state)
        self.btn_missing_media = QPushButton()
        self.btn_missing_media.setProperty("variant", "danger")
        self.btn_missing_media.setToolTip("選擇資料夾，重新連結遺失的素材")
        self.btn_missing_media.clicked.connect(lambda: self.media_bin.relink_folder())
        self.btn_missing_media.hide()
        lay.addWidget(self.btn_missing_media)
        lay.addStretch()
        seg = self.mode_segment = QFrame()
        seg.setObjectName("ModeSegment")
        seg.setFixedHeight(40)
        seg_lay = QHBoxLayout(seg)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)
        self.btn_mon_main = QPushButton("橫式主片")
        self.btn_mon_main.setProperty("segBtn", True)
        self.btn_mon_main.setProperty("active", "main")
        self.btn_mon_main.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_mon_main.clicked.connect(lambda: self.set_preview_mode("main"))
        self.btn_mon_short = QPushButton("直式短片")
        self.btn_mon_short.setProperty("segBtn", True)
        self.btn_mon_short.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_mon_short.clicked.connect(lambda: self.set_preview_mode("short"))
        seg_lay.addWidget(self.btn_mon_main)
        seg_lay.addWidget(self.btn_mon_short)
        lay.addWidget(seg)

        # 多支 9:16 切片預覽切換器（有新增第 2 支以上時才顯示）
        self.cb_mon_short_slot = PlainComboBox()
        self.cb_mon_short_slot.setToolTip("切換目前預覽的 9:16 切片時間軸與專屬背景")
        self.cb_mon_short_slot.setFixedWidth(132)
        self.cb_mon_short_slot.currentIndexChanged.connect(self._on_mon_short_slot_changed)
        self.cb_mon_short_slot.hide()
        lay.addWidget(self.cb_mon_short_slot)
        lay.addStretch()
        # 全域復原 / 重做 (Ctrl+Z / Ctrl+Y)
        self.btn_undo = QPushButton()
        self.btn_undo.setProperty("variant", "ghost")
        self.btn_undo.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        self.btn_undo.setToolTip("復原上一步 (Ctrl+Z)")
        theme.icon_only(self.btn_undo, "undo", "復原")
        self.btn_undo.setEnabled(False)
        self.btn_undo.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_undo.clicked.connect(self.perform_undo)
        lay.addWidget(self.btn_undo)

        self.btn_redo = QPushButton()
        self.btn_redo.setProperty("variant", "ghost")
        self.btn_redo.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        self.btn_redo.setToolTip("重做下一步 (Ctrl+Y)")
        theme.icon_only(self.btn_redo, "redo", "重做")
        self.btn_redo.setEnabled(False)
        self.btn_redo.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_redo.clicked.connect(self.perform_redo)
        lay.addWidget(self.btn_redo)

        self.btn_go_export = export = QPushButton("匯出")
        export.setProperty("variant", "primary")
        export.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        export.clicked.connect(lambda: self.open_export())
        lay.addWidget(export)

        lay.addSpacing(4)

        # 視窗控制按鈕
        for name, label, variant, fn in [
            ("minimize", "最小化", "winCtrl", self.showMinimized),
            ("maximize", "最大化", "winCtrl", self._toggle_maximize),
            ("close", "關閉", "winClose", self.close),
        ]:
            b = theme.icon_only(QPushButton(), name, label, size=16)
            b.setProperty("variant", variant)
            b.setFixedSize(42, 48)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(fn)
            if name == "maximize":
                self.btn_max = b
            lay.addWidget(b)

        return bar

    def _build_main_menu(self, parent) -> QMenu:
        """Everything about the project as a whole. Items used while editing stay on the main window."""
        from studio.cinematic_dialog import show_dialog
        menu = QMenu(parent)

        def group(title):
            if not menu.isEmpty():
                menu.addSeparator()
            menu.addAction(title).setEnabled(False)

        group("專案")
        menu.addAction("多歌曲專案庫…", self.open_project_manager_dialog)
        menu.addAction("全新工作區（保留風格）", lambda: self.start_new_workspace(confirm=True, keep_style=True, persist=True))
        menu.addAction("打包專案與素材搬家 (.zip)…", self.export_project_bundle_action)
        menu.addAction("匯入專案搬家包 (.zip)…", self.import_project_bundle_action)
        menu.addAction("按資料夾重新連結遺失素材…", lambda: self.media_bin.relink_folder())
        self.recovery_action = menu.addAction("復原自動備份…", self.recover_workspace)
        group("製作")
        self.step_menu = menu.addMenu("製作步驟")
        self.step_menu.aboutToShow.connect(self._show_steps)
        menu.addAction("批次佇列…", self.open_batch_queue_dialog)
        menu.addAction("長合輯", lambda: self._switch_tab("compilation"))
        menu.addAction("YouTube 上架文案與大字縮圖…", self.open_youtube_publish_dialog)
        menu.addAction("無聲前奏（資料夾監看）…", lambda: show_dialog(self))
        menu.addAction("儲存目前風格設定…", self.save_preset)
        menu.addAction("載入風格設定…", self.load_preset)
        group("說明")
        menu.addAction("快捷鍵", self.show_shortcuts)
        menu.addAction("檢查版本更新", self.check_for_updates_action)
        menu.addAction("關於 Dreamer Studio", self.show_about)
        return menu

    def show_shortcuts(self):
        from studio.help_dialogs import shortcuts_dialog
        dialog = shortcuts_dialog(self)
        dialog.exec()
        dialog.deleteLater()

    def show_about(self):
        QMessageBox.about(self, "關於 Dreamer Studio", f"DS  Dreamer Studio Pro\n版本 {APP_VERSION}")

    def open_export(self, advanced=False):
        if advanced:
            self.export_dialog.show_advanced()
        self.export_dialog.show()
        self.export_dialog.raise_()
        self.export_dialog.activateWindow()

    def dock_activity(self):
        """Put the progress line back under the preview."""
        self.stage_pane.layout().addWidget(self.activity)
        self.activity.show()  # Changing the parent hides a widget.

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
            theme.set_icon(self.btn_max, "maximize", size=16)
        else:
            self.showMaximized()
            theme.set_icon(self.btn_max, "restore", size=16)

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

    def _build_left_pane(self, lyrics) -> QFrame:
        """What can be added to the video: material, words, a style and picture elements."""
        pane = QFrame()
        pane.setObjectName("LeftPane")
        pane.setMinimumWidth(284)
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        tabs = QHBoxLayout()
        tabs.setContentsMargins(8, 0, 8, 0)
        tabs.setSpacing(0)
        self.left_stack = QStackedWidget()
        self._left_pages = {"素材": self.media_bin, "歌詞": lyrics,
                            "風格": self._build_style_page(), "元素": self._build_elements_page()}
        self._left_btns = {}
        for name, page in self._left_pages.items():
            self._left_btns[name] = btn = nav_button(name, lambda _, n=name: self._show_left(n))
            tabs.addWidget(btn)
            self.left_stack.addWidget(page)
        lay.addLayout(tabs)
        lay.addWidget(self.left_stack, 1)
        for cb in self.left_stack.findChildren(QComboBox):
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
        return pane

    @staticmethod
    def _scroll_page(margins=(12, 12, 8, 12), spacing=8) -> Tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(*margins)
        lay.setSpacing(spacing)
        scroll.setWidget(body)
        return scroll, lay

    def _build_style_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 8)
        outer.setSpacing(8)
        scroll, lay = self._scroll_page()
        self.style_grid = StyleGrid(self)
        lay.addWidget(self.style_grid)
        head = QHBoxLayout()
        caption = QLabel("主題配色")
        caption.setObjectName("FieldLabel")
        head.addWidget(caption)
        head.addStretch()
        head.addWidget(self.color_swatch)
        lay.addSpacing(8)
        lay.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.cb_color, 1)
        pick = QPushButton("取色")
        pick.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        pick.setToolTip("從目前主背景圖自動擷取主色調，推薦最搭的雙色漸層主題")
        pick.clicked.connect(lambda: self.auto_match_theme_from_background(quiet=False))
        row.addWidget(pick)
        lay.addLayout(row)
        lay.addStretch()
        outer.addWidget(scroll, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 0, 12, 0)
        foot.addWidget(self.sw_preset_keep_layout)
        outer.addLayout(foot)
        return page

    def _build_elements_page(self) -> QWidget:
        scroll, lay = self._scroll_page(spacing=4)
        particles = QLabel()
        particles.setObjectName("MutedHint")
        self.cb_particle_style.currentTextChanged.connect(lambda t: particles.setText(theme.plain(t)))
        particles.setText(theme.plain(self.cb_particle_style.currentText()))
        self.element_rows = {}
        both = ("main", "short")
        for name, kind, wide, short, state, modes in (
            ("黑膠唱片", "cd", self.sw_cd, self.sw_short_cd, None, both),
            ("聲浪", "wave", self.sw_wave, self.sw_short_wave, None, both),
            ("進度條", "progress", self.sw_pb, self.sw_short_pb, None, both),
            ("歌詞", "lyrics", self.sw_subtitles, None, None, ("main",)),
            ("節拍粒子", "particles", None, None, particles, both),
            ("開場標題卡", "title", self.sw_intro_card, None, None, both),
            ("海報文字", "title", self.sw_poster_overlay, None, None, both),
            ("頻道 Logo", "logo", self.sw_watermark, None, None, both),
            ("電影前奏", "prelude", self.sw_prelude, None, None, ("main",)),
            ("片頭與片尾", "ending", None, None, None, both),
            ("按讚訂閱引導", "cta", None, self.sw_short_cta, None, ("short",)),
        ):
            row = ElementRow(name, kind, lambda _=False, k=kind: self.select(k, reopen=True), wide, short, state, modes)
            row.set_mode("main")
            self.element_rows[name] = row
            lay.addWidget(row)
        lay.addStretch()
        return scroll

    def _make_file_row(self, placeholder: str, file_filter: str, on_pick, clear_cb=None) -> Tuple[QHBoxLayout, DropLineEdit]:
        row = QHBoxLayout()
        row.setSpacing(5)
        ent = DropLineEdit(placeholder=placeholder, read_only=True)
        ent.fileDropped.connect(on_pick)
        row.addWidget(ent, 1)

        btn_b = QPushButton("瀏覽")
        btn_b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_b.clicked.connect(lambda: self._browse_file(file_filter, on_pick))
        row.addWidget(btn_b)

        if clear_cb:
            btn_c = theme.icon_only(QPushButton(), "close", "清除此欄位", size=14)
            btn_c.setFixedSize(theme.CONTROL_H, theme.CONTROL_H)
            btn_c.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_c.clicked.connect(clear_cb)
            row.addWidget(btn_c)
        return row, ent

    def _build_lyrics_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 8)
        outer.setSpacing(8)
        # Scrolls when the review bars and the timing settings are open in a low window.
        scroll, l_lay = self._scroll_page((12, 12, 12, 0))
        outer.addWidget(scroll, 1)

        # 精簡單排歌詞工具列（將偏移微調、逐字微調、清標籤與匯出格式收納至下拉選單，大幅減輕視覺雜訊）
        lrc_tool_row = QHBoxLayout()
        lrc_tool_row.setSpacing(5)

        btn_lrclib = QPushButton("抓歌詞")
        btn_lrclib.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_lrclib.setToolTip("從 LRCLIB 免費公開庫依歌名搜尋同步或純文字歌詞")
        btn_lrclib.clicked.connect(self.open_lrclib_search_dialog)
        lrc_tool_row.addWidget(btn_lrclib, 1)

        btn_imp = QPushButton("匯入")
        btn_imp.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_imp.setToolTip("匯入 .lrc / .srt / .txt 歌詞檔")
        btn_imp.clicked.connect(self.import_lyrics_file)
        lrc_tool_row.addWidget(btn_imp, 1)

        btn_more = theme.icon_only(QPushButton(), "more", "更多歌詞工具")
        btn_more.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        btn_more.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        more = QMenu(btn_more)
        more.setToolTipsVisible(True)
        self.act_missing_lyrics = more.addAction("AI 補漏詞", lambda: self.start_missing_lyrics_thread())
        self.act_missing_lyrics.setToolTip("只掃描已對齊字幕的空白時段。歌詞框空白時執行全曲聽寫。")
        more.addAction("雙語翻譯…", self.open_local_translate_dialog).setToolTip(
            "100% 免費離線雙語翻譯（直連本機 Ollama / LM Studio，保留全部時間軸）")
        self.keep_srt = more.addAction("對時保留匯入字幕的時間")
        self.keep_srt.setCheckable(True)
        self.keep_srt.setChecked(True)
        self.keep_srt.setToolTip("匯入 SRT 後，對齊保留原始行時間，只更新行內字詞。")
        more.addSeparator()
        time_menu = more.addMenu("時間軸")
        time_menu.addAction("AI 局部重對齊目前游標行", lambda: self.start_realign_single_line(self.txt_lyrics.textCursor().blockNumber() + 1))
        time_menu.addAction("只校正起唱點（分離人聲）", self.start_onset_check)
        time_menu.addAction("逐字時間軸微調（0.01s 精度）", self.open_word_timing_editor)
        time_menu.addAction("清理 Suno 結構標籤 ([Verse] / [Chorus])", self.clean_suno_tags_action)
        time_menu.addSeparator()
        for lab, d in [("提前 0.5 秒 (-0.5s)", -0.5), ("提前 0.2 秒 (-0.2s)", -0.2), ("提前 0.1 秒 (-0.1s)", -0.1), ("延後 0.1 秒 (+0.1s)", 0.1), ("延後 0.2 秒 (+0.2s)", 0.2), ("延後 0.5 秒 (+0.5s)", 0.5)]:
            time_menu.addAction(f"全體偏移：{lab}", lambda _=False, delta=d: self.shift_all_timestamps(delta))
        exp_menu = more.addMenu("匯出字幕檔")
        exp_menu.addAction("匯出 .SRT（YouTube / 剪輯軟體標準）", lambda: self.export_subtitles_file("srt"))
        exp_menu.addAction("匯出 .LRC（音樂播放器動態歌詞）", lambda: self.export_subtitles_file("lrc"))
        exp_menu.addAction("匯出 .ASS（進階樣式特效字幕）", lambda: self.export_subtitles_file("ass"))
        btn_more.setMenu(more)
        lrc_tool_row.addWidget(btn_more)

        l_lay.addLayout(lrc_tool_row)

        # 紅字未匹配動態檢核列（有紅字時自動顯示）
        self.unmatched_bar = QFrame()
        self.unmatched_bar.setObjectName("UnmatchedBar")
        unmatched_bar_rows = QVBoxLayout(self.unmatched_bar)
        unmatched_bar_rows.setContentsMargins(8, 8, 8, 8)
        unmatched_bar_rows.setSpacing(4)
        ub_lay = QHBoxLayout()
        ub_lay.setSpacing(5)
        self.lbl_unmatched_info = QLabel("紅字未匹配：0 句")
        self.lbl_unmatched_info.setStyleSheet(theme.text(theme.BAD, bold=True))
        unmatched_bar_rows.addWidget(self.lbl_unmatched_info)
        unmatched_bar_rows.addLayout(ub_lay)

        for text, variant, fn in [
            ("下個", "danger", self.jump_next_unmatched),
            ("刪此行", "danger", self.delete_cursor_lyric_line),
            ("標正常", "", self.clear_cursor_unmatched_mark),
            ("刪全紅", "danger", self.delete_all_unmatched_lines),
        ]:
            b = QPushButton(text)
            b.setProperty("variant", variant)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(fn)
            b.setProperty("compact", True)
            ub_lay.addWidget(b, 1)
        self.unmatched_bar.hide()
        l_lay.addWidget(self.unmatched_bar)

        # 青綠字 AI 補詞審核列（有 AI 自動補入的候選句時自動顯示，邊聽歌邊一鍵保留或刪除）
        self.supplemented_bar = QFrame()
        self.supplemented_bar.setObjectName("SupplementedBar")
        supplemented_bar_rows = QVBoxLayout(self.supplemented_bar)
        supplemented_bar_rows.setContentsMargins(8, 8, 8, 8)
        supplemented_bar_rows.setSpacing(4)
        sb_l_lay = QHBoxLayout()
        sb_l_lay.setSpacing(4)
        self.lbl_supplemented_info = QLabel("AI 補詞：0 句")
        self.lbl_supplemented_info.setStyleSheet(theme.text(theme.TEXT_2, bold=True))
        supplemented_bar_rows.addWidget(self.lbl_supplemented_info)
        supplemented_bar_rows.addLayout(sb_l_lay)

        for text, variant, tip, fn in [
            ("下個", "", "跳轉至下一句 AI 補詞並即時播放試聽", self.jump_next_supplemented),
            ("保留", "", "確認保留目前游標所在的 AI 補詞（解除青綠標記）", self.accept_cursor_supplemented_line),
            ("刪除", "danger", "刪除目前游標所在的 AI 補詞", self.delete_cursor_supplemented_line),
            ("全留", "", "一次確認保留全部 AI 補詞", self.accept_all_supplemented_lines),
            ("全刪", "danger", "一次刪除全部尚未確認的 AI 補詞", self.delete_all_supplemented_lines),
        ]:
            b = QPushButton(text)
            b.setProperty("variant", variant)
            b.setToolTip(tip)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(fn)
            b.setProperty("compact", True)
            sb_l_lay.addWidget(b, 1)
        self.supplemented_bar.hide()
        l_lay.addWidget(self.supplemented_bar)

        # 專業附行號歌詞編輯器
        self.txt_lyrics = LyricsCodeEditor()
        self.txt_lyrics.setMinimumHeight(140)
        self.txt_lyrics.setPlaceholderText("貼上 Suno 純歌詞（每行一句）後按下方「自動對時」…\n也支援直接貼入 SRT / LRC 格式，或雙語格式：中文歌詞 || English Subtitle")
        self.txt_lyrics.textChanged.connect(lambda: self._debounce_timer.start())
        self.txt_lyrics.lineDoubleClicked.connect(self._on_lyrics_line_double_clicked)
        l_lay.addWidget(self.txt_lyrics, 1)

        # AI 模型與語言列（完整顯示模型與語言名稱，不再被開關擠壓截斷）
        ai_row1 = QVBoxLayout()
        ai_row1.setSpacing(6)
        self.cb_align_model = PlainComboBox()
        self.cb_align_model.addItems(self._build_model_choices())
        flagship = self.cb_align_model.findText("large-v3 ", Qt.MatchFlag.MatchStartsWith)
        if flagship >= 0:
            self.cb_align_model.setCurrentIndex(flagship)
        self.cb_align_model.setMinimumWidth(160)
        self.cb_align_model.currentIndexChanged.connect(self._refresh_align_device_badge)
        ai_row1.addWidget(self.cb_align_model)

        self.cb_align_lang = PlainComboBox()
        self.cb_align_lang.addItems(["自動偵測", "zh (中文)", "en (英文)", "ja (日文)", "ko (韓文)"])
        self.cb_align_lang.setCurrentText("zh (中文)")
        self.cb_align_lang.setMinimumWidth(112)
        ai_row1.addWidget(self.cb_align_lang)
        self.align_advanced = theme.fold(QPushButton(), False, "對時設定", "收合對時設定")
        self.align_advanced.setCheckable(True)
        self.align_advanced.setProperty("variant", "ghost")
        model_row = QWidget()
        ai_row1.setContentsMargins(0, 0, 0, 0)
        model_row.setLayout(ai_row1)
        model_row.hide()
        self.align_advanced.toggled.connect(model_row.setVisible)
        self.align_advanced.toggled.connect(lambda on: theme.fold(
            self.align_advanced, on, "對時設定", "收合對時設定"))

        # AI 前處理開關 + 推論裝置徽章（統一青藍色系，兼具呼吸感且替歌詞編輯區騰出空間）
        ai_sw_row = QHBoxLayout()
        ai_sw_row.setSpacing(10)
        self.sw_voice_filter = ToggleSwitch("濾波")
        self.sw_voice_filter.setChecked(True)
        self.sw_voice_filter.setToolTip("只保留人聲頻段進行對齊")
        ai_sw_row.addWidget(self.sw_voice_filter)

        self.sw_vocal_sep = ToggleSwitch("人聲分離")
        self.sw_vocal_sep.setChecked(True)
        self.sw_vocal_sep.setToolTip("使用 HTDemucs AI 剝離重鼓點與重金屬伴奏（對齊更準，多耗約 15~30 秒）")
        ai_sw_row.addWidget(self.sw_vocal_sep)

        for switch in (self.sw_voice_filter, self.sw_vocal_sep):
            switch.hide()
            self.align_advanced.toggled.connect(switch.setVisible)
        ai_sw_row.addStretch()
        self.lbl_align_device = QLabel("")
        self.lbl_align_device.setStyleSheet(theme.text(theme.HINT))
        self.lbl_align_device.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_align_device.setWordWrap(True)
        self.lbl_align_device.hide()
        self.align_advanced.toggled.connect(self.lbl_align_device.setVisible)
        self._refresh_align_device_badge()

        ai_row2 = QHBoxLayout()
        ai_row2.setSpacing(6)
        self.btn_ai_align = QPushButton("自動對時")
        self.btn_ai_align.setProperty("variant", "strong")
        self.btn_ai_align.setToolTip("用 AI 把現有歌詞對到歌曲的時間。完成後可另外選擇補漏詞。")
        self.btn_ai_align.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_ai_align.clicked.connect(self.start_ai_align_thread)
        ai_row2.addWidget(self.btn_ai_align, 1)
        ai_row2.addWidget(self.align_advanced)
        l_lay.addLayout(ai_row2)
        l_lay.addWidget(model_row)
        l_lay.addLayout(ai_sw_row)
        l_lay.addWidget(self.lbl_align_device)

        b_ins = QPushButton("＋ 插入歌詞")
        b_ins.setToolTip("在目前預覽時間點插入新歌詞，或指定既有歌詞（含紅字）移到這個時間 [Ctrl+I]")
        b_ins.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_ins.clicked.connect(lambda: self.open_insert_lyric_dialog())
        edit_tools = QHBoxLayout()
        edit_tools.addWidget(b_ins)

        b_stamp = QPushButton("打點 F2")
        b_stamp.setToolTip("將歌詞框游標所在行，直接設為目前預覽時間並跳下一行 [F2]")
        b_stamp.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_stamp.clicked.connect(self.stamp_cursor_line_time)
        edit_tools.addWidget(b_stamp)
        self.lyric_tools = QWidget()
        edit_tools.setContentsMargins(0,0,0,0)
        self.lyric_tools.setLayout(edit_tools)
        self.lyric_tools.layout().setContentsMargins(12, 0, 12, 0)
        outer.addWidget(self.lyric_tools)
        return page

    # ---------- Tab 4: 9:16 短片雙重輸出 ----------
    def _build_tab_shorts(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(9)

        c_src, s_lay = make_card("直版視覺素材", "要輸出短片時，在「匯出」選擇「直式短片」")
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

        c_rng, r_lay = make_card("短影音切片區間 (START ~ END)", "也可直接拖曳底部時間軸綠框左右拉桿")
        st_row = QHBoxLayout()
        st_row.setSpacing(6)
        l_st = QLabel("切片起點")
        l_st.setObjectName("FieldLabel")
        l_st.setFixedWidth(56)
        self.ent_short_start = QLineEdit("00:30.0")
        self.ent_short_start.setStyleSheet(theme.text(theme.TEXT_2, bold=True, numbers=True))
        self.ent_short_start.textChanged.connect(lambda: self._refresh_dual_short_ui())
        btn_set_s = QPushButton("設為目前時間")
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
        self.ent_short_end.setStyleSheet(theme.text(theme.TEXT_2, bold=True, numbers=True))
        self.ent_short_end.textChanged.connect(lambda: self._refresh_dual_short_ui())
        btn_set_e = QPushButton("設為目前時間")
        btn_set_e.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_set_e.clicked.connect(lambda: self._set_short_boundary("end"))
        ed_row.addWidget(l_ed)
        ed_row.addWidget(self.ent_short_end, 1)
        ed_row.addWidget(btn_set_e)
        r_lay.addLayout(ed_row)

        dur_row = QHBoxLayout()
        dur_row.setSpacing(6)
        btn_auto_chorus = QPushButton("自動抓副歌")
        btn_auto_chorus.setProperty("variant", "strong")
        btn_auto_chorus.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_auto_chorus.setToolTip("自動抓第一段副歌前 1 秒開始、長度 30～45 秒，並對齊到重拍")
        btn_auto_chorus.clicked.connect(lambda: self.auto_select_short_chorus_range(quiet=False))
        dur_row.addWidget(btn_auto_chorus, 1)

        btn_short_adv = QPushButton("進階切片")
        btn_short_adv.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_short_adv.setToolTip("多段 Shorts 精華批次排程")
        short_adv_menu = QMenu(btn_short_adv)
        short_adv_menu.addAction("自動抓多段精華 (2~3 支)", self._auto_detect_multi_shorts)
        short_adv_menu.addAction("＋ 將目前區間加入多段排程", self._add_current_range_to_multi_shorts)
        short_adv_menu.addAction("清空多段排程", self._clear_multi_shorts)
        theme.attach_menu(btn_short_adv, short_adv_menu)
        dur_row.addWidget(btn_short_adv, 1)
        r_lay.addLayout(dur_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        l_pre = QLabel("快速長度")
        l_pre.setObjectName("FieldLabel")
        l_pre.setFixedWidth(56)
        preset_row.addWidget(l_pre)
        for sec in (15, 30, 45, 60):
            b = QPushButton(f"+{sec}s")
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(lambda _=False, s=sec: self._set_short_duration_from_start(s))
            preset_row.addWidget(b, 1)
        r_lay.addLayout(preset_row)

        self.lbl_short_summary = QLabel("切片長度：30.0 秒")
        self.lbl_short_summary.setStyleSheet(theme.text(theme.OK, bold=True))
        r_lay.addWidget(self.lbl_short_summary)

        self.lbl_multi_shorts = QLabel("多段精華：未額外排程（僅輸出上方主切片）")
        self.lbl_multi_shorts.setStyleSheet(theme.text(theme.HINT))
        self.lbl_multi_shorts.setWordWrap(True)
        r_lay.addWidget(self.lbl_multi_shorts)
        lay.addWidget(c_rng)

        # 多支 9:16 切片時間軸管理卡片（預設空，需要輸出 2 支以上 9:16 時可新增並各自指定背景與時間軸）
        c_extra, ex_lay = make_card("多支 9:16 切片時間軸（可各自選背景）", "預設僅輸出 1 支 9:16；有需要輸出 2 支以上時再新增，各自獨立拖曳時間軸與背景")
        ex_btn_row = QHBoxLayout()
        ex_btn_row.setSpacing(6)
        self.btn_add_extra_short = QPushButton("＋ 新增第 2 支 9:16 切片時間軸")
        self.btn_add_extra_short.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_add_extra_short.setToolTip("新增獨立 9:16 切片時間軸（最多共 5 支），可直接在底部時間軸拖曳拉桿並指定不同影片或圖片背景")
        self.btn_add_extra_short.clicked.connect(self._add_new_extra_short_timeline)
        ex_btn_row.addWidget(self.btn_add_extra_short, 1)

        self.btn_clear_extra_shorts = QPushButton("清空額外切片")
        self.btn_clear_extra_shorts.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_clear_extra_shorts.clicked.connect(self._clear_multi_shorts)
        self.btn_clear_extra_shorts.hide()
        ex_btn_row.addWidget(self.btn_clear_extra_shorts)
        ex_lay.addLayout(ex_btn_row)

        self.extra_shorts_container = QWidget()
        self.extra_shorts_layout = QVBoxLayout(self.extra_shorts_container)
        self.extra_shorts_layout.setContentsMargins(0, 2, 0, 0)
        self.extra_shorts_layout.setSpacing(8)
        ex_lay.addWidget(self.extra_shorts_container)
        lay.addWidget(c_extra)

        c_st, st_lay = make_card("9:16 直式專屬排版與安全區", "已內建 Reels / Shorts / TikTok 避開按鈕區排版")
        guide_row = QHBoxLayout()
        guide_row.setSpacing(8)
        lp_lbl = QLabel("平台安全區")
        lp_lbl.setObjectName("FieldLabel")
        self.cb_short_platform = PlainComboBox()
        self.cb_short_platform.addItems(["YouTube Shorts", "TikTok", "IG Reels"])
        self.cb_short_platform.currentTextChanged.connect(lambda t: self.canvas.set_short_platform(t))
        self.sw_short_yt_guide = ToggleSwitch("顯示參考框")
        self.sw_short_yt_guide.setToolTip("於 9:16 預覽畫布顯示半透明平台介面按鈕安全區（僅預覽參考，絕不輸出到影片）")
        self.sw_short_yt_guide.setChecked(False)
        self.sw_short_yt_guide.toggled.connect(lambda checked: self.canvas.set_yt_shorts_guide(checked) if hasattr(self, "canvas") else None)
        guide_row.addWidget(lp_lbl)
        guide_row.addWidget(self.cb_short_platform, 1)
        guide_row.addWidget(self.sw_short_yt_guide)
        st_lay.addLayout(guide_row)

        st_grid = QGridLayout()
        st_grid.setHorizontalSpacing(10)
        st_grid.setVerticalSpacing(7)
        st_grid.setColumnStretch(0, 1)
        st_grid.setColumnStretch(1, 1)

        self.sw_short_cd = ToggleSwitch("黑膠 CD")
        self.sw_short_cd.setChecked(True)
        self.sw_short_cd.toggled.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        self.sw_short_wave = ToggleSwitch("動態聲浪")
        self.sw_short_wave.setChecked(True)
        self.sw_short_wave.toggled.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        self.sw_short_pb = ToggleSwitch("進度條")
        self.sw_short_pb.setChecked(True)
        self.sw_short_pb.toggled.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        self.sw_short_fade = ToggleSwitch("頭尾 0.8s 淡入淡出")
        self.sw_short_fade.setToolTip("在 9:16 短片開頭與結尾套用 0.8 秒音畫淡入淡出")
        self.sw_short_fade.setChecked(True)
        self.sw_short_loop = ToggleSwitch("區間循環試聽")
        self.sw_short_loop.setToolTip("於 9:16 預覽模式下自動循環播放切片區間")
        self.sw_short_loop.setChecked(True)
        # 右側按讚＋左下訂閱動態引導設定（對應 YT Shorts 手機版按鈕位置，支援畫布各自拖曳微調）
        self.sw_short_cta = ToggleSwitch("按讚＋訂閱引導")
        self.sw_short_cta.setToolTip("對應 YouTube Shorts 手機版按鈕位置：右側「按讚 »」指原生讚鈕、左下「訂閱頻道 ⌄」指左下訂閱鈕，兩者皆可獨立拖曳")
        self.sw_short_cta.setChecked(False)
        self.sw_short_cta.toggled.connect(lambda: self.update_live_preview() if (self.preview_mode == "short" or normalize_aspect_key(self.cb_aspect.currentText()) == "9:16") else None)

        st_grid.addWidget(self.sw_short_loop, 0, 0)
        st_grid.addWidget(self.sw_short_fade, 0, 1)
        st_lay.addLayout(st_grid)

        self.short_cta_opts_box = QWidget()
        cta_grid = QGridLayout(self.short_cta_opts_box)
        cta_grid.setContentsMargins(0, 0, 0, 0)
        cta_grid.setHorizontalSpacing(10)
        l_cs = QLabel("引導視覺風格")
        l_cs.setObjectName("FieldLabel")
        self.cb_short_cta_style = PlainComboBox()
        self.cb_short_cta_style.addItems(SHORT_CTA_STYLES)
        self.cb_short_cta_style.setCurrentText("🔴 YouTube 經典紅白")
        self.cb_short_cta_style.currentTextChanged.connect(lambda: self.update_live_preview() if (self.preview_mode == "short" or normalize_aspect_key(self.cb_aspect.currentText()) == "9:16") else None)
        cta_grid.addWidget(l_cs, 0, 0)
        cta_grid.addWidget(self.cb_short_cta_style, 1, 0)

        l_ct = QLabel("引導出現時機")
        l_ct.setObjectName("FieldLabel")
        self.cb_short_cta_timing = PlainComboBox()
        self.cb_short_cta_timing.addItems(SHORT_CTA_TIMINGS)
        self.cb_short_cta_timing.setCurrentText("僅在結尾提示 (最後 4 秒)")
        self.cb_short_cta_timing.setToolTip("結尾 4 秒提示在暫停預覽時仍會顯示方便拖曳排版，按下播放或輸出影片時依實際時機平滑滑入")
        self.cb_short_cta_timing.currentTextChanged.connect(lambda: self.update_live_preview() if (self.preview_mode == "short" or normalize_aspect_key(self.cb_aspect.currentText()) == "9:16") else None)
        cta_grid.addWidget(l_ct, 0, 1)
        cta_grid.addWidget(self.cb_short_cta_timing, 1, 1)
        self.short_cta_opts_box.setEnabled(self.sw_short_cta.isChecked())
        self.sw_short_cta.toggled.connect(self.short_cta_opts_box.setEnabled)
        st_lay.addWidget(self.short_cta_opts_box)

        sg = QGridLayout()
        sg.setHorizontalSpacing(10)
        lsf = QLabel("直式字幕字級")
        lsf.setObjectName("FieldLabel")
        self.cb_short_fsize = PlainComboBox()
        self.cb_short_fsize.addItems(["42 (適中)", "50 (標準)", "56 (大)", "64 (特大)"])
        self.cb_short_fsize.setCurrentText("56 (大)")
        self.cb_short_fsize.currentTextChanged.connect(lambda: self.update_live_preview() if self.preview_mode == "short" else None)
        sg.addWidget(lsf, 0, 0)
        sg.addWidget(self.cb_short_fsize, 1, 0)

        lsb = QLabel("直式字幕底框")
        lsb.setObjectName("FieldLabel")
        self.cb_short_backdrop = PlainComboBox()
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
        self.cb_short_wave_style = PlainComboBox()
        self.cb_short_wave_style.addItems(["跟隨主片樣式"] + list(WAVE_STYLES))
        self.cb_short_wave_style.setCurrentText("跟隨主片樣式")
        self.cb_short_wave_style.setToolTip("可單獨為 9:16 短片指定專屬聲浪樣式（不受主片與切換主題影響），或維持「跟隨主片樣式」")
        self.cb_short_wave_style.currentTextChanged.connect(
            lambda: self.update_live_preview() if self.preview_mode == "short" else None
        )
        wave_s_row.addWidget(l_sws)
        wave_s_row.addWidget(self.cb_short_wave_style, 1)
        st_lay.addLayout(wave_s_row)

        # 9:16 專屬聲浪上下位置微調滑桿（也可直接在 9:16 預覽畫布上直接上下拖曳聲浪！）
        sw_hdr = QHBoxLayout()
        l_swy = QLabel("直式聲浪上下位置偏移")
        l_swy.setObjectName("FieldLabel")
        self.lbl_short_wave_y = QLabel("0 px")
        self.lbl_short_wave_y.setStyleSheet(theme.text(theme.TEXT_2, bold=True, numbers=True))
        sw_hdr.addWidget(l_swy)
        sw_hdr.addStretch()
        sw_hdr.addWidget(self.lbl_short_wave_y)
        st_lay.addLayout(sw_hdr)

        self.sl_short_wave_y = QSlider(Qt.Orientation.Horizontal)
        self.sl_short_wave_y.setRange(-650, 550)
        self.sl_short_wave_y.setValue(0)
        self.sl_short_wave_y.valueChanged.connect(self._on_short_wave_slider_changed)
        st_lay.addWidget(self.sl_short_wave_y)

        # 9:16 開場歌名標題卡上下位置微調滑桿（也可直接在 9:16 預覽畫布上自由拖曳 X/Y！）
        si_hdr = QHBoxLayout()
        l_siy = QLabel("開場歌名上下位置偏移")
        l_siy.setObjectName("FieldLabel")
        l_siy.setToolTip("調整 9:16 直式短片進場 4 秒歌名標題卡的高度；也可直接在右側 9:16 預覽畫布上滑鼠拖曳微調")
        self.lbl_short_intro_y = QLabel("0 px")
        self.lbl_short_intro_y.setStyleSheet(theme.text(theme.TEXT_2, bold=True, numbers=True))
        si_hdr.addWidget(l_siy)
        si_hdr.addStretch()
        si_hdr.addWidget(self.lbl_short_intro_y)
        st_lay.addLayout(si_hdr)

        self.sl_short_intro_y = QSlider(Qt.Orientation.Horizontal)
        self.sl_short_intro_y.setRange(-380, 960)
        self.sl_short_intro_y.setValue(0)
        self.sl_short_intro_y.setToolTip("往左移上、往右移下；也可直接在 9:16 預覽畫布上用滑鼠拖曳開場歌名調整 X/Y 位置")
        self.sl_short_intro_y.valueChanged.connect(self._on_short_intro_slider_changed)
        st_lay.addWidget(self.sl_short_intro_y)

        # 9:16 獨立 Remotion 商業排版設定（完全獨立於 16:9 主片，開啟即於主畫布 30fps 即時預覽）
        srem_top = QHBoxLayout()
        srem_top.setSpacing(8)
        self.sw_short_remotion = ToggleSwitch("9:16 獨立使用 Remotion 商業排版（不影響 16:9 主片）")
        self.sw_short_remotion.setChecked(False)
        self.sw_short_remotion.setToolTip("開啟後直接於 9:16 主預覽畫布即時顯示（16:9 圓角封面＋動態字舞台＋滾動歌詞），不影響 16:9 主片")

        def _on_short_remotion_toggled(checked: bool):
            if checked and not getattr(self, "_suppress_ui_events", False) and self.preview_mode != "short":
                self.set_preview_mode("short")
            else:
                self.update_live_preview()

        self.sw_short_remotion.toggled.connect(_on_short_remotion_toggled)
        srem_top.addWidget(self.sw_short_remotion)
        srem_top.addStretch()
        st_lay.addLayout(srem_top)

        srem_grid = QGridLayout()
        srem_grid.setHorizontalSpacing(8)
        srem_grid.setVerticalSpacing(6)
        l_srtpl = QLabel("9:16 專屬模板")
        l_srtpl.setObjectName("FieldLabel")
        self.cb_short_remotion_template = PlainComboBox()
        self.cb_short_remotion_template.addItems([
            "✨ 奢華金框播放卡（16:9 圓角卡＋動態字舞台＋滾動歌詞）",
            "🌸 全螢幕日系海報",
        ])
        self.cb_short_remotion_template.currentIndexChanged.connect(
            lambda _=0: self.update_live_preview() if self.preview_mode == "short" else None
        )
        l_srfnt = QLabel("9:16 藝術字體")
        l_srfnt.setObjectName("FieldLabel")
        self.cb_short_remotion_font = PlainComboBox()
        self.cb_short_remotion_font.addItems([
            "日系商業明朝 (Shippori Mincho)",
            "古風書法文楷 (霞鶩文楷)",
        ])
        self.cb_short_remotion_font.currentIndexChanged.connect(
            lambda _=0: self.update_live_preview() if self.preview_mode == "short" else None
        )
        srem_grid.addWidget(l_srtpl, 0, 0)
        srem_grid.addWidget(self.cb_short_remotion_template, 0, 1)
        srem_grid.addWidget(l_srfnt, 1, 0)
        srem_grid.addWidget(self.cb_short_remotion_font, 1, 1)

        l_sr_bleft = QLabel("左上角自訂標籤")
        l_sr_bleft.setObjectName("FieldLabel")
        self.ent_short_brand_left = QLineEdit("")
        self.ent_short_brand_left.setPlaceholderText("例如：國風搖滾 || 140 BPM（留空自動顯示 BPM）")
        self.ent_short_brand_left.setToolTip("顯示於 9:16 商業排版左上角呼吸燈旁；可自訂曲風、BPM（支援 主標||副標）")
        self.ent_short_brand_left.textChanged.connect(
            lambda _="": self.update_live_preview() if self.preview_mode == "short" else None
        )
        srem_grid.addWidget(l_sr_bleft, 2, 0)
        srem_grid.addWidget(self.ent_short_brand_left, 2, 1)

        l_sr_brand = QLabel("右上角頻道文字")
        l_sr_brand.setObjectName("FieldLabel")
        self.ent_short_brand_right = QLineEdit("")
        self.ent_short_brand_right.setPlaceholderText("輸入頻道名稱（支援 主標||副標，留空沿用主海報）")
        self.ent_short_brand_right.setToolTip("顯示於 9:16 商業排版右上角；可單獨輸入文字，或搭配下方 Logo 圖片一起顯示")
        self.ent_short_brand_right.textChanged.connect(
            lambda _="": self.update_live_preview() if self.preview_mode == "short" else None
        )
        srem_grid.addWidget(l_sr_brand, 3, 0)
        srem_grid.addWidget(self.ent_short_brand_right, 3, 1)

        l_sr_sub = QLabel("歌名下方副標")
        l_sr_sub.setObjectName("FieldLabel")
        self.ent_short_subtitle = QLineEdit("")
        self.ent_short_subtitle.setPlaceholderText("選填（留空自動顯示：頻道名 • 曲風標籤）")
        self.ent_short_subtitle.setToolTip("顯示於 9:16 商業排版歌名正下方的小字副標，例如：矽基千音  •  GUOFENG ELECTRONIC")
        self.ent_short_subtitle.textChanged.connect(
            lambda _="": self.update_live_preview() if self.preview_mode == "short" else None
        )
        srem_grid.addWidget(l_sr_sub, 4, 0)
        srem_grid.addWidget(self.ent_short_subtitle, 4, 1)

        l_sr_logo = QLabel("右上角 Logo 圖")
        l_sr_logo.setObjectName("FieldLabel")
        sr_logo_row = QHBoxLayout()
        sr_logo_row.setSpacing(6)
        self.ent_short_brand_logo = QLineEdit("")
        self.ent_short_brand_logo.setPlaceholderText("可選：上傳透明底 PNG / Logo 圖片")
        self.ent_short_brand_logo.setToolTip("上傳頻道 Logo 圖片（推薦透明底 PNG），將自動等比縮放顯示於 9:16 商業排版右上角")
        self.ent_short_brand_logo.textChanged.connect(
            lambda _="": self.update_live_preview() if self.preview_mode == "short" else None
        )
        btn_sr_logo_pick = QPushButton("上傳 Logo")
        btn_sr_logo_pick.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))

        def _pick_short_brand_logo():
            start_dir = os.path.dirname(self.ent_short_brand_logo.text().strip()) or self.last_dir
            p, _ = QFileDialog.getOpenFileName(
                self,
                "選擇右上角頻道 Logo 圖片",
                start_dir,
                "圖片檔案 (*.png *.webp *.jpg *.jpeg *.bmp);;所有檔案 (*.*)",
            )
            if p:
                self.last_dir = os.path.dirname(p)
                self.ent_short_brand_logo.setText(p)

        btn_sr_logo_pick.clicked.connect(_pick_short_brand_logo)
        btn_sr_logo_clear = theme.icon_only(QPushButton(), "close", "清除 Logo", size=14)
        btn_sr_logo_clear.setFixedSize(theme.CONTROL_H, theme.CONTROL_H)
        btn_sr_logo_clear.setToolTip("清除右上角 Logo 圖片")
        btn_sr_logo_clear.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_sr_logo_clear.clicked.connect(lambda: self.ent_short_brand_logo.setText(""))
        sr_logo_row.addWidget(self.ent_short_brand_logo, 1)
        sr_logo_row.addWidget(btn_sr_logo_pick)
        sr_logo_row.addWidget(btn_sr_logo_clear)
        srem_grid.addWidget(l_sr_logo, 5, 0)
        srem_grid.addLayout(sr_logo_row, 5, 1)

        l_sr_blur = QLabel("背景模糊度")
        l_sr_blur.setObjectName("FieldLabel")
        sr_blur_row = QHBoxLayout()
        sr_blur_row.setSpacing(6)
        self.sl_short_remotion_blur = QSlider(Qt.Orientation.Horizontal)
        self.sl_short_remotion_blur.setRange(0, 50)
        self.sl_short_remotion_blur.setValue(18)
        self.sl_short_remotion_blur.setToolTip("調整 9:16 商業排版背景的高斯模糊強度（0 = 不模糊，預設 18 px，50 = 強烈柔焦）")
        self.lbl_short_remotion_blur = QLabel("18 px")
        self.lbl_short_remotion_blur.setObjectName("FieldLabel")
        self.lbl_short_remotion_blur.setFixedWidth(40)
        self.lbl_short_remotion_blur.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def _on_sr_blur_changed(val: int):
            self.lbl_short_remotion_blur.setText(f"{int(val)} px")
            if self.preview_mode == "short":
                self.update_live_preview()

        self.sl_short_remotion_blur.valueChanged.connect(_on_sr_blur_changed)
        sr_blur_row.addWidget(self.sl_short_remotion_blur, 1)
        sr_blur_row.addWidget(self.lbl_short_remotion_blur)
        srem_grid.addWidget(l_sr_blur, 6, 0)
        srem_grid.addLayout(sr_blur_row, 6, 1)
        st_lay.addLayout(srem_grid)

        # 單排底部動作列（移除與舞台頂部重複的「切換 9:16 預覽」按鈕）
        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        btn_rst_s = QPushButton("重置座標")
        btn_rst_s.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_rst_s.clicked.connect(self.reset_short_positions)
        act_row.addWidget(btn_rst_s, 1)
        st_lay.addLayout(act_row)
        lay.addWidget(c_st)

        lay.addStretch()
        scroll.setWidget(inner)
        return scroll

    # ==================== 右欄：沉浸式電影預覽舞台 & 精簡輸出條 ====================
    def _build_stage_pane(self) -> QFrame:
        pane = QFrame()
        pane.setObjectName("StagePane")
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)

        # 2. 超大沉浸式電影監看畫布
        self.canvas = CinemaPreviewCanvas()
        self.canvas.dragStarted.connect(self._on_canvas_drag_start)
        self.canvas.dragMoved.connect(self._on_canvas_drag_move)
        self.canvas.dragReleased.connect(self._on_canvas_drag_stop)
        self.canvas.clicked.connect(self._on_canvas_click)
        self.canvas.hovered.connect(self._on_canvas_hover)
        self.canvas.leftCanvas.connect(self._on_canvas_leave)
        self.canvas.setMinimumSize(340, 196)
        self.canvas.setToolTip("點一下選取並調整設定，按住可拖曳字幕、黑膠、進度條、聲浪與短片互動提示")
        lay.addWidget(self.canvas, 1)

        # 3. 置中極簡播控列 (NLE Transport Bar)
        trans_card = QFrame()
        trans_card.setObjectName("StudioCard")
        tr_lay = QHBoxLayout(trans_card)
        tr_lay.setContentsMargins(8, 5, 8, 5)
        tr_lay.setSpacing(4)

        # Shows the playback position; click it and type a time to jump there.
        self.jump_time = QLineEdit("00:00.00")
        self.jump_time.setObjectName("TimeField")
        self.jump_time.setFixedWidth(76)
        self.jump_time.setToolTip("點一下輸入時間，按 Enter 跳到該處")
        self.jump_time.setAccessibleName("播放位置")
        self.jump_time.returnPressed.connect(self._jump_to_time)
        self.lbl_duration = QLabel("/ 00:00.0")
        self.lbl_duration.setStyleSheet(theme.text(theme.HINT, numbers=True))
        tr_lay.addWidget(self.jump_time)
        tr_lay.addWidget(self.lbl_duration)
        tr_lay.addStretch()

        b_prev = theme.icon_only(QPushButton(), "previous", "上一句", size=16)
        b_prev.setProperty("variant", "ghost")
        b_prev.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        b_prev.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_prev.clicked.connect(lambda: self.jump_adjacent_lyric(-1))
        tr_lay.addWidget(b_prev)

        self.btn_play = theme.icon_only(QPushButton(), "play", "播放", theme.BG, 16)
        self.btn_play.setProperty("variant", "playBtn")
        self.btn_play.setFixedSize(38, 38)
        self.btn_play.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_play.setToolTip("播放 / 暫停即時音畫對軸預覽 [Space]")
        self.btn_play.clicked.connect(self.toggle_preview_playback)
        tr_lay.addWidget(self.btn_play)

        b_next = theme.icon_only(QPushButton(), "next", "下一句", size=16)
        b_next.setProperty("variant", "ghost")
        b_next.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        b_next.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b_next.clicked.connect(lambda: self.jump_adjacent_lyric(1))
        tr_lay.addWidget(b_next)

        tr_lay.addStretch()

        self.lbl_res_pill = QLabel("1920 × 1080")
        self.lbl_res_pill.setObjectName("MutedHint")
        tr_lay.addWidget(self.lbl_res_pill)
        self.btn_show_settings = theme.icon_only(QPushButton(), "sliders", "顯示設定面板")
        self.btn_show_settings.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        self.btn_show_settings.clicked.connect(self._unfold_settings)
        self.btn_show_settings.hide()
        tr_lay.addWidget(self.btn_show_settings)
        lay.addWidget(trans_card)

        # 狀態、進度與取消。匯出視窗開著時會移到那裡。
        self.activity = QWidget()
        line = QHBoxLayout(self.activity)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        self.lbl_status = QLabel("就緒")
        self.lbl_status.setStyleSheet(theme.text(theme.HINT))
        self.lbl_status.setMinimumHeight(20)
        self.lbl_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        line.addWidget(self.lbl_status, 1)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedSize(140, 6)
        line.addWidget(self.progress_bar)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setProperty("variant", "danger")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.cancel_current_render)
        line.addWidget(self.btn_cancel)
        self.progress_bar.hide()
        self.btn_cancel.hide()
        lay.addWidget(self.activity)

        self.export_dialog = ExportDialog(self, get_default_desktop_dir())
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
        return isinstance(fw, (QLineEdit, QAbstractSpinBox, LyricsCodeEditor))

    def _on_space_shortcut(self):
        if self._is_typing_widget():
            return
        self.toggle_preview_playback()

    def _on_arrow_shortcut(self, delta: float):
        if self._is_typing_widget():
            return
        self.seek_relative(delta)

    # ==================== Worker 信號連結 ====================
    def open_youtube_publish_dialog(self):
        """開啟 100% 本機免費 YouTube 上架文案與大字縮圖套件視窗。"""
        from ui_widgets import YouTubePublishDialog
        s_sec = self._parse_time_str(self.ent_short_start.text()) if hasattr(self, "ent_short_start") else 0.0
        e_sec = self._parse_time_str(self.ent_short_end.text()) if hasattr(self, "ent_short_end") else 0.0
        short_rng = (s_sec, e_sec) if e_sec > s_sec + 1.0 else None
        dlg = YouTubePublishDialog(
            song_title=self.ent_song_title.text().strip() or "原創音樂作品",
            lyrics_text=self.txt_lyrics.toPlainText(),
            visual_path=self.ent_visual.text().strip(),
            output_dir=self._get_valid_output_dir(create_if_missing=True),
            color_key=normalize_color_key(self.cb_color.currentText()),
            custom_font_path=self.ent_font.text().strip(),
            duration=float(self.audio_duration or 0.0),
            short_range=short_rng,
            ollama_url=getattr(self, "local_translate_url", "http://localhost:11434/v1"),
            ollama_model=getattr(self, "local_translate_model", "qwen2.5:7b"),
            parent=self,
            short_visual_path=(self.ent_short_visual.text().strip() if self._has_dedicated_short_visual() else ""),
            make_short_cover=self.sw_dual_short.isChecked(),
        )
        dlg.exec()

    def _jump_to_time(self):
        from core.clip_track import parse_clock
        try:
            t = parse_clock(self.jump_time.text())
            if t > self.audio_duration:
                raise ValueError("播放位置超出歌曲長度")
            self.jump_time.clearFocus()
            self.seek_to(t)
        except ValueError as exc:
            self.video_lane.warn(str(exc))

    def _restore_trim(self, state):
        start, end, locked = state
        self._accepted_trim = tuple(state)
        first, last = self._parse_range(start, end)
        self.timeline.set_trim(first, last, locked)
        self.ent_main_trim_start.setText(start)
        self.ent_main_trim_end.setText(end)
        self.trim_lock.setChecked(locked)
        if hasattr(self, "_refresh_prelude"):
            self._refresh_prelude()
        self.trim_lock.setText("已鎖定" if locked else "鎖定範圍")
        for control in self.trim_controls:
            control.setEnabled(not locked)

    def _accept_trim(self):
        if self._suppress_ui_events:
            return
        old = self._accepted_trim
        state = (self.ent_main_trim_start.text().strip() or "00:00.0",
                 self.ent_main_trim_end.text().strip(), self.trim_lock.isChecked())
        try:
            self._parse_range(*state[:2])
        except ValueError as exc:
            self._restore_trim(old)
            self.video_lane.warn(str(exc) + "，已保留原範圍")
            return
        if old != state:
            self._push_undo_snapshot("主片範圍")
        self._restore_trim(state)
        if old[:2] != state[:2]:
            self.video_lane.selected.clear()
            self.session_rendered = False
        self.video_lane.refresh()
        if old[0] != state[0]:
            self._sync_main_trim_start()

    def _set_main_trim_from_playhead(self, which: str):
        from core.clip_track import clock_text
        if self.trim_lock.isChecked():
            return
        cur_t = self.audio_player.current_time() if self.audio_player.is_playing else self.preview_time
        field = self.ent_main_trim_start if which == "start" else self.ent_main_trim_end
        field.setText(clock_text(cur_t))
        self._accept_trim()

    def _set_main_trim(self, which: str, seconds: float):
        """The timeline ruler's end markers and its right-click menu."""
        from core.clip_track import clock_text
        if self.trim_lock.isChecked():
            self.video_lane.warn("主片範圍已鎖定，請先在「整支影片」的進階設定解除鎖定")
            return
        field = self.ent_main_trim_start if which == "start" else self.ent_main_trim_end
        field.setText("" if which == "end" and seconds >= self.audio_duration - 0.05 else clock_text(seconds))
        self._accept_trim()

    def _sync_main_trim_start(self):
        if self._suppress_ui_events or self.preview_mode != "main" or self.audio_duration <= 0:
            return
        self._snippet_stop_at = None
        self.seek_to(self._get_main_trim_range()[0])
        self.video_lane.refresh()

    def _reset_main_trim(self):
        if self.trim_lock.isChecked():
            return
        self.ent_main_trim_start.setText("00:00.0")
        self.ent_main_trim_end.clear()
        self._accept_trim()

    def _connect_worker_signals(self):
        self._signals.progress.connect(self._on_worker_progress)
        self._signals.alignDone.connect(self._on_align_done)
        self._signals.onsetDone.connect(self._on_onset_done)
        self._signals.alignError.connect(self._on_align_error)
        self._signals.alignCancelled.connect(self._on_align_cancelled)
        self._signals.missingLyricsDone.connect(self._on_missing_lyrics_done)
        self._signals.missingLyricsError.connect(self._on_missing_lyrics_error)
        self._signals.realignSingleDone.connect(self._on_realign_single_done)
        self._signals.realignSingleError.connect(self._on_realign_single_error)
        self._signals.renderDone.connect(self._on_render_done)
        self._signals.renderError.connect(self._on_render_error)
        self._signals.renderCancelled.connect(self._on_render_cancelled)
        self._signals.remotionPreviewDone.connect(self._on_remotion_preview_done)
        self._signals.previewFrameReady.connect(self._on_preview_frame_ready)
        self._signals.remotionPreviewError.connect(self._on_remotion_preview_error)
        self._signals.workerFinished.connect(self._on_worker_finished)

    def _set_status(self, text: str, color: str = theme.INFO):
        self.lbl_status.setText(theme.plain(text))
        self.lbl_status.setStyleSheet(theme.text(theme.tone(color)))

    def _align_btn_idle_label(self) -> str:
        return "自動對時"

    def _sync_align_button_label(self, *_args):
        if hasattr(self, "btn_ai_align") and not self.is_aligning:
            self.btn_ai_align.setText(self._align_btn_idle_label())

    def _set_busy(self, busy: bool):
        self.btn_ai_align.setEnabled(not busy)
        self.act_missing_lyrics.setEnabled(not busy)
        self.btn_ai_align.setText("AI 處理中..." if self.is_aligning else self._align_btn_idle_label())
        self.btn_fast_burn.setEnabled(not busy)
        self.btn_export_prelude.setEnabled(not busy)
        if hasattr(self, "btn_render_compilation"):
            self.btn_render_compilation.setEnabled(not busy)
        self.btn_cancel.setEnabled(self.is_rendering or self.is_aligning)
        self.btn_cancel.setVisible(busy)
        self.progress_bar.setVisible(busy)
        self.export_dialog.refresh()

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

    def _start_background_gpu_detection(self):
        """
        GPU 偵測會呼叫 nvidia-smi（驅動異常時最久等 4 秒），改在背景執行緒進行，
        讓視窗先出現；完成後再更新「推論引擎」標籤。偵測本身不載入 ctranslate2 / torch。
        """
        self._gpu_info_ready = False
        done = threading.Event()

        def _worker():
            # 背景執行緒不碰任何 Qt 物件：視窗若在偵測完成前關閉，對已刪除物件 emit 會讓 Python 直接崩潰
            try:
                from core.hardware import detect_gpu_info
                detect_gpu_info()
            except Exception:
                logger.warning("背景 GPU 偵測失敗，對齊將依預設改用 CPU", exc_info=True)
            finally:
                done.set()

        def _poll():
            if done.is_set():
                self._gpu_poll_timer.stop()
                self._on_gpu_info_ready()

        # 計時器掛在視窗底下，隨視窗一起銷毀；由主執行緒輪詢完成旗標
        self._gpu_poll_timer = QTimer(self)
        self._gpu_poll_timer.setInterval(200)
        self._gpu_poll_timer.timeout.connect(_poll)
        self._gpu_poll_timer.start()
        threading.Thread(target=_worker, name="gpu-detect", daemon=True).start()

    def _on_gpu_info_ready(self):
        self._gpu_info_ready = True
        self._refresh_align_device_badge()

    def _refresh_align_device_badge(self):
        if not hasattr(self, "lbl_align_device") or not hasattr(self, "cb_align_model"):
            return
        if not getattr(self, "_gpu_info_ready", True):
            self.lbl_align_device.setText("推論引擎：偵測中…")
            self.lbl_align_device.setStyleSheet(theme.text(theme.HINT))
            return
        model_sz = self.cb_align_model.currentText().split()[0].strip() if self.cb_align_model.currentText() else "small"
        dev, _, badge = choose_align_device_and_compute(model_sz)
        color = theme.OK if dev == "cuda" else theme.HINT
        self.lbl_align_device.setToolTip(theme.plain(badge))
        self.lbl_align_device.setText(f"推論引擎：{theme.plain(badge)}")
        self.lbl_align_device.setStyleSheet(theme.text(color))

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
            self._set_status(f"已從 LRCLIB 匯入歌詞（{len(dlg.selected_lyrics.splitlines())} 行）", theme.OK)

    def track_background(self):
        background = self.ent_visual.text().strip()
        if os.path.isfile(background) and not getattr(self, "_auto_background", False):
            return background
        from PyQt6.QtCore import QStandardPaths
        folder = os.path.join(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation),
                              "DreamerStudio", "backdrops")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "default.png")
        if not os.path.exists(path):
            create_default_studio_backdrop(1920, 1080).save(path)
        return path

    def place_media(self, path, second):
        if path.lower().endswith((".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac")):
            self._set_status("音樂請在素材庫按右鍵設為主音樂", theme.WARN)
            return
        if not os.path.isfile(path):
            self._set_status("素材已遺失，請重新匯入", theme.WARN)
            return
        lane = self.video_lane
        try:
            result, (start, _) = lane.plan_drop(second, path)
            index = next(i for i, shot in enumerate(result) if shot["start_sec"] == start)
            if lane.commit(result, "放置分鏡", {index}):
                lane.setFocus()
        except (ValueError, OSError) as exc:
            lane.warn(str(exc))

    def focus_lane(self, active):
        """Only one lane holds a selection; the settings follow it."""
        self.lane_changed(active)

    def show_clip_panel(self, lane):
        self.select(next(k for k, v in self._lanes().items() if v is lane), reopen=True)

    def apply_items(self, key, items, label, merge=None):
        """覆蓋軌（overlay_items）與音效軌（sfx_items）的所有編輯都經過這裡。"""
        if items != getattr(self, key):
            self._push_undo_snapshot(label, merge)
            setattr(self, key, items)
            self.session_rendered = False
            self._set_status(label, theme.INFO)
        self._show_items(key)

    def _show_items(self, *keys):
        if "overlay_items" in keys:
            self.overlay_lane.refresh()
            self.update_live_preview()
        if "sfx_items" in keys:
            self.sound_lane.refresh()
            self._mix_timer.start()  # 連續調整只混音一次
        self.media_bin.refresh(check_files=False)

    def full_audio_mix(self) -> dict:
        """混音設定加上音效軌；預覽、所有匯出方式與批次都使用這一份。"""
        return dict(deepcopy(self.audio_mix_cfg), sfx=[dict(it) for it in self.sfx_items])

    def apply_shots(self, cuts, label, merge=None):
        background = self.ent_visual.text().strip()
        if cuts == self.storyboard_items:
            return True
        prev_items = [dict(it) for it in self.storyboard_items]
        self.storyboard_items = cuts
        self._reload_storyboard_cache()
        if len(self.storyboard_items) != len(cuts):
            self.storyboard_items = prev_items
            self._reload_storyboard_cache()
            self._refresh_storyboard_schedule()
            self.video_lane.warn("無法解碼素材，已取消操作")
            return False
        new_items = self.storyboard_items
        self.storyboard_items = prev_items
        self._push_undo_snapshot(label, merge)
        self.storyboard_items = new_items
        if not cuts and getattr(self, "_auto_background", False):
            self._close_preview_video()
            self.ent_visual.clear()
            self.cached_bg_orig = self.cached_bg_raw = self.cached_bg_size = None
            self._auto_background = False
        if cuts and (not background or getattr(self, "_auto_background", False)):
            self._auto_background = True
            if background != cuts[0]["path"] or self.cached_bg_raw is None:
                self._close_preview_video()
                self.ent_visual.setText(cuts[0]["path"])
                self.load_visual_cache(cuts[0]["path"])
        self.session_rendered = False
        self.cached_bg_treated_key = None
        self._refresh_storyboard_schedule()
        self._sync_timeline()
        self._update_timecode(self.preview_time)
        self.update_live_preview()
        self._set_status(f"{label} · 共 {len(cuts)} 鏡", theme.INFO)
        return True

    def add_storyboard_images(self):
        if self._has_protected_shots():
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "加入多鏡位分鏡素材（可多選圖片或 .mp4 短片）",
            "",
            "圖片與影片 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov *.avi *.mkv *.webm)",
        )
        if not paths:
            return
        cuts = [dict(it) for it in self.storyboard_items]
        main_v = self.ent_visual.text().strip()
        if not cuts and os.path.isfile(main_v):
            cuts.append({"path": main_v, "start_sec": 0.0})
        cuts.extend({"path": path, "start_sec": None} for path in paths if os.path.isfile(path))
        self.apply_shots(cuts, "自動加鏡")

    def open_storyboard_editor(self):
        if self._has_protected_shots():
            return
        seed_items = [dict(it) for it in self.storyboard_items]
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
            self.apply_shots(dlg.result_items, "編輯分鏡")

    def clear_storyboard_images(self):
        if self._has_protected_shots():
            return
        self.apply_shots([], "清空分鏡")

    def _has_protected_shots(self):
        if any(it.get("locked") for it in self.storyboard_items):
            self.video_lane.warn("請先解除片段鎖定，再進行整軌編輯")
            return True
        return False

    def _reload_storyboard_cache(self):
        self.cached_storyboard_raws = []
        self.cached_storyboard_treated = []
        self.cached_storyboard_key = None
        W, H = get_canvas_size(normalize_aspect_key(self.cb_aspect.currentText()))
        valid_items = []
        frames = {}
        old_frames = getattr(self, "_source_frames", {})
        new_frames = {}
        for it in self.storyboard_items:
            p = it.get("path", "") if isinstance(it, dict) else str(it)
            if p and not os.path.isfile(p):
                self.cached_storyboard_raws.append(Image.new("RGBA", (32, 18), theme.PANEL))
                valid_items.append(it)
                continue
            if p in frames:
                self.cached_storyboard_raws.append(frames[p])
                valid_items.append(it)
                continue
            if p and os.path.exists(p):
                try:
                    key = (p, os.stat(p).st_mtime_ns, W, H)
                    if key in old_frames:
                        frames[p] = new_frames[key] = old_frames[key]
                        self.cached_storyboard_raws.append(frames[p])
                        valid_items.append(it)
                        continue
                    if p.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                        with VideoFileClip(p, audio=False) as vc:
                            arr = vc.get_frame(min(0.5, float(vc.duration or 0.0) * 0.2))
                        raw = Image.fromarray(arr).convert("RGBA")
                    else:
                        raw = Image.open(p).convert("RGBA")
                    self.cached_storyboard_raws.append(cover_resize(raw, W, H, resample=Image.BILINEAR))
                    new_frames[key] = frames[p] = self.cached_storyboard_raws[-1]
                    valid_items.append(it if isinstance(it, dict) else {"path": p, "start_sec": None})
                except Exception:
                    logger.warning("讀取分鏡素材失敗：%s", p, exc_info=True)
        # Moving an unchanged clip should not tear down its preview decoder.
        reused = {key[0] for key in new_frames if key in old_frames}
        self._close_storyboard_preview_videos(keep=reused)
        self._source_frames = new_frames
        self.storyboard_items = valid_items
        self.storyboard_paths = [it["path"] for it in valid_items]
        for path in dict.fromkeys(self.storyboard_paths):
            if path.lower().endswith(self._SB_VIDEO_EXTS):
                proxies.request(path)

    def _refresh_storyboard_schedule(self):
        if hasattr(self, "step_menu") and hasattr(self, "txt_lyrics"):
            self._update_steps()
        dur = self.audio_duration if self.audio_duration > 0 else 180.0
        n_items = len(self.storyboard_items)
        if n_items >= 1:
            manual_starts = [it.get("start_sec") for it in self.storyboard_items]
            self.storyboard_schedule = plan_storyboard_schedule(n_items, dur, self.rhythm_data, manual_starts=manual_starts)
        else:
            self.storyboard_schedule = []
        self._refresh_storyboard_info_label()

    def _refresh_storyboard_info_label(self):
        if hasattr(self, "media_bin"):
            self.media_bin.add([s["path"] for s in self.storyboard_items if not s.get("fill")])
        if hasattr(self, "video_lane"):
            self.video_lane.refresh()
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
            self.lbl_storyboard_info.setStyleSheet(theme.text(theme.OK))
        else:
            self.lbl_storyboard_info.setText(f"單鏡模式{r_txt}（可加圖／短片做多鏡分鏡）")
            self.lbl_storyboard_info.setStyleSheet(theme.text(theme.HINT))

    # ==================== 播控與底部多軌時間軸同步 ====================
    def _update_timecode(self, cur_sec: float):
        from core.clip_track import clock_text
        if hasattr(self, "jump_time") and not self.jump_time.hasFocus():
            self.jump_time.setText(clock_text(cur_sec))
        tm, ts = int(self.audio_duration // 60), self.audio_duration % 60
        self.lbl_duration.setText(f"/ {tm:02d}:{ts:04.1f}")

    def _sync_timeline(self):
        c1, c2, _ = get_theme_colors(self.cb_color.currentText())
        self._get_cached_subtitles()
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        extra_shorts = list(getattr(self, "extra_short_clips", None) or ())
        show_short = self.preview_mode == "short" or self.sw_dual_short.isChecked() or bool(extra_shorts)
        sb_cuts = [
            (float(seg_s), int(seg_idx))
            for seg_s, _seg_e, seg_idx in (self.storyboard_schedule or ())
            if float(seg_s) > 0.05
        ]
        beats = list((self.rhythm_data or {}).get("beats") or ())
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
            beats=beats,
            storyboard_cuts=sb_cuts,
            extra_short_ranges=extra_shorts,
            active_short_slot=int(getattr(self, "active_short_index", 0)),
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
        if self.preview_mode == "main" and self._snippet_stop_at is None:
            start, end = self._get_main_trim_range()
            if cur_t < start or cur_t >= (end or self.audio_duration - 0.1):
                cur_t = start
                self.seek_to(cur_t)
        elif cur_t >= self.audio_duration - 0.1:
            cur_t = 0.0
            self.preview_time = 0.0
        ok = self.audio_player.play(cur_t)
        if not ok:
            QMessageBox.warning(self, "播音失敗", "無法啟動本機音訊播放，請確認喇叭裝置正常或執行「安裝進階套件.bat」。")
            return
        theme.icon_only(self.btn_play, "pause", "暫停", theme.BG, 16)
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
        theme.icon_only(self.btn_play, "play", "播放", theme.BG, 16)
        self.btn_play.setProperty("playing", False)
        self.btn_play.style().unpolish(self.btn_play)
        self.btn_play.style().polish(self.btn_play)

    def _on_playback_tick(self):
        if getattr(self, "_in_playback_tick", False):
            return
        self._in_playback_tick = True
        try:
            self._on_playback_tick_inner()
        finally:
            self._in_playback_tick = False

    def _on_playback_tick_inner(self):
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
        elif self.preview_mode == "main":
            _, end = self._get_main_trim_range()
            if end is not None and cur_t >= end:
                self.stop_preview_playback()
                self.seek_to(end)
                return
        elif self.preview_mode == "short" and self.sw_short_loop.isChecked():
            s_rng, e_rng = self._get_active_short_time_range(self.audio_duration)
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
        self._scrubbing = True
        self._preview_frame_only(t)

    def _on_preview_frame_ready(self):
        # 播放時由計時器更新；放開後會同步取得準確影格
        if self._scrubbing:
            self.update_live_preview()

    def _on_timeline_scrub_move(self, t: float):
        self._preview_frame_only(t)

    def _on_timeline_scrub_release(self, t: float):
        was_playing = self._scrub_was_playing
        self._scrub_was_playing = self._scrubbing = False
        self._preview_frame_only(t)
        if was_playing:
            self.start_preview_playback()

    def _on_timeline_clip_clicked(self, start_sec: float, line_no: int):
        self.select("lyrics")
        self.txt_lyrics.scroll_to_line(line_no)
        pre_roll = max(0.0, start_sec - 0.30)
        self.seek_to(pre_roll)
        if self.audio_duration > 0 and not self.audio_player.is_playing:
            self.start_preview_playback()
        ts_txt = lyrics_aligner.format_timestamp_mmss(start_sec, True) if HAS_ALIGNER else self._format_mmss_short(start_sec)
        self._set_status(f"即時試聽第 {line_no} 句 ({ts_txt}) 音畫對軸中...", theme.OK)

    def _on_timeline_short_range_dragged(self, s_t: float, e_t: float):
        self._push_undo_snapshot("短片範圍", "short_range")
        self._suppress_ui_events = True
        try:
            self.ent_short_start.setText(self._format_mmss_short(s_t))
            self.ent_short_end.setText(self._format_mmss_short(e_t))
        finally:
            self._suppress_ui_events = False
        self._refresh_dual_short_ui(sync_tl=False)

    def _on_timeline_extra_short_range_dragged(self, extra_idx: int, s_t: float, e_t: float):
        if not (0 <= extra_idx < len(self.extra_short_clips)):
            return
        self._push_undo_snapshot("短片範圍", f"short_range_{extra_idx}")
        clip = self._normalize_extra_short_clip(self.extra_short_clips[extra_idx], extra_idx + 2)
        clip["start"] = round(float(s_t), 1)
        clip["end"] = round(float(e_t), 1)
        self.extra_short_clips[extra_idx] = clip
        if extra_idx < len(self._extra_short_rows):
            row = self._extra_short_rows[extra_idx]
            self._suppress_ui_events = True
            try:
                row["ent_start"].setText(self._format_mmss_short(clip["start"]))
                row["ent_end"].setText(self._format_mmss_short(clip["end"]))
            finally:
                self._suppress_ui_events = False
            self._update_extra_short_row_summary(extra_idx)
        self._refresh_multi_shorts_label(rebuild_cards=False, sync_tl=False)

    def _on_timeline_short_slot_clicked(self, slot_idx: int):
        self.set_preview_mode("short", short_index=slot_idx)

    def _on_mon_short_slot_changed(self, idx: int):
        if self._suppress_ui_events or idx < 0:
            return
        self.set_preview_mode("short", short_index=idx)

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
            self._set_status("歌詞框尚無時間軸，請先執行 AI 對齊或載入字幕", theme.WARN)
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
        arrow = "下一句" if direction > 0 else "上一句"
        self._set_status(f"{arrow}：第 {ln_no} 行 ({lyrics_aligner.format_timestamp_mmss(ts_target, True)})", theme.INFO)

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
                self._set_status(f"即時試聽第 {line_num} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)}) 對軸中...", theme.OK)
            else:
                self.seek_to(ts + 0.12)
                self._set_status(f"已跳轉至第 {line_num} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)})", theme.INFO)

    def _highlight_active_lyric_line(self, cur_t: float):
        if not HAS_ALIGNER:
            return
        # 直接使用已快取的 _cached_subs_with_ln，避免 25fps 播放時每 40ms 重掃整份歌詞框與 Regex
        self._get_cached_subtitles()
        best_line = None
        best_ts = -1.0
        for s_t, _e_t, _txt, ln in (self._cached_subs_with_ln or ()):
            if s_t <= cur_t + 0.05 and s_t >= best_ts:
                best_ts = s_t
                best_line = ln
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
            self.lbl_unmatched_info.setText(f"紅字未匹配：{cnt} 句")
            self.unmatched_bar.show()
        else:
            self.unmatched_bar.hide()

    def _refresh_supplemented_bar(self):
        cnt = len(self.supplemented_lines)
        if cnt > 0:
            self.lbl_supplemented_info.setText(f"AI 補詞：{cnt} 句")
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
                self._set_status(f"試聽審核 AI 補詞第 {target} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)})", theme.INFO)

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
            self._set_status(f"已保留第 {ln} 行 AI 補詞（尚有 {rem} 句待審）", theme.OK)
            self.jump_next_supplemented()
        else:
            self._set_status(f"已保留第 {ln} 行，全部 AI 補詞審核完成！", theme.OK)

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
        self._set_status(f"已一次保留全部 {cnt} 句 AI 補詞！", theme.OK)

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
        self._set_status(f"已一次刪除 {cnt} 句 AI 補詞", theme.WARN)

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
                self._set_status(f"檢核紅字第 {target} 行 ({lyrics_aligner.format_timestamp_mmss(ts, True)})", theme.BAD)

    def clear_cursor_unmatched_mark(self):
        ln = self.txt_lyrics.textCursor().blockNumber() + 1
        if ln in self.unmatched_lines:
            self._push_undo_snapshot(f"標記第 {ln} 行為正常")
            self.unmatched_lines.discard(ln)
            self.txt_lyrics.set_highlights(self.last_highlighted_line, self.unmatched_lines, self.supplemented_lines)
            self._refresh_unmatched_bar()
            self._sync_timeline()
            self._set_status(f"已將第 {ln} 行標記為正常字幕", theme.OK)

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
        self._set_status(f"已刪除第 {ln} 行歌詞", theme.WARN)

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
        self._set_status(f"已一次刪除 {cnt} 句未匹配歌詞", theme.OK)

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
        status_col: str = theme.OK,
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
                    status_msg=f"已將歌詞移至 {ts_formatted}（第 {new_ln} 行）並自動排好順序！",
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
                status_msg=f"已在 {ts_formatted} 插入歌詞「{new_txt[:18]}」（第 {new_ln} 行）！",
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

        # Shift+拖曳本體（body_ripple）：同步批次平移第 line_no 行之後所有歌詞與逐字快取！
        ripple_shifted = 0
        if mode == "body_ripple" and old_s is not None:
            delta_r = new_s - old_s
            max_dur = float(self.audio_duration) if self.audio_duration > 0.2 else 36000.0
            for other_i in range(line_no, len(lines)):
                os_t, oe_t = lyrics_aligner.extract_line_range(lines[other_i])
                if os_t is None:
                    continue
                ns_o = round(max(0.0, min(max_dur - 0.2, os_t + delta_r)), 2)
                if oe_t is not None:
                    dur_o = max(0.25, oe_t - os_t)
                    ne_o = round(min(max_dur, ns_o + dur_o), 2)
                    lines[other_i] = lyrics_aligner.set_line_range(lines[other_i], ns_o, ne_o)
                else:
                    lines[other_i] = lyrics_aligner.set_line_timestamp(lines[other_i], ns_o)
                ripple_shifted += 1
            if self.aligned_lines_cache:
                for item in self.aligned_lines_cache:
                    it_s = float(item.get("start", 0.0))
                    if it_s >= old_s - 0.08:
                        it_e = float(item.get("end", it_s + 1.0))
                        ns_i = round(max(0.0, it_s + delta_r), 2)
                        ne_i = round(max(ns_i + 0.2, it_e + delta_r), 2)
                        item["start"] = ns_i
                        item["end"] = ne_i
                        for w in item.get("words") or []:
                            w["start"] = round(max(0.0, float(w["start"]) + delta_r), 3)
                            w["end"] = round(max(w["start"] + 0.02, float(w["end"]) + delta_r), 3)
        else:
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
        if mode == "body_ripple":
            delta_txt = f"{(new_s - (old_s or new_s)):+.2f}s"
            msg = f"已批次平移第 {new_ln} 行及後續 {ripple_shifted} 句（{delta_txt}）"
        else:
            act_lbl = {"left": "調整開頭", "right": "縮短／拉長結尾", "body": "移動位置"}.get(mode, "調整時間")
            msg = f"第 {new_ln} 行已{act_lbl}：{s_str} → {e_str}（{new_e - new_s:.1f}s）"
        self._apply_lines_and_refresh(
            sorted_lines, sorted_u, focus_line_1=new_ln,
            status_msg=msg,
            status_col=theme.INFO,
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
            status_msg=f"已將游標行移至 {ts_str}（第 {new_ln} 行）",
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
            status_msg=f"已更新第 {line_no} 行歌詞文字",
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
            status_msg=f"已刪除第 {line_no} 行歌詞",
            status_col=theme.WARN,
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
        self._set_status(f"第 {ln} 行已打點為 {lyrics_aligner.format_timestamp_mmss(now_t, True)}", theme.OK)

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
        self._set_status(f"全體歌詞已平移 {sign}{delta:.1f} 秒", theme.INFO)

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
        self._set_status("已清理 Suno 結構標籤（[Verse] / [Chorus] 等）與空行", theme.OK)

    def import_lyrics_file(self, path=""):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "匯入字幕或歌詞檔", "", "字幕/歌詞 (*.srt *.lrc *.txt)")
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                content = f.read()
        except Exception:
            with open(path, "r", encoding="cp950", errors="ignore") as f:
                content = f.read()
        self._push_undo_snapshot("匯入歌詞")
        self.aligned_lines_cache = []
        if HAS_ALIGNER and path.lower().endswith((".srt", ".lrc")):
            parsed = lyrics_aligner.parse_any_subtitles(content)
            if parsed:
                lines_obj = [{"start": s, "end": e, "text": t, "words": [], "srt_anchor": path.lower().endswith(".srt")} for s, e, t in parsed]
                content = lyrics_aligner.format_for_app(lines_obj)
                self.aligned_lines_cache = lines_obj
        self.txt_lyrics.setPlainText(content)
        self.unmatched_lines.clear()
        self.supplemented_lines.clear()
        self._refresh_unmatched_bar()
        self._refresh_supplemented_bar()
        self._sync_timeline()
        self.update_live_preview()
        self._set_status(f"已匯入歌詞：{os.path.basename(path)}", theme.OK)

    # ==================== 檔案選擇與快取 ====================
    def _browse_file(self, file_filter: str, on_pick):
        path, _ = QFileDialog.getOpenFileName(self, "選擇檔案", "", file_filter)
        if path:
            on_pick(path)

    def auto_select_short_chorus_range(self, quiet: bool = False):
        """依副歌與節拍偵測結果，自動將 9:16 短片區間設為「第一段副歌前 1 秒開始、30～45 秒、對齊重拍」。"""
        if self.audio_duration <= 1.0:
            if not quiet:
                self._set_status("請先載入音樂檔案，才能自動偵測第一段副歌區間", theme.WARN)
            return
        s_t, e_t = suggest_short_chorus_range(self.rhythm_data, self.audio_duration)
        if not quiet:  # 載入新歌時的自動設定不算一步
            self._push_undo_snapshot("自動選取副歌範圍")
        self._suppress_ui_events = True
        try:
            self.ent_short_start.setText(self._format_mmss_short(s_t))
            self.ent_short_end.setText(self._format_mmss_short(e_t))
        finally:
            self._suppress_ui_events = False
        self._refresh_dual_short_ui(sync_tl=True)
        if not quiet:
            self._set_status(
                f"已自動對齊第一段副歌重拍：{self._format_mmss_short(s_t)} ~ {self._format_mmss_short(e_t)}（{e_t - s_t:.1f}s）",
                theme.INFO,
            )

    def auto_match_theme_from_background(self, quiet: bool = False):
        """從目前背景圖自動取色，推薦並套用最協調的雙色主題漸層。"""
        src = self.cached_bg_raw if self.cached_bg_raw is not None else self.ent_visual.text().strip()
        if not src:
            if not quiet:
                self._set_status("請先選擇背景圖片或影片，再使用自動取色配對", theme.WARN)
            return
        res = suggest_theme_from_image(src)
        label = str(res.get("theme_label") or "")
        reason = str(res.get("reason") or "")
        if label and self.cb_color.findText(label) >= 0:
            self.cb_color.setCurrentText(label)
            if not quiet:
                self._set_status(f"已依背景主色自動推薦主題「{label}」— {reason}", theme.INFO)

    def _on_audio_selected(self, path: str):
        self.session_rendered = False
        self.ent_audio.setText(path)
        self.media_bin.add([path])
        # 載入新歌時自動重設單曲專屬設定（主片頭尾裁切、時間軸音量曲線），避免沿用上一首歌設定污染新歌
        if hasattr(self, "_reset_main_trim"):
            self._restore_trim(("00:00.0", "", False))
        if hasattr(self, "audio_mix_cfg") and isinstance(self.audio_mix_cfg, dict):
            self.audio_mix_cfg["curves"] = {"master": [], "vocals": [], "instrumental": []}
            if hasattr(self, "_sync_audio_mix_ui"):
                self._sync_audio_mix_ui()
        if not self.ent_song_title.text().strip():
            self.ent_song_title.setText(os.path.splitext(os.path.basename(path))[0])
        self.load_audio_cache(path)
        # 載入新音訊時自動把 9:16 短片區間對齊到第一段副歌重拍！
        extra_note = ""
        if self.audio_duration > 5.0:
            self.auto_select_short_chorus_range(quiet=True)
            s_t, e_t = self._get_short_time_range(self.audio_duration)
            extra_note = f"（短片已自動鎖定副歌 {self._format_mmss_short(s_t)}~{self._format_mmss_short(e_t)}）"
        self._set_status(f"已載入音訊：{os.path.basename(path)}{extra_note}", theme.OK)
        self._refresh_dual_short_ui()
        self.update_live_preview()

    def open_audio_extend_dialog(self):
        """開啟音訊無縫拼接延長視窗（適用 Suno 結尾突兀截斷時接上尾奏／延長音檔）。"""
        main_a = self.ent_audio.text().strip()
        if not main_a or not os.path.exists(main_a):
            QMessageBox.information(self, "請先載入主音訊", "請先選擇「音樂本體」後，再使用「延長」加入延長音檔。")
            return
        self.stop_preview_playback()
        out_dir = self._get_valid_output_dir(create_if_missing=True)

        # 建立獨立試聽播放器，不干擾主工作區波形快取
        prev_player = AudioPreviewPlayer()

        def _preview_wav(wav_path: str, seek_sec: float):
            try:
                mono, dur = load_audio_mono_ffmpeg(wav_path, sr=22050)
                prev_player.set_audio_data(wav_path, mono, 22050, dur)
                prev_player.play(seek_sec)
            except Exception:
                logger.warning("延長音訊試聽播放失敗", exc_info=True)

        def _stop_prev():
            try:
                prev_player.stop()
            except Exception:
                pass

        dlg = AudioExtendDialog(
            main_audio_path=main_a,
            main_duration=float(self.audio_duration),
            default_output_dir=out_dir,
            song_title=self.ent_song_title.text().strip(),
            on_preview_wav=_preview_wav,
            on_stop_preview=_stop_prev,
            parent=self,
        )
        try:
            if dlg.exec() != AudioExtendDialog.DialogCode.Accepted:
                return
            out_path = dlg.result_output_path
        finally:
            try:
                prev_player.cleanup()
            except Exception:
                pass
        if not out_path or not os.path.exists(out_path):
            return

        # 套用延長後的音訊，保留原本歌名、歌詞與 9:16 切片設定
        self.session_rendered = False
        self.ent_audio.setText(out_path)
        self.load_audio_cache(out_path)
        self._sync_timeline()
        self._refresh_dual_short_ui()
        self.update_live_preview()
        self.save_session_state()
        self._set_status(
            f"已無縫延長音訊並套用：{os.path.basename(out_path)}（總長 {self._format_mmss_short(self.audio_duration)}）",
            theme.OK,
        )

    def _on_visual_selected(self, path: str):
        self._auto_background = False
        self.media_bin.add([path])
        self._close_preview_video()
        self.ent_visual.setText(path)
        self.cached_bg_audio_path = ""
        self.cached_bg_audio_mono = None
        self.load_visual_cache(path)
        if hasattr(self, "_sync_audio_mix_ui"):
            self._sync_audio_mix_ui()
            if self.audio_mix_cfg.get("bg_video_audio_enabled"):
                self._apply_audio_mix_to_preview()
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
        self._set_status(f"已載入視覺背景：{os.path.basename(path)}{theme_note}", theme.OK)
        self.update_live_preview()

    def _on_short_visual_selected(self, path: str):
        self._close_preview_video()
        self.ent_short_visual.setText(path)
        self.active_short_index = 0
        self.load_short_visual_cache(path)
        self.cached_bg_treated_key = None
        self._refresh_dual_short_ui()
        self.set_preview_mode("short", short_index=0)
        self._set_status(f"已載入直版短影音素材：{os.path.basename(path)}（已切換 9:16 預覽）", theme.OK)

    def _clear_short_visual(self):
        self._close_preview_video()
        self.ent_short_visual.clear()
        self._cached_short_bg_path = ""
        self.cached_short_bg_raw = None
        self.cached_short_bg_orig = None
        self.cached_short_bg_size = None
        self.cached_bg_treated_key = None
        self._ensure_active_short_visual_cache()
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
        self._set_status(f"已指定片尾收束音效：{os.path.basename(path)}", theme.OK)

    def _clear_ending_sfx(self):
        self.ent_ending_sfx.clear()
        self._set_status("已清除自訂音效，將自動使用內建 CRT／漩渦合成音效", theme.TEXT_2)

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

    # ==================== DAW 音訊雙軌混音與時間軸音量曲線 ====================
    def _current_vol_curve_track_key(self) -> str:
        if not hasattr(self, "cb_vol_curve_track"):
            return "master"
        idx = self.cb_vol_curve_track.currentIndex()
        return ("master", "vocals", "instrumental")[idx] if 0 <= idx < 3 else "master"

    def _has_loaded_stems_for_current_audio(self) -> bool:
        cur = self.ent_audio.text().strip()
        return (
            bool(cur)
            and bool(self.stems_source_path)
            and os.path.abspath(cur) == os.path.abspath(self.stems_source_path)
            and self.cached_vocals_mono is not None
            and self.cached_inst_mono is not None
        )

    def _sync_audio_mix_ui(self):
        cfg = normalize_audio_mix_config(getattr(self, "audio_mix_cfg", None))
        self.audio_mix_cfg = cfg
        has_stems = self._has_loaded_stems_for_current_audio()
        if hasattr(self, "sl_mix_vocal"):
            self._suppress_ui_events = True
            try:
                self.sl_mix_vocal.setEnabled(has_stems)
                self.sl_mix_inst.setEnabled(has_stems)
                self.btn_mute_vocal.setEnabled(has_stems)
                self.btn_mute_inst.setEnabled(has_stems)
                self.sl_mix_vocal.setValue(int(round(cfg["vocal_gain_db"] * 10)))
                self.sl_mix_inst.setValue(int(round(cfg["inst_gain_db"] * 10)))
                self.btn_mute_vocal.setChecked(bool(cfg["vocal_mute"]))
                self.btn_mute_inst.setChecked(bool(cfg["inst_mute"]))
                vg = cfg["vocal_gain_db"]
                ig = cfg["inst_gain_db"]
                self.lbl_mix_vocal.setText("MUTE" if cfg["vocal_mute"] else (f"{vg:+.1f} dB" if vg != 0 else "0.0 dB"))
                self.lbl_mix_inst.setText("MUTE" if cfg["inst_mute"] else (f"{ig:+.1f} dB" if ig != 0 else "0.0 dB"))
                if hasattr(self, "cb_ambient_preset"):
                    amb_key = cfg["ambient_preset"]
                    idx = self.cb_ambient_preset.findData(amb_key)
                    if idx >= 0:
                        self.cb_ambient_preset.setCurrentIndex(idx)
                    is_custom = amb_key == "custom"
                    self.btn_pick_ambient.setVisible(is_custom)
                    if is_custom and cfg["ambient_path"] and os.path.isfile(cfg["ambient_path"]):
                        fname = os.path.basename(cfg["ambient_path"])
                        self.btn_pick_ambient.setText(fname[:10] + ("…" if len(fname) > 10 else ""))
                        self.btn_pick_ambient.setToolTip(f"目前環境音檔：{cfg['ambient_path']}\n點擊可更換檔案")
                    else:
                        self.btn_pick_ambient.setText("選檔")
                        self.btn_pick_ambient.setToolTip("匯入自訂背景環境音檔（.mp3 / .wav / .flac / .m4a / .ogg）")
                    amb_on = amb_key != "none"
                    self.sl_mix_ambient.setEnabled(amb_on)
                    amb_db = cfg["ambient_gain_db"]
                    self.sl_mix_ambient.setValue(int(round(amb_db * 10)))
                    self.lbl_mix_ambient.setText(f"{amb_db:.1f} dB" if amb_on else "關閉")
                if hasattr(self, "sw_bg_video_audio"):
                    bg_on = bool(cfg["bg_video_audio_enabled"])
                    bg_db = float(cfg["bg_video_audio_db"])
                    self.sw_bg_video_audio.setChecked(bg_on)
                    self.sl_bg_video_audio.setEnabled(bg_on)
                    self.sl_bg_video_audio.setValue(int(round(bg_db * 10)))
                    self.lbl_bg_video_audio.setText(f"{bg_db:+.1f} dB" if (bg_on and bg_db > 0) else (f"{bg_db:.1f} dB" if bg_on else "關閉"))
                if not self._is_separating_stems:
                    if has_stems:
                        self.lbl_stems_status.setText("已分離人聲與伴奏")
                        self.lbl_stems_status.setStyleSheet(theme.text(theme.OK, bold=True))
                    else:
                        self.lbl_stems_status.setText("未分離，可先調曲線")
                        self.lbl_stems_status.setStyleSheet(theme.text(theme.HINT))
            finally:
                self._suppress_ui_events = False
        if hasattr(self, "timeline") and hasattr(self, "sw_vol_curve_edit"):
            tk = self._current_vol_curve_track_key()
            self.timeline.set_volume_curve_state(
                self.sw_vol_curve_edit.isChecked(),
                tk,
                cfg["curves"].get(tk, []),
            )

    def _ensure_bg_video_audio_loaded(self) -> Optional[np.ndarray]:
        v_path = self.ent_visual.text().strip() if hasattr(self, "ent_visual") else ""
        if not is_video_file_path(v_path):
            self.cached_bg_audio_path = ""
            self.cached_bg_audio_mono = None
            return None
        abs_v = os.path.abspath(v_path)
        if self.cached_bg_audio_path == abs_v and self.cached_bg_audio_mono is not None:
            return self.cached_bg_audio_mono
        try:
            mono, _ = load_audio_mono_ffmpeg(v_path, sr=self.cached_sr)
            if mono is not None and len(mono) > 0:
                self.cached_bg_audio_path = abs_v
                self.cached_bg_audio_mono = mono
                return mono
        except Exception:
            pass
        self.cached_bg_audio_path = abs_v
        self.cached_bg_audio_mono = np.zeros(0, dtype=np.float32)
        return None

    def _on_bg_video_audio_toggled(self, checked: bool):
        if self._suppress_ui_events:
            return
        self._push_undo_snapshot("背景片原音")
        self.audio_mix_cfg["bg_video_audio_enabled"] = bool(checked)
        self._sync_audio_mix_ui()
        if checked:
            v_path = self.ent_visual.text().strip() if hasattr(self, "ent_visual") else ""
            if not is_video_file_path(v_path):
                self._set_status("已開啟「背景片原音」，載入 MP4/MOV 等影片作為背景圖影時將自動混入原音", theme.INFO)
            else:
                arr = self._ensure_bg_video_audio_loaded()
                if arr is None or len(arr) == 0:
                    self._set_status("目前背景影片本身沒有音軌，無法混入背景原音", theme.WARN)
                else:
                    self._set_status("已開啟背景影片原音（可調整音量並立即試聽）", theme.OK)
        else:
            self._set_status("已關閉背景影片原音（背景影片維持靜音）", theme.HINT)
        self._apply_audio_mix_to_preview()

    def _on_bg_video_audio_slider_changed(self):
        if self._suppress_ui_events:
            return
        db = round(self.sl_bg_video_audio.value() / 10.0, 1)
        self._push_undo_snapshot("背景片原音音量", "bg_video_audio_db")
        self.audio_mix_cfg["bg_video_audio_db"] = db
        if self.audio_mix_cfg.get("bg_video_audio_enabled"):
            self.lbl_bg_video_audio.setText(f"{db:+.1f} dB" if db > 0 else f"{db:.1f} dB")
        if not self.sl_bg_video_audio.isSliderDown():
            self._apply_audio_mix_to_preview()

    def _apply_audio_mix_to_preview(self):
        if self.cached_audio_data is None or len(self.cached_audio_data) == 0:
            return
        cfg = normalize_audio_mix_config(self.full_audio_mix())
        has_stems = self._has_loaded_stems_for_current_audio()
        bg_mono = self._ensure_bg_video_audio_loaded() if cfg["bg_video_audio_enabled"] else None
        has_bg_aud = bool(bg_mono is not None and len(bg_mono) > 0)
        need_preview_mix = (
            has_active_ambient(cfg)
            or bool(cfg["sfx"])
            or has_bg_aud
            or abs(cfg["master_gain_db"]) >= 0.05
            or bool(cfg["curves"]["master"])
            or (needs_stems(cfg) and has_stems)
        )
        if not is_mix_active(cfg) or not need_preview_mix:
            mixed = self.cached_audio_data
        else:
            mixed = mix_audio_arrays(
                orig_audio=self.cached_audio_data,
                sr=self.cached_sr,
                mix_cfg=cfg,
                vocals_audio=self.cached_vocals_mono if has_stems else None,
                inst_audio=self.cached_inst_mono if has_stems else None,
                bg_video_audio=bg_mono if has_bg_aud else None,
            )
        was_playing = bool(self.audio_player.is_playing)
        cur_t = self.audio_player.current_time() if was_playing else self.preview_time
        self.audio_player._sd_data = mixed
        if was_playing:
            self.audio_player.play(cur_t)

    def _on_mix_slider_changed(self):
        if self._suppress_ui_events:
            return
        vg = round(self.sl_mix_vocal.value() / 10.0, 1)
        ig = round(self.sl_mix_inst.value() / 10.0, 1)
        self._push_undo_snapshot("人聲與伴奏音量", "stem_gain")
        self.audio_mix_cfg["vocal_gain_db"] = vg
        self.audio_mix_cfg["inst_gain_db"] = ig
        self.lbl_mix_vocal.setText("MUTE" if self.audio_mix_cfg.get("vocal_mute") else (f"{vg:+.1f} dB" if vg != 0 else "0.0 dB"))
        self.lbl_mix_inst.setText("MUTE" if self.audio_mix_cfg.get("inst_mute") else (f"{ig:+.1f} dB" if ig != 0 else "0.0 dB"))
        if not self.sl_mix_vocal.isSliderDown() and not self.sl_mix_inst.isSliderDown():
            self._apply_audio_mix_to_preview()

    def _on_mix_mute_toggled(self):
        if self._suppress_ui_events:
            return
        self._push_undo_snapshot("人聲與伴奏靜音")
        self.audio_mix_cfg["vocal_mute"] = self.btn_mute_vocal.isChecked()
        self.audio_mix_cfg["inst_mute"] = self.btn_mute_inst.isChecked()
        self._sync_audio_mix_ui()
        self._apply_audio_mix_to_preview()

    def _on_ambient_preset_changed(self):
        if self._suppress_ui_events:
            return
        key = self.cb_ambient_preset.currentData() or "none"
        self._push_undo_snapshot("背景環境音")
        self.audio_mix_cfg["ambient_preset"] = str(key)
        if key == "custom" and (not self.audio_mix_cfg.get("ambient_path") or not os.path.isfile(self.audio_mix_cfg.get("ambient_path", ""))):
            self._sync_audio_mix_ui()
            self._pick_custom_ambient_file()
            return
        self._sync_audio_mix_ui()
        self._apply_audio_mix_to_preview()
        if key == "none":
            self._set_status("已關閉背景環境音", theme.HINT)
        else:
            lbl = self.cb_ambient_preset.currentText()
            self._set_status(f"已套用背景環境音：{lbl}（{self.audio_mix_cfg['ambient_gain_db']:.1f} dB，可立即按播放試聽）", theme.OK)

    def _on_ambient_slider_changed(self):
        if self._suppress_ui_events:
            return
        db = round(self.sl_mix_ambient.value() / 10.0, 1)
        self._push_undo_snapshot("環境音量", "ambient_gain_db")
        self.audio_mix_cfg["ambient_gain_db"] = db
        self.lbl_mix_ambient.setText(f"{db:.1f} dB")
        if not self.sl_mix_ambient.isSliderDown():
            self._apply_audio_mix_to_preview()

    def _pick_custom_ambient_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "選擇背景環境音檔",
            "",
            "音訊檔案 (*.mp3 *.wav *.flac *.m4a *.ogg *.aac);;所有檔案 (*.*)",
        )
        if path and os.path.isfile(path):
            self._push_undo_snapshot("選擇環境音檔")
            self.audio_mix_cfg["ambient_preset"] = "custom"
            self.audio_mix_cfg["ambient_path"] = path
            self._sync_audio_mix_ui()
            self._apply_audio_mix_to_preview()
            self._set_status(f"已載入自訂環境音：{os.path.basename(path)}（自動無縫循環）", theme.OK)
        else:
            if not self.audio_mix_cfg.get("ambient_path") or not os.path.isfile(self.audio_mix_cfg.get("ambient_path", "")):
                self.audio_mix_cfg["ambient_preset"] = "none"
                self._sync_audio_mix_ui()
                self._apply_audio_mix_to_preview()

    def _on_vol_curve_edit_toggled(self, checked: bool):
        tk = self._current_vol_curve_track_key()
        if checked and tk in ("vocals", "instrumental") and not self._has_loaded_stems_for_current_audio():
            self._set_status("提示：目前編輯的是分軌曲線，請先點「分離人聲與伴奏」即可即時試聽分軌效果", theme.WARN)
        self._sync_audio_mix_ui()

    def _on_vol_curve_track_changed(self):
        tk = self._current_vol_curve_track_key()
        if tk in ("vocals", "instrumental") and not self._has_loaded_stems_for_current_audio():
            self._set_status("分軌音量曲線需先執行「分離人聲與伴奏」才會於預覽生效（匯出時亦會自動分離）", theme.WARN)
        self._sync_audio_mix_ui()

    def _on_timeline_vol_curve_changed(self, track_key: str, points: list):
        if track_key in ("master", "vocals", "instrumental"):
            if not self._curve_gesture:  # 從按下到放開只算一步復原
                self._push_undo_snapshot("音量曲線")
                self._curve_gesture = True
            self.audio_mix_cfg["curves"][track_key] = normalize_volume_curve(points, duration=self.audio_duration or None)

    def _on_timeline_vol_curve_finished(self, track_key: str, points: list):
        self._curve_gesture = False
        if track_key in ("master", "vocals", "instrumental"):
            self.audio_mix_cfg["curves"][track_key] = normalize_volume_curve(points, duration=self.audio_duration or None)
            self._apply_audio_mix_to_preview()
            n_pts = len(self.audio_mix_cfg["curves"][track_key])
            lbl_map = {"master": "整體音量", "vocals": "人聲軌", "instrumental": "伴奏軌"}
            self._set_status(f"已更新「{lbl_map.get(track_key, track_key)}」音量曲線（共 {n_pts} 個節點，可立即按播放試聽）", theme.INFO)

    def _clear_current_vol_curve(self):
        tk = self._current_vol_curve_track_key()
        self._push_undo_snapshot("清空音量曲線")
        self.audio_mix_cfg["curves"][tk] = []
        self._sync_audio_mix_ui()
        self._apply_audio_mix_to_preview()
        self._set_status("已清空目前軌道的音量曲線", theme.HINT)

    def _reset_all_audio_mix(self):
        self._push_undo_snapshot("重設混音")
        self.audio_mix_cfg = default_audio_mix_config()
        self._sync_audio_mix_ui()
        self._apply_audio_mix_to_preview()
        self._set_status("已重設所有混音增益與音量曲線為 0 dB", theme.HINT)

    def start_separate_stems_action(self):
        if self._is_separating_stems:
            self._stems_cancel.set()
            self._set_status("正在取消人聲分離...", theme.WARN)
            return
        a_path = self.ent_audio.text().strip()
        if not a_path or not os.path.isfile(a_path):
            QMessageBox.warning(self, "尚未選擇音樂", "請先載入主要音樂檔，再進行 Demucs 人聲與伴奏分離。")
            return
        self._is_separating_stems = True
        self._stems_cancel = threading.Event()
        self.btn_sep_stems.setText("取消分離")
        self.lbl_stems_status.setText("Demucs 分離人聲中...")
        self.lbl_stems_status.setStyleSheet(theme.text(theme.WARN, bold=True))
        self._set_status("正在以 Demucs 分離人聲與背景伴奏（同一首歌會自動快取）...", theme.WARN)

        done_ev = threading.Event()
        holder: dict = {"percent": 0}
        sr_snap = self.cached_sr

        def _worker():
            try:
                v_wav, i_wav = separate_stems_demucs(
                    a_path, cancel_event=self._stems_cancel, progress=lambda pct: holder.update(percent=pct))
                v_mono, _ = load_audio_mono_ffmpeg(v_wav, sr=sr_snap)
                i_mono, _ = load_audio_mono_ffmpeg(i_wav, sr=sr_snap)
                holder["ok"] = (v_wav, i_wav, v_mono, i_mono)
            except InterruptedError:
                holder["cancelled"] = True
            except Exception as exc:
                holder["err"] = str(exc)
            finally:
                done_ev.set()

        def _poll():
            if not done_ev.is_set():
                self.lbl_stems_status.setText(f"分離人聲中 {holder['percent']}%")
                return
            self._stems_poll_timer.stop()
            self._is_separating_stems = False
            self.btn_sep_stems.setText("分離人聲與伴奏")
            if holder.get("cancelled"):
                self._sync_audio_mix_ui()
                self._set_status("已取消人聲分離", theme.HINT)
                return
            if self.ent_audio.text().strip() != a_path:  # 分離期間換了歌：結果已快取，不套用到新歌
                self._sync_audio_mix_ui()
                return
            if "ok" in holder:
                v_wav, i_wav, v_mono, i_mono = holder["ok"]
                self.stems_source_path = a_path
                self.stems_vocals_path = v_wav
                self.stems_inst_path = i_wav
                self.cached_vocals_mono = v_mono
                self.cached_inst_mono = i_mono
                self._sync_audio_mix_ui()
                self._apply_audio_mix_to_preview()
                self._set_status("人聲與伴奏分離完成！現在可即時調整人聲／伴奏音量與分軌曲線", theme.OK)
            else:
                self._sync_audio_mix_ui()
                err_msg = holder.get("err", "未知錯誤")
                self._set_status(f"人聲分離失敗：{err_msg[:90]}", theme.BAD)
                QMessageBox.warning(self, "人聲分離失敗", err_msg)

        if not hasattr(self, "_stems_poll_timer"):
            self._stems_poll_timer = QTimer(self)
            self._stems_poll_timer.setInterval(200)
        try:
            self._stems_poll_timer.timeout.disconnect()
        except Exception:
            pass
        self._stems_poll_timer.timeout.connect(_poll)
        self._stems_poll_timer.start()
        threading.Thread(target=_worker, daemon=True).start()

    def load_audio_cache(self, path: str):
        self.stop_preview_playback()
        try:
            mono, dur_sec = load_audio_mono_ffmpeg(path, sr=self.cached_sr)
            self.audio_duration = float(dur_sec)
            self.preview_time = self._get_main_trim_range()[0] if self.preview_mode == "main" else 0.0
            self._update_timecode(self.preview_time)

            self.cached_audio_data = mono
            if os.path.abspath(path) != os.path.abspath(self.stems_source_path) if self.stems_source_path else True:
                self.stems_source_path = ""
                self.stems_vocals_path = ""
                self.stems_inst_path = ""
                self.cached_vocals_mono = None
                self.cached_inst_mono = None
            self.audio_player.set_audio_data(path, mono, self.cached_sr, self.audio_duration)
            self._sync_audio_mix_ui()
            self._apply_audio_mix_to_preview()

            n_bins = 640
            if len(mono) >= n_bins:
                chunk_sz = len(mono) // n_bins
                trimmed = np.abs(mono[: chunk_sz * n_bins]).reshape(n_bins, chunk_sz)
                env = trimmed.max(axis=1)
                peak = float(env.max()) or 1.0
                self.cached_wave_envelope = np.power(env / peak, 0.72)
            else:
                self.cached_wave_envelope = None
            self._refresh_storyboard_schedule()
            self._sync_timeline()
            # 背景非同步執行節拍／副歌分析（避免載入長歌曲時短暫凍結 UI；分析完自動更新時間軸重拍與副歌）
            if not getattr(self, "_sync_rhythm_in_tests", False) and self.isVisible():
                r_done = threading.Event()
                r_holder: dict = {}
                sr_snap = self.cached_sr
                dur_snap = self.audio_duration
                def _r_work():
                    try:
                        r_holder["data"] = analyze_audio_rhythm(mono, sr=sr_snap, duration=dur_snap)
                    except Exception:
                        logger.warning("背景節拍與副歌分析失敗", exc_info=True)
                    finally:
                        r_done.set()
                def _r_poll():
                    if r_done.is_set():
                        self._rhythm_poll_timer.stop()
                        if self.cached_audio_data is mono:
                            self.rhythm_data = r_holder.get("data")
                            self._refresh_storyboard_schedule()
                            self._sync_timeline()
                self._rhythm_poll_timer = QTimer(self)
                self._rhythm_poll_timer.setInterval(80)
                self._rhythm_poll_timer.timeout.connect(_r_poll)
                self._rhythm_poll_timer.start()
                threading.Thread(target=_r_work, name="rhythm-analyze", daemon=True).start()
            else:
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

    def load_visual_cache(self, path: str):
        try:
            W, H = get_canvas_size(self.cb_aspect.currentText())
            if path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                proxies.request(path)
                clip = VideoFileClip(path)
                frame = clip.get_frame(0)
                clip.close()
                raw_img = Image.fromarray(frame).convert("RGBA")
            else:
                raw_img = Image.open(path).convert("RGBA")
            self.cached_bg_orig = raw_img.copy()
            self.cached_bg_raw = cover_resize(raw_img, W, H, resample=Image.BILINEAR)
            self.cached_bg_size = (W, H)
        except Exception:
            self.cached_bg_raw = None
            self.cached_bg_orig = None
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
            self.cached_short_bg_orig = raw_img.copy()
            self.cached_short_bg_raw = cover_resize(raw_img, W, H, resample=Image.BILINEAR)
            self.cached_short_bg_size = (W, H)
            self._cached_short_bg_path = path
        except Exception:
            self.cached_short_bg_raw = None
            self.cached_short_bg_orig = None
            self.cached_short_bg_size = None
            self._cached_short_bg_path = ""

    def _close_preview_video(self):
        reader = getattr(self, "_preview_vid_reader", None)
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass
            self._preview_vid_reader = None
        if self._preview_vid_clip is not None:
            try:
                self._preview_vid_clip.close()
            except Exception:
                pass
            self._preview_vid_clip = None
        self._preview_vid_path = None
        self._preview_vid_last_bucket = -1
        self._preview_vid_frame_rgba = None
        self._preview_vid_frame_key = None
        self._preview_vid_gpu_key = None
        self._preview_vid_gpu_arr = None
        if hasattr(self, "_close_storyboard_preview_videos"):
            self._close_storyboard_preview_videos()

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
            if "short_sub_backdrop" in cfg and hasattr(self, "cb_short_backdrop") and self.cb_short_backdrop.findText(cfg["short_sub_backdrop"]) >= 0:
                self.cb_short_backdrop.setCurrentText(cfg["short_sub_backdrop"])
            if "color_grade" in cfg and hasattr(self, "cb_color_grade") and self.cb_color_grade.findText(cfg["color_grade"]) >= 0:
                self.cb_color_grade.setCurrentText(cfg["color_grade"])
            if "storyboard_transition" in cfg and hasattr(self, "cb_storyboard_transition") and self.cb_storyboard_transition.findText(cfg["storyboard_transition"]) >= 0:
                self.cb_storyboard_transition.setCurrentText(cfg["storyboard_transition"])
            if "bg_motion" in cfg and self.cb_bg_motion.findText(cfg["bg_motion"]) >= 0:
                self.cb_bg_motion.setCurrentText(cfg["bg_motion"])
            self.sw_glow.setChecked(bool(cfg.get("enable_glow", True)))
            self.sl_dim.setValue(int(cfg.get("bg_dim", 20)))
            self.sl_blur.setValue(int(cfg.get("bg_blur", 0)))
            self.sw_vignette.setChecked(bool(cfg.get("enable_vignette", True)))
            self.sw_scrim.setChecked(bool(cfg.get("enable_scrim", True)))
            self.sw_letterbox.setChecked(bool(cfg.get("enable_letterbox", False)))
            self.sw_intro_card.setChecked(bool(cfg.get("enable_intro_card", True)))
            if hasattr(self, "sw_poster_overlay"):
                self.sw_poster_overlay.setChecked(bool(cfg.get("enable_poster_overlay", False)))
            if hasattr(self, "sw_serif_font"):
                self.sw_serif_font.setChecked(bool(cfg.get("use_serif_font", False)))
            if hasattr(self, "sw_remotion_renderer"):
                self.sw_remotion_renderer.setChecked(bool(cfg.get("use_remotion_renderer", False)))
            if hasattr(self, "cb_remotion_template") and "remotion_template" in cfg:
                tpl_k = str(cfg.get("remotion_template") or "")
                self.cb_remotion_template.setCurrentIndex(1 if "poster" in tpl_k else 0)
            if hasattr(self, "cb_remotion_font") and "remotion_font" in cfg:
                fnt_k = str(cfg.get("remotion_font") or "")
                self.cb_remotion_font.setCurrentIndex(1 if "wenkai" in fnt_k else 0)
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
                if "short_enable_cd" in cfg and hasattr(self, "sw_short_cd"):
                    self.sw_short_cd.setChecked(bool(cfg["short_enable_cd"]))
                if "short_enable_wave" in cfg and hasattr(self, "sw_short_wave"):
                    self.sw_short_wave.setChecked(bool(cfg["short_enable_wave"]))
                if "short_enable_pb" in cfg and hasattr(self, "sw_short_pb"):
                    self.sw_short_pb.setChecked(bool(cfg["short_enable_pb"]))
                self.cd_offset_x_val = parse_offset_px(str(cfg.get("cd_offset_x", "0")))
                self.cd_offset_y_val = parse_offset_px(str(cfg.get("cd_offset_y", "0")))
                self.sub_offset_x_val = parse_offset_px(str(cfg.get("sub_offset_x", "0")))
                self.sub_offset_y_val = parse_offset_px(str(cfg.get("sub_offset_y", "0")))
                self.pb_offset_x_val = parse_offset_px(str(cfg.get("pb_offset_x", "0")))
                self.pb_offset_y_val = parse_offset_px(str(cfg.get("pb_offset_y", "0")))
                self.wave_offset_y_val = parse_offset_px(str(cfg.get("wave_offset_y", "0")))
                if "short_wave_offset_y_val" in cfg:
                    self.short_wave_offset_y_val = int(cfg["short_wave_offset_y_val"])
                if "short_sub_offset_y_val" in cfg:
                    self.short_sub_offset_y_val = int(cfg["short_sub_offset_y_val"])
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
            self._set_status(f"已套用「{preset_name}」配色與特效（保留原有比例、聲浪與排版位置）", theme.INFO)
        else:
            self._set_status(f"已完整套用風格模板：{preset_name}", theme.INFO)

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
        self.intro_card_offset_x_val = self.intro_card_offset_y_val = 0
        self._sync_offset_combos()
        self.update_live_preview()
        self._set_status("已重置主片全部元件位置", theme.OK)

    def _on_short_wave_slider_changed(self, val: int):
        self.short_wave_offset_y_val = int(val)
        self.lbl_short_wave_y.setText(f"{val:+d} px" if val != 0 else "0 px")
        if not self._suppress_ui_events and self.preview_mode == "short":
            self.update_live_preview()

    def _on_short_intro_slider_changed(self, val: int):
        self.short_intro_card_offset_y_val = int(val)
        self.lbl_short_intro_y.setText(f"{val:+d} px" if val != 0 else "0 px")
        if not self._suppress_ui_events:
            if self.preview_mode != "short":
                self.set_preview_mode("short")
            else:
                self.update_live_preview()

    def _sync_short_intro_slider(self):
        if not hasattr(self, "sl_short_intro_y"):
            return
        self._suppress_ui_events = True
        try:
            v = int(self.short_intro_card_offset_y_val)
            clamped = max(self.sl_short_intro_y.minimum(), min(self.sl_short_intro_y.maximum(), v))
            self.sl_short_intro_y.setValue(clamped)
            self.lbl_short_intro_y.setText(f"{v:+d} px" if v != 0 else "0 px")
        finally:
            self._suppress_ui_events = False

    def reset_short_positions(self):
        self.short_cd_offset_x_val = self.short_cd_offset_y_val = 0
        self.short_sub_offset_x_val = self.short_sub_offset_y_val = 0
        self.short_pb_offset_x_val = self.short_pb_offset_y_val = 0
        self.short_wave_offset_y_val = 0
        self.short_cta_offset_x_val = self.short_cta_offset_y_val = 0
        self.short_cta_sub_offset_x_val = self.short_cta_sub_offset_y_val = 0
        self.short_intro_card_offset_x_val = self.short_intro_card_offset_y_val = 0
        self._suppress_ui_events = True
        try:
            self.sl_short_wave_y.setValue(0)
            self.lbl_short_wave_y.setText("0 px")
            if hasattr(self, "sl_short_intro_y"):
                self.sl_short_intro_y.setValue(0)
                self.lbl_short_intro_y.setText("0 px")
        finally:
            self._suppress_ui_events = False
        self.update_live_preview()
        self._set_status("已重置 9:16 直式短片所有元件位置", theme.OK)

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
        self._push_undo_snapshot("短片範圍")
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
        self._push_undo_snapshot("短片範圍")
        s_t = self._parse_time_str(self.ent_short_start.text())
        e_t = s_t + float(add_sec)
        if self.audio_duration > 0:
            e_t = min(self.audio_duration, e_t)
        self.ent_short_end.setText(self._format_mmss_short(e_t))
        self._refresh_dual_short_ui()

    @staticmethod
    def _normalize_extra_short_clip(item, default_idx: int = 2) -> dict:
        if isinstance(item, dict):
            s = float(item.get("start", 0.0))
            e = float(item.get("end", s + 30.0))
            lbl = str(item.get("label") or f"S{default_idx}").strip()
            vp = str(item.get("visual_path") or "").strip()
            return {"start": round(max(0.0, s), 1), "end": round(max(s + 2.0, e), 1), "label": lbl, "visual_path": vp}
        s = float(item[0])
        e = float(item[1])
        lbl = str(item[2]).strip() if len(item) >= 3 and item[2] else f"S{default_idx}"
        vp = str(item[3]).strip() if len(item) >= 4 and item[3] else ""
        return {"start": round(max(0.0, s), 1), "end": round(max(s + 2.0, e), 1), "label": lbl, "visual_path": vp}

    def _get_normalized_extra_shorts(self) -> List[dict]:
        raw = list(getattr(self, "extra_short_clips", None) or ())
        out = [self._normalize_extra_short_clip(it, i) for i, it in enumerate(raw, start=2)]
        self.extra_short_clips = out
        return out

    def _get_active_short_visual_path(self) -> str:
        idx = int(getattr(self, "active_short_index", 0))
        extras = self._get_normalized_extra_shorts()
        if 1 <= idx <= len(extras):
            vp = str(extras[idx - 1].get("visual_path") or "").strip()
            if vp:
                return vp
        return self.ent_short_visual.text().strip() if hasattr(self, "ent_short_visual") else ""

    def _get_active_short_time_range(self, total_dur: float) -> Tuple[float, float]:
        idx = int(getattr(self, "active_short_index", 0))
        extras = self._get_normalized_extra_shorts()
        if 1 <= idx <= len(extras):
            clip = extras[idx - 1]
            s_t = max(0.0, float(clip["start"]))
            e_t = max(s_t + 2.0, float(clip["end"]))
            if total_dur > 0:
                s_t = min(s_t, max(0.0, total_dur - 2.0))
                e_t = min(total_dur, max(s_t + 2.0, e_t))
            return round(s_t, 1), round(e_t, 1)
        return self._get_short_time_range(total_dur)

    def _ensure_active_short_visual_cache(self):
        sv = self._get_active_short_visual_path()
        if sv == getattr(self, "_cached_short_bg_path", ""):
            if not sv or self.cached_short_bg_raw is not None:
                return
        self._close_preview_video()
        self.cached_bg_treated_key = None
        if sv and os.path.exists(sv):
            self.load_short_visual_cache(sv)
        else:
            self.cached_short_bg_raw = None
            self.cached_short_bg_size = None
            self._cached_short_bg_path = ""

    def _suggest_next_extra_short_range(self) -> Tuple[float, float]:
        """自動挑選一段不與現有 9:16 切片完全重疊的預設區間，方便使用者一新增就能拖曳兩條時間軸。"""
        dur = float(self.audio_duration) if self.audio_duration > 4.0 else 180.0
        s1, e1 = self._get_short_time_range(dur)
        occupied = [(s1, e1)]
        for c in self._get_normalized_extra_shorts():
            occupied.append((float(c["start"]), float(c["end"])))
        last_e = max(e for _, e in occupied)
        clip_len = min(30.0, max(10.0, dur * 0.25))
        if last_e + 5.0 + 10.0 <= dur:
            ns = min(dur - 10.0, last_e + 5.0)
            ne = min(dur, ns + clip_len)
        else:
            first_s = min(s for s, _ in occupied)
            if first_s >= 12.0:
                ns = max(0.0, first_s - clip_len - 2.0)
                ne = max(ns + 8.0, first_s - 2.0)
            else:
                ns = max(0.0, min(dur - 10.0, s1 + 15.0))
                ne = min(dur, ns + clip_len)
        return round(ns, 1), round(max(ns + 2.0, ne), 1)

    def _add_new_extra_short_timeline(self):
        extras = self._get_normalized_extra_shorts()
        if len(extras) >= 4:
            QMessageBox.information(self, "已達上限", "單曲最多額外新增 4 支 9:16 時間軸（含主切片共 5 支）。")
            return
        self._push_undo_snapshot("新增短片")
        ns, ne = self._suggest_next_extra_short_range()
        slot_num = len(extras) + 2
        extras.append({"start": ns, "end": ne, "label": f"S{slot_num}", "visual_path": ""})
        self.extra_short_clips = extras
        self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=True)
        self.set_preview_mode("short", short_index=len(extras))
        self._set_status(
            f"已新增第 {slot_num} 支 9:16 切片時間軸（{self._format_mmss_short(ns)}~{self._format_mmss_short(ne)}），可直接拖曳底部時間軸拉桿與指定專屬背景！",
            theme.INFO,
        )

    def _remove_extra_short_timeline(self, extra_idx: int):
        extras = self._get_normalized_extra_shorts()
        if not (0 <= extra_idx < len(extras)):
            return
        self._push_undo_snapshot("移除短片")
        extras.pop(extra_idx)
        self.extra_short_clips = extras
        if self.active_short_index > len(extras):
            self.active_short_index = 0
        elif self.active_short_index == extra_idx + 1:
            self.active_short_index = 0
        self._ensure_active_short_visual_cache()
        self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=True)
        if self.preview_mode == "short":
            self.update_live_preview()
        self._set_status(f"已移除該支額外 9:16 切片時間軸（目前共 {len(extras) + 1} 支 9:16）", theme.HINT)

    def _set_extra_short_boundary(self, extra_idx: int, which: str):
        extras = self._get_normalized_extra_shorts()
        if not (0 <= extra_idx < len(extras)):
            return
        self._push_undo_snapshot("短片範圍")
        cur_t = self.audio_player.current_time() if self.audio_player.is_playing else self.preview_time
        clip = extras[extra_idx]
        if which == "start":
            clip["start"] = round(max(0.0, cur_t), 1)
            if clip["end"] <= clip["start"] + 2.0:
                max_d = self.audio_duration if self.audio_duration > 2.0 else (clip["start"] + 30.0)
                clip["end"] = round(min(max_d, clip["start"] + 30.0), 1)
        else:
            clip["end"] = round(max(clip["start"] + 2.0, cur_t), 1)
        self.extra_short_clips[extra_idx] = clip
        if extra_idx < len(self._extra_short_rows):
            row = self._extra_short_rows[extra_idx]
            self._suppress_ui_events = True
            try:
                row["ent_start"].setText(self._format_mmss_short(clip["start"]))
                row["ent_end"].setText(self._format_mmss_short(clip["end"]))
            finally:
                self._suppress_ui_events = False
            self._update_extra_short_row_summary(extra_idx)
        self._refresh_multi_shorts_label(rebuild_cards=False, sync_tl=True)

    def _on_extra_short_time_text_changed(self, extra_idx: int):
        if self._suppress_ui_events:
            return
        extras = self._get_normalized_extra_shorts()
        if not (0 <= extra_idx < len(extras)) or extra_idx >= len(self._extra_short_rows):
            return
        row = self._extra_short_rows[extra_idx]
        s_t = max(0.0, float(self._parse_time_str(row["ent_start"].text())))
        e_t = float(self._parse_time_str(row["ent_end"].text()))
        if e_t <= s_t + 2.0:
            e_t = s_t + 2.0
        if self.audio_duration > 2.0:
            s_t = min(s_t, max(0.0, self.audio_duration - 2.0))
            e_t = min(self.audio_duration, max(s_t + 2.0, e_t))
        extras[extra_idx]["start"] = round(s_t, 1)
        extras[extra_idx]["end"] = round(e_t, 1)
        self._update_extra_short_row_summary(extra_idx)
        self._refresh_multi_shorts_label(rebuild_cards=False, sync_tl=True)

    def _on_extra_short_visual_selected(self, extra_idx: int, path: str):
        extras = self._get_normalized_extra_shorts()
        if not (0 <= extra_idx < len(extras)):
            return
        self._push_undo_snapshot("短片背景")
        extras[extra_idx]["visual_path"] = path.strip()
        if extra_idx < len(self._extra_short_rows):
            self._extra_short_rows[extra_idx]["ent_visual"].setText(path.strip())
        self._refresh_multi_shorts_label(rebuild_cards=False, sync_tl=False)
        self.set_preview_mode("short", short_index=extra_idx + 1)
        self._set_status(
            f"已設定 S{extra_idx + 2} 專屬直版背景：{os.path.basename(path)}（已切換預覽）",
            theme.INFO,
        )

    def _clear_extra_short_visual(self, extra_idx: int):
        extras = self._get_normalized_extra_shorts()
        if not (0 <= extra_idx < len(extras)):
            return
        self._push_undo_snapshot("短片背景")
        extras[extra_idx]["visual_path"] = ""
        if extra_idx < len(self._extra_short_rows):
            self._extra_short_rows[extra_idx]["ent_visual"].clear()
        if self.active_short_index == extra_idx + 1:
            self._cached_short_bg_path = ""
            self._ensure_active_short_visual_cache()
            self.update_live_preview()
        self._refresh_multi_shorts_label(rebuild_cards=False, sync_tl=False)

    def _update_extra_short_row_summary(self, extra_idx: int):
        extras = self._get_normalized_extra_shorts()
        if not (0 <= extra_idx < len(extras)) or extra_idx >= len(self._extra_short_rows):
            return
        clip = extras[extra_idx]
        s_t, e_t = float(clip["start"]), float(clip["end"])
        dur = max(0.0, e_t - s_t)
        subs, _ = self._get_cached_subtitles()
        in_range = sum(1 for (ss, ee, _) in subs if ee > s_t and ss < e_t)
        self._extra_short_rows[extra_idx]["lbl_summary"].setText(f"{dur:.1f}s · {in_range} 句")

    def _rebuild_extra_short_cards(self):
        if not hasattr(self, "extra_shorts_layout"):
            return
        while self.extra_shorts_layout.count():
            item = self.extra_shorts_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._extra_short_rows = []
        extras = self._get_normalized_extra_shorts()
        palette = theme.SHORT_SLOTS[1:]

        for idx, clip in enumerate(extras):
            slot_num = idx + 2
            accent = palette[idx % len(palette)]
            box = QFrame()
            box.setObjectName("ShortCard")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(9, 8, 9, 8)
            bl.setSpacing(6)

            hdr = QHBoxLayout()
            hdr.setSpacing(6)
            lbl_tag = QLabel(f"S{slot_num} · 9:16 切片 #{slot_num}")
            lbl_tag.setStyleSheet(theme.text(accent, bold=True))
            lbl_sum = QLabel("")
            lbl_sum.setStyleSheet(theme.text(theme.HINT, numbers=True))
            btn_prev = QPushButton("預覽")
            btn_prev.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_prev.clicked.connect(lambda _=False, s_idx=idx + 1: self.set_preview_mode("short", short_index=s_idx))
            btn_del = QPushButton("移除")
            btn_del.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_del.clicked.connect(lambda _=False, ex_i=idx: self._remove_extra_short_timeline(ex_i))
            hdr.addWidget(lbl_tag)
            hdr.addWidget(lbl_sum)
            hdr.addStretch()
            hdr.addWidget(btn_prev)
            hdr.addWidget(btn_del)
            bl.addLayout(hdr)

            t_row = QHBoxLayout()
            t_row.setSpacing(4)
            l_s = QLabel("起")
            l_s.setStyleSheet(theme.text(theme.HINT))
            ent_s = QLineEdit(self._format_mmss_short(clip["start"]))
            ent_s.setStyleSheet(theme.text(accent, bold=True, numbers=True))
            ent_s.textChanged.connect(lambda _t="", ex_i=idx: self._on_extra_short_time_text_changed(ex_i))
            btn_cs = QPushButton("設目前")
            btn_cs.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_cs.clicked.connect(lambda _=False, ex_i=idx: self._set_extra_short_boundary(ex_i, "start"))

            l_e = QLabel("終")
            l_e.setStyleSheet(theme.text(theme.HINT))
            ent_e = QLineEdit(self._format_mmss_short(clip["end"]))
            ent_e.setStyleSheet(theme.text(theme.TEXT_2, bold=True, numbers=True))
            ent_e.textChanged.connect(lambda _t="", ex_i=idx: self._on_extra_short_time_text_changed(ex_i))
            btn_ce = QPushButton("設目前")
            btn_ce.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_ce.clicked.connect(lambda _=False, ex_i=idx: self._set_extra_short_boundary(ex_i, "end"))

            t_row.addWidget(l_s)
            t_row.addWidget(ent_s, 1)
            t_row.addWidget(btn_cs)
            t_row.addWidget(l_e)
            t_row.addWidget(ent_e, 1)
            t_row.addWidget(btn_ce)
            bl.addLayout(t_row)

            lv = QLabel(f"S{slot_num} 專屬背景影片 / 圖片（留空跟隨第 1 支 9:16 背景）")
            lv.setStyleSheet(theme.text(theme.HINT))
            bl.addWidget(lv)
            r_v, ent_v = self._make_file_row(
                "拖入或選擇 .mp4 / .jpg / .png（留空沿用主 9:16）",
                "影片或圖片 (*.mp4 *.mov *.avi *.mkv *.jpg *.png *.jpeg *.webp)",
                lambda p, ex_i=idx: self._on_extra_short_visual_selected(ex_i, p),
                clear_cb=lambda ex_i=idx: self._clear_extra_short_visual(ex_i),
            )
            if clip.get("visual_path"):
                ent_v.setText(clip["visual_path"])
            bl.addLayout(r_v)

            self.extra_shorts_layout.addWidget(box)
            self._extra_short_rows.append({
                "box": box,
                "ent_start": ent_s,
                "ent_end": ent_e,
                "ent_visual": ent_v,
                "lbl_summary": lbl_sum,
            })
            self._update_extra_short_row_summary(idx)

    def _sync_mon_short_slot_combo(self):
        if not hasattr(self, "cb_mon_short_slot"):
            return
        extras = self._get_normalized_extra_shorts()
        if not extras:
            self.cb_mon_short_slot.hide()
            return
        self._suppress_ui_events = True
        try:
            self.cb_mon_short_slot.clear()
            self.cb_mon_short_slot.addItem("S1 · 主 9:16")
            for idx, clip in enumerate(extras, start=2):
                has_bg = "· 專屬背景" if clip.get("visual_path") else ""
                self.cb_mon_short_slot.addItem(f"S{idx} · 第 {idx} 支 {has_bg}".strip())
            act = max(0, min(len(extras), int(getattr(self, "active_short_index", 0))))
            self.active_short_index = act
            self.cb_mon_short_slot.setCurrentIndex(act)
            self.cb_mon_short_slot.show()
        finally:
            self._suppress_ui_events = False

    def _refresh_multi_shorts_label(self, rebuild_cards: bool = False, sync_tl: bool = True):
        if not hasattr(self, "lbl_multi_shorts"):
            return
        clips = self._get_normalized_extra_shorts()
        if not clips:
            self.lbl_multi_shorts.setText("多段精華：未額外排程（僅輸出上方主切片）")
            self.lbl_multi_shorts.setStyleSheet(theme.text(theme.HINT))
            if hasattr(self, "btn_add_extra_short"):
                self.btn_add_extra_short.setText("＋ 新增第 2 支 9:16 切片時間軸")
                self.btn_add_extra_short.setEnabled(True)
            if hasattr(self, "btn_clear_extra_shorts"):
                self.btn_clear_extra_shorts.hide()
        else:
            parts = []
            for i, c in enumerate(clips, start=2):
                bg_tag = f"·{os.path.basename(c['visual_path'])[:10]}" if c.get("visual_path") else ""
                parts.append(f"S{i} {self._format_mmss_short(c['start'])}~{self._format_mmss_short(c['end'])}{bg_tag}")
            self.lbl_multi_shorts.setText(f"額外排程 {len(clips)} 支（共 {len(clips) + 1} 支 9:16）：" + "、".join(parts))
            self.lbl_multi_shorts.setStyleSheet(theme.text(theme.TEXT_2, bold=True))
            if hasattr(self, "btn_add_extra_short"):
                next_n = len(clips) + 2
                self.btn_add_extra_short.setText(f"＋ 新增第 {next_n} 支 9:16 切片時間軸" if len(clips) < 4 else "已達上限（共 5 支 9:16）")
                self.btn_add_extra_short.setEnabled(len(clips) < 4)
            if hasattr(self, "btn_clear_extra_shorts"):
                self.btn_clear_extra_shorts.show()
        if rebuild_cards:
            self._rebuild_extra_short_cards()
        self._sync_mon_short_slot_combo()
        if sync_tl:
            self._sync_timeline()

    def _auto_detect_multi_shorts(self):
        from core.beat_analyzer import suggest_multi_short_ranges
        if self.audio_duration <= 1.0:
            QMessageBox.information(self, "請先載入音訊", "請先載入歌曲後再自動偵測多段精華 Shorts。")
            return
        ranges = suggest_multi_short_ranges(self.rhythm_data, self.audio_duration, count=3)
        if not ranges:
            return
        self._push_undo_snapshot("自動排程短片")
        s1, e1, _ = ranges[0]
        self._suppress_ui_events = True
        try:
            self.ent_short_start.setText(self._format_mmss_short(s1))
            self.ent_short_end.setText(self._format_mmss_short(e1))
        finally:
            self._suppress_ui_events = False
        self.extra_short_clips = [
            {"start": round(float(es), 1), "end": round(float(ee), 1), "label": str(elbl), "visual_path": ""}
            for es, ee, elbl in ranges[1:]
        ]
        self._refresh_dual_short_ui(sync_tl=False)
        self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=True)
        self._set_status(f"已自動排程 {len(ranges)} 支 9:16 精華短片（可直接拖曳各條時間軸與各自設定背景）", theme.INFO)

    def _add_current_range_to_multi_shorts(self):
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        if e_t <= s_t + 2.0:
            return
        extras = self._get_normalized_extra_shorts()
        if len(extras) >= 4:
            QMessageBox.information(self, "已達上限", "單曲最多額外排程 4 支精華短片（含主切片共 5 支）。")
            return
        self._push_undo_snapshot("新增短片")
        idx = len(extras) + 2
        extras.append({"start": round(float(s_t), 1), "end": round(float(e_t), 1), "label": f"精華{idx}", "visual_path": ""})
        self.extra_short_clips = extras
        self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=True)

    def _clear_multi_shorts(self):
        self._push_undo_snapshot("清除額外短片")
        self.extra_short_clips = []
        self.active_short_index = 0
        self._ensure_active_short_visual_cache()
        self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=True)
        if self.preview_mode == "short":
            self.update_live_preview()

    def _export_spotify_canvas_action(self):
        from core.render_engine import export_spotify_canvas
        sv = self.ent_short_visual.text().strip()
        v_path = sv if (sv and os.path.exists(sv)) else self.ent_visual.text().strip()
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        clean_title = self._clean_filename(self.ent_song_title.text().strip() or "Track")
        out_p = os.path.join(out_dir, f"{clean_title}_spotify_canvas.mp4")
        self._set_status("正在匯出 8 秒 9:16 Spotify Canvas 無縫循環影片...", theme.INFO)

        done = threading.Event()
        holder: dict = {}

        def _worker():
            try:
                holder["path"] = export_spotify_canvas(visual_path=v_path, output_path=out_p, duration=8.0, fps=30)
            except Exception as exc:
                holder["err"] = str(exc)
            finally:
                done.set()

        def _poll():
            if done.is_set():
                self._canvas_poll_timer.stop()
                if holder.get("err"):
                    self._set_status(f"Spotify Canvas 匯出失敗：{holder['err']}", theme.BAD)
                    QMessageBox.critical(self, "匯出失敗", holder["err"])
                else:
                    self._set_status(f"Spotify Canvas 已匯出：{os.path.basename(out_p)}", theme.OK)
                    QMessageBox.information(self, "Spotify Canvas 匯出完成", f"已儲存 8 秒 9:16 無聲循環短片：\n{out_p}")

        self._canvas_poll_timer = QTimer(self)
        self._canvas_poll_timer.setInterval(150)
        self._canvas_poll_timer.timeout.connect(_poll)
        self._canvas_poll_timer.start()
        threading.Thread(target=_worker, name="spotify-canvas", daemon=True).start()

    def _refresh_dual_short_ui(self, *_args, sync_tl: bool = True):
        if self._suppress_ui_events:
            return
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        dur = max(0.0, e_t - s_t)
        subs, _ = self._get_cached_subtitles()
        in_range = sum(1 for (ss, ee, _) in subs if ee > s_t and ss < e_t)
        self.lbl_short_summary.setText(f"切片長度：{dur:.1f} 秒 ｜ 涵蓋 {in_range} 句歌詞")

        src_note = "自訂直版圖影" if self.ent_short_visual.text().strip() else "智慧裁切主背景"
        more = len(self._get_normalized_extra_shorts())
        self.sw_dual_short.set_detail(
            f"{self._format_mmss_short(s_t)}–{self._format_mmss_short(e_t)}" + (f" 等 {more + 1} 支" if more else "") + f"，{src_note}")
        self.export_dialog.refresh()

        if sync_tl:
            self._sync_timeline()

    def _update_res_pill(self):
        aspect = "9:16 直式 (1080x1920)" if self.preview_mode == "short" else self.cb_aspect.currentText()
        W, H = get_canvas_size(aspect)
        self.lbl_res_pill.setText(f"{W} × {H}")

    def set_preview_mode(self, mode: str, short_index: Optional[int] = None):
        mode = "short" if mode == "short" else "main"
        returning_to_main = mode == "main" and self.preview_mode == "short"
        self.preview_mode = mode
        if short_index is not None:
            extras = self._get_normalized_extra_shorts()
            self.active_short_index = max(0, min(len(extras), int(short_index)))
        if mode == "short":
            self._ensure_active_short_visual_cache()
            s_t, e_t = self._get_active_short_time_range(self.audio_duration)
            if self.audio_duration > 0 and (self.preview_time < s_t or self.preview_time > e_t):
                self.preview_time = s_t
                self._update_timecode(s_t)
                if self.audio_player.is_playing:
                    self.audio_player.play(s_t)
            self.btn_mon_main.setProperty("active", "")
            self.btn_mon_short.setProperty("active", "short")
            slot_tag = f"S{self.active_short_index + 1}"
            self._sync_mon_short_slot_combo()
            self._set_status(
                f"9:16 短片預覽模式 [{slot_tag}]（{self._format_mmss_short(s_t)}~{self._format_mmss_short(e_t)}，可直接拖曳元件與時間軸拉桿）",
                theme.OK if self.active_short_index == 0 else theme.INFO,
            )
        else:
            self.btn_mon_main.setProperty("active", "main")
            self.btn_mon_short.setProperty("active", "")
            self._set_status("已切回主片預覽模式", theme.INFO)

        for row in self.element_rows.values():
            row.set_mode(mode)
        gone = "prelude" if mode == "short" else "cta"  # Not part of the picture now shown.
        self.select("video" if self.selection == gone else self.selection)
        for b in (self.btn_mon_main, self.btn_mon_short):
            b.style().unpolish(b)
            b.style().polish(b)

        self.cached_bg_treated_key = None
        self.cached_cd_key = None
        self._update_res_pill()
        self._sync_timeline()
        if returning_to_main and self._get_main_trim_range() != (0.0, None):
            self._sync_main_trim_start()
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

    def _widget_to_canvas_xy(self, wx: int, wy: int, clamp: bool = False) -> Optional[Tuple[int, int]]:
        rect = self.canvas.get_image_rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return None
        if not rect.contains(wx, wy):
            if not clamp:
                return None
            wx = max(rect.left(), min(rect.right(), wx))
            wy = max(rect.top(), min(rect.bottom(), wy))
        aspect = self._get_active_aspect_and_offsets()[0]
        W, H = get_canvas_size(aspect)
        cx = int(round((wx - rect.x()) * W / rect.width()))
        cy = int(round((wy - rect.y()) * H / rect.height()))
        return cx, cy

    def _hit_test(self, cx: int, cy: int) -> Optional[str]:
        if self.last_intro_card_bbox:
            x1, y1, x2, y2 = self.last_intro_card_bbox
            if x1 - 12 <= cx <= x2 + 12 and y1 - 12 <= cy <= y2 + 12:
                return "intro_card"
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

    def _on_canvas_click(self, wx: int, wy: int):
        """A click selects what is under the pointer and changes nothing in the project."""
        pt = self._widget_to_canvas_xy(wx, wy)
        hit = self._hit_test(*pt) if pt else None
        if hit:
            self.select(PICTURE_PARTS[hit])
        elif pt is None:
            self.select("video")
        elif self._opener_shown:
            self.select("prelude")
        else:
            self._select_clip_at_playhead()

    def _select_clip_at_playhead(self):
        lane, t = self.video_lane, self.preview_time
        own_picture = self.preview_mode == "short" and self._has_dedicated_short_visual()
        clip = None if own_picture else next(
            (i for i, s in enumerate(lane.track()) if s["start_sec"] <= t < s["end_sec"] and not s.get("fill")), None)
        if clip is None:
            self.select("video")
            return
        lane.selected = {clip}
        lane.setFocus()
        lane.refresh()
        if not lane.selected:  # Outside the part of the song that is used.
            self.select("video")

    def _update_canvas_guides(self):
        target = self.dragging_target or self.hover_target
        if target is None and not self.audio_player.is_playing:
            boxes = {"intro_card": self.last_intro_card_bbox, "sub": self.last_sub_bbox, "cd": self.last_cd_bbox,
                     "pb": self.last_pb_bbox, "cta_like": self.last_cta_like_bbox, "cta_sub": self.last_cta_sub_bbox,
                     "watermark": self.last_watermark_bbox, "wave": self.last_wave_bbox}
            chosen = next((box for part, box in boxes.items() if box and PICTURE_PARTS[part] == self.selection), None)
            self.canvas.set_guides(chosen, "", theme.ACCENT, False, False)
            return
        bbox = None
        label = ""
        if target == "intro_card" and self.last_intro_card_bbox:
            ic_lbl = "海報常駐歌名（拖曳調整）" if (hasattr(self, "sw_poster_overlay") and self.sw_poster_overlay.isChecked()) else "開場歌名標題卡（拖曳調整）"
            bbox, label = self.last_intro_card_bbox, ic_lbl
        elif target == "sub" and self.last_sub_bbox:
            bbox, label = self.last_sub_bbox, "字幕（拖曳調整）"
        elif target == "cd" and self.last_cd_bbox:
            bbox, label = self.last_cd_bbox, "黑膠 CD（拖曳調整）"
        elif target == "pb" and self.last_pb_bbox:
            bbox, label = self.last_pb_bbox, "進度條（拖曳調整）"
        elif target == "cta_like" and self.last_cta_like_bbox:
            bbox, label = self.last_cta_like_bbox, "右側按讚引導（拖曳調整）"
        elif target == "cta_sub" and self.last_cta_sub_bbox:
            bbox, label = self.last_cta_sub_bbox, "左下訂閱引導（拖曳調整）"
        elif target == "watermark" and self.last_watermark_bbox:
            bbox, label = self.last_watermark_bbox, "頻道浮水印（拖曳調整）"
        elif target == "wave" and self.last_wave_bbox:
            bbox, label = self.last_wave_bbox, "動態聲浪（上下拖曳調整）"
        self.canvas.set_guides(
            bbox, label, theme.ACCENT, self.snap_guide_v, self.snap_guide_h,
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
        pt = self._widget_to_canvas_xy(wx, wy, clamp=True)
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

        if self.dragging_target == "intro_card":
            ic_base_y = int(H * (0.28 if H > W else 0.30))
            if is_short:
                nx, ny = clamp_element_offset(
                    "intro_card", W, H,
                    self.short_intro_card_offset_x_val + dx,
                    self.short_intro_card_offset_y_val + dy,
                    cd_diam,
                )
                nx, self.snap_guide_v = _snap_to_center(nx, W // 2, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, ic_base_y, H // 2)
                self.short_intro_card_offset_x_val, self.short_intro_card_offset_y_val = nx, ny
                self._sync_short_intro_slider()
            else:
                nx, ny = clamp_element_offset(
                    "intro_card", W, H,
                    self.intro_card_offset_x_val + dx,
                    self.intro_card_offset_y_val + dy,
                    cd_diam,
                )
                nx, self.snap_guide_v = _snap_to_center(nx, W // 2, W // 2)
                ny, self.snap_guide_h = _snap_to_center(ny, ic_base_y, H // 2)
                self.intro_card_offset_x_val, self.intro_card_offset_y_val = nx, ny
        elif self.dragging_target == "sub":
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
        moved = self.dragging_target
        self._pre_drag_snapshot = None
        self.dragging_target = None
        self.snap_guide_v = False
        self.snap_guide_h = False
        self.canvas.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
        self._update_canvas_guides()
        if moved:  # Last, so that the picture keeps its place under the pointer while dragging.
            self.select(PICTURE_PARTS[moved])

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







    # ==================== Phase 3：多專案庫 / 批次佇列渲染 / 逐字時間軸微調 ====================








    # ==================== 即時影音預覽渲染引擎 (25fps 零幽靈字幕) ====================









    # ==================== 字幕解析 & 匯出 ====================




    # ==================== AI 強制對齊背景任務 ====================






    # ==================== AI 人聲辨識補漏詞 / 空檔聽寫任務 ====================







    # ==================== Google Gemini API 雲端創作助理整合 ====================

    # ==================== 雙重輸出：FFmpeg 極速燒錄 & MoviePy 完整高畫質合成 ====================


















    # ==================== 設定與工作進度自動記憶（100% 相容舊檔） ====================












    def _confirm_close(self):
        """製作或對齊進行中時先問一次，避免誤按關閉就丟掉算到一半的影片。"""
        if self._close_confirmed or not (self.is_rendering or self.is_aligning):
            return True
        work = "影片還在製作中" if self.is_rendering else "歌詞還在對齊中"
        box = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, "確定要關閉？", f"{work}。現在關閉會取消這項工作，已完成的影片不受影響。\n\n確定要取消並關閉嗎？",
            box.Yes | box.No, box.No)
        self._close_confirmed = answer == box.Yes
        return self._close_confirmed

    def _retry_close(self):
        self._close_pending = False
        self.close()

    def closeEvent(self, event):
        dialog = getattr(self, "cinema_dialog", None)
        if dialog and dialog.proc:
            dialog.showNormal()
            dialog.log.appendPlainText("歌曲正在製作中，完成後再關閉工作室。")
            event.ignore()
            return
        if not self._confirm_close():
            event.ignore()
            return
        self.cancel_render_event.set()
        self.cancel_align_event.set()
        self._stems_cancel.set()
        self._remotion_preview_cancel.set()
        self.prelude_preview.stop()
        self.video_lane.matcher.cancel.set()
        self.media_bin.pool.clear()
        self.pictures.stop()
        if not self._join_bg_threads(timeout_sec=0) or not (
                self.media_bin.pool.waitForDone(0) and self.pictures.pool.waitForDone(0)):
            event.ignore()
            if not getattr(self, "_close_pending", False):
                self._close_pending = True
                self.setEnabled(False)
                self._set_status("正在取消工作，完成後將自動關閉…", theme.WARN)
                QTimer.singleShot(150, self._retry_close)
            return
        proxies.stop()
        self._close_storyboard_preview_videos()
        self.stop_preview_playback()
        self._close_preview_video()
        self._release_preview_gpu_compositor()
        self.audio_player.cleanup()
        self.save_last_config()
        self.save_session_state()
        super().closeEvent(event)


def launch_studio_app(splash=None):
    multiprocessing.freeze_support()
    setup_logging()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle(StudioProxyStyle("Fusion"))
    app.setStyleSheet(STUDIO_QSS)
    win = DreamerStudioWindow()
    win.show()
    if splash is not None:
        try:
            splash.close()
        except Exception:
            pass
    from PyQt6 import sip
    code = app.exec()
    if not sip.isdeleted(win):
        sip.delete(win)
    sys.exit(code)


if __name__ == "__main__":
    launch_studio_app()
