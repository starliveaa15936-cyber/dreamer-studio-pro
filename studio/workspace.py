"""Shared controls for the desktop editing workspace. Colours and icons come from ui_theme."""

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QPainter, QPen
from PyQt6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton, QWidget)

import ui_theme as theme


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

    The wide video and the vertical short keep separate switches, so a row may hold one of each.
    """

    def __init__(self, name, open_settings, wide=None, short=None, state=None, modes=("main", "short")):
        super().__init__()
        self.setObjectName("ElementRow")
        self.modes = modes
        self.switches = {"main": wide, "short": short or wide}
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
            if switch is not None:
                switch.setText("")
                switch.setAccessibleName(f"{name}（{kind}）")
                row.addWidget(switch)

    def set_mode(self, mode):
        self.setVisible(mode in self.modes)
        for switch in {s for s in self.switches.values() if s is not None}:
            switch.setVisible(switch is self.switches[mode])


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
