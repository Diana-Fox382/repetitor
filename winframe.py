"""Окно без системной рамки Windows: своя шапка в цветах темы.

Перетаскивание и изменение размера делает сама Windows, как с обычным заголовком:
окну приходит «нажатие на заголовок» или «на край» (WM_NCLBUTTONDOWN), и дальше
работает её собственный цикл перемещения. Поэтому окно двигается плавно, не отстаёт
от мыши и правильно переходит на соседний монитор с другим масштабом.

Развернуть на весь экран: своё, по рабочей области монитора. Обычное развёртывание
окна без рамки закрыло бы и панель задач.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import time

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"

Rect = tuple[int, int, int, int]

WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
# края окна, за которые тянут: код «куда нажали» для Windows
HIT = {"w": 10, "e": 11, "n": 12, "nw": 13, "ne": 14, "s": 15, "sw": 16, "se": 17}
VK_LBUTTON, VK_RBUTTON = 0x01, 0x02
SM_SWAPBUTTON = 23
GWL_STYLE = -16
WS_MINIMIZEBOX = 0x00020000
WS_SYSMENU = 0x00080000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20
MONITOR_DEFAULTTONEAREST = 2
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DONOTROUND, DWMWCP_ROUND = 1, 2
GRIP_Y = 24   # на какой высоте от верха окна держать мышь, когда развёрнутое окно тянут вниз
GUI_INMOVESIZE = 0x00000002
MIN_SIZE = (380, 520)  # как min_size окна, в точках при масштабе 100 %
FLASHW_TRAY = 0x2      # мигает только кнопка на панели задач

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    except OSError:
        dwmapi = None

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32.ReleaseCapture.argtypes = []
    user32.ReleaseCapture.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetWindowLongW.restype = ctypes.c_long
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL

    class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]

    user32.FlashWindowEx.argtypes = [ctypes.POINTER(FLASHWINFO)]
    user32.FlashWindowEx.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                    ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]

    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
    user32.GetGUIThreadInfo.restype = wintypes.BOOL
    try:
        user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        user32.GetDpiForWindow.restype = wintypes.UINT
    except AttributeError:  # Windows 10 старше 1607
        pass


# ----------------------------------------------------------------- расчёты без Windows

def lparam_point(x: int, y: int) -> int:
    """Точка экрана для сообщения мыши (MAKELPARAM). Слева от основного монитора
    координаты отрицательные: их надо уложить в 16 бит, а не потерять знак."""
    return (int(x) & 0xFFFF) | ((int(y) & 0xFFFF) << 16)


def hit_code(edge: str | None) -> int | None:
    """None или "" значит шапка (перетаскивание), иначе один из краёв."""
    if not edge:
        return HTCAPTION
    return HIT.get(str(edge).lower())


def drag_out_rect(normal: Rect, maxed: Rect, cursor: tuple[int, int], grip_y: int = GRIP_Y) -> Rect:
    """Развёрнутое окно потянули за шапку: оно становится прежнего размера прямо под мышью.
    Мышь остаётся на той же доле ширины шапки, что и была, как у обычных окон Windows."""
    w, h = normal[2] - normal[0], normal[3] - normal[1]
    mw = max(1, maxed[2] - maxed[0])
    frac = min(1.0, max(0.0, (cursor[0] - maxed[0]) / mw))
    left = int(round(cursor[0] - frac * w))
    top = int(cursor[1] - min(grip_y, max(0, cursor[1] - maxed[1])))
    return left, top, left + w, top + h


def good_rect(rect: Rect | None, min_w: int = 200, min_h: int = 150) -> bool:
    return bool(rect) and rect[2] - rect[0] >= min_w and rect[3] - rect[1] >= min_h


def moved_rect(start: Rect, edge: str | None, dx: int, dy: int, min_w: int, min_h: int) -> Rect:
    """Куда поставить окно, если мышь сдвинулась на dx, dy: за шапку окно едет целиком,
    за край или угол меняется только эта сторона, но не меньше наименьшего размера."""
    l, t, r, b = start
    if not edge:
        return l + dx, t + dy, r + dx, b + dy
    if "w" in edge:
        l = min(l + dx, r - min_w)
    if "e" in edge:
        r = max(r + dx, l + min_w)
    if "n" in edge:
        t = min(t + dy, b - min_h)
    if "s" in edge:
        b = max(b + dy, t + min_h)
    return l, t, r, b


# ----------------------------------------------------------------- Windows

def button_down() -> bool:
    """Зажата ли основная кнопка мыши прямо сейчас (у левшей Windows меняет кнопки местами)."""
    if not IS_WINDOWS:
        return False
    vk = VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def cursor() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def begin(hwnd: int, edge: str | None = None) -> bool:
    """Передать окно Windows: тянуть за шапку (edge=None) или за край ('n', 'se', ...).
    Вызывать в потоке окна. Если кнопку мыши уже отпустили, ничего не делаем: иначе
    Windows включила бы перемещение стрелками на клавиатуре."""
    code = hit_code(edge)
    if not IS_WINDOWS or not hwnd or code is None or not button_down():
        return False
    x, y = cursor()
    user32.ReleaseCapture()  # мышь держит страница; отпускаем, чтобы её взяла Windows
    return bool(user32.PostMessageW(hwnd, WM_NCLBUTTONDOWN, code, lparam_point(x, y)))


def in_move_size(hwnd: int) -> bool:
    """Ведёт ли Windows сейчас сама перемещение или изменение размера этого окна."""
    gti = GUITHREADINFO()
    gti.cbSize = ctypes.sizeof(GUITHREADINFO)
    tid = user32.GetWindowThreadProcessId(hwnd, None)
    return bool(tid and user32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.flags & GUI_INMOVESIZE)


def dpi_scale(hwnd: int) -> float:
    try:
        return (user32.GetDpiForWindow(hwnd) or 96) / 96
    except Exception:
        return 1.0


def follow_if_needed(hwnd: int, edge: str | None, start_cursor: tuple[int, int], start_rect: Rect,
                     wait: float = 0.3, step: float = 0.008) -> str:
    """Запасной путь на случай, если Windows не начала двигать окно сама: тогда окно
    едет за мышью отсюда, пока кнопка зажата. Возвращает, как всё прошло (для журнала)."""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if in_move_size(hwnd):
            return "windows"
        if not button_down():
            return "released"
        time.sleep(0.02)
    if in_move_size(hwnd):
        return "windows"
    s = dpi_scale(hwnd)
    min_w, min_h = int(MIN_SIZE[0] * s), int(MIN_SIZE[1] * s)
    last = None
    while button_down() and not in_move_size(hwnd):
        x, y = cursor()
        if (x, y) != last:
            last = (x, y)
            set_rect(hwnd, moved_rect(start_rect, edge, x - start_cursor[0], y - start_cursor[1], min_w, min_h))
        time.sleep(step)
    return "by hand"


def window_rect(hwnd: int) -> Rect:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def client_rect(hwnd: int) -> Rect:
    """Где на экране сама страница: окно без системной рамки и заголовка."""
    r, corner = wintypes.RECT(), wintypes.POINT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    user32.ClientToScreen(hwnd, ctypes.byref(corner))
    return corner.x, corner.y, corner.x + r.right, corner.y + r.bottom


def work_area(hwnd: int) -> Rect:
    """Рабочая область монитора, на котором окно (без панели задач)."""
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    w = mi.rcWork
    return w.left, w.top, w.right, w.bottom


def set_rect(hwnd: int, rect: Rect) -> bool:
    l, t, r, b = rect
    return bool(user32.SetWindowPos(hwnd, None, l, t, r - l, b - t, SWP_NOZORDER | SWP_NOACTIVATE))


def is_minimized(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and user32.IsIconic(hwnd))


def flash(hwnd: int | None, times: int = 4) -> bool:
    """Кнопка на панели задач мигает и остаётся подсвеченной, пока окно не откроют.
    Само окно вперёд не выходит и фокус не забирает: она в это время рисует."""
    if not IS_WINDOWS or not hwnd or user32.GetForegroundWindow() == hwnd:
        return False
    info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, FLASHW_TRAY, times, 0)
    user32.FlashWindowEx(ctypes.byref(info))
    return True


def prepare(hwnd: int | None) -> None:
    """После создания окна без рамки: кнопка на панели задач сворачивает и разворачивает
    его, как обычное окно, а в Windows 11 углы окна скруглены."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        style = user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF
        want = style | WS_MINIMIZEBOX | WS_SYSMENU
        if want != style:
            signed = want - (1 << 32) if want >= 1 << 31 else want  # SetWindowLongW ждёт знаковое число
            user32.SetWindowLongW(hwnd, GWL_STYLE, signed)
            user32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
    except Exception:
        log.exception("frameless window style")
    set_round(hwnd, True)


def set_round(hwnd: int | None, rounded: bool) -> None:
    """Скруглённые углы в Windows 11. Развёрнутому окну они не нужны: в углах экрана
    просвечивал бы рабочий стол. Windows 10 этого не знает и просто откажет."""
    if not IS_WINDOWS or not hwnd or dwmapi is None:
        return
    try:
        v = ctypes.c_int(DWMWCP_ROUND if rounded else DWMWCP_DONOTROUND)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        log.debug("corner preference", exc_info=True)
