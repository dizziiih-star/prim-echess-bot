import { useEffect, useState } from "react";
import { AbsoluteFill, Html5Audio, Img, interpolate, spring, staticFile, useCurrentFrame, useDelayRender } from "remotion";
import { accentOf, Board, BOARD, LEFT, TOP } from "./Board";
import { C } from "./brand";
import { Episode, FPS, Platform, Player, ReelProps, Scene } from "./types";

const ROW = TOP + BOARD + 62; // first line under the board, still above the Instagram caption area

export const useFonts = () => {
  const { delayRender, continueRender } = useDelayRender();
  const [handle] = useState(() => delayRender("fonts"));
  useEffect(() => {
    const faces = [
      ["Black", "900"],
      ["Bold", "700"],
    ].map(([file, weight]) => new FontFace("Montserrat", `url(${staticFile(`fonts/Montserrat-${file}.ttf`)})`, { weight }).load());
    Promise.all(faces).then((loaded) => {
      loaded.forEach((f) => document.fonts.add(f));
      continueRender(handle);
    });
  }, [continueRender, handle]);
};

const center: React.CSSProperties = { display: "flex", alignItems: "center", justifyContent: "center" };
const at = (seconds: number, damping = 13) => spring({ frame: seconds * FPS, fps: FPS, config: { damping } });

/** The whole first sentence is readable from frame 0, because that frame decides whether people stay. */
const Hook: React.FC<{ scene: Scene; local: number }> = ({ scene, local }) => {
  const words = scene.chunks.flatMap((c) => c.tokens);
  const length = words.reduce((n, w) => n + w.disp.length + 1, 0);
  const size = length > 50 ? 70 : length > 34 ? 82 : 104;
  return (
    <div style={{ position: "absolute", top: 170, height: 270, left: 50, right: 50, ...center, flexWrap: "wrap", alignContent: "center", columnGap: size * 0.26, font: `900 ${size}px/1.06 Montserrat`, textAlign: "center" }}>
      {words.map((w, i) => {
        const on = local >= w.offset - 0.03;
        return (
          <span key={i} style={{ color: on ? C.gold : C.ivory, scale: String(on ? 1 + 0.1 * (1 - at(local - w.offset + 0.03)) : 1), textShadow: "0 8px 24px rgba(0,0,0,.8)" }}>
            {w.disp}
          </span>
        );
      })}
    </div>
  );
};

const Captions: React.FC<{ scene: Scene; local: number }> = ({ scene, local }) => {
  const chunk = scene.chunks.find((c) => local < c.end) ?? scene.chunks[scene.chunks.length - 1];
  const length = chunk.tokens.reduce((n, w) => n + w.disp.length + 1, 0);
  return (
    <div style={{ position: "absolute", top: 190, height: 250, left: 40, right: 40, ...center, flexWrap: "wrap", alignContent: "center", columnGap: 26, font: `900 ${length > 24 ? 84 : 102}px/1.06 Montserrat`, textAlign: "center", scale: String(0.88 + 0.12 * at(local - chunk.start + 0.06, 14)) }}>
      {chunk.tokens.map((tk, i) => {
        const next = chunk.tokens[i + 1]?.offset ?? chunk.end + 1;
        const active = local >= tk.offset - 0.03 && local < next - 0.03;
        return (
          <span key={i} style={{ color: active ? accentOf(scene.badge) : C.ivory, textShadow: "0 8px 24px rgba(0,0,0,.8)" }}>
            {tk.disp}
          </span>
        );
      })}
    </div>
  );
};

const surname = (p: Player) => p.name.split(" ").slice(-1)[0];

const Face: React.FC<{ player: Player; size: number }> = ({ player, size }) => (
  <div style={{ width: size, height: size, borderRadius: size, overflow: "hidden", border: `${size * 0.03}px solid ${C.ivory}`, background: C.walnut, ...center, font: `900 ${size * 0.45}px Montserrat`, color: C.ivory, flexShrink: 0 }}>
    {player.avatar ? <Img src={staticFile(`avatars/${player.avatar}`)} style={{ width: "100%", height: "100%", objectFit: "cover" }} /> : surname(player)[0]}
  </div>
);

/** A band across the board, so the position stays visible behind the two players. */
const Versus: React.FC<{ data: Episode; local: number }> = ({ data, local }) => {
  if (!data.players) return null;
  const k = at(local + 0.45, 15);
  const side = (p: Player, from: number) => (
    <div style={{ ...center, flexDirection: "column", gap: 14, translate: `${(1 - k) * from}px 0`, width: 380 }}>
      <Face player={p} size={250} />
      <div style={{ font: `900 ${surname(p).length > 9 ? 40 : 52}px Montserrat`, color: C.ivory }}>{surname(p)}</div>
    </div>
  );
  return (
    <div style={{ position: "absolute", top: TOP + BOARD / 2 - 210, height: 420, left: LEFT - 17, width: BOARD + 34, background: "rgba(18,12,8,.9)", borderTop: `5px solid ${C.gold}`, borderBottom: `5px solid ${C.gold}`, ...center }}>
      {side(data.players.white, -700)}
      <div style={{ font: "900 92px Montserrat", color: C.gold, scale: String(at(local + 0.25, 9)) }}>VS</div>
      {side(data.players.black, 700)}
    </div>
  );
};

const Countdown: React.FC<{ run: number; step: number }> = ({ run, step }) => {
  const n = Math.max(1, 3 - Math.floor(run / step));
  const left = Math.max(0, 1 - run / (step * 3));
  return (
    <div style={{ width: 168, height: 168, borderRadius: 84, background: `conic-gradient(${C.gold} ${left * 360}deg, ${C.walnut} 0deg)`, ...center }}>
      <div style={{ width: 136, height: 136, borderRadius: 68, background: C.night, ...center, font: "900 88px Montserrat", color: C.ivory }}>
        <span style={{ scale: String(0.6 + 0.4 * at(run % step, 10)) }}>{n}</span>
      </div>
    </div>
  );
};

const FOLLOW: Record<Platform, [string, string]> = { ig: ["Follow", "Following"], yt: ["Subscribe", "Subscribed"] };

/** Asked once, right after the payoff, when there is a reason to say yes. */
const Follow: React.FC<{ platform: Platform; run: number; puzzle: boolean }> = ({ platform, run, puzzle }) => {
  const tapped = run > 0.95;
  const press = interpolate(Math.abs(run - 0.95), [0, 0.12], [0.9, 1], { extrapolateRight: "clamp" });
  return (
    <div style={{ ...center, gap: 26, padding: "18px 22px", borderRadius: 90, background: C.ivory, color: C.night, boxShadow: "0 24px 60px rgba(0,0,0,.6)", translate: `0 ${(1 - at(run, 14)) * 420}px` }}>
      <Img src={staticFile("brand/pfp.png")} style={{ width: 108, height: 108, borderRadius: 54 }} />
      <div style={{ textAlign: "left" }}>
        <div style={{ font: "900 40px/1.15 Montserrat" }}>@prim.echess</div>
        <div style={{ font: "700 29px/1.25 Montserrat", color: "#6d5337" }}>{puzzle ? "A new puzzle every day" : "A new trick every day"}</div>
      </div>
      <div style={{ ...center, height: 92, width: 282, borderRadius: 46, background: tapped ? "#e4d3b6" : C.red, color: tapped ? C.night : "#fff", font: "900 36px Montserrat", scale: String(press) }}>
        {FOLLOW[platform][tapped ? 1 : 0]}
      </div>
    </div>
  );
};

const Card: React.FC<{ data: Episode; platform: Platform; run: number }> = ({ data, platform, run }) => {
  const k = at(run + 0.05, 15);
  return (
    <AbsoluteFill style={{ background: C.gold, translate: `0 ${(1 - k) * 1920}px`, alignItems: "center", color: C.night, textAlign: "center" }}>
      <div style={{ marginTop: 270, font: "900 122px/1 Montserrat" }}>
        YOUR TURN.
        <div style={{ font: "700 50px/1.25 Montserrat", marginTop: 26 }}>Play free puzzles on my site</div>
      </div>
      <div style={{ marginTop: 84, width: 500, height: 660, borderRadius: "14px 30px 30px 14px", background: C.walnut, color: C.ivory, rotate: `${-5 + 3 * at(run - 0.1, 9)}deg`, boxShadow: "26px 34px 0 rgba(18,12,8,.25)", display: "flex", flexDirection: "column", padding: "46px 40px 40px 72px", textAlign: "left", borderLeft: `22px solid ${C.dark}` }}>
        <div style={{ font: "700 28px Montserrat", color: C.gold }}>This week&apos;s workbook</div>
        <div style={{ font: "900 56px/1.06 Montserrat", marginTop: 20 }}>{data.workbook ?? "Chess traps"}</div>
        <Img src={staticFile("pieces/wQ.svg")} style={{ width: 250, height: 250, marginTop: "auto", alignSelf: "flex-end" }} />
      </div>
      <div style={{ marginTop: 84, padding: "34px 64px", borderRadius: 90, background: C.night, color: C.ivory, font: "900 54px Montserrat", scale: String(at(run - 0.3, 10)) }}>
        {platform === "yt" ? "Link on my channel" : "Link in bio"}
      </div>
    </AbsoluteFill>
  );
};

export const Reel: React.FC<ReelProps> = ({ data, platform }) => {
  useFonts();
  const frame = useCurrentFrame();
  if (!data) return null;
  const t = frame / FPS;
  const index = Math.max(0, data.scenes.findLastIndex((s) => t >= s.start));
  const scene = data.scenes[index];
  const local = t - scene.start;
  const accent = accentOf(scene.badge);
  const settle = spring({ frame: frame + 8, fps: FPS, config: { damping: 13, mass: 1.2 } });
  const asking = t >= data.followAt;
  const counting = scene.countdown !== null && local >= scene.countdown;
  const solved = data.puzzle && index > data.scenes.findIndex((s) => s.countdown !== null);
  // jump cut from the preview of the climax back to the start of the line
  const flash = index === 1 && data.scenes[0].coldOpen ? interpolate(local, [0, 0.16], [0.75, 0], { extrapolateRight: "clamp" }) : 0;
  // the side at the bottom fills the bar from the left
  const share = scene.evalFrac === null || (data.puzzle && !solved) ? null : data.flip ? 1 - scene.evalFrac : scene.evalFrac;

  return (
    <AbsoluteFill style={{ background: `radial-gradient(ellipse at 50% 50%, ${accent}30 0%, #1b120b 52%, ${C.night} 100%)`, fontFamily: "Montserrat" }}>
      <Html5Audio src={staticFile(`episode_${platform === "yt" ? "yt" : "ig"}.wav`)} />
      {index === 0 ? <Hook scene={scene} local={local} /> : <Captions scene={scene} local={local} />}

      {/* the board swings up into place at the start, without ever being cropped */}
      <AbsoluteFill style={{ transformOrigin: `540px ${TOP + BOARD / 2}px`, transform: `perspective(2200px) rotateX(${(1 - settle) * 30}deg) scale(${0.92 + 0.08 * settle})` }}>
        <Board data={data} scene={scene} t={t} local={local} />
      </AbsoluteFill>
      {scene.intro ? <Versus data={data} local={local} /> : null}
      <AbsoluteFill style={{ background: C.ivory, opacity: flash }} />

      {share === null ? null : (
        <div style={{ position: "absolute", top: TOP + BOARD + 30, left: LEFT, width: BOARD, height: 12, borderRadius: 6, background: "#000", overflow: "hidden" }}>
          <div style={{ height: "100%", width: `${share * 100}%`, background: C.ivory }} />
        </div>
      )}

      <div style={{ position: "absolute", top: ROW, left: 0, right: 0, ...center, alignItems: "flex-start" }}>
        {asking ? (
          t - data.followAt > 1.7 && data.cardAt === null ? (
            <div style={{ padding: "34px 56px", borderRadius: 90, background: C.gold, color: C.night, font: "900 44px Montserrat", scale: String(at(t - data.followAt - 1.65, 11)) }}>
              Free puzzles: {platform === "yt" ? "link on my channel" : "link in bio"}
            </div>
          ) : (
            <Follow platform={platform} run={t - data.followAt} puzzle={data.puzzle} />
          )
        ) : counting ? (
          <Countdown run={local - scene.countdown!} step={data.count} />
        ) : (
          <div style={{ display: !scene.label && data.title.length > 30 ? "none" : "block", font: "700 42px Montserrat", color: C.ivory, padding: "18px 40px", borderRadius: 50, background: C.walnut }}>
            {data.puzzle && !solved ? `${data.title} · ${data.tag}` : scene.label || data.title}
          </div>
        )}
      </div>
      {data.cardAt !== null && t >= data.cardAt ? <Card data={data} platform={platform} run={t - data.cardAt} /> : null}
    </AbsoluteFill>
  );
};
