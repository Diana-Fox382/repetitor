"""Старые пути Windows используют новый логотип, а экспорт воспроизводим."""
from pathlib import Path
import re
import sys
from PIL import Image
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import make_icons

png = ROOT / "ui" / "img" / "repetitor-logo.png"
with Image.open(png) as im:
    assert im.size == (512, 512) and im.mode == "RGBA"
    assert im.getchannel("A").getextrema() == (0, 255)
    source = im.copy()
seen = set()
for theme in make_icons.THEMES:
    path = ROOT / "icons" / (theme + ".ico")
    seen.add(path.read_bytes())
    with Image.open(path) as im:
        assert im.format == "ICO"
        assert im.ico.sizes() == {(s, s) for s in make_icons.SIZES}
        for size in make_icons.SIZES:
            expected = source.resize((size,size),Image.Resampling.LANCZOS)
            assert im.ico.getimage((size,size)).convert("RGBA").tobytes() == expected.tobytes()
assert len(seen) == 1
html = (ROOT / "ui" / "index.html").read_text("utf-8")
assert re.search(r'<link rel="icon"[^>]+img/repetitor-logo\.png', html)
assert html.count('<img class="app-logo"') == 3
print("PASS logo, transparency, nine Windows sizes, every theme, app title and chat")
