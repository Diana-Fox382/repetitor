"""Windows: глобальная горячая клавиша и снимки окон.

На других системах модуль тоже импортируется: горячей клавиши там нет,
а снимок делается со всего основного экрана.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time

import mss
from PIL import Image

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
    except OSError:
        dwmapi = None
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int,
                                            ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)]
        shcore.GetDpiForMonitor.restype = ctypes.c_long
    except (OSError, AttributeError):  # Windows 7 и старше: масштаб считаем 100 %
        shcore = None

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                         ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), MONITORENUMPROC,
                                           wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    if dwmapi is not None:
        dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
        dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.HANDLE, wintypes.UINT]
    user32.RedrawWindow.restype = wintypes.BOOL

MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
SW_RESTORE = 9
MONITOR_DEFAULTTONEAREST = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_ASYNCWINDOWPOS = 0x4000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_FRAMECHANGED = 0x0020
RDW_INVALIDATE = 0x0001
RDW_FRAME = 0x0400
# заголовок окна: тёмный режим понимают Windows 10 (с 20H1 атрибут 20, раньше 19) и 11,
# точные цвета заголовка, его текста и рамки только Windows 11
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_COLOR_DEFAULT = 0xFFFFFFFF


def colorref(color: str | None) -> int:
    """'#rrggbb' в COLORREF Windows (0x00bbggrr). Пусто: цвет системы по умолчанию."""
    if not color:
        return DWMWA_COLOR_DEFAULT
    h = color.strip().lstrip("#")
    if len(h) != 6:
        raise ValueError(f"color must be #rrggbb: {color!r}")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


def title_bar_attrs(dark: bool, caption: str | None = None, text: str | None = None,
                    border: str | None = None) -> list[tuple[int, int]]:
    """Что записать в атрибуты окна, чтобы заголовок совпал с темой."""
    return [(DWMWA_USE_IMMERSIVE_DARK_MODE, int(bool(dark))),
            (DWMWA_CAPTION_COLOR, colorref(caption)),
            (DWMWA_TEXT_COLOR, colorref(text)),
            (DWMWA_BORDER_COLOR, colorref(border))]


def set_title_bar(hwnd: int | None, dark: bool, caption: str | None = None, text: str | None = None,
                  border: str | None = None, setter=None) -> bool:
    """Красит системный заголовок окна под тему. Windows 10 сделает его тёмным или светлым,
    Windows 11 ещё и точного цвета. Если система не умеет, останется обычный заголовок.
    setter(attr, value) -> bool нужен для проверок без Windows."""
    if not hwnd:
        return False
    real = setter is None
    if real:
        if not IS_WINDOWS or dwmapi is None:
            return False

        def setter(attr: int, value: int) -> bool:
            v = ctypes.c_uint32(value)
            return dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v)) == 0
    ok = False
    for attr, value in title_bar_attrs(dark, caption, text, border):
        done = bool(setter(attr, value))
        if attr == DWMWA_USE_IMMERSIVE_DARK_MODE and not done:
            done = bool(setter(DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, value))
        ok = ok or done
    if real and ok:
        # Windows 10 перерисовывает заголовок не сразу: просим перерисовать рамку
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                            | SWP_FRAMECHANGED | SWP_ASYNCWINDOWPOS)
        user32.RedrawWindow(hwnd, None, None, RDW_FRAME | RDW_INVALIDATE)
    return ok


def set_dpi_awareness() -> None:
    """Чтобы координаты окон совпадали с настоящими пикселями экрана."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def message_box(text: str, title: str = "Репетитор") -> None:
    if IS_WINDOWS:
        user32.MessageBoxW(None, text, title, 0x10)
    else:
        print(f"{title}: {text}", file=sys.stderr)


# ----------------------------------------------------------------- окна

def foreground_window() -> int | None:
    if not IS_WINDOWS:
        return None
    return user32.GetForegroundWindow() or None


def window_title(hwnd: int | None) -> str:
    if not IS_WINDOWS or not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def is_own_window(hwnd: int | None) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


def find_own_window(title: str) -> int | None:
    if not IS_WINDOWS:
        return None
    hwnd = user32.FindWindowW(None, title)
    return hwnd if hwnd and is_own_window(hwnd) else None


def focus_window(hwnd: int | None) -> None:
    if not IS_WINDOWS or not hwnd:
        return
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        log.exception("focus_window")


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Видимые границы окна (без невидимых рамок Windows 10/11)."""
    rect = wintypes.RECT()
    if dwmapi is not None:
        hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                                          ctypes.byref(rect), ctypes.sizeof(rect))
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return rect.left, rect.top, rect.right, rect.bottom
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def cursor_monitor_rect() -> tuple[int, int, int, int]:
    if not IS_WINDOWS:
        with mss.mss() as sct:
            m = sct.monitors[1]
            return m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    r = mi.rcMonitor
    return r.left, r.top, r.right, r.bottom


def _clamp_to_screens(rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    with mss.mss() as sct:
        v = sct.monitors[0]
    l, t, r, b = rect
    vl, vt, vr, vb = v["left"], v["top"], v["left"] + v["width"], v["top"] + v["height"]
    return max(l, vl), max(t, vt), min(r, vr), min(b, vb)


def rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def target_rect(hwnd: int | None) -> tuple[tuple[int, int, int, int], str]:
    """Что снимать: окно hwnd или, если его нет, экран под курсором."""
    if IS_WINDOWS and hwnd and user32.IsWindow(hwnd) and not user32.IsIconic(hwnd):
        rect = _clamp_to_screens(window_rect(hwnd))
        if rect[2] - rect[0] >= 80 and rect[3] - rect[1] >= 60:
            title = window_title(hwnd).strip()
            return rect, (f"окно «{title}»" if title else "активное окно")
    return cursor_monitor_rect(), "весь экран"


def grab(rect: tuple[int, int, int, int]) -> Image.Image:
    l, t, r, b = rect
    with mss.mss() as sct:
        shot = sct.grab({"left": l, "top": t, "width": max(1, r - l), "height": max(1, b - t)})
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


# ----------------------------------------------------------------- где стоит окно репетитора
#
# Место окну выбираем сами, через Windows, в настоящих пикселях экрана.
# pywebview этого не умеет: размеры мониторов он отдаёт в физических
# пикселях, а координаты окна считает логическими и умножает на масштаб.
# Если у мониторов масштаб не 100 %, окно улетает за край, а с несколькими
# мониторами может оказаться в пустоте между ними.

Rect = tuple[int, int, int, int]  # left, top, right, bottom


def title_bar_visible(rect: Rect, works: list[Rect], need_w: int = 150, need_h: int = 20) -> bool:
    """Видна ли полоса заголовка окна хотя бы на одном мониторе настолько,
    чтобы окно можно было схватить мышью."""
    l, t, r, b = rect
    if r - l < 40 or b - t < 40:
        return False
    need_w = min(need_w, r - l)
    for wl, wt, wr, wb in works:
        iw = min(r, wr) - max(l, wl)
        ih = min(t + 40, wb) - max(t, wt)
        if iw >= need_w and ih >= need_h:
            return True
    return False


def default_window_rect(work: Rect, scale: float, width: int, height: int, margin: int = 24) -> Rect:
    """Справа на рабочей области монитора, по центру по высоте.
    width и height в логических пикселях, как в config.json."""
    wl, wt, wr, wb = work
    scale = scale if scale and scale > 0 else 1.0
    m = int(round(margin * scale))
    ww, wh = wr - wl, wb - wt
    w = max(1, min(int(round(width * scale)), ww - 2 * m))
    h = max(1, min(int(round(height * scale)), wh - 2 * m))
    x = wr - m - w
    y = wt + max(0, (wh - h) // 2)
    return x, y, x + w, y + h


def plan_window_rect(saved: Rect | None, works: list[Rect], target_work: Rect, scale: float,
                     size: tuple[int, int]) -> Rect:
    """Сохранённое место, если окно там можно найти, иначе место по умолчанию."""
    if saved and title_bar_visible(tuple(saved), works):
        return tuple(saved)
    return default_window_rect(target_work, scale, size[0], size[1])


def monitors() -> list[dict]:
    """Все мониторы: границы, рабочая область (без панели задач), основной ли, масштаб."""
    if not IS_WINDOWS:
        with mss.mss() as sct:
            return [{"rect": (m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]),
                     "work": (m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"]),
                     "primary": i == 0, "scale": 1.0} for i, m in enumerate(sct.monitors[1:])]
    out: list[dict] = []

    def cb(hmon, hdc, lprc, lparam):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r, w = mi.rcMonitor, mi.rcWork
            out.append({"rect": (r.left, r.top, r.right, r.bottom),
                        "work": (w.left, w.top, w.right, w.bottom),
                        "primary": bool(mi.dwFlags & 1), "scale": _monitor_scale(hmon)})
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return out


def _monitor_scale(hmon) -> float:
    if not IS_WINDOWS or shcore is None:
        return 1.0
    try:
        dx, dy = wintypes.UINT(), wintypes.UINT()
        if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value:
            return dx.value / 96
    except Exception:
        log.exception("GetDpiForMonitor")
    return 1.0


def cursor_work_area() -> tuple[Rect, float]:
    """Рабочая область монитора, на котором сейчас мышь, и его масштаб."""
    if not IS_WINDOWS:
        return cursor_monitor_rect(), 1.0
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    w = mi.rcWork
    return (w.left, w.top, w.right, w.bottom), _monitor_scale(hmon)


def place_window(hwnd: int | None, saved: Rect | None, size: tuple[int, int],
                 from_other_thread: bool = False) -> Rect | None:
    """Ставит окно на сохранённое место или, если его там не видно, к мыши."""
    if not IS_WINDOWS or not hwnd:
        return None
    mons = monitors()
    work, scale = cursor_work_area()
    if work[2] - work[0] < 200 or work[3] - work[1] < 200:  # Windows не ответил про монитор
        main = next((m for m in mons if m["primary"]), mons[0] if mons else None)
        work, scale = (main["work"], main["scale"]) if main else ((0, 0, 1280, 720), 1.0)
    rect = plan_window_rect(saved, [m["work"] for m in mons], work, scale, size)
    log.info("window: monitors %s, saved %s, cursor area %s x%.2f -> %s",
             [(m["rect"], m["scale"]) for m in mons], saved, work, scale, rect)
    flags = SWP_NOZORDER | SWP_NOACTIVATE | (SWP_ASYNCWINDOWPOS if from_other_thread else 0)
    l, t, r, b = rect
    user32.SetWindowPos(hwnd, None, l, t, r - l, b - t, flags)
    return rect


def ensure_on_screen(hwnd: int | None, size: tuple[int, int]) -> bool:
    """Если окно потерялось за краем экранов, приводит его к мыши. Вызывается не из
    потока окна, поэтому просьба переставить окно уходит в его очередь сообщений."""
    if not IS_WINDOWS or not hwnd or user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        return False
    if title_bar_visible(window_rect(hwnd), [m["work"] for m in monitors()]):
        return False
    place_window(hwnd, None, size, from_other_thread=True)
    return True


def window_normal_rect(hwnd: int | None) -> Rect | None:
    """Границы окна для запоминания; у свёрнутого и развёрнутого окна их не берём."""
    if not IS_WINDOWS or not hwnd or user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return rect.left, rect.top, rect.right, rect.bottom


# ----------------------------------------------------------------- фоновые потоки

class ForegroundWatcher(threading.Thread):
    """Помнит последнее активное окно, которое не принадлежит репетитору.

    Нужен для кнопки с камерой: когда на неё нажимаешь, активно уже окно
    репетитора, а снимать надо то, где ты работала до этого.
    """

    def __init__(self):
        super().__init__(daemon=True)
        self.last: int | None = None
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                hwnd = foreground_window()
                if hwnd and not is_own_window(hwnd) and user32.IsWindowVisible(hwnd) \
                        and window_title(hwnd).strip():
                    self.last = hwnd
            except Exception:
                log.exception("ForegroundWatcher")
            self._stop_event.wait(0.4)

    def stop(self) -> None:
        self._stop_event.set()


class HotkeyThread(threading.Thread):
    """Глобальное сочетание клавиш через RegisterHotKey (без перехвата всей клавиатуры)."""

    def __init__(self, mods: int, vk: int, callback, hk_id: int = 1):
        super().__init__(daemon=True)
        self.mods, self.vk, self.callback, self.hk_id = mods, vk, callback, hk_id
        self.ok = False
        self.ready = threading.Event()
        self._tid = 0

    def run(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        self.ok = bool(user32.RegisterHotKey(None, self.hk_id, self.mods | MOD_NOREPEAT, self.vk))
        self.ready.set()
        if not self.ok:
            return
        msg = wintypes.MSG()
        try:
            while True:
                r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r in (0, -1):
                    break
                if msg.message == WM_HOTKEY:
                    try:
                        self.callback()
                    except Exception:
                        log.exception("hotkey callback")
        finally:
            user32.UnregisterHotKey(None, self.hk_id)

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)


def wait_briefly(seconds: float) -> None:
    time.sleep(seconds)
