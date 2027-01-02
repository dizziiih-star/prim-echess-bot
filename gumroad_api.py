"""Gumroad v2 API: create/update a draft product for a weekly workbook and attach the PDF.

Token: env GUMROAD_ACCESS_TOKEN (GitHub secret). Products stay DRAFT unless --publish is given
(publishing needs a payout method on the account; Gumroad refuses otherwise).

  python gumroad_api.py drops/<slug>.meta.json --pdf drops/gumroad/<slug>/primechess-<slug>.pdf [--publish]
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.gumroad.com/v2"
ROOT = Path(__file__).resolve().parent
REGISTRY = ROOT / "drops" / "gumroad_products.json"


def _token() -> str:
    t = os.environ.get("GUMROAD_ACCESS_TOKEN", "").strip()
    if not t:
        raise SystemExit("GUMROAD_ACCESS_TOKEN not set")
    return t


def call(path: str, data: dict | list | None = None, method: str = "POST") -> dict:
    url = f"{API}{path}?access_token={urllib.parse.quote(_token())}"
    body = None
    if method == "GET" and data:
        url += "&" + urllib.parse.urlencode(data, doseq=True)
    elif data is not None:
        body = urllib.parse.urlencode(data, doseq=True).encode()
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            out = json.load(r)
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"Gumroad {method} {path}: HTTP {e.code} {txt}") from None
    if out.get("success") is False or ("success" not in out and "signed_id" not in out):
        raise RuntimeError(f"Gumroad {method} {path}: {out.get('message', out)}")
    return out


def upload_file(path: Path) -> str:
    size = path.stat().st_size
    pre = call("/files/presign", {"filename": path.name, "file_size": size})
    data = path.read_bytes()
    parts = pre["parts"]
    chunk = -(-size // len(parts))
    etags = []
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    for i, part in enumerate(parts):
        blob = data[i * chunk:(i + 1) * chunk]
        req = urllib.request.Request(part["presigned_url"], data=blob, method="PUT", headers={"Content-Type": ctype})
        with urllib.request.urlopen(req, timeout=300) as r:
            etags.append(r.headers["ETag"])
    done = call("/files/complete", [("upload_id", pre["upload_id"]), ("key", pre["key"])] +
                [x for n, e in enumerate(etags, 1) for x in (("parts[][part_number]", n), ("parts[][etag]", e))])
    return done.get("file_url") or pre["file_url"]


def attach_image(pid: str, path: Path, kind: str) -> dict:
    """kind: 'covers' or 'thumbnail'. ActiveStorage direct upload, then attach by signed blob id."""
    import base64, hashlib
    data = path.read_bytes()
    ctype = mimetypes.guess_type(path.name)[0] or "image/png"
    md5 = base64.b64encode(hashlib.md5(data).digest()).decode()
    up = call("/direct_uploads", {"blob[filename]": path.name, "blob[byte_size]": len(data),
                                  "blob[checksum]": md5, "blob[content_type]": ctype})
    du = up.get("direct_upload", {})
    headers = dict(du.get("headers") or {})
    headers.setdefault("Content-Type", ctype)
    headers.setdefault("Content-MD5", md5)
    req = urllib.request.Request(du["url"], data=data, method="PUT", headers=headers)
    with urllib.request.urlopen(req, timeout=120):
        pass
    return call(f"/products/{urllib.parse.quote(pid)}/{kind}", {"signed_blob_id": up["signed_id"]})


def md_to_html(text: str) -> str:
    import html
    out = []
    for para in text.strip().split("\n\n"):
        lines = [l.strip() for l in para.splitlines() if l.strip()]
        if lines and all(l.startswith("- ") for l in lines):
            out.append("<ul>" + "".join(f"<li>{html.escape(l[2:])}</li>" for l in lines) + "</ul>")
        else:
            out.append("<p>" + "<br>".join(html.escape(l) for l in lines) + "</p>")
    s = "".join(out)
    import re
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)


def product_fields(meta: dict, slug: str) -> dict:
    num = meta.get("number", "")
    name = f"Chess Workbook #{num} — {meta['title']}" if num else f"Chess Workbook — {meta['title']}"
    incl = meta.get("includes") or []
    desc = (meta.get("description") or meta.get("summary") or "").strip()
    if incl:
        desc += "\n\n**What you get:**\n" + "\n".join(f"- {x}" for x in incl)
    desc += (f"\n\n**Format:** PDF, {meta.get('pages', 5)} A4 pages, every move engine-checked (Stockfish)."
             "\nMade by Prime Chess (@prim.echess). New workbook every week.")
    return {
        "name": name,
        "price": int(round(float(meta.get("price_usd", 3)) * 100)),
        "price_currency_type": "usd",
        "description": md_to_html(desc),
        "custom_summary": (meta.get("summary") or "")[:300],
        "custom_permalink": slug,
        "custom_receipt": "Thanks for supporting Prime Chess! Your workbook is attached. "
                          "Free puzzles every day on primechess.github.io.",
    }


def load_registry() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8")) if REGISTRY.exists() else {}


def find_existing(slug: str, name: str) -> str | None:
    reg = load_registry()
    if slug in reg:
        return reg[slug]["id"]
    for p in call("/products", method="GET").get("products", []):
        if p.get("custom_permalink") == slug or p.get("name") == name:
            return p["id"]
    return None


def push_product(meta_path: Path, pdf: Path, publish: bool = False) -> dict:
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    slug = meta.get("id") or meta_path.name.replace(".meta.json", "")
    fields = product_fields(meta, slug)
    pid = find_existing(slug, fields["name"])
    if pid:
        print(f"   updating draft {pid}")
    else:
        pid = call("/products", {"name": fields["name"], "price": fields["price"], "price_currency_type": "usd"})["product"]["id"]
        print(f"   created draft {pid}")
    file_url = upload_file(pdf)
    print("   PDF uploaded")
    upd = dict(fields)
    upd["files[][url]"] = file_url
    upd["files[][name]"] = pdf.name
    try:
        prod = call(f"/products/{urllib.parse.quote(pid)}", upd, method="PUT")["product"]
    except RuntimeError as e:
        if "permalink" not in str(e).lower():
            raise
        upd.pop("custom_permalink")
        prod = call(f"/products/{urllib.parse.quote(pid)}", upd, method="PUT")["product"]
    art = pdf.parent
    if not prod.get("covers") and (art / "cover.png").exists():
        attach_image(pid, art / "cover.png", "covers")
        print("   cover attached")
    if not prod.get("thumbnail_url") and (art / "thumbnail.png").exists():
        attach_image(pid, art / "thumbnail.png", "thumbnail")
        print("   thumbnail attached")
    if publish:
        prod = call(f"/products/{urllib.parse.quote(pid)}/enable", {}, method="PUT")["product"]
    reg = load_registry()
    reg[slug] = {"id": pid, "url": prod.get("short_url"), "published": prod.get("published")}
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY.write_text(json.dumps(reg, indent=2), encoding="utf-8")
    return prod


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("meta")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--publish", action="store_true")
    a = ap.parse_args()
    p = push_product(Path(a.meta), Path(a.pdf), a.publish)
    print(json.dumps({k: p.get(k) for k in ("id", "name", "short_url", "published", "formatted_price")}, ensure_ascii=False))
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a", encoding="utf-8") as f:
            f.write(f"gumroad_url={p.get('short_url')}\n")
    sys.exit(0)
