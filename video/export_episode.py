"""Turn an episode JSON into the data the Remotion composition draws.

  ..\\.venv\\Scripts\\python.exe export_episode.py ..\\episodes\\X.json

Writes public/episode.json (positions, timings, captions) and public/episode_ig.wav / _yt.wav (voice + SFX).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]

import chess  # noqa: E402
import numpy as np  # noqa: E402

import render_publish_reel as R  # noqa: E402
from generate_episode import AVAILABLE_PLAYERS, analyze_and_verify_game, ensure_format_metadata  # noqa: E402
from narration import SR, narrate  # noqa: E402

PUBLIC = HERE / "public"
COUNT = 0.7  # seconds per countdown number
HOLD = 1.9   # the final position stays on screen while the follow reminder shows
STRIP = 1.3  # extra time for the short "free puzzles" line when there is no end card
CARD = 2.3   # free puzzles + workbook end card
VOICE, SFX, BEAT = 1.0, 0.55, 0.55
# said out loud over the end of every video; only the place of the link differs
PROMO = {"ig": "Follow for more. Free puzzles and this week's workbook are at the link in my bio.",
         "yt": "Subscribe for more. Free puzzles and this week's workbook are linked on my channel."}


def delivery(index: int, step: dict, count: int) -> str:
    """How a Fish Audio voice should say this line (the free voice ignores it)."""
    if index == 0 or step.get("is_puzzle_prompt"):
        return "[curious]"
    if step.get("role") == "strike":
        return "[slightly excited]"
    return "[delighted]" if index == count - 1 else "[calm]"


def player(ep: dict, side: str) -> dict | None:
    custom = ep.get(f"{side}_player_custom")
    known = AVAILABLE_PLAYERS.get(ep.get(f"{side}_player"), {})
    if isinstance(custom, dict) and custom.get("name"):
        # a custom opponent never borrows another player's photo
        return {"name": custom["name"], "avatar": known.get("avatar") if known.get("name", "?") in custom["name"] else None}
    return {"name": known["name"], "avatar": known["avatar"]} if known else None


def latest_workbook() -> str | None:
    """Title of the newest published workbook for the end card."""
    try:
        drop = json.loads((ROOT / "drops" / "published.json").read_text(encoding="utf-8"))["drops"][-1]["id"]
        return json.loads((ROOT / "drops" / f"{drop}.meta.json").read_text(encoding="utf-8"))["title"]
    except (OSError, ValueError, KeyError, IndexError):
        return None


def initial_pieces(board: chess.Board) -> dict[int, dict]:
    return {sq: {"id": f"{p.symbol()}{sq}", "code": ("w" if p.color else "b") + p.symbol().upper(),
                 "sq": sq} for sq, p in board.piece_map().items()}


def apply(board: chess.Board, pieces: dict[int, dict], mv: chess.Move) -> dict:
    """Push mv and move the piece records with it, so every piece keeps its id for animation."""
    info = {"from": mv.from_square, "to": mv.to_square, "san": board.san(mv),
            "capture": board.is_capture(mv)}
    if board.is_en_passant(mv):
        pieces.pop(mv.to_square + (-8 if board.turn else 8))
    rook = None
    if board.is_castling(mv):
        rank = chess.square_rank(mv.from_square)
        short = chess.square_file(mv.to_square) > 4
        rook = (chess.square(7 if short else 0, rank), chess.square(5 if short else 3, rank))
    rec = dict(pieces.pop(mv.from_square), sq=mv.to_square)
    if mv.promotion:
        rec["code"] = rec["code"][0] + chess.piece_symbol(mv.promotion).upper()
    pieces[mv.to_square] = rec
    if rook:
        pieces[rook[1]] = dict(pieces.pop(rook[0]), sq=rook[1])
    board.push(mv)
    info["check"] = board.is_check()
    info["mate"] = board.is_checkmate()
    info["checkSquare"] = board.king(board.turn) if board.is_check() else None
    info["pieces"] = list(pieces.values())
    return info


def chunks(words: list[dict], duration: float, size: int = 3) -> list[dict]:
    """Phrases split at punctuation, then into even groups of about three words (no lone last word)."""
    phrases: list[list[dict]] = [[]]
    for w in words:
        if phrases[-1] and phrases[-1][-1]["disp"][-1] in ".,!?:;":
            phrases.append([])
        phrases[-1].append(w)
    groups: list[list[dict]] = []
    for p in phrases:
        k = max(1, round(len(p) / size))
        cuts = [round(i * len(p) / k) for i in range(k + 1)]
        groups += [p[a:b] for a, b in zip(cuts, cuts[1:])]
    return [{"start": round(g[0]["start"], 3),
             "end": round(groups[i + 1][0]["start"] if i + 1 < len(groups) else duration, 3),
             "tokens": [{"disp": w["disp"], "offset": round(w["start"], 3)} for w in g]}
            for i, g in enumerate(groups)]


def mix(events: list[tuple[np.ndarray, float, float]], total: float, out: Path) -> None:
    buf = np.zeros((int(total * SR) + 1, 2), dtype=np.float32)
    for clip, at, gain in events:
        i = int(at * SR)
        n = min(len(clip), len(buf) - i)
        if n > 0:
            buf[i:i + n] += clip[:n] * gain
    # -14 LUFS is the level Instagram and YouTube play back at
    subprocess.run([R.FFMPEG_BIN, "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-",
                    "-af", "loudnorm=I=-14:TP=-1.5:LRA=9", "-ar", str(SR), str(out)], input=buf.tobytes(), check=True)


def main(src: Path) -> None:
    ep = json.loads(src.read_text(encoding="utf-8"))
    ensure_format_metadata(ep)
    ok, reason, _ = analyze_and_verify_game(ep, require_climax=False)
    if not ok:
        raise SystemExit(f"Episode failed board verification: {reason}")

    board = chess.Board(ep["initial_fen"]) if ep.get("initial_fen") else chess.Board()
    pieces = initial_pieces(board)
    start = list(pieces.values())
    sfx = {k: R.load_wav_stereo_44k(p) for k, p in R.generate_studio_sfx().items()}
    takes = narrate([s["narration"] for s in ep["steps"]], R.TEMP_DIR, R.FFMPEG_BIN,
                    [delivery(i, s, len(ep["steps"])) for i, s in enumerate(ep["steps"])])
    promos = {p: narrate([line], R.TEMP_DIR, R.FFMPEG_BIN, ["[friendly]"])[0]["audio"] for p, line in PROMO.items()}
    outro = (ep.get("experiment") or {}).get("outro", "card")
    events: list[tuple[np.ndarray, float, float]] = []
    scenes, t, follow_at = [], 0.0, 0.0

    for idx, (st, take) in enumerate(zip(ep["steps"], takes)):
        last = idx == len(ep["steps"]) - 1
        dur, countdown = take["duration"], None
        if st.get("is_puzzle_prompt"):
            # the clock starts while the question is still being asked
            countdown = round(max(0.15, dur - 1.0), 3)
            dur = countdown + 3 * COUNT
            events += [(sfx[f"tick_{i % 2}"], t + countdown + i * COUNT, SFX) for i in range(3)]
        events.append((take["audio"], t, VOICE))
        if st.get("is_cold_open"):
            events.append((sfx["zoom"], t + max(0.0, dur - 0.2), SFX * 0.6))

        ucis = []
        if not (st.get("is_cold_open") or st.get("is_vs_intro") or st.get("is_puzzle_prompt")):
            ucis = st.get("fast_chain") or ([st["uci"]] if st.get("uci") else [])
        plies, label = [], ""
        # several moves are spread over the sentence, but never slower than one every 0.5 s
        gap = min(0.5, max(0.2, (dur - 0.35) / max(1, len(ucis))))
        for i, u in enumerate(ucis):
            mv = chess.Move.from_uci(u)
            label = f"{board.fullmove_number}{'.' if board.turn else '...'} {board.san(mv)}"
            info = apply(board, pieces, mv)
            info["at"] = round(0.06 + i * gap, 3)
            plies.append(info)
            name = "mate" if info["mate"] else "capture" if info["capture"] else f"move_{i % 2}"
            events.append((sfx[name], t + info["at"] + 0.14, SFX))
            if info["check"] and not info["mate"]:
                events.append((sfx["check"], t + info["at"] + 0.17, SFX * 0.6))
        if plies:
            dur = max(dur, plies[-1]["at"] + 0.45)
        if last:
            follow_at = t + max(0.9, dur - 0.5)
            dur = follow_at - t + HOLD + (0 if outro == "card" else STRIP)

        scene = {"start": round(t, 3), "duration": round(dur, 3), "plies": plies,
                 "chunks": chunks(take["words"], take["duration"]),
                 "badge": st.get("badge"), "label": label, "evalFrac": st.get("eval_frac"),
                 "arrows": [[chess.parse_square(a[0]), chess.parse_square(a[1])] for a in st.get("arrows") or []],
                 "coldOpen": None, "intro": bool(st.get("is_vs_intro")), "countdown": countdown}
        if st.get("is_cold_open"):
            peek, mv, _arrows, chk = R.precompute_cold_open_snapshot(ep)
            scene["coldOpen"] = {"pieces": list(initial_pieces(peek).values()), "checkSquare": chk,
                                 "to": mv.to_square if mv else None}
        scenes.append(scene)
        t += dur

    card_at = round(t, 3) if outro == "card" else None
    if card_at is not None:
        events.append((sfx["intro"], t, SFX * 0.7))
        t += CARD
    promo_at = follow_at + 0.6  # right after the last sentence, while the follow button is tapped
    end = promo_at + max(len(a) for a in promos.values()) / SR + 0.35
    if end > t:
        if card_at is None:
            scenes[-1]["duration"] = round(scenes[-1]["duration"] + end - t, 3)
        t = end
    beat = R.TEMP_DIR / "chess_beat.wav"
    R.generate_chess_beat(t, beat)
    events.append((R.load_wav_stereo_44k(beat), 0.0, BEAT))

    PUBLIC.mkdir(exist_ok=True)
    for platform, clip in promos.items():
        mix(events + [(clip, promo_at, VOICE)], t, PUBLIC / f"episode_{platform}.wav")
    for name, folder in (("pieces", R.PIECES_DIR), ("fonts", R.FONTS_DIR), ("avatars", R.AVATARS_DIR), ("brand", ROOT / "assets" / "brand")):
        shutil.copytree(folder, PUBLIC / name, dirs_exist_ok=True)
    players = None
    if ep["format"] == "GM_LEGEND":
        white, black = player(ep, "white"), player(ep, "black")
        if white and black:
            players = {"white": white, "black": black}
    data = {"players": players, "duration": round(t, 3), "flip": ep.get("hero_side") == "black",
            "title": ep.get("header_title") or ep["title"], "tag": ep.get("header_tag", ""), "count": COUNT,
            "puzzle": ep["format"] == "TACTICAL_PUZZLE", "followAt": round(follow_at, 3), "cardAt": card_at,
            "workbook": latest_workbook(), "start": start, "scenes": scenes}
    (PUBLIC / "episode.json").write_text(json.dumps(data), encoding="utf-8")
    print(f"Exported {len(scenes)} scenes, {t:.1f}s")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
