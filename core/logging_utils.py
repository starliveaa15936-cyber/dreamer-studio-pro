# -*- coding: utf-8 -*-
"""
統一日誌工具：將所有警告、異常與完整 traceback 寫入自動輪替的 dreamer.log，
避免 except Exception 靜默吞掉錯誤，並支援唯讀安裝目錄自動切換到 %LOCALAPPDATA%。
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from typing import Optional

_LOG_INITIALIZED = False
_LOG_FILE_PATH: Optional[str] = None


def get_writable_app_dir(base_dir: Optional[str] = None) -> str:
    """
    優先使用程式所在資料夾；若程式安裝在唯讀位置（如 Program Files），
    自動退回至使用者可寫入的 %LOCALAPPDATA%\\DreamerStudioPro。
    """
    if base_dir is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        os.makedirs(base_dir, exist_ok=True)
        probe = os.path.join(base_dir, ".dreamer_write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return base_dir
    except Exception:
        local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        fallback = os.path.join(local_app, "DreamerStudioPro")
        os.makedirs(fallback, exist_ok=True)
        return fallback


def setup_logging(base_dir: Optional[str] = None, level: int = logging.INFO) -> str:
    """初始化 Dreamer Studio 全域檔案日誌（單檔最大 2MB，保留 2 份輪替檔）。"""
    global _LOG_INITIALIZED, _LOG_FILE_PATH
    root = logging.getLogger("dreamer")
    if _LOG_INITIALIZED and _LOG_FILE_PATH:
        return _LOG_FILE_PATH

    log_dir = get_writable_app_dir(base_dir)
    log_path = os.path.join(log_dir, "dreamer.log")

    root.setLevel(level)
    root.propagate = False

    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        try:
            handler = RotatingFileHandler(
                log_path,
                maxBytes=2 * 1024 * 1024,
                backupCount=2,
                encoding="utf-8",
            )
            formatter = logging.Formatter(
                "%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            handler.setFormatter(formatter)
            root.addHandler(handler)
        except Exception:
            # 極端情況下若連備援資料夾也無法建立日誌檔，退回 stderr
            sh = logging.StreamHandler(sys.stderr)
            root.addHandler(sh)

    _LOG_INITIALIZED = True
    _LOG_FILE_PATH = log_path
    return log_path


def get_logger(name: str) -> logging.Logger:
    """取得模組專屬 logger（掛在 dreamer 命名空間下）。"""
    if not _LOG_INITIALIZED:
        setup_logging()
    return logging.getLogger(f"dreamer.{name}")


def get_log_file_path() -> str:
    if not _LOG_FILE_PATH:
        return setup_logging()
    return _LOG_FILE_PATH
