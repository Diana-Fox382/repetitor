"""Интерфейс Chromium → настоящий Api → локальный имитатор провайдера.

Подменены только WebView2, системные клавиши, захват Windows и аудиоустройство.
Настоящие ключи, API, микрофон и экран не используются.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import shutil
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import advisor
import connections
import core
import tutor

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR

CHAT = "Готовый ответ."
SUMMARY = "Краткая сверка <img src=x onerror=alert(1)>."
requests = []
let_answer = threading.Event()


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append((self.path, dict(self.headers.items()), body))
        if body["messages"][-1]["content"] == "долгий вопрос":
            let_answer.wait(8)
        answer = CHAT
        if "Подготовь слой" in str(body["messages"][-1]["content"]):
            answer = ('Только по кнопке.\n```photoshop\n[{"op":"layer","name":"Эскиз"}]\n```\n'
                      '```mouse\nПоказать панель слоёв\n```\n```next\nОткрой меню Layer\n```')
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if self.path.endswith("/messages"):
            events = [
                {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "PRIVATE"}},
                {"type": "content_block_start", "index": 1, "content_block": {"type": "reasoning_summary"}},
                {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": SUMMARY}},
                {"type": "content_block_delta", "index": 2, "delta": {"type": "text_delta", "text": answer}},
                {"type": "message_stop"},
            ]
        else:
            events = [{"choices": [{"delta": d}]} for d in [
                {"reasoning_content": "PRIVATE", "reasoning_details": [{"type": "reasoning.text", "text": "PRIVATE"}]},
                {"reasoning_details": [{"type": "reasoning.summary", "summary": SUMMARY}]},
                {"content": "<thi"}, {"content": "nk>PRIVATE</th"}, {"content": "ink>" + CHAT},
            ]]
        for ev in events:
            self.wfile.write(("data: " + json.dumps(ev) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


class Window:
    def __init__(self):
        self.events = SimpleQueue()

    def evaluate_js(self, code):
        self.events.put(code)


class Voice:
    speaking = False
    text = "Вопрос голосом"
    read = None

    def __init__(self):
        self.said = []

    def status(self):
        return {"state": "ready", "can_listen": True, "can_speak": True, "speakers": ["aidar"]}

    def record(self, stop):
        if self.read:
            self.read(stop)
        return object()

    def transcribe(self, _):
        return self.text

    def say(self, text):
        self.said.append(text)

    def wake(self, what="speak"):
        return True

    def can_speak(self):
        return True

    def stop_speaking(self):
        pass

    def close(self):
        pass

    def apply(self, _):
        pass


def exercise(work, server, page):
    work.mkdir(exist_ok=True)
    ui = work / "ui"
    shutil.copytree(ROOT / "ui", ui, ignore=shutil.ignore_patterns("tmp", "bg"))
    (ui / "tmp").mkdir()
    conf = work / "config.json"
    base = f"http://127.0.0.1:{server.server_port}"
    core.save_config(conf, {"base_url": base + "/a/v1", "api_key": "fixture-a", "model": "vision-a",
                            "guard_api_key": "fixture-guard", "guard_model": "checker",
                            "program": "illustrator", "update_check": False, "voice_snapshot": True,
                            "voice_reply": "full", "screen_marks": False})
    with patch.multiple(tutor, CONFIG_PATH=conf, HISTORY_DIR=work / "history", JOURNALS_DIR=work / "journals",
                        TMP_DIR=ui / "tmp", UI_DIR=ui, USAGE_PATH=work / "usage.json"), \
            patch.object(tutor.updates, "take_result", return_value=None), \
            patch.object(tutor.wincapture, "ensure_on_screen", return_value=False), \
            patch.object(tutor.wincapture, "focus_window", return_value=None):
        app = tutor.Api()
        fake_voice = app._voice = Voice()
        window = app._window = Window()
        app._started.set()
        app._drop_hooked = True
        app._work_target = lambda: (None, None)
        hotkeys = {}
        def fake_register(key, default, cb, ident):
            hotkeys[default] = cb
            return None, ""

        app._register = fake_register
        app._start_hotkey()
        app._start_voice_hotkey()
        captures = []

        def fake_capture(*args):
            captures.append(args)
            return app._store.add(Image.new("RGB", (70, 45), "white"), "Искусственный снимок")

        app._capture = fake_capture
        allowed = ("ready", "get_settings", "save_settings", "connection_save", "connection_select",
                   "theme_chrome", "send", "stop", "mic", "run_script", "journal_list", "snap",
                   "journal_for_rate", "set_review", "progress", "space_chat")

        def bridge(_source, name, args):
            assert name in allowed, name
            return getattr(app, name)(*args)

        page.expose_binding("callRep", bridge)
        page.add_init_script("window.pywebview={api:Object.fromEntries(" + json.dumps(allowed) +
                             ".map(k=>[k,(...args)=>window.callRep(k,args)]))};")
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto((ui / "index.html").as_uri())
        page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")

        def wait(check, label, timeout=6):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                while True:
                    try:
                        page.evaluate(window.events.get_nowait())
                    except Empty:
                        break
                if check():
                    return
                page.wait_for_timeout(35)
            raise AssertionError(label + "; JS errors: " + str(errors))

        def done(n):
            return len(requests) >= n and not app._busy and page.locator(".msg.ai .md").count() >= n

        def do_send(text):
            page.fill("#in", text)
            page.press("#in", "Enter")

        def count_model(n, expected):
            assert requests[n][2]["model"] == expected, requests[n][2]["model"]

        wait(lambda: page.locator("#qConnectionToggle").is_visible(), "quick picker did not load")
        encoded = json.dumps({"info": app._info(), "settings": app.get_settings()})
        assert "fixture-a" not in encoded and "legacy" in encoded
        assert app.connection_select("absent").get("error")
        do_send("первый вопрос")
        wait(lambda: done(1), "legacy send")
        count_model(0, "vision-a")
        assert requests[0][1]["Authorization"] == "Bearer fixture-a"
        box = page.locator(".reasoning").first
        assert box.count() == 1 and box.get_attribute("open") is None
        box.locator("summary").click()
        assert box.locator("p").inner_text() == SUMMARY
        assert box.locator("img").count() == 0 and "PRIVATE" not in page.locator("#log").inner_text()
        assert page.evaluate("plainText(document.querySelector('.msg.ai'))") == CHAT
        assert "Краткая сверка" not in json.dumps(app._chat_payload(), ensure_ascii=False)
        assert fake_voice.said and "Краткая сверка" not in "".join(fake_voice.said)

        page.click("#bSet")
        page.fill("#sProfileName", "Личный ключ")
        page.fill("#sModelName", "Первый рисунок")
        wait(lambda: connections.public(core.load_config(conf))["profiles"][0]["name"] == "Личный ключ",
             "automatic alias saving")
        page.click("#sModelAdd")
        page.fill("#sModel", "vision-b")
        page.fill("#sModelName", "Второй рисунок")
        wait(lambda: core.load_config(conf)["model"] == "vision-b", "auto-save second model")
        page.click("#sClose")
        page.click("#qConnectionToggle")
        assert page.locator("#qModel option").count() == 2
        page.fill("#in", "черновик должен остаться")
        page.select_option("#qModel", label="Первый рисунок")
        wait(lambda: core.load_config(conf)["model"] == "vision-a", "quick selection")
        assert page.input_value("#in") == "черновик должен остаться"
        do_send("долгий вопрос")
        wait(lambda: len(requests) == 2, "pending provider request")
        assert page.is_disabled("#qProfile") and page.is_disabled("#qModel")
        profile = core.load_config(conf)["connection_profiles"][0]
        assert app.connection_select(profile["id"], profile["models"][1]["id"]).get("error")
        let_answer.set()
        wait(lambda: done(2), "second response")
        count_model(1, "vision-a")
        assert SUMMARY not in json.dumps(requests[1][2], ensure_ascii=False)

        page.click("#qSettings")
        page.click("#sProfileAdd")
        page.fill("#sProfileName", "Другой ключ")
        page.select_option("#sFmt", "anthropic")
        page.fill("#sUrl", base + "/b/v1")
        page.fill("#sKey", "fixture-b")
        page.fill("#sModelName", "Третья модель")
        page.fill("#sModel", "vision-c")
        wait(lambda: core.load_config(conf)["model"] == "vision-c", "auto-save second key")
        assert app._cfg["guard_api_key"] == "fixture-guard" and app._cfg["guard_model"] == "checker"
        assert advisor.role_cfg(app._cfg, "guard")["base_url"] == base + "/a/v1"
        assert advisor.role_cfg(app._cfg, "guard")["api_format"] == "openai"
        page.uncheck("#sReasoning")
        page.click("#sSave")
        wait(lambda: not page.locator("#set").is_visible(), "saving reasoning setting")
        assert page.locator(".reasoning").count() == 0 and not core.load_config(conf)["show_reasoning"]

        # Реальный обработчик F10 в Illustrator: ни обращения к захвату, ни вложения.
        hotkeys["F10"]()
        wait(lambda: done(3), "voice auto-send")
        assert not captures and requests[2][2]["messages"][-1]["content"] == "Вопрос голосом"
        count_model(2, "vision-c")
        assert requests[2][0] == "/b/v1/messages" and requests[2][1]["x-api-key"] == "fixture-b"
        assert page.locator(".reasoning").count() == 0

        # F9 всё ещё добавляет снимок, F10 оставляет его в вопросе и не делает второй.
        hotkeys["F9"]()
        wait(lambda: page.locator("#atts .att").count() == 1, "F9 attachment")
        fake_voice.text = "Вопрос с намеренным снимком"
        hotkeys["F10"]()
        wait(lambda: done(4), "voice with attached screenshot")
        parts = requests[3][2]["messages"][-1]["content"]
        assert len(captures) == 1 and sum(p["type"] == "image" for p in parts) == 1
        assert any("намеренным" in p.get("text", "") for p in parts)

        # Пользователь может диктовать в черновик и завершать запись вторым нажатием.
        app.save_settings({"voice_auto_send": False})
        page.fill("#in", "Мой текст.")
        fake_voice.text = "Продиктовала."
        recording = threading.Event()

        def hold(stop):
            recording.set()
            assert stop.wait(5), "second F10 did not stop recording"

        fake_voice.read = hold
        hotkeys["F10"]()
        assert recording.wait(3)
        hotkeys["F10"]()
        wait(lambda: page.input_value("#in") == "Мой текст. Продиктовала.", "voice draft, no auto-send")
        assert len(requests) == 4 and len(captures) == 1

        saved = core.load_config(conf)
        assert saved["active_profile"] == saved["connection_profiles"][1]["id"]
        assert saved["api_key"] == "fixture-b" and saved["model"] == "vision-c"
        again = tutor.Api()
        assert again._cfg["model"] == "vision-c" and not again._cfg["show_reasoning"]
        assert again.get_settings()["connection"]["profiles"][0]["models"][1]["name"] == "Второй рисунок"
        # Переключение через настройки сохраняет раздельные черновики, снимки и журналы.
        def select_program(program):
            page.click("#bSet")
            page.select_option("#sProgram", program)
            page.click("#sSave")
            wait(lambda: not page.locator("#set").is_visible() and core.load_config(conf)["program"] == program,
                 "switch to " + program)

        hotkeys["F9"]()
        wait(lambda: page.locator("#atts .att").count() == 1, "draft snapshot")
        select_program("photoshop")
        assert "Photoshop" in page.locator("#empty h2.nofree").inner_text()
        assert page.input_value("#in") == "" and page.locator("#atts .att").count() == 0
        assert page.locator("#bJour").is_visible() and tutor.Api()._info()["program"] == "photoshop"
        page.click("#bJour")
        assert "Photoshop" in page.locator("#jSub").inner_text() and "Illustrator" not in page.locator("#jour").inner_text()
        page.click("#jClose")
        do_send("Подготовь слой")
        wait(lambda: page.locator('[data-program="Photoshop"] .airun').count() == 1, "Photoshop action")
        assert "Adobe Photoshop" in str(requests[-1][2]["system"])
        assert page.locator(".aimouse").count() == page.locator(".ainext").count() == 1
        with patch.object(tutor.photoshop, "document_target", return_value=("Кот.psd", 1, "Небо", 2)), \
                patch.object(tutor.photoshop, "run", return_value=(True, "Группа создана")) as go:
            card = page.locator('[data-program="Photoshop"]')
            card.locator(".airun").click()
            wait(lambda: card.locator(".psConfirm").is_visible(), "prompt for Photoshop document")
            assert not go.called and "Кот.psd" in card.inner_text() and "Небо" in card.inner_text()
            card.locator(".airun").click()  # отмена
            assert not go.called and card.locator(".psConfirm").count() == 0
            card.locator(".airun").click()
            card.locator(".psConfirm").click()
            wait(lambda: "Группа создана" in card.inner_text(), "confirmed Photoshop action")
            assert go.call_count == 1 and "Illustrator" not in card.inner_text()
        page.click("#bRate")
        assert "слоя" in page.locator('.rmode[data-mode="strict"] span').inner_text()
        page.click('.rmode[data-mode="soft"]')
        wait(lambda: app._space == "journal" and not app._busy and page.locator("#jbar").is_visible()
             and page.locator(".msg.ai .md").count() == 1, "Photoshop rating through star button")
        page.click("#jProgress")
        wait(lambda: not app._busy and page.locator(".msg.ai .md").count() == 2, "Photoshop progress")
        select_program("1c")
        assert not page.locator("#bJour").is_visible() and page.input_value("#in") == ""
        assert not page.locator("#jbar").is_visible() and page.locator("#atts .att").count() == 0
        select_program("illustrator")
        assert page.input_value("#in") == "Мой текст. Продиктовала." and page.locator("#atts .att").count() == 1
        assert page.locator('[data-program="Photoshop"]').count() == 0
        # Отправка обычного скриншота без текста: «Вот» в окне и у модели.
        page.fill("#in", "")
        nr = len(requests)
        page.click("#bSend")
        wait(lambda: len(requests) == nr + 1 and not app._busy, "ordinary screenshot send")
        user = page.locator(".msg.user").last
        assert "Вот" in user.inner_text() and "Посмотри" not in user.inner_text()
        image_parts = requests[-1][2]["messages"][-1]["content"]
        assert any(p.get("text") == "Вот" for p in image_parts)
        assert any(p.get("type") in ("image", "image_url") for p in image_parts)
        assert any("Оцени мою работу." in str(r[2]["messages"][-1]["content"]) for r in requests)
        assert not errors, errors
        for p in (work / "history").rglob("*.json"):
            assert "Краткая сверка" not in p.read_text("utf-8") and "PRIVATE" not in p.read_text("utf-8")


with tempfile.TemporaryDirectory(prefix="repetitor-connections-") as tmp, \
        ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server, sync_playwright() as playwright:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    chromium = os.environ.get("REPETITOR_TEST_BROWSER")
    opts = {"executable_path": chromium} if chromium else {}
    browser = playwright.chromium.launch(**opts)
    try:
        exercise(Path(tmp), server, browser.new_page(viewport={"width": 480, "height": 800}))
    finally:
        let_answer.set()
        browser.close()
        server.shutdown()

print("fails: 0")
