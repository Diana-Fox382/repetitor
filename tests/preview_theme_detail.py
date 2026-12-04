"""Подробное превью одной темы: пустой экран, длинный ответ со всеми элементами, состояния
нижней панели и настройки целиком. Запуск: python tests/preview_theme_detail.py glass"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

THEME = sys.argv[1] if len(sys.argv) > 1 else "glass"
SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
UI = Path(tempfile.gettempdir()) / "rep_ui_detail"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "tmp").mkdir(exist_ok=True)
DEMO_IMG = Path("/mnt/user-data/uploads/feb0f6d3-image.png")
img = core.fit_image(Image.open(DEMO_IMG), 1568, 1150000) if DEMO_IMG.exists() else Image.new("RGB", (1280, 800), "#444")
img.save(UI / "tmp" / "demo.png")
rec = core.ImageRec("demo", "tmp/demo.png", "", "image/png", img.width, img.height, "окно «Adobe Illustrator»")
rec.screen, rec.hwnd = (0, 0, img.width, img.height), 1

DEMO = """Рог уже выглядит аккуратно. Чтобы он стал живее, не хватает **асимметрии**: сейчас обе стороны одинаковые.

```overlay 1
<circle cx="355" cy="328" r="34" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<text x="400" y="340" font-size="24" fill="#ff3b6b" stroke="#ffffff" stroke-width="6" paint-order="stroke">точка ширины</text>
```

### Что сделать

1. Возьми **Width Tool** (`Shift+W`).
2. Потяни верхнюю ручку с зажатым `Alt`: изменится только одна сторона.
3. Если перестаралась, `Ctrl+Z`.

> Совет: чем крупнее рог на экране, тем точнее я его вижу.

| Клавиша | Что делает |
|---|---|
| `Shift+W` | Width Tool |
| `Alt` | одна сторона |

Подробнее в [справке Adobe](https://helpx.adobe.com).

---

```svg
<svg viewBox="0 0 600 200" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, sans-serif">
  <path d="M70,180 C85,110 150,70 255,40 C190,80 140,125 130,185 Z" fill="#62283a"/>
  <path d="M370,180 C360,90 445,50 555,40 C505,70 450,115 430,185 Z" fill="#62283a"/>
  <text x="160" y="196" text-anchor="middle" font-size="13" fill="#666">было</text>
  <text x="460" y="196" text-anchor="middle" font-size="13" fill="#666">стало</text>
</svg>
```

```illustrator
// Сделаю наружный край рога выпуклее
REP.say("Готово");
```

```mouse
Показать, как потянуть ручку Width Tool с зажатым Alt.
```
"""

html = core.render_reply(DEMO, [rec])
att = {"id": "demo", "url": "tmp/demo.png", "w": rec.w, "h": rec.h, "label": rec.label}
mkey = list(core.MOUSE_TASKS)[-1]
CHAT = (f"app.addUser('Как сделать рог живее?', [{json.dumps(att)}]);"
        f"app.startAi(); app.onDone({json.dumps(html)}, 'Ответ обрезан: модель упёрлась в лимит длины.');"
        "(() => { const c = document.querySelector('.aiscript[data-script]'); const r = c.querySelector('.aires');"
        "  r.className = 'aires ok'; r.textContent = '✓ Готово\\nНовое лежит на отдельном слое «Репетитор …».';"
        "  c.querySelector('.airun').textContent = 'Выполнить ещё раз'; })();"
        f"app.mouseStep('{mkey}', 1, 'Беру Width Tool'); app.mouseStep('{mkey}', 2, 'Тяну ручку с Alt');"
        f"app.mouseDone('{mkey}', true, 'Готово: наружный край стал выпуклее', 2);"
        "app.addUser('А капельку мягкости?', []); app.startAi();"
        "app.onError('Ошибка 503. Модель сейчас перегружена у провайдера, это не у тебя.', true);"
        "app.addUser('Ещё раз?', []); app.startAi();")
STATES = (f"app.addAttachment({json.dumps(att)}, true);"
          "app.setVoice({state: 'ready', can_speak: true, can_listen: true}); app.voiceState('listening');"
          "app.marksShown('x', 30); toast('Снимок добавлен: окно «Adobe Illustrator»', 60000);"
          "document.querySelector('#in').value = 'А капельку мягкости?'; document.querySelector('#in').dispatchEvent(new Event('input'));")
SETTINGS = ("""(async () => {
  await openSettings();
  document.querySelector('#sUrl').value='https://ddtnew.com/v1'; document.querySelector('#sKey').value='sk-xxxxxxxxxxxx';
  document.querySelector('#sModel').value='gpt-6.2-sol'; document.querySelector('#sMarks').checked = true;
  document.querySelector('#vOn').checked = true; document.querySelector('#vAuto').checked = false;
  document.querySelector('#chk').innerHTML='<span class="ok">✓ Связь есть.</span> Модель ответила: «Да»\\n<span class="bad">✕ Картинки не видит.</span>';
})()""")

shots = {}
errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

    def page(h):
        pg = b.new_page(viewport={"width": 420, "height": h}, device_scale_factor=2)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.goto((UI / "index.html").as_uri())
        pg.evaluate("""window.pywebview = {api: {get_settings: async () => ({api_format:'openai', hotkey:'F9', screen_marks:true,
            theme:'%s', voice_enabled:true, voice_hotkey:'F10', voice_reply:'short', voice_auto_send:true, rvc_model:'', rvc_index:'',
            rvc_pitch:0, rvc_index_rate:0.66, tts_speaker:'aidar', stt_model:'auto', tts_engine:'silero',
            files:{models:['ivan.pth'], indexes:['ivan.index']},
            voice:{state:'missing', missing:['torch'], speakers:['aidar','eugene','baya','kseniya','xenia']}}),
          check: async () => ({}), stop: async () => true, send: async () => ({ok:true})}};""" % THEME)
        pg.evaluate("t => app.setInfo({hotkey_display:'F9', hotkey_error:'', on_top:true, default_question:'', theme:t, app_dir:'C:\\\\repetitor'})", THEME)
        return pg

    pg = page(760)
    pg.wait_for_timeout(400)
    pg.screenshot(path=str(OUT / f"detail_{THEME}_empty.png"))
    pg.close()

    pg = page(760)
    pg.evaluate(CHAT)
    pg.wait_for_timeout(600)
    h = pg.evaluate("document.querySelector('#log').scrollHeight") + 220
    pg.set_viewport_size({"width": 420, "height": min(h, 4000)})
    pg.wait_for_timeout(300)
    pg.evaluate("document.querySelector('#log').scrollTop = 0")
    pg.screenshot(path=str(OUT / f"detail_{THEME}_chat.png"))
    pg.close()

    pg = page(760)
    pg.evaluate(STATES)
    pg.wait_for_timeout(500)
    pg.screenshot(path=str(OUT / f"detail_{THEME}_states.png"))
    pg.close()

    pg = page(760)
    pg.evaluate(SETTINGS)
    pg.wait_for_timeout(500)
    h = pg.evaluate("document.querySelector('#set .card').scrollHeight") + 80
    pg.set_viewport_size({"width": 420, "height": h})
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / f"detail_{THEME}_settings.png"))
    pg.close()
    b.close()

# лист: четыре колонки в натуральную величину
cols = [OUT / f"detail_{THEME}_{n}.png" for n in ("empty", "states", "chat", "settings")]
ims = [Image.open(c) for c in cols]
ims = [im.resize((420, round(im.height * 420 / im.width)), Image.LANCZOS) for im in ims]
G = 24
W = sum(im.width for im in ims) + G * (len(ims) + 1)
H = max(im.height for im in ims) + 2 * G
sheet = Image.new("RGB", (W, H), "#f4f1ee")
x = G
for im in ims:
    sheet.paste(im, (x, G))
    x += im.width + G
sheet.save(OUT / f"detail_{THEME}_sheet.png", optimize=True)
print("\n".join(errors) or "no page errors", "->", OUT / f"detail_{THEME}_sheet.png", sheet.size)
