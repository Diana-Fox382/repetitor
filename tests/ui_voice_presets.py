"""Проверка списка в Chromium и локального Api, без микрофона и Fish Audio."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import core
import tutor

VOICE_ID = "1a" * 16
FAKE_KEY = "fixture-fish-voice"
assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR

with tempfile.TemporaryDirectory(prefix="rep-voices-") as tmp, sync_playwright() as pw:
    root = Path(tmp)
    ui = root / "ui"
    shutil.copytree(ROOT / "ui", ui, ignore=shutil.ignore_patterns("tmp", "bg"))
    (ui / "tmp").mkdir()
    voices = root / "voices"
    voices.mkdir()
    oldfile = voices / "Voice.pth"
    oldfile.write_bytes(b"original voice")
    newfile = root / oldfile.name
    newfile.write_bytes(b"another voice")
    conf = root / "config.json"
    core.save_config(conf, {"base_url": "https://example.invalid/v1", "api_key": "fixture-api",
                            "model": "vision", "rvc_model": "Voice.pth", "rvc_pitch": 3, "voice_hotkey": "F11",
                            "voice_auto_send": False, "update_check": False, "voice_enabled": True,
                            "stt_model":"cpu", "voice_reply":"full"})
    opts = {"executable_path": os.environ["REPETITOR_TEST_BROWSER"]} if os.environ.get("REPETITOR_TEST_BROWSER") else {}
    with patch.multiple(tutor, CONFIG_PATH=conf, HISTORY_DIR=root / "history", JOURNALS_DIR=root / "journals",
                        TMP_DIR=ui / "tmp", UI_DIR=ui, USAGE_PATH=root / "usage.json"), \
         patch.object(tutor.voice, "VOICES_DIR", voices), patch.object(tutor.updates, "take_result", return_value=None):
        app = tutor.Api()
        app._started.set()
        app._drop_hooked = True
        b = pw.chromium.launch(**opts)
        page = b.new_page(viewport={"width": 450, "height": 820})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        allowed = {"ready", "get_settings", "save_settings", "theme_chrome", "voice_preset_save", "voice_preset_select", "teacher_voice_set"}
        def call(_src, name, args):
            assert name in allowed, name
            return getattr(app, name)(*args)
        page.expose_binding("callRep", call)
        page.add_init_script("window.pywebview={api:Object.fromEntries(" + json.dumps(list(allowed)) +
                             ".map(k=>[k,(...args)=>window.callRep(k,args)]))};")
        page.goto((ui / "index.html").as_uri())
        page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        def l(i): return page.locator("#" + i)
        l("bSet").click()
        expect(l("vPreset").locator("option")).to_have_count(1)
        expect(l("vPresetName")).to_have_value("Мой голос")
        expect(l("vModel")).to_have_value("Voice.pth")
        l("vPresetAdd").click()
        l("vPresetName").fill("Новый черновик")
        l("vPitch").fill("-4")
        l("vTest").click()
        expect(l("vPresetStatus")).to_contain_text("Сначала сохрани")
        assert app._cfg["rvc_pitch"] == 3
        l("vPresetUndo").click()
        expect(l("vPitch")).to_have_value("3")
        l("vPresetAdd").click()
        l("vPresetName").fill("Мягкий диктор")
        l("vModel").select_option("")
        l("vSpk").select_option("kseniya")
        l("vPresetSave").click()
        expect(l("vPresetStatus")).to_have_text("Голос сохранён и выбран.")
        l("vPresetAdd").click()
        l("vPresetName").fill("Голос персонажа")
        l("vEngine").select_option("fish")
        l("vFishKey").fill(FAKE_KEY)
        l("vFishVoice").fill("https://fish.audio/m/" + VOICE_ID + "/")
        l("vFishModel").select_option("s2.1-pro-free")
        l("vFishPitch").fill("-3")
        l("vFishSpeed").fill("0.85")
        l("vPresetSave").click()
        expect(l("vPresetStatus")).to_have_text("Голос сохранён и выбран.")
        expect(l("vPreset").locator("option")).to_have_count(3)
        l("vPreset").select_option(label="Мой голос")
        expect(l("vFishPitch")).to_have_value("0")
        expect(l("vFishModel")).to_have_value("s3-pro-free")
        l("vPreset").select_option(label="Голос персонажа")
        expect(l("vFishPitch")).to_have_value("-3")
        expect(l("vFishSpeed")).to_have_value("0.85")
        expect(l("vFishModel")).to_have_value("s2.1-pro-free")
        expect(l("vFishVoice")).to_have_value(VOICE_ID)
        expect(l("vHot")).to_have_value("F11")
        expect(l("vAuto")).not_to_be_checked()
        l("vPreset").select_option(label="Мой голос")
        expect(l("vModel")).to_have_value("Voice.pth")
        expect(l("vPitch")).to_have_value("3")
        l("vPreset").select_option(label="Мягкий диктор")
        expect(l("vSpk")).to_have_value("kseniya")
        expect(l("vModel")).to_have_value("")
        expect(l("vTeacherSoft")).to_have_value("")
        l("vTeacherSoft").select_option(label="Голос персонажа")
        expect(l("teacherVoiceStatus")).to_have_text("Голос учителя сохранён.")
        l("vTeacherStrict").select_option(label="Мой голос")
        expect(l("vTeacherStrict")).to_have_value("original-voice")
        assert app._cfg["tts_speaker"] == "kseniya" and app._cfg["tts_engine"] == "silero"
        l("vTeacherStrict").select_option(label="Общий голос")
        expect(l("vTeacherStrict")).to_have_value("")
        assert "strict" not in app._cfg["teacher_voices"]
        reloaded = tutor.Api()
        reloaded._auto_pick_voice()
        assert not reloaded._cfg["rvc_model"]
        assert reloaded._cfg["fish_api_key"] == FAKE_KEY
        assert FAKE_KEY not in json.dumps(reloaded._cfg["voice_presets"])
        assert reloaded._cfg["stt_model"] == "cpu" and reloaded._cfg["voice_reply"] == "full"
        before = conf.read_bytes()
        with patch.object(tutor.core, "save_config", side_effect=OSError):
            assert app.voice_preset_select("original-voice").get("error")
        assert conf.read_bytes() == before and app._cfg["tts_speaker"] == "kseniya"
        with patch.object(app, "_window") as window:
            window.create_file_dialog.return_value = [str(newfile)]
            assert app.pick_voice_file("model")["name"] == "Voice (2).pth"
        assert oldfile.read_bytes() == b"original voice" and (voices / "Voice (2).pth").read_bytes() == b"another voice"
        assert reloaded.get_settings()["voice_presets"]["teachers"] == {"soft": l("vTeacherSoft").input_value()}
        assert app.teacher_voice_set("unknown", "original-voice").get("error")
        assert app.teacher_voice_set("strict", "unknown").get("error")
        before = conf.read_bytes()
        with patch.object(tutor.core, "save_config", side_effect=OSError):
            assert app.teacher_voice_set("strict", "original-voice").get("error")
        assert "strict" not in app._cfg["teacher_voices"] and conf.read_bytes() == before

        class Engine:
            speaking = False
            def __init__(self):
                self.state = "error"
                self.signature = ("silero", "kseniya", "")
                self.said = []
            def apply(self, cfg):
                self.signature = (cfg["tts_engine"], cfg["tts_speaker"], cfg["fish_voice"])
                self.state = "loading" if cfg["tts_engine"] == "fish" else "ready"
                assert cfg["fish_api_key"] == FAKE_KEY
                assert cfg["voice_hotkey"] == "F11"
            def status(self):
                return {"state": self.state, "can_listen": True}
            def wake(self, what="speak"):
                return True
            def close(self):
                pass
            def can_speak(self):
                return self.state == "ready"
            def loading(self):
                return self.state == "loading"
            def say(self, text):
                self.said.append((self.signature, text))
            def stop_speaking(self):
                pass
            def record(self, stop):
                return None

        engine = app._voice = Engine()
        def ask(cfg, system, turns, delta, *_args, **_kwargs):
            delta("Это вымышленная проверка голоса.")
            return "Это вымышленная проверка голоса.", False
        def wait_until(condition):
            end = time.monotonic() + 3
            while not condition() and time.monotonic() < end:
                time.sleep(0.02)
            assert condition()
        def answer(role):
            r = app.send("Вымышленный вопрос", [], role)
            assert r.get("ok"), r
            wait_until(lambda: app._conv.snapshot()[-1].role == "assistant" and not app._busy)
            return app._conv.snapshot()[-1]

        with patch.object(tutor.core, "ask", side_effect=ask):
            # A broken prior engine does not block switching to a different teacher.
            t = answer("soft")
            assert engine.signature == ("fish","kseniya",VOICE_ID)
            assert not engine.said
            engine.state = "ready"
            wait_until(lambda: bool(engine.said))
            assert t.review == "soft" and engine.said[-1][0][0] == "fish"
            default = answer(None)
            assert default.review is None and engine.said[-1][0] == ("silero","kseniya","")
            # Replay uses the answer's teacher, not today's selected role.
            assert app.speak_turn(t.id).get("ok")
            engine.state = "ready"
            wait_until(lambda: engine.said[-1][0][0] == "fish")
            answer(None)
            count = len(engine.said)
            for cancel in (app.stop, app.stop_speaking, lambda: app.set_muted(True), app._listen_flow):
                answer("soft")
                cancel()
                engine.state = "ready"
                time.sleep(0.19)
                assert len(engine.said) == count
                app._cfg["voice_muted"] = False
                answer(None)
                count = len(engine.said)
        assert app._cfg["tts_engine"] == "silero" and app._cfg["tts_speaker"] == "kseniya"
        assert not errors, errors
        b.close()

print("PASS named voice list, migration, safe import, teacher bindings, default fallback, replay, and cancellation.")
