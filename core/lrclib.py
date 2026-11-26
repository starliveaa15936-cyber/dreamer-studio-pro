# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — LRCLIB 免費同步歌詞搜尋模組（純 stdlib urllib，零外部套件）。
支援查詢已發行歌曲的 LRC 同步歌詞或純文字歌詞，並保留完整離線可用性。
"""

import json
import urllib.parse
import urllib.request
from typing import Dict, List

from core.logging_utils import get_logger

logger = get_logger("lrclib")

LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"


def search_lrclib(query: str, timeout: float = 6.0, limit: int = 15) -> List[Dict]:
    """
    查詢 LRCLIB 公開 API（免費免 API Key）。
    回傳結果清單，每筆包含 track_name、artist_name、album_name、duration、synced_lyrics、plain_lyrics。
    """
    q = str(query or "").strip()
    if not q:
        return []

    url = f"{LRCLIB_SEARCH_URL}?{urllib.parse.urlencode({'q': q})}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "DreamerStudioPro/2.2 (https://local.dreamer.studio)",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, list):
            return []
        out: List[Dict] = []
        for item in data[:limit]:
            if not isinstance(item, dict):
                continue
            synced = str(item.get("syncedLyrics") or "").strip()
            plain = str(item.get("plainLyrics") or "").strip()
            if not synced and not plain:
                continue
            out.append({
                "track_name": str(item.get("trackName") or item.get("name") or "").strip(),
                "artist_name": str(item.get("artistName") or "").strip(),
                "album_name": str(item.get("albumName") or "").strip(),
                "duration": float(item.get("duration") or 0.0),
                "synced_lyrics": synced,
                "plain_lyrics": plain,
                "has_synced": bool(synced),
            })
        return out
    except Exception:
        logger.exception("LRCLIB 歌詞搜尋失敗：%s", q)
        raise
