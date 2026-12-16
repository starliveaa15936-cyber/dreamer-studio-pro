import React, { useMemo } from "react";
import {
  AbsoluteFill,
  Easing,
  Img,
  Sequence,
  continueRender,
  delayRender,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { Audio, Video } from "@remotion/media";
import type { EditorialMVProps, LyricCue, StoryboardClip } from "./types";
import { EndingEffectStage, computeEndingAudioVolume } from "./EndingEffectStage";

const FONT_FAMILY_NAME = "DreamerEditorialSerif";
const FALLBACK_FONT_NAME = "DreamerEditorialSerifFallback";

const LocalFontLoader: React.FC<{ localFontFile: string; fallbackFontFile?: string }> = ({
  localFontFile,
  fallbackFontFile,
}) => {
  const [handle] = React.useState(() =>
    localFontFile || fallbackFontFile ? delayRender("Loading local editorial serif fonts") : null
  );

  React.useEffect(() => {
    if (handle === null) return;
    let cancelled = false;
    const tasks: Promise<void>[] = [];

    if (localFontFile) {
      const url = staticFile(localFontFile);
      const face = new FontFace(FONT_FAMILY_NAME, `url(${url})`, {
        weight: "400 800",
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
    }

    if (fallbackFontFile) {
      const url2 = staticFile(fallbackFontFile);
      const face2 = new FontFace(FALLBACK_FONT_NAME, `url(${url2})`, {
        weight: "500 800",
        style: "normal",
      });
      tasks.push(
        face2
          .load()
          .then((loaded) => {
            if (!cancelled) document.fonts.add(loaded);
          })
          .catch(() => {})
      );
    }

    Promise.all(tasks).finally(() => {
      if (!cancelled) continueRender(handle);
    });
    return () => {
      cancelled = true;
    };
  }, [localFontFile, fallbackFontFile, handle]);

  return null;
};

const AnimatedBackdrop: React.FC<{
  mediaFile: string;
  mediaIsVideo: boolean;
  storyboardClips: StoryboardClip[];
  transitionStyle: EditorialMVProps["transitionStyle"];
  bgMotion: EditorialMVProps["bgMotion"];
  colorGrade: EditorialMVProps["colorGrade"];
}> = ({ mediaFile, mediaIsVideo, storyboardClips, transitionStyle, bgMotion, colorGrade }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const t = frame / fps;

  const scaleVal =
    bgMotion === "static"
      ? 1.0
      : bgMotion === "cinema_pan"
        ? 1.08
        : 1.02 + 0.024 * Math.sin(t * 0.42);
  const tx = bgMotion === "cinema_pan" ? Math.sin(t * 0.25) * 18 : 0;
  const ty = bgMotion === "breathe" ? Math.cos(t * 0.35) * 6 : 0;

  const filterCss =
    colorGrade === "airy_bloom"
      ? "brightness(1.03) contrast(0.96) saturate(1.04)"
      : colorGrade === "jp_clean"
        ? "brightness(1.05) contrast(0.94) saturate(0.92)"
        : colorGrade === "warm_film"
          ? "brightness(1.01) contrast(1.02) sepia(0.12) saturate(1.06)"
          : "none";

  const baseMediaStyle: React.CSSProperties = {
    width: "100%",
    height: "100%",
    objectPosition: "center",
    scale: `${scaleVal}`,
    translate: `${tx.toFixed(2)}px ${ty.toFixed(2)}px`,
    filter: filterCss,
  };
  const imgMediaStyle: React.CSSProperties = {
    ...baseMediaStyle,
    objectFit: "cover",
  };

  if (storyboardClips && storyboardClips.length > 0) {
    const transFrames = transitionStyle === "none" ? 0 : Math.max(4, Math.round(0.55 * fps));
    // 計算轉場瞬間の稜鏡柔光閃白強度
    let flashPeak = 0;
    if (transitionStyle === "prism_flash") {
      for (let idx = 1; idx < storyboardClips.length; idx++) {
        if (storyboardClips[idx].hardCut) continue;
        const cutFrame = Math.round(storyboardClips[idx].startSec * fps);
        const dist = Math.abs(frame - cutFrame);
        if (dist < transFrames) {
          const p = 1 - dist / transFrames;
          flashPeak = Math.max(flashPeak, p * p);
        }
      }
    }

    return (
      <AbsoluteFill style={{ overflow: "hidden", backgroundColor: "#141622" }}>
        {storyboardClips.map((clip, idx) => {
          const fromF = Math.max(0, Math.round(clip.startSec * fps));
          const rawDurF = Math.max(1, Math.round(clip.durationSec * fps));
          const overlapEnd = idx < storyboardClips.length - 1 ? transFrames : 0;
          const durF = Math.min(durationInFrames - fromF, rawDurF + overlapEnd);
          if (durF <= 0) return null;

          const localF = frame - fromF;
          const fadeIn =
            idx === 0 || clip.hardCut || transFrames === 0
              ? 1
              : interpolate(localF, [0, transFrames], [0, 1], {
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
                      objectFit="cover" style={clip.baked ? {...baseMediaStyle, scale: "1", translate: "none"} : baseMediaStyle} />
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
              opacity: flashPeak * 0.58,
              background:
                "radial-gradient(circle at 50% 45%, rgba(255,255,255,0.95) 0%, rgba(255,232,248,0.52) 45%, rgba(186,230,253,0.22) 85%)",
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
          background:
            "radial-gradient(circle at 30% 25%, #3a3456 0%, #1d2236 52%, #111420 100%)",
        }}
      />
    );
  }

  return (
    <AbsoluteFill style={{ overflow: "hidden", backgroundColor: "#141622" }}>
      {mediaIsVideo ? (
        <Video src={staticFile(mediaFile)} loop muted objectFit="cover" style={baseMediaStyle} />
      ) : (
        <Img src={staticFile(mediaFile)} style={imgMediaStyle} />
      )}
    </AbsoluteFill>
  );
};

const AiryParticleLayer: React.FC<{
  particleStyle: EditorialMVProps["particleStyle"];
  scaleK: number;
}> = ({ particleStyle, scaleK }) => {
  const frame = useCurrentFrame();
  const { width, height, fps } = useVideoConfig();
  if (!particleStyle || particleStyle === "none") return null;

  const t = frame / fps;
  const count = particleStyle === "bokeh" ? 18 : 24;

  const particles = useMemo(() => {
    const arr: Array<{
      x0: number;
      y0: number;
      r: number;
      speedY: number;
      driftAmp: number;
      phase: number;
      alpha: number;
      warm: boolean;
    }> = [];
    for (let i = 0; i < count; i++) {
      // 確定性黃金比例雜湊，零閃爍、每次渲染完全可重現
      const h1 = ((i * 2654435761) % 1000) / 1000;
      const h2 = (((i + 17) * 1597334677) % 1000) / 1000;
      const h3 = (((i + 41) * 2246822519) % 1000) / 1000;
      arr.push({
        x0: h1,
        y0: h2,
        r:
          particleStyle === "bokeh"
            ? (10 + h3 * 28) * scaleK
            : particleStyle === "petals"
              ? (6 + h3 * 10) * scaleK
              : (3 + h3 * 6) * scaleK,
        speedY:
          particleStyle === "bokeh"
            ? -(0.018 + h3 * 0.022)
            : 0.032 + h3 * 0.035,
        driftAmp: (18 + h1 * 34) * scaleK,
        phase: h2 * Math.PI * 2,
        alpha: particleStyle === "bokeh" ? 0.14 + h3 * 0.22 : 0.35 + h3 * 0.35,
        warm: i % 3 === 0,
      });
    }
    return arr;
  }, [count, particleStyle, scaleK]);

  return (
    <AbsoluteFill style={{ pointerEvents: "none", mixBlendMode: "screen" }}>
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
        <defs>
          <filter id="bokehSoftBlur" x="-40%" y="-40%" width="180%" height="180%">
            <feGaussianBlur stdDeviation={particleStyle === "bokeh" ? "4.5" : "1.2"} />
          </filter>
        </defs>
        {particles.map((p, idx) => {
          const yNorm = ((p.y0 + t * p.speedY) % 1 + 1) % 1;
          const cy = yNorm * height;
          const cx = p.x0 * width + Math.sin(t * 0.75 + p.phase) * p.driftAmp;
          const pulse = 0.75 + 0.25 * Math.sin(t * 1.4 + p.phase);
          const op = p.alpha * pulse;

          if (particleStyle === "petals") {
            const rot = (t * 28 + idx * 47) % 360;
            return (
              <ellipse
                key={idx}
                cx={cx}
                cy={cy}
                rx={p.r}
                ry={p.r * 0.52}
                fill={p.warm ? "rgba(255, 222, 236, 0.9)" : "rgba(255, 240, 246, 0.85)"}
                opacity={op}
                transform={`rotate(${rot.toFixed(1)} ${cx.toFixed(1)} ${cy.toFixed(1)})`}
                filter="url(#bokehSoftBlur)"
              />
            );
          }

          return (
            <circle
              key={idx}
              cx={cx}
              cy={cy}
              r={p.r}
              fill={p.warm ? "rgba(255, 240, 224, 0.85)" : "rgba(255, 246, 252, 0.82)"}
              opacity={op}
              filter="url(#bokehSoftBlur)"
            />
          );
        })}
      </svg>
    </AbsoluteFill>
  );
};

const OpticalHalationLayer: React.FC<{
  colorGrade: EditorialMVProps["colorGrade"];
  waveFrames: number[][];
}> = ({ colorGrade, waveFrames }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  if (colorGrade === "none") return null;

  const curBands = waveFrames[Math.min(frame, Math.max(0, waveFrames.length - 1))] || [];
  const bass =
    curBands.length > 0
      ? curBands.slice(0, 6).reduce((acc, v) => acc + v, 0) / Math.min(6, curBands.length)
      : 0.25;

  const driftX = 50 + Math.sin(t * 0.35) * 14;
  const driftY = 24 + Math.cos(t * 0.28) * 8;
  const bloomOpacity = 0.14 + 0.08 * Math.min(1, bass);

  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      {/* 日系柔焦高光溢光（Screen 混合，絕不把畫面弄髒變黑） */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          mixBlendMode: "screen",
          opacity: bloomOpacity,
          background: `radial-gradient(ellipse 75% 55% at ${driftX.toFixed(1)}% ${driftY.toFixed(
            1
          )}%, rgba(255, 244, 248, 0.72) 0%, rgba(255, 228, 240, 0.24) 45%, rgba(255, 255, 255, 0) 78%)`,
        }}
      />
      {/* 輕柔柔和底層透光霧，讓下方白字與絲線在極亮背景也能優雅浮出 */}
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: "12%",
          height: "36%",
          background:
            "radial-gradient(ellipse 90% 60% at 50% 55%, rgba(28, 24, 38, 0.18) 0%, rgba(28, 24, 38, 0) 75%)",
        }}
      />
    </AbsoluteFill>
  );
};

const EditorialCorners: React.FC<{
  brandLeft: string;
  brandRight: string;
  brandRightLogoFile?: string;
  isPortrait: boolean;
  scaleK: number;
}> = ({ brandLeft, brandRight, brandRightLogoFile = "", isPortrait, scaleK }) => {
  const serifStack = `'${FONT_FAMILY_NAME}', '${FALLBACK_FONT_NAME}', 'Shippori Mincho', 'Noto Serif TC', serif`;
  const latinSerif = `'${FONT_FAMILY_NAME}', 'Georgia', '${FALLBACK_FONT_NAME}', serif`;

  const softHalo =
    "0 0 12px rgba(255,255,255,0.92), 0 0 28px rgba(255,235,244,0.68), 0 2px 14px rgba(38,22,42,0.30)";

  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      {brandLeft.trim() ? (
        <div
          style={{
            position: "absolute",
            left: isPortrait ? "5.2%" : "3.8%",
            top: isPortrait ? "6.0%" : "6.8%",
            writingMode: "vertical-rl",
            textOrientation: "upright",
            fontFamily: serifStack,
            fontWeight: 700,
            fontSize: `${Math.round(42 * scaleK)}px`,
            letterSpacing: "0.14em",
            lineHeight: 1.18,
            color: "rgba(255, 255, 255, 0.97)",
            textShadow: softHalo,
          }}
        >
          {brandLeft.trim()}
        </div>
      ) : null}

      {brandRightLogoFile || brandRight.trim() ? (
        <div
          style={{
            position: "absolute",
            right: isPortrait ? "5.0%" : "4.2%",
            top: isPortrait ? "5.4%" : "6.2%",
            display: "flex",
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "flex-end",
            gap: `${Math.round(12 * scaleK)}px`,
          }}
        >
          {brandRightLogoFile ? (
            <Img
              src={staticFile(brandRightLogoFile)}
              style={{
                maxHeight: `${Math.round(58 * scaleK)}px`,
                maxWidth: `${Math.round(240 * scaleK)}px`,
                width: "auto",
                height: "auto",
                objectFit: "contain",
                filter: "drop-shadow(0 2px 12px rgba(38, 22, 42, 0.35))",
              }}
            />
          ) : null}
          {brandRight.trim() ? (
            <div
              style={{
                fontFamily: latinSerif,
                fontWeight: 700,
                fontSize: `${Math.round(40 * scaleK)}px`,
                letterSpacing: "0.04em",
                color: "rgba(255, 255, 255, 0.96)",
                textShadow: softHalo,
              }}
            >
              {brandRight.trim()}
            </div>
          ) : null}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};

const EditorialTitleBlock: React.FC<{
  songTitle: string;
  posterSubtitle: string;
  isPortrait: boolean;
  scaleK: number;
  offsetX: number;
  offsetY: number;
}> = ({ songTitle, posterSubtitle, isPortrait, scaleK, offsetX, offsetY }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const [mainTitle, subTitle] = useMemo(() => {
    const raw = (songTitle || "").trim();
    const sub = (posterSubtitle || "").trim();
    if (raw.includes("||")) {
      const parts = raw.split("||");
      return [parts[0].trim(), sub || (parts[1] || "").trim()];
    }
    return [raw, sub];
  }, [songTitle, posterSubtitle]);

  if (!mainTitle) return null;

  const serifStack = `'${FONT_FAMILY_NAME}', '${FALLBACK_FONT_NAME}', 'Shippori Mincho', 'Noto Serif TC', serif`;
  const latinSerif = `'${FONT_FAMILY_NAME}', 'Georgia', '${FALLBACK_FONT_NAME}', serif`;

  const fadeFrames = Math.max(1, Math.round(1.65 * fps));
  const opacity = interpolate(frame, [0, fadeFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.bezier(0.16, 1, 0.3, 1),
  });
  const blurPx = interpolate(frame, [0, fadeFrames], [9, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.bezier(0.16, 1, 0.3, 1),
  });
  const riseY = interpolate(frame, [0, fadeFrames], [14, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.bezier(0.16, 1, 0.3, 1),
  });

  const mainFontPx = Math.round((isPortrait ? 78 : 84) * scaleK);
  const subFontPx = Math.round((isPortrait ? 30 : 32) * scaleK);

  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        top: isPortrait ? "56.5%" : "59.5%",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        paddingLeft: "8%",
        paddingRight: "8%",
        textAlign: "center",
        opacity,
        filter: blurPx > 0.1 ? `blur(${blurPx.toFixed(2)}px)` : "none",
        translate: `${offsetX}px ${(offsetY + riseY).toFixed(2)}px`,
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          fontFamily: serifStack,
          fontWeight: 700,
          fontSize: `${mainFontPx}px`,
          letterSpacing: "0.08em",
          paddingLeft: "0.08em",
          lineHeight: 1.24,
          color: "#FFFFFF",
          textShadow:
            "0 0 14px rgba(255,255,255,0.95), 0 0 34px rgba(255,232,244,0.74), 0 3px 20px rgba(36,20,42,0.38)",
        }}
      >
        {mainTitle}
      </div>
      {subTitle ? (
        <div
          style={{
            marginTop: `${Math.round(10 * scaleK)}px`,
            fontFamily: latinSerif,
            fontWeight: 700,
            fontSize: `${subFontPx}px`,
            letterSpacing: "0.06em",
            paddingLeft: "0.06em",
            color: "rgba(255, 255, 255, 0.95)",
            textShadow:
              "0 0 12px rgba(255,255,255,0.88), 0 0 26px rgba(255,235,244,0.58), 0 2px 14px rgba(36,20,42,0.32)",
          }}
        >
          {subTitle}
        </div>
      ) : null}
    </div>
  );
};

const TaperedSilkWaveform: React.FC<{
  waveFrames: number[][];
  isPortrait: boolean;
  scaleK: number;
  offsetY: number;
  widthPct: number;
}> = ({ waveFrames, isPortrait, scaleK, offsetY, widthPct }) => {
  const frame = useCurrentFrame();
  const { width, fps } = useVideoConfig();

  const bands = waveFrames[Math.min(frame, Math.max(0, waveFrames.length - 1))] || [];
  const t = frame / fps;

  const wFrac = Math.max(0.35, Math.min(1.0, (widthPct || 86) / 100));
  const taperSpread = Math.max(0.38, Math.min(0.84, 0.38 + (wFrac - 0.4) * 0.72));
  const svgW = width;
  const svgH = Math.round(150 * scaleK);
  const midY = svgH / 2;
  const marginX = (width * (1 - wFrac)) / 2;
  const spanW = width - marginX * 2;
  const maxAmp = Math.round((isPortrait ? 52 : 58) * scaleK);
  const numPts = 96;

  // 構建平滑向量上下鏡像紡錘曲線（寬度與中央振幅區皆隨 widthPct 自訂伸縮）
  const { topPath, botPath } = useMemo(() => {
    const topPts: Array<[number, number]> = [];
    const botPts: Array<[number, number]> = [];
    const nBands = Math.max(1, bands.length);

    for (let i = 0; i <= numPts; i++) {
      const relX = i / numPts;
      const x = marginX + relX * spanW;
      const distC = Math.abs(relX - 0.5) * 2.0;
      const taper = Math.exp(-Math.pow(distC / taperSpread, 2.8));

      let energy = 0.0;
      if (bands.length > 0 && taper > 0.008) {
        // 從低中頻到高頻平滑映射，並在中段混入全頻能量包絡，避免無超低音的純人聲／古風曲中央出現空洞
        const startBand = Math.min(nBands - 1, Math.floor(nBands * 0.12));
        const usableBands = Math.max(1, nBands - startBand);
        const bPos = startBand + Math.min(1, distC * 1.25) * (usableBands - 1);
        const i0 = Math.floor(bPos);
        const i1 = Math.min(nBands - 1, i0 + 1);
        const fr = bPos - i0;
        const localE = bands[i0] * (1 - fr) + bands[i1] * fr;
        const peakE = Math.max(...bands);
        const meanE = bands.reduce((acc, v) => acc + v, 0) / nBands;
        const baseE = localE * 0.62 + (peakE * 0.55 + meanE * 0.45) * 0.38;
        // 細膩的聲波高頻紋理調變（讓絲線像真實示波器而非方塊直條）
        const carrier = 0.42 + 0.58 * Math.abs(Math.sin(relX * 64.0 + t * 7.5 + i * 0.35));
        energy = baseE * carrier;
      } else if (taper > 0.008) {
        energy = (0.28 + 0.22 * Math.sin(relX * 42 + t * 5.0)) * taper;
      }

      const amp = Math.max(0, energy * maxAmp * taper);
      topPts.push([x, midY - amp]);
      botPts.push([x, midY + amp]);
    }

    const toSmoothPath = (pts: Array<[number, number]>) => {
      if (pts.length < 2) return "";
      let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
      for (let i = 1; i < pts.length - 1; i++) {
        const xc = (pts[i][0] + pts[i + 1][0]) / 2;
        const yc = (pts[i][1] + pts[i + 1][1]) / 2;
        d += ` Q ${pts[i][0].toFixed(1)} ${pts[i][1].toFixed(1)}, ${xc.toFixed(1)} ${yc.toFixed(1)}`;
      }
      const last = pts[pts.length - 1];
      d += ` L ${last[0].toFixed(1)} ${last[1].toFixed(1)}`;
      return d;
    };

    return { topPath: toSmoothPath(topPts), botPath: toSmoothPath(botPts) };
  }, [bands, marginX, maxAmp, midY, spanW, t]);

  const fadeIn = interpolate(frame, [0, Math.round(1.0 * fps)], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        top: isPortrait ? "70.0%" : "75.0%",
        translate: `0px ${offsetY}px`,
        opacity: fadeIn,
        pointerEvents: "none",
      }}
    >
      <svg width={svgW} height={svgH} viewBox={`0 0 ${svgW} ${svgH}`}>
        <defs>
          <linearGradient id="silkEdgeFade" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#FFFFFF" stopOpacity="0.0" />
            <stop offset="12%" stopColor="#FFFFFF" stopOpacity="0.86" />
            <stop offset="50%" stopColor="#FFFFFF" stopOpacity="0.98" />
            <stop offset="88%" stopColor="#FFFFFF" stopOpacity="0.86" />
            <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0.0" />
          </linearGradient>
          <filter id="silkBloom" x="-10%" y="-40%" width="120%" height="180%">
            <feGaussianBlur stdDeviation={Math.max(2, 3.6 * scaleK)} result="blur1" />
            <feMerge>
              <feMergeNode in="blur1" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        {/* 中央極細基準發光絲線 */}
        <line
          x1={marginX}
          y1={midY}
          x2={svgW - marginX}
          y2={midY}
          stroke="url(#silkEdgeFade)"
          strokeWidth={Math.max(1.2, 1.8 * scaleK)}
          filter="url(#silkBloom)"
          opacity={0.78}
        />

        {/* 上下對稱向量平滑紡錘曲線 */}
        <path
          d={topPath}
          fill="none"
          stroke="url(#silkEdgeFade)"
          strokeWidth={Math.max(1.3, 2.0 * scaleK)}
          strokeLinecap="round"
          filter="url(#silkBloom)"
          opacity={0.94}
        />
        <path
          d={botPath}
          fill="none"
          stroke="url(#silkEdgeFade)"
          strokeWidth={Math.max(1.3, 2.0 * scaleK)}
          strokeLinecap="round"
          filter="url(#silkBloom)"
          opacity={0.9}
        />
      </svg>
    </div>
  );
};

const AirySubtitleLayer: React.FC<{
  subtitles: LyricCue[];
  isPortrait: boolean;
  scaleK: number;
  offsetY: number;
}> = ({ subtitles, isPortrait, scaleK, offsetY }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  const active = subtitles.find((c) => t >= c.start && t < c.end);
  if (!active) return null;

  const fadeDur = 0.24;
  const aIn = interpolate(t, [active.start, active.start + fadeDur], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const aOut = interpolate(t, [active.end - fadeDur, active.end], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const alpha = Math.min(aIn, aOut);
  if (alpha <= 0.01) return null;

  const serifStack = `'${FONT_FAMILY_NAME}', '${FALLBACK_FONT_NAME}', 'Shippori Mincho', 'Noto Serif TC', serif`;

  return (
    <div
      style={{
        position: "absolute",
        left: "8%",
        right: "8%",
        top: isPortrait ? "79.0%" : "84.0%",
        textAlign: "center",
        opacity: alpha,
        translate: `0px ${offsetY}px`,
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          fontFamily: serifStack,
          fontWeight: 700,
          fontSize: `${Math.round(36 * scaleK)}px`,
          letterSpacing: "0.08em",
          color: "#FFFFFF",
          textShadow:
            "0 0 12px rgba(255,255,255,0.92), 0 0 26px rgba(255,235,244,0.66), 0 2px 16px rgba(32,20,38,0.38)",
        }}
      >
        {active.text}
      </div>
      {active.sub ? (
        <div
          style={{
            marginTop: `${Math.round(6 * scaleK)}px`,
            fontFamily: serifStack,
            fontWeight: 600,
            fontSize: `${Math.round(23 * scaleK)}px`,
            letterSpacing: "0.05em",
            color: "rgba(255, 255, 255, 0.90)",
            textShadow: "0 0 10px rgba(255,255,255,0.80), 0 1px 12px rgba(32,20,38,0.34)",
          }}
        >
          {active.sub}
        </div>
      ) : null}
    </div>
  );
};

export const EditorialPosterMV: React.FC<EditorialMVProps> = (props) => {
  const { width, height, fps, durationInFrames } = useVideoConfig();
  const isPortrait = height > width;
  const scaleK = Math.min(width, height) / 1080;

  return (
    <AbsoluteFill style={{ backgroundColor: "#000000" }}>
      <LocalFontLoader
        localFontFile={props.localFontFile}
        fallbackFontFile={props.fallbackFontFile}
      />

      <EndingEffectStage
        endingEffect={props.endingEffect}
        endingEffectDurationSec={props.endingEffectDurationSec}
        endingSfxFile={props.endingSfxFile}
        endBlackTailSec={props.endBlackTailSec}
      >
        <AbsoluteFill style={{ backgroundColor: "#121420" }}>
      <AnimatedBackdrop
        mediaFile={props.mediaFile}
        mediaIsVideo={props.mediaIsVideo}
        storyboardClips={props.storyboardClips || []}
        transitionStyle={props.transitionStyle || "prism_flash"}
        bgMotion={props.bgMotion}
        colorGrade={props.colorGrade}
      />

      <AiryParticleLayer
        particleStyle={props.particleStyle || "none"}
        scaleK={scaleK}
      />

      <OpticalHalationLayer
        colorGrade={props.colorGrade}
        waveFrames={props.waveFrames}
      />

      <EditorialCorners
        brandLeft={props.brandLeft}
        brandRight={props.brandRight}
        brandRightLogoFile={props.brandRightLogoFile}
        isPortrait={isPortrait}
        scaleK={scaleK}
      />

      <EditorialTitleBlock
        songTitle={props.songTitle}
        posterSubtitle={props.posterSubtitle}
        isPortrait={isPortrait}
        scaleK={scaleK}
        offsetX={props.titleOffsetX}
        offsetY={props.titleOffsetY}
      />

      {props.enableWave ? (
        <TaperedSilkWaveform
          waveFrames={props.waveFrames}
          isPortrait={isPortrait}
          scaleK={scaleK}
          offsetY={props.waveOffsetY}
          widthPct={props.waveWidthPct ?? 86}
        />
      ) : null}

      {props.enableSubtitles && props.subtitles.length > 0 ? (
        <AirySubtitleLayer
          subtitles={props.subtitles}
          isPortrait={isPortrait}
          scaleK={scaleK}
          offsetY={props.subOffsetY}
        />
      ) : null}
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
