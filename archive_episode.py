"""Uloží právě vygenerovanou epizodu do repa (episodes/RRRR-MM-DD_slug.json).

Spouští se ve workflow po publikaci videa. Když soubor chybí, jen tiše skončí.
"""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent
EPISODES_DIR = BASE_DIR / "episodes"


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:70] or "episode"


def archive(ep_json: Path | None = None, day: str | None = None) -> Path | None:
    ep_json = ep_json or (BASE_DIR / "output" / "current_episode.json")
    if not ep_json.exists():
        print(f"archive_episode: {ep_json} nenalezen, přeskakuji.")
        return None

    ep = json.loads(ep_json.read_text(encoding="utf-8"))
    title = str(ep.get("title", "episode"))
    day = day or os.environ.get("EPISODE_DATE") or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    EPISODES_DIR.mkdir(exist_ok=True)

    # Nikdy potichu nepřepisovat existující archiv ze stejného dne — přidat HHMMSS suffix pro audit v gitu.
    base_slug = slugify(title)
    out = EPISODES_DIR / f"{day}_{base_slug}.json"
    if out.exists():
        ts = datetime.now(timezone.utc).strftime("%H%M%S")
        out = EPISODES_DIR / f"{day}_{ts}_{base_slug}.json"
    out.write_text(json.dumps(ep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Archived episode -> {out}")
    return out


if __name__ == "__main__":
    archive()
