"""Připraví podklady pro PDF sešit z epizod (episodes/*.json).

Skript nic nesází sám: vypíše strukturovaný JSON s diagramy (PNG), tahy a texty,
které pak předáme nástroji na dokumenty. Diagramy se renderují z SVG figurek.

Použití:
    python make_pdf.py --out output/pdf_sources episodes/2026-12-19_*.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import chess_pdf as cp


def build(episode_paths: list[Path], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    episodes = [json.loads(p.read_text(encoding="utf-8")) for p in episode_paths]

    result = []
    for ei, ep in enumerate(episodes, 1):
        flip = ep.get("hero_side") == "black"
        steps = cp.episode_moves(ep)
        step_data = []
        for si, st in enumerate(steps):
            if st.get("san") is None and not st.get("label"):
                continue
            png = out_dir / f"ep{ei}_step{si}.png"
            cp.render_board_png(st["board_after"], png, flip=flip, last_move=st.get("move"))
            step_data.append({
                "diagram": str(png),
                "san": st.get("san"),
                "label": st.get("label"),
                "badge": st.get("badge"),
                "narration": st.get("narration"),
            })
        result.append({
            "title": ep.get("title"),
            "players": {"white": ep.get("white_player"), "black": ep.get("black_player")},
            "steps": step_data,
            "pgn": cp.build_pgn(ep),
        })

    out = out_dir / "sources.json"
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("episodes", nargs="+")
    ap.add_argument("--out", default="output/pdf_sources")
    args = ap.parse_args()
    print("sources ->", build([Path(p) for p in args.episodes], Path(args.out)))


if __name__ == "__main__":
    main()
