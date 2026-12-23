# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 統一啟動入口
僅保留 PyQt6 專業剪輯工作室介面（舊版 Tkinter 介面已封存於本機 Git 基線提交）。
若缺少 PyQt6 或啟動發生異常，會寫入完整 traceback 至 dreamer.log 並彈出明確提示，不再靜默吞掉錯誤。
"""

import multiprocessing
import os
import sys

# Windows pythonw.exe 無主控台時 sys.stdout / sys.stderr 會是 None，
# 會導致 huggingface_hub / stable-ts 內部的 tqdm 進度條拋出
# AttributeError: 'NoneType' object has no attribute 'write'！
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from core.logging_utils import get_log_file_path, get_logger, setup_logging


def _show_fatal_dialog(title: str, message: str):
    """在 PyQt6 尚未載入或崩潰時，使用 Windows 原生 MessageBox / Tkinter 顯示明確錯誤。"""
    try:
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
    except Exception:
        pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, message)
        root.destroy()
        return
    except Exception:
        pass
    print(f"[{title}]\n{message}", file=sys.stderr)


def main():
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["--cine-worker"]:
        from core.cinematic.worker import main as run_song
        sys.exit(run_song(sys.argv[2:]))
    if sys.argv[1:2] == ["--separate"]:
        from core.separation import main as separate
        sys.exit(separate(sys.argv[2:]))
    if sys.argv[1:2] == ["--cine-folder"]:
        from studio.cinematic_dialog import standalone
        sys.exit(standalone(sys.argv[2] if len(sys.argv) > 2 else ""))
    if sys.argv[1:] in (["--rc-model-download"], ["--rc-model-offline"]):
        from core.release_check import check_model
        sys.exit(check_model(download=sys.argv[1] == "--rc-model-download"))
    if sys.argv[1:] in (["--self-test"], ["--rc-test"]):
        from core.release_check import run
        sys.exit(run(extended=sys.argv[1] == "--rc-test"))
    log_path = setup_logging()
    logger = get_logger("launcher")

    try:
        import PyQt6  # noqa: F401
    except ImportError as exc:
        logger.exception("缺少必要介面套件 PyQt6")
        _show_fatal_dialog(
            "缺少必要套件 PyQt6 — Dreamer Studio Pro",
            "找不到 PyQt6，無法啟動 Dreamer Studio Pro。\n\n"
            "請先雙擊資料夾內的「安裝進階套件.bat」完成環境安裝，\n"
            "或手動執行：python -m pip install -r requirements.txt\n\n"
            f"詳細錯誤：{exc}\n"
            f"日誌位置：{log_path}",
        )
        sys.exit(1)

    splash = None
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

        app = QApplication.instance() or QApplication(sys.argv)
        splash = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.SplashScreen)
        splash.setFixedSize(360, 128)
        splash.setStyleSheet(
            "QWidget { background-color: #0E1320; border: 1px solid #2A3655; border-radius: 14px; }"
            "QLabel { border: none; background: transparent; }"
        )
        slay = QVBoxLayout(splash)
        slay.setContentsMargins(24, 20, 24, 20)
        slay.setSpacing(6)
        t_lbl = QLabel("✨ Dreamer Studio Pro")
        t_lbl.setStyleSheet("color: #38BDF8; font-size: 18px; font-weight: 800; font-family: 'Microsoft JhengHei UI';")
        t_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s_lbl = QLabel("正在喚醒 AI 歌詞與 GPU 剪輯工作室...")
        s_lbl.setStyleSheet("color: #94A3B8; font-size: 12px; font-family: 'Microsoft JhengHei UI';")
        s_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        slay.addWidget(t_lbl)
        slay.addWidget(s_lbl)
        screen = app.primaryScreen()
        if screen:
            g = screen.availableGeometry()
            splash.move(g.x() + (g.width() - splash.width()) // 2, g.y() + (g.height() - splash.height()) // 2)
        splash.show()
        app.processEvents()
    except Exception:
        splash = None

    try:
        from studio_app import launch_studio_app
        launch_studio_app(splash=splash)
    except SystemExit:
        raise
    except Exception as exc:
        logger.exception("Dreamer Studio Pro 啟動或執行階段發生未預期錯誤")
        _show_fatal_dialog(
            "Dreamer Studio Pro 啟動失敗",
            "程式發生未預期錯誤而中止，完整錯誤追蹤已記錄至日誌檔：\n"
            f"{get_log_file_path()}\n\n"
            f"錯誤摘要：{type(exc).__name__}: {exc}",
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
