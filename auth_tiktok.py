import base64
import hashlib
import http.server
import os
import secrets
import urllib.parse
import webbrowser
import requests

PORT = 8766
REDIRECT_URI = f"http://localhost:{PORT}/callback"


def main():
    client_key = os.environ["TIKTOK_CLIENT_KEY"].strip()
    client_secret = os.environ["TIKTOK_CLIENT_SECRET"].strip()

    code_verifier = secrets.token_urlsafe(48)
    code_challenge = hashlib.sha256(code_verifier.encode()).hexdigest()
    state = secrets.token_hex(8)

    auth_url = (
        "https://www.tiktok.com/v2/auth/authorize/?"
        + urllib.parse.urlencode({
            "client_key": client_key,
            "scope": "user.info.basic,video.upload,video.publish",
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
    print("TIKTOK_RESPONSE=", data)
    rt = data.get("refresh_token") or data.get("data", {}).get("refresh_token") or data.get("access_token", "")
    print("SUCCESS_TIKTOK_REFRESH_TOKEN=" + rt)


if __name__ == "__main__":
    main()
