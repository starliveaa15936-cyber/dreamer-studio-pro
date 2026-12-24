import json
from pathlib import Path
import ui_theme as theme
from ui_tools import tool_layout
from PyQt6.QtCore import QThread, Qt, QSettings
from PyQt6.QtWidgets import (
    QDialog, QInputDialog, QLineEdit,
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
    QWidget,
    QFormLayout,
    QListWidgetItem,
)
from core.gen_media import (Job, Library, Problem, profile, connect, connect_personal,
                            validate_personal_key, PERSONAL_PROJECT)
from core.config import save_gemini_api_key_secret, load_gemini_api_key_secret


class Worker(QThread):
    def __init__(self, parent, job, check, args):
        super().__init__(parent)
        self.job, self.check, self.args = job, check, args
        self.error = self.path = ""

    def run(self):
        try:
            if self.check:
                if self.args["personal_key"] is not None:
                    connect_personal(self.job, self.args["personal_key"])
                else:
                    connect(self.job, profile())
            else:
                lib = Library()
                try:
                    self.path = lib.run(self.job, **self.args)
                finally:
                    lib.db.close()
        except Problem as exc:
            self.error = str(exc)
        except Exception:
            self.error = "操作失敗，請檢查登入、網路、檔案及帳單。未自動重送。"
        finally:
            self.args.pop("personal_key", None)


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
        self.resize(940, 720)
        outer = tool_layout(self, "素材", "Gen AI 生成圖片與影片")
        self.controls = QWidget()
        outer.addWidget(self.controls)
        columns = QHBoxLayout(self.controls)
        left, right = QVBoxLayout(), QVBoxLayout()
        columns.addLayout(left, 3)
        columns.addLayout(right, 2)
        form = QFormLayout()
        left.addLayout(form)

        def pick(options):
            box = QComboBox()
            box.addItems(options)
            return box

        self.kind = pick(["圖片", "影片  ·  較高費用"])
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
        self.prompt = QPlainTextEdit()
        self.prompt.setMinimumHeight(78)
        self.prompt.setPlaceholderText(
            "自訂提示詞，例如「雨夜的台北街頭，霓虹燈映在水面，電影感，無文字」"
        )
        left.addWidget(self.prompt, 1)
        self.cost = QLabel()
        left.addWidget(self.cost)
        amounts = QHBoxLayout()
        self.limit, self.available = QDoubleSpinBox(), QDoubleSpinBox()
        for label, spin in (("本機月預算", self.limit), ("可用抵免額", self.available)):
            spin.setDecimals(3)
            spin.setRange(0, 9999)
            spin.setPrefix("US$ ")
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
        note = QLabel(
            f'請先核對 <a style="color:{theme.ACCENT}" href="https://console.cloud.google.com/billing">Cloud 抵免額</a> 與 <a style="color:{theme.ACCENT}" href="https://aistudio.google.com/spend">AI Studio 計費</a>。僅估算媒體輸出，另有輸入等費用。Google 決定實際抵扣，可能產生自費。'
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

        actions = QHBoxLayout()
        left.addLayout(actions)
        button(actions, "測試連線", lambda: self.start(check=True))
        self.generate = button(actions, "生成圖片", lambda: self.start())
        right.addWidget(QLabel("本機生成紀錄  ·  最近 100 筆"))
        self.generate.setProperty("variant", "primary")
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
        self.resume_btn = button(right, "續查 Vertex 影片", self.resume)
        self.history.currentRowChanged.connect(self.update_actions)
        self.status = QLabel("預設生成一張圖片。只傳送提示詞與輸出設定，不使用 Flow。")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        for box in (self.kind, self.provider, self.size, self.duration, self.ratio):
            box.currentIndexChanged.connect(self.refresh)
        self.load_history()
        self.refresh()
        if self.personal:
            self.restore_key()

    @property
    def personal(self):
        return self.provider.currentIndex() == 2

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
            self.status.setText(str(exc))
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
        cost = self.spec(True).estimate
        total = self.lib.total()
        # Keep a margin for input fees and exchange-rate differences.
        required = self.spec(True).required_credit
        self.cost.setWordWrap(True)
        amount_title = "本次上限" if self.personal else "手動核對餘額"
        self.cost.setText(f"輸出估計 US$ {cost:.3f}  ·  本月已預留 US$ {total:.3f}\n"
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
            int(self.duration.currentText()[0]) if self.kind.currentIndex() else 0,
        )

    def refresh(self):
        personal = self.personal
        self.key_panel.setVisible(personal)
        self.currency.setVisible(not personal)
        self.exchange.setVisible(not personal and self.currency.currentIndex() == 1)
        self.note.setVisible(not personal)
        self.amount_label.setText("本次上限" if personal else "可用抵免額")
        self.confirm.setText("我同意使用這把金鑰生成，費用由金鑰所屬專案負擔" if personal else "已確認付費帳戶、模型抵免資格及餘額")
        if self.last_source != self.provider.currentIndex():
            self.last_source = self.provider.currentIndex()
            self.currency.setCurrentIndex(0)
            self.available.setValue(0)
            self.key_input.setText("")
            if personal:
                self.restore_key()
        video = bool(self.kind.currentIndex())
        self.duration.setVisible(video)
        self.size.setVisible(not video)
        if video and self.ratio.currentIndex() == 2:
            self.ratio.setCurrentIndex(0)
        self.ratio.model().item(2).setEnabled(not video)
        self.confirm.setChecked(False)
        self.status.setText(
            "影片使用 720p，送出前會再次確認費用。"
            if video
            else "預設生成一張圖片。僅傳送提示詞及設定，不使用 Flow。"
        )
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
            job = Job(**json.loads(r["spec"]))
            source = "個人金鑰" if r["project"] == PERSONAL_PROJECT else job.provider
            item = QListWidgetItem(
                f"{r['created'][:16].replace('T',' ')}  ·  {source}  ·  {r['status']}\n"
                f"{'影片' if job.seconds else '圖片'}  ${(0 if r['status']=='付款遭拒' else r['estimate']):.3f}   {job.prompt[:24]}"
            )
            item.setToolTip(job.prompt)
            self.history.addItem(item)
        self.filter_history()

    def update_actions(self, index):
        self.use_btn.setEnabled(index >= 0)
        self.add_btn.setEnabled(index >= 0 and bool(self.rows[index]["path"]))
        self.resume_btn.setEnabled(index >= 0 and bool(self.rows[index]["operation"]))

    def selected(self):
        i = self.history.currentRow()
        if i >= 0:
            return self.rows[i]
        self.status.setText("請先選擇紀錄")

    def reuse(self):
        r = self.selected()
        if r:
            j = Job(**json.loads(r["spec"]))
            self.provider.setCurrentIndex(2 if r["project"] == PERSONAL_PROJECT else int(j.provider == "vertex"))
            self.kind.setCurrentIndex(int(bool(j.seconds)))
            self.ratio.setCurrentText(j.ratio)
            self.size.setCurrentText(j.size)
            self.duration.setCurrentIndex(max(0, (j.seconds - 4) // 2))
            self.prompt.setPlainText(j.prompt)
            self.refresh()

    def restore(self):
        r = self.selected()
        if r:
            if Path(r["path"]).is_file():
                self.shelf.import_paths([r["path"]])
                self.status.setText("已加入素材庫")
            else:
                self.status.setText("找不到已完成的檔案")

    def resume(self):
        r = self.selected()
        if r and r["operation"]:
            self.reuse()
            self.start(resume=r["id"])
        elif r:
            self.status.setText("此筆紀錄沒有待查影片")

    def start(self, check=False, resume=None):
        if self.worker:
            return
        try:
            j = self.spec(check)
            personal_key = validate_personal_key(self.key_input.text()) if self.personal else None
            if personal_key and personal_key in j.prompt:
                raise Problem("請勿將金鑰放進提示詞。")
            if not check and not resume:
                if (
                    not self.confirm.isChecked()
                    or self.checked_profile is None
                    or self.checked_total != self.lib.total()
                    or self.update_budget() > self.credit_usd()
                    or round(self.lib.total() + self.update_budget(), 4) > self.limit.value()
                ):
                    if self.personal:
                        raise Problem("請填寫足夠的本次上限、核對月預算並勾選同意計費。")
                    raise Problem("請核對抵免資格、匯率、餘額與本機月預算，需保留 10% 加 US$0.001 緩衝")
                if (
                    j.seconds
                    and QMessageBox.question(
                        self,
                        "確認影片費用",
                        f"生成 {j.seconds} 秒影片，輸出估計 US${j.estimate:.3f}。送出後可能計費，確定繼續？",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    != QMessageBox.StandardButton.Yes
                ):
                    return
                self.settings.setValue("limit", self.limit.value())
            self.worker = Worker(
                self,
                j,
                check,
                dict(
                    limit=self.limit.value(),
                    available=self.credit_usd(),
                    confirmed=self.confirm.isChecked(),
                    expected_profile=self.checked_profile,
                    personal_key=personal_key,
                    expected_total=self.checked_total,
                    resume=resume,
                ),
            )
            self.controls.setEnabled(False)
            self.status.setText(
                "正在核對計費專案與模型…"
                if check
                else "正在處理，影片可能需要數分鐘，請勿重複送出。"
            )
            self.worker.finished.connect(self.finish)
            self.worker.start()
        except Problem as exc:
            self.status.setText(str(exc))

    def finish(self):
        w = self.worker
        self.worker = None
        self.controls.setEnabled(True)
        if w.path:
            self.shelf.import_paths([w.path])
        if not w.check:
            self.available.setValue(0)
        self.load_history()
        self.refresh()
        self.status.setText(
            w.error
            or (
                "已加入素材庫，可預覽並拖至時間軸。"
                if w.path
                else "金鑰可查詢模型，尚未生成或確認付費資格。" if self.personal
                else "專案計費與模型查詢成功。仍需另行核對抵免額。"
            )
        )
        w.deleteLater()

    def done(self, result):
        if not self.worker:
            self.key_input.setText("")
            self.lib.db.close()
            super().done(result)

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
        else:
            super().closeEvent(event)
