"""Сторож вида в окне: пометки убираются при прокрутке, масштабе, другом окне, но не от мелких правок."""
import io
import random
import sys
import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import viewwatch as vw  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


W, H = 1280, 800
CANVAS = (80, 0, 1060, 800)


def dense():
    """Окно с панелью инструментов слева, образцами справа и насыщенным рисунком на холсте."""
    random.seed(7)
    im = Image.new("RGB", (W, H), (70, 70, 72))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 79, H), fill=(50, 50, 52))
    for i in range(15):
        d.rectangle((18, 20 + i * 48, 58, 56 + i * 48), outline=(210, 210, 210), width=2)
    d.rectangle((1060, 0, W, H), fill=(245, 245, 245))
    for i in range(8):
        d.ellipse((1080, 30 + i * 95, 1150, 100 + i * 95), fill=(random.randint(40, 250), random.randint(40, 200), 120))
        d.text((1165, 55 + i * 95), f"цвет {i}", fill=(20, 20, 20))
    d.rectangle(CANVAS, fill=(255, 238, 242))
    for _ in range(140):
        x, y = random.randint(90, 1000), random.randint(10, 740)
        w, h = random.randint(20, 140), random.randint(20, 120)
        col = (random.randint(150, 255), random.randint(90, 220), random.randint(120, 230))
        (d.ellipse if random.random() < 0.6 else d.rectangle)((x, y, x + w, y + h), fill=col, outline=(97, 40, 53), width=4)
    return im


def sparse():
    im = Image.new("RGB", (W, H), (50, 50, 50))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 70, H), fill=(40, 40, 40))
    for i in range(14):
        d.rectangle((15, 20 + i * 50, 55, 50 + i * 50), outline=(200, 200, 200))
    d.rectangle((160, 60, 1000, 760), fill=(255, 255, 255))
    random.seed(3)
    for _ in range(6):
        x, y = random.randint(250, 900), random.randint(150, 650)
        d.arc((x, y, x + 120, y + 90), 20, 300, fill=(20, 20, 20), width=2)
    return im


def jpeg(im, q=80):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q)
    return Image.open(io.BytesIO(b.getvalue())).convert("RGB")


def shift_canvas(im, dx, dy, box=CANVAS, bg=(70, 70, 72)):
    out, c = im.copy(), im.crop(box)
    f = Image.new("RGB", c.size, bg)
    f.paste(c, (dx, dy))
    out.paste(f, box[:2])
    return out


def zoom_canvas(im, s, box=CANVAS):
    out, c = im.copy(), im.crop(box)
    w, h = c.size
    z = c.resize((int(w * s), int(h * s)), Image.LANCZOS)
    left, top = (z.width - w) // 2, (z.height - h) // 2
    out.paste(z.crop((left, top, left + w, top + h)), box[:2])
    return out


def strokes(im):
    out = im.copy()
    d = ImageDraw.Draw(out)
    for i in range(3):
        d.line((400 + i * 30, 500, 520 + i * 25, 560), fill=(97, 40, 53), width=6)
    return out


def menu(im):
    out = im.copy()
    d = ImageDraw.Draw(out)
    d.rectangle((40, 20, 300, 330), fill=(60, 60, 60), outline=(120, 120, 120))
    for i in range(9):
        d.text((56, 34 + i * 32), f"Пункт {i}…", fill=(230, 230, 230))
    return out


def moved(im):
    out = im.copy()
    obj = im.crop((380, 410, 560, 470))
    out.paste((255, 238, 242), (380, 410, 560, 470))
    out.paste(obj, (480, 520))
    return out


def dialog(im):
    out = im.copy()
    ImageDraw.Draw(out).rectangle((250, 120, 1000, 650), fill=(50, 50, 50), outline=(140, 140, 140))
    return out


D = dense()
ref = vw.small(jpeg(D))
verdict = lambda im, mask=None: vw.compare(ref, vw.small(im), mask)["verdict"]  # noqa: E731
check("same picture (with JPEG noise of the snapshot): marks stay", verdict(jpeg(D, 70)) is None)
check("scroll by 60 px: marks go", verdict(shift_canvas(D, 0, -60)) in ("big", "view", "scroll"))
check("scroll by 25 px sideways: marks go", verdict(shift_canvas(D, 25, 0)) in ("big", "view", "scroll"))
check("zoom in: marks go", verdict(zoom_canvas(D, 1.25)) in ("big", "view"))
check("big dialog over the window: marks go", verdict(dialog(D)) == "big")
check("three new strokes (she follows the advice): marks stay", verdict(strokes(D)) is None)
check("menu opened (a step of the instructions): marks stay", verdict(menu(D)) is None)
check("one object moved: marks stay", verdict(moved(D)) is None)
S = sparse()
sref = vw.small(S)
sv = lambda im: vw.compare(sref, vw.small(im))["verdict"]  # noqa: E731
check("sparse drawing, same: marks stay", sv(S) is None)
check("sparse drawing scrolled: marks go", sv(shift_canvas(S, 0, -40, (80, 0, W, H), (50, 50, 50))) in ("view", "scroll"))
r = vw.compare(sref, vw.small(shift_canvas(S, 15, 0, (80, 0, W, H), (50, 50, 50))))
check("sparse drawing nudged sideways: found as a scroll of the whole view", r["verdict"] in ("view", "scroll"), str(r))
check("sparse drawing zoomed: marks go", sv(zoom_canvas(S, 1.3, (80, 0, W, H))) in ("view", "big"))
check("sparse drawing, new stroke: marks stay", sv(strokes(S)) is None)

# окно репетитора поверх: его клетки не сравниваются
region = (0, 0, W, H)
own = (700, 0, 1280, 800)  # репетитор закрыл правую часть окна
covered = D.copy()
ImageDraw.Draw(covered).rectangle(own, fill=(26, 25, 27))
check("tutor window over the region: without the mask it looks like a big change", verdict(covered) == "big")
check("with the mask its cells are ignored", verdict(covered, vw.mask_cells(region, own)) is None)
check("mask cells: none when nothing overlaps", vw.mask_cells(region, (2000, 0, 2400, 400)) == set()
      and len(vw.mask_cells(region, (0, 0, W, H))) == vw.GRID[0] * vw.GRID[1])
check("title: the unsaved star and spaces do not count", vw.norm_title("Кот.ai*  @ 66,67 %") == vw.norm_title("Кот.ai @ 66,67 %"))

# сторож: заголовок, картинка, без картинки, в потоке
state = {"title": "Кот.ai @ 66,67 %", "img": D, "rect": region}
seen = []
w = vw.Watch(D, lambda: state["rect"], lambda: state["title"], "Кот.ai @ 66,67 %", lambda: None,
             lambda rect: state["img"], seen.append, pixels=True, interval=0.05)
check("watch: nothing changed", w.check_once() is None)
state["title"] = "Кот.ai* @ 66,67 %"
check("watch: saving marker in the title is not a view change", w.check_once() is None)
state["title"] = "Кот.ai @ 150 %"
check("watch: another zoom in the title -> view changed", w.check_once() == "title")
state["title"] = None
check("watch: window gone (no title) -> left to the overlay", w.check_once() is None)
state["title"], state["img"] = "Кот.ai @ 66,67 %", shift_canvas(D, 0, -60)
check("watch: picture changed", w.check_once() in ("big", "view", "scroll") and w.last["changed"] > 0.3)
w2 = vw.Watch(D, lambda: region, lambda: "Кот.ai @ 66,67 %", "Кот.ai @ 66,67 %", lambda: None,
              lambda rect: shift_canvas(D, 0, -60), seen.append, pixels=False, interval=0.05)
check("watch without pixel checks (old Windows): only the title counts", w2.check_once() is None)
state["img"] = D
w.start()
time.sleep(0.2)
check("watch thread: quiet while the view is the same", seen == [] and w.running)
state["img"] = zoom_canvas(D, 1.25)
time.sleep(0.3)
check("watch thread: tells once and stops", len(seen) == 1 and seen[0] in ("big", "view") and not w.running, str(seen))
w3 = vw.Watch(D, lambda: region, lambda: None, "", lambda: None, lambda rect: zoom_canvas(D, 1.25), seen.append,
              interval=0.1)
w3.start()
w3.stop()
time.sleep(0.3)
check("stopped watch says nothing", len(seen) == 1)
caret, hover = D.copy(), D.copy()
ImageDraw.Draw(caret).line((600, 300, 600, 322), fill=(255, 0, 0), width=2)
ImageDraw.Draw(hover).text((600, 300), "Play", fill=(255, 255, 255), font=ImageFont.load_default(16))
check("untouched: a blinking caret is not a change, a new word is", vw.untouched(D, D.copy()) and vw.untouched(D, caret) and not vw.untouched(D, hover) and not vw.untouched(D, D.resize((400, 300))))
lock = threading.Lock()
calls = []


class Ctx:
    def __enter__(self):
        calls.append("in")

    def __exit__(self, *a):
        calls.append("out")


w4 = vw.Watch(D, lambda: region, lambda: None, "", lambda: None, lambda rect: D, seen.append, interval=0.05, wrap=Ctx)
w4.start()
time.sleep(0.2)
w4.stop()
check("each check runs inside the given context (real screen pixels)", calls[:2] == ["in", "out"])
t = time.perf_counter()
for _ in range(20):
    vw.compare(ref, vw.small(shift_canvas(D, 0, -60)))
check("one check is quick", (time.perf_counter() - t) / 20 < 0.08, f"{(time.perf_counter() - t) / 20:.3f}s")

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
