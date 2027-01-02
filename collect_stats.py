"""Collect Reels / Shorts performance into stats/metrics.json. Read-only towards Instagram and YouTube.

  python collect_stats.py            # collect (needs IG_* and/or YT_* env vars), then print the report
  python collect_stats.py --report   # only print the report from the saved file

Instagram needs a token with instagram_manage_insights. YouTube needs a refresh token with the
youtube.readonly and yt-analytics.readonly scopes (run auth_youtube.py again) and the
YouTube Analytics API enabled in the Google Cloud project. A missing platform is skipped.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "stats" / "metrics.json"
YT_CHANNEL = "UCVL8MldAondp7fnjMBsANSw"  # @Prim.echess
GRAPH = "https://graph.facebook.com/v22.0"
IG_METRICS = ["views", "reach", "saved", "shares", "ig_reels_avg_watch_time", "reels_skip_rate"]


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def load_episodes() -> list[dict]:
    out = []
    for p in sorted((ROOT / "episodes").glob("*.json")):
        try:
            ep = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        steps = ep.get("steps") or [{}]
        out.append({
            "file": p.name,
            "day": p.name[:10],
            "caption_key": norm(str(ep.get("caption", "")).split("\n")[0]),
            "titles": [t for t in (norm(ep.get("shorts_title", "")), norm(ep.get("title", ""))) if t],
            # the variables we later compare videos by
            "tags": {
                "format": ep.get("format"),
                "hook": steps[0].get("narration", ""),
                "words": sum(len(str(s.get("narration", "")).split()) for s in steps),
                "steps": len(steps),
                **(ep.get("experiment") or {}),
            },
        })
    return out


def match_episode(episodes: list[dict], caption: str = "", title: str = "", published: str = "") -> dict | None:
    """The episode a post was made from. Similar titles repeat, so the one closest in time wins."""
    cap = norm(caption.split("\n")[0]) if caption else ""
    ttl = norm(re.sub(r"#\w+", "", title))
    # YouTube titles may be cut to 100 characters, so compare by prefix
    hits = [ep for ep in episodes if (cap and ep["caption_key"] == cap)
            or (ttl and any(t.startswith(ttl) or ttl.startswith(t) for t in ep["titles"]))]
    if not hits:
        return None
    try:
        day = dt.date.fromisoformat(str(published)[:10])
        return min(reversed(hits), key=lambda ep: abs((dt.date.fromisoformat(ep["day"]) - day).days))
    except ValueError:
        return hits[-1]


def _get(url: str, **kw) -> dict:
    r = requests.get(url, timeout=30, **kw)
    if not r.ok:
        # never include the URL: it carries the access token
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


def collect_instagram(episodes: list[dict]) -> dict:
    token, user = os.environ["IG_ACCESS_TOKEN"].strip(), os.environ["IG_USER_ID"].strip()
    media = _get(f"{GRAPH}/{user}/media", params={
        "fields": "id,caption,timestamp,permalink,media_product_type,like_count,comments_count",
        "limit": 100, "access_token": token}).get("data", [])
    rows, metrics, warned = {}, list(IG_METRICS), False
    for m in media:
        if m.get("media_product_type") != "REELS":
            continue
        row = {"published": m.get("timestamp"), "url": m.get("permalink"),
               "likes": m.get("like_count"), "comments": m.get("comments_count")}
        try:
            data = _get(f"{GRAPH}/{m['id']}/insights",
                        params={"metric": ",".join(metrics), "access_token": token})
            for d in data.get("data", []):
                row[d["name"]] = d["values"][0]["value"]
        except RuntimeError as e:
            if not warned:
                print(f"Instagram insights unavailable: {e}")
                warned = True
        ep = match_episode(episodes, caption=m.get("caption", ""), published=m.get("timestamp", ""))
        if ep:
            row.update(episode=ep["file"], **ep["tags"])
        rows[m["id"]] = row
    return rows


def collect_youtube(episodes: list[dict]) -> dict:
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": os.environ["YT_CLIENT_ID"].strip(),
        "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
        "refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(),
        "grant_type": "refresh_token"})
    if not r.ok:
        raise RuntimeError(f"token refresh HTTP {r.status_code}: {r.text[:200]}")
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    report = _get("https://youtubeanalytics.googleapis.com/v2/reports", headers=auth, params={
        "ids": "channel==MINE", "dimensions": "video", "sort": "-views", "maxResults": 200,
        "startDate": "2026-01-01", "endDate": dt.date.today().isoformat(),
        "metrics": "views,averageViewPercentage,averageViewDuration,likes,comments,shares,subscribersGained"})
    names = [c["name"] for c in report.get("columnHeaders", [])]
    rows = {row[0]: dict(zip(names[1:], row[1:])) for row in report.get("rows", [])}
    ids = list(rows)
    for i in range(0, len(ids), 50):
        info = _get("https://www.googleapis.com/youtube/v3/videos", headers=auth,
                    params={"part": "snippet", "id": ",".join(ids[i:i + 50])})
        for item in info.get("items", []):
            sn, row = item["snippet"], rows[item["id"]]
            row.update(published=sn["publishedAt"], url=f"https://youtube.com/shorts/{item['id']}")
            ep = match_episode(episodes, title=sn["title"], published=sn["publishedAt"])
            if ep:
                row.update(episode=ep["file"], **ep["tags"])
    return rows


def collect_youtube_public(episodes: list[dict]) -> dict:
    """Views of the 15 newest uploads from YouTube's public feed. Needs no sign-in."""
    r = requests.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": YT_CHANNEL}, timeout=30)
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom", "m": "http://search.yahoo.com/mrss/", "y": "http://www.youtube.com/xml/schemas/2015"}
    rows = {}
    for e in ET.fromstring(r.content).findall("a:entry", ns):
        vid = e.findtext("y:videoId", namespaces=ns)
        stats, rating = e.find(".//m:statistics", ns), e.find(".//m:starRating", ns)
        row = {"published": e.findtext("a:published", namespaces=ns), "url": f"https://youtube.com/shorts/{vid}"}
        if stats is not None:
            row["views"] = int(stats.get("views", 0))
        if rating is not None:
            row["likes"] = int(rating.get("count", 0))
        ep = match_episode(episodes, title=e.findtext("a:title", default="", namespaces=ns), published=row["published"])
        if ep:
            row.update(episode=ep["file"], **ep["tags"])
        rows[vid] = row
    return rows


def report(data: dict) -> None:
    for platform, extra in (("instagram", "reels_skip_rate"), ("youtube", "averageViewPercentage")):
        rows = [r for r in data.get(platform, {}).values() if r.get("views") is not None]
        if not rows:
            print(f"{platform}: no data yet")
            continue
        print(f"{platform}: {len(rows)} videos")
        for fmt in sorted({str(r.get("format")) for r in rows}):
            group = [r for r in rows if str(r.get("format")) == fmt]
            other = [r[extra] for r in group if r.get(extra) is not None]
            line = f"  {fmt:16} n={len(group):<3} median views={statistics.median(r['views'] for r in group):.0f}"
            if other:
                line += f"  median {extra}={statistics.median(other):.1f}"
            if len(group) < 10:
                line += "  (too few to conclude anything)"
            print(line)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    if not args.report:
        episodes, collected = load_episodes(), 0
        for platform, key, fn in (("instagram", "IG_ACCESS_TOKEN", collect_instagram),
                                  ("youtube", "", collect_youtube_public),
                                  ("youtube", "YT_REFRESH_TOKEN", collect_youtube)):
            if key and not os.environ.get(key, "").strip():
                print(f"{platform}: {key} not set, skipped")
                continue
            try:
                rows = fn(episodes)
            except Exception as e:  # noqa: BLE001 - one platform must not block the other
                print(f"{platform} failed: {e}")
                continue
            store = data.setdefault(platform, {})
            for vid, row in rows.items():
                store[vid] = {**store.get(vid, {}), **row}  # keep older values if a metric drops out
            collected += 1
        if not collected:
            raise SystemExit("No platform could be collected.")
        data["updatedAt"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    report(data)


if __name__ == "__main__":
    main()
