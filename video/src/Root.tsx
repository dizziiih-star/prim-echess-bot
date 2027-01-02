import { CalculateMetadataFunction, Composition, staticFile } from "remotion";
import { Reel } from "./Reel";
import { FPS, ReelProps } from "./types";

// episode.json is written by export_episode.py
const calculateMetadata: CalculateMetadataFunction<ReelProps> = async ({ props }) => {
  const data = await (await fetch(staticFile("episode.json"))).json();
  return {
    durationInFrames: Math.ceil(data.duration * FPS),
    props: { ...props, data },
  };
};

export const RemotionRoot: React.FC = () => (
  <Composition
    id="Reel"
    component={Reel}
    width={1080}
    height={1920}
    fps={FPS}
    durationInFrames={FPS}
    defaultProps={{ data: null, platform: "ig" as const }}
    calculateMetadata={calculateMetadata}
  />
);
