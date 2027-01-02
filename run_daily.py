from pathlib import Path

import render_remotion
from generate_episode import generate_episode, save_history
from render_publish_reel import render_episode

BASE_DIR = Path(__file__).parent
OUTPUT_DIR = BASE_DIR / "output"
OUTPUT_DIR.mkdir(exist_ok=True)


def main():
    ep_json = OUTPUT_DIR / "current_episode.json"
    out_mp4 = OUTPUT_DIR / "daily_reel.mp4"
    for marker in (".fish_circuit_open", ".ig_publish_attempted", ".yt_upload_attempted", ".remotion_ok"):
        (OUTPUT_DIR / marker).unlink(missing_ok=True)

    print("1/2 Generating & verifying original chess episode...")
    ep = generate_episode(ep_json)

    print(f"2/2 Rendering 60fps Reel [{ep.get('format', 'GM_LEGEND')}]: {ep['title']}...")
    try:
        render_remotion.render(ep_json)
        (OUTPUT_DIR / ".remotion_ok").touch()
    except Exception as e:  # noqa: BLE001 - a video must go out even if the new renderer breaks
        print(f"Remotion render failed ({e}); using the old renderer.")
        render_episode(ep, out_mp4)

    save_history(ep["title"], ep.get("format"), ep)
    print("Done! Videos are in output/")


if __name__ == "__main__":
    main()
