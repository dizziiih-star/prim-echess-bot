import { CalculateMetadataFunction, Composition, Still, staticFile } from "remotion";
import { Long, LONG_FPS, LongProps, Thumb } from "./Long";
import { Reel } from "./Reel";
import { FPS, ReelProps } from "./types";

// episode.json is written by export_episode.py, long.json by export_long.py
const reel: CalculateMetadataFunction<ReelProps> = async ({ props }) => {
  const data = await (await fetch(staticFile("episode.json"))).json();
  return { durationInFrames: Math.ceil(data.duration * FPS), props: { ...props, data } };
};

const long: CalculateMetadataFunction<LongProps> = async ({ props }) => {
  const data = await (await fetch(staticFile("long.json"))).json();
  return { durationInFrames: Math.ceil(data.duration * LONG_FPS), props: { ...props, data } };
};

const longStill: CalculateMetadataFunction<LongProps> = async ({ props }) => ({
  props: { ...props, data: await (await fetch(staticFile("long.json"))).json() },
});

export const RemotionRoot: React.FC = () => (
  <>
    <Composition
      id="Reel"
      component={Reel}
      width={1080}
      height={1920}
      fps={FPS}
      durationInFrames={FPS}
      defaultProps={{ data: null, platform: "ig" as const }}
      calculateMetadata={reel}
    />
    <Composition id="Long" component={Long} width={1920} height={1080} fps={LONG_FPS} durationInFrames={LONG_FPS} defaultProps={{ data: null }} calculateMetadata={long} />
    <Still id="Thumb" component={Thumb} width={1280} height={720} defaultProps={{ data: null }} calculateMetadata={longStill} />
  </>
);
