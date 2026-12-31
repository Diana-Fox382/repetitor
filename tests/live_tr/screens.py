"""Второй экран с нужным размером и масштабом: Windows меняет их через те же вызовы, что и окно «Параметры»."""
import ctypes, time
from ctypes import wintypes as W
u = ctypes.WinDLL("user32", use_last_error=True)

class LUID(ctypes.Structure): _fields_ = [("lo", W.DWORD), ("hi", W.LONG)]
class HEAD(ctypes.Structure): _fields_ = [("type", ctypes.c_int), ("size", W.UINT), ("adapter", LUID), ("id", W.UINT)]
class GETDPI(ctypes.Structure): _fields_ = [("h", HEAD), ("lo", ctypes.c_int), ("cur", ctypes.c_int), ("hi", ctypes.c_int)]
class SETDPI(ctypes.Structure): _fields_ = [("h", HEAD), ("rel", ctypes.c_int)]
class NAME(ctypes.Structure): _fields_ = [("h", HEAD), ("name", ctypes.c_wchar * 32)]
class PATH(ctypes.Structure): _fields_ = [("adapter", LUID), ("id", W.UINT), ("rest", ctypes.c_byte * 60)]
class MODE(ctypes.Structure): _fields_ = [("raw", ctypes.c_byte * 64)]
class DEVMODE(ctypes.Structure):
    _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("v", W.WORD * 2), ("dmSize", W.WORD), ("ex", W.WORD), ("dmFields", W.DWORD), ("x", W.LONG), ("y", W.LONG),
                ("orient", W.DWORD), ("fixed", W.DWORD), ("c", ctypes.c_short * 5), ("form", ctypes.c_wchar * 32), ("log", W.WORD), ("bpp", W.DWORD),
                ("w", W.DWORD), ("hh", W.DWORD), ("flags", W.DWORD), ("freq", W.DWORD), ("tail", W.DWORD * 8)]
SCALES = (100, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500)

def paths():
    n, m = W.UINT(), W.UINT(); u.GetDisplayConfigBufferSizes(2, ctypes.byref(n), ctypes.byref(m))
    p, q = (PATH * n.value)(), (MODE * m.value)(); r = u.QueryDisplayConfig(2, ctypes.byref(n), p, ctypes.byref(m), q, None)
    out = []
    for i in range(n.value if r == 0 else 0):
        s = NAME(); s.h = HEAD(1, ctypes.sizeof(NAME), p[i].adapter, p[i].id); u.DisplayConfigGetDeviceInfo(ctypes.byref(s)); out.append((s.name, p[i].adapter, p[i].id))
    return out

def place(name, w, h, x, y):
    d = DEVMODE(); d.dmSize = ctypes.sizeof(DEVMODE); u.EnumDisplaySettingsW(name, -1, ctypes.byref(d))
    d.w, d.hh, d.x, d.y, d.dmFields = w, h, x, y, 0x80000 | 0x100000 | 0x20
    return u.ChangeDisplaySettingsExW(name, ctypes.byref(d), None, 1, None)

def scale(name, percent):
    for n, a, i in paths():
        if n == name:
            g = GETDPI(); g.h = HEAD(-3, ctypes.sizeof(GETDPI), a, i); u.DisplayConfigGetDeviceInfo(ctypes.byref(g))
            s = SETDPI(); s.h = HEAD(-4, ctypes.sizeof(SETDPI), a, i); s.rel = SCALES.index(percent) - abs(g.lo)
            return u.DisplayConfigSetDeviceInfo(ctypes.byref(s))
    return "нет такого экрана"

def second(w, h, percent):
    """Поставить второму экрану размер и масштаб. Первый остаётся слева."""
    import wincapture
    names = [n for n, *_ in paths()]
    if len(names) > 1:
        right = next(m["rect"][2] for m in wincapture.monitors() if m["primary"])
        print("разрешение:", place(names[1], w, h, right, 0), "масштаб:", scale(names[1], percent)); time.sleep(3)
