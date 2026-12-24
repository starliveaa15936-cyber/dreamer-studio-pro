import os
import ui_theme as theme
from ui_tools import tool_layout
from PyQt6.QtCore import QRect, Qt, QSize
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QWidget,
    QListWidget,
    QListWidgetItem,
    QFileDialog, QMessageBox,
    QVBoxLayout,
    QPushButton,
    QLineEdit,
    QLabel,
)


from collections import Counter
from functools import lru_cache
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QUrl, pyqtSignal
from PyQt6.QtGui import QImage, QImageReader, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QMenu,
    QSlider,
    QAbstractItemView,
    QListView,
    QStyledItemDelegate,
    QStyle,
)

IMAGES = (".jpg", ".jpeg", ".png", ".webp")
VIDEOS = (".mp4", ".mov", ".avi", ".mkv", ".webm")
AUDIO = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac")
SUPPORTED = IMAGES + VIDEOS + AUDIO


@lru_cache(maxsize=128)
def _video_length(path, modified):
    from core.video_reader import open_video

    with open_video(path, audio=False, target_resolution=(None, 200)) as clip:
        return round(clip.duration, 2)


def can_transition(left, right):
    return (not left.get("fill") and not right.get("fill")
            and left["path"].lower().endswith(IMAGES + VIDEOS)
            and right["path"].lower().endswith(IMAGES + VIDEOS))


def restore_legacy_transitions(shots):
    """Old timeline drops marked every clip as a cut, even after choosing an effect."""
    pairs = [(left, right) for left, right in zip(shots, shots[1:])
             if can_transition(left, right) and left["path"] != right["path"]]
    # Mixed projects may contain deliberate cuts. Preserve their existing choices.
    if not all(right.get("hard_cut") and "auto_transition" not in right
               and not right.get("transition") for _, right in pairs):
        return
    for left, right in pairs:
        if not left.get("locked") and not right.get("locked"):
            right.update(hard_cut=False, auto_transition=True)


def insert_cut(track, path, second, duration, floor, ceiling, replace=False):
    """Calculate the same complete edit for the drag preview and the drop."""
    from core import clip_track as edits
    if duration < edits.MIN:
        raise ValueError("請先載入音樂")
    t = round(max(second, floor), 2)
    if t >= ceiling:
        raise ValueError("放置位置超出主片終點")
    if not track:
        track = [dict(path="", start_sec=0, end_sec=duration, fill=True, hard_cut=True)]
    # A gap may consist of several background slots after trim/delete.
    # Only explicit overwrite may move the start to a nearby occupied cut.
    if replace:
        t = next((s["start_sec"] for s in track
                  if floor <= s["start_sec"] < ceiling and not s.get("fill")
                  and abs(round(s["start_sec"] - t, 2)) < edits.MIN), t)
    index = next((i for i, s in enumerate(track) if s["start_sec"] <= t < s["end_sec"]), None)
    if index is None:
        raise ValueError("游標不在影像軌內")
    current = track[index]
    if not replace and t == current["start_sec"] and not current.get("fill"):
        raise ValueError("此切點已有素材，若要替換請選「時間 · 移動覆寫」")
    if 0 < round(t - current["start_sec"], 2) < edits.MIN:
        raise ValueError("前方不足 0.5 秒，請移開或對準空白起點")
    # An occupied slot has a deliberate end, even when followed by empty space.
    end = min(ceiling, current["end_sec"])
    if current.get("fill"):
        for following in track[index + 1:]:
            if end >= ceiling or following.get("locked") or not following.get("fill"):
                break
            end = min(ceiling, following["end_sec"])
    if round(end - t, 2) < edits.MIN:
        raise ValueError("距下一鏡或主片終點不足 0.5 秒，請往前移")
    length = 10.0
    if path.lower().endswith(VIDEOS):
        try:
            length = _video_length(path, os.stat(path).st_mtime_ns)
        except Exception as exc:
            raise ValueError("無法讀取影片長度") from exc
        if length < edits.MIN:
            raise ValueError("影片不足 0.5 秒")
    end = min(end, round(t + length, 2))
    # The track cannot represent a remaining fragment shorter than half a second.
    for slot in track[index:]:
        if slot["end_sec"] >= end:
            if round(slot["end_sec"] - end, 2) < edits.MIN and slot["end_sec"] <= ceiling:
                end = slot["end_sec"]
            break
    shot = dict(path=path, start_sec=t, end_sec=end, hard_cut=True)
    shot["auto_transition"] = True
    result = edits.overwrite(track, shot)
    pos = result.index(shot)
    if pos and t > floor and can_transition(result[pos - 1], shot):
        shot["hard_cut"] = False
    edits.check(result, duration)
    return result, (t, end)


def _norm_path(path):
    text = str(path or "").strip()
    return os.path.normcase(os.path.normpath(text)) if text else ""


def kind(path):
    return (
        "影片"
        if path.lower().endswith(VIDEOS)
        else "音樂" if path.lower().endswith(AUDIO) else "圖片"
    )


def upright(path):
    """Phones store a portrait photo sideways with a note to turn it."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    return reader.read()


@lru_cache(maxsize=128)
def thumbnail(path, modified):
    if kind(path) == "影片":
        from core.video_reader import open_video as VideoFileClip

        with VideoFileClip(path, audio=False, target_resolution=(None, 200)) as clip:
            rgb = clip.get_frame(min(0.4, clip.duration / 3))
            h, w = rgb.shape[:2]
            raw = rgb.tobytes()
            image = QImage(
                raw, w, h, 3 * w, QImage.Format.Format_RGB888
            ).copy()
    else:
        image = upright(path)
    return image.scaled(
        192,
        108,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


class Results(QObject):
    ready = pyqtSignal(str, QImage)


class ThumbJob(QRunnable):
    def __init__(self, path, results):
        super().__init__()
        self.path, self.results = path, results

    def run(self):
        try:
            image = thumbnail(self.path, os.stat(self.path).st_mtime_ns)
        except Exception:
            image = QImage()
        self.results.ready.emit(self.path, image)


class CardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(104, 104)

    def paint(self, painter, option, index):
        path = index.data(Qt.ItemDataRole.UserRole)
        shelf = self.parent().shelf
        if (
            path
            and path not in shelf.requested
            and kind(path) != "音樂"
            and shelf.exists.get(path)
        ):
            shelf.requested.add(path)
            shelf.pool.start(ThumbJob(path, shelf.results))
        painter.save()
        r = option.rect.adjusted(3, 3, -3, -3)
        active = option.state & QStyle.StateFlag.State_Selected
        hover = option.state & QStyle.StateFlag.State_MouseOver
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(
            theme.color(theme.SELECTED if active else theme.HOVER if hover else theme.RAISED)
        )
        painter.drawRoundedRect(r, 6, 6)
        text = index.data() or ""
        name, _, info = text.partition("\n")
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        area = r.adjusted(4, 3, -4, -43)
        if icon and not icon.isNull():
            icon.paint(painter, area)
        else:
            mark = QRect(0, 0, 28, 28)
            mark.moveCenter(area.center())
            theme.draw_icon(painter, "music" if "音樂" in info else "視覺", mark, theme.HINT)
        painter.setPen(theme.color(theme.TEXT))
        painter.drawText(r.adjusted(3, 55, -3, -22), Qt.AlignmentFlag.AlignCenter, name)
        painter.setPen(theme.color(theme.ON_SELECTED if active else theme.HINT))
        painter.drawText(r.adjusted(3, 75, -3, -2), Qt.AlignmentFlag.AlignCenter, info)
        painter.restore()


class AssetList(QListWidget):
    def __init__(self, shelf):
        super().__init__()
        self.shelf = shelf
        self.setItemDelegate(CardDelegate(self))
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setGridSize(QSize(104, 104))
        self.setIconSize(QSize(92, 52))
        self.setUniformItemSizes(True)
        # Files dropped here go to the whole panel, see MediaBin.dropEvent.
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

    def startDrag(self, actions):
        item = self.currentItem()
        lanes = (self.shelf.studio.overlay_lane, self.shelf.studio.sound_lane)
        for lane in lanes:
            lane.offer(item.data(Qt.ItemDataRole.UserRole) if item else "")
        try:
            super().startDrag(actions)
        finally:
            for lane in lanes:
                lane.offer("")


class MediaBin(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setAcceptDrops(True)
        self.paths = []
        self.by_path = {}
        self.exists = {}
        self.labels = {}
        self.meta = {}
        self.patterns = {}
        self.requested = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.results = Results()
        self.results.ready.connect(self.receive)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 8)
        layout.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        add = QPushButton("匯入")
        theme.set_icon(add, "plus")
        menu = QMenu(add)
        menu.addAction("選擇檔案…", self.choose)
        menu.addAction("整個資料夾…", self.folder)
        theme.attach_menu(add, menu)
        row.addWidget(add, 1)
        self.gen_button = QPushButton("AI 生成")
        self.gen_button.setToolTip("用 Gen AI 生成圖片或影片")
        self.gen_button.clicked.connect(self.open_generator)
        row.addWidget(self.gen_button, 1)
        layout.addLayout(row)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜尋檔名或群組")
        self.search.setClearButtonEnabled(True)
        self.search.setAcceptDrops(False)  # it would take a dropped file as text
        layout.addWidget(self.search)
        self.categories = QComboBox()
        self.categories.addItems(["全部素材", "圖片", "影片", "音樂", "收藏", "遺失"])
        layout.addWidget(self.categories)
        self.listing = AssetList(self)
        layout.addWidget(self.listing, 1)
        self.saved = QPushButton("循環群組")
        self.saved.clicked.connect(self.pattern_menu)
        layout.addWidget(self.saved)
        self.saved.hide()
        self.help = QLabel("拖入檔案或整個資料夾，或從上方匯入")
        self.help.setWordWrap(True)
        self.help.setObjectName("MutedHint")
        layout.addWidget(self.help)
        self.search.textChanged.connect(self.filter_items)
        self.categories.currentTextChanged.connect(self.filter_items)
        self.listing.itemDoubleClicked.connect(self.preview)
        self.listing.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.listing.customContextMenuRequested.connect(self.menu)

    def refresh_patterns(self):
        self.saved.setVisible(bool(self.patterns))
        theme.fold(self.saved, False, f"循環群組  ·  {len(self.patterns)}")

    def pattern_menu(self):
        menu = QMenu(self)
        for name, parts in self.patterns.items():
            sub = menu.addMenu(name)
            sub.addAction(
                "放置或循環填滿",
                lambda _=False, p=parts: self.studio.video_lane.open_repeat(p),
            )
            sub.addAction("從群組庫移除", lambda _=False, n=name: self.remove_pattern(n))
        menu.exec(self.saved.mapToGlobal(self.saved.rect().bottomLeft()))
        self.refresh_patterns()

    def remove_pattern(self, name):
        self.studio._push_undo_snapshot("移除循環群組")
        self.patterns.pop(name, None)
        self.refresh_patterns()

    def receive(self, path, image):
        if path in self.by_path and not image.isNull():
            self.by_path[path].setIcon(QIcon(QPixmap.fromImage(image)))

    def open_generator(self):
        from studio.gen_dialog import Generator

        dialog = Generator(self)
        dialog.exec()
        dialog.deleteLater()

    def choose(self):
        pattern = " ".join("*" + ext for ext in SUPPORTED)
        files, _ = QFileDialog.getOpenFileNames(
            self, "匯入素材", "", f"影音素材 ({pattern})"
        )
        self.bring_in(files)

    def folder(self):
        folder = QFileDialog.getExistingDirectory(self, "匯入資料夾與子資料夾")
        if folder:
            self.bring_in([folder])

    @staticmethod
    def _dropped(event):
        return [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]

    def dragEnterEvent(self, event):
        if self._dropped(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self._show_drop(True)

    def dragMoveEvent(self, event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self._show_drop(False)

    def dropEvent(self, event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self._show_drop(False)
        self.bring_in(self._dropped(event))

    def _show_drop(self, on):
        self.listing.setProperty("dropHover", on)
        self.listing.style().unpolish(self.listing)
        self.listing.style().polish(self.listing)
        if on:
            self.help.setText("放開就會匯入，資料夾會連同子資料夾")
        else:
            self.filter_items()

    def bring_in(self, paths):
        """Import what the user picked or dropped, and say what came of it."""
        if not paths:
            return
        before = len(self.paths)
        usable = self.import_paths(paths)
        added = len(self.paths) - before
        if added:
            self.listing.scrollToItem(self.by_path[self.paths[before]])
            self.studio._set_status(f"已匯入 {added} 個素材", theme.OK)
        elif usable:
            self.studio._set_status("這些素材已經在素材庫裡", theme.INFO)
        else:
            self.studio._set_status("裡面沒有可以匯入的圖片、影片或音樂", theme.WARN)

    def import_paths(self, paths):
        sources = []
        for p in paths:
            if os.path.isdir(p):
                sources.extend(
                    str(f) for f in sorted(Path(p).rglob("*")) if f.is_file()
                )
            elif os.path.isfile(p):
                sources.append(p)
        self.categories.setCurrentIndex(0)
        self.search.clear()
        usable = [p for p in sources if p.lower().endswith(SUPPORTED)]
        self.add(usable)
        return len(usable)

    def add(self, paths):
        seen = set(map(os.path.normcase, self.paths))
        for p in paths:
            if not p or not isinstance(p, str):
                continue
            p = os.path.abspath(p)
            key = os.path.normcase(p)
            if key in seen:
                continue
            seen.add(key)
            self.paths.append(p)
            item = QListWidgetItem()
            item.setToolTip(p)
            item.setData(Qt.ItemDataRole.UserRole, p)
            self.by_path[p] = item
            self.listing.addItem(item)
        self.refresh(check_files=False)

    def refresh(self, *, check_files=True):
        extra = [it["path"] for it in (*self.studio.overlay_items, *self.studio.sfx_items)]
        counts = Counter(map(os.path.normcase, [*self.studio.storyboard_paths, *extra]))
        audio = os.path.normcase(self.studio.ent_audio.text())
        metrics = self.fontMetrics()
        folders = set()
        for p in self.paths:
            meta = self.meta.get(p, {})
            folder = meta.get("folder")
            if folder:
                folders.add("群組 · " + folder)
            if check_files or p not in self.exists:
                present = os.path.isfile(p)
                if self.exists.get(p) != present:
                    self.requested.discard(p)
                    self.by_path[p].setIcon(QIcon())
                self.exists[p] = present
            norm = os.path.normcase(p)
            media_type = kind(p)
            count = counts[norm] + int(media_type == "音樂" and audio == norm)
            state = (self.exists[p], bool(meta.get("star")), count)
            if self.labels.get(p) == state:
                continue
            self.labels[p] = state
            label = "收藏 · " if state[1] else ""
            label += media_type if state[0] else "遺失"
            if count:
                label += f" ×{count}"
            name = metrics.elidedText(
                os.path.basename(p), Qt.TextElideMode.ElideMiddle, 90
            )
            self.by_path[p].setText(name + "\n" + label)
        groups = sorted(folders)
        if groups != [
            self.categories.itemText(i) for i in range(6, self.categories.count())
        ]:
            previous = self.categories.currentText()
            self.categories.blockSignals(True)
            while self.categories.count() > 6:
                self.categories.removeItem(6)
            self.categories.addItems(groups)
            self.categories.setCurrentIndex(max(0, self.categories.findText(previous)))
            self.categories.blockSignals(False)
        self.filter_items()

    def reset(self, paths, meta=()):
        self.pool.clear()
        self.requested.clear()
        self.by_path.clear()
        self.labels.clear()
        self.exists.clear()
        self.listing.clear()
        self.paths = []
        self.meta = {
            os.path.abspath(p): dict(m)
            for p, m in zip(paths, meta)
            if p and isinstance(m, dict)
        }
        self.search.clear()
        self.categories.setCurrentIndex(0)
        while self.categories.count() > 6:
            self.categories.removeItem(6)
        self.add(paths)

    def filter_items(self):
        cat = self.categories.currentText()
        query = self.search.text().strip().casefold()
        shown = 0
        for path, item in self.by_path.items():
            meta = self.meta.get(path, {})
            folder = meta.get("folder") or ""
            match = (
                cat == "全部素材"
                or cat == kind(path)
                or (cat == "收藏" and meta.get("star"))
                or cat == "群組 · " + folder
                or (cat == "遺失" and not self.exists.get(path))
            )
            visible = bool(
                match
                and (
                    not query
                    or query in os.path.basename(path).casefold()
                    or query in folder.casefold()
                )
            )
            if item.isHidden() == visible:
                item.setHidden(not visible)
            shown += visible
        total = len(self.paths)
        self.help.setText(
            "沒有符合的素材，請清除搜尋或切換分類"
            if not shown and total
            else (
                f"{shown} / {total} 個  ·  拖到時間軸  ·  右鍵管理"
                if total
                else "拖入檔案或整個資料夾，或從上方匯入"
            )
        )

    def menu(self, pos):
        item = self.listing.itemAt(pos)
        if not item:
            return
        path = item.toolTip()
        menu = QMenu(self)
        meta = self.meta.setdefault(path, {})
        use = menu.addAction("設為主音樂" if kind(path) == "音樂" else "放入播放位置")
        lane = self.studio.sound_lane if kind(path) == "音樂" else self.studio.overlay_lane
        layer = menu.addAction(f"放入{lane.LABEL}軌（播放位置）")
        view = menu.addAction("預覽")
        fav = menu.addAction("取消收藏" if meta.get("star") else "加入收藏")
        group = menu.addAction("指定素材群組…")
        link = menu.addAction("重新連結…")
        remove = menu.addAction("從素材庫移除")
        choice = menu.exec(self.listing.viewport().mapToGlobal(pos))
        if choice == use:
            if not os.path.isfile(path):
                self.relink(path)
            elif kind(path) == "音樂":
                self.studio._on_audio_selected(path)
            else:
                self.studio.place_media(path, self.studio.preview_time)
        elif choice == layer:
            lane.add(path, self.studio.preview_time)
        elif choice == view:
            self.preview(item)
        elif choice == fav:
            meta["star"] = not meta.get("star")
        elif choice == group:
            name, ok = QInputDialog.getText(
                self, "素材群組", "群組名稱（留空移出）", text=meta.get("folder", "")
            )
            if ok:
                meta["folder"] = name.strip()
        elif choice == link:
            self.relink(path)
        elif choice == remove:
            target_key = _norm_path(path)
            in_use_keys = {
                _norm_path(s.get("path"))
                for parts in self.patterns.values()
                for s in parts
            }
            in_use_keys.update(_norm_path(s.get("path")) for s in self.references())
            in_use_keys.update(_norm_path(p) for p in self.studio.storyboard_paths)
            in_use_keys.update(_norm_path(f.text()) for f in self.path_fields())
            if target_key and target_key in in_use_keys:
                self.help.setText("使用中的素材請先從專案解除。")
                return
            self.listing.takeItem(self.paths.index(path))
            self.paths.remove(path)
            self.by_path.pop(path, None)
            self.labels.pop(path, None)
            self.exists.pop(path, None)
            self.requested.discard(path)
            self.meta.pop(path, None)
        self.refresh()

    def relink(self, old, new=None):
        new = new or QFileDialog.getOpenFileName(self, "重新連結同類型素材")[0]
        if not new:
            return
        new = os.path.abspath(new)
        if (
            not os.path.isfile(new)
            or not new.lower().endswith(SUPPORTED)
            or kind(old) != kind(new)
        ):
            self.help.setText("請選擇有效且同類型的素材。")
            return
        self.replace_paths({old: new})

    def path_fields(self):
        names = ("ent_audio", "ent_visual", "ent_cd_cover", "ent_short_visual", "ent_watermark",
                 "ent_intro_video", "ent_outro_video", "ent_ending_sfx", "ent_font", "ent_short_brand_logo")
        return [getattr(self.studio, n) for n in names if hasattr(self.studio, n)]

    def prelude_folder(self):
        """The folder chosen for the opening, while the opening is on."""
        w = self.studio
        return w.ent_prelude.text().strip() if hasattr(w, "ent_prelude") and w.sw_prelude.isChecked() else ""

    def references(self):
        yield from self.studio.storyboard_items
        yield from self.studio.overlay_items
        yield from self.studio.sfx_items
        for parts in self.patterns.values():
            yield from parts

    def missing_paths(self):
        by_key = {}

        def _collect(p):
            text = str(p or "").strip()
            if not text or os.path.isfile(text):
                return
            key = _norm_path(text)
            if key not in by_key:
                by_key[key] = text

        for p in self.paths:
            _collect(p)
        for field in self.path_fields():
            _collect(field.text())
        for item in self.references():
            _collect(item.get("path"))
            _collect(item.get("lut"))
        for item in self.studio._get_normalized_extra_shorts():
            _collect(item.get("visual_path"))
        mix = getattr(self.studio, "audio_mix_cfg", None) or {}
        if mix.get("ambient_preset") == "custom":
            _collect(mix.get("ambient_path"))
        folder = self.prelude_folder()
        if folder and not os.path.isdir(folder):
            by_key[_norm_path(folder)] = folder
        return sorted(by_key.values())

    def relink_folder(self):
        missing = self.missing_paths()
        if not missing:
            self.studio._set_status("所有素材均已連結", theme.OK)
            return
        root = QFileDialog.getExistingDirectory(self, "選取素材的新位置（包含子資料夾）")
        if not root:
            return
        matches = self.match_paths(missing, root)
        if not matches:
            QMessageBox.information(self, "重新連結", "沒有唯一符合的同名檔案。重名素材請個別指定。")
            return
        preview = "\n".join(f"{old} → {new}" for old, new in list(matches.items())[:6])
        if QMessageBox.question(self, "確認重新連結", f"找到 {len(matches)} / {len(missing)} 個唯一符合的檔案。\n{preview}\n套用並保留目前備份？") == QMessageBox.StandardButton.Yes:
            if self.studio._checkpoint(True):
                self.replace_paths(matches)

    @staticmethod
    def match_paths(missing, root):
        from collections import Counter
        counts = Counter(os.path.basename(p).casefold() for p in missing)
        found = {}
        folders = {os.path.basename(p).casefold() for p in missing if not p.lower().endswith(SUPPORTED)}
        for base, inside, names in os.walk(root):
            for name in inside:
                key = name.casefold()
                if key in folders and counts[key] == 1:
                    found[key] = None if key in found else os.path.join(base, name)
            for name in names:
                key = name.casefold()
                if counts[key] == 1 and name.lower().endswith(SUPPORTED + (".ttf", ".otf", ".ttc", ".cube")):
                    found[key] = None if key in found else os.path.join(base, name)
        return {p: found[key] for p in missing if found.get(key := os.path.basename(p).casefold())}

    def replace_paths(self, replacements):
        w = self.studio
        if w.is_rendering or w.is_aligning:
            w._set_status("請等待目前工作結束後再重新連結", theme.WARN)
            return
        w.stop_preview_playback()
        norm_map = {_norm_path(old): new for old, new in replacements.items() if _norm_path(old)}

        def _mapped(p):
            return norm_map.get(_norm_path(p))

        paths = [_mapped(p) or p for p in self.paths]
        self.reset(paths, [self.meta.get(p, {}) for p in self.paths])
        for field in self.path_fields():
            new = _mapped(field.text())
            if new:
                field.setText(new)
                if field is w.ent_audio:
                    w.load_audio_cache(new)
                elif field is w.ent_visual:
                    w._close_preview_video()
                    w.cached_bg_treated_key = None
                    w.load_visual_cache(new)
                elif field is w.ent_short_visual:
                    w.load_short_visual_cache(new)
        for shot in self.references():
            for key in ("path", "lut"):
                new = _mapped(shot.get(key))
                if new:
                    shot[key] = new
        for item in w._get_normalized_extra_shorts():
            new = _mapped(item.get("visual_path"))
            if new:
                item["visual_path"] = new
        mix = getattr(w, "audio_mix_cfg", None) or {}
        new = _mapped(mix.get("ambient_path"))
        if new:
            mix["ambient_path"] = new
            w._sync_audio_mix_ui()
            w._apply_audio_mix_to_preview()
        new = _mapped(self.prelude_folder())
        if new:
            w.ent_prelude.setText(new)
        w._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=False)
        w.cached_cd_key = w._watermark_preview_cache_key = None
        w.session_rendered = False
        w._reload_storyboard_cache()
        w._refresh_storyboard_schedule()
        w._show_items("overlay_items", "sfx_items")
        w.save_session_state()
        w._set_status(f"已重連 {len(replacements)} 個素材，仍有 {len(self.missing_paths())} 個待處理", theme.OK)

    def preview(self, item):
        path = item.toolTip()
        if not os.path.isfile(path):
            self.relink(path)
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(os.path.basename(path))
        layout = tool_layout(dlg, "素材", kind(path) + "預覽")
        if kind(path) == "圖片":
            dlg.resize(860, 610)
            label = QLabel()
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setPixmap(
                QPixmap.fromImage(upright(path)).scaled(
                    800,
                    500,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            layout.addWidget(label)
        else:
            from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
            from PyQt6.QtMultimediaWidgets import QVideoWidget

            player = QMediaPlayer(dlg)
            audio = QAudioOutput(dlg)
            player.setAudioOutput(audio)
            if kind(path) == "影片":
                dlg.resize(720, 560)
                video = QVideoWidget()
                video.setMinimumSize(640, 360)
                layout.addWidget(video)
                player.setVideoOutput(video)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setMinimumWidth(400)
            player.durationChanged.connect(slider.setMaximum)
            player.positionChanged.connect(slider.setValue)
            slider.sliderMoved.connect(player.setPosition)
            layout.addWidget(slider)
            play = QPushButton("播放 / 暫停")
            play.clicked.connect(
                lambda: player.pause() if player.isPlaying() else player.play()
            )
            layout.addWidget(play)
            player.setSource(QUrl.fromLocalFile(path))
            player.play()
            dlg.finished.connect(player.stop)
        dlg.exec()
        dlg.deleteLater()
