"""Поддельный редактор: процесс Unity.exe с настоящим окном класса UnityContainerWndClass и сервером пакета. Пакет «замечает», только
когда окно выходит вперёд, как настоящая Unity. Запуск: Unity.exe editor.py -projectpath "папка" …"""
import ctypes, os, sys, threading, time
from ctypes import wintypes
from pathlib import Path
here = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(here / "tests"), str(here)]
from unity_server import FakeUnity
import unity
root = Path(sys.argv[sys.argv.index("-projectpath") + 1])
log = open(root.parent / "editor.log", "a", encoding="utf-8", buffering=1)
f = FakeUnity(root, package="")
f.pid = os.getpid()
user32, kernel32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("gdi32")
LRESULT = ctypes.c_ssize_t
PROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]; user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + [ctypes.c_int] * 4 + [wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE; kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
class WC(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("proc", PROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("inst", wintypes.HINSTANCE), ("icon", wintypes.HICON), ("cur", wintypes.HANDLE), ("brush", wintypes.HBRUSH), ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR)]
started = threading.Event()
def wake():
    if started.is_set() or not unity.package_of(root): return
    started.set(); log.write("пакет замечен\n")
    threading.Timer(3, lambda: (f.start(), log.write("сервер пакета\n"))).start()
@PROC
def proc(h, m, w, l):
    if m == 0x0006 and w & 0xFFFF: log.write(f"активно {h}\n"); wake()
    if m == 0x0201: log.write(f"щелчок {l & 0xFFFF},{(l >> 16) & 0xFFFF}\n")
    if m == 0x0100: log.write(f"клавиша {w}\n")
    if m == 0x0002: user32.PostQuitMessage(0)
    return user32.DefWindowProcW(h, m, w, l)
inst = kernel32.GetModuleHandleW(None)
wc = WC(0, proc, 0, 0, inst, None, None, 6, None, "UnityContainerWndClass"); user32.RegisterClassW(ctypes.byref(wc))
def window(title, x, y, w, h): return user32.CreateWindowExW(0, "UnityContainerWndClass", title, 0x10CF0000, x, y, w, h, None, None, inst, None)
main = window(f"{root.name} - SampleScene - Windows, Mac, Linux - Unity 6.7 (6000.7.1f1) <DX12>", 40, 40, 900, 600)
panel = window("Project Settings", 500, 200, 400, 300)
log.write(f"окна {main} {panel} процесс {os.getpid()}\n")
msg = wintypes.MSG()
while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
    user32.TranslateMessage(ctypes.byref(msg)); user32.DispatchMessageW(ctypes.byref(msg))
