"""Pick the weekly workbook's puzzles from the Lichess puzzle database (CC0) into puzzles/workbook.json.

  tools/venv/Scripts/python.exe build_workbook_bank.py data/lichess/lichess_db_puzzle.csv.zst

Run by hand, only when a fresh bank is wanted. Needs the `zstandard` package.
"""
import csv
import io
import json
import random
import sys
from pathlib import Path

import chess
import zstandard

ROOT = Path(__file__).resolve().parent
THEMES = ("fork", "backRankMate", "pin", "discoveredAttack", "skewer", "smotheredMate", "deflection",
          "trappedPiece", "attraction", "doubleCheck", "capturingDefender", "promotion")
LEVELS = {1: (600, 1099), 2: (1100, 1499), 3: (1500, 1999)}
KEEP = 90  # per theme and level: 24 puzzles an issue, so a theme lasts ten visits


def playable(fen: str, moves: list[str]) -> bool:
    board = chess.Board(fen)
    for u in moves:
        move = chess.Move.from_uci(u)
        if move not in board.legal_moves:
            return False
        board.push(move)
    return True


def main(src: Path) -> None:
    random.seed(23)
    pool: dict[tuple[str, int], list] = {(t, lv): [] for t in THEMES for lv in LEVELS}
    with open(src, "rb") as fh:
        rows = csv.DictReader(io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(fh), "utf-8"))
        for r in rows:
            rating = int(r["Rating"])
            level = next((lv for lv, (low, high) in LEVELS.items() if low <= rating <= high), None)
            if level is None or int(r["Popularity"]) < 90 or int(r["NbPlays"]) < 1000:
                continue
            moves = r["Moves"].split()
            if len(moves) > 8:  # more than four moves to find does not fit on paper
                continue
            for theme in set(r["Themes"].split()) & set(THEMES):
                pool[theme, level].append((int(r["NbPlays"]), r["PuzzleId"], r["FEN"], moves, rating))

    bank = []
    for (theme, level), found in pool.items():
        found.sort(reverse=True)
        top = [x for x in found[:KEEP * 4] if playable(x[2], x[3])]
        picked = random.sample(top, min(KEEP, len(top)))
        bank += [{"id": i, "theme": theme, "level": level, "rating": rating, "fen": fen, "moves": moves}
                 for _, i, fen, moves, rating in picked]
        print(f"{theme:18} level {level}: {len(found):6} candidates, {len(picked)} kept")
    out = ROOT / "puzzles" / "workbook.json"
    out.write_text("[\n" + ",\n".join(json.dumps(p) for p in bank) + "\n]\n", encoding="utf-8")
    print(f"{len(bank)} puzzles -> {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
