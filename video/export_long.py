"""Data for the long 16:9 video: six Lichess puzzles from easy to hard, each one explained.

  ..\\.venv\\Scripts\\python.exe export_long.py

Writes public/long.json, public/long.wav and output/long_description.txt. Nothing is uploaded.
Every sentence is built from the position (python-chess); no statistics or history are invented.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]

import chess  # noqa: E402

import explain  # noqa: E402
import export_episode as E  # noqa: E402
import puzzle_source as P  # noqa: E402
import render_publish_reel as R  # noqa: E402
from narration import narrate  # noqa: E402

THINK = 8  # seconds to solve before the answer starts
NAMES = explain.NAMES
NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight"]
SITE = "primechess.github.io"


def forced_within(board: chess.Board, moves: int) -> bool:
    """True when the side to move can force mate within `moves` of its own moves."""
    for mv in board.legal_moves:
        board.push(mv)
        if board.is_checkmate():
            ok = True
        elif moves > 1 and not board.is_game_over():
            ok = all(_after(board, reply, moves - 1) for reply in list(board.legal_moves))
        else:
            ok = False
        board.pop()
        if ok:
            return True
    return False


def _after(board: chess.Board, reply: chess.Move, moves: int) -> bool:
    board.push(reply)
    ok = forced_within(board, moves)
    board.pop()
    return ok


def words(board: chess.Board, mv: chess.Move) -> str:
    return P._move_words(board, mv)


def who(board: chess.Board, sq: int) -> str:
    return NAMES[board.piece_type_at(sq)]


def listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def mate_sentence(board: chess.Board) -> str:
    """Why this is mate, in sentences that can be read aloud."""
    blocked, covered = explain.escape_squares(board)
    parts = []
    checkers = list(board.checkers())
    for c in checkers:
        if c in covered and covered[c]:
            parts.append(f"The king cannot take the {who(board, c)}, because the {who(board, covered[c][0])} protects it.")
    guards: dict[str, list[str]] = {}
    for sq, attackers in covered.items():
        if sq not in checkers and attackers:
            guards.setdefault(who(board, attackers[0]), []).append(chess.square_name(sq))
    if guards:
        parts.append(" ".join(f"The {piece} covers {listed(squares)}." for piece, squares in guards.items()))
    if blocked:
        parts.append("Its own pieces block " + ("the other squares." if len(blocked) > 2 else listed([chess.square_name(s) for s in blocked]) + "."))
    if len(checkers) > 1:
        parts.insert(0, "Two pieces give check, so nothing can be blocked or taken.")
    return " ".join(parts) or "There is no way out."


def sentence(before: chess.Board, mv: chess.Move, hero: bool, moves_left: int) -> str:
    """One explanation for one move of the solution."""
    said = words(before, mv).capitalize()
    after = before.copy(stack=False)
    after.push(mv)
    if after.is_checkmate():
        return f"{said} is checkmate. {mate_sentence(after)}"
    replies = list(after.legal_moves)
    if not hero:
        if before.legal_moves.count() == 1:
            return f"{said}. That was the only legal move."
        return f"{said}. Nothing else would have saved the king."
    text = [f"{said}, with check." if after.is_check() else f"{said}."]
    takers = [m for m in replies if m.to_square == mv.to_square]
    taken = before.piece_type_at(mv.to_square)
    value = explain.VALUE[after.piece_type_at(mv.to_square)] - (explain.VALUE[taken] if taken else 0)
    if takers and value >= 2:
        text.append(f"Yes, the {who(after, takers[0].from_square)} can take it. That is the point.")
    if len(replies) == 1:
        text.append(f"There is only one reply: {words(after, replies[0])}.")
    elif moves_left == 1 and len(replies) <= 12 and all(_after(after, r, 1) for r in replies):
        text.append("Every reply runs into mate.")
    if not after.is_check():
        threat = explain.reasons([before, after], [mv], before.turn).get("threatens")
        if threat:
            text.append("It threatens mate on the spot.")
    return " ".join(text)


def choose(count: int, seed: int) -> list[dict]:
    """Rising difficulty, six different motifs, nothing the channel has already shown."""
    used = {ep["lichess_id"] for ep in P.published(ROOT / "episodes")}
    bank = [p for p in P.load_bank("TACTICAL_PUZZLE") if p["id"] not in used]
    rng = random.Random(seed)
    picked: list[dict] = []
    low, high = 1000, 2100
    step = (high - low) / count
    for i in range(count):
        band = [p for p in bank if low + i * step <= p["rating"] < low + (i + 1) * step
                and p["motif"] not in {x["motif"] for x in picked} and p not in picked]
        picked.append(rng.choice(band or [p for p in bank if p not in picked]))
    return sorted(picked, key=lambda p: p["rating"])


def build_chapter(number: int, total: int, p: dict, sfx: dict) -> tuple[dict, list[tuple]]:
    board = chess.Board(p["fen"])
    moves = [chess.Move.from_uci(u) for u in p["moves"]]
    mate_in = len(moves) // 2
    hero = "White" if board.turn == chess.BLACK else "Black"
    other = "Black" if hero == "White" else "White"
    first = words(board, moves[0])

    lines = [f"Puzzle {NUMBERS[number]}. Rated {p['rating']}. {other} has just played {first}."]
    after_mistake = board.copy(stack=False)
    after_mistake.push(moves[0])
    think = f"{hero} to move, and mate in {NUMBERS[mate_in]}."
    if number == 1:
        think += " Pause the video if you need longer."
    lines.append(think)
    position = after_mistake.copy(stack=False)
    for i, mv in enumerate(moves[1:]):
        lines.append(sentence(position, mv, i % 2 == 0, mate_in - i // 2 - 1))
        position.push(mv)

    takes = narrate(lines, R.TEMP_DIR, R.FFMPEG_BIN)
    pieces = E.initial_pieces(board)
    start = list(pieces.values())
    events: list[tuple] = []
    scenes, t, countdown = [], 0.0, 0.0
    san = []
    for i, take in enumerate(takes):
        duration = take["duration"] + (0.25 if i < 2 else 0.9)
        plies = []
        if i != 1:  # the prompt shows the position without moving
            mv = moves[0] if i == 0 else moves[i - 1]
            info = E.apply(board, pieces, mv)
            info["at"] = 0.35 if i == 0 else 0.1
            plies.append(info)
            name = "mate" if info["mate"] else "capture" if info["capture"] else "move_0"
            events.append((sfx[name], t + info["at"] + 0.14, E.SFX))
            if i > 1:
                san.append({"san": info["san"], "at": round(t + info["at"], 3)})
        events.append((take["audio"], t, E.VOICE))
        if i == 1:
            countdown = t + take["duration"] + 0.2
            events += [(sfx[f"tick_{k % 2}"], countdown + k, E.SFX * 0.5) for k in range(THINK)]
            duration = countdown - t + THINK
        scenes.append({"start": round(t, 3), "duration": round(duration, 3), "plies": plies,
                       "chunks": E.chunks(take["words"], take["duration"], size=8), "badge": "!!" if i == 2 else None,
                       "label": "", "evalFrac": None, "arrows": [], "coldOpen": None, "intro": False, "countdown": None})
        t += duration
    t += 0.8
    chapter = {"number": number, "total": total, "duration": round(t, 3), "rating": p["rating"],
               "motif": P.MOTIF_NAMES[p["motif"]], "hero": hero, "mateIn": mate_in, "flip": hero == "Black",
               "countdownAt": round(countdown, 3), "think": THINK, "startPieces": start, "scenes": scenes,
               "moves": san, "id": p["id"]}
    return chapter, events


def main(count: int = 6, seed: int = 3) -> None:
    puzzles = choose(count, seed)
    sfx = {k: R.load_wav_stereo_44k(v) for k, v in R.generate_studio_sfx().items()}
    events: list[tuple] = []

    intro_line = [f"Six checkmate puzzles, each one harder than the last. The final one is rated {puzzles[-1]['rating']}.",
                  "Solve them all, and this little pawn becomes a queen."]
    t = 0.0
    intro = []
    for take in narrate(intro_line, R.TEMP_DIR, R.FFMPEG_BIN):
        events.append((take["audio"], t, E.VOICE))
        intro.append({"start": round(t, 3), "chunks": E.chunks(take["words"], take["duration"], size=8),
                      "duration": round(take["duration"] + 0.2, 3)})
        t += take["duration"] + 0.2
    t += 0.5
    intro_end = t

    chapters, marks = [], [(0.0, "Start")]
    for n, p in enumerate(puzzles, 1):
        chapter, ev = build_chapter(n, count, p, sfx)
        chapter["start"] = round(t, 3)
        events += [(clip, t + at, gain) for clip, at, gain in ev]
        marks.append((t, f"Puzzle {n}: {chapter['motif']} (rated {p['rating']})"))
        chapters.append(chapter)
        t += chapter["duration"]

    outro_lines = ["That is all six. Tell me in the comments how far you got.",
                   "And if you want more, there is a new puzzle waiting on my site."]
    outro_at = t
    outro = []
    for take in narrate(outro_lines, R.TEMP_DIR, R.FFMPEG_BIN):
        events.append((take["audio"], t, E.VOICE))
        outro.append({"start": round(t - outro_at, 3), "chunks": E.chunks(take["words"], take["duration"], size=8),
                      "duration": round(take["duration"] + 0.25, 3)})
        t += take["duration"] + 0.25
    t += 2.5
    marks.append((outro_at, "How far did you get?"))

    beat = R.TEMP_DIR / "long_beat.wav"
    R.generate_chess_beat(t, beat)
    events.append((R.load_wav_stereo_44k(beat), 0.0, 0.25))  # quieter than in the shorts: long listening

    E.PUBLIC.mkdir(exist_ok=True)
    E.mix(events, t, E.PUBLIC / "long.wav")
    import shutil
    for name, folder in (("pieces", R.PIECES_DIR), ("fonts", R.FONTS_DIR), ("brand", ROOT / "assets" / "brand")):
        shutil.copytree(folder, E.PUBLIC / name, dirs_exist_ok=True)
    data = {"duration": round(t, 3), "introEnd": round(intro_end, 3), "intro": intro, "chapters": chapters,
            "outroAt": round(outro_at, 3), "outro": outro, "site": SITE,
            "finalRating": puzzles[-1]["rating"]}
    (E.PUBLIC / "long.json").write_text(json.dumps(data), encoding="utf-8")

    stamp = lambda s: f"{int(s) // 60}:{int(s) % 60:02d}"
    text = [f"{count} Checkmate Puzzles, Each Harder Than The Last", "",
            "Real positions from Lichess games. Pause, solve, then check your answer.", f"More free puzzles: https://{SITE}", ""]
    text += [f"{stamp(at)} {name}" for at, name in marks]
    text += ["", "Puzzles: " + ", ".join(f"lichess.org/training/{p['id']}" for p in puzzles), "#chess #chesspuzzles #checkmate"]
    (ROOT / "output" / "long_description.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    print(f"Exported {len(chapters)} puzzles, {t:.0f}s")


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:]))
