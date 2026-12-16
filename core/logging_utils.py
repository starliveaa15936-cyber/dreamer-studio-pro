# -*- coding: utf-8 -*-
"""
統一日誌工具：將所有警告、異常與完整 traceback 寫入自動輪替的 dreamer.log，
避免 except Exception 靜默吞掉錯誤，並支援唯讀安裝目錄自動切換到 %LOCALAPPDATA%
以及測試環境透過 force=True 重導向至獨立暫存資料夾。
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from core.credential_guard import SafeFormatter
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


def reset_logging() -> None:
    """關閉並移除既有日誌 handler，供測試隔離切換日誌目錄。"""
    global _LOG_INITIALIZED, _LOG_FILE_PATH
    root = logging.getLogger("dreamer")
    for h in list(root.handlers):
        try:
            h.flush()
            h.close()
        except Exception:
            pass
        root.removeHandler(h)
    _LOG_INITIALIZED = False
    _LOG_FILE_PATH = None


def setup_logging(
    base_dir: Optional[str] = None,
    level: int = logging.INFO,
    force: bool = False,
) -> str:
    """初始化 Dreamer Studio 全域檔案日誌（單檔最大 2MB，保留 2 份輪替檔）。"""
    global _LOG_INITIALIZED, _LOG_FILE_PATH
    if force:
        reset_logging()
    elif _LOG_INITIALIZED and _LOG_FILE_PATH:
        return _LOG_FILE_PATH

    root = logging.getLogger("dreamer")
    env_dir = os.environ.get("DREAMER_LOG_DIR", "").strip()
    target_base = base_dir if base_dir is not None else (env_dir or None)
    log_dir = get_writable_app_dir(target_base)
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
            formatter = SafeFormatter(
                "%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            handler.setFormatter(formatter)
            root.addHandler(handler)
        except Exception:
            sh = logging.StreamHandler(sys.stderr)
            sh.setFormatter(SafeFormatter())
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
