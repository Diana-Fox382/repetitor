"""Пометки поверх экрана: рисование SVG через Pillow, привязка к снимку, показ из репетитора."""
import shutil
import sys
import tempfile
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
shown, shown_kw = [], []
fake_overlay = types.SimpleNamespace(available=True, visible=False,
                                     show=lambda *a, **k: shown.append(a) or shown_kw.append(k),
                                     hide=lambda wait=False: None)
api = types.SimpleNamespace(_overlay=fake_overlay, _cfg={"screen_marks_seconds": 20})
tutor.wincapture.IS_WINDOWS = False      # окно не проверяем: под Linux его нет
res = tutor.Api.show_marks(api, keys[0])
check("show_marks draws and shows", res == {"ok": True, "seconds": 20.0} and shown
      and shown[-1][3] == 555 and shown[-1][4] == rect and shown[-1][5] == 20.0, str(res))
check("marks fade in by default", shown_kw[-1] == {"anim": "fade", "frames": None}, str(shown_kw[-1]))
tutor.Api.show_marks(api, keys[0], "draw")
check("step answers get draw-on frames", shown_kw[-1]["anim"] == "draw" and len(shown_kw[-1]["frames"]) == ov.DRAW_FRAMES - 1)
api._cfg["marks_animation"] = False
tutor.Api.show_marks(api, keys[0], "draw")
check("animation off in settings: shown at once", shown_kw[-1] == {"anim": None, "frames": None}, str(shown_kw[-1]))
api._cfg["marks_animation"] = True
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

    def RegisterClassExW(self, ref):
        return 1

    def CreateWindowExW(self, ex, cls, title, style, *a):
        self.ex = ex
        return 77

    def SetTimer(self, *a):
        self.timers = getattr(self, "timers", []) + [a[1:3]]
        return 1

    def KillTimer(self, *a):
        self.killed = getattr(self, "killed", 0) + 1
        return 1

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.msgs.append(msg)
        return 1

    def GetMessageW(self, ref, *a):        # окно живёт, пока тест не скажет иначе
        while self.alive:
            if self.msgs:
                ref._obj.message = self.msgs.pop(0)
                return 1
            time.sleep(0.01)
        return 0

    def TranslateMessage(self, ref):
        return 0

    def DispatchMessageW(self, ref):
        return ov._loop_proc_for_test(77, ref._obj.message, 0, 0)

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
fu.alive = False

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
