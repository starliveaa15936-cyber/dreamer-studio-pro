"""Close exited FFmpeg pipes when MoviePy restarts a reader on a backward seek."""

from types import MethodType


def _close_reader(reader, *args, **kwargs):
    proc = getattr(reader, "proc", None)
    try:
        return type(reader).close(reader, *args, **kwargs)
    finally:
        if proc is not None:
            for name in ("stdout", "stderr", "stdin"):
                stream = getattr(proc, name, None)
                if stream is not None and not stream.closed:
                    stream.close()


def guard_reader(clip):
    reader = getattr(clip, "reader", None)
    if reader is not None and type(reader).__module__.startswith(
        "moviepy.video.io.ffmpeg_reader"
    ):
        reader.close = MethodType(_close_reader, reader)
    return clip


def open_video(*args, **kwargs):
    try:
        from moviepy import VideoFileClip
    except ImportError:
        from moviepy.editor import VideoFileClip
    return guard_reader(VideoFileClip(*args, **kwargs))
