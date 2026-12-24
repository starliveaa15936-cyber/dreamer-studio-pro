"""Song-folder discovery. No heavy media imports on the UI thread."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

AUDIO = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
LYRICS = (".lrc", ".srt", ".txt")
OUT = "前奏動畫輸出"
STYLES = {"classic": "經典｜漫畫翻頁", "op1": "OP1｜刀光戰陣", "op2": "OP2｜赤黑分鏡",
          "quiet": "安靜｜慢鏡淡入"}


def parse_mode(mode):
    """Legacy batch keys contain just the gap. New keys include the template."""
    style, _, gap = str(mode).rpartition(":")
    style = style.split("+")[0]
    if style and style not in STYLES:
        raise ValueError("未知的前奏風格")
    return style or "classic", float(gap)


def look_key(colour="style", weather="none"):
    """The part of a batch mode that names a changed look. Empty for the designed one."""
    return ("+" + colour if colour != "style" else "") + ("+" + weather if weather != "none" else "")


def parse_look(mode):
    """Options for the opener from a mode such as classic+picture+rain:1.00."""
    from .palette import COLOURS
    from .weather import WEATHER
    look = {}
    for part in str(mode).rpartition(":")[0].split("+")[1:]:
        kind = "colour" if part in COLOURS else "weather" if part in WEATHER else None
        if kind is None or kind in look:
            raise ValueError("未知的前奏配色或天氣效果")
        look[kind] = part
    return look


def video_name(title, style):
    suffix = "" if style == "classic" else "_" + STYLES[style]
    return title + "_無聲前奏" + suffix + ".mp4"


def natural(path):
    return [
        int(s) if s.isdecimal() else s.casefold() for s in re.split(r"(\d+)", path.name)
    ]


def pick_images(images, limit=20):
    if len(images) <= limit:
        return images
    return tuple(
        images[round(i * (len(images) - 1) / (limit - 1))] for i in range(limit)
    )


@dataclass(frozen=True)
class Song:
    audio: Path
    lyrics: Path
    images: tuple

    @property
    def name(self):
        return self.audio.stem

    def fingerprint(self, mode):
        files = []
        for p in (self.audio, self.lyrics, *self.images):
            st = p.stat()
            files.append((str(p), st.st_size, st.st_mtime_ns))
        # Openings that now aim at the subject or follow the beat must not reuse the earlier files.
        version = 4 if parse_mode(mode)[0] != "classic" else 3
        return hashlib.sha256(json.dumps([version, mode, files]).encode()).hexdigest()

    def destination(self, mode, signature=None):
        return (
            self.audio.parent
            / OUT
            / (self.name + "_" + (signature or self.fingerprint(mode))[:12])
        )

    def done(self, mode):
        signature = self.fingerprint(mode)
        folder = self.destination(mode, signature)
        style, gap = parse_mode(mode)
        video = folder / video_name(self.name, style)
        try:
            if not video.is_file():
                return False
            size = video.stat().st_size
            meta = json.loads((folder / "製作紀錄.json").read_text(encoding="utf-8"))
            return (
                size > 0 and isinstance(meta, dict)
                and meta.get("input_id") == signature
                and meta.get("title") == self.name
                and meta.get("gap_seconds") == gap
                and meta.get("prelude_style", "classic") == style
                and meta.get("video_bytes", size) == size
            )
        except (OSError, ValueError):
            return False


def scan(root):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("找不到素材資料夾")
    dirs = [root] + sorted(
        [
            d
            for d in root.iterdir()
            if d.is_dir()
            and d.name not in (OUT, "電影MV輸出")
            and not d.name.startswith(".")
        ],
        key=natural,
    )
    jobs = []
    issues = []
    for d in dirs:
        entries = list(d.iterdir())
        files = sorted(
            [p for p in entries if p.is_file() and not p.name.startswith(("~", "."))],
            key=natural,
        )
        tracks = [p for p in files if p.suffix.lower() in AUDIO]
        for audio in tracks:
            lyrics = [
                p
                for p in files
                if p.suffix.lower() in LYRICS
                and p.stem.casefold() == audio.stem.casefold()
            ]
            if not lyrics and len(tracks) == 1:
                candidates = [p for p in files if p.suffix.lower() in LYRICS]
                if len(candidates) == 1:
                    lyrics = candidates
            if not lyrics:
                issues.append(f"{audio.name} 缺少同名 LRC、SRT 或 TXT 歌詞")
                continue
            lyric = min(lyrics, key=lambda p: LYRICS.index(p.suffix.lower()))
            names = [audio.stem + "_圖片", audio.stem]
            if len(tracks) == 1:
                names += ["圖片", "images", "分鏡", "photos", "pictures"]
            paths = [d / n for n in names] + ([d] if len(tracks) == 1 else [])
            images = ()
            for path in paths:
                if path.is_dir() and path.name != OUT:
                    images = tuple(
                        sorted(
                            (
                                p
                                for p in path.iterdir()
                                if p.is_file()
                                and p.suffix.lower() in IMAGES
                                and not p.name.startswith((".", "~"))
                            ),
                            key=natural,
                        )
                    )
                    if images:
                        break
            if not images:
                issues.append(f"{audio.name} 缺少圖片，請放在「{audio.stem}_圖片」內")
                continue
            jobs.append(Song(audio, lyric, images))
    if not jobs and not issues:
        issues.append("等待歌曲。可選單曲資料夾或包含多個單曲資料夾的上層目錄。")
    return jobs, issues
