"""Opening traps and grandmaster finishes taken from real Lichess games.

  .venv/Scripts/python.exe build_game_bank.py data/lichess/lichess_db_puzzle.csv.zst

Candidates come from the Lichess puzzle database (CC0), the moves before the position from the public
Lichess API. Writes puzzles/openings.json and puzzles/masters.json. Every line is replayed and checked
with Stockfish before it is kept. Run by hand when a fresh bank is wanted; needs the `zstandard` package.
"""
from __future__ import annotations

import collections
import csv
import io
import json
import multiprocessing
import random
import re
import sys
import time
import urllib.request
from pathlib import Path

import chess

import check_mistakes

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "lichess"
API = "https://lichess.org/api"
AGENT = {"User-Agent": "chess-puzzle-videos"}
PER_FAMILY = 14
MAX_OPENINGS = 700  # checked lines; about a year of videos


def scan(src: Path) -> tuple[list[dict], list[dict]]:
    import zstandard
    openings, masters = [], []
    with open(src, "rb") as fh:
        rows = csv.DictReader(io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(fh), encoding="utf-8"))
        for r in rows:
            themes = r["Themes"].split()
            mate = "mateIn2" in themes or "mateIn3" in themes
            moves = r["Moves"].split()
            item = {"id": r["PuzzleId"], "fen": r["FEN"], "moves": moves, "rating": int(r["Rating"]),
                    "plays": int(r["NbPlays"]), "themes": themes, "url": r["GameUrl"],
                    "game": re.search(r"lichess\.org/(?:game/)?(\w{8})", r["GameUrl"]).group(1)}
            if mate and ("superGM" in themes or "masterVsMaster" in themes) and item["plays"] >= 300:
                masters.append(item)
            if not r["OpeningTags"] or item["plays"] < 500 or int(r["Popularity"]) < 88 or len(moves) not in (4, 6):
                continue
            if not 700 <= item["rating"] <= 1900 or not 4 <= int(r["FEN"].split()[5]) <= 8:
                continue
            if not mate:
                board = chess.Board(r["FEN"])
                for u in moves[:-1]:
                    board.push_uci(u)
                if board.piece_type_at(chess.parse_square(moves[-1][2:4])) != chess.QUEEN:
                    continue
            openings.append(dict(item, kind="mate" if mate else "queen", family=r["OpeningTags"].split()[0]))
    return openings, masters


def fetch(path: str, ids: list[str], store: Path, key: str) -> dict[str, dict]:
    """Bulk lookup on lichess.org, one request at a time as their API rules ask. Results are cached."""
    have = {}
    if store.exists():
        have = {(g := json.loads(line))[key]: g for line in store.read_text(encoding="utf-8").splitlines()}
    todo = [i for i in dict.fromkeys(ids) if i not in have]
    with open(store, "a", encoding="utf-8") as out:
        for n in range(0, len(todo), 300):
            req = urllib.request.Request(f"{API}/{path}", data=",".join(todo[n:n + 300]).encode(),
                                         headers={**AGENT, "Accept": "application/x-ndjson", "Content-Type": "text/plain"})
            with urllib.request.urlopen(req, timeout=180) as r:
                body = r.read().decode("utf-8")
            found = json.loads(body) if body.startswith("[") else [json.loads(x) for x in body.splitlines() if x.strip()]
            for g in found:
                have[g[key]] = g
                out.write(json.dumps(g, ensure_ascii=False) + "\n")
            print(f"   {path}: {min(n + 300, len(todo))}/{len(todo)}", flush=True)
            time.sleep(1.5)
    return have


def line_before(game: dict, fen: str) -> tuple[list[chess.Move], list[chess.Move]] | None:
    """(moves that lead to the puzzle position, moves played after it) from the real game."""
    board, wanted = chess.Board(), " ".join(fen.split()[:4])
    moves = []
    try:
        for san in game.get("moves", "").split():
            moves.append(board.parse_san(san))
            board.push(moves[-1])
    except ValueError:
        return None
    board = chess.Board()
    for i, mv in enumerate([None] + moves):
        if mv:
            board.push(mv)
        if board.epd().split(" hmvc")[0] == wanted or board.fen().split()[:2] == fen.split()[:2]:
            return moves[:i], moves[i:]
    return None


def openings_bank(candidates: list[dict], games: dict[str, dict]) -> list[dict]:
    out = []
    for c in candidates:
        game = games.get(c["game"])
        found = line_before(game, c["fen"]) if game and game.get("variant") == "standard" else None
        name = (game or {}).get("opening", {}).get("name")
        if not found or not name or not 6 <= len(found[0]) <= 15:
            continue
        out.append({"id": c["id"], "opening": name, "pre": [m.uci() for m in found[0]], "moves": c["moves"],
                    "kind": c["kind"], "rating": c["rating"], "plays": c["plays"], "themes": c["themes"], "url": c["url"]})
    return out


def masters_bank(candidates: list[dict], games: dict[str, dict], users: dict[str, dict]) -> list[dict]:
    out = []
    for c in candidates:
        game = games.get(c["game"])
        found = line_before(game, c["fen"]) if game and game.get("variant") == "standard" else None
        if not found or len(found[0]) < 4:
            continue
        hero = "black" if c["fen"].split()[1] == "w" else "white"
        side = {}
        for color in ("white", "black"):
            user = game["players"][color].get("user") or {}
            profile = (users.get(user.get("id", "")) or {}).get("profile") or {}
            # the name only when the player states it on their own public profile
            real = profile.get("realName") or " ".join(filter(None, (profile.get("firstName"), profile.get("lastName"))))
            side[color] = {"title": user.get("title", ""), "handle": user.get("name", ""), "name": " ".join(real.split())}
        played = [m.uci() for m in found[1][:len(c["moves"])]]
        if side[hero]["title"] != "GM" or game.get("winner") != hero or played[:2] != c["moves"][:2]:
            continue  # only combinations a grandmaster really played and won with
        before = chess.Board()
        for m in found[0][:-2]:
            before.push(m)
        out.append({"id": c["id"], "fen": before.fen(), "lead": [m.uci() for m in found[0][-2:]], "moves": c["moves"],
                    "white": side["white"], "black": side["black"], "hero": hero, "played_to_mate": played == c["moves"],
                    "speed": game.get("speed", ""), "year": time.gmtime(game["createdAt"] / 1000).tm_year,
                    "rating": c["rating"], "plays": c["plays"], "themes": c["themes"], "url": c["url"]})
    return out


def _valid(job: tuple[str, dict]) -> str | None:
    """Stockfish and every script rule, exactly as on the day of publishing. None when fine."""
    import generate_episode as G
    import puzzle_source as P
    fmt, item = job
    try:
        ep = P.template_narration(P.build(fmt, item))
        ok, why = G.normalize_and_validate_episode(ep)
        return None if ok else why
    except Exception as e:  # noqa: BLE001 - one odd game must not stop the build
        return f"{type(e).__name__}: {e}"


def keep_valid(fmts: tuple[str, ...], items: list[dict]) -> list[dict]:
    jobs = [(f, i) for i in items for f in fmts]
    with multiprocessing.Pool(5) as pool:
        verdicts = pool.map(_valid, jobs, chunksize=4)
    bad = collections.defaultdict(list)
    for (fmt, item), why in zip(jobs, verdicts):
        if why:
            bad[item["id"]].append(why)
    for why, n in collections.Counter(re.sub(r"[\d'(].*", "", w[0])[:70] for w in bad.values()).most_common(6):
        print(f"   dropped {n}: {why}")
    return [i for i in items if i["id"] not in bad]


def write(name: str, items: list[dict]) -> None:
    random.shuffle(items)
    path = ROOT / "puzzles" / name
    path.write_text("[\n" + ",\n".join(json.dumps(i, ensure_ascii=False) for i in items) + "\n]\n", encoding="utf-8")
    print(f"{len(items)} -> {path}")


def main(src: Path) -> None:
    random.seed(11)
    CACHE.mkdir(parents=True, exist_ok=True)
    picked = CACHE / "candidates.json"
    if picked.exists():
        openings, masters = json.loads(picked.read_text(encoding="utf-8"))
    else:
        openings, masters = scan(src)
        picked.write_text(json.dumps([openings, masters]), encoding="utf-8")
    print(f"candidates: {len(openings)} opening traps, {len(masters)} master finishes")

    # variety first: a few from every opening, sacrifices and mates before plain queen wins
    families = collections.defaultdict(list)
    for c in openings:
        families[c["family"]].append(c)
    chosen = []
    for items in families.values():
        items.sort(key=lambda c: (c["kind"] == "mate", "sacrifice" in c["themes"], c["plays"]), reverse=True)
        mates = [c for c in items if c["kind"] == "mate"][:PER_FAMILY]
        chosen += mates + [c for c in items if c["kind"] == "queen"][:max(4, PER_FAMILY - len(mates))]
    masters.sort(key=lambda c: ("superGM" in c["themes"], "sacrifice" in c["themes"], c["plays"]), reverse=True)
    masters = masters[:2400]

    games = fetch("games/export/_ids?moves=true&opening=true", [c["game"] for c in chosen + masters], CACHE / "games.jsonl", "id")
    names = [p["user"]["id"] for c in masters if c["game"] in games for p in games[c["game"]]["players"].values() if p.get("user")]
    users = fetch("users", names, CACHE / "users.jsonl", "id")

    lines = openings_bank(chosen, games)
    random.shuffle(lines)
    lines.sort(key=lambda c: c["kind"] != "mate")  # keep every mate, fill up with queen wins
    write("openings.json", keep_valid(("OPENING_TRAP", "BLUNDER_PUNISH"), lines[:MAX_OPENINGS]))
    write("masters.json", keep_valid(("GM_LEGEND",), masters_bank(masters, games, users)))
    check_mistakes.main()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
