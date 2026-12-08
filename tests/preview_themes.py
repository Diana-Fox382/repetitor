"""Рисует окно репетитора во всех темах оформления и складывает снимки в один лист."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
UI = Path(tempfile.gettempdir()) / "rep_ui_themes"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "tmp").mkdir(exist_ok=True)
DEMO_IMG = Path("/mnt/user-data/uploads/feb0f6d3-image.png")
if DEMO_IMG.exists():
    img = core.fit_image(Image.open(DEMO_IMG), 1568, 1150000)
else:  # без настоящего снимка рисуем серую заглушку размером с окно
    img = Image.new("RGB", (1280, 800), "#3a3a3a")
img.save(UI / "tmp" / "demo.png")
rec = core.ImageRec("demo", "tmp/demo.png", "", "image/png", img.width, img.height, "окно «Adobe Illustrator»")
rec.screen, rec.hwnd = (0, 0, img.width, img.height), 1

DEMO = """Рог уже выглядит аккуратно. Чтобы он стал живее, не хватает **асимметрии**.

```overlay 1
<circle cx="355" cy="328" r="34" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<text x="400" y="340" font-size="24" fill="#ff3b6b" stroke="#ffffff" stroke-width="6" paint-order="stroke">точка ширины</text>
```

Возьми **Width Tool** (`Shift+W`) и потяни верхнюю ручку с зажатым `Alt`. Могу сделать это за тебя:

```illustrator
// Сделаю наружный край рога выпуклее
REP.say("Готово");
```
"""
THEMES = [("classic", "Классика"), ("glass", "Лавандовое стекло"), ("soft", "Софт: коралл"), ("soft-mint", "Софт: мята"), ("clay", "Тактильная"), ("sis", "Special for sis")]

html = core.render_reply(DEMO, [rec])
att = {"id": "demo", "url": "tmp/demo.png", "w": rec.w, "h": rec.h, "label": rec.label}
convo = (f"app.addUser('Как сделать рог живее?', [{json.dumps(att)}]);"
         f"app.startAi(); app.onDone({json.dumps(html)}, '');"
         "document.querySelector('#in').value='А капельку мягкости?';"
         "document.querySelector('#in').dispatchEvent(new Event('input'));")
errors = []
shots = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    for key, title in THEMES:
        for what in ("chat", "card"):
            pg = b.new_page(viewport={"width": 420, "height": 760}, device_scale_factor=2)
            pg.on("pageerror", lambda e: errors.append(f"{key}: {e}"))
            pg.on("console", lambda m: errors.append(f"{key}: {m.text}") if m.type == "error" else None)
            pg.goto((UI / "index.html").as_uri())
            pg.evaluate("t => app.setInfo({hotkey_display:'F9', hotkey_error:'', on_top:true, default_question:'', theme: t})", key)
            if what in ("chat", "card"):
                pg.evaluate(convo)
            else:
                pg.evaluate("""document.querySelector('#set').classList.add('open');
                  document.querySelector('#sUrl').value='https://ddtnew.com/v1'; document.querySelector('#sKey').value='sk-xxxxxxxxxxxx';
                  document.querySelector('#sModel').value='gpt-6.2-sol';
                  document.querySelector('#chk').innerHTML='<span class="ok">✓ Связь есть.</span> Модель ответила: «Да»';""")
            pg.wait_for_timeout(500)
            pg.evaluate("document.querySelector('#log').scrollTop = %s" % ("0" if what == "chat" else "1e6"))
            path = OUT / f"theme_{key}_{what}.png"
            pg.screenshot(path=str(path))
            shots.append((key, title, what, path))
            pg.close()
    b.close()

# лист: темы в ряд, сверху начало ответа, снизу его конец с карточкой «Сделать в Illustrator»
W, H, GAP, HEAD = 420, 760, 28, 64
sheet = Image.new("RGB", (len(THEMES) * W + (len(THEMES) + 1) * GAP, 2 * H + 3 * GAP + HEAD), "#f4f1ee")
d = ImageDraw.Draw(sheet)
try:
    f = ImageFont.truetype(str(SRC / "ui" / "fonts" / "Nunito.ttf"), 30)
    f.set_variation_by_axes([800])
except Exception:
    f = ImageFont.load_default()
for i, (key, title) in enumerate(THEMES):
    x = GAP + i * (W + GAP)
    d.text((x + W / 2, GAP + 22), title, font=f, fill="#3a332e", anchor="mm")
    for j, what in enumerate(("chat", "card")):
        im = Image.open(OUT / f"theme_{key}_{what}.png").resize((W, H), Image.LANCZOS)
        y = HEAD + GAP + j * (H + GAP)
        sheet.paste(im, (x, y))
sheet.save(OUT / "themes_sheet.png", optimize=True)
print("\n".join(errors) or "no page errors", "->", OUT / "themes_sheet.png")
