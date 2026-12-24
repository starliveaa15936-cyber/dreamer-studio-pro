"""The upload page of the YouTube window, for one video at a time.

Checking only reads. A video leaves this computer after the user pressed the upload
button on that video's own confirmation page (ConfirmUpload).
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import glob
import os
import re
import sqlite3
import threading
import time

from PyQt6.QtCore import QDateTime, Qt, QTime, QUrl, pyqtSignal
from PyQt6.QtGui import QCursor, QDesktopServices, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

import ui_theme as theme
from core import youtube_upload as y
from core.compilation import probe_compilation_clip
from core.logging_utils import get_logger
from core.lyrics_ops import clean_filename
from core.youtube_kit import drop_lyrics
from ui_tools import tool_layout
from ui_widgets import DropLineEdit, PlainComboBox, ToggleSwitch, make_card

logger = get_logger("youtube_upload_page")

CLIENT_PAGE = "https://console.cloud.google.com/auth/overview/personal"
API_PAGE = "https://console.cloud.google.com/apis/library?filter=category:youtube"
TERMS = "https://www.youtube.com/t/terms"
PRIVACY = "http://www.google.com/policies/privacy"
ACCESS = "https://security.google.com/settings/security/permissions"
STUDIO = "https://studio.youtube.com"
AI_HELP = "https://support.google.com/youtube/answer/14328491"
KIDS_HELP = "https://support.google.com/youtube/answer/9528076"

CATEGORIES = (("音樂", "10"), ("娛樂", "24"), ("人物與網誌", "22"), ("電影與動畫", "1"))
LANGUAGES = (("繁體中文", "zh-Hant"), ("簡體中文", "zh-Hans"), ("英文", "en"), ("日文", "ja"), ("韓文", "ko"))
STEPS = {"captions": "字幕", "playlist": "播放清單", "thumbnail": "縮圖"}
LONG = 15 * 60  # YouTube takes longer videos only from a channel with a verified phone number.
SHORT = 180


# ---- small pieces ------------------------------------------------------------
def link(url, text):
    return f'<a style="color:{theme.ACCENT}" href="{url}">{text}</a>'


def hint(text="", links=False):
    label = QLabel(text)
    label.setObjectName("MutedHint")
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.RichText if links else Qt.TextFormat.PlainText)
    label.setOpenExternalLinks(links)
    return label


def caption(text):
    label = QLabel(text)
    label.setObjectName("FieldLabel")
    return label


def push(text, action, variant=""):
    button = QPushButton(text)
    button.setAutoDefault(False)  # Enter never sends anything. A click or the space bar does.
    button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
    if variant:
        button.setProperty("variant", variant)
    button.clicked.connect(lambda: action())
    return button


def choices(options):
    box = PlainComboBox()
    for text, value in options:
        box.addItem(text, value)
    return box


def clock(moment):
    local = moment.astimezone()
    return f"{local:%Y/%m/%d}（{'一二三四五六日'[local.weekday()]}）{local:%H:%M}"


def file_note(path):
    info = os.stat(path)
    size = f"{info.st_size / 1e6:,.1f} MB" if info.st_size > 1e6 else f"{info.st_size // 1000 + 1} KB"
    return f"{size}，{datetime.fromtimestamp(info.st_mtime):%m/%d %H:%M} 存檔"


def footer():
    """A strip below the scrolling part of a window, so that it is always in view."""
    strip = QFrame()
    strip.setObjectName("ToolFooter")
    lay = QVBoxLayout(strip)
    lay.setContentsMargins(16, 10, 16, 14)
    lay.setSpacing(8)
    return strip, lay


class OneLine(QLabel):
    """Plain text on one line. What does not fit ends in an ellipsis."""

    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.full = ""

    def show_text(self, text):
        self.full = " ".join(text.split())
        self.setText(self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_text(self.full)


# ---- the confirmation page ---------------------------------------------------
def notes(plan, info, standing, used):
    """What to know before confirming, as (text, needs care)."""
    when = f"{datetime.fromtimestamp(standing.when):%m/%d %H:%M}" if standing.when else ""
    code = f"（代碼 {standing.video}）" if standing.video else ""
    found = []
    if standing.state == "resume":
        found.append(("上次沒有傳完，這次會從中斷的地方接著傳。如果你改過標題、說明、標示或公開時間，"
                      "就會用新的內容從頭上傳。", False))
    elif standing.state == "extras":
        found.append((f"影片已經在 {when} 上傳{code}，這次只補送缺的部分。"
                      "標題、說明、標示和公開時間要到 YouTube Studio 修改。", False))
    elif standing.state == "done":
        found.append((f"這個檔案在 {when} 已經上傳過{code}。再傳一次，頻道上可能會多一支相同的影片。", True))
    elif standing.state == "unclear":
        found.append((y.UNCLEAR, True))
    whole = standing.state != "extras"
    uploads, units = used
    steps = plan.wants() if whole else standing.left
    if whole and uploads >= y.UPLOADS_A_DAY or units + sum(y.UNITS[step] for step in steps) > y.UNITS_A_DAY:
        found.append(("依本程式的估算，今天的 API 額度可能不夠。沒送成的部分，額度重置後可以補送。", True))
    if whole and info["duration"] > LONG:
        found.append(("影片超過 15 分鐘。頻道要先在 YouTube 驗證電話號碼，才能上傳這麼長的影片。", True))
    if whole and not plan.synthetic:
        found.append(("你選擇不標示 AI 內容。歌曲若由 AI 生成，YouTube 要求揭露。", True))
    return found


class ConfirmUpload(QDialog):
    """Everything that will be sent for one video. Only its upload button makes an Approval."""

    AGAIN = {"done": "我知道可能會多一支相同的影片，仍要再傳一次",
             "unclear": "我已到 YouTube Studio 確認沒有這支影片，要重新上傳"}

    def __init__(self, parent, channel, plan, file, seen, info, standing, used):
        super().__init__(parent)
        self.approval = None
        self._facts = file, seen, channel[0]
        rest = standing.state == "extras"
        self.setWindowTitle("確認補送" if rest else "確認上傳")
        self.resize(680, 680)
        lay = tool_layout(self, "YouTube", "只補送缺的部分" if rest else "確認這支影片")
        for text, care in notes(plan, info, standing, used):
            note = QLabel(text)
            note.setObjectName("Notice")
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.setWordWrap(True)
            if care:
                note.setStyleSheet(theme.tag(theme.WARN))
            lay.addWidget(note)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(10)
        self.grid.setColumnStretch(1, 1)
        lay.addLayout(self.grid)
        lay.addStretch()
        self._row("頻道", channel[1] or channel[0], bold=True)
        steps = standing.left if rest else plan.wants()
        if rest:
            self._row("影片", f"{os.path.basename(plan.video)}\n代碼 {standing.video}")
        else:
            seconds = int(info["duration"])
            self._row("影片檔", f"{os.path.basename(plan.video)}\n{seconds // 60}:{seconds % 60:02d}，{info['width']}×{info['height']}，"
                                f"{file_note(plan.video)}" + ("\n直式且不超過 3 分鐘，YouTube 會當成 Shorts。" if plan.short else ""))
            self._row("標題", plan.title, bold=True)
            self._row("瀏覽權限", "私人，只有你看得到", bold=True)
            self._row("公開時間", f"{clock(plan.publish_at)}（UTC{plan.publish_at.astimezone():%:z}）\n到時由 YouTube 自動公開。"
                      if plan.publish_at else "沒有排定。會一直是私人，直到你自己到 YouTube Studio 修改。", bold=bool(plan.publish_at))
            self._row("AI 標示", "會標示：含有 AI 生成的音樂或逼真畫面" if plan.synthetic else "不標示 AI 內容")
            self._row("兒童製作", "是，兒童專屬" if plan.made_for_kids else "否，不是兒童專屬")
        if "thumbnail" in steps:
            picture = QLabel()
            picture.setPixmap(QPixmap(plan.thumbnail).scaled(
                160, 120, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            self._row("縮圖", f"{os.path.basename(plan.thumbnail)}\n{file_note(plan.thumbnail)}", picture)
        if "captions" in steps:
            name = next(name for name, value in LANGUAGES if value == plan.language)
            self._row("字幕", f"{os.path.basename(plan.captions)}（{name}）\n{file_note(plan.captions)}")
        if "playlist" in steps:
            self._row("播放清單", plan.playlist_title)
        if not rest:
            self._row("分類", next(name for name, value in CATEGORIES if value == plan.category))
            self._row("標籤", "、".join(plan.tags) or "沒有")
            about = QPlainTextEdit(plan.description)
            about.setReadOnly(True)
            about.setFixedHeight(180)
            about.setAccessibleName("說明")
            self._row("說明", about)
        cost = sum(y.UNITS[step] for step in steps)
        self._row("API 用量", "、".join((["影片 1 支"] if not rest else []) + ([f"其他 {cost} 單位"] if cost else [])))

        strip, foot = footer()
        self.again = QCheckBox(self.AGAIN.get(standing.state, ""))
        self.again.setVisible(standing.state in self.AGAIN)
        foot.addWidget(self.again)
        word = "補送" if rest else "上傳到 YouTube"
        foot.addWidget(hint(f"按下「{word}」，即表示你確認要上傳的內容符合 YouTube 服務條款（包括 YouTube 社群規範），"
                            f"詳見 {link(TERMS, TERMS)}。請不要侵犯他人的著作權或隱私權。", links=True))
        row = QHBoxLayout()
        self.back = push("返回修改", self.reject)
        self.back.setDefault(True)
        self.go = push(word, self._confirm, "primary")
        self.go.setEnabled(standing.state not in self.AGAIN)
        self.again.toggled.connect(self.go.setEnabled)
        row.addWidget(self.back)
        row.addStretch()
        row.addWidget(self.go)
        foot.addLayout(row)
        self.layout().addWidget(strip)
        self.back.setFocus()

    def _row(self, name, *values, bold=False):
        n = self.grid.rowCount()
        self.grid.addWidget(caption(name), n, 0, Qt.AlignmentFlag.AlignTop)
        box = QVBoxLayout()
        box.setSpacing(4)
        for value in values:
            if isinstance(value, str):
                text, value = value, QLabel()
                value.setTextFormat(Qt.TextFormat.PlainText)
                value.setText(text)
                value.setWordWrap(True)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                value.setStyleSheet(theme.text(theme.TEXT, theme.BASE, bold=bold))
            box.addWidget(value)
        self.grid.addLayout(box, n, 1)

    def _confirm(self):
        file, seen, channel = self._facts
        self.approval = y.Approval(file, seen, channel, again=self.again.isChecked())
        self.accept()


# ---- the page ----------------------------------------------------------------
class UploadPage(QWidget):
    _said = pyqtSignal(str, object)
    _ended = pyqtSignal(object, object, object)

    def __init__(self, kit):
        """`kit` is the YouTube window. Its text and pictures are what gets uploaded."""
        super().__init__()
        self.kit, self.job, self.closed, self.sent = kit, "", False, ""
        self.up = y.Uploader(report=self._said.emit)
        self.base = os.path.join(kit._output_dir, clean_filename(kit._song_title))
        self.found, self.suggested, self.began = [], {"captions": "", "thumbnail": ""}, None
        self._said.connect(self._progress)
        self._ended.connect(self._end)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.form = [self._account_card(), self._video_card(), self._publish_card()]
        for card in self.form:
            lay.addWidget(card)
        lay.addStretch()
        self.bar = self._bar()
        for box in (kit.txt_title, kit.txt_desc, kit.txt_tags, kit.txt_shorts):
            box.textChanged.connect(self._show_texts)
        self._show_when()

    # -- layout
    def _account_card(self):
        card, lay = make_card("YouTube 帳號")
        row = QHBoxLayout()
        row.setSpacing(8)
        self.who = OneLine()
        self.btn_client = push("選擇用戶端檔案…", self.choose_client)
        self.btn_in = push("用瀏覽器登入", self.sign_in, "strong")
        self.btn_out = push("登出並刪除憑證", self.sign_out, "danger")
        row.addWidget(self.who, 1)
        for button in (self.btn_client, self.btn_in, self.btn_out):
            row.addWidget(button)
        lay.addLayout(row)
        self.setup = hint(
            f"第一次使用要先準備自己的 Google Cloud 用戶端檔案。1. 到 {link(CLIENT_PAGE, '個人模式設定頁')} 選 Desktop app，"
            f"按 Continue 後下載 JSON。2. 在同一個專案啟用 {link(API_PAGE, 'YouTube Data API v3')}。"
            "3. 回來選擇這個 JSON 檔。圖文步驟在操作手冊的「上傳到 YouTube」。", links=True)
        lay.addWidget(self.setup)
        lay.addWidget(hint(
            "這項功能使用 YouTube API 服務。登入後，程式會讀取你的頻道名稱和播放清單。影片、縮圖、字幕和文字只在你逐支確認後"
            "傳到你自己的頻道，不會傳給其他人。登入資料加密存在這台電腦，和上傳紀錄一樣不會放進專案。"
            f"按「用瀏覽器登入」表示你同意以上說明和 {link(TERMS, 'YouTube 服務條款')}。Google 如何處理資料見 "
            f"{link(PRIVACY, 'Google 隱私權政策')}。你隨時可以登出，或到 {link(ACCESS, 'Google 帳戶')} 撤銷權限。", links=True))
        return card

    def _grid(self, lay):
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        def add(name, *widgets, stretch=(0,)):
            n = grid.rowCount()
            if name:
                grid.addWidget(caption(name), n, 0)
            row = QHBoxLayout()
            row.setSpacing(8)
            for i, widget in enumerate(widgets):
                row.addWidget(widget, 1 if i in stretch else 0)
            if not stretch:
                row.addStretch()
            grid.addLayout(row, n, 1)
        return add

    def _file(self, name, kinds, empty):
        field = DropLineEdit(empty)
        field.setAccessibleName(name)
        field.fileDropped.connect(lambda path: self._put(field, path))
        clear = theme.icon_only(QPushButton(), "close", f"不要{name}")
        clear.setAutoDefault(False)
        clear.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        clear.clicked.connect(field.clear)
        return field, push("選擇…", lambda: self._put(field, self._ask_file(f"選擇{name}", kinds))), clear

    def _video_card(self):
        card, lay = make_card("這支影片", "一次一支。長片和短片請分開上傳，各自確認。")
        add = self._grid(lay)
        self.video = PlainComboBox()
        self.video.setAccessibleName("影片檔")
        self.video.setSizeAdjustPolicy(PlainComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.video.currentIndexChanged.connect(self._video_chosen)
        add("影片檔", self.video, push("其他檔案…", self.choose_video))
        self.about = OneLine()
        self.about.setObjectName("MutedHint")
        add("", self.about)
        self.source = choices((("用「標題與簡介」", ""), ("用「Shorts 文案」：第一行是標題，其餘是說明", "short")))
        self.source.setAccessibleName("文案")
        self.source.currentIndexChanged.connect(self._show_texts)
        self.btn_edit = push("修改文案", self._edit_texts)
        add("文案", self.source, self.btn_edit)
        self.titles = QComboBox()  # The local AI suggests several titles, one per line.
        self.titles.setAccessibleName("標題")
        self.titles.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.titles.currentIndexChanged.connect(self._show_texts)
        self.lines = {key: (OneLine(), QLabel()) for key in ("title", "description", "tags")}
        add("標題", self.titles, *self.lines["title"], stretch=(0, 1))
        add("說明", *self.lines["description"])
        add("標籤", *self.lines["tags"])
        self.btn_no_lyrics = push("說明不放歌詞", self._drop_lyrics)
        self.lyrics_note = hint("說明太長。拿掉歌詞就放得下，歌詞仍會以字幕送出。")
        add("", self.lyrics_note, self.btn_no_lyrics)
        self.thumbnail, *rest = self._file("縮圖", "圖片 (*.jpg *.jpeg *.png)", "不放縮圖")
        add("縮圖", self.thumbnail, *rest)
        self.captions, *rest = self._file("字幕", "字幕 (*.srt)", "不送字幕")
        self.language = choices(LANGUAGES)
        self.language.setAccessibleName("字幕語言")
        self.language.setMinimumWidth(120)
        words = self.kit._lyrics_text
        spoken = "ja" if re.search("[\u3041-\u30ff]", words) else "ko" if re.search("[\uac00-\ud7a3]", words) else (
            "en" if re.search("[A-Za-z]", words) and not re.search("[\u4e00-\u9fff]", words) else "zh-Hant")
        self.language.setCurrentIndex(self.language.findData(spoken))
        add("字幕", self.captions, *rest, self.language)
        self.playlist = QComboBox()
        self.playlist.addItem("不加入", "")
        self.playlist.setAccessibleName("播放清單")
        add("播放清單", self.playlist)
        return card

    def _publish_card(self):
        card, lay = make_card("公開與標示")
        add = self._grid(lay)
        self.visibility = choices((("私人", ""), ("不公開（請到 YouTube Studio 設定）", ""), ("公開（請到 YouTube Studio 設定）", "")))
        self.visibility.setAccessibleName("瀏覽權限")
        for i in (1, 2):
            self.visibility.model().item(i).setEnabled(False)
        add("瀏覽權限", self.visibility)
        add("", hint("只能傳成私人影片。這是本程式自己的安全限制，不是 YouTube 的規定。"
                     f"上傳後可以到 {link(STUDIO, 'YouTube Studio')} 改成其他權限。", links=True))
        self.schedule = ToggleSwitch("排定公開時間")
        self.when = QDateTimeEdit(QDateTime(QDateTime.currentDateTime().date().addDays(1), QTime(20, 0)))
        self.when.setDisplayFormat("yyyy/MM/dd HH:mm")
        self.when.setMinimumWidth(170)
        self.when.setAccessibleName("公開時間")
        self.left = QLabel()
        self.schedule.toggled.connect(self._show_when)
        self.when.dateTimeChanged.connect(self._show_when)
        add("公開時間", self.schedule, self.when, self.left, stretch=())
        self.ai = ToggleSwitch("標示含有 AI 生成的音樂或逼真畫面")
        self.ai.setChecked(True)
        add("AI 標示", self.ai, stretch=())
        add("", hint("YouTube 要求揭露 AI 生成的音樂和逼真的 AI 畫面。標示本身不會限縮觀眾群，也不影響營利資格。"
                     f"{link(AI_HELP, '官方說明')}", links=True))
        self.kids = QButtonGroup(self)
        answers = []
        for value, text in ((1, "是，兒童專屬"), (0, "否，不是兒童專屬")):
            button = push(text, lambda: None)
            button.setCheckable(True)
            button.setAccessibleName("是否為兒童製作：" + text)
            self.kids.addButton(button, value)
            answers.append(button)
        add("兒童製作", *answers, hint(link(KIDS_HELP, "怎麼判斷"), links=True), stretch=(2,))
        self.category = choices(CATEGORIES)
        self.category.setAccessibleName("分類")
        add("分類", self.category)
        return card

    def _bar(self):
        """What happens now and what can be done next. It stays in view below the scrolling page."""
        bar, lay = footer()
        self.usage = hint()
        lay.addWidget(self.usage)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.status)
        self.meter = QProgressBar()
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(8)
        lay.addWidget(self.meter)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_stop = push("暫停", self.stop)
        self.btn_open = push("到 YouTube Studio 查看", lambda: QDesktopServices.openUrl(QUrl(f"{STUDIO}/video/{self.sent}/edit")))
        self.btn_copy = push("複製影片網址", lambda: QApplication.clipboard().setText(f"https://youtu.be/{self.sent}"))
        self.btn_check = push("檢查並確認…", self.check, "primary")
        self.btn_close = push("關閉", self.kit.accept)
        for button in (self.btn_stop, self.btn_open, self.btn_copy):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(self.btn_check)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        return bar

    # -- what the page shows
    def arrive(self):
        """Called whenever the page comes into view."""
        chosen, others = self.video.currentData(), [self.video.itemData(i) for i in range(self.video.count())]
        self.found = [path for end in ("_rendered", "_fastsub", "_KTV", "_short")
                      for path in sorted(glob.glob(glob.escape(self.base + end) + "*.mp4"))]
        paths = self.found + [path for path in others if path and path not in self.found and os.path.isfile(path)]
        self.video.blockSignals(True)
        self.video.clear()
        for path in paths:
            self.video.addItem(os.path.basename(path), path)
        if not paths:
            self.video.addItem("還沒有找到這首歌的成品，請按「其他檔案…」", "")
        self.video.setCurrentIndex(max(0, self.video.findData(chosen)))
        self.video.blockSignals(False)
        if self.video.currentData() == chosen:
            self._suggest()
        else:
            self._video_chosen()
        self._show_texts()
        self._refresh()
        if self.job:
            return
        if not self.up.account.signed_in:
            self._tell("登入後才能檢查和上傳，其他內容可以先填。")
        elif not self.playlist.property("read"):
            self._start("正在讀取頻道和播放清單", self._read_channel, self._welcome)

    def _refresh(self):
        account, busy = self.up.account, bool(self.job)
        signed, name = account.signed_in, account.channel[1]
        self.who.show_text(f"頻道：{name}" if signed and name else "已登入" if signed else
                           "還沒登入" if account.has_client else "還沒設定")
        self.btn_client.setText("更換用戶端檔案…" if account.has_client else "選擇用戶端檔案…")
        self.btn_client.setVisible(not signed)
        self.btn_in.setVisible(not signed)
        self.btn_in.setEnabled(account.has_client)
        self.btn_out.setText("登出並刪除憑證" if signed else "刪除用戶端設定")
        self.btn_out.setVisible(signed or account.has_client)
        self.setup.setVisible(not account.has_client)
        for card in self.form:
            card.setEnabled(not busy)
        self.btn_stop.setVisible(busy)
        self.btn_stop.setEnabled(not self.up.stop.is_set())
        self.btn_stop.setText("暫停" if self.job == "send" else "取消")
        self.btn_check.setEnabled(signed and not busy and bool(self.video.currentData()))
        self.btn_open.setVisible(bool(self.sent) and not busy)
        self.btn_copy.setVisible(bool(self.sent) and not busy)
        if not busy:
            self.meter.hide()
        uploads, units = self.used()
        reset = datetime.fromtimestamp(y.quota_day(self.up.web.now())[1])
        self.usage.setText(f"今天的 API 用量（本程式的估算，不是 YouTube 的資料）：影片 {uploads}／{y.UPLOADS_A_DAY} 支，"
                           f"其他 {units:,}／{y.UNITS_A_DAY:,} 單位。{reset:%m/%d %H:%M} 重置。")

    def used(self):
        try:
            return self.up.store.used(self.up.web.now())
        except sqlite3.Error:
            return 0, 0

    def _tell(self, text, tone=theme.TEXT_2):
        self.status.setText(text)
        self.status.setStyleSheet(theme.text(tone))
        self.status.setVisible(bool(text))

    def _show_when(self):
        on = self.schedule.isChecked()
        self.when.setVisible(on)
        self.left.setVisible(on)
        seconds = self._publish_at().timestamp() - self.up.web.now() if on else 0
        hours = int(seconds // 3600)
        if seconds < y.LEAD:
            text, tone = "至少要在 15 分鐘之後", theme.BAD
        else:
            text = f"約 {hours // 24} 天 {hours % 24} 小時後" if hours >= 24 else f"約 {hours} 小時 {int(seconds % 3600 // 60)} 分鐘後"
            tone = theme.HINT
        self.left.setText(text)
        self.left.setStyleSheet(theme.text(tone))

    def _publish_at(self):
        return self.when.dateTime().toPyDateTime().astimezone(timezone.utc)

    # -- the video and what goes with it
    def _is_short(self, path):
        return "_short" in (path[len(self.base):] if path in self.found else os.path.basename(path))

    def _video_chosen(self):
        path, self.sent = self.video.currentData() or "", ""
        self.source.setCurrentIndex(self._is_short(path))
        self.kids.setExclusive(False)  # An answer belongs to one video.
        for button in self.kids.buttons():
            button.setChecked(False)
        self.kids.setExclusive(True)
        try:
            self.about.show_text(file_note(path) if path else "")
        except OSError:
            self.about.show_text("讀不到這個檔案")
        self._suggest(new=True)
        self._refresh()

    def _suggest(self, new=False):
        """Fills in what the studio saved with this video, unless the user chose something else."""
        path = self.video.currentData() or ""
        ours, short = path in self.found, self._is_short(path)
        captions = [os.path.splitext(path)[0] + ".srt"] + ([self.base + ".srt"] if ours and not short else [])
        ends = ("_yt_short_cover.jpg", "_short_cover.jpg") if short else ("_yt_thumb.jpg", "_thumb.jpg")
        for field, name, paths in ((self.captions, "captions", captions),
                                   (self.thumbnail, "thumbnail", [self.base + end for end in ends] if ours else [])):
            best = next((p for p in paths if path and os.path.isfile(p)), "")
            if new or field.text() == self.suggested[name]:
                self._put(field, best, keep_empty=False)
            self.suggested[name] = best

    def _put(self, field, path, keep_empty=True):
        if path or not keep_empty:
            field.setText(os.path.normpath(path) if path else "")
            field.setCursorPosition(len(field.text()))

    def _ask_file(self, title, kinds):
        return QFileDialog.getOpenFileName(self, title, os.path.dirname(self.base), kinds)[0]

    def choose_video(self):
        path = self._ask_file("選擇要上傳的影片", "影片 (*.mp4 *.mov *.mkv *.webm *.avi)")
        if path:
            path = os.path.normpath(path)
            if self.video.findData(path) < 0:
                self.video.addItem(os.path.basename(path), path)
            self.video.setCurrentIndex(self.video.findData(path))

    def texts(self):
        kit = self.kit
        if self.source.currentData():
            title, _, description = kit.txt_shorts.toPlainText().strip().partition("\n")
        else:
            title, description = self.titles.currentText(), kit.txt_desc.toPlainText()
        return title.strip(), description.strip(), y.split_tags(kit.txt_tags.toPlainText())

    def _show_texts(self):
        found = [line.strip() for line in self.kit.txt_title.toPlainText().splitlines() if line.strip()]
        if found != [self.titles.itemText(i) for i in range(self.titles.count())]:
            chosen = self.titles.currentText()
            self.titles.blockSignals(True)
            self.titles.clear()
            self.titles.addItems(found)
            self.titles.setCurrentIndex(max(0, self.titles.findText(chosen)))
            self.titles.blockSignals(False)
        several = len(found) > 1 and not self.source.currentData()
        self.titles.setVisible(several)
        self.lines["title"][0].setVisible(not several)
        title, description, tags = self.texts()
        size = len(description.encode("utf-8"))
        for key, text, count, limit, unit in (
                ("title", title, y.title_length(title), y.TITLE_CHARS, "字"),
                ("description", description, size, y.DESCRIPTION_BYTES, "位元組"),
                ("tags", "、".join(tags), y.tags_length(tags), y.TAG_CHARS, "字")):
            line, counter = self.lines[key]
            line.show_text(text)
            counter.setText(f"{count:,}／{limit:,} {unit}")
            counter.setStyleSheet(theme.text(theme.BAD if count > limit else theme.HINT))
        shorter = drop_lyrics(description, self.kit._lyrics_text)
        fits = size > y.DESCRIPTION_BYTES and shorter != description and not self.source.currentData()
        self.btn_no_lyrics.setVisible(fits)
        self.lyrics_note.setVisible(fits)

    def _edit_texts(self):
        self.kit.show_page(False)
        self.kit.tabs.setCurrentIndex(1 if self.source.currentData() else 0)

    def _drop_lyrics(self):
        self.kit.txt_desc.setPlainText(drop_lyrics(self.kit.txt_desc.toPlainText(), self.kit._lyrics_text))

    def plan(self):
        title, description, tags = self.texts()
        kids = self.kids.checkedId()
        return y.Plan(
            video=self.video.currentData() or "", title=title, description=description, tags=tags,
            category=self.category.currentData(), made_for_kids=None if kids < 0 else bool(kids),
            synthetic=self.ai.isChecked(), publish_at=self._publish_at() if self.schedule.isChecked() else None,
            thumbnail=self.thumbnail.text(), captions=self.captions.text(), language=self.language.currentData(),
            playlist=self.playlist.currentData(), playlist_title=self.playlist.currentText())

    # -- work beside the window
    def _start(self, text, work, then, sending=False):
        """Runs `work` in a thread of its own and hands the result to `then` in the window's thread."""
        self.job, self.began = "send" if sending else "wait", None
        self.up.stop.clear()
        self._progress(text, None)
        self._refresh()

        def run():
            value = fault = None
            try:
                value = work()
            except (y.Paused, y.Problem) as stopped:
                fault = stopped
            except (OSError, sqlite3.Error):
                logger.exception("YouTube 上傳頁讀不到檔案或紀錄")
                fault = y.Problem("讀不到檔案或上傳紀錄。請確認檔案還在原位，再試一次。")
            except Exception:
                logger.exception("YouTube 上傳頁發生錯誤")
                fault = y.Problem("發生沒有預期到的錯誤，詳情在日誌。")
            try:
                self._ended.emit(then, value, fault)
            except RuntimeError:
                pass  # The window is gone.

        threading.Thread(target=run, daemon=True).start()

    def _progress(self, text, part):
        if self.up.stop.is_set():
            return
        self.meter.setRange(0, 0 if part is None else 1000)
        self.meter.show()
        if part is None:
            self.began = None
            self._tell(text + "…")
            return
        self.meter.setValue(round(part * 1000))
        now = time.monotonic()
        self.began = self.began or (now, part)
        passed, done = now - self.began[0], part - self.began[1]
        rest = passed / done * (1 - part) if passed > 5 and done > 0 else 0
        self._tell(f"{text} {part:.0%}" + (f"，約剩 {int(rest // 60)} 分 {int(rest % 60):02d} 秒" if rest else ""))

    def stop(self):
        self._tell("正在暫停…" if self.job == "send" else "正在取消…")
        self.up.stop.set()
        self.btn_stop.setEnabled(False)

    def _end(self, then, value, fault):
        sending, self.job = self.job == "send", ""
        if self.closed:
            return
        self._refresh()
        if isinstance(fault, y.Paused):
            self._tell("已暫停，進度有保留。再按「檢查並確認」可以接著傳。" if sending else "已取消。")
        elif fault:
            self._tell(str(fault), theme.BAD)
        else:
            then(value)

    def may_close(self):
        """False while a video is on its way. Anything else is simply dropped."""
        if self.job == "send":
            self._tell("影片還在上傳。要離開請先按「暫停」，下次可以接著傳。", theme.WARN)
            return False
        self.closed = True
        self.up.stop.set()
        return True

    # -- the account
    def choose_client(self):
        path = self._ask_file("選擇從 Google Cloud 下載的用戶端檔案", "JSON (*.json)")
        if not path:
            return
        try:
            self.up.account.use_client(path)
            self._tell("用戶端設定已加密保存，可以登入了。原來的 JSON 檔請收好，不要分享。", theme.OK)
        except y.Problem as fault:
            self._tell(str(fault), theme.BAD)
        self._refresh()

    def _read_channel(self):
        self.up.check()
        return self.up.playlists()

    def sign_in(self):
        def work():
            self.up.sign_in()
            return self.up.playlists()
        self._start("請在瀏覽器完成登入，再回到這裡", work, self._welcome)

    def _welcome(self, lists):
        self.playlist.setProperty("read", True)
        while self.playlist.count() > 1:
            self.playlist.removeItem(1)
        for name, title in lists:
            self.playlist.addItem(title, name)
        self._tell("已連上頻道。確認上面的內容後，按「檢查並確認」。")

    def sign_out(self):
        whole = self._ask_sign_out(self.up.account.signed_in)
        if whole is not None:
            self._start("正在登出", lambda: self.up.sign_out(whole), self._signed_out)

    def _ask_sign_out(self, signed):
        """Whether the client data goes too, or None if the user changed their mind."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("登出 YouTube" if signed else "刪除用戶端設定")
        box.setText("撤銷本程式的 YouTube 權限，並刪除這台電腦上的登入資料？\nYouTube 上的影片和排程不受影響。" if signed else
                    "刪除這台電腦上的用戶端設定？下次要重新選擇 JSON 檔。")
        forget = QCheckBox("一併刪除用戶端設定（下次要重新選擇 JSON 檔）")
        forget.setChecked(True)
        if signed:
            box.setCheckBox(forget)
        yes = box.addButton("登出並刪除" if signed else "刪除", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton("取消", QMessageBox.ButtonRole.RejectRole))
        box.exec()
        return (not signed or forget.isChecked()) if box.clickedButton() is yes else None

    def _signed_out(self, confirmed):
        self.playlist.setProperty("read", False)
        while self.playlist.count() > 1:
            self.playlist.removeItem(1)
        if confirmed:
            self._tell("登入資料已刪除。", theme.OK)
        else:
            self._tell("這台電腦上的登入資料已刪除，但 Google 沒有確認撤銷。請到上面的「Google 帳戶」連結移除本程式。", theme.WARN)

    # -- one video: check, confirm, send
    def check(self):
        plan = self.plan()
        faults = y.problems(plan, state="extras")  # What needs no connection. The schedule is checked by Google's clock.
        if faults:
            self._tell("\n".join(faults), theme.BAD)
            return

        def look():
            self.up.check()
            file = self.up.fingerprint(plan.video)
            info = probe_compilation_clip(plan.video)
            if not info["has_video"]:
                raise y.Problem("這個檔案讀不出影片內容，可能還沒輸出完成。請重新輸出，或選別的檔案。")
            ready = replace(plan, short=info["width"] <= info["height"] and info["duration"] <= SHORT)
            standing = self.up.standing(ready, file)
            faults = y.problems(ready, self.up.web.now(), standing.state)
            if faults:
                raise y.Problem("\n".join(faults))
            return ready, file, ready.seen(), info, standing

        self._start("正在核對檔案", look, self._confirm)

    def _confirm(self, checked):
        plan, *_, standing = checked
        self.sent = standing.video
        self._refresh()
        self._tell("")
        page = ConfirmUpload(self, self.up.account.channel, *checked, self.used())
        page.exec()
        approval = page.approval
        page.deleteLater()
        if approval is None:
            self._tell("還沒有送出任何內容。")
            return
        rest = standing.state == "extras"
        self._start("正在連線", lambda: self.up.run(plan, approval), lambda result: self._done(plan, result, rest), sending=True)

    def _done(self, plan, result, rest):
        self.sent = result.video
        self._refresh()
        lines, tone = [] if rest else [f"影片在你的頻道上了，代碼 {result.video}。"], theme.OK
        if rest:
            pass
        elif result.earlier:
            lines.append("上次其實已經傳完，所以用的是上次確認的標題、說明和公開時間。要修改請到 YouTube Studio。")
            tone = theme.WARN
        elif not result.private:
            lines.append("YouTube 回報它不是私人影片，請立刻到 YouTube Studio 檢查瀏覽權限。")
            tone = theme.BAD
        elif plan.publish_at and plan.publish_at.timestamp() > self.up.web.now():
            lines.append(f"目前是私人，{clock(plan.publish_at)} 由 YouTube 自動公開。")
        else:
            lines.append("它是私人影片，要公開請到 YouTube Studio 修改。")
        if result.added:
            lines.append("已送出：" + "、".join(STEPS[step] for step in result.added) + "。")
        for step, why in result.failed.items():
            lines.append(f"{STEPS[step]}沒有送出：{why}")
            tone = theme.WARN if tone == theme.OK else tone
        if result.failed:
            lines.append("再按「檢查並確認」，可以只補送缺的部分。")
        self._tell("\n".join(lines), tone)
