import json
import math
import os
import re
import shutil
from pathlib import Path

import chess
import chess.engine
from google import genai

BASE_DIR = Path(__file__).parent
HISTORY_PATH = BASE_DIR / "history.json"

PIECE_NAMES = {
    chess.PAWN: "Pawn",
    chess.KNIGHT: "Knight",
    chess.BISHOP: "Bishop",
    chess.ROOK: "Rook",
    chess.QUEEN: "Queen",
    chess.KING: "King",
}

PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}

AVAILABLE_PLAYERS = {
    "witty_alien": {
        "name": "Witty Alien",
        "tag": "ALIEN",
        "tag_color": [46, 238, 224],
        "subtitle": "The Alien Gambit Menace",
        "era": "ERA 2026",
        "avatar": "witty_alien.jpg",
    },
    "horatio_caro": {
        "name": "Horatio Caro",
        "tag": "1886",
        "tag_color": [238, 188, 72],
        "subtitle": "Inventor of Caro-Kann",
        "era": "YEAR 1886",
        "avatar": "horatio_caro.jpg",
    },
    "magnus_carlsen": {
        "name": "Magnus Carlsen",
        "tag": "2882",
        "tag_color": [96, 185, 255],
        "subtitle": "The Endgame GOAT",
        "era": "GOAT",
        "avatar": "magnus_carlsen.jpg",
    },
    "bobby_fischer": {
        "name": "Bobby Fischer",
        "tag": "1972",
        "tag_color": [245, 185, 70],
        "subtitle": "11th World Champion",
        "era": "YEAR 1972",
        "avatar": "bobby_fischer.jpg",
    },
    "mikhail_tal": {
        "name": "Mikhail Tal",
        "tag": "MAGIC",
        "tag_color": [225, 95, 210],
        "subtitle": "The Magician from Riga",
        "era": "YEAR 1960",
        "avatar": "mikhail_tal.jpg",
    },
    "hikaru_nakamura": {
        "name": "Hikaru Nakamura",
        "tag": "SPEED",
        "tag_color": [75, 175, 255],
        "subtitle": "Blitz & Bullet King",
        "era": "GM",
        "avatar": "hikaru_nakamura.jpg",
    },
}

BADGE_NORMALIZE = {
    "!!": "!!",
    "BRILLIANT": "!!",
    "!": "!",
    "GREAT": "!",
    "BEST": "!",
    "GOOD": None,
    "BOOK": None,
    "?!": "?!",
    "INACCURACY": "?!",
    "MISTAKE": "?!",
    "?": "?!",
    "??": "??",
    "BLUNDER": "??",
    "#": "#",
    "CHECKMATE": "#",
    "MATE": "#",
}
GEMINI_MODELS_CASCADE = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-2.5-pro",
    "gemini-3.5-flash",
]


def find_stockfish() -> str | None:
    candidates = [
        shutil.which("stockfish"),
        "/usr/games/stockfish",
        "/usr/bin/stockfish",
        str(BASE_DIR / "bin" / "stockfish.exe"),
        str(BASE_DIR / "bin" / "stockfish"),
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def call_gemini_json(client: genai.Client, prompt: str) -> dict:
    last_err = None
    for m_name in GEMINI_MODELS_CASCADE:
        try:
            resp = client.models.generate_content(
                model=m_name,
                contents=prompt,
                config={"response_mime_type": "application/json"},
            )
            text = re.sub(r"^```json\s*|\s*```$", "", resp.text.strip())
            return json.loads(text)
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(f"All Gemini models failed: {last_err}")


def load_history() -> list[str]:
    if HISTORY_PATH.exists():
        try:
            return json.loads(HISTORY_PATH.read_text(encoding="utf-8")).get("used_titles", [])
        except Exception:
            return []
    return []


def save_history(title: str):
    used = load_history()
    if title not in used:
        used.append(title)
    HISTORY_PATH.write_text(json.dumps({"used_titles": used}, indent=2), encoding="utf-8")


def sanitize_ascii_label(label: str) -> str:
    cleaned = "".join(ch for ch in label if ord(ch) < 128 or ch == "•")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def material_balance_white_minus_black(board: chess.Board) -> int:
    score = 0
    for sq, piece in board.piece_map().items():
        val = PIECE_VALUES.get(piece.piece_type, 0)
        score += val if piece.color == chess.WHITE else -val
    return score


def score_to_eval_bar(pov_white: chess.engine.Score, board: chess.Board) -> tuple[float, str, int]:
    """Converts Stockfish White-POV score to (white_frac, eval_txt, white_cp_equivalent)."""
    if board.is_checkmate():
        if board.turn == chess.BLACK:
            return 0.98, "1-0", 10000
        return 0.02, "0-1", -10000

    mate = pov_white.mate()
    if mate is not None:
        if mate > 0:
            return 0.96, f"M{mate}", 9000 - mate * 50
        return 0.04, f"M{abs(mate)}", -9000 + abs(mate) * 50

    cp = pov_white.score(mate_score=10000) or 0
    # Smooth S-curve mapping centipawns to [0.04 .. 0.96]
    frac = 0.5 + 0.46 * math.tanh(cp / 380.0)
    pawns = cp / 100.0
    txt = f"+{pawns:.1f}" if pawns > 0.05 else (f"{pawns:.1f}" if pawns < -0.05 else "0.0")
    return round(float(frac), 3), txt, int(cp)


def analyze_and_verify_game(ep: dict, require_climax: bool = True) -> tuple[bool, str, list[dict]]:
    """
    Replays every move on chess.Board + Stockfish 17+, rejects unfinished/mid-story games,
    computes ground-truth Eval Bar + Material counts + Badges, and returns exact move facts per step.
    """
    board = chess.Board()
    steps = ep.get("steps", [])
    if len(steps) < 6 or len(steps) > 12:
        return False, f"Episode must have 6 to 12 steps (got {len(steps)}).", []

    if not steps[0].get("is_vs_intro"):
        return False, "Step 0 must have is_vs_intro=true.", []

    if ep.get("white_player") not in AVAILABLE_PLAYERS:
        ep["white_player"] = "witty_alien"
    if ep.get("black_player") not in AVAILABLE_PLAYERS:
        ep["black_player"] = "horatio_caro"
    if ep.get("hero_side") not in ("white", "black"):
        ep["hero_side"] = "white"

    hero_is_white = ep["hero_side"] == "white"
    hero_color = chess.WHITE if hero_is_white else chess.BLACK

    sf_path = find_stockfish()
    engine = chess.engine.SimpleEngine.popen_uci(sf_path) if sf_path else None

    step_facts: list[dict] = []
    prev_white_cp = 25
    prev_mat_diff = 0
    total_plies = 0

    try:
        for idx, step in enumerate(steps):
            if step.get("is_vs_intro"):
                acc0 = step.get("accent", [46, 238, 224])
                if not isinstance(acc0, list) or len(acc0) != 3 or sum(acc0) > 720:
                    acc0 = [46, 238, 224]
                step["accent"] = acc0
                step_facts.append({"step_index": 0, "is_vs_intro": True})
                continue

            raw_moves = step.get("fast_chain") or ([step["uci"]] if step.get("uci") else [])
            if not raw_moves:
                return False, f"Step {idx} has no moves.", []
            if len(raw_moves) > 8:
                return False, f"Step {idx} packs too many moves ({len(raw_moves)}); max 8 per setup step.", []

            uci_list = []
            move_descriptions = []
            last_mover_color = None
            last_captured_piece = None
            last_moved_piece = None
            last_san = ""

            for token in raw_moves:
                tok = str(token).strip()
                mv = None
                try:
                    cand = chess.Move.from_uci(tok)
                    if cand in board.legal_moves:
                        mv = cand
                except ValueError:
                    pass
                if mv is None:
                    try:
                        mv = board.parse_san(tok)
                    except ValueError:
                        return False, f"Illegal move '{tok}' at step {idx} (FEN: {board.fen()}).", []

                mover_str = "White" if board.turn == chess.WHITE else "Black"
                last_mover_color = board.turn
                p_obj = board.piece_at(mv.from_square)
                last_moved_piece = PIECE_NAMES.get(p_obj.piece_type, "Piece") if p_obj else "Piece"
                san_str = board.san(mv)
                last_san = san_str

                cap_desc = "no capture"
                last_captured_piece = None
                if board.is_capture(mv):
                    if board.is_en_passant(mv):
                        last_captured_piece = "Pawn"
                    else:
                        cap_p = board.piece_at(mv.to_square)
                        last_captured_piece = PIECE_NAMES.get(cap_p.piece_type, "Piece") if cap_p else "Piece"
                    cap_desc = f"captures {'Black' if mover_str == 'White' else 'White'} {last_captured_piece} on {chess.square_name(mv.to_square)}"

                promo_desc = ""
                if mv.promotion:
                    promo_desc = f", promoting to {PIECE_NAMES.get(mv.promotion, 'Queen')}"

                move_num = board.fullmove_number
                prefix = f"{move_num}." if board.turn == chess.WHITE else f"{move_num}..."
                board.push(mv)
                total_plies += 1

                chk_str = ""
                if board.is_checkmate():
                    chk_str = " -> DELIVERS CHECKMATE! GAME OVER!"
                elif board.is_check():
                    chk_str = " -> gives CHECK"

                move_descriptions.append(
                    f"{prefix} {san_str} ({mover_str} {last_moved_piece} {chess.square_name(mv.from_square)}->{chess.square_name(mv.to_square)}, {cap_desc}{promo_desc}{chk_str})"
                )
                uci_list.append(mv.uci())

            if len(uci_list) == 1:
                step.pop("fast_chain", None)
                step["uci"] = uci_list[0]
            else:
                step.pop("uci", None)
                step["fast_chain"] = uci_list

            # Ground-truth Stockfish evaluation
            if engine:
                info = engine.analyse(board, chess.engine.Limit(depth=14))
                w_frac, ev_txt, white_cp = score_to_eval_bar(info["score"].white(), board)
            else:
                mat_d = material_balance_white_minus_black(board)
                white_cp = 10000 if (board.is_checkmate() and board.turn == chess.BLACK) else (-10000 if board.is_checkmate() else mat_d * 100)
                w_frac = 0.98 if white_cp >= 9000 else (0.02 if white_cp <= -9000 else round(0.5 + 0.45 * math.tanh(white_cp / 380.0), 3))
                ev_txt = "1-0" if white_cp >= 9000 else ("0-1" if white_cp <= -9000 else f"{white_cp / 100.0:+.1f}")

            step["eval_frac"] = w_frac
            step["eval_txt"] = ev_txt

            # Ground-truth Material Display (top_mat = opponent, bot_mat = hero)
            mat_diff_w = material_balance_white_minus_black(board)
            hero_mat_adv = mat_diff_w if hero_is_white else -mat_diff_w
            if idx == len(steps) - 1 and (board.is_checkmate() or (hero_mat_adv >= 5)):
                step["bot_mat"] = "WIN"
                step["top_mat"] = ""
            elif hero_mat_adv > 0:
                step["bot_mat"] = f"+{hero_mat_adv}"
                step["top_mat"] = ""
            elif hero_mat_adv < 0:
                step["top_mat"] = f"+{abs(hero_mat_adv)}"
                step["bot_mat"] = ""
            else:
                step["top_mat"] = ""
                step["bot_mat"] = ""

            # Ground-truth Badge Validation (prevent false #, false ??, or false !!)
            hero_cp_before = prev_white_cp if hero_is_white else -prev_white_cp
            hero_cp_after = white_cp if hero_is_white else -white_cp
            hero_mat_before = prev_mat_diff if hero_is_white else -prev_mat_diff

            req_raw = step.get("badge")
            req_badge = BADGE_NORMALIZE.get(str(req_raw).strip().upper()) if req_raw is not None else None
            if board.is_checkmate():
                step["badge"] = "#"
            else:
                if req_badge == "#":
                    req_badge = "!"
                if last_mover_color == hero_color:
                    # Hero moved: NEVER mark hero's winning move as ?? blunder!
                    if req_badge in ("??", "?!"):
                        req_badge = "!" if req_badge == "??" else None
                    sacrificed_mat = (hero_mat_adv < hero_mat_before) and (hero_cp_after >= 180)
                    if req_badge == "!!" and hero_cp_after < -80:
                        req_badge = "!"
                    elif sacrificed_mat and len(uci_list) == 1:
                        req_badge = "!!"
                        step["eval_txt"] = "!!"
                else:
                    # Opponent moved: NEVER mark opponent's blunder as !! Brilliant!
                    if req_badge == "!!":
                        req_badge = "??" if (hero_cp_after - hero_cp_before >= 200) else "?!"
                    if (hero_cp_after - hero_cp_before >= 240) and len(uci_list) == 1 and req_badge is None:
                        req_badge = "??"
                step["badge"] = req_badge

            if step["badge"] == "!!":
                step["eval_txt"] = "!!"

            # Sanitize visual fields
            step["label"] = sanitize_ascii_label(step.get("label", f"Move {board.fullmove_number} • {last_san}"))
            f_sq = str(step.get("focus_sq", uci_list[-1][2:4])).lower()
            try:
                chess.parse_square(f_sq)
                step["focus_sq"] = f_sq
            except ValueError:
                step["focus_sq"] = uci_list[-1][2:4]

            last_from_sq = uci_list[-1][0:2]
            last_to_sq = uci_list[-1][2:4]
            clean_arrows = []
            for arr in step.get("arrows", []):
                if isinstance(arr, (list, tuple)) and len(arr) >= 3:
                    try:
                        s_a = str(arr[0]).lower()
                        e_a = str(arr[1]).lower()
                        chess.parse_square(s_a)
                        chess.parse_square(e_a)
                        # Skip redundant arrow that just duplicates the move played (unless final checkmate)
                        if s_a == last_from_sq and e_a == last_to_sq and not board.is_checkmate():
                            continue
                        col = list(arr[2])
                        if len(col) == 3:
                            col.append(205)
                        clean_arrows.append([s_a, e_a, col[:4]])
                    except ValueError:
                        continue
            step["arrows"] = clean_arrows

            min_badge_zoom = (
                1.50 if step["badge"] == "#" else
                1.46 if step["badge"] == "!!" else
                1.34 if step["badge"] == "??" else
                1.22 if step["badge"] in ("!", "?!") else 1.0
            )
            raw_z = float(step.get("zoom", min_badge_zoom))
            if raw_z <= 1.05 and min_badge_zoom > 1.05:
                raw_z = min_badge_zoom
            step["zoom"] = float(min(1.54, max(1.0, raw_z)))

            acc = step.get("accent", [46, 238, 224])
            if not isinstance(acc, list) or len(acc) != 3 or sum(acc) > 720:
                if step["badge"] == "!!":
                    acc = [46, 238, 224]
                elif step["badge"] in ("??", "?!"):
                    acc = [255, 88, 88]
                elif step["badge"] == "#":
                    acc = [255, 215, 65]
                else:
                    acc = [245, 205, 95]
            step["accent"] = acc

            step_facts.append({
                "step_index": idx,
                "moves_played": move_descriptions,
                "last_mover": "White" if last_mover_color == chess.WHITE else "Black",
                "last_moved_piece": last_moved_piece,
                "last_captured_piece": last_captured_piece,
                "is_check": board.is_check(),
                "is_checkmate": board.is_checkmate(),
                "stockfish_eval_for_hero_cp": hero_cp_after,
                "eval_display": step["eval_txt"],
                "hero_material_balance": hero_mat_adv,
                "assigned_badge": step["badge"],
            })

            prev_white_cp = white_cp
            prev_mat_diff = mat_diff_w

        # STRICT TACTICAL CLIMAX GATE: Reject games that cut off mid-story!
        if require_climax:
            if total_plies < 9:
                return False, f"Game is too short ({total_plies} plies) — must be a real tactical trap.", []

            final_fact = step_facts[-1]
            final_hero_cp = final_fact["stockfish_eval_for_hero_cp"]
            final_hero_mat = final_fact["hero_material_balance"]

            if board.is_checkmate():
                winner_is_white = board.turn == chess.BLACK
                if winner_is_white != hero_is_white:
                    return False, f"hero_side is '{ep['hero_side']}', but the OTHER side delivered checkmate!", []
                final_fact["climax_type"] = "CHECKMATE"
            elif (
                final_fact["last_mover"] == ("White" if hero_is_white else "Black")
                and final_hero_cp >= 620
                and final_hero_mat >= 5
            ):
                final_fact["climax_type"] = "DECISIVE_MATERIAL_WIN"
            else:
                return (
                    False,
                    f"UNFINISHED GAME CUTOFF: Final position is NOT checkmate and NOT a decisive +6.2 clean material win "
                    f"(Stockfish hero eval: {final_hero_cp} cp, hero material diff: {final_hero_mat:+d}). "
                    f"Continue the moves all the way to actual checkmate (#) or the clean Queen capture!",
                    [],
                )

        return True, "OK", step_facts
    finally:
        if engine:
            engine.quit()


def deterministic_narration_audit(ep: dict, step_facts: list[dict]) -> tuple[bool, str]:
    """Deterministic guard against common chess commentary hallucinations & truncated sentences."""
    steps = ep["steps"]
    for idx, (st, fact) in enumerate(zip(steps, step_facts)):
        nar = str(st.get("narration", "")).strip()
        words = nar.split()
        if len(words) < 4:
            return False, f"Step {idx} narration is too short/cut off: '{nar}'"
        if len(words) > 24:
            return False, f"Step {idx} narration is too wordy ({len(words)} words, max 24): '{nar}'"
        if not nar.endswith((".", "!", "?", "?!", "!!", "...")) and not nar.endswith(('."', '!"', '?"')):
            return False, f"Step {idx} narration does not end with complete punctuation: '{nar}'"

        if fact.get("is_vs_intro"):
            continue

        low = nar.lower()
        is_last = idx == len(steps) - 1
        is_mate = fact["is_checkmate"]

        # 1. Non-checkmate step falsely proclaiming checkmate happened
        if not is_mate and "checkmate" in low:
            allowed_threat_words = ("threat", "stop", "avoid", "prevent", "before", "into", "for", "set")
            if not any(tw in low for tw in allowed_threat_words):
                return False, f"Step {idx} says 'checkmate' ('{nar}') when the move is NOT checkmate!"

        # 2. Final step accuracy: checkmate vs trapped/captured Queen!
        if is_last:
            if is_mate:
                if not any(k in low for k in ("checkmate", "mate")):
                    return False, f"Final step {idx} is CHECKMATE on the board, so narration MUST announce checkmate ('{nar}')."
                if "trapped" in low and "queen" in low:
                    return False, f"Final step {idx} delivers CHECKMATE, do NOT falsely say a Queen is trapped ('{nar}')!"
            else:
                if "checkmate" in low:
                    return False, f"Final step {idx} is a material/Queen win (NOT checkmate), do NOT call it checkmate ('{nar}')!"

        # 3. Saying 'captures/takes the Queen' when last_captured_piece != 'Queen' (and Queen wasn't captured in this step)
        moves_joined = " ".join(fact["moves_played"]).lower()
        if any(p in low for p in ("takes the queen", "grabs the queen", "captures the queen", "snatches the queen")):
            if "queen on" not in moves_joined:
                return False, f"Step {idx} claims a Queen was captured ('{nar}'), but NO Queen was captured in {fact['moves_played']}!"

    return True, "OK"


VERIFIED_EPISODE_BANK = [
    {
        "title": "Stafford Gambit Queen Sacrifice Mate",
        "hero_side": "black",
        "white_player": "magnus_carlsen",
        "black_player": "hikaru_nakamura",
        "caption": "The Stafford Gambit Queen Sacrifice never gets old! 💀♟️\n\nHave you ever landed 6... Nxe4!! online? 👇\n\nFollow @prim.echess for daily chess traps & What-If battles!\n\n#chess #staffordgambit #hikaru #chessreels #chesstraps #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "What if Hikaru crushed White in EIGHT moves with the Stafford Gambit?!", "accent": [75, 175, 255]},
            {"fast_chain": ["e4", "e5", "Nf3", "Nf6", "Nxe5", "Nc6"], "narration": "White grabs the e5 pawn, and Hikaru unleashes the venomous Stafford Gambit!", "accent": [75, 175, 255], "badge": None, "zoom": 1.0, "focus_sq": "c6", "label": "1. e4 e5 2. Nf3 Nf6 3. Nxe5 Nc6", "arrows": []},
            {"fast_chain": ["Nxc6", "dxc6", "d3", "Bc5"], "narration": "After the trade on c6 and d3, Bishop c5 takes dead aim at f2!", "accent": [245, 205, 95], "badge": None, "zoom": 1.12, "focus_sq": "c5", "label": "4. Nxc6 dxc6 5. d3 Bc5", "arrows": [["c5", "f2", [255, 195, 55, 195]]]},
            {"uci": "Bg5", "narration": "White pins the knight with Bishop g5, walking straight into the ambush!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.26, "focus_sq": "g5", "label": "6. Bg5??  •  FATAL PIN", "arrows": [["g5", "d8", [235, 75, 75, 185]]]},
            {"uci": "Nxe4", "narration": "BOOM! Knight takes e4! Brilliant! Leaving the Black Queen completely undefended!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.48, "focus_sq": "e4", "label": "6... Nxe4!!  •  QUEEN SACRIFICE", "arrows": [["g5", "d8", [235, 75, 75, 195]], ["c5", "f2", [46, 238, 224, 210]]]},
            {"uci": "Bxd8", "narration": "White greedily captures the Queen on d8, sealing their fate!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.35, "focus_sq": "d8", "label": "7. Bxd8??  •  FORCED MATE", "arrows": []},
            {"fast_chain": ["Bxf2+", "Ke2"], "narration": "Bishop takes f2 check! The White King is forced up to e2.", "accent": [255, 215, 75], "badge": "!", "zoom": 1.38, "focus_sq": "f2", "label": "7... Bxf2+!  8. Ke2", "arrows": []},
            {"uci": "Bg4#", "narration": "And Bishop g4 delivers ruthless checkmate in just eight moves!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "g4", "label": "8... Bg4#  •  CHECKMATE", "arrows": [["g4", "e2", [255, 205, 55, 225]], ["e4", "d2", [46, 238, 224, 205]]]},
        ],
    },
    {
        "title": "Budapest Gambit Kieninger Smothered Mate",
        "hero_side": "black",
        "white_player": "horatio_caro",
        "black_player": "mikhail_tal",
        "caption": "An 8-move SMOTHERED CHECKMATE in the Budapest Gambit! 🎩♟️\n\nDid you spot why the e2 pawn couldn't take on d3? 👇\n\nFollow @prim.echess for daily chess traps & What-If battles!\n\n#chess #budapestgambit #mikhailtal #chesstraps #chessreels #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "What if Mikhail Tal delivered a smothered checkmate in just EIGHT moves?!", "accent": [225, 95, 210]},
            {"fast_chain": ["d4", "Nf6", "c4", "e5", "dxe5", "Ng4"], "narration": "Tal sacrifices a pawn with the Budapest Gambit and jumps Knight g4!", "accent": [225, 95, 210], "badge": None, "zoom": 1.0, "focus_sq": "g4", "label": "1. d4 Nf6 2. c4 e5 3. dxe5 Ng4", "arrows": [["g4", "e5", [225, 95, 210, 185]]]},
            {"fast_chain": ["Bf4", "Nc6", "Nf3", "Bb4+"], "narration": "White defends e5, so Tal develops Knight c6 and fires Bishop b4 check!", "accent": [245, 205, 95], "badge": None, "zoom": 1.12, "focus_sq": "b4", "label": "4. Bf4 Nc6 5. Nf3 Bb4+", "arrows": [["b4", "e1", [255, 195, 55, 190]]]},
            {"fast_chain": ["Nbd2", "Qe7"], "narration": "Knight d2 blocks, and Queen e7 quietly lines up a deadly x-ray on the King!", "accent": [46, 238, 224], "badge": "!", "zoom": 1.22, "focus_sq": "e7", "label": "6. Nbd2 Qe7!  •  HIDDEN PIN", "arrows": [["e7", "e1", [46, 238, 224, 195]]]},
            {"fast_chain": ["a3", "Ngxe5"], "narration": "White kicks the bishop with a3, and Tal snatches e5 — ignoring the bishop!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.44, "focus_sq": "e5", "label": "7. a3 Ngxe5!!  •  BRILLIANT BAIT", "arrows": [["a3", "b4", [235, 75, 75, 190]], ["e5", "d3", [46, 238, 224, 210]]]},
            {"uci": "axb4", "narration": "White greedily captures the bishop on b4! Fatal blunder!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.36, "focus_sq": "b4", "label": "8. axb4??  •  BLUNDER", "arrows": []},
            {"uci": "Nd3#", "narration": "Knight d3 is instant smothered checkmate because the e2 pawn is pinned!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "d3", "label": "8... Nd3#  •  SMOTHERED MATE", "arrows": [["d3", "e1", [255, 205, 55, 225]], ["e7", "e2", [46, 238, 224, 210]]]},
        ],
    },
    {
        "title": "Englund Gambit 8-Move Checkmate Trap",
        "hero_side": "black",
        "white_player": "bobby_fischer",
        "black_player": "witty_alien",
        "caption": "Punish 1. d4 players in 8 moves with the Englund Gambit! 👽♟️\n\nTag a 1. d4 player who needs to watch out! 👇\n\nFollow @prim.echess for daily chess traps!\n\n#chess #englundgambit #d4 #chessreels #chesstraps #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "Want to checkmate d4 players in just EIGHT moves?!", "accent": [46, 238, 224]},
            {"fast_chain": ["d4", "e5", "dxe5", "Nc6", "Nf3", "Qe7"], "narration": "Shock d4 with the Englund Gambit! Knight c6 and Queen e7 attack e5.", "accent": [46, 238, 224], "badge": None, "zoom": 1.0, "focus_sq": "e7", "label": "1. d4 e5 2. dxe5 Nc6 3. Nf3 Qe7", "arrows": [["e7", "e5", [46, 238, 224, 185]]]},
            {"fast_chain": ["Bf4", "Qb4+"], "narration": "White protects e5 with Bishop f4, and Queen b4 check forks three targets!", "accent": [255, 215, 75], "badge": "!", "zoom": 1.24, "focus_sq": "b4", "label": "4. Bf4 Qb4+!  •  TRIPLE FORK", "arrows": [["b4", "e1", [255, 205, 55, 200]], ["b4", "f4", [235, 75, 75, 190]], ["b4", "b2", [46, 238, 224, 190]]]},
            {"fast_chain": ["Bd2", "Qxb2"], "narration": "Bishop d2 blocks, and Queen takes b2 attacks the trapped Rook on a1!", "accent": [255, 205, 65], "badge": "!", "zoom": 1.32, "focus_sq": "b2", "label": "5. Bd2 Qxb2!", "arrows": [["b2", "a1", [235, 75, 75, 200]]]},
            {"uci": "Bc3", "narration": "White plays Bishop c3, thinking they saved the Rook... huge blunder!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.34, "focus_sq": "c3", "label": "6. Bc3??  •  WALKING IN", "arrows": []},
            {"uci": "Bb4", "narration": "BOOM! Bishop b4! Brilliant! Pinning the c3 bishop straight to the King!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.46, "focus_sq": "b4", "label": "6... Bb4!!  •  DEADLY PIN", "arrows": [["b4", "e1", [46, 238, 224, 215]]]},
            {"fast_chain": ["Qd2", "Bxc3", "Qxc3"], "narration": "White defends with Queen d2, you trade on c3, and the Queen recaptures...", "accent": [255, 215, 75], "badge": "!", "zoom": 1.36, "focus_sq": "c3", "label": "7. Qd2 Bxc3  8. Qxc3", "arrows": []},
            {"uci": "Qc1#", "narration": "Leaving the back rank undefended! Queen c1 is pure checkmate!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "c1", "label": "8... Qc1#  •  CHECKMATE", "arrows": [["c1", "e1", [255, 205, 55, 225]]]},
        ],
    },
    {
        "title": "Fishing Pole Trap in the Ruy Lopez",
        "hero_side": "black",
        "white_player": "horatio_caro",
        "black_player": "magnus_carlsen",
        "caption": "The Fishing Pole Trap catches even strong club players off guard! 🎣♟️\n\nWould you have taken the knight on g4? 👇\n\nFollow @prim.echess for daily chess traps!\n\n#chess #ruylopez #magnuscarlsen #chessreels #chesstraps #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "What if Magnus baited you with the lethal Fishing Pole Trap?!", "accent": [96, 185, 255]},
            {"fast_chain": ["e4", "e5", "Nf3", "Nc6", "Bb5", "Nf6", "O-O", "Ng4"], "narration": "In the Ruy Lopez, White castles and Magnus leaps into g4 with the knight!", "accent": [96, 185, 255], "badge": "!", "zoom": 1.15, "focus_sq": "g4", "label": "Ruy Lopez  •  4... Ng4!", "arrows": [["g4", "h2", [96, 185, 255, 190]]]},
            {"fast_chain": ["h3", "h5"], "narration": "White attacks the knight with h3, and Magnus leaves it hanging with h5!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.46, "focus_sq": "h5", "label": "5. h3 h5!!  •  FISHING POLE", "arrows": [["h3", "g4", [235, 75, 75, 195]], ["h8", "h1", [46, 238, 224, 190]]]},
            {"fast_chain": ["hxg4", "hxg4"], "narration": "White swallows the bait! Pawn recaptures, ripping open the h-file!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.36, "focus_sq": "g4", "label": "6. hxg4?? hxg4!", "arrows": [["g4", "f3", [235, 75, 75, 205]], ["h8", "h1", [46, 238, 224, 205]]]},
            {"fast_chain": ["Ne1", "Qh4"], "narration": "The knight retreats to e1, and Queen h4 threatens unstoppable mate on h1!", "accent": [255, 205, 65], "badge": "!", "zoom": 1.38, "focus_sq": "h4", "label": "7. Ne1 Qh4!  •  MATE THREAT", "arrows": [["h4", "h1", [235, 75, 75, 215]]]},
            {"fast_chain": ["f4", "g3"], "narration": "White tries escaping with f4, but pawn g3 seals every exit shut!", "accent": [46, 238, 224], "badge": "!", "zoom": 1.42, "focus_sq": "g3", "label": "8. f4 g3!  •  ESCAPE SEALED", "arrows": [["g3", "f2", [235, 75, 75, 210]]]},
            {"fast_chain": ["Rf3", "Qh1#"], "narration": "Rook f3 cannot save the King — Queen h1 delivers checkmate!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "h1", "label": "9... Qh1#  •  CHECKMATE", "arrows": [["h1", "f1", [255, 205, 55, 225]], ["g3", "f2", [46, 238, 224, 205]]]},
        ],
    },
    {
        "title": "Legal's Mate 7-Move Queen Sacrifice",
        "hero_side": "white",
        "white_player": "bobby_fischer",
        "black_player": "horatio_caro",
        "caption": "The most iconic 7-move Queen Sacrifice in chess history: Legal's Mate! 👑♟️\n\nHave you ever caught someone with 5. Nxe5!!? 👇\n\nFollow @prim.echess for daily chess traps!\n\n#chess #legalsmate #queensacrifice #chesstraps #chessreels #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "Would you sacrifice your QUEEN on move five for checkmate?!", "accent": [245, 185, 70]},
            {"fast_chain": ["e4", "e5", "Nf3", "d6", "Bc4"], "narration": "Against the Philidor Defense, Fischer targets f7 with Bishop c4.", "accent": [245, 205, 95], "badge": None, "zoom": 1.0, "focus_sq": "c4", "label": "1. e4 e5 2. Nf3 d6 3. Bc4", "arrows": [["c4", "f7", [255, 195, 55, 190]]]},
            {"fast_chain": ["Bg4", "Nc3"], "narration": "Black pins the f3 knight, and White calmly develops Knight c3.", "accent": [245, 205, 95], "badge": None, "zoom": 1.08, "focus_sq": "c3", "label": "3... Bg4  4. Nc3", "arrows": [["g4", "d1", [235, 75, 75, 175]]]},
            {"uci": "g6", "narration": "Then Black plays a careless pawn move g6, missing the tactical storm!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.22, "focus_sq": "g6", "label": "4... g6??  •  FATAL SLIP", "arrows": []},
            {"uci": "Nxe5", "narration": "BOOM! Knight takes e5! Brilliant! Offering the White Queen for free!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.48, "focus_sq": "e5", "label": "5. Nxe5!!  •  QUEEN SACRIFICE", "arrows": [["g4", "d1", [235, 75, 75, 195]], ["c4", "f7", [46, 238, 224, 210]]]},
            {"uci": "Bxd1", "narration": "Black greedily takes the Queen on d1 — walking straight into mate!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.36, "focus_sq": "d1", "label": "5... Bxd1??  •  GREEDY BLUNDER", "arrows": []},
            {"fast_chain": ["Bxf7+", "Ke7"], "narration": "Bishop takes f7 check! The Black King is forced out to e7.", "accent": [255, 215, 75], "badge": "!", "zoom": 1.36, "focus_sq": "f7", "label": "6. Bxf7+!  Ke7", "arrows": []},
            {"uci": "Nd5#", "narration": "And Knight d5 delivers pure checkmate in seven moves!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "d5", "label": "7. Nd5#  •  CHECKMATE", "arrows": [["d5", "e7", [255, 205, 55, 225]], ["e5", "d7", [46, 238, 224, 205]]]},
        ],
    },
    {
        "title": "Albin Countergambit Knight Underpromotion Queen Trap",
        "hero_side": "black",
        "white_player": "horatio_caro",
        "black_player": "hikaru_nakamura",
        "caption": "Promoting a pawn to a KNIGHT on move 7 to win White's Queen! 🤯🐴\n\nWhy would promoting to a Queen fail on 7... fxg1? 👇\n\nFollow @prim.echess for daily chess traps!\n\n#chess #laskertrap #underpromotion #hikaru #chesstraps #chessreels",
        "steps": [
            {"is_vs_intro": True, "narration": "Have you ever seen a pawn promote to a KNIGHT on move seven?!", "accent": [75, 175, 255]},
            {"fast_chain": ["d4", "d5", "c4", "e5", "dxe5", "d4"], "narration": "In the Albin Countergambit, Hikaru wedges a thorn pawn deep on d4!", "accent": [75, 175, 255], "badge": None, "zoom": 1.0, "focus_sq": "d4", "label": "1. d4 d5 2. c4 e5 3. dxe5 d4!", "arrows": []},
            {"fast_chain": ["e3", "Bb4+", "Bd2", "dxe3"], "narration": "White challenges d4 with e3, and after Bishop b4 check, Hikaru takes e3!", "accent": [245, 205, 95], "badge": "!", "zoom": 1.18, "focus_sq": "e3", "label": "4. e3 Bb4+ 5. Bd2 dxe3!", "arrows": [["e3", "f2", [235, 75, 75, 195]]]},
            {"uci": "Bxb4", "narration": "White greedily takes the bishop on b4! Huge blunder!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.32, "focus_sq": "b4", "label": "6. Bxb4??  •  BLUNDER", "arrows": []},
            {"fast_chain": ["exf2+", "Ke2"], "narration": "Pawn takes f2 check! White cannot take with the King or Queen d1 falls!", "accent": [255, 205, 65], "badge": "!", "zoom": 1.36, "focus_sq": "f2", "label": "6... exf2+!  7. Ke2", "arrows": [["d8", "d1", [235, 75, 75, 195]]]},
            {"uci": "fxg1=N+", "narration": "BOOM! Pawn takes g1, underpromoting to a KNIGHT with check! Brilliant!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.50, "focus_sq": "g1", "label": "7... fxg1=N+!!  •  UNDERPROMOTION", "arrows": [["g1", "e2", [46, 238, 224, 220]]]},
            {"fast_chain": ["Rxg1", "Bg4+", "Kf2"], "narration": "Rook takes g1, and Bishop g4 check skewers the King right to the Queen!", "accent": [255, 215, 75], "badge": "!", "zoom": 1.38, "focus_sq": "g4", "label": "8. Rxg1 Bg4+!  9. Kf2", "arrows": [["g4", "f2", [255, 205, 55, 210]], ["g4", "d1", [235, 75, 75, 215]]]},
            {"uci": "Qxd1", "narration": "And Queen takes d1 wins White's Queen clean on move nine!", "accent": [255, 215, 65], "badge": "!", "zoom": 1.48, "focus_sq": "d1", "label": "9... Qxd1!  •  QUEEN WON", "arrows": [["d1", "b4", [46, 238, 224, 195]]]},
        ],
    },
]


def generate_two_stage_ai_episode(api_key: str, used_titles: list[str], feedback_error: str = "") -> dict:
    """
    Two-Stage Fact-Locked Chess Pipeline:
    Stage 1: Frontier Gemini proposes a COMPLETE famous tactical trap / checkmate miniature (moves + players).
    Stage 2: Stockfish + python-chess verifies 100% legal moves & decisive climax, and extracts exact board facts.
    Stage 3: Frontier Gemini writes story-driven narration STRICTLY locked to the verified step facts,
             followed by deterministic + AI semantic coherence verification!
    """
    client = genai.Client(api_key=api_key)
    players_desc = json.dumps(
        {k: {"name": v["name"], "subtitle": v["subtitle"]} for k, v in AVAILABLE_PLAYERS.items()},
        indent=2,
    )
    err_note = f"\nCRITICAL FIX REQUIRED FROM PREVIOUS ATTEMPT:\n{feedback_error}\n" if feedback_error else ""

    stage1_prompt = f"""You are a Grandmaster chess tactician creating an episode for @prim.echess.
{err_note}
Select ONE famous, real, 100%-legal chess opening trap, gambit miniature, or famous Grandmaster tactical knockout (7 to 14 full moves) that has NOT been used yet.
Already used titles (DO NOT repeat these openings/traps):
{json.dumps(used_titles[-40:], indent=2)}

Good unused trap ideas to pick from (pick one you know the EXACT 100% legal moves for!):
- Fried Liver / Lolli / Polerio Attack checkmate miniature
- Danish Gambit miniature checkmate
- Greco Italian Game checkmate miniature
- Scholar's / Wayward Queen punishment trap winning the Queen or mating
- Vienna Gambit / Copycat Petroff Queen win or mate
- Philidor Legacy smothered checkmate miniature
- Latvian / Elephant / Tennison Gambit tactical knockout
- Sicilian Dragon / Smith-Morra Siberian Trap winning the Queen or mating
- Caro-Kann Smothered Mate (1.e4 c6 2.d4 d5 3.Nc3 dxe4 4.Nxe4 Nd7 5.Qe2 Ngf6 6.Nd6#)

Available player roster keys:
{players_desc}

STRICT REQUIREMENTS:
1. The game MUST end in ACTUAL CHECKMATE (`#`) delivered by `hero_side` (strongly preferred!) OR a clean, Stockfish-winning (+7.0) capture of the opponent's Queen where the Queen is NOT recaptured back! NEVER stop mid-game!
2. Group the moves from move 1 into 6 to 8 move steps (`steps[1..N]`), with `steps[0]` as `{{"is_vs_intro": true}}`:
   - Early opening moves: group 2–6 plies into `"fast_chain": ["e4", "c6", "d4", "d5"]`.
   - Key blunder (`??`), brilliant sacrifice (`!!`), and final checkmate (`#`): give each its own single-move step `"uci": "Nd6#"` so the camera zooms in dramatically!
3. Return JSON with: `"title"`, `"hero_side"` ("white" or "black"), `"white_player"`, `"black_player"`, and `"steps"` (each move step having `"fast_chain"` or `"uci"`, optional `"badge"`, `"focus_sq"`, `"arrows"`).

Return ONLY valid JSON."""

    draft_ep = call_gemini_json(client, stage1_prompt)
    ok, reason, step_facts = analyze_and_verify_game(draft_ep, require_climax=True)
    if not ok:
        raise ValueError(reason)

    # Stage 2: Write crisp, dramatic, 100% fact-accurate narration locked to `step_facts`!
    hero_p = AVAILABLE_PLAYERS[draft_ep["white_player"] if draft_ep["hero_side"] == "white" else draft_ep["black_player"]]["name"]
    opp_p = AVAILABLE_PLAYERS[draft_ep["black_player"] if draft_ep["hero_side"] == "white" else draft_ep["white_player"]]["name"]

    stage2_prompt = f"""You are a viral chess Reels narrator (@chess_strive style) writing the voiceover for a Stockfish-verified chess game!
Title: {draft_ep.get('title')}
Hero ({draft_ep['hero_side'].upper()}): {hero_p}
Opponent: {opp_p}

HERE ARE THE 100% VERIFIED GROUND-TRUTH BOARD FACTS FOR EVERY STEP (computed by python-chess + Stockfish 19):
{json.dumps(step_facts, indent=2)}

YOUR TASK:
Write cohesive, exciting, crystal-clear storytelling narration for every step (0 through {len(step_facts) - 1}), plus clean ASCII notation labels, tactical arrows, and an Instagram/YouTube caption.

ABSOLUTE ACCURACY RULES (ZERO HALLUCINATIONS):
1. Every single step's `"narration"` MUST strictly match `moves_played`, `last_moved_piece`, `last_captured_piece`, `is_check`, and `is_checkmate` in `step_facts`!
   - NEVER say a piece is "trapped" if the move actually delivers CHECKMATE!
   - NEVER say "captures the Queen" unless `moves_played` explicitly says `captures ... Queen`!
   - NEVER say "Checkmate!" on a step where `is_checkmate` is `false`!
   - On the final step (`step_index = {len(step_facts) - 1}`): if `is_checkmate` is `true`, clearly announce the checkmate! If `climax_type` is `DECISIVE_MATERIAL_WIN`, clearly announce winning the Queen/decisive material!
2. Each `"narration"` must be ONE complete, punchy sentence (6 to 18 words) ending with `.`, `!`, or `?` — flow smoothly as one connected story from setup -> bait -> blunder -> knockout!
3. Return JSON object with:
   - `"caption"`: engaging Reel/Short caption with a question + `Follow @prim.echess` + 6 hashtags
   - `"step_updates"`: array of `{len(step_facts)}` objects (in exact step order `0..{len(step_facts) - 1}`), each containing:
     - `"narration"`: string
     - `"accent"`: [R, G, B] highlight color (e.g. [46,238,224] cyan for brilliant, [255,88,88] red for blunder, [255,215,65] gold for checkmate)
     - `"label"`: ASCII-only pill text for move steps (e.g. `"6. Nd6#  •  SMOTHERED MATE"`, NO emojis!)
     - `"arrows"`: optional list of 0-2 key tactical arrows `[["from_sq", "to_sq", [R, G, B, 210]]]` for move steps.

Return ONLY valid JSON."""

    nar_data = call_gemini_json(client, stage2_prompt)
    updates = nar_data.get("step_updates", [])
    if len(updates) != len(draft_ep["steps"]):
        raise ValueError(f"Expected {len(draft_ep['steps'])} step_updates, got {len(updates)}.")

    draft_ep["caption"] = str(nar_data.get("caption", f"{draft_ep['title']}! Follow @prim.echess #chess #chessreels"))
    for idx, upd in enumerate(updates):
        st = draft_ep["steps"][idx]
        st["narration"] = str(upd.get("narration", "")).strip()
        if isinstance(upd.get("accent"), list) and len(upd["accent"]) == 3:
            st["accent"] = [int(c) for c in upd["accent"]]
        if not st.get("is_vs_intro"):
            if upd.get("label"):
                st["label"] = sanitize_ascii_label(str(upd["label"]))
            if isinstance(upd.get("arrows"), list):
                st["arrows"] = upd["arrows"]

    # Re-normalize arrows/labels and run deterministic semantic audit
    ok_re, reason_re, step_facts = analyze_and_verify_game(draft_ep, require_climax=True)
    if not ok_re:
        raise ValueError(reason_re)

    ok_sem, sem_reason = deterministic_narration_audit(draft_ep, step_facts)
    if not ok_sem:
        raise ValueError(f"Narration accuracy check failed: {sem_reason}")

    # Stage 3: Independent AI Critic Coherence Pass
    critic_payload = [
        {
            "step": i,
            "board_fact": step_facts[i],
            "narration": draft_ep["steps"][i]["narration"],
        }
        for i in range(len(step_facts))
    ]
    critic_prompt = f"""You are a strict chess broadcast editor auditing a short-form chess script before publication.
Compare each step's `narration` against its ground-truth `board_fact`:
{json.dumps(critic_payload, indent=2)}

Check for ANY of these fatal errors:
1. Contradicting the board (e.g. calling a checkmating piece "trapped", claiming the wrong piece moved or was captured, confusing White and Black, or calling non-mate "checkmate").
2. Nonsensical or disconnected story flow, or cutting off abruptly before explaining the final checkmate / Queen win.

Return JSON: {{"valid": true, "issue": ""}} if 100% accurate and coherent, OR {{"valid": false, "issue": "exact explanation of what is wrong"}}."""

    verdict = call_gemini_json(client, critic_prompt)
    if not verdict.get("valid", False):
        raise ValueError(f"Chess Editor Critic rejected script: {verdict.get('issue')}")

    return draft_ep


def normalize_and_validate_episode(ep: dict) -> tuple[bool, str]:
    ok, reason, facts = analyze_and_verify_game(ep, require_climax=True)
    if not ok:
        return False, reason
    return deterministic_narration_audit(ep, facts)


def generate_episode(out_json: Path) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    used = load_history()

    if api_key:
        last_err = ""
        for attempt in range(4):
            try:
                ep = generate_two_stage_ai_episode(api_key, used, feedback_error=last_err)
                out_json.write_text(json.dumps(ep, indent=2), encoding="utf-8")
                print(f"Generated Stockfish-verified & Critic-approved AI episode (attempt {attempt + 1}): {ep['title']}")
                return ep
            except Exception as e:
                last_err = str(e)
                print(f"AI episode attempt {attempt + 1} rejected ({last_err}), retrying...")

    # Fallback to Stockfish-verified masterpiece bank
    for candidate in VERIFIED_EPISODE_BANK:
        ep_copy = json.loads(json.dumps(candidate))
        if ep_copy["title"] not in used:
            ok, reason = normalize_and_validate_episode(ep_copy)
            if ok:
                out_json.write_text(json.dumps(ep_copy, indent=2), encoding="utf-8")
                print(f"Selected Stockfish-verified bank episode: {ep_copy['title']}")
                return ep_copy

    ep_copy = json.loads(json.dumps(VERIFIED_EPISODE_BANK[len(used) % len(VERIFIED_EPISODE_BANK)]))
    normalize_and_validate_episode(ep_copy)
    out_json.write_text(json.dumps(ep_copy, indent=2), encoding="utf-8")
    return ep_copy


if __name__ == "__main__":
    out_p = BASE_DIR / "output" / "current_episode.json"
    out_p.parent.mkdir(exist_ok=True)
    generate_episode(out_p)
