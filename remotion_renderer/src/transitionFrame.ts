import type {CSSProperties} from "react";
import type {EditorialMVProps, StoryboardClip} from "./types";

type Layer = {
  fromF: number;
  endF: number;
  style: CSSProperties;
  flash?: CSSProperties;
};

const smooth = (x: number) => x * x * (3 - 2 * x);

// Match the editor: blend before the cut, then continue the incoming shot.
export function transitionFrame(
  clips: StoryboardClip[], defaultMode: EditorialMVProps["transitionStyle"], frame: number, fps: number
): Layer[] {
  const layers: Layer[] = clips.map((clip) => ({
    fromF: Math.round(clip.startSec * fps),
    endF: Math.round((clip.startSec + clip.durationSec) * fps),
    style: {},
  }));
  for (let i = 1; i < clips.length; i++) {
    const mode = clips[i].transition ?? defaultMode;
    if (clips[i].hardCut || mode === "none") continue;
    const a = layers[i - 1], b = layers[i];
    const cut = b.fromF;
    const span = Math.min(.95, clips[i - 1].durationSec * .35);
    b.fromF = Math.max(0, Math.round((clips[i].startSec - span) * fps));
    if (frame < b.fromF || frame >= cut) continue;
    const r = smooth((frame - b.fromF) / (cut - b.fromF));
    if (mode === "slide_pan") {
      const dx = smooth(r) * 100;
      a.style.transform = `translateX(${-dx}%)`;
      b.style.transform = `translateX(${100 - dx}%)`;
      continue;
    }
    b.style.opacity = r;
    if (mode === "zoom_cut") {
      a.style.transform = `scale(${1 + .16 * r})`;
      b.style.transform = `scale(${1 + .16 * (1 - r)})`;
    } else if (mode === "flash_white" || mode === "prism_flash") {
      const prism = mode === "prism_flash";
      b.flash = {
        pointerEvents: "none",
        opacity: Math.pow(Math.sin(Math.PI * r), prism ? 1.45 : 1.5) * (prism ? .88 : .82),
        background: prism ? "linear-gradient(105deg,#ffe5f8,#fff,#d3f6ff)" : "#fff",
      };
    }
  }
  return layers;
}
