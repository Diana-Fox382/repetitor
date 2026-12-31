"""Голос отдельным процессом (voicehost.py): спит, пока не нужен, просыпается, загружает только нужное, засыпает и переживает сбои.

Процесс настоящий, соединение настоящее, поддельные только модели и динамики: вместо звука они пишут в файл, что произошло."""
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_voicehost_test"
shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir()
for name in ("voice.py", "voicehost.py", "child.py", "core.py", "voice_presets.py", "connections.py", "openrouter_catalog.py", "ddtokens_catalog.py"):
    if (SRC / name).exists():
        shutil.copy2(SRC / name, WORK / name)
sys.path.insert(0, str(WORK))
import numpy as np  # noqa: E402

import child  # noqa: E402
import voice  # noqa: E402
import voicehost  # noqa: E402

fails = 0
LOG, FAIL = WORK / "happened.txt", WORK / "fail.txt"


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


def wait_for(pred, timeout=15):
    end = time.monotonic() + timeout
    while not pred() and time.monotonic() < end:
        time.sleep(.01)
    return bool(pred())


# тот же процесс голоса, только модели и динамики поддельные
(WORK / "fake.py").write_text('''
import os, sys, time
from pathlib import Path
import numpy as np
import voice, voicehost
HERE = Path(__file__).parent
def note(text):
    with open(HERE / "happened.txt", "a", encoding="utf-8") as f: f.write(text + "\\n")
def bad(what):
    p = HERE / "fail.txt"
    return p.exists() and what in p.read_text("utf-8")
class TTS:
    SR = 48000
    def __init__(self, speaker="aidar", device="auto"): self.speaker, self.device, self.speakers = speaker, "cpu", ["aidar", "eugene"]
    def load(self, on_note=None):
        print("a library prints whatever it likes", flush=True)
        time.sleep(.2); note("load tts")
        if bad("tts"): raise RuntimeError("нет сети")
    def set_speaker(self, name): self.speaker = name
    def synth(self, text): return np.full(480, .1, np.float32)
class RVC:
    def __init__(self, path, *a, **k): self.model_path, self.on_gpu = Path(path), True
    def load(self, on_note=None): time.sleep(.1); note("load rvc")
    def configure(self, *a): note("rvc conf")
    def convert(self, audio, sr): return audio, 40000
class STT:
    def __init__(self, choice="auto"): pass
    def load(self, on_note=None):
        time.sleep(.4); note("load stt")
        if bad("stt"): raise RuntimeError("видеокарта занята")
        return "fake, видеокарта"
    def transcribe(self, audio, prompt=None):
        if bad("crash"): os._exit(3)
        return f"{len(audio)} {float(np.abs(audio).max()):.2f} {'Photoshop' in prompt}"
class Fish:
    SR = 44100
    def __init__(self, key, voice_id, model="m", speed=1, url=None, pitch=0): self.voice_id, self.model, self.speed, self.pitch = voice.fish_voice_id(voice_id), model, speed, pitch
    def load(self, on_note=None):
        note("load fish")
        if bad("fish"): raise voice.FishError("ключ не подошёл")
    def synth(self, text):
        if bad("fish"): raise voice.FishError("сервер перегружен")
        return np.full(441, .1, np.float32)
    def sample(self, text, pitch, speed): note(f"sample {pitch} {speed}"); return np.full(441, .1, np.float32)
class Out:
    def play(self, audio, sr, should_stop):
        note(f"play {sr}")
        end = time.monotonic() + (1.2 if bad("long") else .05)
        while time.monotonic() < end and not should_stop(): time.sleep(.01)
    def abort(self): pass
    def close(self): pass
voice.SileroTTS, voice.RVCConverter, voice.Transcriber, voice.FishTTS, voice.SoundOut = TTS, RVC, STT, Fish, Out
voice.missing_packages = lambda groups=None: []
voicehost.serve()
''', "utf-8")
voice.missing_packages = lambda groups=None: []
voice.VOICES_DIR.mkdir(exist_ok=True)
(voice.VOICES_DIR / "ivan.pth").write_bytes(b"x")
CFG = {"voice_enabled": True, "tts_engine": "silero", "rvc_model": "ivan.pth", "program": "photoshop"}
FISH = {"voice_enabled": True, "tts_engine": "fish", "fish_api_key": "k", "fish_voice": "a" * 32, "program": "free"}
hosts, seen = [], []


class Lines(logging.Handler):
    def emit(self, r):
        seen.append(r.getMessage())


logging.getLogger("voice").addHandler(Lines())
logging.getLogger("voice").setLevel(logging.INFO)


def host(cfg, **k):
    """Голос с журналом того, что пришло в окно."""
    for p in (LOG, FAIL):
        p.unlink(missing_ok=True)
    h = voicehost.VoiceHost(cfg, command=[sys.executable, str(WORK / "fake.py")], **k)
    h.states, h.spoke, h.heard = [], [], []
    h.on_status, h.on_speaking, h.on_sentence = (lambda s: h.states.append(s["state"])), h.spoke.append, h.heard.append
    hosts.append(h)
    return h


def happened():
    return LOG.read_text("utf-8").split("\n")[:-1] if LOG.exists() else []


def dead(p):
    return wait_for(lambda: p.poll() is not None, 5)


# ---------------------------------------------------------------- спит и просыпается
h = host(CFG)
h.start()
st = h.status()
check("the window opens: the voice sleeps, there is no process", h._link is None and st["state"] == "sleep" and h.states == ["sleep"] and happened() == [])
check("asleep, but one can already ask by voice", st["can_listen"] and not st["can_speak"] and not h.loading() and not h.speaking)
h.say("в пустоту")
h.stop_speaking()
check("asleep: nothing to say with and nothing to stop", h._link is None and not h.speaking and not h.try_fish("а", 0, 1))
check("wake", h.wake("speak") and h.loading() and h.status()["state"] == "loading" and not h.can_speak())
p = h._link.p
h.wake("speak")
check("woken twice: one process", h._link.p is p)
check("it gets ready by itself", wait_for(h.can_speak) and h.status()["state"] == "ready" and h.status()["rvc"] == "ivan.pth" and h.status()["rvc_gpu"], str(h.status()))
check("only what is needed to speak is loaded, no speech recognition", happened() == ["load tts", "load rvc"], str(happened()))
h.say("Первая фраза.")
h.say("Вторая фраза.")
check("speaking at once, before the process answers", h.speaking)
check("both phrases are played with the chosen voice", wait_for(lambda: happened().count("play 40000") == 2) and h.heard == ["Первая фраза.", "Вторая фраза."], str((happened(), h.heard)))
check("the window hears when speech starts and ends", wait_for(lambda: not h.speaking) and h.spoke[0] is True and h.spoke[-1] is False, str(h.spoke))
check("what libraries print does not break the connection", b"a library prints" in child.CONSOLE.read_bytes())

# ---------------------------------------------------------------- вопрос голосом
sound = np.linspace(-.5, .5, 16000, dtype=np.float32)
check("a question: recognition loads now and gets the same sound and the words of the program", h.transcribe(sound) == "16000 0.50 True" and "load stt" in happened(), str(happened()))
check("in the same process", h._link.p is p and h.status()["stt"] == "fake, видеокарта" and h.status()["can_listen"])
FAIL.write_text("long", "utf-8")
h.say("Очень длинная фраза.")
wait_for(lambda: happened()[-1] == "play 40000")
at = time.monotonic()
h.stop_speaking()
check("«Тише»: silent at once", not h.speaking and wait_for(lambda: h.spoke[-1] is False) and time.monotonic() - at < .8)
FAIL.unlink()

# ---------------------------------------------------------------- настройки на ходу
h.apply(dict(CFG, rvc_pitch=2))
check("a new pitch: too early to speak until the process knows about it", h.loading() and not h.can_speak() or happened()[-1] == "rvc conf")
check("applied without loading again", wait_for(h.can_speak) and happened()[-1] == "rvc conf" and happened().count("load tts") == 1, str(happened()))
n = len(happened())
h.apply(dict(CFG, rvc_pitch=2, voice_hotkey="F11"))
time.sleep(.1)
check("a setting that is not about the voice does not bother it", len(happened()) == n and h.can_speak())
h.apply(dict(CFG, voice_enabled=False))
check("switched off: the process is gone", dead(p) and h.status()["state"] == "off" and not h.can_listen() and not h.wake("speak"))
h.apply(CFG)
check("switched on again: asleep, ready to wake", h.status()["state"] == "sleep" and h._link is None and h.can_listen())

# ---------------------------------------------------------------- засыпает сам
h = host(CFG, idle=.6)
h.wake("speak")
p = h._link.p
wait_for(h.can_speak)
for _ in range(5):
    h.say("Ещё.")
    time.sleep(.2)
check("while it speaks, it does not sleep", h._link and h._link.p is p)
check("nothing to do: asleep, the process is over, the memory is free", wait_for(lambda: h._link is None, 5) and dead(p) and h.states[-1] == "sleep")
check("what is known about the voice stays for the settings", h.status()["rvc"] == "ivan.pth" and h.status()["stt"] == "" and not h.status()["can_speak"])
check("and it wakes again", h.wake("speak") and wait_for(h.can_speak) and h._link.p is not p)
h.close()
h = host(dict(CFG, voice_keep=True), idle=.3)
h.start()
p = h._link.p
check("«держать наготове»: loads everything with the window", wait_for(lambda: "load stt" in happened() and h.can_speak()) and h.can_listen())
time.sleep(1)
check("and does not sleep", h._link and h._link.p is p and h.can_speak())
h.apply(CFG)
check("no longer kept: sleeps when idle", wait_for(lambda: h._link is None, 5) and dead(p))
h.apply(dict(CFG, voice_keep=True))
check("kept again: wakes at once", h._link is not None)
h.close()
check("the window closes: the process too, silently", h._link is None and h.states[-1] != "off")

# ---------------------------------------------------------------- Fish Audio: почти без памяти
h = host(FISH, idle=.8)
h.wake("speak")
check("Fish Audio: nothing else is loaded", wait_for(h.can_speak) and happened() == ["load fish"] and h.status()["fish"] == "a" * 32, str(happened()))
check("a sample with another pitch", h.try_fish("Проба.", -2, .9) and wait_for(lambda: "play 44100" in happened()) and "sample -2 0.9" in happened(), str(happened()))
FAIL.write_text("fish", "utf-8")
h.say("Сервер не отвечает.")
check("the server is down: the spare voice is loaded now and says it", wait_for(lambda: "play 48000" in happened()) and happened().count("load tts") == 1, str(happened()))
check("and the settings explain it", wait_for(lambda: "перегружен" in h.status()["fish_error"]) and "Silero" in h.status()["fish_error"], h.status()["fish_error"])
FAIL.unlink()
h.close()
h = host(FISH, idle=.8)
FAIL.write_text("fish", "utf-8")
h.wake("speak")
check("a wrong key: the spare voice, with the reason", wait_for(h.can_speak) and "ключ" in h.status()["fish_error"] and happened() == ["load fish", "load tts"], str((happened(), h.status()["fish_error"])))
h.close()
h = host(FISH, idle=2.4)
h.pause = .3
h.transcribe(sound)
p, end = h._link.p, time.monotonic() + 8
h.wake("speak")
wait_for(h.can_speak)
while h._link and h._link.p is p and time.monotonic() < end:
    h.say("Ответ.")                                  # говорит часто, а вопросов голосом давно нет
    for _ in range(80):
        time.sleep(.01)
        if not h._link:
            break
check("answers go on, but nobody asks by voice: heavy recognition is not kept for them", (h._link is None or h._link.p is not p) and dead(p))
h.close()

# ---------------------------------------------------------------- сбои
h = host(CFG)
FAIL.write_text("stt", "utf-8")
try:
    h.transcribe(sound)
    check("recognition did not load: an error", False)
except RuntimeError as e:
    check("recognition did not load: the reason reaches the window", "видеокарта занята" in str(e), str(e))
check("the settings know it too", not h.status()["can_listen"] and "видеокарта занята" in h.status()["stt"], str(h.status()))
FAIL.unlink()
h.wake("listen")
check("asked again: tries again", h.loading() and h.transcribe(sound).startswith("16000") and h.status()["can_listen"])
FAIL.write_text("crash", "utf-8")
p = h._link.p
try:
    h.transcribe(sound)
    check("the process crashed: an error", False)
except RuntimeError as e:
    check("the process crashed: the window is alive and knows", "закрылся" in str(e) and dead(p) and h.status()["state"] == "error" and h.can_listen(), str(e))
check("and it is in the log", any("ended by itself, code 3" in x for x in seen), str(seen[-3:]))
FAIL.unlink()
check("next time it starts anew", h.transcribe(sound).startswith("16000") and h.status()["state"] == "ready")
h._link.p.kill()
wait_for(lambda: h._link is None)
h._broken_at -= voicehost.SULK
check("later answers may wake it again", h.status()["state"] == "sleep" and h.status()["note"])
h.close()
h = host(CFG)
h.command = [sys.executable, "-c", "import sys; sys.exit(5)"]
h.wake("speak")
check("it cannot even start: said so, not waited for", wait_for(lambda: h.status()["state"] == "error", 8) and not h.loading())
h.command = [sys.executable, "-c", "import os, socket, time; p = int(os.environ['REPETITOR_VOICE_LINK'].split(':')[0]); s = socket.create_connection(('127.0.0.1', p)); s.sendall(b'{\"token\": \"guess\"}\\n'); time.sleep(1)"]
h.wake("speak")
check("a stranger without the password is not let in", wait_for(lambda: h.status()["state"] == "error", 8) and not h.can_speak())

# ---------------------------------------------------------------- окно закрылось само
h = host(CFG)
h.wake("speak")
wait_for(h.can_speak)
p = h._link.p
h._link._conn.shutdown(2)
check("the window is gone: the voice does not stay behind", dead(p))
voice.missing_packages = lambda groups=None: ["torch"]
h = host(CFG)
check("not installed: no attempts to start", h.status()["state"] == "missing" and not h.wake("speak") and not h.can_listen() and h._link is None)
for x in hosts:
    x.close()
code = "import sys; sys.path.insert(0, %r); import voice, voicehost; print('numpy' in sys.modules, 'torch' in sys.modules)" % str(WORK)
import subprocess  # noqa: E402
check("the window does not load numpy just in case", subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.split() == ["False", "False"])

print("\nfails:", fails)
sys.exit(1 if fails else 0)
