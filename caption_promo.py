"""Add a one-line workbook promo to the episode caption (output/current_episode.json).

Runs after rendering, before publishing. Safe: on any problem the caption is left as is.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EP = ROOT / "output" / "current_episode.json"
SITE = "https://primechess.github.io"


def main():
    ep = json.loads(EP.read_text(encoding="utf-8"))
    cap = ep.get("caption", "")
    if "Want to get better at chess" in cap:
        return
    line = f"📘 Want to get better at chess? This week's engine-checked workbook: link in bio ({SITE})"
    parts = cap.rsplit("\n\n#", 1)
    ep["caption"] = (parts[0] + "\n\n" + line + "\n\n#" + parts[1]) if len(parts) == 2 else (cap + "\n\n" + line)
    EP.write_text(json.dumps(ep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(ep["caption"])


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("caption promo skipped:", e)
