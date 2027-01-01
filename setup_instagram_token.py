"""Create a permanent Instagram Page token and save it straight to GitHub Secrets.

Get a short-lived user token in Meta's Graph API Explorer with the permissions listed in NEEDED,
then run this script on your PC. Nothing secret is printed or written to disk.
The old secret is replaced only after every check has passed.
"""
import getpass
import os
import shutil
import subprocess

import requests

API = "https://graph.facebook.com/v22.0"
REPO = "dizziiih-star/prim-echess-bot"
NEEDED = ("instagram_basic", "instagram_content_publish", "instagram_manage_insights",
          "pages_show_list", "pages_read_engagement")


def get(path: str, **params) -> dict:
    r = requests.get(f"{API}/{path}", params=params, timeout=20)
    if not r.ok:
        # the URL holds the token, so only Meta's message is shown
        message = r.json().get("error", {}).get("message", "unknown error")
        raise SystemExit(f"Meta odmitla pozadavek ({r.status_code}): {message}")
    return r.json()


def discover(user_token: str, app_id: str, app_secret: str) -> tuple[str, str, str]:
    """Returns (ig_user_id, username, permanent page token)."""
    granted = {p["permission"] for p in get("me/permissions", access_token=user_token).get("data", [])
               if p.get("status") == "granted"}
    missing = [p for p in NEEDED if p not in granted]
    if missing:
        raise SystemExit("Tokenu chybi prava: " + ", ".join(missing) + ". Pridej je a vygeneruj novy.")
    # only a long-lived user token yields a Page token that does not expire
    long_token = get("oauth/access_token", grant_type="fb_exchange_token", client_id=app_id,
                     client_secret=app_secret, fb_exchange_token=user_token)["access_token"]
    pages = get("me/accounts", fields="access_token,instagram_business_account{id,username}",
                access_token=long_token).get("data", [])
    for page in pages:
        ig = page.get("instagram_business_account")
        if ig and page.get("access_token"):
            return ig["id"], ig.get("username", "unknown"), page["access_token"]
    raise SystemExit("K zadne Facebook strance neni pripojeny Instagram ucet. Vyber stranku pri generovani tokenu.")


def save_secret(name: str, value: str) -> None:
    gh = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    # stdin keeps the value off the screen and out of the process list
    res = subprocess.run([gh, "secret", "set", name, "--repo", REPO], input=value, text=True, capture_output=True)
    if res.returncode:
        raise SystemExit(f"Secret {name} se nepodarilo ulozit: {res.stderr.strip()[:200]}")


def ask(env: str, label: str, hidden: bool = True) -> str:
    value = os.environ.get(env) or (getpass.getpass if hidden else input)(f"{label}: ")
    if not value.strip():
        raise SystemExit(f"{label} je prazdne, nic se nezmenilo.")
    return value.strip()


def main() -> None:
    app_id = ask("META_APP_ID", "App ID", hidden=False)
    app_secret = ask("META_APP_SECRET", "App Secret (skryte)")
    user_token = ask("META_USER_TOKEN", "Token z Graph API Explorer (skryte)")
    ig_id, username, page_token = discover(user_token, app_id, app_secret)
    if username.lower() != "prim.echess":
        raise SystemExit(f"Nalezeny ucet je @{username}, ne @prim.echess. Nic se nezmenilo.")
    save_secret("IG_ACCESS_TOKEN", page_token)
    save_secret("IG_USER_ID", ig_id)
    print(f"Hotovo: token pro @{username} je ulozeny v GitHub Secrets.")


if __name__ == "__main__":
    main()
