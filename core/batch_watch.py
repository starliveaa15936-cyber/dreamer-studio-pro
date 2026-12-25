"""讓批次常駐：看著歌曲資料夾和修好的待審專案，有變動就再跑一輪。"""

from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
from typing import Callable, Dict, List, Sequence, Tuple

from core.logging_utils import get_logger
from core.projects import ProjectLibrary
from core.review_projects import find_fixed_projects

logger = get_logger("batch_watch")

SUMMARY_NAME = "批次總結.txt"


class AlreadyRunning(RuntimeError):
    """同一個輸出資料夾已經有另一個批次在跑。"""


@contextmanager
def only_one(out_dir: str):
    """兩個批次寫同一個資料夾會互相蓋掉。程式結束或當機時，系統會自己放開。"""
    with open(os.path.join(out_dir, ".batch.lock"), "a+b") as f:
        if os.name == "nt":
            import msvcrt

            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise AlreadyRunning(f"另一個批次正在使用這個輸出資料夾：{out_dir}") from None
        yield


@contextmanager
def keep_awake():
    """製作期間不讓電腦睡眠；螢幕照常關閉。"""
    set_state = None
    if os.name == "nt":
        import ctypes

        set_state = ctypes.windll.kernel32.SetThreadExecutionState
        set_state(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    try:
        yield
    finally:
        if set_state:
            set_state(0x80000000)


class FolderWatch:
    def __init__(self, input_dir: str, out_dir: str, review_folders: Sequence[str] = ()):
        self.input_dir, self.out_dir = Path(input_dir).resolve(), Path(out_dir).resolve()
        self.review_folders = list(review_folders)
        self._library: Tuple[Dict, Dict] = ({}, {})
        self._last: Dict = {}

    def _files(self) -> Dict[str, Tuple[int, int]]:
        found = {}
        for folder, subfolders, names in os.walk(self.input_dir):
            subfolders[:] = [s for s in subfolders if not s.startswith(".") and Path(folder, s) != self.out_dir]
            for name in names:
                path = os.path.join(folder, name)
                try:
                    st = os.stat(path)
                except OSError:  # 剛好被移走
                    continue
                found[path] = (st.st_size, st.st_mtime_ns)
        return found

    def _repaired(self) -> Dict[str, str]:
        """有人存過的待審專案。產線自己寫出的不算，不然每一輪都會再引發一輪。"""
        stats = {}
        for folder in (ProjectLibrary().root_dir, *self.review_folders):
            for path in Path(folder).glob("*.dsp.json") if os.path.isdir(folder) else ():
                try:
                    stats[str(path)] = path.stat().st_mtime_ns
                except OSError:
                    continue
        if stats != self._library[0]:
            self._library = (stats, {s: p["digest"] for s, p in find_fixed_projects(self.review_folders).items()})
        return self._library[1]

    def state(self) -> Dict:
        return {"files": self._files(), "repaired": self._repaired()}

    def settled(self, before: Dict) -> bool:
        """跟 before 不同，而且連續兩次看到都一樣、檔案也打得開，就是複製完了。"""
        now, last = self.state(), self._last
        self._last = now
        if now == before or now != last:
            return False
        for path, mark in now["files"].items():
            if before.get("files", {}).get(path) != mark:
                try:
                    with open(path, "rb"):  # 檔案總管複製到一半時打不開
                        pass
                except OSError:
                    return False
        return True

    def wait(self, before: Dict, interval: float, sleep: Callable[[float], None]) -> Dict:
        """等到有新的變動，回傳那時的狀態。"""
        while not self.settled(before):
            sleep(interval)
        return self._last


def write_summary(out_dir: str, results: Sequence[Dict], skipped_folders: Sequence[str] = ()) -> str:
    """早上打開先看這一份：做好幾首、哪些要處理、為什麼。"""
    def _pick(*status) -> List[Dict]:
        return [r for r in results if r.get("status") in status]

    done, held, failed = _pick("ok", "skipped_cached"), _pick("needs_review"), _pick("error")
    lines = [f"批次總結　{datetime.now():%Y-%m-%d %H:%M}", "",
             f"完成 {len(done)} 首　待審 {len(held)} 首　失敗 {len(failed)} 首"]
    if held:
        lines += ["", "【待審】在工作室的「待審中心」處理"]
        for r in held:
            lines += [f"・{r.get('title')}", *(f"　　{reason}" for reason in (r.get("qc") or {}).get("blocking_reasons") or ())]
    if failed:
        lines += ["", "【失敗】"] + [f"・{r.get('title')}：{r.get('error')}" for r in failed]
    if skipped_folders:
        lines += ["", "【沒有製作的資料夾】裡面有好幾首歌", *(f"・{name}" for name in skipped_folders)]
    look = [f"・{r.get('title')}：請看「{os.path.basename(str(r['picture_report']))}」" for r in done if r.get("picture_report")]
    look += [f"・{r.get('title')}：沒有檢查起唱時間，請聽過" for r in done if r.get("onset_checked") is False]
    if look:
        lines += ["", "【完成，但建議看一下】", *look]
    if done:
        lines += ["", "【完成】"] + [f"・{r.get('title')}　{os.path.basename(str(r.get('main_mp4') or ''))}" for r in done]
    path = os.path.join(out_dir, SUMMARY_NAME)
    try:
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    except OSError:  # 影片已經做好，總結寫不出來不算失敗
        logger.warning("無法寫出批次總結：%s", path, exc_info=True)
        return ""
    return path
