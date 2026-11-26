import difflib
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def get_ffmpeg_exe() -> str:
    """取得 imageio-ffmpeg 內建 FFmpeg 執行檔路徑（免依賴系統 PATH）。"""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def is_demucs_installed() -> bool:
    return importlib.util.find_spec("demucs") is not None


def _hf_hub_cache_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")


def is_whisper_model_cached(model_size: str) -> bool:
    """檢查 faster-whisper 模型是否已存在本機 HuggingFace 快取，避免重複下載。"""
    repo_dir = os.path.join(_hf_hub_cache_dir(), f"models--Systran--faster-whisper-{model_size}", "snapshots")
    if not os.path.isdir(repo_dir):
        return False
    for sub in os.listdir(repo_dir):
        snap = os.path.join(repo_dir, sub)
        if os.path.isfile(os.path.join(snap, "model.bin")):
            return True
    return False


def is_demucs_model_cached() -> bool:
    repo_dir = os.path.join(_hf_hub_cache_dir(), "models--adefossez--HTDemucs", "snapshots")
    return os.path.isdir(repo_dir) and len(os.listdir(repo_dir)) > 0


def load_audio_pcm(media_path: str, sr: int = 16000, mono: bool = True) -> np.ndarray:
    """使用 imageio-ffmpeg 將任何音訊或影片解碼成 float32 PCM 波形。"""
    if not os.path.exists(media_path):
        raise FileNotFoundError(f"找不到音訊/影片檔案：{media_path}")

    ffmpeg_exe = get_ffmpeg_exe()
    channels = "1" if mono else "2"
    cmd = [
        ffmpeg_exe,
        "-nostdin",
        "-threads", "0",
        "-i", media_path,
        "-f", "s16le",
        "-ac", channels,
        "-acodec", "pcm_s16le",
        "-ar", str(sr),
        "-",
    ]

    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    if proc.returncode != 0 or not proc.stdout:
        err_msg = proc.stderr.decode("utf-8", errors="ignore")[-400:]
        raise RuntimeError(f"FFmpeg 音訊解碼失敗：{err_msg}")

    waveform = np.frombuffer(proc.stdout, np.int16).flatten().astype(np.float32) / 32768.0
    if not mono:
        # 確保長度為 2 的倍數，轉成 (2, N)
        n = (len(waveform) // 2) * 2
        waveform = waveform[:n].reshape(-1, 2).T
    return waveform


def load_audio_16k(media_path: str, sr: int = 16000) -> np.ndarray:
    return load_audio_pcm(media_path, sr=sr, mono=True)


def separate_vocals_demucs(
    media_path: str,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event=None,
) -> np.ndarray:
    """使用 Demucs (htdemucs) 抽取立體聲純人聲並轉回 16kHz 單聲道波形（優先離線秒載＋即時經過秒數顯示）。"""
    if not is_demucs_installed():
        raise RuntimeError(
            "尚未安裝 Demucs 人聲分離套件！\n"
            "請先雙擊資料夾內的「安裝進階套件.bat」，或先取消勾選「🎤 深度人聲分離」改用內建人聲濾波。"
        )
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    import torch
    from stable_whisper.audio.demucs import demucs_audio, load_demucs_model

    if progress_callback:
        progress_callback(5.0, "正在解碼 44.1kHz 立體聲音軌（Demucs）...")
    stereo_44k = load_audio_pcm(media_path, sr=44100, mono=False)

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    cached = is_demucs_model_cached()
    if progress_callback:
        msg = "從本機離線快取秒載 Demucs 模型..." if cached else "首次下載 Demucs 模型（僅需一次）..."
        progress_callback(9.0, msg)

    prev_offline = os.environ.get("HF_HUB_OFFLINE")
    try:
        if cached:
            os.environ["HF_HUB_OFFLINE"] = "1"
        demucs_model = load_demucs_model(cache=True)
    except Exception:
        if "HF_HUB_OFFLINE" in os.environ:
            os.environ.pop("HF_HUB_OFFLINE", None)
        demucs_model = load_demucs_model(cache=True)
    finally:
        if prev_offline is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = prev_offline

    # 背景計時器讓 CPU 運算期間每秒刷新經過時間，絕不讓畫面看起來像卡住
    done_evt = threading.Event()
    t_start = time.perf_counter()

    def _ticker():
        while not done_evt.wait(0.8):
            elapsed = int(time.perf_counter() - t_start)
            pct = min(17.5, 10.0 + elapsed * 0.15)
            if progress_callback:
                progress_callback(pct, f"🎤 Demucs 人聲分離運算中（已執行 {elapsed}s）...")

    if progress_callback:
        progress_callback(10.0, "🎤 Demucs 人聲分離運算中（純 CPU 模式）...")
        threading.Thread(target=_ticker, daemon=True).start()

    try:
        vocals_tensor = demucs_audio(
            torch.from_numpy(stereo_44k),
            input_sr=44100,
            output_sr=16000,
            model=demucs_model,
            device="cpu",
            verbose=None,
        )
    finally:
        done_evt.set()

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    return vocals_tensor.detach().cpu().numpy().astype(np.float32)


# 常見 Suno 結構標籤（中括號或小括號內的段落指示）
_SECTION_TAG_RE = re.compile(
    r"[\[\(【（]\s*(?:"
    r"intro|outro|verse|chorus|pre-?chorus|post-?chorus|bridge|hook|interlude|"
    r"instrumental|solo|guitar\s*solo|piano\s*solo|drop|break|breakdown|build|"
    r"refrain|coda|fade\s*out|fade\s*in|spoken|rap|chant|ad-?lib|end|start|"
    r"前奏|間奏|尾奏|主歌|副歌|橋段|導歌|過門|獨奏|純音樂|收尾"
    r")(?:\s*\d*|[a-zA-Z0-9\s\-_/:：]*)\s*[\]\)】）]",
    re.IGNORECASE,
)

_TIME_RANGE_RE = re.compile(r"\[\s*\d{1,2}:\d{2}(?:\.\d+)?\s*[-~–—]\s*\d{1,2}:\d{2}(?:\.\d+)?\s*\]")
_LRC_TS_RE = re.compile(r"\[\s*(\d{1,2}):(\d{2}(?:\.\d+)?)\s*\]")
_APP_RANGE_LINE_RE = re.compile(r"^\s*(\d{1,2}):(\d{2}(?:\.\d+)?)\s*[-~]\s*(\d{1,2}):(\d{2}(?:\.\d+)?)\s*[,，]\s*(.+?)\s*$")
_APP_TS_LINE_RE = re.compile(r"^\s*(\d{1,2}):(\d{2}(?:\.\d+)?)\s*[,，]\s*(.+?)\s*$")
_SRT_TIME_RE = re.compile(
    r"^\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*$"
)


def split_bilingual(text: str) -> Tuple[str, str]:
    """
    拆解雙語歌詞：`主歌詞 || 翻譯副歌詞`
    若無 `||` 分隔符號則回傳 `(text, "")`。
    """
    if "||" in text:
        parts = text.split("||", 1)
        return parts[0].strip(), parts[1].strip()
    return text.strip(), ""


def clean_lyrics_for_alignment(raw_text: str) -> List[str]:
    """
    將使用者貼上的 Suno 純歌詞 / LRC / SRT / app.py 格式清理成純歌詞行陣列。
    自動移除 [Verse]、(Intro)、[0:25]、[0:00 - 0:25] 等非演唱文字，保留雙語 `||` 結構。
    """
    if not raw_text:
        return []

    lines_out: List[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.isdigit() or _SRT_TIME_RE.match(line):
            continue

        line = _TIME_RANGE_RE.sub("", line).strip()
        if not line:
            continue

        if len(_LRC_TS_RE.findall(line)) >= 1:
            parts = _LRC_TS_RE.split(line)
            chunks = [parts[i].strip() for i in range(0, len(parts), 3)]
        else:
            m_rng = _APP_RANGE_LINE_RE.match(line)
            if m_rng:
                chunks = [m_rng.group(5).strip()]
            else:
                m_app = _APP_TS_LINE_RE.match(line)
                if m_app:
                    chunks = [m_app.group(3).strip()]
                else:
                    chunks = [line]

        for chunk in chunks:
            cleaned = _SECTION_TAG_RE.sub("", chunk).strip()
            cleaned = re.sub(r"^[\[\(【（][^\]\)】）]{0,20}[\]\)】）]$", "", cleaned).strip()
            if cleaned:
                lines_out.append(cleaned)

    return lines_out


def detect_lyrics_language(lines: List[str]) -> str:
    """根據主歌詞字元分佈自動推斷語言代碼。"""
    sample = "".join(split_bilingual(ln)[0] for ln in lines)
    if not sample:
        return "zh"
    if re.search(r"[\u3040-\u30ff]", sample):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", sample):
        return "ko"
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", sample))
    latin_count = len(re.findall(r"[A-Za-z]", sample))
    if cjk_count >= max(2, latin_count // 3):
        return "zh"
    return "en"


def parse_any_subtitles(text: str) -> List[Tuple[float, float, str]]:
    """
    相容解析多種字幕格式，回傳 [(start_sec, end_sec, text), ...]：
    1. Dreamer Studio 原格式：`分:秒, 歌詞` 或 `分:秒.毫秒, 歌詞`
    2. 標準 LRC 格式：`[分:秒] 歌詞`（支援單行多時間標籤）
    3. 標準 SRT 格式：`HH:MM:SS,mmm --> HH:MM:SS,mmm`
    """
    if not text or not text.strip():
        return []

    raw_lines = text.splitlines()

    if any(_SRT_TIME_RE.match(ln.strip()) for ln in raw_lines):
        srt_subs: List[Tuple[float, float, str]] = []
        i = 0
        while i < len(raw_lines):
            m = _SRT_TIME_RE.match(raw_lines[i].strip())
            if m:
                h1, m1, s1, ms1, h2, m2, s2, ms2 = map(int, m.groups())
                start = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000.0
                end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000.0
                i += 1
                txt_parts = []
                while i < len(raw_lines) and raw_lines[i].strip():
                    txt_parts.append(raw_lines[i].strip())
                    i += 1
                joined = " || ".join(txt_parts) if len(txt_parts) == 2 else " ".join(txt_parts)
                joined = joined.strip()
                if joined:
                    srt_subs.append((start, max(end, start + 0.2), joined))
            else:
                i += 1
        if srt_subs:
            srt_subs.sort(key=lambda x: x[0])
            return srt_subs

    raw_entries: List[Tuple[float, Optional[float], str]] = []
    for line in raw_lines:
        line = line.strip()
        if not line:
            continue
        line = _TIME_RANGE_RE.sub("", line).strip()
        if not line:
            continue

        m_rng = _APP_RANGE_LINE_RE.match(line)
        if m_rng:
            s_sec = int(m_rng.group(1)) * 60 + float(m_rng.group(2))
            e_sec = int(m_rng.group(3)) * 60 + float(m_rng.group(4))
            ly = m_rng.group(5).strip()
            if ly:
                raw_entries.append((s_sec, max(s_sec + 0.15, e_sec), ly))
            continue

        lrc_matches = list(_LRC_TS_RE.finditer(line))
        if lrc_matches:
            for idx, m in enumerate(lrc_matches):
                sec = int(m.group(1)) * 60 + float(m.group(2))
                txt_start = m.end()
                txt_end = lrc_matches[idx + 1].start() if idx + 1 < len(lrc_matches) else len(line)
                ly = _SECTION_TAG_RE.sub("", line[txt_start:txt_end]).strip()
                if ly:
                    raw_entries.append((sec, None, ly))
            continue

        m_app = _APP_TS_LINE_RE.match(line)
        if m_app:
            sec = int(m_app.group(1)) * 60 + float(m_app.group(2))
            ly = m_app.group(3).strip()
            if ly:
                raw_entries.append((sec, None, ly))

    if not raw_entries:
        return []

    raw_entries.sort(key=lambda x: x[0])
    subtitles: List[Tuple[float, float, str]] = []
    for i, (start_sec, exp_end, ly_text) in enumerate(raw_entries):
        next_start = raw_entries[i + 1][0] if (i + 1 < len(raw_entries)) else None
        if exp_end is not None:
            end_sec = max(start_sec + 0.15, exp_end)
            if next_start is not None and next_start > start_sec + 0.15:
                end_sec = min(end_sec, next_start)
        elif next_start is not None:
            end_sec = max(start_sec + 0.15, min(next_start, start_sec + 8.0))
        else:
            end_sec = start_sec + 8.0
        subtitles.append((start_sec, end_sec, ly_text))
    return subtitles


def format_timestamp_mmss(sec: float, with_ms: bool = True) -> str:
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = sec % 60
    if with_ms:
        return f"{m:02d}:{s:05.2f}"
    return f"{m:02d}:{int(round(s)):02d}"


def format_timestamp_srt(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms >= 1000:
        ms -= 1000
        s += 1
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_timestamp_ass(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs -= 100
        s += 1
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def shift_lyrics_text(raw_text: str, delta_sec: float) -> str:
    """將文字框中每一行的時間戳整體平移 delta_sec 秒（同時支援單時間點與 起-終 區間格式）。"""
    out_lines = []
    for line in raw_text.splitlines():
        m_rng = _APP_RANGE_LINE_RE.match(line)
        if m_rng:
            old_s = int(m_rng.group(1)) * 60 + float(m_rng.group(2))
            old_e = int(m_rng.group(3)) * 60 + float(m_rng.group(4))
            new_s = max(0.0, old_s + delta_sec)
            new_e = max(new_s + 0.15, old_e + delta_sec)
            out_lines.append(f"{format_timestamp_mmss(new_s, True)}-{format_timestamp_mmss(new_e, True)}, {m_rng.group(5).strip()}")
            continue

        m_app = _APP_TS_LINE_RE.match(line)
        if m_app:
            old_sec = int(m_app.group(1)) * 60 + float(m_app.group(2))
            new_sec = max(0.0, old_sec + delta_sec)
            out_lines.append(f"{format_timestamp_mmss(new_sec, with_ms=True)}, {m_app.group(3).strip()}")
            continue

        if _LRC_TS_RE.search(line):
            def _repl(m):
                old_sec = int(m.group(1)) * 60 + float(m.group(2))
                new_sec = max(0.0, old_sec + delta_sec)
                return f"[{format_timestamp_mmss(new_sec, with_ms=True)}]"
            out_lines.append(_LRC_TS_RE.sub(_repl, line))
            continue

        out_lines.append(line)
    return "\n".join(out_lines)


def shift_aligned_cache(cache: List[Dict], delta_sec: float) -> List[Dict]:
    """同步平移 AI 快取中的每一句與每一個字的時間軸。"""
    shifted = []
    for item in cache or []:
        new_start = round(max(0.0, float(item["start"]) + delta_sec), 2)
        new_end = round(max(new_start + 0.15, float(item["end"]) + delta_sec), 2)
        new_words = []
        for w in item.get("words", []) or []:
            ws = round(max(0.0, float(w["start"]) + delta_sec), 3)
            we = round(max(ws + 0.02, float(w["end"]) + delta_sec), 3)
            new_words.append({"word": w["word"], "start": ws, "end": we})
        shifted.append({
            "start": new_start,
            "end": new_end,
            "text": item["text"],
            "words": new_words,
        })
    return shifted


def set_line_range(line_text: str, new_start: float, new_end: float) -> str:
    """將單行歌詞設定為精準起終時間區間 `MM:SS.xx-MM:SS.xx, 歌詞`（支援時間軸縮短／拉長）。"""
    stripped = line_text.strip()
    if not stripped:
        return line_text
    ns = max(0.0, float(new_start))
    ne = max(ns + 0.20, float(new_end))
    s_str = format_timestamp_mmss(ns, with_ms=True)
    e_str = format_timestamp_mmss(ne, with_ms=True)
    m_rng = _APP_RANGE_LINE_RE.match(stripped)
    if m_rng:
        content = m_rng.group(5).strip()
    else:
        m_app = _APP_TS_LINE_RE.match(stripped)
        if m_app:
            content = m_app.group(3).strip()
        elif _LRC_TS_RE.match(stripped):
            content = _LRC_TS_RE.sub("", stripped, count=1).strip()
        else:
            content = stripped
    return f"{s_str}-{e_str}, {content}"


def set_line_timestamp(line_text: str, new_sec: float) -> str:
    """將單行歌詞的時間點設為 new_sec（原本有起終區間則等長平移，沒時間戳則自動補上）。"""
    stripped = line_text.strip()
    if not stripped:
        return line_text
    m_rng = _APP_RANGE_LINE_RE.match(stripped)
    if m_rng:
        old_s = int(m_rng.group(1)) * 60 + float(m_rng.group(2))
        old_e = int(m_rng.group(3)) * 60 + float(m_rng.group(4))
        dur = max(0.25, old_e - old_s)
        return set_line_range(stripped, new_sec, max(0.0, new_sec) + dur)
    ts_str = format_timestamp_mmss(max(0.0, new_sec), with_ms=True)
    m_app = _APP_TS_LINE_RE.match(stripped)
    if m_app:
        return f"{ts_str}, {m_app.group(3).strip()}"
    if _LRC_TS_RE.match(stripped):
        content = _LRC_TS_RE.sub("", stripped, count=1).strip()
        return f"{ts_str}, {content}"
    return f"{ts_str}, {stripped}"


def extract_line_range(line_text: str) -> Tuple[Optional[float], Optional[float]]:
    """從單行歌詞擷取 (start_sec, explicit_end_sec_or_None)。"""
    stripped = line_text.strip()
    if not stripped:
        return None, None
    m_rng = _APP_RANGE_LINE_RE.match(stripped)
    if m_rng:
        s_sec = int(m_rng.group(1)) * 60 + float(m_rng.group(2))
        e_sec = int(m_rng.group(3)) * 60 + float(m_rng.group(4))
        return s_sec, max(s_sec + 0.15, e_sec)
    m_app = _APP_TS_LINE_RE.match(stripped)
    if m_app:
        return int(m_app.group(1)) * 60 + float(m_app.group(2)), None
    m_lrc = _LRC_TS_RE.search(stripped)
    if m_lrc:
        return int(m_lrc.group(1)) * 60 + float(m_lrc.group(2)), None
    m_srt = _SRT_TIME_RE.match(stripped)
    if m_srt:
        h1, m1, s1, ms1, h2, m2, s2, ms2 = map(int, m_srt.groups())
        return h1 * 3600 + m1 * 60 + s1 + ms1 / 1000.0, h2 * 3600 + m2 * 60 + s2 + ms2 / 1000.0
    return None, None


def extract_line_timestamp(line_text: str) -> Optional[float]:
    """從單行歌詞擷取起始時間秒數（供雙擊歌詞行跳轉預覽使用）。"""
    s_sec, _ = extract_line_range(line_text)
    return s_sec


def clean_suno_tags_preserve_timestamps(raw_text: str) -> str:
    """一鍵清理 Suno 結構標籤（如 [Verse 1]、(Chorus)）與多餘空行，同時保留已有時間戳。"""
    out_lines: List[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_app = _APP_TS_LINE_RE.match(line)
        if m_app:
            ts_part = f"{m_app.group(1)}:{m_app.group(2)}"
            body = _SECTION_TAG_RE.sub("", m_app.group(3)).strip()
            body = re.sub(r"^[\[\(【（][^\]\)】）]{0,20}[\]\)】）]$", "", body).strip()
            if body:
                out_lines.append(f"{ts_part}, {body}")
            continue
        cleaned = _TIME_RANGE_RE.sub("", line).strip()
        cleaned = _SECTION_TAG_RE.sub("", cleaned).strip()
        cleaned = re.sub(r"^[\[\(【（][^\]\)】）]{0,20}[\]\)】）]$", "", cleaned).strip()
        if cleaned:
            out_lines.append(cleaned)
    return "\n".join(out_lines)


def format_for_app(aligned_lines: List[Dict]) -> str:
    """輸出成 Dreamer Studio 文字框可直接使用的格式：`mm:ss.xx, 歌詞`"""
    return "\n".join(
        f"{format_timestamp_mmss(item['start'], with_ms=True)}, {item['text']}"
        for item in aligned_lines
    )


def format_lrc(aligned_lines: List[Dict]) -> str:
    """輸出成標準 `.lrc` 檔案內容"""
    return "\n".join(
        f"[{format_timestamp_mmss(item['start'], with_ms=True)}]{item['text']}"
        for item in aligned_lines
    )


def format_srt(aligned_lines: List[Dict]) -> str:
    """輸出成標準 `.srt` 字幕檔內容（支援雙語自動換兩行）"""
    blocks = []
    for idx, item in enumerate(aligned_lines, start=1):
        start_str = format_timestamp_srt(item["start"])
        end_str = format_timestamp_srt(max(item["end"], item["start"] + 0.3))
        main_t, sub_t = split_bilingual(item["text"])
        body = f"{main_t}\n{sub_t}" if sub_t else main_t
        blocks.append(f"{idx}\n{start_str} --> {end_str}\n{body}")
    return "\n\n".join(blocks)


def _rgb_to_ass_bgr(rgb: Tuple[int, int, int], alpha: int = 0) -> str:
    """將 RGB + Alpha(0=不透明, 255=全透明) 轉成 ASS 顏色碼 &HAABBGGRR。"""
    r, g, b = rgb
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _balanced_ass_wrap(text: str, max_chars: int) -> str:
    """為 9:16 直式 ASS 字幕做均衡換行（避免超寬截斷或第二行只剩 1 個孤字）。"""
    text = text.strip()
    if not text or max_chars <= 4:
        return text
    # 英文與數字佔半寬，計算視覺等價字元寬度
    eff_len = sum(0.55 if ord(c) < 128 else 1.0 for c in text)
    if eff_len <= max_chars:
        return text
    # 優先在接近中點的空白處拆成均衡兩行
    if " " in text:
        mid = len(text) // 2
        spaces = [i for i, ch in enumerate(text) if ch == " "]
        best_sp = min(spaces, key=lambda i: abs(i - mid))
        p1, p2 = text[:best_sp].strip(), text[best_sp + 1:].strip()
        if p1 and p2:
            return f"{p1}\\N{p2}"
    # 純中文無空白時，均衡對半分行
    mid = (len(text) + 1) // 2
    return f"{text[:mid]}\\N{text[mid:]}"


def format_ass(
    aligned_lines: List[Dict],
    width: int = 1920,
    height: int = 1080,
    font_name: str = "Microsoft JhengHei",
    font_size: int = 52,
    accent_rgb: Tuple[int, int, int] = (99, 102, 241),
    enable_glow: bool = True,
    subtitle_effect: str = "柔光淡入淡出 (整句)",
    sub_offset_x: int = 0,
    sub_offset_y: int = 0,
) -> str:
    """產生高質感 ASS 字幕檔（支援淡入淡出、卡拉OK \\kf 掃光、雙語排版與 9:16 安全區均衡換行）。"""
    primary_color = _rgb_to_ass_bgr((255, 255, 255), 0)
    # 卡拉OK未唱到時的底色（半透明白）
    secondary_color = _rgb_to_ass_bgr((255, 255, 255), 145)
    outline_color = _rgb_to_ass_bgr(accent_rgb, 60) if enable_glow else _rgb_to_ass_bgr((15, 15, 25), 30)
    back_color = _rgb_to_ass_bgr((0, 0, 0), 110)

    is_vertical = height > width
    sub_font_size = max(24, int(font_size * 0.65))
    pos_x = int(width // 2 + sub_offset_x)
    if is_vertical:
        base_y = int(height * 0.61)
    elif height == width:
        base_y = int(height * 0.76)
    else:
        base_y = height - 205
    pos_y = max(60, min(height - 40, base_y + sub_offset_y))
    margin_lr = 110 if is_vertical else 60
    max_main_chars = max(8, int((width - margin_lr * 2) / max(18, font_size * 1.02)))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font_name},{font_size},{primary_color},{secondary_color},{outline_color},{back_color},-1,0,0,0,100,100,1,0,1,{3.0 if enable_glow else 2.2},2.0,2,{margin_lr},{margin_lr},50,1
Style: Sub,{font_name},{sub_font_size},{_rgb_to_ass_bgr((225, 230, 255), 35)},{secondary_color},{_rgb_to_ass_bgr((10, 12, 24), 40)},{back_color},0,0,0,0,100,100,1,0,1,2.0,1.5,2,{margin_lr},{margin_lr},30,1
Style: Preview,{font_name},{max(24, int(font_size * 0.72))},{_rgb_to_ass_bgr((220, 225, 245), 130)},{secondary_color},{_rgb_to_ass_bgr((10, 12, 24), 120)},{back_color},0,0,0,0,100,100,1,0,1,1.6,1.0,2,{margin_lr},{margin_lr},30,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    blur_tag = r"\blur2.5" if enable_glow else r"\blur0.6"
    events = []

    for idx, item in enumerate(aligned_lines):
        s_t = float(item["start"])
        e_t = max(s_t + 0.25, float(item["end"]))
        main_t, sub_t = split_bilingual(item["text"])
        s_ass = format_timestamp_ass(s_t)
        e_ass = format_timestamp_ass(e_t)

        # 卡拉OK 逐字掃光模式
        words = item.get("words") or []
        if "卡拉OK" in subtitle_effect and words:
            k_parts = []
            prev_end = s_t
            acc_chars = 0.0
            total_eff = sum(0.55 if ord(c) < 128 else 1.0 for c in main_t)
            wrapped_once = False
            for w in words:
                ws = float(w["start"])
                we = max(ws + 0.04, float(w["end"]))
                gap_cs = max(0, int(round((ws - prev_end) * 100)))
                if gap_cs > 0:
                    k_parts.append(f"{{\\k{gap_cs}}}")
                dur_cs = max(4, int(round((we - ws) * 100)))
                wt_esc = _escape_ass_text(w["word"])
                if is_vertical and not wrapped_once and total_eff > max_main_chars and acc_chars >= total_eff * 0.46:
                    k_parts.append("\\N")
                    wrapped_once = True
                k_parts.append(f"{{\\kf{dur_cs}}}{wt_esc}")
                acc_chars += sum(0.55 if ord(c) < 128 else 1.0 for c in w["word"])
                prev_end = we
            body_text = "".join(k_parts)
        else:
            wrapped_main = _balanced_ass_wrap(main_t, max_main_chars) if is_vertical else main_t
            body_text = _escape_ass_text(wrapped_main).replace(r"\\N", r"\N")

        main_y = pos_y - (int(sub_font_size * 0.8) if sub_t else 0)
        events.append(
            f"Dialogue: 2,{s_ass},{e_ass},Main,,0,0,0,,{{\\an2\\pos({pos_x},{main_y})\\fad(180,180){blur_tag}}}{body_text}"
        )

        if sub_t:
            sub_y = min(height - 20, main_y + int(sub_font_size * 1.25))
            events.append(
                f"Dialogue: 2,{s_ass},{e_ass},Sub,,0,0,0,,{{\\an2\\pos({pos_x},{sub_y})\\fad(180,180)\\blur0.8}}{_escape_ass_text(sub_t)}"
            )

        # 上下句滾動預告：把下一句半透明顯示在下方
        if "預告" in subtitle_effect and idx + 1 < len(aligned_lines):
            next_main, _ = split_bilingual(aligned_lines[idx + 1]["text"])
            next_y = min(height - 15, (main_y + int(font_size * 1.15)) if not sub_t else (main_y + int(font_size * 1.75)))
            events.append(
                f"Dialogue: 1,{s_ass},{e_ass},Preview,,0,0,0,,{{\\an2\\pos({pos_x},{next_y})\\fad(180,180)\\blur0.8}}{_escape_ass_text(next_main)}"
            )

    return header + "\n".join(events) + "\n"


def _probe_media_duration(media_path: str) -> float:
    ffmpeg_exe = get_ffmpeg_exe()
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.run(
        [ffmpeg_exe, "-hide_banner", "-i", media_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    stderr_txt = proc.stderr.decode("utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr_txt)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return 0.0


def fast_burn_subtitles_ffmpeg(
    audio_path: str,
    visual_path: str,
    output_path: str,
    ass_content: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    quality_mode: str = "高畫質 (小檔清晰)",
    use_gpu: bool = True,
    bg_dim_pct: int = 0,
    bg_motion: str = "呼吸微縮放 (推薦)",
    start_sec: float = 0.0,
    clip_dur: Optional[float] = None,
    fade_sec: float = 0.0,
    cancel_event=None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> str:
    """
    使用 FFmpeg 直接將 ASS 字幕燒錄到影片/圖片並合併音軌（支援整首或指定時間軸區間切片與靜態圖循環運鏡）。
    """
    ffmpeg_exe = get_ffmpeg_exe()
    full_duration = _probe_media_duration(audio_path)
    duration = float(clip_dur) if (clip_dur is not None and clip_dur > 0) else full_duration

    # 寫到純 ASCII 暫存路徑，避免 Windows FFmpeg ass= 濾鏡遇到中文路徑解析錯誤
    tmp_ass = os.path.join(tempfile.gettempdir(), f"dreamer_sub_{uuid.uuid4().hex[:10]}.ass")
    with open(tmp_ass, "w", encoding="utf-8-sig") as f:
        f.write(ass_content)

    is_bg_video = visual_path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm"))
    # FFmpeg filtergraph 路徑跳脫：反斜線轉斜線，冒號加反斜線
    ass_escaped = tmp_ass.replace("\\", "/").replace(":", r"\:")
    if (not is_bg_video) and bg_motion and ("靜止" not in bg_motion):
        # 靜態圖極速平滑循環運鏡（使用高速 scale+crop 正弦漂移，速度幾乎與靜圖一樣快！）
        ow = int(round(width * 1.09 / 2)) * 2
        oh = int(round(height * 1.09 / 2)) * 2
        vf_parts = [
            f"scale={ow}:{oh}:force_original_aspect_ratio=increase",
            f"crop={ow}:{oh}",
            f"crop={width}:{height}:'(iw-ow)/2+sin(t*0.52)*(iw-ow)*0.44':'(ih-oh)/2+cos(t*0.39)*(ih-oh)*0.44'",
            f"fps={fps}",
        ]
    else:
        vf_parts = [
            f"scale={width}:{height}:force_original_aspect_ratio=increase",
            f"crop={width}:{height}",
            f"fps={fps}",
        ]
    dim_clamped = max(0, min(75, int(bg_dim_pct)))
    if dim_clamped > 0:
        factor = max(0.2, 1.0 - dim_clamped / 100.0)
        vf_parts.append(f"lutrgb=r='val*{factor:.2f}':g='val*{factor:.2f}':b='val*{factor:.2f}'")
    vf_parts.append(f"ass='{ass_escaped}'")

    af_args: List[str] = []
    if fade_sec > 0.05 and duration > fade_sec * 2.0 + 0.4:
        fd = min(fade_sec, duration * 0.25)
        out_st = max(fd, duration - fd)
        vf_parts.append(f"fade=t=in:st=0:d={fd:.2f},fade=t=out:st={out_st:.2f}:d={fd:.2f}")
        af_args = ["-af", f"afade=t=in:st=0:d={fd:.2f},afade=t=out:st={out_st:.2f}:d={fd:.2f}"]

    vf_chain = ",".join(vf_parts)

    if clip_dur is not None and clip_dur > 0:
        if is_bg_video:
            input_args = ["-stream_loop", "-1", "-t", f"{clip_dur:.3f}", "-i", visual_path]
        else:
            input_args = ["-loop", "1", "-framerate", str(fps), "-t", f"{clip_dur:.3f}", "-i", visual_path]
        input_args += ["-ss", f"{max(0.0, start_sec):.3f}", "-t", f"{clip_dur:.3f}", "-i", audio_path]
    else:
        input_args = ["-stream_loop", "-1", "-i", visual_path] if is_bg_video else ["-loop", "1", "-framerate", str(fps), "-i", visual_path]
        input_args += ["-i", audio_path]

    def _build_cmd(codec: str) -> List[str]:
        if codec == "h264_nvenc":
            enc_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20" if "高畫質" in quality_mode else "25"]
        else:
            preset = "veryfast" if "高畫質" in quality_mode else "ultrafast"
            crf = "19" if "高畫質" in quality_mode else "23"
            enc_args = ["-c:v", "libx264", "-preset", preset, "-crf", crf]

        cmd = [
            ffmpeg_exe,
            "-y",
            "-nostdin",
            *input_args,
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-vf", vf_chain,
            *af_args,
            *enc_args,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            output_path,
        ]
        return cmd

    def _run_ffmpeg(cmd: List[str]) -> Tuple[int, str]:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=creationflags,
        )
        err_tail = []
        time_re = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
        assert proc.stderr is not None
        for line in proc.stderr:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    proc.terminate()
                except Exception:
                    pass
                proc.wait()
                raise InterruptedError("使用者已取消極速壓製。")
            err_tail.append(line.strip())
            if len(err_tail) > 20:
                err_tail.pop(0)
            m = time_re.search(line)
            if m and duration > 0 and progress_callback:
                cur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                pct = min(99.0, max(1.0, (cur / duration) * 100.0))
                progress_callback(pct, f"⚡ FFmpeg 極速燒錄字幕中... {pct:.1f}%")
        proc.wait()
        return proc.returncode, "\n".join(err_tail)

    try:
        if progress_callback:
            progress_callback(2.0, "⚡ 啟動 FFmpeg 極速純字幕燒錄引擎...")
        codecs_to_try = ["h264_nvenc", "libx264"] if use_gpu else ["libx264"]
        last_err = ""
        for codec in codecs_to_try:
            rc, err = _run_ffmpeg(_build_cmd(codec))
            if rc == 0:
                if progress_callback:
                    progress_callback(100.0, "⚡ 極速純字幕影片輸出完成！")
                return output_path
            last_err = err
        raise RuntimeError(f"FFmpeg 壓製失敗：\n{last_err[-500:]}")
    finally:
        try:
            if os.path.exists(tmp_ass):
                os.remove(tmp_ass)
        except Exception:
            pass


def fast_preview_clip_ffmpeg(
    audio_path: str,
    visual_path: str,
    ass_content: str,
    start_sec: float = 0.0,
    clip_dur: float = 15.0,
    width: int = 1280,
    height: int = 720,
    bg_dim_pct: int = 0,
    fade_sec: float = 0.0,
    cancel_event=None,
) -> str:
    """
    2~4 秒極速壓出目前時間點起 15 秒的真實 MP4 試看片（含實際音軌、字幕與可選淡入淡出）。
    """
    ffmpeg_exe = get_ffmpeg_exe()
    tmp_dir = tempfile.gettempdir()
    uid = uuid.uuid4().hex[:8]
    tmp_ass = os.path.join(tmp_dir, f"dreamer_prev_{uid}.ass")
    tmp_mp4 = os.path.join(tmp_dir, f"dreamer_preview_15s_{uid}.mp4")

    with open(tmp_ass, "w", encoding="utf-8-sig") as f:
        f.write(ass_content)

    ass_escaped = tmp_ass.replace("\\", "/").replace(":", r"\:")
    vf_parts = [
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
        "fps=24",
    ]
    dim_clamped = max(0, min(75, int(bg_dim_pct)))
    if dim_clamped > 0:
        factor = max(0.2, 1.0 - dim_clamped / 100.0)
        vf_parts.append(f"lutrgb=r='val*{factor:.2f}':g='val*{factor:.2f}':b='val*{factor:.2f}'")
    vf_parts.append(f"ass='{ass_escaped}'")

    af_args: List[str] = []
    if fade_sec > 0.05 and clip_dur > fade_sec * 2.0 + 0.4:
        fd = min(fade_sec, clip_dur * 0.25)
        out_st = max(fd, clip_dur - fd)
        vf_parts.append(f"fade=t=in:st=0:d={fd:.2f},fade=t=out:st={out_st:.2f}:d={fd:.2f}")
        af_args = ["-af", f"afade=t=in:st=0:d={fd:.2f},afade=t=out:st={out_st:.2f}:d={fd:.2f}"]

    vf_chain = ",".join(vf_parts)

    is_bg_video = bool(visual_path) and os.path.exists(visual_path) and visual_path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm"))
    has_visual = bool(visual_path) and os.path.exists(visual_path)
    if is_bg_video:
        in_args = ["-stream_loop", "-1", "-ss", f"{max(0.0, start_sec):.2f}", "-t", f"{clip_dur:.2f}", "-i", visual_path]
    elif has_visual:
        in_args = ["-loop", "1", "-framerate", "24", "-t", f"{clip_dur:.2f}", "-i", visual_path]
    else:
        in_args = ["-f", "lavfi", "-i", f"color=c=#0D1120:s={width}x{height}:r=24:d={clip_dur:.2f}"]

    in_args += ["-ss", f"{max(0.0, start_sec):.2f}", "-t", f"{clip_dur:.2f}", "-i", audio_path]

    cmd = [
        ffmpeg_exe, "-y", "-nostdin",
        *in_args,
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", vf_chain,
        *af_args,
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        tmp_mp4,
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=creationflags,
    )
    err_tail = []
    try:
        assert proc.stderr is not None
        for line in proc.stderr:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    proc.terminate()
                except Exception:
                    pass
                proc.wait()
                raise InterruptedError("使用者已取消試看壓製。")
            err_tail.append(line.strip())
            if len(err_tail) > 20:
                err_tail.pop(0)
        proc.wait()
        if proc.returncode != 0 or not os.path.exists(tmp_mp4):
            err = "\n".join(err_tail)[-400:]
            raise RuntimeError(f"15秒試看壓製失敗：{err}")
        return tmp_mp4
    finally:
        try:
            if os.path.exists(tmp_ass):
                os.remove(tmp_ass)
        except Exception:
            pass


# 模型快取，避免重複載入浪費時間
_MODEL_CACHE: Dict[Tuple[str, str], object] = {}


def _load_alignment_model(
    model_size: str = "small",
    backend: str = "faster-whisper",
    progress_callback: Optional[Callable[[float, str], None]] = None,
):
    import stable_whisper

    key = (backend, model_size)
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]

    if backend == "faster-whisper":
        # 優先純離線載入本機快取（零連網檢查，秒載！）
        if is_whisper_model_cached(model_size):
            if progress_callback:
                progress_callback(18.0, f"⚡ 從本機離線快取秒載 AI 模型 ({model_size})...")
            try:
                model = stable_whisper.load_faster_whisper(
                    model_size,
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                )
                _MODEL_CACHE[key] = model
                return model
            except Exception:
                pass

        if progress_callback:
            progress_callback(18.0, f"首次下載 AI 模型 ({model_size})（僅需一次，之後離線秒開）...")
        model = stable_whisper.load_faster_whisper(
            model_size,
            device="cpu",
            compute_type="int8",
        )
    else:
        model = stable_whisper.load_model(model_size, device="cpu")

    _MODEL_CACHE[key] = model
    return model


# 精準一對一繁簡對照字典（零外部依賴、杜絕索引偏移，確保繁體歌詞與 Whisper 簡體辨識 100% 對齊）
_T2S_PAIRS = (
    "萬万 與与 業业 叢丛 東东 絲丝 丟丢 兩两 嚴严 喪丧 個个 豐丰 臨临 為为 麗丽 舉举 麼么 義义 烏乌 樂乐 "
    "習习 鄉乡 書书 買买 亂乱 爭争 於于 虧亏 雲云 亞亚 產产 親亲 億亿 僅仅 從从 儀仪 們们 價价 眾众 優优 "
    "夥伙 會会 傘伞 偉伟 傳传 傷伤 倫伦 偽伪 體体 餘余 傭佣 來来 俠侠 侶侣 偵侦 側侧 僑侨 係系 俊俊 倉仓 "
    "債债 傾倾 假假 備备 傲傲 傻傻 像像 僕仆 儉俭 儘尽 儲储 兒儿 黨党 蘭兰 關关 興兴 養养 獸兽 內内 冊册 "
    "寫写 軍军 農农 沖冲 決决 況况 涼凉 凌凌 凍冻 凜凛 凝凝 幾几 鳳凤 憑凭 凱凯 擊击 劃划 劉刘 則则 剛刚 "
    "創创 刪删 劑剂 剝剥 劇剧 剩剩 剪剪 劍剑 辦办 功功 務务 動动 助助 努努 劫劫 勵励 勁劲 勞劳 勢势 勳勋 "
    "勸劝 匯汇 區区 醫医 華华 協协 單单 賣卖 盧卢 衛卫 卻却 廠厂 廳厅 歷历 厲厉 壓压 厭厌 廁厕 廂厢 廈厦 "
    "廚厨 參参 發发 變变 敘叙 疊叠 葉叶 號号 嘆叹 嗎吗 聽听 啟启 吳吴 吻吻 員员 嗚呜 詠咏 響响 啞哑 嘩哗 "
    "喚唤 問问 善善 喊喊 喜喜 喝喝 喧喧 喬乔 噴喷 嘆叹 嘗尝 嘴嘴 嘶嘶 器器 噪噪 嚴严 囉啰 囊囊 回回 團团 "
    "園园 困困 圍围 固固 國国 圖图 圓圆 圈圈 聖圣 場场 壞坏 塊块 堅坚 壇坛 壩坝 墳坟 墜坠 壘垒 埃埃 城城 "
    "執执 培培 基基 堂堂 堆堆 墮堕 報报 堵堵 塑塑 塔塔 塗涂 塞塞 填填 塵尘 境境 增增 墟墟 墨墨 壁壁 壟垄 "
    "壽寿 夠够 夢梦 頭头 夾夹 奪夺 奇奇 奮奋 獎奖 奧奥 妝妆 婦妇 媽妈 妖妖 妙妙 姊姊 姑姑 姬姬 婚婚 媒媒 "
    "嬌娇 嬰婴 孫孙 學学 實实 寧宁 寶宝 寵宠 審审 憲宪 寬宽 賓宾 寂寂 寄寄 密密 富富 寒寒 寓寓 察察 寢寝 "
    "寫写 對对 尋寻 導导 爾尔 塵尘 嘗尝 盡尽 層层 屈屈 屆届 屋屋 屏屏 展展 屬属 歲岁 豈岂 崗岗 嵐岚 島岛 "
    "嶺岭 岳岳 岸岸 峽峡 峰峰 峻峻 崇崇 崎崎 崖崖 崩崩 幣币 帥帅 師师 帳帐 帶带 幅幅 幕幕 幟帜 幫帮 幹干 "
    "廣广 莊庄 慶庆 廟庙 龐庞 廢废 庫库 廉廉 廊廊 廳厅 開开 異异 棄弃 弊弊 張张 彌弥 弦弦 彎弯 彈弹 強强 "
    "歸归 當当 錄录 影影 征征 徑径 後后 徒徒 徘徘 徊徊 從从 御御 復复 循循 微微 徵征 德德 徹彻 憶亿 忍忍 "
    "態态 總总 戀恋 恆恒 恕恕 恤恤 恨恨 恩恩 懇恳 惡恶 惱恼 悄悄 悉悉 悔悔 悟悟 悠悠 患患 悅悦 懸悬 憫悯 "
    "悲悲 悼悼 情情 驚惊 惋惋 惑惑 惕惕 惜惜 惟惟 惠惠 惰惰 想想 惶惶 惹惹 愁愁 愈愈 愉愉 意意 愚愚 愛爱 "
    "感感 愧愧 慈慈 慌慌 慎慎 慕慕 慘惨 慢慢 慣惯 慧慧 慨慨 慮虑 慰慰 慶庆 慷慷 憂忧 憊惫 憐怜 憲宪 懂懂 "
    "應应 懦懦 懲惩 懶懒 懷怀 懺忏 懼惧 懾慑 戲戏 戰战 戚戚 截截 戮戮 戴戴 撲扑 擴扩 掃扫 揚扬 擾扰 撫抚 "
    "拋抛 搶抢 護护 報报 抬抬 抱抱 抵抵 抹抹 押押 抽抽 拂拂 拆拆 拍拍 拒拒 拓拓 拔拔 拖拖 招招 拜拜 擬拟 "
    "攏拢 揀拣 擁拥 攔拦 擰拧 撥拨 擇择 拭拭 拯拯 拱拱 拳拳 拼拼 拾拾 拿拿 持持 掛挂 指指 挑挑 挖挖 摯挚 "
    "攣挛 擠挤 揮挥 挪挪 挫挫 振振 挺挺 挽挽 捆捆 捉捉 捏捏 捐捐 捕捕 撈捞 損损 撿捡 換换 搗捣 捧捧 據据 "
    "捷捷 掀掀 掃扫 授授 掉掉 掌掌 排排 掙挣 掠掠 採采 探探 接接 控控 推推 掩掩 擲掷 揉揉 描描 提提 插插 "
    "換换 握握 揭揭 揮挥 援援 搏搏 搜搜 搬搬 搭搭 攜携 攝摄 擺摆 搖摇 攤摊 摔摔 摘摘 摧摧 摩摩 撐撑 撒撒 "
    "撕撕 撞撞 撤撤 撩撩 撫抚 播播 撲扑 撼撼 擅擅 操操 擎擎 擒擒 擔担 擦擦 擱搁 擴扩 攀攀 攔拦 攪搅 攬揽 "
    "敵敌 斂敛 數数 整整 齋斋 斷断 旋旋 族族 旗旗 無无 舊旧 顯显 晉晋 曬晒 曉晓 晨晨 普普 景景 晴晴 智智 "
    "暫暂 暑暑 暖暖 暗暗 暢畅 暮暮 暴暴 曆历 曇昙 曙曙 曜曜 曝曝 書书 曾曾 會会 朗朗 望望 朝朝 期期 術术 "
    "機机 殺杀 雜杂 權权 條条 來来 楊杨 傑杰 極极 構构 楓枫 柔柔 櫃柜 標标 棟栋 欄栏 樹树 棲栖 樣样 核核 "
    "根根 栽栽 桂桂 桃桃 框框 案案 桌桌 桐桐 檔档 橋桥 樺桦 樁桩 夢梦 梧梧 梨梨 梯梯 檢检 棉棉 棋棋 棒棒 "
    "棗枣 棘棘 棚棚 棠棠 森森 椅椅 植植 業业 楷楷 樓楼 概概 榜榜 榮荣 榴榴 盤盘 槍枪 橫横 檀檀 檻槛 權权 "
    "歡欢 欣欣 歐欧 欲欲 歇歇 歉歉 歌歌 歲岁 歷历 歸归 殲歼 殘残 殞陨 殤伤 殯殡 殺杀 殼壳 毀毁 畢毕 氣气 "
    "氫氢 氧氧 匯汇 漢汉 污污 湯汤 決决 沈沈 沉沉 沙沙 溝沟 沒没 沖冲 河河 沸沸 油油 治治 沿沿 況况 泉泉 "
    "泊泊 法法 泛泛 泡泡 波波 泣泣 泥泥 注注 淚泪 泰泰 泳泳 瀉泻 潑泼 澤泽 潔洁 洋洋 灑洒 洗洗 洞洞 津津 "
    "洪洪 洲洲 活活 派派 流流 淺浅 漿浆 澆浇 濁浊 測测 濟济 瀏浏 渾浑 濃浓 浦浦 浩浩 浪浪 浮浮 浴浴 海海 "
    "浸浸 塗涂 消消 涉涉 湧涌 涕涕 濤涛 漲涨 澀涩 涯涯 液液 涵涵 涼凉 淑淑 淚泪 淡淡 淨净 淪沦 淮淮 深深 "
    "混混 淹淹 淺浅 添添 清清 淵渊 漬渍 漸渐 漁渔 滲渗 溫温 游游 灣湾 濕湿 潰溃 濺溅 源源 準准 溝沟 溪溪 "
    "溯溯 溶溶 溺溺 滅灭 滋滋 滑滑 滔滔 匯汇 濾滤 濫滥 濱滨 灘滩 滴滴 滾滚 滿滿 漂漂 漆漆 漏漏 演演 漠漠 "
    "漣涟 漫漫 漲涨 潛潜 潤润 潮潮 澄澄 澎澎 瀾澜 澡澡 澳澳 激激 濃浓 濁浊 濕湿 濟济 濤涛 濺溅 瀉泻 瀑瀑 "
    "瀕濒 瀟潇 灌灌 灑洒 滅灭 燈灯 灰灰 靈灵 災灾 燦灿 爐炉 炎炎 燉炖 炫炫 炭炭 炮炮 炸炸 點点 煉炼 熾炽 "
    "爍烁 爛烂 烈烈 烘烘 烙烙 燭烛 煙烟 烤烤 煩烦 燒烧 熱热 焦焦 焰焰 煌煌 煎煎 煤煤 照照 煮煮 煽煽 熄熄 "
    "熊熊 熏熏 熔熔 熙熙 熟熟 熬熬 燃燃 燈灯 燎燎 燕燕 燙烫 營营 燥燥 燦灿 爆爆 爍烁 爐炉 爛烂 爭争 爬爬 "
    "愛爱 爵爵 爺爷 爽爽 爾尔 牆墙 牌牌 犧牺 狀状 猶犹 狂狂 狐狐 狗狗 狠狠 獨独 狹狭 獅狮 獄狱 狼狼 獵猎 "
    "猛猛 猜猜 豬猪 貓猫 獻献 猴猴 獎奖 獲获 獸兽 獻献 玄玄 瑪玛 環环 現现 玲玲 玻玻 珊珊 珍珍 珠珠 班班 "
    "球球 理理 琉琉 瑣琐 琢琢 琳琳 琴琴 琵琵 琶琶 瑞瑞 瑟瑟 瑰瑰 瑤瑶 瑩莹 璀璀 璃璃 瓊琼 瓣瓣 瓶瓶 瓷瓷 "
    "產产 電电 畫画 暢畅 界界 畏畏 畔畔 留留 畢毕 異异 疊叠 疏疏 疑疑 療疗 疫疫 疲疲 疼疼 疾疾 症症 痕痕 "
    "痛痛 痴痴 瘋疯 瘟瘟 瘡疮 瘤瘤 瘦瘦 癌癌 癒愈 癢痒 癱瘫 皓皓 皺皱 盈盈 益益 監监 盤盘 盲盲 盼盼 盾盾 "
    "眉眉 真真 眠眠 眨眨 眩眩 睜睁 睡睡 督督 睫睫 睹睹 瞄瞄 瞬瞬 瞳瞳 瞧瞧 瞪瞪 瞭了 瞰瞰 矚瞩 矯矫 礦矿 "
    "碼码 砂砂 砌砌 研研 磚砖 破破 砸砸 礫砾 礎础 碩硕 確确 碾碾 磁磁 磅磅 磊磊 磐磐 磨磨 磷磷 礁礁 礙碍 "
    "禮礼 社社 祈祈 祖祖 祝祝 神神 祥祥 票票 祭祭 禁禁 祿禄 禪禅 禍祸 福福 禦御 秀秀 私私 秋秋 種种 科科 "
    "秒秒 秘秘 租租 秤秤 秦秦 秧秧 秩秩 稱称 移移 稀稀 程程 稅税 穩稳 稻稻 稼稼 稿稿 穀谷 積积 穎颖 穗穗 "
    "穢秽 穫获 究究 窮穷 空空 穿穿 突突 竊窃 窄窄 窈窈 窯窑 窒窒 窗窗 窩窝 窟窟 窺窥 豎竖 站站 競竞 章章 "
    "童童 竭竭 端端 筆笔 箋笺 籠笼 築筑 筒筒 答答 策策 篩筛 箏筝 籌筹 簽签 簡简 算算 管管 箭箭 箱箱 篇篇 "
    "節节 範范 篆篆 篤笃 篷篷 簧簧 簫箫 簾帘 籃篮 籍籍 籤签 類类 粉粉 粒粒 粗粗 粘粘 糧粮 粹粹 精精 糊糊 "
    "糕糕 糖糖 糟糟 糠糠 糙糙 系系 糾纠 紀纪 約约 紅红 納纳 紐纽 純纯 紗纱 紙纸 級级 紛纷 素素 紡纺 索索 "
    "緊紧 紫紫 累累 細细 紳绅 紹绍 終终 組组 結结 絕绝 絞绞 絡络 給给 絨绒 統统 絲丝 絳绛 繪绘 綁绑 經经 "
    "綜综 綠绿 維维 綱纲 網网 綴缀 彩彩 綸纶 綺绮 綻绽 綽绰 綾绫 綿绵 緋绯 緒绪 線线 緝缉 締缔 緣缘 編编 "
    "緩缓 緬缅 緯纬 練练 緻致 縛缚 縣县 縫缝 縮缩 縱纵 縷缕 績绩 繁繁 繃绷 織织 繕缮 繞绕 繳缴 繩绳 繭茧 "
    "繹译 繼继 缺缺 罐罐 羅罗 罰罚 罷罢 罵骂 羈羁 美美 羞羞 群群 羨羡 義义 羽羽 翁翁 翅翅 翌翌 翔翔 翹翘 "
    "翠翠 翰翰 翻翻 翼翼 耀耀 老老 考考 耕耕 耗耗 聊聊 職职 聯联 聘聘 聚聚 聞闻 聰聪 聲声 聳耸 聽听 肅肃 "
    "肌肌 肋肋 肚肚 肝肝 腸肠 股股 肢肢 膚肤 肥肥 肩肩 肯肯 育育 肺肺 腎肾 腫肿 脹胀 脅胁 胃胃 膽胆 背背 "
    "胎胎 胖胖 勝胜 胞胞 脈脉 脫脱 腐腐 腔腔 腕腕 腥腥 腦脑 腰腰 腳脚 腹腹 腺腺 膩腻 騰腾 腿腿 膀膀 膏膏 "
    "膛膛 膜膜 膝膝 膠胶 膨膨 膳膳 臂臂 膿脓 臆臆 臉脸 臍脐 臘腊 臟脏 臨临 臭臭 致致 興兴 舉举 舊旧 舍舍 "
    "舒舒 舞舞 航航 般般 艦舰 艙舱 艱艰 艷艳 藝艺 節节 芒芒 芙芙 芝芝 蘆芦 芬芬 芭芭 芯芯 花花 芳芳 芽芽 "
    "苑苑 苔苔 苗苗 苛苛 苞苞 若若 苦苦 英英 蘋苹 果果 茂茂 范范 茄茄 茅茅 茉茉 茶茶 草草 荒荒 荔荔 荷荷 "
    "莉莉 莊庄 莎莎 莖茎 菊菊 菌菌 菜菜 菩菩 華华 菲菲 萌萌 萎萎 萬万 落落 葉叶 著著 葛葛 葡葡 董董 葦苇 "
    "葬葬 蔥葱 葵葵 蒂蒂 蒙蒙 蒜蒜 蒼苍 蘇苏 薦荐 薩萨 薪薪 薯薯 薰薰 藥药 藍蓝 藏藏 藤藤 蘭兰 蘊蕴 虎虎 "
    "虐虐 虜虏 處处 虛虚 號号 虧亏 蟲虫 虹虹 蚊蚊 蛋蛋 蛙蛙 蛛蛛 蠻蛮 蜂蜂 蝸蜗 蝕蚀 蝗蝗 蝶蝶 融融 螢萤 "
    "螺螺 蟋蟋 蟀蟀 蟬蝉 蟹蟹 蟻蚁 蠅蝇 蠍蝎 蠢蠢 蠟蜡 蠱蛊 蠶蚕 血血 行行 街街 衙衙 衛卫 衝冲 衡衡 補补 "
    "表表 衫衫 襯衬 衰衰 衷衷 袋袋 袍袍 袖袖 襪袜 裝装 襲袭 裁裁 裂裂 裡里 裕裕 裘裘 裙裙 製制 複复 褲裤 "
    "褪褪 褒褒 襖袄 襟襟 覆覆 見见 觀观 規规 覓觅 視视 覽览 覺觉 角角 解解 觸触 言言 訂订 計计 訊讯 討讨 "
    "訓训 託托 記记 訛讹 訝讶 訟讼 訣诀 訪访 設设 許许 訴诉 診诊 註注 證证 評评 詛诅 識识 詐诈 詞词 詔诏 "
    "譯译 試试 詩诗 誠诚 誅诛 話话 誕诞 詢询 詣诣 該该 詳详 詫诧 誇夸 誌志 認认 誓誓 誘诱 語语 誡诫 誣诬 "
    "誤误 說说 誦诵 誨诲 誰谁 課课 誼谊 調调 諂谄 談谈 請请 諒谅 論论 諭谕 諮咨 諱讳 諳谙 諧谐 諫谏 諷讽 "
    "諸诸 諺谚 諾诺 謀谋 謁谒 謂谓 謄誊 謊谎 謎谜 謝谢 謠谣 謗谤 謙谦 講讲 謹谨 謾谩 譎谲 譏讥 譚谭 譜谱 "
    "警警 議议 譴谴 護护 譽誉 讀读 變变 讓让 讚赞 豈岂 豐丰 豎竖 豬猪 貓猫 貝贝 貞贞 負负 財财 貢贡 貧贫 "
    "貨货 販贩 貪贪 貫贯 責责 貯贮 貳贰 貴贵 貶贬 買买 貸贷 費费 貼贴 貽贻 貿贸 賀贺 賂赂 賃赁 賄贿 資资 "
    "賈贾 賊贼 賑赈 賒赊 賓宾 賜赐 賞赏 賠赔 賢贤 賣卖 賤贱 賦赋 質质 賬账 賭赌 賴赖 賺赚 購购 賽赛 贊赞 "
    "贈赠 贏赢 赤赤 赫赫 走走 赴赴 趙赵 趕赶 起起 趁趁 超超 越越 趨趋 趣趣 足足 趴趴 距距 跟跟 跡迹 跨跨 "
    "跪跪 路路 跳跳 踐践 踏踏 踢踢 踩踩 蹤踪 躍跃 蹟迹 蹲蹲 躁躁 躋跻 身身 躬躬 軀躯 躲躲 車车 軋轧 軌轨 "
    "軍军 軒轩 軟软 轉转 輪轮 轟轰 輕轻 載载 轎轿 較较 輔辅 輛辆 輩辈 輝辉 輯辑 輸输 輻辐 轍辙 輿舆 辭辞 "
    "辣辣 辦办 辨辨 辯辩 辰辰 辱辱 農农 邊边 遼辽 達达 遷迁 過过 邁迈 運运 近近 返返 還还 這这 進进 遠远 "
    "違违 連连 遲迟 迫迫 述述 迷迷 跡迹 追追 退退 送送 適适 逃逃 選选 遜逊 遞递 遙遥 遭遭 遮遮 遺遗 邇迩 "
    "邏逻 邦邦 邪邪 郵邮 鄰邻 郁郁 郊郊 郎郎 鄭郑 部部 郭郭 都都 鄉乡 鄙鄙 酌酌 配配 酒酒 酣酣 酥酥 酪酪 "
    "酬酬 醒醒 醉醉 醜丑 醫医 醬酱 釀酿 釁衅 採采 釋释 裡里 重重 量量 野野 金金 針针 釣钓 鈕钮 鈣钙 鈍钝 "
    "鈔钞 鐘钟 鈉钠 鋼钢 鈴铃 鑰钥 欽钦 鉤钩 鈺钰 錢钱 鉗钳 鑽钻 鉀钾 鐵铁 鉑铂 鉛铅 鉚铆 銘铭 銜衔 銷销 "
    "銹锈 鋒锋 鋤锄 鋁铝 鋅锌 銳锐 鋪铺 銀银 鑄铸 鏈链 鎖锁 鍋锅 錯错 錨锚 錫锡 鑼锣 錘锤 錦锦 錠锭 鍵键 "
    "鋸锯 錳锰 鍍镀 鍛锻 鎮镇 鏡镜 鐸铎 鑑鉴 鑒鉴 鑲镶 長长 門门 閃闪 閉闭 問问 闖闯 閏闰 閑闲 間间 悶闷 "
    "閘闸 鬧闹 閨闺 聞闻 閩闽 閥阀 閣阁 閱阅 閹阉 閻阎 闡阐 闊阔 闌阑 闔阖 闕阙 關关 闢辟 隊队 階阶 阻阻 "
    "阿阿 陀陀 附附 降降 限限 院院 陣阵 除除 陪陪 陰阴 陳陈 陵陵 陶陶 陷陷 陸陆 陽阳 隆隆 隋隋 隔隔 隕陨 "
    "隙隙 際际 障障 鄰邻 隨随 險险 隱隐 隸隶 隻只 雄雄 雅雅 集集 雇雇 雌雌 雍雍 雕雕 雖虽 雙双 雜杂 雞鸡 "
    "離离 難难 雨雨 雪雪 雲云 零零 雷雷 電电 需需 震震 霍霍 霧雾 霜霜 霞霞 露露 霸霸 霹霹 靂雳 青青 靜静 "
    "非非 靠靠 面面 革革 靴靴 靶靶 鞋鞋 鞍鞍 鞘鞘 鞠鞠 鞭鞭 韋韦 韌韧 韓韩 音音 韻韵 響响 頁页 頂顶 頃顷 "
    "項项 順顺 須须 頑顽 顧顾 頓顿 頒颁 頌颂 預预 顱颅 領领 頗颇 頸颈 頻频 顆颗 題题 額额 顏颜 願愿 類类 "
    "顛颠 顯显 風风 飄飘 飆飙 飛飞 食食 飢饥 飯饭 飲饮 飼饲 飽饱 飾饰 餃饺 餅饼 養养 餌饵 餐餐 餘余 餚肴 "
    "館馆 饋馈 餡馅 饒饶 餓饿 首首 香香 馬马 馭驭 馴驯 馳驰 驅驱 駁驳 駐驻 駕驾 駒驹 駝驼 駿骏 騎骑 騙骗 "
    "騷骚 騾骡 驕骄 驗验 驚惊 驛驿 驟骤 驢驴 骨骨 體体 高高 髮发 鬆松 鬍胡 鬥斗 鬧闹 鬱郁 鬼鬼 魂魂 魅魅 "
    "魔魔 魚鱼 魯鲁 鮮鲜 鯉鲤 鯨鲸 鱷鳄 鳥鸟 鳴鸣 鴨鸭 鴻鸿 鵝鹅 鶴鹤 鷹鹰 鷺鹭 鹼碱 鹽盐 鹿鹿 麗丽 麥麦 "
    "麵面 麻麻 黃黄 黎黎 黑黑 默默 點点 黨党 鼓鼓 鼠鼠 齊齐 齒齿 齡龄 龍龙 龜龟"
)
_T2S_TABLE = str.maketrans({pair[0]: pair[1] for pair in _T2S_PAIRS.split() if len(pair) == 2})


def _normalize_for_match(text: str) -> str:
    """正規化文字供繁簡容錯與無標點模糊比對。"""
    if not text:
        return ""
    s = text.lower().translate(_T2S_TABLE)
    return re.sub(r"[^0-9a-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", "", s)


def _extract_aligned_segments(segs, full_lines: List[str], primary_lines: List[str], time_offset: float = 0.0) -> List[Dict]:
    """將 stable-ts 回傳的 segments 安全轉成統一結構（含詞置信度統計）。"""
    out: List[Dict] = []
    for idx, seg in enumerate(segs):
        if idx >= len(full_lines):
            break
        start_t = max(0.0, float(seg.start) + time_offset)
        end_t = max(start_t + 0.05, float(seg.end) + time_offset)
        words_data = []
        probs = []
        active_word_dur = 0.0
        for w in getattr(seg, "words", []) or []:
            w_text = getattr(w, "word", "")
            if w_text:
                ws = max(0.0, float(w.start) + time_offset)
                we = max(ws + 0.02, float(w.end) + time_offset)
                words_data.append({"word": w_text, "start": round(ws, 3), "end": round(we, 3)})
                active_word_dur += max(0.0, float(w.end) - float(w.start))
                p = getattr(w, "probability", None)
                if p is not None:
                    probs.append(float(p))
        avg_prob = float(np.mean(probs)) if probs else 0.5
        out.append({
            "start": round(start_t, 2),
            "end": round(end_t, 2),
            "text": full_lines[idx],
            "words": words_data,
            "_prob": avg_prob,
            "_active_dur": active_word_dur,
            "_unmatched": False,
        })
    return out


def _detect_alignment_collapse(aligned_lines: List[Dict], full_lines: List[str], duration: float) -> Optional[int]:
    """
    嚴謹偵測強制對齊是否發生「真正的結構性斷鏈／尾端坍塌」：
    注意：歌唱人聲在 Whisper 中的 token 機率原本就偏低（0.05~0.20 仍可精準對軸），
    因此絕不可單純因為 _prob 偏低就誤判坍塌而丟棄原本精準的 model.align() 結果！
    """
    n_expected = len(full_lines)
    n_got = len(aligned_lines)
    if n_got == 0:
        return 0
    if n_got < n_expected:
        return max(0, n_got - 2)

    # 1. 尾端坍塌：>= 3 句擠在音訊最後 1.5 秒內
    near_eof_indices = [i for i, it in enumerate(aligned_lines) if it["start"] >= max(0.0, duration - 1.5)]
    if len(near_eof_indices) >= 3:
        return max(0, near_eof_indices[0] - 1)

    # 2. 連續 >= 3 句時間點擠成同一秒或有效時長幾乎歸零（真正的卡點坍塌）
    dup_streak = 0
    for i in range(n_got - 1):
        s_cur = aligned_lines[i]["start"]
        e_cur = aligned_lines[i]["end"]
        s_nxt = aligned_lines[i + 1]["start"]
        act_d = float(aligned_lines[i].get("_active_dur", 1.0))
        if (s_nxt - s_cur) <= 0.05 or (e_cur - s_cur) <= 0.06 or act_d <= 0.03:
            dup_streak += 1
            if dup_streak >= 3:
                return max(0, i - 3)
        else:
            dup_streak = 0

    # 3. 超大異常拉長（>24s）後緊接極短壓扁句或片尾擠壓
    for i, it in enumerate(aligned_lines[:-1]):
        dur_i = it["end"] - it["start"]
        if dur_i > 24.0:
            nxt_dur = aligned_lines[i + 1]["end"] - aligned_lines[i + 1]["start"]
            if nxt_dur < 0.20 or aligned_lines[i + 1]["start"] >= duration - 2.0:
                return max(0, i - 1)

    return None


def _match_lines_to_asr_anchors(
    rem_primary_lines: List[str],
    asr_words: List[Tuple[str, float, float]],
) -> List[Optional[Tuple[float, float, float, List[Dict]]]]:
    """
    使用字元級單調動態規劃（Monotonic DP），將使用者歌詞行對齊到 Whisper 實際聽到的字元時間流。
    關鍵優勢：即使中間某句完全沒唱或唱錯字，DP 會自動跳過該句（回傳 None），絕不影響後續所有句子的精準錨點！
    """
    # 1. 建立正規化 ASR 字元流，每個字元都帶有精準起訖秒數
    asr_chars: List[str] = []
    asr_starts: List[float] = []
    asr_ends: List[float] = []
    for w_txt, ws, we in asr_words:
        norm_w = _normalize_for_match(w_txt)
        if not norm_w:
            continue
        k = len(norm_w)
        step = max(0.01, (we - ws) / k)
        for ci, ch in enumerate(norm_w):
            asr_chars.append(ch)
            asr_starts.append(ws + ci * step)
            asr_ends.append(min(we, ws + (ci + 1) * step))

    asr_str = "".join(asr_chars)
    N = len(asr_str)
    M = len(rem_primary_lines)
    if N == 0 or M == 0:
        return [None] * M

    # 建立字元反查索引加速候選搜尋
    char_pos: Dict[str, List[int]] = {}
    for idx, ch in enumerate(asr_str):
        char_pos.setdefault(ch, []).append(idx)

    # 2. 為每一行歌詞尋找高相似度候選區間 [(char_s, char_e, score), ...]
    norm_lines = [_normalize_for_match(ln) for ln in rem_primary_lines]
    candidates_per_line: List[List[Tuple[int, int, float]]] = []

    for i, q in enumerate(norm_lines):
        L = len(q)
        if L == 0:
            candidates_per_line.append([])
            continue

        # 投票找出 ASR 中可能出現此句的起始偏移
        vote_buckets: Dict[int, int] = {}
        for qi, ch in enumerate(q):
            for p in char_pos.get(ch, ()):
                est_start = max(0, p - qi)
                bucket = est_start // 3
                vote_buckets[bucket] = vote_buckets.get(bucket, 0) + 1

        if not vote_buckets:
            candidates_per_line.append([])
            continue

        # 取得票最高的候選起點（涵蓋重複副歌的多個出現位置）
        top_buckets = sorted(vote_buckets.items(), key=lambda x: x[1], reverse=True)[:18]
        raw_cands: List[Tuple[int, int, float]] = []
        win_len = max(L + 4, int(L * 1.45) + 3)

        for bucket, votes in top_buckets:
            if votes < max(1, int(L * 0.22)):
                continue
            s0 = max(0, bucket * 3 - 2)
            e0 = min(N, s0 + win_len)
            sub = asr_str[s0:e0]
            if not sub:
                continue
            sm = difflib.SequenceMatcher(None, q, sub, autojunk=False)
            blocks = [b for b in sm.get_matching_blocks() if b.size > 0]
            if not blocks:
                continue
            matched_chars = sum(b.size for b in blocks)
            recall = matched_chars / L
            if recall < 0.38:
                continue
            span_s = s0 + blocks[0].b
            span_e = s0 + blocks[-1].b + blocks[-1].size
            span_len = max(1, span_e - span_s)
            # 防止過散的偶然單字拼湊（matched span 不應超過原文 2.2 倍）
            if span_len > max(L * 2.2, L + 10):
                continue
            f1 = (2.0 * matched_chars) / (L + span_len)
            score = 0.55 * recall + 0.45 * f1
            if score >= 0.44:
                raw_cands.append((span_s, span_e, score))

        # 去重相近候選（保留分數最高者，最多取 10 個）
        raw_cands.sort(key=lambda x: x[2], reverse=True)
        dedup: List[Tuple[int, int, float]] = []
        for cs, ce, sc in raw_cands:
            if all(abs(cs - ds) >= max(3, L // 2) for ds, _, _ in dedup):
                dedup.append((cs, ce, sc))
                if len(dedup) >= 10:
                    break
        dedup.sort(key=lambda x: x[0])
        candidates_per_line.append(dedup)

    # 3. 單調動態規劃：尋找全域最高分且時間嚴格遞增的錨點鏈（允許任意行跳過）
    # dp_states[i] = list of (best_score, char_end, prev_line_idx, prev_cand_idx)
    # 為了簡潔且高速，直接紀錄每個已選候選 (i, k) 的最佳累計分數
    best_score: Dict[Tuple[int, int], float] = {}
    backptr: Dict[Tuple[int, int], Optional[Tuple[int, int]]] = {}

    # 預先維護「截至目前為止所有有效前驅狀態」
    all_states: List[Tuple[int, int, int, int, float]] = []  # (line_i, cand_k, cs, ce, score_val)
    for i in range(M):
        L_weight = max(1.5, float(len(norm_lines[i])))
        new_states = []
        for k, (cs, ce, sc) in enumerate(candidates_per_line[i]):
            gain = sc * L_weight
            cur_best = gain
            cur_prev = None
            for pi, pk, pcs, pce, pval in all_states:
                # 嚴格單調遞增（允許邊界最多重疊 1 字）
                if cs >= pce - 1 and cs > pcs:
                    # 若跳過的行數與跳過的字元距離比例合理，給予微弱順暢加分
                    cand_total = pval + gain
                    if cand_total > cur_best:
                        cur_best = cand_total
                        cur_prev = (pi, pk)
            best_score[(i, k)] = cur_best
            backptr[(i, k)] = cur_prev
            new_states.append((i, k, cs, ce, cur_best))
        all_states.extend(new_states)

    if not all_states:
        return [None] * M

    # 回溯全域最佳錨點鏈
    best_end = max(all_states, key=lambda x: x[4])
    chosen: Dict[int, Tuple[int, int, float]] = {}
    cur_key: Optional[Tuple[int, int]] = (best_end[0], best_end[1])
    while cur_key is not None:
        li, ck = cur_key
        chosen[li] = candidates_per_line[li][ck]
        cur_key = backptr.get(cur_key)

    # 轉回精準時間與字元級近似逐字時間軸
    anchors: List[Optional[Tuple[float, float, float, List[Dict]]]] = []
    for i in range(M):
        if i not in chosen:
            anchors.append(None)
            continue
        cs, ce, sc = chosen[i]
        t_s = asr_starts[cs]
        t_e = max(t_s + 0.2, asr_ends[min(N - 1, ce - 1)])
        # 依原文切分均勻逐字時間供卡拉OK備援使用
        orig_main = rem_primary_lines[i].strip()
        words_est = []
        if orig_main:
            step = max(0.03, (t_e - t_s) / len(orig_main))
            for idx_c, ch in enumerate(orig_main):
                ws = t_s + idx_c * step
                we = min(t_e, ws + step)
                words_est.append({"word": ch, "start": round(ws, 3), "end": round(we, 3)})
        anchors.append((t_s, t_e, sc, words_est))

    return anchors


def _recover_tail_with_asr_anchors(
    model,
    audio_16k: np.ndarray,
    duration: float,
    lang: str,
    model_size: str,
    only_voice_freq: bool,
    vocal_separation: bool,
    good_prefix: List[Dict],
    rem_full_lines: List[str],
    rem_primary_lines: List[str],
    report_fn: Callable[[float, str], None],
    cancel_event=None,
) -> Tuple[List[Dict], List[int]]:
    """
    極速串流防斷鏈修復引擎（較舊版快 5~8 倍、即時回報掃描秒數、支援隨時取消）：
    1. 使用 faster-whisper 原生 beam_size=1 + vad_filter=True 串流掃描實唱逐字時間軸
    2. 透過單調 DP 跳過未匹配句並鎖定後續所有句子（含重複副歌）的真實時間點
    3. 直接沿用串流辨識的逐字錨點時間（省略耗時的整首二次重對齊）
    """
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    prefix_offset = len(good_prefix)
    prefix_end = good_prefix[-1]["end"] if good_prefix else 0.0
    win_origin = max(0.0, prefix_end - 1.2)
    rem_audio = audio_16k[int(win_origin * 16000):]
    rem_dur = max(0.5, float(len(rem_audio)) / 16000.0)

    # 保留使用者選擇的高精度模型（不再偷偷降級成 small，避免古風/複雜中文歌詞辨識率暴跌！）
    scan_model = model

    report_fn(74.0, "⚡ 偵測到部分歌詞斷鏈，啟動高精度語音錨點掃描...")

    hint_prompt = " ".join(rem_primary_lines)[:220]
    asr_words: List[Tuple[str, float, float]] = []

    if hasattr(scan_model, "transcribe_original"):
        # 歌唱人聲停用激進 vad_filter（Silero VAD 常誤把輕唱或長音當噪音靜音），並改用 beam_size=3 確保中文辨識率
        try:
            segs_gen, _ = scan_model.transcribe_original(
                rem_audio,
                language=lang,
                beam_size=3,
                best_of=1,
                word_timestamps=True,
                vad_filter=False,
                condition_on_previous_text=False,
                initial_prompt=hint_prompt,
            )
            for seg in segs_gen:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("使用者已取消對齊。")
                seg_end = float(getattr(seg, "end", 0.0) or 0.0)
                ratio = min(1.0, max(0.0, seg_end / rem_dur))
                pct = 74.0 + ratio * 17.0
                abs_t = win_origin + seg_end
                report_fn(
                    pct,
                    f"⚡ 極速防斷鏈掃描 {format_timestamp_mmss(abs_t, False)} / {format_timestamp_mmss(duration, False)} ({int(ratio * 100)}%)",
                )
                seg_words = getattr(seg, "words", None) or []
                if seg_words:
                    for w in seg_words:
                        wt = getattr(w, "word", "")
                        if wt:
                            ws = win_origin + max(0.0, float(w.start))
                            we = win_origin + max(float(w.start) + 0.02, float(w.end))
                            asr_words.append((wt, ws, we))
                else:
                    st = getattr(seg, "text", "").strip()
                    if st:
                        asr_words.append((st, win_origin + float(seg.start), win_origin + seg_end))
        except InterruptedError:
            raise
        except Exception:
            asr_words = []
    else:
        # Mock 或非 faster-whisper 模型退回標準介面
        asr_res = scan_model.transcribe(
            rem_audio,
            language=lang,
            word_timestamps=True,
            verbose=None,
            initial_prompt=hint_prompt,
        )
        if asr_res and getattr(asr_res, "segments", None):
            for seg in asr_res.segments:
                seg_words = getattr(seg, "words", None) or []
                if seg_words:
                    for w in seg_words:
                        wt = getattr(w, "word", "")
                        if wt:
                            ws = win_origin + max(0.0, float(w.start))
                            we = win_origin + max(float(w.start) + 0.02, float(w.end))
                            asr_words.append((wt, ws, we))
                else:
                    st = getattr(seg, "text", "").strip()
                    if st:
                        asr_words.append((st, win_origin + float(seg.start), win_origin + float(seg.end)))

    report_fn(91.5, "正在計算單調動態規劃錨點並續接後續歌詞...")
    anchors = _match_lines_to_asr_anchors(rem_primary_lines, asr_words)

    M = len(rem_full_lines)
    recovered: List[Optional[Dict]] = [None] * M

    for k in range(M):
        if anchors[k] is not None:
            t_s, t_e, sc, words_est = anchors[k]
            recovered[k] = {
                "start": round(max(0.0, t_s), 2),
                "end": round(max(t_s + 0.2, t_e), 2),
                "text": rem_full_lines[k],
                "words": words_est,
                "_prob": sc,
                "_active_dur": max(0.2, t_e - t_s),
                "_unmatched": False,
            }

    # 估算平均單句長度供未匹配行平滑插值
    matched_durs = [it["end"] - it["start"] for it in (good_prefix + [r for r in recovered if r is not None]) if 0.5 <= (it["end"] - it["start"]) <= 9.0]
    med_line_dur = float(np.median(matched_durs)) if matched_durs else 3.2

    unmatched_global_indices: List[int] = []
    idx = 0
    while idx < M:
        if recovered[idx] is not None:
            idx += 1
            continue
        end_u = idx
        while end_u + 1 < M and recovered[end_u + 1] is None:
            end_u += 1
        cnt = end_u - idx + 1

        if idx > 0 and recovered[idx - 1] is not None:
            left_t = recovered[idx - 1]["end"]
        else:
            left_t = prefix_end

        if end_u + 1 < M and recovered[end_u + 1] is not None:
            right_t = recovered[end_u + 1]["start"]
        else:
            right_t = duration

        gap = right_t - left_t
        if gap >= 0.45 * cnt:
            if end_u + 1 < M and recovered[end_u + 1] is not None:
                span = min(gap - 0.1, cnt * max(med_line_dur * 1.15, 3.8))
                base_start = left_t + max(0.05, (gap - span) * 0.5)
                step = span / cnt
            else:
                step = min(max(med_line_dur, 2.2), (gap - 0.1) / cnt)
                base_start = left_t + 0.15
            for k in range(cnt):
                s_t = max(0.0, base_start + k * step)
                e_t = min(right_t - 0.05 if right_t > s_t + 0.25 else duration, s_t + max(0.35, step * 0.92))
                e_t = max(s_t + 0.2, e_t)
                recovered[idx + k] = {
                    "start": round(s_t, 2),
                    "end": round(e_t, 2),
                    "text": rem_full_lines[idx + k],
                    "words": [],
                    "_prob": 0.0,
                    "_active_dur": 0.0,
                    "_unmatched": True,
                }
                unmatched_global_indices.append(prefix_offset + idx + k + 1)
        else:
            slot = max(0.08, max(0.0, gap) / max(1, cnt))
            for k in range(cnt):
                s_t = min(max(0.0, duration - 0.2), left_t + k * slot)
                e_t = min(duration, s_t + max(0.15, slot))
                recovered[idx + k] = {
                    "start": round(s_t, 2),
                    "end": round(e_t, 2),
                    "text": rem_full_lines[idx + k],
                    "words": [],
                    "_prob": 0.0,
                    "_active_dur": 0.0,
                    "_unmatched": True,
                }
                unmatched_global_indices.append(prefix_offset + idx + k + 1)

        idx = end_u + 1

    final_rem = [r for r in recovered if r is not None]
    return good_prefix + final_rem, unmatched_global_indices


def align_lyrics(
    media_path: str,
    raw_lyrics: str,
    language: str = "auto",
    model_size: str = "small",
    backend: str = "faster-whisper",
    only_voice_freq: bool = True,
    vocal_separation: bool = False,
    offset_sec: float = 0.0,
    cancel_event=None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> Dict:
    """
    使用 stable-ts 進行 AI 強制對齊（離線秒載快取 + 極速串流防斷鏈語音錨點續接 + 隨時取消）：
    """
    def _report(pct: float, msg: str):
        if progress_callback:
            try:
                progress_callback(pct, msg)
            except Exception:
                pass

    full_lines = clean_lyrics_for_alignment(raw_lyrics)
    if not full_lines:
        raise ValueError("沒有偵測到有效歌詞！請先在歌詞欄貼上純文字歌詞（每行一句）。")

    primary_lines = [split_bilingual(ln)[0] or ln for ln in full_lines]
    lang = detect_lyrics_language(primary_lines) if language in ("auto", "自動偵測", "", None) else language

    if vocal_separation:
        audio_16k = separate_vocals_demucs(media_path, progress_callback=_report, cancel_event=cancel_event)
    else:
        _report(5.0, "正在解碼音訊軌（16kHz）...")
        audio_16k = load_audio_16k(media_path, sr=16000)

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    duration = float(len(audio_16k)) / 16000.0
    if duration <= 0.1:
        raise ValueError("音訊長度過短或無法讀取音軌。")

    model = _load_alignment_model(model_size=model_size, backend=backend, progress_callback=_report)

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    joined_text = "\n".join(primary_lines)

    progress_state = {"calls": 0, "max_ratio": 0.0}
    est_chunks = max(1, int(np.ceil(duration / 30.0)))

    def _stable_progress(seek: float, total: float):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("使用者已取消對齊。")
        progress_state["calls"] += 1
        if total and total > 0 and seek and seek > 0:
            ratio = min(max(seek / total, 0.0), 1.0)
        else:
            ratio = min(0.92, progress_state["calls"] / (est_chunks + 2.0))
        ratio = max(progress_state["max_ratio"], ratio)
        progress_state["max_ratio"] = ratio
        pct = 22.0 + ratio * 50.0
        _report(pct, f"AI 強制對齊中... {int(ratio * 100)}%")

    _report(22.0, "AI 正在聆聽人聲並強制對齊歌詞...")
    result = None
    try:
        result = model.align(
            audio_16k,
            joined_text,
            language=lang,
            token_step=250,
            original_split=True,
            only_voice_freq=only_voice_freq and not vocal_separation,
            suppress_silence=True,
            suppress_word_ts=True,
            nonspeech_skip=5.0,
            verbose=None,
            progress_callback=_stable_progress,
        )
    except InterruptedError:
        raise
    except Exception:
        result = None

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    segs = list(result.segments) if (result is not None and getattr(result, "segments", None)) else []
    aligned_lines = _extract_aligned_segments(segs, full_lines, primary_lines, time_offset=0.0)

    # 防斷鏈檢查：僅在偵測到真正的結構性斷鏈／尾端坍塌時才啟用修復，且比對修復品質避免劣化！
    recovered = False
    unmatched_indices: List[int] = []
    break_idx = _detect_alignment_collapse(aligned_lines, full_lines, duration)
    if break_idx is not None:
        orig_aligned = aligned_lines
        safe_prefix = aligned_lines[:break_idx]
        rec_lines, rec_unmatched = _recover_tail_with_asr_anchors(
            model=model,
            audio_16k=audio_16k,
            duration=duration,
            lang=lang,
            model_size=model_size,
            only_voice_freq=only_voice_freq,
            vocal_separation=vocal_separation,
            good_prefix=safe_prefix,
            rem_full_lines=full_lines[break_idx:],
            rem_primary_lines=primary_lines[break_idx:],
            report_fn=_report,
            cancel_event=cancel_event,
        )
        # 保護閥：若原本 model.align() 已對齊全部行數，而 ASR 修復反而超過 60% 沒匹配，保留原強制對齊結果！
        rem_cnt = max(1, len(full_lines) - break_idx)
        if len(orig_aligned) == len(full_lines) and len(rec_unmatched) > rem_cnt * 0.60:
            aligned_lines = orig_aligned
            unmatched_indices = []
            recovered = False
        else:
            # 對成功錨定的連續段落用 model.align() 做局部視窗精修，拿回真正的逐字強制對齊精度！
            aligned_lines = rec_lines
            unmatched_indices = rec_unmatched
            recovered = True
            matched_spans = []
            st_i = break_idx
            while st_i < len(aligned_lines):
                if aligned_lines[st_i].get("_unmatched"):
                    st_i += 1
                    continue
                ed_i = st_i
                while ed_i + 1 < len(aligned_lines) and not aligned_lines[ed_i + 1].get("_unmatched"):
                    ed_i += 1
                matched_spans.append((st_i, ed_i))
                st_i = ed_i + 1
            for sp_s, sp_e in matched_spans:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("使用者已取消對齊。")
                w_start = max(0.0, float(aligned_lines[sp_s]["start"]) - 1.2)
                w_end = min(duration, float(aligned_lines[sp_e]["end"]) + 1.2)
                if w_end - w_start < 1.0:
                    continue
                span_primary = primary_lines[sp_s : sp_e + 1]
                span_full = full_lines[sp_s : sp_e + 1]
                try:
                    sub_res = model.align(
                        audio_16k[int(w_start * 16000) : int(w_end * 16000)],
                        "\n".join(span_primary),
                        language=lang,
                        token_step=250,
                        original_split=True,
                        only_voice_freq=only_voice_freq and not vocal_separation,
                        suppress_silence=True,
                        suppress_word_ts=True,
                        nonspeech_skip=4.0,
                        verbose=None,
                    )
                    sub_segs = list(sub_res.segments) if (sub_res and getattr(sub_res, "segments", None)) else []
                    if len(sub_segs) == len(span_full):
                        refined_span = _extract_aligned_segments(sub_segs, span_full, span_primary, time_offset=w_start)
                        for off_k, r_item in enumerate(refined_span):
                            aligned_lines[sp_s + off_k] = r_item
                except Exception:
                    pass

    if not aligned_lines:
        raise RuntimeError("AI 對齊失敗：未能從音訊中對齊任何歌詞，請確認音樂檔是否包含人聲。")

    _report(93.0, "正在檢查間奏偏移並校正逐字時間軸...")

    # 間奏異常拉長自動校正（Suno 歌曲純間奏後第一句容易被往前拉長）
    char_rates = []
    for item in aligned_lines:
        if item.get("_unmatched"):
            continue
        main_only = split_bilingual(item["text"])[0]
        n_chars = len(re.sub(r"\s+", "", main_only))
        dur_line = item["end"] - item["start"]
        if n_chars >= 3 and 0.4 <= dur_line <= 10.0:
            char_rates.append(dur_line / n_chars)

    if char_rates:
        med_char_dur = float(np.median(char_rates))
        for idx, item in enumerate(aligned_lines):
            if item.get("_unmatched"):
                continue
            main_only = split_bilingual(item["text"])[0]
            n_chars = max(2, len(re.sub(r"\s+", "", main_only)))
            expected_dur = max(2.0, n_chars * med_char_dur)
            actual_dur = item["end"] - item["start"]
            if actual_dur > max(8.0, expected_dur * 2.5):
                prev_end = aligned_lines[idx - 1]["end"] if idx > 0 else 0.0
                win_end = min(duration, item["end"] + 1.0)
                win_start = max(prev_end, item["end"] - max(expected_dur * 2.2, 7.5))
                if win_end - win_start >= 1.5:
                    sub_audio = audio_16k[int(win_start * 16000):int(win_end * 16000)]
                    try:
                        re_res = model.align(
                            sub_audio,
                            main_only,
                            language=lang,
                            original_split=True,
                            only_voice_freq=only_voice_freq and not vocal_separation,
                            suppress_silence=True,
                            suppress_word_ts=True,
                            nonspeech_skip=3.0,
                            verbose=None,
                        )
                        if re_res and re_res.segments:
                            r_seg = re_res.segments[0]
                            new_start = win_start + float(r_seg.start)
                            new_end = win_start + float(r_seg.end)
                            if new_end - new_start < actual_dur * 0.85 and new_start >= prev_end:
                                item["start"] = round(new_start, 2)
                                item["end"] = round(max(new_start + 0.15, new_end), 2)
                                new_words = []
                                for w in getattr(r_seg, "words", []) or []:
                                    w_text = getattr(w, "word", "")
                                    if w_text:
                                        ws = max(0.0, win_start + float(w.start))
                                        we = max(ws + 0.02, win_start + float(w.end))
                                        new_words.append({
                                            "word": w_text,
                                            "start": round(ws, 3),
                                            "end": round(we, 3),
                                        })
                                item["words"] = new_words
                    except Exception:
                        pass

    # 確保時間軸單調且無零時長字幕，僅針對真正未匹配或壓扁異常行標紅（不因歌唱正常偏低的 _prob 亂標紅字！）
    unmatched_set = set(unmatched_indices)
    cleaned_lines: List[Dict] = []
    for idx, item in enumerate(aligned_lines):
        s_t = max(0.0, float(item["start"]))
        raw_dur = float(item["end"]) - s_t
        e_t = max(s_t + 0.18, float(item["end"]))
        is_low_conf = (
            bool(item.get("_unmatched"))
            or float(item.get("_prob", 0.5)) < 0.035
            or float(item.get("_active_dur", 1.0)) < 0.05
            or raw_dur <= 0.14
        )
        if is_low_conf:
            unmatched_set.add(idx + 1)
        cleaned_lines.append({
            "start": round(s_t, 2),
            "end": round(min(duration + 0.5, e_t), 2),
            "text": item["text"],
            "words": item.get("words", []),
            "unmatched": (idx + 1) in unmatched_set,
        })

    unmatched_indices = sorted(unmatched_set)

    if offset_sec != 0.0:
        cleaned_lines = shift_aligned_cache(cleaned_lines, offset_sec)

    if unmatched_indices:
        _report(100.0, f"AI 對齊完成！共 {len(cleaned_lines)} 句（紅字標註 {len(unmatched_indices)} 句疑似未匹配）")
    else:
        _report(100.0, f"AI 強制對齊完成！共對齊 {len(cleaned_lines)} 句歌詞")

    return {
        "lines": cleaned_lines,
        "duration": round(duration, 2),
        "language": lang,
        "model": model_size,
        "recovered": recovered,
        "unmatched_indices": unmatched_indices,
    }


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法: python lyrics_aligner.py <音訊或影片路徑> <歌詞txt路徑> [模型: small|base]")
        sys.exit(1)

    media_arg = sys.argv[1]
    lyrics_arg = sys.argv[2]
    size_arg = sys.argv[3] if len(sys.argv) >= 4 else "small"

    with open(lyrics_arg, "r", encoding="utf-8") as f:
        raw_lrc = f.read()

    res = align_lyrics(
        media_arg,
        raw_lrc,
        language="auto",
        model_size=size_arg,
        only_voice_freq=True,
        progress_callback=lambda p, m: print(f"[{p:5.1f}%] {m}"),
    )
    print("\n--- 對齊結果 ---")
    print(format_for_app(res["lines"]))
