# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 長合輯視窗 (CompilationDialog, CompilationMixin)

從 ☰ 開啟的獨立視窗：
  - 匯入多支已製作完成的 MV（支援多選或直接拖放）
  - 調整曲目順序（上移／下移／隨機排序／雙擊修改歌名）
  - 即時檢查規格相容性與預覽 YouTube 時間軸歌單章節（一鍵複製）
  - 一鍵合成長合輯 MP4 + YouTube 章節 .txt + 合併 .srt 字幕
"""

from __future__ import annotations

import os
import random
import threading
from typing import Dict, List

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QTextEdit,
    QVBoxLayout,
)

import ui_theme as theme
from core.compilation import (
    COMPILATION_MODE_LABELS,
    VIDEO_EXTS,
    build_compilation_chapters,
    can_stream_copy,
    format_chapter_timestamp,
    format_compilation_chapters_text,
    probe_compilation_clip,
    render_compilation_video,
)
from studio.workspace import field_row, line, stacked
from ui_tools import tool_layout
from ui_widgets import PlainComboBox, ToggleSwitch


class _CompilationDropListWidget(QListWidget):
    """支援從檔案總管直接拖放多支 MV 影片的曲目清單。"""

    filesDropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DragDropMode.DropOnly)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            paths = []
            for url in event.mimeData().urls():
                p = url.toLocalFile()
                if p and os.path.isfile(p) and p.lower().endswith(VIDEO_EXTS):
                    paths.append(p)
            if paths:
                self.filesDropped.emit(paths)
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class CompilationDialog(QDialog):
    """Built when first opened and kept, so the list of songs is still there when it is opened again."""

    def __init__(self, studio):
        super().__init__(studio)
        self.studio = w = studio
        self.setWindowTitle("長合輯")
        self.resize(960, 660)
        lay = tool_layout(self, "長合輯", "把做好的 MV 接成一支長影片")
        lay.setSpacing(12)

        w.ent_comp_title = QLineEdit("精選長合輯")
        w.ent_comp_title.setPlaceholderText("輸入合輯名稱（將作為輸出檔名與歌單標題）")
        w.ent_comp_title.textChanged.connect(lambda: w._refresh_compilation_ui())
        lay.addWidget(field_row("合輯標題", w.ent_comp_title))

        # ---- songs
        songs = QVBoxLayout()
        songs.setSpacing(8)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        add = self._button("匯入 MV", w._comp_add_videos_dialog, "可一次選多支，也可以直接把影片拖進清單")
        add.setProperty("variant", "strong")
        up = theme.icon_only(self._button("", lambda: w._comp_move_selected(-1)), "up", "將選取曲目上移")
        down = theme.icon_only(self._button("", lambda: w._comp_move_selected(1)), "down", "將選取曲目下移")
        for b in (up, down):
            b.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        for b in (add, up, down, self._button("隨機", w._comp_shuffle_tracks, "隨機打亂曲目順序")):
            tools.addWidget(b)
        tools.addStretch()
        tools.addWidget(self._button("移除", w._comp_remove_selected, "移除選取的曲目，不會刪除影片檔"))
        tools.addWidget(self._button("清空", w._comp_clear_all, "清空清單，不會刪除影片檔"))
        songs.addLayout(tools)
        w.lst_comp_tracks = _CompilationDropListWidget()
        w.lst_comp_tracks.setMinimumSize(360, 180)
        w.lst_comp_tracks.filesDropped.connect(w._comp_add_video_paths)
        w.lst_comp_tracks.itemDoubleClicked.connect(w._comp_rename_item)
        songs.addWidget(w.lst_comp_tracks, 1)
        w.lbl_comp_summary = QLabel()
        w.lbl_comp_summary.setWordWrap(True)
        songs.addWidget(w.lbl_comp_summary)
        w.lbl_comp_compat = QLabel("")
        w.lbl_comp_compat.setWordWrap(True)
        w.lbl_comp_compat.hide()
        songs.addWidget(w.lbl_comp_compat)

        # ---- how they are joined
        options = QVBoxLayout()
        options.setSpacing(12)
        w.cb_comp_mode = PlainComboBox()
        for key in ("stream_copy", "fade_black", "crossfade"):
            w.cb_comp_mode.addItem(COMPILATION_MODE_LABELS[key], key)
        w.cb_comp_mode.currentIndexChanged.connect(lambda: w._on_comp_mode_changed())
        w.sl_comp_trans = QSlider(Qt.Orientation.Horizontal)
        w.sl_comp_trans.setRange(5, 30)  # 0.5s ~ 3.0s
        w.sl_comp_trans.setValue(10)
        w.sl_comp_trans.valueChanged.connect(w._on_comp_trans_changed)
        w.lbl_comp_trans = QLabel("1.0s")
        w.cb_comp_loop = PlainComboBox()
        w.cb_comp_loop.addItem("1 輪（不循環）", 1)
        for n in range(2, 6):
            w.cb_comp_loop.addItem(f"{n} 輪（循環 {n - 1} 次）", n)
        w.cb_comp_loop.currentIndexChanged.connect(lambda: w._refresh_compilation_ui())
        for cb in (w.cb_comp_mode, w.cb_comp_loop):
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(16)
        w.sw_comp_loudnorm = ToggleSwitch("統一各首音量")
        w.sw_comp_loudnorm.setToolTip("調整至 -14 LUFS，需要重新編碼")
        w.sw_comp_loudnorm.toggled.connect(lambda: w._refresh_compilation_ui())
        w.sw_comp_gpu = ToggleSwitch("GPU 加速")
        w.sw_comp_gpu.setToolTip("需要重新編碼時使用 NVIDIA NVENC")
        w.sw_comp_gpu.setChecked(w.sw_gpu.isChecked())
        for widget in (stacked("銜接模式", w.cb_comp_mode), stacked("轉場秒數", w.sl_comp_trans, value=w.lbl_comp_trans),
                       stacked("循環次數", w.cb_comp_loop), line(w.sw_comp_loudnorm, w.sw_comp_gpu)):
            options.addWidget(widget)
        head = QHBoxLayout()
        caption = QLabel("YouTube 章節")
        caption.setObjectName("CardTitle")
        head.addWidget(caption, 1)
        head.addWidget(self._button("複製章節", w._comp_copy_chapters, "複製後貼到 YouTube 說明欄"))
        options.addLayout(head)
        w.txt_comp_chapters = QTextEdit()
        w.txt_comp_chapters.setReadOnly(True)
        w.txt_comp_chapters.setMinimumHeight(88)
        for box in (w.lst_comp_tracks, w.txt_comp_chapters):  # They take the room that is left.
            box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        w.txt_comp_chapters.setPlaceholderText("匯入 MV 後自動產生")
        options.addWidget(w.txt_comp_chapters, 1)
        w.sw_comp_write_chapters = ToggleSwitch("章節另存成 .txt")
        w.sw_comp_write_chapters.setChecked(True)
        options.addWidget(w.sw_comp_write_chapters)

        columns = QHBoxLayout()
        columns.setSpacing(16)
        columns.addLayout(songs, 3)
        columns.addLayout(options, 2)
        lay.addLayout(columns, 1)

        # ---- output
        self.folder = QLineEdit(w.ent_output_dir.text())
        self.folder.setReadOnly(True)
        w.ent_output_dir.textChanged.connect(self.folder.setText)  # The same folder as the export window.
        reveal = theme.icon_only(self._button("", w.open_output_dir), "folder", "開啟輸出資料夾")
        reveal.setFixedSize(theme.ICON_BUTTON, theme.CONTROL_H)
        row = field_row("存到", self.folder)
        row.layout().addWidget(self._button("變更", w.browse_output_dir))
        row.layout().addWidget(reveal)
        lay.addWidget(row)
        w.btn_render_compilation = self._button("開始合成", w.start_compilation_render_thread)
        w.btn_render_compilation.setProperty("variant", "primary")
        lay.addWidget(w.btn_render_compilation)
        # The main window's progress line moves here while this window is open.
        self.progress_slot = QVBoxLayout()
        lay.addLayout(self.progress_slot)
        w._on_comp_mode_changed()

    @staticmethod
    def _button(text, action, tip=""):
        b = QPushButton(text)
        b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        b.setAutoDefault(False)  # Enter in the title must not press one of these.
        b.setToolTip(tip)
        b.clicked.connect(lambda: action())
        return b

    def refresh(self):
        w = self.studio
        busy = w.is_rendering or w.is_aligning
        w.btn_render_compilation.setText("處理中…" if busy else "開始合成")
        w.btn_render_compilation.setEnabled(bool(w.compilation_clips) and not busy)

    def showEvent(self, event):
        super().showEvent(event)
        self.progress_slot.addWidget(self.studio.activity)
        self.studio.activity.show()
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.studio.dock_activity()


class CompilationMixin:
    """主視窗的長合輯視窗與背景合成邏輯。"""

    compilation_dialog = None

    def open_compilation(self):
        if self.compilation_dialog is None:
            self.compilation_clips: List[Dict] = []
            self.compilation_dialog = CompilationDialog(self)
        self.export_dialog.hide()  # Only one window can hold the progress line.
        self.compilation_dialog.show()
        self.compilation_dialog.raise_()
        self.compilation_dialog.activateWindow()

    def _get_comp_mode_key(self) -> str:
        if not hasattr(self, "cb_comp_mode"):
            return "stream_copy"
        return str(self.cb_comp_mode.currentData() or "stream_copy")

    def _get_comp_transition_sec(self) -> float:
        if not hasattr(self, "sl_comp_trans"):
            return 1.0
        return round(self.sl_comp_trans.value() / 10.0, 1)

    def _get_comp_loop_count(self) -> int:
        if not hasattr(self, "cb_comp_loop"):
            return 1
        try:
            return max(1, int(self.cb_comp_loop.currentData() or 1))
        except Exception:
            return 1

    def _on_comp_mode_changed(self):
        mode = self._get_comp_mode_key()
        is_copy = (mode == "stream_copy")
        if hasattr(self, "sl_comp_trans"):
            self.sl_comp_trans.setEnabled(not is_copy)
        if hasattr(self, "lbl_comp_trans"):
            self.lbl_comp_trans.setStyleSheet(theme.text(theme.DISABLED if is_copy else theme.TEXT_2, numbers=True))
        self._refresh_compilation_ui()

    def _on_comp_trans_changed(self, val: int):
        if hasattr(self, "lbl_comp_trans"):
            self.lbl_comp_trans.setText(f"{val / 10.0:.1f}s")
        self._refresh_compilation_ui()

    def _comp_add_videos_dialog(self):
        start_dir = self._get_valid_output_dir(create_if_missing=False) if hasattr(self, "_get_valid_output_dir") else ""
        files, _ = QFileDialog.getOpenFileNames(
            self.compilation_dialog,
            "選擇要加入長合輯的 MV 影片（可多選）",
            start_dir,
            "影片檔案 (*.mp4 *.mov *.mkv *.avi *.webm *.m4v);;所有檔案 (*.*)",
        )
        if files:
            self._comp_add_video_paths(files)

    def _comp_add_video_paths(self, paths: List[str]):
        added = 0
        skipped = 0
        for p in paths:
            if not p or not os.path.isfile(p):
                skipped += 1
                continue
            info = probe_compilation_clip(p)
            if not info.get("has_video") or float(info.get("duration") or 0.0) <= 0.0:
                skipped += 1
                continue
            self.compilation_clips.append(info)
            added += 1

        self._refresh_compilation_ui()
        if added > 0:
            msg = f"已匯入 {added} 支 MV 至長合輯（目前共 {len(self.compilation_clips)} 首）"
            if skipped > 0:
                msg += f"，略過 {skipped} 個無效檔案"
            self._set_status(msg, theme.INFO)
        elif skipped > 0:
            self._set_status("所選檔案無法讀取有效視訊軌", theme.WARN)

    def _comp_move_selected(self, delta: int):
        row = self.lst_comp_tracks.currentRow()
        new_row = row + delta
        if not (0 <= row < len(self.compilation_clips)) or not (0 <= new_row < len(self.compilation_clips)):
            return
        self.compilation_clips[row], self.compilation_clips[new_row] = (
            self.compilation_clips[new_row],
            self.compilation_clips[row],
        )
        self._refresh_compilation_ui(select_row=new_row)

    def _comp_shuffle_tracks(self):
        if len(self.compilation_clips) < 2:
            return
        random.shuffle(self.compilation_clips)
        self._refresh_compilation_ui(select_row=0)
        self._set_status(f"已隨機重排 {len(self.compilation_clips)} 首合輯曲目並更新歌單時間軸", theme.INFO)

    def _comp_remove_selected(self):
        row = self.lst_comp_tracks.currentRow()
        if not (0 <= row < len(self.compilation_clips)):
            return
        removed = self.compilation_clips.pop(row)
        next_sel = min(row, len(self.compilation_clips) - 1)
        self._refresh_compilation_ui(select_row=next_sel)
        self._set_status(f"已從長合輯移除：{removed.get('title', '')}", theme.HINT)

    def _comp_clear_all(self):
        if not self.compilation_clips:
            return
        self.compilation_clips.clear()
        self._refresh_compilation_ui()
        self._set_status("已清空長合輯曲目清單", theme.HINT)

    def _comp_rename_item(self, item: QListWidgetItem):
        row = self.lst_comp_tracks.row(item)
        if not (0 <= row < len(self.compilation_clips)):
            return
        cur_title = str(self.compilation_clips[row].get("title") or "")
        new_title, ok = QInputDialog.getText(
            self.compilation_dialog,
            "修改曲目名稱",
            f"第 {row + 1} 首在 YouTube 章節清單中的顯示歌名：",
            text=cur_title,
        )
        if ok and new_title.strip():
            self.compilation_clips[row]["title"] = new_title.strip()
            self._refresh_compilation_ui(select_row=row)

    def _comp_copy_chapters(self):
        txt = self.txt_comp_chapters.toPlainText().strip()
        if not txt:
            self._set_status("目前尚無歌單章節可複製", theme.WARN)
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        self._set_status("已複製 YouTube 合輯時間軸歌單至剪貼簿！", theme.OK)

    def _refresh_compilation_ui(self, select_row: int = -1):
        if not hasattr(self, "lst_comp_tracks"):
            return
        clips = list(getattr(self, "compilation_clips", None) or ())
        if self.compilation_dialog is not None:
            self.compilation_dialog.refresh()
        mode = self._get_comp_mode_key()
        trans_sec = 0.0 if mode == "stream_copy" else self._get_comp_transition_sec()
        loop_count = self._get_comp_loop_count()
        chapters, total_dur = build_compilation_chapters(
            clips, transition_mode=mode, transition_sec=trans_sec, loop_count=loop_count
        )
        use_hours = total_dur >= 3600.0

        self.lst_comp_tracks.clear()
        for idx, (clip, (st_sec, _)) in enumerate(zip(clips, chapters), start=1):
            dur_str = format_chapter_timestamp(clip.get("duration", 0.0), use_hours=False)
            st_str = format_chapter_timestamp(st_sec, use_hours=use_hours)
            res_str = f"{clip.get('width', 0)}×{clip.get('height', 0)}"
            label = f"{idx:02d}. [{st_str}] {clip.get('title', '')}  ({dur_str} · {res_str})"
            it = QListWidgetItem(label)
            it.setToolTip(
                f"檔案：{clip.get('path', '')}\n"
                f"解析度：{res_str} · {clip.get('fps', 30):.1f}fps · {clip.get('vcodec', '')}/{clip.get('acodec', '')}\n"
                "（雙擊可修改歌名）"
            )
            self.lst_comp_tracks.addItem(it)

        if 0 <= select_row < self.lst_comp_tracks.count():
            self.lst_comp_tracks.setCurrentRow(select_row)

        if not clips:
            self.lbl_comp_summary.setText("按「匯入 MV」，或把影片直接拖進清單。雙擊曲目可以改歌名。")
            self.lbl_comp_compat.hide()
            self.txt_comp_chapters.clear()
            return

        total_str = format_chapter_timestamp(total_dur, use_hours=use_hours)
        loop_str = f" × {loop_count} 輪循環" if loop_count > 1 else ""
        self.lbl_comp_summary.setText(
            f"共 {len(clips)} 首 MV{loop_str}  ·  預估合輯總長 {total_str}"
        )

        ok_copy, reason = can_stream_copy(clips)
        if mode == "stream_copy" and self.sw_comp_loudnorm.isChecked():
            self.lbl_comp_compat.setText("已開啟 -14 LUFS 音量統一：合成時將自動改為統一規格重編（而非無損直拼）")
            self.lbl_comp_compat.setStyleSheet(theme.text(theme.WARN))
        elif ok_copy:
            self.lbl_comp_compat.setText(reason)
            self.lbl_comp_compat.setStyleSheet(theme.text(theme.OK))
        else:
            self.lbl_comp_compat.setText(f"{reason}（合成時將自動統一規格重編）")
            self.lbl_comp_compat.setStyleSheet(theme.text(theme.WARN))
        self.lbl_comp_compat.show()

        comp_title = self.ent_comp_title.text().strip() if hasattr(self, "ent_comp_title") else ""
        ch_txt = format_compilation_chapters_text(
            clips,
            compilation_title=comp_title,
            transition_mode=mode,
            transition_sec=trans_sec,
            loop_count=loop_count,
        )
        self.txt_comp_chapters.setPlainText(ch_txt)

    def start_compilation_render_thread(self):
        if getattr(self, "is_aligning", False) or getattr(self, "is_rendering", False):
            return
        clips = list(getattr(self, "compilation_clips", None) or ())
        if not clips:
            QMessageBox.information(self.compilation_dialog, "尚未匯入 MV", "請先匯入至少 1 支先前製作好的 MV 影片再開始合成合輯。")
            return

        comp_title = self.ent_comp_title.text().strip() or "Dreamer_Compilation"
        clean_name = self._clean_filename(comp_title)
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        output_path = os.path.join(out_dir, f"{clean_name}_Compilation.mp4")

        mode = self._get_comp_mode_key()
        trans_sec = 0.0 if mode == "stream_copy" else self._get_comp_transition_sec()
        loop_count = self._get_comp_loop_count()
        enable_loudnorm = self.sw_comp_loudnorm.isChecked()
        use_gpu = self.sw_comp_gpu.isChecked()
        write_ch = self.sw_comp_write_chapters.isChecked()

        if hasattr(self, "stop_preview_playback"):
            self.stop_preview_playback()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        loop_hint = f" × {loop_count} 輪循環" if loop_count > 1 else ""
        self._set_status(f"開始合成長合輯（共 {len(clips)} 首{loop_hint}）...", theme.INFO)

        threading.Thread(
            target=self._run_compilation_worker,
            args=(
                clips,
                output_path,
                comp_title,
                mode,
                trans_sec,
                loop_count,
                enable_loudnorm,
                use_gpu,
                write_ch,
            ),
            daemon=True,
        ).start()

    def _run_compilation_worker(
        self,
        clips: List[Dict],
        output_path: str,
        comp_title: str,
        mode: str,
        trans_sec: float,
        loop_count: int,
        enable_loudnorm: bool,
        use_gpu: bool,
        write_ch: bool,
    ):
        try:
            res = render_compilation_video(
                clips=clips,
                output_path=output_path,
                compilation_title=comp_title,
                transition_mode=mode,
                transition_sec=trans_sec,
                loop_count=loop_count,
                enable_loudnorm=enable_loudnorm,
                use_gpu=use_gpu,
                write_chapters_txt=write_ch,
                merge_subtitles_srt=False,
                cancel_event=self.cancel_render_event,
                progress_callback=lambda pct, msg: self._signals.progress.emit(pct, msg, theme.INFO),
            )
            outputs = [res["output_path"]]
            if res.get("chapters_path"):
                outputs.append(res["chapters_path"])
            lp = int(res.get("loop_count", 1) or 1)
            done_hint = f"{res['track_count']} 首 × {lp} 輪循環" if lp > 1 else f"共 {res['track_count']} 首"
            self._signals.renderDone.emit(f"長合輯合成完成（{done_hint}）", outputs)
        except InterruptedError:
            self._signals.renderCancelled.emit("已取消長合輯合成")
        except Exception as exc:
            self._signals.renderError.emit("長合輯合成失敗", str(exc))
        finally:
            self._signals.workerFinished.emit("render")
