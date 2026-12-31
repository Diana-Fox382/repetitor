"""Выбор места на экране: экран темнеет, нужная область выделяется мышкой и остаётся светлой.

Enter или двойной щелчок: весь экран, на котором мышь. Пробел: то же место, что в прошлый раз, оно обведено. Esc или правая
кнопка: передумала. Фокус у программы не отнимается, поэтому открытое меню так и остаётся открытым. Работает на всех мониторах
сразу, в настоящих точках экрана.
"""
from __future__ import annotations

import logging
import threading
import time

from PIL import Image, ImageDraw

import overlay
import wincapture

log = logging.getLogger("tutor")

LEAST = 14                   # короче этого потянуть нельзя: это просто щелчок
DARK = 118                   # насколько темнеет экран, из 255
EDGE = 2                     # толщина рамки
ACCENT = (255, 59, 107)
WAIT = 90                    # столько секунд ждём выбора
VK_ESCAPE, VK_RETURN, VK_SPACE = 0x1B, 0x0D, 0x20
WHOLE = ()                   # выбран весь экран
SAME = "same"                # выбрано то же место, что в прошлый раз


class Drag:
    """Что делает мышь: нажала, тянет, отпустила. От Windows не зависит."""

    def __init__(self, bounds: tuple):
        self.bounds = bounds                     # все мониторы вместе
        self.start: tuple | None = None
        self.last_click = -9.0

    def rect(self, x: int, y: int) -> tuple | None:
        """Область от места нажатия до (x, y), если она уже достаточно большая."""
        if self.start is None:
            return None
        l, t, r, b = self.bounds
        x0, x1 = sorted((min(max(self.start[0], l), r), min(max(x, l), r)))
        y0, y1 = sorted((min(max(self.start[1], t), b), min(max(y, t), b)))
        return (x0, y0, x1, y1) if min(x1 - x0, y1 - y0) >= LEAST else None

    def press(self, x: int, y: int) -> None:
        self.start = (x, y)

    def release(self, x: int, y: int, now: float) -> tuple | None:
        """Выбранная область, WHOLE после двойного щелчка или None, если это был просто щелчок."""
        got = self.rect(x, y)
        self.start = None
        if got is not None:
            return got
        double, self.last_click = now - self.last_click < .45, now
        return WHOLE if double else None


def hint_image(text: str, scale: float) -> Image.Image:
    """Подсказка на тёмной плашке."""
    f = overlay.font(round(15 * scale))
    l, t, r, b = f.getbbox(text)
    px, py = round(16 * scale), round(10 * scale)
    im = Image.new("RGBA", (r - l + 2 * px, b - t + 2 * py), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, im.width - 1, im.height - 1), round(12 * scale), fill=(24, 22, 28, 236), outline=ACCENT + (255,), width=max(1, round(scale)))
    d.text((px - l, py - t), text, fill=(255, 255, 255, 255), font=f)
    return im


if overlay.IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32, gdi32 = overlay.user32, overlay.gdi32
    gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
    gdi32.CreateRectRgn.restype = wintypes.HRGN
    gdi32.CombineRgn.argtypes = [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN, ctypes.c_int]
    gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = wintypes.HGDIOBJ
    user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
    user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
    user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.SetCapture.argtypes = [wintypes.HWND]
    user32.SetCapture.restype = wintypes.HWND
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.SetCursor.argtypes = [wintypes.HANDLE]
    user32.SetCursor.restype = wintypes.HANDLE
    user32.GetMessagePos.argtypes = []
    user32.GetMessagePos.restype = wintypes.DWORD

WM_ERASEBKGND, WM_SETCURSOR, WM_MOUSEACTIVATE = 0x0014, 0x0020, 0x0021
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONUP, WM_CAPTURECHANGED = 0x0200, 0x0201, 0x0202, 0x0205, 0x0215
MA_NOACTIVATE, IDC_CROSS, LWA_ALPHA, RGN_DIFF, BLACK_BRUSH = 3, 32515, 0x02, 4, 4


class Picker(overlay.LayeredWindow):
    """Затемнение на все мониторы. Дырка в нём показывает выбранное место, вокруг неё рамка (отдельное окошко)."""
    CLASS, NAME = "RepetitorPicker", "Выбор области"

    def __init__(self):
        super().__init__()
        self._drag: Drag | None = None
        self._frame = None
        self._answer = self._last = None
        self._over = threading.Event()
        self._hint = overlay.ScreenOverlay()
        self._busy = threading.Lock()
        self._drawn = 0.0

    @property
    def available(self) -> bool:
        return overlay.IS_WINDOWS

    @property
    def open(self) -> bool:
        """Экран сейчас затемнён, место выбирают."""
        return self._busy.locked()

    def pick(self, text: str, last: tuple | None = None):
        """Дождаться выбора: область (левый, верхний, правый, нижний край), WHOLE, SAME или None. last: прошлое место."""
        if not self.available or not self._busy.acquire(blocking=False):
            return None
        keys = []
        try:
            self._start()
            if not self._hwnd or not self._frame:
                return None
            with wincapture.physical_pixels():
                rects = [m["rect"] for m in wincapture.monitors()]
                here = wincapture.cursor_monitor_rect()
                scale = next((m["scale"] for m in wincapture.monitors() if tuple(m["rect"]) == tuple(here)), 1.0)
            bounds = (min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))
            self._answer, self._last = None, last
            self._over.clear()
            keys = [wincapture.HotkeyThread(0, VK_ESCAPE, lambda: self._end(None), 41), wincapture.HotkeyThread(0, VK_RETURN, lambda: self._end(WHOLE), 42)]
            if last:
                keys.append(wincapture.HotkeyThread(0, VK_SPACE, self.same, 43))
            for k in keys:
                k.start()
            self._call(self._do_open, bounds)
            tip = hint_image(text, scale)
            self._hint.show(tip, (here[0] + here[2] - tip.width) // 2, here[1] + round(28 * scale), seconds=0)
            if not self._over.wait(WAIT):
                self._end(None)
            return self._answer
        finally:
            for k in keys:
                k.stop()
            self._hint.hide()
            if self._hwnd:
                done = threading.Event()
                self._call(self._do_close, done)
                done.wait(1)
            self._busy.release()

    def cancel(self) -> None:
        self._end(None)

    def same(self) -> None:
        """То же место: пробел или ещё раз та клавиша, которой открыли выбор."""
        if self._last:
            self._end(SAME)

    def _end(self, answer) -> None:
        if not self._over.is_set():
            self._answer = answer
            self._over.set()

    # ---------- поток окна
    def _created(self) -> None:
        user32.SetLayeredWindowAttributes(self._hwnd, 0, DARK, LWA_ALPHA)
        hinst = overlay.kernel32.GetModuleHandleW(None)
        wc = overlay.WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(overlay.WNDCLASSEXW)
        self._plain = overlay.WNDPROC(("DefWindowProcW", user32))
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self._plain, hinst, "RepetitorPickerEdge"
        wc.hbrBackground = gdi32.CreateSolidBrush(wincapture.colorref("#%02x%02x%02x" % ACCENT))
        user32.RegisterClassExW(ctypes.byref(wc))
        self._frame = user32.CreateWindowExW(self.STYLE | overlay.WS_EX_TRANSPARENT, "RepetitorPickerEdge", "", overlay.WS_POPUP, 0, 0, 1, 1, None, None, hinst, None)
        if self._frame:
            user32.SetLayeredWindowAttributes(self._frame, 0, 255, LWA_ALPHA)

    def _do_open(self, bounds: tuple) -> None:
        self._drag = Drag(bounds)
        l, t, r, b = bounds
        user32.SetWindowRgn(self._hwnd, None, False)
        user32.SetWindowPos(self._hwnd, overlay.HWND_TOPMOST, l, t, r - l, b - t, overlay.SWP_NOACTIVATE | 0x0040)   # SWP_SHOWWINDOW
        user32.SetCursor(user32.LoadCursorW(None, IDC_CROSS))
        if self._last:
            self._outline(self._last)

    def _do_close(self, done: threading.Event) -> None:
        self._drag = None
        user32.ReleaseCapture()
        user32.ShowWindow(self._frame, overlay.SW_HIDE)
        user32.ShowWindow(self._hwnd, overlay.SW_HIDE)
        user32.SetWindowRgn(self._hwnd, None, False)
        done.set()

    def _light(self, rect: tuple | None) -> None:
        """Осветлить выбранное место. None: снова тёмно везде."""
        l, t, r, b = self._drag.bounds
        if rect is None:
            user32.SetWindowRgn(self._hwnd, None, True)
            if self._last:
                self._outline(self._last)
            else:
                user32.ShowWindow(self._frame, overlay.SW_HIDE)
            return
        whole = gdi32.CreateRectRgn(0, 0, r - l, b - t)
        hole = gdi32.CreateRectRgn(rect[0] - l, rect[1] - t, rect[2] - l, rect[3] - t)
        gdi32.CombineRgn(whole, whole, hole, RGN_DIFF)
        gdi32.DeleteObject(hole)
        user32.SetWindowRgn(self._hwnd, whole, True)             # теперь этой областью владеет Windows
        self._outline(rect)

    def _outline(self, rect: tuple) -> None:
        """Обвести место рамкой."""
        w, h = rect[2] - rect[0] + 2 * EDGE, rect[3] - rect[1] + 2 * EDGE
        ring, inside = gdi32.CreateRectRgn(0, 0, w, h), gdi32.CreateRectRgn(EDGE, EDGE, w - EDGE, h - EDGE)
        gdi32.CombineRgn(ring, ring, inside, RGN_DIFF)
        gdi32.DeleteObject(inside)
        user32.SetWindowRgn(self._frame, ring, True)
        user32.SetWindowPos(self._frame, overlay.HWND_TOPMOST, rect[0] - EDGE, rect[1] - EDGE, w, h, overlay.SWP_NOACTIVATE | 0x0040)

    def _message(self, msg, wp, lp):
        if msg == WM_ERASEBKGND:
            area = wintypes.RECT()
            user32.GetClientRect(self._hwnd, ctypes.byref(area))
            user32.FillRect(wp, ctypes.byref(area), gdi32.GetStockObject(BLACK_BRUSH))
            return 1
        if msg == WM_MOUSEACTIVATE:                              # щелчок не забирает фокус у программы
            return MA_NOACTIVATE
        if msg == WM_SETCURSOR:
            user32.SetCursor(user32.LoadCursorW(None, IDC_CROSS))
            return 1
        if self._drag is None:
            return None
        if msg == WM_RBUTTONUP:
            self._end(None)
            return 0
        if msg in (WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP):
            p = user32.GetMessagePos()
            x, y = ctypes.c_short(p & 0xFFFF).value, ctypes.c_short(p >> 16 & 0xFFFF).value
            if msg == WM_LBUTTONDOWN:
                self._hint.hide()                                # подсказка прочитана, а под ней тоже может быть текст
                self._drag.press(x, y)
                user32.SetCapture(self._hwnd)                    # мышь наша, даже когда она над осветлённым местом
            elif msg == WM_LBUTTONUP:
                got = self._drag.release(x, y, time.monotonic())
                user32.ReleaseCapture()
                if got is None:
                    self._light(None)
                else:
                    self._end(got)
            elif self._drag.start is not None and time.monotonic() - self._drawn > .012:
                self._drawn = time.monotonic()
                self._light(self._drag.rect(x, y))
            return 0
        if msg == WM_CAPTURECHANGED and self._drag.start is not None and lp != self._hwnd:
            self._drag.start = None                              # мышь отобрало другое окно: выбираем заново
            self._light(None)
            return 0
        return None
