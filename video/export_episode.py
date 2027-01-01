"""Turn an episode JSON into the data the Remotion composition draws.

  ..\\.venv\\Scripts\\python.exe export_episode.py ..\\episodes\\X.json

Writes public/episode.json (positions, timings, captions) and public/episode.wav (voice + SFX).
Voice, timing and chess verification are reused from the live renderer, which is not modified.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import chess  # noqa: E402

import render_publish_reel as R  # noqa: E402
from generate_episode import analyze_and_verify_game, ensure_format_metadata  # noqa: E402

PUBLIC = HERE / "public"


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


def main(src: Path) -> None:
    ep = json.loads(src.read_text(encoding="utf-8"))
    ensure_format_metadata(ep)
    ok, reason, _ = analyze_and_verify_game(ep, require_climax=False)
    if not ok:
        raise SystemExit(f"Episode failed board verification: {reason}")

    board = chess.Board(ep["initial_fen"]) if ep.get("initial_fen") else chess.Board()
    pieces = initial_pieces(board)
    start = list(pieces.values())
    sfx = R.generate_studio_sfx()
    events: list[tuple[Path, float]] = []
    scenes, t = [], 0.0

    for idx, st in enumerate(ep["steps"]):
        wav, words = asyncio.run(R.synth_step_with_words(st["narration"],
                                                         is_dramatic=st.get("badge") in ("!!", "??", "#")))
        spoken = R.audio_duration_sec(wav)
        if st.get("is_puzzle_prompt"):
            dur = max(2.9, spoken + 1.1)
        elif idx == len(ep["steps"]) - 1:
            dur = spoken + 1.1
        else:
            dur = spoken + 0.1
        events.append((wav, t))

        ucis = []
        if not (st.get("is_cold_open") or st.get("is_vs_intro") or st.get("is_puzzle_prompt")):
            ucis = st.get("fast_chain") or ([st["uci"]] if st.get("uci") else [])
        plies = []
        gap = min(0.55, (dur - 0.3) / max(1, len(ucis)))
        for i, u in enumerate(ucis):
            info = apply(board, pieces, chess.Move.from_uci(u))
            info["at"] = round(0.12 + i * gap, 3)
            plies.append(info)
            name = "mate" if info["mate"] else "capture" if info["capture"] else f"move_{i % 2}"
            events.append((sfx[name], t + info["at"] + 0.2))

        scene = {"start": round(t, 3), "duration": round(dur, 3), "plies": plies,
                 "chunks": R.build_karaoke_chunks(words, st["narration"], spoken),
                 "accent": st.get("accent", [46, 238, 224]), "badge": st.get("badge"),
                 "label": st.get("label", ""), "evalFrac": st.get("eval_frac"),
                 "arrows": [[chess.parse_square(a[0]), chess.parse_square(a[1]), a[2][:3]]
                            for a in st.get("arrows") or []],
                 "coldOpen": None}
        if st.get("is_cold_open"):
            peek, last, _arrows, chk = R.precompute_cold_open_snapshot(ep)
            scene["coldOpen"] = {"pieces": list(initial_pieces(peek).values()), "checkSquare": chk,
                                 "to": last.to_square if last else None}
        scenes.append(scene)
        t += dur

    PUBLIC.mkdir(exist_ok=True)
    beat = R.TEMP_DIR / "chess_beat.wav"
    R.generate_chess_beat(t, beat)
    R.mix_stereo_events_to_wav([(beat, 0.0)] + events, t, PUBLIC / "episode.wav")
    shutil.copytree(R.PIECES_DIR, PUBLIC / "pieces", dirs_exist_ok=True)
    shutil.copytree(R.FONTS_DIR, PUBLIC / "fonts", dirs_exist_ok=True)
    data = {"duration": round(t, 3), "flip": ep.get("hero_side") == "black",
            "title": ep["header_title"], "kicker": ep["format_badge"], "start": start, "scenes": scenes}
    (PUBLIC / "episode.json").write_text(json.dumps(data), encoding="utf-8")
    print(f"Exported {len(scenes)} scenes, {t:.1f}s")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
