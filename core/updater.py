# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 自動版本檢查與更新提示（純後端，無 Qt 依賴）。
"""

import json
import re
import urllib.request
from typing import Dict, Tuple

APP_VERSION = "4.0.0-rc.6"
GITHUB_REPO = "starliveaa15936-cyber/dreamer-studio-pro"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"


def parse_semver(ver: str) -> Tuple[int, int, int]:
    """將 'v2.13.0' 或 '3.0.0' 解析為 (major, minor, patch) 整數元組。"""
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(ver or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    def release_key(value):
        version = parse_semver(value)
        suffix = re.search(r"-(alpha|beta|rc)[.-]?(\d*)", str(value), re.I)
        if not suffix:
            return version, 3, 0
        stage = {"alpha": 0, "beta": 1, "rc": 2}[suffix.group(1).lower()]
        return version, stage, int(suffix.group(2) or 0)

    return release_key(latest) > release_key(current)


def check_github_update(current_version: str = APP_VERSION, timeout_sec: float = 4.5) -> Dict:
    """
    查詢 GitHub Releases / Tags 取得最新版本資訊。
    回傳：{'ok': bool, 'has_update': bool, 'current': str, 'latest': str, 'url': str, 'message': str}
    """
    headers = {"User-Agent": f"DreamerStudioPro/{current_version}", "Accept": "application/vnd.github+json"}
    latest_tag = ""
    html_url = GITHUB_RELEASES_URL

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
            if isinstance(tags, list) and tags:
                best = max((str(t.get("name") or "") for t in tags if isinstance(t, dict)), key=parse_semver, default="")
                latest_tag = best.strip()
        except Exception as exc:
            return {
                "ok": False,
                "has_update": False,
                "current": current_version,
                "latest": "",
                "url": GITHUB_RELEASES_URL,
                "message": f"無法連線至 GitHub 檢查更新：{exc}",
            }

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
        f"發現新版本 {latest_tag}（目前 v{current_version}），可前往 GitHub 下載更新！"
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
