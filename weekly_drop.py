"""Prime Chess - weekly PDF drop pipeline (prototype).

Steps:
  1. Load an archived episode (episodes/*.json), replay every move with python-chess
     (illegal move -> hard fail), run local Stockfish on each step and correct annotations.
  2. Build a 5-page dark A4 HTML workbook with SVG boards and print it to PDF via
     headless Edge/Chrome (no Playwright needed).
  3. Optionally upload the full PDF to Gumroad (GUMROAD_ACCESS_TOKEN + GUMROAD_PRODUCT_ID)
     -> buyUrl. The full PDF is NEVER written into the public site repo.
  4. Rotate site-repo/public/data/packs.json (new pack first, keep exactly 3).

Usage:
  python weekly_drop.py --episode episodes/<file>.json [--depth 18] [--no-site] [--upload]
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import chess
import chess.engine
import chess.pgn
import chess.svg

ROOT = Path(__file__).resolve().parent
STOCKFISH = ROOT / "bin" / ("stockfish.exe" if os.name == "nt" else "stockfish")
if not STOCKFISH.exists():  # CI (apt): /usr/games/stockfish
    STOCKFISH = Path(shutil.which("stockfish") or "/usr/games/stockfish")
SITE = ROOT / "site-repo"
OUT = ROOT / "output" / "weekly"

# light, ink-friendly version of the brand palette (video/src/brand.ts): the workbook is meant to be printed
BG, CARD, ACC, RED, GOLD = "#fffdf8", "#fff6e5", "#94520f", "#c63a2b", "#a87200"
INK, MUTED, LINE, SUN = "#120c08", "#6d5337", "#ecdcbd", "#ffc93c"
MATE = 100000


# ----------------------------------------------------------------- 1. chess + engine
def score_cp(info, pov_white=True) -> int:
    s = info["score"].white() if pov_white else info["score"].black()
    return s.score(mate_score=MATE)


def fmt_eval(info) -> str:
    s = info["score"].white()
    if s.is_mate():
        m = s.mate()
        return f"#{m}" if m > 0 else f"#-{abs(m)}"
    return f"{s.score() / 100:+.1f}"


def classify(loss_cp: int, best_cp: int, played_cp: int, is_best: bool, mate_now: bool) -> str:
    """Return annotation suffix from the mover's point of view."""
    if mate_now:
        return "#"
    # missed/allowed mate or big swing
    if played_cp <= -MATE // 2 < best_cp or loss_cp >= 250:
        return "??"
    if loss_cp >= 120:
        return "?"
    if loss_cp >= 50:
        return "?!"
    return "" if not is_best else "!"


def _parse_move_any(board: chess.Board, tok: str) -> chess.Move:
    tok = str(tok).strip()
    try:
        mv = chess.Move.from_uci(tok)
        if mv in board.legal_moves:
            return mv
    except ValueError:
        pass
    try:
        return board.parse_san(tok)
    except ValueError as exc:
        raise ValueError(f"Illegal move {tok} in {board.fen()}") from exc


def analyse_episode(ep: dict, depth: int, brilliant_hint: set[int]) -> dict:
    if not STOCKFISH.exists():
        sys.exit(f"Stockfish not found: {STOCKFISH}")
    init_fen = ep.get("initial_fen")
    board = chess.Board(init_fen or chess.STARTING_FEN)
    game = chess.pgn.Game()
    if init_fen:
        game.setup(board)
    game.headers.update({"Event": ep["title"], "Site": "Prime Chess", "White": ep.get("white_player", "?"),
                         "Black": ep.get("black_player", "?")})
    node = game
    steps = []
    with chess.engine.SimpleEngine.popen_uci(str(STOCKFISH)) as eng:
        lim = chess.engine.Limit(depth=depth)
        for idx, st in enumerate(ep["steps"]):
            if st.get("is_cold_open") or st.get("is_vs_intro") or st.get("is_puzzle_prompt"):
                continue
            raw_tokens = list(st["fast_chain"]) if st.get("fast_chain") else ([st["uci"]] if st.get("uci") else [])
            if not raw_tokens:
                continue
            ucis: list[str] = []
            for k, u in enumerate(raw_tokens):
                try:
                    mv = _parse_move_any(board, u)
                except ValueError as exc:
                    raise ValueError(f"Illegal move {u} in step {idx}: {board.fen()}") from exc
                ucis.append(mv.uci())
                is_key = k == len(raw_tokens) - 1
                if is_key:
                    before = board.copy()
                    mover_white = board.turn == chess.WHITE
                    top = eng.analyse(board, lim, multipv=3)
                    best_mv = top[0]["pv"][0]
                    best_cp = score_cp(top[0], mover_white)
                san = board.san(mv)
                node = node.add_variation(mv)
                board.push(mv)
            after_info = eng.analyse(board, lim) if not board.is_game_over() else None
            if board.is_checkmate():
                played_cp, ev = MATE, ("1-0" if not board.turn else "0-1")
            else:
                played_cp = score_cp(after_info, mover_white)
                ev = fmt_eval(after_info)
            loss = max(0, best_cp - played_cp)
            ann = classify(loss, best_cp, played_cp, mv == best_mv, board.is_checkmate())
            if ann == "!" and (idx in brilliant_hint) and loss < 30:
                ann = "!!"
            if ann in ("", "!") and len(ucis) > 1:
                ann = ""  # opening chains: no praise for book moves
            num = before.fullmove_number
            core = san.rstrip("+#")
            suffix = "#" if san.endswith("#") else ("+" if san.endswith("+") else "")
            label = f"{num}{'.' if mover_white else '...'} {core}{suffix}{'' if ann == '#' else ann}"
            alts = [(before.san(i["pv"][0]), fmt_eval(i)) for i in top]
            steps.append({
                "idx": idx, "label": label, "san": san, "ann": ann, "eval": ev, "loss_cp": loss,
                "best": before.san(best_mv), "alts": alts, "fen_after": board.fen(),
                "move": mv.uci(), "narration": st.get("narration", ""), "video_label": st.get("label", ""),
                "video_badge": st.get("badge"), "chain": [chess.Move.from_uci(u) for u in ucis],
                "fen_before": before.fen(), "best_cp": best_cp,
            })
        # refutation: the step that lost the most -> best 3 moves in the position before it
        # the decisive mistake = first big loss made while the position was still holdable
        # (a later "blunder" in an already lost position teaches nothing)
        holdable = [s for s in steps if s["loss_cp"] >= 250 and s["best_cp"] > -300]
        blunder = holdable[0] if holdable else max(steps, key=lambda s: s["loss_cp"])
        prev = chess.Board(blunder["fen_before"])
        top = eng.analyse(prev, lim, multipv=4)
        refut = [
            {"san": prev.san(i["pv"][0]), "eval": fmt_eval(i), "line": prev.variation_san(i["pv"][:6])}
            for i in top
            if i.get("pv") and i["pv"][0].uci() != blunder["move"]
        ][:3]
        if not refut and top:
            refut = [{"san": prev.san(top[0]["pv"][0]), "eval": fmt_eval(top[0]), "line": prev.variation_san(top[0]["pv"][:6])}]
    game.headers["Result"] = board.result() if board.is_game_over() else "*"
    exporter = chess.pgn.StringExporter(headers=False, variations=False, comments=False)
    movetext = game.accept(exporter).strip()
    if init_fen:
        movetext = f'[FEN "{init_fen}"]\n{movetext}'
    return {"steps": steps, "pgn": movetext, "game": game,
            "blunder": blunder, "refutation": refut, "final_fen": board.fen()}


# ----------------------------------------------------------------- 2. html -> pdf
def board_svg(fen: str, move: str | None, flipped: bool, size=300, tone=ACC) -> str:
    b = chess.Board(fen)
    arrows = []
    if move:
        m = chess.Move.from_uci(move)
        arrows = [chess.svg.Arrow(m.from_square, m.to_square, color=tone + "cc")]
    check = b.king(b.turn) if b.is_check() else None
    return chess.svg.board(b, orientation=chess.BLACK if flipped else chess.WHITE, size=size, arrows=arrows,
                           check=check, lastmove=chess.Move.from_uci(move) if move else None,
                           colors={"square light": "#f3e0bb", "square dark": "#bd8f62",
                                   "square light lastmove": "#ffd659", "square dark lastmove": "#dfa92f",
                                   "margin": "#2b1a10", "coord": "#fff4df"}, coordinates=True)


def tone_for(ann: str) -> str:
    return RED if ann in ("??", "?") else GOLD if ann == "?!" else ACC


def e(s: str) -> str:
    return html.escape(s or "")


def build_html(ep: dict, a: dict, meta: dict) -> str:
    flipped = ep.get("hero_side") == "black"
    st = a["steps"]
    half = (len(st) + 1) // 2
    max_per_page = max(len(st[:half]), len(st[half:]))
    step_mm = 35 if max_per_page >= 5 else (42 if max_per_page == 4 else 50)
    step_pad = "2.6mm 3.6mm" if max_per_page >= 4 else "4mm"
    step_mb = "2.4mm" if max_per_page >= 4 else "3.5mm"
    key = meta["key_step"]
    FONT = (Path(__file__).parent / "assets" / "fonts").resolve().as_uri()
    css = f"""
    @font-face {{ font-family:Mont; src:url('{FONT}/Montserrat-SemiBold.ttf'); font-weight:400 600 }}
    @font-face {{ font-family:Mont; src:url('{FONT}/Montserrat-Bold.ttf'); font-weight:700 }}
    @font-face {{ font-family:Mont; src:url('{FONT}/Montserrat-Black.ttf'); font-weight:800 900 }}
    @page {{ size: A4; margin: 0 }}
    * {{ box-sizing: border-box; -webkit-print-color-adjust:exact; print-color-adjust:exact }}
    body {{ margin:0; background:{BG}; color:{INK}; font-family:'Segoe UI',Inter,Mont,'Liberation Sans',Arial,sans-serif; font-size:10.3pt; line-height:1.45 }}
    .page {{ width:210mm; height:297mm; padding:20mm 14mm 14mm; page-break-after:always; position:relative; overflow:hidden;
             background:{BG} }}
    .page:last-child {{ page-break-after:auto }}
    .hdr {{ position:absolute; top:8mm; left:14mm; right:14mm; display:flex; justify-content:space-between; align-items:center;
            font:700 7.5pt Mont,sans-serif; letter-spacing:2px; color:{MUTED}; text-transform:uppercase; border-bottom:1px solid {LINE}; padding-bottom:2mm }}
    .hdr b {{ color:{ACC} }}
    h1 {{ font:900 34pt/1.02 Mont,sans-serif; margin:0 0 4mm; letter-spacing:-0.5px }}
    h2 {{ font:800 15pt Mont,sans-serif; margin:0 0 4mm; color:{INK} }}
    h2::before {{ content:""; display:inline-block; width:3mm; height:3mm; background:{SUN}; border-radius:1mm; margin-right:2.5mm; vertical-align:1px }}
    h3 {{ font:700 10.5pt Mont,sans-serif; margin:0 0 2mm; letter-spacing:.2px }}
    .kicker {{ color:{ACC}; font:700 8.5pt Mont,sans-serif; letter-spacing:2.5px; text-transform:uppercase }}
    .card {{ background:{CARD}; border:1px solid {LINE}; border-radius:12px; padding:4mm; margin-bottom:3.5mm }}
    .muted {{ color:{MUTED} }}
    .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:4mm }}
    .step {{ display:grid; grid-template-columns:{step_mm}mm 1fr; gap:4.5mm; align-items:start; position:relative; padding:{step_pad}; margin-bottom:{step_mb} }}
    .step svg {{ width:{step_mm}mm; height:{step_mm}mm; border-radius:6px; box-shadow:0 .8mm 2mm #0003 }}
    .num {{ position:absolute; top:-2.5mm; left:-2.5mm; width:8mm; height:8mm; border-radius:50%; background:{INK}; color:{SUN};
            font:900 10pt/8mm Mont,sans-serif; text-align:center }}
    .ann {{ display:inline-block; padding:0.4mm 2.6mm; border-radius:20px; font:800 9pt Mont,sans-serif; vertical-align:2px }}
    .eval {{ font-family:Consolas,monospace; color:{GOLD}; font-weight:700 }}
    .ebar {{ height:2mm; border-radius:1mm; background:#3a2a1c; overflow:hidden; margin:2mm 0 1.5mm; width:45mm }}
    .ebar i {{ display:block; height:100%; background:{SUN} }}
    table {{ width:100%; border-collapse:collapse; font-size:9.3pt }}
    td,th {{ padding:1.8mm 2mm; border-bottom:1px solid {LINE}; text-align:left; vertical-align:top }}
    tr:last-child td {{ border-bottom:0 }}
    th {{ color:{ACC}; font:700 7.8pt Mont,sans-serif; text-transform:uppercase; letter-spacing:1px }}
    .pgn {{ font-family:Consolas,monospace; font-size:9.5pt; line-height:1.6; white-space:pre-wrap; word-break:break-word }}
    .foot {{ position:absolute; bottom:6mm; left:14mm; right:14mm; font-size:7.5pt; color:{MUTED}; display:flex; justify-content:space-between }}
    ul {{ margin:1mm 0 0 4mm; padding:0 }} li {{ margin-bottom:1.2mm }}
    ul.check {{ list-style:none; margin-left:0 }}
    ul.check li::before {{ content:""; display:inline-block; width:3.4mm; height:3.4mm; border:1.5px solid {ACC}; border-radius:1mm; margin-right:2.5mm; vertical-align:-0.6mm }}
    .hero {{ margin:-20mm -14mm 6mm; padding:22mm 14mm 8mm; background:{SUN}; border-bottom:1.5mm solid {INK} }}
    .hero .muted, .hero .kicker {{ color:{INK} }}
    .hero .tags span {{ color:{INK}; border-color:{INK} }}
    .tags span {{ display:inline-block; margin:0 1.5mm 1.5mm 0; padding:.8mm 3mm; border:1px solid {ACC}66; border-radius:20px; font:700 8pt Mont,sans-serif; color:{ACC} }}
    .brand {{ position:absolute; top:10mm; right:14mm; font:900 10pt Mont,sans-serif; letter-spacing:3px; color:{INK} }}
    .brand b {{ color:{INK} }}
    """
    foot = lambda n: (f'<div class="hdr"><span><b>Prime Chess</b> · Weekly Workbook</span><span>{e(meta["title"])}</span></div>'
                      f'<div class="foot"><span>primechess.github.io · @prim.echess</span><span>{n} / 5</span></div>')
    pill = lambda ann: (f'<span class="ann" style="background:{tone_for(ann)}22;color:{tone_for(ann)}">{e(ann)}</span>'
                        if ann else "")
    ks = st[key]
    # page 1
    contents = "".join(f"<li>{e(x)}</li>" for x in [
        "How to study · annotation key · tactical anatomy", "Stockfish refutation: how to avoid the trap",
        f"{len(st)} annotated steps with engine checks", "Refutation table, pattern checklist, full PGN"])
    p1 = f"""<section class="page"><div class="hero"><div class="brand">PRIME <b>CHESS</b></div>
      <div class="kicker">Weekly Workbook · {e(meta['date'])}</div>
      <h1 style="margin-top:5mm">{e(meta['title'])}</h1>
      <div class="muted" style="font-size:12pt;margin-bottom:4mm">{e(meta['subtitle'])}</div>
      <div class="tags"><span>Stockfish depth {meta['depth']}</span><span>{len(st)} annotated steps</span><span>Printable · 5 pages</span></div></div>
      <div style="display:flex;justify-content:center;margin-bottom:8mm">{board_svg(ks['fen_after'], ks['move'], flipped, 420, tone_for(ks['ann']))}</div>
      <div class="grid2"><div class="card"><h3>Key moment</h3><div style="font-size:16pt;font-weight:800">{e(ks['label'])}</div>
        <div class="muted">Stockfish: <span class="eval">{e(ks['eval'])}</span></div></div>
        <div class="card"><h3>Inside</h3><ul>{contents}</ul></div></div><div class="foot"><span>primechess.github.io · @prim.echess</span><span>1 / 5</span></div></section>"""
    # page 2
    b = a["blunder"]
    ref_rows = "".join(f"<tr><td><b>{e(r['san'])}</b></td><td class='eval'>{e(r['eval'])}</td><td class='muted'>{e(r['line'])}</td></tr>"
                       for r in a["refutation"])
    p2 = f"""<section class="page"><h2>How to study this workbook</h2>
      <div class="card"><ol style="margin:0 0 0 5mm;padding:0"><li>Set up the board and play through the PGN once quickly.</li>
      <li>On each diagram, cover the text and guess the next move before reading.</li>
      <li>Check the engine line: the evaluation tells you who is really winning.</li>
      <li>Replay the trap from both sides until you can do it blindfolded.</li></ol></div>
      <div class="grid2"><div class="card"><h3>Move annotation key</h3><table>
        <tr><td>{pill('!!')}</td><td>Brilliant - best move, hard to find</td></tr><tr><td>{pill('!')}</td><td>Engine top choice</td></tr>
        <tr><td>{pill('?!')}</td><td>Dubious - loses 0.5–1.2 pawns</td></tr><tr><td>{pill('?')}</td><td>Mistake - loses 1.2–2.5 pawns</td></tr>
        <tr><td>{pill('??')}</td><td>Blunder - loses 2.5+ or allows mate</td></tr><tr><td>{pill('#')}</td><td>Checkmate</td></tr></table></div>
      <div class="card"><h3>Tactical anatomy</h3><p style="margin:0">{e(meta['anatomy'])}</p></div></div>
      <div class="card"><h3>3 practical tips</h3><ul>{''.join(f'<li>{e(t)}</li>' for t in meta['tips'])}</ul></div>
      <div class="card" style="border-color:{RED}55"><h3 style="color:{RED}">Stockfish refutation - how not to fall for it</h3>
        <p style="margin:0 0 2mm">The losing move was <b>{e(b['label'])}</b> (engine: <span class="eval">{e(b['eval'])}</span>). Stronger alternatives in that position:</p>
        <table><tr><th>Move</th><th>Eval</th><th>Main line</th></tr>{ref_rows}</table></div>{foot(2)}</section>"""
    # pages 3-4
    def wfrac(ev: str) -> float:
        if ev.startswith("#-") or ev == "0-1": return 0.02
        if ev.startswith("#") or ev == "1-0": return 0.98
        try: return max(0.02, min(0.98, 0.5 + float(ev) / 12))
        except ValueError: return 0.5

    def step_card(s):
        tip = meta["coach_tips"].get(s["idx"], "")
        alt = ", ".join(f"{m} ({v})" for m, v in s["alts"][:3])
        return f"""<div class="card step"><div class="num">{st.index(s) + 1}</div>{board_svg(s['fen_after'], s['move'], flipped, 300, tone_for(s['ann']))}
          <div><h3 style="font-size:13pt">{e(s['label'][:len(s['label']) - len(s['ann'])] if s['ann'] and s['ann'] != '#' and s['label'].endswith(s['ann']) else s['label'])} {pill(s['ann'])}</h3><p style="margin:0 0 2mm">{e(s['narration'])}</p>
          {f'<p style="margin:0 0 2mm"><b style="color:{ACC}">Coach tip:</b> {e(tip)}</p>' if tip else ''}
          <div class="ebar" title="white share"><i style="width:{wfrac(s['eval']) * 100:.0f}%"></i></div>
          <div class="muted" style="font-size:9pt"><b>Engine check:</b> eval after move <span class="eval">{e(s['eval'])}</span> · best was <b>{e(s['best'])}</b> · top: {e(alt)}</div></div></div>"""
    half = (len(st) + 1) // 2
    p3 = f'<section class="page"><h2>The line, step by step (1/2)</h2>{"".join(step_card(s) for s in st[:half])}{foot(3)}</section>'
    p4 = f'<section class="page"><h2>The line, step by step (2/2)</h2>{"".join(step_card(s) for s in st[half:])}{foot(4)}</section>'
    # page 5
    rows = "".join(f"<tr><td><b>{e(s['label'])}</b></td><td class='eval'>{e(s['eval'])}</td><td>{e(s['best'])}</td><td class='muted'>{e(', '.join(f'{m} {v}' for m, v in s['alts']))}</td></tr>"
                   for s in st)
    p5 = f"""<section class="page"><h2>Refutation table</h2><div class="card"><table>
      <tr><th>Move played</th><th>Eval after</th><th>Engine best</th><th>Top 3 (before move)</th></tr>{rows}</table></div>
      <div class="card"><h3>Pre-game pattern checklist</h3><ul class="check">{''.join(f'<li>{e(c)}</li>' for c in meta['checklist'])}</ul></div>
      <div class="card"><h3>Full PGN</h3><div class="pgn">{e(a['pgn'])}</div></div>
      <p class="muted" style="font-size:8pt">Evaluations by Stockfish (depth {meta['depth']}). Annotations computed from engine centipawn loss.</p>{foot(5)}</section>"""
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{p1}{p2}{p3}{p4}{p5}</body></html>"


def find_browser() -> str:
    for p in [os.environ.get("CHROME_PATH", ""), r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
              r"C:/Program Files/Google/Chrome/Application/chrome.exe", shutil.which("chromium") or "",
              shutil.which("google-chrome") or "", shutil.which("chromium-browser") or ""]:
        if p and Path(p).exists():
            return p
    sys.exit("No Chromium/Edge found for PDF export")


def html_to_pdf(html_path: Path, pdf_path: Path) -> None:
    pdf_path.unlink(missing_ok=True)
    subprocess.run([find_browser(), "--headless=new", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    if not pdf_path.exists() or pdf_path.stat().st_size < 10_000:
        sys.exit("PDF export failed")


# ----------------------------------------------------------------- 3. gumroad
def gumroad_upload(pdf: Path, filename: str) -> str:
    """Upload PDF to an existing Gumroad product and return its public URL.

    Needs GUMROAD_ACCESS_TOKEN and GUMROAD_PRODUCT_ID. The product must exist and the
    account must have a payout method (that part cannot be done via API).
    """
    token, pid = os.environ["GUMROAD_ACCESS_TOKEN"], os.environ["GUMROAD_PRODUCT_ID"]
    api = "https://api.gumroad.com/v2"

    def call(path, data=None, method="POST"):
        body = urllib.parse.urlencode(data or {}, doseq=True).encode()
        req = urllib.request.Request(f"{api}{path}?access_token={token}", data=body if method != "GET" else None,
                                     method=method)
        return json.load(urllib.request.urlopen(req, timeout=60))

    pre = call("/files/presign", {"filename": filename, "file_size": pdf.stat().st_size})
    part = pre["parts"][0]
    put = urllib.request.Request(part["presigned_url"], data=pdf.read_bytes(), method="PUT")
    etag = urllib.request.urlopen(put, timeout=300).headers["ETag"]
    done = call("/files/complete", {"upload_id": pre["upload_id"], "key": pre["key"],
                                    "parts[][part_number]": 1, "parts[][etag]": etag})
    # files[] replaces the whole list -> product always holds just this week's PDF
    prod = call(f"/products/{pid}", {"files[][url]": done["file_url"], "files[][name]": filename}, method="PUT")
    return prod["product"]["short_url"]


# ----------------------------------------------------------------- 4. packs.json
def rotate_packs(pack: dict, today: str) -> list[str]:
    path = SITE / "public" / "data" / "packs.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    packs = [p for p in data["packs"] if p["id"] != pack["id"]]
    packs.insert(0, pack)
    removed = [p["id"] for p in packs[3:]]
    data["packs"] = packs[:3]
    data["updatedAt"] = today
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return removed


# ----------------------------------------------------------------- main
def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--meta", help="JSON with title/subtitle/anatomy/tips/checklist/coach_tips/category/level")
    ap.add_argument("--depth", type=int, default=18)
    ap.add_argument("--upload", action="store_true", help="upload to Gumroad and set buyUrl")
    ap.add_argument("--no-site", action="store_true", help="do not touch packs.json")
    args = ap.parse_args()

    ep = json.loads(Path(args.episode).read_text(encoding="utf-8"))
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8")) if args.meta else {}
    brill = {i for i, s in enumerate(ep["steps"]) if s.get("badge") in ("!!", "BRILLIANT")}
    print(f"[1/4] Stockfish depth {args.depth} …")
    a = analyse_episode(ep, args.depth, brill)
    for s in a["steps"]:
        flag = "" if s["video_badge"] is None else f"  (video: {s['video_badge']})"
        print(f"   {s['label']:<18} eval {s['eval']:>6}  loss {s['loss_cp']:>5}cp  best {s['best']}{flag}")

    today = dt.date.today().isoformat()
    title = meta.get("title") or re.sub(r"^What If .*?\((.*)\)$", r"\1", ep["title"])
    slug = meta.get("id") or slugify(title)
    hero_white = ep.get("hero_side") != "black"
    hero_steps = [s for s in a["steps"] if (s["label"].split(" ")[0].endswith("...")) != hero_white]
    key_step = next((s for s in hero_steps if s["ann"] == "!!"), None) or \
        next((s for s in reversed(hero_steps) if s["ann"] != "#"), a["steps"][-1])
    meta_full = {
        "title": title, "subtitle": meta.get("subtitle", ep["title"]), "date": today, "depth": args.depth,
        "key_step": a["steps"].index(key_step),
        "anatomy": meta.get("anatomy", "[anatomy text]"), "tips": meta.get("tips", ["[tip]"] * 3),
        "checklist": meta.get("checklist", ["[check]"] * 4),
        "coach_tips": {int(k): v for k, v in meta.get("coach_tips", {}).items()},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    html_path, pdf_path = OUT / f"{slug}.html", OUT / f"{slug}.pdf"
    print("[2/4] HTML → PDF …")
    html_path.write_text(build_html(ep, a, meta_full), encoding="utf-8")
    if os.environ.get("SKIP_PDF"):
        print("   SKIP_PDF set - HTML only:", html_path)
        return
    html_to_pdf(html_path, pdf_path)
    print(f"   {pdf_path}  ({pdf_path.stat().st_size // 1024} kB)")

    buy = ""
    if args.upload:
        print("[3/4] Gumroad upload …")
        buy = gumroad_upload(pdf_path, f"primechess-{slug}.pdf")
        print("   buyUrl", buy)
    else:
        print("[3/4] Gumroad skipped (no --upload)")

    if args.no_site:
        print("[4/4] packs.json skipped")
        return
    mv = chess.Move.from_uci(key_step["move"])
    to = chess.square_name(mv.to_square)
    annot = {"!!": "brilliant", "!": "best", "#": "checkmate", "??": "blunder"}.get(key_step["ann"], "best")
    pack = {
        "id": slug, "title": title, "subtitle": meta_full["subtitle"], "category": meta.get("category", "traps"),
        "priceUsd": 3, "pages": 5, "linesCount": 1 + len(a["refutation"]), "level": meta.get("level", ""),
        "status": "available" if buy else "coming_soon", "updatedAt": today,
        "fen": chess.Board(key_step["fen_after"]).board_fen(), "flipped": not hero_white,
        "highlightSquares": [to], "arrow": {"from": chess.square_name(mv.from_square), "to": to, "tone": "accent"},
        "badge": {"square": to, "annotation": annot}, "keyMove": key_step["label"],
        "keyTakeaway": meta.get("keyTakeaway", ""), "includes": meta.get("includes", []),
        "buyUrl": buy, "pdfPath": "", "sourceShortTitle": ep["title"],
    }
    removed = rotate_packs(pack, today)
    print(f"[4/4] packs.json: added {slug}, removed {removed}")


if __name__ == "__main__":
    main()
