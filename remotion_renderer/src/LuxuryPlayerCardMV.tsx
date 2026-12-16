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
const FRAME_LINE = "rgba(255, 255, 255, 0.22)";
const FRAME_GLASS_FILL = "rgba(10, 12, 18, 0.35)";
const TOP_TEXT = "rgba(255, 255, 255, 0.65)";

/** 清除中文字元之間多餘的強制空格（如「火燒 阿房 燒不盡」→「火燒阿房燒不盡」），保留英文單字間距 */
const cleanCjkSpaces = (raw: string): string => {
  if (!raw) return "";
  return raw
    .replace(/([\u3400-\u9FFF\uF900-\uFAFF\u3000-\u303F\uFF00-\uFFEF])[ \t\u3000]+(?=[\u3400-\u9FFF\uF900-\uFAFF\u3000-\u303F\uFF00-\uFFEF])/g, "$1")
    .trim();
};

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
  bgBlurPx?: number;
}> = ({
  mediaFile,
  mediaIsVideo,
  storyboardClips,
  transitionStyle,
  bgMotion,
  blurredBackdrop = false,
  bgBlurPx = 18,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  // 背景：Cover 等比例填滿 9:16 並置中裁切＋高斯模糊；前景 16:9 取景框：Contain 完整顯示原始 16:9 畫面不裁切、不放大
  const kenBurnsScale = blurredBackdrop
    ? 1.12 + 0.02 * Math.sin((frame / fps) * 0.22)
    : 1.0;

  const safeBlur = Math.max(0, Math.min(60, Number.isFinite(bgBlurPx) ? bgBlurPx : 18));
  const filterCss = blurredBackdrop
    ? `${safeBlur > 0 ? `blur(${safeBlur}px) ` : ""}brightness(0.65) saturate(1.30)`
    : "none";

  const fitMode: "cover" | "contain" = blurredBackdrop ? "cover" : "contain";

  // @remotion/media <Video> 必須透過 objectFit prop 才會生效（背景用 cover 滿版裁切，中間 16:9 取景框用 contain 完整顯示）
  const baseMediaStyle: React.CSSProperties = {
    width: "100%",
    height: "100%",
    objectPosition: "center",
    scale: `${kenBurnsScale.toFixed(4)}`,
    filter: filterCss,
  };
  const imgMediaStyle: React.CSSProperties = {
    ...baseMediaStyle,
    objectFit: fitMode,
  };

  if (storyboardClips && storyboardClips.length > 0) {
    const transFrames = transitionStyle === "none" ? 0 : Math.max(4, Math.round(0.5 * fps));
    let flashPeak = 0;
    if (!blurredBackdrop && transitionStyle === "prism_flash") {
      for (let i = 1; i < storyboardClips.length; i++) {
        if (storyboardClips[i].hardCut) continue;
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
            idx === 0 || clip.hardCut || transFrames === 0
              ? 1
              : interpolate(frame - fromF, [0, transFrames], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });
          return (
            <Sequence key={`${clip.file}-${idx}`} from={fromF} durationInFrames={durF}>
              <AbsoluteFill style={{ opacity: fadeIn }}>
                {clip.isVideo ? (
                  <Sequence from={-Math.round((clip.phase ?? 0) * fps)} layout="none">
                    <Video src={staticFile(clip.file)} loop muted
                      trimBefore={Math.round((clip.sourceIn ?? 0) * fps)}
                      trimAfter={clip.sourceOut ? Math.round(clip.sourceOut * fps) : undefined}
                      playbackRate={clip.speed ?? 1}
                      objectFit={fitMode} style={baseMediaStyle} />
                  </Sequence>
                ) : (
                  <Img src={staticFile(clip.file)} style={imgMediaStyle} />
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
        <Video src={staticFile(mediaFile)} loop muted objectFit={fitMode} style={baseMediaStyle} />
      ) : (
        <Img src={staticFile(mediaFile)} style={imgMediaStyle} />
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
  const text = cleanCjkSpaces(cue.text || "");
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

/**
 * 極細上下中軸對稱垂直音頻柱（Symmetrical Vertical Bars）：
 * - 72 根極細圓角柱（柱寬 2px、border-radius: 99px），寬度切齊 888px（x = 96..984）
 * - 高低振幅落差放大 2.5 倍（中央波峰真正飽滿，每 3~5 根形成明顯波峰與波谷起伏）
 * - 純白半透明 rgba(255,255,255,0.82)，左右兩端線性透明度漸層自然淡出
 */
const SymmetricAudioVisualizer: React.FC<{
  waveFrames: number[][];
  widthPx: number;
  scaleK: number;
}> = ({ waveFrames, widthPx, scaleK }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;
  const bands = waveFrames[Math.min(frame, Math.max(0, waveFrames.length - 1))] || [];
  const barCount = 72;
  const maxBarH = Math.max(24, Math.round(88 * scaleK));
  const minBarH = Math.max(2, Math.round(5 * scaleK));
  const barW = Math.max(1.5, Number((2.4 * scaleK).toFixed(2)));

  const bars = useMemo(() => {
    const out: number[] = [];
    const nBands = Math.max(1, bands.length);
    const peakAll = bands.length > 0 ? Math.max(...bands) : 0.78;
    const meanAll = bands.length > 0 ? bands.reduce((a, b) => a + b, 0) / nBands : 0.52;
    const dynDrive = Math.min(1.0, Math.max(0.55, peakAll * 0.65 + meanAll * 0.35));

    for (let i = 0; i < barCount; i++) {
      const rel = i / (barCount - 1);
      const distC = Math.abs(rel - 0.5) * 2.0; // 0 at center, 1 at edges
      const bell = Math.exp(-Math.pow(distC / 0.62, 2.0));

      // 每 3~5 根形成明顯交錯波峰與波谷（避免平平一排小點）
      const crest = Math.pow(Math.abs(Math.sin(i * 0.68 + t * 5.0)), 1.45);
      const subWave = 0.45 + 0.55 * Math.abs(Math.cos(i * 0.29 - t * 3.2));
      let bandFactor = 1.0;
      if (bands.length > 0) {
        const startB = Math.min(nBands - 1, Math.floor(nBands * 0.06));
        const spanB = Math.max(1, nBands - startB);
        const idxF = startB + Math.min(1, distC * 0.90) * (spanB - 1);
        const i0 = Math.floor(idxF);
        const i1 = Math.min(nBands - 1, i0 + 1);
        const fr = idxF - i0;
        const local = bands[i0] * (1 - fr) + bands[i1] * fr;
        bandFactor = 0.55 + 0.65 * Math.min(1.0, local / Math.max(0.25, peakAll));
      }

      const amp = Math.min(1.0, (0.14 + 0.86 * crest * subWave) * dynDrive * bandFactor) * bell;
      const h = minBarH + (maxBarH - minBarH) * amp;
      out.push(Math.max(minBarH, h));
    }
    return out;
  }, [bands, maxBarH, minBarH, t]);

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        width: `${widthPx}px`,
        height: `${maxBarH + Math.round(4 * scaleK)}px`,
        WebkitMaskImage:
          "linear-gradient(to right, transparent 0%, black 14%, black 86%, transparent 100%)",
        maskImage:
          "linear-gradient(to right, transparent 0%, black 14%, black 86%, transparent 100%)",
      }}
    >
      {bars.map((h, idx) => (
        <div
          key={idx}
          style={{
            width: `${barW}px`,
            height: `${Math.round(h)}px`,
            borderRadius: "99px",
            backgroundColor: "rgba(255, 255, 255, 0.82)",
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

  // 嚴格 5 行精簡聚焦（當前句 + 上 2 句 + 下 2 句），放大字級提升手機清晰度，行距 2.2 倍，下半部垂直置中
  const curFontPx = Math.round(44 * scaleK);
  const rowH = Math.round(curFontPx * 2.15);

  return (
    <div
      style={{
        position: "relative",
        flex: 1,
        width: "100%",
        overflow: "hidden",
      }}
    >
      {subtitles.map((cue, idx) => {
        const delta = idx - smoothIdx;
        if (Math.abs(delta) > 2.35) return null;
        const absD = Math.abs(delta);
        const isCurrent = absD < 0.45;
        let opacity: number;
        if (isCurrent) {
          opacity = 1.0;
        } else if (absD <= 1.35) {
          opacity = interpolate(absD, [0.45, 1.0], [0.75, 0.45], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
        } else if (absD <= 2.05) {
          opacity = interpolate(absD, [1.35, 2.0], [0.45, 0.18], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
        } else {
          opacity = interpolate(absD, [2.05, 2.35], [0.18, 0.0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
        }
        if (opacity <= 0.01) return null;

        const fontPx = isCurrent
          ? curFontPx
          : absD <= 1.35
            ? Math.round(34 * scaleK)
            : Math.round(30 * scaleK);
        const cleanLine = cleanCjkSpaces(cue.text || "");

        return (
          <div
            key={`${idx}-${cue.start}`}
            style={{
              position: "absolute",
              left: "4%",
              right: "4%",
              top: "50%",
              height: `${rowH}px`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              textAlign: "center",
              translate: `0px ${(delta * rowH - rowH / 2).toFixed(1)}px`,
              opacity,
              fontFamily: serifStack,
              fontWeight: isCurrent ? 700 : 400,
              fontSize: `${fontPx}px`,
              letterSpacing: `${(1.5 * scaleK).toFixed(1)}px`,
              color: "#FFFFFF",
              textShadow: isCurrent
                ? "0 0 16px rgba(255,255,255,0.45), 0 2px 10px rgba(0,0,0,0.45)"
                : "none",
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {cleanLine}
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
  const sansStack = `'${FONT_SANS}', '${FONT_FALLBACK}', 'Montserrat', 'Noto Sans TC', 'Microsoft JhengHei', 'Segoe UI', sans-serif`;

  const t = frame / fps;
  const clipSec = Math.max(1, durationInFrames / fps - (props.endBlackTailSec || 0));
  const progressRatio = Math.max(0, Math.min(1, t / clipSec));

  // 嚴格 1080x1920 同心網格座標（依 scaleK 等比縮放）
  const frameX0 = Math.round(54 * scaleK);
  const frameX1 = Math.round(1026 * scaleK);
  const frameY0 = Math.round(140 * scaleK);
  const frameY1 = Math.round(1780 * scaleK);
  const tickLen = Math.round(12 * scaleK);

  const contentX0 = Math.round(96 * scaleK);
  const contentX1 = Math.round(984 * scaleK);
  const contentWidth = contentX1 - contentX0; // 888px @1080w
  const topBarCenterY = Math.round(105 * scaleK); // 外框上線 140 上方 35px
  const cardWidth = contentWidth;
  const cardHeight = Math.round((cardWidth * 9) / 16); // 500px @1080w
  const innerPadTop = Math.round(42 * scaleK); // 與外框內側保持上/左/右等距 42px 內縮

  const [titleMain, titleSubFromPipe] = useMemo(() => {
    const raw = (props.songTitle || "").trim();
    if (raw.includes("||")) {
      const p = raw.split("||");
      return [p[0].trim(), (p[1] || "").trim()];
    }
    return [raw, ""];
  }, [props.songTitle]);
  // 僅在使用者主動輸入副標時才顯示，不再自動堆砌副標題
  const subtitleText = (props.posterSubtitle || "").trim() || titleSubFromPipe;

  const [leftMain, leftSub] = useMemo(() => {
    const raw = (props.brandLeft || "").trim();
    if (raw.includes("||")) {
      const p = raw.split("||");
      return [p[0].trim(), (p[1] || "").trim()];
    }
    if (raw) {
      return [raw, ""];
    }
    return [props.bpm > 0 ? `${Math.round(props.bpm)} BPM` : "", ""];
  }, [props.brandLeft, props.bpm]);

  const [rightMain, rightSub] = useMemo(() => {
    const raw = (props.brandRight || "").trim();
    if (raw.includes("||")) {
      const p = raw.split("||");
      return [p[0].trim(), (p[1] || "").trim()];
    }
    return [raw, ""];
  }, [props.brandRight]);

  const topLeftDisplay = leftSub ? `${leftMain}  ·  ${leftSub}` : leftMain;
  const topRightDisplay = rightSub ? `${rightMain}  ·  ${rightSub}` : rightMain;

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
        <AbsoluteFill style={{ backgroundColor: "#0E0D14" }}>
      {/* 1. 通透環境光暈背景：可自訂模糊半徑（預設 18px）＋65% 亮度＋130% 飽和度＋極淡暗角 */}
      <ArtworkMedia
        mediaFile={props.mediaFile}
        mediaIsVideo={props.mediaIsVideo}
        storyboardClips={props.storyboardClips || []}
        transitionStyle={props.transitionStyle || "prism_flash"}
        bgMotion={props.bgMotion}
        blurredBackdrop
        bgBlurPx={props.bgBlurPx ?? 18}
      />
      <AbsoluteFill
        style={{
          pointerEvents: "none",
          background:
            "radial-gradient(ellipse 84% 78% at 50% 45%, rgba(0,0,0,0.04) 0%, rgba(0,0,0,0.25) 100%)",
        }}
      />

      {/* 2. 乾淨閉合的長方形外框＋內層半透明深色毛玻璃底框（x=54..1026, y=140..1780，四角直角閉合、絕不凸出） */}
      <AbsoluteFill style={{ pointerEvents: "none" }}>
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
          <rect
            x={frameX0}
            y={frameY0}
            width={frameX1 - frameX0}
            height={frameY1 - frameY0}
            fill={FRAME_GLASS_FILL}
            stroke={FRAME_LINE}
            strokeWidth={1}
          />
        </svg>
      </AbsoluteFill>

      {/* 3. 頂部資訊列：垂直置中於 y = 105px，左右嚴格切齊 x = 96px 與 x = 984px */}
      <div
        style={{
          position: "absolute",
          left: `${contentX0}px`,
          width: `${contentWidth}px`,
          top: `${topBarCenterY}px`,
          transform: "translateY(-50%)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          pointerEvents: "none",
        }}
      >
        <div
          style={{
            fontFamily: sansStack,
            fontWeight: 400,
            fontSize: `${Math.round(22 * scaleK)}px`,
            letterSpacing: "0.14em",
            color: TOP_TEXT,
            whiteSpace: "nowrap",
          }}
        >
          {topLeftDisplay}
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
                maxHeight: `${Math.round(42 * scaleK)}px`,
                maxWidth: `${Math.round(180 * scaleK)}px`,
                width: "auto",
                height: "auto",
                objectFit: "contain",
              }}
            />
          ) : null}
          {topRightDisplay ? (
            <div
              style={{
                fontFamily: serifStack,
                fontWeight: 600,
                fontSize: `${Math.round(22 * scaleK)}px`,
                letterSpacing: "0.14em",
                color: TOP_TEXT,
                whiteSpace: "nowrap",
              }}
            >
              {topRightDisplay}
            </div>
          ) : null}
        </div>
      </div>

      {/* 4. 外框內主內容區：x = 96..984（總寬 888px），y = 140..1780 */}
      <div
        style={{
          position: "absolute",
          left: `${contentX0}px`,
          width: `${contentWidth}px`,
          top: `${frameY0}px`,
          height: `${frameY1 - frameY0}px`,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          paddingTop: `${innerPadTop}px`,
          paddingBottom: `${Math.round(90 * scaleK)}px`,
          boxSizing: "border-box",
        }}
      >
        {/* 主視覺 16:9 視窗（保留原始畫面不動，x = 96..984） */}
        <div
          style={{
            position: "relative",
            width: `${cardWidth}px`,
            height: `${cardHeight}px`,
            borderRadius: `${Math.round(12 * scaleK)}px`,
            border: "1px solid rgba(255, 255, 255, 0.15)",
            boxShadow: "0 20px 50px rgba(0, 0, 0, 0.52)",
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

        {/* 極簡播放器 UI：歌名 + 充足留白 + 2px 純白進度條 + 24px 雙層平滑聲波 */}
        <div
          style={{
            width: `${contentWidth}px`,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            paddingTop: `${Math.round(44 * scaleK)}px`,
            flexShrink: 0,
          }}
        >
          {titleMain ? (
            <div
              style={{
                fontFamily: serifStack,
                fontWeight: 700,
                fontSize: `${Math.round(46 * scaleK)}px`,
                letterSpacing: "0.10em",
                color: "#FFFFFF",
                textShadow: "0 2px 14px rgba(0,0,0,0.38)",
                textAlign: "center",
              }}
            >
              {titleMain}
            </div>
          ) : null}

          {subtitleText ? (
            <div
              style={{
                marginTop: `${Math.round(10 * scaleK)}px`,
                fontFamily: sansStack,
                fontWeight: 400,
                fontSize: `${Math.round(20 * scaleK)}px`,
                letterSpacing: "0.16em",
                color: "rgba(255, 255, 255, 0.55)",
                textAlign: "center",
              }}
            >
              {subtitleText}
            </div>
          ) : null}

          {/* 極簡 2px 純白進度條 + 精緻純白小圓點 + tabular-nums 時間碼（與歌名拉開充足間距） */}
          <div style={{ width: "100%", marginTop: `${Math.round(40 * scaleK)}px` }}>
            <div
              style={{
                position: "relative",
                width: "100%",
                height: `${Math.max(1.5, Math.round(2 * scaleK))}px`,
                borderRadius: "99px",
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
                  borderRadius: "99px",
                  backgroundColor: "#FFFFFF",
                }}
              />
              <div
                style={{
                  position: "absolute",
                  left: `${(progressRatio * 100).toFixed(2)}%`,
                  top: "50%",
                  width: `${Math.round(9 * scaleK)}px`,
                  height: `${Math.round(9 * scaleK)}px`,
                  borderRadius: "999px",
                  backgroundColor: "#FFFFFF",
                  transform: "translate(-50%, -50%)",
                  boxShadow: "0 0 8px rgba(255, 255, 255, 0.65)",
                }}
              />
            </div>

            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                marginTop: `${Math.round(10 * scaleK)}px`,
                fontFamily: `'Consolas', 'SFMono-Regular', ${sansStack}`,
                fontWeight: 400,
                fontSize: `${Math.round(15 * scaleK)}px`,
                letterSpacing: "0.06em",
                fontVariantNumeric: "tabular-nums",
                color: "rgba(255, 255, 255, 0.52)",
              }}
            >
              <span>{formatClock(t)}</span>
              <span>{formatClock(clipSec)}</span>
            </div>
          </div>

          {/* 雙層平滑連續聲波曲線（總高 24px，左右與進度條完全切齊 x = 96..984） */}
          {props.enableWave ? (
            <div style={{ width: "100%", marginTop: `${Math.round(22 * scaleK)}px` }}>
              <SymmetricAudioVisualizer
                waveFrames={props.waveFrames}
                widthPx={contentWidth}
                scaleK={scaleK}
              />
            </div>
          ) : null}
        </div>

        {/* 5. 下半部 5 行精簡聚焦滾動歌詞區（行距 2.2 倍＋上下大留白） */}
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
