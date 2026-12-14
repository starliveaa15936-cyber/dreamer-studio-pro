import React from "react";
import { Composition } from "remotion";
import { EditorialPosterMV } from "./EditorialPosterMV";
import { LuxuryPlayerCardMV } from "./LuxuryPlayerCardMV";
import { defaultEditorialMVProps, type EditorialMVProps } from "./types";

const calcMeta = ({ props }: { props: EditorialMVProps }) => {
  const p = props as EditorialMVProps;
  return {
    width: Math.max(360, Number(p.width) || 1080),
    height: Math.max(360, Number(p.height) || 1920),
    fps: Math.max(12, Number(p.fps) || 30),
    durationInFrames: Math.max(1, Number(p.durationInFrames) || 180),
  };
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="EditorialPosterMV"
        component={EditorialPosterMV}
        durationInFrames={defaultEditorialMVProps.durationInFrames}
        fps={defaultEditorialMVProps.fps}
        width={defaultEditorialMVProps.width}
        height={defaultEditorialMVProps.height}
        defaultProps={defaultEditorialMVProps}
        calculateMetadata={calcMeta}
      />
      <Composition
        id="LuxuryPlayerCardMV"
        component={LuxuryPlayerCardMV}
        durationInFrames={defaultEditorialMVProps.durationInFrames}
        fps={defaultEditorialMVProps.fps}
        width={defaultEditorialMVProps.width}
        height={defaultEditorialMVProps.height}
        defaultProps={defaultEditorialMVProps}
        calculateMetadata={calcMeta}
      />
    </>
  );
};
