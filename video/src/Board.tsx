import { Easing, Img, interpolate, spring, staticFile } from "remotion";
import { C } from "./brand";
import { Episode, FPS, Piece, Scene } from "./types";

export const SQ = 120;
export const BOARD = SQ * 8;
export const LEFT = (1080 - BOARD) / 2;
export const TOP = 470;

const BADGE: Record<string, string> = { "!!": C.mint, "!": C.mint, "??": C.red, "?!": C.red, "?": C.red, "#": C.gold };
export const accentOf = (badge: string | null) => (badge && BADGE[badge]) || C.gold;

// two layers of stripes give each square its own piece of grain
const wood = (sq: number, light: boolean) => {
  const a = 80 + ((sq * 37) % 23);
  const [base, grain] = light ? [C.light, "rgba(120,78,34,.16)"] : [C.dark, "rgba(30,14,4,.24)"];
  return `repeating-linear-gradient(${a}deg, transparent 0 7px, ${grain} 8px 10px, transparent 11px 19px), repeating-linear-gradient(${a + 3}deg, transparent 0 23px, ${grain} 27px, transparent 33px 41px), linear-gradient(${a}deg, rgba(255,255,255,.07), rgba(0,0,0,.08)), ${base}`;
};

// top-left corner of a square in board pixels
const place = (sq: number, flip: boolean) => {
  const file = sq % 8;
  const rank = Math.floor(sq / 8);
  return { x: (flip ? 7 - file : file) * SQ, y: (flip ? rank : 7 - rank) * SQ };
};

/** Position at time t: the pieces after the last started ply, sliding from the one before. */
export type BoardData = Pick<Episode, "flip" | "start" | "scenes">;

const boardState = (data: BoardData, scene: Scene, t: number) => {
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

export const Board: React.FC<{ data: BoardData; scene: Scene; t: number; local: number; left?: number; top?: number }> = ({ data, scene, t, local, left = LEFT, top = TOP }) => {
  const { flip } = data;
  const { now, prev, ply, age } = boardState(data, scene, t);
  const move = interpolate(age, [0, 0.2], [0, 1], {
    extrapolateRight: "clamp",
    easing: Easing.bezier(0.3, 0.9, 0.25, 1),
  });
  const landed = move >= 1;
  const checkSq = scene.coldOpen ? scene.coldOpen.checkSquare : landed ? ply?.checkSquare : null;
  const glowTo = scene.coldOpen ? scene.coldOpen.to : ply?.to;
  const accent = accentOf(scene.badge);
  const shake = ply && (ply.capture || ply.mate) && age > 0.18 && age < 0.5 ? Math.sin(age * 90) * 70 * (0.5 - age) : 0;
  const moving = new Map(prev.map((p) => [p.id, p.sq]));
  const alive = new Set(now.map((p) => p.id));
  const taken = prev.filter((p) => !alive.has(p.id));
  // arrows wait until the last move of the scene has landed
  const lastAt = scene.plies.length ? scene.plies[scene.plies.length - 1].at : 0;
  const arrowIn = interpolate(local - lastAt, [0.3, 0.6], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const mate = Boolean(ply?.mate) && !scene.coldOpen;
  const stamp = spring({ frame: (age - 0.35) * FPS, fps: FPS, config: { damping: 11 } });
  // keep the stamp on the half of the board without the mated king
  const kingHigh = ply?.checkSquare != null && place(ply.checkSquare, flip).y < BOARD / 2;

  return (
    <div
      style={{
        position: "absolute",
        left: left + shake,
        top,
        width: BOARD,
        height: BOARD,
        borderRadius: 10,
        boxShadow: `0 40px 90px rgba(0,0,0,.65), 0 0 0 14px ${C.walnut}, 0 0 0 17px #b08a52, 0 0 120px ${accent}44`,
      }}
    >
      {Array.from({ length: 64 }, (_, sq) => {
        const { x, y } = place(sq, flip);
        const light = (sq % 8 + Math.floor(sq / 8)) % 2 === 1;
        const marked = (ply && (sq === ply.from || sq === ply.to)) || sq === glowTo;
        return (
          <div key={sq} style={{ position: "absolute", left: x, top: y, width: SQ, height: SQ, background: wood(sq, light) }}>
            {marked ? <div style={{ position: "absolute", inset: 0, background: "rgba(255,206,50,.55)" }} /> : null}
            {sq === checkSq ? (
              <div style={{ position: "absolute", inset: 0, background: `radial-gradient(circle, rgba(255,45,45,${0.85 + 0.15 * Math.sin(t * 9)}) 30%, rgba(255,45,45,0) 75%)` }} />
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
        if (gone && age > 0.5) return null;
        const out = gone ? interpolate(age, [0.12, 0.5], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) : 0;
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
        {(scene.coldOpen || mate ? [] : scene.arrows).map(([a, b], i) => {
          const p = place(a, flip);
          const q = place(b, flip);
          const x1 = p.x + SQ / 2;
          const y1 = p.y + SQ / 2;
          const dx = q.x + SQ / 2 - x1;
          const dy = q.y + SQ / 2 - y1;
          const end = (Math.hypot(dx, dy) - 30) * arrowIn;
          return (
            <g key={i} transform={`translate(${x1} ${y1}) rotate(${(Math.atan2(dy, dx) * 180) / Math.PI})`} opacity={arrowIn * 0.9} fill={accent}>
              <rect x={28} y={-12} width={Math.max(0, end - 58)} height={24} rx={12} />
              <polygon points={`${end},0 ${end - 44},-32 ${end - 44},32`} />
            </g>
          );
        })}
      </svg>

      {scene.badge && ply && landed && !scene.coldOpen && !mate ? (
        <div
          style={{
            position: "absolute",
            // may stick out over the frame, so that a piece in the corner stays visible
            left: place(ply.to, flip).x + SQ - 46,
            top: place(ply.to, flip).y - 46,
            width: 92,
            height: 92,
            borderRadius: 46,
            background: accent,
            color: C.night,
            font: "900 44px Montserrat",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 5,
            border: "6px solid #fff",
            scale: String(spring({ frame: (age - 0.2) * FPS, fps: FPS, config: { damping: 11 } })),
          }}
        >
          {scene.badge}
        </div>
      ) : null}

      {mate ? (
        <div
          style={{
            position: "absolute",
            top: BOARD * (kingHigh ? 0.66 : 0.2),
            left: -40,
            right: -40,
            textAlign: "center",
            font: "900 132px Montserrat",
            color: C.gold,
            WebkitTextStroke: `18px ${C.night}`,
            paintOrder: "stroke fill",
            scale: String(stamp),
            rotate: "-5deg",
            zIndex: 6,
          }}
        >
          CHECKMATE
        </div>
      ) : null}
    </div>
  );
};
