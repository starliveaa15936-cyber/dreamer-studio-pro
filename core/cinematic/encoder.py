"""Supervise both silent encoding and external MV composition."""

import subprocess
import threading
import time
from collections import deque


def run_encoder(cmd, cancel, failure, feed=None, timeout=7200):
    if cancel and cancel.is_set():
        raise InterruptedError("已取消前奏製作")
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if feed else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        tail = deque(maxlen=64)
        stop = threading.Event()
        deadline = time.monotonic() + timeout
        expired = threading.Event()

        def drain():
            for chunk in iter(lambda: proc.stderr.read(4096), b""):
                tail.append(chunk)

        def watch():
            # A pipe write may block, so cancellation must run independently.
            while not stop.wait(0.1):
                if proc.poll() is not None:
                    return
                if cancel and cancel.is_set():
                    proc.kill()
                    return
                if time.monotonic() >= deadline:
                    expired.set()
                    proc.kill()
                    return

        reader = threading.Thread(target=drain, daemon=True)
        monitor = threading.Thread(target=watch, daemon=True)
        reader.start()
        monitor.start()
        broken = False
        try:
            if feed:
                try:
                    with proc.stdin:
                        feed(proc.stdin)
                except BrokenPipeError:
                    broken = True
            if proc.poll() is None:
                proc.wait()
        finally:
            stop.set()
            monitor.join()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            reader.join()
        if cancel and cancel.is_set():
            raise InterruptedError("已取消前奏製作")
        if expired.is_set():
            raise TimeoutError(f"{failure}，FFmpeg 超過 {timeout} 秒")
        if proc.returncode or broken:
            message = b"".join(tail).decode("utf-8", "replace").strip()
            raise RuntimeError(failure + (f"：{message[-300:]}" if message else ""))
