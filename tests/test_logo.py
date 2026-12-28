"""Старые пути Windows используют новый логотип, а экспорт воспроизводим."""
from pathlib import Path
import re
import sys
from PIL import Image
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import make_icons
import pixel_art

png = ROOT / "ui" / "img" / "repetitor-logo.png"
with Image.open(png) as im:
    assert im.size == (512, 512) and im.mode == "RGBA"
    assert im.getchannel("A").getextrema() == (0, 255)
    source = im.copy()
canvas = make_icons.windows_canvas(source)
assert canvas.width < source.width
source_bounds = source.getchannel("A").point(lambda a: 255 if a >= 4 else 0).getbbox()
assert canvas.width == canvas.height == max(source_bounds[2] - source_bounds[0], source_bounds[3] - source_bounds[1])
alpha = canvas.getchannel("A").point(lambda a: 255 if a >= 8 else 0)
bounds = alpha.getbbox()
assert bounds and bounds[2] - bounds[0] > .9 * canvas.width
assert canvas.getpixel((0, 0))[3] == 0
seen = set()
for theme in make_icons.THEMES:
    path = ROOT / "icons" / (theme + ".ico")
    seen.add(path.read_bytes())
    with Image.open(path) as im:
        assert im.format == "ICO"
        assert im.ico.sizes() == {(s, s) for s in make_icons.SIZES}
        for size in make_icons.SIZES:
            expected = canvas.resize((size,size),Image.Resampling.LANCZOS)
            assert im.ico.getimage((size,size)).convert("RGBA").tobytes() == expected.tobytes()
assert len(seen) == 1
sis = ROOT / "icons" / "sis.ico"
assert sis.read_bytes() not in seen
with Image.open(sis) as im:
    assert im.ico.sizes() == {(s, s) for s in make_icons.SIZES}
    for size in make_icons.SIZES:
        assert im.ico.getimage((size, size)).convert("RGBA").tobytes() == pixel_art.icon_image(size).tobytes()
with Image.open(ROOT / "ui/img/sis-logo.png") as im:
    assert im.size == (64, 64)
    assert im.convert("RGBA").tobytes() == pixel_art.icon_image(64).tobytes()
html = (ROOT / "ui" / "index.html").read_text("utf-8")
assert re.search(r'<link id="appFavicon" rel="icon"[^>]+img/repetitor-logo\.png', html)
assert html.count('<img class="app-logo"') == 3
print("PASS common butterfly and sister skull, nine Windows sizes, transparency and favicon")
