import json
import os
import re
from pathlib import Path

import chess
from google import genai

BASE_DIR = Path(__file__).parent
HISTORY_PATH = BASE_DIR / "history.json"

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
    """Keeps ASCII + standard bullet separator so fonts never render missing emoji boxes."""
    cleaned = "".join(ch for ch in label if ord(ch) < 128 or ch == "•")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def normalize_and_validate_episode(ep: dict) -> tuple[bool, str]:
    """Validates every chess move sequentially and normalizes SAN or UCI moves into pure UCI."""
    board = chess.Board()
    steps = ep.get("steps", [])
    if len(steps) < 5:
        return False, "Episode must have at least 5 steps."

    if ep.get("white_player") not in AVAILABLE_PLAYERS:
        ep["white_player"] = "witty_alien"
    if ep.get("black_player") not in AVAILABLE_PLAYERS:
        ep["black_player"] = "horatio_caro"
    if ep.get("hero_side") not in ("white", "black"):
        ep["hero_side"] = "white"

    move_steps_count = 0
    for idx, step in enumerate(steps):
        if step.get("is_vs_intro"):
            continue
        move_steps_count += 1
        raw_moves = step.get("fast_chain") or ([step["uci"]] if step.get("uci") else [])
        if not raw_moves:
            return False, f"Step {idx} has neither 'fast_chain' nor 'uci'."

        uci_list = []
        for token in raw_moves:
            tok = str(token).strip()
            mv = None
            # Try UCI first
            try:
                cand = chess.Move.from_uci(tok)
                if cand in board.legal_moves:
                    mv = cand
            except ValueError:
                pass
            # Try SAN (e.g. Nf3, Bc4+, O-O, Qxf7#)
            if mv is None:
                try:
                    mv = board.parse_san(tok)
                except ValueError:
                    return False, f"Illegal move '{tok}' at step {idx} (FEN: {board.fen()})"

            uci_list.append(mv.uci())
            board.push(mv)

        if len(uci_list) == 1:
            step.pop("fast_chain", None)
            step["uci"] = uci_list[0]
        else:
            step.pop("uci", None)
            step["fast_chain"] = uci_list

        # Ensure required visual fields have clean defaults
        step["label"] = sanitize_ascii_label(step.get("label", f"Move {board.fullmove_number}"))
        f_sq = str(step.get("focus_sq", uci_list[-1][2:4])).lower()
        try:
            chess.parse_square(f_sq)
            step["focus_sq"] = f_sq
        except ValueError:
            step["focus_sq"] = uci_list[-1][2:4]

        # Validate arrows squares
        clean_arrows = []
        for arr in step.get("arrows", []):
            if isinstance(arr, (list, tuple)) and len(arr) >= 3:
                try:
                    chess.parse_square(str(arr[0]).lower())
                    chess.parse_square(str(arr[1]).lower())
                    col = list(arr[2])
                    if len(col) == 3:
                        col.append(200)
                    clean_arrows.append([str(arr[0]).lower(), str(arr[1]).lower(), col[:4]])
                except ValueError:
                    continue
        step["arrows"] = clean_arrows
        step["zoom"] = float(min(1.55, max(1.0, step.get("zoom", 1.0))))
        step["eval_frac"] = float(min(0.98, max(0.03, step.get("eval_frac", 0.5))))
        step["eval_txt"] = str(step.get("eval_txt", "0.0"))[:5]
        step.setdefault("accent", [46, 238, 224])
        step.setdefault("badge", None)
        step.setdefault("top_mat", "")
        step.setdefault("bot_mat", "")

    if move_steps_count < 4:
        return False, "Too few move steps."
    return True, "OK"


VERIFIED_EPISODE_BANK = [
    {
        "title": "Blackburne Shilling Gambit Smothered Mate",
        "hero_side": "black",
        "white_player": "bobby_fischer",
        "black_player": "mikhail_tal",
        "caption": "Never fall for Mikhail Tal's favorite 7-move trap: the Blackburne Shilling Gambit! ♟️🔥\n\nWould you have grabbed the free e5 pawn? 👇\n\nFollow @prim.echess for daily chess traps & What-If battles!\n\n#chess #chesstraps #mikhailtal #chessreels #checkmate #gambit",
        "steps": [
            {"is_vs_intro": True, "narration": "What if Mikhail Tal unleashed the DIRTIEST 7-move trap in chess?!", "accent": [225, 95, 210]},
            {"fast_chain": ["e4", "e5", "Nf3", "Nc6"], "narration": "e4, e5, Knight f3, and Knight c6.", "accent": [245, 205, 95], "badge": None, "zoom": 1.0, "focus_sq": "c6", "eval_frac": 0.52, "eval_txt": "+0.2", "label": "1. e4 e5  2. Nf3 Nc6", "arrows": []},
            {"fast_chain": ["Bc4", "Nd4"], "narration": "Bishop c4, and Tal plays a bizarre-looking Knight d4!", "accent": [225, 95, 210], "badge": "?!", "zoom": 1.24, "focus_sq": "d4", "eval_frac": 0.60, "eval_txt": "+0.9", "label": "3. Bc4 Nd4?!  •  THE BAIT", "arrows": [["d4", "f3", [225, 95, 210, 185]]]},
            {"uci": "Nxe5", "narration": "White greedily grabs the undefended e5 pawn... HUGE BLUNDER!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.35, "focus_sq": "e5", "eval_frac": 0.25, "eval_txt": "-2.6", "label": "4. Nxe5??  •  BLUNDER", "arrows": [], "top_mat": "+1", "bot_mat": ""},
            {"uci": "Qg5", "narration": "BOOM! Queen g5! Attacking BOTH the knight and g2!", "accent": [46, 238, 224], "badge": "!", "zoom": 1.38, "focus_sq": "g5", "eval_frac": 0.18, "eval_txt": "-3.5", "label": "4... Qg5!  •  DOUBLE ATTACK", "arrows": [["g5", "e5", [46, 238, 224, 205]], ["g5", "g2", [235, 75, 75, 205]]]},
            {"fast_chain": ["Nxf7", "Qxg2"], "narration": "White forks on f7, so Tal crashes straight through g2!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.44, "focus_sq": "g2", "eval_frac": 0.10, "eval_txt": "!!", "label": "5. Nxf7 Qxg2!!  •  BRILLIANT", "arrows": [["g2", "h1", [235, 75, 75, 205]], ["g2", "e4", [46, 238, 224, 205]]]},
            {"fast_chain": ["Rf1", "Qxe4+", "Be2"], "narration": "Rook f1, Queen takes e4 check! Bishop e2 is forced...", "accent": [255, 215, 75], "badge": "!", "zoom": 1.36, "focus_sq": "e4", "eval_frac": 0.04, "eval_txt": "M1", "label": "6. Rf1 Qxe4+  7. Be2", "arrows": [["e4", "e2", [235, 75, 75, 195]]]},
            {"uci": "Nf3#", "narration": "And Knight f3 is SMOTHERED CHECKMATE because the bishop is pinned!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "f3", "eval_frac": 0.03, "eval_txt": "0-1", "label": "7... Nf3#  •  CHECKMATE", "arrows": [["f3", "e1", [255, 205, 55, 225]], ["e4", "e2", [46, 238, 224, 210]]], "bot_mat": "WIN"},
        ],
    },
    {
        "title": "Stafford Gambit Queen Sacrifice Mate",
        "hero_side": "black",
        "white_player": "magnus_carlsen",
        "black_player": "hikaru_nakamura",
        "caption": "The Stafford Gambit Queen Sacrifice never gets old! 💀♟️\n\nHave you ever landed 6... Nxe4!! online? 👇\n\nFollow @prim.echess for daily chess traps & What-If battles!\n\n#chess #staffordgambit #hikaru #chessreels #chesstraps #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "What if Hikaru trapped White in EIGHT moves with the Stafford Gambit?!", "accent": [75, 175, 255]},
            {"fast_chain": ["e4", "e5", "Nf3", "Nf6", "Nxe5", "Nc6"], "narration": "Petrov Defense — White takes e5, and Hikaru offers the Stafford Gambit!", "accent": [75, 175, 255], "badge": None, "zoom": 1.0, "focus_sq": "c6", "eval_frac": 0.62, "eval_txt": "+1.4", "label": "1. e4 e5 2. Nf3 Nf6 3. Nxe5 Nc6", "arrows": []},
            {"fast_chain": ["Nxc6", "dxc6", "d3", "Bc5"], "narration": "Knight takes, pawn recaptures, d3, and Bishop c5 eyes f2!", "accent": [245, 205, 95], "badge": None, "zoom": 1.12, "focus_sq": "c5", "eval_frac": 0.58, "eval_txt": "+0.9", "label": "4. Nxc6 dxc6 5. d3 Bc5", "arrows": [["c5", "f2", [255, 195, 55, 190]]]},
            {"uci": "Bg5", "narration": "White pins the knight with Bishop g5... walking straight into the trap!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.26, "focus_sq": "g5", "eval_frac": 0.22, "eval_txt": "-3.2", "label": "6. Bg5??  •  FATAL PIN", "arrows": [["g5", "d8", [235, 75, 75, 180]]]},
            {"uci": "Nxe4", "narration": "BOOM! Knight takes e4! BRILLIANT! Leaving the Queen wide open!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.48, "focus_sq": "e4", "eval_frac": 0.14, "eval_txt": "!!", "label": "6... Nxe4!!  •  QUEEN SAC", "arrows": [["g5", "d8", [235, 75, 75, 195]], ["c5", "f2", [46, 238, 224, 210]]]},
            {"uci": "Bxd8", "narration": "White greedily grabs the Queen on d8!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.35, "focus_sq": "d8", "eval_frac": 0.04, "eval_txt": "M2", "label": "7. Bxd8??  •  M2", "arrows": [], "top_mat": "+8"},
            {"fast_chain": ["Bxf2+", "Ke2"], "narration": "Bishop takes f2 check! King is forced up to e2...", "accent": [255, 215, 75], "badge": "!", "zoom": 1.38, "focus_sq": "f2", "eval_frac": 0.04, "eval_txt": "M1", "label": "7... Bxf2+!  8. Ke2", "arrows": []},
            {"uci": "Bg4#", "narration": "And Bishop g4 is pure CHECKMATE in eight moves!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "g4", "eval_frac": 0.03, "eval_txt": "0-1", "label": "8... Bg4#  •  CHECKMATE", "arrows": [["g4", "e2", [255, 205, 55, 225]], ["e4", "d2", [46, 238, 224, 200]]], "bot_mat": "WIN"},
        ],
    },
    {
        "title": "Englund Gambit 8-Move Queen Trap",
        "hero_side": "black",
        "white_player": "bobby_fischer",
        "black_player": "witty_alien",
        "caption": "Punish 1. d4 players in 8 moves with the Englund Gambit! 👽♟️\n\nTag a London System player who needs to watch out! 👇\n\nFollow @prim.echess for daily chess traps!\n\n#chess #englundgambit #d4 #chessreels #chesstraps #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "Want to destroy d4 players in just EIGHT moves?!", "accent": [46, 238, 224]},
            {"fast_chain": ["d4", "e5", "dxe5", "Nc6", "Nf3", "Qe7"], "narration": "Meet d4 with e5! After takes, Knight c6 and Queen e7 gang up on the pawn.", "accent": [46, 238, 224], "badge": None, "zoom": 1.0, "focus_sq": "e7", "eval_frac": 0.56, "eval_txt": "+0.6", "label": "1. d4 e5 2. dxe5 Nc6 3. Nf3 Qe7", "arrows": [["e7", "e5", [46, 238, 224, 185]]]},
            {"fast_chain": ["Bf4", "Qb4+"], "narration": "White defends with Bishop f4, and you hit them with Queen b4 check!", "accent": [255, 215, 75], "badge": "!", "zoom": 1.24, "focus_sq": "b4", "eval_frac": 0.45, "eval_txt": "-0.3", "label": "4. Bf4 Qb4+!  •  TRIPLE FORK", "arrows": [["b4", "e1", [255, 205, 55, 200]], ["b4", "f4", [235, 75, 75, 190]], ["b4", "b2", [46, 238, 224, 190]]]},
            {"fast_chain": ["Bd2", "Qxb2"], "narration": "Bishop d2 blocks, and Queen takes b2 threatens the Rook!", "accent": [255, 205, 65], "badge": "!", "zoom": 1.32, "focus_sq": "b2", "eval_frac": 0.35, "eval_txt": "-1.2", "label": "5. Bd2 Qxb2!", "arrows": [["b2", "a1", [235, 75, 75, 200]]]},
            {"uci": "Bc3", "narration": "Ninety percent play Bishop c3 trying to trap your Queen... BLUNDER!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.34, "focus_sq": "c3", "eval_frac": 0.05, "eval_txt": "M3", "label": "6. Bc3??  •  FATAL TRAP", "arrows": []},
            {"uci": "Bb4", "narration": "BOOM! Bishop b4! BRILLIANT! Pinning the bishop right to the King!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.46, "focus_sq": "b4", "eval_frac": 0.04, "eval_txt": "!!", "label": "6... Bb4!!  •  BRILLIANT PIN", "arrows": [["b4", "e1", [46, 238, 224, 215]]]},
            {"fast_chain": ["Qd2", "Bxc3", "Qxc3"], "narration": "White defends with Queen d2, you trade on c3, Queen recaptures...", "accent": [255, 215, 75], "badge": "!", "zoom": 1.36, "focus_sq": "c3", "eval_frac": 0.04, "eval_txt": "M1", "label": "7. Qd2 Bxc3  8. Qxc3", "arrows": []},
            {"uci": "Qc1#", "narration": "And Queen c1 is back-rank CHECKMATE in eight moves!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "c1", "eval_frac": 0.03, "eval_txt": "0-1", "label": "8... Qc1#  •  CHECKMATE", "arrows": [["c1", "e1", [255, 205, 55, 225]]], "bot_mat": "WIN"},
        ],
    },
    {
        "title": "Fishing Pole Trap in the Ruy Lopez",
        "hero_side": "black",
        "white_player": "horatio_caro",
        "black_player": "magnus_carlsen",
        "caption": "The Fishing Pole Trap catches even 1800+ players off guard! 🎣♟️\n\nWould you have taken the knight on g4? 👇\n\nFollow @prim.echess for daily chess traps!\n\n#chess #ruylopez #magnuscarlsen #chessreels #chesstraps #checkmate",
        "steps": [
            {"is_vs_intro": True, "narration": "What if Magnus baited you with the lethal Fishing Pole Trap?!", "accent": [96, 185, 255]},
            {"fast_chain": ["e4", "e5", "Nf3", "Nc6", "Bb5", "Nf6", "O-O", "Ng4"], "narration": "In the Ruy Lopez, White castles and Magnus jumps Knight g4!", "accent": [96, 185, 255], "badge": "!", "zoom": 1.15, "focus_sq": "g4", "eval_frac": 0.55, "eval_txt": "+0.4", "label": "Ruy Lopez  •  4... Ng4!", "arrows": [["g4", "h2", [96, 185, 255, 190]]]},
            {"fast_chain": ["h3", "h5"], "narration": "White kicks the knight with h3... and Magnus leaves it there with h5!!", "accent": [46, 238, 224], "badge": "!!", "zoom": 1.46, "focus_sq": "h5", "eval_frac": 0.46, "eval_txt": "!!", "label": "5. h3 h5!!  •  FISHING POLE", "arrows": [["h3", "g4", [235, 75, 75, 195]], ["h8", "h1", [46, 238, 224, 190]]]},
            {"fast_chain": ["hxg4", "hxg4"], "narration": "White takes the bait! Pawn recaptures, ripping open the h-file!", "accent": [255, 88, 88], "badge": "??", "zoom": 1.36, "focus_sq": "g4", "eval_frac": 0.14, "eval_txt": "-4.8", "label": "6. hxg4?? hxg4!", "arrows": [["g4", "f3", [235, 75, 75, 205]], ["h8", "h1", [46, 238, 224, 205]]], "top_mat": "+2"},
            {"fast_chain": ["Ne1", "Qh4"], "narration": "The knight retreats to e1, and Queen h4 threatens instant mate!", "accent": [255, 205, 65], "badge": "!", "zoom": 1.38, "focus_sq": "h4", "eval_frac": 0.05, "eval_txt": "M3", "label": "7. Ne1 Qh4!  •  UNSTOPPABLE", "arrows": [["h4", "h1", [235, 75, 75, 215]]]},
            {"fast_chain": ["f4", "g3"], "narration": "White desperately makes room with f4, but g3 locks the cage shut!", "accent": [46, 238, 224], "badge": "!", "zoom": 1.42, "focus_sq": "g3", "eval_frac": 0.04, "eval_txt": "M1", "label": "8. f4 g3!  •  CAGE LOCKED", "arrows": [["g3", "f2", [235, 75, 75, 210]]]},
            {"fast_chain": ["Rf3", "Qh1#"], "narration": "Rook f3 is too late — Queen h1 CHECKMATE!", "accent": [255, 215, 65], "badge": "#", "zoom": 1.52, "focus_sq": "h1", "eval_frac": 0.03, "eval_txt": "0-1", "label": "9... Qh1#  •  CHECKMATE", "arrows": [["h1", "f1", [255, 205, 55, 225]], ["g3", "f2", [46, 238, 224, 205]]], "bot_mat": "WIN"},
        ],
    },
]


def generate_episode_with_gemini(api_key: str, used_titles: list[str], feedback_error: str = "") -> dict:
    client = genai.Client(api_key=api_key)
    players_desc = json.dumps(
        {k: {"name": v["name"], "subtitle": v["subtitle"]} for k, v in AVAILABLE_PLAYERS.items()},
        indent=2,
    )
    err_note = f"\nIMPORTANT FIX FROM PREVIOUS ATTEMPT: {feedback_error}\n" if feedback_error else ""
    prompt = f"""You are a viral chess Reels scriptwriter for @prim.echess (minimalist, high-retention @chess_strive style).
Create ONE original, 100% chess-legal tactical trap or 'What If' grandmaster matchup video (7 to 10 steps total, ~35-45 seconds).
{err_note}
Roster keys available for "white_player" and "black_player":
{players_desc}

DO NOT repeat any of these used episode titles: {json.dumps(used_titles[-40:])}

STRICT SCHEMA & RULES:
1. Top-level fields:
   - "title": unique descriptive title
   - "hero_side": "white" or "black" (whichever side wins the trap!)
   - "white_player": roster key
   - "black_player": roster key
   - "caption": punchy Instagram Reels caption with a question for comments + "Follow @prim.echess" + 6 hashtags
   - "steps": array of 7 to 10 step objects
2. Step 0 MUST be: {{"is_vs_intro": true, "narration": "1-sentence viral hook!", "accent": [46, 238, 224]}}
3. Move steps (steps 1..N) MUST represent a SINGLE continuous legal chess game from the standard starting position!
   - Use standard SAN moves (like "e4", "Nf3", "Bc4", "Nxf7", "Kxf7", "Qh5", "Qf7#") in either `"fast_chain": ["e4", "e5", "Nf3"]` (2-6 rapid setup moves) or `"uci": "Nxf7"` (1 dramatic move). Double-check that EVERY move is 100% legal!
   - Each move step includes:
     "narration": short punchy English line (1 sentence),
     "accent": [R, G, B],
     "badge": null or "!!" or "!" or "?!" or "??" or "#",
     "zoom": 1.0 for setup, 1.30-1.52 for key moves/checkmate,
     "focus_sq": target square like "f7",
     "eval_frac": 0.03 to 0.98 (White's share of eval bar: >0.5 White winning, <0.5 Black winning),
     "eval_txt": "+0.3", "!!", "M1", "1-0", or "0-1",
     "label": ASCII-only notation pill e.g. "6. Nxf7!! • BRILLIANT" (NO emojis in label!),
     "arrows": list of ["from_sq", "to_sq", [R, G, B, 205]],
     "top_mat": "" or "+2" or "WIN",
     "bot_mat": "" or "+2" or "WIN".

Return ONLY valid JSON."""

    models_cascade = [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.8-flash",
        "gemini-2.5-pro",
    ]
    last_model_err = None
    resp = None
    for m_name in models_cascade:
        try:
            resp = client.models.generate_content(
                model=m_name,
                contents=prompt,
                config={"response_mime_type": "application/json"},
            )
            break
        except Exception as me:
            last_model_err = me
            continue
    if resp is None:
        raise RuntimeError(f"All Gemini models in cascade failed: {last_model_err}")
    text = re.sub(r"^```json\s*|\s*```$", "", resp.text.strip())
    return json.loads(text)


def generate_episode(out_json: Path) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    used = load_history()

    if api_key:
        last_err = ""
        for attempt in range(3):
            try:
                ep = generate_episode_with_gemini(api_key, used, feedback_error=last_err)
                ok, reason = normalize_and_validate_episode(ep)
                if ok:
                    out_json.write_text(json.dumps(ep, indent=2), encoding="utf-8")
                    print(f"Generated & chess-verified AI episode (attempt {attempt + 1}): {ep['title']}")
                    return ep
                last_err = reason
                print(f"Gemini attempt {attempt + 1} failed chess validation ({reason}), retrying...")
            except Exception as e:
                last_err = str(e)
                print(f"Gemini attempt {attempt + 1} exception: {e}")

    # Pick next unused verified episode from bank
    for candidate in VERIFIED_EPISODE_BANK:
        ep_copy = json.loads(json.dumps(candidate))
        ok, reason = normalize_and_validate_episode(ep_copy)
        if ok and ep_copy["title"] not in used:
            out_json.write_text(json.dumps(ep_copy, indent=2), encoding="utf-8")
            print(f"Selected verified bank episode: {ep_copy['title']}")
            return ep_copy

    ep_copy = json.loads(json.dumps(VERIFIED_EPISODE_BANK[len(used) % len(VERIFIED_EPISODE_BANK)]))
    normalize_and_validate_episode(ep_copy)
    out_json.write_text(json.dumps(ep_copy, indent=2), encoding="utf-8")
    return ep_copy


if __name__ == "__main__":
    out_p = BASE_DIR / "output" / "current_episode.json"
    out_p.parent.mkdir(exist_ok=True)
    generate_episode(out_p)
