"""Превью окна с голосом: разговор + полоска «Отвечаю голосом» и раздел настроек «Голос»."""
import json
import shutil
import tempfile
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
UI = Path(tempfile.gettempdir()) / "rep_ui_prev"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "tmp").mkdir(exist_ok=True)
img = core.fit_image(Image.open("/mnt/user-data/uploads/feb0f6d3-image.png"), 1568, 1150000)
img.save(UI / "tmp" / "demo.png")
rec = core.ImageRec("demo", "tmp/demo.png", "", "image/png", img.width, img.height, "окно «Adobe Illustrator»")
ANSWER = """```speak
Вижу, рог симметричный: обе стороны изогнуты одинаково. Возьми видс тул и потяни верхнюю ручку с зажатым альтом, тогда наружный край станет выпуклее.
```

**Сейчас обе стороны одинаковые.** Точка ширины в середине раздувает рог симметрично.

```overlay 1
<circle cx="355" cy="328" r="34" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<text x="400" y="488" font-size="24" fill="#ff3b6b" stroke="#ffffff" stroke-width="6" paint-order="stroke">точка ширины</text>
```

**Что сделать.** Width Tool (Shift+W), потяни верхнюю ручку точки с зажатым **Alt**: наружный край станет выпуклее, внутренний останется спокойным."""
html = core.render_reply(ANSWER, [rec])
att = {"id": "demo", "url": "tmp/demo.png", "w": rec.w, "h": rec.h, "label": rec.label}
READY = {"state": "ready", "can_speak": True, "can_listen": True, "stt": "large-v3-turbo, видеокарта",
         "rvc": "ivan_300e.pth", "rvc_gpu": True, "speakers": ["aidar", "eugene", "baya", "kseniya", "xenia"]}
INFO = {"hotkey_display": "F9", "hotkey_error": "", "voice_hotkey_display": "F10", "voice_hotkey_error": "",
        "on_top": True, "voice_enabled": True, "voice_muted": False, "voice_reply": "short", "voice": READY}
SETTINGS = {"api_format": "openai", "base_url": "https://api.example.ru/v1", "api_key": "sk-xxxxxxxx", "model": "claude-sonnet-5-5",
            "hotkey": "F9", "voice_enabled": True, "voice_hotkey": "F10", "voice_reply": "short", "voice_auto_send": True,
            "tts_speaker": "aidar", "rvc_model": "ivan_300e.pth", "rvc_index": "ivan.index", "rvc_pitch": 3,
            "rvc_index_rate": 0.66, "stt_model": "auto", "voice": READY,
            "files": {"models": ["ivan_300e.pth"], "indexes": ["ivan.index"]}}
errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 860}, device_scale_factor=2)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("s => { window.pywebview = {api: {get_settings: async () => s}}; }", SETTINGS)
    pg.evaluate("i => app.setInfo(i)", INFO)
    pg.evaluate(f"app.addUser('Как сделать, чтобы рог выглядел живее?', [{json.dumps(att)}]); app.startAi(); app.onDone({json.dumps(html)}, '');")
    pg.evaluate("app.speaking(true)")
    pg.wait_for_timeout(450)
    pg.evaluate("document.querySelector('#log').scrollTop = 0")
    pg.screenshot(path=str(OUT / "pv_chat.png"))
    pg.click("#bSet")
    pg.wait_for_timeout(300)
    pg.evaluate("document.querySelector('#set').scrollTop = document.querySelector('h3.sec').offsetTop - 10")
    pg.wait_for_timeout(200)
    pg.screenshot(path=str(OUT / "pv_settings.png"))
    b.close()
a, c = Image.open(OUT / "pv_chat.png"), Image.open(OUT / "pv_settings.png")
gap = 40
canvas = Image.new("RGB", (a.width + c.width + gap, max(a.height, c.height)), (245, 241, 243))
canvas.paste(a, (0, 0))
canvas.paste(c, (a.width + gap, 0))
canvas.save(OUT / "repetitor_voice_preview.png", optimize=True)
print("errors:", errors or "none", canvas.size)
