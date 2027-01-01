import json
import os
import re
import time
from pathlib import Path
import requests

# Written right before media_publish: after that point a retry could post the same Reel twice.
PUBLISH_MARKER = Path("output/.ig_publish_attempted")


class PublishUncertain(RuntimeError):
    """media_publish was sent but success could not be confirmed; never retry automatically."""


def upload_temp_video_tmpfiles(mp4_path: Path) -> str:
    """Fallback: uploads MP4 to tmpfiles.org (60-min auto-expiring direct HTTPS binary URL)."""
    with open(mp4_path, "rb") as f:
        r = requests.post(
            "https://tmpfiles.org/api/v1/upload",
            files={"file": (mp4_path.name, f, "video/mp4")},
            timeout=180,
        )
    r.raise_for_status()
    page_url = r.json()["data"]["url"].replace("http://", "https://")
    html = requests.get(page_url, timeout=20).text
    m = re.search(r'https://tmpfiles\.org/dl/[^"\'>\s]+', html)
    direct_url = m.group(0) if m else page_url.replace("https://tmpfiles.org/", "https://tmpfiles.org/dl/")
    print(f"Uploaded fallback 1h public MP4 URL: {direct_url}")
    return direct_url


def wait_and_publish(api_base: str, ig_user_id: str, creation_id: str, access_token: str) -> str:
    for attempt in range(40):
        status_resp = requests.get(
            f"{api_base}/{creation_id}",
            params={"fields": "status_code,status", "access_token": access_token},
            timeout=20,
        )
        status_resp.raise_for_status()
        s_info = status_resp.json()
        code = s_info.get("status_code")
        print(f"IG processing status ({attempt + 1}/40): {code}")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram processing failed: {s_info}")
        time.sleep(6)
    else:
        raise TimeoutError("Timed out waiting for Instagram to process Reel.")

    PUBLISH_MARKER.parent.mkdir(exist_ok=True)
    PUBLISH_MARKER.write_text(creation_id, encoding="utf-8")
    try:
        pub_resp = requests.post(
            f"{api_base}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30,
        )
        if not pub_resp.ok:
            raise RuntimeError(f"IG publish failed ({pub_resp.status_code}): {pub_resp.text}")
        media_id = pub_resp.json()["id"]
    except Exception as e:
        # Meta sometimes reports an error although the Reel went live.
        time.sleep(15)
        try:
            check = requests.get(
                f"{api_base}/{creation_id}",
                params={"fields": "status_code", "access_token": access_token},
                timeout=20,
            ).json()
        except Exception:
            check = {}
        if check.get("status_code") == "PUBLISHED":
            print(f"Reel is live despite the error ({type(e).__name__}).")
            return creation_id
        raise PublishUncertain(f"Not confirmed, check the profile by hand: {e}") from e
    print(f"Published Reel to @prim.echess! Media ID: {media_id}")
    return media_id


def publish_reel_resumable(mp4_path: Path, caption: str, ig_user_id: str, access_token: str, api_base: str) -> str:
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
        raise RuntimeError(f"IG resumable container create failed ({create_resp.status_code}): {create_resp.text}")
    info = create_resp.json()
    creation_id = info["id"]
    upload_uri = info.get("uri") or f"https://rupload.facebook.com/ig-api-upload/v22.0/{creation_id}"
    print(f"Created IG resumable container: {creation_id}")

    file_bytes = mp4_path.read_bytes()
    up_resp = requests.post(
        upload_uri,
        headers={
            "Authorization": f"OAuth {access_token}",
            "offset": "0",
            "file_size": str(len(file_bytes)),
            "Content-Type": "video/mp4",
        },
        data=file_bytes,
        timeout=180,
    )
    if not up_resp.ok:
        raise RuntimeError(f"IG binary upload failed ({up_resp.status_code}): {up_resp.text}")
    print("Uploaded MP4 binary directly to Instagram!")
    return wait_and_publish(api_base, ig_user_id, creation_id, access_token)


def publish_reel_via_url(mp4_path: Path, caption: str, ig_user_id: str, access_token: str, api_base: str) -> str:
    video_url = upload_temp_video_tmpfiles(mp4_path)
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
        raise RuntimeError(f"IG URL container create failed ({create_resp.status_code}): {create_resp.text}")
    creation_id = create_resp.json()["id"]
    print(f"Created IG URL container: {creation_id}")
    return wait_and_publish(api_base, ig_user_id, creation_id, access_token)


def publish_reel_file(mp4_path: Path, caption: str) -> str:
    """Dual-transport publisher: tries official Meta Resumable Upload first, automatically falls back to HTTPS video_url."""
    ig_user_id = os.environ["IG_USER_ID"].strip()
    access_token = os.environ["IG_ACCESS_TOKEN"].strip()
    api_base = "https://graph.facebook.com/v22.0"

    if PUBLISH_MARKER.exists():
        raise SystemExit("A publish was already attempted for this video; not retrying (avoids a duplicate post).")

    try:
        return publish_reel_resumable(mp4_path, caption, ig_user_id, access_token, api_base)
    except PublishUncertain:
        raise
    except Exception as e:
        print(f"Primary resumable upload failed ({e}); switching automatically to fallback HTTPS URL upload...")
        return publish_reel_via_url(mp4_path, caption, ig_user_id, access_token, api_base)


if __name__ == "__main__":
    mp4 = Path(os.environ.get("REEL_MP4_PATH", "output/daily_reel.mp4"))
    ep_json = Path("output/current_episode.json")
    if "REEL_CAPTION" in os.environ:
        cap = os.environ["REEL_CAPTION"]
    elif ep_json.exists():
        cap = json.loads(ep_json.read_text(encoding="utf-8"))["caption"]
    else:
        cap = "Daily chess trap! Follow @prim.echess #chess #chessreels"
    publish_reel_file(mp4, cap)
