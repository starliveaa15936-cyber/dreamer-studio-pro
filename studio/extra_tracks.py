"""The overlay lane and the sound-effect lane below the picture track."""

import os

from PyQt6.QtCore import QEvent, QRectF, Qt
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QMenu, QPushButton,
                             QToolTip, QWidget)

import ui_theme as theme
from core.overlay_track import BLENDS, MIN_SECONDS, is_video
from studio.arrange_dialog import combo, seconds
from studio.media_bin import AUDIO, IMAGES, VIDEOS, _video_length
from studio.workspace import SelectionPanel, hint

ROW, ROWS = 19, 4


def media_length(path):
    """Seconds in the file; None for a still picture."""
    if path.lower().endswith(IMAGES):
        return None
    if path.lower().endswith(VIDEOS):
        return _video_length(path, os.stat(path).st_mtime_ns)
    from core.render_engine import probe_media_info

    length = float(probe_media_info(path).get("duration") or 0)
    if length <= 0:
        raise ValueError("無法讀取音訊長度")
    return round(length, 3)


class ItemInspector(SelectionPanel):
    """Every change takes effect at once, like the clip settings."""

    def __init__(self, lane):
        super().__init__()
        self.lane = lane
        self.name = hint()
        self.add(self.name)
        near, far = QFormLayout(), QFormLayout()
        self.boxes = {}
        for key, label, box in lane.fields():
            box.setAccessibleName(label)
            if key in ("x", "y"):
                box.setToolTip("0 為置中")
            self.boxes[key] = box
            (near if key in lane.COMMON else far).addRow(label, box)
            if isinstance(box, QComboBox):
                box.currentIndexChanged.connect(self.apply)
            else:
                box.setKeyboardTracking(False)
                box.valueChanged.connect(self.apply)
        for form, put in ((near, self.add), (far, self.add_more)):
            part = QWidget()
            form.setContentsMargins(0, 0, 0, 0)
            part.setLayout(form)
            put(part)
        for label, action in lane.actions():
            button = QPushButton(label)
            button.clicked.connect(action)
            self.add_more(button)
        self.add_more(hint(lane.HELP))
        self._loading = False
        self.refresh()

    def values(self):
        return {k: b.currentData() if isinstance(b, QComboBox) else round(b.value(), 3) for k, b in self.boxes.items()}

    def refresh(self):
        item = self.lane.item()
        self._loading = True
        try:
            missing = item and not os.path.isfile(item["path"])
            self.name.setText(("找不到 " if missing else "") + os.path.basename(item["path"]) if item
                              else f"尚未選取{self.lane.LABEL}片段")
            for key, box in self.boxes.items():
                box.setEnabled(item is not None)
                value = (item or {}).get(key, self.lane.DEFAULTS.get(key, 0))
                if isinstance(box, QComboBox):
                    box.setCurrentIndex(max(0, box.findData(value)))
                else:
                    box.setValue(float(value or 0))
            if item and "clip_in" in self.boxes:
                self.boxes["clip_in"].setEnabled(not item["path"].lower().endswith(IMAGES))
        finally:
            self._loading = False
        self._loaded = self.values()

    def apply(self):
        lane = self.lane
        if self._loading or lane.item() is None:
            return
        changed = {k: v for k, v in self.values().items() if v != self._loaded[k]}
        if not changed:
            return
        try:
            lane.change(lane.selected, changed)
        except (ValueError, OSError) as exc:
            lane.warn(str(exc))
        self.refresh()


class ItemLane(QWidget):
    KEY = LABEL = HELP = ""
    ACCEPTS = COMMON = ()
    DEFAULTS = {}
    COLOR = theme.TRACK_OVERLAY

    def __init__(self, studio):
        super().__init__()
        self.studio, self.timeline = studio, studio.timeline
        self.timeline.installEventFilter(self)
        self.selected = None
        self.waiting = False
        self.drag = self.preview = self.ghost = None
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(self.HELP)
        self.inspector = ItemInspector(self)
        self.refresh()

    # ---- data -------------------------------------------------------------------------
    def items(self):
        return getattr(self.studio, self.KEY)

    def item(self):
        items = self.items()
        return items[self.selected] if self.selected is not None and self.selected < len(items) else None

    def rows(self, items):
        """Overlapping items go on separate rows, in the order in which they were added."""
        placed, rows = [], []
        for item in items:
            taken = {r for other, r in zip(items, placed)
                     if other["start_sec"] < item["end_sec"] and item["start_sec"] < other["end_sec"]}
            rows.append(next((r for r in range(ROWS) if r not in taken), ROWS - 1))
            placed.append(rows[-1])
        return rows

    def refresh(self):
        if self.item() is None:
            self.selected = None
        self.setFixedHeight(max(1, max(self.rows(self.items()), default=0) + 1) * ROW + 5)
        # An empty track takes no room. It appears while media is being dragged from the shelf.
        self.setHidden(not self.items() and not self.waiting)
        self.inspector.refresh()
        self.update()
        self.studio.lane_changed(self)

    def has_selection(self):
        return self.item() is not None

    def clear_selection(self):
        self.selected = None
        self.refresh()

    def offer(self, path):
        """Show the track as a drop target while ``path`` is being dragged; empty when the drag ends."""
        self.waiting = path.lower().endswith(self.ACCEPTS) if path else False
        self.refresh()

    def warn(self, message):
        self.studio._set_status(message, theme.WARN)
        QToolTip.showText(self.mapToGlobal(self.rect().center()), message, self)

    def commit(self, items, label, selected, merge=None):
        self.selected = selected
        self.studio.apply_items(self.KEY, items, label, merge and (self.KEY, *merge))

    def check(self, item, changed=None):
        """Return a valid copy, or raise ValueError with the reason."""
        item = dict(item, **(changed or {}))
        total = self.studio.audio_duration
        item["start_sec"], item["end_sec"] = round(item["start_sec"], 3), round(min(item["end_sec"], total), 3)
        if item["start_sec"] < 0 or item["end_sec"] - item["start_sec"] < MIN_SECONDS - 1e-6:
            raise ValueError(f"{self.LABEL}片段至少 {MIN_SECONDS} 秒，且需在歌曲範圍內")
        if float(item.get("clip_in") or 0) > 0 and os.path.isfile(item["path"]):
            length = media_length(item["path"])
            if length is not None and item["clip_in"] > length - MIN_SECONDS:
                raise ValueError(f"素材只有 {length:.2f} 秒，請縮小素材起點")
        return item

    def change(self, index, changed):
        items = [dict(i) for i in self.items()]
        items[index] = self.check(items[index], changed)
        self.commit(items, f"{self.LABEL}設定", index, (index, *sorted(changed)))

    def add(self, path, second):
        path = os.path.abspath(path)
        if not path.lower().endswith(self.ACCEPTS):
            self.warn(f"{self.LABEL}軌只接受{self.KIND}")
            return False
        if self.studio.audio_duration < 0.5:
            self.warn("請先載入主音樂")
            return False
        try:
            if not os.path.isfile(path):
                raise ValueError("素材已遺失，請重新匯入")
            length = media_length(path) or 5.0
            item = self.check(self.created(path, second, second + length))
        except (ValueError, OSError) as exc:
            self.warn(str(exc))
            return False
        items = [dict(i) for i in self.items()] + [item]
        self.commit(items, f"加入{self.LABEL}", len(items) - 1)
        self.show_panel()
        return True

    def created(self, path, start, end):
        return dict(self.DEFAULTS, path=path, start_sec=start, end_sec=end)

    def delete(self):
        if self.item() is not None:
            items = [dict(i) for n, i in enumerate(self.items()) if n != self.selected]
            self.commit(items, f"刪除{self.LABEL}", None)

    def duplicate(self):
        item = self.item()
        if item is None:
            return
        length = item["end_sec"] - item["start_sec"]
        try:
            copy = self.check(item, dict(start_sec=item["end_sec"], end_sec=item["end_sec"] + length))
        except ValueError as exc:
            self.warn(str(exc))
            return
        items = [dict(i) for i in self.items()] + [copy]
        self.commit(items, f"複製{self.LABEL}", len(items) - 1)

    def show_panel(self):
        self.studio.show_clip_panel(self)

    # ---- pointer ----------------------------------------------------------------------
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint:
            self.update()
        return False

    def hit(self, x, y):
        """(index, -1 left edge | 0 body | 1 right edge). The topmost item wins."""
        items, tl = self.items(), self.timeline
        row = int((y - 2) // ROW)
        for i, r in reversed(list(enumerate(self.rows(items)))):
            left, right = tl._sec_to_x(items[i]["start_sec"]), tl._sec_to_x(items[i]["end_sec"])
            right = max(right, left + 6)
            if r == row and left - 2 <= x <= right + 2:
                margin = min(7, (right - left) / 4)
                return i, -1 if x <= left + margin else 1 if x >= right - margin else 0
        return None, 0

    def mousePressEvent(self, event):
        self.setFocus()
        x, y = event.position().x(), event.position().y()
        index, edge = self.hit(x, y)
        self.selected = index
        self.studio.focus_lane(self)
        self.refresh()
        if index is not None and event.button() == Qt.MouseButton.LeftButton:
            self.drag = (x, index, edge)
            self.timeline._video_drag_active = True

    def moved(self, x, free=False):
        """The dragged item at its new place."""
        start_x, index, edge = self.drag
        tl, item = self.timeline, dict(self.items()[index])
        snap = lambda t: self.studio.video_lane.snap_time(t, free)
        delta = tl._x_to_sec(x) - tl._x_to_sec(start_x)
        total, length = self.studio.audio_duration, item["end_sec"] - item["start_sec"]
        moving = not item["path"].lower().endswith(IMAGES)
        if edge == 0:
            start = max(0.0, min(snap(item["start_sec"] + delta), total - length))
            item.update(start_sec=start, end_sec=start + length)
        elif edge < 0:
            low = max(0.0, item["start_sec"] - float(item.get("clip_in") or 0)) if moving else 0.0
            start = max(low, min(snap(item["start_sec"] + delta), item["end_sec"] - MIN_SECONDS))
            if moving:  # The remaining part keeps its timing.
                item["clip_in"] = round(float(item.get("clip_in") or 0) + start - item["start_sec"], 3)
            item["start_sec"] = start
        else:
            item["end_sec"] = max(item["start_sec"] + MIN_SECONDS, min(snap(item["end_sec"] + delta), self.latest(item)))
        item["start_sec"], item["end_sec"] = round(item["start_sec"], 3), round(item["end_sec"], 3)
        return item

    def latest(self, item):
        return self.studio.audio_duration

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if not self.drag:
            index, edge = self.hit(x, event.position().y())
            self.setCursor(Qt.CursorShape.ArrowCursor if index is None else
                           Qt.CursorShape.SizeHorCursor if edge else Qt.CursorShape.OpenHandCursor)
            return
        if self.preview is None and abs(x - self.drag[0]) < 3:
            return
        try:
            self.preview = self.moved(x, bool(event.modifiers() & Qt.KeyboardModifier.AltModifier))
        except (ValueError, OSError) as exc:
            self.warn(str(exc))
        self.update()

    def mouseReleaseEvent(self, event):
        if not self.drag:
            return
        (_, index, edge), new = self.drag, self.preview
        self.drag = self.preview = None
        self.timeline._video_drag_active = False
        if new is not None and new != self.items()[index]:
            items = [dict(i) for i in self.items()]
            items[index] = new
            self.commit(items, f"調整{self.LABEL}長度" if edge else f"移動{self.LABEL}", index)
        self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete()
        elif event.key() == Qt.Key.Key_D and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self.duplicate()
        elif event.key() == Qt.Key.Key_Escape:
            self.drag = self.preview = None
            self.timeline._video_drag_active = False
            self.selected = None
            self.refresh()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        index, _ = self.hit(event.pos().x(), event.pos().y())
        if index is None:
            return
        self.selected = index
        self.refresh()
        menu = QMenu(self)
        for label, action in [("設定", self.show_panel), *self.actions()]:
            menu.addAction(label).triggered.connect(action)
        menu.exec(event.globalPos())

    def wheelEvent(self, event):
        self.timeline.wheelEvent(event)

    # ---- drop from the media bin --------------------------------------------------------
    def _dragged(self, event):
        listing = self.studio.media_bin.listing
        row = listing.currentRow() if event.source() is listing else -1
        return self.studio.media_bin.paths[row] if row >= 0 else None

    def dragEnterEvent(self, event):
        if self._dragged(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dragMoveEvent(self, event):
        path = self._dragged(event)
        if path is None:
            return
        self.dragEnterEvent(event)
        t = self.studio.video_lane.snap_time(self.timeline._x_to_sec(event.position().x()))
        self.ghost = (t, path.lower().endswith(self.ACCEPTS))
        self.update()

    def dragLeaveEvent(self, event):
        self.ghost = None
        self.update()

    def dropEvent(self, event):
        path = self._dragged(event)
        self.ghost = None
        if path:
            self.dragEnterEvent(event)
            self.add(path, self.studio.video_lane.snap_time(self.timeline._x_to_sec(event.position().x())))
        self.update()

    # ---- painting -----------------------------------------------------------------------
    def paintEvent(self, event):
        p, tl = QPainter(self), self.timeline
        p.fillRect(self.rect(), theme.color(theme.PANEL))
        p.fillRect(0, self.height() - 1, self.width(), 1, theme.color(theme.DEEP))
        p.setPen(theme.color(theme.TEXT_2))
        p.drawText(10, 16, self.LABEL)
        start = int(tl._track_x0())
        p.setClipRect(start, 0, int(tl._track_w()), self.height())
        items = [dict(i) for i in self.items()]
        if self.preview and self.drag:
            items[self.drag[1]] = self.preview
        if not items:
            p.setPen(theme.color(theme.HINT))
            p.drawText(start + 8, 16, f"從素材庫拖入{self.KIND}")
        for i, (item, row) in enumerate(zip(items, self.rows(items))):
            left, right = tl._sec_to_x(item["start_sec"]), tl._sec_to_x(item["end_sec"])
            if right < start or left > self.width():
                continue
            r = QRectF(left, 2 + min(row, self.height() // ROW - 1) * ROW, max(4, right - left - 1), ROW - 2)
            p.fillRect(r, theme.color(self.COLOR))
            if i == self.selected:
                p.setPen(theme.color(theme.WHITE))
                p.drawRect(r.adjusted(.5, .5, -.5, -.5))
            p.setPen(theme.color(theme.TEXT if os.path.isfile(item["path"]) else theme.BAD))
            if r.width() > 20:
                p.drawText(r.adjusted(7, 0, -5, 0), Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(
                    os.path.basename(item["path"]), Qt.TextElideMode.ElideMiddle, int(r.width() - 12)))
        lane = self.studio.video_lane
        low, high = tl._sec_to_x(lane.floor()), tl._sec_to_x(lane.ceiling())
        shade = theme.color(theme.DEEP, 170)  # Outside the exported range.
        if low > start:
            p.fillRect(QRectF(start, 0, low - start, self.height()), shade)
        if high < self.width():
            p.fillRect(QRectF(max(start, high), 0, self.width(), self.height()), shade)
        if self.ghost:
            p.fillRect(QRectF(tl._sec_to_x(self.ghost[0]), 0, 3, self.height()),
                       theme.color(theme.OK if self.ghost[1] else theme.BAD))
        p.fillRect(int(tl._sec_to_x(tl._cur_time)), 0, 2, self.height(), theme.color(theme.PLAYHEAD))
        p.end()


def _percent(low, high, step=1):
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setSingleStep(step)
    box.setSuffix(" %")
    return box


class OverlayLane(ItemLane):
    KEY, LABEL, KIND = "overlay_items", "覆蓋", "圖片或影片"
    HELP = ("疊在畫面上方、歌詞與 CD 下方的圖片或影片。透明 PNG／WebP、含透明的 MOV／WebM 會保留透明；"
            "黑底光效請選「去除黑底」。影片較短時自動循環，聲音不會放入。拖中間移動，拖兩端改長度，Del 刪除。")
    ACCEPTS = IMAGES + VIDEOS
    COMMON = ("scale", "opacity", "blend")
    DEFAULTS = dict(x=0, y=0, scale=100, opacity=100, fade_in=0.3, fade_out=0.3, blend="normal", clip_in=0)

    def fields(self):
        return [("start_sec", "起點", seconds(0)), ("end_sec", "終點", seconds(0)),
                ("clip_in", "素材起點", seconds(0)), ("scale", "畫面寬度", _percent(1, 400)),
                ("x", "水平位置", _percent(-150, 150)), ("y", "垂直位置", _percent(-150, 150)),
                ("opacity", "不透明度", _percent(0, 100, 5)), ("fade_in", "淡入", seconds(0)),
                ("fade_out", "淡出", seconds(0)), ("blend", "疊加方式", combo(BLENDS))]

    def actions(self):
        return [("移到最上層", self.raise_item), ("在後方複製一份", self.duplicate), ("刪除", self.delete)]

    def created(self, path, start, end):
        # A clip usually covers the picture; a still is usually a logo or a sticker.
        return dict(super().created(path, start, end), scale=100 if is_video(path) else 40)

    def raise_item(self):
        if self.item() is not None and self.selected < len(self.items()) - 1:
            items = [dict(i) for i in self.items()]
            items.append(items.pop(self.selected))
            self.commit(items, "覆蓋移到最上層", len(items) - 1)


class SoundLane(ItemLane):
    KEY, LABEL, KIND = "sfx_items", "音效", "音訊檔"
    HELP = ("疊加在主音樂上的音效，不受歌曲音量曲線影響，主片、短片與批次都會包含。"
            "拖中間移動，拖兩端改長度，Del 刪除。")
    ACCEPTS = AUDIO
    COMMON = ("gain_db", "fade_in", "fade_out")
    DEFAULTS = dict(gain_db=0, fade_in=0, fade_out=0, clip_in=0)
    COLOR = theme.TRACK_SOUND

    def fields(self):
        gain = QDoubleSpinBox()
        gain.setRange(-60, 12)
        gain.setSuffix(" dB")
        return [("start_sec", "起點", seconds(0)), ("end_sec", "終點", seconds(0)),
                ("clip_in", "素材起點", seconds(0)), ("gain_db", "音量", gain),
                ("fade_in", "淡入", seconds(0)), ("fade_out", "淡出", seconds(0))]

    def actions(self):
        return [("在後方複製一份", self.duplicate), ("刪除", self.delete)]

    def latest(self, item):
        """A sound does not repeat, so its slot ends with the sound."""
        length = media_length(item["path"]) if os.path.isfile(item["path"]) else None
        end = super().latest(item)
        return end if length is None else min(end, item["start_sec"] + length - float(item.get("clip_in") or 0))
