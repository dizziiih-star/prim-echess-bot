"""Knihovna na stavbu šachových PDF (diagramy + komentované partie).

Používá reportlab + SVG figurky z assets/pieces/mpchess a fonty Montserrat.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import chess
import resvg_py
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

BASE_DIR = Path(__file__).parent
ASSETS = BASE_DIR / "assets"
FONT_DIR = ASSETS / "fonts"
PIECES_DIR = ASSETS / "pieces" / "mpchess"

FONTS = {
    "black": FONT_DIR / "Montserrat-Black.ttf",
    "bold": FONT_DIR / "Montserrat-Bold.ttf",
    "semi": FONT_DIR / "Montserrat-SemiBold.ttf",
}

_registered = False


def register_fonts() -> None:
    global _registered
    if _registered:
        return
    pdfmetrics.registerFont(TTFont("MontBlack", str(FONTS["black"])))
    pdfmetrics.registerFont(TTFont("MontBold", str(FONTS["bold"])))
    pdfmetrics.registerFont(TTFont("MontSemi", str(FONTS["semi"])))
    _registered = True


# --- Barvy (ladí s videem) -------------------------------------------------
BG = HexColor("#0d0f16")
PANEL = HexColor("#161a24")
INK = HexColor("#f2f5fa")
MUTED = HexColor("#98a2b3")
ACCENT = HexColor("#2eeee0")
GOLD = HexColor("#ffd24b")
RED = HexColor("#ff5e5e")

LIGHT_SQ = "#edf0f5"
DARK_SQ = "#62829a"
HL_FROM = "#f6ec8e"
HL_TO = "#f8e460"

SYMBOL_TO_FILE = {
    "P": "wP", "N": "wN", "B": "wB", "R": "wR", "Q": "wQ", "K": "wK",
    "p": "bP", "n": "bN", "b": "bB", "r": "bR", "q": "bQ", "k": "bK",
}

_piece_cache: dict[str, ImageReader] = {}


def piece_image(symbol: str, px: int = 96) -> ImageReader:
    key = f"{symbol}_{px}"
    if key in _piece_cache:
        return _piece_cache[key]
    svg = (PIECES_DIR / f"{SYMBOL_TO_FILE[symbol]}.svg").read_text(encoding="utf-8")
    svg = re.sub(r'width="[^"]*"', f'width="{px}"', svg, count=1)
    svg = re.sub(r'height="[^"]*"', f'height="{px}"', svg, count=1)
    png = resvg_py.svg_to_bytes(svg_string=svg, width=px, height=px)
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    _piece_cache[key] = ImageReader(im)
    return _piece_cache[key]


def draw_board(
    c: canvas.Canvas,
    board: chess.Board,
    x: float,
    y: float,
    size: float,
    *,
    flip: bool = False,
    last_move: chess.Move | None = None,
    highlight_sq: str | None = None,
) -> None:
    """Nakreslí šachovnici s figurkami. (x, y) je levý dolní roh, size strana."""
    sq = size / 8.0
    c.saveState()

    def sq_xy(square: int) -> tuple[float, float]:
        f = chess.square_file(square)
        r = chess.square_rank(square)
        col, row = (7 - f, r) if flip else (f, 7 - r)
        return x + col * sq, y + (7 - row) * sq

    # políčka
    for square in chess.SQUARES:
        f = chess.square_file(square)
        r = chess.square_rank(square)
        col, row = (7 - f, r) if flip else (f, 7 - r)
        is_light = (row + col) % 2 == 0
        px = x + col * sq
        py = y + (7 - row) * sq
        fill = LIGHT_SQ if is_light else DARK_SQ
        if last_move and square in (last_move.from_square, last_move.to_square):
            fill = HL_TO if square == last_move.to_square else HL_FROM
        c.setFillColor(HexColor(fill))
        c.rect(px, py, sq + 0.4, sq + 0.4, stroke=0, fill=1)

    if highlight_sq:
        try:
            sqi = chess.parse_square(highlight_sq)
            px, py = sq_xy(sqi)
            c.setStrokeColor(GOLD)
            c.setLineWidth(2.2)
            c.rect(px + 1.5, py + 1.5, sq - 3, sq - 3, stroke=1, fill=0)
        except Exception:
            pass

    # souřadnice
    c.setFillColor(HexColor("#0d0f16"))
    c.setFont("MontBold", max(5.5, sq * 0.16))
    for i in range(8):
        file_idx = (7 - i) if flip else i
        c.drawString(x + i * sq + 2, y + 2, "abcdefgh"[file_idx])
        rank_idx = i if flip else (7 - i)
        c.drawString(x + size - sq * 0.32, y + (7 - i) * sq + 2, str(rank_idx + 1))

    # figurky
    for square in chess.SQUARES:
        piece = board.piece_at(square)
        if not piece:
            continue
        px, py = sq_xy(square)
        img = piece_image(piece.symbol(), px=96)
        pad = sq * 0.06
        c.drawImage(img, px + pad, py + pad, sq - 2 * pad, sq - 2 * pad, mask="auto")

    c.restoreState()


def render_board_png(board: chess.Board, out_png: Path, *, size_px: int = 720, flip: bool = False,
                     last_move: chess.Move | None = None, highlight_sq: str | None = None) -> Path:
    """Vykreslí šachovnici do PNG (pro vložení do dokumentu)."""
    from PIL import Image, ImageDraw

    sq = size_px // 8
    im = Image.new("RGB", (size_px, size_px), "#0d0f16")
    d = ImageDraw.Draw(im)

    def xy(square: int) -> tuple[int, int]:
        f = chess.square_file(square)
        r = chess.square_rank(square)
        col, row = (7 - f, r) if flip else (f, 7 - r)
        return col * sq, row * sq

    for square in chess.SQUARES:
        f = chess.square_file(square)
        r = chess.square_rank(square)
        col, row = (7 - f, r) if flip else (f, 7 - r)
        is_light = (row + col) % 2 == 0
        fill = LIGHT_SQ if is_light else DARK_SQ
        if last_move and square in (last_move.from_square, last_move.to_square):
            fill = HL_TO if square == last_move.to_square else HL_FROM
        d.rectangle([col * sq, row * sq, (col + 1) * sq, (row + 1) * sq], fill=fill)

    for square in chess.SQUARES:
        piece = board.piece_at(square)
        if not piece:
            continue
        px, py = xy(square)
        svg = (PIECES_DIR / f"{SYMBOL_TO_FILE[piece.symbol()]}.svg").read_text(encoding="utf-8")
        svg = re.sub(r'width="[^"]*"', f'width="{sq}"', svg, count=1)
        svg = re.sub(r'height="[^"]*"', f'height="{sq}"', svg, count=1)
        png = resvg_py.svg_to_bytes(svg_string=svg, width=sq, height=sq)
        pimg = Image.open(io.BytesIO(png)).convert("RGBA")
        pad = int(sq * 0.06)
        im.paste(pimg.resize((sq - 2 * pad, sq - 2 * pad)), (px + pad, py + pad), pimg.resize((sq - 2 * pad, sq - 2 * pad)))

    if highlight_sq:
        try:
            sqi = chess.parse_square(highlight_sq)
            px, py = xy(sqi)
            d.rectangle([px + 3, py + 3, px + sq - 3, py + sq - 3], outline="#ffd24b", width=max(3, sq // 24))
        except Exception:
            pass

    out_png.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_png)
    return out_png


def san_moves(board_before: chess.Board, uci: str) -> tuple[str, chess.Move]:
    """Vrátí (SAN, tah) pro UCI řetěz. Podporuje i SAN vstup (když už je to SAN)."""
    uci = uci.strip()
    mv = None
    try:
        mv = board_before.parse_san(uci)
    except Exception:
        mv = None
    if mv is None:
        mv = chess.Move.from_uci(uci)
    return board_before.san(mv), mv


def build_pgn(ep: dict, white: str = "White", black: str = "Black") -> str:
    """Sestaví PGN z epizody (fast_chain + uci)."""
    board = chess.Board(ep.get("initial_fen") or chess.STARTING_FEN)
    san_list: list[str] = []
    for st in ep.get("steps", []):
        for tok in st.get("fast_chain") or []:
            try:
                san, mv = san_moves(board, tok)
            except Exception:
                continue
            san_list.append(san)
            board.push(mv)
        if st.get("uci"):
            try:
                san, mv = san_moves(board, st["uci"])
            except Exception:
                continue
            san_list.append(san)
            board.push(mv)

    moves_out: list[str] = []
    move_no = 1
    i = 0
    # PGN: číslování podle toho, kdo táhne první
    if board.turn == chess.WHITE:
        first_white = True
    else:
        first_white = False
    # zjistíme počáteční stranu na tahu z FEN
    init_board = chess.Board(ep.get("initial_fen") or chess.STARTING_FEN)
    white_starts = init_board.turn == chess.WHITE
    while i < len(san_list):
        if white_starts:
            if i + 1 < len(san_list):
                moves_out.append(f"{move_no}. {san_list[i]} {san_list[i+1]}")
                i += 2
            else:
                moves_out.append(f"{move_no}. {san_list[i]}")
                i += 1
        else:
            if i == 0:
                moves_out.append(f"{move_no}... {san_list[i]}")
                i += 1
            else:
                moves_out.append(f"{move_no}. {san_list[i]}")
                i += 1
        move_no += 1

    headers = [
        '[Event "Prime Chess — study"]',
        f'[Site "Prime Chess (@prim.echess)"]',
        f'[Date "????.??.??"]',
        f'[White "{white}"]',
        f'[Black "{black}"]',
        '[Result "*"]',
    ]
    if ep.get("initial_fen"):
        headers.append(f'[SetUp "1"]')
        headers.append(f'[FEN "{ep["initial_fen"]}"]')
    body = " ".join(moves_out) + " *"
    return "\n".join(headers) + "\n\n" + body + "\n"


def episode_moves(ep: dict) -> list[dict]:
    """Vrátí seznam kroků s výslednou pozicí (FEN), SAN tahem a popisem.

    Každá položka: {"index", "board_before", "board_after", "move", "san", "narration",
                    "label", "badge", "chain_san"}
    """
    board = chess.Board(ep.get("initial_fen") or chess.STARTING_FEN)
    out: list[dict] = []
    for i, st in enumerate(ep.get("steps", [])):
        before = board.copy()
        chain: list[str] = []
        last_mv: chess.Move | None = None
        for tok in st.get("fast_chain") or []:
            try:
                san, mv = san_moves(board, tok)
            except Exception:
                continue
            chain.append(san)
            board.push(mv)
            last_mv = mv
        if st.get("uci"):
            try:
                san, mv = san_moves(board, st["uci"])
            except Exception:
                mv = None
            if mv:
                chain.append(san)
                board.push(mv)
                last_mv = mv
        out.append({
            "index": i,
            "board_before": before,
            "board_after": board.copy(),
            "move": last_mv,
            "san": chain[-1] if chain else None,
            "chain_san": chain,
            "narration": st.get("narration", ""),
            "label": st.get("label"),
            "badge": st.get("badge"),
        })
    return out
