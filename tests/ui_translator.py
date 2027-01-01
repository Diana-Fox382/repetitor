"""Переводчик в окне: кнопка под полем ввода, снимок уходит туда вместе с ней, ход рисования, готовая картинка и сравнение с
оригиналом, правка словами, «Чётче, по частям», перевод текстом, отказы, показ поверх окна, копирование, история, настройки, все
темы в самом узком окне.

Настоящий tutor.Api и окно в браузере, поддельный провайдер на локальном сервере (painter_server.py): «перевод» это та же
картинка, где синие плашки стали красными."""
import base64
import json
import os
import queue
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_ui_translator"
shutil.rmtree(TMP, ignore_errors=True)
APP = TMP / "app"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", "tests", "models", "config.json", "state.json",
                                                         "swipe", "*.log", "history", "journals"))
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
sys.path[:0] = [str(APP), str(Path(__file__).resolve().parent)]
from painter_server import BLUE, Provider, page, png, refuse  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


pr, talk = Provider(), Provider()
talk.models = ["claude-sonnet-5-6"]
talk.words = "# Заголовок\n\nЭто перевод **словами**."
(APP / "config.json").write_text(json.dumps({"translator_reply": "picture", "update_check": False, "voice_enabled": False, "active_profile": "talk", "connection_profiles": [
    {"id": "talk", "name": "Для разговора", "api_format": "openai", "base_url": talk.url, "api_key": "k1", "active_model": "m",
     "models": [{"id": "m", "name": "Claude Sonnet", "model": "claude-sonnet-5-6"}]},
    {"id": "draw", "name": "Для картинок", "api_format": "openai", "base_url": pr.url, "api_key": "k2", "models": []}]}), "utf-8")
import translator  # noqa: E402
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
translator.PAUSE = .05
js = queue.Queue()


class Window:
    on_top = True
    path = None

    def evaluate_js(self, code):
        js.put(code)

    def create_file_dialog(self, *a, **k):
        return self.path


def start_app():
    a = tutor.Api()
    a._window = Window()
    a._started.set()
    return a


api = start_app()
NAMES = [n for n in dir(api) if not n.startswith("_") and callable(getattr(api, n))]
wide = page((2560, 1400), ((200, 120, 600, 150), (900, 300, 1700, 330), (900, 900, 1700, 930), (2100, 700, 2400, 726)))

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("REPETITOR_TEST_BROWSER", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 480, "height": 800})
    ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.expose_function("pyCall", lambda n, a: getattr(api, n)(*a))
    pg.add_init_script("window.pywebview = {api: Object.fromEntries(" + json.dumps(NAMES) + ".map(n => [n, (...a) => pyCall(n, a)]))};")

    def live(ms=150):
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            while not js.empty():
                pg.evaluate(js.get())
            pg.wait_for_timeout(15)

    def until(cond, what, sec=12):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            live(30)
            if cond():
                live(100)
                return
        raise AssertionError(what)

    def load():
        pg.goto((APP / "ui" / "index.html").as_uri())
        pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        live(400)

    def attach(img):
        a = api.add_image("data:image/png;base64," + base64.b64encode(png(img)).decode(), "вставленная картинка")
        pg.evaluate("a => app.addAttachment(a, true)", a)
        live(60)

    ready = lambda: until(lambda: not pg.evaluate("S.busy"), "answer")
    colour = lambda sel, x, y: pg.evaluate("""([s, x, y]) => { const im = document.querySelector(s), c = document.createElement('canvas'); c.width = im.naturalWidth; c.height = im.naturalHeight;
        const g = c.getContext('2d'); g.drawImage(im, 0, 0); return [...g.getImageData(x, y, 1, 1).data].slice(0, 3); }""", [sel, x, y])
    red = lambda c: c[0] > 190 and c[2] < 90
    blue = lambda c: c[2] > 190 and c[0] < 90
    count = lambda s: pg.locator(s).count()
    toast = lambda: pg.inner_text("#toast")
    # браузер под file:// не отдаёт точки картинок: показываем их программе через data:
    ctx.route("**/ui/tmp/*", lambda r: r.fulfill(path=str(APP / "ui" / "tmp" / r.request.url.rsplit("/", 1)[1])))
    load()

    # ---------------------------------------------------------------- войти: снимок идёт вместе с ней
    check("the button is under the input, and nothing is asked before it is pressed", pg.inner_text("#bTr") == "Переводчик" and not pg.is_visible("#tbar") and not pr.seen and not pg.is_visible("#trMode"))
    pg.fill("#in", "недописанный вопрос")
    attach(page())
    pg.click("#bTr")
    live(500)
    check("the translator opens with the attached picture, the unfinished question stays in the chat", pg.is_visible("#tbar") and count("#atts .att") == 1 and pg.input_value("#in") == ""
          and "Переведу на любой язык" in pg.inner_text("#empty"))
    check("the painter is found by itself and named", "gpt-image-2.6-sunburst" in pg.inner_text("#tMeta") and count(".trneed") == 0, pg.inner_text("#tMeta"))
    check("only what is needed here is shown", pg.is_visible("#trMode") and not pg.is_visible("#bTr") and not pg.is_visible("#bRate") and not pg.is_visible("#qConnection")
          and pg.get_attribute("#trMode [data-reply=picture]", "aria-checked") == "true")

    # ---------------------------------------------------------------- рисуется
    pr.delay = 1.3
    pg.click("#bSend")
    until(lambda: count(".trwait") == 1, "drawing")
    live(700)
    check("while it draws: the snapshot itself, the time and the stop button", count(".trshot img") == 1 and pg.inner_text(".trclock") in ("0:00", "0:01") and "Перевожу" in pg.inner_text(".trsay")
          and pg.get_attribute("#bSend", "title") == "Остановить" and pg.inner_text(".msg.user .bubble") == "Переведи")
    ready()
    pr.delay = 0
    check("the picture has come", count(".trpic") == 1 and red(colour(".trfig .now", 200, 110)) and pg.locator(".msg.ai .act").evaluate_all("e => e.map(x => x.dataset.act)") == ["pcopy", "psave", "popen", "regen", "del"])
    box = lambda s: pg.locator(s).bounding_box()
    check("it fits the window and keeps its form", box(".trfig")["width"] <= 452 and abs(box(".trfig .now")["width"] / box(".trfig .now")["height"] - 1.6) < .02, str(box(".trfig .now")))
    seen = lambda: float(pg.evaluate("getComputedStyle(document.querySelector('.trflip')).opacity"))
    f = box(".trfig")
    pg.mouse.move(f["x"] + 60, f["y"] + f["height"] / 2)
    live(300)
    far = seen()
    pg.mouse.move(f["x"] + f["width"] - 90, f["y"] + 30)
    live(300)
    near = seen()
    check("the button does not cover the picture: it appears, half transparent, only when the mouse comes to its corner", far == 0 and abs(near - .6) < .01, f"{far} {near}")
    pg.click(".trflip")
    n, w = box(".trfig .now"), box(".trfig .was")
    check("«Оригинал»: the same place, the original picture", pg.inner_text(".trflip") == "Перевод" and pg.evaluate("getComputedStyle(document.querySelector('.trfig .now')).visibility") == "hidden"
          and all(abs(n[k] - w[k]) < 1 for k in n) and blue(colour(".trfig .was", 200, 110)), f"{n} {w}")
    pg.click(".trflip")
    check("and back", pg.inner_text(".trflip") == "Оригинал" and pg.evaluate("getComputedStyle(document.querySelector('.trfig .was')).visibility") == "hidden")
    pg.click(".trfig .now")
    check("a click shows it large", pg.is_visible("#lb.open img"))
    pg.click("#lb")
    pg.click("[data-act=pcopy]")
    live(400)
    got = pg.evaluate("navigator.clipboard.read().then(async x => { const t = x[0].types, i = await createImageBitmap(await x[0].getType('image/png')); return [t, i.width, i.height]; }).catch(e => String(e))")
    check("copied as a picture", got == [["image/png"], 1280, 800] and "скопирована" in toast(), str(got))
    api._window.path = str(TMP / "мой перевод.png")
    pg.click("[data-act=psave]")
    live(200)
    check("saved to a file", Image.open(TMP / "мой перевод.png").size == (1280, 800) and "мой перевод.png" in toast(), toast())
    pg.click("[data-act=popen]")
    live(200)
    check("the usual viewer: told that it is only in Windows", "Windows" in toast())
    check("the hint in the input says what can be sent", all(w in pg.get_attribute("#in", "placeholder").lower() for w in ("текст", "вопрос", "снимок")))

    # ---------------------------------------------------------------- правка и вопрос
    pg.fill("#in", "заголовок короче")
    pg.keyboard.press("Enter")
    ready()
    check("a wish gives a new picture", count(".trpic") == 2 and "- заголовок короче" in pr.drawings()[-1]["fields"]["prompt"] and len(pr.drawings()[-1]["images"]) == 2)
    pg.fill("#in", "что написано на кнопке?")
    pg.keyboard.press("Enter")
    ready()
    check("a question gives words", count(".trpic") == 2 and pg.inner_text(".msg.ai.last .md strong") == "словами" and not pg.is_visible(".msg.ai.last [data-act=check]") and pg.is_visible(".msg.ai.last [data-act=copy]"))
    m = pg.locator(".msg.user").nth(1)
    m.hover()
    m.locator("[data-act=edit]").click()
    pg.fill(".editbox textarea", "заголовок длиннее")
    pg.keyboard.press("Enter")
    ready()
    check("a corrected wish is drawn again, what was below is gone", count(".msg.user") == 2 and count(".trpic") == 2 and "- заголовок длиннее" in pr.drawings()[-1]["fields"]["prompt"])
    n = len(pr.drawings())
    pg.locator(".msg.ai").nth(1).hover()
    pg.locator(".msg.ai").nth(1).locator("[data-act=regen]").click()
    ready()
    check("«Ответить заново» draws once more", len(pr.drawings()) == n + 1 and count(".trpic") == 2)

    # ---------------------------------------------------------------- большая страница
    attach(wide)
    pg.keyboard.press("Enter")
    ready()
    btns = lambda: pg.locator(".msg.ai.last .trdo button").all_inner_texts()
    check("a big page: «Чётче, по частям» is offered", btns() == ["Чётче, по частям", "Текстом"], str(btns()))
    pr.delay, n = .5, len(pr.drawings())
    pg.click("text=Чётче, по частям")
    until(lambda: "готово" in pg.inner_text(".msg.ai.last .trsay"), "parts")
    check("the old picture stays while the parts are drawn", count(".msg.ai.last .trfig.busy") == 1 and not pg.is_visible(".msg.ai.last .trdo") and pg.get_attribute("#bSend", "title") == "Остановить")
    ready()
    pr.delay = 0
    parts = len(pr.drawings()) - n
    check("the new picture took its place", parts > 1 and count(".msg.ai.last .trpic") == 1 and btns() == ["Текстом"] and count(".trsay") == 0 and f"{parts + 1} картин" in pg.inner_text(".msg.ai.last .cost"),
          pg.inner_text(".msg.ai.last .cost"))
    attach(wide)
    pg.keyboard.press("Enter")
    ready()
    pr.delay = 4
    pg.click("text=Чётче, по частям")
    live(400)
    pg.click("#bSend")
    live(400)
    check("stopped: the old picture and its buttons are back", not pg.evaluate("S.busy") and count(".trfig.busy") == 0 and btns() == ["Чётче, по частям", "Текстом"] and "прежний перевод" in toast(), str(btns()))
    pr.delay = 0

    # ---------------------------------------------------------------- словами
    pg.fill("#in", "черновик")
    pg.click(".msg.ai.last .trdo button:has-text('Текстом')")
    until(lambda: talk.seen and not pg.evaluate("S.busy") and count(".msg.ai.last .md") == 1, "words")
    live(200)
    check("«Текстом»: the same snapshot in words, the draft and the switch stay", pg.input_value("#in") == "черновик" and pg.get_attribute("#trMode [data-reply=picture]", "aria-checked") == "true"
          and len(talk.seen[-1]["images"]) >= 1 and pg.locator(".msg.user .bubble").last.inner_text() == "Переведи текстом")
    pg.fill("#in", "")
    pg.click("#trMode [data-reply=text]")
    live(200)
    check("the switch is remembered", json.loads((APP / "config.json").read_text("utf-8"))["translator_reply"] == "text" and "переводит claude-sonnet-5-6" in pg.inner_text("#tMeta"), pg.inner_text("#tMeta"))
    n = len(pr.drawings())
    attach(page())
    pg.keyboard.press("Enter")
    ready()
    check("with it a new snapshot is answered in words", len(pr.drawings()) == n and count(".msg.ai.last .md") == 1)
    pg.click("#trMode [data-reply=picture]")
    live(200)

    # ---------------------------------------------------------------- отказ и остановка
    pr.rules, asked = [refuse(400, "rejected by the safety system")], count(".msg.user")
    attach(page())
    pg.keyboard.press("Enter")
    ready()
    check("refused: the reason and two ways out", "отказалась" in pg.inner_text(".msg.ai .err") and pg.locator(".err button").all_inner_texts() == ["Повторить", "Перевести текстом"], pg.inner_text(".err"))
    pg.click(".err button:has-text('Перевести текстом')")
    until(lambda: count(".err") == 0 and not pg.evaluate("S.busy") and count(".msg.ai.last .md") == 1, "words after refusal")
    check("the way out works, the failed question is gone", pg.locator(".msg.user .bubble").last.inner_text() == "Переведи текстом" and count(".msg.user") == asked + 1)
    pr.rules = [refuse(401, "invalid token", times=1)]
    attach(page())
    pg.keyboard.press("Enter")
    ready()
    check("a wrong key: the settings are one click away", pg.locator(".err button").all_inner_texts() == ["Повторить", "Настроить", "Перевести текстом"], str(pg.locator(".err button").all_inner_texts()))
    pg.click(".err button:has-text('Повторить')")
    ready()
    check("asked again: drawn in the same place", count(".err") == 0 and count(".msg.ai.last .trpic") == 1)
    pr.delay = 5
    attach(page())
    pg.keyboard.press("Enter")
    live(500)
    pg.click("#bSend")
    live(400)
    check("stopped at once", not pg.evaluate("S.busy") and "Остановлено" in pg.locator(".msg.ai").last.inner_text() and count(".trwait") == 0)
    pr.reset()

    # ---------------------------------------------------------------- показать поверх окна
    shown = []
    api._overlay = types.SimpleNamespace(available=True, visible=False, capture_safe=True, prepare=lambda: None, hide=lambda wait=False: shown.append("hide"), show=lambda *a, **k: shown.append(a))
    rec = api._take(page((1000, 640), ((60, 60, 400, 90),)), "окно «Браузер»")
    rec.screen = (10, 20, 1010, 660)
    pg.evaluate("a => app.addAttachment(a, true)", rec.public())
    pg.keyboard.press("Enter")
    ready()
    tutor.wincapture.grab = lambda r: translator.opened(rec)
    pg.click("text=Показать на экране")
    live(300)
    check("over the window: shown, and there is a way to remove it", len(shown) == 1 and shown[0][1:3] == (10, 20) and pg.is_visible("#mchip") and "Перевод сейчас на экране" in pg.inner_text("#mchip"))
    pg.click("#mHide")
    live(200)
    check("removed", shown[-1] == "hide" and not pg.is_visible("#mchip"))
    api._stop_watch()

    # ---------------------------------------------------------------- уйти, вернуться, история
    pg.fill("#in", "мысль для переводчика")
    pg.click("#tBack")
    live(300)
    check("back to the questions: the unfinished one is in place", not pg.is_visible("#tbar") and pg.input_value("#in") == "недописанный вопрос" and pg.is_visible("#bTr") and pg.is_visible("#qConnection") and "Покажи" in pg.inner_text("#empty"))
    pg.fill("#in", "")
    pics = lambda: count(".trpic")
    pg.click("#bTr")
    live(400)
    was = pics()
    check("the translation is still open, with its own draft", was >= 5 and pg.input_value("#in") == "мысль для переводчика")
    pg.fill("#in", "")
    pg.click("#bNew")
    live(300)
    check("«Новый разговор» stays here", pg.is_visible("#tbar") and pics() == 0 and "Переведу на любой язык" in pg.inner_text("#empty"))
    pg.click("#bHist")
    live(300)
    item = pg.locator(".hitem").first
    check("history: its own label", "Перевод: вставленная картинка" in item.inner_text() and "переводчик" in item.inner_text(), item.inner_text())
    item.click()
    live(600)
    check("history: opened with pictures, comparison works, nothing to put over the screen", pics() == was and red(colour(".trfig .now", 200, 110)) and count("text=Показать на экране") == 0
          and pg.locator(".msg.user [data-act=edit]").count() >= 5)
    pg.locator(".trflip").first.click()
    check("history: the original too", blue(colour(".trfig .was", 200, 110)))
    pg.click("#bHist")
    live(200)
    pg.locator(".hitem .act").first.click()
    pg.locator(".hitem .act").first.click()
    live(300)
    check("history: deleted while open, back to the questions", not pg.is_visible("#tbar") and "вернулись к вопросам" in toast(), toast())
    pg.evaluate("closeHistory()")

    # ---------------------------------------------------------------- настройки
    pg.click("#bTr")
    live(300)
    pg.click("#tSet")
    live(700)
    top = box("#sTrHead")["y"]
    check("«Настроить» opens the right place", pg.is_visible("#set.open") and -1 <= top < 300 and pg.input_value("#sTrConn") == "draw" and pg.input_value("#sTrModel") == "gpt-image-2.6-sunburst", str(top))
    check("the models of the key are listed", pg.locator("#sTrModel option").all_inner_texts() == ["Лучшая из доступных", "gpt-image-2.6-sunburst", "gpt-image-2", "Вписать ID вручную…"] and "2 модели" in pg.inner_text("#sTrStatus"))
    pg.select_option("#sTrConn", "talk")
    live(500)
    check("a key that cannot draw is told about", "нет моделей, которые рисуют" in pg.inner_text("#sTrStatus") and "bad" in pg.get_attribute("#sTrStatus", "class"))
    pg.select_option("#sTrConn", "own")
    live(200)
    check("own key: address and key appear", pg.is_visible("#sTrUrl") and pg.is_visible("#sTrKey") and pg.input_value("#sTrUrl") == talk.url)
    pg.click("#sSave")
    live(200)
    check("own key: without a key it is not saved", pg.is_visible("#set.open") and "ключ" in toast(), toast())
    pg.fill("#sTrUrl", pr.url)
    pg.fill("#sTrKey", "key-own")
    until(lambda: "2 модели" in pg.inner_text("#sTrStatus"), "own list")
    pg.select_option("#sTrModel", "?")
    pg.fill("#sTrId", "gpt-image-9")
    pg.select_option("#sTrQuality", "low")
    pg.fill("#sTrPrice", "0,27")
    pg.check("#sTrParts")
    pg.click("#sSave")
    live(400)
    cfg = json.loads((APP / "config.json").read_text("utf-8"))
    check("saved", not pg.is_visible("#set.open") and [cfg[k] for k in ("translator_connection", "translator_model", "translator_api_key", "translator_quality", "translator_price", "translator_parts")]
          == ["own", "gpt-image-9", "key-own", "low", 0.27, True] and "gpt-image-9" in pg.inner_text("#tMeta"), str(cfg.get("translator_model")))
    pr.seen.clear()
    attach(page())
    pg.keyboard.press("Enter")
    ready()
    check("and used, the price is shown under the picture", pr.drawings()[-1]["fields"]["model"] == "gpt-image-9" and pr.drawings()[-1]["fields"]["quality"] == "low" and "0,27 ₽" in pg.inner_text(".cost"), pg.inner_text(".cost"))
    pg.click("#tSet")
    live(500)
    check("the key is not shown again", pg.input_value("#sTrKey") == "" and "сохранён" in pg.get_attribute("#sTrKey", "placeholder") and pg.input_value("#sTrModel") == "gpt-image-9")
    pg.select_option("#sTrConn", "")
    check("«Подобрать само» explains itself", pg.is_disabled("#sTrModel") and "проверю сохранённые ключи" in pg.inner_text("#sTrStatus"))
    pr.rules = [lambda ask: (200, {"data": [{"id": "gpt-5"}]}) if ask.get("get") else None]
    pg.click("#sSave")
    live(700)
    pg.click("#bNew")
    live(300)
    check("nobody draws: said at the top and on the clean sheet", "нужен ключ" in pg.inner_text("#tMeta") and pg.is_visible(".trneed") and pg.locator(".trneed button").all_inner_texts() == ["Добавить ключ", "Быстро"])
    attach(page())
    pg.keyboard.press("Enter")
    live(400)
    check("a snapshot then: explained, with the ways out", "GPT Image" in pg.inner_text(".err") and pg.locator(".err button").all_inner_texts() == ["Настроить", "Перевести текстом"], str(pg.locator(".err button").all_inner_texts()))
    pg.click("#bNew")
    live(200)
    pg.click(".trneed button:has-text('Добавить ключ')")
    live(500)
    check("«Добавить ключ» opens the settings", pg.is_visible("#set.open") and -1 <= box("#sTrHead")["y"] < 300)
    pg.click("#sClose")
    pg.click(".trneed button:has-text('Быстро')")
    live(200)
    check("«Быстро» turns the switch, and the note goes away", pg.get_attribute("#trMode [data-reply=fast]", "aria-checked") == "true" and count(".trneed") == 0)
    pg.click("#trMode [data-reply=picture]")
    live(100)
    pr.reset()
    check("no errors in the window", errs == [], str(errs))
    check("nothing is written over the program's own keys", cfg["active_profile"] == "talk" and cfg["api_key"] == "k1")

    # ---------------------------------------------------------------- все темы в самом узком окне
    pg.set_viewport_size({"width": 380, "height": 700})
    for theme in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        api._cfg |= {"theme": theme, "translator_connection": "draw", "translator_model": "gpt-image-2.6-sunburst", "translator_parts": False}
        api._space = "chat"
        load()
        r = pg.evaluate("""() => { const b = s => document.querySelector(s).getBoundingClientRect(), t = b('#bTr'), m = b('#qConnectionToggle'), p = b('#bPomo'); return [t.width, m.right <= t.left, t.right <= p.left + 1, Math.abs((t.top + t.bottom) - (p.top + p.bottom)) < 3]; }""")
        check(f"{theme}: the button fits beside the model and the timer", r[0] > 14 and r[1] and r[2] and r[3], str(r))
        pg.click("#bTr")
        live(300)
        attach(wide)
        pg.keyboard.press("Enter")
        ready()
        live(150)
        r = pg.evaluate("""() => { const out = [], w = innerWidth; for (const s of ['.trfig', '.trflip', '.trdo', '#trMode', '#tBack', '#tSet', '#bPomo']) { const e = [...document.querySelectorAll(s)].pop(), b = e.getBoundingClientRect(); if (b.left < 0 || b.right > w + .5 || !b.width) out.push([s, b.left, b.right]); }
            if (document.documentElement.scrollWidth > w) out.push('page'); if (log.scrollWidth > log.clientWidth + 1) out.push('log'); const a = document.querySelector('#trMode').getBoundingClientRect(), p = document.querySelector('#bPomo').getBoundingClientRect(); if (a.right > p.left) out.push('switch'); return out; }""")
        check(f"{theme}: the picture, its buttons and the switch fit", r == [], str(r))
        pg.screenshot(path=str(OUT / f"ui_translator_{theme}.png"))
        pg.click("#tSet")
        live(400)
        r = pg.evaluate("""() => { const c = document.querySelector('#set .card').getBoundingClientRect(), out = []; for (const id of ['sTrConn', 'sTrModel', 'sTrReload', 'sTrQuality', 'sTrPrice']) { const b = document.getElementById(id).getBoundingClientRect(); if (b.right > c.right || b.left < c.left || b.width < 50) out.push(id); } return out; }""")
        check(f"{theme}: the settings fit", r == [], str(r))
        pg.click("#sClose")
        pg.click("#bNew")
        live(150)
    check("no errors in the window in any theme", errs == [], str(errs))
    b.close()

print("\nfails:", fails)
sys.exit(1 if fails else 0)
