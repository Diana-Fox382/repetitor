"""Свайпалка для файлов в окне: быстрые папки, карточка каждого вида, порядки, копии, «на весь экран», советчик поверх
карточки, файл, который успели убрать, итог и карантин, «в следующий раз только новое», все темы в самом узком окне.

Настоящие tutor.Api, модуль безопасности и файлы (домашняя папка временная). Подменены реестр программ и сеть."""
import io
import json
import os
import queue
import shutil
import sys
import tempfile
import time
import wave
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_ui_swipe_files"
shutil.rmtree(TMP, ignore_errors=True)
APP, HOME, DL = TMP / "app", TMP / "home", TMP / "home" / "Downloads"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", "tests", "models", "config.json", "state.json", "swipe", "*.log"))
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
NOW, DAY = time.time(), 86400


def put(path, data, days=30):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    os.utime(path, (NOW - days * DAY, NOW - days * DAY))


def picture(seed, size=(900, 600), fmt="JPEG", **kw):
    im = Image.new("RGB", size, "#dfe7ea")
    d = ImageDraw.Draw(im)
    for i in range(7):
        d.ellipse((i * 90 + seed * 7 % 60, i * 40, i * 90 + 260, i * 40 + 260), fill=(seed * 53 % 255, i * 33, 160))
    b = io.BytesIO()
    im.save(b, fmt, **kw)
    return b.getvalue()


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return b.getvalue()


cat = picture(3)
put(DL / "кот.jpg", cat, 20)
put(DL / "кот (1).jpg", cat, 10)
put(DL / "урок.pdf", picture(5, (600, 850), "PDF"), 40)
put(DL / "krita-setup.exe", b"MZ" + b"0" * 4000, 400)
put(DL / "ткани.zip", zipped({f"ткань_{i:02}.jpg": b"0" * (1000 + i) for i in range(40)}), 50)
put(DL / "заметки.txt", "Купить бумагу\nПозвонить заказчику", 3)
put(DL / "расходы.csv", "Что;Сколько\nКисти;450,00\n", 6)
put(DL / "значок.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><circle cx="4" cy="4" r="3"/></svg>', 8)
put(DL / "что-то.xyz", b"\0\1\2" * 90, 9)
put(DL / "Эскизы" / "1.txt", "x" * 7000, 60)
put(DL / "Кисти.zip", zipped({"мокрая.abr": b"12345"}), 70)
put(DL / "Кисти" / "мокрая.abr", b"12345", 70)
put(DL / "Эскизы" / "вложено" / "2.txt", "y" * 500, 60)
with wave.open(str(DL / "птицы.wav"), "wb") as w:
    w.setparams((1, 2, 8000, 0, "NONE", ""))
    w.writeframes(b"\0\0" * 8000)
(HOME / "Desktop").mkdir()
(APP / "config.json").write_text(json.dumps({"api_key": "k", "model": "m", "base_url": "http://127.0.0.1:9/v1", "update_check": False, "theme": "classic", "advisor_content": "names"}), "utf-8")
os.environ["HOME"] = str(HOME)
sys.path.insert(0, str(APP))
import dossier  # noqa: E402
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
dossier.installed_programs = lambda: [{"key": "Krita", "name": "Krita 5.2.2", "version": "5.2.2", "publisher": "Krita", "location": ""}]
dossier.version_info = lambda p: {"product": "Krita", "version": "5.2.2", "company": "Krita Foundation"} if "krita" in p else {}
dossier.zone_identifier = lambda p: {"ZoneId": "3", "ReferrerUrl": "https://krita.org/ru/"} if "krita" in p else {}
fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


js, asked, launched = queue.Queue(), [], []


class Window:
    on_top = True

    def evaluate_js(self, code):
        js.put(code)

    def create_file_dialog(self, *a, **k):
        return (str(HOME / "Desktop"),)


api = tutor.Api()
api._window = Window()
api._started.set()
api.adv_start = lambda paths: asked.append(paths) or {"error": "Модель не настроена."}
real_launch = api.swipe_launch
api.swipe_launch = lambda iid: launched.append(iid) or real_launch(iid)
NAMES = [n for n in dir(api) if not n.startswith("_") and callable(getattr(api, n))]

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("REPETITOR_TEST_BROWSER", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 560, "height": 760})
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

    def until(cond, what, sec=6):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            live(30)
            if cond():
                return
        raise AssertionError(what)

    def start(order="name", dirs="whole"):
        pg.evaluate("SWF.start()")
        until(lambda: pg.query_selector("[data-place=downloads]"), "places")
        if dirs != pg.input_value("#swfDirs"):
            pg.select_option("#swfDirs", dirs)
            live(300)
        pg.select_option("#swfOrder", order)

    def ready():
        until(lambda: pg.is_visible("#swCard") and not pg.is_visible("#swWait") and pg.query_selector("#swName .swfacts"), "card")
        live(120)

    def go(name):
        """Перейти к карточке этого файла и дождаться её."""
        pg.evaluate("n => { SW.pos = SW.items.findIndex(x => x.name === n); swShow(); }", name)
        until(lambda: pg.query_selector("#swName .swfacts") and pg.inner_text("#swName b") == name, name)
        live(200)

    chips = lambda: pg.eval_on_selector_all("#swTags .swchip", "e => e.map(x => x.textContent)")
    names = lambda: pg.evaluate("SW.items.map(x => x.name)")
    about = lambda: pg.inner_text("#swName")

    pg.goto((APP / "ui" / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    live(500)

    # ---------------------------------------------------------------- старт
    pg.click("#bClean")
    pg.click("[data-clean=swipefiles]")
    until(lambda: pg.query_selector("[data-place=downloads]"), "places")
    check("start: explains the rules and shows the folders", "ничего не удаляется" in pg.inner_text("#swfStart")
          and "11 файлов и 2 папки" in pg.inner_text("[data-place=downloads]"), pg.inner_text("#swfPlaces"))
    check("start: an empty Desktop cannot be chosen", pg.is_disabled("[data-place=desktop]") and "пусто" in pg.inner_text("[data-place=desktop]"))
    pg.select_option("#swfDirs", "no")
    until(lambda: "папки" not in pg.inner_text("[data-place=downloads]"), "recount")
    check("start: without folders the count changes at once", "11 файлов," in pg.inner_text("[data-place=downloads]"), pg.inner_text("[data-place=downloads]"))
    pg.click("#swfPick")
    live(300)
    check("another folder: an empty one is said in words", "нет файлов" in pg.inner_text("#toast") and pg.is_visible("#swfStart"))
    pg.keyboard.press("Escape")
    check("Esc closes the start window", not pg.is_visible("#swfStart"))
    start("junk")
    pg.screenshot(path=str(OUT / "ui_swipe_files_start.png"))
    pg.click("[data-place=downloads]")
    ready()

    # ---------------------------------------------------------------- «сначала мусор» и копии
    check("junk first: the copies, the original in front", names()[:3] == ["кот.jpg", "кот (1).jpg", "krita-setup.exe"], names())
    check("what was found is told", "1 копия, 1 лишний установщик, 1 распакованный архив" in pg.inner_text("#swAnal"), pg.inner_text("#swAnal"))
    check("orders for files, not for photos", "По сайту, откуда скачано" in pg.inner_text("#swOrderTop") and "По месяцам" not in pg.inner_text("#swOrderTop"))
    check("the sound button is here only when there are videos", not pg.is_visible("#swSound"))
    check("a picture card: name, type, how long", pg.query_selector("#swCard img") and "Картинка JPG · лежит 20 дней" in about(), about())
    pg.click("#swTags .swbest")
    live(400)
    check("«keep this one»: the copy goes to «delete»", pg.evaluate("SW.items.slice(0, 2).map(x => x.mark)") == ["keep", "del"] and "копия" in pg.inner_text("#swUndoText"))
    pg.keyboard.press("Control+z")
    live(300)
    check("Ctrl+Z takes both marks back", pg.evaluate("SW.items.filter(x => x.mark).length") == 0 and pg.inner_text("#swName b") == "кот.jpg")
    pg.keyboard.press("ArrowLeft")
    until(lambda: pg.inner_text("#swName b") == "кот (1).jpg", "next")
    live(200)
    check("the last of the copies: a warning", chips() == ["Точная копия «кот.jpg»", "Остальные копии уже в «удалить»"], chips())
    box, btn = pg.query_selector("#swUndo").bounding_box(), pg.query_selector("#swLater").bounding_box()
    check("the undo bar does not cover the buttons", pg.is_visible("#swUndo") and box["y"] + box["height"] <= btn["y"], (box, btn))
    pg.keyboard.press("ArrowRight")
    until(lambda: pg.inner_text("#swName b") == "krita-setup.exe", "next")
    live(200)
    check("an installer: already installed, from where, cannot be started from here", chips() == ["Уже стоит: Krita 5.2.2"] and "На компьютере уже стоит Krita 5.2.2." in about()
          and "скачано с krita.org" in about() and "Открыть" not in pg.inner_text("#swName .swfacts"), about())

    # ---------------------------------------------------------------- карточки
    go("урок.pdf")
    check("PDF: its page is shown", pg.evaluate("document.querySelector('#swCard img').naturalHeight") > 1000 and "Открыть" in about())
    go("заметки.txt")
    check("text: the beginning of it", pg.inner_text("#swCard .swpaper") == "Купить бумагу\nПозвонить заказчику")
    go("расходы.csv")
    check("table: cells, numbers to the right", pg.inner_text("#swCard .swpaper tr:nth-child(2) td.num") == "450,00")
    go("птицы.wav")
    check("sound: a player", pg.evaluate("document.querySelector('#swCard audio').src").startswith("http://127.0.0.1:"))
    go("значок.svg")
    check("SVG: shown by the window itself, not tiny", pg.query_selector("#swCard img").bounding_box()["width"] > 200)
    go("что-то.xyz")
    check("unknown: an icon and honest words", "Файл .XYZ" in pg.inner_text("#swCard .swicon"))
    go("ткани.zip")
    rows, more = pg.locator("#swCard .swfrow").count(), pg.inner_text("#swCard .swfmore")
    check("archive: its files; what did not fit is counted", 5 < rows < 40 and more == f"и ещё {40 - rows}"
          and pg.evaluate("(e => e.scrollHeight <= e.clientHeight + 1)(document.querySelector('.swflist'))"), (rows, more))
    go("Эскизы")
    check("folder: one card with its size and count", "Эскизы · 7 КБ, 2 файла" in about() and pg.locator("#swCard .swfrow").count() == 2, about())
    pg.click(".swfacts button:text-is('Открыть')")
    live(200)
    check("«open» goes to the program (here only Windows can)", launched and "Windows" in pg.inner_text("#toast"))

    go("Кисти")
    check("the folder from an archive: nothing to warn about yet", chips() == [], chips())
    go("Кисти.zip")
    pg.keyboard.press("ArrowLeft")
    live(400)
    go("Кисти")
    check("the archive is already in «delete»: the folder's card warns", chips() == ["Архив с этим уже в «удалить»"], chips())
    pg.evaluate("(() => { const x = SW.items.find(y => y.name === 'Кисти.zip'); x.mark = ''; return api().swipe_mark(x.id, ''); })()")

    # ---------------------------------------------------------------- на весь экран и советчик
    go("урок.pdf")
    small = pg.query_selector("#swCard img").bounding_box()["height"]
    pg.keyboard.press(" ")
    live(150)
    check("Space: the page on the whole window", pg.query_selector("#swCard img").bounding_box()["height"] > small + 100 and not pg.is_visible("#swName"))
    pg.keyboard.press("Escape")
    live(100)
    pg.click(".swfacts button:text-is('Что это за файл?')")
    live(300)
    check("the advisor opens above the card, about this file", asked and asked[-1] == [str(DL / "урок.pdf")] and pg.evaluate(
        "document.elementFromPoint(280, 60).closest('#adv') !== null"), asked)
    pg.keyboard.press("ArrowLeft")
    live(300)
    check("while it is open the arrows do not swipe underneath", pg.evaluate("SW.items.find(x => x.name === 'урок.pdf').mark") == "")
    (DL / "урок.pdf").unlink()  # как будто советчик как раз убрал его
    at = pg.evaluate("SW.items[swNextIndex(SW.pos + 1)]?.name")
    pg.keyboard.press("Escape")
    until(lambda: pg.query_selector("#swName .swfacts") and pg.inner_text("#swName b") == at, "after advisor")
    check("the file was removed meanwhile: said so, and the next card", "уже нет на диске" in pg.inner_text("#toast") and pg.is_visible("#swipe"))

    # ---------------------------------------------------------------- порядки
    pg.select_option("#swOrderTop", "size")
    ready()
    sizes = pg.evaluate("SW.items.map(x => x.size)")
    check("by weight: big first, the folder has its size", sizes == sorted(sizes, reverse=True) and names().index("Эскизы") < names().index("krita-setup.exe"), names())
    pg.select_option("#swOrderTop", "new")
    ready()
    check("by date: new first, with a month", names()[0] == "птицы.wav" and len(chips()[0].split()) == 2, (names(), chips()))
    pg.select_option("#swOrderTop", "kinds")
    ready()
    check("by kind: installers together, with the name of the kind", chips()[0] == pg.evaluate("SW.months[SW.items[SW.pos].id]") and names()[0] == "krita-setup.exe", names())
    pg.select_option("#swOrderTop", "site")
    ready()
    check("by site", names()[0] == "krita-setup.exe" and api._cfg["swipe_files_order"] == "site")

    # ---------------------------------------------------------------- итог и карантин
    pg.evaluate("""SW.items.forEach(x => { if (!x.mark){ x.mark = x.name === 'Эскизы' ? 'del' : 'keep'; api().swipe_mark(x.id, x.mark); } })""")
    live(500)
    pg.click("#swFinish")
    live(200)
    check("the summary speaks of files", "Нажми на файл" in pg.inner_text("#swEndHint") and "(2)" in pg.inner_text("#swnDel")
          and pg.query_selector("#swGrid .swg img") is not None, pg.inner_text("#swEnd"))
    pg.screenshot(path=str(OUT / "ui_swipe_files_end.png"))
    pg.click("#swGo")
    until(lambda: pg.is_visible("#cAsk"), "confirm")
    check("the usual confirmation, the folder with its contents", "📁 Эскизы" in pg.inner_text("#cAskList") and "2 файла" in pg.inner_text("#cAskList"))
    pg.click("#cAskQ")
    until(lambda: not (DL / "Эскизы").exists() and not (DL / "кот.jpg").exists(), "quarantine")
    live(300)
    check("both are in quarantine, the summary is empty now", "(0)" in pg.inner_text("#swnDel") and len(api.clean_state()["items"]) == 2)
    pg.click("#swClose")
    put(DL / "новый.txt", "свежий", 0)
    start("name")
    check("next time: how many are new", "ещё не решено: 1 из" in pg.inner_text("[data-place=downloads]"), pg.inner_text("[data-place=downloads]"))
    pg.click("[data-place=downloads]")
    ready()
    check("and only the new file is shown", pg.inner_text("#swName b") == "новый.txt" and "Ещё не решено: 1" in pg.inner_text("#toast"))

    # ---------------------------------------------------------------- фото после файлов, темы, узкое окно
    pg.click("#swClose")
    pg.evaluate("d => swOpen(d, false, 'name')", str(DL))
    until(lambda: pg.query_selector("#swCard img"), "photos")
    live(200)
    check("the photo swiper after files is itself again", "По месяцам" in pg.inner_text("#swOrderTop") and pg.query_selector("#swName .swfacts") is None
          and pg.evaluate("document.querySelector('#swipe').dataset.mode") == "photo" and pg.is_visible("#swSound"))
    pg.click("#swClose")
    pg.set_viewport_size({"width": 380, "height": 520})
    start("name")
    pg.click("[data-place=downloads]")
    ready()
    bad, see_through = [], []
    for theme in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        pg.evaluate("t => { app.setInfo({theme: t}); return document.fonts.ready; }", theme)
        for name in ("krita-setup.exe", "ткани.zip", "заметки.txt", "расходы.csv", "кот (1).jpg", "птицы.wav"):
            go(name)
            r = pg.evaluate("""() => { const q = s => document.querySelector(s).getBoundingClientRect(), s = q('#swStage'), c = document.querySelector('#swCard').firstElementChild.getBoundingClientRect(),
                h = q('#swHint'); return {stage: [s.left, s.top, s.right, s.bottom], card: [c.left, c.top, c.right, c.bottom], hint: h.bottom, page: document.documentElement.scrollWidth}; }""")
            if r["hint"] > 521 or r["page"] > 380 or r["card"][0] < 0 or r["card"][2] > 380 or r["card"][3] - r["card"][1] < 60:
                bad.append((theme, name, r))
        alpha = pg.evaluate("""() => { const c = document.createElement('canvas').getContext('2d'); c.fillStyle = getComputedStyle(document.querySelector('#swUndo')).backgroundColor;
            c.fillRect(0, 0, 1, 1); return c.getImageData(0, 0, 1, 1).data[3]; }""")
        if alpha < 255:
            see_through.append((theme, alpha))
        pg.screenshot(path=str(OUT / f"ui_swipe_files_{theme}.png"))
    check("fits the smallest window in every theme", not bad, str(bad[:2]))
    check("the undo bar lies on the picture and is not see-through in any theme", not see_through, see_through)
    b.close()

check("no page errors", not errs, errs)
api._on_closed()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
