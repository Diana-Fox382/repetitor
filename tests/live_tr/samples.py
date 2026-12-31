"""Как Windows на самом деле рисует буквы: образцы для подбора цвета и толщины. И умеет ли она отдать картинку окна, поверх которого что-то лежит."""
import base64, ctypes, io, json, os, subprocess, sys, time
from ctypes import wintypes as W
from pathlib import Path
HERE, ROOT = Path(__file__).resolve().parent, Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(HERE)]
u = ctypes.WinDLL("user32", use_last_error=True); u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
g = ctypes.WinDLL("gdi32", use_last_error=True)
from PIL import Image
import wincapture
SIZES = (11, 12, 13, 14, 15, 16, 18, 20, 24)
LOOKS = (("#202124", "#ffffff"), ("#5f6368", "#f6f6f8"), ("#e8eaed", "#26272b"), ("#1a73e8", "#ffffff"), ("#ffffff", "#6a4bd8"), ("#d93025", "#fff8e1"))
TEXTS = ("Export settings", "Save a copy", "Recent file number 7", "Background layer", "Opacity: 75%", "Choose a folder")

def rows():
    """(x, y, размер, жирный, буквы, фон, текст)"""
    out, y = [], 10
    for i, s in enumerate(SIZES):
        for bold in (False, True):
            for j, (ink, paper) in enumerate(LOOKS):
                out.append((10 + j * 225, y, s, bold, ink, paper, TEXTS[(i + j) % len(TEXTS)]))
            y += s + 16
    return out, 10 + len(LOOKS) * 225, y

TK = r'''
import ctypes, json, sys
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import tkinter as tk
rows, w, h = json.loads(sys.argv[1]); r = tk.Tk(); r.title("Samples tk"); r.geometry(f"{w}x{h}+0+0")
c = tk.Canvas(r, bg="#ffffff", highlightthickness=0); c.pack(fill="both", expand=True)
for x, y, s, bold, ink, paper, text in rows:
    c.create_rectangle(x - 6, y - 5, x + 212, y + s + 9, fill=paper, outline="")
    c.create_text(x, y, text=text, fill=ink, anchor="nw", font=("Segoe UI", -s, "bold" if bold else "normal"))
r.after(400, lambda: (r.lift(), r.focus_force())); r.mainloop()
'''

class RECT(ctypes.Structure): _fields_ = [("l", W.LONG), ("t", W.LONG), ("r", W.LONG), ("b", W.LONG)]
for f, a, res in ((u.GetDC, [W.HWND], W.HDC), (u.ReleaseDC, [W.HWND, W.HDC], ctypes.c_int), (g.CreateCompatibleDC, [W.HDC], W.HDC), (g.CreateCompatibleBitmap, [W.HDC, ctypes.c_int, ctypes.c_int], W.HBITMAP),
                  (g.SelectObject, [W.HDC, W.HGDIOBJ], W.HGDIOBJ), (g.DeleteObject, [W.HGDIOBJ], W.BOOL), (g.DeleteDC, [W.HDC], W.BOOL), (u.PrintWindow, [W.HWND, W.HDC, W.UINT], W.BOOL),
                  (g.GetDIBits, [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_void_p, W.UINT], ctypes.c_int), (u.GetWindowRect, [W.HWND, ctypes.POINTER(RECT)], W.BOOL)):
    f.argtypes, f.restype = a, res

def printed(hwnd, flag=2):
    q = RECT(); u.GetWindowRect(hwnd, ctypes.byref(q)); w, h = q.r - q.l, q.b - q.t
    dc = u.GetDC(None); mem = g.CreateCompatibleDC(dc); bmp = g.CreateCompatibleBitmap(dc, w, h); old = g.SelectObject(mem, bmp)
    ok = u.PrintWindow(hwnd, mem, flag); g.SelectObject(mem, old)
    head = (ctypes.c_uint32 * 10)(40, w, (-h) & 0xFFFFFFFF, 1 | 32 << 16); buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mem, bmp, 0, h, buf, head, 0); g.DeleteObject(bmp); g.DeleteDC(mem); u.ReleaseDC(None, dc)
    return ok, Image.frombuffer("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1), (q.l, q.t)

def compare(name, hwnd):
    seen = wincapture.window_rect(hwnd); live = wincapture.grab(seen).convert("RGB"); best = {}
    for flag in (0, 2):
        t = time.perf_counter(); n = 5
        for _ in range(n): ok, img, at = printed(hwnd, flag)
        ms = (time.perf_counter() - t) / n * 1000
        cut = img.crop((seen[0] - at[0], seen[1] - at[1], seen[2] - at[0], seen[3] - at[1])); from PIL import ImageChops, ImageStat
        d = ImageStat.Stat(ImageChops.difference(cut, live).convert("L")).mean[0]; same = ImageChops.difference(cut, live).convert("L").point(lambda v: 255 if v > 8 else 0); print(f"   PrintWindow flag={flag}: ok={ok} {ms:.1f} мс, разница {d:.2f}, другой доля {ImageStat.Stat(same).mean[0] / 255:.4f}")
    t = time.perf_counter()
    for _ in range(5): wincapture.grab(seen)
    print(f"{name}: окно {seen}, снимок экрана {(time.perf_counter() - t) / 5 * 1000:.1f} мс", flush=True)

def send(name, img):
    b = io.BytesIO(); img.save(b, "PNG", optimize=True); d = base64.b64encode(b.getvalue()).decode(); print(f"@@ {name} {len(d)}"); [print("@" + d[i:i + 3000]) for i in range(0, len(d), 3000)]; sys.stdout.flush()

def edge():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if Path(p).exists(): return p

def main():
    all_rows, w, h = rows(); mon = wincapture.monitors()[0]; print("экран", mon, "строк", len(all_rows), "размер", w, h)
    # на маленький экран всё сразу не помещается: два окна по три вида
    tmp = Path(os.environ["RUNNER_TEMP"]); H = mon["work"][3] - mon["work"][1]
    for part in (0, 1):
        mine = [(r[0] - part * 675, *r[1:]) for r in all_rows if part * 3 <= (r[0] - 10) // 225 < part * 3 + 3]; script = tmp / "tk_samples.py"; script.write_text(TK, "utf-8")
        p = subprocess.Popen([sys.executable, str(script), json.dumps([mine, 690, h])]); time.sleep(3); hwnd = u.FindWindowW(None, "Samples tk"); u.SetForegroundWindow(hwnd); time.sleep(.5)
        r = wincapture.window_rect(hwnd); q = RECT(); u.GetClientRect(hwnd, ctypes.byref(q)); pt = W.POINT(0, 0); u.ClientToScreen(hwnd, ctypes.byref(pt)); client = (pt.x, pt.y, pt.x + q.r, min(pt.y + q.b, mon["rect"][3]))
        send(f"tk{part}", wincapture.grab(client).convert("RGB")); print("rows", part, json.dumps(mine)); compare(f"tk{part}", hwnd); p.kill(); time.sleep(.5)
        page = tmp / f"s{part}.html"; page.write_text("<!doctype html><meta charset=utf-8><title>Samples web</title><body style='margin:0;background:#fff;font-family:\"Segoe UI\"'>" + "".join(
            f"<div style='position:absolute;left:{x-6}px;top:{y-5}px;width:218px;height:{s+14}px;background:{paper}'></div><div style='position:absolute;left:{x}px;top:{y}px;font-size:{s}px;line-height:{s+4}px;white-space:nowrap;color:{ink};font-weight:{700 if bold else 400}'>{text}</div>"
            for x, y, s, bold, ink, paper, text in mine), "utf-8")
        exe = edge(); p = subprocess.Popen([exe, f"--app={page.as_uri()}", "--window-position=0,0", f"--window-size=706,{H}", "--no-first-run", f"--user-data-dir={tmp / 'edge'}", "--disable-features=msEdgeSidebarV2"]); time.sleep(9)
        found = []
        CB = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        def cb(hw, _):
            if "Samples web" in wincapture.window_title(hw) and u.IsWindowVisible(hw): found.append(hw)
            return True
        u.EnumWindows(CB(cb), 0); hwnd = found[0] if found else None; print("браузер", exe, found)
        if hwnd:
            u.SetForegroundWindow(hwnd); time.sleep(1); r = wincapture.window_rect(hwnd); send(f"web{part}", wincapture.grab((r[0], r[1], r[2], min(r[3], mon["rect"][3]))).convert("RGB")); compare(f"web{part}", hwnd)
        subprocess.run(["taskkill", "/f", "/im", Path(exe).name], capture_output=True); time.sleep(1)
    p = subprocess.Popen(["explorer.exe", "C:\\"]); time.sleep(5)
    hwnd = u.GetForegroundWindow(); print("проводник:", wincapture.window_info(hwnd)); compare("explorer", hwnd)
    p = subprocess.Popen(["notepad.exe"]); time.sleep(4); hwnd = u.GetForegroundWindow(); print("блокнот:", wincapture.window_info(hwnd)); compare("notepad", hwnd)
    print("DWMSYNC", flush=True)
main()
