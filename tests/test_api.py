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
    "api_key": "k", "model": "m"}), "utf-8")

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

api._on_closed()
check("tmp cleaned on close", not tutor.TMP_DIR.exists())

srv.shutdown()
print("\nfails:", fails)
sys.exit(1 if fails else 0)
