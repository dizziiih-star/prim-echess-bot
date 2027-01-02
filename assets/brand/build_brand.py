"""Render profile pictures and banners from the mascot SVG.

  tools/venv/Scripts/python.exe assets/brand/build_brand.py
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
FONTS = (HERE.parent / "fonts").as_uri()
NIGHT, DARK, LIGHT, IVORY, GOLD, RED = "#120c08", "#7d4f2e", "#dcbb8a", "#fff4df", "#ffc93c", "#ff5a45"


def pawn(crown: bool = True, body: str = NIGHT, eyes: bool = True) -> str:
    """The Prime Chess pawn, drawn in a 400 x 440 box. The crown is the promotion it is working on."""
    out = f"""<g fill="{body}"><circle cx="200" cy="190" r="86"/><rect x="112" y="262" width="176" height="36" rx="18"/>
      <path d="M152 290h96c4 52 22 84 52 108H100c30-24 48-56 52-108z"/><rect x="72" y="386" width="256" height="50" rx="20"/></g>"""
    if eyes:
        out += f'<g fill="{IVORY}"><circle cx="172" cy="186" r="19"/><circle cx="228" cy="186" r="19"/></g><g fill="{NIGHT}"><circle cx="177" cy="182" r="9"/><circle cx="233" cy="182" r="9"/></g>'
    if crown:
        out += f'<g transform="rotate(-8 200 110)" fill="{RED}"><path d="M126 122 112 34l46 38 42-58 42 58 46-38-14 88z"/><rect x="124" y="112" width="152" height="24" rx="10"/></g>'
    return out


def svg(inner: str, box: str, attrs: str = "") -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" {attrs}>{inner}</svg>'


def icon() -> str:
    return svg(f'<rect width="512" height="512" fill="{GOLD}"/><g transform="translate(84 66) scale(.86)">{pawn()}</g>', "0 0 512 512")


def climb(size: int, n: int = 8) -> str:
    """Pawns walking up the board; the last one gets the crown."""
    out = ""
    for i in range(n):
        tile = DARK if i % 2 else LIGHT
        out += f'<div style="width:{size}px;height:{size}px;background:{tile};position:relative">' + svg(
            pawn(crown=i == n - 1, body=NIGHT, eyes=i == n - 1), "0 0 400 440",
            f'style="position:absolute;left:{size * .14}px;bottom:{size * .1}px;width:{size * .72}px;opacity:{1 if i == n - 1 else .25 + .07 * i};overflow:visible"') + "</div>"
    return f'<div style="display:flex">{out}</div>'


def page(w: int, h: int, body: str) -> str:
    return f"""<style>@font-face{{font-family:M;font-weight:900;src:url({FONTS}/Montserrat-Black.ttf)}}
    @font-face{{font-family:M;font-weight:700;src:url({FONTS}/Montserrat-Bold.ttf)}}
    *{{margin:0;box-sizing:border-box}}body{{width:{w}px;height:{h}px;overflow:hidden;background:{GOLD};color:{NIGHT};font-family:M;position:relative}}
    svg{{display:block}}</style>{body}"""


def banner(w: int, h: int, scale: float, strip: bool = True) -> str:
    s = lambda v: round(v * scale)
    tile = -(-w // 16)
    row = f'<div style="position:absolute;left:0;bottom:0;display:flex">{climb(tile)}{climb(tile)}</div>' if strip else ""
    return page(w, h, f"""{row}<div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;gap:{s(70)}px">
      {svg(pawn(), "60 0 280 440", f'style="width:{s(210)}px;overflow:visible"')}
      <div><div style="font-weight:900;font-size:{s(136)}px;line-height:1;letter-spacing:-.03em">Prime Chess</div>
      <div style="font-weight:700;font-size:{s(44)}px;margin-top:{s(22)}px">Every pawn can become a queen.</div></div></div>""")


def main() -> None:
    (HERE / "pawn.svg").write_text(svg(pawn(), "0 0 400 440"), encoding="utf-8")
    (HERE / "icon.svg").write_text(icon(), encoding="utf-8")
    jobs = {"pfp.png": (1000, 1000, page(1000, 1000, icon())),
            "youtube_banner.png": (2560, 1440, banner(2560, 1440, 1.0)),
            "facebook_cover.png": (1640, 624, banner(1640, 624, 0.86)),
            "og.png": (1200, 630, banner(1200, 630, 0.72))}
    with sync_playwright() as p:
        b = p.chromium.launch()
        for name, (w, h, html) in jobs.items():
            tmp = HERE / "_tmp.html"
            tmp.write_text(html, encoding="utf-8")
            pg = b.new_page(viewport={"width": w, "height": h})
            pg.goto(tmp.as_uri())
            pg.evaluate("document.fonts.ready")
            pg.screenshot(path=str(HERE / name))
            pg.close()
            tmp.unlink()
        b.close()


if __name__ == "__main__":
    main()
