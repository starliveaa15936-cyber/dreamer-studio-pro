"""Match the colour of every clip on the picture track to one reference clip."""

import threading

from PIL import Image, ImageOps
from PyQt6.QtCore import QObject, pyqtSignal

import ui_theme as theme
from core import shot_grade
from core.logging_utils import get_logger
from core.preview_video import _Source

logger = get_logger("color_match")
VIDEOS = (".mp4", ".mov", ".avi", ".mkv", ".webm")


def frames_of(shot):
    """Small pictures from the part of the source that the shot shows."""
    if not shot["path"].lower().endswith(VIDEOS):
        with Image.open(shot["path"]) as image:
            image.draft("RGB", (320, 320))
            return [ImageOps.exif_transpose(image).convert("RGB")]
    source = _Source(shot["path"], (160, None), 4)
    try:
        start = float(shot.get("clip_in") or 0)
        end = min(source.duration, float(shot.get("clip_out") or source.duration))
        length = min(end - start, (shot["end_sec"] - shot["start_sec"]) * float(shot.get("speed") or 1))
        return [Image.fromarray(source.read(start + length * part)) for part in (.15, .5, .85)]
    finally:
        source.close()


def match_all(track, reference, targets, cancel):
    """{index: slider values} and the names of clips that could not be read."""
    seen, result, failed = {}, {}, []

    def sample(shot):
        key = (shot["path"], shot.get("clip_in"), shot.get("clip_out"), shot.get("speed"),
               round(shot["end_sec"] - shot["start_sec"], 2))
        if key not in seen:
            seen[key] = shot_grade.pixels(frames_of(shot))
        return seen[key]

    goal = sample(track[reference])
    for i in targets:
        if cancel.is_set():
            break
        try:
            result[i] = shot_grade.match(sample(track[i]), track[i], goal, track[reference])
        except Exception:  # noqa: BLE001 - one unreadable clip must not stop the others
            logger.warning("追色略過無法讀取的素材：%s", track[i]["path"], exc_info=True)
            failed.append(track[i]["path"])
    return result, failed


class ColorMatcher(QObject):
    done = pyqtSignal(object, object, str)  # values, failed names, error

    def __init__(self, lane):
        super().__init__(lane)
        self.lane = lane
        self.busy = False
        self.cancel = threading.Event()
        self.done.connect(self._finish)

    def targets(self, track, reference):
        lane = self.lane
        return [i for i, s in enumerate(track) if i != reference and not s.get("fill") and not s.get("locked")
                and s["end_sec"] > lane.floor() and s["start_sec"] < lane.ceiling()]

    def start(self):
        from core.clip_track import serialize
        lane = self.lane
        if self.busy:
            return
        track = lane.track()
        if len(lane.selected) != 1:
            lane.warn("請先選取一個片段作為色彩基準")
            return
        reference = min(lane.selected)
        targets = self.targets(track, reference)
        if not targets:
            lane.warn("沒有其他未鎖定的片段可追色")
            return
        self.busy = True
        self.cancel.clear()
        self.before = serialize(track)
        lane.inspector.match_btn.setEnabled(False)
        lane.studio._set_status(f"正在分析 {len(targets) + 1} 個片段的色彩…", theme.HINT)

        def work():
            values, failed, error = {}, [], ""
            try:
                values, failed = match_all(track, reference, targets, self.cancel)
            except Exception as exc:  # noqa: BLE001 - shown in the status line
                logger.warning("追色失敗", exc_info=True)
                error = str(exc) or type(exc).__name__
            try:
                self.done.emit(values, failed, error)
            except RuntimeError:
                pass  # The window has closed.

        lane.studio._start_bg_thread(work, name="dreamer-color-match")

    def _finish(self, values, failed, error):
        from core.clip_track import serialize
        lane = self.lane
        self.busy = False
        lane.inspector.refresh(force=True)
        if self.cancel.is_set():
            return
        if error:
            lane.warn(f"追色失敗：{error}")
            return
        track = lane.track()
        if serialize(track) != self.before:
            lane.warn("分析期間片段已變動，請再按一次追色")
            return
        for i, sliders in values.items():
            track[i].update(sliders)
        if values and lane.commit(track, "全軌追色", set(lane.selected)):
            note = f"，{len(failed)} 個素材無法讀取" if failed else ""
            lane.studio._set_status(f"已將 {len(values)} 個片段的色彩調整至基準片段{note}。可個別微調或復原。", theme.OK)
        elif failed:
            lane.warn("素材無法讀取，沒有套用追色")
