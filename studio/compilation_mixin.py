# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 長合輯分頁 Mixin (CompilationMixin)

在主視窗左欄提供「長合輯」專屬分頁：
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
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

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
from ui_widgets import ToggleSwitch, make_card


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


class CompilationMixin:
    """主視窗「長合輯」分頁 UI 與背景合成邏輯。"""

    def _build_tab_compilation(self) -> QWidget:
        self.compilation_clips: List[Dict] = []

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(9)

        # 1. 合輯標題與總覽卡片
        c_info, i_lay = make_card("長合輯設定", "匯入先前已製作好的 MV，一鍵合成完整長合輯與歌單章節")

        row_t = QHBoxLayout()
        row_t.setSpacing(6)
        lt = QLabel("合輯標題")
        lt.setObjectName("FieldLabel")
        lt.setFixedWidth(56)
        self.ent_comp_title = QLineEdit("精選長合輯")
        self.ent_comp_title.setPlaceholderText("輸入合輯名稱（將作為輸出檔名與歌單標題）")
        self.ent_comp_title.textChanged.connect(lambda: self._refresh_compilation_ui())
        row_t.addWidget(lt)
        row_t.addWidget(self.ent_comp_title, 1)
        i_lay.addLayout(row_t)

        self.lbl_comp_summary = QLabel("尚未匯入 MV · 請點擊下方「＋ 匯入 MV」或直接將檔案拖入清單")
        self.lbl_comp_summary.setWordWrap(True)
        self.lbl_comp_summary.setStyleSheet(
            "color: #94A3B8; font-size: 11px; background-color: #101522; "
            "border: 1px solid #1E293B; border-radius: 6px; padding: 6px 8px;"
        )
        i_lay.addWidget(self.lbl_comp_summary)
        lay.addWidget(c_info)

        # 2. MV 曲目清單卡片
        c_list, l_lay = make_card("MV 曲目清單", "支援拖放多支 .mp4/.mov/.mkv · 雙擊曲目可修改歌名")

        tb = QHBoxLayout()
        tb.setSpacing(4)
        btn_add = QPushButton("＋ 匯入 MV")
        btn_add.setProperty("variant", "primary")
        btn_add.setStyleSheet("padding: 4px 10px; font-size: 11px;")
        btn_add.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_add.clicked.connect(self._comp_add_videos_dialog)

        btn_up = QPushButton("↑")
        btn_up.setProperty("variant", "chip")
        btn_up.setToolTip("將選取曲目上移")
        btn_up.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_up.clicked.connect(lambda: self._comp_move_selected(-1))

        btn_dn = QPushButton("↓")
        btn_dn.setProperty("variant", "chip")
        btn_dn.setToolTip("將選取曲目下移")
        btn_dn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_dn.clicked.connect(lambda: self._comp_move_selected(1))

        btn_shuf = QPushButton("🔀 隨機")
        btn_shuf.setProperty("variant", "chip")
        btn_shuf.setToolTip("隨機打亂曲目順序")
        btn_shuf.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_shuf.clicked.connect(self._comp_shuffle_tracks)

        btn_rem = QPushButton("✕ 移除")
        btn_rem.setProperty("variant", "chip")
        btn_rem.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_rem.clicked.connect(self._comp_remove_selected)

        btn_clr = QPushButton("清空")
        btn_clr.setProperty("variant", "chip")
        btn_clr.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_clr.clicked.connect(self._comp_clear_all)

        tb.addWidget(btn_add)
        tb.addWidget(btn_up)
        tb.addWidget(btn_dn)
        tb.addWidget(btn_shuf)
        tb.addStretch()
        tb.addWidget(btn_rem)
        tb.addWidget(btn_clr)
        l_lay.addLayout(tb)

        self.lst_comp_tracks = _CompilationDropListWidget()
        self.lst_comp_tracks.setMinimumHeight(165)
        self.lst_comp_tracks.setMaximumHeight(240)
        self.lst_comp_tracks.setStyleSheet(
            "QListWidget { background-color: #0D111C; border: 1px solid #232D45; "
            "border-radius: 7px; padding: 4px; color: #E2E8F0; font-size: 11.5px; }"
            "QListWidget::item { padding: 5px 7px; border-radius: 5px; }"
            "QListWidget::item:selected { background-color: #1E2D4A; color: #38BDF8; font-weight: 700; }"
        )
        self.lst_comp_tracks.filesDropped.connect(self._comp_add_video_paths)
        self.lst_comp_tracks.itemDoubleClicked.connect(self._comp_rename_item)
        l_lay.addWidget(self.lst_comp_tracks)

        self.lbl_comp_compat = QLabel("")
        self.lbl_comp_compat.setWordWrap(True)
        self.lbl_comp_compat.setStyleSheet("color: #94A3B8; font-size: 10.5px;")
        self.lbl_comp_compat.hide()
        l_lay.addWidget(self.lbl_comp_compat)
        lay.addWidget(c_list)

        # 3. 銜接模式與輸出選項卡片
        c_opt, o_lay = make_card("銜接模式與輸出選項")

        row_m = QHBoxLayout()
        row_m.setSpacing(6)
        lm = QLabel("銜接模式")
        lm.setObjectName("FieldLabel")
        lm.setFixedWidth(56)
        self.cb_comp_mode = QComboBox()
        for key in ("stream_copy", "fade_black", "crossfade"):
            self.cb_comp_mode.addItem(COMPILATION_MODE_LABELS[key], key)
        self.cb_comp_mode.currentIndexChanged.connect(lambda: self._on_comp_mode_changed())
        row_m.addWidget(lm)
        row_m.addWidget(self.cb_comp_mode, 1)
        o_lay.addLayout(row_m)

        row_tr = QHBoxLayout()
        row_tr.setSpacing(6)
        ltr = QLabel("轉場秒數")
        ltr.setObjectName("FieldLabel")
        ltr.setFixedWidth(56)
        self.sl_comp_trans = QSlider(Qt.Orientation.Horizontal)
        self.sl_comp_trans.setRange(5, 30)  # 0.5s ~ 3.0s
        self.sl_comp_trans.setValue(10)
        self.sl_comp_trans.valueChanged.connect(self._on_comp_trans_changed)
        self.lbl_comp_trans = QLabel("1.0s")
        self.lbl_comp_trans.setFixedWidth(36)
        self.lbl_comp_trans.setStyleSheet("color: #38BDF8; font-family: Consolas; font-weight: 700; font-size: 11px;")
        row_tr.addWidget(ltr)
        row_tr.addWidget(self.sl_comp_trans, 1)
        row_tr.addWidget(self.lbl_comp_trans)
        o_lay.addLayout(row_tr)

        row_lp = QHBoxLayout()
        row_lp.setSpacing(6)
        llp = QLabel("循環次數")
        llp.setObjectName("FieldLabel")
        llp.setFixedWidth(56)
        self.cb_comp_loop = QComboBox()
        self.cb_comp_loop.addItem("1 輪（不循環）", 1)
        self.cb_comp_loop.addItem("2 輪（自動接 Loop (Repeat)）", 2)
        self.cb_comp_loop.addItem("3 輪（循環 2 次）", 3)
        self.cb_comp_loop.addItem("4 輪（循環 3 次）", 4)
        self.cb_comp_loop.addItem("5 輪（循環 4 次）", 5)
        self.cb_comp_loop.currentIndexChanged.connect(lambda: self._refresh_compilation_ui())
        row_lp.addWidget(llp)
        row_lp.addWidget(self.cb_comp_loop, 1)
        o_lay.addLayout(row_lp)

        self.sw_comp_loudnorm = ToggleSwitch("統一各首音量 (-14 LUFS 響度標準化，需重編)", accent="#F59E0B")
        self.sw_comp_loudnorm.toggled.connect(lambda: self._refresh_compilation_ui())
        o_lay.addWidget(self.sw_comp_loudnorm)

        self.sw_comp_gpu = ToggleSwitch("啟用 GPU 硬體加速 (NVENC，重編模式適用)", accent="#38BDF8")
        if hasattr(self, "sw_gpu"):
            self.sw_comp_gpu.setChecked(self.sw_gpu.isChecked())
        o_lay.addWidget(self.sw_comp_gpu)

        self.sw_comp_write_chapters = ToggleSwitch("同步輸出 YouTube 時間軸章節 .txt", accent="#10B981")
        self.sw_comp_write_chapters.setChecked(True)
        o_lay.addWidget(self.sw_comp_write_chapters)
        lay.addWidget(c_opt)

        # 4. YouTube 時間軸歌單章節即時預覽卡片
        c_ch, ch_lay = make_card("YouTube 時間軸歌單章節預覽", "排序、改歌名或調轉場秒數時即時更新")

        ch_hdr = QHBoxLayout()
        ch_hdr.addStretch()
        btn_copy_ch = QPushButton("📋 一鍵複製歌單章節")
        btn_copy_ch.setProperty("variant", "chip")
        btn_copy_ch.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_copy_ch.clicked.connect(self._comp_copy_chapters)
        ch_hdr.addWidget(btn_copy_ch)
        ch_lay.addLayout(ch_hdr)

        self.txt_comp_chapters = QTextEdit()
        self.txt_comp_chapters.setReadOnly(True)
        self.txt_comp_chapters.setMinimumHeight(115)
        self.txt_comp_chapters.setMaximumHeight(180)
        self.txt_comp_chapters.setPlaceholderText("匯入 MV 後，這裡會自動產生可直接貼上 YouTube 說明欄的歌單時間軸...")
        self.txt_comp_chapters.setStyleSheet(
            "QTextEdit { background-color: #0D111C; border: 1px solid #232D45; "
            "border-radius: 7px; padding: 6px; color: #CBD5E1; font-family: Consolas; font-size: 11px; }"
        )
        ch_lay.addWidget(self.txt_comp_chapters)
        lay.addWidget(c_ch)

        # 5. 合成長合輯主按鈕
        self.btn_render_compilation = QPushButton("🎬 開始合成長合輯 MP4 + 章節清單")
        self.btn_render_compilation.setProperty("variant", "primary")
        self.btn_render_compilation.setMinimumHeight(40)
        self.btn_render_compilation.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_render_compilation.clicked.connect(self.start_compilation_render_thread)
        lay.addWidget(self.btn_render_compilation)

        lay.addStretch()
        scroll.setWidget(inner)
        self._on_comp_mode_changed()
        return scroll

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
            self.lbl_comp_trans.setStyleSheet(
                "color: #475569; font-family: Consolas; font-weight: 700; font-size: 11px;"
                if is_copy
                else "color: #38BDF8; font-family: Consolas; font-weight: 700; font-size: 11px;"
            )
        self._refresh_compilation_ui()

    def _on_comp_trans_changed(self, val: int):
        if hasattr(self, "lbl_comp_trans"):
            self.lbl_comp_trans.setText(f"{val / 10.0:.1f}s")
        self._refresh_compilation_ui()

    def _comp_add_videos_dialog(self):
        start_dir = self._get_valid_output_dir(create_if_missing=False) if hasattr(self, "_get_valid_output_dir") else ""
        files, _ = QFileDialog.getOpenFileNames(
            self,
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
            msg = f"🎬 已匯入 {added} 支 MV 至長合輯（目前共 {len(self.compilation_clips)} 首）"
            if skipped > 0:
                msg += f"，略過 {skipped} 個無效檔案"
            self._set_status(msg, "#38BDF8")
        elif skipped > 0:
            self._set_status("⚠ 所選檔案無法讀取有效視訊軌", "#F59E0B")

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
        self._set_status(f"🔀 已隨機重排 {len(self.compilation_clips)} 首合輯曲目並更新歌單時間軸", "#38BDF8")

    def _comp_remove_selected(self):
        row = self.lst_comp_tracks.currentRow()
        if not (0 <= row < len(self.compilation_clips)):
            return
        removed = self.compilation_clips.pop(row)
        next_sel = min(row, len(self.compilation_clips) - 1)
        self._refresh_compilation_ui(select_row=next_sel)
        self._set_status(f"🗑 已從長合輯移除：{removed.get('title', '')}", "#94A3B8")

    def _comp_clear_all(self):
        if not self.compilation_clips:
            return
        self.compilation_clips.clear()
        self._refresh_compilation_ui()
        self._set_status("🗑 已清空長合輯曲目清單", "#94A3B8")

    def _comp_rename_item(self, item: QListWidgetItem):
        row = self.lst_comp_tracks.row(item)
        if not (0 <= row < len(self.compilation_clips)):
            return
        cur_title = str(self.compilation_clips[row].get("title") or "")
        new_title, ok = QInputDialog.getText(
            self,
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
            self._set_status("⚠ 目前尚無歌單章節可複製", "#F59E0B")
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        self._set_status("📋 已複製 YouTube 合輯時間軸歌單至剪貼簿！", "#34D399")

    def _refresh_compilation_ui(self, select_row: int = -1):
        if not hasattr(self, "lst_comp_tracks"):
            return
        clips = list(getattr(self, "compilation_clips", None) or ())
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
            self.lbl_comp_summary.setText("尚未匯入 MV · 請點擊下方「＋ 匯入 MV」或直接將檔案拖入清單")
            self.lbl_comp_compat.hide()
            self.txt_comp_chapters.clear()
            return

        total_str = format_chapter_timestamp(total_dur, use_hours=use_hours)
        loop_str = f" × {loop_count} 輪循環" if loop_count > 1 else ""
        self.lbl_comp_summary.setText(
            f"🎵 共 {len(clips)} 首 MV{loop_str}  ·  預估合輯總長 {total_str}"
        )

        ok_copy, reason = can_stream_copy(clips)
        if mode == "stream_copy" and self.sw_comp_loudnorm.isChecked():
            self.lbl_comp_compat.setText("ℹ 已開啟 -14 LUFS 音量統一：合成時將自動改為統一規格重編（而非無損直拼）")
            self.lbl_comp_compat.setStyleSheet("color: #F59E0B; font-size: 10.5px;")
        elif ok_copy:
            self.lbl_comp_compat.setText(f"✅ {reason}")
            self.lbl_comp_compat.setStyleSheet("color: #34D399; font-size: 10.5px;")
        else:
            self.lbl_comp_compat.setText(f"⚠ {reason}（合成時將自動統一規格重編）")
            self.lbl_comp_compat.setStyleSheet("color: #F59E0B; font-size: 10.5px;")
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
            QMessageBox.information(self, "尚未匯入 MV", "請先匯入至少 1 支先前製作好的 MV 影片再開始合成合輯。")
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
        self._set_status(f"🎬 開始合成長合輯（共 {len(clips)} 首{loop_hint}）...", "#38BDF8")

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
                progress_callback=lambda pct, msg: self._signals.progress.emit(pct, msg, "#38BDF8"),
            )
            outputs = [res["output_path"]]
            if res.get("chapters_path"):
                outputs.append(res["chapters_path"])
            lp = int(res.get("loop_count", 1) or 1)
            done_hint = f"{res['track_count']} 首 × {lp} 輪循環" if lp > 1 else f"共 {res['track_count']} 首"
            self._signals.renderDone.emit(f"🎬 長合輯合成完成（{done_hint}）", outputs)
        except InterruptedError:
            self._signals.renderCancelled.emit("已取消長合輯合成")
        except Exception as exc:
            self._signals.renderError.emit("長合輯合成失敗", str(exc))
        finally:
            self._signals.workerFinished.emit("render")
