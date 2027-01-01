export const FPS = 60;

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
  accent: [number, number, number];
  badge: string | null;
  label: string;
  evalFrac: number | null;
  arrows: [number, number, [number, number, number]][];
  coldOpen: { pieces: Piece[]; checkSquare: number | null; to: number | null } | null;
};

export type Episode = {
  duration: number;
  flip: boolean;
  title: string;
  kicker: string;
  start: Piece[];
  scenes: Scene[];
};

export type ReelProps = { data: Episode | null };
