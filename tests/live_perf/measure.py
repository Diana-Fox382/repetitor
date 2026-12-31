"""Сколько Репетитор берёт процессора и памяти и на сколько замирает его окно. Запускается на Windows, печатает таблицу."""
import ctypes, json, os, shutil, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import psutil
HERE, ROOT = Path(__file__).resolve().parent, Path(__file__).resolve().parents[2]
u = ctypes.WinDLL("user32", use_last_error=True)
u.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
u.FindWindowW.restype = ctypes.c_void_p
PORT, MB = 18900, 1024 * 1024
TEMP = Path(os.environ.get("RUNNER_TEMP") or os.environ["TEMP"])
WORDS = ("Начни с крупных форм и только потом добавляй детали. Возьми **Pen Tool** и поставь опорные точки в крайних местах изгиба, "
         "тогда линия получится ровной и её легко поправить.\n\n1. Выдели контур.\n2. Открой панель `Stroke`.\n3. Поставь толщину 4 pt.\n\n")


class Model(BaseHTTPRequestHandler):
    """Модель, которая печатает длинный ответ маленькими кусочками, как настоящие."""
    def log_message(self, *a): pass
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b'{"data":[{"id":"m"}]}')
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200); self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json"); self.end_headers()
        text = WORDS * 24
        if not body.get("stream"):
            self.wfile.write(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()); return
        for i in range(0, len(text), 5):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": text[i:i + 5]}}]}) + "\n\n").encode()); self.wfile.flush()
            time.sleep(.012)
        self.wfile.write(b"data: [DONE]\n\n")


def ask(code, wait=20):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/", code.encode()), timeout=wait) as r:
            return json.loads(r.read())
    except Exception as e:
        return f"!{e}"


def js(code):
    return ask(f"api._window.evaluate_js({code!r})")


class App:
    def __init__(self, name, cfg, keep=False):
        self.name, self.dir = name, TEMP / "app"
        if not keep:
            shutil.rmtree(self.dir, ignore_errors=True)
            shutil.copytree(ROOT, self.dir, ignore=shutil.ignore_patterns(".git", ".github", "tests", "tools", "*.log"))
            if (TEMP / "models").is_dir():
                shutil.copytree(TEMP / "models", self.dir / "models", dirs_exist_ok=True)
            if (TEMP / "voices").is_dir():
                shutil.copytree(TEMP / "voices", self.dir / "voices", dirs_exist_ok=True)
        base = {"api_format": "openai", "base_url": "http://127.0.0.1:8099/v1", "api_key": "x", "model": "m", "voice_enabled": False, "update_check": False,
                "friendly": False, "history": False, "width": 480, "height": 800}
        (self.dir / "config.json").write_text(json.dumps(base | cfg), "utf-8")
        self.hang, self.stop, self.hwnd = [], False, None
        self.t0 = time.monotonic()
        self.p = subprocess.Popen([sys.executable, str(HERE / "app.py"), str(self.dir), str(PORT)])
        self.ps = psutil.Process(self.p.pid)
        self.watch = threading.Thread(target=self._watch, daemon=True); self.watch.start()

    def _watch(self):
        """Окно отвечает на пустое сообщение, только когда его поток свободен: так Windows и решает, что «программа не отвечает»."""
        out = ctypes.c_size_t()
        while not self.stop:
            if not self.hwnd:
                h = u.FindWindowW(None, "Репетитор")
                if h:
                    self.hwnd, self.shown = h, time.monotonic() - self.t0
                time.sleep(.02); continue
            t = time.monotonic()
            u.SendMessageTimeoutW(self.hwnd, 0, 0, 0, 0, 30000, ctypes.byref(out))
            d = time.monotonic() - t
            self.hang.append((t - self.t0, d))
            time.sleep(.02)

    def tree(self):
        """Процессы программы по ролям."""
        out = {}
        try:
            kids = self.ps.children(recursive=True)
        except psutil.Error:
            kids = []
        for q in [self.ps] + kids:
            try:
                if q.pid == self.ps.pid:
                    role = "python"
                elif "webview" in q.name().lower():
                    line = " ".join(q.cmdline())
                    kind = line.split("--type=")[1].split(" ")[0] if "--type=" in line else "browser"
                    role = "web:" + ("audio" if "audio" in line else kind)
                else:
                    role = "+" + q.name()
                out.setdefault(role, []).append(q)
            except psutil.Error:
                pass
        return out

    def memory(self):
        out = {}
        for role, ps in self.tree().items():
            for q in ps:
                try:
                    m = q.memory_info(); a = out.setdefault(role, [0, 0]); a[0] += m.rss; a[1] += getattr(m, "private", m.vms)
                except psutil.Error:
                    pass
        return {k: (round(a / MB), round(b / MB)) for k, (a, b) in out.items()}

    def cpu(self, sec):
        """Сколько процентов одного ядра взял каждый процесс за это время."""
        def times():
            out = {}
            for role, ps in self.tree().items():
                for q in ps:
                    try:
                        t = q.cpu_times(); out[role, q.pid] = t.user + t.system
                    except psutil.Error:
                        pass
            return out
        a, t = times(), time.monotonic(); time.sleep(sec); b, d = times(), time.monotonic() - t
        got = {}
        for k, v in b.items():
            got[k[0]] = got.get(k[0], 0) + max(0, v - a.get(k, 0)) / d * 100
        return {k: round(v, 1) for k, v in sorted(got.items())}

    def freezes(self, since=0.0, until=1e9):
        got = [d for t, d in self.hang if since <= t <= until]
        big = [d for d in got if d > .2]
        return f"дольше 0,2 с: {len(big)}, всего {sum(big):.1f} с, самое долгое {max(got, default=0):.2f} с"

    def ready(self, sec=40):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            if ask("bool(api and api._ui_ready.is_set())") is True:
                return True
            time.sleep(.3)
        return False

    def close(self):
        self.stop = True
        log = self.dir / "tutor.log"
        try:
            for q in self.ps.children(recursive=True) + [self.ps]:
                q.kill()
        except psutil.Error:
            pass
        time.sleep(1.5)
        bad = [l for l in log.read_text("utf-8", "replace").splitlines() if " ERROR " in l] if log.exists() else []
        if bad:
            print("   ошибки в журнале:", *[l[:220] for l in bad[:6]], sep="\n      ")


def total(m):
    return f"{sum(a for a, _ in m.values())} МБ занято, {sum(b for _, b in m.values())} МБ выделено"


def themes():
    print("\n## Окно просто открыто (голос выключен)")
    for theme in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        a = App(theme, {"theme": theme}); a.ready(); time.sleep(12)
        first = a.cpu(10)
        ask("api._spaces['chat']['conv'].add(__import__('core').Turn('user','Как лучше?'))")
        notepad = subprocess.Popen(["notepad.exe"]); time.sleep(3)
        second = a.cpu(10)
        print(f"{theme}: окно появилось через {getattr(a, 'shown', 0):.1f} с; замирания при запуске {a.freezes(0, 20)}")
        print(f"   процессор, % ядра: в окне {round(sum(first.values()), 1)} {first}")
        print(f"   процессор, % ядра: работаю в другом окне {round(sum(second.values()), 1)} {second}")
        print("   память:", total(a.memory()), a.memory(), flush=True)
        notepad.kill(); a.close()


def stream():
    print("\n## Длинный ответ печатается (голос выключен)")
    for theme in ("classic", "glass", "clay"):
        a = App(theme, {"theme": theme}); a.ready(); time.sleep(6)
        js("window.__g=[];(()=>{let l=performance.now();const f=t=>{if(t-l>60)__g.push(Math.round(t-l));l=t;requestAnimationFrame(f)};requestAnimationFrame(f)})()")
        t = time.monotonic() - a.t0
        js("document.querySelector('#in').value='Расскажи подробно'; document.querySelector('#send').click()")
        c = a.cpu(18)
        print(f"{theme}: процессор {round(sum(c.values()), 1)} % ядра {c}; окно замирало {a.freezes(t)}; кадры дольше 60 мс: {str(js('JSON.stringify([__g.length, Math.max(0,...__g)])'))}", flush=True)
        a.close()


def folded():
    print("\n## Свёрнут в бабочку")
    a = App("fold", {"theme": "classic"}); a.ready(); time.sleep(6)
    before = a.memory(); print("   до:", total(before), ask("api.eye_fold({'x': 300, 'y': 200, 'size': 34})")); time.sleep(20)
    print("   процессор, % ядра:", a.cpu(20)); m = a.memory(); print("   память:", total(m), m, flush=True); a.close()


def fake_rvc():
    """Модель голоса той же величины, что настоящая: веса случайные, на расход это не влияет."""
    import torch
    from infer_rvc_python.lib.infer_pack.models import SynthesizerTrnMs768NSFsid
    conf = [1025, 32, 192, 192, 768, 2, 6, 3, 0, "1", [3, 7, 11], [[1, 3, 5], [1, 3, 5], [1, 3, 5]], [10, 10, 2, 2], 512, [16, 16, 4, 4], 109, 256, 40000]
    net = SynthesizerTrnMs768NSFsid(*conf, is_half=False)
    w = {k: v.half() for k, v in net.state_dict().items() if "enc_q" not in k}
    (TEMP / "voices").mkdir(exist_ok=True)
    torch.save({"weight": w, "config": conf, "info": "test", "sr": "40k", "f0": 1, "version": "v2"}, TEMP / "voices" / "test.pth")


def voice():
    print("\n## С голосом")
    try:
        fake_rvc()
    except Exception as e:
        print("   модель голоса не собралась:", type(e).__name__, e)
    cfg = {"voice_enabled": True, "rvc_model": "test.pth" if (TEMP / "voices" / "test.pth").exists() else ""}
    a = App("voice", cfg)       # первый запуск только скачивает модели
    for _ in range(600):
        time.sleep(1); st = ask("api._voice and dict(api._voice.status(), loading=api._voice.loading())")
        if isinstance(st, dict) and not st["loading"] and st["state"] in ("ready", "error", "missing"):
            break
    print("   скачано:", {k: st.get(k) for k in ("state", "stt", "rvc", "tts_error", "warning", "note")} if isinstance(st, dict) else st, flush=True)
    a.stop = True; time.sleep(1)
    shutil.copytree(a.dir / "models", TEMP / "models", dirs_exist_ok=True); a.close()
    for name, more in (("свой голос на компьютере", {}), ("голос Fish Audio", {"tts_engine": "fish", "fish_api_key": "x", "fish_voice": "0" * 32})):
        a = App("voice", cfg | more); a.ready()
        seen = []
        for _ in range(240):
            time.sleep(.5); st = ask("api._voice and dict(api._voice.status(), loading=api._voice.loading())")
            if isinstance(st, dict) and not st["loading"] and st["state"] in ("ready", "error"):
                break
        done = time.monotonic() - a.t0
        print(f"{name}: окно появилось через {getattr(a, 'shown', 0):.1f} с, голос загрузился через {done:.0f} с: { {k: st.get(k) for k in ('state', 'stt', 'rvc', 'fish_error', 'warning')} if isinstance(st, dict) else st}")
        print("   окно замирало, пока голос загружался:", a.freezes(0, done))
        time.sleep(10); m = a.memory()
        print("   память после загрузки:", total(m), m); print("   процессор потом, % ядра:", a.cpu(10), flush=True)
        a.close()


if __name__ == "__main__":
    print("Windows", sys.getwindowsversion()[:3], "ядер", os.cpu_count(), "память", round(psutil.virtual_memory().total / MB), "МБ")
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8099), Model).serve_forever, daemon=True).start()
    for part in sys.argv[1:] or ("themes", "stream", "folded", "voice"):
        try:
            globals()[part]()
        except Exception as e:
            import traceback; traceback.print_exc()
        subprocess.run(["taskkill", "/f", "/im", "msedgewebview2.exe"], capture_output=True)
