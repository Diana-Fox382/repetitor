"""Бабочка в шапке окна: лежит ровно на логотипе, машет редко и медленно, не мешает печатать, читать и работать по помидору.
Часы в странице подменены: десять минут проходят за секунду."""
import io
import os
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageStat
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "out"
OUT.mkdir(exist_ok=True)
fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


OPTS = {"focus": 25, "short": 5, "long": 15, "every": 4, "auto": False, "sound": True, "voice": True}


def pomo(status, phase):
    return {"status": status, "phase": phase, "left": 1500, "total": 1500, "over": 0, "series": 1, "counted": True, "next": "short", "done": 1, "work": 0, "opts": OPTS}


with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=os.environ.get("REPETITOR_TEST_BROWSER"))
    errs = []

    def page(scale=1.0, broken=False, still=False, theme="classic"):
        pg = b.new_page(viewport={"width": 480, "height": 700}, device_scale_factor=scale, reduced_motion="reduce" if still else "no-preference")
        pg.on("pageerror", lambda e: errs.append(str(e)))
        if broken:
            pg.route("**/butterfly.webp", lambda r: r.abort())
        pg.clock.install()
        pg.goto((ROOT / "ui" / "index.html").as_uri())
        pg.clock.pause_at(pg.evaluate("Date.now()") + 5)    # дальше часы идут, только когда их двигают
        pg.evaluate("t => { applyTheme(t); app.eye(true); }", theme)
        if not broken:
            pg.wait_for_function("document.querySelector('.brand').classList.contains('live')")
        return pg

    def brand(pg):
        r = pg.locator("#bEye").bounding_box()
        return Image.open(io.BytesIO(pg.screenshot(clip={"x": r["x"] - 4, "y": r["y"] - 4, "width": 56, "height": 56}))).convert("RGB")

    def spread(im):
        """Ширина бабочки: где картинка отличается от фона в углу."""
        d = ImageChops.difference(im, Image.new("RGB", im.size, im.getpixel((1, 1)))).convert("L").point(lambda v: 255 if v > 70 else 0)
        box = d.getbbox()
        return box[2] - box[0] if box else 0

    flaps = lambda pg: pg.evaluate("app.butterfly.state.flaps")

    for scale in (1.0, 1.25, 1.5, 2.0):
        pg = page(scale)
        r = pg.evaluate("""() => { const q = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; };
          return {w: q(document.querySelector('.wings')), l: q(document.querySelector('.brand .app-logo')), px: document.querySelector('.wings').width}; }""")
        alive = brand(pg)
        pg.evaluate("document.querySelector('.brand').classList.remove('live')")
        pg.clock.run_for(400)
        plain = brand(pg)
        diff = sum(ImageStat.Stat(ImageChops.difference(alive, plain)).mean) / 3
        check(f"x{scale}: at rest the wings lie exactly on the logo, dot to dot", all(abs(a - c) < .6 for a, c in zip(r["w"], r["l"])) and r["px"] == round(48 * scale) and diff < 3, f"{r} {diff:.2f}")
        pg.close()

    pg = page()
    check("opened: sits still at first", flaps(pg) == 0)
    pg.clock.run_for(1600)
    check("then greets once", flaps(pg) == 1)
    pg.clock.run_for(3000)
    pg.evaluate("app.butterfly.flap()")
    seen = []
    for _ in range(11):
        seen.append(spread(brand(pg)))
        pg.clock.run_for(200)
    top = seen.index(min(seen))
    check("a flap takes two seconds: the wings fold and open again", seen[0] == seen[-1] == max(seen) > 40 and min(seen) < seen[0] * .5 and 3 <= top <= 6
          and seen[:top + 1] == sorted(seen[:top + 1], reverse=True) and seen[top:] == sorted(seen[top:]), str(seen))
    pg.clock.run_for(600_000)
    n = flaps(pg) - 2
    check("ten minutes in the window: a flap every half a minute", 12 <= n <= 27, str(n))

    def quiet(name, on, off="", long=300_000):
        n = flaps(pg)
        pg.evaluate(on)
        pg.clock.run_for(long)
        check(name, flaps(pg) == n, str(flaps(pg) - n))
        if off:
            pg.evaluate(off)
    quiet("the answer is being written: sits still", "S.busy = true", "S.busy = false")
    quiet("she works in another program: sits still", "document.hasFocus = () => false", "delete document.hasFocus")
    n = flaps(pg)
    for _ in range(40):
        pg.keyboard.press("a")
        pg.clock.run_for(5000)
    check("she is typing: sits still", flaps(pg) == n, str(flaps(pg) - n))
    pg.evaluate("s => app.pomodoro(s)", pomo("run", "focus"))
    quiet("pomodoro is running: sits still", "0")
    pg.evaluate("s => app.pomodoro(s)", pomo("run", "short"))
    n = flaps(pg)
    pg.clock.run_for(300_000)
    check("in a break she may flap", flaps(pg) > n + 4, str(flaps(pg) - n))
    pg.evaluate("s => app.pomodoro(s)", pomo("run", "focus"))
    pg.clock.run_for(3000)
    n = flaps(pg)
    r = pg.locator("#bEye").bounding_box()
    pg.mouse.move(r["x"] + 20, r["y"] + 20)
    pg.clock.run_for(100)
    check("the mouse is on her: greets even during a pomodoro", flaps(pg) == n + 1)
    pg.mouse.move(r["x"] + 26, r["y"] + 24)
    pg.clock.run_for(60_000)
    check("and once, while the mouse stays", flaps(pg) == n + 1)
    pg.mouse.move(300, 400)
    pg.clock.run_for(3000)
    pg.evaluate("applyTheme('sis')")
    check("the skull theme: no wings at all", pg.evaluate("app.butterfly.flap()") is False and pg.locator(".wings").is_hidden())
    pg.evaluate("applyTheme('glass')")
    check("back to another theme: she is here", pg.evaluate("app.butterfly.flap()") is True and pg.locator(".wings").is_visible())
    pg.close()

    pg = page(still=True)
    pg.clock.run_for(300_000)
    check("animation is switched off in Windows: never moves", flaps(pg) == 0 and spread(brand(pg)) > 40)
    pg.close()
    pg = page(broken=True)
    pg.clock.run_for(60_000)
    check("the wings did not load: the still logo stays", pg.evaluate("getComputedStyle(document.querySelector('.brand .app-logo')).opacity") == "1" and spread(brand(pg)) > 40)
    pg.close()

    # все темы: как это выглядит
    sheet = Image.new("RGB", (6 * 250, 2 * 130), "#fff")
    for i, theme in enumerate(("classic", "glass", "soft", "soft-mint", "clay", "sis")):
        pg = page(2.0, theme=theme)
        for j, wait in enumerate((200, 2100)):
            pg.clock.run_for(wait)
            im = Image.open(io.BytesIO(pg.screenshot(clip={"x": 0, "y": 0, "width": 120, "height": 62}))).convert("RGB")
            sheet.paste(im, (i * 250, j * 130))
        pg.close()
    sheet.save(OUT / "butterfly.png")
    check("no page errors", not errs, str(errs[:3]))
    b.close()

print("fails:", fails)
sys.exit(1 if fails else 0)
