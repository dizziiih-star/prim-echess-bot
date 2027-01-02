"""Render the current episode with the Remotion design, one file per platform.

Writes output/daily_reel_ig.mp4 (Follow), daily_reel_yt.mp4 (Subscribe) and daily_reel_tt.mp4.
The follow reminder and the website card are part of the picture, so add_cta.py and add_promo.py
are only needed for the old renderer, which run_daily.py falls back to when this fails.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
VIDEO = ROOT / "video"


def duration(mp4: Path) -> float:
    from add_cta import duration as probe
    return probe(mp4)


def render(episode: Path) -> None:
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx or not (VIDEO / "node_modules").exists():
        raise RuntimeError("Node.js or video/node_modules is missing")
    subprocess.run([sys.executable, str(VIDEO / "export_episode.py"), str(episode)], check=True, timeout=600)
    for platform in ("ig", "yt"):
        part = OUT / f"remotion_{platform}.mp4"
        props = OUT / f"props_{platform}.json"
        props.write_text(f'{{"platform": "{platform}"}}', encoding="utf-8")
        subprocess.run([npx, "remotion", "render", "Reel", str(part), f"--props={props}", "--log=error",
                        "--concurrency=100%"], cwd=VIDEO, check=True, timeout=1100)
        seconds = duration(part)
        if not 8 <= seconds <= 60:
            raise RuntimeError(f"unexpected video length {seconds:.1f}s")
    (OUT / "remotion_ig.mp4").replace(OUT / "daily_reel_ig.mp4")
    (OUT / "remotion_yt.mp4").replace(OUT / "daily_reel_yt.mp4")
    shutil.copyfile(OUT / "daily_reel_ig.mp4", OUT / "daily_reel_tt.mp4")


if __name__ == "__main__":
    render(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else OUT / "current_episode.json")
