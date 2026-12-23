"""Кнопки настроек и обновления на Chromium + настоящий Api/распаковка/установщик.

Данные и ответы GitHub синтетические. Для проверки готового локального архива
можно передать REPETITOR_TEST_PREVIEW_ZIP. Windows-обёртка запуска подменена.
"""
from http import HTTPStatus
import io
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
import zipfile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tutor
import updates
import updater

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR

SHA = "9fa4" * 10
OTHER_SHA = "1234" * 10
MARKER = {"version": "1.5.3.1", "channel": "preview", "date": "2026-12-16", "notes": ["Снимки и голос."],
          "releases": [{"version":"1.5.3.1","notes":["Снимки и голос."]},
                       {"version":"1.5.3","notes":["Эта версия была установлена"]}]}


def build_fixture():
    fixture = io.BytesIO()
    with zipfile.ZipFile(fixture, "w") as z:
        for name in (*updates.NEEDED, "requirements.txt"):
            if name != "version.json":
                z.writestr("repetitor-test/" + name, (ROOT / name).read_bytes())
        z.writestr("repetitor-test/version.json", json.dumps(MARKER))
        # Этот файл даже из архива правильного канала копировать нельзя.
        z.writestr("repetitor-test/update_channel.json", '{"channel":"stable"}')
        z.writestr("repetitor-test/config.json", '{"api_key":"wrong-fixture"}')
    return fixture.getvalue()


class Response:
    def __init__(self, status, body=b""):
        self.status_code = status
        self.content = body
        self.headers = {"content-length": str(len(body))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, n):
        for i in range(0, len(self.content), n):
            yield self.content[i:i + n]


class GitHub:
    def __init__(self, payload):
        self.payload = payload
        self.urls = []
        self.remote_sha = SHA
        self.hang_main = False
        self.main_entered, self.main_continue = threading.Event(), threading.Event()
        self.downloading, self.download_continue = threading.Event(), threading.Event()

    def get(self, url, **kw):
        self.urls.append(url)
        if url.endswith("?ref=main"):
            if self.hang_main:
                self.main_entered.set()
                assert self.main_continue.wait(8)
                return Response(200, b'{"version":"1.5.4","notes":[]}')
            return Response(200, b'{"version":"1.5.3","notes":[]}')
        if url.endswith("?ref=preview"):
            return Response(HTTPStatus.FORBIDDEN)
        if url.endswith("/preview/version.json"):
            return Response(200, json.dumps(MARKER | {"commit": self.remote_sha}).encode())
        if url == f"https://codeload.github.com/{updates.DEFAULT_REPO}/zip/{SHA}":
            self.downloading.set()
            assert self.download_continue.wait(8)
            return Response(200, self.payload)
        raise AssertionError("Unexpected URL: " + url)


class Window:
    def __init__(self):
        self.events = SimpleQueue()

    def evaluate_js(self, code):
        self.events.put(code)


def verify(page, base, payload, exact):
    boot, stable = base / "bootstrap", base / "ordinary"
    stable.mkdir()
    start_version = json.dumps({"version": "1.5.3", "notes": []})
    (stable / "version.json").write_text(start_version, "utf-8")
    boot.mkdir()
    shutil.copytree(ROOT / "ui", boot / "ui", ignore=shutil.ignore_patterns("tmp", "bg"))
    (boot / "ui" / "tmp").mkdir()
    (boot / "version.json").write_text(start_version, "utf-8")
    for name in ("requirements.txt", "tutor.py"):
        shutil.copy2(ROOT / name, boot / name)
    config = boot / "config.json"
    config.write_text('{"api_key":"fake-unique-test-key","voice_enabled":false,"update_check":false}', "utf-8")
    state = boot / "state.json"
    state.write_text('{"height":730}', "utf-8")
    (boot / "history").mkdir()
    (boot / "history" / "keep-fixture.txt").write_text("мой тестовый разговор", "utf-8")
    start_bytes = config.read_bytes()
    launched, restarted, checked = [], [], []
    closed = threading.Event()
    github = GitHub(payload)

    real_check, real_download, real_launch = updates.check, updates.download, updates.launch_installer

    def launch(root, app_dir):
        assert root.is_relative_to(updates.staging_for(boot)) and app_dir == boot
        with patch.object(updates, "IS_WINDOWS", False):
            real_launch(root, app_dir, pid=8080, popen=lambda args, **kw: checked.append(args))
        with patch.object(updater, "LOG", None):
            ok = updater.update(root, app_dir, 8080, "python", "python",
                                run=lambda a, **k: (_ for _ in ()).throw(AssertionError("pip must not run")),
                                popen=lambda a, **k: restarted.append(a),
                                wait=lambda pid, t=60: pid == 8080)
        assert ok
        launched.append(root)

    with patch.multiple(tutor, APP_DIR=boot, UI_DIR=boot / "ui", TMP_DIR=boot / "ui" / "tmp",
                        CONFIG_PATH=config, STATE_PATH=state, HISTORY_DIR=boot / "history",
                        JOURNALS_DIR=boot / "journals", USAGE_PATH=boot / "usage.json"), \
            patch.multiple(updates,
                           check=lambda cfg, **kw: real_check(cfg, **kw, get=github.get),
                           download=lambda *a, **kw: real_download(*a, **kw, get=github.get),
                           launch_installer=launch,
                           STAGING=base / "shared_staging", IS_WINDOWS=False), \
            patch.object(updates, "take_result", side_effect=lambda: take_result(boot / "update_result.json")):
        app = tutor.Api()
        assert updates.staging_for(stable) != updates.staging_for(boot)
        original = app._window = Window()
        app._started.set()
        app._drop_hooked = True
        app._close_for_update = closed.set
        allowed = ("ready", "get_settings", "update_check", "update_set_channel", "update_install", "theme_chrome")

        def bridge(_source, name, args):
            assert name in allowed, name
            return getattr(app, name)(*args)

        page.expose_binding("callRep", bridge)
        page.add_init_script("window.pywebview={api:Object.fromEntries(" + json.dumps(allowed) +
                             ".map(k=>[k,(...args)=>window.callRep(k,args)]))};")
        window_errors = []
        page.on("pageerror", lambda e: window_errors.append(str(e)))
        page.goto((boot / "ui" / "index.html").as_uri())
        page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")

        def wait(check, label):
            deadline = time.monotonic() + 7
            while time.monotonic() < deadline:
                while True:
                    try:
                        page.evaluate(original.events.get_nowait())
                    except Empty:
                        break
                if check():
                    return
                page.wait_for_timeout(35)
            raise AssertionError(label + " / " + str(window_errors) + " / " + str(github.urls))

        wait(lambda: page.is_visible("#set"), "first launch settings")
        assert page.input_value("#sUpdChannel") == "stable"
        assert not (boot / updates.CHANNEL_FILE).exists()
        page.click("#sUpdCheck")
        wait(lambda: "нет версии новее 1.5.3" in page.locator("#updStatus").inner_text(), "stable manifest")
        assert github.urls == [f"https://api.github.com/repos/{updates.DEFAULT_REPO}/contents/version.json?ref=main"]
        assert not page.is_visible("#uchip")

        # Запоздавший результат фоновой проверки main не появляется после переключения.
        github.hang_main = True
        old = []
        worker = threading.Thread(target=lambda: old.append(app.update_check()), daemon=True)
        worker.start()
        assert github.main_entered.wait(4)
        page.select_option("#sUpdChannel", "preview")
        wait(lambda: "Выбран тестовый" in page.locator("#updStatus").inner_text(), "explicitly chose preview")
        assert updates.channel_of(boot) == "preview" and updates.channel_of(stable) == "stable"
        github.main_continue.set()
        worker.join(3)
        assert old == [{"stale": True}], old
        assert app.update_install(1).get("recheck")
        assert not page.is_visible("#uchip")
        page.click("#sUpdCheck")
        wait(lambda: "тестовая версия 1.5.3.1" in page.locator("#updStatus").inner_text(), "preview manifest")
        assert github.urls[-2:] == [
            f"https://api.github.com/repos/{updates.DEFAULT_REPO}/contents/version.json?ref=preview",
            f"https://raw.githubusercontent.com/{updates.DEFAULT_REPO}/preview/version.json"]
        assert app.update_install(app._update_seen["offer_id"])["error"].endswith("Windows.")
        # На Linux тестируем общий код до запуска установщика, не Win32 API.
        updates.IS_WINDOWS = True
        page.click("#sClose")
        page.evaluate("window.savedOfferForNotesTest = U.info")
        page.evaluate("""showUpdate({version:'1.5.3.4', current:'1.5.3',channel:'preview',
            releases:[{version:'1.5.3.4',notes:['Первое изменение']},
                      {version:'1.5.3.2',notes:['Второе изменение <img src=x>']} ]})""")
        assert page.is_visible("#uNotes")
        page.click("#uNotes")
        md = page.locator(".msg.ai .md").last
        assert md.locator("h3").all_text_contents() == ["Версия 1.5.3.4", "Версия 1.5.3.2"]
        assert "1.5.3 → 1.5.3.4" in md.inner_text() and md.locator("img").count() == 0

        page.evaluate("showUpdate(window.savedOfferForNotesTest)")
        assert "тестовая версия 1.5.3.1" in page.locator("#uText").inner_text().replace("\u00a0", " ")
        page.click("#uGo")
        assert "Установить тестовую версию 1.5.3.1?" in page.locator("#uText").inner_text()
        assert not github.downloading.is_set()
        github.remote_sha = OTHER_SHA
        page.click("#uGo")
        assert github.downloading.wait(4)
        assert app.update_set_channel("stable").get("error")
        assert updates.channel_of(boot) == "preview"
        assert page.is_disabled("#sUpdChannel")
        github.download_continue.set()
        wait(closed.is_set, "installer handoff and close")
        assert len(launched) == 1 and len(checked) == 1
        assert checked[0][checked[0].index("--dst") + 1] == str(boot)
        assert restarted == [["python", str(boot / "tutor.py")]]
        assert github.urls[-1].endswith("/" + SHA) and all(OTHER_SHA not in u for u in github.urls)
        assert updates.local_info(boot)["version"] == "1.5.3.1"
        assert updates.local_info(stable)["version"] == "1.5.3"
        assert updates.local_info(boot)["channel"] == "preview"
        assert config.read_bytes() == start_bytes
        assert state.read_text("utf-8") == '{"height":730}'
        assert (boot / "history" / "keep-fixture.txt").read_text("utf-8") == "мой тестовый разговор"
        assert updates.channel_of(boot) == "preview"
        if exact:
            with zipfile.ZipFile(io.BytesIO(payload)) as z:
                for name in ("tutor.py", "core.py", "connections.py", "ui/index.html", "version.json"):
                    src = next(n for n in z.namelist() if n.partition("/")[2] == name)
                    assert (boot / name).read_bytes() == z.read(src), name
        again = tutor.Api()
        again._started.set()
        again._drop_hooked = True
        ready = again.ready()
        assert ready["version"] == "1.5.3.1" and ready["update_channel"] == "preview"
        assert ready["updated"]["to"] == "1.5.3.1"
        if not exact:
            assert [r["version"] for r in ready["updated"]["releases"]] == ["1.5.3.1"]
            page.evaluate("r => updated(r)", ready["updated"])
            md = page.locator(".msg.ai .md").last
            assert md.locator("h3").all_text_contents() == ["Версия 1.5.3.1"]
            assert "Снимки и голос." in md.inner_text() and "Эта версия" not in md.inner_text()
        assert again.update_set_channel("stable")["update_channel"] == "stable"
        github.hang_main = False
        result = again.update_check()
        assert result["current"] == "1.5.3.1" and result["channel"] == "stable" and not result["available"]
        assert not window_errors, window_errors


take_result = updates.take_result
path = os.environ.get("REPETITOR_TEST_PREVIEW_ZIP")
payload = Path(path).read_bytes() if path else build_fixture()
with tempfile.TemporaryDirectory(prefix="repetitor-update-ui-") as tmp, sync_playwright() as playwright:
    bin_path = os.environ.get("REPETITOR_TEST_BROWSER")
    opts = {"executable_path": bin_path} if bin_path else {}
    browser = playwright.chromium.launch(**opts)
    try:
        verify(browser.new_page(viewport={"width": 480, "height": 800}), Path(tmp), payload, bool(path))
    finally:
        browser.close()

print("fails: 0")
