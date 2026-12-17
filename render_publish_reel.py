import asyncio
import hashlib
import io
import json
import math
import os
import re
import subprocess
import wave
from pathlib import Path

import chess
import edge_tts
import numpy as np
import resvg_py
from moviepy import AudioFileClip, CompositeAudioClip
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from generate_episode import AVAILABLE_PLAYERS, sanitize_ascii_label

BASE_DIR = Path(__file__).parent
ASSETS_DIR = BASE_DIR / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
PIECES_DIR = ASSETS_DIR / "pieces" / "mpchess"
AVATARS_DIR = ASSETS_DIR / "avatars"
OUTPUT_DIR = BASE_DIR / "output"
TEMP_DIR = OUTPUT_DIR / "temp_cache_v5"
OUTPUT_DIR.mkdir(exist_ok=True)
TEMP_DIR.mkdir(exist_ok=True)

WIDTH, HEIGHT = 1080, 1920
FPS = 60
DT = 1.0 / FPS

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


def find_ffmpeg() -> str:
    """Finds ffmpeg on both Ubuntu GitHub Actions and Windows WinGet installs."""
    import shutil
    p = shutil.which("ffmpeg")
    if p:
        return p
    winget_root = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_root.exists():
        matches = list(winget_root.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe"))
        if matches:
            return str(matches[0])
    return "ffmpeg"


FFMPEG_BIN = find_ffmpeg()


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


# ---------------------------------------------------------------------------
# True After-Effects Motion Curves & Continuous 60Hz Spring Physics
# ---------------------------------------------------------------------------

def cubic_bezier(t: float, x1: float, y1: float, x2: float, y2: float) -> float:
    """Evaluates a CSS / After Effects cubic-bezier(x1, y1, x2, y2) curve at progress t in [0..1]."""
    t = min(1.0, max(0.0, t))
    if t <= 0.0 or t >= 1.0:
        return t
    # Newton-Raphson solve for parametric u where x(u) == t
    u = t
    for _ in range(6):
        om = 1.0 - u
        x = 3 * om * om * u * x1 + 3 * om * u * u * x2 + u * u * u - t
        dx = 3 * om * om * x1 + 6 * om * u * (x2 - x1) + 3 * u * u * (1.0 - x2)
        if abs(dx) < 1e-6:
            break
        u = min(1.0, max(0.0, u - x / dx))
    om = 1.0 - u
    return 3 * om * om * u * y1 + 3 * om * u * u * y2 + u * u * u


def piece_glide_curve(t: float) -> float:
    """Silky grandmaster piece slide: gentle acceleration out of square, fast sweep, velvety cushion landing."""
    return cubic_bezier(t, 0.22, 1.0, 0.32, 1.0)


def smooth_quintic_out(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return 1.0 - (1.0 - t) ** 5


def spring_pop_curve(t: float, damping: float = 7.2, freq: float = 13.5) -> float:
    """True continuous damped harmonic spring (0 -> ~1.08 -> 1.00) without piecewise jerk."""
    t = max(0.0, t)
    if t >= 1.0:
        return 1.0
    return 1.0 - math.exp(-damping * t) * (math.cos(freq * t) + (damping / freq) * math.sin(freq * t))


class SmoothSpring:
    """Continuous 2nd-order damped spring integrator at 60Hz — eliminates all velocity jumps between steps."""
    def __init__(self, initial: float, omega: float = 7.2, zeta: float = 0.94):
        self.pos = float(initial)
        self.vel = 0.0
        self.omega = omega
        self.zeta = zeta

    def step(self, target: float, dt: float = DT) -> float:
        # Sub-step twice for unconditional numerical accuracy
        h = dt * 0.5
        for _ in range(2):
            force = (self.omega ** 2) * (target - self.pos) - 2.0 * self.zeta * self.omega * self.vel
            self.vel += force * h
            self.pos += self.vel * h
        return self.pos


def paste_subpixel_rgba(dst: Image.Image, src: Image.Image, center_x: float, center_y: float, scale: float = 1.0, opacity: float = 1.0):
    """Composites `src` onto `dst` with TRUE floating-point sub-pixel translation & smooth scaling (zero 1px stair-stepping!)."""
    if opacity <= 0.005 or scale <= 0.01:
        return
    sw, sh = src.size
    tw = sw * scale
    th = th_f = sh * scale

    left_f = center_x - tw * 0.5
    top_f = center_y - th_f * 0.5
    ix = math.floor(left_f)
    iy = math.floor(top_f)
    fx = left_f - ix
    fy = top_f - iy

    out_w = int(math.ceil(tw + fx)) + 2
    out_h = int(math.ceil(th_f + fy)) + 2
    if out_w < 2 or out_h < 2:
        return

    # Inverse affine matrix mapping output pixel (u, v) -> source pixel ((u - fx)/scale, (v - fy)/scale)
    inv_s = 1.0 / scale
    affine_params = (inv_s, 0.0, -fx * inv_s, 0.0, inv_s, -fy * inv_s)
    warped = src.transform((out_w, out_h), Image.Transform.AFFINE, affine_params, resample=Image.Resampling.BICUBIC)

    if opacity < 0.995:
        r, g, b, a = warped.split()
        a = a.point(lambda v: int(v * opacity))
        warped = Image.merge("RGBA", (r, g, b, a))

    # Clip safely to destination bounds
    dx0 = max(0, ix)
    dy0 = max(0, iy)
    dx1 = min(dst.width, ix + out_w)
    dy1 = min(dst.height, iy + out_h)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    if dx0 != ix or dy0 != iy or dx1 != ix + out_w or dy1 != iy + out_h:
        warped = warped.crop((dx0 - ix, dy0 - iy, dx1 - ix, dy1 - iy))
    dst.alpha_composite(warped, (dx0, dy0))


# ---------------------------------------------------------------------------
# Pre-rendered Visual Assets
# ---------------------------------------------------------------------------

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
    "!!": make_ambient_glow((26, 220, 208), 0.36),
    "!": make_ambient_glow((76, 155, 235), 0.26),
    "?!": make_ambient_glow((235, 160, 45), 0.26),
    "??": make_ambient_glow((235, 55, 55), 0.36),
    "#": make_ambient_glow((250, 190, 40), 0.40),
}


def build_master_badges() -> dict[str, Image.Image]:
    """Pre-renders razor-sharp high-res master badges so scaling at 60fps never twitches font hinting."""
    masters = {}
    S = 220
    c = S // 2
    rad = 84
    bfont = load_font(88, weight="black")
    for key, st in BADGE_STYLES.items():
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        # Soft drop shadow
        sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(sh).ellipse([c - rad, c - rad + 8, c + rad, c + rad + 8], fill=(0, 0, 0, 145))
        sh = sh.filter(ImageFilter.GaussianBlur(radius=7))
        im.alpha_composite(sh)
        # Main badge circle + crisp white border
        d.ellipse([c - rad, c - rad, c + rad, c + rad], fill=(*st["bg"], 255), outline=(255, 255, 255, 252), width=10)
        d.text((c, c - 2), st["text"], font=bfont, fill=(255, 255, 255, 255), anchor="mm")
        masters[key] = im
    return masters


MASTER_BADGES = build_master_badges()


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


def load_piece_sprites(px_size: int) -> tuple[dict[str, Image.Image], dict[str, Image.Image], dict[str, Image.Image]]:
    """Returns (combined_stationary_sprites, pure_piece_sprites, pure_shadow_sprites) for realistic 2.5D glide lift!"""
    combined: dict[str, Image.Image] = {}
    pure_piece: dict[str, Image.Image] = {}
    pure_shadow: dict[str, Image.Image] = {}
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

        alpha = piece_img.split()[3]
        shadow = Image.new("RGBA", (px_size, px_size), (0, 0, 0, 115))
        shadow.putalpha(alpha.point(lambda a: int(a * 0.42)))
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=max(3, px_size // 34)))

        canvas = Image.new("RGBA", (px_size, px_size), (0, 0, 0, 0))
        canvas.alpha_composite(shadow, (0, max(4, px_size // 26)))
        canvas.alpha_composite(piece_img, (0, 0))

        combined[sym] = canvas
        pure_piece[sym] = piece_img
        pure_shadow[sym] = shadow
    return combined, pure_piece, pure_shadow


def sq_xy(sq: int, sq_size: int, flip: bool = False) -> tuple[float, float]:
    f = chess.square_file(sq)
    r = chess.square_rank(sq)
    col, row = (7 - f, r) if flip else (f, 7 - r)
    return col * sq_size + sq_size * 0.5, row * sq_size + sq_size * 0.5


def draw_tactical_arrow(
    draw: ImageDraw.ImageDraw,
    p_start: tuple[float, float],
    p_end: tuple[float, float],
    color: tuple[int, int, int, int],
    scale: float = 1.0,
    progress: float = 1.0,
):
    if progress <= 0.03:
        return
    x1, y1 = p_start
    x2_full, y2_full = p_end
    p = cubic_bezier(min(1.0, progress), 0.16, 1.0, 0.30, 1.0)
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


def build_empty_board_base(flip: bool = False) -> Image.Image:
    """Pre-renders the static 64 squares + coordinates once per episode for fast, consistent 60fps rendering."""
    B = INTERNAL_BOARD_PX
    sq_size = B // 8
    base = Image.new("RGBA", (B, B), (0, 0, 0, 255))
    bdraw = ImageDraw.Draw(base)
    coord_font = load_font(int(sq_size * 0.16), weight="bold")

    for row in range(8):
        for col in range(8):
            file_idx = (7 - col) if flip else col
            rank_idx = row if flip else (7 - row)
            is_light = (row + col) % 2 == 0
            c_fill = LIGHT_SQ if is_light else DARK_SQ
            x0, y0 = col * sq_size, row * sq_size
            bdraw.rectangle([x0, y0, x0 + sq_size, y0 + sq_size], fill=c_fill)

            c_col = DARK_SQ if is_light else LIGHT_SQ
            if col == 0:
                bdraw.text((x0 + 10, y0 + 8), str(rank_idx + 1), font=coord_font, fill=c_col)
            if row == 7:
                bdraw.text((x0 + sq_size - 22, y0 + sq_size - 32), "abcdefgh"[file_idx], font=coord_font, fill=c_col)
    return base


def render_supersampled_board(
    empty_base: Image.Image,
    board_before: chess.Board,
    move: chess.Move | None,
    t_move: float,
    sprites: dict[str, Image.Image],
    pure_pieces: dict[str, Image.Image],
    pure_shadows: dict[str, Image.Image],
    flip: bool = False,
    badge: str | None = None,
    badge_elapsed_sec: float = 0.0,
    arrows: list | None = None,
    in_check_sq: int | None = None,
) -> Image.Image:
    B = INTERNAL_BOARD_PX
    sq_size = B // 8
    scale = sq_size / 110.0

    board_img = empty_base.copy()
    hl_layer = Image.new("RGBA", (B, B), (0, 0, 0, 0))
    hdraw = ImageDraw.Draw(hl_layer)

    eased_m = piece_glide_curve(t_move)

    # Smooth fade-in of move highlight squares
    if move:
        hl_alpha = int(255 * min(1.0, t_move * 3.2))
        for sq, is_dest in ((move.from_square, False), (move.to_square, True)):
            f = chess.square_file(sq)
            r = chess.square_rank(sq)
            col, row = (7 - f, r) if flip else (f, 7 - r)
            is_light = (row + col) % 2 == 0
            base_c = (HL_TO_LIGHT if is_light else HL_TO_DARK) if is_dest else (HL_FROM_LIGHT if is_light else HL_FROM_DARK)
            x0, y0 = col * sq_size, row * sq_size
            hdraw.rectangle([x0, y0, x0 + sq_size, y0 + sq_size], fill=(*base_c, hl_alpha))

            if is_dest and badge in ("!!", "#") and badge_elapsed_sec > 0:
                fade_in = min(1.0, badge_elapsed_sec / 0.18)
                pulse_a = int(95 * fade_in * (0.60 + 0.40 * math.sin(badge_elapsed_sec * 6.5)))
                gcol = BADGE_STYLES[badge]["ring"]
                hdraw.rectangle([x0, y0, x0 + sq_size, y0 + sq_size], fill=(*gcol, pulse_a))
                hdraw.rectangle([x0 + 3, y0 + 3, x0 + sq_size - 3, y0 + sq_size - 3], outline=(255, 255, 255, int(190 * fade_in)), width=5)

    if in_check_sq is not None:
        f = chess.square_file(in_check_sq)
        r = chess.square_rank(in_check_sq)
        col, row = (7 - f, r) if flip else (f, 7 - r)
        x0, y0 = col * sq_size, row * sq_size
        chk_fade = min(1.0, max(0.0, (eased_m - 0.72) / 0.28))
        hdraw.rectangle([x0, y0, x0 + sq_size, y0 + sq_size], fill=(228, 50, 50, int(210 * chk_fade)))
        hdraw.rectangle([x0 + 3, y0 + 3, x0 + sq_size - 3, y0 + sq_size - 3], outline=(255, 140, 140, int(215 * chk_fade)), width=5)

    board_img.alpha_composite(hl_layer)

    if arrows:
        arr_layer = Image.new("RGBA", (B, B), (0, 0, 0, 0))
        adraw = ImageDraw.Draw(arr_layer)
        arr_prog = min(1.0, max(0.0, badge_elapsed_sec / 0.24)) if badge else min(1.0, max(0.0, (t_move - 0.65) / 0.35))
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

    # Stationary pieces
    moving_piece = board_before.piece_at(move.from_square) if move else None
    for sq in chess.SQUARES:
        if move and sq == move.from_square:
            continue
        if move and sq == move.to_square and eased_m > 0.86:
            continue
        p = board_before.piece_at(sq)
        if p:
            sp = sprites[p.symbol()]
            cx, cy = sq_xy(sq, sq_size, flip=flip)
            if move and sq == move.to_square and eased_m > 0.52:
                fade = smooth_quintic_out(1.0 - (eased_m - 0.52) / 0.34)
                paste_subpixel_rgba(board_img, sp, cx, cy, scale=1.0 - 0.12 * (1.0 - fade), opacity=fade)
            else:
                board_img.alpha_composite(sp, (int(round(cx - sp.width * 0.5)), int(round(cy - sp.height * 0.5))))

    # Sub-pixel gliding moving piece with realistic 2.5D shadow separation!
    if move and moving_piece:
        sx, sy = sq_xy(move.from_square, sq_size, flip=flip)
        ex, ey = sq_xy(move.to_square, sq_size, flip=flip)
        cx = sx + (ex - sx) * eased_m
        cy_ground = sy + (ey - sy) * eased_m
        lift = math.sin(eased_m * math.pi) ** 0.85

        if t_move < 0.999:
            sym = moving_piece.symbol()
            # Shadow glides along the board surface while piece lifts slightly above it
            paste_subpixel_rgba(
                board_img,
                pure_shadows[sym],
                cx + lift * 4.0,
                cy_ground + 6.0 + lift * 10.0,
                scale=1.0 + 0.05 * lift,
                opacity=1.0 - 0.22 * lift,
            )
            paste_subpixel_rgba(
                board_img,
                pure_pieces[sym],
                cx,
                cy_ground - lift * (sq_size * 0.11),
                scale=1.0 + 0.085 * lift,
                opacity=1.0,
            )
        else:
            sp = sprites[moving_piece.symbol()]
            board_img.alpha_composite(sp, (int(round(ex - sp.width * 0.5)), int(round(ey - sp.height * 0.5))))

    # Sub-pixel elastic Master Badge + Shockwave Ring
    if badge and badge in BADGE_STYLES and move and badge_elapsed_sec > 0.0:
        st = BADGE_STYLES[badge]
        tx, ty = sq_xy(move.to_square, sq_size, flip=flip)
        bx = min(B - sq_size * 0.35, tx + sq_size * 0.35)
        by = max(sq_size * 0.35, ty - sq_size * 0.35)

        if badge_elapsed_sec < 0.55:
            rp = badge_elapsed_sec / 0.55
            eased_r = smooth_quintic_out(rp)
            r_rad = sq_size * (0.20 + 0.58 * eased_r)
            r_alpha = int(220 * (1.0 - rp) ** 1.5)
            fx_layer = Image.new("RGBA", (B, B), (0, 0, 0, 0))
            fdraw = ImageDraw.Draw(fx_layer)
            fdraw.ellipse([bx - r_rad, by - r_rad, bx + r_rad, by + r_rad], outline=(*st["ring"], r_alpha), width=max(2, int(6 * scale * (1.0 - 0.5 * rp))))
            if badge in ("!!", "#"):
                for k in range(8):
                    ang = k * (math.pi / 4.0) + 0.25 + rp * 0.18
                    d0 = sq_size * (0.22 + 0.42 * eased_r)
                    d1 = d0 + sq_size * 0.14 * (1.0 - rp)
                    fdraw.line(
                        [(bx + d0 * math.cos(ang), by + d0 * math.sin(ang)), (bx + d1 * math.cos(ang), by + d1 * math.sin(ang))],
                        fill=(255, 255, 255, r_alpha),
                        width=max(2, int(5 * scale)),
                    )
            board_img.alpha_composite(fx_layer)

        pop_s = spring_pop_curve(min(1.0, badge_elapsed_sec / 0.45), damping=6.5, freq=14.0)
        target_diam = sq_size * 0.54
        badge_scale = (target_diam / 168.0) * max(0.05, pop_s)
        fade_b = min(1.0, badge_elapsed_sec / 0.08)
        paste_subpixel_rgba(board_img, MASTER_BADGES[badge], bx, by, scale=badge_scale, opacity=fade_b)

    return board_img


# Pre-build rounded viewport mask once
BOARD_MASK = Image.new("L", (DISPLAY_BOARD_PX * 2, DISPLAY_BOARD_PX * 2), 0)
ImageDraw.Draw(BOARD_MASK).rounded_rectangle([0, 0, DISPLAY_BOARD_PX * 2 - 1, DISPLAY_BOARD_PX * 2 - 1], radius=48, fill=255)
BOARD_MASK = BOARD_MASK.resize((DISPLAY_BOARD_PX, DISPLAY_BOARD_PX), resample=Image.Resampling.LANCZOS)

BOARD_GLASS_RIM = Image.new("RGBA", (DISPLAY_BOARD_PX, DISPLAY_BOARD_PX), (0, 0, 0, 0))
ImageDraw.Draw(BOARD_GLASS_RIM).rounded_rectangle([0, 0, DISPLAY_BOARD_PX - 1, DISPLAY_BOARD_PX - 1], radius=24, outline=(255, 255, 255, 44), width=2)


def crop_and_frame_board_subpixel(hi_board: Image.Image, zoom: float, cam_fx: float, cam_fy: float) -> Image.Image:
    """TRUE floating-point sub-pixel camera zoom & pan via Image.Transform.EXTENT — zero integer pixel wobble!"""
    B = float(INTERNAL_BOARD_PX)
    D = DISPLAY_BOARD_PX
    crop_s = B / max(1.0, zoom)
    bias = min(1.0, max(0.0, (zoom - 1.0) * 1.65))
    cx = (B * 0.5) + (cam_fx * B - B * 0.5) * bias
    cy = (B * 0.5) + (cam_fy * B - B * 0.5) * bias
    x0 = max(0.0, min(B - crop_s, cx - crop_s * 0.5))
    y0 = max(0.0, min(B - crop_s, cy - crop_s * 0.5))

    resized = hi_board.transform(
        (D, D),
        Image.Transform.EXTENT,
        (x0, y0, x0 + crop_s, y0 + crop_s),
        resample=Image.Resampling.BICUBIC,
    )
    out = Image.new("RGBA", (D, D), (0, 0, 0, 0))
    out.paste(resized, (0, 0), BOARD_MASK)
    out.alpha_composite(BOARD_GLASS_RIM)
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
    active_blend: float,
    material_text: str = "",
):
    """Smoothly blends `active_blend` in [0..1] at 60fps so turn indicator glows smoothly instead of snapping."""
    h = 80
    layer = Image.new("RGBA", (w + 4, h + 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    ab = min(1.0, max(0.0, active_blend))
    bg_alpha = int(165 + 52 * ab)
    b_r = int(255 * (1 - ab) + ring_color[0] * ab)
    b_g = int(255 * (1 - ab) + ring_color[1] * ab)
    b_b = int(255 * (1 - ab) + ring_color[2] * ab)
    b_a = int(30 + 115 * ab)
    draw.rounded_rectangle([2, 2, w + 2, h + 2], radius=20, fill=(22, 26, 36, bg_alpha), outline=(b_r, b_g, b_b, b_a), width=2)

    av_s = avatar.width
    ax, ay = 14, 2 + (h - av_s) // 2
    ring_a = int(60 + 180 * ab)
    draw.ellipse([ax - 3, ay - 3, ax + av_s + 3, ay + av_s + 3], outline=(b_r, b_g, b_b, ring_a), width=3)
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


def draw_eval_bar_subpixel(canvas: Image.Image, x: int, y: int, w: int, h: int, white_frac: float, eval_label: str, flip: bool = False):
    """Renders Eval Bar at 2x vertical supersampling so bar movement glides with 0.5px precision at 60fps."""
    S = 2
    bar_hi = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(bar_hi)
    top_col = (242, 245, 250, 255) if flip else (34, 38, 48, 255)
    bot_col = (34, 38, 48, 255) if flip else (242, 245, 250, 255)

    bdraw.rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=12 * S, fill=top_col)
    bot_frac = (1.0 - white_frac) if flip else white_frac
    bf = min(0.965, max(0.035, bot_frac))
    bh = int(round(h * S * bf))

    fill_layer = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    ImageDraw.Draw(fill_layer).rectangle([0, h * S - bh, w * S, h * S], fill=bot_col)
    mask_hi = Image.new("L", (w * S, h * S), 0)
    ImageDraw.Draw(mask_hi).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=12 * S, fill=255)
    bar_hi.paste(fill_layer, (0, 0), Image.composite(fill_layer.split()[3], Image.new("L", (w * S, h * S), 0), mask_hi))
    bdraw.rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=12 * S, outline=(255, 255, 255, 36), width=2)

    bar_sm = bar_hi.resize((w, h), resample=Image.Resampling.BILINEAR)
    canvas.alpha_composite(bar_sm, (x, y))

    cdraw = ImageDraw.Draw(canvas)
    efont = load_font(14, weight="bold")
    if bf >= 0.5:
        txt_col = (242, 244, 248, 255) if flip else (20, 24, 32, 255)
        cdraw.text((x + w // 2, y + h - 18), eval_label, font=efont, fill=txt_col, anchor="mm")
    else:
        txt_col = (20, 24, 32, 255) if flip else (242, 244, 248, 255)
        cdraw.text((x + w // 2, y + 18), eval_label, font=efont, fill=txt_col, anchor="mm")


def draw_karaoke_caption_smooth(
    canvas: Image.Image,
    chunk: dict,
    t_local: float,
    accent_color: tuple[int, int, int],
    center_y: int,
):
    """Renders text at fixed master font size and animates entrance with sub-pixel bitmap scaling + smooth color blend."""
    tokens_info = chunk.get("tokens", [])
    if not tokens_info:
        return

    pop_t = max(0.0, t_local - chunk["start"])
    # Smooth entrance: subtle scale 0.91 -> 1.00 + gentle 10px upward float + 0.09s alpha fade
    sp = spring_pop_curve(min(1.0, pop_t / 0.36), damping=7.8, freq=12.0)
    scale = 0.91 + 0.09 * sp
    y_offset = (1.0 - smooth_quintic_out(min(1.0, pop_t / 0.24))) * 11.0
    alpha_in = min(1.0, pop_t / 0.08)

    # Fixed master font (ZERO FreeType integer point-size twitch!)
    M_FONT_SIZE = 76
    font = load_font(M_FONT_SIZE, weight="black")
    band_w, band_h = 1280, 300
    master = Image.new("RGBA", (band_w, band_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(master)
    space_w = draw.textlength(" ", font=font)

    total_w = sum(draw.textlength(tk["disp"], font=font) for tk in tokens_info) + space_w * max(0, len(tokens_info) - 1)
    if total_w > 1140 and len(tokens_info) > 2:
        mid = len(tokens_info) // 2
        lines = [(0, tokens_info[:mid]), (mid, tokens_info[mid:])]
    else:
        lines = [(0, tokens_info)]

    line_gap = int(M_FONT_SIZE * 1.22)
    start_y = band_h // 2 - (len(lines) - 1) * line_gap // 2

    # Compute smooth active-word weight for each token (5-frame smooth highlight ramp!)
    n_toks = len(tokens_info)
    weights = []
    for wi, tk in enumerate(tokens_info):
        t_on = tk["offset"] - 0.03
        t_off = tokens_info[wi + 1]["offset"] - 0.03 if wi + 1 < n_toks else chunk["end"] + 1.0
        if t_local < t_on:
            w_val = 0.0
        elif t_local <= t_off:
            w_val = min(1.0, (t_local - t_on) / 0.075)
        else:
            w_val = max(0.0, 1.0 - (t_local - t_off) / 0.075)
        weights.append(w_val)

    for li, (base_i, ltoks) in enumerate(lines):
        lw = sum(draw.textlength(t["disp"], font=font) for t in ltoks) + space_w * max(0, len(ltoks) - 1)
        cur_x = (band_w - lw) * 0.5
        ly = start_y + li * line_gap
        for j, tk in enumerate(ltoks):
            w_act = weights[base_i + j]
            tw = draw.textlength(tk["disp"], font=font)
            cr = int(255 * (1.0 - w_act) + accent_color[0] * w_act)
            cg = int(255 * (1.0 - w_act) + accent_color[1] * w_act)
            cb = int(255 * (1.0 - w_act) + accent_color[2] * w_act)
            # Subtle vertical lift on active word (-3px at full highlight)
            wy = ly - 3.5 * smooth_quintic_out(w_act)
            draw.text((cur_x + tw * 0.5 + 5, wy + 6), tk["disp"], font=font, fill=(0, 0, 0, 220), anchor="mm")
            draw.text((cur_x + tw * 0.5, wy), tk["disp"], font=font, fill=(cr, cg, cb, 255), anchor="mm")
            cur_x += tw + space_w

    # Scale master down from 76pt -> ~58pt (0.763x) with true sub-pixel placement!
    paste_subpixel_rgba(canvas, master, WIDTH * 0.5, center_y + y_offset, scale=0.763 * scale, opacity=alpha_in)


def build_vs_card_sprite(player: dict, av_big: Image.Image, is_hero: bool) -> Image.Image:
    card_w, card_h = 820, 250
    pad = 12
    im = Image.new("RGBA", (card_w + 2 * pad, card_h + 2 * pad), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    col = tuple(player["tag_color"])
    bg_c = (18, 28, 38, 240) if is_hero else (22, 25, 36, 236)
    draw.rounded_rectangle([pad, pad, pad + card_w, pad + card_h], radius=32, fill=bg_c, outline=(*col, 215), width=3)

    av_s = av_big.width
    ax, ay = pad + 28, pad + (card_h - av_s) // 2
    im.alpha_composite(av_big, (ax, ay))
    draw.ellipse([ax - 4, ay - 4, ax + av_s + 4, ay + av_s + 4], outline=(*col, 245), width=4)

    n_font = load_font(40, weight="black")
    s_font = load_font(24, weight="bold")
    y_font = load_font(20, weight="bold")
    tx = ax + av_s + 28
    draw.text((tx, pad + 84), player["name"].upper(), font=n_font, fill=(255, 255, 255, 255), anchor="lm")
    draw.text((tx, pad + 138), player["subtitle"], font=s_font, fill=(*col, 250), anchor="lm")

    era_t = f"{player.get('era', player['tag'])}  •  !!" if is_hero else player.get("era", player["tag"])
    ew = int(draw.textlength(era_t, font=y_font)) + 36
    draw.rounded_rectangle([tx, pad + 168, tx + ew, pad + 204], radius=10, fill=(*col, 45), outline=(*col, 175), width=1)
    draw.text((tx + ew // 2, pad + 186), era_t, font=y_font, fill=(*col, 255), anchor="mm")
    return im


def build_vs_emblem_sprite() -> Image.Image:
    S = 200
    c = S // 2
    rad = 68
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([c - rad - 12, c - rad - 12, c + rad + 12, c + rad + 12], fill=(38, 232, 218, 48))
    d.ellipse([c - rad, c - rad, c + rad, c + rad], fill=(16, 20, 30, 255), outline=(255, 255, 255, 245), width=4)
    d.text((c, c), "VS", font=load_font(44, weight="black"), fill=(255, 220, 75, 255), anchor="mm")
    return im


VS_EMBLEM_SPRITE = build_vs_emblem_sprite()


def render_vs_intro_frame(
    blurred_bg_board: Image.Image,
    top_card_sprite: Image.Image,
    bot_card_sprite: Image.Image,
    t_sec: float,
    step_dur: float,
    chunk: dict,
    accent: tuple[int, int, int],
) -> Image.Image:
    canvas = BASE_BG.copy().convert("RGBA")
    canvas.alpha_composite(GLOW_CACHE["!!"])
    canvas.alpha_composite(blurred_bg_board, ((WIDTH - 760) // 2, (HEIGHT - 760) // 2 + 40))

    # Silky sub-pixel slide-in + smooth exit transition at the end of intro
    p_top = cubic_bezier(min(1.0, t_sec / 0.58), 0.16, 1.0, 0.30, 1.0)
    p_bot = cubic_bezier(min(1.0, max(0.0, (t_sec - 0.10) / 0.58)), 0.16, 1.0, 0.30, 1.0)

    exit_t = max(0.0, (t_sec - (step_dur - 0.24)) / 0.24) if step_dur > 0.6 else 0.0
    exit_ease = cubic_bezier(exit_t, 0.4, 0.0, 1.0, 1.0)
    card_opacity = 1.0 - exit_ease

    top_cx = -420.0 + (WIDTH * 0.5 + 420.0) * p_top - 120.0 * exit_ease
    bot_cx = (WIDTH + 420.0) - (WIDTH * 0.5 + 420.0) * p_bot + 120.0 * exit_ease

    paste_subpixel_rgba(canvas, top_card_sprite, top_cx, 595.0, scale=1.0 - 0.04 * exit_ease, opacity=card_opacity)
    paste_subpixel_rgba(canvas, bot_card_sprite, bot_cx, 1045.0, scale=1.0 - 0.04 * exit_ease, opacity=card_opacity)

    if t_sec >= 0.18:
        p_vs = spring_pop_curve(min(1.0, (t_sec - 0.18) / 0.48), damping=6.8, freq=13.5)
        paste_subpixel_rgba(canvas, VS_EMBLEM_SPRITE, WIDTH * 0.5, 820.0, scale=max(0.05, p_vs) * (1.0 - 0.2 * exit_ease), opacity=min(1.0, (t_sec - 0.18) / 0.08) * card_opacity)

    draw_karaoke_caption_smooth(canvas, chunk, t_sec, accent_color=accent, center_y=260)
    brand_font = load_font(24, weight="bold")
    ImageDraw.Draw(canvas).text((WIDTH // 2, 1545), "@prim.echess", font=brand_font, fill=(148, 160, 184, 160), anchor="mm")
    return canvas


# ---------------------------------------------------------------------------
# Natural Expressive Voice + Studio SM7B Broadcast Mastering
# ---------------------------------------------------------------------------

def master_voice_broadcast(raw_mp3: Path, out_wav: Path) -> float:
    """Applies warm podcast/broadcast SM7B EQ, compression, and trims dead leading silence (returns trimmed lead-in seconds)."""
    # First measure raw duration
    raw_clip = AudioFileClip(str(raw_mp3))
    raw_dur = raw_clip.duration
    raw_clip.close()

    # Warm low-end body (130Hz +3.2dB), cut mud (310Hz -1.8dB), crisp presence (4.3kHz +2.2dB) — NO silenceremove so leading consonants are never clipped!
    af_chain = (
        "highpass=f=72,"
        "equalizer=f=130:t=q:w=1.1:g=3.2,"
        "equalizer=f=310:t=q:w=1.5:g=-1.8,"
        "equalizer=f=4300:t=q:w=1.2:g=2.2,"
        "acompressor=threshold=-19dB:ratio=2.6:attack=6:release=90:makeup=1.32,"
        "alimiter=limit=0.92"
    )
    try:
        subprocess.run(
            [FFMPEG_BIN, "-y", "-i", str(raw_mp3), "-af", af_chain, "-ar", "44100", "-ac", "2", str(out_wav)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError:
        subprocess.run(
            [FFMPEG_BIN, "-y", "-i", str(raw_mp3), "-ar", "44100", "-ac", "2", str(out_wav)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    proc_clip = AudioFileClip(str(out_wav))
    new_dur = proc_clip.duration
    proc_clip.close()
    lead_trimmed = max(0.0, min(0.25, raw_dur - new_dur))
    return lead_trimmed


async def synth_step_with_words(text: str, is_dramatic: bool = False) -> tuple[Path, list[dict]]:
    # Natural pitch (+0Hz = zero metallic phase-vocoder artifacts!) + expressive GuyNeural ('Passion') / RogerNeural ('Lively')
    rate = "+3%" if is_dramatic else "+7%"
    primary_voice = "en-US-GuyNeural"
    digest = hashlib.md5(f"v5:{primary_voice}:{rate}:{text}".encode("utf-8")).hexdigest()[:14]
    raw_mp3 = TEMP_DIR / f"tts_raw_{digest}.mp3"
    out_wav = TEMP_DIR / f"tts_master_{digest}.wav"
    meta_p = TEMP_DIR / f"tts_{digest}.json"

    if out_wav.exists() and meta_p.exists():
        cached = json.loads(meta_p.read_text(encoding="utf-8"))
        return out_wav, cached["words"]

    voices_to_try = [primary_voice, "en-US-RogerNeural", "en-US-AndrewMultilingualNeural", "en-US-SteffanNeural"]
    last_err = None
    for boundary_mode in ("WordBoundary", "SentenceBoundary"):
        for v in voices_to_try:
            for attempt in range(2):
                try:
                    comm = edge_tts.Communicate(text, v, rate=rate, pitch="+0Hz", boundary=boundary_mode)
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
                        raw_mp3.write_bytes(bytes(audio_bytes))
                        trimmed = master_voice_broadcast(raw_mp3, out_wav)
                        for w in words:
                            w["offset"] = max(0.0, w["offset"] - trimmed)
                        meta_p.write_text(json.dumps({"text": text, "words": words}), encoding="utf-8")
                        await asyncio.sleep(0.12)
                        return out_wav, words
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


# ---------------------------------------------------------------------------
# Studio Stereo Sound Effects & Minimalist Chess Groove
# ---------------------------------------------------------------------------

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
    sweep = np.sin(2 * np.pi * np.cumsum(np.linspace(190, 38, len(t))) / sr) * np.exp(-5.0 * t) * 0.70
    air = rng.normal(0, 1, len(t)) * np.exp(-((t - 0.14) ** 2) / 0.012) * 0.24
    p_intro = TEMP_DIR / "sfx_intro.wav"
    write_stereo_wav(p_intro, sweep + air, sweep - air * 0.8)
    bank["intro"] = p_intro

    for vi, f_base in enumerate([192.0, 206.0]):
        t = np.linspace(0, 0.10, int(sr * 0.10), endpoint=False)
        n = rng.normal(0, 1, len(t)) * np.exp(-105 * t) * 0.32
        w = np.sin(2 * np.pi * f_base * t) * np.exp(-46 * t) * 0.66 + np.sin(2 * np.pi * (f_base * 2.12) * t) * np.exp(-75 * t) * 0.30 + n
        p = TEMP_DIR / f"sfx_move_{vi}.wav"
        write_stereo_wav(p, w, w * 0.96)
        bank[f"move_{vi}"] = p

    t = np.linspace(0, 0.14, int(sr * 0.14), endpoint=False)
    n = rng.normal(0, 1, len(t)) * np.exp(-68 * t) * 0.56
    c = np.sin(2 * np.pi * 275 * t) * np.exp(-40 * t) * 0.68 + np.sin(2 * np.pi * 740 * t) * np.exp(-82 * t) * 0.42 + n
    p_cap = TEMP_DIR / "sfx_capture.wav"
    write_stereo_wav(p_cap, c, c)
    bank["capture"] = p_cap

    t = np.linspace(0, 0.28, int(sr * 0.28), endpoint=False)
    env = np.sin(np.pi * (t / 0.28)) ** 1.6
    whoosh = np.convolve(rng.normal(0, 1, len(t)), np.ones(28) / 28.0, mode="same") * env * 0.38
    p_zoom = TEMP_DIR / "sfx_zoom.wav"
    write_stereo_wav(p_zoom, whoosh * 1.05, np.roll(whoosh, 18) * 0.95)
    bank["zoom"] = p_zoom

    t = np.linspace(0, 0.75, int(sr * 0.75), endpoint=False)
    ch_l, ch_r = np.zeros_like(t), np.zeros_like(t)
    for ni, (freq, delay, amp) in enumerate([(880.0, 0.0, 0.30), (1108.73, 0.045, 0.28), (1318.51, 0.09, 0.32), (1760.0, 0.135, 0.26)]):
        td = np.maximum(0.0, t - delay)
        tone = (np.sin(2 * np.pi * freq * td) + 0.25 * np.sin(2 * np.pi * freq * 2.0 * td) * np.exp(-9 * td)) * np.exp(-5.2 * td) * amp * (t >= delay)
        ch_l += tone * (1.0 if ni % 2 == 0 else 0.78)
        ch_r += tone * (0.78 if ni % 2 == 0 else 1.0)
    p_bril = TEMP_DIR / "sfx_brilliant.wav"
    write_stereo_wav(p_bril, ch_l, ch_r)
    bank["brilliant"] = p_bril

    t = np.linspace(0, 0.32, int(sr * 0.32), endpoint=False)
    ping = np.sin(2 * np.pi * 1046.5 * t) * np.exp(-11 * t) * 0.30 + np.sin(2 * np.pi * 2093.0 * t) * np.exp(-16 * t) * 0.16
    p_chk = TEMP_DIR / "sfx_check.wav"
    write_stereo_wav(p_chk, ping, ping * 0.92)
    bank["check"] = p_chk

    t = np.linspace(0, 0.48, int(sr * 0.48), endpoint=False)
    bl = np.sin(2 * np.pi * np.cumsum(np.linspace(165, 46, len(t))) / sr) * np.exp(-5.8 * t) * 0.65 + np.sin(2 * np.pi * 87.3 * t) * np.exp(-8.5 * t) * 0.26
    p_bl = TEMP_DIR / "sfx_blunder.wav"
    write_stereo_wav(p_bl, bl, bl)
    bank["blunder"] = p_bl

    t = np.linspace(0, 0.95, int(sr * 0.95), endpoint=False)
    sub = np.sin(2 * np.pi * np.cumsum(np.linspace(130, 44, len(t))) / sr) * np.exp(-5.5 * t) * 0.46
    c_l = sub + (np.sin(2 * np.pi * 587.33 * t) * 0.26 + np.sin(2 * np.pi * 880.0 * t) * 0.24 + np.sin(2 * np.pi * 1174.66 * t) * 0.22) * np.exp(-3.2 * t)
    c_r = sub + (np.sin(2 * np.pi * 587.33 * t) * 0.22 + np.sin(2 * np.pi * 739.99 * t) * 0.20 + np.sin(2 * np.pi * 1174.66 * t) * 0.26) * np.exp(-3.2 * t)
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
    arp = (np.sin(2 * np.pi * f_arp * phase_8th) + 0.35 * np.sin(2 * np.pi * f_arp * 2 * phase_8th) * np.exp(-12 * phase_8th)) * pluck_env * 0.038

    bass_freqs = [73.42, 58.27, 49.00, 55.00]
    f_bass = np.choose((t / (beat * 4)).astype(int) % 4, bass_freqs)
    bass = np.sin(2 * np.pi * f_bass * t) * 0.050

    b_phase = np.mod(t, beat)
    kick = np.sin(2 * np.pi * (105 * np.exp(-22 * b_phase) + 44) * b_phase) * np.exp(-16 * b_phase) * 0.066

    rng = np.random.default_rng(99)
    hat_phase = np.mod(t + beat * 0.5, beat)
    hat = rng.normal(0, 1, n) * np.exp(-85 * hat_phase) * 0.016

    arp_r = np.roll(arp, int(0.014 * sr))
    left = bass + kick + arp + hat * 0.85
    right = bass + kick + arp_r + hat * 1.15
    fade_n = min(n, int(0.6 * sr))
    fade = np.ones(n)
    fade[-fade_n:] = np.linspace(1.0, 0.0, fade_n)
    write_stereo_wav(out_wav, left * fade, right * fade, sr)


# ---------------------------------------------------------------------------
# Main 60fps Sub-Pixel Episode Renderer
# ---------------------------------------------------------------------------

def render_episode(ep: dict, out_mp4: Path) -> Path:
    sq_internal = INTERNAL_BOARD_PX // 8
    sprites, pure_pieces, pure_shadows = load_piece_sprites(int(sq_internal * 0.88))

    flip = ep.get("hero_side") == "black"
    empty_base = build_empty_board_base(flip=flip)

    w_info = AVAILABLE_PLAYERS.get(ep.get("white_player", "witty_alien"), AVAILABLE_PLAYERS["witty_alien"])
    b_info = AVAILABLE_PLAYERS.get(ep.get("black_player", "horatio_caro"), AVAILABLE_PLAYERS["horatio_caro"])

    top_player = w_info if flip else b_info
    bot_player = b_info if flip else w_info

    top_av_small = prepare_circular_avatar(AVATARS_DIR / top_player["avatar"], 58)
    bot_av_small = prepare_circular_avatar(AVATARS_DIR / bot_player["avatar"], 58)
    top_av_big = prepare_circular_avatar(AVATARS_DIR / top_player["avatar"], 184)
    bot_av_big = prepare_circular_avatar(AVATARS_DIR / bot_player["avatar"], 184)

    top_vs_card = build_vs_card_sprite(top_player, top_av_big, is_hero=False)
    bot_vs_card = build_vs_card_sprite(bot_player, bot_av_big, is_hero=True)

    intro_raw_board = render_supersampled_board(empty_base, chess.Board(), None, 1.0, sprites, pure_pieces, pure_shadows, flip=flip)
    blurred_intro_board = intro_raw_board.resize((760, 760), resample=Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=10))
    blurred_intro_board.putalpha(65)

    sfx_bank = generate_studio_sfx()
    steps = ep["steps"]

    step_media = []
    for idx, st in enumerate(steps):
        is_dram = bool(st.get("badge") in ("!!", "??", "#") or st.get("is_vs_intro"))
        wav_p, words = asyncio.run(synth_step_with_words(st["narration"], is_dramatic=is_dram))
        aclip = AudioFileClip(str(wav_p))
        # Give the final climax / checkmate step 1.30 full seconds of visual breathing room so the video NEVER feels cut off!
        pad_tail = 1.30 if idx == len(steps) - 1 else (0.22 if st.get("is_vs_intro") else 0.14)
        dur = aclip.duration + pad_tail
        chunks = build_karaoke_chunks(words, st["narration"], aclip.duration)
        step_media.append({"clip": aclip, "dur": dur, "chunks": chunks})

    frames_written = 0
    total_audio_path = TEMP_DIR / "final_audio.wav"
    video_only_path = TEMP_DIR / "video_only.mp4"

    ffmpeg_cmd = [
        FFMPEG_BIN, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{WIDTH}x{HEIGHT}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-c:v", "libx264", "-preset", "medium", "-profile:v", "high", "-level", "4.2",
        "-b:v", "8500k", "-pix_fmt", "yuv420p",
        str(video_only_path),
    ]
    proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    audio_layers = []
    cur_time = 0.0
    live_board = chess.Board()

    # Continuous 60Hz springs across the entire video!
    zoom_spring = SmoothSpring(1.0, omega=6.6, zeta=0.95)
    fx_spring = SmoothSpring(0.5, omega=7.0, zeta=0.95)
    fy_spring = SmoothSpring(0.5, omega=7.0, zeta=0.95)
    eval_spring = SmoothSpring(0.50, omega=5.8, zeta=0.96)
    bot_turn_spring = SmoothSpring(0.0 if flip else 1.0, omega=10.0, zeta=1.0)
    glow_blend_spring = SmoothSpring(0.0, omega=7.5, zeta=1.0)
    active_glow_key = "neutral"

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
        n_frames = max(16, int(round(step_dur * FPS)))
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
                fr = render_vs_intro_frame(blurred_intro_board, top_vs_card, bot_vs_card, t_local, step_dur, active_chunk, accent)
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
        if target_zoom - zoom_spring.pos >= 0.20:
            audio_layers.append(AudioFileClip(str(sfx_bank["zoom"])).with_start(cur_time + 0.04))

        for si, (b_snap, mv, t0, t1) in enumerate(sub_moves):
            # Sync move impact thud right as the piece lands (~72% through its glide!)
            glide_dur = min(0.32, max(0.18, (t1 - t0) * 0.68))
            t_sfx = cur_time + t0 + glide_dur * 0.72
            is_cap = b_snap.is_capture(mv)
            b_after_sfx = b_snap.copy()
            b_after_sfx.push(mv)
            audio_layers.append(AudioFileClip(str(sfx_bank["capture" if is_cap else f"move_{move_counter % 2}"])).with_start(t_sfx))
            move_counter += 1

            if b_after_sfx.is_check() and not b_after_sfx.is_checkmate():
                audio_layers.append(AudioFileClip(str(sfx_bank["check"])).with_start(t_sfx + 0.03))
            if si == len(sub_moves) - 1 and st.get("badge"):
                b_type = st["badge"]
                if b_type == "!!":
                    audio_layers.append(AudioFileClip(str(sfx_bank["brilliant"])).with_start(t_sfx + 0.03))
                elif b_type == "??":
                    audio_layers.append(AudioFileClip(str(sfx_bank["blunder"])).with_start(t_sfx + 0.03))
                elif b_type == "#":
                    audio_layers.append(AudioFileClip(str(sfx_bank["mate"])).with_start(t_sfx + 0.02))

        f_sq = chess.parse_square(st.get("focus_sq", sub_moves[-1][1].uci()[2:4]))
        fx_px, fy_px = sq_xy(f_sq, INTERNAL_BOARD_PX // 8, flip=flip)
        target_fx, target_fy = fx_px / INTERNAL_BOARD_PX, fy_px / INTERNAL_BOARD_PX
        target_eval = float(st.get("eval_frac", 0.5))

        step_badge = st.get("badge")
        if step_badge in GLOW_CACHE:
            active_glow_key = step_badge

        top_mat = st.get("top_mat", st.get("caro_mat", ""))
        bot_mat = st.get("bot_mat", st.get("witty_mat", ""))
        pill_txt = sanitize_ascii_label(st.get("label", ""))

        # Smooth board entrance fade on the very first gameplay step after VS intro
        is_first_board_step = idx == 1

        for f in range(n_frames):
            t_local = f / FPS

            active_idx = 0
            for si, (_bs, _mv, t0, _t1) in enumerate(sub_moves):
                if t_local >= t0:
                    active_idx = si
            b_before, mv, sub_t0, sub_t1 = sub_moves[active_idx]

            # Silky 0.32s (~19-20 frames) piece glide window
            move_anim_dur = min(0.32, max(0.18, (sub_t1 - sub_t0) * 0.68))
            t_move = min(1.0, max(0.0, (t_local - sub_t0) / move_anim_dur))

            mover_is_bot = (b_before.turn == chess.BLACK) if flip else (b_before.turn == chess.WHITE)
            bot_blend = bot_turn_spring.step(1.0 if mover_is_bot else 0.0)

            check_sq = None
            if t_move >= 0.72:
                b_after = b_before.copy()
                b_after.push(mv)
                if b_after.is_check():
                    check_sq = b_after.king(b_after.turn)

            is_last_sub = active_idx == len(sub_moves) - 1
            badge_trigger_t = sub_t0 + move_anim_dur * 0.76
            badge = step_badge if (is_last_sub and t_local >= badge_trigger_t) else None
            badge_elapsed = max(0.0, t_local - badge_trigger_t) if badge else 0.0
            arrows = st.get("arrows") if (is_last_sub and t_move >= 0.65) else None

            hi_board = render_supersampled_board(
                empty_base, b_before, mv, t_move, sprites, pure_pieces, pure_shadows,
                flip=flip, badge=badge, badge_elapsed_sec=badge_elapsed, arrows=arrows, in_check_sq=check_sq,
            )

            # Advance continuous 60Hz camera & eval springs!
            if is_first_board_step and f == 0:
                # Subtle zoom- settle out of VS intro (1.06 -> 1.00)
                zoom_spring.pos = 1.06
            z_now = zoom_spring.step(target_zoom)
            fx_now = fx_spring.step(target_fx)
            fy_now = fy_spring.step(target_fy)
            ev_now = eval_spring.step(target_eval)
            g_blend = glow_blend_spring.step(1.0 if badge in GLOW_CACHE else 0.0)

            # Smooth damped impact impulse (no harsh integer sine rattle!)
            imp_y = 0.0
            if badge in ("!!", "??", "#") and 0.0 < badge_elapsed < 0.30:
                imp_y = 4.5 * math.exp(-14.0 * badge_elapsed) * math.sin(badge_elapsed * 42.0)

            framed_board = crop_and_frame_board_subpixel(hi_board, z_now, fx_now, fy_now)

            canvas = BASE_BG.copy().convert("RGBA")
            canvas.alpha_composite(GLOW_CACHE["neutral"])
            if g_blend > 0.01 and active_glow_key in GLOW_CACHE and active_glow_key != "neutral":
                g_img = GLOW_CACHE[active_glow_key].copy()
                r, g, b, a = g_img.split()
                a = a.point(lambda v: int(v * min(1.0, g_blend)))
                canvas.alpha_composite(Image.merge("RGBA", (r, g, b, a)))

            cdraw = ImageDraw.Draw(canvas)

            by_s = int(round(by + imp_y))
            cdraw.rounded_rectangle([bx - 6, by_s + 14, bx + DISPLAY_BOARD_PX + 6, by_s + DISPLAY_BOARD_PX + 26], radius=28, fill=(0, 0, 0, 165))
            cdraw.rounded_rectangle([bx, by_s + 9, bx + DISPLAY_BOARD_PX, by_s + DISPLAY_BOARD_PX + 11], radius=24, fill=(42, 54, 70, 255))
            canvas.alpha_composite(framed_board, (bx, by_s))

            draw_eval_bar_subpixel(canvas, gx, by, eval_w, DISPLAY_BOARD_PX, ev_now, str(st.get("eval_txt", "")), flip=flip)

            draw_player_bar(
                canvas, bx, by - 94, DISPLAY_BOARD_PX, top_av_small,
                top_player["name"], top_player["tag"], tuple(top_player["tag_color"]), top_player["subtitle"],
                tuple(top_player["tag_color"]), active_blend=1.0 - bot_blend, material_text=top_mat,
            )
            draw_player_bar(
                canvas, bx, by + DISPLAY_BOARD_PX + 20, DISPLAY_BOARD_PX, bot_av_small,
                bot_player["name"], bot_player["tag"], tuple(bot_player["tag_color"]), bot_player["subtitle"],
                tuple(bot_player["tag_color"]), active_blend=bot_blend, material_text=bot_mat,
            )

            active_chunk = sm["chunks"][-1]
            for ch in sm["chunks"]:
                if t_local <= ch["end"]:
                    active_chunk = ch
                    break
            draw_karaoke_caption_smooth(canvas, active_chunk, t_local, accent, center_y=252)

            pill_y = by + DISPLAY_BOARD_PX + 150
            pw = int(cdraw.textlength(pill_txt, font=pill_font)) + 54
            p_outline = (*BADGE_STYLES[badge]["ring"], 140) if badge in BADGE_STYLES else (255, 255, 255, 38)
            cdraw.rounded_rectangle([WIDTH // 2 - pw // 2, pill_y - 26, WIDTH // 2 + pw // 2, pill_y + 26], radius=26, fill=(22, 26, 38, 225), outline=p_outline, width=2)
            cdraw.text((WIDTH // 2, pill_y), pill_txt, font=pill_font, fill=(228, 234, 245, 248), anchor="mm")
            cdraw.text((WIDTH // 2, pill_y + 64), "@prim.echess", font=brand_font, fill=(142, 154, 176, 155), anchor="mm")

            proc.stdin.write(np.array(canvas.convert("RGB")).tobytes())
            frames_written += 1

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
        FFMPEG_BIN, "-y",
        "-i", str(video_only_path),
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
