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
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from core.bt709 import TO_BT709
from core.config import is_bg_motion_static, is_high_quality_mode, normalize_subtitle_effect_key
from core.logging_utils import get_logger
from core.safe_output import writes_safely
from core.lyrics_ops import strip_climax_marker

logger = get_logger("lyrics_aligner")

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# 防呆：Windows pythonw.exe 無主控台時 sys.stdout/stderr 為 None，確保 tqdm / stable-ts 不會報 NoneType.write
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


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
    cache = os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
    if not cache:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
        home = os.environ.get("HF_HOME") or os.path.join(base, "huggingface")
        cache = os.path.join(home, "hub")
    return os.path.expanduser(cache)


# faster-whisper 模型名稱 → HuggingFace repo（與 faster_whisper.utils._MODELS 相同）。
# 刻意不在此 import faster_whisper：它會連帶載入 ctranslate2 → torch + transformers（約 2 萬個檔案），
# 啟動時只為了查快取資料夾名稱就讓視窗卡住 8 秒以上（冷開機更久）。
_WHISPER_REPO_IDS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}


def is_whisper_model_cached(model_size: str) -> bool:
    """檢查 faster-whisper 模型是否已存在本機 HuggingFace 快取（支援 small/medium/large-v3-turbo/large-v3）。"""
    repo_id = _WHISPER_REPO_IDS.get(model_size, f"Systran/faster-whisper-{model_size}")
    cache_folder = "models--" + repo_id.replace("/", "--")
    repo_dir = os.path.join(_hf_hub_cache_dir(), cache_folder, "snapshots")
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


def load_audio_pcm(media_path: str, sr: int = 16000, mono: bool = True, *,
                   start: float = 0, duration: Optional[float] = None) -> np.ndarray:
    """使用 imageio-ffmpeg 將任何音訊或影片解碼成 float32 PCM 波形。"""
    if not os.path.exists(media_path):
        raise FileNotFoundError(f"找不到音訊/影片檔案：{media_path}")

    ffmpeg_exe = get_ffmpeg_exe()
    channels = "1" if mono else "2"
    cmd = [
        ffmpeg_exe,
        "-nostdin",
        "-threads", "0",
        *(["-ss", str(start)] if start > 0 else []),
        "-i", media_path,
        *(["-t", str(duration)] if duration is not None else []),
        "-f", "s16le",
        "-ac", channels,
        "-acodec", "pcm_s16le",
        "-ar", str(sr),
        "-",
    ]

    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("FFmpeg 音訊解碼逾時（超過 180 秒），請確認音檔未損毀。") from exc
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


def _set_hf_offline_mode(offline: bool) -> None:
    """同步更新 os.environ 與 huggingface_hub.constants.HF_HUB_OFFLINE，避免快取常數卡死在離線模式。"""
    os.environ["HF_HUB_OFFLINE"] = "1" if offline else "0"
    try:
        import huggingface_hub.constants as _hf_const
        _hf_const.HF_HUB_OFFLINE = bool(offline)
    except Exception:
        pass


_last_vocals = None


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

    global _last_vocals
    stat = os.stat(media_path)
    key = (os.path.realpath(media_path), stat.st_mtime_ns, stat.st_size)
    cached_audio = _last_vocals
    if cached_audio is not None and cached_audio[0] == key:
        if progress_callback:
            progress_callback(17.5, "已載入本曲的分離人聲")
        return cached_audio[1].copy()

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

    # Demucs 走 torch.hub 快取而非 HuggingFace Hub，不設 HF_HUB_OFFLINE=1 以免污染後續 Whisper 線上模型下載
    demucs_model = load_demucs_model(cache=True)

    use_cuda = False
    try:
        use_cuda = bool(torch.cuda.is_available())
    except Exception:
        use_cuda = False
    demucs_dev = "cuda" if use_cuda else "cpu"

    # 背景計時器讓運算期間每秒刷新經過時間，絕不讓畫面看起來像卡住
    done_evt = threading.Event()
    t_start = time.perf_counter()

    def _ticker():
        while not done_evt.wait(0.8):
            elapsed = int(time.perf_counter() - t_start)
            pct = min(17.5, 10.0 + elapsed * (1.2 if use_cuda else 0.15))
            if progress_callback:
                progress_callback(pct, f"🎤 Demucs 人聲分離運算中（{demucs_dev.upper()} · 已執行 {elapsed}s）...")

    if progress_callback:
        mode_lbl = "GPU CUDA 加速" if use_cuda else "純 CPU 模式"
        progress_callback(10.0, f"🎤 Demucs 人聲分離運算中（{mode_lbl}）...")
        threading.Thread(target=_ticker, daemon=True).start()

    try:
        try:
            vocals_tensor = demucs_audio(
                torch.from_numpy(stereo_44k),
                input_sr=44100,
                output_sr=16000,
                model=demucs_model,
                device=demucs_dev,
                verbose=None,
            )
        except Exception as exc:
            if use_cuda:
                logger.warning("Demucs GPU CUDA 運算失敗（%s），自動退回 CPU 重試", exc)
                if progress_callback:
                    progress_callback(11.0, "⚠️ Demucs GPU 不可用，改用 CPU 重試...")
                vocals_tensor = demucs_audio(
                    torch.from_numpy(stereo_44k),
                    input_sr=44100,
                    output_sr=16000,
                    model=demucs_model,
                    device="cpu",
                    verbose=None,
                )
            else:
                raise
    finally:
        done_evt.set()
        if use_cuda:
            try:
                demucs_model.to("cpu")
                torch.cuda.empty_cache()
            except Exception:
                pass

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消對齊。")

    vocals = vocals_tensor.detach().cpu().numpy().astype(np.float32)
    if vocals.nbytes <= 64 * 1024 * 1024:
        _last_vocals = (key, vocals.copy())
    return vocals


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
            # 若多個時間戳連續排在行首（標準重複副歌 LRC，如 [00:12.00][01:20.00] 副歌），共用尾段歌詞
            trailing_txt = _SECTION_TAG_RE.sub("", line[lrc_matches[-1].end():]).strip()
            all_consecutive = all(
                not line[lrc_matches[i].end():lrc_matches[i + 1].start()].strip()
                for i in range(len(lrc_matches) - 1)
            )
            if len(lrc_matches) > 1 and all_consecutive and trailing_txt:
                for m in lrc_matches:
                    sec = int(m.group(1)) * 60 + float(m.group(2))
                    raw_entries.append((sec, None, trailing_txt))
            else:
                for idx, m in enumerate(lrc_matches):
                    sec = int(m.group(1)) * 60 + float(m.group(2))
                    txt_start = m.end()
                    txt_end = lrc_matches[idx + 1].start() if idx + 1 < len(lrc_matches) else len(line)
                    ly = _SECTION_TAG_RE.sub("", line[txt_start:txt_end]).strip()
                    # 保留空白時間戳（如 [00:19.00]）作為上一句的間奏結束界線，避免間奏全程掛著上一句！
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
        if not ly_text:
            continue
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
    if with_ms:
        total_cs = int(round(sec * 100.0))
        m, rem_cs = divmod(total_cs, 6000)
        s, cs = divmod(rem_cs, 100)
        return f"{m:02d}:{s:02d}.{cs:02d}"
    total_s = int(round(sec))
    m, s = divmod(total_s, 60)
    return f"{m:02d}:{s:02d}"


def format_timestamp_srt(sec: float) -> str:
    sec = max(0.0, float(sec))
    total_ms = int(round(sec * 1000.0))
    total_s, ms = divmod(total_ms, 1000)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_timestamp_ass(sec: float) -> str:
    sec = max(0.0, float(sec))
    total_cs = int(round(sec * 100.0))
    total_s, cs = divmod(total_cs, 100)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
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
        entry = {
            "start": new_start,
            "end": new_end,
            "text": item["text"],
            "words": new_words,
        }
        if item.get("unmatched"):
            entry["unmatched"] = True
        if item.get("supplemented"):
            entry["supplemented"] = True
        shifted.append(entry)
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


def timed_lrc_lines(text: str) -> List[Tuple[float, float, str]]:
    """The lines of an LRC in which every lyric has a time of its own, or [] if the times cannot be relied on."""
    rows = parse_any_subtitles(text)
    starts = [round(start, 2) for start, _, _ in rows]
    if not rows or len(set(starts)) < len(starts):
        return []
    if any(clean_lyrics_for_alignment(line) and not parse_any_subtitles(line) for line in text.splitlines()):
        return []
    return rows


def lrc_anchors(result, rows):
    """(subtitles for anchor_subtitles, typical distance in seconds from the times that the model heard).

    An LRC has no end times: each line ends where the voice does, and never runs into the next line.
    """
    heard = iter(result.get("lines") or [])
    out, distance = [], []
    for i, (start, end, text) in enumerate(rows):
        found = [line for line in (next(heard, None) for _ in clean_lyrics_for_alignment(text)) if line]
        if found:
            sung = found[-1]["end"]
            if sung < start + 0.3:
                sung = start + found[-1]["end"] - found[0]["start"]
            limit = rows[i + 1][0] if i + 1 < len(rows) else sung
            end = max(start + 0.15, min(sung, limit))
            if not found[0].get("unmatched"):
                distance.append(abs(start - found[0]["start"]))
        out.append((start, end, text))
    return out, float(np.median(distance)) if distance else 0.0


def anchor_subtitles(result, subtitles, check_ends=True):
    """Keep the supplied line times and scale the estimated word positions."""
    from copy import deepcopy
    anchored = deepcopy(result)
    src_lines = anchored.get("lines") or []
    old_unmatched = set(result.get("unmatched_indices", []))
    suspect = set()
    out_lines = []
    idx = 0

    for start, end, text in subtitles:
        if end <= start:
            raise ValueError("SRT and alignment must have matching text and positive durations")
        cleaned = clean_lyrics_for_alignment(text)
        if not cleaned:
            out_lines.append({
                "text": text,
                "start": start,
                "end": end,
                "words": [],
                "srt_anchor": True,
            })
            continue
        if idx + len(cleaned) > len(src_lines):
            raise ValueError("SRT and alignment must have matching text and positive durations")
        matched_rows = src_lines[idx:idx + len(cleaned)]
        for k, (row, expected) in enumerate(zip(matched_rows, cleaned)):
            if expected.strip() != row["text"].strip():
                raise ValueError("SRT and alignment must have matching text and positive durations")
            if (idx + k + 1) in old_unmatched:
                suspect.add(len(out_lines) + 1)
        old_start = matched_rows[0]["start"]
        old_end = matched_rows[-1]["end"]
        if old_end <= old_start:
            raise ValueError("SRT and alignment must have matching text and positive durations")
        combined = deepcopy(matched_rows[0])
        if len(matched_rows) > 1:
            combined["words"] = [w for r in matched_rows for w in (r.get("words") or [])]
        if abs(start - old_start) > 1.5 or (check_ends and abs(end - old_end) > 1.5):
            suspect.add(len(out_lines) + 1)
            combined["unmatched"] = True
        scale = (end - start) / (old_end - old_start)
        for word in combined.get("words") or []:
            for key in ("start", "end"):
                stamp = start + (word[key] - old_start) * scale
                word[key] = round(max(start, min(end, stamp)), 3)
        combined.update(text=text, start=start, end=end, srt_anchor=True)
        out_lines.append(combined)
        idx += len(cleaned)

    if idx != len(src_lines):
        raise ValueError("SRT and alignment must have matching text and positive durations")

    anchored["lines"] = out_lines
    anchored["unmatched_indices"] = sorted(suspect)
    return anchored


def format_for_app(aligned_lines: List[Dict]) -> str:
    """輸出成 Dreamer Studio 文字框可直接使用的格式：`mm:ss.xx, 歌詞`"""
    return "\n".join(
        f"{format_timestamp_mmss(item['start'], with_ms=True)}, {item['text']}"
        for item in aligned_lines
    )


def format_lrc(aligned_lines: List[Dict]) -> str:
    """輸出成標準 `.lrc` 檔案內容（自動剝離高潮標記 [!] / ★）"""
    return "\n".join(
        f"[{format_timestamp_mmss(item['start'], with_ms=True)}]{strip_climax_marker(item['text'])[0]}"
        for item in aligned_lines
    )


def format_srt(aligned_lines: List[Dict]) -> str:
    """輸出成標準 `.srt` 字幕檔內容（支援雙語自動換兩行、自動剝離高潮標記、防止相鄰字幕時間重疊）"""
    ordered = sorted(
        (it for it in (aligned_lines or []) if str(it.get("text") or "").strip()),
        key=lambda x: float(x["start"]),
    )
    blocks = []
    for idx, item in enumerate(ordered, start=1):
        s_t = max(0.0, float(item["start"]))
        e_t = max(s_t + 0.05, float(item["end"]))
        if idx < len(ordered):
            next_s = max(0.0, float(ordered[idx]["start"]))
            if next_s > s_t + 0.05:
                e_t = min(max(e_t, min(s_t + 0.3, next_s)), next_s)
        else:
            e_t = max(e_t, s_t + 0.15)
        start_str = format_timestamp_srt(s_t)
        end_str = format_timestamp_srt(e_t)
        clean_text, _ = strip_climax_marker(item["text"])
        main_t, sub_t = split_bilingual(clean_text)
        body = f"{main_t}\n{sub_t}" if sub_t else main_t
        blocks.append(f"{idx}\n{start_str} --> {end_str}\n{body}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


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
    eff_key = normalize_subtitle_effect_key(subtitle_effect)
    events = []

    for idx, item in enumerate(aligned_lines):
        s_t = float(item["start"])
        e_t = max(s_t + 0.25, float(item["end"]))
        clean_text, _ = strip_climax_marker(item["text"])
        main_t, sub_t = split_bilingual(clean_text)
        s_ass = format_timestamp_ass(s_t)
        e_ass = format_timestamp_ass(e_t)

        # 卡拉OK 逐字掃光模式
        words = item.get("words") or []
        if eff_key == "karaoke_sweep" and words:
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
        if eff_key == "rolling_preview" and idx + 1 < len(aligned_lines):
            next_clean, _ = strip_climax_marker(aligned_lines[idx + 1]["text"])
            next_main, _ = split_bilingual(next_clean)
            next_y = min(height - 15, (main_y + int(font_size * 1.15)) if not sub_t else (main_y + int(font_size * 1.75)))
            events.append(
                f"Dialogue: 1,{s_ass},{e_ass},Preview,,0,0,0,,{{\\an2\\pos({pos_x},{next_y})\\fad(180,180)\\blur0.8}}{_escape_ass_text(next_main)}"
            )

    return header + "\n".join(events) + "\n"


def _probe_media_duration(media_path: str) -> float:
    ffmpeg_exe = get_ffmpeg_exe()
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-i", media_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return 0.0
    stderr_txt = proc.stderr.decode("utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr_txt)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return 0.0


def _flatten_filters(path: str) -> List[str]:
    """透明圖片以黑色為底，與高畫質輸出相同；否則 FFmpeg 會露出透明處底下殘留的顏色。"""
    from PIL import Image

    from core.still import has_alpha

    try:
        with Image.open(path) as image:
            return ["format=gbrap", "premultiply=inplace=1"] if has_alpha(image) else []
    except OSError:
        return []


@writes_safely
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
    enable_loudnorm: bool = False,
    cancel_event=None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    clip_relative_background: bool = False,
) -> str:
    """
    使用 FFmpeg 直接將 ASS 字幕燒錄到影片/圖片並合併音軌（支援整首或指定時間軸區間切片與靜態圖循環運鏡）。
    """
    out_parent = os.path.dirname(os.path.abspath(output_path))
    if out_parent:
        os.makedirs(out_parent, exist_ok=True)
    ffmpeg_exe = get_ffmpeg_exe()
    full_duration = _probe_media_duration(audio_path)
    duration = float(clip_dur) if (clip_dur is not None and clip_dur > 0) else full_duration

    # 寫到暫存目錄並以 cwd=tmp_dir 搭配純 ASCII 檔名傳給 FFmpeg ass= 濾鏡，
    # 徹底避開 Windows 中文使用者名稱、單引號或括號路徑造成的 libass 解析錯誤
    abs_audio_path = os.path.abspath(audio_path)
    abs_visual_path = os.path.abspath(visual_path)
    abs_output_path = os.path.abspath(output_path)
    tmp_dir = tempfile.gettempdir()
    tmp_ass_name = f"dreamer_sub_{uuid.uuid4().hex[:10]}.ass"
    tmp_ass = os.path.join(tmp_dir, tmp_ass_name)
    with open(tmp_ass, "w", encoding="utf-8-sig") as f:
        f.write(ass_content)

    is_bg_video = abs_visual_path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm"))
    if (not is_bg_video) and bg_motion and (not is_bg_motion_static(bg_motion)):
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
    if is_bg_video:
        from core.hdr import repair

        chain = repair(abs_visual_path).rstrip(",")
        if chain:
            vf_parts.append(chain)
    else:
        vf_parts[:0] = _flatten_filters(abs_visual_path)
    dim_clamped = max(0, min(75, int(bg_dim_pct)))
    if dim_clamped > 0:
        factor = max(0.2, 1.0 - dim_clamped / 100.0)
        vf_parts.append(f"lutrgb=r='val*{factor:.2f}':g='val*{factor:.2f}':b='val*{factor:.2f}'")
    vf_parts.append(f"ass='{tmp_ass_name}'")

    af_chain: List[str] = []
    if clip_dur is not None and clip_dur > 0:
        if start_sec > 0.0:
            af_chain.append(f"atrim=start={max(0.0, start_sec):.4f}:duration={clip_dur:.4f},asetpts=PTS-STARTPTS")
        else:
            af_chain.append(f"atrim=duration={clip_dur:.4f},asetpts=PTS-STARTPTS")
    if enable_loudnorm:
        from core.render_engine import _build_loudnorm_filter
        ln_start = max(0.0, start_sec) if (clip_dur is not None and clip_dur > 0) else 0.0
        ln_dur = float(clip_dur) if (clip_dur is not None and clip_dur > 0) else max(0.5, float(duration))
        af_chain.append(_build_loudnorm_filter(audio_path, ln_start, ln_dur, target_sr=48000))
    if fade_sec > 0.05 and duration > fade_sec * 2.0 + 0.4:
        fd = min(fade_sec, duration * 0.25)
        out_st = max(fd, duration - fd)
        vf_parts.append(f"fade=t=in:st=0:d={fd:.2f},fade=t=out:st={out_st:.2f}:d={fd:.2f}")
        af_chain.append(f"afade=t=in:st=0:d={fd:.2f},afade=t=out:st={out_st:.2f}:d={fd:.2f}")
    af_args: List[str] = ["-af", ",".join(af_chain)] if af_chain else []

    vf_parts.append(TO_BT709)
    vf_chain = ",".join(vf_parts)

    if clip_dur is not None and clip_dur > 0:
        if is_bg_video:
            # Trim the looped video clock before drawing clip-relative ASS cues.
            offset = 0.0 if clip_relative_background else max(0.0, start_sec)
            if offset:
                vf_chain = f"trim=start={offset:.4f},setpts=PTS-STARTPTS," + vf_chain
            input_args = ["-stream_loop", "-1", "-t", f"{offset + clip_dur:.3f}", "-i", abs_visual_path]
        else:
            input_args = ["-loop", "1", "-framerate", str(fps), "-t", f"{clip_dur:.3f}", "-i", abs_visual_path]
        input_args += ["-i", abs_audio_path]
    else:
        input_args = ["-stream_loop", "-1", "-i", abs_visual_path] if is_bg_video else ["-loop", "1", "-framerate", str(fps), "-i", abs_visual_path]
        input_args += ["-i", abs_audio_path]

    def _build_cmd(codec: str) -> List[str]:
        hq = is_high_quality_mode(quality_mode)
        if codec == "h264_nvenc":
            enc_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20" if hq else "25"]
        else:
            preset = "veryfast" if hq else "ultrafast"
            crf = "19" if hq else "23"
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
            "-ar", "48000",
            "-shortest",
            "-movflags", "+faststart",
            abs_output_path,
        ]
        return cmd

    def _run_ffmpeg(cmd: List[str]) -> Tuple[int, str]:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            cmd,
            cwd=tmp_dir,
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
        with proc:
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
        return proc.returncode, "\n".join(err_tail)

    try:
        if progress_callback:
            progress_callback(2.0, "⚡ 啟動 FFmpeg 極速純字幕燒錄引擎...")
        codecs_to_try = ["h264_nvenc", "libx264"] if use_gpu else ["libx264"]
        last_err = ""
        for codec in codecs_to_try:
            rc, err = _run_ffmpeg(_build_cmd(codec))
            if rc == 0:
                from core.render_engine import verify_rendered_mp4
                verify_rendered_mp4(output_path, expected_duration=duration, visual_path=visual_path or "",
                                    audio_path=audio_path, audio_start=start_sec if clip_dur else 0.0)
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
    tmp_ass_name = f"dreamer_prev_{uid}.ass"
    tmp_ass = os.path.join(tmp_dir, tmp_ass_name)
    tmp_mp4 = os.path.join(tmp_dir, f"dreamer_preview_15s_{uid}.mp4")

    with open(tmp_ass, "w", encoding="utf-8-sig") as f:
        f.write(ass_content)

    vf_parts = [
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
        "fps=24",
    ]
    if visual_path and visual_path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
        from core.hdr import repair

        chain = repair(os.path.abspath(visual_path)).rstrip(",")
        if chain:
            vf_parts.append(chain)
    elif visual_path:
        vf_parts[:0] = _flatten_filters(visual_path)
    dim_clamped = max(0, min(75, int(bg_dim_pct)))
    if dim_clamped > 0:
        factor = max(0.2, 1.0 - dim_clamped / 100.0)
        vf_parts.append(f"lutrgb=r='val*{factor:.2f}':g='val*{factor:.2f}':b='val*{factor:.2f}'")
    vf_parts.append(f"ass='{tmp_ass_name}'")

    af_args: List[str] = []
    if fade_sec > 0.05 and clip_dur > fade_sec * 2.0 + 0.4:
        fd = min(fade_sec, clip_dur * 0.25)
        out_st = max(fd, clip_dur - fd)
        vf_parts.append(f"fade=t=in:st=0:d={fd:.2f},fade=t=out:st={out_st:.2f}:d={fd:.2f}")
        af_args = ["-af", f"afade=t=in:st=0:d={fd:.2f},afade=t=out:st={out_st:.2f}:d={fd:.2f}"]

    vf_chain = ",".join(vf_parts)

    abs_audio_path = os.path.abspath(audio_path)
    abs_visual_path = os.path.abspath(visual_path) if visual_path else ""
    is_bg_video = bool(abs_visual_path) and os.path.exists(abs_visual_path) and abs_visual_path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm"))
    has_visual = bool(abs_visual_path) and os.path.exists(abs_visual_path)
    if is_bg_video:
        in_args = ["-stream_loop", "-1", "-ss", f"{max(0.0, start_sec):.2f}", "-t", f"{clip_dur:.2f}", "-i", abs_visual_path]
    elif has_visual:
        in_args = ["-loop", "1", "-framerate", "24", "-t", f"{clip_dur:.2f}", "-i", abs_visual_path]
    else:
        in_args = ["-f", "lavfi", "-i", f"color=c=#0D1120:s={width}x{height}:r=24:d={clip_dur:.2f}"]

    in_args += ["-ss", f"{max(0.0, start_sec):.2f}", "-t", f"{clip_dur:.2f}", "-i", abs_audio_path]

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
        cwd=tmp_dir,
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
_MODEL_CACHE: Dict[Tuple[str, str, str], object] = {}
_LAST_ALIGN_DEVICE: str = "cpu (int8)"
_CUDA_DISABLED: bool = False


def _is_vram_oom_error(exc: Exception) -> bool:
    """判斷是否為暫時性顯存不足（OOM），與永久性 CUDA DLL 缺失區隔。"""
    msg = str(exc or "").lower()
    return "out of memory" in msg or "cudaerrormemoryallocation" in msg


def _is_cuda_runtime_error(exc: Exception) -> bool:
    """判斷是否為 CUDA / cuBLAS / cuDNN 動態庫缺失或顯存不足等推論期 GPU 錯誤。"""
    msg = str(exc or "").lower()
    return any(tok in msg for tok in ("cublas", "cudnn", "cuda", "out of memory", "curand", "cufft", "nvrtc"))


def _evict_cuda_models() -> None:
    """釋放快取中的所有 CUDA 模型並回收顯存。"""
    import gc
    for k in [k for k in list(_MODEL_CACHE.keys()) if len(k) >= 3 and k[2] == "cuda"]:
        _MODEL_CACHE.pop(k, None)
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _probe_cuda_model_inference(model) -> None:
    """
    載入 CUDA 模型後立刻用 0.5 秒靜音執行一次極短推論測試：
    確保 cublas64_12.dll / cuDNN 在真實推論階段不會延遲崩潰；若失敗立刻拋出異常退回 CPU。
    """
    silent = np.zeros(8000, dtype=np.float32)
    model.transcribe(silent, language="en", verbose=None, beam_size=1, vad_filter=False)


def _load_alignment_model(
    model_size: str = "small",
    backend: str = "faster-whisper",
    progress_callback: Optional[Callable[[float, str], None]] = None,
    force_cpu: bool = False,
):
    global _LAST_ALIGN_DEVICE, _CUDA_DISABLED
    import stable_whisper
    from core.hardware import choose_align_device_and_compute

    if force_cpu or _CUDA_DISABLED:
        device, compute_type, dev_badge = "cpu", "int8", "⚙️ CPU int8"
    else:
        device, compute_type, dev_badge = choose_align_device_and_compute(model_size)

    key = (backend, model_size, device)
    if key in _MODEL_CACHE:
        _LAST_ALIGN_DEVICE = f"{device} ({compute_type})"
        return _MODEL_CACHE[key]

    def _try_load_fw(dev: str, ctype: str, local_only: bool):
        if not local_only:
            # 確保線上首次下載 Whisper 模型時不會被先前殘留的 HF_HUB_OFFLINE=1 擋住
            _set_hf_offline_mode(False)
        m = stable_whisper.load_faster_whisper(
            model_size,
            device=dev,
            compute_type=ctype,
            local_files_only=local_only,
        )
        if dev == "cuda":
            _probe_cuda_model_inference(m)
        return m

    if backend == "faster-whisper":
        cached = is_whisper_model_cached(model_size)
        if cached:
            if progress_callback:
                progress_callback(18.0, f"⚡ 離線秒載 AI 模型 ({model_size} · {dev_badge})...")
            try:
                model = _try_load_fw(device, compute_type, local_only=True)
                _MODEL_CACHE[key] = model
                _LAST_ALIGN_DEVICE = f"{device} ({compute_type})"
                return model
            except Exception as exc:
                if device == "cuda" and _is_cuda_runtime_error(exc):
                    _evict_cuda_models()
                    if not _is_vram_oom_error(exc):
                        _CUDA_DISABLED = True
                    logger.warning("CUDA 載入或推論探針失敗 (%s)，改用 CPU int8：%s", model_size, exc, exc_info=True)
                    try:
                        model = _try_load_fw("cpu", "int8", local_only=True)
                        _MODEL_CACHE[(backend, model_size, "cpu")] = model
                        _LAST_ALIGN_DEVICE = "cpu (int8)"
                        return model
                    except Exception:
                        logger.warning("CPU 離線快取載入 (%s) 失敗，將嘗試線上載入", model_size, exc_info=True)
                else:
                    logger.warning("本機離線快取載入模型 (%s) 失敗，將嘗試線上載入：%s", model_size, exc)

        if progress_callback:
            progress_callback(18.0, f"首次下載 AI 模型 ({model_size} · {dev_badge})（僅需一次，之後離線秒開）...")
        try:
            model = _try_load_fw(device, compute_type, local_only=False)
            _MODEL_CACHE[key] = model
            _LAST_ALIGN_DEVICE = f"{device} ({compute_type})"
            return model
        except Exception as exc:
            if device == "cuda" and _is_cuda_runtime_error(exc):
                _evict_cuda_models()
                if not _is_vram_oom_error(exc):
                    _CUDA_DISABLED = True
                logger.warning("CUDA 線上載入或探針失敗 (%s)，退回 CPU int8：%s", model_size, exc, exc_info=True)
                model = _try_load_fw("cpu", "int8", local_only=False)
                _MODEL_CACHE[(backend, model_size, "cpu")] = model
                _LAST_ALIGN_DEVICE = "cpu (int8)"
                return model
            raise
    else:
        model = stable_whisper.load_model(model_size, device="cpu")
        _LAST_ALIGN_DEVICE = "cpu"

    _MODEL_CACHE[key] = model
    return model


# OpenCC 繁簡轉換（優先使用 tw2s / s2tw 正確處理台灣繁體與一對多字，未安裝時自動退回潔淨內建備援表）
try:
    import opencc as _opencc_mod
    _OPENCC_T2S = _opencc_mod.OpenCC("tw2s")
    _OPENCC_S2TW = _opencc_mod.OpenCC("s2tw")
except Exception:
    _OPENCC_T2S = None
    _OPENCC_S2TW = None

# 潔淨去重版一對一繁簡對照備援字典（零外部依賴、修正 滿→满 與常見一對多字）
_T2S_PAIRS = (
    "萬万 與与 業业 叢丛 東东 絲丝 丟丢 兩两 嚴严 喪丧 個个 豐丰 臨临 為为 麗丽 舉举 麼么 義义 烏乌 樂乐 習习 鄉乡 書书 買买 亂乱 "
    "爭争 於于 虧亏 雲云 亞亚 產产 親亲 億亿 僅仅 從从 儀仪 們们 價价 眾众 優优 夥伙 會会 傘伞 偉伟 傳传 傷伤 倫伦 偽伪 體体 餘余 "
    "傭佣 來来 俠侠 侶侣 偵侦 側侧 僑侨 係系 倉仓 債债 傾倾 備备 僕仆 儉俭 儘尽 儲储 兒儿 黨党 蘭兰 關关 興兴 養养 獸兽 內内 冊册 "
    "寫写 軍军 農农 沖冲 決决 況况 涼凉 凍冻 凜凛 幾几 鳳凤 憑凭 凱凯 擊击 劃划 劉刘 則则 剛刚 創创 刪删 劑剂 剝剥 劇剧 劍剑 辦办 "
    "務务 動动 勵励 勁劲 勞劳 勢势 勳勋 勸劝 匯汇 區区 醫医 華华 協协 單单 賣卖 盧卢 衛卫 卻却 廠厂 廳厅 歷历 厲厉 壓压 厭厌 廁厕 "
    "廂厢 廈厦 廚厨 參参 發发 變变 敘叙 疊叠 葉叶 號号 嘆叹 嗎吗 聽听 啟启 吳吴 員员 嗚呜 詠咏 響响 啞哑 嘩哗 喚唤 問问 喬乔 噴喷 "
    "嘗尝 囉啰 團团 園园 圍围 國国 圖图 圓圆 聖圣 場场 壞坏 塊块 堅坚 壇坛 壩坝 墳坟 墜坠 壘垒 執执 墮堕 報报 塗涂 塵尘 壟垄 壽寿 "
    "夠够 夢梦 頭头 夾夹 奪夺 奮奋 獎奖 奧奥 妝妆 婦妇 媽妈 嬌娇 嬰婴 孫孙 學学 實实 寧宁 寶宝 寵宠 審审 憲宪 寬宽 賓宾 寢寝 對对 "
    "尋寻 導导 爾尔 盡尽 層层 屆届 屬属 歲岁 豈岂 崗岗 嵐岚 島岛 嶺岭 峽峡 幣币 帥帅 師师 帳帐 帶带 幟帜 幫帮 幹干 廣广 莊庄 慶庆 "
    "廟庙 龐庞 廢废 庫库 開开 異异 棄弃 張张 彌弥 彎弯 彈弹 強强 歸归 當当 錄录 徑径 後后 復复 徵征 徹彻 憶亿 態态 總总 戀恋 恆恒 "
    "懇恳 惡恶 惱恼 悅悦 懸悬 憫悯 驚惊 愛爱 慘惨 慣惯 慮虑 憂忧 憊惫 憐怜 應应 懲惩 懶懒 懷怀 懺忏 懼惧 懾慑 戲戏 戰战 撲扑 擴扩 "
    "掃扫 揚扬 擾扰 撫抚 拋抛 搶抢 護护 擬拟 攏拢 揀拣 擁拥 攔拦 擰拧 撥拨 擇择 掛挂 摯挚 攣挛 擠挤 揮挥 撈捞 損损 撿捡 換换 搗捣 "
    "據据 掙挣 採采 擲掷 攜携 攝摄 擺摆 搖摇 攤摊 撐撑 擔担 擱搁 攪搅 攬揽 敵敌 斂敛 數数 齋斋 斷断 無无 舊旧 顯显 晉晋 曬晒 曉晓 "
    "暫暂 暢畅 曆历 曇昙 術术 機机 殺杀 雜杂 權权 條条 楊杨 傑杰 極极 構构 楓枫 櫃柜 標标 棟栋 欄栏 樹树 棲栖 樣样 檔档 橋桥 樺桦 "
    "樁桩 檢检 棗枣 樓楼 榮荣 盤盘 槍枪 橫横 檻槛 歡欢 歐欧 殲歼 殘残 殞陨 殤伤 殯殡 殼壳 毀毁 畢毕 氣气 氫氢 漢汉 湯汤 溝沟 沒没 "
    "淚泪 瀉泻 潑泼 澤泽 潔洁 灑洒 淺浅 漿浆 澆浇 濁浊 測测 濟济 瀏浏 渾浑 濃浓 湧涌 濤涛 漲涨 澀涩 淨净 淪沦 淵渊 漬渍 漸渐 漁渔 "
    "滲渗 溫温 灣湾 濕湿 潰溃 濺溅 準准 滅灭 濾滤 濫滥 濱滨 灘滩 滾滚 漣涟 潛潜 潤润 瀾澜 瀕濒 瀟潇 燈灯 靈灵 災灾 燦灿 爐炉 燉炖 "
    "點点 煉炼 熾炽 爍烁 爛烂 燭烛 煙烟 煩烦 燒烧 熱热 燙烫 營营 爺爷 牆墙 犧牺 狀状 猶犹 獨独 狹狭 獅狮 獄狱 獵猎 豬猪 貓猫 獻献 "
    "獲获 瑪玛 環环 現现 瑣琐 瑤瑶 瑩莹 瓊琼 電电 畫画 療疗 瘋疯 瘡疮 癒愈 癢痒 癱瘫 皺皱 監监 睜睁 瞭了 矚瞩 矯矫 礦矿 碼码 磚砖 "
    "礫砾 礎础 碩硕 確确 礙碍 禮礼 祿禄 禪禅 禍祸 禦御 種种 稱称 稅税 穩稳 穀谷 積积 穎颖 穢秽 穫获 窮穷 竊窃 窯窑 窩窝 窺窥 豎竖 "
    "競竞 筆笔 箋笺 籠笼 築筑 篩筛 箏筝 籌筹 簽签 簡简 節节 範范 篤笃 簫箫 簾帘 籃篮 籤签 類类 糧粮 糾纠 紀纪 約约 紅红 納纳 紐纽 "
    "純纯 紗纱 紙纸 級级 紛纷 紡纺 緊紧 細细 紳绅 紹绍 終终 組组 結结 絕绝 絞绞 絡络 給给 絨绒 統统 絳绛 繪绘 綁绑 經经 綜综 綠绿 "
    "維维 綱纲 網网 綴缀 綸纶 綺绮 綻绽 綽绰 綾绫 綿绵 緋绯 緒绪 線线 緝缉 締缔 緣缘 編编 緩缓 緬缅 緯纬 練练 緻致 縛缚 縣县 縫缝 "
    "縮缩 縱纵 縷缕 績绩 繃绷 織织 繕缮 繞绕 繳缴 繩绳 繭茧 繹译 繼继 羅罗 罰罚 罷罢 罵骂 羈羁 羨羡 翹翘 職职 聯联 聞闻 聰聪 聲声 "
    "聳耸 肅肃 腸肠 膚肤 腎肾 腫肿 脹胀 脅胁 膽胆 勝胜 脈脉 脫脱 腦脑 腳脚 膩腻 騰腾 膠胶 膿脓 臉脸 臍脐 臘腊 臟脏 艦舰 艙舱 艱艰 "
    "艷艳 藝艺 蘆芦 蘋苹 莖茎 葦苇 蔥葱 蒼苍 蘇苏 薦荐 薩萨 藥药 藍蓝 蘊蕴 虜虏 處处 虛虚 蟲虫 蠻蛮 蝸蜗 蝕蚀 螢萤 蟬蝉 蟻蚁 蠅蝇 "
    "蠍蝎 蠟蜡 蠱蛊 蠶蚕 衝冲 補补 襯衬 襪袜 裝装 襲袭 裡里 製制 複复 褲裤 襖袄 見见 觀观 規规 覓觅 視视 覽览 覺觉 觸触 訂订 計计 "
    "訊讯 討讨 訓训 託托 記记 訛讹 訝讶 訟讼 訣诀 訪访 設设 許许 訴诉 診诊 註注 證证 評评 詛诅 識识 詐诈 詞词 詔诏 譯译 試试 詩诗 "
    "誠诚 誅诛 話话 誕诞 詢询 詣诣 該该 詳详 詫诧 誇夸 誌志 認认 誘诱 語语 誡诫 誣诬 誤误 說说 誦诵 誨诲 誰谁 課课 誼谊 調调 諂谄 "
    "談谈 請请 諒谅 論论 諭谕 諮咨 諱讳 諳谙 諧谐 諫谏 諷讽 諸诸 諺谚 諾诺 謀谋 謁谒 謂谓 謄誊 謊谎 謎谜 謝谢 謠谣 謗谤 謙谦 講讲 "
    "謹谨 謾谩 譎谲 譏讥 譚谭 譜谱 議议 譴谴 譽誉 讀读 讓让 讚赞 貝贝 貞贞 負负 財财 貢贡 貧贫 貨货 販贩 貪贪 貫贯 責责 貯贮 貳贰 "
    "貴贵 貶贬 貸贷 費费 貼贴 貽贻 貿贸 賀贺 賂赂 賃赁 賄贿 資资 賈贾 賊贼 賑赈 賒赊 賜赐 賞赏 賠赔 賢贤 賤贱 賦赋 質质 賬账 賭赌 "
    "賴赖 賺赚 購购 賽赛 贊赞 贈赠 贏赢 趙赵 趕赶 趨趋 跡迹 踐践 蹤踪 躍跃 蹟迹 躋跻 軀躯 車车 軋轧 軌轨 軒轩 軟软 轉转 輪轮 轟轰 "
    "輕轻 載载 轎轿 較较 輔辅 輛辆 輩辈 輝辉 輯辑 輸输 輻辐 轍辙 輿舆 辭辞 辯辩 邊边 遼辽 達达 遷迁 過过 邁迈 運运 還还 這这 進进 "
    "遠远 違违 連连 遲迟 適适 選选 遜逊 遞递 遙遥 遺遗 邇迩 邏逻 郵邮 鄰邻 鄭郑 醜丑 醬酱 釀酿 釁衅 釋释 針针 釣钓 鈕钮 鈣钙 鈍钝 "
    "鈔钞 鐘钟 鈉钠 鋼钢 鈴铃 鑰钥 欽钦 鉤钩 鈺钰 錢钱 鉗钳 鑽钻 鉀钾 鐵铁 鉑铂 鉛铅 鉚铆 銘铭 銜衔 銷销 銹锈 鋒锋 鋤锄 鋁铝 鋅锌 "
    "銳锐 鋪铺 銀银 鑄铸 鏈链 鎖锁 鍋锅 錯错 錨锚 錫锡 鑼锣 錘锤 錦锦 錠锭 鍵键 鋸锯 錳锰 鍍镀 鍛锻 鎮镇 鏡镜 鐸铎 鑑鉴 鑒鉴 鑲镶 "
    "長长 門门 閃闪 閉闭 闖闯 閏闰 閑闲 間间 悶闷 閘闸 鬧闹 閨闺 閩闽 閥阀 閣阁 閱阅 閹阉 閻阎 闡阐 闊阔 闌阑 闔阖 闕阙 闢辟 隊队 "
    "階阶 陣阵 陰阴 陳陈 陸陆 陽阳 隕陨 際际 隨随 險险 隱隐 隸隶 隻只 雖虽 雙双 雞鸡 離离 難难 霧雾 靂雳 靜静 韋韦 韌韧 韓韩 韻韵 "
    "頁页 頂顶 頃顷 項项 順顺 須须 頑顽 顧顾 頓顿 頒颁 頌颂 預预 顱颅 領领 頗颇 頸颈 頻频 顆颗 題题 額额 顏颜 願愿 顛颠 風风 飄飘 "
    "飆飙 飛飞 飢饥 飯饭 飲饮 飼饲 飽饱 飾饰 餃饺 餅饼 餌饵 餚肴 館馆 饋馈 餡馅 饒饶 餓饿 馬马 馭驭 馴驯 馳驰 驅驱 駁驳 駐驻 駕驾 "
    "駒驹 駝驼 駿骏 騎骑 騙骗 騷骚 騾骡 驕骄 驗验 驛驿 驟骤 驢驴 髮发 鬆松 鬍胡 鬥斗 鬱郁 魚鱼 魯鲁 鮮鲜 鯉鲤 鯨鲸 鱷鳄 鳥鸟 鳴鸣 "
    "鴨鸭 鴻鸿 鵝鹅 鶴鹤 鷹鹰 鷺鹭 鹼碱 鹽盐 麥麦 麵面 黃黄 齊齐 齒齿 齡龄 龍龙 龜龟 滿满 著着 乾干"
)
_T2S_TABLE = str.maketrans({pair[0]: pair[1] for pair in _T2S_PAIRS.split() if len(pair) == 2})
_S2T_FALLBACK_MAP: Dict[str, str] = {}
for _p in _T2S_PAIRS.split():
    if len(_p) == 2 and _p[1] not in _S2T_FALLBACK_MAP:
        _S2T_FALLBACK_MAP[_p[1]] = _p[0]
_S2T_TABLE = str.maketrans(_S2T_FALLBACK_MAP)


def to_traditional_zh(text: str) -> str:
    """將 AI 辨識出的簡體中文平滑轉成台灣繁體中文（保留英日韓與標點）。"""
    if not text:
        return ""
    if _OPENCC_S2TW is not None:
        try:
            return _OPENCC_S2TW.convert(text)
        except Exception:
            logger.warning("OpenCC s2tw 轉換異常，改用內建簡繁備援表", exc_info=True)
    return text.translate(_S2T_TABLE)


_PHONE_CACHE: Dict[str, str] = {}
_PYPINYIN_FN = None
_PYPINYIN_INIT = False


def _char_to_phonetic_key(ch: str) -> str:
    """
    將單一字元轉為歌唱模糊拼音鍵（僅轉換漢字，英數／假名／韓文原樣保留）：
    合併歌唱中極易混淆的平翹舌與前後鼻音（zh/z, ch/c, sh/s, ang/an, eng/en, ing/in），
    讓 Whisper 同音異字（如「這身霓裳→這是你傷」「看這盛世→看著紳士」）能精準命中錨點。
    """
    global _PYPINYIN_FN, _PYPINYIN_INIT
    if ch in _PHONE_CACHE:
        return _PHONE_CACHE[ch]
    if not ("\u4e00" <= ch <= "\u9fff"):
        _PHONE_CACHE[ch] = ch
        return ch
    if not _PYPINYIN_INIT:
        _PYPINYIN_INIT = True
        try:
            import warnings as _w
            with _w.catch_warnings():
                _w.filterwarnings("ignore", category=DeprecationWarning, module=r"pypinyin")
                from pypinyin import Style, lazy_pinyin
            _PYPINYIN_FN = lambda c: lazy_pinyin(c, style=Style.NORMAL, errors="default")
        except Exception:
            _PYPINYIN_FN = None
    if _PYPINYIN_FN is None:
        _PHONE_CACHE[ch] = ch
        return ch
    try:
        py_list = _PYPINYIN_FN(ch)
        py = (py_list[0] if py_list else ch).lower().strip()
        if not py:
            py = ch
        else:
            if py.startswith(("zh", "ch", "sh")):
                py = py[0] + py[2:]
            if py.endswith(("ang", "eng", "ing")):
                py = py[:-1]
    except Exception:
        py = ch
    _PHONE_CACHE[ch] = py
    return py


def _text_to_phonetic_seq(norm_text: str) -> List[str]:
    return [_char_to_phonetic_key(ch) for ch in norm_text]


def _normalize_for_match(text: str) -> str:
    """正規化文字供繁簡容錯與無標點模糊比對（優先 OpenCC tw2s，並輔以內建表）。"""
    if not text:
        return ""
    s = text.lower()
    if _OPENCC_T2S is not None:
        try:
            s = _OPENCC_T2S.convert(s)
        except Exception:
            logger.warning("OpenCC 轉換異常，改用內建繁簡備援表", exc_info=True)
            s = s.translate(_T2S_TABLE)
    else:
        s = s.translate(_T2S_TABLE)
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


def _is_unhealthy_aligned_line(it: Dict) -> bool:
    """判斷單句強制對齊結果是否明顯坍塌或極低信心（壓成零時長／無有效字長／機率近零）。"""
    dur = float(it.get("end", 0.0)) - float(it.get("start", 0.0))
    act_d = float(it.get("_active_dur", dur))
    prob = float(it.get("_prob", 0.5))
    return dur <= 0.14 or act_d <= 0.05 or prob < 0.035


def _detect_alignment_collapse(aligned_lines: List[Dict], full_lines: List[str], duration: float) -> Optional[int]:
    """
    嚴謹偵測強制對齊是否發生「真正的結構性斷鏈／尾端坍塌／長前奏誤對齊」：
    注意：歌唱人聲在 Whisper 中的 token 機率原本就偏低（0.05~0.20 仍可精準對軸），
    因此絕不可單純因為 _prob 偏低就誤判坍塌而丟棄原本精準的 model.align() 結果！
    但一旦偵測到真正坍塌，會往回檢查安全前綴是否也已受長前奏污染，避免把錯在前奏的句子當成 safe_prefix！
    """
    n_expected = len(full_lines)
    n_got = len(aligned_lines)
    if n_got == 0:
        return 0

    raw_break: Optional[int] = None
    if n_got < n_expected:
        raw_break = max(0, n_got - 2)

    # 1. 尾端坍塌：>= 3 句擠在音訊最後 1.5 秒內
    if raw_break is None:
        near_eof_indices = [i for i, it in enumerate(aligned_lines) if it["start"] >= max(0.0, duration - 1.5)]
        if len(near_eof_indices) >= 3:
            raw_break = max(0, near_eof_indices[0] - 1)

    # 2. 連續 >= 3 句時間點擠成同一秒或有效時長幾乎歸零（真正的卡點坍塌）
    if raw_break is None:
        dup_streak = 0
        for i in range(n_got - 1):
            s_cur = aligned_lines[i]["start"]
            e_cur = aligned_lines[i]["end"]
            s_nxt = aligned_lines[i + 1]["start"]
            act_d = float(aligned_lines[i].get("_active_dur", 1.0))
            if (s_nxt - s_cur) <= 0.05 or (e_cur - s_cur) <= 0.06 or act_d <= 0.03:
                dup_streak += 1
                if dup_streak >= 3:
                    raw_break = max(0, i - 3)
                    break
            else:
                dup_streak = 0

    # 3. 超大異常拉長（>24s）後緊接極短壓扁句或片尾擠壓
    if raw_break is None:
        for i, it in enumerate(aligned_lines[:-1]):
            dur_i = it["end"] - it["start"]
            if dur_i > 24.0:
                nxt_dur = aligned_lines[i + 1]["end"] - aligned_lines[i + 1]["start"]
                if nxt_dur < 0.20 or aligned_lines[i + 1]["start"] >= duration - 2.0:
                    raw_break = max(0, i - 1)
                    break

    # 4. 整體崩潰比例過高（例如長前奏造成 >= 30% 以上句子壓扁或極低信心）
    if raw_break is None and n_got >= 6:
        bad_indices = [i for i, it in enumerate(aligned_lines) if _is_unhealthy_aligned_line(it)]
        if len(bad_indices) >= max(3, int(n_got * 0.30)):
            raw_break = max(0, bad_indices[0] - 1)

    if raw_break is None:
        return None

    # 往回檢查安全前綴：只要前綴內出現坍塌／極低信心句，代表長前奏已污染前半段，退回最早壞句之前（或直接從 0 開始全曲修復）
    first_bad_in_prefix = next((i for i in range(raw_break) if _is_unhealthy_aligned_line(aligned_lines[i])), None)
    if first_bad_in_prefix is not None:
        raw_break = max(0, first_bad_in_prefix - 1)
    if raw_break < 2:
        return 0
    return raw_break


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
    asr_phones = _text_to_phonetic_seq(asr_str)
    N = len(asr_str)
    M = len(rem_primary_lines)
    if N == 0 or M == 0:
        return [None] * M

    # 建立字元＋拼音雙反查索引（同時支援精準同字與中文同音異字錨定）
    char_pos: Dict[str, List[int]] = {}
    phone_pos: Dict[str, List[int]] = {}
    for idx, ch in enumerate(asr_str):
        char_pos.setdefault(ch, []).append(idx)
        ph = asr_phones[idx]
        phone_pos.setdefault(ph, []).append(idx)

    # 2. 為每一行歌詞尋找高相似度候選區間 [(char_s, char_e, score), ...]
    norm_lines = [_normalize_for_match(ln) for ln in rem_primary_lines]
    phone_lines = [_text_to_phonetic_seq(q) for q in norm_lines]
    candidates_per_line: List[List[Tuple[int, int, float]]] = []

    for i, q in enumerate(norm_lines):
        L = len(q)
        if L == 0:
            candidates_per_line.append([])
            continue
        q_phones = phone_lines[i]
        has_han = any("\u4e00" <= ch <= "\u9fff" for ch in q)

        # 投票找出 ASR 中可能出現此句的起始偏移（精準字元權重 2、同音拼音權重 1）
        vote_buckets: Dict[int, int] = {}
        for qi, ch in enumerate(q):
            for p in char_pos.get(ch, ()):
                est_start = max(0, p - qi)
                bucket = est_start // 3
                vote_buckets[bucket] = vote_buckets.get(bucket, 0) + 2
            if has_han and ("\u4e00" <= ch <= "\u9fff"):
                for p in phone_pos.get(q_phones[qi], ()):
                    est_start = max(0, p - qi)
                    bucket = est_start // 3
                    vote_buckets[bucket] = vote_buckets.get(bucket, 0) + 1

        if not vote_buckets:
            candidates_per_line.append([])
            continue

        # 取得票最高的候選起點（涵蓋重複副歌的多個出現位置）
        top_buckets = sorted(vote_buckets.items(), key=lambda x: x[1], reverse=True)[:20]
        raw_cands: List[Tuple[int, int, float]] = []
        win_len = max(L + 4, int(L * 1.45) + 3)

        for bucket, votes in top_buckets:
            if votes < max(2, int(L * 0.35)):
                continue
            s0 = max(0, bucket * 3 - 2)
            e0 = min(N, s0 + win_len)
            sub = asr_str[s0:e0]
            if not sub:
                continue

            best_cand_for_win: Optional[Tuple[int, int, float]] = None

            # (A) 精準字元比對
            sm = difflib.SequenceMatcher(None, q, sub, autojunk=False)
            blocks = [b for b in sm.get_matching_blocks() if b.size > 0]
            if blocks:
                matched_chars = sum(b.size for b in blocks)
                recall = matched_chars / L
                if recall >= 0.38:
                    span_s = s0 + blocks[0].b
                    span_e = s0 + blocks[-1].b + blocks[-1].size
                    span_len = max(1, span_e - span_s)
                    if span_len <= max(L * 2.2, L + 10):
                        f1 = (2.0 * matched_chars) / (L + span_len)
                        score = 0.55 * recall + 0.45 * f1
                        if score >= 0.44:
                            best_cand_for_win = (span_s, span_e, score)

            # (B) 中文拼音模糊聲韻比對（救回古風／說唱同音異字，例如「這身霓裳→這是你傷」）
            if has_han and L >= 2:
                sub_phones = asr_phones[s0:e0]
                sm_p = difflib.SequenceMatcher(None, q_phones, sub_phones, autojunk=False)
                p_blocks = [b for b in sm_p.get_matching_blocks() if b.size > 0]
                if p_blocks:
                    matched_p = sum(b.size for b in p_blocks)
                    recall_p = matched_p / L
                    min_rec_p = 0.70 if L <= 3 else 0.50
                    if recall_p >= min_rec_p:
                        ps = s0 + p_blocks[0].b
                        pe = s0 + p_blocks[-1].b + p_blocks[-1].size
                        p_span_len = max(1, pe - ps)
                        if p_span_len <= max(L * 2.0, L + 8):
                            f1_p = (2.0 * matched_p) / (L + p_span_len)
                            score_p = (0.55 * recall_p + 0.45 * f1_p) * 0.94
                            if score_p >= 0.50 and (best_cand_for_win is None or score_p > best_cand_for_win[2]):
                                best_cand_for_win = (ps, pe, score_p)

            if best_cand_for_win is not None:
                raw_cands.append(best_cand_for_win)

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
    first_asr_vocal_t = min((ws for _, ws, _ in asr_words), default=prefix_end) if asr_words else prefix_end
    last_asr_vocal_t = max((we for _, _, we in asr_words), default=duration) if asr_words else duration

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

    # 關鍵修復：對前後有錨點（或避開長前奏的開頭人聲區段）的未匹配孤島，直接用 model.align() 在精準邊界視窗內局部強制對齊救回！
    idx_isl = 0
    while idx_isl < M:
        if recovered[idx_isl] is not None:
            idx_isl += 1
            continue
        end_isl = idx_isl
        while end_isl + 1 < M and recovered[end_isl + 1] is None:
            end_isl += 1
        cnt_isl = end_isl - idx_isl + 1

        if idx_isl > 0 and recovered[idx_isl - 1] is not None:
            w_s = max(0.0, float(recovered[idx_isl - 1]["end"]) - 0.5)
        elif not good_prefix:
            # 避開長前奏：從 ASR 實際偵測到的最早人聲前 1.5 秒起算
            w_s = max(0.0, float(first_asr_vocal_t) - 1.5)
        else:
            w_s = max(0.0, float(prefix_end) - 0.5)

        if end_isl + 1 < M and recovered[end_isl + 1] is not None:
            w_e = min(duration, float(recovered[end_isl + 1]["start"]) + 0.5)
        else:
            w_e = min(duration, max(w_s + 2.0, float(last_asr_vocal_t) + 2.0))

        # 只要視窗合理且至少有一端錨定（或確實偵測到人聲區間），用局部 model.align() 精準救回同音異字句！
        has_valid_bound = (
            (idx_isl > 0 and recovered[idx_isl - 1] is not None)
            or (end_isl + 1 < M and recovered[end_isl + 1] is not None)
            or bool(asr_words)
        )
        if has_valid_bound and (w_e - w_s) >= max(0.8, 0.35 * cnt_isl) and cnt_isl <= 16 and hasattr(model, "align"):
            isl_primary = rem_primary_lines[idx_isl : end_isl + 1]
            isl_full = rem_full_lines[idx_isl : end_isl + 1]

            def _try_align_island(win_s: float, win_e: float) -> Optional[List[Dict]]:
                if win_e - win_s < max(0.8, 0.35 * cnt_isl):
                    return None
                try:
                    isl_res = model.align(
                        audio_16k[int(win_s * 16000) : int(win_e * 16000)],
                        "\n".join(isl_primary),
                        language=lang,
                        token_step=250,
                        original_split=True,
                        only_voice_freq=only_voice_freq and not vocal_separation,
                        suppress_silence=True,
                        suppress_word_ts=True,
                        nonspeech_skip=4.0,
                        verbose=None,
                    )
                    isl_segs = list(isl_res.segments) if (isl_res and getattr(isl_res, "segments", None)) else []
                    if len(isl_segs) == len(isl_full):
                        return _extract_aligned_segments(isl_segs, isl_full, isl_primary, time_offset=win_s)
                except Exception:
                    logger.warning("未匹配孤島局部 model.align() 救回失敗（%d..%d），將改用平滑插值", idx_isl, end_isl, exc_info=True)
                return None

            isl_aligned = _try_align_island(w_s, w_e)

            # 前奏自癒重試：若開頭孤島被前奏雜訊吸走（多句壓扁在視窗前段、且距離右邊錨點還留著大段空白），
            # 自動跳過已壓扁的前奏區段往後推進視窗重跑一次，徹底避免前 8 句被鎖死在純音樂前奏裡！
            if isl_aligned is not None and cnt_isl >= 2 and (end_isl + 1 < M and recovered[end_isl + 1] is not None):
                bad_cnt = sum(1 for it_a in isl_aligned if _is_unhealthy_aligned_line(it_a))
                max_end_a = max(float(it_a["end"]) for it_a in isl_aligned)
                trailing_gap = w_e - max_end_a
                if bad_cnt >= max(2, int(cnt_isl * 0.25)) and trailing_gap >= max(8.0, cnt_isl * 1.5):
                    retry_s = min(w_e - max(2.0, cnt_isl * 1.2), max(max_end_a + 0.5, w_e - max(cnt_isl * 4.6, 18.0)))
                    if retry_s > w_s + 2.0:
                        retry_aligned = _try_align_island(retry_s, w_e)
                        if retry_aligned is not None:
                            retry_bad = sum(1 for it_a in retry_aligned if _is_unhealthy_aligned_line(it_a))
                            if retry_bad < bad_cnt:
                                isl_aligned = retry_aligned

            if isl_aligned is not None:
                for off_k, it_a in enumerate(isl_aligned):
                    dur_a = float(it_a["end"]) - float(it_a["start"])
                    act_a = float(it_a.get("_active_dur", dur_a))
                    if dur_a > 0.14 and act_a > 0.05:
                        it_a["_unmatched"] = False
                        it_a["_rescued_local"] = True
                        recovered[idx_isl + off_k] = it_a
        idx_isl = end_isl + 1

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


def _phrase_onset(frames, rms, model_frame, last_frame, long_word):
    """Return a frame relative to the search window, or None if ambiguous."""
    peak = np.percentile(rms, 90)
    if peak < .001:
        return None
    level = rms / peak
    # A breath can be as loud as a consonant. Require sustained lower-band
    # energy shortly afterwards, but timestamp the consonant itself.
    spectrum = np.fft.rfft(frames * np.hanning(160), axis=1)
    body = np.linalg.norm(spectrum[:, 1:10], axis=1) * np.sqrt(2 / .375) / (160 * peak)
    strong = level >= .18
    candidates = []
    for j in np.flatnonzero(strong & ~np.r_[False, strong[:-1]]):
        if j < 15 or j > last_frame or j < model_frame - 150:
            continue
        if strong[j-15:j].sum() > 1 and level[j-4:j].max() >= .10:
            continue
        if strong[j:j+24].sum() < 14 or (body[j:j+25] > .13).sum() < 4:
            continue
        onset = j
        while onset > j - 8 and level[onset - 1] >= .10:
            onset -= 1
        candidates.append(int(onset) - 1)
    if candidates:
        return min(candidates, key=lambda t: abs(t - model_frame))

    # A held pickup may run directly into the lyric. Only split an unusually
    # long first token when a sustained new attack follows a clear decay.
    if long_word:
        for j in range(max(18, model_frame), min(last_frame + 1, len(body) - 19)):
            if body[j] < .18 or body[j-1] >= .18:
                continue
            before = body[j-18:j].mean()
            after = body[j:j+20]
            if (before < .10 and level[j-18:j].mean() < .28
                    and after.mean() > max(.16, before * 2.5)
                    and (after > .12).sum() >= 12):
                return j - 3
    return None


def _collapsed_words(words):
    return len(words) >= 5 and sum(w["end"] - w["start"] < .035 for w in words) >= len(words) / 2


def _repair_phrase_pairs(rows, vocals, model, language, cancel_event):
    """Recover lyrics assigned to a separate vocalise or the tail of a held note."""
    confirmed = set()
    for i, row in enumerate(rows[:-1]):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError
        following = rows[i + 1]
        prev = rows[i - 1]["end"] if i else 0
        if row["unmatched"] or following["unmatched"] or row["start"] - prev < 3:
            continue
        words = row["words"]
        gap = following["start"] - row["end"]
        collapsed = _collapsed_words(words) and gap > 3
        held = words and words[0]["end"] - row["start"] >= 1.5 and gap > 1
        if not (collapsed or held):
            continue
        center = round(row["start"] * 100)
        if collapsed:
            # Find the last quiet interval before the next line. The model
            # may have absorbed the missing lyrics into that line's first word.
            a = round(row["end"] * 100)
            z = min(len(vocals) // 160, round(following["start"] * 100))
            if z - a < 40:
                continue
            gap_frames = vocals[a*160:z*160].reshape(-1, 160)
            rms = np.sqrt(np.mean(gap_frames ** 2, axis=1))
            threshold = max(.0005, .04 * np.percentile(rms, 90))
            quiet = np.flatnonzero(np.convolve(rms, np.ones(40) / 40, "valid") < threshold)
            if not len(quiet):
                continue
            center = int(a + quiet[-1] + 40)
        lo = max(round(prev * 100), center - 400)
        hi = min(len(vocals) // 160, center + 400, round(following["end"] * 100))
        if hi - lo < 40:
            continue
        frames = vocals[lo*160:hi*160].reshape(-1, 160)
        j = _phrase_onset(frames, np.sqrt(np.mean(frames ** 2, axis=1)),
                          center - lo, center - lo + 300, bool(held))
        if j is None:
            continue
        onset = (lo + j) / 100
        if onset < row["start"] + .5 or onset >= following["start"] + .4:
            continue
        if not collapsed and onset < words[0]["end"] - .04:
            continue  # the first token alone can be adjusted
        boundary = rows[i + 2]["start"] if i + 2 < len(rows) else len(vocals) / 16000
        ws = max(prev, round(onset * 20) / 20 - (.55 if collapsed else .20))
        we = min(boundary, following["end"] + .5)
        if not 1 < we - ws < 30:
            continue
        texts = [row["text"], following["text"]]
        primary = [strip_climax_marker(split_bilingual(t)[0] or t)[0] or t for t in texts]
        try:
            result = model.align(
                vocals[round(ws * 16000):round(we * 16000)], "\n".join(primary),
                language=language, token_step=250, original_split=True, only_voice_freq=False,
                suppress_silence=True, suppress_word_ts=True, nonspeech_skip=4.0, verbose=None)
            pair = _extract_aligned_segments(result.segments, texts, primary, time_offset=ws)
        except InterruptedError:
            raise
        except Exception:
            logger.warning("起唱局部對齊失敗，保留原時間", exc_info=True)
            continue
        if len(pair) != 2 or any(_is_unhealthy_aligned_line(r) or not r["words"]
                                 or _collapsed_words(r["words"]) for r in pair):
            continue
        first, second = pair
        if (abs(first["start"] - onset) > .35 or first["words"][0]["end"] < onset + .04
                or (len(first["words"]) > 1 and first["words"][1]["start"] < onset)
                or first["end"] > second["start"] or second["end"] > boundary
                or abs(second["end"] - following["end"]) > .75):
            continue
        first["start"] = first["words"][0]["start"] = onset
        for original, replacement in zip((row, following), pair):
            for key in ("start", "end", "words"):
                original[key] = replacement[key]
        confirmed.add(i + 1)
    return confirmed


def _refine_vocal_starts(rows, vocals, window_start=0.0, confirmed=()):
    """Check phrase entrances against a 16 kHz separated stem, in song time."""
    count = len(vocals) // 160
    frames = vocals[:count * 160].reshape(count, 160)
    review = []
    for i, row in enumerate(rows):
        start, end = row["start"], row["end"]
        prev = rows[i - 1]["end"] if i else window_start
        words = row.get("words") or []
        if i + 1 in confirmed or row.get("_unmatched") or row.get("unmatched") or (i and start - prev < 3):
            continue
        if i + 1 < len(rows) and rows[i + 1]["start"] - end > 3 and _collapsed_words(words):
            review.append(i + 1)
            continue
        limit = min(end - .18, start + (4 if words else .45))
        if words:
            limit = min(limit, words[0]["end"] - .04)
        if len(words) > 1:
            limit = min(limit, words[1]["start"])
        lo = max(0, round(max(prev, start - 4) * 100))
        hi = min(count, round(min(end, limit + 2) * 100))
        if hi - lo < 30:
            continue
        region = frames[lo:hi]
        rms = np.sqrt(np.mean(region * region, axis=1))
        onset = _phrase_onset(region, rms, round(start * 100) - lo,
                              int(limit * 100) - lo, bool(words and limit - start >= 1.5))
        if onset is None:
            # The model often cuts the first word too short, so the entrance lies just behind it.
            # A clear one this close confirms the line as it is; the time itself is left alone.
            near = round(start * 100) - lo
            onset = _phrase_onset(region, rms, near, near + 30, False)
            if onset is None or abs(onset - near) > 30:
                review.append(i + 1)
            continue
        chosen = (lo + onset) / 100
        if chosen < prev or chosen > limit or abs(chosen - start) < .03:
            continue
        row["start"] = chosen
        if words:
            words[0]["start"] = chosen
    return review


def _fit_word_times(rows):
    """Keep automatic word highlights inside the line without moving its boundaries."""
    for row in rows:
        words = row.get("words") or []
        if not words or (words[0]["start"] >= row["start"] and words[-1]["end"] <= row["end"]
                         and all(w["end"] > w["start"] for w in words)
                         and all(a["end"] <= b["start"] for a, b in zip(words, words[1:]))):
            continue
        # Whisper sometimes assigns several tokens the same onset and only
        # gives the last one a duration. Share that interval among the tokens.
        i = 0
        while i < len(words):
            j = i + 1
            while j < len(words) and words[j]["start"] == words[i]["start"]:
                j += 1
            if j > i + 1:
                start = words[i]["start"]
                step = (words[j - 1]["end"] - start) / (j - i)
                for k in range(i, j):
                    words[k]["start"] = round(start + step * (k - i), 3)
                    words[k]["end"] = round(start + step * (k - i + 1), 3)
            i = j

        # Reserve space for trailing zero-length tokens such as punctuation.
        left = round(row["start"] * 1000)
        right = round(row["end"] * 1000)
        if right - left < len(words):
            continue
        minimum = min(20, (right - left) // len(words))
        for i, word in enumerate(words):
            limit = right - minimum * (len(words) - i - 1)
            start = min(limit - minimum, max(left, round(word["start"] * 1000)))
            left = min(limit, max(start + minimum, round(word["end"] * 1000)))
            word["start"], word["end"] = start / 1000, left / 1000


def align_lyrics(
    media_path: str,
    raw_lyrics: str,
    language: str = "auto",
    model_size: str = "small",
    backend: str = "faster-whisper",
    only_voice_freq: bool = True,
    vocal_separation: bool = False,
    offset_sec: float = 0.0,
    detect_missing: bool = False,
    cancel_event=None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> Dict:
    """
    使用 stable-ts 進行 AI 強制對齊（離線秒載快取 + 極速串流防斷鏈語音錨點續接 + 隨時取消）：
    - detect_missing=True 時，對齊完成後直接共用已載入的模型與音訊，自動掃描空白時段人聲，
      將漏唱歌詞依時間順序併入結果並回傳 supplemented_indices（1-based）供介面標亮審核。
    - 若 raw_lyrics 空白且 detect_missing=True，直接進入全曲 AI 聽寫模式並將結果標註於 supplemented_indices。
    """
    global _CUDA_DISABLED
    def _report(pct: float, msg: str):
        if progress_callback:
            try:
                progress_callback(pct, msg)
            except Exception:
                logger.warning("進度回呼執行異常", exc_info=True)

    full_lines = clean_lyrics_for_alignment(raw_lyrics)
    if not full_lines and not detect_missing:
        raise ValueError("沒有偵測到有效歌詞！請先在歌詞欄貼上純文字歌詞（每行一句）。")

    primary_lines = [strip_climax_marker(split_bilingual(ln)[0] or ln)[0] or ln for ln in full_lines]
    if full_lines:
        lang = detect_lyrics_language(primary_lines) if language in ("auto", "自動偵測", "", None) else language
    else:
        lang = None if language in ("auto", "自動偵測", "", None) else str(language).split()[0].strip()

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

    # 若歌詞框為空且啟用自動掃漏詞，直接執行全曲 AI 人聲聽寫，全部標為待審補詞
    if not full_lines and detect_missing:
        cands, det_lang = _transcribe_gaps_with_model(
            model=model,
            audio_16k=audio_16k,
            duration=duration,
            existing_subtitles=[],
            scan_gaps=[(0.0, duration)],
            lang_param=lang,
            model_size=model_size,
            backend=backend,
            mode="full",
            prompt_hint="",
            cancel_event=cancel_event,
            report_fn=_report,
            pct_start=20.0,
            pct_span=78.0,
        )
        cleaned_lines = [
            {
                "start": round(float(c["start"]), 2),
                "end": round(float(c["end"]), 2),
                "text": str(c["text"]),
                "words": list(c.get("words") or []),
                "unmatched": False,
                "supplemented": True,
            }
            for c in cands
        ]
        if offset_sec != 0.0:
            cleaned_lines = shift_aligned_cache(cleaned_lines, offset_sec)
        supp_indices = list(range(1, len(cleaned_lines) + 1))
        _report(100.0, f"🎙️ AI 全曲聽寫完成！共辨識 {len(cleaned_lines)} 句（已標註為 AI 補詞供審核）")
        return {
            "lines": cleaned_lines,
            "duration": round(duration, 2),
            "language": det_lang or "auto",
            "model": model_size,
            "device": _LAST_ALIGN_DEVICE,
            "recovered": False,
            "unmatched_indices": [],
            "supplemented_indices": supp_indices,
        }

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

    def _run_align_call(mdl):
        return mdl.align(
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

    _report(22.0, "AI 正在聆聽人聲並強制對齊歌詞...")
    result = None
    first_pass_error: Optional[str] = None
    try:
        result = _run_align_call(model)
    except InterruptedError:
        raise
    except Exception as exc:
        if _is_cuda_runtime_error(exc) and not _CUDA_DISABLED:
            _evict_cuda_models()
            if not _is_vram_oom_error(exc):
                _CUDA_DISABLED = True
                logger.warning("推論期偵測到 CUDA/cuBLAS 錯誤 (%s)，清除 GPU 快取並立即改用 CPU 重試！", exc, exc_info=True)
                _report(22.0, "⚠️ GPU CUDA 執行庫不可用，自動切換 CPU int8 重新對齊...")
            else:
                logger.warning("推論期偵測到暫時性 GPU 顯存不足 (%s)，已釋放 VRAM 並暫時切換 CPU 重試（不永久停用 CUDA）！", exc, exc_info=True)
                _report(22.0, "⚠️ GPU 顯存不足，已釋放 VRAM 並改用 CPU int8 重新對齊...")
            try:
                model = _load_alignment_model(model_size=model_size, backend=backend, progress_callback=_report, force_cpu=True)
                result = _run_align_call(model)
            except InterruptedError:
                raise
            except Exception as cpu_exc:
                first_pass_error = f"{type(cpu_exc).__name__}: {cpu_exc}"
                logger.exception("CPU 退回重試 model.align() 仍失敗（model=%s, lang=%s）", model_size, lang)
                result = None
        else:
            first_pass_error = f"{type(exc).__name__}: {exc}"
            logger.exception("第一階段 model.align() 失敗，將啟動 ASR 錨點恢復（model=%s, lang=%s）", model_size, lang)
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
            # 對成功錨定的連續段落用 model.align() 做短視窗精修（遇間奏 >=4s 或超過 6 句即切段，且嚴格防劣化不覆蓋原本精準錨點！）
            aligned_lines = rec_lines
            unmatched_indices = rec_unmatched
            recovered = True
            matched_spans = []
            st_i = break_idx
            while st_i < len(aligned_lines):
                if aligned_lines[st_i].get("_unmatched") or aligned_lines[st_i].get("_rescued_local"):
                    st_i += 1
                    continue
                ed_i = st_i
                while ed_i + 1 < len(aligned_lines):
                    nxt_item = aligned_lines[ed_i + 1]
                    if nxt_item.get("_unmatched") or nxt_item.get("_rescued_local"):
                        break
                    gap_between = float(nxt_item["start"]) - float(aligned_lines[ed_i]["end"])
                    span_dur = float(nxt_item["end"]) - float(aligned_lines[st_i]["start"])
                    if gap_between >= 4.0 or (ed_i + 1 - st_i + 1) > 6 or span_dur > 28.0:
                        break
                    ed_i += 1
                matched_spans.append((st_i, ed_i))
                st_i = ed_i + 1
            for sp_s, sp_e in matched_spans:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("使用者已取消對齊。")
                w_start = max(0.0, float(aligned_lines[sp_s]["start"]) - 1.2)
                # Consecutive windows are decoded independently. Never feed
                # the previous lyric's last syllables to the next window.
                if sp_s:
                    w_start = max(w_start, aligned_lines[sp_s - 1]["end"])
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
                        # 防劣化保護：若精修後出現任何壓扁／極低信心句，或與原 ASR 錨點偏差超過 4 秒，保留原錨點！
                        bad_ref = any(_is_unhealthy_aligned_line(r_item) for r_item in refined_span)
                        drift_ref = any(
                            abs(float(r_item["start"]) - float(aligned_lines[sp_s + off_k]["start"])) > 4.0
                            for off_k, r_item in enumerate(refined_span)
                        )
                        if not bad_ref and not drift_ref:
                            for off_k, r_item in enumerate(refined_span):
                                aligned_lines[sp_s + off_k] = r_item
                except Exception:
                    logger.warning("局部視窗 model.align() 精修失敗（span %d..%d），沿用錨點時間", sp_s, sp_e, exc_info=True)

    if not aligned_lines:
        detail = f"（底層錯誤：{first_pass_error}；詳見 dreamer.log）" if first_pass_error else "（請確認音樂檔是否包含人聲，詳見 dreamer.log）"
        logger.error("AI 對齊完全失敗：未能取得任何對齊句。first_pass_error=%s", first_pass_error)
        raise RuntimeError(f"AI 對齊失敗：未能從音訊中對齊任何歌詞{detail}")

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
            main_only = strip_climax_marker(split_bilingual(item["text"])[0])[0]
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
                        logger.warning("間奏長句局部重對齊失敗（line %d），保留原對齊結果", idx + 1, exc_info=True)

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
            "supplemented": False,
        })

    unmatched_indices = sorted(unmatched_set)
    onset_review = []
    if vocal_separation:
        _report(94.0, "正在核對分離人聲與段落起唱點...")
        confirmed = _repair_phrase_pairs(cleaned_lines, audio_16k, model, lang, cancel_event)
        onset_review = _refine_vocal_starts(cleaned_lines, audio_16k, confirmed=confirmed)
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("使用者已取消對齊。")
    supplemented_indices: List[int] = []

    # 共用同一份模型與音訊自動掃描空白時段漏唱人聲（零重複載入成本！）
    # 安全閥：若使用者原本提供的歌詞仍有 >= 2 句未匹配，代表空檔極可能是原詞所在區段，禁止補詞以免同音誤聽與原詞打架！
    if detect_missing and len(unmatched_indices) < 2:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("使用者已取消對齊。")
        existing_tuples = [(c["start"], c["end"], c["text"]) for c in cleaned_lines]
        scan_gaps = find_uncovered_time_gaps(existing_tuples, duration, min_gap_sec=2.0)
        if scan_gaps:
            _report(94.0, f"🔍 正在共用模型掃描 {len(scan_gaps)} 個空白段落有無漏唱人聲...")
            try:
                cands, _ = _transcribe_gaps_with_model(
                    model=model,
                    audio_16k=audio_16k,
                    duration=duration,
                    existing_subtitles=existing_tuples,
                    scan_gaps=scan_gaps,
                    lang_param=lang,
                    model_size=model_size,
                    backend=backend,
                    mode="gaps",
                    prompt_hint="",
                    cancel_event=cancel_event,
                    report_fn=_report,
                    pct_start=94.0,
                    pct_span=5.0,
                )
            except InterruptedError:
                raise
            except Exception:
                logger.warning("同步掃描漏詞階段發生異常，保留主對齊結果", exc_info=True)
                cands = []

            if cands:
                # 鄰近時間窗（±12s）原詞重複防護：避免誤聽重複塞入鄰近既有句，同時保留真正漏貼的重複副歌
                existing_records = [
                    (
                        float(c.get("start", 0.0)),
                        float(c.get("end", 0.0)),
                        _normalize_for_match(split_bilingual(c["text"])[0] or c["text"]),
                    )
                    for c in cleaned_lines
                ]
                filtered_cands = []
                for cand in cands:
                    cand_s = float(cand.get("start", 0.0))
                    cand_e = float(cand.get("end", cand_s))
                    c_norm = _normalize_for_match(str(cand.get("text") or ""))
                    c_han = "".join(_HAN_CHAR_RE.findall(c_norm))
                    is_dup_existing = False
                    for ex_s, ex_e, u_norm in existing_records:
                        if not u_norm or not c_norm:
                            continue
                        if cand_e < ex_s - 12.0 or cand_s > ex_e + 12.0:
                            continue
                        if difflib.SequenceMatcher(None, c_norm, u_norm).ratio() >= 0.45:
                            is_dup_existing = True
                            break
                        if len(c_han) >= 4 and difflib.SequenceMatcher(None, _text_to_phonetic_seq(c_norm), _text_to_phonetic_seq(u_norm)).ratio() >= 0.58:
                            is_dup_existing = True
                            break
                        u_han = "".join(_HAN_CHAR_RE.findall(u_norm))
                        if len(c_han) >= 4 and len(u_han) >= 4:
                            common_h = sum(min(c_han.count(ch), u_han.count(ch)) for ch in set(c_han))
                            if common_h >= 3 and (common_h / float(min(len(c_han), len(u_han)))) >= 0.42:
                                is_dup_existing = True
                                break
                    if not is_dup_existing:
                        filtered_cands.append(cand)
                cands = filtered_cands

            if cands:
                merged_entries = [(float(c["start"]), 0, idx_o, c) for idx_o, c in enumerate(cleaned_lines)]
                for idx_c, cand in enumerate(cands):
                    merged_entries.append((
                        float(cand["start"]),
                        1,
                        idx_c,
                        {
                            "start": round(float(cand["start"]), 2),
                            "end": round(float(cand["end"]), 2),
                            "text": str(cand["text"]),
                            "words": list(cand.get("words") or []),
                            "unmatched": False,
                            "supplemented": True,
                        },
                    ))
                merged_entries.sort(key=lambda e: (e[0], e[1], e[2]))
                onset_review = [i + 1 for i, (_, kind, idx, _) in enumerate(merged_entries)
                                if kind == 0 and idx + 1 in onset_review]
                cleaned_lines = [e[3] for e in merged_entries]
                unmatched_indices = [i + 1 for i, c in enumerate(cleaned_lines) if c.get("unmatched")]
                supplemented_indices = [i + 1 for i, c in enumerate(cleaned_lines) if c.get("supplemented")]

    if offset_sec != 0.0:
        cleaned_lines = shift_aligned_cache(cleaned_lines, offset_sec)

    _fit_word_times(cleaned_lines)
    summary_parts = [f"共 {len(cleaned_lines)} 句"]
    if supplemented_indices:
        summary_parts.append(f"AI 補詞 {len(supplemented_indices)} 句待審")
    if unmatched_indices:
        summary_parts.append(f"紅字未匹配 {len(unmatched_indices)} 句")
    _report(100.0, f"✨ AI 對齊完成（{' · '.join(summary_parts)}）")

    return {
        "lines": cleaned_lines,
        "duration": round(duration, 2),
        "language": lang,
        "model": model_size,
        "device": _LAST_ALIGN_DEVICE,
        "recovered": recovered,
        "onset_review_indices": onset_review,
        "unmatched_indices": unmatched_indices,
        "supplemented_indices": supplemented_indices,
    }


# ==================== AI 人聲辨識補漏詞 / 空檔聽寫引擎 ====================

_ASR_HALLUCINATION_PATTERNS = (
    "謝謝觀看", "感谢观看", "謝謝收看", "感谢收看", "感謝大家的收看", "感谢大家的收看",
    "請訂閱", "请订阅", "訂閱我的頻道", "订阅我的频道", "按讚訂閱", "点赞订阅",
    "請不吝點讚", "请不吝点赞", "打賞支持", "打赏支持", "支持明鏡", "支持明镜", "明鏡與點點", "明镜与点点",
    "字幕由", "中文字幕", "字幕製作", "字幕制作", "字幕志願者", "字幕志愿者", "字幕組", "字幕组", "字幕提供",
    "未經許可", "未经许可", "不得翻唱", "不得使用", "版權所有", "版权所有",
    "優優獨播", "优优独播",
    "amara.org", "www.", "http",
    "thank you for watching", "thanks for watching", "please subscribe", "like and subscribe",
    "subtitles by", "captioned by", "ご視聴ありがとう", "チャンネル登録", "시청해 주셔서",
)

# 僅在整行（去除標點／括號／數字後）完全等於這些元資料或單字語氣雜訊時過濾，避免誤殺正常歌詞
_ASR_NOISE_EXACT = {
    "音樂", "音乐", "純音樂", "纯音乐", "唱歌", "歌聲", "歌声", "間奏", "间奏", "前奏", "尾奏", "伴奏",
    "歌曲", "歌詞", "歌词", "副歌", "主歌", "演唱", "演唱者",
    "作詞", "作词", "作曲", "詞曲", "词曲", "編曲", "编曲", "原唱", "翻唱",
    "啊", "哦", "嗯", "哼", "哈", "唉", "哎", "喂", "喔", "呃", "唔", "呀", "啦",
    "music", "singing", "instrumental", "lyrics", "chorus",
}

# 結構化演職員表行頭：
#   - 任何演職員職稱（含原唱／翻唱）接明確分隔符（冒號／問號／斜線／連字號／數字）或單獨成行 → 過濾
#   - 技術製作標籤（作詞／作曲／詞曲／編曲／混音／監製／製作人）接空白 → 過濾；「原唱／翻唱」接空白不封殺（避免誤刪「原唱 你的歌」）
_ASR_CREDIT_HEADER_RE = re.compile(
    r"^\s*[\[\(【（]?\s*(?:"
    r"(?:作詞|作词|作曲|詞曲|词曲|編曲|编曲|原唱|翻唱|演唱者|混音|監製|监制|製作人|制作人)\s*(?:[:：?？/／\-—0-9０-９]|$)"
    r"|(?:作詞|作词|作曲|詞曲|词曲|編曲|编曲|混音|監製|监制|製作人|制作人)\s+"
    r")"
)

_HAN_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_WORD_RE = re.compile(r"[a-z]{2,}")


def _is_hallucinated_asr_line(text: str) -> bool:
    """
    過濾 Whisper / Gemini 在純間奏、伴奏或低能量段落常產生的幻覺字幕：
      - YouTube / 字幕組常見套話與版權聲明（謝謝觀看／請訂閱／未經許可／字幕志願者等）
      - 結構化演職員表行頭（如「作詞：...」「作曲：...」「原唱：...」）與整行純元資料詞（如「詞曲」「純音樂」「唱歌」）
      - 異常單字元洗版、長段高重複詞彙迴圈（如同一詞重複 5 次以上）與中文長段低字元多樣性
    注意：
      - 英文／拉丁字母僅有 26 字元，絕不對英文套用字元多樣性或 2–3 字母 n-gram 計數，避免誤刪正常英文長句！
      - 允許副歌正常重複 2~3 次（如「我愛你 我愛你 我愛你」「Yeah yeah yeah yeah」）。
    """
    raw = (text or "").strip()
    if not raw:
        return True
    stripped = re.sub(r"[\s♪♫♬♩★☆\[\]()（）【】「」『』,，。\.!！?？~～\-—_:：;；0-9０-９]+", "", raw)
    if not stripped:
        return True
    low = raw.lower()
    if stripped.lower() in _ASR_NOISE_EXACT or low in _ASR_NOISE_EXACT:
        return True
    if _ASR_CREDIT_HEADER_RE.match(raw):
        return True
    for pat in _ASR_HALLUCINATION_PATTERNS:
        if pat in low:
            return True

    # 1. 單一字元異常洗版（例如「啊啊啊啊啊啊」或單字佔比 >= 60%）
    if len(stripped) >= 6:
        most_freq = max(stripped.lower().count(ch) for ch in set(stripped.lower()))
        if most_freq / float(len(stripped)) >= 0.60:
            return True

    # 2. 連續完全相同片段鬼打牆重複 5 次以上（不誤殺副歌重複 2~4 次）
    if len(stripped) >= 10 and re.search(r"(.{2,10})\1{4,}", stripped.lower()):
        return True

    # 3. 空白／標點切詞後的異常詞彙重複迴圈（僅攔截 5 次以上，或 6+ 詞中重複 >= 4 次且佔比 >= 55%）
    tokens = [t.lower() for t in re.split(r"[\s,，。\.!！?？:：;；、]+", raw) if t]
    if len(tokens) >= 5:
        tok_counts: Dict[str, int] = {}
        for t in tokens:
            tok_counts[t] = tok_counts.get(t, 0) + 1
        max_tok = max(tok_counts.values())
        if max_tok >= 5 or (len(tokens) >= 6 and max_tok >= 4 and max_tok / float(len(tokens)) >= 0.55):
            return True

    # 4. 漢字專屬長句字元多樣性與 n-gram 迴圈偵測（漢字字集大，絕不套用在僅 26 字母的英文／拼音！）
    han_str = "".join(_HAN_CHAR_RE.findall(stripped))
    if len(han_str) >= 12:
        if (len(set(han_str)) / float(len(han_str))) < 0.32:
            return True
    if len(han_str) >= 14:
        for n in (2, 3, 4, 5, 6):
            if len(han_str) < n * 4:
                continue
            seen_ng: Dict[str, int] = {}
            for i in range(0, len(han_str) - n + 1):
                ng = han_str[i : i + n]
                seen_ng[ng] = seen_ng.get(ng, 0) + 1
                if seen_ng[ng] >= 4:
                    return True

    return False


def find_uncovered_time_gaps(
    existing_subtitles: Optional[Sequence[Tuple[float, float, str]]],
    duration: float,
    min_gap_sec: float = 1.6,
) -> List[Tuple[float, float]]:
    """
    從既有歌詞時間軸找出所有尚未被字幕覆蓋的空白區段 [(gap_s, gap_e), ...]。
    若 existing_subtitles 為空，回傳整首歌 [(0.0, duration)]。
    """
    dur = max(0.0, float(duration or 0.0))
    if dur <= 0.2:
        return []
    if not existing_subtitles:
        return [(0.0, dur)]

    intervals = sorted(
        (max(0.0, float(s)), min(dur, float(e)))
        for s, e, *_ in existing_subtitles
        if float(e) > float(s)
    )
    if not intervals:
        return [(0.0, dur)]

    merged: List[Tuple[float, float]] = [intervals[0]]
    for s, e in intervals[1:]:
        ps, pe = merged[-1]
        if s <= pe + 0.15:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))

    gaps: List[Tuple[float, float]] = []
    cursor = 0.0
    for s, e in merged:
        if s - cursor >= min_gap_sec:
            gaps.append((round(cursor, 2), round(s, 2)))
        cursor = max(cursor, e)
    if dur - cursor >= min_gap_sec:
        gaps.append((round(cursor, 2), round(dur, 2)))
    return gaps


def _interval_overlap_ratio(s1: float, e1: float, existing_subtitles: Sequence[Tuple[float, float, str]]) -> float:
    dur = max(0.05, float(e1) - float(s1))
    ov = 0.0
    for es, ee, *_ in existing_subtitles:
        a = max(float(s1), float(es))
        b = min(float(e1), float(ee))
        if b > a:
            ov += (b - a)
    return min(1.0, ov / dur)


def _is_duplicate_of_nearby_line(
    text: str,
    s_t: float,
    e_t: float,
    existing_subtitles: Sequence[Tuple[float, float, str]],
) -> bool:
    """
    若辨識句緊鄰某既有歌詞（±4.0s 內）且文字高度重疊或高度相似，判定為重複而非漏詞：
      - 中文（漢字）：以漢字 multiset 重疊率（>= 50% 且 >= 4 漢字）攔截同音誤聽（如「紅眼掉起萬雷山河」vs「紅顏釣起萬里山河」）。
      - 英文／拉丁語系：改以「單詞層級」比對（>= 65% 且 >= 3 個相同單詞），絕不用單一字母重疊率比對 26 字母語系！
    """
    norm_new = _normalize_for_match(text)
    if not norm_new:
        return True
    han_new = "".join(_HAN_CHAR_RE.findall(norm_new))
    words_new = _LATIN_WORD_RE.findall((text or "").lower())

    for es, ee, etxt in existing_subtitles:
        if ee < s_t - 4.0 or es > e_t + 4.0:
            continue
        old_primary = split_bilingual(etxt)[0] or etxt
        norm_old = _normalize_for_match(old_primary)
        if not norm_old:
            continue
        shorter_norm = min(len(norm_new), len(norm_old))
        if shorter_norm >= 4 and (norm_new in norm_old or norm_old in norm_new):
            return True
        sim = difflib.SequenceMatcher(None, norm_new, norm_old).ratio()
        if sim >= 0.65:
            return True

        # 漢字同音誤聽重疊檢查（僅限漢字，避免拉丁 26 字母或假名誤判）
        han_old = "".join(_HAN_CHAR_RE.findall(norm_old))
        if len(han_new) >= 5 and len(han_old) >= 5:
            common_han = sum(min(han_new.count(ch), han_old.count(ch)) for ch in set(han_new))
            if common_han >= 4 and (common_han / float(min(len(han_new), len(han_old)))) >= 0.50:
                return True

        # 英文／拉丁語系改用單詞重疊檢查
        if len(words_new) >= 3:
            words_old = _LATIN_WORD_RE.findall((old_primary or "").lower())
            if len(words_old) >= 3:
                common_w = sum(min(words_new.count(w), words_old.count(w)) for w in set(words_new))
                if common_w >= 3 and (common_w / float(min(len(words_new), len(words_old)))) >= 0.65:
                    return True
    return False


def _split_segment_into_singable_lines(
    seg_start: float,
    seg_end: float,
    seg_text: str,
    seg_words: List[Dict],
    to_trad: bool = True,
) -> List[Dict]:
    """將過長或含長停頓的 Whisper 辨識段落依詞時間自然切成適合字幕顯示的單句。"""
    clean_full = re.sub(r"\s+", " ", (seg_text or "").strip())
    if not clean_full:
        return []

    def _finalize(t_s: float, t_e: float, raw_txt: str, w_list: List[Dict]) -> Optional[Dict]:
        txt = re.sub(r"\s+", " ", (raw_txt or "").strip())
        # 移除純前後標點
        txt = txt.strip("，,。.;；:： ")
        if to_trad:
            txt = to_traditional_zh(txt)
        if _is_hallucinated_asr_line(txt):
            return None
        probs = [float(w["prob"]) for w in w_list if w.get("prob") is not None]
        conf = float(np.mean(probs)) if probs else 0.5
        clean_words = [
            {
                "word": to_traditional_zh(str(w["word"])) if to_trad else str(w["word"]),
                "start": round(float(w["start"]), 3),
                "end": round(float(w["end"]), 3),
            }
            for w in w_list
        ]
        return {
            "start": round(max(0.0, float(t_s)), 2),
            "end": round(max(float(t_s) + 0.25, float(t_e)), 2),
            "text": txt,
            "words": clean_words,
            "confidence": round(conf, 3),
        }

    if not seg_words:
        item = _finalize(seg_start, seg_end, clean_full, [])
        return [item] if item else []

    # 依「詞間明顯停頓 >= 0.95s」或「句長過長」切句
    chunks: List[List[Dict]] = []
    cur: List[Dict] = []
    cur_len = 0
    for w in seg_words:
        wt = str(w.get("word") or "")
        if not wt.strip():
            continue
        if cur:
            pause = float(w["start"]) - float(cur[-1]["end"])
            is_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in wt)
            max_len = 22 if is_cjk else 52
            if pause >= 0.95 or (cur_len >= max_len and (pause >= 0.22 or wt.endswith(("，", ",", "。", ".", "!", "?", "！", "？")))):
                chunks.append(cur)
                cur = []
                cur_len = 0
        cur.append(w)
        cur_len += len(wt.strip())
    if cur:
        chunks.append(cur)

    out: List[Dict] = []
    for ch_words in chunks:
        s_t = float(ch_words[0]["start"])
        e_t = float(ch_words[-1]["end"])
        joined = "".join(str(w["word"]) for w in ch_words).strip()
        item = _finalize(s_t, e_t, joined, ch_words)
        if item is not None:
            out.append(item)
    return out


def _transcribe_gaps_with_model(
    *,
    model,
    audio_16k: np.ndarray,
    duration: float,
    existing_subtitles: Sequence[Tuple[float, float, str]],
    scan_gaps: Sequence[Tuple[float, float]],
    lang_param: Optional[str],
    model_size: str,
    backend: str,
    mode: str,
    prompt_hint: str = "",
    cancel_event=None,
    report_fn: Optional[Callable[[float, str], None]] = None,
    pct_start: float = 22.0,
    pct_span: float = 72.0,
    use_vad: bool = True,
) -> Tuple[List[Dict], str]:
    """
    共用已載入的 Whisper 模型與 16kHz 音訊，對指定的空白區段執行人聲聽寫、繁體化、幻覺過濾與去重。
    同時供 align_lyrics(detect_missing=True) 與獨立 detect_missing_lyrics() 呼叫，避免重複載入模型與音訊。
    """
    global _CUDA_DISABLED
    existing = list(existing_subtitles or [])

    def _report(pct: float, msg: str):
        if report_fn:
            report_fn(pct, msg)

    # 重要防呆：切勿把既有歌詞或「以下是繁體中文歌曲歌詞：」塞進 initial_prompt，
    # 否則 Whisper 在純間奏段極易回吐 prompt 裡的詞彙並觸發 MV 演職員表幻覺（作詞／詞曲／李宗盛等）！
    # 簡轉繁改由後段 OpenCC s2tw 決定性處理，因此僅在使用者明確傳入 prompt_hint 時才帶入。
    initial_prompt = (prompt_hint or "").strip()[:160] or None

    def _transcribe_slice(mdl, slice_audio: np.ndarray, origin_sec: float) -> Tuple[List[Tuple[float, float, str, List[Dict]]], Optional[str]]:
        out_segs: List[Tuple[float, float, str, List[Dict]]] = []
        det_lang = lang_param
        if hasattr(mdl, "transcribe_original"):
            call_kw = dict(
                language=lang_param,
                beam_size=3,
                best_of=1,
                word_timestamps=True,
                vad_filter=use_vad,
                vad_parameters={"min_silence_duration_ms": 400, "threshold": 0.45},
                condition_on_previous_text=False,
                repetition_penalty=1.18,
                no_repeat_ngram_size=3,
                compression_ratio_threshold=2.0,
                log_prob_threshold=-0.85,
                no_speech_threshold=0.55,
                hallucination_silence_threshold=1.5,
                initial_prompt=initial_prompt,
            )
            try:
                segs_gen, info = mdl.transcribe_original(slice_audio, **call_kw)
            except Exception as vad_exc:
                # 若環境缺少 onnxruntime / silero VAD 模型則自動退回無 VAD 呼叫，不影響主流程
                if any(k in str(vad_exc).lower() for k in ("onnx", "silero", "vad")):
                    call_kw["vad_filter"] = False
                    call_kw.pop("vad_parameters", None)
                    segs_gen, info = mdl.transcribe_original(slice_audio, **call_kw)
                else:
                    raise
            if not det_lang and info is not None:
                det_lang = getattr(info, "language", None) or det_lang
            for seg in segs_gen:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("使用者已取消 AI 補漏詞。")
                if float(getattr(seg, "no_speech_prob", 0.0) or 0.0) >= 0.60:
                    continue
                avg_lp = getattr(seg, "avg_logprob", None)
                if avg_lp is not None and float(avg_lp) < -0.85:
                    continue
                comp_r = getattr(seg, "compression_ratio", None)
                if comp_r is not None and float(comp_r) >= 2.1:
                    continue
                s0 = origin_sec + max(0.0, float(getattr(seg, "start", 0.0) or 0.0))
                e0 = origin_sec + max(float(getattr(seg, "start", 0.0) or 0.0) + 0.05, float(getattr(seg, "end", 0.0) or 0.0))
                w_list = []
                for w in getattr(seg, "words", None) or []:
                    wt = getattr(w, "word", "")
                    if wt:
                        ws_w = origin_sec + max(0.0, float(w.start))
                        we_w = origin_sec + max(float(w.start) + 0.02, float(w.end))
                        w_list.append({
                            "word": wt,
                            "start": ws_w,
                            "end": we_w,
                            "prob": getattr(w, "probability", None),
                        })
                out_segs.append((s0, e0, str(getattr(seg, "text", "") or ""), w_list))
        else:
            res = mdl.transcribe(
                slice_audio,
                language=lang_param,
                word_timestamps=True,
                verbose=None,
                initial_prompt=initial_prompt,
            )
            if res is not None:
                if not det_lang:
                    det_lang = getattr(res, "language", None) or det_lang
                for seg in getattr(res, "segments", None) or []:
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("使用者已取消 AI 補漏詞。")
                    s0 = origin_sec + max(0.0, float(getattr(seg, "start", 0.0) or 0.0))
                    e0 = origin_sec + max(float(getattr(seg, "start", 0.0) or 0.0) + 0.05, float(getattr(seg, "end", 0.0) or 0.0))
                    w_list = []
                    for w in getattr(seg, "words", None) or []:
                        wt = getattr(w, "word", "")
                        if wt:
                            ws_w = origin_sec + max(0.0, float(w.start))
                            we_w = origin_sec + max(float(w.start) + 0.02, float(w.end))
                            w_list.append({
                                "word": wt,
                                "start": ws_w,
                                "end": we_w,
                                "prob": getattr(w, "probability", None),
                            })
                    out_segs.append((s0, e0, str(getattr(seg, "text", "") or ""), w_list))
        return out_segs, det_lang

    candidates: List[Dict] = []
    detected_lang = lang_param or "auto"
    total_gap_dur = max(0.5, sum(max(0.1, ge - gs) for gs, ge in scan_gaps))
    done_dur = 0.0

    for g_idx, (gs, ge) in enumerate(scan_gaps, start=1):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("使用者已取消 AI 補漏詞。")

        s_samp = max(0, int(gs * 16000))
        e_samp = min(len(audio_16k), int(ge * 16000))
        slice_audio = audio_16k[s_samp:e_samp]
        if len(slice_audio) < 4000:
            done_dur += max(0.1, ge - gs)
            continue
        rms = float(np.sqrt(np.mean(slice_audio.astype(np.float32) ** 2)))
        if rms < 0.004:
            done_dur += max(0.1, ge - gs)
            continue

        pct_now = pct_start + (done_dur / total_gap_dur) * pct_span
        _report(
            pct_now,
            f"🎙️ AI 掃描漏詞人聲中（第 {g_idx}/{len(scan_gaps)} 段：{format_timestamp_mmss(gs, False)} ~ {format_timestamp_mmss(ge, False)}）...",
        )

        try:
            raw_segs, det_l = _transcribe_slice(model, slice_audio, gs)
        except InterruptedError:
            raise
        except Exception as exc:
            if _is_cuda_runtime_error(exc) and not _CUDA_DISABLED:
                _evict_cuda_models()
                if not _is_vram_oom_error(exc):
                    _CUDA_DISABLED = True
                    logger.warning("補漏詞 CUDA 推論失敗 (%s)，自動切換 CPU int8 重試", exc, exc_info=True)
                    _report(pct_now, "⚠️ GPU CUDA 執行庫不可用，自動改用 CPU int8 繼續辨識...")
                else:
                    logger.warning("補漏詞遭遇暫時性 GPU 顯存不足 (%s)，已釋放 VRAM 並暫時切換 CPU 重試（不永久停用 CUDA）", exc, exc_info=True)
                    _report(pct_now, "⚠️ GPU 顯存不足，已釋放 VRAM 並改用 CPU int8 繼續辨識...")
                model = _load_alignment_model(model_size=model_size, backend=backend, progress_callback=_report, force_cpu=True)
                raw_segs, det_l = _transcribe_slice(model, slice_audio, gs)
            else:
                raise

        if det_l:
            detected_lang = det_l

        to_trad = (detected_lang != "ja")
        ov_limit = 0.85 if mode == "window" else 0.45
        min_conf = 0.25 if mode == "window" else 0.38
        for s0, e0, txt0, w0 in raw_segs:
            split_items = _split_segment_into_singable_lines(s0, e0, txt0, w0, to_trad=to_trad)
            for item in split_items:
                clamped_s = max(gs, float(item["start"]))
                clamped_e = min(ge, float(item["end"]))
                if clamped_e - clamped_s < 0.15:
                    continue
                if float(item.get("confidence", 0.5)) < min_conf:
                    continue
                if mode == "gaps":
                    clean_chk = re.sub(r"[\s,，。\.!！?？~～\-—_:：;；]+", "", str(item.get("text") or ""))
                    if len(clean_chk) < 2:
                        continue
                item["start"] = round(clamped_s, 2)
                item["end"] = round(max(clamped_s + 0.25, clamped_e), 2)
                if existing:
                    if _interval_overlap_ratio(item["start"], item["end"], existing) >= ov_limit:
                        continue
                    if _is_duplicate_of_nearby_line(item["text"], item["start"], item["end"], existing):
                        continue
                candidates.append(item)

        done_dur += max(0.1, ge - gs)

    candidates.sort(key=lambda x: (x["start"], x["end"]))
    deduped: List[Dict] = []
    for c in candidates:
        if deduped:
            prev = deduped[-1]
            if c["start"] < prev["end"] - 0.15 and _normalize_for_match(c["text"]) == _normalize_for_match(prev["text"]):
                continue
        deduped.append(c)

    return deduped, detected_lang


def detect_missing_lyrics(
    media_path: str,
    existing_subtitles: Optional[Sequence[Tuple[float, float, str]]] = None,
    language: str = "auto",
    model_size: str = "small",
    backend: str = "faster-whisper",
    vocal_separation: bool = False,
    time_window: Optional[Tuple[float, float]] = None,
    prompt_hint: str = "",
    cancel_event=None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> Dict:
    """
    AI 人聲辨識補漏詞引擎：
      - time_window=(s, e)：局部區段聽寫（時間軸右鍵快速掃描單一空檔）。
      - existing_subtitles 非空且無 time_window：自動偵測所有空白時段並只辨識有歌聲的漏詞段落。
      - existing_subtitles 為空且無 time_window：全曲 AI 人聲聽寫產出帶時間軸初稿歌詞。
    自動將中文輸出轉為台灣繁體，並濾除純間奏 Whisper 幻覺字幕與既有重疊句。
    """
    def _report(pct: float, msg: str):
        if progress_callback:
            try:
                progress_callback(pct, msg)
            except Exception:
                logger.warning("補漏詞進度回呼異常", exc_info=True)

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消 AI 補漏詞。")

    existing = list(existing_subtitles or [])

    if vocal_separation:
        audio_16k = separate_vocals_demucs(media_path, progress_callback=_report, cancel_event=cancel_event)
    else:
        _report(5.0, "正在解碼音訊軌（16kHz）...")
        audio_16k = load_audio_16k(media_path, sr=16000)

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消 AI 補漏詞。")

    duration = float(len(audio_16k)) / 16000.0
    if duration <= 0.1:
        raise ValueError("音訊長度過短或無法讀取音軌。")

    raw_lang = (language or "auto").strip()
    if raw_lang in ("auto", "自動偵測", ""):
        if existing:
            lang_param: Optional[str] = detect_lyrics_language([split_bilingual(x[2])[0] or x[2] for x in existing])
        else:
            lang_param = None
    else:
        lang_param = raw_lang.split()[0].strip()

    if time_window is not None:
        mode = "window"
        ws = max(0.0, min(duration - 0.3, float(time_window[0])))
        we = min(duration, max(ws + 0.5, float(time_window[1])))
        scan_gaps = [(ws, we)]
    elif existing:
        mode = "gaps"
        scan_gaps = find_uncovered_time_gaps(existing, duration, min_gap_sec=1.6)
        if not scan_gaps:
            _report(100.0, "所有時段均已有歌詞覆蓋，沒有空白空檔需要補詞。")
            return {
                "mode": mode,
                "candidates": [],
                "gaps_scanned": 0,
                "language": lang_param or "auto",
                "model": model_size,
                "device": _LAST_ALIGN_DEVICE,
            }
    else:
        mode = "full"
        scan_gaps = [(0.0, duration)]

    model = _load_alignment_model(model_size=model_size, backend=backend, progress_callback=_report)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消 AI 補漏詞。")

    deduped, detected_lang = _transcribe_gaps_with_model(
        model=model,
        audio_16k=audio_16k,
        duration=duration,
        existing_subtitles=existing,
        scan_gaps=scan_gaps,
        lang_param=lang_param,
        model_size=model_size,
        backend=backend,
        mode=mode,
        prompt_hint=prompt_hint,
        cancel_event=cancel_event,
        report_fn=_report,
        pct_start=22.0,
        pct_span=72.0,
    )

    # A speech detector may discard sustained notes and entire sung passages.
    coverage = sum(max(0, row["end"] - row["start"]) for row in deduped)
    if (mode == "full" and duration >= 30 and coverage < duration * 0.10
            and hasattr(model, "transcribe_original") and np.max(np.abs(audio_16k)) > 0.015):
        _report(94, "整曲辨識覆蓋不足，保留長音重新聽寫中…")
        retry, retry_lang = _transcribe_gaps_with_model(
            model=model, audio_16k=audio_16k, duration=duration, existing_subtitles=(),
            scan_gaps=scan_gaps, lang_param=lang_param, model_size=model_size,
            backend=backend, mode=mode, prompt_hint=prompt_hint, cancel_event=cancel_event,
            report_fn=_report, pct_start=94, pct_span=5, use_vad=False,
        )
        if sum(row["end"] - row["start"] for row in retry) > coverage:
            deduped, detected_lang = retry, retry_lang

    if deduped:
        _report(100.0, f"🎙️ AI 人聲辨識完成！共找到 {len(deduped)} 句待確認歌詞")
    else:
        _report(100.0, "🎙️ 掃描完成：未在空白時段偵測到新的漏詞人聲")

    return {
        "mode": mode,
        "candidates": deduped,
        "gaps_scanned": len(scan_gaps),
        "language": detected_lang,
        "model": model_size,
        "device": _LAST_ALIGN_DEVICE,
    }


def realign_single_line(
    media_path: str,
    line_text: str,
    win_start: float,
    win_end: float,
    language: str = "auto",
    model_size: str = "small",
    backend: str = "faster-whisper",
    only_voice_freq: bool = True,
    cancel_event=None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    vocal_separation: bool = False,
) -> Dict:
    """
    對單句歌詞在指定視窗 [win_start, win_end] 執行極速局部強制對齊（共用已快取模型，通常 < 1 秒完成）。
    回傳：{'start': float, 'end': float, 'text': str, 'words': list, 'matched': bool}
    """
    def _report(pct: float, msg: str):
        if progress_callback:
            try:
                progress_callback(pct, msg)
            except Exception:
                pass

    raw_line = str(line_text or "").strip()
    primary_txt = strip_climax_marker(split_bilingual(raw_line)[0] or raw_line)[0].strip()
    if not primary_txt:
        raise ValueError("目標歌詞內容為空，無法局部重對齊。")

    lang = detect_lyrics_language([primary_txt]) if language in ("auto", "自動偵測", "", None) else str(language).split()[0].strip()

    _report(10.0, "正在載入局部音訊區段...")
    if vocal_separation:
        audio_16k = separate_vocals_demucs(media_path, progress_callback=_report, cancel_event=cancel_event)
        only_voice_freq = False
    else:
        audio_16k = load_audio_16k(media_path, sr=16000)
    duration = float(len(audio_16k)) / 16000.0
    ws = max(0.0, min(duration - 0.4, float(win_start)))
    we = min(duration, max(ws + 0.6, float(win_end)))
    sub_audio = audio_16k[int(ws * 16000) : int(we * 16000)]

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消局部重對齊。")

    model = _load_alignment_model(model_size=model_size, backend=backend, progress_callback=_report)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消局部重對齊。")

    _report(55.0, f"🎯 AI 正在 {format_timestamp_mmss(ws, False)}~{format_timestamp_mmss(we, False)} 內局部對齊單句...")
    try:
        re_res = model.align(
            sub_audio,
            primary_txt,
            language=lang,
            token_step=250,
            original_split=True,
            only_voice_freq=only_voice_freq,
            suppress_silence=True,
            suppress_word_ts=True,
            nonspeech_skip=3.0,
            verbose=None,
        )
    except Exception as exc:
        if _is_cuda_runtime_error(exc):
            global _CUDA_DISABLED
            _evict_cuda_models()
            if not _is_vram_oom_error(exc):
                _CUDA_DISABLED = True
            logger.warning("局部單句重對齊 CUDA 失敗，自動切換 CPU 重試：%s", exc)
            cpu_model = _load_alignment_model(model_size=model_size, backend=backend, progress_callback=_report, force_cpu=True)
            re_res = cpu_model.align(
                sub_audio,
                primary_txt,
                language=lang,
                token_step=250,
                original_split=True,
                only_voice_freq=only_voice_freq,
                suppress_silence=True,
                suppress_word_ts=True,
                nonspeech_skip=3.0,
                verbose=None,
            )
        else:
            raise
    segs = list(re_res.segments) if (re_res and getattr(re_res, "segments", None)) else []
    if not segs:
        raise RuntimeError("在指定視窗內未能對齊此句人聲，請手動調整前後句位置或使用 F2 打點。")

    extracted = _extract_aligned_segments([segs[0]], [raw_line], [primary_txt], time_offset=ws)
    item = extracted[0]
    if vocal_separation:
        _refine_vocal_starts([item], audio_16k, window_start=ws)
    new_s = round(max(0.0, float(item["start"])), 2)
    new_e = round(max(new_s + 0.2, min(duration, float(item["end"]))), 2)
    matched = not _is_unhealthy_aligned_line(item)
    _report(100.0, f"🎯 單句局部重對齊完成：{format_timestamp_mmss(new_s, True)} → {format_timestamp_mmss(new_e, True)}")
    return {
        "start": new_s,
        "end": new_e,
        "text": raw_line,
        "words": item.get("words", []),
        "matched": matched,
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
