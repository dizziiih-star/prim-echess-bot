"""Append a short workbook promo end card to a finished Reel/Short.

Post-processing only (renderer untouched). The last frame of the video is frozen,
blurred and darkened; on top: "WANT TO GET BETTER AT CHESS?", the cover of the latest
workbook, and a "LINK IN BIO" pill. A voice line is read with edge-tts (same voice as
the narration); if TTS fails the card still plays with a soft whoosh only.

  python add_promo.py <in.mp4> <out.mp4> --platform ig|yt|tt [--secs 3.6]
"""
from __future__ import annotations
import os

import argparse
import asyncio
import hashlib
import json
import math
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "assets" / "fonts"
CACHE_DIR = ROOT / "output" / "temp_cache_v6"
FISH_CIRCUIT_FILE = ROOT / "output" / ".fish_circuit_open"
W, H, FPS = 1080, 1920, 60
ACC = (38, 194, 163)
GOLD = (255, 196, 61)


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

LINES = {
    "ig": ("LINK IN BIO", "Want to get better at chess? Grab this week's workbook. Link's in my bio."),
    "tt": ("LINK IN BIO", "Want to get better at chess? Grab this week's workbook. Link's in my bio."),
    "yt": ("LINK ON MY CHANNEL", "Want to get better at chess? Grab this week's workbook. Link's on my channel."),
}


def font(size, w="Black"):
    return ImageFont.truetype(str(FONTS / f"Montserrat-{w}.ttf"), size)


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease_out_back(t, s=1.70158):
    t = clamp(t) - 1
    return t * t * ((s + 1) * t + s) + 1


def ease_out(t):
    return 1 - (1 - clamp(t)) ** 3


def duration(p: Path) -> float:
    out = subprocess.run([FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def latest_cover() -> Path | None:
    try:
        pubs = json.loads((ROOT / "drops" / "published.json").read_text(encoding="utf-8"))
        for d in reversed(pubs.get("drops", [])):
            p = ROOT / "drops" / "gumroad" / d["id"] / "cover.png"
            if p.exists():
                return p
    except Exception:
        pass
    return None


def text_center(d, y, s, f, fill, stroke=0, sfill=(0, 0, 0)):
    d.text((W // 2, y), s, font=f, fill=fill, anchor="mm", stroke_width=stroke, stroke_fill=sfill)


def build_layers(bg_frame: Path, platform: str):
    bg = Image.open(bg_frame).convert("RGB").resize((W, H))
    bg = bg.filter(ImageFilter.GaussianBlur(22))
    dark = Image.new("RGB", (W, H), (6, 8, 14))
    bg = Image.blend(bg, dark, 0.62).convert("RGBA")

    head = Image.new("RGBA", (W, 330), (0, 0, 0, 0))
    hd = ImageDraw.Draw(head)
    text_center(hd, 95, "WANT TO GET", font(92), (255, 255, 255), 6, (0, 0, 0))
    text_center(hd, 220, "BETTER AT CHESS?", font(92), GOLD, 6, (0, 0, 0))

    cover = None
    cp = latest_cover()
    if cp:
        c = Image.open(cp).convert("RGBA")
        cw = 860
        c = c.resize((cw, int(c.height * cw / c.width)), Image.LANCZOS)
        m = Image.new("L", c.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, c.width - 1, c.height - 1], 34, fill=255)
        c.putalpha(m)
        pad = 60
        cover = Image.new("RGBA", (c.width + 2 * pad, c.height + 2 * pad), (0, 0, 0, 0))
        sh = Image.new("RGBA", cover.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([pad, pad + 24, pad + c.width, pad + c.height + 24], 34, fill=(0, 0, 0, 200))
        cover.alpha_composite(sh.filter(ImageFilter.GaussianBlur(22)))
        ring = Image.new("RGBA", cover.size, (0, 0, 0, 0))
        ImageDraw.Draw(ring).rounded_rectangle([pad - 5, pad - 5, pad + c.width + 4, pad + c.height + 4], 38,
                                               outline=ACC + (255,), width=5)
        cover.alpha_composite(ring)
        cover.alpha_composite(c, (pad, pad))

    sub = Image.new("RGBA", (W, 90), (0, 0, 0, 0))
    text_center(ImageDraw.Draw(sub), 45, "New engine-checked workbook every week", font(38, "SemiBold"), (205, 214, 228))

    label = LINES[platform][0]
    f = font(60)
    tw = ImageDraw.Draw(sub).textlength(label, font=f)
    pw, ph = int(tw + 190), 130
    pill = Image.new("RGBA", (pw + 40, ph + 40), (0, 0, 0, 0))
    glow = Image.new("RGBA", pill.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).rounded_rectangle([20, 20, 20 + pw, 20 + ph], ph // 2, fill=ACC + (150,))
    pill.alpha_composite(glow.filter(ImageFilter.GaussianBlur(14)))
    pd = ImageDraw.Draw(pill)
    pd.rounded_rectangle([20, 20, 20 + pw, 20 + ph], ph // 2, fill=ACC + (255,))
    pd.text((20 + pw // 2 - 28, 20 + ph // 2), label, font=f, fill=(8, 18, 16), anchor="mm")
    # arrow pointing up (bio is at the top of the profile)
    ax, ay = 20 + pw - 70, 20 + ph // 2
    pd.polygon([(ax, ay - 30), (ax - 24, ay + 2), (ax - 9, ay + 2), (ax - 9, ay + 28), (ax + 9, ay + 28),
                (ax + 9, ay + 2), (ax + 24, ay + 2)], fill=(8, 18, 16))
    return bg, head, cover, sub, pill


def frame(t, total, layers):
    bg, head, cover, sub, pill = layers
    img = bg.copy()
    fade = clamp(t / .18)
    if fade < 1:
        # quick crossfade from the sharp last frame is done by ffmpeg xfade; here just ramp the overlay
        pass
    k = ease_out_back(t / .45)
    hy = int(150 - (1 - k) * 260)
    h = head
    if t < .45:
        a = head.getchannel("A").point(lambda v: int(v * clamp(t / .3)))
        h = head.copy()
        h.putalpha(a)
    img.alpha_composite(h, (0, hy))

    if cover is not None:
        kc = clamp((t - .25) / .55)
        s = .82 + .18 * ease_out_back(kc)
        ang = (1 - ease_out(kc)) * -7 + math.sin(t * 2.2) * .8
        c = cover.resize((int(cover.width * s), int(cover.height * s)), Image.BICUBIC).rotate(ang, Image.BICUBIC, expand=True)
        if kc < 1:
            c.putalpha(c.getchannel("A").point(lambda v: int(v * clamp(kc * 1.6))))
        cy = 900 + int((1 - ease_out(kc)) * 220)
        img.alpha_composite(c, (W // 2 - c.width // 2, cy - c.height // 2))

    ks = clamp((t - .7) / .35)
    if ks > 0:
        s2 = sub.copy()
        s2.putalpha(sub.getchannel("A").point(lambda v: int(v * ks)))
        img.alpha_composite(s2, (0, 1330 + int((1 - ease_out(ks)) * 30)))

    kp = clamp((t - .95) / .45)
    if kp > 0:
        pulse = 1 + .045 * math.sin(max(0, t - 1.4) * 2 * math.pi * 1.6) if t > 1.4 else ease_out_back(kp)
        p = pill.resize((max(1, int(pill.width * pulse)), max(1, int(pill.height * pulse))), Image.BICUBIC)
        img.alpha_composite(p, (W // 2 - p.width // 2, 1560 - p.height // 2))

    out = clamp((total - t) / .2)
    if out < 1:
        black = Image.new("RGBA", (W, H), (0, 0, 0, int(255 * (1 - out))))
        img.alpha_composite(black)
    return img.convert("RGB")


def whoosh_wav(path: Path, total: float, sr=44100):
    n = int(total * sr)
    rng = np.random.default_rng(7)
    noise = rng.standard_normal(n)
    env = np.zeros(n)
    m = int(.4 * sr)
    env[:m] = np.sin(np.linspace(0, np.pi, m)) ** 2
    sig = np.convolve(noise * env, np.ones(40) / 40, mode="same") * .25
    pcm = (np.clip(sig, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def _is_fish_circuit_open() -> bool:
    try:
        return FISH_CIRCUIT_FILE.exists() and (time.time() - FISH_CIRCUIT_FILE.stat().st_mtime) < 1200
    except OSError:
        return False


def _trip_fish_circuit() -> None:
    try:
        FISH_CIRCUIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        FISH_CIRCUIT_FILE.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass


def fish_tts(text: str, out_mp3: Path) -> bool:
    key = os.environ.get("FISH_API_KEY", "").strip()
    if not key or _is_fish_circuit_open():
        return False
    import re as _re, urllib.error, urllib.request
    voice_id = os.environ.get("FISH_VOICE_ID", "802e3bc2b27e49c2995d23ef70e6ac89")
    model_name = os.environ.get("FISH_MODEL", "s2.1-pro-free")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cdig = hashlib.md5(f"promo_fish:{voice_id}:{model_name}:{text}".encode("utf-8")).hexdigest()[:14]
    cached_mp3 = CACHE_DIR / f"promo_fish_{cdig}.mp3"
    if cached_mp3.exists() and cached_mp3.stat().st_size > 2000:
        out_mp3.write_bytes(cached_mp3.read_bytes())
        return True

    body = json.dumps({"text": text, "reference_id": voice_id, "format": "mp3"}).encode("utf-8")
    for attempt in range(2):
        try:
            req = urllib.request.Request("https://api.fish.audio/v1/tts", data=body, headers={
                "Authorization": "Bearer " + key, "Content-Type": "application/json",
                "model": model_name})
            data = urllib.request.urlopen(req, timeout=12).read()
            if len(data) > 2000:
                cached_mp3.write_bytes(data)
                out_mp3.write_bytes(data)
                return True
        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="replace")
            m_free = _re.search(r"model:\s*([a-zA-Z0-9._-]*free[a-zA-Z0-9._-]*)", err_body)
            if he.code == 402 and m_free and m_free.group(1) != model_name:
                model_name = m_free.group(1)
                continue
            print(f"Fish promo TTS HTTP {he.code}: {err_body[:160]}")
        except Exception as e:
            print("Fish promo TTS attempt failed:", e)
        if attempt == 0:
            time.sleep(1.0)
    _trip_fish_circuit()
    return False


def tts(text: str, out_mp3: Path) -> bool:
    if fish_tts(text, out_mp3):
        return True
    try:
        import edge_tts
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        edig = hashlib.md5(f"promo_edge:GuyNeural:{text}".encode("utf-8")).hexdigest()[:14]
        cached_edge = CACHE_DIR / f"promo_edge_{edig}.mp3"
        if cached_edge.exists() and cached_edge.stat().st_size > 1000:
            out_mp3.write_bytes(cached_edge.read_bytes())
            return True

        async def go():
            await edge_tts.Communicate(text, "en-US-GuyNeural", rate="+8%").save(str(out_mp3))
        asyncio.run(go())
        if out_mp3.exists() and out_mp3.stat().st_size > 1000:
            cached_edge.write_bytes(out_mp3.read_bytes())
            return True
        return False
    except Exception as e:
        print("TTS failed, promo without voice:", e)
        return False


def add_promo(src: Path, dst: Path, platform: str, secs: float = 3.6) -> Path:
    total_src = duration(src)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        last = td / "last.png"
        subprocess.run([FFMPEG_BIN, "-v", "error", "-y", "-sseof", "-0.1", "-i", str(src), "-frames:v", "1",
                        "-update", "1", str(last)], check=True)
        voice = td / "voice.mp3"
        has_voice = tts(LINES[platform][1], voice)
        if has_voice:
            secs = max(secs, duration(voice) + .55)
        layers = build_layers(last, platform)
        n = int(secs * FPS)
        for i in range(n):
            frame(i / FPS, secs, layers).save(td / f"p{i:04d}.png", compress_level=1)
        wh = td / "whoosh.wav"
        whoosh_wav(wh, secs)
        seg = td / "seg.mp4"
        inputs = ["-framerate", str(FPS), "-i", str(td / "p%04d.png"), "-i", str(wh)]
        if has_voice:
            inputs += ["-i", str(voice)]
            amix = ("[1:a]aresample=44100,volume=0.7[w];[2:a]aresample=44100,adelay=250|250,volume=1.25[v];"
                    "[w][v]amix=inputs=2:duration=longest:normalize=0,apad[a]")
        else:
            amix = "[1:a]aresample=44100,apad[a]"
        subprocess.run([FFMPEG_BIN, "-v", "error", "-y", *inputs, "-filter_complex", amix + ";[0:v]format=yuv420p[v]",
                        "-map", "[v]", "-map", "[a]", "-t", f"{secs:.3f}", "-r", str(FPS),
                        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-c:a", "aac", "-ar", "44100",
                        "-ac", "2", "-b:a", "192k", str(seg)], check=True)
        xf = .25
        off = max(0.0, total_src - xf)
        subprocess.run([FFMPEG_BIN, "-v", "error", "-y", "-i", str(src), "-i", str(seg), "-filter_complex",
                        f"[0:v]fps={FPS},format=yuv420p,settb=AVTB[a0];[1:v]fps={FPS},format=yuv420p,settb=AVTB[b0];"
                        f"[a0][b0]xfade=transition=fade:duration={xf}:offset={off:.3f}[v];"
                        f"[0:a]aresample=44100,aformat=channel_layouts=stereo[x];[1:a]aformat=channel_layouts=stereo[y];"
                        f"[x][y]acrossfade=d={xf}[a]",
                        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)],
                       check=True)
    return dst


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--platform", choices=["ig", "yt", "tt"], required=True)
    ap.add_argument("--secs", type=float, default=3.6)
    a = ap.parse_args()
    print(add_promo(Path(a.src), Path(a.dst), a.platform, a.secs))
