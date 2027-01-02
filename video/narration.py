"""One continuous voice take for the whole script, cut into scenes at the pauses between sentences.

Reading every sentence separately made the intonation restart each time; a single take keeps it natural.
edge-tts also returns the exact time of every word, so captions need no guessing.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

import numpy as np

from voice_config import fish_enabled, voice as voice_settings

CFG = voice_settings()
VOICES = [CFG["edge_voice"], "en-US-AndrewMultilingualNeural", "en-US-BrianMultilingualNeural", "en-US-GuyNeural"]
RATE = CFG["edge_rate"]
SR = 44100
LEAD, TAIL = 0.05, 0.12  # silence kept around the words of each scene


def _plain(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


async def _stream(text: str, voice: str) -> tuple[bytes, list[dict]]:
    import edge_tts
    audio, words = bytearray(), []
    async for ch in edge_tts.Communicate(text, voice, rate=RATE, boundary="WordBoundary").stream():
        if ch["type"] == "audio":
            audio.extend(ch["data"])
        elif ch["type"] == "WordBoundary":
            at = ch["offset"] / 1e7
            words.append({"text": ch["text"], "start": at, "end": at + ch["duration"] / 1e7})
    if not audio or not words:
        raise RuntimeError("empty audio")
    return bytes(audio), words


def _fish_take(text: str, cache: Path) -> tuple[Path, list[dict]]:
    """One Fish Audio take. `text` may carry [delivery] tags; they shape the voice and are not spoken."""
    key = hashlib.md5(f"fish|{CFG['fish_voice']}|{CFG['fish_model']}|{text}".encode()).hexdigest()[:16]
    mp3, meta = cache / f"take_{key}.mp3", cache / f"take_{key}.json"
    if mp3.exists() and meta.exists():
        return mp3, json.loads(meta.read_text(encoding="utf-8"))
    body = json.dumps({"text": text, "reference_id": CFG["fish_voice"], "format": "mp3", "latency": "normal"}).encode()
    req = urllib.request.Request(
        "https://api.fish.audio/v1/tts/stream/with-timestamp", data=body,
        headers={"Authorization": f"Bearer {os.environ['FISH_API_KEY'].strip()}", "Content-Type": "application/json",
                 "model": CFG["fish_model"]})
    audio, parts = bytearray(), {}
    deadline = time.monotonic() + 120
    with urllib.request.urlopen(req, timeout=45) as r:
        for line in r:  # server-sent events
            if time.monotonic() > deadline:
                raise TimeoutError("Fish Audio is too slow")
            if not line.startswith(b"data:"):
                continue
            event = json.loads(line[5:])
            audio.extend(base64.b64decode(event.get("audio_base64") or ""))
            if event.get("alignment"):  # a later event for the same chunk replaces the earlier one
                parts[event.get("chunk_seq", 0)] = (event.get("chunk_audio_offset_sec") or 0, event["alignment"]["segments"])
    words = [{"text": s["text"], "start": off + s["start"], "end": off + s["end"]}
             for k in sorted(parts) for off, segments in [parts[k]] for s in segments]
    if not audio or not words:
        raise RuntimeError("empty audio")
    mp3.write_bytes(bytes(audio))
    meta.write_text(json.dumps(words), encoding="utf-8")
    return mp3, words


def _take(text: str, cache: Path) -> tuple[Path, list[dict]]:
    last: Exception | None = None
    for voice in dict.fromkeys(VOICES):
        key = hashlib.md5(f"{voice}|{RATE}|{text}".encode()).hexdigest()[:16]
        mp3, meta = cache / f"take_{key}.mp3", cache / f"take_{key}.json"
        if mp3.exists() and meta.exists():
            return mp3, json.loads(meta.read_text(encoding="utf-8"))
        for attempt in range(3):
            try:
                # the service sometimes never answers; without a limit the whole job would hang
                audio, words = asyncio.run(asyncio.wait_for(_stream(text, voice), 45 + len(text) // 20))
                mp3.write_bytes(audio)
                meta.write_text(json.dumps(words), encoding="utf-8")
                return mp3, words
            except Exception as e:  # noqa: BLE001 - network service, try again and then the next voice
                last = e
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"No voice available: {last}")


def _align(tokens: list[str], words: list[dict]) -> list[tuple[float, float]]:
    """Time of every written token, matched by position in the spoken characters."""
    starts, chars = [], 0
    for w in words:
        starts.append((chars, chars + len(_plain(w["text"])), w))
        chars += len(_plain(w["text"]))
    total = sum(len(_plain(t)) for t in tokens)
    if total == 0 or abs(total - chars) > 0.15 * total:
        raise RuntimeError("voice and script do not line up")
    out, pos, scale = [], 0, chars / total
    for t in tokens:
        a, b = pos * scale, (pos + len(_plain(t))) * scale
        hit = [w for s, e, w in starts if e > a + 0.01 and s < b - 0.01]
        out.append((hit[0]["start"], hit[-1]["end"]) if hit else (out[-1][1], out[-1][1]) if out else (0.0, 0.0))
        pos += len(_plain(t))
    return out


def narrate(lines: list[str], cache: Path, ffmpeg: str, tags: list[str] | None = None) -> list[dict]:
    """[{audio: float32 stereo array, duration, words: [{disp, start, end}]}], one entry per line.

    `tags` are delivery hints such as "[curious]", one per line; only Fish Audio uses them.
    """
    cache.mkdir(parents=True, exist_ok=True)
    lines = [" ".join(l.split()) for l in lines]
    tokens = [(i, t) for i, l in enumerate(lines) for t in l.split() if _plain(t)]
    mp3 = None
    if fish_enabled():
        try:
            mp3, words = _fish_take(" ".join(f"{t} {l}" for t, l in zip(tags or [""] * len(lines), lines)).strip(), cache)
            times = _align([t for _, t in tokens], words)
        except Exception as e:  # noqa: BLE001 - no credit, bad key or network: the free voice still works
            print(f"Fish Audio not used ({e}); reading with {VOICES[0]}.")
            mp3 = None
    if mp3 is None:
        mp3, words = _take(" ".join(lines), cache)
        times = _align([t for _, t in tokens], words)
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(mp3), "-af",
                          "highpass=f=70,acompressor=threshold=-20dB:ratio=2:attack=8:release=120:makeup=1.3",
                          "-f", "f32le", "-ar", str(SR), "-ac", "2", "-"], capture_output=True, check=True).stdout
    pcm = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)
    per_line: list[list[dict]] = [[] for _ in lines]
    for (i, t), (a, b) in zip(tokens, times):
        per_line[i].append({"disp": t, "start": a, "end": b})
    out = []
    for i, ws in enumerate(per_line):
        prev_end = per_line[i - 1][-1]["end"] if i else 0.0
        next_start = per_line[i + 1][0]["start"] if i + 1 < len(per_line) else len(pcm) / SR
        a = max((prev_end + ws[0]["start"]) / 2 if i else 0.0, ws[0]["start"] - LEAD)
        b = min((ws[-1]["end"] + next_start) / 2 if i + 1 < len(per_line) else next_start, ws[-1]["end"] + TAIL)
        clip = pcm[int(a * SR):int(b * SR)].copy()
        n = min(len(clip) // 2, int(0.008 * SR))  # short fades so the cuts never click
        if n:
            ramp = np.linspace(0, 1, n, dtype=np.float32)[:, None]
            clip[:n] *= ramp
            clip[-n:] *= ramp[::-1]
        out.append({"audio": clip, "duration": len(clip) / SR,
                    "words": [dict(w, start=w["start"] - a, end=w["end"] - a) for w in ws]})
    return out
