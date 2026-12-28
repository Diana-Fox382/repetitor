"""Поддельный провайдер для проверок переводчика (test_translator.py и ui_translator.py).

Умеет то же, что настоящие: список моделей, /images/edits как у OpenAI, рисование через чат как у Gemini, адреса OpenRouter и
обычные ответы словами. «Перевод» это та же картинка, где каждая синяя плашка стала красной: по нему видно, что вернулась
именно эта картинка и что надписи встали на свои места."""
import base64
import io
import json
import threading
import time
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw

BLUE, RED = (30, 60, 220), (220, 40, 40)


def redraw(img: Image.Image, size=None) -> Image.Image:
    """Синее стало красным, а сама картинка того размера, который попросили."""
    r, g, b = img.convert("RGB").split()
    blue = Image.eval(b, lambda v: 255 if v > 170 else 0)
    not_red = Image.eval(r, lambda v: 255 if v < 110 else 0)
    not_green = Image.eval(g, lambda v: 255 if v < 130 else 0)
    from PIL import ImageChops
    mask = ImageChops.multiply(ImageChops.multiply(blue, not_red), not_green)
    out = img.convert("RGB").copy()
    out.paste(RED, mask=mask)
    return out.resize(size, Image.LANCZOS) if size else out


def png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def page(size=(1280, 800), marks=((100, 90, 420, 130), (100, 200, 900, 232), (700, 560, 1100, 600)), bg=(250, 250, 252)) -> Image.Image:
    """Страница с синими плашками вместо надписей и картинкой, которую перевод трогать не должен."""
    im = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(im)
    d.ellipse((size[0] * .6, size[1] * .3, size[0] * .8, size[1] * .6), fill=(240, 180, 90))
    for m in marks:
        d.rectangle(m, fill=BLUE)
    return im


class Provider:
    """seen: что пришло. rules: функции (запрос) -> None или готовый ответ (код, данные), первая ответившая и отвечает."""

    def __init__(self):
        self.seen, self.rules, self.models = [], [], ["gpt-5-mini", "gpt-image-2", "gpt-image-2.6-sunburst"]
        self.delay = 0.0
        self.words = "Это перевод словами."
        self.draw = redraw
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, code, data, kind="application/json"):
                body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
                try:
                    self.send_response(code)
                    self.send_header("content-type", kind)
                    self.send_header("content-length", str(len(body)))
                    if code in (301, 302):
                        self.send_header("location", "/elsewhere")
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # не дождались ответа и ушли

            def handle_one(self, ask):
                outer.seen.append(ask)
                if ask.get("images"):
                    outer.last = ask["images"][0]
                if outer.delay:
                    time.sleep(outer.delay)
                for rule in list(outer.rules):
                    got = rule(ask)
                    if got is not None:
                        return self.answer(*got)
                self.answer(*outer.reply(ask))

            def do_GET(self):
                self.handle_one({"path": self.path, "key": self.headers.get("authorization", ""), "get": True})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["content-length"]))
                ask = {"path": self.path, "key": self.headers.get("authorization", ""), "images": [], "fields": {}, "names": [], "weight": len(raw)}
                kind = self.headers["content-type"]
                if kind.startswith("multipart/"):
                    for part in message_from_bytes(b"content-type: " + kind.encode() + b"\r\n\r\n" + raw).get_payload():
                        name = part.get_param("name", header="content-disposition")
                        data = part.get_payload(decode=True)
                        if part.get_filename():
                            ask["images"].append(Image.open(io.BytesIO(data)).convert("RGB"))
                            ask["names"].append((name, part.get_filename(), part.get_content_type()))
                        else:
                            ask["fields"][name] = data.decode("utf-8")
                else:
                    ask["fields"] = body = json.loads(raw)
                    links = list(body.get("input_references") or [])
                    for m in body.get("messages") or []:
                        links += [p for p in m["content"] if p.get("type") == "image_url"] if isinstance(m["content"], list) else []
                    ask["images"] = [Image.open(io.BytesIO(base64.b64decode(x["image_url"]["url"].split(",", 1)[1]))).convert("RGB") for x in links]
                self.handle_one(ask)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    # ---------- обычные ответы
    def reply(self, ask):
        if ask.get("get"):
            if ask["path"].endswith("/images/models"):
                return 200, {"data": [{"id": "openai/gpt-image-2", "architecture": {"input_modalities": ["text", "image"]}},
                                      {"id": "some/text-to-image", "architecture": {"input_modalities": ["text"]}},
                                      {"id": "google/gemini-3-pro-image", "architecture": {"input_modalities": ["text", "image"]}}]}
            if ask["path"].endswith("/models"):
                return 200, {"object": "list", "data": [{"id": m} for m in self.models]}
            if ".png" in ask["path"]:
                return 200, png(self.draw(self.last)), "image/png"
            return 404, {"error": {"message": "no such page"}}
        f, img = ask["fields"], (ask["images"] or [None])[0]  # запросов бывает несколько сразу: у каждого своя картинка
        if ask["path"].endswith("/images/edits"):
            size = tuple(map(int, f["size"].split("x"))) if "x" in f.get("size", "") else None
            return 200, {"created": 1, "data": [{"b64_json": base64.b64encode(png(self.draw(img, size))).decode()}],
                         "usage": {"input_tokens": 1500, "output_tokens": 4000, "total_tokens": 5500}}
        if ask["path"].endswith("/images"):
            size = tuple(map(int, f["size"].split("x"))) if "x" in f.get("size", "") else None
            return 200, {"created": 1, "data": [{"b64_json": base64.b64encode(png(self.draw(img, size))).decode(), "media_type": "image/png"}],
                         "usage": {"prompt_tokens": 900, "completion_tokens": 1200, "total_tokens": 2100, "cost": 0.04}}
        if "image" in f.get("model", "") or "banana" in f.get("model", ""):  # рисование через чат
            link = "data:image/png;base64," + base64.b64encode(png(self.draw(img))).decode()
            return 200, {"choices": [{"message": {"role": "assistant", "content": f"![image]({link})"}}], "usage": {"prompt_tokens": 700, "completion_tokens": 1300}}
        events = b"".join(b"data: " + json.dumps({"choices": [{"delta": {"content": self.words[i:i + 12]}}]}).encode() + b"\n\n" for i in range(0, len(self.words), 12))
        return 200, events + b'data: {"choices": [], "usage": {"prompt_tokens": 800, "completion_tokens": 90}}\n\ndata: [DONE]\n\n', "text/event-stream"

    # ---------- для проверок
    def drawings(self) -> list:
        """Просьбы нарисовать, а не списки моделей и не разговор."""
        return [a for a in self.seen if not a.get("get") and (a["path"].endswith(("/images/edits", "/images")) or "image" in a["fields"].get("model", "")
                                                              or "banana" in a["fields"].get("model", ""))]

    def reset(self):
        self.seen.clear()
        self.rules.clear()
        self.delay, self.draw = 0.0, redraw


def refuse(status, message, times=99, when=lambda ask: True, **more):
    """Правило: отказать первым times запросам, для которых when(запрос)."""
    left = [times]

    def rule(ask):
        if ask.get("get") or not left[0] or not when(ask):
            return None
        left[0] -= 1
        return status, {"error": {"message": message} | more}
    return rule
