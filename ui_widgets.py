# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — PyQt6 現代影音剪輯工作室元件庫 (CapCut Pro × Suno Studio × Linear 混合設計語言)
包含：
- 全域 Obsidian Studio QSS 設計系統
- ToggleSwitch：抗鋸齒 iOS/macOS 滑動開關
- DropLineEdit：原生拖放檔案發光輸入框
- ColorSwatchWidget：雙色主題漸層色票膠囊
- CinemaPreviewCanvas：高 DPI 即時影音預覽畫布（直接拖曳元件 + 磁吸雷射輔助線）
- StudioTimelineWidget：全寬多軌剪輯時間軸（時間尺規 + 漸層波形軌 + 逐句圓角歌詞色塊 + 9:16 短片綠框拖曳手把）
- LyricsCodeEditor：附行號溝槽、播放高亮、紅字未匹配標註與雙擊即時試聽的專業歌詞編輯器
"""

import math
import os
import tempfile
import threading
import time
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from PIL import Image
from ui_tools import tool_layout
from PyQt6.QtCore import QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextBlockFormat,
    QTextCharFormat,
    QTextFormat,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QProxyStyle,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


# ==================== 自訂高解析下拉箭頭 SVG 資產 ====================
def _ensure_combo_chevron_svg() -> str:
    """產出抗鋸齒向下 V 形箭頭 SVG 快取檔，供 QComboBox::down-arrow 穩定顯示於所有 DPI。"""
    svg_path = os.path.join(tempfile.gettempdir(), "dreamer_studio_chevron_down.svg")
    svg_data = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
        '<path d="M2.5 4.25L6 7.75L9.5 4.25" fill="none" stroke="#94A3B8" '
        'stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    )
    try:
        if not os.path.exists(svg_path):
            with open(svg_path, "w", encoding="utf-8") as f:
                f.write(svg_data)
    except Exception:
        return ""
    return svg_path.replace("\\", "/")


_COMBO_CHEVRON_URL = _ensure_combo_chevron_svg()


class StudioProxyStyle(QProxyStyle):
    """預留給工作室主視窗的 Fusion 擴充樣式。"""

    def __init__(self, base_style: str = "Fusion"):
        super().__init__(base_style)


# ==================== 主流深空剪輯檯 QSS 設計系統 ====================
STUDIO_QSS = """
QWidget {
    background-color: transparent;
    color: #EEF2FF;
    font-family: "Microsoft JhengHei UI", "Segoe UI", sans-serif;
    font-size: 12px;
}

QMainWindow, #RootShell {
    background-color: #0B0D12;
}

QDialog, QMessageBox, QInputDialog {
    background-color: #0E121B;
    color: #EEF2FF;
}

QCheckBox {
    color: #CBD5E1;
    spacing: 8px;
}

QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #334155;
    background-color: #131826;
}

QCheckBox::indicator:hover {
    border-color: #38BDF8;
}

QCheckBox::indicator:checked {
    background-color: #06B6D4;
    border-color: #22D3EE;
}

/* 頂部極簡指令列 */
#TitleBar {
    background-color: #10131B;
    border-bottom: 1px solid #1E2433;
}

#BrandBadge {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #06B6D4, stop:1 #7C6BF5);
    color: #07090F;
    font-weight: 800;
    font-size: 10px;
    border-radius: 6px;
    padding: 3px 8px;
}

#BrandTitle {
    color: #F8FAFC;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0.4px;
}

#BrandSub {
    color: #6B7694;
    font-size: 11px;
}

#StatusPill {
    background-color: #151A26;
    border: 1px solid #232B3E;
    border-radius: 11px;
    color: #93C5FD;
    font-size: 11px;
    padding: 3px 10px;
}

#VersionBadge {
    background-color: #151B2B;
    border: 1px solid #283450;
    border-radius: 9px;
    color: #7DD3FC;
    font-family: "Consolas", "Segoe UI", sans-serif;
    font-size: 10.5px;
    font-weight: 700;
    padding: 2px 7px;
}

/* 面板與圓角卡片 */
#InspectorPane {
    background-color: #0E1118;
    border-right: 1px solid #1D2230;
}

#StagePane {
    background-color: #090B10;
}

#StudioCard {
    background-color: #121620;
    border: 1px solid #1C2232;
    border-radius: 10px;
}

#StudioCardAlt {
    background-color: #141925;
    border: 1px solid #20283B;
    border-radius: 10px;
}

#CardTitle {
    color: #E2E8F0;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.2px;
}

#CardSub {
    color: #64748B;
    font-size: 10.5px;
}

#FieldLabel {
    color: #8E9AB8;
    font-size: 11px;
    font-weight: 600;
}

#MutedHint {
    color: #6B7794;
    font-size: 11px;
}

/* 膠囊分頁切換列 */
#TabStrip {
    background-color: #131722;
    border: 1px solid #1F2638;
    border-radius: 10px;
    padding: 3px;
}

QPushButton[tabBtn="true"] {
    background-color: transparent;
    color: #8B96B2;
    border: none;
    border-radius: 7px;
    padding: 6px 4px;
    font-size: 11.5px;
    font-weight: 600;
}

QPushButton[tabBtn="true"]:hover {
    color: #E2E8F0;
    background-color: #1B2130;
}

QPushButton[tabBtn="true"][active="true"] {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #26314F, stop:1 #1D253C);
    color: #FFFFFF;
    border: 1px solid #4F6399;
    border-bottom: 2px solid #38BDF8;
}

/* 預覽模式切換膠囊 */
#ModeSegment {
    background-color: #121622;
    border: 1px solid #232B3E;
    border-radius: 9px;
    padding: 2px;
}

QPushButton[segBtn="true"] {
    background-color: transparent;
    color: #8B96B2;
    border: none;
    border-radius: 7px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 700;
}

QPushButton[segBtn="true"]:hover {
    color: #F1F5F9;
}

QPushButton[segBtn="true"][active="main"] {
    background-color: #6366F1;
    color: #FFFFFF;
}

QPushButton[segBtn="true"][active="short"] {
    background-color: #059669;
    color: #FFFFFF;
}

/* 通用按鈕階級 */
QPushButton {
    background-color: #1D2333;
    color: #E2E8F0;
    border: 1px solid #2B344B;
    border-radius: 7px;
    padding: 5px 11px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #262E44;
    border-color: #3D4A6B;
    color: #FFFFFF;
}

QPushButton:pressed {
    background-color: #171C29;
}

QPushButton:disabled {
    background-color: #151924;
    color: #4B556D;
    border-color: #1E2433;
}

QPushButton[variant="primary"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366F1, stop:1 #7C3AED);
    color: #FFFFFF;
    border: 1px solid #818CF8;
    font-weight: 700;
}

QPushButton[variant="primary"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:1 #6D28D9);
}

QPushButton[variant="primary"]:disabled {
    background-color: #20253A;
    color: #5C6682;
    border-color: #262D42;
}

QPushButton[variant="cyan"] {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #06B6D4, stop:1 #10B981);
    color: #041A18;
    border: 1px solid #22D3EE;
    font-weight: 800;
}

QPushButton[variant="cyan"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22D3EE, stop:1 #34D399);
}

QPushButton[variant="cyan"]:disabled {
    background-color: #182529;
    color: #4D6A70;
    border-color: #21343A;
}

QPushButton[variant="teal"] {
    background-color: #0E4A47;
    color: #A7F3D0;
    border: 1px solid #14B8A6;
    font-weight: 700;
}

QPushButton[variant="teal"]:hover {
    background-color: #115E59;
    color: #FFFFFF;
}

QPushButton[variant="danger"] {
    background-color: #3B1522;
    color: #FDA4AF;
    border: 1px solid #881337;
    font-weight: 700;
}

QPushButton[variant="danger"]:hover {
    background-color: #E11D48;
    color: #FFFFFF;
    border-color: #FB7185;
}

QPushButton[variant="indigo"] {
    background-color: #252259;
    color: #C7D2FE;
    border: 1px solid #4338CA;
    font-weight: 700;
}

QPushButton[variant="indigo"]:hover {
    background-color: #3730A3;
    color: #FFFFFF;
}

QPushButton[variant="ghost"] {
    background-color: transparent;
    color: #94A3B8;
    border: none;
    border-radius: 6px;
    padding: 4px 8px;
}

QPushButton[variant="ghost"]:hover {
    background-color: #1E2436;
    color: #FFFFFF;
}

QPushButton[variant="winClose"] {
    background-color: transparent;
    color: #94A3B8;
    border: none;
    border-radius: 0px;
    font-size: 13px;
}

QPushButton[variant="winClose"]:hover {
    background-color: #E11D48;
    color: #FFFFFF;
}

QPushButton[variant="winCtrl"] {
    background-color: transparent;
    color: #94A3B8;
    border: none;
    border-radius: 0px;
    font-size: 13px;
}

QPushButton[variant="winCtrl"]:hover {
    background-color: #232A3E;
    color: #FFFFFF;
}

QPushButton[variant="chip"] {
    background-color: #191F2E;
    color: #CBD5E1;
    border: 1px solid #283148;
    border-radius: 6px;
    padding: 3px 7px;
    font-family: "Consolas", monospace;
    font-size: 11px;
    font-weight: 700;
}

QPushButton[variant="chip"]:hover {
    background-color: #26314A;
    border-color: #38BDF8;
    color: #FFFFFF;
}

QPushButton[variant="playBtn"] {
    background-color: #FFFFFF;
    color: #0B0D12;
    border: none;
    border-radius: 17px;
    font-size: 13px;
    font-weight: 800;
    padding: 0px;
}

QPushButton[variant="playBtn"]:hover {
    background-color: #22D3EE;
    color: #041218;
}

QPushButton[variant="playBtn"][playing="true"] {
    background-color: #F43F5E;
    color: #FFFFFF;
}

QPushButton[variant="playBtn"][playing="true"]:hover {
    background-color: #FB7185;
}

/* 輸入框與下拉選單 */
QLineEdit {
    background-color: #0B0E16;
    color: #F1F5F9;
    border: 1px solid #232B3E;
    border-radius: 7px;
    padding: 5px 9px;
    selection-background-color: #6366F1;
}

QLineEdit:focus {
    border-color: #22D3EE;
    background-color: #0E1320;
}

QLineEdit[dropHover="true"] {
    border: 1.5px solid #22D3EE;
    background-color: #0D1E2B;
}

QComboBox {
    background-color: #0B0E16;
    color: #F1F5F9;
    border: 1px solid #242D42;
    border-radius: 7px;
    padding: 5px 26px 5px 9px;
    min-height: 18px;
}

QComboBox:hover {
    border-color: #3A4768;
}

QComboBox:focus, QComboBox:on {
    border-color: #22D3EE;
}

QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
}

QComboBox::down-arrow {
    image: url(__CHEVRON_DOWN_URL__);
    width: 12px;
    height: 12px;
    margin-right: 6px;
}

QComboBox QAbstractItemView {
    background-color: #141926;
    color: #F1F5F9;
    border: 1px solid #2E3852;
    border-radius: 8px;
    padding: 4px;
    selection-background-color: #6366F1;
    selection-color: #FFFFFF;
    outline: 0;
}

/* 滑桿 */
QSlider::groove:horizontal {
    height: 5px;
    background: #1E2538;
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #06B6D4, stop:1 #7C6BF5);
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: #F8FAFC;
    border: 2px solid #22D3EE;
    width: 13px;
    height: 13px;
    margin: -5px 0;
    border-radius: 7px;
}

QSlider::handle:horizontal:hover {
    background: #22D3EE;
    border-color: #FFFFFF;
}

/* 進度條 */
QProgressBar {
    background-color: #151A28;
    border: 1px solid #222B40;
    border-radius: 4px;
    height: 7px;
    text-align: center;
}

QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #06B6D4, stop:0.5 #6366F1, stop:1 #10B981);
    border-radius: 3px;
}

/* 細緻深色捲軸 */
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 1px;
}

QScrollBar::handle:vertical {
    background: #2A334B;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #3E4C70;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
    height: 0px;
}

QScrollBar:horizontal {
    background: transparent;
    height: 8px;
}

QScrollBar::handle:horizontal {
    background: #2A334B;
    border-radius: 4px;
    min-width: 24px;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: none;
    width: 0px;
}

/* 紅字未匹配檢核列 */
#UnmatchedBar {
    background-color: #2A121D;
    border: 1px solid #881337;
    border-radius: 8px;
}

/* 青綠字 AI 補詞審核列 */
#SupplementedBar {
    background-color: #09262E;
    border: 1px solid #0E7490;
    border-radius: 8px;
}

/* 雙重輸出啟用膠囊 */
#DualBadge {
    background-color: #082F26;
    border: 1px solid #10B981;
    border-radius: 7px;
    color: #34D399;
    font-size: 11px;
    font-weight: 700;
    padding: 4px 10px;
}

/* 底部多軌時間軸外框 */
#TimelineDock {
    background-color: #0E1118;
    border-top: 1px solid #1F2638;
}

/* 分隔條 */
QSplitter::handle {
    background-color: #1A2030;
    width: 2px;
    height: 2px;
}

QSplitter::handle:hover {
    background-color: #22D3EE;
}

/* 對話框深色美化 */
QMessageBox {
    background-color: #131722;
    color: #F1F5F9;
}

QMessageBox QLabel {
    color: #E2E8F0;
    font-size: 12px;
}
""".replace("__CHEVRON_DOWN_URL__", _COMBO_CHEVRON_URL)


# ==================== 0. 滾輪防誤觸：下拉選單／滑桿／數字框需先點選才吃滾輪 ====================
from PyQt6.QtCore import QEvent, QObject  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QSlider,
)


class WheelGuard(QObject):
    """
    全域事件過濾器：捲動設定面板時，滑鼠經過下拉選單、滑桿或數字框不會意外改到數值。
    - 控制項尚未取得焦點（沒被點選）時，滾輪事件改交給外層捲動區，面板照常捲動。
    - 點選控制項後（取得焦點）才可用滾輪微調，與一般專業軟體行為一致。
    - 自訂時間軸（StudioTimelineWidget）等非上述類型元件不受影響。
    """

    # 注意：只防 QSlider，不可用 QAbstractSlider —— 捲軸 QScrollBar 也是 QAbstractSlider，
    # 捲動區會把滾輪轉送給捲軸，若一併攔截會無限互相轉送而堆疊溢位。
    _GUARDED = (QComboBox, QAbstractSpinBox, QSlider)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._forwarding = False

    @classmethod
    def _guarded_owner(cls, w):
        # 數字框的滾輪事件可能落在內部 QLineEdit，往上找兩層
        for _ in range(3):
            if w is None:
                return None
            if isinstance(w, cls._GUARDED):
                return w
            w = w.parentWidget()
        return None

    @staticmethod
    def _make_strong_focus(w) -> None:
        # WheelFocus 會讓 Qt 在派送滾輪前就把焦點給控制項，必須改成 StrongFocus（點擊／Tab 才取得焦點）
        if w.focusPolicy() == Qt.FocusPolicy.WheelFocus:
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @classmethod
    def guard_existing(cls, root) -> None:
        if root is None:
            return
        if isinstance(root, cls._GUARDED):
            cls._make_strong_focus(root)
        for klass in cls._GUARDED:
            for w in root.findChildren(klass):
                cls._make_strong_focus(w)

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.Type.Polish and isinstance(obj, self._GUARDED):
            self._make_strong_focus(obj)
        elif et == QEvent.Type.Wheel and not self._forwarding and isinstance(obj, QWidget):
            target = self._guarded_owner(obj)
            if target is not None and not target.hasFocus():
                area = target.parentWidget()
                while area is not None and not isinstance(area, QAbstractScrollArea):
                    area = area.parentWidget()
                if area is not None:
                    self._forwarding = True
                    try:
                        QApplication.sendEvent(area.viewport(), event)
                    finally:
                        self._forwarding = False
                return True
        return False


def install_wheel_guard(app=None) -> Optional["WheelGuard"]:
    """在 QApplication 安裝一次 WheelGuard（重複呼叫安全）。"""
    app = app or QApplication.instance()
    if app is None:
        return None
    guard = getattr(app, "_dreamer_wheel_guard", None)
    if guard is None:
        guard = WheelGuard(app)
        app.installEventFilter(guard)
        app._dreamer_wheel_guard = guard
    return guard


# ==================== 1. 抗鋸齒 iOS/CapCut 滑動開關 ====================
class ToggleSwitch(QCheckBox):
    def __init__(self, text: str = "", accent: str = "#06B6D4", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self._accent = QColor(accent)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setMinimumHeight(22)
        self._track_w = 34
        self._track_h = 18

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        txt_w = fm.horizontalAdvance(self.text()) + (8 if self.text() else 0)
        return QSize(self._track_w + txt_w + 4, max(22, fm.height() + 4))

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        h = self.height()
        ty = (h - self._track_h) // 2
        track_rect = QRectF(1, ty, self._track_w, self._track_h)

        if self.isChecked():
            bg = self._accent
            border = self._accent.lighter(115)
        else:
            bg = QColor("#20273B")
            border = QColor("#323C59")

        if not self.isEnabled():
            bg = QColor("#181D2B")
            border = QColor("#252C40")

        p.setPen(QPen(border, 1.0))
        p.setBrush(QBrush(bg))
        p.drawRoundedRect(track_rect, self._track_h / 2.0, self._track_h / 2.0)

        # 圓形滑塊
        knob_d = self._track_h - 4
        kx = (1 + self._track_w - knob_d - 2) if self.isChecked() else 3
        ky = ty + 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor("#FFFFFF" if self.isEnabled() else "#64748B")))
        p.drawEllipse(QRectF(kx, ky, knob_d, knob_d))

        # 標籤文字
        if self.text():
            txt_col = QColor("#E2E8F0") if self.isChecked() else QColor("#94A3B8")
            if not self.isEnabled():
                txt_col = QColor("#505A72")
            p.setPen(txt_col)
            p.setFont(self.font())
            txt_rect = QRect(self._track_w + 8, 0, self.width() - self._track_w - 8, h)
            p.drawText(txt_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


# ==================== 2. 支援系統檔案拖放的發光輸入框 ====================
class DropLineEdit(QLineEdit):
    fileDropped = pyqtSignal(str)

    def __init__(self, placeholder: str = "", read_only: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setReadOnly(read_only)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setProperty("dropHover", True)
            self.style().unpolish(self)
            self.style().polish(self)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.setProperty("dropHover", False)
        self.style().unpolish(self)
        self.style().polish(self)

    def dropEvent(self, event):
        self.setProperty("dropHover", False)
        self.style().unpolish(self)
        self.style().polish(self)
        urls = event.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if path and os.path.isfile(path):
                self.fileDropped.emit(path)
                event.acceptProposedAction()


# ==================== 3. 主題雙色漸層膠囊色票 ====================
class ColorSwatchWidget(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._c1 = (0, 240, 255)
        self._c2 = (255, 0, 170)
        self.setFixedSize(48, 14)

    def set_colors(self, c1: Tuple[int, int, int], c2: Tuple[int, int, int]):
        self._c1 = c1
        self._c2 = c2
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QLinearGradient(0, 0, self.width(), 0)
        grad.setColorAt(0.0, QColor(*self._c1))
        grad.setColorAt(1.0, QColor(*self._c2))
        p.setPen(QPen(QColor(255, 255, 255, 45), 1))
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 6, 6)


# ==================== 4. 高質感圓角卡片輔助工廠 ====================
def make_card(title: str = "", subtitle: str = "", alt: bool = False) -> Tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("StudioCardAlt" if alt else "StudioCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 11, 14, 11)
    lay.setSpacing(8)
    if title:
        hdr = QVBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 2)
        hdr.setSpacing(2)
        lbl_t = QLabel(title)
        lbl_t.setObjectName("CardTitle")
        hdr.addWidget(lbl_t)
        if subtitle:
            lbl_s = QLabel(subtitle)
            lbl_s.setObjectName("CardSub")
            lbl_s.setWordWrap(True)
            hdr.addWidget(lbl_s)
        lay.addLayout(hdr)
    return card, lay


# ==================== 5. 沉浸式電影預覽畫布 (支援直接拖曳 & 磁吸輔助線) ====================
class CinemaPreviewCanvas(QWidget):
    dragStarted = pyqtSignal(int, int)
    dragMoved = pyqtSignal(int, int)
    dragReleased = pyqtSignal()
    hovered = pyqtSignal(int, int)
    leftCanvas = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(460, 270)
        self._pixmap: Optional[QPixmap] = None
        self._img_rect = QRect()
        self._is_short_mode = False
        self._show_yt_guide = False
        self._short_platform = "youtube"  # "youtube" | "tiktok" | "reels"
        self._hover_rect_canvas: Optional[Tuple[int, int, int, int]] = None
        self._hover_label: str = ""
        self._hover_color: str = "#22D3EE"
        self._snap_v = False
        self._snap_h = False
        self._is_dragging = False
        self._canvas_wh = (1920, 1080)

    def set_short_platform(self, platform: str):
        p = str(platform or "youtube").strip().lower()
        if "tiktok" in p:
            self._short_platform = "tiktok"
        elif "reel" in p or "ig" in p:
            self._short_platform = "reels"
        else:
            self._short_platform = "youtube"
        self.update()

    def set_frame_pil(self, pil_rgb: Image.Image, canvas_wh: Tuple[int, int], is_short_mode: bool = False):
        if pil_rgb.mode != "RGB":
            pil_rgb = pil_rgb.convert("RGB")
        w, h = pil_rgb.size
        raw = pil_rgb.tobytes("raw", "RGB")
        qimg = QImage(raw, w, h, w * 3, QImage.Format.Format_RGB888)
        self._pixmap = QPixmap.fromImage(qimg)
        self._canvas_wh = canvas_wh
        self._is_short_mode = is_short_mode
        self.update()

    def set_guides(
        self,
        hover_bbox: Optional[Tuple[int, int, int, int]],
        hover_label: str,
        hover_color: str,
        snap_v: bool,
        snap_h: bool,
        is_dragging: bool = False,
    ):
        self._hover_rect_canvas = hover_bbox
        self._hover_label = hover_label
        self._hover_color = hover_color
        self._snap_v = snap_v
        self._snap_h = snap_h
        self._is_dragging = bool(is_dragging)
        self.update()

    def set_yt_shorts_guide(self, enabled: bool):
        self._show_yt_guide = bool(enabled)
        self.update()

    def get_image_rect(self) -> QRect:
        return self._img_rect

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            self.dragStarted.emit(int(pos.x()), int(pos.y()))

    def mouseMoveEvent(self, event):
        pos = event.position()
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.dragMoved.emit(int(pos.x()), int(pos.y()))
        else:
            self.hovered.emit(int(pos.x()), int(pos.y()))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragReleased.emit()

    def leaveEvent(self, event):
        self.leftCanvas.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # 電影監看黑底與圓角細框
        outer = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setPen(QPen(QColor("#1F2638"), 1))
        p.setBrush(QBrush(QColor("#06070B")))
        p.drawRoundedRect(outer, 10, 10)

        if self._pixmap is None or self._pixmap.isNull():
            p.setPen(QColor("#475569"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "即時預覽畫布載入中...")
            return

        pad = 10
        avail_w = max(10, self.width() - pad * 2)
        avail_h = max(10, self.height() - pad * 2)
        cw, ch = self._canvas_wh
        scale = min(avail_w / max(1, cw), avail_h / max(1, ch))
        dw = max(1, int(round(cw * scale)))
        dh = max(1, int(round(ch * scale)))
        dx = (self.width() - dw) // 2
        dy = (self.height() - dh) // 2
        self._img_rect = QRect(dx, dy, dw, dh)

        # 柔和監看畫面圓角裁切
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(self._img_rect), 6, 6)
        p.save()
        p.setClipPath(clip_path)
        p.drawPixmap(self._img_rect, self._pixmap)

        # 拖曳對齊中央格線與九宮格輔助線（移動元件時自動浮現，吸附置中時高亮發光）
        cx = dx + dw // 2
        cy = dy + dh // 2
        if self._is_dragging:
            # 9:16 直式額外顯示極淡三分格線，方便構圖對齊
            if ch > cw:
                third_pen = QPen(QColor(226, 232, 240, 36), 1.0, Qt.PenStyle.DotLine)
                p.setPen(third_pen)
                for frac in (1.0 / 3.0, 2.0 / 3.0):
                    tx = int(round(dx + dw * frac))
                    ty = int(round(dy + dh * frac))
                    p.drawLine(tx, dy, tx, dy + dh)
                    p.drawLine(dx, ty, dx + dw, ty)

            # 中央十字格線（未吸附時柔和白灰虛線，讓使用者一眼看出畫布中心位置）
            if not self._snap_v:
                p.setPen(QPen(QColor(226, 232, 240, 105), 1.0, Qt.PenStyle.DashLine))
                p.drawLine(cx, dy, cx, dy + dh)
            if not self._snap_h:
                p.setPen(QPen(QColor(226, 232, 240, 105), 1.0, Qt.PenStyle.DashLine))
                p.drawLine(dx, cy, dx + dw, cy)

            # 畫布正中心小十字準心
            cross_col = QColor("#22D3EE") if (self._snap_v and self._snap_h) else QColor(226, 232, 240, 150)
            p.setPen(QPen(cross_col, 1.4))
            p.drawLine(cx - 6, cy, cx + 6, cy)
            p.drawLine(cx, cy - 6, cx, cy + 6)

        # 磁吸置中雷射高亮線 + 置中徽章提示
        if self._snap_v:
            p.setPen(QPen(QColor(34, 211, 238, 70), 4.0))
            p.drawLine(cx, dy, cx, dy + dh)
            p.setPen(QPen(QColor("#22D3EE"), 1.6, Qt.PenStyle.DashLine))
            p.drawLine(cx, dy, cx, dy + dh)
            badge_v = QRectF(cx - 28, dy + 8, 56, 17)
            p.setPen(QPen(QColor("#22D3EE"), 1.0))
            p.setBrush(QBrush(QColor(8, 28, 40, 225)))
            p.drawRoundedRect(badge_v, 4, 4)
            p.setFont(QFont("Microsoft JhengHei UI", 7, QFont.Weight.Bold))
            p.setPen(QColor("#67E8F9"))
            p.drawText(badge_v, Qt.AlignmentFlag.AlignCenter, "水平置中")

        if self._snap_h:
            p.setPen(QPen(QColor(244, 114, 182, 70), 4.0))
            p.drawLine(dx, cy, dx + dw, cy)
            p.setPen(QPen(QColor("#F472B6"), 1.6, Qt.PenStyle.DashLine))
            p.drawLine(dx, cy, dx + dw, cy)
            badge_h = QRectF(dx + 8, cy - 22, 56, 17)
            p.setPen(QPen(QColor("#F472B6"), 1.0))
            p.setBrush(QBrush(QColor(42, 12, 32, 225)))
            p.drawRoundedRect(badge_h, 4, 4)
            p.setFont(QFont("Microsoft JhengHei UI", 7, QFont.Weight.Bold))
            p.setPen(QColor("#F9A8D4"))
            p.drawText(badge_h, Qt.AlignmentFlag.AlignCenter, "垂直置中")

        # 多平台 9:16 手機版原生按鈕參考框（YouTube Shorts / TikTok / IG Reels，僅於預覽顯示、絕不輸出）
        if ch > cw and self._show_yt_guide:
            plat = getattr(self, "_short_platform", "youtube")
            yt_pen = QPen(QColor(255, 255, 255, 90), 1.0, Qt.PenStyle.DashLine)
            yt_fill = QBrush(QColor(15, 23, 42, 72))
            p.setPen(yt_pen)
            p.setBrush(yt_fill)
            guide_font = QFont("Microsoft JhengHei UI", max(7, int(round(20 * scale))), QFont.Weight.Bold)
            p.setFont(guide_font)
            btn_d = 96 * scale
            btn_cx = dx + (cw - 88) * scale
            if plat == "tiktok":
                plat_btns = [("👤", 0.44, False), ("❤️", 0.53, True), ("💬", 0.61, False), ("🔖", 0.69, False), ("↗", 0.77, False)]
                plat_tag = "TikTok 安全區"
            elif plat == "reels":
                plat_btns = [("❤️", 0.56, True), ("💬", 0.64, False), ("✈", 0.72, False), ("⋯", 0.79, False)]
                plat_tag = "IG Reels 安全區"
            else:
                plat_btns = [("👍讚", 0.52, True), ("👎", 0.60, False), ("💬", 0.68, False), ("↗", 0.76, False)]
                plat_tag = "YT Shorts 安全區"
            # 頂部平台安全區小徽章
            p.setPen(QColor(148, 163, 184, 185))
            p.drawText(QRectF(dx + 10, dy + 8, dw - 20, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, plat_tag)
            for lbl_txt, y_frac, is_like in plat_btns:
                by = dy + (ch * y_frac) * scale
                r_btn = QRectF(btn_cx - btn_d / 2, by - btn_d / 2, btn_d, btn_d)
                p.setPen(QPen(QColor(251, 113, 133, 170) if is_like else QColor(255, 255, 255, 78), 1.2, Qt.PenStyle.DashLine))
                p.setBrush(QBrush(QColor(244, 63, 94, 38) if is_like else QColor(15, 23, 42, 65)))
                p.drawEllipse(r_btn)
                p.setPen(QColor(255, 205, 214, 210) if is_like else QColor(226, 232, 240, 140))
                p.drawText(r_btn, Qt.AlignmentFlag.AlignCenter, lbl_txt)

            # 左下角頻道名稱 + 原生 [訂閱] 按鈕位置參考
            av_r = 36 * scale
            av_x = dx + 46 * scale
            sub_row_y = dy + (ch * 0.825) * scale
            p.setPen(QPen(QColor(255, 255, 255, 78), 1.0, Qt.PenStyle.DashLine))
            p.setBrush(QBrush(QColor(15, 23, 42, 65)))
            p.drawEllipse(QRectF(av_x, sub_row_y - av_r, av_r * 2, av_r * 2))

            p.setPen(QColor(226, 232, 240, 135))
            p.drawText(QRectF(av_x + av_r * 2 + 12 * scale, sub_row_y - 24 * scale, 165 * scale, 48 * scale), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "@頻道")

            yt_sub_rect = QRectF(dx + 292 * scale, sub_row_y - 32 * scale, 178 * scale, 64 * scale)
            p.setPen(QPen(QColor(255, 110, 128, 180), 1.2, Qt.PenStyle.DashLine))
            p.setBrush(QBrush(QColor(238, 20, 48, 52)))
            p.drawRoundedRect(yt_sub_rect, 32 * scale, 32 * scale)
            p.setPen(QColor(255, 224, 230, 220))
            p.drawText(yt_sub_rect, Qt.AlignmentFlag.AlignCenter, "YT 訂閱鈕")

            # 頂部提示小字
            p.setFont(QFont("Microsoft JhengHei UI", 7))
            p.setPen(QColor(148, 163, 184, 150))
            p.drawText(QRectF(dx + 8, dy + dh - 20, dw - 16, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "虛線框為 YT 手機介面參考（不輸出至影片）")

        # 懸停 / 拖曳元件選框
        if self._hover_rect_canvas:
            x1, y1, x2, y2 = self._hover_rect_canvas
            rx1 = dx + x1 * scale
            ry1 = dy + y1 * scale
            rx2 = dx + x2 * scale
            ry2 = dy + y2 * scale
            col = QColor(self._hover_color)
            pen = QPen(col, 1.5, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 22)))
            p.drawRoundedRect(QRectF(rx1, ry1, rx2 - rx1, ry2 - ry1), 5, 5)

            if self._hover_label:
                tag_f = QFont("Microsoft JhengHei UI", 8, QFont.Weight.Bold)
                p.setFont(tag_f)
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(self._hover_label) + 12
                th = 18
                tx = max(dx + 4, min(dx + dw - tw - 4, rx1))
                ty = max(dy + 4, ry1 - th - 4)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(11, 14, 22, 215)))
                p.drawRoundedRect(QRectF(tx, ty, tw, th), 4, 4)
                p.setPen(col)
                p.drawText(QRectF(tx, ty, tw, th), Qt.AlignmentFlag.AlignCenter, self._hover_label)

        p.restore()

        # 畫面外細緻描邊
        p.setPen(QPen(QColor("#28324B"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(self._img_rect), 6, 6)

        # 9:16 短片預覽模式浮動徽章
        if self._is_short_mode:
            pill = QRectF(18, 16, 142, 22)
            p.setPen(QPen(QColor("#10B981"), 1))
            p.setBrush(QBrush(QColor(6, 46, 38, 220)))
            p.drawRoundedRect(pill, 11, 11)
            p.setPen(QColor("#34D399"))
            p.setFont(QFont("Microsoft JhengHei UI", 8, QFont.Weight.Bold))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "📱 9:16 短片預覽模式")


# ==================== 6. CapCut 風格底部全寬多軌剪輯時間軸 ====================
class StudioTimelineWidget(QWidget):
    """
    全寬多軌剪輯時間軸：
    - 頂部時間尺規（動態分:秒刻度）
    - Track 1：漸層音訊波形軌
    - Track 2：逐句圓角歌詞色塊軌（高亮播放中青色、未匹配紅字色塊、點擊色塊即跳轉試聽！）
    - 9:16 切片綠框區間（支援左右手把直接拖曳調整 START / END！）
    - 貫穿全軌的雷射播頭（拖曳即時無卡頓刷幀預覽）
    """
    scrubStarted = pyqtSignal(float)
    scrubMoved = pyqtSignal(float)
    scrubReleased = pyqtSignal(float)
    lyricClipClicked = pyqtSignal(float, int)
    lyricClipRangeChanged = pyqtSignal(int, float, float, str)  # line_no, new_s, new_e, mode("left"|"right"|"body")
    contextInsertRequested = pyqtSignal(float)
    contextStampCursorRequested = pyqtSignal(float)
    contextDetectMissingRequested = pyqtSignal(float)
    contextEditClipRequested = pyqtSignal(int)
    contextRealignClipRequested = pyqtSignal(int)
    contextDeleteClipRequested = pyqtSignal(int)
    shortRangeChanged = pyqtSignal(float, float)
    extraShortRangeChanged = pyqtSignal(int, float, float)  # extra_idx (0=S2), new_s, new_e
    shortSlotClicked = pyqtSignal(int)  # 0=S1, 1=S2, ...
    volumeCurveChanged = pyqtSignal(str, list)   # track_key, [[t, db], ...]
    volumeCurveFinished = pyqtSignal(str, list)  # emitted on mouse release / delete

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(124)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._duration: float = 0.0
        self._cur_time: float = 0.0
        self._envelope: Optional[np.ndarray] = None
        # subtitles: list of (start, end, text, line_num)
        self._subtitles: List[Tuple[float, float, str, int]] = []
        self._unmatched_lines: Set[int] = set()
        self._supplemented_lines: Set[int] = set()
        self._theme_c1: Tuple[int, int, int] = (34, 211, 238)
        self._theme_c2: Tuple[int, int, int] = (124, 107, 245)

        self._show_short_band: bool = False
        self._short_start: float = 30.0
        self._short_end: float = 60.0
        self._beats: List[float] = []
        self._storyboard_cuts: List[Tuple[float, int]] = []
        self._extra_short_ranges: List[Tuple[float, float, str]] = []
        self._active_short_slot: int = 0
        self._drag_extra_short_idx: int = -1

        # 時間軸縮放與水平捲動（滾輪縮放 1x~8x，方便精準拉長／縮短每一句歌詞！）
        self._zoom: float = 1.0
        self._view_start: float = 0.0

        self._label_w = 82
        self._pad_r = 16
        self._ruler_h = 24
        self._wave_h = 54
        self._lyric_h = 46

        self._drag_mode: Optional[str] = None  # "scrub", "short_left", "short_right", "clip_body", "clip_left", "clip_right", "pan_bar"
        self._hover_clip_idx: int = -1
        self._hover_clip_zone: str = ""  # "left", "right", "body"
        self._selected_clip_ln: int = -1
        self._drag_clip_idx: int = -1
        self._drag_clip_ln: int = -1
        self._drag_clip_orig_s: float = 0.0
        self._drag_clip_orig_e: float = 0.0
        self._drag_clip_press_x: float = 0.0
        self._drag_clip_preview_s: float = 0.0
        self._drag_clip_preview_e: float = 0.0
        self._drag_clip_moved: bool = False
        self._pan_press_x: float = 0.0
        self._pan_orig_start: float = 0.0

        # DAW 音量關鍵影格折線狀態
        self._vol_edit_mode: bool = False
        self._vol_track_key: str = "master"  # "master" | "vocals" | "instrumental"
        self._vol_points: List[List[float]] = []
        self._vol_hover_idx: int = -1
        self._vol_drag_idx: int = -1

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._wave_h = max(30, self.height() - 94)

    def set_volume_curve_state(self, edit_mode: bool, track_key: str, points: Sequence[Sequence[float]]):
        self._vol_edit_mode = bool(edit_mode)
        self._vol_track_key = track_key if track_key in ("master", "vocals", "instrumental") else "master"
        cleaned: List[List[float]] = []
        for pt in points or ():
            if len(pt) >= 2:
                cleaned.append([round(max(0.0, float(pt[0])), 3), round(max(-24.0, min(12.0, float(pt[1]))), 2)])
        cleaned.sort(key=lambda item: item[0])
        self._vol_points = cleaned
        self._vol_hover_idx = -1
        self._vol_drag_idx = -1
        self.update()

    def _vol_track_color(self) -> QColor:
        if self._vol_track_key == "vocals":
            return QColor("#38BDF8")
        if self._vol_track_key == "instrumental":
            return QColor("#A78BFA")
        return QColor("#F59E0B")

    def _db_to_y(self, db: float) -> float:
        w_top = self._ruler_h + 4
        y_top = float(w_top + 5)
        y_bot = float(w_top + self._wave_h - 5)
        clamped = max(-24.0, min(12.0, float(db)))
        ratio = (12.0 - clamped) / 36.0
        return y_top + ratio * (y_bot - y_top)

    def _y_to_db(self, y: float) -> float:
        w_top = self._ruler_h + 4
        y_top = float(w_top + 5)
        y_bot = float(w_top + self._wave_h - 5)
        ratio = (float(y) - y_top) / max(1.0, (y_bot - y_top))
        ratio = max(0.0, min(1.0, ratio))
        db = 12.0 - ratio * 36.0
        if abs(db) <= 0.65:
            return 0.0
        return round(db, 1)

    def _in_wave_track(self, x: float, y: float) -> bool:
        w_top = self._ruler_h + 4
        return (self._track_x0() <= x <= self._track_x0() + self._track_w()) and (w_top <= y <= w_top + self._wave_h)

    def _hit_vol_point(self, x: float, y: float, radius: float = 9.0) -> int:
        if not self._vol_points or self._duration <= 0:
            return -1
        best_i = -1
        best_d2 = radius * radius
        for i, (pt_t, pt_db) in enumerate(self._vol_points):
            px = self._sec_to_x(pt_t)
            py = self._db_to_y(pt_db)
            d2 = (x - px) ** 2 + (y - py) ** 2
            if d2 <= best_d2:
                best_d2 = d2
                best_i = i
        return best_i

    def set_data(
        self,
        duration: float,
        cur_time: float,
        envelope: Optional[np.ndarray],
        subtitles: List[Tuple[float, float, str, int]],
        unmatched_lines: Set[int],
        c1: Tuple[int, int, int],
        c2: Tuple[int, int, int],
        show_short_band: bool,
        short_start: float,
        short_end: float,
        supplemented_lines: Optional[Set[int]] = None,
        beats: Optional[List[float]] = None,
        storyboard_cuts: Optional[List[Tuple[float, int]]] = None,
        extra_short_ranges: Optional[Sequence] = None,
        active_short_slot: int = 0,
    ):
        self._duration = max(0.0, float(duration))
        self._cur_time = max(0.0, float(cur_time))
        self._envelope = envelope
        self._subtitles = subtitles
        self._unmatched_lines = set(unmatched_lines or ())
        self._supplemented_lines = set(supplemented_lines or ())
        self._theme_c1 = c1
        self._theme_c2 = c2
        self._show_short_band = show_short_band
        self._short_start = short_start
        self._short_end = short_end
        self._beats = list(beats or ())
        self._storyboard_cuts = list(storyboard_cuts or ())
        norm_extra: List[Tuple[float, float, str]] = []
        for idx_ex, item in enumerate(extra_short_ranges or (), start=2):
            if isinstance(item, dict):
                es = float(item.get("start", 0.0))
                ee = float(item.get("end", es + 30.0))
                elbl = str(item.get("label") or f"S{idx_ex}")
            else:
                es = float(item[0])
                ee = float(item[1])
                elbl = str(item[2]) if len(item) >= 3 else f"S{idx_ex}"
            norm_extra.append((es, ee, elbl))
        self._extra_short_ranges = norm_extra
        self._active_short_slot = max(0, int(active_short_slot))
        self.update()

    @staticmethod
    def _short_slot_color(slot_idx: int) -> QColor:
        palette = ("#10B981", "#38BDF8", "#A78BFA", "#F59E0B", "#F472B6")
        return QColor(palette[slot_idx % len(palette)])

    def _short_handle_y(self, slot_idx: int) -> float:
        w_top = self._ruler_h + 4
        return float(w_top + 2 + (slot_idx % 3) * 18)

    def _short_badge_rect(self, slot_idx: int, xs: float) -> QRectF:
        hy = self._short_handle_y(slot_idx)
        return QRectF(xs + 6, hy, 56, 15)

    def _hit_short_handle(self, x: float, y: float) -> Optional[Tuple[str, int]]:
        """偵測滑鼠是否命中任一條 9:16 切片（S1 或 S2+）的左右拉桿。優先比對握把膠囊，再比對整條垂直邊線。"""
        if self._duration <= 0:
            return None
        bands: List[Tuple[int, float, float]] = []
        if self._show_short_band:
            bands.append((0, self._short_start, self._short_end))
        for idx_ex, (es, ee, _) in enumerate(self._extra_short_ranges):
            bands.append((idx_ex + 1, es, ee))
        if not bands:
            return None

        # 1. 優先偵測交錯排列的握把膠囊（避免重疊邊界互相遮擋）
        for slot_idx, s_t, e_t in bands:
            hy = self._short_handle_y(slot_idx)
            if hy - 3 <= y <= hy + 19:
                xs = self._sec_to_x(s_t)
                xe = self._sec_to_x(e_t)
                if abs(x - xs) <= 9:
                    return ("short_left", -1) if slot_idx == 0 else ("extra_short_left", slot_idx - 1)
                if abs(x - xe) <= 9:
                    return ("short_right", -1) if slot_idx == 0 else ("extra_short_right", slot_idx - 1)

        # 2. 次之偵測整條垂直邊線（優先順序：目前選中切片 -> 其他切片）
        ordered = sorted(bands, key=lambda b: (0 if b[0] == self._active_short_slot else 1, b[0]))
        for slot_idx, s_t, e_t in ordered:
            xs = self._sec_to_x(s_t)
            xe = self._sec_to_x(e_t)
            if abs(x - xs) <= 8:
                return ("short_left", -1) if slot_idx == 0 else ("extra_short_left", slot_idx - 1)
            if abs(x - xe) <= 8:
                return ("short_right", -1) if slot_idx == 0 else ("extra_short_right", slot_idx - 1)
        return None

    def _hit_short_badge(self, x: float, y: float) -> int:
        """偵測是否點擊 S1 / S2... 標籤膠囊，回傳 slot_idx（-1 表示未命中）。"""
        if self._duration <= 0 or not self._extra_short_ranges:
            return -1
        if self._show_short_band:
            r0 = self._short_badge_rect(0, self._sec_to_x(self._short_start))
            if r0.contains(x, y):
                return 0
        for idx_ex, (es, _ee, _) in enumerate(self._extra_short_ranges):
            ri = self._short_badge_rect(idx_ex + 1, self._sec_to_x(es))
            if ri.contains(x, y):
                return idx_ex + 1
        return -1

    def set_current_time(self, cur_time: float):
        self._cur_time = max(0.0, float(cur_time))
        # 放大檢視時若播頭快超出畫面，自動平滑捲動跟隨
        if (self._duration > 0 and self._zoom > 1.01 and self._drag_mode is None
                and not getattr(self, "_video_drag_active", False)):
            vis = self._view_span()
            if self._cur_time < self._view_start or self._cur_time > self._view_start + vis * 0.94:
                self._view_start = max(0.0, min(self._duration - vis, self._cur_time - vis * 0.15))
        self.update()

    def _track_x0(self) -> float:
        return float(self._label_w)

    def _track_w(self) -> float:
        return max(40.0, float(self.width() - self._label_w - self._pad_r))

    def _view_span(self) -> float:
        if self._duration <= 0.0:
            return 1.0
        return max(4.0, self._duration / max(1.0, self._zoom))

    def _clamp_view_start(self):
        vis = self._view_span()
        self._view_start = max(0.0, min(max(0.0, self._duration - vis), self._view_start))

    def set_zoom(self, new_zoom: float, anchor_sec: Optional[float] = None):
        if self._duration <= 0.0:
            return
        old_span = self._view_span()
        anchor = self._cur_time if anchor_sec is None else max(0.0, min(self._duration, anchor_sec))
        anchor_ratio = (anchor - self._view_start) / max(0.01, old_span)
        anchor_ratio = max(0.0, min(1.0, anchor_ratio))
        self._zoom = max(1.0, min(10.0, float(new_zoom)))
        new_span = self._view_span()
        self._view_start = anchor - anchor_ratio * new_span
        self._clamp_view_start()
        self.update()

    def _sec_to_x(self, sec: float) -> float:
        if self._duration <= 0.0:
            return self._track_x0()
        vis = self._view_span()
        ratio = (sec - self._view_start) / max(0.01, vis)
        return self._track_x0() + ratio * self._track_w()

    def _x_to_sec(self, x: float) -> float:
        if self._duration <= 0.0:
            return 0.0
        vis = self._view_span()
        ratio = (x - self._track_x0()) / self._track_w()
        return max(0.0, min(self._duration, self._view_start + ratio * vis))

    def _zoom_btn_rects(self) -> Tuple[QRectF, QRectF]:
        y_btn = self.height() - 22
        return QRectF(8, y_btn, 22, 16), QRectF(52, y_btn, 22, 16)

    def _scrollbar_rect(self) -> QRectF:
        return QRectF(self._track_x0(), self.height() - 10, self._track_w(), 6)

    def _hit_lyric_clip(self, x: float, y: float) -> Optional[Tuple[int, float, float, int, str]]:
        ly_top = self._ruler_h + self._wave_h + 4
        ly_bot = ly_top + self._lyric_h - 2
        if not (ly_top <= y <= ly_bot) or self._duration <= 0:
            return None

        # 1. 優先偵測「已選取色塊」的左右外側拉耳（即使紅字色塊非常窄，也能輕鬆拉長／縮短！）
        if self._selected_clip_ln > 0:
            for idx, (s, e, _, ln_no) in enumerate(self._subtitles):
                if ln_no != self._selected_clip_ln:
                    continue
                x1 = self._sec_to_x(s)
                x2 = max(x1 + 10.0, self._sec_to_x(e) - 1.5)
                if x1 - 8.0 <= x <= x1 + 6.0:
                    return (idx, s, e, ln_no, "left")
                if x2 - 6.0 <= x <= x2 + 8.0:
                    return (idx, s, e, ln_no, "right")
                if x1 < x < x2:
                    return (idx, s, e, ln_no, "body")
                break

        # 2. 一般命中測試（無論寬窄色塊都保留可抓取的左右邊緣修剪區）
        for idx, (s, e, _, ln_no) in enumerate(self._subtitles):
            x1 = self._sec_to_x(s)
            x2 = max(x1 + 10.0, self._sec_to_x(e) - 1.5)
            if x2 < self._track_x0() or x1 > self._track_x0() + self._track_w():
                continue
            if x1 - 3.5 <= x <= x2 + 3.5:
                cw = x2 - x1
                edge = min(8.0, max(3.5, cw * 0.30))
                if x <= x1 + edge:
                    zone = "left"
                elif x >= x2 - edge:
                    zone = "right"
                else:
                    zone = "body"
                return (idx, s, e, ln_no, zone)
        return None

    def _compute_non_overlapping_body_range(self, idx: int, desired_s: float, orig_dur: float) -> Tuple[float, float]:
        """移動色塊時自動防重疊：在相鄰區間內磁吸不壓線；跨段拖曳時自動對齊落入目標空檔。"""
        dur = max(0.30, float(orig_dur))
        others = [(s, e) for j, (s, e, _, _) in enumerate(self._subtitles) if j != idx]
        others.sort(key=lambda it: it[0])

        # 建立所有不重疊空檔 [gap_s, gap_e]
        gaps: List[Tuple[float, float]] = []
        cursor = 0.0
        for os_t, oe_t in others:
            if os_t > cursor + 0.02:
                gaps.append((cursor, os_t))
            cursor = max(cursor, oe_t)
        if self._duration > cursor + 0.02:
            gaps.append((cursor, self._duration))
        if not gaps:
            return max(0.0, desired_s), min(self._duration, max(0.0, desired_s) + dur)

        # 先判斷是否仍靠近原本所在的空檔（避免輕推一下突然跳過鄰句）
        desired_center = max(0.0, min(self._duration, desired_s + dur * 0.5))
        valid_gaps = [g for g in gaps if (g[1] - g[0]) >= 0.30]
        if not valid_gaps:
            valid_gaps = gaps

        # 找包含目標中心點、或距離目標中心最近的可用空檔
        best_gap = valid_gaps[0]
        best_dist = 1e9
        for g in valid_gaps:
            if g[0] <= desired_center <= g[1]:
                best_gap = g
                best_dist = 0.0
                break
            d = min(abs(desired_center - g[0]), abs(desired_center - g[1]))
            if d < best_dist:
                best_dist = d
                best_gap = g

        gs, ge = best_gap
        fit_dur = min(dur, max(0.25, ge - gs))
        ns = max(gs, min(ge - fit_dur, desired_s))
        ne = min(ge, ns + fit_dur)
        return round(ns, 2), round(max(ns + 0.25, ne), 2)

    def wheelEvent(self, event):
        if self._duration <= 0:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            # Shift+滾輪：水平平移時間軸
            step = self._view_span() * 0.18 * (-1 if delta > 0 else 1)
            self._view_start += step
            self._clamp_view_start()
            self.update()
        else:
            # 滾輪：以滑鼠位置為中心平滑縮放時間軸（1x~10x）
            x = event.position().x()
            anchor = self._x_to_sec(x) if x >= self._track_x0() else self._cur_time
            factor = 1.25 if delta > 0 else (1.0 / 1.25)
            self.set_zoom(self._zoom * factor, anchor_sec=anchor)
        event.accept()

    def contextMenuEvent(self, event):
        if self._duration <= 0:
            return
        x = event.pos().x()
        y = event.pos().y()
        if x < self._track_x0() - 4:
            return
        # 右鍵點擊音量關鍵影格節點 → 直接刪除節點
        if self._vol_edit_mode or self._vol_points:
            v_hit = self._hit_vol_point(x, y)
            if v_hit >= 0:
                self._vol_points.pop(v_hit)
                self._vol_hover_idx = -1
                self.update()
                pts_copy = [list(p) for p in self._vol_points]
                self.volumeCurveChanged.emit(self._vol_track_key, pts_copy)
                self.volumeCurveFinished.emit(self._vol_track_key, pts_copy)
                event.accept()
                return
        t_click = round(self._x_to_sec(x), 2)
        mm = int(t_click // 60)
        ss = t_click % 60
        ts_label = f"{mm:02d}:{ss:04.1f}"

        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #141926;
                color: #F1F5F9;
                border: 1px solid #2E3852;
                border-radius: 8px;
                padding: 5px;
            }
            QMenu::item {
                padding: 6px 14px;
                border-radius: 5px;
            }
            QMenu::item:selected {
                background-color: #6366F1;
                color: #FFFFFF;
            }
            QMenu::separator {
                height: 1px;
                background: #242E45;
                margin: 4px 8px;
            }
            """
        )
        act_ins = menu.addAction(f"➕ 在 {ts_label} 插入／指定歌詞...")
        act_stamp = menu.addAction(f"📍 將左側游標行移到 {ts_label}")
        act_detect = menu.addAction(f"🎙️ AI 辨識 {ts_label} 附近人聲補漏詞")

        hit = self._hit_lyric_clip(x, y)
        act_zoom = None
        act_realign = None
        act_edit = None
        act_del = None
        if hit is not None:
            _, s_c, e_c, ln_no, _ = hit
            self._selected_clip_ln = ln_no
            self.update()
            menu.addSeparator()
            act_realign = menu.addAction(f"🎯 AI 局部重對齊第 {ln_no} 行")
            act_zoom = menu.addAction(f"🔍 放大檢視第 {ln_no} 行（方便微調長度）")
            act_edit = menu.addAction(f"✏️ 編輯第 {ln_no} 行歌詞文字...")
            act_del = menu.addAction(f"🗑 刪除第 {ln_no} 行歌詞")

        chosen = menu.exec(event.globalPos())
        if chosen is None:
            return
        if chosen == act_ins:
            self.contextInsertRequested.emit(t_click)
        elif chosen == act_stamp:
            self.contextStampCursorRequested.emit(t_click)
        elif chosen == act_detect:
            self.contextDetectMissingRequested.emit(t_click)
        elif act_realign is not None and chosen == act_realign:
            self.contextRealignClipRequested.emit(hit[3])
        elif act_zoom is not None and chosen == act_zoom:
            self.set_zoom(max(4.0, self._zoom), anchor_sec=(hit[1] + hit[2]) * 0.5)
        elif act_edit is not None and chosen == act_edit:
            self.contextEditClipRequested.emit(hit[3])
        elif act_del is not None and chosen == act_del:
            self.contextDeleteClipRequested.emit(hit[3])

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._duration <= 0:
            return
        x = event.position().x()
        y = event.position().y()
        if self._vol_edit_mode or self._vol_points:
            v_hit = self._hit_vol_point(x, y)
            if v_hit >= 0:
                self._vol_points.pop(v_hit)
                self._vol_hover_idx = -1
                self.update()
                pts_copy = [list(p) for p in self._vol_points]
                self.volumeCurveChanged.emit(self._vol_track_key, pts_copy)
                self.volumeCurveFinished.emit(self._vol_track_key, pts_copy)
                event.accept()
                return
        hit = self._hit_lyric_clip(x, y)
        if hit is not None:
            _, s_c, e_c, ln_no, _ = hit
            self._selected_clip_ln = ln_no
            target_zoom = 1.0 if self._zoom >= 3.8 else 4.0
            self.set_zoom(target_zoom, anchor_sec=(s_c + e_c) * 0.5)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._duration <= 0:
            return
        x = event.position().x()
        y = event.position().y()

        # 0. 左下角縮放按鈕 (- / +)
        r_minus, r_plus = self._zoom_btn_rects()
        if r_minus.contains(x, y):
            self.set_zoom(self._zoom / 1.4)
            return
        if r_plus.contains(x, y):
            self.set_zoom(self._zoom * 1.4)
            return

        # 0.5 底部水平捲動條（放大時可用滑鼠拖曳平移）
        sb = self._scrollbar_rect()
        if self._zoom > 1.01 and sb.adjusted(0, -4, 0, 4).contains(x, y):
            self._drag_mode = "pan_bar"
            self._pan_press_x = x
            self._pan_orig_start = self._view_start
            return

        if x < self._track_x0() - 6:
            return

        # 1. 優先偵測 9:16 切片（S1 及所有額外切片 S2+）左右拉桿與切換標籤
        short_hit = self._hit_short_handle(x, y)
        if short_hit is not None:
            mode_s, ex_idx = short_hit
            self._drag_mode = mode_s
            self._drag_extra_short_idx = ex_idx
            return
        badge_slot = self._hit_short_badge(x, y)
        if badge_slot >= 0:
            self._active_short_slot = badge_slot
            self.update()
            self.shortSlotClicked.emit(badge_slot)
            return

        # 1.5 DAW 音量曲線節點（點擊既有節點拖曳；開啟編輯模式時在波形區點一下新增節點並即時拖曳）
        if self._in_wave_track(x, y):
            v_hit = self._hit_vol_point(x, y)
            if v_hit >= 0:
                self._drag_mode = "vol_point"
                self._vol_drag_idx = v_hit
                self._vol_hover_idx = v_hit
                self.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))
                self.update()
                return
            if self._vol_edit_mode:
                new_t = round(max(0.0, min(self._duration, self._x_to_sec(x))), 2)
                new_db = self._y_to_db(y)
                new_pt = [new_t, new_db]
                self._vol_points.append(new_pt)
                self._vol_points.sort(key=lambda item: item[0])
                self._vol_drag_idx = self._vol_points.index(new_pt)
                self._vol_hover_idx = self._vol_drag_idx
                self._drag_mode = "vol_point"
                self.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))
                self.update()
                self.volumeCurveChanged.emit(self._vol_track_key, [list(p) for p in self._vol_points])
                return

        # 2. 歌詞色塊：左緣縮放 / 右緣縮放 / 本體點聽或防重疊移動！
        hit = self._hit_lyric_clip(x, y)
        if hit is not None:
            idx, s_sec, e_sec, ln_no, zone = hit
            self._selected_clip_ln = ln_no
            self._drag_mode = f"clip_{zone}"
            self._drag_clip_idx = idx
            self._drag_clip_ln = ln_no
            self._drag_clip_orig_s = s_sec
            self._drag_clip_orig_e = e_sec
            self._drag_clip_press_x = x
            self._drag_clip_preview_s = s_sec
            self._drag_clip_preview_e = e_sec
            self._drag_clip_moved = False
            self._drag_clip_ripple = (zone == "body") and bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.update()
            return

        # 點擊空白處取消色塊選取並開始時間軸刷幀
        self._selected_clip_ln = -1

        # 3. 一般時間軸拖曳刷幀
        self._drag_mode = "scrub"
        t = self._x_to_sec(x)
        self._cur_time = t
        self.update()
        self.scrubStarted.emit(t)

    def mouseMoveEvent(self, event):
        x = event.position().x()
        y = event.position().y()

        if self._drag_mode == "pan_bar":
            dx = x - self._pan_press_x
            dt = (dx / self._track_w()) * self._duration
            self._view_start = self._pan_orig_start + dt
            self._clamp_view_start()
            self.update()
            return

        if self._drag_mode in ("clip_left", "clip_right", "clip_body"):
            dx = x - self._drag_clip_press_x
            if abs(dx) >= 3.0 or self._drag_clip_moved:
                self._drag_clip_moved = True
                idx = self._drag_clip_idx
                # Rolling Edit 智慧邊界：相鄰色塊貼齊時，允許往相鄰側推開最多保留鄰句 0.35s，不再被相鄰色塊鎖死！
                prev_limit = (self._subtitles[idx - 1][0] + 0.35) if idx > 0 else 0.0
                next_limit = (self._subtitles[idx + 1][1] - 0.35) if (idx + 1 < len(self._subtitles)) else self._duration
                t_mouse = self._x_to_sec(x)

                if self._drag_mode == "clip_left":
                    ns = max(min(prev_limit, self._drag_clip_orig_s), min(self._drag_clip_orig_e - 0.25, t_mouse))
                    ns = max(0.0, ns)
                    self._drag_clip_preview_s = round(ns, 2)
                    self._drag_clip_preview_e = round(self._drag_clip_orig_e, 2)
                    self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
                elif self._drag_mode == "clip_right":
                    ne = min(max(next_limit, self._drag_clip_orig_e), max(self._drag_clip_orig_s + 0.25, t_mouse))
                    ne = min(self._duration, ne)
                    self._drag_clip_preview_s = round(self._drag_clip_orig_s, 2)
                    self._drag_clip_preview_e = round(ne, 2)
                    self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
                else:
                    dt = (dx / self._track_w()) * self._view_span()
                    desired_s = self._drag_clip_orig_s + dt
                    orig_dur = max(0.30, self._drag_clip_orig_e - self._drag_clip_orig_s)
                    if getattr(self, "_drag_clip_ripple", False):
                        min_s = (self._subtitles[idx - 1][1]) if idx > 0 else 0.0
                        max_s = max(min_s, self._duration - orig_dur)
                        ns = round(max(min_s, min(max_s, desired_s)), 2)
                        ne = round(min(self._duration, ns + orig_dur), 2)
                    else:
                        ns, ne = self._compute_non_overlapping_body_range(idx, desired_s, orig_dur)
                    self._drag_clip_preview_s = ns
                    self._drag_clip_preview_e = ne
                    self.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
                self.update()
            return

        if self._drag_mode == "vol_point" and 0 <= self._vol_drag_idx < len(self._vol_points):
            new_t = round(max(0.0, min(self._duration, self._x_to_sec(x))), 2)
            new_db = self._y_to_db(y)
            pt = self._vol_points[self._vol_drag_idx]
            pt[0] = new_t
            pt[1] = new_db
            self._vol_points.sort(key=lambda item: item[0])
            self._vol_drag_idx = self._vol_points.index(pt)
            self._vol_hover_idx = self._vol_drag_idx
            self.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))
            self.update()
            self.volumeCurveChanged.emit(self._vol_track_key, [list(p) for p in self._vol_points])
            return

        if self._drag_mode == "scrub":
            t = self._x_to_sec(x)
            self._cur_time = t
            self.update()
            self.scrubMoved.emit(t)
            return
        if self._drag_mode == "short_left":
            t = min(self._short_end - 2.0, max(0.0, self._x_to_sec(x)))
            self._short_start = round(t, 1)
            self.update()
            self.shortRangeChanged.emit(self._short_start, self._short_end)
            return
        if self._drag_mode == "short_right":
            t = max(self._short_start + 2.0, min(self._duration, self._x_to_sec(x)))
            self._short_end = round(t, 1)
            self.update()
            self.shortRangeChanged.emit(self._short_start, self._short_end)
            return
        if self._drag_mode in ("extra_short_left", "extra_short_right"):
            ex_idx = self._drag_extra_short_idx
            if 0 <= ex_idx < len(self._extra_short_ranges):
                es, ee, elbl = self._extra_short_ranges[ex_idx]
                if self._drag_mode == "extra_short_left":
                    ns = round(min(ee - 2.0, max(0.0, self._x_to_sec(x))), 1)
                    self._extra_short_ranges[ex_idx] = (ns, ee, elbl)
                    self.update()
                    self.extraShortRangeChanged.emit(ex_idx, ns, ee)
                else:
                    ne = round(max(es + 2.0, min(self._duration, self._x_to_sec(x))), 1)
                    self._extra_short_ranges[ex_idx] = (es, ne, elbl)
                    self.update()
                    self.extraShortRangeChanged.emit(ex_idx, es, ne)
            return

        # 懸停游標回饋
        r_minus, r_plus = self._zoom_btn_rects()
        if r_minus.contains(x, y) or r_plus.contains(x, y):
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            return

        if self._hit_short_handle(x, y) is not None:
            self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
            return
        if self._hit_short_badge(x, y) >= 0:
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            return

        # 音量曲線節點懸停回饋
        new_vol_hover = self._hit_vol_point(x, y) if (self._vol_edit_mode or self._vol_points) else -1
        if new_vol_hover != self._vol_hover_idx:
            self._vol_hover_idx = new_vol_hover
            self.update()
        if new_vol_hover >= 0:
            self.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))
            return
        if self._vol_edit_mode and self._in_wave_track(x, y):
            self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
            return

        hit = self._hit_lyric_clip(x, y)
        new_hover = hit[0] if hit else -1
        new_zone = hit[4] if hit else ""
        if new_hover != self._hover_clip_idx or new_zone != self._hover_clip_zone:
            self._hover_clip_idx = new_hover
            self._hover_clip_zone = new_zone
            self.update()
        if hit is not None:
            if new_zone in ("left", "right"):
                self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
            else:
                self.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))
        elif x >= self._track_x0():
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        else:
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drag_mode in ("clip_left", "clip_right", "clip_body"):
            is_ripple = bool(getattr(self, "_drag_clip_ripple", False)) and self._drag_mode == "clip_body"
            mode = "body_ripple" if is_ripple else self._drag_mode.replace("clip_", "")
            ln_no = self._drag_clip_ln
            orig_s = self._drag_clip_orig_s
            new_s = round(self._drag_clip_preview_s, 2)
            new_e = round(self._drag_clip_preview_e, 2)
            moved = self._drag_clip_moved
            self._drag_mode = None
            self._drag_clip_idx = -1
            self._drag_clip_moved = False
            self._drag_clip_ripple = False
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            self.update()
            if moved:
                self.lyricClipRangeChanged.emit(ln_no, new_s, new_e, mode)
            else:
                self.lyricClipClicked.emit(orig_s, ln_no)
            return
        if self._drag_mode == "vol_point":
            self._drag_mode = None
            self._vol_drag_idx = -1
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            self.update()
            self.volumeCurveFinished.emit(self._vol_track_key, [list(p) for p in self._vol_points])
            return
        if self._drag_mode == "scrub":
            t = self._x_to_sec(event.position().x())
            self._cur_time = t
            self._drag_mode = None
            self.update()
            self.scrubReleased.emit(t)
        else:
            self._drag_mode = None
            self._drag_extra_short_idx = -1

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        W = self.width()
        H = self.height()
        x0 = self._track_x0()
        tw = self._track_w()
        r_h = self._ruler_h
        w_top = r_h + 4
        w_h = self._wave_h
        l_top = w_top + w_h + 6
        l_h = self._lyric_h

        # 背景底色與左側軌頭欄
        p.fillRect(0, 0, W, H, QColor("#0C0F16"))
        p.fillRect(0, 0, int(x0) - 1, H, QColor("#111520"))
        p.setPen(QPen(QColor("#1F2638"), 1))
        p.drawLine(int(x0) - 1, 0, int(x0) - 1, H)
        p.drawLine(0, r_h, W, r_h)

        # 左側軌道標籤
        lbl_font = QFont("Microsoft JhengHei UI", 8, QFont.Weight.Bold)
        p.setFont(lbl_font)
        p.setPen(QColor("#64748B"))
        p.drawText(QRectF(8, 0, x0 - 14, r_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "TIMELINE")

        # 音訊軌標籤徽章
        if self._vol_edit_mode:
            p.setPen(self._vol_track_color())
            p.drawText(QRectF(10, w_top, x0 - 16, w_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "🎚️ 音量曲線")
        else:
            p.setPen(QColor("#38BDF8"))
            p.drawText(QRectF(10, w_top, x0 - 16, w_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "🎵 音訊波形")
        # 字幕軌標籤徽章
        p.setPen(QColor("#A78BFA"))
        p.drawText(QRectF(10, l_top, x0 - 16, l_h - 4), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "💬 字幕色塊")

        # 軌道槽圓角底框
        p.setPen(QPen(QColor("#1B2233"), 1))
        p.setBrush(QBrush(QColor("#10141F")))
        p.drawRoundedRect(QRectF(x0, w_top, tw, w_h), 6, 6)
        p.drawRoundedRect(QRectF(x0, l_top, tw, l_h - 4), 6, 6)

        # 左下角迷你縮放列 (- 1.0x +)
        r_minus, r_plus = self._zoom_btn_rects()
        p.setPen(QPen(QColor("#2A344D"), 1))
        p.setBrush(QBrush(QColor("#171C2A")))
        p.drawRoundedRect(r_minus, 4, 4)
        p.drawRoundedRect(r_plus, 4, 4)
        p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
        p.setPen(QColor("#CBD5E1"))
        p.drawText(r_minus, Qt.AlignmentFlag.AlignCenter, "-")
        p.drawText(r_plus, Qt.AlignmentFlag.AlignCenter, "+")
        p.setPen(QColor("#38BDF8" if self._zoom > 1.01 else "#64748B"))
        p.drawText(QRectF(30, r_minus.top(), 22, r_minus.height()), Qt.AlignmentFlag.AlignCenter, f"{self._zoom:.0f}x")

        # 1. 時間尺規刻度（依目前可視跨度動態加密刻度，放大後精準到 1~2 秒！）
        p.save()
        p.setClipRect(QRectF(x0, 0, tw + 4, H))
        ruler_font = QFont("Consolas", 8)
        p.setFont(ruler_font)
        if self._duration > 0:
            vis = self._view_span()
            if vis <= 20:
                step = 2
            elif vis <= 50:
                step = 5
            elif vis <= 120:
                step = 10
            elif vis <= 260:
                step = 15
            else:
                step = 30
            t_mark = max(0.0, math.floor(self._view_start / step) * step) if hasattr(self, "_zoom") else 0.0
            end_vis = min(self._duration, self._view_start + vis)
            while t_mark <= end_vis + 0.01:
                mx = self._sec_to_x(t_mark)
                p.setPen(QPen(QColor("#2E3852"), 1))
                p.drawLine(int(mx), r_h - 6, int(mx), r_h)
                mm = int(t_mark // 60)
                ss = int(t_mark % 60)
                p.setPen(QColor("#6B7794"))
                p.drawText(QRectF(mx + 3, 2, 42, r_h - 6), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{mm:02d}:{ss:02d}")
                half = t_mark + step / 2.0
                if half <= end_vis:
                    hx = self._sec_to_x(half)
                    p.setPen(QPen(QColor("#1E263B"), 1))
                    p.drawLine(int(hx), r_h - 3, int(hx), r_h)
                t_mark += step
        else:
            p.setPen(QColor("#475569"))
            p.drawText(QRectF(x0 + 10, w_top, tw - 20, w_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "請在左上方拖入或選擇音樂檔，即刻展開全曲波形與字幕色塊時間軸...")

        # 2. 9:16 短片綠框高亮區間（S1，畫在底層不遮字）
        if self._duration > 0 and self._show_short_band:
            xs = self._sec_to_x(self._short_start)
            xe = self._sec_to_x(self._short_end)
            c_s1 = self._short_slot_color(0)
            is_act_s1 = (self._active_short_slot == 0)
            band_rect = QRectF(xs, w_top, max(6.0, xe - xs), (l_top + l_h - 4) - w_top)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(c_s1.red(), c_s1.green(), c_s1.blue(), 34 if is_act_s1 else 20)))
            p.drawRoundedRect(band_rect, 5, 5)
            p.setPen(QPen(c_s1, 2.0 if is_act_s1 else 1.4))
            p.drawLine(int(xs), int(w_top), int(xs), int(l_top + l_h - 4))
            p.drawLine(int(xe), int(w_top), int(xe), int(l_top + l_h - 4))
            hy0 = self._short_handle_y(0)
            p.setBrush(QBrush(c_s1))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(xs - 4, hy0, 8, 16), 3, 3)
            p.drawRoundedRect(QRectF(xe - 4, hy0, 8, 16), 3, 3)
            if self._extra_short_ranges:
                r_b0 = self._short_badge_rect(0, xs)
                p.setBrush(QBrush(QColor(16, 185, 129, 210 if is_act_s1 else 125)))
                p.drawRoundedRect(r_b0, 4, 4)
                p.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
                p.setPen(QColor("#04120C"))
                p.drawText(r_b0, Qt.AlignmentFlag.AlignCenter, "S1 · 主")

        # 2.5 多支 9:16 切片時間軸（S2 以上：各自獨立分色 + 可拖曳左右拉桿 + 可點擊切換預覽）
        if self._duration > 0 and self._extra_short_ranges:
            p.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
            for idx_ex, (es, ee, elbl) in enumerate(self._extra_short_ranges):
                slot_idx = idx_ex + 1
                exs = self._sec_to_x(float(es))
                exe = self._sec_to_x(float(ee))
                if exe < x0 - 12 or exs > x0 + tw + 12:
                    continue
                c_ex = self._short_slot_color(slot_idx)
                is_act = (self._active_short_slot == slot_idx)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(c_ex.red(), c_ex.green(), c_ex.blue(), 36 if is_act else 22)))
                p.drawRoundedRect(QRectF(exs, w_top, max(6.0, exe - exs), (l_top + l_h - 4) - w_top), 5, 5)
                p.setPen(QPen(c_ex, 2.0 if is_act else 1.4))
                p.drawLine(int(exs), int(w_top), int(exs), int(l_top + l_h - 4))
                p.drawLine(int(exe), int(w_top), int(exe), int(l_top + l_h - 4))
                hy = self._short_handle_y(slot_idx)
                p.setBrush(QBrush(c_ex))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(QRectF(exs - 4, hy, 8, 16), 3, 3)
                p.drawRoundedRect(QRectF(exe - 4, hy, 8, 16), 3, 3)
                r_bi = self._short_badge_rect(slot_idx, exs)
                p.setBrush(QBrush(QColor(c_ex.red(), c_ex.green(), c_ex.blue(), 220 if is_act else 135)))
                p.drawRoundedRect(r_bi, 4, 4)
                p.setPen(QColor("#06101C"))
                short_tag = f"S{slot_idx + 1}"
                lbl_txt = f"{short_tag} · {elbl[:4]}" if (elbl and elbl != short_tag) else short_tag
                p.drawText(r_bi, Qt.AlignmentFlag.AlignCenter, lbl_txt)

        # 3. 音訊波形渲染（支援放大縮放，僅繪製可視區間）
        play_x = self._sec_to_x(self._cur_time)
        cy = w_top + w_h / 2.0
        if self._envelope is not None and len(self._envelope) > 0 and self._duration > 0:
            n = len(self._envelope)
            full_w = tw * (self._duration / max(0.01, self._view_span()))
            bar_step = full_w / n
            bar_w = max(1.2, min(5.5, bar_step * 0.68))
            grad_played = QLinearGradient(x0, w_top, x0 + tw, w_top)
            grad_played.setColorAt(0.0, QColor(*self._theme_c1))
            grad_played.setColorAt(1.0, QColor(*self._theme_c2))
            unplayed_brush = QBrush(QColor("#2A3550"))
            played_brush = QBrush(grad_played)
            p.setPen(Qt.PenStyle.NoPen)
            for i, amp in enumerate(self._envelope):
                t_bin = (i / n) * self._duration
                bx = self._sec_to_x(t_bin)
                if bx + bar_w < x0 or bx > x0 + tw:
                    continue
                bh = max(3.0, float(amp) * (w_h * 0.43))
                p.setBrush(played_brush if (bx <= play_x) else unplayed_brush)
                p.drawRoundedRect(QRectF(bx, cy - bh, bar_w, bh * 2.0), bar_w / 2.0, bar_w / 2.0)

        # 3.5 重拍刻度點與分鏡切點標記（琥珀色虛線＋鏡位編號）
        if self._duration > 0 and self._beats:
            p.setPen(QPen(QColor(251, 191, 36, 72), 1))
            last_bx = -999.0
            for bt in self._beats:
                bx = self._sec_to_x(float(bt))
                if bx < x0 or bx > x0 + tw or (bx - last_bx) < 8.0:
                    continue
                last_bx = bx
                p.drawLine(int(bx), int(w_top + 1), int(bx), int(w_top + 6))
                p.drawLine(int(bx), int(w_top + w_h - 6), int(bx), int(w_top + w_h - 1))

        if self._duration > 0 and self._storyboard_cuts:
            p.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
            for cut_t, sb_idx in self._storyboard_cuts:
                if cut_t <= 0.05:
                    continue
                cx_cut = self._sec_to_x(float(cut_t))
                if cx_cut < x0 or cx_cut > x0 + tw:
                    continue
                p.setPen(QPen(QColor("#F59E0B"), 1.3, Qt.PenStyle.DashLine))
                p.drawLine(int(cx_cut), int(w_top), int(cx_cut), int(w_top + w_h))
                tag_rect = QRectF(cx_cut + 2, w_top + w_h - 14, 22, 12)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(245, 158, 11, 210)))
                p.drawRoundedRect(tag_rect, 3, 3)
                p.setPen(QColor("#0F172A"))
                p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, f"#{int(sb_idx) + 1}")

        # 3.8 DAW 音量關鍵影格折線（Master / Vocals / Instrumental）
        if self._duration > 0 and (self._vol_edit_mode or self._vol_points):
            vcol = self._vol_track_color()
            y_zero = self._db_to_y(0.0)
            # 0 dB 虛線基準線
            p.setPen(QPen(QColor(vcol.red(), vcol.green(), vcol.blue(), 110 if self._vol_edit_mode else 55), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(int(x0), int(y_zero), int(x0 + tw), int(y_zero))
            if self._vol_edit_mode:
                p.setFont(QFont("Consolas", 7))
                p.setPen(QColor(vcol.red(), vcol.green(), vcol.blue(), 175))
                p.drawText(QRectF(x0 + 4, w_top + 1, 34, 11), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "+12dB")
                p.drawText(QRectF(x0 + 4, y_zero - 6, 30, 11), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "0dB")
                p.drawText(QRectF(x0 + 4, w_top + w_h - 12, 34, 11), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "-24dB")

            if self._vol_points:
                path_line = QPainterPath()
                path_fill = QPainterPath()
                first_y = self._db_to_y(self._vol_points[0][1])
                last_y = self._db_to_y(self._vol_points[-1][1])
                x_start = self._sec_to_x(0.0)
                x_end = self._sec_to_x(self._duration)
                path_line.moveTo(x_start, first_y)
                path_fill.moveTo(x_start, y_zero)
                path_fill.lineTo(x_start, first_y)
                for pt_t, pt_db in self._vol_points:
                    px = self._sec_to_x(pt_t)
                    py = self._db_to_y(pt_db)
                    path_line.lineTo(px, py)
                    path_fill.lineTo(px, py)
                path_line.lineTo(x_end, last_y)
                path_fill.lineTo(x_end, last_y)
                path_fill.lineTo(x_end, y_zero)
                path_fill.closeSubpath()

                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(vcol.red(), vcol.green(), vcol.blue(), 42 if self._vol_edit_mode else 24)))
                p.drawPath(path_fill)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(vcol.red(), vcol.green(), vcol.blue(), 235 if self._vol_edit_mode else 155), 2.0 if self._vol_edit_mode else 1.5))
                p.drawPath(path_line)

                # 繪製關鍵影格節點與即時數值浮標
                for i, (pt_t, pt_db) in enumerate(self._vol_points):
                    px = self._sec_to_x(pt_t)
                    if px < x0 - 8 or px > x0 + tw + 8:
                        continue
                    py = self._db_to_y(pt_db)
                    is_active_node = (i == self._vol_drag_idx or i == self._vol_hover_idx)
                    rad = 5.5 if is_active_node else (4.2 if self._vol_edit_mode else 3.2)
                    p.setPen(QPen(QColor("#FFFFFF") if is_active_node else QColor("#0B0D14"), 1.6))
                    p.setBrush(QBrush(vcol))
                    p.drawEllipse(QPoint(int(round(px)), int(round(py))), int(round(rad)), int(round(rad)))
                    if is_active_node:
                        sign = "+" if pt_db > 0 else ""
                        badge_txt = f"{sign}{pt_db:.1f} dB · {int(pt_t // 60):02d}:{pt_t % 60:04.1f}"
                        p.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
                        bw = 96.0
                        bx = max(x0 + 2, min(x0 + tw - bw - 2, px - bw / 2.0))
                        by = max(w_top + 2, py - 22.0) if (py - 22.0 >= w_top + 2) else min(w_top + w_h - 17, py + 8.0)
                        p.setPen(QPen(vcol, 1.0))
                        p.setBrush(QBrush(QColor(15, 23, 42, 235)))
                        p.drawRoundedRect(QRectF(bx, by, bw, 15.0), 4, 4)
                        p.setPen(QColor("#F8FAFC"))
                        p.drawText(QRectF(bx, by, bw, 15.0), Qt.AlignmentFlag.AlignCenter, badge_txt)

        # 4. 逐句圓角字幕色塊（支援左右拉長／縮短握把＋防重疊移動＋即時區間長度浮標！）
        if self._duration > 0 and self._subtitles:
            clip_font = QFont("Microsoft JhengHei UI", 8)
            p.setFont(clip_font)
            clip_y = l_top + 5
            clip_h = l_h - 14
            drag_badge_info = None
            for idx, (s, e, txt, ln_no) in enumerate(self._subtitles):
                is_dragging = (self._drag_mode in ("clip_left", "clip_right", "clip_body") and self._drag_clip_moved and idx == self._drag_clip_idx)
                draw_s = self._drag_clip_preview_s if is_dragging else s
                draw_e = self._drag_clip_preview_e if is_dragging else e
                # Rolling Edit 即時連動預覽：拖曳相鄰邊緣時，隔壁色塊跟著同步退讓！
                if self._drag_clip_moved and self._drag_mode == "clip_left" and idx == self._drag_clip_idx - 1:
                    draw_e = min(draw_e, self._drag_clip_preview_s)
                elif self._drag_clip_moved and self._drag_mode == "clip_right" and idx == self._drag_clip_idx + 1:
                    draw_s = max(draw_s, self._drag_clip_preview_e)

                cx1 = self._sec_to_x(draw_s)
                cx2 = max(cx1 + 10.0, self._sec_to_x(draw_e) - 2.0)
                if cx2 < x0 - 6 or cx1 > x0 + tw + 6:
                    continue
                cw = cx2 - cx1
                is_active = draw_s <= self._cur_time < draw_e
                is_unmatched = ln_no in self._unmatched_lines
                is_supplemented = ln_no in self._supplemented_lines
                is_hover = idx == self._hover_clip_idx
                is_selected = ln_no == self._selected_clip_ln

                if is_dragging:
                    fill = QColor("#065F46")
                    border = QColor("#34D399")
                    txt_col = QColor("#FFFFFF")
                elif is_unmatched:
                    fill = QColor("#9F1239" if (is_active or is_selected) else "#7F1D3A")
                    border = QColor("#FFFFFF" if is_selected else "#FB7185")
                    txt_col = QColor("#FFE4E6")
                elif is_supplemented:
                    fill = QColor("#0F766E" if (is_active or is_selected) else "#115E59")
                    border = QColor("#FFFFFF" if is_selected else "#2DD4BF")
                    txt_col = QColor("#CCFBF1")
                elif is_selected:
                    fill = QColor("#1D3B63")
                    border = QColor("#38BDF8")
                    txt_col = QColor("#FFFFFF")
                elif is_active:
                    fill = QColor("#0E4E63")
                    border = QColor("#22D3EE")
                    txt_col = QColor("#FFFFFF")
                elif is_hover:
                    fill = QColor("#293452")
                    border = QColor("#818CF8")
                    txt_col = QColor("#F8FAFC")
                else:
                    fill = QColor("#1B2338")
                    border = QColor("#324066")
                    txt_col = QColor("#CBD5E1")

                rect = QRectF(cx1, clip_y, cw, clip_h)
                p.setPen(QPen(border, 1.8 if (is_dragging or is_selected) else (1.5 if (is_active or is_hover or is_unmatched or is_supplemented) else 0.9)))
                p.setBrush(QBrush(fill))
                p.drawRoundedRect(rect, 5, 5)

                # 左右縮放拉耳（選取／懸停／拖曳時繪製醒目外耳，窄紅字色塊也能輕鬆拖拉！）
                if is_selected or is_hover or is_dragging:
                    lh_active = (is_dragging and self._drag_mode == "clip_left") or (is_hover and self._hover_clip_zone == "left")
                    rh_active = (is_dragging and self._drag_mode == "clip_right") or (is_hover and self._hover_clip_zone == "right")
                    lh_col = QColor("#34D399") if lh_active else QColor("#F8FAFC" if is_selected else "#CBD5E1")
                    rh_col = QColor("#34D399") if rh_active else QColor("#F8FAFC" if is_selected else "#CBD5E1")
                    ear_w = 5.0 if is_selected else 3.2
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(lh_col))
                    p.drawRoundedRect(QRectF(cx1 - (ear_w * 0.45 if is_selected else -1.0), clip_y + 2, ear_w, clip_h - 4), 2.0, 2.0)
                    p.setBrush(QBrush(rh_col))
                    p.drawRoundedRect(QRectF(cx2 - ear_w + (ear_w * 0.45 if is_selected else -1.0), clip_y + 2, ear_w, clip_h - 4), 2.0, 2.0)

                if cw >= 28:
                    clean_txt = txt.split("||")[0].strip()
                    if is_supplemented and cw >= 54:
                        clean_txt = f"✨ {clean_txt}"
                    p.setPen(txt_col)
                    elided = p.fontMetrics().elidedText(clean_txt, Qt.TextElideMode.ElideRight, int(cw - 14))
                    p.drawText(QRectF(cx1 + 7, clip_y, cw - 14, clip_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

                if is_dragging:
                    drag_badge_info = (cx1, draw_s, draw_e)

            if drag_badge_info is not None:
                cx1_b, ds, de = drag_badge_info
                dur_b = max(0.0, de - ds)
                badge = f"{int(ds//60):02d}:{ds%60:05.2f} → {int(de//60):02d}:{de%60:05.2f} ({dur_b:.1f}s)"
                bw = 166
                bx = max(x0 + 2, min(x0 + tw - bw - 2, cx1_b))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor("#059669")))
                p.drawRoundedRect(QRectF(bx, w_top + 2, bw, 19), 5, 5)
                p.setPen(QColor("#FFFFFF"))
                p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
                p.drawText(QRectF(bx, w_top + 2, bw, 19), Qt.AlignmentFlag.AlignCenter, badge)
        elif self._duration > 0:
            p.setPen(QColor("#475569"))
            p.setFont(QFont("Microsoft JhengHei UI", 8))
            p.drawText(QRectF(x0 + 10, l_top, tw - 20, l_h - 4), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "貼上歌詞並點擊「✨ AI 強制對齊」後，這裡會出現可拉長縮短、點擊試聽的逐句字幕色塊")

        # 5. 全高雷射播頭與頂部鑽石頭
        if self._duration > 0 and x0 - 2 <= play_x <= x0 + tw + 2:
            px = play_x
            p.setPen(QPen(QColor("#22D3EE"), 1.6))
            p.drawLine(int(px), r_h - 2, int(px), H - 12)
            head = QPainterPath()
            head.moveTo(px, r_h + 1)
            head.lineTo(px - 6, r_h - 7)
            head.lineTo(px - 6, r_h - 14)
            head.lineTo(px + 6, r_h - 14)
            head.lineTo(px + 6, r_h - 7)
            head.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#22D3EE")))
            p.drawPath(head)

        p.restore()

        # 6. 放大時的底部水平捲動指示條（可直接拖曳平移！）
        if self._duration > 0 and self._zoom > 1.01:
            sb = self._scrollbar_rect()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#171C2B")))
            p.drawRoundedRect(sb, 3, 3)
            thumb_w = max(28.0, sb.width() * (self._view_span() / self._duration))
            thumb_x = sb.left() + (self._view_start / self._duration) * sb.width()
            p.setBrush(QBrush(QColor("#38BDF8")))
            p.drawRoundedRect(QRectF(thumb_x, sb.top(), min(thumb_w, sb.right() - thumb_x), sb.height()), 3, 3)


# ==================== 7. 專業歌詞編輯器（行號溝槽 + 播放高亮 + 紅字標註 + 雙擊試聽） ====================
class _LineNumberArea(QWidget):
    def __init__(self, editor: "LyricsCodeEditor"):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event):
        self._editor.paint_line_numbers(event)


class LyricsCodeEditor(QPlainTextEdit):
    lineDoubleClicked = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._line_area = _LineNumberArea(self)
        self._active_line: Optional[int] = None
        self._unmatched_lines: Set[int] = set()
        self._supplemented_lines: Set[int] = set()

        self.setFont(QFont("Microsoft JhengHei UI", 10))
        self.setStyleSheet(
            """
            QPlainTextEdit {
                background-color: #0A0D14;
                color: #E2E8F0;
                border: 1px solid #222B3F;
                border-radius: 8px;
                selection-background-color: #6366F1;
                selection-color: #FFFFFF;
                padding: 4px 6px 4px 4px;
            }
            QPlainTextEdit:focus {
                border-color: #22D3EE;
            }
            """
        )
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

        self.blockCountChanged.connect(self._update_line_number_width)
        self.updateRequest.connect(self._update_line_number_area)
        self._update_line_number_width(0)

    def line_number_area_width(self) -> int:
        digits = max(2, len(str(max(1, self.blockCount()))))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_line_number_width(self, _):
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def _update_line_number_area(self, rect: QRect, dy: int):
        if dy:
            self._line_area.scroll(0, dy)
        else:
            self._line_area.update(0, rect.y(), self._line_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_line_number_width(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height()))

    def paint_line_numbers(self, event):
        p = QPainter(self._line_area)
        p.fillRect(event.rect(), QColor("#0E121C"))
        p.setPen(QPen(QColor("#1B2336"), 1))
        p.drawLine(self._line_area.width() - 1, event.rect().top(), self._line_area.width() - 1, event.rect().bottom())

        block = self.firstVisibleBlock()
        block_num = block.blockNumber() + 1
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        f = QFont("Consolas", 8)
        p.setFont(f)

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if block_num in self._unmatched_lines:
                    p.fillRect(0, top + 1, 3, max(1, bottom - top - 2), QColor("#FB7185"))
                    p.setPen(QColor("#FB7185"))
                elif block_num in self._supplemented_lines:
                    p.fillRect(0, top + 1, 3, max(1, bottom - top - 2), QColor("#2DD4BF"))
                    p.setPen(QColor("#2DD4BF"))
                elif block_num == self._active_line:
                    p.setPen(QColor("#22D3EE"))
                else:
                    p.setPen(QColor("#4B5775"))
                p.drawText(0, top, self._line_area.width() - 6, self.fontMetrics().height(), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(block_num))
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            block_num += 1

    def set_highlights(
        self,
        active_line: Optional[int],
        unmatched_lines: Set[int],
        supplemented_lines: Optional[Set[int]] = None,
    ):
        self._active_line = active_line
        self._unmatched_lines = set(unmatched_lines or ())
        if supplemented_lines is not None:
            self._supplemented_lines = set(supplemented_lines or ())
        self._refresh_extra_selections()
        self._line_area.update()

    def _refresh_extra_selections(self):
        selections = []
        doc = self.document()
        # 1. 紅字未匹配行（原本歌詞有貼，但歌裡沒唱到／沒對到）
        for ln in sorted(self._unmatched_lines):
            blk = doc.findBlockByNumber(ln - 1)
            if not blk.isValid():
                continue
            sel = QTextEdit.ExtraSelection()
            fmt = QTextCharFormat()
            fmt.setBackground(QColor("#2D1320"))
            fmt.setForeground(QColor("#FDA4AF"))
            fmt.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sel.format = fmt
            cur = self.textCursor()
            cur.setPosition(blk.position())
            cur.movePosition(cur.MoveOperation.EndOfBlock, cur.MoveMode.KeepAnchor)
            sel.cursor = cur
            selections.append(sel)

        # 2. 青綠字 AI 補詞候選行（歌裡有唱、原本沒貼到，由 AI 自動補入待審核）
        for ln in sorted(self._supplemented_lines):
            if ln in self._unmatched_lines:
                continue
            blk = doc.findBlockByNumber(ln - 1)
            if not blk.isValid():
                continue
            sel = QTextEdit.ExtraSelection()
            fmt = QTextCharFormat()
            fmt.setBackground(QColor("#0B2E36"))
            fmt.setForeground(QColor("#5EEAD4"))
            fmt.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sel.format = fmt
            cur = self.textCursor()
            cur.setPosition(blk.position())
            cur.movePosition(cur.MoveOperation.EndOfBlock, cur.MoveMode.KeepAnchor)
            sel.cursor = cur
            selections.append(sel)

        # 3. 正在播放的歌詞行（層級高於背景，確保動態追蹤清楚）
        if self._active_line is not None:
            blk = doc.findBlockByNumber(self._active_line - 1)
            if blk.isValid():
                sel = QTextEdit.ExtraSelection()
                fmt = QTextCharFormat()
                is_supp = self._active_line in self._supplemented_lines
                fmt.setBackground(QColor("#11474E" if is_supp else "#142C3D"))
                fmt.setForeground(QColor("#99F6E4" if is_supp else "#38BDF8"))
                fmt.setProperty(QTextFormat.Property.FullWidthSelection, True)
                sel.format = fmt
                cur = self.textCursor()
                cur.setPosition(blk.position())
                cur.movePosition(cur.MoveOperation.EndOfBlock, cur.MoveMode.KeepAnchor)
                sel.cursor = cur
                selections.append(sel)

        self.setExtraSelections(selections)

    def scroll_to_line(self, line_num: int):
        blk = self.document().findBlockByNumber(max(0, line_num - 1))
        if blk.isValid():
            cur = self.textCursor()
            cur.setPosition(blk.position())
            self.setTextCursor(cur)
            self.centerCursor()

    def mouseDoubleClickEvent(self, event):
        cur = self.cursorForPosition(event.position().toPoint())
        line_num = cur.blockNumber() + 1
        self.lineDoubleClicked.emit(line_num)
        super().mouseDoubleClickEvent(event)


# ==================== 8. 指定時間點「插入新歌詞 / 移動既有歌詞」現代對話框 ====================
class InsertLyricDialog(QDialog):
    """
    在目前預覽時間點直接插入新歌詞，或指定清單中的既有歌詞（紅字未匹配優先）移到此時間！
    回傳：
      result_mode: "insert" 或 "move"
      result_time_str: 時間字串 (MM:SS.xx)
      result_text: 歌詞純文字
      result_line_no: 若為 "move"，為原本的行號 (1-based)
    """

    def __init__(
        self,
        time_str: str,
        existing_items: List[Tuple[int, str, bool]],
        initial_text: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("在目前預覽時間插入／指定歌詞")
        self.setModal(True)
        self.resize(580, 420)

        self.result_mode: str = "insert"
        self.result_time_str: str = time_str
        self.result_text: str = ""
        self.result_line_no: Optional[int] = None

        lay = tool_layout(self, "歌詞", "插入與定位")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        lbl_h = QLabel("📍 目標插入時間點")
        lbl_h.setStyleSheet("color: #22D3EE; font-size: 13px; font-weight: 700;")
        hdr.addWidget(lbl_h)
        hdr.addStretch()

        self.ent_time = QLineEdit(time_str)
        self.ent_time.setFixedWidth(108)
        self.ent_time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ent_time.setStyleSheet("color: #38BDF8; font-family: Consolas; font-size: 13px; font-weight: 800;")
        hdr.addWidget(self.ent_time)
        lay.addLayout(hdr)

        lbl_new = QLabel("方式 A：直接輸入／貼上這一句歌詞（支援雙語：中文 || English）")
        lbl_new.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600;")
        lay.addWidget(lbl_new)

        self.ent_text = QLineEdit(initial_text)
        self.ent_text.setPlaceholderText("輸入歌詞內容後按 Enter 立即插入時間軸...")
        self.ent_text.setFixedHeight(34)
        self.ent_text.returnPressed.connect(self._accept_insert)
        lay.addWidget(self.ent_text)

        self.list_existing: Optional[QListWidget] = None
        if existing_items:
            lbl_pick = QLabel("方式 B：或點選既有歌詞直接「移到此時間」（🔴 紅字未匹配排在最前面，雙擊立即套用）")
            lbl_pick.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600;")
            lay.addWidget(lbl_pick)

            self.list_existing = QListWidget()
            self.list_existing.setFixedHeight(170)
            # 紅字未匹配置頂方便一秒挑出來對位
            sorted_items = sorted(existing_items, key=lambda it: (0 if it[2] else 1, it[0]))
            for ln_no, display_txt, is_unmatched in sorted_items:
                prefix = "🔴 [未匹配] " if is_unmatched else "    "
                item = QListWidgetItem(f"{prefix}第 {ln_no:02d} 行｜{display_txt}")
                item.setData(Qt.ItemDataRole.UserRole, (ln_no, display_txt))
                if is_unmatched:
                    item.setForeground(QColor("#FDA4AF"))
                self.list_existing.addItem(item)
            self.list_existing.itemDoubleClicked.connect(self._accept_move_selected)
            lay.addWidget(self.list_existing)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        btns.addStretch()

        if self.list_existing is not None:
            btn_move = QPushButton("📌 將所選歌詞移到此時間")
            btn_move.setProperty("variant", "indigo")
            btn_move.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_move.clicked.connect(self._accept_move_selected)
            btns.addWidget(btn_move)

        btn_ok = QPushButton("➕ 插入為新歌詞 [Enter]")
        btn_ok.setProperty("variant", "cyan")
        btn_ok.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_ok.clicked.connect(self._accept_insert)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)

        self.ent_text.setFocus()

    def _accept_insert(self):
        txt = self.ent_text.text().strip()
        if not txt:
            if self.list_existing is not None and self.list_existing.currentItem() is not None:
                self._accept_move_selected()
            return
        self.result_mode = "insert"
        self.result_time_str = self.ent_time.text().strip()
        self.result_text = txt
        self.result_line_no = None
        self.accept()

    def _accept_move_selected(self):
        if self.list_existing is None or self.list_existing.currentItem() is None:
            return
        ln_no, _ = self.list_existing.currentItem().data(Qt.ItemDataRole.UserRole)
        self.result_mode = "move"
        self.result_time_str = self.ent_time.text().strip()
        self.result_line_no = int(ln_no)
        self.accept()


class SessionChoiceDialog(QDialog):
    """
    啟動時工作區選擇對話框：
    - 上次專案「已完成輸出」時，預設高亮推薦「✨ 開啟全新工作區」
    - 上次專案「尚未輸出（編輯中）」時，預設高亮推薦「📂 繼續上次編輯」
    - 預設勾選保留個人視覺風格與排版設定（只清空歌曲素材與歌詞）
    """

    def __init__(
        self,
        song_title: str,
        lyric_count: int,
        audio_name: str,
        last_rendered: bool,
        last_rendered_at: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("工作區啟動選項 — Dreamer Studio Pro")
        self.setModal(True)
        self.setMinimumWidth(480)
        self.result_action: str = "new" if last_rendered else "resume"
        self.keep_style: bool = True

        lay = tool_layout(self, "專案", "工作區啟動選項")
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(14)

        hdr = QLabel("✦ 歡迎回到 Dreamer Studio Pro")
        hdr.setStyleSheet("color: #F8FAFC; font-size: 16px; font-weight: 700;")
        lay.addWidget(hdr)

        # 上次專案摘要卡
        card = QFrame()
        card.setObjectName("StudioCardAlt")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(14, 12, 14, 12)
        c_lay.setSpacing(6)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        display_name = song_title or audio_name or "未命名專案"
        lbl_name = QLabel(f"上次工作區：《{display_name}》")
        lbl_name.setStyleSheet("color: #F1F5F9; font-size: 13px; font-weight: 700;")
        title_row.addWidget(lbl_name)
        title_row.addStretch()

        badge = QLabel("✅ 已完成輸出" if last_rendered else "📝 編輯中（尚未輸出）")
        if last_rendered:
            badge.setStyleSheet(
                "background-color: rgba(16, 185, 129, 0.18); color: #34D399; "
                "border: 1px solid rgba(52, 211, 153, 0.45); border-radius: 10px; "
                "padding: 2px 10px; font-size: 11px; font-weight: 700;"
            )
        else:
            badge.setStyleSheet(
                "background-color: rgba(245, 158, 11, 0.18); color: #FBBF24; "
                "border: 1px solid rgba(251, 191, 36, 0.45); border-radius: 10px; "
                "padding: 2px 10px; font-size: 11px; font-weight: 700;"
            )
        title_row.addWidget(badge)
        c_lay.addLayout(title_row)

        meta_parts = []
        if audio_name:
            meta_parts.append(f"音訊：{audio_name}")
        if lyric_count > 0:
            meta_parts.append(f"歌詞：{lyric_count} 句")
        if last_rendered and last_rendered_at:
            meta_parts.append(f"輸出時間：{last_rendered_at}")
        lbl_meta = QLabel("  ·  ".join(meta_parts) if meta_parts else "包含上次編輯內容")
        lbl_meta.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lbl_meta.setWordWrap(True)
        c_lay.addWidget(lbl_meta)

        tip_text = (
            "這首作品已完成輸出，建議直接開啟全新工作區製作下一首歌。"
            if last_rendered
            else "偵測到上次尚未輸出完成的草稿，你可以直接接著編輯，或開啟全新工作區。"
        )
        lbl_tip = QLabel(tip_text)
        lbl_tip.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        lbl_tip.setWordWrap(True)
        c_lay.addWidget(lbl_tip)
        lay.addWidget(card)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.chk_keep_style = ToggleSwitch()
        self.chk_keep_style.setChecked(True)
        opt_row.addWidget(self.chk_keep_style)
        lbl_keep = QLabel("開啟全新工作區時保留我的視覺風格與排版設定（字體、色系、CD 與字幕位置）")
        lbl_keep.setStyleSheet("color: #CBD5E1; font-size: 11.5px;")
        lbl_keep.setWordWrap(True)
        opt_row.addWidget(lbl_keep, 1)
        lay.addLayout(opt_row)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addStretch()

        btn_resume = QPushButton("📂 繼續上次編輯" + ("（推薦）" if not last_rendered else ""))
        btn_resume.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_resume.setMinimumHeight(34)
        btn_resume.clicked.connect(self._choose_resume)

        btn_new = QPushButton("✨ 開啟全新工作區" + ("（推薦）" if last_rendered else ""))
        btn_new.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_new.setMinimumHeight(34)
        btn_new.clicked.connect(self._choose_new)

        if last_rendered:
            btn_new.setProperty("variant", "cyan")
            btn_new.setDefault(True)
            btns.addWidget(btn_resume)
            btns.addWidget(btn_new)
        else:
            btn_resume.setProperty("variant", "indigo")
            btn_resume.setDefault(True)
            btns.addWidget(btn_new)
            btns.addWidget(btn_resume)

        lay.addLayout(btns)

    def _choose_resume(self):
        self.result_action = "resume"
        self.keep_style = True
        self.accept()

    def _choose_new(self):
        self.result_action = "new"
        self.keep_style = self.chk_keep_style.isChecked()
        self.accept()


class LrclibSearchDialog(QDialog):
    """
    LRCLIB 免費線上歌詞搜尋對話框（免 API Key，背景執行緒非阻塞搜尋不凍結介面）：
    支援輸入歌名／歌手搜尋，檢視結果與歌詞預覽，並選擇「匯入同步 LRC」或「只匯入純歌詞重跑 AI 對齊」。
    """

    _searchFinished = pyqtSignal(int, list, str)  # seq_id, items, err_msg

    def __init__(self, initial_query: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("🌐 免費線上搜尋歌詞 (LRCLIB) — Dreamer Studio Pro")
        self.setModal(True)
        self.resize(640, 480)

        self.selected_lyrics: str = ""
        self.selected_title: str = ""
        self._items_data: List[dict] = []
        self._search_seq: int = 0
        self._searchFinished.connect(self._on_search_finished)

        lay = tool_layout(self, "歌詞", "線上搜尋")
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        hdr = QLabel("🌐 搜尋公開歌詞庫（LRCLIB 免費免 Key · 適合已發行／翻唱歌曲）")
        hdr.setStyleSheet("color: #38BDF8; font-size: 13px; font-weight: 700;")
        lay.addWidget(hdr)

        q_row = QHBoxLayout()
        q_row.setSpacing(8)
        self.ent_query = QLineEdit(initial_query)
        self.ent_query.setPlaceholderText("輸入歌名或「歌名 歌手」，按 Enter 搜尋...")
        self.ent_query.setFixedHeight(32)
        self.ent_query.returnPressed.connect(self._do_search)
        q_row.addWidget(self.ent_query, 1)

        self.btn_search = QPushButton("🔍 搜尋")
        self.btn_search.setProperty("variant", "cyan")
        self.btn_search.setFixedHeight(32)
        self.btn_search.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_search.clicked.connect(self._do_search)
        q_row.addWidget(self.btn_search)
        lay.addLayout(q_row)

        self.lbl_info = QLabel("提示：輸入歌名並按搜尋；Suno 原創未發行歌曲不會出現在公開歌詞庫。")
        self.lbl_info.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(self.lbl_info)

        mid = QHBoxLayout()
        mid.setSpacing(10)

        self.list_results = QListWidget()
        self.list_results.currentRowChanged.connect(self._on_row_selected)
        mid.addWidget(self.list_results, 5)

        self.txt_preview = QPlainTextEdit()
        self.txt_preview.setReadOnly(True)
        self.txt_preview.setPlaceholderText("點選左側搜尋結果預覽歌詞內容...")
        mid.addWidget(self.txt_preview, 6)
        lay.addLayout(mid, 1)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_close = QPushButton("關閉")
        btn_close.clicked.connect(self.reject)
        btns.addWidget(btn_close)
        btns.addStretch()

        self.btn_use_plain = QPushButton("📝 匯入純歌詞（交給 AI 對齊）")
        self.btn_use_plain.setProperty("variant", "indigo")
        self.btn_use_plain.setEnabled(False)
        self.btn_use_plain.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_use_plain.clicked.connect(lambda: self._accept_mode("plain"))
        btns.addWidget(self.btn_use_plain)

        self.btn_use_synced = QPushButton("⏱️ 匯入同步 LRC 時間軸")
        self.btn_use_synced.setProperty("variant", "cyan")
        self.btn_use_synced.setEnabled(False)
        self.btn_use_synced.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_use_synced.clicked.connect(lambda: self._accept_mode("synced"))
        btns.addWidget(self.btn_use_synced)
        lay.addLayout(btns)

        if initial_query.strip():
            self.ent_query.selectAll()

    def _do_search(self):
        import threading
        from core.lrclib import search_lrclib

        q = self.ent_query.text().strip()
        if not q:
            return
        self._search_seq += 1
        seq = self._search_seq
        self.lbl_info.setText(f"⏳ 正在背景搜尋 LRCLIB「{q}」...")
        self.lbl_info.setStyleSheet("color: #F59E0B; font-size: 11px;")
        self.btn_search.setEnabled(False)

        def _worker():
            try:
                items = search_lrclib(q, timeout=6.0, limit=15)
                if not getattr(self, "_closed", False):
                    self._searchFinished.emit(seq, items, "")
            except Exception as e:
                if not getattr(self, "_closed", False):
                    try:
                        self._searchFinished.emit(seq, [], str(e))
                    except RuntimeError:
                        pass

        threading.Thread(target=_worker, daemon=True).start()

    def done(self, r):
        self._closed = True
        super().done(r)

    def _on_search_finished(self, seq: int, items: list, err_msg: str):
        if seq != self._search_seq:
            return
        self.btn_search.setEnabled(True)
        q = self.ent_query.text().strip()
        if err_msg:
            self.lbl_info.setText(f"❌ 連線 LRCLIB 失敗：{err_msg}")
            self.lbl_info.setStyleSheet("color: #F43F5E; font-size: 11px;")
            return

        self._items_data = items
        self.list_results.clear()
        self.txt_preview.clear()
        self.btn_use_plain.setEnabled(False)
        self.btn_use_synced.setEnabled(False)

        if not items:
            self.lbl_info.setText(f"查無「{q}」的公開歌詞，請嘗試精簡歌名或加上歌手名。")
            self.lbl_info.setStyleSheet("color: #FDA4AF; font-size: 11px;")
            return

        self.lbl_info.setText(f"✅ 找到 {len(items)} 筆結果，請點選左側檢視並匯入。")
        self.lbl_info.setStyleSheet("color: #34D399; font-size: 11px;")
        for it in items:
            badge = "⏱️[LRC]" if it["has_synced"] else "📝[純文]"
            dur = int(it["duration"])
            d_str = f" ({dur // 60:02d}:{dur % 60:02d})" if dur > 0 else ""
            label = f"{badge} {it['track_name']} — {it['artist_name']}{d_str}"
            self.list_results.addItem(QListWidgetItem(label))
        self.list_results.setCurrentRow(0)

    def _on_row_selected(self, row: int):
        if row < 0 or row >= len(self._items_data):
            self.btn_use_plain.setEnabled(False)
            self.btn_use_synced.setEnabled(False)
            return
        it = self._items_data[row]
        self.txt_preview.setPlainText(it["synced_lyrics"] or it["plain_lyrics"])
        self.btn_use_plain.setEnabled(bool(it["plain_lyrics"] or it["synced_lyrics"]))
        self.btn_use_synced.setEnabled(bool(it["synced_lyrics"]))

    def _accept_mode(self, mode: str):
        row = self.list_results.currentRow()
        if row < 0 or row >= len(self._items_data):
            return
        it = self._items_data[row]
        self.selected_title = it["track_name"]
        if mode == "synced" and it["synced_lyrics"]:
            self.selected_lyrics = it["synced_lyrics"]
        else:
            if it["plain_lyrics"]:
                self.selected_lyrics = it["plain_lyrics"]
            else:
                import re as _re
                self.selected_lyrics = "\n".join(
                    _re.sub(r"^\[\d{1,2}:\d{2}(?:\.\d{1,3})?\]\s*", "", ln).strip()
                    for ln in it["synced_lyrics"].splitlines()
                    if ln.strip()
                )
        self.accept()


class StoryboardEditorDialog(QDialog):
    """
    多鏡位分鏡故事板編輯器（支援圖片與短片混剪 + 手動指定切點時間或自動踩副歌／重拍）：
    解決單圖重複度過高問題，輕鬆編排出主歌片A → 副歌圖B → 間奏片C 的電影級分鏡 MV。
    """

    VIDEO_EXTS = (".mp4", ".mov", ".avi", ".mkv", ".webm")

    def __init__(
        self,
        items: List[dict],
        rhythm_data: Optional[dict] = None,
        duration: float = 0.0,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("🎞️ 多鏡位分鏡故事板編輯器 — Dreamer Studio Pro")
        self.setModal(True)
        self.resize(780, 530)

        self.result_items: List[dict] = [dict(it) for it in items]
        self._duration = float(duration or 0.0)

        lay = tool_layout(self, "片段", "分鏡編輯")
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        hdr = QLabel("選取素材後可重複加入，每個鏡位都能獨立設定。")
        hdr.setStyleSheet("color: #38BDF8; font-size: 12.5px; font-weight: 700;")
        hdr.setWordWrap(True)
        lay.addWidget(hdr)

        # 顯示偵測到的 BPM 與副歌時間點，方便使用者直接對齊手動切點
        ref_parts = []
        if rhythm_data:
            if rhythm_data.get("bpm"):
                ref_parts.append(f"偵測節奏：{rhythm_data['bpm']:.0f} BPM")
            ch = rhythm_data.get("chorus_ranges") or []
            if ch:
                c_txt = "、".join(f"{int(s//60):02d}:{s%60:04.1f}~{int(e//60):02d}:{e%60:04.1f}" for s, e in ch[:4])
                ref_parts.append(f"副歌參考：{c_txt}")
        lbl_ref = QLabel("  ｜  ".join(ref_parts) if ref_parts else "提示：切點留空將自動依歌曲副歌／重拍切分；雙擊項目可手動指定切入時間（如 00:45）。")
        lbl_ref.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lbl_ref.setWordWrap(True)
        lay.addWidget(lbl_ref)

        from studio.media_bin import IMAGES, VIDEOS

        shelf = getattr(parent, "media_bin", None)
        self.source = QComboBox()
        self.source.setMinimumContentsLength(18)
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for path in getattr(shelf, "paths", ()):
            if path.lower().endswith(IMAGES + VIDEOS) and os.path.isfile(path):
                self.source.addItem(os.path.basename(path), path)
                self.source.setItemData(self.source.count()-1, path, Qt.ItemDataRole.ToolTipRole)
        sources = QHBoxLayout()
        sources.addWidget(QLabel("專案素材"))
        sources.addWidget(self.source, 1)
        self.append_source = QPushButton("加入分鏡")
        self.append_source.setProperty("variant", "primary")
        self.append_source.setEnabled(bool(self.source.count()))
        if not self.source.count():
            self.source.setPlaceholderText("請先匯入圖片或影片")
        self.append_source.clicked.connect(self._append_from_shelf)
        sources.addWidget(self.append_source)
        lay.addLayout(sources)

        # 工具列
        bar = QHBoxLayout()
        bar.setSpacing(6)
        btn_add = QPushButton("從電腦匯入")
        btn_add.setProperty("variant", "cyan")
        btn_add.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_add.clicked.connect(self._add_media)
        bar.addWidget(btn_add)

        btn_time = QPushButton("⏱️ 設定切入時間")
        btn_time.setProperty("variant", "indigo")
        btn_time.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_time.clicked.connect(self._edit_selected_time)
        bar.addWidget(btn_time)

        btn_trim = QPushButton("✂️ 剪輯短片 (In/Out・播速)")
        btn_trim.setProperty("variant", "indigo")
        btn_trim.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_trim.clicked.connect(self._edit_selected_clip_trim)
        bar.addWidget(btn_trim)
        bar.addStretch()
        lay.addLayout(bar)
        bar = QHBoxLayout()

        btn_up = QPushButton("▲ 上移")
        btn_up.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_up.clicked.connect(lambda: self._move_selected(-1))
        bar.addWidget(btn_up)

        btn_dn = QPushButton("▼ 下移")
        btn_dn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_dn.clicked.connect(lambda: self._move_selected(1))
        bar.addWidget(btn_dn)

        btn_del = QPushButton("🗑 移除")
        btn_del.setProperty("variant", "danger")
        btn_del.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_del.clicked.connect(self._remove_selected)
        bar.addWidget(btn_del)
        bar.addStretch()

        btn_auto = QPushButton("↺ 全部自動切點")
        btn_auto.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_auto.clicked.connect(self._clear_all_times)
        bar.addWidget(btn_auto)
        lay.addLayout(bar)

        self.list_items = QListWidget()
        self.list_items.itemDoubleClicked.connect(lambda _: self._edit_selected_time())
        lay.addWidget(self.list_items, 1)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        btns.addStretch()

        btn_ok = QPushButton("✔ 套用分鏡時間軸")
        btn_ok.setProperty("variant", "cyan")
        btn_ok.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)

        self._refresh_list()

    def _refresh_list(self, keep_row: int = 0):
        self.list_items.clear()
        for idx, it in enumerate(self.result_items):
            p = str(it.get("path") or "")
            is_vid = p.lower().endswith(self.VIDEO_EXTS)
            kind = "🎬 短片" if is_vid else "🖼️ 圖片"
            st = it.get("start_sec")
            t_tag = f"{int(st // 60):02d}:{st % 60:04.1f}" if st is not None else "自動切分"
            name = os.path.basename(p) if p else "(空)"
            extra = ""
            if is_vid:
                c_in = float(it.get("clip_in") or 0.0)
                c_out = it.get("clip_out")
                spd = float(it.get("speed") or 1.0)
                parts = []
                if c_in > 0.0 or c_out is not None:
                    out_s = f"{float(c_out):.1f}s" if c_out is not None else "尾"
                    parts.append(f"✂️{c_in:.1f}s~{out_s}")
                if abs(spd - 1.0) > 0.01:
                    parts.append(f"{spd:g}x")
                if parts:
                    extra = "  [" + " · ".join(parts) + "]"
            self.list_items.addItem(QListWidgetItem(f"鏡位 {idx + 1:02d}  ｜  [{t_tag}]  ｜  {kind}  {name}{extra}"))
        if self.result_items:
            self.list_items.setCurrentRow(max(0, min(keep_row, len(self.result_items) - 1)))

    def _append_from_shelf(self):
        path = self.source.currentData()
        if path and os.path.isfile(path):
            self.result_items.append({"path": path, "start_sec": None})
            self._refresh_list(len(self.result_items) - 1)

    def _add_media(self):
        from PyQt6.QtWidgets import QFileDialog
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "加入圖片或短片",
            "",
            "圖片與影片 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov *.avi *.mkv *.webm)",
        )
        for p in paths:
            if os.path.exists(p):
                self.result_items.append({"path": p, "start_sec": None})
        self._refresh_list(len(self.result_items) - 1)

    def _move_selected(self, delta: int):
        row = self.list_items.currentRow()
        nxt = row + delta
        if 0 <= row < len(self.result_items) and 0 <= nxt < len(self.result_items):
            self.result_items[row], self.result_items[nxt] = self.result_items[nxt], self.result_items[row]
            self._refresh_list(nxt)

    def _remove_selected(self):
        row = self.list_items.currentRow()
        if 0 <= row < len(self.result_items):
            self.result_items.pop(row)
            self._refresh_list(min(row, len(self.result_items) - 1))

    def _clear_all_times(self):
        for it in self.result_items:
            it["start_sec"] = None
        self._refresh_list(self.list_items.currentRow())

    def _edit_selected_time(self):
        from PyQt6.QtWidgets import QInputDialog
        from core.lyrics_ops import parse_time_str
        row = self.list_items.currentRow()
        if not (0 <= row < len(self.result_items)):
            return
        cur = self.result_items[row].get("start_sec")
        init_txt = f"{int(cur // 60):02d}:{cur % 60:04.1f}" if cur is not None else ""
        txt, ok = QInputDialog.getText(
            self,
            f"設定鏡位 {row + 1} 切入時間",
            "輸入切入時間（例如 00:45 或 45.5；留空代表自動踩副歌／重拍切分）：",
            text=init_txt,
        )
        if not ok:
            return
        s = txt.strip()
        if not s:
            self.result_items[row]["start_sec"] = None
        else:
            val = parse_time_str(s)
            if self._duration > 1.0:
                val = min(val, max(0.0, self._duration - 0.5))
            self.result_items[row]["start_sec"] = round(val, 2)
        self._refresh_list(row)

    def _edit_selected_clip_trim(self):
        from core.lyrics_ops import parse_time_str
        row = self.list_items.currentRow()
        if not (0 <= row < len(self.result_items)):
            return
        it = self.result_items[row]
        p = str(it.get("path") or "")
        if not p.lower().endswith(self.VIDEO_EXTS):
            QMessageBox.information(self, "僅適用短片", "此鏡位是靜態圖片；片段 In/Out 與播速僅適用影片分鏡。")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"✂️ 剪輯短片鏡位 {row + 1}")
        dlg.setModal(True)
        dlg.resize(420, 280)
        lay = tool_layout(dlg, "片段", "剪輯範圍與播速")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("片段起點 In (秒)："))
        ent_in = QLineEdit(f"{float(it.get('clip_in') or 0.0):.2f}")
        r1.addWidget(ent_in, 1)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("片段終點 Out (留空=結尾)："))
        ent_out = QLineEdit(f"{float(it['clip_out']):.2f}" if it.get("clip_out") is not None else "")
        r2.addWidget(ent_out, 1)
        lay.addLayout(r2)

        r3 = QHBoxLayout()
        r3.addWidget(QLabel("播放速度："))
        cb_spd = QComboBox()
        speeds = [("0.5x (慢動作)", 0.5), ("0.75x (微慢)", 0.75), ("1.0x (原速)", 1.0), ("1.25x (微快)", 1.25), ("1.5x (快動作)", 1.5), ("2.0x (雙倍速)", 2.0)]
        cur_spd = float(it.get("speed") or 1.0)
        best_i = 2
        for si, (lbl, val) in enumerate(speeds):
            cb_spd.addItem(lbl, val)
            if abs(val - cur_spd) < 0.05:
                best_i = si
        cb_spd.setCurrentIndex(best_i)
        r3.addWidget(cb_spd, 1)
        lay.addLayout(r3)

        btns = QHBoxLayout()
        b_cancel = QPushButton("取消")
        b_cancel.clicked.connect(dlg.reject)
        b_ok = QPushButton("✔ 套用剪輯")
        b_ok.setProperty("variant", "cyan")
        b_ok.clicked.connect(dlg.accept)
        btns.addWidget(b_cancel)
        btns.addStretch()
        btns.addWidget(b_ok)
        lay.addLayout(btns)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            c_in = max(0.0, parse_time_str(ent_in.text().strip()))
            out_txt = ent_out.text().strip()
            c_out = parse_time_str(out_txt) if out_txt else None
            if c_out is not None and c_out <= c_in + 0.1:
                c_out = None
            it["clip_in"] = round(c_in, 2)
            it["clip_out"] = round(c_out, 2) if c_out is not None else None
            it["speed"] = float(cb_spd.currentData() or 1.0)
            self._refresh_list(row)


class PreflightDialog(QDialog):
    """
    輸出前自動健檢對話框：
    - 列出紅字歌詞、超時／重疊、遺失素材、字幕亮背景、9:16 安全區遮擋等警告
    - 每條警告附「跳到那裡」按鈕，一鍵導回出錯處修正
    - 顯示預估輸出時間與檔案大小，並支援「先渲染 10 秒副歌試看」再決定是否跑整首
    """

    def __init__(self, report, allow_10s_preview: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle("輸出前自動健檢")
        self.setModal(True)
        self.resize(680, 510)

        self.result_action: str = "cancel"   # "proceed" | "preview10s" | "jump" | "cancel"
        self.jump_spec: Optional[Tuple[str, object]] = None

        lay = tool_layout(self, "匯出", "輸出前健檢")
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        # 1. 狀態標題列
        if report.has_errors:
            hdr_txt = f"🔴 發現 {report.error_count} 項必要錯誤（請先修正才能輸出）"
            hdr_col = "#FB7185"
        elif report.warning_count > 0:
            hdr_txt = f"⚠️ 健檢發現 {report.warning_count} 項提醒（可點「跳到那裡」修正，或直接輸出）"
            hdr_col = "#FBBF24"
        else:
            hdr_txt = "✅ 輸出前健檢全數通過！畫面、時間軸與素材狀態良好"
            hdr_col = "#34D399"

        lbl_h = QLabel(hdr_txt)
        lbl_h.setWordWrap(True)
        lbl_h.setStyleSheet(f"color: {hdr_col}; font-size: 14px; font-weight: 800;")
        lay.addWidget(lbl_h)

        # 2. 預估耗時 & 檔案大小資訊卡
        from core.preflight import format_duration_zh
        est_card = QFrame()
        est_card.setObjectName("StudioCardAlt")
        el = QGridLayout(est_card)
        el.setContentsMargins(12, 9, 12, 9)
        el.setSpacing(14)

        job_txt = " ＋ ".join(report.job_summaries) if report.job_summaries else "輸出任務"
        t_txt = f"{format_duration_zh(report.est_time_low_sec)} ～ {format_duration_zh(report.est_time_high_sec)}"
        sz_txt = f"{report.est_size_low_mb:.1f} ～ {report.est_size_high_mb:.1f} MB"

        for row, col, span, title_m, val_m, col_m in [
            (0, 0, 2, "📦 輸出內容", job_txt, "#E2E8F0"),
            (1, 0, 1, "⏱️ 預估耗時", t_txt, "#38BDF8"),
            (1, 1, 1, "💾 預估大小", sz_txt, "#34D399"),
        ]:
            box = QVBoxLayout()
            box.setSpacing(2)
            lt = QLabel(title_m)
            lt.setStyleSheet("color: #94A3B8; font-size: 10.5px;")
            lv = QLabel(val_m)
            lv.setWordWrap(True)
            lv.setStyleSheet(f"color: {col_m}; font-size: 12.5px; font-weight: 700;")
            box.addWidget(lt)
            box.addWidget(lv)
            el.addLayout(box, row, col, 1, span)
        lay.addWidget(est_card)

        # 3. 檢查結果清單（每項皆附「跳到那裡」按鈕）
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 4, 0)
        il.setSpacing(7)

        if not report.issues:
            ok_card = QFrame()
            ok_card.setObjectName("StudioCard")
            ok_l = QVBoxLayout(ok_card)
            ok_l.setContentsMargins(14, 14, 14, 14)
            l_ok = QLabel("• 沒有未匹配的紅字歌詞\n• 歌詞時間軸無超時、無重疊\n• 所有素材檔案皆可正常讀取\n• 字幕對比度與安全區檢查無異常")
            l_ok.setStyleSheet("color: #CBD5E1; font-size: 12px; line-height: 1.6;")
            ok_l.addWidget(l_ok)
            il.addWidget(ok_card)
        else:
            for iss in report.issues:
                card = QFrame()
                card.setObjectName("StudioCard")
                bdr = "#F43F5E" if iss.severity == "error" else ("#F59E0B" if iss.severity == "warning" else "#38BDF8")
                card.setStyleSheet(f"QFrame#StudioCard {{ background-color: #141926; border: 1px solid {bdr}; border-radius: 9px; }}")
                cl = QHBoxLayout(card)
                cl.setContentsMargins(12, 9, 12, 9)
                cl.setSpacing(10)

                txt_col = QVBoxLayout()
                txt_col.setSpacing(3)
                icon = "🔴" if iss.severity == "error" else ("⚠️" if iss.severity == "warning" else "ℹ️")
                lt = QLabel(f"{icon}  {iss.title}")
                lt.setStyleSheet(f"color: {'#FDA4AF' if iss.severity == 'error' else '#FDE68A'}; font-size: 12px; font-weight: 700;")
                lt.setWordWrap(True)
                ld = QLabel(iss.detail)
                ld.setStyleSheet("color: #94A3B8; font-size: 11px;")
                ld.setWordWrap(True)
                txt_col.addWidget(lt)
                txt_col.addWidget(ld)
                cl.addLayout(txt_col, 1)

                if iss.jump_action:
                    btn_j = QPushButton(iss.jump_label or "🎯 跳到那裡")
                    btn_j.setProperty("variant", "indigo")
                    btn_j.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
                    btn_j.setFixedHeight(30)
                    btn_j.clicked.connect(
                        lambda _=False, act=iss.jump_action, pay=iss.jump_payload: self._trigger_jump(act, pay)
                    )
                    cl.addWidget(btn_j, 0, Qt.AlignmentFlag.AlignVCenter)

                il.addWidget(card)

        il.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        # 4. 底部操作按鈕列
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_cancel = QPushButton("取消")
        btn_cancel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        btns.addStretch()

        go_txt = "🚀 忽略警告繼續輸出" if report.warning_count > 0 else "🚀 立即開始合成"
        btn_go = QPushButton(go_txt)
        btn_go.setProperty("variant", "primary")
        btn_go.setEnabled(not report.has_errors)
        btn_go.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_go.clicked.connect(self._trigger_proceed)
        btns.addWidget(btn_go)
        btns.setContentsMargins(18, 8, 18, 16)
        self.layout().addLayout(btns)

    def _trigger_jump(self, action: str, payload):
        self.result_action = "jump"
        self.jump_spec = (action, payload)
        self.accept()

    def _trigger_preview10s(self):
        self.result_action = "preview10s"
        self.accept()

    def _trigger_proceed(self):
        self.result_action = "proceed"
        self.accept()


class MissingLyricsDialog(QDialog):
    """
    AI 人聲補漏詞確認視窗：
    - 列出所有偵測到的漏詞或整首聽寫句（含時間區間、可編輯文字框、勾選開關）
    - 支援「▶ 試聽」即時播放該句原音核對，並可直接在列表內修正同音錯字
    - 確認後只寫入勾選的句子，並可選擇是否標記為紅字方便二次檢核
    """

    def __init__(
        self,
        candidates: List[dict],
        mode: str = "gaps",
        meta_text: str = "",
        preview_cb: Optional[Callable[[float, float], None]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("🎙️ AI 人聲辨識補漏詞 — 核對與寫入")
        self.setModal(True)
        self.resize(690, 520)

        self._candidates = list(candidates or [])
        self._preview_cb = preview_cb
        self._row_controls: List[Tuple[QCheckBox, QLineEdit, dict]] = []
        self.selected_items: List[dict] = []
        self.mark_as_review: bool = (mode != "full")

        lay = tool_layout(self, "歌詞", "辨識結果核對")
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        if mode == "full":
            title_str = f"🎙️ AI 整首聽寫完成：共辨識出 {len(self._candidates)} 句歌詞"
        elif mode == "window":
            title_str = f"🎙️ AI 局部人聲辨識完成：找到 {len(self._candidates)} 句歌詞"
        else:
            title_str = f"🎙️ AI 偵測到 {len(self._candidates)} 句可能漏掉的歌詞"

        hdr = QLabel(title_str)
        hdr.setStyleSheet("color: #38BDF8; font-size: 14px; font-weight: 800;")
        lay.addWidget(hdr)

        sub_parts = ["點「▶ 試聽」可即時播放原音核對，並可直接在輸入框內修改錯字後寫入歌詞軸。"]
        if meta_text:
            sub_parts.append(meta_text)
        lbl_sub = QLabel("  ｜  ".join(sub_parts))
        lbl_sub.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lbl_sub.setWordWrap(True)
        lay.addWidget(lbl_sub)

        # 全選 / 全不選 / 紅字待核對選項列
        bar = QHBoxLayout()
        bar.setSpacing(6)
        btn_all = QPushButton("☑ 全選")
        btn_all.setProperty("variant", "chip")
        btn_all.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_all.clicked.connect(lambda: self._set_all_checked(True))
        btn_none = QPushButton("☐ 全不選")
        btn_none.setProperty("variant", "chip")
        btn_none.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_none.clicked.connect(lambda: self._set_all_checked(False))
        bar.addWidget(btn_all)
        bar.addWidget(btn_none)
        bar.addStretch()

        self.chk_mark_review = QCheckBox("補入後先標記為紅字（方便稍後核對）")
        self.chk_mark_review.setChecked(mode != "full")
        bar.addWidget(self.chk_mark_review)
        lay.addLayout(bar)

        # 候選句捲動清單
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 6, 0)
        il.setSpacing(6)

        for idx, item in enumerate(self._candidates, start=1):
            row_card = QFrame()
            row_card.setStyleSheet(
                "QFrame { background-color: #141926; border: 1px solid #242E47; border-radius: 8px; }"
            )
            rl = QHBoxLayout(row_card)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)

            chk = QCheckBox(f"#{idx}")
            chk.setChecked(True)
            chk.setFixedWidth(48)
            chk.toggled.connect(self._update_apply_button_text)
            rl.addWidget(chk)

            s_t = float(item.get("start", 0.0))
            e_t = float(item.get("end", s_t + 1.0))
            sm, ss = int(s_t // 60), s_t % 60
            em, es = int(e_t // 60), e_t % 60
            ts_lbl = QLabel(f"{sm:02d}:{ss:05.2f} - {em:02d}:{es:05.2f}")
            ts_lbl.setFixedWidth(138)
            ts_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ts_lbl.setStyleSheet(
                "background-color: #1B2236; color: #38BDF8; border: 1px solid #2B3754; "
                "border-radius: 5px; padding: 3px 5px; font-family: Consolas; font-size: 11px; font-weight: 700;"
            )
            rl.addWidget(ts_lbl)

            ent = QLineEdit(str(item.get("text") or ""))
            ent.setFixedHeight(30)
            ent.setStyleSheet(
                "background-color: #0D111A; color: #F8FAFC; border: 1px solid #2D3852; "
                "border-radius: 6px; padding: 3px 8px; font-size: 12.5px;"
            )
            rl.addWidget(ent, 1)

            btn_play = QPushButton("▶ 試聽")
            btn_play.setProperty("variant", "indigo")
            btn_play.setFixedHeight(28)
            btn_play.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_play.setToolTip("即時播放這段原音確認歌詞內容")
            btn_play.clicked.connect(lambda _=False, a=s_t, b=e_t: self._trigger_preview(a, b))
            rl.addWidget(btn_play)

            il.addWidget(row_card)
            self._row_controls.append((chk, ent, item))

        il.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        # 底部操作列
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_cancel = QPushButton("取消")
        btn_cancel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        btns.addStretch()

        self.btn_apply = QPushButton("")
        self.btn_apply.setProperty("variant", "cyan")
        self.btn_apply.setMinimumHeight(34)
        self.btn_apply.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_apply.clicked.connect(self._apply_selection)
        btns.addWidget(self.btn_apply)
        lay.addLayout(btns)

        self._update_apply_button_text()

    def _set_all_checked(self, state: bool):
        for chk, _, _ in self._row_controls:
            chk.setChecked(state)
        self._update_apply_button_text()

    def _update_apply_button_text(self):
        cnt = sum(1 for chk, _, _ in self._row_controls if chk.isChecked())
        self.btn_apply.setText(f"✨ 寫入已勾選的 {cnt} 句歌詞")
        self.btn_apply.setEnabled(cnt > 0)

    def _trigger_preview(self, s_t: float, e_t: float):
        if self._preview_cb is not None:
            try:
                self._preview_cb(s_t, e_t)
            except Exception:
                pass

    def _apply_selection(self):
        chosen: List[dict] = []
        for chk, ent, orig in self._row_controls:
            if not chk.isChecked():
                continue
            txt = ent.text().strip()
            if not txt:
                continue
            updated = dict(orig)
            updated["text"] = txt
            chosen.append(updated)
        self.selected_items = chosen
        self.mark_as_review = self.chk_mark_review.isChecked()
        self.accept()





class ProjectManagerDialog(QDialog):
    """多歌曲專案管理視窗：將目前歌曲存為獨立專案、隨時切換回頭微調，或一鍵加入批次佇列。"""

    def __init__(
        self,
        library,
        current_title: str = "",
        on_save_current: Optional[Callable[[str], Optional[Dict]]] = None,
        on_load_project: Optional[Callable[[Dict], None]] = None,
        on_enqueue_project: Optional[Callable[[Dict], None]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("📁 多歌曲專案庫 — Dreamer Studio Pro")
        self.resize(680, 440)
        self._library = library
        self._on_save_current = on_save_current
        self._on_load_project = on_load_project
        self._on_enqueue_project = on_enqueue_project
        self._items: List[Dict] = []

        lay = tool_layout(self, "專案", "歌曲專案庫")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.ent_name = QLineEdit(current_title or "")
        self.ent_name.setPlaceholderText("輸入專案名稱（預設取歌名）")
        self.ent_name.setFixedHeight(32)
        top.addWidget(self.ent_name, 1)

        btn_save = QPushButton("💾 將目前歌曲存為專案")
        btn_save.setProperty("variant", "primary")
        btn_save.setFixedHeight(32)
        btn_save.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_save.clicked.connect(self._do_save)
        top.addWidget(btn_save)
        lay.addLayout(top)

        self.list_w = QListWidget()
        self.list_w.setStyleSheet(
            "QListWidget { background-color: #0B0F18; border: 1px solid #222B42; border-radius: 8px; padding: 6px; }"
            "QListWidget::item { padding: 8px; border-radius: 6px; color: #E2E8F0; }"
            "QListWidget::item:selected { background-color: #1E293B; color: #38BDF8; }"
        )
        self.list_w.itemDoubleClicked.connect(lambda _it: self._do_load())
        lay.addWidget(self.list_w, 1)

        self.lbl_info = QLabel("提示：雙擊專案即可載入；可將多個專案加入「批次佇列」一次渲染。")
        self.lbl_info.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(self.lbl_info)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_load = QPushButton("📂 載入選中專案")
        btn_load.setProperty("variant", "cyan")
        btn_load.setFixedHeight(32)
        btn_load.clicked.connect(self._do_load)
        btns.addWidget(btn_load)

        btn_enq = QPushButton("📦 加入批次佇列")
        btn_enq.setProperty("variant", "teal")
        btn_enq.setFixedHeight(32)
        btn_enq.clicked.connect(self._do_enqueue)
        btns.addWidget(btn_enq)

        btn_del = QPushButton("🗑 刪除")
        btn_del.setProperty("variant", "danger")
        btn_del.setFixedHeight(32)
        btn_del.clicked.connect(self._do_delete)
        btns.addWidget(btn_del)

        btns.addStretch()
        btn_close = QPushButton("關閉")
        btn_close.setProperty("variant", "ghost")
        btn_close.setFixedHeight(32)
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        lay.addLayout(btns)

        self._refresh()

    def _refresh(self):
        self._items = self._library.list_projects()
        self.list_w.clear()
        for it in self._items:
            aud = os.path.basename(it["audio_path"]) if it.get("audio_path") else "未選音訊"
            row_txt = f"🎵 {it['name']}   ·   {aud}   ·   {it['lyric_count']} 句   ·   {it['updated_at']}"
            self.list_w.addItem(row_txt)

    def _selected_item(self) -> Optional[Dict]:
        row = self.list_w.currentRow()
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def _do_save(self):
        if self._on_save_current is None:
            return
        name = self.ent_name.text().strip() or "未命名歌曲專案"
        res = self._on_save_current(name)
        if res:
            self._refresh()
            self.lbl_info.setText(f"✅ 已儲存專案：{res['name']}")

    def _do_load(self):
        it = self._selected_item()
        if not it or self._on_load_project is None:
            return
        doc = self._library.load_project(it["id"])
        if doc:
            self._on_load_project(doc)
            self.accept()

    def _do_enqueue(self):
        it = self._selected_item()
        if not it or self._on_enqueue_project is None:
            return
        doc = self._library.load_project(it["id"])
        if doc:
            self._on_enqueue_project(doc)
            self.lbl_info.setText(f"📦 已加入批次佇列：{it['name']}")

    def _do_delete(self):
        it = self._selected_item()
        if not it:
            return
        if self._library.delete_project(it["id"]):
            self._refresh()
            self.lbl_info.setText(f"🗑 已刪除專案：{it['name']}")


class BatchQueueDialog(QDialog):
    """多曲批次佇列渲染視窗：一次排入多首 MV / 9:16 短片，一鍵依序自動算完。"""

    _progSig = pyqtSignal(int, float, str)
    _doneSig = pyqtSignal(dict)

    def __init__(
        self,
        queue,
        render_fn: Callable,
        on_add_current: Optional[Callable[[], Optional[Dict]]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("📦 批次佇列渲染 — Dreamer Studio Pro")
        self.resize(700, 460)
        self._queue = queue
        self._render_fn = render_fn
        self._on_add_current = on_add_current
        self._cancel_ev = threading.Event()
        self._running = False

        self._progSig.connect(self._on_prog)
        self._doneSig.connect(self._on_done)

        lay = tool_layout(self, "匯出", "批次渲染佇列")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.btn_add_cur = QPushButton("➕ 加入目前工作區歌曲")
        self.btn_add_cur.setProperty("variant", "cyan")
        self.btn_add_cur.setFixedHeight(32)
        self.btn_add_cur.clicked.connect(self._add_current)
        top.addWidget(self.btn_add_cur)

        self.btn_rm = QPushButton("🗑 移除選中")
        self.btn_rm.setProperty("variant", "ghost")
        self.btn_rm.setFixedHeight(32)
        self.btn_rm.clicked.connect(self._remove_selected)
        top.addWidget(self.btn_rm)

        self.btn_clear_done = QPushButton("🧹 清除已完成")
        self.btn_clear_done.setProperty("variant", "ghost")
        self.btn_clear_done.setFixedHeight(32)
        self.btn_clear_done.clicked.connect(self._clear_done)
        top.addWidget(self.btn_clear_done)
        top.addStretch()
        lay.addLayout(top)

        self.list_w = QListWidget()
        self.list_w.setStyleSheet(
            "QListWidget { background-color: #0B0F18; border: 1px solid #222B42; border-radius: 8px; padding: 6px; }"
            "QListWidget::item { padding: 8px; border-radius: 6px; color: #E2E8F0; }"
            "QListWidget::item:selected { background-color: #1E293B; color: #38BDF8; }"
        )
        lay.addWidget(self.list_w, 1)

        self.summary = QLabel()
        self.summary.setStyleSheet("color:#CFC6FF; font-weight:600;")
        lay.addWidget(self.summary)
        self.pbar = QProgressBar()
        self.pbar.setRange(0, 1000)
        self.pbar.setValue(0)
        self.pbar.setTextVisible(False)
        self.pbar.setFixedHeight(8)
        lay.addWidget(self.pbar)

        self.lbl_status = QLabel("就緒 — 可加入多首歌曲後一鍵開始依序渲染。")
        self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        bot = QHBoxLayout()
        bot.setSpacing(8)
        self.btn_run = QPushButton("🚀 開始批次渲染全部")
        self.btn_run.setProperty("variant", "primary")
        self.btn_run.setFixedHeight(34)
        self.btn_run.clicked.connect(self._start_batch)
        bot.addWidget(self.btn_run, 1)

        self.btn_cancel = QPushButton("⏹ 取消")
        self.btn_cancel.setProperty("variant", "danger")
        self.btn_cancel.setFixedHeight(34)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_batch)
        bot.addWidget(self.btn_cancel)

        self.btn_close = QPushButton("關閉")
        self.btn_close.setProperty("variant", "ghost")
        self.btn_close.setFixedHeight(34)
        self.btn_close.clicked.connect(self.accept)
        bot.addWidget(self.btn_close)
        lay.addLayout(bot)

        self._refresh()

    def _format_job_row(self, j: dict) -> str:
        icon_map = {
            "pending": "⏳ 等待",
            "running": "⚡ 渲染中",
            "done": "✅ 完成",
            "error": "❌ 失敗",
            "cancelled": "⏹ 已取消",
        }
        st = icon_map.get(j.get("status", "pending"), "⏳")
        shorts = len(j["short_jobs"])
        dual = f"（主片+9:16 ×{shorts}）" if shorts > 1 else "（主片+9:16）" if shorts else "（主片）"
        err = f" — {j['error'][:40]}" if j.get("error") else ""
        return f"{st}  |  {j['title']} {dual}  →  {os.path.basename(j['output_path'])}{err}"

    def _update_summary(self):
        jobs = self._queue.jobs
        waiting = sum(j["status"] in ("pending", "cancelled") for j in jobs)
        failed = sum(j["status"] == "error" for j in jobs)
        done = sum(j["status"] == "done" for j in jobs)
        self.summary.setText(f"共 {len(jobs)} 首    ·    待處理 {waiting}    ·    完成 {done}    ·    失敗 {failed}")
        self.btn_clear_done.setEnabled(not self._running and any(j["status"] in ("done","cancelled") for j in jobs))
        self.btn_run.setEnabled(not self._running and bool(waiting + failed))
        self.btn_run.setText("重試失敗任務" if failed and not waiting else "開始渲染未完成項目")

    @staticmethod
    def _job_tip(job):
        return "\n".join(filter(None, [job.get("output_path"), *(sj["output_path"] for sj in job["short_jobs"]), job.get("error")]))

    def _refresh(self):
        self._update_summary()
        self.list_w.clear()
        for j in self._queue.jobs:
            self.list_w.addItem(self._format_job_row(j))
            self.list_w.item(self.list_w.count()-1).setToolTip(self._job_tip(j))

    def _refresh_in_place(self):
        if self.list_w.count() != len(self._queue.jobs):
            self._refresh()
            return
        for idx, j in enumerate(self._queue.jobs):
            item = self.list_w.item(idx)
            if item is not None:
                txt = self._format_job_row(j)
                if item.text() != txt:
                    item.setText(txt)
                    item.setToolTip(self._job_tip(j))
                    self._update_summary()

    def _add_current(self):
        if self._on_add_current is not None:
            added = self._on_add_current()
            if added:
                self._refresh()
                self.lbl_status.setText(f"➕ 已加入佇列：{added['title']}")

    def _remove_selected(self):
        if self._running:
            return
        row = self.list_w.currentRow()
        if self._queue.remove_job(row):
            self._refresh()

    def _clear_done(self):
        if self._running:
            return
        self._queue.clear_completed()
        self._refresh()

    def _start_batch(self):
        if self._running or not self._queue.jobs:
            return
        destinations = set()
        for job in self._queue.jobs:
            for filename in (job.get("output_path"), *(sj["output_path"] for sj in job["short_jobs"])):
                if not filename:
                    continue
                key = os.path.normcase(os.path.abspath(filename))
                if key in destinations:
                    self.lbl_status.setText(f"輸出檔名重複，請移除重複任務或另選輸出位置：{filename}")
                    return
                destinations.add(key)
        self._running = True
        self._batch_started = time.monotonic()
        self.btn_clear_done.setEnabled(False)
        self._cancel_ev.clear()
        self.btn_run.setEnabled(False)
        self.btn_add_cur.setEnabled(False)
        self.btn_rm.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.btn_close.setEnabled(False)
        self.pbar.setValue(0)

        def _worker():
            try:
                res = self._queue.run_all(
                    self._render_fn,
                    cancel_event=self._cancel_ev,
                    progress_cb=lambda j_i, tot, ov, msg: self._progSig.emit(j_i, ov, msg),
                )
            except Exception as exc:
                res = {
                    "done": 0,
                    "failed": len(self._queue.jobs),
                    "cancelled": False,
                    "error": str(exc),
                }
            try:
                self._doneSig.emit(res)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _cancel_batch(self):
        self._cancel_ev.set()
        self.lbl_status.setText("⏹ 正在中止批次渲染...")

    def _on_prog(self, _j_i: int, overall_pct: float, msg: str):
        self.pbar.setValue(int(max(0.0, min(100.0, overall_pct)) * 10))
        elapsed = time.monotonic() - self._batch_started
        timing = f"{overall_pct:.1f}%"
        if 2 <= overall_pct < 100 and elapsed >= 3:
            remaining = round(elapsed * (100 - overall_pct) / overall_pct)
            timing += f" · 預估剩餘 {remaining//60:02d}:{remaining%60:02d}"
        self.lbl_status.setText(f"{timing}    {msg}")
        self._refresh_in_place()

    def _on_done(self, res: dict):
        self._running = False
        self.btn_run.setEnabled(True)
        self.btn_add_cur.setEnabled(True)
        self.btn_rm.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_close.setEnabled(True)
        self._refresh()
        if res.get("error"):
            self.lbl_status.setText(f"❌ 批次渲染異常中止：{res.get('error')}")
        elif res.get("cancelled"):
            self.lbl_status.setText(f"⏹ 批次渲染已中止（已完成 {res.get('done', 0)} 首）")
        else:
            self.pbar.setValue(1000)
            self.lbl_status.setText(f"🎉 批次渲染結束：成功 {res.get('done', 0)} 首、失敗 {res.get('failed', 0)} 首！")

    def accept(self):
        if self._running:
            self.lbl_status.setText("⚠️ 批次渲染進行中，請先按「⏹ 取消」等待中止後再關閉視窗。")
            return
        super().accept()

    def reject(self):
        if self._running:
            self.lbl_status.setText("⚠️ 批次渲染進行中，請先按「⏹ 取消」等待中止後再關閉視窗。")
            return
        super().reject()

    def closeEvent(self, event):
        if self._running:
            self.lbl_status.setText("⚠️ 批次渲染進行中，請先按「⏹ 取消」等待中止後再關閉視窗。")
            event.ignore()
            return
        super().closeEvent(event)


class WordTimingEditorDialog(QDialog):
    """卡拉 OK 逐字時間軸微調視窗：精準調整單字起迄秒數（0.01s 精度）並支援即時試聽該句。"""

    def __init__(
        self,
        aligned_lines: List[Dict],
        preview_cb: Optional[Callable[[float, float], None]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("🔤 卡拉 OK 逐字時間軸微調 — Dreamer Studio Pro")
        self.resize(640, 480)
        self._lines = [
            {
                "start": float(it.get("start", 0.0)),
                "end": float(it.get("end", 0.0)),
                "text": str(it.get("text") or ""),
                "words": [dict(w) for w in (it.get("words") or [])],
            }
            for it in (aligned_lines or [])
            if it.get("words")
        ]
        self._preview_cb = preview_cb
        self._spin_rows: List[Tuple[int, QDoubleSpinBox, QDoubleSpinBox]] = []
        self.updated_lines: Optional[List[Dict]] = None

        lay = tool_layout(self, "歌詞", "逐字時間微調")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        lbl = QLabel("選擇歌詞句")
        lbl.setStyleSheet("color: #CBD5E1; font-weight: 700;")
        top.addWidget(lbl)

        self.cb_line = QComboBox()
        for i, ln in enumerate(self._lines):
            self.cb_line.addItem(f"#{i + 1} [{ln['start']:.2f}s] {ln['text'][:32]}")
        self.cb_line.currentIndexChanged.connect(self._load_line_words)
        top.addWidget(self.cb_line, 1)

        btn_play = QPushButton("▶ 試聽此句")
        btn_play.setProperty("variant", "cyan")
        btn_play.setFixedHeight(30)
        btn_play.clicked.connect(self._audition_line)
        top.addWidget(btn_play)
        lay.addLayout(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_body = QWidget()
        self.words_lay = QGridLayout(self.scroll_body)
        self.words_lay.setSpacing(6)
        self.scroll.setWidget(self.scroll_body)
        lay.addWidget(self.scroll, 1)

        bot = QHBoxLayout()
        bot.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setProperty("variant", "ghost")
        btn_cancel.setFixedHeight(32)
        btn_cancel.clicked.connect(self.reject)
        bot.addWidget(btn_cancel)

        btn_ok = QPushButton("✅ 套用逐字微調")
        btn_ok.setProperty("variant", "primary")
        btn_ok.setFixedHeight(32)
        btn_ok.clicked.connect(self._apply_and_close)
        bot.addWidget(btn_ok)
        lay.addLayout(bot)

        self._cur_idx = -1
        if self._lines:
            self._load_line_words(0)

    def _save_current_spins(self):
        if not (0 <= self._cur_idx < len(self._lines)):
            return
        words = self._lines[self._cur_idx]["words"]
        for w_i, sp_s, sp_e in self._spin_rows:
            if 0 <= w_i < len(words):
                s_val = round(float(sp_s.value()), 3)
                e_val = round(max(s_val + 0.02, float(sp_e.value())), 3)
                words[w_i]["start"] = s_val
                words[w_i]["end"] = e_val

    def _load_line_words(self, idx: int):
        self._save_current_spins()
        self._cur_idx = idx
        self._spin_rows.clear()
        while self.words_lay.count():
            item = self.words_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not (0 <= idx < len(self._lines)):
            return
        for c, hdr in enumerate(("字詞", "開始 (秒)", "結束 (秒)")):
            lb = QLabel(hdr)
            lb.setStyleSheet("color: #94A3B8; font-weight: 700; font-size: 11px;")
            self.words_lay.addWidget(lb, 0, c)

        for r, w in enumerate(self._lines[idx]["words"], start=1):
            lw = QLabel(str(w.get("word") or ""))
            lw.setStyleSheet("color: #F8FAFC; font-weight: 700; font-size: 13px;")
            sp_s = QDoubleSpinBox()
            sp_s.setRange(0.0, 7200.0)
            sp_s.setDecimals(2)
            sp_s.setSingleStep(0.05)
            sp_s.setValue(float(w.get("start", 0.0)))
            sp_e = QDoubleSpinBox()
            sp_e.setRange(0.0, 7200.0)
            sp_e.setDecimals(2)
            sp_e.setSingleStep(0.05)
            sp_e.setValue(float(w.get("end", 0.0)))
            self.words_lay.addWidget(lw, r, 0)
            self.words_lay.addWidget(sp_s, r, 1)
            self.words_lay.addWidget(sp_e, r, 2)
            self._spin_rows.append((r - 1, sp_s, sp_e))

    def _audition_line(self):
        self._save_current_spins()
        if 0 <= self._cur_idx < len(self._lines) and self._preview_cb is not None:
            ln = self._lines[self._cur_idx]
            self._preview_cb(ln["start"], ln["end"])

    def _apply_and_close(self):
        self._save_current_spins()
        self.updated_lines = self._lines
        self.accept()



class LocalTranslateDialog(QDialog):
    """
    100% 本機免費防跑版歌詞翻譯視窗（直連 Ollama / LM Studio 或任何 OpenAI 相容端點）：
      - 時間軸與文字分離，僅以 ID 陣列批次翻譯＋前後只讀上下文
      - 嚴格 ID 校驗＋對半拆批重試，零時間軸錯位
    """

    _statusSig = pyqtSignal(str, str)
    _modelsSig = pyqtSignal(bool, str, list)
    _doneSig = pyqtSignal(str, int)
    _errSig = pyqtSignal(str)

    def __init__(
        self,
        *,
        song_title: str = "",
        raw_lyrics: str = "",
        initial_base_url: str = "http://localhost:11434/v1",
        initial_model: str = "qwen2.5:7b",
        initial_lang: str = "繁體中文（台灣慣用語）",
        initial_bilingual: bool = True,
        on_apply_lyrics: Optional[Callable[[str, str], None]] = None,
        on_prefs_changed: Optional[Callable[[str, str, str, bool], None]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("🌐 本機免費雙語翻譯（Ollama / LM Studio）")
        self.setModal(True)
        self.resize(680, 520)

        import threading
        from core.local_translator import LOCAL_ENDPOINT_PRESETS, TARGET_LANGUAGES

        self._threading = threading
        self._song_title = song_title or ""
        self._raw_lyrics = raw_lyrics or ""
        self._on_apply_lyrics = on_apply_lyrics
        self._on_prefs_changed = on_prefs_changed
        self._pending_text: str = ""
        self._pending_count: int = 0

        self._statusSig.connect(self._set_status)
        self._modelsSig.connect(self._on_models_loaded)
        self._doneSig.connect(self._on_translate_done)
        self._errSig.connect(self._on_translate_error)

        lay = tool_layout(self, "歌詞", "本機雙語翻譯")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(9)

        hdr = QLabel("100% 免費離線翻譯：直連本機 Ollama / LM Studio（滑動視窗＋ID 防跑版＋自動對半重試）")
        hdr.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
        lay.addWidget(hdr)

        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.cb_preset = QComboBox()
        self.cb_preset.addItems(list(LOCAL_ENDPOINT_PRESETS.keys()))
        init_url = (initial_base_url or "http://localhost:11434/v1").strip()
        self.ent_base_url = QLineEdit(init_url)
        self.ent_base_url.setFixedHeight(30)
        for p_lbl, p_url in LOCAL_ENDPOINT_PRESETS.items():
            if p_url and p_url.rstrip("/") == init_url.rstrip("/"):
                self.cb_preset.setCurrentText(p_lbl)
                break
        else:
            if init_url:
                self.cb_preset.setCurrentText("自訂 OpenAI 相容端點")
        self.cb_preset.currentTextChanged.connect(
            lambda k: self.ent_base_url.setText(LOCAL_ENDPOINT_PRESETS.get(k, "") or self.ent_base_url.text())
        )
        self.btn_detect = QPushButton("🔍 偵測本機模型")
        self.btn_detect.setProperty("variant", "cyan")
        self.btn_detect.setFixedHeight(30)
        self.btn_detect.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_detect.clicked.connect(self._start_detect_models)
        r1.addWidget(self.cb_preset)
        r1.addWidget(self.ent_base_url, 1)
        r1.addWidget(self.btn_detect)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.cb_model = QComboBox()
        self.cb_model.setEditable(True)
        default_models = ["qwen2.5:7b", "gemma3:4b", "llama3.1:8b"]
        init_mdl = (initial_model or "").strip()
        if init_mdl and init_mdl not in default_models:
            default_models.insert(0, init_mdl)
        self.cb_model.addItems(default_models)
        if init_mdl:
            self.cb_model.setCurrentText(init_mdl)
        self.cb_model.setFixedHeight(30)
        self.cb_target_lang = QComboBox()
        self.cb_target_lang.addItems(list(TARGET_LANGUAGES.keys()))
        if initial_lang and self.cb_target_lang.findText(initial_lang) >= 0:
            self.cb_target_lang.setCurrentText(initial_lang)
        self.cb_target_lang.setFixedHeight(30)
        self.chk_bilingual = QCheckBox("雙語對照（原文 || 譯文）")
        self.chk_bilingual.setChecked(bool(initial_bilingual))
        self.chk_bilingual.setStyleSheet("color: #E2E8F0; font-size: 12px;")
        r2.addWidget(QLabel("模型"))
        r2.addWidget(self.cb_model, 1)
        r2.addWidget(QLabel("目標語言"))
        r2.addWidget(self.cb_target_lang, 1)
        r2.addWidget(self.chk_bilingual)
        lay.addLayout(r2)

        self.txt_preview = QPlainTextEdit()
        self.txt_preview.setPlaceholderText("點擊下方「開始本機免費翻譯」後，譯文預覽（保留所有時間軸）會顯示在這裡...")
        self.txt_preview.setStyleSheet(
            "background-color: #0B0F18; color: #E2E8F0; border: 1px solid #222B42; border-radius: 8px; padding: 10px; font-size: 12px;"
        )
        lay.addWidget(self.txt_preview, 1)

        self.lbl_status = QLabel("就緒：請確認本機 Ollama 或 LM Studio 已啟動")
        self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_run = QPushButton("🚀 開始本機免費翻譯")
        self.btn_run.setProperty("variant", "cyan")
        self.btn_run.setFixedHeight(34)
        self.btn_run.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_run.clicked.connect(self._start_translate)

        self.btn_apply = QPushButton("✅ 套用至歌詞框")
        self.btn_apply.setProperty("variant", "teal")
        self.btn_apply.setFixedHeight(34)
        self.btn_apply.setEnabled(False)
        self.btn_apply.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_apply.clicked.connect(self._apply_result)

        btn_close = QPushButton("關閉")
        btn_close.setFixedHeight(34)
        btn_close.clicked.connect(self.reject)

        btn_row.addWidget(self.btn_run, 1)
        btn_row.addWidget(self.btn_apply, 1)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

    def _set_status(self, msg: str, color: str = "#94A3B8"):
        self.lbl_status.setText(msg)
        self.lbl_status.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _set_busy(self, busy: bool):
        self.btn_detect.setEnabled(not busy)
        self.btn_run.setEnabled(not busy)

    def _start_detect_models(self):
        from core.local_translator import test_local_connection
        url = self.ent_base_url.text().strip()
        self._set_busy(True)
        self._set_status("🔍 正在偵測本機端點模型...", "#38BDF8")

        def _worker():
            ok, msg, models = test_local_connection(url)
            if not getattr(self, "_closed", False):
                try:
                    self._modelsSig.emit(ok, msg, models)
                except RuntimeError:
                    pass

        self._threading.Thread(target=_worker, daemon=True).start()

    def _on_models_loaded(self, ok: bool, msg: str, models: list):
        self._set_busy(False)
        if ok and models:
            cur = self.cb_model.currentText().strip()
            self.cb_model.clear()
            self.cb_model.addItems(models)
            if cur in models:
                self.cb_model.setCurrentText(cur)
        self._set_status(f"✅ {msg}" if ok else f"⚠️ {msg}", "#34D399" if ok else "#FBBF24")

    def _emit_prefs(self):
        if self._on_prefs_changed is not None:
            self._on_prefs_changed(
                self.ent_base_url.text().strip(),
                self.cb_model.currentText().strip(),
                self.cb_target_lang.currentText(),
                self.chk_bilingual.isChecked(),
            )

    def _start_translate(self):
        from core.local_translator import translate_lyrics_text
        self._emit_prefs()
        if not self._raw_lyrics.strip():
            self._set_status("⚠️ 歌詞編輯框目前是空的，請先輸入或對齊歌詞", "#FBBF24")
            return
        url = self.ent_base_url.text().strip()
        mdl = self.cb_model.currentText().strip()
        lang = self.cb_target_lang.currentText()
        bilingual = self.chk_bilingual.isChecked()
        self._set_busy(True)
        self.btn_apply.setEnabled(False)
        self._set_status("🌐 正在啟動本機防跑版翻譯...", "#38BDF8")

        def _worker():
            try:
                def _prog(m):
                    if not getattr(self, "_closed", False):
                        try:
                            self._statusSig.emit(m, "#38BDF8")
                        except RuntimeError:
                            pass

                out_txt, cnt = translate_lyrics_text(
                    self._raw_lyrics,
                    target_lang_label=lang,
                    bilingual=bilingual,
                    base_url=url,
                    model=mdl,
                    song_title=self._song_title,
                    progress_callback=_prog,
                )
                if not getattr(self, "_closed", False):
                    try:
                        self._doneSig.emit(out_txt, cnt)
                    except RuntimeError:
                        pass
            except Exception as exc:
                if not getattr(self, "_closed", False):
                    try:
                        self._errSig.emit(str(exc))
                    except RuntimeError:
                        pass

        self._threading.Thread(target=_worker, daemon=True).start()

    def done(self, r):
        self._closed = True
        super().done(r)

    def _on_translate_done(self, out_txt: str, cnt: int):
        self._set_busy(False)
        self._pending_text = out_txt
        self._pending_count = cnt
        self.txt_preview.setPlainText(out_txt)
        self.btn_apply.setEnabled(bool(out_txt.strip()))
        self._set_status(f"✅ 本機免費翻譯完成（共 {cnt} 句，時間軸 100% 保留），請確認後點「套用至歌詞框」", "#34D399")

    def _on_translate_error(self, err_msg: str):
        self._set_busy(False)
        self._set_status(f"❌ 翻譯失敗：{err_msg}", "#FB7185")

    def _apply_result(self):
        self._emit_prefs()
        if self._pending_text and self._on_apply_lyrics is not None:
            self._on_apply_lyrics(self._pending_text, f"本機免費翻譯（{self._pending_count} 句）")
            self.accept()

    def reject(self):
        self._emit_prefs()
        super().reject()


# ==================== YouTube 上架文案與大字縮圖套件對話框（100% 免費離線） ====================
class YouTubePublishDialog(QDialog):
    """一鍵產出 YouTube 標題、時間軸章節簡介、SEO 標籤、Shorts 文案與大字縮圖（純離線或直連本機 Ollama）。"""

    _doneSig = pyqtSignal(dict)

    def __init__(
        self,
        song_title: str,
        lyrics_text: str,
        visual_path: str,
        output_dir: str,
        color_key: str,
        custom_font_path: str = "",
        duration: float = 0.0,
        short_range: Optional[Tuple[float, float]] = None,
        ollama_url: str = "http://localhost:11434/v1",
        ollama_model: str = "qwen2.5:7b",
        parent: Optional[QWidget] = None,
        short_visual_path: str = "",
        make_short_cover: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle("YouTube 上架文案與大字縮圖套件（100% 本機免費）")
        self.resize(760, 620)
        self._song_title = (song_title or "原創音樂作品").strip()
        self._lyrics_text = lyrics_text or ""
        self._visual_path = visual_path or ""
        self._short_visual_path = short_visual_path or self._visual_path
        self._make_short_cover = bool(make_short_cover)
        self._output_dir = output_dir or os.getcwd()
        self._color_key = color_key or "cyber_blue_pink"
        self._custom_font_path = custom_font_path or ""
        self._duration = float(duration or 0.0)
        self._short_range = short_range
        self._ollama_url = ollama_url
        self._ollama_model = ollama_model

        lay = tool_layout(self, "匯出", "YouTube 文案與縮圖")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QLabel("📺 YouTube 上架大禮包 — 零雲端費用、本機離線產出")
        hdr.setStyleSheet("color: #F8FAFC; font-size: 14px; font-weight: 800;")
        lay.addWidget(hdr)

        # 大字縮圖排版設定列
        th_card, th_lay = make_card(
            "高點擊率大字縮圖產生器（16:9 ＋ 9:16 Shorts 封面）" if self._make_short_cover else "高點擊率 1280×720 大字縮圖產生器"
        )
        th_row = QHBoxLayout()
        th_row.setSpacing(8)
        self.cb_thumb_style = QComboBox()
        self.cb_thumb_style.addItems([
            "爆款超大撞色底字 (bold_bottom)",
            "居中電影大字 (center)",
            "左側雜誌排版 (left_cinema)",
        ])
        self.ent_thumb_badge = QLineEdit("4K 60FPS")
        self.ent_thumb_badge.setPlaceholderText("右上角標（留空不顯示）")
        self.ent_thumb_badge.setFixedWidth(130)
        btn_gen_thumb = QPushButton("一鍵產生大字縮圖")
        btn_gen_thumb.setProperty("variant", "primary")
        btn_gen_thumb.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_gen_thumb.clicked.connect(self._generate_thumb)
        th_row.addWidget(QLabel("版型"))
        th_row.addWidget(self.cb_thumb_style, 1)
        th_row.addWidget(QLabel("角標"))
        th_row.addWidget(self.ent_thumb_badge)
        th_row.addWidget(btn_gen_thumb)
        th_lay.addLayout(th_row)
        lay.addWidget(th_card)

        # 文案產出模式列
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        btn_offline = QPushButton("⚡ 離線模板秒生")
        btn_offline.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_offline.clicked.connect(self._run_offline)
        self.btn_ollama = QPushButton("✨ 用本機 AI 潤飾（自動偵測 LM Studio / Ollama）")
        self.btn_ollama.setProperty("variant", "cyan")
        self.btn_ollama.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_ollama.clicked.connect(self._run_ollama)
        top_row.addWidget(btn_offline)
        top_row.addWidget(self.btn_ollama)
        top_row.addStretch()
        lay.addLayout(top_row)

        # 標題 / 簡介 / 標籤 / Shorts 分頁檢視
        tabs = QTabWidget()
        self.txt_title = QPlainTextEdit()
        self.txt_title.setMaximumHeight(90)
        self.txt_desc = QPlainTextEdit()
        self.txt_tags = QPlainTextEdit()
        self.txt_shorts = QPlainTextEdit()

        w_meta = QWidget()
        wm_lay = QVBoxLayout(w_meta)
        wm_lay.setContentsMargins(8, 8, 8, 8)
        wm_lay.setSpacing(6)
        wm_lay.addWidget(QLabel("建議標題"))
        wm_lay.addWidget(self.txt_title)
        wm_lay.addWidget(QLabel("完整簡介（含自動時間軸章節＋歌詞）"))
        wm_lay.addWidget(self.txt_desc, 1)
        tabs.addTab(w_meta, "標題與簡介")

        w_tags = QWidget()
        wt_lay = QVBoxLayout(w_tags)
        wt_lay.setContentsMargins(8, 8, 8, 8)
        wt_lay.setSpacing(6)
        wt_lay.addWidget(QLabel("SEO 標籤（可直接整串貼進 YouTube 標籤欄）"))
        wt_lay.addWidget(self.txt_tags, 1)
        wt_lay.addWidget(QLabel("9:16 Shorts 搭配文案"))
        wt_lay.addWidget(self.txt_shorts, 1)
        tabs.addTab(w_tags, "標籤與 Shorts 文案")
        lay.addWidget(tabs, 1)

        self.lbl_status = QLabel("已自動載入離線模板，點擊下方按鈕即可複製或產生大字縮圖。")
        self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(self.lbl_status)

        bot = QHBoxLayout()
        bot.setSpacing(8)
        for lbl, getter in [
            ("複製標題", lambda: self.txt_title.toPlainText()),
            ("複製完整簡介", lambda: self.txt_desc.toPlainText()),
            ("複製標籤", lambda: self.txt_tags.toPlainText()),
            ("複製 Shorts 文案", lambda: self.txt_shorts.toPlainText()),
        ]:
            b = QPushButton(lbl)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.clicked.connect(lambda _=False, g=getter, name=lbl: self._copy_text(g(), name))
            bot.addWidget(b)
        bot.addStretch()
        btn_close = QPushButton("關閉")
        btn_close.clicked.connect(self.accept)
        bot.addWidget(btn_close)
        lay.addLayout(bot)

        self._doneSig.connect(self._apply_kit)
        self._run_offline()

    def _copy_text(self, text: str, label: str):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text or "")
            self.lbl_status.setText(f"✅ 已{label}到剪貼簿！")
            self.lbl_status.setStyleSheet("color: #34D399; font-size: 11px;")

    def _run_offline(self):
        from core.youtube_kit import build_offline_youtube_kit
        kit = build_offline_youtube_kit(
            self._song_title, self._lyrics_text, duration=self._duration, short_range=self._short_range
        )
        self._apply_kit(kit)

    def _run_ollama(self):
        from core.youtube_kit import generate_youtube_kit_with_ollama
        self.btn_ollama.setEnabled(False)
        self.lbl_status.setText(f"⏳ 正在呼叫本機 Ollama ({self._ollama_model}) 潤飾標題與簡介...")
        self.lbl_status.setStyleSheet("color: #38BDF8; font-size: 11px;")

        def _work():
            kit = generate_youtube_kit_with_ollama(
                song_title=self._song_title,
                lyrics_text=self._lyrics_text,
                base_url=self._ollama_url,
                model=self._ollama_model,
                duration=self._duration,
                short_range=self._short_range,
            )
            if not getattr(self, "_closed", False):
                try:
                    self._doneSig.emit(kit)
                except RuntimeError:
                    pass

        threading.Thread(target=_work, daemon=True).start()

    def done(self, r):
        self._closed = True
        super().done(r)

    def _apply_kit(self, kit: dict):
        self.btn_ollama.setEnabled(True)
        self.txt_title.setPlainText(kit.get("title", ""))
        self.txt_desc.setPlainText(kit.get("description", ""))
        self.txt_tags.setPlainText(kit.get("tags", ""))
        self.txt_shorts.setPlainText(kit.get("shorts_caption", ""))
        mode = str(kit.get("mode", "offline"))
        if mode.startswith("ollama:"):
            self.lbl_status.setText(f"✅ 已由本機 {mode} 完成潤飾並合併精準時間軸章節！")
            self.lbl_status.setStyleSheet("color: #34D399; font-size: 11px;")
        elif "fallback" in mode:
            if "Timeout" in mode or "timed out" in mode.lower():
                self.lbl_status.setText("⚠️ 本機模型載入／推論逾時，已先顯示純離線模板文案（建議改選較輕量模型或稍後重試）。")
            else:
                self.lbl_status.setText(f"⚠️ 本機 AI 呼叫失敗（{mode.split(':', 1)[-1][:60]}），已自動顯示純離線模板文案。")
            self.lbl_status.setStyleSheet("color: #F59E0B; font-size: 11px;")
        else:
            self.lbl_status.setText("✅ 已產生純離線 YouTube 上架文案（含自動時間軸章節與完整歌詞）。")
            self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")

    def _generate_thumb(self):
        from core.lyrics_ops import clean_filename
        from core.thumbnail import generate_youtube_thumbnail
        raw_st = self.cb_thumb_style.currentText()
        style_key = "bold_bottom" if "bold_bottom" in raw_st else ("left_cinema" if "left_cinema" in raw_st else "center")
        base = os.path.join(self._output_dir, clean_filename(self._song_title))
        jobs = [(f"{base}_yt_thumb.jpg", self._visual_path, 1280, 720)]
        if self._make_short_cover:
            # 有啟用 9:16 雙重輸出：同版型、同角標一併產出直式封面
            jobs.append((f"{base}_yt_short_cover.jpg", self._short_visual_path, 720, 1280))
        try:
            saved = [
                generate_youtube_thumbnail(
                    visual_path=src,
                    output_path=out_path,
                    song_title=self._song_title,
                    color_key=self._color_key,
                    custom_font_path=self._custom_font_path,
                    corner_badge=self.ent_thumb_badge.text().strip(),
                    layout_style=style_key,
                    width=w,
                    height=h,
                )
                for out_path, src, w, h in jobs
            ]
            self.lbl_status.setText("✅ 大字縮圖已儲存：" + "、".join(saved))
            self.lbl_status.setStyleSheet("color: #34D399; font-size: 11px;")
        except Exception as exc:
            self.lbl_status.setText(f"❌ 縮圖產生失敗：{exc}")
            self.lbl_status.setStyleSheet("color: #FB7185; font-size: 11px;")


class AudioExtendDialog(QDialog):
    """音訊無縫拼接延長視窗：專為 Suno 結尾突兀截斷設計，可接上延長音檔並支援等功率交叉淡化、裁切與接點試聽。"""

    _doneSig = pyqtSignal(str, float, str)  # (out_path, total_dur, err_msg)
    _previewReadySig = pyqtSignal(str, float, str)  # (tmp_wav, seek_sec, err_msg)

    def __init__(
        self,
        main_audio_path: str,
        main_duration: float,
        default_output_dir: str,
        song_title: str = "",
        on_preview_wav: Optional[Callable[[str, float], None]] = None,
        on_stop_preview: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("🔗 延長音訊（無縫拼接尾奏 / Suno Extend）")
        self.resize(680, 600)
        self._main_audio_path = str(main_audio_path or "").strip()
        self._main_duration = max(0.0, float(main_duration or 0.0))
        self._ext_duration: float = 0.0
        self._on_preview_wav = on_preview_wav
        self._on_stop_preview = on_stop_preview
        self._preview_tmp_wav: Optional[str] = None
        self._closed = False
        self.result_output_path: str = ""
        self.result_duration: float = 0.0

        self._doneSig.connect(self._on_splice_done)
        self._previewReadySig.connect(self._on_preview_ready)

        from core.lyrics_ops import clean_filename
        base_name = clean_filename(song_title.strip() or os.path.splitext(os.path.basename(self._main_audio_path))[0] or "Song")
        out_dir = default_output_dir if (default_output_dir and os.path.isdir(default_output_dir)) else os.path.dirname(os.path.abspath(self._main_audio_path))
        default_out = os.path.join(out_dir, f"{base_name}_extended.wav")

        lay = tool_layout(self, "音訊", "延長與拼接")
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QLabel(f"主音訊：{os.path.basename(self._main_audio_path)}（長度 {self._fmt_mmss(self._main_duration)}）")
        hdr.setStyleSheet("color: #34D399; font-weight: 700; font-size: 12.5px;")
        lay.addWidget(hdr)

        hint = QLabel("當 Suno 生成歌曲結尾突然中斷時，可再加入一段延長音檔（如 Extend Part 2 或尾奏），以等功率交叉淡化無縫接上並自動套用為目前歌曲。")
        hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        # 延長音檔選擇
        l_ext = QLabel("選擇要接在後面的延長音檔 (.mp3 / .wav / .flac / .m4a / .mp4)")
        l_ext.setObjectName("FieldLabel")
        lay.addWidget(l_ext)

        ext_row = QHBoxLayout()
        ext_row.setSpacing(6)
        self.ent_ext_audio = DropLineEdit()
        self.ent_ext_audio.setPlaceholderText("拖入或點擊右側選擇延長音檔...")
        self.ent_ext_audio.fileDropped.connect(self._on_ext_selected)
        btn_ext_browse = QPushButton("選擇檔案")
        btn_ext_browse.setProperty("variant", "chip")
        btn_ext_browse.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_ext_browse.clicked.connect(self._browse_ext_audio)
        ext_row.addWidget(self.ent_ext_audio, 1)
        ext_row.addWidget(btn_ext_browse)
        lay.addLayout(ext_row)

        # 時間微調（選填）
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(7)

        l_mt = QLabel("主音訊截斷點 (選填，留空用到結尾)")
        l_mt.setObjectName("FieldLabel")
        self.ent_main_end = QLineEdit("")
        self.ent_main_end.setPlaceholderText(f"留空 = {self._fmt_mmss(self._main_duration)}（可提前 1~2 秒避開結尾爆音）")
        self.ent_main_end.textChanged.connect(self._refresh_estimate)

        l_es = QLabel("延長音檔起點 (預設 00:00.0)")
        l_es.setObjectName("FieldLabel")
        self.ent_ext_start = QLineEdit("00:00.0")
        self.ent_ext_start.textChanged.connect(self._refresh_estimate)

        l_ee = QLabel("延長音檔終點 (選填，留空用到結尾)")
        l_ee.setObjectName("FieldLabel")
        self.ent_ext_end = QLineEdit("")
        self.ent_ext_end.setPlaceholderText("留空 = 用到延長音檔結尾")
        self.ent_ext_end.textChanged.connect(self._refresh_estimate)

        grid.addWidget(l_mt, 0, 0, 1, 2)
        grid.addWidget(self.ent_main_end, 1, 0, 1, 2)
        grid.addWidget(l_es, 2, 0)
        grid.addWidget(l_ee, 2, 1)
        grid.addWidget(self.ent_ext_start, 3, 0)
        grid.addWidget(self.ent_ext_end, 3, 1)
        lay.addLayout(grid)

        # 接點重疊秒數 / 重疊方式 / 結尾淡出 / 音量微調
        param_grid = QGridLayout()
        param_grid.setHorizontalSpacing(10)
        param_grid.setVerticalSpacing(6)

        l_cf = QLabel("接點重疊秒數 (Overlap)")
        l_cf.setObjectName("FieldLabel")
        self.sp_crossfade = QDoubleSpinBox()
        self.sp_crossfade.setRange(0.0, 30.0)
        self.sp_crossfade.setSingleStep(0.2)
        self.sp_crossfade.setDecimals(1)
        self.sp_crossfade.setValue(1.5)
        self.sp_crossfade.setSuffix(" s")
        self.sp_crossfade.setToolTip("延長音檔提早幾秒與主音訊尾端重疊（0.0 秒表示直接頭尾相接不重疊，最高 30 秒）")
        self.sp_crossfade.valueChanged.connect(self._refresh_estimate)

        l_fo = QLabel("最終結尾淡出 (秒)")
        l_fo.setObjectName("FieldLabel")
        self.sp_fadeout = QDoubleSpinBox()
        self.sp_fadeout.setRange(0.0, 8.0)
        self.sp_fadeout.setSingleStep(0.5)
        self.sp_fadeout.setDecimals(1)
        self.sp_fadeout.setValue(2.0)
        self.sp_fadeout.setSuffix(" s")
        self.sp_fadeout.setToolTip("整首延長完成後在最後套用平滑淡出，徹底消除突兀截斷感")

        l_gn = QLabel("延長段音量微調 (dB)")
        l_gn.setObjectName("FieldLabel")
        self.sp_ext_gain = QDoubleSpinBox()
        self.sp_ext_gain.setRange(-12.0, 12.0)
        self.sp_ext_gain.setSingleStep(0.5)
        self.sp_ext_gain.setDecimals(1)
        self.sp_ext_gain.setValue(0.0)
        self.sp_ext_gain.setSuffix(" dB")

        l_om = QLabel("重疊混合方式")
        l_om.setObjectName("FieldLabel")
        self.cb_overlap_mode = QComboBox()
        self.cb_overlap_mode.addItem("等功率交叉淡化（主音訊淡出＋延長段淡入，最順耳）", "crossfade")
        self.cb_overlap_mode.addItem("直接疊音混合（兩段同時完整播放重疊，不淡入淡出）", "overlay")
        self.cb_overlap_mode.setToolTip("交叉淡化適合平順過渡；直接疊音混合適合主音訊有殘響尾音、延長段直接準拍切入")

        param_grid.addWidget(l_cf, 0, 0)
        param_grid.addWidget(l_fo, 0, 1)
        param_grid.addWidget(l_gn, 0, 2)
        param_grid.addWidget(self.sp_crossfade, 1, 0)
        param_grid.addWidget(self.sp_fadeout, 1, 1)
        param_grid.addWidget(self.sp_ext_gain, 1, 2)
        param_grid.addWidget(l_om, 2, 0, 1, 3)
        param_grid.addWidget(self.cb_overlap_mode, 3, 0, 1, 3)
        lay.addLayout(param_grid)

        # 輸出檔案路徑
        l_out = QLabel("拼接後另存 WAV 檔案位置（無損 48kHz 立體聲）")
        l_out.setObjectName("FieldLabel")
        lay.addWidget(l_out)
        out_row = QHBoxLayout()
        out_row.setSpacing(6)
        self.ent_out_path = QLineEdit(default_out)
        btn_out_browse = QPushButton("變更位置")
        btn_out_browse.setProperty("variant", "chip")
        btn_out_browse.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_out_browse.clicked.connect(self._browse_output_path)
        out_row.addWidget(self.ent_out_path, 1)
        out_row.addWidget(btn_out_browse)
        lay.addLayout(out_row)

        self.lbl_estimate = QLabel("請先選擇要接在後面的延長音檔...")
        self.lbl_estimate.setStyleSheet("color: #38BDF8; font-weight: 700; font-size: 11.5px;")
        lay.addWidget(self.lbl_estimate)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_preview = QPushButton("🎧 試聽接點 (前後 4 秒)")
        self.btn_preview.setProperty("variant", "chip")
        self.btn_preview.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_preview.clicked.connect(self._preview_splice)
        btn_row.addWidget(self.btn_preview)

        btn_row.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setProperty("variant", "chip")
        btn_cancel.clicked.connect(self.reject)
        self.btn_apply = QPushButton("✨ 拼接並套用為目前音樂")
        self.btn_apply.setProperty("variant", "cyan")
        self.btn_apply.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_apply.clicked.connect(self._run_splice)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(self.btn_apply)
        lay.addLayout(btn_row)

    @staticmethod
    def _fmt_mmss(sec: float) -> str:
        s = max(0.0, float(sec))
        return f"{int(s // 60):02d}:{s % 60:04.1f}"

    @staticmethod
    def _parse_opt_time(txt: str) -> Optional[float]:
        s = str(txt or "").strip()
        if not s:
            return None
        try:
            if ":" in s:
                parts = s.split(":")
                if len(parts) == 2:
                    return max(0.0, float(parts[0]) * 60.0 + float(parts[1]))
                if len(parts) == 3:
                    return max(0.0, float(parts[0]) * 3600.0 + float(parts[1]) * 60.0 + float(parts[2]))
            return max(0.0, float(s))
        except Exception:
            return None

    def _browse_ext_audio(self):
        from PyQt6.QtWidgets import QFileDialog
        p, _ = QFileDialog.getOpenFileName(
            self, "選擇延長音檔", os.path.dirname(self._main_audio_path) or "",
            "音訊或影片 (*.mp3 *.wav *.flac *.m4a *.mp4 *.ogg)",
        )
        if p:
            self._on_ext_selected(p)

    def _browse_output_path(self):
        from PyQt6.QtWidgets import QFileDialog
        p, _ = QFileDialog.getSaveFileName(self, "儲存延長後的音訊檔", self.ent_out_path.text().strip(), "WAV 音訊 (*.wav)")
        if p:
            if not p.lower().endswith(".wav"):
                p += ".wav"
            self.ent_out_path.setText(p)

    def _on_ext_selected(self, path: str):
        p = str(path or "").strip()
        self.ent_ext_audio.setText(p)
        if p and os.path.isfile(p):
            try:
                import lyrics_aligner
                dur = float(lyrics_aligner._probe_media_duration(p) or 0.0)
            except Exception:
                dur = 0.0
            self._ext_duration = dur
        else:
            self._ext_duration = 0.0
        self._refresh_estimate()

    def _collect_params(self) -> dict:
        m_end = self._parse_opt_time(self.ent_main_end.text())
        if m_end is not None and self._main_duration > 0:
            m_end = min(self._main_duration, max(0.5, m_end))
        e_start = self._parse_opt_time(self.ent_ext_start.text()) or 0.0
        e_end = self._parse_opt_time(self.ent_ext_end.text())
        if e_end is not None and e_end <= e_start + 0.2:
            e_end = None
        return {
            "ext_path": self.ent_ext_audio.text().strip(),
            "main_trim_end_sec": m_end,
            "ext_start_sec": e_start,
            "ext_end_sec": e_end,
            "crossfade_sec": float(self.sp_crossfade.value()),
            "overlap_mode": str(self.cb_overlap_mode.currentData() or "crossfade"),
            "fade_out_sec": float(self.sp_fadeout.value()),
            "ext_gain_db": float(self.sp_ext_gain.value()),
            "output_path": self.ent_out_path.text().strip(),
        }

    def _refresh_estimate(self):
        ext_p = self.ent_ext_audio.text().strip()
        if not ext_p or not os.path.isfile(ext_p):
            self.lbl_estimate.setText("請先選擇要接在後面的延長音檔...")
            return
        pr = self._collect_params()
        m_len = pr["main_trim_end_sec"] if pr["main_trim_end_sec"] is not None else self._main_duration
        e_full = self._ext_duration
        e_s = pr["ext_start_sec"]
        e_e = pr["ext_end_sec"] if pr["ext_end_sec"] is not None else e_full
        e_len = max(0.0, e_e - e_s) if e_e > 0 else 0.0
        cf = min(pr["crossfade_sec"], max(0.0, m_len - 0.05), e_len)
        est = max(0.0, m_len + e_len - cf)
        self.lbl_estimate.setText(
            f"延長段：{self._fmt_mmss(e_len)} ｜ 重疊 {cf:.1f}s（接點 {self._fmt_mmss(max(0.0, m_len - cf))}）｜ 預估總長：{self._fmt_mmss(est)}"
        )

    def _preview_splice(self):
        pr = self._collect_params()
        if not pr["ext_path"] or not os.path.isfile(pr["ext_path"]):
            self.lbl_status.setText("⚠️ 請先選擇有效的延長音檔。")
            self.lbl_status.setStyleSheet("color: #F59E0B; font-size: 11px;")
            return
        if self._on_stop_preview:
            self._on_stop_preview()
        self.btn_preview.setEnabled(False)
        self.lbl_status.setText("⏳ 正在合成接點試聽音檔...")
        self.lbl_status.setStyleSheet("color: #38BDF8; font-size: 11px;")

        def _work():
            try:
                from core.audio_io import extend_audio_with_crossfade
                tmp_wav = os.path.join(tempfile.gettempdir(), f"dreamer_ext_prev_{os.getpid()}.wav")
                out_p, _ = extend_audio_with_crossfade(
                    self._main_audio_path,
                    pr["ext_path"],
                    tmp_wav,
                    main_trim_end_sec=pr["main_trim_end_sec"],
                    ext_start_sec=pr["ext_start_sec"],
                    ext_end_sec=pr["ext_end_sec"],
                    crossfade_sec=pr["crossfade_sec"],
                    overlap_mode=pr["overlap_mode"],
                    fade_out_sec=pr["fade_out_sec"],
                    ext_gain_db=pr["ext_gain_db"],
                )
                m_len = pr["main_trim_end_sec"] if pr["main_trim_end_sec"] is not None else self._main_duration
                seek_t = max(0.0, m_len - pr["crossfade_sec"] - 4.0)
                if not self._closed:
                    self._previewReadySig.emit(out_p, seek_t, "")
            except Exception as exc:
                if not self._closed:
                    self._previewReadySig.emit("", 0.0, str(exc))

        threading.Thread(target=_work, daemon=True).start()

    def _on_preview_ready(self, tmp_wav: str, seek_sec: float, err: str):
        self.btn_preview.setEnabled(True)
        if err:
            self.lbl_status.setText(f"❌ 試聽失敗：{err}")
            self.lbl_status.setStyleSheet("color: #FB7185; font-size: 11px;")
            return
        self._preview_tmp_wav = tmp_wav
        if self._on_preview_wav:
            self._on_preview_wav(tmp_wav, seek_sec)
        self.lbl_status.setText(f"🎧 正在播放接點前後試聽（從 {self._fmt_mmss(seek_sec)} 開始）...")
        self.lbl_status.setStyleSheet("color: #34D399; font-size: 11px;")

    def _run_splice(self):
        pr = self._collect_params()
        if not pr["ext_path"] or not os.path.isfile(pr["ext_path"]):
            self.lbl_status.setText("⚠️ 請先選擇有效的延長音檔。")
            self.lbl_status.setStyleSheet("color: #F59E0B; font-size: 11px;")
            return
        if not pr["output_path"]:
            self.lbl_status.setText("⚠️ 請指定輸出檔案路徑。")
            self.lbl_status.setStyleSheet("color: #F59E0B; font-size: 11px;")
            return
        if self._on_stop_preview:
            self._on_stop_preview()
        self.btn_apply.setEnabled(False)
        self.btn_preview.setEnabled(False)
        self.lbl_status.setText("⏳ 正在進行 48kHz 無損立體聲拼接與交叉淡化...")
        self.lbl_status.setStyleSheet("color: #38BDF8; font-size: 11px;")

        def _work():
            try:
                from core.audio_io import extend_audio_with_crossfade
                out_p, tot_dur = extend_audio_with_crossfade(
                    self._main_audio_path,
                    pr["ext_path"],
                    pr["output_path"],
                    main_trim_end_sec=pr["main_trim_end_sec"],
                    ext_start_sec=pr["ext_start_sec"],
                    ext_end_sec=pr["ext_end_sec"],
                    crossfade_sec=pr["crossfade_sec"],
                    overlap_mode=pr["overlap_mode"],
                    fade_out_sec=pr["fade_out_sec"],
                    ext_gain_db=pr["ext_gain_db"],
                )
                if not self._closed:
                    self._doneSig.emit(out_p, tot_dur, "")
            except Exception as exc:
                if not self._closed:
                    self._doneSig.emit("", 0.0, str(exc))

        threading.Thread(target=_work, daemon=True).start()

    def _on_splice_done(self, out_path: str, total_dur: float, err: str):
        self.btn_apply.setEnabled(True)
        self.btn_preview.setEnabled(True)
        if err:
            self.lbl_status.setText(f"❌ 音訊拼接失敗：{err}")
            self.lbl_status.setStyleSheet("color: #FB7185; font-size: 11px;")
            return
        self.result_output_path = out_path
        self.result_duration = total_dur
        self.accept()

    def done(self, r):
        self._closed = True
        if self._on_stop_preview:
            try:
                self._on_stop_preview()
            except Exception:
                pass
        if self._preview_tmp_wav and os.path.isfile(self._preview_tmp_wav):
            try:
                os.remove(self._preview_tmp_wav)
            except OSError:
                pass
        super().done(r)
