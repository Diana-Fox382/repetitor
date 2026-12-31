"""Второй экран 2560x1600 со 150 %, весь Репетитор и «идеальная» модель: насколько пометка мимо мишени, в пикселях экрана."""
import base64, ctypes, io, json, os, re, shutil, subprocess, sys, threading, time
from ctypes import wintypes as W
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
HERE, ROOT = Path(__file__).resolve().parent, Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
u = ctypes.WinDLL("user32", use_last_error=True)
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
import mss
from PIL import Image, ImageChops, ImageDraw, ImageStat
import aim, overlay, wincapture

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

def screens():
    return [(m["rect"], m["primary"], round(m["scale"] * 100)) for m in wincapture.monitors()]

def blobs(img, good, least=12):
    """Центры пятен нужного цвета."""
    px, (w, h) = img.load(), img.size; pts = {(x, y) for y in range(h) for x in range(w) if good(*px[x, y][:3])}; out = []
    while pts:
        q, grp = [pts.pop()], []
        while q:
            p = q.pop(); grp.append(p)
            for d in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
                k = p[0] + d[0], p[1] + d[1]
                if k in pts: pts.remove(k); q.append(k)
        if len(grp) >= least:
            xs, ys = [p[0] for p in grp], [p[1] for p in grp]; out.append(((min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys) + 1) / 2, max(xs) - min(xs) + 1))
    return sorted(out, key=lambda b: (round(b[1] / 40), b[0]))
pink = lambda r, g, b: r > 180 and b > 180 and g < 110
green = lambda r, g, b: g > 190 and r < 90 and b < 90
SEEN, KINDS = [], []

def read_sheet(img):
    """Лист с мишенями: где красные крестики и какая рядом буква."""
    out = {}; tiles = {}
    for n in aim.LETTERS:
        t = Image.new("RGB", (26, 26), (243, 244, 247)); ImageDraw.Draw(t).text((0, 0), n, fill=(20, 24, 34), font=overlay.font(20, True)); tiles[n] = t
    for x, y, _ in blobs(img, lambda r, g, b: r > 190 and g < 90 and b < 110, 8):
        x, y = round(x - .5), round(y - .5); got = img.crop((x + 18, y - 11, x + 44, y + 15))
        out[min(tiles, key=lambda n: sum(ImageStat.Stat(ImageChops.difference(got, tiles[n])).sum))] = (x, y)
    return out

def cells(img):
    """Кусочки на увеличенном листе: фон между ними (24, 24, 28)."""
    dark = lambda p: max(abs(p[0] - 24), abs(p[1] - 24), abs(p[2] - 28)) < 6
    px, (w, h) = img.load(), img.size; out, y = [], 44
    while y < h - 20:
        x, low = 14, y
        while x < w - 20:
            if all(dark(px[x + 2, y + j]) for j in (2, 9, 17)): break
            x2 = x
            while x2 < w and not all(dark(px[x2, y + j]) for j in (2, 9, 17)): x2 += 1
            y2 = y
            while y2 < h and not all(dark(px[x + j, y2]) for j in (2, 9, 17)): y2 += 1
            out.append((x, y, x2, y2)); low = max(low, y2); x = x2 + 14
        if low == y: break
        y = low + 14 + 30
    return out

class Perfect(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b'{"data":[]}')
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        urls = [p["image_url"]["url"] for m in body["messages"] if isinstance(m["content"], list) for p in m["content"] if p["type"] == "image_url"]
        text = "Готово."
        if urls:
            img = Image.open(io.BytesIO(base64.b64decode(urls[-1].split(",")[1]))).convert("RGB"); w, h = img.size; k = 1.0
            if "tile" in body["model"]: k = min(1, 2048 / max(w, h), 768 / min(w, h))      # как GPT-4o, 4.1 и 5.1: видит сжатое и отвечает в сжатых точках
            rules = body["messages"][0]["content"]; dx, dy = (17, -12) if "sloppy" in body["model"] else (0, 0)
            if rules == aim.SHEET_RULES:
                got = read_sheet(img); KINDS.append(f"лист {w}x{h}: {''.join(sorted(got))}")
                text = "\n".join(f'<circle id="{n}" cx="{x*k:.1f}" cy="{y*k:.1f}" r="14"/>' for n, (x, y) in got.items())
            elif rules == aim.LOOK_RULES:
                rows = []; got = cells(img)
                for i, (x1, y1, x2, y2) in enumerate(got, 1):
                    c = blobs(img.crop((x1, y1, x2, y2)), pink, 12)
                    if not c: rows.append(f"{i}: нет"); continue
                    x, y, d = min(c, key=lambda q: (q[0] - (x2 - x1) / 2) ** 2 + (q[1] - (y2 - y1) / 2) ** 2)
                    rows.append(f'<rect id="{i}" x="{(x1+x-d/2)*k:.1f}" y="{(y1+y-d/2)*k:.1f}" width="{d*k:.1f}" height="{d*k:.1f}"/>')
                KINDS.append(f"второй взгляд {w}x{h}: кусочков {len(got)}"); text = "\n".join(rows)
            else:
                c = blobs(img, pink, 4)[:6]; SEEN.append((w, h, k, len(c)))
                text = "Вот они.\n```overlay 1\n" + "\n".join(f'<g data-what="розовая мишень"><circle cx="{(x+dx)*k:.1f}" cy="{(y+dy)*k:.1f}" r="{13*k:.1f}" fill="none" stroke="#00ff00" stroke-width="3"/></g>' for x, y, _ in c) + "\n```"
        self.send_response(200); self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json"); self.end_headers()
        if body.get("stream"):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": text}}]}) + "\n\ndata: [DONE]\n\n").encode())
        else: self.wfile.write(json.dumps({"choices": [{"message": {"content": text}}]}).encode())

def key(vk):
    u.keybd_event(vk, 0, 0, 0); time.sleep(.05); u.keybd_event(vk, 0, 2, 0)

def shot(rect):
    with mss.mss() as s:
        g = s.grab({"left": rect[0], "top": rect[1], "width": rect[2] - rect[0], "height": rect[3] - rect[1]}); return Image.frombytes("RGB", g.size, g.bgra, "raw", "BGRX")

def case(name, rect, dpi, mode, app_title):
    # место окна задаётся в точках, как их видит само окно: растянутому окну и окну со своим масштабом нужны разные числа, проверяем по факту
    x, y = rect[0] + 60, rect[1] + 60
    p = subprocess.Popen([sys.executable, str(HERE / "window.py"), str(dpi), str(x), str(y), "900", "620", mode, app_title])
    time.sleep(3.5); n = len(SEEN); hwnd = u.FindWindowW(None, app_title); r = wincapture.window_rect(hwnd) if hwnd else None
    u.SetForegroundWindow(hwnd); time.sleep(.8); before = shot(rect); key(0x78)
    for _ in range(60):
        time.sleep(.25)
        if len(SEEN) > n: break
    time.sleep(9); after = shot(rect); after.save(HERE / f"{re.sub('[^0-9a-z]+', '_', app_title.lower())}.png")
    a, b = blobs(before, pink), blobs(after, green, 60)
    d = [(round(q[0] - t[0], 1), round(q[1] - t[1], 1)) for q in b for t in [min(a, key=lambda t: (q[0] - t[0]) ** 2 + (q[1] - t[1]) ** 2)]] if a else []
    print(f"{name}\n    окно {r}, снимок {SEEN[-1] if len(SEEN) > n else 'не пришёл'}; мишеней {len(a)}, пометок {len(b)}, мимо (x, y): {d}\n    запросы: {KINDS}", flush=True)
    KINDS.clear()
    p.kill(); key(0x1B); time.sleep(1)

def main():
    names = [n for n, *_ in paths()]; print("экраны:", names, screens())
    main_name = next(n for n, *_ in paths() if True)
    second = [n for n in names if n != main_name]
    if second:
        s = second[0]; print("разрешение:", place(s, 2560, 1600, screens()[0][0][2], 0), "масштаб:", scale(s, 150)); time.sleep(3)
    print("стало:", screens(), flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", 8099), Perfect); threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = {"api_format": "openai", "base_url": "http://127.0.0.1:8099/v1", "api_key": "x", "auto_send": True, "voice_enabled": False, "update_check": False,
            "marks_animation": "off", "program": "illustrator", "friendly": False, "always_on_top": False, "width": 420, "height": 560}
    for model in ("tile", "sloppy", "tile-sloppy"):
        app = Path(os.environ["RUNNER_TEMP"]) / model; shutil.rmtree(app, ignore_errors=True)
        shutil.copytree(ROOT, app, ignore=shutil.ignore_patterns(".git", ".github", "tests", "tools")); (app / "config.json").write_text(json.dumps(base | {"model": model}), "utf-8")
        t = subprocess.Popen([sys.executable, str(HERE / "app.py"), str(app)]); time.sleep(16); print(f"\n=== модель {model}, Репетитор {'работает' if t.poll() is None else 'упал'}", flush=True)
        for rect, primary, pc in screens():
            for dpi, how in ((2, "свой масштаб"), (1, "общий масштаб")):
                for mode in ("normal", "max"):
                    if (dpi != 2) == (mode == "max"): continue
                    case(f"{'основной' if primary else 'второй'} {rect[2]-rect[0]}x{rect[3]-rect[1]} {pc}%, окно: {how}, {'развёрнуто' if mode == 'max' else 'обычное'}", rect, dpi, mode, f"Kot {model} {pc} {dpi} {mode}")
        t.kill(); time.sleep(2)
        log = (app / "tutor.log").read_text("utf-8", "replace").splitlines(); print("\n".join(l[:300] for l in log if "ERROR" in l or "Traceback" in l or "capture mode" in l or "marks:" in l or "aim of" in l or "second look" in l)[-3500:], flush=True)
main()
