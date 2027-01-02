"""Verified reasons behind the moves, and a check that a script only claims what is on the board.

add_reasons() gives the script writer facts worth saying (why it is mate, what is given up, what is
threatened). check_script() refuses sentences about pieces, moves or motifs that are not there.
Everything is computed with python-chess; nothing here is an opinion.
"""
from __future__ import annotations

import re

import chess

NAMES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook",
         chess.QUEEN: "queen", chess.KING: "king"}
TYPES = {v: k for k, v in NAMES.items()}
VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}
SIDE = {chess.WHITE: "White", chess.BLACK: "Black"}


def replay(ep: dict) -> list[tuple[list[chess.Board], list[chess.Move]]]:
    """For every step: the positions it shows (before, between and after its moves) and the moves."""
    board = chess.Board(ep["initial_fen"]) if ep.get("initial_fen") else chess.Board()
    out = []
    for st in ep["steps"]:
        silent = st.get("is_cold_open") or st.get("is_vs_intro") or st.get("is_puzzle_prompt")
        ucis = [] if silent else st.get("fast_chain") or ([st["uci"]] if st.get("uci") else [])
        boards, moves = [board.copy(stack=False)], [chess.Move.from_uci(u) for u in ucis]
        for mv in moves:
            board.push(mv)
            boards.append(board.copy(stack=False))
        out.append((boards, moves))
    return out


def _piece(board: chess.Board, sq: int) -> str:
    return f"the {NAMES[board.piece_type_at(sq)]} on {chess.square_name(sq)}"


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def escape_squares(board: chess.Board) -> tuple[list[int], dict[int, list[int]]]:
    """(squares blocked by the king's own pieces, {other neighbour square: enemy pieces covering it})."""
    king, winner = board.king(board.turn), not board.turn
    alone = board.copy(stack=False)
    alone.remove_piece_at(king)  # squares behind the king on the checking line are covered too
    blocked, covered = [], {}
    for sq in chess.SquareSet(chess.BB_KING_ATTACKS[king]):
        if board.color_at(sq) == board.turn:
            blocked.append(sq)
        else:
            covered[sq] = list(alone.attackers(winner, sq))
    return blocked, covered


def why_mate(board: chess.Board) -> str:
    king = board.king(board.turn)
    checkers = list(board.checkers())
    blocked, covered = escape_squares(board)
    text = [f"Check comes from {_list([_piece(board, c) for c in checkers])}"]
    for c in checkers:
        if c in covered:
            text.append(f"the king cannot take {_piece(board, c)} because {_list([_piece(board, g) for g in covered[c]])} protects it")
    for sq, guards in covered.items():
        if sq not in checkers and guards:
            text.append(f"{chess.square_name(sq)} is covered by {_list([_piece(board, g) for g in guards])}")
    if blocked:
        text.append(f"the king's own pieces block {_list([chess.square_name(s) for s in blocked])}")
    return f"King on {chess.square_name(king)}. " + "; ".join(text) + "."


def _safe_queen_squares(board: chess.Board, queen: int) -> int:
    """Moves of the side to move that save its attacked queen from simply being taken."""
    n = 0
    for mv in board.legal_moves:
        if mv.from_square != queen:
            continue
        after = board.copy(stack=False)
        after.push(mv)
        if not after.attackers(after.turn, mv.to_square):
            n += 1
    return n


def _offered(before: chess.Board, mv: chess.Move) -> bool:
    """The moved piece can be captured and was worth at least two points more than what it took."""
    after = before.copy(stack=False)
    after.push(mv)
    got = before.piece_type_at(mv.to_square)
    takeable = any(m.to_square == mv.to_square for m in after.legal_moves)
    return takeable and VALUE[after.piece_type_at(mv.to_square)] - (VALUE[got] if got else 0) >= 2


def _left_to_take(before: chess.Board, mv: chess.Move, text: str) -> bool:
    """Another piece the sentence names by its square ("sacrificing c3") that the reply can capture."""
    after = before.copy(stack=False)
    after.push(mv)
    named = {chess.parse_square(s) for s in re.findall(r"\b[a-h][1-8]\b", text)} - {mv.to_square}
    return any(m.to_square in named and after.is_capture(m) for m in after.legal_moves)


def reasons(boards: list[chess.Board], moves: list[chess.Move], hero: chess.Color) -> dict:
    """Plain-word facts about the last move of a step."""
    before, mv, after = boards[-2], moves[-1], boards[-1]
    mover, out = before.turn, {}
    if after.is_checkmate():
        return {"why_it_is_mate": why_mate(after)}

    replies = list(after.legal_moves)
    if after.is_check() and len(after.checkers()) == 2:
        out["double_check"] = "two pieces give check at once, so the king has to move"
    elif after.is_check() and mv.to_square not in after.checkers():
        out["discovered_check"] = f"the check comes from {_piece(after, next(iter(after.checkers())))}, uncovered by the move"
    if len(replies) == 1:
        out["only_legal_reply"] = after.san(replies[0])
    elif after.is_check():
        out["legal_replies"] = [after.san(m) for m in replies[:6]]

    if mover == hero and _offered(before, mv):
        takers = [m for m in replies if m.to_square == mv.to_square]
        who = _list(sorted({_piece(after, m.from_square) for m in takers}))
        out["offers"] = f"{_piece(after, mv.to_square)} can be taken by {who}"

    targets = [sq for sq in after.attacks(mv.to_square)
               if after.color_at(sq) == (not mover) and after.piece_type_at(sq) not in (chess.PAWN, chess.KING)]
    if targets:
        out["now_attacks"] = _list([_piece(after, sq) for sq in targets])
    for queen in after.pieces(chess.QUEEN, not mover):
        hit = [a for a in after.attackers(mover, queen) if after.piece_type_at(a) != chess.QUEEN]
        if hit and not after.is_check() and _safe_queen_squares(after, queen) == 0:
            out["queen_has_no_safe_square"] = f"{_piece(after, queen)} is attacked by {_list([_piece(after, a) for a in hit])}"

    if not after.is_check():
        # what the mover would do with a second move in a row
        again = after.copy(stack=False)
        again.push(chess.Move.null())
        for m in again.legal_moves:
            test = again.copy(stack=False)
            test.push(m)
            if test.is_checkmate():
                out["threatens"] = f"{again.san(m)} next"
                break
    return out


def add_reasons(ep: dict, facts: list[dict]) -> list[dict]:
    """The same facts with a verified "reasons" entry on every step that has moves."""
    hero = ep.get("hero_side") != "black"
    return [dict(f, reasons=reasons(boards, moves, hero)) if moves else f
            for f, (boards, moves) in zip(facts, replay(ep))]


# ------------------------------------------------------------------ checking a finished script
_PIECE = r"(king|queen|rook|bishop|knight|pawn)"
_ON = re.compile(rf"\b{_PIECE} (?:on|at|from) ([a-h][1-8])\b")
_TO = re.compile(rf"\b{_PIECE} (?:slides |jumps |goes |steps |drops |comes |hops |lands |lifts |swings |runs )?(?:to|into|on to|onto) ([a-h][1-8])\b")
_TAKES = re.compile(rf"\b(?:{_PIECE} )?(?:takes|captures|grabs|takes on|captures on) ([a-h][1-8])\b")
_ONLY = re.compile(r"\bonly (?:legal )?(?:move|reply|answer|option)\b|\bmust (?:take|capture|recapture|move|block)\b"
                   r"|\bis forced\b|\bforced to (?:take|capture|recapture|move|block)\b")
_THEY = re.compile(r"^(?:your opponent|the opponent|opponent|they)\b")
_YOU = re.compile(r"^you (?:take|play|move|push|grab|capture|sacrifice|castle)\b")


def _possible(boards: list[chess.Board]) -> set[tuple[int, int, bool]]:
    """(piece type, target square, is capture) of every move either side could make in these positions."""
    found = set()
    for b in boards:
        sides = [b]
        if not b.is_check():
            other = b.copy(stack=False)
            other.push(chess.Move.null())
            sides.append(other)
        for s in sides:
            for m in s.pseudo_legal_moves:
                found.add((s.piece_type_at(m.from_square), m.to_square, s.is_capture(m)))
    return found


_GRABS = re.compile(r"\b(?:takes?|grabs?|captures?|wins?|steals?|snatch(?:es)?)\s+(your |their |the |his |her |white's |black's )?(queen|rook|bishop|knight)\b")
_MATE_IN = re.compile(r"\bmate(?:s| them| him| her)? in (\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b")
_SACRIFICE = re.compile(r"\bsacrific|\bgiv(?:es?|ing) (?:up|away)\b")
_BLAME = re.compile(r"\b(?:blunder|mistake|careless|slip|wrong move|los(?:es|ing|t) (?:the |this |a )?(?:move|game))")
_BAIT = re.compile(r"\b(?:trap|bait)")
_NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]


def _claims(ep: dict, steps: list, text: str, index: int) -> str | None:
    """Claims a hook or a summary can make about the whole game."""
    hero = ep.get("hero_side") != "black"
    captured = []  # (piece type, colour of the captured piece)
    for boards, moves in steps:
        for before, mv in zip(boards, moves):
            victim = before.piece_type_at(mv.to_square)
            if victim:
                captured.append((victim, before.color_at(mv.to_square)))
    if _SACRIFICE.search(text):
        # a sacrifice is a piece that can really be taken for less: in this step, or anywhere for a hook
        mine = [(b, m) for b, m in zip(*steps[index]) if b.turn == hero]
        mine = mine or [(b, m) for bs, ms in steps for b, m in zip(bs, ms) if b.turn == hero]
        if not any(_offered(b, m) or _left_to_take(b, m, text) for b, m in mine):
            return "that move is no sacrifice, the opponent cannot win material by taking the piece."
    if ep.get("already_lost") and _BLAME.search(text):
        return "do not call it a mistake or the losing move: the game was already lost before it."
    if ep.get("format") == "GM_LEGEND" and _BAIT.search(text):
        return "nothing shows that this was a planned trap or bait; leave that word out."
    for owner, name in _GRABS.findall(text):
        owner = owner.strip()
        colours = {"your": [hero], "white's": [True], "black's": [False]}.get(owner, [True, False])
        if not any(t == TYPES[name] and c in colours for t, c in captured):
            return f"no such capture happens: {owner} {name} is never taken."
    final = [b for boards, _ in steps for b in boards][-1]
    for said in _MATE_IN.findall(text):
        n = int(said) if said.isdigit() else _NUMBERS.index(said)
        strikes = [i for i, st in enumerate(ep["steps"]) if st.get("badge") == "!!" or st.get("role") == "strike"]
        left = sum(1 for boards, moves in steps[strikes[0] if strikes else 0:] for b, _ in zip(boards, moves) if b.turn == hero)
        last_number = final.fullmove_number - (1 if final.turn == chess.WHITE else 0)
        if final.is_checkmate() and n not in (left, last_number):
            return f"the mate takes {left} moves from the key move and comes on move {last_number}, not {n}."
    if ep.get("format") == "GM_LEGEND" and index < len(ep["steps"]) - 1 and re.search(r"\byour\b", text):
        return "tell a grandmaster game in the third person, without 'your'."
    return None


def check_title(ep: dict, title: str) -> str | None:
    """The same word checks for a video title, which speaks about the whole game."""
    steps = replay(ep)
    return _claims(ep, steps + [([], [])], title.lower().replace("\u2019", "'"), len(steps))


def check_script(ep: dict) -> str | None:
    """None when every checkable claim is true, otherwise what is wrong, worded for the script writer."""
    steps = replay(ep)
    every_board = [b for boards, _ in steps for b in boards]
    for i, (st, (boards, moves)) in enumerate(zip(ep["steps"], steps)):
        text = str(st.get("narration", "")).lower().replace("’", "'")
        shown = boards if moves else every_board  # a hook may talk about any moment of the game
        quote = f"Step {i} ('{st.get('narration', '')}')"
        wrong = _claims(ep, steps, text, i)
        if wrong:
            return f"{quote}: {wrong}"
        pieces = {(p.piece_type, sq) for b in shown for sq, p in b.piece_map().items()}
        landed = {chess.square_name(m.to_square) for m in moves}
        for name, sq in _ON.findall(text):
            if "fork" in text and sq in landed:
                continue  # "forks queen and rook on f7": f7 is where the forking piece stands
            if (TYPES[name], chess.parse_square(sq)) not in pieces:
                return f"{quote}: there is no {name} on {sq}."
        # the next step may be announced ("then queen to h5")
        ahead = shown + (steps[i + 1][0] if i + 1 < len(steps) else [])
        possible = _possible(ahead)
        for name, sq in _TO.findall(text):
            if not any(t == TYPES[name] and to == chess.parse_square(sq) for t, to, _ in possible):
                return f"{quote}: no {name} can go to {sq} here."
        for name, sq in _TAKES.findall(text):
            if not any(cap and to == chess.parse_square(sq) and (not name or t == TYPES[name]) for t, to, cap in possible):
                return f"{quote}: nothing can be captured on {sq} that way."
        if len(moves) == 1:
            ours = boards[0].turn == (ep.get("hero_side") != "black")
            if ours and _THEY.search(text):
                return f"{quote}: this move is made by the viewer's side, not by the opponent."
            if not ours and _YOU.search(text):
                return f"{quote}: this move is made by the opponent."
        if moves:
            # the reply that was played in this step, or the one that comes next
            counts = [b.legal_moves.count() for b in boards if not b.is_game_over()]
            if _ONLY.search(text) and 1 not in counts:
                return f"{quote}: it is not the only legal move. Say why the others fail or drop the claim."
            last = boards[-1]
            if "double check" in text and not any(len(b.checkers()) == 2 for b in boards):
                return f"{quote}: there is no double check."
            if "smothered" in text and last.is_checkmate():
                blocked, covered = escape_squares(last)
                if covered:
                    return f"{quote}: the king is not smothered, {chess.square_name(next(iter(covered)))} is not blocked by its own piece."
            if re.search(r"\bforks?\b", text) and not any(
                    sum(1 for sq in b.attacks(m.to_square) if b.color_at(sq) == b.turn and b.piece_type_at(sq) != chess.PAWN) >= 2
                    for m, b in zip(moves, boards[1:])):
                return f"{quote}: that move does not attack two pieces."
    return None
