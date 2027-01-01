import json
import os
from pathlib import Path
import requests

# Present while an upload may already have reached YouTube: a retry would create a duplicate Short.
UPLOAD_MARKER = Path("output/.yt_upload_attempted")


def get_youtube_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    r = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    if not r.ok:
        raise RuntimeError(f"YouTube OAuth token refresh failed ({r.status_code}): {r.text}")
    return r.json()["access_token"]


def build_shorts_title(ep_title: str) -> str:
    clean = ep_title.strip()
    suffix = " #Shorts #Chess"
    max_base = 100 - len(suffix)
    if len(clean) > max_base:
        clean = clean[: max_base - 1].rstrip() + "…"
    return f"{clean}{suffix}"


def publish_youtube_short(mp4_path: Path, title: str, description: str) -> str:
    client_id = os.environ["YT_CLIENT_ID"].strip()
    client_secret = os.environ["YT_CLIENT_SECRET"].strip()
    refresh_token = os.environ["YT_REFRESH_TOKEN"].strip()

    if UPLOAD_MARKER.exists():
        raise SystemExit("An upload was already attempted for this video; not retrying (avoids a duplicate Short).")

    access_token = get_youtube_access_token(client_id, client_secret, refresh_token)
    shorts_title = build_shorts_title(title)
    shorts_desc = f"{description.strip()}\n\n#Shorts #chess #chesstraps #chessopenings #checkmate"

    metadata = {
        "snippet": {
            "title": shorts_title,
            "description": shorts_desc,
            "tags": ["chess", "shorts", "chess traps", "chess openings", "checkmate", "gambit", "primechess"],
            "categoryId": "20",  # Gaming
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    file_bytes = mp4_path.read_bytes()

    # 1. Initialize Resumable Upload session
    init_resp = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(len(file_bytes)),
            "X-Upload-Content-Type": "video/mp4",
        },
        data=json.dumps(metadata).encode("utf-8"),
        timeout=30,
    )
    if not init_resp.ok:
        raise RuntimeError(f"YouTube upload init failed ({init_resp.status_code}): {init_resp.text}")

    upload_url = init_resp.headers["Location"]

    # 2. Upload MP4 binary
    UPLOAD_MARKER.parent.mkdir(exist_ok=True)
    UPLOAD_MARKER.write_text("1", encoding="utf-8")
    up_resp = requests.put(
        upload_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Length": str(len(file_bytes)),
            "Content-Type": "video/mp4",
        },
        data=file_bytes,
        timeout=240,
    )
    if not up_resp.ok:
        if 400 <= up_resp.status_code < 500:
            UPLOAD_MARKER.unlink(missing_ok=True)  # rejected, nothing was created
        raise RuntimeError(f"YouTube MP4 upload failed ({up_resp.status_code}): {up_resp.text}")

    vid_id = up_resp.json()["id"]
    print(f"Published YouTube Short! URL: https://youtube.com/shorts/{vid_id}")
    return vid_id


if __name__ == "__main__":
    mp4 = Path(os.environ.get("REEL_MP4_PATH", "output/daily_reel.mp4"))
    ep_json = Path("output/current_episode.json")
    if ep_json.exists():
        ep = json.loads(ep_json.read_text(encoding="utf-8"))
        t = ep.get("shorts_title") or ep.get("title", "Brutal Chess Trap!")
        d = ep.get("caption", "Daily chess traps & What-If battles!")
    else:
        t = os.environ.get("YT_TITLE", "What If Witty Alien Played the Inventor of Caro-Kann?")
        d = os.environ.get("REEL_CAPTION", "Daily chess traps & What-If matchups!")
    publish_youtube_short(mp4, t, d)
