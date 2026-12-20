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


TOOL_QSS = """
QDialog#StudioTool, QWidget#ToolBody, QScrollArea#ToolCanvas {
    background:#181A1F; color:#F1F2F5; border:0;
    font-family:"Microsoft JhengHei UI","Segoe UI";font-size:12px;
}
QFrame#ToolHeader {background:#20222B;border:0;border-bottom:1px solid #353844;}
QLabel#ToolSection {color:#BEB1FF;font-weight:700;background:transparent;}
QLabel#ToolTitle {color:#F4F3FC;font-size:16px;font-weight:700;background:transparent;}
#ToolBody QLineEdit, #ToolBody QComboBox, #ToolBody QAbstractSpinBox,
#ToolBody QPlainTextEdit, #ToolBody QTextEdit, #ToolBody QAbstractItemView {
    background:#111318; color:#E7E8F2; border:1px solid #393D49;
    border-radius:5px; padding:4px; selection-background-color:#514683;
    alternate-background-color:#1C1E27;
}
#ToolBody QLineEdit:focus, #ToolBody QComboBox:focus, #ToolBody QAbstractSpinBox:focus,
#ToolBody QPlainTextEdit:focus, #ToolBody QTextEdit:focus,
#ToolBody QAbstractItemView:focus {border:1px solid #9A88FF;}
#ToolBody QHeaderView::section {background:#292C37;color:#D9DBE9;padding:6px;border:0;}
#ToolBody QListWidget::item, #ToolBody QTreeWidget::item {padding:5px;}
#ToolBody QAbstractItemView::item:selected {background:#463D70;color:white;}
#ToolBody QPushButton {background:#282B36;color:#ECECF6;border:1px solid #414553;
    padding:5px 10px;border-radius:6px;font-weight:600;}
#ToolBody QPushButton[variant="cyan"], #ToolBody QPushButton[variant="primary"],
#ToolBody QPushButton#generate {background:#7157DF;color:white;border-color:#8975E9;}
#ToolBody QPushButton[variant="indigo"], #ToolBody QPushButton[variant="teal"] {
    color:#DBD3FF;background:#352E56;border-color:#514677;}
#ToolBody QPushButton[variant="danger"] {background:#47252E;color:#FFB7C4;border-color:#773A49;}
#ToolBody QPushButton:hover:enabled {background:#524780;}
#ToolBody QPushButton:focus {border:1px solid #C6BBFF;}
#ToolBody QPushButton:disabled {background:#20222A;color:#858A9A;border-color:#30333B;}
#ToolBody QSlider::sub-page:horizontal, #ToolBody QProgressBar::chunk {background:#8B7CFF;}
#ToolBody QScrollArea {border:0;}
"""


def tool_layout(dialog, section, title):
    """Shared header and scrollable contents, preserving each tool's signals."""
    from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

    dialog.setObjectName("StudioTool")
    dialog.setStyleSheet(TOOL_QSS)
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
