import asyncio
import hashlib
import io
import json
import math
import os
import subprocess
import re
import wave
from pathlib import Path

import chess
import edge_tts
import numpy as np
import resvg_py
from moviepy import AudioFileClip, CompositeAudioClip, ImageSequenceClip
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from generate_episode import AVAILABLE_PLAYERS, sanitize_ascii_label

BASE_DIR = Path(__file__).parent
ASSETS_DIR = BASE_DIR / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
PIECES_DIR = ASSETS_DIR / "pieces" / "mpchess"
AVATARS_DIR = ASSETS_DIR / "avatars"
OUTPUT_DIR = BASE_DIR / "output"
TEMP_DIR = OUTPUT_DIR / "temp_cache"
OUTPUT_DIR.mkdir(exist_ok=True)
TEMP_DIR.mkdir(exist_ok=True)

WIDTH, HEIGHT = 1080, 1920
FPS = 60

INTERNAL_BOARD_PX = 1280
DISPLAY_BOARD_PX = 824  # Safe-zone compliant (< x=955 Instagram right icon rail)

BG_TOP = (13, 15, 22)
BG_BOTTOM = (8, 9, 14)
LIGHT_SQ = (237, 240, 245)
DARK_SQ = (98, 130, 154)
HL_FROM_LIGHT = (246, 236, 142)
HL_FROM_DARK = (182, 192, 108)
HL_TO_LIGHT = (248, 228, 96)
HL_TO_DARK = (196, 202, 84)

BADGE_STYLES = {
    "!!": {"bg": (24, 178, 170), "text": "!!", "ring": (46, 238, 226)},
    "!":  {"bg": (76, 138, 196), "text": "!",  "ring": (120, 185, 245)},
    "?!": {"bg": (228, 156, 42), "text": "?!", "ring": (250, 190, 75)},
    "??": {"bg": (222, 54, 50),  "text": "??", "ring": (255, 96, 90)},
    "#":  {"bg": (238, 172, 24), "text": "#",  "ring": (255, 218, 80)},
}


def load_font(size: int, weight: str = "black") -> ImageFont.FreeTypeFont:
    if weight == "black":
        candidates = [
            str(FONTS_DIR / "Montserrat-Black.ttf"),
            r"C:\Windows\Fonts\seguibl.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    elif weight == "bold":
        candidates = [
            str(FONTS_DIR / "Montserrat-Bold.ttf"),
            r"C:\Windows\Fonts\segoeuib.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    else:
        candidates = [
            str(FONTS_DIR / "Montserrat-SemiBold.ttf"),
            r"C:\Windows\Fonts\bahnschrift.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, max(10, int(size)))
    return ImageFont.load_default()


def make_base_bg() -> Image.Image:
    y = np.linspace(0, 1, HEIGHT)[:, None]
    x = np.linspace(-1, 1, WIDTH)[None, :]
    radial = np.clip(1.0 - 0.32 * (x**2 + ((y - 0.48) * 1.35) ** 2), 0.58, 1.0)
    arr = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    for c in range(3):
        grad = BG_TOP[c] * (1 - y) + BG_BOTTOM[c] * y
        arr[:, :, c] = np.clip(grad * radial + 5 * (1 - y), 0, 255).astype(np.uint8)
    return Image.fromarray(arr)


BASE_BG = make_base_bg()


def make_ambient_glow(color: tuple[int, int, int], strength: float = 0.24) -> Image.Image:
    gw, gh = WIDTH // 4, HEIGHT // 4
    y = np.linspace(-1, 1, gh)[:, None]
    x = np.linspace(-1, 1, gw)[None, :]
    dist2 = (x / 0.72) ** 2 + ((y - 0.02) / 0.42) ** 2
    alpha = np.clip(np.exp(-dist2 * 1.65) * 255 * strength, 0, 255).astype(np.uint8)
    rgba = np.zeros((gh, gw, 4), dtype=np.uint8)
    rgba[:, :, 0], rgba[:, :, 1], rgba[:, :, 2], rgba[:, :, 3] = color[0], color[1], color[2], alpha
    return Image.fromarray(rgba).resize((WIDTH, HEIGHT), resample=Image.Resampling.BILINEAR)


GLOW_CACHE = {
    "neutral": make_ambient_glow((75, 110, 155), 0.16),
    "!!": make_ambient_glow((26, 220, 208), 0.34),
    "!": make_ambient_glow((76, 155, 235), 0.24),
    "?!": make_ambient_glow((235, 160, 45), 0.24),
    "??": make_ambient_glow((235, 55, 55), 0.34),
    "#": make_ambient_glow((250, 190, 40), 0.38),
}


def prepare_circular_avatar(img_path: Path, size: int) -> Image.Image:
    im = Image.open(img_path).convert("RGBA")
    w, h = im.size
    s = min(w, h)
    im = im.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2))
    im = im.resize((size, size), resample=Image.Resampling.LANCZOS)
    mask = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size * 2 - 1, size * 2 - 1], fill=255)
    mask = mask.resize((size, size), resample=Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    return out


def load_piece_sprites(px_size: int) -> dict[str, Image.Image]:
    sprites: dict[str, Image.Image] = {}
    mapping = {
        "P": "wP", "N": "wN", "B": "wB", "R": "wR", "Q": "wQ", "K": "wK",
        "p": "bP", "n": "bN", "b": "bB", "r": "bR", "q": "bQ", "k": "bK",
    }
    for sym, fname in mapping.items():
        svg = (PIECES_DIR / f"{fname}.svg").read_text(encoding="utf-8")
        svg = re.sub(r'width="[^"]*"', f'width="{px_size}"', svg, count=1)
        svg = re.sub(r'height="[^"]*"', f'height="{px_size}"', svg, count=1)
        png_bytes = resvg_py.svg_to_bytes(svg_string=svg, width=px_size, height=px_size)
        piece_img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")

        canvas = Image.new("RGBA", (px_size, px_size), (0, 0, 0, 0))
        alpha = piece_img.split()[3]
        shadow = Image.new("RGBA", (px_size, px_size), (0, 0, 0, 110))
        shadow.putalpha(alpha.point(lambda a: int(a * 0.42)))
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=max(3, px_size // 36)))
        canvas.alpha_composite(shadow, (0, max(4, px_size // 26)))
        canvas.alpha_composite(piece_img, (0, 0))
        sprites[sym] = canvas
    return sprites


def ease_out_cubic(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return 1.0 - (1.0 - t) ** 3


def ease_in_out_cubic(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


def ease_out_back(t: float, overshoot: float = 1.70158) -> float:
    t = min(1.0, max(0.0, t))
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + overshoot * ((t - 1.0) ** 2)


def sq_xy(sq: int, sq_size: int, flip: bool = False) -> tuple[float, float]:
    f = chess.square_file(sq)
    r = chess.square_rank(sq)
    if flip:
        col, row = 7 - f, r
    else:
        col, row = f, 7 - r
    return col * sq_size + sq_size / 2.0, row * sq_size + sq_size / 2.0


def draw_tactical_arrow(
    draw: ImageDraw.ImageDraw,
    p_start: tuple[float, float],
    p_end: tuple[float, float],
    color: tuple[int, int, int, int],
    scale: float = 1.0,
    progress: float = 1.0,
):
    if progress <= 0.05:
        return
    x1, y1 = p_start
    x2_full, y2_full = p_end
    p = ease_out_cubic(min(1.0, progress))
    x2 = x1 + (x2_full - x1) * p
    y2 = y1 + (y2_full - y1) * p
    dx, dy = x2 - x1, y2 - y1
    if math.hypot(dx, dy) < 16 * scale:
        return
    ang = math.atan2(dy, dx)
    x1 += 22 * scale * math.cos(ang)
    y1 += 22 * scale * math.sin(ang)
    head_len = 42 * scale
    head_w = 30 * scale
    shaft_w = max(4, int(17 * scale))

    sx2 = x2 - head_len * 0.72 * math.cos(ang)
    sy2 = y2 - head_len * 0.72 * math.sin(ang)
    draw.line([(x1, y1), (sx2, sy2)], fill=color, width=shaft_w)
    left = (x2 - head_len * math.cos(ang) + head_w * math.sin(ang), y2 - head_len * math.sin(ang) - head_w * math.cos(ang))
    right = (x2 - head_len * math.cos(ang) - head_w * math.sin(ang), y2 - head_len * math.sin(ang) + head_w * math.cos(ang))
    draw.polygon([(x2, y2), left, right], fill=color)


def render_supersampled_board(
    board_before: chess.Board,
    move: chess.Move | None,
    t_move: float,
    sprites: dict[str, Image.Image],
    flip: bool = False,
    badge: str | None = None,
    badge_progress: float = 0.0,
    arrows: list | None = None,
    in_check_sq: int | None = None,
) -> Image.Image:
    B = INTERNAL_BOARD_PX
    sq_size = B // 8
    scale = sq_size / 110.0

    board_img = Image.new("RGBA", (B, B), (0, 0, 0, 255))
    bdraw = ImageDraw.Draw(board_img)
    coord_font = load_font(int(sq_size * 0.16), weight="bold")

    for row in range(8):
        for col in range(8):
            file_idx = (7 - col) if flip else col
            rank_idx = row if flip else (7 - row)
            sq = chess.square(file_idx, rank_idx)
            is_light = (row + col) % 2 == 0
            if move and sq == move.from_square:
                c_fill = HL_FROM_LIGHT if is_light else HL_FROM_DARK
            elif move and sq == move.to_square:
                c_fill = HL_TO_LIGHT if is_light else HL_TO_DARK
            else:
                c_fill = LIGHT_SQ if is_light else DARK_SQ

            x0, y0 = col * sq_size, row * sq_size
            bdraw.rectangle([x0, y0, x0 + sq_size, y0 + sq_size], fill=c_fill)

            if badge in ("!!", "#") and move and sq == move.to_square and badge_progress > 0:
                pulse_a = int(95 * (0.55 + 0.45 * math.sin(badge_progress * 8.0)))
                gcol = BADGE_STYLES[badge]["ring"]
                bdraw.rectangle([x0, y0, x0 + sq_size, y0 + sq_size], fill=(*gcol, pulse_a))
                bdraw.rectangle([x0 + 3, y0 + 3, x0 + sq_size - 3, y0 + sq_size - 3], outline=(255, 255, 255, 180), width=5)

            if in_check_sq is not None and sq == in_check_sq:
                bdraw.rectangle([x0, y0, x0 + sq_size, y0 + sq_size], fill=(228, 50, 50, 210))
                bdraw.rectangle([x0 + 3, y0 + 3, x0 + sq_size - 3, y0 + sq_size - 3], outline=(255, 140, 140, 210), width=5)

            c_col = DARK_SQ if is_light else LIGHT_SQ
            if col == 0:
                bdraw.text((x0 + 10, y0 + 8), str(rank_idx + 1), font=coord_font, fill=c_col)
            if row == 7:
                bdraw.text((x0 + sq_size - 22, y0 + sq_size - 32), "abcdefgh"[file_idx], font=coord_font, fill=c_col)

    if arrows:
        arr_layer = Image.new("RGBA", (B, B), (0, 0, 0, 0))
        adraw = ImageDraw.Draw(arr_layer)
        arr_prog = min(1.0, max(0.0, badge_progress * 2.4)) if badge else 1.0
        for s_uci, e_uci, acol in arrows:
            draw_tactical_arrow(
                adraw,
                sq_xy(chess.parse_square(s_uci), sq_size, flip=flip),
                sq_xy(chess.parse_square(e_uci), sq_size, flip=flip),
                tuple(acol),
                scale=scale,
                progress=arr_prog,
            )
        board_img.alpha_composite(arr_layer)

    moving_piece = board_before.piece_at(move.from_square) if move else None
    eased_m = ease_out_cubic(t_move)

    for sq in chess.SQUARES:
        if move and sq == move.from_square:
            continue
        if move and sq == move.to_square and eased_m > 0.78:
            continue
        p = board_before.piece_at(sq)
        if p:
            sp = sprites[p.symbol()]
            cx, cy = sq_xy(sq, sq_size, flip=flip)
            if move and sq == move.to_square and eased_m > 0.50:
                fade = max(0.0, 1.0 - (eased_m - 0.50) / 0.28)
                sp_f = sp.copy()
                sp_f.putalpha(sp_f.split()[3].point(lambda v: int(v * fade)))
                board_img.alpha_composite(sp_f, (int(cx - sp.width / 2), int(cy - sp.height / 2)))
            else:
                board_img.alpha_composite(sp, (int(cx - sp.width / 2), int(cy - sp.height / 2)))

    if move and moving_piece:
        sx, sy = sq_xy(move.from_square, sq_size, flip=flip)
        ex, ey = sq_xy(move.to_square, sq_size, flip=flip)
        cx = sx + (ex - sx) * eased_m
        lift = math.sin(eased_m * math.pi)
        cy = sy + (ey - sy) * eased_m - lift * (sq_size * 0.12)
        sp = sprites[moving_piece.symbol()]
        if lift > 0.05:
            ns = int(sp.width * (1.0 + 0.08 * lift))
            sp = sp.resize((ns, ns), resample=Image.Resampling.BILINEAR)
        board_img.alpha_composite(sp, (int(cx - sp.width / 2), int(cy - sp.height / 2)))

    if badge and badge in BADGE_STYLES and move and badge_progress > 0.0:
        st = BADGE_STYLES[badge]
        tx, ty = sq_xy(move.to_square, sq_size, flip=flip)
        bx = min(B - sq_size * 0.34, tx + sq_size * 0.34)
        by = max(sq_size * 0.34, ty - sq_size * 0.34)

        fx_layer = Image.new("RGBA", (B, B), (0, 0, 0, 0))
        fdraw = ImageDraw.Draw(fx_layer)

        if badge_progress < 0.95:
            rp = badge_progress / 0.95
            r_rad = int(sq_size * (0.22 + 0.55 * ease_out_cubic(rp)))
            r_alpha = int(225 * (1.0 - rp))
            fdraw.ellipse([bx - r_rad, by - r_rad, bx + r_rad, by + r_rad], outline=(*st["ring"], r_alpha), width=int(6 * scale))
            if badge in ("!!", "#"):
                for k in range(8):
                    ang = k * (math.pi / 4.0) + 0.25
                    d0 = sq_size * (0.24 + 0.38 * ease_out_cubic(rp))
                    d1 = d0 + sq_size * 0.13 * (1.0 - rp)
                    fdraw.line(
                        [(bx + d0 * math.cos(ang), by + d0 * math.sin(ang)), (bx + d1 * math.cos(ang), by + d1 * math.sin(ang))],
                        fill=(255, 255, 255, r_alpha),
                        width=int(5 * scale),
                    )

        pop_s = ease_out_back(min(1.0, badge_progress * 2.5), overshoot=2.1)
        rad = max(8, int(sq_size * 0.27 * pop_s))
        fdraw.ellipse([bx - rad, by - rad + 6, bx + rad, by + rad + 6], fill=(0, 0, 0, 135))
        fdraw.ellipse([bx - rad, by - rad, bx + rad, by + rad], fill=(*st["bg"], 255), outline=(255, 255, 255, 250), width=max(3, int(5 * scale * pop_s)))
        bfont = load_font(int(rad * 1.05), weight="black")
        fdraw.text((bx, by - 1), st["text"], font=bfont, fill=(255, 255, 255, 255), anchor="mm")
        board_img.alpha_composite(fx_layer)

    return board_img


def crop_and_frame_board(hi_board: Image.Image, zoom: float, cam_fx: float, cam_fy: float) -> Image.Image:
    B = INTERNAL_BOARD_PX
    D = DISPLAY_BOARD_PX
    if zoom <= 1.003:
        resized = hi_board.resize((D, D), resample=Image.Resampling.BILINEAR)
    else:
        crop_s = B / zoom
        bias = min(1.0, (zoom - 1.0) * 1.65)
        cx = (B * 0.5) + (cam_fx * B - B * 0.5) * bias
        cy = (B * 0.5) + (cam_fy * B - B * 0.5) * bias
        x0 = max(0.0, min(B - crop_s, cx - crop_s * 0.5))
        y0 = max(0.0, min(B - crop_s, cy - crop_s * 0.5))
        cropped = hi_board.crop((int(x0), int(y0), int(x0 + crop_s), int(y0 + crop_s)))
        resized = cropped.resize((D, D), resample=Image.Resampling.BICUBIC)

    mask = Image.new("L", (D, D), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, D - 1, D - 1], radius=24, fill=255)
    out = Image.new("RGBA", (D, D), (0, 0, 0, 0))
    out.paste(resized, (0, 0), mask)
    ImageDraw.Draw(out).rounded_rectangle([0, 0, D - 1, D - 1], radius=24, outline=(255, 255, 255, 42), width=2)
    return out


def draw_player_bar(
    canvas: Image.Image,
    x: int,
    y: int,
    w: int,
    avatar: Image.Image,
    name: str,
    tag_text: str,
    tag_color: tuple[int, int, int],
    subtitle: str,
    ring_color: tuple[int, int, int],
    is_active: bool,
    material_text: str = "",
):
    h = 80
    layer = Image.new("RGBA", (w + 4, h + 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    bg_alpha = 215 if is_active else 165
    border_col = (*ring_color, 135) if is_active else (255, 255, 255, 30)
    draw.rounded_rectangle([2, 2, w + 2, h + 2], radius=20, fill=(22, 26, 36, bg_alpha), outline=border_col, width=2)

    av_s = avatar.width
    ax, ay = 14, 2 + (h - av_s) // 2
    if is_active:
        draw.ellipse([ax - 4, ay - 4, ax + av_s + 4, ay + av_s + 4], outline=(*ring_color, 235), width=3)
    else:
        draw.ellipse([ax - 2, ay - 2, ax + av_s + 2, ay + av_s + 2], outline=(255, 255, 255, 60), width=2)
    layer.alpha_composite(avatar, (ax, ay))

    tx = ax + av_s + 16
    name_font = load_font(25, weight="bold")
    tag_font = load_font(16, weight="bold")
    sub_font = load_font(19, weight="regular")

    draw.text((tx, 27), name, font=name_font, fill=(245, 247, 252, 255), anchor="lm")
    nw = draw.textlength(name, font=name_font)

    px0 = int(tx + nw + 12)
    tw = int(draw.textlength(tag_text, font=tag_font)) + 20
    draw.rounded_rectangle([px0, 14, px0 + tw, 40], radius=10, fill=(*tag_color, 45), outline=(*tag_color, 165), width=1)
    draw.text((px0 + tw // 2, 27), tag_text, font=tag_font, fill=(*tag_color, 255), anchor="mm")
    draw.text((tx, 58), subtitle, font=sub_font, fill=(148, 160, 184, 235), anchor="lm")

    if material_text:
        m_font = load_font(20, weight="bold")
        mw = int(draw.textlength(material_text, font=m_font)) + 26
        mx1 = w - 14
        mx0 = mx1 - mw
        draw.rounded_rectangle([mx0, 24, mx1, 60], radius=12, fill=(38, 44, 58, 230), outline=(255, 255, 255, 40), width=1)
        draw.text(((mx0 + mx1) // 2, 42), material_text, font=m_font, fill=(230, 236, 245, 245), anchor="mm")

    canvas.alpha_composite(layer, (x - 2, y - 2))


def draw_eval_bar(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, white_frac: float, eval_label: str, flip: bool = False):
    top_col = (242, 245, 250, 255) if flip else (34, 38, 48, 255)
    bot_col = (34, 38, 48, 255) if flip else (242, 245, 250, 255)
    draw.rounded_rectangle([x, y, x + w, y + h], radius=12, fill=top_col, outline=(255, 255, 255, 32), width=1)
    bot_frac = (1.0 - white_frac) if flip else white_frac
    bf = min(0.965, max(0.035, bot_frac))
    bh = int(h * bf)
    if bh > 22:
        draw.rounded_rectangle([x + 1, y + h - bh, x + w - 1, y + h - 1], radius=11, fill=bot_col)

    efont = load_font(14, weight="bold")
    if bf >= 0.5:
        txt_col = (242, 244, 248, 255) if flip else (20, 24, 32, 255)
        draw.text((x + w // 2, y + h - 18), eval_label, font=efont, fill=txt_col, anchor="mm")
    else:
        txt_col = (20, 24, 32, 255) if flip else (242, 244, 248, 255)
        draw.text((x + w // 2, y + 18), eval_label, font=efont, fill=txt_col, anchor="mm")


def draw_karaoke_caption(canvas: Image.Image, chunk: dict, t_local: float, accent_color: tuple[int, int, int], center_y: int):
    tokens_info = chunk.get("tokens", [])
    if not tokens_info:
        return
    pop_t = max(0.0, t_local - chunk["start"])
    base_scale = 0.90 + 0.10 * ease_out_back(min(1.0, pop_t * 4.2))
    font_size = int(58 * base_scale)
    font = load_font(font_size, weight="black")
    active_font = load_font(int(font_size * 1.07), weight="black")

    band_h = 240
    band_y0 = max(0, center_y - band_h // 2)
    overlay = Image.new("RGBA", (WIDTH, band_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    space_w = draw.textlength(" ", font=font)

    active_word_idx = 0
    for wi, tk in enumerate(tokens_info):
        if t_local >= tk["offset"] - 0.03:
            active_word_idx = wi

    total_w = sum(draw.textlength(tk["disp"], font=font) for tk in tokens_info) + space_w * max(0, len(tokens_info) - 1)
    if total_w > 900 and len(tokens_info) > 2:
        mid = len(tokens_info) // 2
        lines = [(0, tokens_info[:mid]), (mid, tokens_info[mid:])]
    else:
        lines = [(0, tokens_info)]

    line_gap = int(font_size * 1.22)
    local_cy = center_y - band_y0
    start_y = local_cy - (len(lines) - 1) * line_gap // 2

    for li, (base_i, ltoks) in enumerate(lines):
        lw = sum(draw.textlength(t["disp"], font=font) for t in ltoks) + space_w * max(0, len(ltoks) - 1)
        cur_x = (WIDTH - lw) / 2.0
        ly = start_y + li * line_gap
        for j, tk in enumerate(ltoks):
            w_idx = base_i + j
            is_act = w_idx == active_word_idx
            use_f = active_font if is_act else font
            tw = draw.textlength(tk["disp"], font=font)
            col = (*accent_color, 255) if is_act else (255, 255, 255, 255)
            draw.text((cur_x + tw / 2 + 4, ly + 5), tk["disp"], font=use_f, fill=(0, 0, 0, 220), anchor="mm")
            draw.text((cur_x + tw / 2, ly), tk["disp"], font=use_f, fill=col, anchor="mm")
            cur_x += tw + space_w

    canvas.alpha_composite(overlay, (0, band_y0))


def render_vs_intro_frame(
    bg_board: Image.Image,
    top_player: dict,
    bot_player: dict,
    top_av_big: Image.Image,
    bot_av_big: Image.Image,
    t_sec: float,
    chunk: dict,
    accent: tuple[int, int, int],
) -> Image.Image:
    canvas = BASE_BG.copy().convert("RGBA")
    canvas.alpha_composite(GLOW_CACHE["!!"])

    blurred_b = bg_board.resize((760, 760), resample=Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=10))
    blurred_b.putalpha(65)
    canvas.alpha_composite(blurred_b, ((WIDTH - 760) // 2, (HEIGHT - 760) // 2 + 40))

    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    p_in = ease_out_back(min(1.0, t_sec / 0.48), overshoot=1.35)
    card_w, card_h = 820, 250
    cx_target = (WIDTH - card_w) // 2

    tc = tuple(top_player["tag_color"])
    top_x = int(-card_w + (cx_target + card_w) * p_in)
    top_y = 470
    draw.rounded_rectangle([top_x, top_y, top_x + card_w, top_y + card_h], radius=32, fill=(22, 25, 36, 235), outline=(*tc, 195), width=3)
    av_s = top_av_big.width
    layer.alpha_composite(top_av_big, (top_x + 28, top_y + (card_h - av_s) // 2))
    draw.ellipse([top_x + 24, top_y + (card_h - av_s) // 2 - 4, top_x + 32 + av_s, top_y + (card_h + av_s) // 2 + 4], outline=(*tc, 240), width=4)

    n_font = load_font(40, weight="black")
    s_font = load_font(24, weight="bold")
    y_font = load_font(20, weight="bold")
    draw.text((top_x + av_s + 54, top_y + 84), top_player["name"].upper(), font=n_font, fill=(255, 255, 255, 255), anchor="lm")
    draw.text((top_x + av_s + 54, top_y + 138), top_player["subtitle"], font=s_font, fill=(*tc, 245), anchor="lm")
    era_t = top_player.get("era", top_player["tag"])
    ew = int(draw.textlength(era_t, font=y_font)) + 36
    draw.rounded_rectangle([top_x + av_s + 54, top_y + 168, top_x + av_s + 54 + ew, top_y + 204], radius=10, fill=(*tc, 45), outline=(*tc, 160), width=1)
    draw.text((top_x + av_s + 54 + ew // 2, top_y + 186), era_t, font=y_font, fill=(*tc, 255), anchor="mm")

    bc = tuple(bot_player["tag_color"])
    p_bot = ease_out_back(min(1.0, max(0.0, (t_sec - 0.12) / 0.48)), overshoot=1.35)
    bot_x = int(WIDTH - (WIDTH - cx_target) * p_bot)
    bot_y = 920
    draw.rounded_rectangle([bot_x, bot_y, bot_x + card_w, bot_y + card_h], radius=32, fill=(18, 28, 38, 238), outline=(*bc, 215), width=3)
    layer.alpha_composite(bot_av_big, (bot_x + 28, bot_y + (card_h - av_s) // 2))
    draw.ellipse([bot_x + 24, bot_y + (card_h - av_s) // 2 - 4, bot_x + 32 + av_s, bot_y + (card_h + av_s) // 2 + 4], outline=(*bc, 250), width=4)
    draw.text((bot_x + av_s + 54, bot_y + 84), bot_player["name"].upper(), font=n_font, fill=(255, 255, 255, 255), anchor="lm")
    draw.text((bot_x + av_s + 54, bot_y + 138), bot_player["subtitle"], font=s_font, fill=(*bc, 255), anchor="lm")
    era_b = f"{bot_player.get('era', bot_player['tag'])}  •  !!"
    ew_b = int(draw.textlength(era_b, font=y_font)) + 36
    draw.rounded_rectangle([bot_x + av_s + 54, bot_y + 168, bot_x + av_s + 54 + ew_b, bot_y + 204], radius=10, fill=(*bc, 45), outline=(*bc, 175), width=1)
    draw.text((bot_x + av_s + 54 + ew_b // 2, bot_y + 186), era_b, font=y_font, fill=(*bc, 255), anchor="mm")

    if t_sec >= 0.22:
        p_vs = ease_out_back(min(1.0, (t_sec - 0.22) / 0.34), overshoot=2.2)
        rad = max(10, int(68 * p_vs))
        vx, vy = WIDTH // 2, 820
        draw.ellipse([vx - rad - 10, vy - rad - 10, vx + rad + 10, vy + rad + 10], fill=(38, 232, 218, 45))
        draw.ellipse([vx - rad, vy - rad, vx + rad, vy + rad], fill=(16, 20, 30, 255), outline=(255, 255, 255, 240), width=4)
        vs_font = load_font(int(44 * p_vs), weight="black")
        draw.text((vx, vy), "VS", font=vs_font, fill=(255, 220, 75, 255), anchor="mm")

    canvas.alpha_composite(layer)
    draw_karaoke_caption(canvas, chunk, t_sec, accent_color=accent, center_y=260)
    brand_font = load_font(24, weight="bold")
    ImageDraw.Draw(canvas).text((WIDTH // 2, 1545), "@prim.echess", font=brand_font, fill=(148, 160, 184, 160), anchor="mm")
    return canvas


async def synth_step_with_words(text: str, voice: str = "en-US-AndrewNeural") -> tuple[Path, list[dict]]:
    digest = hashlib.md5(f"{voice}:{text}".encode("utf-8")).hexdigest()[:14]
    out_mp3 = TEMP_DIR / f"tts_{digest}.mp3"
    meta_p = TEMP_DIR / f"tts_{digest}.json"
    if out_mp3.exists() and meta_p.exists():
        cached = json.loads(meta_p.read_text(encoding="utf-8"))
        return out_mp3, cached["words"]

    voices_to_try = [voice, "en-US-BrianNeural", "en-US-GuyNeural", "en-US-ChristopherNeural"]
    last_err = None
    for boundary_mode in ("WordBoundary", "SentenceBoundary"):
        for v in voices_to_try:
            for attempt in range(2):
                try:
                    comm = edge_tts.Communicate(text, v, rate="+15%", pitch="+2Hz", boundary=boundary_mode)
                    words = []
                    audio_bytes = bytearray()
                    async for chunk in comm.stream():
                        if chunk["type"] == "audio":
                            audio_bytes.extend(chunk["data"])
                        elif chunk["type"] == "WordBoundary":
                            words.append({
                                "text": chunk["text"],
                                "offset": chunk["offset"] / 10_000_000.0,
                                "duration": chunk["duration"] / 10_000_000.0,
                            })
                    if audio_bytes:
                        out_mp3.write_bytes(bytes(audio_bytes))
                        meta_p.write_text(json.dumps({"text": text, "words": words}), encoding="utf-8")
                        await asyncio.sleep(0.15)
                        return out_mp3, words
                except Exception as e:
                    last_err = e
                    await asyncio.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"TTS failed: {last_err}")


def build_karaoke_chunks(words: list[dict], raw_text: str, clip_dur: float) -> list[dict]:
    raw_tokens = raw_text.split()
    if not words:
        return [{
            "start": 0.0,
            "end": clip_dur,
            "tokens": [{"disp": t, "offset": i * (clip_dur / max(1, len(raw_tokens)))} for i, t in enumerate(raw_tokens)],
        }]
    chunks, cur = [], []
    for idx, w in enumerate(words):
        disp = raw_tokens[idx] if idx < len(raw_tokens) else w["text"]
        cur.append({"disp": disp, "offset": w["offset"]})
        if len(cur) >= 3 or disp.endswith(("!", "?", ".", ",", "...")) or idx == len(words) - 1:
            end_t = words[idx + 1]["offset"] if idx + 1 < len(words) else clip_dur
            chunks.append({"start": cur[0]["offset"], "end": max(cur[0]["offset"] + 0.14, end_t), "tokens": cur})
            cur = []
    return chunks


def write_stereo_wav(path: Path, left: np.ndarray, right: np.ndarray, sr: int = 44100):
    stereo = np.stack([np.clip(left, -1.0, 1.0), np.clip(right, -1.0, 1.0)], axis=-1)
    pcm = (stereo * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def generate_studio_sfx() -> dict[str, Path]:
    sr = 44100
    rng = np.random.default_rng(77)
    bank = {}

    t = np.linspace(0, 0.65, int(sr * 0.65), endpoint=False)
    sweep = np.sin(2 * np.pi * np.cumsum(np.linspace(190, 38, len(t))) / sr) * np.exp(-5.0 * t) * 0.72
    air = rng.normal(0, 1, len(t)) * np.exp(-((t - 0.14) ** 2) / 0.012) * 0.25
    p_intro = TEMP_DIR / "sfx_intro.wav"
    write_stereo_wav(p_intro, sweep + air, sweep - air * 0.8)
    bank["intro"] = p_intro

    for vi, f_base in enumerate([192.0, 206.0]):
        t = np.linspace(0, 0.10, int(sr * 0.10), endpoint=False)
        n = rng.normal(0, 1, len(t)) * np.exp(-105 * t) * 0.34
        w = np.sin(2 * np.pi * f_base * t) * np.exp(-46 * t) * 0.68 + np.sin(2 * np.pi * (f_base * 2.12) * t) * np.exp(-75 * t) * 0.32 + n
        p = TEMP_DIR / f"sfx_move_{vi}.wav"
        write_stereo_wav(p, w, w * 0.96)
        bank[f"move_{vi}"] = p

    t = np.linspace(0, 0.14, int(sr * 0.14), endpoint=False)
    n = rng.normal(0, 1, len(t)) * np.exp(-68 * t) * 0.58
    c = np.sin(2 * np.pi * 275 * t) * np.exp(-40 * t) * 0.70 + np.sin(2 * np.pi * 740 * t) * np.exp(-82 * t) * 0.45 + n
    p_cap = TEMP_DIR / "sfx_capture.wav"
    write_stereo_wav(p_cap, c, c)
    bank["capture"] = p_cap

    t = np.linspace(0, 0.28, int(sr * 0.28), endpoint=False)
    env = np.sin(np.pi * (t / 0.28)) ** 1.6
    whoosh = np.convolve(rng.normal(0, 1, len(t)), np.ones(28) / 28.0, mode="same") * env * 0.42
    p_zoom = TEMP_DIR / "sfx_zoom.wav"
    write_stereo_wav(p_zoom, whoosh * 1.05, np.roll(whoosh, 18) * 0.95)
    bank["zoom"] = p_zoom

    t = np.linspace(0, 0.75, int(sr * 0.75), endpoint=False)
    ch_l, ch_r = np.zeros_like(t), np.zeros_like(t)
    for ni, (freq, delay, amp) in enumerate([(880.0, 0.0, 0.32), (1108.73, 0.045, 0.30), (1318.51, 0.09, 0.34), (1760.0, 0.135, 0.28)]):
        td = np.maximum(0.0, t - delay)
        tone = (np.sin(2 * np.pi * freq * td) + 0.25 * np.sin(2 * np.pi * freq * 2.0 * td) * np.exp(-9 * td)) * np.exp(-5.2 * td) * amp * (t >= delay)
        ch_l += tone * (1.0 if ni % 2 == 0 else 0.78)
        ch_r += tone * (0.78 if ni % 2 == 0 else 1.0)
    p_bril = TEMP_DIR / "sfx_brilliant.wav"
    write_stereo_wav(p_bril, ch_l, ch_r)
    bank["brilliant"] = p_bril

    t = np.linspace(0, 0.32, int(sr * 0.32), endpoint=False)
    ping = np.sin(2 * np.pi * 1046.5 * t) * np.exp(-11 * t) * 0.32 + np.sin(2 * np.pi * 2093.0 * t) * np.exp(-16 * t) * 0.18
    p_chk = TEMP_DIR / "sfx_check.wav"
    write_stereo_wav(p_chk, ping, ping * 0.92)
    bank["check"] = p_chk

    t = np.linspace(0, 0.48, int(sr * 0.48), endpoint=False)
    bl = np.sin(2 * np.pi * np.cumsum(np.linspace(165, 46, len(t))) / sr) * np.exp(-5.8 * t) * 0.68 + np.sin(2 * np.pi * 87.3 * t) * np.exp(-8.5 * t) * 0.28
    p_bl = TEMP_DIR / "sfx_blunder.wav"
    write_stereo_wav(p_bl, bl, bl)
    bank["blunder"] = p_bl

    t = np.linspace(0, 0.95, int(sr * 0.95), endpoint=False)
    sub = np.sin(2 * np.pi * np.cumsum(np.linspace(130, 44, len(t))) / sr) * np.exp(-5.5 * t) * 0.48
    c_l = sub + (np.sin(2 * np.pi * 587.33 * t) * 0.28 + np.sin(2 * np.pi * 880.0 * t) * 0.26 + np.sin(2 * np.pi * 1174.66 * t) * 0.24) * np.exp(-3.2 * t)
    c_r = sub + (np.sin(2 * np.pi * 587.33 * t) * 0.24 + np.sin(2 * np.pi * 739.99 * t) * 0.22 + np.sin(2 * np.pi * 1174.66 * t) * 0.28) * np.exp(-3.2 * t)
    p_mate = TEMP_DIR / "sfx_mate.wav"
    write_stereo_wav(p_mate, c_l, c_r)
    bank["mate"] = p_mate

    return bank


def generate_chess_beat(duration: float, out_wav: Path):
    sr = 44100
    n = int(sr * duration)
    t = np.arange(n) / sr
    beat = 60.0 / 122.0
    step_8th = beat / 2.0

    arp_freqs = [146.83, 174.61, 220.00, 233.08, 220.00, 174.61, 164.81, 138.59]
    f_arp = np.choose((t / step_8th).astype(int) % len(arp_freqs), arp_freqs)
    phase_8th = np.mod(t, step_8th)
    pluck_env = np.exp(-7.5 * phase_8th) * (1.0 - np.exp(-180 * phase_8th))
    arp = (np.sin(2 * np.pi * f_arp * phase_8th) + 0.35 * np.sin(2 * np.pi * f_arp * 2 * phase_8th) * np.exp(-12 * phase_8th)) * pluck_env * 0.042

    bass_freqs = [73.42, 58.27, 49.00, 55.00]
    f_bass = np.choose((t / (beat * 4)).astype(int) % 4, bass_freqs)
    bass = np.sin(2 * np.pi * f_bass * t) * 0.055

    b_phase = np.mod(t, beat)
    kick = np.sin(2 * np.pi * (105 * np.exp(-22 * b_phase) + 44) * b_phase) * np.exp(-16 * b_phase) * 0.072

    rng = np.random.default_rng(99)
    hat_phase = np.mod(t + beat * 0.5, beat)
    hat = rng.normal(0, 1, n) * np.exp(-85 * hat_phase) * 0.018

    arp_r = np.roll(arp, int(0.014 * sr))
    left = bass + kick + arp + hat * 0.85
    right = bass + kick + arp_r + hat * 1.15
    fade_n = min(n, int(0.6 * sr))
    fade = np.ones(n)
    fade[-fade_n:] = np.linspace(1.0, 0.0, fade_n)
    write_stereo_wav(out_wav, left * fade, right * fade, sr)


def render_episode(ep: dict, out_mp4: Path) -> Path:
    sq_internal = INTERNAL_BOARD_PX // 8
    sprites = load_piece_sprites(int(sq_internal * 0.88))

    flip = ep.get("hero_side") == "black"
    w_info = AVAILABLE_PLAYERS.get(ep.get("white_player", "witty_alien"), AVAILABLE_PLAYERS["witty_alien"])
    b_info = AVAILABLE_PLAYERS.get(ep.get("black_player", "horatio_caro"), AVAILABLE_PLAYERS["horatio_caro"])

    top_player = w_info if flip else b_info
    bot_player = b_info if flip else w_info

    top_av_small = prepare_circular_avatar(AVATARS_DIR / top_player["avatar"], 58)
    bot_av_small = prepare_circular_avatar(AVATARS_DIR / bot_player["avatar"], 58)
    top_av_big = prepare_circular_avatar(AVATARS_DIR / top_player["avatar"], 184)
    bot_av_big = prepare_circular_avatar(AVATARS_DIR / bot_player["avatar"], 184)

    intro_bg_board = render_supersampled_board(chess.Board(), None, 1.0, sprites, flip=flip)
    sfx_bank = generate_studio_sfx()
    steps = ep["steps"]

    step_media = []
    for idx, st in enumerate(steps):
        mp3_p, words = asyncio.run(synth_step_with_words(st["narration"]))
        aclip = AudioFileClip(str(mp3_p))
        pad_tail = 0.45 if idx == len(steps) - 1 else (0.18 if st.get("is_vs_intro") else 0.10)
        dur = aclip.duration + pad_tail
        chunks = build_karaoke_chunks(words, st["narration"], aclip.duration)
        step_media.append({"clip": aclip, "dur": dur, "chunks": chunks})

    frames_written = 0
    total_audio_path = TEMP_DIR / "final_audio.wav"
    # We'll stream raw RGB24 frames directly to ffmpeg so RAM usage stays < 200 MB (no OOM on 7GB runners!)
    ffmpeg_cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{WIDTH}x{HEIGHT}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-c:v", "libx264", "-preset", "medium", "-b:v", "8000k", "-pix_fmt", "yuv420p",
        str(TEMP_DIR / "video_only.mp4"),
    ]
    proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    audio_layers = []
    cur_time = 0.0
    live_board = chess.Board()

    cam_zoom = 1.0
    cam_fx, cam_fy = 0.5, 0.5
    cur_eval = 0.50
    move_counter = 0

    pill_font = load_font(25, weight="bold")
    brand_font = load_font(23, weight="bold")

    eval_w, eval_gap = 36, 16
    gx = 72
    bx = gx + eval_w + eval_gap
    by = 472

    for idx, st in enumerate(steps):
        sm = step_media[idx]
        step_dur = sm["dur"]
        n_frames = max(12, int(round(step_dur * FPS)))
        audio_layers.append(sm["clip"].with_start(cur_time))
        accent = tuple(st.get("accent", [46, 238, 224]))

        if st.get("is_vs_intro"):
            audio_layers.append(AudioFileClip(str(sfx_bank["intro"])).with_start(cur_time))
            for f in range(n_frames):
                t_local = f / FPS
                active_chunk = sm["chunks"][-1]
                for ch in sm["chunks"]:
                    if t_local <= ch["end"]:
                        active_chunk = ch
                        break
                fr = render_vs_intro_frame(intro_bg_board, top_player, bot_player, top_av_big, bot_av_big, t_local, active_chunk, accent)
                proc.stdin.write(np.array(fr.convert("RGB")).tobytes())
                frames_written += 1
            cur_time += step_dur
            continue

        chain = st.get("fast_chain")
        if chain:
            sub_dur = step_dur / len(chain)
            sub_moves = []
            for ci, u in enumerate(chain):
                b_snap = live_board.copy()
                mv = chess.Move.from_uci(u)
                sub_moves.append((b_snap, mv, ci * sub_dur, (ci + 1) * sub_dur))
                live_board.push(mv)
        else:
            b_snap = live_board.copy()
            mv = chess.Move.from_uci(st["uci"])
            sub_moves = [(b_snap, mv, 0.0, step_dur)]
            live_board.push(mv)

        target_zoom = float(st.get("zoom", 1.0))
        if target_zoom - cam_zoom >= 0.22:
            audio_layers.append(AudioFileClip(str(sfx_bank["zoom"])).with_start(cur_time + 0.02))

        for si, (b_snap, mv, t0, _t1) in enumerate(sub_moves):
            t_sfx = cur_time + t0 + 0.04
            is_cap = b_snap.is_capture(mv)
            b_after_sfx = b_snap.copy()
            b_after_sfx.push(mv)
            audio_layers.append(AudioFileClip(str(sfx_bank["capture" if is_cap else f"move_{move_counter % 2}"])).with_start(t_sfx))
            move_counter += 1

            if b_after_sfx.is_check() and not b_after_sfx.is_checkmate():
                audio_layers.append(AudioFileClip(str(sfx_bank["check"])).with_start(t_sfx + 0.05))
            if si == len(sub_moves) - 1 and st.get("badge"):
                b_type = st["badge"]
                if b_type == "!!":
                    audio_layers.append(AudioFileClip(str(sfx_bank["brilliant"])).with_start(t_sfx + 0.06))
                elif b_type == "??":
                    audio_layers.append(AudioFileClip(str(sfx_bank["blunder"])).with_start(t_sfx + 0.06))
                elif b_type == "#":
                    audio_layers.append(AudioFileClip(str(sfx_bank["mate"])).with_start(t_sfx + 0.05))

        start_zoom = cam_zoom
        f_sq = chess.parse_square(st.get("focus_sq", sub_moves[-1][1].uci()[2:4]))
        fx_px, fy_px = sq_xy(f_sq, INTERNAL_BOARD_PX // 8, flip=flip)
        target_fx, target_fy = fx_px / INTERNAL_BOARD_PX, fy_px / INTERNAL_BOARD_PX
        start_fx, start_fy = cam_fx, cam_fy

        start_eval = cur_eval
        target_eval = float(st.get("eval_frac", 0.5))
        glow_key = st.get("badge") if st.get("badge") in GLOW_CACHE else "neutral"
        top_mat = st.get("top_mat", st.get("caro_mat", ""))
        bot_mat = st.get("bot_mat", st.get("witty_mat", ""))
        pill_txt = sanitize_ascii_label(st.get("label", ""))

        for f in range(n_frames):
            t_local = f / FPS
            step_p = f / max(1, n_frames - 1)

            active_idx = 0
            for si, (_bs, _mv, t0, _t1) in enumerate(sub_moves):
                if t_local >= t0:
                    active_idx = si
            b_before, mv, sub_t0, sub_t1 = sub_moves[active_idx]
            move_anim_dur = min(0.22, (sub_t1 - sub_t0) * 0.62)
            t_move = (t_local - sub_t0) / max(0.07, move_anim_dur)

            mover_is_bot = (b_before.turn == chess.BLACK) if flip else (b_before.turn == chess.WHITE)

            check_sq = None
            if t_move >= 0.88:
                b_after = b_before.copy()
                b_after.push(mv)
                if b_after.is_check():
                    check_sq = b_after.king(b_after.turn)

            is_last_sub = active_idx == len(sub_moves) - 1
            badge = st.get("badge") if (is_last_sub and t_move >= 0.72) else None
            badge_prog = max(0.0, (t_local - (sub_t0 + move_anim_dur * 0.72)) / 0.55) if badge else 0.0
            arrows = st.get("arrows") if (is_last_sub and t_move >= 0.80) else None

            hi_board = render_supersampled_board(
                b_before, mv, t_move, sprites, flip=flip, badge=badge, badge_progress=badge_prog, arrows=arrows, in_check_sq=check_sq
            )

            cam_ease = ease_in_out_cubic(min(1.0, step_p * 2.1))
            z_now = start_zoom + (target_zoom - start_zoom) * cam_ease
            fx_now = start_fx + (target_fx - start_fx) * cam_ease
            fy_now = start_fy + (target_fy - start_fy) * cam_ease

            shake_x, shake_y = 0, 0
            if badge in ("!!", "??", "#") and 0.0 < badge_prog < 0.28:
                amp = 6.0 * (1.0 - badge_prog / 0.28)
                shake_x = int(amp * math.sin(f * 1.9))
                shake_y = int(amp * math.cos(f * 2.3))

            framed_board = crop_and_frame_board(hi_board, z_now, fx_now, fy_now)

            canvas = BASE_BG.copy().convert("RGBA")
            canvas.alpha_composite(GLOW_CACHE[glow_key if badge else "neutral"])
            cdraw = ImageDraw.Draw(canvas)

            bx_s, by_s = bx + shake_x, by + shake_y
            cdraw.rounded_rectangle([bx_s - 6, by_s + 14, bx_s + DISPLAY_BOARD_PX + 6, by_s + DISPLAY_BOARD_PX + 26], radius=28, fill=(0, 0, 0, 165))
            cdraw.rounded_rectangle([bx_s, by_s + 9, bx_s + DISPLAY_BOARD_PX, by_s + DISPLAY_BOARD_PX + 11], radius=24, fill=(42, 54, 70, 255))
            canvas.alpha_composite(framed_board, (bx_s, by_s))

            ev_now = start_eval + (target_eval - start_eval) * ease_out_cubic(min(1.0, step_p * 1.5))
            draw_eval_bar(cdraw, gx, by, eval_w, DISPLAY_BOARD_PX, ev_now, str(st.get("eval_txt", "")), flip=flip)

            draw_player_bar(
                canvas, bx, by - 94, DISPLAY_BOARD_PX, top_av_small,
                top_player["name"], top_player["tag"], tuple(top_player["tag_color"]), top_player["subtitle"],
                tuple(top_player["tag_color"]), is_active=not mover_is_bot, material_text=top_mat,
            )
            draw_player_bar(
                canvas, bx, by + DISPLAY_BOARD_PX + 20, DISPLAY_BOARD_PX, bot_av_small,
                bot_player["name"], bot_player["tag"], tuple(bot_player["tag_color"]), bot_player["subtitle"],
                tuple(bot_player["tag_color"]), is_active=mover_is_bot, material_text=bot_mat,
            )

            active_chunk = sm["chunks"][-1]
            for ch in sm["chunks"]:
                if t_local <= ch["end"]:
                    active_chunk = ch
                    break
            draw_karaoke_caption(canvas, active_chunk, t_local, accent, center_y=252)

            pill_y = by + DISPLAY_BOARD_PX + 150
            pw = int(cdraw.textlength(pill_txt, font=pill_font)) + 54
            p_outline = (*BADGE_STYLES[badge]["ring"], 130) if badge in BADGE_STYLES else (255, 255, 255, 38)
            cdraw.rounded_rectangle([WIDTH // 2 - pw // 2, pill_y - 26, WIDTH // 2 + pw // 2, pill_y + 26], radius=26, fill=(22, 26, 38, 225), outline=p_outline, width=2)
            cdraw.text((WIDTH // 2, pill_y), pill_txt, font=pill_font, fill=(228, 234, 245, 248), anchor="mm")
            cdraw.text((WIDTH // 2, pill_y + 64), "@prim.echess", font=brand_font, fill=(142, 154, 176, 155), anchor="mm")

            proc.stdin.write(np.array(canvas.convert("RGB")).tobytes())
            frames_written += 1

        cam_zoom = target_zoom
        cam_fx, cam_fy = target_fx, target_fy
        cur_eval = target_eval
        cur_time += step_dur

    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg video stream failed with code {proc.returncode}")

    total_dur = frames_written / FPS
    beat_wav = TEMP_DIR / "chess_beat.wav"
    generate_chess_beat(total_dur, beat_wav)
    beat_clip = AudioFileClip(str(beat_wav))
    audio_layers.insert(0, beat_clip)

    final_audio = CompositeAudioClip(audio_layers).with_duration(total_dur)
    final_audio.write_audiofile(str(total_audio_path), fps=44100, logger=None)

    mux_cmd = [
        "ffmpeg", "-y",
        "-i", str(TEMP_DIR / "video_only.mp4"),
        "-i", str(total_audio_path),
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
        str(out_mp4),
    ]
    subprocess.run(mux_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for sm in step_media:
        sm["clip"].close()
    beat_clip.close()
    final_audio.close()
    return out_mp4


if __name__ == "__main__":
    ep_file = OUTPUT_DIR / "current_episode.json"
    if ep_file.exists():
        episode = json.loads(ep_file.read_text(encoding="utf-8"))
        out = render_episode(episode, OUTPUT_DIR / "daily_reel.mp4")
        print(f"Rendered episode: {out}")
