import os
import time
from pathlib import Path
import requests


def publish_reel_file(mp4_path: Path, caption: str) -> str:
    """Uploads an MP4 directly to Instagram Graph API using Resumable Upload (no public URL needed)."""
    ig_user_id = os.environ["IG_USER_ID"].strip()
    access_token = os.environ["IG_ACCESS_TOKEN"].strip()
    api_base = "https://graph.facebook.com/v22.0"

    # 1. Create resumable Reels container
    create_resp = requests.post(
        f"{api_base}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": caption,
            "share_to_feed": "true",
            "access_token": access_token,
        },
        timeout=30,
    )
    if not create_resp.ok:
        raise RuntimeError(f"IG container create failed ({create_resp.status_code}): {create_resp.text}")
    info = create_resp.json()
    creation_id = info["id"]
    upload_uri = info.get("uri") or f"https://rupload.facebook.com/ig-api-upload/v22.0/{creation_id}"
    print(f"Created IG resumable container: {creation_id}")

    # 2. Upload MP4 binary directly to Meta's rupload endpoint
    file_bytes = mp4_path.read_bytes()
    up_resp = requests.post(
        upload_uri,
        headers={
            "Authorization": f"OAuth {access_token}",
            "offset": "0",
            "file_size": str(len(file_bytes)),
            "Content-Type": "application/octet-stream",
        },
        data=file_bytes,
        timeout=180,
    )
    if not up_resp.ok:
        raise RuntimeError(f"IG binary upload failed ({up_resp.status_code}): {up_resp.text}")
    print("Uploaded MP4 binary directly to Instagram!")

    # 3. Poll until Instagram finishes processing video
    for _ in range(35):
        status_resp = requests.get(
            f"{api_base}/{creation_id}",
            params={"fields": "status_code,status", "access_token": access_token},
            timeout=20,
        )
        status_resp.raise_for_status()
        s_info = status_resp.json()
        code = s_info.get("status_code")
        print(f"IG processing status: {code}")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram processing failed: {s_info}")
        time.sleep(6)
    else:
        raise TimeoutError("Timed out waiting for Instagram to process Reel.")

    # 4. Publish the Reel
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
    cap = os.environ.get("REEL_CAPTION", "Daily chess trap! Follow @prim.echess #chess #chessreels")
    publish_reel_file(mp4, cap)
