"""The export window: choose what to make, then press one button."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout,
                             QWidget)

import ui_theme as theme
from studio.workspace import ChoiceCard, MenuCard, field_row
from ui_tools import tool_layout
from ui_widgets import PlainComboBox, ToggleSwitch


class ExportDialog(QDialog):
    """Built once with the main window: saving and rendering read these controls through the studio."""

    def __init__(self, studio, output_dir):
        super().__init__(studio)
        self.studio = w = studio
        self.setWindowTitle("匯出")
        self.resize(640, 520)
        lay = tool_layout(self, "匯出", "要做成什麼？")
        lay.setSpacing(12)

        w.sw_export_main = ChoiceCard("landscape", "橫式 MV", "完整主片，可上傳 YouTube")
        w.sw_export_main.setChecked(True)
        w.sw_dual_short = ChoiceCard("短片", "直式短片", "9:16，使用短片設定的段落")
        w.sw_dual_short.setToolTip("和橫式 MV 一起選時，會在同一次輸出中依序完成。只選這項就只輸出短片。")
        w.sw_ktv_instrumental = ChoiceCard("mic", "伴奏版", "去人聲留歌詞，隨主片輸出")
        w.sw_ktv_instrumental.setToolTip("以 Demucs 分離伴奏，額外輸出一支卡拉 OK 版本 (_KTV.mp4)")
        cover = MenuCard("視覺", "封面圖", "不必輸出影片，單獨產生")
        menu = QMenu(cover)
        for label, mode, pick in (
            ("橫式封面 (1280×720)…", "landscape", False), ("直式封面 (720×1280)…", "portrait", False),
            ("橫式與直式各一張…", "both", False), (None, None, None),
            ("另選圖片做橫式封面…", "landscape", True), ("另選圖片做直式封面…", "portrait", True),
            ("另選圖片做橫式與直式…", "both", True),
        ):
            if label is None:
                menu.addSeparator()
            else:
                menu.addAction(label, lambda m=mode, p=pick: w.export_cover_only_action(m, pick_custom_image=p))
        cover.setMenu(menu)
        self.cover = cover
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, card in enumerate((w.sw_export_main, w.sw_dual_short, w.sw_ktv_instrumental, cover)):
            grid.addWidget(card, i // 2, i % 2)
        lay.addLayout(grid)

        w.sw_export_extras = ToggleSwitch("橫式 MV 附上縮圖與字幕檔 (.srt)")
        w.sw_export_extras.setChecked(True)
        w.sw_export_extras.setToolTip("在同資料夾一併產生 1280×720 YouTube 縮圖與 .srt 字幕檔")
        lay.addWidget(w.sw_export_extras)

        others = QHBoxLayout()
        others.setSpacing(8)
        caption = QLabel("其他")
        caption.setObjectName("FieldLabel")
        others.addWidget(caption)
        w.btn_export_prelude = QPushButton("無聲前奏 MP4")
        w.btn_export_prelude.setToolTip("使用目前歌詞時間軸和圖片製作 16:9 前奏，不需另存歌詞檔。")
        w.btn_export_prelude.clicked.connect(w.export_prelude)
        others.addWidget(w.btn_export_prelude)
        self.canvas = QPushButton("Spotify Canvas（8 秒循環）")
        self.canvas.clicked.connect(w._export_spotify_canvas_action)
        others.addWidget(self.canvas)
        others.addStretch()
        lay.addLayout(others)

        w.ent_output_dir = QLineEdit(output_dir)
        w.ent_output_dir.setReadOnly(True)
        change = QPushButton("變更")
        change.clicked.connect(w.browse_output_dir)
        reveal = theme.icon_only(QPushButton(), "folder", "開啟輸出資料夾")
        reveal.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        reveal.clicked.connect(w.open_output_dir)
        row = field_row("存到", w.ent_output_dir)
        row.layout().addWidget(change)
        row.layout().addWidget(reveal)
        lay.addWidget(row)

        w.btn_convert = QPushButton()
        w.btn_convert.setProperty("variant", "primary")
        w.btn_convert.clicked.connect(self.start)
        lay.addWidget(w.btn_convert)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet(theme.text(theme.HINT))
        lay.addWidget(self.note)

        # The main window's progress line moves here while this window is open.
        self.progress_slot = QVBoxLayout()
        lay.addLayout(self.progress_slot)

        self.more = theme.fold(QPushButton(), False, "進階設定", "收合進階設定")
        self.more.setProperty("variant", "ghost")
        self.more.clicked.connect(lambda: self.show_advanced(self.advanced.isHidden()))
        lay.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
        self.advanced = QWidget()
        adv = QVBoxLayout(self.advanced)
        adv.setContentsMargins(0, 0, 0, 0)
        adv.setSpacing(8)
        w.cb_fps = PlainComboBox()
        w.cb_fps.addItems(["24fps (輕量)", "30fps (推薦)", "60fps (超順)"])
        w.cb_fps.setCurrentText("30fps (推薦)")
        w.cb_fps.currentTextChanged.connect(w._refresh_prelude)
        w.cb_quality = PlainComboBox()
        w.cb_quality.addItems(["高畫質 (小檔清晰)", "極速渲染"])
        pair = QHBoxLayout()
        pair.setSpacing(12)
        pair.addWidget(field_row("幀率", w.cb_fps), 1)
        pair.addWidget(field_row("畫質", w.cb_quality), 1)
        adv.addLayout(pair)
        w.sw_gpu = ToggleSwitch("GPU 加速")
        w.sw_gpu.setChecked(True)
        w.sw_gpu.setToolTip("啟用 NVIDIA NVENC 硬體加速編碼（若無獨顯自動無縫退回 CPU）")
        w.sw_loudnorm = ToggleSwitch("響度調整至 -14 LUFS")
        w.sw_loudnorm.setToolTip("選配：以全曲固定線性增益調整（預設關閉以保留原音檔音量與動態）")
        pair = QHBoxLayout()
        pair.setSpacing(12)
        pair.addWidget(w.sw_gpu, 1)
        pair.addWidget(w.sw_loudnorm, 1)
        adv.addLayout(pair)
        w.btn_fast_burn = QPushButton("極速直壓字幕（不含黑膠與聲浪）")
        w.btn_fast_burn.setToolTip("FFmpeg 硬壓字幕，約 10~20 秒完工。依上方勾選輸出橫式 MV 與直式短片。")
        w.btn_fast_burn.clicked.connect(w.start_fast_burn_thread)
        adv.addWidget(w.btn_fast_burn, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced.hide()
        lay.addWidget(self.advanced)
        lay.addStretch()

        w.sw_export_main.toggled.connect(self._main_toggled)
        w.sw_ktv_instrumental.toggled.connect(self._ktv_toggled)
        w.sw_dual_short.toggled.connect(lambda: w._refresh_dual_short_ui())
        w.sw_dual_short.toggled.connect(self.refresh)
        self.refresh()

    # The backing track is rendered together with the wide video, never alone.
    def _main_toggled(self, on):
        if not on:
            self.studio.sw_ktv_instrumental.setChecked(False)
        self.refresh()

    def _ktv_toggled(self, on):
        if on:
            self.studio.sw_export_main.setChecked(True)
        self.refresh()

    def show_advanced(self, on=True):
        self.advanced.setVisible(on)
        theme.fold(self.more, on, "進階設定", "收合進階設定")
        self.resize(self.width(), 660 if on else 520)

    def count(self):
        w = self.studio
        shorts = 1 + len(w._get_normalized_extra_shorts()) if w.sw_dual_short.isChecked() else 0
        return w.sw_export_main.isChecked() + w.sw_ktv_instrumental.isChecked() + shorts

    def refresh(self, *_):
        w = self.studio
        n, busy = self.count(), w.is_rendering or w.is_aligning
        w.btn_convert.setText("處理中…" if busy else f"開始匯出 {n} 支影片" if n else "開始匯出")
        w.btn_convert.setEnabled(bool(n) and not busy)
        w.btn_fast_burn.setEnabled((w.sw_export_main.isChecked() or w.sw_dual_short.isChecked()) and not busy)
        self.canvas.setEnabled(not busy)
        self.note.setText("" if n else "請先選擇橫式 MV 或直式短片。")
        self.note.setVisible(not n)

    def start(self):
        w = self.studio
        if w.sw_export_main.isChecked():
            w.start_processing_thread()
        elif w.sw_dual_short.isChecked():
            w.start_short_only_thread()

    def showEvent(self, event):
        super().showEvent(event)
        self.progress_slot.addWidget(self.studio.activity)
        self.studio.activity.show()
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.studio.dock_activity()
