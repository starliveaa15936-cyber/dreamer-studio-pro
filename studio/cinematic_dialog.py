"""Modeless, non-blocking folder batch UI for the local song renderer."""

import json
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
)

from core.cinematic.jobs import STYLES, look_key, scan
from core.cinematic.palette import COLOURS
from core.cinematic.weather import WEATHER
from studio.workspace import hint
from ui_tools import tool_layout
from ui_widgets import PlainComboBox, ToggleSwitch


class CinemaDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dreamer Studio Pro  •  無聲前奏動畫")
        self.resize(700, 640)
        self.setMinimumWidth(560)
        self.setAcceptDrops(True)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        v = tool_layout(self, "前奏", "整批製作無聲前奏動畫")
        v.addWidget(hint("每首歌一個資料夾，放入音檔、同名歌詞及圖片。可直接拖入單曲或整批資料夾。"))
        line = QHBoxLayout()
        v.addLayout(line)
        self.path = QLineEdit()
        self.path.setAcceptDrops(False)
        self.path.setPlaceholderText("例如  歌名.mp3  ＋  歌名.lrc  ＋  圖片／01.jpeg…")
        line.addWidget(self.path, 1)
        self.browse = QPushButton("選擇資料夾")
        line.addWidget(self.browse)
        self.browse.clicked.connect(self.choose)
        row_gap = QHBoxLayout()
        self.style_box = PlainComboBox()
        self.style_box.setAccessibleName("前奏動畫風格")
        for key, label in STYLES.items():
            self.style_box.addItem(label, key)
        self.style_box.setMinimumWidth(210)
        row_gap.addWidget(self.style_box)
        row_gap.addWidget(QLabel("動畫在首句歌詞前結束，預留"))
        self.gap = QDoubleSpinBox()
        self.gap.setRange(0.0, 60.0)
        self.gap.setSingleStep(0.25)
        self.gap.setValue(1.0)
        self.gap.setSuffix(" 秒")
        row_gap.addWidget(self.gap)
        row_gap.addStretch()
        v.addLayout(row_gap)
        row_look = QHBoxLayout()
        self.colour_box, self.weather_box = PlainComboBox(), PlainComboBox()
        for box, title, choices in ((self.colour_box, "配色", COLOURS), (self.weather_box, "天氣效果", WEATHER)):
            box.setAccessibleName("前奏" + title)
            box.setMinimumWidth(150)
            for key, label in choices.items():
                box.addItem(label, key)
            row_look.addWidget(QLabel(title))
            row_look.addWidget(box)
        row_look.addStretch()
        v.addLayout(row_look)
        v.addWidget(hint("只輸出無聲動畫。要套用到原本 MV，請在主視窗左側「元素」開啟「電影前奏」。"))
        self.watch = ToggleSwitch("持續監看此資料夾，素材穩定 15 秒後自動製作")
        v.addWidget(self.watch)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setAcceptDrops(False)
        self.log.setMaximumBlockCount(200)
        self.log.setPlaceholderText(
            "支援 LRC、SRT 及 TXT。純文字歌詞會呼叫 Whisper small，首次可能要下載模型。\n\n每首歌的「前奏動畫輸出」內會有無聲 MP4 和製作紀錄。\n相同素材和模式會略過，更新素材會保留上一版。"
        )
        v.addWidget(self.log, 1)
        self.status = QLabel("1920 × 1080   /   30 fps")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        v.addWidget(self.progress)
        row = QHBoxLayout()
        v.addLayout(row)
        self.open = QPushButton("開啟輸出")
        self.open.setEnabled(False)
        row.addWidget(self.open)
        self.open.clicked.connect(self.open_output)
        row.addStretch()
        self.stop = QPushButton("停止排隊")
        self.stop.setEnabled(False)
        row.addWidget(self.stop)
        self.stop.clicked.connect(self.stop_queue)
        self.go = QPushButton("輸出無聲前奏")
        self.go.setProperty("variant", "primary")
        row.addWidget(self.go)
        self.go.clicked.connect(self.start)
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.poll)
        self.proc = None
        self.running = False
        self.queue = []
        self.last = None
        self.seen = {}
        self.attempted = set()

    def choose(self):
        value = QFileDialog.getExistingDirectory(
            self, "選擇歌曲資料夾", self.path.text()
        )
        if value:
            self.path.setText(value)

    def dragEnterEvent(self, event):
        if (
            not self.running
            and event.mimeData().hasUrls()
            and Path(event.mimeData().urls()[0].toLocalFile()).is_dir()
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.running:
            self.path.setText(event.mimeData().urls()[0].toLocalFile())
            event.acceptProposedAction()

    def open_output(self):
        if self.last:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.last)))

    def busy(self, on):
        self.running = on
        for widget in [self.path, self.go, self.gap, self.style_box, self.colour_box, self.weather_box, self.watch, self.browse]:
            widget.setEnabled(not on)
        self.stop.setEnabled(on)

    def start(self):
        if self.running:
            return
        s = self.path.text().strip().strip('"')
        if not s or not Path(s).is_dir():
            self.log.appendPlainText("請選擇有效的素材資料夾。")
            return
        self.root = Path(s)
        self.key = f"{self.gap.value():.2f}"
        look = look_key(self.colour_box.currentData(), self.weather_box.currentData())
        if look or self.style_box.currentData() != "classic":
            self.key = self.style_box.currentData() + look + ":" + self.key
        self.busy(True)
        self.log.clear()
        self.last = None
        self.open.setEnabled(False)
        self.attempted.clear()
        self.seen.clear()
        self.previous = None
        self.progress.setValue(0)
        self.failures = 0
        if self.watch.isChecked():
            self.timer.start()
            self.status.setText("監看中，素材穩定 15 秒後會自動開始。")
        self.poll()

    def poll(self):
        if self.proc or self.queue:
            return
        try:
            jobs, issues = scan(self.root)
            messages = list(issues)
            now = time.monotonic()
            for j in jobs:
                sig = j.fingerprint(self.key)
                if j.done(self.key):
                    if self.last is None:
                        self.last = j.destination(self.key, sig)
                    self.open.setEnabled(True)
                    messages.append(f"{j.name}  •  已完成，略過")
                    continue
                if sig in self.attempted:
                    continue
                if self.timer.isActive() and now - self.seen.setdefault(sig, now) < 15:
                    messages.append(
                        f"{j.name}  •  {len(j.images)} 張，等待檔案複製完成"
                    )
                    continue
                self.queue.append((j, sig))
                messages.append(
                    f"{j.name}  •  {len(j.images)} 張  •  {j.lyrics.name}  •  排隊中"
                )
            if messages != self.previous:
                for line in messages:
                    self.log.appendPlainText(line)
                self.previous = messages
        except (OSError, ValueError) as e:
            self.log.appendPlainText(str(e))
            if not isinstance(e, OSError):
                self.timer.stop()
            self.failures += 1
        self.advance()

    def advance(self):
        if not self.queue:
            if self.timer.isActive():
                self.status.setText("監看中，請保持此視窗開啟。")
                return
            self.busy(False)
            self.status.setText(
                "排程結束，請查看上方紀錄。"
                if not self.failures
                else f"{self.failures} 項失敗，請查看上方紀錄。"
            )
            return
        self.job, sig = self.queue.pop(0)
        self.attempted.add(sig)
        self.current = self.job.destination(self.key, sig)
        self.status.setText("準備製作 " + self.job.name)
        self.progress.setValue(0)
        p = self.proc = QProcess(self)
        self.buf = b""
        self.detail = ""
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        p.setProcessEnvironment(env)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        p.readyReadStandardOutput.connect(self.read_progress)
        p.finished.connect(self.finished_job)
        p.errorOccurred.connect(self.error)
        args = (
            []
            if getattr(sys, "frozen", False)
            else [str(Path(__file__).resolve().parents[1] / "app.py")]
        )
        p.start(
            sys.executable, args + ["--cine-worker", str(self.job.audio), self.key, sig]
        )

    def error(self, code):
        if code == QProcess.ProcessError.FailedToStart:
            self.detail = self.proc.errorString()
            self.finished_job(1)

    def read_progress(self, flush=False):
        if self.proc is not None:
            self.buf += bytes(self.proc.readAllStandardOutput())
        if flush:
            lines = self.buf.split(b"\n")
            self.buf = b""
        else:
            *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            s = line.decode("utf-8", "replace").strip()
            if s.startswith("CINE "):
                try:
                    d = json.loads(s[5:])
                except ValueError:
                    continue
                self.detail = d["message"]
                if "推薦準備" in self.detail:
                    self.log.appendPlainText(self.job.name + "  •  " + self.detail)
                self.progress.setValue(d["percent"])
                self.status.setText(self.job.name + "   •   " + self.detail[:85])
            elif s:
                self.detail = s[-300:]

    def finished_job(self, code, *_):
        self.read_progress(flush=True)
        self.proc.deleteLater()
        self.proc = None
        if code == 0 and not self.current.is_dir():
            self.log.appendPlainText(self.job.name + "  •  " + self.detail)
        elif code == 0 and self.current.is_dir():
            self.last = self.current
            self.open.setEnabled(True)
            self.log.appendPlainText("完成  " + str(self.last))
        else:
            self.failures += 1
            self.log.appendPlainText("未完成  " + self.job.name + "  " + self.detail)
        self.advance()

    def stop_queue(self):
        self.timer.stop()
        self.queue.clear()
        if self.proc:
            self.log.appendPlainText("已停止監看和排隊，正在製作的歌曲會先完成。")
            self.stop.setEnabled(False)
        else:
            self.busy(False)
            self.status.setText("已停止監看")

    def reject(self):
        if self.proc:
            self.log.appendPlainText("正在輸出，請先最小化視窗，完成後再關閉。")
            return
        self.stop_queue()
        super().reject()


def show_dialog(parent):
    if not hasattr(parent, "cinema_dialog"):
        parent.cinema_dialog = CinemaDialog(parent)
    dlg = parent.cinema_dialog
    dlg.showNormal()
    dlg.raise_()
    dlg.activateWindow()


def standalone(root):
    from ui_widgets import STUDIO_QSS
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyleSheet(STUDIO_QSS)
    dlg = CinemaDialog()
    dlg.show()
    if root:
        dlg.path.setText(root)
        dlg.watch.setChecked(True)
        dlg.start()
    return app.exec()
