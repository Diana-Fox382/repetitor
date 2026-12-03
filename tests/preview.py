"""Рисует превью окна репетитора с демонстрационным ответом (Playwright + Chrome)."""
import json
import shutil
import tempfile
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
UI = Path(tempfile.gettempdir()) / "rep_ui"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "tmp").mkdir(exist_ok=True)
img = core.fit_image(Image.open("/mnt/user-data/uploads/feb0f6d3-image.png"), 1568, 1150000)
img.save(UI / "tmp" / "demo.png")
rec = core.ImageRec("demo", "tmp/demo.png", "", "image/png", img.width, img.height, "окно «Adobe Illustrator»")

DEMO = """Рог уже выглядит аккуратно: острие ровно в конечной точке, сужение плавное. Чтобы он стал живее, как в оригинале, не хватает асимметрии.

**1. Сейчас обе стороны одинаковые.** Точка ширины в середине раздувает рог симметрично, поэтому края изгибаются почти зеркально.

```overlay 1
<circle cx="355" cy="328" r="34" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<line x1="470" y1="450" x2="393" y2="369" stroke="#ff3b6b" stroke-width="4"/>
<path d="M382,357 L398,364 L388,373 Z" fill="#ff3b6b"/>
<text x="400" y="488" font-size="24" fill="#ff3b6b" stroke="#ffffff" stroke-width="6" paint-order="stroke">точка ширины</text>
```

**2. Сделай края разными.** Возьми Width Tool (Shift+W) и потяни верхнюю ручку этой точки с зажатым **Alt**: наружный край станет выпуклее, а внутренний останется спокойным.

```svg
<svg viewBox="0 0 600 275" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, sans-serif">
  <text x="160" y="26" text-anchor="middle" font-size="15" fill="#333">Сейчас: симметрично</text>
  <text x="460" y="26" text-anchor="middle" font-size="15" fill="#333">С Alt: одна сторона</text>
  <path d="M70,235 C85,150 150,95 255,60 C190,100 140,165 130,240 Z" fill="#62283a"/>
  <path d="M370,235 C360,120 445,70 555,60 C505,90 450,150 430,240 Z" fill="#62283a"/>
  <path d="M370,235 C360,120 445,70 555,60" fill="none" stroke="#ff3b6b" stroke-width="3"/>
  <text x="160" y="264" text-anchor="middle" font-size="13" fill="#666">края изогнуты одинаково</text>
  <text x="460" y="264" text-anchor="middle" font-size="13" fill="#666">наружный выпуклый, внутренний ровный</text>
</svg>
```

**3. Острие.** Сейчас оно идеально острое. Если хочешь капельку мягкости, поставь на самом конце ширину 1 px и включи Round Cap.

```overlay 1 crop=610,95,170,120
<circle cx="707" cy="160" r="13" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<text x="655" y="196" font-size="9" fill="#ff3b6b" stroke="#ffffff" stroke-width="4" paint-order="stroke">острие</text>
```
"""

html = core.render_reply(DEMO, [rec])
user_att = {"id": "demo", "url": "tmp/demo.png", "w": rec.w, "h": rec.h, "label": rec.label}

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    errors = []

    def shot(name, w, h, script, settings=False):
        pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
        pg.on("console", lambda m: errors.append(f"{name}: {m.type}: {m.text}") if m.type in ("error", "warning") else None)
        pg.on("pageerror", lambda e: errors.append(f"{name}: pageerror: {e}"))
        pg.goto((UI / "index.html").as_uri())
        pg.evaluate("app.setInfo({hotkey_display:'F9', hotkey_error:'', on_top:true, default_question:''})")
        if script:
            pg.evaluate(script)
        if settings:
            pg.evaluate("document.querySelector('#set').classList.add('open'); document.querySelector('#sUrl').value='https://api.example.ru/v1'; "
                        "document.querySelector('#sKey').value='sk-xxxxxxxxxxxx'; document.querySelector('#sModel').value='claude-sonnet-5-5'; "
                        "document.querySelector('#chk').innerHTML='<span class=\"ok\">✓ Связь есть.</span> Модель ответила: «Да»\\n<span class=\"ok\">✓ Картинки видит.</span> На вопрос про круг: «Красный»';")
        pg.wait_for_timeout(400)
        pg.evaluate("document.querySelector('#log').scrollTop = 0")
        pg.screenshot(path=str(OUT / name))
        pg.close()

    convo = (f"app.addUser('Как сделать, чтобы рог выглядел живее, как в оригинале?', [{json.dumps(user_att)}]);"
             f"app.startAi(); app.onDone({json.dumps(html)}, '');"
             f"document.querySelector('#in').value='А как сделать капельку мягкости?';"
             f"document.querySelector('#in').dispatchEvent(new Event('input'));")
    shot("preview_chat.png", 480, 1540, convo)
    shot("preview_empty.png", 480, 800, "")
    shot("preview_settings.png", 480, 800, "", settings=True)
    shot("preview_window.png", 480, 800, convo)
    b.close()
print("\n".join(errors) or "no console errors")
