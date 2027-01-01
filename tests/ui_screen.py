"""Перевод прямо на экране и «Быстро» в окне: модуль для чтения (предложить, скачать, ошибка), кнопки «Область» и «Весь экран»,
язык, снимок с переводом поверх него и он же словами, совет о модели, которая лучше переводит, настройки, все темы в самом
узком окне.

Настоящий tutor.Api и окно в браузере. Подделаны провайдер (отвечает на пронумерованные надписи), чтение текста (строки
страницы известны заранее) и выбор места на экране: сам выбор и окна Windows проверяются отдельно."""
import base64
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_ui_screen"
shutil.rmtree(TMP, ignore_errors=True)
APP = TMP / "app"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", "tests", "models", "config.json", "state.json",
                                                         "swipe", "*.log", "history", "journals"))
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
sys.path[:0] = [str(APP), str(Path(__file__).resolve().parent)]
from painter_server import Provider, png  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


WORDS = {"Export As": "Экспортировать как", "Format": "Формат", "Smaller file": "Файл меньше", "Cancel": "Отмена", "Export": "Экспорт",
         "Unsaved changes will be lost if you close the document now.": "Если закрыть документ сейчас, несохранённые изменения пропадут."}


def numbered(ask):
    """Поддельная модель: на пронумерованные надписи отвечает переводами."""
    if ask.get("get"):
        return None
    msgs = ask["fields"]["messages"]
    said = msgs[-1]["content"]
    said = said if isinstance(said, str) else " ".join(p.get("text", "") for p in said)
    rows = re.findall(r"(?m)^\[(\d+)\] (.*?)(?: \{\d+\})?$", said)
    if not rows:
        return None
    text = "\n".join(f"[{n}] {WORDS.get(src.replace(' / ', ' '), '=')}" for n, src in rows)
    return 200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 700, "completion_tokens": 120}}


pr = Provider()
pr.models = ["gpt-5.1", "gpt-6.2-sol", "gpt-6.2-astra", "claude-opus-5-5", "text-embedding-3"]
pr.words = "**Ни пуха ни пера!** Так говорят перед выступлением."
pr.rules = [numbered]
(APP / "config.json").write_text(json.dumps({"update_check": False, "voice_enabled": False, "stream": False, "active_profile": "talk", "connection_profiles": [
    {"id": "talk", "name": "DDTokens", "api_format": "openai", "base_url": pr.url, "api_key": "k1", "active_model": "m",
     "models": [{"id": "m", "name": "", "model": "gpt-5.1", "price_in": 100, "price_out": 1000}]}]}), "utf-8")
import ocr  # noqa: E402
import overlay  # noqa: E402
import translator  # noqa: E402
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
js = queue.Queue()


class Window:
    on_top = True

    def evaluate_js(self, code):
        js.put(code)


class Screen:
    """Окно поверх экрана: запоминает, что на нём показали."""
    available, visible, capture_safe = True, False, True

    def __init__(self):
        self.shown, self.updates = [], []

    def show(self, img, x, y, hwnd=None, rect=None, seconds=0, **k):
        self.shown.append((img, x, y, k))
        self.visible = True

    def update(self, img):
        self.updates.append(img)

    def hide(self, wait=False):
        self.visible = False

    def prepare(self):
        pass


def dialog(size=(760, 420)):
    """Окно с надписями и места его строк, как их нашло бы чтение."""
    im = Image.new("RGB", size, (75, 75, 78))
    d = ImageDraw.Draw(im)
    lines = []

    def put(x, y, text, s=17, bold=False, ink=(225, 225, 225)):
        f = overlay.font(s, bold)
        d.text((x, y), text, fill=ink, font=f)
        l, t, r, b = d.textbbox((x, y), text, font=f)
        lines.append(ocr.Line((l - 5, t - 5, r + 5, b + 5), text, .99))
    d.rectangle((0, 0, size[0], 44), fill=(60, 60, 62))
    put(20, 12, "Export As", 19, True)
    put(28, 80, "Format")
    d.rectangle((180, 72, 420, 104), fill=(57, 57, 58), outline=(110, 110, 112))
    put(196, 80, "PNG")
    put(196, 130, "Smaller file")
    put(28, 230, "Unsaved changes will be lost if")
    put(28, 254, "you close the document now.")
    d.rounded_rectangle((470, 350, 590, 388), 19, outline=(210, 210, 210), width=2)
    put(502, 359, "Cancel")
    d.rounded_rectangle((610, 350, 730, 388), 19, fill=(20, 115, 230))
    put(642, 359, "Export", 17, True, (255, 255, 255))
    return im, lines


PAGE, LINES = dialog()
LINES[4:6] = [ocr.Line(LINES[4].box, "Unsaved changes will be lost if", .99), ocr.Line(LINES[5].box, "you close the document now.", .99)]


class Reader:
    lines_ = LINES

    def lines(self, img, scale=1.0, stop=lambda: False):
        time.sleep(.2)
        return list(self.lines_)

    def warm(self):
        pass

    def wake(self):
        pass

    def close(self):
        pass


have = {"on": False}
ocr.ready = lambda folder=None: have["on"]
ocr.left_to_load = lambda folder=None: 0 if have["on"] else 68_000_000
api = tutor.Api()
api._window, api._overlay, api._reader = Window(), Screen(), Reader()
api._started.set()
api._register = lambda *a: (None, "")      # клавиши Windows здесь не нужны
NAMES = [n for n in dir(api) if not n.startswith("_") and callable(getattr(api, n))]
picked = {"rect": (300, 200, 1060, 620)}


def pick_screen(what):
    """Вместо мыши: место уже выбрано."""
    if picked["rect"] is None:
        return None
    rec = translator.keep(PAGE, "место в окне «Photoshop»", tutor.TMP_DIR)
    api._store.put(rec)
    rec.screen, rec.title = picked["rect"], "Photoshop"
    api._again = rec.screen, None, None
    api._js("painter", api._painter_info())
    return rec


api._pick_screen = pick_screen
api._make_watch = lambda *a: None
tutor.wincapture.monitors = lambda: [{"rect": (0, 0, 1920, 1080), "work": (0, 0, 1920, 1040), "primary": True, "scale": 1.0}]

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
    count = lambda s: pg.locator(s).count()
    text = lambda s: " ".join(pg.inner_text(s).split())
    ctx.route("**/ui/tmp/*", lambda r: r.fulfill(path=str(APP / "ui" / "tmp" / r.request.url.rsplit("/", 1)[1])))
    load()

    # ---------------------------------------------------------------- чистый лист: что можно, совет и чего не хватает
    pg.click("#bTr")
    until(lambda: count(".trneed") == 1, "advice")
    check("the clean sheet tells about words, the screen and snapshots", all(w in text("#empty") for w in ("Словами", "Прямо на экране", "Shift+F9", "Снимок или картинка", "То же место ещё раз", "дальше F8")), text("#empty"))
    check("a better model on the same key is offered, the expensive one is not", "gpt-6.2-sol" in text(".trneed") and "gpt-5.1" in text(".trneed") and "astra" not in text(".trneed"), text(".trneed"))
    check("reading is offered to be downloaded, with its size", pg.is_visible("#trSetup") and "68 МБ" in text("#trSetup") and "на твоём компьютере" in text("#trSetup"), text("#trSetup"))
    check("both ways to translate the screen and the language are here", pg.is_visible("#trRegion") and pg.is_visible("#trWhole") and pg.input_value("#trLang") == "ru" and count("#trLang option") == len(translator.LANGS))
    check("there is no place to repeat yet", not pg.is_visible("#trAgain"))
    pg.screenshot(path=str(OUT / "ui_screen_empty.png"))
    pg.click(".trneed button:has-text('Переводить ею')")
    live(200)
    cfg = json.loads((APP / "config.json").read_text("utf-8"))
    check("the model is taken for translation only", cfg["translator_words_model"] == "gpt-6.2-sol" and cfg["model"] == "gpt-5.1" and count(".trneed") == 0 and "gpt-6.2-sol" in text("#tMeta"), text("#tMeta"))

    # ---------------------------------------------------------------- разговор: на любой язык, своей моделью
    pr.seen.clear()
    pg.fill("#in", "как пожелать удачи перед показом? break a leg")
    pg.keyboard.press("Enter")
    ready()
    ask = pr.seen[-1]["fields"]
    check("a question goes to the chosen model with the instructions of a translator", ask["model"] == "gpt-6.2-sol" and "учитель языков" in ask["messages"][0]["content"] and "на русский язык" in ask["messages"][0]["content"]
          and "{" not in ask["messages"][0]["content"] and "Ни пуха" in text(".msg.ai .md"))

    # ---------------------------------------------------------------- модуль для чтения: не сейчас, скачать, ошибка, готово
    pg.click("#trSetup button:has-text('Не сейчас')")
    live(80)
    check("«Не сейчас» puts it away", not pg.is_visible("#trSetup"))
    pg.click("#trRegion")
    live(200)
    check("the button brings the offer back", pg.is_visible("#trSetup") and api._overlay.shown == [])
    steps = {"fail": True}

    def fake_install(python, tell, stop, **k):
        for i in range(8):
            tell("Скачиваю модели, которые читают текст…", i * 8_000_000, 68_000_000)
            time.sleep(.05)
        if steps["fail"]:
            raise ocr.OcrError("Чтению текста не хватает части Windows от Microsoft (Visual C++).", ocr.REDIST)
        have["on"] = True
    ocr.install = fake_install
    pg.click("#trSetup button:has-text('Скачать')")
    live(220)
    check("the progress is shown", "Скачиваю" in text("#trSetup") and "%" in text("#trSetup") and pg.is_visible("#trSetupBar") and pg.locator("#trSetup button").all_inner_texts() == ["Остановить"], text("#trSetup"))
    pg.screenshot(path=str(OUT / "ui_screen_setup.png"))
    until(lambda: "Visual C++" in text("#trSetup"), "error")
    check("what is missing in Windows is said, with a link", pg.locator("#trSetup button").all_inner_texts() == ["Открыть сайт Microsoft", "Попробовать ещё раз", "Не сейчас"])
    steps["fail"] = False
    pg.click("#trSetup button:has-text('Попробовать')")
    until(lambda: not pg.is_visible("#trSetup"), "installed")

    # ---------------------------------------------------------------- место на экране
    pg.fill("#in", "недописанный вопрос")
    pr.seen.clear()
    pg.click("#trRegion")
    until(lambda: count(".trpic") == 1, "translated")
    ready()
    said = pr.seen[-1]["fields"]["messages"]
    check("the labels go as words with numbers, no picture leaves the computer", "[1] Export As" in said[-1]["content"] and "Unsaved changes will be lost if / you close the document now." in said[-1]["content"]
          and "Окно: Photoshop" in said[-1]["content"] and all(not r["images"] for r in pr.seen), str(said[-1])[:500])
    ov = api._overlay
    check("a sheet lies over that very place, says what is going on and ends without words of its own", len(ov.shown) == 1 and ov.shown[0][1:3] == (300, 200) and ov.shown[0][3].get("esc") and len(ov.updates) >= 2
          and ov.updates[0].getbbox() is not None and ov.updates[-1].size == (760, 420) and ov.updates[-1].getpixel((380, 25))[3] == 0, str((len(ov.shown), len(ov.updates))))
    check("the unfinished question stays, the chip offers to remove it from the screen", pg.input_value("#in") == "недописанный вопрос" and "на экране" in text("#mchip") and pg.is_visible("#mchip"))
    check("the feed has the snapshot with its translation and the price", pg.locator(".msg.user .bubble").last.inner_text() == "Переведи на экране" and count(".msg.user img") == 1, text("#log")[-200:])
    check("now the same place can be translated again, with a button or a key", pg.is_visible("#trAgain") and "F8" in text("#trAgain") and "даже когда Репетитор свёрнут" in pg.get_attribute("#trAgain", "title"), pg.get_attribute("#trAgain", "title"))
    check("price: by the prices of that model or tokens only", text(".trpic ~ .cost") == "820 токенов", str(pg.locator(".cost").all_inner_texts()))
    pg.locator(".msg.ai").last.screenshot(path=str(OUT / "ui_screen_card.png"))
    fresh = lambda: api._view_watch and setattr(api._view_watch, "look", lambda: None)   # в тестах экрана под листом нет
    fresh()
    pg.click("#trAgain")
    live(200)
    check("the button takes the translation off the screen", not ov.visible and not pg.is_visible("#mchip") and count(".trpic") == 1)
    api._on_again_hotkey()
    until(lambda: not api._busy and count(".trpic") == 2, "again")
    fresh()
    check("the key lays it again: the feed shows it too, the unfinished question stays", ov.visible and len(ov.shown) == 2 and count(".msg.user img") == 2 and pg.input_value("#in") == "недописанный вопрос" and pg.is_visible("#mchip") and len(pr.seen) == 1, str((count(".trpic"), count(".msg.user"), len(ov.shown), len(pr.seen), ov.visible, pg.input_value("#in"), pg.is_visible("#mchip"))))
    api._on_again_hotkey()
    live(200)
    check("and takes it off", not ov.visible)
    conv = api._spaces["translate"]["conv"]
    conv.remove([t.id for t in conv.all_turns()[-2:]])
    ov.shown.pop()
    pg.evaluate("c => app.screenDone(c)", api._chat_payload())
    pg.click(".trdo button:has-text('Текстом')")
    live(300)
    check("the same in words at once, nobody is asked again", count(".trpairs p") == 6 and "Экспортировать как" in text(".trpairs") and len(pr.seen) == 1, text(".trpairs"))
    pg.screenshot(path=str(OUT / "ui_screen_pairs.png"))
    pg.click(".trpairs button.onscreen")
    live(200)
    check("and copied", "Если закрыть документ сейчас" in pg.evaluate("navigator.clipboard.readText()"))
    pg.click(".trdo button:has-text('Текстом')")
    live(100)
    check("and hidden", count(".trpairs") == 0)
    pg.fill("#in", "")

    # ---------------------------------------------------------------- снимок «Быстро», язык, правка, повтор
    pg.select_option("#trLang", "en")
    live(200)
    check("the language is remembered", json.loads((APP / "config.json").read_text("utf-8"))["translator_lang"] == "en")
    pr.seen.clear()
    attach(PAGE)
    pg.keyboard.press("Enter")
    ready()
    check("a pasted picture: the same way, but not over the screen", count(".trpic") == 2 and "на английский язык" in pr.seen[-1]["fields"]["messages"][0]["content"] and len(ov.shown) == 1)
    pg.select_option("#trLang", "ru")
    live(100)
    pg.fill("#in", "кнопку Cancel назови «Отменить»")
    pg.keyboard.press("Enter")
    ready()
    check("a wish goes with the labels and redoes the picture", "- кнопку Cancel назови «Отменить»" in pr.seen[-1]["fields"]["messages"][-1]["content"] and count(".trpic") == 3, str(pr.seen[-1]["fields"]["messages"][-1])[-300:])
    pr.seen.clear()
    pg.fill("#in", "что значит export?")
    pg.keyboard.press("Enter")
    ready()
    hist = json.dumps(pr.seen[-1]["fields"]["messages"], ensure_ascii=False)
    check("a question about it: the model sees the words, not the pictures", "Export As → Экспортировать как" in hist and "image_url" not in hist and count(".trpic") == 3)
    Reader.lines_ = []
    attach(PAGE)
    pg.keyboard.press("Enter")
    ready()
    check("no text at all is said plainly", "не нашлось" in text(".err"), text(".err"))
    Reader.lines_ = LINES
    picked["rect"] = None
    n = count(".msg")
    pg.click("#trWhole")
    live(300)
    check("changed her mind: nothing happens", count(".msg") == n and not pg.evaluate("S.busy"))
    picked["rect"] = (0, 0, 760, 420)

    # ---------------------------------------------------------------- переводчик закрыт: клавиша работает, лента обычного чата не тронута
    pg.click("#tBack")
    live(300)
    n, shown = count(".msg"), len(ov.shown)
    api._screen_flow("region")
    until(lambda: not api._busy and len(ov.shown) > shown, "quiet")
    live(300)
    check("from another chat: over the screen, the chat stays as it was", count(".msg") == n and pg.evaluate("S.space") != "translate" and len(ov.shown) == shown + 1)
    pg.click("#bTr")
    live(400)
    low = lambda: pg.evaluate("log.scrollHeight - log.scrollTop - log.clientHeight")
    check("the feed is at its end, although the pictures came later", low() < 5, low())
    pg.evaluate("log.scrollTop = 0")
    pg.evaluate("c => app.screenDone(c)", api._chat_payload())
    live(400)
    check("she was reading above: the feed stays there", pg.evaluate("log.scrollTop") < 5, pg.evaluate("log.scrollTop"))
    check("and it waits in the translator", count(".trpic") == 4 and count(".trdo button:has-text('Показать на экране')") >= 1, str(count(".trpic")))

    # ---------------------------------------------------------------- настройки
    pg.click("#tSet")
    live(500)
    check("settings: the model for words and the key", pg.input_value("#sTrWords") == "talk|gpt-6.2-sol" and pg.input_value("#sTrHot") == "Shift+F9" and pg.input_value("#sTrAgain") == "F8" and "свёрнутым" in text("#sTrAgainNote"), pg.input_value("#sTrWords"))
    pg.click("#sTrFind")
    until(lambda: "Нашлось" in text("#sTrWordsStatus"), "list")
    best = pg.locator("#sTrWords optgroup").first.locator("option").all_inner_texts()
    check("«Подобрать»: the best first, expensive ones marked, no embeddings", best[:2] == ["gpt-6.2-astra · дорогая", "gpt-6.2-sol"] and not any("embed" in x for x in best), str(best))
    pg.select_option("#sTrWords", "talk|gpt-5.1")
    pg.fill("#sTrHot", "F9")
    pg.click("#sSave")
    live(300)
    check("the same key as for snapshots is refused", pg.is_visible("#set.open") and "должна отличаться" in text("#toast"), text("#toast"))
    pg.fill("#sTrHot", "Ctrl+Alt+T")
    pg.fill("#sTrAgain", "ctrl+alt+t")
    pg.click("#sSave")
    live(300)
    check("both keys of the translator must differ too", pg.is_visible("#set.open") and "То же место" in text("#toast"), text("#toast"))
    pg.fill("#sTrAgain", "Ctrl+Alt+Y")
    pg.click("#sSave")
    live(500)
    cfg = json.loads((APP / "config.json").read_text("utf-8"))
    check("saved", not pg.is_visible("#set.open") and cfg["translator_words_model"] == "gpt-5.1" and cfg["screen_hotkey"] == "Ctrl+Alt+T" and cfg["screen_again_hotkey"] == "Ctrl+Alt+Y" and cfg["model"] == "gpt-5.1", str((cfg["translator_words_model"], cfg["screen_hotkey"])))
    pg.click("#bNew")
    live(200)
    check("the new keys are on the clean sheet and on the button", "Ctrl+Alt+T" in text("#empty") and "дальше Ctrl+Alt+Y" in text("#empty") and "Ctrl+Alt+Y" in text("#trAgain"), text("#empty"))
    api._cfg |= {"screen_hotkey": "Shift+F9", "screen_again_hotkey": "F8"}
    check("no errors in the window", errs == [], str(errs))

    # ---------------------------------------------------------------- все темы в самом узком окне
    pg.set_viewport_size({"width": 380, "height": 760})
    for theme in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        have["on"] = False
        api._cfg |= {"theme": theme, "translator_words_model": "", "translator_words_skip": ""}
        api._words_found, api._space = None, "chat"
        api._spaces["translate"] = api._new_translation()
        load()
        pg.click("#bTr")
        until(lambda: count(".trneed") == 1 and pg.is_visible("#trSetup"), "sheet")
        fits = """() => { const out = [], w = innerWidth; for (const s of ['#trRegion', '#trWhole', '#trAgain', '.trlang', '#trMode', '#trSetup', '#bPomo', '#tSet', '.trneed', '.trpic', '.trpairs']) { const e = [...document.querySelectorAll(s)].pop(); if (!e) continue; const b = e.getBoundingClientRect(); if (b.width && (b.left < 0 || b.right > w + .5)) out.push([s, b.left, b.right]); }
            if (document.documentElement.scrollWidth > w) out.push('page'); if (log.scrollWidth > log.clientWidth + 1) out.push('log');
            const a = document.querySelector('#trMode').getBoundingClientRect(), p = document.querySelector('#bPomo').getBoundingClientRect(); if (a.right > p.left) out.push('switch');
            const x = document.querySelector('#trWhole').getBoundingClientRect(), y = document.querySelector('.trlang').getBoundingClientRect(); if (Math.abs(x.top + x.bottom - y.top - y.bottom) > 8) out.push('language is on another line'); return out; }"""
        r = pg.evaluate(fits)
        check(f"{theme}: the clean sheet fits", r == [], str(r))
        pg.screenshot(path=str(OUT / f"ui_screen_{theme}_empty.png"))
        have["on"] = True
        pg.evaluate("i => app.painter(i)", api._painter_info())
        pg.click("#trRegion")
        until(lambda: count(".trpic") == 1, "card")
        ready()
        pg.click(".trdo button:has-text('Текстом')")
        live(500)
        r = pg.evaluate(fits)
        check(f"{theme}: the translation fits", r == [] and pg.is_visible("#trAgain"), str(r))
        pg.screenshot(path=str(OUT / f"ui_screen_{theme}.png"))
        wide = []
        for w in (420, 460, 520, 600):
            pg.set_viewport_size({"width": w, "height": 760})
            live(60)
            r = pg.evaluate(fits)
            if r or not pg.is_visible("#trAgain"):
                wide.append((w, r))
            pg.locator("#trScreen").screenshot(path=str(OUT / f"ui_screen_{theme}_{w}.png"))
        pg.set_viewport_size({"width": 380, "height": 760})
        check(f"{theme}: the buttons stay in one line in wider windows too", wide == [], str(wide))
        pg.click("#tSet")
        live(400)
        r = pg.evaluate("""() => { const c = document.querySelector('#set .card').getBoundingClientRect(), out = []; for (const id of ['sTrWords', 'sTrFind', 'sTrHot', 'sTrAgain']) { const b = document.getElementById(id).getBoundingClientRect(); if (b.right > c.right || b.left < c.left || b.width < 50) out.push(id); } return out; }""")
        check(f"{theme}: the settings fit", r == [], str(r))
        pg.click("#sClose")
        live(100)
    check("no errors in the window in any theme", errs == [], str(errs))
    b.close()

print("\nfails:", fails)
sys.exit(1 if fails else 0)
