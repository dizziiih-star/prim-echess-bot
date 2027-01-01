import getpass
import http.server
import os
import shutil
import subprocess
import urllib.parse
import webbrowser
import requests

PORT = 8765
REDIRECT_URI = f"http://localhost:{PORT}"
# upload = publishing; the two readonly scopes are for collect_stats.py
SCOPE = " ".join("https://www.googleapis.com/auth/" + s for s in
                 ("youtube.upload", "youtube.readonly", "yt-analytics.readonly"))
REPO = "dizziiih-star/prim-echess-bot"


def main():
    client_id = (os.environ.get("YT_CLIENT_ID") or input("YT_CLIENT_ID: ")).strip()
    client_secret = (os.environ.get("YT_CLIENT_SECRET") or getpass.getpass("YT_CLIENT_SECRET (hidden): ")).strip()

    auth_url = (
        "https://accounts.google.com/o/oauth2/v2/auth?"
        + urllib.parse.urlencode({
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",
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
                self.wfile.write(b"<h2>YouTube propojeno! Muzes zavrit toto okno.</h2>")
            else:
                self.send_response(400)
                self.end_headers()

        def log_message(self, format, *args):
            return

    print(f"Opening browser for YouTube authorization:\n{auth_url}")
    webbrowser.open(auth_url)

    server = http.server.HTTPServer(("localhost", PORT), Handler)
    server.handle_request()
    server.server_close()

    if "code" not in code_holder:
        raise RuntimeError("No authorization code received.")

    r = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code_holder["code"],
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    r.raise_for_status()
    tokens = r.json()
    gh = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    # the token goes through stdin so it never shows up on screen or in the process list
    res = subprocess.run([gh, "secret", "set", "YT_REFRESH_TOKEN", "--repo", REPO],
                         input=tokens["refresh_token"], text=True, capture_output=True)
    if res.returncode:
        raise RuntimeError(f"Could not save the GitHub secret: {res.stderr.strip()[:200]}")
    print("Hotovo: novy YT_REFRESH_TOKEN je ulozeny v GitHub Secrets.")


if __name__ == "__main__":
    main()
