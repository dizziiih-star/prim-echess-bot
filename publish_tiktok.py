import json
import os
import shutil
import subprocess
from pathlib import Path
import requests


def _persist_rotated_refresh_token(new_rt: str) -> None:
    """Persists TikTok's rotated refresh_token back to GitHub Actions Secrets via `gh` when GH_TOKEN is available."""
    gh_bin = shutil.which("gh") or (r"C:\Program Files\GitHub CLI\gh.exe" if os.name == "nt" else None)
    if not gh_bin or not os.path.exists(gh_bin):
        return
    if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or os.name == "nt"):
        return
    repo = os.environ.get("GITHUB_REPOSITORY", "dizziiih-star/prim-echess-bot")
    try:
        res = subprocess.run(
            [gh_bin, "secret", "set", "TIKTOK_REFRESH_TOKEN", "--repo", repo, "--body", new_rt],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if res.returncode == 0:
            print("Saved rotated TIKTOK_REFRESH_TOKEN to GitHub Secrets automatically.")
        else:
            print(f"Note: could not auto-update TIKTOK_REFRESH_TOKEN secret ({res.stderr.strip()[:120]}).")
    except Exception as exc:
        print(f"Note: skipped TIKTOK_REFRESH_TOKEN auto-save ({exc}).")


def refresh_tiktok_token(client_key: str, client_secret: str, refresh_token: str) -> tuple[str, str]:
    r = requests.post(
        "https://open.tiktokapis.com/v2/oauth/token/",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": client_key,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=20,
    )
    if not r.ok:
        raise RuntimeError(f"TikTok token refresh failed ({r.status_code}): {r.text}")
    data = r.json()
    if "access_token" not in data:
        raise RuntimeError(f"TikTok token error: {data}")
    return data["access_token"], data.get("refresh_token", refresh_token)


def publish_tiktok_video(mp4_path: Path, caption: str) -> str:
    """
    Supports two official TikTok Content Posting API modes:
    - TIKTOK_MODE='inbox' (default): uploads finished MP4 straight to creator's TikTok app Inbox/Drafts (works on unaudited apps!).
    - TIKTOK_MODE='direct': publishes straight to public feed (requires TikTok API Audit approval).
    """
    client_key = os.environ["TIKTOK_CLIENT_KEY"].strip()
    client_secret = os.environ["TIKTOK_CLIENT_SECRET"].strip()
    refresh_tok = os.environ["TIKTOK_REFRESH_TOKEN"].strip()
    mode = os.environ.get("TIKTOK_MODE", "inbox").strip().lower()

    access_token, new_rt = refresh_tiktok_token(client_key, client_secret, refresh_tok)
    if new_rt and new_rt != refresh_tok:
        _persist_rotated_refresh_token(new_rt)
    file_bytes = mp4_path.read_bytes()
    size = len(file_bytes)

    if mode == "direct":
        init_url = "https://open.tiktokapis.com/v2/post/publish/video/init/"
        payload = {
            "post_info": {
                "title": caption[:2100],
                "privacy_level": "PUBLIC_TO_EVERYONE",
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": size,
                "total_chunk_count": 1,
            },
        }
    else:
        init_url = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
        payload = {
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": size,
                "total_chunk_count": 1,
            }
        }

    init_r = requests.post(
        init_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        data=json.dumps(payload).encode("utf-8"),
        timeout=30,
    )
    if not init_r.ok:
        raise RuntimeError(f"TikTok upload init failed ({init_r.status_code}): {init_r.text}")

    resp_data = init_r.json().get("data", {})
    publish_id = resp_data["publish_id"]
    upload_url = resp_data["upload_url"]

    up_r = requests.put(
        upload_url,
        headers={
            "Content-Range": f"bytes 0-{size - 1}/{size}",
            "Content-Length": str(size),
            "Content-Type": "video/mp4",
        },
        data=file_bytes,
        timeout=240,
    )
    if not up_r.ok:
        raise RuntimeError(f"TikTok binary upload failed ({up_r.status_code}): {up_r.text}")

    print(f"TikTok upload complete (mode={mode})! publish_id={publish_id}")
    return publish_id


if __name__ == "__main__":
    mp4 = Path(os.environ.get("REEL_MP4_PATH", "output/daily_reel.mp4"))
    ep_json = Path("output/current_episode.json")
    if ep_json.exists():
        cap = json.loads(ep_json.read_text(encoding="utf-8"))["caption"]
    else:
        cap = os.environ.get("REEL_CAPTION", "Daily chess trap! #chess #chesstraps #checkmate")
    publish_tiktok_video(mp4, cap)
