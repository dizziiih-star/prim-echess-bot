"""Learn from published videos: which format, hook and ending work, and try the better ones more often.

  python learning.py      # read stats/metrics.json, write stats/strategy.json and stats/REPORT.md

Each video is scored against the median of its own platform, so a good week does not favour
whatever happened to be posted then. Choices are made by Thompson sampling: an option with little
data keeps getting tried, an option with a clear lead is picked more often. Nothing else is changed
automatically; the look and the code stay as they are.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import random
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent
METRICS = ROOT / "stats" / "metrics.json"
STRATEGY = ROOT / "stats" / "strategy.json"
REPORT = ROOT / "stats" / "REPORT.md"

HOOK_STYLES = {
    "challenge": "CHALLENGE. Dare the viewer to find one concrete thing in this position.",
    "danger": "DANGER. Say that the normal-looking move on the board has already lost the game.",
    "payoff": "PAYOFF. Say bluntly what you give up and what you get for it.",
}
# shown to the script writer as a direction; the generator refuses a hook that copies one of them
HOOK_EXAMPLES = {
    "challenge": ["One move wins here. Which one?", "Your rook is hanging. Save it or use it?"],
    "danger": ["He castled. That was the mistake.", "This pawn grab costs a queen."],
    "payoff": ["Lose the queen, win the game.", "Two rooks for one checkmate."],
}
OPTIONS = {
    "format": ["TACTICAL_PUZZLE", "OPENING_TRAP", "GM_LEGEND", "BLUNDER_PUNISH"],
    "hook_style": list(HOOK_STYLES),
    "outro": ["card", "strip"],
}
MIN_AGE_HOURS = 40   # younger videos are still collecting views
PRIOR = 6            # how many average videos every option starts with
MIN_VIDEOS = 8       # below this nothing is called a winner


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _old_enough(row: dict, now: dt.datetime) -> bool:
    try:
        published = dt.datetime.fromisoformat(str(row["published"]).replace("Z", "+00:00").replace("+0000", "+00:00"))
    except (KeyError, ValueError):
        return False
    return now - published >= dt.timedelta(hours=MIN_AGE_HOURS)


def scored_videos(data: dict, now: dt.datetime | None = None) -> list[dict]:
    """score 0 = typical video of that platform, +0.7 = about twice as good, -0.7 = half."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = []
    for platform in ("instagram", "youtube"):
        rows = [r for r in data.get(platform, {}).values() if r.get("views") and r.get("episode") and _old_enough(r, now)]
        if len(rows) < 3:
            continue
        # compare with neighbours in time: the channel's reach drifts over the weeks
        rows.sort(key=lambda r: r["published"])
        for i, r in enumerate(rows):
            near = rows[max(0, i - 10):i + 11]
            parts = [math.log(r["views"] / statistics.median(x["views"] for x in near))]
            keep = "averageViewPercentage" if platform == "youtube" else "ig_reels_avg_watch_time"
            kept = [x[keep] for x in near if x.get(keep)]
            if r.get(keep) and len(kept) >= 3:
                # holding attention is what we control, so it counts double
                parts += [2 * math.log(r[keep] / statistics.median(kept))] * 2
            out.append(dict(r, platform=platform, score=max(-1.5, min(1.5, statistics.mean(parts)))))
    return out


def learn(videos: list[dict]) -> dict:
    spread = statistics.pstdev([v["score"] for v in videos]) if len(videos) > 1 else 0.5
    spread = max(0.25, spread)
    result = {}
    for name, options in OPTIONS.items():
        result[name] = {}
        for o in options:
            scores = [v["score"] for v in videos if v.get(name) == o]
            n = len(scores)
            result[name][o] = {"n": n, "mean": round(sum(scores) / (n + PRIOR), 3),
                               "sd": round(spread / math.sqrt(n + PRIOR), 3)}
    return result


def choose(name: str, avoid: set[str] = frozenset()) -> str | None:
    """Pick an option for the next video. None when there is no strategy file yet."""
    table = _load(STRATEGY).get("options", {}).get(name)
    options = [o for o in OPTIONS[name] if o not in avoid]
    if not table or not options:
        return random.choice(options) if options and name != "format" else None
    return max(options, key=lambda o: random.gauss(table.get(o, {}).get("mean", 0), table.get(o, {}).get("sd", 0.3)))


def hook_examples() -> str:
    """Best and worst first sentences so far, as guidance for the script prompt."""
    hooks = _load(STRATEGY).get("hooks") or {}
    if not hooks.get("best"):
        return ""
    line = lambda items: " | ".join(f'"{h}"' for h in items)
    return (f"   - Our hooks that held viewers (learn the pattern, do not copy): {line(hooks['best'])}\n"
            f"   - Our hooks that lost viewers (avoid the pattern): {line(hooks['worst'])}\n")


LABELS = {"TACTICAL_PUZZLE": "hádanky", "OPENING_TRAP": "pasti v zahájení", "GM_LEGEND": "partie velmistrů",
          "BLUNDER_PUNISH": "trestání chyb", "challenge": "výzva", "danger": "varování", "payoff": "slib výsledku",
          "card": "celá karta s webem", "strip": "jen krátký pruh s webem"}
TITLES = {"format": "Typ videa", "hook_style": "První věta", "outro": "Konec videa"}


def report(videos: list[dict], options: dict) -> str:
    out = ["# Co se kanál naučil", "", f"Aktualizováno {dt.date.today():%d. %m. %Y}, hodnoceno {len(videos)} videí "
           f"starších než {MIN_AGE_HOURS} hodin.", ""]
    for name, table in options.items():
        out += [f"## {TITLES[name]}", "", "| Varianta | Videí | Proti průměru |", "|---|---|---|"]
        for o, r in sorted(table.items(), key=lambda kv: -kv[1]["mean"]):
            out.append(f"| {LABELS[o]} | {r['n']} | {100 * (math.exp(r['mean']) - 1):+.0f} % |")
        ranked = sorted(table.values(), key=lambda r: -r["mean"])
        clear = ranked[0]["n"] >= MIN_VIDEOS and ranked[1]["n"] >= MIN_VIDEOS and \
            ranked[0]["mean"] - ranked[1]["mean"] > 2 * math.hypot(ranked[0]["sd"], ranked[1]["sd"])
        out += ["", "Rozdíl je průkazný." if clear else "Zatím to může být náhoda, zkouší se dál všechno.", ""]
    ranked_videos = sorted(videos, key=lambda v: -v["score"])
    if len(videos) >= 6:
        for title, rows in (("Nejlepší videa", ranked_videos[:5]), ("Nejslabší videa", ranked_videos[-5:][::-1])):
            out += [f"## {title}", ""] + [f"- {v['views']} zhlédnutí ({v['platform']}): „{v.get('hook', '')}“" for v in rows] + [""]
    return "\n".join(out)


def main() -> None:
    videos = scored_videos(_load(METRICS))
    options = learn(videos)
    ranked = sorted((v for v in videos if v.get("hook")), key=lambda v: -v["score"])
    unique = list(dict.fromkeys(v["hook"] for v in ranked))
    hooks = {"best": unique[:4], "worst": unique[-4:]} if len(unique) >= 2 * MIN_VIDEOS else {}
    STRATEGY.parent.mkdir(exist_ok=True)
    STRATEGY.write_text(json.dumps({"updated": dt.date.today().isoformat(), "videos": len(videos), "options": options,
                                    "hooks": hooks}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    REPORT.write_text(report(videos, options), encoding="utf-8")
    print(REPORT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
