# -*- coding: utf-8 -*-
from datetime import datetime
import os
import subprocess
import sys
import tempfile
import threading
import time
from typing import List, Optional, Tuple

from PIL import ImageFont
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

try:
    import lyrics_aligner
    HAS_ALIGNER = True
except Exception:
    lyrics_aligner = None
    HAS_ALIGNER = False

from mv_renderer import CD_SIZE_MAP, get_canvas_size, get_theme_colors
from ui_tools import tool_layout
from ui_widgets import BatchQueueDialog, PreflightDialog
from core.beat_analyzer import suggest_preview_10s_range
from core.config import (
    label_to_key,
    normalize_aspect_key,
    normalize_bg_motion_key,
    normalize_color_key,
    normalize_ending_effect_key,
    normalize_particle_style_key,
    normalize_short_cta_style_key,
    normalize_short_cta_timing_key,
    normalize_storyboard_transition_key,
    normalize_sub_backdrop_key,
    normalize_subtitle_effect_key,
    normalize_wave_style_key,
    parse_font_size_int,
    parse_fps_value,
)
from core.logging_utils import get_logger
from core.lyrics_ops import (
    clean_filename,
    offset_export_lines,
    parse_lyrics_with_cache,
    slice_export_lines_for_range,
    slice_subtitles_and_words,
)
from core.shot_effects import loop_key
from core.preflight import run_export_preflight
from core.render_engine import render_mv_video
from core.thumbnail import generate_youtube_thumbnail

logger = get_logger('studio.render')


class RenderMixin:
    """MV 渲染、極速燒錄、字幕匯出、輸出前健檢與批次佇列模組。"""

    def _unique_batch_output_path(self, path: str) -> str:
        """避免批次佇列中兩個同名任務互相覆蓋輸出檔案。"""
        used = set()
        for j in self.batch_queue.jobs:
            if j.get("output_path"):
                used.add(os.path.normcase(os.path.abspath(j["output_path"])))
            sj = j.get("short_job")
            if isinstance(sj, dict) and sj.get("output_path"):
                used.add(os.path.normcase(os.path.abspath(sj["output_path"])))
        cand = path
        stem, ext = os.path.splitext(path)
        idx = 2
        while os.path.normcase(os.path.abspath(cand)) in used:
            cand = f"{stem}_{idx}{ext}"
            idx += 1
        return cand

    def _style_cfg_from_project_settings(self, proj_cfg: dict, fallback_cfg: dict) -> dict:
        """將專案檔 (.dsp.json) 內存的 settings 字典還原為渲染用 style_cfg，不汙染或依賴當前工作區 UI。"""
        cfg = dict(fallback_cfg)
        if not isinstance(proj_cfg, dict) or not proj_cfg:
            return cfg
        if "aspect_ratio" in proj_cfg:
            cfg["aspect_ratio"] = normalize_aspect_key(proj_cfg["aspect_ratio"])
        if "wave_style" in proj_cfg:
            cfg["wave_style"] = normalize_wave_style_key(proj_cfg["wave_style"])
        if "wave_color" in proj_cfg:
            cfg["wave_color"] = normalize_color_key(proj_cfg["wave_color"])
        if "font_size" in proj_cfg:
            cfg["font_size"] = parse_font_size_int(proj_cfg["font_size"], cfg.get("font_size", 50))
        if "custom_font_path" in proj_cfg:
            cfg["custom_font"] = str(proj_cfg.get("custom_font_path") or "").strip()
        if "subtitle_effect" in proj_cfg:
            cfg["subtitle_effect"] = normalize_subtitle_effect_key(proj_cfg["subtitle_effect"])
        if "sub_backdrop" in proj_cfg:
            cfg["sub_backdrop"] = normalize_sub_backdrop_key(proj_cfg["sub_backdrop"])
        if "cd_size_label" in proj_cfg:
            cd_lbl = str(proj_cfg["cd_size_label"])
            cfg["cd_diameter"] = CD_SIZE_MAP.get(cd_lbl, {"small": 160, "medium": 200, "large": 260}.get(cd_lbl.lower(), cfg.get("cd_diameter", 200)))
        if "bg_motion" in proj_cfg:
            cfg["bg_motion"] = normalize_bg_motion_key(proj_cfg["bg_motion"])
        if "video_loop_mode" in proj_cfg:
            vlm = str(proj_cfg["video_loop_mode"] or "")
            cfg["video_loop_mode"] = loop_key(vlm)
        if "particle_style" in proj_cfg:
            cfg["particle_style"] = normalize_particle_style_key(proj_cfg["particle_style"])
        if "storyboard_transition" in proj_cfg:
            cfg["storyboard_transition"] = normalize_storyboard_transition_key(proj_cfg["storyboard_transition"])
        if "ending_effect" in proj_cfg:
            cfg["ending_effect"] = normalize_ending_effect_key(proj_cfg["ending_effect"])
        if "short_cta_style" in proj_cfg:
            cfg["short_cta_style"] = normalize_short_cta_style_key(proj_cfg["short_cta_style"])
        if "short_cta_timing" in proj_cfg:
            cfg["short_cta_timing"] = normalize_short_cta_timing_key(proj_cfg["short_cta_timing"])
        if "output_fps" in proj_cfg:
            cfg["fps"] = parse_fps_value(proj_cfg["output_fps"], cfg.get("fps", 30))
        if "quality_mode" in proj_cfg:
            cfg["quality_mode"] = label_to_key("quality_mode", proj_cfg["quality_mode"], cfg.get("quality_mode", "hq"))

        for bool_k in (
            "enable_glow", "enable_section_styles", "enable_gpu", "enable_loudnorm",
            "enable_watermark", "enable_cd", "enable_wave", "enable_pb", "enable_subtitles",
            "enable_vignette", "enable_scrim", "enable_letterbox",
            "enable_intro_card", "enable_poster_overlay", "use_serif_font",
            "enable_kinetic_chorus", "enable_ending_sfx", "enable_end_black_tail",
        ):
            if bool_k in proj_cfg:
                cfg[bool_k] = bool(proj_cfg[bool_k])
        if "short_enable_cta" in proj_cfg or "enable_short_cta" in proj_cfg:
            cfg["enable_short_cta"] = bool(
                proj_cfg["short_enable_cta"] if "short_enable_cta" in proj_cfg else proj_cfg["enable_short_cta"]
            )
        for str_k in ("watermark_path", "ending_sfx_path", "poster_brand_left", "poster_brand_right", "poster_subtitle"):
            if str_k in proj_cfg:
                cfg[str_k] = str(proj_cfg.get(str_k) or "").strip()

        def _pick_int(primary_k: str, fallback_k: str = "") -> Optional[int]:
            raw_v = proj_cfg[primary_k] if primary_k in proj_cfg else (proj_cfg[fallback_k] if fallback_k and fallback_k in proj_cfg else None)
            if raw_v is None:
                return None
            try:
                return int(str(raw_v).strip().split()[0])
            except Exception:
                return None

        for cfg_k, prim_k, fb_k in (
            ("bg_dim", "bg_dim", ""),
            ("bg_blur", "bg_blur", ""),
            ("watermark_size_pct", "watermark_size_pct", ""),
            ("watermark_opacity", "watermark_opacity", ""),
            ("watermark_offset_x", "watermark_offset_x_val", "watermark_offset_x"),
            ("watermark_offset_y", "watermark_offset_y_val", "watermark_offset_y"),
            ("cd_offset_x", "cd_offset_x", ""),
            ("cd_offset_y", "cd_offset_y", ""),
            ("wave_offset_y", "wave_offset_y", ""),
            ("pb_offset_x", "pb_offset_x", ""),
            ("pb_offset_y", "pb_offset_y", ""),
            ("sub_offset_x", "sub_offset_x", ""),
            ("sub_offset_y", "sub_offset_y", ""),
            ("short_cta_offset_x", "short_cta_offset_x_val", "short_cta_offset_x"),
            ("short_cta_offset_y", "short_cta_offset_y_val", "short_cta_offset_y"),
            ("short_cta_sub_offset_x", "short_cta_sub_offset_x_val", "short_cta_sub_offset_x"),
            ("short_cta_sub_offset_y", "short_cta_sub_offset_y_val", "short_cta_sub_offset_y"),
            ("intro_card_offset_x", "intro_card_offset_x_val", "intro_card_offset_x"),
            ("intro_card_offset_y", "intro_card_offset_y_val", "intro_card_offset_y"),
        ):
            val = _pick_int(prim_k, fb_k)
            if val is not None:
                cfg[cfg_k] = val
        return cfg

    def _enqueue_current_workspace_job(self) -> Optional[dict]:
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        if not a_path or not os.path.exists(a_path) or not v_path or not os.path.exists(v_path):
            QMessageBox.warning(self, "素材不完整", "請先選擇有效的音樂與背景素材後再加入批次佇列。")
            return None
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        s_title = self.ent_song_title.text().strip() or "MV_Rendered"
        clean_title = self._clean_filename(s_title)
        style_cfg = self._collect_render_style_cfg()
        subs, _ = self._get_cached_subtitles()
        main_s, main_e = self._get_main_trim_range() if hasattr(self, "_get_main_trim_range") else (0.0, None)
        short_job = None
        if self.sw_dual_short.isChecked():
            spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short")
            short_job = {
                "visual_path": spec["visual_path"],
                "output_path": self._unique_batch_output_path(spec["output_path"]),
                "style_cfg": self._build_short_style_cfg(style_cfg, spec),
                "start_sec": spec["start_sec"],
                "end_sec": spec["end_sec"],
            }
        return self.batch_queue.add_job(
            title=s_title,
            audio_path=a_path,
            visual_path=v_path,
            cd_cover_path=self.ent_cd_cover.text().strip(),
            lyrics_text=self.txt_lyrics.toPlainText(),
            output_path=self._unique_batch_output_path(os.path.join(out_dir, f"{clean_title}_rendered.mp4")),
            style_cfg=style_cfg,
            subtitles=list(subs),
            short_job=short_job,
            start_sec=main_s,
            end_sec=main_e,
        )

    def _enqueue_project_doc(self, doc: dict):
        sess = doc.get("session") or {}
        proj_cfg = doc.get("settings") or {}
        a_path = str(sess.get("audio_path") or "").strip()
        v_path = str(sess.get("visual_path") or "").strip()
        if not a_path or not os.path.exists(a_path) or not v_path or not os.path.exists(v_path):
            QMessageBox.warning(self, "專案素材遺失", f"專案「{doc.get('name', '')}」的音樂或背景檔已不存在。")
            return
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        s_title = str(sess.get("song_title") or doc.get("name") or "MV_Rendered").strip()
        clean_title = self._clean_filename(s_title)
        base_cfg = self._style_cfg_from_project_settings(proj_cfg, self._collect_render_style_cfg())
        base_cfg.update(enable_prelude=bool(sess.get("enable_prelude", False)),
                        prelude_style=sess.get("prelude_style", "classic"),
                        prelude_dir=str(sess.get("prelude_dir") or ""),
                        prelude_gap=float(sess.get("prelude_gap", 1.0)))
        base_cfg["aligned_lines_cache"] = list(sess.get("aligned_lines_cache") or [])
        base_cfg["storyboard_paths"] = list(sess.get("storyboard_paths") or [])
        base_cfg["storyboard_items"] = list(sess.get("storyboard_items") or [])
        # A queued project must not inherit the open song's timing.
        base_cfg.pop("storyboard_duration", None)
        base_cfg.pop("storyboard_rhythm", None)
        lrc_txt = str(sess.get("lyrics_text") or "")
        subs = parse_lyrics_with_cache(lrc_txt, base_cfg["aligned_lines_cache"])

        # 若專案原本啟用 9:16 雙重輸出，加入批次佇列時同步帶入該專案自己的 9:16 設定
        short_job = None
        if bool(proj_cfg.get("enable_dual_short", self.sw_dual_short.isChecked())):
            sv = str(proj_cfg.get("short_visual_path") or "").strip()
            eff_sv = sv if (sv and os.path.exists(sv)) else v_path
            spec = self._build_short_job_spec(eff_sv, out_dir, clean_title, suffix="short")
            if sv and os.path.exists(sv):
                spec["has_dedicated_visual"] = True
            if "short_font_size" in proj_cfg:
                spec["font_size"] = parse_font_size_int(proj_cfg["short_font_size"], spec["font_size"])
            if "short_sub_backdrop" in proj_cfg:
                spec["sub_backdrop"] = normalize_sub_backdrop_key(proj_cfg["short_sub_backdrop"])
            if "short_wave_style" in proj_cfg:
                raw_sws = str(proj_cfg.get("short_wave_style") or "").strip()
                spec["wave_style"] = "" if (not raw_sws or raw_sws == "follow" or "跟隨" in raw_sws) else normalize_wave_style_key(raw_sws)
            for sk, pk, fb_pk in (
                ("enable_cd", "short_enable_cd", "enable_short_cd"),
                ("enable_wave", "short_enable_wave", "enable_short_wave"),
                ("enable_pb", "short_enable_pb", "enable_short_pb"),
                ("enable_short_cta", "short_enable_cta", "enable_short_cta"),
            ):
                if pk in proj_cfg:
                    spec[sk] = bool(proj_cfg[pk])
                elif fb_pk in proj_cfg:
                    spec[sk] = bool(proj_cfg[fb_pk])
            if "short_enable_fade" in proj_cfg or "enable_short_fade" in proj_cfg:
                fade_on = bool(
                    proj_cfg["short_enable_fade"] if "short_enable_fade" in proj_cfg else proj_cfg["enable_short_fade"]
                )
                spec["fade_sec"] = 0.8 if fade_on else 0.0
            if "short_cta_style" in proj_cfg:
                spec["short_cta_style"] = normalize_short_cta_style_key(proj_cfg["short_cta_style"])
            if "short_cta_timing" in proj_cfg:
                spec["short_cta_timing"] = normalize_short_cta_timing_key(proj_cfg["short_cta_timing"])
            for sk, pk, fb_pk in (
                ("cd_offset_x", "short_cd_offset_x_val", "short_cd_offset_x"),
                ("cd_offset_y", "short_cd_offset_y_val", "short_cd_offset_y"),
                ("wave_offset_y", "short_wave_offset_y_val", "short_wave_offset_y"),
                ("pb_offset_x", "short_pb_offset_x_val", "short_pb_offset_x"),
                ("pb_offset_y", "short_pb_offset_y_val", "short_pb_offset_y"),
                ("sub_offset_x", "short_sub_offset_x_val", "short_sub_offset_x"),
                ("sub_offset_y", "short_sub_offset_y_val", "short_sub_offset_y"),
                ("short_cta_offset_x", "short_cta_offset_x_val", "short_cta_offset_x"),
                ("short_cta_offset_y", "short_cta_offset_y_val", "short_cta_offset_y"),
                ("short_cta_sub_offset_x", "short_cta_sub_offset_x_val", "short_cta_sub_offset_x"),
                ("short_cta_sub_offset_y", "short_cta_sub_offset_y_val", "short_cta_sub_offset_y"),
                ("intro_card_offset_x", "short_intro_card_offset_x_val", "short_intro_card_offset_x"),
                ("intro_card_offset_y", "short_intro_card_offset_y_val", "short_intro_card_offset_y"),
            ):
                raw_v = proj_cfg[pk] if pk in proj_cfg else (proj_cfg[fb_pk] if fb_pk in proj_cfg else None)
                if raw_v is not None:
                    try:
                        spec[sk] = int(str(raw_v).strip().split()[0])
                    except Exception:
                        pass
            s_str = str(proj_cfg.get("short_start_str") or "").strip()
            e_str = str(proj_cfg.get("short_end_str") or "").strip()
            ps = self._parse_time_str(s_str)
            pe = self._parse_time_str(e_str)
            if ps is not None and pe is not None and pe > ps + 1.0:
                spec["start_sec"] = ps
                spec["end_sec"] = pe
                tag = f"{int(ps//60):02d}m{int(ps%60):02d}s-{int(pe//60):02d}m{int(pe%60):02d}s"
                spec["output_path"] = os.path.join(out_dir, f"{clean_title}_short_{tag}.mp4")
            short_sc = self._build_short_style_cfg(base_cfg, spec)
            for sc_k, pk, fb_pk in (
                ("watermark_offset_x", "short_watermark_offset_x_val", "short_watermark_offset_x"),
                ("watermark_offset_y", "short_watermark_offset_y_val", "short_watermark_offset_y"),
            ):
                raw_v = proj_cfg[pk] if pk in proj_cfg else (proj_cfg[fb_pk] if fb_pk in proj_cfg else None)
                if raw_v is not None:
                    try:
                        short_sc[sc_k] = int(str(raw_v).strip().split()[0])
                    except Exception:
                        pass
            short_job = {
                "visual_path": spec["visual_path"],
                "output_path": self._unique_batch_output_path(spec["output_path"]),
                "style_cfg": short_sc,
                "start_sec": spec["start_sec"],
                "end_sec": spec["end_sec"],
            }

        self.batch_queue.add_job(
            title=s_title,
            audio_path=a_path,
            visual_path=v_path,
            cd_cover_path=str(sess.get("cd_cover_path") or ""),
            lyrics_text=lrc_txt,
            output_path=self._unique_batch_output_path(os.path.join(out_dir, f"{clean_title}_rendered.mp4")),
            style_cfg=base_cfg,
            subtitles=list(subs),
            short_job=short_job,
        )

    def open_batch_queue_dialog(self):
        if self.is_rendering or self.is_aligning:
            QMessageBox.warning(self, "任務進行中", "主視窗目前正在渲染或 AI 對齊中，請等待完成或取消後再開啟批次佇列。")
            return
        dlg = BatchQueueDialog(
            queue=self.batch_queue,
            render_fn=render_mv_video,
            on_add_current=self._enqueue_current_workspace_job,
            parent=self,
        )
        dlg.exec()

    def parse_lyrics_text(self, text: str) -> List[Tuple[float, float, str]]:
        if HAS_ALIGNER:
            return parse_lyrics_with_cache(text, self.aligned_lines_cache)
        return []

    def _build_export_lines(self) -> List[dict]:
        subs, word_map = self._get_cached_subtitles()
        out = []
        for s_sec, e_sec, txt in subs:
            words = word_map.get((round(float(s_sec), 2), txt.strip()), [])
            out.append({"start": float(s_sec), "end": float(e_sec), "text": txt, "words": words})
        return out

    def _get_ass_font_name(self) -> str:
        fp = self.ent_font.text().strip()
        if fp and os.path.exists(fp):
            try:
                f = ImageFont.truetype(fp, 32)
                name = f.getname()[0]
                if name:
                    return name
            except Exception:
                pass
        return "Microsoft JhengHei"

    def export_subtitles_file(self, fmt: str = "srt"):
        if not HAS_ALIGNER:
            QMessageBox.critical(self, "模組缺少", "找不到 lyrics_aligner.py 模組。")
            return
        export_lines = self._build_export_lines()
        if not export_lines:
            QMessageBox.warning(self, "沒有時間軸", "目前歌詞欄中沒有有效時間軸！請先貼上歌詞並點擊「✨ AI 強制對齊歌詞」。")
            return
        default_name = (self.ent_song_title.text().strip() or "lyrics") + f".{fmt}"
        path, _ = QFileDialog.getSaveFileName(self, f"匯出 {fmt.upper()} 字幕檔", default_name, f"{fmt.upper()} 字幕檔 (*.{fmt})")
        if not path:
            return
        if fmt == "srt":
            content = lyrics_aligner.format_srt(export_lines)
        elif fmt == "lrc":
            content = lyrics_aligner.format_lrc(export_lines)
        else:
            W, H = get_canvas_size(self.cb_aspect.currentText())
            _, _, c_glow = get_theme_colors(self.cb_color.currentText())
            content = lyrics_aligner.format_ass(
                export_lines,
                width=W,
                height=H,
                font_name=self._get_ass_font_name(),
                font_size=int(self.cb_font_size.currentText().split()[0]),
                accent_rgb=c_glow,
                enable_glow=self.sw_glow.isChecked(),
                subtitle_effect=normalize_subtitle_effect_key(self.cb_sub_effect.currentText()),
                sub_offset_x=self.sub_offset_x_val,
                sub_offset_y=self.sub_offset_y_val,
            )
        with open(path, "w", encoding="utf-8-sig" if fmt == "ass" else "utf-8") as f:
            f.write(content)
        QMessageBox.information(self, "匯出成功", f"已成功匯出 {fmt.upper()} 字幕檔：\n{path}")

    def cancel_current_render(self):
        if self.is_rendering:
            self.cancel_render_event.set()
            self._set_status("⏹ 正在中止渲染任務...", "#F59E0B")
        if self.is_aligning:
            self.cancel_align_event.set()
            self._set_status("⏹ 正在中止 AI 對齊任務...", "#F59E0B")

    def _clean_filename(self, name: str) -> str:
        return clean_filename(name)

    def _slice_subtitles_and_words(self, subtitles, word_map, start_t: float, end_t: float):
        return slice_subtitles_and_words(subtitles, word_map, start_t, end_t)

    def _slice_export_lines_for_range(self, export_lines, start_t: float, end_t: float):
        return slice_export_lines_for_range(export_lines, start_t, end_t)

    def _build_short_job_spec(self, main_v_path: str, out_dir: str, clean_title: str, suffix: str = "short") -> dict:
        sv = self.ent_short_visual.text().strip()
        short_v = sv if (sv and os.path.exists(sv)) else main_v_path
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        tag = f"{int(s_t // 60):02d}m{int(s_t % 60):02d}s-{int(e_t // 60):02d}m{int(e_t % 60):02d}s"
        return {
            "visual_path": short_v,
            # 有指定 9:16 專屬背景時，短片改用該背景，不套用主片分鏡（與即時預覽規則一致）
            "has_dedicated_visual": bool(sv and os.path.exists(sv)),
            "start_sec": s_t,
            "end_sec": e_t,
            "output_path": os.path.join(out_dir, f"{clean_title}_{suffix}_{tag}.mp4"),
            "font_size": int(self.cb_short_fsize.currentText().split()[0]),
            "sub_backdrop": self.cb_short_backdrop.currentText(),
            "enable_cd": self.sw_short_cd.isChecked(),
            "enable_wave": self.sw_short_wave.isChecked(),
            "wave_style": self._get_effective_wave_style_key(True),
            "enable_pb": self.sw_short_pb.isChecked(),
            "enable_short_cta": self.sw_short_cta.isChecked(),
            "short_cta_style": normalize_short_cta_style_key(self.cb_short_cta_style.currentText()),
            "short_cta_timing": normalize_short_cta_timing_key(self.cb_short_cta_timing.currentText()),
            "short_cta_offset_x": self.short_cta_offset_x_val,
            "short_cta_offset_y": self.short_cta_offset_y_val,
            "short_cta_sub_offset_x": self.short_cta_sub_offset_x_val,
            "short_cta_sub_offset_y": self.short_cta_sub_offset_y_val,
            "fade_sec": 0.8 if self.sw_short_fade.isChecked() else 0.0,
            "cd_offset_x": self.short_cd_offset_x_val,
            "cd_offset_y": self.short_cd_offset_y_val,
            "pb_offset_x": self.short_pb_offset_x_val,
            "pb_offset_y": self.short_pb_offset_y_val,
            "sub_offset_x": self.short_sub_offset_x_val,
            "sub_offset_y": self.short_sub_offset_y_val,
            "wave_offset_y": self.short_wave_offset_y_val,
            "intro_card_offset_x": self.short_intro_card_offset_x_val,
            "intro_card_offset_y": self.short_intro_card_offset_y_val,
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
        }

    def _collect_render_style_cfg(self) -> dict:
        fps = parse_fps_value(self.cb_fps.currentText(), 30)
        return {
            **self._prelude_settings(),
            "aspect_ratio": normalize_aspect_key(self.cb_aspect.currentText()),
            "wave_style": normalize_wave_style_key(self.cb_wave_style.currentText()),
            "wave_color": normalize_color_key(self.cb_color.currentText()),
            "font_size": parse_font_size_int(self.cb_font_size.currentText(), 50),
            "custom_font": self.ent_font.text().strip(),
            "subtitle_effect": normalize_subtitle_effect_key(self.cb_sub_effect.currentText()),
            "sub_backdrop": normalize_sub_backdrop_key(self.cb_sub_backdrop.currentText()),
            "enable_glow": self.sw_glow.isChecked(),
            "enable_section_styles": self.sw_section_styles.isChecked() if hasattr(self, "sw_section_styles") else False,
            "bilingual_sub_color": label_to_key("bilingual_sub_color", self.cb_bilingual_color.currentText(), "soft_white") if hasattr(self, "cb_bilingual_color") else "soft_white",
            "color_grade": label_to_key("color_grade", self.cb_color_grade.currentText(), "none") if hasattr(self, "cb_color_grade") else "none",
            "enable_beat_chroma": self.sw_beat_chroma.isChecked() if hasattr(self, "sw_beat_chroma") else False,
            "enable_gpu": self.sw_gpu.isChecked(),
            "enable_loudnorm": self.sw_loudnorm.isChecked(),
            "enable_watermark": self.sw_watermark.isChecked(),
            "watermark_path": self.ent_watermark.text().strip(),
            "watermark_size_pct": self.sl_wm_size.value(),
            "watermark_opacity": self.sl_wm_opacity.value(),
            "watermark_offset_x": self.watermark_offset_x_val,
            "watermark_offset_y": self.watermark_offset_y_val,
            "enable_cd": self.sw_cd.isChecked(),
            "cd_diameter": CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200),
            "enable_wave": self.sw_wave.isChecked(),
            "wave_width_pct": self.sl_wave_width.value() if hasattr(self, "sl_wave_width") else 86,
            "enable_pb": self.sw_pb.isChecked(),
            "enable_subtitles": self.sw_subtitles.isChecked() if hasattr(self, "sw_subtitles") else True,
            "enable_short_cta": self.sw_short_cta.isChecked(),
            "short_cta_style": normalize_short_cta_style_key(self.cb_short_cta_style.currentText()),
            "short_cta_timing": normalize_short_cta_timing_key(self.cb_short_cta_timing.currentText()),
            "short_cta_offset_x": self.short_cta_offset_x_val,
            "short_cta_offset_y": self.short_cta_offset_y_val,
            "short_cta_sub_offset_x": self.short_cta_sub_offset_x_val,
            "short_cta_sub_offset_y": self.short_cta_sub_offset_y_val,
            "bg_dim": self.sl_dim.value(),
            "bg_blur": self.sl_blur.value(),
            "bg_motion": normalize_bg_motion_key(self.cb_bg_motion.currentText()),
            "video_loop_mode": loop_key(self.cb_video_loop.currentText()) if hasattr(self,"cb_video_loop") else "crossfade",
            "particle_style": normalize_particle_style_key(self.cb_particle_style.currentText()),
            "storyboard_transition": normalize_storyboard_transition_key(self.cb_storyboard_transition.currentText()),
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
            "bpm": int(round(float((getattr(self, "rhythm_data", None) or {}).get("bpm") or 0))),
            "total_duration_sec": float(getattr(self, "audio_duration", 0.0) or 0.0),
            "poster_brand_left": self.ent_poster_brand_left.text().strip() if hasattr(self, "ent_poster_brand_left") else "",
            "poster_brand_right": self.ent_poster_brand_right.text().strip() if hasattr(self, "ent_poster_brand_right") else "",
            "poster_subtitle": self.ent_poster_subtitle.text().strip() if hasattr(self, "ent_poster_subtitle") else "",
            "enable_kinetic_chorus": self.sw_kinetic_chorus.isChecked(),
            "ending_effect": normalize_ending_effect_key(self.cb_ending_effect.currentText()),
            "enable_ending_sfx": self.sw_ending_sfx.isChecked(),
            "ending_sfx_path": self.ent_ending_sfx.text().strip(),
            "enable_end_black_tail": self.sw_end_black_tail.isChecked(),
            "intro_video_path": self.ent_intro_video.text().strip() if hasattr(self, "ent_intro_video") else "",
            "outro_video_path": self.ent_outro_video.text().strip() if hasattr(self, "ent_outro_video") else "",
            "cd_offset_x": self.cd_offset_x_val,
            "cd_offset_y": self.cd_offset_y_val,
            "wave_offset_y": self.wave_offset_y_val,
            "pb_offset_x": self.pb_offset_x_val,
            "pb_offset_y": self.pb_offset_y_val,
            "sub_offset_x": self.sub_offset_x_val,
            "sub_offset_y": self.sub_offset_y_val,
            "intro_card_offset_x": self.intro_card_offset_x_val,
            "intro_card_offset_y": self.intro_card_offset_y_val,
            "fps": fps,
            "quality_mode": label_to_key("quality_mode", self.cb_quality.currentText(), "hq"),
            "aligned_lines_cache": list(self.aligned_lines_cache),
            "storyboard_paths": list(self.storyboard_paths),
            "storyboard_items": [dict(it) for it in self.storyboard_items],
            "storyboard_duration": self.audio_duration,
            "storyboard_rhythm": {k:list((self.rhythm_data or {}).get(k) or []) for k in ("beats","section_cuts")},
        }

    def _build_short_style_cfg(self, base_cfg: dict, spec: dict) -> dict:
        sc = dict(base_cfg)
        sc["aspect_ratio"] = "9:16"
        sc["clip_relative_background"] = True
        sc["font_size"] = spec["font_size"]
        sc["sub_backdrop"] = normalize_sub_backdrop_key(spec["sub_backdrop"])
        sc["enable_cd"] = spec["enable_cd"]
        sc["enable_wave"] = spec["enable_wave"]
        if spec.get("wave_style"):
            sc["wave_style"] = normalize_wave_style_key(spec["wave_style"])
        sc["enable_pb"] = spec["enable_pb"]
        sc["enable_subtitles"] = True
        sc["enable_short_cta"] = spec.get("enable_short_cta", False)
        sc["short_cta_style"] = spec.get("short_cta_style", "youtube_red")
        sc["short_cta_timing"] = spec.get("short_cta_timing", "ending")
        sc["short_cta_offset_x"] = spec.get("short_cta_offset_x", 0)
        sc["short_cta_offset_y"] = spec.get("short_cta_offset_y", 0)
        sc["short_cta_sub_offset_x"] = spec.get("short_cta_sub_offset_x", 0)
        sc["short_cta_sub_offset_y"] = spec.get("short_cta_sub_offset_y", 0)
        sc["fade_sec"] = spec.get("fade_sec", 0.0)
        sc["cd_offset_x"] = spec.get("cd_offset_x", 0)
        sc["cd_offset_y"] = spec.get("cd_offset_y", 0)
        sc["wave_offset_y"] = spec.get("wave_offset_y", 0)
        sc["pb_offset_x"] = spec.get("pb_offset_x", 0)
        sc["pb_offset_y"] = spec.get("pb_offset_y", 0)
        sc["sub_offset_x"] = spec.get("sub_offset_x", 0)
        sc["sub_offset_y"] = spec.get("sub_offset_y", 0)
        sc["watermark_offset_x"] = self.short_watermark_offset_x_val
        sc["watermark_offset_y"] = self.short_watermark_offset_y_val
        sc["intro_card_offset_x"] = spec.get("intro_card_offset_x", self.short_intro_card_offset_x_val)
        sc["intro_card_offset_y"] = spec.get("intro_card_offset_y", self.short_intro_card_offset_y_val)
        # 9:16 短片 Remotion 開關、模板、字體與右上角頻道 Logo 完全獨立於 16:9 主片
        sc["use_remotion_renderer"] = bool(spec.get("short_use_remotion", False))
        sc["remotion_template"] = str(spec.get("short_remotion_template", "luxury_card") or "luxury_card")
        sc["remotion_font"] = str(spec.get("short_remotion_font", "shippori_mincho") or "shippori_mincho")
        if str(spec.get("short_brand_left") or "").strip():
            sc["poster_brand_left"] = str(spec.get("short_brand_left") or "").strip()
        if str(spec.get("short_brand_right") or "").strip():
            sc["poster_brand_right"] = str(spec.get("short_brand_right") or "").strip()
        if str(spec.get("short_subtitle") or "").strip():
            sc["poster_subtitle"] = str(spec.get("short_subtitle") or "").strip()
        sc["brand_right_logo_path"] = str(spec.get("short_brand_logo_path") or "").strip()
        sc["remotion_bg_blur"] = int(spec.get("short_remotion_bg_blur", 18))
        sc["enable_prelude"] = False
        sc["intro_video_path"] = ""
        sc["outro_video_path"] = ""
        if spec.get("has_dedicated_visual"):
            sc["storyboard_items"] = []
            sc["storyboard_paths"] = []
        return sc

    def _execute_preflight_jump(self, action: str, payload):
        """依輸出健檢對話框的「跳到那裡」指令，直接跳轉到出錯的歌詞行、分頁或 9:16 預覽。"""
        tab_idx_map = {"studio": 0, "visual": 1, "layout": 2, "shorts": 3}
        if action == "lyric_line" and payload is not None:
            ln = int(payload)
            self._switch_tab("studio", 0)
            self.txt_lyrics.scroll_to_line(ln)
            blk = self.txt_lyrics.document().findBlockByNumber(ln - 1)
            if blk.isValid() and HAS_ALIGNER:
                ts = lyrics_aligner.extract_line_timestamp(blk.text())
                if ts is not None:
                    self.seek_to(max(0.0, ts - 0.30))
            self._set_status(f"🎯 已跳至第 {ln} 行歌詞位置供檢核修正", "#22D3EE")
        elif action == "short_preview":
            self._switch_tab("shorts", 3)
            self.set_preview_mode("short")
            self._set_status("📱 已切換至 9:16 短片預覽，可直接拖曳元件回到安全區", "#34D399")
        elif action == "storyboard_editor":
            self._switch_tab("studio", 0)
            self.open_storyboard_editor()
        elif action == "tab":
            t_key = str(payload or "studio")
            self._switch_tab(t_key, tab_idx_map.get(t_key, 0))
            self._set_status("🎯 已跳至對應設定分頁供調整", "#22D3EE")

    def _run_preflight_and_confirm(
        self,
        include_main: bool,
        include_short: bool,
        fast_burn: bool = False,
    ) -> str:
        """執行輸出前自動健檢並彈出 PreflightDialog；回傳 'proceed' 或 'cancel'。"""
        self._get_cached_subtitles()
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        sv_path = self.ent_short_visual.text().strip()
        effective_v = (sv_path if (sv_path and os.path.exists(sv_path)) else v_path) if (include_short and not include_main) else v_path

        style_cfg = self._collect_render_style_cfg()
        s_t, e_t = self._get_short_time_range(self.audio_duration)
        short_cfg = None
        if include_short:
            spec = self._build_short_job_spec(v_path, self.ent_output_dir.text().strip(), "check", suffix="short")
            short_cfg = self._build_short_style_cfg(style_cfg, spec)

        bg_img = self.cached_short_bg_raw if (include_short and not include_main and self.cached_short_bg_raw is not None) else self.cached_bg_raw
        report = run_export_preflight(
            audio_path=a_path,
            visual_path=effective_v,
            audio_duration=float(self.audio_duration),
            subtitles_with_ln=self._cached_subs_with_ln,
            unmatched_lines=self.unmatched_lines,
            style_cfg=style_cfg,
            cd_cover_path=self.ent_cd_cover.text().strip(),
            short_visual_path=sv_path,
            storyboard_items=self.storyboard_items,
            include_main=include_main,
            include_short=include_short,
            short_range=(s_t, e_t),
            short_cfg=short_cfg,
            extra_short_clips=self._get_normalized_extra_shorts() if hasattr(self, "_get_normalized_extra_shorts") else list(getattr(self, "extra_short_clips", None) or ()),
            bg_preview_image=bg_img,
            fast_burn=fast_burn,
        )

        from core.preflight import PreflightIssue
        from core.remotion_bridge import is_remotion_available

        needs_remotion = (include_main and bool(style_cfg.get("use_remotion_renderer"))) or (
            include_short and bool((short_cfg or {}).get("use_remotion_renderer"))
        )
        if needs_remotion:
            if fast_burn:
                report.issues.insert(
                    0,
                    PreflightIssue(
                        severity="warning",
                        code="remotion_fast_burn_unsupported",
                        title="極速燒錄不套用 Remotion 商業排版",
                        detail="「極速直壓」僅執行純字幕快速燒錄，不會套用商業排版；若要輸出商業排版影片請改按「高畫質合成」。",
                    ),
                )
            elif not is_remotion_available():
                report.issues.insert(
                    0,
                    PreflightIssue(
                        severity="error",
                        code="remotion_not_ready",
                        title="Remotion 商業排版引擎尚未完成安裝",
                        detail="找不到 remotion_renderer/node_modules（或本機 Node.js/npx），無法以商業排版算圖。請先在 remotion_renderer 目錄執行 npm install，或先關閉商業排版開關。",
                    ),
                )

        if include_main and bool(style_cfg.get("enable_prelude")):
            from core.cinematic.prelude import frames_before_lyrics, images_for

            ms_t, me_t = self._get_main_trim_range() if hasattr(self, "_get_main_trim_range") else (0.0, None)
            fps_val = int(style_cfg.get("fps") or 30)
            gap_val = float(style_cfg.get("prelude_gap", 1.0))
            subs_raw = [(s, e, t) for s, e, t, *_ in (self._cached_subs_with_ln or [])]
            if frames_before_lyrics(subs_raw, gap_val, fps_val, ms_t, me_t) > 0:
                try:
                    images_for(style_cfg, a_path, v_path)
                except ValueError as exc:
                    report.issues.insert(
                        0,
                        PreflightIssue(
                            severity="error",
                            code="prelude_images_missing",
                            title="前奏動畫圖片設定無效",
                            detail=str(exc),
                        ),
                    )

        dlg = PreflightDialog(report, allow_10s_preview=False, parent=self)
        if dlg.exec() != PreflightDialog.DialogCode.Accepted:
            return "cancel"
        if dlg.result_action == "jump" and dlg.jump_spec:
            self._execute_preflight_jump(*dlg.jump_spec)
            return "cancel"
        return "proceed" if dlg.result_action == "proceed" else "cancel"

    def export_prelude(self):
        from pathlib import Path
        from core.cinematic.prelude import frames_before_lyrics, images_for

        if self.is_aligning or self.is_rendering:
            return
        subs = self.parse_lyrics_text(self.txt_lyrics.toPlainText())
        start, end = self._get_main_trim_range()
        fps = parse_fps_value(self.cb_fps.currentText(), 30)
        cfg = self._prelude_settings()
        count = frames_before_lyrics(subs, cfg["prelude_gap"], fps, start, end)
        if not count:
            QMessageBox.warning(self, "沒有可用前奏", "請先對齊歌詞，並確認主片起點加上預留秒數早於首句歌詞。")
            return
        audio = self.ent_audio.text().strip()
        cfg["storyboard_items"] = [s for s in self.storyboard_items if not s.get("fill")]
        try:
            images = images_for(cfg, audio, self.ent_visual.text().strip())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "前奏圖片", str(exc))
            return
        title = self.ent_song_title.text().strip() or Path(audio).stem or "前奏"
        from core.cinematic.jobs import video_name
        from core.cinematic.prelude import style_options
        default = images[0].parent / video_name(Path(audio).stem or title, cfg["prelude_style"])
        name, _ = QFileDialog.getSaveFileName(self, "輸出無聲前奏", str(default), "MP4 (*.mp4)")
        if not name:
            return
        dest = Path(name)
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)

        def worker():
            def report(pct, message):
                self._signals.progress.emit(pct, message, "#38BDF8")
            try:
                from core.cinematic.opener import opener
                with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
                    tmp = Path(folder) / "prelude.mp4"
                    opener(images, title, tmp, count, fps, report, self.cancel_render_event,
                           **style_options(cfg, audio, start))
                    if self.cancel_render_event.is_set():
                        raise InterruptedError
                    tmp.replace(dest)
                report(100, f"無聲前奏已輸出至 {dest}")
            except InterruptedError:
                self._signals.renderCancelled.emit("已取消前奏輸出")
            except Exception as exc:
                self._signals.renderError.emit("前奏輸出失敗", str(exc))
            finally:
                self._signals.workerFinished.emit("render")

        self._start_bg_thread(target=worker, name="dreamer-prelude")

    def _start_bg_thread(self, target, args=(), name=None):
        """啟動並追蹤背景工作執行緒，便於關閉視窗時安全等待退出。"""
        lock = getattr(self, "_bg_threads_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._bg_threads_lock = lock
        active = getattr(self, "_active_bg_threads", None)
        if active is None:
            active = set()
            self._active_bg_threads = active

        def _wrapped():
            me = threading.current_thread()
            try:
                target(*args)
            finally:
                with lock:
                    active.discard(me)

        t = threading.Thread(target=_wrapped, name=name, daemon=True)
        with lock:
            active.add(t)
            try:
                t.start()
            except RuntimeError:
                active.discard(t)
                raise
        return t

    def _join_bg_threads(self, timeout_sec: float = 3.0):
        """關閉視窗前在有限時間內等待已取消的背景執行緒收尾。"""
        lock = getattr(self, "_bg_threads_lock", None)
        active = getattr(self, "_active_bg_threads", None)
        if lock is None:
            return True
        with lock:
            threads = list(active)
        deadline = time.monotonic() + max(0.0, float(timeout_sec))
        for t in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if t is not threading.current_thread():
                t.join(timeout=remaining)
        with lock:
            return not active

    def start_preview_10s_thread(self, force_short: Optional[bool] = None):
        """自動挑選第一段副歌 10 秒精華，快速渲染試看檔並直接開啟播放！"""
        if self.is_aligning or self.is_rendering:
            return
        use_short = (self.preview_mode == "short") if force_short is None else bool(force_short)
        a_path = self.ent_audio.text().strip()
        sv = self.ent_short_visual.text().strip()
        v_path = (sv if (use_short and sv and os.path.exists(sv)) else self.ent_visual.text().strip())
        if not a_path or not os.path.exists(a_path):
            QMessageBox.critical(self, "素材缺少", "請先選擇有效的音樂檔案！")
            return
        if not v_path or not os.path.exists(v_path):
            QMessageBox.critical(self, "素材缺少", "請先選擇有效的背景圖片或影片！")
            return

        self.stop_preview_playback()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)

        import tempfile
        s_title = self.ent_song_title.text().strip()
        clean_title = self._clean_filename(s_title if s_title else "MV_Preview")
        base_cfg = self._collect_render_style_cfg()

        if use_short:
            s_rng, e_rng = self._get_short_time_range(self.audio_duration)
            ps, pe = suggest_preview_10s_range(self.rhythm_data, self.audio_duration, clip_start=s_rng, clip_end=e_rng, preview_len=10.0)
            spec = self._build_short_job_spec(v_path, tempfile.gettempdir(), clean_title, suffix="preview10s")
            cfg = self._build_short_style_cfg(base_cfg, spec)
            mode_tag = "9:16 副歌"
        else:
            ps, pe = suggest_preview_10s_range(self.rhythm_data, self.audio_duration, clip_start=0.0, clip_end=None, preview_len=10.0)
            cfg = dict(base_cfg)
            mode_tag = "主片副歌"

        cfg["enable_prelude"] = False
        cfg["quality_mode"] = "fast"
        cfg["enable_end_black_tail"] = False
        out_path = os.path.join(tempfile.gettempdir(), f"Dreamer_10s試看_{clean_title}.mp4")

        self._set_status(
            f"🎬 正在快速渲染 10 秒{mode_tag}試看（{self._format_mmss_short(ps)} ~ {self._format_mmss_short(pe)}）...",
            "#22D3EE",
        )
        self._start_bg_thread(
            target=self._process_jobs_worker,
            args=(a_path, self.ent_cd_cover.text().strip(), s_title, self.txt_lyrics.toPlainText().strip(), [
                {
                    "label": f"🎬 10秒{mode_tag}試看",
                    "visual_path": v_path,
                    "output_path": out_path,
                    "style_cfg": cfg,
                    "start_sec": ps,
                    "end_sec": pe,
                    "prog_range": (0.0, 100.0),
                    "is_preview_10s": True,
                }
            ]),
            name="dreamer-preview-10s",
        )

    def _parse_range(self, start, end):
        from core.clip_track import parse_clock
        a = parse_clock(start or "0")
        b = parse_clock(end) if end else None
        duration = self.audio_duration
        if duration > .5 and (a > duration - .5 or (b is not None and b > duration + .005)):
            raise ValueError("主片時間超出歌曲範圍")
        if b is not None and b - a < .499:
            raise ValueError("主片終點須比起點晚至少 0.5 秒")
        return a, b

    def _get_main_trim_range(self) -> Tuple[float, Optional[float]]:
        if not hasattr(self, "ent_main_trim_start"):
            return 0.0, None
        fields = self.ent_main_trim_start, self.ent_main_trim_end
        if not any(f.hasFocus() and f.isModified() for f in fields):
            try:
                return self._parse_range(*(f.text().strip() for f in fields))
            except ValueError:
                pass
        try:
            return self._parse_range(*self._accepted_trim[:2])
        except ValueError:
            return 0.0, None

    def start_fast_burn_thread(self):
        if not HAS_ALIGNER or self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        if self._run_preflight_and_confirm(include_main=True, include_short=self.sw_dual_short.isChecked(), fast_burn=True) != "proceed":
            return
        export_lines = self._build_export_lines()
        if not export_lines:
            QMessageBox.critical(self, "沒有時間軸", "歌詞欄還沒有時間軸！請先按「✨ AI 強制對齊歌詞」。")
            return

        self.stop_preview_playback()
        self.save_last_config()
        W, H = get_canvas_size(self.cb_aspect.currentText())
        fps = int(self.cb_fps.currentText().replace("fps", "").split()[0])
        clean_title = self._clean_filename(self.ent_song_title.text().strip() or "MV_Subtitled")
        output_path = os.path.join(out_dir, f"{clean_title}_fastsub.mp4")

        _, _, c_glow = get_theme_colors(self.cb_color.currentText())
        trim_s, trim_e = self._get_main_trim_range()
        main_burn_lines = export_lines if (not hasattr(self, "sw_subtitles") or self.sw_subtitles.isChecked()) else []
        if main_burn_lines and (trim_s > 0.0 or trim_e is not None):
            eff_end = trim_e if trim_e is not None else (self.audio_duration if self.audio_duration > 0.5 else 36000.0)
            main_burn_lines = self._slice_export_lines_for_range(main_burn_lines, trim_s, eff_end)
        main_clip_dur = (
            max(1.0, (trim_e if trim_e is not None else self.audio_duration) - trim_s)
            if (trim_s > 0.0 or trim_e is not None) and (trim_e is not None or self.audio_duration > 0.5)
            else None
        )
        ass_content = lyrics_aligner.format_ass(
            main_burn_lines,
            width=W,
            height=H,
            font_name=self._get_ass_font_name(),
            font_size=int(self.cb_font_size.currentText().split()[0]),
            accent_rgb=c_glow,
            enable_glow=self.sw_glow.isChecked(),
            subtitle_effect=self.cb_sub_effect.currentText(),
            sub_offset_x=self.sub_offset_x_val,
            sub_offset_y=self.sub_offset_y_val,
        )

        short_fast_jobs: List[dict] = []
        if self.sw_dual_short.isChecked():
            spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short_fastsub")
            sliced_lines = self._slice_export_lines_for_range(export_lines, spec["start_sec"], spec["end_sec"])
            short_ass = lyrics_aligner.format_ass(
                sliced_lines,
                width=1080,
                height=1920,
                font_name=self._get_ass_font_name(),
                font_size=spec["font_size"],
                accent_rgb=c_glow,
                enable_glow=self.sw_glow.isChecked(),
                subtitle_effect=normalize_subtitle_effect_key(self.cb_sub_effect.currentText()),
                sub_offset_x=spec["sub_offset_x"],
                sub_offset_y=spec["sub_offset_y"],
            )
            short_fast_jobs.append({
                "visual_path": spec["visual_path"],
                "output_path": spec["output_path"],
                "ass_content": short_ass,
                "start_sec": spec["start_sec"],
                "clip_dur": max(1.0, spec["end_sec"] - spec["start_sec"]),
                "fade_sec": spec["fade_sec"],
            })
            extras = self._get_normalized_extra_shorts() if hasattr(self, "_get_normalized_extra_shorts") else list(getattr(self, "extra_short_clips", None) or ())
            for idx_ex, ex_item in enumerate(extras, start=2):
                es = float(ex_item["start"]) if isinstance(ex_item, dict) else float(ex_item[0])
                ee = float(ex_item["end"]) if isinstance(ex_item, dict) else float(ex_item[1])
                ex_vp = str(ex_item.get("visual_path") or "").strip() if isinstance(ex_item, dict) else ""
                eff_vp = ex_vp if (ex_vp and os.path.exists(ex_vp)) else spec["visual_path"]
                ex_lines = self._slice_export_lines_for_range(export_lines, es, ee)
                ex_ass = lyrics_aligner.format_ass(
                    ex_lines,
                    width=1080,
                    height=1920,
                    font_name=self._get_ass_font_name(),
                    font_size=spec["font_size"],
                    accent_rgb=c_glow,
                    enable_glow=self.sw_glow.isChecked(),
                    subtitle_effect=normalize_subtitle_effect_key(self.cb_sub_effect.currentText()),
                    sub_offset_x=spec["sub_offset_x"],
                    sub_offset_y=spec["sub_offset_y"],
                )
                tag = f"{int(es // 60):02d}m{int(es % 60):02d}s-{int(ee // 60):02d}m{int(ee % 60):02d}s"
                short_fast_jobs.append({
                    "visual_path": eff_vp,
                    "output_path": os.path.join(out_dir, f"{clean_title}_short_fastsub_{idx_ex:02d}_{tag}.mp4"),
                    "ass_content": ex_ass,
                    "start_sec": es,
                    "clip_dur": max(1.0, ee - es),
                    "fade_sec": spec["fade_sec"],
                })

        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        if len(short_fast_jobs) > 1:
            self._set_status(f"🚀 啟動多重極速燒錄（整首主片 + {len(short_fast_jobs)} 支 9:16 短影音）...", "#F59E0B")
        elif short_fast_jobs:
            self._set_status("🚀 啟動雙重極速燒錄（整首主片 + 9:16 短影音）...", "#F59E0B")
        else:
            self._set_status("🚀 啟動 FFmpeg 極速燒錄引擎...", "#F59E0B")

        self._start_bg_thread(
            target=self._run_fast_burn,
            args=(
                a_path,
                v_path,
                output_path,
                ass_content,
                W,
                H,
                fps,
                label_to_key("quality_mode", self.cb_quality.currentText(), "hq"),
                self.sw_gpu.isChecked(),
                self.sl_dim.value(),
                normalize_bg_motion_key(self.cb_bg_motion.currentText()),
                short_fast_jobs if short_fast_jobs else None,
                self.sw_loudnorm.isChecked(),
                trim_s,
                main_clip_dur,
                (self._collect_render_style_cfg(), self.ent_song_title.text().strip(), self.parse_lyrics_text(self.txt_lyrics.toPlainText())),
            ),
            name="dreamer-fast-burn",
        )

    def _run_fast_burn(self, a_path, v_path, output_path, ass_content, W, H, fps, quality_mode, use_gpu, bg_dim, bg_motion="呼吸微縮放 (推薦)", short_fast_job=None, enable_loudnorm=False, main_start_sec=0.0, main_clip_dur=None, prelude=None):
        if isinstance(short_fast_job, list):
            short_jobs_list = [j for j in short_fast_job if j]
        elif isinstance(short_fast_job, dict):
            short_jobs_list = [short_fast_job]
        else:
            short_jobs_list = []
        has_short = bool(short_jobs_list)

        def _on_main(pct, msg):
            mapped = pct * 0.65 if has_short else pct
            prefix = f"[1/{1 + len(short_jobs_list)} 主片] " if has_short else ""
            self._signals.progress.emit(mapped, f"{prefix}{msg}", "#34D399")

        mixed_temp_wav: Optional[str] = None
        try:
            eff_a_path = a_path
            from core.audio_mixer import is_mix_active, needs_stems, normalize_audio_mix_config, render_mixed_audio_wav
            mix_cfg = normalize_audio_mix_config(getattr(self, "audio_mix_cfg", None))
            if is_mix_active(mix_cfg):
                v_stem, i_stem = None, None
                if needs_stems(mix_cfg):
                    from core.audio_io import separate_stems_demucs
                    self._signals.progress.emit(3.0, "🎤 正在以 Demucs 準備人聲／伴奏雙軌進行混音...", "#38BDF8")
                    v_stem, i_stem = separate_stems_demucs(a_path)
                self._signals.progress.emit(6.0, "🎚️ 正在渲染 DAW 雙軌混音與時間軸音量曲線...", "#38BDF8")
                import tempfile
                import uuid
                mixed_temp_wav = os.path.join(tempfile.gettempdir(), f"dreamer_mix_{uuid.uuid4().hex[:10]}.wav")
                render_mixed_audio_wav(
                    audio_path=a_path,
                    mix_cfg=mix_cfg,
                    out_wav_path=mixed_temp_wav,
                    vocals_path=v_stem,
                    inst_path=i_stem,
                    bg_video_path=v_path,
                )
                eff_a_path = mixed_temp_wav

            lyrics_aligner.fast_burn_subtitles_ffmpeg(
                audio_path=eff_a_path,
                visual_path=v_path,
                output_path=output_path,
                ass_content=ass_content,
                width=W,
                height=H,
                fps=fps,
                quality_mode=quality_mode,
                use_gpu=use_gpu,
                bg_dim_pct=bg_dim,
                bg_motion=bg_motion,
                start_sec=float(main_start_sec or 0.0),
                clip_dur=main_clip_dur,
                enable_loudnorm=enable_loudnorm,
                cancel_event=self.cancel_render_event,
                progress_callback=_on_main,
            )
            if prelude and prelude[0].get("enable_prelude"):
                from core.cinematic.prelude import apply_external
                cfg, title, subs = prelude
                apply_external(
                    output_path,
                    dict(cfg, width=W, height=H, fps=fps),
                    a_path,
                    v_path,
                    title,
                    subs,
                    main_start_sec,
                    main_start_sec + main_clip_dur if main_clip_dur else None,
                    lambda pct, msg: _on_main(99, msg),
                    self.cancel_render_event,
                )
            outputs = [output_path]
            if short_jobs_list:
                n_sh = len(short_jobs_list)
                span_sh = 35.0 / float(max(1, n_sh))
                for idx_sh, sj in enumerate(short_jobs_list):
                    p_base = 65.0 + idx_sh * span_sh
                    lbl_sh = f"[{idx_sh + 2}/{n_sh + 1} 9:16短片 S{idx_sh + 1}]" if n_sh > 1 else "[2/2 9:16短片]"

                    def _on_short_i(pct, msg, _pb=p_base, _sp=span_sh, _lb=lbl_sh):
                        self._signals.progress.emit(_pb + pct * (_sp / 100.0), f"{_lb} {msg}", "#38BDF8")

                    lyrics_aligner.fast_burn_subtitles_ffmpeg(
                        audio_path=eff_a_path,
                        visual_path=sj["visual_path"],
                        output_path=sj["output_path"],
                        ass_content=sj["ass_content"],
                        width=1080,
                        height=1920,
                        fps=fps,
                        quality_mode=quality_mode,
                        use_gpu=use_gpu,
                        bg_dim_pct=bg_dim,
                        bg_motion=bg_motion,
                        start_sec=sj["start_sec"],
                        clip_relative_background=True,
                        clip_dur=sj["clip_dur"],
                        fade_sec=sj.get("fade_sec", 0.0),
                        enable_loudnorm=enable_loudnorm,
                        cancel_event=self.cancel_render_event,
                        progress_callback=_on_short_i,
                    )
                    outputs.append(sj["output_path"])
            title_ok = "多重極速直壓完成" if len(outputs) > 2 else ("雙重極速直壓完成" if len(outputs) > 1 else "極速直壓完成")
            self._signals.renderDone.emit(title_ok, outputs)
        except InterruptedError:
            self._signals.renderCancelled.emit("⏹ 已取消極速壓製")
        except Exception as e:
            logger.exception("FFmpeg 極速燒錄失敗")
            self._signals.renderError.emit("壓製失敗", str(e))
        finally:
            if mixed_temp_wav and os.path.isfile(mixed_temp_wav):
                try:
                    os.remove(mixed_temp_wav)
                except OSError:
                    pass
            self._signals.workerFinished.emit("render")

    def _build_all_short_jobs(
        self,
        base_cfg: dict,
        v_path: str,
        out_dir: str,
        clean_title: str,
        prog_start: float = 0.0,
        prog_end: float = 100.0,
        is_short_only: bool = False,
    ) -> List[dict]:
        """建立 1 支主 9:16 切片 ＋ 所有額外排程的多段精華 9:16 切片任務（各自支援獨立影片/圖片背景）。"""
        spec = self._build_short_job_spec(v_path, out_dir, clean_title, suffix="short")
        short_cfg = self._build_short_style_cfg(base_cfg, spec)
        extras = (
            self._get_normalized_extra_shorts()
            if hasattr(self, "_get_normalized_extra_shorts")
            else list(getattr(self, "extra_short_clips", None) or ())
        )
        total_n = 1 + len(extras)
        span = (prog_end - prog_start) / float(max(1, total_n))
        jobs = [
            {
                "label": f"📱 9:16 短影音 [1/{total_n}]" if total_n > 1 else ("📱 9:16 短影音切片" if is_short_only else "[2/2 9:16短片]"),
                "visual_path": spec["visual_path"],
                "output_path": spec["output_path"],
                "style_cfg": short_cfg,
                "start_sec": spec["start_sec"],
                "end_sec": spec["end_sec"],
                "prog_range": (prog_start, prog_start + span),
                "is_short_only": is_short_only,
            }
        ]
        for idx, ex_item in enumerate(extras, start=2):
            if isinstance(ex_item, dict):
                es = float(ex_item.get("start", 0.0))
                ee = float(ex_item.get("end", es + 30.0))
                elbl = str(ex_item.get("label") or f"S{idx}")
                ex_vp = str(ex_item.get("visual_path") or "").strip()
            else:
                es, ee, elbl = float(ex_item[0]), float(ex_item[1]), str(ex_item[2])
                ex_vp = ""
            p0 = prog_start + span * (idx - 1)
            p1 = prog_start + span * idx
            tag = f"{int(es // 60):02d}m{int(es % 60):02d}s-{int(ee // 60):02d}m{int(ee % 60):02d}s"
            out_p = os.path.join(out_dir, f"{clean_title}_short_{idx:02d}_{tag}.mp4")
            clip_cfg = dict(short_cfg)
            if ex_vp and os.path.exists(ex_vp):
                eff_visual = ex_vp
                clip_cfg["storyboard_items"] = []
                clip_cfg["storyboard_paths"] = []
            else:
                eff_visual = spec["visual_path"]
            jobs.append({
                "label": f"📱 9:16 短影音 [{idx}/{total_n} · {elbl}]",
                "visual_path": eff_visual,
                "output_path": out_p,
                "style_cfg": clip_cfg,
                "start_sec": float(es),
                "end_sec": float(ee),
                "prog_range": (p0, p1),
                "is_short_only": is_short_only,
            })
        return jobs

    def start_short_only_thread(self):
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        sv = self.ent_short_visual.text().strip()
        v_path = sv if (sv and os.path.exists(sv)) else self.ent_visual.text().strip()
        if self._run_preflight_and_confirm(include_main=False, include_short=True, fast_burn=False) != "proceed":
            return

        self.stop_preview_playback()
        self.save_last_config()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        self._set_status("📱 啟動 9:16 直式短影音切片渲染...", "#38BDF8")

        s_title = self.ent_song_title.text().strip()
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        clean_title = self._clean_filename(s_title if s_title else "MV_Rendered")
        base_cfg = self._collect_render_style_cfg()
        short_jobs = self._build_all_short_jobs(
            base_cfg, v_path, out_dir, clean_title,
            prog_start=0.0, prog_end=100.0, is_short_only=True,
        )
        if len(short_jobs) > 1:
            self._set_status(f"📱 啟動 {len(short_jobs)} 支 9:16 直式短影音切片渲染...", "#38BDF8")

        self._start_bg_thread(
            target=self._process_jobs_worker,
            args=(a_path, self.ent_cd_cover.text().strip(), s_title, self.txt_lyrics.toPlainText().strip(), short_jobs),
            name="dreamer-short-render",
        )

    def start_processing_thread(self):
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        v_path = self.ent_visual.text().strip()
        cd_path = self.ent_cd_cover.text().strip()
        s_title = self.ent_song_title.text().strip()
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        lyrics_text = self.txt_lyrics.toPlainText().strip()
        dual_on = self.sw_dual_short.isChecked()

        if self._run_preflight_and_confirm(include_main=True, include_short=dual_on, fast_burn=False) != "proceed":
            return

        self.stop_preview_playback()
        self.save_last_config()
        self.cancel_render_event.clear()
        self.is_rendering = True
        self._set_busy(True)
        self.progress_bar.setValue(0)

        clean_title = self._clean_filename(s_title if s_title else "MV_Rendered")
        style_cfg = self._collect_render_style_cfg()
        trim_s, trim_e = self._get_main_trim_range()

        jobs = [
            {
                "label": "[1/2 整首主片]" if dual_on else "高畫質 MV",
                "visual_path": v_path,
                "output_path": os.path.join(out_dir, f"{clean_title}_rendered.mp4"),
                "style_cfg": style_cfg,
                "start_sec": trim_s,
                "end_sec": trim_e,
                "prog_range": (0.0, 72.0) if dual_on else (0.0, 100.0),
            }
        ]
        if dual_on:
            jobs.extend(self._build_all_short_jobs(
                style_cfg, v_path, out_dir, clean_title,
                prog_start=72.0, prog_end=100.0, is_short_only=False,
            ))
        if hasattr(self, "sw_ktv_instrumental") and self.sw_ktv_instrumental.isChecked():
            ktv_cfg = dict(style_cfg)
            ktv_cfg["subtitle_effect"] = "karaoke_sweep"
            ktv_cfg["enable_subtitles"] = True
            jobs.append({
                "label": "🎤 純伴奏 KTV 版",
                "visual_path": v_path,
                "output_path": os.path.join(out_dir, f"{clean_title}_KTV.mp4"),
                "style_cfg": ktv_cfg,
                "start_sec": trim_s,
                "end_sec": trim_e,
                "prog_range": (0.0, 100.0),
                "use_ktv_instrumental": True,
            })

        self._set_status("⚡ 啟動雙重高畫質渲染（整首主片 + 9:16 短片）..." if dual_on else "⚡ 啟動高畫質渲染引擎中...", "#F59E0B")
        self._start_bg_thread(
            target=self._process_jobs_worker,
            args=(a_path, cd_path, s_title, lyrics_text, jobs),
            name="dreamer-main-render",
        )

    def _process_jobs_worker(self, audio_path, cd_cover_path, song_title, lyrics_text, jobs):
        full_subtitles = self.parse_lyrics_text(lyrics_text)
        outputs = []
        is_preview_10s = bool(jobs and all(j.get("is_preview_10s") for j in jobs))
        is_short_only = bool(jobs and all(j.get("is_short_only") for j in jobs))
        mixed_temp_wav: Optional[str] = None
        try:
            from core.audio_mixer import is_mix_active, needs_stems, normalize_audio_mix_config, render_mixed_audio_wav
            mix_cfg = normalize_audio_mix_config(getattr(self, "audio_mix_cfg", None))
            need_mix = is_mix_active(mix_cfg) and any(not j.get("use_ktv_instrumental") for j in jobs)
            if need_mix:
                v_stem, i_stem = None, None
                if needs_stems(mix_cfg):
                    from core.audio_io import separate_stems_demucs
                    self._signals.progress.emit(3.0, "🎤 正在以 Demucs 準備人聲／伴奏雙軌進行混音...", "#38BDF8")
                    v_stem, i_stem = separate_stems_demucs(audio_path)
                self._signals.progress.emit(6.0, "🎚️ 正在渲染 DAW 雙軌混音與時間軸音量曲線...", "#38BDF8")
                import tempfile
                import uuid
                mixed_temp_wav = os.path.join(tempfile.gettempdir(), f"dreamer_mix_{uuid.uuid4().hex[:10]}.wav")
                bg_vid_src = next((j.get("visual_path") for j in jobs if j.get("visual_path")), "")
                render_mixed_audio_wav(
                    audio_path=audio_path,
                    mix_cfg=mix_cfg,
                    out_wav_path=mixed_temp_wav,
                    vocals_path=v_stem,
                    inst_path=i_stem,
                    bg_video_path=bg_vid_src,
                )

            for job in jobs:
                if self.cancel_render_event.is_set():
                    raise InterruptedError("使用者已取消合成。")
                eff_audio_path = mixed_temp_wav if (mixed_temp_wav and not job.get("use_ktv_instrumental")) else audio_path
                if job.get("use_ktv_instrumental"):
                    from core.audio_io import separate_instrumental_demucs
                    self._signals.progress.emit(5.0, "🎤 正在以 Demucs 分離人聲產生純伴奏音軌...", "#F59E0B")
                    eff_audio_path = separate_instrumental_demucs(audio_path)
                self._render_single_mv(
                    audio_path=eff_audio_path,
                    visual_path=job["visual_path"],
                    cd_cover_path=cd_cover_path,
                    song_title=song_title,
                    output_path=job["output_path"],
                    full_subtitles=full_subtitles,
                    style_cfg=dict(job["style_cfg"], prelude_source=audio_path),
                    start_sec=job["start_sec"],
                    end_sec=job["end_sec"],
                    stage_label=job["label"],
                    prog_range=job["prog_range"],
                )
                outputs.append(job["output_path"])
            if is_preview_10s:
                title_ok = "10秒副歌試看完成"
            elif is_short_only:
                title_ok = "9:16 短片合成完成"
            else:
                title_ok = "雙重輸出合成完成" if len(outputs) > 1 else "影片合成完成"
            self._signals.renderDone.emit(title_ok, outputs)
        except InterruptedError:
            self._signals.renderCancelled.emit("⏹ 已取消高畫質合成")
        except Exception as e:
            logger.exception("高畫質 MV 渲染任務失敗")
            self._signals.renderError.emit("合成失敗", str(e))
        finally:
            if mixed_temp_wav and os.path.isfile(mixed_temp_wav):
                try:
                    os.remove(mixed_temp_wav)
                except OSError:
                    pass
            self._signals.workerFinished.emit("render")

    def _on_render_done(self, title: str, outputs: list):
        self.progress_bar.setValue(1000)
        if title == "10秒副歌試看完成":
            prev_path = outputs[0] if outputs else ""
            self._set_status(f"🎬 10 秒副歌試看已產出並開啟播放！滿意即可點擊「🚀 合成高畫質 MV」輸出整首", "#22D3EE")
            if prev_path and os.path.exists(prev_path):
                try:
                    if sys.platform == "win32":
                        os.startfile(prev_path)
                    else:
                        subprocess.Popen(["xdg-open", prev_path])
                except Exception:
                    QMessageBox.information(self, title, f"🎬 10 秒副歌試看已完成：\n{prev_path}")
            return

        self.session_rendered = True
        self.session_rendered_at = datetime.now().strftime("%Y-%m-%d %H:%M")

        extra_outputs: List[str] = []
        if hasattr(self, "sw_export_extras") and self.sw_export_extras.isChecked():
            out_dir = self.ent_output_dir.text().strip()
            if (not out_dir or not os.path.isdir(out_dir)) and outputs:
                out_dir = os.path.dirname(os.path.abspath(outputs[0]))
            s_title = self.ent_song_title.text().strip() or "MV_Rendered"
            clean_title = self._clean_filename(s_title)
            is_short_only = (title == "9:16 短片合成完成")
            # 主片＋9:16 雙重／多重輸出（高畫質或極速直壓）時，9:16 短片也要連動產出直式封面（排除僅多出 _KTV.mp4 的情況）
            has_short_outputs = any(not str(p).endswith("_KTV.mp4") for p in outputs[1:])
            is_dual_short = title in ("雙重輸出合成完成", "雙重極速直壓完成", "多重極速直壓完成") and has_short_outputs
            main_aspect = normalize_aspect_key(self.cb_aspect.currentText())
            use_portrait_thumb = is_short_only or (main_aspect == "9:16")

            if out_dir and os.path.isdir(out_dir):
                # 1. 依實際輸出比例自動產出封面縮圖（9:16 直式 -> 720×1280 Reels/Shorts 封面；橫式 -> 1280×720 YouTube 縮圖）
                cover_jobs = []  # (path, visual_src, w, h)
                if use_portrait_thumb:
                    cover_jobs.append((
                        os.path.join(out_dir, f"{clean_title}_short_cover.jpg"),
                        self._short_cover_source() if is_short_only else self._main_cover_source(),
                        720, 1280,
                    ))
                else:
                    cover_jobs.append((os.path.join(out_dir, f"{clean_title}_thumb.jpg"), self._main_cover_source(), 1280, 720))
                    if is_dual_short:
                        cover_jobs.append((
                            os.path.join(out_dir, f"{clean_title}_short_cover.jpg"),
                            self._short_cover_source(), 720, 1280,
                        ))
                for thumb_path, v_src, tw, th in cover_jobs:
                    try:
                        generate_youtube_thumbnail(
                            visual_path=v_src,
                            output_path=thumb_path,
                            song_title=s_title,
                            color_key=normalize_color_key(self.cb_color.currentText()),
                            custom_font_path=self.ent_font.text().strip(),
                            width=tw,
                            height=th,
                        )
                        extra_outputs.append(thumb_path)
                    except Exception:
                        logger.warning("自動產生封面縮圖失敗：%s", thumb_path, exc_info=True)

                # 2. 自動存出與每支輸出影片時間軸 100% 同步的 .srt 字幕檔
                #    - 主片：套用頭尾裁切並加上固定片頭影片長度偏移
                #    - 9:16 短片（含單獨輸出、雙重輸出、多段精華切片）：各自裁切歸零並以同檔名輸出 .srt
                if HAS_ALIGNER:
                    try:
                        exp_lines = self._build_export_lines()
                        if exp_lines:
                            is_fast_burn = title in ("極速直壓完成", "雙重極速直壓完成", "多重極速直壓完成")
                            # 主片 SRT
                            if not is_short_only:
                                main_lines = list(exp_lines)
                                if hasattr(self, "_get_main_trim_range"):
                                    ms_t, me_t = self._get_main_trim_range()
                                    if ms_t > 0.0 or me_t is not None:
                                        eff_end = me_t if me_t is not None else float(self.audio_duration or 1e9)
                                        main_lines = self._slice_export_lines_for_range(main_lines, ms_t, eff_end)
                                prelude_applied = False
                                if hasattr(self, "sw_prelude") and self.sw_prelude.isChecked():
                                    from core.cinematic.prelude import frames_before_lyrics
                                    ms_p, me_p = self._get_main_trim_range() if hasattr(self, "_get_main_trim_range") else (0.0, None)
                                    fps_p = parse_fps_value(self.cb_fps.currentText(), 30) if hasattr(self, "cb_fps") else 30
                                    gap_p = self.sp_prelude_gap.value() if hasattr(self, "sp_prelude_gap") else 1.0
                                    subs_p = self.parse_lyrics_text(self.txt_lyrics.toPlainText()) if hasattr(self, "txt_lyrics") else []
                                    prelude_applied = frames_before_lyrics(subs_p, gap_p, fps_p, ms_p, me_p) > 0
                                if not is_fast_burn and hasattr(self, "ent_intro_video") and not prelude_applied:
                                    intro_vp = self.ent_intro_video.text().strip()
                                    if intro_vp and os.path.isfile(intro_vp):
                                        intro_dur = float(lyrics_aligner._probe_media_duration(intro_vp) or 0.0)
                                        if intro_dur > 0.05:
                                            main_lines = offset_export_lines(main_lines, intro_dur)
                                if main_lines:
                                    srt_path = os.path.join(out_dir, f"{clean_title}.srt")
                                    with open(srt_path, "w", encoding="utf-8") as f:
                                        f.write(lyrics_aligner.format_srt(main_lines))
                                    extra_outputs.append(srt_path)

                            # 9:16 短片 SRT（單獨短片輸出或雙重輸出皆同步產出）
                            if is_short_only or is_dual_short:
                                s_t, e_t = self._get_short_time_range(self.audio_duration)
                                extras = list(getattr(self, "extra_short_clips", None) or ())
                                short_ranges = [(float(s_t), float(e_t))]
                                for ex_item in extras:
                                    if isinstance(ex_item, dict):
                                        short_ranges.append((float(ex_item.get("start", 0.0)), float(ex_item.get("end", 0.0))))
                                    else:
                                        short_ranges.append((float(ex_item[0]), float(ex_item[1])))
                                short_mp4s = (
                                    list(outputs)
                                    if is_short_only
                                    else [p for p in outputs[1:] if not str(p).endswith("_KTV.mp4")]
                                )
                                for idx_s, (sr_s, sr_e) in enumerate(short_ranges):
                                    s_lines = self._slice_export_lines_for_range(exp_lines, sr_s, sr_e)
                                    if not s_lines:
                                        continue
                                    if idx_s < len(short_mp4s) and short_mp4s[idx_s]:
                                        srt_p = os.path.splitext(short_mp4s[idx_s])[0] + ".srt"
                                    else:
                                        suffix = f"_short_{idx_s + 1:02d}" if idx_s > 0 else "_short"
                                        srt_p = os.path.join(out_dir, f"{clean_title}{suffix}.srt")
                                    with open(srt_p, "w", encoding="utf-8") as f:
                                        f.write(lyrics_aligner.format_srt(s_lines))
                                    extra_outputs.append(srt_p)
                    except Exception:
                        logger.warning("自動匯出 .srt 字幕檔失敗", exc_info=True)

        self.save_session_state()
        all_out = list(outputs) + extra_outputs
        self._set_status(f"✨ {title}（共輸出 {len(all_out)} 個檔案）！", "#34D399")
        summary = "\n".join(all_out)
        QMessageBox.information(self, title, f"✨ {title}！\n已儲存至：\n{summary}")

    def _main_cover_source(self) -> str:
        """主片封面來源：CD 封面圖優先，否則主背景。"""
        return self.ent_cd_cover.text().strip() or self.ent_visual.text().strip()

    def _short_cover_source(self) -> str:
        """9:16 封面來源：有 9:16 專屬背景就用它，否則與主片封面相同。"""
        sv = self.ent_short_visual.text().strip()
        if sv and os.path.exists(sv):
            return sv
        return self._main_cover_source()

    def _collect_cover_candidates(self) -> List[Tuple[str, str]]:
        """彙整目前專案中可用於產生封面的所有圖片／影片來源：[(顯示標籤, 檔案路徑), ...]。"""
        out: List[Tuple[str, str]] = []
        seen = set()

        def _add(label: str, path: str):
            p = (path or "").strip()
            if not p or not os.path.exists(p):
                return
            norm = os.path.normcase(os.path.abspath(p))
            if norm in seen:
                return
            seen.add(norm)
            out.append((f"{label} · {os.path.basename(p)}", p))

        _add("💿 CD 封面", self.ent_cd_cover.text().strip() if hasattr(self, "ent_cd_cover") else "")
        _add("🎬 主背景", self.ent_visual.text().strip() if hasattr(self, "ent_visual") else "")
        _add("📱 9:16 專屬背景", self.ent_short_visual.text().strip() if hasattr(self, "ent_short_visual") else "")
        for idx, it in enumerate(getattr(self, "storyboard_items", None) or (), start=1):
            p = it.get("path") if isinstance(it, dict) else str(it)
            _add(f"🎞️ 分鏡 #{idx}", p)
        for idx, sp in enumerate(getattr(self, "storyboard_paths", None) or (), start=1):
            _add(f"🎞️ 分鏡 #{idx}", sp)
        from studio.media_bin import IMAGES, VIDEOS
        for path in getattr(getattr(self, "media_bin", None), "paths", ()):
            if path.lower().endswith(IMAGES + VIDEOS):
                _add("專案素材", path)
        return out

    def _pick_cover_source_dialog(self, mode: str, out_dir: str) -> Optional[str]:
        """彈出含即時縮圖預覽的封面圖片來源選擇視窗，讓使用者任選專案內圖片／分鏡或另選本機檔案。"""
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QImage, QPixmap
        from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout
        from PIL import Image
        from core.thumbnail import _load_source_image

        candidates = self._collect_cover_candidates()
        if not candidates:
            picked, _ = QFileDialog.getOpenFileName(
                self,
                "選擇要製作成封面的圖片或影片",
                out_dir,
                "圖片或影片 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov *.mkv)",
            )
            return picked or None

        dlg = QDialog(self)
        mode_lbl = {"landscape": "橫式封面 (16:9)", "portrait": "直式封面 (9:16)", "both": "橫＋直兩張封面"}.get(mode, "封面")
        dlg.setWindowTitle(f"選擇{mode_lbl}底圖來源")
        dlg.resize(760, 480)
        root = tool_layout(dlg, "匯出", mode_lbl + "底圖")
        root.setSpacing(10)
        hint = QLabel("請點選要作為封面的圖片／分鏡，或點擊下方按鈕另選電腦中的圖片：")
        hint.setStyleSheet("color: #94A3B8; font-size: 12px;")
        root.addWidget(hint)

        body = QHBoxLayout()
        body.setSpacing(12)

        lw = QListWidget()
        default_src = self._short_cover_source() if mode == "portrait" else self._main_cover_source()
        default_norm = os.path.normcase(os.path.abspath(default_src)) if (default_src and os.path.exists(default_src)) else ""
        default_row = 0
        for row_i, (lbl, path) in enumerate(candidates):
            item = QListWidgetItem(lbl)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            lw.addItem(item)
            if default_norm and os.path.normcase(os.path.abspath(path)) == default_norm:
                default_row = row_i
        body.addWidget(lw, 3)

        prev_box = QVBoxLayout()
        is_p = (mode == "portrait")
        pw, ph = (160, 260) if is_p else (272, 153)
        lbl_prev = QLabel("預覽載入中...")
        lbl_prev.setFixedSize(pw, ph)
        lbl_prev.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_prev.setStyleSheet("background-color: #0B1120; border: 1px solid #2A3550; border-radius: 8px; color: #64748B;")
        prev_box.addWidget(lbl_prev, 0, Qt.AlignmentFlag.AlignCenter)
        lbl_path = QLabel("")
        lbl_path.setWordWrap(True)
        lbl_path.setMaximumWidth(272)
        lbl_path.setStyleSheet("color: #94A3B8; font-size: 11px;")
        prev_box.addWidget(lbl_path, 0, Qt.AlignmentFlag.AlignCenter)
        prev_box.addStretch(1)
        body.addLayout(prev_box, 2)
        root.addLayout(body, 1)

        thumb_cache = {}

        def _update_preview(cur_item: Optional[QListWidgetItem]):
            if cur_item is None:
                return
            p = str(cur_item.data(Qt.ItemDataRole.UserRole) or "")
            lbl_path.setText(os.path.basename(p))
            pm = thumb_cache.get(p)
            if pm is None:
                try:
                    im = _load_source_image(p, pw, ph)
                    if im is not None:
                        rgb = im.convert("RGB")
                        qim = QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
                        pm = QPixmap.fromImage(qim)
                except Exception:
                    pm = None
                thumb_cache[p] = pm
            if pm is not None:
                lbl_prev.setPixmap(pm.scaled(pw, ph, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            else:
                lbl_prev.setPixmap(QPixmap())
                lbl_prev.setText("無法預覽")

        lw.currentItemChanged.connect(lambda cur, _prev: _update_preview(cur))
        lw.itemDoubleClicked.connect(lambda _it: dlg.accept())
        lw.setCurrentRow(default_row)

        btn_row = QHBoxLayout()
        btn_browse = QPushButton("📂 瀏覽本機其他圖片／影片...")

        def _on_browse():
            picked, _ = QFileDialog.getOpenFileName(
                dlg,
                "選擇要製作成封面的圖片或影片",
                out_dir,
                "圖片或影片 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov *.mkv)",
            )
            if not picked:
                return
            item = QListWidgetItem(f"📂 自訂檔案 · {os.path.basename(picked)}")
            item.setData(Qt.ItemDataRole.UserRole, picked)
            item.setToolTip(picked)
            lw.addItem(item)
            lw.setCurrentItem(item)

        btn_browse.clicked.connect(_on_browse)
        btn_row.addWidget(btn_browse)
        btn_row.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(dlg.reject)
        btn_ok = QPushButton("確認匯出")
        btn_ok.setDefault(True)
        btn_ok.setProperty("variant", "primary")
        btn_ok.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        root.addLayout(btn_row)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        cur = lw.currentItem()
        return str(cur.data(Qt.ItemDataRole.UserRole) or "") if cur is not None else None

    def export_cover_only_action(self, mode: str = "landscape", pick_custom_image: bool = False):
        """免渲染影片，單獨匯出 16:9 橫式 (1280×720) 或 9:16 直式 (720×1280) 封面圖檔。"""
        out_dir = self._get_valid_output_dir(create_if_missing=True)
        s_title = self.ent_song_title.text().strip() or "Dreamer_Cover"
        clean_title = self._clean_filename(s_title)
        color_key = normalize_color_key(self.cb_color.currentText())
        font_path = self.ent_font.text().strip()

        if pick_custom_image:
            picked, _ = QFileDialog.getOpenFileName(
                self,
                "選擇要製作成封面的圖片或影片",
                out_dir,
                "圖片或影片 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov *.mkv)",
            )
            if not picked:
                return
            custom_src = picked
        else:
            picked_src = self._pick_cover_source_dialog(mode=mode, out_dir=out_dir)
            if not picked_src:
                return
            custom_src = picked_src

        saved: List[str] = []
        try:
            if mode == "both":
                jobs = [
                    (os.path.join(out_dir, f"{clean_title}_thumb.jpg"), custom_src or self._main_cover_source(), 1280, 720),
                    (os.path.join(out_dir, f"{clean_title}_short_cover.jpg"), custom_src or self._short_cover_source(), 720, 1280),
                ]
                for dst, src, tw, th in jobs:
                    generate_youtube_thumbnail(
                        visual_path=src,
                        output_path=dst,
                        song_title=s_title,
                        color_key=color_key,
                        custom_font_path=font_path,
                        width=tw,
                        height=th,
                    )
                    saved.append(dst)
            else:
                is_portrait = (mode == "portrait")
                tw, th = (720, 1280) if is_portrait else (1280, 720)
                default_name = f"{clean_title}_short_cover.jpg" if is_portrait else f"{clean_title}_thumb.jpg"
                default_path = os.path.join(out_dir, default_name)
                dst, _ = QFileDialog.getSaveFileName(
                    self,
                    "儲存直式封面 (720×1280)" if is_portrait else "儲存橫式封面 (1280×720)",
                    default_path,
                    "JPEG 圖片 (*.jpg);;PNG 圖片 (*.png)",
                )
                if not dst:
                    return
                src = custom_src or (self._short_cover_source() if is_portrait else self._main_cover_source())
                generate_youtube_thumbnail(
                    visual_path=src,
                    output_path=dst,
                    song_title=s_title,
                    color_key=color_key,
                    custom_font_path=font_path,
                    width=tw,
                    height=th,
                )
                saved.append(dst)
        except Exception as exc:
            logger.exception("單獨匯出封面失敗")
            QMessageBox.critical(self, "匯出封面失敗", str(exc))
            return

        if saved:
            names = "、".join(os.path.basename(p) for p in saved)
            self._set_status(f"🖼️ 封面已單獨匯出：{names}", "#34D399")
            QMessageBox.information(
                self,
                "封面匯出完成",
                "已成功產出以下封面圖檔：\n\n" + "\n".join(saved),
            )

    def _on_render_cancelled(self, msg: str):
        self.progress_bar.setValue(0)
        self._set_status(msg, "#F59E0B")

    def _on_render_error(self, title: str, err: str):
        self._set_status(title, "#F43F5E")
        QMessageBox.critical(self, title, f"{title}：{err}")

    def _start_remotion_still_preview(self, force_short: bool = False):
        """背景以 Remotion 商業排版引擎算出一張高解析 PNG 預覽圖並以視窗顯示（支援 9:16 獨立設定）。"""
        from core.remotion_bridge import is_remotion_available, render_mv_with_remotion

        if not is_remotion_available():
            QMessageBox.warning(
                self,
                "Remotion 尚未就緒",
                "找不到本機 Remotion 環境，請確認已安裝 Node.js 並在 remotion_renderer/ 執行 npm install。",
            )
            return

        if getattr(self, "_remotion_preview_busy", False):
            return
        self._remotion_preview_busy = True
        for bname in ("btn_remotion_preview", "btn_short_remotion_preview"):
            if hasattr(self, bname):
                getattr(self, bname).setEnabled(False)
                getattr(self, bname).setText("⏳ 試算中...")
        self._set_status("✨ 正在以 Remotion 商業引擎算圖預覽（約 3~5 秒）...", "#A855F7")

        use_short = bool(force_short)
        style_cfg = self._collect_render_style_cfg()
        if use_short:
            style_cfg["aspect_ratio"] = "9:16"
            style_cfg["width"], style_cfg["height"] = 1080, 1920
            style_cfg["enable_subtitles"] = True
            style_cfg["remotion_template"] = (
                "editorial_poster"
                if (hasattr(self, "cb_short_remotion_template") and self.cb_short_remotion_template.currentIndex() == 1)
                else "luxury_card"
            )
            style_cfg["remotion_font"] = (
                "wenkai_tc"
                if (hasattr(self, "cb_short_remotion_font") and self.cb_short_remotion_font.currentIndex() == 1)
                else "shippori_mincho"
            )
            short_bl = self.ent_short_brand_left.text().strip() if hasattr(self, "ent_short_brand_left") else ""
            if short_bl:
                style_cfg["poster_brand_left"] = short_bl
            short_br = self.ent_short_brand_right.text().strip() if hasattr(self, "ent_short_brand_right") else ""
            if short_br:
                style_cfg["poster_brand_right"] = short_br
            short_sub = self.ent_short_subtitle.text().strip() if hasattr(self, "ent_short_subtitle") else ""
            if short_sub:
                style_cfg["poster_subtitle"] = short_sub
            style_cfg["brand_right_logo_path"] = (
                self.ent_short_brand_logo.text().strip() if hasattr(self, "ent_short_brand_logo") else ""
            )
            style_cfg["remotion_bg_blur"] = (
                int(self.sl_short_remotion_blur.value()) if hasattr(self, "sl_short_remotion_blur") else 18
            )
        else:
            ar = normalize_aspect_key(style_cfg.get("aspect_ratio", "9:16"))
            if ar == "9:16":
                style_cfg["width"], style_cfg["height"] = 1080, 1920
            else:
                style_cfg["width"], style_cfg["height"] = 1920, 1080
        style_cfg["enable_poster_overlay"] = True

        audio_path = self.ent_audio.text().strip() if hasattr(self, "ent_audio") else ""
        main_vis = self.ent_visual.text().strip() if hasattr(self, "ent_visual") else ""
        short_vis = self.ent_short_visual.text().strip() if hasattr(self, "ent_short_visual") else ""
        visual_path = short_vis if (use_short and short_vis and os.path.isfile(short_vis)) else main_vis
        song_title = self.ent_song_title.text().strip() if hasattr(self, "ent_song_title") else ""
        lyrics_txt = self.txt_lyrics.toPlainText() if hasattr(self, "txt_lyrics") else ""
        subtitles = parse_lyrics_with_cache(lyrics_txt, list(getattr(self, "aligned_lines_cache", []) or []))

        if use_short:
            s_t, e_t = self._get_short_time_range(self.audio_duration)
            start_s = float(s_t)
            end_s = max(start_s + 4.0, float(e_t))
            cur_t = float(getattr(self, "preview_time", start_s + 1.5) or (start_s + 1.5))
            rel_t = max(0.5, min(end_s - start_s - 0.5, cur_t - start_s))
        else:
            start_s = 0.0
            cur_t = float(getattr(self, "preview_time", 2.0) or 2.0)
            end_s = max(4.0, cur_t + 2.0)
            rel_t = cur_t

        fps = int(style_cfg.get("fps", 30) or 30)
        still_frame = max(0, int(round(rel_t * fps)))

        out_png = os.path.join(tempfile.gettempdir(), f"dreamer_remotion_preview_{os.getpid()}.png")

        def _worker():
            try:
                render_mv_with_remotion(
                    audio_path=audio_path if audio_path and os.path.isfile(audio_path) else None,
                    visual_path=visual_path if visual_path and os.path.isfile(visual_path) else None,
                    song_title=song_title,
                    full_subtitles=subtitles,
                    style_cfg=style_cfg,
                    output_path=out_png,
                    start_sec=start_s,
                    end_sec=end_s,
                    still_frame=still_frame,
                )
                self._signals.remotionPreviewDone.emit(out_png)
            except Exception as exc:
                self._signals.remotionPreviewError.emit(str(exc))

        self._start_bg_thread(target=_worker, name="dreamer-remotion-preview")

    def _on_remotion_preview_done(self, png_path: str):
        self._remotion_preview_busy = False
        if hasattr(self, "btn_remotion_preview"):
            self.btn_remotion_preview.setEnabled(True)
            self.btn_remotion_preview.setText("📸 單幀試看")
        if hasattr(self, "btn_short_remotion_preview"):
            self.btn_short_remotion_preview.setEnabled(True)
            self.btn_short_remotion_preview.setText("📸 9:16 單幀試看")
        self._set_status("✅ Remotion 商業排版單幀預覽已就緒", "#34D399")
        try:
            dlg = QDialog(self)
            dlg.setWindowTitle("✨ Remotion 商業海報單幀實拍預覽")
            scr = dlg.screen() or self.screen()
            avail_h = scr.availableGeometry().height() if scr is not None else 900
            height = min(920, avail_h - 90)
            dlg.resize(620, max(360, height))
            v = tool_layout(dlg, "匯出", "Remotion 單幀預覽")
            lbl = QLabel()
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pix = QPixmap(png_path)
            if not pix.isNull():
                lbl.setPixmap(pix.scaled(560, max(180, height-150), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            v.addWidget(lbl, 1)
            btn_row = QHBoxLayout()
            btn_open = QPushButton("📂 以系統檢視器開原圖")
            btn_open.clicked.connect(lambda: os.startfile(png_path) if os.name == "nt" else None)
            btn_close = QPushButton("關閉")
            btn_close.clicked.connect(dlg.accept)
            btn_row.addStretch()
            btn_row.addWidget(btn_open)
            btn_row.addWidget(btn_close)
            v.addLayout(btn_row)
            dlg.exec()
        except Exception as exc:
            QMessageBox.information(self, "Remotion 單幀預覽完成", f"預覽圖已儲存至：\n{png_path}\n（{exc}）")

    def _on_remotion_preview_error(self, err: str):
        self._remotion_preview_busy = False
        if hasattr(self, "btn_remotion_preview"):
            self.btn_remotion_preview.setEnabled(True)
            self.btn_remotion_preview.setText("📸 單幀試看")
        if hasattr(self, "btn_short_remotion_preview"):
            self.btn_short_remotion_preview.setEnabled(True)
            self.btn_short_remotion_preview.setText("📸 9:16 單幀試看")
        self._set_status("⚠️ Remotion 單幀預覽失敗", "#F43F5E")
        QMessageBox.warning(self, "Remotion 單幀預覽失敗", err)

    def _render_single_mv(
        self,
        audio_path,
        visual_path,
        cd_cover_path,
        song_title,
        output_path,
        full_subtitles,
        style_cfg,
        start_sec=0.0,
        end_sec=None,
        stage_label="高畫質 MV",
        prog_range=(0.0, 100.0),
    ):
        if style_cfg and style_cfg.get("use_remotion_renderer"):
            from core.remotion_bridge import is_remotion_available, render_mv_with_remotion

            if not is_remotion_available():
                raise RuntimeError(
                    "已啟用 Remotion 商業排版引擎，但本機環境尚未就緒（缺少 remotion_renderer/node_modules 或 Node.js/npx）。"
                    "為避免靜默退回成不同版面的舊版引擎，已中止輸出；請先於 remotion_renderer 目錄執行 npm install。"
                )

            rem_cfg = dict(style_cfg)
            ar = normalize_aspect_key(rem_cfg.get("aspect_ratio", "16:9"))
            if ar == "9:16":
                rem_cfg.setdefault("width", 1080)
                rem_cfg.setdefault("height", 1920)
            else:
                rem_cfg.setdefault("width", 1920)
                rem_cfg.setdefault("height", 1080)
            p0, p1 = prog_range

            def _rem_prog(msg: str, pct: int):
                mapped = p0 + (p1 - p0) * (max(0, min(100, int(pct))) / 100.0)
                self._signals.progress.emit(mapped, f"[{stage_label}] {msg}", "#A855F7")

            return render_mv_with_remotion(
                audio_path=audio_path,
                visual_path=visual_path,
                song_title=song_title,
                full_subtitles=full_subtitles,
                style_cfg=rem_cfg,
                output_path=output_path,
                start_sec=start_sec,
                end_sec=end_sec,
                progress_callback=_rem_prog,
                cancel_event=self.cancel_render_event,
            )

        return render_mv_video(
            audio_path=audio_path,
            visual_path=visual_path,
            cd_cover_path=cd_cover_path,
            song_title=song_title,
            output_path=output_path,
            full_subtitles=full_subtitles,
            style_cfg=style_cfg,
            start_sec=start_sec,
            end_sec=end_sec,
            stage_label=stage_label,
            prog_range=prog_range,
            cancel_event=self.cancel_render_event,
            progress_callback=lambda pct, msg, color: self._signals.progress.emit(pct, msg, color),
            enable_parallel=True,
        )

