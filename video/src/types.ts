export const FPS = 60;

export type Platform = "ig" | "yt";

export type Piece = { id: string; code: string; sq: number };

export type Ply = {
  at: number;
  from: number;
  to: number;
  san: string;
  capture: boolean;
  mate: boolean;
  checkSquare: number | null;
  pieces: Piece[];
};

export type Chunk = {
  start: number;
  end: number;
  tokens: { disp: string; offset: number }[];
};

export type Scene = {
  start: number;
  duration: number;
  plies: Ply[];
  chunks: Chunk[];
  badge: string | null;
  label: string;
  evalFrac: number | null;
  arrows: [number, number][];
  intro: boolean;
  countdown: number | null;
  coldOpen: { pieces: Piece[]; checkSquare: number | null; to: number | null } | null;
};

export type Player = { name: string; avatar: string | null };

export type Episode = {
  players: { white: Player; black: Player } | null;
  duration: number;
  flip: boolean;
  puzzle: boolean;
  title: string;
  tag: string;
  count: number;
  followAt: number;
  cardAt: number | null;
  workbook: string | null;
  start: Piece[];
  scenes: Scene[];
};

export type ReelProps = { data: Episode | null; platform: Platform };
