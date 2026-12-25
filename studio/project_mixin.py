# -*- coding: utf-8 -*-
import os
import threading
import json
import hashlib
import time
from pathlib import Path
from copy import deepcopy
from PyQt6.QtWidgets import QInputDialog
from typing import Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QComboBox, QFileDialog, QMessageBox

import ui_theme as theme
from mv_renderer import BUILT_IN_PRESETS, CD_SIZE_MAP, get_canvas_size
from ui_widgets import ProjectManagerDialog, SessionChoiceDialog, WordTimingEditorDialog
from core.config import (
    clamp_element_offset,
    get_config_paths,
    get_default_desktop_dir,
    load_json_safe,
    match_font_size_label,
    migrate_config_for_ui,
    normalize_aspect_key,
    normalize_config_for_save,
    normalize_wave_style_key,
    parse_font_size_int,
    resolve_valid_output_dir,
    save_json_atomic,
)
from core.logging_utils import get_logger
from core.review_projects import left_to_check, opened_state, review_mark
from core.updater import APP_VERSION, check_github_update

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE, SESSION_FILE = get_config_paths(_PROJECT_ROOT)

logger = get_logger('studio.project')


class ProjectMixin:
    """專案管理、設定序列化、工作階段與全域 Undo/Redo 模組。"""

    def _capture_undo_state(self) -> dict:
        return {
            "auto_background": getattr(self, "_auto_background", False),
            "prelude": self._prelude_settings(),
            "trim": self._accepted_trim,
            "shots": [dict(it) for it in self.storyboard_items],
            "background": self.ent_visual.text(),
            "overlay_items": [dict(it) for it in self.overlay_items],
            "sfx_items": [dict(it) for it in self.sfx_items],
            "audio_mix": (self.ent_audio.text(), deepcopy(self.audio_mix_cfg)),
            "shorts": (self.ent_audio.text(), self.ent_short_start.text(), self.ent_short_end.text(),
                       deepcopy(self.extra_short_clips)),
            "lyrics_text": self.txt_lyrics.toPlainText(),
            "aligned_lines_cache": deepcopy(self.aligned_lines_cache),
            "selection": sorted(self.video_lane.selected),
            "patterns": deepcopy(self.media_bin.patterns),
            "unmatched_lines": sorted(self.unmatched_lines),
            "supplemented_lines": sorted(self.supplemented_lines),
            "song_title": self.ent_song_title.text(),
            "offsets": {
                "cd_x": self.cd_offset_x_val, "cd_y": self.cd_offset_y_val,
                "pb_x": self.pb_offset_x_val, "pb_y": self.pb_offset_y_val,
                "sub_x": self.sub_offset_x_val, "sub_y": self.sub_offset_y_val,
                "wave_y": self.wave_offset_y_val,
                "wm_x": self.watermark_offset_x_val, "wm_y": self.watermark_offset_y_val,
                "ic_x": self.intro_card_offset_x_val, "ic_y": self.intro_card_offset_y_val,
                "s_cd_x": self.short_cd_offset_x_val, "s_cd_y": self.short_cd_offset_y_val,
                "s_pb_x": self.short_pb_offset_x_val, "s_pb_y": self.short_pb_offset_y_val,
                "s_sub_x": self.short_sub_offset_x_val, "s_sub_y": self.short_sub_offset_y_val,
                "s_wave_y": self.short_wave_offset_y_val,
                "s_cta_x": self.short_cta_offset_x_val, "s_cta_y": self.short_cta_offset_y_val,
                "s_ctas_x": self.short_cta_sub_offset_x_val, "s_ctas_y": self.short_cta_sub_offset_y_val,
                "s_wm_x": self.short_watermark_offset_x_val, "s_wm_y": self.short_watermark_offset_y_val,
                "s_ic_x": self.short_intro_card_offset_x_val, "s_ic_y": self.short_intro_card_offset_y_val,
            },
            "style": {
                "aspect": self.cb_aspect.currentText(),
                "wave_style": self.cb_wave_style.currentText(),
                "color": self.cb_color.currentText(),
                "font_size": self.cb_font_size.currentText(),
                "sub_effect": self.cb_sub_effect.currentText(),
                "sub_backdrop": self.cb_sub_backdrop.currentText(),
                "bg_motion": self.cb_bg_motion.currentText(),
            "particle_style": self.cb_particle_style.currentText(),
            "storyboard_transition": self.cb_storyboard_transition.currentText(),
                "ending_effect": self.cb_ending_effect.currentText(),
                "bg_dim": self.sl_dim.value(),
                "bg_blur": self.sl_blur.value(),
                "enable_wm": self.sw_watermark.isChecked(),
                "wm_path": self.ent_watermark.text(),
                "wm_size": self.sl_wm_size.value(),
                "wm_opacity": self.sl_wm_opacity.value(),
                "enable_poster": self.sw_poster_overlay.isChecked() if hasattr(self, "sw_poster_overlay") else False,
                "use_serif": self.sw_serif_font.isChecked() if hasattr(self, "sw_serif_font") else False,
                "use_remotion": self.sw_remotion_renderer.isChecked() if hasattr(self, "sw_remotion_renderer") else False,
                "poster_left": self.ent_poster_brand_left.text() if hasattr(self, "ent_poster_brand_left") else "",
                "poster_right": self.ent_poster_brand_right.text() if hasattr(self, "ent_poster_brand_right") else "",
                "poster_sub": self.ent_poster_subtitle.text() if hasattr(self, "ent_poster_subtitle") else "",
            },
        }

    def _restore_undo_state(self, snap: dict):
        self._undo_applying = True
        self._suppress_ui_events = True
        try:
            previous_start = self._accepted_trim[0]
            self._restore_trim(snap.get("trim", self._accepted_trim))
            if "shots" in snap and (snap["shots"] != self.storyboard_items or snap["background"] != self.ent_visual.text()):
                self._auto_background = snap.get("auto_background", False)
                if snap["background"] != self.ent_visual.text():
                    self._close_preview_video()
                    self.cached_bg_treated_key = None
                self.ent_visual.setText(snap["background"])
                self.load_visual_cache(snap["background"])
                self.storyboard_items = [dict(it) for it in snap["shots"]]
                self._reload_storyboard_cache()
                self._refresh_storyboard_schedule()
            for key in ("overlay_items", "sfx_items"):
                if key in snap and snap[key] != getattr(self, key):
                    setattr(self, key, [dict(it) for it in snap[key]])
                    self._show_items(key)
            if "patterns" in snap:
                self.media_bin.patterns = deepcopy(snap["patterns"])
                self.media_bin.refresh_patterns()
            self.video_lane.selected = set(snap.get("selection", []))
            self.video_lane.refresh()
            self.ent_song_title.setText(str(snap.get("song_title") or ""))
            self.txt_lyrics.setPlainText(str(snap.get("lyrics_text") or ""))
            self.aligned_lines_cache = deepcopy(snap.get("aligned_lines_cache") or [])
            self._apply_unmatched_marks(snap.get("unmatched_lines") or [])
            self._apply_supplemented_marks(snap.get("supplemented_lines") or [])

            off = snap.get("offsets") or {}
            self.cd_offset_x_val = int(off.get("cd_x", 0))
            self.cd_offset_y_val = int(off.get("cd_y", 0))
            self.pb_offset_x_val = int(off.get("pb_x", 0))
            self.pb_offset_y_val = int(off.get("pb_y", 0))
            self.sub_offset_x_val = int(off.get("sub_x", 0))
            self.sub_offset_y_val = int(off.get("sub_y", 0))
            self.wave_offset_y_val = int(off.get("wave_y", 0))
            self.watermark_offset_x_val = int(off.get("wm_x", 0))
            self.watermark_offset_y_val = int(off.get("wm_y", 0))
            self.intro_card_offset_x_val = int(off.get("ic_x", 0))
            self.intro_card_offset_y_val = int(off.get("ic_y", 0))
            self.short_cd_offset_x_val = int(off.get("s_cd_x", 0))
            self.short_cd_offset_y_val = int(off.get("s_cd_y", 0))
            self.short_pb_offset_x_val = int(off.get("s_pb_x", 0))
            self.short_pb_offset_y_val = int(off.get("s_pb_y", 0))
            self.short_sub_offset_x_val = int(off.get("s_sub_x", 0))
            self.short_sub_offset_y_val = int(off.get("s_sub_y", 0))
            self.short_wave_offset_y_val = int(off.get("s_wave_y", 0))
            self.short_cta_offset_x_val = int(off.get("s_cta_x", 0))
            self.short_cta_offset_y_val = int(off.get("s_cta_y", 0))
            self.short_cta_sub_offset_x_val = int(off.get("s_ctas_x", 0))
            self.short_cta_sub_offset_y_val = int(off.get("s_ctas_y", 0))
            self.short_watermark_offset_x_val = int(off.get("s_wm_x", 0))
            self.short_watermark_offset_y_val = int(off.get("s_wm_y", 0))
            self.short_intro_card_offset_x_val = int(off.get("s_ic_x", 0))
            self.short_intro_card_offset_y_val = int(off.get("s_ic_y", 0))
            self._sync_offset_combos()
            if hasattr(self, "_sync_short_intro_slider"):
                self._sync_short_intro_slider()

            st = snap.get("style") or {}
            for cb, k in (
                (self.cb_aspect, "aspect"),
                (self.cb_wave_style, "wave_style"),
                (self.cb_color, "color"),
                (self.cb_font_size, "font_size"),
                (self.cb_sub_effect, "sub_effect"),
                (self.cb_sub_backdrop, "sub_backdrop"),
                (self.cb_bg_motion, "bg_motion"),
                (self.cb_particle_style, "particle_style"),
                (self.cb_storyboard_transition, "storyboard_transition"),
                (self.cb_ending_effect, "ending_effect"),
            ):
                if k in st and cb.findText(str(st[k])) >= 0:
                    cb.setCurrentText(str(st[k]))
            if hasattr(self, "cb_short_ending_effect"):
                self.cb_short_ending_effect.setCurrentText(self.cb_ending_effect.currentText())
            if "bg_dim" in st:
                self.sl_dim.setValue(int(st["bg_dim"]))
                self.lbl_dim_val.setText(f"{self.sl_dim.value()}%")
            if "bg_blur" in st:
                self.sl_blur.setValue(int(st["bg_blur"]))
                self.lbl_blur_val.setText(f"{self.sl_blur.value()} px")
            if "enable_wm" in st:
                self.sw_watermark.setChecked(bool(st["enable_wm"]))
            if "wm_path" in st:
                self.ent_watermark.setText(str(st["wm_path"] or ""))
            if "wm_size" in st:
                self.sl_wm_size.setValue(int(st["wm_size"]))
                self.lbl_wm_size_val.setText(f"{self.sl_wm_size.value()}%")
            if "wm_opacity" in st:
                self.sl_wm_opacity.setValue(int(st["wm_opacity"]))
                self.lbl_wm_opacity_val.setText(f"{self.sl_wm_opacity.value()}%")
            if hasattr(self, "sw_poster_overlay") and "enable_poster" in st:
                self.sw_poster_overlay.setChecked(bool(st["enable_poster"]))
            if hasattr(self, "sw_serif_font") and "use_serif" in st:
                self.sw_serif_font.setChecked(bool(st["use_serif"]))
            if hasattr(self, "sw_remotion_renderer") and "use_remotion" in st:
                self.sw_remotion_renderer.setChecked(bool(st["use_remotion"]))
            if hasattr(self, "ent_poster_brand_left") and "poster_left" in st:
                self.ent_poster_brand_left.setText(str(st["poster_left"] or ""))
            if hasattr(self, "ent_poster_brand_right") and "poster_right" in st:
                self.ent_poster_brand_right.setText(str(st["poster_right"] or ""))
            if hasattr(self, "ent_poster_subtitle") and "poster_sub" in st:
                self.ent_poster_subtitle.setText(str(st["poster_sub"] or ""))
            if "prelude" in snap:
                self._restore_prelude(snap["prelude"])
            self._watermark_preview_cache_key = None
        finally:
            self._suppress_ui_events = False
            self._undo_applying = False
        self._update_steps()
        if hasattr(self, "_refresh_prelude"):
            self._refresh_prelude()
        self._restore_shorts(snap.get("shorts"))
        song, mix = snap.get("audio_mix") or ("", None)
        if mix and song == self.ent_audio.text() and mix != self.audio_mix_cfg:  # 換歌後不套回上一首的混音
            self.audio_mix_cfg = deepcopy(mix)
            self._curve_gesture = False
            self._sync_audio_mix_ui()
            self._apply_audio_mix_to_preview()
        self._cached_subs_text = None
        self.cached_cd_key = None
        self.cached_atmo_key = None
        self.cached_bg_treated_key = None
        self.preview_sub_cache.clear()
        self._refresh_color_swatch()
        self._sync_timeline()
        self.video_lane.refresh()
        if previous_start != self._accepted_trim[0]:
            self._sync_main_trim_start()
        self.update_live_preview()

    def _restore_shorts(self, saved):
        now = [self.ent_audio.text(), self.ent_short_start.text(), self.ent_short_end.text(), self.extra_short_clips]
        if not saved or saved[0] != now[0] or list(saved) == now:  # 換歌後不套回上一首的範圍
            return
        self._suppress_ui_events = True
        try:
            self.ent_short_start.setText(saved[1])
            self.ent_short_end.setText(saved[2])
        finally:
            self._suppress_ui_events = False
        self.extra_short_clips = deepcopy(saved[3])
        if self.active_short_index > len(saved[3]):
            self.active_short_index = 0
        self._ensure_active_short_visual_cache()
        self._refresh_dual_short_ui(sync_tl=False)
        self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=True)

    _undo_merge = (None, 0.0)

    def _push_undo_snapshot(self, label: str = "編輯", merge=None):
        """merge：同一個控制項在 1 秒內連續調整時傳入相同的值，整段調整只算一步復原。"""
        if self._undo_applying or self._suppress_ui_events:
            return
        last, when = self._undo_merge
        self._undo_merge = (merge, time.monotonic())
        if merge is not None and merge == last and time.monotonic() - when < 1.0 and self.undo_stack.can_undo:
            return
        self.undo_stack.push(label, self._capture_undo_state())
        self._refresh_undo_buttons()

    def _refresh_undo_buttons(self):
        if hasattr(self, "btn_undo"):
            self.btn_undo.setEnabled(self.undo_stack.can_undo)
            tip_u = f"復原：{self.undo_stack.undo_label} (Ctrl+Z)" if self.undo_stack.can_undo else "復原上一步 (Ctrl+Z)"
            self.btn_undo.setToolTip(tip_u)
        if hasattr(self, "btn_redo"):
            self.btn_redo.setEnabled(self.undo_stack.can_redo)
            tip_r = f"重做：{self.undo_stack.redo_label} (Ctrl+Y)" if self.undo_stack.can_redo else "重做下一步 (Ctrl+Y)"
            self.btn_redo.setToolTip(tip_r)

    def perform_undo(self):
        res = self.undo_stack.undo(self._capture_undo_state())
        if not res:
            return
        self._undo_merge = (None, 0.0)
        label, prev_state = res
        self._restore_undo_state(prev_state)
        self._refresh_undo_buttons()
        self._set_status(f"已復原：{label}", theme.INFO)

    def perform_redo(self):
        res = self.undo_stack.redo(self._capture_undo_state())
        if not res:
            return
        self._undo_merge = (None, 0.0)
        label, next_state = res
        self._restore_undo_state(next_state)
        self._refresh_undo_buttons()
        self._set_status(f"已重做：{label}", theme.INFO)

    def _prelude_settings(self):
        if not hasattr(self, "sw_prelude"):
            return {}
        return {
            "enable_prelude": self.sw_prelude.isChecked(),
            "prelude_style": self.cb_prelude_style.currentData(),
            "prelude_gap": self.sp_prelude_gap.value(),
            "prelude_dir": self.ent_prelude.text().strip(),
            "prelude_credit": self.ent_prelude_credit.text().strip(),
            "prelude_colour": self.cb_prelude_colour.currentData(),
            "prelude_weather": self.cb_prelude_weather.currentData(),
            "prelude_marks": {key: list(point) for key, point in self.prelude_marks.items()},
        }

    def _restore_prelude(self, data):
        if hasattr(self, "sw_prelude"):
            from core.cinematic.subject import marks_from
            self.prelude_marks = marks_from(data.get("prelude_marks"))
            index = self.cb_prelude_style.findData(data.get("prelude_style", "classic"))
            self.cb_prelude_style.setCurrentIndex(max(0, index))
            for box, key in ((self.cb_prelude_colour, "prelude_colour"), (self.cb_prelude_weather, "prelude_weather")):
                box.setCurrentIndex(max(0, box.findData(data.get(key))))
            self.ent_prelude.setText(str(data.get("prelude_dir") or ""))
            self.ent_prelude_credit.setText(str(data.get("prelude_credit") or ""))
            self.sp_prelude_gap.setValue(float(data.get("prelude_gap", 1.0)))
            self.sw_prelude.setChecked(bool(data.get("enable_prelude", False)))

    def _build_session_snapshot_dict(self) -> dict:
        return {
            "storyboard_transition": self.cb_storyboard_transition.currentText(),
            **self._prelude_settings(),
            "audio_path": self.ent_audio.text().strip(),
            "visual_path": self.ent_visual.text().strip(),
            "cd_cover_path": self.ent_cd_cover.text().strip(),
            "song_title": self.ent_song_title.text().strip(),
            "lyrics_text": self.txt_lyrics.toPlainText(),
            "aligned_lines_cache": list(self.aligned_lines_cache),
            "unmatched_lines": sorted(self.unmatched_lines),
            "supplemented_lines": sorted(self.supplemented_lines),
            "auto_background": getattr(self, "_auto_background", False),
            "shot_patterns": {k:[dict(s) for s in v] for k,v in self.media_bin.patterns.items()},
            "media_paths": list(self.media_bin.paths),
            "media_meta": [dict(self.media_bin.meta.get(p, {})) for p in self.media_bin.paths],
            "storyboard_paths": list(self.storyboard_paths),
            "main_range": self._accepted_trim,
            "storyboard_items": [dict(it) for it in self.storyboard_items],
            "overlay_items": [dict(it) for it in self.overlay_items],
            "sfx_items": [dict(it) for it in self.sfx_items],
            "extra_short_clips": (
                [dict(c) for c in self._get_normalized_extra_shorts()]
                if hasattr(self, "_get_normalized_extra_shorts")
                else []
            ),
            # Belong to this song, so the settings shared by all songs leave them out.
            "short_visual_path": self.ent_short_visual.text().strip(),
            "intro_video_path": self.ent_intro_video.text().strip(),
            "outro_video_path": self.ent_outro_video.text().strip(),
            "audio_mix": deepcopy(self.audio_mix_cfg),
            **({"review": self.review} if self.review else {}),  # Which song of a batch this repairs.
        }

    def _review_note(self) -> str:
        """After saving a song the batch held back: whether its next run will use it."""
        session = self._build_session_snapshot_dict()
        if not review_mark(session):
            return ""
        red, added = left_to_check(session)
        left = "、".join(f"{n} 句{what}" for n, what in ((red, "紅字"), (added, "AI 補詞")) if n)
        if left:
            return f"還有 {left} 沒確認，批次還不會用這份出片。處理完請再存一次。"
        return "重跑批次就會直接用這份出片。"

    def _restore_song_settings(self, data):
        """Projects saved before these moved into the session keep what the settings gave them."""
        for key, field in (("intro_video_path", self.ent_intro_video), ("outro_video_path", self.ent_outro_video)):
            if key in data:
                field.setText(str(data[key] or ""))
        if "short_visual_path" in data:
            self.ent_short_visual.setText(str(data["short_visual_path"] or ""))
            self._cached_short_bg_path = ""
            self.cached_short_bg_raw = self.cached_short_bg_orig = self.cached_short_bg_size = None
        if isinstance(data.get("audio_mix"), dict):
            from core.audio_mixer import normalize_audio_mix_config
            self.audio_mix_cfg = normalize_audio_mix_config(data["audio_mix"])
            quiet = self._suppress_ui_events
            self._sync_audio_mix_ui()
            self._suppress_ui_events = quiet  # The caller is still filling in fields.
            self._apply_audio_mix_to_preview()

    def save_as_project(self, name: str, project_id: str = "") -> dict:
        saved = self.project_library.save_project(
            name=name,
            session_payload=self._build_session_snapshot_dict(),
            settings_payload=normalize_config_for_save(self._collect_settings_dict()),
            project_id=project_id or None,
        )
        return dict(saved, note=self._review_note())

    def load_project_doc(self, doc: dict):
        self._push_undo_snapshot(f"載入專案：{doc.get('name', '')}")
        if doc.get("settings"):
            self._apply_settings_dict(doc["settings"])
        if doc.get("session"):
            self.load_session_state(preloaded=doc["session"])
        if self.review and "opened" not in self.review:
            self.review = dict(self.review, opened=opened_state(
                self._build_session_snapshot_dict(), normalize_config_for_save(self._collect_settings_dict())))
        self._set_status(f"已載入專案：{doc.get('name', '')}", theme.OK)

    def open_review_center(self):
        from studio.review_center import ReviewCenter

        if getattr(self, "review_center", None) is None:
            self.review_center = ReviewCenter(self)
        self.review_center.reload()
        self.review_center.showNormal()
        self.review_center.raise_()
        self.review_center.activateWindow()

    def open_project_manager_dialog(self):
        dlg = ProjectManagerDialog(
            library=self.project_library,
            current_title=self.ent_song_title.text().strip(),
            on_save_current=self.save_as_project,
            on_load_project=self.load_project_doc,
            on_enqueue_project=self._enqueue_project_doc,
            parent=self,
        )
        dlg.exec()

    def open_word_timing_editor(self):
        if not any(it.get("words") for it in (self.aligned_lines_cache or [])):
            QMessageBox.information(self, "尚無逐字時間軸", "請先執行「AI 對齊歌詞」產生逐字時間戳後，再開啟逐字微調視窗。")
            return
        dlg = WordTimingEditorDialog(
            aligned_lines=self.aligned_lines_cache,
            preview_cb=lambda s, e: self._preview_missing_lyric_snippet(s, e),
            parent=self,
        )
        if dlg.exec() == WordTimingEditorDialog.DialogCode.Accepted and dlg.updated_lines is not None:
            self._push_undo_snapshot("逐字時間軸微調")
            by_key = {(round(float(x["start"]), 2), x["text"]): x["words"] for x in dlg.updated_lines}
            for it in self.aligned_lines_cache:
                k = (round(float(it.get("start", 0.0)), 2), str(it.get("text") or ""))
                if k in by_key:
                    it["words"] = by_key[k]
            self._cached_subs_text = None
            self.preview_sub_cache.clear()
            self.save_session_state()
            self.update_live_preview()
            self._set_status("已套用卡拉 OK 逐字時間軸微調", theme.OK)

    def check_for_updates_action(self):
        if getattr(self, "_update_check_running", False):
            return
        self._update_check_running = True
        self._set_status("正在檢查 GitHub 最新版本...", theme.INFO)

        done = threading.Event()
        holder: dict = {}

        def _worker():
            # 背景執行緒不碰任何 Qt 物件（避免違反 QThread 規範或視窗提早關閉崩潰）
            try:
                holder["res"] = check_github_update(APP_VERSION)
            except Exception as exc:
                holder["res"] = {"ok": False, "has_update": False, "message": f"檢查更新失敗：{exc}", "url": ""}
            finally:
                done.set()

        def _poll():
            if done.is_set():
                self._update_poll_timer.stop()
                self._update_check_running = False
                self._on_update_check_done(holder.get("res") or {"ok": False, "has_update": False, "message": "檢查更新失敗"})

        self._update_poll_timer = QTimer(self)
        self._update_poll_timer.setInterval(150)
        self._update_poll_timer.timeout.connect(_poll)
        self._update_poll_timer.start()
        threading.Thread(target=_worker, name="github-update-check", daemon=True).start()

    def _on_update_check_done(self, res: dict):
        msg = str(res.get("message") or "")
        self._set_status(msg, theme.OK if res.get("ok") else theme.BAD)
        if res.get("has_update"):
            ans = QMessageBox.question(
                self,
                "發現新版本",
                f"{msg}\n\n是否開啟瀏覽器前往 GitHub 下載頁面？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                import webbrowser
                webbrowser.open(res.get("url") or "")
        else:
            QMessageBox.information(self, "檢查更新", msg)

    def _collect_settings_dict(self) -> dict:
        return {
            "aspect_ratio": self.cb_aspect.currentText(),
            "wave_style": self.cb_wave_style.currentText(),
            "wave_color": self.cb_color.currentText(),
            "font_size": self.cb_font_size.currentText(),
            "custom_font_path": self.ent_font.text().strip(),
            "subtitle_effect": self.cb_sub_effect.currentText(),
            "sub_backdrop": self.cb_sub_backdrop.currentText(),
            "enable_glow": self.sw_glow.isChecked(),
            "enable_gpu": self.sw_gpu.isChecked(),
            "enable_cd": self.sw_cd.isChecked(),
            "cd_size_label": self.cb_cd_size.currentText(),
            "enable_wave": self.sw_wave.isChecked(),
            "enable_pb": self.sw_pb.isChecked(),
            "enable_subtitles": self.sw_subtitles.isChecked() if hasattr(self, "sw_subtitles") else True,
            "bg_dim": self.sl_dim.value(),
            "bg_blur": self.sl_blur.value(),
            "bg_motion": self.cb_bg_motion.currentText(),
            "particle_style": self.cb_particle_style.currentText(),
            "storyboard_transition": self.cb_storyboard_transition.currentText(),
            "video_loop_mode": self.cb_video_loop.currentText() if hasattr(self, "cb_video_loop") else "無縫柔化循環 (Crossfade)",
            "enable_vignette": self.sw_vignette.isChecked(),
            "enable_scrim": self.sw_scrim.isChecked(),
            "enable_letterbox": self.sw_letterbox.isChecked(),
            "enable_intro_card": self.sw_intro_card.isChecked(),
            "enable_poster_overlay": self.sw_poster_overlay.isChecked() if hasattr(self, "sw_poster_overlay") else False,
            "use_serif_font": self.sw_serif_font.isChecked() if hasattr(self, "sw_serif_font") else False,
            "use_remotion_renderer": self.sw_remotion_renderer.isChecked() if hasattr(self, "sw_remotion_renderer") else False,
            "remotion_template": (
                "editorial_poster"
                if (hasattr(self, "cb_remotion_template") and self.cb_remotion_template.currentIndex() == 1)
                else "luxury_card"
            ),
            "remotion_font": (
                "wenkai_tc"
                if (hasattr(self, "cb_remotion_font") and self.cb_remotion_font.currentIndex() == 1)
                else "shippori_mincho"
            ),
            "poster_brand_left": self.ent_poster_brand_left.text().strip() if hasattr(self, "ent_poster_brand_left") else "",
            "poster_brand_right": self.ent_poster_brand_right.text().strip() if hasattr(self, "ent_poster_brand_right") else "",
            "poster_subtitle": self.ent_poster_subtitle.text().strip() if hasattr(self, "ent_poster_subtitle") else "",
            "enable_kinetic_chorus": self.sw_kinetic_chorus.isChecked(),
            "enable_section_styles": self.sw_section_styles.isChecked() if hasattr(self, "sw_section_styles") else False,
            "ending_effect": self.cb_ending_effect.currentText(),
            "enable_ending_sfx": self.sw_ending_sfx.isChecked(),
            "ending_sfx_path": self.ent_ending_sfx.text().strip(),
            "enable_end_black_tail": self.sw_end_black_tail.isChecked(),
            "enable_snap": self.sw_snap.isChecked(),
            "cd_offset_x": self.cb_cd_x.currentText(),
            "cd_offset_y": self.cb_cd_y.currentText(),
            "wave_offset_y": self.cb_wave_y.currentText(),
            "wave_width_pct": self.sl_wave_width.value() if hasattr(self, "sl_wave_width") else 86,
            "pb_offset_x": self.cb_pb_x.currentText(),
            "pb_offset_y": self.cb_pb_y.currentText(),
            "sub_offset_x": self.cb_sub_x.currentText(),
            "sub_offset_y": self.cb_sub_y.currentText(),
            "output_dir": self.ent_output_dir.text().strip(),
            "output_fps": self.cb_fps.currentText(),
            "quality_mode": self.cb_quality.currentText(),
            "align_model": self.cb_align_model.currentText(),
            "align_lang": self.cb_align_lang.currentText(),
            "align_voice_filter": self.sw_voice_filter.isChecked(),
            "align_vocal_sep": self.sw_vocal_sep.isChecked(),
            "enable_dual_short": self.sw_dual_short.isChecked(),
            "enable_loudnorm": self.sw_loudnorm.isChecked(),
            "export_extras": self.sw_export_extras.isChecked(),
            "enable_watermark": self.sw_watermark.isChecked(),
            "watermark_path": self.ent_watermark.text().strip(),
            "watermark_size_pct": self.sl_wm_size.value(),
            "watermark_opacity": self.sl_wm_opacity.value(),
            "watermark_offset_x_val": self.watermark_offset_x_val,
            "watermark_offset_y_val": self.watermark_offset_y_val,
            "short_watermark_offset_x_val": self.short_watermark_offset_x_val,
            "short_watermark_offset_y_val": self.short_watermark_offset_y_val,
            "short_visual_path": self.ent_short_visual.text().strip(),
            "short_start_str": self.ent_short_start.text().strip(),
            "short_end_str": self.ent_short_end.text().strip(),
            "extra_short_clips": (
                [dict(c) for c in self._get_normalized_extra_shorts()]
                if hasattr(self, "_get_normalized_extra_shorts")
                else []
            ),
            "main_trim_locked": self._accepted_trim[2],
            "main_trim_start": self._accepted_trim[0],
            "main_trim_end": self._accepted_trim[1],
            "short_font_size": self.cb_short_fsize.currentText(),
            "short_sub_backdrop": self.cb_short_backdrop.currentText(),
            "short_wave_style": (
                "follow"
                if "跟隨" in self.cb_short_wave_style.currentText()
                else normalize_wave_style_key(self.cb_short_wave_style.currentText())
            ),
            "preset_keep_layout": self.sw_preset_keep_layout.isChecked(),
            "short_enable_cd": self.sw_short_cd.isChecked(),
            "short_enable_wave": self.sw_short_wave.isChecked(),
            "short_use_remotion": self.sw_short_remotion.isChecked() if hasattr(self, "sw_short_remotion") else False,
            "short_remotion_template": (
                "editorial_poster"
                if (hasattr(self, "cb_short_remotion_template") and self.cb_short_remotion_template.currentIndex() == 1)
                else "luxury_card"
            ),
            "short_remotion_font": (
                "wenkai_tc"
                if (hasattr(self, "cb_short_remotion_font") and self.cb_short_remotion_font.currentIndex() == 1)
                else "shippori_mincho"
            ),
            "short_brand_left": self.ent_short_brand_left.text().strip() if hasattr(self, "ent_short_brand_left") else "",
            "short_brand_right": self.ent_short_brand_right.text().strip() if hasattr(self, "ent_short_brand_right") else "",
            "short_subtitle": self.ent_short_subtitle.text().strip() if hasattr(self, "ent_short_subtitle") else "",
            "short_brand_logo_path": self.ent_short_brand_logo.text().strip() if hasattr(self, "ent_short_brand_logo") else "",
            "short_remotion_bg_blur": int(self.sl_short_remotion_blur.value()) if hasattr(self, "sl_short_remotion_blur") else 18,
            "short_enable_pb": self.sw_short_pb.isChecked(),
            "short_enable_fade": self.sw_short_fade.isChecked(),
            "short_loop_preview": self.sw_short_loop.isChecked(),
            "short_enable_cta": self.sw_short_cta.isChecked(),
            "short_show_yt_guide": self.sw_short_yt_guide.isChecked(),
            "short_platform": self.cb_short_platform.currentText(),
            "short_cta_style": self.cb_short_cta_style.currentText(),
            "short_cta_timing": self.cb_short_cta_timing.currentText(),
            "short_cd_offset_x_val": self.short_cd_offset_x_val,
            "short_cd_offset_y_val": self.short_cd_offset_y_val,
            "short_pb_offset_x_val": self.short_pb_offset_x_val,
            "short_pb_offset_y_val": self.short_pb_offset_y_val,
            "short_sub_offset_x_val": self.short_sub_offset_x_val,
            "short_sub_offset_y_val": self.short_sub_offset_y_val,
            "short_wave_offset_y_val": self.short_wave_offset_y_val,
            "short_cta_offset_x_val": self.short_cta_offset_x_val,
            "short_cta_offset_y_val": self.short_cta_offset_y_val,
            "short_cta_sub_offset_x_val": self.short_cta_sub_offset_x_val,
            "short_cta_sub_offset_y_val": self.short_cta_sub_offset_y_val,
            "intro_card_offset_x_val": self.intro_card_offset_x_val,
            "intro_card_offset_y_val": self.intro_card_offset_y_val,
            "short_intro_card_offset_x_val": self.short_intro_card_offset_x_val,
            "short_intro_card_offset_y_val": self.short_intro_card_offset_y_val,
            "local_translate_url": getattr(self, "local_translate_url", "http://localhost:11434/v1"),
            "local_translate_model": getattr(self, "local_translate_model", "qwen2.5:7b"),
            "local_translate_lang": getattr(self, "local_translate_lang", "繁體中文（台灣慣用語）"),
            "local_translate_bilingual": bool(getattr(self, "local_translate_bilingual", True)),
            "intro_video_path": self.ent_intro_video.text().strip() if hasattr(self, "ent_intro_video") else "",
            "outro_video_path": self.ent_outro_video.text().strip() if hasattr(self, "ent_outro_video") else "",
            "bilingual_sub_color": self.cb_bilingual_color.currentText() if hasattr(self, "cb_bilingual_color") else "柔白 (預設)",
            "color_grade": self.cb_color_grade.currentText() if hasattr(self, "cb_color_grade") else "原色 (無調色)",
            "enable_beat_chroma": self.sw_beat_chroma.isChecked() if hasattr(self, "sw_beat_chroma") else False,
            "audio_mix": getattr(self, "audio_mix_cfg", None),
        }

    def _apply_settings_dict(self, data: dict):
        data = migrate_config_for_ui(data)
        self._suppress_ui_events = True
        try:
            def _set_cb(cb: QComboBox, key: str):
                if key in data and cb.findText(str(data[key])) >= 0:
                    cb.setCurrentText(str(data[key]))

            def _set_font_cb(cb: QComboBox, key: str):
                if key not in data:
                    return
                val = data[key]
                if cb.findText(str(val)) >= 0:
                    cb.setCurrentText(str(val))
                    return
                f_int = parse_font_size_int(val, 50)
                labels = [cb.itemText(i) for i in range(cb.count())]
                matched = match_font_size_label(f_int, labels)
                if cb.findText(matched) >= 0:
                    cb.setCurrentText(matched)

            _set_cb(self.cb_aspect, "aspect_ratio")
            _set_cb(self.cb_wave_style, "wave_style")
            _set_cb(self.cb_color, "wave_color")
            _set_font_cb(self.cb_font_size, "font_size")
            _set_cb(self.cb_sub_effect, "subtitle_effect")
            _set_cb(self.cb_sub_backdrop, "sub_backdrop")
            _set_cb(self.cb_cd_size, "cd_size_label")
            _set_cb(self.cb_fps, "output_fps")
            _set_cb(self.cb_quality, "quality_mode")
            _set_cb(self.cb_align_lang, "align_lang")
            _set_font_cb(self.cb_short_fsize, "short_font_size")
            _set_cb(self.cb_short_backdrop, "short_sub_backdrop")
            if "short_wave_style" in data and hasattr(self, "cb_short_wave_style"):
                raw_sws = str(data.get("short_wave_style") or "").strip()
                if not raw_sws or raw_sws == "follow" or "跟隨" in raw_sws:
                    self.cb_short_wave_style.setCurrentText("跟隨主片樣式")
                else:
                    from core.config import key_to_label
                    lbl_sws = key_to_label("wave_style", raw_sws, "")
                    if lbl_sws and self.cb_short_wave_style.findText(lbl_sws) >= 0:
                        self.cb_short_wave_style.setCurrentText(lbl_sws)
            _set_cb(self.cb_short_cta_style, "short_cta_style")
            _set_cb(self.cb_short_cta_timing, "short_cta_timing")
            _set_cb(self.cb_bg_motion, "bg_motion")
            _set_cb(self.cb_particle_style, "particle_style")
            _set_cb(self.cb_storyboard_transition, "storyboard_transition")
            if hasattr(self, "cb_video_loop"):
                _set_cb(self.cb_video_loop, "video_loop_mode")
            if "ending_effect" in data:
                _set_cb(self.cb_ending_effect, "ending_effect")
            if hasattr(self, "ent_intro_video") and "intro_video_path" in data:
                p_iv = str(data.get("intro_video_path") or "").strip()
                self.ent_intro_video.setText(p_iv or "")
            if hasattr(self, "ent_outro_video") and "outro_video_path" in data:
                p_ov = str(data.get("outro_video_path") or "").strip()
                self.ent_outro_video.setText(p_ov or "")
            if hasattr(self, "cb_bilingual_color"):
                _set_cb(self.cb_bilingual_color, "bilingual_sub_color")
            if hasattr(self, "cb_color_grade"):
                _set_cb(self.cb_color_grade, "color_grade")
            if hasattr(self, "sw_beat_chroma") and "enable_beat_chroma" in data:
                self.sw_beat_chroma.setChecked(bool(data["enable_beat_chroma"]))
            if hasattr(self, "cb_short_ending_effect"):
                self.cb_short_ending_effect.setCurrentText(self.cb_ending_effect.currentText())

            if "align_model" in data:
                saved_key = str(data["align_model"]).split()[0].strip()
                for i in range(self.cb_align_model.count()):
                    if self.cb_align_model.itemText(i).startswith(saved_key + " "):
                        self.cb_align_model.setCurrentIndex(i)
                        break

            if "custom_font_path" in data:
                self.ent_font.setText(str(data["custom_font_path"] or ""))
            if "ending_sfx_path" in data and (not data["ending_sfx_path"] or os.path.exists(data["ending_sfx_path"])):
                self.ent_ending_sfx.setText(str(data["ending_sfx_path"] or ""))
            if "watermark_path" in data and (not data["watermark_path"] or os.path.exists(data["watermark_path"])):
                self.ent_watermark.setText(str(data["watermark_path"] or ""))
            if "watermark_size_pct" in data:
                self.sl_wm_size.setValue(max(6, min(28, int(data["watermark_size_pct"]))))
                self.lbl_wm_size_val.setText(f"{self.sl_wm_size.value()}%")
            if "watermark_opacity" in data:
                self.sl_wm_opacity.setValue(max(15, min(100, int(data["watermark_opacity"]))))
                self.lbl_wm_opacity_val.setText(f"{self.sl_wm_opacity.value()}%")
            if "output_dir" in data:
                self.ent_output_dir.setText(resolve_valid_output_dir(str(data.get("output_dir") or ""), create_if_missing=False))
            else:
                self.ent_output_dir.setText(get_default_desktop_dir())
            if "short_visual_path" in data and (not data["short_visual_path"] or os.path.exists(data["short_visual_path"])):
                self.ent_short_visual.setText(str(data["short_visual_path"] or ""))
            if self.cb_short_platform.findText(str(data.get("short_platform"))) >= 0:
                self.cb_short_platform.setCurrentText(data["short_platform"])
            if "short_start_str" in data:
                self.ent_short_start.setText(str(data["short_start_str"]))
            if "short_end_str" in data:
                self.ent_short_end.setText(str(data["short_end_str"]))
            if "extra_short_clips" in data and hasattr(self, "_normalize_extra_short_clip"):
                raw_extras = data.get("extra_short_clips") or []
                restored_extras = []
                for idx_ex, item in enumerate(raw_extras[:4], start=2):
                    norm = self._normalize_extra_short_clip(item, idx_ex)
                    vp = norm.get("visual_path", "")
                    if vp and not os.path.exists(vp):
                        norm["visual_path"] = ""
                    restored_extras.append(norm)
                self.extra_short_clips = restored_extras
                self.active_short_index = 0
            if hasattr(self, "ent_main_trim_start") and "main_trim_start" in data:
                self.ent_main_trim_start.setText(str(data["main_trim_start"]))
            if hasattr(self, "ent_main_trim_end") and "main_trim_end" in data:
                self.ent_main_trim_end.setText(str(data["main_trim_end"]))
            self._restore_trim((self.ent_main_trim_start.text(), self.ent_main_trim_end.text(),
                                bool(data.get("main_trim_locked"))))
            if data.get("local_translate_url"):
                self.local_translate_url = str(data["local_translate_url"]).strip()
            if data.get("local_translate_model"):
                self.local_translate_model = str(data["local_translate_model"]).strip()
            if data.get("local_translate_lang"):
                self.local_translate_lang = str(data["local_translate_lang"]).strip()
            if "local_translate_bilingual" in data:
                self.local_translate_bilingual = bool(data["local_translate_bilingual"])

            if hasattr(self, "ent_poster_brand_left") and "poster_brand_left" in data:
                self.ent_poster_brand_left.setText(str(data.get("poster_brand_left") or ""))
            if hasattr(self, "ent_poster_brand_right") and "poster_brand_right" in data:
                self.ent_poster_brand_right.setText(str(data.get("poster_brand_right") or ""))
            if hasattr(self, "ent_poster_subtitle") and "poster_subtitle" in data:
                self.ent_poster_subtitle.setText(str(data.get("poster_subtitle") or ""))

            for sw, key in [
                (self.sw_glow, "enable_glow"),
                (self.sw_gpu, "enable_gpu"),
                (self.sw_cd, "enable_cd"),
                (self.sw_wave, "enable_wave"),
                (self.sw_pb, "enable_pb"),
                (self.sw_subtitles, "enable_subtitles"),
                (self.sw_vignette, "enable_vignette"),
                (self.sw_scrim, "enable_scrim"),
                (self.sw_letterbox, "enable_letterbox"),
                (self.sw_intro_card, "enable_intro_card"),
                (self.sw_kinetic_chorus, "enable_kinetic_chorus"),
            (self.sw_section_styles, "enable_section_styles"),
                (self.sw_ending_sfx, "enable_ending_sfx"),
                (self.sw_end_black_tail, "enable_end_black_tail"),
                (self.sw_snap, "enable_snap"),
                (self.sw_voice_filter, "align_voice_filter"),
                (self.sw_vocal_sep, "align_vocal_sep"),
                (self.sw_dual_short, "enable_dual_short"),
                (self.sw_loudnorm, "enable_loudnorm"),
                (self.sw_watermark, "enable_watermark"),
                (self.sw_export_extras, "export_extras"),
                (self.sw_short_cd, "short_enable_cd"),
                (self.sw_short_wave, "short_enable_wave"),
                (self.sw_short_pb, "short_enable_pb"),
                (self.sw_short_fade, "short_enable_fade"),
                (self.sw_short_loop, "short_loop_preview"),
                (self.sw_short_cta, "short_enable_cta"),
                (self.sw_short_yt_guide, "short_show_yt_guide"),
                (self.sw_preset_keep_layout, "preset_keep_layout"),
            ]:
                if key in data:
                    sw.setChecked(bool(data[key]))
            if hasattr(self, "sw_poster_overlay") and "enable_poster_overlay" in data:
                self.sw_poster_overlay.setChecked(bool(data["enable_poster_overlay"]))
            if hasattr(self, "sw_serif_font") and "use_serif_font" in data:
                self.sw_serif_font.setChecked(bool(data["use_serif_font"]))
            if hasattr(self, "sw_remotion_renderer") and "use_remotion_renderer" in data:
                self.sw_remotion_renderer.setChecked(bool(data["use_remotion_renderer"]))
            if hasattr(self, "cb_remotion_template") and "remotion_template" in data:
                self.cb_remotion_template.setCurrentIndex(1 if "poster" in str(data["remotion_template"]) else 0)
            if hasattr(self, "cb_remotion_font") and "remotion_font" in data:
                self.cb_remotion_font.setCurrentIndex(1 if "wenkai" in str(data["remotion_font"]) else 0)
            if hasattr(self, "sw_short_remotion") and "short_use_remotion" in data:
                self.sw_short_remotion.setChecked(bool(data["short_use_remotion"]))
            if hasattr(self, "cb_short_remotion_template") and "short_remotion_template" in data:
                self.cb_short_remotion_template.setCurrentIndex(1 if "poster" in str(data["short_remotion_template"]) else 0)
            if hasattr(self, "cb_short_remotion_font") and "short_remotion_font" in data:
                self.cb_short_remotion_font.setCurrentIndex(1 if "wenkai" in str(data["short_remotion_font"]) else 0)
            if hasattr(self, "ent_short_brand_left") and "short_brand_left" in data:
                self.ent_short_brand_left.setText(str(data.get("short_brand_left") or ""))
            if hasattr(self, "ent_short_brand_right") and "short_brand_right" in data:
                self.ent_short_brand_right.setText(str(data.get("short_brand_right") or ""))
            if hasattr(self, "ent_short_subtitle") and "short_subtitle" in data:
                self.ent_short_subtitle.setText(str(data.get("short_subtitle") or ""))
            if hasattr(self, "ent_short_brand_logo") and "short_brand_logo_path" in data:
                self.ent_short_brand_logo.setText(str(data.get("short_brand_logo_path") or ""))
            if hasattr(self, "sl_short_remotion_blur") and "short_remotion_bg_blur" in data:
                val_b = max(0, min(50, int(data.get("short_remotion_bg_blur", 18) or 0)))
                self.sl_short_remotion_blur.setValue(val_b)
                if hasattr(self, "lbl_short_remotion_blur"):
                    self.lbl_short_remotion_blur.setText(f"{val_b} px")

            if "bg_dim" in data:
                self.sl_dim.setValue(int(data["bg_dim"]))
            if "bg_blur" in data:
                self.sl_blur.setValue(int(data["bg_blur"]))
            if hasattr(self, "sl_wave_width") and "wave_width_pct" in data:
                v_ww = max(40, min(100, int(data["wave_width_pct"])))
                self.sl_wave_width.setValue(v_ww)
                if hasattr(self, "lbl_wave_width_val"):
                    self.lbl_wave_width_val.setText(f"{v_ww}%")

            for cb, key in [
                (self.cb_cd_x, "cd_offset_x"),
                (self.cb_cd_y, "cd_offset_y"),
                (self.cb_wave_y, "wave_offset_y"),
                (self.cb_pb_x, "pb_offset_x"),
                (self.cb_pb_y, "pb_offset_y"),
                (self.cb_sub_x, "sub_offset_x"),
                (self.cb_sub_y, "sub_offset_y"),
            ]:
                if key in data:
                    cb.setCurrentText(str(data[key]))

            for attr in (
                "short_cd_offset_x_val", "short_cd_offset_y_val",
                "short_pb_offset_x_val", "short_pb_offset_y_val",
                "short_sub_offset_x_val", "short_sub_offset_y_val",
                "short_wave_offset_y_val",
                "short_cta_offset_x_val", "short_cta_offset_y_val",
                "short_cta_sub_offset_x_val", "short_cta_sub_offset_y_val",
                "watermark_offset_x_val", "watermark_offset_y_val",
                "short_watermark_offset_x_val", "short_watermark_offset_y_val",
                "intro_card_offset_x_val", "intro_card_offset_y_val",
                "short_intro_card_offset_x_val", "short_intro_card_offset_y_val",
            ):
                if attr in data:
                    setattr(self, attr, int(data[attr]))
        finally:
            self._suppress_ui_events = False

        W_main, H_main = get_canvas_size(normalize_aspect_key(self.cb_aspect.currentText()))
        cd_diam = CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200)

        self.cd_offset_x_val, self.cd_offset_y_val = clamp_element_offset(
            "cd", W_main, H_main, self._parse_offset(self.cb_cd_x.currentText()), self._parse_offset(self.cb_cd_y.currentText()), cd_diam
        )
        self.sub_offset_x_val, self.sub_offset_y_val = clamp_element_offset(
            "sub", W_main, H_main, self._parse_offset(self.cb_sub_x.currentText()), self._parse_offset(self.cb_sub_y.currentText()), cd_diam
        )
        self.pb_offset_x_val, self.pb_offset_y_val = clamp_element_offset(
            "pb", W_main, H_main, self._parse_offset(self.cb_pb_x.currentText()), self._parse_offset(self.cb_pb_y.currentText()), cd_diam
        )
        _, raw_wy = clamp_element_offset("wave", W_main, H_main, 0, self._parse_offset(self.cb_wave_y.currentText()), cd_diam)
        self.wave_offset_y_val = max(-450, min(450, raw_wy))
        self._sync_offset_combos()

        self.short_cd_offset_x_val, self.short_cd_offset_y_val = clamp_element_offset(
            "cd", 1080, 1920, self.short_cd_offset_x_val, self.short_cd_offset_y_val, cd_diam
        )
        self.short_sub_offset_x_val, self.short_sub_offset_y_val = clamp_element_offset(
            "sub", 1080, 1920, self.short_sub_offset_x_val, self.short_sub_offset_y_val, cd_diam
        )
        self.short_pb_offset_x_val, self.short_pb_offset_y_val = clamp_element_offset(
            "pb", 1080, 1920, self.short_pb_offset_x_val, self.short_pb_offset_y_val, cd_diam
        )
        _, raw_swy = clamp_element_offset("wave", 1080, 1920, 0, self.short_wave_offset_y_val, cd_diam)
        self.short_wave_offset_y_val = max(-650, min(550, raw_swy))
        self.short_cta_offset_x_val, self.short_cta_offset_y_val = clamp_element_offset(
            "cta_like", 1080, 1920, self.short_cta_offset_x_val, self.short_cta_offset_y_val, cd_diam
        )
        self.short_cta_sub_offset_x_val, self.short_cta_sub_offset_y_val = clamp_element_offset(
            "cta_sub", 1080, 1920, self.short_cta_sub_offset_x_val, self.short_cta_sub_offset_y_val, cd_diam
        )
        self.intro_card_offset_x_val, self.intro_card_offset_y_val = clamp_element_offset(
            "intro_card", W_main, H_main, self.intro_card_offset_x_val, self.intro_card_offset_y_val, cd_diam
        )
        self.short_intro_card_offset_x_val, self.short_intro_card_offset_y_val = clamp_element_offset(
            "intro_card", 1080, 1920, self.short_intro_card_offset_x_val, self.short_intro_card_offset_y_val, cd_diam
        )
        if hasattr(self, "_sync_short_intro_slider"):
            self._sync_short_intro_slider()
        if hasattr(self, "canvas") and hasattr(self, "sw_short_yt_guide"):
            self.canvas.set_yt_shorts_guide(self.sw_short_yt_guide.isChecked())

        self.lbl_dim_val.setText(f"{self.sl_dim.value()}%")
        self.lbl_blur_val.setText(f"{self.sl_blur.value()} px")
        swy = self.short_wave_offset_y_val
        self.sl_short_wave_y.setValue(swy)
        self.lbl_short_wave_y.setText(f"{swy:+d} px" if swy != 0 else "0 px")
        if "audio_mix" in data and hasattr(self, "_sync_audio_mix_ui"):
            from core.audio_mixer import normalize_audio_mix_config
            self.audio_mix_cfg = normalize_audio_mix_config(data.get("audio_mix"))
            self._sync_audio_mix_ui()
            if hasattr(self, "_apply_audio_mix_to_preview"):
                self._apply_audio_mix_to_preview()
        if hasattr(self, "_refresh_multi_shorts_label"):
            self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=False)
        self._update_res_pill()

    def save_last_config(self):
        raw_cfg = self._collect_settings_dict()
        # 單曲專屬設定（頭尾裁切、專屬背景、片頭尾影片、音量關鍵影格曲線）不寫入全域設定檔，避免換歌或重開程式時污染新歌
        raw_cfg["main_trim_start"] = "00:00.0"
        raw_cfg["main_trim_end"] = ""
        raw_cfg["main_trim_locked"] = False
        raw_cfg["short_visual_path"] = ""
        raw_cfg["extra_short_clips"] = []
        raw_cfg["intro_video_path"] = ""
        raw_cfg["outro_video_path"] = ""
        if isinstance(raw_cfg.get("audio_mix"), dict):
            mix_clean = dict(raw_cfg["audio_mix"])
            mix_clean["curves"] = {"master": [], "vocals": [], "instrumental": []}
            raw_cfg["audio_mix"] = mix_clean
        cfg_v2 = normalize_config_for_save(raw_cfg)
        save_json_atomic(CONFIG_FILE, cfg_v2, compact=False)

    def load_last_config(self):
        data = load_json_safe(CONFIG_FILE)
        had_legacy_plain_key = False
        if data:
            if "gemini_api_key" in data:
                had_legacy_plain_key = True
            data = dict(data)
            data["main_trim_start"] = "00:00.0"
            data["main_trim_end"] = ""
            data["main_trim_locked"] = False
            data["short_visual_path"] = ""
            data["extra_short_clips"] = []
            data["intro_video_path"] = ""
            data["outro_video_path"] = ""
            if isinstance(data.get("audio_mix"), dict):
                mix_clean = dict(data["audio_mix"])
                mix_clean["curves"] = {"master": [], "vocals": [], "instrumental": []}
                data["audio_mix"] = mix_clean
            try:
                self._apply_settings_dict(data)
            except Exception:
                logger.exception("套用設定檔失敗：%s", CONFIG_FILE)

        if had_legacy_plain_key and data is not None:
            cleaned = normalize_config_for_save(data)
            save_json_atomic(CONFIG_FILE, cleaned, compact=False)

    def _has_meaningful_session(self, data: Optional[dict]) -> bool:
        if not isinstance(data, dict):
            return False
        return bool(
            str(data.get("audio_path") or "").strip()
            or data.get("media_paths") or data.get("visual_path") or data.get("storyboard_items")
            or data.get("storyboard_paths") or data.get("shot_patterns")
            or str(data.get("lyrics_text") or "").strip()
            or str(data.get("song_title") or "").strip()
        )

    def _recovery_files(self):
        directory = Path(SESSION_FILE).parent / "dreamer_recovery"
        return sorted(directory.glob("snapshot-*.json"), reverse=True)

    def _checkpoint(self, force=False):
        if self._suppress_ui_events or self._pending_startup_session is not None:
            return False
        if not force and (self.is_aligning or self.is_rendering):
            return False
        try:
            session = self._build_session_snapshot_dict()
            if not self._has_meaningful_session(session):
                return False
            doc = {"session": session, "settings": normalize_config_for_save(self._collect_settings_dict())}
            digest = hashlib.sha256(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode()).digest()
            if not force and getattr(self, "_recovery_digest", None) == digest:
                return False
            directory = Path(SESSION_FILE).parent / "dreamer_recovery"
            path = directory / f"snapshot-{time.time_ns()}.json"
            if not save_json_atomic(str(path), doc, compact=True):
                raise OSError("snapshot")
            self._recovery_digest = digest
            for old in self._recovery_files()[5:]:
                if old.stem[9:].isdigit():
                    old.unlink(missing_ok=True)
            self.recovery_action.setText("復原自動備份…  ·  " + time.strftime("%H:%M:%S"))
            self.save_state.setText("已自動備份 " + time.strftime("%H:%M"))
            return True
        except Exception:
            logger.exception("無法自動備份")
            self._set_status("自動備份失敗，請檢查磁碟空間與寫入權限", theme.WARN)
            return False

    def _load_checkpoint(self, doc):
        if not isinstance(doc, dict) or not self._has_meaningful_session(doc.get("session")):
            return False
        self.stop_preview_playback()
        if isinstance(doc.get("settings"), dict):
            self._apply_settings_dict(doc["settings"])
        self.load_session_state(preloaded=doc["session"])
        self._recovery_digest = None
        self._set_status("已復原工作區，請確認素材位置與時間軸", theme.OK)
        return True

    def recover_workspace(self):
        if self.is_aligning or self.is_rendering:
            return
        choices = {}
        for path in self._recovery_files():
            doc = load_json_safe(str(path))
            if isinstance(doc, dict) and self._has_meaningful_session(doc.get("session")):
                data = doc["session"]
                label = time.strftime("%m/%d %H:%M:%S", time.localtime(path.stat().st_mtime))
                title = data.get("song_title") or os.path.basename(data.get("audio_path") or "") or "未命名"
                choices[f"{len(choices)+1}  ·  {label}  ·  {title}"] = doc
        if not choices:
            QMessageBox.information(self, "復原", "尚無可用的自動備份。工作區每 30 秒檢查一次變更。")
            return
        label, ok = QInputDialog.getItem(self, "復原自動備份", "先備份目前工作區，再載入下列版本", list(choices), 0, False)
        if ok:
            if self._has_meaningful_session(self._build_session_snapshot_dict()) and not self._checkpoint(True):
                return
            self._load_checkpoint(choices[label])

    def _prepare_startup_session(self):
        """啟動時檢查上次工作區：若有內容且在互動模式下，改由啟動對話框詢問是否開全新工作區。"""
        data = load_json_safe(SESSION_FILE)
        current_time = Path(SESSION_FILE).stat().st_mtime_ns if Path(SESSION_FILE).is_file() and data else 0
        if self._prompt_session_enabled:
            for path in self._recovery_files():
                if path.stat().st_mtime_ns <= current_time:
                    break
                doc = load_json_safe(str(path))
                if isinstance(doc, dict) and self._has_meaningful_session(doc.get("session")):
                    self._pending_startup_session = doc["session"]
                    self._pending_recovery = doc
                    return
        if not self._has_meaningful_session(data):
            return
        if self._prompt_session_enabled:
            self._pending_startup_session = data
        else:
            self.load_session_state(preloaded=data)

    def _prompt_startup_session_dialog(self):
        data = self._pending_startup_session
        self._pending_startup_session = None
        if not data:
            return
        audio_path = str(data.get("audio_path") or "").strip()
        audio_name = os.path.basename(audio_path) if audio_path else ""
        song_title = str(data.get("song_title") or "").strip()
        raw_lrc = str(data.get("lyrics_text") or "").strip()
        lyric_count = len([ln for ln in raw_lrc.splitlines() if ln.strip()]) if raw_lrc else 0
        last_rendered = bool(data.get("last_rendered", False))
        last_rendered_at = str(data.get("last_rendered_at") or "").strip()

        dlg = SessionChoiceDialog(
            song_title=song_title,
            lyric_count=lyric_count,
            audio_name=audio_name,
            last_rendered=last_rendered,
            last_rendered_at=last_rendered_at,
            parent=self,
        )
        recovery = getattr(self, "_pending_recovery", None)
        self._pending_recovery = None
        if recovery:
            dlg.setWindowTitle("發現較新的自動備份，繼續即可復原")
        res = dlg.exec()
        if res == dlg.DialogCode.Accepted and dlg.result_action == "new":
            self.start_new_workspace(confirm=False, keep_style=dlg.keep_style, persist=True)
        elif recovery:
            self._load_checkpoint(recovery)
        else:
            self.load_session_state(preloaded=data)

    def start_new_workspace(self, confirm: bool = True, keep_style: bool = True, persist: bool = True):
        """清空目前歌曲素材、歌詞、對齊快取與時間軸，開啟乾淨的全新工作區。"""
        if self.is_aligning or self.is_rendering:
            QMessageBox.warning(self, "任務進行中", "請先等待或取消目前的對齊／渲染任務，再開啟新工作區。")
            return

        has_unsaved = bool(
            (self.ent_audio.text().strip() or self.txt_lyrics.toPlainText().strip() or self.media_bin.paths)
            and not self.session_rendered
        )
        if confirm and has_unsaved:
            reply = QMessageBox.question(
                self,
                "開啟全新工作區",
                "目前工作區尚未輸出影片，確定要清空素材與歌詞並開啟全新工作區嗎？\n（你的字體、色系與排版風格設定都會保留）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        self.stop_preview_playback()
        self._close_preview_video()
        if self.txt_lyrics.toPlainText().strip() or self.ent_song_title.text().strip():
            self._push_undo_snapshot("開啟全新工作區")

        self._suppress_ui_events = True
        try:
            self._restore_prelude({})
            self.ent_audio.clear()
            self.ent_visual.clear()
            self._restore_song_settings({
                "short_visual_path": "", "intro_video_path": "", "outro_video_path": "",
                "audio_mix": dict(self.audio_mix_cfg, curves={}),
            })
            self.ent_cd_cover.clear()
            self.ent_song_title.clear()
            self.txt_lyrics.clear()
            self.ent_short_start.setText("00:00.0")
            self.ent_short_end.setText("00:30.0")
            if hasattr(self, "ent_main_trim_start"):
                self.ent_main_trim_start.setText("00:00.0")
            if hasattr(self, "ent_main_trim_end"):
                self._restore_trim(("00:00.0", "", False))
        finally:
            self._suppress_ui_events = False

        self.audio_duration = 0.0
        self.preview_time = 0.0
        self.extra_short_clips = []
        self.active_short_index = 0
        self._cached_short_bg_path = ""
        self.cached_audio_data = None
        self.cached_wave_envelope = None
        self.cached_bg_raw = None
        self.cached_bg_orig = None
        self.cached_bg_size = None
        self.cached_short_bg_raw = None
        self.cached_short_bg_orig = None
        self.cached_short_bg_size = None
        self.cached_bg_treated_key = None
        self.cached_bg_treated_prev = None
        self.rhythm_data = None
        self.undo_stack.clear()
        self._refresh_undo_buttons()
        self.video_lane.selected.clear()
        self.video_lane.clipboard.clear()
        self.media_bin.patterns.clear()
        self.media_bin.refresh_patterns()
        self.media_bin.reset([])
        self._auto_background = False
        self._source_frames = {}
        self.storyboard_items = []
        self.overlay_items, self.sfx_items = [], []
        self._show_items("overlay_items", "sfx_items")
        self.storyboard_paths = []
        self.cached_storyboard_raws = []
        self.cached_storyboard_treated = []
        self.cached_storyboard_key = None
        self.storyboard_schedule = []
        self.cached_cd_key = None
        self.cached_cd_assets = None

        self.aligned_lines_cache = []
        self._cached_subs_text = None
        self._cached_subs_cache_id = None
        self._cached_subs = []
        self._cached_subs_with_ln = []
        self._cached_word_map = {}
        self.unmatched_lines = set()
        self.supplemented_lines = set()
        self.review = None
        self.last_highlighted_line = None
        self.session_rendered = False
        self.session_rendered_at = ""
        self._apply_unmatched_marks([])
        self._apply_supplemented_marks([])
        self.audio_player.set_audio_data("", None, self.cached_sr, 0.0)

        if not keep_style:
            self.apply_builtin_preset(next(iter(BUILT_IN_PRESETS.keys())), force_full=True)
            self.reset_all_positions()
            self.reset_short_positions()

        self.set_preview_mode("main")
        self._update_timecode(0.0)
        self._refresh_storyboard_info_label()
        if hasattr(self, "_refresh_multi_shorts_label"):
            self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=False)
        self._sync_timeline()
        self._refresh_dual_short_ui()
        self.sync_guide()
        self.update_live_preview()
        if persist:
            self.save_session_state()
        self._set_status("已開啟全新工作區（視覺風格設定已保留）" if keep_style else "已開啟全新工作區（已重設預設風格）", theme.OK)

    def save_session_state(self):
        payload = dict(
            self._build_session_snapshot_dict(),
            last_rendered=bool(self.session_rendered),
            last_rendered_at=self.session_rendered_at,
        )
        save_json_atomic(SESSION_FILE, payload, compact=True)

    def load_session_state(self, preloaded: Optional[dict] = None):
        data = preloaded if preloaded is not None else load_json_safe(SESSION_FILE)
        if not data:
            return
        try:
            self._suppress_ui_events = True
            try:
                self.undo_stack.clear()
                self._refresh_undo_buttons()
                self._close_preview_video()
                self._close_storyboard_preview_videos()
                if "main_range" in data:
                    self._restore_trim(data["main_range"])
                self._auto_background = bool(data.get("auto_background"))
                self.review = dict(data["review"]) if isinstance(data.get("review"), dict) else None
                if data.get("storyboard_transition"):
                    self.cb_storyboard_transition.setCurrentText(data["storyboard_transition"])
                self.ent_visual.setText(str(data.get("visual_path") or ""))
                self.ent_audio.setText(str(data.get("audio_path") or ""))
                self._restore_prelude(data)
                self.cached_bg_orig = self.cached_bg_raw = self.cached_bg_size = None
                self.cached_bg_treated_key = self.cached_bg_treated_prev = None
                self.cached_audio_data = self.cached_wave_envelope = self.rhythm_data = None
                self.audio_duration = self.preview_time = 0.0
                self.storyboard_items = []
                self.storyboard_paths = []
                self.storyboard_schedule = []
                self.session_rendered = bool(data.get("last_rendered", False))
                self.session_rendered_at = str(data.get("last_rendered_at") or "").strip()
                self.ent_song_title.setText(str(data.get("song_title") or ""))
                cd_p = str(data.get("cd_cover_path") or "")
                self.ent_cd_cover.setText(cd_p)
                self.cached_cd_key = None
                if data.get("visual_path") and os.path.exists(data["visual_path"]):
                    self._close_preview_video()
                    self.ent_visual.setText(data["visual_path"])
                    self.load_visual_cache(data["visual_path"])
                if data.get("audio_path") and os.path.exists(data["audio_path"]):
                    self.ent_audio.setText(data["audio_path"])
                    self.load_audio_cache(data["audio_path"])
                self._restore_song_settings(data)
                self.aligned_lines_cache = list(data.get("aligned_lines_cache") or [])
                self.unmatched_lines = set()
                self.supplemented_lines = set()
                if data.get("lyrics_text"):
                    self.txt_lyrics.setPlainText(data["lyrics_text"])
                    if data.get("unmatched_lines"):
                        self._apply_unmatched_marks(data["unmatched_lines"])
                    if data.get("supplemented_lines"):
                        self._apply_supplemented_marks(data["supplemented_lines"])
                else:
                    self.txt_lyrics.clear()
                    self._apply_unmatched_marks([])
                    self._apply_supplemented_marks([])
                sv = self.ent_short_visual.text().strip()
                if sv and os.path.exists(sv):
                    self.load_short_visual_cache(sv)
                self.video_lane.selected.clear()
                self.video_lane.clipboard.clear()
                self.media_bin.patterns = {k:[dict(s) for s in v] for k,v in (data.get("shot_patterns") or {}).items()}
                self.media_bin.refresh_patterns()
                self.media_bin.reset(data.get("media_paths") or [], data.get("media_meta") or [])
                self.media_bin.add([data.get("visual_path"), data.get("audio_path")])
                for key in ("overlay_items", "sfx_items"):
                    setattr(self, key, [dict(it) for it in data.get(key) or () if isinstance(it, dict) and it.get("path")])
                self._show_items("overlay_items", "sfx_items")
                sb_items_saved = data.get("storyboard_items") or []
                sb_saved = data.get("storyboard_paths") or []
                if sb_items_saved:
                    self.storyboard_items = [
                        dict(it) for it in sb_items_saved
                        if isinstance(it, dict) and it.get("path")
                    ]
                    if "storyboard_transition" not in data:
                        from studio.media_bin import restore_legacy_transitions
                        restore_legacy_transitions(self.storyboard_items)
                    self.storyboard_paths = [it["path"] for it in self.storyboard_items]
                    self._reload_storyboard_cache()
                    self._refresh_storyboard_schedule()
                elif sb_saved:
                    self.storyboard_items = [
                        {"path": p, "start_sec": None} for p in sb_saved if p
                    ]
                    self.storyboard_paths = [it["path"] for it in self.storyboard_items]
                    self._reload_storyboard_cache()
                    self._refresh_storyboard_schedule()
                else:
                    self.storyboard_items = []
                    self.storyboard_paths = []
                    self.cached_storyboard_raws = []
                    self.storyboard_schedule = None
                    self._refresh_storyboard_info_label()
                if "extra_short_clips" in data and hasattr(self, "_normalize_extra_short_clip"):
                    raw_ex = data.get("extra_short_clips") or []
                    restored_ex = []
                    for idx_ex, item in enumerate(raw_ex[:4], start=2):
                        norm = self._normalize_extra_short_clip(item, idx_ex)
                        restored_ex.append(norm)
                    self.extra_short_clips = restored_ex
                    self.active_short_index = 0
            finally:
                self._suppress_ui_events = False
            if hasattr(self, "_refresh_multi_shorts_label"):
                self._refresh_multi_shorts_label(rebuild_cards=True, sync_tl=False)
            self._sync_timeline()
            self._refresh_dual_short_ui()
            self.sync_guide()
            self.update_live_preview()
        except Exception:
            logger.exception("載入工作進度檔失敗：%s", SESSION_FILE)

    def save_preset(self):
        path, _ = QFileDialog.getSaveFileName(self, "儲存風格設定檔", "dreamer_preset.json", "JSON 風格設定檔 (*.json)")
        if path:
            cfg_v2 = normalize_config_for_save(self._collect_settings_dict())
            # 匯出可分享的風格預設集時，嚴格剔除本機私密 API Key，避免外洩！
            cfg_v2.pop("gemini_api_key", None)
            if save_json_atomic(path, cfg_v2, compact=False):
                QMessageBox.information(self, "成功", "風格預設集已成功儲存！")
            else:
                QMessageBox.critical(self, "錯誤", "風格預設集寫入失敗，詳見 dreamer.log。")

    def export_project_bundle_action(self):
        from core.projects import export_project_bundle_zip
        s_title = self.ent_song_title.text().strip() or "DreamerProject"
        default_name = f"{self._clean_filename(s_title)}_bundle.zip"
        out_zip, _ = QFileDialog.getSaveFileName(self, "打包專案與素材 (.zip 搬家包)", default_name, "專案搬家包 (*.zip)")
        if not out_zip:
            return
        doc = {
            "name": s_title,
            "settings": self._collect_settings_dict(),
            "session": dict(self._build_session_snapshot_dict(), song_title=s_title),
        }
        try:
            res = export_project_bundle_zip(doc, out_zip)
            self._set_status(f"已打包專案搬家包（含 {res['asset_count']} 個素材）", theme.OK)
            QMessageBox.information(self, "打包完成", f"已將專案設定與 {res['asset_count']} 個素材打包至：\n{out_zip}")
        except Exception as exc:
            logger.exception("專案打包失敗")
            QMessageBox.critical(self, "打包失敗", str(exc))

    def import_project_bundle_action(self):
        from core.projects import import_project_bundle_zip
        zip_p, _ = QFileDialog.getOpenFileName(self, "選擇專案搬家包 (.zip)", "", "專案搬家包 (*.zip)")
        if not zip_p:
            return
        extract_dir = QFileDialog.getExistingDirectory(self, "選擇解壓還原資料夾")
        if not extract_dir:
            return
        try:
            doc = import_project_bundle_zip(zip_p, extract_dir)
            if doc.get("settings"):
                self._apply_settings_dict(doc["settings"])
            if doc.get("session"):
                self.load_session_state(preloaded=doc["session"])
            self._set_status(f"已還原專案搬家包：{doc.get('name', '')}", theme.OK)
        except Exception as exc:
            logger.exception("還原專案搬家包失敗")
            QMessageBox.critical(self, "還原失敗", str(exc))

    def load_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, "載入風格設定檔", "", "JSON 風格設定檔 (*.json)")
        if path and os.path.exists(path):
            try:
                data = load_json_safe(path)
                if not data:
                    raise ValueError("無法解析 JSON 設定檔內容")
                # 匯入外部風格檔時絕不覆寫本機自己的 Gemini API Key
                data.pop("gemini_api_key", None)
                self._apply_settings_dict(data)
                self._refresh_color_swatch()
                self._on_aspect_changed()
                self._refresh_dual_short_ui()
                QMessageBox.information(self, "成功", "風格預設集載入完成！")
            except Exception as e:
                logger.exception("載入風格預設集失敗：%s", path)
                QMessageBox.critical(self, "錯誤", f"設定檔載入失敗：{str(e)}")

