"""Pick video-friendly puzzles from the Lichess puzzle database (CC0) into puzzles/lichess.json.

  tools/venv/Scripts/python.exe build_puzzle_bank.py data/lichess/lichess_db_puzzle.csv.zst

Run by hand, only when a fresh bank is wanted. Needs the `zstandard` package.
"""
import csv
import io
import json
import random
import sys
from pathlib import Path

import chess

import check_mistakes
import zstandard

ROOT = Path(__file__).resolve().parent
MOTIFS = ("smotheredMate", "anastasiaMate", "arabianMate", "bodenMate", "doubleBishopMate", "dovetailMate",
          "hookMate", "backRankMate", "attraction", "deflection", "clearance", "interference", "sacrifice",
          "doubleCheck", "discoveredAttack", "exposedKing", "kingsideAttack", "attackingF2F7", "promotion")
PER_MOTIF = 60


def main(src: Path) -> None:
    random.seed(7)
    pool: dict[str, list[dict]] = {m: [] for m in MOTIFS}
    easy: list[dict] = []
    with open(src, "rb") as fh:
        rows = csv.DictReader(io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(fh), encoding="utf-8"))
        for r in rows:
            themes = r["Themes"].split()
            if int(r["Popularity"]) < 93 or int(r["NbPlays"]) < 3000:
                continue
            rating, moves = int(r["Rating"]), r["Moves"].split()
            item = {"id": r["PuzzleId"], "fen": r["FEN"], "moves": moves, "rating": rating,
                    "plays": int(r["NbPlays"]), "themes": themes}
            if "mateIn2" in themes and 600 <= rating <= 1400 and len(moves) == 4:
                easy.append(item)
            # videos: a forced mate in 2-3 that starts with a sacrifice
            if not ({"mateIn2", "mateIn3"} & set(themes)) or "sacrifice" not in themes or not 1000 <= rating <= 2100:
                continue
            motif = next(m for m in MOTIFS if m in themes)
            pool[motif].append(dict(item, motif=motif))

    def playable(p: dict) -> bool:
        b = chess.Board(p["fen"])
        for u in p["moves"]:
            mv = chess.Move.from_uci(u)
            if mv not in b.legal_moves:
                return False
            b.push(mv)
        return b.is_checkmate()

    bank = []
    for motif, items in pool.items():
        items.sort(key=lambda p: -p["plays"])
        picked = [p for p in items[:PER_MOTIF * 3] if playable(p)]
        random.shuffle(picked)
        bank += picked[:PER_MOTIF]
        print(f"{motif:18} {len(items):6} candidates, {len(picked[:PER_MOTIF])} kept")
    random.shuffle(bank)
    out = ROOT / "puzzles" / "lichess.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text("[\n" + ",\n".join(json.dumps(p) for p in bank) + "\n]\n", encoding="utf-8")
    print(f"{len(bank)} puzzles -> {out}")

    # visitors start with easy ones and the level rises slowly
    easy.sort(key=lambda p: -p["plays"])
    site = []
    for low in range(600, 1400, 100):
        band = [p for p in easy if low <= p["rating"] < low + 100][:60]
        site += random.sample(band, min(15, len(band)))
    site = sorted(filter(playable, site), key=lambda p: p["rating"] + random.randint(-60, 60))
    site_out = ROOT / "puzzles" / "site.json"
    site_out.write_text(json.dumps([{k: p[k] for k in ("id", "fen", "moves", "rating")} for p in site]), encoding="utf-8")
    print(f"{len(site)} puzzles -> {site_out}")
    check_mistakes.main()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
