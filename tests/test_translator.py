"""Переводчик: настоящие translator.py и tutor.Api, поддельный провайдер на локальном сервере (painter_server.py).

Какие модели рисуют и на каком ключе они найдутся; размеры листов, поля и обратная обрезка; запросы как у OpenAI, OpenRouter и
Gemini, отказы и упрощение запроса, перегрузка, остановка; большая страница по частям; правка с пожеланиями; ответы словами;
история, удаление, настройки, цена; показ поверх окна, сохранение в файл."""
import base64
import io
import json
import logging
import os
import random
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_translator_test"
shutil.rmtree(TMP, ignore_errors=True)
APP = TMP / "app"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", "tests", "models", "config.json", "state.json",
                                                         "swipe", "*.log", "history", "journals"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(APP))
from painter_server import BLUE, RED, Provider, page, png, redraw, refuse  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


pr, plain, other = Provider(), Provider(), Provider()
plain.models = ["claude-sonnet-5-6", "gpt-5-mini"]  # на этом ключе картинок не рисуют
other.models = ["gpt-image-2.5-flare", "claude-haiku-5-5"]
(APP / "config.json").write_text(json.dumps({"translator_reply": "picture", "update_check": False, "voice_enabled": False, "active_profile": "talk", "connection_profiles": [
    {"id": "talk", "name": "Для разговора", "api_format": "openai", "base_url": plain.url, "api_key": "key-talk", "active_model": "m",
     "models": [{"id": "m", "model": "claude-sonnet-5-6"}]},
    {"id": "old", "name": "", "api_format": "openai", "base_url": other.url, "api_key": "key-old", "models": []},
    {"id": "draw", "name": "Для картинок", "api_format": "anthropic", "base_url": pr.url[:-3], "api_key": "key-draw", "models": []}]}), "utf-8")
import connections  # noqa: E402
import core  # noqa: E402
import translator as T  # noqa: E402
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
T.PAUSE = .05
near = lambda a, b, d=40: all(abs(x - y) <= d for x, y in zip(a, b))
SECTIONS = T.worded(core.split_sections((APP / "translator_prompt.txt").read_text("utf-8"))[1], "ru")
WHO = {"id": "draw", "name": "x", "base_url": pr.url, "api_key": "key-draw", "model": "gpt-image-2.6-sunburst", "quality": "high"}


def fresh():
    T._READY.clear()
    for p in (pr, plain, other):
        p.reset()


def error_of(fn):
    try:
        fn()
        return None
    except Exception as e:
        return e


# ------------------------------------------------------------------ кто умеет рисовать
order = ["gpt-image-2.6-sunburst", "gpt-image-2.6", "gpt-image-2.6-flare", "openai/gpt-image-2.5-sunburst", "gpt-image-2", "gemini-3-pro-image", "gemini-nano-banana-3",
         "google/gemini-3.1-flash-image", "seedream-5-0-lite"]
mixed = order[:]
random.Random(4).shuffle(mixed)
check("painters: precise GPT Image first, then faster ones, then Gemini, then the rest", sorted(mixed, key=T.painter_rank) == order, str(sorted(mixed, key=T.painter_rank)))
check("talkers, embeddings and generators that cannot edit are not painters", all(T.painter_rank(m) is None for m in (
    "claude-sonnet-5-6", "gpt-5", "gemini-4-neon", "gemini-embedding-2", "dall-e-3", "imagen-4", "gpt-image-moderation", "text-embedding-image", "")))
check("the provider itself may say that a model draws", T.painter_rank("paint-9") is None and T.painter_rank("paint-9", ["image-generation"]) is not None)
check("address of any connection turns into the right one", [T.api_url(b, "/images/edits") for b in (
    "https://a.b/v1", "https://a.b", "https://a.b/v1/", "https://a.b/v1/messages", "https://a.b/v1/chat/completions")] == ["https://a.b/v1/images/edits"] * 5)
check("models of a key: only painters, best first", T.models({"base_url": pr.url, "api_key": "k"}) == ["gpt-image-2.6-sunburst", "gpt-image-2"])
for code, text in ((401, "не подошёл"), (500, "ошибка 500"), (302, "ошибка 302")):
    pr.rules[:] = [lambda ask, code=code: (code, {})]
    e = error_of(lambda: T.models({"base_url": pr.url, "api_key": "k"}))
    check(f"models: {code} explained", isinstance(e, ValueError) and text in str(e), str(e))
check("a redirect does not carry the key elsewhere", not any(a["path"] == "/elsewhere" for a in pr.seen))
pr.rules[:] = [lambda ask: (200, b"<html>hello</html>", "text/html")]
check("models: a web page instead of a list explained", "непонятный" in str(error_of(lambda: T.models({"base_url": pr.url, "api_key": "k"}))))
check("models: no server explained", "подключиться" in str(error_of(lambda: T.models({"base_url": "http://127.0.0.1:9/v1", "api_key": "k"}))))
check("models: a key with a space is not sent", "пробел" in str(error_of(lambda: T.models({"base_url": pr.url, "api_key": "a b"}))))
fresh()
cfg = core.load_config(APP / "config.json")
found = T.search(cfg)
check("search: the key with the best painter is found among all saved ones", found == {"connection": "draw", "model": "gpt-image-2.6-sunburst"}, str(found))
check("search: every key goes only to its own address and nothing is drawn", [p.seen[0]["key"] for p in (plain, other, pr)] == ["Bearer key-talk", "Bearer key-old", "Bearer key-draw"]
      and all(len(p.seen) == 1 and p.seen[0].get("get") for p in (plain, other, pr)))
check("search: the key is chosen, only its model is missing", T.search(cfg | {"translator_connection": "old"}) == {"connection": "old", "model": "gpt-image-2.5-flare"})
check("search: nobody draws", T.search(cfg | {"translator_connection": "talk"}) is None and T.search(core.DEFAULTS) is None)
check("painter: chosen connection and model", T.painter(cfg) is None and T.painter(cfg | {"translator_connection": "draw", "translator_model": "m1"})["api_key"] == "key-draw"
      and T.painter(cfg | {"translator_connection": "gone", "translator_model": "m1"}) is None)
own = {"translator_connection": "own", "translator_base_url": "https://my.example/v1", "translator_api_key": "sk-1", "translator_model": "m2", "translator_quality": "strange"}
check("painter: own key", T.painter(cfg | own) == {"id": "own", "name": "my.example", "base_url": "https://my.example/v1", "api_key": "sk-1", "model": "m2", "quality": "high"})

# ------------------------------------------------------------------ чем отвечать
K = T.reply_kind
check("a new picture is answered the way it is chosen", K("", True, False, "picture") == "picture" and K("что тут?", True, "fast", "picture") == "picture" and K("", True, "picture", "text") == "text"
      and K("", True, "", "fast") == "fast")
check("a wish redoes the last picture the way it was made", K("кнопку Save назови «Сохранить»", False, "picture", "fast") == "picture" and K("сделай на ты", False, "fast", "picture") == "fast"
      and K("Имена не переводи", False, "picture", "picture") == "picture" and K("вместо «Готово» напиши «Сделано»", False, "fast", "fast") == "fast")
check("a request to translate something else is a conversation, not a wish", all(K(q, False, "picture", "picture") == "text" for q in (
    "переведи на английский", "Переведи: завтра будет дождь, возьми зонт", "как сказать по-немецки «с лёгким паром»", "расскажи про слово churn", "спасибо, ты чудо", "а теперь на японский")))
check("a question, a pasted text and talk without pictures are answered with words", K("что значит churn?", False, "picture", "picture") == "text"
      and K("The quick brown fox jumps over the lazy dog", False, "picture", "picture") == "text" and K("переведи по-другому", False, "", "picture") == "text"
      and K("слово " * 80, False, "picture", "picture") == "text" and K("заголовок короче", False, "picture", "text") == "text")
check("foreign text", T.foreign("これは日本語のテキストで、翻訳が必要です") and T.foreign("Hello there, general") and not T.foreign("Hello") and not T.foreign("Кнопку Subscribe переведи иначе"))

# ------------------------------------------------------------------ листы
rnd, bad = random.Random(7), []
for _ in range(3000):
    w, h = round(2 ** rnd.uniform(4, 12)), round(2 ** rnd.uniform(4, 12))
    W, H = T.free_size(w, h)
    if W % 16 or H % 16 or max(W, H) > 3840 or max(W, H) > 3 * min(W, H) or not 655_360 <= W * H <= 8_294_400:
        bad.append((w, h, W, H))
check("any picture gets a size GPT Image accepts", not bad, str(bad[:4]))
check("a usual window is drawn at its real size, a tiny piece bigger", T.free_size(1920, 1040) == (1920, 1040) and T.free_size(300, 200) == (1232, 816), str(T.free_size(300, 200)))
bad = []
for w, h, form in ((1920, 1040, (1536, 1024)), (500, 1300, (1024, 1536)), (900, 890, (1, 1)), (3000, 700, (21, 9)), (90, 60, (3, 2)), (640, 480, (4, 3)), (4000, 300, T.free_size(4000, 300))):
    src = Image.new("RGB", (w, h), "#eee")
    d = ImageDraw.Draw(src)
    d.rectangle((0, 0, w // 5, h // 5), fill=RED)
    d.rectangle((w - w // 5, h - h // 5, w, h), fill=BLUE)
    pg, box = T.sheet(src, form)
    out, fits = T.cut_out(pg.resize((round(pg.width * .7), round(pg.height * .7))), form, box)
    ok = (abs(pg.width / pg.height * form[1] / form[0] - 1) < .02 and max(pg.size) <= 3840 and fits and abs(out.width / out.height * h / w - 1) < .02
          and near(out.getpixel((out.width // 12, out.height // 12)), RED) and near(out.getpixel((out.width - out.width // 12, out.height - out.height // 12)), BLUE))
    if not ok:
        bad.append((w, h, form, pg.size, out.size, fits))
check("margins are added to fit the form and cut off afterwards", not bad, str(bad))
check("margins repeat the edge colour", T.sheet(Image.new("RGB", (900, 300), (12, 40, 60)), (1, 1))[0].getpixel((5, 5)) == (12, 40, 60))
check("a picture of another form is left whole", T.cut_out(Image.new("RGB", (1000, 1000)), (1536, 1024), (0, .1, 1, .9)) [1] is False)
big = Image.effect_noise((1800, 1200), 90).convert("RGB")
data, kind = T.pack(big, 2_000_000)
check("a heavy picture becomes JPEG with sharp letters, a light one stays PNG", kind == "image/jpeg" and len(data) <= 2_600_000 and T.pack(page(), 2_000_000)[1] == "image/png")

# ------------------------------------------------------------------ запрос как у OpenAI
fresh()
img = page()
d = T.draw(WHO, [img], "переведи")
a = pr.drawings()[0]
check("OpenAI: one file, model, size, quality, the key", a["path"] == "/v1/images/edits" and a["key"] == "Bearer key-draw" and a["names"] == [("image", "1.png", "image/png")]
      and a["fields"] == {"model": "gpt-image-2.6-sunburst", "prompt": "переведи", "size": "1280x800", "quality": "high"}, str((a["path"], a["names"], a["fields"])))
check("OpenAI: the same picture comes back translated", d.fits and d.image.size == (1280, 800) and near(d.image.getpixel((200, 110)), RED) and near(d.image.getpixel((900, 350)), (240, 180, 90))
      and d.usage["in"] == 1500 and d.usage["out"] == 4000, str(d.usage))
T.draw(WHO | {"quality": "auto"}, [img, img], "x")
a = pr.drawings()[1]
check("OpenAI: several files go as a list, automatic quality is not mentioned", [n[0] for n in a["names"]] == ["image[]", "image[]"] and "quality" not in a["fields"])
fresh()
pr.rules = [refuse(400, "size 1280x800 is not supported", when=lambda ask: ask["fields"].get("size") not in ("1536x1024", None))]
d = T.draw(WHO, [img], "x")
check("a provider with three sizes: asked again with a standard one, margins are gone", [x["fields"].get("size") for x in pr.drawings()] == ["1280x800", "1536x1024"]
      and d.fits and abs(d.image.width / d.image.height - 1.6) < .02 and near(d.image.getpixel((d.image.width * 200 // 1280, d.image.height * 110 // 800)), RED), str(d.image.size))
T.draw(WHO, [img], "x")
check("next time the working way comes first", [x["fields"].get("size") for x in pr.drawings()][2:] == ["1536x1024"])
fresh()
pr.draw = own_way = lambda im, size=None: redraw(im, size if size in T.STANDARD else (1024, 1024))
d = T.draw(WHO, [img], "x")
check("a provider that silently draws its own size: asked once more with a standard one", [x["fields"].get("size") for x in pr.drawings()] == ["1280x800", "1536x1024"]
      and d.fits and d.count == 2 and d.usage["out"] == 8000 and near(d.image.getpixel((d.image.width * 200 // 1280, d.image.height * 110 // 800)), RED), str((d.image.size, d.count, d.usage)))
check("and only once", T.draw(WHO, [img], "x").count == 1 and [x["fields"].get("size") for x in pr.drawings()][2:] == ["1536x1024"])
fresh()
pr.draw, pr.rules = own_way, [refuse(429, "You exceeded your current quota", when=lambda ask: ask["fields"].get("size") == "1536x1024")]
d = T.draw(WHO, [img], "x")
check("the second try failed: the first picture is not lost", not d.fits and d.count == 1 and d.image.size == (1024, 1024) and len(pr.drawings()) == 2)
fresh()
square = base64.b64encode(png(redraw(img, (1024, 1024)))).decode()
pr.rules = [lambda ask: (200, {"data": [{"b64_json": square}]})]
got = T.translate(WHO, [T.Page(img)], SECTIONS, [])[0]
check("always square and without counters: shown as it is, both drawings are counted", not got.fits and got.count == 2 and got.image.size == (1024, 1024) and got.usage == {"in": 0, "out": 0, "cached": 0}, str(got))
fresh()
pr.rules = [refuse(400, "unknown parameter", when=lambda ask: "quality" in ask["fields"] or "size" in ask["fields"])]
check("a provider that knows no settings at all", T.draw(WHO, [img], "x").fits and list(pr.drawings()[-1]["fields"]) == ["model", "prompt"] and len(pr.drawings()) == 4)
fresh()
pr.rules = [refuse(404, "Invalid URL", when=lambda ask: ask["path"].endswith("/images/edits"))]
d = T.draw(WHO, [img], "x")
check("no such address: the same model is asked through the chat", [x["path"] for x in pr.drawings()] == ["/v1/images/edits", "/v1/chat/completions"] and near(d.image.getpixel((d.image.width // 6, d.image.height // 7)), RED))
fresh()
pr.rules = [refuse(500, "not implemented (request id: 1)", code="convert_request_failed", when=lambda ask: ask["path"].endswith("/images/edits"))]
check("a go-between that cannot edit pictures: the chat again, without waiting", T.draw(WHO, [img], "x").fits and [x["path"] for x in pr.drawings()] == ["/v1/images/edits", "/v1/chat/completions"])
fresh()
pr.rules = [refuse(400, "Invalid image file")]
e = error_of(lambda: T.draw(WHO, [img], "x"))
check("refused in every way: the reason is told", isinstance(e, T.DrawError) and "Invalid image file" in str(e) and e.fix == "setup", str(e))

# ------------------------------------------------------------------ Gemini через чат и OpenRouter
fresh()
G = WHO | {"model": "gemini-3-pro-image"}
wide = page((1920, 1040), ((100, 90, 420, 130),))
d = T.draw(G, [wide], "переведи")
f = pr.drawings()[0]["fields"]
check("Gemini: a chat message with the picture, its form and size", f["extra_body"] == {"google": {"image_config": {"aspect_ratio": "16:9", "image_size": "2K"}}} and f["stream"] is False
      and f["modalities"] == ["text", "image"] and f["messages"][0]["content"][0]["text"] == "переведи" and abs(pr.last.width / pr.last.height - 16 / 9) < .01, str(f)[:200])
check("Gemini: margins are cut off", d.fits and abs(d.image.width / d.image.height - 1920 / 1040) < .02 and near(d.image.getpixel((d.image.width * 200 // 1920, d.image.height * 110 // 1040)), RED))
fresh()
pr.rules = [refuse(400, "Unknown name extra_body", when=lambda ask: "modalities" in ask["fields"])]
check("Gemini: settings refused, asked plainly", T.draw(G, [wide], "x").fits and len(pr.drawings()) == 3 and "extra_body" not in pr.drawings()[-1]["fields"])
real_or, connections.OPENROUTER_URL = connections.OPENROUTER_URL, pr.url.replace("/v1", "/api/v1")
fresh()
R = WHO | {"base_url": connections.OPENROUTER_URL, "model": "openai/gpt-image-2"}
check("OpenRouter: only painters that see pictures", T.models(R) == ["openai/gpt-image-2", "google/gemini-3-pro-image"])
d = T.draw(R, [img], "x")
f = pr.drawings()[0]
check("OpenRouter: its own address and fields", f["path"] == "/api/v1/images" and f["fields"]["size"] == "1280x800" and f["fields"]["quality"] == "high" and len(f["images"]) == 1 and d.fits)
T.draw(R | {"model": "google/gemini-3-pro-image"}, [img], "x")
f = pr.drawings()[1]["fields"]
check("OpenRouter: other models get a form and a tier", f["aspect_ratio"] == "3:2" and f["resolution"] == "2K" and "size" not in f, str({k: v for k, v in f.items() if k != "input_references"}))
check("cutting into parts is only for painters that draw small", T.rough(WHO) and not T.rough(R) and not T.rough(G) and not T.rough(WHO | {"base_url": "https://api.openai.com/v1"}))
connections.OPENROUTER_URL = real_or

# ------------------------------------------------------------------ в каком виде приходит картинка
b64 = base64.b64encode(png(redraw(img))).decode()
said = lambda **m: (200, {"choices": [{"message": m}]})
sse = "".join("data: " + json.dumps(x) + "\n\n" for x in ({"type": "image_edit.partial_image", "b64_json": "AAAA"}, {"type": "image_edit.completed", "b64_json": b64, "usage": {"input_tokens": 5, "output_tokens": 6}})) + "data: [DONE]\n\n"
chunks = "".join("data: " + json.dumps({"choices": [{"delta": {"content": x}}]}) + "\n\n" for x in ("Готово: ![x](data:image/png;base64,", b64[:3000], b64[3000:], ")")) + "data: [DONE]\n\n"
forms = {"a link to the file": (200, {"data": [{"url": pr.url.replace("/v1", "/files/1.png")}]}),
         "message.images": said(content="", images=[{"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}}]),
         "a list of parts": said(content=[{"type": "text", "text": "вот"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}}]),
         "a bare link in the text": said(content="Готово " + pr.url.replace("/v1", "/files/2.png?x=1")),
         "a stream of image events": (200, sse.encode(), "text/event-stream"), "a stream of chat pieces": (200, chunks.encode(), "text/event-stream"),
         "a draft and then the picture": said(content=f"![a](data:image/png;base64,{base64.b64encode(png(img)).decode()}) ![b](data:image/png;base64,{b64})")}
for name, answer in forms.items():
    fresh()
    pr.rules = [lambda ask, answer=answer: None if ask.get("get") else answer]
    got = error_of(lambda: None) or T.draw(WHO, [img], "x")
    check(f"the picture is found: {name}", near(got.image.getpixel((200, 110)), RED), str(got.image.getpixel((200, 110))))

# ------------------------------------------------------------------ отказы, перегрузка, остановка
for name, rule, words_, fix, asked in (
        ("moderation", refuse(400, "Your request was rejected by the safety system", code="moderation_blocked"), "отказалась", "text", 1),
        ("no such model on the key", refuse(503, "No available channel for model gpt-image-2 under group default"), "нет модели", "setup", 1),
        ("no money", refuse(429, "You exceeded your current quota"), "закончились деньги", "setup", 1),
        ("wrong key", refuse(401, "invalid token"), "Ключ не подошёл", "setup", 1),
        ("the provider gave up waiting", refuse(504, "gateway timeout"), "не дождался", "setup", 1),
        ("too big for the provider", lambda ask: (413, b"<html>413 Request Entity Too Large</html>", "text/html"), "слишком большая", "text", 2),
        ("overloaded for long", refuse(503, "upstream busy"), "перегружена", "text", 3),
        ("an error inside a good answer", lambda ask: (200, {"error": {"message": "что-то сломалось"}}), "что-то сломалось", "setup", 1),
        ("words instead of a picture", lambda ask: said(content="Не могу этого сделать"), "Не могу этого сделать", "text", 1),
        ("an empty answer", lambda ask: (200, {"data": []}), "не прислала картинку", "setup", 1),
        ("a broken picture", lambda ask: (200, {"data": [{"b64_json": "AAAA"}]}), "испорченной", "", 1),
        ("a dead link", lambda ask: None if ask.get("get") else (200, {"data": [{"url": pr.url + "/nothing"}]}), "скачать", "", 2)):
    fresh()
    pr.rules = [rule]
    e = error_of(lambda: T.draw(WHO, [img], "x"))
    check(f"explained: {name}", isinstance(e, T.DrawError) and words_ in str(e) and e.fix == fix and len(pr.seen) == asked, f"{e} fix={getattr(e, 'fix', None)} asked={len(pr.seen)}")
noted = []
keeper = logging.Handler()
keeper.emit = lambda rec: noted.append(rec.getMessage())
logging.getLogger("tutor").addHandler(keeper)
fresh()
pr.rules = [refuse(418, "teapot key-draw " + "A" * 5000)]
error_of(lambda: T.draw(WHO, [img], "x"))
fresh()
pr.rules = [lambda ask: (200, {"strange": "answer", "blob": "B" * 9000})]
error_of(lambda: T.draw(WHO, [img], "x"))
fresh()
T.draw(WHO, [img], "x")
logging.getLogger("tutor").removeHandler(keeper)
said_log = "\n".join(noted)
check("the log tells what the provider answered, without the key and pictures", "answered 418" in said_log and "teapot" in said_log and '"strange": "answer"' in said_log and "fits=True in" in said_log
      and "key-draw" not in said_log and "AAAA" not in said_log and "BBBB" not in said_log and len(said_log) < 3000, said_log[:900])
fresh()
pr.rules = [refuse(529, "overloaded", times=2)]
tries = []
check("overloaded for a moment: tried again by itself", T.draw(WHO, [img], "x", on_retry=lambda i, n: tries.append((i, n))).fits and tries == [(1, 2), (2, 2)], str(tries))
fresh()
pr.rules = [refuse(413, "Request Entity Too Large", times=1)]
d = T.draw(WHO, [img, big.filter(ImageFilter.GaussianBlur(1))], "x")
sent = [(a["weight"], a["fields"], a["images"][0].size) for a in pr.drawings()]
check("too big a file: the same is sent once more, but lighter", d.fits and len(sent) == 2 and sent[1][0] < sent[0][0] * .6 and sent[1][1:] == sent[0][1:], str([s[0] for s in sent]))
fresh()
e = error_of(lambda: T.draw(WHO | {"base_url": "http://127.0.0.1:9/v1"}, [img], "x"))
check("no connection explained", isinstance(e, T.DrawError) and "127.0.0.1" in str(e), str(e))
fresh()
pr.delay, t0 = 3, time.time()
e = error_of(lambda: T.translate(WHO, [T.Page(img) for _ in range(6)], SECTIONS, [], should_stop=lambda: time.time() - t0 > .4))
check("stop works at once, and the queue is not sent", isinstance(e, T.Stopped) and time.time() - t0 < 1.5 and len(pr.drawings()) <= 3, f"{e!r} {time.time() - t0:.1f} {len(pr.drawings())}")
time.sleep(.1)
fresh()

# ------------------------------------------------------------------ большая страница по частям
def text_page(size, columns, dark=False):
    """Колонки из строк, похожих на буквы. columns: (слева, справа) каждой."""
    im = Image.new("RGB", size, "#15171d" if dark else "#ffffff")
    d, r = ImageDraw.Draw(im), random.Random(2)
    d.line((0, 60, size[0], 60), fill="#8a8f99")  # черта во всю ширину: резать через неё можно
    for l, rr in columns:
        y = 90
        while y < size[1] - 60:
            for line in range(r.randint(2, 5)):
                x = l
                while x < rr - 60:
                    w = r.randint(20, 60)
                    for k in range(x, x + w, 5):
                        d.line((k, y, k + 2, y + 12), fill="#dde" if dark else "#223", width=2)
                    x += w + 6
                y += 22
                if y > size[1] - 60:
                    break
            y += 26
    return im


pg = text_page((2560, 1400), ((200, 560), (680, 1880), (2000, 2360)))
boxes = T.parts(pg)
crossed = []
for l, t, r_, b in boxes:  # вдоль края части не должно быть букв
    for edge in ((l, t, l + 3, b), (r_ - 3, t, r_, b), (l, t, r_, t + 3), (l, b - 3, r_, b)):
        if edge[2] <= pg.width and edge[3] <= pg.height and ImageStat.Stat(pg.crop(edge).convert("L")).stddev[0] > 12:
            crossed.append(edge)
check("three columns: cut between them, letters are not crossed", 3 <= len(boxes) <= 6 and not crossed, f"{boxes} {crossed}")
check("parts do not overlap and are drawn almost at full size", sum((b[2] - b[0]) * (b[3] - b[1]) for b in boxes) <= pg.width * pg.height
      and min(T.scale_of(b[2] - b[0], b[3] - b[1]) for b in boxes) >= T.PART_SCALE)
check("a dark page is cut the same way", len(T.parts(text_page((2560, 1400), ((200, 560), (680, 1880), (2000, 2360)), True))) == len(boxes))
check("nothing to cut: a small page, one wide column, an empty screen, noise", T.parts(text_page((1280, 800), ((60, 1200),))) == [] and T.parts(text_page((1920, 1040), ((60, 1860),))) == []
      and T.parts(Image.new("RGB", (2560, 1400), "#fff")) == [] and T.parts(Image.effect_noise((2560, 1400), 90).convert("RGB")) == [])
check("an empty column is not sent to be drawn", len(T.parts(text_page((2560, 1400), ((680, 1880),)))) == 2, str(T.parts(text_page((2560, 1400), ((680, 1880),)))))

old = page()
new = redraw(old)
tint = Image.merge("RGB", [c.point(lambda v, k=k: max(0, min(255, v + k))) for c, k in zip(new.split(), (-5, 3, -4))])
joined = T.patch(old, tint)
diff = ImageChops.difference(old, joined).convert("L")
check("patch: only what changed is taken from the model, the shade of the background too", near(joined.getpixel((200, 110)), RED, 8) and diff.crop((0, 300, 500, 540)).getextrema() == (0, 0)
      and max(diff.crop((60, 140, 90, 190)).getextrema()) <= 2, str((joined.getpixel((200, 110)), diff.crop((60, 140, 90, 190)).getextrema())))
flip = ImageChops.invert(old)
check("patch: everything is redrawn, so it is taken whole", ImageChops.difference(T.patch(old, flip), flip).getbbox() is None)

tall = Image.new("RGB", (1100, 7600), "#fff")
for i in range(5):
    tall.paste(text_page((1100, 1520), ((60, 1040),)), (0, i * 1520))
boxes = boxes_tall = T.parts(tall)
check("a long page is cut into readable pieces", 5 <= len(boxes) <= 9 and min(T.scale_of(b[2] - b[0], b[3] - b[1]) for b in boxes) > .9, str(boxes))
long = T.keep(tall, "длинная", APP / "ui" / "tmp")
said_ = T.for_words([core.Turn("user", "Переведи", [long])], 2)[0].images
check("for words a long page goes in pieces, an ordinary one as it is", (long.w, long.h) == (1100, 7600) and len(said_) == len(boxes) and "часть 2 из" in said_[1].label and all(r.w > 1000 for r in said_)
      and [r.w for r in T.for_words([core.Turn("user", "x", [T.keep(page(), "обычная", APP / "ui" / "tmp")])], 2)[0].images] == [1280], str([(r.w, r.h) for r in said_]))

marks = ((120, 100, 400, 126), (800, 300, 1500, 330), (820, 900, 1700, 930), (2050, 700, 2300, 726))
two = pg.copy()
for m in marks:
    ImageDraw.Draw(two).rectangle((m[0] - 14, m[1] - 14, m[2] + 14, m[3] + 14), fill="#fff")
    ImageDraw.Draw(two).rectangle(m, fill=BLUE)
boxes, ready = T.parts(two), []
got = T.translate(WHO, [T.Page(two, None, boxes)], SECTIONS, [], on_ready=lambda n, total: ready.append((n, total)))[0]
check("by parts: every part is asked for, with the words about a part", len(pr.drawings()) == len(boxes) and all("Это часть большой страницы" in a["fields"]["prompt"] for a in pr.drawings()))
check("by parts: the page is put together at its real size", got.image.size == two.size and got.count == len(boxes) and got.missed == 0
      and all(near(got.image.getpixel(((m[0] + m[2]) // 2, (m[1] + m[3]) // 2)), RED, 12) for m in marks), str([got.image.getpixel(((m[0] + m[2]) // 2, (m[1] + m[3]) // 2)) for m in marks]))
check("by parts: progress and tokens add up", ready[-1] == (len(boxes), len(boxes)) and got.usage["out"] == 4000 * len(boxes))
fresh()
pr.rules = [refuse(400, "Your request was rejected by the safety system", times=1)]
got = T.translate(WHO, [T.Page(two, None, boxes)], SECTIONS, [])[0]
check("by parts: one part refused, the rest is translated", got.missed == 1 and got.count == len(boxes) - 1 and "отказалась" in got.why and got.image.size == two.size)
fresh()
pr.draw = lambda im, size=None: redraw(im, (1500, 300))
e = T.translate(WHO, [T.Page(two, None, boxes)], SECTIONS, [])[0]
check("by parts: parts of another form are not glued", isinstance(e, T.DrawError) and "другой формы" in str(e), str(e))
got = T.translate(WHO, [T.Page(img)], SECTIONS, [])[0]
check("whole: a picture of another form is shown as it is", isinstance(got, T.Drawn) and not got.fits and got.image.size == (1500, 300))
fresh()
small = page((400, 260), ((20, 20, 200, 50),))
got = T.translate(WHO, [T.Page(small)], SECTIONS, ["короче"])[0]
check("a tiny piece comes back bigger", got.image.width > 1100 and got.fits and "Пожелания" in pr.drawings()[0]["fields"]["prompt"] and "- короче" in pr.drawings()[0]["fields"]["prompt"])

# ------------------------------------------------------------------ раздел в программе
class Window:
    on_top = True

    def __init__(self):
        self.calls, self.asked, self.path = [], [], None

    def evaluate_js(self, code):
        self.calls.append(code)

    def create_file_dialog(self, *a, **k):
        self.asked.append(k)
        return self.path


def start_app():
    tutor.TMP_DIR.mkdir(parents=True, exist_ok=True)
    a = tutor.Api()
    a._window = Window()
    a._started.set()
    return a


def wait(fn, seconds=20):
    t0 = time.time()
    while time.time() - t0 < seconds:
        if fn():
            return True
        time.sleep(.03)
    return False


def events(name):
    """С чем окно вызывали: app.name(...)."""
    out = []
    for c in api._window.calls:
        head = f"window.app && app.{name}("
        if c.startswith(head):
            out.append(json.loads("[" + c[len(head):-1] + "]"))
    return out


def ask(text="", ids=(), **k):
    api._window.calls.clear()
    r = api.send(text, list(ids), **k)
    wait(lambda: not api._busy)
    time.sleep(.05)
    return r


def paste(img_):
    return api.add_image("data:image/png;base64," + base64.b64encode(png(img_)).decode(), "вставленная картинка")


fresh()
api = start_app()
info = api.ready()
check("the window knows about the translator, nothing is searched before it is opened", {k: info["translator"][k] for k in ("state", "model", "name", "reply", "lang")} == {"state": "", "model": "", "name": "", "reply": "picture", "lang": "ru"} and not pr.seen, str(info["translator"]))
api.send("Привет", [])
wait(lambda: not api._busy)
talk_id = api._chat_id
huge = page((2400, 1300), ((200, 200, 900, 240),))
a1 = paste(huge)
check("in an ordinary chat pictures are made smaller, as before", a1["w"] < 1600)
fresh()
r = api.translator_open([a1["id"]])
check("the attached snapshot comes along at its full size", r["ok"] and r["chat"]["space"] == "translate" and r["chat"]["messages"] == [] and (r["atts"][0]["w"], r["atts"][0]["h"]) == (2400, 1300), str(r["atts"]))
check("the painter is looked for when the translator opens", r["translator"]["state"] in ("search", "ready") and wait(lambda: any(e[0]["state"] == "ready" for e in events("painter")))
      and {k: events("painter")[-1][0][k] for k in ("model", "name", "reply")} == {"model": "gpt-image-2.6-sunburst", "name": "Для картинок", "reply": "picture"}, str(events("painter")))
saved = json.loads((APP / "config.json").read_text("utf-8"))
check("and remembered", saved["translator_connection"] == "draw" and saved["translator_model"] == "gpt-image-2.6-sunburst" and saved["active_profile"] == "talk")
fresh()
r = ask("", [r["atts"][0]["id"]])
drawn = events("onDrawn")
check("a snapshot without words: progress, then the picture", r.get("ok") and events("drawing")[0][0][0]["w"] == 2400 and events("drawn")[-1] == [1, 1] and len(drawn) == 1 and not events("onError"), str(api._window.calls)[:300])
tid, pics, note, usage = drawn[0]
p0 = pics[0]
check("the answer: a picture of the same size with its original", (p0["w"], p0["h"]) == (2400, 1300) and p0["from"]["w"] == 2400 and p0["fits"] and not p0["screen"] and note == "" and usage["out"] == 4000, str(pics))
file = APP / "ui" / p0["url"]
check("the file is there and it is translated", file.is_file() and near(Image.open(file).convert("RGB").getpixel((500, 220)), RED, 10))
f = pr.drawings()[0]
check("the painter gets our request and the whole snapshot", f["fields"]["prompt"] == SECTIONS["picture"] and f["key"] == "Bearer key-draw" and f["images"][0].size == (2400, 1300) and not plain.drawings())
turns = api._conv.all_turns()
check("both are in the conversation", [t.role for t in turns] == ["user", "assistant"] and turns[0].text == "Переведи" and turns[1].id == tid and len(turns[1].images) == 1)
check("the ordinary chat stays as it was", [t.text for t in api._spaces["chat"]["conv"].all_turns()][0] == "Привет" and api._spaces["chat"]["id"] == talk_id)

ask("заголовок переведи короче")
f = pr.drawings()[-1]
check("a wish: the original goes again together with the last translation", len(f["images"]) == 2 and f["images"][0].getpixel((500, 220))[2] > 180 and f["images"][1].getpixel((500, 220))[0] > 180
      and SECTIONS["again"] in f["fields"]["prompt"] and "- заголовок переведи короче" in f["fields"]["prompt"] and len(events("onDrawn")) == 1)
ask("и кнопку тоже")
check("wishes add up", "- заголовок переведи короче\n- и кнопку тоже" in pr.drawings()[-1]["fields"]["prompt"] and len(pr.drawings()) == 3)
n = len(pr.drawings())
ask("что значит слово на кнопке?")
last = plain.seen[-1]
check("a question is answered with words by the ordinary model", len(pr.drawings()) == n and events("onDone") and last["key"] == "Bearer key-talk" and last["fields"]["messages"][0]["content"] == SECTIONS["text"] + "\n\n" + SECTIONS["remember"] and last["fields"]["max_tokens"] == 8192
      and last["images"] and last["images"][0].width <= T.TEXT_SIDE and last["images"][0].width * last["images"][0].height <= T.TEXT_PIXELS, str(api._window.calls)[-300:])
check("the picture answer is words for that model", any(m["role"] == "assistant" and m["content"] == T.DONE for m in last["fields"]["messages"]))
ask("The quick brown fox jumps over the lazy dog")
check("a pasted foreign text is translated with words", len(pr.drawings()) == n and events("onDone"))

d_ids = [t.id for t in api._conv.all_turns() if t.role == "assistant"]
api._window.calls.clear()
api.regenerate(d_ids[2])
wait(lambda: not api._busy)
check("again: the same wishes are drawn once more, what was below is forgotten", len(pr.drawings()) == n + 1 and "- и кнопку тоже" in pr.drawings()[-1]["fields"]["prompt"] and len(api._conv.all_turns()) == 6)
users = [t for t in api._conv.all_turns() if t.role == "user"]
api._window.calls.clear()
api.edit(users[1].id, "сделай шрифт крупнее", [])
wait(lambda: not api._busy)
check("an edited wish replaces the old one", "- сделай шрифт крупнее" in pr.drawings()[-1]["fields"]["prompt"] and "короче" not in pr.drawings()[-1]["fields"]["prompt"] and len(api._conv.all_turns()) == 4)

# несколько снимков сразу, отказ, остановка
fresh()
a, b_ = paste(page()), paste(page((900, 700), ((50, 50, 300, 90),)))
ask("", [a["id"], b_["id"]])
check("two snapshots at once: two pictures in order", [(x["from"]["w"]) for x in events("onDrawn")[0][1]] == [1280, 900] and len(pr.drawings()) == 2)
fresh()
pr.rules = [refuse(400, "rejected by the safety system", times=1)]
ask("", [a["id"], b_["id"]])
check("one of two refused: the other is shown and the reason is told", len(events("onDrawn")[0][1]) == 1 and "1 из 2" in events("onDrawn")[0][2] and "отказалась" in events("onDrawn")[0][2], str(events("onDrawn"))[-300:])
n = len(api._conv.all_turns())
pr.rules = [refuse(401, "invalid token")]
ask("", [a["id"]])
check("an error: told, with what may help, the question can be repeated", "Ключ не подошёл" in events("onError")[0][0] and events("onError")[0][1:] == [True, "setup"] and len(api._conv.all_turns()) == n and not api._busy)
fresh()
pr.delay = 5
api._window.calls.clear()
api.send("", [a["id"]])
time.sleep(.3)
check("busy while drawing", "error" in api.send("ещё", []) and "error" in api.translator_open([]))
t0 = time.time()
api.stop()
check("stop: the window is free at once", wait(lambda: events("onStopped"), 2) and time.time() - t0 < 1 and not api._busy and len(api._conv.all_turns()) == n)
fresh()

# «Чётче»: по частям
api.new_chat()
check("a clean sheet stays in the translator", api._space == "translate" and api._conv.all_turns() == [] and api._chat_id is None)
a = paste(two)
ask("", [a["id"]])
one = events("onDrawn")[0]
check("a big page: offered to redraw it by parts", one[1][0]["finer"] == len(T.parts(two)), str(one[1][0]))
fresh()
api._window.calls.clear()
check("sharper accepted", api.picture_parts(one[0]).get("ok"))
wait(lambda: events("onSharper"))
s = events("onSharper")[0]
check("sharper: the same answer, new picture, no more offers, both costs together", s[0] == one[0] and s[1]["pictures"][0]["id"] != one[1][0]["id"] and s[1]["pictures"][0]["finer"] == 0
      and len(pr.drawings()) == len(T.parts(two)) and s[1]["usage"]["out"] == 4000 * (1 + len(T.parts(two))) and s[1]["usage"]["pictures"] == 1 + len(T.parts(two)) and not api._busy, str(s))
was = s[1]["pictures"][0]["id"]
pr.rules = [refuse(401, "invalid token")]
api._window.calls.clear()
api.picture_parts(one[0])
wait(lambda: events("onSharper"))
check("sharper failed: the old picture stays", "Ключ" in events("onSharper")[0][1]["error"] and [x["id"] for x in api._conv.get(one[0]).data["pictures"]] == [was])
fresh()
ask("заголовок крупнее")
check("a wish about a page made of parts is drawn by parts too", len(pr.drawings()) == len(T.parts(two)) and all(len(x["images"]) == 2 and x["images"][0].size == x["images"][1].size for x in pr.drawings()))
long = paste(tall)
fresh()
ask("", [long["id"]])
check("a very long page goes by parts without asking", len(pr.drawings()) == len(boxes_tall) and (events("onDrawn")[0][1][0]["w"], events("onDrawn")[0][1][0]["h"]) == (1100, 7600), str(len(pr.drawings())))
api._cfg["translator_parts"] = True
fresh()
ask("", [a["id"]])
check("the setting: big pages go by parts at once", len(pr.drawings()) == len(T.parts(two)) and events("onDrawn")[0][1][0]["finer"] == 0)
api._cfg["translator_parts"] = False

# ------------------------------------------------------------------ история
chat = api._chat_id
item = next(i for i in api.history_list()["items"] if i["id"] == chat)
check("history: its own kind and a clear name", item["kind"] == "translate" and item["title"].startswith("Перевод: вставленная картинка") and item["current"], str(item))
api.translator_reply("text")
fresh()
ask("Guten Tag, wie geht es dir heute?")
check("the switch: answers with words", api._painter_info()["reply"] == "text" and json.loads((APP / "config.json").read_text("utf-8"))["translator_reply"] == "text" and events("onDone"))
api.translator_reply("picture")
r = api.space_chat()
check("back to the questions", api._space == "chat" and r["chat"]["messages"][0]["text"] == "Привет" and "space" not in r["chat"])
back = api.translator_open([])["chat"]
check("and back again: the translation is still open", back["id"] == chat and back["space"] == "translate" and back["messages"][1]["pictures"][0]["from"]["w"] == 2560)
api = start_app()
check("after a restart the last ordinary chat goes on, not the translation", api.ready().get("chat", {}).get("id") == talk_id)
api.save_settings({"program": "1c"})
r = api.history_open(chat)
msgs = r["chat"]["messages"]
check("history: opened from any program, pictures and originals are in place", r["chat"]["space"] == "translate" and [m["role"] for m in msgs][:2] == ["user", "assistant"] and msgs[1]["pictures"][0]["from"]["id"] == msgs[0]["atts"][0]["id"]
      and (APP / "ui" / msgs[1]["pictures"][0]["url"]).is_file() and not msgs[1]["pictures"][0]["screen"], str(r)[:300])
fresh()
ask("подпись под картинкой мельче")
check("history: the conversation goes on", len(pr.drawings()) >= 1 and events("onDrawn") and api._chat_id == chat)
check("history: open twice", api.history_open(chat).get("same"))
r = api.history_delete(chat)
check("deleted while open: back to the questions, the translator is empty", r["current"] and api._space == "chat" and api.translator_open([])["chat"]["messages"] == [] and not (APP / "history" / chat).exists(), str(r)[:200])
api.save_settings({"program": "illustrator"})
api.translator_open([])
ask("", [paste(page())["id"]])
r = api.history_clear()
check("history cleared: the translation goes with it", r["ok"] and api._space == "chat" and api._spaces["translate"]["conv"].all_turns() == [] and api.history_list()["items"] == [])

# ------------------------------------------------------------------ настройки и цена
fresh()
s = api.get_settings()
check("settings: the key itself is not given to the window", s["translator_connection"] == "draw" and s["translator_has_key"] is False and "translator_api_key" not in s)
r = api.painter_models({"translator_connection": "old"})
check("settings: the list for the chosen key", r == {"models": ["gpt-image-2.5-flare"]}, str(r))
check("settings: own key needs an address and a key", "адрес" in api.save_settings({"translator_connection": "own", "translator_base_url": "abc"})["error"]
      and "ключ" in api.save_settings({"translator_connection": "own", "translator_base_url": pr.url, "translator_api_key": ""})["error"])
r = api.save_settings({"translator_connection": "own", "translator_base_url": pr.url, "translator_api_key": "key-own", "translator_model": "gpt-image-2", "translator_quality": "low", "translator_price": "2,5",
                       "translator_parts": False})
check("settings: own key saved", r["translator"]["state"] == "ready" and r["translator"]["model"] == "gpt-image-2" and api.get_settings()["translator_has_key"] and api._cfg["translator_price"] == 2.5, str(r.get("translator")))
check("settings: an empty key field keeps it, a new address asks for a new one", "error" not in api.save_settings({"translator_connection": "own", "translator_base_url": pr.url, "translator_api_key": "", "translator_model": "gpt-image-2"})
      and "ключ" in api.save_settings({"translator_connection": "own", "translator_base_url": "https://evil.example/v1", "translator_api_key": ""})["error"] and api._cfg["translator_base_url"] == pr.url)
other.seen.clear()
api.painter_models({"translator_connection": "own", "translator_base_url": other.url, "translator_api_key": ""})
check("settings: the saved key is not sent to a new address", not other.seen)
api.painter_models({"translator_connection": "own", "translator_base_url": pr.url, "translator_api_key": ""})
check("settings: and is used for its own", pr.seen[-1]["key"] == "Bearer key-own")
fresh()
api.translator_open([])
a = paste(page())
ask("", [a["id"], paste(small)["id"]])
u = events("onDrawn")[0][3]
check("price: per picture, in the total too", u["cost"] == 5.0 and u["pictures"] == 2 and api._ledger.totals()["today"]["cost"] >= 5 and pr.drawings()[0]["fields"]["quality"] == "low" and pr.drawings()[0]["key"] == "Bearer key-own", str(u))
r = api.save_settings({"translator_connection": "", "translator_model": "gpt-image-2"})
check("settings: «find it yourself» searches again", wait(lambda: api._painter_info()["state"] == "ready") and api._cfg["translator_connection"] == "draw", str(api._painter_info()))
fresh()
for p in (pr, other):
    p.rules = [lambda ask: (200, {"data": [{"id": "gpt-5"}]}) if ask.get("get") else None]
api._cfg |= {"translator_connection": "", "translator_model": ""}
api._window.calls.clear()
api.translator_open([])
wait(lambda: events("painter") and api._painter_info()["state"] != "search")
r = ask("", [a["id"]])
check("nobody can draw: told how to fix it, nothing is sent", api._painter_info()["state"] == "none" and r.get("fix") == "setup" and "GPT Image" in r["error"] and not pr.drawings(), str((r, api._painter_info(), len(pr.drawings()))))
api.translator_reply("text")
plain.seen.clear()
ask("", [a["id"]])
check("but it still translates with words", events("onDone") and plain.seen[-1]["images"])
api.translator_reply("picture")


def look_again(delay, nobody=False):
    """Ключ для картинок ещё не найден, а поиск идёт delay секунд. nobody: и ничего не найдёт."""
    fresh()
    if nobody:
        for p in (pr, other):
            p.rules = [lambda ask: (200, {"data": [{"id": "gpt-5"}]}) if ask.get("get") else None]
    api._cfg |= {"translator_connection": "", "translator_model": ""}
    pr.delay = delay
    api._window.calls.clear()
    api.translator_open([])


look_again(.6)
r = ask("", [a["id"]])
check("sent while the key is still being looked for: it waits and then draws", r.get("ok") and events("onDrawn") and pr.drawings()[0]["key"] == "Bearer key-draw" and not events("onError"), str((r, api._window.calls))[-300:])
look_again(2)
n = len(api._conv.all_turns())
api.send("", [a["id"]])
time.sleep(.3)
t0 = time.time()
api.stop()
check("stop works while looking too", wait(lambda: events("onStopped"), 1) and time.time() - t0 < .8 and not api._busy and len(api._conv.all_turns()) == n)
wait(lambda: api._painter_state != "search")
look_again(.6, nobody=True)
ask("", [a["id"]])
check("nothing was found: the question is given back with the way out", events("onError") and "GPT Image" in events("onError")[0][0] and events("onError")[0][2] == "setup" and len(api._conv.all_turns()) == n and not pr.drawings(), str(events("onError")))
fresh()
api._cfg |= {"translator_connection": "draw", "translator_model": "gpt-image-2.6-sunburst", "translator_price": 0}

# ------------------------------------------------------------------ показать поверх окна, открыть, сохранить
shown = []
api._overlay = types.SimpleNamespace(available=True, visible=False, capture_safe=True, prepare=lambda: None, hide=lambda wait=False: shown.append("hide"),
                                     show=lambda *a, **k: shown.append((a, k)))
api._own, api._watcher = (lambda: 777), None
scr = page((1200, 700), ((100, 100, 500, 130),))
rec = api._take(scr, "окно «Браузер»")
rec.screen, rec.hwnd, rec.win, rec.title = (300, 50, 1500, 750), 555, (300, 50, 1500, 750), "Браузер"
win = types.SimpleNamespace(IsWindow=lambda h: True, IsIconic=lambda h: False)
W, real = tutor.wincapture, {k: getattr(tutor.wincapture, k, None) for k in ("IS_WINDOWS", "user32", "window_rect", "window_title", "grab")}
rects = {555: (400, 90, 1600, 790), 777: (1500, 60, 1900, 860)}
W.IS_WINDOWS, W.user32, W.window_rect, W.window_title, W.grab = True, win, lambda h: rects[h], lambda h: "Браузер", lambda r_: scr
W.physical_pixels = lambda: __import__("contextlib").nullcontext()
ask("", [rec.id])
pid = events("onDrawn")[0][1][0]
check("a snapshot of a window: the translation can be put over it", pid["screen"] is True, str(pid))
r = api.picture_show(pid["id"])
(a_, k_) = shown[-1]
check("over the window: in its place now, the program stays above, until the page changes", r == {"ok": True, "seconds": 0} and a_[1:5] == (400, 90, 555, (400, 90, 1600, 790)) and a_[0].size == (1200, 700)
      and a_[0].getpixel((300, 115))[0] > 200 and a_[0].getpixel((1150, 100))[3] == 255 and k_["under"] == 777, str((r, a_[1:], k_)))
check("the page is watched", api._view_watch is not None and api._view_watch.running)
api._window.calls.clear()
api._view_watch.on_change("scroll")
check("the page moved: the translation leaves and says why", shown[-1] == "hide" and any("убран" in x[0] for x in events("notice")) and events("marksShown") == [[False]])
api._cfg["always_on_top"] = False
api.picture_show(pid["id"])
(a_, k_) = shown[-1]
check("a window that is not on top gets a gap", k_["under"] is None and a_[0].getpixel((1150, 100))[3] == 0 and a_[0].getpixel((1000, 100))[3] == 255)
api._stop_watch()
W.grab = lambda r_: ImageChops.invert(scr)
n = len(shown)
check("another page in the window: not shown", "поменялась" in api.picture_show(pid["id"])["error"] and len(shown) == n)
rects[555] = (400, 90, 1300, 790)
check("the window changed its size: not shown", "поменяло размер" in api.picture_show(pid["id"])["error"])
win.IsIconic = lambda h: True
check("the window is folded: not shown", "не видно" in api.picture_show(pid["id"])["error"])
for k, v in real.items():
    setattr(W, k, v)
api._own = lambda: None
check("a pasted picture has no window", "снимок" in api.picture_show("нет такого")["error"])
api._window.path = str(TMP / "мой перевод.png")
check("saved to a file", api.picture_save(pid["id"]) == {"ok": True, "name": "мой перевод.png"} and Image.open(TMP / "мой перевод.png").size == (1200, 700) and api._window.asked[-1]["save_filename"].startswith("Перевод 20"))
api._window.path = (str(TMP / "фото.jpg"),)
check("saved as another kind", api.picture_save(pid["id"])["ok"] and Image.open(TMP / "фото.jpg").format == "JPEG")
api._window.path = str(TMP / "без имени")
check("a name without an ending gets one", api.picture_save(pid["id"])["name"] == "без имени.png")
api._window.path = None
check("changed her mind", api.picture_save(pid["id"]) == {"cancel": True})
api._window.path = str(TMP / "нет папки" / "x.png")
check("cannot be written: explained", "Не получилось сохранить" in api.picture_save(pid["id"])["error"])
check("opened by the usual viewer only in Windows", "Windows" in api.picture_open(pid["id"])["error"] and "нет" in api.picture_open("x")["error"])

print("\nfails:", fails)
sys.exit(1 if fails else 0)
