"""Episodes built from real Lichess games: puzzles, opening traps and grandmaster finishes.

Moves, ratings, openings and players come from the banks in puzzles/ (see build_puzzle_bank.py and
build_game_bank.py), so nothing about a game is invented. Gemini only writes the narration;
template_narration() is used when it is unavailable, and everything it says follows from the board.
"""
from __future__ import annotations

import json
import random
import unicodedata
from pathlib import Path

import chess

import explain

ROOT = Path(__file__).resolve().parent
BANKS = {"TACTICAL_PUZZLE": "lichess.json", "OPENING_TRAP": "openings.json",
         "BLUNDER_PUNISH": "openings.json", "GM_LEGEND": "masters.json"}
MOTIF_NAMES = {
    "smotheredMate": "Smothered Mate", "anastasiaMate": "Anastasia's Mate", "arabianMate": "Arabian Mate",
    "bodenMate": "Boden's Mate", "doubleBishopMate": "Two Bishops Mate", "dovetailMate": "Dovetail Mate",
    "hookMate": "Hook Mate", "backRankMate": "Back-Rank Mate", "attraction": "King Lure",
    "deflection": "Deflection", "clearance": "Clearance", "interference": "Interference", "sacrifice": "Sacrifice",
}
PIECES = explain.NAMES


# ------------------------------------------------------------------ choosing
def family(opening: str) -> str:
    """"Vienna Gambit, with Max Lange Defense" -> "Vienna Gambit"; ASCII because of the fonts."""
    return _plain(opening.split(":")[0].split(",")[0]).strip()


def group(fmt: str, item: dict) -> str:
    """What should not repeat in neighbouring videos of one format."""
    if fmt == "TACTICAL_PUZZLE":
        return item["motif"]
    return family(item["opening"]) if "opening" in item else item[item["hero"]]["handle"]


def load_bank(fmt: str) -> list[dict]:
    path = ROOT / "puzzles" / BANKS[fmt]
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def published(episodes_dir: Path) -> list[dict]:
    """Earlier episodes that came from a bank, oldest first (file names start with the date)."""
    out = []
    for p in sorted(episodes_dir.glob("*.json")):
        try:
            ep = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if ep.get("lichess_id"):
            out.append(ep)
    return out


def pick(fmt: str, episodes_dir: Path, skip: set[str] = frozenset()) -> dict | None:
    done = published(episodes_dir)
    used = {ep["lichess_id"] for ep in done} | set(skip)
    recent = {ep.get("lichess_group") for ep in [e for e in done if e.get("format") == fmt][-5:]}
    fresh = [i for i in load_bank(fmt) if i["id"] not in used]
    return random.choice([i for i in fresh if group(fmt, i) not in recent] or fresh or [None])


# ------------------------------------------------------------------ building
def build(fmt: str, item: dict) -> dict:
    ep = {"TACTICAL_PUZZLE": _puzzle, "GM_LEGEND": _masters}.get(fmt, _opening)(fmt, item)
    return {"format": fmt, **ep, "lichess_id": item["id"], "lichess_group": group(fmt, item),
            "source": f"https://lichess.org/training/{item['id']}"}


def _solution(moves: list[str]) -> list[dict]:
    """The winning line after the mistake: strike, replies and the finish."""
    steps = [{"uci": moves[0], "badge": "!!", "role": "strike"}]
    rest = moves[1:]
    # a reply and the next blow belong to one sentence; the last blow gets its own
    for i in range(0, len(rest) - 2, 2):
        steps.append({"fast_chain": rest[i:i + 2], "role": "exchange"})
    return steps + [{"uci": rest[-2], "role": "reply"}, {"uci": rest[-1], "role": "finish"}]


def _puzzle(fmt: str, p: dict) -> dict:
    hero = "black" if p["fen"].split()[1] == "w" else "white"
    mate_in, name = len(p["moves"]) // 2, MOTIF_NAMES[p["motif"]]
    return {"title": f"{name}: Mate in {mate_in}", "hero_side": hero, "initial_fen": p["fen"],
            "header_title": f"Mate in {mate_in}", "header_tag": f"Rated {p['rating']}",
            "header_subtitle": f"{hero.capitalize()} to move", "motif_name": name.upper(),
            "lichess_rating": p["rating"], "mate_in": mate_in, "already_lost": p.get("lost", False),
            "steps": [{"uci": p["moves"][0], "role": "mistake"}, {"is_puzzle_prompt": True}] + _solution(p["moves"][1:])}


def _opening(fmt: str, t: dict) -> dict:
    pre, name = t["pre"], family(t["opening"])
    hero = "black" if len(pre) % 2 == 0 else "white"
    board = chess.Board()
    for u in pre:
        board.push_uci(u)
    mistake = board.san(chess.Move.from_uci(t["moves"][0]))
    ends_at = (len(pre) + len(t["moves"]) + 1) // 2
    mate = t["kind"] == "mate"
    cut = len(pre) if len(pre) <= 10 else len(pre) - 6
    chains = [{"fast_chain": part, "role": "opening"} for part in (pre[:cut], pre[cut:]) if part]
    punish = fmt == "BLUNDER_PUNISH"
    return {"title": f"How to Punish {mistake} in the {name}" if punish else f"{name} Trap: {'Mate' if mate else 'Queen Won'} by Move {ends_at}",
            "hero_side": hero, "header_title": f"Punish {mistake}" if punish else name,
            "header_tag": f"Play as {hero}", "header_subtitle": name if punish else f"{'Mate' if mate else 'Wins the queen'} by move {ends_at}",
            "motif_name": "Checkmate" if mate else "Queen Trap", "opening_name": t["opening"], "ends_at": ends_at, "wins": t["kind"],
            "source_note": f"Real game played on Lichess. Opening: {t['opening']}. The mistake is {mistake}.",
            "steps": [{"is_cold_open": True}, *chains, {"uci": t["moves"][0], "badge": "??", "role": "mistake"}, *_solution(t["moves"][1:])]}


def _plain(name: str) -> str:
    """ASCII spelling (the on-screen fonts and the old renderer are ASCII only)."""
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).encode("ascii", "ignore").decode()


def full_name(player: dict) -> str:
    if not player.get("title"):
        return ""  # only titled accounts are verified; anyone can type any name into a profile
    name = _plain(player["name"]).strip()
    if "," in name:
        name = " ".join(reversed([x.strip() for x in name.split(",", 1)]))
    return name if 1 < len(name.split()) < 5 and len(name) <= 22 else ""


def spoken(player: dict) -> str:
    """Surname, or nothing when the player gives no real name: a user name cannot be read aloud."""
    return full_name(player).split()[-1] if full_name(player) else ""


def _masters(fmt: str, g: dict) -> dict:
    hero, other = g["hero"], "white" if g["hero"] == "black" else "black"
    mate_in = len(g["moves"]) // 2
    who = {c: full_name(g[c]) or _plain(g[c]["handle"])[:22] for c in ("white", "black")}
    ep = {"title": f"{who[hero]}: Mate in {mate_in} (Lichess {g['year']})", "hero_side": hero, "initial_fen": g["fen"],
          "header_title": f"Lichess {g['speed']}, {g['year']}", "mate_in": mate_in,
          "already_lost": g.get("lost", False),
          "hero_name": spoken(g[hero]), "other_name": spoken(g[other]),
          "source_note": (f"Real {g['speed']} game played on Lichess in {g['year']}: {g['white']['title']} {who['white']} (White) against "
                          f"{g['black']['title']} {who['black']} (Black). {who[hero]} found the winning combination in the game"
                          + (" and played it to mate." if g["played_to_mate"] else " and won; the last moves shown are how it ends by force.")
                          + ("" if spoken(g[other]) else " Call the other player 'the opponent', never by the user name.")
                          + " Do not use he, she, his or her for the players."),
          "steps": [{"is_vs_intro": True}, {"fast_chain": g["lead"] + g["moves"][:1], "role": "mistake"}, *_solution(g["moves"][1:])]}
    for c in ("white", "black"):
        ep[f"{c}_player"] = "magnus_carlsen" if who[c] == "Magnus Carlsen" else ("bobby_fischer" if c == "white" else "mikhail_tal")
        ep[f"{c}_player_custom"] = {"name": who[c], "tag": g[c]["title"] or "Lichess", "subtitle": f"Lichess {g['speed']}", "era": str(g["year"])}
    return ep


# ------------------------------------------------------------------ fixed wording
def _move_words(board: chess.Board, mv: chess.Move) -> str:
    sq = chess.square_name(mv.to_square)
    if board.is_castling(mv):
        return "castling"
    if mv.promotion:
        return f"promoting on {sq}"
    return f"{PIECES[board.piece_type_at(mv.from_square)]} {'takes' if board.is_capture(mv) else 'to'} {sq}"


def _mate_reason(board: chess.Board) -> str:
    """One true sentence about why the king cannot get away."""
    blocked, covered = explain.escape_squares(board)
    checkers = set(board.checkers())
    helpers = {g for guards in covered.values() if guards and not checkers & set(guards) for g in guards}
    if helpers:
        return f"The {PIECES[board.piece_type_at(min(helpers))]} guards the way out."
    return "Its own pieces shut the king in." if len(blocked) >= 3 else "There is no square left."


def _hook(ep: dict, style: str, avoid: list[str]) -> str:
    fmt, hero = ep["format"], ep["hero_side"].capitalize()
    if fmt == "TACTICAL_PUZZLE":
        n = ep["mate_in"]
        lines = {"challenge": [f"Mate in {n}. Can you see it?", f"{hero} has mate in {n}. Find it.",
                               f"There is a mate in {n} here.", f"Find {n} moves that end it."],
                 "danger": ["That last move just lost the game.", "One careless move. Now it's forced mate.",
                            "The king looks safe. It is not.", "One mistake, and there is no escape."],
                 "payoff": [f"This move forces mate in {n}.", "Calculate this one to the end.",
                            f"{hero} wins this by force.", f"{n} moves from now, checkmate."]}
    elif fmt == "GM_LEGEND":
        n, who = ep["mate_in"], ep["hero_name"] or "A grandmaster"
        other = ep["other_name"] or "The opponent"
        lines = {"challenge": [f"{who} found mate in {n} here. Can you?", f"Think like {who} for a moment."],
                 "danger": [f"{other} is one move from disaster.", f"One slip against {who}. That is enough."],
                 "payoff": [f"{who} needs {n} moves to end this.", f"{who} saw this mate coming."]}
    else:
        name, mate, n = family(ep["opening_name"]), ep["wins"] == "mate", ep["ends_at"]
        lines = {"challenge": ["One wrong move here. Can you punish it?", "Your opponent is about to slip.",
                               "Spot the move that loses here."],
                 "danger": ["One natural move loses this game.", f"This {name} mistake costs the game.",
                            "This looks normal. It loses."],
                 "payoff": [f"{'Checkmate' if mate else 'Win the queen'} by move {n}. Here is how.",
                            f"Learn this, and {'mate' if mate else 'take the queen'} by move {n}."]}
    if ep.get("already_lost") and style == "danger":
        style = "challenge"  # these lines say that one move lost the game
    options = lines.get(style) or lines["challenge"]
    # the same opening words twice in one week look like a repost
    fresh = [o for o in options if o.split()[:3] not in [a.split()[:3] for a in avoid]]
    return random.choice(fresh or options)


def template_narration(ep: dict, hook_style: str = "challenge", avoid: list[str] | None = None) -> dict:
    """Plain narration in which every sentence follows from the moves."""
    board = chess.Board(ep["initial_fen"]) if ep.get("initial_fen") else chess.Board()
    opponent = "Black" if ep["hero_side"] == "white" else "White"
    hero, forced_mate = ep["hero_side"].capitalize(), ep.get("wins") != "queen"
    openings = 0
    for i, st in enumerate(ep["steps"]):
        moves = [chess.Move.from_uci(u) for u in st.get("fast_chain") or ([st["uci"]] if st.get("uci") else [])]
        said, only = [], []
        for mv in moves:
            said.append(_move_words(board, mv))
            only.append(board.legal_moves.count() == 1)
            board.push(mv)
        role = st.get("role")
        last = said[-1].capitalize() if said else ""
        if i == 0:
            text = _hook(ep, hook_style, avoid or [])
        elif st.get("is_puzzle_prompt"):
            text = f"{hero} to move. You have two seconds."
        elif role == "opening":
            openings += 1
            text = f"This opening is called {family(ep['opening_name'])}." if openings == 1 else f"Now watch {opponent}'s next move."
        elif role == "mistake" and ep["format"] == "GM_LEGEND":
            who, sq = ep.get("other_name") or "The opponent", chess.square_name(moves[-1].to_square)
            verb = f"takes on {sq}" if "takes" in said[-1] else f"moves to {sq}"
            tail = f"Now there is a mate in {ep['mate_in']}." if ep.get("already_lost") else "That was the losing move."
            text = f"{who} {verb}. {tail}"
        elif role == "mistake" and ep.get("already_lost"):
            text = f"{last}, and now there is a mate in {ep['mate_in']}."
        elif role == "mistake":
            text = f"{last} is the mistake."
        elif board.is_checkmate():
            text = f"{last} is checkmate. {_mate_reason(board)}"
        elif role == "finish":
            text = f"{last}, and the queen is gone."
        elif role == "strike":
            takers = [m for m in board.legal_moves if m.to_square == moves[-1].to_square]
            if takers:
                text = f"{last}, right where {opponent}'s {PIECES[board.piece_type_at(takers[0].from_square)]} can take it."
            else:
                text = f"{last}, and now the mate cannot be stopped." if forced_mate else f"{last}, and the trap snaps shut."
        elif role == "exchange":
            text = f"{said[0].capitalize()}{' is forced' if only[0] else ' comes next'}. Then {said[1]}."
        else:
            text = f"{last}{' is the only move.' if only[0] else ', but nothing helps now.'}"
        st["narration"] = text
    _post_texts(ep, hero)
    return ep


def _post_texts(ep: dict, hero: str) -> None:
    fmt = ep["format"]
    if fmt == "TACTICAL_PUZZLE":
        n = ep["mate_in"]
        ep["shorts_title"] = f"Rated {ep['lichess_rating']}: Mate in {n}. Can You Find It?"
        first = f"{hero} to move, mate in {n}. Did you find it before the clock ran out? ♟️"
        second, tag = f"This one is rated {ep['lichess_rating']} on Lichess. Tell me your first move in the comments 👇", "#chesspuzzle"
    elif fmt == "GM_LEGEND":
        who = ep["hero_name"] or "A Grandmaster"
        ep["shorts_title"] = f"{who} Found Mate in {ep['mate_in']}. Can You?"
        first, second, tag = f"{ep['title']}. A real game, move by move. ♟️", "Would you have found it with the clock running? 👇", "#grandmaster"
    else:
        name = family(ep["opening_name"])
        what = "Mate" if ep["wins"] == "mate" else "Win the Queen"
        ep["shorts_title"] = ep["title"] if fmt == "BLUNDER_PUNISH" else f"{name}: {what} by Move {ep['ends_at']}"
        first, second, tag = f"{ep['title']}. From a real game. ♟️", f"Do you play the {name}? Tell me how it goes 👇", "#chessopenings"
    ep["caption"] = f"{first}\n\n{second}\n\nFollow @prim.echess for more every day.\n\n#chess {tag} #checkmate #chesstactics #lichess"
