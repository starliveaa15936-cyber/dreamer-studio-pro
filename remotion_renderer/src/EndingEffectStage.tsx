import React from "react";
import { AbsoluteFill, Sequence, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { Audio } from "@remotion/media";

export type EndingEffectType = "none" | "crt_off" | "vortex_collapse";

export function resolveEndingEffectDuration(
  endingEffect: EndingEffectType,
  explicitDurationSec?: number
): number {
  if (endingEffect === "none") return 0;
  if (explicitDurationSec && explicitDurationSec > 0) {
    return explicitDurationSec;
  }
  if (endingEffect === "crt_off") return 0.45;
  if (endingEffect === "vortex_collapse") return 0.6;
  return 0;
}

export function computeEndingAudioVolume(
  frame: number,
  fps: number,
  durationInFrames: number,
  endingEffect: EndingEffectType,
  endingEffectDurationSec: number,
  endBlackTailSec: number
): number {
  const totalSec = durationInFrames / Math.max(1, fps);
  const tailSec = Math.max(0, endBlackTailSec || 0);
  const contentSec = Math.max(0.2, totalSec - tailSec);
  const t = frame / Math.max(1, fps);

  if (tailSec > 0 && t >= contentSec) {
    return 0;
  }
  const fxDur = resolveEndingEffectDuration(endingEffect, endingEffectDurationSec);
  if (fxDur <= 0) {
    return 1;
  }
  // 收束特效尾段 0.14s 柔和壓低主音軌，避免斷電瞬間與關機音效打架或爆音
  const fadeLen = Math.min(0.14, fxDur * 0.45);
  const fadeStart = Math.max(0, contentSec - fadeLen);
  if (t <= fadeStart) {
    return 1;
  }
  const u = Math.min(1, Math.max(0, (t - fadeStart) / Math.max(0.01, fadeLen)));
  return Math.max(0, 0.5 * (1 + Math.cos(Math.PI * u)));
}

export const EndingEffectStage: React.FC<{
  endingEffect?: EndingEffectType;
  endingEffectDurationSec?: number;
  endingSfxFile?: string;
  endBlackTailSec?: number;
  children: React.ReactNode;
}> = ({
  endingEffect = "none",
  endingEffectDurationSec = 0,
  endingSfxFile = "",
  endBlackTailSec = 0,
  children,
}) => {
  const frame = useCurrentFrame();
  const { width, height, fps, durationInFrames } = useVideoConfig();

  const fxType: EndingEffectType =
    endingEffect === "crt_off" || endingEffect === "vortex_collapse" ? endingEffect : "none";
  const fxDur = resolveEndingEffectDuration(fxType, endingEffectDurationSec);

  if (fxType === "none" || fxDur <= 0) {
    return <AbsoluteFill>{children}</AbsoluteFill>;
  }

  const totalSec = durationInFrames / Math.max(1, fps);
  const tailSec = Math.max(0, endBlackTailSec || 0);
  const contentSec = Math.max(0.2, totalSec - tailSec);
  const fxStart = Math.max(0, contentSec - fxDur);
  const sfxStartFrame = Math.max(0, Math.round(fxStart * fps));
  const t = frame / Math.max(1, fps);
  const dt = t - fxStart;

  const sfxNode = endingSfxFile ? (
    <Sequence from={sfxStartFrame}>
      <Audio src={staticFile(endingSfxFile)} />
    </Sequence>
  ) : null;

  // 特效尚未開始：原封不動渲染主畫面
  if (dt < 0) {
    return (
      <AbsoluteFill>
        {children}
        {sfxNode}
      </AbsoluteFill>
    );
  }

  // 特效已結束（含黑畫面緩衝段）：純黑 #000000
  if (dt >= fxDur) {
    return (
      <AbsoluteFill style={{ backgroundColor: "#000000" }}>
        {sfxNode}
      </AbsoluteFill>
    );
  }

  const minDim = Math.min(width, height);

  if (fxType === "crt_off") {
    const phase1End = fxDur * (0.23 / 0.45);
    const phase2End = fxDur * (0.39 / 0.45);

    if (dt <= phase1End) {
      // 階段一：0.00~0.23s 磁偏轉失鎖垂直壓扁 + 水平微撐 + 掃描線 + 磷光輝光過曝
      const u = Math.min(1, Math.max(0, dt / Math.max(0.01, phase1End)));
      const sCurve = 0.5 * (1 - Math.cos(Math.PI * u));
      const ease = 0.45 * sCurve + 0.55 * Math.pow(u, 2.6);
      const scaleY = Math.max(0.004, 1 - ease * 0.992);
      const scaleX = 1 + 0.055 * Math.sin(Math.PI * u);
      const vel = Math.sin(Math.PI * u);
      const brightness = 1 + 1.15 * Math.pow(u, 1.8);
      const contrast = 1 + 0.25 * vel;
      const saturate = Math.max(0.45, 1 - 0.35 * Math.pow(u, 2.4));
      const scanAlpha = 0.34 * Math.sin(Math.PI * Math.min(1, u * 1.05));
      const whiteWash = 0.52 * Math.pow(u, 3.0);
      const chromaPx = Math.max(1, Math.round(width * 0.007 * vel));
      const haloU = u > 0.25 ? (u - 0.25) / 0.75 : 0;

      return (
        <AbsoluteFill style={{ backgroundColor: "#000000", overflow: "hidden" }}>
          <AbsoluteFill
            style={{
              transformOrigin: "50% 50%",
              transform: `scale(${scaleX.toFixed(4)}, ${scaleY.toFixed(5)})`,
              filter: `brightness(${brightness.toFixed(3)}) contrast(${contrast.toFixed(3)}) saturate(${saturate.toFixed(3)})`,
              boxShadow:
                vel > 0.05
                  ? `-${chromaPx}px 0 ${Math.round(chromaPx * 1.6)}px rgba(255, 68, 96, ${(0.35 * vel).toFixed(3)}), ${chromaPx}px 0 ${Math.round(chromaPx * 1.6)}px rgba(64, 210, 255, ${(0.38 * vel).toFixed(3)})`
                  : "none",
            }}
          >
            {children}

            {/* CRT 水平掃描線紋理 */}
            <AbsoluteFill
              style={{
                pointerEvents: "none",
                opacity: scanAlpha,
                backgroundImage:
                  "repeating-linear-gradient(0deg, rgba(0,0,0,0) 0px, rgba(0,0,0,0) 2px, rgba(0,0,0,0.68) 2px, rgba(0,0,0,0.68) 4px)",
              }}
            />

            {/* 電子束聚焦白熱過曝層 */}
            {whiteWash > 0.01 ? (
              <AbsoluteFill
                style={{
                  pointerEvents: "none",
                  backgroundColor: `rgba(232, 248, 255, ${whiteWash.toFixed(3)})`,
                }}
              />
            ) : null}
          </AbsoluteFill>

          {/* 多層青白磷光輝光（無縫銜接階段二水平電子束） */}
          {haloU > 0 ? (
            <div
              style={{
                position: "absolute",
                left: 0,
                right: 0,
                top: "50%",
                height: `${Math.max(12, Math.round(height * (0.018 + 0.065 * haloU)))}px`,
                transform: "translateY(-50%)",
                pointerEvents: "none",
                background: `linear-gradient(180deg, rgba(115,200,255,0) 0%, rgba(165,230,255,${(0.32 * haloU).toFixed(3)}) 35%, rgba(242,252,255,${(0.88 * haloU).toFixed(3)}) 50%, rgba(165,230,255,${(0.32 * haloU).toFixed(3)}) 65%, rgba(115,200,255,0) 100%)`,
                filter: `blur(${Math.max(4, Math.round(minDim * 0.012 * haloU))}px)`,
              }}
            />
          ) : null}

          {sfxNode}
        </AbsoluteFill>
      );
    }

    if (dt <= phase2End) {
      // 階段二：0.23~0.39s 柔邊高壓電子束水平極速收縮 + 中心十字星芒輝光
      const u = Math.min(1, Math.max(0, (dt - phase1End) / Math.max(0.01, phase2End - phase1End)));
      const ease = 0.35 * (0.5 * (1 - Math.cos(Math.PI * u))) + 0.65 * Math.pow(u, 2.3);
      const beamW = Math.max(6, width * (1 - ease * 0.985));
      const beamH = Math.max(3, Math.round(height * (0.0042 * (1 - u * 0.35))));
      const haloH = Math.max(16, Math.round(height * (0.055 * (1 - u * 0.5) + 0.014)));
      const energyBoost = 1 + 0.35 * Math.sin(Math.PI * u);
      const starSize = Math.round(minDim * (0.055 + 0.09 * Math.sin(Math.PI * u)));

      return (
        <AbsoluteFill style={{ backgroundColor: "#000000", overflow: "hidden" }}>
          {/* 外層青白磷光擴散帶 */}
          <div
            style={{
              position: "absolute",
              left: "50%",
              top: "50%",
              width: `${Math.round(beamW * 1.12)}px`,
              height: `${haloH}px`,
              transform: "translate(-50%, -50%)",
              borderRadius: "999px",
              pointerEvents: "none",
              background:
                "radial-gradient(ellipse 50% 50% at 50% 50%, rgba(230,248,255,0.85) 0%, rgba(140,218,255,0.42) 45%, rgba(80,170,255,0) 100%)",
              filter: `blur(${Math.max(6, Math.round(haloH * 0.28))}px)`,
              opacity: Math.min(1, 0.9 * energyBoost),
            }}
          />

          {/* 中心高壓電子束亮白核心 */}
          <div
            style={{
              position: "absolute",
              left: "50%",
              top: "50%",
              width: `${Math.round(beamW)}px`,
              height: `${beamH}px`,
              transform: "translate(-50%, -50%)",
              borderRadius: "999px",
              pointerEvents: "none",
              background:
                "linear-gradient(90deg, rgba(200,240,255,0.2) 0%, #F4FCFF 14%, #FFFFFF 50%, #F4FCFF 86%, rgba(200,240,255,0.2) 100%)",
              boxShadow: `0 0 ${Math.round(14 * energyBoost)}px rgba(235, 250, 255, 0.98), 0 0 ${Math.round(34 * energyBoost)}px rgba(130, 215, 255, 0.72)`,
            }}
          />

          {/* 中心十字星芒高光 */}
          <div
            style={{
              position: "absolute",
              left: "50%",
              top: "50%",
              width: `${Math.round(starSize * 1.5)}px`,
              height: `${Math.max(2, Math.round(beamH * 0.9))}px`,
              transform: "translate(-50%, -50%)",
              borderRadius: "999px",
              pointerEvents: "none",
              background:
                "radial-gradient(ellipse 50% 50% at 50% 50%, rgba(255,255,255,0.98) 0%, rgba(180,235,255,0) 100%)",
            }}
          />
          <div
            style={{
              position: "absolute",
              left: "50%",
              top: "50%",
              width: `${Math.max(2, Math.round(beamH * 0.95))}px`,
              height: `${starSize}px`,
              transform: "translate(-50%, -50%)",
              borderRadius: "999px",
              pointerEvents: "none",
              background:
                "radial-gradient(ellipse 50% 50% at 50% 50%, rgba(255,255,255,0.92) 0%, rgba(165,230,255,0) 100%)",
              filter: "blur(1px)",
            }}
          />

          {sfxNode}
        </AbsoluteFill>
      );
    }

    // 階段三：0.39~0.45s 中心磷光餘暉微光點柔順消散至純黑 #000000
    const u = Math.min(1, Math.max(0, (dt - phase2End) / Math.max(0.01, fxDur - phase2End)));
    const fade = Math.pow(1 - u, 1.8);
    const dotSize = Math.max(2, Math.round(minDim * 0.016 * (1 - u * 0.82)));
    const glowSize = Math.max(8, Math.round(minDim * 0.095 * (1 - u * 0.65)));

    return (
      <AbsoluteFill style={{ backgroundColor: "#000000", overflow: "hidden" }}>
        <div
          style={{
            position: "absolute",
            left: "50%",
            top: "50%",
            width: `${glowSize}px`,
            height: `${glowSize}px`,
            transform: "translate(-50%, -50%)",
            borderRadius: "50%",
            pointerEvents: "none",
            opacity: fade * 0.85,
            background:
              "radial-gradient(circle, rgba(245,253,255,0.92) 0%, rgba(145,222,255,0.38) 38%, rgba(80,170,255,0) 100%)",
            filter: `blur(${Math.max(3, Math.round(glowSize * 0.16))}px)`,
          }}
        />
        <div
          style={{
            position: "absolute",
            left: "50%",
            top: "50%",
            width: `${dotSize}px`,
            height: `${dotSize}px`,
            transform: "translate(-50%, -50%)",
            borderRadius: "50%",
            pointerEvents: "none",
            opacity: fade,
            backgroundColor: "#FFFFFF",
            boxShadow: `0 0 ${Math.round(dotSize * 1.4)}px rgba(220, 246, 255, 0.95)`,
          }}
        />
        {sfxNode}
      </AbsoluteFill>
    );
  }

  // vortex_collapse (0.60s)：中心漩渦坍縮 + 能量吸積光環 + 奇點星光吞噬
  const u = Math.min(1, Math.max(0, dt / Math.max(0.01, fxDur)));
  const ease = 0.3 * (0.5 * (1 - Math.cos(Math.PI * u))) + 0.7 * Math.pow(u, 2.2);
  const angleDeg = 540 * ease;
  const scale = Math.max(0.001, 1 - ease * 0.996);
  const contentOpacity = Math.max(0, 1 - Math.pow(u, 2.6));
  const radiusPct = Math.min(50, ease * 62);
  const ringDiameter = Math.max(8, Math.round(minDim * (1.05 * (1 - ease * 0.94))));
  const ringOpacity = Math.sin(Math.PI * Math.min(1, u * 1.08)) * 0.82;
  const singularityU = u > 0.65 ? (u - 0.65) / 0.35 : 0;
  const singularityOpacity = singularityU > 0 ? Math.sin(Math.PI * singularityU) : 0;
  const singularitySize = Math.max(6, Math.round(minDim * 0.11 * (1 - singularityU * 0.75)));

  return (
    <AbsoluteFill style={{ backgroundColor: "#000000", overflow: "hidden" }}>
      <AbsoluteFill
        style={{
          transformOrigin: "50% 50%",
          transform: `rotate(${angleDeg.toFixed(2)}deg) scale(${scale.toFixed(4)})`,
          borderRadius: `${radiusPct.toFixed(1)}%`,
          overflow: "hidden",
          opacity: contentOpacity,
          filter: `brightness(${(1 + 0.75 * Math.sin(Math.PI * u)).toFixed(3)}) blur(${(u * 3.2).toFixed(2)}px)`,
        }}
      >
        {children}
      </AbsoluteFill>

      {/* 能量吸積光環 */}
      {ringOpacity > 0.01 ? (
        <div
          style={{
            position: "absolute",
            left: "50%",
            top: "50%",
            width: `${ringDiameter}px`,
            height: `${ringDiameter}px`,
            transform: "translate(-50%, -50%)",
            borderRadius: "50%",
            pointerEvents: "none",
            opacity: ringOpacity,
            border: `${Math.max(2, Math.round(minDim * 0.0045))}px solid rgba(200, 236, 255, 0.88)`,
            boxShadow:
              "0 0 26px rgba(130, 195, 255, 0.72), inset 0 0 26px rgba(175, 130, 255, 0.58)",
          }}
        />
      ) : null}

      {/* 中心奇點星光吞噬 */}
      {singularityOpacity > 0.01 ? (
        <div
          style={{
            position: "absolute",
            left: "50%",
            top: "50%",
            width: `${singularitySize}px`,
            height: `${singularitySize}px`,
            transform: "translate(-50%, -50%)",
            borderRadius: "50%",
            pointerEvents: "none",
            opacity: singularityOpacity,
            background:
              "radial-gradient(circle, #FFFFFF 0%, rgba(200,232,255,0.75) 35%, rgba(130,110,255,0) 100%)",
            filter: "blur(3px)",
          }}
        />
      ) : null}

      {sfxNode}
    </AbsoluteFill>
  );
};
