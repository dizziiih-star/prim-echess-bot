"""Vypíše podklady pro PDF sešit (JSON) z archivovaných epizod.

Výstup se předává nástroji na tvorbu dokumentu (brief), případně se použije
pro ruční sestavení. Skript sám nic nesází.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import chess_pdf as cp

BADGE_LABEL = {"BEST": "!", "BLUNDER": "??", "BRILLIANT": "!!", "MISTAKE": "?!", "#": "#"}


def episode_to_brief(ep: dict, ep_no: int) -> dict:
    steps = []
    for st in cp.episode_moves(ep):
        if not st.get("san") and not st.get("label"):
            continue
        steps.append({
            "san": st.get("san"),
            "label": st.get("label"),
            "badge": BADGE_LABEL.get(st.get("badge") or "", st.get("badge")),
            "narration": st.get("narration"),
        })
    return {
        "number": ep_no,
        "title": ep.get("title"),
        "white": ep.get("white_player"),
        "black": ep.get("black_player"),
        "hero_side": ep.get("hero_side"),
        "steps": steps,
        "pgn": cp.build_pgn(ep),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("episodes", nargs="+")
    ap.add_argument("--out", default="output/pdf_sources/episode_briefs.json")
    args = ap.parse_args()

    eps = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.episodes]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([episode_to_brief(e, i) for i, e in enumerate(eps, 1)],
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"briefs -> {out}")


if __name__ == "__main__":
    main()
