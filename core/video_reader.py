"""MoviePy fixes: exited FFmpeg pipes on a backward seek, and rotated phone clips."""

from types import MethodType

from moviepy.video.io.ffmpeg_reader import FFmpegInfosParser

_cast = FFmpegInfosParser.video_metadata_type_casting


def _cast_rotation(self, field, value):
    # Current FFmpeg prints "Display Matrix"; MoviePy only knows "displaymatrix" and
    # would squeeze a portrait phone clip into its unrotated landscape size.
    return _cast(self, "displaymatrix" if field == "Display Matrix" else field, value)


FFmpegInfosParser.video_metadata_type_casting = _cast_rotation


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
