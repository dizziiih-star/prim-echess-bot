"""The weekly Prime Chess workbook: one tactical theme, 24 puzzles in three levels, two worked
examples, one opening trap and every answer explained.

Positions come from real Lichess games (CC0) in puzzles/workbook.json and puzzles/openings.json.
Every sentence about a position is computed with python-chess, every puzzle is re-checked with
Stockfish, and the page text about each theme is written by hand. No model writes anything, so the
weekly run cannot fail on an AI service and cannot invent a move.
"""
from __future__ import annotations

import html
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import chess
import chess.engine
import chess.svg

from explain import NAMES, VALUE, _offered, _safe_queen_squares, escape_squares

ROOT = Path(__file__).resolve().parent
FONTS = (ROOT / "assets" / "fonts").resolve().as_uri()
PAWN_LOGO = (ROOT / "assets" / "brand" / "pawn.svg").resolve().as_uri()

PAPER, CARD, INK, MUTED, LINE = "#fffdf8", "#fff6e5", "#120c08", "#6d5337", "#ecdcbd"
GOLD, WALNUT, ACC, RED = "#ffc93c", "#2b1a10", "#94520f", "#c63a2b"

PER_LEVEL = {1: 6, 2: 12, 3: 6}
LEVEL_NAMES = {1: "Warm-up", 2: "Club level", 3: "Challenge"}
PUZZLES = sum(PER_LEVEL.values())

# rotation order; the name is the product title
THEMES = {
    "fork": {
        "name": "Forks",
        "what": "A fork is one move that attacks two things at once. Your opponent gets only one move, so one of the two is lost.",
        "look": ["Two pieces that nobody defends.", "A knight jump that gives check and hits something else.",
                 "Two pieces on the same rank with one square between them: a pawn may fork them."],
        "habit": "Before you move, count which enemy pieces have no defender. Forks live there.",
    },
    "backRankMate": {
        "name": "Back-Rank Mates",
        "what": "A king behind its own unmoved pawns cannot step forward. One check along the first rank can then be mate.",
        "look": ["Three pawns in front of the king that have not moved.", "More attackers than defenders on the back rank.",
                 "A single defender that can be captured or dragged away."],
        "habit": "In your own games, give your king one square of air before it is needed.",
    },
    "pin": {
        "name": "Pins",
        "what": "A pinned piece cannot move, or should not, because something more valuable stands behind it.",
        "look": ["A piece lined up with its king or queen.", "A 'defender' that is pinned and so defends nothing.",
                 "A pinned piece that a pawn can attack."],
        "habit": "A pinned piece is a poor defender. Check what it seems to protect.",
    },
    "discoveredAttack": {
        "name": "Discovered Attacks",
        "what": "One piece steps aside and opens the line of another. The opponent must answer the threat behind, so the moving piece gets a free turn.",
        "look": ["Your rook, bishop or queen blocked by your own piece.", "A check hidden behind a piece that can move with a threat.",
                 "An enemy queen on the same line as one of your long-range pieces."],
        "habit": "Look through your own pieces: what would your bishops and rooks see if one man moved?",
    },
    "skewer": {
        "name": "Skewers",
        "what": "A skewer is a pin turned around: the more valuable piece stands in front, has to move, and leaves the one behind it.",
        "look": ["A king and a queen or rook on one line.", "A queen and rook on one diagonal.",
                 "A check along a long line in an open position."],
        "habit": "After trades open the board, check every line that runs through the enemy king.",
    },
    "smotheredMate": {
        "name": "Smothered Mates",
        "what": "A knight gives mate to a king that is boxed in by its own pieces. Nothing can block a knight.",
        "look": ["A king in the corner with pieces around it.", "A knight that can reach f7, h6, f2 or h3 with check.",
                 "A queen sacrifice that forces a rook to fill the last square."],
        "habit": "A king with no empty neighbour square is in danger from a single knight check.",
    },
    "deflection": {
        "name": "Deflection",
        "what": "Deflection drags a defender away from the square or piece it is guarding.",
        "look": ["One piece that has two jobs.", "A mate or a capture that only one defender prevents.",
                 "A check or capture that the defender is forced to answer."],
        "habit": "Ask of every defender: what happens if it is forced to leave?",
    },
    "trappedPiece": {
        "name": "Trapped Pieces",
        "what": "A trapped piece has no safe square. Attack it once and it is gone.",
        "look": ["A bishop that grabbed a pawn on the edge.", "A queen deep in your half with few ways back.",
                 "A knight on the rim with its squares covered by pawns."],
        "habit": "Before sending a piece far from home, count its ways back.",
    },
    "attraction": {
        "name": "Attraction",
        "what": "Attraction lures a piece, often the king, onto the one square where your next blow works.",
        "look": ["A check that can only be answered by capturing.", "A square from which the king would be forked.",
                 "A sacrifice next to the enemy king."],
        "habit": "First ask where you would like the enemy king to stand. Then ask what would make it go there.",
    },
    "doubleCheck": {
        "name": "Double Check",
        "what": "In a double check two pieces give check at once. Capturing or blocking is not enough: the king has to move.",
        "look": ["A piece standing between your rook or bishop and the enemy king.", "A jump from that piece that also gives check.",
                 "A king with few squares."],
        "habit": "Whenever you have a discovered check, look first for a square where the moving piece checks too.",
    },
    "capturingDefender": {
        "name": "Removing the Defender",
        "what": "If one piece guards something important, capture or chase that piece first.",
        "look": ["A piece that is attacked once and defended once.", "A mate square guarded by a single knight or bishop.",
                 "An exchange that looks equal but leaves something hanging."],
        "habit": "When a capture is not quite possible, look at who is stopping it.",
    },
    "promotion": {
        "name": "Promotion",
        "what": "A pawn that reaches the last rank becomes a new piece. Stopping it often costs more than it is worth.",
        "look": ["A passed pawn two squares from the end.", "A defender that can be pushed away from the queening square.",
                 "A knight promotion when a queen would not give check."],
        "habit": "Every pawn can become a queen. Count the moves before your opponent does.",
    },
}


# ------------------------------------------------------------------ engine
def find_stockfish() -> str:
    for path in (shutil.which("stockfish"), "/usr/games/stockfish", "/usr/bin/stockfish", str(ROOT / "bin" / "stockfish.exe")):
        if path and Path(path).exists():
            return path
    raise SystemExit("Stockfish not found")


def verify(puzzle: dict, engine: chess.engine.SimpleEngine, depth: int) -> bool:
    """The printed answer must be the one clearly best move: a reader may not find a second good one."""
    board = chess.Board(puzzle["fen"])
    board.push_uci(puzzle["moves"][0])
    solution = [chess.Move.from_uci(u) for u in puzzle["moves"][1:]]
    top = engine.analyse(board, chess.engine.Limit(depth=depth), multipv=2)
    if top[0]["pv"][0] != solution[0]:
        return False
    best = top[0]["score"].pov(board.turn)
    second = top[1]["score"].pov(board.turn) if len(top) > 1 else None
    end = board.copy()
    for move in solution:
        end.push(move)
    if end.is_checkmate():
        return best.is_mate() and best.mate() > 0 and (second is None or not (second.is_mate() and 0 < second.mate() <= best.mate()))
    score = best.score(mate_score=100_000)
    if score < 150 or (second is not None and score - second.score(mate_score=100_000) < 100):
        return False
    # and the advantage must still be there when the printed line ends
    after = engine.analyse(end, chess.engine.Limit(depth=depth))["score"].pov(board.turn)
    return after.score(mate_score=100_000) >= 150


def load(name: str) -> list[dict]:
    return json.loads((ROOT / "puzzles" / name).read_text(encoding="utf-8"))


def choose(theme: str, used: set[str], engine: chess.engine.SimpleEngine, rng: random.Random,
           depth: int) -> tuple[dict[int, list[dict]], list[dict]]:
    """({level: puzzles, easiest first}, two more easy ones as worked examples). Unused puzzles first."""
    bank = [p for p in load("workbook.json") if p["theme"] == theme]
    chosen, taken = {}, set()
    for level, want in {**PER_LEVEL, 0: 2}.items():  # level 0 = the worked examples
        pool = [p for p in bank if p["level"] == (level or 1) and p["id"] not in taken]
        rng.shuffle(pool)
        pool.sort(key=lambda p: p["id"] in used)
        picked = []
        for p in pool:
            if len(picked) == want:
                break
            if verify(p, engine, depth):
                picked.append(p)
                taken.add(p["id"])
        if len(picked) < want:
            raise SystemExit(f"Only {len(picked)} sound {theme} puzzles at level {level}, need {want}")
        chosen[level] = sorted(picked, key=lambda p: p["rating"])
    return {lv: chosen[lv] for lv in PER_LEVEL}, chosen[0]


# ------------------------------------------------------------------ words, computed from the board
def piece_at(board: chess.Board, sq: int) -> str:
    return f"the {NAMES[board.piece_type_at(sq)]} on {chess.square_name(sq)}"


def join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def squares(sqs: list[int]) -> str:
    return join([chess.square_name(s) for s in sorted(sqs)])


def cap(text: str) -> str:
    return text[0].upper() + text[1:]


def _attacked_pieces(board: chess.Board, sq: int) -> list[int]:
    """Enemy pieces worth a knight or more (king included) that the piece on sq attacks."""
    return [t for t in board.attacks(sq)
            if board.color_at(t) == (not board.color_at(sq)) and board.piece_type_at(t) != chess.PAWN]


def _behind(board: chess.Board, checker: int, king: int) -> int | None:
    """The first piece of the king's side on the checking line beyond the king."""
    df = (chess.square_file(king) > chess.square_file(checker)) - (chess.square_file(king) < chess.square_file(checker))
    dr = (chess.square_rank(king) > chess.square_rank(checker)) - (chess.square_rank(king) < chess.square_rank(checker))
    f, r = chess.square_file(king) + df, chess.square_rank(king) + dr
    while 0 <= f < 8 and 0 <= r < 8:
        sq = chess.square(f, r)
        if board.piece_at(sq):
            return sq if board.color_at(sq) == board.color_at(king) else None
        f, r = f + df, r + dr
    return None


def key_sentence(before: chess.Board, solution: list[chess.Move], theme: str) -> str:
    """What the first move does."""
    move = solution[0]
    after = before.copy(stack=False)
    after.push(move)
    hero, enemy = before.turn, not before.turn
    mover = NAMES[before.piece_type_at(move.from_square)]
    king = after.king(enemy)
    replies = list(after.legal_moves)
    forced = f" {after.san(replies[0])} is the only reply." if len(replies) == 1 else ""

    if len(after.checkers()) == 2:
        return "Double check: two pieces attack the king at once, so it has to move." + forced
    if after.is_check() and move.to_square not in after.checkers():
        return f"The {mover} steps aside and uncovers a check from {piece_at(after, next(iter(after.checkers())))}." + forced
    # a long-range piece behind the mover now sees something valuable
    for slider in after.pieces(chess.BISHOP, hero) | after.pieces(chess.ROOK, hero) | after.pieces(chess.QUEEN, hero):
        if slider == move.to_square:
            continue
        opened = [t for t in _attacked_pieces(after, slider)
                  if t not in before.attacks(slider) and after.piece_type_at(t) in (chess.ROOK, chess.QUEEN)]
        if opened:
            with_check = " with check" if after.is_check() else ""
            return (f"The {mover} moves away{with_check} and opens the line from {piece_at(after, slider)} "
                    f"to {piece_at(after, opened[0])}.") + forced
    later = {m.to_square for m in solution[2::2]}
    if after.is_check() and after.piece_type_at(move.to_square) in (chess.BISHOP, chess.ROOK, chess.QUEEN):
        back = _behind(after, move.to_square, king)
        if back is not None and back in later:
            return f"Skewer: the king has to get out of the way, and {piece_at(after, back)} behind it falls." + forced
    hit = _attacked_pieces(after, move.to_square)
    worth = [t for t in hit if after.piece_type_at(t) == chess.KING or not after.attackers(enemy, t)
             or VALUE[after.piece_type_at(t)] > VALUE[after.piece_type_at(move.to_square)]]
    if len(worth) >= 2:
        worth.sort(key=lambda t: -VALUE[after.piece_type_at(t)])
        return f"Fork: {piece_at(after, move.to_square)} hits {piece_at(after, worth[0])} and {piece_at(after, worth[1])} at once." + forced
    for sq, piece in after.piece_map().items():
        if piece.color == enemy and piece.piece_type != chess.PAWN and after.is_pinned(enemy, sq) \
                and not before.is_pinned(enemy, sq) and move.to_square in after.pin(enemy, sq):
            # a pinned piece may still take the pinner, so claim only that it cannot leave the line
            return f"Pin: {piece_at(after, sq)} can no longer leave the line to its king." + forced
    if _offered(before, move):
        if after.is_check() and forced:
            return f"A sacrifice with check: {after.san(replies[0])} is the only reply."
        return f"A sacrifice: the {mover} can be captured, and capturing it does not help."
    victim = before.piece_type_at(move.to_square)
    if victim:
        gone = move.to_square
        guarded = next((m.to_square for m in solution[2::2]
                        if m.to_square != gone and gone in before.attackers(enemy, m.to_square)), None)
        if guarded is not None:
            return f"Take the defender first: the {NAMES[victim]} on {chess.square_name(gone)} was guarding {chess.square_name(guarded)}." + forced
    for queen in after.pieces(chess.QUEEN, enemy):
        if not after.is_check() and after.attackers(hero, queen) and _safe_queen_squares(after, queen) == 0 \
                and any(after.piece_type_at(a) != chess.QUEEN for a in after.attackers(hero, queen)):
            return "The queen is attacked and has no safe square left."
    if not after.is_check():
        again = after.copy(stack=False)
        again.push(chess.Move.null())
        for m in again.legal_moves:
            test = again.copy(stack=False)
            test.push(m)
            if test.is_checkmate():
                return f"Quiet move with a big threat: {again.san(m)} comes next."
    if after.is_check():
        return f"Start with a check from the {NAMES[after.piece_type_at(move.to_square)]} on {chess.square_name(move.to_square)}." + forced
    if hit:
        return f"It attacks {join([piece_at(after, t) for t in hit[:2]])}."
    return ""


def mate_sentence(final: chess.Board) -> str:
    checkers = list(final.checkers())
    blocked, covered = escape_squares(final)
    head = f"Checkmate: {join([piece_at(final, c) for c in checkers])} {'gives' if len(checkers) == 1 else 'give'} check"
    parts = []
    for c in checkers:
        if c in covered and covered[c]:
            parts.append(f"{piece_at(final, covered[c][0])} protects the {NAMES[final.piece_type_at(c)]}")
    own = [sq for sq, by in covered.items() if sq not in checkers and set(by) & set(checkers)]
    if own:
        parts.append(f"{'it also covers' if len(checkers) == 1 else 'they also cover'} {squares(own)}")
    if blocked:
        parts.append(f"the king's own pieces block {squares(blocked)}")
    guards: dict[int, list[int]] = {}
    for sq, by in covered.items():
        if sq not in checkers and by and not set(by) & set(checkers):
            guards.setdefault(min(by, key=lambda g: VALUE[final.piece_type_at(g)]), []).append(sq)
    for guard, sqs in list(guards.items())[:2]:
        parts.append(f"{piece_at(final, guard)} covers {squares(sqs)}")
    return head + (", " + join(parts) if parts else " and there is nowhere to go") + "."


def _count(types: list[int]) -> str:
    words = []
    for t in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT, chess.PAWN):
        n = types.count(t)
        if n:
            words.append(f"a {NAMES[t]}" if n == 1 else f"{['two', 'three', 'four', 'five', 'six', 'seven', 'eight'][n - 2]} {NAMES[t]}s")
    return join(words)


def _balance(board: chess.Board, side: chess.Color) -> dict[int, int]:
    return {t: len(board.pieces(t, side)) - len(board.pieces(t, not side))
            for t in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT, chess.PAWN)}


def _change(before: chess.Board, end: chess.Board) -> tuple[list[int], list[int]]:
    """(piece types the side to move at `before` has gained on balance, types it has given)."""
    a, b = _balance(before, before.turn), _balance(end, before.turn)
    return ([t for t in a for _ in range(b[t] - a[t])], [t for t in a for _ in range(a[t] - b[t])])


def _settle(end: chess.Board, engine: chess.engine.SimpleEngine, depth: int) -> tuple[chess.Board, list[chess.Move]]:
    """Follow the engine's own continuation while captures or promotions are still coming."""
    board, extra = end.copy(), []
    pv = [] if end.is_game_over() else engine.analyse(end, chess.engine.Limit(depth=depth)).get("pv", [])[:10]
    for i, move in enumerate(pv):
        ahead, busy = board.copy(), False
        for m in pv[i:i + 3]:
            busy = busy or ahead.is_capture(m) or m.promotion is not None
            ahead.push(m)
        if not busy:
            break
        board.push(move)
        extra.append(move)
    return board, extra


def _worth(change: tuple[list[int], list[int]]) -> int:
    return sum(VALUE[t] for t in change[0]) - sum(VALUE[t] for t in change[1])


def material_sentence(before: chess.Board, solution: list[chess.Move], engine: chess.engine.SimpleEngine) -> str:
    """What the line wins. A count is printed only when a much deeper calculation does not shrink it."""
    end = before.copy()
    for move in solution:
        end.push(move)
    # the printed line, plus the recapture that obviously follows it
    board, extra = end.copy(), []
    last = solution[-1].to_square
    if not end.is_game_over():
        reply = engine.analyse(end, chess.engine.Limit(depth=16))["pv"][0]
        if reply.to_square == last and end.is_capture(reply):
            board.push(reply)
            extra.append(reply)
    won, lost = _change(before, board)
    if any(m.promotion for m in solution[::2]) and chess.PAWN in lost:
        return "Your pawn becomes a new piece, and that decides the game."
    if _worth((won, lost)) <= 0 or _worth(_change(before, _settle(end, engine, 20)[0])) < _worth((won, lost)):
        return "After these moves your position is winning."
    text = f"you win {_count(won)}" + (f" for {_count(lost)}" if lost else "") + "."
    return f"After {end.variation_san(extra)} {text}" if extra else cap(text)


def solve(puzzle: dict, engine: chess.engine.SimpleEngine) -> dict:
    """Everything the book prints about one puzzle."""
    board = chess.Board(puzzle["fen"])
    setup = chess.Move.from_uci(puzzle["moves"][0])
    board.push(setup)
    solution = [chess.Move.from_uci(u) for u in puzzle["moves"][1:]]
    final = board.copy()
    for move in solution:
        final.push(move)
    # a mate in one needs only the mate explained
    key = "" if len(solution) == 1 and final.is_checkmate() else key_sentence(board, solution, puzzle["theme"])
    end = mate_sentence(final) if final.is_checkmate() else material_sentence(board, solution, engine)
    return {**puzzle, "board": board, "setup": setup, "solution": solution,
            "line": board.variation_san(solution), "why": " ".join(x for x in (key, end) if x),
            "side": "White" if board.turn else "Black"}


def trap(used: set[str], engine: chess.engine.SimpleEngine, rng: random.Random) -> dict:
    """A short opening trap that ends in mate, with the sound moves the victim had instead."""
    pool = [t for t in load("openings.json") if t["kind"] == "mate" and 6 <= len(t["pre"]) <= 14
            and len(t["moves"]) in (4, 6) and len(t["pre"]) + len(t["moves"]) <= 20]
    rng.shuffle(pool)
    pool.sort(key=lambda t: t["id"] in used)
    for item in pool:
        board = chess.Board()
        for u in item["pre"]:
            board.push_uci(u)
        top = engine.analyse(board, chess.engine.Limit(depth=16), multipv=3)
        sound = [board.san(i["pv"][0]) for i in top
                 if i["score"].pov(board.turn).score(mate_score=100_000) >= -80 and i["pv"][0].uci() != item["moves"][0]]
        if not sound:
            continue
        before = board.copy()
        mistake = chess.Move.from_uci(item["moves"][0])
        name = re.split(r"[:,]", item["opening"])[0]
        return {"id": item["id"], "name": name, "opening": item["opening"],
                "setup_line": chess.Board().variation_san([chess.Move.from_uci(u) for u in item["pre"]]),
                "before": before, "mistake": mistake, "mistake_san": before.san(mistake), "sound": sound[:2],
                "line": [chess.Move.from_uci(u) for u in item["moves"][1:]]}
    raise SystemExit("No opening trap with a sound alternative")


# ------------------------------------------------------------------ pages
def board_svg(board: chess.Board, flipped: bool, last: chess.Move | None = None, arrow: chess.Move | None = None,
              size: int = 320, coords: bool = True) -> str:
    return chess.svg.board(
        board, orientation=chess.BLACK if flipped else chess.WHITE, size=size, lastmove=last, coordinates=coords,
        arrows=[chess.svg.Arrow(arrow.from_square, arrow.to_square, color=RED + "cc")] if arrow else [],
        check=board.king(board.turn) if board.is_check() else None,
        colors={"square light": "#f6e4c2", "square dark": "#c39366", "square light lastmove": "#ffe08a",
                "square dark lastmove": "#e0b34a", "margin": WALNUT, "coord": "#fff4df"})


def esc(text: str) -> str:
    return html.escape(str(text))


def dot(side: str) -> str:
    return f'<i class="dot {"w" if side == "White" else "b"}"></i>'


CSS = f"""
@font-face {{ font-family:M; src:url('{FONTS}/Montserrat-SemiBold.ttf'); font-weight:400 600 }}
@font-face {{ font-family:M; src:url('{FONTS}/Montserrat-Bold.ttf'); font-weight:700 }}
@font-face {{ font-family:M; src:url('{FONTS}/Montserrat-Black.ttf'); font-weight:800 900 }}
@page {{ size:A4; margin:0 }}
* {{ box-sizing:border-box; margin:0; padding:0; -webkit-print-color-adjust:exact; print-color-adjust:exact }}
body {{ background:{PAPER}; color:{INK}; font-family:M,Arial,sans-serif; font-size:9.6pt; line-height:1.45 }}
.page {{ width:210mm; height:297mm; position:relative; overflow:hidden; padding:14mm 13mm 14mm; page-break-after:always; background:{PAPER} }}
.page:last-child {{ page-break-after:auto }}
svg {{ display:block; width:100%; height:100% }}
.top {{ display:flex; justify-content:space-between; align-items:flex-end; border-bottom:.8mm solid {INK}; padding-bottom:2.5mm; margin-bottom:5mm }}
.top h2 {{ font-weight:900; font-size:19pt; line-height:1.1 }}
.top span {{ font-weight:700; font-size:8pt; letter-spacing:.14em; text-transform:uppercase; color:{MUTED} }}
.foot {{ position:absolute; left:13mm; right:13mm; bottom:6mm; display:flex; justify-content:space-between; font-size:7.5pt; color:{MUTED} }}
.dot {{ display:inline-block; width:3.4mm; height:3.4mm; border-radius:50%; border:.5mm solid {INK}; margin-right:2mm; vertical-align:-.5mm }}
.dot.w {{ background:#fff }} .dot.b {{ background:{INK} }}
.num {{ display:inline-block; min-width:7mm; height:7mm; line-height:7mm; border-radius:4mm; background:{INK}; color:{GOLD}; text-align:center; font-weight:900; font-size:9pt; margin-right:2.5mm; padding:0 1.5mm }}

.cover {{ background:{GOLD}; padding:16mm 16mm 15mm; display:flex; flex-direction:column }}
.cover .brand {{ display:flex; align-items:center; gap:4mm; font-weight:900; font-size:17pt }}
.cover .brand img {{ width:13mm; height:15mm }}
.cover .issue {{ margin-top:13mm; font-weight:700; font-size:11pt; letter-spacing:.2em; text-transform:uppercase }}
.cover h1 {{ margin-top:3mm; font-weight:900; line-height:1.04; letter-spacing:-.02em }}
.cover .promise {{ margin-top:5mm; font-size:14pt; font-weight:700 }}
.cover .chips {{ margin-top:5mm; display:flex; gap:3mm }}
.cover .chips span {{ border:.5mm solid {INK}; border-radius:20mm; padding:1.4mm 4.5mm; font-weight:700; font-size:10pt }}
.cover .middle {{ flex:1; display:flex; align-items:center; justify-content:center }}
.cover .feature {{ width:128mm; height:128mm; box-shadow:4mm 4mm 0 rgba(18,12,8,.25) }}
.cover .ask {{ text-align:center; font-weight:900; font-size:13pt }}

.lead {{ font-size:12pt; font-weight:600; line-height:1.5; margin-bottom:5mm }}
.box {{ background:{CARD}; border:.3mm solid {LINE}; border-radius:3.5mm; padding:4.5mm 5mm; margin-bottom:5mm }}
.box h3 {{ font-weight:900; font-size:11pt; margin-bottom:2mm }}
.box ul {{ padding-left:5mm }} .box li {{ margin-bottom:1.4mm }}
.two {{ display:grid; grid-template-columns:1fr 1fr; gap:6mm }}
.example .pic {{ width:78mm; height:78mm; margin:0 auto 3mm }}
.line {{ font-weight:900; font-size:10.5pt; margin-bottom:1.2mm }}

.grid {{ display:grid; grid-template-columns:1fr 1fr; grid-template-rows:repeat(3,83.5mm); column-gap:8mm }}
.puzzle {{ display:flex; flex-direction:column; align-items:center; overflow:hidden }}
.puzzle .who {{ width:68mm; font-weight:700; font-size:9.5pt; margin-bottom:1.6mm; display:flex; align-items:center }}
.puzzle .pic {{ width:68mm; height:68mm; flex:none }}
.puzzle .write {{ width:68mm; border-bottom:.3mm solid {MUTED}; height:5.2mm; font-size:7pt; line-height:1; color:{MUTED}; padding-top:2mm }}

.answers {{ display:grid; grid-template-columns:1fr 1fr; grid-template-rows:repeat(4,61mm); column-gap:6mm; row-gap:2mm }}
.answer {{ display:grid; grid-template-columns:40mm 1fr; column-gap:3.2mm; align-content:start; overflow:hidden; border-top:.3mm solid {LINE}; padding-top:2.5mm }}
.answer .pic {{ width:40mm; height:40mm }}
.answer .line {{ font-size:9.2pt; line-height:1.35 }}
.answer p {{ font-size:8.5pt; line-height:1.42 }}
.answer .num {{ min-width:6mm; height:6mm; line-height:6mm; font-size:8pt; margin-bottom:1.5mm }}

.steps {{ display:grid; grid-template-columns:1fr 1fr; gap:5mm 8mm }}
.steps .pic {{ width:76mm; height:76mm; margin:1.6mm auto }}
.steps h3 {{ font-size:10.5pt; font-weight:900 }}
.steps p {{ font-size:9pt; padding:0 4mm }}

table.score {{ width:100%; border-collapse:collapse; margin-bottom:6mm }}
table.score th {{ text-align:left; font-size:8pt; letter-spacing:.12em; text-transform:uppercase; color:{MUTED}; padding-bottom:2mm }}
table.score td {{ border-top:.3mm solid {LINE}; padding:3mm 0; vertical-align:middle }}
.tick {{ display:inline-block; width:6mm; height:6mm; border:.4mm solid {INK}; border-radius:1.4mm; margin-right:2mm; text-align:center; font-size:6.5pt; line-height:5.4mm; color:{MUTED} }}
.write-box div {{ border-bottom:.3mm solid {LINE}; height:10mm }}
.credit {{ font-size:7.5pt; color:{MUTED}; position:absolute; left:13mm; right:13mm; bottom:13mm }}
"""


def _page(body: str, number: int, total: int, theme_name: str, extra: str = "") -> str:
    return (f'<section class="page {extra}">{body}<div class="foot"><span>primechess.github.io · @prim.echess</span>'
            f'<span>{esc(theme_name)} · page {number} of {total}</span></div></section>')


def _top(title: str, small: str) -> str:
    return f'<div class="top"><h2>{title}</h2><span>{small}</span></div>'


def build_html(issue: dict) -> str:
    theme, name = THEMES[issue["theme"]], THEMES[issue["theme"]]["name"]
    levels, examples, t = issue["levels"], issue["examples"], issue["trap"]
    flat = [p for lv in PER_LEVEL for p in levels[lv]]
    numbers = {p["id"]: i + 1 for i, p in enumerate(flat)}
    puzzle_pages = [(lv, levels[lv][i:i + 6]) for lv in PER_LEVEL for i in range(0, len(levels[lv]), 6)]
    answer_pages = [flat[i:i + 8] for i in range(0, len(flat), 8)]
    total = 3 + len(puzzle_pages) + len(answer_pages) + 1  # cover, pattern, puzzles, trap, answers, score
    first_answer = 3 + len(puzzle_pages) + 1
    featured = levels[2][-1]

    title_size = 52 if len(name) <= 12 else 40 if len(name) <= 18 else 33
    cover = (f'<section class="page cover"><div class="brand"><img src="{PAWN_LOGO}">PRIME CHESS</div>'
             f'<div class="issue">Weekly workbook #{issue["number"]}</div>'
             f'<h1 style="font-size:{title_size}pt">{esc(name)}</h1>'
             f'<div class="promise">{PUZZLES} puzzles from real games. Every answer explained.</div>'
             f'<div class="chips"><span>3 levels</span><span>1 opening trap</span><span>{total} printable pages</span></div>'
             f'<div class="middle"><div class="feature">{board_svg(featured["board"], not featured["board"].turn, featured["setup"], size=480)}</div></div>'
             f'<div class="ask">{featured["side"]} to move. It is puzzle {numbers[featured["id"]]}.</div></section>')

    def example(p: dict) -> str:
        return (f'<div class="example"><div class="line">{dot(p["side"])}{p["side"]} to move</div>'
                f'<div class="pic">{board_svg(p["board"], not p["board"].turn, arrow=p["solution"][0])}</div>'
                f'<div class="line">{esc(p["line"])}</div><p>{esc(p["why"])}</p></div>')

    pattern = (_top(f"The pattern: {esc(name)}", "Read this first") + f'<div class="lead">{esc(theme["what"])}</div>'
               f'<div class="box"><h3>Look for</h3><ul>{"".join(f"<li>{esc(x)}</li>" for x in theme["look"])}</ul></div>'
               f'<div class="two">{"".join(example(p) for p in examples)}</div>'
               f'<div class="box" style="margin-top:5mm"><h3>Take it to your games</h3><p>{esc(theme["habit"])}</p></div>')

    pages = [cover, _page(pattern, 2, total, name)]
    for i, (level, group) in enumerate(puzzle_pages):
        cells = "".join(
            f'<div class="puzzle"><div class="who"><span class="num">{numbers[p["id"]]}</span>{dot(p["side"])}{p["side"]} to move</div>'
            f'<div class="pic">{board_svg(p["board"], not p["board"].turn, p["setup"])}</div><div class="write">your line</div></div>'
            for p in group)
        head = _top(f"Level {level}: {LEVEL_NAMES[level]}", f"Yellow: last move · answers from page {first_answer}")
        pages.append(_page(head + f'<div class="grid">{cells}</div>', 3 + i, total, name))

    # the trap: before the mistake, the mistake, the blow, the mate
    flip = not (not t["before"].turn)  # the reader plays the side that punishes
    after_mistake = t["before"].copy()
    after_mistake.push(t["mistake"])
    struck = after_mistake.copy()
    struck.push(t["line"][0])
    mated = after_mistake.copy()
    for move in t["line"]:
        mated.push(move)
    hero = "White" if after_mistake.turn else "Black"
    victim = "Black" if after_mistake.turn else "White"
    flip = hero == "Black"
    steps = [
        ("1. Where it starts", board_svg(t["before"], flip), f"{victim} to move. This is still a normal position."),
        (f"2. The mistake: {t['mistake_san']}", board_svg(after_mistake, flip, t["mistake"]),
         f"{victim} plays {t['mistake_san']}. Stop here: what would you do as {hero}?"),
        (f"3. The blow: {after_mistake.san(t['line'][0])}", board_svg(struck, flip, t["line"][0]),
         f"The whole line is {after_mistake.variation_san(t['line'])}."),
        ("4. Checkmate", board_svg(mated, flip, t["line"][-1]), mate_sentence(mated)),
    ]
    body = (_top(f"Trap of the week: {esc(t['name'])}", f"You play {hero}")
            + f'<div class="box" style="padding:3mm 5mm"><b>Moves to get there:</b> {esc(t["setup_line"])}</div><div class="steps">'
            + "".join(f'<div><h3>{esc(h)}</h3><div class="pic">{svg}</div><p>{esc(text)}</p></div>' for h, svg, text in steps)
            + f'</div><div class="box" style="margin-top:4mm;padding:3mm 5mm"><b>If you are {victim}:</b> '
              f'play {esc(" or ".join(t["sound"]))} instead of {esc(t["mistake_san"])}.</div>')
    pages.append(_page(body, 3 + len(puzzle_pages), total, name))

    for i, group in enumerate(answer_pages):
        cells = "".join(
            f'<div class="answer"><div class="pic">{board_svg(p["board"], not p["board"].turn, arrow=p["solution"][0], coords=False)}</div>'
            f'<div><span class="num">{numbers[p["id"]]}</span><div class="line">{esc(p["line"])}</div><p>{esc(p["why"])}</p></div></div>'
            for p in group)
        head = _top("Answers", f"Puzzles {numbers[group[0]['id']]} to {numbers[group[-1]['id']]}")
        pages.append(_page(head + f'<div class="answers">{cells}</div>', first_answer + i, total, name))

    rows = "".join(
        f'<tr><td style="width:38mm"><b>{LEVEL_NAMES[lv]}</b></td><td>'
        + "".join(f'<span class="tick">{numbers[p["id"]]}</span>' for p in levels[lv][:6])
        + ("<br><br>" + "".join(f'<span class="tick">{numbers[p["id"]]}</span>' for p in levels[lv][6:]) if len(levels[lv]) > 6 else "")
        + "</td></tr>" for lv in PER_LEVEL)
    score = (_top("Your score", "Tick what you solved without moving the pieces")
             + f'<table class="score">{rows}</table>'
             + '<div class="box"><h3>What your score says</h3><ul>'
               '<li><b>20 to 24:</b> you see this pattern. Try to spot it two moves earlier in your own games.</li>'
               '<li><b>12 to 19:</b> solid. Solve the ones you missed again in three days, without looking at the answers.</li>'
               '<li><b>0 to 11:</b> read page 2 once more and repeat the warm-up. The pattern comes with repetition.</li></ul></div>'
             + f'<div class="box"><h3>Next week: {esc(THEMES[issue["next_theme"]]["name"])}</h3>'
               '<p>Free puzzles every day on primechess.github.io and short videos on @prim.echess.</p></div>'
             + '<div class="box write-box"><h3>Found one in your own game? Write the moves here.</h3>'
               + "<div></div>" * 5 + "</div>"
             + '<div class="credit">Positions: real games from the Lichess open database (CC0), checked with Stockfish. '
               'Piece drawings: Colin M. L. Burnett (CC BY-SA 3.0). For your own use; please do not share the file.</div>')
    pages.append(_page(score, total, total, name))

    # a long explanation gets a slightly smaller type; whatever still does not fit stops the build
    measure = ("<script>addEventListener('load',()=>document.fonts.ready.then(()=>{"
               "const over=e=>e.scrollHeight>e.clientHeight+2;"
               "for(const a of document.querySelectorAll('.answer'))for(let s=8.2;over(a)&&s>=7.3;s-=.3)"
               "{a.querySelector('p').style.fontSize=s+'pt';a.querySelector('.line').style.fontSize=(s+.6)+'pt'}"
               "document.body.dataset.overflow=[...document.querySelectorAll('.page,.puzzle,.answer')]"
               ".map((e,i)=>over(e)?e.className+'#'+i:'').filter(Boolean).join(',')||'none'}))</script>")
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{esc(name)}</title><style>{CSS}</style></head>"
            f"<body>{''.join(pages)}{measure}</body></html>")


# ------------------------------------------------------------------ printing
def find_browser() -> str:
    for path in (os.environ.get("CHROME_PATH", ""), r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
                 r"C:/Program Files/Google/Chrome/Application/chrome.exe", shutil.which("google-chrome") or "",
                 shutil.which("chromium") or "", shutil.which("chromium-browser") or ""):
        if path and Path(path).exists():
            return path
    raise SystemExit("No Chrome or Edge found")


def chrome(*args: str, capture: bool = False) -> str:
    # a fresh profile: a browser that is already open would otherwise swallow the headless call
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        done = subprocess.run([find_browser(), "--headless=new", "--no-sandbox", "--disable-gpu",
                               "--allow-file-access-from-files", f"--user-data-dir={profile}", *args],
                              check=True, capture_output=capture, timeout=180,
                              **({"encoding": "utf-8", "errors": "replace"} if capture else
                                 {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}))
    return done.stdout if capture else ""


def to_pdf(page: str, html_path: Path, pdf_path: Path) -> int:
    """Print the workbook and return its page count. Fails when any box is cut off or a page spills."""
    html_path.write_text(page, encoding="utf-8")
    url = html_path.resolve().as_uri()
    overflow = re.search(r'data-overflow="([^"]*)"', chrome("--virtual-time-budget=8000", "--dump-dom", url, capture=True))
    if not overflow or overflow[1] != "none":
        raise SystemExit(f"Layout overflow: {overflow[1] if overflow else 'not measured'}")
    pdf_path.unlink(missing_ok=True)
    chrome("--no-pdf-header-footer", "--virtual-time-budget=8000", f"--print-to-pdf={pdf_path}", url)
    if not pdf_path.exists() or pdf_path.stat().st_size < 50_000:
        raise SystemExit("PDF export failed")
    from pypdf import PdfReader
    pages, expected = len(PdfReader(str(pdf_path)).pages), page.count('<section class="page')
    if pages != expected:
        raise SystemExit(f"PDF has {pages} pages, expected {expected}")
    return pages
