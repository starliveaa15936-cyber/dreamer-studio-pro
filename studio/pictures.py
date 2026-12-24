"""Shows what a style, transition, subtitle animation or camera move looks like, with the project's own picture.

The pictures are made by core/thumbs.py in one background thread and kept until the project or the settings change.
"""

import os
from collections import OrderedDict

from PIL import Image
from PyQt6.QtCore import QObject, QRectF, QRunnable, QSize, Qt, QThread, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QGridLayout, QPushButton, QSizePolicy, QWidget

import ui_theme as theme
from core import thumbs
from core.logging_utils import get_logger
from mv_renderer import BUILT_IN_PRESETS

logger = get_logger("pictures")
ROOM = 240  # Pictures kept: enough to undo and compare several projects' worth of styles.


def to_qimage(image):
    image = image.convert("RGB")
    w, h = image.size
    return QImage(image.tobytes(), w, h, w * 3, QImage.Format.Format_RGB888).copy()


class _Job(QRunnable):
    def __init__(self, store, key, make):
        super().__init__()
        self.store, self.key, self.make = store, key, make

    def run(self):
        result = None
        if self.key in self.store.wanted:  # Nobody waits any more once the settings have moved on.
            try:
                made = self.make()
                if isinstance(made, Image.Image):
                    result = to_qimage(made)
                else:
                    result = to_qimage(made[0]), [to_qimage(f) for f in made[1]]
            except Exception:  # noqa: BLE001 - a missing thumbnail must not disturb the work
                logger.warning("縮圖產生失敗", exc_info=True)
        try:
            self.store.made.emit(self.key, result)
        except RuntimeError:  # The window is gone. An error leaving run() would end the whole program.
            pass


class PictureStore(QObject):
    """Makes pictures in the background and remembers them by key."""

    made = pyqtSignal(object, object)
    ready = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.pool.setThreadPriority(QThread.Priority.LowPriority)
        self.kept, self.wanted, self.failed = OrderedDict(), set(), set()
        self.made.connect(self._receive)

    def get(self, key):
        if key in self.kept:
            self.kept.move_to_end(key)
        return self.kept.get(key)

    def ask(self, key, make):
        if key not in self.kept and key not in self.wanted and key not in self.failed:
            self.wanted.add(key)
            self.pool.start(_Job(self, key, make))

    def forget(self, keep=()):
        """Drop requests nobody needs now. ``keep`` lists the keys that are still wanted."""
        self.wanted.intersection_update(keep)

    def _receive(self, key, result):
        waited = key in self.wanted
        self.wanted.discard(key)
        if result is None:
            if waited:
                self.failed.add(key)
            return
        self.kept[key] = result
        while len(self.kept) > ROOM:
            self.kept.popitem(last=False)
        self.ready.emit(key)

    def stop(self):
        self.wanted.clear()
        self.pool.clear()


def _stamp(path):
    try:
        return path, os.stat(path).st_mtime_ns
    except OSError:
        return "", 0


def project_pictures(studio):
    """The files of the first two different pictures in the project, in the order they are shown."""
    paths = [it["path"] for it in studio.storyboard_items if it.get("path") and not it.get("fill")]
    paths.append(studio.ent_visual.text().strip())
    seen = [p for p in dict.fromkeys(paths) if os.path.isfile(p)]
    return (seen + ["", ""])[:2]


class StyleCard(QPushButton):
    """A style: what the video would look like, and its name. The one in use has a ring."""

    PICTURE = 16 / 9

    def __init__(self, name):
        super().__init__(theme.plain(name))
        self.name, self.image, self.in_use = name, None, False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(100)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return int(round((width - 6) / self.PICTURE)) + 6 + 26

    def sizeHint(self):
        return QSize(138, self.heightForWidth(138))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setFixedHeight(self.heightForWidth(self.width()))

    def show_picture(self, image, in_use):
        if image is not self.image or in_use != self.in_use:
            self.image, self.in_use = image, in_use
            self.setAccessibleDescription("使用中" if in_use else "")
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(3, 3, self.width() - 6, self.height() - 32)
        clip = QPainterPath()
        clip.addRoundedRect(area, 6, 6)
        p.fillPath(clip, theme.color(theme.DEEP))
        if self.image is not None:
            p.save()
            p.setClipPath(clip)
            size = self.image.size().scaled(area.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            if self.image.width() > self.image.height():
                box = QRectF(area)
            box.moveCenter(area.center())
            scale = self.devicePixelRatioF()  # A smooth scaled copy; drawing it four times smaller would shimmer.
            small = self.image.scaled((box.size() * scale).toSize(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
            p.drawImage(box, small)
            p.restore()
        ring = theme.ACCENT if self.in_use else theme.TEXT_2 if self.hasFocus() or self.underMouse() else None
        if ring:
            p.setPen(QPen(theme.color(ring), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(area.adjusted(-2, -2, 2, 2), 8, 8)
        p.setPen(theme.color(theme.TEXT if self.in_use else theme.TEXT_2))
        p.setFont(theme.font(bold=self.in_use))
        room = QRectF(3, self.height() - 26, self.width() - 6, 24)
        p.drawText(room, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, int(room.width())))


class StyleGrid(QWidget):
    """The built-in styles. Each picture shows what a click would do, also with 「保留比例…」 on."""

    def __init__(self, studio):
        super().__init__()
        self.studio, self.store = studio, studio.pictures
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        self.cards, self.keys = {}, {}
        for i, name in enumerate(BUILT_IN_PRESETS):
            card = self.cards[name] = StyleCard(name)
            card.setToolTip(f"套用「{card.text()}」")
            card.clicked.connect(lambda _=False, n=name: studio.apply_builtin_preset(n))
            grid.addWidget(card, i // 2, i % 2)
        self.store.ready.connect(lambda key: self._paint_cards() if key in self.keys.values() else None)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.touch()

    def touch(self):
        """Something in the project changed. Cheap: it is called for every frame of the preview."""
        if self.isVisible() and not self.timer.isActive():
            self.timer.start()

    def refresh(self):
        s = self.studio
        settings = s._collect_settings_dict()
        keep = s.sw_preset_keep_layout.isChecked()
        source = project_pictures(s)[0]
        cover = s.ent_cd_cover.text().strip()
        title = s.ent_song_title.text().strip() or "歌曲名稱"
        project = _stamp(source), _stamp(cover), title
        now = thumbs.look_key(settings), settings["bg_motion"]
        looks, self.in_use = {}, set()
        for name, preset in BUILT_IN_PRESETS.items():
            look = looks[name] = thumbs.styled(settings, preset, keep)
            self.keys[name] = "style", thumbs.look_key(look), project
            if now == (thumbs.look_key(look), look["bg_motion"]):
                self.in_use.add(name)
        if not s.audio_player.is_playing:  # Playback gets the processor to itself; the pictures follow when it stops.
            for name, key in self.keys.items():
                self.store.ask(key, lambda look=looks[name]: thumbs.style_picture(look, source, cover, title))
            self.store.forget([k for k in self.store.wanted if k[0] != "style" or k in self.keys.values()])
        self._paint_cards()

    def _paint_cards(self):
        for name, card in self.cards.items():
            # The former picture stays until the new one is there, so nothing flickers.
            card.show_picture(self.store.get(self.keys[name]) or card.image, name in self.in_use)


class ChoicePictures(QObject):
    """Puts pictures in front of the choices of a drop-down list; the one being pointed at plays."""

    def __init__(self, combo, store, plan):
        """``plan(index)`` returns (key, make), or None for a choice without a picture."""
        super().__init__(combo)
        self.combo, self.store, self.plan = combo, store, plan
        self.keys, self.step = {}, 0
        self.timer = QTimer(self)
        self.timer.setInterval(90)
        self.timer.timeout.connect(self._play)
        store.ready.connect(self._arrived)
        combo.opened.connect(self.open)
        combo.closed.connect(self.timer.stop)
        combo.itemDelegate().pictures = self
        combo.view().setMinimumWidth(268)

    def open(self):
        self.keys.clear()
        for i in range(self.combo.count()):
            planned = self.plan(i)
            if planned:
                self.keys[i] = planned[0]
                self.store.ask(*planned)
        self.step = 0
        self.combo.view().doItemsLayout()  # The list may still have the row height from before it had pictures.
        self.timer.start()

    def _arrived(self, key):
        if key in self.keys.values() and self.timer.isActive():
            self.combo.view().viewport().update()

    def _play(self):
        self.step += 1
        self.combo.view().viewport().update()

    def picture(self, index, playing):
        """What to draw for one row now, or None while it is being made."""
        made = self.store.get(self.keys.get(index))
        if made is None:
            return None
        still, frames = made
        return frames[self.step % len(frames)] if playing else still


def add_choice_pictures(studio):
    """Connects the lists for transitions, subtitle animations and camera moves to pictures of the project."""
    clip = studio.video_lane.inspector
    store = studio.pictures

    def between(label, first, second):
        def make():
            a = thumbs.picture(first)
            return thumbs.transition_frames(label, a, thumbs.picture(second) if second else thumbs.other(a))
        return ("transition", label, _stamp(first), _stamp(second)), make

    def camera(kind, path):
        return ("camera", kind, _stamp(path)), lambda: thumbs.camera_frames(kind, thumbs.picture(path))

    def of_project(i):
        return between(studio.cb_storyboard_transition.itemText(i), *project_pictures(studio))

    def of_clip(i):
        shots, at = studio.storyboard_items, min(studio.video_lane.selected, default=0)
        first, second = project_pictures(studio)
        if 0 < at < len(shots) and all(os.path.isfile(shots[k]["path"]) for k in (at - 1, at)):
            first, second = shots[at - 1]["path"], shots[at]["path"]
        return between(clip.transition.itemData(i) or studio.cb_storyboard_transition.currentText(), first, second)

    def words(i):
        path = project_pictures(studio)[0]
        label = studio.cb_sub_effect.itemText(i)
        return ("words", label, _stamp(path)), lambda: thumbs.subtitle_frames(label, thumbs.picture(path))

    def of_shot(i):
        shots, at = studio.storyboard_items, min(studio.video_lane.selected, default=-1)
        path = shots[at]["path"] if 0 <= at < len(shots) and os.path.isfile(shots[at]["path"]) else project_pictures(studio)[0]
        return camera(clip.camera.itemData(i) or studio.cb_bg_motion.currentText(), path)

    def of_background(i):
        return camera(studio.cb_bg_motion.itemText(i), project_pictures(studio)[0])

    for combo, plan in ((studio.cb_storyboard_transition, of_project), (clip.transition, of_clip),
                        (studio.cb_sub_effect, words), (clip.camera, of_shot), (studio.cb_bg_motion, of_background)):
        ChoicePictures(combo, store, plan)
