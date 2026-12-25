# -*- coding: utf-8 -*-
"""
批次轉待審的歌，由人在工作室修好、存回專案庫之後，讓批次直接用那份專案出片。

待審專案帶著一個來源記號（音檔＋歌詞檔）。工作室存檔時會把記號一起存下，批次靠它認出是哪一首；
音檔或歌詞檔之後換過，記號就對不上，會照新的檔案重新對時。
"""

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from core.automation_pipeline import _review_is_untouched, compute_job_fingerprint
from core.clip_track import parse_range
from core.config import load_json_safe
from core.lyric_match import natural
from core.lyrics_ops import parse_time_str
from core.projects import ProjectLibrary

# 這些設定有改過，才用專案指定的短片段落；否則和同批的歌一樣自動挑副歌
_SHORT_RANGE_KEYS = ("short_start_str", "short_end_str", "extra_short_clips")


def review_source(audio_path: str, lyrics_path: str = "") -> str:
    """認得出是不是同一首歌、同一份歌詞。副檔名也算：把 .lrc 改成 .txt 就是要 AI 重新對時。"""
    return compute_job_fingerprint(
        audio_path=str(Path(audio_path).resolve()), lyrics_path=lyrics_path or "", visual_path="",
        options_signature={"review": os.path.splitext(lyrics_path or "")[1].lower()})


def review_mark(session: Dict) -> Optional[Dict]:
    """專案的來源記號；記號不完整，或專案已經換成別首歌時沒有。"""
    mark = session.get("review")
    if not isinstance(mark, dict) or not mark.get("source"):
        return None
    same = [os.path.normcase(os.path.abspath(str(p or "."))) for p in (mark.get("audio"), session.get("audio_path"))]
    return mark if same[0] == same[1] else None


def opened_state(session: Dict, settings: Dict) -> Dict:
    """工作室剛打開待審專案時的樣子。之後存檔時跟它不同的，才是人改過的。"""
    return json.loads(json.dumps({
        "settings": settings, "shots": session.get("storyboard_items") or [], "visual": session.get("visual_path") or ""}))


def left_to_check(session: Dict) -> Tuple[int, int]:
    """還沒確認的紅字與 AI 補詞句數。"""
    return len(set(session.get("unmatched_lines") or ())), len(set(session.get("supplemented_lines") or ()))


def find_fixed_projects(folders: Sequence[str]) -> Dict[str, Dict]:
    """專案庫與指定資料夾裡，有人存過的待審專案（來源記號 → 專案）。同一首歌存過好幾份時用最新的。"""
    found: Dict[str, Tuple[int, Dict]] = {}
    for folder in dict.fromkeys(os.path.abspath(f) for f in (ProjectLibrary().root_dir, *folders)):
        for path in sorted(Path(folder).glob("*.dsp.json")) if os.path.isdir(folder) else ():
            doc = load_json_safe(str(path))
            session = doc.get("session") if isinstance(doc, dict) else None
            mark = review_mark(session) if isinstance(session, dict) else None
            if not mark or _review_is_untouched(str(path)):
                continue
            saved = path.stat().st_mtime_ns
            if mark["source"] not in found or saved > found[mark["source"]][0]:
                found[mark["source"]] = (saved, _read_project(doc, session, mark, str(path)))
    return {source: project for source, (_, project) in found.items()}


def waiting_songs(library: ProjectLibrary) -> List[Dict]:
    """專案庫裡還要人處理的待審歌曲。同一首歌以最新存的那份為準；已經修好的不列。

    own_id：之前修到一半時存的專案，再存就寫回同一份。
    """
    songs: Dict[str, Tuple[int, Dict]] = {}
    for item in library.list_projects():
        doc = library.load_project(item["id"]) or {}
        session = doc.get("session")
        mark = review_mark(session) if isinstance(session, dict) else None
        if not mark:
            continue
        original = _review_is_untouched(item["path"])
        # 人存過的一定比產線原樣寫出的優先
        rank = (not original, os.stat(item["path"]).st_mtime_ns)
        if mark["source"] in songs and songs[mark["source"]][0] > rank:
            continue
        red, added = left_to_check(session)
        songs[mark["source"]] = (rank, {
            "id": item["id"], "own_id": "" if original else item["id"], "source": mark["source"],
            "title": str(session.get("song_title") or "") or item["name"].removeprefix("[待審] "),
            "red": red, "added": added, "reasons": [str(r) for r in mark.get("reasons") or ()], "done": not original and not red and not added,
        })
    return sorted((song for _, song in songs.values() if not song["done"]), key=lambda s: natural(s["title"]))


def _read_project(doc: Dict, session: Dict, mark: Dict, path: str) -> Dict:
    settings = dict(doc.get("settings") or {})
    opened = mark.get("opened")
    shots = [dict(it) for it in session.get("storyboard_items") or () if isinstance(it, dict)]
    visual = str(session.get("visual_path") or "")
    if isinstance(opened, dict):
        before = opened.get("settings") or {}
        changed = {k: v for k, v in settings.items() if k not in before or before[k] != v}
        own_pictures = shots != opened.get("shots") or visual != opened.get("visual")
    else:  # 直接改待審檔，看不出改了哪些：整份照用
        changed, own_pictures = settings, True

    on_track = [it for key in ("overlay_items", "sfx_items") for it in session.get(key) or () if isinstance(it, dict)]
    clips = [c for c in session.get("extra_short_clips") or () if isinstance(c, dict)]
    files = [str(it.get(k) or "") for it in (shots if own_pictures else []) + on_track for k in ("path", "lut")]
    files += [visual if own_pictures else "", str(session.get("cd_cover_path") or "")]
    files += [str(c.get("visual_path") or "") for c in clips]
    kept = {k: v for k, v in session.items() if k != "review"}
    digest = json.dumps([kept, changed], sort_keys=True, ensure_ascii=False, default=str)
    return {
        "path": path,
        "name": str(doc.get("name") or os.path.basename(path)),
        "session": session,
        "changed": changed,
        "own_pictures": own_pictures,
        "shots": shots,
        "clips": clips,
        "files": list(dict.fromkeys(f for f in files if f)),
        "digest": hashlib.sha256(digest.encode("utf-8")).hexdigest(),
    }


def missing_files(project: Dict) -> List[str]:
    return [os.path.basename(f) for f in project["files"] if not os.path.isfile(f)]


def main_range(project: Dict, duration: float) -> Tuple[float, Optional[float]]:
    """在工作室裁過的主片範圍；沒裁過就是整首。範圍不合理時丟出 ValueError。"""
    changed = project["changed"]
    return parse_range(changed.get("main_trim_start"), changed.get("main_trim_end"), duration)


def short_ranges(project: Dict, duration: float) -> List[Tuple[float, float, str, str]]:
    """在工作室改過的短片段落 [(起, 訖, 名稱, 專屬背景)]；沒改過時為空，由批次自動挑。"""
    if not any(key in project["changed"] for key in _SHORT_RANGE_KEYS):
        return []
    before = ((project["session"].get("review") or {}).get("opened") or {}).get("settings") or {}
    settings = {**before, **project["changed"]}
    first = [parse_time_str(str(settings.get(k) or "")) for k in _SHORT_RANGE_KEYS[:2]]
    spans = [(first[0], first[1], "短片", "")]
    spans += [(float(c.get("start") or 0), float(c.get("end") or 0), str(c.get("label") or ""),
               str(c.get("visual_path") or "")) for c in project["clips"]]
    out = []
    for start, end, label, visual in spans:
        end = end if end > start else start + 30.0
        start = min(start, max(0.0, duration - 1.0))
        out.append((round(start, 2), round(min(max(start + 1.0, end), duration), 2), label, visual))
    return out


def session_render_cfg(session: Dict, duration: float) -> Dict:
    """專案內容（不是風格）裡，算圖需要的部分。工作室的批次佇列與無人值守批次共用。"""
    return {
        "enable_short_cta": False,  # Only the shorts have it.
        "enable_prelude": bool(session.get("enable_prelude", False)),
        "prelude_style": session.get("prelude_style", "classic"),
        "prelude_dir": str(session.get("prelude_dir") or ""),
        "prelude_gap": float(session.get("prelude_gap", 1.0)),
        "prelude_marks": dict(session.get("prelude_marks") or {}),
        "prelude_credit": str(session.get("prelude_credit") or ""),
        "prelude_colour": str(session.get("prelude_colour") or "style"),
        "prelude_weather": str(session.get("prelude_weather") or "none"),
        "aligned_lines_cache": list(session.get("aligned_lines_cache") or []),
        "storyboard_paths": list(session.get("storyboard_paths") or []),
        "storyboard_items": list(session.get("storyboard_items") or []),
        "overlay_items": list(session.get("overlay_items") or []),
        "storyboard_duration": duration,
        "total_duration_sec": duration,
    }
