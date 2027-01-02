"""Build this week's Prime Chess workbook, its shop art and its metadata (no AI service needed).

  python weekly_auto.py                          # next theme in the rotation
  python weekly_auto.py --theme backRankMate
  python weekly_auto.py --no-record              # try it out, do not mark anything as used

Writes drops/<slug>.meta.json, output/weekly/<slug>.pdf, drops/gumroad/<slug>/{cover,thumbnail}.png,
the PDF copy that gets uploaded, and drops/published.json (theme, puzzles and trap used).
Any problem stops the run with a non-zero exit code, so nothing half-finished is ever sold.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import shutil
import sys

import chess.engine

import workbook as W

DROPS = W.ROOT / "drops"
PUBLISHED = DROPS / "published.json"
PRICE_USD = 3


def load_published() -> dict:
    return json.loads(PUBLISHED.read_text(encoding="utf-8")) if PUBLISHED.exists() else {"episodes": [], "drops": []}


def meta_for(issue: dict, slug: str, pages: int) -> dict:
    theme = W.THEMES[issue["theme"]]
    featured = issue["levels"][2][-1]
    name = theme["name"]
    return {
        "id": slug, "number": issue["number"], "theme": issue["theme"], "title": f"{name}: {W.PUZZLES} Puzzles",
        "product_name": f"Chess Workbook #{issue['number']} — {name}",
        "subtitle": f"{W.PUZZLES} puzzles from real games in three levels, every answer explained",
        "date": dt.date.today().isoformat(), "price_usd": PRICE_USD, "pages": pages, "category": "tactics",
        "level": "Beginner to intermediate", "keyTakeaway": theme["habit"],
        "summary": f"{W.PUZZLES} printable puzzles on {name.lower()}, every answer explained, plus one opening trap.",
        "description": (f"{theme['what']}\n\nThis workbook trains that one pattern until you see it: {W.PUZZLES} positions "
                        "from real games, ordered from easy to hard, each answer explained in plain words and checked "
                        "with Stockfish. Print it, solve with a pencil, tick your score."),
        "includes": [f"{W.PUZZLES} puzzles in three levels", "Every answer explained, with a diagram",
                     "The pattern on one page with two worked examples", "An opening trap, move by move",
                     f"{pages} printable A4 pages"],
        "cover_fen": featured["board"].fen(), "cover_move": "", "flipped": not featured["board"].turn,
        "cover_line": f"{W.PUZZLES} puzzles from real games, every answer explained",
    }


def product_page(meta: dict) -> str:
    inc = "\n".join(f"- {i}" for i in meta["includes"])
    return (f"# Gumroad - {meta['product_name']}\n\nURL slug: {meta['id']}\nPrice: {meta['price_usd']} USD\n\n"
            f"## Summary\n{meta['summary']}\n\n## Description\n{meta['description']}\n\n**What you get:**\n{inc}\n")


def main() -> None:
    order = list(W.THEMES)
    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", choices=order)
    ap.add_argument("--depth", type=int, default=16)
    ap.add_argument("--no-record", action="store_true", help="do not write drops/published.json")
    args = ap.parse_args()

    published = load_published()
    drops = published["drops"]
    themed = sum(1 for d in drops if d.get("theme"))
    theme = args.theme or order[themed % len(order)]
    number = f"{len(drops) + 1:02d}"
    slug = f"{W.THEMES[theme]['name'].lower().replace(' ', '-')}-{number}"
    used = {i for d in drops for i in d.get("puzzles", []) + [d.get("trap")]}
    rng = random.Random(f"{theme}-{number}")  # the same week always builds the same book

    print(f"[1/4] {W.THEMES[theme]['name']}: choosing and checking puzzles with Stockfish")
    engine = chess.engine.SimpleEngine.popen_uci(W.find_stockfish())
    try:
        levels, examples = W.choose(theme, used, engine, rng, args.depth)
        solved = {lv: [W.solve(p, engine) for p in ps] for lv, ps in levels.items()}
        issue = {"theme": theme, "number": number, "next_theme": order[(order.index(theme) + 1) % len(order)],
                 "levels": solved, "examples": [W.solve(p, engine) for p in examples],
                 "trap": W.trap(used, engine, rng)}
    finally:
        engine.quit()

    print("[2/4] layout and PDF")
    out = W.ROOT / "output" / "weekly"
    out.mkdir(parents=True, exist_ok=True)
    pdf = out / f"{slug}.pdf"
    pages = W.to_pdf(W.build_html(issue), out / f"{slug}.html", pdf)
    print(f"      {pages} pages, {pdf.stat().st_size // 1024} kB")

    print("[3/4] shop art")
    meta = meta_for(issue, slug, pages)
    meta_path = DROPS / f"{slug}.meta.json"
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sys.path.insert(0, str(DROPS))
    from make_gumroad_art import art
    folder = DROPS / "gumroad" / slug
    art(meta_path, folder)
    shutil.copy2(pdf, folder / f"primechess-{slug}.pdf")
    (folder / "product_page.md").write_text(product_page(meta), encoding="utf-8")

    if not args.no_record:
        drops.append({"id": slug, "number": number, "date": meta["date"], "theme": theme,
                      "puzzles": [p["id"] for ps in levels.values() for p in ps] + [p["id"] for p in examples],
                      "trap": issue["trap"]["id"]})
        PUBLISHED.write_text(json.dumps(published, indent=2) + "\n", encoding="utf-8")
    print(f"[4/4] done: {pdf}\n      meta {meta_path}\n      art  {folder}")
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a", encoding="utf-8") as fh:
            fh.write(f"slug={slug}\npdf={pdf}\nmeta={meta_path}\n")


if __name__ == "__main__":
    main()
