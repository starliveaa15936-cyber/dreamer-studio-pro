"""Shared controls for the desktop editing workspace. Colours and icons come from ui_theme."""

from PyQt6 import sip
from PyQt6.QtCore import QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QPainter, QPen
from PyQt6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea, QSizePolicy, QToolButton,
                             QVBoxLayout, QWidget)

import ui_theme as theme


def later(owner, action):
    """Do something once the present event is handled, unless ``owner`` is closed by then."""
    QTimer.singleShot(0, lambda: None if sip.isdeleted(owner) else action())


def nav_button(name, callback):
    b = QToolButton()
    b.setObjectName("NavTab")
    b.setText(name)
    b.setCheckable(True)
    b.setFixedHeight(52)
    b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    b.setIcon(theme.icon(name, checked=theme.TEXT))
    b.setIconSize(QSize(20, 20))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(callback)
    return b


class ElementRow(QFrame):
    """One thing that can appear in the picture: its name opens the settings, its switch shows or hides it.

    The wide video and the vertical short keep separate switches, so a row may hold one of each. ``short=False``
    means the short has no switch for it: it is always there.
    """

    def __init__(self, name, kind, open_settings, wide=None, short=None, state=None, modes=("main", "short")):
        super().__init__()
        self.kind = kind  # What selecting this row selects.
        self.setObjectName("ElementRow")
        self.modes = modes
        self.switches = {"main": wide, "short": wide if short is None else short}
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 12, 4)
        row.setSpacing(8)
        self.button = QPushButton(name)
        self.button.setProperty("variant", "ghost")
        self.button.setProperty("rowName", True)
        self.button.setToolTip(f"開啟「{name}」的設定")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(open_settings)
        row.addWidget(self.button, 1)
        if state is not None:
            row.addWidget(state)
        for kind, switch in (("主片", wide), ("短片", short)):
            if switch:
                switch.setText("")
                switch.setAccessibleName(f"{name}（{kind}）")
                row.addWidget(switch)

    def set_mode(self, mode):
        self.setVisible(mode in self.modes)
        for switch in {s for s in self.switches.values() if s}:
            switch.setVisible(switch is self.switches[mode])

    def set_selected(self, on):
        if self.property("selected") != on:
            self.setProperty("selected", on)
            self.style().unpolish(self)
            self.style().polish(self)


def _paint_card(widget, icon, title, detail, selected, hover):
    p = QPainter(widget)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    box = QRectF(widget.rect()).adjusted(1, 1, -1, -1)
    line = theme.ACCENT if selected or widget.hasFocus() else theme.LINE if hover else theme.RAISED
    p.setPen(QPen(theme.color(line), 1.6))
    p.setBrush(theme.color(theme.RAISED))
    p.drawRoundedRect(box, theme.PANEL_RADIUS, theme.PANEL_RADIUS)
    on = widget.isEnabled()
    theme.draw_icon(p, icon, QRectF(16, widget.height() / 2 - 16, 32, 32),
                    theme.DISABLED if not on else theme.ACCENT if selected else theme.HINT)
    room = widget.width() - 64 - 12
    top = widget.height() / 2 - 22
    p.setPen(theme.color(theme.TEXT if on else theme.DISABLED))
    p.setFont(theme.font(theme.BASE, bold=True))
    p.drawText(QRectF(64, top, room, 22), Qt.AlignmentFlag.AlignVCenter, title)
    p.setPen(theme.color(theme.HINT if on else theme.DISABLED))
    p.setFont(theme.font())
    detail = p.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, int(room))
    p.drawText(QRectF(64, top + 22, room, 22), Qt.AlignmentFlag.AlignVCenter, detail)


class ChoiceCard(QCheckBox):
    """A check box drawn as a card, for choosing what to export."""

    def __init__(self, icon, title, detail):
        super().__init__(title)
        self._icon = icon
        self.setMinimumSize(200, 72)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_detail(detail)

    def set_detail(self, detail):
        self._detail = detail
        self.setAccessibleDescription(detail)
        self.update()

    def sizeHint(self):
        return QSize(280, 72)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        _paint_card(self, self._icon, self.text(), self._detail, self.isChecked(), self.underMouse())


class MenuCard(QPushButton):
    """Looks like a ChoiceCard but opens a menu."""

    def __init__(self, icon, title, detail):
        super().__init__(title)
        self._icon, self._detail = icon, detail
        self.setFixedHeight(72)
        self.setMinimumWidth(200)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        _paint_card(self, self._icon, self.text(), self._detail, False, self.underMouse())
        p = QPainter(self)
        theme.draw_icon(p, "chevron-down", QRectF(self.width() - 30, self.height() / 2 - 8, 16, 16), theme.TEXT_2)


def field_row(label, *widgets):
    """A caption with its controls on one line."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    caption = QLabel(label)
    caption.setObjectName("FieldLabel")
    row.addWidget(caption)
    for w in widgets:
        row.addWidget(w, 1 if w.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Fixed else 0)
    return box


def stacked(label, *widgets, value=None):
    """A caption above its controls, for the narrow settings panel. ``value`` stands at the right of the caption."""
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    head = QHBoxLayout()
    caption = QLabel(label)
    caption.setObjectName("FieldLabel")
    head.addWidget(caption, 1)
    if value is not None:
        head.addWidget(value)
    lay.addLayout(head)
    lay.addWidget(line(*widgets))
    return box


def line(*widgets):
    """Controls next to each other. Buttons keep their own size, unless there is nothing else in the row."""
    only_buttons = all(isinstance(w, QPushButton) for w in widgets)
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    for w in widgets:
        if isinstance(w, QLayout):
            row.addLayout(w, 1)
        else:
            row.addWidget(w, 1 if only_buttons or not isinstance(w, QPushButton) else 0)
    return box


def hint(text=""):
    label = QLabel(text)
    label.setObjectName("MutedHint")
    label.setWordWrap(True)
    return label


class SelectionPanel(QScrollArea):
    """The settings of one selected thing: the common ones in sight, the rest behind 「進階設定」."""

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 4, 8)
        lay.setSpacing(12)
        self.common = QVBoxLayout()
        self.common.setSpacing(12)
        lay.addLayout(self.common)
        self.more_button = theme.fold(QPushButton(), False, "進階設定")
        self.more_button.setProperty("variant", "ghost")
        self.more_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_button.clicked.connect(lambda: self.unfold(self.more.isHidden()))
        lay.addWidget(self.more_button)
        self.more = QWidget()
        self.rest = QVBoxLayout(self.more)
        self.rest.setContentsMargins(0, 0, 0, 0)
        self.rest.setSpacing(12)
        self.more.hide()
        lay.addWidget(self.more)
        lay.addStretch()
        self.setWidget(body)
        self._wide_only = []
        self._open = False

    def add(self, *widgets):
        for w in widgets:
            self.common.addWidget(w)

    def add_more(self, *widgets, title="", wide_only=False):
        """Put settings behind 「進階設定」. ``wide_only`` ones do nothing for the vertical short."""
        if title:
            head = QLabel(title)
            head.setObjectName("CardTitle")
            widgets = (head, *widgets)
        for w in widgets:
            self.rest.addWidget(w)
        if wide_only:
            self._wide_only += widgets

    def unfold(self, opened=True):
        self._open = opened
        theme.fold(self.more_button, opened, "進階設定")
        self.set_mode(None)

    def set_mode(self, mode):
        """``mode`` is "main", "short" or None to keep the present one."""
        if mode is not None:
            for w in self._wide_only:
                w.setVisible(mode == "main")
        filled = any(not self.rest.itemAt(i).widget().isHidden() for i in range(self.rest.count()))
        self.more_button.setVisible(filled)
        self.more.setVisible(filled and self._open)

    def holds_more(self, widget):
        return self.more.isAncestorOf(widget)

    def is_wide_only(self, widget):
        return any(w.isAncestorOf(widget) for w in self._wide_only)
