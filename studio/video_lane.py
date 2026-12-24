"""Interactive visual track; uses the lyric timeline's zoom and scroll transform."""

import os
from PyQt6.QtCore import Qt, QRectF, QEvent
from PyQt6.QtGui import QActionGroup, QValidator, QPainter, QKeySequence
from PyQt6.QtWidgets import (
    QWidget,
    QFileDialog,
    QFrame,
    QSlider,
    QHBoxLayout,
    QFormLayout,
    QCheckBox,
    QComboBox,
    QPushButton,
    QLabel,
    QDoubleSpinBox,
    QMenu,
    QToolTip,
)
import ui_theme as theme
from core import clip_track as edits
from core.config import STORYBOARD_TRANSITION_KEY_TO_LABEL
from core import shot_grade
from core.shot_effects import LOOPS, CAMERAS
from core.arrangement import pattern
from studio.color_match import ColorMatcher
from studio.arrange_dialog import combo, seconds, ArrangeDialog, RepeatDialog
from studio.workspace import SelectionPanel, hint
from PyQt6.QtWidgets import QInputDialog


class ClockBox(QDoubleSpinBox):
    def __init__(self):
        super().__init__()
        self.setKeyboardTracking(False)
        self.setToolTip("可輸入 17、00:17 或 01:17.50")
        self.invalid = False
        self.lineEdit().textEdited.connect(self._check)

    def _check(self, text):
        self.invalid = self.validate(text, 0)[0] != QValidator.State.Acceptable
        self.lineEdit().setStyleSheet(theme.text(theme.BAD) if self.invalid else "")

    def validate(self, text, pos):
        try:
            if edits.parse_clock(text) <= self.maximum():
                return QValidator.State.Acceptable, text, pos
        except ValueError:
            pass
        return QValidator.State.Intermediate, text, pos

    def valueFromText(self, text):
        try:
            return edits.parse_clock(text)
        except ValueError:
            return self.value()

    def textFromValue(self, value):
        return edits.clock_text(value)


class ClipInspector(SelectionPanel):
    def __init__(self, lane):
        super().__init__()
        self.lane = lane
        self.name = hint()
        self.add(self.name)
        near, form = QFormLayout(), QFormLayout()
        self.fields = {}
        for key, label in [
            ("start_sec", "片段起點"),
            ("end_sec", "片段終點"),
            ("length", "片段長度"),
            ("clip_in", "原片 In"),
            ("clip_out", "原片 Out"),
            ("speed", "播放速度"),
            ("phase", "循環內時間偏移"),
        ]:
            box = QDoubleSpinBox() if key == "speed" else ClockBox()
            box.setRange(0, 86400)
            box.setSingleStep(0.1)
            if key == "speed":
                box.setRange(0.25, 4)
                box.setSuffix(" ×")
                box.setSingleStep(0.25)
            if key == "clip_out":
                box.setSpecialValueText("原片結尾")
            self.fields[key] = box
            (near if key == "speed" else form).addRow(label, box)
        for key in ("start_sec", "end_sec", "length"):
            self.fields[key].valueChanged.connect(lambda _, k=key: self.sync_length(k))
        self.loop = combo(LOOPS)
        self.fade = seconds(0.6, 0.05, 10)
        self.fade.setToolTip("有效淡化不超過原片裁切長度的四分之一")
        self.reverse = QCheckBox("倒放原片")
        self.camera = combo(CAMERAS)
        self.zoom = QDoubleSpinBox()
        self.zoom.setRange(100, 400)
        self.zoom.setSuffix(" %")
        self.travel = QDoubleSpinBox()
        self.travel.setRange(1, 100)
        self.travel.setSuffix(" %")
        self.period = seconds(5, 0.1, 86400)
        self.mx = QCheckBox("水平鏡像")
        self.my = QCheckBox("垂直鏡像")
        form.addRow("影片延伸", self.loop)
        form.addRow("接縫淡化", self.fade)
        form.addRow("", self.reverse)
        form.addRow("畫面縮放", self.zoom)
        near.addRow("獨立運鏡", self.camera)
        form.addRow("運鏡幅度", self.travel)
        form.addRow("運鏡時長", self.period)
        form.addRow(self.mx, self.my)
        self.loop.currentIndexChanged.connect(self.update_enabled)
        self.camera.currentIndexChanged.connect(self.update_enabled)
        self.transition = combo({"": "跟隨專案", "cut": "直接切入（硬切）",
                                 **STORYBOARD_TRANSITION_KEY_TO_LABEL})
        self.transition.setToolTip("選擇從上一鏡進入本鏡的效果。暫停時會定位到轉場中點。")
        near.addRow("進場轉場", self.transition)
        self._build_color(near, form)
        for part, put in ((near, self.add), (form, self.add_more)):
            box = QWidget()
            part.setContentsMargins(0, 0, 0, 0)
            box.setLayout(part)
            put(box)
        self.editable = self._loading = False
        self._loaded = {}
        for box in (*self.fields.values(), self.fade, self.zoom, self.travel, self.period):
            box.setKeyboardTracking(False)  # Typing takes effect on Enter or when leaving the field.
            box.valueChanged.connect(self.apply)
        for box in (self.loop, self.camera, self.transition):
            box.currentIndexChanged.connect(self.apply)
        for box in (self.reverse, self.mx, self.my):
            box.toggled.connect(self.apply)
        for slider in (*self.sliders.values(), self.lut_strength):
            slider.valueChanged.connect(self.apply)
        self.add_more(hint(
            "設定變更會立即生效，可按 Ctrl+Z 復原。拖曳中央移動並覆寫目標區間，空位回到主背景。拖曳邊界調整相鄰兩鏡。Shift 多選，Ctrl 拖曳複製。"
        ))
        self.refresh()

    def _build_color(self, near, form):
        title = QLabel("本鏡調色")
        title.setObjectName("CardTitle")
        form.addRow(title)
        self.sliders = {}

        def slider(low, high, value):
            bar, number, row = QSlider(Qt.Orientation.Horizontal), QLabel(str(value)), QHBoxLayout()
            bar.setRange(low, high)
            bar.setValue(value)
            number.setFixedWidth(34)
            number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            bar.valueChanged.connect(lambda v: number.setText(str(v)))
            row.addWidget(bar, 1)
            row.addWidget(number)
            return bar, row

        for key, label in shot_grade.SLIDERS.items():
            self.sliders[key], row = slider(-100, 100, 0)
            self.sliders[key].setAccessibleName(label)
            if key == "exposure":
                near.insertRow(0, "亮度", row)
            else:
                form.addRow(label.split("（")[0], row)
                self.sliders[key].setToolTip(label)
        self.lut_path = ""
        self.lut_btn = QPushButton("選擇 .cube")
        self.lut_btn.clicked.connect(self.choose_lut)
        self.lut_clear = QPushButton("移除")
        self.lut_clear.clicked.connect(lambda: self.set_lut(""))
        row = QHBoxLayout()
        row.addWidget(self.lut_btn, 1)
        row.addWidget(self.lut_clear)
        form.addRow("LUT", row)
        self.lut_strength, row = slider(0, 100, 100)
        self.lut_strength.setAccessibleName("LUT 強度")
        form.addRow("LUT 強度", row)
        self.match_btn = QPushButton("以本鏡為準，全軌追色")
        self.match_btn.setToolTip("分析各鏡的平均色彩、明暗與飽和度，自動設定其他鏡的滑桿。不更動鎖定片段與 LUT，可復原。")
        self.match_btn.clicked.connect(lambda: self.lane.matcher.start())
        self.copy_look_btn = QPushButton("相同調色套用到全部片段")
        self.copy_look_btn.clicked.connect(lambda: self.lane.copy_look())
        self.reset_look_btn = QPushButton("重設本鏡調色")
        self.reset_look_btn.clicked.connect(self.reset_look)
        for button in (self.match_btn, self.copy_look_btn, self.reset_look_btn):
            form.addRow(button)

    def choose_lut(self):
        path, _ = QFileDialog.getOpenFileName(self, "選擇 LUT", os.path.dirname(self.lut_path), "3D LUT (*.cube)")
        if path:
            self.set_lut(path)

    def set_lut(self, path):
        try:
            if path:
                shot_grade.load_cube(path, os.stat(path).st_mtime_ns)
        except (ValueError, OSError) as exc:
            self.lane.warn(str(exc))
            return
        self.lut_path = path
        self.apply()

    def reset_look(self):
        self._loading = True
        for bar in self.sliders.values():
            bar.setValue(0)
        self.lut_strength.setValue(100)
        self.lut_path = ""
        self._loading = False
        self.apply()

    def sync_length(self, key):
        start, end, length = (self.fields[k] for k in ("start_sec", "end_sec", "length"))
        box = end if key == "length" else length
        box.blockSignals(True)
        box.setValue(start.value() + length.value() if key == "length" else end.value() - start.value())
        box.blockSignals(False)

    def update_enabled(self):
        self.fade.setEnabled(
            self.loop.isEnabled() and self.loop.currentData() == "crossfade"
        )
        for box in (self.travel, self.period):
            box.setEnabled(
                self.camera.isEnabled()
                and self.camera.currentData() not in ("", "still")
            )

    def refresh(self, force=False):
        track = self.lane.track()
        chosen = self.lane.selected
        active = len(chosen) == 1 and max(chosen) < len(track)
        shot = track[min(chosen)] if active else {}
        identity = (sorted(chosen), dict(shot))
        if not force and getattr(self, "_identity", None) == identity:
            return
        self._identity = identity
        self._loading = True
        try:
            self._load(shot, active, chosen)
        finally:
            self._loading = False
        self._loaded = self.values()

    def _load(self, shot, active, chosen):
        video = (
            shot.get("path", "")
            .lower()
            .endswith((".mov", ".avi", ".mkv", ".webm", ".mp4"))
        )
        editable = self.editable = bool(active and not shot.get("locked") and not shot.get("fill"))
        self.name.setText(
            ("已鎖定 · " if shot.get("locked") else "") + os.path.basename(shot["path"])
            if active
            else f"已選取 {len(chosen)} 個片段" if chosen else "在影像軌選取一個片段"
        )
        for key, box in self.fields.items():
            if isinstance(box, ClockBox):
                box.invalid = False
            if key != "length":
                box.setValue(shot.get(key) or (1 if key == "speed" else 0))
            box.setEnabled(
                bool(editable and (video or key in ("start_sec", "end_sec", "length")))
            )
        self.sync_length("end_sec")
        for widget in (self.loop, self.reverse):
            widget.setEnabled(bool(editable and video))
        for widget in (self.camera, self.zoom, self.mx, self.my):
            widget.setEnabled(bool(editable))
        self.loop.setCurrentIndex(max(0, self.loop.findData(shot.get("loop_mode", ""))))
        self.camera.setCurrentIndex(
            max(0, self.camera.findData(shot.get("camera", "")))
        )
        self.fade.setValue(shot.get("loop_fade", 0.6))
        self.zoom.setValue(shot.get("zoom", 1) * 100)
        self.period.setValue(shot.get("camera_seconds", 5))
        self.travel.setValue(shot.get("travel", 0.15) * 100)
        self.mx.setChecked(bool(shot.get("mirror_x")))
        self.my.setChecked(bool(shot.get("mirror_y")))
        self.reverse.setChecked(bool(shot.get("reverse")))
        self.update_enabled()
        value = ("cut" if shot.get("hard_cut") and not shot.get("auto_transition")
                 else shot.get("transition") or "")
        self.transition.setCurrentIndex(max(0, self.transition.findData(value)))
        self.transition.setEnabled(editable)
        for key, bar in self.sliders.items():
            bar.setValue(round(shot.get(key) or 0))
            bar.setEnabled(editable)
        self.lut_path = str(shot.get("lut") or "")
        missing = self.lut_path and not os.path.isfile(self.lut_path)
        self.lut_btn.setText(("找不到 " if missing else "") + os.path.basename(self.lut_path) or "選擇 .cube")
        self.lut_btn.setToolTip(self.lut_path or "支援 1D 與 3D .cube，適用一般 Rec.709 畫面")
        self.lut_btn.setEnabled(editable)
        self.lut_clear.setEnabled(editable and bool(self.lut_path))
        strength = shot.get("lut_strength")
        self.lut_strength.setValue(100 if strength is None else round(strength))
        self.lut_strength.setEnabled(editable and bool(self.lut_path))
        # A locked clip may still be the reference; it is only read.
        self.match_btn.setEnabled(bool(active and not shot.get("fill")) and not self.lane.matcher.busy)
        self.copy_look_btn.setEnabled(bool(active and not shot.get("fill")))
        self.reset_look_btn.setEnabled(editable)

    def values(self):
        """The controls in stored form. Only what differs from the loaded shot is written back."""
        out = {key: box.value() for key, box in self.fields.items() if key != "length"}
        out["clip_out"] = out["clip_out"] or None
        out.update(
            loop_mode=self.loop.currentData(),
            loop_fade=self.fade.value(),
            reverse=self.reverse.isChecked(),
            zoom=round(self.zoom.value() / 100, 4),
            camera=self.camera.currentData(),
            travel=round(self.travel.value() / 100, 4),
            camera_seconds=self.period.value(),
            mirror_x=self.mx.isChecked(),
            mirror_y=self.my.isChecked(),
            transition=self.transition.currentData(),
            lut=self.lut_path,
            lut_strength=self.lut_strength.value(),
            **{key: bar.value() for key, bar in self.sliders.items()},
        )
        return out

    def apply(self):
        """Every change takes effect at once; quick repeated changes share one undo step."""
        lane = self.lane
        if self._loading or not self.editable or len(lane.selected) != 1:
            return
        now = self.values()
        changed = {k: v for k, v in now.items() if v != self._loaded[k]}
        if not changed:
            return
        track = lane.track()
        i = min(lane.selected)
        if i >= len(track):
            return
        keys = tuple(sorted(changed))
        try:
            edits.unlocked(track, {i})
            shot = track[i]
            if "clip_in" in changed or "clip_out" in changed:
                from studio.media_bin import _video_length

                limit = _video_length(shot["path"], os.stat(shot["path"]).st_mtime_ns)
                if (now["clip_out"] or limit) > limit + 0.005 or (now["clip_out"] or limit) <= now["clip_in"] + 0.1:
                    raise ValueError(f"原片長度 {limit:.2f} 秒，請確認 In / Out 範圍")
            changed.pop("start_sec", None)
            changed.pop("end_sec", None)
            mode = changed.pop("transition", None)
            if mode is not None:
                shot.update(auto_transition=mode != "cut", hard_cut=mode == "cut")
                shot.pop("transition", None)
                if mode and mode != "cut":
                    shot["transition"] = mode
            shot.update(changed)
            if "clip_in" in changed and shot.get("phase"):  # In now names the first picture shown.
                shot.setdefault("camera_phase", shot["phase"])
                shot["phase"] = 0
            if "speed" in changed:
                shot["speed"] = self._loaded["speed"]
                edits.set_speed(shot, changed["speed"])
            if "start_sec" in keys or "end_sec" in keys:
                track, i = edits.adjust_clip(track, i, None, now["start_sec"], lane.floor(), lane.ceiling(),
                                             bounds=(now["start_sec"], now["end_sec"]))
            done = lane.commit(track, "片段設定", {i}, merge=(i, keys),
                               trimmed=i if "start_sec" in keys and "end_sec" not in keys else None)
            if done and mode is not None and mode != "cut" and not lane.studio.audio_player.is_playing:
                lane.preview_transition(i)
        except (ValueError, OSError) as exc:
            done = False
            lane.warn(str(exc))
        if not done:
            self.refresh(force=True)  # Show the stored values again.


class VideoLane(QWidget):
    ACTIONS = {
        "split": "分割",
        "copy": "複製",
        "paste": "貼上",
        "duplicate": "再製一份",
        "delete": "刪除",
        "lock": "鎖定 / 解鎖",
        "group": "群組",
        "ungroup": "解散",
    }
    KEYS = {
        "split": "Ctrl+B",
        "copy": "Ctrl+C",
        "paste": "Ctrl+V",
        "duplicate": "Ctrl+D",
        "delete": "Del",
        "lock": "Ctrl+L",
        "group": "Ctrl+G",
        "ungroup": "Ctrl+Shift+G",
    }

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.timeline = studio.timeline
        self.timeline.installEventFilter(self)
        self.setFixedHeight(43)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.marker = self.drag = None
        self.ghosts = []
        self.order_preview = self.adjust_preview = None
        self.order_error = ""
        self.drop_x = None
        self.selected = set()
        self.clipboard = []
        self.matcher = ColorMatcher(self)
        self.inspector = ClipInspector(self)
        self.toolbar = QFrame()
        row = QHBoxLayout(self.toolbar)
        row.setContentsMargins(12, 4, 12, 4)
        row.setSpacing(4)
        for key, icon in (("split", "cut"), ("delete", "trash"), ("copy", "copy")):
            btn = theme.icon_only(QPushButton(), icon, f"{self.ACTIONS[key]} ({self.KEYS[key]})")
            btn.setProperty("variant", "ghost")
            btn.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
            btn.clicked.connect(lambda _, action=key: self.run(action))
            row.addWidget(btn)
        smart = QPushButton("依節拍自動編排")
        smart.clicked.connect(self.open_arrange)
        row.addWidget(smart)
        named = QPushButton("依歌詞檔名排片")
        named.setToolTip("檔名就是歌詞的圖片和影片，放到那一句的時間")
        named.clicked.connect(self.open_lyric_match)
        row.addWidget(named)
        self.mode = QComboBox()
        self.mode.addItems(["移動 · 自動排序", "時間 · 移動覆寫", "滾動修剪"])
        self.mode.setToolTip("拖中間可移動，拖到另一鏡交換順序並保留切點。拖兩端只改本鏡，滾動修剪會連動鄰鏡。覆寫模式可在切點替換素材。")
        self.mode.setFixedWidth(164)
        more = theme.icon_only(QPushButton(), "more", "更多剪輯工具")
        more.setProperty("variant", "ghost")
        more.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        more.setMenu(self.more_menu(more))
        row.addWidget(more)
        # Only shown while a special mode is on, as a reminder and a way back.
        row.addWidget(self.mode)
        self.mode.hide()
        self.mode.currentIndexChanged.connect(self.mode.setVisible)
        row.addStretch()
        self.info = QLabel("拖入素材建立切點")
        self.info.setObjectName("MutedHint")
        row.addWidget(self.info)
        row.addSpacing(8)
        self.snap = QCheckBox("吸附")
        self.snap.setToolTip("吸附播放頭、歌詞邊界、節拍與分鏡切點。拖曳時按住 Alt 可暫停吸附。")
        self.snap.setChecked(False)
        row.addWidget(self.snap)
        row.addSpacing(8)
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(10, 100)
        self.zoom.setFixedWidth(110)
        self.zoom.setAccessibleName("時間軸縮放")
        self.zoom.setToolTip("縮放時間軸。也可以在時間軸上滾動滑鼠滾輪，Shift + 滾輪左右移動。")
        self.zoom.valueChanged.connect(lambda v: self.timeline.set_zoom(v / 10))
        self.timeline.zoomChanged.connect(self.show_zoom)
        row.addWidget(self.zoom)
        self.setToolTip(
            "拖左右白色把手調整長度。拖中間可移入空位或與其他分鏡排序，Alt + ← / → 前後移動。Alt 點選群組內單鏡。右鍵可將選取片段存為素材庫群組。拖曳素材至此軌。距原切點半秒內會替換該鏡，其餘延續至下一鏡。"
        )

    def more_menu(self, parent):
        menu = QMenu(parent)
        menu.setToolTipsVisible(True)
        for key in ("paste", "duplicate", "lock", "group", "ungroup"):
            menu.addAction(f"{self.ACTIONS[key]}\t{self.KEYS[key]}", lambda k=key: self.run(k))
        menu.addSeparator()
        menu.addAction("循環填滿或重複…", self.open_repeat)
        sub = menu.addMenu("拖曳方式")
        choice = QActionGroup(sub)
        for i in range(self.mode.count()):
            act = sub.addAction(self.mode.itemText(i), lambda n=i: self.mode.setCurrentIndex(n))
            act.setCheckable(True)
            act.setChecked(i == 0)
            choice.addAction(act)
        self.mode.currentIndexChanged.connect(lambda i: choice.actions()[i].setChecked(True))
        return menu

    def show_zoom(self, zoom):
        self.zoom.blockSignals(True)
        self.zoom.setValue(round(zoom * 10))
        self.zoom.blockSignals(False)

    def floor(self):
        return self.studio._get_main_trim_range()[0] if self.studio.preview_mode == "main" else 0.0

    def ceiling(self):
        w = self.studio
        return (w._get_main_trim_range()[1] if w.preview_mode == "main" else None) or w.audio_duration

    def track(self):
        w = self.studio
        track = edits.materialize(w.storyboard_items, w.storyboard_schedule, w.audio_duration)
        # Older projects stored an automatically inserted backdrop as a normal shot.
        if track and getattr(w, "_auto_background", False):
            first = os.path.normcase(os.path.normpath(track[0]["path"]))
            if first.endswith(os.path.normcase(os.path.join("DreamerStudio", "backdrops", "default.png"))):
                track[0]["fill"] = True
        return edits.isolate_range(track, self.floor(), self.ceiling())

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint:
            self.update()
        return False

    def refresh(self):
        track = self.track()
        floor, ceiling = self.floor(), self.ceiling()
        self.selected.intersection_update(
            i for i, s in enumerate(track)
            if not s.get("fill") and s["end_sec"] > floor and s["start_sec"] < ceiling
        )
        self.inspector.refresh()
        count = sum(1 for s in track if not s.get("fill") and s["end_sec"] > floor and s["start_sec"] < ceiling)
        self.info.setText(f"{count} 鏡   ·   已選 {len(self.selected)}")
        self.update()
        self.studio.lane_changed(self)

    def has_selection(self):
        return bool(self.selected)

    def clear_selection(self):
        self.selected = set()
        self.refresh()

    def warn(self, message):
        self.studio._set_status(message, theme.WARN)
        QToolTip.showText(self.mapToGlobal(self.rect().center()), message, self)

    def commit(self, track, label, selected, merge=None, trimmed=None):
        from studio.media_bin import can_transition

        # A transition may appear or disappear below; the trimmed shot keeps its timing either way.
        when = edits.origin(track, trimmed) if trimmed is not None else None
        edits.check(track, self.studio.audio_duration)
        for i, shot in enumerate(track):
            if (shot.get("auto_transition") and not shot.get("locked")
                    and self.floor() <= shot["start_sec"] < self.ceiling()):
                # Resolve after trims, moves and gap fills, not only at drop time.
                shot["hard_cut"] = not (
                    i > 0 and shot["start_sec"] > self.floor()
                    and can_transition(track[i - 1], shot)
                    and (track[i - 1]["path"] != shot["path"] or not shot.get("phase"))
                )
            if shot.get("fill") and not shot["path"]:
                shot["path"] = self.studio.track_background()
        if when is not None:
            edits.anchor(track, trimmed, when)
        if self.studio.apply_shots(edits.serialize(track), label, merge):
            self.selected = selected
            self.refresh()
            return True
        return False

    def open_arrange(self):
        if self.studio.audio_duration < 0.5:
            self.warn("請先載入主音樂")
            return
        dialog = ArrangeDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def open_lyric_match(self):
        from studio.lyric_match_dialog import LyricMatchDialog

        if self.studio.audio_duration < 0.5:
            self.warn("請先載入主音樂")
            return
        if not self.studio._get_cached_subtitles()[0]:
            self.warn("請先貼上歌詞並完成對時")
            return
        dialog = LyricMatchDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def open_repeat(self, parts=None):
        try:
            if self.studio.audio_duration < 0.5:
                raise ValueError("請先載入主音樂")
            dialog = RepeatDialog(self, parts)
            dialog.exec()
            dialog.deleteLater()
        except ValueError as exc:
            self.warn(str(exc))

    def save_group(self):
        try:
            parts = pattern(self.track(), self.selected)
        except ValueError as exc:
            self.warn(str(exc))
            return
        name, ok = QInputDialog.getText(self, "儲存循環群組", "素材庫群組名稱")
        if ok and name.strip():
            shelf = self.studio.media_bin
            if name.strip() in shelf.patterns:
                self.warn("名稱已存在，請使用其他名稱")
                return
            self.studio._push_undo_snapshot("儲存循環群組")
            shelf.patterns[name.strip()] = parts
            shelf.refresh_patterns()
            self.studio.session_rendered = False

    def run(self, action):
        self.setFocus()
        w = self.studio
        track = self.track()
        chosen = self.selected
        t = round(w.preview_time, 2)
        try:
            if action == "split":
                if not self.floor() < t < self.ceiling():
                    raise ValueError("請在主片範圍內分割")
                result = edits.split(track, t)
                chosen = {i for i, s in enumerate(result) if s["start_sec"] == t}
            elif action == "paste":
                self.place(self.clipboard, t)
                return
            elif not chosen:
                raise ValueError("請先選取片段")
            elif action == "copy":
                self.clipboard = [dict(track[i]) for i in sorted(chosen)]
                self.info.setText(f"已複製 {len(chosen)} 鏡")
                return
            elif action == "duplicate":
                self.place([dict(track[i]) for i in sorted(chosen)], track[max(chosen)]["end_sec"])
                return
            elif action == "delete":
                result = edits.erase(track, chosen, w.track_background())
                chosen = set()
            elif action == "lock":
                lock = not all(track[i].get("locked") for i in chosen)
                result = [
                    dict(s, locked=lock) if i in chosen else s
                    for i, s in enumerate(track)
                ]
            else:
                result = edits.group(track, chosen, action == "ungroup")
            self.commit(result, self.ACTIONS[action], chosen)
        except ValueError as exc:
            self.warn(str(exc))

    def place(self, clips, target, moving=None):
        w = self.studio
        target = max(self.floor(), target)
        if clips and target + clips[-1]["end_sec"] - clips[0]["start_sec"] > self.ceiling() + .001:
            raise ValueError("放置會超過主片終點")
        result = edits.paste(
            self.track(),
            clips,
            target,
            w.audio_duration,
            w.track_background() if clips else "",
            moving,
        )
        starts = {
            round(c["start_sec"] + target - clips[0]["start_sec"], 2) for c in clips
        }
        self.commit(
            result,
            "移動" if moving else "貼上",
            {i for i, s in enumerate(result) if s["start_sec"] in starts},
        )

    def copy_look(self):
        """Give every unlocked clip the same sliders and LUT as the selected one."""
        track = self.track()
        if len(self.selected) != 1:
            self.warn("請先選取一個片段")
            return
        source = min(self.selected)
        look = {k: track[source][k] for k in shot_grade.KEYS if track[source].get(k) not in (None, "")}
        targets = self.matcher.targets(track, source)
        for i in targets:
            for key in shot_grade.KEYS:
                track[i].pop(key, None)
            track[i].update(look)
        if targets:
            self.commit(track, "套用調色到全部", self.selected.copy())
        else:
            self.warn("沒有其他未鎖定的片段")

    def batch_set(self, key, value):
        track = self.track()
        try:
            edits.unlocked(track, self.selected)
            if key in ("speed", "loop_mode"):
                from studio.media_bin import VIDEOS
                if any(not track[i]["path"].lower().endswith(VIDEOS) for i in self.selected):
                    raise ValueError("播放速度與循環模式請只選影片")
            for i in self.selected:
                if key == "hard_cut":
                    track[i]["auto_transition"] = not value
                    track[i].pop("transition", None)
                if key == "speed":
                    edits.set_speed(track[i], value)
                else:
                    track[i][key] = value
            self.commit(track, "批次調整片段", self.selected.copy())
        except ValueError as exc:
            self.warn(str(exc))

    def move_one(self, direction):
        if not self.selected:
            return
        track = self.track()
        floor = self.floor()
        slots = [i for i, shot in enumerate(track)
                 if not shot.get("fill") and shot["end_sec"] > floor and shot["start_sec"] < self.ceiling() and i not in self.selected]
        if direction < 0:
            gap = max((j for j in slots if j < min(self.selected)), default=None)
        else:
            gap = next((j + 1 for j in slots if j > max(self.selected)), None)
        if gap is not None:
            try:
                result, selected = edits.reorder(track, self.selected, gap, floor, self.ceiling())
                self.commit(result, "分鏡排序", selected)
            except ValueError as exc:
                self.warn(str(exc))

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.AltModifier and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.move_one(-1 if event.key() == Qt.Key.Key_Left else 1)
            return
        if event.key() == Qt.Key.Key_A and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            floor, ceiling = self.floor(), self.ceiling()
            self.selected = {
                i for i, s in enumerate(self.track())
                if not s.get("fill") and s["end_sec"] > floor and s["start_sec"] < ceiling
            }
            self.refresh()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.drag = self.marker = self.order_preview = self.adjust_preview = None
            self.timeline._video_drag_active = False
            self.unsetCursor()
            self.order_error = ""
            self.ghosts.clear()
            self.selected.clear()
            self.refresh()
            return
        for action, key in self.KEYS.items():
            if event.keyCombination().toCombined() == QKeySequence(key)[0].toCombined():
                self.run(action)
                return
        super().keyPressEvent(event)

    def preview_transition(self, index=None):
        from studio.media_bin import can_transition

        track = self.track()
        points = []
        for i, (left, right) in enumerate(zip(track, track[1:]), 1):
            if index is not None and i != index:
                continue
            cut = right["start_sec"]
            if (self.floor() < cut < self.ceiling() and not right.get("hard_cut")
                    and can_transition(left, right)):
                points.append(cut - min(.95, .35 * (cut - left["start_sec"])) / 2)
        if not points:
            self.warn("沒有可預覽的轉場，請確認前方有相接的片段且未設為硬切")
            return
        w = self.studio
        if w.audio_player.is_playing:
            w.stop_preview_playback()
        w.seek_to(min(points, key=lambda t: abs(t - w.preview_time)))
        w._set_status("已定位至轉場中點", theme.INFO)

    def enable_clip_transitions(self):
        from studio.media_bin import can_transition

        track = self.track()
        changed = False
        for left, right in zip(track, track[1:]):
            if (self.floor() < right["start_sec"] < self.ceiling()
                    and right.get("hard_cut") and can_transition(left, right)
                    and not left.get("locked") and not right.get("locked")):
                right.update(hard_cut=False, auto_transition=True)
                changed = True
        if changed:
            self.commit(track, "相鄰片段套用專案轉場", self.selected.copy())
        else:
            self.warn("目前範圍沒有可改為轉場的未鎖定相鄰片段")

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("往前一鏡\tAlt+←", lambda: self.move_one(-1))
        menu.addAction("往後一鏡\tAlt+→", lambda: self.move_one(1))
        menu.addSeparator()
        for action, label in self.ACTIONS.items():
            menu.addAction(
                label + "\t" + self.KEYS[action], lambda _=False, a=action: self.run(a)
            )
        menu.addSeparator()
        for key, title, options in (
            ("camera", "批次鏡頭運動", CAMERAS),
            ("loop_mode", "批次影片循環", LOOPS),
            ("speed", "批次播放速度", {v: f"{v}×" for v in (0.5, 0.75, 1, 1.25, 1.5, 2)}),
            ("hard_cut", "批次轉場", {True: "硬切", False: "跟隨專案"}),
        ):
            sub = menu.addMenu(title)
            sub.setEnabled(bool(self.selected))
            for value, name in options.items():
                sub.addAction(name, lambda _=False, k=key, v=value: self.batch_set(k, v))
        menu.addAction("所有相鄰片段套用專案轉場", self.enable_clip_transitions)
        menu.addAction("循環填滿或重複指定次數", lambda: self.open_repeat())
        menu.addAction("將選取片段存為素材庫群組", self.save_group)
        menu.exec(event.globalPos())

    def snap_time(self, t, bypass=False):
        if self.snap.isChecked() and not bypass:
            tl = self.timeline
            points = [self.floor(), self.ceiling(), tl._cur_time, *tl._beats]
            points.extend(v for line in tl._subtitles for v in line[:2])
            points.extend(s["start_sec"] for s in self.track())
            nearest = min(points, key=lambda pt: abs(pt - t))
            if abs(tl._sec_to_x(nearest) - tl._sec_to_x(t)) <= 7:
                t = nearest
        return round(t, 2)

    def dragEnterEvent(self, event):
        if event.source() is self.studio.media_bin.listing:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def drop_position(self, event):
        x = event.position().x()
        t = self.timeline._x_to_sec(x)
        # Integer mouse coordinates can land a fraction of a frame off a gap.
        for shot in self.track():
            if shot.get("fill") and abs(self.timeline._sec_to_x(shot["start_sec"]) - x) <= .5:
                t = shot["start_sec"]
                break
        return max(self.floor(), self.snap_time(t, event.modifiers() & Qt.KeyboardModifier.AltModifier))

    def plan_drop(self, t, path=""):
        from studio.media_bin import insert_cut
        return insert_cut(self.track(), path, t, self.studio.audio_duration, self.floor(),
                          self.ceiling(), self.mode.currentIndex() == 1)

    def drop_span(self, t, path=""):
        try:
            return [self.plan_drop(t, path)[1]]
        except ValueError:
            return []

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)
        if event.source() is not self.studio.media_bin.listing:
            return
        self.timeline._video_drag_active = True
        self.drop_x = event.position().x()
        t = self.drop_position(event)
        media = self.studio.media_bin
        row = media.listing.currentRow()
        self.ghosts = self.drop_span(t, media.paths[row]) if row >= 0 else []
        self.marker = self.ghosts[0][0] if self.ghosts else None
        self.invalid_drop = not self.ghosts
        if self.invalid_drop:
            self.ghosts = [(t, t + edits.MIN)]
        self.update()

    def dragLeaveEvent(self, event):
        self.timeline._video_drag_active = False
        self.drop_x = None
        self.ghosts.clear()
        self.marker = None
        self.update()

    def dropEvent(self, event):
        self.timeline._video_drag_active = False
        shown = self.marker if self.drop_x == event.position().x() else None
        self.drop_x = None
        self.ghosts.clear()
        self.marker = None
        self.update()
        media = self.studio.media_bin
        if event.source() is media.listing and media.listing.currentRow() >= 0:
            t = shown if shown is not None else self.drop_position(event)
            path = media.paths[media.listing.currentRow()]
            self.studio.place_media(path, t)
            self.dragEnterEvent(event)

    def hit(self, x):
        tl = self.timeline
        track = self.track()
        floor, ceiling = self.floor(), self.ceiling()
        for i, s in enumerate(track):
            if s.get("fill") or s["end_sec"] <= floor or s["start_sec"] >= ceiling:
                continue
            left = tl._sec_to_x(max(floor, s["start_sec"]))
            right = tl._sec_to_x(min(ceiling, s["end_sec"]))
            # The end of a track is itself a valid grab point. Also allow
            # grabbing a handle from the blank side of a cut.
            pad_l = 4 if i == 0 or track[i-1].get("fill") else 0
            pad_r = 4 if i == len(track)-1 or track[i+1].get("fill") else 0
            if left - pad_l <= x < right + pad_r:
                margin = min(9, (right - left) / 4)
                edge = (
                    i if x - left <= margin else i + 1 if right - x <= margin else None
                )
                return i, edge
        return None, None

    def mousePressEvent(self, event):
        self.setFocus()
        x = event.position().x()
        i, edge = self.hit(x)
        if i is None:
            if event.button() == Qt.MouseButton.LeftButton and not event.modifiers():
                self.clear_selection()
            return
        track = self.track()
        token = track[i].get("group")
        group = {
            j for j, s in enumerate(track) if token and s.get("group") == token
        } or {i}
        self._ctrl_toggle = None
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._ctrl_toggle = self.selected ^ group
            if i not in self.selected:
                self.selected = group
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.selected ^= group
        elif event.modifiers() & Qt.KeyboardModifier.AltModifier:
            self.selected = {i}
        elif i not in self.selected:
            self.selected = group
        self.studio.focus_lane(self)
        self.refresh()
        if event.button() == Qt.MouseButton.LeftButton and i in self.selected:
            sorting = self.mode.currentIndex() != 1 and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.drag = (x, edge, i, sorting)
            self.timeline._video_drag_active = True
            self.order_preview = self.adjust_preview = None
            self.order_error = ""

    def _preview_adjust(self, track, i, edge, t):
        try:
            result, index = edits.adjust_clip(track, i, edge, t, self.floor(), self.ceiling(), self.mode.currentIndex() == 2)
        except ValueError as exc:
            self.order_error = str(exc)
            self.marker = None
            self.info.setText("無法調整")
            return
        a = max(self.floor(), result[index]["start_sec"])
        b = result[index]["end_sec"]
        self.marker = b if edge == i + 1 else a
        self.ghosts = [(a, b)]
        self.adjust_preview = result, index
        shortened = edge is None and b - a < track[i]["end_sec"] - max(self.floor(), track[i]["start_sec"]) - .01
        self.info.setText(("尾端暫藏 " if shortened else "長度 ") + f"{b - a:.2f} 秒")

    def _preview_order(self, x, track):
        tl = self.timeline
        t = max(self.floor(), tl._x_to_sec(x))
        # The slot under the pointer is the destination, even if its far
        # edge lies beyond the zoomed viewport.
        target = next((i for i, shot in enumerate(track) if t < shot["end_sec"]), len(track) - 1)
        if t >= self.ceiling():
            self.order_error = "超出主片終點"
            self.marker = None
            return
        gap = target + int(target > max(self.selected))
        try:
            self.order_preview = edits.reorder(track, self.selected, gap, self.floor(), self.ceiling())
        except ValueError as exc:
            self.order_error = str(exc)
            self.marker = None
            return
        result, selected = self.order_preview
        floor = self.floor()
        position = sum(not s.get("fill") and s["end_sec"] > floor and s["start_sec"] < self.ceiling() for s in result[:min(selected)])
        self.info.setText(f"移至第 {position + 1} 鏡")
        self.marker = max(floor, result[min(selected)]["start_sec"])
        self.ghosts = [(max(self.floor(), result[j]["start_sec"]), result[j]["end_sec"])
                       for j in sorted(selected)]

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if not self.drag:
            i, edge = self.hit(x)
            self.setCursor(
                Qt.CursorShape.SizeHorCursor
                if edge is not None
                else Qt.CursorShape.OpenHandCursor
            )
            return
        self.ghosts.clear()
        origin, edge, i, sorting = self.drag
        self.order_preview = self.adjust_preview = None
        self.order_error = ""
        track = self.track()
        if not self.selected or i >= len(track) or max(self.selected) >= len(track):
            self.marker = None
            return
        tl = self.timeline
        point = tl._x_to_sec(x)
        target = next((n for n, s in enumerate(track) if point < s["end_sec"]), len(track)-1)
        free = any(0 <= n < len(track) and track[n].get("fill") for n in (i-1, i+1))
        floor = self.floor()
        single = sum(not s.get("fill") and s["end_sec"] > floor and s["start_sec"] < self.ceiling() for s in track) == 1
        slide = (sorting and len(self.selected) == 1 and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                 and (single or (free and (target == i or track[target].get("fill")))))
        if abs(x - origin) < 3:
            self.marker = None
        elif edge is not None or slide:
            self.setCursor(Qt.CursorShape.SizeHorCursor if edge is not None else Qt.CursorShape.ClosedHandCursor)
            t = point
            if edge is None:
                t += max(floor, track[i]["start_sec"]) - tl._x_to_sec(origin)
            # Converting two rounded mouse coordinates back to seconds can
            # leave a one-pixel gap at the manually specified song start.
            if abs(tl._sec_to_x(t) - tl._sec_to_x(floor)) <= 1.1:
                t = floor
            self._preview_adjust(track, i, edge, self.snap_time(t, event.modifiers() & Qt.KeyboardModifier.AltModifier))
        elif sorting:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._preview_order(x, track)
        else:
            t = point + track[min(self.selected)]["start_sec"] - tl._x_to_sec(origin)
            self.marker = max(floor, self.snap_time(max(0, t), event.modifiers() & Qt.KeyboardModifier.AltModifier))
            delta = self.marker - track[min(self.selected)]["start_sec"]
            self.ghosts = [(track[j]["start_sec"] + delta, track[j]["end_sec"] + delta)
                           for j in sorted(self.selected)]
        self.update()

    def mouseReleaseEvent(self, event):
        self.ghosts.clear()
        if not self.drag:
            return
        self.mouseMoveEvent(event)
        self.timeline._video_drag_active = False
        origin, edge, i, sorting = self.drag
        t = self.marker
        order, error, adjustment = self.order_preview, self.order_error, self.adjust_preview
        self.drag = self.marker = self.order_preview = self.adjust_preview = None
        self.order_error = ""
        self.unsetCursor()
        self.ghosts.clear()
        self.refresh()
        if error:
            self.warn(error)
            return
        if adjustment is not None:
            result, index = adjustment
            if result != self.track():
                for shot in result:
                    if shot.get("fill") and not shot["path"]:
                        shot["path"] = self.studio.track_background()
                self.commit(result, "調整長度" if edge is not None else "移動影像", {index},
                            trimmed=index if edge == i else
                            edge if edge is not None and self.mode.currentIndex() == 2 and edge < len(result)
                            and not result[edge].get("fill") else None)
            return
        if order is not None:
            result, chosen = order
            if result != self.track():
                self.commit(result, "分鏡排序", chosen)
            else:
                self.studio._set_status("此處沒有空位。拖至另一鏡可排序，拖兩側把手可改長度。", theme.HINT)
            return
        if t is None:
            if self._ctrl_toggle is not None:
                self.selected = self._ctrl_toggle
                self.refresh()
            return
        track = self.track()
        try:
            copying = event.modifiers() & Qt.KeyboardModifier.ControlModifier
            clips = [track[j] for j in sorted(self.selected)]
            self.place(clips, t, None if copying else self.selected)
        except ValueError as exc:
            self.warn(str(exc))

    def wheelEvent(self, event):
        self.timeline.wheelEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), theme.color(theme.PANEL))
        p.setPen(theme.color(theme.TEXT_2))
        p.drawText(10, 26, "影像")
        tl = self.timeline
        start = int(tl._track_x0())
        p.setClipRect(start, 0, int(tl._track_w()), self.height())
        track, selected = self.order_preview or (self.track(), self.selected)
        if self.adjust_preview:
            track, index = self.adjust_preview
            selected = {index}
        floor, ceiling = self.floor(), self.ceiling()
        if not track:
            title = (
                os.path.basename(self.studio.ent_visual.text())
                or "從素材庫拖曳圖片或影片至任一時間點"
            )
            p.drawText(start + 8, 26, title)
        rank = 0
        for i, shot in enumerate(track):
            active = not shot.get("fill") and shot["end_sec"] > floor and shot["start_sec"] < ceiling
            rank += int(active)
            x = tl._sec_to_x(max(floor, shot["start_sec"]))
            width = tl._sec_to_x(min(ceiling, shot["end_sec"])) - x
            if shot["end_sec"] <= floor or width <= 1 or x + width < start or x >= self.width():
                continue
            r = QRectF(x, 3, width - 1, 36)
            shade = theme.BUTTON if shot.get("fill") else theme.TRACK_CLIP_ALT if i % 2 else theme.TRACK_CLIP
            p.fillRect(r, theme.color(theme.LINE if i in selected else shade))
            if i in selected:
                p.setPen(theme.color(theme.WHITE))
                p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
            if shot.get("group"):
                p.fillRect(QRectF(x, 3, width - 1, 3), theme.color(theme.SUGGEST))
            if (active and i and not shot.get("hard_cut") and not track[i - 1].get("fill")
                    and shot["start_sec"] > floor):
                span = min(.95, .35 * (shot["start_sec"] - track[i - 1]["start_sec"]))
                left = tl._sec_to_x(shot["start_sec"] - span)
                p.fillRect(QRectF(left, 35, max(1, x - left), 4), theme.color(theme.WARN))
            if active and not shot.get("locked") and width >= 12:
                handle = theme.color(theme.WHITE if i in selected else theme.HINT)
                for px in (x + 2, x + width - 6):
                    p.fillRect(QRectF(px, 11, 3, 20), handle)
            p.setPen(theme.color(theme.TEXT))
            label = ("鎖定 " if shot.get("locked") else "") + (
                "底圖 " if shot.get("fill") else ""
            )
            label += (f"{rank:02d}  " if active else "") + os.path.basename(shot["path"])
            if width > 22:
                p.drawText(
                    r.adjusted(9, 0, -9, 0), Qt.AlignmentFlag.AlignVCenter,
                    p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle, int(width - 20))
                )
        if self.ceiling() < self.studio.audio_duration:
            boundary = max(start, int(tl._sec_to_x(self.ceiling())))
            if boundary < self.width():
                p.fillRect(boundary, 0, self.width() - boundary, 43, theme.color(theme.DEEP, 195))
                p.fillRect(boundary, 0, 2, 43, theme.color(theme.LINE))
        if floor > 0:
            boundary = int(tl._sec_to_x(floor))
            if boundary >= start:
                p.fillRect(start, 0, boundary - start, 43, theme.color(theme.DEEP, 195))
                p.fillRect(boundary - 2, 0, 2, 43, theme.color(theme.LINE))
                caption = "主片起點 " + self.studio._format_mmss_short(floor)
                size = p.fontMetrics().horizontalAdvance(caption)
                if min(boundary, self.width()) - start >= size + 12:
                    p.setPen(theme.color(theme.TEXT_2))
                    p.drawText(start + 8, 26, caption)
        p.fillRect(int(tl._sec_to_x(tl._cur_time)), 0, 2, 43, theme.color(theme.PLAYHEAD))
        for a, b in self.ghosts:
            left = tl._sec_to_x(a)
            ghost = QRectF(left, 3, tl._sec_to_x(b) - left, 36)
            valid = not (self.drop_x is not None and getattr(self, "invalid_drop", False)) and a >= self.floor() and b <= self.ceiling() + .001
            p.fillRect(ghost, theme.color(theme.OK, 85) if valid else theme.color(theme.BAD, 110))
            p.setPen(theme.color(theme.OK if valid else theme.BAD))
            p.drawRect(ghost)
        if self.marker is not None:
            x = int(tl._sec_to_x(self.marker))
            p.fillRect(x, 0, 2, 43, theme.color(theme.WARN))
            if self.order_preview:
                p.fillRect(x - 4, 0, 10, 4, theme.color(theme.WARN))
                p.fillRect(x - 4, 39, 10, 4, theme.color(theme.WARN))
            else:
                text = f"{self.marker:.2f}s"
                if self.adjust_preview:
                    a, b = self.ghosts[0]
                    text = f"{a:.2f} – {b:.2f} 秒"
                if self.drop_x is not None:
                    replace = any(s["start_sec"] == self.marker and not s.get("fill") for s in track)
                    a, b = self.ghosts[0]
                    text = ("替換 " if replace else "放置 ") + f"{a:.2f} – {b:.2f} 秒"
                width = p.fontMetrics().horizontalAdvance(text) + 14
                label = min(self.width() - width - 4, x + 5)
                p.fillRect(label, 8, width, 24, theme.color(theme.DEEP))
                p.setPen(theme.color(theme.WARN))
                p.drawText(label + 6, 25, text)
        p.end()
