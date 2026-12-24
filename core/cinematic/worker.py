"""A fresh process per song isolates the GL context and offline alignment model."""

import json
import sys
import tempfile
import traceback
from pathlib import Path

from .jobs import parse_look, parse_mode, pick_images, scan, video_name
from .prelude import first_lyric_time, frames_before_lyrics, recommended_images


def report(pct, message):
    print(
        "CINE "
        + json.dumps({"percent": int(pct), "message": str(message)}, ensure_ascii=True),
        flush=True,
    )


def subtitles_for(job, duration):
    from cli import _read_lyrics_file
    from core.lyrics_ops import parse_lyrics_with_cache

    text = _read_lyrics_file(job.lyrics)
    if not text.strip():
        raise ValueError("歌詞檔是空的")
    subs = parse_lyrics_with_cache(text, [])
    cache = []
    if not subs and job.lyrics.suffix.lower() == ".txt":
        import lyrics_aligner

        report(2, "正在使用本機 Whisper small 對齊純文字歌詞")
        result = lyrics_aligner.align_lyrics(
            media_path=str(job.audio), raw_lyrics=text, model_size="small"
        )
        cache = result.get("lines") or []
        if result.get("unmatched_indices"):
            raise ValueError(
                "有未對齊的行，請在工作室校對並匯出 LRC 後重試。行號 "
                + str(result["unmatched_indices"])
            )
        subs = parse_lyrics_with_cache(lyrics_aligner.format_for_app(cache), cache)
    if not subs:
        raise ValueError("找不到有效時間碼，無時間碼歌詞請存成 TXT")
    if any(a >= duration or a < 0 or b <= a for a, b, _ in subs):
        raise ValueError("有歌詞時間超出歌曲範圍，請檢查歌詞和音檔是否相符")
    return [(a, min(b, duration), line) for a, b, line in subs], cache


def produce(job, mode, expected=""):
    from core.render_engine import (
        probe_media_info,
    )

    from .opener import opener

    fingerprint = job.fingerprint(mode)
    if expected and expected != fingerprint:
        raise RuntimeError("素材在排隊時已變動，請重新掃描")
    target = job.destination(mode)
    if target.exists():
        if job.done(mode):
            report(100, "已完成，略過相同素材 " + str(target))
            return target
        raise ValueError(f"舊輸出缺檔或紀錄不符，請先將此資料夾改名以保留舊檔 {target}")
    target.parent.mkdir(exist_ok=True)
    report(1, "檢查音檔及歌詞時間")
    info = probe_media_info(str(job.audio))
    dur = info["duration"]
    if not info["has_audio"] or dur <= 0:
        raise ValueError("音檔無法解碼")
    subs, _ = subtitles_for(job, dur)
    style, gap = parse_mode(mode)
    frames = frames_before_lyrics(subs, gap)
    if not frames:
        report(100, "前奏不足以預留間隔，已略過動畫")
        return None
    length = frames / 30
    recommended = recommended_images(frames)
    report(
        2,
        f"前奏 {length:.2f} 秒，推薦準備 {recommended} 張圖片，目前有 {len(job.images)} 張",
    )
    selected = pick_images(job.images, 23 if style in ("op1", "op2") else 20)
    with tempfile.TemporaryDirectory(prefix=".render-", dir=target.parent) as scratch:
        folder = Path(scratch) / "result"
        folder.mkdir()
        intro = folder / video_name(job.name, style)
        look = parse_look(mode)
        options = {"style": style, **look}
        if style != "quiet":
            options["audio"] = str(job.audio)
        selected = opener(selected, job.name, intro, frames, 30, report, **options)
        media = probe_media_info(str(intro))
        if (
            not media["has_video"]
            or media["has_audio"]
            or abs(media["duration"] - length) > 0.05
        ):
            raise RuntimeError("無聲前奏驗片失敗")
        meta = {
            "title": job.name,
            "input_id": fingerprint,
            "prelude_style": style,
            **{"prelude_" + key: value for key, value in look.items()},
            "images": [p.name for p in selected],
            "first_lyric": first_lyric_time(subs),
            "gap_seconds": gap,
            "intro_seconds": length,
            "video_bytes": intro.stat().st_size,
            "recommended_images": recommended,
        }
        (folder / "製作紀錄.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        current, _ = scan(job.audio.parent)
        if not any(
            j.audio == job.audio and j.fingerprint(mode) == fingerprint for j in current
        ):
            raise RuntimeError("製作期間素材有變更，請重新產出")
        try:
            folder.rename(target)
        except FileExistsError:
            if job.done(mode):
                existing = probe_media_info(str(target / intro.name))
                if (not existing["has_video"] or existing["has_audio"]
                        or abs(existing["duration"] - length) > 0.05):
                    raise ValueError(f"既有前奏驗片失敗，請先改名後重試 {target}")
                report(100, "已完成，略過相同素材 " + str(target))
                return target
            raise ValueError(f"目標資料夾已存在且缺檔或紀錄不符，請先改名後重試 {target}")
    report(100, "完成 " + str(target))
    return target


def main(args):
    try:
        audio, mode, signature = args
        audio = Path(audio).resolve()
        jobs, issues = scan(audio.parent)
        job = next((j for j in jobs if j.audio == audio), None)
        if not job:
            raise ValueError("、".join(issues) or "找不到對應歌曲")
        produce(job, mode, signature)
        return 0
    except Exception as exc:  # noqa: BLE001 - report child failures to the UI
        traceback.print_exc()
        report(0, "失敗 " + str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
