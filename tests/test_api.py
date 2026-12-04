"""Проверка склейки tutor.Api без настоящего окна: отправка, поток, ошибки, настройки."""
import base64
import io
import json
import shutil
import tempfile
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_api_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log", ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))

FAIL_NEXT = {"on": False}
LAST = {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n).decode())
        if FAIL_NEXT["on"]:
            FAIL_NEXT["on"] = False
            self.send_response(429)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"rate limited"}}')
            return
        LAST["body"] = body
        last = body["messages"][-1]["content"]
        said = last if isinstance(last, str) else " ".join(p.get("text", "") for p in last if isinstance(p, dict))
        n_img = sum(1 for p in last if isinstance(p, dict) and p.get("type") == "image_url") if isinstance(last, list) else 0
        answer = (f"Вижу картинок: {n_img}.\n\n```overlay 1\n<circle cx=\"20\" cy=\"20\" r=\"8\" fill=\"none\" "
                  f"stroke=\"#ff3b6b\" stroke-width=\"4\"/>\n```\n\n**Готово.**")
        if "скрипт" in said:
            answer += "\n\n```illustrator\n// круг\nREP.say('ok');\n```"
        if "экспорт" in said:
            answer += "\n\n```next\nОткрой меню File\n```"
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(answer), 5):
            ev = {"choices": [{"delta": {"content": answer[i:i + 5]}}]}
            self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()
            time.sleep(0.01)
        self.wfile.write(b"data: [DONE]\n\n")


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
(WORK / "config.json").write_text(json.dumps({
    "api_format": "openai", "base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1",
    "api_key": "k", "model": "m", "update_check": False}), "utf-8")

import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR


class FakeWindow:
    def __init__(self):
        self.calls = []
        self.on_top = True

    def evaluate_js(self, code):
        self.calls.append(code)

    def hide(self):
        self.calls.append("HIDE")

    def show(self):
        self.calls.append("SHOW")


fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


def wait_idle(api, timeout=10):
    t0 = time.time()
    while api._busy and time.time() - t0 < timeout:
        time.sleep(0.05)


tutor.TMP_DIR.mkdir(parents=True, exist_ok=True)
api = tutor.Api()
win = FakeWindow()
api._window = win
api._on_start()
info = api.ready()
check("ready info", info["hotkey_display"] == "F9" and not info["needs_setup"], json.dumps(info, ensure_ascii=False))
check("hotkey error explained off-Windows", "Windows" in info["hotkey_error"])
check("public methods only", all(not n.startswith("_") for n in dir(api) if callable(getattr(api, n)) and n in
                                 ("ready", "send", "stop", "new_chat", "add_image", "snap", "set_on_top",
                                  "get_settings", "save_settings", "check")))

from PIL import Image  # noqa: E402

buf = io.BytesIO()
Image.new("RGBA", (300, 200), (200, 100, 150, 255)).save(buf, "PNG")
data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
att = api.add_image(data_url, "вставленная картинка")
check("add_image returns public rec", att.get("url", "").startswith("tmp/") and att["w"] == 300, json.dumps(att))
check("image file written", (tutor.UI_DIR / att["url"]).exists())
check("bad data url handled", "error" in api.add_image("not a picture", "x"))

r = api.send("Что тут не так?", [att["id"]])
check("send accepted", r == {"ok": True}, str(r))
check("second send while busy refused", "error" in api.send("ещё", []))
wait_idle(api)
chunks = [c for c in win.calls if "onChunk" in c]
done = [c for c in win.calls if "onDone" in c]
check("chunks streamed", len(chunks) >= 1)
check("onDone called once", len(done) == 1)
check("overlay rendered in onDone", 'class=\\"annot\\"' in done[0] or 'class="annot"' in done[0], done[0][:200])
check("model saw 1 image", "Вижу картинок: 1" in "".join(win.calls))
check("conversation has 2 turns", len(api._conv.snapshot()) == 2)

win.calls.clear()
api.send("А теперь?", [])
wait_idle(api)
check("follow-up without image works", any("Вижу картинок: 0" in c for c in win.calls))
check("conversation has 4 turns", len(api._conv.snapshot()) == 4)

win.calls.clear()
FAIL_NEXT["on"] = True
api.send("Сломайся", [])
wait_idle(api)
err = [c for c in win.calls if "onError" in c]
check("error reported to UI", len(err) == 1 and "429" in err[0], str(err))
check("failed user turn removed", len(api._conv.snapshot()) == 4)

check("new_chat clears", api.new_chat() and api._conv.snapshot() == [])
check("get_settings", api.get_settings()["model"] == "m")
r = api.save_settings({"hotkey": "s"})
check("bad hotkey refused", "error" in r, str(r))
r = api.save_settings({"hotkey": "Ctrl+Alt+Q"})
check("hotkey saved", r.get("hotkey_display") == "Ctrl+Alt+Q", json.dumps(r, ensure_ascii=False))
saved = json.loads((WORK / "config.json").read_text("utf-8"))
check("config persisted with defaults", saved["hotkey"] == "Ctrl+Alt+Q" and saved["max_tokens"] == 4096)
c = api.check({"model": "m"})
check("check via api", c.get("text_ok") is True, json.dumps(c, ensure_ascii=False))
api.set_on_top(False)
check("on_top toggled", win.on_top is False and json.loads((WORK / "config.json").read_text("utf-8"))["always_on_top"] is False)
# ------------------------------------------------------------------ 1С: своя инструкция, без кнопок действий
r = api.save_settings({"program": "1c"})
check("program saved", r.get("program") == "1c" and json.loads((WORK / "config.json").read_text("utf-8"))["program"] == "1c",
      json.dumps(r, ensure_ascii=False)[:200])
check("1c default question", "что мне делать дальше" in r.get("default_question", ""), r.get("default_question"))
win.calls.clear()
api.send("Покажи скрипт", [])
wait_idle(api)
system = LAST["body"]["messages"][0]
check("1c instruction sent", system["role"] == "system" and "Зарплата и управление персоналом" in system["content"])
done = [c for c in win.calls if "onDone" in c]
check("1c: script block is plain code, no button", done and "aiscript" not in done[-1] and "REP.say" in done[-1], (done or [""])[-1][:200])
check("1c: run_script refused", "выключены" in api.run_script("whatever")["message"])
check("1c: mouse refused", "выключен" in api.run_mouse("whatever")["message"])
check("unknown program falls back", api.save_settings({"program": "excel"}).get("program") == "illustrator")
win.calls.clear()
api.send("Покажи скрипт", [])
wait_idle(api)
system = LAST["body"]["messages"][0]
done = [c for c in win.calls if "onDone" in c]
check("illustrator instruction back", "Illustrator" in system["content"] and "Зарплата и управление" not in system["content"])
check("illustrator: script button back", done and "aiscript" in done[-1])

# ------------------------------------------------------------------ пошаговый показ
win.calls.clear()
api.send("Как сделать экспорт?", [])
wait_idle(api)
check("step from the answer is waited for", api._next_step == "Открой меню File", str(api._next_step))
check("step card sent to the window", any("ainext" in c for c in win.calls if "onDone" in c))
api.send("А что-нибудь другое?", [])
check("new question ends the step-by-step show", api._next_step is None)
wait_idle(api)
api._cfg["hotkey"] = "Ctrl+Alt+Q"
check("prompt names the configured hotkey", "нажми Ctrl+Alt+Q" in api._system_prompt("full") and "F9" not in api._system_prompt("full"))
api._cfg["hotkey"] = "F9"

# ------------------------------------------------------------------ обновления
upd = tutor.updates
orig = (upd.check, upd.download, upd.unpack, upd.launch_installer, upd.IS_WINDOWS)
upd.check = lambda cfg: {"available": True, "version": "9.9.9", "current": "1.0.0", "notes": ["новое"]}
r = api.update_check()
check("update check via api", r["available"] and r["version"] == "9.9.9")
check("install refused off Windows", "Windows" in api.update_install().get("error", ""))
upd.IS_WINDOWS = True
steps = []
upd.download = lambda urls, dest, on_progress=None, **k: steps.append(("download", urls[0])) or dest
upd.unpack = lambda z, staging, expect_version=None: steps.append(("unpack", expect_version)) or staging
upd.launch_installer = lambda root, app_dir: steps.append(("launch", str(app_dir)))
closed = []
api._close_for_update = lambda: closed.append(True)
win.calls.clear()
check("install starts", api.update_install() == {"ok": True})
t0 = time.time()
while not closed and time.time() - t0 < 5:
    time.sleep(0.05)
check("downloads the tagged version, then closes for the installer",
      [s[0] for s in steps] == ["download", "unpack", "launch"] and steps[0][1].endswith("/zip/refs/heads/main")
      and steps[1][1] == "9.9.9" and closed == [True], str(steps))
check("progress shown", any("updateProgress" in c and "install" in c for c in win.calls))
upd.download = lambda *a, **k: (_ for _ in ()).throw(upd.UpdateError("Не получилось скачать обновление."))
win.calls.clear()
api._update_busy = False
api.update_install()
t0 = time.time()
while not any("updateError" in c for c in win.calls) and time.time() - t0 < 5:
    time.sleep(0.05)
check("download error shown in the window", any("updateError" in c and "скачать" in c for c in win.calls))
api._busy = True
check("no update while answering", "закончит" in api.update_install()["error"])
api._busy = False
upd.check, upd.download, upd.unpack, upd.launch_installer, upd.IS_WINDOWS = orig
api._update_result = {"ok": True, "from": "1.0.0", "to": "1.0.1", "note": ""}
first, second = api.ready(), api.ready()
check("window told about finished update once", first.get("updated", {}).get("to") == "1.0.1" and "updated" not in second)
check("version in info", first.get("version") and first.get("update_check") is False)

api._on_closed()
check("tmp cleaned on close", not tutor.TMP_DIR.exists())

srv.shutdown()
print("\nfails:", fails)
sys.exit(1 if fails else 0)
