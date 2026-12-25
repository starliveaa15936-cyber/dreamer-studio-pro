"""Go through the songs the batch held back, one doubtful line after the other."""

import re

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem,
)

import ui_theme as theme
from core.clip_track import clock_text
from core.review_projects import waiting_songs
from ui_tools import tool_layout

RED, ADDED = "沒對上或起唱不明", "AI 補詞"


def plain_reason(text):
    """The part of a reason meant for people, without the code in front."""
    return re.sub(r"^\[\w+\]\s*", "", text)


class ReviewCenter(QDialog):
    def __init__(self, studio):
        super().__init__(studio)
        self.w = studio
        self.setWindowTitle("待審中心")
        self.resize(720, 620)
        self.songs, self.song = [], None
        outer = tool_layout(self, "專案", "待審中心")
        self.info = QLabel()
        self.info.setWordWrap(True)
        outer.addWidget(self.info)
        self.table = self._tree(["歌曲", "要確認", "原因"], 2)
        self.table.itemDoubleClicked.connect(lambda item, _: self.open(self.songs[self.table.indexOfTopLevelItem(item)]))
        outer.addWidget(self.table, 2)
        self.lines = self._tree(["行", "時間", "歌詞", "問題"], 2)
        self.lines.itemClicked.connect(lambda item, _: self.listen(int(item.text(0))))
        outer.addWidget(self.lines, 3)
        row = QHBoxLayout()
        self.buttons = {}
        for name, text, keys, action in (
                ("open", "開啟這首", "", self.open_selected),
                ("again", "再聽一次", "R", self.listen_again),
                ("fine", "這句沒問題", "Return", self.accept_line),
                ("remove", "刪掉這句", "Delete", self.remove_line),
                ("next", "下一句", "N", self.next_line),
                ("save", "存好，開下一首", "Ctrl+Return", self.save_and_next)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(action)
            if keys:
                button.setToolTip(f"快捷鍵 {QKeySequence(keys).toString(QKeySequence.SequenceFormat.NativeText)}")
                QShortcut(QKeySequence(keys), self, activated=button.click)
            self.buttons[name] = button
            row.addWidget(button)
        self.buttons["save"].setProperty("variant", "primary")
        outer.addLayout(row)
        # The lyrics can also be edited in the studio itself while this window is open.
        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.refresh_lines)

    @staticmethod
    def _tree(titles, stretch):
        tree = QTreeWidget()
        tree.setRootIsDecorated(False)
        tree.setHeaderLabels(titles)
        for n in range(len(titles)):
            tree.header().setSectionResizeMode(
                n, QHeaderView.ResizeMode.Stretch if n == stretch else QHeaderView.ResizeMode.ResizeToContents)
        tree.header().setStretchLastSection(False)
        return tree

    # ---- songs ----
    def reload(self):
        self.songs = waiting_songs(self.w.project_library)
        self.table.clear()
        for song in self.songs:
            count = "、".join(f"{n} 句 {what}" for n, what in ((song["red"], "紅字"), (song["added"], "AI 補詞")) if n)
            reasons = "；".join(map(plain_reason, song["reasons"])) or "修到一半"
            item = QTreeWidgetItem([song["title"], count or "－", reasons])
            item.setToolTip(2, reasons)
            self.table.addTopLevelItem(item)
            if self.song and song["source"] == self.song["source"]:
                self.table.setCurrentItem(item)
        if self.songs and self.table.currentItem() is None:
            self.table.setCurrentItem(self.table.topLevelItem(0))
        self.refresh_lines()

    def open_selected(self):
        row = self.table.indexOfTopLevelItem(self.table.currentItem()) if self.table.currentItem() else -1
        if row >= 0:
            self.open(self.songs[row])

    def open(self, song):
        doc = self.w.project_library.load_project(song["id"])
        if not doc:
            QMessageBox.warning(self, "無法開啟", f"找不到「{song['title']}」的專案，可能已經刪除。")
            return self.reload()
        self.w.stop_preview_playback()
        self.w.load_project_doc(doc)
        self.song = song
        self.reload()
        marks = self.marks()
        if marks:
            self.listen(marks[0])

    def is_open(self):
        """The studio still holds the song that was opened here."""
        return bool(self.song and self.w.review and self.w.review.get("source") == self.song["source"])

    # ---- lines ----
    def marks(self):
        return sorted(self.w.unmatched_lines | self.w.supplemented_lines) if self.is_open() else []

    def cursor(self):
        return self.w.txt_lyrics.textCursor().blockNumber() + 1

    def span(self, line):
        """(start, end) of what to play for a line, or None if it has no time."""
        from lyrics_aligner import extract_line_timestamp

        rows = self.w.txt_lyrics.toPlainText().splitlines()
        times = [extract_line_timestamp(text) for text in rows[line - 1:]]
        if not times or times[0] is None:
            return None
        later = next((t for t in times[1:] if t is not None and t > times[0]), times[0] + 5)
        return max(0.0, times[0] - 1.5), min(max(later, times[0] + 2), times[0] + 8)

    def listen(self, line):
        self.w.txt_lyrics.scroll_to_line(line)
        span = self.span(line)
        if span:
            self.w._preview_missing_lyric_snippet(*span)
        self.refresh_lines()

    def listen_again(self):
        if self.is_open():
            self.listen(self.cursor())

    def next_line(self):
        marks, here = self.marks(), self.cursor()
        if marks:
            self.listen(next((n for n in marks if n > here), marks[0]))

    def accept_line(self):
        if self.cursor() not in self.marks():
            return self.next_line()
        line = self.cursor()
        self.w._push_undo_snapshot(f"確認第 {line} 行")
        self.w._apply_unmatched_marks(self.w.unmatched_lines - {line})
        self.w._apply_supplemented_marks(self.w.supplemented_lines - {line})
        self.w.save_session_state()
        self.after_change()

    def remove_line(self):
        if self.cursor() not in self.marks():
            return self.next_line()
        self.w.delete_cursor_lyric_line()
        self.w.txt_lyrics.scroll_to_line(max(1, self.cursor() - 1))
        self.w.save_session_state()
        self.after_change()

    def after_change(self):
        if self.marks():
            return self.next_line()
        self.w.stop_preview_playback()
        self.refresh_lines()

    def refresh_lines(self):
        marks, here, opened = self.marks(), self.cursor(), self.is_open()
        rows = self.w.txt_lyrics.toPlainText().splitlines() if opened else []
        shown = []
        for n in marks:
            if n <= len(rows):
                time, _, words = rows[n - 1].partition(", ")
                span = self.span(n)
                shown.append((str(n), clock_text(span[0] + 1.5) if span and span[0] else time, words or time,
                              ADDED if n in self.w.supplemented_lines else RED))
        if shown != getattr(self, "_shown", None):
            self._shown = shown
            self.lines.clear()
            for texts in shown:
                self.lines.addTopLevelItem(QTreeWidgetItem(list(texts)))
        for i, (n, *_) in enumerate(shown):
            self.lines.topLevelItem(i).setSelected(int(n) == here)
        for name in ("again", "fine", "remove", "next"):
            self.buttons[name].setEnabled(bool(marks))
        self.buttons["save"].setEnabled(opened)
        self.buttons["open"].setEnabled(bool(self.songs))
        if opened and marks:
            text = f"「{self.song['title']}」還有 {len(marks)} 句要確認。時間不對就在歌詞欄直接改，改好按「這句沒問題」。"
        elif opened:
            reasons = "；".join(map(plain_reason, self.song["reasons"]))
            text = f"「{self.song['title']}」的歌詞都確認完了，按「存好，開下一首」。" + (f"\n當初攔下的原因：{reasons}" if reasons else "")
        elif self.songs:
            text = f"有 {len(self.songs)} 首歌等你確認。選一首按「開啟這首」，會直接播放有問題的地方。"
        else:
            text = "沒有等待確認的歌。"
        self.info.setText(text)
        self.info.setStyleSheet(theme.text(theme.OK if opened and not marks else theme.HINT))

    # ---- saving ----
    def save_and_next(self):
        if not self.is_open():
            return
        self.w.stop_preview_playback()
        left, title, source = len(self.marks()), self.song["title"], self.song["source"]
        saved = self.w.save_as_project(self.w.ent_song_title.text().strip() or title, self.song["own_id"])
        self.w._set_status(f"已存好「{title}」。{saved['note']}", theme.WARN if left else theme.OK)
        order = [s["source"] for s in self.songs]
        self.song = None
        self.reload()
        # Songs left half done stay in the list; go on with the one below, not with the same one again.
        after = order[order.index(source) + 1:] if source in order else []
        by_source = {s["source"]: s for s in self.songs}
        following = next((by_source[s] for s in after if s in by_source), None) or next(
            (s for s in self.songs if s["source"] != source), None)
        if following:
            self.open(following)
        else:
            self.info.setText(f"已存好「{title}」。{saved['note']}" + ("" if self.songs else "全部處理完了。"))

    def showEvent(self, event):
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)
