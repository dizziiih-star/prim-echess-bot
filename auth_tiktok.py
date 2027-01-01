import argparse
import hashlib
import http.server
import os
import secrets
import shutil
import subprocess
import urllib.parse
import webbrowser
from pathlib import Path
import requests

PORT = 8766
REDIRECT_URI = f"http://localhost:{PORT}/callback"
ROOT = Path(__file__).resolve().parent


def _load_dotenv() -> None:
    env_p = ROOT / ".env"
    if not env_p.exists():
        return
    for line in env_p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _save_gh_secret(name: str, value: str) -> bool:
    gh_bin = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    if not gh_bin or not os.path.exists(gh_bin) or not value:
        return False
    res = subprocess.run(
        [gh_bin, "secret", "set", name, "--repo", "dizziiih-star/prim-echess-bot", "--body", value],
        capture_output=True,
        text=True,
    )
    return res.returncode == 0


def main():
    ap = argparse.ArgumentParser(description="Authorize TikTok OAuth v2 & upload secrets to GitHub.")
    ap.add_argument("--direct", action="store_true", help="Include video.publish scope (only for audited apps)")
    args = ap.parse_args()

    _load_dotenv()
    client_key = os.environ.get("TIKTOK_CLIENT_KEY", "").strip() or input("TIKTOK_CLIENT_KEY: ").strip()
    client_secret = os.environ.get("TIKTOK_CLIENT_SECRET", "").strip() or input("TIKTOK_CLIENT_SECRET: ").strip()

    code_verifier = secrets.token_urlsafe(48)
    code_challenge = hashlib.sha256(code_verifier.encode()).hexdigest()
    state = secrets.token_hex(8)
    scopes = "user.info.basic,video.upload,video.publish" if args.direct else "user.info.basic,video.upload"

    auth_url = (
        "https://www.tiktok.com/v2/auth/authorize/?"
        + urllib.parse.urlencode({
            "client_key": client_key,
            "scope": scopes,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        })
    )

    code_holder = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in qs:
                code_holder["code"] = qs["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<h2>TikTok propojen! Muzes zavrit toto okno.</h2>")
            else:
                self.send_response(400)
                self.end_headers()

        def log_message(self, format, *args):
            return

    print(f"Opening browser for TikTok authorization:\n{auth_url}")
    webbrowser.open(auth_url)

    server = http.server.HTTPServer(("localhost", PORT), Handler)
    server.handle_request()
    server.server_close()

    r = requests.post(
        "https://open.tiktokapis.com/v2/oauth/token/",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": client_key,
            "client_secret": client_secret,
            "code": code_holder["code"],
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT_URI,
            "code_verifier": code_verifier,
        },
        timeout=20,
    )
    r.raise_for_status()
    data = r.json()
    rt = data.get("refresh_token") or data.get("data", {}).get("refresh_token") or ""
    if not rt:
        raise RuntimeError(f"TikTok response did not include refresh_token: {data}")
    print("TikTok token obtained successfully!")
    saved_key = _save_gh_secret("TIKTOK_CLIENT_KEY", client_key)
    saved_sec = _save_gh_secret("TIKTOK_CLIENT_SECRET", client_secret)
    saved_rt = _save_gh_secret("TIKTOK_REFRESH_TOKEN", rt)
    _save_gh_secret("TIKTOK_MODE", "direct" if args.direct else "inbox")
    if saved_rt and saved_key and saved_sec:
        print("All TikTok secrets (TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET, TIKTOK_REFRESH_TOKEN, TIKTOK_MODE) automatically saved to GitHub!")
    else:
        print("SUCCESS_TIKTOK_REFRESH_TOKEN=" + rt)


if __name__ == "__main__":
    main()
