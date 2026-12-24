# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 輸出前自動健檢與渲染時間／檔案大小預估引擎（純後端，無 Qt 依賴）。
在按下輸出前即時掃描常見失誤：
  1. 紅字未匹配歌詞
  2. 歌詞時間超時（大於音訊總長）或相鄰兩句互相重疊
  3. 遺失素材檔案（音訊、背景、CD 封面、自訂字體、片尾音效、分鏡素材、直版背景）
  4. 字幕區域背景過亮、白字對比度不足
  5. 9:16 Shorts 模式下，字幕或黑膠 CD 落入 YouTube Shorts / Reels 介面遮擋區（底部說明、右側按鈕、頂部導覽）
  6. 預估渲染耗時與輸出檔案大小
"""

import multiprocessing
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from PIL import Image

from core.config import (
    is_high_quality_mode,
    normalize_aspect_key,
    normalize_ending_effect_key,
    normalize_sub_backdrop_key,
)
from mv_renderer import get_canvas_size, get_default_layout_positions


@dataclass
class PreflightIssue:
    severity: str       # "error" | "warning" | "info"
    code: str
    title: str
    detail: str
    jump_label: str = ""
    jump_action: str = ""
    jump_payload: object = None


@dataclass
class PreflightReport:
    issues: List[PreflightIssue] = field(default_factory=list)
    est_time_low_sec: float = 0.0
    est_time_high_sec: float = 0.0
    est_size_low_mb: float = 0.0
    est_size_high_mb: float = 0.0
    job_summaries: List[str] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return any(it.severity == "error" for it in self.issues)

    @property
    def warning_count(self) -> int:
        return sum(1 for it in self.issues if it.severity == "warning")

    @property
    def error_count(self) -> int:
        return sum(1 for it in self.issues if it.severity == "error")


def format_duration_zh(sec: float) -> str:
    sec = max(1, int(round(sec)))
    if sec < 60:
        return f"{sec} 秒"
    m, s = divmod(sec, 60)
    if s == 0:
        return f"{m} 分鐘"
    return f"{m} 分 {s:02d} 秒"


def estimate_render_time_and_size(
    jobs_meta: Sequence[Dict],
    use_gpu: bool = False,
    fast_burn: bool = False,
) -> Tuple[float, float, float, float]:
    """
    依各輸出任務的總秒數、解析度、FPS、畫質與硬體條件，回傳：
    (est_time_low_sec, est_time_high_sec, est_size_low_mb, est_size_high_mb)。
    """
    cpu_cores = max(2, multiprocessing.cpu_count() or 4)
    total_t_low = 0.0
    total_t_high = 0.0
    total_mb_low = 0.0
    total_mb_high = 0.0

    for jm in jobs_meta:
        dur = max(1.0, float(jm.get("duration", 30.0)))
        fps = max(12, int(jm.get("fps", 30)))
        W, H = get_canvas_size(normalize_aspect_key(jm.get("aspect_ratio", "16:9")))
        is_hq = is_high_quality_mode(jm.get("quality_mode", "hq"))
        px_ratio = (W * H) / float(1920 * 1080)

        # 1. 檔案大小估計（H.264 視訊位元率 + 192kbps AAC 音訊）
        base_mbps = 3.2 if is_hq else 1.9
        fps_factor = (fps / 30.0) ** 0.72
        mbps_mid = base_mbps * (px_ratio ** 0.85) * fps_factor + 0.192
        mb_mid = (mbps_mid * dur) / 8.0
        total_mb_low += max(0.5, mb_mid * 0.72)
        total_mb_high += max(1.0, mb_mid * 1.38)

        # 2. 渲染耗時估計
        if fast_burn:
            # FFmpeg 純字幕直壓極快（約即時速度的 4~10 倍）
            t_mid = max(4.0, dur * 0.16 * px_ratio * (fps / 30.0) * (0.75 if use_gpu else 1.0))
            total_t_low += t_mid * 0.65
            total_t_high += t_mid * 1.45
        else:
            # PIL 逐幀繪圖 + 編碼（長片自動 2~4 核平行加速）
            eff_workers = min(4, max(2, cpu_cores // 3)) if dur >= 20.0 else 1
            # 單核 1080p 約 12~18 fps 繪製速率（視特效與片尾而定）
            sec_per_frame = 0.068 * (px_ratio ** 0.80) * (1.08 if is_hq else 0.85)
            if use_gpu:
                sec_per_frame *= 0.88
            raw_sec = (dur * fps * sec_per_frame) / max(1.0, eff_workers * 0.82)
            # 額外考量片尾漩渦與最後 FFmpeg 混音收尾時間
            fx_key = normalize_ending_effect_key(jm.get("ending_effect", "none"))
            overhead = 4.0 + (4.5 if fx_key == "vortex_collapse" else (1.5 if fx_key == "crt_off" else 0.0))
            t_mid = raw_sec + overhead
            total_t_low += max(3.0, t_mid * 0.72)
            total_t_high += max(5.0, t_mid * 1.35)

    return (
        round(total_t_low, 1),
        round(total_t_high, 1),
        round(total_mb_low, 1),
        round(total_mb_high, 1),
    )


def estimate_subtitle_region_brightness(
    bg_image: Optional[Image.Image],
    aspect_ratio: str,
    bg_dim_pct: int = 20,
    enable_scrim: bool = True,
    sub_offset_y: int = 0,
) -> Optional[float]:
    """
    計算字幕落點區域在套用背景壓暗與底部護眼暗幕後的「有效平均亮度 (0..255)」。
    若無背景圖回傳 None。
    """
    if bg_image is None:
        return None
    W, H = get_canvas_size(normalize_aspect_key(aspect_ratio))
    small_w, small_h = (160, 284) if H > W else ((180, 180) if H == W else (240, 135))
    # 與正式渲染 cover_resize 一致：等比縮放後中心裁切，避免 16:9 壓扁成 9:16 採樣到被裁掉的區域
    rgb = bg_image.convert("RGB")
    bw, bh = rgb.size
    if bw > 0 and bh > 0:
        scale_c = max(small_w / float(bw), small_h / float(bh))
        nw = max(small_w, int(round(bw * scale_c)))
        nh = max(small_h, int(round(bh * scale_c)))
        resized = rgb.resize((nw, nh), Image.Resampling.BILINEAR)
        x_c = (nw - small_w) // 2
        y_c = (nh - small_h) // 2
        cropped = resized.crop((x_c, y_c, x_c + small_w, y_c + small_h))
    else:
        cropped = rgb.resize((small_w, small_h), Image.Resampling.BILINEAR)
    arr = np.asarray(cropped, dtype=np.float32)

    # 估算字幕中心 Y 比例（與 mv_renderer.draw_subtitle_on_overlay 一致）
    base_y_ratio = 0.61 if H > W else (0.74 if H == W else 0.77)
    cy_ratio = max(0.12, min(0.92, base_y_ratio + (sub_offset_y / float(H))))
    y0 = max(0, int((cy_ratio - 0.09) * small_h))
    y1 = min(small_h, max(y0 + 4, int((cy_ratio + 0.09) * small_h)))
    x0 = int(small_w * 0.14)
    x1 = int(small_w * 0.86)

    patch = arr[y0:y1, x0:x1]
    if patch.size == 0:
        return None
    luma = 0.299 * patch[:, :, 0] + 0.587 * patch[:, :, 1] + 0.114 * patch[:, :, 2]

    # 套用全域壓暗
    dim_factor = max(0.15, 1.0 - max(0, min(85, int(bg_dim_pct))) / 100.0)
    eff = luma * dim_factor

    # 若開啟底部漸層暗幕且字幕位於畫面下半部，套用近似暗幕遮罩衰減
    if enable_scrim and cy_ratio >= 0.55:
        scrim_depth = min(1.0, (cy_ratio - 0.52) / 0.42)
        eff *= (1.0 - 0.52 * scrim_depth)

    return float(np.mean(eff))


def check_shorts_safe_zone(
    enable_cd: bool,
    cd_diameter: int,
    short_cd_off_x: int,
    short_cd_off_y: int,
    short_sub_off_x: int,
    short_sub_off_y: int,
    short_font_size: int = 56,
    enable_subtitles: bool = True,
) -> List[PreflightIssue]:
    """
    檢查 9:16 (1080×1920) Shorts 模式下，字幕或黑膠 CD 是否掉進 YouTube Shorts / Reels 介面遮擋區：
      - 底部說明欄／頻道名稱：y > 1498px (底部 22%)
      - 右側按讚／留言／分享鈕：x > 905px 且 y > 820px
      - 頂部導覽列：y < 145px
    """
    W, H = 1080, 1920
    issues: List[PreflightIssue] = []

    # 1. 字幕矩形推估（寬度採實際安全半寬 0.34*W，避免置中往右微移 1px 就誤報）
    sub_cx = W // 2 + int(short_sub_off_x)
    sub_cy = int(H * 0.61) + int(short_sub_off_y)
    sub_half_w = int(W * 0.34)
    sub_half_h = max(44, int(short_font_size * 1.45))
    sub_x1 = sub_cx - sub_half_w
    sub_x2 = sub_cx + sub_half_w
    sub_y1 = sub_cy - sub_half_h
    sub_y2 = sub_cy + sub_half_h

    sub_hits = []
    if sub_y2 > int(H * 0.78):
        sub_hits.append("底部說明欄區")
    if sub_x2 > int(W * 0.86) and sub_y2 > int(H * 0.43):
        sub_hits.append("右側按讚／分享按鈕區")
    if sub_x1 < 0:
        sub_hits.append("左側畫面外緣")
    if sub_y1 < int(H * 0.08):
        sub_hits.append("頂部狀態列區")

    if enable_subtitles and sub_hits:
        zones = "、".join(sub_hits)
        issues.append(PreflightIssue(
            severity="warning",
            code="shorts_sub_unsafe",
            title=f"9:16 短片字幕可能被 YouTube 介面遮住（{zones}）",
            detail="目前直式字幕座標偏移已進入 Shorts / Reels 常見 UI 遮擋區，建議切換到 9:16 預覽將字幕拉回畫面中央安全區。",
            jump_label="📱 切到 9:16 調整",
            jump_action="short_preview",
        ))

    # 2. 黑膠 CD 矩形推估
    if enable_cd:
        cd_x, cd_y, *_ = get_default_layout_positions(
            W, H, short_cd_off_x, short_cd_off_y, 0, 0, 0, cd_diameter=cd_diameter
        )
        cd_x2 = cd_x + cd_diameter
        cd_y2 = cd_y + cd_diameter
        cd_hits = []
        if cd_y2 > int(H * 0.78):
            cd_hits.append("底部說明欄區")
        if cd_x2 > int(W * 0.85) and cd_y2 > int(H * 0.43):
            cd_hits.append("右側按讚／分享按鈕區")
        if cd_y < int(H * 0.07):
            cd_hits.append("頂部狀態列區")

        if cd_hits:
            zones = "、".join(cd_hits)
            issues.append(PreflightIssue(
                severity="warning",
                code="shorts_cd_unsafe",
                title=f"9:16 短片黑膠 CD 可能被介面遮住（{zones}）",
                detail="黑膠唱片位置偏移已進入 Shorts 介面遮擋區，建議切回 9:16 預覽微調位置或按「重置直式座標」。",
                jump_label="📱 切到 9:16 調整",
                jump_action="short_preview",
            ))

    return issues


def run_export_preflight(
    *,
    audio_path: str,
    visual_path: str,
    audio_duration: float,
    subtitles_with_ln: Sequence[Tuple[float, float, str, int]],
    unmatched_lines: Set[int],
    style_cfg: Dict,
    cd_cover_path: str = "",
    short_visual_path: str = "",
    storyboard_items: Sequence[Dict] = (),
    overlay_items: Sequence[Dict] = (),
    sfx_items: Sequence[Dict] = (),
    include_main: bool = True,
    include_short: bool = False,
    main_range: Tuple[float, Optional[float]] = (0.0, None),
    short_range: Tuple[float, float] = (0.0, 30.0),
    short_cfg: Optional[Dict] = None,
    extra_short_clips: Sequence = (),
    bg_preview_image: Optional[Image.Image] = None,
    fast_burn: bool = False,
) -> PreflightReport:
    """
    執行完整輸出前健檢並計算預估輸出時間與檔案大小。
    """
    issues: List[PreflightIssue] = []
    short_only = bool(include_short and not include_main)
    sh_s, sh_e = float(short_range[0]), float(short_range[1])

    # 1. 素材檔案完整性檢查
    if not audio_path or not os.path.exists(audio_path):
        issues.append(PreflightIssue(
            severity="error",
            code="missing_audio",
            title="找不到音樂檔案",
            detail=f"指定音訊不存在或已被移動：{audio_path or '(未選擇)'}",
            jump_label="🎵 選擇音樂檔",
            jump_action="setting",
            jump_payload="ent_audio",
        ))
    if not visual_path or not os.path.exists(visual_path):
        issues.append(PreflightIssue(
            severity="error",
            code="missing_visual",
            title="找不到 9:16 背景素材檔案" if short_only else "找不到主背景素材檔案",
            detail=f"指定背景圖片或影片不存在或已被移動：{visual_path or '(未選擇)'}",
            jump_label="🎵 選擇背景",
            jump_action="setting",
            jump_payload="ent_short_visual" if short_only else "ent_visual",
        ))

    optional_files = [
        (cd_cover_path, "CD 自訂封面圖", "ent_cd_cover"),
        (str(style_cfg.get("custom_font") or "").strip(), "自訂字體檔", "ent_font"),
        (str(style_cfg.get("ending_sfx_path") or "").strip(), "自訂片尾音效檔", "ent_ending_sfx"),
    ]
    mix = style_cfg.get("audio_mix") or {}
    if mix.get("ambient_preset") == "custom":
        optional_files.append((str(mix.get("ambient_path") or "").strip(), "自訂環境音檔", "cb_ambient_preset"))
    if include_short and short_cfg:
        optional_files.append((str(short_cfg.get("brand_right_logo_path") or "").strip(), "9:16 頻道 Logo", "ent_short_brand_logo"))
    if include_short and short_visual_path:
        optional_files.append((short_visual_path, "9:16 專屬直版素材", "ent_short_visual"))
    if include_short and extra_short_clips:
        for idx_ex, ex_item in enumerate(extra_short_clips, start=2):
            ex_vp = str(ex_item.get("visual_path") or "").strip() if isinstance(ex_item, dict) else ""
            if ex_vp:
                optional_files.append((ex_vp, f"9:16 切片 S{idx_ex} 專屬背景素材", "btn_add_extra_short"))

    for fpath, flabel, ftab in optional_files:
        if fpath and not os.path.exists(fpath):
            issues.append(PreflightIssue(
                severity="warning",
                code="missing_optional_file",
                title=f"找不到{flabel}",
                detail=f"檔案可能被搬移或刪除：{os.path.basename(fpath)}（輸出時將自動改用預設替代方案）。",
                jump_label="📂 前往修正",
                jump_action="setting",
                jump_payload=ftab,
            ))

    for label, items in (("覆蓋", overlay_items), ("音效", sfx_items)):
        lost = sorted({os.path.basename(str(it.get("path"))) for it in items or () if not os.path.isfile(str(it.get("path")))})
        if lost:
            issues.append(PreflightIssue(
                severity="warning",
                code="missing_track_item",
                title=f"{label}軌有 {len(lost)} 個素材遺失",
                detail=f"找不到：{'、'.join(lost[:4])}（輸出時將略過）。",
            ))
    if fast_burn and overlay_items:
        issues.append(PreflightIssue(
            severity="warning",
            code="fast_burn_without_overlays",
            title="極速直壓不會放入覆蓋軌",
            detail="極速直壓只燒錄字幕，音效軌仍會混入。需要覆蓋軌請改用「高畫質合成」。",
        ))

    if include_main:
        missing_sb = [
            os.path.basename(str(it.get("path") or ""))
            for it in (storyboard_items or [])
            if isinstance(it, dict) and it.get("path") and not os.path.exists(str(it.get("path")))
        ]
        if missing_sb:
            issues.append(PreflightIssue(
                severity="warning",
                code="missing_storyboard",
                title=f"分鏡故事板有 {len(missing_sb)} 個素材遺失",
                detail=f"找不到：{'、'.join(missing_sb[:4])}（輸出時將略過遺失鏡位）。",
                jump_label="🎞️ 開分鏡編輯器",
                jump_action="storyboard_editor",
            ))

        lost_luts = {str(it["lut"]) for it in (storyboard_items or [])
                     if isinstance(it, dict) and it.get("lut") and not os.path.isfile(str(it["lut"]))}
        if lost_luts:
            issues.append(PreflightIssue(
                severity="warning",
                code="missing_lut",
                title=f"有 {len(lost_luts)} 個 LUT 檔案遺失",
                detail=f"找不到：{'、'.join(os.path.basename(p) for p in sorted(lost_luts)[:4])}（輸出時只套用調色滑桿）。",
            ))

    # 單獨輸出 9:16 短片時，僅檢查落於切片區間 [sh_s, sh_e] 內的歌詞與紅字，不拿整首歌其他段落誤報！
    all_subs = sorted(list(subtitles_with_ln or []), key=lambda x: (float(x[0]), int(x[3])))
    if short_only:
        scoped_subs = [it for it in all_subs if float(it[1]) > sh_s and float(it[0]) < sh_e]
        in_range_lns = {int(it[3]) for it in scoped_subs}
        scoped_unmatched = {int(n) for n in (unmatched_lines or set()) if int(n) in in_range_lns}
    else:
        scoped_subs = all_subs
        scoped_unmatched = {int(n) for n in (unmatched_lines or set())}

    # 2. 紅字未匹配歌詞
    if scoped_unmatched:
        sorted_u = sorted(scoped_unmatched)
        preview = "、".join(f"第 {n} 行" for n in sorted_u[:5])
        if len(sorted_u) > 5:
            preview += f" 等共 {len(sorted_u)} 句"
        scope_prefix = "短片區間內還有" if short_only else "還有"
        issues.append(PreflightIssue(
            severity="warning",
            code="unmatched_lyrics",
            title=f"{scope_prefix} {len(sorted_u)} 句歌詞是紅字（疑似未對上）",
            detail=f"{preview} 尚未確認對軸，建議先聽音微調或刪除多餘行，避免字幕跑偏。",
            jump_label=f"🔴 跳到第 {sorted_u[0]} 行",
            jump_action="lyric_line",
            jump_payload=sorted_u[0],
        ))

    # 3. 歌詞時間超時或重疊
    over_lines: List[Tuple[int, float]] = []
    overlap_lines: List[Tuple[int, float, float]] = []
    for idx, (s_t, e_t, _, ln_no) in enumerate(scoped_subs):
        if audio_duration > 0.5 and (s_t >= audio_duration - 0.05 or e_t > audio_duration + 0.8):
            over_lines.append((int(ln_no), float(s_t)))
        if idx > 0:
            prev_s, prev_e, _, prev_ln = scoped_subs[idx - 1]
            if s_t < prev_e - 0.05:
                overlap_lines.append((int(ln_no), float(prev_e), float(s_t)))

    if over_lines:
        ln0, t0 = over_lines[0]
        issues.append(PreflightIssue(
            severity="warning",
            code="lyrics_over_duration",
            title=f"有 {len(over_lines)} 句歌詞時間超過音樂長度",
            detail=f"例如第 {ln0} 行（{t0:.1f}s）超出總長度 {audio_duration:.1f}s，該段歌詞將不會出現或被截斷。",
            jump_label=f"⏱️ 跳到第 {ln0} 行",
            jump_action="lyric_line",
            jump_payload=ln0,
        ))

    if overlap_lines:
        ln0, pe, ns = overlap_lines[0]
        issues.append(PreflightIssue(
            severity="warning",
            code="lyrics_overlap",
            title=f"有 {len(overlap_lines)} 處歌詞時間互相重疊",
            detail=f"例如第 {ln0} 行（{ns:.2f}s 開始）早於上一句結束時間（{pe:.2f}s），可能導致上一句提早被搶掉。",
            jump_label=f"⏱️ 跳到第 {ln0} 行",
            jump_action="lyric_line",
            jump_payload=ln0,
        ))

    # 4. 字幕區域背景過亮檢查（單獨短片時嚴格以 9:16 比例、直式底框與直式偏移計算，不套用原本 16:9 設定！）
    if not fast_burn and bg_preview_image is not None:
        bright_cfg = (short_cfg or style_cfg) if short_only else style_cfg
        bd_key = normalize_sub_backdrop_key(bright_cfg.get("sub_backdrop", "none"))
        if bd_key == "none" and (short_only or bool(bright_cfg.get("enable_subtitles", True))):
            luma = estimate_subtitle_region_brightness(
                bg_preview_image,
                aspect_ratio="9:16" if short_only else str(bright_cfg.get("aspect_ratio", "16:9")),
                bg_dim_pct=int(bright_cfg.get("bg_dim", 20)),
                enable_scrim=bool(bright_cfg.get("enable_scrim", True)),
                sub_offset_y=int(bright_cfg.get("sub_offset_y", 0)),
            )
            if luma is not None and luma > 158.0:
                issues.append(PreflightIssue(
                    severity="warning",
                    code="bright_subtitle_bg",
                    title=f"字幕區背景偏亮（亮度 {luma:.0f}/255），白字可能看不清楚",
                    detail="目前設定為「無底框」，建議調高背景壓暗、開啟底部護眼暗幕，或改用「微霧膠囊底框」。",
                    jump_label="📱 前往加直式底框" if short_only else "🎨 前往調暗／加底框",
                    jump_action="setting",
                    jump_payload="cb_short_backdrop" if short_only else "sl_dim",
                ))

    # 5. 9:16 Shorts 介面安全區檢查
    if include_short and not fast_burn:
        sc = short_cfg or style_cfg
        issues.extend(check_shorts_safe_zone(
            enable_cd=bool(sc.get("enable_cd", True)),
            cd_diameter=int(sc.get("cd_diameter", 200)),
            short_cd_off_x=int(sc.get("cd_offset_x", 0)),
            short_cd_off_y=int(sc.get("cd_offset_y", 0)),
            short_sub_off_x=int(sc.get("sub_offset_x", 0)),
            short_sub_off_y=int(sc.get("sub_offset_y", 0)),
            short_font_size=int(sc.get("font_size", 56)),
            enable_subtitles=bool(sc.get("enable_subtitles", True)),
        ))

    # 5.5 渲染效能建議：未開啟 GPU 加速時提示使用者
    if not fast_burn and not bool(style_cfg.get("enable_gpu", True)):
        issues.append(PreflightIssue(
            severity="info",
            code="gpu_disabled_hint",
            title="目前未開啟 GPU 加速（建議開啟以縮短渲染時間）",
            detail="目前將使用純 CPU 渲染，一首 3.5 分鐘 1080p 歌曲約需 6~10 分鐘；若電腦配備獨立顯卡，建議在設定中開啟 GPU 加速以大幅提速。",
            jump_label="⚡ 前往開啟 GPU",
            jump_action="tab",
            jump_payload="render",
        ))

    # 6. 預估渲染時間與檔案大小
    jobs_meta: List[Dict] = []
    summaries: List[str] = []
    if include_main:
        main_dur = max(1.0, float(main_range[1] or audio_duration or 180.0) - float(main_range[0]))
        if normalize_ending_effect_key(style_cfg.get("ending_effect", "none")) != "none":
            W_m, H_m = get_canvas_size(normalize_aspect_key(style_cfg.get("aspect_ratio", "16:9")))
            if W_m >= H_m and bool(style_cfg.get("enable_end_black_tail", False)):
                main_dur += 2.5
        jobs_meta.append({
            "duration": main_dur,
            "fps": int(style_cfg.get("fps", 30)),
            "aspect_ratio": style_cfg.get("aspect_ratio", "16:9"),
            "quality_mode": style_cfg.get("quality_mode", "hq"),
            "ending_effect": style_cfg.get("ending_effect", "none"),
        })
        summaries.append(f"主片 {normalize_aspect_key(style_cfg.get('aspect_ratio', '16:9'))} ({format_duration_zh(main_dur)})")

    if include_short:
        s_t, e_t = short_range
        s_dur = max(1.0, float(e_t) - float(s_t))
        sc = short_cfg or style_cfg
        jobs_meta.append({
            "duration": s_dur,
            "fps": int(sc.get("fps", style_cfg.get("fps", 30))),
            "aspect_ratio": "9:16",
            "quality_mode": sc.get("quality_mode", style_cfg.get("quality_mode", "hq")),
            "ending_effect": sc.get("ending_effect", style_cfg.get("ending_effect", "none")),
        })
        if extra_short_clips:
            summaries.append(f"9:16 短片 S1 ({format_duration_zh(s_dur)})")
            for idx_ex, ex_item in enumerate(extra_short_clips, start=2):
                if isinstance(ex_item, dict):
                    es = float(ex_item.get("start", 0.0))
                    ee = float(ex_item.get("end", es + 30.0))
                else:
                    es, ee = float(ex_item[0]), float(ex_item[1])
                ex_dur = max(1.0, ee - es)
                jobs_meta.append({
                    "duration": ex_dur,
                    "fps": int(sc.get("fps", style_cfg.get("fps", 30))),
                    "aspect_ratio": "9:16",
                    "quality_mode": sc.get("quality_mode", style_cfg.get("quality_mode", "hq")),
                    "ending_effect": sc.get("ending_effect", style_cfg.get("ending_effect", "none")),
                })
                summaries.append(f"9:16 短片 S{idx_ex} ({format_duration_zh(ex_dur)})")
        else:
            summaries.append(f"9:16 短片 ({format_duration_zh(s_dur)})")

    t_lo, t_hi, mb_lo, mb_hi = estimate_render_time_and_size(
        jobs_meta,
        use_gpu=bool(style_cfg.get("enable_gpu", True)),
        fast_burn=fast_burn,
    )

    return PreflightReport(
        issues=issues,
        est_time_low_sec=t_lo,
        est_time_high_sec=t_hi,
        est_size_low_mb=mb_lo,
        est_size_high_mb=mb_hi,
        job_summaries=summaries,
    )
