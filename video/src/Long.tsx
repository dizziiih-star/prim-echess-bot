import { AbsoluteFill, Html5Audio, Img, spring, staticFile, useCurrentFrame } from "remotion";
import { Board, BOARD } from "./Board";
import { C } from "./brand";
import { useFonts } from "./Reel";
import { Chunk, Piece, Scene } from "./types";

export const LONG_FPS = 30;

type Line = { start: number; duration: number; chunks: Chunk[] };
type Chapter = {
  start: number;
  duration: number;
  number: number;
  total: number;
  rating: number;
  motif: string;
  hero: "White" | "Black";
  mateIn: number;
  flip: boolean;
  countdownAt: number;
  think: number;
  startPieces: Piece[];
  scenes: Scene[];
  moves: { san: string; at: number }[];
};
export type LongData = {
  duration: number;
  introEnd: number;
  intro: Line[];
  chapters: Chapter[];
  outroAt: number;
  outro: Line[];
  site: string;
  finalRating: number;
};
export type LongProps = { data: LongData | null };

const AREA = 60; // margin around the board
const PANEL = AREA * 2 + BOARD + 40; // left edge of the text column
const WIDTH = 1920 - PANEL - AREA;

const pop = (seconds: number, damping = 13) => spring({ frame: seconds * LONG_FPS, fps: LONG_FPS, config: { damping } });

const Captions: React.FC<{ line: Line | undefined; local: number; size?: number }> = ({ line, local, size = 68 }) => {
  if (!line) return null;
  const chunk = line.chunks.find((c) => local < c.end) ?? line.chunks[line.chunks.length - 1];
  return (
    <div style={{ display: "flex", flexWrap: "wrap", columnGap: size * 0.26, font: `900 ${size}px/1.22 Montserrat`, color: C.ivory }}>
      {chunk.tokens.map((w, i) => (
        <span key={i} style={{ color: local >= w.offset - 0.03 ? C.ivory : "rgba(255,244,223,.28)" }}>
          {w.disp}
        </span>
      ))}
    </div>
  );
};

/** One square per puzzle solved; the pawn walks up and is promoted at the end. */
const Climb: React.FC<{ done: number; total: number; since: number }> = ({ done, total, since }) => {
  const cell = Math.min(104, WIDTH / (total + 1));
  const x = done === 0 ? 0 : (done - 1 + pop(since, 12)) * cell;
  return (
    <div style={{ position: "relative", display: "flex", width: cell * (total + 1), borderRadius: 12, overflow: "hidden" }}>
      {Array.from({ length: total + 1 }, (_, i) => (
        <div key={i} style={{ width: cell, height: cell, background: i % 2 ? C.dark : C.light }} />
      ))}
      <Img src={staticFile(done >= total ? "pieces/bQ.svg" : "pieces/bP.svg")} style={{ position: "absolute", left: x + 8, top: 8, width: cell - 16, height: cell - 16 }} />
    </div>
  );
};

const Countdown: React.FC<{ run: number; think: number }> = ({ run, think }) => {
  const left = Math.max(0, 1 - run / think);
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 34 }}>
      <div style={{ width: 190, height: 190, borderRadius: 95, background: `conic-gradient(${C.gold} ${left * 360}deg, ${C.walnut} 0deg)`, display: "flex", alignItems: "center", justifyContent: "center" }}>
        <div style={{ width: 156, height: 156, borderRadius: 78, background: C.night, color: C.ivory, font: "900 86px Montserrat", display: "flex", alignItems: "center", justifyContent: "center" }}>
          {Math.max(1, Math.ceil(think - run))}
        </div>
      </div>
      <div style={{ font: "700 40px/1.3 Montserrat", color: C.muted }}>
        Find the
        <br />
        first move
      </div>
    </div>
  );
};

const column: React.CSSProperties = { position: "absolute", left: PANEL, width: WIDTH, top: AREA, bottom: AREA, display: "flex", flexDirection: "column", gap: 36 };

const Puzzle: React.FC<{ chapter: Chapter; t: number }> = ({ chapter, t }) => {
  const index = Math.max(0, chapter.scenes.findLastIndex((s) => t >= s.start));
  const scene = chapter.scenes[index];
  const local = t - scene.start;
  const data = { flip: chapter.flip, start: chapter.startPieces, scenes: chapter.scenes };
  const thinking = t >= chapter.countdownAt && t < chapter.countdownAt + chapter.think;
  const last = chapter.scenes[chapter.scenes.length - 1];
  const solvedAt = last.start + 0.6;
  const solved = t >= solvedAt;
  return (
    <>
      <Board data={data} scene={scene} t={t} local={local} left={AREA} top={AREA} />
      <div style={column}>
        <div>
          <div style={{ font: "700 34px Montserrat", color: C.gold, letterSpacing: 4 }}>
            PUZZLE {chapter.number} OF {chapter.total}
          </div>
          <div style={{ font: "900 96px/1.1 Montserrat", color: C.ivory }}>Rated {chapter.rating}</div>
          <div style={{ font: "700 40px Montserrat", color: C.muted }}>
            {chapter.hero} to move. Mate in {chapter.mateIn}.{solved ? ` ${chapter.motif}.` : ""}
          </div>
        </div>
        <div style={{ height: 380 }}>
          {thinking ? <Countdown run={t - chapter.countdownAt} think={chapter.think} /> : <Captions line={scene} local={local} />}
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 16, minHeight: 84 }}>
          {chapter.moves
            .filter((m) => t >= m.at)
            .map((m, i) => (
              <div key={i} style={{ padding: "16px 28px", borderRadius: 40, background: C.walnut, color: C.ivory, font: "700 44px Montserrat", scale: String(pop(t - m.at, 12)) }}>
                {m.san}
              </div>
            ))}
        </div>
        <div style={{ marginTop: "auto" }}>
          <Climb done={solved ? chapter.number : chapter.number - 1} total={chapter.total} since={solved ? t - solvedAt : 9} />
        </div>
      </div>
    </>
  );
};

const Intro: React.FC<{ data: LongData; t: number }> = ({ data, t }) => {
  const final = data.chapters[data.chapters.length - 1];
  const pieces = final.scenes[0].plies[0].pieces;
  const still: Scene = { ...final.scenes[1], plies: [], badge: null, arrows: [] };
  const line = data.intro.findLast((l) => t >= l.start) ?? data.intro[0];
  return (
    <>
      <Board data={{ flip: final.flip, start: pieces, scenes: [still] }} scene={still} t={t} local={t} left={AREA} top={AREA} />
      <div style={column}>
        <div style={{ font: "900 118px/1.02 Montserrat", color: C.gold, marginTop: 40 }}>
          {data.chapters.length} CHECKMATE PUZZLES
        </div>
        <div style={{ font: "700 40px Montserrat", color: C.muted }}>This board is the last one. Rated {data.finalRating}.</div>
        <div style={{ height: 300 }}>
          <Captions line={line} local={t - line.start} />
        </div>
        <div style={{ marginTop: "auto" }}>
          <Climb done={0} total={data.chapters.length} since={9} />
        </div>
      </div>
    </>
  );
};

const Outro: React.FC<{ data: LongData; t: number }> = ({ data, t }) => {
  const line = data.outro.findLast((l) => t >= l.start) ?? data.outro[0];
  return (
    <AbsoluteFill style={{ background: C.gold, color: C.night, alignItems: "center", justifyContent: "center", gap: 54, translate: `0 ${(1 - pop(t, 15)) * 1080}px` }}>
      <Img src={staticFile("brand/pawn.svg")} style={{ width: 240, height: 270 }} />
      <div style={{ font: "900 104px Montserrat" }}>How far did you get?</div>
      <div style={{ width: 1400, textAlign: "center", font: "700 44px/1.4 Montserrat", minHeight: 130 }}>
        {(line.chunks.find((c) => t - line.start < c.end) ?? line.chunks[line.chunks.length - 1]).tokens.map((w) => w.disp).join(" ")}
      </div>
      <div style={{ padding: "30px 70px", borderRadius: 80, background: C.night, color: C.ivory, font: "900 56px Montserrat" }}>{data.site}</div>
    </AbsoluteFill>
  );
};

export const Long: React.FC<LongProps> = ({ data }) => {
  useFonts();
  const frame = useCurrentFrame();
  if (!data) return null;
  const t = frame / LONG_FPS;
  const chapter = data.chapters.findLast((c) => t >= c.start);
  return (
    <AbsoluteFill style={{ background: `radial-gradient(ellipse at 30% 50%, #2b1a10 0%, #17100b 55%, ${C.night} 100%)`, fontFamily: "Montserrat" }}>
      <Html5Audio src={staticFile("long.wav")} />
      <div style={{ position: "absolute", top: 0, left: 0, height: 8, width: `${(t / data.duration) * 100}%`, background: C.gold }} />
      {t >= data.outroAt ? <Outro data={data} t={t - data.outroAt} /> : chapter ? <Puzzle chapter={chapter} t={t - chapter.start} /> : <Intro data={data} t={t} />}
    </AbsoluteFill>
  );
};

/** 1280x720 thumbnail: the hardest position and the question. */
export const Thumb: React.FC<LongProps> = ({ data }) => {
  useFonts();
  if (!data) return null;
  const final = data.chapters[data.chapters.length - 1];
  const pieces = final.scenes[0].plies[0].pieces;
  const still: Scene = { ...final.scenes[1], plies: [], badge: null, arrows: [] };
  return (
    <AbsoluteFill style={{ background: C.gold }}>
      <div style={{ position: "absolute", left: 30, top: 24, width: BOARD, height: BOARD, transform: "scale(0.7)", transformOrigin: "0 0" }}>
        <Board data={{ flip: final.flip, start: pieces, scenes: [still] }} scene={still} t={9} local={9} left={0} top={0} />
      </div>
      <div style={{ position: "absolute", left: 745, width: 500, top: 60, color: C.night, font: "900 112px/1.02 Montserrat" }}>
        CAN YOU SOLVE #{data.chapters.length}?
      </div>
      <Img src={staticFile("brand/pawn.svg")} style={{ position: "absolute", left: 770, bottom: 44, width: 170, height: 190 }} />
      <div style={{ position: "absolute", left: 960, bottom: 70, font: "900 54px/1.15 Montserrat", color: C.night }}>
        Rated
        <br />
        {data.finalRating}
      </div>
    </AbsoluteFill>
  );
};
