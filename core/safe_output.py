"""Renderers write beside the target and replace it only once the new file is complete."""

from contextlib import contextmanager
from datetime import datetime
import functools
import inspect
import os
import time
import uuid

from core.logging_utils import get_logger

logger = get_logger("safe_output")

PART_MARK = ".part"
REJECTED_MARK = "_未通過驗片"


class RenderVerifyError(RuntimeError):
    """The file was written, but its content is not what was asked for."""


class PendingOutput:
    def __init__(self, target):
        stem, ext = os.path.splitext(os.path.abspath(target))
        self.target = str(target)
        self.path = f"{stem}.{uuid.uuid4().hex[:8]}{PART_MARK}{ext}"
        self.final = self.target


def _replace(source, target):
    for attempt in range(3):
        try:
            os.replace(source, target)
            return target
        except OSError as exc:
            error = exc
            time.sleep(0.3 * (attempt + 1))
    # A player is holding the old file open. Keep the finished render under a new name.
    stem, ext = os.path.splitext(target)
    spare = f"{stem}_{datetime.now():%H%M%S}_{uuid.uuid4().hex[:4]}{ext}"
    os.replace(source, spare)
    logger.warning("目標檔 %s 使用中，無法覆蓋（%s），新成品已存為 %s", target, error, spare)
    return spare


@contextmanager
def safe_output(target):
    """Yield a temporary path. The old target survives cancellation and every failure."""
    out = PendingOutput(target)
    os.makedirs(os.path.dirname(out.path), exist_ok=True)
    try:
        yield out
        out.final = _replace(out.path, out.target)
    except RenderVerifyError as exc:
        if not os.path.isfile(out.path):
            raise
        stem, ext = os.path.splitext(out.target)
        kept = _replace(out.path, f"{stem}{REJECTED_MARK}{ext}")
        raise RenderVerifyError(f"{exc}\n影片已另存為「{os.path.basename(kept)}」供檢查，原有成品沒有變動。") from exc
    finally:
        if os.path.exists(out.path):
            try:
                os.remove(out.path)
            except OSError:
                logger.warning("無法刪除未完成的暫存檔：%s", out.path, exc_info=True)


def writes_safely(render):
    """Give a renderer's `output_path` the safe_output behaviour. Returns the final path."""
    signature = inspect.signature(render)

    @functools.wraps(render)
    def wrapper(*args, **kwargs):
        call = signature.bind(*args, **kwargs)
        with safe_output(call.arguments["output_path"]) as out:
            call.arguments["output_path"] = out.path
            render(*call.args, **call.kwargs)
        return out.final

    return wrapper
