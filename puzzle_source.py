"""Real puzzles from the Lichess database (CC0, see build_puzzle_bank.py) as TACTICAL_PUZZLE episodes.

The position, the solution and the rating come from Lichess, so nothing about the puzzle is invented.
Gemini only writes the narration; template_narration() is used when it is unavailable.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

import chess

ROOT = Path(__file__).resolve().parent
BANK = ROOT / "puzzles" / "lichess.json"
MOTIF_NAMES = {
    "smotheredMate": "Smothered Mate", "anastasiaMate": "Anastasia's Mate", "arabianMate": "Arabian Mate",
    "bodenMate": "Boden's Mate", "doubleBishopMate": "Two Bishops Mate", "dovetailMate": "Dovetail Mate",
    "hookMate": "Hook Mate", "backRankMate": "Back-Rank Mate", "attraction": "King Lure",
    "deflection": "Deflection", "clearance": "Clearance", "interference": "Interference", "sacrifice": "Sacrifice",
}
PIECES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook",
          chess.QUEEN: "queen", chess.KING: "king"}


def used_ids(episodes_dir: Path) -> list[str]:
    """Lichess ids already published, oldest first (file names start with the date)."""
    ids = []
    for p in sorted(episodes_dir.glob("*.json")):
        try:
            ep = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if ep.get("lichess_id"):
            ids.append(ep["lichess_id"])
    return ids


def pick_puzzle(episodes_dir: Path, skip: set[str] = frozenset()) -> dict | None:
    bank = json.loads(BANK.read_text(encoding="utf-8"))
    used = used_ids(episodes_dir)
    motif_of = {p["id"]: p["motif"] for p in bank}
    recent = {motif_of.get(i) for i in used[-4:]}
    fresh = [p for p in bank if p["id"] not in used and p["id"] not in skip]
    return random.choice([p for p in fresh if p["motif"] not in recent] or fresh or [None])


def build_episode(p: dict) -> dict:
    board = chess.Board(p["fen"])
    hero = "black" if board.turn == chess.WHITE else "white"
    mate_in = len(p["moves"]) // 2
    steps = [{"uci": p["moves"][0]}, {"is_puzzle_prompt": True}, {"uci": p["moves"][1], "badge": "!!"}]
    rest = p["moves"][2:]
    # a forced reply and the next strike belong to one sentence; the mate gets its own
    for i in range(0, len(rest) - 2, 2):
        steps.append({"fast_chain": rest[i:i + 2]})
    steps += [{"uci": rest[-2]}, {"uci": rest[-1]}]
    name = MOTIF_NAMES[p["motif"]]
    return {"format": "TACTICAL_PUZZLE", "title": f"{name}: Mate in {mate_in} (Lichess #{p['id']})",
            "hero_side": hero, "initial_fen": p["fen"], "header_title": f"Mate in {mate_in}",
            "header_tag": f"Rated {p['rating']}", "header_subtitle": f"{hero.capitalize()} to move",
            "motif_name": name.upper(), "lichess_id": p["id"], "lichess_rating": p["rating"],
            "source": f"https://lichess.org/training/{p['id']}", "steps": steps}


def _move_words(board: chess.Board, mv: chess.Move) -> str:
    piece, sq = PIECES[board.piece_type_at(mv.from_square)], chess.square_name(mv.to_square)
    return f"{piece} takes {sq}" if board.is_capture(mv) else f"{piece} to {sq}"


def template_narration(ep: dict, hook_style: str = "challenge") -> dict:
    """Plain, always-correct narration built from the moves alone."""
    board = chess.Board(ep["initial_fen"])
    n = re.search(r"\d+", ep["header_title"]).group()
    hero = ep["hero_side"].capitalize()
    hooks = {"challenge": [f"Mate in {n}. Can you see it?", f"{hero} has mate in {n}. Find it."],
             "danger": ["That last move just lost the game.", "One careless move. Now it's forced mate."],
             "payoff": [f"This sacrifice forces mate in {n}.", "Give up a piece. Win the game."]}
    for i, st in enumerate(ep["steps"]):
        moves = [chess.Move.from_uci(u) for u in st.get("fast_chain") or ([st["uci"]] if st.get("uci") else [])]
        said = []
        forced = board.legal_moves.count() == 1
        for mv in moves:
            said.append(_move_words(board, mv))
            board.push(mv)
        if i == 0:
            st["narration"] = random.choice(hooks.get(hook_style, hooks["challenge"]))
        elif st.get("is_puzzle_prompt"):
            st["narration"] = f"{hero} to move. You have two seconds."
        elif board.is_checkmate():
            st["narration"] = f"{said[-1].capitalize()}, and that is checkmate. Did you see it?"
        elif st.get("badge") == "!!":
            st["narration"] = f"{said[-1].capitalize()}! It looks crazy, but it works."
        elif len(said) == 2:
            st["narration"] = f"{said[0].capitalize()}{' is forced' if forced else ' does not help'}. Then {said[1]}."
        else:
            st["narration"] = f"{said[0].capitalize()}{' is the only move.' if forced else ', but nothing helps now.'}"
    ep["caption"] = (f"{hero} to move, mate in {n}. Did you find it before the clock ran out? ♟️\n\n"
                     f"This one is rated {ep['lichess_rating']} on Lichess. Tell me your first move in the comments 👇\n\n"
                     "Follow @prim.echess for a new puzzle every day.\n\n#chess #chesspuzzle #checkmate #chesstactics #lichess")
    return ep
