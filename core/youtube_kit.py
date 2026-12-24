# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 100% 免費離線 YouTube 上架文案產生器。
- 離線規則模式：零外部依賴、零網路流量，自動整理 YouTube 標題、時間軸章節、完整歌詞與 SEO 標籤。
- 本機 Ollama / LM Studio 模式（選用）：直連本機 localhost 生成高點擊率標題建議、情緒介紹與 Shorts 文案，完全不消耗付費 API。
"""

import json
import urllib.request
from typing import Dict, List, Optional, Tuple

from core.lyrics_ops import parse_lyrics_with_cache, strip_line_timestamp
from core.logging_utils import get_logger

logger = get_logger("youtube_kit")

# 只給使用者看的提醒，不可放進 description：那段文字會公開。
AI_DISCLOSURE = (
    "AI 標示：歌曲由 AI 生成，或畫面是逼真的 AI 內容時，YouTube 要求上傳時揭露。"
    "請在 YouTube 工作室「屬性」的「AI 使用情形」選「是」。揭露本身不會限縮觀眾群，也不影響營利資格。"
)
LYRICS_HEADING = "📝 完整歌詞 Lyrics"


def _fmt_yt_chapter_time(sec: float) -> str:
    s = max(0, int(round(float(sec))))
    hh, rem = divmod(s, 3600)
    mm, ss = divmod(rem, 60)
    if hh > 0:
        return f"{hh}:{mm:02d}:{ss:02d}"
    return f"{mm:02d}:{ss:02d}"


def build_youtube_chapters(lyrics_text: str, duration: float = 0.0) -> List[Tuple[str, str]]:
    """從已對齊歌詞自動推算 YouTube 時間軸章節（永遠以 00:00 開頭，且每章節 >= 10 秒符合 YouTube 規範）。"""
    subs = parse_lyrics_with_cache(lyrics_text, [])
    chapters: List[Tuple[str, str]] = [("00:00", "前奏 Intro")]
    if not subs:
        return chapters

    last_ch_sec = 0.0
    first_s = float(subs[0][0])
    if first_s >= 10.0:
        chapters.append((_fmt_yt_chapter_time(first_s), "主歌 Verse"))
        last_ch_sec = first_s
    else:
        chapters[0] = ("00:00", "主歌 Verse")

    # 偵測長間奏（>= 8 秒空白）作為段落分界，並維持與上一章節間隔 >= 10 秒
    sec_num = 1
    for i in range(1, len(subs)):
        prev_e = float(subs[i - 1][1])
        cur_s = float(subs[i][0])
        if cur_s - prev_e >= 8.0 and cur_s >= 25.0 and (cur_s - last_ch_sec) >= 10.0:
            sec_num += 1
            lbl = "副歌 / 高潮 Chorus" if sec_num == 2 else f"段落 Part {sec_num}"
            ts = _fmt_yt_chapter_time(cur_s)
            if chapters[-1][0] != ts:
                chapters.append((ts, lbl))
                last_ch_sec = cur_s
            if len(chapters) >= 6:
                break

    if duration > 0.0 and subs:
        last_e = float(subs[-1][1])
        if duration - last_e >= 10.0 and (last_e - last_ch_sec) >= 10.0:
            ts_out = _fmt_yt_chapter_time(last_e)
            if chapters[-1][0] != ts_out:
                chapters.append((ts_out, "尾奏 Outro"))

    return chapters


def extract_clean_lyrics_body(lyrics_text: str) -> str:
    """移除時間戳記，整理成適合貼到 YouTube 資訊欄的乾淨歌詞正文。"""
    out: List[str] = []
    for ln in (lyrics_text or "").splitlines():
        txt = strip_line_timestamp(ln).strip()
        if txt:
            out.append(txt)
    return "\n".join(out)


def build_offline_youtube_kit(
    song_title: str,
    lyrics_text: str,
    duration: float = 0.0,
    short_range: Optional[Tuple[float, float]] = None,
) -> Dict[str, str]:
    """純離線（零模型、零網路）產出完整 YouTube 上架標題、簡介、標籤與 Shorts 文案。"""
    title = (song_title or "原創音樂作品").strip()
    chapters = build_youtube_chapters(lyrics_text, duration=duration)
    clean_body = extract_clean_lyrics_body(lyrics_text)

    yt_title = f"《{title}》Official Lyric Video｜動態歌詞 MV"
    chap_lines = "\n".join(f"{ts} {lbl}" for ts, lbl in chapters)

    desc_parts = [
        f"🎵 《{title}》Official Lyric Video",
        "",
        "如果喜歡這首歌，歡迎按讚、訂閱並開啟小鈴鐺，支持更多原創音樂作品！",
        "",
        "⏱ 時間軸章節",
        chap_lines,
    ]
    if clean_body:
        desc_parts.extend([
            "",
            LYRICS_HEADING,
            clean_body,
        ])
    desc_parts.extend([
        "",
        f"#{title.replace(' ', '')} #LyricVideo #動態歌詞MV #原創音樂 #AI音樂",
    ])
    yt_desc = "\n".join(desc_parts)

    tags = ", ".join([
        title,
        f"{title} 歌詞",
        f"{title} MV",
        "動態歌詞",
        "Lyric Video",
        "原創音樂",
        "華語音樂",
        "AI音樂",
        "Suno",
    ])

    short_hint = ""
    if short_range is not None:
        short_hint = f"（副歌精華 {_fmt_yt_chapter_time(short_range[0])}~{_fmt_yt_chapter_time(short_range[1])}）"
    shorts_caption = (
        f"🔥 《{title}》最洗腦的一段{short_hint}！\n"
        f"完整版動態歌詞 MV 已上架頻道 👇\n"
        f"#{title.replace(' ', '')} #Shorts #原創音樂 #必聽推薦"
    )

    return {
        "title": yt_title,
        "description": yt_desc,
        "tags": tags,
        "shorts_caption": shorts_caption,
        "ai_disclosure": AI_DISCLOSURE,
        "mode": "offline",
    }


def drop_lyrics(description: str, lyrics_text: str) -> str:
    """拿掉簡介裡的完整歌詞段落，其餘文字（含使用者改過的）一字不動。找不到該段落就原樣傳回。"""
    block = f"\n\n{LYRICS_HEADING}\n{extract_clean_lyrics_body(lyrics_text)}"
    return description.replace(block, "", 1)


def detect_local_llm_endpoint(
    preferred_url: str = "http://localhost:11434/v1",
    preferred_model: str = "qwen2.5:7b",
) -> Optional[Tuple[str, str]]:
    """
    自動偵測本機正在執行的 LM Studio (1234) 或 Ollama (11434) 服務，並抓取已載入的模型名稱。
    回傳：(base_url, model_id) 或 None。
    """
    candidates = []
    for u in (
        preferred_url,
        "http://127.0.0.1:1234/v1",
        "http://127.0.0.1:1235/v1",
        "http://localhost:1234/v1",
        "http://localhost:1235/v1",
        "http://127.0.0.1:11434/v1",
        "http://localhost:11434/v1",
    ):
        clean_u = (u or "").strip().rstrip("/")
        if clean_u and clean_u not in candidates:
            candidates.append(clean_u)

    for base_u in candidates:
        try:
            req = urllib.request.Request(f"{base_u}/models", method="GET")
            with urllib.request.urlopen(req, timeout=1.8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            models = [str(m.get("id") or "").strip() for m in (data.get("data") or []) if m.get("id")]
            if models:
                chosen = preferred_model if preferred_model in models else models[0]
                return base_u, chosen
        except Exception:
            continue
    return None


def generate_youtube_kit_with_ollama(
    song_title: str,
    lyrics_text: str,
    base_url: str = "http://localhost:11434/v1",
    model: str = "qwen2.5:7b",
    duration: float = 0.0,
    short_range: Optional[Tuple[float, float]] = None,
    timeout_sec: float = 180.0,
) -> Dict[str, str]:
    """
    自動偵測並直連本機免費 LM Studio (1234) 或 Ollama (11434) 生成高點擊率 YouTube 標題、介紹與標籤，
    再自動合併精準離線時間軸章節與完整歌詞；若本機未開啟服務則安全退回離線模板。
    """
    base_kit = build_offline_youtube_kit(song_title, lyrics_text, duration=duration, short_range=short_range)
    detected = detect_local_llm_endpoint(preferred_url=base_url, preferred_model=model)
    if detected is not None:
        base_url, model = detected
    title = (song_title or "原創音樂作品").strip()
    clean_body = extract_clean_lyrics_body(lyrics_text)
    sample_lyrics = "\n".join(clean_body.splitlines()[:16])

    prompt = (
        "你是專業 YouTube 音樂頻道營運顧問，請使用台灣繁體中文，根據以下歌名與歌詞，"
        "產出 JSON（不要加 markdown 圍欄），包含三個欄位：\n"
        '1. "titles": 3 個高點擊率 YouTube 標題建議（陣列，每個含歌名）\n'
        '2. "hook": 2~3 句富有畫面感與情緒共鳴的歌曲簡介\n'
        '3. "tags": 10 個繁體中文＋英文混合 SEO 標籤（逗號分隔字串）\n\n'
        f"歌名：{title}\n"
        f"歌詞節錄：\n{sample_lyrics or '（純音樂／未提供歌詞）'}"
    )

    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = f"{endpoint}/chat/completions"

    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "只回傳合法 JSON 物件，不要輸出多餘思考或解釋，使用台灣繁體中文。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.6,
        "max_tokens": 1800,
        "reasoning_effort": "none",
        "chat_template_kwargs": {"enable_thinking": False},
        "stream": False,
    }).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        content = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        # 擷取 JSON 區段
        s_i = content.find("{")
        e_i = content.rfind("}")
        if s_i < 0 or e_i <= s_i:
            raise ValueError("本機模型未回傳合法 JSON")
        parsed = json.loads(content[s_i : e_i + 1])

        ai_titles = parsed.get("titles") or []
        ai_hook = str(parsed.get("hook") or "").strip()
        ai_tags = str(parsed.get("tags") or "").strip()

        title_out = "\n".join(str(t).strip() for t in ai_titles if str(t).strip()) or base_kit["title"]
        desc_out = base_kit["description"]
        if ai_hook:
            desc_out = f"🎵 《{title}》\n{ai_hook}\n\n" + "\n".join(desc_out.splitlines()[3:])
        tags_out = ai_tags or base_kit["tags"]
        return {
            "title": title_out,
            "description": desc_out,
            "tags": tags_out,
            "shorts_caption": base_kit["shorts_caption"],
            "ai_disclosure": AI_DISCLOSURE,
            "mode": f"ollama:{model}",
        }
    except Exception as exc:
        logger.warning("本機 LLM 上架文案生成失敗，自動退回純離線模板：%s", exc)
        base_kit["mode"] = f"offline_fallback:{type(exc).__name__}:{exc}"
        return base_kit
