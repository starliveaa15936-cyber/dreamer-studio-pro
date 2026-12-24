"""Reference windows opened from the main menu."""

from PyQt6.QtWidgets import QDialog, QGridLayout, QLabel

import ui_theme as theme
from ui_tools import tool_layout

SHORTCUTS = (
    ("播放", (("空白鍵", "播放或暫停"), ("← / →", "倒退或前進 2 秒"))),
    ("歌詞", (("F2", "把目前這行打上播放時間"), ("Ctrl + I", "在播放位置插入歌詞"))),
    ("時間軸片段（先點一下影片軌）", (
        ("Ctrl + B", "在播放位置分割"), ("Ctrl + C / Ctrl + V", "複製、貼上"), ("Ctrl + D", "在後方再製一份"), ("Del", "刪除"),
        ("Ctrl + L", "鎖定或解鎖"), ("Ctrl + G / Ctrl + Shift + G", "群組、解散"),
        ("Alt + ← / Alt + →", "往前或往後移動一鏡"), ("Ctrl + A", "全選"), ("Esc", "取消選取，回到整支影片的設定"),
        ("拖曳時按住 Alt", "暫停吸附"))),
    ("覆蓋與音效片段", (("Ctrl + D", "再製一份"), ("Del", "刪除"))),
    ("時間軸檢視", (("滾輪", "縮放"), ("Shift + 滾輪", "左右移動"))),
    ("整個專案", (("Ctrl + Z", "復原"), ("Ctrl + Y / Ctrl + Shift + Z", "重做"))),
)


def shortcuts_dialog(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("快捷鍵")
    dialog.resize(520, 620)
    lay = tool_layout(dialog, "說明", "快捷鍵")
    grid = QGridLayout()
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(8)
    grid.setColumnStretch(1, 1)
    line = 0
    for title, keys in SHORTCUTS:
        head = QLabel(title)
        head.setStyleSheet(theme.text(theme.TEXT, theme.BASE, bold=True, extra=" padding-top: 8px;"))
        grid.addWidget(head, line, 0, 1, 2)
        line += 1
        for key, does in keys:
            left = QLabel(key)
            left.setStyleSheet(theme.text(theme.TEXT_2))
            right = QLabel(does)
            right.setStyleSheet(theme.text(theme.HINT))
            grid.addWidget(left, line, 0)
            grid.addWidget(right, line, 1)
            line += 1
    lay.addLayout(grid)
    lay.addStretch()
    return dialog
