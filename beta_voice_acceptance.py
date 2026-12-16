"""Create inputs for beta_batch_acceptance and score unaided transcription."""

import argparse
import json
import re
import wave
from pathlib import Path

import numpy as np

import lyrics_aligner as la


def normalized(lines):
    return re.sub(r"[\W_]+", "", "".join(lines).lower())


def character_errors(reference, actual):
    costs = list(range(len(reference) + 1))
    for i, char in enumerate(actual):
        row = [i + 1]
        for j, target in enumerate(reference):
            row.append(min(costs[j] + (char != target), costs[j + 1] + 1, row[j] + 1))
        costs = row
    return costs[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio")
    parser.add_argument("lyrics", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("language")
    parser.add_argument("--models", nargs="+", default=["small", "large-v3-turbo"])
    args = parser.parse_args()
    text = args.lyrics.read_text("utf-8-sig")
    subtitles = None
    if args.lyrics.suffix.lower() == ".srt":
        subtitles = la.parse_any_subtitles(text)
        text = "\n".join(line[2] for line in subtitles)
    reference = normalized([text])
    if not reference:
        parser.error("Empty reference")
    args.output.mkdir(parents=True, exist_ok=False)
    track = args.output / "vocals.wav"
    samples = la.separate_vocals_demucs(args.audio, progress_callback=print)
    with wave.open(str(track), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())

    def save(name, data):
        (args.output / name).write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf8"
        )

    opts = dict(language=args.language, progress_callback=print)
    result = la.align_lyrics(
        str(track), text, model_size="small", only_voice_freq=False, **opts
    )
    save("unanchored.json", result)
    save("align.json", la.anchor_subtitles(result, subtitles) if subtitles else result)
    for model in args.models:
        if not re.fullmatch(r"[a-zA-Z0-9.-]+", model):
            parser.error("Expected a model name")
        result = la.detect_missing_lyrics(str(track), model_size=model, **opts)
        save(f"asr-{model}.json", result)
        actual = normalized(row["text"] for row in result["candidates"])
        errors = character_errors(reference, actual)
        print(model, len(result["candidates"]), f"CER {errors / len(reference):.1%}")


if __name__ == "__main__":
    main()
