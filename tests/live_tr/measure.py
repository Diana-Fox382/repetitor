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

TURNS = "len(api._spaces['translate']['conv'].all_turns())"
SEEN = "(lambda s: [len(s.hidden), len(s._plates)] if s and hasattr(s, '_plates') else None)(api._view_watch)"
ON = "bool(api._overlay.visible and api._view_watch and api._view_watch.done and not api._busy)"
SHOWN = "[c for c in [getattr(api._overlay, '_rect', None), list(api._again[0])] if c]"

def window(mon, title, log, at=(20, 20)):
    L, T, R, B = mon["rect"]; k = mon["scale"]; w, h = min(R - L - 40, round(760 * k)), min(B - T - 120, round(560 * k))
    Path(log).unlink(missing_ok=True)
    win = subprocess.Popen([sys.executable, str(HERE / "window.py"), str(L + at[0]), str(T + at[1]), str(w), str(h), str(k), title, log]); time.sleep(3)
    hwnd = u.FindWindowW(None, title); u.SetForegroundWindow(hwnd); time.sleep(.6)
    return win, hwnd, wincapture.window_rect(hwnd)

def put(own, x, y, w, h):
    """Поставить окно Репетитора. После сворачивания и возврата оно должно двигаться как раньше."""
    print("  окно Репетитора:", wincapture.window_rect(own), "свёрнуто:", ask("api._folded"), "развёрнуто на весь экран:", ask("api._maxed"), "своё окно то же:", ask("api._own()") == own, flush=True)
    r = u.SetWindowPos(ctypes.c_void_p(own), ctypes.c_void_p(-1), x, y, w, h, 0x0010); e = ctypes.get_last_error(); time.sleep(.1); a = wincapture.window_rect(own); time.sleep(1.2)
    print("  поставили:", r, e, a, "и чуть позже:", wincapture.window_rect(own), "просили", (x, y, w, h), flush=True)

def press(what, want=True, sec=40):
    t = time.monotonic(); n = len(ASKED); key(0x77); ok = until(ON if want else "not api._overlay.visible", sec); spent = time.monotonic() - t
    print(f"  F8, {what}: {spent:.2f} с, вопросов модели {len(ASKED) - n}", flush=True); return ok, ASKED[n:]

def case(app, pid, mon, old):
    L, T, R, B = mon["rect"]; k = mon["scale"]; tag = f"{'old' if old else 'new'}{round(k * 100)}"
    print(f"\n--- экран {mon['rect']} {round(k * 100)} %", flush=True)
    log = str(Path(os.environ["RUNNER_TEMP"]) / f"{tag}.txt"); win, hwnd, rect = window(mon, f"Cat Studio {tag}", log); own = ask("api._own()")
    ask("[api._laid.clear(), setattr(api, '_again', None)]"); ask("api.eye_fold()"); time.sleep(1.5)
    check("the tutor is folded", ask("api._folded") and not wincapture.user32.IsWindowVisible(own)); u.SetForegroundWindow(hwnd)
    place = (rect[0] + 12, rect[1] + 33, rect[2] - 12, rect[3] - 14); move(L + 60, T + 40)
    key(0x77); check("F8 without a place: asks to choose it once", until("bool(api._picker._drag)", 6)); time.sleep(.5); shot(tag + "_1_dark", mon["rect"]); drag(place); until("api._busy", 8); until("not api._busy", 60); time.sleep(.9)
    check("the sheet is over the program, the tutor stays folded", ask(ON) and ask("api._folded"), ask(SEEN)); shot(tag + "_2_sheet", mon["rect"]); n = ask(TURNS)
    ok, asked = press("убрать", False); time.sleep(.4); check("F8 takes it off", ok and ask(TURNS) == n and not asked); shot(tag + "_3_off", mon["rect"])
    ok, asked = press("то же самое ещё раз"); time.sleep(.5); check("F8 lays the ready one without the model", ok and not asked and ask(TURNS) == n and ask(SEEN)[0] == 0, (asked, ask(SEEN))); shot(tag + "_4_ready", mon["rect"])
    press("убрать", False)
    move(rect[0] + 200, rect[1] + 300); mouse(0x0800, ctypes.c_ulong(-120).value); time.sleep(.6)
    ok, asked = press("прокрутила страницу"); flat = [t for a in asked for t in a]; time.sleep(.5); print("   спросили:", flat[:12], flush=True)
    check("the page was scrolled: only what is new goes to the model", ok and flat and "Save a copy" not in flat and "Cancel" not in flat and ask(TURNS) == n + 2, flat); shot(tag + "_5_scrolled", mon["rect"])
    mouse(0x0800, 120); gone = until("api._view_watch and not api._view_watch.fits", 6); check("scrolled back with the sheet on: it does not fit any more", gone, ask(SEEN))
    ok, asked = press("вернулась обратно, не убирая"); time.sleep(.5); check("then F8 translates at once instead of removing what is not seen, all is known already", ok and not [t for a in asked for t in a] and ask(SEEN)[0] == 0, (asked, ask(SEEN)))
    press("убрать", False)
    u.SetWindowPos(hwnd, 0, rect[0] + 90, rect[1] + 50, 0, 0, 0x0001 | 0x0004 | 0x0010); time.sleep(.8); now = wincapture.window_rect(hwnd); u.SetForegroundWindow(hwnd)
    ok, asked = press("окно сдвинули"); time.sleep(.5); got = ask("list(api._again[0])"); dx, dy = now[0] - rect[0], now[1] - rect[1]; moved = [place[0] + dx, place[1] + dy, place[2] + dx, place[3] + dy]
    check("the window was moved: the place went with it", ok and got == moved and ask(SEEN)[0] == 0, (got, moved, ask(SEEN), asked)); shot(tag + "_6_moved", mon["rect"]); press("убрать", False)
    ask("api._open_window()"); time.sleep(1.5); put(own, rect[0] + 90, rect[1] + 90, round(460 * k), round(600 * k)); u.SetForegroundWindow(hwnd); time.sleep(.5)
    ok, asked = press("окно Репетитора лежит поверх места"); time.sleep(.6); check("our window covers the place: it is not in the snapshot and comes back", ok and not asked and bool(wincapture.user32.IsWindowVisible(own)), (asked, ask(SEEN))); shot(tag + "_7_over", mon["rect"]); press("убрать", False)
    ask("api._laid.clear()"); key(0x77); until("api._sheet_busy", 6); time.sleep(.25); key(0x77); off = until("not api._overlay.visible", 2); key(0x77); ok = until(ON, 20)
    check("F8 before it is ready cancels, the next one starts again", off and ok and ask("api._cfg is not None"), ask(SEEN)); press("убрать", False)
    check("the program under it never noticed the key", not any("F8" in e for e in events(log)) and not any("F9" in e for e in events(log)), events(log))
    ask("api.eye_fold()"); time.sleep(1); ask("api._open_window()"); time.sleep(1); win.kill(); time.sleep(.5)

def in_window(app, pid, mon, old):
    """Переводчик открыт в окне: клавиша работает так же, а лента узнаёт о переводе."""
    k = mon["scale"]; log = str(Path(os.environ["RUNNER_TEMP"]) / "feed.txt"); win, hwnd, rect = window(mon, "Cat Studio feed", log); own = ask("api._own()")
    put(own, rect[0] + round(790 * k), rect[1], round(520 * k), round(700 * k)); ask("api._window.evaluate_js(\"document.querySelector('#bTr').click()\")"); time.sleep(2)
    cards = "api._window.evaluate_js(\"document.querySelectorAll('.msg.ai .trpic').length\")"; n = ask(cards); ask("[api._laid.clear(), setattr(api, '_again', ((%d, %d, %d, %d), None, None))]" % (rect[0] + 12, rect[1] + round(34 * k), rect[2] - 12, rect[1] + round(330 * k)))
    u.SetForegroundWindow(hwnd); ok, asked = press("переводчик открыт"); time.sleep(1.5); check("the feed shows what the key has translated", ok and ask(cards) == n + 1, (n, ask(cards))); shot(("old" if old else "new") + "_feed", mon["rect"])
    check("the button «Ещё раз» is there", ask("api._window.evaluate_js(\"[document.querySelector('#trAgain').hidden, document.querySelector('#trAgain').innerText]\")")[0] is False); press("убрать", False)
    print("state.json:", (app / "state.json").read_text("utf-8")); win.kill(); time.sleep(.5)

def main():
    screens.second(2560, 1600, 150); print("экраны:", [(m["rect"], m["primary"], m["scale"]) for m in wincapture.monitors()], flush=True)
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8099), Model).serve_forever, daemon=True).start()
    try: run(True); run(False)
    finally:
        print("\nfails:", fails, flush=True)
        for f in sorted(SHOTS.glob("*.png")):
            if not f.name.startswith("old") or not any(x in f.name for x in ("_2_", "_5_", "_6_", "_7_", "_feed")): continue
            b = io.BytesIO(); Image.open(f).save(b, "JPEG", quality=80); d = base64.b64encode(b.getvalue()).decode()
            print(f"@@ {f.stem} {len(d)}"); [print("@" + d[i:i + 3000]) for i in range(0, len(d), 3000)]
main()
