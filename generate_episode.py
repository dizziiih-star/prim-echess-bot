import json
import math
import os
import random
import re
import shutil
import time
from pathlib import Path

import chess
import chess.engine
from google import genai

import learning
import puzzle_source

BASE_DIR = Path(__file__).parent
HISTORY_PATH = BASE_DIR / "history.json"
EPISODES_DIR = BASE_DIR / "episodes"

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

# Balanced 7-slot channel schedule:
# - TACTICAL_PUZZLE (~29%): Interactive mid-game 3s countdown puzzles
# - OPENING_TRAP    (~29%): Practical 2nd-person blitz opening traps (cold-open flash hook)
# - GM_LEGEND       (~29%): Grandmaster vs. Grandmaster miniatures & iconic clashes (snappy VS intro)
# - BLUNDER_PUNISH  (~14%): How to punish annoying 800-1500 ELO amateur habits (cold-open flash hook)
# Never repeats the same format twice in a row, and every day's 3 uploads are 3 distinct formats.
FORMAT_ROTATION_CYCLE = [
    "TACTICAL_PUZZLE",
    "OPENING_TRAP",
    "GM_LEGEND",
    "BLUNDER_PUNISH",
    "OPENING_TRAP",
    "TACTICAL_PUZZLE",
    "GM_LEGEND",
]

VALID_FORMATS = ("TACTICAL_PUZZLE", "OPENING_TRAP", "GM_LEGEND", "BLUNDER_PUNISH")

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

GEMINI_STAGE1_MODELS = [
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-helium",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

GEMINI_MODELS_CASCADE = [
    "gemini-helium",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

_UNSUPPORTED_GEMINI_MODELS: set[str] = set()
_QUOTA_EXHAUSTED_GEMINI_MODELS: set[str] = set()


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


def make_genai_client(api_key: str) -> genai.Client:
    try:
        return genai.Client(api_key=api_key, http_options={"timeout": 40000})
    except Exception:
        return genai.Client(api_key=api_key)


def _coerce_gemini_json_dict(raw_text: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw_text or "").strip()).strip()
    if not text:
        raise ValueError("Empty JSON response from Gemini")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", text, flags=re.DOTALL)
        if not m:
            raise
        parsed = json.loads(m.group(1))

    if isinstance(parsed, list):
        dict_items = [x for x in parsed if isinstance(x, dict)]
        if len(dict_items) == 1:
            return dict_items[0]
        if len(dict_items) > 1:
            if "narration" in dict_items[0]:
                return {"step_updates": dict_items}
            return {"steps": dict_items}
        raise ValueError("Gemini returned a JSON array without object elements")
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object from Gemini, got {type(parsed).__name__}")
    return parsed


def _is_daily_quota_exhausted(err_str: str) -> bool:
    up = err_str.upper()
    if "429" not in up and "RESOURCE_EXHAUSTED" not in up:
        return False
    if any(k in up for k in ("PERDAY", "PER_DAY", "FREE_TIER_REQUESTS", "LIMIT: 0", "LIMIT: 20")):
        return True
    m_delay = re.search(r"RETRYDELAY['\"]?\s*:\s*['\"]?(\d+)", up)
    if m_delay and int(m_delay.group(1)) >= 120:
        return True
    return False


def call_gemini_json(
    client: genai.Client,
    prompt: str,
    temperature: float = 0.85,
    models_override: list[str] | None = None,
) -> dict:
    last_err = None
    model_list = models_override or GEMINI_MODELS_CASCADE
    backoff_schedule = (0.0, 2.5, 5.0)
    for round_idx, sleep_s in enumerate(backoff_schedule):
        if sleep_s > 0:
            time.sleep(sleep_s)
        transient_err_seen = False
        for m_name in model_list:
            if m_name in _UNSUPPORTED_GEMINI_MODELS or m_name in _QUOTA_EXHAUSTED_GEMINI_MODELS:
                continue
            try:
                resp = client.models.generate_content(
                    model=m_name,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "temperature": temperature,
                    },
                )
                return _coerce_gemini_json_dict(resp.text or "")
            except Exception as e:
                last_err = e
                raw_msg = str(e)
                msg = raw_msg.upper()
                if "404" in msg or "NOT_FOUND" in msg:
                    _UNSUPPORTED_GEMINI_MODELS.add(m_name)
                    continue
                if _is_daily_quota_exhausted(raw_msg):
                    _QUOTA_EXHAUSTED_GEMINI_MODELS.add(m_name)
                    continue
                if any(tok in msg for tok in ("503", "504", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "TIMEOUT", "DEADLINE")):
                    transient_err_seen = True
                continue
        if not transient_err_seen and round_idx == 0:
            # Non-transient error across available models (e.g. JSON syntax slip) -> one quick retry
            continue
        if not transient_err_seen:
            break
    raise RuntimeError(f"All Gemini models failed: {last_err}")


def load_history_data() -> dict:
    if HISTORY_PATH.exists():
        try:
            raw = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    "used_titles": list(raw.get("used_titles", [])),
                    "recent_formats": list(raw.get("recent_formats", [])),
                    "used_signatures": list(raw.get("used_signatures", [])),
                }
        except Exception:
            pass
    return {"used_titles": [], "recent_formats": [], "used_signatures": []}


def load_history() -> list[str]:
    return load_history_data()["used_titles"]


def save_history(title: str, fmt: str | None = None, ep: dict | None = None):
    data = load_history_data()
    used = data["used_titles"]
    recent_fmts = data["recent_formats"]
    used_sigs = data.get("used_signatures", [])

    # Always move title to the end so chronological recency (used[-N:]) is 100% accurate
    used = [t for t in used if t != title]
    used.append(title)

    if fmt and fmt in VALID_FORMATS:
        recent_fmts.append(fmt)
        recent_fmts = recent_fmts[-30:]

    if ep is not None:
        sig = extract_episode_signature(ep)
        if sig.get("final_board_fen") or sig.get("tail_uci"):
            # Replace any prior entry with the exact same title and append fresh signature at end
            used_sigs = [s for s in used_sigs if s.get("title") != title]
            used_sigs.append(sig)

    HISTORY_PATH.write_text(
        json.dumps(
            {
                "used_titles": used,
                "recent_formats": recent_fmts,
                "used_signatures": used_sigs,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def select_next_format(history_data: dict | None = None) -> str:
    """Deterministically picks the next channel format so consecutive uploads NEVER repeat the same style."""
    data = history_data or load_history_data()
    recent = data.get("recent_formats", [])
    learned = learning.choose("format", avoid=set(recent[-2:]))
    if learned in VALID_FORMATS:
        return learned
    used_count = len(data.get("used_titles", []))

    if not recent:
        # Notice existing channel history had 9 GM/What-If videos in a row — immediately refresh the feed with TACTICAL_PUZZLE!
        return FORMAT_ROTATION_CYCLE[0]

    last_fmt = recent[-1]
    base_idx = (len(recent)) % len(FORMAT_ROTATION_CYCLE)
    for offset in range(len(FORMAT_ROTATION_CYCLE)):
        cand = FORMAT_ROTATION_CYCLE[(base_idx + offset) % len(FORMAT_ROTATION_CYCLE)]
        if cand != last_fmt:
            # Also avoid 2 GM_LEGEND in the last 3 videos
            if cand == "GM_LEGEND" and "GM_LEGEND" in recent[-2:]:
                continue
            return cand
    return FORMAT_ROTATION_CYCLE[used_count % len(FORMAT_ROTATION_CYCLE)]


def _strip_non_move_step_keys(step: dict) -> None:
    """Guarantees hook/prompt steps never carry stale uci/fast_chain/fen/arrows fields into episodes/*.json."""
    for stale_k in ("uci", "fast_chain", "fen", "san", "arrows", "commentary", *_ALT_STEP_MOVE_KEYS):
        step.pop(stale_k, None)


def _validate_and_enrich_arrows(
    board: chess.Board,
    raw_arrows,
    uci_list: list[str],
    hero_color: chess.Color,
    badge: str | None,
) -> list[list]:
    """
    Validates every tactical arrow against actual post-move chess geometry on `board`
    (piece MUST exist on start square and genuinely attack or 1-blocker X-ray pin the target),
    applies a consistent Prime Chess color palette, and auto-synthesizes crisp engine arrows on # / !! strikes.
    """
    if len(uci_list) >= 4 and badge not in ("!!", "??", "#"):
        return []

    GOLD = [255, 208, 60, 228]
    CYAN = [46, 238, 224, 215]
    RED = [242, 82, 82, 210]

    last_from = chess.parse_square(uci_list[-1][0:2])
    last_to = chess.parse_square(uci_list[-1][2:4])
    opp_king = board.king(board.turn)

    def _is_valid_tactical_ray(s_sq: int, e_sq: int) -> tuple[bool, list[int]]:
        if s_sq == e_sq or (s_sq == last_from and e_sq == last_to):
            return False, []
        p = board.piece_at(s_sq)
        if p is None:
            return False, []

        direct_attacks = board.attacks(s_sq)
        target_p = board.piece_at(e_sq)
        is_direct_valid = False
        if e_sq in direct_attacks:
            if target_p is not None or e_sq == last_to:
                is_direct_valid = True
            elif opp_king is not None and chess.square_distance(e_sq, opp_king) <= 1:
                is_direct_valid = True

        is_xray_pin = False
        if not is_direct_valid and p.piece_type in (chess.BISHOP, chess.ROOK, chess.QUEEN):
            if chess.ray(s_sq, e_sq) and target_p is not None and target_p.color != p.color:
                if target_p.piece_type in (chess.KING, chess.QUEEN, chess.ROOK):
                    between_occ = [sq for sq in chess.SquareSet(chess.between(s_sq, e_sq)) if board.piece_at(sq) is not None]
                    if len(between_occ) == 1:
                        is_xray_pin = True

        if not (is_direct_valid or is_xray_pin):
            return False, []

        if board.is_checkmate() and e_sq == opp_king:
            col = GOLD
        elif p.color == hero_color:
            col = GOLD if (target_p and target_p.piece_type == chess.KING and board.is_check()) else CYAN
        else:
            col = RED
        return True, col

    clean: list[list] = []
    seen_pairs: set[tuple[int, int]] = set()
    if isinstance(raw_arrows, list):
        for arr in raw_arrows:
            if isinstance(arr, (list, tuple)) and len(arr) >= 2:
                try:
                    s_a = str(arr[0]).lower().strip()
                    e_a = str(arr[1]).lower().strip()
                    s_sq = chess.parse_square(s_a)
                    e_sq = chess.parse_square(e_a)
                except ValueError:
                    continue
                if (s_sq, e_sq) in seen_pairs:
                    continue
                ok_ray, std_col = _is_valid_tactical_ray(s_sq, e_sq)
                if ok_ray:
                    seen_pairs.add((s_sq, e_sq))
                    clean.append([s_a, e_a, std_col])
                    if len(clean) >= 2:
                        break

    if not clean and (board.is_checkmate() or board.is_check() or badge in ("!!", "#")):
        mover_color = not board.turn
        if board.is_check() and opp_king is not None:
            checkers = list(board.attackers(mover_color, opp_king))
            checkers.sort(key=lambda sq: 0 if sq == last_to else 1)
            for c_sq in checkers[:2]:
                col = GOLD if board.is_checkmate() else (CYAN if mover_color == hero_color else RED)
                seen_pairs.add((c_sq, opp_king))
                clean.append([chess.square_name(c_sq), chess.square_name(opp_king), col])
        moved_p = board.piece_at(last_to)
        if moved_p and len(clean) < 2 and badge in ("!!", "!"):
            high_targets = []
            for t_sq in board.attacks(last_to):
                tp = board.piece_at(t_sq)
                if tp and tp.color != moved_p.color and tp.piece_type in (chess.QUEEN, chess.ROOK) and (last_to, t_sq) not in seen_pairs:
                    high_targets.append((PIECE_VALUES.get(tp.piece_type, 0), t_sq))
            high_targets.sort(reverse=True)
            for _val, t_sq in high_targets[: 2 - len(clean)]:
                seen_pairs.add((last_to, t_sq))
                clean.append([chess.square_name(last_to), chess.square_name(t_sq), RED if moved_p.color == hero_color else CYAN])
            if len(clean) < 2 and moved_p.piece_type in (chess.BISHOP, chess.ROOK, chess.QUEEN):
                for e_sq, tp in board.piece_map().items():
                    if tp.color != moved_p.color and tp.piece_type in (chess.KING, chess.QUEEN) and (last_to, e_sq) not in seen_pairs:
                        ok_pin, pin_col = _is_valid_tactical_ray(last_to, e_sq)
                        if ok_pin:
                            clean.append([chess.square_name(last_to), chess.square_name(e_sq), pin_col])
                            if len(clean) >= 2:
                                break

    return clean[:2]


def sanitize_ascii_label(label: str) -> str:
    cleaned = "".join(ch for ch in str(label) if ord(ch) < 128 or ch == "•")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def material_balance_white_minus_black(board: chess.Board) -> int:
    score = 0
    for _sq, piece in board.piece_map().items():
        val = PIECE_VALUES.get(piece.piece_type, 0)
        score += val if piece.color == chess.WHITE else -val
    return score


def score_to_eval_bar(
    pov_white: chess.engine.Score,
    board: chess.Board,
    hide_early_mate_spoiler: bool = False,
) -> tuple[float, str, int]:
    """Converts Stockfish White-POV score to (white_frac, eval_txt, white_cp_equivalent)."""
    if board.is_checkmate():
        if board.turn == chess.BLACK:
            return 0.98, "1-0", 10000
        return 0.02, "0-1", -10000

    mate = pov_white.mate()
    if mate is not None:
        if mate > 0:
            lbl = "+9.9" if (hide_early_mate_spoiler and mate <= 2) else f"M{mate}"
            return 0.95, lbl, 9000 - mate * 50
        lbl = "-9.9" if (hide_early_mate_spoiler and abs(mate) <= 2) else f"M{abs(mate)}"
        return 0.05, lbl, -9000 + abs(mate) * 50

    cp = pov_white.score(mate_score=10000) or 0
    frac = 0.5 + 0.46 * math.tanh(cp / 380.0)
    pawns = cp / 100.0
    txt = f"+{pawns:.1f}" if pawns > 0.05 else (f"{pawns:.1f}" if pawns < -0.05 else "0.0")
    return round(float(frac), 3), txt, int(cp)


def _apply_move_token(board: chess.Board, token: str) -> chess.Move | None:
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
            return None
    return mv


def format_chess_header_caps(text: str, max_len: int = 24) -> str:
    """Uppercases header titles while keeping chess square coordinates (e.g. Qh5, Bg4, e4, f2) in proper algebraic casing!"""
    up = sanitize_ascii_label(text).upper()
    if len(up) > max_len:
        cut = up[:max_len + 1].rsplit(" ", 1)[0]
        up = (cut if len(cut) <= max_len else up[:max_len]).rstrip(" -:(")
    # Piece + square: QH5 -> Qh5, BG4 -> Bg4, ND6 -> Nd6
    up = re.sub(r"\b([KQRBN])([A-H])([1-8])\b", lambda m: f"{m.group(1)}{m.group(2).lower()}{m.group(3)}", up)
    # Bare square move: E4 -> e4, F2 -> f2, F6 -> f6
    up = re.sub(r"\b([A-H])([1-8])\b", lambda m: f"{m.group(1).lower()}{m.group(2)}", up)
    return up


def _coerce_move_list(raw) -> list[str]:
    """Safely normalizes a list of moves OR a PGN/space-separated move string into clean move tokens."""
    if isinstance(raw, str):
        tokens = [t.strip() for t in re.split(r"[\s,]+", raw.strip()) if t.strip()]
        return [t for t in tokens if not re.match(r"^\d+\.+$", t)]
    if isinstance(raw, list):
        out = []
        for item in raw:
            if isinstance(item, str):
                sub = [t.strip() for t in re.split(r"[\s,]+", item.strip()) if t.strip()]
                out.extend(t for t in sub if not re.match(r"^\d+\.+$", t))
        return out
    return []


_ALT_STEP_MOVE_KEYS = ("moves", "uci_moves", "line", "move", "san", "pgn")


def _extract_step_moves(step) -> list[str]:
    """Extracts move tokens regardless of whether Gemini named the key uci, fast_chain, move, san, moves, or pgn."""
    if not isinstance(step, dict):
        return _coerce_move_list(step)
    for list_key in ("fast_chain", "moves", "uci_moves", "line"):
        if step.get(list_key):
            res = _coerce_move_list(step[list_key])
            if res:
                return res
    for single_key in ("uci", "move", "san", "pgn"):
        if step.get(single_key):
            res = _coerce_move_list(step[single_key])
            if res:
                return res
    return []


def _is_decisive_hero_material_win(
    board: chess.Board,
    hero_color: chess.Color,
    hero_mat_adv: int,
    hero_cp: int,
    fmt: str,
    last_captured_piece: str | None = None,
) -> tuple[bool, str]:
    """
    Determines whether a non-checkmate final position is a decisive tactical win for hero_side:
    - Queen advantage (e.g. Tennison/ICBM Gambit sacrificing N+B for the enemy Queen: +3 mat, ~290 cp)
    - Heavy +4/+5 material advantage (full Rook or Queen up, >= 320 cp)
    - Clean trapped/won minor piece or Rook in OPENING_TRAP / BLUNDER_PUNISH (e.g. Noah's Ark Trap: +2/+3 mat, >= 285 cp)
    """
    hero_queens = len(board.pieces(chess.QUEEN, hero_color))
    opp_queens = len(board.pieces(chess.QUEEN, not hero_color))

    if hero_queens > opp_queens and hero_mat_adv >= 1 and hero_cp >= 230:
        return True, "WON_OPPONENT_QUEEN"
    if (hero_mat_adv >= 5 and hero_cp >= 320) or (hero_mat_adv >= 4 and hero_cp >= 360):
        if last_captured_piece == "Queen" or hero_queens > opp_queens:
            return True, "WON_OPPONENT_QUEEN"
        return True, f"WON_DECISIVE_MATERIAL (+{hero_mat_adv}, captured {last_captured_piece or 'material'})"
    if (
        fmt in ("OPENING_TRAP", "BLUNDER_PUNISH")
        and hero_mat_adv >= 2
        and hero_cp >= 285
        and (last_captured_piece in ("Queen", "Rook", "Bishop", "Knight") or hero_cp >= 350)
    ):
        return True, f"WON_TRAPPED_PIECE (+{hero_mat_adv}, captured {last_captured_piece or 'piece'})"
    if hero_mat_adv >= 3 and hero_cp >= 450:
        return True, f"WON_DECISIVE_MATERIAL (+{hero_mat_adv}, captured {last_captured_piece or 'piece'})"
    return False, ""


def _coerce_player_key(val, default_key: str) -> str:
    if isinstance(val, str) and val in AVAILABLE_PLAYERS:
        return val
    if isinstance(val, dict):
        for cand in (val.get("key"), val.get("id"), val.get("name", "")):
            if isinstance(cand, str):
                slug = re.sub(r"[^a-z0-9]+", "_", cand.lower()).strip("_")
                if slug in AVAILABLE_PLAYERS:
                    return slug
                for k, info in AVAILABLE_PLAYERS.items():
                    if info["name"].lower() in cand.lower():
                        return k
    if isinstance(val, str):
        for k, info in AVAILABLE_PLAYERS.items():
            if k in val.lower() or info["name"].lower() in val.lower():
                return k
    return default_key


def ensure_format_metadata(ep: dict):
    """Populates clean, cohesive ASCII header/footer metadata for each of the 4 channel formats."""
    raw_fmt = ep.get("format", "GM_LEGEND")
    fmt = raw_fmt if (isinstance(raw_fmt, str) and raw_fmt in VALID_FORMATS) else "GM_LEGEND"
    ep["format"] = fmt

    raw_side = ep.get("hero_side")
    ep["hero_side"] = raw_side if (isinstance(raw_side, str) and raw_side in ("white", "black")) else "white"
    hero_upper = ep["hero_side"].upper()

    if fmt == "GM_LEGEND":
        ep["white_player"] = _coerce_player_key(ep.get("white_player"), "mikhail_tal")
        ep["black_player"] = _coerce_player_key(ep.get("black_player"), "magnus_carlsen")
        if ep["white_player"] == ep["black_player"] and not (ep.get("white_player_custom") or ep.get("black_player_custom")):
            ep["black_player"] = "hikaru_nakamura" if ep["white_player"] != "hikaru_nakamura" else "bobby_fischer"
        for side_k, def_piece in (("white_player_custom", "wK"), ("black_player_custom", "bK")):
            cust = ep.get(side_k)
            if isinstance(cust, dict) and cust.get("name"):
                tc = cust.get("tag_color")
                if not (isinstance(tc, list) and len(tc) == 3 and all(isinstance(x, (int, float)) for x in tc)):
                    tc = [235, 185, 80]
                ep[side_k] = {
                    "name": sanitize_ascii_label(cust.get("name", "Grandmaster"))[:22],
                    "tag": sanitize_ascii_label(cust.get("tag", "GM"))[:10],
                    "tag_color": [int(x) for x in tc],
                    "subtitle": sanitize_ascii_label(cust.get("subtitle", "Historical Match"))[:34],
                    "era": sanitize_ascii_label(cust.get("era") or cust.get("tag", "GM"))[:14],
                    "piece": cust.get("piece") if cust.get("piece") in ("wK", "wN", "wQ", "bK", "bN", "bQ") else def_piece,
                }
            else:
                ep.pop(side_k, None)
    elif fmt == "TACTICAL_PUZZLE":
        ep["format_badge"] = sanitize_ascii_label(ep.get("format_badge") or "TACTICAL PUZZLE")
        ep["header_title"] = format_chess_header_caps(ep.get("header_title") or "FIND THE BRILLIANT", 24)
        ep["header_tag"] = sanitize_ascii_label(ep.get("header_tag") or "PUZZLE").upper()[:14]
        ep["header_subtitle"] = sanitize_ascii_label(
            ep.get("header_subtitle") or f"{ep['hero_side'].capitalize()} to Move & Win"
        )[:38]
        ep["motif_name"] = format_chess_header_caps(ep.get("motif_name") or "TACTICAL SACRIFICE", 26)
    elif fmt == "OPENING_TRAP":
        ep["format_badge"] = sanitize_ascii_label(ep.get("format_badge") or "OPENING TRAP")
        ep["header_title"] = format_chess_header_caps(ep.get("header_title") or ep.get("title", "DEADLY GAMBIT"), 24)
        ep["header_tag"] = sanitize_ascii_label(ep.get("header_tag") or f"PLAY AS {hero_upper}").upper()[:16]
        ep["header_subtitle"] = sanitize_ascii_label(
            ep.get("header_subtitle") or "Lethal Blitz Opening Weapon"
        )[:38]
        ep["motif_name"] = format_chess_header_caps(ep.get("motif_name") or "OPENING KNOCKOUT", 26)
    elif fmt == "BLUNDER_PUNISH":
        ep["format_badge"] = sanitize_ascii_label(ep.get("format_badge") or "HOW TO PUNISH")
        ep["header_title"] = format_chess_header_caps(ep.get("header_title") or "AMATEUR BLUNDER", 24)
        ep["header_tag"] = sanitize_ascii_label(ep.get("header_tag") or "CLUB PLAY").upper()[:16]
        ep["header_subtitle"] = sanitize_ascii_label(
            ep.get("header_subtitle") or "Crush Annoying Online Habits"
        )[:38]
        ep["motif_name"] = format_chess_header_caps(ep.get("motif_name") or "INSTANT REFUTATION", 26)


def analyze_and_verify_game(
    ep: dict,
    require_climax: bool = True,
    _allow_auto_extend: bool = True,
) -> tuple[bool, str, list[dict]]:
    """
    Replays every move on chess.Board + Stockfish 17+ across ALL 4 channel formats (including mid-game FEN puzzles),
    rejects unfinished/mid-story games, enforces puzzle turn & spoiler rules, computes ground-truth Eval Bar +
    Material counts + Badges, and extracts exact move facts per step.
    """
    if not isinstance(ep, dict):
        return False, "Episode payload must be a JSON object.", []
    ensure_format_metadata(ep)
    fmt = ep["format"]

    # Resolve starting board: supports `pre_moves` (or `setup_moves` / `initial_moves`) or `initial_fen`
    for pm_alias in ("setup_moves", "initial_moves"):
        if ep.get(pm_alias) and not ep.get("pre_moves"):
            ep["pre_moves"] = ep.pop(pm_alias)
        else:
            ep.pop(pm_alias, None)

    if ep.get("pre_moves"):
        pre_tokens = _coerce_move_list(ep["pre_moves"])
        pre_board = chess.Board()
        for p_idx, p_tok in enumerate(pre_tokens):
            pmv = _apply_move_token(pre_board, p_tok)
            if pmv is None:
                return False, f"Illegal pre_move '{p_tok}' at index {p_idx}.", []
            pre_board.push(pmv)
        if pre_board.is_game_over():
            return False, "pre_moves already ended the game before steps start!", []
        ep["initial_fen"] = pre_board.fen()
        ep.pop("pre_moves", None)

    if ep.get("initial_fen"):
        try:
            board = chess.Board(ep["initial_fen"])
        except ValueError as e:
            return False, f"Invalid initial_fen: {e}", []
        if not board.is_valid() or board.is_game_over():
            return False, "initial_fen is illegal or already game over.", []
    else:
        board = chess.Board()

    raw_steps_in = ep.get("steps", [])
    if not isinstance(raw_steps_in, list):
        return False, "Episode 'steps' must be a list.", []

    # Normalize step dicts & auto-heal minor AI schema quirks (string moves, extra empty intro steps, missing hook flag)
    norm_steps: list[dict] = []
    for item in raw_steps_in:
        if isinstance(item, dict):
            norm_steps.append(dict(item))
        elif isinstance(item, (str, list)):
            mvs = _coerce_move_list(item)
            if len(mvs) == 1:
                norm_steps.append({"uci": mvs[0]})
            elif len(mvs) > 1:
                norm_steps.append({"fast_chain": mvs})

    if fmt == "TACTICAL_PUZZLE":
        while (
            len(norm_steps) >= 2
            and not norm_steps[0].get("is_puzzle_prompt")
            and (norm_steps[0].get("is_cold_open") or norm_steps[0].get("is_vs_intro") or not _extract_step_moves(norm_steps[0]))
            and (_extract_step_moves(norm_steps[1]) and not norm_steps[1].get("is_puzzle_prompt"))
        ):
            norm_steps.pop(0)
    elif fmt in ("OPENING_TRAP", "BLUNDER_PUNISH"):
        if norm_steps and _extract_step_moves(norm_steps[0]) and not norm_steps[0].get("is_cold_open") and not norm_steps[0].get("is_vs_intro"):
            norm_steps.insert(0, {"is_cold_open": True})
        elif norm_steps and not _extract_step_moves(norm_steps[0]) and not norm_steps[0].get("is_cold_open"):
            norm_steps[0].pop("is_vs_intro", None)
            norm_steps[0]["is_cold_open"] = True
    elif fmt == "GM_LEGEND":
        if norm_steps and _extract_step_moves(norm_steps[0]) and not norm_steps[0].get("is_vs_intro") and not norm_steps[0].get("is_cold_open"):
            norm_steps.insert(0, {"is_vs_intro": True})
        elif norm_steps and not _extract_step_moves(norm_steps[0]) and not norm_steps[0].get("is_vs_intro"):
            norm_steps[0].pop("is_cold_open", None)
            norm_steps[0]["is_vs_intro"] = True

    # Drop any extraneous empty non-hook / non-prompt filler steps so "Step N has no moves" never triggers on prose filler
    cleaned_steps: list[dict] = []
    for s_idx, st in enumerate(norm_steps):
        is_special = (
            (s_idx == 0 and (st.get("is_vs_intro") or st.get("is_cold_open")))
            or bool(st.get("is_puzzle_prompt"))
        )
        if is_special or _extract_step_moves(st):
            if s_idx > 0:
                st.pop("is_vs_intro", None)
                st.pop("is_cold_open", None)
            cleaned_steps.append(st)

    expanded_steps: list[dict] = []
    for st in cleaned_steps:
        if st.get("is_vs_intro") or st.get("is_cold_open") or st.get("is_puzzle_prompt"):
            expanded_steps.append(st)
            continue
        rm = _extract_step_moves(st)
        for k in _ALT_STEP_MOVE_KEYS:
            st.pop(k, None)
        if len(rm) > 10:
            # Split long setup chain (e.g. 14 plies) into crisp <=8-ply setup steps instead of rejecting the game
            chunk_size = 7 if len(rm) <= 14 else 8
            for c_start in range(0, len(rm), chunk_size):
                chunk = rm[c_start : c_start + chunk_size]
                st_copy = dict(st)
                st_copy.pop("uci", None)
                st_copy.pop("fast_chain", None)
                if len(chunk) == 1:
                    st_copy["uci"] = chunk[0]
                else:
                    st_copy["fast_chain"] = chunk
                expanded_steps.append(st_copy)
        else:
            if len(rm) == 1:
                st.pop("fast_chain", None)
                st["uci"] = rm[0]
            elif len(rm) > 1:
                st.pop("uci", None)
                st["fast_chain"] = rm
            expanded_steps.append(st)

    # First, if Gemini wrote 1 move per step (>10 steps), merge adjacent early setup move steps into <=7-ply fast_chains
    while len(expanded_steps) > 10:
        merged_any = False
        for m_i in range(len(expanded_steps) - 3):
            s_cur = expanded_steps[m_i]
            s_nxt = expanded_steps[m_i + 1]
            if any(s.get("is_vs_intro") or s.get("is_cold_open") or s.get("is_puzzle_prompt") for s in (s_cur, s_nxt)):
                continue
            m1 = _extract_step_moves(s_cur)
            m2 = _extract_step_moves(s_nxt)
            if m1 and m2 and len(m1) + len(m2) <= 7:
                comb = m1 + m2
                s_cur.pop("uci", None)
                s_cur["fast_chain"] = comb
                expanded_steps.pop(m_i + 1)
                merged_any = True
                break
        if not merged_any:
            break

    # If splitting still pushed total steps past 10, fold the earliest move step into initial_fen
    while len(expanded_steps) > 10:
        first_mv_idx = next(
            (
                i
                for i, s in enumerate(expanded_steps)
                if not (s.get("is_vs_intro") or s.get("is_cold_open") or s.get("is_puzzle_prompt"))
            ),
            None,
        )
        if first_mv_idx is None or first_mv_idx >= len(expanded_steps) - 2:
            break
        fold_st = expanded_steps[first_mv_idx]
        fold_moves = _extract_step_moves(fold_st)
        fold_ok = True
        fold_board = board.copy()
        for tok in fold_moves:
            fmv = _apply_move_token(fold_board, tok)
            if fmv is None:
                fold_ok = False
                break
            fold_board.push(fmv)
        if not fold_ok or fold_board.is_game_over():
            break
        board = fold_board
        ep["initial_fen"] = board.fen()
        expanded_steps.pop(first_mv_idx)

    ep["steps"] = expanded_steps
    steps = ep["steps"]
    min_steps = 4 if fmt == "TACTICAL_PUZZLE" else 5
    pre_extend_min = (min_steps - 1) if (_allow_auto_extend and require_climax) else min_steps
    if len(steps) < pre_extend_min or len(steps) > 10:
        return False, f"Episode ({fmt}) must have {min_steps} to 10 steps (got {len(steps)}).", []

    # Enforce format-specific opening hook structure (eliminates 5s repetitive VS intro across non-GM videos!)
    if fmt == "GM_LEGEND":
        if steps[0].get("is_cold_open"):
            steps[0].pop("is_cold_open", None)
            steps[0]["is_vs_intro"] = True
        if not steps[0].get("is_vs_intro"):
            return False, "GM_LEGEND Step 0 must have is_vs_intro=true.", []
    elif fmt in ("OPENING_TRAP", "BLUNDER_PUNISH"):
        if steps[0].get("is_vs_intro"):
            steps[0].pop("is_vs_intro", None)
            steps[0]["is_cold_open"] = True
        if not steps[0].get("is_cold_open"):
            return False, f"{fmt} Step 0 must have is_cold_open=true for the instant board hook.", []
    elif fmt == "TACTICAL_PUZZLE":
        if steps[0].get("is_vs_intro") or steps[0].get("is_cold_open") or steps[0].get("is_puzzle_prompt"):
            return False, "TACTICAL_PUZZLE Step 0 must be the opponent's immediate setup/blunder move on the board!", []
        has_prompt = any(s.get("is_puzzle_prompt") for s in steps)
        if not has_prompt:
            return False, "TACTICAL_PUZZLE must include an is_puzzle_prompt=true step before the brilliant move!", []

    hero_is_white = ep["hero_side"] == "white"
    hero_color = chess.WHITE if hero_is_white else chess.BLACK

    sf_path = find_stockfish()
    engine = chess.engine.SimpleEngine.popen_uci(sf_path) if sf_path else None

    step_facts: list[dict] = []
    prev_white_cp = material_balance_white_minus_black(board) * 100
    prev_mat_diff = material_balance_white_minus_black(board)
    if engine and ep.get("initial_fen"):
        init_info = engine.analyse(board, chess.engine.Limit(depth=12))
        _, _, prev_white_cp = score_to_eval_bar(init_info["score"].white(), board)

    total_plies = 0
    climax_preview_step_idx = None
    climax_preview_sq = None

    try:
        for idx, step in enumerate(steps):
            # 1. Non-move hook / challenge steps
            if step.get("is_vs_intro"):
                if idx != 0:
                    return False, "is_vs_intro is only valid at step 0.", []
                _strip_non_move_step_keys(step)
                acc0 = step.get("accent", [46, 238, 224])
                if not isinstance(acc0, list) or len(acc0) != 3 or sum(acc0) > 720:
                    acc0 = [46, 238, 224]
                step["accent"] = acc0
                step_facts.append({"step_index": idx, "is_vs_intro": True})
                continue

            if step.get("is_cold_open"):
                if idx != 0:
                    return False, "is_cold_open is only valid at step 0.", []
                _strip_non_move_step_keys(step)
                acc0 = step.get("accent", [46, 238, 224] if fmt == "OPENING_TRAP" else [255, 92, 92])
                if not isinstance(acc0, list) or len(acc0) != 3 or sum(acc0) > 720:
                    acc0 = [46, 238, 224]
                step["accent"] = acc0
                step_facts.append({"step_index": idx, "is_cold_open": True})
                continue

            if step.get("is_puzzle_prompt"):
                if idx == 0 or idx >= len(steps) - 1:
                    return False, "is_puzzle_prompt must sit right between opponent's move and hero's brilliant move.", []
                if board.turn != hero_color:
                    return (
                        False,
                        f"At is_puzzle_prompt (step {idx}), it is {'White' if board.turn == chess.WHITE else 'Black'}'s turn, "
                        f"but hero_side is '{ep['hero_side']}'! It MUST be hero_side's turn when asking the viewer to solve.",
                        [],
                    )
                _strip_non_move_step_keys(step)
                step["eval_frac"] = 0.50
                step["eval_txt"] = "?"
                # Keep full 64-square board visible (1.00x) during puzzle solve pause so 1st/8th rank pieces are NEVER cropped!
                step["zoom"] = 1.00
                step["accent"] = [46, 238, 224]
                step["label"] = sanitize_ascii_label(
                    step.get("label") or f"{ep['hero_side'].upper()} TO MOVE  •  3s TO SOLVE"
                )
                step_facts.append({
                    "step_index": idx,
                    "is_puzzle_prompt": True,
                    "turn_to_move": "White" if board.turn == chess.WHITE else "Black",
                })
                continue

            # 2. Gameplay move steps
            raw_moves = _extract_step_moves(step)
            if not raw_moves:
                return False, f"Step {idx} has no moves.", []
            if len(raw_moves) > 10:
                return False, f"Step {idx} packs too many moves ({len(raw_moves)}); max 10 per setup step.", []

            uci_list = []
            move_descriptions = []
            last_mover_color = None
            last_captured_piece = None
            last_moved_piece = None
            last_san = ""

            for token in raw_moves:
                mv = _apply_move_token(board, token)
                if mv is None:
                    # If the game already reached a winning tactical position with forced mate for hero, let Stockfish cleanly repair the broken tail!
                    puzzle_prompt_ok = (fmt != "TACTICAL_PUZZLE") or any(s.get("is_puzzle_prompt") for s in steps[:idx])
                    if (
                        _allow_auto_extend
                        and require_climax
                        and engine
                        and puzzle_prompt_ok
                        and (total_plies >= 6 or (bool(ep.get("initial_fen")) and idx >= 2))
                        and not board.is_game_over()
                    ):
                        sf_rep = engine.analyse(board, chess.engine.Limit(depth=15))
                        rep_mate = sf_rep["score"].pov(hero_color).mate()
                        rep_pv = list(sf_rep.get("pv") or [])
                        if rep_mate is not None and 1 <= rep_mate <= 4 and rep_pv:
                            sim_rep = board.copy()
                            rep_ucis: list[str] = []
                            for pmv in rep_pv[:7]:
                                if pmv not in sim_rep.legal_moves:
                                    break
                                sim_rep.push(pmv)
                                rep_ucis.append(pmv.uci())
                                if sim_rep.is_checkmate():
                                    break
                            if sim_rep.is_checkmate() and (sim_rep.turn == chess.BLACK) == hero_is_white:
                                repaired_steps = list(steps[:idx])
                                if uci_list:
                                    repaired_steps.append({"uci": uci_list[0]} if len(uci_list) == 1 else {"fast_chain": list(uci_list)})
                                if len(rep_ucis) == 1:
                                    repaired_steps.append({"uci": rep_ucis[0], "badge": "#"})
                                elif len(repaired_steps) <= 8:
                                    repaired_steps.append({"fast_chain": rep_ucis[:-1]})
                                    repaired_steps.append({"uci": rep_ucis[-1], "badge": "#"})
                                else:
                                    repaired_steps.append({"fast_chain": rep_ucis, "badge": "#"})
                                if len(repaired_steps) <= 10:
                                    ep["steps"] = repaired_steps
                                    engine.quit()
                                    engine = None
                                    return analyze_and_verify_game(ep, require_climax=True, _allow_auto_extend=False)

                    turn_name = "White" if board.turn == chess.WHITE else "Black"
                    legal_scored = []
                    for lmv in board.legal_moves:
                        lsan = board.san(lmv)
                        prio = 2 if ("#" in lsan or "+" in lsan) else (1 if "x" in lsan else 0)
                        legal_scored.append((prio, lsan))
                    legal_scored.sort(key=lambda x: (-x[0], x[1]))
                    sample_legal = ", ".join(s for _, s in legal_scored[:16])
                    return (
                        False,
                        f"Illegal move '{token}' at step {idx} — it is {turn_name}'s turn (FEN: {board.fen()}; legal moves include: {sample_legal}).",
                        [],
                    )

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

            is_final_step = idx == len(steps) - 1

            # Ground-truth Stockfish evaluation (hiding M1/M2 spoiler on penultimate opponent move)
            if engine:
                info = engine.analyse(board, chess.engine.Limit(depth=14))
                w_frac, ev_txt, white_cp = score_to_eval_bar(
                    info["score"].white(),
                    board,
                    hide_early_mate_spoiler=(not is_final_step),
                )
            else:
                mat_d = material_balance_white_minus_black(board)
                white_cp = 10000 if (board.is_checkmate() and board.turn == chess.BLACK) else (-10000 if board.is_checkmate() else mat_d * 100)
                w_frac = 0.98 if white_cp >= 9000 else (0.02 if white_cp <= -9000 else round(0.5 + 0.45 * math.tanh(white_cp / 380.0), 3))
                ev_txt = "1-0" if white_cp >= 9000 else ("0-1" if white_cp <= -9000 else f"{white_cp / 100.0:+.1f}")

            step["eval_frac"] = w_frac
            step["eval_txt"] = ev_txt

            # Ground-truth Badge Validation & Material Display (top_mat = opponent, bot_mat = hero)
            mat_diff_w = material_balance_white_minus_black(board)
            hero_mat_adv = mat_diff_w if hero_is_white else -mat_diff_w
            hero_cp_before = prev_white_cp if hero_is_white else -prev_white_cp
            hero_cp_after = white_cp if hero_is_white else -white_cp
            hero_mat_before = prev_mat_diff if hero_is_white else -prev_mat_diff

            is_decisive_mat_final, _ = (
                _is_decisive_hero_material_win(
                    board, hero_color, hero_mat_adv, hero_cp_after, fmt, last_captured_piece
                )
                if (is_final_step and last_mover_color == hero_color)
                else (False, "")
            )
            if is_final_step and (board.is_checkmate() or is_decisive_mat_final):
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

            req_raw = step.get("badge")
            req_badge = BADGE_NORMALIZE.get(str(req_raw).strip().upper()) if req_raw is not None else None
            prev_was_puzzle_prompt = idx > 0 and steps[idx - 1].get("is_puzzle_prompt")

            if board.is_checkmate():
                step["badge"] = "#"
            else:
                if req_badge == "#":
                    req_badge = "!"
                if last_mover_color == hero_color:
                    if req_badge in ("??", "?!"):
                        req_badge = "!" if req_badge == "??" else None
                    sacrificed_mat = (hero_mat_adv < hero_mat_before) and (hero_cp_after >= 180)
                    if req_badge == "!!" and hero_cp_after < -80:
                        req_badge = "!"
                    elif (sacrificed_mat or prev_was_puzzle_prompt) and len(uci_list) == 1 and hero_cp_after >= 220:
                        req_badge = "!!"
                else:
                    if req_badge == "!!":
                        req_badge = "??" if (hero_cp_after - hero_cp_before >= 200) else "?!"
                    if (hero_cp_after - hero_cp_before >= 240) and len(uci_list) == 1 and req_badge is None:
                        req_badge = "??"
                step["badge"] = req_badge

            # In TACTICAL_PUZZLE, the solution step right after is_puzzle_prompt must actually be winning for hero!
            if prev_was_puzzle_prompt:
                if len(uci_list) != 1 or last_mover_color != hero_color:
                    return False, f"Step {idx} right after is_puzzle_prompt must be a single hero solution move!", []
                if not board.is_checkmate() and hero_cp_after < 250:
                    return (
                        False,
                        f"Puzzle solution move at step {idx} is NOT winning according to Stockfish (hero_cp={hero_cp_after})!",
                        [],
                    )

            if step["badge"] == "!!":
                step["eval_txt"] = "!!"
                if climax_preview_step_idx is None:
                    climax_preview_step_idx = idx
                    climax_preview_sq = uci_list[-1][2:4]

            if is_final_step and climax_preview_step_idx is None:
                climax_preview_step_idx = idx
                climax_preview_sq = uci_list[-1][2:4]

            # Sanitize visual fields
            step["label"] = sanitize_ascii_label(step.get("label", f"Move {board.fullmove_number} • {last_san}"))
            f_sq = str(step.get("focus_sq", uci_list[-1][2:4])).lower()
            try:
                chess.parse_square(f_sq)
                step["focus_sq"] = f_sq
            except ValueError:
                step["focus_sq"] = uci_list[-1][2:4]

            last_to_sq = uci_list[-1][2:4]
            step["arrows"] = _validate_and_enrich_arrows(
                board,
                step.get("arrows", []),
                uci_list,
                hero_color,
                step["badge"],
            )

            # Keep full 64-square board visible (1.0x) on multi-move setup chains & puzzle setup so back ranks aren't clipped;
            # punch in dramatically on single-move tactical blows (??, !!, #)!
            is_puzzle_setup = (fmt == "TACTICAL_PUZZLE" and idx == 0)
            if is_puzzle_setup:
                step["zoom"] = 1.00
            elif len(uci_list) > 1 and step["badge"] not in ("!!", "#"):
                step["zoom"] = 1.00
            else:
                min_badge_zoom = (
                    1.48 if step["badge"] == "#" else
                    1.44 if step["badge"] == "!!" else
                    1.28 if step["badge"] == "??" else
                    1.16 if step["badge"] in ("!", "?!") else 1.00
                )
                raw_z = float(step.get("zoom", min_badge_zoom))
                if raw_z < min_badge_zoom:
                    raw_z = min_badge_zoom
                step["zoom"] = float(min(1.50, max(1.0, raw_z)))

            acc = step.get("accent")
            if not isinstance(acc, list) or len(acc) != 3 or not all(isinstance(x, (int, float)) for x in acc) or sum(acc) > 720:
                if step["badge"] == "!!":
                    acc = [46, 238, 224]
                elif step["badge"] in ("??", "?!"):
                    acc = [255, 88, 88]
                elif step["badge"] == "#":
                    acc = [255, 215, 65]
                else:
                    acc = [245, 205, 95]
            step["accent"] = [int(x) for x in acc]

            step_facts.append({
                "step_index": idx,
                "moves_played": move_descriptions,
                "last_mover": "White" if last_mover_color == chess.WHITE else "Black",
                "last_moved_piece": last_moved_piece,
                "last_captured_piece": last_captured_piece,
                "last_to_square": last_to_sq,
                "is_check": board.is_check(),
                "is_checkmate": board.is_checkmate(),
                "stockfish_eval_for_hero_cp": hero_cp_after,
                "eval_display": step["eval_txt"],
                "hero_material_balance": hero_mat_adv,
                "assigned_badge": step["badge"],
            })

            prev_white_cp = white_cp
            prev_mat_diff = mat_diff_w

        # Attach deterministic cold-open target metadata to Step 0 if is_cold_open
        if steps[0].get("is_cold_open") and climax_preview_step_idx is not None:
            steps[0]["preview_step_idx"] = climax_preview_step_idx
            steps[0]["preview_focus_sq"] = climax_preview_sq or "e4"

        # STRICT TACTICAL CLIMAX GATE: Auto-complete short forced mates via Stockfish, or reject unfinished lines!
        if require_climax:
            min_plies = 3 if (fmt == "TACTICAL_PUZZLE" and ep.get("initial_fen")) else 9
            if total_plies < min_plies and not board.is_checkmate():
                return False, f"Episode is too short ({total_plies} plies, need >= {min_plies}).", []

            move_facts = [f for f in step_facts if "moves_played" in f]
            if not move_facts:
                return False, "Episode contains no move steps.", []
            final_fact = move_facts[-1]
            final_hero_cp = final_fact["stockfish_eval_for_hero_cp"]
            final_hero_mat = final_fact["hero_material_balance"]

            decisive_ok, decisive_detail = (
                _is_decisive_hero_material_win(
                    board,
                    hero_color,
                    final_hero_mat,
                    final_hero_cp,
                    fmt,
                    final_fact.get("last_captured_piece"),
                )
                if final_fact["last_mover"] == ("White" if hero_is_white else "Black")
                else (False, "")
            )

            if board.is_checkmate():
                winner_is_white = board.turn == chess.BLACK
                if winner_is_white != hero_is_white:
                    return False, f"hero_side is '{ep['hero_side']}', but the OTHER side delivered checkmate!", []
                final_fact["climax_type"] = "CHECKMATE"
                final_fact["climax_detail"] = "CHECKMATE"
            elif decisive_ok:
                final_fact["climax_type"] = "DECISIVE_MATERIAL_WIN"
                final_fact["climax_detail"] = decisive_detail
            else:
                pv_hint = ""
                if engine and not board.is_game_over():
                    sf_tail = engine.analyse(board, chess.engine.Limit(depth=16))
                    hero_score = sf_tail["score"].pov(hero_color)
                    hero_mate = hero_score.mate()
                    pv_moves = list(sf_tail.get("pv") or [])

                    # Auto-extend if Stockfish sees forced checkmate in 1..3 moves (up to 6 plies)
                    if _allow_auto_extend and hero_mate is not None and 1 <= hero_mate <= 3 and len(steps) < 10 and pv_moves:
                        sim_b = board.copy()
                        forced_ucis: list[str] = []
                        for pmv in pv_moves[:6]:
                            if pmv not in sim_b.legal_moves:
                                break
                            sim_b.push(pmv)
                            forced_ucis.append(pmv.uci())
                            if sim_b.is_checkmate():
                                break
                        if sim_b.is_checkmate() and (sim_b.turn == chess.BLACK) == hero_is_white:
                            if len(forced_ucis) == 1:
                                ep["steps"].append({"uci": forced_ucis[0], "badge": "#"})
                            elif len(steps) <= 8:
                                ep["steps"].append({"fast_chain": forced_ucis[:-1]})
                                ep["steps"].append({"uci": forced_ucis[-1], "badge": "#"})
                            else:
                                ep["steps"].append({"fast_chain": forced_ucis, "badge": "#"})
                            engine.quit()
                            engine = None
                            return analyze_and_verify_game(ep, require_climax=True, _allow_auto_extend=False)

                    # Auto-extend if it's hero's turn and pv[0] immediately captures a Queen/Rook/trapped piece decisively
                    if _allow_auto_extend and board.turn == hero_color and len(steps) < 10 and pv_moves:
                        sim_b = board.copy()
                        first_mv = pv_moves[0]
                        if first_mv in sim_b.legal_moves and sim_b.is_capture(first_mv):
                            cap_p_next = sim_b.piece_at(first_mv.to_square)
                            cap_name_next = PIECE_NAMES.get(cap_p_next.piece_type, "Piece") if cap_p_next else "Pawn"
                            sim_b.push(first_mv)
                            mat_after = material_balance_white_minus_black(sim_b)
                            hero_mat_next = mat_after if hero_is_white else -mat_after
                            cp_next = hero_score.score(mate_score=10000) or 0
                            ext_ok, _ = _is_decisive_hero_material_win(
                                sim_b, hero_color, hero_mat_next, cp_next, fmt, cap_name_next
                            )
                            if ext_ok:
                                ep["steps"].append({"uci": first_mv.uci(), "badge": "!"})
                                engine.quit()
                                engine = None
                                return analyze_and_verify_game(ep, require_climax=True, _allow_auto_extend=False)

                    if pv_moves:
                        san_pv = []
                        tmp_b = board.copy()
                        for pmv in pv_moves[:5]:
                            if pmv not in tmp_b.legal_moves:
                                break
                            san_pv.append(tmp_b.san(pmv))
                            tmp_b.push(pmv)
                        if san_pv:
                            pv_hint = f" Stockfish best continuation from final FEN ({board.fen()}): {' '.join(san_pv)}."

                return (
                    False,
                    f"UNFINISHED GAME CUTOFF: Final position is NOT checkmate and NOT a decisive material/Queen win "
                    f"(Stockfish hero eval: {final_hero_cp} cp, hero material diff: {final_hero_mat:+d}).{pv_hint} "
                    f"Continue the moves all the way to actual checkmate (#) or the clean Queen/piece capture!",
                    [],
                )

        if len(steps) < min_steps:
            return False, f"Episode ({fmt}) must have {min_steps} to 10 steps (got {len(steps)}).", []
        return True, "OK", step_facts
    finally:
        if engine:
            engine.quit()


# percentages / ratings we have no source for
_UNVERIFIED_STAT = re.compile(r"\d\s*%|\bpercent\b|\b\d{3,4}\+?\s*elo\b", re.I)


def deterministic_narration_audit(ep: dict, step_facts: list[dict]) -> tuple[bool, str]:
    """Deterministic guard against hallucinations, puzzle spoilers, bloated sluggish pacing, & format mismatches."""
    fmt = ep.get("format", "GM_LEGEND")
    steps = ep["steps"]
    total_words = 0

    forbidden_gm_tokens = ("tal", "hikaru", "nakamura", "magnus", "carlsen", "fischer", "horatio", "witty")
    weak_hook_prefixes = (
        "watch ", "in this ", "today ", "here is ", "here's ",
        "let's ", "let us ", "welcome ", "this game ", "see how ",
    )

    for idx, (st, fact) in enumerate(zip(steps, step_facts)):
        nar = str(st.get("narration", "")).strip()
        words = [w for w in nar.split() if any(ch.isalnum() for ch in w)]
        n_w = len(words)
        total_words += n_w

        is_hook_or_prompt = bool(fact.get("is_vs_intro") or fact.get("is_cold_open") or fact.get("is_puzzle_prompt"))
        max_step_words = 11 if idx == 0 else (13 if is_hook_or_prompt else 16)

        if _UNVERIFIED_STAT.search(nar):
            return False, f"Step {idx} contains an invented statistic or rating ('{nar}'). Remove all percentages and ELO numbers."

        if n_w < 4:
            return False, f"Step {idx} narration is too short/cut off: '{nar}'"
        if n_w > max_step_words:
            return (
                False,
                f"Step {idx} narration is too slow/wordy ({n_w} words, max {max_step_words} for crisp retention): '{nar}'",
            )
        if not nar.endswith((".", "!", "?", "?!", "!!", "...")) and not nar.endswith(('."', '!"', '?"')):
            return False, f"Step {idx} narration does not end with complete punctuation: '{nar}'"

        low = nar.lower()
        if idx == 0 and low.startswith(weak_hook_prefixes):
            return (
                False,
                f"Step 0 hook starts with passive filler ('{nar}'). Open immediately with a pattern-interrupt question, stat, or bold dare!",
            )

        # Non-GM formats must NOT mention unrelated GM avatars that aren't on screen!
        if fmt != "GM_LEGEND":
            for gm_tok in forbidden_gm_tokens:
                if re.search(rf"\b{gm_tok}\b", low):
                    return (
                        False,
                        f"Step {idx} mentions GM '{gm_tok}' in non-GM format '{fmt}' ('{nar}'). Speak to the viewer ('you', 'White', 'Black')!",
                    )

        # Puzzle prompt must NOT spoil the answer square of the very next step!
        if fact.get("is_puzzle_prompt") and idx + 1 < len(step_facts):
            next_fact = step_facts[idx + 1]
            ans_sq = next_fact.get("last_to_square", "")
            if ans_sq and re.search(rf"\b{re.escape(ans_sq)}\b", low):
                return (
                    False,
                    f"Puzzle prompt at step {idx} SPOILS the solution square '{ans_sq}' ('{nar}')! Ask the viewer to find it without naming the square.",
                )

        if is_hook_or_prompt:
            continue

        is_last = idx == len(steps) - 1
        is_mate = fact["is_checkmate"]

        # 1. Non-checkmate step falsely proclaiming checkmate happened
        if not is_mate and "checkmate" in low:
            allowed_threat_words = ("threat", "stop", "avoid", "prevent", "before", "into", "for", "set", "miss", "spot", "find")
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

        # 3. Saying 'captures/takes the Queen' when NO Queen was captured
        moves_joined = " ".join(fact["moves_played"]).lower()
        if any(p in low for p in ("takes the queen", "grabs the queen", "captures the queen", "snatches the queen", "wins white's queen", "wins black's queen")):
            if "queen on" not in moves_joined:
                return False, f"Step {idx} claims a Queen was captured ('{nar}'), but NO Queen was captured in {fact['moves_played']}!"

    if total_words > 72:
        return False, f"Total script is too wordy ({total_words} words, max 72). Keep the video under 20 seconds."

    return True, "OK"


# ---------------------------------------------------------------------------
# Multi-Format Stockfish-Verified Masterpiece Bank (2 per pillar = 8 total)
# ---------------------------------------------------------------------------

VERIFIED_EPISODE_BANK = [
    # 1. TACTICAL_PUZZLE #1 — Reti vs Tartakower Double-Check Queen Sacrifice
    {
        "format": "TACTICAL_PUZZLE",
        "title": "Double Check Queen Sacrifice Puzzle (Mate in 3)",
        "hero_side": "white",
        "format_badge": "TACTICAL PUZZLE",
        "header_title": "MATE IN 3",
        "header_tag": "PUZZLE",
        "header_subtitle": "Can You Find The Queen Sacrifice?",
        "motif_name": "ATTRACTION + DOUBLE CHECK",
        "initial_fen": "rnb1kb1r/pp3ppp/2p2n2/4q3/4N3/3Q4/PPPB1PPP/2KR1BNR b kq - 1 8",
        "caption": "Can you find this cold-blooded Queen Sacrifice? 🤯♟️\n\nDid you spot 9. Qd8+!! before the timer ran out? Comment below! 👇\n\nFollow @prim.echess for daily chess puzzles, traps & GM brilliancies!\n\n#chess #chesspuzzle #queensacrifice #checkmate #chesstactics #chessreels",
        "steps": [
            {
                "uci": "f6e4",
                "narration": "Knight takes e4 looks great... spot why Black loses!",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.26,
                "focus_sq": "e4",
                "label": "8... Nxe4??  •  GREEDY CAPTURE",
                "arrows": [["e5", "e4", [235, 75, 75, 185]]],
            },
            {
                "is_puzzle_prompt": True,
                "narration": "Three seconds — what do you sacrifice for forced mate?",
                "accent": [46, 238, 224],
                "zoom": 1.28,
                "label": "WHITE TO MOVE  •  3s TO SOLVE",
            },
            {
                "uci": "d3d8",
                "narration": "BOOM! Queen d8 check! Sacrificing the Queen to drag the King out!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "d8",
                "label": "9. Qd8+!!  •  QUEEN SACRIFICE",
                "arrows": [["d1", "d8", [46, 238, 224, 210]]],
            },
            {
                "fast_chain": ["e8d8", "d2g5", "d8c7"],
                "narration": "King takes d8, and Bishop g5 fires an unstoppable double check!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.38,
                "focus_sq": "g5",
                "label": "9... Kxd8  10. Bg5+! Kc7",
                "arrows": [["g5", "d8", [255, 205, 55, 210]], ["d1", "d8", [46, 238, 224, 210]]],
            },
            {
                "uci": "g5d8",
                "narration": "King c7 is forced, and Bishop d8 delivers pure checkmate!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.52,
                "focus_sq": "d8",
                "label": "11. Bd8#  •  CHECKMATE",
                "arrows": [["d8", "c7", [255, 205, 55, 225]], ["d1", "d8", [46, 238, 224, 205]]],
            },
        ],
    },
    # 2. OPENING_TRAP #1 — Stafford Gambit 8-Move Queen Sacrifice
    {
        "format": "OPENING_TRAP",
        "title": "Stafford Gambit 8-Move Queen Sacrifice Trap",
        "hero_side": "black",
        "format_badge": "OPENING TRAP",
        "header_title": "STAFFORD GAMBIT",
        "header_tag": "PLAY AS BLACK",
        "header_subtitle": "Crush 1. e4 Players in 8 Moves",
        "motif_name": "LEGAL'S QUEEN BAIT",
        "caption": "Play THIS next time someone grabs your e5 pawn! 💀♟️\n\nHave you ever landed the Stafford Queen Sacrifice in blitz? 👇\n\nFollow @prim.echess for daily opening weapons & puzzles!\n\n#chess #staffordgambit #chesstraps #chessopenings #checkmate #chessreels",
        "steps": [
            {
                "is_cold_open": True,
                "narration": "Bait your entire Queen on move six for instant checkmate!",
                "accent": [46, 238, 224],
            },
            {
                "fast_chain": ["e4", "e5", "Nf3", "Nf6", "Nxe5", "Nc6", "Nxc6", "dxc6"],
                "narration": "Offer the Stafford Gambit, recapture on c6, and open your bishops!",
                "accent": [75, 195, 255],
                "badge": None,
                "zoom": 1.06,
                "focus_sq": "c6",
                "label": "STAFFORD GAMBIT  •  3... Nc6!",
                "arrows": [],
            },
            {
                "fast_chain": ["d3", "Bc5", "Bg5"],
                "narration": "Develop Bishop c5 targeting f2 — and White pins your knight!",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.26,
                "focus_sq": "g5",
                "label": "6. Bg5??  •  BAIT TAKEN",
                "arrows": [["g5", "d8", [235, 75, 75, 185]]],
            },
            {
                "uci": "Nxe4",
                "narration": "BOOM! Knight takes e4! Leaving your entire Queen hanging on d8!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "e4",
                "label": "6... Nxe4!!  •  QUEEN SACRIFICE",
                "arrows": [["g5", "d8", [235, 75, 75, 195]], ["c5", "f2", [46, 238, 224, 210]]],
            },
            {
                "fast_chain": ["Bxd8", "Bxf2+", "Ke2"],
                "narration": "White grabs your Queen, and Bishop takes f2 forces King e2!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.38,
                "focus_sq": "f2",
                "label": "7. Bxd8?? Bxf2+! 8. Ke2",
                "arrows": [],
            },
            {
                "uci": "Bg4#",
                "narration": "Bishop g4 seals the net for instant checkmate on move eight!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.52,
                "focus_sq": "g4",
                "label": "8... Bg4#  •  CHECKMATE",
                "arrows": [["g4", "e2", [255, 205, 55, 225]], ["e4", "d2", [46, 238, 224, 205]]],
            },
        ],
    },
    # 3. GM_LEGEND #1 — REAL Historical Game: 13-Year-Old Magnus Carlsen vs GM Sipke Ernst (Wijk aan Zee 2004)
    {
        "format": "GM_LEGEND",
        "title": "13-Year-Old Magnus Carlsen's Wijk aan Zee Sacrifice (2004)",
        "hero_side": "white",
        "white_player": "magnus_carlsen",
        "black_player": "horatio_caro",
        "black_player_custom": {
            "name": "GM Sipke Ernst",
            "tag": "2004",
            "tag_color": [235, 185, 80],
            "subtitle": "Wijk aan Zee Corus C",
            "era": "WIJK 2004",
            "piece": "bK",
        },
        "pre_moves": [
            "e4", "c6", "d4", "d5", "Nc3", "dxe4", "Nxe4", "Bf5", "Ng3", "Bg6",
            "h4", "h6", "Nf3", "Nd7", "h5", "Bh7", "Bd3", "Bxd3", "Qxd3", "e6",
            "Bf4", "Ngf6", "O-O-O", "Be7", "Ne4", "Qa5", "Kb1", "O-O", "Nxf6+", "Nxf6",
            "Ne5", "Rad8", "Qe2", "c5",
        ],
        "caption": "At age 13, Magnus Carlsen unleashed this cold-blooded sacrifice at Wijk aan Zee 2004! 👑🔥\n\nWould you have spotted 18. Ng6! and 21. Bxh6!! over the board? 👇\n\nFollow @prim.echess for real Grandmaster brilliancies & daily puzzles!\n\n#chess #magnuscarlsen #wijkaanzee #chesshistory #checkmate #chessreels",
        "steps": [
            {
                "is_vs_intro": True,
                "narration": "At thirteen, Magnus sacrificed three pieces here. Would you?",
                "accent": [96, 185, 255],
            },
            {
                "fast_chain": ["Ng6", "fxg6", "Qxe6+", "Kh8", "hxg6", "Ng8"],
                "narration": "Boom. Magnus jumps Knight g6, ripping open the Black King!",
                "accent": [46, 238, 224],
                "badge": "!",
                "zoom": 1.24,
                "focus_sq": "e6",
                "label": "18. Ng6!  •  WIJK AAN ZEE 2004",
                "arrows": [],
            },
            {
                "uci": "Bxh6",
                "narration": "Wait for this... Bishop takes h6, blowing away the pawn shield!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "h6",
                "label": "21. Bxh6!!  •  SHIELD SHATTERED",
                "arrows": [],
            },
            {
                "fast_chain": ["gxh6", "Rxh6+", "Nxh6", "Qxe7", "Nf7"],
                "narration": "And Rook takes h6! Sacrificing the Rook too for Queen e7!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.46,
                "focus_sq": "e7",
                "label": "22. Rxh6+!! Nxh6 23. Qxe7!",
                "arrows": [],
            },
            {
                "fast_chain": ["gxf7", "Kg7", "Rd3", "Rd6", "Rg3+", "Rg6"],
                "narration": "Magnus swings Rook d3 to g3 check, pinning the last defender!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.36,
                "focus_sq": "g3",
                "label": "26. Rg3+!  •  ROOK LIFT",
                "arrows": [],
            },
            {
                "fast_chain": ["Qe5+", "Kxf7", "Qf5+", "Rf6"],
                "narration": "Queen e5 and Queen f5 check drive Ernst's King into the open!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.40,
                "focus_sq": "f5",
                "label": "27. Qe5+! Kxf7 28. Qf5+!",
                "arrows": [],
            },
            {
                "uci": "Qd7#",
                "narration": "Brutal. Queen d7 checkmate — future World Champion at thirteen!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.50,
                "focus_sq": "d7",
                "label": "29. Qd7#  •  1-0 (2004)",
                "arrows": [],
            },
        ],
    },
    # 4. BLUNDER_PUNISH #1 — Destroy Early Queen Qh5 & Scholar's Mate Attempts
    {
        "format": "BLUNDER_PUNISH",
        "title": "How to Destroy Early Queen Qh5 Scholar's Mate Players",
        "hero_side": "black",
        "format_badge": "HOW TO PUNISH",
        "header_title": "EARLY QUEEN Qh5",
        "header_tag": "CLUB PLAY",
        "header_subtitle": "Crush Scholar's Mate Spammers",
        "motif_name": "COUNTER-MATE ON f2",
        "caption": "Sick of opponents spamming 2. Qh5 for Scholar's Mate? Punish them like THIS! 🔥♟️\n\nTag a friend who still plays early Queen attacks! 👇\n\nFollow @prim.echess to level up your blitz game!\n\n#chess #scholarsmate #chesstips #chessbeginner #checkmate #chessreels",
        "steps": [
            {
                "is_cold_open": True,
                "narration": "Opponent spams Queen h5? Mate them right back on f2!",
                "accent": [255, 92, 92],
            },
            {
                "fast_chain": ["e4", "e5", "Qh5", "Nc6", "Bc4", "g6", "Qf3", "Nf6"],
                "narration": "Defend e5 first, block with g6, and develop Knight f6 with tempo!",
                "accent": [245, 205, 95],
                "badge": "!",
                "zoom": 1.12,
                "focus_sq": "f6",
                "label": "DEFEND & DEVELOP  •  4... Nf6!",
                "arrows": [["f6", "d4", [46, 238, 224, 185]]],
            },
            {
                "fast_chain": ["g4", "Nd4", "Qd1", "d5"],
                "narration": "When White pushes g4, jump Knight d4 and blast open the center!",
                "accent": [75, 195, 255],
                "badge": "!",
                "zoom": 1.24,
                "focus_sq": "d5",
                "label": "5. g4?? Nd4! 6. Qd1 d5!",
                "arrows": [["c8", "g4", [255, 205, 55, 195]]],
            },
            {
                "fast_chain": ["exd5", "Bxg4", "f3"],
                "narration": "Bishop takes g4 attacks the Queen, and White panics with f3!",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.30,
                "focus_sq": "f3",
                "label": "8. f3??  •  FATAL WEAKNESS",
                "arrows": [],
            },
            {
                "uci": "Ne4",
                "narration": "BOOM! Knight e4! Leaving your bishop completely free on g4!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "e4",
                "label": "8... Ne4!!  •  BISHOP SACRIFICE",
                "arrows": [["d8", "h4", [46, 238, 224, 210]]],
            },
            {
                "fast_chain": ["fxg4", "Qh4+", "Kf1"],
                "narration": "White grabs the bishop, and Queen h4 check forces King f1!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.40,
                "focus_sq": "h4",
                "label": "9. fxg4?? Qh4+! 10. Kf1",
                "arrows": [["h4", "f2", [235, 75, 75, 215]]],
            },
            {
                "uci": "Qf2#",
                "narration": "Queen f2 delivers ironic Scholar's checkmate right back on White!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.52,
                "focus_sq": "f2",
                "label": "10... Qf2#  •  CHECKMATE",
                "arrows": [["f2", "f1", [255, 205, 55, 225]], ["e4", "f2", [46, 238, 224, 205]]],
            },
        ],
    },
    # 5. TACTICAL_PUZZLE #2 — Greco Smothered Queen Sacrifice (Qg1+!!)
    {
        "format": "TACTICAL_PUZZLE",
        "title": "Greco's Cold-Blooded Smothered Mate Puzzle",
        "hero_side": "black",
        "format_badge": "TACTICAL PUZZLE",
        "header_title": "MATE IN 2",
        "header_tag": "PUZZLE",
        "header_subtitle": "Why Can't the King Capture?",
        "motif_name": "PIN + SMOTHERED MATE",
        "initial_fen": "r1b2rk1/pppp1ppp/8/2b1P3/2B3n1/5N2/PP3qPP/RNBQR1K1 w - - 0 12",
        "caption": "Why couldn't the White King capture the Queen on g1?! 🧠♟️\n\nComment 'SOLVED' if you spotted it under 3 seconds! 👇\n\nFollow @prim.echess for daily sharp chess puzzles!\n\n#chess #smotheredmate #chesspuzzle #chesstactics #queensacrifice #chessreels",
        "steps": [
            {
                "uci": "g1h1",
                "narration": "King h1 looks safe... but it loses instantly!",
                "accent": [255, 88, 88],
                "badge": "?!",
                "zoom": 1.26,
                "focus_sq": "h1",
                "label": "12. Kh1  •  CORNERED KING",
                "arrows": [],
            },
            {
                "is_puzzle_prompt": True,
                "narration": "Three seconds — find Black's cold-blooded mate in two!",
                "accent": [46, 238, 224],
                "zoom": 1.30,
                "label": "BLACK TO MOVE  •  3s TO SOLVE",
            },
            {
                "uci": "f2g1",
                "narration": "BOOM! Queen g1 check! Protected by Bishop c5, forcing Rook takes g1!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "g1",
                "label": "12... Qg1+!!  •  QUEEN SACRIFICE",
                "arrows": [["c5", "g1", [46, 238, 224, 215]]],
            },
            {
                "uci": "e1g1",
                "narration": "White's Rook is forced to capture on g1, trapping its own King!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.38,
                "focus_sq": "g1",
                "label": "13. Rxg1  •  FORCED",
                "arrows": [],
            },
            {
                "uci": "g4f2",
                "narration": "And Knight f2 delivers textbook smothered checkmate!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.52,
                "focus_sq": "f2",
                "label": "13... Nf2#  •  SMOTHERED MATE",
                "arrows": [["f2", "h1", [255, 205, 55, 225]]],
            },
        ],
    },
    # 6. OPENING_TRAP #2 — Albin Countergambit Lasker Knight Underpromotion
    {
        "format": "OPENING_TRAP",
        "title": "Albin Gambit Move-7 Knight Underpromotion Trap",
        "hero_side": "black",
        "format_badge": "OPENING TRAP",
        "header_title": "ALBIN GAMBIT TRAP",
        "header_tag": "PLAY AS BLACK",
        "header_subtitle": "Promote to a Knight on Move 7",
        "motif_name": "UNDERPROMOTION SKEWER",
        "caption": "Promoting a pawn to a KNIGHT on move 7 to win White's Queen! 🤯🐴\n\nWhy would promoting to a Queen fail on 7... fxg1? 👇\n\nFollow @prim.echess for lethal opening traps!\n\n#chess #laskertrap #underpromotion #chesstraps #d4 #chessreels",
        "steps": [
            {
                "is_cold_open": True,
                "narration": "Promote to a KNIGHT on move seven and steal their Queen!",
                "accent": [46, 238, 224],
            },
            {
                "fast_chain": ["d4", "d5", "c4", "e5", "dxe5", "d4"],
                "narration": "Play the Albin Countergambit and wedge a thorn pawn deep on d4!",
                "accent": [75, 195, 255],
                "badge": None,
                "zoom": 1.06,
                "focus_sq": "d4",
                "label": "ALBIN GAMBIT  •  3... d4!",
                "arrows": [],
            },
            {
                "fast_chain": ["e3", "Bb4+", "Bd2", "dxe3"],
                "narration": "After e3 and Bishop b4 check, capture on e3 to set the bait!",
                "accent": [245, 205, 95],
                "badge": "!",
                "zoom": 1.16,
                "focus_sq": "e3",
                "label": "4. e3 Bb4+ 5. Bd2 dxe3!",
                "arrows": [["e3", "f2", [235, 75, 75, 195]]],
            },
            {
                "uci": "Bxb4",
                "narration": "Almost everyone greedily grabs your bishop on b4 — fatal blunder!",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.34,
                "focus_sq": "b4",
                "label": "6. Bxb4??  •  GREEDY BLUNDER",
                "arrows": [],
            },
            {
                "fast_chain": ["exf2+", "Ke2"],
                "narration": "Pawn takes f2 check! King cannot take or Queen d1 hangs!",
                "accent": [255, 205, 65],
                "badge": "!",
                "zoom": 1.36,
                "focus_sq": "f2",
                "label": "6... exf2+!  7. Ke2",
                "arrows": [["d8", "d1", [235, 75, 75, 195]]],
            },
            {
                "uci": "fxg1=N+",
                "narration": "BOOM! Underpromote to a KNIGHT with check on g1! Brilliant!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.50,
                "focus_sq": "g1",
                "label": "7... fxg1=N+!!  •  UNDERPROMOTION",
                "arrows": [["g1", "e2", [46, 238, 224, 220]]],
            },
            {
                "fast_chain": ["Rxg1", "Bg4+", "Kf2"],
                "narration": "Rook takes g1, and Bishop g4 skewers the King straight to the Queen!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.38,
                "focus_sq": "g4",
                "label": "8. Rxg1 Bg4+!  9. Kf2",
                "arrows": [["g4", "d1", [235, 75, 75, 215]]],
            },
            {
                "uci": "Qxd1",
                "narration": "Queen takes d1 wins White's Queen clean on move nine!",
                "accent": [255, 215, 65],
                "badge": "!",
                "zoom": 1.48,
                "focus_sq": "d1",
                "label": "9... Qxd1!  •  QUEEN WON",
                "arrows": [["d1", "b4", [46, 238, 224, 195]]],
            },
        ],
    },
    # 7. GM_LEGEND #2 — REAL Historical Game: Bobby Fischer vs L. Myagmarsuren (Sousse Interzonal 1967)
    {
        "format": "GM_LEGEND",
        "title": "Bobby Fischer's 1967 Sousse Queen Sacrifice Checkmate",
        "hero_side": "white",
        "white_player": "bobby_fischer",
        "black_player": "horatio_caro",
        "black_player_custom": {
            "name": "IM L. Myagmarsuren",
            "tag": "1967",
            "tag_color": [235, 185, 80],
            "subtitle": "Sousse Interzonal",
            "era": "SOUSSE 1967",
            "piece": "bK",
        },
        "pre_moves": [
            "e4", "e6", "d3", "d5", "Nd2", "Nf6", "g3", "c5", "Bg2", "Nc6",
            "Ngf3", "Be7", "O-O", "O-O", "e5", "Nd7", "Re1", "b5", "Nf1", "b4",
            "h4", "a5", "Bf4", "a4", "a3", "bxa3", "bxa3", "Na5", "Ne3", "Ba6",
            "Bh3", "d4", "Nf1", "Nb6", "Ng5", "Nd5", "Bd2", "Bxg5", "Bxg5", "Qd7",
            "Qh5", "Rfc8", "Nd2", "Nc3", "Bf6", "Qe8", "Ne4", "g6", "Qg5", "Nxe4",
            "Rxe4", "c4", "h5", "cxd3", "Rh4", "Ra7", "Bg2",
        ],
        "caption": "Bobby Fischer ignored the queenside pawn storm at Sousse 1967 — for THIS Queen sacrifice! 👑⚡\n\nDid you see 31. Qxh7+!! coming? Comment your ELO! 👇\n\nFollow @prim.echess for real Grandmaster masterpieces!\n\n#chess #bobbyfischer #queensacrifice #chesshistory #checkmate #chessreels",
        "steps": [
            {
                "is_vs_intro": True,
                "narration": "Black is one square from promoting. Watch Fischer's reply!",
                "accent": [245, 185, 70],
            },
            {
                "fast_chain": ["dxc2", "Qh6", "Qf8"],
                "narration": "Black pushes c2, Fischer slides Queen h6, and Black defends f8...",
                "accent": [245, 185, 70],
                "badge": "!",
                "zoom": 1.24,
                "focus_sq": "h6",
                "label": "30. Qh6! Qf8  •  SOUSSE 1967",
                "arrows": [],
            },
            {
                "uci": "Qxh7+",
                "narration": "Boom. Queen takes h7 check! Fischer throws away his entire Queen!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "h7",
                "label": "31. Qxh7+!!  •  QUEEN SACRIFICE",
                "arrows": [],
            },
            {
                "fast_chain": ["Kxh7", "hxg6+", "Kg8"],
                "narration": "King takes h7 is forced, and h takes g6 opens the h-file!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.42,
                "focus_sq": "g6",
                "label": "31... Kxh7 32. hxg6+! Kg8",
                "arrows": [],
            },
            {
                "uci": "Rh8#",
                "narration": "Rook h8 checkmate! Protected by Bishop f6 — pure Fischer magic!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.50,
                "focus_sq": "h8",
                "label": "33. Rh8#  •  1-0 (1967)",
                "arrows": [],
            },
        ],
    },
    # 8. BLUNDER_PUNISH #2 — Destroy Annoying Copycat Players in 6 Moves
    {
        "format": "BLUNDER_PUNISH",
        "title": "Punish Copycat Players in 6 Moves (Win Their Queen)",
        "hero_side": "white",
        "format_badge": "HOW TO PUNISH",
        "header_title": "COPYCAT PLAYERS",
        "header_tag": "CLUB PLAY",
        "header_subtitle": "Win Their Queen on Move 6",
        "motif_name": "DISCOVERED CHECK FORK",
        "caption": "Opponent copying every single move you make? Win their Queen in 6 moves! 💀👑\n\nHave you caught a copycat with 5. Nc6+! yet? 👇\n\nFollow @prim.echess for practical blitz killers!\n\n#chess #chesstips #petroff #chessopenings #chesstraps #chessreels",
        "steps": [
            {
                "is_cold_open": True,
                "narration": "Opponent copying your moves? Win their Queen clean on move six!",
                "accent": [255, 92, 92],
            },
            {
                "fast_chain": ["e4", "e5", "Nf3", "Nf6", "Nxe5", "Nxe4"],
                "narration": "When Black copies you in the Petroff and grabs e4 right back...",
                "accent": [255, 88, 88],
                "badge": "?!",
                "zoom": 1.14,
                "focus_sq": "e4",
                "label": "3... Nxe4?!  •  COPYCAT HABIT",
                "arrows": [],
            },
            {
                "fast_chain": ["Qe2", "Nf6"],
                "narration": "Play Queen e2 — if they retreat Knight f6, they are already lost!",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.32,
                "focus_sq": "f6",
                "label": "4. Qe2 Nf6??  •  FATAL RETREAT",
                "arrows": [["e2", "e8", [46, 238, 224, 195]]],
            },
            {
                "uci": "Nc6+",
                "narration": "BOOM! Knight c6 discovered check — attacking the Black Queen too!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "c6",
                "label": "5. Nc6+!!  •  DISCOVERED ATTACK",
                "arrows": [["e2", "e8", [255, 205, 55, 215]], ["c6", "d8", [235, 75, 75, 215]]],
            },
            {
                "uci": "Be7",
                "narration": "Black is forced to block the check on e7, abandoning their Queen!",
                "accent": [255, 215, 75],
                "badge": None,
                "zoom": 1.34,
                "focus_sq": "e7",
                "label": "5... Be7  •  FORCED BLOCK",
                "arrows": [],
            },
            {
                "uci": "Nxd8",
                "narration": "And Knight takes d8 snatches Black's Queen clean on move six!",
                "accent": [255, 215, 65],
                "badge": "!",
                "zoom": 1.48,
                "focus_sq": "d8",
                "label": "6. Nxd8!  •  QUEEN WON",
                "arrows": [],
            },
        ],
    },
    # 9. GM_LEGEND #3 — REAL Historical Game: Mikhail Tal vs GM Georgi Tringov (Amsterdam Interzonal 1964)
    {
        "format": "GM_LEGEND",
        "title": "Mikhail Tal's 17-Move Amsterdam Sacrifice (1964)",
        "hero_side": "white",
        "white_player": "mikhail_tal",
        "black_player": "horatio_caro",
        "black_player_custom": {
            "name": "GM Georgi Tringov",
            "tag": "1964",
            "tag_color": [235, 185, 80],
            "subtitle": "Amsterdam Interzonal",
            "era": "AMSTERDAM 64",
            "piece": "bK",
        },
        "pre_moves": [
            "e4", "g6", "d4", "Bg7", "Nc3", "d6", "Nf3", "c6", "Bg5", "Qb6",
            "Qd2", "Qxb2", "Rb1", "Qa3", "Bc4", "Qa5", "O-O", "e6", "Rfe1", "a6",
            "Bf4", "e5", "dxe5", "dxe5",
        ],
        "caption": "Never grab the poisoned b2 pawn against Mikhail Tal! 🎩🔥\n\nTringov resigned on move 17 right before this forced mate at Amsterdam 1964! 👇\n\nFollow @prim.echess for real Grandmaster masterpieces!\n\n#chess #mikhailtal #chesshistory #sacrifices #checkmate #chessreels",
        "steps": [
            {
                "is_vs_intro": True,
                "narration": "Tringov grabbed two pawns against Tal. Watch what happened!",
                "accent": [225, 95, 210],
            },
            {
                "fast_chain": ["Qd6", "Qxc3", "Red1", "Nd7"],
                "narration": "Tal infiltrates Queen d6, sacrificing c3 to lock the d-file!",
                "accent": [225, 95, 210],
                "badge": "!",
                "zoom": 1.24,
                "focus_sq": "d6",
                "label": "13. Qd6! Qxc3 14. Red1",
                "arrows": [],
            },
            {
                "uci": "Bxf7+",
                "narration": "Boom. Bishop takes f7 check! Tal rips open the uncastled King!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "f7",
                "label": "15. Bxf7+!!  •  TAL SACRIFICE",
                "arrows": [],
            },
            {
                "fast_chain": ["Kxf7", "Ng5+", "Ke8", "Qe6+"],
                "narration": "King takes f7, Knight g5 check, and Queen e6 drives Black back!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.40,
                "focus_sq": "e6",
                "label": "16. Ng5+! Ke8 17. Qe6+!",
                "arrows": [],
            },
            {
                "fast_chain": ["Kd8", "Nf7+", "Kc7"],
                "narration": "Tringov resigned here — because King d8 walks into Knight f7 check!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.42,
                "focus_sq": "f7",
                "label": "17... Kd8 18. Nf7+! Kc7",
                "arrows": [],
            },
            {
                "uci": "Qd6#",
                "narration": "And Queen d6 finishes the hunt with pure checkmate!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.50,
                "focus_sq": "d6",
                "label": "19. Qd6#  •  AMSTERDAM 1964",
                "arrows": [],
            },
        ],
    },
    # 10. TACTICAL_PUZZLE #3 — Anastasia's Mate Queen Sacrifice Puzzle
    {
        "format": "TACTICAL_PUZZLE",
        "title": "Anastasia's Mate Queen Sacrifice Puzzle",
        "hero_side": "white",
        "format_badge": "TACTICAL PUZZLE",
        "header_title": "MATE IN 3",
        "header_tag": "PUZZLE",
        "header_subtitle": "Find Anastasia's Net",
        "motif_name": "ANASTASIA'S MATE",
        "initial_fen": "r1b2rk1/ppqp1ppp/8/4nN1Q/2B1P3/5R2/PPP2PPP/R1B3K1 b - - 1 10",
        "caption": "Can you find this cold-blooded Anastasia's Mate? 🤯♟️\n\nComment your ELO if you spotted 11. Ne7+! and 12. Qxh7+!! in 3 seconds! 👇\n\nFollow @prim.echess for daily engine-verified chess puzzles!\n\n#chess #chesspuzzle #anastasiasmate #queensacrifice #checkmate #chessreels",
        "steps": [
            {
                "uci": "e5c4",
                "narration": "Black just won a bishop... or did they?",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.00,
                "focus_sq": "c4",
                "label": "10... Nxc4??  •  GREEDY GRAB",
                "arrows": [],
            },
            {
                "is_puzzle_prompt": True,
                "narration": "Three seconds — how do you force checkmate in three moves?",
                "accent": [46, 238, 224],
                "zoom": 1.00,
                "label": "WHITE TO MOVE  •  3s TO SOLVE",
            },
            {
                "uci": "f5e7",
                "narration": "First, Knight e7 check! Sealing both g8 and g6 escape squares!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.44,
                "focus_sq": "e7",
                "label": "11. Ne7+!  •  ESCAPE SEALED",
                "arrows": [],
            },
            {
                "fast_chain": ["g8h8", "h5h7", "h8h7"],
                "narration": "Boom. After King h8, Queen takes h7 sacrifices your entire Queen!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "h7",
                "label": "12. Qxh7+!! Kxh7  •  QUEEN SAC",
                "arrows": [],
            },
            {
                "uci": "f3h3",
                "narration": "And Rook h3 delivers textbook Anastasia's checkmate! Did you see it?",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.50,
                "focus_sq": "h3",
                "label": "13. Rh3#  •  ANASTASIA'S MATE",
                "arrows": [],
            },
        ],
    },
    # 11. TACTICAL_PUZZLE #4 — Arabian Mate Corner Deflection Puzzle
    {
        "format": "TACTICAL_PUZZLE",
        "title": "Arabian Mate Corner Deflection Puzzle",
        "hero_side": "white",
        "format_badge": "TACTICAL PUZZLE",
        "header_title": "MATE IN 2",
        "header_tag": "PUZZLE",
        "header_subtitle": "Classic Rook + Knight Net",
        "motif_name": "ARABIAN MATE",
        "initial_fen": "7k/pbp2r1p/r4N2/7Q/3q4/6R1/PPP3PP/7K b - - 1 19",
        "caption": "The oldest checkmate pattern in chess history — did you spot it under 3 seconds? 🐴🏰\n\nComment 'ARABIAN' if you solved 20. Qxh7+!! 👇\n\nFollow @prim.echess for daily sharp chess puzzles!\n\n#chess #arabianmate #chesspuzzle #chesstactics #checkmate #chessreels",
        "steps": [
            {
                "uci": "d4b2",
                "narration": "Black grabs b2 — big mistake. Can you punish it?",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.00,
                "focus_sq": "b2",
                "label": "19... Qxb2??  •  POISONED PAWN",
                "arrows": [],
            },
            {
                "is_puzzle_prompt": True,
                "narration": "Three seconds — find White's ruthless mate in two!",
                "accent": [46, 238, 224],
                "zoom": 1.00,
                "label": "WHITE TO MOVE  •  3s TO SOLVE",
            },
            {
                "uci": "h5h7",
                "narration": "Boom. Queen takes h7 check! Forcing the Rook off the f7 guard!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "h7",
                "label": "20. Qxh7+!!  •  DEFLECTION",
                "arrows": [],
            },
            {
                "uci": "f7h7",
                "narration": "Black's Rook is forced to capture on h7, boxing in its own King!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.40,
                "focus_sq": "h7",
                "label": "20... Rxh7  •  SELF-BLOCK",
                "arrows": [],
            },
            {
                "uci": "g3g8",
                "narration": "Rook g8 checkmate! Protected by Knight f6 — pure Arabian Mate!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.50,
                "focus_sq": "g8",
                "label": "21. Rg8#  •  ARABIAN MATE",
                "arrows": [],
            },
        ],
    },
    # 12. OPENING_TRAP #3 — Traxler Counterattack Bxf2+!! King Hunt
    {
        "format": "OPENING_TRAP",
        "title": "Traxler Counterattack Bxf2+!! Blitz Trap",
        "hero_side": "black",
        "format_badge": "OPENING TRAP",
        "header_title": "TRAXLER COUNTERATTACK",
        "header_tag": "PLAY AS BLACK",
        "header_subtitle": "Crush Fried Liver Attackers",
        "motif_name": "TRAXLER BISHOP SAC",
        "caption": "Opponent tries the Fried Liver Attack with 4. Ng5? Hit them with THIS! 💀🔥\n\nHave you ever unleashed 5... Bxf2+!! in blitz? 👇\n\nFollow @prim.echess for lethal opening traps!\n\n#chess #traxler #friedliver #chesstraps #chessopenings #chessreels",
        "steps": [
            {
                "is_cold_open": True,
                "narration": "Opponent tries the Fried Liver? Sacrifice f2 and mate!",
                "accent": [46, 238, 224],
            },
            {
                "fast_chain": ["e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6", "Ng5", "Bc5"],
                "narration": "Ignore f7 completely and fire Bishop c5 — the Traxler Counterattack!",
                "accent": [75, 195, 255],
                "badge": None,
                "zoom": 1.00,
                "focus_sq": "c5",
                "label": "TRAXLER  •  4... Bc5!?",
                "arrows": [],
            },
            {
                "uci": "Nxf7",
                "narration": "White greedily forks your Queen and Rook on f7. Looks lost... right?",
                "accent": [255, 88, 88],
                "badge": "?!",
                "zoom": 1.28,
                "focus_sq": "f7",
                "label": "5. Nxf7?!  •  GREEDY FORK",
                "arrows": [],
            },
            {
                "uci": "Bxf2+",
                "narration": "Boom. Bishop takes f2 check! Dragging White's King out of cover!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "f2",
                "label": "5... Bxf2+!!  •  BISHOP SAC",
                "arrows": [],
            },
            {
                "fast_chain": ["Kf1", "Qe7", "Nxh8", "d5", "exd5", "Nd4"],
                "narration": "Let them take your Rook on h8 while Knight d4 storms in!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.00,
                "focus_sq": "d4",
                "label": "7. Nxh8 d5! 8. exd5 Nd4!",
                "arrows": [],
            },
            {
                "fast_chain": ["c3", "Bg4", "Qa4+", "Nd7", "Kxf2", "Qh4+", "Kg1", "Qe1+", "Bf1"],
                "narration": "Bishop g4 traps the Queen, and Queen h4 to e1 corners the King!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.38,
                "focus_sq": "e1",
                "label": "11... Qh4+! 12. Kg1 Qe1+!",
                "arrows": [],
            },
            {
                "uci": "Ne2#",
                "narration": "Brutal. Knight e2 checkmate — while White's Knight sits stuck on h8!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.50,
                "focus_sq": "e2",
                "label": "13... Ne2#  •  CHECKMATE",
                "arrows": [],
            },
        ],
    },
    # 13. BLUNDER_PUNISH #3 — Punish Automatic h3?? Knight-Kick in 6 Moves (Lazard Queen Trap Mate)
    {
        "format": "BLUNDER_PUNISH",
        "title": "Punish Automatic h3?? Knight-Kick in 6 Moves",
        "hero_side": "black",
        "format_badge": "HOW TO PUNISH",
        "header_title": "AUTOMATIC h3?? KICK",
        "header_tag": "CLUB PLAY",
        "header_subtitle": "Mate in 6 Moves as Black",
        "motif_name": "QUEEN-TRAP KNIGHT SAC",
        "caption": "Playing h3 on autopilot here gets you mated on Move 6! 💀♟️\n\nWould you have taken on e3 or lost your Queen? 👇\n\nFollow @prim.echess for ruthless blitz punishments!\n\n#chess #chesstraps #chesstips #blitzchess #checkmate #chessreels",
        "steps": [
            {
                "is_cold_open": True,
                "narration": "Opponent kicks your knight blindly? Mate them in six!",
                "accent": [255, 92, 92],
            },
            {
                "fast_chain": ["d4", "Nf6", "Nd2", "e5", "dxe5", "Ng4"],
                "narration": "Gambit e5 against d4 and jump your knight aggressively to g4!",
                "accent": [75, 195, 255],
                "badge": "!",
                "zoom": 1.00,
                "focus_sq": "g4",
                "label": "2... e5!? 3. dxe5 Ng4!",
                "arrows": [],
            },
            {
                "uci": "h3",
                "narration": "Almost everyone plays h3 on pure autopilot — fatal blunder!",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.32,
                "focus_sq": "h3",
                "label": "4. h3??  •  AUTOPILOT BLUNDER",
                "arrows": [],
            },
            {
                "uci": "Ne3",
                "narration": "Boom. Knight e3! Trapping White's Queen clean on d1!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "e3",
                "label": "4... Ne3!!  •  QUEEN TRAPPED",
                "arrows": [],
            },
            {
                "fast_chain": ["fxe3", "Qh4+", "g3"],
                "narration": "White must take with f takes e3 — opening Queen h4 check!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.38,
                "focus_sq": "h4",
                "label": "5. fxe3 Qh4+! 6. g3",
                "arrows": [],
            },
            {
                "uci": "Qxg3#",
                "narration": "Queen takes g3 checkmate on move six! Never play h3 blindly!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.50,
                "focus_sq": "g3",
                "label": "6... Qxg3#  •  6-MOVE MATE",
                "arrows": [],
            },
        ],
    },
]


# ---------------------------------------------------------------------------
# Dynamic Unused Idea Pools & 3-Layer Board/Move Anti-Duplicate Engine
# ---------------------------------------------------------------------------

KNOWN_OPENING_KEYS = [
    "englund", "stafford", "budapest", "siberian", "smith-morra", "alien gambit",
    "fishing pole", "albin", "lasker", "halosar", "blackburne", "shilling",
    "fried liver", "lolli", "traxler", "danish", "vienna", "copycat",
    "scholar", "early queen", "wayward", "damiano", "foolish f6", "greco",
    "opera", "morphy", "elephant", "tennison", "latvian", "milner-barry",
    "cambridge springs", "boden", "anastasia", "arabian", "mortimer",
    "dutch", "owen", "sea cadet", "légal", "legal's", "legals",
    "réti", "reti", "tartakower", "riga", "greek gift", "windmill",
    "evans gambit", "king's gambit", "muzio", "scotch gambit", "gorin",
    "rousseau", "schliemann", "jaenisch", "benko", "trompowsky", "jobava",
    "noah's ark", "epaulette", "dovetail", "hook mate", "philidor",
    "back-rank", "back rank", "corridor", "rubinstein", "evergreen", "anderssen",
    "kasparov", "deep blue", "spassky", "botvinnik", "capablanca", "alekhine",
]

FORMAT_IDEA_POOLS: dict[str, list[tuple[str, str]]] = {
    "TACTICAL_PUZZLE": [
        ("anastasia", "Anastasia's Mate: Knight on e7 + Queen sacrifice on h7 (`Qxh7+!! Kxh7 Rh5#`)"),
        ("arabian", "Arabian Mate: Rook + Knight corner checkmate after a Rook/Queen deflection sacrifice"),
        ("greek gift", "Classic Greek Gift sacrifice (`Bxh7+!! Kxh7 Ng5+ Kg8 Qh5`) leading to forced mate"),
        ("back rank", "Back-Rank Deflection (`Qe8+!! Rxe8 Rxe8#` or Queen lure overloading the back-rank defender)"),
        ("epaulette", "Epaulette Mate where the enemy King is boxed in on both sides by its own Rooks (`Qe6#`)"),
        ("dovetail", "Dovetail Mate (`Qe4#` / `Qf7#`) after a forcing Rook or Knight clearance sacrifice"),
        ("hook mate", "Hook Mate combining Rook, Knight, and protected Pawn around the enemy King"),
        ("windmill", "Torre-style Windmill discovered-check combination winning the enemy Queen + mate"),
        ("skewer", "Long-diagonal Bishop/Queen Skewer or X-Ray deflection winning the Queen clean"),
        ("clearance", "Clearance sacrifice vacating a key square/diagonal for an unstoppable mate in 2"),
        ("interference", "Interference sacrifice cutting communication between opponent's Rook and Queen"),
        ("pin_breaker", "Cross-pin / pinned-defender sacrifice (`Qxf6!! gxf6 Bh6#` style kingside knockout)"),
        ("king_hunt", " Sacrificial King Hunt dragging the enemy King to the 4th/5th rank for mate"),
        ("underpromo_mate", "Mid-game Knight underpromotion check (`=N+!!`) delivering immediate fork or mate"),
        ("double_rook", "Lawnmower / Blind Swine Rooks (`Rxg7+!! Rxg7 Qf8+ Rg8 Qf6+`) forced mate in 3"),
    ],
    "OPENING_TRAP": [
        ("danish", "Danish Gambit (`1.e4 e5 2.d4 exd4 3.c3`) rapid two-bishop checkmate miniature"),
        ("fried liver", "Fried Liver / Lolli Attack (`6.Nxf7!!` or `d4 + O-O`) crushing `...Ke6`"),
        ("traxler", "Traxler Counterattack (`4...Bc5!? 5.Nxf7 Bxf2+!!`) mating the greedy White King"),
        ("vienna", "Vienna Gambit (`1.e4 e5 2.Nc3 Nf6 3.f4 exf4?! 4.e5!`) trapping the Knight / kingside crush"),
        ("elephant", "Elephant Gambit (`1.e4 e5 2.Nf3 d5!?`) fast Queen trap or `Bb4+` discovery"),
        ("latvian", "Latvian Gambit (`1.e4 e5 2.Nf3 f5!?`) tactical kingside ambush"),
        ("tennison", "Tennison Gambit (`1.Nf3 d5 2.e4 dxe4 3.Ng5`) 6-move `Nxf7` discovered-attack Queen win"),
        ("milner-barry", "French Defense Milner-Barry Gambit (`6.Bd3 Bd7 7.O-O Nxd4?! 8.Nxd4 Qxd4 9.Bb5!!`) Queen win"),
        ("cambridge springs", "Queen's Gambit Declined Cambridge Springs (`...Qa5` + `...Ne4` + `...Bb4`) trap"),
        ("evans gambit", "Evans Gambit (`4.b4 Bxb4 5.c3 Ba5 6.d4`) rapid f7/d8 tactical knockout"),
        ("scotch gambit", "Scotch Gambit (`4.Bc4 Bc5 5.Ng5` or `c3`) rapid kingside sacrifice miniature"),
        ("king's gambit", "King's Gambit Muzio Sacrifice (`O-O!!` leaving Ng1/Nf3 hanging for `Qxf7#`)"),
        ("rousseau", "Rousseau Gambit (`1.e4 e5 2.Nf3 Nc6 3.Bc4 f5!?`) punishing `4.exf5` or `4.Ng5`"),
        ("noah's ark", "Ruy Lopez Noah's Ark Trap (`...c5` and `...c4`) trapping White's Bishop -> winning attack"),
        ("trompowsky", "Trompowsky / Jobava London `Nb5` -> `Nxc7+` fork & Queen trap miniature"),
        ("sicilian dragon", "Sicilian Levenfish / Dragon miniature (`Bxf7+` / `Nxe5` Queen trap in 8 moves)"),
    ],
    "BLUNDER_PUNISH": [
        ("premature bg4", "Premature `...Bg4` pin before castling refuted by `Bxf7+!` + `Ne5+` / `Qxg4` winning clean"),
        ("h6 g5 pin break", "Reckless `h6` + `g5??` uncastled pin-break punished by `Nxg5!! hxg5 Qxg5` mate/crush"),
        ("poisoned b2 pawn", "Greedy early `...Qxb2??` pawn-grabbing Queen getting trapped in broad daylight"),
        ("early h3 a3", "Passive wasted `h3`/`a3` moves against rapid center opening (`d4` + `Bc5` + `Ng4` f2 crush)"),
        ("premature qxe5", "Greedy Queen capture in the center (`Qxe5??`) walking into a `Re1` / `Bb5+` deadly pin"),
        ("blind castling", "Automatic kingside `O-O??` straight into a Greek Gift `Bxh7+!!` forced mate"),
        ("mirror bishop", "Symmetrical Four Knights / Italian copycat `...Bg4` punished by `Nd5` + `Nxf6+`"),
        ("scandi qd6", "Careless Scandinavian Queen retreat walking into `Nb5` / `Bf4` tactical skewer"),
        ("philidor bg4", "Passive Philidor `...Bg4??` punished instantly by Legal-style `Bxf7+` + `Nxe5`"),
        ("greedy c2 fork", "Opponent hunting a cheap `...Nxc2` fork while getting checkmated on `f7`!"),
        ("caro qd8 trap", "Caro-Kann careless `4...Nf6 5.Ng3 h6?! 6.Nf3 Bg4??` or `Qe2` smother/pin punish"),
        ("french f6 blunder", "Amateur breaking a pin with `...f6??` allowing immediate `Nh4` / `Qh5+` collapse"),
    ],
    "GM_LEGEND": [
        ("carlsen_ernst_2004", "REAL historical game: 13-year-old Magnus Carlsen vs Sipke Ernst (Wijk aan Zee 2004) Caro-Kann Bxh6!! + Rxh6+!! ending in 29.Qd7#"),
        ("fischer_myagmarsuren_1967", "REAL historical game: Bobby Fischer vs Myagmarsuren (Sousse Interzonal 1967) King's Indian Attack 31.Qxh7+!! Kxh7 32.hxg6+ Kg8 33.Rh8#"),
        ("tal_tringov_1964", "REAL historical game: Mikhail Tal vs Georgi Tringov (Amsterdam Interzonal 1964) Modern Defense 15.Bxf7+!! sacrificial mate net"),
        ("fischer_fine_1963", "REAL historical game: Bobby Fischer vs Reuben Fine (New York 1963) 17-move Evans Gambit tactical demolition"),
        ("carlsen_karjakin_2016", "REAL historical game: Magnus Carlsen vs Sergey Karjakin (NYC 2016 World Championship Tiebreak) 50.Qh6+!! Queen sacrifice checkmate"),
        ("fischer_benko_1963", "REAL historical game: Bobby Fischer vs Pal Benko (US Championship 1963-64) 19.Rf6!! blocking f6 for unstoppable e5/Qxh7#"),
        ("tal_larsen_1965", "REAL historical game: Mikhail Tal vs Bent Larsen (Bled Candidates 1965 Game 10) speculative 16.Nd5!! Sicilian sacrifice"),
        ("nakamura_krasenkow_2007", "REAL historical game: Hikaru Nakamura vs Michal Krasenkow (Barcelona 2007) Queen/kingside sacrificial mating attack"),
    ],
}


def _normalize_opening_key(title: str) -> str:
    """Extracts core opening/trap/game keywords so we never publish the same trap or famous game twice."""
    low = title.lower()
    for k in KNOWN_OPENING_KEYS:
        if k in low:
            # Unify accents/aliases
            if k in ("réti", "reti", "tartakower"):
                return "reti"
            if k in ("légal", "legal's", "legals"):
                return "legal"
            if k in ("back-rank", "back rank"):
                return "back rank"
            if k in ("scholar", "early queen", "wayward"):
                return "scholar"
            if k in ("damiano", "foolish f6"):
                return "damiano"
            if k in ("albin", "lasker"):
                return "albin"
            return k
    return re.sub(r"[^a-z0-9]+", " ", low).strip()[:32]


def extract_episode_signature(ep: dict) -> dict:
    """Replays an episode on python-chess to compute deterministic board & move-sequence fingerprints."""
    if not isinstance(ep, dict):
        return {"title": "", "opening_key": "", "final_board_fen": "", "tail_uci": "", "head_uci": "", "full_uci": ""}
    title = str(ep.get("title", "")).strip()
    sig: dict = {
        "title": title,
        "opening_key": _normalize_opening_key(title),
        "final_board_fen": "",
        "tail_uci": "",
        "head_uci": "",
        "full_uci": "",
    }
    try:
        had_initial_fen = False
        pre_raw = ep.get("pre_moves") or ep.get("setup_moves") or ep.get("initial_moves")
        if pre_raw:
            board = chess.Board()
            for tok in _coerce_move_list(pre_raw):
                mv = _apply_move_token(board, tok)
                if mv is None:
                    return sig
                board.push(mv)
            had_initial_fen = True
        elif ep.get("initial_fen"):
            board = chess.Board(ep["initial_fen"])
            had_initial_fen = True
        else:
            board = chess.Board()

        raw_steps = ep.get("steps", [])
        if not isinstance(raw_steps, list):
            return sig
        ucis: list[str] = []
        for st in raw_steps:
            if isinstance(st, dict) and (st.get("is_vs_intro") or st.get("is_cold_open") or st.get("is_puzzle_prompt")):
                continue
            rm = _extract_step_moves(st)
            for tok in rm:
                mv = _apply_move_token(board, tok)
                if mv is None:
                    return sig
                board.push(mv)
                ucis.append(mv.uci())

        if ucis:
            sig["final_board_fen"] = board.board_fen()
            sig["tail_uci"] = " ".join(ucis[-3:]) if len(ucis) >= 3 else " ".join(ucis)
            sig["full_uci"] = " ".join(ucis)
            if not had_initial_fen and len(ucis) >= 8:
                sig["head_uci"] = " ".join(ucis[:8])
    except Exception:
        pass
    return sig


def collect_used_signatures(hist_data: dict | None = None) -> list[dict]:
    """Loads every published episode signature from history.json, episodes/*.json, and used bank items."""
    data = hist_data or load_history_data()
    used_titles = data.get("used_titles", [])
    used_title_set = {t.strip().lower() for t in used_titles if isinstance(t, str)}

    by_key: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()

    def _add_sig(s: dict):
        pair = (s.get("title", "").lower(), s.get("tail_uci", ""))
        if pair in seen_pairs:
            return
        seen_pairs.add(pair)
        by_key.append(s)

    for s in data.get("used_signatures", []):
        if isinstance(s, dict):
            _add_sig(s)

    if EPISODES_DIR.exists():
        for p in sorted(EPISODES_DIR.glob("*.json")):
            try:
                ep_obj = json.loads(p.read_text(encoding="utf-8"))
                _add_sig(extract_episode_signature(ep_obj))
            except Exception:
                continue

    for bank_ep in VERIFIED_EPISODE_BANK:
        if bank_ep.get("title", "").strip().lower() in used_title_set:
            _add_sig(extract_episode_signature(bank_ep))

    return by_key


def _is_motif_on_cooldown(candidate_title: str, used_titles: list[str]) -> bool:
    """Prevents repetitive checkmate motifs (especially smothered mate & underpromotion!) across recent episodes."""
    low = candidate_title.lower()
    if "smother" in low:
        recent_10 = " ".join(used_titles[-10:]).lower()
        if "smother" in recent_10:
            return True
    if "underpromot" in low:
        recent_8 = " ".join(used_titles[-8:]).lower()
        if "underpromot" in recent_8:
            return True
    if any(k in low for k in ("queen sac", "queen sacrifice")):
        recent_2 = " ".join(used_titles[-2:]).lower()
        if any(k in recent_2 for k in ("queen sac", "queen sacrifice")):
            return True
    return False


def _is_trap_already_used(candidate_title: str, used_titles: list[str]) -> bool:
    cand_norm = candidate_title.strip().lower()
    for u in used_titles:
        if u.strip().lower() == cand_norm:
            return True
    c_key = _normalize_opening_key(candidate_title)
    if len(c_key) >= 4:
        for u in used_titles[-45:]:
            if _normalize_opening_key(u) == c_key:
                return True
    return False


def check_episode_duplicate(
    candidate_ep: dict,
    used_titles: list[str],
    used_sigs: list[dict],
) -> tuple[bool, str]:
    """
    Strict 3-layer anti-duplicate gate:
    1) Title & opening/game keyword collision
    2) Motif cooldown (smothered mate / underpromotion / back-to-back queen sac)
    3) Board-level & UCI move-sequence collision (catches identical games like Reti's Immortal under a new title!)
    """
    if not isinstance(candidate_ep, dict):
        return False, ""
    title = str(candidate_ep.get("title", "")).strip()
    if _is_trap_already_used(title, used_titles):
        return True, f"Opening/game '{title}' was already published recently — choose a completely different opening, trap, or famous game!"
    if _is_motif_on_cooldown(title, used_titles):
        return (
            True,
            f"Motif in '{title}' is on cooldown (recently used). Pick a fresh tactical motif (e.g. back-rank deflection, Greek Gift, skewer, clearance, interference, Arabian/Anastasia/Epaulette mate, or trapped piece)!",
        )

    cand_sig = extract_episode_signature(candidate_ep)
    c_fen = cand_sig.get("final_board_fen", "")
    c_tail = cand_sig.get("tail_uci", "")
    c_full = cand_sig.get("full_uci", "")
    c_head = cand_sig.get("head_uci", "")

    for prev in used_sigs:
        prev_title = prev.get("title", "previous episode")
        if c_full and prev.get("full_uci") and c_full == prev["full_uci"]:
            return True, f"Exact move sequence matches already-published episode '{prev_title}'! Generate a brand-new chess game/combination."
        if c_fen and prev.get("final_board_fen") and c_fen == prev["final_board_fen"]:
            return True, f"Final checkmate/climax board position is identical to already-published episode '{prev_title}'! Pick a different game."
        if c_tail and len(c_tail.split()) >= 3 and prev.get("tail_uci") == c_tail:
            return True, f"Climax tactical moves ({c_tail}) are identical to already-published episode '{prev_title}'! Pick a completely different tactic."
        if c_head and prev.get("head_uci") and c_head == prev["head_uci"]:
            # If first 8 plies from start are identical AND same tail move square, reject
            if c_tail[-2:] == prev.get("tail_uci", "")[-2:]:
                return True, f"Opening trap line ({c_head}) duplicates already-published episode '{prev_title}'! Pick a different opening variation."

    # Also check if final checkmate is actually a smothered mate on the board when smothered mate is on cooldown
    recent_10 = " ".join(used_titles[-10:]).lower()
    if "smother" in recent_10 and c_fen and c_tail:
        last_uci = c_tail.split()[-1]
        # Knight move delivering mate while smothered is on cooldown: inspect board
        try:
            b = chess.Board(candidate_ep["initial_fen"]) if candidate_ep.get("initial_fen") else chess.Board()
            last_piece = None
            raw_steps = candidate_ep.get("steps", [])
            if isinstance(raw_steps, list):
                for st in raw_steps:
                    if isinstance(st, dict) and (st.get("is_vs_intro") or st.get("is_cold_open") or st.get("is_puzzle_prompt")):
                        continue
                    rm = _extract_step_moves(st)
                    for tok in rm:
                        mv = _apply_move_token(b, tok)
                        if mv:
                            last_piece = b.piece_type_at(mv.from_square)
                            b.push(mv)
            if b.is_checkmate() and last_piece == chess.KNIGHT:
                king_sq = b.king(b.turn)
                if king_sq is not None:
                    adj = [sq for sq in chess.SQUARES if chess.square_distance(king_sq, sq) == 1]
                    if all(b.color_at(sq) == b.turn for sq in adj):
                        return True, f"Board position ends in a smothered mate ({last_uci}), which is currently on cooldown! Use a non-smothered checkmate or Queen capture."
        except Exception:
            pass

    return False, ""


def _sample_fresh_ideas(target_fmt: str, used_titles: list[str], k: int = 6) -> str:
    pool = FORMAT_IDEA_POOLS.get(target_fmt, [])
    used_blob = " ".join(used_titles[-45:]).lower()
    used_keys = {_normalize_opening_key(u) for u in used_titles[-45:]}
    fresh = [
        desc
        for key, desc in pool
        if key not in used_blob and _normalize_opening_key(key) not in used_keys
    ]
    rng = random.SystemRandom()
    chosen = rng.sample(fresh, min(k, len(fresh))) if fresh else [desc for _, desc in rng.sample(pool, min(k, len(pool)))]
    return "\n".join(f"- {item}" for item in chosen)


def _build_stage1_prompt_for_format(
    target_fmt: str,
    used_titles: list[str],
    used_sigs: list[dict],
    err_note: str,
) -> str:
    used_str = json.dumps(used_titles[-45:], indent=2)
    banned_tails = [
        f"{s.get('title')}: [{s.get('tail_uci')}]"
        for s in used_sigs[-25:]
        if s.get("tail_uci")
    ]
    banned_tails_str = "\n".join(f"  * {bt}" for bt in banned_tails[-18:])
    fresh_ideas = _sample_fresh_ideas(target_fmt, used_titles, k=6)
    players_desc = json.dumps(
        {k: {"name": v["name"], "subtitle": v["subtitle"]} for k, v in AVAILABLE_PLAYERS.items()},
        indent=2,
    )

    san_rule = (
        "CRITICAL NOTATION RULE: Write EVERY chess move in Standard Algebraic Notation (SAN, e.g. "
        '"e4", "Nf3", "Bc4", "Bxf7+", "O-O", "Qxh7+", "Rh8#" — NEVER raw coordinate guesses like "f6e8" or "e7e4"!). '
        "Our python-chess engine parses SAN directly into verified board moves."
    )
    banned_block = f"""{san_rule}
Already published episodes — STRICTLY FORBIDDEN to repeat ANY of these games, traps, or final checkmate combinations (even under a different title!):
{used_str}
Banned recent tactical endings (UCI):
{banned_tails_str}"""

    if target_fmt == "TACTICAL_PUZZLE":
        return f"""You are a Grandmaster chess puzzle composer creating a brand-new, 100%-original 22-second TACTICAL_PUZZLE episode for @prim.echess.
{err_note}
{banned_block}

CREATE ONE 100%-LEGAL, RAZOR-SHARP TACTICAL PUZZLE STARTING DIRECTLY IN THE MID-GAME!
How to guarantee 100% legal mid-game setup WITHOUT inventing invalid FENs:
- Provide `"pre_moves"`: an array of 10 to 26 legal moves from the starting chess board (a real tactical game or sharp main-line opening) leading right up to the opponent's last move before the combination!
- Then provide `"steps"` (5 to 6 JSON objects, using `"uci"` for single moves and `"fast_chain"` for 2+ moves):
  - `steps[0]`: `{{"uci": "<opponent_blunder_move>"}}` — Opponent plays their natural-looking blunder or final defensive move (NO `is_cold_open` on TACTICAL_PUZZLE!).
  - `steps[1]`: `{{"is_puzzle_prompt": true}}` (pauses for 3 seconds on `hero_side`'s turn so the viewer can solve it!).
  - `steps[2]`: `{{"uci": "<hero_brilliant_move>", "badge": "!!"}}` — `hero_side` plays ONE brilliant sacrifice or killer tactical move.
  - `steps[3..N]`: Play ALL forced replies ALL THE WAY to the final `"#"` CHECKMATE move on the board (strongly preferred!) or the actual capture of the opponent's Queen! Do NOT stop 1 move early!

Fresh UNUSED tactical motifs you can draw inspiration from (or invent another 100%-legal gem not in the banned list):
{fresh_ideas}

Return ONLY a single JSON object (NOT a list) with:
`"format": "TACTICAL_PUZZLE"`, `"title"`, `"hero_side"` ("white" or "black"),
`"header_title"` (e.g. "MATE IN 2" or "MATE IN 3"), `"header_tag"` (e.g. "PUZZLE" or "CALCULATE"),
`"header_subtitle"` (e.g. "Find The Deflection"), `"motif_name"` (e.g. "DEFLECTION + MATE"),
`"pre_moves"` (list of SAN/UCI moves from initial chess board), and `"steps"`."""

    if target_fmt == "OPENING_TRAP":
        return f"""You are a Grandmaster opening coach creating a brand-new, 100%-original 25-second OPENING_TRAP episode for @prim.echess.
{err_note}
{banned_block}

Select ONE deadly, practical, 100%-legal chess OPENING TRAP (6 to 12 full moves) that club/blitz players can actually win with tonight — and that has NEVER been covered in the banned list above!
Fresh UNUSED opening trap ideas to consider (or pick another sharp, legal opening trap not in the banned list):
{fresh_ideas}

STRICT STRUCTURE (6 to 8 steps total, using `"fast_chain"` for 2+ moves and `"uci"` for single moves):
- `steps[0]`: `{{"is_cold_open": true}}` (our renderer automatically flashes forward to the climax board position for 2 seconds!).
- `steps[1]` (and optional `steps[2]`): `{{"fast_chain": ["e4", "e5", ...]}}` — Compress early opening moves briskly (4 to 8 plies per step) so we reach the critical trap within 5 seconds!
- Key opponent blunder (`??`), your brilliant move (`!!`), and final checkmate (`#` or actual capture winning the enemy Queen/trapped piece clean): give them single-move `"uci"` steps! Play the moves ALL THE WAY to `#` or the decisive capture!

Return ONLY a single JSON object (NOT a list) with:
`"format": "OPENING_TRAP"`, `"title"`, `"hero_side"` ("white" or "black"),
`"header_title"` (UPPERCASE opening name, max 22 chars), `"header_tag"` ("PLAY AS WHITE" or "PLAY AS BLACK"),
`"header_subtitle"` (short hook, max 34 chars), `"motif_name"` (e.g. "DEFLECTION CHECKMATE"), and `"steps"`."""

    if target_fmt == "BLUNDER_PUNISH":
        return f"""You are a practical chess coach creating a brand-new, 100%-original 24-second BLUNDER_PUNISH episode ("How to Punish Annoying Amateur Moves") for @prim.echess.
{err_note}
{banned_block}

Show how to RUTHLESSLY PUNISH one common amateur chess mistake (700-1500 ELO) in 6 to 12 legal moves, ending in ACTUAL CHECKMATE (`#`) on the board or capturing their Queen/trapped piece clean!
Fresh UNUSED amateur blunders to consider (pick ONE you know 100% legal moves for and play all the way to `#` or the decisive capture):
{fresh_ideas}

STRICT STRUCTURE (6 to 8 steps total, using `"fast_chain"` for 2+ moves and `"uci"` for single moves):
- `steps[0]`: `{{"is_cold_open": true}}` (flashes forward to the punishment position!).
- `steps[1..N]`: Show the amateur mistake (`??`) briskly (`"fast_chain"` for setup, single `"uci"` for the blunder, refutation `!!`, and `#` / decisive capture).

Return ONLY a single JSON object (NOT a list) with:
`"format": "BLUNDER_PUNISH"`, `"title"`, `"hero_side"` ("white" or "black"),
`"header_title"` (e.g. "PREMATURE Bg4 PIN" or "POISONED b2 PAWN"), `"header_tag"` ("CLUB PLAY"),
`"header_subtitle"` (max 34 chars), `"motif_name"` (max 24 chars), and `"steps"`."""

    # Default: GM_LEGEND (~28% of channel — STRICTLY REAL HISTORICAL GM GAMES, ZERO FAKE "WHAT IF" AMATEUR BLUNDERS!)
    return f"""You are an authoritative chess historian & Grandmaster analyst creating a 100%-AUTHENTIC 26-second GM_LEGEND episode for @prim.echess.
{err_note}
{banned_block}

Available featured Grandmaster portrait keys (use ONE of `magnus_carlsen`, `bobby_fischer`, `mikhail_tal`, or `hikaru_nakamura` for the winning `hero_side`):
{players_desc}

Real historical GM brilliancies & ideas to draw from (or pick another 100%-real historical game played by Carlsen, Fischer, Tal, or Nakamura not in the banned list):
{fresh_ideas}

CRITICAL AUTHENTICITY RULES (READ CAREFULLY):
- NEVER invent fake "What If Magnus played Hikaru" or "What If Tal played Fischer" games with 6-move beginner blunders! Viewers hate fake GM games.
- Use a REAL historical game actually played by the featured GM (provide `"pre_moves"` of 10 to 34 legal moves from move 1 reaching the critical tactical turning point, OR replay a real 10-19 move GM miniature from move 1).
- Unless the real game was actually played head-to-head between two roster GMs above, provide `"black_player_custom"` (if `hero_side` is `"white"`) or `"white_player_custom"` (if `hero_side` is `"black"`) with the REAL opponent's name, year, and tournament:
  e.g. `{{"name": "GM Bent Larsen", "tag": "1965", "subtitle": "Bled Candidates Match", "era": "BLED 1965"}}`.
- Play the combination all the way to ACTUAL CHECKMATE (`#`) on the board (if the real opponent resigned 1-2 moves before forced checkmate, play out the 1-2 forced mate moves to `#` so the viewer sees why they resigned!) or a clean Queen win!

STRICT STRUCTURE (5 to 8 steps total, using `"fast_chain"` for 2+ moves and `"uci"` for single moves):
- `steps[0]`: `{{"is_vs_intro": true}}` (snappy 2-second historical matchup splash).
- Give the critical sacrifice (`!!`) and final checkmate (`#`) their own single-move `"uci"` steps!

Return ONLY a single JSON object (NOT a list) with:
`"format": "GM_LEGEND"`, `"title"` (include GM name + event/year, NEVER "What If..."), `"hero_side"` ("white" or "black"),
`"white_player"`, `"black_player"`, optional `"white_player_custom"` / `"black_player_custom"`, optional `"pre_moves"`, and `"steps"`."""


def generate_two_stage_ai_episode(
    api_key: str,
    used_titles: list[str],
    target_format: str = "TACTICAL_PUZZLE",
    feedback_error: str = "",
    used_sigs: list[dict] | None = None,
    ready_draft: dict | None = None,
    hook_style: str = "challenge",
) -> dict:
    """
    Two-Call Fact-Locked Multi-Format Chess Pipeline (optimized for Free-Tier RPD quotas):
    Call 1: Gemini proposes a legal, 100%-original game/puzzle tailored to `target_format`.
    Engine Pass: Stockfish + python-chess verifies 100% move legality, auto-completes short forced mates/captures,
                 and rejects any title/opening/board/move duplicate against all historical episodes.
    Call 2: Gemini writes ultra-crisp narration strictly locked to `step_facts`, audited deterministically in Python.
    """
    client = make_genai_client(api_key)
    sigs = used_sigs if used_sigs is not None else collect_used_signatures()
    err_note = f"\nCRITICAL FIX REQUIRED FROM PREVIOUS ATTEMPT:\n{feedback_error}\n" if feedback_error else ""

    if ready_draft is not None:
        draft_ep = json.loads(json.dumps(ready_draft))
    else:
        stage1_prompt = _build_stage1_prompt_for_format(target_format, used_titles, sigs, err_note)
        draft_ep = call_gemini_json(client, stage1_prompt, temperature=0.82, models_override=GEMINI_STAGE1_MODELS)
    draft_ep["format"] = target_format
    for key in ("header_title", "header_tag", "header_subtitle"):
        if _UNVERIFIED_STAT.search(str(draft_ep.get(key, ""))):
            draft_ep.pop(key)  # ensure_format_metadata fills a neutral default

    # Fast pre-check on title before firing Stockfish
    is_dup_fast, dup_reason_fast = check_episode_duplicate(draft_ep, used_titles, sigs)
    if is_dup_fast and ready_draft is None:  # Lichess puzzles are tracked by id, their titles may share a motif
        raise ValueError(dup_reason_fast)

    ok, reason, step_facts = analyze_and_verify_game(draft_ep, require_climax=True)
    if not ok:
        raise ValueError(reason)

    # Post-Stockfish board & move fingerprint check (catches auto-extended mates too!)
    is_dup_board, dup_reason_board = check_episode_duplicate(draft_ep, used_titles, sigs)
    if is_dup_board and ready_draft is None:
        raise ValueError(dup_reason_board)

    fmt = draft_ep["format"]
    if fmt == "GM_LEGEND":
        w_cust = draft_ep.get("white_player_custom")
        b_cust = draft_ep.get("black_player_custom")
        w_name = w_cust["name"] if isinstance(w_cust, dict) and w_cust.get("name") else AVAILABLE_PLAYERS[draft_ep["white_player"]]["name"]
        b_name = b_cust["name"] if isinstance(b_cust, dict) and b_cust.get("name") else AVAILABLE_PLAYERS[draft_ep["black_player"]]["name"]
        hero_p = w_name if draft_ep["hero_side"] == "white" else b_name
        opp_p = b_name if draft_ep["hero_side"] == "white" else w_name
        persona_rule = (
            f"REAL Historical GM Game: Hero ({draft_ep['hero_side'].upper()}) = {hero_p}, Opponent = {opp_p}. "
            f"Refer to {hero_p} and {opp_p} authentically (NEVER say 'What if' — this is a real game!)."
        )
    elif fmt == "TACTICAL_PUZZLE":
        persona_rule = (
            f"Format is TACTICAL_PUZZLE (NO Grandmaster avatars on screen — NEVER mention Tal, Hikaru, Magnus, Fischer, Caro, or Witty!). "
            f"Refer ONLY to 'White', 'Black', or 'you'. "
            f"CRITICAL: On the `is_puzzle_prompt` step, challenge the viewer ('{draft_ep['hero_side'].capitalize()} to move — can you spot the brilliant sacrifice?') "
            f"WITHOUT naming the solution square of the next step!"
        )
    elif fmt == "OPENING_TRAP":
        persona_rule = (
            f"Format is OPENING_TRAP taught directly to the viewer playing {draft_ep['hero_side'].upper()} "
            f"(NO Grandmaster avatars on screen — NEVER mention Tal, Hikaru, Magnus, Fischer, Caro, or Witty!). "
            f"Speak in second person ('you', 'your opponent', 'White', 'Black')."
        )
    else:
        persona_rule = (
            f"Format is BLUNDER_PUNISH teaching the viewer ({draft_ep['hero_side'].upper()}) how to punish an amateur mistake "
            f"(NO Grandmaster avatars on screen — NEVER mention Tal, Hikaru, Magnus, Fischer, Caro, or Witty!). "
            f"Speak directly to the viewer ('you', 'your opponent', 'White', 'Black')."
        )

    base_draft_json = json.dumps(draft_ep)
    nar_err = ""
    last_nar_exc: Exception | None = None

    for _nar_try in range(3):
        working_ep = json.loads(base_draft_json)
        nar_fix_block = f"\nCRITICAL SCRIPT FIX FROM PREVIOUS DRAFT:\n{nar_err}\n" if nar_err else ""

        stage2_prompt = f"""You are a high-retention chess Shorts/Reels scriptwriter (@chess_strive pacing) writing a 100%-original voiceover for a Stockfish-verified episode!
{nar_fix_block}Format: {fmt}
Title: {working_ep.get('title')}
{persona_rule}

100% VERIFIED GROUND-TRUTH BOARD FACTS FOR EVERY STEP (computed by python-chess + Stockfish):
{json.dumps(step_facts, indent=2)}

PACING & FIRST-1.5-SECOND HOOK RULES (CRITICAL — SCROLL-STOPPING):
1. STEP 0 HOOK (`step_index = 0`) MUST BE AN INSTANT PATTERN-INTERRUPT (4 to 8 words MAX, <1.8s spoken! Cut EVERY filler word):
   - The whole hook is printed on screen from the first frame, so it must make sense when READ in one glance and must match the position shown.
   - REQUIRED HOOK STYLE FOR THIS VIDEO: {learning.HOOK_STYLES[hook_style]}
{learning.hook_examples()}   - STRICTLY FORBIDDEN dull openers on Step 0: NEVER start with "Watch...", "In this...", "Today...", "Here is...", "See how...", "Let's...", or "This is...".
   - Hit the payoff, paradox, or challenge in the VERY FIRST 3 words ("you", a bold question, or a dare). NEVER invent percentages, player statistics or ratings — they are forbidden.
   - ALWAYS talk directly to the viewer using **"you" / "your"** in the hook AND throughout the script (e.g. "Looks free. Would you take?", "Your opponent pins Bg4 — punish it instantly!", "If you fall for this, it's over in seven.").
     * Ego Challenge (TACTICAL_PUZZLE): e.g. "You have one winning move. Where?" or "Can you find this mate?"
     * Forbidden Blitz Weapon (OPENING_TRAP): e.g. "Sacrifice f7. Mate them in seven." or "This bishop is bait. Don't bite."
     * Time-Clash / Audacious Bet (GM_LEGEND): e.g. "Tal sacrificed two pieces here. Would you?" or "Fischer crushed this in twelve moves. How?"
     * Annoying Habit Callout (BLUNDER_PUNISH): e.g. "Opponent pins early? Win their piece."
2. Keep the rest of the video TIGHT (target 15-20 seconds total). One idea per sentence, no repetition:
   - Puzzle Prompt (`is_puzzle_prompt`): **5 to 10 words MAX** (e.g. "Three seconds — what do you sacrifice for forced mate?").
   - Gameplay move steps: **5 to 11 words MAX**! Total script across all steps MUST be **under 58 words**!
2b. VOICE (CRITICAL — one voice reads the whole script in a single take, so it must flow as connected speech):
   - Write like a strong player showing a friend something good: calm, dry, confident. Contractions are fine.
   - Each sentence follows from the previous one ("so", "but now", "which means"). It must sound natural read aloud from start to end.
   - Say WHY a move works in plain words (what it attacks, what it takes away), not that it is amazing.
   - At most ONE interjection in the whole script, and only if it is funny. Never "Boom", "Brutal", "Oof", "Yikes".
   - Spell moves the way people say them: "knight to e3", "queen takes g3", "castles".
   - NO ALL-CAPS words. Max ONE exclamation mark per step; prefer "." , "..." and "?" otherwise.
   - Interjections count toward the word limits; facts rules below still apply 100%.
2c. RETENTION & REWATCH (keep viewers till the last second):
   - End the final line with a crisp takeaway or sly jab that invites a comment or rewatch (e.g. "Checkmate. Would you have taken?" or "Queen won — never grab that pawn!").
3. ZERO HALLUCINATIONS:
   - Strictly match `moves_played`, `last_moved_piece`, `last_captured_piece`, `is_check`, `is_checkmate`, and `climax_detail`!
   - NEVER call a checkmating piece "trapped"!
   - NEVER say "captures the Queen" unless `moves_played` explicitly contains `captures ... Queen`!
   - NEVER say "Checkmate" on a step where `is_checkmate` is `false`!
   - On the final step (`step_index = {len(step_facts) - 1}`): announce checkmate if `is_checkmate` is `true`, or announce the exact piece/Queen won shown in `climax_detail` if `climax_type` is `DECISIVE_MATERIAL_WIN`, and briefly say WHY.
4. Return a single JSON object (NOT a list) with:
   - `"viral_title"`: punchy YouTube Shorts title (4 to 9 words, curiosity/ego/shock, NO hashtags, e.g. `"This Move-6 Trap Is Brutal"` or `"Why You Can't Take This Bishop"`).
   - `"caption"`: punchy Reel/Short caption written for chess-culture engagement. Include: (1) a bold/funny debate hook line, (2) an easy comment prompt ("Comment your ELO if you saw it"), (3) `Follow @prim.echess`, and (4) 5 focused hashtags.
   - `"step_updates"`: array of `{len(step_facts)}` objects in exact order `0..{len(step_facts) - 1}`, each with:
     - `"narration"`: string (1 crisp sentence ending with `.`, `!`, or `?`)
     - `"accent"`: `[R, G, B]` highlight color
     - `"label"`: ASCII-only pill text (e.g. `"6... Nxe4!!  •  QUEEN SACRIFICE"`, NO emojis!)
     - `"arrows"`: optional 0-2 tactical arrows `[["from_sq", "to_sq", [R, G, B, 210]]]` for move steps.

Return ONLY valid JSON."""

        try:
            nar_data = call_gemini_json(client, stage2_prompt, temperature=0.78)
            updates = nar_data.get("step_updates", [])
            if not isinstance(updates, list) or len(updates) != len(working_ep["steps"]):
                raise ValueError(
                    f"Expected {len(working_ep['steps'])} step_updates, got {len(updates) if isinstance(updates, list) else type(updates).__name__}."
                )

            working_ep["caption"] = str(
                nar_data.get("caption", f"{working_ep['title']}! Follow @prim.echess #chess #chessreels")
            )
            if _UNVERIFIED_STAT.search(working_ep["caption"]):
                raise ValueError("Caption contains an invented statistic or rating. Remove all percentages and ELO numbers.")
            vt = str(nar_data.get("viral_title", "")).strip()
            if 12 <= len(vt) <= 68 and not _UNVERIFIED_STAT.search(vt) and not _is_motif_on_cooldown(vt, used_titles):
                working_ep["shorts_title"] = vt
            for idx, upd in enumerate(updates):
                st = working_ep["steps"][idx]
                if isinstance(upd, str):
                    st["narration"] = upd.strip()
                    continue
                if not isinstance(upd, dict):
                    raise ValueError(f"step_updates[{idx}] must be an object, got {type(upd).__name__}.")
                st["narration"] = str(upd.get("narration", "")).strip()
                if isinstance(upd.get("accent"), list) and len(upd["accent"]) == 3 and all(isinstance(c, (int, float)) for c in upd["accent"]):
                    st["accent"] = [int(c) for c in upd["accent"]]
                if not (st.get("is_vs_intro") or st.get("is_cold_open")):
                    if upd.get("label"):
                        st["label"] = sanitize_ascii_label(str(upd["label"]))
                    if isinstance(upd.get("arrows"), list) and not st.get("is_puzzle_prompt"):
                        st["arrows"] = upd["arrows"]

            ok_re, reason_re, verified_facts = analyze_and_verify_game(
                working_ep, require_climax=True, _allow_auto_extend=False
            )
            if not ok_re:
                raise ValueError(reason_re)

            ok_sem, sem_reason = deterministic_narration_audit(working_ep, verified_facts)
            if not ok_sem:
                raise ValueError(f"Narration accuracy/pacing check failed: {sem_reason}")

            return working_ep
        except Exception as ne:
            last_nar_exc = ne
            nar_err = str(ne)
            continue

    raise ValueError(str(last_nar_exc or "Narration generation failed after 3 attempts"))


def normalize_and_validate_episode(ep: dict) -> tuple[bool, str]:
    ok, reason, facts = analyze_and_verify_game(ep, require_climax=True)
    if not ok:
        return False, reason
    return deterministic_narration_audit(ep, facts)


def _lichess_episode(api_key: str, used: list[str], used_sigs: list[dict], experiment: dict) -> dict | None:
    """A real, unused Lichess puzzle. Gemini writes the script; fixed wording is the fallback."""
    tried: set[str] = set()
    for _ in range(3):
        puzzle = puzzle_source.pick_puzzle(EPISODES_DIR, tried)
        if puzzle is None:
            return None
        tried.add(puzzle["id"])
        draft = puzzle_source.build_episode(puzzle)
        if api_key:
            try:
                ep = generate_two_stage_ai_episode(api_key, used, "TACTICAL_PUZZLE", used_sigs=used_sigs,
                                                   ready_draft=draft, hook_style=experiment["hook_style"])
                ep["experiment"] = experiment
                return ep
            except Exception as e:  # noqa: BLE001
                print(f"Gemini script for puzzle {puzzle['id']} rejected ({e}); using fixed wording.")
        ep = puzzle_source.template_narration(draft, experiment["hook_style"])
        ok, reason = normalize_and_validate_episode(ep)
        if ok:
            ep["experiment"] = experiment
            return ep
        print(f"Puzzle {puzzle['id']} skipped: {reason}")
    return None


def generate_episode(out_json: Path, forced_format: str | None = None) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    forced_bank_title = os.getenv("FORCED_BANK_TITLE", "").strip()
    hist_data = load_history_data()
    used = hist_data["used_titles"]
    used_sigs = collect_used_signatures(hist_data)

    if forced_bank_title:
        for candidate in VERIFIED_EPISODE_BANK:
            if candidate["title"].lower() == forced_bank_title.lower():
                ep_copy = json.loads(json.dumps(candidate))
                ok, reason = normalize_and_validate_episode(ep_copy)
                if not ok:
                    raise ValueError(f"Forced bank episode invalid: {reason}")
                out_json.write_text(json.dumps(ep_copy, indent=2), encoding="utf-8")
                print(f"Selected requested bank episode [{ep_copy['format']}]: {ep_copy['title']}")
                return ep_copy
        raise ValueError(f"FORCED_BANK_TITLE '{forced_bank_title}' not found in VERIFIED_EPISODE_BANK.")

    target_fmt = forced_format if (forced_format in VALID_FORMATS) else select_next_format(hist_data)
    experiment = {"hook_style": learning.choose("hook_style") or "challenge", "outro": learning.choose("outro") or "card"}

    if target_fmt == "TACTICAL_PUZZLE":
        ep = _lichess_episode(api_key, used, used_sigs, experiment)
        if ep is not None:
            out_json.write_text(json.dumps(ep, indent=2), encoding="utf-8")
            print(f"Lichess puzzle episode: {ep['title']} {experiment}")
            return ep

    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is required to generate an original chess script (hardcoded bank fallback disabled to prevent duplicate videos)."
        )

    print(f"Selected channel format pillar: {target_fmt} (loaded {len(used_sigs)} historical board/move signatures)")

    max_ai_attempts = 7
    last_err = ""
    for attempt in range(max_ai_attempts):
        # On later attempts, if a specific format kept colliding, allow switching to the next fresh format in rotation
        fmt_this_try = (
            target_fmt
            if attempt < 4 or forced_format in VALID_FORMATS
            else FORMAT_ROTATION_CYCLE[(len(hist_data.get("recent_formats", [])) + attempt) % len(FORMAT_ROTATION_CYCLE)]
        )
        try:
            ep = generate_two_stage_ai_episode(
                api_key,
                used,
                target_format=fmt_this_try,
                feedback_error=last_err if fmt_this_try == target_fmt else "",
                used_sigs=used_sigs,
                hook_style=experiment["hook_style"],
            )
            ep["experiment"] = experiment
            out_json.write_text(json.dumps(ep, indent=2), encoding="utf-8")
            print(
                f"Generated 100%-original Stockfish-verified [{ep['format']}] AI episode (attempt {attempt + 1}/{max_ai_attempts}): {ep['title']}"
            )
            return ep
        except Exception as e:
            last_err = str(e)
            print(f"AI [{fmt_this_try}] attempt {attempt + 1}/{max_ai_attempts} rejected ({last_err}), retrying...")

    # Non-duplicate emergency reserve: ONLY allows an UNUSED bank masterpiece that passes all 3 anti-duplicate layers!
    bank_order = [b for b in VERIFIED_EPISODE_BANK if b.get("format") == target_fmt] + [
        b for b in VERIFIED_EPISODE_BANK if b.get("format") != target_fmt
    ]
    for candidate in bank_order:
        ep_copy = json.loads(json.dumps(candidate))
        is_dup, _ = check_episode_duplicate(ep_copy, used, used_sigs)
        if is_dup:
            continue
        ok, _ = normalize_and_validate_episode(ep_copy)
        if not ok:
            continue
        is_dup_post, _ = check_episode_duplicate(ep_copy, used, used_sigs)
        if is_dup_post:
            continue
        out_json.write_text(json.dumps(ep_copy, indent=2), encoding="utf-8")
        print(f"AI attempts exhausted ({last_err}); selected 100%-unused verified reserve episode [{ep_copy['format']}]: {ep_copy['title']}")
        return ep_copy

    raise RuntimeError(
        f"Refusing to publish duplicate bank script: all {max_ai_attempts} AI attempts failed and all reserve episodes are used (last error: {last_err})."
    )


if __name__ == "__main__":
    out_p = BASE_DIR / "output" / "current_episode.json"
    out_p.parent.mkdir(exist_ok=True)
    generate_episode(out_p)
