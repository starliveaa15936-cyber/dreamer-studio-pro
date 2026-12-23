import React from "react";
import { AbsoluteFill, Img, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import type { OverlayClip } from "./types";

/** 覆蓋軌圖層。offsetX / offsetY：在裁切視窗內使用時，換算回整張畫布的座標。 */
export const OverlayLayer: React.FC<{
  clips?: OverlayClip[];
  offsetX?: number;
  offsetY?: number;
}> = ({ clips, offsetX = 0, offsetY = 0 }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  if (!clips || clips.length === 0) return null;
  return (
    <AbsoluteFill
      style={{ left: -offsetX, top: -offsetY, width, height, overflow: "hidden", pointerEvents: "none" }}
    >
      {clips.map((clip, i) => {
        const at = frame - clip.from;
        if (at < 0 || at >= clip.order.length) return null;
        return (
          <Img
            key={i}
            src={staticFile(clip.files[clip.order[at]])}
            style={{
              position: "absolute",
              left: clip.left,
              top: clip.top,
              width: clip.width,
              height: clip.height,
              maxWidth: "none",
              opacity: clip.levels.length === 1 ? clip.levels[0] : clip.levels[at],
            }}
          />
        );
      })}
    </AbsoluteFill>
  );
};
