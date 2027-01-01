"""Проверка склейки tutor.Api без настоящего окна: отправка, поток, ошибки, настройки."""
import base64
import io
import json
import queue
import shutil
import tempfile
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_api_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log", ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))

FAIL_NEXT = {"on": False}
NO_STREAM_OPTIONS = {"on": False}   # сервер, который не знает stream_options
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
        if NO_STREAM_OPTIONS["on"] and "stream_options" in body:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"unknown field"}}')
            return
        LAST["body"] = body
        last = body["messages"][-1]["content"]
        said = last if isinstance(last, str) else " ".join(p.get("text", "") for p in last if isinstance(p, dict))
        n_img = sum(1 for p in last if isinstance(p, dict) and p.get("type") == "image_url") if isinstance(last, list) else 0
        answer = (f"Вижу картинок: {n_img}.\n\n```overlay 1\n<circle cx=\"20\" cy=\"20\" r=\"8\" fill=\"none\" "
                  f"stroke=\"#ff3b6b\" stroke-width=\"4\"/>\n```\n\n**Готово.**")
        if said == "тест лимита модели":
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            event = {"choices": [{"delta": {"reasoning_content": "HIDDEN-FIXTURE"}, "finish_reason": "length"}]}
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\ndata: [DONE]\n\n")
            return
        if "скрипт" in said:
            answer += "\n\n```illustrator\n// круг\nREP.say('ok');\n```"
        if "экспорт" in said:
            answer += "\n\n```next\nОткрой меню File\n```"
        if "вслух" in said:
            answer = "```speak\nПервое, кисть толще. Второе, ручки короче.\n```\n\n" + answer
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(answer), 5):
            ev = {"choices": [{"delta": {"content": answer[i:i + 5]}}]}
            self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()
            time.sleep(0.01)
        if (body.get("stream_options") or {}).get("include_usage"):
            ev = {"choices": [], "usage": {"prompt_tokens": 12000, "completion_tokens": 400,
                                           "prompt_tokens_details": {"cached_tokens": 2000}}}
            self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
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

    def restore(self):
        self.calls.append("RESTORE")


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
check("send accepted", r.get("ok") is True and r.get("turn") == 1, str(r))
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


class PinWindow(FakeWindow):
    """Настоящее окно меняет «поверх остальных» только из своего потока: из чужого оно замирало навсегда."""
    who = None

    @property
    def on_top(self):
        return self.__dict__["top"]

    @on_top.setter
    def on_top(self, value):
        self.__dict__["top"], self.who = value, threading.current_thread().name


pinned, todo = PinWindow(), queue.Queue()
pinned.native = types.SimpleNamespace(BeginInvoke=todo.put)
sys.modules["System"] = types.SimpleNamespace(Action=lambda f: f)
api._window = pinned
api.set_on_top(True)
check("the pin does not touch the window from another thread", pinned.on_top is True and pinned.who == "MainThread" and todo.qsize() == 1)
pinned.on_top = False
ui = threading.Thread(target=lambda: todo.get()(), name="window")
ui.start()
ui.join(5)
check("the window's own thread does it", pinned.on_top is True and pinned.who == "window", str(pinned.who))
del sys.modules["System"]
api._window = win
api.set_on_top(False)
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

# ------------------------------------------------------------------ правка, удаление, ответ заново, озвучка
def texts():
    return [(t.role[0], t.text[:30]) for t in api._conv.snapshot()]


def user_msgs():
    return [m for m in LAST["body"]["messages"] if m["role"] == "user"]


def said(m):
    c = m["content"]
    return c if isinstance(c, str) else " ".join(x.get("text", "") for x in c if isinstance(x, dict))


api.new_chat()
win.calls.clear()
u1 = api.send("Вопрос один", [])["turn"]
wait_idle(api)
done = [c for c in win.calls if "onDone" in c]
a1 = api._conv.snapshot()[-1].id
check("onDone gets the answer's turn (then its token count)", done and f", {a1}, " in done[-1], done[-1][-80:] if done else "")
u2 = api.send("Вопрос два с ашыбкой", [])["turn"]
wait_idle(api)
r = api.edit(u2, "Вопрос два без ошибки", [])
check("edit accepted", r.get("ok") and r["turn"] > u2, str(r))
check("edit while answering refused", "error" in api.edit(r["turn"], "ещё", []))
wait_idle(api)
check("edit replaced the question and its answer", len(texts()) == 4 and texts()[0][1] == "Вопрос один"
      and texts()[2][1] == "Вопрос два без ошибки", str(texts()))
check("model never saw the misheard question", all("ашыбкой" not in said(m) for m in LAST["body"]["messages"]))
r = api.edit(u1, "Совсем другой вопрос", [att["id"]])
wait_idle(api)
check("edit of the first question forgets everything below", [t for _, t in texts()][0] == "Совсем другой вопрос" and len(texts()) == 2,
      str(texts()))
check("edit keeps the picture", "Вижу картинок: 1" in api._conv.snapshot()[-1].text)
r = api.edit(None, "Без номера", [])
wait_idle(api)
check("edit without a turn just asks", len(texts()) == 4 and texts()[2][1] == "Без номера", str(texts()))

before = texts()
last_answer = api._conv.snapshot()[-1].id
r = api.regenerate(last_answer)
check("regenerate accepted", r == {"ok": True}, str(r))
wait_idle(api)
check("regenerate keeps the question, new answer", len(texts()) == 4 and texts()[2] == before[2]
      and api._conv.snapshot()[-1].id != last_answer, str(texts()))
check("model asked the same question again", said(user_msgs()[-1]) == "Без номера")
first_answer = api._conv.snapshot()[1].id
api.regenerate(first_answer)
wait_idle(api)
check("regenerate older answer drops everything below", len(texts()) == 2 and texts()[0][1] == "Совсем другой вопрос", str(texts()))
check("regenerate junk id refused, nothing lost", "error" in api.regenerate("abc") and len(texts()) == 2)
check("regenerate zero refused, nothing lost", "error" in api.regenerate(0) and len(texts()) == 2)

ans = api._conv.snapshot()[-1].id
r = api.forget([ans])
check("forget an answer", r == {"ok": True, "removed": 1} and texts() == [("u", "Совсем другой вопрос")], str(r))
r = api.regenerate(ans)
check("regenerate of a forgotten answer explains", "error" in r and "Задай его ещё раз" in r["error"], str(r))
api.send("И ещё вопрос", [])
wait_idle(api)
um = user_msgs()
check("two questions in a row go as one message", len(um) == 1 and "Совсем другой вопрос" in said(um[0]) and "И ещё вопрос" in said(um[0]),
      json.dumps(LAST["body"]["messages"], ensure_ascii=False)[:300])
roles = [m["role"] for m in LAST["body"]["messages"] if m["role"] != "system"]
check("roles alternate in the request", all(a != b for a, b in zip(roles, roles[1:])), str(roles))
qs = [t.id for t in api._conv.snapshot()]
check("forget a question with its answer", api.forget(qs[-2:])["removed"] == 2 and len(texts()) == 1, str(texts()))
check("forget junk ids is harmless", api.forget(["x", None, -5]) == {"ok": True, "removed": 0})

api.send("Как сделать экспорт?", [])
wait_idle(api)
step_turn = api._conv.snapshot()[-1].id
check("step remembers its answer", api._next_step and api._next_turn == step_turn)
api.forget([api._conv.snapshot()[0].id])  # старый вопрос: шаг остаётся
check("forgetting other turns keeps the step", api._next_step is not None)
api.forget([step_turn])
check("forgetting the answer with the step ends it", api._next_step is None and api._next_turn is None)
api.send("Долгий вопрос", [])
check("forget while answering refused", "error" in api.forget([1]))
check("regenerate while answering refused", "error" in api.regenerate(1))
wait_idle(api)

check("speak without voice explains", "error" in api.speak_turn(api._conv.snapshot()[-1].id))


class FakeVoice:
    def __init__(self):
        self.said, self.stopped = [], 0
        self.state = "ready"

    def status(self):
        return {"state": self.state, "can_speak": self.state == "ready", "can_listen": True}

    def wake(self, what="speak"):
        return True

    def can_speak(self):
        return self.state == "ready"

    def loading(self):
        return self.state == "loading"

    def say(self, t):
        self.said.append(t)

    def stop_speaking(self):
        self.stopped += 1


real_voice = api._voice
fv = api._voice = FakeVoice()
api._cfg["voice_enabled"], api._cfg["voice_muted"], api._cfg["voice_reply"] = True, True, "short"
t = api._conv.snapshot()[-1]
t.text = "Длинное объяснение для экрана.\n\n```speak\nКоротко: открой меню File. Потом Export.\n```\n\nЕщё текст."
r = api.speak_turn(t.id)
check("speak again even when muted", r == {"ok": True} and fv.stopped == 1 and fv.said, str(r))
check("speaks the spoken part", "Коротко" in " ".join(fv.said) and "экрана" not in " ".join(fv.said), str(fv.said))
fv.said.clear()
api._cfg["voice_reply"] = "full"
api.speak_turn(t.id)
check("full mode reads the answer", "экрана" in " ".join(fv.said), str(fv.said))
fv.state = "loading"
check("speak while voice loads explains", "загружается" in api.speak_turn(t.id).get("error", ""))
check("speak a question refused", "error" in api.speak_turn(api._conv.snapshot()[0].id))
check("speak junk id refused", "error" in api.speak_turn("abc"))
fv.state = "ready"
api._busy = True
check("speak refused while a new answer is coming", "договорю" in api.speak_turn(t.id).get("error", ""))
api._busy = False
# фразы устной части запоминаются: по ним живые пометки ждут голоса
api._cfg["voice_muted"], api._cfg["voice_reply"] = False, "short"
fv.said.clear()
api.send("Скажи вслух, что поправить", [])
wait_idle(api)
check("answer: spoken phrases remembered in order for the marks", api._voice_plan == fv.said
      and len(fv.said) == 2 and fv.said[0].startswith("Первое") and api._voice_heard == 0, str((api._voice_plan, fv.said)))
api._on_sentence(fv.said[1])
check("a phrase that started playing moves the count (a skipped one counts too)", api._voice_heard == 2)
api.speak_turn(t.id)
check("reading an old answer aloud forgets the plan", api._voice_plan == [] and api._voice_heard == 0)
api._cfg["voice_muted"] = True
api._voice = real_voice

# ------------------------------------------------------------------ «Оценить работу» и тёплый режим
def system_text():
    return LAST["body"]["messages"][0]["content"]


def core_no_speak():
    return tutor.core.NO_SPEAK


api.new_chat()
api._cfg["voice_reply"] = "off"
r = api.send("🤩 Оцени мою работу (режим «Фанат»).", [att["id"]], "fan")
wait_idle(api)
check("review question accepted", r.get("ok") and api._conv.snapshot()[0].review == "fan", str(r))
sp = system_text()
check("role goes to the instruction: common rules, subject, one role", "Выбранная роль" in sp
      and "Предмет: иллюстрация в Illustrator" in sp and "Роль: фанат" in sp and "Роль: строгий учитель" not in sp)
check("role block comes last", sp.rstrip().endswith(api._review_roles["fan"].strip()))
check("one «О себе» block, voice off means no speak block", sp.count("\nО себе\n") == 1 and core_no_speak() in sp
      and "{speak_length}" not in sp)
check("review keeps the picture", "Вижу картинок: 1" in api._conv.snapshot()[-1].text)
api.send("А как поправить бровь?", [])
wait_idle(api)
check("follow-up question is a normal one", "Выбранная роль" not in system_text())
first_q = api._conv.snapshot()[0]
ans = api._conv.snapshot()[1].id
api.regenerate(ans)
wait_idle(api)
check("regenerate keeps the review mode", "Роль: фанат" in system_text() and len(api._conv.snapshot()) == 2)
r = api.edit(first_q.id, "🧐 Оцени мою работу (режим «Строгий учитель»). Особенно посмотри: брови", [att["id"]], "strict")
wait_idle(api)
check("edit can change the review mode", "Роль: строгий учитель" in system_text() and api._conv.snapshot()[0].review == "strict")
api.send("Оцени", [], "evil")
wait_idle(api)
check("unknown review mode is a normal question", "Выбранная роль" not in system_text() and api._conv.snapshot()[-2].review is None)
check("warm mode off by default", "Тёплый режим" not in system_text() and not said(user_msgs()[-1]).startswith("[Время от программы"))
short = api._system_prompt("short", "fan")
check("short voice: the role's length line, no 'no speak' line", "от трёх до шести коротких фраз" in short
      and "от одной до четырёх" not in short and core_no_speak() not in short and "{speak_length}" not in short)
check("short voice without a role: the usual length", "от одной до четырёх коротких фраз" in api._system_prompt("short"))
dp = api._system_prompt("detail")
check("voice «подробно»: the longer speak line, no short one", "от четырёх до девяти" in dp
      and "от одной до четырёх" not in dp and core_no_speak() not in dp)
r = api.save_settings({"voice_reply": "detail"})
check("«подробно» can be chosen and is used for answers", api._cfg["voice_reply"] == "detail"
      and (api._speech_mode() in ("detail", "off")))
api.save_settings({"voice_reply": "short"})
check("whole answer aloud: no speak block", core_no_speak() in api._system_prompt("full", "fan"))
r = api.save_settings({"friendly": True})
check("warm mode saved", r.get("friendly") is True and json.loads((WORK / "config.json").read_text("utf-8"))["friendly"] is True)
api.send("Как сделать ухо мягче?", [])
wait_idle(api)
last_said = said(LAST["body"]["messages"][-1])
check("warm mode adds its instruction", "Тёплый режим" in system_text() and "моська" in system_text())
check("warm mode tells the time before the question", last_said.startswith("[Время от программы: пауза с её прошлого вопроса")
      and last_said.endswith("Как сделать ухо мягче?"), last_said[:120])
check("time line is not stored in the chat", api._conv.snapshot()[-2].text == "Как сделать ухо мягче?")
older = [said(m) for m in LAST["body"]["messages"][1:-1] if m["role"] == "user"]
check("only the last question gets the time line", not any(x.startswith("[Время от программы") for x in older))
api.send("🌿 Оцени мою работу (режим «Мягкий учитель»).", [], "soft")
wait_idle(api)
sp = system_text()
check("warm mode and review together: review comes last", sp.index("Тёплый режим") < sp.index("Выбранная роль") and "Роль: мягкий учитель" in sp)
api.send("Оцени мою работу.", [], "strict")
wait_idle(api)
sp = system_text()
check("strict teacher: no warm mode and no time line", "Она включила тёплый режим" not in sp and "Роль: строгий учитель" in sp
      and not said(LAST["body"]["messages"][-1]).startswith("[Время"))
api.save_settings({"program": "1c"})
api.send("🤩 Оцени мою работу (режим «Фанат»).", [], "fan")
wait_idle(api)
sp = system_text()
check("1C: own warm mode and subject", "больничный" in sp and "Предмет: работа в 1С:ЗУП" in sp and "Роль: фанат" in sp
      and "моська" not in sp and "Предмет: иллюстрация" not in sp)
api.save_settings({"program": "illustrator", "friendly": False})
api.send("Обычный вопрос", [])
wait_idle(api)
check("warm mode off again", "Тёплый режим" not in system_text() and not said(LAST["body"]["messages"][-1]).startswith("[Время"))

r = api.set_review("fan")
check("standing persona saved", r == {"ok": True, "review_mode": "fan"} and api._info()["review_mode"] == "fan"
      and json.loads((WORK / "config.json").read_text("utf-8"))["review_mode"] == "fan")
check("unknown persona is none", api.set_review("evil")["review_mode"] is None and api._info()["review_mode"] is None)
api.set_review(None)

# ------------------------------------------------------------------ перепроверка ответа подстраховщиком
api.new_chat()
api.send("Как сделать обводку?", [])
wait_idle(api)
aid = max(t.id for t in api._conv.all_turns() if t.role == "assistant")
real_ask_g = tutor.core.ask
guard_calls = []


def ans_guard_ask(cfg, system, turns, on_delta=lambda d: None, should_stop=lambda: False, on_retry=None, pin=None,
                  usage=None, on_reasoning=None):
    if system.startswith("Ты подстраховщик в программе «Репетитор». Репетитор (другая модель)"):
        guard_calls.append((cfg["model"], turns[0].text, len(turns[0].images), system, cfg.get("max_tokens")))
        if usage is not None:
            usage.update({"in": 100, "out": 20})
        return json.dumps({"verdict": "issues", "issues": ["Нет пункта «Объект → Обводка»"], "fix": "Окно → Обводка",
                           "confidence": 0.8}, ensure_ascii=False), False
    return real_ask_g(cfg, system, turns, on_delta, should_stop, on_retry, pin=pin, usage=usage, on_reasoning=on_reasoning)


def wait_check(n=1):
    t0 = time.time()
    while sum(1 for c in win.calls if "onRecheck" in c and '"verdict"' in c) < n and time.time() - t0 < 10:
        time.sleep(0.05)
    return [c for c in win.calls if "onRecheck" in c]


tutor.core.ask = ans_guard_ask
win.calls.clear()
r = api.recheck(aid)
rc_calls = wait_check()
t_ans = api._conv.get(aid)
check("recheck: started, «checking» shown first, then the verdict", r.get("ok") and '"checking"' in rc_calls[0]
      and '"issues"' in rc_calls[-1] and "Окно → Обводка" in rc_calls[-1], str(rc_calls)[:300])
check("recheck: the guard sees the question and the answer, its own role settings", guard_calls
      and "Как сделать обводку?" in guard_calls[0][1] and "Ответ Репетитора" in guard_calls[0][1])
check("recheck: kept with the answer and shown again when the chat opens", t_ans.check and t_ans.check["verdict"] == "issues"
      and any(m.get("check") for m in api._chat_payload()["messages"] if m["role"] == "assistant"))
check("recheck: spending counted for the guard", '"spent"' in rc_calls[-1])
check("recheck: a missing answer explained", "нет в памяти" in api.recheck(99999).get("error", ""))
api.save_settings({"answer_check": "off"})
check("recheck off: refused, and the window knows to hide the button", "выключена" in api.recheck(aid).get("error", "")
      and api._info()["answer_check"] == "off")
api.save_settings({"answer_check": "always"})
win.calls.clear()
api.send("А ещё вопрос", [])
wait_idle(api)
rc_calls = wait_check()
check("check every answer: the guard looks by itself after the answer", len(guard_calls) == 2
      and any('"verdict"' in c for c in rc_calls), str(len(guard_calls)))
api.save_settings({"answer_check": "nonsense"})
check("answer check setting kept sane", api._cfg["answer_check"] == "button")
check("check detail: short by default, as before", api.get_settings()["answer_check_detail"] == "short"
      and "Подробность ответа: коротко" in guard_calls[0][3] and guard_calls[0][4] == 1500)
for detail, word, tokens in (("medium", "средне", 2500), ("full", "развёрнуто", 4500)):
    api.save_settings({"answer_check_detail": detail})
    n = len(guard_calls)
    win.calls.clear()
    api.recheck(aid)
    wait_check()
    check(f"check detail {detail}: saved, the guard is asked for it and given room",
          api.get_settings()["answer_check_detail"] == detail and len(guard_calls) == n + 1
          and f"Подробность ответа: {word}" in guard_calls[-1][3] and guard_calls[-1][4] == tokens, str(guard_calls[-1][3:])[-120:])
api.save_settings({"answer_check_detail": "nonsense"})
check("check detail: nonsense becomes short", api._cfg["answer_check_detail"] == "short")
tutor.core.ask = real_ask_g

# ------------------------------------------------------------------ перенос со ссылкой (этап 5б)
import os  # noqa: E402
import relocate  # noqa: E402
RT = Path(tempfile.gettempdir()) / "rep_api_reloc"
shutil.rmtree(RT, ignore_errors=True)
old_profile = os.environ.get("USERPROFILE")
os.environ["USERPROFILE"] = str(RT / "Users" / "Diana")
app_dir = RT / "Users" / "Diana" / "AppData" / "Local" / "CapCut"
(app_dir / "Apps").mkdir(parents=True)
(app_dir / "CapCut.exe").write_bytes(b"x" * 4000)
(app_dir / "Apps" / "a.dll").write_bytes(b"y" * 1000)
(RT / "HDD").mkdir()
api._relocator = relocate.Relocator(RT / "relocations.json", relocate.PosixLinker(), procs=lambda p: [], free=lambda p: 10 ** 12)
saved_hdd = api._hdd_letters
api._hdd_letters = lambda: {"", "D:"}  # вне Windows у путей нет буквы диска
api._cfg["hdd_target_dir"] = str(RT / "HDD" / "Программы")


def wait_reloc(state_words, n=1):
    t0 = time.time()
    while sum(1 for c in win.calls if "relocDone" in c and any(w in c for w in state_words)) < n and time.time() - t0 < 10:
        time.sleep(0.05)
    return [c for c in win.calls if "relocDone" in c]


pl = api.reloc_plan(str(app_dir), "CapCut", "program")
check("relocate plan: allowed, the HDD folder chosen, size counted", pl.get("ok") and pl["dst"] == str(RT / "HDD" / "Программы" / "CapCut")
      and pl["size"] == 5000 and pl["files"] == 2, str(pl))
check("relocate plan: user folders refused", "Расположение" in api.reloc_plan(str(RT / "Users" / "Diana" / "Downloads" / "x")).get("error", ""))
win.calls.clear()
st = api.reloc_start(pl["src"], pl["dst"], "CapCut", "program")
done = wait_reloc(['"linked"'])
check("relocate: copied, checked, linked; waits for her check", st.get("ok") and done and '"linked"' in done[-1]
      and os.path.islink(app_dir) and any("relocProgress" in c for c in win.calls), str(done)[-300:])
rid = st["id"]
win.calls.clear()
check("confirm starts", api.reloc_confirm(rid).get("ok"))
done = wait_reloc(['"done"'])
recs = api.reloc_state()["records"]
check("«works»: the old copy deleted, space freed, listed as moved", recs[0]["state"] == "done" and recs[0]["freed"] == 5000
      and not any(p.name.startswith("CapCut.перенос") for p in app_dir.parent.iterdir()))
win.calls.clear()
check("back to SSD starts", api.reloc_return(rid).get("ok"))
wait_reloc(['"returned"'])
check("back to SSD: a real folder again", not os.path.islink(app_dir) and (app_dir / "CapCut.exe").exists()
      and api.reloc_state()["records"][0]["state"] == "returned")
st2 = api.reloc_start(str(app_dir), pl["dst"], "CapCut", "program")
wait_reloc(['"linked"'], 1)
rb = api.reloc_rollback(st2["id"])
check("«doesn't work»: as it was", rb.get("ok") and rb["record"]["state"] == "rolled_back" and not os.path.islink(app_dir))
check("finished records can be cleared from the list", api.reloc_forget(st2["id"])["ok"])
api._mouse_running = True
check("relocation is blocked while the mouse works", "мышкой" in api.reloc_plan(str(app_dir)).get("error", "")
      and "мышкой" in api.reloc_start(str(app_dir), pl["dst"]).get("error", "")
      and "мышкой" in api.reloc_confirm(rid).get("error", "") and "мышкой" in api.reloc_rollback(rid).get("error", "")
      and "мышкой" in api.reloc_return(rid).get("error", ""))
api._mouse_running = False
api._relocator.records.append({"id": "crash", "title": "Сбой", "kind": "program", "src": str(app_dir), "dst": str(RT / "HDD" / "x"),
                               "old": str(app_dir) + ".перенос-x", "state": "copying", "created": 1})
api._reloc_recover()
stt = api.reloc_state()
check("after a crash: fixed on start and told once", stt["notes"] and "прервался" in stt["notes"][0]
      and not api.reloc_state()["notes"])

# этап 5в: Program Files через помощника с правами администратора, «Починить», «снова на SSD»
PFR = RT / "C" / "Program Files"
blender = PFR / "Blender Foundation" / "Blender"
(blender / "bin").mkdir(parents=True)
(blender / "blender.exe").write_bytes(b"b" * 3000)
(blender / "bin" / "core.dll").write_bytes(b"c" * 500)
locked = RT / "C" / "Games" / "Locked"
locked.mkdir(parents=True)
pf_scope = lambda: relocate.Scope(os.environ["USERPROFILE"], str(tutor.APP_DIR), [], pf=[str(PFR)], root=str(RT / "C"),
                                  installed=[str(blender), str(locked)], services=[],
                                  protected=lambda p: relocate.inside(p, PFR) or relocate.inside(p, locked),
                                  windir=str(RT / "C" / "Windows"))
saved_scope = api._reloc_scope
api._reloc_scope = pf_scope
uac_calls = []


def fake_uac(op, args, progress=None, stop=None):
    uac_calls.append(op)
    d = tempfile.mkdtemp(prefix="rep-api-uac-")
    try:
        job = os.path.join(d, "job.json")
        relocate._write_json(job, {"op": op, "args": args})
        relocate.helper_main([job], scope=pf_scope(), linker=relocate.PosixLinker())
        res = relocate._read_json(os.path.join(d, "result.json")) or {}
        if not res.get("ok"):
            raise relocate.RelocError(res.get("error") or "помощник не справился")
    finally:
        shutil.rmtree(d, ignore_errors=True)


api._relocator.elevate = fake_uac
plb = api.reloc_plan(str(blender), "Blender", "program")
check("Program Files: the plan says Windows will ask for admin rights", plb.get("ok") and plb.get("admin") is True, str(plb))
check("disk C: a folder only admins can change: refused with the reason", "защищена" in api.reloc_plan(str(locked)).get("error", ""))
win.calls.clear()
stb = api.reloc_start(plb["src"], plb["dst"], "Blender", "program")
done = wait_reloc(['"linked"'])
check("Program Files: moved through the helper; the window shows it is waiting for Windows",
      stb.get("ok") and done and os.path.islink(blender) and uac_calls == ["link"]
      and any("relocProgress" in c and '"admin"' in c for c in win.calls), str(done)[-300:])
bid = stb["id"]
win.calls.clear()
api.reloc_confirm(bid)
wait_reloc(['"done"'])
check("«works» in Program Files: the helper deleted the old copy", uac_calls[-1] == "delete_old"
      and api._relocator.get(bid)["state"] == "done")
check("nothing to fix: said so", "нечего" in api.reloc_fix(bid).get("error", ""))
rec_b = api._relocator.get(bid)
os.makedirs(rec_b["old"])
api._relocator._set(rec_b, "done", fix="delete_old", after_fix="done", freed=0)
win.calls.clear()
check("«Починить» starts", api.reloc_fix(bid).get("ok"))
wait_reloc(['"done"'])
check("«Починить»: finished by the helper, space counted", not os.path.exists(rec_b["old"]) and not rec_b.get("fix")
      and rec_b["freed"] == rec_b["size"])
api._mouse_running = True
check("«Починить» is blocked while the mouse works", "мышкой" in api.reloc_fix(bid).get("error", ""))
api._mouse_running = False
os.unlink(blender)
(blender / "bin").mkdir(parents=True)  # программа обновилась и создала свою папку заново
stt = api.reloc_state()
rb = next(x for x in stt["records"] if x["id"] == bid)
check("«снова на SSD»: found when the panel opens, the HDD copy offered for cleaning", rb["state"] == "stale"
      and rb.get("dst_exists") and any("снова на SSD" in n for n in stt["notes"]))
plb2 = api.reloc_plan(str(blender), "Blender", "program")
check("moving it again: the plan mentions the old HDD copy", plb2.get("stale") == [rec_b["dst"]], str(plb2.get("stale")))
api._reloc_scope = saved_scope
api._hdd_letters = saved_hdd
if old_profile is None:
    os.environ.pop("USERPROFILE", None)
else:
    os.environ["USERPROFILE"] = old_profile
shutil.rmtree(RT, ignore_errors=True)

# ------------------------------------------------------------------ Свайпалка: порядок показа
SWF = WORK / "Фото_порядок"
SWF.mkdir(exist_ok=True)
ex = Image.new("RGB", (1, 1)).getexif()
ex[271], ex[272] = "HUAWEI", "nova"
ex.get_ifd(0x8769)[36867] = "2024:03:15 12:00:00"
Image.new("RGB", (800, 600), (6, 5, 7)).save(SWF / "IMG_20240315_120000.jpg", exif=ex)
Image.new("RGB", (1080, 2400), "white").save(SWF / "Screenshot_20240316-101010.jpg")
Image.new("RGB", (800, 600), "teal").save(SWF / "a_photo.jpg")
win.calls.clear()
so = api.swipe_open(str(SWF), False, "junk")
t0 = time.time()
while not any("swipeOrdered" in c for c in win.calls) and time.time() - t0 < 15:
    time.sleep(0.05)
names = {it["id"]: it["name"] for it in so["items"]}
ordered = json.loads(next(c for c in win.calls if "swipeOrdered" in c).split("swipeOrdered(", 1)[1].rsplit(")", 1)[0])
check("swipes «сначала мусор»: analysed in the background, the order arrives in the window",
      so["analyzing"] and [names[i] for i in ordered["seq"]][:2] == ["IMG_20240315_120000.jpg", "Screenshot_20240316-101010.jpg"]
      and any("swipeAnalyze" in c for c in win.calls), str(ordered.get("seq")))
check("the order is remembered for next time", api._cfg["swipe_order"] == "junk" and api.ready()["swipe_order"] == "junk")
mo = api.swipe_order("months")
check("another order: at once, nothing more to analyse", not mo["analyzing"] and mo["order"] == "months"
      and set(mo["months"].values()) >= {"Март 2024"})
check("an unknown order becomes «by name»", api.swipe_order("random")["order"] == "name" and api._cfg["swipe_order"] == "name")

check("swipe: no sound by default", api._info()["swipe_sound"] is False)
check("swipe: sound on is saved", api.swipe_sound(True)["sound"] is True and api._cfg["swipe_sound"] is True and api._info()["swipe_sound"] is True)
check("swipe: sound off is saved", api.swipe_sound(0)["sound"] is False and api._cfg["swipe_sound"] is False)
import os as _os  # noqa: E402
_os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = "--foo"
tutor.allow_autoplay(); tutor.allow_autoplay()
check("video may start with sound (once, other flags kept)",
      _os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] == "--foo --autoplay-policy=no-user-gesture-required")
sd = api.swipe_done([])
check("after deleting: the order comes with the new list", sd["order"] == "name" and sd["seq"] == [it["id"] for it in sd["items"]])
api.swipe_order("junk")

# ------------------------------------------------------------------ свободный режим: просто общаться
was_clean = api._cfg.get("cleanup_tools", None)
r = api.save_settings({"program": "free"})
check("free mode saved: the star only chooses who answers", r.get("program") == "free" and r.get("rate_work") is False
      and r["journals"] is False and api._actions() == ())
api.new_chat()
api.send("Привет! Как дела?", [], "fan")
wait_idle(api)
sp = system_text()
check("free mode: own instruction, the role as a chat style, no evaluation rules",
      "собеседник и помощник" in sp and "Роль: фанат" in sp and "стиль общения" in sp
      and "Через кнопку «Оценить работу»" not in sp and "Полная оценка" not in sp and "Предмет:" not in sp
      and "```illustrator" not in sp and "```mouse" not in sp, sp[-600:])
check("free mode: the role block comes last", sp.rstrip().endswith(api._chat_roles["fan"].strip()))
api.send("А ещё вопрос", [])
wait_idle(api)
check("free mode without a role: no role block", "Выбранная роль" not in system_text()
      and "собеседник и помощник" in system_text())
short = api._system_prompt("short", "fan")
check("free mode voice: the usual speak length, no «full evaluation» line", "от одной до четырёх" in short
      and "при полной оценке" not in short and "{speak_length}" not in short)
check("free mode: picture-only question of its own", "картинку" in api._info()["default_question"])
api._cfg.pop("cleanup_tools", None)
check("free mode: the broom is on by itself", api._cleanup_on() and api.get_settings()["cleanup_tools"] is True)
api.save_settings({"program": "1c"})
api._cfg.pop("cleanup_tools", None)
check("1С: the broom stays off by itself", not api._cleanup_on())
r = api.save_settings({"program": "illustrator"})
check("back to Illustrator: the star rates again, the broom is on", r.get("rate_work") is True and api._cleanup_on())
if was_clean is None:
    api._cfg.pop("cleanup_tools", None)
else:
    api._cfg["cleanup_tools"] = was_clean

# ------------------------------------------------------------------ род, анимация, снимок последней оценки
check("gender by default: auto, here without gender", api._info()["voice_gender"] == "auto"
      and api._info()["gender"] == "none" and "О себе говори без указания рода" in api._system_prompt("off"))
r = api.save_settings({"voice_gender": "female"})
check("gender saved and used", r.get("gender") == "female" and r.get("voice_gender") == "female"
      and "«я заметила»" in api._system_prompt("off") and "«я заметил»" not in api._system_prompt("off")
      and json.loads((WORK / "config.json").read_text("utf-8"))["voice_gender"] == "female")
r = api.save_settings({"voice_gender": "robot"})
check("unknown gender is auto", r.get("voice_gender") == "auto")
check("marks are live by default", api._info()["marks_animation"] == "live")
r = api.save_settings({"marks_animation": "calm"})
check("calm marks saved", r.get("marks_animation") == "calm"
      and json.loads((WORK / "config.json").read_text("utf-8"))["marks_animation"] == "calm")
r = api.save_settings({"marks_animation": "off"})
check("marks animation can be turned off", r.get("marks_animation") == "off")
r = api.save_settings({"marks_animation": "vivid"})
check("unknown animation is live", r.get("marks_animation") == "live")
check("old checkbox values: true is live, false is off", tutor.core.marks_animation(True) == "live"
      and tutor.core.marks_animation(False) == "off" and tutor.core.marks_animation(None) == "live")
api.save_settings({"marks_animation": False})
check("old false from the config means no animation", api._info()["marks_animation"] == "off")
api.save_settings({"marks_animation": "live"})


def images_in_first_question():
    first = next(m for m in LAST["body"]["messages"] if m["role"] == "user")
    return sum(1 for p in first["content"] if isinstance(p, dict) and p.get("type") == "image_url") \
        if isinstance(first["content"], list) else 0


for program, pinned in (("illustrator", 1), ("photoshop", 1), ("1c", 0)):
    api.save_settings({"program": program})
    api.new_chat()
    pics = [api.add_image(data_url, "окно") for _ in range(3)]
    api.send("Оцени мою работу.", [pics[0]["id"]], "soft")
    wait_idle(api)
    for q, pic in (("Где заливка?", pics[1]), ("А тут?", pics[2])):
        api.send(q, [pic["id"]], "soft")
        wait_idle(api)
    api.send("А почему второе?", [], "soft")
    wait_idle(api)
    check(f"{program}: evaluated snapshot after two others " + ("still attached" if pinned else "not sent again"),
          images_in_first_question() == pinned, str(images_in_first_question()))
api.save_settings({"program": "illustrator"})
api.new_chat()

# ------------------------------------------------------------------ своя шапка окна (без Windows ничего не делает)
check("drag off Windows is a no-op", api.win_drag() == {"ok": False, "max": False})
check("resize off Windows is a no-op", api.win_resize("se") == {"ok": False})
check("resize refuses the title bar", api.win_resize("") == {"ok": False})
check("maximize off Windows is a no-op", api.win_max() == {"max": False})
check("info tells about the frame", api._info()["frameless"] is False and api._info()["maxed"] is False)
r = api.save_settings({"window_frame": "system", "mic_silence_ms": 99999})
saved = json.loads((WORK / "config.json").read_text("utf-8"))
check("frame and silence saved", saved["window_frame"] == "system" and saved["mic_silence_ms"] == 5000 and "restart_note" not in r, str(r)[:200])
r = api.save_settings({"window_frame": "fancy", "mic_silence_ms": "abc"})
saved = json.loads((WORK / "config.json").read_text("utf-8"))
check("unknown frame is custom, bad silence default", saved["window_frame"] == "custom" and saved["mic_silence_ms"] == 2000)
check("frame change needs a restart", "заново" in r.get("restart_note", ""), str(r.get("restart_note")))
check("icon for every theme", all(tutor.icon_path(t) and tutor.icon_path(t).name == f"{t}.ico" for t in tutor.THEMES))
check("unknown theme icon falls back", tutor.icon_path("nope").name == "classic.ico")

# ------------------------------------------------------------------ тема «Special for sis»: картинка за чатом
from PIL import Image as _Img  # noqa: E402
_d = WORK / "bg_src"; _d.mkdir(exist_ok=True)
_Img.new("RGB", (3000, 1500), "#6b1420").save(_d / "big.jpg")
_Img.new("RGBA", (40, 60), (200, 10, 20, 100)).save(_d / "see.png")
(_d / "note.txt").write_text("не картинка", "utf-8")
r = tutor.import_chat_bg(_d / "big.jpg")
check("bg: big picture shrinks to 2000", r.get("w") == 2000 and r.get("h") == 1000 and tutor.BG_RE.fullmatch(r["url"] or ""), str(r))
big_url = r["url"]
r2 = tutor.import_chat_bg(_d / "see.png")
check("bg: transparency stays png", r2.get("url", "").endswith(".png") and (tutor.UI_DIR / r2["url"]).is_file(), str(r2))
check("bg: not a picture is refused", "не картинка" in tutor.import_chat_bg(_d / "note.txt").get("error", ""))
check("bg: same picture, same name", tutor.import_chat_bg(_d / "big.jpg")["url"] == big_url)
r = api.save_settings({"theme": "sis", "chat_bg": big_url, "plate_alpha": 7, "pixel_headings": False})
check("sis: theme saved with look", r.get("theme") == "sis" and r.get("chat_bg") == big_url and r.get("plate_alpha") == 30
      and r.get("pixel_headings") is False, str({k: r.get(k) for k in ("theme", "chat_bg", "plate_alpha", "pixel_headings")}))
check("sis: unsaved copies cleaned on save", not (tutor.UI_DIR / r2["url"]).exists() and (tutor.UI_DIR / big_url).is_file())
check("sis: settings form gets the look", api.get_settings()["chat_bg"] == big_url and api.get_settings()["plate_alpha"] == 30)
for bad in ("../config.json", "bg/chat-zzz.jpg", "C:\\x.jpg", "bg/chat-000000000000.jpg"):
    api.save_settings({"chat_bg": bad})
    check(f"sis: foreign path refused {bad}", api._cfg["chat_bg"] == "" and api._info()["chat_bg"] == "")
check("sis: dropped picture deleted", not (tutor.UI_DIR / big_url).exists())
big_url = tutor.import_chat_bg(_d / "big.jpg")["url"]
api.save_settings({"chat_bg": big_url, "plate_alpha": "abc"})
check("sis: bad density is default", api._cfg["plate_alpha"] == 90 and api._info()["chat_bg"] == big_url)
(tutor.UI_DIR / big_url).unlink()
check("sis: missing file is no picture", api._info()["chat_bg"] == "")
api.save_settings({"theme": "classic", "chat_bg": "", "pixel_headings": True})
check("gitignore keeps pictures out", "ui/bg/" in (SRC / ".gitignore").read_text("utf-8"))

# ------------------------------------------------------------------ обновления
upd = tutor.updates
orig = (upd.check, upd.download, upd.unpack, upd.launch_installer, upd.IS_WINDOWS)
upd.check = lambda cfg, **kw: {"available": True, "version": "9.9.9", "current": "1.0.0", "notes": ["новое"],
                              "repo": upd.DEFAULT_REPO, "channel": kw["channel"]}
r = api.update_check()
check("update check via api", r["available"] and r["version"] == "9.9.9")
check("install refused off Windows", "Windows" in api.update_install(r["offer_id"]).get("error", ""))
upd.IS_WINDOWS = True
steps = []
upd.download = lambda urls, dest, on_progress=None, **k: steps.append(("download", urls[0])) or dest
upd.unpack = lambda z, staging, expect_version=None, **kw: steps.append(("unpack", expect_version)) or staging
upd.launch_installer = lambda root, app_dir: steps.append(("launch", str(app_dir)))
closed = []
api._close_for_update = lambda: closed.append(True)
win.calls.clear()
check("install starts", api.update_install(r["offer_id"]) == {"ok": True})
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
api.update_install(r["offer_id"])
t0 = time.time()
while not any("updateError" in c for c in win.calls) and time.time() - t0 < 5:
    time.sleep(0.05)
check("download error shown in the window", any("updateError" in c and "скачать" in c for c in win.calls))
api._busy = True
check("no update while answering", "закончит" in api.update_install(r["offer_id"])["error"])
api._busy = False
upd.check, upd.download, upd.unpack, upd.launch_installer, upd.IS_WINDOWS = orig
api._update_result = {"ok": True, "from": "1.0.0", "to": "1.0.1", "note": ""}
first, second = api.ready(), api.ready()
check("window told about finished update once", first.get("updated", {}).get("to") == "1.0.1" and "updated" not in second)
check("version in info", first.get("version") and first.get("update_check") is False)

# ------------------------------------------------------------------ история разговоров
api._busy = False
api.new_chat()
before = {i["id"] for i in api.history_list()["items"]}
win.calls.clear()
att2 = api.add_image(data_url, "окно «Adobe Illustrator»")
api.send("Почему кончик круглый?", [att2["id"]])
wait_idle(api)
hl = api.history_list()
cur = [i for i in hl["items"] if i["current"]]
check("history: the answered question is saved as the current chat",
      len(cur) == 1 and cur[0]["title"] == "Почему кончик круглый?" and cur[0]["count"] == 2 and cur[0]["images"] == 1
      and (tutor.HISTORY_DIR / cur[0]["id"] / "chat.json").exists(), str(hl)[:300])
first_id = cur[0]["id"]
api.send("А теперь?", [])
wait_idle(api)
check("history: the next answer goes to the same chat", api.history_list()["items"][0]["count"] == 4
      and api._chat_id == first_id)
api.new_chat()
check("new chat: the old one stays in history, nothing is open", api._chat_id is None
      and first_id in {i["id"] for i in api.history_list()["items"]})
api.send("Вопрос во втором разговоре", [])
wait_idle(api)
second_id = api._chat_id
check("second chat saved separately", second_id and second_id != first_id
      and len({i["id"] for i in api.history_list()["items"]} - before) == 2)
r = api.history_open(first_id)
msgs = r.get("chat", {}).get("messages", [])
check("open an old chat: four messages, the picture, ready answers",
      r.get("ok") and [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
      and msgs[0]["atts"] and msgs[0]["atts"][0]["url"].startswith("tmp/") and 'class="annot"' in msgs[1]["html"]
      and api._chat_id == first_id and len(api._conv.snapshot()) == 4, str(r)[:300])
check("old snapshot: marks only in the chat (no screen binding)", "data-screen" not in msgs[1]["html"])
check("picture of the old chat is back in the window folder and in the store",
      (tutor.TMP_DIR / msgs[0]["atts"][0]["url"].split("/")[1]).exists() and api._store.get(msgs[0]["atts"][0]["id"]))
LAST.clear()
api.send("Продолжим старый разговор", [])
wait_idle(api)
body_msgs = LAST.get("body", {}).get("messages", [])
check("continuing an old chat: the model gets its earlier turns", len([m for m in body_msgs if m["role"] != "system"]) == 5,
      str(len(body_msgs)))
check("same chat open again: no reload", api.history_open(first_id).get("same") is True)
api._busy = True
check("no switching while answering", "отвечаю" in api.history_open(second_id).get("error", ""))
api._busy = False
r = api.history_delete(second_id)
check("delete another chat", r == {"ok": True, "current": False} and second_id not in {i["id"] for i in api.history_list()["items"]})
r = api.history_delete(first_id)
check("delete the open chat: the conversation is cleared too", r["current"] and api._chat_id is None
      and api._conv.all_turns() == [])
api.send("Перед перезапуском", [])
wait_idle(api)
resume_id = api._chat_id
api2 = tutor.Api()
api2._window = FakeWindow()
api2._started.set()
info2 = api2.ready()
check("restart within three hours: the last chat continues", info2.get("chat", {}).get("id") == resume_id
      and len(info2["chat"]["messages"]) == 2 and api2._chat_id == resume_id)
check("resume happens once", "chat" not in api2.ready())
api3 = tutor.Api()
api3._window = FakeWindow()
api3._started.set()
api3._cfg["history_resume_hours"] = 0
check("resume can be switched off in config", "chat" not in api3.ready() and api3._chat_id is None)
api.new_chat()
api.save_settings({"history": False})
n_before = len(api.history_list()["items"])
api.send("Без истории", [])
wait_idle(api)
check("history off in settings: nothing new is saved", len(api.history_list()["items"]) == n_before
      and api.history_list()["enabled"] is False and api._info()["history"] is False)
api.save_settings({"history": True})
r = api.history_clear()
check("clear all", r["ok"] and api.history_list()["items"] == [])

# ------------------------------------------------------------------ сколько стоит ответ
r = api.save_settings({"price_in": "300", "price_out": "1 500,5", "price_currency": "₽", "show_cost": True})
check("prices saved as numbers", r.get("show_cost") is True and api._cfg["price_in"] == 300.0 and api._cfg["price_out"] == 1500.5)
win.calls.clear()
api.send("Сколько стоит этот ответ?", [])
wait_idle(api)
done_calls = [c for c in win.calls if "onDone" in c]
want_cost = round((10000 * 300 + 2000 * 300 + 400 * 1500.5) / 1e6, 6)
check("the server counted tokens, the answer gets its cost", done_calls and '"in": 12000' in done_calls[-1]
      and f'"cost": {want_cost}' in done_calls[-1], done_calls[-1][-200:] if done_calls else "")
last_turn = api._conv.all_turns()[-1]
check("the cost is kept with the answer (and goes to history)", last_turn.usage and last_turn.usage["out"] == 400
      and json.loads((tutor.HISTORY_DIR / api._chat_id / "chat.json").read_text("utf-8"))["turns"][-1]["usage"]["in"] == 12000)
sp = api.get_settings()["spend"]
check("totals for today in the settings", sp["today"]["answers"] >= 1 and sp["today"]["priced"] >= 1
      and sp["today"]["cost"] >= round(want_cost, 4) - 1e-4 and (tutor.USAGE_PATH).exists(), str(sp))
NO_STREAM_OPTIONS["on"] = True
win.calls.clear()
api.send("А если сервер не знает stream_options?", [])
wait_idle(api)
done_calls = [c for c in win.calls if "onDone" in c]
check("a server without stream_options still answers, just without the count", done_calls
      and done_calls[-1].rstrip(")").endswith("null") and any(u.endswith("/chat/completions") for u in tutor.core.NO_STREAM_USAGE),
      done_calls[-1][-80:] if done_calls else "")
NO_STREAM_OPTIONS["on"] = False
tutor.core.NO_STREAM_USAGE.clear()
api.save_settings({"price_in": "", "price_out": "", "show_cost": False})
check("prices cleared, the line can be hidden", api._cfg["price_in"] == 0 and api._info()["show_cost"] is False)

# ------------------------------------------------------------------ журналы оценок
api._busy = False
api.new_chat()
api.send("Обычный вопрос до оценок", [])
wait_idle(api)
chat_turns_before = len(api._conv.all_turns())
a1 = api.add_image(data_url, "окно «Кот-принц_001.ai @ 66,67 % (RGB/Preview)»")
r = api.journal_for_rate([a1["id"]])
check("rate: the work is known by the file name, a new journal opens", r.get("created") and r.get("switched")
      and r["chat"]["journal"]["work"] == "Кот-принц" and api._space == "journal" and r["chat"]["messages"] == [], str(r)[:200])
api.send("Оцени мою работу.", [a1["id"]], "strict")
wait_idle(api)
items = api.journal_list()["items"]
kot = items[0] if items else {}
check("the evaluation is saved in the work's journal, not in the questions", len(items) == 1 and kot["work"] == "Кот-принц"
      and kot["evals"] == 1 and kot["keys"] == ["кот принц"] and kot["thumb"].startswith("data:image/jpeg;base64,")
      and (tutor.JOURNALS_DIR / kot["id"] / "chat.json").exists(), str(items)[:300])
check("in the journal the model is told whose journal it is", "журнал оценок одной работы: «Кот-принц»" in system_text())
api.send("А почему второе?", [])
wait_idle(api)
check("a question asked in the journal stays there", api.journal_list()["items"][0]["count"] == 4)
r = api.space_chat()
check("«К вопросам»: the usual conversation comes back as it was", r.get("ok") and api._space == "chat"
      and len(api._conv.all_turns()) == chat_turns_before and len(r["chat"]["messages"]) == chat_turns_before)
check("in the questions there is no journal text in the instructions", "журнал оценок" not in api._system_prompt("off"))
a2 = api.add_image(data_url, "окно «Кот-принц_002.ai @ 50 %»")
r = api.journal_for_rate([a2["id"]])
check("next version of the same file: the same journal opens with its history", r.get("switched") and not r.get("created")
      and r["chat"]["journal"]["id"] == kot["id"] and len(r["chat"]["messages"]) == 4)
LAST.clear()
win.calls.clear()
api.send("Оцени мою работу.", [a2["id"]], "fan")
wait_idle(api)
done_j = [c for c in win.calls if "onDone" in c]
check("after an answer in the journal the window learns the new evaluation count", done_j
      and '"journal": {' in done_j[-1] and '"evals": 2' in done_j[-1] and '"work": "Кот-принц"' in done_j[-1],
      done_j[-1][-160:] if done_j else "")
user_msgs = [m for m in LAST["body"]["messages"] if m["role"] == "user"]
n_images = sum(1 for m in user_msgs if isinstance(m["content"], list) for p in m["content"]
               if isinstance(p, dict) and p.get("type") == "image_url")
check("second evaluation: the model sees the previous one and its snapshot", n_images == 2
      and "При новой полной оценке начни с того, что изменилось" in system_text(), str(n_images))
check("journal stays open between evaluations", api._space == "journal" and api.journal_list()["items"][0]["evals"] == 2)
a3 = api.add_image(data_url, "окно «Лиса.ai @ 100 %»")
r = api.journal_for_rate([a3["id"]])
check("another work while a journal is open: its own new journal, and we say so", r.get("created")
      and r.get("other") == "Кот-принц" and r["chat"]["journal"]["work"] == "Лиса")
api.send("Оцени мою работу.", [a3["id"]], "soft")
wait_idle(api)
lisa_id = api._chat_id
r = api.journal_for_rate([api.add_image(data_url, "вставленная картинка")["id"]])
check("a pasted picture (no file name): goes to the journal that is open", r.get("ok") and not r.get("switched")
      and r["chat"]["journal"]["work"] == "Лиса")
lst = api.journal_list()
check("journal list: two works, the open one marked, no «all works» yet", len(lst["items"]) == 2 and lst["all"] is None
      and [i["work"] for i in lst["items"] if i["current"]] == ["Лиса"] and lst["enabled"] is True)
r = api.journal_open(kot["id"])
check("open a journal from the list", r.get("ok") and r["chat"]["journal"]["evals"] == 2 and api._chat_id == kot["id"])
LAST.clear()
r = api.progress()
check("«Мой прогресс»: a short question with the first and the last snapshot", r.get("ok") and r["text"].startswith("📈")
      and len(r["atts"]) == 2, str(r)[:200])
wait_idle(api)
sysp = system_text()
check("progress: all evaluations go to the model, in order", "Она нажала «Мой прогресс» в журнале работы «Кот-принц»" in sysp
      and "1) " in sysp and "2) " in sysp and "строгий учитель" in sysp and "фанат" in sysp and "```speak" not in sysp.split("Оценки этой работы:")[1])
check("progress answer is kept in the journal", api._conv.all_turns()[-2].kind == "progress"
      and api.journal_list()["items"][0]["count"] == 8)
r = api.journal_open_all()
check("«all works»: a journal of its own, empty at first", r.get("ok") and r["chat"]["journal"]["kind"] == "progress_all"
      and r["chat"]["journal"]["work"] == "Все работы")
LAST.clear()
r = api.progress()
wait_idle(api)
sysp = system_text()
check("progress over all works: first and last evaluations of each work, no pictures", r.get("ok") and r["atts"] == []
      and "по всем работам" in sysp and "«Кот-принц», оценок: 2" in sysp and "«Лиса», оценок: 1" in sysp
      and "журнал оценок одной работы" not in sysp)
check("«all works» journal is listed apart", api.journal_list()["all"] is not None and len(api.journal_list()["items"]) == 2)
r = api.journal_rename(kot["id"], "  Котик   на троне ")
check("rename a journal", r == {"ok": True, "work": "Котик на троне"}
      and [i["work"] for i in api.journal_list()["items"] if i["id"] == kot["id"]] == ["Котик на троне"])
r = api.journal_open(kot["id"])
r = api.journal_merge(lisa_id, kot["id"])
merged = [i for i in api.journal_list()["items"] if i["id"] == kot["id"]][0]
check("merge: evaluations move by time, the other journal goes, file names of both are known",
      r.get("ok") and merged["evals"] == 3 and set(merged["keys"]) == {"кот принц", "лиса"}
      and lisa_id not in {i["id"] for i in api.journal_list()["items"]} and r["chat"]["journal"]["evals"] == 3)
check("the progress question is marked in the conversation for the window",
      any(m.get("kind") == "progress" for m in r["chat"]["messages"] if m["role"] == "user"))
ids_after = [t.id for t in api._conv.all_turns()]
check("merged journal: numbers in order, no repeats", ids_after == list(range(1, len(ids_after) + 1)))
a4 = api.add_image(data_url, "окно «Лиса_003.ai @ 100 %»")
api.space_chat()
r = api.journal_for_rate([a4["id"]])
check("after merging, the other file name finds the merged journal", r.get("switched") and not r.get("created")
      and r["chat"]["journal"]["id"] == kot["id"])
r = api.journal_delete(kot["id"])
check("delete the open journal: back to the questions", r.get("ok") and r.get("current") and api._space == "chat"
      and r["chat"] is not None)
api._busy = True
check("no progress while answering", "отвечаю" in api.progress().get("error", ""))
api._busy = False
check("progress outside a journal explained", "журнал" in api.progress().get("error", ""))
api.save_settings({"program": "1c"})
check("1С: evaluations stay in the usual conversation", api.journal_for_rate([a1["id"]]) == {"ok": True, "skip": True}
      and api._info()["journals"] is False)
api.save_settings({"program": "illustrator"})
r = api.journal_for_rate([api.add_image(data_url, "вставленная картинка")["id"]])
check("no file name and no journal open: a journal named by the date", r.get("created")
      and r["chat"]["journal"]["work"].startswith("Работа от "))
api._busy = True
check("busy: no switch to 1С while the answer still goes to a journal",
      "договорю" in api.save_settings({"program": "1c"}).get("error", "") and api._space == "journal"
      and api._cfg["program"] == "illustrator")
api._busy = False
r = api.save_settings({"program": "1c"})
check("switching to 1С closes the journal and gives the questions back", api._space == "chat" and r.get("space") == "chat"
      and isinstance(r.get("chat"), dict) and r["journals"] is False)
r = api.save_settings({"program": "illustrator"})
check("switching program restores its own questions, ordinary settings do not reload them",
      isinstance(r.get("chat"), dict) and "chat" not in api.save_settings({"program": "illustrator"}))
api.space_chat()

# ------------------------------------------------------------------ раздельные оценки, диалоги и действия Photoshop
from unittest.mock import patch
from tutor import core

api.new_chat()
api.send("Вопрос про Illustrator", [])
wait_idle(api)
ai_chat = api._chat_id
api.journal_for_rate([a1["id"]])
api.send("Оцени мою работу.", [a1["id"]], "strict")
wait_idle(api)
ai_journal = api._chat_id
api._next_step = "Открой монтажную область"
ai_key = "illustrator_test"
core.SCRIPTS[ai_key] = "var i = 1;"
core.MOUSE_TASKS[ai_key] = ("Задача Illustrator", None, "")
ps_info = api.save_settings({"program": "photoshop"})
check("Photoshop: leaves art journal, fresh questions and no stale tutorial steps",
      ps_info["journals"] and ps_info["rate_work"] and ps_info["space"] == "chat"
      and not ps_info["chat"]["messages"] and not api._next_step and "Photoshop" in ps_info["default_question"])
check("Photoshop: old Illustrator journal inaccessible", "error" in api.journal_open(ai_journal)
      and api._space == "chat" and "error" in api.history_open(ai_chat))
check("Photoshop: old actions refused", not api.run_script(ai_key)["ok"] and not api.run_mouse(ai_key)["ok"])
for tone in core.REVIEW_MODES:
    p = api._system_prompt("short", tone)
    check("Photoshop review and voice: " + tone, "Предмет: рисунок, ретушь" in p and "Layer Mask" in p
          and "Illustrator" not in p and "```speak" in p and "{speak_length}" not in p)
api.send("Вопрос про Photoshop", [])
wait_idle(api)
ps_chat = api._chat_id
check("Photoshop: real chat sends PS instruction, no old questions",
      "Adobe Photoshop" in LAST["body"]["messages"][0]["content"]
      and "Вопрос про Illustrator" not in json.dumps(LAST["body"]["messages"], ensure_ascii=False))
ps_pic = api.add_image(data_url, "окно «Adobe Photoshop»")
api._store.get(ps_pic["id"]).hwnd = 101
with patch.object(tutor.photoshop, "document_name", return_value="Кот-принц_002.psb") as get_doc, \
        patch.object(tutor.illustrator, "document_name", side_effect=AssertionError("wrong editor")):
    ps_j = api.journal_for_rate([ps_pic["id"]])
check("Photoshop: reads active document and makes separate journal for same filename",
      get_doc.called and ps_j.get("created") and ps_j["chat"]["journal"]["work"] == "Кот-принц")
api.send("Оцени мою работу.", [ps_pic["id"]], "soft")
wait_idle(api)
ps_jid = api._chat_id
check("Photoshop: only its own assessment is listed", [i["id"] for i in api.journal_list()["items"]] == [ps_jid]
      and (tutor.JOURNALS_DIR / "photoshop" / ps_jid / "chat.json").exists())
check("Photoshop: progress works", api.progress().get("ok"))
wait_idle(api)
check("Photoshop: overall progress uses its own data", api.journal_open_all().get("ok") and api.progress().get("ok"))
wait_idle(api)
core.PHOTOSHOP_PLANS["plan"] = '[{"op":"layer"}]'
core.MOUSE_TASKS["ps_task"] = ("Задача Photoshop", 101, "")
ps_target = ("Кот.psd", 111, "Основа", 7)
with patch.object(tutor.photoshop, "run", return_value=(True, "ok")) as execute, \
        patch.object(tutor.photoshop, "document_target", return_value=ps_target), \
        patch.object(tutor.illustrator, "run", side_effect=AssertionError("wrong editor")):
    prompt = api.run_script("plan")
    check("Photoshop: names actual target, does not execute on first tap",
          prompt.get("confirm") and "Кот.psd" in prompt["message"] and "Основа" in prompt["message"] and not execute.called)
    check("approved plan routed to Photoshop only", api.run_script("plan", prompt["confirm"])["ok"]
          and execute.call_count == 1 and execute.call_args.kwargs["target"] == ps_target)
    check("confirmation cannot be replayed", not api.run_script("plan", prompt["confirm"])["ok"]
          and execute.call_count == 1)
    core.PHOTOSHOP_PLANS["bad"] = "alert(3)"
    check("arbitrary JSX rejected before calling Photoshop", not api.run_script("bad")["ok"] and execute.call_count == 1)
with patch.object(tutor.mouse, "IS_WINDOWS", True), patch.object(tutor.wincapture, "user32", create=True), \
        patch.object(tutor.wincapture, "is_photoshop_window", return_value=False):
    check("Photoshop: wrong app blocked before mouse starts", "Photoshop" in api.run_mouse("ps_task")["message"])
ai_info = api.save_settings({"program": "illustrator"})
check("Illustrator: chat restored and photoshop actions disabled", ai_info["chat"]["id"] == ai_chat
      and not api.run_mouse("ps_task")["ok"] and not api.run_script("plan")["ok"])
check("Illustrator: same work's old journal kept, PS journal absent",
      ai_journal in [i["id"] for i in api.journal_list()["items"]] and "error" in api.journal_open(ps_jid))
ps_info = api.save_settings({"program": "photoshop"})
check("Photoshop: chat and work-specific progress restored", ps_info["chat"]["id"] == ps_chat
      and api.journal_for_rate([api.add_image(data_url, "окно «Кот-принц_003.psd @ 50%»")["id"]])["chat"]["journal"]["id"] == ps_jid)
api.save_settings({"program": "illustrator"})
api.new_chat()

# ------------------------------------------------------------------ прошлый ответ не освобождает новый
api._busy = False
r = api.send("Старый вопрос", [])
api._answer_gen += 1          # как будто уже начался следующий ответ
t0 = time.time()
while time.time() - t0 < 5 and not any("Старый" in str(t.text) for t in api._conv.snapshot()[-1:]) and \
        api._conv.snapshot()[-1].role != "assistant":
    time.sleep(0.05)
time.sleep(0.5)               # прошлый ответ успел дописать историю и закончиться
check("an older answer finishing late does not mark the newer one as done", r.get("ok") and api._busy is True)
api._busy = False

# ------------------------------------------------------------------ уборка: карантин и журнал (этап 1)
import safety  # noqa: E402

CW = Path(tempfile.gettempdir()) / "rep_api_clean"  # не внутри папки программы: её саму уборка не трогает
shutil.rmtree(CW, ignore_errors=True)
CC, CD = CW / "C", CW / "D"
for f, text in {CC / "Windows" / "kernel32.dll": "x", CC / "Users" / "di" / "Downloads" / "setup.exe": "s" * 3000,
                CC / "Users" / "di" / "Downloads" / "old.zip": "z" * 500, CD / "Фото" / "a.jpg": "j" * 1200}.items():
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, "utf-8")


class CleanBackend(safety.DevBackend):
    """Корзина как в Windows, только на временных папках ($I и $R)."""

    def bin_limits(self, root):
        return True, 10_000_000, 0

    def recycle(self, path, hwnd=None):
        d = Path(path).parents[len(Path(path).relative_to(CW).parts) - 2] / "$Recycle.Bin" / "S-1-5-21-t"
        d.mkdir(parents=True, exist_ok=True)
        tag = "X" + safety.secrets.token_hex(3) + Path(path).suffix
        (d / ("$I" + tag)).write_bytes(safety.make_bin_info(str(path), Path(path).stat().st_size, time.time()))
        Path(path).rename(d / ("$R" + tag))
        return True, False, ""

    def bin_find(self, original, since):
        root = CC if str(original).startswith(str(CC)) else CD
        return safety.scan_bin(str(root / "$Recycle.Bin"), original, since)

    def bin_restore(self, found, target):
        safety.restore_from_bin(found, target)


czones = safety.Zones(roots=[str(CC), str(CD)], system_root=str(CC), windows=[str(CC / "Windows")], programs=[],
                      program_data=[], users=str(CC / "Users"), profile=str(CC / "Users" / "di"),
                      containers=[str(CC / "Users" / "di"), str(CC / "Users" / "di" / "Downloads")],
                      own=[str(WORK)], quarantine_home=str(CC / "Users" / "di" / "AppData" / "Local" / "Q"))
api._cleaner = safety.Cleaner(czones, CW / "cleanup_log.jsonl", backend=CleanBackend())
api.save_settings({"program": "illustrator"})
api._cfg.pop("cleanup_tools", None)
check("cleanup: on by itself for Illustrator", api._cleanup_on() and api._info()["cleanup"] is True
      and api.get_settings()["cleanup_tools"] is True and api.get_settings()["quarantine_days"] == 7)
api._cfg["program"] = "1c"
check("cleanup: off by itself for 1С", not api._cleanup_on() and api.clean_state() == {"enabled": False}
      and "выключена" in api.clean_check([str(CD / "Фото" / "a.jpg")])["error"])
api._cfg["cleanup_tools"] = True
check("cleanup: in 1С only when switched on by hand", api._cleanup_on())
api.save_settings({"program": "illustrator", "cleanup_tools": True, "quarantine_days": 1000})
check("settings: the reminder period is kept sane", api._cfg["quarantine_days"] == 365 and api._q_days() == 365)
api.save_settings({"quarantine_days": "abc"})
check("settings: nonsense days fall back to a week", api._cfg["quarantine_days"] == 7)
setup_p = CC / "Users" / "di" / "Downloads" / "setup.exe"
plan = api.clean_check([str(setup_p), str(CC / "Windows" / "kernel32.dll")])
check("check: a token and what is allowed with reasons", plan.get("token") and [i["ok"] for i in plan["items"]] == [True, False]
      and plan["items"][1]["kind"] == "system" and plan["items"][0]["folder"].endswith("Downloads")
      and plan["items"][0]["can_trash"], str(plan)[:300])
api._mouse_running = True
r = api.clean_do(plan["token"], ["0"], "quarantine")
check("while «show with the mouse» runs, nothing is moved", "Проведи мышкой" in r.get("error", "") and setup_p.exists()
      and "Проведи мышкой" in api.clean_check([str(setup_p)]).get("error", "")
      and "Проведи мышкой" in api.clean_purge(["x"]).get("error", ""))
api._mouse_running = False
r = api.clean_do(plan["token"], ["0", "1"], "quarantine")
check("to the quarantine: the allowed file moved, the system one refused", r.get("done") == 1 and r.get("failed") == 1
      and not setup_p.exists() and r["state"]["items"][0]["name"] == "setup.exe"
      and r["state"]["items"][0]["remind_in"] == 7, str(r)[:300])
check("the journal shows it with the folder", r["state"]["log"][0]["action"] in ("quarantine",)
      and any(e["action"] == "quarantine" and e["ok"] and e["folder"].endswith("Downloads") for e in r["state"]["log"]))
iid = r["state"]["items"][0]["id"]
r = api.clean_restore(iid)
check("return from the quarantine", r.get("ok") and setup_p.exists() and r["state"]["items"] == [])
old_zip = CC / "Users" / "di" / "Downloads" / "old.zip"
plan = api.clean_check([str(old_zip)])
r = api.clean_do(plan["token"], ["0"], "trash")
check("to the Recycle Bin", r.get("done") == 1 and r.get("to_bin") and not old_zip.exists())
eid = [e for e in r["state"]["log"] if e["action"] == "trash"][0]["id"]
r = api.clean_undo(eid)
check("undo: back from the Recycle Bin", r.get("ok") and old_zip.exists())
photo = CD / "Фото" / "a.jpg"
plan = api.clean_check([str(photo)])
r = api.clean_do(plan["token"], ["0"], "quarantine")
pid = r["state"]["items"][0]["id"]
check("a photo on D goes to D's own quarantine", r["state"]["items"][0]["path"].startswith(str(CD)))
api._cleaner.clock = lambda: time.time() + 400 * 86400  # прошло больше года
info = api.ready()
check("at start the window hears what waited too long", info.get("clean_due", {}).get("ids") == [pid]
      and info["clean_due"]["count"] == 1)
check("«later» snoozes it", api.clean_snooze([pid])["snoozed"] == 1 and "clean_due" not in api.ready())
api._cleaner.clock = time.time
r = api.clean_purge([pid])
check("from the quarantine to the Recycle Bin", r.get("done") == 1 and r["state"]["items"] == [] and not photo.exists())
tutor.core.SCRIPTS["danger"] = "var f = new File('~/Desktop/a.txt'); f.remove();"
check("«do it for me» refuses a script that deletes files", "файлы на диске" in api.run_script("danger")["message"])
# ---- советчик по файлам (этап 3)
seen = []


dossiers = []


def fake_advise(cfg, prompts, d, inside="", images=None, should_stop=lambda: False):
    seen.append((d["name"], inside, bool(prompts["advisor"]) and bool(prompts["guard"])))
    dossiers.append(d)
    v = "never" if not d["safety"]["allowed"] else "delete_ok"
    return {"advice": {"verdict": v, "confidence": .9}, "guard": None,
            "final": tutor.advisor.merge({"verdict": v, "confidence": .9}, None, d["safety"]["allowed"]),
            "usage": {"advisor": [{"in": 1000, "out": 100}], "guard": [{"in": 500, "out": 50}]}}


tutor.advisor.advise = fake_advise
tutor.dossier.signatures = lambda paths: {}
tutor.dossier.installed_programs = lambda: []
note = CC / "Users" / "di" / "Downloads" / "note.txt"
note.parent.mkdir(parents=True, exist_ok=True)
note.write_text("hello", "utf-8")
api._cfg.update({"advisor_price_in": 100, "advisor_price_out": 0, "guard_price_in": 1000, "price_out": 0})
win.calls.clear()
r = api.adv_start([str(note), str(CC / "Windows" / "kernel32.dll")])
check("advisor: safety answer at once", r.get("job") and [i["ok"] for i in r["items"]] == [True, False], str(r)[:200])
t0 = time.time()
while sum("advItem" in c and '"final"' in c for c in win.calls) < 2 and time.time() - t0 < 10:
    time.sleep(0.05)
done = [c for c in win.calls if "advItem" in c and '"final"' in c]
check("advisor: both opinions reach the window, the forbidden one is «never»", len(done) == 2
      and '"verdict": "never"' in done[1] and seen[0][2])
check("advisor: what was sent is shown", '"sent"' in done[0] and "note.txt" in done[0])
check("advisor: without permission the content of a file stays at home", seen[0][:2] == ("note.txt", "") and "hello" not in done[0])
check("advisor: spending by role with its own prices", '"cost": 0.6' in done[0], done[0][-300:])
win.calls.clear()
api.adv_more(r["job"], 0)
t0 = time.time()
while not any("advItem" in c and '"final"' in c for c in win.calls) and time.time() - t0 < 10:
    time.sleep(0.05)
check("show content: now the text goes to the advisor", seen[-1][0] == "note.txt" and "hello" in seen[-1][1])
check("a closed job is explained", "закрыт" in api.adv_more("nope", 0).get("error", ""))
real_ask = tutor.core.ask
role_asks = []


def role_ask(cfg, system, turns, on_delta=lambda d: None, should_stop=lambda: False, on_retry=None, pin=None, usage=None):
    role_asks.append((cfg["model"], cfg["api_key"], cfg.get("stream")))
    if str(cfg["api_key"]).startswith("BAD"):
        raise tutor.core.ApiError("Ошибка 401. Ключ не подошёл. Проверь его в настройках. 无效的令牌")
    return "Есть", False


tutor.core.ask = role_ask
rc = api.check_roles({"advisor_model": "", "advisor_api_key": "", "guard_model": "cheap-model", "guard_api_key": "BADKEY1234"})
tutor.core.ask = real_ask
check("role check: each role asked with its own settings, nothing replaced", [x[:2] for x in role_asks]
      == [(api._cfg["model"], api._cfg["api_key"]), ("cheap-model", "BADKEY1234")], str(role_asks))
check("role check: the advisor answers on the shared key", rc["advisor"]["ok"] and rc["advisor"]["text"] == "Есть"
      and not rc["advisor"]["own_key"])
check("role check: the guard's own key rejected, said whose and where to fix", not rc["guard"]["ok"]
      and rc["guard"]["error"].startswith("Подстраховщик (модель cheap-model): Ошибка 401")
      and "«Подстраховщик: адрес и ключ»" in rc["guard"]["error"] and rc["guard"]["key_tail"] == "1234"
      and "BADKEY" not in json.dumps(rc, ensure_ascii=False), str(rc))
check("role check does not save the form", api._cfg.get("guard_api_key", "") != "BADKEY1234")

rootdir = CC / "repetitor-1.0.8"  # папка прямо в корне системного диска: место запрещено, но размер нужен
(rootdir / "sub").mkdir(parents=True, exist_ok=True)
for name, n in (("a.bin", 1000), ("b.bin", 2000), ("sub/c.bin", 3000)):
    (rootdir / name).write_bytes(b"x" * n)
win.calls.clear()
dossiers.clear()
r = api.adv_start([str(rootdir)])
t0 = time.time()
while not any("advItem" in c and '"final"' in c for c in win.calls) and time.time() - t0 < 10:
    time.sleep(0.05)
done = [c for c in win.calls if "advItem" in c and '"final"' in c]
check("forbidden folder: the check itself does not count it", r["items"][0]["ok"] is False and r["items"][0]["kind"] == "root"
      and r["items"][0]["size"] == 0)
check("forbidden folder: the dossier counts the real size for the model and the card",
      dossiers and dossiers[-1]["size"] == 6000 and dossiers[-1]["files"] == 3 and not dossiers[-1].get("size_partial")
      and done and '"size": 6000' in done[0] and '"files": 3' in done[0], str(done)[:300])
thinking = [c for c in win.calls if "advItem" in c and '"thinking"' in c]
check("the card learns the size before the answer", thinking and '"size": 6000' in thinking[0])
api.save_settings({"guard_mode": "yolo", "guard_price_in": "2,5"})
check("settings: guard mode kept sane, prices parsed", api._cfg["guard_mode"] == "risky" and api._cfg["guard_price_in"] == 2.5)
api._mouse_running = True
check("advisor is blocked while the mouse works", "мышкой" in api.adv_start([str(note)]).get("error", ""))
api._mouse_running = False
win.calls.clear()
api._ipc({"ask": ["C:\\x.exe"]})
check("a path from the context menu opens the advisor", any("advOpen" in c and "x.exe" in c for c in win.calls)
      and "SHOW" in win.calls)
check("from the command line", tutor.ask_args(["--ask", "a b.exe", "c"]) == ["a b.exe", "c"]
      and tutor.ask_args([]) is None)

# ---- переселение на HDD (этап 4)
DS = [{"letter": "C:", "kind": "SSD", "free": 10 * 1024 ** 3, "total": 500 * 1024 ** 3, "model": ""},
      {"letter": "D:", "kind": "HDD", "free": 900 * 1024 ** 3, "total": 2000 * 1024 ** 3, "model": ""}]
ITEMS = [{"id": "0", "name": "Big Game", "kind": "steam", "location": "C:\\S\\g", "drive": "C:", "media": "SSD",
          "size": 60 * 1024 ** 3, "last_used": 0, "services": [], "drivers": [], "anticheat": False},
         {"id": "1", "name": "Old", "kind": "program", "location": "D:\\Old", "drive": "D:", "media": "HDD", "size": 5,
          "last_used": 0, "services": [], "drivers": [], "anticheat": False},
         {"id": "2", "name": "Krita", "kind": "program", "location": "C:\\K", "drive": "C:", "media": "SSD",
          "size": 1024 ** 3, "last_used": 0, "services": [], "drivers": [], "anticheat": False}]
got_items = []
collects = []


def fake_collect(progress, stop):
    collects.append(1)
    progress("Смотрю диски…")
    return {"disks": [dict(d) for d in DS], "items": [dict(i) for i in ITEMS], "has_hdd": True, "has_ssd": True}


tutor.mover.collect = fake_collect


def fake_mover_advise(cfg, prompts, items, progress, stop):
    got_items.append(([i["id"] for i in items], cfg["_target"], bool(prompts["mover"]) and bool(prompts["mover_guard"])))
    answers = {"0": ("move_hdd", "давно не играла"), "2": ("keep_ssd", "рисуешь каждый день")}
    return {"results": {it["id"]: tutor.mover.merge(it, {"verdict": answers[it["id"]][0], "method": "none", "risk": "low",
                                                         "reason": answers[it["id"]][1]}, None, False, False)
                        for it in items if it["id"] in answers},
            "errors": [], "usage": {"advisor": [{"in": 100, "out": 10}]}}


tutor.mover.advise = fake_mover_advise
api._cfg["hdd_target_dir"] = ""
win.calls.clear()
first = api.mover_start()
second = api.mover_start()
check("mover: started, a second start waits", first.get("ok") and "Уже" in second.get("error", ""), str((first, second)))
t0 = time.time()
while not any("moverDone" in c for c in win.calls) and time.time() - t0 < 10:
    time.sleep(0.05)
done = [c for c in win.calls if "moverDone" in c]
last = api.mover_state()["last"]
check("mover: only what is not on HDD goes to the model, target is the HDD", got_items and got_items[0][0] == ["0", "2"]
      and got_items[0][1] == "D:\\Программы" and got_items[0][2], str(got_items))
check("mover: rows sorted by freed space, HDD ones marked", last and [r["name"] for r in last["rows"]][0] == "Big Game"
      and last["rows"][0]["method"] == "steam_move" and {r["name"]: r["verdict"] for r in last["rows"]}["Old"] == "on_hdd"
      and last["freed"] == 60 * 1024 ** 3, str(last)[:400])
check("mover: what was sent is kept, progress reached the window", len(last["sent"]) == 2
      and any("moverProgress" in c for c in win.calls) and not api.mover_state()["running"])
check("mover: open only known places", "Неизвестно" in api.mover_open("cmd.exe").get("error", ""))
check("mover: a Steam game page only by a numeric id", "Неизвестно" in api.mover_open("steam_game", "570; calc").get("error", "")
      and "Неизвестно" not in api.mover_open("steam_game", "570").get("error", ""))
check("mover: folder properties only for a known folder", "Неизвестная папка" in api.mover_folder_props("nope").get("error", ""))
check("mover: disks known at once from the last result", [d["letter"] for d in api.mover_disks()["disks"]] == ["C:", "D:"])
r = api.mover_disk_type("c:", "HDD")
check("disk type fixed by hand: saved, shown, a re-run is offered", r.get("rerun") and api._cfg["disk_types"] == {"C:": "HDD"}
      and [(d["letter"], d["kind"], d["manual"], d["auto"]) for d in r["disks"]][0] == ("C:", "HDD", True, "SSD"), str(r)[:300])
check("disk type: nonsense refused", "Непонятно" in api.mover_disk_type("C:\\Windows", "HDD").get("error", "")
      and "Непонятно" in api.mover_disk_type("C:", "flash").get("error", ""))
win.calls.clear()
got_items.clear()
api.mover_start()
t0 = time.time()
while not any("moverDone" in c for c in win.calls) and time.time() - t0 < 10:
    time.sleep(0.05)
last = api.mover_state()["last"]
check("re-run after the fix: programs are not collected again", len(collects) == 1
      and any("уже собранный список" in c for c in win.calls), str(len(collects)))
check("re-run after the fix: C: counts as HDD, nothing left to move", {r_["name"]: r_["verdict"] for r_ in last["rows"]}
      == {"Big Game": "on_hdd", "Old": "on_hdd", "Krita": "on_hdd"} and not got_items and last["freed"] == 0)
win.calls.clear()
api.mover_start()
t0 = time.time()
while not any("moverDone" in c for c in win.calls) and time.time() - t0 < 10:
    time.sleep(0.05)
check("the next run collects afresh", len(collects) == 2)
r = api.mover_disk_type("C:", "auto")
# её отметки: важнее советчика, сразу в таблице, запоминаются
win.calls.clear()
got_items.clear()
api.mover_start()
t0 = time.time()
while not any("moverDone" in c for c in win.calls) and time.time() - t0 < 10:
    time.sleep(0.05)
row = next(r_ for r_ in api.mover_state()["last"]["rows"] if r_["name"] == "Big Game")
check("rows carry a pin key and the date text", row["pin_key"] == "steam:big game" and row["last_text"] == "неизвестно")
r = api.mover_pin("steam:big game", "keep_ssd")
big = next(r_ for r_ in r["last"]["rows"] if r_["name"] == "Big Game")
check("pinned to SSD: shown at once, nothing freed, remembered", big["verdict"] == "keep_ssd" and big["pinned"] == "keep_ssd"
      and r["last"]["freed"] == 0 and api._cfg["mover_pins"] == {"steam:big game": "keep_ssd"})
check("pin: nonsense refused", "Непонятная" in api.mover_pin("steam:big game", "delete").get("error", ""))
win.calls.clear()
got_items.clear()
api.mover_start()
t0 = time.time()
while not any("moverDone" in c for c in win.calls) and time.time() - t0 < 10:
    time.sleep(0.05)
big = next(r_ for r_ in api.mover_state()["last"]["rows"] if r_["name"] == "Big Game")
check("next run: the pinned program is not asked about, her choice kept", got_items and "0" not in got_items[0][0]
      and big["verdict"] == "keep_ssd" and big["pinned"] == "keep_ssd", str(got_items))
r = api.mover_pin("steam:big game", None)
big = next(r_ for r_ in r["last"]["rows"] if r_["name"] == "Big Game")
check("pin removed: forgotten, the row waits for a new run", api._cfg["mover_pins"] == {} and not big.get("pinned")
      and big["verdict"] == "unknown")
r = api.mover_disk_type("C:", "auto")
check("back to auto: the hand fix removed", api._cfg["disk_types"] == {} and r["disks"][0]["kind"] == "SSD"
      and not r["disks"][0]["manual"])
api.save_settings({"hdd_target_dir": "  E:\\Games  "})
check("settings: target folder kept", api._cfg["hdd_target_dir"] == "E:\\Games")

api._cfg["cleanup_tools"] = False
check("switched off: the panel says so", api.clean_state() == {"enabled": False}
      and "выключена" in api.clean_undo("x").get("error", ""))
api._cfg["cleanup_tools"] = True

win.calls.clear()
before_turns = api._conv.snapshot()
api.send("тест лимита модели", [])
wait_idle(api)
check("a reasoning-only truncated answer has a useful error", any("исчерпала лимит" in code for code in win.calls))
check("reasoning does not appear, failed question stays out of history",
      not any("HIDDEN-FIXTURE" in code for code in win.calls) and api._conv.snapshot() == before_turns)

api._on_closed()
check("tmp cleaned on close", not tutor.TMP_DIR.exists())

srv.shutdown()
print("\nfails:", fails)
sys.exit(1 if fails else 0)
