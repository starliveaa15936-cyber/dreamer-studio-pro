# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 與介面無關的純歌詞／時間軸操作函式。
便於單元測試與跨模組重用。
"""

import re
from typing import Dict, List, Optional, Set, Tuple


_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def clean_filename(name: str, fallback: str = "MV_Rendered") -> str:
    """移除 Windows 檔名非法字元、尾端點號與保留裝置名稱，回傳乾淨檔名。"""
    s = re.sub(r"[\x00-\x1f]", "", str(name or ""))
    for ch in ("\\", "/", ":", "*", "?", '"', "<", ">", "|"):
        s = s.replace(ch, "")
    s = s.strip(" .")
    if not s or s.upper() in _WIN_RESERVED_NAMES:
        return fallback
    return s


def parse_time_str(val_str: str) -> float:
    """解析 'MM:SS.xx' 或純秒數字串為浮點秒數。"""
    s = str(val_str or "").strip()
    if not s:
        return 0.0
    try:
        if ":" in s:
            parts = s.split(":")
            if len(parts) == 2:
                return max(0.0, int(parts[0]) * 60.0 + float(parts[1]))
            if len(parts) == 3:
                return max(0.0, int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2]))
        return max(0.0, float(s))
    except Exception:
        return 0.0


def format_mmss_short(sec: float) -> str:
    sec = max(0.0, float(sec))
    total_ds = int(round(sec * 10.0))
    m, rem_ds = divmod(total_ds, 600)
    s, ds = divmod(rem_ds, 10)
    return f"{m:02d}:{s:02d}.{ds}"


def strip_line_timestamp(line: str) -> str:
    """移除歌詞行首的時間戳（單點、起迄區間或 LRC 標籤），保留純歌詞文字。"""
    s = str(line or "").strip()
    s = re.sub(
        r"^\s*(?:\[\d{1,2}:\d{2}(?:[.,]\d{1,3})?\]|\d{1,2}:\d{2}(?:[.,]\d{1,3})?(?:\s*[-~]\s*\d{1,2}:\d{2}(?:[.,]\d{1,3})?)?)\s*[,，\t]?\s*",
        "",
        s,
    )
    return s.strip()


def strip_climax_marker(text: str) -> Tuple[str, bool]:
    """
    解析並剝離高潮動態歌詞前綴標記（[!]、【!】、★、🔥）。
    統一供 AI 對齊、SRT/LRC/ASS 字幕匯出與畫面渲染共用，確保標記絕不外洩到對齊或匯出檔。
    """
    s = str(text or "")
    stripped = s.lstrip()
    for prefix in ("[!]", "【!】", "★", "🔥"):
        if stripped.startswith(prefix):
            return stripped[len(prefix):].lstrip(), True
    return s, False


def build_word_timing_map(cache_list: Optional[List[dict]]) -> Dict[Tuple[float, str], List[dict]]:
    """將 aligned_lines_cache 轉為 (round_start, stripped_text) -> words 查詢表。"""
    wmap: Dict[Tuple[float, str], List[dict]] = {}
    for item in cache_list or []:
        key = (round(float(item.get("start", 0.0)), 2), str(item.get("text", "")).strip())
        if item.get("words"):
            wmap[key] = item["words"]
    return wmap


def parse_lyrics_with_cache(
    text: str,
    aligned_lines_cache: Optional[List[dict]] = None,
) -> List[Tuple[float, float, str]]:
    """
    解析歌詞文字為 [(start, end, text), ...]。
    若有 AI 對齊快取且該行未手動指定起迄區間，優先套用 AI 精準結尾時間；
    即使使用者改字、加上雙語翻譯 `||` 或高潮標記 `[!]`，仍能依去標記／主歌詞／唯一時間點找回結尾時間，
    並保證相鄰字幕絕不重疊。
    """
    import lyrics_aligner

    parsed = lyrics_aligner.parse_any_subtitles(text)
    if parsed and aligned_lines_cache:
        explicit_starts = set()
        for ln in text.splitlines():
            s_r, e_r = lyrics_aligner.extract_line_range(ln)
            if s_r is not None and e_r is not None:
                explicit_starts.add(round(s_r, 2))

        end_map_exact: Dict[Tuple[float, str], float] = {}
        end_map_primary: Dict[Tuple[float, str], float] = {}
        start_buckets: Dict[float, List[float]] = {}
        for item in aligned_lines_cache:
            st_key = round(float(item["start"]), 2)
            en_val = float(item["end"])
            raw_t = str(item["text"]).strip()
            clean_t, _ = strip_climax_marker(raw_t)
            prim_t, _ = lyrics_aligner.split_bilingual(clean_t)
            end_map_exact[(st_key, raw_t)] = en_val
            if clean_t:
                end_map_exact.setdefault((st_key, clean_t), en_val)
            if prim_t:
                end_map_primary.setdefault((st_key, prim_t), en_val)
            start_buckets.setdefault(st_key, []).append(en_val)
        end_map_unique_start = {
            k: vals[0] for k, vals in start_buckets.items() if len(vals) == 1
        }

        refined: List[Tuple[float, float, str]] = []
        for idx, (s_sec, e_sec, ly_text) in enumerate(parsed):
            st_key = round(float(s_sec), 2)
            next_start = parsed[idx + 1][0] if idx + 1 < len(parsed) else None
            if st_key not in explicit_starts:
                raw_ly = ly_text.strip()
                clean_ly, _ = strip_climax_marker(raw_ly)
                prim_ly, _ = lyrics_aligner.split_bilingual(clean_ly)
                ai_end = (
                    end_map_exact.get((st_key, raw_ly))
                    or end_map_exact.get((st_key, clean_ly))
                    or end_map_primary.get((st_key, prim_ly))
                    or end_map_unique_start.get(st_key)
                )
                if ai_end is not None:
                    e_sec = max(s_sec + 0.15, ai_end)
            if next_start is not None and next_start > s_sec + 0.05:
                e_sec = min(e_sec, next_start)
            refined.append((s_sec, max(s_sec + 0.05, e_sec), ly_text))
        return refined
    return parsed


def slice_subtitles_and_words(
    subtitles: List[Tuple[float, float, str]],
    word_map: Dict[Tuple[float, str], List[dict]],
    start_t: float,
    end_t: float,
) -> Tuple[List[Tuple[float, float, str]], Dict[Tuple[float, str], List[dict]]]:
    """將整首歌字幕與逐字時間表裁切到 [start_t, end_t] 區間，並平移至 0 秒起算。"""
    clip_dur = max(0.5, float(end_t) - float(start_t))
    sliced_subs: List[Tuple[float, float, str]] = []
    sliced_wmap: Dict[Tuple[float, str], List[dict]] = {}
    for s_sec, e_sec, ly_text in subtitles:
        if e_sec <= start_t or s_sec >= end_t:
            continue
        ns = round(max(0.0, s_sec - start_t), 2)
        ne = round(min(clip_dur, e_sec - start_t), 2)
        if ne <= ns + 0.08:
            continue
        sliced_subs.append((ns, ne, ly_text))
        orig_words = word_map.get((round(float(s_sec), 2), ly_text.strip()))
        if orig_words:
            nw = []
            for w in orig_words:
                ws = max(0.0, float(w["start"]) - start_t)
                we = min(clip_dur, float(w["end"]) - start_t)
                if we > ws + 0.01:
                    nw.append({"word": w["word"], "start": round(ws, 3), "end": round(we, 3)})
            if nw:
                sliced_wmap[(round(ns, 2), ly_text.strip())] = nw
    return sliced_subs, sliced_wmap


def slice_export_lines_for_range(
    export_lines: List[dict],
    start_t: float,
    end_t: float,
) -> List[dict]:
    """將 SRT/LRC/ASS 匯出用行資料裁切並平移到 [0, end_t - start_t]，保證不超出片長。"""
    clip_dur = max(0.5, float(end_t) - float(start_t))
    out: List[dict] = []
    for item in export_lines:
        s_t = float(item["start"])
        e_t = float(item["end"])
        if e_t <= start_t or s_t >= end_t:
            continue
        ns = max(0.0, s_t - start_t)
        ne = min(clip_dur, e_t - start_t)
        if ne <= ns + 0.08:
            continue
        nw = []
        for w in item.get("words") or []:
            ws = max(0.0, float(w["start"]) - start_t)
            we = min(clip_dur, float(w["end"]) - start_t)
            if we > ws + 0.01:
                nw.append({"word": w["word"], "start": ws, "end": we})
        clamped_end = min(clip_dur, max(ns + 0.15, ne))
        if clamped_end <= ns + 0.05:
            continue
        out.append({"start": ns, "end": clamped_end, "text": item["text"], "words": nw})
    return out


def offset_export_lines(export_lines: List[dict], delta_sec: float) -> List[dict]:
    """將匯出用行資料整體平移 delta_sec 秒（例如拼接固定片頭影片時往後平移片頭長度）。"""
    delta = float(delta_sec or 0.0)
    if abs(delta) < 1e-6:
        return list(export_lines or [])
    out: List[dict] = []
    for item in export_lines or []:
        ns = max(0.0, float(item["start"]) + delta)
        ne = max(ns + 0.05, float(item["end"]) + delta)
        nw = []
        for w in item.get("words") or []:
            ws = max(0.0, float(w["start"]) + delta)
            we = max(ws + 0.02, float(w["end"]) + delta)
            nw.append({"word": w["word"], "start": ws, "end": we})
        out.append({"start": ns, "end": ne, "text": item["text"], "words": nw})
    return out


def sort_lyrics_chronologically(
    lines: List[str],
    unmatched_set: Optional[Set[int]] = None,
) -> Tuple[List[str], Set[int]]:
    """依時間戳由小到大穩定排序歌詞行，並同步更新 1-based 未匹配紅字行號集合。"""
    import lyrics_aligner

    unmatched_in = set(unmatched_set or ())
    tagged = []
    for idx0, ln in enumerate(lines):
        ts = lyrics_aligner.extract_line_timestamp(ln)
        key = (0, ts, idx0) if ts is not None else (1, 0.0, idx0)
        tagged.append((key, ln, (idx0 + 1) in unmatched_in))
    tagged.sort(key=lambda x: x[0])
    new_lines = [t[1] for t in tagged]
    new_unmatched = {i + 1 for i, t in enumerate(tagged) if t[2]}
    return new_lines, new_unmatched
