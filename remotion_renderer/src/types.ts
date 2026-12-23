export interface LyricCue {
  start: number;
  end: number;
  text: string;
  sub?: string;
}

export interface StoryboardClip {
  file: string;
  isVideo: boolean;
  startSec: number;
  durationSec: number;
  sourceIn?: number;
  sourceOut?: number | null;
  speed?: number;
  phase?: number;
  hardCut?: boolean;
  transition?: EditorialMVProps["transitionStyle"];
  baked?: boolean;
}

/** 覆蓋軌：Python 端已完成縮放、去背與循環，這裡只負責逐幀疊放。 */
export interface OverlayClip {
  from: number;
  files: string[];
  order: number[];
  levels: number[];
  left: number;
  top: number;
  width: number;
  height: number;
}

export type EditorialMVProps = {
  width: number;
  height: number;
  fps: number;
  durationInFrames: number;
  audioFile: string;
  audioStartSec: number;
  totalDurationSec: number;
  bpm: number;
  mediaFile: string;
  mediaIsVideo: boolean;
  storyboardClips: StoryboardClip[];
  overlayClips?: OverlayClip[];
  transitionStyle: "prism_flash" | "crossfade" | "flash_white" | "zoom_cut" | "slide_pan" | "none";
  particleStyle: "none" | "bokeh" | "petals" | "snow";
  localFontFile: string;
  fallbackFontFile: string;
  sansFontFile: string;
  songTitle: string;
  posterSubtitle: string;
  brandLeft: string;
  brandRight: string;
  brandRightLogoFile: string;
  enableSubtitles: boolean;
  subtitles: LyricCue[];
  enableWave: boolean;
  waveFrames: number[][];
  titleOffsetX: number;
  titleOffsetY: number;
  waveOffsetY: number;
  waveWidthPct: number;
  subOffsetY: number;
  bgMotion: "breathe" | "cinema_pan" | "static";
  bgBlurPx?: number;
  colorGrade: "airy_bloom" | "jp_clean" | "warm_film" | "none";
  endingEffect: "none" | "crt_off" | "vortex_collapse";
  endingEffectDurationSec: number;
  endingSfxFile: string;
  endBlackTailSec: number;
}

export const defaultEditorialMVProps: EditorialMVProps = {
  width: 1080,
  height: 1920,
  fps: 30,
  durationInFrames: 180,
  audioFile: "",
  audioStartSec: 0,
  totalDurationSec: 180,
  bpm: 0,
  mediaFile: "",
  mediaIsVideo: false,
  storyboardClips: [],
  transitionStyle: "prism_flash",
  particleStyle: "bokeh",
  localFontFile: "",
  fallbackFontFile: "",
  sansFontFile: "",
  songTitle: "",
  posterSubtitle: "",
  brandLeft: "",
  brandRight: "",
  brandRightLogoFile: "",
  enableSubtitles: true,
  subtitles: [],
  enableWave: true,
  waveFrames: [],
  titleOffsetX: 0,
  titleOffsetY: 0,
  waveOffsetY: 0,
  waveWidthPct: 86,
  subOffsetY: 0,
  bgMotion: "breathe",
  bgBlurPx: 18,
  colorGrade: "airy_bloom",
  endingEffect: "none",
  endingEffectDurationSec: 0,
  endingSfxFile: "",
  endBlackTailSec: 0,
};
