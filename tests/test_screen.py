"""Перевод с экрана внутри программы (tutor.py): выбор места, лист поверх него, тихий режим, установка чтения, клавиша, своя
модель для слов, словарик, правка перевода. Окна Windows, чтение и провайдер подделаны, остальное настоящее."""
import json
import re
import shutil
import sys
import tempfile
import threading
import time
from contextlib import nullcontext
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_screen_test"
shutil.rmtree(TMP, ignore_errors=True)
APP = TMP / "app"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", "tests", "models", "config.json", "state.json", "glossary.json",
                                                         "swipe", "*.log", "history", "journals"))
sys.path[:0] = [str(APP), str(Path(__file__).resolve().parent)]
from PIL import Image, ImageChops, ImageDraw  # noqa: E402

from painter_server import Provider  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


# ---------------------------------------------------------------- какой моделью переводить словами
import translator as T  # noqa: E402

rank = lambda *names: sorted((n for n in names if T.words_score(n)), key=lambda n: -T.words_score(n)[0])
check("the stronger translators first, whatever the provider writes before the name", rank("claude-opus-5-5", "openai/gpt-6.2-astra", "deepseek/deepseek-v4.1-flash", "gpt-5.1", "google/gemini-3.8-flash", "openai/gpt-6.2-sol", "gpt-4o-mini")
      == ["openai/gpt-6.2-astra", "openai/gpt-6.2-sol", "google/gemini-3.8-flash", "claude-opus-5-5", "deepseek/deepseek-v4.1-flash", "gpt-5.1", "gpt-4o-mini"],
      rank("claude-opus-5-5", "openai/gpt-6.2-astra", "deepseek/deepseek-v4.1-flash", "gpt-5.1", "google/gemini-3.8-flash", "openai/gpt-6.2-sol", "gpt-4o-mini"))
check("a small version is weaker, «gemini» is not «mini»", T.words_score("gpt-5.5-mini")[0] < T.words_score("gpt-5.5")[0] and T.words_score("gemini-3.8-flash")[0] > 90)
check("models for pictures, sound and search do not translate", not any(T.words_score(x) for x in ("gpt-image-2.6-sunburst", "text-embedding-3-large", "gpt-6.2-sol-audio", "gemini-3-pro-image", "whisper-1", "gpt-5.5-codex", "unknown-model")))
P = {"id": "p1", "name": "DDTokens", "base_url": "http://one/v1", "api_key": "k1", "api_format": "openai", "active_model": "m",
     "models": [{"id": "m", "name": "", "model": "gpt-5.1", "price_in": 1, "price_out": 2, "price_currency": "$"}, {"id": "n", "name": "", "model": "gpt-6.2-sol", "price_in": 7, "price_out": 9, "price_currency": "$"}]}
CFG = {"connection_profiles": [P], "active_profile": "p1", "model": "gpt-5.1", "base_url": "http://one/v1", "api_key": "k1", "price_in": 1}
s = T.speaker(CFG | {"translator_words_connection": "p1", "translator_words_model": "gpt-6.2-sol"})
check("its own model for words comes with its key and prices", (s["model"], s["price_in"], s["price_out"], s["price_currency"]) == ("gpt-6.2-sol", 7, 9, "$") and T.speaker(CFG)["model"] == "gpt-5.1", s)
check("its connection is gone: the model of the chat", T.speaker(CFG | {"translator_words_connection": "old", "translator_words_model": "gpt-6.2-sol"})["model"] == "gpt-5.1")
found = [{"connection": "p1", "name": "DDTokens", "model": "gpt-6.2-astra", "dear": True}, {"connection": "p1", "name": "DDTokens", "model": "gpt-6.2-sol", "dear": False}]
check("advice: a clearly better one that is not expensive", T.advice(CFG, found)["model"] == "gpt-6.2-sol" and T.advice(CFG | {"model": "gpt-6.2-sol"}, found) is None and T.advice(CFG, []) is None)
check("a request to correct the picture, a question and a text are told apart", all(map(T.edits, ("кнопку назови «Готово»", "сделай на ты", "имена не трогай")))
      and not any(map(T.edits, ("что значит Cancel?", "переведи на английский: Привет, как дела у тебя", "Where have you been all this time?"))))
check("a text to translate is told from a question", T.material("Where have you been all this time?") and T.material("Жила-была кошка. " * 20) and not T.material("как сказать «привет» по-японски?") and not T.material("ok"))
full = T.with_book("Основа", {"words": "Слова:\n{слова}", "novel": "«{имя}»\n{рассказ}", "before": "Было:\n{реплики}", "learn": "УЧИ", "remember": "ПОМНИ"},
                   "- A: не переводить", {"name": "Лес", "about": " Сказка. "}, [("Hi.", "Привет.")], True, True)
check("the instruction with the book and the novel", full == "Основа\n\n«Лес»\nО чём она и кто с кем говорит: Сказка.\n\nСлова:\n- A: не переводить\n\nБыло:\nHi. → Привет.\n\nУЧИ\n\nПОМНИ", full)
check("nothing to add: the instruction is as it was", T.with_book("Основа", {"words": "x", "novel": "y"}) == "Основа")

# ---------------------------------------------------------------- программа
WORDS = {"Save": "Сохранить", "Cancel": "Отмена", "Open the file": "Открой файл"}
MODE = {"error": 0, "slow": 0.0}


def answer(ask):
    if ask.get("get"):
        return None
    said = ask["fields"]["messages"][-1]["content"]
    said = said if isinstance(said, str) else " ".join(p.get("text", "") for p in said)
    rows = re.findall(r"(?m)^\[(\d+)\] (.*?)(?: \{\d+\})?$", said)
    if not rows:
        return None
    time.sleep(MODE["slow"])
    if MODE["error"]:
        return MODE["error"], {"error": {"message": "no credits"}}
    return 200, {"choices": [{"message": {"content": "\n".join(f"[{n}] {WORDS.get(t.replace(' / ', ' '), '=')}" for n, t in rows)}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


pr = Provider()
pr.words, pr.rules, pr.models = "Просто ответ.", [answer], ["gpt-5.1"]
(APP / "config.json").write_text(json.dumps({"update_check": False, "voice_enabled": False, "stream": False, "active_profile": "p1", "connection_profiles": [P | {"base_url": pr.url}]}), "utf-8")
import ocr  # noqa: E402
import overlay  # noqa: E402
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
wc = tutor.wincapture
MONS = [{"rect": (0, 0, 2560, 1600), "work": (0, 0, 2560, 1560), "primary": True, "scale": 1.5}, {"rect": (-1920, -1084, 0, -4), "work": (-1920, -1084, 0, -44), "primary": False, "scale": 1.0}]
f = overlay.font(22)
SCREEN = Image.new("RGB", (4480, 2684), (32, 33, 38))          # оба монитора вместе, левый верхний угол в точке (-1920, -1084)
LINES = {}


def write(x, y, text):
    """Надпись на экране (x, y в точках экрана) и то, как её прочитают."""
    d = ImageDraw.Draw(SCREEN)
    d.text((x + 1920, y + 1084), text, fill=(235, 235, 235), font=f)
    LINES[text] = tuple(v + p for v, p in zip(d.textbbox((x, y), text, font=f), (-5, -5, 5, 5)))


write(500, 400, "Save")
write(500, 460, "Cancel")
write(-1500, -900, "Open the file")


class Reader:
    """Читает только то, что попало в выбранное место."""
    scale, closed, fail, woken = [], 0, None, 0
    where = None

    def lines(self, img, scale=1.0, stop=lambda: False):
        self.scale.append(scale)
        if self.fail:
            raise self.fail
        l, t, r, b = self.where
        return [ocr.Line((x0 - l, y0 - t, x1 - l, y1 - t), text, .99) for text, (x0, y0, x1, y1) in LINES.items() if l <= x0 and t <= y0 and x1 <= r and y1 <= b]

    def wake(self):
        self.woken += 1

    def warm(self):
        if self.fail:
            raise self.fail

    def close(self):
        self.closed += 1


class Overlay:
    available, capture_safe, visible = True, True, False
    now = None

    def __init__(self):
        self.shown, self.updates, self.hidden = [], [], 0

    def show(self, img, x, y, hwnd=None, rect=None, seconds=0, **k):
        self.shown.append((img, x, y, hwnd, seconds, k))
        self.now, self.visible = img, True

    def update(self, img):
        if self.visible:
            self.updates.append(img)
            self.now = img

    def hide(self, wait=False):
        self.hidden += self.visible
        self.visible = False

    def prepare(self):
        pass


class Picker:
    answer, asked, last, open, again = (440, 380, 900, 520), [], None, False, 0

    def pick(self, text, last=None):
        self.asked.append(text)
        Picker.last = last
        return self.answer

    def same(self):
        Picker.again += 1

    def cancel(self):
        pass


class Window:
    on_top = True

    def __init__(self):
        self.calls = []

    def evaluate_js(self, code):
        self.calls.append(code)


own = []
wc.physical_pixels = nullcontext
wc.monitors = lambda: MONS
wc.cursor_monitor_rect = lambda: MONS[0]["rect"]
wc.monitor_rect_of = lambda r: next(m["rect"] for m in MONS if m["rect"][0] <= r[0] < m["rect"][2])


def grab(r):
    """Снимок экрана. Старая Windows снимает и лист с переводом поверх него."""
    im = SCREEN.crop((r[0] + 1920, r[1] + 1084, r[2] + 1920, r[3] + 1084))
    ov = api._overlay
    if ov.visible and not ov.capture_safe:
        im.paste(ov.now, (ov.shown[-1][1] - r[0], ov.shown[-1][2] - r[1]), ov.now)
    return im


wc.grab = grab
wc.window_at = lambda x, y: 55
wc.window_picture = lambda h: (SCREEN.crop((400 + 1920, 300 + 1084, 1400 + 1920, 1100 + 1084)), (400, 300))
wc.hide_quietly, wc.show_quietly = (lambda h: own.append("hide")), (lambda h: own.append("show"))
wc.window_around = lambda r: 55
wc.window_title = lambda h: {55: "Photoshop", 66: "Игра"}.get(h, "")
wc.window_rect = lambda h: (-1900, -1000, -200, -100) if h == 66 else (400, 300, 1400, 1100)
wc.window_info = lambda h: {}
wc.is_own_window = lambda h: False
wc.last_input = lambda: 0
have = {"on": True}
ocr.ready = lambda folder=None: have["on"]
ocr.left_to_load = lambda folder=None: 0 if have["on"] else 68_000_000
api = tutor.Api()
api._window, api._overlay, api._reader, api._picker = Window(), Overlay(), Reader(), Picker()
api._started.set()
api._own = lambda: 99
api._work_target = lambda: (55, None)
api._where_now = lambda rec, *a: (tuple(rec.screen), tuple(rec.win or rec.screen))
ov = api._overlay
ov.on_hidden, ov.on_esc = api._marks_gone, api._sheet_dismissed


def events(name):
    head = f"window.app && app.{name}("
    return [json.loads("[" + c[len(head):-1] + "]") for c in api._window.calls if c.startswith(head)]


def wait(fn, sec=15):
    end = time.monotonic() + sec
    while not fn() and time.monotonic() < end:
        time.sleep(.01)
    return bool(fn())


def asked():
    """Вопросы к модели, без списков моделей."""
    return [r for r in pr.seen if r.get("fields")]


def fresh():
    api._window.calls.clear()
    ov.shown.clear(), ov.updates.clear(), own.clear(), pr.seen.clear(), Reader.scale.clear()
    api._stop_watch()
    ov.visible, ov.hidden = False, 0


def flow(what="region", where=(440, 380, 900, 520)):
    fresh()
    Picker.answer = Reader.where = where
    api._screen_flow(what)
    wait(lambda: not api._busy)
    time.sleep(.05)


# ---------------------------------------------------------------- переводчик в окне закрыт: всё происходит на экране
api.send("Обычный вопрос", [])
wait(lambda: not api._busy)
flow()
conv = api._spaces["translate"]["conv"]
turns = conv.all_turns()
check("our own window steps aside while she chooses", own == ["hide", "show"] and Picker.asked == ["Выдели мышкой, что перевести. Потом это место переведёт F8. Enter: весь экран, Esc: отмена"], Picker.asked)
check("the sheet lies exactly over the chosen place and can be removed with Esc", len(ov.shown) == 1 and ov.shown[0][1:4] == (440, 380, 55) and ov.shown[0][0].size == (460, 140) and ov.shown[0][5]["esc"] and ov.shown[0][4] == 0)
check("it says what is going on, then shows the translation without extra words", ov.shown[0][0].getbbox() and len(ov.updates) >= 2 and ov.updates[-1].getpixel((230, 14))[3] == 0 and ov.updates[-1].getbbox()[1] > 15, [u.getbbox() for u in ov.updates])
check("the translation is where the original was", all(ov.updates[-1].crop(tuple(int(v) - p for v, p in zip(LINES[t], (440, 380, 440, 380)))).getbbox() for t in ("Save", "Cancel")))
check("the snapshot itself never leaves the computer", all(not r["images"] for r in pr.seen) and "Окно: Photoshop" in pr.seen[-1]["fields"]["messages"][-1]["content"])
check("text is read with the scale of that screen", Reader.scale == [1.5])
check("reading starts to load while she is still choosing", api._reader.woken == 1)
check("the ordinary chat does not notice", not events("drawing") and not events("onDrawn") and api._space == "chat" and len(api._spaces["chat"]["conv"].all_turns()) == 2)
check("and the translation waits in the translator, with its price", [t.role for t in turns] == ["user", "assistant"] and turns[0].text == "Переведи на экране" and "Save → Сохранить" in turns[1].text and turns[1].usage["in"] == 100, turns)


def on_sheet(*words):
    """Какие надписи сейчас видны на листе."""
    return [w for w in words if ov.now.crop(tuple(int(v) - p for v, p in zip(LINES[w], (440, 380, 440, 380)))).getbbox()]


def covered(word, fn):
    """Закрыть эту надпись чужим меню, посмотреть и убрать меню."""
    box = tuple(int(v) + p for v, p in zip(LINES[word], (1920 - 20, 1084 - 14, 1920 + 20, 1084 + 14)))
    was = SCREEN.crop(box)
    d = ImageDraw.Draw(SCREEN)
    d.rectangle(box, fill=(250, 250, 250))
    for i in range(6):
        d.line((box[0], box[1] + 5 + i * 9, box[2], box[1] + 5 + i * 9), fill=(60, 60, 60))
    api._view_watch.check()
    got = fn()
    SCREEN.paste(was, box[:2])
    api._view_watch.check()
    return got


both = lambda: on_sheet("Save", "Cancel")
check("the sheet looks at the page: a menu over one label hides only that one", covered("Cancel", both) == ["Save"] and both() == ["Save", "Cancel"], both())
for peek in (True, False):
    ov.capture_safe = False
    pic = wc.window_picture
    if not peek:
        wc.window_picture = lambda h: (Image.new("RGB", (1000, 800)), (400, 300))
    flow()
    rec = conv.all_turns()[-2].images[0]
    check(f"an older Windows shows our sheet in snapshots: {'the window itself is asked' if peek else 'its picture is black, so what is around the label is looked at'}",
          rec.peek is peek and both() == ["Save", "Cancel"] and covered("Cancel", both) == ["Save"], (rec.peek, both()))
    wc.window_picture = pic
wc.window_at = lambda x, y: 77 if y < 440 else 55
api._view_watch.check()
check("another window came over the upper label", both() == ["Cancel"], both())
wc.window_at = lambda x, y: 99
api._view_watch.check()
check("our own window lies over everything: nothing to show there", both() == [])
wc.window_at = lambda x, y: 55
api._view_watch.check()
check("and moved away", both() == ["Save", "Cancel"])
api._window.calls.clear()
api._view_watch.gone()
check("no label has a place for a long time: the sheet leaves quietly", not ov.visible and api._view_watch is None and events("marksShown") == [[False]] and events("notice") == [])
ov.capture_safe = True
flow(where=(-1600, -950, -1000, -800))
check("another monitor with negative coordinates and its own scale", ov.shown[0][1:3] == (-1600, -950) and Reader.scale == [1.0] and "Открой файл" in conv.all_turns()[-1].text)
api._work_target = lambda: (66, None)
flow("screen", (-1920, -1084, 0, -4))
check("the whole screen: the one with the program, nobody asks to choose", len(Picker.asked) == 4 and ov.shown[0][1:3] == (-1920, -1084) and ov.shown[0][0].size == (1920, 1080) and ov.shown[0][3] is None, (Picker.asked, ov.shown and ov.shown[0][1:4]))
api._work_target = lambda: (55, None)
Picker.answer = ()
fresh()
Reader.where = MONS[0]["rect"]
api._screen_flow("region")
wait(lambda: not api._busy)
check("Enter while choosing: the screen under the mouse", ov.shown[0][0].size == (2560, 1600))
Reader.where = where = (440, 380, 900, 520)
flow(where=where)
n = len(conv.all_turns())
fresh()
Picker.answer = "same"
api._screen_flow("region")
wait(lambda: not api._busy)
check("Space: the same place once more, it is outlined and named in the hint", Picker.last == where and "Пробел: то же место" in Picker.asked[-1] and ov.shown[0][1:3] == (440, 380) and ov.shown[0][0].size == (460, 140) and len(conv.all_turns()) == n + 2, (Picker.last, ov.shown and ov.shown[0][1:3]))
Picker.open = True
api._on_screen_hotkey()
time.sleep(.1)
check("the key pressed again while choosing means the same", Picker.again == 1 and not api._busy)
Picker.open = False
n = len(conv.all_turns())
flow(where=None)
check("Esc while choosing: nothing at all", ov.shown == [] and pr.seen == [] and len(conv.all_turns()) == n and own == ["hide", "show"])
flow(where=(1500, 1000, 1700, 1100))
check("no text there: said right on the screen, the sheet is gone", events("notice") and "Текста на этом месте не нашлось" in events("notice")[-1][0] and len(ov.shown) == 2 and ov.shown[1][4] == 4 and len(conv.all_turns()) == n, events("notice"))
MODE["error"] = 402
flow()
check("the model refused: the reason is on the screen too", events("notice") and len(ov.shown) == 2 and len(conv.all_turns()) == n and not api._busy, events("notice"))
MODE["error"] = 0
Reader.fail = ocr.OcrError("Модели для чтения текста не скачаны.")
flow()
check("reading failed: said so", "не скачаны" in events("notice")[-1][0] and not api._busy)
Reader.fail = None
wc.grab, grab = (lambda r: 1 / 0), wc.grab
flow()
check("no snapshot: our window comes back anyway", own == ["hide", "show"] and "Не получилось сделать снимок" in events("notice")[-1][0] and not api._capture_lock.locked())
wc.grab = grab

# ---------------------------------------------------------------- остановить и занятость
MODE["slow"] = .5
fresh()
Picker.answer = Reader.where = (440, 380, 900, 520)
api._screen_flow("region")
wait(lambda: pr.seen, 5)
flow_n = len(ov.shown)
api._screen_flow("region")
check("pressed again while it works: «подожди», one translation at a time", len(pr.seen) == 1 and len(ov.shown) == flow_n + 1 and "отвечаю" in str(events("notice")[-1]).lower() or "подожди" in str(events("notice")[-1]).lower(), events("notice"))
api.stop()
wait(lambda: not api._busy)
check("stopped: the sheet is gone, nothing stays in the talk", len(conv.all_turns()) == n and not api._busy)
MODE["slow"] = 0.0

MODE["slow"] = .5
fresh()
api._screen_flow("region")
wait(lambda: pr.seen, 5)
ov.on_esc(), ov.hide(), ov.on_hidden()
wait(lambda: not api._busy)
check("Esc before the translation is ready: it is not needed any more", len(conv.all_turns()) == n and not api._busy and not ov.visible, len(conv.all_turns()))
MODE["slow"] = 0.0
flow()
ov.on_esc(), ov.hide(), ov.on_hidden()
check("Esc after it: only the sheet goes, the translation stays in the talk", len(conv.all_turns()) == n + 2 and not api._cancel.is_set() and api._view_watch is None)

# ---------------------------------------------------------------- то же место одной клавишей
flows, offs, real_flow, real_off = [], [], api._screen_flow, api._sheet_off
api._screen_flow = lambda what: (real_flow(what), flows.append(what))
api._sheet_off = lambda: offs.append(real_off()) or offs[-1]


def press():
    """Нажать F8 и дождаться, пока всё уляжется."""
    fresh_calls()
    n = len(flows)
    api._on_again_hotkey()
    wait(lambda: offs[-1] or len(flows) > n)
    wait(lambda: not api._busy and not api._capture_lock.locked())
    time.sleep(.05)


def fresh_calls():
    api._window.calls.clear()
    ov.shown.clear(), ov.updates.clear(), own.clear(), pr.seen.clear(), Reader.scale.clear()


place = (440, 380, 900, 520)
flow(where=place)
asks, n = len(Picker.asked), len(conv.all_turns())
press()
check("F8 while the translation is on the screen: it goes away, nothing else happens", not ov.visible and api._view_watch is None and events("marksShown") == [[False]] and pr.seen == [] and len(conv.all_turns()) == n and not api._cancel.is_set())
press()
check("F8 again: the same place at once, nobody asks where", ov.visible and ov.shown[0][1:3] == place[:2] and both() == ["Save", "Cancel"] and len(Picker.asked) == asks)
check("nothing has changed there: the ready translation, no reading, no model, no second copy in the talk", pr.seen == [] and Reader.scale == [] and len(conv.all_turns()) == n and events("marksShown") == [["tr:screen", 0]], (len(pr.seen), Reader.scale))
check("our window is hidden for the snapshot only if it covers the place", own == ["hide", "show"])
api._own = lambda: 66
press(), press()
check("it stands aside: nothing blinks", ov.visible and own == [], own)
api._own = lambda: 99
was = dict(LINES), SCREEN.copy()
write(700, 460, "Open the file now")
WORDS["Open the file now"] = "Открой файл сейчас"
press(), press()
said = asked()[0]["fields"]["messages"][-1]["content"] if asked() else ""
check("one more label there: only it goes to the model", len(asked()) == 1 and "Open the file now" in said and "Save" not in said and "Cancel" not in said
      and [p[:2] for p in conv.all_turns()[-1].data["pictures"][0]["pairs"]] == [["Save", "Сохранить"], ["Cancel", "Отмена"], ["Open the file now", "Открой файл сейчас"]] and len(conv.all_turns()) == n + 2, (said, conv.all_turns()[-1].data))
d = ImageDraw.Draw(SCREEN)
d.rectangle((440 + 1920, 380 + 1084, 900 + 1920, 520 + 1084), fill=(32, 33, 38))
LINES.clear()
write(520, 410, "Cancel")
api._view_watch.check()
check("the page is another one now", not api._view_watch.fits)
press()
check("then F8 does not remove what is not seen anyway, it translates the new page", ov.visible and [p[0] for p in conv.all_turns()[-1].data["pictures"][0]["pairs"]] == ["Cancel"] and asked() == [], [p for p in conv.all_turns()[-1].data["pictures"][0]["pairs"]])
LINES.clear(), LINES.update(was[0]), SCREEN.paste(was[1])
flow(where=place)
pid = conv.all_turns()[-1].data["pictures"][0]["id"]
api.translator_open()
r = api.pair_edit(pid, 1, "Передумать")
press()
check("her own correction comes back with the same place", ov.visible and api._on_screen == r["picture"]["id"] and asked() == [], api._on_screen)
api._cfg["translator_lang"] = "uk"
press(), press()
wait(lambda: events("screenDone"))
check("another language: translated anew", len(asked()) == 1 and "Save" in asked()[0]["fields"]["messages"][-1]["content"])
check("the translator is open: its feed learns about it afterwards, and asks nothing itself", events("screenShot") == [] and len(events("screenDone")) == 1 and events("screenDone")[0][0]["messages"][-1]["pictures"][0]["pairs"], events("screenDone"))
api._cfg["translator_lang"] = "ru"
api._switch_space("chat")
MODE["slow"] = .5
WORDS["Save"] = "Сохранить всё"
api._laid.clear()
fresh()
n = len(conv.all_turns())
api._on_again_hotkey()
wait(lambda: pr.seen, 5)
api._on_again_hotkey()
off = not ov.visible
api._on_again_hotkey()
wait(lambda: len(asked()) == 2 and not api._busy and not api._capture_lock.locked())
check("F8 before it is ready cancels it, and the next press does not have to wait for anything", off and len(asked()) == 2 and ov.visible and len(conv.all_turns()) == n + 2 and events("notice") == [], (len(asked()), events("notice")))
MODE["slow"] = 0.0
WORDS["Save"] = "Сохранить"
MODE["error"] = 402
api._laid.clear()
press(), press()
check("the model refused: said on the screen", len(events("notice")) == 1 and len(conv.all_turns()) == n + 2)
MODE["error"] = 0
# окно с этим местом: сдвинули, поменяли размер, закрыли
at = {55: (400, 300, 1400, 1100)}
gone_win = set()
saved = wc.window_rect, wc.IS_WINDOWS, getattr(wc, "user32", None)
wc.window_rect = lambda h: at.get(h, (-1900, -1000, -200, -100))
wc.IS_WINDOWS, wc.user32 = True, __import__("types").SimpleNamespace(IsWindow=lambda h: h not in gone_win, IsIconic=lambda h: False)
flow(where=place)
at[55] = (420, 330, 1420, 1130)
check("the window moved: the place moves with it", api._again_rect() == (460, 410, 920, 550), api._again_rect())
at[55] = (420, 330, 1620, 1230)
check("the window has another size: the place stays where it is on the screen", api._again_rect() == (460, 410, 920, 550))
at[55] = (430, 330, 1630, 1230)
check("and moves with it again", api._again_rect() == (470, 410, 930, 550))
gone_win.add(55)
check("the window is closed: the same place on the screen", api._again_rect() == (470, 410, 930, 550))
wc.window_rect, wc.IS_WINDOWS = saved[:2]
if saved[2] is None:
    del wc.user32
else:
    wc.user32 = saved[2]
api._again = (2400, 100, 2700, 200), None, None
check("a part of it is beyond the screen: what is left", api._again_rect() == (2400, 100, 2560, 200))
api._again = (5000, 100, 5400, 200), None, None
check("that monitor is not connected: no place", api._again_rect() is None)
Picker.answer = Reader.where = place
asks = len(Picker.asked)
fresh()
press()
check("so F8 asks for a place once, and it is remembered", len(Picker.asked) == asks + 1 and ov.visible and api._again[0] == place and events("painter")[-1][0]["screen"]["place"] is True)
check("even after a restart", tutor.load_again() == (place, None, None) and json.loads((APP / "state.json").read_text("utf-8"))["again"] == list(place))
api._work_target = lambda: (66, None)
flow("screen", MONS[1]["rect"])
api._work_target = lambda: (55, None)
fresh()
press()
check("after the whole screen F8 means the whole screen", len(Picker.asked) == asks + 1 and ov.shown[0][1:3] == MONS[1]["rect"][:2] and ov.shown[0][0].size == (1920, 1080))
check("the button in the window does the same", api.screen_translate("again") == {"ok": True} and not ov.visible)
api._busy = True
press_busy = api.screen_translate("again")
api._busy = False
check("an answer is on its way: «подожди»", "Подожди" in press_busy["error"])
Picker.open = True
api._on_again_hotkey()
Picker.open = False
check("F8 while choosing: the same place", Picker.again == 2)
flow(where=place)
fresh()

# ---------------------------------------------------------------- переводчик открыт: вопрос задаёт окно
api.translator_open()
fresh()
api._screen_flow("region")
shot = events("screenShot")
check("the translator is open: the window asks the question itself", len(shot) == 1 and (shot[0][0]["w"], shot[0][0]["h"]) == (460, 140) and not api._busy and asked() == [])
r = api.send("Переведи на экране", [shot[0][0]["id"]])
wait(lambda: not api._busy)
time.sleep(.05)
got = events("onDrawn")[-1]
check("and gets the answer into its feed, the sheet is over the screen", r["ok"] and got[1][0]["screen"] and [x[:2] for x in got[1][0]["pairs"]] == [["Save", "Сохранить"], ["Cancel", "Отмена"]] and got[3]["out"] == 20 and len(ov.shown) == 1 and events("marksShown")[-1] == ["tr:screen", 0], got)
pic = got[1][0]["id"]
check("the same place can be shown again later: the labels, not a picture over everything", api.picture_show(pic) == {"ok": True, "seconds": 0} and len(ov.shown) == 2 and ov.shown[1][0].size == (460, 140)
      and ov.shown[1][0].getpixel((3, 3))[3] == 0 and both() == ["Save", "Cancel"])
class Big:
    """Вместо художника с большим снимком."""


gone = __import__("weakref").ref(first := Big())
real_one = next(iter(api._painters.values()))
api._keep_painter("a", first)
del first
api._keep_painter("b", real_one)
check("only one painter is held, the previous one is let go at once", list(api._painters) == ["b"] and gone() is None)
ocr.IDLE, idle = .2, ocr.IDLE
api._keep_painter(pic, real_one)
time.sleep(.5)
ocr.IDLE = idle
check("the last picture is not kept in memory for long", api._painters == {})
n = len(Reader.scale)
check("much later the snapshot is read again for that", api.picture_show(pic)["ok"] and len(Reader.scale) == n + 1 and both() == ["Save", "Cancel"])
SCREEN, clean = Image.new("RGB", SCREEN.size, (9, 9, 9)), SCREEN
r = api.picture_show(pic)
SCREEN = clean
check("the page is another now: said so, nothing is shown", "поменялась" in r.get("error", "") and not ov.visible, r)
api.picture_show(pic)

# ---------------------------------------------------------------- правка: поверх экрана тоже
ov.updates.clear()
r = api.pair_edit(pic, 1, "Отменить")
new = r["picture"]["id"]
check("she corrects a label: the picture and the sheet on the screen change at once", both() == ["Save", "Cancel"] and r["ok"] and new != pic and [x[:2] for x in r["picture"]["pairs"]] == [["Save", "Сохранить"], ["Cancel", "Отменить"]] and len(ov.updates) == 1 and r["suggest"] == {"source": "Cancel", "target": "Отменить"} and len(asked()) == 1, (r, len(ov.updates), len(asked())))
api._painters.clear()
scale = len(Reader.scale)
api._reader.where = (440, 380, 900, 520)
r2 = api.pair_edit(new, 0, "Записать\nвсё")
a, b = (T.opened(api._store.get(x)) for x in (new, r2["picture"]["id"]))
box = ImageChops.difference(a, b).getbbox()
check("much later the snapshot is simply read again, other labels do not move", r2["ok"] and len(Reader.scale) == scale + 1 and r2["picture"]["pairs"][0][1] == "Записать / всё" and box and box[3] < 460 - 380 + 5, (r2, box))
check("nothing to correct any more: said so", "error" in api.pair_edit(new, 0, "x") and "error" in api.pair_edit(r2["picture"]["id"], 9, "x") and "error" in api.pair_edit(r2["picture"]["id"], 0, "  "))

# ---------------------------------------------------------------- словарик
st = api.word_put("common", "Save", "", "кнопка")
check("a word is written down", st["word"] == {"source": "Save", "target": "", "note": "кнопка", "by": "me", "lang": "", "book": "common"} and [w["source"] for w in st["common"]["words"]] == ["Save"] and "error" in api.word_put("common", " ", "x"))
st = api.glossary_add("Лес Теней")
novel = st["active"]
api.word_put(novel, "Cancel", "Отставить")
fresh()
shot = api.add_image("data:image/png;base64," + __import__("base64").b64encode(__import__("painter_server").png(wc.grab((440, 380, 900, 520)))).decode(), "x")
api.send("", [shot["id"]])
wait(lambda: not api._busy)
got = events("onDrawn")[-1]
content = [r["fields"]["messages"] for r in pr.seen]
check("the word from the novel is put without the model, the common one goes as a rule", [x[:2] for x in got[1][0]["pairs"]][-1] == ["Cancel", "Отставить"] and "- Save: не переводить (кнопка)" in content[0][0]["content"] and "Cancel" not in content[0][1]["content"], (got[1][0]["pairs"], content[0][1]))
check("«Save» must not be translated, but was: asked again, once", len(content) == 2 and "словарик был нарушен" in content[1][1]["content"], [c[1]["content"] for c in content])
check("the window knows which novel is on", api._painter_info()["book"] == {"id": novel, "name": "Лес Теней"} and api.glossary_use("нет такой")["active"] == "" and api._painter_info()["book"] == {})
api.glossary_use(novel)
check("deleted: the novel is off", api.glossary_drop(novel)["active"] == "" and api._cfg["translator_book"] == "")

# ---------------------------------------------------------------- чего не хватает
have["on"] = False
r = api.screen_translate("region")
check("there is nothing to read with: the button offers to install it", r["fix"] == "reader" and api._painter_info()["screen"]["ready"] is False and api._painter_info()["screen"]["size"] == 68)
steps = {"fail": None}


def install(python, tell, stop, **k):
    for i in range(20):
        if stop():
            raise ocr.Stopped
        tell("Скачиваю…", i, 20)
        time.sleep(.01)
    if steps["fail"]:
        raise steps["fail"]
    have["on"] = True


ocr.install = install
started = []
api._register = lambda key, default, fn, i: (started.append(key), (types_thread(), ""))[1]


class types_thread:
    ok = True

    def stop(self):
        started.append("stop")

    def join(self, t=0):
        pass


fresh()
api.screen_setup()
api.screen_setup()
wait(lambda: api._setup is None and events("painter"))
check("downloading: the progress goes to the window, then everything is ready", have["on"] and len(events("screenSetup")) == 20 and events("painter")[-1][0]["screen"]["ready"] and events("painter")[-1][0]["screen"]["setup"] is None)
check("only now the keys for the screen are taken", started == ["screen_hotkey", "screen_again_hotkey"], started)
have["on"] = False
steps["fail"] = ocr.OcrError("Не хватает части Windows.", ocr.REDIST)
api.screen_setup()
wait(lambda: (api._setup or {}).get("state") == "error")
check("something is missing in Windows: what and where to get it", api._setup == {"state": "error", "text": "Не хватает части Windows.", "link": ocr.REDIST} and api.screen_setup_stop()["screen"]["setup"] is None)
steps["fail"] = None
api.screen_setup()
api.screen_setup_stop()
wait(lambda: api._setup is None)
check("stopped halfway: can be started again", not have["on"] and api._setup is None)
have["on"] = True
r = api._merge_settings({"screen_hotkey": "F9"})
r2 = [api._merge_settings({"screen_again_hotkey": k})[1] for k in ("F9", "Shift+F9", "Ctrl+Alt+Q")]
check("the key for the same place differs from all of them too", "отличаться" in r2[0] and "отличаться" in r2[1] and not r2[2], r2)
check("the keys must differ", "отличаться" in r[1] and "отличаться" not in api._merge_settings({"screen_hotkey": "Ctrl+Alt+T"})[1])
api._cfg |= {"api_key": "", "connection_profiles": [], "active_profile": ""}
check("no key for a model: said so", "подключение" in api.screen_translate("region")["error"])
ov.available = False
check("not Windows: said so", "только в Windows" in api.screen_translate("screen")["error"])

print("\nfails:", fails)
sys.exit(1 if fails else 0)
