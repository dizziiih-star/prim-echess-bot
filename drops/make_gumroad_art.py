"""Cover (1280x720) and thumbnail (600x600) for a workbook on Gumroad, from its meta file."""
import json
import sys
from pathlib import Path

import chess

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import workbook as W  # noqa: E402


def art(meta_path, out_dir):
    meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    board = chess.Board(meta["cover_fen"])
    flipped = meta.get("flipped", False)
    name = W.THEMES[meta["theme"]]["name"]
    puzzles, number = W.PUZZLES, meta["number"]
    size = 104 if len(name) <= 8 else 80 if len(name) <= 14 else 64
    css = f"""@font-face{{font-family:M;src:url('{W.FONTS}/Montserrat-Black.ttf');font-weight:900}}
    @font-face{{font-family:M;src:url('{W.FONTS}/Montserrat-Bold.ttf');font-weight:700}}
    *{{margin:0;padding:0;box-sizing:border-box}} body{{background:{W.GOLD};color:{W.INK};font-family:M;overflow:hidden}}
    svg{{display:block;width:100%;height:100%}} .a{{position:absolute}}
    .brand{{display:flex;align-items:center;gap:14px;font-size:30px;font-weight:900}} .brand img{{width:50px;height:58px}}
    .t{{font-weight:900;line-height:1.0;letter-spacing:-.02em}}
    .pill{{display:inline-block;background:{W.INK};color:#fff4df;font-weight:900;border-radius:60px;white-space:nowrap}}
    .pic{{box-shadow:16px 20px 0 rgba(18,12,8,.22)}}"""
    picture = W.board_svg(board, flipped, size=560)
    cover = f"""<div class="a brand" style="left:66px;top:60px"><img src="{W.PAWN_LOGO}">PRIME CHESS</div>
      <div class="a" style="left:66px;top:178px;width:560px">
        <div style="font-weight:700;font-size:25px;letter-spacing:.16em">WEEKLY WORKBOOK #{number}</div>
        <div class="t" style="font-size:{size}px;margin:22px 0 26px">{name}</div>
        <div style="font-weight:700;font-size:29px;line-height:1.4">{puzzles} puzzles from real games.<br>Every answer explained.</div></div>
      <div class="a pill" style="left:66px;bottom:62px;font-size:30px;padding:16px 34px">{meta['pages']} printable pages</div>
      <div class="a pic" style="right:70px;top:80px;width:560px;height:560px">{picture}</div>"""
    thumb = f"""<div class="a" style="left:0;right:0;top:34px;text-align:center"><div class="t" style="font-size:{min(56, size - 24)}px">{name}</div></div>
      <div class="a pic" style="left:125px;top:124px;width:350px;height:350px">{picture}</div>
      <div class="a" style="left:0;right:0;top:512px;text-align:center"><span class="pill" style="font-size:30px;padding:12px 30px">{puzzles} puzzles</span></div>"""
    for file, body, (w, h) in (("cover", cover, (1280, 720)), ("thumbnail", thumb, (600, 600))):
        page = out / f"{file}.html"
        page.write_text(f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head>'
                        f'<body style="width:{w}px;height:{h}px;position:relative">{body}</body></html>', encoding="utf-8")
        png = out / f"{file}.png"
        png.unlink(missing_ok=True)
        # the headless window is a little shorter than asked, so ask for more and crop
        W.chrome("--hide-scrollbars", f"--window-size={w},{h + 120}", "--virtual-time-budget=5000",
                 f"--screenshot={png.resolve()}", page.resolve().as_uri())
        from PIL import Image
        Image.open(png).crop((0, 0, w, h)).save(png)
        page.unlink()
        print("      ", png)


if __name__ == "__main__":
    art(sys.argv[1], sys.argv[2])
