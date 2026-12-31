"""Настоящее окно: булавка нажимается так же, как мышкой, а рядом проверяется, отвечает ли окно и правда ли оно поверх остальных."""
import ctypes, json, os, shutil, subprocess, sys, time, urllib.request
from pathlib import Path
HERE, ROOT = Path(__file__).resolve().parent, Path(__file__).resolve().parents[2]
u = ctypes.WinDLL("user32", use_last_error=True)
u.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
u.FindWindowW.restype = ctypes.c_void_p
u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
PORT, TIMES = 18900, 40


def ask(code, wait=5):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/", code.encode()), timeout=wait) as r:
            return json.loads(r.read())
    except Exception as e:
        return f"!{type(e).__name__}"


def alive(hwnd, ms=4000):
    out = ctypes.c_size_t()
    return bool(u.SendMessageTimeoutW(hwnd, 0, 0, 0, 0, ms, ctypes.byref(out)))


app = Path(os.environ.get("RUNNER_TEMP") or os.environ["TEMP"]) / "pin"
bad = 0
for start_on_top in (True, False):
    shutil.rmtree(app, ignore_errors=True)
    shutil.copytree(ROOT, app, ignore=shutil.ignore_patterns(".git", ".github", "tests", "tools", "*.log"))
    (app / "config.json").write_text(json.dumps({"api_format": "openai", "base_url": "http://127.0.0.1:9/v1", "api_key": "x", "model": "m", "voice_enabled": False,
                                                 "update_check": False, "always_on_top": start_on_top}), "utf-8")
    p = subprocess.Popen([sys.executable, str(HERE / "app.py"), str(app), str(PORT)])
    for _ in range(120):
        time.sleep(.5)
        if ask("bool(api and api._ui_ready.is_set())") is True:
            break
    time.sleep(3)
    hwnd, want, frozen, wrong = u.FindWindowW(None, "Репетитор"), start_on_top, 0, 0
    print(f"запуск: поверх остальных {start_on_top}, окно {hwnd}, отвечает {alive(hwnd)}, по признаку Windows поверх {bool(u.GetWindowLongW(hwnd, -20) & 8)}", flush=True)
    for i in range(1, TIMES + 1):
        ask("api._window.evaluate_js(\"document.querySelector('#bPin').click()\")")
        time.sleep(.25)
        want = not want
        if not alive(hwnd):
            frozen = i
            print(f"   нажатие {i}: окно НЕ ОТВЕЧАЕТ 4 секунды; ещё через 10 секунд отвечает: {alive(hwnd, 10000)}, программа отвечает: {ask('1+1')}", flush=True)
            break
        wrong += bool(u.GetWindowLongW(hwnd, -20) & 8) != want
    print(f"   нажатий {i}, зависло на нажатии {frozen or '-'}, не то состояние {wrong} раз, в настройках {json.loads((app / 'config.json').read_text('utf-8')).get('always_on_top')}", flush=True)
    bad += bool(frozen or wrong)
    subprocess.run(["taskkill", "/f", "/t", "/pid", str(p.pid)], capture_output=True); time.sleep(2)
sys.exit(bad)
