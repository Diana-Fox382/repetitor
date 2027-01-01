"""Проверки ядра репетитора: разбор, отрисовка, поток ответов, мок-сервер."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402
from PIL import Image  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


# ---------------- hotkeys
check("hotkey F9", core.parse_hotkey("F9")[1:] == (0x78, "F9"))
m, vk, shown = core.parse_hotkey("ctrl + alt + s")
check("hotkey ctrl+alt+s", m == 0x3 and vk == ord("S") and shown == "Ctrl+Alt+S", shown)
for bad in ["s", "", "ctrl+alt", "ctrl+ы", "ctrl+a+b"]:
    try:
        core.parse_hotkey(bad)
        check(f"hotkey rejects {bad!r}", False)
    except ValueError:
        check(f"hotkey rejects {bad!r}", True)

# ---------------- endpoint urls
E = core.endpoint_url
check("gemini openai address", E("https://generativelanguage.googleapis.com/v1beta/openai/", "openai")
      == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
check("url openai /v1", E("https://x.ru/v1/", "openai") == "https://x.ru/v1/chat/completions")
check("url openai bare", E("https://x.ru", "openai") == "https://x.ru/v1/chat/completions")
check("url anthropic bare", E("https://x.ru", "anthropic") == "https://x.ru/v1/messages")
check("url anthropic /v1", E("https://x.ru/api/v1", "anthropic") == "https://x.ru/api/v1/messages")
check("url full given", E("https://x.ru/v1/chat/completions", "openai") == "https://x.ru/v1/chat/completions")

# ---------------- images
big = Image.new("RGB", (2560, 1440), "white")
small = core.fit_image(big, 1568, 1150000)
check("fit 2560x1440 within limits", small.width <= 1568 and small.width * small.height <= 1150000, small.size)
check("fit keeps aspect", abs(small.width / small.height - 16 / 9) < 0.01, small.size)
rgba = Image.new("RGBA", (100, 50), (0, 0, 0, 0))
check("transparent -> white", core.fit_image(rgba, 1568, 1150000).getpixel((5, 5)) == (255, 255, 255))
rec = core.make_image_rec(Image.new("RGB", (813, 643), "pink"), "тест")
check("rec size unchanged for small image", (rec.w, rec.h) == (813, 643))
check("rec png", rec.media_type == "image/png" and rec.url.startswith("tmp/"))

# ---------------- messages
turns = [core.Turn("user", "Первый", [rec]), core.Turn("assistant", "Ответ"),
         core.Turn("user", "Второй", [rec]), core.Turn("assistant", "Ответ 2"),
         core.Turn("user", "Третий", [rec, rec])]
msgs = core.build_messages(turns, "openai", 2)
check("first image dropped (keep 2)", not any(p.get("type") == "image_url" for p in msgs[0]["content"]))
check("third message has 2 images", sum(p.get("type") == "image_url" for p in msgs[4]["content"]) == 2)
check("caption has size", "Картинка 2: 813×643" in json.dumps(msgs[4], ensure_ascii=False))
amsgs = core.build_messages(turns, "anthropic", 2)
check("anthropic image block", amsgs[4]["content"][1]["type"] == "image"
      and amsgs[4]["content"][1]["source"]["media_type"] == "image/png")
url, headers, body = core.build_request({"api_format": "anthropic", "base_url": "https://x.ru", "api_key": "k",
                                          "model": "m", "max_tokens": 100}, "SYS", turns, True)
check("anthropic system top-level", body["system"] == "SYS" and body["messages"][0]["role"] == "user")
url, headers, body = core.build_request({"api_format": "openai", "base_url": "https://x.ru/v1", "api_key": "k",
                                          "model": "m", "max_tokens": 100}, "SYS", turns, True)
check("openai system message first", body["messages"][0] == {"role": "system", "content": "SYS"})
check("openai bearer", headers["Authorization"] == "Bearer k")

# ---------------- streaming parsers
oa = [b'data: {"choices":[{"delta":{"role":"assistant"}}]}', b"",
      'data: {"choices":[{"delta":{"content":"Привет, "}}]}'.encode(), b"",
      'data: {"choices":[{"delta":{"content":"мир"},"finish_reason":"length"}]}'.encode(),
      b"data: [DONE]"]
got = []
text, trunc = core.parse_stream(iter(oa), "openai", got.append, lambda: False)
check("openai stream text", text == "Привет, мир" and got == ["Привет, ", "мир"], text)
check("openai truncated flag", trunc)
an = [b"event: message_start", b'data: {"type":"message_start"}',
      b"event: content_block_delta",
      'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Кончик "}}'.encode(),
      'data:{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"острый"}}'.encode(),
      b'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}',
      b'data: {"type":"message_stop"}']
text, trunc = core.parse_stream(iter(an), "anthropic", lambda d: None, lambda: False)
check("anthropic stream text", text == "Кончик острый" and not trunc, text)
try:
    core.parse_stream(iter([b'data: {"type":"error","error":{"message":"Overloaded"}}']), "anthropic",
                      lambda d: None, lambda: False)
    check("anthropic stream error raises", False)
except core.ApiError as e:
    check("anthropic stream error raises", "Overloaded" in str(e))
stop_after = {"n": 0}


def stopper():
    stop_after["n"] += 1
    return stop_after["n"] > 2


text, _ = core.parse_stream(iter(oa), "openai", lambda d: None, stopper)
check("stream stops on request", text == "Привет, ", text)
check("whole openai", core.parse_whole({"choices": [{"message": {"content": "да"}}]}, "openai") == ("да", False))
check("whole anthropic", core.parse_whole({"content": [{"type": "text", "text": "да"}], "stop_reason": "max_tokens"},
                                          "anthropic") == ("да", True))

# ---------------- rendering
reply = """Вот что вижу.

```overlay 1
<circle cx="355" cy="328" r="30" fill="none" stroke="#ff3b6b" stroke-width="4" onclick="alert(1)"/>
<script>alert(1)</script>
<style>text{fill:red}</style>
<image href="http://evil/x.png"/>
```

Крупно:

```overlay 1 crop=600,90,200,140
<circle cx="707" cy="160" r="12" fill="none" stroke="#ff3b6b" stroke-width="4"/>
```

```svg
<svg width="300" height="120" xmlns="http://www.w3.org/2000/svg"><style>.a{fill:#333}</style><text class="a" x="10" y="20">Было & стало</text></svg>
```

Код для примера:

```xml
<svg viewBox="0 0 10 10"><rect width="5" height="5"/></svg>
```

<svg viewBox="0 0 50 50"><circle cx="25" cy="25" r="20"/></svg>

| a | b |
|---|---|
| 1 | 2 |
"""
html = core.render_reply(reply, [rec])
check("overlay figure present", html.count('class="annot"') == 2, html[:300])
check("overlay uses image url", f'href="{rec.url}"' in html)
check("crop viewBox", 'viewBox="600 90 200 140"' in html)
check("full viewBox", 'viewBox="0 0 813 643"' in html)
check("script removed", "<script" not in html and "alert(1)" not in html.replace("&lt;", ""), "")
check("onclick removed", "onclick" not in html)
check("style removed from overlay", "text{fill:red}" not in html)
check("foreign image removed", "evil" not in html)
check("diagram as img", html.count('class="diagram"') == 2, str(html.count('class="diagram"')))
check("xml code stays code", "<pre><code" in html and "&lt;svg viewBox" in html)
check("table rendered", "<table>" in html)
import base64, re  # noqa: E402
imgs = re.findall(r'src="data:image/svg\+xml;base64,([^"]+)"', html)
dec = [base64.b64decode(x).decode() for x in imgs]
check("ampersand fixed in diagram", any("&amp; стало" in d for d in dec), dec[0][:200] if dec else "")
check("diagram keeps style", any(".a{fill:#333}" in d for d in dec))
check("viewBox added from width/height", any('viewBox="0 0 300 120"' in d for d in dec))
check("xmlns added to raw svg", all('xmlns="http://www.w3.org/2000/svg"' in d for d in dec))
html2 = core.render_reply("```overlay 2\n<circle cx='1' cy='1' r='1'/>\n```", [])
check("overlay without image -> note", "draw-error" in html2)
html3 = core.render_reply("```svg\n<svg viewBox='0 0 10 10'><text>a < b</text></svg>\n```", [])
check("broken xml falls back inline", 'class="diagram inline"' in html3 or "data:image/svg" in html3)

# ---------------- mock server, end to end
RECORD = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n).decode())
        RECORD.append((self.path, dict(self.headers), body))
        if self.path.startswith("/bad"):
            self.send_response(401)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": "Неверный ключ"}}, ensure_ascii=False).encode())
            return
        if self.path.startswith("/needbearer") and "authorization" not in {k.lower() for k in self.headers}:
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"no key"}')
            return
        if self.path.startswith("/newoai") and "max_tokens" in body:
            self.send_response(400)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"Use max_completion_tokens instead"}}')
            return
        is_anthropic = self.path.endswith("/messages")
        has_image = "image" in json.dumps(body)
        answer = ("Красный" if has_image else "Да, связь есть") if body.get("max_tokens", 999) <= 300 \
            or body.get("max_completion_tokens", 999) <= 300 else "Смотри: ```overlay 1\n<circle cx=\"10\" cy=\"10\" r=\"5\"/>\n```\nГотово."
        if body.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")  # без charset!
            self.end_headers()
            chunks = [answer[i:i + 3] for i in range(0, len(answer), 3)]
            for c in chunks:
                if is_anthropic:
                    ev = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": c}}
                else:
                    ev = {"choices": [{"delta": {"content": c}}]}
                self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b'data: {"type":"message_stop"}\n\n' if is_anthropic else b"data: [DONE]\n\n")
        else:
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            if is_anthropic:
                data = {"content": [{"type": "text", "text": answer}], "stop_reason": "end_turn"}
            else:
                data = {"choices": [{"message": {"content": answer}, "finish_reason": "stop"}]}
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode())


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"

for fmt in ("openai", "anthropic"):
    for stream in (True, False):
        cfg = dict(core.DEFAULTS, api_format=fmt, base_url=base + "/v1", api_key="k", model="m", stream=stream)
        got = []
        text, _ = core.ask(cfg, "SYS", [core.Turn("user", "вопрос", [rec])], got.append)
        check(f"e2e {fmt} stream={stream}", text.startswith("Смотри") and "".join(got) == text, text[:40])
        r = core.check_connection(cfg)
        check(f"check_connection {fmt} stream={stream}", r["text_ok"] and r["image_ok"], json.dumps(r, ensure_ascii=False))

cfg = dict(core.DEFAULTS, api_format="openai", base_url=base + "/bad/v1", api_key="k", model="m")
try:
    core.ask(cfg, "", [core.Turn("user", "x")])
    check("401 raises", False)
except core.ApiError as e:
    check("401 message readable", "401" in str(e) and "Неверный ключ" in str(e) and "Ключ не подошёл" in str(e), str(e))

RECORD.clear()
cfg = dict(core.DEFAULTS, api_format="anthropic", base_url=base + "/needbearer", api_key="kk", model="m")
text, _ = core.ask(cfg, "", [core.Turn("user", "x")])
check("anthropic falls back to Bearer", text.startswith("Смотри") and len(RECORD) == 2
      and RECORD[1][1].get("Authorization") == "Bearer kk", str([r[1].get('Authorization') for r in RECORD]))

RECORD.clear()
cfg = dict(core.DEFAULTS, api_format="openai", base_url=base + "/newoai/v1", api_key="k", model="m")
text, _ = core.ask(cfg, "", [core.Turn("user", "x")])
check("max_completion_tokens retry", text.startswith("Смотри") and "max_completion_tokens" in RECORD[-1][2])

cfg = dict(core.DEFAULTS, api_format="openai", base_url="http://127.0.0.1:1/v1", api_key="k", model="m")
try:
    core.ask(cfg, "", [core.Turn("user", "x")])
    check("connection error raises", False)
except core.ApiError as e:
    check("connection error readable", "Не получилось подключиться" in str(e), str(e))

# ------------------------------------------------------------------ повторы при перегрузке
SEQ = []


class Busy(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        code = SEQ.pop(0) if SEQ else 200
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.end_headers()
        if code == 200:
            self.wfile.write(json.dumps({"choices": [{"message": {"content": "ок"}}]}).encode())
        else:  # так отвечает Gemini: ошибка внутри списка
            self.wfile.write(json.dumps([{"error": {"code": code, "message": "high demand",
                                                    "status": "UNAVAILABLE"}}]).encode())


busy = ThreadingHTTPServer(("127.0.0.1", 0), Busy)
threading.Thread(target=busy.serve_forever, daemon=True).start()
burl = f"http://127.0.0.1:{busy.server_address[1]}/v1/chat/completions"
core.RETRY_DELAYS = (0.05,)
seen = []
SEQ[:] = [503, 503]
check("503 twice then ok", core._post(burl, {}, {"x": 1}, False, "openai", 20, lambda i, n: seen.append((i, n))).status_code == 200
      and not SEQ and seen == [(1, 20), (2, 20)], str(seen))
SEQ[:] = [503] * 19
check("19 overloads still end in an answer", core._post(burl, {}, {"x": 1}, False, "openai", 20).status_code == 200)
SEQ[:] = [503, 503]
core.RETRY_DELAYS = (5.0,)
try:
    core._post(burl, {}, {"x": 1}, False, "openai", 20, None, lambda: True)
    check("stop button ends the wait", False)
except core.ApiError as e:
    check("stop button ends the wait", "Остановлено" in str(e), str(e))
core.RETRY_DELAYS = (0.05,)
SEQ[:] = [503, 503, 503]
try:
    core._post(burl, {}, {"x": 1}, False, "openai")
    check("503 three times explained", False)
except core.ApiError as e:
    check("503 three times explained", "перегружена" in str(e) and "high demand" in str(e), str(e))
SEQ[:] = [429, 200]
try:
    core._post(burl, {}, {"x": 1}, False, "openai")
    check("429 not retried", False)
except core.ApiError:
    check("429 not retried", SEQ == [200])
busy.shutdown()

srv.shutdown()
# ------------------------------------------------------------------ программы: Illustrator, Photoshop, Unity и 1С
ROOT = Path(__file__).resolve().parents[1]
check("programs known", set(core.PROGRAMS) == {"illustrator", "photoshop", "unity", "1c", "free"})
check("free mode is a program of its own", core.program_of({"program": "free"}) == "free")
check("unknown program is illustrator", core.program_of({"program": "excel"}) == "illustrator" and core.program_of(None) == "illustrator")
check("default config is illustrator", core.program_of(core.DEFAULTS) == "illustrator")
for key, prog in core.PROGRAMS.items():
    check(f"{key}: prompt files exist", (ROOT / prog["prompt"]).exists() and (ROOT / prog["voice_prompt"]).exists()
          and (ROOT / prog["friend_prompt"]).exists() and (not prog.get("roles") or (ROOT / prog["roles"]).exists()))
ps = core.PROGRAMS["photoshop"]
pps = (ROOT / ps["prompt"]).read_text("utf-8")
check("photoshop: dedicated programme and action format",
      all("```" + tag in pps for tag in ("overlay", "svg", "mouse", "next", "photoshop"))
      and "Illustrator" not in pps and "маска" in pps and "Photoshop" in pps and ps.get("rate", True))
both = '```photoshop\n[{"op":"layer","name":"<img>"}]\n```\n```jsx\nalert(1)\n```\n```mouse\nСлой\n```'
photo = core.render_reply(both, [], actions=ps["actions"])
check("photoshop: only plan and mouse, no arbitrary JSX", photo.count('class="aiscript') == 2 and
      'data-mouse="ps_' in photo and 'Выполнить в Photoshop' in photo and 'Выполнить в Illustrator' not in photo
      and "&lt;img&gt;" in photo and "<img>" not in photo)
check("photoshop plans do not cross to other programs",
      all("Выполнить в Photoshop" not in core.render_reply(both, [], actions=core.PROGRAMS[k]["actions"])
          for k in ("illustrator", "unity", "free", "1c")))
un = core.PROGRAMS["unity"]
pun = (ROOT / un["prompt"]).read_text("utf-8")
check("unity: marks, diagrams, steps and C# code, and two buttons: do it and show it with the mouse", un["actions"] == ("unity", "mouse") and un.get("rate", True)
      and all(w in pun for w in ("```overlay", "```svg", "```next", "```unity", "```mouse", "csharp", "только когда она просит сделать", "Не пиши, что уже сделано"))
      and "```illustrator" not in pun and "ничего не нажимаешь" not in pun)
html = core.render_reply("Сделаю.\n```unity\nПоставить  куб\nна пол\n```\n```mouse\nПоказать куб\n```\n```unity\n\n```", [], actions=un["actions"])
key = html.split('data-unity="', 1)[1][:10]
check("unity: a card with the task, an empty block is nothing", core.UNITY_TASKS[key] == ("Поставить куб на пол", None) and ">Поставить куб на пол<" in html
      and html.count("aiunity") == 1 and html.count("aimouse") == 1)
check("unity: the same task drawn again keeps its card", key in core.render_reply("```unity\nПоставить куб на пол\n```", [], actions=un["actions"]))
html = core.render_reply("```unity\nПоставить <b>куб</b>\n```", [], actions=un["actions"], deed={"task": "Поставить <b>куб</b>", "ok": True, "summary": "Куб <i>стоит</i>"})
check("unity: the past result is in the card, tags are only text", "✓ Куб &lt;i&gt;стоит&lt;/i&gt;" in html and "Поставить &lt;b&gt;куб" in html and 'class="aires ok"' in html)
check("unity: other sections show it as code", "data-unity" not in core.render_reply("```unity\nзадача\n```", [], actions=("script", "mouse")))
check("unity: what a beginner loses first and what old lessons call differently", all(w in pun for w in ("в режиме Play не сохраняются", "с самой верхней красной", "linearVelocity", "FindAnyObjectByType",
      "Build Profiles", "UnityEngine.InputSystem", "Render Pipeline Converter", "Сравнения с анимацией")))
pfree = (ROOT / "prompt_free.txt").read_text("utf-8")
check("free prompt: marks, diagrams and steps; no script or mouse blocks; honest about facts",
      "```overlay" in pfree and "```svg" in pfree and "```next" in pfree and "```illustrator" not in pfree
      and "```mouse" not in pfree and "Не выдумывай факты" in pfree and "Интернета у тебя нет" in pfree
      and "Illustrator" not in pfree)
free = core.PROGRAMS["free"]
check("free mode: no actions or rating", free["actions"] == () and free["rate"] is False
      and free["review_subject"] == ""
      and core.PROGRAMS["illustrator"].get("rate", True) and core.PROGRAMS["1c"].get("rate", True))
roles_text = (ROOT / free["roles"]).read_text("utf-8")
intro, roles = core.split_sections(roles_text)
check("chat roles: common rules and every role", set(roles) == {"common", *core.REVIEW_MODES}
      and all(roles[m].startswith("Роль: ") for m in core.REVIEW_MODES), str(set(roles)))
fan = core.chat_role_block(roles, "fan")
check("chat role block: common first, then the role; not an evaluation", fan.startswith("Выбранная роль")
      and "Роль: фанат" in fan and "стиль общения" in fan and "Полная оценка" not in fan and intro.split()[0] not in fan
      and "Роль: строгий" not in fan)
check("chat role block: unknown or empty role gives nothing", core.chat_role_block(roles, "boss") == ""
      and core.chat_role_block({}, "fan") == "" and core.chat_role_block(roles, None) == "")
check("chat roles: honest choice and no romance kept", "честный выбор" in roles["common"].lower()
      and "без романтики" in roles["loving"] and "выдумывать факты нельзя" in roles["fan"])
p1c = (ROOT / "prompt_1c.txt").read_text("utf-8")
check("1c prompt: marks and diagrams, no script or mouse blocks",
      "```overlay" in p1c and "```svg" in p1c and "```illustrator" not in p1c and "```mouse" not in p1c)
check("1c prompt: employee data may be named, careful with past months", "скрывать их не нужно" in p1c.lower()
      and "не повторяй" not in p1c.lower() and "главным бухгалтером" in p1c)
check("1c actions off", core.PROGRAMS["1c"]["actions"] == () and set(core.PROGRAMS["illustrator"]["actions"]) == {"script", "mouse"})
reply = "Так:\n```illustrator\n// круг\nREP.circle(1,1,1);\n```\n```mouse\nпоказать\n```"
html_1c = core.render_reply(reply, [], [], actions=())
check("1c: blocks stay plain code, no buttons", "aiscript" not in html_1c and html_1c.count("<pre") == 2, html_1c[:300])
html_il = core.render_reply(reply, [], [])
check("illustrator: both action cards", html_il.count('class="aiscript') == 2, html_il[:300])

# ------------------------------------------------------------------ пошаговый показ: блок next
steps = []
html_next = core.render_reply("1. Открой File\n2. Export\n\n```next\n  Открой меню <File>.\n```", [], [], next_out=steps)
check("next block becomes a step card", steps == ["Открой меню <File>"] and 'class="ainext"' in html_next
      and "&lt;File&gt;" in html_next and "<File>" not in html_next, html_next[-300:])
check("empty next block ignored", "ainext" not in core.render_reply("```next\n   \n```", [], [], next_out=[]))
check("next card works in 1C too", "ainext" in core.render_reply("```next\nНажми «Создать»\n```", [], [], actions=()))
for name in ("prompt.txt", "prompt_1c.txt", "prompt_free.txt", "prompt_unity.txt"):
    check(f"{name}: explains step-by-step", "```next" in (ROOT / name).read_text("utf-8"))

# ---------------- разговор: номера реплик, правка с середины, удаление, склейка
conv = core.Conversation()
ids = [conv.add(core.Turn(r, t)) for r, t in (("user", "q1"), ("assistant", "a1"), ("user", "q2"), ("assistant", "a2"))]
check("turn ids grow", ids == [1, 2, 3, 4], str(ids))
check("get by id", conv.get(3).text == "q2" and conv.get(99) is None)
check("truncate from the middle", conv.truncate_from(3) == 2 and [t.text for t in conv.snapshot()] == ["q1", "a1"])
check("ids keep growing after truncate", conv.add(core.Turn("user", "q2 fixed")) == 5)
check("truncate from a forgotten id", conv.truncate_from(4) == 1 and conv.last_role() == "assistant")
conv.add(core.Turn("user", "q3"))
conv.add(core.Turn("assistant", "a3"))
check("remove one answer", conv.remove([2]) == 1 and [t.text for t in conv.snapshot()] == ["q1", "q3", "a3"])
check("remove leaves user first", conv.remove([1]) == 1 and conv.snapshot()[0].text == "q3")
conv.add(core.Turn("user", "q4"))
conv.remove([7])  # ответ a3 удалили: дальше два вопроса подряд
check("removing an answer can leave two questions", [t.role for t in conv.snapshot()] == ["user", "user"])
img_a = core.ImageRec("a", "", "QQ==", "image/png", 10, 10, "первое окно")
img_b = core.ImageRec("b", "", "Qg==", "image/png", 10, 10, "второе окно")
merged = core.merge_runs([core.Turn("user", "раз", [img_a], 1), core.Turn("user", "два", [img_b], 2),
                          core.Turn("assistant", "ответ", [], 3), core.Turn("assistant", "", [], 4)])
check("merge runs of one side", [(t.role, t.text) for t in merged] == [("user", "раз\n\nдва"), ("assistant", "ответ")],
      str([(t.role, t.text) for t in merged]))
check("merge keeps both pictures", [r.id for r in merged[0].images] == ["a", "b"])
mm = core.build_messages([core.Turn("user", "раз", [img_a], 1), core.Turn("user", "два", [img_b], 2)], "openai", 2)
check("request has no two user messages in a row", len(mm) == 1 and sum(p.get("type") == "image_url" for p in mm[0]["content"]) == 2)
conv2 = core.Conversation()
conv2.add(core.Turn("user", "раз", [img_a]))
conv2.add(core.Turn("user", "два", [img_b]))
check("last images numbered like the model sees them", [r.id for r in conv2.last_images()] == ["a", "b"])

# ---------------- оценка работы и тёплый режим
ROOT = Path(__file__).resolve().parents[1]
read = lambda name: (ROOT / name).read_text("utf-8")  # noqa: E731
texts = [core.REVIEW_COMMON, "prompt_photoshop.txt", "review_photoshop.txt", "voice_prompt_photoshop.txt",
         "review_illustrator.txt", "review_1c.txt", core.GENDER_PROMPT, "friend_prompt.txt",
         "friend_prompt_1c.txt", "prompt.txt", "prompt_1c.txt", "voice_prompt.txt", "voice_prompt_1c.txt",
         "prompt_free.txt", "voice_prompt_free.txt", "friend_prompt_free.txt", "chat_roles.txt",
         "prompt_unity.txt", "voice_prompt_unity.txt", "friend_prompt_unity.txt", "review_unity.txt",
         *core.REVIEW_ROLE_FILES.values()]
for fname in texts:
    text = read(fname)
    check(f"{fname}: no long dashes and no smiley glyph", "—" not in text and "\U0001F642" not in text)
check("old one-file review prompts are gone", not (ROOT / "review_prompt.txt").exists()
      and not (ROOT / "review_prompt_1c.txt").exists())
common, illus, onec = read(core.REVIEW_COMMON), read("review_illustrator.txt"), read("review_1c.txt")
check("common rules: the task comes from the message, honest choice in any role",
      "по смыслу текущего сообщения" in common and "Честный выбор обязателен в любой роли" in common
      and "Оцени мою работу" in common and "Как лучше?" in common)
check("common rules: no invented changes and no mandatory flaws",
      "Изменения называй, только если видишь два снимка" in common and "Если править нечего, так и скажи" in common
      and "пара мелочей" not in common)
check("common rules: blue dashed guides, no yellow", "#3b82f6" in common and 'stroke-dasharray="10 6"' in common
      and "#ffb020" not in common and "жёлт" not in common)
check("illustrator: two vanishing points of a table at an angle are right", "две точки схода это правильно" in illus
      and "поднятая бровь может быть эмоцией" in illus)
check("1C: important warning first in any role, observation not verdict", "первым пунктом" in onec
      and "и фанат" in onec and "не что документ не проведётся" in onec and "с первого раза" not in onec)
unity = read("review_unity.txt")
check("unity: an error first in any role, the editor itself is not a flaw, grey cubes are a stage", "первым пунктом" in unity and "и фанат" in unity and "дефектами их не считай" in unity and "серые кубы" in unity)
for mode, fname in core.REVIEW_ROLE_FILES.items():
    role = read(fname)
    check(f"{mode}: always part, full evaluation, «как лучше?»", role.startswith("Роль: ") and "\nВсегда\n" in role
          and "\nПолная оценка\n" in role and "«Как лучше?»" in role and "жёлт" not in role)
strict, loving, fan = read(core.REVIEW_ROLE_FILES["strict"]), read(core.REVIEW_ROLE_FILES["loving"]), read(core.REVIEW_ROLE_FILES["fan"])
check("strict no longer calls two vanishing points an error", "точки схода" not in strict
      and "Если существенных правок нет" in strict)
check("loving keeps the tender words Diana asked for", "солнышко" in loving and "зайка" in loving)
check("fan chooses honestly and keeps the fan play", "выбери фаворита честно" in fan and "хочу это на стикер" in fan
      and "когда продолжение?!" in fan)
check("review block joins common rules, subject and role", core.review_block("А", "Б", "В") == "А\n\nБ\n\nВ")
check("no role gives no block", core.review_block("А", "Б", "") == "" and core.review_block("А", "", " ") == "")
check("review mode check", core.review_mode(" FAN ") == "fan" and core.review_mode("evil") is None)
check("sections split", core.split_sections("начало\n[a]\nпервый\n[b]\nвторой") == ("начало", {"a": "первый", "b": "второй"}))
for fname in ("friend_prompt.txt", "friend_prompt_1c.txt", "friend_prompt_unity.txt"):
    check(f"{fname}: explains the time line, says nothing about the smiley", "Время от программы" in read(fname)
          and "🙂" not in read(fname))
check("warm mode keeps the ear remark but only with visible progress", "целое ухо" in read("friend_prompt.txt")
      and "Про скорость говори, только если на прошлом и новом снимке видно" in read("friend_prompt.txt"))
check("1C warm mode does not guess the pace", "вторая ведомость" not in read("friend_prompt_1c.txt")
      and "По паузе между вопросами не делай выводов" in read("friend_prompt_1c.txt"))

# ---------------- род, длина устной части, снимок последней оценки
G = core.gender_of
check("gender: explicit choice wins", G({"voice_gender": "female", "tts_engine": "fish"}) == "female"
      and G({"voice_gender": "none", "tts_speaker": "aidar"}) == "none")
check("gender: auto from the Silero speaker", G({"tts_speaker": "baya"}) == "female" and G({"tts_speaker": "aidar"}) == "male")
check("gender: auto for Fish Audio or RVC is none", G({"tts_engine": "fish"}) == "none"
      and G({"tts_speaker": "aidar", "rvc_model": "ivan.pth"}) == "none")
check("gender: auto with voice off or missing is none", G({"tts_speaker": "aidar", "voice_enabled": False}) == "none"
      and G({"tts_speaker": "aidar"}, voice_ready=False) == "none")
gtext = read(core.GENDER_PROMPT)
male, female, neutral = (core.gender_block(gtext, g) for g in ("male", "female", "none"))
check("gender block: only one variant", "«я заметил»" in male and "я заметила" not in male
      and "«я заметила»" in female and "«я заметил»" not in female and "без указания рода" in neutral
      and all(b.startswith("О себе") and "«ты выбрала»" in b for b in (male, female, neutral)))
check("gender block: unknown value is without gender", core.gender_block(gtext, "weird") == neutral)
check("speak length by default", core.speak_length().startswith("В блоке speak от одной до четырёх коротких фраз")
      and "главное" in core.speak_length())
check("speak length of a role", "от трёх до шести" in core.speak_length("fan") and "не больше четырёх" in core.speak_length("fan")
      and "от двух до четырёх" in core.speak_length("strict"))
vb = core.voice_block(read("voice_prompt.txt"), "loving")
check("voice block: one length line, the role's", "{speak_length}" not in vb and vb.count("В блоке speak") == 1
      and "от трёх до пяти" in vb and "от одной до четырёх" not in vb)
check("voice block of 1C too", "{speak_length}" not in core.voice_block(read("voice_prompt_1c.txt")))
dl = core.speak_length(detail=True)
check("«подробно»: longer, every step in order, details left for the text", "от четырёх до девяти" in dl
      and "все шаги по порядку" in dl and "главное" not in dl)
check("«подробно» for a role: its own longer range", "от пяти до девяти" in core.speak_length("fan", True)
      and "не больше шести" in core.speak_length("fan", True) and "от четырёх до семи" in core.speak_length("strict", True))
vbd = core.voice_block(read("voice_prompt.txt"), None, detail=True)
check("voice block «подробно»: one length line, no «главное прямо сейчас»", vbd.count("В блоке speak") == 1
      and "от четырёх до девяти" in vbd and "прямо сейчас" not in vbd)
check("voice block without the mark adds the «подробно» line too", "все шаги по порядку" in core.voice_block("Голос", None, True))
check("voice modes", core.VOICE_REPLIES == ("short", "detail", "full", "off"))
for fname in ("prompt.txt", "prompt_photoshop.txt", "prompt_1c.txt", "prompt_free.txt", "prompt_unity.txt"):
    check(f"{fname}: marks of one point go into <g data-n>, every mark is described", '<g data-n="1" data-what="…">' in read(fname)
          and read(fname).count("data-what=") >= 3 and "пустое место" in read(fname))
check("evaluation marks are grouped by their number too", "data-n" in read(core.REVIEW_COMMON))
for fname in ("voice_prompt.txt", "voice_prompt_1c.txt", "voice_prompt_unity.txt"):
    check(f"{fname}: numbered marks are named «первое…», «второе…»", "«первое…», «второе…»" in read(fname))
check("1C voice may name employees now", "Не называй вслух" not in read("voice_prompt_1c.txt"))
check("marks animation setting: live, calm, off", core.DEFAULTS["marks_animation"] == "live"
      and core.marks_animation("calm") == "calm" and core.marks_animation("x") == "live"
      and core.marks_animation(False) == "off")
check("voice block without the mark adds the role line", core.voice_block("Голос", "fan").startswith("Голос\n- В блоке speak")
      and "при полной оценке" in core.voice_block("Голос", "fan")
      and core.voice_block("Голос") == "Голос" and core.voice_block("") == "")
recs = {i: core.ImageRec(i, f"tmp/{i}.png", "QUJD", "image/png", 10, 10, "окно") for i in "xyz"}
rated = [core.Turn("user", "Оцени мою работу. Особенно посмотри: уши", [recs["x"]], 1, review="fan"),
         core.Turn("assistant", "ок", [], 2),
         core.Turn("user", "Где заливка?", [recs["y"]], 3, review="fan"), core.Turn("assistant", "тут", [], 4),
         core.Turn("user", "А тут?", [recs["z"]], 5, review="fan"), core.Turn("assistant", "да", [], 6),
         core.Turn("user", "А почему второе?", [], 7, review="fan")]
check("rate request recognised", core.is_rate_request(rated[0]) and not core.is_rate_request(rated[2])
      and not core.is_rate_request(core.Turn("user", "Оцени мою работу.")))
check("snapshot of the last evaluation is pinned", core.pinned_images(rated) == {"x"})
check("the last question itself is not pinned", core.pinned_images(rated[:1]) == set())
first_images = lambda mm: sum(p.get("type") == "image_url" for p in mm[0]["content"])  # noqa: E731
check("pinned old snapshot goes to the model", first_images(core.build_messages(rated, "openai", 2, {"x"})) == 1)
check("without a pin the old snapshot is only a caption", first_images(core.build_messages(rated, "openai", 2)) == 0
      and "больше не прикреплена" in json.dumps(core.build_messages(rated, "openai", 2)[0], ensure_ascii=False))
D = core.duration_ru
cases = {30: "меньше минуты", 60: "1 минута", 180: "3 минуты", 600: "10 минут", 660: "11 минут", 1260: "21 минута",
         1320: "22 минуты", 3600: "1 час", 3900: "1 час 5 минут", 7320: "2 часа 2 минуты", 5 * 3600: "5 часов",
         90000: "1 день", 3 * 86400: "3 дня", 5 * 86400: "5 дней"}
bad = {k: D(k) for k, v in cases.items() if D(k) != v}
check("durations in Russian", not bad, str(bad))
check("time note: first question", "первый вопрос" in core.time_note(None, 1_700_000_000))
note = core.time_note(1_700_000_000, 1_700_000_600)
check("time note: pause", note.startswith("[Время от программы: пауза с её прошлого вопроса 10 минут, сейчас ") and note.endswith("]"), note)
t1 = core.Turn("user", "раз", at=1_700_000_000)
t2 = core.Turn("assistant", "ответ", at=1_700_000_100)
t3 = core.Turn("user", "два", at=1_700_000_700, review="fan")
noted = core.with_time_note([t1, t2, t3])
check("time note goes before the last question only", noted[2].text.startswith("[Время от программы: пауза с её прошлого вопроса 11 минут")
      and noted[2].text.endswith("\nдва") and noted[0].text == "раз", noted[2].text)
check("time note keeps the stored turns untouched", t3.text == "два" and noted[2].review == "fan" and noted[2] is not t3)
check("time note without questions", core.with_time_note([]) == [])
c3 = core.Conversation()
c3.add(core.Turn("user", "раз"))
check("turn gets its time", abs(c3.snapshot()[0].at - __import__("time").time()) < 5)
m2 = core.merge_runs([core.Turn("user", "раз", review="fan"), core.Turn("user", "два")])
check("merge keeps the review mode", len(m2) == 1 and m2[0].review == "fan")

# картинки в памяти: только последние, остальные остаются файлами
import copy  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

pics = Path(tempfile.mkdtemp())
store = core.ImageStore(pics)
made = [store.add(core.Image.new("RGB", (40 + i, 30), (i * 9, 80, 120)), f"окно {i}") for i in range(12)]
texts = [core.base64.b64encode((pics / Path(r.url).name).read_bytes()).decode() for r in made]
held = [i for i, r in enumerate(made) if "b64" in r.__dict__]
check("only the latest pictures stay in memory", held == list(range(4, 12)), held)
check("the older ones are read from their files when needed", [r.b64 for r in made] == texts and [i for i, r in enumerate(made) if "b64" in r.__dict__] == held and store.get(made[0].id) is made[0])
check("and go to the model as before", all(texts[0] in str(core.build_messages([core.Turn("user", "что тут?", [made[0]])], f, 2)) for f in ("openai", "anthropic")))
check("a copy of such a picture works too", copy.copy(made[0]).b64 == texts[0])
lost = core.ImageRec("abc123", "tmp/abc123.png", "QUJD", "image/png", 1, 1, "без файла")
store.put(lost)
[store.put(core.ImageRec(f"d{i}", f"tmp/d{i}.png", "QUJD", "image/png", 1, 1, "x")) for i in range(9)]
check("a picture without a file is never let go", lost.b64 == "QUJD" and "b64" in lost.__dict__)
try:
    made[0].nothing
    check("other missing fields are still errors", False)
except AttributeError:
    check("other missing fields are still errors", True)
shutil.rmtree(pics)

print("\nfails:", fails)
sys.exit(1 if fails else 0)
