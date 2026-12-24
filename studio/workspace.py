"""Shared controls for the desktop editing workspace. Colours and icons come from ui_theme."""

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import QToolButton

import ui_theme as theme


def nav_button(name, callback):
    b = QToolButton()
    b.setText(name)
    b.setCheckable(True)
    b.setFixedSize(56, 46)
    b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    b.setIcon(theme.icon(name, checked=theme.ON_SELECTED))
    b.setIconSize(QSize(20, 20))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(callback)
    return b
