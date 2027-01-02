"""Was the side that makes the "mistake" already lost before making it?

A video must not call a move "the losing move" when every move lost. Opening traps where the game was
already decided are removed (they teach how to punish that one move); puzzles and master finishes
stay and get `"lost": true`, so the script words them differently. Both bank builders run this last.
"""
from __future__ import annotations

import json
import multiprocessing
from pathlib import Path

import chess
import chess.engine

from generate_episode import find_stockfish

ROOT = Path(__file__).resolve().parent
LOST_CP = -300  # three pawns down for the side about to move
_engine = None


def _open() -> None:
    global _engine
    _engine = chess.engine.SimpleEngine.popen_uci(find_stockfish())


def _lost(item: dict) -> bool:
    board = chess.Board(item["fen"]) if "fen" in item else chess.Board()
    for u in item.get("pre") or item.get("lead") or []:
        board.push_uci(u)
    score = _engine.analyse(board, chess.engine.Limit(depth=15))["score"].pov(board.turn)
    return score.score(mate_score=100_000) <= LOST_CP


def main() -> None:
    names = ("lichess.json", "openings.json", "masters.json")
    banks = {n: json.loads((ROOT / "puzzles" / n).read_text(encoding="utf-8")) for n in names}
    jobs = [item for bank in banks.values() for item in bank]
    pool = multiprocessing.Pool(5, initializer=_open)
    try:
        verdicts = iter(pool.map(_lost, jobs, chunksize=4))
    finally:
        pool.terminate()  # the engines would keep a normal shutdown waiting
    for name, bank in banks.items():
        kept, lost = [], 0
        for item in bank:
            item.pop("lost", None)
            if next(verdicts):
                lost += 1
                if name == "openings.json":
                    continue
                item["lost"] = True
            kept.append(item)
        (ROOT / "puzzles" / name).write_text(
            "[\n" + ",\n".join(json.dumps(i, ensure_ascii=False) for i in kept) + "\n]\n", encoding="utf-8")
        print(f"{name}: {lost} of {len(bank)} already lost, {len(kept)} kept")


if __name__ == "__main__":
    main()
