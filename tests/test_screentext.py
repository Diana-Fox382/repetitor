"""Экранный перевод (screentext.py): строки собираются в надписи и абзацы, модель получает их словами, перевод встаёт на те же
места тем же цветом и размером, словарик соблюдается. Чтение и модель подделаны, рисование настоящее."""
import sys
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import numpy as np  # noqa: E402
from PIL import Image, ImageChops, ImageDraw  # noqa: E402

import core  # noqa: E402
import glossary  # noqa: E402
import ocr  # noqa: E402
import overlay  # noqa: E402
import screentext as S  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


class Page:
    """Экран, на котором известно, где какая строка: как будто его прочитал ocr.py."""

    def __init__(self, size=(900, 600), paper=(40, 42, 54)):
        self.im, self.lines = Image.new("RGB", size, paper), []
        self.d = ImageDraw.Draw(self.im)

    def text(self, x, y, text, size=18, ink=(235, 235, 240), bold=False, said=None, anchor=None):
        f = overlay.font(size, bold)
        if anchor == "mid":
            x -= f.getlength(text) / 2
        self.d.text((x, y), text, fill=ink, font=f)
        l, t, r, b = self.d.textbbox((x, y), text, font=f)
        pad = max(2, round(size * .22))
        self.lines.append(ocr.Line((max(0, int(l) - pad), max(0, int(t) - pad), int(r) + pad, int(b) + pad), text if said is None else said, .99))
        return self

    def blocks(self):
        return S.blocks(self.im, self.lines)

    def texts(self):
        return [b.text for b in self.blocks()]


near = lambda a, b, d: all(abs(x - y) <= d for x, y in zip(a, b))
# ---------------------------------------------------------------- как выглядит строка
p = Page().text(30, 30, "Save changes", 18).text(30, 90, "Export", 30, (255, 200, 40), True)
p.d.rounded_rectangle((600, 200, 760, 244), 12, fill=(20, 115, 230))
p.text(680, 211, "Upload", 18, (255, 255, 255), True, anchor="mid")
a, b, c = [k for x in p.blocks() for k in x.looks]
check("colour, size and weight of the letters", near(a.ink, (235, 235, 240), 12) and near(a.paper, (40, 42, 54), 2) and abs(a.size - 18) < 2.5 and not a.bold and abs(b.size - 30) < 4 and b.bold and near(b.ink, (255, 200, 40), 12), (a, b))
check("the paper of a button is the button", near(c.paper, (20, 115, 230), 3) and c.flat and c.bold and c.core[0] > 600 and c.core[2] < 760, c)
# кусочек настоящего экрана Windows без увеличения: у букв цветные каёмки (ClearType)
real = Image.open(Path(__file__).with_name("windows_text.png")).convert("RGB")
TRUE = [((5, 26, 76, 48), "Save a copy", (32, 33, 36), 0), ((232, 27, 348, 46), "Recent file number 7", (95, 99, 104), 0), ((455, 27, 557, 47), "Background layer", (232, 234, 237), 0),
        ((6, 54, 79, 76), "Save a copy", (32, 33, 36), 1), ((232, 55, 356, 74), "Recent file number 7", (95, 99, 104), 1), ((455, 54, 561, 75), "Background layer", (232, 234, 237), 1),
        ((7, 84, 133, 103), "Recent file number 7", (32, 33, 36), 0), ((232, 85, 340, 105), "Background layer", (95, 99, 104), 0), ((455, 83, 541, 106), "Opacity: 75%", (232, 234, 237), 0),
        ((8, 114, 142, 133), "Recent file number 7", (32, 33, 36), 1), ((232, 113, 346, 134), "Background layer", (95, 99, 104), 1), ((456, 112, 545, 134), "Opacity: 75%", (232, 234, 237), 1)]
rp = np.asarray(real, np.float32)
seen = [S.look_of(rp, ocr.Line(box, text, .99)) for box, text, *_ in TRUE]
check("letters with coloured fringes: the real colour, not a coloured one", all(near(k.ink, ink, 12) for k, (*_, ink, _) in zip(seen, TRUE)), [(k.ink, ink) for k, (*_, ink, _) in zip(seen, TRUE)])
light, thick = [k.heavy for k, t in zip(seen, TRUE) if not t[3]], [k.heavy for k, t in zip(seen, TRUE) if t[3]]
check("and the real weight: fringes make thin letters look bold", max(light) < .45 and min(thick) > .5 and sum(thick) / 6 > .75, (light, thick))
noisy = Page(paper=(0, 0, 0))
noisy.im.paste(Image.effect_noise((900, 600), 70).convert("RGB").point(lambda v: v // 2 + 30))
noisy.d = ImageDraw.Draw(noisy.im)
noisy.text(60, 200, "Sale ends today", 34, (255, 255, 255), True)
check("letters over a picture: the background is known to be uneven", not noisy.blocks()[0].looks[0].flat and near(noisy.blocks()[0].looks[0].ink, (255, 255, 255), 25), noisy.blocks()[0].looks[0])

# ---------------------------------------------------------------- строки -> куски
p = Page().text(30, 30, "Your unsaved changes will be lost if you").text(30, 54, "close this window without saving them").text(30, 78, "first.")
check("a paragraph is one piece", p.texts() == ["Your unsaved changes will be lost if you / close this window without saving them / first."], p.texts())
p = Page()
for i, t in enumerate(("New file", "Open", "Open recent", "Save as")):
    p.text(30, 30 + i * 34, t)
check("menu items are separate", p.texts() == ["New file", "Open", "Open recent", "Save as"], p.texts())
p = Page().text(30, 30, "Settings", 30, bold=True).text(30, 70, "Choose how the program looks and").text(30, 94, "behaves on this computer.")
check("a title does not stick to the text under it", p.texts() == ["Settings", "Choose how the program looks and / behaves on this computer."], p.texts())
p = Page().text(30, 30, "• Draw a circle with the ellipse tool and").text(46, 54, "hold Shift").text(30, 80, "• Fill it")
check("a list: every item with its continuation", p.texts() == ["• Draw a circle with the ellipse tool and / hold Shift", "• Fill it"], p.texts())
p = Page().text(300, 30, "I never thought", anchor="mid").text(300, 54, "you would", anchor="mid").text(300, 78, "come back", anchor="mid")
check("centred speech is one piece", p.texts() == ["I never thought / you would / come back"], p.texts())
p = Page().text(30, 30, "First column text that is long").text(480, 30, "Second column text also long").text(30, 54, "and goes on here.").text(480, 54, "and continues below.")
check("columns do not mix", p.texts() == ["First column text that is long / and goes on here.", "Second column text also long / and continues below."], p.texts())
p = Page().text(30, 30, "Save and")
l, t, r, b_ = p.lines[0].box
p.text(r + 1, 30, "close")
check("one line cut in two by the reader is glued back", p.texts() == ["Save and close"], p.texts())

# ---------------------------------------------------------------- что нужно переводить
yes = ["Save", "Export As…", "名前", "Ok", "Page 3 of 10", "Größe ändern"]
no = ["100%", "1920 × 1080 px", "12:45", "https://example.com/a", "me@mail.com", "C:\\Users\\Diana", "file.psd", "", "—", "Уже по-русски", "3.5 GB"]
check("numbers, addresses and what is already in Russian stay at home", all(S.wanted(x, "ru") for x in yes) and not any(S.wanted(x, "ru") for x in no), ([x for x in yes if not S.wanted(x, "ru")], [x for x in no if S.wanted(x, "ru")]))
check("translating into English, Russian words are wanted", S.wanted("Сохранить", "en") and S.wanted("Сохранить", "uk"))

# ---------------------------------------------------------------- вопрос и ответ
found = [S.Block([ocr.Line((0, 0, 9, 9), f"Label number {i} with some words in it", 1.0)], [], i) for i in range(1, 201)]
groups = S.parts(found)
check("a big screen goes in several requests of the same size, nothing is lost", len(groups) == 4 and [b.n for g in groups for b in g] == list(range(1, 201)) and max(map(len, groups)) - min(map(len, groups)) < 12, list(map(len, groups)))
check("a small one goes at once", len(S.parts(found[:5])) == 1)
q = S.question(found[:2], "Photoshop", {1: 12, 2: 500})
check("numbers, the window and how many letters fit", q == "Окно: Photoshop\n\n[1] Label number 1 with some words in it {12}\n[2] Label number 2 with some words in it", q)
an = S.Answers()
got = [x for piece in ("[1] Сохра", "нить\n[2] Отме", "на {12}\nболтовня\n [3]=\n[*] Kaede = Каэдэ | она\n[4] Готово") for x in an.feed(piece)] + an.feed("", True)
check("the answer is read while it is being typed", got == [(1, "Сохранить"), (2, "Отмена"), (3, "="), (4, "Готово")] and an.words == [("Kaede", "Каэдэ", "она", glossary.FOUND)], (got, an.words))
check("«=» or the same words: nothing to draw", S.keeps("=", "Save") and S.keeps("photoshop", "Photoshop") and S.keeps("", "x") and not S.keeps("Сохранить", "Save"))
check("lines of the translation are shared between the lines of the original", S.share([10], [5, 5, 5]) == [3] and S.share([8, 60], [8, 30, 28]) == [1, 2] and S.share([5, 5, 5], [5, 5, 5]) == [1, 1, 1])

# ---------------------------------------------------------------- рисование
def changed(im, was):
    return ImageChops.difference(im, was).convert("L").point(lambda v: 255 if v > 12 else 0).getbbox()


p = Page().text(60, 100, "Save changes").text(60, 300, "Cancel")
bl = p.blocks()
pt = S.Painter(p.im, bl)
pt.put(bl[0], "Сохранить изменения")
out = pt.result()
box = changed(out, p.im)
check("the translation starts at the same place, the neighbour is not touched", abs(box[0] - 60) <= 3 and 92 < box[1] < 106 and box[3] < 130 and changed(out.crop((0, 200, 900, 600)), p.im.crop((0, 200, 900, 600))) is None, box)
check("nothing is left of the original under it", near(out.getpixel((box[0] + 1, box[3] - 1)), (40, 42, 54), 6) and pt.sheet.getpixel((880, 580))[3] == 0)
pt.put(bl[1], "Отменить")
redo = S.Painter(p.im, p.blocks())
redo.again({1: "Не то"})
redo.again({1: "Сохранить изменения", 2: "Отменить"})
check("drawn again from the beginning: exactly the same picture", ImageChops.difference(redo.result(), pt.result()).getbbox() is None)
redo.again({2: "Отменить"})
check("a piece without a translation shows the original again", ImageChops.difference(redo.result().crop((0, 0, 900, 200)), p.im.crop((0, 0, 900, 200))).getbbox() is None)
p = Page()
p.d.rounded_rectangle((400, 200, 520, 240), 10, fill=(20, 115, 230))
p.text(460, 209, "Save", 18, (255, 255, 255), anchor="mid")
bl = p.blocks()
pt = S.Painter(p.im, bl)
room = pt.rooms(bl)[1]
pt.put(bl[0], "Сохранить всё в облако")
box = changed(pt.result(), p.im)
check("a long label stays inside its button", box[0] >= 402 and box[2] <= 518 and box[1] >= 200 and box[3] <= 240 and 8 <= room <= 16, (box, room))
pt = S.Painter(p.im, bl)
pt.put(bl[0], "Вход")
box = changed(pt.result(), p.im)
check("a short one is centred in it", abs((box[0] + box[2]) / 2 - 460) <= 3, box)
p = Page().text(30, 30, "Your unsaved changes will be lost if you").text(30, 54, "close this window without saving them").text(30, 78, "first.").text(30, 140, "Next")
bl = p.blocks()
pt = S.Painter(p.im, bl)
pt.put(bl[0], "Если закрыть это окно и ничего не сохранить, все несохранённые изменения пропадут навсегда, и вернуть их не получится.")
box = changed(pt.result(), p.im)
check("a paragraph is laid out anew and does not reach the next one", box[0] >= 28 and box[3] < 138 and box[2] < 520, box)
pt = S.Painter(noisy.im, noisy.blocks())
pt.put(pt.found[0], "Скидки до вечера")
hole = pt.result().crop((60, 200, 330, 245))
check("over a picture the old letters are gone and the picture goes on", max(hole.convert("L").histogram()[250:]) < 2000 and pt.sheet.getpixel((10, 10))[3] == 0)
pt = S.Painter(Page().im, [])
check("signs that the font does not have do not become squares", pt._printable("Готово \ue5aa!") == "Готово !" and pt._printable("\u2605 Избранное").endswith("Избранное"), pt._printable("Готово \ue5aa!"))

# ---------------------------------------------------------------- весь снимок
W = glossary.Word


class Model:
    """Отвечает по списку и помнит, о чём спрашивали."""

    def __init__(self, answers, after=None, add="", slow=0.0):
        self.answers, self.after, self.add, self.slow, self.asked, self.lock = answers, after or {}, add, slow, [], threading.Lock()

    def __call__(self, kind, text, pic, take):
        with self.lock:
            self.asked.append((kind, text, pic))
        time.sleep(self.slow)
        know = self.after if S.AGAIN in text else self.answers
        for line in text.split("\n"):
            if line.startswith("[") and "]" in line:
                n, src = line[1:].split("] ", 1) if "] " in line else (line[1:-1], "")
                src = src.split(" {")[0]
                if isinstance(know.get(src), Exception):
                    raise know[src]
                if src in know:
                    for piece in (f"[{n}] ", know[src], "\n"):
                        take(piece)
        take(self.add)


p = Page().text(30, 30, "Save").text(30, 90, "100%").text(30, 150, "Cancel").text(30, 210, "Уже по-русски").text(30, 270, "Photoshop").text(30, 330, "Lost")
seen = []
m = Model({"Save": "Сохранить", "Cancel": "Отмена", "Photoshop": "="})
r = S.translate(p.im, p.lines, m, "ru", "Окошко", ["покороче"], lambda pt: seen.append(1))
check("only words that need it go to the model, with the wishes", len(m.asked) == 1 and "100%" not in m.asked[0][1] and "русски" not in m.asked[0][1] and m.asked[0][1].startswith("Окно: Окошко") and m.asked[0][1].endswith("Пожелания к переводу:\n- покороче") and m.asked[0][2] is None, m.asked)
check("the result: what was and what became, with the numbers", [x[:2] for x in r.pairs] == [("Save", "Сохранить"), ("Cancel", "Отмена")] and r.pairs[0][2] == 1 and r.lost == 1 and r.error is None and len(seen) == 2, (r.pairs, r.lost, seen))
words = [W("Cancel", "Отменить"), W("Unity", "", "программа"), W("Milk", "Молочко", "кошка, она")]
p = Page().text(30, 30, "CANCEL").text(30, 90, "Open Unity now").text(30, 150, "Milk is here").text(30, 210, "Close")
m = Model({"Open Unity now": "Открой Единство", "Milk is here": "Молоко здесь", "Close": "Закрыть"}, {"Open Unity now": "Открой Unity", "Milk is here": "Молочко здесь"}, "[*] Kaede = Каэдэ | она\n[*] Kaede = Каэдэ | она\n")
r = S.translate(p.im, p.lines, m, "ru", words=words)
check("a word from the dictionary is put without asking, in the same case", r.pairs[0][:2] == ("CANCEL", "ОТМЕНИТЬ") and all("CANCEL" not in a[1] for a in m.asked), r.pairs)
check("the model forgot about the dictionary: only those lines are asked again, with the rules", len(m.asked) == 2 and "Close" not in m.asked[1][1] and m.asked[1][1].endswith("- Unity: не переводить (программа)\n- Milk → Молочко (кошка, она)"), m.asked)
check("and drawn right", [x[1] for x in r.pairs] == ["ОТМЕНИТЬ", "Открой Unity", "Молочко здесь", "Закрыть"] and r.words == [("Kaede", "Каэдэ", "она", glossary.FOUND)], (r.pairs, r.words))
m = Model({"Open Unity now": "Открой Единство", "Milk is here": "Молоко здесь", "Close": "Закрыть"}, {"Milk is here": "="})
r = S.translate(p.im, p.lines, m, "ru", words=words)
check("it insists: the first translation stays, nobody is asked a third time", len(m.asked) == 2 and [x[1] for x in r.pairs][1:3] == ["Открой Единство", "Молоко здесь"], r.pairs)
m = Model({})
r = S.translate(p.im, [p.lines[0]], m, "ru", words=words)
check("everything is known from the dictionary: the model is not needed at all", m.asked == [] and r.pairs[0][1] == "ОТМЕНИТЬ")
again = Page().text(30, 30, "Mass").text(30, 90, "Rigidbody").text(30, 150, "Use Gravity")
m = Model({"Use Gravity": "Гравитация"})
r = S.translate(again.im, again.lines, m, "ru", before={"Mass": "Масса", "Rigidbody": "="})
check("what was translated here before is not asked again, and what stays as it is, too", len(m.asked) == 1 and "Use Gravity" in m.asked[0][1] and "Mass" not in m.asked[0][1] and "Rigidbody" not in m.asked[0][1]
      and [x[:2] for x in r.pairs] == [("Mass", "Масса"), ("Use Gravity", "Гравитация")] and r.same == ["Rigidbody"] and r.lost == 0, (m.asked, r.pairs, r.same))
odd = Page().text(30, 30, "one two three", said="").text(30, 90, "four five six", said="").text(30, 150, "seven eight nine", said="").text(30, 210, "Save")
m = Model({"Save": "Сохранить"}, add="")
real = m.__call__


def reads(kind, text, pic, take):
    if kind == "unread":
        m.asked.append((kind, text, pic))
        take("[2] Раз два три\n[3] =\n[4] Семь восемь девять")
    else:
        real(kind, text, pic, take)


r = S.translate(odd.im, odd.lines, reads, "ru")
pic = next(a for a in m.asked if a[0] == "unread")[2]
check("lines that could not be read go as a small picture with numbers, not the whole screen", pic is not None and pic.width < 700 and pic.height < 260 and sorted(x[1] for x in r.pairs) == ["Раз два три", "Семь восемь девять", "Сохранить"], (pic and pic.size, r.pairs))
check("lonely marks are not a reason for that", S.unread([ocr.Line((0, 0, 20, 20), "", .1), ocr.Line((0, 40, 300, 60), "Save", .9)]) == [])
many = Page((900, 3700))
for i in range(90):
    many.text(30, 20 + i * 40, f"Item {i} of the very long list of settings")
m = Model({f"Item {i} of the very long list of settings": f"Пункт {i}" for i in range(90)}, slow=.15)
t = time.monotonic()
r = S.translate(many.im, many.lines, m, "ru")
check("a big screen: requests go at the same time", len(m.asked) >= 3 and len(r.pairs) == 90 and time.monotonic() - t < 12, (len(m.asked), len(r.pairs)))
m = Model({f"Item {i} of the very long list of settings": core.ApiError("перегружен") if i == 0 else f"Пункт {i}" for i in range(90)})
r = S.translate(many.im, many.lines, m, "ru")
check("one of the requests failed: the rest is kept, and it is said", str(r.error) == "перегружен" and 20 < len(r.pairs) < 90 and r.lost == 90 - len(r.pairs), (r.error, len(r.pairs), r.lost))
try:
    S.translate(p.im, p.lines[1:2], Model({"Open Unity now": core.ApiError("нет денег")}), "ru")
    check("everything failed: an error", False)
except core.ApiError as e:
    check("everything failed: an error", str(e) == "нет денег")
stop = threading.Event()
m = Model({"Save": "Сохранить"})
stop.set()
r = S.translate(p.im, p.lines, m, "ru", stop=stop.is_set)
check("stopped: nothing more is drawn", r.pairs == [])

print("\nfails:", fails)
sys.exit(1 if fails else 0)
