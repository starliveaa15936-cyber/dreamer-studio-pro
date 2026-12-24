"""Check which file goes to which lyric line. The project only changes when Apply succeeds."""

import os

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QStandardItem, QStandardItemModel
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QTreeWidget, QTreeWidgetItem, QWidget,
)

import ui_theme as theme
from core.clip_track import clock_text
from core.lyric_match import arrange, match, natural
from core.lyrics_ops import strip_climax_marker
from studio.media_bin import kind, thumbnail
from ui_tools import tool_layout
from ui_widgets import PlainComboBox


class LyricMatchDialog(QDialog):
    def __init__(self, lane):
        super().__init__(lane)
        self.lane, self.w = lane, lane.studio
        self.setWindowTitle("依歌詞檔名排片")
        self.resize(1000, 640)
        self.lines = list(self.w._get_cached_subtitles()[0])
        self.chosen = {}  # Lines the user decided: {line: path, or "" for none}.
        self.result_track = None
        outer = tool_layout(self, "片段", "依歌詞檔名排片")
        row = QHBoxLayout()
        for title, action in (("加入檔案…", self.w.media_bin.choose), ("加入資料夾…", self.w.media_bin.folder)):
            button = QPushButton(title)
            button.clicked.connect(lambda _, act=action: (act(), self.rematch()))
            row.addWidget(button)
        row.addStretch()
        self.keep = QCheckBox("沒有素材的句子保留原本畫面")
        self.keep.setToolTip("關閉時，素材會一直播到下一個有素材的句子")
        self.keep.toggled.connect(self.refresh)
        row.addWidget(self.keep)
        outer.addLayout(row)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels(["時間", "歌詞", "素材", "狀態"])
        header = self.table.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        outer.addWidget(self.table, 1)
        self.files = QStandardItemModel(self)
        self.boxes, self.rows = [], []
        for i, (start, _, text) in enumerate(self.lines):
            words = strip_climax_marker(text)[0]
            item = QTreeWidgetItem([clock_text(start), words, "", ""])
            item.setToolTip(1, words)
            box = PlainComboBox()
            box.setModel(self.files)
            box.setSizeAdjustPolicy(PlainComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setAccessibleName(f"{words} 的素材")
            box.activated.connect(lambda _, n=i: self.choose(n))
            self.table.addTopLevelItem(item)
            holder = QWidget()
            inside = QHBoxLayout(holder)
            inside.setContentsMargins(0, 0, 8, 0)
            inside.addWidget(box)
            item.setSizeHint(2, QSize(0, theme.CONTROL_H + 12))  # The theme pads every row by 6.
            self.table.setItemWidget(item, 2, holder)
            self.rows.append(item)
            self.boxes.append(box)
        self.rest_title = QLabel()
        outer.addWidget(self.rest_title)
        self.rest = QListWidget()
        self.rest.setMaximumHeight(92)
        outer.addWidget(self.rest)
        self.note = QLabel()
        self.note.setWordWrap(True)
        outer.addWidget(self.note)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.apply_btn = QPushButton("套用至影像軌")
        self.apply_btn.setProperty("variant", "primary")
        self.apply_btn.clicked.connect(self.apply)
        row.addWidget(self.apply_btn)
        outer.addLayout(row)
        self.rematch()

    def rematch(self):
        paths = sorted((p for p in self.w.media_bin.paths if kind(p) != "音樂" and os.path.isfile(p)), key=natural)
        self.found, self.unused = match(paths, [line[2] for line in self.lines])
        self.files.clear()
        for name, path in [("不放素材", ""), *((os.path.basename(p), p) for p in paths)]:
            item = QStandardItem(name)
            item.setData(path, Qt.ItemDataRole.UserRole)
            item.setToolTip(path)
            self.files.appendRow(item)
        place = {path: n for n, path in enumerate(["", *paths])}
        self.chosen = {i: p for i, p in self.chosen.items() if p in place}
        for i, box in enumerate(self.boxes):
            box.setCurrentIndex(place[self.path_of(i)])
        self.refresh()

    def path_of(self, line):
        return self.chosen.get(line, self.found.get(line, ("", True))[0])

    def choose(self, line):
        path = self.boxes[line].currentData()
        if path != self.path_of(line) or not self.found.get(line, ("", True))[1]:
            self.chosen[line] = path  # Picking the suggested file again confirms it.
        self.refresh()

    def refresh(self, *_):
        picks = {i: p for i in range(len(self.lines)) if (p := self.path_of(i))}
        problem, left_out = "", {}
        try:
            self.result_track, left_out = arrange(
                self.lane.track(), self.lines, picks, self.w.track_background(), self.w.audio_duration,
                self.lane.floor(), self.lane.ceiling(), self.keep.isChecked())
        except ValueError as exc:
            self.result_track, problem = None, str(exc)
        doubts = 0
        for i, item in enumerate(self.rows):
            if i in left_out:
                state, tone = left_out[i], theme.WARN
            elif i not in picks:
                state, tone = "", theme.HINT
            elif i in self.chosen:
                state, tone = "自行指定", theme.OK
            elif self.found[i][1]:
                state, tone = "已配對", theme.OK
            else:
                state, tone = "請確認", theme.WARN
                doubts += 1
            item.setText(3, state)
            item.setForeground(3, theme.color(tone))
            self.boxes[i].setToolTip(picks.get(i, ""))
        used = set(picks.values())
        reasons = dict(self.unused)
        rest = [p for p in dict.fromkeys([*reasons, *(p for p, _ in self.found.values())]) if p not in used]
        self.rest.clear()
        for path in rest:
            item = QListWidgetItem(f"{os.path.basename(path)}　{reasons.get(path) or '已改用其他素材'}")
            item.setToolTip(path)
            self.rest.addItem(item)
        self.rest_title.setText(f"沒用到的素材 · {len(rest)} 個")
        self.rest_title.setVisible(bool(rest))
        self.rest.setVisible(bool(rest))
        placed = len(picks) - len(left_out)
        if not problem and not placed:
            problem = ("檔名都跟歌詞對不上。可以直接在「素材」欄替每一句指定。" if self.files.rowCount() > 1
                       else "素材庫還沒有圖片或影片，請先加入。")
        elif not problem:
            problem = f"會放入 {placed} 句" + (f"，其中 {doubts} 句請確認" if doubts else "")
            problem += f"，{len(left_out)} 句放不下" if left_out else ""
            problem += "。套用後可按 Ctrl+Z 復原，鎖定的片段不會變動。"
        self.note.setText(problem)
        self.apply_btn.setEnabled(bool(self.result_track and placed))

    def apply(self):
        if not self.result_track:
            return
        try:
            done = self.lane.commit([dict(s) for s in self.result_track], self.windowTitle(), set())
        except (ValueError, OSError) as exc:
            self.note.setText(str(exc))
            return
        if done:
            self.accept()
            return
        broken = [os.path.basename(p) for p in dict.fromkeys(s["path"] for s in self.result_track) if not self.readable(p)]
        self.note.setText("無法讀取素材，影像軌沒有變動：" + ("、".join(broken) or "請檢查檔案"))

    @staticmethod
    def readable(path):
        try:
            return not thumbnail(path, os.stat(path).st_mtime_ns).isNull()
        except Exception:  # noqa: BLE001 - any decoder error means the same here
            return False
