"""Настоящая Windows, второй экран 2560x1600 со 150 %: перевод с экрана от клавиши до надписей поверх чужого окна."""
import base64, ctypes, io, json, os, re, shutil, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
HERE, ROOT = Path(__file__).resolve().parent, Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(HERE)]
u = ctypes.WinDLL("user32", use_last_error=True); u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
import psutil
from PIL import Image
import screens, wincapture
SHOTS = HERE / "shots"; SHOTS.mkdir(exist_ok=True)
TR = {"File": "Файл", "Edit": "Правка", "Image": "Изображение", "Layer": "Слой", "Select": "Выделение", "Filter": "Фильтр", "View": "Вид", "Window": "Окно", "Help": "Справка",
      "Export your artwork": "Экспорт твоей работы", "Embed color profile": "Встроить цветовой профиль", "Include hidden layers": "Со скрытыми слоями", "Open the folder after export": "Открыть папку после экспорта",
      "Choose a format and a folder for your picture. Transparent areas stay transparent only in PNG files, all other formats fill them with white.":
      "Выбери формат и папку для картинки. Прозрачные места останутся прозрачными только в PNG, остальные форматы зальют их белым.",
      "Save a copy": "Сохранить копию", "Cancel": "Отмена", "Layers": "Слои", "Background": "Фон", "Shadow under the cat": "Тень под котом", "Outline": "Контур", "Text layer": "Текстовый слой", "Opacity: 75%": "Непрозрачность: 75%"}
ASKED = []

class Model(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b'{"data":[{"id":"gpt-6.2-sol"}]}')
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); said = body["messages"][-1]["content"]
        said = said if isinstance(said, str) else " ".join(p.get("text", "") for p in said)
        rows = re.findall(r"(?m)^\[(\d+)\] (.*?)(?: \{\d+\})?$", said); ASKED.append([t for _, t in rows]); out = []
        for n, t in rows:
            m = re.fullmatch(r"Recent file number (\d+)", t); t = t.replace(" / ", " ")
            out.append(f"[{n}] " + (f"Недавний файл номер {m[1]}" if m else TR.get(t, "=")))
        self.send_response(200); self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json"); self.end_headers()
        if body.get("stream"):
            time.sleep(.7)
            for line in out: self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": line + "\n"}}]}) + "\n\n").encode()); self.wfile.flush(); time.sleep(.05)
            self.wfile.write(b"data: [DONE]\n\n")
        else: self.wfile.write(json.dumps({"choices": [{"message": {"content": "\n".join(out)}}]}).encode())

def ask(code):
    with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8098/", code.encode()), timeout=60) as r: return json.loads(r.read())
def until(code, sec=20, every=.03):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if ask(code): return True
        time.sleep(every)
    return False
def key(*vks):
    for v in vks: u.keybd_event(v, 0, 0, 0); time.sleep(.03)
    for v in reversed(vks): u.keybd_event(v, 0, 2, 0); time.sleep(.03)
def mouse(flag, data=0): u.mouse_event(flag, 0, 0, data, 0)
def move(x, y): u.SetCursorPos(int(x), int(y)); time.sleep(.02)
def drag(rect, middle=None):
    move(rect[0], rect[1]); mouse(2); time.sleep(.05)
    for i in range(1, 16):
        move(rect[0] + (rect[2] - rect[0]) * i / 15, rect[1] + (rect[3] - rect[1]) * i / 15)
        if i == 11 and middle: time.sleep(.15); middle()
    mouse(4)
def shot(name, rect, scale=1.0):
    img = wincapture.grab(rect).convert("RGB")
    img.save(SHOTS / f"{name}.png"); return img
def memory(pid):
    """Память окна и всех его процессов, МБ (без WebView2)."""
    out = {}
    for p in [psutil.Process(pid), *psutil.Process(pid).children(recursive=True)]:
        try:
            if "webview" not in p.name().lower(): out[("окно" if p.pid == pid else "чтение" if "--serve" in p.cmdline() else p.name())] = round(p.memory_info().private / 2 ** 20)
        except psutil.Error: pass
    return out
fails = 0
def check(name, ok, extra=""):
    global fails; fails += not ok; print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"), flush=True)
def events(path): return Path(path).read_text("utf-8").split("\n")[:-1] if Path(path).exists() else []

def run(old):
    app = Path(os.environ["RUNNER_TEMP"]) / ("old" if old else "new"); shutil.rmtree(app, ignore_errors=True)
    shutil.copytree(ROOT, app, ignore=shutil.ignore_patterns(".git", ".github", "tests", "tools"))
    if not old and (Path(os.environ["RUNNER_TEMP"]) / "old" / "models").exists(): shutil.copytree(Path(os.environ["RUNNER_TEMP"]) / "old" / "models", app / "models", dirs_exist_ok=True)
    (app / "config.json").write_text(json.dumps({"api_format": "openai", "base_url": "http://127.0.0.1:8099/v1", "api_key": "x", "model": "gpt-6.2-sol", "voice_enabled": False, "update_check": False,
        "program": "illustrator", "friendly": False, "always_on_top": True, "width": 460, "height": 640}), "utf-8")
    p = subprocess.Popen([sys.executable, str(HERE / "app.py"), str(app), "8098"], env=os.environ | ({"OLD_WINDOWS": "1"} if old else {}))
    for _ in range(80):
        time.sleep(.5)
        try:
            if ask("bool(api and api._started.is_set())"): break
        except OSError: pass
    time.sleep(6); print(f"\n=== {'старая Windows: перевод виден в снимках' if old else 'обычная Windows'}; снимки без наших окон: {ask('bool(api._overlay.capture_safe)')}; память {memory(p.pid)}", flush=True)
    if old:
        print("чтение:", ask("api._painter_info()['screen']")); t = time.monotonic(); ask("api.screen_setup()")
        check("reading is installed by the program itself", until("not api._setup or api._setup.get('state') == 'error'", 400, .5) and ask("api._painter_info()['screen']['ready']"), ask("api._setup"))
        print(f"поставилось за {time.monotonic() - t:.0f} с, клавиша: {ask(chr(97) + 'pi._painter_info()')['screen']['hotkey']}, ошибка клавиши: {ask('api._screen_hotkey_error')!r}, память {memory(p.pid)}", flush=True)
    mons = sorted(wincapture.monitors(), key=lambda m: -m["scale"])
    for m in mons: case(app, p.pid, m, old)
    in_window(app, p.pid, mons[0], old)
    print("память после всего:", memory(p.pid)); ask("api._reader.close()"); time.sleep(2); print("чтение закрылось:", memory(p.pid)); ask("[api._painters.clear(), api._overlay.hide(), __import__('gc').collect()]"); time.sleep(2); print("без последнего перевода:", memory(p.pid), flush=True)
    print("журнал:\n" + "\n".join(l[:300] for l in (app / "tutor.log").read_text("utf-8", "replace").splitlines() if re.search("ERROR|Traceback|Error|screen translation|ocr|view changed|exclude|hotkey", l))[-3500:], flush=True)
    p.kill(); time.sleep(2)

def lines(img, scale):
    import ocr
    global READER
    try: READER
    except NameError: READER = ocr.Reader(Path(os.environ["RUNNER_TEMP"]) / "old" / "models" / "ocr")
    return [(l.text, tuple(round(v) for v in l.box)) for l in READER.lines(img, scale)]

def case(app, pid, mon, old):
    L, T, R, B = mon["rect"]; k = mon["scale"]; tag = f"{'old' if old else 'new'}{round(k * 100)}"
    print(f"\n--- экран {mon['rect']} {round(k * 100)} %", flush=True)
    w, h = min(R - L - 40, round(760 * k)), min(B - T - 120, round(560 * k)); x, y = L + 20, T + 20; log = str(Path(os.environ["RUNNER_TEMP"]) / f"{tag}.txt"); Path(log).unlink(missing_ok=True)
    title = f"Cat Studio {tag}"; win = subprocess.Popen([sys.executable, str(HERE / "window.py"), str(x), str(y), str(w), str(h), str(k), title, log]); time.sleep(3)
    hwnd = u.FindWindowW(None, title); rect = wincapture.window_rect(hwnd); u.SetForegroundWindow(hwnd); time.sleep(.6)
    own = ask("api._own()"); wide, high = round(460 * k), round(640 * k); u.SetWindowPos(own, -1, x + w - wide // 2, y + 60, wide, high, 0x0010); time.sleep(1.5)   # Репетитор закрывает часть чужого окна
    shot(tag + "_0_before", mon["rect"])
    place = (rect[0] + 12, rect[1] + 33, rect[2] - 12, rect[3] - 14)
    move(L + 60, T + 40)
    t = time.monotonic(); key(0x10, 0x78); check("Shift+F9: the screen goes dark", until("bool(api._picker._drag)", 6)); dark = time.monotonic() - t; time.sleep(.5)
    shot(tag + "_1_dark", mon["rect"]); check("our own window stepped aside", ask("api._own() and not __import__('ctypes').windll.user32.IsWindowVisible(api._own())") or not wincapture.user32.IsWindowVisible(own))
    drag(place, lambda: shot(tag + "_2_drag", mon["rect"])); t = time.monotonic()
    until("api._overlay.visible", 8); first = time.monotonic() - t; time.sleep(.12); shot(tag + "_3_reading", mon["rect"])
    until("not api._busy", 60); whole = time.monotonic() - t; time.sleep(.9)
    after = shot(tag + "_4_done", mon["rect"]); print(f"темнота через {dark:.2f} с, лист через {first:.2f} с, перевод через {whole:.2f} с (сама модель около {.7 + .05 * len(ASKED[-1]) if ASKED else 0:.1f} с), память {memory(pid)}", flush=True)
    check("the sheet is on the screen and stays", ask("api._overlay.visible"))
    check("our window is back", bool(wincapture.user32.IsWindowVisible(own)))
    print("окно Репетитора:", wincapture.window_rect(own), "подсмотреть под перевод:", ask("api._spaces['translate']['conv'].all_turns()[-2].images[0].peek"), "как смотрит: лист не виден в снимках =", ask("api._overlay.capture_safe"))
    if old:
        u.ShowWindow(own, 0); time.sleep(1.2); after = shot(tag + "_5_clean", mon["rect"]); u.ShowWindow(own, 8)
        got = lines(after.crop((rect[0] - L, rect[1] - T, rect[2] - L, rect[3] - T)), k); print("стало:", got[:26], flush=True)
    # то же место пробелом: каждый раз без мышки
    last = "api._spaces['translate']['conv'].all_turns()[-2].images[0].screen"; where = ask(last); n = ask("len(api._spaces['translate']['conv'].all_turns())")
    u.SetForegroundWindow(hwnd); move(L + 60, T + 40); key(0x10, 0x78); until("bool(api._picker._drag)", 6); time.sleep(.4); shot(tag + "_6_again", mon["rect"]); key(0x20); until("api._busy", 8); until("not api._busy", 60); time.sleep(1.2)
    check("Space: the same place once more", ask(last) == where and ask("len(api._spaces['translate']['conv'].all_turns())") == n + 2 and ask("api._overlay.visible") and not any("space" in e for e in events(log)), (ask(last), where))
    seen = "(lambda s: [len(s.hidden), len(s._plates), sorted(b.text[:20] for b in s._painter.found if b.n in s.hidden)])(api._view_watch)"; print("спрятано сначала:", ask(seen)); u.ShowWindow(own, 0); time.sleep(1.5); print("спрятано без нашего окна:", ask(seen))
    n = len(events(log)); bx, by = rect[0] + (rect[2] - rect[0] - w) // 2 + round(90 * k), rect[1] + (rect[3] - rect[1] - h) + round(285 * k) - 8
    move(bx, by); mouse(2); mouse(4); time.sleep(.5); check("a click goes through to the real button", "щелчок Save a copy" in events(log)[n:], events(log)[n:])
    time.sleep(3); check("still there, every label", ask("api._overlay.visible") and ask(seen)[0] == 0, ask(seen))
    mx, my = rect[0] + round(60 * k), rect[1] + round(150 * k); move(mx, my); mouse(8); mouse(16); t = time.monotonic(); part = until("0 < len(api._view_watch.hidden) < len(api._view_watch._plates)", 4); spent = time.monotonic() - t; time.sleep(.3); shot(tag + "_7_menu", mon["rect"])
    check("a menu opened: the labels under it step aside", part, ask(seen)); print(f"за {spent:.1f} с:", ask(seen)); move(rect[2] - round(30 * k), rect[3] - round(40 * k)); mouse(2); mouse(4)
    check("the menu is closed: they are back", until("api._view_watch and not api._view_watch.hidden", 5), ask(seen))
    move(rect[0] + 200, rect[1] + 300); mouse(0x0800, ctypes.c_ulong(-120).value); t = time.monotonic(); gone = until("api._view_watch and len(api._view_watch.hidden) >= len(api._view_watch._plates) - 1", 4); check("the page was scrolled: the labels go away", gone and "колесо" in events(log), ask(seen)); print(f"за {time.monotonic() - t:.1f} с")
    mouse(0x0800, 120); check("scrolled back: they return", until("api._view_watch and not api._view_watch.hidden", 5), ask(seen))
    n = len(events(log)); key(0x1B); time.sleep(.6); check("Esc removes the sheet and does not reach the program", not ask("api._overlay.visible") and not any("Escape" in e for e in events(log)[n:]), events(log)[n:])
    key(0x1B); time.sleep(.4); check("the next Esc is again for the program", any("Escape" in e for e in events(log)), events(log)); u.ShowWindow(own, 8)
    move(L + 60, T + 40); key(0x10, 0x78); until("bool(api._picker._drag)", 6); time.sleep(.3); key(0x1B); time.sleep(.6)
    check("Esc while choosing: nothing happens", not ask("bool(api._picker._drag)") and not ask("api._busy") and not ask("api._overlay.visible") and bool(wincapture.user32.IsWindowVisible(own)))
    key(0x10, 0x78); until("bool(api._picker._drag)", 6); time.sleep(.3); key(0x0D); until("api._busy", 8); until("not api._busy", 90); time.sleep(1.2)
    rec = ask("(lambda t: [list(t.images[0].screen), len(t.text)])(api._spaces['translate']['conv'].all_turns()[-2])"); check("Enter: this whole monitor", rec[0] == [L, T, R, B] and ask("api._overlay.visible"), rec); shot(tag + "_8_whole", mon["rect"]); print("весь экран:", ask(seen))
    u.ShowWindow(own, 0); u.SetForegroundWindow(hwnd); move(rect[0] + 200, rect[1] + 300); time.sleep(1.5); mouse(0x0800, ctypes.c_ulong(-120).value); check("a part of the big screen was scrolled: labels go away only there", until("api._view_watch and 8 < len(api._view_watch.hidden)", 5), ask(seen)); shot(tag + "_9_part", mon["rect"]); print("прокрутила окно:", ask(seen))
    cpu = psutil.Process(pid); cpu.cpu_percent(); time.sleep(4); calm = cpu.cpu_percent(); [move(rect[0] + 200 + i % 9, rect[1] + 300) or time.sleep(.03) for i in range(80)]; print(f"процессор окна: ничего не трогаю {calm:.0f} %, двигаю мышь {cpu.cpu_percent():.0f} % одного ядра")
    key(0x1B); u.ShowWindow(own, 8); move(x + w + 40 if x + w + 60 < R else x + 5, y + h // 2); win.kill(); time.sleep(.5)

def in_window(app, pid, mon, old):
    """Переводчик открыт в окне: вопрос и ответ видны в ленте, а перевод всё равно ложится поверх чужого окна."""
    L, T, R, B = mon["rect"]; k = mon["scale"]; x, y = L + 20, T + 20; log = str(Path(os.environ["RUNNER_TEMP"]) / "feed.txt")
    win = subprocess.Popen([sys.executable, str(HERE / "window.py"), str(x), str(y), str(round(760 * k)), str(round(560 * k)), str(k), "Cat Studio feed", log]); time.sleep(3)
    hwnd = u.FindWindowW(None, "Cat Studio feed"); rect = wincapture.window_rect(hwnd); own = ask("api._own()")
    u.SetWindowPos(own, -1, x + round(790 * k), y, round(460 * k), round(700 * k), 0x0010); ask("api._window.evaluate_js(\"document.querySelector('#bTr').click()\")"); time.sleep(2)
    u.SetForegroundWindow(hwnd); move(rect[0] + 40, rect[1] + 60); key(0x10, 0x78); until("bool(api._picker._drag)", 6); time.sleep(.3)
    drag((rect[0] + 12, rect[1] + round(34 * k), rect[2] - 12, rect[1] + round(330 * k))); until("api._busy", 8); time.sleep(.5); until("not api._busy", 60); time.sleep(2)
    check("with the translator open the answer is in the feed too", ask("api._window.evaluate_js(\"document.querySelectorAll('.msg.ai .trpic').length\")") >= 1 and ask("api._overlay.visible"))
    print("окно Репетитора:", wincapture.window_rect(own), bool(wincapture.user32.IsWindowVisible(own))); shot(("old" if old else "new") + "_feed", mon["rect"]); key(0x1B); time.sleep(.5); win.kill(); time.sleep(.5)

def main():
    screens.second(2560, 1600, 150); print("экраны:", [(m["rect"], m["primary"], m["scale"]) for m in wincapture.monitors()], flush=True)
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8099), Model).serve_forever, daemon=True).start()
    try: run(True); run(False)
    finally:
        print("\nfails:", fails, flush=True)
        for f in sorted(SHOTS.glob("*.png")):
            if not f.name.startswith("old") or not any(x in f.name for x in ("150_0_", "_5_", "150_7_", "150_1_", "150_2_", "100_7_")): continue
            b = io.BytesIO(); Image.open(f).save(b, "JPEG", quality=88); d = base64.b64encode(b.getvalue()).decode()
            print(f"@@ {f.stem} {len(d)}"); [print("@" + d[i:i + 3000]) for i in range(0, len(d), 3000)]
main()
