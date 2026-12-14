import React, { useMemo } from "react";
import {
  AbsoluteFill,
  Easing,
  Img,
  Sequence,
  continueRender,
  delayRender,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { Audio, Video } from "@remotion/media";
import type { EditorialMVProps, LyricCue, StoryboardClip } from "./types";
import { EndingEffectStage, computeEndingAudioVolume } from "./EndingEffectStage";

const FONT_SERIF = "DreamerLuxurySerif";
const FONT_FALLBACK = "DreamerLuxurySerifFallback";
const FONT_SANS = "DreamerLuxurySans";
const GOLD = "#EBD4A8";
const GOLD_BRIGHT = "#FFF0CE";
const GOLD_LINE = "rgba(235, 212, 168, 0.44)";

const formatClock = (sec: number): string => {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
};

const LuxuryFontLoader: React.FC<{
  localFontFile: string;
  fallbackFontFile?: string;
  sansFontFile?: string;
}> = ({ localFontFile, fallbackFontFile, sansFontFile }) => {
  const [handle] = React.useState(() =>
    localFontFile || fallbackFontFile || sansFontFile
      ? delayRender("Loading luxury editorial & sans fonts")
      : null
  );

  React.useEffect(() => {
    if (handle === null) return;
    let cancelled = false;
    const tasks: Promise<void>[] = [];

    const loadOne = (family: string, rel: string, weight: string) => {
      const face = new FontFace(family, `url(${staticFile(rel)})`, {
        weight,
        style: "normal",
      });
      tasks.push(
        face
          .load()
          .then((loaded) => {
            if (!cancelled) document.fonts.add(loaded);
          })
          .catch(() => {})
      );
    };

    if (localFontFile) loadOne(FONT_SERIF, localFontFile, "400 800");
    if (fallbackFontFile) loadOne(FONT_FALLBACK, fallbackFontFile, "500 800");
    if (sansFontFile) loadOne(FONT_SANS, sansFontFile, "200 700");

    Promise.all(tasks).finally(() => {
      if (!cancelled) continueRender(handle);
    });
    return () => {
      cancelled = true;
    };
  }, [localFontFile, fallbackFontFile, sansFontFile, handle]);

  return null;
};

const ArtworkMedia: React.FC<{
  mediaFile: string;
  mediaIsVideo: boolean;
  storyboardClips: StoryboardClip[];
  transitionStyle: EditorialMVProps["transitionStyle"];
  bgMotion: EditorialMVProps["bgMotion"];
  blurredBackdrop?: boolean;
}> = ({
  mediaFile,
  mediaIsVideo,
  storyboardClips,
  transitionStyle,
  bgMotion,
  blurredBackdrop = false,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  // 平穩的 Ken Burns 呼吸縮放（1.0 -> 1.05），與前景爆發力動態字形成動靜對比
  const progress = durationInFrames > 1 ? frame / (durationInFrames - 1) : 0;
  const kenBurnsScale = blurredBackdrop
    ? 1.16 + 0.03 * Math.sin((frame / fps) * 0.25)
    : bgMotion === "static"
      ? 1.0
      : 1.0 + 0.05 * progress;

  const filterCss = blurredBackdrop
    ? "blur(28px) brightness(0.42) saturate(1.12)"
    : "brightness(0.99) contrast(1.03) saturate(1.04)";

  const mediaStyle: React.CSSProperties = {
    width: "100%",
    height: "100%",
    objectFit: "cover",
    scale: `${kenBurnsScale.toFixed(4)}`,
    filter: filterCss,
  };

  if (storyboardClips && storyboardClips.length > 0) {
    const transFrames = transitionStyle === "none" ? 0 : Math.max(4, Math.round(0.5 * fps));
    let flashPeak = 0;
    if (!blurredBackdrop && transitionStyle === "prism_flash") {
      for (let i = 1; i < storyboardClips.length; i++) {
        const cutF = Math.round(storyboardClips[i].startSec * fps);
        const d = Math.abs(frame - cutF);
        if (d < transFrames) {
          const p = 1 - d / transFrames;
          flashPeak = Math.max(flashPeak, p * p);
        }
      }
    }
    return (
      <AbsoluteFill style={{ overflow: "hidden", backgroundColor: "#14111A" }}>
        {storyboardClips.map((clip, idx) => {
          const fromF = Math.max(0, Math.round(clip.startSec * fps));
          const rawDurF = Math.max(1, Math.round(clip.durationSec * fps));
          const durF = Math.min(
            durationInFrames - fromF,
            rawDurF + (idx < storyboardClips.length - 1 ? transFrames : 0)
          );
          if (durF <= 0) return null;
          const fadeIn =
            idx === 0 || transFrames === 0
              ? 1
              : interpolate(frame - fromF, [0, transFrames], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });
          return (
            <Sequence key={`${clip.file}-${idx}`} from={fromF} durationInFrames={durF}>
              <AbsoluteFill style={{ opacity: fadeIn }}>
                {clip.isVideo ? (
                  <Video src={staticFile(clip.file)} loop muted style={mediaStyle} />
                ) : (
                  <Img src={staticFile(clip.file)} style={mediaStyle} />
                )}
              </AbsoluteFill>
            </Sequence>
          );
        })}
        {flashPeak > 0.01 ? (
          <AbsoluteFill
            style={{
              pointerEvents: "none",
              mixBlendMode: "screen",
              opacity: flashPeak * 0.48,
              background:
                "radial-gradient(circle at 50% 45%, rgba(255,250,240,0.92) 0%, rgba(255,228,196,0.38) 55%, rgba(255,255,255,0) 90%)",
            }}
          />
        ) : null}
      </AbsoluteFill>
    );
  }

  if (!mediaFile) {
    return (
      <AbsoluteFill
        style={{
          background: blurredBackdrop
            ? "radial-gradient(circle at 35% 28%, #342946 0%, #191525 58%, #0e0c16 100%)"
            : "radial-gradient(circle at 42% 35%, #55426b 0%, #2a223b 60%, #171324 100%)",
        }}
      />
    );
  }

  return (
    <AbsoluteFill style={{ overflow: "hidden", backgroundColor: "#14111A" }}>
      {mediaIsVideo ? (
        <Video src={staticFile(mediaFile)} loop muted style={mediaStyle} />
      ) : (
        <Img src={staticFile(mediaFile)} style={mediaStyle} />
      )}
    </AbsoluteFill>
  );
};

const SubtleStardust: React.FC<{ scaleK: number }> = ({ scaleK }) => {
  const frame = useCurrentFrame();
  const { width, height, fps } = useVideoConfig();
  const t = frame / fps;

  const specks = useMemo(() => {
    const arr = [];
    for (let i = 0; i < 28; i++) {
      const h1 = ((i * 2654435761) % 1000) / 1000;
      const h2 = (((i + 19) * 1597334677) % 1000) / 1000;
      const h3 = (((i + 43) * 2246822519) % 1000) / 1000;
      arr.push({
        x0: h1,
        y0: h2,
        r: (1.0 + h3 * 2.0) * scaleK,
        speed: -(0.010 + h3 * 0.015),
        drift: (8 + h1 * 14) * scaleK,
        phase: h2 * Math.PI * 2,
        alpha: 0.22 + h3 * 0.42,
      });
    }
    return arr;
  }, [scaleK]);

  return (
    <AbsoluteFill style={{ pointerEvents: "none", mixBlendMode: "screen" }}>
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
        {specks.map((p, i) => {
          const yNorm = ((p.y0 + t * p.speed) % 1 + 1) % 1;
          const cy = yNorm * height;
          const cx = p.x0 * width + Math.sin(t * 0.7 + p.phase) * p.drift;
          const twinkle = 0.55 + 0.45 * Math.sin(t * 2.0 + p.phase);
          return (
            <circle
              key={i}
              cx={cx}
              cy={cy}
              r={p.r}
              fill={i % 2 === 0 ? "#FFF3D8" : "#FFFFFF"}
              opacity={p.alpha * twinkle}
            />
          );
        })}
      </svg>
    </AbsoluteFill>
  );
};

/**
 * 動態歌詞舞台（Kinetic Typography）— 三種具爆發力與物理彈性的進場動效（與平穩背景形成動靜對比）：
 * (A) 單字逐一彈跳放大（Remotion Spring 物理彈性過衝 + 核心巨字焦點）
 * (B) 文字沿隱形圓弧路徑排列並微幅旋轉（SVG textPath + 細圓弧軌道 + 彈性進場）
 * (C) 模糊聚焦（blur(10px) -> 0）並伴隨字距展開（0.02em -> 0.24em）
 */
/** 將長句智慧拆成 1 或 2 條淺弧文字（≤10 字單弧；>10 字優先依標點/空白拆成上下雙弧） */
const splitArcLines = (raw: string): string[] => {
  const text = raw.trim();
  const chars = Array.from(text);
  if (chars.length <= 10) return [text];

  const mid = chars.length / 2;
  const breakSet = new Set(["，", "、", "。", "；", "！", "？", ",", ";", "!", "?", " ", "　"]);
  let bestIdx = -1;
  let bestDist = Infinity;

  for (let i = 2; i < chars.length - 2; i++) {
    if (breakSet.has(chars[i])) {
      const leftLen = i;
      const rightLen = chars.length - i - 1;
      if (leftLen >= 3 && rightLen >= 3 && Math.max(leftLen, rightLen) <= 16) {
        const dist = Math.abs(i - mid);
        if (dist < bestDist) {
          bestDist = dist;
          bestIdx = i;
        }
      }
    }
  }

  let top = "";
  let bot = "";
  if (bestIdx >= 0) {
    top = chars.slice(0, bestIdx).join("").replace(/^[，、,。\s　]+|[，、,。\s　]+$/g, "");
    bot = chars.slice(bestIdx + 1).join("").replace(/^[，、,。\s　]+|[，、,。\s　]+$/g, "");
  }
  if (!top || !bot) {
    const cut = Math.ceil(chars.length / 2);
    top = chars.slice(0, cut).join("").trim();
    bot = chars.slice(cut).join("").trim();
  }
  return [top, bot].filter(Boolean);
};

const KineticTypographyStage: React.FC<{
  subtitles: LyricCue[];
  stageWidth: number;
  stageHeight: number;
  scaleK: number;
  serifStack: string;
}> = ({ subtitles, stageWidth, stageHeight, scaleK, serifStack }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  const activeIdx = subtitles.findIndex((c) => t >= c.start && t < c.end);
  if (activeIdx < 0) return null;
  const cue = subtitles[activeIdx];
  const text = (cue.text || "").trim();
  if (!text) return null;

  const startFrame = Math.round(cue.start * fps);
  const endFrame = Math.round(cue.end * fps);
  const localFrame = Math.max(0, frame - startFrame);
  const cueDurFrames = Math.max(12, endFrame - startFrame);
  const fadeOutFrames = Math.min(8, Math.floor(cueDurFrames * 0.22));
  const outAlpha = interpolate(
    localFrame,
    [cueDurFrames - fadeOutFrames, cueDurFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );
  if (outAlpha <= 0.01) return null;

  const softWhiteGlow =
    "0 0 14px rgba(255,255,255,0.92), 0 0 34px rgba(255,244,226,0.62), 0 4px 18px rgba(10,8,18,0.62)";
  const chars = Array.from(text);
  const mode = activeIdx % 3;

  // (A) 單字逐一彈跳放大（Spring 物理過衝 + 核心焦點字爆發）
  if (mode === 0) {
    const heroIdx = Math.floor(chars.length / 2);
    const staggerFrames = Math.max(2, Math.min(4, Math.floor((cueDurFrames * 0.32) / Math.max(1, chars.length))));
    const basePx = Math.round((chars.length > 14 ? 40 : chars.length > 9 ? 48 : 62) * scaleK);

    return (
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          padding: "0 8%",
          opacity: outAlpha,
        }}
      >
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "baseline",
            justifyContent: "center",
            gap: `${Math.round(6 * scaleK)}px`,
            lineHeight: 1.25,
          }}
        >
          {chars.map((ch, i) => {
            const sp = spring({
              frame: localFrame - i * staggerFrames,
              fps,
              config: { damping: 9, stiffness: 210, mass: 0.65 },
            });
            const isHero = i === heroIdx && chars.length >= 3;
            const charScale = interpolate(sp, [0, 1], [0.25, isHero ? 1.55 : 1.0]);
            const charY = interpolate(sp, [0, 1], [28 * scaleK, isHero ? -8 * scaleK : 0]);
            const charOp = interpolate(localFrame - i * staggerFrames, [0, 4], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            return (
              <span
                key={i}
                style={{
                  display: "inline-block",
                  fontFamily: serifStack,
                  fontWeight: 700,
                  fontSize: `${basePx}px`,
                  color: "#FFFFFF",
                  textShadow: softWhiteGlow,
                  opacity: charOp,
                  transform: `translateY(${charY.toFixed(1)}px) scale(${charScale.toFixed(3)})`,
                  margin: isHero ? `0 ${Math.round(14 * scaleK)}px` : "0",
                }}
              >
                {ch}
              </span>
            );
          })}
        </div>
      </AbsoluteFill>
    );
  }

  // (B) 沿隱形圓弧路徑排列並微幅旋轉（≤10 字單淺弧；>10 字上下雙層同心淺弧，避免 140 BPM 長句擠成一坨）
  if (mode === 1) {
    const arcLines = splitArcLines(text);
    const isDouble = arcLines.length >= 2;
    const maxLineChars = Math.max(...arcLines.map((l) => Array.from(l).length), 1);

    const sp = spring({
      frame: localFrame,
      fps,
      config: { damping: 11, stiffness: 165, mass: 0.75 },
    });
    const sp2 = spring({
      frame: Math.max(0, localFrame - 4),
      fps,
      config: { damping: 11, stiffness: 165, mass: 0.75 },
    });
    const rotDeg = interpolate(localFrame, [0, cueDurFrames], [-3.2, 2.0], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const arcScale = interpolate(sp, [0, 1], [0.86, 1.02]);
    const inAlpha = interpolate(localFrame, [0, 8], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const inAlpha2 = interpolate(localFrame, [4, 12], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });

    const padX = stageWidth * (isDouble ? 0.06 : 0.08);
    const usableArcLen = (stageWidth - padX * 2) * 1.06;
    const trackingRatio = isDouble ? 0.08 : 0.12;
    const maxFont = (isDouble ? 44 : 56) * scaleK;
    const minFont = 22 * scaleK;
    const fontSize = Math.round(
      Math.max(minFont, Math.min(maxFont, (usableArcLen * 0.86) / Math.max(1, maxLineChars * (1 + trackingRatio))))
    );

    const cx = stageWidth / 2;
    const arcId1 = `luxArc1_${activeIdx}`;
    const arcId2 = `luxArc2_${activeIdx}`;

    const baseY1 = stageHeight * (isDouble ? 0.50 : 0.64);
    const peakY1 = stageHeight * (isDouble ? 0.16 : 0.26);
    const pathD1 = `M ${padX.toFixed(1)} ${baseY1.toFixed(1)} Q ${cx.toFixed(1)} ${peakY1.toFixed(1)} ${(stageWidth - padX).toFixed(1)} ${baseY1.toFixed(1)}`;
    const ringD = `M ${(padX * 0.7).toFixed(1)} ${(baseY1 - 12 * scaleK).toFixed(1)} Q ${cx.toFixed(1)} ${(peakY1 - 20 * scaleK).toFixed(1)} ${(stageWidth - padX * 0.7).toFixed(1)} ${(baseY1 - 12 * scaleK).toFixed(1)}`;

    const baseY2 = stageHeight * 0.78;
    const peakY2 = stageHeight * 0.44;
    const pathD2 = `M ${padX.toFixed(1)} ${baseY2.toFixed(1)} Q ${cx.toFixed(1)} ${peakY2.toFixed(1)} ${(stageWidth - padX).toFixed(1)} ${baseY2.toFixed(1)}`;
    const botShiftY = interpolate(sp2, [0, 1], [14 * scaleK, 0]);

    return (
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          opacity: inAlpha * outAlpha,
          transform: `scale(${arcScale.toFixed(4)}) rotate(${rotDeg.toFixed(2)}deg)`,
          transformOrigin: "50% 56%",
        }}
      >
        <svg width={stageWidth} height={stageHeight} viewBox={`0 0 ${stageWidth} ${stageHeight}`}>
          <defs>
            <path id={arcId1} d={pathD1} fill="none" />
            {isDouble ? <path id={arcId2} d={pathD2} fill="none" /> : null}
            <filter id="luxArcGlow" x="-25%" y="-25%" width="150%" height="150%">
              <feGaussianBlur stdDeviation="4.5" result="b" />
              <feMerge>
                <feMergeNode in="b" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          </defs>
          <path d={ringD} fill="none" stroke="rgba(255,248,236,0.34)" strokeWidth={1.2 * scaleK} />
          <text
            fill="#FFFFFF"
            fontFamily={serifStack}
            fontWeight={700}
            fontSize={fontSize}
            letterSpacing={`${trackingRatio}em`}
            filter="url(#luxArcGlow)"
          >
            <textPath href={`#${arcId1}`} startOffset="50%" textAnchor="middle">
              {arcLines[0]}
            </textPath>
          </text>
          {isDouble ? (
            <g opacity={inAlpha2} transform={`translate(0, ${botShiftY.toFixed(1)})`}>
              <text
                fill="#FFFFFF"
                fontFamily={serifStack}
                fontWeight={700}
                fontSize={fontSize}
                letterSpacing={`${trackingRatio}em`}
                filter="url(#luxArcGlow)"
              >
                <textPath href={`#${arcId2}`} startOffset="50%" textAnchor="middle">
                  {arcLines[1]}
                </textPath>
              </text>
            </g>
          ) : null}
        </svg>
      </AbsoluteFill>
    );
  }

  // (C) 模糊聚焦（blur(10px) -> 0）＋ 字距展開（0.02em -> 0.24em）＋ 彈性過衝曲線
  const focusFrames = Math.min(18, Math.max(10, Math.floor(cueDurFrames * 0.35)));
  const snapEase = Easing.bezier(0.34, 1.56, 0.64, 1);
  const blurPx = interpolate(localFrame, [0, focusFrames], [10, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const trackingEm = interpolate(localFrame, [0, cueDurFrames], [0.02, chars.length > 14 ? 0.12 : 0.24], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.quad),
  });
  const popScale = interpolate(localFrame, [0, focusFrames], [0.88, 1.0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: snapEase,
  });
  const inAlpha = interpolate(localFrame, [0, 8], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: "0 7%",
        textAlign: "center",
        opacity: inAlpha * outAlpha,
        filter: blurPx > 0.15 ? `blur(${blurPx.toFixed(2)}px)` : "none",
      }}
    >
      <div
        style={{
          fontFamily: serifStack,
          fontWeight: 700,
          fontSize: `${Math.round((chars.length > 14 ? 38 : chars.length > 9 ? 48 : 62) * scaleK)}px`,
          letterSpacing: `${trackingEm.toFixed(3)}em`,
          paddingLeft: `${trackingEm.toFixed(3)}em`,
          lineHeight: 1.32,
          color: "#FFFFFF",
          textShadow: softWhiteGlow,
          transform: `scale(${popScale.toFixed(4)})`,
        }}
      >
        {text}
      </div>
    </AbsoluteFill>
  );
};

const SymmetricAudioVisualizer: React.FC<{
  waveFrames: number[][];
  scaleK: number;
}> = ({ waveFrames, scaleK }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;
  const bands = waveFrames[Math.min(frame, Math.max(0, waveFrames.length - 1))] || [];
  const barCount = 52;
  const maxBarH = Math.round(58 * scaleK);
  const minBarH = Math.round(8 * scaleK);

  const bars = useMemo(() => {
    const out: Array<{ h: number; centerWeight: number }> = [];
    const nBands = Math.max(1, bands.length);
    const peakAll = bands.length > 0 ? Math.max(...bands) : 0.45;
    const meanAll = bands.length > 0 ? bands.reduce((a, b) => a + b, 0) / nBands : 0.32;
    for (let i = 0; i < barCount; i++) {
      const rel = i / (barCount - 1);
      const distC = Math.abs(rel - 0.5) * 2.0;
      const envelope = Math.exp(-Math.pow(distC / 0.72, 2.0));
      let e = 0.28;
      if (bands.length > 0) {
        const startB = Math.min(nBands - 1, Math.floor(nBands * 0.10));
        const spanB = Math.max(1, nBands - startB);
        const idxF = startB + Math.min(1, distC * 0.95) * (spanB - 1);
        const i0 = Math.floor(idxF);
        const i1 = Math.min(nBands - 1, i0 + 1);
        const fr = idxF - i0;
        const local = bands[i0] * (1 - fr) + bands[i1] * fr;
        e = local * 0.48 + peakAll * 0.32 + meanAll * 0.20;
      } else {
        e = 0.38 + 0.34 * Math.abs(Math.sin(i * 0.48 + t * 5.4));
      }
      const ripple = 0.78 + 0.22 * Math.abs(Math.sin(i * 0.68 + t * 6.8));
      const h = minBarH + (maxBarH - minBarH) * Math.min(1, e * ripple) * (0.22 + 0.78 * envelope);
      out.push({ h, centerWeight: 1 - distC });
    }
    return out;
  }, [bands, maxBarH, minBarH, t]);

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        gap: `${Math.max(2, Math.round(7.5 * scaleK))}px`,
        height: `${maxBarH + Math.round(6 * scaleK)}px`,
        width: "100%",
      }}
    >
      {bars.map((b, idx) => (
        <div
          key={idx}
          style={{
            width: `${Math.max(2, Math.round(3.2 * scaleK))}px`,
            height: `${Math.round(b.h)}px`,
            borderRadius: "999px",
            background:
              b.centerWeight > 0.42
                ? `linear-gradient(180deg, #FFFFFF 0%, ${GOLD_BRIGHT} 50%, #FFFFFF 100%)`
                : "rgba(255, 255, 255, 0.72)",
            boxShadow: b.centerWeight > 0.52 ? "0 0 8px rgba(255, 240, 206, 0.55)" : "none",
          }}
        />
      ))}
    </div>
  );
};

const LyricsScrollerRoll: React.FC<{
  subtitles: LyricCue[];
  scaleK: number;
  serifStack: string;
}> = ({ subtitles, scaleK, serifStack }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  if (!subtitles || subtitles.length === 0) return null;

  let activeIdx = 0;
  for (let i = 0; i < subtitles.length; i++) {
    if (t >= subtitles[i].start) {
      activeIdx = i;
    } else {
      break;
    }
  }

  // 平滑 cubic-bezier 向上滾動對齊（線性平穩感，與上方動態字形成對比）
  let smoothIdx = activeIdx;
  if (activeIdx > 0) {
    const dt = t - subtitles[activeIdx].start;
    const scrollDur = 0.42;
    if (dt >= 0 && dt < scrollDur) {
      const p = interpolate(dt, [0, scrollDur], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: Easing.bezier(0.22, 1, 0.36, 1),
      });
      smoothIdx = activeIdx - 1 + p;
    }
  }

  const rowH = Math.round(52 * scaleK);

  return (
    <div
      style={{
        position: "relative",
        flex: 1,
        width: "100%",
        overflow: "hidden",
        WebkitMaskImage:
          "linear-gradient(to bottom, transparent 0%, rgba(0,0,0,0.32) 15%, black 32%, black 68%, rgba(0,0,0,0.32) 85%, transparent 100%)",
        maskImage:
          "linear-gradient(to bottom, transparent 0%, rgba(0,0,0,0.32) 15%, black 32%, black 68%, rgba(0,0,0,0.32) 85%, transparent 100%)",
      }}
    >
      {subtitles.map((cue, idx) => {
        const delta = idx - smoothIdx;
        if (Math.abs(delta) > 5.2) return null;
        const absD = Math.abs(delta);
        const isCurrent = absD < 0.45;
        const opacity = isCurrent
          ? 1.0
          : absD < 1.5
            ? interpolate(absD, [0.45, 1.5], [0.92, 0.35], { extrapolateRight: "clamp" })
            : interpolate(absD, [1.5, 4.2], [0.35, 0.16], { extrapolateRight: "clamp" });
        const blurPx = absD <= 1.3 ? 0 : Math.min(1.6, (absD - 1.3) * 0.65);
        const scaleVal = isCurrent ? 1.05 : 0.96;

        return (
          <div
            key={`${idx}-${cue.start}`}
            style={{
              position: "absolute",
              left: "6%",
              right: "6%",
              top: "48%",
              height: `${rowH}px`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              textAlign: "center",
              translate: `0px ${(delta * rowH - rowH / 2).toFixed(1)}px`,
              scale: `${scaleVal}`,
              opacity,
              filter: blurPx > 0.1 ? `blur(${blurPx.toFixed(2)}px)` : "none",
              fontFamily: serifStack,
              fontWeight: isCurrent ? 700 : 400,
              fontSize: `${Math.round((isCurrent ? 31 : 27) * scaleK)}px`,
              letterSpacing: "0.08em",
              color: "#FFFFFF",
              textShadow: isCurrent
                ? "0 0 12px rgba(255,255,255,0.75), 0 2px 10px rgba(8,6,14,0.55)"
                : "none",
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {cue.text}
          </div>
        );
      })}
    </div>
  );
};

export const LuxuryPlayerCardMV: React.FC<EditorialMVProps> = (props) => {
  const frame = useCurrentFrame();
  const { width, height, fps, durationInFrames } = useVideoConfig();
  const scaleK = width / 1080;
  const serifStack = `'${FONT_SERIF}', '${FONT_FALLBACK}', 'Shippori Mincho', 'Noto Serif TC', serif`;
  const sansStack = `'${FONT_SANS}', 'Montserrat', 'Segoe UI', sans-serif`;

  const t = frame / fps;
  const clipSec = Math.max(1, durationInFrames / fps - (props.endBlackTailSec || 0));
  const progressRatio = Math.max(0, Math.min(1, t / clipSec));

  const marginX = Math.round(width * 0.088);
  const cardWidth = Math.round(760 * scaleK); // 16:9 橫向長方形圓角封面卡片（border-radius: 12px）
  const cardHeight = Math.round((cardWidth * 9) / 16);

  const [titleMain, titleSubFromPipe] = useMemo(() => {
    const raw = (props.songTitle || "").trim();
    if (raw.includes("||")) {
      const p = raw.split("||");
      return [p[0].trim(), (p[1] || "").trim()];
    }
    return [raw, ""];
  }, [props.songTitle]);
  const subtitleText = (props.posterSubtitle || "").trim() || titleSubFromPipe;

  const [leftMain, leftSub] = useMemo(() => {
    const raw = (props.brandLeft || "").trim();
    if (raw.includes("||")) {
      const p = raw.split("||");
      return [p[0].trim(), (p[1] || "").trim()];
    }
    return [raw, props.bpm > 0 ? `${Math.round(props.bpm)} BPM` : ""];
  }, [props.brandLeft, props.bpm]);

  const [rightMain, rightSub] = useMemo(() => {
    const raw = (props.brandRight || "").trim();
    if (raw.includes("||")) {
      const p = raw.split("||");
      return [p[0].trim(), (p[1] || "").trim()];
    }
    return [raw, ""];
  }, [props.brandRight]);

  const tickLen = Math.round(12 * scaleK);

  return (
    <AbsoluteFill style={{ backgroundColor: "#000000" }}>
      <LuxuryFontLoader
        localFontFile={props.localFontFile}
        fallbackFontFile={props.fallbackFontFile}
        sansFontFile={props.sansFontFile}
      />

      <EndingEffectStage
        endingEffect={props.endingEffect}
        endingEffectDurationSec={props.endingEffectDurationSec}
        endingSfxFile={props.endingSfxFile}
        endBlackTailSec={props.endBlackTailSec}
      >
        <AbsoluteFill style={{ backgroundColor: "#0E0B14" }}>
      {/* 1. 環境背景層：全螢幕高斯模糊 blur(28px) + brightness(0.42) + 四角暗角 Vignette */}
      <ArtworkMedia
        mediaFile={props.mediaFile}
        mediaIsVideo={props.mediaIsVideo}
        storyboardClips={props.storyboardClips || []}
        transitionStyle={props.transitionStyle || "prism_flash"}
        bgMotion={props.bgMotion}
        blurredBackdrop
      />
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          background:
            "radial-gradient(ellipse 82% 76% at 50% 46%, rgba(0,0,0,0) 38%, rgba(8,6,12,0.56) 100%)",
        }}
      />
      <SubtleStardust scaleK={scaleK} />

      {/* 2. 頂部資訊列：極細無襯線 Montserrat（letter-spacing: 0.16em） */}
      <div
        style={{
          position: "absolute",
          left: `${marginX}px`,
          right: `${marginX}px`,
          top: `${Math.round(height * 0.048)}px`,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          pointerEvents: "none",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: `${Math.round(4 * scaleK)}px` }}>
          {leftMain ? (
            <div
              style={{
                fontFamily: sansStack,
                fontWeight: 300,
                fontSize: `${Math.round(20 * scaleK)}px`,
                letterSpacing: "0.16em",
                color: "rgba(255, 250, 240, 0.90)",
              }}
            >
              {leftMain}
            </div>
          ) : null}
          {leftSub ? (
            <div
              style={{
                fontFamily: sansStack,
                fontWeight: 300,
                fontSize: `${Math.round(13 * scaleK)}px`,
                letterSpacing: "0.20em",
                textTransform: "uppercase",
                color: "rgba(235, 212, 168, 0.68)",
              }}
            >
              {leftSub}
            </div>
          ) : null}
        </div>

        <div
          style={{
            display: "flex",
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "flex-end",
            gap: `${Math.round(12 * scaleK)}px`,
          }}
        >
          {props.brandRightLogoFile ? (
            <Img
              src={staticFile(props.brandRightLogoFile)}
              style={{
                maxHeight: `${Math.round(48 * scaleK)}px`,
                maxWidth: `${Math.round(220 * scaleK)}px`,
                width: "auto",
                height: "auto",
                objectFit: "contain",
                filter: "drop-shadow(0 2px 10px rgba(0, 0, 0, 0.42))",
              }}
            />
          ) : null}
          {rightMain || rightSub ? (
            <div
              style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "flex-end",
                gap: `${Math.round(4 * scaleK)}px`,
              }}
            >
              {rightMain ? (
                <div
                  style={{
                    fontFamily: serifStack,
                    fontWeight: 600,
                    fontSize: `${Math.round(24 * scaleK)}px`,
                    letterSpacing: "0.15em",
                    color: "rgba(255, 252, 246, 0.94)",
                  }}
                >
                  {rightMain}
                </div>
              ) : null}
              {rightSub ? (
                <div
                  style={{
                    fontFamily: sansStack,
                    fontWeight: 300,
                    fontSize: `${Math.round(12 * scaleK)}px`,
                    letterSpacing: "0.22em",
                    textTransform: "uppercase",
                    color: "rgba(235, 212, 168, 0.72)",
                  }}
                >
                  {rightSub}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      {/* 極輕通透建築線框（不壓黑底，讓背景插畫光影自然透出） */}
      <div
        style={{
          position: "absolute",
          left: `${marginX}px`,
          right: `${marginX}px`,
          top: `${Math.round(height * 0.098)}px`,
          bottom: `${Math.round(height * 0.088)}px`,
          border: `1px solid ${GOLD_LINE}`,
          background: "rgba(14, 11, 18, 0.16)",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          paddingTop: `${Math.round(36 * scaleK)}px`,
          paddingBottom: `${Math.round(132 * scaleK)}px`, // 底部留白避開 YT Shorts 訂閱鈕
          boxSizing: "border-box",
        }}
      >
        {/* 四角極細十字刻度 */}
        {[
          { left: -tickLen, top: -1, w: tickLen, h: 1 },
          { left: -1, top: -tickLen, w: 1, h: tickLen },
          { right: -tickLen, top: -1, w: tickLen, h: 1 },
          { right: -1, top: -tickLen, w: 1, h: tickLen },
          { left: -tickLen, bottom: -1, w: tickLen, h: 1 },
          { left: -1, bottom: -tickLen, w: 1, h: tickLen },
          { right: -tickLen, bottom: -1, w: tickLen, h: 1 },
          { right: -1, bottom: -tickLen, w: 1, h: tickLen },
        ].map((s, idx) => (
          <div
            key={idx}
            style={{
              position: "absolute",
              ...s,
              width: `${s.w}px`,
              height: `${s.h}px`,
              backgroundColor: GOLD_LINE,
              pointerEvents: "none",
            }}
          />
        ))}

        {/* 3. 主視覺方框（16:9 橫向長方形圓角封面卡片 border-radius: 12px）＋ 4. 動態歌詞舞台 */}
        <div
          style={{
            position: "relative",
            width: `${cardWidth}px`,
            height: `${cardHeight}px`,
            borderRadius: `${Math.round(12 * scaleK)}px`,
            border: "1px solid rgba(255, 244, 224, 0.42)",
            boxShadow:
              "0 20px 54px rgba(0, 0, 0, 0.42), inset 0 0 28px rgba(255, 244, 224, 0.18)",
            overflow: "hidden",
            flexShrink: 0,
          }}
        >
          <ArtworkMedia
            mediaFile={props.mediaFile}
            mediaIsVideo={props.mediaIsVideo}
            storyboardClips={props.storyboardClips || []}
            transitionStyle={props.transitionStyle || "prism_flash"}
            bgMotion={props.bgMotion}
          />
          {/* 極輕內發光與保護微暗角 */}
          <AbsoluteFill
            style={{
              pointerEvents: "none",
              boxShadow: "inset 0 0 36px rgba(255, 244, 224, 0.16)",
              background:
                "radial-gradient(ellipse 86% 84% at 50% 50%, rgba(12,10,18,0.08) 0%, rgba(12,10,18,0.28) 100%)",
            }}
          />
          {props.enableSubtitles && props.subtitles.length > 0 ? (
            <KineticTypographyStage
              subtitles={props.subtitles}
              stageWidth={cardWidth}
              stageHeight={cardHeight}
              scaleK={scaleK}
              serifStack={serifStack}
            />
          ) : null}
        </div>

        {/* 5. 中部擬態播放器 UI：明朝大標 + Montserrat 英文副標 + 菱形進度條 + 52 條對稱音頻波紋 */}
        <div
          style={{
            width: `${cardWidth}px`,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            paddingTop: `${Math.round(32 * scaleK)}px`,
            paddingBottom: `${Math.round(14 * scaleK)}px`,
            flexShrink: 0,
          }}
        >
          {titleMain ? (
            <div
              style={{
                fontFamily: serifStack,
                fontWeight: 700,
                fontSize: `${Math.round(44 * scaleK)}px`,
                letterSpacing: "0.08em",
                color: "#FFFFFF",
                textShadow: "0 2px 14px rgba(0,0,0,0.42)",
                textAlign: "center",
              }}
            >
              {titleMain}
            </div>
          ) : null}

          {subtitleText ? (
            <div
              style={{
                marginTop: `${Math.round(8 * scaleK)}px`,
                fontFamily: sansStack,
                fontWeight: 300,
                fontSize: `${Math.round(18 * scaleK)}px`,
                letterSpacing: "0.18em",
                textTransform: "uppercase",
                color: "rgba(255, 248, 236, 0.72)",
                textAlign: "center",
              }}
            >
              {subtitleText}
            </div>
          ) : null}

          {/* 極細進度線 + 菱形(◆)節點 + Montserrat 時間碼 */}
          <div style={{ width: "100%", marginTop: `${Math.round(24 * scaleK)}px` }}>
            <div
              style={{
                position: "relative",
                width: "100%",
                height: `${Math.max(1.5, Math.round(2 * scaleK))}px`,
                backgroundColor: "rgba(255, 255, 255, 0.22)",
              }}
            >
              <div
                style={{
                  position: "absolute",
                  left: 0,
                  top: 0,
                  bottom: 0,
                  width: `${(progressRatio * 100).toFixed(2)}%`,
                  background: `linear-gradient(90deg, ${GOLD} 0%, #FFFFFF 100%)`,
                }}
              />
              <div
                style={{
                  position: "absolute",
                  left: `${(progressRatio * 100).toFixed(2)}%`,
                  top: "50%",
                  width: `${Math.round(10 * scaleK)}px`,
                  height: `${Math.round(10 * scaleK)}px`,
                  backgroundColor: "#FFFFFF",
                  transform: "translate(-50%, -50%) rotate(45deg)",
                  boxShadow: "0 0 10px rgba(255, 244, 214, 0.95)",
                }}
              />
            </div>

            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                marginTop: `${Math.round(8 * scaleK)}px`,
                fontFamily: sansStack,
                fontWeight: 300,
                fontSize: `${Math.round(14 * scaleK)}px`,
                letterSpacing: "0.14em",
                color: "rgba(255, 248, 236, 0.62)",
              }}
            >
              <span>{formatClock(t)}</span>
              <span>{formatClock(clipSec)}</span>
            </div>
          </div>

          {/* 52 根對稱垂直音頻波紋 */}
          {props.enableWave ? (
            <div style={{ width: "100%", marginTop: `${Math.round(18 * scaleK)}px` }}>
              <SymmetricAudioVisualizer waveFrames={props.waveFrames} scaleK={scaleK} />
            </div>
          ) : null}
        </div>

        {/* 6. 下半部預覽式滾動歌詞區（7~8 行 + mask-image 上下漸隱 + 35% 透明度對比） */}
        {props.enableSubtitles && props.subtitles.length > 0 ? (
          <LyricsScrollerRoll
            subtitles={props.subtitles}
            scaleK={scaleK}
            serifStack={serifStack}
          />
        ) : (
          <div style={{ flex: 1 }} />
        )}
      </div>
        </AbsoluteFill>
      </EndingEffectStage>

      {props.audioFile ? (
        <Audio
          src={staticFile(props.audioFile)}
          trimBefore={Math.max(0, Math.round((props.audioStartSec || 0) * fps))}
          volume={(f) =>
            computeEndingAudioVolume(
              f,
              fps,
              durationInFrames,
              props.endingEffect || "none",
              props.endingEffectDurationSec || 0,
              props.endBlackTailSec || 0
            )
          }
        />
      ) : null}
    </AbsoluteFill>
  );
};
