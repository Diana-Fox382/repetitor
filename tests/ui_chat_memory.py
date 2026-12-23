"""Настройки и реальные запросы Api: общие заметки только в обычном чате."""
import json
import os
import queue
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import core
import tutor

NOTE = 'Вымышленный сигнал «лиловый маяк»\nНе сохранять в переписке.'
SIGNAL = "лиловый маяк"
requests = []


def fake_model(cfg, system, turns, *args, **kwargs):
    _, _, request = core.build_request(cfg, system, turns, False, kwargs.get("pin"))
    requests.append(request)
    return "Тестовый ответ.", False


class Window:
    def __init__(self):
        self.events = queue.Queue()

    def evaluate_js(self, script):
        self.events.put(script)


def text(value):
    return json.dumps(value, ensure_ascii=False)


def run(pw, work):
    ui = work / "ui"
    shutil.copytree(ROOT / "ui", ui, ignore=shutil.ignore_patterns("tmp", "bg"))
    (ui / "tmp").mkdir()
    config = work / "config.json"
    core.save_config(config, {"base_url": "https://example.invalid/v1", "api_key": "dummy",
                              "model": "fixture", "update_check": False, "voice_enabled": False,
                              "screen_marks": False, "window_frame": "system"})
    with patch.multiple(tutor, CONFIG_PATH=config, HISTORY_DIR=work / "history", JOURNALS_DIR=work / "journals",
                        TMP_DIR=ui / "tmp", UI_DIR=ui, USAGE_PATH=work / "usage.json"), \
            patch.object(core, "ask", side_effect=fake_model), \
            patch.object(tutor.updates, "take_result", return_value=None):
        api = tutor.Api()
        win = api._window = Window()
        api._started.set()
        api._drop_hooked = True
        api._work_target = lambda: (None, None)
        opts = {"executable_path": os.environ["REPETITOR_TEST_BROWSER"]} if "REPETITOR_TEST_BROWSER" in os.environ else {}
        b = pw.chromium.launch(**opts)
        page = b.new_page(viewport={"width": 660, "height": 920})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        allowed = ("ready", "get_settings", "save_settings", "connection_save", "theme_chrome", "send", "new_chat")
        page.expose_binding("callRep", lambda _source, name, args: getattr(api, name)(*args) if name in allowed else None)
        page.add_init_script("window.pywebview={api:Object.fromEntries(" + text(allowed) +
                             ".map(k=>[k,(...args)=>window.callRep(k,args)]))};")
        page.goto((ui / "index.html").as_uri())
        page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")

        def wait(predicate):
            end = time.monotonic() + 7
            while time.monotonic() < end:
                while not win.events.empty():
                    page.evaluate(win.events.get_nowait())
                if predicate():
                    return
                page.wait_for_timeout(30)
            raise AssertionError(f"Не достигнуто состояние; ошибки JS: {errors}")

        def send(question, expect_memory):
            before = len(requests)
            page.fill("#in", question)
            page.press("#in", "Enter")
            wait(lambda: len(requests) == before + 1 and not api._busy and
                 page.locator(".msg.ai .md").last.inner_text() == "Тестовый ответ.")
            body = requests[-1]
            assert (SIGNAL in text(body)) == expect_memory, body
            assert question in text(body["messages"][-1])
            if expect_memory:
                assert SIGNAL in text(body["messages"][-1]) and body["messages"][-1]["role"] == "user"
            assert SIGNAL not in page.locator("#log").inner_text()
            assert all(SIGNAL not in t.text for t in api._conv.all_turns())

        def settings():
            page.click("#bSet")
            expect(page.locator("#sChatMemory")).to_be_visible()

        def save():
            page.click("#sSave")
            wait(lambda: not page.locator("#set").evaluate("(e)=>e.classList.contains('open')"))

        settings()
        expect(page.locator("#sChatMemory")).not_to_be_checked()
        page.fill("#sChatMemoryText", NOTE)
        save()
        send("Обычный вопрос без памяти", False)

        settings()
        expect(page.locator("#sChatMemoryText")).to_have_value(NOTE)
        page.check("#sChatMemory")
        save()
        send("Обычный вопрос с заметками", True)
        page.click("#bNew")
        wait(lambda: page.locator(".msg.user").count() == 0)
        send("Вопрос в новом чате", True)
        assert "Обычный вопрос с заметками" not in text(requests[-1])
        assert core.load_config(config)["chat_memory_text"] == NOTE

        settings()
        page.check("#sFriendly")
        save()
        send("Обычный вопрос в тёплом режиме", True)
        assert "Время от программы" in text(requests[-1]["messages"][-1])

        before = len(requests)
        assert api.send(core.RATE_PHRASE + " в Illustrator", [], "soft").get("ok")
        wait(lambda: len(requests) == before + 1 and not api._busy)
        assert "Время от программы" in text(requests[-1]["messages"][-1])
        assert SIGNAL not in text(requests[-1])
        api._switch_space("journal")
        assert api.send("Вопрос в журнале", []).get("ok")
        wait(lambda: len(requests) == before + 2 and not api._busy)
        assert SIGNAL not in text(requests[-1])
        assert all(row["ok"] for row in api.check_roles({}).values())
        assert len(requests) == before + 4
        assert all(SIGNAL not in text(r) for r in requests[-2:])
        api._switch_space("chat")

        settings()
        page.uncheck("#sChatMemory")
        save()
        assert core.load_config(config)["chat_memory_text"] == NOTE
        send("Вопрос после выключения памяти", False)

        settings()
        page.check("#sChatMemory")
        page.click("#sChatMemoryClear")
        expect(page.locator("#sChatMemoryText")).to_have_value("")
        save()
        assert core.load_config(config)["chat_memory_text"] == ""
        send("Вопрос после очистки", False)
        assert not errors, errors

        # Старый конфиг и нестрогий флаг не должны включить передачу заметок.
        turn = core.Turn("user", "Снимок")
        assert core.with_chat_memory([turn], {"chat_memory_enabled": "false", "chat_memory_text": NOTE}) == [turn]
        assert len(core.clean_chat_memory("ё" * 9000)) == 2000
        assert core.clean_chat_memory(" \r\nА\x00\tБ") == "А\tБ"
        cfg = {"api_format": "anthropic", "base_url": "https://example.invalid", "api_key": "dummy",
               "model": "fixture", "chat_memory_enabled": True, "chat_memory_text": NOTE}
        _, _, body = core.build_request(cfg, "Системное правило", core.with_chat_memory([turn], cfg), False)
        assert body["system"] == "Системное правило" and SIGNAL in text(body["messages"][-1])
        assert turn.text == "Снимок"
        b.close()


with tempfile.TemporaryDirectory(prefix="repetitor-memory-") as work, sync_playwright() as pw:
    run(pw, Path(work))
print("PASS opt-in settings, ordinary/new chat requests, journals/ratings/roles excluded, clear, both transports")
