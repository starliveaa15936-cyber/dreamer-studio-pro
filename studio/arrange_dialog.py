"""Preview-first editing dialogs. The project only changes when Apply succeeds."""

import os
from ui_tools import tool_layout
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QCheckBox,
    QSpinBox,
    QDoubleSpinBox,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QHeaderView,
    QSplitter,
    QWidget,
    QScrollArea,
)
from core.arrangement import repeat, pattern, arrange
from core.shot_effects import CAMERAS
from studio.media_bin import kind
from ui_widgets import PlainComboBox


def seconds(default, minimum=0, maximum=86400):
    box = QDoubleSpinBox()
    box.setRange(minimum, maximum)
    box.setSingleStep(0.5)
    box.setSuffix(" 秒")
    box.setValue(default)
    return box


def combo(values):
    widget = PlainComboBox()
    for k, v in values.items():
        widget.addItem(v, k)
    return widget


class PreviewDialog(QDialog):
    def __init__(self, lane, title):
        super().__init__(lane)
        self.setWindowTitle(title)
        self.resize(1000, 620)
        self.lane = lane
        self.w = lane.studio
        self.duration = round(self.w.audio_duration, 2)
        self.outer = tool_layout(self, "片段", title)
        split = QSplitter()
        self.outer.addWidget(split, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        self.left = QVBoxLayout(page)
        scroll.setWidget(page)
        split.addWidget(scroll)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setHeaderLabels(["起點", "終點", "素材", "設定"])
        for col in [0, 1, 3]:
            self.table.header().setSectionResizeMode(
                col, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        split.addWidget(self.table)
        split.setSizes([500, 480])
        self.note = QLabel("預覽不會改動時間軸。套用後可按 Ctrl+Z 復原。")
        self.note.setWordWrap(True)
        self.note.setMaximumHeight(48)
        self.note.setMinimumHeight(28)
        self.outer.addWidget(self.note)
        row = QHBoxLayout()
        self.outer.addLayout(row)
        row.addStretch()
        for label, fn in [
            ("取消", self.reject),
            ("預覽編排", self.preview),
            ("套用至影像軌", self.apply),
        ]:
            button = QPushButton(label)
            button.clicked.connect(fn)
            row.addWidget(button)
        self.apply_btn = button
        button.setProperty("variant", "primary")
        self.result_track = None
        self.invalidate()

    def watch(self):
        for widget in self.findChildren(QWidget):
            if isinstance(widget, (QDoubleSpinBox, QSpinBox)):
                widget.valueChanged.connect(self.invalidate)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self.invalidate)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.invalidate)
            elif isinstance(widget, QLineEdit):
                widget.textEdited.connect(self.invalidate)
        if not hasattr(self, "assets"):
            self.left.addStretch()

    def invalidate(self, *args):
        self.apply_btn.setEnabled(False)
        self.result_track = None
        self.table.clear()
        self.note.setText("請預覽編排結果，確認後再套用。鎖定片段不會被覆寫。")

    def preview(self):
        self.invalidate()
        try:
            result = self.plan()
            for shot in result:
                if not os.path.isfile(shot["path"]):
                    raise ValueError("請先重新連結遺失素材：" + shot["path"])
                tags = []
                if shot.get("locked"):
                    tags.append("鎖定")
                if shot.get("group"):
                    tags.append("群組")
                if shot.get("mirror_x"):
                    tags.append("鏡像")
                if shot.get("camera"):
                    tags.append(CAMERAS.get(shot["camera"], ""))
                if shot.get("speed", 1) != 1:
                    tags.append(f'{shot["speed"]}×')
                if shot.get("zoom", 1) != 1:
                    tags.append(f'{shot["zoom"]:.0%}')
                row = QTreeWidgetItem(
                    [
                        f'{shot["start_sec"]:.2f}',
                        f'{shot["end_sec"]:.2f}',
                        os.path.basename(shot["path"]),
                        " ".join(tags),
                    ]
                )
                row.setToolTip(2, shot["path"])
                self.table.addTopLevelItem(row)
            self.result_track = result
            self.note.setText(
                f"共 {len(result)} 鏡，總長 {self.duration:.2f} 秒。套用後可按 Ctrl+Z 復原。"
            )
            self.apply_btn.setEnabled(True)
        except (ValueError, OSError) as exc:
            self.table.clear()
            self.note.setText(str(exc))

    def apply(self):
        if self.result_track:
            if self.lane.commit(self.result_track, self.windowTitle(), set()):
                self.accept()


class RepeatDialog(PreviewDialog):
    def __init__(self, lane, parts=None):
        resolved_parts = parts or pattern(lane.track(), lane.selected)
        super().__init__(lane, "片段與群組循環")
        self.parts = resolved_parts
        span = self.parts[-1]["end_sec"]
        self.left.addWidget(QLabel(f"每輪 {len(self.parts)} 鏡  ·  {span:.2f} 秒"))
        self.mode = combo({"fill": "循環填滿指定範圍", "count": "指定重複次數"})
        self.left.addWidget(self.mode)
        default = (
            self.w.preview_time
            if parts
            else lane.track()[max(lane.selected)]["end_sec"]
        )
        floor = round(lane.floor(), 2)
        ceiling = min(self.duration, round(lane.ceiling(), 2))
        self.start = seconds(default if floor <= default < ceiling else floor, floor, ceiling)
        self.end = seconds(ceiling, floor, ceiling)
        self.count = QSpinBox()
        self.count.setRange(1, max(1, int((ceiling - floor) / span)))
        self.count.setEnabled(False)
        self.mode.currentIndexChanged.connect(lambda i: self.end.setEnabled(not i))
        self.mode.currentIndexChanged.connect(lambda i: self.count.setEnabled(bool(i)))
        for txt, box in [
            ("放置起點", self.start),
            ("填滿至", self.end),
            ("重複次數", self.count),
        ]:
            self.left.addWidget(QLabel(txt))
            self.left.addWidget(box)
        hint = QLabel(
            "覆寫所選範圍，保留其餘內容。填滿模式會裁短最後一鏡，尾端不足半秒時併入前一鏡。"
        )
        hint.setWordWrap(True)
        self.left.addWidget(hint)
        self.watch()

    def plan(self):
        ceiling = min(self.duration, round(self.lane.ceiling(), 2))
        if self.mode.currentIndex() and self.start.value() + self.count.value() * self.parts[-1]["end_sec"] > ceiling + .001:
            raise ValueError("重複後將超出主片終點，請減少次數")
        return repeat(
            self.lane.track(),
            self.parts,
            self.start.value(),
            self.end.value(),
            self.duration,
            self.w.track_background(),
            self.count.value() if self.mode.currentIndex() else None,
        )


class ArrangeDialog(PreviewDialog):
    def __init__(self, lane):
        super().__init__(lane, "智慧分鏡編排")
        self.assets = QTreeWidget()
        self.assets.setRootIsDecorated(False)
        self.assets.setAlternatingRowColors(True)
        self.assets.setHeaderLabels(["素材", "一般", "副歌"])
        self.assets.header().setStretchLastSection(False)
        self.assets.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in [1, 2]:
            self.assets.setColumnWidth(i, 54)
        self.assets.setMinimumHeight(146)
        self.left.addWidget(self.assets, 1)
        for path in self.w.media_bin.paths:
            if kind(path) == "音樂":
                continue
            row = QTreeWidgetItem([os.path.basename(path), "", ""])
            row.setToolTip(0, path)
            row.setCheckState(
                1,
                (
                    Qt.CheckState.Checked
                    if os.path.isfile(path)
                    else Qt.CheckState.Unchecked
                ),
            )
            row.setCheckState(2, Qt.CheckState.Unchecked)
            self.assets.addTopLevelItem(row)
        self.assets.itemChanged.connect(self.invalidate)
        btns = QHBoxLayout()
        self.left.addLayout(btns)
        for title, state in [("一般全選", True), ("清除一般", False)]:
            btn = QPushButton(title)
            btn.clicked.connect(lambda _, v=state: self.select_all(v))
            btns.addWidget(btn)
        self.strategy = combo(
            {
                "smart": "智慧交錯",
                "ordered": "依序循環",
                "random": "隨機循環",
                "section": "歌曲段落循環",
            }
        )
        self.timing = combo(
            {
                "equal": "平均分配",
                "lyrics": "依歌詞",
                "beat": "依節拍",
                "section": "依歌曲段落",
            }
        )
        self.every = QSpinBox()
        self.every.setRange(1, 100)
        self.every.setSuffix(" 句")
        self.every.setEnabled(False)
        self.timing.currentIndexChanged.connect(lambda i: self.every.setEnabled(i == 1))
        self.minimum = seconds(2, 0.5)
        self.maximum = seconds(8, 0.5)
        self.goal = seconds(5, 0.5)
        self.gap = seconds(0)
        self.seed = QSpinBox()
        self.seed.setRange(0, 99999999)
        grid = QGridLayout()
        self.left.addLayout(grid)
        for i, (key, widget) in enumerate(
            [
                ("編排", self.strategy),
                ("切點", self.timing),
                ("每隔", self.every),
                ("目標", self.goal),
                ("最短", self.minimum),
                ("最長", self.maximum),
                ("重用間隔", self.gap),
                ("隨機種子", self.seed),
            ]
        ):
            grid.addWidget(QLabel(key), i // 2, 2 * (i % 2))
            grid.addWidget(widget, i // 2, 2 * (i % 2) + 1)
        self.chorus = QLineEdit()
        self.chorus.setPlaceholderText("副歌秒數，例如 30-45, 80-95")
        self.chorus.setText(
            ", ".join(
                f"{a:.2f}-{min(b,self.duration):.2f}"
                for a, b in (self.w.rhythm_data or {}).get("chorus_ranges", [])
            )
        )
        self.left.addWidget(QLabel("副歌範圍（秒） · 副歌欄留空時共用一般素材"))
        self.left.addWidget(self.chorus)
        flags = QGridLayout()
        self.left.addLayout(flags)
        self.flags = {}
        for i, (key, title) in enumerate(
            [
                ("avoid", "避免連續相同"),
                ("snap", "切點吸附節拍"),
                ("transition", "套用專案轉場"),
                ("reuse", "允許重複素材"),
                ("mirror", "隨機水平鏡像"),
                ("zoom", "隨機微幅縮放"),
                ("motion", "隨機運鏡"),
                ("speed", "隨機影片變速"),
            ]
        ):
            flag = QCheckBox(title)
            flag.setChecked(i < 4)
            self.flags[key] = flag
            flags.addWidget(flag, i // 2, i % 2)
        shuffle = QPushButton("換一組隨機編排")
        shuffle.clicked.connect(self.shuffle)
        btns.addWidget(shuffle)
        self.watch()

    def shuffle(self):
        self.seed.setValue((self.seed.value() + 1) % 100000000)
        self.preview()

    def select_all(self, enabled):
        for i in range(self.assets.topLevelItemCount()):
            self.assets.topLevelItem(i).setCheckState(
                1, Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked
            )

    def plan(self):
        def paths(col):
            rows = [
                self.assets.topLevelItem(i)
                for i in range(self.assets.topLevelItemCount())
            ]
            return [
                r.toolTip(0) for r in rows if r.checkState(col) == Qt.CheckState.Checked
            ]

        try:
            ranges = []
            for pair in self.chorus.text().replace("，", ",").split(","):
                if pair.strip():
                    a, b = pair.split("-")
                    ranges.append((float(a), float(b)))
        except ValueError:
            raise ValueError("請以秒數填寫副歌，例如 30-45, 80-95")
        rhythm = self.w.rhythm_data or {}
        track = self.lane.track()
        floor = round(self.lane.floor(), 2)
        ceiling = min(self.duration, round(self.lane.ceiling(), 2))
        if not track and (floor > 0 or ceiling < self.duration):
            from core.clip_track import isolate_range
            track = isolate_range([dict(path=self.w.track_background(), start_sec=0,
                                        end_sec=self.duration, fill=True)], floor, ceiling)
        outside = {s["start_sec"]: s for s in track
                   if s["start_sec"] < floor - 1e-3 or s["end_sec"] > ceiling + 1e-3}
        result = arrange(
            [dict(s, locked=True) if s["start_sec"] in outside else s for s in track],
            self.duration,
            paths(1),
            chorus_paths=paths(2),
            choruses=ranges,
            beats=rhythm.get("beats", []),
            sections=rhythm.get("section_cuts", []),
            lyrics=[line[0] for line in self.lane.timeline._subtitles],
            strategy=self.strategy.currentData(),
            timing=self.timing.currentData(),
            minimum=self.minimum.value(),
            maximum=self.maximum.value(),
            goal=self.goal.value(),
            every=self.every.value(),
            gap=self.gap.value(),
            seed=self.seed.value(),
            **{k: v.isChecked() for k, v in self.flags.items()},
        )
        return [outside.get(s["start_sec"], s) for s in result]
