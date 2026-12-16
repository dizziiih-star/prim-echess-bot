import os
from pathlib import Path
import requests

ENV_PATH = Path(__file__).parent / ".env"


def discover_ig_account(short_or_long_token: str, app_id: str = "", app_secret: str = "") -> tuple[str, str, str]:
    api = "https://graph.facebook.com/v22.0"
    token = short_or_long_token.strip()

    # If App ID & App Secret provided, upgrade 1-hour user token to 60-day long-lived token
    if app_id and app_secret:
        r = requests.get(
            f"{api}/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id.strip(),
                "client_secret": app_secret.strip(),
                "fb_exchange_token": token,
            },
            timeout=20,
        )
        if r.ok and "access_token" in r.json():
            token = r.json()["access_token"]
            print("Upgraded user token to 60-day long-lived token!")

    # Discover linked FB Pages & Instagram Professional Account (@prim.echess)
    pages_r = requests.get(
        f"{api}/me/accounts",
        params={"fields": "name,access_token,instagram_business_account{id,username}", "access_token": token},
        timeout=20,
    )
    pages_r.raise_for_status()
    pages = pages_r.json().get("data", [])

    for page in pages:
        ig = page.get("instagram_business_account")
        if ig and ig.get("id"):
            # Page access token derived from a long-lived user token does NOT expire!
            best_token = page.get("access_token") or token
            return ig["id"], ig.get("username", "unknown"), best_token

    # Fallback: check if token is already scoped directly or debuggable
    raise RuntimeError(
        "No linked Instagram Professional account found on your Facebook Pages. "
        "Make sure you selected your Facebook Page and granted 'instagram_basic', "
        "'instagram_content_publish', and 'pages_show_list' permissions."
    )


if __name__ == "__main__":
    tok = os.environ.get("META_USER_TOKEN", "").strip()
    aid = os.environ.get("META_APP_ID", "").strip()
    asec = os.environ.get("META_APP_SECRET", "").strip()
    if not tok:
        print("Set META_USER_TOKEN env var to run automatic IG_USER_ID & permanent token discovery.")
    else:
        ig_id, uname, final_tok = discover_ig_account(tok, aid, asec)
        print(f"Found Instagram account: @{uname} (IG_USER_ID={ig_id})")
