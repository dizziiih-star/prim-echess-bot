#!/usr/bin/env python3
"""Add a published workbook to the website manifest (site repo public/data/packs.json).

Usage: python site_pack.py drops/<slug>.meta.json <gumroad_url> <site_repo_dir>
Puts the new pack first and keeps the newest 3 (FIFO). Never adds a PDF file —
the buy button links to Gumroad.
"""
import datetime as dt
import json
import sys
from pathlib import Path

import chess


def first_move_squares(fen: str, uci: str):
    try:
        m = chess.Move.from_uci(uci)
        return chess.square_name(m.from_square), chess.square_name(m.to_square)
    except Exception:
        return None, None


def key_move(fen: str, uci: str) -> str:
    try:
        b = chess.Board(fen)
        m = chess.Move.from_uci(uci)
        san = b.san(m)
        num = f"{b.fullmove_number}." if b.turn == chess.WHITE else f"{b.fullmove_number}..."
        return f"{num} {san}"
    except Exception:
        return ""


def build_pack(meta: dict, url: str) -> dict:
    fen = meta.get("cover_fen", chess.STARTING_FEN)
    board_fen = fen.split()[0]
    frm, to = first_move_squares(fen, meta.get("cover_move", ""))
    title = meta.get("product_name") or meta["title"]
    title = title.replace(" — ", ": ")
    includes = meta.get("includes") or []
    if isinstance(includes, str):
        includes = [includes]
    pack = {
        "id": meta["id"],
        "title": title,
        "subtitle": meta.get("subtitle", "")[:140].rstrip(". "),  # the website adds the full stop
        "category": meta.get("category") if meta.get("category") in ("traps", "openings", "what-ifs", "tactics") else "traps",
        "priceUsd": 3,
        "pages": meta.get("pages", 5),
        "linesCount": 1,
        "level": meta.get("level") or "Beginner–Intermediate",
        "status": "available",
        "updatedAt": meta.get("date") or dt.date.today().isoformat(),
        "fen": board_fen,
        "flipped": str(meta.get("flipped")).lower() == "true",
        "keyMove": key_move(fen, meta.get("cover_move", "")) or meta.get("title", ""),
        "keyTakeaway": meta.get("keyTakeaway", "")[:240],
        "includes": [str(x) for x in includes][:5],
        "sourceShortTitle": meta.get("title", ""),
        "pdfPath": "",
        "buyUrl": url,
    }
    if frm and to:
        pack["highlightSquares"] = [frm, to]
        pack["arrow"] = {"from": frm, "to": to, "tone": "brilliant"}
        pack["badge"] = {"square": to, "annotation": "brilliant"}
    return pack


def main():
    meta_path, url, site = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    if not url.startswith("https://"):
        sys.exit(f"bad url: {url}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    mf = site / "public" / "data" / "packs.json"
    data = json.loads(mf.read_text(encoding="utf-8"))
    pack = build_pack(meta, url)
    rest = [p for p in data["packs"] if p["id"] != pack["id"]]
    data["packs"] = ([pack] + rest)[:3]
    data["updatedAt"] = dt.date.today().isoformat()
    mf.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("site packs:", [p["id"] for p in data["packs"]])


if __name__ == "__main__":
    main()
