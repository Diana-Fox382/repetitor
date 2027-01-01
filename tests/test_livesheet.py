"""Перевод поверх живой страницы (livesheet.py): какие надписи видны, когда под ними открылось меню, прокрутилась страница или
поменялось слово. Проверяются все три способа узнать, что сейчас под переводом. Экран нарисован, время настоящее."""
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
from PIL import Image, ImageChops, ImageDraw  # noqa: E402

import livesheet as L  # noqa: E402
import ocr  # noqa: E402
import overlay  # noqa: E402
import screentext as S  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


W, H, F = 900, 600, overlay.font(18)
RU = {"File": "Файл", "Edit": "Правка", "Export settings": "Настройки экспорта", "Save a copy": "Сохранить копию", "Opacity: 75%": "Непрозрачность: 75%", "Recent file": "Недавний файл"}


def page(scroll=0, opacity="Opacity: 75%", hover=False, menu=False, busy=True):
    """Страница программы. Возвращает (картинка, строки). busy: вокруг надписей есть рамки и значки."""
    im = Image.new("RGB", (W, H), (246, 246, 248))
    d, lines = ImageDraw.Draw(im), []

    def text(x, y, s, ink=(30, 32, 36)):
        d.text((x, y), s, fill=ink, font=F)
        lines.append(ocr.Line(tuple(int(v) + p for v, p in zip(d.textbbox((x, y), s, font=F), (-4, -4, 4, 4))), s, .99))
    y = 90 - scroll
    text(40, y, "Export settings")
    if busy:
        d.rectangle((30, y + 34, 420, y + 36), fill=(120, 120, 130))
        for i in range(5):
            d.ellipse((330 + i * 16, y + 4, 340 + i * 16, y + 14), outline=(90, 90, 200))
    d.rectangle((40, y + 70, 230, y + 112), fill=(150, 130, 240) if hover else (106, 75, 216), outline=(60, 40, 130))
    text(62, y + 80, "Save a copy", (255, 255, 255))
    text(40, y + 150, opacity)
    if busy:
        d.rectangle((40, y + 180, 260, y + 186), outline=(100, 100, 110))
        d.rectangle((40, y + 180, 150, y + 186), fill=(100, 100, 110))
    text(600, y + 60, "Recent file")
    if busy:
        d.polygon([(570, y + 60), (590, y + 70), (570, y + 80)], fill=(200, 80, 80))
    d.rectangle((0, 0, W, 40), fill=(255, 255, 255))         # строка меню не прокручивается
    text(20, 8, "File")
    text(90, 8, "Edit")
    if busy:
        d.line((0, 40, W, 40), fill=(170, 170, 180), width=2)
        for i in range(6):
            d.rectangle((150 + i * 22, 12, 164 + i * 22, 26), outline=(80, 80, 90))
    if menu:                                                  # поверх страницы открылось меню
        d.rectangle((10, 42, 300, 210), fill=(255, 255, 255), outline=(140, 140, 140))
        for i, s in enumerate(("New window", "Open recent", "Close without saving", "Print the page")):
            d.text((24, 52 + i * 38), s, fill=(20, 20, 20), font=F)
    return im, lines


def painted(img, lines, on_change=lambda p: None):
    def ask(kind, text, pic, take):
        import re
        for n, src in re.findall(r"(?m)^\[(\d+)\] (.*?)(?: \{\d+\})?$", text):
            take(f"[{n}] {RU.get(src, '=')}\n")
    return S.translate(img, lines, ask, on_change=on_change).painter


class Screen:
    """Экран, на котором лежит наш лист. way: что видно программе: clean (лист в снимки не попадает), window (картинка окна от
    Windows) или screen (снимок вместе с листом)."""

    def __init__(self, way, busy=True):
        self.way, self.now, self.sheet, self.shown, self.whose, self.gone, self.can = way, page(busy=busy)[0], None, 0, lambda x, y: 7, 0, True

    def look(self):
        if not self.can:
            return None
        if self.way == "clean":
            return self.now, True, None
        if self.way == "window":
            return self.now, True, self.whose
        both = self.now.convert("RGBA")
        if self.sheet:
            both.alpha_composite(self.sheet)
        return both.convert("RGB"), False, self.whose

    def update(self, img):
        self.sheet, self.shown = img, self.shown + 1

    def end(self):
        self.gone += 1


def live(way, busy=True, **k):
    img, lines = page(busy=busy)
    scr = Screen(way, busy)
    s = L.LiveSheet(img, scr.look, scr.update, scr.end, **k)
    s.paint(painted(img, lines), True)
    names = {b.n: b.text for b in s._painter.found}
    s.gone_now = lambda: {names[n] for n in s.hidden}
    return s, scr


ALL = set(RU)
for way in ("clean", "window", "screen"):
    s, scr = live(way)
    first = scr.shown
    check(f"{way}: nothing changed, every label is there and nothing is redrawn", s.check() and s.check() and s.gone_now() == set() and scr.shown == first and scr.sheet.getbbox(), (s.gone_now(), scr.shown))
    scr.now = page(menu=True)[0]
    scr.whose = lambda x, y: 9 if 10 <= x <= 300 and 42 <= y <= 210 else 7
    s.check()
    check(f"{way}: a menu opened: only the labels under it step aside", s.gone_now() == {"Export settings", "Save a copy"}, s.gone_now())
    seen = scr.sheet
    check(f"{way}: and the menu can be read", seen.crop((12, 44, 298, 208)).getbbox() is None and seen.crop((0, 0, 200, 40)).getbbox() is not None, seen.crop((12, 44, 298, 208)).getbbox())
    scr.now, scr.whose = page()[0], lambda x, y: 7
    s.check()
    check(f"{way}: the menu is closed: they are back", s.gone_now() == set() and ImageChops.difference(scr.sheet, s._painter.sheet).getbbox() is None, s.gone_now())
    scr.now = page(scroll=26)[0]
    s.check()
    check(f"{way}: the page was scrolled: what does not move stays", s.gone_now() == ALL - {"File", "Edit"}, s.gone_now())
    scr.now = page()[0]
    s.check()
    s.check()
    check(f"{way}: scrolled back", s.gone_now() == set(), s.gone_now())
    scr.now = page(hover=True)[0]
    s.check()
    check(f"{way}: a button under the mouse changed its colour, the label stays", "Save a copy" not in s.gone_now() or way == "screen", s.gone_now())
    if way != "screen":                                      # по окрестности этого не увидеть
        scr.now = page(opacity="Opacity: 80%")[0]
        s.check()
        check(f"{way}: one number is another: this label would lie", s.gone_now() == {"Opacity: 75%"}, s.gone_now())
        scr.now = page()[0]
        s.check()
    scr.now = Image.new("RGB", (W, H), (12, 12, 14))
    alive = s.check()
    check(f"{way}: something else is on the whole screen", not alive and s.gone_now() == ALL and scr.sheet.getbbox() is None, (alive, s.gone_now()))

# страница без рамок и значков: по окрестности не понять, и лист ведёт себя осторожно
s, scr = live("screen", busy=False)
check("an empty page around the labels: they stay until something is seen", s.check() and s.gone_now() == set(), s.gone_now())
scr.whose = lambda x, y: 0 if x > 500 else 7
s.check()
check("our own window is over some of them: hidden there, the others do not mind", s.gone_now() == {"Recent file"} and s.fits, s.gone_now())
scr.whose = lambda x, y: 5
s.check()
check("another program came to the front", s.gone_now() == ALL and not s.fits, s.fits)
scr.whose = lambda x, y: 5 if x > 480 else 7
s.check()
check("a window covers only the end of a label: it goes too", s.gone_now() == {"Recent file"}, s.gone_now())
wide = max(b.box[2] for b in s._painter.found if b.text == "Export settings")
scr.whose = lambda x, y: 5 if x > wide - 14 and 80 < y < 120 else 7
s.check()
check("even if it is only the last letters", s.gone_now() == {"Export settings"}, s.gone_now())
s, scr = live("window")
scr.whose = lambda x, y: 0
s.check()
scr.whose = lambda x, y: 7
check("our window lay there from the start and moved away: the labels appear", s.gone_now() == ALL and s.check() and s.gone_now() == set(), s.gone_now())

# пока перевод печатается
img, lines = page()
scr = Screen("clean")
tips = []
s = L.LiveSheet(img, scr.look, scr.update, scr.end, tip=lambda t: tips.append(t) or overlay_tip(t))


def overlay_tip(text):
    im = Image.new("RGBA", (120, 30), (0, 0, 0, 255))
    return im


check("nothing is translated yet: not a reason to leave", s.check() is True and scr.shown == 0)
s.tell("Читаю текст…")
check("it says what it is doing", tips == ["Читаю текст…"] and scr.sheet.getbbox() == ((W - 120) // 2, 10, (W + 120) // 2, 40), scr.sheet.getbbox())
p = painted(img, lines)
whole = dict(p.places)
p.places = {n: v for n, v in whole.items() if n < 3}
s.paint(p)
n = scr.shown
s.paint(p)
check("while it is being printed the sheet is not redrawn for every word", scr.shown == n and len(s._plates) == 2, (scr.shown, n, len(s._plates)))
scr.now = page(scroll=26)[0]
s.check()
p.places = whole
s.paint(p, True)
s.check()
check("scrolled while it was thinking: labels for the old place do not appear", s.gone_now() if hasattr(s, "gone_now") else {b.text for b in p.found if b.n in s.hidden} == ALL - {"File", "Edit"}, s.hidden)
check("the words about work are gone", tips[-1] == "Читаю текст…" and scr.sheet.crop((390, 10, 510, 38)).getbbox() is None)
p.places = {n: v for n, v in whole.items() if n != 1}
s.paint(p, True)
check("a label that is no longer translated is forgotten", 1 not in s._plates and len(s._plates) == 5)
scr.can = False
check("cannot look now: everything stays as it is", s.check() is True)
scr.can = True
scr.now = Image.new("RGB", (W + 5, H))
check("a picture of another size is not compared", s.check() is True)

# надписи появляются по одной, и новые ложатся в окрестность прежних: это не перемены на странице
img, lines = page()
scr = Screen("screen")
s = L.LiveSheet(img, scr.look, scr.update)
odd = []


def step(p):
    s.paint(p)
    scr.sheet = s.picture()
    s.check()
    odd.append(set(s.hidden))


s.paint(painted(img, lines, step), True)
s.check()
check("one label after another: the neighbours are not mistaken for a changed page", len(odd) == 6 and not any(odd) and s.hidden == set(), odd)

# мелочи, которые легко пропустить
def row(text, caret=False, long=""):
    im = Image.new("RGB", (400, 60), (246, 246, 248))
    d = ImageDraw.Draw(im)
    d.text((20, 20), text + long, fill=(90, 95, 104), font=F)
    box = d.textbbox((20, 20), text, font=F)
    if caret:
        d.rectangle((box[2] + 3, 18, box[2] + 4, 44), fill=(0, 0, 0))
    return im, [ocr.Line(tuple(int(v) + p for v, p in zip(box, (-4, -4, 4, 4))), text, .99)]


def one(text):
    im, lines = row(text)
    RU[text] = "Недавний файл"
    now = {"im": im}
    s = L.LiveSheet(im, lambda: (now["im"], True, None), lambda im: None)
    s.paint(painted(im, lines), True)
    return lambda **k: (now.update(im=row(k.pop("text", text), **k)[0]), s.check())[1]


for a, b in (("Recent file number 2", "Recent file number 3"), ("Recent file number 8", "Recent file number 9"), ("Level 1 of 10", "Level 7 of 10"), ("Mix them", "Mix then")):
    see = one(a)
    check(f"«{a}» became «{b}»: another text", see() and not see(text=b))
see = one("Recent file number 1")
check("one more digit after the end: another text too", not see(long="2"))
im, lines = row("Save")
RU["Save"] = "Сохранить изменения в проекте"
now = {"im": im}
s = L.LiveSheet(im, lambda: (now["im"], True, None), lambda i: None)
s.paint(painted(im, lines), True)
over = im.copy()
ImageDraw.Draw(over).rectangle((170, 10, 260, 50), fill=(255, 255, 255), outline=(90, 90, 90))
ImageDraw.Draw(over).text((180, 20), "Quit", fill=(0, 0, 0), font=F)
alone = s.check()
now["im"] = over
check("the translation is longer than the original, and a menu opened over that part: it goes too", alone and not s.check(), (alone, s._plates[1].drawn))
check("a blinking caret after the text is not", see(caret=True) and see())

# поток: смотрит чаще, пока человек что-то делает, и уходит, когда смотреть больше не на что
L.ACTIVE, L.CALM, L.ALONE = .06, .4, .5
touch = {"n": 0}
s, scr = live("clean", idle=lambda: touch["n"])
looks = []
real = scr.look
s.look = lambda: looks.append(time.monotonic()) or real()
s.start()
time.sleep(1.0)
calm = len(looks)
end = time.monotonic() + 1.0
looks.clear()
while time.monotonic() < end:
    touch["n"] += 1
    time.sleep(.01)
check("nobody touches anything: looks rarely; at work: often", 1 <= calm <= 4 and 8 <= len(looks) <= 18, (calm, len(looks)))
scr.now = Image.new("RGB", (W, H), (0, 0, 0))
end = time.monotonic() + 3
while not scr.gone and time.monotonic() < end:
    touch["n"] += 1
    time.sleep(.01)
n = len(looks)
time.sleep(.3)
check("no label has a place any more: the sheet is over, once", scr.gone == 1 and len(looks) == n)
shown = scr.shown
s.tell("x")
s.paint(s._painter, True)
check("and draws nothing over what comes next", scr.shown == shown)
s, scr = live("clean", idle=lambda: 0)
s.start()
s.stop()
time.sleep(.2)
scr.now = Image.new("RGB", (W, H), (0, 0, 0))
time.sleep(.9)
check("stopped: does not watch and does not tell", scr.gone == 0)
s, scr = live("clean", idle=lambda: 0)
s.look = lambda: 1 / 0
s.start()
time.sleep(.6)
n = scr.shown
s.paint(s._painter, True)
check("looking failed: the sheet simply stays and can still be painted on", scr.gone == 0 and scr.sheet.getbbox() and scr.shown == n + 1)
import gc  # noqa: E402
import weakref  # noqa: E402

gc.collect()
gc.disable()
for started in (True, False):
    s, scr = live("clean", idle=lambda: 0)
    s.around_itself = lambda: s                      # как в программе: лист и его функции держат друг друга
    big = weakref.ref(s._painter)
    if started:
        s.start()
    s.stop()
    time.sleep(.3)
    check(f"{'stopped' if started else 'never shown'}: big pictures are let go at once, nobody waits for the garbage collector", big() is None and s.base is None)
    s.tell("x")
    s.paint(painted(*page()), True)
    check("and late words about it change nothing", s._painter is None and s.check() in (True, False))
gc.enable()

img, lines = page()
s, scr = live("clean")
big = Image.new("RGB", (2560, 1600), (246, 246, 248))
big_lines = []
for i in range(3):
    for j in range(2):
        big.paste(img, (i * 850, j * 700))
        big_lines += [ocr.Line((x.box[0] + i * 850, x.box[1] + j * 700, x.box[2] + i * 850, x.box[3] + j * 700), x.text, .99) for x in lines]
s = L.LiveSheet(big, lambda: (big if n % 2 else other, True, None), lambda im: None)
s.paint(painted(big, big_lines), True)
other = big.copy()
other.putpixel((5, 1599), (0, 0, 0))
t = time.perf_counter()
for n in range(6):
    s.check()
spent = (time.perf_counter() - t) / 6
check("one look at a whole big screen is quick", spent < .12, f"{spent * 1000:.0f} ms")

print("\nfails:", fails)
sys.exit(1 if fails else 0)
