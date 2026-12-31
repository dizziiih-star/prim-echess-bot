"""Overlay a short Follow (Instagram/TikTok) or Subscribe (YouTube) call-to-action on a finished Reel.

Post-processing only: the renderer is not touched, the video keeps its length.
The CTA slides in over the empty lower part of the last ~2.6 s (final checkmate hold),
a cursor taps the button, it flips to "Following" / "Subscribed" with a soft click.

  python add_cta.py <in.mp4> <out.mp4> --kind follow|subscribe [--secs 2.6]
"""
from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "assets" / "fonts"
W, H, FPS = 1080, 1920, 60
ACC = (38, 194, 163)
RED = (230, 33, 23)
IG = [(254, 218, 117), (250, 126, 30), (214, 41, 118), (150, 47, 191), (79, 91, 213)]


def _find_media_bin(name: str) -> str:
    p = shutil.which(name)
    if p:
        return p
    winget_root = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_root.exists():
        exe = f"{name}.exe" if os.name == "nt" else name
        matches = list(winget_root.glob(f"Gyan.FFmpeg*/*/bin/{exe}"))
        if matches:
            return str(matches[0])
    return name


FFMPEG_BIN = _find_media_bin("ffmpeg")
FFPROBE_BIN = _find_media_bin("ffprobe")


def font(size, w="Black"):
    return ImageFont.truetype(str(FONTS / f"Montserrat-{w}.ttf"), size)


def ease_out_back(t, s=1.70158):
    t -= 1
    return t * t * ((s + 1) * t + s) + 1


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def gradient(w, h, cols):
    g = Image.new("RGB", (w, h))
    px = g.load()
    n = len(cols) - 1
    for x in range(w):
        f = x / max(1, w - 1) * n
        i = min(int(f), n - 1)
        t = f - i
        c = tuple(int(cols[i][k] + (cols[i + 1][k] - cols[i][k]) * t) for k in range(3))
        for y in range(h):
            px[x, y] = c
    return g


def draw_check(d, cx, cy, s, col, width):
    d.line([(cx - s * .5, cy), (cx - s * .12, cy + s * .38), (cx + s * .55, cy - s * .38)], fill=col, width=width, joint="curve")


def draw_bell(d, cx, cy, s, col):
    d.pieslice([cx - s * .5, cy - s * .55, cx + s * .5, cy + s * .45], 180, 360, fill=col)
    d.rectangle([cx - s * .5, cy - s * .05, cx + s * .5, cy + s * .3], fill=col)
    d.polygon([(cx - s * .62, cy + s * .38), (cx + s * .62, cy + s * .38), (cx + s * .5, cy + s * .22), (cx - s * .5, cy + s * .22)], fill=col)
    d.ellipse([cx - s * .14, cy + s * .38, cx + s * .14, cy + s * .62], fill=col)


def draw_cursor(img, x, y, scale=1.0, press=0.0):
    s = 46 * scale * (1 - .12 * press)
    pts = [(0, 0), (0, 1.0), (.27, .76), (.45, 1.15), (.6, 1.08), (.42, .7), (.78, .7)]
    poly = [(x + px * s, y + py * s) for px, py in pts]
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(a + 4, b + 6) for a, b in poly], fill=(0, 0, 0, 120))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(5)))
    d = ImageDraw.Draw(img)
    d.polygon(poly, fill=(255, 255, 255, 255), outline=(20, 20, 20, 255))
    if press > 0:
        r = 30 + 40 * press
        d.ellipse([x - r, y - r, x + r, y + r], outline=(255, 255, 255, int(160 * (1 - press))), width=4)


def frame(kind: str, t: float, total: float, avatar: Image.Image | None) -> Image.Image:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    t_in = clamp(t / .42)
    t_out = clamp((total - t) / .25)
    vis = min(t_in, t_out)
    if vis <= 0:
        return img
    tap_t = 1.25
    tapped = t >= tap_t
    press = clamp(1 - abs(t - tap_t) / .14) if abs(t - tap_t) < .14 else 0.0

    cw, ch = 960, 230
    y_off = (1 - ease_out_back(t_in)) * 260 + (1 - t_out) * 60
    cx, cy = W // 2, int(1700 + y_off)
    x0, y0 = cx - cw // 2, cy - ch // 2

    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([x0 + 4, y0 + 18, x0 + cw + 4, y0 + ch + 18], 46, fill=(0, 0, 0, 170))
    card.alpha_composite(sh.filter(ImageFilter.GaussianBlur(16)))
    cd.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], 46, fill=(16, 20, 30, 245), outline=(255, 255, 255, 34), width=2)

    # avatar ring
    ar = 72
    ax, ay = x0 + 40 + ar, cy
    if kind == "follow":
        ring = gradient(2 * ar + 12, 2 * ar + 12, IG).convert("RGBA")
        m = Image.new("L", ring.size, 0)
        ImageDraw.Draw(m).ellipse([0, 0, ring.size[0] - 1, ring.size[1] - 1], fill=255)
        card.paste(ring, (ax - ar - 6, ay - ar - 6), m)
    else:
        cd.ellipse([ax - ar - 6, ay - ar - 6, ax + ar + 6, ay + ar + 6], fill=RED)
    cd.ellipse([ax - ar, ay - ar, ax + ar, ay + ar], fill=(8, 9, 11, 255))
    if avatar is not None:
        av = avatar.resize((2 * ar - 10, 2 * ar - 10), Image.LANCZOS)
        am = Image.new("L", av.size, 0)
        ImageDraw.Draw(am).ellipse([0, 0, av.size[0] - 1, av.size[1] - 1], fill=255)
        card.paste(av, (ax - ar + 5, ay - ar + 5), am)
    else:
        cd.text((ax, ay - 4), "PC", font=font(58), fill=ACC, anchor="mm")

    tx = ax + ar + 34
    cd.text((tx, cy - 40), "@prim.echess", font=font(44, "Bold"), fill=(240, 244, 250), anchor="lm")
    sub = "Daily chess traps" if kind == "follow" else "Daily traps & tactics"
    cd.text((tx, cy + 22), sub, font=font(27, "SemiBold"), fill=(150, 160, 178), anchor="lm")

    # button
    bw, bh = 290, 92
    bx1, by0 = x0 + cw - 36, cy + 44
    bx0 = bx1 - bw
    pop = 1 + .08 * math.sin(clamp((t - tap_t) / .25) * math.pi) if tapped else 1 - .05 * press
    bwp, bhp = bw * pop, bh * pop
    bcx, bcy = (bx0 + bx1) / 2, by0 + bh / 2 - 44 - 20
    box = [bcx - bwp / 2, bcy - bhp / 2, bcx + bwp / 2, bcy + bhp / 2]
    if kind == "follow":
        if not tapped:
            btn = gradient(int(bwp), int(bhp), [(79, 91, 213), (214, 41, 118)]).convert("RGBA")
            bm = Image.new("L", btn.size, 0)
            ImageDraw.Draw(bm).rounded_rectangle([0, 0, btn.size[0] - 1, btn.size[1] - 1], 24, fill=255)
            card.paste(btn, (int(box[0]), int(box[1])), bm)
            cd.text((bcx, bcy), "Follow", font=font(38, "Bold"), fill="white", anchor="mm")
        else:
            cd.rounded_rectangle(box, 24, fill=(52, 58, 72, 255))
            cd.text((bcx + 18, bcy), "Following", font=font(32, "Bold"), fill="white", anchor="mm")
            draw_check(cd, bcx - 96, bcy, 24, (255, 255, 255), 6)
    else:
        if not tapped:
            cd.rounded_rectangle(box, 46, fill=RED)
            cd.text((bcx, bcy), "SUBSCRIBE", font=font(30, "Black"), fill="white", anchor="mm")
        else:
            cd.rounded_rectangle(box, 46, fill=(52, 58, 72, 255))
            cd.text((bcx + 22, bcy), "SUBSCRIBED", font=font(26, "Black"), fill=(220, 226, 236), anchor="mm")
            ring_t = clamp((t - tap_t - .15) / .5)
            bell_x, bell_y = box[0] + 40, bcy + 2
            ang = math.sin(ring_t * math.pi * 5) * 18 * (1 - ring_t)
            bell = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
            draw_bell(ImageDraw.Draw(bell), 40, 36, 34, (240, 244, 250, 255))
            bell = bell.rotate(ang, resample=Image.BICUBIC, center=(40, 14))
            card.alpha_composite(bell, (int(bell_x - 40), int(bell_y - 40)))

    if vis < 1:
        a = card.getchannel("A").point(lambda v: int(v * vis))
        card.putalpha(a)
    img.alpha_composite(card)

    # cursor: glides in to the button, taps, leaves
    if .45 < t < total - .2:
        k = clamp((t - .45) / (tap_t - .45))
        k = 1 - (1 - k) ** 3
        sx, sy = W * .82, H * 1.02
        ex, ey = bcx + 10, bcy + 8
        if t > tap_t + .35:
            k2 = clamp((t - tap_t - .35) / .5)
            ex, ey = ex + 140 * k2 ** 2, ey + 220 * k2 ** 2
        draw_cursor(img, sx + (ex - sx) * k, sy + (ey - sy) * k, 1.0, press)
    return img


def click_wav(path: Path, at: float, total: float, sr=44100):
    n = int(total * sr)
    y = np.zeros(n, dtype=np.float32)

    def add(t0, f, dur, amp):
        i0 = int(t0 * sr)
        tt = np.arange(int(dur * sr)) / sr
        s = amp * np.sin(2 * np.pi * f * tt) * np.exp(-tt * 38)
        y[i0:i0 + len(s)] += s[:max(0, n - i0)]
    add(.05, 660, .25, .22)          # slide-in pop
    add(.05, 990, .2, .10)
    add(at, 1800, .08, .35)          # tap
    add(at + .03, 1250, .2, .25)     # confirm
    add(at + .09, 1870, .25, .18)
    pcm = (np.clip(y, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def duration(p: Path) -> float:
    out = subprocess.run([FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def add_cta(src: Path, dst: Path, kind: str, secs: float = 2.6) -> Path:
    total = duration(src)
    start = max(0.0, total - secs)
    avatar_p = ROOT / "assets" / "avatars" / "prime_chess.png"
    avatar = Image.open(avatar_p).convert("RGBA") if avatar_p.exists() else None
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        n = int(secs * FPS)
        for i in range(n):
            frame(kind, i / FPS, secs, avatar).save(td / f"f{i:04d}.png", compress_level=1)
        click = td / "click.wav"
        click_wav(click, 1.25, secs)
        cmd = [FFMPEG_BIN, "-v", "error", "-y", "-i", str(src),
               "-framerate", str(FPS), "-i", str(td / "f%04d.png"), "-i", str(click),
               "-filter_complex",
               f"[1:v]setpts=PTS+{start:.3f}/TB[ov];[0:v][ov]overlay=0:0:eof_action=pass[v];"
               f"[2:a]adelay={int(start * 1000)}|{int(start * 1000)},volume=0.9[c];"
               f"[0:a][c]amix=inputs=2:duration=first:normalize=0[a]",
               "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)]
        subprocess.run(cmd, check=True)
    return dst


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--kind", choices=["follow", "subscribe"], required=True)
    ap.add_argument("--secs", type=float, default=2.6)
    a = ap.parse_args()
    print(add_cta(Path(a.src), Path(a.dst), a.kind, a.secs))
