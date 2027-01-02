"""Which voice reads the videos: voice.json, with environment variables on top.

engine "edge" is Microsoft's free read-aloud voice. engine "fish" is Fish Audio; it needs FISH_API_KEY
and prepaid API credit, and falls back to "edge" when a request fails. Never set fish_model to a "-free"
model: Fish only allows those for non-commercial use.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

_ENV = {"engine": "NARRATOR", "edge_voice": "NARRATOR_VOICE", "edge_rate": "NARRATOR_RATE",
        "fish_voice": "FISH_VOICE_ID", "fish_model": "FISH_MODEL"}


def voice() -> dict:
    cfg = json.loads((Path(__file__).resolve().parent / "voice.json").read_text(encoding="utf-8"))
    return {key: os.environ.get(env) or cfg[key] for key, env in _ENV.items()}


def fish_enabled() -> bool:
    return voice()["engine"] == "fish" and bool(os.environ.get("FISH_API_KEY", "").strip())
