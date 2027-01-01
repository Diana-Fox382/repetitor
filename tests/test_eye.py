"""Значок, в который сворачивается окно (бабочка или черепок): рисунок, поведение на подменённых часах, окно Windows на
подделке, сворачивание и запуск через tutor.Api."""
import array
import ctypes
import io
import json
import random
import shutil
import sys
import tempfile
import threading
import time
import types
import wave
from ctypes import wintypes
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_eye_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "pomodoro.json", "*.log",
                                                         ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))
OUT = SRC / "tests" / "out"
OUT.mkdir(exist_ok=True)

from PIL import Image, ImageChops, ImageStat  # noqa: E402

import chime  # noqa: E402
import eye  # noqa: E402
import eye_art as art  # noqa: E402
import picker  # noqa: E402,F401  до подделки Windows: ему нужны настоящие описания её функций

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def wait_for(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def differ(a, b, box=None):
    """Средняя разница двух картинок на сером фоне, от 0 до 255."""
    flat = []
    for im in (a, b):
        back = Image.new("RGBA", im.size, "#808080")
        back.alpha_composite(im)
        flat.append(back.convert("RGB").crop(box) if box else back.convert("RGB"))
    return sum(ImageStat.Stat(ImageChops.difference(*flat)).mean) / 3


# ------------------------------------------------------------------ рисунок
def spread(im):
    """Размах: ширина того, что видно."""
    b = im.getchannel("A").point(lambda v: 255 if v > 60 else 0).getbbox()
    return b[2] - b[0], (b[0] + b[2]) / 2


logo = Image.open(WORK / "ui" / "img" / "repetitor-logo.png").convert("RGBA")
live = art.Wings((236, 200))
still = live.draw(0)
real = logo.resize((236, 200), Image.LANCZOS, box=(0, 256 - 200 / 236 * 256, 512, 256 + 200 / 236 * 256))
check("at rest the butterfly is the logo itself, in the same place", differ(still, real) < 2.5, f"{differ(still, real):.2f}")
wide = [spread(live.draw(k / 20)) for k in range(21)]
check("the wings fold step by step, the body stays in the middle", all(a[0] > b[0] for a, b in zip(wide, wide[1:])) and wide[20][0] < .4 * wide[0][0]
      and all(abs(c - 118) < 1.6 for _, c in wide), str(wide))
steps = [differ(live.draw(k / art.LEVELS), live.draw((k + 1) / art.LEVELS)) for k in range(0, art.LEVELS, 5)]
check("neighbouring positions flow into each other", max(steps) < 6, str([round(v, 1) for v in steps]))
check("the same position is not drawn twice, tiny changes do not count", live.draw(1.0) is live.draw(1.0) and live.draw(.5) is live.draw(.501))
check("beyond the edges it is just open or folded", live.draw(-.3) is live.draw(0) and live.draw(1.4) is live.draw(1))
edge = Image.new("RGBA", still.size, "#ffffff")
edge.alpha_composite(live.draw(.37))
check("no dark rim when positions are blended", all(min(edge.getpixel((x, y))[:3]) > 250 for x, y in ((3, 100), (232, 100), (118, 6))))

BTN = (("next", "Отдыхать"), ("more", "Ещё 5 минут"))
for theme in art.THEMES:
    for scale in (1.0, 1.25, 1.5, 2.0):
        p = art.painter(theme, scale)
        f = p.frame(art.Pose(), art.Pill("24:13", .3), art.Bubble("Время вышло. Отдохни 5 минут.", BTN))
        z = f.zones
        box = (f.x, f.y, f.x + f.image.width, f.y + f.image.height)
        inside = all(box[0] <= r[0] < r[2] <= box[2] and box[1] <= r[1] < r[3] <= box[3] for r in z.values())
        apart = z["bubble"][2] < z["eye"][0] and z["pill"][1] >= z["eye"][3] - 6 * scale
        solid = f.image.getpixel((-f.x, -f.y))[3] > 200 and f.image.getpixel((0, 0))[3] == 0
        if theme != "sis":      # между усиками пусто, но Windows должна отдавать нажатия нам, а не окну под ними
            gap = f.image.getpixel((-f.x, -f.y - round(26 * scale)))[3]
            if not 0 < gap < 60:
                check(f"{theme} x{scale}: a click between the wings is a click on the butterfly", False, str(gap))
        if not (set(z) == {"eye", "pill", "bubble", "next", "more"} and inside and apart and solid):
            check(f"{theme} x{scale}: eye, time and bubble do not overlap", False, str(z))
        side = p.frame(art.Pose(), None, art.Bubble("Готово.", BTN, side=1)).zones
        if not side["bubble"][0] > side["eye"][2]:
            check(f"{theme} x{scale}: bubble on the right", False, str(side))
        if scale == 1.25:       # каждая тема звенит, и ни один кадр не падает; обрезать эффекты по краю нельзя
            cut = 0
            for i in range(24):
                im = p.frame(art.ring(theme, art.RINGS[theme][0] * i / 24), art.Pill("+0:03", 1, "work", "ring", i % 3 / 2)).image
                a = im.getchannel("A")
                cut += any(a.crop(b).getextrema()[1] > 25 for b in ((0, 0, im.width, 1), (0, 0, 1, im.height), (im.width - 1, 0, im.width, im.height)))
            check(f"{theme}: rings, nothing is cut off at the edges", cut == 0, f"{cut} кадров")
check("all themes at four scales: eye, time and bubble are in their places", True)
moves = {t: art.ring(t, .3) for t in art.THEMES}
check("every theme rings in its own way", len({(m.angle != 0, m.sx != 1, m.dy != 0, m.jaw, tuple(sorted({x[0] for x in m.fx}))) for m in moves.values()}) == 6)
check("ringing, the butterfly flaps", all(max(art.ring(t, art.RINGS[t][0] * i / 60).lid for i in range(60)) > .4 for t in art.THEMES if t != "sis"))
check("a ring starts and ends in the calm pose", all(
    abs(art.ring(t, 0).angle) < .01 and abs(art.ring(t, art.RINGS[t][0] - .001).angle) < .5 and
    abs(art.ring(t, art.RINGS[t][0] - .001).sy - 1) < .03 and art.ring(t, 0).lid < .02 and art.ring(t, art.RINGS[t][0] - .001).lid < .02
    for t in art.THEMES))
sk = art.painter("sis", 1.0)
faces = [sk.frame(p).image for p in (art.Pose(), art.Pose(eyes=1), art.Pose(eyes=2), art.Pose(jaw=2), art.Pose(lid=1), art.Pose(lid=1, snore=2))]
check("skull: empty eyes, lit, flashing, open mouth, asleep are all different", len({f.tobytes() for f in faces}) == 6)
big = sk.frame(art.Pose(jaw=2, eyes=2), art.Pill("9:41", .5), art.Bubble("Время вышло.", BTN)).image
cells = big.resize((big.width // 2, big.height // 2), Image.NEAREST).resize(big.size, Image.NEAREST)
check("skull: whole pixels only, no smoothing", ImageChops.difference(big, cells).getbbox() is None)
lines = art.wrap("Ещё один помидор готов. Потянись и отдохни 5 минут.", len, 24)
check("the number stays with its word", all("5\u00a0минут" in x or "5" not in x for x in lines) and max(map(len, lines)) <= 24, str(lines))
lines = art.balanced("Время вышло. Отдохни 5 минут.", len, 22)
check("no lonely word on the last line", lines == ["Время вышло.", "Отдохни 5\u00a0минут."], str(lines))
sheet = Image.new("RGB", (1180, 6 * 190), "#7b8290")
for i, theme in enumerate(art.THEMES):
    p = art.painter(theme, 1.25)
    for j, (pose, pill, bubble) in enumerate(((art.Pose(), art.Pill("24:13", .3), None), (art.Pose(lid=.94, snore=2), art.Pill("3:07", .4, "rest"), None),
                                              (art.ring(theme, .35), art.Pill("+0:01", 1, "work", "ring", 1), None),
                                              (art.ring(theme, .8), art.Pill("+0:02", 1, "work", "ring", 0), art.Bubble("Время вышло. Отдохни 5 минут.", BTN, hover="next")))):
        f = p.frame(pose, pill, bubble)
        sheet.paste(f.image, ((110, 300, 500, 1040)[j] + f.x, i * 190 + 90 + f.y), f.image)
sheet.save(OUT / "eye.png")

# ------------------------------------------------------------------ поведение
OPTS = {"focus": 25, "short": 5, "long": 15, "every": 4, "auto": False, "sound": True, "voice": True}


def st(status="idle", phase="focus", left=0.0, total=1500.0, over=0.0):
    return {"status": status, "phase": phase, "left": left, "total": total, "over": over, "series": 1, "counted": True,
            "next": "short", "done": 1, "work": 0, "opts": OPTS}


MAIN = {"rect": (0, 0, 1920, 1080), "work": (0, 0, 1920, 1040), "scale": 1.0, "primary": True}
TABLET = {"rect": (-2560, 0, 0, 1440), "work": (-2560, 0, 0, 1400), "scale": 1.5, "primary": False}


class Play:
    """Крутит Mind по кадрам: часы и мышь наши."""

    def __init__(self, theme="classic", home=(900, 500), mons=None, timer=None, still=False, **how):
        self.mons, self.acts, self.t, self.cursor = mons or [MAIN], [], 100.0, (0, 0)
        self.mind = eye.Mind(self.acts.append, lambda: self.mons, home, random.Random(5))
        self.mind.appear(self.t, theme, timer, still=still, **how)
        self.wake, self.log = self.t, []

    def run(self, seconds):
        end = self.t + seconds
        while self.t < end - 1e-9:
            if self.t >= self.wake - 1e-9:
                frame, wait = self.mind.step(self.t, self.cursor)
                self.wake = self.t + wait
                self.log.append((self.t, frame is not None, wait, self.mind.key))
            self.t = min(end, max(self.t + .001, self.wake))
        return self

    def poses(self, since=0.0):
        return [k[0] for t, _, _, k in self.log if t >= since]

    def to(self, x, y):
        self.cursor = (x, y)
        self.mind.move(self.t, x, y)
        self.wake = self.t

    def click(self, x, y, dx=0, dy=0):
        self.to(x, y)
        self.run(.05)
        self.mind.press(self.t, x, y)
        self.run(.05)
        if dx or dy:
            for i in range(1, 11):
                self.to(x + dx * i / 10, y + dy * i / 10)
                self.run(.02)
        self.mind.release(self.t, x + dx, y + dy)
        self.wake = self.t
        self.run(.05)

    def spot(self, name):
        z = self.mind.frame.zones[name]
        return self.mind.pos[0] + (z[0] + z[2]) // 2, self.mind.pos[1] + (z[1] + z[3]) // 2


def beats(p, since=0.0, high=.8):
    """Сколько раз сложились крылья или моргнул черепок."""
    q = p.poses(since)
    return sum(1 for a, b in zip(q, q[1:]) if a.lid < high <= b.lid)


p = Play().run(300)
check("idle: one slow flap in half a minute, not all the time", 6 <= beats(p, 102) <= 13, str(beats(p, 102)))
check("idle: sits still nine tenths of the time", sum(1 for t, new, _, _ in p.log if new and t > 102) / 60 < 300 * .1, str(sum(1 for t, new, _, _ in p.log if new and t > 102)))
one = [k[0].lid for t, _, _, k in p.log if t > 102 and k[0].lid > 0]
check("a flap is slow and smooth", max(abs(a - b) for a, b in zip(one, one[1:])) < .1)
p = Play(timer=st("run", left=1500)).run(200.05)
check("pomodoro is running: does not stir at all", beats(p, 102, .05) == 0)
check("pomodoro is running: one frame a second, for the clock", sum(1 for t, new, _, _ in p.log if new and t > 105) <= 200)
check("time under the butterfly", p.mind.key[1].text == "21:40" and p.mind.key[1].kind == "work", str(p.mind.key[1]))
p.cursor = (960, 520)
p.run(1)
check("pomodoro is running: the mouse passing by does not matter", p.poses()[-1].angle == 0 and beats(p, p.t - 1, .05) == 0)
t0 = p.t
p.to(905, 505)
p.run(4)
check("but the mouse is on it: greets with one flap", beats(p, t0) == 1 and p.poses()[-1].lid == 0, str(beats(p, t0)))
p.run(60)
check("and is quiet again while the mouse stays", beats(p, t0) == 1)
p.to(100, 100)
p.run(1)
t0 = p.t
p.to(905, 505)
p.run(4)
check("the mouse came back: greets again", beats(p, t0) == 1)
p = Play()
p.run(3)
p.cursor = (1000, 560)
p.run(1)
check("idle: leans to the mouse nearby", 2 < p.poses()[-1].angle < 8, str(p.poses()[-1]))
p.cursor = (100, 100)
p.run(1)
check("mouse is far: sits straight", p.poses()[-1] == art.Pose())

p = Play(timer=st("run", "short", 300, 300))
p.run(.05)
check("folded during a break: already asleep", p.mind._lid(p.t) == .94)
p.run(200)
q = [x.lid for x in p.poses(110)]
check("asleep: wings folded, stirs in its sleep now and then", .9 < q[-1] < 1 and .6 < min(q) < .8 and sum(1 for v in q if v > .9) > 60, f"{min(q)} {q[-1]}")
p = Play(timer=st("run", left=1.0))
p.run(1)
p.mind.set_timer(p.t, st("run", "short", 300, 300))
p.wake = p.t
p.run(4)
check("break: falls asleep, green time", .9 < p.poses()[-1].lid < 1 and p.mind.key[1].kind == "rest")
p.to(900, 500)
p.run(1)
check("asleep, the mouse is on it: opens the wings a little", .3 < p.poses()[-1].lid < .6, str(p.poses()[-1].lid))
p.mind.set_timer(p.t, st("pause", "focus", 700))
p.mind.leave()
p.cursor, p.wake = (0, 0), p.t
p.run(2)
check("pause: half-folded, the time stands still", .4 < p.poses()[-1].lid < .6 and p.mind.key[1].text == "11:40" and p.mind.key[1].status == "pause")
t0 = p.t
p.run(120)
check("pause: does not stir, the time still stands", p.mind.key[1].text == "11:40" and sum(1 for t, new, _, _ in p.log if new and t > t0) == 0)

# черепок живёт по-старому: моргает, смотрит на мышь
p = Play("sis").run(40)
check("skull: blinks now and then", 4 <= beats(p, 0, .9) <= 16, str(beats(p, 0, .9)))
check("skull: draws only when something moves", sum(1 for _, new, _, _ in p.log if new) < 40 * 60 * .2)
p = Play("sis", timer=st("run", left=1500)).run(60.05)
check("skull, pomodoro is running: blinks rarely", 1 <= beats(p, 0, .9) <= 4, str(beats(p, 0, .9)))
p = Play("sis")
p.run(1)
p.cursor = (1000, 560)
p.run(1)
look = p.poses()[-1].look
check("skull: looks at the mouse nearby", look[0] > .5 and look[1] > .2, str(look))
p = Play("sis", timer=st("run", "short", 300, 300))
p.run(.2)
check("skull: asleep in a break", p.poses()[-1].lid == 1)

# звонок
for theme in art.THEMES:
    p = Play(theme, timer=st("run", left=1))
    p.run(1)
    start = p.t
    p.mind.ring(p.t, st("ring"), "Время вышло. Отдохни 5 минут.")
    p.wake = p.t
    p.run(5)
    busy = [q for q in p.poses(start) if q != art.Pose() and (q.fx or q.angle or q.jaw or q.lid)]
    z = p.mind.frame.zones
    ok = len(busy) > 20 and {"next", "more"} <= set(z) and p.mind.key[1].text == "+0:04"
    p.run(12)
    quiet = p.poses(p.t - 4)
    p.run(16)
    again = [q for q in p.poses(p.t - 16) if q.fx or q.angle or q.jaw]
    if not (ok and quiet and not any(q.fx or q.jaw for q in quiet) and again):
        check(f"{theme}: rings, calms down, reminds", False, f"{len(busy)} {len(quiet)} {len(again)} {p.mind.key[1]}")
    p.click(*p.spot("more"))
    if p.acts != ["more"] or p.mind.talk and p.mind.talk["gone"] is None:
        check(f"{theme}: a button in the bubble works", False, str(p.acts))
    p.mind.set_timer(p.t, st("run", left=300, total=300))
    p.wake = p.t
    p.run(1)
    if p.mind.talk or p.mind.ring_at or p.poses()[-1].fx:
        check(f"{theme}: calm after the answer", False)
check("every theme: rings, calms down, reminds every 20 seconds, buttons answer", True)
p = Play(timer=st("run", left=1))
p.mind.ring(p.t, st("ring"), "Время вышло. Отдохни 5 минут.")
p.run(2)
check("ring after work: rest or five more minutes", [b[1] for b in p.mind.key[2].buttons] == ["Отдыхать", "Ещё 5 минут"])
x, y = p.spot("bubble")
p.click(x, y - 30)
check("a click on the text does nothing", p.acts == [])
p.click(*p.spot("eye"))
check("a click on the eye opens the window even while it rings", p.acts == ["open"])
p = Play(timer=st("run", "short", 1, 300))
p.run(.5)
p.mind.ring(p.t, st("ring", "short"), "Перерыв закончился. Продолжим?")
p.wake = p.t
p.run(1)
check("ring after a break: wakes up, offers to work", p.mind._mood() == "awake" and p.mind._lid(p.t) == 0 and p.mind.key[2].buttons[0] == ("next", "Работать") and p.mind.key[2].kind == "rest")
p = Play(timer=st("run", left=1))
p.mind.ring(p.t, st("run", "short", 300, 300), "Помидор готов. Перерыв на 5 минут.")
p.run(2)
check("the timer went on by itself: a phrase without buttons", p.mind.key[2] and p.mind.key[2].buttons == () and p.mind.key[1].text in ("4:58", "4:59"), str(p.mind.key[1:3]))
p.run(9)
check("and the phrase leaves by itself", p.mind.key[2] is None and p.poses()[-1].lid > .9)
p = Play(timer=st("ring", over=3000))
p.mind.ring(p.t, st("ring", over=3000), "Время вышло.")
p.run(1)
p.mind.set_timer(p.t, st())
p.wake = p.t
p.run(1)
check("nobody came for an hour: the timer is gone, so is the bubble", p.mind.key[1] is None and p.mind.key[2] is None)
p = Play("glass", still=True, timer=st("run", left=9))
p.mind.ring(p.t, st("ring"), "Время вышло.")
p.run(20)
check("animation is off in Windows: a bubble and time, no motion", all(q == art.Pose() for q in p.poses()) and p.mind.key[2] and p.mind.key[1].text == "+0:19")

# мышь
p = Play()
p.run(1.5)
p.click(900, 500)
check("a click opens the window", p.acts == ["open"])
p.acts.clear()
p.click(905, 495, 4, 3)
check("a pen trembles a little: still a click", p.acts == ["open"] and p.mind.home == (900, 500), str((p.acts, p.mind.home)))
p.acts.clear()
p.click(905, 505, -300, 120)
check("drag: moved, not opened", p.acts == ["moved"] and p.mind.home == (600, 620), str((p.acts, p.mind.home)))
tilts = [q.angle for q in p.poses(p.t - .35)]
check("drag: leans while carried, then straightens", max(map(abs, tilts)) > 3 and (p.mind.leave(), setattr(p, "cursor", (0, 0)), p.run(4), p.poses()[-1].angle)[3] == 0, str(max(map(abs, tilts))))
p.click(600, 620, 300, 0)
flying = p.poses(p.t - .3)
check("drag: flaps fast while carried", max(q.lid for q in flying) > .5 and min(q.lid for q in flying) < .2, str([round(q.lid, 2) for q in flying]))
p.mind.leave()
p.cursor = (0, 0)
p.run(6)
check("put down: calms down", p.poses()[-1] == art.Pose() and beats(p, p.t - 3) == 0)
p.click(900, 620, -300, 0)
p.click(600, 620, 1500, 900)
check("dropped over the edge: stays on the screen", p.mind.at == (1920 - 45, 1040 - 74), str(p.mind.at))
p.mind.press(p.t, *p.spot("eye"))
p.mind.move(p.t, 1000, 400)
p.mind.cancel()
check("Windows took the mouse away: stays where it was carried", p.mind.down == "" and p.acts[-1] == "moved")
p = Play(mons=[MAIN, TABLET])
p.run(1.5)
p.click(900, 500, -1700, 0)
check("carried to a monitor with another scale: becomes bigger", p.mind.paint.s == 1.5 and p.mind.at == (-800, 500), str((p.mind.paint.s, p.mind.at)))

# место
check("no place yet: right edge of the main monitor", Play(home=None, mons=[TABLET, MAIN]).mind.at == (1920 - 66, 1040 * .62))
check("no place yet: the monitor where the window was", Play(home=None, mons=[MAIN, TABLET], near=(-900, 700)).mind.paint.s == 1.5)
p = Play(home=(-1000, 300), mons=[MAIN])
check("its monitor is gone: nearest edge, the place is remembered", p.mind.at == (45, 300) and p.mind.home == (-1000, 300))
p.mons = [MAIN, TABLET]
p.mind.place()
check("the monitor is back: so is the eye", p.mind.at == (-1000, 300))
for x, y in ((60, 60), (1860, 60), (60, 950), (1860, 950), (960, 500)):
    p = Play("clay", home=(x, y))
    p.mind.say(p.t, "Ещё один помидор готов. Потянись и отдохни 5 минут.", BTN)
    p.run(1.5)
    f, (px, py) = p.mind.frame, p.mind.pos
    z = f.zones["bubble"]
    if not (0 <= px + z[0] and px + z[2] <= 1920 and 0 <= py + z[1] and py + z[3] <= 1040):
        check(f"bubble stays on the screen when the eye is at {x}, {y}", False, str((px, py, z)))
check("the bubble stays on the screen from any corner", True)
for theme in ("glass", "sis"):
    p = Play(theme, home=(1500, 600), start=(300, 200, 48))
    p.run(1.2)
    way = [k[3] for _, _, _, k in p.log]
    first = p.poses()[0]
    check(f"{theme}: flies from the logo in the header to its place", way[0] == (300, 200) and way[-1] == (1500, 600) and [x for x, _ in way] == sorted(x for x, _ in way)
          and len(way) > 20, str(way[:4]))
    check(f"{theme}: starts as big as the logo", abs(first.sx * p.mind.paint.logo - 48) < .1 and p.poses()[-1].sx == 1, str(first.sx))
    if theme != "sis":
        check("in flight the wings beat fast, the first frame is the logo as it is", beats(p, 0, .5) >= 3 and first.lid < .05 and first.alpha == 1, str((beats(p, 0, .5), first)))

check("menu without a timer", [m and m[0] for m in Play().mind.menu()] == ["open", None, "start", None, "quit"])
check("menu while working", [m[1] for m in Play(timer=st("run", left=9)).mind.menu() if m] ==
      ["Открыть Репетитор", "Пауза", "К перерыву", "Закончить помидоры", "Закрыть Репетитор"])
check("menu on a paused break", [m[1] for m in Play(timer=st("pause", "long", 9)).mind.menu() if m][1:3] == ["Продолжить", "К работе"])
check("menu while it rings", [m[0] for m in Play(timer=st("ring", "short")).mind.menu() if m] == ["open", "next", "more", "stop", "quit"])

# ------------------------------------------------------------------ звонок без окна
for up in (True, False):
    for pixel in (False, True):
        w = wave.open(io.BytesIO(chime.sound(up, pixel)))
        data = array.array("h", w.readframes(w.getnframes()))
        rate = w.getframerate()

        def tone(at, rate=rate, data=data):     # какая нота звучит: считаем переходы через ноль
            bit = data[int(at * rate):int((at + .1) * rate)]
            return sum(1 for a, b in zip(bit, bit[1:]) if a < 0 <= b) / .1
        notes = [tone(chime.FIRST + chime.STEP * i + .02) for i in range(3)]
        good = w.getnchannels() == 1 and w.getsampwidth() == 2 and 6000 < max(data) < 20000 and abs(data[-1]) < 60
        if not good or (notes[2] > notes[0]) != up:
            check(f"chime up={up} pixel={pixel}", False, f"{notes} {max(data)}")
check("chime: three notes, up for work and down for rest, fades out", True)

# ------------------------------------------------------------------ окно Windows на подделке
ov = eye.overlay


class _S(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwFlags", ctypes.c_uint), ("hwndTrack", ctypes.c_void_p), ("dwHoverTime", ctypes.c_uint)]


class _WC(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p), ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", ctypes.c_void_p)]


class _SZ(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class User32:
    """Окно, очередь сообщений и мышь. Таймер тикает по-настоящему, как в Windows."""

    def __init__(self):
        self.msgs, self.painted, self.visible, self.due, self.log = [], [], False, None, []
        self.mouse, self.front, self.pick, self.affinity, self.can_exclude = (5, 5), 555, 0, [], True
        self.create, self.menus, self.anim, self.over, self.locked = True, [], True, False, False

    def GetMessageW(self, ref, *a):
        while not self.over:
            if self.msgs:
                ref._obj.message, ref._obj.wParam, ref._obj.lParam = self.msgs.pop(0)
                return 1
            if self.due and time.monotonic() >= self.due:
                self.due = time.monotonic() + self.last_wait / 1000     # как в Windows: звонит, пока не выключат
                ref._obj.message, ref._obj.wParam = ov.WM_TIMER, 1
                return 1
            time.sleep(.001)
        return 0

    def DispatchMessageW(self, ref):
        return self.proc(77, ref._obj.message, ref._obj.wParam or 0, ref._obj.lParam or 0)

    def send(self, msg, wp=0, lp=0):
        self.msgs.append((msg, wp, lp))

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.send(msg, wp, lp)
        return 1

    def SetTimer(self, hwnd, n, ms, fn):
        self.due = time.monotonic() + ms / 1000
        self.last_wait = ms
        return 1

    def KillTimer(self, *a):
        self.due = None
        return 1

    def CreateWindowExW(self, ex, cls, title, style, *a):
        self.ex, self.cls, self.title = ex, cls, title
        return 77 if self.create else 0

    def UpdateLayeredWindow(self, hwnd, dc, pt, size, mem, src, key, blend, flags):
        self.painted.append((pt._obj.x, pt._obj.y, size._obj.cx, size._obj.cy))
        return not self.locked

    def ShowWindow(self, hwnd, cmd):
        self.visible = cmd != 0
        self.log.append(("show", cmd))
        return 1

    ShowWindowAsync = ShowWindow

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.mouse
        return 1

    def GetMessagePos(self):
        return (self.mouse[0] & 0xFFFF) | (self.mouse[1] & 0xFFFF) << 16

    def SetWindowDisplayAffinity(self, hwnd, mode):
        self.affinity.append(mode)
        return self.can_exclude

    def SetCapture(self, h):
        self.log.append("capture")

    def ReleaseCapture(self):
        self.log.append("release")
        self.proc(77, eye.WM_CAPTURECHANGED, 0, 0)

    def GetForegroundWindow(self):
        return self.front

    def SetForegroundWindow(self, h):
        self.front = h
        return 1

    def AppendMenuW(self, menu, flags, n, text):
        self.menus[-1].append((n, text))
        return 1

    def CreatePopupMenu(self):
        self.menus.append([])
        return 9

    def TrackPopupMenuEx(self, *a):
        return self.pick

    def SystemParametersInfoW(self, what, a, ref, b):
        ref._obj.value = self.anim
        return 1

    def IsZoomed(self, h):
        return False

    def LoadCursorW(self, h, n):
        return n

    def SetCursor(self, n):
        self.cursor = n

    def __getattr__(self, name):    # остальное просто удаётся
        if name.startswith("_") or name in ("proc", "due"):
            raise AttributeError(name)
        return lambda *a: 1


class Gdi32:
    def CreateDIBSection(self, dc, bmi, usage, bits, sect, off):
        b = bmi._obj
        self.buf = ctypes.create_string_buffer(abs(b.biWidth * b.biHeight) * 4)
        bits._obj.value = ctypes.addressof(self.buf)
        return 9

    def __getattr__(self, name):
        return lambda *a: 1


class _BF(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ubyte) for n in ("BlendOp", "BlendFlags", "SourceConstantAlpha", "AlphaFormat")]


class _BIH(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


def windows():
    """Новая подделка Windows для следующего глазика, прежний перестаёт получать сообщения."""
    if hasattr(ov, "user32"):
        ov.user32.over = True
        time.sleep(.05)
    u = User32()
    ov.IS_WINDOWS = True
    ov.ctypes, ov.wintypes, eye.ctypes, eye.wintypes = ctypes, wintypes, ctypes, wintypes
    ov.user32 = eye.user32 = u
    ov.gdi32, ov.kernel32 = Gdi32(), types.SimpleNamespace(GetModuleHandleW=lambda n: 1)
    ov.WNDCLASSEXW, ov.BITMAPINFOHEADER, ov.BLENDFUNCTION, ov.SIZE, eye.TRACKMOUSEEVENT = _WC, _BIH, _BF, _SZ, _S
    ov.WNDPROC = lambda fn: setattr(u, "proc", fn)
    return u


ctypes.get_last_error = getattr(ctypes, "get_last_error", lambda: 0)
wc = eye.wincapture
wc.monitors = lambda: [MAIN]
wc.monitor_rect_of = lambda rect: MAIN["rect"]
wc.foreground_window = lambda: 555
wc.window_info = lambda h: {"hwnd": 555, "own": False, "visible": True, "cls": "illustrator", "rect": (0, 0, 1000, 800)}

u, acts = windows(), []
w = eye.EyeWindow(acts.append, (800, 400))
check("window: not created until it is needed", w._hwnd is None and not w.visible)
shown = w.show("glass", st("run", left=600), start=(200, 100, 48))
check("window: shown, painted before it is visible", shown and w.visible and u.painted and u.log[0] == ("show", ov.SW_SHOWNOACTIVATE))
check("window: on top, no taskbar button, no focus, but takes the mouse",
      u.ex & ov.WS_EX_TOPMOST and u.ex & ov.WS_EX_TOOLWINDOW and u.ex & ov.WS_EX_NOACTIVATE and u.ex & ov.WS_EX_LAYERED
      and not u.ex & ov.WS_EX_TRANSPARENT and u.proc(77, eye.WM_MOUSEACTIVATE, 0, 0) == eye.MA_NOACTIVATE)
check("window: its title differs from the main window, FindWindow will not mix them up", u.title != "Репетитор")
n = len(u.painted)
check("window: comes flying frame by frame", wait_for(lambda: len(u.painted) > n + 10) and wait_for(lambda: w.mind.pos == (800, 400)))
u.mouse = (800, 400)
u.send(eye.WM_MOUSEMOVE)
u.send(eye.WM_SETCURSOR)
check("window: a hand over the eye", wait_for(lambda: getattr(u, "cursor", 0) == eye.IDC_HAND))
u.send(eye.WM_LBUTTONDOWN)
u.send(eye.WM_LBUTTONUP)
check("window: a click asks to open", wait_for(lambda: acts == ["open"]) and u.log[-2:] == ["capture", "release"], str(acts))
u.send(eye.WM_LBUTTONDOWN)
wait_for(lambda: w.mind.down)
u.mouse = (500, 300)
u.send(eye.WM_MOUSEMOVE)
wait_for(lambda: w.mind.moved)
u.send(eye.WM_LBUTTONUP)
check("window: drag moves it", wait_for(lambda: acts[-1] == "moved") and w.mind.home == (500, 300)
      and wait_for(lambda: abs(u.painted[-1][0] + u.painted[-1][2] / 2 - 500) < 3), str((acts, w.mind.home, u.painted[-1])))
w.ring(st("ring"), "Время вышло. Отдохни 5 минут.")
check("window: rings with a bubble", wait_for(lambda: w.mind.key and w.mind.key[2] and w.mind.key[2].show == 1))
z, (px, py) = w.mind.frame.zones["next"], w.mind.pos
u.mouse = (px + z[0] + 9, py + z[1] + 9)
u.send(eye.WM_MOUSEMOVE)
u.send(eye.WM_LBUTTONDOWN)
u.send(eye.WM_LBUTTONUP)
check("window: a button in the bubble", wait_for(lambda: acts[-1] == "next"), str(acts))
w.timer(st("run", "short", 300, 300))
check("window: the time of the break", wait_for(lambda: w.mind.key[1] and w.mind.key[1].text in ("5:00", "4:59") and w.mind.ring_at is None))
u.mouse, seen = (-700, 300), []         # монитор слева: координаты отрицательные
keep, w.mind.press = w.mind.press, lambda now, x, y: seen.append((x, y))
u.send(eye.WM_LBUTTONDOWN)
check("window: a monitor to the left, negative coordinates", wait_for(lambda: seen == [(-700, 300)]), str(seen))
w.mind.press, u.mouse = keep, (500, 300)
u.pick = 3      # третий пункт: «Пауза»
u.send(eye.WM_RBUTTONUP)
check("window: the menu", wait_for(lambda: acts[-1] == "toggle") and [t for _, t in u.menus[-1]][:3] == ["Открыть Репетитор", None, "Пауза"], str(u.menus))
check("window: after the menu the focus is back", u.front == 555)
u.pick = 0
u.send(eye.WM_RBUTTONUP)
time.sleep(.05)
check("window: the menu closed without a choice", acts[-1] == "toggle" and u.front == 555)
u.send(eye.WM_CLOSE)
check("window: asked to close, closes the program", wait_for(lambda: acts[-1] == "quit"))

with w.unseen((0, 0, 1920, 1080)):
    check("snapshot: the eye is left out", u.affinity[-1] == ov.WDA_EXCLUDEFROMCAPTURE)
check("snapshot: and is back", u.affinity[-1] == eye.WDA_NONE)
n = len(u.affinity)
with w.unseen((1500, 900, 1900, 1000)):
    pass
check("snapshot of another place: nothing to hide", len(u.affinity) == n)
u.can_exclude = False
with w.unseen((0, 0, 1920, 1080)):
    check("snapshot on an old Windows: really hidden", u.visible is False)
check("snapshot on an old Windows: shown again", u.visible is True)

w.timer(st())
wc.window_info = lambda h: {"hwnd": 555, "own": False, "visible": True, "cls": "movie", "rect": (0, 0, 1920, 1080)}
check("a full-screen movie and no timer: steps aside", wait_for(lambda: u.visible is False, 4) and w.visible)
w.timer(st("run", left=600))
check("the timer has started: back over the movie", wait_for(lambda: u.visible is True, 4))
w.timer(st())
wait_for(lambda: u.visible is False, 4)
wc.window_info = lambda h: {"hwnd": 555, "own": False, "visible": True, "cls": "illustrator", "rect": (0, 0, 1000, 800)}
check("the movie is over: back again", wait_for(lambda: u.visible is True, 4))
w.hide()
check("hidden, the alarm clock is off", wait_for(lambda: u.visible is False and u.due is None) and not w.visible)
n = len(u.painted)
w.ring(st("ring"), "Время вышло.")
time.sleep(.1)
check("hidden: a ring draws nothing", len(u.painted) == n)
check("shown again", w.show("sis", None) and u.visible and w.mind.theme == "sis" and w.mind.at == (500, 300))
u.locked, w.mind.key, n = True, None, len(u.painted)
time.sleep(1.2)
check("Windows refuses to draw (the screen is locked): tries once in a while, not sixty times a second", len(u.painted) - n <= 2, str(len(u.painted) - n))
u.locked = False
check("and draws again when it can", wait_for(lambda: w.mind.key is not None, 4))
keep, w.mind.step = w.mind.step, lambda *a: (time.sleep(.2), keep(*a))[1]
threading.Thread(target=w.show, args=("glass", None), daemon=True).start()
time.sleep(.08)
w.hide()
time.sleep(.5)
check("hidden while the first frame was being drawn: stays hidden", not w.visible and not u.visible)
w.mind.step = keep
u.anim = False
w.show("classic", None)
check("Windows without animation: no motion", w.mind.still)
u2 = windows()
u2.create = False
check("the window was not created: the program must know", eye.EyeWindow(acts.append).show("classic", None) is False)

# ------------------------------------------------------------------ сворачивание и запуск через tutor.Api
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
rung = []
tutor.chime.play = lambda up, pixel: rung.append((up, pixel))


class Win:
    def __init__(self):
        self.calls, self.js = [], []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append(name)

    def evaluate_js(self, code):
        self.js.append(code)


class Voice:
    speaking = False

    def __init__(self):
        self.started = 0

    def start(self):
        self.started += 1

    def status(self):
        return {"state": "ready" if self.started else "off", "can_speak": bool(self.started), "can_listen": bool(self.started)}

    woken = 0

    def wake(self, what="speak"):
        self.woken += 1
        return True

    def can_speak(self):
        return bool(self.started)

    def stop_speaking(self):
        pass

    def close(self):
        pass


def program(cfg=None):
    (WORK / "config.json").write_text(json.dumps({"api_key": "k", "model": "m", "base_url": "http://127.0.0.1:9/v1", "update_check": False} | (cfg or {})), "utf-8")
    u = windows()
    a = tutor.Api()
    a._window, a._voice = Win(), Voice()
    a._own_hwnd = 4242
    a._started.set()
    return a, u


tutor.winframe.client_rect = lambda hwnd: (100, 50, 580, 850)
tutor.winframe.is_minimized = lambda hwnd: False
tutor.winframe.flash = lambda hwnd: rung.append("flash")
tutor.STATE_PATH.write_text(json.dumps({"v": 2, "rect": [100, 50, 580, 850], "eye": [700, 300]}), "utf-8")
api, u = program({"theme": "clay"})
check("the page knows the logo is a button", api._info()["eye"] is True)
check("fold: the eye comes first, then the window hides", api.eye_fold({"x": 32, "y": 32, "size": 48}) is True
      and api._folded and api._window.calls == ["hide"] and api._eye.visible)
check("fold: in the colours of the theme, at the saved place, from the logo", api._eye.mind.theme == "clay" and api._eye.mind.at == (700, 300)
      and api._eye.mind.start == (132, 82, 48))
check("fold: the first time the eye explains itself", wait_for(lambda: api._eye.mind.talk and "Щёлкни" in api._eye.mind.talk["text"])
      and tutor.read_state()["hint"] is True)
check("fold twice: nothing more happens", api.eye_fold({}) is True and api._window.calls == ["hide"])
api._eye_action("start")
check("a pomodoro from the menu: runs, the page knows", api._pomo.state()["status"] == "run" and "app.pomodoro" in api._window.js[-1]
      and wait_for(lambda: api._eye.mind.timer["status"] == "run"))
api._pomo.timer.left = 0
api._pomo.poll()
check("ring while folded: the eye rings", wait_for(lambda: api._eye.mind.ring_at is not None) and "Отдыхать" in str(api._eye.mind.talk["buttons"]))
check("ring while folded: the program plays the chime, the hidden page keeps silent", rung == [(False, False)] and '"sound": false' in api._window.js[-1], str((rung, api._window.js[-1][-120:])))
api._eye_action("next")
check("rest from the bubble", api._pomo.state()["phase"] == "short" and wait_for(lambda: api._eye.mind.ring_at is None))
api._window.calls.clear()
api._ipc({"show": True})
check("a second launch opens the window", api._window.calls == ["show"] and not api._folded and not api._eye.visible)
api._pomo.timer.left = 0
api._pomo.poll()
check("ring in the open window: as before, the page plays", rung[-1] == "flash" and '"sound": true' in api._window.js[-1] and len(rung) == 2, str(rung))
api._eye.mind.home = (640.4, 480.6)
api._eye_action("moved")
check("the new place is remembered, the window's place too", json.loads(tutor.STATE_PATH.read_text("utf-8")) ==
      {"v": 2, "rect": [100, 50, 580, 850], "eye": [640, 481], "hint": True}, tutor.STATE_PATH.read_text("utf-8"))
tutor.wincapture.window_normal_rect = lambda hwnd: (1, 2, 501, 802)
api._window.calls.clear()
api._eye_action("quit")
check("close from the menu", api._window.calls == ["destroy"])
api._on_closing()
check("closing: both places are kept", tutor.load_window_state() == (1, 2, 501, 802) and tutor.load_eye_place() == (640, 481))
api, u = program()
check("next launch: the eye knows its place", api._eye.mind.home == (640, 481))
api._mouse_running = True
check("while the tutor moves the mouse the window does not fold", api.eye_fold({}) is False and not api._eye.visible)
api._mouse_running = False
u.create = False
check("no eye, no hiding", api.eye_fold({"x": 1, "y": 1, "size": 48}) is False and "hide" not in api._window.calls and not api._folded)
api, u = program()
api._pomo.act("stop")
api._pomo.act("start")
api._pomo.timer.left = 0
api._pomo.poll()
phrase = api._pomo_text
api.eye_fold({})
check("folded while it rings: the same phrase and buttons are by the eye", phrase and wait_for(lambda: api._eye.mind.talk)
      and api._eye.mind.talk["text"] == phrase and api._eye.mind.talk["buttons"][0] == ("next", "Отдыхать"))
api._pomo.act("stop")
api, u = program()
tutor.winframe.client_rect = lambda hwnd: (_ for _ in ()).throw(OSError("boom"))
check("the logo was not found: folds anyway", api.eye_fold(None) is True and api._eye.mind.start is None)

# F9 и F10 из глазика
order = []
rec = types.SimpleNamespace(public=lambda: {"id": "x"})
api._capture = lambda target, popup=None: order.append("shot") or rec
api._window.show = lambda: order.append("window")
api._js = lambda *a: order.append(a[0])
tutor.wincapture.ensure_on_screen = lambda *a: False
api._work_target = lambda: (1, None)
api._hotkey_worker()
check("F9 from the eye: a snapshot first, then the window", order == ["shot", "window", "addAttachment"] and not api._folded, str(order))
api.eye_fold({})
order.clear()
api._next_step = "Нажми сюда"
api._hotkey_worker()
check("F9 in the step-by-step lesson: the eye stays", order == ["shot", "nextShot"] and api._folded, str(order))
api._next_step = None
order.clear()
api._listen_flow()
check("F10 from the eye: opens the window", order[0] == "window" and not api._folded, str(order))

# снимок при свёрнутом окне: само окно не всплывает
api, u = program()
api.eye_fold({})
quiet = []
tutor.wincapture.hide_quietly = lambda h: quiet.append("hide")
tutor.wincapture.show_quietly = lambda h: quiet.append("show")
tutor.wincapture.window_rect = lambda h: (0, 0, 500, 500)
tutor.wincapture.capture_plan = lambda *a: ((0, 0, 1920, 1080), "окно", False)
tutor.wincapture.grab = lambda rect: quiet.append(("grab", u.affinity[-1:])) or Image.new("RGB", (64, 48))
tutor.wincapture.window_title = lambda h: ""
api._capture(None)
check("snapshot from the eye: the hidden window stays hidden, the eye is not in the picture",
      quiet == [("grab", [ov.WDA_EXCLUDEFROMCAPTURE])] and u.affinity[-1] == eye.WDA_NONE, str(quiet))

# запуск вместе с Windows
made = {}


def launch(argv, busy=False, eye_ok=True, session=None):
    """tutor.main() без настоящего окна: что создано и что происходит после запуска."""
    made.clear()
    tutor.POMO_PATH.unlink(missing_ok=True)
    if session:
        tutor.POMO_PATH.write_text(json.dumps(session), "utf-8")
    u = windows()
    u.create = eye_ok
    handed = []
    old = sys.argv
    sys.argv = ["tutor.py", *argv]

    class Lock:
        def __init__(self, path):
            pass

        def acquire(self):
            return not busy

    class Server:
        def __init__(self, d, on_message):
            made["ipc"] = on_message

        def close(self):
            pass

    class Hook(list):
        def __iadd__(self, fn):
            self.append(fn)
            return self

    def create_window(title, **k):
        w = Win()
        w.events = types.SimpleNamespace(before_show=Hook(), closing=Hook(), closed=Hook(), shown=threading.Event())
        made.update(k, window=w, api=k["js_api"])
        return w

    def start(fn, **k):
        made["api"]._start_hotkey = made["api"]._start_voice_hotkey = lambda: None
        fn()

    keep = (tutor.instance.Lock, tutor.instance.Server, tutor.instance.hand_over, tutor.webview.create_window, tutor.webview.start,
            tutor.os._exit, tutor.voicehost.VoiceHost)
    tutor.instance.Lock, tutor.instance.Server = Lock, Server
    tutor.instance.hand_over = lambda d, msg, wait=0: handed.append(msg) or True
    tutor.webview.create_window, tutor.webview.start = create_window, start
    tutor.os._exit = lambda code: None
    tutor.voicehost.VoiceHost = lambda cfg, **k: Voice()
    try:
        tutor.main()
    finally:
        sys.argv = old
        (tutor.instance.Lock, tutor.instance.Server, tutor.instance.hand_over, tutor.webview.create_window, tutor.webview.start,
         tutor.os._exit, tutor.voicehost.VoiceHost) = keep
    return handed


launch([])
check("ordinary launch: the window is visible, the voice loads", made["hidden"] is False and made["api"]._voice.started == 1 and not made["api"]._eye.visible)
launch(["--eye"])
a = made["api"]
check("with Windows: the window is created hidden, only the eye is on the screen", made["hidden"] is True and a._eye.visible and made["window"].calls == [])
check("with Windows: the voice models wait", a._voice.started == 0)
a._eye_action("open")
check("first opening: the window comes, the voice loads", made["window"].calls == ["show"] and a._voice.started == 1 and not a._eye.visible)
framed = []
tutor.winframe.prepare = framed.append
a._frame_custom = True
a._own_hwnd = 4242
a._open_window()
check("the window was open already: its frame is left alone", framed == [])
a.eye_fold({})
a._open_window()
check("opened from the eye: the taskbar button minimizes it again", framed == [4242])
a.eye_fold({})
a._maxed = True
a._open_window()
check("opened from the eye, maximized: the corners stay square", framed == [4242])
a._maxed = False
a._open_window()
check("the voice loads once", a._voice.started == 1)
launch(["--eye"])
made["api"]._eye_action("start")
a = made["api"]
check("a pomodoro was started from the eye: the voice sleeps on", a._voice.started == a._voice.woken == 0 and a._folded)
a._cfg["voice_enabled"], a._voice.started = True, 1
a._on_pomodoro("soon", a._pomo.state())
check("it is woken just before the ring", a._voice.woken == 1 and a._folded)
made["api"]._pomo.act("stop")
launch(["--eye"], session={"v": 1, "day": "", "done": 0, "work": 0, "session": {
    "status": "run", "phase": "focus", "left": 900, "total": 1500, "over": 0, "series": 0, "counted": False, "at": time.time()}})
check("restarted in the middle of a pomodoro: it goes on under the eye, the voice loads for its phrase",
      wait_for(lambda: made["api"]._eye.mind.key and made["api"]._eye.mind.key[1] and made["api"]._eye.mind.key[1].text in ("15:00", "14:59"))
      and made["api"]._voice.started == 1 and made["api"]._folded)
launch(["--eye"], eye_ok=False)
check("the eye did not appear: the window opens instead", "show" in made["window"].calls and not made["api"]._folded and made["api"]._voice.started == 1)
handed = launch(["--eye"], busy=True)
check("already running: autostart does not touch the open window", handed == [] and not made)
check("already running: an ordinary launch still shows it", launch([], busy=True) == [{"show": True}])
check("--ask is not autostart", launch(["--ask", "C:\\a.txt", "--eye"], busy=True) == [{"ask": ["C:\\a.txt", "--eye"]}])

print("fails:", fails)
sys.stdout.flush()
import os  # noqa: E402
os._exit(1 if fails else 0)
