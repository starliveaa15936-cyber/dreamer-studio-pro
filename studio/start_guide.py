"""What an empty project shows instead of the editor: add music, add pictures, add lyrics."""

import os

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)

import ui_theme as theme
from studio.media_bin import AUDIO, IMAGES, VIDEOS

LYRICS = (".srt", ".lrc", ".txt")


def _files(name, *kinds):
    return f"{name} ({' '.join('*' + e for kind in kinds for e in kind)})"


class _Mark(QWidget):
    """The number of a step, or a tick when it is done."""

    def __init__(self, number):
        super().__init__()
        self.number, self.done = str(number), False
        self.setFixedSize(32, 32)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.color(theme.OK_BG if self.done else theme.BUTTON))
        p.drawEllipse(self.rect())
        if self.done:
            theme.draw_icon(p, "check", QRectF(8, 8, 16, 16), theme.OK)
        else:
            p.setPen(theme.color(theme.TEXT))
            p.setFont(theme.font(theme.BASE, bold=True, numbers=True))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.number)


class StepCard(QFrame):
    def __init__(self, number, title, hint, button, action, *others):
        super().__init__()
        self.setObjectName("StudioCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(232)
        self.setMaximumWidth(320)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)
        self.mark = _Mark(number)
        lay.addWidget(self.mark)
        head = QLabel(title)
        head.setProperty("heading", True)
        lay.addWidget(head)
        self.hint = hint
        self.detail = QLabel(hint)
        self.detail.setObjectName("MutedHint")
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.detail, 1)
        self.button = QPushButton(button)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(lambda: action())
        self.first_text = button
        if others:
            row = QHBoxLayout()
            row.setSpacing(8)
            for text, other in others:
                b = QPushButton(text)
                b.setProperty("variant", "ghost")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, f=other: f())
                row.addWidget(b, 1)
            lay.addLayout(row)
        lay.addWidget(self.button)

    def show_state(self, done, is_next):
        """``done`` is what was added, or empty."""
        self.mark.done = bool(done)
        self.mark.update()
        room = self.detail.fontMetrics().elidedText(done, Qt.TextElideMode.ElideMiddle, 200)
        self.detail.setText(room or self.hint)
        self.detail.setToolTip(done)
        self.button.setText("更換" if done else self.first_text)
        variant = "primary" if is_next else None
        if self.button.property("variant") != variant:
            self.button.setProperty("variant", variant)
            self.button.style().unpolish(self.button)
            self.button.style().polish(self.button)


class StartGuide(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(8)
        lay.addStretch(2)
        title = QLabel("三個步驟，做出歌詞影片")
        title.setProperty("heading", True)
        lay.addWidget(title, 0, Qt.AlignmentFlag.AlignHCenter)
        hint = QLabel("也可以直接把檔案拖進來")
        hint.setObjectName("MutedHint")
        lay.addWidget(hint, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(16)
        self.music = StepCard(1, "放音樂", "影片的長度會跟著這首歌", "選擇音樂", self.choose_music)
        self.picture = StepCard(2, "放畫面", "圖片或影片，選多個會自動排成分鏡", "選擇圖片或影片", self.choose_pictures)
        self.lyrics = StepCard(3, "加歌詞", "一行一句，之後可以自動對時", "貼上歌詞", self.paste_lyrics,
                               ("匯入檔案", studio.import_lyrics_file), ("抓歌詞", studio.open_lrclib_search_dialog))
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addStretch()
        for card in (self.music, self.picture, self.lyrics):
            row.addWidget(card, 4)
        row.addStretch()
        lay.addLayout(row)
        lay.addSpacing(16)
        self.skip = QPushButton()
        self.skip.setProperty("variant", "ghost")
        self.skip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip.clicked.connect(lambda: studio.show_guide(False))
        lay.addWidget(self.skip, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(3)

    def minimumSizeHint(self):
        return QSize(700, 420)

    def refresh(self):
        """Tick off what is there. With all three the editor opens."""
        s = self.studio
        music = os.path.basename(s.ent_audio.text().strip())
        shots = [it for it in s.storyboard_items if not it.get("fill")]
        picture = os.path.basename(s.ent_visual.text().strip())
        if len(shots) > 1:
            picture = f"{len(shots)} 個素材"
        lines = [t for t in s.txt_lyrics.toPlainText().splitlines() if t.strip()]
        done = {self.music: music, self.picture: picture, self.lyrics: f"{len(lines)} 行歌詞" if lines else ""}
        following = next((card for card, state in done.items() if not state), None)
        for card, state in done.items():
            card.show_state(state, card is following)
        self.skip.setText("不加歌詞，開始編輯" if following is self.lyrics else "直接進入編輯畫面")
        if following is None:
            s.finish_guide()

    # ---- adding things ----
    def choose_music(self):
        self.studio._browse_file(_files("音樂", AUDIO), self.studio._on_audio_selected)

    def choose_pictures(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "選擇圖片或影片", "", _files("圖片與影片", IMAGES, VIDEOS))
        self.place_pictures(paths)

    def place_pictures(self, paths):
        """One file is the background of the whole video; several become shots that follow the music."""
        s = self.studio
        if len(paths) == 1:
            s.apply_shots([], "更換畫面")
            s._on_visual_selected(paths[0])
        elif paths:
            s.media_bin.add(paths)
            s.apply_shots([dict(path=p, start_sec=None) for p in paths], "放入畫面")
        self.refresh()

    def paste_lyrics(self):
        s = self.studio
        text, ok = QInputDialog.getMultiLineText(self, "加歌詞", "貼上歌詞，一行一句：", s.txt_lyrics.toPlainText())
        if ok and text.strip():
            s._push_undo_snapshot("貼上歌詞")
            s.txt_lyrics.setPlainText(text.strip())

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.take([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])

    def take(self, paths):
        """Dropped files find their own step."""
        found = []
        for p in paths:
            found += sorted(os.path.join(p, n) for n in os.listdir(p)) if os.path.isdir(p) else [p]
        of = lambda kinds: [p for p in found if os.path.isfile(p) and p.lower().endswith(kinds)]
        music, pictures, lyrics = of(AUDIO), of(IMAGES + VIDEOS), of(LYRICS)
        if music:
            self.studio._on_audio_selected(music[0])
        if pictures:
            self.place_pictures(pictures)
        if lyrics:
            self.studio.import_lyrics_file(lyrics[0])
