"""Offline smoke check for the source tree and the Windows distribution."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import traceback


def _exercise_release(win, work, results):
    import wave
    from PIL import Image
    from core.remotion_bridge import render_mv_with_remotion
    from core.render_engine import render_mv_video
    from core.projects import export_project_bundle_zip, import_project_bundle_zip
    from core.updater import is_newer_version
    import imageio_ffmpeg

    image = str(work / "舊版 圖片.png")
    audio = str(work / "sample.wav")
    Image.new("RGB", (640, 360), (45, 85, 165)).save(image)
    with wave.open(audio, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(48000))
    from studio.gen_dialog import Generator
    from PyQt6.QtWidgets import QLineEdit
    from PyQt6 import sip
    dialog = Generator(win.media_bin)
    try:
        dialog.provider.setCurrentIndex(2)
        results["personal_key"] = (
            dialog.personal and dialog.key_input.echoMode() == QLineEdit.EchoMode.Password
            and not dialog.key_panel.isHidden() and not dialog.confirm.isChecked()
            and dialog.spec(True).provider == "studio" and dialog.spec(True).seconds == 0
        )
    finally:
        dialog.reject()
        sip.delete(dialog)
    previous = {"storyboard_paths": [image, image], "song_title": "升級測試",
                "lyrics_text": "00:00.00, first"}
    win.load_session_state(previous)
    results["upgrade"] = (win.storyboard_paths == [image, image]
                          and win.ent_song_title.text() == previous["song_title"]
                          and is_newer_version("4.0.0-rc.3", "4.0.0-rc.2")
                          and is_newer_version("4.0.0", "4.0.0-rc.3"))
    original_duration = win.audio_duration
    try:
        win.audio_duration = 20
        win.ent_main_trim_start.setText("00:17")
        win.ent_main_trim_start.editingFinished.emit()
        results["trim_preview"] = (win.preview_time == 17 and win._get_main_trim_range() == (17, None))
    finally:
        win._reset_main_trim()
        win.audio_duration = original_duration
    win.is_aligning = True
    win._set_busy(True)
    results["exclusive"] = not win.btn_ai_align.isEnabled() and not win.btn_missing_lyrics.isEnabled()
    win._on_worker_finished("align")
    results["recovery"] = win._checkpoint(True)
    archive = str(work / "transfer.zip")
    doc = {"session": win._build_session_snapshot_dict(), "settings": {"apiKey": "test-only"}}
    export_project_bundle_zip(doc, archive)
    restored = import_project_bundle_zip(archive, str(work / "restore"))
    results["portable"] = ("apiKey" not in restored["settings"] and
                           all(Path(item["path"]).is_file() for item in restored["session"]["storyboard_items"]))
    cfg = {**win._collect_render_style_cfg(), "storyboard_items": [], "width": 640, "height": 360, "fps": 24, "enable_wave": False, "enable_cd": False,
           "enable_intro_card": False, "enable_subtitles": False, "enable_gpu": False}
    common = dict(audio_path=audio, visual_path=image, song_title="RC3", full_subtitles=[], style_cfg=cfg)
    video = str(work / "render.mp4")
    render_mv_video(**common, cd_cover_path="", output_path=video, enable_parallel=False)
    results["encode_decode"] = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-xerror", "-i", video,
         "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
        capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ).returncode == 0
    still = str(work / "remotion.png")
    render_mv_with_remotion(**common, output_path=still, still_frame=6)
    with Image.open(still) as frame:
        frame.load()
        results["remotion_still"] = min(frame.size) > 0


def run(extended=False):
    report = Path(tempfile.gettempdir()) / "dreamer-beta-check.json"
    results = {}
    if extended:
        report = report.with_name("dreamer-rc-check.json")
    try:
        with tempfile.TemporaryDirectory() as work:
            os.environ.update(
                LOCALAPPDATA=work,
                DREAMER_CONFIG_DIR=work,
                DREAMER_LOG_DIR=work,
                QT_QPA_PLATFORM="offscreen",
            )
            from PyQt6 import sip
            from PyQt6.QtWidgets import QApplication
            from PyQt6.QtMultimedia import QMediaPlayer
            from core.updater import APP_VERSION
            from core.remotion_bridge import is_remotion_available
            from core.gen_media import Job
            from studio_app import DreamerStudioWindow, STUDIO_QSS
            from studio.gen_dialog import Generator
            import imageio_ffmpeg
            import moderngl, glcontext, sounddevice, requests
            import importlib.util

            results["version"] = APP_VERSION
            results["modules"] = all(
                importlib.util.find_spec(name)
                for name in (
                    "stable_whisper",
                    "faster_whisper",
                    "demucs",
                    "torch",
                    "opencc",
                    "pypinyin",
                )
            )
            results["remotion"] = is_remotion_available()
            fonts = Path(__file__).resolve().parent.parent / "assets/fonts"
            results["fonts"] = all(
                (fonts / name).is_file()
                for name in (
                    "LXGWWenKaiTC-Bold.ttf",
                    "Montserrat-Light.ttf",
                    "ShipporiMincho-Bold.ttf",
                )
            )
            results["ffmpeg"] = (
                subprocess.run(
                    [imageio_ffmpeg.get_ffmpeg_exe(), "-version"],
                    capture_output=True,
                    timeout=20,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).returncode
                == 0
            )
            app = QApplication.instance() or QApplication([])
            app.setStyleSheet(STUDIO_QSS)
            win = DreamerStudioWindow(prompt_session=False)
            try:
                win.save_session_state = win.save_last_config = lambda: None
                win.resize(1366, 768)
                win.show()
                app.processEvents()
                results["workspace"] = (
                    not win.grab().isNull() and len(win._tab_btns) >= 7
                )
                results["image_default"] = Job("studio", "test").seconds == 0
                if extended:
                    _exercise_release(win, Path(work), results)
            finally:
                win.media_bin.pool.waitForDone()
                win.close()
                sip.delete(win)
                from core.logging_utils import reset_logging
                reset_logging()
    except Exception:
        from core.credential_guard import redact
        results["error"] = redact(traceback.format_exc())
    report.write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return int("error" in results or not all(results.values()))
