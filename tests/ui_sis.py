"""Тема «Special for sis»: картинка за чатом, плотность плашек, пиксельные заголовки, ровные значки.

Значки проверяются по снимку: у каждой кнопки поля слева и справа (и сверху и снизу) от значка равны
с точностью до точки, а клетка значка совпадает с клеткой рамки. Ещё: поля темы видны только в ней,
всё меняется сразу, «Закрыть» без сохранения возвращает как было, «Сохранить» отправляет всё в настройки."""
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_sis"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "bg").mkdir(exist_ok=True)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
Image.new("RGB", (360, 640), "#6b1420").save(UI / "bg" / "chat-0123456789ab.jpg")
Image.new("RGB", (360, 640), "#203a6b").save(UI / "bg" / "chat-ba9876543210.jpg")

INFO = {"hotkey_display": "F9", "theme": "sis", "on_top": True, "chat_bg": "bg/chat-0123456789ab.jpg",
        "plate_alpha": 90, "pixel_headings": True, "frameless": True, "cleanup": True, "journals": True}
INIT = """window.CALLS = [];
window.pywebview = {api: {
  ready: async () => (%(info)s),
  theme_chrome: async t => { CALLS.push(['chrome', t]); return true; },
  get_settings: async () => ({theme: 'sis', chat_bg: 'bg/chat-0123456789ab.jpg', plate_alpha: 90, pixel_headings: true,
                               base_url: 'https://x/v1', api_key: 'k', model: 'm'}),
  pick_chat_bg: async () => { CALLS.push(['pick']); return {url: 'bg/chat-ba9876543210.jpg', w: 360, h: 640}; },
  save_settings: async d => { CALLS.push(['save', d]); return Object.assign({}, %(info)s, {theme: d.theme, chat_bg: d.chat_bg,
                               plate_alpha: d.plate_alpha, pixel_headings: d.pixel_headings}); },
}};
window.addEventListener('load', () => window.dispatchEvent(new Event('pywebviewready')));""" % {"info": json.dumps(INFO)}

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + ("" if cond else "  " + str(extra)))
    if not cond:
        fails += 1


def margins(png: bytes, bright):
    """Поля от краёв кнопки до значка: значок светлый (кость) или красный, фон и рамка тёмные."""
    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    px = im.load()
    pts = [(x, y) for y in range(h) for x in range(w) if bright(px[x, y])]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), w - 1 - max(xs), min(ys), h - 1 - max(ys)


errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    for dsf in (1, 1.25, 1.5, 2):
        pg = b.new_page(viewport={"width": 480, "height": 800}, device_scale_factor=dsf)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.add_init_script(INIT)
        pg.goto((UI / "index.html").as_uri())
        pg.wait_for_function("document.documentElement.dataset.theme === 'sis'")
        pg.wait_for_timeout(300)
        cell = pg.evaluate("parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--px')) * devicePixelRatio")
        check(f"x{dsf}: a cell is whole screen dots", abs(cell - round(cell)) < 1e-6 and cell >= 2, cell)
        full = Image.open(io.BytesIO(pg.screenshot())).convert("RGB")
        for sel in ("#bHist", "#bNew", "#bPin", "#bSet", "#bSnap", "#bRate", "#bSend", "#wMin", "#wMax", "#wClose"):
            el = pg.locator(sel)
            if not el.is_visible():
                continue
            box = el.bounding_box()
            pad = pg.evaluate("s => getComputedStyle(document.querySelector(s)).paddingLeft", sel)
            x0, y0 = round(box["x"] * dsf), round(box["y"] * dsf)
            crop = full.crop((x0, y0, x0 + round(box["width"] * dsf), y0 + round(box["height"] * dsf)))
            buf = io.BytesIO(); crop.save(buf, "PNG")
            m = margins(buf.getvalue(), lambda q: q[1] > 80)  # значок: кость, тусклая кость или красный; рамка и фон темнее
            ok = m is not None and abs(m[0] - m[1]) <= 1 and abs(m[2] - m[3]) <= 1 and pad == "0px"
            check(f"x{dsf}: {sel} icon centered", ok, f"margins l r t b = {m}, padding {pad}, box {box}")
        pg.close()

    pg = b.new_page(viewport={"width": 480, "height": 800}, device_scale_factor=2)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.wait_for_function("document.documentElement.dataset.theme === 'sis'")
    root = "getComputedStyle(document.documentElement)"
    st = lambda: pg.evaluate("""() => ({bg: getComputedStyle(document.documentElement).getPropertyValue('--chat-bg').trim(),
        plate: getComputedStyle(document.documentElement).getPropertyValue('--plate').trim(),
        nobg: document.documentElement.classList.contains('nobg'),
        plain: document.documentElement.classList.contains('plainhead'),
        logbg: getComputedStyle(document.querySelector('#log')).backgroundImage})""")
    s = st()
    check("picture behind the chat", "chat-0123456789ab.jpg" in s["bg"] and "chat-0123456789ab.jpg" in s["logbg"] and not s["nobg"], s)
    check("plates 90%", s["plate"] == "0.9", s)
    pg.screenshot(path=str(OUT / "sis_empty.png"))

    pg.click("#bSet")
    pg.wait_for_selector("#set.open")
    check("theme fields shown in sis", pg.is_visible("#sBgPick") and pg.is_visible("#sPlate") and pg.is_visible("#sPixHead"))
    check("density shown", pg.inner_text("#sPlateV") == "90%")
    pg.fill("#sPlate", "50")
    pg.dispatch_event("#sPlate", "input")
    check("density applies at once", st()["plate"] == "0.5" and pg.inner_text("#sPlateV") == "50%", st())
    pg.uncheck("#sPixHead")
    check("headings switch at once", st()["plain"])
    pg.click("#sBgPick")
    pg.wait_for_function("document.querySelector('#sBgPick').dataset.bg === 'bg/chat-ba9876543210.jpg'")
    check("picked picture shown at once", "chat-ba9876543210.jpg" in st()["bg"])
    pg.screenshot(path=str(OUT / "sis_settings.png"))
    pg.click("#sBgClear")
    check("removed: stone instead", st()["nobg"] and st()["bg"] == "none" and pg.is_disabled("#sBgClear"))
    pg.select_option("#sTheme", "classic")
    check("theme fields hidden in other themes", not pg.is_visible("#sBgPick"))
    pg.select_option("#sTheme", "sis")
    pg.evaluate("closeSettings()")
    s = st()
    check("close without saving puts it back", "chat-0123456789ab.jpg" in s["bg"] and s["plate"] == "0.9" and not s["plain"], s)

    pg.click("#bSet")
    pg.wait_for_selector("#set.open")
    pg.fill("#sPlate", "70")
    pg.dispatch_event("#sPlate", "input")
    pg.uncheck("#sPixHead")
    pg.click("#sBgPick")
    pg.wait_for_function("document.querySelector('#sBgPick').dataset.bg === 'bg/chat-ba9876543210.jpg'")
    pg.click("#sSave")
    pg.wait_for_function("!document.querySelector('#set').classList.contains('open')")
    calls = pg.evaluate("CALLS")
    saved = [c[1] for c in calls if c[0] == "save"]
    d = saved[-1] if saved else {}
    check("save sends the look", d.get("theme") == "sis" and d.get("chat_bg") == "bg/chat-ba9876543210.jpg"
          and d.get("plate_alpha") == 70 and d.get("pixel_headings") is False, d)
    s = st()
    check("after save the new look stays", "chat-ba9876543210.jpg" in s["bg"] and s["plate"] == "0.7" and s["plain"], s)
    pg.close()
    b.close()

check("no page errors", not errors, errors[:3])
print("\nfails:", fails)
sys.exit(1 if fails else 0)
