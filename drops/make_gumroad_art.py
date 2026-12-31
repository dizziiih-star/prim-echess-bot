"""Cover (1280x720) a thumbnail (600x600) pro Gumroad produkt z meta + episode."""
import json, subprocess, sys
from pathlib import Path
import chess, chess.svg
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import weekly_drop as W

def art(meta_path, out_dir):
    meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    fen, mv, flipped = meta["cover_fen"], meta.get("cover_move"), meta.get("flipped", False)
    svg = W.board_svg(fen, mv, flipped, 560, W.RED)
    FONT = (W.ROOT / "assets" / "fonts").resolve().as_uri()
    css = f"""@font-face{{font-family:M;src:url('{FONT}/Montserrat-Black.ttf');font-weight:900}}
    @font-face{{font-family:M;src:url('{FONT}/Montserrat-Bold.ttf');font-weight:700}}
    body{{margin:0;background:{W.BG};color:#E8ECF1;font-family:M}} .w{{position:relative;overflow:hidden;
    background:radial-gradient(600px 400px at 0% 0%,{W.ACC}33,transparent 70%),{W.BG}}}
    .k{{color:{W.ACC};font-weight:700;letter-spacing:4px}} .t{{font-weight:900;line-height:.98}}
    .p{{display:inline-block;background:{W.GOLD};color:{W.BG};font-weight:900;border-radius:14px}}
    .b span{{color:{W.ACC}}} svg{{border-radius:14px;box-shadow:0 20px 50px #000a}}"""
    title = meta["title"].replace("The ", "THE ").upper()
    cover = f"""<html><head><style>{css}</style></head><body><div class=w style="width:1280px;height:720px">
      <div style="position:absolute;left:70px;top:80px;width:560px">
      <div class=k style="font-size:22px">WEEKLY WORKBOOK #{meta.get('number','01')}</div>
      <div class=t style="font-size:74px;margin:22px 0">{title}</div>
      <div style="font-size:26px;color:#8A93A3;font-weight:700;margin-bottom:34px">{meta.get('cover_line','5-page printable PDF · engine-checked')}</div>
      <div class=p style="font-size:30px;padding:12px 26px">5 PAGES · PDF</div></div>
      <div class=b style="position:absolute;left:70px;bottom:50px;font-size:26px;font-weight:900;letter-spacing:5px">PRIME <span>CHESS</span></div>
      <div style="position:absolute;right:70px;top:80px;width:560px;height:560px">{svg}</div></div></body></html>"""
    thumb = f"""<html><head><style>{css}</style></head><body><div class=w style="width:600px;height:600px">
      <div style="position:absolute;left:150px;top:120px;width:300px;height:300px">{W.board_svg(fen, mv, flipped, 300, W.RED)}</div>
      <div class=t style="position:absolute;left:0;right:0;top:34px;text-align:center;font-size:44px">{title}</div>
      <div class=b style="position:absolute;left:0;right:0;bottom:56px;text-align:center;font-size:30px;font-weight:900;letter-spacing:6px">PRIME <span>CHESS</span></div>
      <div class=k style="position:absolute;left:0;right:0;bottom:28px;text-align:center;font-size:16px">WEEKLY WORKBOOK #{meta.get('number','01')}</div></div></body></html>"""
    for name, html, (w, h) in [("cover", cover, (1280, 720)), ("thumbnail", thumb, (600, 600))]:
        hp = out / f"{name}.html"; hp.write_text(html, encoding="utf-8")
        png = out / f"{name}.png"
        subprocess.run([W.find_browser(), "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                        f"--window-size={w},{h}", f"--screenshot={png.resolve()}", hp.resolve().as_uri()],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        hp.unlink()
        print(png)

if __name__ == "__main__":
    art(sys.argv[1], sys.argv[2])
