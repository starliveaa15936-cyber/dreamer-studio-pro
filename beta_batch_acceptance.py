"""Exercise the real batch renderer with separated/forced-alignment JSON and full tracks."""

import json, os, subprocess, sys, threading, time, gc
from pathlib import Path
import psutil


def main(folder, first, second, visuals, rounds=1):
    from core.projects import BatchRenderQueue
    from core.render_engine import render_mv_video
    from core.arrangement import repeat
    from cli import build_default_style_cfg, write_srt_file
    from core.lyrics_ops import parse_lyrics_with_cache
    import lyrics_aligner as la
    import imageio_ffmpeg

    folder = Path(folder).resolve()
    out = folder / "batch"
    out.mkdir(exist_ok=True)
    os.environ["DREAMER_LOG_DIR"] = str(out)
    q = BatchRenderQueue()
    for i, (audio, name, title) in enumerate(
        [
            (first, "human", "The Star-Spangled Banner"),
            (second, "local", Path(second).stem),
        ]
    ):
        doc = json.loads((folder / name / "align.json").read_text("utf8"))
        dur = doc["duration"]
        lines = doc["lines"]
        lyric = la.format_for_app(lines)
        subs = parse_lyrics_with_cache(lyric, lines)
        assert len(subs) == len(lines)
        write_srt_file(subs, str(out / (name + ".srt")))
        shots = []
        images = sorted(Path(visuals[i]).glob("*.png" if not i else "*.webp"))
        assert images
        for j in range(6):
            source = images[j % len(images)].resolve()
            clip = out / f"{name}-{j}.mp4"
            if not clip.exists():
                pan = "on" if j % 2 == 0 else "(47-on)"
                subprocess.run(
                    [
                        imageio_ffmpeg.get_ffmpeg_exe(),
                        "-v",
                        "error",
                        "-i",
                        str(source),
                        "-vf",
                        f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,zoompan=z='1+{pan}/450':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=48:s=960x540:fps=24",
                        "-pix_fmt",
                        "yuv420p",
                        str(clip),
                    ],
                    check=True,
                )
            shots.append(
                dict(
                    path=str(clip),
                    start_sec=2 * j,
                    end_sec=2 * j + 2,
                    loop_mode=("pingpong", "loop", "freeze")[j % 3],
                    speed=(1.25, 1.0, 1.5)[j % 3],
                    hard_cut=j % 2 == 0,
                )
            )
        full = repeat([], shots, 0, dur, dur, str(images[0]))
        cfg = build_default_style_cfg(
            aspect_ratio="16:9", fps=24, quality_mode="fast", enable_gpu=True
        )
        cfg.update(
            storyboard_items=full,
            aligned_lines_cache=lines,
            enable_intro_card=False,
            enable_cd=False,
        )
        print(
            name,
            dur,
            len(full),
            len(lines),
            sum(len(l["words"]) for l in lines),
            flush=True,
        )
        q.add_job(
            title=title,
            audio_path=str(Path(audio).resolve()),
            visual_path=full[0]["path"],
            cd_cover_path="",
            lyrics_text=lyric,
            output_path=str(out / (name + ".mp4")),
            subtitles=subs,
            style_cfg=cfg,
        )
    if rounds < 1:
        raise ValueError("Expected a positive number of batch rounds")
    from copy import deepcopy
    import uuid
    originals = list(q.jobs)
    for index in range(2, rounds + 1):
        for original in originals:
            job = deepcopy(original)
            job["id"] = uuid.uuid4().hex[:8]
            job["output_path"] = str(Path(job["output_path"]).with_suffix(f".round{index}.mp4"))
            q.jobs.append(job)
    proc = psutil.Process()
    done = threading.Event()

    def watch():
        with (out / "resources.csv").open("w") as f:
            f.write("seconds,parent_MiB,total_MiB,handles,children\n")
            start = time.monotonic()
            while not done.wait(2):
                children = proc.children(recursive=True)
                mem = proc.memory_info().rss
                total = mem
                for child in children:
                    try:
                        total += child.memory_info().rss
                    except psutil.Error:
                        pass
                print(
                    round(time.monotonic() - start),
                    mem // 1048576,
                    total // 1048576,
                    proc.num_handles(),
                    len(children),
                    file=f,
                    sep=",",
                    flush=True,
                )

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    last = [-1]

    def progress(i, n, pct, msg):
        if int(pct) > last[0]:
            print(i, round(pct, 1), flush=True)
            last[0] = int(pct)

    def render(**kwargs):
        result = render_mv_video(**kwargs, enable_parallel=False)
        gc.collect()
        print(
            "after",
            proc.memory_info().rss // 1048576,
            proc.num_handles(),
            len(proc.children(recursive=True)),
            flush=True,
        )
        return result

    try:
        result = q.run_all(render, progress_cb=progress)
        print(result, [j["error"] for j in q.jobs])
        assert result["done"] == 2 * rounds
    finally:
        done.set()
        thread.join()


if __name__ == "__main__":
    main(*sys.argv[1:4], sys.argv[4:6], int(sys.argv[6]) if len(sys.argv) > 6 else 1)
