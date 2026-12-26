"""Проверка озвучки через Fish Audio: разбор WAV, запросы к API (поддельный сервер),
переключение движков, запасной голос Silero и настройки в окне."""
import io
import json
import shutil
import struct
import tempfile
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import soundfile as sf

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_fish_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log", ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))
import voice  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


def wait_for(pred, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def wav16(x, sr, ch=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        data = np.clip(x, -1, 1)
        w.writeframes((data * 32767).astype("<i2").tobytes())
    return buf.getvalue()


# ------------------------------------------------------------------ ID голоса
ID = "0123456789abcdef0123456789abcdef"
check("id from link", voice.fish_voice_id(f"https://fish.audio/m/{ID}") == ID)
check("id from localized link", voice.fish_voice_id(f"https://fish.audio/ru/m/{ID.upper()}/?x=1") == ID)
check("raw id", voice.fish_voice_id(ID) == ID)
check("garbage -> empty", voice.fish_voice_id("https://fish.audio/m/ivan") == "")

# ------------------------------------------------------------------ WAV
t = np.arange(24000) / 24000
tone = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
x, sr = voice.parse_wav(wav16(tone, 24000))
check("wav 16-bit mono", sr == 24000 and len(x) == 24000 and abs(np.abs(x).max() - 0.5) < 0.01)
st = np.stack([tone, tone * 0.5], 1).reshape(-1)
x, sr = voice.parse_wav(wav16(st, 22050, ch=2))
check("wav stereo -> mono", sr == 22050 and len(x) == 24000 and abs(np.abs(x).max() - 0.375) < 0.01)
for sub, tol in (("FLOAT", 1e-6), ("PCM_24", 1e-4), ("PCM_32", 1e-6)):
    b = io.BytesIO()
    sf.write(b, tone, 44100, format="WAV", subtype=sub)
    x, sr = voice.parse_wav(b.getvalue())
    check(f"wav {sub}", sr == 44100 and len(x) == 24000 and np.abs(x - tone).max() < tol, str(np.abs(x - tone).max()))
streamed = bytearray(wav16(tone, 44100))
streamed[4:8] = struct.pack("<I", 0xFFFFFFFF)
data_pos = streamed.find(b"data")
streamed[data_pos + 4:data_pos + 8] = struct.pack("<I", 0xFFFFFFFF)
x, sr = voice.parse_wav(bytes(streamed))
check("streamed wav with unknown size", sr == 44100 and len(x) == 24000)
cut = wav16(tone, 44100)[:-1001]
x, sr = voice.parse_wav(cut)
check("truncated wav still readable", sr == 44100 and len(x) == 24000 - 501, str(len(x)))
try:
    voice.parse_wav(b"ID3\x04 not a wav at all")
    check("mp3 refused", False)
except ValueError:
    check("mp3 refused", True)

# ------------------------------------------------------------------ поддельный Fish Audio
REQS = []
MODE = {"status": 200, "delay": 0.0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
        REQS.append({"path": self.path, "auth": self.headers.get("Authorization"),
                     "model": self.headers.get("model"), "body": body})
        time.sleep(MODE["delay"])
        code = MODE["status"]
        if MODE.get("refuse") and self.headers.get("model") == MODE["refuse"]:
            code = 402
        if code != 200:
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": code, "message": "nope"}).encode())
            return
        n = int(24000 * 0.3 * max(1, len(body["text"]) / 10))
        audio = wav16((0.3 * np.sin(2 * np.pi * 220 * np.arange(n) / 24000)).astype(np.float32), 24000)
        self.send_response(200)
        self.send_header("content-type", "audio/wav")
        self.send_header("content-length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}/v1/tts"

f = voice.FishTTS("secret-key", f"https://fish.audio/m/{ID}", url=URL)
a = f.synth("Привет, это проверка.")
r = REQS[-1]
check("request: bearer key + free model", r["auth"] == "Bearer secret-key" and r["model"] == "s3-pro-free")
check("request: body", r["body"]["reference_id"] == ID and r["body"]["format"] == "wav"
      and r["body"]["sample_rate"] == 44100 and r["body"]["text"] == "Привет, это проверка." and "prosody" not in r["body"])
check("audio resampled to 44.1 kHz", abs(len(a) - int(24000 * 0.3 * 2.1) * 44100 / 24000) < 50, str(len(a)))


def hz(x, sr=44100):   # высота чистого тона
    x = x[len(x) // 5:-len(x) // 5]
    return sr * float(np.argmax(np.abs(np.fft.rfft(x * np.hanning(len(x)), 1 << 18)))) / (1 << 18)


tone = (0.3 * np.sin(2 * np.pi * 220 * np.arange(44100 * 2) / 44100)).astype(np.float32)
for pitch, speed in ((0, 0.8), (0, 1.3), (-4, 1), (5, 1), (-3.5, 0.85), (-12, 2), (12, 0.5)):
    y = voice.tune(tone, 44100, pitch, speed)
    level = np.sqrt(np.mean(y[4000:-4000] ** 2)) / np.sqrt(np.mean(tone ** 2))
    jump = np.abs(np.diff(y[4000:-4000])).max() / (0.3 * 2 * np.pi * 220 * 2 ** (pitch / 12) / 44100)
    check(f"tune {pitch:+} semitones, speed {speed}: pitch and length are independent, no clicks", abs(hz(y) / (220 * 2 ** (pitch / 12)) - 1) < 0.01
          and abs(len(y) / (len(tone) / speed) - 1) < 0.02 and 0.9 < level < 1.1 and jump < 1.3, (hz(y), len(y), level, jump))
check("no tuning: the sound is untouched", np.array_equal(voice.tune(tone, 44100, 0, 1), tone) and len(voice.tune(tone[:100], 44100, 0, 1.4)) == 100
      and len(voice.tune(np.zeros(0, np.float32), 44100, 3, 1.4)) == 0 and np.array_equal(voice.tune(tone, 44100, "x", None), tone))
f.speed, f.pitch = 1.3, -5
n = len(f.raw("Быстрее и ниже."))
y = f.synth("Быстрее и ниже.")
check("speed and pitch are made here: free models refuse any other speed", "prosody" not in REQS[-1]["body"] and abs(len(y) / (n / 1.3) - 1) < 0.02 and abs(hz(y) / (220 * 2 ** (-5 / 12)) - 1) < 0.02, (len(y), n, hz(y)))
n = len(REQS)
a, b = f.sample("Проба.", -5, 1), f.sample("Проба.", 0, 0.8)
check("a sample with other settings does not ask the server again", len(REQS) == n + 1 and hz(a) < hz(b) and len(b) > len(a))
for code, word in ((401, "ключ"), (402, "оплату"), (429, "лимит"), (503, "перегружен"), (500, "500")):
    MODE["status"] = code
    try:
        f.synth("x")
        check(f"http {code} explained", False)
    except voice.FishError as e:
        check(f"http {code} explained", word in str(e), str(e))
MODE["status"] = 200
# второе бесплатное имя, если первое сервер не принял
g = voice.FishTTS("k", ID, url=URL)
MODE["refuse"] = "s3-pro-free"
n = len(REQS)
g.synth("Проверка.")
check("free model fallback: second free name tried",
      [q["model"] for q in REQS[n:]] == ["s3-pro-free", "s2.1-pro-free"] and g.model == "s2.1-pro-free",
      str([q["model"] for q in REQS[n:]]))
n = len(REQS)
g.synth("Ещё.")
check("free model fallback remembered", [q["model"] for q in REQS[n:]] == ["s2.1-pro-free"])
MODE["refuse"] = None
MODE["status"] = 402
paid = voice.FishTTS("k", ID, model="s3-pro", url=URL)
n = len(REQS)
try:
    paid.synth("x")
    check("paid model: no fallback", False)
except voice.FishError as e:
    check("paid model: no fallback, and it is said that the balance is empty", len(REQS) == n + 1 and "платная" in str(e) and "балансе" in str(e), str(e))
both = voice.FishTTS("k", ID, url=URL)
n = len(REQS)
try:
    both.synth("x")
    check("both free names refused", False)
except voice.FishError as e:
    check("both free names refused", len(REQS) == n + 2 and both.model == "s3-pro-free" and "s3-pro-free" in str(e), str(e))
MODE["status"] = 200
dead = voice.FishTTS("k", ID, url="http://127.0.0.1:9/v1/tts")
try:
    dead.synth("x")
    check("no connection explained", False)
except voice.FishError as e:
    check("no connection explained", "нет связи" in str(e), str(e))
for args, word in ((("", ID), "ключ"), (("k", "ivan"), "ссылку")):
    try:
        voice.FishTTS(*args, url=URL).load()
        check(f"load refuses {word}", False)
    except voice.FishError as e:
        check(f"load refuses {word}", word in str(e), str(e))
n = len(REQS)
voice.FishTTS("k", ID, url=URL).load()
check("load makes a test request", len(REQS) == n + 1 and REQS[-1]["body"]["text"] == "Проверка.")

# ------------------------------------------------------------------ движок целиком
out_log = []


class FakeTTS:
    SR = 48000

    def __init__(self, speaker="aidar", device="auto"):
        self.speaker, self.device, self.speakers = speaker, "cpu", ["aidar", "eugene"]

    def load(self, on_note=None):
        pass

    def set_speaker(self, name):
        self.speaker = name

    def synth(self, text):
        return np.full(480, 0.1, np.float32)


class FakeSTT:
    def __init__(self, choice="auto"):
        pass

    def load(self, on_note=None):
        return "fake"

    def transcribe(self, audio):
        return "текст"


class FakeOut:
    def play(self, audio, sr, should_stop):
        out_log.append(sr)

    def abort(self):
        pass

    def close(self):
        pass


voice.SileroTTS, voice.Transcriber, voice.SoundOut = FakeTTS, FakeSTT, FakeOut
voice.missing_packages = lambda groups=None: []
voice.FishTTS.URL = URL
import core  # noqa: E402

cfg = dict(core.DEFAULTS, tts_engine="fish", fish_api_key="secret-key", fish_voice=f"https://fish.audio/m/{ID}")
eng = voice.VoiceEngine(cfg)
eng.start()
check("engine with fish loads", wait_for(lambda: not eng.loading() and eng.state == "ready" and eng.fish is not None))
s = eng.status()
check("status shows fish", s["engine"] == "fish" and s["fish"] == ID and s["can_speak"] and not s["fish_error"], json.dumps(s, ensure_ascii=False))
eng.say("Привет.")
check("speech goes through fish (44.1 kHz)", wait_for(lambda: out_log) and out_log[-1] == 44100, str(out_log))
out_log.clear()
n = len(REQS)
check("trying a pitch: said by fish, nothing is saved", eng.try_fish("Проба высоты.", -3, 0.9) and wait_for(lambda: out_log) and out_log[-1] == 44100
      and eng.fish.pitch == 0 and eng.cfg["fish_pitch"] == 0 and len(REQS) == n + 1)
eng.apply(dict(cfg, fish_pitch=-2.5, fish_speed=0.9))
check("saved pitch and speed work at once, without connecting again", not eng.loading() and (eng.fish.pitch, eng.fish.speed) == (-2.5, 0.9) and len(REQS) == n + 1)
eng.apply(cfg)
MODE["status"] = 503
wait_for(lambda: not eng.speaking)
out_log.clear()
eng.try_fish("Другая проба.", 1, 1)
check("a failed sample is silent: the spare voice is not what is being tuned", wait_for(lambda: eng.fish_error) and not out_log and "перегружен" in eng.fish_error, str(out_log))
out_log.clear()
n = len(REQS)
eng.say("Сервер упал.")
check("fish failure -> silero for this phrase", wait_for(lambda: out_log) and out_log[-1] == 48000, str(out_log))
check("failure explained in status", "перегружен" in eng.status()["fish_error"] and "Silero" in eng.status()["fish_error"])
out_log.clear()
eng.say("Ещё фраза.")
check("server left alone for a minute", wait_for(lambda: out_log) and out_log[-1] == 48000 and len(REQS) == n + 1, f"{out_log} {len(REQS) - n}")
MODE["status"] = 200
eng._fish_pause_until = 0
out_log.clear()
eng.say("Снова работает.")
check("fish back after the pause", wait_for(lambda: out_log) and out_log[-1] == 44100 and not eng.fish_error)
eng.apply(dict(cfg, tts_engine="silero"))
wait_for(lambda: not eng.loading())
out_log.clear()
eng.say("Теперь Silero.")
check("switch to silero", wait_for(lambda: out_log) and out_log[-1] == 48000 and eng.fish is None)
MODE["status"] = 401
eng.apply(dict(cfg, tts_engine="fish", fish_api_key="wrong"))
wait_for(lambda: not eng.loading())
check("bad key: silero keeps talking", eng.fish is None and "ключ" in eng.fish_error and eng.can_speak(), eng.fish_error)
MODE["status"] = 200
eng.apply(dict(cfg, fish_speed=0.8))
wait_for(lambda: not eng.loading())
check("fixed key reconnects", eng.fish is not None)

# ------------------------------------------------------------------ настройки в окне
(WORK / "config.json").write_text(json.dumps({"api_format": "openai", "base_url": "http://x/v1", "api_key": "k", "model": "m"}), "utf-8")
import tutor  # noqa: E402

api = tutor.Api()
r = api.save_settings({"tts_engine": "fish", "fish_api_key": "", "fish_voice": ID})
check("fish without key refused", "error" in r and "ключ" in r["error"], str(r))
r = api.save_settings({"tts_engine": "fish", "fish_api_key": "abc", "fish_voice": "https://fish.audio/m/nope"})
check("fish without voice link refused", "error" in r and "ссылк" in r["error"], str(r))
r = api.save_settings({"tts_engine": "fish", "fish_api_key": " abc ", "fish_voice": f"https://fish.audio/ru/m/{ID}"})
check("fish settings saved", "error" not in r and api._cfg["fish_voice"] == ID and api._cfg["fish_api_key"] == "abc", str(r))
saved = json.loads((WORK / "config.json").read_text("utf-8"))
check("persisted with id only", saved["tts_engine"] == "fish" and saved["fish_voice"] == ID)
gs = api.get_settings()
check("get_settings returns fish fields", gs["tts_engine"] == "fish" and gs["fish_voice"] == ID and gs["fish_api_key"] == "abc")
r = api.save_settings({"fish_model": "s2.1-pro-free", "fish_pitch": -3.5, "fish_speed": "0.85"})
check("model, pitch and speed are kept", [api._cfg[k] for k in ("fish_model", "fish_pitch", "fish_speed")] == ["s2.1-pro-free", -3.5, 0.85] and api.get_settings()["fish_pitch"] == -3.5, str(r))
api.save_settings({"fish_model": "<b>", "fish_pitch": 99, "fish_speed": "x"})
check("nonsense is not saved", [api._cfg[k] for k in ("fish_model", "fish_pitch", "fish_speed")] == ["s3-pro-free", 12, 1.0])
import voice_presets  # noqa: E402

old = voice_presets.load(dict(core.DEFAULTS, fish_speed=0.8, fish_model="s2.1-pro-free", active_voice_preset="a",
                              voice_presets=[{"id": "a", "name": "А"}, {"id": "b", "name": "Б", "fish_voice": ID}, {"id": "c", "name": "В", "fish_speed": 1.2}]))
check("voices saved before: the common speed and model stay with them", [(p["fish_speed"], p["fish_model"], p["fish_pitch"]) for p in old["voice_presets"]]
      == [(0.8, "s2.1-pro-free", 0.0), (0.8, "s2.1-pro-free", 0.0), (1.2, "s2.1-pro-free", 0.0)], old["voice_presets"])
check("no voice yet: trying says what to do", "error" in api.fish_try(0, 1))
r = api.save_settings({"tts_engine": "weird"})
check("unknown engine -> silero", api._cfg["tts_engine"] == "silero", str(r))

srv.shutdown()
print("\nfails:", fails)
sys.exit(1 if fails else 0)
