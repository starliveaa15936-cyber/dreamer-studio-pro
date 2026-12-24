# -*- coding: utf-8 -*-
import os
import threading
from typing import Dict, Optional, Tuple

import numpy as np
from PIL import Image

def VideoFileClip(*args, **kwargs):
    try:
        from moviepy import VideoFileClip as _VFC
    except ImportError:
        from moviepy.editor import VideoFileClip as _VFC
    from core.video_reader import guard_reader
    return guard_reader(_VFC(*args, **kwargs))

try:
    import lyrics_aligner
    HAS_ALIGNER = True
except Exception:
    lyrics_aligner = None
    HAS_ALIGNER = False

from mv_renderer import (
    CD_SIZE_MAP,
    apply_background_treatment,
    apply_cpu_color_grade,
    apply_ending_effect_to_frame,
    blend_storyboard_frames,
    build_atmosphere_overlay,
    build_vinyl_cd_assets,
    compute_log_spectrum,
    cover_resize,
    create_default_studio_backdrop,
    draw_beat_particles_on_overlay,
    draw_cd_on_overlay,
    draw_cinema_letterbox_on_overlay,
    draw_editorial_poster_on_overlay,
    draw_intro_title_card_on_overlay,
    draw_progress_bar_on_overlay,
    draw_short_cta_on_overlay,
    draw_subtitle_on_overlay,
    draw_watermark_on_overlay,
    draw_waveform_on_overlay,
    get_canvas_size,
    get_default_layout_positions,
    get_ending_effect_duration,
    get_theme_colors,
    load_font,
    prepare_animated_bg_base,
    prepare_watermark_asset,
    render_animated_bg_frame,
)
from core import shot_grade
from core.overlay_track import OverlayTrack, source_time
from core.shot_effects import gpu_view, has_camera, transform, playback, loop_key
from core.beat_analyzer import sample_rhythm_at, sample_storyboard_blend, sample_storyboard_blend_ex
from core.remotion_preview import render_remotion_live_preview
from core.config import (
    is_bg_motion_static,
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
    parse_font_size_int,
)
from core.gpu_compositor import compute_motion_uv_params, create_gpu_compositor
from core.logging_utils import get_logger
from core.lyrics_ops import build_word_timing_map

logger = get_logger('studio.preview')


class _AsyncPreviewVideoReader:
    """
    非阻塞背景影片預覽解碼器：
    - 播放中（is_playing=True）於獨立背景執行緒非同步解碼最新時間點，絕不卡死 Qt 主執行緒、歌詞與聲浪！
    - 暫停／手動刷時間軸時支援同步精準取幀（所見即所得）。
    """

    on_ready = None  # 背景解出新影格時呼叫（於背景執行緒）

    def __init__(self, video_path: str, target_w: int, target_h: int, async_open: bool = False, initial_t: float = 0.0,
                 on_ready=None, alpha: bool = False):
        self.video_path = video_path
        self.alpha = alpha
        self.on_ready = on_ready
        self._async_open = bool(async_open)
        self._target_w = max(160, int(target_w))
        self._target_h = max(160, int(target_h))
        self._clip = None
        self.duration = 1.0
        self._lock = threading.Lock()
        self._clip_lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = False
        self._req_t: Optional[float] = float(initial_t) if async_open else None
        self._req_size: Tuple[int, int] = (self._target_w, self._target_h)
        self._req_keep_aspect: bool = False
        self._last_bucket: int = -1
        self._last_frame: Optional[Image.Image] = None
        self._last_key: Optional[tuple] = None
        self._last_keep_aspect: bool = False
        if not async_open:
            self._open_clip_sync()
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()
        if async_open:
            self._wake.set()

    def _open_clip_sync(self) -> bool:
        with self._clip_lock:
            if self._clip is not None:
                return True
            if self._closed:
                return False
            try:
                clip = PreviewMixin._open_fast_preview_clip(self.video_path, self._target_w, self._target_h, self.alpha)
                if self._closed:
                    try:
                        clip.close()
                    except Exception:
                        pass
                    return False
                self._clip = clip
                self.duration = max(0.1, float(clip.duration or 1.0))
                return True
            except Exception:
                return False

    def _decode_one(self, t_bg: float, PW: int, PH: int, keep_aspect: bool = False) -> Optional[Image.Image]:
        with self._clip_lock:
            if self._closed:
                return self._last_frame
            if self._clip is None:
                try:
                    clip = PreviewMixin._open_fast_preview_clip(self.video_path, self._target_w, self._target_h, self.alpha)
                    if self._closed:
                        try:
                            clip.close()
                        except Exception:
                            pass
                        return self._last_frame
                    self._clip = clip
                    self.duration = max(0.1, float(clip.duration or 1.0))
                except Exception:
                    return self._last_frame
            bucket = int(t_bg * 30.0)
            expected_key = (self.video_path, bucket, PW, PH, bool(keep_aspect))
            with self._lock:
                if self._last_key == expected_key and self._last_frame is not None:
                    return self._last_frame
            arr = self._clip.get_frame(t_bg)
        raw_img = Image.fromarray(arr)
        if keep_aspect:
            # 保留影片原始長寬比（例如 16:9 完整放入商業排版 16:9 主視覺框，避免先被裁成 9:16 再二次裁切）
            rw, rh = raw_img.size
            max_side = max(PW, PH, 720)
            if max(rw, rh) > max_side and rw > 0 and rh > 0:
                scale = max_side / float(max(rw, rh))
                img = raw_img.resize(
                    (max(2, int(round(rw * scale))), max(2, int(round(rh * scale)))),
                    Image.BILINEAR,
                )
            else:
                img = raw_img
        else:
            img = cover_resize(raw_img, PW, PH, resample=Image.BILINEAR)
        with self._lock:
            self._last_bucket = bucket
            self._last_frame = img
            self._last_key = expected_key
            self._last_keep_aspect = bool(keep_aspect)
        return img

    def _run(self):
        while not self._closed:
            self._wake.wait(timeout=0.25)
            self._wake.clear()
            while not self._closed:
                with self._lock:
                    req_t = self._req_t
                    PW, PH = self._req_size
                    keep_aspect = self._req_keep_aspect
                    self._req_t = None
                if req_t is None:
                    break
                before = self._last_key
                try:
                    self._decode_one(req_t, PW, PH, keep_aspect=keep_aspect)
                except Exception:
                    pass
                if self.on_ready is not None and not self._closed and self._last_key != before:
                    self.on_ready()

    def get_frame_at_bg_time(
        self,
        t_bg: float,
        PW: int,
        PH: int,
        is_playing: bool,
        keep_aspect: bool = False,
    ) -> Tuple[Optional[Image.Image], Optional[tuple]]:
        keep_flag = bool(keep_aspect)
        if not is_playing:
            with self._lock:
                self._req_t = None
            try:
                img = self._decode_one(t_bg, PW, PH, keep_aspect=keep_flag)
                return img, self._last_key
            except Exception:
                return self._last_frame, self._last_key
        with self._lock:
            self._req_t = t_bg
            self._req_size = (PW, PH)
            self._req_keep_aspect = keep_flag
            same_mode = self._last_keep_aspect == keep_flag
            cur_img = self._last_frame if same_mode else None
            cur_key = self._last_key if same_mode else None
        self._wake.set()
        if cur_img is None and (not self._async_open) and self._clip is not None:
            # 僅在同步開啟且尚未有同模式快取幀時解碼首幀避免黑屏或比例錯亂；非同步開啟模式全程交由背景執行緒避免卡 UI 與競爭
            try:
                cur_img = self._decode_one(t_bg, PW, PH, keep_aspect=keep_flag)
                cur_key = self._last_key
            except Exception:
                pass
        return cur_img, cur_key

    def get_frame(
        self,
        t: float,
        PW: int,
        PH: int,
        is_playing: bool,
        keep_aspect: bool = False,
    ) -> Tuple[Optional[Image.Image], Optional[tuple]]:
        t_bg = float(t) % max(0.1, self.duration)
        return self.get_frame_at_bg_time(t_bg, PW, PH, is_playing=is_playing, keep_aspect=keep_aspect)

    def close(self):
        self._closed = True
        self._wake.set()
        try:
            self._worker.join(timeout=0.5)
        except Exception:
            pass
        with self._clip_lock:
            try:
                if self._clip is not None:
                    self._clip.close()
            except Exception:
                pass
            self._clip = None


class PreviewMixin:
    """即時預覽渲染管線模組（支援 GPU Shader 統一渲染與 CPU Pillow 備援）。"""

    def _build_word_timing_map(self, cache_list) -> Dict:
        return build_word_timing_map(cache_list)

    def _get_cached_font(self, font_path: str, size: int, prefer_serif: bool = False):
        size = max(10, int(size))
        key = (font_path or "", size, bool(prefer_serif))
        f = self._font_cache.get(key)
        if f is None:
            f = load_font(font_path, size, prefer_serif=bool(prefer_serif))
            if len(self._font_cache) > 64:
                self._font_cache.clear()
            self._font_cache[key] = f
        return f

    def _get_cached_subtitles(self):
        raw_txt = self.txt_lyrics.toPlainText().strip()
        cache_id = id(self.aligned_lines_cache)
        if raw_txt != self._cached_subs_text or cache_id != self._cached_subs_cache_id:
            subs = self.parse_lyrics_text(raw_txt)
            self._cached_subs = subs
            # 建立附行號的色塊陣列供底部時間軸顯示
            with_ln = []
            if HAS_ALIGNER and raw_txt:
                lines = self.txt_lyrics.toPlainText().splitlines()
                line_entries = []
                for idx_l, ln in enumerate(lines, start=1):
                    ts = lyrics_aligner.extract_line_timestamp(ln)
                    if ts is not None:
                        line_entries.append((round(ts, 2), self._strip_line_timestamp(ln), idx_l))
                used_idx = set()
                for s_sec, e_sec, ly_txt in subs:
                    matched_ln = 1
                    # 先以「時間＋文字」精準配對，避免亂序或紅字行對應錯行號！
                    found = False
                    for j, (lts, ltxt, lno) in enumerate(line_entries):
                        if j not in used_idx and abs(lts - round(s_sec, 2)) <= 0.06 and ltxt == ly_txt.strip():
                            matched_ln = lno
                            used_idx.add(j)
                            found = True
                            break
                    if not found:
                        for j, (lts, _, lno) in enumerate(line_entries):
                            if j not in used_idx and abs(lts - round(s_sec, 2)) <= 0.06:
                                matched_ln = lno
                                used_idx.add(j)
                                break
                    with_ln.append((s_sec, e_sec, ly_txt, matched_ln))
            else:
                with_ln = [(s, e, t, i + 1) for i, (s, e, t) in enumerate(subs)]
            self._cached_subs_with_ln = with_ln
            self._cached_word_map = self._build_word_timing_map(self.aligned_lines_cache)
            self._cached_subs_text = raw_txt
            self._cached_subs_cache_id = cache_id
        return self._cached_subs, self._cached_word_map

    @staticmethod
    def _open_fast_preview_clip(video_path: str, target_w: int, target_h: int, alpha: bool = False):
        """以 FFmpeg 降採樣開啟即時預覽影片（略過音訊解碼，4K/1080p 直降預覽尺寸，速度提升 4~8 倍）。"""
        tw = max(480, min(960, int(target_w)))
        th = max(360, min(720, int(target_h)))
        # MoviePy 2.x target_resolution 為 (width, height)；以較短邊自適應避免直式影片被放大
        tr = (tw, None) if tw >= th else (None, th)
        try:
            from core.preview_video import PreviewClip
            return PreviewClip(video_path, tr, alpha)
        except Exception:
            logger.warning("PyAV 無法開啟影片，改用相容讀取器：%s", video_path, exc_info=True)
        try:
            return VideoFileClip(video_path, audio=False, target_resolution=tr, resize_algorithm="fast_bilinear")
        except Exception:
            return VideoFileClip(video_path, audio=False)

    def _preview_reads_async(self) -> bool:
        """播放或拖曳時間軸時只取最近解好的影格，解碼留在背景，不卡住介面。"""
        return bool(getattr(self, "_scrubbing", False)
                    or getattr(getattr(self, "audio_player", None), "is_playing", False))

    def _notify_preview_frame(self) -> None:
        signals = getattr(self, "_signals", None)
        if signals is not None:
            try:
                signals.previewFrameReady.emit()
            except RuntimeError:
                pass  # 視窗已關閉

    def _get_preview_video_frame(self, video_path: str, t: float, PW: int, PH: int, keep_aspect: bool = False):
        try:
            reader = getattr(self, "_preview_vid_reader", None)
            if self._preview_vid_path != video_path or reader is None:
                self._close_preview_video()
                reader = _AsyncPreviewVideoReader(video_path, PW, PH, on_ready=self._notify_preview_frame)
                self._preview_vid_reader = reader
                self._preview_vid_dur = reader.duration
                self._preview_vid_path = video_path
                self._preview_vid_frame_key = None
            is_playing = self._preview_reads_async()
            from core.render_engine import compute_video_loop_sample
            mode = loop_key(self.cb_video_loop.currentText()) if hasattr(self,"cb_video_loop") else "loop"
            first,second,mix = compute_video_loop_sample(t,reader.duration,loop_mode=mode)
            img, fkey = reader.get_frame_at_bg_time(first,PW,PH,is_playing=is_playing,keep_aspect=keep_aspect)
            if second is not None and mix > .001 and img is not None:
                other = self._get_or_create_sb_video_reader(video_path,PW,PH,channel="main-fade")
                if other:
                    alt, key2 = other.get_frame_at_bg_time(second,PW,PH,is_playing=is_playing,keep_aspect=keep_aspect)
                    if alt is not None and alt.size==img.size:
                        img, fkey = Image.blend(img,alt,mix), (fkey,key2,round(mix,4))
            self._preview_vid_frame_rgba = img
            self._preview_vid_frame_key = fkey
            return img
        except Exception:
            return None

    # ==================== 分鏡故事板即時預覽（與匯出共用同一套優先順序與時間規則） ====================
    _SB_VIDEO_EXTS = (".mp4", ".mov", ".avi", ".mkv", ".webm")

    def _has_dedicated_short_visual(self) -> bool:
        if hasattr(self, "_get_active_short_visual_path"):
            sv = self._get_active_short_visual_path()
        else:
            sv = self.ent_short_visual.text().strip() if hasattr(self, "ent_short_visual") else ""
        return bool(sv and os.path.exists(sv))

    def _is_storyboard_preview_active(self, is_short_prev: bool) -> bool:
        """
        分鏡（>= 2 鏡）一律優先於主背景欄位；9:16 預覽若有指定專屬背景，則改用專屬背景（與匯出規則一致）。
        """
        if len(getattr(self, "cached_storyboard_raws", []) or []) < 1 or not getattr(self, "storyboard_schedule", None):
            return False
        if is_short_prev and self._has_dedicated_short_visual():
            return False
        return True

    def _storyboard_item_video_spec(self, idx: int) -> Optional[Tuple[str, float, Optional[float], float]]:
        items = getattr(self, "storyboard_items", None) or []
        if not items:
            return None
        it = items[idx % len(items)]
        p = it.get("path", "") if isinstance(it, dict) else str(it)
        if p and p.lower().endswith(self._SB_VIDEO_EXTS) and os.path.exists(p):
            c_in = float(it.get("clip_in") or 0.0) if isinstance(it, dict) else 0.0
            c_out = (float(it["clip_out"]) if (isinstance(it, dict) and it.get("clip_out") is not None) else None)
            spd = float(it.get("speed") or 1.0) if isinstance(it, dict) else 1.0
            return p, c_in, c_out, spd
        return None

    def _storyboard_item_video_path(self, idx: int) -> Optional[str]:
        spec = self._storyboard_item_video_spec(idx)
        return spec[0] if spec else None

    def _get_or_create_sb_video_reader(
        self,
        path: str,
        PW: int,
        PH: int,
        async_open: bool = False,
        initial_t: float = 0.0,
        channel=None,
        alpha: bool = False,
    ) -> Optional[_AsyncPreviewVideoReader]:
        cache = getattr(self, "_sb_preview_vids", None)
        if cache is None:
            cache = {}
            self._sb_preview_vids = cache
        cache_key=(path,channel) if channel is not None else path
        reader = cache.get(cache_key)
        if reader is not None:
            # 簡易 LRU：移到最尾端避免被淘汰
            cache.pop(cache_key, None)
            cache[cache_key] = reader
            return reader
        while len(cache) >= 6 + min(6, len(getattr(self, "overlay_items", None) or ())):
            old_key, old_reader = next(iter(cache.items()))
            cache.pop(old_key, None)
            try:
                old_reader.close()
            except Exception:
                pass
        try:
            reader = _AsyncPreviewVideoReader(path, PW, PH, async_open=async_open, initial_t=initial_t,
                                              on_ready=self._notify_preview_frame, alpha=alpha)
            cache[cache_key] = reader
            return reader
        except Exception:
            logger.warning("分鏡影片預覽讀取器建立失敗：%s", path, exc_info=True)
            return None

    def _prewarm_upcoming_storyboard_video(self, t: float, PW: int, PH: int) -> None:
        """在播放接近下一個分鏡切點前 2.5 秒於背景預開影片解碼器並預解首幀，避免切換瞬間卡一幀。"""
        if not getattr(getattr(self, "audio_player", None), "is_playing", False):
            return
        sched = getattr(self, "storyboard_schedule", None) or []
        if len(sched) < 2:
            return
        for i, (s_t, e_t, idx_a) in enumerate(sched):
            if t < e_t:
                if i + 1 < len(sched) and (e_t - t) <= 4.0:
                    _, _, idx_b = sched[i + 1]
                    if idx_b != idx_a:
                        vspec = self._storyboard_item_video_spec(idx_b)
                        if vspec:
                            vp, c_in, _, _ = vspec
                            cache = getattr(self, "_sb_preview_vids", None) or {}
                            if (vp,idx_b) not in cache:
                                self._get_or_create_sb_video_reader(
                                    vp, PW, PH, async_open=True, initial_t=max(0.0, float(c_in or 0.0)), channel=idx_b
                                )
                break

    def _get_storyboard_video_frame_with_key(
        self,
        path: str,
        t_local: float,
        PW: int,
        PH: int,
        clip_in: float = 0.0,
        clip_out: Optional[float] = None,
        speed: float = 1.0,
        shot=None,
        channel=None,
    ) -> Tuple[Optional[Image.Image], Optional[tuple]]:
        """取得分鏡影片鏡位在該鏡位區域時間 t_local 的畫面與快取鍵（播放時走非同步背景解碼不卡 UI）。"""
        from core.render_engine import compute_video_loop_sample
        is_playing = self._preview_reads_async()
        reader = self._get_or_create_sb_video_reader(
            path, PW, PH, async_open=is_playing, initial_t=max(0.0, float(clip_in or 0.0)), channel=channel
        )
        if reader is None:
            return None, None
        # A prewarmed reader has a provisional 1 s duration until the source opens.
        # Paused seeks must wait for metadata before mapping reverse/loop positions.
        if reader._clip is None and (is_playing or not reader._open_clip_sync()):
            return None, None
        try:
            mode_text = self.cb_video_loop.currentText() if hasattr(self, "cb_video_loop") else "Loop"
            mode = loop_key(mode_text)
            t_bg, second, mix = compute_video_loop_sample(
                max(0., t_local), reader.duration,
                **playback(shot or dict(clip_in=clip_in, clip_out=clip_out, speed=speed),
                           mode, reader.duration, getattr(self, "storyboard_schedule", None), channel),
            )
            frame, key = reader.get_frame_at_bg_time(t_bg, PW, PH, is_playing=is_playing)
            if second is not None and mix > .001 and frame is not None:
                alt = self._get_or_create_sb_video_reader(path,PW,PH,channel=("fade",channel),initial_t=second)
                other,key2 = alt.get_frame_at_bg_time(second,PW,PH,is_playing=is_playing) if alt else (None,None)
                if other is not None and other.size==frame.size:
                    frame, key = Image.blend(frame, other, mix), (key, key2, round(mix, 4))
            return frame, key
        except Exception:
            logger.warning("分鏡影片預覽讀取失敗：%s", path, exc_info=True)
            return None, None

    def _get_storyboard_video_frame(
        self,
        path: str,
        t_local: float,
        PW: int,
        PH: int,
        clip_in: float = 0.0,
        clip_out: Optional[float] = None,
        speed: float = 1.0,
        shot=None,
        channel=None,
    ) -> Optional[Image.Image]:
        """取得分鏡影片鏡位在該鏡位區域時間 t_local 的畫面（支援 In/Out 精剪與播速）。"""
        img, _ = self._get_storyboard_video_frame_with_key(
            path, t_local, PW, PH, clip_in=clip_in, clip_out=clip_out, speed=speed, shot=shot, channel=channel
        )
        if img is not None and shot and has_camera(shot):
            return transform(img, shot, t_local)
        return img

    def _preview_overlay_layer(self, t: float, PW: int, PH: int, keep=None) -> Optional[Image.Image]:
        """覆蓋軌在歌曲時間 t 的圖層；播放時影片在背景解碼，位置、淡化與去背和匯出共用同一份程式。"""
        items = getattr(self, "overlay_items", None)
        if not items:
            return None
        key = (PW, PH, repr(items))
        if getattr(self, "_overlay_track_key", None) != key:
            old = getattr(self, "_overlay_track", None)
            track = OverlayTrack(items, PW, PH, video=self._overlay_video_frame)
            if old is not None and (old.W, old.H) == (PW, PH):
                track._pictures = old._pictures  # 拖滑桿時不必重讀圖片
            self._overlay_track, self._overlay_track_key = track, key
        return self._overlay_track.layer(t, keep)

    def _overlay_video_frame(self, index: int, item: dict, t: float):
        track = self._overlay_track
        playing = self._preview_reads_async()
        reader = self._get_or_create_sb_video_reader(
            item["path"], track.W, track.H, async_open=playing, initial_t=float(item.get("clip_in") or 0),
            channel=("overlay", index), alpha=True)
        if reader is None or (reader._clip is None and (playing or not reader._open_clip_sync())):
            return None, None
        return reader.get_frame_at_bg_time(
            source_time(item, t, reader.duration), track.W, track.H, is_playing=playing, keep_aspect=True)

    def _close_storyboard_preview_videos(self, keep=()) -> None:
        cache = getattr(self, "_sb_preview_vids", None) or {}
        if keep:
            keep = {*keep, *(it["path"] for it in getattr(self, "overlay_items", None) or ())}
        for key, reader in list(cache.items()):
            if (key[0] if isinstance(key, tuple) else key) in keep:
                continue
            cache.pop(key, None)
            try:
                if isinstance(reader, dict) and reader.get("clip") is not None:
                    reader["clip"].close()
                elif hasattr(reader, "close"):
                    reader.close()
            except Exception:
                pass
        self._sb_preview_vids = cache

    def _render_preview_storyboard_cpu(
        self,
        t: float,
        PW: int,
        PH: int,
        blur_val: int,
        blur_scaled: int,
        bg_motion_key: str,
        is_static_only: bool,
        bass_energy: float,
        c_primary: Tuple[int, int, int],
        beat_pulse: float,
        is_chorus: bool,
    ) -> Image.Image:
        """CPU 即時預覽分鏡：圖片鏡位套用背景運鏡，影片鏡位依該鏡位起播時間實際播放。"""
        all_raws = self.cached_storyboard_raws
        sb_key = (PW, PH, tuple(id(im) for im in all_raws), blur_val, is_static_only)
        if self.cached_storyboard_key != sb_key or len(self.cached_storyboard_treated) != len(all_raws):
            treated_list = []
            by_image = {}
            for src in all_raws:
                if id(src) in by_image:
                    treated_list.append(by_image[id(src)])
                    continue
                if is_static_only:
                    bf = cover_resize(src, PW, PH, resample=Image.BILINEAR)
                    treated_list.append(apply_background_treatment(bf, blur_radius=blur_scaled, atmosphere_overlay=None))
                else:
                    treated_list.append(prepare_animated_bg_base(src, PW, PH, blur_radius=blur_scaled, overscan=1.14))
                by_image[id(src)] = treated_list[-1]
            self.cached_storyboard_treated = treated_list
            self.cached_storyboard_key = sb_key

        def _treat(frame: Image.Image, shot: dict) -> Image.Image:
            """模糊 → 單鏡調色 → 壓暗與暗角，順序與匯出相同。"""
            if shot_grade.grade_key(shot):
                frame = shot_grade.apply(
                    apply_background_treatment(frame, blur_radius=blur_scaled, atmosphere_overlay=None), shot)
                return apply_background_treatment(frame, blur_radius=0, atmosphere_overlay=self.cached_atmo_overlay)
            return apply_background_treatment(frame, blur_radius=blur_scaled, atmosphere_overlay=self.cached_atmo_overlay)

        def _one(idx: int, seg_start: float) -> Image.Image:
            vspec = self._storyboard_item_video_spec(idx)
            if vspec:
                vp, c_in, c_out, spd = vspec
                fr = self._get_storyboard_video_frame(vp, t - seg_start, PW, PH, clip_in=c_in, clip_out=c_out, speed=spd, shot=self.storyboard_items[idx], channel=idx)
                if fr is not None:
                    return _treat(fr if fr.mode == "RGBA" else fr.convert("RGBA"), self.storyboard_items[idx])
            shot = self.storyboard_items[idx]
            if has_camera(shot):
                frame = cover_resize(all_raws[idx],PW,PH,resample=Image.BILINEAR)
                return _treat(transform(frame,shot,t-seg_start), shot)
            return render_animated_bg_frame(
                overscan_bg=self._graded_preview_image(
                    self.cached_storyboard_treated[idx % len(self.cached_storyboard_treated)], shot),
                W=PW, H=PH, t=t, motion_style=bg_motion_key,
                atmosphere_overlay=self.cached_atmo_overlay, bass_energy=bass_energy,
                accent_rgb=c_primary, beat_pulse=beat_pulse, is_chorus=is_chorus,
            )

        self._prewarm_upcoming_storyboard_video(t, PW, PH)
        idx_a, start_a, idx_b, start_b, blend_a = sample_storyboard_blend_ex(self.storyboard_schedule, t, crossfade_sec=0.95, shots=self.storyboard_items)
        img = _one(idx_a, start_a)
        if idx_b is not None and blend_a > 0.01:
            img_b = _one(idx_b, start_b)
            img = blend_storyboard_frames(
                img, img_b, blend_a,
                transition=normalize_storyboard_transition_key(
                    self.storyboard_items[idx_b].get("transition") or self.cb_storyboard_transition.currentText()),
            )
        return img

    def _graded_preview_image(self, image: Image.Image, shot: dict) -> Image.Image:
        """CPU 預覽的圖片鏡位只在素材或調色改變時重算。"""
        key = shot_grade.grade_key(shot)
        if key is None:
            return image
        cache = self.__dict__.setdefault("_graded_images", {})
        hit = cache.get((id(image), key))
        if hit is None or hit[0] is not image:
            if len(cache) >= 24:
                cache.clear()
            hit = cache[(id(image), key)] = (image, shot_grade.apply(image, shot))
        return hit[1]

    def _upload_preview_storyboard_slot(self, gpu_comp, idx: int, seg_start: float, t: float, PW: int, PH: int, blur_scaled: int, slot: str) -> Tuple[bool, Optional[tuple]]:
        """GPU 即時預覽：上傳分鏡鏡位至紋理槽，回傳（是否套用背景運鏡, 單鏡運鏡視窗）。"""
        shot = self.storyboard_items[idx]
        view = gpu_view(shot, t - seg_start)
        vspec = self._storyboard_item_video_spec(idx)
        if vspec:
            vp, c_in, c_out, spd = vspec
            fr, fkey = self._get_storyboard_video_frame_with_key(vp, t - seg_start, PW, PH, clip_in=c_in, clip_out=c_out, speed=spd, shot=self.storyboard_items[idx], channel=idx)
            if fr is not None:
                v_cache_key = (fkey, blur_scaled) if fkey is not None else None
                swap_fn = getattr(gpu_comp, "_try_swap_cached_slot", None)
                if v_cache_key is not None and callable(swap_fn) and swap_fn(slot, v_cache_key):
                    return False, view
                vid_img = self._prepare_gpu_preview_bg_image(fr, PW, PH, blur_scaled, use_cache=False)
                gpu_comp.set_background_array(np.asarray(vid_img, dtype=np.uint8), key=v_cache_key, slot=slot)
                return False, view
        all_raws = self.cached_storyboard_raws
        raw = all_raws[idx % len(all_raws)]
        img = self._prepare_gpu_preview_bg_image(raw, PW, PH, blur_scaled)
        gpu_comp.set_background_image(img, key=(id(raw), PW, PH, blur_scaled), slot=slot)
        return view is None, view

    def _get_preview_cd_assets(self, disc_diameter: int, accent_rgb):
        cd_src = self.ent_cd_cover.text().strip() or self.ent_visual.text().strip()
        key = (cd_src, disc_diameter, accent_rgb)
        if self.cached_cd_key == key and self.cached_cd_assets is not None:
            return self.cached_cd_assets
        cover_img = None
        try:
            if self.ent_cd_cover.text().strip() and os.path.exists(self.ent_cd_cover.text().strip()):
                cover_img = Image.open(self.ent_cd_cover.text().strip()).convert("RGBA")
            elif self.cached_bg_raw is not None:
                cover_img = self.cached_bg_raw
        except Exception:
            cover_img = None
        self.cached_cd_assets = build_vinyl_cd_assets(cover_img, disc_diameter=disc_diameter, accent_rgb=accent_rgb)
        self.cached_cd_key = key
        return self.cached_cd_assets

    def _compute_preview_spectrum(self, t: float, num_bars: int = 72):
        """計算即時預覽的音訊頻譜與峰值（未載入音訊時回傳動態示範波形）。"""
        if self.cached_audio_data is not None and len(self.cached_audio_data) > 2048:
            f_idx = int(t * self.cached_sr)
            chunk = self.cached_audio_data[f_idx : f_idx + 2048]
            target_h = compute_log_spectrum(chunk, self.cached_sr, num_bars, scale=1.0)
            if self.audio_player.is_playing:
                return self.preview_peak_tracker.update(target_h, gravity=0.95)
            return target_h, np.clip(target_h + 6.0, 0.0, 100.0)

        xs = np.linspace(0.0, np.pi * 4.0, num_bars)
        env_demo = np.sin(np.linspace(0.08, np.pi - 0.08, num_bars)) ** 0.7
        wave_demo = (
            38.0
            + 28.0 * np.abs(np.sin(xs * 1.15 + t * 2.2))
            + 22.0 * np.abs(np.cos(xs * 2.7 - t * 1.4))
        ) * env_demo
        cur_h = np.clip(wave_demo, 6.0, 96.0).astype(np.float32)
        cur_p = np.clip(cur_h + 10.0, 0.0, 102.0).astype(np.float32)
        return cur_h, cur_p

    def _render_preview_background(
        self,
        is_short_prev: bool,
        t: float,
        PW: int,
        PH: int,
        r_scale: float,
        blur_val: int,
        bass_energy: float,
        c_primary: Tuple[int, int, int],
        beat_pulse: float = 0.0,
        is_chorus: bool = False,
    ) -> Image.Image:
        """取得即時預覽背景幀（影片自動略過圖片動態，靜態圖片支援多圖故事板跨段落平滑轉場與副歌律動）。"""
        # 分鏡故事板優先：不論主背景欄位是圖片或影片，都依分鏡時間軸切換（與正式匯出一致）
        if self._is_storyboard_preview_active(is_short_prev):
            bg_motion_key_sb = normalize_bg_motion_key(self.cb_bg_motion.currentText())
            return self._render_preview_storyboard_cpu(
                t, PW, PH, blur_val,
                max(0, int(round(blur_val * r_scale))),
                bg_motion_key_sb, is_bg_motion_static(bg_motion_key_sb),
                bass_energy, c_primary, beat_pulse, is_chorus,
            )

        active_vid_path = None
        if is_short_prev:
            sv = self._get_active_short_visual_path() if hasattr(self, "_get_active_short_visual_path") else self.ent_short_visual.text().strip()
            if sv and os.path.exists(sv) and sv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                active_vid_path = sv
        if active_vid_path is None:
            mv = self.ent_visual.text().strip()
            if mv and os.path.exists(mv) and mv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                if not (is_short_prev and self.cached_short_bg_raw is not None):
                    active_vid_path = mv

        vid_t = t
        if is_short_prev:
            _rng_fn_v = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
            _s_rng_v, _ = _rng_fn_v(self.audio_duration)
            vid_t = max(0.0, t - _s_rng_v)
        vid_rgba = self._get_preview_video_frame(active_vid_path, vid_t, PW, PH) if active_vid_path else None
        if vid_rgba is not None:
            blur_scaled = max(0, int(round(blur_val * r_scale)))
            return apply_background_treatment(vid_rgba, blur_radius=blur_scaled, atmosphere_overlay=self.cached_atmo_overlay)

        bg_motion_key = normalize_bg_motion_key(self.cb_bg_motion.currentText())
        is_static_only = is_bg_motion_static(bg_motion_key)
        blur_scaled = max(0, int(round(blur_val * r_scale)))

        bg_source = None
        bg_id = "default"
        if is_short_prev and self.cached_short_bg_raw is not None:
            bg_source = self.cached_short_bg_raw
            bg_id = f"short_{id(self.cached_short_bg_raw)}"
        elif self.cached_bg_raw is not None:
            bg_source = self.cached_bg_raw
            bg_id = f"main_{id(self.cached_bg_raw)}"

        treated_key = (PW, PH, bg_id, blur_val, is_static_only)
        if self.cached_bg_treated_key != treated_key or self.cached_bg_treated_prev is None:
            if bg_source is not None:
                raw_src = bg_source
            else:
                if self.cached_default_bg is None or self.cached_default_bg_size != (PW, PH):
                    self.cached_default_bg = create_default_studio_backdrop(PW, PH)
                    self.cached_default_bg_size = (PW, PH)
                raw_src = self.cached_default_bg
            if is_static_only:
                base_fit = cover_resize(raw_src, PW, PH, resample=Image.BILINEAR)
                self.cached_bg_treated_prev = apply_background_treatment(base_fit, blur_radius=blur_scaled, atmosphere_overlay=None)
            else:
                self.cached_bg_treated_prev = prepare_animated_bg_base(raw_src, PW, PH, blur_radius=blur_scaled, overscan=1.14)
            self.cached_bg_treated_key = treated_key

        return render_animated_bg_frame(
            overscan_bg=self.cached_bg_treated_prev,
            W=PW,
            H=PH,
            t=t,
            motion_style=bg_motion_key,
            atmosphere_overlay=self.cached_atmo_overlay,
            bass_energy=bass_energy,
            accent_rgb=c_primary,
            beat_pulse=beat_pulse,
            is_chorus=is_chorus,
        )

    def _get_preview_gpu_compositor(self, PW: int, PH: int):
        """取得或重建即時預覽用的 ModernGL GPU 合成器（與匯出共用同一份 GLSL Shader，失敗自動退回 CPU）。"""
        if getattr(self, "_preview_gpu_disabled", False):
            return None
        if hasattr(self, "sw_gpu") and not self.sw_gpu.isChecked():
            return None
        comp = getattr(self, "_preview_gpu_comp", None)
        size = getattr(self, "_preview_gpu_size", None)
        if comp is not None and size == (PW, PH):
            # Other renderers may have replaced the current GL context on this
            # thread. Rebind before uploading either slot or reading the frame.
            try:
                comp.ctx.__enter__()
            except Exception:
                logger.warning("無法重新啟用預覽 GPU，改用 CPU", exc_info=True)
                self._preview_gpu_disabled = True
                return None
            return comp
        self._release_preview_gpu_compositor()
        comp = create_gpu_compositor(PW, PH)
        if comp is None:
            self._preview_gpu_disabled = True
            return None
        self._preview_gpu_comp = comp
        self._preview_gpu_size = (PW, PH)
        return comp

    def _release_preview_gpu_compositor(self) -> None:
        """釋放即時預覽 GPU OpenGL Context。"""
        comp = getattr(self, "_preview_gpu_comp", None)
        if comp is not None:
            try:
                comp.release()
            except Exception:
                pass
        self._preview_gpu_comp = None
        self._preview_gpu_size = None

    def _prepare_gpu_preview_bg_image(self, src: Image.Image, PW: int, PH: int, blur_scaled: int, use_cache: bool = True) -> Image.Image:
        """預備上傳至 GPU Texture 的背景圖（靜態圖快取預覽尺寸 RGB 與模糊結果，避免 4K 原圖在分鏡切換瞬間上傳卡頓）。"""
        if not use_cache:
            if blur_scaled > 0:
                base_fit = cover_resize(src, PW, PH, resample=Image.BILINEAR)
                return apply_background_treatment(base_fit, blur_radius=blur_scaled, atmosphere_overlay=None).convert("RGB")
            return src.convert("RGB") if src.mode != "RGB" else src

        cache = getattr(self, "_gpu_blur_bg_cache", None)
        if cache is None:
            cache = {}
            self._gpu_blur_bg_cache = cache
        ckey = (id(src), PW, PH, blur_scaled)
        hit = cache.get(ckey)
        if hit is not None and hit[0] is src:
            return hit[1]
        if blur_scaled > 0:
            base_fit = cover_resize(src, PW, PH, resample=Image.BILINEAR)
            prepared = apply_background_treatment(base_fit, blur_radius=blur_scaled, atmosphere_overlay=None).convert("RGB")
        else:
            # 圖片超過預覽尺寸時先預縮為 RGB（保留 1.14x 運鏡空間），避免分鏡切換時把整張 4K 圖上傳 GPU 卡一幀
            tw, th = max(PW, int(round(PW * 1.15))), max(PH, int(round(PH * 1.15)))
            if src.width > tw or src.height > th:
                prepared = cover_resize(src, tw, th, resample=Image.BILINEAR).convert("RGB")
            else:
                prepared = src.convert("RGB") if src.mode != "RGB" else src
        if len(cache) >= 16:
            cache.clear()
        cache[ckey] = (src, prepared)
        return prepared

    def _draw_preview_overlays(
        self,
        overlay: Image.Image,
        W: int,
        H: int,
        PW: int,
        PH: int,
        r_scale: float,
        t: float,
        is_short_prev: bool,
        color_key: str,
        c_primary: Tuple[int, int, int],
        c_glow: Tuple[int, int, int],
        current_heights: np.ndarray,
        current_peaks: np.ndarray,
        offsets: Tuple[int, int, int, int, int, int, int],
        flags: Tuple[bool, bool, bool],
        is_chorus: bool = False,
        beat_pulse: float = 0.0,
        skip_cpu_wave: bool = False,
    ) -> None:
        """在透明圖層繪製寬銀幕黑邊、聲浪、旋轉 CD、進度條、開場標題卡與即時字幕，並更新拖曳命中框。"""
        off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_sub_x, off_sub_y, off_wave_y = offsets
        use_cd, use_wave, use_pb = flags

        if (not is_short_prev) and hasattr(self, "sw_letterbox") and self.sw_letterbox.isChecked():
            draw_cinema_letterbox_on_overlay(overlay, PW, PH, accent_rgb=c_primary)
            inside_bars = overlay.getchannel("A").point(lambda v: 255 - v)
        else:
            inside_bars = None

        cd_diam_full = CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200)
        cd_diam_s = max(48, int(round(cd_diam_full * r_scale)))
        cd_x_f, cd_y_f, pb_x1_f, pb_y_f, pb_w_f, wave_cy_f, wave_bot_y_f = get_default_layout_positions(
            W, H, off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_wave_y, cd_diameter=cd_diam_full
        )
        cd_x = int(round(cd_x_f * r_scale))
        cd_y = int(round(cd_y_f * r_scale))
        pb_x1 = int(round(pb_x1_f * r_scale))
        pb_y = int(round(pb_y_f * r_scale))
        pb_w = max(60, int(round(pb_w_f * r_scale)))
        wave_cy = int(round(wave_cy_f * r_scale))
        wave_bot_y = int(round(wave_bot_y_f * r_scale))

        if use_wave:
            w_key = self._get_effective_wave_style_key(is_short_prev)
            if not skip_cpu_wave:
                draw_waveform_on_overlay(
                    overlay=overlay,
                    W=PW,
                    H=PH,
                    heights=current_heights,
                    wave_style=w_key,
                    color_label=color_key,
                    cd_center_x=cd_x + cd_diam_s // 2,
                    cd_center_y=cd_y + cd_diam_s // 2,
                    cd_diameter=cd_diam_s,
                    enable_cd=use_cd,
                    wave_cy=wave_cy,
                    wave_bot_y=wave_bot_y,
                    peaks=current_peaks,
                    wave_width_pct=self.sl_wave_width.value() if hasattr(self, "sl_wave_width") else 86,
                )
            if w_key == "circular_cd":
                self.last_wave_bbox = None
            elif w_key == "bottom_spectrum":
                self.last_wave_bbox = (int(W * 0.05), max(0, wave_bot_y_f - 150), int(W * 0.95), min(H, wave_bot_y_f + 26))
            else:
                self.last_wave_bbox = (int(W * 0.05), max(0, wave_cy_f - 90), int(W * 0.95), min(H, wave_cy_f + 90))
        else:
            self.last_wave_bbox = None

        layer = self._preview_overlay_layer(t, PW, PH, inside_bars)
        if layer is not None:
            overlay.alpha_composite(layer)

        if use_cd:
            cd_assets = self._get_preview_cd_assets(cd_diam_s, c_primary)
            s_title = self.ent_song_title.text().strip() or "Dreamer Studio"
            f_title = self._get_cached_font(self.ent_font.text().strip(), max(11, int(round(26 * r_scale))))
            cd_bbox_s = draw_cd_on_overlay(
                overlay=overlay,
                cd_x=cd_x,
                cd_y=cd_y,
                disc_diameter=cd_diam_s,
                t=t,
                disc_assets=cd_assets,
                song_title=s_title,
                font_title=f_title,
                accent_rgb=c_primary,
            )
            self.last_cd_bbox = tuple(int(round(v / r_scale)) for v in cd_bbox_s)
        else:
            self.last_cd_bbox = None

        if use_pb:
            font_time = self._get_cached_font("arialbd.ttf", max(11, int(round(30 * r_scale))))
            if is_short_prev:
                _rng_fn = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                s_rng, e_rng = _rng_fn(self.audio_duration)
                pb_t_show = max(0.0, t - s_rng)
                pb_dur_show = max(1.0, e_rng - s_rng)
            else:
                pb_t_show = t if self.audio_duration > 0 else 74.0
                pb_dur_show = self.audio_duration if self.audio_duration > 0 else 210.0
            pb_bbox_s = draw_progress_bar_on_overlay(
                overlay=overlay,
                pb_x1=pb_x1,
                pb_y=pb_y,
                pb_w=pb_w,
                t=pb_t_show,
                duration=pb_dur_show,
                color_label=color_key,
                font_time=font_time,
            )
            self.last_pb_bbox = tuple(int(round(v / r_scale)) for v in pb_bbox_s)
        else:
            self.last_pb_bbox = None

        subtitles, word_map = self._get_cached_subtitles()
        f_sz_txt = self.cb_short_fsize.currentText() if is_short_prev else self.cb_font_size.currentText()
        f_size_full = parse_font_size_int(f_sz_txt, 50)
        f_size_s = max(13, int(round(f_size_full * r_scale)))
        prefer_serif = hasattr(self, "sw_serif_font") and self.sw_serif_font.isChecked()
        font_main = self._get_cached_font(self.ent_font.text().strip(), f_size_s, prefer_serif=prefer_serif)
        font_sub = self._get_cached_font(self.ent_font.text().strip(), max(10, int(round(f_size_s * 0.62))), prefer_serif=prefer_serif)
        font_prev = self._get_cached_font(self.ent_font.text().strip(), max(10, int(round(f_size_s * 0.72))), prefer_serif=prefer_serif)
        bd_key = normalize_sub_backdrop_key(
            self.cb_short_backdrop.currentText() if is_short_prev else self.cb_sub_backdrop.currentText()
        )
        eff_key = normalize_subtitle_effect_key(self.cb_sub_effect.currentText())

        # 播放中、或已有字幕且時間已離開 0 秒起點時，100% 依真實時間軸顯示（零幽靈字幕！）
        show_sub_fallback = (not self.audio_player.is_playing) and (not subtitles or t < 0.05)

        poster_on = hasattr(self, "sw_poster_overlay") and self.sw_poster_overlay.isChecked()
        if poster_on:
            if is_short_prev:
                _rng_fn = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                s_rng_ic, _ = _rng_fn(self.audio_duration)
                intro_rel_t = max(0.0, t - s_rng_ic)
                ic_ox = int(getattr(self, "short_intro_card_offset_x_val", 0))
                ic_oy = int(getattr(self, "short_intro_card_offset_y_val", 0))
            else:
                intro_rel_t = t
                ic_ox = int(getattr(self, "intro_card_offset_x_val", 0))
                ic_oy = int(getattr(self, "intro_card_offset_y_val", 0))

            is_playing_now = bool(self.audio_player.is_playing)
            is_dragging_ic = getattr(self, "dragging_target", None) == "intro_card"
            live_full = (not is_playing_now) or is_dragging_ic
            p_scale = (min(W, H) / 1080.0) * r_scale
            f_pt = self._get_cached_font(self.ent_font.text().strip(), max(13, int(round(62 * p_scale))), prefer_serif=True)
            f_ps = self._get_cached_font(self.ent_font.text().strip(), max(10, int(round(25 * p_scale))), prefer_serif=True)
            f_pb = self._get_cached_font(self.ent_font.text().strip(), max(10, int(round(32 * p_scale))), prefer_serif=True)
            ic_bbox_s = draw_editorial_poster_on_overlay(
                overlay=overlay,
                W=PW,
                H=PH,
                t=intro_rel_t,
                song_title=self.ent_song_title.text().strip(),
                poster_subtitle=self.ent_poster_subtitle.text().strip() if hasattr(self, "ent_poster_subtitle") else "",
                brand_left=self.ent_poster_brand_left.text().strip() if hasattr(self, "ent_poster_brand_left") else "",
                brand_right=self.ent_poster_brand_right.text().strip() if hasattr(self, "ent_poster_brand_right") else "",
                font_title=f_pt,
                font_sub=f_ps,
                font_brand=f_pb,
                glow_rgb=c_glow,
                offset_x=int(round(ic_ox * r_scale)),
                offset_y=int(round(ic_oy * r_scale)),
                is_live_preview=live_full,
            )
            self.last_intro_card_bbox = tuple(int(round(v / r_scale)) for v in ic_bbox_s) if ic_bbox_s else None
        elif hasattr(self, "sw_intro_card") and self.sw_intro_card.isChecked():
            if is_short_prev:
                _rng_fn = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                s_rng_ic, _ = _rng_fn(self.audio_duration)
                intro_rel_t = max(0.0, t - s_rng_ic)
                ic_ox = int(getattr(self, "short_intro_card_offset_x_val", 0))
                ic_oy = int(getattr(self, "short_intro_card_offset_y_val", 0))
            else:
                intro_rel_t = t
                ic_ox = int(getattr(self, "intro_card_offset_x_val", 0))
                ic_oy = int(getattr(self, "intro_card_offset_y_val", 0))

            is_playing_now = bool(self.audio_player.is_playing)
            is_dragging_ic = getattr(self, "dragging_target", None) == "intro_card"
            # 9:16 暫停預覽時一律顯示開場歌名方便拖曳排版；播放中依真實前 4.2 秒平滑淡入淡出
            show_intro_preview = (
                is_dragging_ic
                or (intro_rel_t <= 4.3)
                or (is_short_prev and not is_playing_now)
            )
            if show_intro_preview:
                live_full = (not is_playing_now) and (intro_rel_t <= 0.05 or is_short_prev or is_dragging_ic)
                ic_bbox_s = draw_intro_title_card_on_overlay(
                    overlay=overlay,
                    W=PW,
                    H=PH,
                    t=intro_rel_t,
                    song_title=self.ent_song_title.text().strip() or "Dreamer Studio",
                    font_title=font_main,
                    font_sub=font_sub,
                    accent_rgb=c_primary,
                    glow_rgb=c_glow,
                    offset_x=int(round(ic_ox * r_scale)),
                    offset_y=int(round(ic_oy * r_scale)),
                    is_live_preview=live_full,
                )
                self.last_intro_card_bbox = tuple(int(round(v / r_scale)) for v in ic_bbox_s) if ic_bbox_s else None
            else:
                self.last_intro_card_bbox = None
        else:
            self.last_intro_card_bbox = None

        show_sub = True if is_short_prev else (self.sw_subtitles.isChecked() if hasattr(self, "sw_subtitles") else True)
        if show_sub:
            kinetic_on = hasattr(self, "sw_kinetic_chorus") and self.sw_kinetic_chorus.isChecked()
            sub_bbox_s = draw_subtitle_on_overlay(
                overlay=overlay,
                W=PW,
                H=PH,
                t=t,
                subtitles=subtitles,
                word_timing_map=word_map,
                font_main=font_main,
                font_sub=font_sub,
                font_preview=font_prev,
                subtitle_effect=eff_key,
                enable_glow=self.sw_glow.isChecked(),
                accent_rgb=c_primary,
                sub_offset_x=int(round(off_sub_x * r_scale)),
                sub_offset_y=int(round(off_sub_y * r_scale)),
                cache=self.preview_sub_cache,
                is_live_preview=show_sub_fallback,
                sub_backdrop=bd_key,
                glow_rgb_override=c_glow,
                is_chorus=(is_chorus and kinetic_on),
                beat_pulse=(beat_pulse if kinetic_on else 0.0),
                enable_section_styles=(self.sw_section_styles.isChecked() if hasattr(self, "sw_section_styles") else False),
                bilingual_sub_color=(self.cb_bilingual_color.currentText() if hasattr(self, "cb_bilingual_color") else "soft_white"),
            )
            self.last_sub_bbox = tuple(int(round(v / r_scale)) for v in sub_bbox_s) if sub_bbox_s else None
        else:
            self.last_sub_bbox = None

        # 9:16 直式右側「訂閱／按讚」動態引導（暫停預覽時一律顯示以便拖曳排版；播放時依實際時機平滑滑入）
        if H > W and hasattr(self, "sw_short_cta") and self.sw_short_cta.isChecked():
            if is_short_prev:
                _rng_fn = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                s_rng, e_rng = _rng_fn(self.audio_duration)
                cta_t = max(0.0, t - s_rng)
                cta_dur = max(1.0, e_rng - s_rng)
            else:
                cta_t = t
                cta_dur = self.audio_duration if self.audio_duration > 0 else 30.0
            font_cta = self._get_cached_font(self.ent_font.text().strip(), max(11, int(round(28 * r_scale))))
            cta_bboxes_s = draw_short_cta_on_overlay(
                overlay=overlay,
                W=PW,
                H=PH,
                t=cta_t,
                duration=cta_dur,
                font_cta=font_cta,
                cta_style=normalize_short_cta_style_key(self.cb_short_cta_style.currentText()),
                cta_timing=normalize_short_cta_timing_key(self.cb_short_cta_timing.currentText()),
                accent_rgb=c_primary,
                glow_rgb=c_glow,
                offset_x=int(round(self.short_cta_offset_x_val * r_scale)),
                offset_y=int(round(self.short_cta_offset_y_val * r_scale)),
                sub_offset_x=int(round(self.short_cta_sub_offset_x_val * r_scale)),
                sub_offset_y=int(round(self.short_cta_sub_offset_y_val * r_scale)),
                beat_pulse=beat_pulse,
                is_live_preview=(not self.audio_player.is_playing),
            )
            if cta_bboxes_s:
                self.last_cta_like_bbox = tuple(int(round(v / r_scale)) for v in cta_bboxes_s["like"])
                self.last_cta_sub_bbox = tuple(int(round(v / r_scale)) for v in cta_bboxes_s["sub"])
            else:
                self.last_cta_like_bbox = None
                self.last_cta_sub_bbox = None
        else:
            self.last_cta_like_bbox = None
            self.last_cta_sub_bbox = None

        # 頻道 Logo / 浮水印（16:9 與 9:16 各自獨立可拖曳）
        wm_path = self.ent_watermark.text().strip() if hasattr(self, "ent_watermark") else ""
        if hasattr(self, "sw_watermark") and self.sw_watermark.isChecked() and wm_path and os.path.isfile(wm_path):
            wm_pct = self.sl_wm_size.value()
            wm_op = self.sl_wm_opacity.value()
            wm_tw = max(24, int(round(min(PW, PH) * (wm_pct / 100.0))))
            wm_key = (wm_path, wm_tw, wm_op)
            if self._watermark_preview_cache_key != wm_key:
                self._watermark_preview_cache_img = prepare_watermark_asset(wm_path, target_width=wm_tw, opacity_pct=wm_op)
                self._watermark_preview_cache_key = wm_key
            wm_ox = int(round((self.short_watermark_offset_x_val if is_short_prev else self.watermark_offset_x_val) * r_scale))
            wm_oy = int(round((self.short_watermark_offset_y_val if is_short_prev else self.watermark_offset_y_val) * r_scale))
            wm_bbox_s = draw_watermark_on_overlay(
                overlay=overlay, W=PW, H=PH, watermark_img=self._watermark_preview_cache_img,
                offset_x=wm_ox, offset_y=wm_oy,
            )
            self.last_watermark_bbox = tuple(int(round(v / r_scale)) for v in wm_bbox_s) if wm_bbox_s else None
        else:
            self.last_watermark_bbox = None

    def _is_remotion_live_preview_active(self, is_short_prev: bool) -> bool:
        if is_short_prev:
            return bool(hasattr(self, "sw_short_remotion") and self.sw_short_remotion.isChecked())
        return bool(hasattr(self, "sw_remotion_renderer") and self.sw_remotion_renderer.isChecked())

    def _get_remotion_preview_bg_image(
        self,
        is_short_prev: bool,
        t: float,
        PW: int,
        PH: int,
        r_scale: float,
        bass_energy: float,
        beat_pulse: float,
        is_chorus: bool,
    ) -> Image.Image:
        sb_active = self._is_storyboard_preview_active(is_short_prev)
        if sb_active:
            # 商業排版播放卡中央為 16:9 視窗，分鏡預覽改以 16:9 畫幅取樣避免先裁成 9:16 再塞入 16:9 框
            sb_w = max(480, PW)
            sb_h = max(270, int(round(sb_w * 9.0 / 16.0))) if PH > PW else PH
            bg_motion_key_sb = (
                normalize_bg_motion_key(self.cb_bg_motion.currentText())
                if hasattr(self, "cb_bg_motion")
                else "static"
            )
            sb_img = self._render_preview_storyboard_cpu(
                t,
                sb_w,
                sb_h,
                0,
                0,
                bg_motion_key_sb,
                is_bg_motion_static(bg_motion_key_sb),
                bass_energy,
                (255, 255, 255),
                beat_pulse,
                is_chorus,
            )
            if sb_img is not None:
                return sb_img

        active_vid_path = None
        if is_short_prev:
            sv = self._get_active_short_visual_path() if hasattr(self, "_get_active_short_visual_path") else self.ent_short_visual.text().strip()
            if sv and os.path.exists(sv) and sv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                active_vid_path = sv
        if active_vid_path is None:
            mv = self.ent_visual.text().strip()
            if mv and os.path.exists(mv) and mv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                if not (is_short_prev and self.cached_short_bg_raw is not None):
                    active_vid_path = mv

        if active_vid_path:
            vid_t = t
            if is_short_prev:
                _rng_fn_v = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                _s_rng_v, _ = _rng_fn_v(self.audio_duration)
                vid_t = max(0.0, t - _s_rng_v)
            # 保留原始影片比例（如 16:9），避免被預覽解碼器先 cover_resize 裁成 9:16 後再塞進 16:9 商業排版框
            vid_rgba = self._get_preview_video_frame(active_vid_path, vid_t, PW, PH, keep_aspect=True)
            if vid_rgba is not None:
                return vid_rgba

        if is_short_prev:
            orig_short = getattr(self, "cached_short_bg_orig", None)
            if orig_short is not None:
                return orig_short
            if self.cached_short_bg_raw is not None:
                return self.cached_short_bg_raw
        orig_main = getattr(self, "cached_bg_orig", None)
        if orig_main is not None:
            return orig_main
        if self.cached_bg_raw is not None:
            return self.cached_bg_raw
        if self.cached_default_bg is None or self.cached_default_bg_size != (PW, PH):
            self.cached_default_bg = create_default_studio_backdrop(PW, PH)
            self.cached_default_bg_size = (PW, PH)
        return self.cached_default_bg

    def _clear_preview_boxes(self) -> None:
        """畫面上沒有可拖曳的圖層時，一併取消命中框。"""
        self.last_cd_bbox = self.last_pb_bbox = self.last_sub_bbox = self.last_wave_bbox = None
        self.last_intro_card_bbox = self.last_cta_like_bbox = self.last_cta_sub_bbox = None
        self.last_watermark_bbox = None

    def _show_preview(self, picture: Image.Image, fade: float, canvas_wh, is_short_prev: bool) -> None:
        tail = getattr(self, "_opener_tail", None)
        if fade < 0.999 and tail is not None:
            picture = Image.blend(tail.convert("RGB").resize(picture.size), picture.convert("RGB"), fade)
        elif fade < 0.999:
            picture = picture.convert("RGB").point(lambda v: int(v * fade))
        self.canvas.set_frame_pil(picture, canvas_wh, is_short_mode=is_short_prev)
        if not self.dragging_target:
            self._update_canvas_guides()  # The selected part may have moved or gone.
        self._last_preview_error_sig = None

    def update_live_preview(self):
        if hasattr(self, "style_grid"):
            self.style_grid.touch()
        try:
            (
                aspect_str,
                off_cd_x,
                off_cd_y,
                off_pb_x,
                off_pb_y,
                off_sub_x,
                off_sub_y,
                off_wave_y,
                use_cd,
                use_wave,
                use_pb,
            ) = self._get_active_aspect_and_offsets()
            is_short_prev = self.preview_mode == "short"
            W, H = get_canvas_size(normalize_aspect_key(aspect_str))

            dpr = max(1.0, min(2.0, float(self.canvas.devicePixelRatioF())))
            box_w = max(460, int(round((self.canvas.width() - 20) * dpr)))
            box_h = max(270, int(round((self.canvas.height() - 20) * dpr)))
            r_scale = min(0.68, max(min(box_w / W, box_h / H), 0.36))
            PW = max(160, int(round(W * r_scale)))
            PH = max(160, int(round(H * r_scale)))

            t = float(self.preview_time)
            fade = 1.0
            self._opener_shown = False
            self._opener_tail = None
            if not is_short_prev and hasattr(self, "prelude_preview"):
                opener, fade = self.prelude_preview.frame(t, PW, PH, wait=not self._preview_reads_async())
                self._opener_tail = self.prelude_preview.tail(fade, PW, PH)
                if opener is not None:
                    self._clear_preview_boxes()
                    self._opener_shown = True
                    self._show_preview(opener, 1.0, (W, H), False)
                    return
            dim_val = self.sl_dim.value()
            blur_val = self.sl_blur.value()
            vig_on = self.sw_vignette.isChecked()
            scrim_on = self.sw_scrim.isChecked()
            color_key = normalize_color_key(self.cb_color.currentText())
            c_primary, c_secondary, c_glow = get_theme_colors(color_key)

            beat_pulse, is_chorus = sample_rhythm_at(self.rhythm_data, t)
            current_heights, current_peaks = self._compute_preview_spectrum(t, num_bars=72)
            if is_chorus:
                current_heights = np.clip(current_heights * (1.16 + 0.06 * beat_pulse), 0.0, 100.0)
                current_peaks = np.clip(current_peaks * 1.12, 0.0, 102.0)
            bass_energy = float(np.mean(current_heights[:9]))

            # Remotion 商業排版即時預覽管線（9:16 與 16:9 皆支援 30fps 直接於主畫布呈現）
            if self._is_remotion_live_preview_active(is_short_prev):
                bg_src = self._get_remotion_preview_bg_image(
                    is_short_prev, t, PW, PH, r_scale, bass_energy, beat_pulse, is_chorus
                )
                subtitles, _ = self._get_cached_subtitles()
                if is_short_prev:
                    tpl_key = (
                        "editorial_poster"
                        if (hasattr(self, "cb_short_remotion_template") and self.cb_short_remotion_template.currentIndex() == 1)
                        else "luxury_card"
                    )
                    fnt_key = (
                        "wenkai_tc"
                        if (hasattr(self, "cb_short_remotion_font") and self.cb_short_remotion_font.currentIndex() == 1)
                        else "shippori_mincho"
                    )
                    enable_sub = True
                    enable_wav = bool(use_wave)
                    _rng_fn_rem = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                    _s_rem, _e_rem = _rng_fn_rem(self.audio_duration)
                    rem_total_sec = max(1.0, float(_e_rem - _s_rem))
                    rem_prog_t = max(0.0, min(rem_total_sec, t - float(_s_rem)))
                else:
                    tpl_key = (
                        "editorial_poster"
                        if (hasattr(self, "cb_remotion_template") and self.cb_remotion_template.currentIndex() == 1)
                        else "luxury_card"
                    )
                    fnt_key = (
                        "wenkai_tc"
                        if (hasattr(self, "cb_remotion_font") and self.cb_remotion_font.currentIndex() == 1)
                        else "shippori_mincho"
                    )
                    enable_sub = bool(self.sw_subtitles.isChecked()) if hasattr(self, "sw_subtitles") else True
                    enable_wav = bool(use_wave)
                    rem_total_sec = max(1.0, float(self.audio_duration or 180.0))
                    rem_prog_t = t

                bpm_val = float(self.rhythm_data.get("bpm", 0.0) or 0.0) if isinstance(self.rhythm_data, dict) else 0.0
                base_brand_left = self.ent_poster_brand_left.text().strip() if hasattr(self, "ent_poster_brand_left") else ""
                short_brand_left = self.ent_short_brand_left.text().strip() if hasattr(self, "ent_short_brand_left") else ""
                eff_brand_left = (short_brand_left or base_brand_left) if is_short_prev else base_brand_left
                base_brand_right = self.ent_poster_brand_right.text().strip() if hasattr(self, "ent_poster_brand_right") else ""
                short_brand_right = self.ent_short_brand_right.text().strip() if hasattr(self, "ent_short_brand_right") else ""
                eff_brand_right = (short_brand_right or base_brand_right) if is_short_prev else base_brand_right
                base_sub = self.ent_poster_subtitle.text().strip() if hasattr(self, "ent_poster_subtitle") else ""
                short_sub = self.ent_short_subtitle.text().strip() if hasattr(self, "ent_short_subtitle") else ""
                eff_sub = (short_sub or base_sub) if is_short_prev else base_sub
                eff_brand_logo = (
                    self.ent_short_brand_logo.text().strip()
                    if (is_short_prev and hasattr(self, "ent_short_brand_logo"))
                    else ""
                )
                eff_bg_blur = (
                    float(self.sl_short_remotion_blur.value())
                    if (is_short_prev and hasattr(self, "sl_short_remotion_blur"))
                    else float(blur_val)
                )
                composed = render_remotion_live_preview(
                    bg_image=bg_src,
                    pw=PW,
                    ph=PH,
                    t=t,
                    total_sec=rem_total_sec,
                    progress_t=rem_prog_t,
                    template=tpl_key,
                    font_choice=fnt_key,
                    song_title=self.ent_song_title.text().strip() if hasattr(self, "ent_song_title") else "",
                    poster_subtitle=eff_sub,
                    brand_left=eff_brand_left,
                    brand_right=eff_brand_right,
                    brand_right_logo_path=eff_brand_logo,
                    bpm=bpm_val,
                    subtitles=subtitles,
                    wave_heights=current_heights,
                    enable_subtitles=enable_sub,
                    enable_wave=enable_wav,
                    bg_blur_px=eff_bg_blur,
                    layer=self._preview_overlay_layer(t, PW, PH),
                )
                self._clear_preview_boxes()
                # 即時預覽同步套用片尾收束特效（CRT 電視關機 0.45s / 中心漩渦坍縮 0.60s）
                if hasattr(self, "cb_ending_effect"):
                    end_fx_key = normalize_ending_effect_key(self.cb_ending_effect.currentText())
                    end_fx_dur = get_ending_effect_duration(end_fx_key)
                    if end_fx_dur > 0.0:
                        if is_short_prev:
                            _rng_fn = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                            _, clip_end = _rng_fn(self.audio_duration)
                        else:
                            clip_end = float(self.audio_duration)
                        if clip_end > end_fx_dur and t >= (clip_end - end_fx_dur):
                            fx_arr = apply_ending_effect_to_frame(
                                np.array(composed), t=t, effect_start=(clip_end - end_fx_dur), ending_effect=end_fx_key
                            )
                            composed = Image.fromarray(fx_arr)
                self._show_preview(composed, fade, (W, H), is_short_prev)
                self._last_preview_error_sig = None
                return

            p_key = normalize_particle_style_key(self.cb_particle_style.currentText()) if hasattr(self, "cb_particle_style") else "none"
            bg_motion_key = normalize_bg_motion_key(self.cb_bg_motion.currentText())
            # 與 render_engine.py 保持 100% 一致：stardust 模式交由 CPU 管線繪製柔焦微光星塵（GPU 預覽原本漏畫光點）
            gpu_comp = None if bg_motion_key == "stardust" else self._get_preview_gpu_compositor(PW, PH)
            overlay = Image.new("RGBA", (PW, PH), (0, 0, 0, 0))

            if gpu_comp is not None:
                # 統一 GPU Shader 預覽管線（與正式匯出共用同一份 GLSL Shader：背景/轉場/暗角/粒子/SDF 聲浪）
                self._draw_preview_overlays(
                    overlay=overlay,
                    W=W,
                    H=H,
                    PW=PW,
                    PH=PH,
                    r_scale=r_scale,
                    t=t,
                    is_short_prev=is_short_prev,
                    color_key=color_key,
                    c_primary=c_primary,
                    c_glow=c_glow,
                    current_heights=current_heights,
                    current_peaks=current_peaks,
                    offsets=(off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_sub_x, off_sub_y, off_wave_y),
                    flags=(use_cd, use_wave, use_pb),
                    is_chorus=is_chorus,
                    beat_pulse=beat_pulse,
                    skip_cpu_wave=True,
                )

                bg_motion_key = normalize_bg_motion_key(self.cb_bg_motion.currentText())
                blur_scaled = max(0, int(round(blur_val * r_scale)))
                active_vid_path = None
                if is_short_prev:
                    sv = self._get_active_short_visual_path() if hasattr(self, "_get_active_short_visual_path") else self.ent_short_visual.text().strip()
                    if sv and os.path.exists(sv) and sv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                        active_vid_path = sv
                if active_vid_path is None:
                    mv = self.ent_visual.text().strip()
                    if mv and os.path.exists(mv) and mv.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
                        if not (is_short_prev and self.cached_short_bg_raw is not None):
                            active_vid_path = mv

                sb_active = self._is_storyboard_preview_active(is_short_prev)
                vid_t = t
                if is_short_prev:
                    _rng_fn_v = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                    _s_rng_v, _ = _rng_fn_v(self.audio_duration)
                    vid_t = max(0.0, t - _s_rng_v)
                vid_rgba = self._get_preview_video_frame(active_vid_path, vid_t, PW, PH) if (active_vid_path and not sb_active) else None
                blend_ratio = 0.0
                z_b = px_b = py_b = view_a = view_b = look_a = look_b = None
                trans_key = normalize_storyboard_transition_key(self.cb_storyboard_transition.currentText()) if hasattr(self, "cb_storyboard_transition") else "crossfade"
                if sb_active:
                    # 分鏡故事板優先（與匯出一致）：圖片鏡位套用運鏡，影片鏡位依鏡位起播時間實際播放
                    self._prewarm_upcoming_storyboard_video(t, PW, PH)
                    idx_a, start_a, idx_b, start_b, blend_ratio = sample_storyboard_blend_ex(self.storyboard_schedule, t, crossfade_sec=0.95, shots=self.storyboard_items)
                    mot_a, view_a = self._upload_preview_storyboard_slot(gpu_comp, idx_a, start_a, t, PW, PH, blur_scaled, "a")
                    look_a = self.storyboard_items[idx_a]
                    mot_b = mot_a
                    if idx_b is not None and blend_ratio > 0.005:
                        look_b = self.storyboard_items[idx_b]
                        trans_key = look_b.get("transition") or trans_key
                        mot_b, view_b = self._upload_preview_storyboard_slot(gpu_comp, idx_b, start_b, t, PW, PH, blur_scaled, "b")
                    else:
                        blend_ratio = 0.0
                    z_m, px_m, py_m = compute_motion_uv_params(t, bg_motion_key, bass_energy, beat_pulse, is_chorus)
                    z_a, px_a, py_a = (z_m, px_m, py_m) if mot_a else (1.0, 0.0, 0.0)
                    z_b, px_b, py_b = (z_m, px_m, py_m) if mot_b else (1.0, 0.0, 0.0)
                elif vid_rgba is not None:
                    v_key = (getattr(self, "_preview_vid_frame_key", None), blur_scaled)
                    if getattr(self, "_preview_vid_gpu_key", None) != v_key or getattr(self, "_preview_vid_gpu_arr", None) is None:
                        vid_img = self._prepare_gpu_preview_bg_image(vid_rgba, PW, PH, blur_scaled, use_cache=False)
                        self._preview_vid_gpu_arr = np.asarray(vid_img, dtype=np.uint8)
                        self._preview_vid_gpu_key = v_key
                    gpu_comp.set_background_array(self._preview_vid_gpu_arr, key=v_key, slot="a")
                    z_a, px_a, py_a = 1.0, 0.0, 0.0
                else:
                    if is_short_prev and self.cached_short_bg_raw is not None:
                        raw_src = self.cached_short_bg_raw
                    elif self.cached_bg_raw is not None:
                        raw_src = self.cached_bg_raw
                    else:
                        if self.cached_default_bg is None or self.cached_default_bg_size != (PW, PH):
                            self.cached_default_bg = create_default_studio_backdrop(PW, PH)
                            self.cached_default_bg_size = (PW, PH)
                        raw_src = self.cached_default_bg
                    img_a = self._prepare_gpu_preview_bg_image(raw_src, PW, PH, blur_scaled)
                    gpu_comp.set_background_image(img_a, key=(id(raw_src), PW, PH, blur_scaled), slot="a")
                    z_a, px_a, py_a = compute_motion_uv_params(t, bg_motion_key, bass_energy, beat_pulse, is_chorus)

                cd_diam_full = CD_SIZE_MAP.get(self.cb_cd_size.currentText(), 200)
                cd_diam_s = max(48, int(round(cd_diam_full * r_scale)))
                cd_x_f, cd_y_f, _, _, _, wave_cy_f, wave_bot_y_f = get_default_layout_positions(
                    W, H, off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_wave_y, cd_diameter=cd_diam_full
                )
                w_key = self._get_effective_wave_style_key(is_short_prev) if use_wave else "none"
                if w_key == "circular_cd" and not use_cd:
                    w_key = "none"
                flash_alpha = (
                    (0.14 * beat_pulse if is_chorus else (0.04 * beat_pulse if beat_pulse > 0.6 else 0.0))
                    if bg_motion_key == "beat_pulse"
                    else 0.0
                )
                frame_rgb = gpu_comp.compose_frame(
                    overlay_rgba=overlay,
                    zoom=z_a,
                    pan_x_norm=px_a,
                    pan_y_norm=py_a,
                    zoom_b=z_b,
                    pan_x_b=px_b,
                    pan_y_b=py_b,
                    blend_ratio=blend_ratio,
                    transition=trans_key,
                    bg_dim_pct=dim_val,
                    enable_vignette=vig_on,
                    enable_scrim=scrim_on,
                    flash_rgb=c_primary,
                    flash_alpha=flash_alpha,
                    t=t,
                    beat_pulse=beat_pulse,
                    is_chorus=is_chorus,
                    particle_style=p_key,
                    color_primary=c_primary,
                    color_secondary=c_secondary,
                    color_glow=c_glow,
                    wave_style=w_key,
                    wave_heights=current_heights if use_wave else None,
                    wave_peaks=current_peaks if use_wave else None,
                    wave_cy=float(wave_cy_f * r_scale),
                    wave_bot_y=float(wave_bot_y_f * r_scale),
                    cd_center=(float(cd_x_f * r_scale + cd_diam_s * 0.5), float(cd_y_f * r_scale + cd_diam_s * 0.5)),
                    cd_rad=float(cd_diam_s * 0.5),
                    color_grade=(self.cb_color_grade.currentText() if hasattr(self, "cb_color_grade") else "none"),
                    chroma_ab=(
                        0.0045 * float(beat_pulse)
                        if (hasattr(self, "sw_beat_chroma") and self.sw_beat_chroma.isChecked() and is_chorus and beat_pulse > 0.55)
                        else 0.0
                    ),
                    view=view_a,
                    view_b=view_b,
                    look=look_a,
                    look_b=look_b,
                )
                composed = Image.fromarray(frame_rgb)
            else:
                grade_txt = self.cb_color_grade.currentText() if hasattr(self, "cb_color_grade") else "none"
                has_look = bool(grade_txt) and grade_txt != "none" and "原色" not in grade_txt
                atmo_key = (PW, PH, dim_val, vig_on, scrim_on, has_look)
                if self.cached_atmo_key != atmo_key or self.cached_atmo_overlay is None:
                    # 全片濾鏡夾在壓暗與暗角之間，順序與匯出相同
                    edges = dict(enable_vignette=vig_on, enable_scrim=scrim_on)
                    self.cached_edge_overlay = build_atmosphere_overlay(PW, PH, bg_dim_pct=0, **edges) if has_look else None
                    if has_look:
                        edges = dict(enable_vignette=False, enable_scrim=False)
                    self.cached_atmo_overlay = build_atmosphere_overlay(PW, PH, bg_dim_pct=dim_val, **edges)
                    self.cached_atmo_key = atmo_key

                img = self._render_preview_background(
                    is_short_prev, t, PW, PH, r_scale, blur_val, bass_energy, c_primary,
                    beat_pulse=beat_pulse, is_chorus=is_chorus,
                )
                if p_key != "none":
                    draw_beat_particles_on_overlay(
                        overlay=overlay, W=PW, H=PH, t=t, particle_style=p_key,
                        accent_rgb=c_primary, glow_rgb=c_glow, beat_pulse=beat_pulse, is_chorus=is_chorus,
                    )
                self._draw_preview_overlays(
                    overlay=overlay,
                    W=W,
                    H=H,
                    PW=PW,
                    PH=PH,
                    r_scale=r_scale,
                    t=t,
                    is_short_prev=is_short_prev,
                    color_key=color_key,
                    c_primary=c_primary,
                    c_glow=c_glow,
                    current_heights=current_heights,
                    current_peaks=current_peaks,
                    offsets=(off_cd_x, off_cd_y, off_pb_x, off_pb_y, off_sub_x, off_sub_y, off_wave_y),
                    flags=(use_cd, use_wave, use_pb),
                    is_chorus=is_chorus,
                    beat_pulse=beat_pulse,
                )
                if has_look:
                    graded_rgb = apply_cpu_color_grade(np.asarray(img.convert("RGB"), dtype=np.uint8), grade_txt)
                    img = apply_background_treatment(
                        Image.fromarray(graded_rgb), atmosphere_overlay=self.cached_edge_overlay)
                base_rgba = img if img.mode == "RGBA" else img.convert("RGBA")
                if base_rgba.size != overlay.size:
                    base_rgba = base_rgba.resize(overlay.size, Image.Resampling.BILINEAR)
                composed = Image.alpha_composite(base_rgba, overlay).convert("RGB")
            # 若時間遊標進入最後 0.45s / 0.60s，即時預覽真實 CRT 電視關機／中心漩渦坍縮動畫！
            if hasattr(self, "cb_ending_effect"):
                end_fx_key = normalize_ending_effect_key(self.cb_ending_effect.currentText())
                end_fx_dur = get_ending_effect_duration(end_fx_key)
                if end_fx_dur > 0.0:
                    if is_short_prev:
                        _rng_fn = getattr(self, "_get_active_short_time_range", self._get_short_time_range)
                        _, clip_end = _rng_fn(self.audio_duration)
                    else:
                        clip_end = float(self.audio_duration)
                    if clip_end > end_fx_dur and t >= (clip_end - end_fx_dur):
                        fx_arr = apply_ending_effect_to_frame(
                            np.array(composed), t=t, effect_start=(clip_end - end_fx_dur), ending_effect=end_fx_key
                        )
                        composed = Image.fromarray(fx_arr)
            self._show_preview(composed, fade, (W, H), is_short_prev)
            self._last_preview_error_sig = None
        except Exception as exc:
            # 同一種錯誤在 25fps 預覽下只記錄一次完整 traceback，防止洗爆 dreamer.log
            sig = f"{type(exc).__name__}:{exc}"
            if self._last_preview_error_sig != sig:
                self._last_preview_error_sig = sig
                logger.exception("即時預覽畫面渲染失敗（相同錯誤僅記錄一次）")

