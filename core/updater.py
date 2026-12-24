# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 自動版本檢查與更新提示（純後端，無 Qt 依賴）。
"""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request
from typing import Dict, List, Optional, Tuple

APP_VERSION = "4.0.0-rc.6"
GITHUB_REPO = "starliveaa15936-cyber/dreamer-studio-pro"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"


def parse_semver(ver: str) -> Tuple[int, int, int]:
    """將 'v2.13.0' 或 '3.0.0' 解析為 (major, minor, patch) 整數元組。"""
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(ver or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _release_key(value):
    version = parse_semver(value)
    suffix = re.search(r"-(alpha|beta|rc)[.-]?(\d*)", str(value), re.I)
    if not suffix:
        return version, 3, 0
    stage = {"alpha": 0, "beta": 1, "rc": 2}[suffix.group(1).lower()]
    return version, stage, int(suffix.group(2) or 0)


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    return _release_key(latest) > _release_key(current)


def _newest(names) -> str:
    """標籤名稱中最新的版本。都不是版本號時回傳空字串。"""
    return max((str(n).strip() for n in names if parse_semver(n) != (0, 0, 0)), key=_release_key, default="")


def _tags_from_git(timeout_sec: float = 20.0) -> Optional[List[str]]:
    """
    用這台電腦上已登入的 git 查版本標籤，查不到時回傳 None。
    只使用 git 自己保存的登入，不經手也不保存憑證。沒有登入時直接失敗，不跳出登入視窗。
    """
    # Windows 會先找目前資料夾，所以只接受 PATH 裡其他資料夾的 git。
    name, here = "git.exe" if os.name == "nt" else "git", Path.cwd().resolve()
    git = next((str(Path(p) / name) for p in os.get_exec_path()
                if os.path.isabs(p) and Path(p).resolve() != here and (Path(p) / name).is_file()), None)
    if not git:
        return None
    try:
        # 逾時只會結束 git 本身。用管線接結果的話，會繼續等它的子程序，等多久都不會停，所以寫到暫存檔。
        # lowSpeedTime 讓子程序在連線沒有動靜時也自己結束。
        with tempfile.TemporaryFile() as out:
            subprocess.run(
                [git, "-c", "http.lowSpeedLimit=1", "-c", "http.lowSpeedTime=15",
                 "ls-remote", "--tags", "--refs", f"https://github.com/{GITHUB_REPO}.git"],
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL, timeout=timeout_sec, check=True,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": ""},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out.seek(0)
            lines = out.read().decode("utf-8", errors="ignore").splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    return [line.rpartition("refs/tags/")[2] for line in lines]


def check_github_update(current_version: str = APP_VERSION, timeout_sec: float = 4.5) -> Dict:
    """
    查詢 GitHub Releases / Tags 取得最新版本資訊。專案不公開時，改用使用者已登入的 git 查詢。
    回傳：{'ok': bool, 'has_update': bool, 'current': str, 'latest': str, 'url': str, 'message': str}
    """
    headers = {"User-Agent": f"DreamerStudioPro/{current_version}", "Accept": "application/vnd.github+json"}
    latest_tag = hint = ""
    html_url = GITHUB_RELEASES_URL

    def failed(message):
        return {"ok": False, "has_update": False, "current": current_version, "latest": "",
                "url": GITHUB_RELEASES_URL, "message": message}

    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            latest_tag = str(data.get("tag_name") or "").strip()
            html_url = str(data.get("html_url") or GITHUB_RELEASES_URL).strip()
    except Exception:
        # 若尚未建立 GitHub Release，自動退回查詢最新 Git Tag
        try:
            req_t = urllib.request.Request(
                f"https://api.github.com/repos/{GITHUB_REPO}/tags?per_page=5",
                headers=headers,
            )
            with urllib.request.urlopen(req_t, timeout=timeout_sec) as resp:
                tags = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if isinstance(tags, list):
                latest_tag = _newest(t.get("name") or "" for t in tags if isinstance(t, dict))
        except Exception as exc:
            if getattr(exc, "code", None) != 404:
                return failed(f"無法連線至 GitHub 檢查更新：{exc}")
            # GitHub 對沒登入的查詢隱藏私人專案，一律回 404。
            names = _tags_from_git()
            if names is None:
                return failed("這個 GitHub 專案不公開，這台電腦的 git 也讀不到。請安裝 git，用有權限的 GitHub 帳號登入後再試。")
            latest_tag, hint = _newest(names), "專案不公開，瀏覽器要先登入 GitHub 才能下載。"

    if not latest_tag:
        return {
            "ok": True,
            "has_update": False,
            "current": current_version,
            "latest": current_version,
            "url": html_url,
            "message": f"目前已是最新版本 (v{current_version})",
        }

    has_upd = is_newer_version(latest_tag, current_version)
    msg = (
        f"發現新版本 {latest_tag}（目前 v{current_version}），可前往 GitHub 下載更新！{hint}"
        if has_upd
        else f"目前已是最新版本 (v{current_version}，遠端最新 {latest_tag})"
    )
    return {
        "ok": True,
        "has_update": has_upd,
        "current": current_version,
        "latest": latest_tag,
        "url": html_url,
        "message": msg,
    }
