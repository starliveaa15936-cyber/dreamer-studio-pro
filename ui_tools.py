"""Shared desktop tool surfaces."""

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtWidgets import QScrollArea


class ToolCanvas(QScrollArea):
    """Keep every tool reachable on a small display or at high display scaling."""

    def sizeHint(self):
        w = self.widget()
        hint = (w.sizeHint() if w is not None else super().sizeHint()) + QSize(4, 4)
        scr = self.screen()
        if scr is None:
            return hint
        screen = scr.availableGeometry()
        return hint.boundedTo(
            QSize(max(320, screen.width() - 72), max(180, screen.height() - 140))
        )


def tool_layout(dialog, section, title):
    """Shared header and scrollable contents, preserving each tool's signals."""
    from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

    dialog.setObjectName("StudioTool")
    shell = QVBoxLayout(dialog)
    shell.setContentsMargins(0, 0, 0, 0)
    shell.setSpacing(0)
    header = QFrame()
    header.setObjectName("ToolHeader")
    row = QHBoxLayout(header)
    row.setContentsMargins(16, 11, 16, 11)
    row.setSpacing(12)
    category = QLabel(section)
    category.setObjectName("ToolSection")
    row.addWidget(category)
    label = QLabel(title)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName("ToolTitle")
    row.addWidget(label, 1)
    shell.addWidget(header)
    scroll = ToolCanvas()
    scroll.setObjectName("ToolCanvas")
    scroll.setWidgetResizable(True)
    body = QWidget()
    body.setObjectName("ToolBody")
    layout = QVBoxLayout(body)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    scroll.setWidget(body)
    shell.addWidget(scroll, 1)
    dialog.setSizeGripEnabled(True)
    return layout
