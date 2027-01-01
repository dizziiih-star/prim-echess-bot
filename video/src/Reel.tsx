import { useEffect, useState } from "react";
import {
  AbsoluteFill,
  Easing,
  Html5Audio,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useDelayRender,
} from "remotion";
import { Episode, FPS, Piece, ReelProps, Scene } from "./types";

const SQ = 127;
const BOARD = SQ * 8;
const LEFT = (1080 - BOARD) / 2;
const TOP = 500;
const FONT = "Montserrat";

const useFonts = () => {
  const { delayRender, continueRender } = useDelayRender();
  const [handle] = useState(() => delayRender("fonts"));
  useEffect(() => {
    const faces = [
      ["Black", "900"],
      ["Bold", "700"],
    ].map(([file, weight]) =>
      new FontFace(FONT, `url(${staticFile(`fonts/Montserrat-${file}.ttf`)})`, { weight }).load(),
    );
    Promise.all(faces).then((loaded) => {
      loaded.forEach((f) => document.fonts.add(f));
      continueRender(handle);
    });
  }, [continueRender, handle]);
};

// top-left corner of a square in board pixels
const place = (sq: number, flip: boolean) => {
  const file = sq % 8;
  const rank = Math.floor(sq / 8);
  return { x: (flip ? 7 - file : file) * SQ, y: (flip ? rank : 7 - rank) * SQ };
};

/** Position at time t: the pieces after the last started ply, sliding from the one before. */
const boardState = (data: Episode, scene: Scene, t: number) => {
  if (scene.coldOpen) {
    return { now: scene.coldOpen.pieces, prev: scene.coldOpen.pieces, ply: null, age: 9 };
  }
  let prev: Piece[] = data.start;
  let now: Piece[] = data.start;
  let ply = null;
  let age = 9;
  for (const s of data.scenes) {
    for (const p of s.plies) {
      const at = s.start + p.at;
      if (at > t) return { now, prev, ply, age };
      prev = now;
      now = p.pieces;
      ply = p;
      age = t - at;
    }
  }
  return { now, prev, ply, age };
};

const Board: React.FC<{ data: Episode; scene: Scene; t: number; local: number }> = ({
  data,
  scene,
  t,
  local,
}) => {
  const { flip } = data;
  const { now, prev, ply, age } = boardState(data, scene, t);
  const move = interpolate(age, [0, 0.26], [0, 1], {
    extrapolateRight: "clamp",
    easing: Easing.bezier(0.3, 0.9, 0.25, 1),
  });
  const landed = move >= 1;
  const checkSq = scene.coldOpen ? scene.coldOpen.checkSquare : landed ? ply?.checkSquare : null;
  const glowTo = scene.coldOpen ? scene.coldOpen.to : ply?.to;
  const accent = `rgb(${scene.accent.join(",")})`;
  const shake = ply && (ply.capture || ply.mate) && age > 0.24 && age < 0.55
    ? Math.sin(age * 90) * 14 * (0.55 - age)
    : 0;
  const moving = new Map(prev.map((p) => [p.id, p.sq]));
  const alive = new Set(now.map((p) => p.id));
  const taken = prev.filter((p) => !alive.has(p.id));
  const arrowIn = interpolate(local, [0.35, 0.65], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  return (
    <div
      style={{
        position: "absolute",
        left: LEFT + shake * 6,
        top: TOP,
        width: BOARD,
        height: BOARD,
        borderRadius: 28,
        overflow: "hidden",
        boxShadow: `0 40px 90px rgba(0,0,0,.65), 0 0 0 4px rgba(255,255,255,.10), 0 0 110px rgba(${scene.accent.join(",")},.28)`,
      }}
    >
      {Array.from({ length: 64 }, (_, sq) => {
        const { x, y } = place(sq, flip);
        const light = (sq % 8 + Math.floor(sq / 8)) % 2 === 1;
        const marked = (ply && (sq === ply.from || sq === ply.to)) || sq === glowTo;
        return (
          <div
            key={sq}
            style={{ position: "absolute", left: x, top: y, width: SQ, height: SQ, background: light ? "#e9edf3" : "#5f7f9c" }}
          >
            {marked ? <div style={{ position: "absolute", inset: 0, background: "rgba(255,214,64,.55)" }} /> : null}
            {sq === checkSq ? (
              <div
                style={{
                  position: "absolute",
                  inset: 0,
                  background: `radial-gradient(circle, rgba(255,45,45,${0.85 + 0.15 * Math.sin(t * 9)}) 30%, rgba(255,45,45,0) 75%)`,
                }}
              />
            ) : null}
          </div>
        );
      })}

      {[...now, ...taken].map((p) => {
        const gone = !alive.has(p.id);
        const to = place(p.sq, flip);
        const from = place(moving.get(p.id) ?? p.sq, flip);
        const travels = !gone && moving.get(p.id) !== undefined && moving.get(p.id) !== p.sq;
        const k = travels ? move : 1;
        const lift = travels ? Math.sin(Math.PI * k) : 0;
        if (gone && age > 0.55) return null;
        const out = gone ? interpolate(age, [0.16, 0.55], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) : 0;
        return (
          <Img
            key={p.id}
            src={staticFile(`pieces/${p.code}.svg`)}
            style={{
              position: "absolute",
              left: from.x + (to.x - from.x) * k + SQ * 0.04,
              top: from.y + (to.y - from.y) * k + SQ * 0.04 - lift * 26,
              width: SQ * 0.92,
              height: SQ * 0.92,
              opacity: 1 - out,
              zIndex: travels ? 3 : 1,
              transform: `translate(${out * 90}px, ${-out * 150}px) rotate(${out * 70}deg) scale(${1 + lift * 0.22})`,
              filter: `drop-shadow(0 ${6 + lift * 20}px ${5 + lift * 10}px rgba(0,0,0,.45))`,
            }}
          />
        );
      })}

      <svg width={BOARD} height={BOARD} style={{ position: "absolute", zIndex: 4 }}>
        {(scene.coldOpen ? [] : scene.arrows).map(([a, b, rgb], i) => {
          const p = place(a, flip);
          const q = place(b, flip);
          const x1 = p.x + SQ / 2;
          const y1 = p.y + SQ / 2;
          const dx = q.x + SQ / 2 - x1;
          const dy = q.y + SQ / 2 - y1;
          const len = Math.hypot(dx, dy);
          const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
          const end = (len - 30) * arrowIn;
          return (
            <g key={i} transform={`translate(${x1} ${y1}) rotate(${angle})`} opacity={arrowIn * 0.92} fill={`rgb(${rgb.join(",")})`}>
              <rect x={28} y={-13} width={Math.max(0, end - 58)} height={26} rx={13} />
              <polygon points={`${end},0 ${end - 46},-34 ${end - 46},34`} />
            </g>
          );
        })}
      </svg>

      {scene.badge && ply && landed && !scene.coldOpen ? (
        <div
          style={{
            position: "absolute",
            left: Math.min(place(ply.to, flip).x + SQ - 46, BOARD - 104),
            top: Math.max(place(ply.to, flip).y - 40, 6),
            width: 96,
            height: 96,
            borderRadius: 48,
            background: accent,
            color: "#0a0d14",
            font: `900 46px ${FONT}`,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 5,
            border: "6px solid #fff",
            scale: String(spring({ frame: (age - 0.26) * FPS, fps: FPS, config: { damping: 11 } })),
          }}
        >
          {scene.badge}
        </div>
      ) : null}
    </div>
  );
};

const Captions: React.FC<{ scene: Scene; local: number }> = ({ scene, local }) => {
  const chunk = scene.chunks.find((c) => local <= c.end) ?? scene.chunks[scene.chunks.length - 1];
  const pop = spring({ frame: Math.max(0, local - chunk.start) * FPS + 4, fps: FPS, config: { damping: 14 } });
  return (
    <div
      style={{
        position: "absolute",
        top: 250,
        height: 250,
        left: 60,
        right: 60,
        display: "flex",
        flexWrap: "wrap",
        alignContent: "center",
        justifyContent: "center",
        columnGap: 26,
        font: `900 94px/1.12 ${FONT}`,
        textAlign: "center",
        scale: String(0.85 + 0.15 * pop),
      }}
    >
      {chunk.tokens.map((tk, i) => {
        const next = chunk.tokens[i + 1]?.offset ?? chunk.end + 1;
        const active = local >= tk.offset - 0.03 && local < next - 0.03;
        return (
          <span
            key={i}
            style={{
              color: active ? `rgb(${scene.accent.join(",")})` : "#fff",
              textShadow: "0 8px 24px rgba(0,0,0,.8)",
            }}
          >
            {tk.disp}
          </span>
        );
      })}
    </div>
  );
};

export const Reel: React.FC<ReelProps> = ({ data }) => {
  useFonts();
  const frame = useCurrentFrame();
  if (!data) return null;
  const t = frame / FPS;
  const scene = [...data.scenes].reverse().find((s) => t >= s.start) ?? data.scenes[0];
  const local = t - scene.start;
  const accent = scene.accent.join(",");
  const mated = data.scenes.some((s) => s.plies.some((p) => p.mate && t >= s.start + p.at + 0.4));
  const stamp = spring({ frame: mated ? (local - 0.5) * FPS : 0, fps: FPS, config: { damping: 10 } });
  // which share of the bar belongs to White; the side at the bottom fills from the left
  const share = scene.evalFrac === null ? null : data.flip ? 1 - scene.evalFrac : scene.evalFrac;

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(ellipse at 50% 52%, rgba(${accent},.20) 0%, #0b0e16 55%, #05060a 100%)`,
        fontFamily: FONT,
      }}
    >
      <Html5Audio src={staticFile("episode.wav")} />
      <div style={{ position: "absolute", top: 0, left: 0, height: 10, width: `${(t / data.duration) * 100}%`, background: `rgb(${accent})` }} />

      <div
        style={{
          position: "absolute",
          top: 170,
          left: 0,
          right: 0,
          textAlign: "center",
          font: `700 34px ${FONT}`,
          letterSpacing: 6,
          color: `rgb(${accent})`,
        }}
      >
        {data.kicker} · {data.title}
      </div>

      <Captions scene={scene} local={local} />
      <Board data={data} scene={scene} t={t} local={local} />

      {share === null ? null : (
        <div style={{ position: "absolute", top: TOP + BOARD + 30, left: LEFT, width: BOARD, height: 18, borderRadius: 9, background: "#2a2f3c", overflow: "hidden" }}>
          <div style={{ height: "100%", width: `${share * 100}%`, background: "#f2f4f8" }} />
        </div>
      )}

      <div style={{ position: "absolute", top: TOP + BOARD + 70, left: 0, right: 0, display: "flex", justifyContent: "center" }}>
        {mated ? (
          <div
            style={{
              font: `900 112px ${FONT}`,
              color: "#ffd23f",
              textShadow: "0 0 50px rgba(255,200,40,.6)",
              scale: String(stamp),
              rotate: "-3deg",
            }}
          >
            CHECKMATE
          </div>
        ) : scene.label ? (
          <div
            style={{
              padding: "22px 46px",
              borderRadius: 60,
              border: `3px solid rgba(${accent},.75)`,
              background: "rgba(18,22,34,.92)",
              color: "#eef2fa",
              font: `700 44px ${FONT}`,
            }}
          >
            {scene.label}
          </div>
        ) : null}
      </div>

      <div style={{ position: "absolute", bottom: 90, left: 0, right: 0, textAlign: "center", font: `700 30px ${FONT}`, color: "rgba(160,172,196,.6)" }}>
        @prim.echess
      </div>
    </AbsoluteFill>
  );
};
