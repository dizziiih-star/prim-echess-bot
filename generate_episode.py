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

GEMINI_MODELS_CASCADE = [
    "gemini-3.8-flash",
    "gemini-helium",
    "gemini-hydrogen",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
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
        return genai.Client(api_key=api_key, http_options={"timeout": 90000})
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


def call_gemini_json(client: genai.Client, prompt: str, temperature: float = 0.85) -> dict:
    last_err = None
    backoff_schedule = (0.0, 2.5, 5.0)
    for round_idx, sleep_s in enumerate(backoff_schedule):
        if sleep_s > 0:
            time.sleep(sleep_s)
        transient_err_seen = False
        for m_name in GEMINI_MODELS_CASCADE:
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
    up = sanitize_ascii_label(text).upper()[:max_len]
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
        if ep["white_player"] == ep["black_player"]:
            ep["black_player"] = "hikaru_nakamura" if ep["white_player"] != "hikaru_nakamura" else "bobby_fischer"
    elif fmt == "TACTICAL_PUZZLE":
        ep["format_badge"] = sanitize_ascii_label(ep.get("format_badge") or "TACTICAL PUZZLE")
        ep["header_title"] = format_chess_header_caps(ep.get("header_title") or "FIND THE BRILLIANT", 24)
        ep["header_tag"] = sanitize_ascii_label(ep.get("header_tag") or "1850 ELO").upper()[:14]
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
        ep["header_tag"] = sanitize_ascii_label(ep.get("header_tag") or "800-1500 ELO").upper()[:16]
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

    # If splitting pushed total steps past 10, fold the earliest move step into initial_fen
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
                acc0 = step.get("accent", [46, 238, 224])
                if not isinstance(acc0, list) or len(acc0) != 3 or sum(acc0) > 720:
                    acc0 = [46, 238, 224]
                step["accent"] = acc0
                step_facts.append({"step_index": idx, "is_vs_intro": True})
                continue

            if step.get("is_cold_open"):
                if idx != 0:
                    return False, "is_cold_open is only valid at step 0.", []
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
                    return False, f"Illegal move '{token}' at step {idx} (FEN: {board.fen()}).", []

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

            last_from_sq = uci_list[-1][0:2]
            last_to_sq = uci_list[-1][2:4]
            clean_arrows = []
            raw_arrows = step.get("arrows", [])
            if isinstance(raw_arrows, list):
                for arr in raw_arrows:
                    if isinstance(arr, (list, tuple)) and len(arr) >= 3 and isinstance(arr[2], (list, tuple)):
                        try:
                            s_a = str(arr[0]).lower()
                            e_a = str(arr[1]).lower()
                            chess.parse_square(s_a)
                            chess.parse_square(e_a)
                            if s_a == last_from_sq and e_a == last_to_sq and not board.is_checkmate():
                                continue
                            col = [int(c) for c in list(arr[2])[:4]]
                            if len(col) == 3:
                                col.append(205)
                            if len(col) == 4:
                                clean_arrows.append([s_a, e_a, col])
                        except (ValueError, TypeError):
                            continue
            step["arrows"] = clean_arrows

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

    if total_words > 92:
        return False, f"Total script is too wordy ({total_words} words, max 92) — keep videos crisp (20-30s) for high retention!"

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
        "header_tag": "1850 ELO",
        "header_subtitle": "96% Miss This Queen Sacrifice",
        "motif_name": "ATTRACTION + DOUBLE CHECK",
        "initial_fen": "rnb1kb1r/pp3ppp/2p2n2/4q3/4N3/3Q4/PPPB1PPP/2KR1BNR b kq - 1 8",
        "caption": "96% of players miss this cold-blooded Queen Sacrifice! 🤯♟️\n\nDid you spot 9. Qd8+!! before the timer ran out? Comment below! 👇\n\nFollow @prim.echess for daily chess puzzles, traps & GM brilliancies!\n\n#chess #chesspuzzle #queensacrifice #checkmate #chesstactics #chessreels",
        "steps": [
            {
                "uci": "f6e4",
                "narration": "96% resign after Knight takes e4 — spot why Black loses!",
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
    # 3. GM_LEGEND #1 — Magnus Carlsen vs Hikaru Nakamura Fishing Pole Attack
    {
        "format": "GM_LEGEND",
        "title": "Magnus Carlsen's Lethal Fishing Pole Attack",
        "hero_side": "black",
        "white_player": "horatio_caro",
        "black_player": "magnus_carlsen",
        "caption": "When Magnus Carlsen baits the h-file with the Fishing Pole! 🎣👑\n\nWould you have dared to capture on g4? 👇\n\nFollow @prim.echess for Grandmaster brilliancies & daily puzzles!\n\n#chess #magnuscarlsen #ruylopez #chesstraps #chessreels #checkmate",
        "steps": [
            {
                "is_vs_intro": True,
                "narration": "Magnus left his knight hanging on move four — why?!",
                "accent": [96, 185, 255],
            },
            {
                "fast_chain": ["e4", "e5", "Nf3", "Nc6", "Bb5", "Nf6", "O-O", "Ng4"],
                "narration": "White castles in the Ruy Lopez, and Magnus jumps Knight g4!",
                "accent": [96, 185, 255],
                "badge": "!",
                "zoom": 1.16,
                "focus_sq": "g4",
                "label": "RUY LOPEZ  •  4... Ng4!",
                "arrows": [["g4", "h2", [96, 185, 255, 190]]],
            },
            {
                "fast_chain": ["h3", "h5"],
                "narration": "White kicks the knight with h3, and Magnus leaves it hanging!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.46,
                "focus_sq": "h5",
                "label": "5. h3 h5!!  •  FISHING POLE",
                "arrows": [["h3", "g4", [235, 75, 75, 195]], ["h8", "h1", [46, 238, 224, 195]]],
            },
            {
                "fast_chain": ["hxg4", "hxg4", "Ne1", "Qh4"],
                "narration": "White takes the bait, opening the h-file for Queen h4!",
                "accent": [255, 88, 88],
                "badge": "!",
                "zoom": 1.38,
                "focus_sq": "h4",
                "label": "6. hxg4?? hxg4! 7. Ne1 Qh4!",
                "arrows": [["h4", "h1", [235, 75, 75, 215]]],
            },
            {
                "fast_chain": ["f4", "g3"],
                "narration": "White scrambles for air with f4, but pawn g3 locks the coffin!",
                "accent": [46, 238, 224],
                "badge": "!",
                "zoom": 1.42,
                "focus_sq": "g3",
                "label": "8. f4 g3!  •  EXIT SEALED",
                "arrows": [["g3", "f2", [235, 75, 75, 210]]],
            },
            {
                "fast_chain": ["Rf3", "Qh1#"],
                "narration": "Rook f3 is helpless as Queen h1 delivers ruthless checkmate!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.52,
                "focus_sq": "h1",
                "label": "9... Qh1#  •  CHECKMATE",
                "arrows": [["h1", "f1", [255, 205, 55, 225]], ["g3", "f2", [46, 238, 224, 205]]],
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
        "header_tag": "800-1500 ELO",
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
        "header_tag": "1750 ELO",
        "header_subtitle": "Why Can't the King Capture?",
        "motif_name": "PIN + SMOTHERED MATE",
        "initial_fen": "r1b2rk1/pppp1ppp/8/2b1P3/2B3n1/5N2/PP3qPP/RNBQR1K1 w - - 0 12",
        "caption": "Why couldn't the White King capture the Queen on g1?! 🧠♟️\n\nComment 'SOLVED' if you spotted it under 3 seconds! 👇\n\nFollow @prim.echess for daily sharp chess puzzles!\n\n#chess #smotheredmate #chesspuzzle #chesstactics #queensacrifice #chessreels",
        "steps": [
            {
                "uci": "g1h1",
                "narration": "Under 1700 ELO, nobody sees why King h1 loses instantly!",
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
    # 7. GM_LEGEND #2 — Englund Gambit Witty Alien vs Bobby Fischer
    {
        "format": "GM_LEGEND",
        "title": "Witty Alien's 8-Move Englund Gambit Trap",
        "hero_side": "black",
        "white_player": "bobby_fischer",
        "black_player": "witty_alien",
        "caption": "An 8-move back-rank ambush in the Englund Gambit! 👽♟️\n\nWould you have spotted 6... Bb4!! pinning the bishop? 👇\n\nFollow @prim.echess for GM clashes & sharp chess tactics!\n\n#chess #wittyalien #englundgambit #chesstraps #checkmate #chessreels",
        "steps": [
            {
                "is_vs_intro": True,
                "narration": "What if Witty Alien played the Englund Gambit against 1972 Fischer?!",
                "accent": [46, 238, 224],
            },
            {
                "fast_chain": ["d4", "e5", "dxe5", "Nc6", "Nf3", "Qe7", "Bf4", "Qb4+"],
                "narration": "Witty gambits e5 and fires Queen b4 check — a nasty triple fork!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.22,
                "focus_sq": "b4",
                "label": "4... Qb4+!  •  TRIPLE FORK",
                "arrows": [["b4", "e1", [255, 205, 55, 200]], ["b4", "b2", [46, 238, 224, 195]]],
            },
            {
                "fast_chain": ["Bd2", "Qxb2", "Bc3"],
                "narration": "Queen takes b2 attacks the Rook, and White blocks with Bishop c3!",
                "accent": [255, 88, 88],
                "badge": "??",
                "zoom": 1.34,
                "focus_sq": "c3",
                "label": "6. Bc3??  •  FATAL BLOCK",
                "arrows": [],
            },
            {
                "uci": "Bb4",
                "narration": "BOOM! Bishop b4! Pinning the c3 bishop straight to the King!",
                "accent": [46, 238, 224],
                "badge": "!!",
                "zoom": 1.48,
                "focus_sq": "b4",
                "label": "6... Bb4!!  •  DEADLY PIN",
                "arrows": [["b4", "e1", [46, 238, 224, 215]]],
            },
            {
                "fast_chain": ["Qd2", "Bxc3", "Qxc3"],
                "narration": "White defends with Queen d2, trades on c3, and abandons the first rank!",
                "accent": [255, 215, 75],
                "badge": "!",
                "zoom": 1.36,
                "focus_sq": "c3",
                "label": "7. Qd2 Bxc3  8. Qxc3",
                "arrows": [],
            },
            {
                "uci": "Qc1#",
                "narration": "Queen c1 slams down for instant checkmate in eight moves!",
                "accent": [255, 215, 65],
                "badge": "#",
                "zoom": 1.52,
                "focus_sq": "c1",
                "label": "8... Qc1#  •  CHECKMATE",
                "arrows": [["c1", "e1", [255, 205, 55, 225]]],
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
        "header_tag": "700-1400 ELO",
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
        ("tal sacrifice", "Mikhail Tal sacrificial kingside demolition (knight/bishop sacrifice ripping open the King)"),
        ("fischer brilliancy", "Bobby Fischer razor-sharp Sicilian / King's Indian tactical miniature"),
        ("carlsen blitz", "Magnus Carlsen ruthless blitz tactical punishment ending in clean checkmate"),
        ("nakamura bullet", "Hikaru Nakamura lightning counter-sacrifice turning defense into sudden mate"),
        ("witty gambit", "Witty Alien ultra-aggressive gambit sacrifice blowing open f7/g6"),
        ("caro counter", "Horatio Caro classical counter-punch refuting an overextended attack"),
        ("fischer vs tal", "Mikhail Tal vs Bobby Fischer explosive sacrificial clash ending in forced mate"),
        ("magnus vs hikaru", "Magnus Carlsen vs Hikaru Nakamura sharp tactical Queen/Rook sacrifice"),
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

    banned_block = f"""Already published episodes — STRICTLY FORBIDDEN to repeat ANY of these games, traps, or final checkmate combinations (even under a different title!):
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
`"header_title"` (e.g. "MATE IN 2" or "MATE IN 3"), `"header_tag"` (e.g. "1850 ELO"),
`"header_subtitle"` (e.g. "95% Miss This Deflection"), `"motif_name"` (e.g. "DEFLECTION + MATE"),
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
`"header_title"` (e.g. "PREMATURE Bg4 PIN" or "POISONED b2 PAWN"), `"header_tag"` ("800-1500 ELO"),
`"header_subtitle"` (max 34 chars), `"motif_name"` (max 24 chars), and `"steps"`."""

    # Default: GM_LEGEND (~28% of channel)
    return f"""You are a chess historian & tactician creating a brand-new, 100%-original 26-second GM_LEGEND episode for @prim.echess.
{err_note}
{banned_block}

Available Grandmaster roster keys:
{players_desc}

Fresh UNUSED matchup / tactical styles to draw from:
{fresh_ideas}

Create ONE thrilling Grandmaster miniature or iconic real-game tactical combination (7 to 15 moves, OR use `"pre_moves"` of 10-24 legal moves if starting mid-game in a famous GM sacrificial attack!) ending in ACTUAL CHECKMATE (`#`) by `hero_side` or capturing the opponent's Queen clean!
STRICT STRUCTURE (6 to 8 steps total, using `"fast_chain"` for 2+ moves and `"uci"` for single moves):
- `steps[0]`: `{{"is_vs_intro": true}}` (snappy 2-second matchup splash).
- Compress early book moves into 1-2 brisk `"fast_chain"` steps (4-8 plies each) so the tactical fireworks begin immediately!
- Give the critical sacrifice (`!!`) and final checkmate (`#`) their own single-move `"uci"` steps. Do NOT stop 1 move before mate or Queen capture!

Return ONLY a single JSON object (NOT a list) with:
`"format": "GM_LEGEND"`, `"title"`, `"hero_side"` ("white" or "black"),
`"white_player"`, `"black_player"`, optional `"pre_moves"`, and `"steps"`."""


def generate_two_stage_ai_episode(
    api_key: str,
    used_titles: list[str],
    target_format: str = "TACTICAL_PUZZLE",
    feedback_error: str = "",
    used_sigs: list[dict] | None = None,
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

    stage1_prompt = _build_stage1_prompt_for_format(target_format, used_titles, sigs, err_note)
    draft_ep = call_gemini_json(client, stage1_prompt, temperature=0.90)
    draft_ep["format"] = target_format

    # Fast pre-check on title before firing Stockfish
    is_dup_fast, dup_reason_fast = check_episode_duplicate(draft_ep, used_titles, sigs)
    if is_dup_fast:
        raise ValueError(dup_reason_fast)

    ok, reason, step_facts = analyze_and_verify_game(draft_ep, require_climax=True)
    if not ok:
        raise ValueError(reason)

    # Post-Stockfish board & move fingerprint check (catches auto-extended mates too!)
    is_dup_board, dup_reason_board = check_episode_duplicate(draft_ep, used_titles, sigs)
    if is_dup_board:
        raise ValueError(dup_reason_board)

    fmt = draft_ep["format"]
    if fmt == "GM_LEGEND":
        hero_p = AVAILABLE_PLAYERS[draft_ep["white_player"] if draft_ep["hero_side"] == "white" else draft_ep["black_player"]]["name"]
        opp_p = AVAILABLE_PLAYERS[draft_ep["black_player"] if draft_ep["hero_side"] == "white" else draft_ep["white_player"]]["name"]
        persona_rule = f"Featured GMs: Hero ({draft_ep['hero_side'].upper()}) = {hero_p}, Opponent = {opp_p}. Refer to {hero_p} and {opp_p} naturally."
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
1. STEP 0 HOOK (`step_index = 0`) MUST BE AN INSTANT PATTERN-INTERRUPT (5 to 8 words MAX, <1.6s spoken! Cut EVERY filler word):
   - STRICTLY FORBIDDEN dull openers on Step 0: NEVER start with "Watch...", "In this...", "Today...", "Here is...", "See how...", "Let's...", or "This is...".
   - Hit the payoff, paradox, or challenge in the VERY FIRST 3 words (numbers, ELO callouts, "you", or a bold question).
   - ALWAYS talk directly to the viewer using **"you" / "your"** in the hook AND throughout the script (e.g. "96% blunder this. Would you take?", "Your opponent pins Bg4 — punish it instantly!", "If you fall for this, it's over in seven.").
     * ELO / Ego Paradox (TACTICAL_PUZZLE): e.g. "96% blunder this. Can you win?" or "Only 1700+ ELO spot this mate."
     * Forbidden Blitz Weapon (OPENING_TRAP): e.g. "Sacrifice f7. Mate them in seven." or "85% fall for this bishop trap."
     * Time-Clash / Audacious Bet (GM_LEGEND): e.g. "Tal sacrificed two pieces here. Would you?" or "Fischer crushed this in twelve moves. How?"
     * Annoying Habit Callout (BLUNDER_PUNISH): e.g. "Opponent pins early? Win their piece."
2. Keep the rest of the video FAST, PUNCHY, and ELECTRIC (target 20-27 seconds total):
   - Puzzle Prompt (`is_puzzle_prompt`): **5 to 10 words MAX** (e.g. "Three seconds — what do you sacrifice for forced mate?").
   - Gameplay move steps: **6 to 13 words MAX**! Total script across all steps MUST be **under 76 words**!
2b. VOICE & ENERGY (CRITICAL — sound like a hyped chess streamer, NOT a textbook):
   - Write like you TALK: short bursts, contractions, rhetorical questions, ellipses for suspense ("and here it comes...").
   - Use 2-4 natural hype interjections across the script (never every line, never twice the same): "Boom.", "Oof.", "Wait...", "Look at this.", "No way.", "Here it comes...", "Brutal.", "Yikes.".
   - Put the interjection at the START of a step (e.g. "Boom. Knight d4, out of nowhere!"); the big tactic step and the final step deserve the most hype.
   - Energy comes from WORD CHOICE and rhythm, not volume: confident, playful, conversational — like a friend showing a cool trick, never yelling.
   - NO ALL-CAPS words. Max ONE exclamation mark per step; prefer "." , "..." and "?" otherwise.
   - Interjections count toward the word limits; facts rules below still apply 100%.
2c. RETENTION & REWATCH (keep viewers till the last second):
   - Right BEFORE the big `!!` sacrifice or blunder, drop a 3-5 word tension pivot ("Looks free... right?", "Wait for this.", "Big mistake.").
   - End the final line with a crisp takeaway or sly jab that invites a comment or rewatch (e.g. "Checkmate. Would you have taken?" or "Queen won — never grab that pawn!").
3. ZERO HALLUCINATIONS:
   - Strictly match `moves_played`, `last_moved_piece`, `last_captured_piece`, `is_check`, `is_checkmate`, and `climax_detail`!
   - NEVER call a checkmating piece "trapped"!
   - NEVER say "captures the Queen" unless `moves_played` explicitly contains `captures ... Queen`!
   - NEVER say "Checkmate" on a step where `is_checkmate` is `false`!
   - On the final step (`step_index = {len(step_facts) - 1}`): announce checkmate if `is_checkmate` is `true`, or announce the exact piece/Queen won shown in `climax_detail` if `climax_type` is `DECISIVE_MATERIAL_WIN`, and briefly say WHY.
4. Return a single JSON object (NOT a list) with:
   - `"viral_title"`: punchy YouTube Shorts title (4 to 9 words, curiosity/ego/shock, NO hashtags, e.g. `"96% Fall For This Move-6 Trap"` or `"Why You Can't Take This Bishop"`).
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
            vt = str(nar_data.get("viral_title", "")).strip()
            if 12 <= len(vt) <= 68 and not _is_motif_on_cooldown(vt, used_titles):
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

    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is required to generate an original chess script (hardcoded bank fallback disabled to prevent duplicate videos)."
        )

    target_fmt = forced_format if (forced_format in VALID_FORMATS) else select_next_format(hist_data)
    print(f"Selected channel format pillar: {target_fmt} (loaded {len(used_sigs)} historical board/move signatures)")

    max_ai_attempts = 6
    last_err = ""
    for attempt in range(max_ai_attempts):
        # On final 2 attempts, if a specific format kept colliding, allow switching to the next fresh format in rotation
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
            )
            out_json.write_text(json.dumps(ep, indent=2), encoding="utf-8")
            print(
                f"Generated 100%-original Stockfish-verified [{ep['format']}] AI episode (attempt {attempt + 1}/{max_ai_attempts}): {ep['title']}"
            )
            return ep
        except Exception as e:
            last_err = str(e)
            print(f"AI [{fmt_this_try}] attempt {attempt + 1}/{max_ai_attempts} rejected ({last_err}), retrying...")

    raise RuntimeError(
        f"Refusing to publish duplicate bank script: all {max_ai_attempts} AI attempts failed (last error: {last_err})."
    )


if __name__ == "__main__":
    out_p = BASE_DIR / "output" / "current_episode.json"
    out_p.parent.mkdir(exist_ok=True)
    generate_episode(out_p)
