# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 多專案管理庫 (.dsp.json) 與批次佇列渲染引擎（純後端，無 Qt 依賴）。
"""

from datetime import datetime
import os
import re
import sys
import threading
import uuid
from typing import Callable, Dict, List, Optional, Sequence

from core.credential_guard import public_data
from core.config import load_json_safe, save_json_atomic
from core.logging_utils import get_logger

logger = get_logger("projects")


def get_projects_dir() -> str:
    """回傳專案庫資料夾（測試模式跟隨 DREAMER_CONFIG_DIR，正式模式置於 %LOCALAPPDATA%\\DreamerStudioPro\\projects）。"""
    env_dir = os.environ.get("DREAMER_CONFIG_DIR", "").strip()
    if env_dir:
        d = os.path.join(env_dir, "projects")
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "DreamerStudioPro", "projects")
    else:
        d = os.path.join(os.path.expanduser("~"), ".config", "DreamerStudioPro", "projects")
    os.makedirs(d, exist_ok=True)
    return d


def _slugify_project_id(name: str) -> str:
    clean = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", (name or "").strip()).strip("_")[:36]
    return f"{clean or 'project'}_{uuid.uuid4().hex[:6]}"


class ProjectLibrary:
    """多歌曲專案持久化管理（每首歌獨立一份 .dsp.json，隨時切換微調與加入批次佇列）。"""

    def __init__(self, root_dir: Optional[str] = None):
        self._root = root_dir

    @property
    def root_dir(self) -> str:
        d = self._root or get_projects_dir()
        os.makedirs(d, exist_ok=True)
        return d

    def list_projects(self) -> List[Dict]:
        items: List[Dict] = []
        d = self.root_dir
        for fn in os.listdir(d):
            if not fn.endswith(".dsp.json"):
                continue
            fp = os.path.join(d, fn)
            data = load_json_safe(fp)
            if not data:
                continue
            sess = data.get("session") or {}
            lrc = str(sess.get("lyrics_text") or "")
            lrc_cnt = len([ln for ln in lrc.splitlines() if ln.strip()])
            items.append({
                "id": str(data.get("id") or fn[:-9]),
                "name": str(data.get("name") or sess.get("song_title") or fn[:-9]),
                "audio_path": str(sess.get("audio_path") or ""),
                "visual_path": str(sess.get("visual_path") or ""),
                "lyric_count": lrc_cnt,
                "updated_at": str(data.get("updated_at") or ""),
                "path": fp,
            })
        items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
        return items

    def _resolve_project_path(self, project_id: str) -> str:
        pid = (project_id or "").strip()
        if (
            not pid
            or pid in (".", "..")
            or ".." in pid
            or "/" in pid
            or "\\" in pid
            or ":" in pid
            or "\x00" in pid
            or os.path.basename(pid) != pid
        ):
            raise ValueError(f"不合法的專案 ID：{project_id!r}")
        root_abs = os.path.abspath(self.root_dir)
        target_abs = os.path.abspath(os.path.join(root_abs, f"{pid}.dsp.json"))
        try:
            in_root = os.path.commonpath([root_abs, target_abs]) == root_abs
        except ValueError:
            in_root = False
        if not in_root or os.path.dirname(target_abs) != root_abs:
            raise ValueError(f"專案路徑超出允許目錄：{project_id!r}")
        return target_abs

    def save_project(
        self,
        name: str,
        session_payload: Dict,
        settings_payload: Dict,
        project_id: Optional[str] = None,
    ) -> Dict:
        pid = (project_id or "").strip() or _slugify_project_id(name)
        fp = self._resolve_project_path(pid)
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        safe_settings = dict(settings_payload or {})
        safe_settings.pop("gemini_api_key", None)
        doc = {
            "schema_version": 1,
            "id": pid,
            "name": (name or "").strip() or "未命名專案",
            "updated_at": now_iso,
            "session": dict(session_payload or {}),
            "settings": safe_settings,
        }
        if not save_json_atomic(fp, doc, compact=False):
            raise OSError(f"無法寫入專案檔：{fp}")
        return {
            "id": pid,
            "name": doc["name"],
            "updated_at": now_iso,
            "path": fp,
        }

    def load_project(self, project_id: str) -> Optional[Dict]:
        fp = self._resolve_project_path(project_id)
        return load_json_safe(fp)

    def delete_project(self, project_id: str) -> bool:
        fp = self._resolve_project_path(project_id)
        if os.path.isfile(fp):
            try:
                os.remove(fp)
                return True
            except OSError:
                logger.warning("刪除專案檔失敗：%s", fp, exc_info=True)
        return False


class BatchRenderQueue:
    """多曲批次佇列渲染管理器，依序執行所有待渲染歌曲並即時回報進度。"""

    def __init__(self):
        self.jobs: List[Dict] = []

    def add_job(
        self,
        *,
        title: str,
        audio_path: str,
        visual_path: str,
        cd_cover_path: str,
        lyrics_text: str,
        output_path: str,
        style_cfg: Dict,
        subtitles: List,
        short_job: Optional[Dict] = None,
        short_jobs: Sequence[Dict] = (),
        start_sec: float = 0.0,
        end_sec: Optional[float] = None,
    ) -> Dict:
        shorts = [dict(sj) for sj in (short_jobs or ([short_job] if short_job else []))]
        job = {
            "id": uuid.uuid4().hex[:8],
            "title": (title or "").strip() or "MV_Rendered",
            "audio_path": audio_path,
            "visual_path": visual_path,
            "cd_cover_path": cd_cover_path,
            "lyrics_text": lyrics_text,
            "output_path": output_path,
            "style_cfg": dict(style_cfg),
            "subtitles": list(subtitles),
            "short_job": shorts[0] if shorts else None,
            "short_jobs": shorts,
            "start_sec": float(start_sec or 0.0),
            "end_sec": (float(end_sec) if end_sec is not None else None),
            "status": "pending",
            "error": "",
            "outputs": [],
        }
        self.jobs.append(job)
        return job

    def remove_job(self, index: int) -> bool:
        if 0 <= index < len(self.jobs):
            self.jobs.pop(index)
            return True
        return False

    def clear_completed(self) -> int:
        before = len(self.jobs)
        self.jobs = [j for j in self.jobs if j.get("status") not in ("done", "cancelled")]
        return before - len(self.jobs)

    def run_all(
        self,
        render_fn: Callable,
        *,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[int, int, float, str], None]] = None,
    ) -> Dict:
        """依序執行所有 pending / error / cancelled 任務，回傳 {'done': int, 'failed': int, 'cancelled': bool, 'outputs': List[str]}。"""
        pending_indices = [i for i, j in enumerate(self.jobs) if j.get("status") in ("pending", "error", "cancelled")]
        total = len(pending_indices)
        done_cnt = 0
        fail_cnt = 0
        all_outputs: List[str] = []
        was_cancelled = False

        for step_idx, job_i in enumerate(pending_indices):
            job = self.jobs[job_i]
            if cancel_event is not None and cancel_event.is_set():
                job["status"] = "cancelled"
                was_cancelled = True
                break

            job["status"] = "running"
            job["error"] = ""
            job["outputs"] = []

            def _sub_prog(pct: float, msg: str, _color: str = "#34D399"):
                if progress_cb:
                    overall = ((step_idx + max(0.0, min(100.0, pct)) / 100.0) / max(1, total)) * 100.0
                    progress_cb(job_i, total, overall, f"[{step_idx + 1}/{total}] {job['title']} · {msg}")

            try:
                shorts = job["short_jobs"]
                main_share = 72.0 if shorts else 100.0
                out_main = render_fn(
                    audio_path=job["audio_path"],
                    visual_path=job["visual_path"],
                    cd_cover_path=job["cd_cover_path"],
                    song_title=job["title"],
                    output_path=job["output_path"],
                    full_subtitles=job["subtitles"],
                    style_cfg=job["style_cfg"],
                    start_sec=float(job.get("start_sec") or 0.0),
                    end_sec=job.get("end_sec"),
                    stage_label=job["title"],
                    prog_range=(0.0, main_share),
                    cancel_event=cancel_event,
                    progress_callback=_sub_prog,
                )
                job["outputs"].append(out_main)
                all_outputs.append(out_main)

                failures = []
                for number, sj in enumerate(shorts, start=1):
                    name = "9:16" if len(shorts) == 1 else f"9:16 {number}/{len(shorts)}"
                    share = (100.0 - main_share) / len(shorts)
                    try:
                        out_sh = render_fn(
                            audio_path=job["audio_path"],
                            visual_path=sj["visual_path"],
                            cd_cover_path=job["cd_cover_path"],
                            song_title=job["title"],
                            output_path=sj["output_path"],
                            full_subtitles=job["subtitles"],
                            style_cfg=sj["style_cfg"],
                            start_sec=sj["start_sec"],
                            end_sec=sj["end_sec"],
                            stage_label=f"{job['title']} ({name})",
                            prog_range=(main_share + share * (number - 1), main_share + share * number),
                            cancel_event=cancel_event,
                            progress_callback=_sub_prog,
                        )
                    except InterruptedError:
                        raise
                    except Exception as exc:  # noqa: BLE001 - the other shorts are still worth making
                        logger.exception("批次佇列短片失敗：%s %s", job["title"], name)
                        failures.append(f"{name}：{exc}")
                        continue
                    job["outputs"].append(out_sh)
                    all_outputs.append(out_sh)
                if failures:
                    raise RuntimeError("；".join(failures))

                job["status"] = "done"
                done_cnt += 1
            except InterruptedError:
                job["status"] = "cancelled"
                was_cancelled = True
                break
            except Exception as exc:
                logger.exception("批次佇列任務失敗：%s", job["title"])
                job["status"] = "error"
                job["error"] = str(exc)
                fail_cnt += 1

        return {
            "done": done_cnt,
            "failed": fail_cnt,
            "cancelled": was_cancelled,
            "outputs": all_outputs,
        }


_SESSION_ASSET_KEYS = ("audio_path", "visual_path", "cd_cover_path",
                       "short_visual_path", "intro_video_path", "outro_video_path")
_SETTINGS_ASSET_KEYS = (
    "short_visual_path", "custom_font_path", "watermark_path",
    "ending_sfx_path", "intro_video_path", "outro_video_path",
    "short_brand_logo_path",
)


def _each_asset(item, change) -> None:
    """片段引用的檔案：素材本身與單鏡 LUT。"""
    for key in ("path", "lut"):
        if isinstance(item, dict) and item.get(key):
            item[key] = change(item[key])


def _each_nested_asset(sess, cfg, change) -> None:
    """額外短片的專屬背景與自訂環境音。"""
    for data in (sess, cfg):
        for clip in data.get("extra_short_clips") or ():
            if isinstance(clip, dict) and clip.get("visual_path"):
                clip["visual_path"] = change(clip["visual_path"])
        mix = data.get("audio_mix")
        if isinstance(mix, dict) and mix.get("ambient_path"):
            mix["ambient_path"] = change(mix["ambient_path"])


def export_project_bundle_zip(project_doc: Dict, output_zip_path: str) -> Dict:
    """
    將專案設定 (.dsp.json) 與所有引用的本機素材（音訊、背景、分鏡、字體、浮水印、片頭片尾）
    一鍵打包為可攜式 .zip 搬家包，換電腦解壓即可無痛開啟。
    """
    import json
    import zipfile

    doc = public_data(project_doc)
    sess = doc.setdefault("session", {})
    cfg = doc.setdefault("settings", {})
    sess.pop("review", None)  # Only means something to the batch on this computer, and holds its paths.
    packed_map: Dict[str, str] = {}

    def _pack_path(raw_p: str) -> str:
        p = str(raw_p or "").strip()
        if not p or not os.path.isfile(p):
            return p
        media = {".mp3", ".flac", ".ogg", ".wav", ".m4a", ".aac", ".opus", ".wma", ".aiff",
                 ".mp4", ".mkv", ".avi", ".mov", ".m4v", ".webm", ".wmv", ".ts", ".mpeg", ".mpg",
                 ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".avif",
                 ".otf", ".ttf", ".ttc", ".woff", ".woff2", ".cube"}
        if any(os.path.splitext(f)[1].lower() not in media for f in (p, os.path.realpath(p))):
            raise ValueError("搬家包僅接受媒體、字型與 LUT，已停止匯出。")
        norm = os.path.normcase(os.path.abspath(p))
        if norm in packed_map:
            return packed_map[norm]
        rel = f"assets/{len(packed_map) + 1:02d}_{os.path.basename(p)}"
        packed_map[norm] = rel
        return rel

    song = str(sess.get("audio_path") or "").strip()
    for k in _SESSION_ASSET_KEYS:
        if sess.get(k):
            sess[k] = _pack_path(sess[k])
    for pattern in (sess.get("shot_patterns") or {}).values():
        if isinstance(pattern, list):
            for shot in pattern:
                _each_asset(shot, _pack_path)
    if sess.get("media_paths"):
        sess["media_paths"] = [_pack_path(p) for p in sess["media_paths"]]
    if sess.get("storyboard_paths"):
        sess["storyboard_paths"] = [_pack_path(p) for p in sess["storyboard_paths"]]
    for key in ("storyboard_items", "overlay_items", "sfx_items"):
        for it in sess.get(key) or ():
            _each_asset(it, _pack_path)
    prelude_dir_raw = str(sess.get("prelude_dir") or "").strip()
    if not prelude_dir_raw and sess.get("enable_prelude") and song:
        from core.cinematic.prelude import folder_beside
        prelude_dir_raw = str(folder_beside(song) or "")  # The folder the opening finds by itself.
    prelude_files: list = []
    if prelude_dir_raw and os.path.isdir(prelude_dir_raw):
        img_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
        for fname in sorted(os.listdir(prelude_dir_raw)):
            if fname.startswith("."):
                continue
            fpath = os.path.join(prelude_dir_raw, fname)
            if os.path.isfile(fpath) and os.path.splitext(fname)[1].lower() in img_exts:
                prelude_files.append((fpath, f"assets/prelude_dir/{fname}"))
        if prelude_files:
            sess["prelude_dir"] = "assets/prelude_dir"
    for k in _SETTINGS_ASSET_KEYS:
        if cfg.get(k):
            cfg[k] = _pack_path(cfg[k])
    _each_nested_asset(sess, cfg, _pack_path)

    parent = os.path.dirname(os.path.abspath(output_zip_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    with zipfile.ZipFile(output_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.dsp.json", json.dumps(doc, ensure_ascii=False, indent=2))
        for abs_p, rel_p in packed_map.items():
            # 找回原始大小寫路徑寫入
            if os.path.isfile(abs_p):
                zf.write(abs_p, arcname=rel_p)
        for abs_p, rel_p in prelude_files:
            if os.path.isfile(abs_p):
                zf.write(abs_p, arcname=rel_p)

    return {"zip_path": output_zip_path, "asset_count": len(packed_map) + len(prelude_files)}


def import_project_bundle_zip(zip_path: str, extract_dir: str) -> Dict:
    """
    安全解壓可攜式專案搬家包 (.zip)，防 Zip Slip 路徑穿越，並將相對素材路徑還原為本機絕對路徑。
    """
    import json
    import zipfile

    if not zip_path or not os.path.isfile(zip_path):
        raise FileNotFoundError(f"找不到搬家包：{zip_path}")
    os.makedirs(extract_dir, exist_ok=True)
    root_abs = os.path.abspath(extract_dir)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            target = os.path.abspath(os.path.join(root_abs, member.filename))
            if not (target == root_abs or target.startswith(root_abs + os.sep)):
                raise ValueError(f"偵測到不安全的壓縮檔路徑：{member.filename}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                dst_f.write(src_f.read())

    proj_json = os.path.join(root_abs, "project.dsp.json")
    if not os.path.isfile(proj_json):
        raise ValueError("搬家包內缺少 project.dsp.json")
    with open(proj_json, "r", encoding="utf-8") as f:
        doc = json.load(f)

    def _resolve_rel(raw_p: str) -> str:
        p = str(raw_p or "").strip()
        if not p:
            return p
        cand = os.path.abspath(os.path.join(root_abs, p))
        return cand if os.path.isfile(cand) else p

    sess = doc.get("session") or {}
    cfg = doc.get("settings") or {}
    for k in _SESSION_ASSET_KEYS:
        if sess.get(k):
            sess[k] = _resolve_rel(sess[k])
    for pattern in (sess.get("shot_patterns") or {}).values():
        if isinstance(pattern, list):
            for shot in pattern:
                _each_asset(shot, _resolve_rel)
    if sess.get("media_paths"):
        sess["media_paths"] = [_resolve_rel(p) for p in sess["media_paths"]]
    if sess.get("storyboard_paths"):
        sess["storyboard_paths"] = [_resolve_rel(p) for p in sess["storyboard_paths"]]
    for key in ("storyboard_items", "overlay_items", "sfx_items"):
        for it in sess.get(key) or ():
            _each_asset(it, _resolve_rel)
    if sess.get("prelude_dir"):
        p_dir = str(sess.get("prelude_dir") or "").strip()
        cand_dir = os.path.abspath(os.path.join(root_abs, p_dir))
        if p_dir and os.path.isdir(cand_dir):
            sess["prelude_dir"] = cand_dir
    for k in _SETTINGS_ASSET_KEYS:
        if cfg.get(k):
            cfg[k] = _resolve_rel(cfg[k])
    _each_nested_asset(sess, cfg, _resolve_rel)
    return doc
