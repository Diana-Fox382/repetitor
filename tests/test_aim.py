"""Точность пометок (aim.py): лист с мишенями и правило, по которому модель называет места, пересчёт пометок, второй взгляд."""
import random
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aim  # noqa: E402
import core  # noqa: E402
import overlay  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def near(a, b, eps=1.0):
    return all(abs(x - y) <= eps for x, y in zip(a, b)) and len(a) == len(b)


# ------------------------------------------------------------------ лист с мишенями
rnd = random.Random(5)
page, where = aim.sheet(rnd)
check("sheet: nine targets far from the edges", page.size == aim.SHEET and len(where) == 9
      and all(40 <= x <= aim.SHEET[0] - 40 and 30 <= y <= aim.SHEET[1] - 30 for x, y in where.values()))
check("sheet: a red cross is really there", all(page.getpixel((int(x), int(y)))[0] > 200 and page.getpixel((int(x), int(y)))[1] < 90 for x, y in where.values()))
check("sheet: a new one every time", aim.sheet()[1] != aim.sheet()[1])
w, h = aim.SHEET
tight = aim.squeeze768(w, h)


def model(kx=1.0, ky=1.0, noise=1.5, bx=0, by=0, lost=(), seed=1):
    r = random.Random(seed)
    return {n: (x * kx + bx + r.gauss(0, noise * kx), y * ky + by + r.gauss(0, noise * ky)) for n, (x, y) in where.items() if n not in lost}


a = aim.judge(where, model(), now=100)
check("a precise model", a.rule == "exact" and a.error < 4 and a.at == 100, str(a))
a = aim.judge(where, model(tight, tight))
check("the server squeezes to 768", a.rule == "short768" and a.error < 5, str(a))
check("squeeze rule for any window", near(a.factor(1382, 831), (831 / 768,) * 2, .001) and a.factor(1000, 700) == (1.0, 1.0)
      and near(a.factor(4096, 1024), (2, 2), .001))
check("next snapshots are sent small enough", a.bounds(1568, 1_150_000) == (1568, 1_150_000, 768))
a = aim.judge(where, model(.7, .7))
check("the server leaves fewer pixels", a.rule == "area" and near(a.factor(w, h), (1 / .7,) * 2, .02) and a.bounds(1568, 1_150_000)[1] < w * h * .5, str(a))
a = aim.judge(where, model(1000 / w, 1000 / h))
check("answers from 0 to 1000", a.rule == "thousand" and near(a.factor(2000, 500), (2, .5), .001), str(a))
a = aim.judge(where, model(1 / w, 1 / h))
check("answers from 0 to 1", a.rule == "unit" and a.factor(800, 600) == (800.0, 600.0), str(a))
a = aim.judge(where, model(1.3, 1.1))
check("some other scale", a.rule == "linear" and near(a.factor(5, 5), (1 / 1.3, 1 / 1.1), .02), str(a))
a = aim.judge(where, model(noise=90))
check("a guessing model is not corrected", a.rule == "loose" and a.factor(9, 9) == (1.0, 1.0) and a.error > 40, str(a))
a = aim.judge(where, model(noise=22))
check("a rough model keeps its error", a.rule == "exact" and 8 < a.error < 45, str(a))
bad = model(tight, tight)
bad["A"], bad["K"] = (5, 700), (1300, 3)
check("two wild answers do not spoil the rule", aim.judge(where, bad).rule == "short768")
check("too few answers say nothing", aim.judge(where, model(lost="ABCD")) is None and aim.judge(where, {}) is None)

page2, where2 = aim.sheet(random.Random(9), aim.SHEET2)


def model2(kx=1.0, ky=1.0, noise=1.5):
    r = random.Random(3)
    return {n: (x * kx + r.gauss(0, noise), y * ky + r.gauss(0, noise)) for n, (x, y) in where2.items()}


t2 = aim.squeeze768(*aim.SHEET2)
check("second sheet has another shape", page2.size == aim.SHEET2 and abs(t2 - tight) > .1)
check("a true rule holds on it", aim.confirm(aim.Aim("short768", error=2, at=7), where2, model2(t2, t2)).rule == "short768")
check("a chance rule does not", aim.confirm(aim.Aim("short768", error=2, at=7), where2, model2()).rule == "exact"
      and aim.confirm(aim.Aim("linear", kx=1.4, ky=1.2, error=2, at=7), where2, model2(noise=120)).rule == "loose")
check("no second answer, no rule", aim.confirm(aim.Aim("short768"), where2, {}) is None)

said = "\n".join(f'<circle id="{n}" cx="{x:.0f}" cy="{y:.0f}" r="14"/>' for n, (x, y) in where.items())
check("answer as svg", near([v for p in sorted(aim.read_sheet(said).items()) for v in p[1]], [v for p in sorted(where.items()) for v in p[1]]))
check("answer with other attribute order", aim.read_sheet("```overlay 1\n<circle cx='12.5' r='3' cy='40' id='b' fill='none'/>\n```") == {"B": (12.5, 40.0)})
check("answer in words", aim.read_sheet("A: 120, 340\n**B** (10; 20)\nC 5 6") == {"A": (120, 340), "B": (10, 20), "C": (5, 6)})
check("no answer", aim.read_sheet("Не вижу картинку") == {})

cfg = {"base_url": "https://x.ru/v1/", "model": "gpt-4o"}
book = aim.remember(None, cfg, aim.Aim("short768", error=2, at=1000))
check("remembered for this address and model", aim.load(book, cfg, 2000).rule == "short768" and aim.load(book, cfg | {"model": "other"}, 2000) is None
      and aim.load(book, cfg, 1000 + 99 * 86400) is None)
check("broken records are ignored", aim.load({aim.model_key(cfg): {"rule": 1}}, cfg) is None and aim.load("?", cfg) is None)
check("phrases for the connection check", all(aim.Aim(r, error=3).said for r in ("exact", "short768", "area", "thousand", "loose"))
      and "—" not in "".join(aim.Aim(r, error=3).said for r in ("exact", "short768", "area", "thousand", "loose")))

# ------------------------------------------------------------------ снимок нужного размера
im = Image.new("RGB", (2560, 1528))
check("snapshot: usual size", core.fit_image(im, 1568, 1_150_000).size == (1388, 828), str(core.fit_image(im, 1568, 1_150_000).size))
check("snapshot: short side for squeezing servers", core.fit_image(im, 1568, 1_150_000, 768).size == (1286, 768), str(core.fit_image(im, 1568, 1_150_000, 768).size))
store = core.ImageStore(Path("/tmp"), 1568, 1_150_000)

# ------------------------------------------------------------------ пересчёт пометок
rec = core.ImageRec("a", "tmp/a.png", "", "image/png", 1388, 828, "окно")
k = 828 / 768
MARKS = '''<g data-n="1"><circle cx="100" cy="200" r="20" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<path d="M10 20 l5 5 H40 v-6 C1 2 3 4 5 6 A 10 20 30 0 1 50 60 Z" fill="#f00"/><polyline points="1,2 3,4"/><text x="120" y="190" font-size="26">вот &amp; тут</text></g>'''
text = f"Смотри.\n```overlay 1 crop=100,50,300,200\n{MARKS}\n```\nВсё."
new = aim.correct(text, [rec], aim.Aim("short768"))
root = ET.fromstring("<svg>" + aim.FENCE.search(new)[3] + "</svg>")
c = root[0][0]
check("circle moved and grew", near([float(c.get(x)) for x in ("cx", "cy", "r")], [100 * k, 200 * k, 20 * k], .02), new)
check("crop moved too", re.search(r"crop=([\d.,]+)", new)[1].split(",")[0].startswith("107.8"), new)
check("text kept", root[0][3].text == "вот & тут" and new.startswith("Смотри.") and new.endswith("Всё."))
check("path with arcs and relative parts", aim._path("M10 20 l5 5 H40 v-6 A 10 20 30 0 1 50 60 Z", 2, 3) == "M 20 60 l 10 15 H 80 v -18 A 20 60 30 0 1 100 180 Z",
      aim._path("M10 20 l5 5 H40 v-6 A 10 20 30 0 1 50 60 Z", 2, 3))
check("path shift touches absolute parts only", aim._path("m10 20 5 5 L 7 8 l 1 1", 1, 1, 100, 10) == "m 110 30 5 5 L 107 18 l 1 1", aim._path("m10 20 5 5 L 7 8 l 1 1", 1, 1, 100, 10))
check("nothing to correct", aim.correct(text, [rec], aim.Aim()) == text and aim.correct(text, [rec], None) == text and aim.correct(text, [], aim.Aim("short768")) == text)
tall = core.ImageRec("b", "tmp/b.png", "", "image/png", 500, 2000, "окно")
two = aim.correct("```overlay 2\n<circle cx='500' cy='500' r='10'/>\n```", [rec, tall], aim.Aim("thousand"))
check("the second picture has its own size", 'cx="250"' in two and 'cy="1000"' in two, two)
mixed = "```overlay 2\n<circle cx='450' cy='1500' r='10'/>\n```"
check("a place beyond 1000 means the model spoke in pixels this time", aim.correct(mixed, [rec, tall], aim.Aim("thousand")) == mixed)
turned = aim.rescale('<rect x="1" y="2" width="3" height="4" transform="rotate(5)"/>', 2, 2)
check("own transforms are kept whole", turned.startswith('<g transform="scale(2 2)">') and "rotate(5)" in turned)
check("broken svg does not break the answer", "scale(" in aim.rescale("<circle cx=1>", 2, 2))

# ------------------------------------------------------------------ второй взгляд
BODY = '''<g data-n="1" data-what="кнопка «Слои» справа"><rect x="600" y="300" width="60" height="24" fill="none" stroke="#f00" stroke-width="3"/><circle cx="590" cy="290" r="16" fill="#f00"/><text x="590" y="296">1</text></g>
<g data-n="2"><circle cx="200" cy="500" r="18" fill="none" stroke="#f00" stroke-width="3"/><path d="M230 470 L 260 440" stroke="#f00"/></g>
<g data-n="3" data-what="точка на контуре"><line x1="700" y1="700" x2="760" y2="640" stroke="#f00"/><path d="M760 640 l-12 4 l8 8 z" fill="#f00"/></g>
<circle cx="5" cy="5" r="3"/><g data-n="4"><circle cx="50" cy="50" r="9" fill="none" stroke="#f00"/></g>'''
LIST = "1. Открой панель.\n2. Нажми **значок замка** слева.\nВот так."
found = aim.spots(BODY, LIST)
check("spots: described ones, an arrow by its tip, an empty place is skipped", [(s.n, s.what, s.shape) for s in found] == [(1, "кнопка «Слои» справа", 0), (2, "точка на контуре", None)], str(found))
check("spots: nothing described, the list of steps helps", [s.what for s in aim.spots(re.sub(r' data-what="[^"]*"', "", BODY), LIST)] == ["Открой панель.", "Нажми значок замка слева."])
BODY = BODY.replace('data-n="2"', 'data-n="2" data-what="значок замка"')
found = aim.spots(BODY)
check("spots: where the model put them", near(found[0].box, (600, 300, 660, 324)) and near(found[1].box, (182, 482, 218, 518), 1.2) and near(found[2].box, (748, 640, 760, 652)), str([s.box for s in found]))
check("worth: small ones only for a precise model", [s.n for s in aim.worth(found, aim.Aim(error=2), "auto")] == [1, 2, 3]
      and aim.worth([aim.Spot(1, "x", (0, 0, 300, 200), 0, 0)], aim.Aim(error=2), "auto") == []
      and len(aim.worth([aim.Spot(1, "x", (0, 0, 300, 200), 0, 0)], aim.Aim(error=30), "auto")) == 1
      and len(aim.worth([aim.Spot(1, "x", (0, 0, 300, 200), 0, 0)], aim.Aim(error=2), "always")) == 1 and aim.worth(found, None, "off") == [])

# снимок 2560x1600, модель видела вдвое меньше; настоящие предметы стоят чуть в стороне от пометок
big = Image.new("RGB", (2560, 1600), (90, 90, 96))
d = ImageDraw.Draw(big)
truth = {1: (1290, 640, 1370, 676), 2: (330, 1040, 364, 1074), 3: (1540, 1262, 1552, 1274)}
for n, b in truth.items():
    d.rectangle((b[0], b[1], b[2] - 1, b[3] - 1), fill=(255, 0, 255))
lens, cells = aim.montage(big, (1280, 800), found, 5)
check("montage: a cell for every spot, enlarged, not huge", [c.n for c in cells] == [1, 2, 3] and all(c.zoom > 1.2 for c in cells) and lens.width <= 1260 and lens.height <= 960, f"{lens.size} {cells}")


def eye(page, cells, f=1.0):
    """Модель, которая правильно видит розовое на каждом кусочке."""
    lines = []
    for c in cells:
        px = [(x, y) for y in range(c.y, c.y + c.h) for x in range(c.x, c.x + c.w) if page.getpixel((x, y))[0] > 200 and page.getpixel((x, y))[1] < 60]
        lines.append(f"{c.n}: " + (f"{min(p[0] for p in px)*f:.0f} {min(p[1] for p in px)*f:.0f} {(max(p[0] for p in px)+1)*f:.0f} {(max(p[1] for p in px)+1)*f:.0f}" if px else "нет"))
    return "\n".join(lines)


seen = aim.read_look(eye(lens, cells), cells, (1, 1), 2.0)
check("second look finds the real places", all(near(seen[n], [v / 2 for v in truth[n]], 1.0) for n in truth), str(seen))
seen2 = aim.read_look(eye(lens, cells, .8), cells, (1.25, 1.25), 2.0)
check("second look of a squeezing model", all(near(seen2[n], [v / 2 for v in truth[n]], 1.5) for n in truth), str(seen2))
body, moved = aim.settle(BODY, found, seen)
g = ET.fromstring(f"<svg>{body}</svg>")
r = g[0][0]
cx, cy = float(r.get("x")) + float(r.get("width")) / 2, float(r.get("y")) + float(r.get("height")) / 2
check("the frame stands around the button", near((cx, cy), (665, 329), 1) and 40 < float(r.get("width")) <= 92 and 18 < float(r.get("height")) <= 44, body)
check("its number moved together with it", near((float(g[0][1].get("cx")), float(g[0][1].get("cy"))), (590 + 35, 290 + 17), 1), body)
check("the circle stands around the icon", near((float(g[1][0].get("cx")), float(g[1][0].get("cy"))), (173.5, 528.5), 1) and float(g[1][0].get("r")) >= 12, body)
check("the arrow points at the dot", near(aim._box(g[2][1]), (767, 628, 779, 640), 2), str(aim._box(g[2][1])))
check("other marks stay", len(moved) == 3 and g[3].get("cx") == "5" and g[4][0].get("cx") == "50")
same, nothing = aim.settle(BODY, found, {1: (602, 302, 658, 322), 2: None, 3: (749, 641, 759, 651)})
check("a mark in place is not touched", same == BODY and nothing == [], str(nothing))
check("answers: no, junk, outside, twice", aim.read_look("1: нет\n2 - 1 2 3\nкак-то так\n3: 5000 1 6000 9\n1: 1 2 3 4", cells, (1, 1), 2.0) == {1: None})
wide, wcells = aim.montage(big, (1280, 800), found[:1], 5, 3.0)
check("a wider look takes more around", wcells[0].w / wcells[0].zoom > 2.5 * cells[0].w / cells[0].zoom, f"{wcells} {cells[0]}")
check("a spot at the very edge", aim.montage(big, (1280, 800), [aim.Spot(1, "x", (0, 0, 10, 10), 0, 0), aim.Spot(2, "y", (1270, 790, 1280, 800), 0, 0)])[1][1].left > 2000)
svg = "\n".join(re.sub(r"(\d+): (\d+) (\d+) (\d+) (\d+)", lambda m: '<rect id="%s" x="%s" y="%s" width="%d" height="%d" fill="none"/>' % (m[1], m[2], m[3], int(m[4]) - int(m[2]), int(m[5]) - int(m[3])), x)
                for x in eye(lens, cells).splitlines())
check("answer as svg frames", aim.read_look("```svg\n" + svg + "\n```", cells, (1, 1), 2.0) == seen, svg)
deep = '<g fill="none" stroke="#f00"><g data-n="1" data-what="кнопка"><circle cx="50" cy="60" r="9"/><text x="1" y="2">1</text></g></g><g transform="scale(2)"><g data-n="2" data-what="x"><circle cx="5" cy="6" r="9" fill="none"/></g></g>'
got = aim.spots(deep)
check("a group inside a group", len(got) == 1 and near(got[0].box, (41, 51, 59, 69)) and 'cx="80"' in aim.settle(deep, got, {1: (75, 85, 85, 95)})[0], str(got))
check("described by the model itself", aim.described(deep) and not aim.described('<g data-n="1"><circle r="4"/></g>') and not aim.described('<circle r="4"/>')
      and not aim.described("<g><b"))
loud = '<g data-n="2" data-what="кнопка "Слои" и <b>, R&B"><circle cx="50" cy="60" r="9" fill="none"/></g>'
check("plain quotes in a description do not break the drawing", aim.spots(loud)[0].what == 'кнопка "Слои" и <b>, R&B'
      and len(overlay.build_ops(core._svg_inner(loud), overlay.IDENTITY)) == 1 and core._svg_inner(core._svg_inner(loud)) == core._svg_inner(loud), core._svg_inner(loud))
check("the shown part grows to a moved mark", aim._hold(" 1 crop=100,100,200,100", '<circle cx="400" cy="90" r="10" fill="none"/>', rec) == " 1 crop=100,68,322,132",
      aim._hold(" 1 crop=100,100,200,100", '<circle cx="400" cy="90" r="10" fill="none"/>', rec))
ask = aim.look_ask(found)
check("the question names every place", all(s.what in ask for s in found) and "—" not in ask + aim.LOOK_RULES + aim.SHEET_ASK + aim.SHEET_RULES)

# ------------------------------------------------------------------ всё вместе, с моделью, чей сервер сжимает снимки
class Fake:
    """Правильно видит розовое, но отвечает в точках картинки, которую сервер сжал до 768. В первом ответе ещё и промахивается."""

    def __init__(self, slow=0.0):
        self.slow, self.asked = slow, []

    def __call__(self, system, text, img):
        time.sleep(self.slow)
        self.asked.append((text, img.size))
        sent = core.fit_image(img, 1568, 1_150_000)
        f = aim.squeeze768(*sent.size)
        rows = []
        for c in LAST[0]:
            px = [(x, y) for y in range(c.y, c.y + c.h) for x in range(c.x, c.x + c.w) if img.getpixel((x, y))[0] > 200 and img.getpixel((x, y))[1] < 60]
            z = f * sent.width / img.width
            rows.append(f'<rect id="{c.n}" x="{min(p[0] for p in px)*z:.1f}" y="{min(p[1] for p in px)*z:.1f}" width="{(max(p[0] for p in px)-min(p[0] for p in px)+1)*z:.1f}" '
                        f'height="{(max(p[1] for p in px)-min(p[1] for p in px)+1)*z:.1f}"/>' if px else f"{c.n}: нет")
        return "\n".join(rows), sent.size


LAST = [None]
real_montage = aim.montage


def spy(*a, **kw):
    out = real_montage(*a, **kw)
    LAST[0] = out[1]
    return out


aim.montage = spy
seen_rec = core.make_image_rec(big, "окно")
k = seen_rec.w / 2560
f = aim.squeeze768(seen_rec.w, seen_rec.h)
b = [v * k for v in truth[1]]
first = ((b[0] + b[2]) / 2 + 24, (b[1] + b[3]) / 2 - 18)      # первый взгляд: рядом с кнопкой, но мимо
ANSWER = (f'Нажми сюда.\n```overlay 1 crop=10,10,200,150\n<g data-n="1" data-what="розовая кнопка"><circle cx="{first[0]*f:.1f}" cy="{first[1]*f:.1f}" r="18" fill="none" stroke="#f00"/>'
          f'<text x="{first[0]*f+30:.1f}" y="{first[1]*f:.1f}" font-size="20">сюда</text></g>\n```\nИ готово.')
learned = []


def learn():
    learned.append(1)
    return aim.Aim("short768", error=2)


fake = Fake()
e = aim.Eye([seen_rec], {seen_rec.id: big}, None, learn, fake)
for i in range(0, len(ANSWER), 7):
    e.feed(ANSWER[i:i + 7])
e.finish(ANSWER)
e.wait(20)
out = aim.put(ANSWER, e.marks())
m = aim.FENCE.search(out)
c = ET.fromstring(f"<svg>{m[3]}</svg>")[0][0]
check("together: the mark is exactly on the button", near((float(c.get("cx")), float(c.get("cy"))), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), 1.0), f"{c.attrib} {b}")
check("together: one lesson, one look, words intact", learned == [1] and len(fake.asked) == 1 and out.startswith("Нажми сюда.") and out.endswith("И готово.") and not e.busy and len(e.moved) == 1)
check("together: the shown part covers the mark", (lambda q: q[0] <= b[0] and q[0] + q[2] >= b[2] and q[1] <= b[1] and q[1] + q[3] >= b[3])([float(v) for v in re.search(r"crop=([\d.,]+)", m[2])[1].split(",")]), m[2])
e = aim.Eye([seen_rec], {}, aim.Aim("short768", error=2), learn, fake)
e.finish(ANSWER)
half = aim.put(ANSWER, e.marks())
e.wait(5)
c = ET.fromstring(f"<svg>{aim.FENCE.search(half)[3]}</svg>")[0][0]
check("without the big snapshot only the scale is corrected", near((float(c.get("cx")), float(c.get("cy"))), first, .2) and len(fake.asked) == 1)
e = aim.Eye([seen_rec], {seen_rec.id: big}, aim.Aim(), learn, fake, mode="off")
e.finish(ANSWER)
check("switched off", e.wait(5) and e.marks() is None and aim.put(ANSWER, None) == ANSWER and len(fake.asked) == 1)
far = ANSWER.replace(f"{first[0]*f:.1f}", f"{(first[0]+190)*f:.1f}").replace(f"{first[0]*f+30:.1f}", f"{(first[0]+220)*f:.1f}")
e = aim.Eye([seen_rec], {seen_rec.id: big}, aim.Aim("short768", error=2), learn, fake)
e.finish(far)
e.wait(20)
c = ET.fromstring(f"<svg>{e.marks()[0][1]}</svg>")[0][0]
check("nothing near the mark: a wider look finds it", near((float(c.get("cx")), float(c.get("cy"))), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), 1.5) and len(fake.asked) == 3, f"{c.attrib} {len(fake.asked)}")


def broken(*a):
    raise core.ApiError("Ошибка 500")


e = aim.Eye([seen_rec], {seen_rec.id: big}, aim.Aim(), learn, broken)
e.finish(ANSWER)
check("an error leaves the answer as it was", e.wait(5) and e.marks() is None)
e = aim.Eye([seen_rec], {seen_rec.id: big}, None, lambda: None, fake)
e.finish("Просто текст.")
check("no marks, no questions", e.wait(1) and e.marks() is None and e._learning is None and len(fake.asked) == 3)
slow = aim.Eye([seen_rec], {seen_rec.id: big}, aim.Aim("short768", error=2), learn, Fake(.5))
t0 = time.monotonic()
slow.finish(ANSWER)
early = slow.wait(.05), slow.marks()
check("waiting has a limit", time.monotonic() - t0 < .4 and slow.busy and not early[0] and slow.wait(5) and slow.marks() != early[1])
two = "```overlay 1\nA\n```\nслова\n```overlay 2 crop=1,2,3,4\nB\n```"
check("blocks are put back in order", aim.put(two, [(" 1", "C\n"), (" 2", "D\n")]) == "```overlay 1\nC\n```\nслова\n```overlay 2\nD\n```" and aim.put(two, [(" 1", "C\n")]).endswith("B\n```"))

# ------------------------------------------------------------------ весь путь через tutor.Api: снимок, вопрос, ответ, пометки в чате и на экране
import json  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

WORK = Path(tempfile.gettempdir()) / "rep_aim_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(Path(__file__).resolve().parents[1], WORK,
                ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "usage.json", "history", "*.log", ".git", ".venv", "models", "tests"))
(WORK / "config.json").write_text(json.dumps({"base_url": "https://x.ru/v1", "api_key": "k", "model": "tile", "update_check": False, "voice_enabled": False,
                                              "price_in": 100, "price_out": 1000}), "utf-8")
for name in ("aim", "core", "overlay"):
    sys.modules.pop(name)
sys.path.insert(0, str(WORK))
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
core, aim = tutor.core, tutor.aim
REQ, SHEETS, SLOW = [], [], [0.0]
lay, make_sheet = aim.montage, aim.sheet


def note(store, fn):
    def run(*a, **kw):
        out = fn(*a, **kw)
        store.append(out[1])
        return out
    return run


CELLS = []
aim.montage, aim.sheet = note(CELLS, lay), note(SHEETS, make_sheet)
SHIFT = [(26, -15)]                                          # первый взгляд модели промахивается на столько


def server(cfg, system, turns, on_delta=lambda d: None, should_stop=lambda: False, on_retry=None, pin=None, usage=None, on_reasoning=None):
    """Модель, чей сервер сжимает снимки до 768: отвечает в точках сжатой картинки."""
    rec = [r for t in turns for r in t.images][-1]
    f = aim.squeeze768(rec.w, rec.h) if cfg["model"] == "tile" else 1.0
    pic = core.open_data_url(f"data:{rec.media_type};base64,{rec.b64}").convert("RGB")
    kind = "sheet" if system == aim.SHEET_RULES else "look" if system == aim.LOOK_RULES else "answer"
    REQ.append((kind, rec.w, rec.h, turns[-1].text))
    if usage is not None:
        usage.update({"in": 1000, "out": 100, "cached": 0, "cache_write": 0})

    def pink(x0, y0, x1, y1):
        px = [(x, y) for y in range(max(0, int(y0)), min(rec.h, int(y1))) for x in range(max(0, int(x0)), min(rec.w, int(x1)))
              if pic.getpixel((x, y))[0] > 190 and pic.getpixel((x, y))[2] > 190 and pic.getpixel((x, y))[1] < 90]
        return (min(p[0] for p in px), min(p[1] for p in px), max(p[0] for p in px) + 1, max(p[1] for p in px) + 1) if px else None
    if kind == "sheet":
        return "\n".join(f'<circle id="{n}" cx="{x * f:.1f}" cy="{y * f:.1f}" r="14"/>' for n, (x, y) in SHEETS[-1].items()), False
    if kind == "look":
        time.sleep(SLOW[0])
        z = rec.w / max(c.x + c.w + 14 for c in CELLS[-1])
        rows = []
        for c in CELLS[-1]:
            b = pink(c.x * z, c.y * z, (c.x + c.w) * z, (c.y + c.h) * z)
            rows.append(f'<rect id="{c.n}" x="{b[0] * f:.1f}" y="{b[1] * f:.1f}" width="{(b[2] - b[0]) * f:.1f}" height="{(b[3] - b[1]) * f:.1f}"/>' if b else f"{c.n}: нет")
        return "\n".join(rows), False
    b = pink(0, 0, rec.w, rec.h)
    x, y = (b[0] + b[2]) / 2 + SHIFT[0][0], (b[1] + b[3]) / 2 + SHIFT[0][1]
    said = (f'Нажми розовую кнопку.\n\n```overlay 1\n<g data-what="розовая кнопка"><circle cx="{x * f:.1f}" cy="{y * f:.1f}" r="{20 * f:.1f}" fill="none" stroke="#0f0" stroke-width="4"/>'
            f'<text x="{(x + 30) * f:.1f}" y="{y * f:.1f}" font-size="20" fill="#0f0">вот она</text></g>\n```\n\nИ всё.')
    for i in range(0, len(said), 9):
        on_delta(said[i:i + 9])
    return said, False


core.ask = server


class Win:
    on_top = True

    def __init__(self):
        self.calls = []

    def evaluate_js(self, code):
        name, args = re.match(r"window\.app && app\.(\w+)\((.*)\)$", code, re.S).groups()
        self.calls.append((name, json.loads(f"[{args}]")))


class Screen:
    """Окно пометок поверх экрана: запоминает, что на нём показали."""
    available, visible, capture_safe = True, False, False

    def __init__(self):
        self.shown = []

    def show(self, img, x, y, hwnd, rect, seconds, **kw):
        self.shown.append((img, x, y))
        self.visible = True

    def hide(self, wait=False):
        self.visible = False


tutor.TMP_DIR.mkdir(parents=True, exist_ok=True)
tutor.CONFIG_PATH = WORK / "config.json"
api = tutor.Api()
api._window, api._overlay = Win(), Screen()
api._cfg["marks_animation"] = "off"
shot = Image.new("RGB", (2560, 1600), (70, 70, 76))
ImageDraw.Draw(shot).rectangle((2300, 1400, 2359, 1435), fill=(255, 0, 255))
MID = (2330, 1418)                                           # середина кнопки на экране


def question(text="Где кнопка?"):
    api._window.calls.clear()
    api._overlay.shown.clear()
    REQ.clear()
    rec = api._take(shot, "окно")
    rec.screen = (0, 0, 2560, 1600)
    api.send(text, [rec.id])
    until = time.time() + 20
    while time.time() < until and not any(c[0] in ("onDone", "onError") for c in api._window.calls):
        time.sleep(.02)
    while time.time() < until and any("looking" in str(c[1][-1]) for c in api._window.calls if c[0] == "onDone") and not any(
            c[0] == "marksSettled" and c[1][3] for c in api._window.calls):
        time.sleep(.02)
    time.sleep(.15)
    return rec


def on_screen():
    """Середина зелёного кружка, который показали поверх экрана."""
    img, x, y = api._overlay.shown[-1]
    a = img.crop((0, 0, img.width, img.height)).convert("RGBA")
    px = [(i, j) for j in range(a.height) for i in range(a.width) if a.getpixel((i, j))[3] > 200 and a.getpixel((i, j))[1] > 200 and a.getpixel((i, j))[0] < 60]
    left = min(p[0] for p in px)
    ring = [p for p in px if p[0] < left + 90]
    return x + (min(p[0] for p in ring) + max(p[0] for p in ring)) / 2, y + (min(p[1] for p in ring) + max(p[1] for p in ring)) / 2


def far(p):
    return max(abs(p[0] - MID[0]), abs(p[1] - MID[1]))


rec = question()
kinds = [r[0] for r in REQ]
check("api: the first answer with marks teaches the program", sorted(kinds) == ["answer", "look", "sheet", "sheet"] and rec.h > 768, str(REQ))
known = aim.load(json.loads((WORK / "config.json").read_text("utf-8")).get("aims"), api._cfg)
check("api: and it is written into the config", known is not None and known.rule == "short768", str(known))
check("api: the very first marks are already exact on the screen", len(api._overlay.shown) == 1 and far(on_screen()) < 2.5, str(api._overlay.shown and on_screen()))
last = api._conv.all_turns()[-1]
check("api: the model's own words are kept, the corrected marks lie beside them", "вот она" in last.text and last.data["marks"][0][1] != aim.FENCE.search(last.text)[3])
check("api: the cost of the look is in the cost of the answer", last.usage["looks"] == 1 and last.usage["in"] == 2000 and abs(last.usage["cost"] - .4) < 1e-6, str(last.usage))
done = next(c for c in api._window.calls if c[0] == "onDone")
html = api._chat_payload()["messages"][-1]["html"]
place = [float(v) for v in re.search(r'cx="([\d.]+)" cy="([\d.]+)"', html).groups()]
check("api: the reopened chat draws them at the same place", far((place[0] * 2560 / rec.w, place[1] * 1600 / rec.h)) < 2.5, str(place))
rec = question("А теперь?")
check("api: next snapshots are sent small enough, no lesson again", rec.h == 768 and sorted(r[0] for r in REQ) == ["answer", "look"], str(REQ))
check("api: exact again", far(on_screen()) < 2.5, str(on_screen()))
SLOW[0] = .8
tutor.LOOK_SOON = .3
question("Медленно?")
calls = [c for c in api._window.calls if c[0] in ("onDone", "marksSettled", "marksShown")]
check("api: a slow look: marks come first, then move", [c[0] for c in calls] == ["onDone", "marksSettled", "marksShown", "marksSettled", "marksShown"]
      and calls[0][1][-1] == {"looking": True} and [c[1][3] for c in calls if c[0] == "marksSettled"] == [False, True] and len(api._overlay.shown) == 2, str([(c[0], c[1][-1]) for c in calls]))
check("api: and stand exactly in the end", far(on_screen()) < 2.5)
tutor.LOOK_SOON = 5
SLOW[0] = 1.0
api._window.calls.clear()
api._overlay.shown.clear()
rec = api._take(shot, "окно")
rec.screen = (0, 0, 2560, 1600)
api.send("Раз", [rec.id])
while not any(c[0] == "onDone" for c in api._window.calls):
    time.sleep(.01)
SLOW[0] = 0
question("Два")                                              # новый вопрос, пока шёл второй взгляд на прошлый ответ
time.sleep(1.2)                                              # тот, прошлый, уже точно закончился
check("api: a new question ends the old look", len(api._overlay.shown) == 1 and far(on_screen()) < 2.5, str(len(api._overlay.shown)))
api._cfg["second_look"] = "off"
question("Без второго взгляда")
check("api: switched off: one request, the scale is still right", [r[0] for r in REQ] == ["answer"] and abs(on_screen()[0] - MID[0] - 26 * 2560 / 1228) < 4, f"{REQ} {on_screen()}")
got = api._merge_settings({"second_look": "always"})[0]["second_look"], api._merge_settings({"second_look": "?"})[0]["second_look"]
check("api: the setting is saved, junk is not", got == ("always", "auto"))
check("api: the setting reaches the form", api.get_settings()["second_look"] == "off")
api._cfg["model"] = "straight"
core.check_connection = lambda cfg: {"text_ok": True, "image_ok": True, "text": "да", "image": "красный", "error": ""}
out = api.check({"model": "straight", "base_url": "https://x.ru/v1", "api_key": "k", "api_format": "openai"})
check("api: the connection check tells about the eye", "точно" in out["aim"] and aim.load(api._cfg["aims"], api._cfg).rule == "exact", str(out))

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
