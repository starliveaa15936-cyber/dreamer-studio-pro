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
import threading
from typing import Callable, Dict, List, Optional, Set, Tuple

import numpy as np
from PIL import Image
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
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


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

/* 面板與圓角卡片 */
#InspectorPane {
    background-color: #0E1118;
    border-right: 1px solid #1D2230;
}

#StagePane {
    background-color: #090B10;
}

#StudioCard {
    background-color: #131722;
    border: 1px solid #1F2638;
    border-radius: 10px;
}

#StudioCardAlt {
    background-color: #161B28;
    border: 1px solid #242D42;
    border-radius: 10px;
}

#CardTitle {
    color: #E2E8F0;
    font-size: 12px;
    font-weight: 700;
}

#CardSub {
    color: #64748B;
    font-size: 11px;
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
    background-color: #21283B;
    color: #FFFFFF;
    border: 1px solid #323D59;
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
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #8E9AB8;
    border-bottom: none;
    margin-right: 8px;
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
"""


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
            if path and os.path.exists(path):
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
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(7)
    if title:
        hdr = QVBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 2)
        hdr.setSpacing(1)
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
        self._show_yt_guide = True
        self._hover_rect_canvas: Optional[Tuple[int, int, int, int]] = None
        self._hover_label: str = ""
        self._hover_color: str = "#22D3EE"
        self._snap_v = False
        self._snap_h = False
        self._is_dragging = False
        self._canvas_wh = (1920, 1080)

    def set_frame_pil(self, pil_rgb: Image.Image, canvas_wh: Tuple[int, int], is_short_mode: bool = False):
        if pil_rgb.mode != "RGB":
            pil_rgb = pil_rgb.convert("RGB")
        w, h = pil_rgb.size
        raw = pil_rgb.tobytes("raw", "RGB")
        qimg = QImage(raw, w, h, w * 3, QImage.Format.Format_RGB888).copy()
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

        # YouTube Shorts 手機版原生按鈕參考框（僅於 9:16 預覽顯示，絕不輸出至影片）
        if ch > cw and self._show_yt_guide:
            # 右側按鈕列（讚 / 倒讚 / 留言 / 分享）
            yt_pen = QPen(QColor(255, 255, 255, 90), 1.0, Qt.PenStyle.DashLine)
            yt_fill = QBrush(QColor(15, 23, 42, 72))
            p.setPen(yt_pen)
            p.setBrush(yt_fill)
            guide_font = QFont("Microsoft JhengHei UI", max(7, int(round(20 * scale))), QFont.Weight.Bold)
            p.setFont(guide_font)
            btn_d = 96 * scale
            btn_cx = dx + (cw - 88) * scale
            for lbl_txt, y_frac, is_like in [
                ("👍讚", 0.52, True),
                ("👎", 0.60, False),
                ("💬", 0.68, False),
                ("↗", 0.76, False),
            ]:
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
    contextDeleteClipRequested = pyqtSignal(int)
    shortRangeChanged = pyqtSignal(float, float)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFixedHeight(148)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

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
        self.update()

    def set_current_time(self, cur_time: float):
        self._cur_time = max(0.0, float(cur_time))
        # 放大檢視時若播頭快超出畫面，自動平滑捲動跟隨
        if self._duration > 0 and self._zoom > 1.01 and self._drag_mode is None:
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
        act_edit = None
        act_del = None
        if hit is not None:
            _, s_c, e_c, ln_no, _ = hit
            self._selected_clip_ln = ln_no
            self.update()
            menu.addSeparator()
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
        elif act_zoom is not None and chosen == act_zoom:
            self.set_zoom(max(4.0, self._zoom), anchor_sec=(hit[1] + hit[2]) * 0.5)
        elif act_edit is not None and chosen == act_edit:
            self.contextEditClipRequested.emit(hit[3])
        elif act_del is not None and chosen == act_del:
            self.contextDeleteClipRequested.emit(hit[3])

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._duration <= 0:
            return
        hit = self._hit_lyric_clip(event.position().x(), event.position().y())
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

        # 1. 優先偵測 9:16 切片左右拉桿
        if self._show_short_band:
            xs = self._sec_to_x(self._short_start)
            xe = self._sec_to_x(self._short_end)
            if abs(x - xs) <= 8:
                self._drag_mode = "short_left"
                return
            if abs(x - xe) <= 8:
                self._drag_mode = "short_right"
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
                    ns, ne = self._compute_non_overlapping_body_range(idx, desired_s, orig_dur)
                    self._drag_clip_preview_s = ns
                    self._drag_clip_preview_e = ne
                    self.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
                self.update()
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

        # 懸停游標回饋
        r_minus, r_plus = self._zoom_btn_rects()
        if r_minus.contains(x, y) or r_plus.contains(x, y):
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            return

        if self._duration > 0 and self._show_short_band:
            xs = self._sec_to_x(self._short_start)
            xe = self._sec_to_x(self._short_end)
            if abs(x - xs) <= 8 or abs(x - xe) <= 8:
                self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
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
        if self._drag_mode in ("clip_left", "clip_right", "clip_body"):
            mode = self._drag_mode.replace("clip_", "")
            ln_no = self._drag_clip_ln
            orig_s = self._drag_clip_orig_s
            new_s = round(self._drag_clip_preview_s, 2)
            new_e = round(self._drag_clip_preview_e, 2)
            moved = self._drag_clip_moved
            self._drag_mode = None
            self._drag_clip_idx = -1
            self._drag_clip_moved = False
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            self.update()
            if moved:
                self.lyricClipRangeChanged.emit(ln_no, new_s, new_e, mode)
            else:
                self.lyricClipClicked.emit(orig_s, ln_no)
            return
        if self._drag_mode == "scrub":
            t = self._x_to_sec(event.position().x())
            self._cur_time = t
            self._drag_mode = None
            self.update()
            self.scrubReleased.emit(t)
        else:
            self._drag_mode = None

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

        # 2. 9:16 短片綠框高亮區間（畫在底層不遮字）
        if self._duration > 0 and self._show_short_band:
            xs = self._sec_to_x(self._short_start)
            xe = self._sec_to_x(self._short_end)
            band_rect = QRectF(xs, w_top, max(6.0, xe - xs), (l_top + l_h - 4) - w_top)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(16, 185, 129, 26)))
            p.drawRoundedRect(band_rect, 5, 5)
            p.setPen(QPen(QColor("#10B981"), 1.5))
            p.drawLine(int(xs), int(w_top), int(xs), int(l_top + l_h - 4))
            p.drawLine(int(xe), int(w_top), int(xe), int(l_top + l_h - 4))
            p.setBrush(QBrush(QColor("#10B981")))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(xs - 4, w_top + 2, 8, 16), 3, 3)
            p.drawRoundedRect(QRectF(xe - 4, w_top + 2, 8, 16), 3, 3)

        # 3. 音訊波形渲染（支援放大縮放，僅繪製可視區間）
        play_x = self._sec_to_x(self._cur_time)
        cy = w_top + w_h / 2.0
        if self._envelope is not None and len(self._envelope) > 0 and self._duration > 0:
            n = len(self._envelope)
            full_w = tw * (self._duration / max(0.01, self._view_span()))
            bar_step = full_w / n
            bar_w = max(1.6, min(5.5, bar_step * 0.62))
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
        self.setFixedWidth(520)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #121622;
                color: #F1F5F9;
                border: 1px solid #2A3550;
            }
            QListWidget {
                background-color: #0B0E16;
                color: #E2E8F0;
                border: 1px solid #232B3E;
                border-radius: 7px;
                padding: 4px;
                outline: 0;
            }
            QListWidget::item {
                padding: 5px 8px;
                border-radius: 5px;
            }
            QListWidget::item:selected {
                background-color: #253052;
                color: #FFFFFF;
            }
            QListWidget::item:hover {
                background-color: #1A2238;
            }
            """
        )

        self.result_mode: str = "insert"
        self.result_time_str: str = time_str
        self.result_text: str = ""
        self.result_line_no: Optional[int] = None

        lay = QVBoxLayout(self)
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
        self.setMinimumWidth(500)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #0E121B;
                border: 1px solid #26314A;
            }
            """
        )
        self.result_action: str = "new" if last_rendered else "resume"
        self.keep_style: bool = True

        lay = QVBoxLayout(self)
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
        self.setStyleSheet(
            """
            QDialog {
                background-color: #0E121B;
                border: 1px solid #26314A;
            }
            QListWidget {
                background-color: #131826;
                border: 1px solid #242E47;
                border-radius: 8px;
                color: #E2E8F0;
                padding: 4px;
            }
            QListWidget::item {
                padding: 6px 8px;
                border-radius: 5px;
            }
            QListWidget::item:selected {
                background-color: #253052;
                color: #FFFFFF;
            }
            """
        )

        self.selected_lyrics: str = ""
        self.selected_title: str = ""
        self._items_data: List[dict] = []
        self._search_seq: int = 0
        self._searchFinished.connect(self._on_search_finished)

        lay = QVBoxLayout(self)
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
                self._searchFinished.emit(seq, items, "")
            except Exception as e:
                self._searchFinished.emit(seq, [], str(e))

        threading.Thread(target=_worker, daemon=True).start()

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
        self.resize(620, 460)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #0E121B;
                border: 1px solid #26314A;
            }
            QListWidget {
                background-color: #131826;
                border: 1px solid #242E47;
                border-radius: 8px;
                color: #E2E8F0;
                padding: 5px;
            }
            QListWidget::item {
                padding: 7px 10px;
                border-radius: 6px;
            }
            QListWidget::item:selected {
                background-color: #253052;
                color: #FFFFFF;
            }
            """
        )

        self.result_items: List[dict] = [dict(it) for it in items]
        self._duration = float(duration or 0.0)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        hdr = QLabel("🎞️ 多鏡位分鏡時間軸（支援 .jpg/.png 圖片與 .mp4/.mov 短片混剪，轉場自動 0.95s 淡入淡出）")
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

        # 工具列
        bar = QHBoxLayout()
        bar.setSpacing(6)
        btn_add = QPushButton("＋ 加入圖片／短片")
        btn_add.setProperty("variant", "cyan")
        btn_add.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_add.clicked.connect(self._add_media)
        bar.addWidget(btn_add)

        btn_time = QPushButton("⏱️ 設定切入時間")
        btn_time.setProperty("variant", "indigo")
        btn_time.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_time.clicked.connect(self._edit_selected_time)
        bar.addWidget(btn_time)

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
            self.list_items.addItem(QListWidgetItem(f"鏡位 {idx + 1:02d}  ｜  [{t_tag}]  ｜  {kind}  {name}"))
        if self.result_items:
            self.list_items.setCurrentRow(max(0, min(keep_row, len(self.result_items) - 1)))

    def _add_media(self):
        from PyQt6.QtWidgets import QFileDialog
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "加入圖片或短片（最多 8 個分鏡）",
            "",
            "圖片與影片 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov *.avi *.mkv *.webm)",
        )
        for p in paths:
            if len(self.result_items) >= 8:
                break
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

        lay = QVBoxLayout(self)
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
        lbl_h.setStyleSheet(f"color: {hdr_col}; font-size: 14px; font-weight: 800;")
        lay.addWidget(lbl_h)

        # 2. 預估耗時 & 檔案大小資訊卡
        from core.preflight import format_duration_zh
        est_card = QFrame()
        est_card.setObjectName("StudioCardAlt")
        el = QHBoxLayout(est_card)
        el.setContentsMargins(12, 9, 12, 9)
        el.setSpacing(14)

        job_txt = " ＋ ".join(report.job_summaries) if report.job_summaries else "輸出任務"
        t_txt = f"{format_duration_zh(report.est_time_low_sec)} ～ {format_duration_zh(report.est_time_high_sec)}"
        sz_txt = f"{report.est_size_low_mb:.1f} ～ {report.est_size_high_mb:.1f} MB"

        for title_m, val_m, col_m in [
            ("📦 輸出內容", job_txt, "#E2E8F0"),
            ("⏱️ 預估耗時", t_txt, "#38BDF8"),
            ("💾 預估大小", sz_txt, "#34D399"),
        ]:
            box = QVBoxLayout()
            box.setSpacing(2)
            lt = QLabel(title_m)
            lt.setStyleSheet("color: #94A3B8; font-size: 10.5px;")
            lv = QLabel(val_m)
            lv.setStyleSheet(f"color: {col_m}; font-size: 12.5px; font-weight: 700;")
            box.addWidget(lt)
            box.addWidget(lv)
            el.addLayout(box, 1)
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

        if allow_10s_preview and not report.has_errors:
            btn_10s = QPushButton("🎬 先渲染 10 秒副歌試看")
            btn_10s.setProperty("variant", "cyan")
            btn_10s.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_10s.setToolTip("自動挑副歌 10 秒快速產出預覽檔並自動開啟播放，滿意再跑整首")
            btn_10s.clicked.connect(self._trigger_preview10s)
            btns.addWidget(btn_10s)

        go_txt = "🚀 忽略警告繼續輸出" if report.warning_count > 0 else "🚀 立即開始合成"
        btn_go = QPushButton(go_txt)
        btn_go.setProperty("variant", "primary")
        btn_go.setEnabled(not report.has_errors)
        btn_go.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_go.clicked.connect(self._trigger_proceed)
        btns.addWidget(btn_go)
        lay.addLayout(btns)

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
        self.setStyleSheet(
            """
            QDialog {
                background-color: #0E121B;
                border: 1px solid #26314A;
            }
            QCheckBox {
                color: #E2E8F0;
                spacing: 6px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid #3B496B;
                background-color: #141926;
            }
            QCheckBox::indicator:checked {
                border: 1px solid #22D3EE;
                background-color: #0891B2;
            }
            """
        )

        self._candidates = list(candidates or [])
        self._preview_cb = preview_cb
        self._row_controls: List[Tuple[QCheckBox, QLineEdit, dict]] = []
        self.selected_items: List[dict] = []
        self.mark_as_review: bool = (mode != "full")

        lay = QVBoxLayout(self)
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


class GeminiStudioDialog(QDialog):
    """
    Google Gemini API 雲端創作助理控制台（背景執行緒非阻塞）：
      - API Key 管理與連線測試（存於本機設定檔，不影響任何離線功能）
      - Tab 1：一鍵雙語字幕翻譯（保留時間軸）＆ 智慧錯字校對（支援聽歌核對）
      - Tab 2：Gemini 多模態聽歌補漏詞 / 整首聽寫（銜接 MissingLyricsDialog 試聽插入）
      - Tab 3：依歌名與歌詞生成 16:9 / 9:16 MV 背景圖與 1:1 黑膠封面（Nano Banana 2.1）
      - Tab 4：一鍵生成 YouTube / Shorts 爆款標題、簡介、Hashtags 與置頂留言
    """

    _statusSig = pyqtSignal(str, str)       # msg, color
    _taskDoneSig = pyqtSignal(str, object)  # kind, payload
    _taskErrSig = pyqtSignal(str, str)      # kind, err_msg

    def __init__(
        self,
        *,
        api_key: str = "",
        use_vertexai: bool = True,
        gcp_project: str = "",
        gcp_location: str = "global",
        song_title: str = "",
        raw_lyrics: str = "",
        audio_path: str = "",
        existing_subtitles: Optional[List[Tuple[float, float, str]]] = None,
        output_dir: str = "",
        language_hint: str = "auto",
        on_key_changed: Optional[Callable[[str], None]] = None,
        on_vertex_changed: Optional[Callable[[bool, str, str], None]] = None,
        on_apply_lyrics: Optional[Callable[[str, str], None]] = None,
        on_transcribe_ready: Optional[Callable[[dict], None]] = None,
        on_apply_artwork: Optional[Callable[[str, str], None]] = None,
        initial_tab: int = 0,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("✨ Gemini AI 創作助理 — Dreamer Studio Pro")
        self.setModal(True)
        self.resize(740, 610)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #0E121B;
                border: 1px solid #26314A;
            }
            QTabWidget::pane {
                border: 1px solid #232C44;
                border-radius: 10px;
                background-color: #121725;
                top: -1px;
            }
            QTabBar::tab {
                background-color: #151B2C;
                color: #94A3B8;
                border: 1px solid #232C44;
                border-bottom: none;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                padding: 7px 14px;
                margin-right: 4px;
                font-weight: 700;
                font-size: 11.5px;
            }
            QTabBar::tab:selected {
                background-color: #1E2942;
                color: #38BDF8;
                border-color: #38BDF8;
            }
            QCheckBox {
                color: #E2E8F0;
                spacing: 6px;
            }
            """
        )

        import threading
        from core.gemini_studio import (
            ART_STYLE_PRESETS,
            BILINGUAL_TARGETS,
            GCP_LOCATION_CHOICES,
            resolve_gcp_location,
            resolve_gcp_project,
        )

        self._threading = threading
        self._song_title = song_title or ""
        self._raw_lyrics = raw_lyrics or ""
        self._audio_path = audio_path or ""
        self._existing_subtitles = list(existing_subtitles or [])
        self._output_dir = output_dir or ""
        self._language_hint = language_hint or "auto"
        self._on_key_changed = on_key_changed
        self._on_vertex_changed = on_vertex_changed
        self._on_apply_lyrics = on_apply_lyrics
        self._on_transcribe_ready = on_transcribe_ready
        self._on_apply_artwork = on_apply_artwork
        self._busy = False
        self._pending_lyrics_text: Optional[str] = None
        self._pending_lyrics_label: str = ""
        self._generated_art_path: str = ""
        self._generated_art_target: str = "16:9"

        self._statusSig.connect(self._set_status)
        self._taskDoneSig.connect(self._on_task_done)
        self._taskErrSig.connect(self._on_task_error)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # ==================== 1. 雲端端點與認證管理列（預設 Vertex AI 吃 GCP 抵免額） ====================
        key_card = QFrame()
        key_card.setStyleSheet(
            "QFrame { background-color: #141926; border: 1px solid #25304A; border-radius: 10px; }"
        )
        kl = QVBoxLayout(key_card)
        kl.setContentsMargins(12, 10, 12, 10)
        kl.setSpacing(7)

        k_hdr = QHBoxLayout()
        k_hdr.setSpacing(8)
        lbl_mode = QLabel("☁️ 連線端點")
        lbl_mode.setStyleSheet("color: #E2E8F0; font-size: 11.5px; font-weight: 700; border: none;")
        k_hdr.addWidget(lbl_mode)

        self.cb_auth_mode = QComboBox()
        self.cb_auth_mode.addItems([
            "Vertex AI (GCP 抵免額 · gcloud ADC)",
            "AI Studio API Key (預付池 / 免費層)",
        ])
        self.cb_auth_mode.setCurrentIndex(0 if use_vertexai else 1)
        self.cb_auth_mode.currentIndexChanged.connect(self._on_auth_mode_changed)
        k_hdr.addWidget(self.cb_auth_mode)
        k_hdr.addStretch()

        self.lbl_key_badge = QLabel("")
        k_hdr.addWidget(self.lbl_key_badge)
        kl.addLayout(k_hdr)

        # Row A: Vertex AI 專案與區域列
        self.vertex_row_widget = QWidget()
        self.vertex_row_widget.setStyleSheet("background: transparent; border: none;")
        v_row = QHBoxLayout(self.vertex_row_widget)
        v_row.setContentsMargins(0, 0, 0, 0)
        v_row.setSpacing(6)

        lbl_p = QLabel("GCP 專案")
        lbl_p.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600;")
        v_row.addWidget(lbl_p)

        eff_proj = (gcp_project or "").strip() or resolve_gcp_project("")
        self.ent_gcp_project = QLineEdit(eff_proj)
        self.ent_gcp_project.setPlaceholderText("留空自動偵測 gcloud 預設專案（例：my-gcp-project）")
        self.ent_gcp_project.setFixedHeight(30)
        self.ent_gcp_project.textChanged.connect(self._on_vertex_edited)
        v_row.addWidget(self.ent_gcp_project, 1)

        lbl_loc = QLabel("區域")
        lbl_loc.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600;")
        v_row.addWidget(lbl_loc)

        self.cb_gcp_location = QComboBox()
        self.cb_gcp_location.setEditable(True)
        self.cb_gcp_location.addItems(list(GCP_LOCATION_CHOICES))
        eff_loc = resolve_gcp_location(gcp_location)
        if self.cb_gcp_location.findText(eff_loc) >= 0:
            self.cb_gcp_location.setCurrentText(eff_loc)
        else:
            self.cb_gcp_location.setEditText(eff_loc)
        self.cb_gcp_location.setFixedWidth(128)
        self.cb_gcp_location.setFixedHeight(30)
        self.cb_gcp_location.currentTextChanged.connect(self._on_vertex_edited)
        v_row.addWidget(self.cb_gcp_location)

        self.btn_test_vertex = QPushButton("🔌 測試連線")
        self.btn_test_vertex.setProperty("variant", "indigo")
        self.btn_test_vertex.setFixedHeight(30)
        self.btn_test_vertex.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_test_vertex.clicked.connect(self._start_test_connection)
        v_row.addWidget(self.btn_test_vertex)
        kl.addWidget(self.vertex_row_widget)

        # Row B: 傳統 AI Studio API Key 輸入列
        self.apikey_row_widget = QWidget()
        self.apikey_row_widget.setStyleSheet("background: transparent; border: none;")
        k_row = QHBoxLayout(self.apikey_row_widget)
        k_row.setContentsMargins(0, 0, 0, 0)
        k_row.setSpacing(6)
        self.ent_api_key = QLineEdit(api_key or "")
        self.ent_api_key.setPlaceholderText("貼上 Google AI Studio API Key，或留空自動讀取環境變數 GEMINI_API_KEY")
        self.ent_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ent_api_key.setFixedHeight(30)
        self.ent_api_key.textChanged.connect(self._on_key_edited)
        k_row.addWidget(self.ent_api_key, 1)

        self.btn_eye = QPushButton("👁")
        self.btn_eye.setFixedSize(34, 30)
        self.btn_eye.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_eye.setToolTip("顯示 / 隱藏 API Key")
        self.btn_eye.clicked.connect(self._toggle_key_visibility)
        k_row.addWidget(self.btn_eye)

        self.btn_test_key = QPushButton("🔌 測試連線")
        self.btn_test_key.setProperty("variant", "indigo")
        self.btn_test_key.setFixedHeight(30)
        self.btn_test_key.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_test_key.clicked.connect(self._start_test_connection)
        k_row.addWidget(self.btn_test_key)
        kl.addWidget(self.apikey_row_widget)

        self._sync_auth_mode_visibility()
        self._refresh_key_badge(api_key or "")
        lay.addWidget(key_card)

        # ==================== 2. 四大 AI 創作分頁 ====================
        self.tabs = QTabWidget()

        # --- Tab 1: 雙語翻譯 & 智慧校詞 ---
        tab_lrc = QWidget()
        tl_lay = QVBoxLayout(tab_lrc)
        tl_lay.setContentsMargins(12, 12, 12, 12)
        tl_lay.setSpacing(8)

        row_tr = QHBoxLayout()
        row_tr.setSpacing(8)
        lbl_tr = QLabel("雙語目標語言")
        lbl_tr.setStyleSheet("color: #CBD5E1; font-weight: 700;")
        self.cb_bi_lang = QComboBox()
        self.cb_bi_lang.addItems(list(BILINGUAL_TARGETS.keys()))
        self.btn_translate = QPushButton("🌐 一鍵雙語翻譯（保留時間軸）")
        self.btn_translate.setProperty("variant", "cyan")
        self.btn_translate.setFixedHeight(32)
        self.btn_translate.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_translate.clicked.connect(self._start_translate)
        row_tr.addWidget(lbl_tr)
        row_tr.addWidget(self.cb_bi_lang)
        row_tr.addWidget(self.btn_translate, 1)
        tl_lay.addLayout(row_tr)

        row_pr = QHBoxLayout()
        row_pr.setSpacing(8)
        self.chk_proof_audio = QCheckBox("🎧 連同音訊聽歌校對（依實際歌聲修正同音錯字）")
        self.chk_proof_audio.setChecked(bool(self._audio_path and os.path.exists(self._audio_path)))
        self.chk_proof_audio.setEnabled(bool(self._audio_path and os.path.exists(self._audio_path)))
        self.btn_proofread = QPushButton("✨ AI 智慧校對錯字")
        self.btn_proofread.setProperty("variant", "indigo")
        self.btn_proofread.setFixedHeight(32)
        self.btn_proofread.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_proofread.clicked.connect(self._start_proofread)
        row_pr.addWidget(self.chk_proof_audio, 1)
        row_pr.addWidget(self.btn_proofread)
        tl_lay.addLayout(row_pr)

        self.txt_lrc_preview = QPlainTextEdit()
        self.txt_lrc_preview.setReadOnly(True)
        self.txt_lrc_preview.setPlaceholderText("執行「雙語翻譯」或「智慧校對」後，會先在此預覽結果與修改明細，確認滿意再按下方按鈕套用至歌詞框...")
        self.txt_lrc_preview.setStyleSheet(
            "background-color: #0B0F18; color: #E2E8F0; border: 1px solid #222B42; border-radius: 8px; padding: 8px; font-family: Consolas, 'Microsoft JhengHei UI';"
        )
        tl_lay.addWidget(self.txt_lrc_preview, 1)

        self.btn_apply_lrc = QPushButton("✅ 套用結果至歌詞編輯框")
        self.btn_apply_lrc.setProperty("variant", "teal")
        self.btn_apply_lrc.setFixedHeight(34)
        self.btn_apply_lrc.setEnabled(False)
        self.btn_apply_lrc.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_apply_lrc.clicked.connect(self._apply_pending_lyrics)
        tl_lay.addWidget(self.btn_apply_lrc)
        self.tabs.addTab(tab_lrc, "🌐 翻譯 & 校詞")

        # --- Tab 2: Gemini 聽歌補詞 ---
        tab_asr = QWidget()
        ta_lay = QVBoxLayout(tab_asr)
        ta_lay.setContentsMargins(14, 14, 14, 14)
        ta_lay.setSpacing(10)

        has_aud = bool(self._audio_path and os.path.exists(self._audio_path))
        has_ex = bool(self._existing_subtitles)
        mode_note = (
            f"偵測到目前已有 {len(self._existing_subtitles)} 句已對齊歌詞：Gemini 將直接聆聽完整歌曲，只找出「漏掉沒貼到的段落」並帶時間軸回傳。"
            if has_ex
            else "目前歌詞框沒有時間軸：Gemini 將聆聽完整歌曲並直接聽寫出整首繁體中文／原語系帶時間軸歌詞初稿！"
        )
        lbl_asr_info = QLabel(
            f"🎙️ Gemini 多模態雲端聽歌辨識（gemini-4-hydrogen）\n\n"
            f"• 音訊素材：{os.path.basename(self._audio_path) if has_aud else '（尚未選擇音樂檔）'}\n"
            f"• 運作模式：{mode_note}\n"
            f"• 完成後會自動開啟「補漏詞確認視窗」，可逐句 ▶ 試聽原音、修改錯字、勾選寫入並依時間排序。"
        )
        lbl_asr_info.setWordWrap(True)
        lbl_asr_info.setStyleSheet(
            "background-color: #0B0F18; color: #CBD5E1; border: 1px solid #222B42; border-radius: 8px; padding: 14px; font-size: 12px; line-height: 1.6;"
        )
        ta_lay.addWidget(lbl_asr_info)

        self.btn_gemini_asr = QPushButton("🎙️ 開始用 Gemini 聽歌辨識漏詞" if has_ex else "🎙️ 開始用 Gemini 整首聽寫歌詞")
        self.btn_gemini_asr.setProperty("variant", "cyan")
        self.btn_gemini_asr.setFixedHeight(40)
        self.btn_gemini_asr.setEnabled(has_aud)
        self.btn_gemini_asr.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_gemini_asr.clicked.connect(self._start_gemini_transcribe)
        ta_lay.addWidget(self.btn_gemini_asr)
        ta_lay.addStretch()
        self.tabs.addTab(tab_asr, "🎙️ 聽歌補詞")

        # --- Tab 3: AI 生成 MV 背景圖 / 封面 ---
        tab_art = QWidget()
        ar_lay = QVBoxLayout(tab_art)
        ar_lay.setContentsMargins(12, 12, 12, 12)
        ar_lay.setSpacing(8)

        art_r1 = QHBoxLayout()
        art_r1.setSpacing(8)
        self.cb_art_target = QComboBox()
        self.cb_art_target.addItems([
            "🖥️ 16:9 主背景圖",
            "📱 9:16 短片背景圖",
            "💿 1:1 黑膠 CD 封面",
        ])
        self.cb_art_style = QComboBox()
        self.cb_art_style.addItems(list(ART_STYLE_PRESETS.keys()))
        art_r1.addWidget(QLabel("用途比例"))
        art_r1.addWidget(self.cb_art_target, 1)
        art_r1.addWidget(QLabel("美術風格"))
        art_r1.addWidget(self.cb_art_style, 1)
        ar_lay.addLayout(art_r1)

        art_r2 = QHBoxLayout()
        art_r2.setSpacing(8)
        self.ent_art_note = QLineEdit()
        self.ent_art_note.setPlaceholderText("選填額外畫面要求（例如：雨夜東京街頭、霓虹海邊少女背影；留空自動依歌名與歌詞發想）")
        self.ent_art_note.setFixedHeight(30)
        self.btn_gen_art = QPushButton("🎨 生成 2K 視覺圖")
        self.btn_gen_art.setProperty("variant", "cyan")
        self.btn_gen_art.setFixedHeight(30)
        self.btn_gen_art.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_gen_art.clicked.connect(self._start_generate_art)
        art_r2.addWidget(self.ent_art_note, 1)
        art_r2.addWidget(self.btn_gen_art)
        ar_lay.addLayout(art_r2)

        self.lbl_art_preview = QLabel("點擊上方「🎨 生成 2K 視覺圖」，Nano Banana 2.1 會依歌曲意境生成高質感無字視覺圖")
        self.lbl_art_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_art_preview.setMinimumHeight(210)
        self.lbl_art_preview.setStyleSheet(
            "background-color: #0B0F18; color: #64748B; border: 1px dashed #26314A; border-radius: 8px; padding: 8px;"
        )
        ar_lay.addWidget(self.lbl_art_preview, 1)

        self.btn_apply_art = QPushButton("✅ 套用圖片至工作室（並自動配主題色）")
        self.btn_apply_art.setProperty("variant", "teal")
        self.btn_apply_art.setFixedHeight(34)
        self.btn_apply_art.setEnabled(False)
        self.btn_apply_art.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_apply_art.clicked.connect(self._apply_generated_art)
        ar_lay.addWidget(self.btn_apply_art)
        self.tabs.addTab(tab_art, "🎨 生成視覺圖")

        # --- Tab 4: YouTube / Shorts 發布文案 ---
        tab_yt = QWidget()
        yt_lay = QVBoxLayout(tab_yt)
        yt_lay.setContentsMargins(12, 12, 12, 12)
        yt_lay.setSpacing(8)

        yt_r1 = QHBoxLayout()
        self.btn_gen_yt = QPushButton("📝 依歌名與歌詞一鍵生成 YouTube / Shorts 文案")
        self.btn_gen_yt.setProperty("variant", "cyan")
        self.btn_gen_yt.setFixedHeight(32)
        self.btn_gen_yt.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_gen_yt.clicked.connect(self._start_generate_yt)
        self.btn_copy_yt = QPushButton("📋 複製全部")
        self.btn_copy_yt.setProperty("variant", "indigo")
        self.btn_copy_yt.setFixedHeight(32)
        self.btn_copy_yt.setEnabled(False)
        self.btn_copy_yt.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_copy_yt.clicked.connect(self._copy_yt_text)
        yt_r1.addWidget(self.btn_gen_yt, 1)
        yt_r1.addWidget(self.btn_copy_yt)
        yt_lay.addLayout(yt_r1)

        self.txt_yt_out = QPlainTextEdit()
        self.txt_yt_out.setPlaceholderText("將自動產出 3 組爆款標題、YouTube 歌曲簡介、8~12 個高流量 Hashtag 與置頂互動留言...")
        self.txt_yt_out.setStyleSheet(
            "background-color: #0B0F18; color: #E2E8F0; border: 1px solid #222B42; border-radius: 8px; padding: 10px; font-size: 12px;"
        )
        yt_lay.addWidget(self.txt_yt_out, 1)
        self.tabs.addTab(tab_yt, "📝 發布文案")

        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)
        lay.addWidget(self.tabs, 1)

        # ==================== 3. 底部狀態列與關閉鍵 ====================
        foot = QHBoxLayout()
        self.lbl_status = QLabel("就緒：填入 Gemini API Key 即可啟用所有雲端創作工具")
        self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        foot.addWidget(self.lbl_status, 1)

        btn_close = QPushButton("關閉")
        btn_close.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        lay.addLayout(foot)

    def _is_vertex_mode(self) -> bool:
        return self.cb_auth_mode.currentIndex() == 0

    def _current_key(self) -> str:
        return self.ent_api_key.text().strip()

    def _current_gcp_project(self) -> str:
        return self.ent_gcp_project.text().strip()

    def _current_gcp_location(self) -> str:
        return self.cb_gcp_location.currentText().strip() or "global"

    def _auth_kwargs(self) -> dict:
        return {
            "use_vertexai": self._is_vertex_mode(),
            "gcp_project": self._current_gcp_project(),
            "gcp_location": self._current_gcp_location(),
        }

    def _sync_auth_mode_visibility(self):
        vx = self._is_vertex_mode()
        self.vertex_row_widget.setVisible(vx)
        self.apikey_row_widget.setVisible(not vx)

    def _on_auth_mode_changed(self, _idx: int):
        self._sync_auth_mode_visibility()
        self._refresh_key_badge(self._current_key(), verified=None)
        if self._on_vertex_changed is not None:
            self._on_vertex_changed(self._is_vertex_mode(), self._current_gcp_project(), self._current_gcp_location())

    def _on_vertex_edited(self, *_args):
        self._refresh_key_badge(self._current_key(), verified=None)
        if self._on_vertex_changed is not None:
            self._on_vertex_changed(self._is_vertex_mode(), self._current_gcp_project(), self._current_gcp_location())

    def _refresh_key_badge(self, raw_txt: str, verified: Optional[bool] = None):
        from core.gemini_studio import has_gcp_adc_credentials, resolve_gcp_project, resolve_gemini_api_key
        if verified is True:
            self.lbl_key_badge.setText("✅ 已連線驗證")
            self.lbl_key_badge.setStyleSheet("color: #34D399; font-size: 11px; font-weight: 700; border: none;")
            return
        if verified is False:
            self.lbl_key_badge.setText("❌ 連線失敗")
            self.lbl_key_badge.setStyleSheet("color: #FB7185; font-size: 11px; font-weight: 700; border: none;")
            return

        if self._is_vertex_mode():
            has_adc, _ = has_gcp_adc_credentials()
            proj = resolve_gcp_project(self._current_gcp_project())
            if has_adc and proj:
                self.lbl_key_badge.setText(f"☁️ ADC 就緒 ({proj}・尚未測試)")
                self.lbl_key_badge.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: 700; border: none;")
            elif has_adc:
                self.lbl_key_badge.setText("⚠️ 請填入 GCP 專案 ID")
                self.lbl_key_badge.setStyleSheet("color: #FBBF24; font-size: 11px; font-weight: 700; border: none;")
            else:
                self.lbl_key_badge.setText("⚠️ 尚未 gcloud ADC 登入")
                self.lbl_key_badge.setStyleSheet("color: #FBBF24; font-size: 11px; font-weight: 700; border: none;")
            return

        typed = (raw_txt or "").strip()
        eff = resolve_gemini_api_key(typed)
        if typed:
            self.lbl_key_badge.setText("🔑 已填入 Key（尚未測試）")
            self.lbl_key_badge.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: 700; border: none;")
        elif eff:
            self.lbl_key_badge.setText("🔑 偵測到環境變數 Key（尚未測試）")
            self.lbl_key_badge.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: 700; border: none;")
        else:
            self.lbl_key_badge.setText("⚠️ 尚未設定 Key")
            self.lbl_key_badge.setStyleSheet("color: #FBBF24; font-size: 11px; font-weight: 700; border: none;")

    def _on_key_edited(self, txt: str):
        self._refresh_key_badge(txt, verified=None)
        if self._on_key_changed is not None:
            self._on_key_changed(txt.strip())

    def _toggle_key_visibility(self):
        if self.ent_api_key.echoMode() == QLineEdit.EchoMode.Password:
            self.ent_api_key.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self.ent_api_key.setEchoMode(QLineEdit.EchoMode.Password)

    def _set_status(self, msg: str, color: str = "#94A3B8"):
        self.lbl_status.setText(msg)
        self.lbl_status.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _set_busy(self, busy: bool):
        self._busy = busy
        for b in (
            self.btn_test_vertex,
            self.btn_test_key,
            self.btn_translate,
            self.btn_proofread,
            self.btn_gen_art,
            self.btn_gen_yt,
        ):
            b.setEnabled(not busy)
        has_aud = bool(self._audio_path and os.path.exists(self._audio_path))
        self.btn_gemini_asr.setEnabled((not busy) and has_aud)

    def _run_bg(self, kind: str, fn: Callable[[], object]):
        if self._busy:
            return
        self._set_busy(True)

        def _worker():
            try:
                res = fn()
                self._taskDoneSig.emit(kind, res)
            except Exception as exc:
                from core.gemini_studio import _format_friendly_api_error
                self._taskErrSig.emit(kind, _format_friendly_api_error(exc))

        self._threading.Thread(target=_worker, daemon=True).start()

    def _start_test_connection(self):
        from core.gemini_studio import test_gemini_connection
        key = self._current_key()
        akw = self._auth_kwargs()
        ep_txt = "Vertex AI (GCP)" if akw["use_vertexai"] else "Gemini API Key"
        self._set_status(f"🔌 正在測試 {ep_txt} 連線...", "#38BDF8")
        self._run_bg("test", lambda: test_gemini_connection(key, **akw))

    def _start_translate(self):
        from core.gemini_studio import translate_lyrics_bilingual
        key = self._current_key()
        akw = self._auth_kwargs()
        target = self.cb_bi_lang.currentText()
        self._run_bg(
            "translate",
            lambda: translate_lyrics_bilingual(
                self._raw_lyrics,
                target_label=target,
                api_key=key,
                song_title=self._song_title,
                progress_callback=lambda m: self._statusSig.emit(m, "#38BDF8"),
                **akw,
            ),
        )

    def _start_proofread(self):
        from core.gemini_studio import proofread_lyrics_with_gemini
        key = self._current_key()
        akw = self._auth_kwargs()
        aud = self._audio_path if self.chk_proof_audio.isChecked() else ""
        self._run_bg(
            "proofread",
            lambda: proofread_lyrics_with_gemini(
                self._raw_lyrics,
                api_key=key,
                audio_path=aud,
                song_title=self._song_title,
                progress_callback=lambda m: self._statusSig.emit(m, "#38BDF8"),
                **akw,
            ),
        )

    def _start_gemini_transcribe(self):
        from core.gemini_studio import transcribe_lyrics_with_gemini
        key = self._current_key()
        akw = self._auth_kwargs()
        self._run_bg(
            "transcribe",
            lambda: transcribe_lyrics_with_gemini(
                audio_path=self._audio_path,
                api_key=key,
                existing_subtitles=self._existing_subtitles,
                song_title=self._song_title,
                language_hint=self._language_hint,
                progress_callback=lambda m: self._statusSig.emit(m, "#38BDF8"),
                **akw,
            ),
        )

    def _start_generate_art(self):
        from core.gemini_studio import generate_mv_artwork
        key = self._current_key()
        akw = self._auth_kwargs()
        tgt_txt = self.cb_art_target.currentText()
        ar = "9:16" if "9:16" in tgt_txt else ("1:1" if "1:1" in tgt_txt else "16:9")
        self._generated_art_target = ar
        st_lbl = self.cb_art_style.currentText()
        note = self.ent_art_note.text().strip()
        self._run_bg(
            "art",
            lambda: generate_mv_artwork(
                song_title=self._song_title,
                raw_lyrics=self._raw_lyrics,
                aspect_ratio=ar,
                art_style_label=st_lbl,
                custom_prompt=note,
                output_dir=self._output_dir,
                api_key=key,
                progress_callback=lambda m: self._statusSig.emit(m, "#38BDF8"),
                **akw,
            ),
        )

    def _start_generate_yt(self):
        from core.gemini_studio import generate_youtube_metadata
        key = self._current_key()
        akw = self._auth_kwargs()
        self._run_bg(
            "yt",
            lambda: generate_youtube_metadata(
                song_title=self._song_title,
                raw_lyrics=self._raw_lyrics,
                api_key=key,
                progress_callback=lambda m: self._statusSig.emit(m, "#38BDF8"),
                **akw,
            ),
        )

    def _on_task_done(self, kind: str, payload):
        self._set_busy(False)
        if kind == "test":
            ok, msg = payload
            self._refresh_key_badge(self._current_key(), verified=bool(ok))
            self._set_status(f"✅ {msg}" if ok else f"❌ {msg}", "#34D399" if ok else "#FB7185")
        elif kind == "translate":
            new_text, cnt = payload
            self._pending_lyrics_text = new_text
            self._pending_lyrics_label = f"雙語翻譯（{cnt} 句）"
            self.txt_lrc_preview.setPlainText(new_text)
            self.btn_apply_lrc.setEnabled(True)
            self._set_status(f"✨ 雙語翻譯完成（共 {cnt} 句），請預覽後點擊「套用結果至歌詞編輯框」", "#34D399")
        elif kind == "proofread":
            new_text, changes = payload
            self._pending_lyrics_text = new_text
            self._pending_lyrics_label = f"AI 校詞（修正 {len(changes)} 處）"
            if changes:
                diff_lines = [f"✨ 共偵測到 {len(changes)} 處可修正錯字：\n"]
                for ch in changes:
                    rsn = f"（{ch['reason']}）" if ch.get("reason") else ""
                    diff_lines.append(f"  第 {ch['line_no']} 行：{ch['old']}  →  {ch['new']} {rsn}")
                diff_lines.append("\n--- 修正後完整預覽 ---\n" + new_text)
                self.txt_lrc_preview.setPlainText("\n".join(diff_lines))
                self.btn_apply_lrc.setEnabled(True)
                self._set_status(f"✨ AI 校詞完成：找到 {len(changes)} 處錯字修正建議", "#34D399")
            else:
                self.txt_lrc_preview.setPlainText("✅ AI 檢查完畢：目前歌詞用字皆已正確流暢，無需修改！")
                self.btn_apply_lrc.setEnabled(False)
                self._set_status("✅ 校對完成：目前歌詞沒有發現錯字", "#34D399")
        elif kind == "transcribe":
            self._set_status("🎙️ Gemini 聽歌辨識完成，正在開啟核對視窗...", "#34D399")
            if self._on_transcribe_ready is not None:
                self.accept()
                self._on_transcribe_ready(payload)
        elif kind == "art":
            out_path, used_prompt = payload
            self._generated_art_path = out_path
            pix = QPixmap(out_path)
            if not pix.isNull():
                scaled = pix.scaled(420, 220, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.lbl_art_preview.setPixmap(scaled)
            else:
                self.lbl_art_preview.setText(f"已生成圖片：{out_path}")
            self.lbl_art_preview.setToolTip(f"儲存路徑：{out_path}\nPrompt：{used_prompt}")
            self.btn_apply_art.setEnabled(True)
            self._set_status(f"🎨 視覺圖已生成：{os.path.basename(out_path)}（可點下方套用）", "#34D399")
        elif kind == "yt":
            titles = payload.get("titles") or []
            desc = payload.get("description") or ""
            tags = " ".join(payload.get("hashtags") or [])
            pin = payload.get("pinned_comment") or ""
            blocks = [
                "【推薦標題（3 選 1）】",
                *[f"  {i}. {t}" for i, t in enumerate(titles, start=1)],
                "",
                "【影片簡介】",
                desc,
                "",
                "【熱門 Hashtags】",
                tags,
                "",
                "【推薦置頂互動留言】",
                pin,
            ]
            self.txt_yt_out.setPlainText("\n".join(blocks))
            self.btn_copy_yt.setEnabled(True)
            self._set_status("📝 YouTube / Shorts 發布文案生成完成！", "#34D399")

    def _on_task_error(self, kind: str, err_msg: str):
        self._set_busy(False)
        self._set_status(f"❌ 執行失敗：{err_msg}", "#FB7185")

    def _apply_pending_lyrics(self):
        if self._pending_lyrics_text and self._on_apply_lyrics is not None:
            self._on_apply_lyrics(self._pending_lyrics_text, self._pending_lyrics_label)
            self._raw_lyrics = self._pending_lyrics_text
            self.btn_apply_lrc.setEnabled(False)
            self._set_status(f"✅ 已套用「{self._pending_lyrics_label}」至工作室歌詞框！", "#34D399")

    def _apply_generated_art(self):
        if self._generated_art_path and os.path.exists(self._generated_art_path) and self._on_apply_artwork is not None:
            self._on_apply_artwork(self._generated_art_path, self._generated_art_target)
            self._set_status("✅ 已將生成圖片套用至工作室畫布並自動配對主題色！", "#34D399")

    def _copy_yt_text(self):
        txt = self.txt_yt_out.toPlainText().strip()
        if not txt:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
            self._set_status("📋 已複製全部發布文案至剪貼簿！", "#34D399")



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
        self.setStyleSheet(STUDIO_QSS)
        self._library = library
        self._on_save_current = on_save_current
        self._on_load_project = on_load_project
        self._on_enqueue_project = on_enqueue_project
        self._items: List[Dict] = []

        lay = QVBoxLayout(self)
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
        self.setStyleSheet(STUDIO_QSS)
        self._queue = queue
        self._render_fn = render_fn
        self._on_add_current = on_add_current
        self._cancel_ev = threading.Event()
        self._running = False

        self._progSig.connect(self._on_prog)
        self._doneSig.connect(self._on_done)

        lay = QVBoxLayout(self)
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

        self.pbar = QProgressBar()
        self.pbar.setRange(0, 1000)
        self.pbar.setValue(0)
        self.pbar.setTextVisible(False)
        self.pbar.setFixedHeight(8)
        lay.addWidget(self.pbar)

        self.lbl_status = QLabel("就緒 — 可加入多首歌曲後一鍵開始依序渲染。")
        self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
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

        btn_close = QPushButton("關閉")
        btn_close.setProperty("variant", "ghost")
        btn_close.setFixedHeight(34)
        btn_close.clicked.connect(self.accept)
        bot.addWidget(btn_close)
        lay.addLayout(bot)

        self._refresh()

    def _refresh(self):
        icon_map = {
            "pending": "⏳ 等待",
            "running": "⚡ 渲染中",
            "done": "✅ 完成",
            "error": "❌ 失敗",
            "cancelled": "⏹ 已取消",
        }
        self.list_w.clear()
        for j in self._queue.jobs:
            st = icon_map.get(j.get("status", "pending"), "⏳")
            dual = "（主片+9:16）" if j.get("short_job") else "（主片）"
            err = f" — {j['error'][:40]}" if j.get("error") else ""
            self.list_w.addItem(f"{st}  |  {j['title']} {dual}  →  {os.path.basename(j['output_path'])}{err}")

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
        self._running = True
        self._cancel_ev.clear()
        self.btn_run.setEnabled(False)
        self.btn_add_cur.setEnabled(False)
        self.btn_rm.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.pbar.setValue(0)

        def _worker():
            res = self._queue.run_all(
                self._render_fn,
                cancel_event=self._cancel_ev,
                progress_cb=lambda j_i, tot, ov, msg: self._progSig.emit(j_i, ov, msg),
            )
            self._doneSig.emit(res)

        threading.Thread(target=_worker, daemon=True).start()

    def _cancel_batch(self):
        self._cancel_ev.set()
        self.lbl_status.setText("⏹ 正在中止批次渲染...")

    def _on_prog(self, _j_i: int, overall_pct: float, msg: str):
        self.pbar.setValue(int(max(0.0, min(100.0, overall_pct)) * 10))
        self.lbl_status.setText(msg)
        self._refresh()

    def _on_done(self, res: dict):
        self._running = False
        self.btn_run.setEnabled(True)
        self.btn_add_cur.setEnabled(True)
        self.btn_rm.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self._refresh()
        if res.get("cancelled"):
            self.lbl_status.setText(f"⏹ 批次渲染已中止（已完成 {res.get('done', 0)} 首）")
        else:
            self.pbar.setValue(1000)
            self.lbl_status.setText(f"🎉 批次渲染結束：成功 {res.get('done', 0)} 首、失敗 {res.get('failed', 0)} 首！")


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
        self.setStyleSheet(STUDIO_QSS)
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

        lay = QVBoxLayout(self)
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
