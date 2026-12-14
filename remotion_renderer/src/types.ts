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
}

export interface EditorialMVProps {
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
  transitionStyle: "prism_flash" | "crossfade" | "none";
  particleStyle: "none" | "bokeh" | "petals" | "snow";
  localFontFile: string;
  fallbackFontFile: string;
  sansFontFile: string;
  songTitle: string;
  posterSubtitle: string;
  brandLeft: string;
  brandRight: string;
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
  colorGrade: "airy_bloom" | "jp_clean" | "warm_film" | "none";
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
  colorGrade: "airy_bloom",
};
