"""Где окно появляется: несколько мониторов с разным масштабом, сохранённое место, самопочинка по F9."""
import json
import shutil
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_window_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log",
                                                         ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))

import tutor  # noqa: E402
import wincapture as wc  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


# ------------------------------------------------------------------ чистая геометрия
# Похоже на три монитора: основной 4K со 150 % посередине, по бокам Full HD со 100 %.
# Координаты в настоящих пикселях, как их отдаёт Windows.
MAIN = {"rect": (0, 0, 3840, 2160), "work": (0, 0, 3840, 2112), "scale": 1.5}
LEFT = {"rect": (-1920, 600, 0, 1680), "work": (-1920, 600, 0, 1640), "scale": 1.0}
RIGHT = {"rect": (3840, 0, 5760, 1080), "work": (3840, 0, 5760, 1040), "scale": 1.0}
WORKS = [m["work"] for m in (MAIN, LEFT, RIGHT)]

check("fully on a monitor is visible", wc.title_bar_visible((100, 100, 800, 1300), WORKS))
check("right of everything is lost", not wc.title_bar_visible((6000, 300, 6720, 1500), WORKS))
check("in the gap under the right monitor is lost", not wc.title_bar_visible((4000, 1200, 4720, 2000), WORKS))
check("title bar above the left monitor is lost", not wc.title_bar_visible((-1500, 100, -800, 1300), WORKS))
check("half off the edge but title bar grabbable", wc.title_bar_visible((3500, 200, 4220, 1400), WORKS))
check("sliver of 50 px is not enough", not wc.title_bar_visible((3790, 200, 4510, 1400), [MAIN["work"]]))
check("tiny or broken rect is lost", not wc.title_bar_visible((10, 10, 20, 20), WORKS))

r = wc.default_window_rect((0, 0, 1920, 1040), 1.0, 480, 800)
check("default on Full HD: right side, centred", r == (1416, 120, 1896, 920), str(r))
r = wc.default_window_rect(MAIN["work"], 1.5, 480, 800)
check("default on 4K at 150 %: scaled size", r == (3084, 456, 3804, 1656), str(r))
r = wc.default_window_rect((0, 0, 1366, 728), 1.0, 480, 800)
check("small screen: height fits the work area", r[3] - r[1] == 680 and r[1] >= 0 and r[3] <= 728, str(r))
r = wc.default_window_rect((-1920, 600, 0, 1640), 1.0, 480, 800)
check("monitor left of the main one: negative x", r[0] < 0 and r[2] <= 0 and wc.title_bar_visible(r, WORKS), str(r))

# Как считал раньше pywebview: размеры экрана в настоящих пикселях, но место окна
# умножал на масштаб. Основной монитор крайний справа, и окно улетало в пустоту.
MAIN2 = {"rect": (0, 0, 2560, 1440), "work": (0, 0, 2560, 1392), "scale": 1.25}
LEFT2 = {"rect": (-1920, 0, 0, 1080), "work": (-1920, 0, 0, 1040), "scale": 1.0}
LEFT3 = {"rect": (-3840, 0, -1920, 1080), "work": (-3840, 0, -1920, 1040), "scale": 1.0}
works2 = [m["work"] for m in (MAIN2, LEFT2, LEFT3)]
old_x, old_y = 2560 - 480 - 24, (1440 - 800) // 2
s = 1.25
old_rect = (int(old_x * s), int(old_y * s), int(old_x * s) + int(480 * s), int(old_y * s) + int(800 * s))
check("old pywebview maths really lost the window", not wc.title_bar_visible(old_rect, works2), str(old_rect))
new_rect = wc.plan_window_rect(None, works2, MAIN2["work"], 1.25, (480, 800))
check("new placement is on the cursor monitor", wc.title_bar_visible(new_rect, works2)
      and new_rect[2] <= 2560 and new_rect[0] >= 0, str(new_rect))
saved = (-1800, 100, -1300, 900)
check("visible saved place is kept", wc.plan_window_rect(saved, works2, MAIN2["work"], 1.25, (480, 800)) == saved)
gone = (-1800, 100, -1300, 900)  # этот монитор отключили
check("saved place on an unplugged monitor -> cursor monitor",
      wc.plan_window_rect(gone, [MAIN2["work"]], MAIN2["work"], 1.25, (480, 800)) == new_rect)

# ------------------------------------------------------------------ вызовы Windows на подделке
# Настоящих мониторов здесь нет, поэтому user32 и shcore подменены. Так проверяется,
# что код ветки для Windows вообще исполняется: имена, структуры, порядок вызовов.
import ctypes  # noqa: E402
from ctypes import wintypes  # noqa: E402


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


FAKE_MONS = {11: (MAIN, True, 144), 12: (LEFT, False, 96), 13: (RIGHT, False, 96)}


def _set_rect(dst, r):
    dst.left, dst.top, dst.right, dst.bottom = r


class FakeUser32:
    def __init__(self):
        self.cursor = (500, 500)
        self.moves = []
        self.win = (6000, 300, 6720, 1500)
        self.iconic = self.zoomed = False

    def EnumDisplayMonitors(self, hdc, clip, proc, lparam):
        for h in FAKE_MONS:
            proc(h, None, None, 0)
        return 1

    def GetMonitorInfoW(self, hmon, ref):
        mi = ref._obj
        m, primary, _ = FAKE_MONS[hmon]
        _set_rect(mi.rcMonitor, m["rect"])
        _set_rect(mi.rcWork, m["work"])
        mi.dwFlags = 1 if primary else 0
        return 1

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.cursor
        return 1

    def MonitorFromPoint(self, pt, flags):
        for h, (m, _, _) in FAKE_MONS.items():
            l, t, r, b = m["rect"]
            if l <= pt.x < r and t <= pt.y < b:
                return h
        return 11

    def SetWindowPos(self, hwnd, after, x, y, cx, cy, flags):
        self.moves.append((hwnd, (x, y, x + cx, y + cy), flags))
        self.win = (x, y, x + cx, y + cy)
        return 1

    def GetWindowRect(self, hwnd, ref):
        _set_rect(ref._obj, self.win)
        return 1

    def IsIconic(self, hwnd):
        return self.iconic

    def IsZoomed(self, hwnd):
        return self.zoomed


class FakeShcore:
    def GetDpiForMonitor(self, hmon, kind, rx, ry):
        rx._obj.value = ry._obj.value = FAKE_MONS[hmon][2]
        return 0


u = FakeUser32()
wc.IS_WINDOWS, wc.user32, wc.shcore, wc.dwmapi, wc.wintypes = True, u, FakeShcore(), None, wintypes
wc.MONITORINFO = MONITORINFO
wc.MONITORENUMPROC = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)

mons = wc.monitors()
check("win32: three monitors with work areas and scale",
      [(m["work"], m["primary"], m["scale"]) for m in mons]
      == [(MAIN["work"], True, 1.5), (LEFT["work"], False, 1.0), (RIGHT["work"], False, 1.0)], str(mons))
u.cursor = (-1000, 1000)
check("win32: cursor area is the left monitor", wc.cursor_work_area() == (LEFT["work"], 1.0))
r = wc.place_window(7, None, (480, 800))
check("win32: first start goes to the mouse monitor", r == wc.default_window_rect(LEFT["work"], 1.0, 480, 800)
      and u.moves[-1] == (7, r, wc.SWP_NOZORDER | wc.SWP_NOACTIVATE), str(u.moves[-1:]))
u.cursor = (2000, 1000)
r = wc.place_window(7, (6000, 300, 6720, 1500), (480, 800))
check("win32: lost saved place -> 4K monitor at 150 %", r == (3084, 456, 3804, 1656), str(r))
r = wc.place_window(7, (4000, 100, 4500, 900), (480, 800))
check("win32: visible saved place on the right monitor kept", r == (4000, 100, 4500, 900))
u.win = (6000, 300, 6720, 1500)
n = len(u.moves)
check("win32: lost window is brought back", wc.ensure_on_screen(7, (480, 800)) is True
      and u.moves[-1][2] & wc.SWP_ASYNCWINDOWPOS and wc.title_bar_visible(u.win, WORKS), str(u.moves[n:]))
n = len(u.moves)
check("win32: visible window left alone", wc.ensure_on_screen(7, (480, 800)) is False and len(u.moves) == n)
u.zoomed = True
check("win32: maximized window not saved", wc.window_normal_rect(7) is None)
u.zoomed = False
check("win32: normal window rect saved", wc.window_normal_rect(7) == u.win)
u.iconic = True
check("win32: minimized window left alone", wc.ensure_on_screen(7, (480, 800)) is False)
u.iconic = False
orig_info = u.GetMonitorInfoW
u.GetMonitorInfoW = lambda hmon, ref: 0 if hmon == 12 else orig_info(hmon, ref)  # про один монитор Windows молчит
u.cursor = (-1000, 1000)
r = wc.place_window(7, None, (480, 800))
check("win32: silent monitor -> main monitor instead of a 1-pixel window",
      r == wc.default_window_rect(MAIN["work"], 1.5, 480, 800), str(r))
u.GetMonitorInfoW = orig_info

# ------------------------------------------------------------------ запоминание места
state = tutor.STATE_PATH
for content, want, name in (
        ('{"x": 5004, "y": 1020, "width": 480, "height": 800}', None, "old pywebview state ignored"),
        ('{"v": 2, "rect": [100, 120, 820, 1320]}', (100, 120, 820, 1320), "new state read"),
        ('{"v": 2, "rect": [100, 120, 150, 1320]}', None, "too narrow state ignored"),
        ('{"v": 2, "rect": [1, 2, "x", 4]}', None, "broken state ignored"),
        ('not json', None, "garbage state ignored")):
    state.write_text(content, "utf-8")
    got = tutor.load_window_state()
    check(name, got == want, str(got))
state.unlink()
check("no state file -> nothing", tutor.load_window_state() is None)
check("pywebview gets a safe corner of the main monitor",
      tutor.initial_geometry({"width": 480, "height": 800}) == (100, 100, 480, 800))

# порт страницы окна: никогда не из тех, что браузер не открывает (ERR_UNSAFE_PORT)
import socket  # noqa: E402
ports = [tutor.safe_port() for _ in range(40)]
check("page port: free, from the upper range, never one the browser refuses",
      all(p and p > 1024 and p not in tutor.UNSAFE_PORTS for p in ports), str(ports[:8]))
with socket.socket() as busy:  # порт и правда свободен: его можно занять
    busy.bind(("127.0.0.1", ports[0]))
    check("the port is really free", busy.getsockname()[1] == ports[0])
check("6697 (IRC, the one that broke the page) and 6667 are in the refused list",
      {6697, 6667, 5060, 10080} <= tutor.UNSAFE_PORTS)
check("the upper range has no refused ports at all", not any(p in tutor.UNSAFE_PORTS for p in tutor.SAFE_PORTS))
offered = iter([6697, None, 6667, 51234])  # система «дала» запрещённый порт, потом занятые, потом нормальный
check("a refused or busy port is skipped", tutor.safe_port(bind=lambda port: next(offered)) == 51234)
check("nothing free at all: pywebview chooses as before", tutor.safe_port(bind=lambda port: None) is None)


# ------------------------------------------------------------------ подключение к окну
calls = []
wc.IS_WINDOWS = True
wc.place_window = lambda hwnd, saved, size, from_other_thread=False: calls.append(("place", hwnd, saved, size)) or (0, 0, 1, 1)
wc.find_own_window = lambda title: 77
api = types.SimpleNamespace(_own_hwnd=None, _cfg={"width": 500, "height": 820}, _window_size=None,
                            _apply_chrome=lambda: calls.append(("chrome",)), _frame_custom=False, _maxed=False,
                            _normal_rect=None)
api._window_size = lambda: tutor.Api._window_size(api)


class Handle:
    def ToInt64(self):
        return 4242


good = types.SimpleNamespace(native=types.SimpleNamespace(Handle=Handle()))
state.write_text('{"v": 2, "rect": [10, 20, 530, 840]}', "utf-8")
tutor.Api._before_show(api, good)
check("before show: window handle from WinForms", api._own_hwnd == 4242)
places = [c for c in calls if c[0] == "place"]
check("before show: placed with saved rect and config size",
      places[-1] == ("place", 4242, (10, 20, 530, 840), (500, 820)), str(places[-1:]))
check("before show: title bar colored after placing", calls[-1] == ("chrome",), str(calls[-2:]))
bad = types.SimpleNamespace(native=None)
api._own_hwnd = None
tutor.Api._before_show(api, bad)
check("before show: falls back to finding the window",
      api._own_hwnd == 77 and [c for c in calls if c[0] == "place"][-1][1] == 77)
wc.place_window = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
tutor.Api._before_show(api, good)
check("before show: errors do not stop the start", api._own_hwnd == 4242)

wc.window_normal_rect = lambda hwnd: (300, 200, 800, 1000) if hwnd == 4242 else None
api._own = lambda: tutor.Api._own(api)
api._save_chat = lambda: None  # история разговоров здесь не проверяется
api._pomo = types.SimpleNamespace(close=lambda: None)  # и таймер тоже
api._eye = types.SimpleNamespace(hide=lambda: None)
tutor.Api._on_closing(api)
check("closing: saved in screen pixels", json.loads(state.read_text("utf-8")) == {"v": 2, "rect": [300, 200, 800, 1000]})
wc.window_normal_rect = lambda hwnd: None  # свёрнуто или развёрнуто
tutor.Api._on_closing(api)
check("closing minimized: previous place kept", tutor.load_window_state() == (300, 200, 800, 1000))
api._maxed, api._normal_rect = True, (40, 50, 560, 900)
wc.window_normal_rect = lambda hwnd: (0, 0, 1920, 1040)  # развёрнуто своей кнопкой: окно на весь экран
tutor.Api._on_closing(api)
check("closing maximized by own button: place before it saved", tutor.load_window_state() == (40, 50, 560, 900))
api._maxed, api._normal_rect = False, None

# окно без рамки: перед показом ему дают кнопку на панели задач и круглые углы
orig_prepare = tutor.winframe.prepare
prepared = []
tutor.winframe.prepare = lambda hwnd: prepared.append(hwnd)
wc.place_window = lambda hwnd, saved, size, from_other_thread=False: (0, 0, 1, 1)
api._frame_custom = True
tutor.Api._before_show(api, good)
check("before show: frameless window prepared", prepared == [4242], str(prepared))
api._frame_custom = False
tutor.Api._before_show(api, good)
check("before show: framed window left alone", prepared == [4242])
tutor.winframe.prepare = orig_prepare

order = []
wc.ensure_on_screen = lambda hwnd, size: order.append(("ensure", hwnd, size)) or True
wc.focus_window = lambda hwnd: order.append(("focus", hwnd))
rec = types.SimpleNamespace(public=lambda: {"id": "x"})
js = []
hk = types.SimpleNamespace(_capture_lock=threading.Lock(), _capture=lambda target, popup=None: rec,
                           _work_target=lambda: (None, None), _next_step=None, _busy=False,
                           _own=lambda: 4242, _window_size=lambda: (500, 820), _js=lambda *a: js.append(a), _folded=False,
                           _cfg={"auto_send": False})
tutor.Api._hotkey_worker(hk)
check("F9: lost window is brought back before focusing",
      order == [("ensure", 4242, (500, 820)), ("focus", 4242)], str(order))
check("F9: snapshot still attached", js and js[0][0] == "addAttachment")
order.clear()
js.clear()
hk._next_step = "Открой меню File"
tutor.Api._hotkey_worker(hk)
check("F9 during step-by-step: snapshot goes on without taking focus (menu stays open)",
      js and js[0][0] == "nextShot" and js[0][2] == "Открой меню File" and ("focus", 4242) not in order, str(js))
js.clear()
hk._busy = True
tutor.Api._hotkey_worker(hk)
check("F9 while answering: plain attachment", js and js[0][0] == "addAttachment")

# ------------------------------------------------------------------ какое окно снимать
def info(hwnd, w=1600, h=1000, cls="illustrator", title="Adobe Illustrator", ex=0, own=False, visible=True):
    return {"hwnd": hwnd, "cls": cls, "title": title, "rect": (0, 0, w, h), "exstyle": ex,
            "visible": visible, "iconic": False, "own": own}


main = info(10)
panel = info(11, 300, 500, title="Layers", ex=wc.WS_EX_TOOLWINDOW)
check("floating panel: its program window is taken", wc.pick_work_window(panel, main, None) == 10)
check("main window itself", wc.pick_work_window(main, main, 77) == 10)
taskbar = info(12, 2560, 72, cls="Shell_TrayWnd", title="")
check("taskbar is never the work window", wc.pick_work_window(taskbar, taskbar, 10) == 10)
tiny = info(13, 150, 40, title="подсказка")
check("tiny popup without a big owner: last work window", wc.pick_work_window(tiny, tiny, 10) == 10)
own = info(14, own=True)
check("own window: last work window", wc.pick_work_window(own, own, 10) == 10)
check("nothing known: nothing", wc.pick_work_window(None, None, None) is None)
mon = (0, 0, 2560, 1600)
r, label, is_win = wc.plan_capture((100, 50, 1700, 1500), None, mon, "window", "Adobe Illustrator")
check("window mode: the window", r == (100, 50, 1700, 1500) and is_win and "Adobe Illustrator" in label)
r, label, is_win = wc.plan_capture((100, 50, 1700, 1500), (1500, 400, 2100, 900), mon, "window", "Ai")
check("dialog sticking out of the window is included, marks stay put", r == (100, 50, 2100, 1500) and not is_win, str(r))
r, label, is_win = wc.plan_capture((100, 50, 1700, 1500), None, mon, "screen", "Ai")
check("screen mode: the whole display with the program", r == mon and not is_win and "экран" in label)
r, label, is_win = wc.plan_capture((100, 50, 390, 250), None, mon, "window", "Мелкое")
check("small window: taken with the screen around it", r == mon and not is_win)
r, label, is_win = wc.plan_capture(None, None, mon, "window", "")
check("no window: the screen", r == mon and label == "весь экран")

# ------------------------------------------------------------------ заголовок окна под тему
check("colorref is 0x00bbggrr", wc.colorref("#1f1648") == 0x48161F, hex(wc.colorref("#1f1648")))
check("no color means system default", wc.colorref(None) == wc.DWMWA_COLOR_DEFAULT)
attrs = dict(wc.title_bar_attrs(True, "#102030", "#ffffff", None))
check("title bar attrs", attrs == {20: 1, 35: 0x302010, 36: 0xFFFFFF, 34: wc.DWMWA_COLOR_DEFAULT}, str(attrs))
calls = []
ok = wc.set_title_bar(77, False, "#e8ebef", "#3c4250", setter=lambda a, v: calls.append((a, v)) or True)
check("title bar: all four attrs written", ok and [a for a, _ in calls] == [20, 35, 36, 34], str(calls))
check("light theme turns dark mode off", calls[0] == (20, 0), str(calls[0]))
calls.clear()
old_win10 = lambda a, v: calls.append((a, v)) or a == 19  # старая Windows 10 знает только атрибут 19
ok = wc.set_title_bar(77, True, "#1f1648", setter=old_win10)
check("old Windows 10: falls back to attribute 19", ok and calls[:2] == [(20, 1), (19, 1)], str(calls))
check("no window, nothing written", wc.set_title_bar(None, True, setter=lambda a, v: 1 / 0) is False)
for name in tutor.THEMES:
    check(f"theme {name} has title bar colors", name in tutor.THEME_CHROME and name in tutor.WINDOW_BG)
    dark, cap, text, border = tutor.THEME_CHROME[name]
    for c in (cap, text, border, tutor.WINDOW_BG[name]):
        if c:
            wc.colorref(c)
seen = []
icons = []
fake = types.SimpleNamespace(_chrome_theme=None, _cfg={"theme": "soft"}, _own=lambda: 55, _icon_theme="soft",
                             _set_icon=lambda t: icons.append(t))
orig_set, orig_win = wc.set_title_bar, wc.IS_WINDOWS
wc.set_title_bar = lambda hwnd, dark, cap, text, border: seen.append((hwnd, dark, cap)) or True
wc.IS_WINDOWS = True
try:
    tutor.Api._apply_chrome(fake)
    check("saved theme colors the title bar", seen == [(55, False, "#e8ebef")], str(seen))
    seen.clear()
    fake._apply_chrome = lambda: tutor.Api._apply_chrome(fake)
    check("preview theme in settings", tutor.Api.theme_chrome(fake, "glass") and seen == [(55, True, "#1f1648")], str(seen))
    check("unknown theme ignored", tutor.Api.theme_chrome(fake, "neon") is False and len(seen) == 1)
    check("taskbar icon follows the theme", icons == ["glass"], str(icons))
    tutor.Api.theme_chrome(fake, "glass")
    check("same theme does not reload the icon", icons == ["glass"], str(icons))
finally:
    wc.set_title_bar, wc.IS_WINDOWS = orig_set, orig_win

# ------------------------------------------------------------------ своя шапка окна: расчёты и вызовы Windows
import ctypes  # noqa: E402
import winframe as wf  # noqa: E402

check("lparam keeps negative coordinates", wf.lparam_point(-10, 20) == (0xFFF6 | (20 << 16)))
check("lparam plain", wf.lparam_point(300, 5) == (300 | (5 << 16)))
check("hit codes", wf.hit_code(None) == 2 and wf.hit_code("") == 2 and wf.hit_code("se") == 17 and wf.hit_code("N") == 12
      and wf.hit_code("zz") is None)
r = wf.drag_out_rect((100, 100, 580, 900), (0, 0, 1920, 1040), (960, 15))
check("drag out of maximized: centered under the mouse", r == (720, 0, 1200, 800), str(r))
r = wf.drag_out_rect((100, 100, 580, 900), (0, 0, 1920, 1040), (1900, 30))
check("drag out near the right edge keeps the mouse on the bar", r[0] < 1900 < r[2] and r[1] == 6, str(r))
r = wf.drag_out_rect((100, 100, 580, 900), (-1920, 0, 0, 1040), (-960, 10))
check("drag out on a left monitor", r == (-1200, 0, -720, 800), str(r))
check("good rect", wf.good_rect((0, 0, 400, 600)) and not wf.good_rect(None) and not wf.good_rect((0, 0, 10, 10)))


class FrameUser32:
    def __init__(self):
        self.log, self.down, self.swap, self.style = [], True, 0, 0x06000000
        self.inmove = True      # Windows сама ведёт перемещение (так и должно быть)
        self.moves = None       # для запасного пути: куда мышь едет, пока кнопка зажата
        self.front = 5          # какое окно сейчас впереди

    def GetSystemMetrics(self, i):
        return self.swap if i == wf.SM_SWAPBUTTON else 0

    def GetAsyncKeyState(self, vk):
        return -32768 if self.down and vk == (wf.VK_RBUTTON if self.swap else wf.VK_LBUTTON) else 0

    def GetCursorPos(self, ref):
        if self.moves:
            ref._obj.x, ref._obj.y = self.moves.pop(0)
            if not self.moves:
                self.down = False  # последняя точка: кнопку отпустили
        else:
            ref._obj.x, ref._obj.y = -50, 12
        return 1

    def GetWindowThreadProcessId(self, hwnd, pid):
        return 1

    def GetGUIThreadInfo(self, tid, ref):
        ref._obj.flags = wf.GUI_INMOVESIZE if self.inmove else 0
        return 1

    def GetDpiForWindow(self, hwnd):
        return 144

    def ReleaseCapture(self):
        self.log.append("release")
        return 1

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.log.append(("post", hwnd, msg, wp, lp))
        return 1

    def GetWindowLongW(self, hwnd, idx):
        return self.style - (1 << 32) if self.style >= 1 << 31 else self.style

    def SetWindowLongW(self, hwnd, idx, val):
        self.log.append(("style", val))
        return 0

    def SetWindowPos(self, hwnd, after, x, y, cx, cy, flags):
        self.log.append(("pos", hwnd, x, y, cx, cy, flags))
        return 1

    def MonitorFromWindow(self, hwnd, flags):
        return 9

    def GetMonitorInfoW(self, hmon, ref):
        ref._obj.rcWork.left, ref._obj.rcWork.top, ref._obj.rcWork.right, ref._obj.rcWork.bottom = -1920, 0, 0, 1040
        return 1

    def GetWindowRect(self, hwnd, ref):
        ref._obj.left, ref._obj.top, ref._obj.right, ref._obj.bottom = 10, 20, 490, 820
        return 1

    def IsIconic(self, hwnd):
        return 0

    def GetForegroundWindow(self):
        return self.front

    def FlashWindowEx(self, ref):
        i = ref._obj
        self.log.append(("flash", i.cbSize, i.hwnd, i.dwFlags, i.uCount, i.dwTimeout))
        return 0


from ctypes import wintypes  # noqa: E402


class _MI(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class _GTI(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]


class _FI(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD), ("uCount", wintypes.UINT),
                ("dwTimeout", wintypes.DWORD)]


check("not Windows: the taskbar button is left alone", wf.IS_WINDOWS or not wf.flash(77))
saved_wf = (wf.IS_WINDOWS, getattr(wf, "user32", None), getattr(wf, "wintypes", None), getattr(wf, "MONITORINFO", None),
            getattr(wf, "dwmapi", None), getattr(wf, "GUITHREADINFO", None), getattr(wf, "FLASHWINFO", None))
fu = FrameUser32()
wf.IS_WINDOWS, wf.user32, wf.wintypes, wf.MONITORINFO, wf.dwmapi, wf.GUITHREADINFO, wf.FLASHWINFO = True, fu, wintypes, _MI, None, _GTI, _FI
try:
    check("begin drag posts a title bar press", wf.begin(77) and fu.log == ["release", ("post", 77, 0xA1, 2, wf.lparam_point(-50, 12))],
          str(fu.log))
    fu.log.clear()
    check("begin resize uses the edge", wf.begin(77, "sw") and fu.log[-1][3] == 16, str(fu.log))
    fu.log.clear()
    fu.down = False
    check("button already up: nothing happens", not wf.begin(77) and fu.log == [], str(fu.log))
    fu.down, fu.swap = True, 1
    check("left-handed mouse: the main button is the right one", wf.begin(77) and fu.log[-1][0] == "post")
    fu.swap = 0
    check("unknown edge refused", not wf.begin(77, "middle"))
    fu.log.clear()
    wf.prepare(77)
    st = [x for x in fu.log if x[0] == "style"]
    check("frameless window gets minimize box and system menu", st and (st[0][1] & 0xFFFFFFFF) == 0x06000000 | 0xA0000, str(fu.log))
    fu.log.clear()
    fu.style = 0x96000000  # WS_POPUP: старший бит, значение для Windows отрицательное
    wf.prepare(77)
    st = [x for x in fu.log if x[0] == "style"]
    check("high style bit passed as a signed number", st and st[0][1] < 0 and (st[0][1] & 0xFFFFFFFF) == 0x96000000 | 0xA0000, str(st))
    fu.log.clear()
    fu.style = 0x06000000 | 0xA0000
    wf.prepare(77)
    check("style already right: not touched", not [x for x in fu.log if x[0] == "style"])
    check("work area of the window's monitor", wf.work_area(77) == (-1920, 0, 0, 1040))
    check("window rect", wf.window_rect(77) == (10, 20, 490, 820))
    fu.log.clear()
    check("flash: only the taskbar button, a few times, the window itself stays where it is", wf.flash(77)
          and fu.log == [("flash", ctypes.sizeof(_FI), 77, 2, 4, 0)], str(fu.log))
    fu.log.clear()
    fu.front = 77
    check("flash: she is already looking at the window, or there is no window", not wf.flash(77) and not wf.flash(None) and fu.log == [], str(fu.log))
    fu.log.clear()
    wf.set_rect(77, (5, 6, 405, 606))
    check("set rect", fu.log == [("pos", 77, 5, 6, 400, 600, wf.SWP_NOZORDER | wf.SWP_NOACTIVATE)], str(fu.log))

    # Api: развернуть и вернуть, перетащить развёрнутое
    fa = types.SimpleNamespace(_frame_custom=True, _maxed=False, _normal_rect=None, _own=lambda: 77,
                               _window=types.SimpleNamespace(), _on_ui=None)
    fa._on_ui = lambda fn: tutor.Api._on_ui(fa, fn)
    fa._start_frame_drag = lambda hwnd, edge: tutor.Api._start_frame_drag(fa, hwnd, edge)
    fu.log.clear()
    r = tutor.Api.win_max(fa)
    check("maximize to the work area", r == {"max": True} and fa._normal_rect == (10, 20, 490, 820)
          and fu.log[-1] == ("pos", 77, -1920, 0, 1920, 1040, wf.SWP_NOZORDER | wf.SWP_NOACTIVATE), str(fu.log))
    check("no resize while maximized", tutor.Api.win_resize(fa, "se") == {"ok": False})
    fu.log.clear()
    r = tutor.Api.win_drag(fa)
    pos = [x for x in fu.log if x[0] == "pos"]
    check("drag maximized: back to normal size under the mouse, then moved by Windows",
          r == {"ok": True, "max": False} and pos and pos[0][4:6] == (480, 800) and fu.log[-1][0] == "post", str(fu.log))
    tutor.Api.win_max(fa)
    fu.log.clear()
    r = tutor.Api.win_max(fa)
    check("restore by the button", r == {"max": False} and fu.log[-1] == ("pos", 77, 10, 20, 480, 800, wf.SWP_NOZORDER | wf.SWP_NOACTIVATE),
          str(fu.log))
    fu.log.clear()
    fu.inmove, fu.moves = False, [(500, 400), (530, 400)]
    r, end = tutor.Api.win_resize(fa, "e"), time.monotonic() + .25
    while len([x for x in fu.log if x[0] == "pos"]) < 1 and time.monotonic() < end:
        time.sleep(.005)
    check("resize starts at once and by hand: a window without the system frame is never resized by Windows itself", r == {"ok": True}
          and not [x for x in fu.log if x[0] == "post"] and [x for x in fu.log if x[0] == "pos"], str(fu.log))
    fu.down = False
    time.sleep(.05)
    fu.inmove, fu.moves = True, None
    check("drag after the button was released does nothing", tutor.Api.win_drag(fa) == {"ok": False, "max": False})

    # запасной путь: Windows не начала двигать окно, оно едет за мышью само
    check("moved rect: whole window", wf.moved_rect((0, 0, 400, 600), None, 30, -10, 380, 520) == (30, -10, 430, 590))
    check("moved rect: right edge", wf.moved_rect((0, 0, 400, 600), "e", 50, 99, 380, 520) == (0, 0, 450, 600))
    check("moved rect: corner never smaller than the minimum",
          wf.moved_rect((0, 0, 400, 600), "nw", 300, 300, 380, 520) == (20, 80, 400, 600))
    check("moved rect: bottom-left", wf.moved_rect((100, 100, 500, 700), "sw", -40, 30, 380, 520) == (60, 100, 500, 730))
    fu.inmove, fu.down = True, True
    check("fallback not needed when Windows drags", wf.follow_if_needed(77, None, (0, 0), (10, 20, 490, 820), wait=0.05) == "windows")
    fu.inmove, fu.down = False, False
    check("fallback not needed after a quick release", wf.follow_if_needed(77, None, (0, 0), (10, 20, 490, 820), wait=0.05) == "released")
    fu.log.clear()
    fu.inmove, fu.down, fu.moves = False, True, [(10, 5), (10, 5), (40, 25)]
    how = wf.follow_if_needed(77, None, (0, 0), (10, 20, 490, 820), wait=0.05, step=0.001)
    pos = [x[2:4] for x in fu.log if x[0] == "pos"]
    check("fallback moves the window after the mouse", how == "by hand" and pos == [(20, 25), (50, 45)], f"{how} {pos}")
    fu.log.clear()
    fu.down, fu.moves = True, [(-500, 0)]
    how = wf.follow_if_needed(77, "w", (0, 0), (100, 100, 700, 900), wait=0.05, step=0.001)
    pos = [x[2:6] for x in fu.log if x[0] == "pos"]
    check("fallback resize keeps the minimum size at 150 %", how == "by hand" and pos == [(-400, 100, 1100, 800)], f"{how} {pos}")
    fu.inmove, fu.moves = True, None
finally:
    wf.IS_WINDOWS, wf.user32, wf.wintypes, wf.MONITORINFO, wf.dwmapi, wf.GUITHREADINFO, wf.FLASHWINFO = saved_wf

# ------------------------------------------------------------------ запуск окна: порт страницы задаёт сама программа
seen = {}


class FakeEvents:
    def __init__(self):
        self.before_show = self.closing = self.closed = self

    def __iadd__(self, handler):
        return self


saved_start = (tutor.webview, tutor.os._exit, tutor.logging.shutdown)
tutor.webview = types.SimpleNamespace(
    create_window=lambda *a, **k: (seen.update(window=k), types.SimpleNamespace(events=FakeEvents()))[1],
    start=lambda *a, **k: seen.update(start=k))
tutor.os._exit = lambda code: seen.update(exit=code)
tutor.logging.shutdown = lambda: None
try:
    tutor.main()
finally:
    tutor.webview, tutor.os._exit, tutor.logging.shutdown = saved_start
port = seen.get("start", {}).get("http_port")
check("start: the page port is chosen by the program and is safe", bool(port) and port > 1024
      and port not in tutor.UNSAFE_PORTS, str(seen.get("start")))
check("start: the window still opens ui/index.html", seen.get("window", {}).get("url") == "ui/index.html")

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
