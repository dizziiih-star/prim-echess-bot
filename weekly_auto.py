"""Prime Chess - automatic weekly workbook (episode pick -> meta via Gemini -> PDF -> art).

  python weekly_auto.py                 # pick best episode from the last 7 days
  python weekly_auto.py --episode episodes/X.json
  python weekly_auto.py --dry-run       # no Gemini, fallback texts (offline test)

Writes: drops/<slug>.meta.json, output/weekly/<slug>.pdf, drops/gumroad/<slug>/{cover,thumbnail}.png,
        drops/gumroad/<slug>/product_page.md, drops/published.json (which episodes were used).

Safety rules (a failure aborts with exit code != 0, nothing is published):
  * every move replayed by python-chess (weekly_drop.analyse_episode raises on illegal)
  * Gemini only writes prose; facts it gets are the engine-verified labels/evals
  * text is rejected if it mentions a move in SAN that is not in the verified line / refutation
  * no invented history: "GM vs GM" episodes are re-framed as a trap, player names are stripped
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import chess

import weekly_drop as W

ROOT = W.ROOT
EPISODES = ROOT / "episodes"
DROPS = ROOT / "drops"
PUBLISHED = DROPS / "published.json"
GEMINI_MODELS = [
    "gemini-helium",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
PLAYER_NAMES = [
    "Mikhail Tal", "Magnus Carlsen", "Hikaru Nakamura", "Bobby Fischer", "Witty Alien", "Horatio Caro",
    "Paul Morphy", "Sipke Ernst", "Georgi Tringov", "Myagmarsuren", "Sergey Karjakin", "Boris Spassky",
    "Bent Larsen", "Samuel Reshevsky", "Reuben Fine",
    "Tal", "Magnus", "Carlsen", "Hikaru", "Nakamura", "Fischer", "Bobby", "Morphy", "Ernst", "Tringov", "Karjakin",
]
SAN_RE = re.compile(r"\b(?:O-O(?:-O)?|[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h]x[a-h][1-8]|[a-h][1-8](?:=[QRBN])?)[+#]?")


# ----------------------------------------------------------------- pick
def load_published() -> dict:
    return json.loads(PUBLISHED.read_text(encoding="utf-8")) if PUBLISHED.exists() else {"episodes": [], "drops": []}


def pick_episodes(days: int = 7) -> list[Path]:
    used = set(load_published()["episodes"])
    today = dt.date.today()
    for window in dict.fromkeys([days, 14, 30, 365]):
        cands = []
        for p in sorted(EPISODES.glob("*.json")):
            if p.name in used:
                continue
            try:
                d = dt.date.fromisoformat(p.name[:10])
            except ValueError:
                continue
            if (today - d).days > window:
                continue
            try:
                ep = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            move_steps = [
                s for s in ep.get("steps", [])
                if not (s.get("is_cold_open") or s.get("is_vs_intro") or s.get("is_puzzle_prompt"))
            ]
            moves = sum(len(s.get("fast_chain") or []) + (1 if (not s.get("fast_chain") and s.get("uci")) else 0) for s in move_steps)
            if moves == 0:
                continue
            # opening traps make the best workbooks (a full line from move 1); puzzles from a FEN are weaker
            score = {"OPENING_TRAP": 3, "BLUNDER_PUNISH": 3, "GM_LEGEND": 2, "TACTICAL_PUZZLE": 1}.get(ep.get("format"), 2)
            score += 1 if not ep.get("initial_fen") else 0
            score += min(moves, 24) / 24
            cands.append((score, p.name, p))
        if cands:
            cands.sort(reverse=True)
            return [c[2] for c in cands]
    sys.exit(f"No unused episode found in {EPISODES}")


def pick_episode(days: int = 7) -> Path:
    return pick_episodes(days)[0]


def _collect_episode_names(ep: dict | None = None) -> list[str]:
    names = list(PLAYER_NAMES)
    if isinstance(ep, dict):
        for k in ("white_player_custom", "black_player_custom"):
            cust = ep.get(k)
            if isinstance(cust, dict) and cust.get("name"):
                raw = re.sub(r"^(?:GM|IM|FM|WGM)\s+", "", str(cust["name"]).strip(), flags=re.I)
                if raw:
                    names.insert(0, raw)
                    parts = [pt for pt in raw.split() if len(pt) >= 3 and not pt.endswith(".")]
                    names.extend(parts)
    # Longest phrases first so "Magnus Carlsen" is replaced before "Magnus"
    return sorted(set(names), key=len, reverse=True)


# ----------------------------------------------------------------- facts for the writer
def facts(ep: dict, a: dict) -> dict:
    extra_names = _collect_episode_names(ep)
    return {
        "video_title": strip_names(ep["title"], extra_names),
        "hero_side": ep.get("hero_side", "white"),
        "steps": [{"n": i + 1, "move": s["label"], "eval_after": s["eval"], "engine_best": s["best"],
                   "next_move": (a["steps"][i + 1]["label"] if i + 1 < len(a["steps"]) else ""),
                   "video_text": strip_names(s["narration"], extra_names)} for i, s in enumerate(a["steps"])],
        "decisive_mistake": {"move": a["blunder"]["label"], "eval": a["blunder"]["eval"],
                             "better_moves": [f"{r['san']} ({r['eval']}): {r['line']}" for r in a["refutation"]]},
        "pgn": a["pgn"],
    }


def strip_names(s: str, names_list: list[str] | None = None) -> str:
    for n in (names_list or _collect_episode_names()):
        s = re.sub(rf"\b{re.escape(n)}'s\b", "the attacker's", s, flags=re.I)
        s = re.sub(rf"\b{re.escape(n)}\b", "the player", s, flags=re.I)
    return s


PROMPT = """You write the text for a 5-page chess PDF workbook sold by "Prime Chess".
Use ONLY the verified facts below (moves and Stockfish evals are engine-checked). Rules:
- Never invent players, games, years, ratings, statistics or history. Do not name any real person.
- Only mention moves that appear in the facts (exact SAN). Do not invent other variations.
- Plain, friendly English for beginners/club players. No hype words like "iconic", "legendary".
- Explain a mistake ONLY by the concrete reply it allows (see "next_move" and "better_moves"), never by vague
  claims like "weakens squares" unless the facts show it. Example: "9. h3?? loses because it allows 9... Nd4!!".
- coach_tips must add something NEW that the step's narration does not already say.
- The checklist must be general questions useful in any game (not about this exact line).
- "coach_tips" keys are step numbers "n" (as strings), max 4 tips, each 1 sentence.
- "narrations" gives one clear 1-2 sentence explanation for EVERY step n (what the move does / why).
Return JSON:
{{"title": "short name of the trap/idea, max 5 words, e.g. 'The Siberian Trap'",
 "subtitle": "opening + what happens, max 12 words",
 "anatomy": "3-4 sentences: which pieces, which square, why it works",
 "tips": ["3 practical tips"],
 "checklist": ["5 short yes/no questions to ask before a move"],
 "coach_tips": {{"n": "tip"}},
 "narrations": {{"n": "explanation"}},
 "keyTakeaway": "1 sentence",
 "category": "traps | tactics | openings | defense",
 "includes": ["4 short bullet points of what the PDF contains"],
 "summary": "1 sentence for the shop page",
 "description": "shop page text, 2 short paragraphs, plain text"}}

FACTS:
{facts}
"""


def gemini_meta(f: dict) -> dict:
    from google import genai
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    last = None
    for m in GEMINI_MODELS:
        try:
            r = client.models.generate_content(model=m, contents=PROMPT.format(facts=json.dumps(f, indent=1)),
                                               config={"response_mime_type": "application/json"})
            return json.loads(re.sub(r"^```json\s*|\s*```$", "", r.text.strip()))
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"   gemini {m} failed: {str(e)[:120]}")
    raise RuntimeError(f"All Gemini models failed: {last}")


def fallback_meta(f: dict) -> dict:
    b = f["decisive_mistake"]
    clean_t = re.sub(r"^What If .*?\((.*?)\)$", r"\1", f["video_title"]).strip()
    clean_t = re.sub(r"^(?:13-Year-Old\s+)?the attacker's\s+", "The ", clean_t, flags=re.I)
    clean_t = re.sub(r"\bthe player\b", "Master", clean_t, flags=re.I)
    clean_t = strip_names(clean_t)[:60].strip(" -:")
    if not clean_t:
        clean_t = "Tactical Checkmate Study"
    return {
        "title": clean_t,
        "subtitle": f"{f['steps'][-1]['move']} - the full line, engine-checked",
        "anatomy": f"The decisive mistake is {b['move']} (Stockfish {b['eval']}). Study the position before it and compare with the better moves on page 2.",
        "tips": ["Before every move, list the opponent's checks, captures and threats.",
                 "When a piece is the only defender of a square, ask whether it can be lured away.",
                 "Replay the line from both sides until you can do it without the PDF."],
        "checklist": ["Does my opponent have any checks?", "Is any of my pieces the only defender of a key square?",
                      "Is my king's shelter weakened?", "What does my opponent's last move threaten?",
                      "Is there a forcing move (check, capture, threat) for me?"],
        "coach_tips": {}, "narrations": {}, "keyTakeaway": "", "category": "traps", "includes": [],
        "summary": "A 5-page printable chess PDF, every move checked by Stockfish.", "description": "",
    }


# ----------------------------------------------------------------- validation
def validate(meta: dict, f: dict) -> list[str]:
    errs = []
    allowed = set()
    for s in f["steps"]:
        allowed.add(re.sub(r"^\d+\.+\s*", "", s["move"]).rstrip("!?"))
        allowed.add(s["engine_best"])
    for line in f["decisive_mistake"]["better_moves"]:
        allowed.update(SAN_RE.findall(line))
    allowed.update(SAN_RE.findall(f["pgn"]))
    norm = lambda m: m.rstrip("+#")
    allowed_n = {norm(m) for m in allowed}
    texts = [meta.get(k, "") for k in ("title", "subtitle", "anatomy", "keyTakeaway", "summary", "description")]
    texts += list(meta.get("tips", [])) + list(meta.get("checklist", [])) + list(meta.get("includes", []))
    texts += list(map(str, meta.get("coach_tips", {}).values())) + list(map(str, meta.get("narrations", {}).values()))
    for t in texts:
        for m in SAN_RE.findall(str(t)):
            if norm(m) not in allowed_n and not re.fullmatch(r"[a-h][1-8]", m):  # bare squares are fine
                errs.append(f"unverified move '{m}' in: {str(t)[:80]}")
        for n in PLAYER_NAMES[:6]:
            if n.lower() in str(t).lower():
                errs.append(f"real person named ('{n}') in: {str(t)[:80]}")
    for k in ("title", "anatomy", "tips", "checklist"):
        if not meta.get(k):
            errs.append(f"missing {k}")
    return errs


# ----------------------------------------------------------------- product page
def product_page(slug: str, meta: dict, n_pages: int) -> str:
    inc = "\n".join(f"- {i}" for i in meta.get("includes", []))
    return f"""# Gumroad - {meta['product_name']}

URL slug: {slug}
Price: 3 USD

## Summary
{meta.get('summary', '')}

## Description
{meta.get('description', '')}

**What you get:**
{inc}

**Format:** PDF, {n_pages} A4 pages, engine-checked (Stockfish depth {meta['depth']}).
Made by Prime Chess (@prim.echess). New workbook every week.

## Files
- Content: output/weekly/{slug}.pdf
- Cover: drops/gumroad/{slug}/cover.png
- Thumbnail: drops/gumroad/{slug}/thumbnail.png
- Settings: Mark product as e-publication for VAT purposes = ON
"""


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode")
    ap.add_argument("--depth", type=int, default=18)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true", help="no Gemini (fallback texts)")
    ap.add_argument("--no-record", action="store_true", help="do not write drops/published.json")
    args = ap.parse_args()

    cand_paths = [Path(args.episode)] if args.episode else pick_episodes(args.days)
    ep_path = None
    ep = None
    a = None
    last_ep_err = None
    for cp in cand_paths:
        try:
            cand_ep = json.loads(cp.read_text(encoding="utf-8"))
            brill = {i for i, s in enumerate(cand_ep["steps"]) if s.get("badge") in ("!!", "BRILLIANT")}
            a = W.analyse_episode(cand_ep, args.depth, brill)
            ep_path, ep = cp, cand_ep
            break
        except Exception as exc:
            last_ep_err = exc
            print(f"   skipping candidate {cp.name}: {exc}")
            if args.episode:
                raise
    if ep is None or ep_path is None or a is None:
        sys.exit(f"All candidate episodes failed engine analysis: {last_ep_err}")
    print(f"[1/5] episode: {ep_path.name}")
    f = facts(ep, a)

    print("[2/5] texts …")
    meta = None
    if not args.dry_run and os.environ.get("GEMINI_API_KEY"):
        for attempt in range(3):
            try:
                cand = gemini_meta(f)
            except Exception as exc:
                print(f"   {exc}")
                break  # every model failed: use the verified fallback texts
            errs = validate(cand, f)
            if not errs:
                meta = cand
                break
            print(f"   attempt {attempt + 1} rejected: {errs[:3]}")
            f["previous_errors"] = errs[:6]
    if meta is None:
        print("   using fallback texts (verified, generic)")
        meta = fallback_meta(f)
        errs = validate(meta, f)
        if errs:
            sys.exit(f"Fallback text failed validation: {errs}")

    # narration on PDF = writer's explanation (names stripped), never the video's dramatised line
    ep_names = _collect_episode_names(ep)
    narr = {int(k): v for k, v in meta.pop("narrations", {}).items()}
    for i, s in enumerate(a["steps"]):
        s["narration"] = narr.get(i + 1) or strip_names(s["narration"], ep_names)
    # coach tips are keyed by step number n (1-based) -> weekly_drop keys them by episode idx
    coach = {a["steps"][int(k) - 1]["idx"]: v for k, v in meta.get("coach_tips", {}).items()
             if str(k).isdigit() and 1 <= int(k) <= len(a["steps"])}

    for k in list(coach):
        st_ = next(s for s in a["steps"] if s["idx"] == k)
        if coach[k].strip(" .").lower() in st_["narration"].lower():
            del coach[k]

    pubs = load_published()
    number = f"{len(pubs['drops']) + 1:02d}"
    slug = re.sub(r"^the-", "", W.slugify(meta["title"]))
    hero_white = ep.get("hero_side") != "black"
    hero_steps = [s for s in a["steps"] if (s["label"].split(" ")[0].endswith("...")) != hero_white]
    key_step = next((s for s in hero_steps if s["ann"] == "!!"), None) or \
        next((s for s in reversed(hero_steps) if s["ann"] != "#"), a["steps"][-1])
    final = a["steps"][-1]
    meta_full = {
        "id": slug, "title": meta["title"], "subtitle": meta.get("subtitle", ""), "date": dt.date.today().isoformat(),
        "depth": args.depth, "key_step": a["steps"].index(key_step), "anatomy": meta["anatomy"],
        "tips": meta["tips"][:3], "checklist": meta["checklist"][:5], "coach_tips": coach,
    }
    W.OUT.mkdir(parents=True, exist_ok=True)
    html_path, pdf_path = W.OUT / f"{slug}.html", W.OUT / f"{slug}.pdf"
    print("[3/5] HTML → PDF …")
    html_path.write_text(W.build_html(ep, a, meta_full), encoding="utf-8")
    if os.environ.get("SKIP_PDF"):
        print("   SKIP_PDF - HTML only", html_path)
    else:
        W.html_to_pdf(html_path, pdf_path)
        check_pdf(pdf_path)

    # cover = position before the final move, arrow = final move
    pre = chess.Board(final["fen_before"])
    store = {**{k: v for k, v in meta.items() if k not in ("coach_tips",)}, "id": slug, "level": "",
             "coach_tips": {str(k): v for k, v in coach.items()}, "number": number,
             "cover_fen": pre.fen(), "cover_move": final["move"], "flipped": not hero_white,
             "cover_line": meta.get("subtitle", ""), "episode": ep_path.name,
             "product_name": f"Chess Workbook #{number} — {meta['title']}", "depth": args.depth}
    meta_path = DROPS / f"{slug}.meta.json"
    meta_path.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("[4/5] Gumroad art …")
    sys.path.insert(0, str(DROPS))
    from make_gumroad_art import art
    out_dir = DROPS / "gumroad" / slug
    art(meta_path, out_dir)
    import shutil
    if pdf_path.exists():
        shutil.copy2(pdf_path, out_dir / f"primechess-{slug}.pdf")
    (out_dir / "product_page.md").write_text(product_page(slug, store, 5), encoding="utf-8")

    if not args.no_record:
        pubs["episodes"].append(ep_path.name)
        pubs["drops"].append({"id": slug, "number": number, "date": meta_full["date"], "episode": ep_path.name})
        PUBLISHED.write_text(json.dumps(pubs, indent=2) + "\n", encoding="utf-8")
    print(f"[5/5] done: {pdf_path}\n   meta {meta_path}\n   art  {out_dir}")
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a", encoding="utf-8") as fh:
            fh.write(f"slug={slug}\npdf={pdf_path}\nmeta={meta_path}\n")


def check_pdf(pdf: Path) -> None:
    try:
        from pypdf import PdfReader
    except ImportError:
        print("   (pypdf missing - page check skipped)")
        return
    r = PdfReader(str(pdf))
    txt = "".join(p.extract_text() or "" for p in r.pages)
    if len(r.pages) != 5:
        sys.exit(f"PDF has {len(r.pages)} pages, expected 5 (layout overflow)")
    if "[anatomy text]" in txt or "[tip]" in txt or "[check]" in txt:
        sys.exit("PDF still contains placeholder text")
    print(f"   PDF OK: 5 pages, {pdf.stat().st_size // 1024} kB")


if __name__ == "__main__":
    main()
