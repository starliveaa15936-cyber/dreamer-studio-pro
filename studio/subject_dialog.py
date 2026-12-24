"""Shows where the opening's camera aims in each picture, and lets the user move it."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

import ui_theme as theme
from core.cinematic.subject import detect, picture_id, subject_of
from core.still import open_still
from ui_tools import tool_layout


def load(path, side):
    image = open_still(path, side)
    image.thumbnail((side, side), Image.Resampling.LANCZOS)
    data = image.tobytes()
    return QPixmap.fromImage(QImage(data, image.width, image.height, image.width * 3,
                                    QImage.Format.Format_RGB888).copy())


class SubjectView(QWidget):
    """One picture with a ring around its subject. Click, drag or use the arrow keys to move the ring."""

    moved = pyqtSignal(float, float)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 260)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("主角位置")
        self.picture = QPixmap()
        self.subject = None

    def show_picture(self, picture, subject):
        self.picture, self.subject = picture, subject
        self.update()

    def area(self):
        size = self.picture.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.DEEP))
        if self.picture.isNull():
            return
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = self.area()
        p.drawPixmap(area, self.picture, QRectF(self.picture.rect()))
        if self.subject is None:
            return
        centre = QPointF(area.x() + self.subject.x * area.width(), area.y() + self.subject.y * area.height())
        r = max(14.0, self.subject.size * area.height() * .6)
        colour = theme.ACCENT if self.subject.trust >= 1 else theme.WHITE
        for tone, width in ((Qt.GlobalColor.black, 5), (colour, 2.5)):
            p.setPen(QPen(QColor(tone), width))
            p.drawEllipse(centre, r, r)
            p.drawLine(centre - QPointF(6, 0), centre + QPointF(6, 0))
            p.drawLine(centre - QPointF(0, 6), centre + QPointF(0, 6))
        if self.hasFocus():
            p.setPen(QPen(QColor(theme.ACCENT), 1))
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def _point(self, event):
        area = self.area()
        if self.picture.isNull() or not area.width():
            return
        x = (event.position().x() - area.x()) / area.width()
        y = (event.position().y() - area.y()) / area.height()
        self.moved.emit(min(1., max(0., x)), min(1., max(0., y)))

    def mousePressEvent(self, event):
        # A click on the empty margin is not a position in the picture.
        self.dragging = event.button() == Qt.MouseButton.LeftButton and self.area().contains(event.position())
        if self.dragging:
            self._point(event)

    def mouseMoveEvent(self, event):
        if getattr(self, "dragging", False) and event.buttons() & Qt.MouseButton.LeftButton:
            self._point(event)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: (-.01, 0), Qt.Key.Key_Right: (.01, 0),
                Qt.Key.Key_Up: (0, -.01), Qt.Key.Key_Down: (0, .01)}.get(event.key())
        if step is None or self.subject is None:
            return super().keyPressEvent(event)
        self.moved.emit(min(1., max(0., self.subject.x + step[0])), min(1., max(0., self.subject.y + step[1])))


class SubjectDialog(QDialog):
    def __init__(self, parent, paths, marks):
        super().__init__(parent)
        self.setWindowTitle("主角位置")
        self.resize(940, 620)
        self.paths = [Path(p) for p in paths]
        self.marks = {key: list(point) for key, point in marks.items()}
        lay = tool_layout(self, "電影前奏", "主角位置")
        note = QLabel("鏡頭會對準圓圈，歌名會避開它。位置不對時，直接在圖上點主角的臉。")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.list = QListWidget()
        self.list.setAccessibleName("前奏圖片")
        self.list.setIconSize(QSize(96, 54))
        self.list.setFixedWidth(232)
        for path in self.paths:
            item = QListWidgetItem(path.name)
            item.setToolTip(path.name)
            self.list.addItem(item)
        row.addWidget(self.list)
        side = QVBoxLayout()
        side.setSpacing(8)
        self.view = SubjectView()
        side.addWidget(self.view, 1)
        self.state = QLabel()
        self.state.setWordWrap(True)
        side.addWidget(self.state)
        row.addLayout(side, 1)
        lay.addLayout(row, 1)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.auto = QPushButton("這張恢復自動")
        self.auto.clicked.connect(self.clear_one)
        self.auto_all = QPushButton("全部恢復自動")
        self.auto_all.clicked.connect(self.clear_all)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        self.apply = QPushButton("套用")
        self.apply.setProperty("variant", "primary")
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.accept)
        for b in (self.auto, self.auto_all):
            foot.addWidget(b)
        foot.addStretch()
        for b in (cancel, self.apply):
            foot.addWidget(b)
        lay.addLayout(foot)
        self.view.moved.connect(self.place)
        self.list.currentRowChanged.connect(self.show_row)
        self._next = 0
        self._timer = QTimer(self)  # One picture at a time keeps the window responsive.
        self._timer.timeout.connect(self._load_next)
        self._timer.start(0)
        self.finished.connect(lambda *_: self._timer.stop())
        self.list.setCurrentRow(0)

    def _load_next(self):
        if self._next >= len(self.paths):
            self._timer.stop()
            return
        n, self._next = self._next, self._next + 1
        try:
            self.list.item(n).setIcon(QIcon(load(self.paths[n], 192)))
        except (OSError, ValueError):
            pass
        self._caption(n)

    def _caption(self, n):
        path = self.paths[n]
        try:
            kind = "手動" if picture_id(path) in self.marks else "自動" if detect(path).trust else "看不出主角"
        except (OSError, ValueError):
            kind = "無法讀取"
        self.list.item(n).setText(f"{path.name}\n{kind}")
        return kind

    def show_row(self, n):
        if n < 0:
            return
        try:
            self.view.show_picture(load(self.paths[n], 1400), None)
        except (OSError, ValueError):
            self.view.show_picture(QPixmap(), None)
        self._refresh(n)

    def _refresh(self, n):
        kind = self._caption(n)
        try:
            self.view.subject = subject_of(self.paths[n], self.marks) if kind != "無法讀取" else None
        except (OSError, ValueError):  # Marked before it was damaged.
            kind, self.view.subject = "無法讀取", None
            self.list.item(n).setText(f"{self.paths[n].name}\n{kind}")
        if kind == "無法讀取":
            self.state.setText("這張圖片無法讀取。")
        else:
            self.state.setText({"手動": "手動指定的位置。", "自動": "自動找到的位置。",
                                "看不出主角": "這張看不出主角，鏡頭會取中間較寬的範圍。"}[kind])
        self.view.update()
        self.view.setEnabled(kind != "無法讀取")
        self.auto.setEnabled(kind == "手動")
        self.auto_all.setEnabled(bool(self.marks))

    def place(self, x, y):
        n = self.list.currentRow()
        self.marks[picture_id(self.paths[n])] = [round(x, 4), round(y, 4)]
        self._refresh(n)

    def clear_one(self):
        n = self.list.currentRow()
        self.marks.pop(picture_id(self.paths[n]), None)
        self._refresh(n)

    def clear_all(self):
        self.marks.clear()
        for n in range(self._next):
            self._caption(n)
        self._refresh(self.list.currentRow())
