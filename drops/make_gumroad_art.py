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
    body{{margin:0;background:{W.SUN};color:{W.INK};font-family:M}} .w{{position:relative;overflow:hidden;background:{W.SUN}}}
    .k{{font-weight:700}} .t{{font-weight:900;line-height:1.02;letter-spacing:-.02em}}
    .p{{display:inline-block;background:{W.INK};color:#fff4df;font-weight:900;border-radius:60px}}
    svg{{border-radius:10px;box-shadow:18px 22px 0 #120c0833}}"""
    title = meta["title"]
    size = 76 if len(title) <= 24 else 60 if len(title) <= 40 else 48
    pawn = (W.ROOT / "assets" / "brand" / "pawn.svg").resolve().as_uri()
    brand = (f'<div style="display:flex;align-items:center;gap:14px;font-size:30px;font-weight:900">'
             f'<img src="{pawn}" style="width:52px;height:58px">Prime Chess</div>')
    number = meta.get("number", "01")
    cover = f"""<html><head><meta charset="utf-8"><style>{css}</style></head><body><div class=w style="width:1280px;height:720px">
      <div style="position:absolute;left:70px;top:70px;width:560px">
      <div class=k style="font-size:26px">Weekly workbook #{number}</div>
      <div class=t style="font-size:{size}px;margin:24px 0">{title}</div>
      <div class=k style="font-size:24px;line-height:1.35;margin-bottom:34px">{meta.get('cover_line') or '5-page printable PDF, engine-checked'}</div>
      <div class=p style="font-size:30px;padding:14px 32px">5 printable pages</div></div>
      <div style="position:absolute;left:70px;bottom:46px">{brand}</div>
      <div style="position:absolute;right:70px;top:80px;width:560px;height:560px">{svg}</div></div></body></html>"""
    thumb = f"""<html><head><meta charset="utf-8"><style>{css}</style></head><body><div class=w style="width:600px;height:600px">
      <div class=t style="position:absolute;left:30px;right:30px;top:24px;height:110px;display:flex;align-items:center;justify-content:center;text-align:center;font-size:{min(44, size - 16)}px">{title}</div>
      <div style="position:absolute;left:135px;top:150px;width:330px;height:330px">{W.board_svg(fen, mv, flipped, 330, W.RED)}</div>
      <div style="position:absolute;left:0;right:0;bottom:30px;display:flex;justify-content:center">{brand}</div></div></body></html>"""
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
