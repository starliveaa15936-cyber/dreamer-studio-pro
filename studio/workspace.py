"""Shared controls and palette for the desktop editing workspace."""

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import QToolButton

PATHS = {
    "素材": "M3 5h7l2 3h9v12H3z M3 11h18",
    "歌詞": "M5 4h14v16H5z M8 8h8 M8 12h8 M8 16h5",
    "視覺": "M3 4h18v16H3z M3 17l6-6 4 4 3-3 5 5 M15 8h2",
    "排版": "M4 4h16v16H4z M4 10h16 M10 10v10",
    "短片": "M6 2h12v20H6z M10 9l4 3-4 3z",
    "合輯": "M3 6h18v14H3z M6 3h12 M10 10l5 3-5 3z",
    "片段": "M3 5h18v14H3z M8 5v14 M16 5v14 M11 9l3 3-3 3z",
    "匯出": "M5 14v6h14v-6 M12 16V3 M7 8l5-5 5 5",
}


def nav_button(name, callback):
    b = QToolButton()
    b.setText(name)
    b.setCheckable(True)
    b.setFixedSize(54, 48)
    b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    icon = QIcon()
    for state, color in [(QIcon.State.Off, "#AAB3C7"), (QIcon.State.On, "#C5B9FF")]:
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24"><path fill="none" stroke="{color}" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" d="{PATHS[name]}"/></svg>'
        pix = QPixmap()
        pix.loadFromData(svg.encode(), "SVG")
        icon.addPixmap(pix, QIcon.Mode.Normal, state)
    b.setIcon(icon)
    b.setIconSize(QSize(20, 20))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(callback)
    return b


WORKSPACE_QSS = """
#RootShell {background:#101114; color:#F1F2F5;}
#RootShell, #RootShell QWidget {font-family:"Microsoft JhengHei UI","Segoe UI";font-size:12px;}
#RootShell QFrame#TitleBar, #RootShell QFrame#InspectorPane, #MediaShelf, #Rail {background:#181A1F;border:0;}
#RootShell QFrame#StagePane, #RootShell QFrame#TimelineDock {background:#101114;border:0;}
#RootShell QFrame#StudioCard, #RootShell QFrame#StudioCardAlt {background:#1E2028;border:1px solid #30343D;border-radius:8px;}
#RootShell QToolButton {background:transparent;color:#AAB3C7;border:0;border-radius:7px;}
#RootShell QToolButton:checked {background:#352E56;color:#E5DDFF;}
#RootShell QToolButton:hover, #RootShell QPushButton:hover {background:#36324B;}
#RootShell QPushButton[variant="primary"] {background:#7157DF;color:white;border:none;border-radius:6px;font-weight:bold;}
#RootShell QPushButton[variant="primary"]:hover {background:#886CF6;}
#RootShell QLineEdit, #RootShell QComboBox, #RootShell QDoubleSpinBox {background:#15171E;color:#E5E7F1;border:1px solid #353944;border-radius:5px;padding:4px;}
#RootShell QLineEdit:focus, #RootShell QDoubleSpinBox:focus {border-color:#8B7CFF;}
#RootShell QSplitter::handle {background:#292C34;}
#RootShell QSplitter::handle:hover {background:#8B7CFF;}
#RootShell QSlider::sub-page:horizontal {background:#8B7CFF;}
#RootShell QLabel[heading="true"] {font-size:15px;font-weight:700;color:#F4F3FC;}
#RootShell QListWidget {background:#13151B;border:0;border-radius:6px;}
#RootShell QListWidget::item {padding:4px;border-radius:5px;}
#RootShell QListWidget::item:selected {background:#403963;color:white;}
#RootShell QListWidget::item:hover {background:#302E40;}
"""
