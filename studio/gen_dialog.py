from dataclasses import replace
import os
from pathlib import Path
import ui_theme as theme
from ui_tools import tool_layout
from PyQt6.QtCore import QSettings, QSize, QThread, Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QDialog, QFileDialog, QHeaderView, QInputDialog, QLineEdit, QListView, QTreeWidget, QTreeWidgetItem,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QPlainTextEdit,
    QComboBox,
    QDoubleSpinBox,
    QCheckBox,
    QListWidget,
    QMessageBox,
    QSizePolicy,
    QWidget,
    QFormLayout,
    QListWidgetItem,
)
from core.gen_media import (GIVE_UP, MAX_REFS, UNBILLED, Job, Library, Problem, profile, connect, connect_personal,
                            credit, lyric_lines, lyric_prompt, validate_personal_key, PERSONAL_PROJECT)
from core.config import save_gemini_api_key_secret, load_gemini_api_key_secret
from core.lyric_match import match
from studio.media_bin import IMAGES, kind, thumbnail

STYLE = "依最後一行的歌詞畫一個場景。電影感，寫實，柔和的自然光。畫面裡不要出現任何文字。"


def picture_icon(path):
    try:
        return QIcon(QPixmap.fromImage(thumbnail(path, os.stat(path).st_mtime_ns)))
    except Exception:  # noqa: BLE001 - any decoder error means there is nothing to show
        return QIcon()


class Worker(QThread):
    progress = pyqtSignal(int, str, str)

    def __init__(self, parent, jobs, args, check=False, song=False):
        super().__init__(parent)
        self.jobs, self.args, self.check, self.song = jobs, args, check, song
        self.error = self.path = ""
        self.stopped = False

    def run(self):
        try:
            if self.check:
                if self.args["personal_key"] is not None:
                    connect_personal(self.jobs, self.args["personal_key"])
                else:
                    connect(self.jobs[0], profile())
            else:
                lib = Library()
                try:
                    if self.song:
                        lib.run_all(self.jobs, stop=lambda: self.stopped, report=self.progress.emit, **self.args)
                    else:
                        self.path = lib.run(self.jobs[0], **self.args)
                finally:
                    lib.db.close()
        except Problem as exc:
            self.error = str(exc)
        except Exception:
            self.error = "操作失敗，請檢查登入、網路、檔案及帳單。未自動重送。"
        finally:
            self.args.pop("personal_key", None)


class References(QWidget):
    """Pictures that Google follows, so a whole song keeps one character or one style."""

    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.hint = QLabel()
        self.hint.setObjectName("MutedHint")
        self.hint.setWordWrap(True)
        row.addWidget(self.hint, 1)
        choose, self.remove_btn = QPushButton("加入參考圖…"), QPushButton("移除")
        for button, action in ((choose, self.choose), (self.remove_btn, self.remove)):
            button.clicked.connect(action)
            row.addWidget(button)
        self.list = QListWidget()
        self.list.setAccessibleName("參考圖")
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setWrapping(False)
        self.list.setIconSize(QSize(72, 48))
        self.list.setFixedHeight(84)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.itemSelectionChanged.connect(self.refresh)
        layout.addWidget(self.list)
        self.refresh()

    @property
    def paths(self):
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def choose(self):
        names = " ".join("*" + ext for ext in IMAGES)
        self.add(QFileDialog.getOpenFileNames(self, "選擇參考圖", "", f"圖片 ({names})")[0])

    def add(self, paths):
        for path in paths:
            icon = picture_icon(path)
            if self.list.count() >= MAX_REFS or path in self.paths or icon.isNull():
                continue
            item = QListWidgetItem(icon, "")
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.list.addItem(item)
        self.refresh()
        self.changed.emit()

    def remove(self):
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        self.refresh()
        self.changed.emit()

    def set_paths(self, paths):
        self.list.clear()
        self.add(paths)

    def refresh(self):
        count = self.list.count()
        self.hint.setText(f"參考圖 {count} / {MAX_REFS}，人物和畫風會跟著它們" if count
                          else "可加參考圖，讓每張維持同一個角色或畫風")
        self.list.setVisible(bool(count))
        self.remove_btn.setVisible(bool(count))
        self.remove_btn.setEnabled(bool(self.list.selectedItems()))


class SongLines(QWidget):
    """One row for every different lyric line: whether to draw it, what to draw, and how that went."""

    changed = pyqtSignal()
    STATES = {"處理中": ("生成中", theme.HINT), "完成": ("完成", theme.OK), "未計費": ("失敗，未計費", theme.BAD),
              "付款遭拒": ("付款遭拒", theme.BAD), "待核帳": ("失敗，待核帳", theme.WARN)}

    def __init__(self, shelf):
        super().__init__()
        self.shelf = shelf
        if not hasattr(shelf, "lyric_words"):
            shelf.lyric_words = {}  # Kept after this window closes, to try a line again with the same words.
        self.words = shelf.lyric_words
        self.rows = []  # [(key, lyric, item)]
        self.timed = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.count = QLabel()
        top.addWidget(self.count, 1)
        self.buttons = []
        for title, state in (("全選", Qt.CheckState.Checked), ("全不選", Qt.CheckState.Unchecked)):
            button = QPushButton(title)
            button.clicked.connect(lambda _, s=state: self.check(s))
            top.addWidget(button)
            self.buttons.append(button)
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("歌詞清單")
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QSize(48, 27))
        self.tree.setHeaderLabels(["歌詞，也是檔名", "要畫什麼", "狀態"])
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.resizeSection(1, 150)
        header.resizeSection(2, 118)
        self.tree.itemChanged.connect(self.refresh)
        self.tree.currentItemChanged.connect(self.show_words)
        layout.addWidget(self.tree, 1)
        self.empty = QLabel("還沒有歌詞。\n\n請先到「歌詞」貼上歌詞，再回來生成。")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setObjectName("Notice")
        layout.addWidget(self.empty, 1)
        self.caption = QLabel("選取的這一句要畫什麼。改了也不影響檔名，清空就照歌詞。")
        self.caption.setObjectName("MutedHint")
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName("這一句的提示詞")
        self.editor.setFixedHeight(66)
        self.editor.textChanged.connect(self.save_words)
        layout.addWidget(self.editor)
        self.refresh()

    def load(self):
        """The lyrics cannot change while this window is open, so reading them once is enough."""
        studio = getattr(self.shelf, "studio", None)
        if self.rows or studio is None:
            return
        texts = [line[2] for line in studio._get_cached_subtitles()[0]]
        self.timed = bool(texts)
        if not texts:
            from lyrics_aligner import clean_lyrics_for_alignment

            texts = clean_lyrics_for_alignment(studio.txt_lyrics.toPlainText())
        lines = lyric_lines(texts)
        files = [p for p in self.shelf.paths if kind(p) != "音樂" and os.path.isfile(p)]
        have = match(files, [lyric for _, lyric in lines])[0]
        self.tree.blockSignals(True)
        for i, (key, lyric) in enumerate(lines):
            item = QTreeWidgetItem([lyric, "", ""])
            item.setToolTip(0, lyric)
            item.setSizeHint(0, QSize(0, 40))
            item.setCheckState(0, Qt.CheckState.Unchecked if i in have else Qt.CheckState.Checked)
            if i in have:
                item.setIcon(0, self.shelf.by_path[have[i][0]].icon())
                item.setText(2, "已有素材")
                item.setToolTip(2, os.path.basename(have[i][0]))
                item.setForeground(2, theme.color(theme.HINT))
            self.tree.addTopLevelItem(item)
            self.rows.append((key, lyric, item))
            self.describe(self.rows[-1])
        self.tree.blockSignals(False)
        if self.rows:
            self.tree.setCurrentItem(self.rows[0][2])
        self.refresh()

    def describe(self, row):
        key, lyric, item = row
        words = self.words.get(key, "")
        item.setText(1, words or "照歌詞")
        item.setToolTip(1, words or lyric)
        item.setForeground(1, theme.color(theme.TEXT if words else theme.HINT))

    def current(self):
        item = self.tree.currentItem()
        return next((row for row in self.rows if row[2] is item), None)

    def show_words(self, *_):
        row = self.current()
        self.editor.blockSignals(True)
        self.editor.setPlainText(self.words.get(row[0], row[1]) if row else "")
        self.editor.blockSignals(False)

    def save_words(self):
        row = self.current()
        if row:
            words = self.editor.toPlainText().strip()
            if words and words != row[1]:
                self.words[row[0]] = words
            else:
                self.words.pop(row[0], None)
            self.tree.blockSignals(True)
            self.describe(row)
            self.tree.blockSignals(False)

    def check(self, state):
        self.tree.blockSignals(True)
        for _, _, item in self.rows:
            item.setCheckState(0, state)
        self.tree.blockSignals(False)
        self.refresh()

    def chosen(self):
        return [row for row in self.rows if row[2].checkState(0) == Qt.CheckState.Checked]

    def jobs(self, base, style):
        """One job per ticked line. ``base`` brings the source, the size and the reference pictures."""
        jobs = []
        for key, lyric, _ in self.chosen():
            try:
                jobs.append(replace(base, prompt=lyric_prompt(style, self.words.get(key, lyric), base.refs), name=lyric))
            except Problem as exc:
                raise Problem(f"「{lyric[:20]}」：{exc}") from None
        return jobs

    def mark(self, row, status, detail=""):
        item = row[2]
        state, tone = self.STATES.get(status, (status, theme.HINT))
        self.tree.blockSignals(True)
        item.setText(2, state)
        item.setToolTip(2, detail)
        item.setForeground(2, theme.color(tone))
        if status == "完成":
            item.setIcon(0, picture_icon(detail))
            item.setCheckState(0, Qt.CheckState.Unchecked)  # Pressing the button again only draws what is missing.
        self.tree.blockSignals(False)
        if status == "處理中":
            self.tree.scrollToItem(item)
        self.refresh()

    def lock(self, on):
        """The list can still be scrolled while the pictures are being drawn."""
        self.editor.setReadOnly(on)
        for button in self.buttons:
            button.setEnabled(not on)
        self.tree.blockSignals(True)
        for _, _, item in self.rows:
            tick = Qt.ItemFlag.ItemIsUserCheckable
            item.setFlags(item.flags() & ~tick if on else item.flags() | tick)
        self.tree.blockSignals(False)

    def refresh(self, *_):
        self.count.setText(f"已選 {len(self.chosen())} 句，共 {len(self.rows)} 句。重複的只算一張")
        self.count.setVisible(bool(self.rows))
        for widget in (self.tree, self.caption, self.editor, *self.buttons):
            widget.setVisible(bool(self.rows))
        self.empty.setVisible(not self.rows)
        self.changed.emit()


class Generator(QDialog):
    def __init__(self, shelf):
        super().__init__(shelf)
        self.shelf = shelf
        self.worker = None
        self.lib = Library()
        # The parent can dispose of a hidden dialog without calling done().
        self.destroyed.connect(lambda _=None, db=self.lib.db: db.close())
        self.settings = QSettings("DreamerStudio", "GenAI")
        self.setWindowTitle("Gen AI  ·  生成素材")
        self.resize(1080, 720)
        outer = tool_layout(self, "素材", "Gen AI 生成圖片與影片")
        self.columns = QHBoxLayout()
        self.columns.setSpacing(16)
        outer.addLayout(self.columns, 1)
        self.form_side, self.history_side, self.song = QWidget(), QWidget(), SongLines(shelf)
        for side in (self.form_side, self.history_side, self.song):
            self.columns.addWidget(side)
        left, right = QVBoxLayout(self.form_side), QVBoxLayout(self.history_side)
        for side in (left, right):
            side.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        left.addLayout(form)

        def pick(options):
            box = QComboBox()
            box.addItems(options)
            return box

        self.kind = pick(["圖片", "影片  ·  較高費用", "整首歌  ·  每句一張圖片"])
        self.provider = pick(["Google AI Studio  ·  gcloud 專案", "Vertex AI  ·  gcloud 專案", "個人 Gemini API 金鑰  ·  免裝 gcloud"])
        try:
            profile()
        except Problem:
            self.provider.setCurrentIndex(2)
        self.last_source = self.provider.currentIndex()
        self.ratio = pick(["16:9", "9:16", "1:1"])
        self.size = pick(["1K", "2K", "4K"])
        self.duration = pick(["4 秒", "6 秒", "8 秒"])
        opts = QHBoxLayout()
        for box in (self.kind, self.ratio, self.size, self.duration):
            opts.addWidget(box)
            if box is not self.kind:
                box.setMinimumWidth(88)
        form.addRow("生成", opts)
        form.addRow("來源", self.provider)
        self.key_panel = QWidget()
        key_layout = QVBoxLayout(self.key_panel)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_row = QHBoxLayout()
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setMaxLength(1024)
        self.key_input.setPlaceholderText("貼上 Gemini API 金鑰（預設不儲存）")
        self.key_input.setAccessibleName("個人 Gemini API 金鑰")
        self.key_input.setClearButtonEnabled(True)
        self.key_input.setDragEnabled(False)
        self.key_input.textChanged.connect(self.reset_confirmation)
        self.key_input.textEdited.connect(lambda: self.key_help.setText("新輸入的金鑰尚未儲存。"))
        key_row.addWidget(self.key_input, 1)
        for label, callback in (("加密儲存", self.save_key), ("忘記金鑰", self.forget_key)):
            action = QPushButton(label)
            action.clicked.connect(callback)
            key_row.addWidget(action)
        key_layout.addLayout(key_row)
        self.key_help = QLabel()
        self.key_help.setOpenExternalLinks(True)
        self.key_help.setWordWrap(True)
        key_layout.addWidget(self.key_help)
        self.has_saved_key = False
        left.addWidget(self.key_panel)
        self.info = QLabel()
        self.info.setWordWrap(True)
        left.addWidget(self.info)
        presets = QHBoxLayout()
        self.presets = QComboBox()
        self.presets.setMinimumWidth(125)
        presets.addWidget(self.presets, 1)
        for label, callback in (("套用", self.use_prompt), ("儲存", self.save_prompt), ("刪除", self.delete_prompt)):
            btn = QPushButton(label)
            btn.clicked.connect(callback)
            presets.addWidget(btn)
        left.addLayout(presets)
        self.reload_prompts()
        self.style_caption = QLabel("共用風格。每張圖的提示詞是這段文字，最後接上那句歌詞。")
        self.style_caption.setObjectName("MutedHint")
        self.style_caption.setWordWrap(True)
        left.addWidget(self.style_caption)
        self.prompt = QPlainTextEdit()
        self.prompt.setMinimumHeight(78)
        # Take the height that is left over. Its own wish would push the lower part out of view.
        self.prompt.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        left.addWidget(self.prompt, 1)
        # The box holds one prompt, or the style of a whole song. The other one waits here.
        style = self.settings.value("song_style", "")
        self.other_text = style if isinstance(style, str) and style.strip() else STYLE
        self.song_shown = False
        self.refs = References()
        left.addWidget(self.refs)
        self.cost = QLabel()
        left.addWidget(self.cost)
        amounts = QHBoxLayout()
        self.limit, self.available = QDoubleSpinBox(), QDoubleSpinBox()
        for label, spin in (("本機月預算", self.limit), ("可用抵免額", self.available)):
            spin.setDecimals(3)
            spin.setRange(0, 9999)
            spin.setPrefix("US$ ")
            spin.setMinimumWidth(116)
            caption = QLabel(label)
            if spin is self.available:
                self.amount_label = caption
            amounts.addWidget(caption)
            amounts.addWidget(spin)
        self.limit.setValue(float(self.settings.value("limit", 1.0)))
        left.addLayout(amounts)
        rates = QHBoxLayout()
        self.currency = pick(["抵免餘額 USD", "抵免餘額 TWD"])
        self.exchange = QDoubleSpinBox()
        self.exchange.setRange(0, 1000)
        self.exchange.setDecimals(4)
        self.exchange.setPrefix("1 USD = NT$ ")
        self.exchange.setSpecialValueText("請輸入美元兌台幣匯率")
        self.exchange.hide()
        rates.addWidget(self.currency)
        rates.addWidget(self.exchange)
        left.addLayout(rates)
        self.currency.currentIndexChanged.connect(self.switch_currency)
        self.exchange.valueChanged.connect(self.reset_confirmation)
        self.limit.valueChanged.connect(self.reset_confirmation)
        self.available.valueChanged.connect(self.update_budget)
        self.prompt.textChanged.connect(self.reset_confirmation)
        self.refs.changed.connect(self.reset_confirmation)
        self.song.changed.connect(lambda: self.worker or self.update_budget())
        note = QLabel(
            f'請先核對 <a style="color:{theme.ACCENT}" href="https://console.cloud.google.com/billing">Cloud 抵免額</a> 與 <a style="color:{theme.ACCENT}" href="https://aistudio.google.com/spend">AI Studio 計費</a>。估價含圖片與模型思考，不含稅額。Google 決定實際抵扣，可能產生自費。'
        )
        self.note = note
        note.setOpenExternalLinks(True)
        note.setWordWrap(True)
        left.addWidget(note)
        self.confirm = QCheckBox("已確認付費帳戶、模型抵免資格及餘額")
        self.checked_total = None
        self.confirm.toggled.connect(self.record_confirmation)
        left.addWidget(self.confirm)

        def button(row, title, fn):
            btn = QPushButton(title)
            btn.clicked.connect(fn)
            row.addWidget(btn)
            return btn

        right.addWidget(QLabel("本機生成紀錄  ·  最近 100 筆"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜尋提示詞、來源、狀態…")
        self.search.textChanged.connect(self.filter_history)
        right.addWidget(self.search)
        self.history = QListWidget()
        self.empty = QLabel(
            "還沒有生成紀錄\n\n生成後，圖片或影片會自動加入素材庫。\n在這裡選取紀錄，即可沿用提示詞。"
        )
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setObjectName("Notice")
        right.addWidget(self.empty, 1)
        self.history.setWordWrap(True)
        right.addWidget(self.history)
        self.use_btn = button(right, "沿用提示詞與設定", self.reuse)
        self.add_btn = button(right, "重新加入素材庫", self.restore)
        self.ref_btn = button(right, "當作參考圖", self.use_as_reference)
        self.resume_btn = button(right, "續查 Vertex 影片", self.resume)
        self.history.currentRowChanged.connect(self.update_actions)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(16, 8, 16, 14)
        bottom.setSpacing(8)
        self.layout().addLayout(bottom)  # Outside the scroll area: always in view, also on a small screen.
        self.status = QLabel()
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        self.stop_btn = button(bottom, "停止", self.stop)
        self.stop_btn.setProperty("variant", "danger")
        self.stop_btn.hide()
        self.check_btn = button(bottom, "測試連線", lambda: self.start(check=True))
        self.generate = button(bottom, "生成圖片", lambda: self.start())
        self.generate.setProperty("variant", "primary")
        self.hint, self.complaint = "", None
        for changed in (self.key_input.textChanged, self.limit.valueChanged, self.available.valueChanged,
                        self.exchange.valueChanged, self.prompt.textChanged, self.confirm.toggled,
                        self.song.changed, self.song.editor.textChanged):
            changed.connect(self.settle)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)  # Enter in an amount field must not press one of these.
        for box in (self.kind, self.provider, self.size, self.duration, self.ratio):
            box.currentIndexChanged.connect(self.refresh)
        self.load_history()
        self.refresh()
        if self.personal:
            self.restore_key()

    @property
    def personal(self):
        return self.provider.currentIndex() == 2

    @property
    def video(self):
        return self.kind.currentIndex() == 1

    @property
    def whole_song(self):
        return self.kind.currentIndex() == 2

    def complain(self, problem):
        self.complaint = str(problem)
        self.status.setText(self.complaint)

    def settle(self, *_):
        """What was wrong with the old value does not apply to the new one."""
        if self.status.text() == self.complaint:
            self.status.setText(self.hint)

    def key_hint(self):
        state = "已載入 Windows 加密金鑰" if self.has_saved_key else "未儲存的金鑰只在此視窗使用"
        self.key_help.setText('<a style="color:' + theme.ACCENT + '" href="https://aistudio.google.com/api-keys">取得 Gemini API 金鑰</a>　' + state)

    def restore_key(self):
        self.key_input.clear()
        try:
            key = load_gemini_api_key_secret(encrypted_only=True)
            self.has_saved_key = bool(key)
            if key:
                self.key_input.setText(key)
        except Exception:
            self.has_saved_key = False
            self.status.setText("無法讀取本機金鑰，請重新輸入。")
        self.key_hint()

    def save_key(self):
        try:
            key = validate_personal_key(self.key_input.text())
            if not save_gemini_api_key_secret(key):
                raise Problem("無法使用 Windows 加密儲存，本次仍可直接使用。")
            self.has_saved_key = True
            self.key_hint()
            self.status.setText("已加密儲存在此 Windows 帳戶。請按測試連線確認模型存取。")
        except Problem as exc:
            self.complain(exc)
        except Exception:
            self.status.setText("本機儲存失敗，請檢查權限。")

    def forget_key(self):
        if self.has_saved_key and QMessageBox.question(
            self, "忘記金鑰", "移除此 Windows 帳戶儲存的金鑰？這不會撤銷 Google 上的金鑰。"
        ) != QMessageBox.StandardButton.Yes:
            return
        self.key_input.clear()
        try:
            if self.has_saved_key and not save_gemini_api_key_secret(""):
                raise OSError
        except Exception:
            self.status.setText("已清空輸入欄，本機儲存的金鑰未能移除。")
            return
        self.has_saved_key = False
        self.key_hint()
        self.status.setText("此機金鑰已清除。")

    def reload_prompts(self, name=""):
        self.saved = self.lib.prompts()
        self.presets.clear()
        self.presets.addItem("常用提示詞…")
        self.presets.addItems(list(self.saved))
        if name in self.saved:
            self.presets.setCurrentIndex(list(self.saved).index(name) + 1)

    def save_prompt(self):
        name, ok = QInputDialog.getText(self, "儲存常用提示詞", "名稱")
        if not ok:
            return
        name = name.strip()
        if name in self.saved and QMessageBox.question(self, "取代提示詞", "覆蓋同名提示詞？") != QMessageBox.StandardButton.Yes:
            return
        try:
            key = self.key_input.text().strip()
            if key and (key in name or key in self.prompt.toPlainText()):
                raise Problem("提示詞或名稱包含金鑰，已取消儲存。")
            self.lib.save_prompt(name, self.prompt.toPlainText())
            self.reload_prompts(name)
        except Problem as exc:
            self.status.setText(str(exc))

    def delete_prompt(self):
        if self.presets.currentIndex() > 0 and QMessageBox.question(self, "刪除提示詞", "移除選取的常用提示詞？") == QMessageBox.StandardButton.Yes:
            self.lib.delete_prompt(self.presets.currentText())
            self.reload_prompts()

    def use_prompt(self):
        if self.presets.currentIndex() > 0:
            self.prompt.setPlainText(self.saved[self.presets.currentText()])

    def filter_history(self):
        term = self.search.text().strip().casefold()
        for i in range(self.history.count()):
            item = self.history.item(i)
            item.setHidden(term not in (item.text() + item.toolTip()).casefold())
        if self.history.currentItem() and self.history.currentItem().isHidden():
            self.history.setCurrentRow(-1)

    def switch_currency(self, index):
        self.available.setValue(0)
        self.available.setPrefix("NT$ " if index else "US$ ")
        self.exchange.setVisible(bool(index))
        self.reset_confirmation()

    def record_confirmation(self, checked):
        self.checked_total = self.lib.total() if checked else None

    def reset_confirmation(self):
        self.confirm.setChecked(False)
        self.update_budget()

    def credit_usd(self):
        if self.personal or not self.currency.currentIndex():
            return self.available.value()
        rate = self.exchange.value()
        return self.available.value() / rate if rate else 0

    def update_budget(self):
        job, count = self.spec(True), len(self.song.chosen()) if self.whole_song else 1
        total = self.lib.total()
        # Keep a margin for input fees and exchange-rate differences.
        required = credit([job] * count)
        cost = f"估計 US$ {job.estimate * count:.3f}  ·  "
        if self.whole_song:
            cost = f"{count} 張，每張約 US$ {job.estimate:.3f}，合計約 US$ {job.estimate * count:.3f}\n"
            self.generate.setText(f"生成 {count} 張圖片…")
        self.generate.setEnabled(count > 0)
        self.cost.setWordWrap(True)
        amount_title = "本次上限" if self.personal else "手動核對餘額"
        self.cost.setText(f"{cost}本月已預留 US$ {total:.3f}\n"
                          f"含緩衝需 US$ {required:.4f}  ·  {amount_title} US$ {self.credit_usd():.3f}")
        self.cost.setStyleSheet(theme.text(
            theme.WARN if min(self.credit_usd(), self.limit.value()-total) < required else theme.OK))
        return required

    def spec(self, check=False):
        return Job(
            ("studio", "vertex", "studio")[self.provider.currentIndex()],
            "test" if check else self.prompt.toPlainText().strip(),
            self.ratio.currentText(),
            self.size.currentText(),
            int(self.duration.currentText()[0]) if self.video else 0,
            () if self.video else tuple(self.refs.paths),
        )

    def refresh(self):
        personal, song, video = self.personal, self.whole_song, self.video
        self.key_panel.setVisible(personal)
        self.currency.setVisible(not personal)
        self.exchange.setVisible(not personal and self.currency.currentIndex() == 1)
        self.note.setVisible(not personal)
        self.amount_label.setText("本次上限" if personal else "可用抵免額")
        self.confirm.setText("我同意使用這把金鑰生成，費用由金鑰所屬專案負擔" if personal else "已確認付費帳戶、模型抵免資格及餘額")
        self.confirm.setVisible(not song)  # A whole song asks once, with the number of pictures and the total.
        if self.last_source != self.provider.currentIndex():
            self.last_source = self.provider.currentIndex()
            self.currency.setCurrentIndex(0)
            self.available.setValue(0)
            self.key_input.setText("")
            if personal:
                self.restore_key()
        if song != self.song_shown:
            self.song_shown = song
            shown = self.prompt.toPlainText()
            self.prompt.setPlainText(self.other_text)
            self.other_text = shown
            if song:
                self.song.load()
        self.style_caption.setVisible(song)
        self.prompt.setPlaceholderText(
            "所有圖片共用的畫風，例如「水彩手繪，藍紫色調，畫面裡沒有文字」" if song
            else "自訂提示詞，例如「雨夜的台北街頭，霓虹燈映在水面，電影感，無文字」"
        )
        self.history_side.setVisible(not song)
        self.song.setVisible(song)
        for column, stretch in enumerate((2, 0, 3) if song else (3, 2, 0)):
            self.columns.setStretch(column, stretch)
        self.refs.setVisible(not video)
        self.duration.setVisible(video)
        self.size.setVisible(not video)
        if video and self.ratio.currentIndex() == 2:
            self.ratio.setCurrentIndex(0)
        self.ratio.model().item(2).setEnabled(not video)
        self.confirm.setChecked(False)
        self.hint = (
            "影片使用 720p，送出前會再次確認費用。" if video
            else "每句歌詞生成一張，檔名就是歌詞。只傳送上面的文字、參考圖與輸出設定。" if song
            else "預設生成一張圖片。只傳送提示詞、參考圖與輸出設定，不使用 Flow。"
        )
        self.status.setText(self.hint)
        self.generate.setText("生成影片…" if video else "生成圖片")
        j = self.spec(True)
        if personal:
            self.checked_profile = (PERSONAL_PROJECT, PERSONAL_PROJECT)
            self.info.setText(f"{j.model}  ·  依個人專案計費，可能自費。上限只檢查估價，不保證抵免。")
            self.update_budget()
            return
        try:
            cfg = profile()
            self.checked_profile = (cfg["account"], cfg[j.provider])
            self.info.setText(
                f"{j.model}  ·  {cfg[j.provider]}\n計費帳戶末碼 {cfg['account'][-6:]}  ·  估價單位 USD"
            )
        except Problem as exc:
            self.checked_profile = None
            self.info.setText(str(exc))
        self.update_budget()

    def load_history(self):
        self.history.clear()
        self.rows = self.lib.recent()
        self.history.setVisible(bool(self.rows))
        self.empty.setVisible(not self.rows)
        self.update_actions(-1)
        for r in self.rows:
            job = self.lib.job(r)
            source = "個人金鑰" if r["project"] == PERSONAL_PROJECT else job.provider
            item = QListWidgetItem(
                f"{r['created'][:16].replace('T',' ')}  ·  {source}  ·  {r['status']}\n"
                f"{'影片' if job.seconds else '圖片'}  ${(0 if r['status'] in UNBILLED else r['estimate']):.3f}   {(job.name or job.prompt)[:24]}"
            )
            item.setToolTip(job.prompt)
            self.history.addItem(item)
        self.filter_history()

    def update_actions(self, index):
        self.use_btn.setEnabled(index >= 0)
        path = self.rows[index]["path"] if index >= 0 else ""
        self.add_btn.setEnabled(bool(path))
        self.ref_btn.setEnabled(path.lower().endswith(IMAGES))
        self.resume_btn.setEnabled(index >= 0 and bool(self.rows[index]["operation"]))

    def selected(self):
        i = self.history.currentRow()
        if i >= 0:
            return self.rows[i]
        self.status.setText("請先選擇紀錄")

    def reuse(self):
        r = self.selected()
        if r:
            j = self.lib.job(r)
            self.provider.setCurrentIndex(2 if r["project"] == PERSONAL_PROJECT else int(j.provider == "vertex"))
            self.kind.setCurrentIndex(int(bool(j.seconds)))
            self.ratio.setCurrentText(j.ratio)
            self.size.setCurrentText(j.size)
            self.duration.setCurrentIndex(max(0, (j.seconds - 4) // 2))
            self.prompt.setPlainText(j.prompt)
            self.refs.set_paths(j.refs)
            self.refresh()
            if len(self.refs.paths) < len(j.refs):
                self.status.setText("有參考圖已經不在原來的位置，請重新加入。")

    def restore(self):
        r = self.selected()
        if r:
            if Path(r["path"]).is_file():
                self.shelf.import_paths([r["path"]])
                self.status.setText("已加入素材庫")
            else:
                self.status.setText("找不到已完成的檔案")

    def use_as_reference(self):
        self.refs.add([self.selected()["path"]])
        self.status.setText("已加入參考圖。整首歌生圖時，每張都會照著它的人物和畫風。" if self.selected()["path"] in self.refs.paths
                            else f"無法加入。檔案可能已移走，或參考圖已滿 {MAX_REFS} 張。")

    def resume(self):
        r = self.selected()
        if r and r["operation"]:
            self.reuse()
            self.start(resume=r["id"])
        elif r:
            self.status.setText("此筆紀錄沒有待查影片")

    def approved(self, song):
        """The budget must cover it, and a video or a whole song asks once more before any money is spent."""
        required, total = self.update_budget(), self.lib.total()
        if self.checked_profile is None:
            raise Problem(self.info.text())
        if song:
            self.checked_total = total
        elif not self.confirm.isChecked():
            raise Problem("請先勾選費用確認。")
        elif self.checked_total != total:
            raise Problem("本月費用有變動，請核對後重新勾選費用確認。")
        if required > self.credit_usd():
            raise Problem(f"這次含緩衝需 US$ {required:.4f}，請填寫足夠的「{self.amount_label.text()}」"
                          + ("和匯率。" if self.exchange.isVisibleTo(self) else "。"))
        if round(total + required, 4) > self.limit.value():
            raise Problem(f"本月已預留 US$ {total:.3f}，加上這次 US$ {required:.4f} 會超過「本機月預算」。")
        job, count = self.spec(True), len(self.song.chosen())
        if song:
            title = "確認整首歌的費用"
            question = (f"生成 {count} 張圖片，合計約 US$ {job.estimate * count:.2f}，實際費用隨模型思考的多寡增減。\n"
                        + ("費用由這把金鑰所屬的專案負擔。" if self.personal
                           else f"費用由末碼 {self.checked_profile[0][-6:]} 的計費帳戶負擔，請先核對抵免額。")
                        + "\n中途可以停止，還沒送出的不計費。確定開始？")
        elif job.seconds:
            title = "確認影片費用"
            question = f"生成 {job.seconds} 秒影片，輸出估計 US${job.estimate:.3f}。送出後可能計費，確定繼續？"
        else:
            return True
        return QMessageBox.question(
            self, title, question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def start(self, check=False, resume=None):
        if self.worker:
            return
        song = self.whole_song and not check and not resume
        try:
            jobs = self.song.jobs(self.spec(True), self.prompt.toPlainText()) if song else [self.spec(check)]
            personal_key = validate_personal_key(self.key_input.text()) if self.personal else None
            if personal_key and any(personal_key in job.prompt or personal_key in job.name for job in jobs):
                raise Problem("請勿將金鑰放進提示詞。")
            if not check and not resume:
                if not self.approved(song):
                    return
                self.settings.setValue("limit", self.limit.value())
            args = dict(
                limit=self.limit.value(),
                available=self.credit_usd(),
                confirmed=song or self.confirm.isChecked(),
                expected_profile=self.checked_profile,
                personal_key=personal_key,
                expected_total=self.checked_total,
            )
            if song:
                self.settings.setValue("song_style", self.prompt.toPlainText())
                self.sent = self.song.chosen()
                self.tally = {}
                for row in self.sent:
                    self.song.mark(row, "等待中")
            else:
                args["resume"] = resume
            self.worker = Worker(self, jobs, args, check, song)
            self.set_busy(True)
            self.status.setText(
                "正在核對計費專案與模型…"
                if check or song
                else "正在處理，影片可能需要數分鐘，請勿重複送出。"
            )
            self.worker.progress.connect(self.progress)
            self.worker.finished.connect(self.finish)
            self.worker.start()
        except Problem as exc:
            self.complain(exc)

    def set_busy(self, on):
        for widget in (self.form_side, self.history_side, self.check_btn, self.generate):
            widget.setEnabled(not on)
        self.song.lock(on)
        self.stop_btn.setVisible(on and self.worker.song)
        self.stop_btn.setEnabled(True)

    def stop(self):
        self.worker.stopped = True
        self.stop_btn.setEnabled(False)
        self.status.setText("正在停止，等已送出的圖片收完…")

    def progress(self, n, status, detail):
        self.song.mark(self.sent[n], status, detail)
        if status == "處理中":
            return
        self.tally[n] = (status, detail)
        if status == "完成":
            self.shelf.import_paths([detail])
        if not self.worker.stopped:
            self.status.setText(f"已處理 {len(self.tally)} / {len(self.sent)} 張，完成的會直接加入素材庫。")

    def song_result(self, w, spent):
        """What to tell after a whole song, and what is left to do."""
        missed = [detail for status, detail in self.tally.values() if status != "完成"]
        done, unsent = len(self.tally) - len(missed), len(self.sent) - len(self.tally)
        for n, row in enumerate(self.sent):
            if n not in self.tally:
                self.song.mark(row, "沒有送出")
        said = [w.error] if w.error else []
        if done:
            said.append(f"完成 {done} 張，費用約 US$ {spent:.2f}，已加入素材庫。")
        if missed:
            said.append(f"{len(missed)} 張失敗，最後一次的原因：{missed[-1]}。")
        if unsent and not w.error:
            said.append(("已停止，" if w.stopped else f"連續失敗 {GIVE_UP} 張，先停下來，") + f"{unsent} 張沒有送出、不計費。")
        if missed or unsent:
            said.append("沒完成的還勾選著，可以再按一次生成。")
        else:
            said.append(("關閉視窗後" if self.song.timed else "歌詞完成對時後")
                        + "，按時間軸上方的「依歌詞檔名排片」就會放到對應的句子。")
        return "".join(said)

    def finish(self):
        w = self.worker
        self.set_busy(False)
        self.worker = None
        if w.path:
            self.shelf.import_paths([w.path])
        spent = self.lib.total() - self.checked_total if w.song else 0
        if w.song:  # What is left covers the lines that failed, so they can be tried again at once.
            rate = self.exchange.value() if self.exchange.isVisibleTo(self) else 1
            self.available.setValue(self.available.value() - spent * rate)
        elif not w.check:
            self.available.setValue(0)
        self.load_history()
        self.refresh()
        self.status.setText(
            self.song_result(w, spent) if w.song
            else w.error
            or (
                "已加入素材庫，可預覽並拖至時間軸。"
                if w.path
                else "金鑰可查詢模型，尚未生成或確認付費資格。" if self.personal
                else "專案計費與模型查詢成功。仍需另行核對抵免額。"
            )
        )
        w.deleteLater()

    def done(self, result):
        if self.worker:
            if self.worker.song:
                self.status.setText("還在生成圖片。要提早結束，請先按「停止」。")
            return
        self.key_input.setText("")
        self.lib.db.close()
        super().done(result)

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
            self.done(0)
        else:
            super().closeEvent(event)
