"""Значок вместо окна со стороны страницы: логотип в шапке это кнопка во всех темах, за него окно по-прежнему перетаскивают,
галочка автозапуска в настройках показывает то, что записано в Windows."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_ui_eye"
shutil.rmtree(TMP, ignore_errors=True)
shutil.copytree(SRC / "ui", TMP / "ui")
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


INIT = """window.FOLD = []; window.DRAG = 0; window.AUTO = {on: false, other: '', windows: true}; window.ASKED = []; window.FOLDS = true;
window.pywebview = {api: {ready: async () => ({hotkey_display: 'F9', theme: 'classic', program: 'illustrator', frameless: true, eye: true,
    voice_enabled: true, voice: {state: 'ready', can_speak: true, can_listen: true}, journals: true, cleanup: true}),
  theme_chrome: async () => true, stop_speaking: async () => {}, get_settings: async () => ({theme: window.THEME || 'classic'}),
  shell_menu: async () => ({on: false, windows: true}), win_drag: async () => { DRAG++; return {ok: true, max: false}; }, win_max: async () => ({max: true}),
  eye_fold: async box => { FOLD.push(box); return FOLDS; },
  autostart: async on => { ASKED.push(on); if (AUTO.error) return AUTO; if (on !== null) AUTO.on = on; return Object.assign({}, AUTO, {other: AUTO.on ? '' : AUTO.other}); }}};"""

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("REPETITOR_TEST_BROWSER"))
    errs = []

    def page(width=480, scale=1.0):
        pg = b.new_page(viewport={"width": width, "height": 700}, device_scale_factor=scale)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.add_init_script(INIT)
        pg.goto((TMP / "ui" / "index.html").as_uri())
        pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        pg.wait_for_selector("#bEye:not([hidden])")
        return pg

    pg = page(scale=1.5)
    box = pg.locator(".brand .app-logo").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    pg.mouse.click(x, y)
    pg.wait_for_function("FOLD.length === 1")
    got = pg.evaluate("FOLD[0]")
    check("a click on the logo folds the window; its place goes in screen pixels", abs(got["x"] - x * 1.5) < 1 and abs(got["y"] - y * 1.5) < 1 and got["size"] == 72, str(got))
    pg.mouse.move(x, y)
    pg.mouse.down()
    pg.mouse.move(x + 2, y + 1)
    pg.mouse.up()
    check("a trembling hand: still a click", pg.evaluate("FOLD.length") == 2 and pg.evaluate("DRAG") == 0)
    pg.mouse.move(x, y)
    pg.mouse.down()
    pg.mouse.move(x + 30, y + 12)
    pg.mouse.move(x, y)
    pg.mouse.up()
    check("the window is dragged by the logo as before, and does not fold", pg.evaluate("FOLD.length") == 2 and pg.evaluate("DRAG") == 1, str(pg.evaluate("[FOLD.length, DRAG]")))
    pg.mouse.click(x, y)
    check("the next click works again", pg.evaluate("FOLD.length") == 3)
    pg.focus("#bEye")
    pg.keyboard.press("Enter")
    check("from the keyboard too", pg.evaluate("FOLD.length") == 4)
    pg.evaluate("FOLDS = false")
    pg.mouse.click(x, y)
    pg.wait_for_function("document.querySelector('#toast').textContent.includes('Не получилось свернуть')")
    check("did not fold: it says so", True)
    pg.evaluate("app.setInfo({eye: false})")
    check("not Windows: the logo is just a logo", pg.locator("#bEye").is_hidden())
    pg.close()

    # все темы в самом узком окне: кнопка ровно на логотипе и не залезает на соседнюю
    for theme in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        pg = page(380)
        pg.evaluate("t => app.setInfo({theme: t})", theme)
        r = pg.evaluate("""() => { const q = e => e.getBoundingClientRect(), b = q(document.querySelector('#bEye')), l = q(document.querySelector('.brand .app-logo'));
          const next = q([...document.querySelectorAll('.top .ib')].find(e => e.offsetParent)), top = q(document.querySelector('.top'));
          const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
          return {b: [b.left, b.top, b.width, b.height], l: [l.left, l.top, l.width, l.height], next: next.left, bottom: top.bottom, hit: hit.id, title: document.querySelector('#bEye').title}; }""")
        same = theme == "sis" or all(abs(a - c) < 1 for a, c in zip(r["b"], r["l"]))
        ok = (same and r["b"][0] + r["b"][2] <= r["next"] + .5 and r["b"][2] >= 40 and r["b"][1] + r["b"][3] <= r["bottom"] and r["hit"] == "bEye"
              and r["title"] == ("Свернуть в черепок" if theme == "sis" else "Свернуть в бабочку"))
        if not ok:
            check(f"{theme}: the button lies on the logo", False, str(r))
        pg.close()
    check("all themes at 380 px: the button lies on the logo, says butterfly or skull", True)

    # настройки
    pg = page()
    pg.click("#bSet")
    pg.wait_for_selector("#set.open")
    pg.wait_for_function("ASKED.length === 1")
    check("settings: the box asks Windows, not the config", pg.evaluate("ASKED") == [None] and not pg.is_checked("#sAuto") and pg.is_enabled("#sAuto"))
    pg.check("#sAuto")
    pg.wait_for_function("document.querySelector('#toast').textContent.includes('Готово')")
    check("switched on at once, without Save", pg.evaluate("ASKED") == [None, True] and pg.is_checked("#sAuto"))
    text = "() => document.querySelector('#sAuto').closest('.f').innerText.replace(/\\s+/g, ' ')"
    check("the text speaks about the butterfly", all(x in pg.evaluate(text) for x in ("только бабочка", "Щёлкни по ней", "по бабочке в шапке")), pg.evaluate(text))
    pg.locator("#sAuto").scroll_into_view_if_needed()
    pg.wait_for_timeout(200)
    pg.screenshot(path=str(OUT / "ui_eye.png"))
    pg.select_option("#sTheme", "sis")
    check("another theme is tried on: the text speaks about the skull", all(x in pg.evaluate(text) for x in ("только черепок", "Щёлкни по нему", "по черепку в шапке")))
    pg.uncheck("#sAuto")
    pg.wait_for_function("document.querySelector('#toast').textContent.includes('сам не запустится')")
    check("switched off", pg.evaluate("ASKED").pop() is False and not pg.is_checked("#sAuto"))
    pg.evaluate("AUTO = {on: false, other: 'C:\\\\Test\\\\Repetitor', windows: true}; closeSettings()")
    pg.evaluate("openSettings()")
    pg.wait_for_function("document.querySelector('#sAutoNote').textContent.includes('C:\\\\Test\\\\Repetitor')")
    check("another copy starts with Windows: it says which one", not pg.is_checked("#sAuto"))
    pg.check("#sAuto")
    pg.wait_for_function("document.querySelector('#sAutoNote').textContent === ''")
    check("taken over by this copy", pg.is_checked("#sAuto"))
    pg.evaluate("AUTO = {on: true, error: 'Не получилось выключить автозапуск: отказано в доступе', windows: true}")
    pg.locator("#sAuto").click()
    pg.wait_for_function("document.querySelector('#toast').textContent.includes('отказано в доступе')")
    check("an error: the box shows how it really is", pg.is_checked("#sAuto"))
    pg.evaluate("AUTO = {on: false, other: '', windows: false}; openSettings()")
    pg.wait_for_function("document.querySelector('#sAuto').disabled")
    check("not Windows: the box is off", not pg.is_checked("#sAuto"))
    check("no page errors", not errs, str(errs[:3]))
    b.close()

print("fails:", fails)
sys.exit(1 if fails else 0)
