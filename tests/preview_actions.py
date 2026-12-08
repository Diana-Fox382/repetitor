"""Превью новых частей во всех темах: своя шапка окна, кнопки у сообщений, правка вопроса.
Запуск: python tests/preview_actions.py  ->  tests/out/actions_sheet.png и tests/out/titlebars.png"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
UI = Path(tempfile.gettempdir()) / "rep_ui_actions"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "tmp").mkdir(exist_ok=True)
DEMO_IMG = Path("/mnt/user-data/uploads/feb0f6d3-image.png")
img = core.fit_image(Image.open(DEMO_IMG), 1568, 1150000) if DEMO_IMG.exists() else Image.new("RGB", (1280, 800), "#555")
img.save(UI / "tmp" / "demo.png")
att = {"id": "demo", "url": "tmp/demo.png", "w": img.width, "h": img.height, "label": "окно «Adobe Illustrator»"}
THEMES = ["classic", "glass", "soft", "soft-mint", "clay", "sis"]

A1 = core.render_reply("Через **File → Export → Export As**. В списке форматов выбери PNG, отметь *Use Artboards*, "
                       "если нужен только холст, и нажми Export.", [])
A2 = core.render_reply("Прозрачный фон включается в следующем окне, **PNG Options**:\n\n1. В поле *Background Color* выбери "
                       "**Transparent**.\n2. Разрешение поставь *High (300 ppi)*, если картинка для печати.", [])
CHAT = f"""(() => {{
  app.addUser('как экспортировать в пнг', [{json.dumps(att)}]); app.startAi(); app.onDone({json.dumps(A1)}, '', 2);
  document.querySelectorAll('.msg.user')[0].dataset.turn = 1;
  app.addUser('а как сделать прозрачный фон ну то есть чтобы', []); app.startAi(); app.onDone({json.dumps(A2)}, '', 4);
  document.querySelectorAll('.msg.user')[1].dataset.turn = 3;
}})()"""

errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

    def page(theme, w=480, h=760):
        pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
        pg.on("pageerror", lambda e: errors.append(f"{theme}: {e}"))
        pg.on("console", lambda m: errors.append(f"{theme}: {m.text}") if m.type == "error" else None)
        pg.goto((UI / "index.html").as_uri())
        pg.evaluate("""window.pywebview = {api: {send: async () => ({ok: true, turn: 9}), stop: async () => true,
            theme_chrome: async () => true, edit: async () => ({ok: true, turn: 9})}};""")
        pg.evaluate("""t => { app.setInfo({hotkey_display: 'F9', theme: t, frameless: true, maxed: false, voice_enabled: true});
            app.setVoice({state: 'ready', can_speak: true, can_listen: true}); }""", theme)
        return pg

    for t in THEMES:
        pg = page(t)
        pg.evaluate(CHAT)
        pg.wait_for_timeout(500)
        pg.hover(".msg.user:not(.last) .bubble, .msg.user:not(.last) .thumbs")
        pg.wait_for_timeout(300)
        pg.screenshot(path=str(OUT / f"actions_{t}_chat.png"))
        pg.mouse.move(470, 400)
        pg.click(".msg.user:not(.last) .act[data-act=edit]", force=True)
        pg.wait_for_timeout(400)
        pg.evaluate("document.querySelector('#log').scrollTop = 0")
        pg.wait_for_timeout(100)
        pg.screenshot(path=str(OUT / f"actions_{t}_edit.png"))
        pg.close()
        # «Оценить работу»: выбор режима, прошлый режим отмечен
        pg = page(t)
        pg.evaluate(CHAT)
        pg.evaluate("S.rateLast = 'loving'; document.querySelector('#in').value = 'брови'; openRate()")
        pg.wait_for_timeout(500)
        pg.screenshot(path=str(OUT / f"actions_{t}_rate.png"))
        pg.close()
        # шапка в натуральную величину при самой узкой ширине и при обычной
        for w in (380, 520):
            pg = page(t, w=w, h=200)
            pg.hover("#wClose")
            pg.wait_for_timeout(300)
            pg.screenshot(path=str(OUT / f"titlebar_{t}_{w}.png"), clip={"x": 0, "y": 0, "width": w, "height": 64})
            pg.close()
    b.close()

G = 20
cols = []
for t in THEMES:
    ims = [Image.open(OUT / f"actions_{t}_{n}.png") for n in ("chat", "edit", "rate")]
    cols.append([im.resize((480, round(im.height * 480 / im.width)), Image.LANCZOS) for im in ims])
W = len(cols) * 480 + (len(cols) + 1) * G
H = sum(im.height for im in cols[0]) + (len(cols[0]) + 1) * G
sheet = Image.new("RGB", (W, H), "#f4f1ee")
for i, col in enumerate(cols):
    y = G
    for im in col:
        sheet.paste(im, (G + i * (480 + G), y))
        y += im.height + G
sheet.save(OUT / "actions_sheet.png", optimize=True)

bars = [Image.open(OUT / f"titlebar_{t}_{w}.png") for t in THEMES for w in (520, 380)]
W = max(im.width for im in bars) + 2 * G
H = sum(im.height for im in bars) + (len(bars) + 1) * 12
strip = Image.new("RGB", (W, H), "#b9b4ae")
y = 12
for im in bars:
    strip.paste(im, (G, y))
    y += im.height + 12
strip.save(OUT / "titlebars.png", optimize=True)
print("\n".join(errors) or "no page errors", "->", OUT / "actions_sheet.png", OUT / "titlebars.png")
