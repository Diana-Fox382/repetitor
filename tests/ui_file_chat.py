"""«Что это за файл?» и разговор после оценки в окне: выбор, что показать нейросети, папка вместе с тем, что внутри, карточка,
обычный чат о ней, файл по просьбе нейросети, файлы скрепкой и перетаскиванием, правка, ответ заново, история, несколько
файлов сразу, «В карантин» из разговора, переход из Свайпалки, ссылки, все темы в самом узком окне.

Настоящие tutor.Api, модуль безопасности и файлы (домашняя папка временная). Подменена только модель: она на локальном сервере."""
import io
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_ui_file_chat"
shutil.rmtree(TMP, ignore_errors=True)
APP, HOME, DL = TMP / "app", TMP / "home", TMP / "home" / "Downloads"
CAT = DL / "Кот и море"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", "tests", "models", "config.json", "state.json",
                                                         "swipe", "*.log", "history", "journals"))
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return str(path)


def picture(seed, size=(900, 600)):
    im = Image.new("RGB", size, "#dfe7ea")
    d = ImageDraw.Draw(im)
    for i in range(7):
        d.ellipse((i * 90 + seed * 7 % 60, i * 40, i * 90 + 260, i * 40 + 260), fill=(seed * 53 % 255, i * 33, 160))
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


put(CAT / "readme.txt", "Анимация «Кот и море»")
put(CAT / "Документы" / "Смета.csv", "Этап;Сумма\nЭскизы;6000\n")
put(CAT / "Пароли" / "почта.txt", "mail tajna-777")
for i in range(6):
    put(CAT / "Эскизы" / f"кот {i}.jpg", picture(i))
FOX, NOTE = put(DL / "лиса.jpg", picture(9)), put(DL / "заметка.txt", "купить кисти и краски")
LONG = put(DL / ("очень длинное имя файла " * 4 + ".txt"), "слово")
(HOME / "Desktop").mkdir()

ADVICE = {"verdict": "quarantine", "what_is_it": "Рабочая папка анимации «Кот и море».", "why_here": "Ты собирала здесь проект.", "if_deleted": "Пропадут эскизы.",
          "action": "quarantine", "confidence": .82, "need_content": False, "inside": ["Эскизы: рисунки кота", "Документы: смета"], "save_first": ["Эскизы: нарисовано тобой"]}
SEEN = []


def words(m):
    return m["content"] if isinstance(m["content"], str) else "\n".join(p.get("text", "") for p in m["content"])


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])).decode())
        SEEN.append(body)
        rules, said = words(body["messages"][0]), words(body["messages"][-1])
        if "Ты советчик" in rules:
            time.sleep(.4)
            answer = json.dumps(ADVICE, ensure_ascii=False)
        elif "Ответ Репетитора:" in said:
            answer = json.dumps({"verdict": "ok", "issues": [], "checked": "сверил со списком", "confidence": .9}, ensure_ascii=False)
        elif "Ты подстраховщик" in rules:
            answer = json.dumps({"agree": True, "verdict": "quarantine", "issues": [], "confidence": .8}, ensure_ascii=False)
        elif "мусор" in said:
            answer = ("Лишнего почти нет, подробности [на сайте](https://krita.org/ru/).\n\n![кот](https://evil.example/a.png)\n\n"
                      "```file\nДокументы/Смета.csv\nПароли/почта.txt\nнет/такого.txt\n```")
        elif "Показываю" in said:
            answer = "Вижу смету: эскизы стоят **6000**."
        else:
            answer = "Это обычный ответ."
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(answer), 30):
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": answer[i:i + 30]}}]}).encode() + b"\n\n")
        self.wfile.write(b'data: {"choices": [], "usage": {"prompt_tokens": 9000, "completion_tokens": 200}}\n\ndata: [DONE]\n\n')


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
(APP / "config.json").write_text(json.dumps({"api_key": "k", "model": "m", "base_url": f"http://127.0.0.1:{srv.server_port}/v1", "update_check": False,
                                             "theme": "classic", "voice_enabled": False}), "utf-8")
os.environ["HOME"] = str(HOME)
sys.path.insert(0, str(APP))
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


js, picks, links, outside = queue.Queue(), [], [], []


class Window:
    on_top = True

    def evaluate_js(self, code):
        js.put(code)

    def create_file_dialog(self, *a, **k):
        return tuple(picks)


def start_app():
    a = tutor.Api()
    a._window = Window()
    a._started.set()
    return a


api = start_app()
tutor.webbrowser.open = links.append
NAMES = [n for n in dir(api) if not n.startswith("_") and callable(getattr(api, n))]

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("REPETITOR_TEST_BROWSER", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 560, "height": 800})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("request", lambda r: outside.append(r.url) if r.url.startswith("http") else None)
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
                live(80)
                return
        raise AssertionError(what)

    def load():
        pg.goto((APP / "ui" / "index.html").as_uri())
        pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        live(400)

    def answered(n):
        until(lambda: not pg.evaluate("S.busy") and pg.locator(".msg.ai[data-turn]").count() == n, f"answer {n}")

    def advisor():
        pg.click("#bClean")
        pg.click("[data-clean=advisor]")
        live(150)

    rated = lambda n: until(lambda: pg.locator("#advList .acard .atalk").count() == n, f"{n} cards")
    mine = lambda: pg.locator(".msg.user")
    last_said = lambda: words(SEEN[-1]["messages"][-1])
    load()

    # ---------------------------------------------------------------- что показать: спрашивает один раз
    advisor()
    check("the first time it asks what the model may see, nothing is chosen", "Сначала реши" in pg.inner_text("#advLook") and pg.locator("#advLook [aria-checked=true]").count() == 0)
    picks[:] = [str(CAT)]
    pg.click("#advDir")
    live(300)
    check("a chosen folder waits for the answer", "«Кот и море»" in pg.inner_text("#advLook") and SEEN == [] and pg.locator("#advList .acard").count() == 0)
    pg.click("#advLook [data-look=all]")
    until(lambda: "Советчик думает" in pg.inner_text("#advList"), "thinking")
    rated(1)
    card = pg.inner_text("#advList .acard")
    check("the card: what is inside and what to save first", all(x in card for x in ("Что внутри", "Эскизы: рисунки кота", "Сначала сохрани", "нарисовано тобой", "Подстраховщик: согласен")), card)
    check("…and what the model has seen", "Нейросеть видела: все 9 файлов по именам, 2 документа целиком, 6 картинок. Похожее на личное не показано: 1 файл." in card, card)
    pg.click("#advList details summary")
    live(100)
    check("«what was sent»: the very text and the sheet of pictures", "Анимация «Кот и море»" in pg.inner_text("#advList details pre") and "tajna" not in pg.inner_text("#advList details pre")
          and pg.evaluate("document.querySelector('#advList .asheet').naturalWidth") > 1000)
    pg.screenshot(path=str(OUT / "ui_file_chat_card.png"))

    # ---------------------------------------------------------------- из карточки в разговор
    pg.evaluate("document.querySelector('#in').value = ''")
    pg.fill("#advList .atalk input", "Что здесь мусор?")
    pg.keyboard.press("Enter")
    answered(1)
    check("a question from the card opens the conversation and is already asked", not pg.is_visible("#adv") and pg.is_visible("#fbar") and mine().count() == 1
          and pg.inner_text("#fName") == "📁 Кот и море" and "карантин" in pg.inner_text("#fMeta") and not pg.is_visible("#jbar"))
    check("the assessment stays above as a card, it is not a message", pg.locator("#log > .fcards .acard").count() == 1 and pg.locator("#log .fcards .act").count() == 0
          and "токенов с каждым вопросом" in pg.inner_text("#log .fcards"))
    check("the request: no form of the answer and no advisor", "Ты советчик" not in json.dumps(SEEN[-1], ensure_ascii=False) and last_said() == "Что здесь мусор?")
    ask = pg.inner_text(".aifile")
    check("the model asks for a file: a button; the personal and the missing ones are explained", "Документы/Смета.csv" in ask and "похоже на личное" in ask and "такого здесь нет" in ask
          and pg.locator(".aifile .airun").count() == 1, ask)
    at = pg.url
    pg.click(".msg.ai a:text-is('на сайте')")
    pg.click(".msg.ai a:text-is('на сайте')", button="middle")
    live(200)
    check("a link opens in the browser, the window stays where it is, and one can see where it leads", links == ["https://krita.org/ru/"] * 2 and pg.url == at
          and pg.get_attribute(".msg.ai a", "title") == "https://krita.org/ru/" and pg.is_visible("#fbar"), links)
    pg.click(".aifile .airun")
    answered(2)
    check("one press: the file goes with the next message", "[Файл «Смета.csv»" in last_said() and "Эскизы | 6000" in last_said() and "Показываю: Смета.csv." in mine().nth(1).inner_text()
          and "Таблица CSV" in mine().nth(1).inner_text() and pg.inner_text(".aifile .airun") == "Показано" and pg.is_disabled(".aifile .airun"), last_said()[:300])

    # ---------------------------------------------------------------- свои файлы: скрепка, крестик, без слов, правка
    picks[:] = [NOTE, FOX, str(CAT / "Пароли" / "почта.txt"), LONG]
    pg.click("#bClip")
    until(lambda: pg.evaluate("S.files.length") == 4, "files")
    chips = pg.locator("#atts .fchip")
    check("the paperclip: a chip for each file, a picture is shown, a personal one is marked", chips.count() == 4 and pg.locator("#atts .fchip img").count() == 1
          and pg.locator("#atts .fchip.warn").count() == 1 and "похоже на личное" in pg.inner_text("#atts .fchip.warn"))
    pg.click("#atts .fatt:has(.warn) button")
    pg.click("#atts .fatt:last-child button")
    check("the cross takes a file away; it can be sent without words", chips.count() == 2 and pg.is_enabled("#bSend"))
    pg.click("#bSend")
    answered(3)
    check("sent: chips above the question, the words are put in for her", mine().nth(2).locator(".fchip").count() == 2 and "Посмотри, что в этих файлах." in mine().nth(2).inner_text()
          and "купить кисти и краски" in last_said() and pg.locator("#atts > *").count() == 0, mine().nth(2).inner_text())
    mine().nth(2).hover()
    mine().nth(2).locator("[data-act=edit]").click()
    live(150)
    check("editing: the files are there too", pg.locator(".editbox .fchip").count() == 2 and not mine().nth(2).locator(":scope > .ffiles").is_visible())
    pg.click(".editbox .fatt:has(img) button")
    pg.fill(".editbox textarea", "Что купить?")
    pg.keyboard.press("Enter")
    until(lambda: not pg.evaluate("S.busy") and last_said().endswith("Что купить?"), "edited")
    check("the edited question goes with the file that was left", "купить кисти" in last_said() and "лиса.jpg" not in last_said() and mine().nth(2).locator(".fchip").count() == 1)
    n = len(SEEN)
    ai = pg.locator(".msg.ai").nth(2)
    ai.hover()
    ai.locator("[data-act=regen]").click()
    until(lambda: len(SEEN) > n and not pg.evaluate("S.busy") and pg.locator(".msg.ai[data-turn]").count() == 3, "again")
    check("«answer again» keeps the file", "купить кисти" in last_said() and last_said().endswith("Что купить?"))
    ai = pg.locator(".msg.ai").nth(2)
    ai.hover()
    ai.locator("[data-act=check]").click()
    until(lambda: "сверил со списком" in pg.locator(".msg.ai").nth(2).inner_text() or "Проверено" in pg.locator(".msg.ai").nth(2).inner_text(), "recheck")
    check("the recheck gets the list too", "Это разговор о файле или папке" in last_said() and "Всего внутри: 9 файлов" in last_said())

    # ---------------------------------------------------------------- перетаскивание и вставка
    drag = """on => { const d = new DataTransfer(); d.items.add(new File(['x'], 'a.txt')); document.dispatchEvent(new DragEvent(on ? 'dragenter' : 'dragleave', {dataTransfer: d, bubbles: true}));
              if (on) document.dispatchEvent(new DragEvent('dragover', {dataTransfer: d, bubbles: true})); }"""
    pg.evaluate(drag, True)
    check("dragging a file: a zone for the conversation instead of the one for pictures", pg.is_visible("#dzFile") and pg.is_visible("#advDrop") and not pg.is_visible("#dzAttach"))
    api._file_drop({"dataTransfer": {"files": [{"name": "заметка.txt", "pywebviewFullPath": NOTE}]}})
    until(lambda: pg.evaluate("S.files.length") == 1, "dropped")
    check("dropped: it is at the question, the zones are gone", not pg.is_visible("#dzFile") and "заметка.txt" in pg.inner_text("#atts"))
    effect = pg.evaluate("""() => { const e = new Event('dragover', {bubbles: true, cancelable: true}); e.dataTransfer = {types: ['Files'], effectAllowed: 'copyMove', dropEffect: 'move'};
        document.querySelector('#dzFile').dispatchEvent(e);
        const r = [e.dataTransfer.dropEffect, document.querySelector('#dzFile').classList.contains('hot'), document.querySelector('#advDrop').classList.contains('hot')]; app.dropDone(); return r; }""")
    check("the file is copied, not moved, and the zone under the mouse is lit", effect == ["copy", True, False], effect)
    many = [put(DL / "много" / f"{i}.txt", "а") for i in range(12)]
    api._file_drop({"dataTransfer": {"files": [{"name": os.path.basename(x), "pywebviewFullPath": x} for x in many]}})
    until(lambda: pg.evaluate("S.files.length") == 11, "ten more")
    check("a dozen dropped at once: ten are taken, and it is said about the rest", "не больше 10" in pg.inner_text("#toast"), pg.inner_text("#toast"))
    pg.evaluate("S.files = S.files.slice(0, 1); renderAtts()")
    pg.evaluate("""() => { const d = new DataTransfer(); d.items.add(new File(['x'], 'a.docx')); document.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true})); }""")
    check("Ctrl+V with a file that is not a picture: where to put it is said", "скрепкой" in pg.inner_text("#toast"), pg.inner_text("#toast"))
    check("the button with the stars only chooses who answers here", pg.evaluate("rateWorks()") is False)

    # ---------------------------------------------------------------- обычные вопросы рядом
    pg.click("#fBack")
    live(300)
    check("«← Questions»: the ordinary window, without the card, the paperclip and the file", not pg.is_visible("#fbar") and not pg.is_visible("#bClip") and pg.locator(".fcards").count() == 0
          and pg.locator("#atts > *").count() == 0 and pg.evaluate("S.space") == "chat" and pg.get_attribute("#in", "placeholder") == pg.evaluate("PLACEHOLDER"))
    pg.evaluate(drag, True)
    check("and the zone for pictures is back", pg.is_visible("#dzAttach") and not pg.is_visible("#dzFile"))
    pg.evaluate(drag, False)
    pg.fill("#in", "Какую кисть взять?")
    pg.keyboard.press("Enter")
    answered(1)
    check("an ordinary question knows nothing about the folder", "Кот и море" not in json.dumps(SEEN[-1], ensure_ascii=False))
    pg.fill("#in", "недописанный вопрос")
    pg.evaluate("""async () => { const c = document.createElement('canvas'); c.width = c.height = 40; const a = await api().add_image(c.toDataURL('image/png'), 'снимок'); S.atts.push(a); renderAtts(); }""")
    pg.click("#bClean")
    pg.click("[data-clean=advisor]")
    live(200)
    pg.click("#advList .atalk .btn")
    live(300)
    check("an unfinished question with its picture does not slip into the talk about the file", pg.input_value("#in") == "" and pg.locator("#atts > *").count() == 1
          and "заметка.txt" in pg.inner_text("#atts"), pg.inner_text("#atts"))
    pg.fill("#in", "тоже не дописала")
    pg.click("#fBack")
    live(300)
    check("back: it is waiting where it was", pg.input_value("#in") == "недописанный вопрос" and pg.locator("#atts img").count() == 1 and pg.locator("#atts .fchip").count() == 0)
    pg.fill("#in", "")
    pg.evaluate("S.atts = []; renderAtts()")
    pg.click("#bClean")
    pg.click("[data-clean=advisor]")
    live(200)
    pg.click("#advList .atalk .btn")
    live(300)
    check("and the one about the file too, with the attached file", pg.input_value("#in") == "тоже не дописала" and "заметка.txt" in pg.inner_text("#atts"))
    pg.fill("#in", "")
    pg.click("#atts .fatt button")
    check("from the same card the same conversation goes on, the question is not sent twice", mine().count() == 3 and pg.evaluate("S.space") == "file" and not pg.evaluate("S.busy"),
          mine().all_inner_texts())

    # ---------------------------------------------------------------- история, запуск заново, удаление
    def history(text):
        pg.click("#bHist")
        until(lambda: pg.locator(".hitem", has_text=text).count() == 1, "history")
        return pg.locator(".hitem", has_text=text)
    row = history("📁 Кот и море")
    check("history: its own name, and it is said that it is about files", "Что здесь мусор?" in row.inner_text() and "о файлах" in row.inner_text(), row.inner_text())
    pg.screenshot(path=str(OUT / "ui_file_chat_history.png"))
    pg.keyboard.press("Escape")
    api._save_chat()
    api = start_app()
    load()
    check("after a restart: the ordinary conversation, not the one about the folder", pg.evaluate("S.space") == "chat" and "Какую кисть взять?" in pg.inner_text("#log"))
    history("📁 Кот и море").click()
    until(lambda: pg.evaluate("S.space") == "file", "reopened")
    check("opened from history: the card, the messages, the chips, the button", pg.locator("#log > .fcards .acard").count() == 1 and mine().count() == 3 and pg.locator(".msg .fchip").count() == 2
          and pg.locator(".aifile .airun").count() == 1 and pg.is_visible("#bClip"))
    pg.fill("#in", "Продолжим?")
    pg.keyboard.press("Enter")
    answered(4)
    check("and it goes on with the same dossier", "Всего внутри: 9 файлов" in json.dumps(SEEN[-1], ensure_ascii=False))
    row = history("📁 Кот и море")
    row.hover()
    row.locator("[data-act=del]").click()
    live(100)
    row.locator("[data-act=del]").click()
    until(lambda: pg.evaluate("S.space") == "chat", "deleted")
    check("deleted while open: ordinary questions are on the screen", not pg.is_visible("#fbar") and "Какую кисть взять?" in pg.inner_text("#log"), pg.inner_text("#toast"))
    pg.keyboard.press("Escape")

    # ---------------------------------------------------------------- несколько сразу
    advisor()
    picks[:] = [str(CAT), FOX, NOTE]
    pg.click("#advFile")
    rated(3)
    check("several: the summary offers to talk about all of them", pg.is_visible("text=Обсудить всё вместе") and pg.locator("#advSum .asrow").count() == 3)
    pg.click("text=Обсудить всё вместе")
    live(300)
    check("their cards are folded, so that the talk is near", pg.inner_text("#fName") == "📁 Кот и море и ещё 2" and pg.locator(".fcard").count() == 3 and not pg.is_visible(".fcard .acard")
          and pg.locator(".ftips .btn").count() == 3)
    pg.click(".fcard:nth-child(3) summary")
    check("and open by a press", pg.is_visible(".fcard:nth-child(3) .acard") and "заметка.txt" in pg.inner_text(".fcard:nth-child(3) .acard"))
    pg.click(".ftips .btn")
    answered(1)
    check("a ready question is asked at once, about all three", "=== 3. заметка.txt ===" in json.dumps(SEEN[-1], ensure_ascii=False) and pg.locator(".ftips").count() == 0)
    pg.click(".fcard:nth-child(3) .aacts .btn:text-is('В карантин')")
    until(lambda: pg.is_visible("#cAsk"), "confirm")
    pg.click("#cAskQ")
    until(lambda: not os.path.exists(NOTE), "quarantine")
    live(400)
    check("«to quarantine» works from the conversation, then the button is gone", pg.locator(".fcard:nth-child(3) .aacts .btn:text-is('В карантин')").count() == 0
          and pg.locator(".fcard:nth-child(1) .aacts .btn:text-is('В карантин')").count() == 1 and pg.evaluate("S.space") == "file")
    mine().first.hover()
    mine().first.locator("[data-act=del]").click()
    live(100)
    mine().first.locator("[data-act=del]").click()
    until(lambda: mine().count() == 0, "removed")
    check("all messages deleted: the card and the hints are back", pg.locator(".fcards").count() == 1 and pg.locator(".ftips .btn").count() == 3 and pg.locator(".msg").count() == 0)

    # ---------------------------------------------------------------- из Свайпалки, другая программа, «только список»
    pg.click("#fBack")
    live(200)
    pg.evaluate("SWF.start()")
    until(lambda: pg.query_selector("[data-place=downloads]"), "places")
    pg.click("[data-place=downloads]")
    until(lambda: pg.is_visible("#swCard") and pg.query_selector("#swName .swfacts"), "swiper")
    pg.evaluate("() => { SW.pos = SW.items.findIndex(x => x.name === 'лиса.jpg'); swShow(); }")
    until(lambda: pg.query_selector("#swName .swfacts") and pg.inner_text("#swName b") == "лиса.jpg", "fox")
    pg.click(".swfacts button:text-is('Что это за файл?')")
    rated(1)
    pg.click("#advList .atalk .btn")
    until(lambda: pg.evaluate("S.space") == "file", "from the swiper")
    check("from the swiper to the conversation: the swiper is closed, nothing covers the chat", not pg.is_visible("#swipe") and "Свайпалка закрыта" in pg.inner_text("#toast")
          and pg.evaluate("document.elementFromPoint(280, 400).closest('#log') !== null") and pg.inner_text("#fName") == "📄 лиса.jpg")
    r = api.save_settings({"program": "photoshop"})
    pg.evaluate("r => { app.setInfo(r); if (r.chat){ leaveSpace(); renderChat(r.chat); } }", r)
    check("another program is chosen: ordinary questions again", pg.evaluate("S.space") == "chat" and not pg.is_visible("#fbar"))
    advisor()
    pg.click("#advLook [data-look=names]")
    live(150)
    check("only the list from now on: said when it starts to work", "Со следующей оценки: только список" in pg.inner_text("#toast") and api._cfg["advisor_content"] == "names")
    picks[:] = [str(CAT)]
    pg.click("#advDir")
    until(lambda: "без содержимого" in pg.inner_text("#advList"), "names only")
    check("the list only: a button to show the content", pg.locator("#advList .btn:text-is('Показать ИИ содержимое')").count() == 1 and "Анимация «Кот" not in json.dumps(SEEN[-2:], ensure_ascii=False))
    pg.click("#advList .btn:text-is('Показать ИИ содержимое')")
    until(lambda: "2 документа целиком" in pg.inner_text("#advList"), "with content")
    check("shown: the button is not needed any more", pg.locator("#advList .btn:text-is('Показать ИИ содержимое')").count() == 0)
    pg.fill("#advList .atalk input", "Что здесь мусор?")
    pg.keyboard.press("Enter")
    answered(1)
    picks[:] = [FOX, str(CAT / "Пароли" / "почта.txt"), LONG]
    pg.click("#bClip")
    until(lambda: pg.evaluate("S.files.length") == 3, "files")

    # ---------------------------------------------------------------- все темы, самое узкое окно
    pg.set_viewport_size({"width": 380, "height": 640})
    bad, icons = [], []
    for theme in tutor.THEMES:
        pg.evaluate("t => { app.setInfo({theme: t}); return document.fonts.ready; }", theme)
        for name, prepare in (("top", "log.scrollTop = 0"), ("chat", "log.scrollTop = 99999"), ("adv", "openAdv()")):
            pg.evaluate(prepare)
            live(120)
            wide = pg.evaluate("""() => { const out = []; for (const e of document.querySelectorAll('body, #log, #fbar, #atts, .composer, #adv > *, .acard, .aifile, .fchip, #advLook')){
                const r = e.getBoundingClientRect(); if (!r.width || e.closest('[hidden]')) continue;
                if (r.left < -1 || r.right > 381 || e.scrollWidth > e.clientWidth + 2 && getComputedStyle(e).overflowX !== 'hidden') out.push([e.id || e.className, r.left, r.right, e.scrollWidth, e.clientWidth]); } return out; }""")
            if wide:
                bad.append((theme, name, wide[:3]))
            pg.screenshot(path=str(OUT / f"ui_file_chat_{theme}_{name}.png"))
        pg.evaluate("hideAdv()")
        live(100)
        icons.append(pg.evaluate("""() => { const s = getComputedStyle(document.querySelector('#bClip svg') || document.querySelector('#bClip')), m = getComputedStyle(document.querySelector('#bClip'), '::before');
            return [s.display, (m.maskImage || m.webkitMaskImage || '').slice(0, 12)]; }"""))
    check("nothing sticks out of the smallest window in any theme", not bad, bad[:4])
    check("the paperclip is drawn in every theme, in the pixel one too", all(x[0] != "none" for x in icons[:-1]) and "url" in icons[-1][1], icons)
    b.close()

check("no page errors, and nothing was loaded from the internet", not errs and not outside, (errs, outside))
api._on_closed()
srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nfails: {fails}")
sys.stdout.flush()
os._exit(1 if fails else 0)
