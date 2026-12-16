import os
import time
from pathlib import Path
import requests


def upload_temp_video_fallback(mp4_path: Path) -> str:
    """Uploads MP4 to Litterbox (1h auto-expiring direct HTTPS URL) if repo is private or no URL provided."""
    with open(mp4_path, "rb") as f:
        resp = requests.post(
            "https://litterbox.catbox.moe/resources/internals/api.php",
            data={"reqtype": "fileupload", "time": "1h"},
            files={"fileToUpload": (mp4_path.name, f, "video/mp4")},
            timeout=120,
        )
    resp.raise_for_status()
    url = resp.text.strip()
    if not url.startswith("https://"):
        raise RuntimeError(f"Unexpected temp upload response: {url}")
    print(f"Uploaded temporary 1h public video URL: {url}")
    return url


def ensure_public_video_url(mp4_path: Path, candidate_url: str = "") -> str:
    if candidate_url:
        try:
            r = requests.head(candidate_url, allow_redirects=True, timeout=15)
            if r.status_code == 200:
                print(f"Verified public video URL: {candidate_url}")
                return candidate_url
            print(f"Candidate URL returned HTTP {r.status_code} (likely private repo), using 1h temp host...")
        except Exception as e:
            print(f"Candidate URL check failed ({e}), using 1h temp host...")
    return upload_temp_video_fallback(mp4_path)


def publish_reel(video_url: str, caption: str) -> str:
    ig_user_id = os.environ["IG_USER_ID"].strip()
    access_token = os.environ["IG_ACCESS_TOKEN"].strip()
    api_base = "https://graph.facebook.com/v22.0"

    create_resp = requests.post(
        f"{api_base}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": access_token,
        },
        timeout=30,
    )
    if not create_resp.ok:
        raise RuntimeError(f"IG container create failed ({create_resp.status_code}): {create_resp.text}")
    creation_id = create_resp.json()["id"]
    print(f"Created IG media container: {creation_id}")

    for _ in range(35):
        status_resp = requests.get(
            f"{api_base}/{creation_id}",
            params={"fields": "status_code,status", "access_token": access_token},
            timeout=20,
        )
        status_resp.raise_for_status()
        info = status_resp.json()
        code = info.get("status_code")
        print(f"IG processing status: {code}")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram processing failed: {info}")
        time.sleep(6)
    else:
        raise TimeoutError("Timed out waiting for Instagram to process Reel.")

    pub_resp = requests.post(
        f"{api_base}/{ig_user_id}/media_publish",
        data={"creation_id": creation_id, "access_token": access_token},
        timeout=30,
    )
    if not pub_resp.ok:
        raise RuntimeError(f"IG publish failed ({pub_resp.status_code}): {pub_resp.text}")
    media_id = pub_resp.json()["id"]
    print(f"Published Reel to @prim.echess! Media ID: {media_id}")
    return media_id


if __name__ == "__main__":
    mp4 = Path(os.environ.get("REEL_MP4_PATH", "output/daily_reel.mp4"))
    cand_url = os.environ.get("REEL_VIDEO_URL", "").strip()
    final_url = ensure_public_video_url(mp4, cand_url)
    cap = os.environ.get("REEL_CAPTION", "Daily chess trap! Follow @prim.echess #chess #chessreels")
    publish_reel(final_url, cap)
