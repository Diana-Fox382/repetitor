"""Пометки поверх экрана: рисование SVG через Pillow, привязка к снимку, показ из репетитора."""
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

from PIL import Image

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_overlay_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log",
                                                         ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))

import core  # noqa: E402
import overlay as ov  # noqa: E402
import tutor  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def alpha_at(img, x, y):
    return img.getpixel((x, y))[3]


# ------------------------------------------------------------------ разбор
check("colors", ov.parse_color("#ff3b6b") == (255, 59, 107) and ov.parse_color("#fff") == (255, 255, 255)
      and ov.parse_color("none") is None and ov.parse_color("rgb(10, 20, 30)") == (10, 20, 30)
      and ov.parse_color("red") == (255, 0, 0))
m = ov.parse_transform("translate(10 20) scale(2)")
check("transform translate+scale", ov.apply(m, 1, 1) == (12, 22))
m = ov.parse_transform("rotate(90 10 10)")
x, y = ov.apply(m, 20, 10)
check("transform rotate about point", abs(x - 10) < 1e-6 and abs(y - 20) < 1e-6, f"{x},{y}")
sp = ov.parse_path("M 10 10 L 50 10 l 0 40 Z")
check("path M L l Z", len(sp) == 1 and sp[0][1] is True and sp[0][0][2] == (50, 50), str(sp))
sp = ov.parse_path("M0,0 C 10,0 20,10 20,20 S 30,40 40,40 Q 50 40 50 50 T 60 60")
check("path curves end where they should", sp and abs(sp[0][0][-1][0] - 60) < 1e-6 and abs(sp[0][0][-1][1] - 60) < 1e-6)
sp = ov.parse_path("M 0 0 A 10 10 0 0 1 20 0")
end = sp[0][0][-1]
check("path arc ends at its point", abs(end[0] - 20) < 1e-6 and abs(end[1]) < 1e-6, str(end))
check("path garbage does not crash", ov.parse_path("M 1 2 L x y") is not None)
check("broken svg gives no ops", ov.build_ops("<circle cx='1'", ov.IDENTITY) == [])

# ------------------------------------------------------------------ картинка
marks = '''<circle cx="640" cy="360" r="40" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<text x="690" y="350" font-size="26" fill="#ff3b6b" stroke="#ffffff" stroke-width="6" paint-order="stroke">вот эта точка</text>
<path d="M 300 500 L 560 390" stroke="#ff3b6b" stroke-width="5" fill="none"/>
<rect x="100" y="100" width="200" height="80" fill="#ff3b6b" fill-opacity="0.15" stroke="#ff3b6b" stroke-width="3"/>'''
# снимок 1280x720, а на экране окно 1920x1080 и стоит на втором мониторе
rect = (1920, 0, 3840, 1080)
img, x0, y0 = ov.render_marks(marks, 1280, 720, rect)
check("render returns only the marked area", img.size[0] < 1920 and img.size[1] < 1080, str(img.size))
cx, cy = 1920 + 640 * 1.5 - x0, 360 * 1.5 - y0        # центр кружка на экране
r = 40 * 1.5
check("circle stroke lands where the model drew it, scaled to the screen",
      alpha_at(img, int(cx + r), int(cy)) > 200 and alpha_at(img, int(cx), int(cy)) == 0)
check("inside of a rect with fill-opacity is see-through",
      0 < alpha_at(img, int(1920 + 200 * 1.5 - x0), int(140 * 1.5 - y0)) < 80)
check("empty screen around the marks stays fully transparent", alpha_at(img, 2, 2) == 0)
check("marks are clipped to the window", x0 >= rect[0] and y0 >= rect[1])
bg = Image.new("RGBA", (1920, 1080), (40, 44, 52, 255))
bg.alpha_composite(img, (x0 - 1920, y0))
bg.convert("RGB").save(OUT / "overlay_render.png")
raw = ov.bgra_premultiplied(img)
check("bytes for Windows: 4 per pixel", len(raw) == img.size[0] * img.size[1] * 4)
px = img.getpixel((int(cx + r), int(cy)))
i = (int(cy) * img.size[0] + int(cx + r)) * 4
check("bytes are BGRA", raw[i + 2] >= raw[i] and raw[i + 3] == px[3], str((px, raw[i:i + 4])))
check("nothing to draw -> None", ov.render_marks("", 100, 100, (0, 0, 100, 100)) is None)
huge = ov.render_marks('<rect x="0" y="0" width="3840" height="2160" fill="none" stroke="red" stroke-width="4"/>',
                       3840, 2160, (0, 0, 7680, 4320))
check("huge area still renders (supersampling reduced)", huge and huge[0].size[0] > 7000)


def ink(im):  # сколько почти непрозрачных точек
    return sum(im.getchannel("A").histogram()[129:])


def alpha_runs(im, y, xs):
    runs = []
    for xx in xs:
        on = alpha_at(im, xx, y) > 128
        if not runs or runs[-1][0] != on:
            runs.append([on, 0])
        runs[-1][1] += 1
    return runs


# ------------------------------------------------------------------ пунктир, кант, прорисовка
dashed = '<line x1="10" y1="50" x2="410" y2="50" stroke="#3b82f6" stroke-width="4" stroke-dasharray="10 6"/>'
dimg, dx0, dy0 = ov.render_marks(dashed, 500, 100, (0, 0, 500, 100))
runs = alpha_runs(dimg, 50 - dy0, range(10 - dx0, 410 - dx0))
check("dashed line on the screen: 10 on, 6 off, like in the chat",
      runs[0][0] and [n for _, n in runs[:6]] == [10, 6, 10, 6, 10, 6], str(runs[:6]))
grouped = '<g stroke-dasharray="10 6"><line x1="10" y1="50" x2="410" y2="50" stroke="#3b82f6" stroke-width="4"/></g>'
gimg, gx0, gy0 = ov.render_marks(grouped, 500, 100, (0, 0, 500, 100))
check("dash pattern of a group goes to its lines", len(alpha_runs(gimg, 50 - gy0, range(10 - gx0, 410 - gx0))) > 40)
solid, sx0, sy0 = ov.render_marks(dashed.replace(' stroke-dasharray="10 6"', ''), 500, 100, (0, 0, 500, 100))
check("solid line has no gaps", len(alpha_runs(solid, 50 - sy0, range(12 - sx0, 408 - sx0))) == 1)
halo = solid.getpixel((200 - sx0, 50 - sy0 - 3))
check("thin white halo beside the line (visible on dark drawings)", halo[:3] == (255, 255, 255) and halo[3] > 150, str(halo))
corner = ov.dash_runs([(0, 0), (7, 0), (7, 20)], (10, 6))
check("dash rhythm goes on through a corner", len(corner) == 2 and corner[0][-1] == (7.0, 3.0)
      and corner[1][0] == (7.0, 9.0), str(corner))
check("dasharray parsing", ov.parse_dash("10 6") == (10, 6) and ov.parse_dash("5") == (5, 5)
      and ov.parse_dash("none") is None and ov.parse_dash("0 0") is None and ov.parse_dash("-1 2") is None
      and ov.parse_dash("4,2", 2) == (8, 4))
check("cut of a path for drawing on", ov.cut_polys([[(0, 0), (10, 0)], [(0, 5), (10, 5)]], 0.75)
      == [[(0, 0), (10, 0)], [(0, 5), (5.0, 5.0)]])
frames = ov.render_marks_frames(marks, 1280, 720, rect)
inks = [ink(f) for f in frames]
check("draw-on frames: same place and size, the drawing grows",
      len(frames) == ov.DRAW_FRAMES - 1 and all(f.size == img.size for f in frames)
      and inks == sorted(inks) and inks[0] < inks[-1] < ink(img) * 1.05, str(inks[:4]))

# ------------------------------------------------------------------ ответ и снимок
store = core.ImageStore(WORK / "ui" / "tmp")
snap = store.add(Image.new("RGB", (1280, 720), "white"), "окно «Illustrator»")
snap.screen, snap.hwnd = rect, 555
pasted = store.add(Image.new("RGB", (400, 300), "white"), "вставленная картинка")
keys = []
html = core.render_reply("Вот:\n```overlay 1\n" + marks + "\n```\n", [snap], keys)
check("reply remembers marks of a window snapshot", len(keys) == 1 and f'data-screen="{keys[0]}"' in html)
check("remembered marks point to the snapshot", core.SCREEN_MARKS[keys[0]][0] is snap)
keys2 = []
html2 = core.render_reply("```overlay 1\n<circle cx='10' cy='10' r='5' stroke='red'/>\n```", [pasted], keys2)
check("pasted pictures are not shown on the screen", not keys2 and "data-screen" not in html2)

# ------------------------------------------------------------------ показ из репетитора
import threading  # noqa: E402

shown, shown_kw, released = [], [], []
fake_overlay = types.SimpleNamespace(available=True, visible=False,
                                     show=lambda *a, **k: shown.append(a) or shown_kw.append(k),
                                     hide=lambda wait=False: None,
                                     release=lambda nums: released.append(sorted(nums)),
                                     release_all=lambda: released.append("all"))
api = types.SimpleNamespace(_overlay=fake_overlay, _cfg={"screen_marks_seconds": 20}, _sync_lock=threading.Lock(),
                            _voice=None, _voice_plan=[], _voice_heard=0, _marks_sync=False, _js=lambda *a: None)
api._voice_holds = lambda live: tutor.Api._voice_holds(api, live)
api._view_watch, api._own = None, lambda: None
api._make_watch = lambda rec, snap, base: tutor.Api._make_watch(api, rec, snap, base)
api._stop_watch = lambda: tutor.Api._stop_watch(api)
api._keep_watch = lambda watch, text: tutor.Api._keep_watch(api, watch, text)
api._where_now, api._view_moved = tutor.Api._where_now, tutor.Api._view_moved
tutor.wincapture.IS_WINDOWS = False      # окно не проверяем: под Linux его нет
res = tutor.Api.show_marks(api, keys[0])
check("show_marks draws and shows", res == {"ok": True, "seconds": 20.0} and shown
      and shown[-1][3] == 555 and shown[-1][4] == rect and shown[-1][5] == 20.0, str(res))
live = shown_kw[-1].get("live")
check("marks are live by default: the picture is the end of the animation",
      shown_kw[-1]["anim"] == "live" and isinstance(live, ov.MarksAnimation) and shown_kw[-1]["frames"] is None
      and shown[-1][0] is live.final[0] and shown[-1][1:3] == live.final[1:], str(shown_kw[-1]))
check("plain answer: no ripple", live.ripple is None)
tutor.Api.show_marks(api, keys[0], "draw")
check("step answer: live marks with a ripple at the target", shown_kw[-1]["anim"] == "live"
      and shown_kw[-1]["live"].ripple is not None)
api._cfg["marks_animation"] = "calm"
tutor.Api.show_marks(api, keys[0])
check("calm: marks fade in", shown_kw[-1] == {"anim": "fade", "frames": None, "live": None}, str(shown_kw[-1]))
tutor.Api.show_marks(api, keys[0], "draw")
check("calm step answers get draw-on frames", shown_kw[-1]["anim"] == "draw"
      and len(shown_kw[-1]["frames"]) == ov.DRAW_FRAMES - 1)
api._cfg["marks_animation"] = "off"
tutor.Api.show_marks(api, keys[0], "draw")
check("animation off in settings: shown at once", shown_kw[-1] == {"anim": None, "frames": None, "live": None},
      str(shown_kw[-1]))
api._cfg["marks_animation"] = False      # старая галочка в config.json
tutor.Api.show_marks(api, keys[0])
check("old 'false' in the config: shown at once", shown_kw[-1]["anim"] is None)
api._cfg["marks_animation"] = "live"
real_plan = tutor.overlay.plan_marks
tutor.overlay.plan_marks = lambda *a, **k: 1 / 0
res = tutor.Api.show_marks(api, keys[0])
tutor.overlay.plan_marks = real_plan
check("live marks failed: shown calmly instead", res.get("ok") and shown_kw[-1]["anim"] == "fade", str(res))

# голос: пункт, который голос назовёт позже, ждёт его
grouped_marks = '''<g data-n="1"><circle cx="300" cy="200" r="30" fill="none" stroke="#ff3b6b" stroke-width="4"/></g>
<g data-n="2"><rect x="700" y="400" width="200" height="40" fill="none" stroke="#ff3b6b" stroke-width="3"/></g>'''
gkeys = []
core.render_reply("```overlay 1\n" + grouped_marks + "\n```", [snap], gkeys)
api._voice = types.SimpleNamespace(speaking=True)
api._voice_plan = ["Первое, обведи кисть.", "Второе, переключи стык.", "И нажми эф девять."]
api._voice_heard = 1                     # первая фраза уже звучит
tutor.Api.show_marks(api, gkeys[0], sync=True)
glive = shown_kw[-1]["live"]
check("voice sync: point 2 waits for the voice, point 1 does not", glive.held == {2} and api._marks_sync, str(glive.held))
tutor.Api.show_marks(api, gkeys[0])
check("re-shown by the button: nothing waits", shown_kw[-1]["live"].held == set())
tutor.Api.show_marks(api, gkeys[0], sync=True)
tutor.Api._on_sentence(api, "Второе, переключи стык.")
check("the phrase with «второе» releases point 2", released[-1] == [2] and api._voice_heard == 2, str(released))
tutor.Api._on_sentence(api, "посторонняя фраза")
check("unknown phrase is ignored", released[-1] == [2] and api._voice_heard == 2)
tutor.Api._on_speaking(api, False)
check("voice stopped: everything waiting appears", released[-1] == "all" and not api._marks_sync)
api._voice = types.SimpleNamespace(speaking=False)
tutor.Api.show_marks(api, gkeys[0], sync=True)
check("voice silent: nothing waits", shown_kw[-1]["live"].held == set() and not api._marks_sync)
api._voice_plan, api._voice_heard, api._voice = [], 0, None

# вид в окне: пока она ждала ответ, холст приблизили -> пометки на экран не идут; потом сторож
import random  # noqa: E402
from PIL import ImageDraw  # noqa: E402

random.seed(5)
busy = Image.new("RGB", (1280, 720), (255, 238, 242))
dr = ImageDraw.Draw(busy)
for _ in range(120):
    x0, y0 = random.randint(0, 1200), random.randint(0, 650)
    dr.ellipse((x0, y0, x0 + random.randint(30, 120), y0 + random.randint(30, 100)),
               fill=(random.randint(120, 255), random.randint(80, 220), 160), outline=(97, 40, 53), width=4)
vsnap = store.add(busy, "окно «Кот.ai @ 66,67 %»")
vsnap.screen, vsnap.hwnd = rect, None
vkeys = []
core.render_reply("```overlay 1\n" + marks + "\n```", [vsnap], vkeys)
zoomed = busy.resize((1600, 900)).crop((160, 90, 1440, 810))
notices, hidden_calls = [], []
fake_overlay.capture_safe = True
fake_overlay.hide = lambda wait=False: hidden_calls.append(1)
api._js = lambda fn, *a: notices.append((fn, a))
tutor.wincapture.IS_WINDOWS = False
real_grab = tutor.wincapture.grab
tutor.wincapture.grab = lambda r: zoomed
n_shown = len(shown)
res = tutor.Api.show_marks(api, vkeys[0])
check("view changed since the snapshot: not shown, explained, the chat keeps the marks",
      res.get("view_changed") and "Вид в окне поменялся" in res["error"] and len(shown) == n_shown, str(res))
tutor.wincapture.grab = lambda r: busy
res = tutor.Api.show_marks(api, vkeys[0])
w = api._view_watch
check("same view: shown, and the watch starts", res.get("ok") and w is not None and w.running and w.pixels)
w.on_change("big")
check("watch saw a change: marks hidden, the window told why", hidden_calls and not api._view_watch
      and ("marksShown", (False,)) in notices and any(fn == "notice" and "Вид в окне" in a[0] for fn, a in notices))
res = tutor.Api.show_marks(api, vkeys[0])
w2 = api._view_watch
tutor.Api._hide_overlay(api)
check("hiding the marks stops the watch", api._view_watch is None and not w2.running)
fake_overlay.capture_safe = False
tutor.Api.show_marks(api, vkeys[0])
check("Windows without capture exclusion: the watch checks only the title", api._view_watch and not api._view_watch.pixels)
tutor.Api._stop_watch(api)
tutor.wincapture.grab = real_grab
fake_overlay.hide = lambda wait=False: None
del fake_overlay.capture_safe
api._js = lambda *a: None
del shown[1:], shown_kw[1:]
check("unknown marks explained", "недоступны" in tutor.Api.show_marks(api, "nope")["error"])
tutor.wincapture.IS_WINDOWS = True
tutor.wincapture.user32 = types.SimpleNamespace(IsWindow=lambda h: True, IsIconic=lambda h: False)
tutor.wincapture.window_rect = lambda h: (1920, 0, 3000, 900)
res = tutor.Api.show_marks(api, keys[0])
check("window resized since the snapshot -> explained, nothing shown",
      "поменяло размер" in res.get("error", "") and len(shown) == 1, str(res))
tutor.wincapture.window_rect = lambda h: (100, 50, 2020, 1130)
res = tutor.Api.show_marks(api, keys[0])
check("window moved -> marks follow it", res.get("ok") and shown[-1][4] == (100, 50, 2020, 1130)
      and shown[-1][1] >= 100, str(shown[-1][1:]))
# развёрнутое окно: рамка заходит за край экрана, снимок обрезан по экрану
snap.screen, snap.win = (0, 0, 1280, 720), (-8, -8, 1288, 728)
tutor.wincapture.window_rect = lambda h: (-8, -8, 1288, 728)
res = tutor.Api.show_marks(api, keys[0])
check("maximized window: marks shown, not 'resized'", res.get("ok") and shown[-1][4] == (-8, -8, 1288, 728)
      and shown[-1][1] >= 0, str(res) + str(shown[-1][1:]))
tutor.wincapture.window_rect = lambda h: (92, 42, 1388, 778)
res = tutor.Api.show_marks(api, keys[0])
check("cropped snapshot follows the moved window", res.get("ok") and shown[-1][1] >= 100, str(shown[-1][1:]))
tutor.wincapture.window_rect = lambda h: (-8, -8, 1000, 728)
check("real resize still explained", "поменяло размер" in tutor.Api.show_marks(api, keys[0]).get("error", ""))
snap.screen, snap.win = rect, None
tutor.wincapture.user32 = types.SimpleNamespace(IsWindow=lambda h: True, IsIconic=lambda h: True)
check("minimized window explained", "не видно" in tutor.Api.show_marks(api, keys[0]).get("error", ""))

# ------------------------------------------------------------------ живые пометки: очередь и кадры
LIVE_MARKS = '''<g data-n="2"><rect x="700" y="300" width="240" height="40" fill="#ff3b6b" fill-opacity="0.15" stroke="#ff3b6b" stroke-width="3"/>
<path d="M 500 420 L 690 330" stroke="#ff3b6b" stroke-width="4" fill="none"/><path d="M 690 330 L 670 332 L 680 348 Z" fill="#ff3b6b"/>
<circle cx="960" cy="300" r="16" fill="#ff3b6b"/><text x="960" y="306" font-size="18" fill="#fff" text-anchor="middle">2</text>
<text x="360" y="450" font-size="24" fill="#ff3b6b" stroke="#ffffff" stroke-width="6" paint-order="stroke">стык обводки</text></g>
<g data-n="1"><circle cx="160" cy="180" r="26" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<circle cx="200" cy="150" r="16" fill="#ff3b6b"/><text x="200" y="156" font-size="18" fill="#fff" text-anchor="middle">1</text></g>
<line x1="100" y1="650" x2="600" y2="200" stroke="#3b82f6" stroke-width="3" stroke-dasharray="10 6"/>'''
SCR = (0, 0, 1280, 720)
la = ov.plan_marks(LIVE_MARKS, 1280, 720, SCR)
kinds = [(u.kind, u.n, u.badge) for u in la.seq]
check("live: badge circle and digit are one popping mark", ("pop", 1, 1) in kinds and ("pop", 2, 2) in kinds
      and sum(1 for u in la.seq if u.badge) == 2, str(kinds))
check("live: unnumbered first, then point 1, then point 2 (even if written in another order)",
      [u.n for u in la.seq] == sorted([u.n for u in la.seq], key=lambda n: (n is not None, n or 0))
      and la.seq[0].n is None and la.seq[-1].n == 2, str([u.n for u in la.seq]))
rels = [u.rel for u in la.seq]
check("live: each mark starts after the previous, the whole queue within the cap",
      rels == sorted(rels) and rels[-1] <= ov.CASCADE_MAX_S + 1e-9, str(rels))
line_u = next(u for u in la.seq if u.kind == "stroke" and u.n == 2 and u.ops[0].tag == "path")
head_u = next(u for u in la.seq if u.kind == "pop" and u.badge is None)
check("live: arrowhead pops when the line reaches it, even in a squeezed queue",
      abs(head_u.rel - (line_u.rel + 0.9 * line_u.dur)) < 0.05, f"{head_u.rel} vs {line_u.rel} + {line_u.dur}")
dashed_u = next(u for u in la.seq if u.period)
check("live: dashed line keeps running for a while after it is drawn", dashed_u.period == 16
      and 1.5 < dashed_u.ants_s < 3.5, str((dashed_u.period, dashed_u.ants_s)))
T0 = 100.0
la.start(T0)
f0 = la.frame(T0)
check("live: at the very start nothing is visible yet", f0 is not None and ink(f0) == 0 and f0.size == (la.w, la.h))
inks = []
for k in range(1, 9):
    fr = la.frame(T0 + k * 0.25)
    inks.append(ink(fr) if fr is not None else inks[-1])
check("live: the drawing grows", inks[0] > 0 and inks[-1] > inks[0] and inks[3] > inks[0], str(inks))
end = T0 + 10
fr = la.frame(end)
check("live: after everything appeared the frame is exactly the final picture",
      la.finished(end) and fr is not None and fr.tobytes() == la.final[0].tobytes())
check("live: nothing changes any more -> no new frame", la.frame(end + 0.1) is None)
ants_t = T0 + dashed_u.rel + dashed_u.dur + 0.2
lb = ov.plan_marks(LIVE_MARKS, 1280, 720, SCR)
lb.start(T0)
fa = lb.frame(ants_t)
fb = lb.frame(ants_t + 0.12)
check("live: dashes run (frames differ while the line is already drawn)", fa is not None and fb is not None
      and fa.tobytes() != fb.tobytes())
# все ждут голоса, второй пункт назван голосом, потом голос молчит
lc = ov.plan_marks(LIVE_MARKS, 1280, 720, SCR)
lc.hold({1, 2})
lc.start(T0)
lc.frame(T0 + 5)
seen = {u.n for u in lc.seq if u.done}
check("live hold: only unnumbered marks appear while the voice has not named the points", seen == {None}
      and lc.held == {1, 2}, str(seen))
lc.release({2}, T0 + 5)
lc.frame(T0 + 9)
check("live hold: point 2 still waits for point 1 (order is kept)", {u.n for u in lc.seq if u.done} == {None})
lc.release({1}, T0 + 9)
lc.frame(T0 + 9.05)
fr = lc.frame(T0 + 14)
check("live hold: after point 1 is named both come in turn", all(u.done for u in lc.seq) and lc.finished(T0 + 14))
ld = ov.plan_marks(LIVE_MARKS, 1280, 720, SCR)
ld.hold({2})
ld.start(T0)
ld.frame(T0 + ov.HOLD_MAX_S + 0.5)
ld.frame(T0 + ov.HOLD_MAX_S + 6)
check("live hold: the voice is not waited for forever", ld.held == set() and ld.finished(T0 + ov.HOLD_MAX_S + 6))
le = ov.plan_marks(LIVE_MARKS, 1280, 720, SCR)
le.hold({7})
check("live hold: numbers that are not on the picture are ignored", le.held == set())
# пошаговый показ: волна у цели
STEP_MARK = '<rect x="410" y="96" width="180" height="30" rx="4" fill="none" stroke="#ff3b6b" stroke-width="3"/>'
ls = ov.plan_marks(STEP_MARK, 1280, 720, SCR, step=True)
plain = ov.plan_marks(STEP_MARK, 1280, 720, SCR)
check("step: room for the ripple around the target", ls.ripple is not None and ls.w > plain.w and ls.h > plain.h)
ls.start(T0)
u0 = ls.seq[0]
mid = ls.frame(T0 + u0.dur + 0.3)
ring = [mid.getpixel((xx, int(111 - ls.y)))[3] for xx in range(0, int(410 - ls.x - 4))]
check("step: a ring is visible outside the target while the ripple runs", max(ring) > 0, str(ring))
check("step: not finished while the ripple runs", not ls.finished(T0 + u0.dur + 0.3))
fr = ls.frame(T0 + 6)
check("step: after the ripple only the target stays", ls.finished(T0 + 6) and fr is not None
      and fr.tobytes() == ls.final[0].tobytes())
# без data-n: пункт по ближайшему кружку с цифрой, подпись у рамки идёт с ней
NO_N = '''<rect x="900" y="300" width="240" height="40" fill="none" stroke="#ff3b6b" stroke-width="3"/>
<circle cx="1160" cy="300" r="16" fill="#ff3b6b"/><text x="1160" y="306" font-size="18" fill="#fff" text-anchor="middle">1</text>
<text x="880" y="290" font-size="22" fill="#ff3b6b">Stroke</text>
<circle cx="60" cy="180" r="26" fill="none" stroke="#ff3b6b" stroke-width="4"/>
<circle cx="100" cy="150" r="16" fill="#ff3b6b"/><text x="100" y="156" font-size="18" fill="#fff" text-anchor="middle">2</text>'''
ln = ov.plan_marks(NO_N, 1280, 720, SCR)
by_kind = {(u.kind, u.ops[0].tag): u.n for u in ln.seq}
check("no data-n: marks join the nearest numbered circle, the label follows its frame",
      by_kind.get(("stroke", "rect")) == 1 and by_kind.get(("text", "text")) == 1
      and by_kind.get(("stroke", "circle")) == 2 and [u.n for u in ln.seq] == sorted(u.n for u in ln.seq), str(by_kind))
one = ov.plan_marks(marks, 1280, 720, rect)
check("plain marks without numbers: one queue in the order of the answer",
      all(u.n is None for u in one.seq) and [u.order for u in one.seq] == sorted(u.order for u in one.seq))
check("nothing to draw -> no animation", ov.plan_marks("", 100, 100, (0, 0, 100, 100)) is None)
t_build = time.perf_counter()
ov.plan_marks(LIVE_MARKS, 1280, 720, (0, 0, 1920, 1080))
check("building live marks is quick", time.perf_counter() - t_build < 2.0)

# ------------------------------------------------------------------ окно Windows на подделке
# Настоящего Windows здесь нет: user32 и gdi32 подменены, а сообщения окна
# прокручиваются вручную. Так проверяется код ветки для Windows: имена, порядок
# вызовов, скрытие по таймеру и движение вслед за окном программы.
import ctypes  # noqa: E402
import time  # noqa: E402
from ctypes import wintypes  # noqa: E402


class _WC(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", ctypes.c_void_p)]


class _BIH(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


class _BF(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class _SZ(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class FakeU:
    def __init__(self):
        self.msgs, self.painted, self.visible, self.proc = [], [], False, None
        self.target = (1920, 0, 3840, 1080)
        self.alive = True
        self.classes, self.keys, self.esc_free, self.esc_down = [], [], True, 0

    def RegisterClassExW(self, ref):
        return 1

    def CreateWindowExW(self, ex, cls, title, style, *a):
        self.ex = ex
        self.classes.append(cls)
        return 77

    def RegisterHotKey(self, hwnd, n, mods, vk):
        if self.esc_free:
            self.keys.append(vk)
        return self.esc_free

    def UnregisterHotKey(self, hwnd, n):
        self.keys.pop()
        return 1

    def GetAsyncKeyState(self, vk):
        was, self.esc_down = self.esc_down, 0
        return was

    def SetTimer(self, *a):
        self.timers = getattr(self, "timers", []) + [a[1:3]]
        return 1

    def KillTimer(self, *a):
        self.killed = getattr(self, "killed", 0) + 1
        return 1

    def SetWindowDisplayAffinity(self, hwnd, mode):
        self.affinity = mode
        return 1

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.msgs.append(msg)
        return 1

    def GetMessageW(self, ref, *a):        # окно живёт, пока тест не скажет иначе
        while self.alive:
            if self.msgs:
                m = self.msgs.pop(0)
                ref._obj.message, ref._obj.wParam = m if isinstance(m, tuple) else (m, 0)
                return 1
            time.sleep(0.01)
        return 0

    def TranslateMessage(self, ref):
        return 0

    def DispatchMessageW(self, ref):
        return ov._loop_proc_for_test(77, ref._obj.message, ref._obj.wParam or 0, 0)

    def DefWindowProcW(self, *a):
        return 0

    def GetDC(self, h):
        return 5

    def ReleaseDC(self, *a):
        return 1

    def UpdateLayeredWindow(self, hwnd, dc, pt, size, mem, ptsrc, key, blend, flags):
        self.painted.append((pt._obj.x, pt._obj.y, size._obj.cx, size._obj.cy, blend._obj.AlphaFormat,
                             blend._obj.SourceConstantAlpha))
        return 1

    def ShowWindow(self, hwnd, cmd):
        self.visible = cmd != 0
        return 1

    def SetWindowPos(self, *a):
        return 1

    def IsWindow(self, h):
        return True

    def IsIconic(self, h):
        return False

    def IsWindowVisible(self, h):
        return True


class FakeG:
    def __init__(self):
        self.buf = None

    def CreateCompatibleDC(self, dc):
        return 6

    def CreateDIBSection(self, dc, bmi, usage, bits_ref, sect, off):
        b = bmi._obj
        self.buf = ctypes.create_string_buffer(abs(b.biWidth * b.biHeight) * 4)
        bits_ref._obj.value = ctypes.addressof(self.buf)
        return 9

    def SelectObject(self, *a):
        return 1

    def DeleteObject(self, *a):
        return 1

    def DeleteDC(self, *a):
        return 1


fu, fg = FakeU(), FakeG()
ov.IS_WINDOWS = True
ov.ctypes, ov.wintypes = ctypes, wintypes
ov.user32, ov.gdi32 = fu, fg
ov.kernel32 = types.SimpleNamespace(GetModuleHandleW=lambda n: 1)
ov.WNDCLASSEXW, ov.BITMAPINFOHEADER, ov.BLENDFUNCTION, ov.SIZE = _WC, _BIH, _BF, _SZ
_procs = {}


def _wndproc_factory(fn):   # вместо WINFUNCTYPE: запоминаем функцию окна
    _procs["fn"] = fn
    return None


ov.WNDPROC = _wndproc_factory
ov._loop_proc_for_test = lambda *a: _procs["fn"](*a)
ov.time.monotonic = time.monotonic

win = ov.ScreenOverlay(rect_of=lambda h: fu.target)
hidden_events = []
win.on_hidden = lambda: hidden_events.append(1)
img, x0, y0 = ov.render_marks(marks, 1280, 720, fu.target)
win.show(img, x0, y0, 555, fu.target, 0.6)
time.sleep(0.2)
check("win: click-through, topmost, no taskbar, no focus",
      fu.ex & ov.WS_EX_TRANSPARENT and fu.ex & ov.WS_EX_TOPMOST and fu.ex & ov.WS_EX_TOOLWINDOW
      and fu.ex & ov.WS_EX_NOACTIVATE and fu.ex & ov.WS_EX_LAYERED)
check("win: painted at the marks place with per-pixel alpha",
      fu.painted and fu.painted[-1][:4] == (x0, y0, img.size[0], img.size[1]) and fu.painted[-1][4] == 1, str(fu.painted))
check("win: shown", fu.visible and win.visible)
check("win: marks window kept out of screen captures", win.capture_safe and fu.affinity == ov.WDA_EXCLUDEFROMCAPTURE)
check("win: picture bytes copied", fg.buf is not None and any(fg.buf.raw[3::4]))
fu.target = (1820, 100, 3740, 1180)          # окно Illustrator сдвинули
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("win: follows the moved window", fu.painted[-1][:2] == (x0 - 100, y0 + 100), str(fu.painted[-1]))
fu.target = (1820, 100, 3000, 900)           # и поменяли размер
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("win: hides when the window is resized", not fu.visible and not win.visible and hidden_events == [1])
win.show(img, x0, y0, 555, fu.target, 0.3)
time.sleep(0.5)
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("win: hides itself after the given seconds", not fu.visible and hidden_events == [1, 1])
win.show(img, x0, y0, None, None, 0)
time.sleep(0.2)
win.hide(wait=True)
check("win: hide on request, no 'hidden by itself' event", not fu.visible and hidden_events == [1, 1])

# анимация: таймер 2 здесь сам не тикает, поэтому шаги вызываем вручную в потоке окна
tgt = (1920, 0, 3840, 1080)
fu.target = tgt
img3, x3, y3 = ov.render_marks(marks, 1280, 720, tgt)
fu.painted.clear()
win.show(img3, x3, y3, 555, tgt, 0, anim="fade")
time.sleep(0.2)
check("fade: starts see-through, animation timer started",
      fu.painted and fu.painted[0][5] == 255 // ov.FADE_STEPS and (ov.ANIM_TIMER, ov.FADE_MS) in fu.timers, str(fu.painted))
for _ in range(ov.FADE_STEPS):
    win._call(win._anim_step)
    time.sleep(0.05)
alphas = [p[5] for p in fu.painted]
check("fade: grows to full in about 0.2 s and stops", alphas == sorted(alphas) and alphas[-1] == 255
      and len(alphas) == ov.FADE_STEPS and win._anim is None, str(alphas))
fr = ov.render_marks_frames(marks, 1280, 720, tgt)
fu.painted.clear()
win.show(img3, x3, y3, 555, tgt, 0, anim="draw", frames=fr)
time.sleep(0.2)
for _ in range(len(fr)):
    win._call(win._anim_step)
    time.sleep(0.03)
check("draw: every frame, then the full picture, all opaque", len(fu.painted) == len(fr) + 1
      and all(p[5] == 255 for p in fu.painted) and win._anim is None, str(len(fu.painted)))
win.show(img3, x3, y3, 555, tgt, 0, anim="fade")
time.sleep(0.2)
win.hide(wait=True)
check("hide stops the animation", win._anim is None and not fu.visible)

# живые пометки: кадры просит окно, шаги таймера вызываем вручную, время идёт настоящее
lw = ov.plan_marks(LIVE_MARKS, 1280, 720, tgt)
limg, lx, ly = lw.final
fu.painted.clear()
fu.timers = []
win.show(limg, lx, ly, 555, tgt, 0, anim="live", live=lw)
time.sleep(0.2)
check("live: first frame painted where the animation lives, live timer started",
      fu.painted and fu.painted[0][:4] == (lw.x, lw.y, lw.w, lw.h) and (ov.ANIM_TIMER, ov.LIVE_MS) in fu.timers
      and win._anim and win._anim["kind"] == "live", str(fu.painted[:1]))
deadline = time.monotonic() + 8
while win._anim is not None and time.monotonic() < deadline:
    win._call(win._anim_step)
    time.sleep(0.04)
check("live: plays to the end, then the final picture, timer stopped", win._anim is None
      and len(fu.painted) > 10 and fu.painted[-1][:4] == (lx, ly, limg.size[0], limg.size[1]), str(len(fu.painted)))
# голос: пункт 2 ждёт; release из потока репетитора доходит до анимации
lw2 = ov.plan_marks(LIVE_MARKS, 1280, 720, tgt)
lw2.hold({2})
win.show(lw2.final[0], lw2.final[1], lw2.final[2], 555, tgt, 0, anim="live", live=lw2)
time.sleep(0.15)
win.release([2])
time.sleep(0.15)
check("live: release from another thread reaches the animation", lw2.held == set())
lw3 = ov.plan_marks(LIVE_MARKS, 1280, 720, tgt)
lw3.hold({1, 2})
win.show(lw3.final[0], lw3.final[1], lw3.final[2], 555, tgt, 0, anim="live", live=lw3)
time.sleep(0.15)
win.release_all()
time.sleep(0.15)
check("live: release_all lets everything come", lw3.held == set())
# время показа считается с момента, когда всё появилось
lw4 = ov.plan_marks(STEP_MARK, 1280, 720, tgt)
win.show(lw4.final[0], lw4.final[1], lw4.final[2], 555, tgt, 30, anim="live", live=lw4)
time.sleep(0.15)
while win._anim is not None and time.monotonic() < deadline + 8:
    win._call(win._anim_step)
    time.sleep(0.04)
check("live: the 'hide after' time starts when everything has appeared",
      win._shown and win._shown[5] >= time.monotonic() + 29, str(win._shown and win._shown[5] - time.monotonic()))
# что-то сломалось в кадре: пометки остаются целиком, анимация останавливается
lw5 = ov.plan_marks(LIVE_MARKS, 1280, 720, tgt)
win.show(lw5.final[0], lw5.final[1], lw5.final[2], 555, tgt, 0, anim="live", live=lw5)
time.sleep(0.15)
lw5.frame = lambda now: 1 / 0
fu.painted.clear()
win._call(win._anim_step)
time.sleep(0.15)
check("live: a broken frame falls back to the whole picture", win._anim is None and fu.painted
      and fu.painted[-1][:2] == (lw5.final[1], lw5.final[2]))
# окно программы сдвинули посреди анимации: сразу всё целиком на новом месте
lw6 = ov.plan_marks(LIVE_MARKS, 1280, 720, tgt)
win.show(lw6.final[0], lw6.final[1], lw6.final[2], 555, tgt, 0, anim="live", live=lw6)
time.sleep(0.15)
fu.target = (tgt[0] + 40, tgt[1] + 30, tgt[2] + 40, tgt[3] + 30)
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("live: window moved mid-animation -> whole picture at the new place", win._anim is None
      and fu.painted[-1][:2] == (lw6.final[1] + 40, lw6.final[2] + 30), str(fu.painted[-1]))
fu.target = tgt
# перевод страницы закрыл бы собой репетитора: картинка встаёт под его окно и остаётся там
placed, real_place = [], getattr(fu, "SetWindowPos", None)
fu.SetWindowPos = lambda hwnd, after, *a: placed.append(after) or 1
win.show(img3, x3, y3, 555, tgt, 0, under=777)
time.sleep(0.2)
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("a picture under the program's window: placed there and kept there", placed[:2] == [777, 777] and ov.HWND_TOPMOST not in placed, str(placed))
placed.clear()
win.show(img3, x3, y3, 555, tgt, 0)
time.sleep(0.2)
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("usual marks are above everything, as before", placed == [ov.HWND_TOPMOST], str(placed))
if real_place:
    fu.SetWindowPos = real_place

# перевод убирается клавишей Esc: пока он на экране, клавиша наша, и окошко под ним вместе с ним не закроется
told = []
win.on_esc = lambda: told.append("esc")
win.on_hidden = lambda: told.append("hidden")
check("usual marks leave Esc to the program", fu.keys == [])
win.show(img3, x3, y3, 555, tgt, 0, esc=True)
time.sleep(0.2)
check("a translation takes Esc while it is on the screen", fu.keys == [ov.VK_ESCAPE] and win.visible)
win.show(img3, x3, y3, 555, tgt, 0, esc=True)
time.sleep(0.2)
check("shown again: taken once", fu.keys == [ov.VK_ESCAPE])
fu.msgs.append((ov.WM_HOTKEY, ov.ESC_KEY))
time.sleep(0.2)
check("Esc: it is gone, the program is told, the key is free again", told == ["esc", "hidden"] and not win.visible and not fu.visible and fu.keys == [], str((told, fu.keys)))
win.show(img3, x3, y3, 555, tgt, 0, esc=True)
time.sleep(0.2)
win.hide(wait=True)
check("hidden otherwise: the key is free, nobody pressed Esc", told == ["esc", "hidden"] and fu.keys == [])
fu.esc_free = False
fu.esc_down = 1                              # нажали раньше: не считается
win.show(img3, x3, y3, 555, tgt, 0, esc=True)
time.sleep(0.2)
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("another program holds Esc: we only watch for it", win.visible and fu.keys == [] and told == ["esc", "hidden"])
fu.esc_down = -32767
fu.msgs.append(ov.WM_TIMER)
time.sleep(0.2)
check("and still go away", not win.visible and told == ["esc", "hidden"] * 2, str(told))
fu.esc_free = True
win.show(img3, x3, y3, 555, tgt, 0)
time.sleep(0.2)
paint, ov.ScreenOverlay._paint = ov.ScreenOverlay._paint, lambda self, *a: False
win.show(img3, x3, y3, 555, tgt, 0, esc=True)
time.sleep(0.2)
check("could not draw: the key is not kept", fu.keys == [])
ov.ScreenOverlay._paint = paint
win.hide(wait=True)
other = ov.ScreenOverlay()
other.prepare()
check("every window has its own class: otherwise Windows gives all messages to the first one", len(fu.classes) == 2 and fu.classes[0] != fu.classes[1], str(fu.classes))
fu.alive = False

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
