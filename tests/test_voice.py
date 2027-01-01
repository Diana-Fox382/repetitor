"""Проверка голосовой части без настоящих моделей, микрофона и динамиков.

torch, Silero, RVC и Whisper здесь заменены заглушками: проверяется вся логика
вокруг них (нарезка фраз, очередь озвучки, остановка, микрофон, настройки, склейка с окном).
"""
import base64
import io
import json
import shutil
import tempfile
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_voice_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log", ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))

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


# =====================================================================
print("--- speech_text")
import speech_text as st  # noqa: E402

n = st.normalize_for_tts
check("hotkeys spoken", n("Нажми Ctrl+Shift+V.") == "Нажми контрол шифт ви.", n("Нажми Ctrl+Shift+V."))
check("tool names", n("Возьми Width Tool.") == "Возьми видс тул.", n("Возьми Width Tool."))
check("units agree", n("Поставь 2 px и 5 px.") == "Поставь два пикселя и пять пикселей.", n("Поставь 2 px и 5 px."))
check("decimal units", "две целых пять десятых пункта" in n("Толщина 2,5 pt."), n("Толщина 2,5 pt."))
check("minutes and seconds are feminine", n("Отдохни 1 минуту.") == "Отдохни одну минуту." and n("Прошла 21 минута.") == "Прошла двадцать одна минута."
      and n("Ещё 2 минуты и 32 секунды.") == "Ещё две минуты и тридцать две секунды.", n("Ещё 2 минуты и 32 секунды."))
check("the rest of the numbers stay as they were", n("5 минут, 11 минут, 2 пикселя, 21 слой.") == "пять минут, одиннадцать минут, два пикселя, двадцать один слой.",
      n("5 минут, 11 минут, 2 пикселя, 21 слой."))
check("F-keys", "эф девять" in n("Нажми F9."), n("Нажми F9."))
check("plus sign spoken", "плюс" in n("Режим C++ и 2+2."), n("Режим C++ и 2+2."))
check("markdown stripped", n("**Важно:** `Object > Path`") == "Важно: обджект, пас", n("**Важно:** `Object > Path`"))
check("emoji dropped", n("Готово 😁✨") == "Готово", n("Готово 😁✨"))
check("hex colour dropped", n("Цвет #ff3b6b.") == "Цвет.", n("Цвет #ff3b6b."))
check("abbreviations", n("Кисти, профили и т.д.") == "Кисти, профили и так далее.", n("Кисти, профили и т.д."))
check("latin only -> empty", n("OK") == "окей" and n("```") == "" and n("123") == "сто двадцать три")
check("no latin left", not any("a" <= c.lower() <= "z" for c in n("Shape Builder, Pathfinder, Live Corners, zigzag, Quick.")))
check("list marker kept as one sentence", st.split_complete("1. Выдели линию.\n2. Нажми.", True)[0] == ["1. Выдели линию.", "2. Нажми."])
check("abbr no split", st.split_complete("Это, т. е. контур, и т.д. Дальше. Конец. ", True)[0] == ["Это, т. е. контур, и т.д. Дальше.", "Конец."])
long = "слово, " * 80
check("long phrase chunked", all(len(c) <= 200 for c in st.chunk_long(n(long))) and len(st.chunk_long(n(long))) > 1)


def stream(feeder, text, step):
    out = []
    for i in range(0, len(text), step):
        out += feeder.feed(text[i:i + step])
    return out + feeder.finish()


ANSWER = ("```speak\nСмотри, кончик круглый из-за Round Join. Поставь Miter Join, и он станет острым.\n```\n\n"
          "Подробно:\n\n1. Выдели линию.\n2. В панели **Stroke** выбери Miter Join.\n\n"
          "```overlay 1\n<circle cx='10' cy='10' r='5'/>\n```\nГотово.")
for step in (1, 3, 7, 50, 1000):
    got = stream(st.SpeechFeeder("short"), ANSWER, step)
    check(f"short mode reads speak block (step {step})",
          got == ["Смотри, кончик круглый из-за раунд джойн.", "Поставь майтер джойн, и он станет острым."], str(got))
got = stream(st.SpeechFeeder("full"), ANSWER, 4)
check("full mode reads text without speak and drawings",
      got == ["Подробно", "Выдели линию.", "В панели строук выбери майтер джойн.", "Готово."], str(got))
nospeak = "Кончик круглый из-за Round Join. Поставь Miter Join. Третья фраза. Четвёртая." + " Ещё текст." * 40
got = stream(st.SpeechFeeder("short"), nospeak, 9)
check("short mode without speak: first two sentences", got == ["Кончик круглый из-за раунд джойн.", "Поставь майтер джойн."], str(got))
got = stream(st.SpeechFeeder("short"), "Да, можно.", 2)
check("tiny answer spoken at the end", got == ["Да, можно."], str(got))
f = st.SpeechFeeder("short")
first = f.feed("```speak\nПервая фраза. Вто")
check("speaks before the block is finished", first == ["Первая фраза."], str(first))
check("off mode silent", stream(st.SpeechFeeder("off"), ANSWER, 5) == [])
check("unterminated speak block flushed", stream(st.SpeechFeeder("short"), "```speak\nОбрыв на полуслове", 4) == ["Обрыв на полуслове"])

import core  # noqa: E402

html = core.render_reply(ANSWER, [core.ImageRec("a", "tmp/a.png", "", "image/png", 100, 80, "x")])
check("speak block hidden in chat", "Смотри" not in html and "Подробно" in html and "annot" in html, html[:200])
check("unterminated speak hidden", core.render_reply("```speak\nбез конца", []).strip() == "")

# =====================================================================
print("--- микрофон")
import voice  # noqa: E402


def tone(sec, amp, sr=16000, f=220.0):
    t = np.arange(int(sec * sr)) / sr
    return (amp * np.sin(2 * np.pi * f * t)).astype(np.float32)


def noise(sec, amp, sr=16000, seed=1):
    return (np.random.default_rng(seed).standard_normal(int(sec * sr)) * amp).astype(np.float32)


def run_vad(signal, sr=16000, **kw):
    vad = voice.EnergyVAD(sr, **kw)
    frame = int(sr * 0.03)
    for i in range(0, len(signal), frame):
        r = vad.push(signal[i:i + frame])
        if r in ("end", "timeout", "max"):
            return r, vad, i
    return "eof", vad, len(signal)


sig = np.concatenate([noise(0.6, 0.002), tone(1.5, 0.1) + noise(1.5, 0.002), noise(2.0, 0.002)])
r, vad, pos = run_vad(sig)
check("vad: end after silence", r == "end" and vad.started, r)
check("vad: start time ~0.6s", abs(vad.start_t - 0.6) < 0.1, str(vad.start_t))
check("vad: ends ~1.2s after speech", abs(pos / 16000 - (2.1 + 1.2)) < 0.15, str(pos / 16000))
r, vad, _ = run_vad(noise(9, 0.002))
check("vad: timeout without speech", r == "timeout" and not vad.started, r)
r, vad, _ = run_vad(np.concatenate([tone(1.0, 0.08), noise(2, 0.001)]))
check("vad: speech right from the first frame", r == "end" and vad.started and vad.start_t < 0.05, f"{r} {vad.start_t}")
r, vad, _ = run_vad(np.concatenate([noise(0.5, 0.002), tone(0.05, 0.3), noise(9, 0.002)]))
check("vad: short click is not speech", r == "timeout", r)
r, vad, _ = run_vad(np.concatenate([noise(0.3, 0.002), tone(70, 0.1)]), max_s=5.0)
check("vad: max length", r == "max", r)


class FakeStream:
    def __init__(self, callback, signal, sr, block_s=0.03, speed=20.0):
        self.callback, self.signal, self.sr = callback, signal, sr
        self.block = int(sr * block_s)
        self.speed = speed
        self.stop = threading.Event()

    def __enter__(self):
        def run():
            for i in range(0, len(self.signal), self.block):
                if self.stop.is_set():
                    return
                chunk = self.signal[i:i + self.block].reshape(-1, 1)
                self.callback(chunk, len(chunk), None, None)
                time.sleep(self.block / self.sr / self.speed)
        self.t = threading.Thread(target=run, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.t.join(1)


rec = voice.Recorder()
audio = rec.record(threading.Event(), stream_factory=lambda cb: (FakeStream(cb, sig, 16000), 16000))
check("recorder trims to speech (+margins)", audio is not None and abs(len(audio) / 16000 - (1.5 + 0.3 + 0.45)) < 0.12,
      str(None if audio is None else len(audio) / 16000))
sig44 = np.concatenate([noise(0.5, 0.002, 44100), tone(1.0, 0.1, 44100), noise(2, 0.002, 44100)])
audio = rec.record(threading.Event(), stream_factory=lambda cb: (FakeStream(cb, sig44, 44100), 44100))
check("recorder resamples 44.1k -> 16k", audio is not None and abs(len(audio) / 16000 - 1.75) < 0.12,
      str(None if audio is None else len(audio) / 16000))
stop = threading.Event()
threading.Timer(0.08, stop.set).start()
long_sig = np.concatenate([noise(0.3, 0.002), tone(30, 0.1)])
audio = rec.record(stop, stream_factory=lambda cb: (FakeStream(cb, long_sig, 16000, speed=5.0), 16000))
check("manual stop returns what was said", audio is not None and 0.2 < len(audio) / 16000 < 3, str(None if audio is None else len(audio) / 16000))
try:
    rec.record(threading.Event(), stream_factory=lambda cb: (FakeStream(cb, np.zeros(16000 * 9, np.float32), 16000, speed=200), 16000))
    check("silent mic explained", False)
except RuntimeError as e:
    check("silent mic explained", "тишину" in str(e), str(e))
check("hallucination filter", voice.clean_transcript("Как сделать острый угол? Продолжение следует...") == "Как сделать острый угол?")
check("hallucination only -> empty", voice.clean_transcript("Субтитры сделал DimaTorzok") == "")

# =====================================================================
print("--- очередь озвучки")
played, states = [], []


def slow_synth(text):
    time.sleep(0.03)
    return np.ones(100, np.float32) * len(text), 1000


def fake_play(audio, sr, should_stop):
    for _ in range(10):
        if should_stop():
            played.append(("cut", int(audio[0])))
            return
        time.sleep(0.01)
    played.append(("ok", int(audio[0])))


sp = voice.Speaker(slow_synth, play=fake_play, on_state=states.append, gap_s=0)
for t in ("а", "бб", "ввв"):
    sp.say(t)
check("speaking flag on", sp.speaking)
check("all phrases played in order", sp.wait_idle(5) and played == [("ok", 1), ("ok", 2), ("ok", 3)], str(played))
check("state callbacks on/off once", states == [True, False], str(states))
played.clear()
states.clear()
for t in ("а", "бб", "ввв", "гггг", "ддддд"):
    sp.say(t)
wait_for(lambda: played or sp._pending < 5, 2)
time.sleep(0.05)
sp.stop()
time.sleep(0.4)
check("stop cuts the rest", len(played) <= 2 and not sp.speaking, str(played))
check("stop reports silence", states[-1] is False, str(states))
played.clear()
sp.say("ещё")
check("works again after stop", sp.wait_idle(3) and played == [("ok", 3)], str(played))


def broken_synth(text):
    if "плохо" in text:
        raise ValueError("boom")
    return np.ones(50, np.float32), 1000


played.clear()
sp2 = voice.Speaker(broken_synth, play=fake_play, gap_s=0)
sp2.say("плохо")
sp2.say("хорошо")
check("synth error skips one phrase", sp2.wait_idle(3) and len(played) == 1 and not sp2.speaking, str(played))

# фраза вот-вот зазвучит: по этому сигналу живые пометки показывают названный пункт
played.clear()
heard = []
sp3 = voice.Speaker(broken_synth, play=lambda a, sr, stop: played.append(("play", len(heard))),
                    gap_s=0, on_sentence=heard.append)
for t in ("Первое, кисть.", "плохо", "Второе, ручки."):
    sp3.say(t)
check("sentence callback before each played phrase, in order, skipped one not reported",
      sp3.wait_idle(3) and heard == ["Первое, кисть.", "Второе, ручки."] and played == [("play", 1), ("play", 2)],
      str((heard, played)))
sp4 = voice.Speaker(broken_synth, play=fake_play, gap_s=0, on_sentence=lambda t: 1 / 0)
sp4.say("хорошо")
check("broken sentence callback does not stop the voice", sp4.wait_idle(3) and not sp4.speaking)

print("--- голос «подробно»")
fd = st.SpeechFeeder("detail")
long_speak = "```speak\nПервое. Второе. Третье. Четвёртое. Пятое. Шестое.\n```\n\nТекст."
said = fd.feed(long_speak) + fd.finish()
check("«подробно» reads the whole speak block, all six phrases", len(said) == 6, str(said))
fd2 = st.SpeechFeeder("detail")
said2 = fd2.feed("Раз. Два. Три. Четыре. Пять. Шесть. Семь. " * 2 + "конец.") + fd2.finish()
check("«подробно» without a speak block: the first five phrases", len(said2) == 5, str(said2))
fs = st.SpeechFeeder("short")
check("«коротко» without a speak block: still two", len(fs.feed("Раз. Два. Три. Четыре. " * 20) + fs.finish()) == 2)

print("--- какие пункты называет голос")
check("ordinals in order", st.ordinals("Первое: выдели обводку. Второе, переключи стык.") == [1, 2])
check("во-первых, во-вторых", st.ordinals("Во-первых, кисть, во-вторых, ручки.") == [1, 2])
check("пункт два, кружок три", st.ordinals("Посмотри на пункт два и на кружок три.") == [2, 3])
check("no false hits: пятно, первоначально, перво-наперво",
      st.ordinals("Пятно на фоне, первоначально верно, перво-наперво сохрани.") == [])
check("each number once", st.ordinals("Второе, и ещё раз второе.") == [2])

# =====================================================================
print("--- VoiceEngine с заглушками моделей")
MODEL_DIR = WORK / "voices"
MODEL_DIR.mkdir(exist_ok=True)
(MODEL_DIR / "ivan.pth").write_bytes(b"x")
(MODEL_DIR / "ivan.index").write_bytes(b"x")
log = {"tts_load": 0, "rvc_load": 0, "rvc_conf": [], "stt_load": 0, "out": []}


class FakeTTS:
    SR = 48000

    def __init__(self, speaker="aidar", device="auto"):
        self.speaker, self.device, self.speakers = speaker, "cpu", ["aidar", "eugene", "baya"]

    def load(self, on_note=None):
        log["tts_load"] += 1
        if FAIL.get("tts"):
            raise RuntimeError("нет сети")
        on_note and on_note("скачиваю…")

    def set_speaker(self, name):
        self.speaker = name if name in self.speakers else "aidar"

    def synth(self, text):
        return np.full(480, 0.1, np.float32)


class FakeRVC:
    def __init__(self, model_path, index_path=None, pitch=0, index_rate=0.66, protect=0.33, device="auto"):
        self.model_path, self.index_path, self.pitch, self.on_gpu = Path(model_path), index_path, pitch, False

    def load(self, on_note=None):
        log["rvc_load"] += 1
        if FAIL.get("rvc"):
            raise RuntimeError("модель битая")

    def configure(self, pitch, index_rate, protect=None):
        log["rvc_conf"].append((pitch, index_rate))

    def convert(self, audio, sr):
        return audio * 0.5, 40000


class FakeSTT:
    def __init__(self, choice="auto"):
        self.choice = choice

    def load(self, on_note=None):
        log["stt_load"] += 1
        if FAIL.get("stt"):
            raise RuntimeError("видеокарта")
        return f"fake {self.choice}"

    def transcribe(self, audio, prompt=None):
        log["stt_prompt"] = prompt
        return "привет"


class FakeOut:
    def play(self, audio, sr, should_stop):
        log["out"].append((len(audio), sr, float(np.max(np.abs(audio)))))

    def abort(self):
        pass

    def close(self):
        pass


FAIL = {}
voice.SileroTTS, voice.RVCConverter, voice.Transcriber, voice.SoundOut = FakeTTS, FakeRVC, FakeSTT, FakeOut
voice.missing_packages = lambda groups=None: []
voice.VOICES_DIR = MODEL_DIR

statuses = []
cfg = dict(core.DEFAULTS, rvc_model="ivan.pth", rvc_index="ivan.index")
eng = voice.VoiceEngine(cfg, on_status=statuses.append)
eng.start()
check("engine loads", wait_for(lambda: not eng.loading() and eng.state == "ready" and eng.stt is not None))
s = eng.status()
check("status ready with rvc and stt", s["can_speak"] and s["can_listen"] and s["rvc"] == "ivan.pth" and s["stt"] == "fake auto", json.dumps(s, ensure_ascii=False))
check("status callbacks sent", len(statuses) >= 3 and statuses[-1]["state"] == "ready")
eng.say("Привет.")
check("speech goes through rvc (40k)", wait_for(lambda: log["out"]) and log["out"][-1][1] == 40000, str(log["out"]))
eng.apply(dict(cfg, rvc_pitch=3))
check("pitch change reconfigures without reload", wait_for(lambda: log["rvc_conf"] == [(3, 0.66)]) and log["rvc_load"] == 1, str(log))
eng.apply(dict(cfg, rvc_pitch=3, tts_speaker="eugene"))
check("speaker switch instant", eng.tts.speaker == "eugene")
eng.apply(dict(cfg, rvc_pitch=3, tts_speaker="eugene", rvc_model=""))
wait_for(lambda: not eng.loading())
log["out"].clear()
eng.say("Без модели.")
check("no rvc model -> plain silero 48k", wait_for(lambda: log["out"]) and log["out"][-1][1] == 48000 and eng.rvc is None, str(log["out"]))
eng.apply(dict(cfg, voice_volume=0.5, rvc_model=""))
log["out"].clear()
eng.say("Тише.")
check("volume applied", wait_for(lambda: log["out"]) and abs(log["out"][-1][2] - 0.05) < 1e-6, str(log["out"]))
eng.apply(dict(cfg, voice_enabled=False))
check("disabled -> off and silent", eng.state == "off" and not eng.can_speak())
eng.apply(dict(cfg))
check("re-enabled -> ready again", wait_for(lambda: eng.state == "ready" and eng.can_speak()), eng.state)

FAIL.update(rvc=True)
eng2 = voice.VoiceEngine(dict(cfg, rvc_model="ivan.pth"))
eng2.start()
wait_for(lambda: not eng2.loading() and eng2.stt is not None)
check("broken rvc -> warning, plain voice", eng2.can_speak() and eng2.rvc is None and "диктор" in eng2.warning, eng2.warning)
FAIL.clear()
FAIL.update(tts=True)
eng3 = voice.VoiceEngine(dict(cfg))
eng3.start()
wait_for(lambda: not eng3.loading() and eng3.stt is not None)
check("tts fails, listening still works", eng3.state == "ready" and not eng3.can_speak() and eng3.can_listen(),
      json.dumps(eng3.status(), ensure_ascii=False))
FAIL.clear()
FAIL.update(tts=True, stt=True)
eng4 = voice.VoiceEngine(dict(cfg))
eng4.start()
wait_for(lambda: not eng4.loading())
time.sleep(0.1)
check("everything fails -> error state", eng4.state == "error", eng4.state)
FAIL.clear()
eng5 = voice.VoiceEngine(dict(cfg, rvc_model="nope.pth"))
eng5.start()
wait_for(lambda: not eng5.loading() and eng5.stt is not None)
check("missing model file explained", "не найден" in eng5.warning, eng5.warning)
voice.missing_packages = lambda groups=None: ["torch", "faster-whisper"]
eng6 = voice.VoiceEngine(dict(cfg))
eng6.start()
check("not installed -> missing", eng6.state == "missing" and eng6.status()["missing"] == ["torch", "faster-whisper"])
voice.missing_packages = lambda groups=None: []
off = voice.VoiceEngine(dict(cfg, voice_enabled=False))
off.start()
check("disabled at start", off.state == "off")
files = voice.list_voice_files()
check("voice files listed", files == {"models": ["ivan.pth"], "indexes": ["ivan.index"]}, str(files))
check("defaults merged", voice.voice_settings({"rvc_pitch": None})["rvc_pitch"] == 0)

# =====================================================================
print("--- склейка с окном (tutor.Api)")
REQS = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))).decode())
        REQS.append(body)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(ANSWER), 6):
            ev = {"choices": [{"delta": {"content": ANSWER[i:i + 6]}}]}
            self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()
            time.sleep(0.004)
        self.wfile.write(b"data: [DONE]\n\n")


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
(WORK / "config.json").write_text(json.dumps({
    "update_check": False,
    "api_format": "openai", "base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1",
    "api_key": "k", "model": "m"}), "utf-8")

import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
tutor.voice.VOICES_DIR = MODEL_DIR


class FakeWindow:
    def __init__(self):
        self.calls = []
        self.on_top = True
        self.dialog_result = None

    def evaluate_js(self, code):
        self.calls.append(code)

    def hide(self):
        pass

    def show(self):
        pass

    def create_file_dialog(self, *a, **kw):
        return self.dialog_result


class FakeVoice:
    def __init__(self):
        self.said, self.stops, self.applied, self.text = [], 0, None, "Как сделать острый кончик?"
        self.record_delay = 0.05

    def status(self):
        return {"state": "ready", "can_speak": True, "can_listen": True, "note": "", "stt": "fake"}

    def can_speak(self):
        return True

    def can_listen(self):
        return True

    def say(self, t):
        self.said.append(t)

    def stop_speaking(self):
        self.stops += 1

    speaking = False

    def record(self, stop_event):
        stop_event.wait(self.record_delay)
        return np.zeros(16000, np.float32)

    def transcribe(self, audio):
        return self.text

    def apply(self, cfg):
        self.applied = dict(cfg)

    def loading(self):
        return False

    def wake(self, what="speak"):
        self.woken.append(what)
        return True

    def close(self):
        self.closed = True

    woken, closed = [], False


tutor.TMP_DIR.mkdir(parents=True, exist_ok=True)
api = tutor.Api()
win = FakeWindow()
api._window = win
api._on_start()
check("the voice is there from the start, but asleep: no process, no memory", isinstance(api._voice, tutor.voicehost.VoiceHost)
      and api._voice.status()["state"] == "sleep" and api._voice._link is None and api._voice.status()["can_listen"], str(api._voice.status()))
check("one model in voices auto-picked", api._cfg["rvc_model"] == "ivan.pth" and api._cfg["rvc_index"] == "ivan.index",
      f'{api._cfg["rvc_model"]} {api._cfg["rvc_index"]}')
fv = FakeVoice()
api._voice = fv
def unexpected_capture(*args):
    raise AssertionError("Голосовой ввод не должен обращаться к захвату экрана")


api._capture = unexpected_capture
api._cfg["voice_snapshot"] = True  # настройка старой версии больше не включает снимок


def wait_idle(timeout=10):
    t0 = time.time()
    while api._busy and time.time() - t0 < timeout:
        time.sleep(0.02)


info = api.ready()
check("info has voice fields", info["voice_hotkey_display"] == "F10" and info["voice"]["state"] == "ready" and info["voice_reply"] == "short")
api.send("Почему круглый кончик?", [])
wait_idle()
sys_prompt = REQS[-1]["messages"][0]["content"]
check("voice prompt added in short mode", "Голосовой режим" in sys_prompt)
check("the voice is woken as soon as the question goes, once", fv.woken == ["speak"], str(fv.woken))
check("spoken while streaming", fv.said == ["Смотри, кончик круглый из-за раунд джойн.", "Поставь майтер джойн, и он станет острым."], str(fv.said))
done = [c for c in win.calls if "onDone" in c]
check("chat shows text without speak block", done and "Смотри" not in done[-1] and "Подробно" in done[-1])
chunks = "".join(c for c in win.calls if "onChunk" in c)
check("raw chunks still contain speak (hidden by UI)", "speak" in chunks)

fv.said.clear()
api.set_muted(True)
api.send("Ещё вопрос", [])
wait_idle()
check("muted: no speech, and nobody is woken for it", fv.said == [] and fv.woken == ["speak"])
check("muted: no voice prompt", "Голосовой режим" not in REQS[-1]["messages"][0]["content"])
api.set_muted(False)

api._cfg["voice_reply"] = "full"
fv.said.clear()
api.send("Подробно", [])
wait_idle()
check("full mode speaks the text", fv.said == ["Подробно", "Выдели линию.", "В панели строук выбери майтер джойн.", "Готово."], str(fv.said))
check("full mode: no voice prompt", "Голосовой режим" not in REQS[-1]["messages"][0]["content"])
api._cfg["voice_reply"] = "short"

fv.woken.clear()
api._cfg["voice_muted"] = True
api.voice_soon()
api._cfg["voice_muted"] = False
check("typing while the answers are silent: the voice sleeps on", fv.woken == [])
api.voice_soon()
check("typing a question: the voice wakes beforehand", fv.woken == ["speak"])
stops = fv.stops
api.send("Стоп", [])
time.sleep(0.02)
api.stop()
wait_idle()
check("stop also silences voice", fv.stops > stops)

# голосовая клавиша: только вопрос, даже со старой настройкой снимка
win.calls.clear()
api._on_voice_hotkey()
check("voice question delivered", wait_for(lambda: any("voiceQuestion" in c for c in win.calls), 3))
calls = [c for c in win.calls if "voiceState" in c or "voiceQuestion" in c]
order = [("listening" if "listening" in c else "recognizing" if "recognizing" in c else "idle" if "idle" in c else "question") for c in calls]
check("states: listening -> recognizing -> idle -> question", order == ["listening", "recognizing", "idle", "question"], str(order))
q = [c for c in win.calls if "voiceQuestion" in c][0]
check("F10: text and auto-send, no snapshot", "Как сделать острый кончик?" in q and q.endswith(", [], true)"), q[:300])

# кнопка микрофона: без снимка, повторное нажатие заканчивает запись
win.calls.clear()
fv.record_delay = 5
r = api.mic()
check("mic starts", r == {"ok": True})
check("listening flag", wait_for(lambda: api._listening, 2))
api.mic()
check("second press stops recording", wait_for(lambda: any("voiceQuestion" in c for c in win.calls), 3))
q = [c for c in win.calls if "voiceQuestion" in c][0]
check("mic question without snapshot", "tmp/" not in q, q[:200])
fv.record_delay = 0.05
fv.text = ""
win.calls.clear()
api._on_voice_hotkey()
check("empty recognition -> notice", wait_for(lambda: any("notice" in c and "разобрать" in c for c in win.calls), 3))
fv.text = "Вопрос"

# настройки голоса
r = api.save_settings({"voice_hotkey": "F9"})
check("voice hotkey must differ from snapshot", "error" in r and "отличаться" in r["error"], str(r))
r = api.save_settings({"voice_hotkey": "Ctrl+Alt+V", "rvc_pitch": "4", "rvc_index_rate": 1.7, "voice_reply": "full",
                       "stt_model": "weird", "tts_speaker": "eugene"})
check("voice settings saved", "error" not in r and r["voice_hotkey_display"] == "Ctrl+Alt+V", json.dumps(r, ensure_ascii=False))
check("values clamped and validated", api._cfg["rvc_pitch"] == 4 and api._cfg["rvc_index_rate"] == 1.0 and api._cfg["stt_model"] == "auto")
check("engine got new settings", fv.applied and fv.applied["tts_speaker"] == "eugene" and fv.applied["rvc_pitch"] == 4)
saved = json.loads((WORK / "config.json").read_text("utf-8"))
check("voice settings persisted", saved["voice_hotkey"] == "Ctrl+Alt+V" and saved["voice_reply"] == "full")
gs = api.get_settings()
check("get_settings has files and status", gs["files"]["models"] == ["ivan.pth"] and gs["voice"]["state"] == "ready")
fv.said.clear()
r = api.voice_test({"rvc_pitch": 2})
check("voice test accepted", r == {"ok": True}, str(r))
check("test phrase spoken", wait_for(lambda: len(fv.said) >= 2, 3) and fv.said[0].startswith("Привет!"), str(fv.said))
r = api.voice_test({"voice_enabled": False})
check("voice test explains disabled", "error" in r and "выключен" in r["error"], str(r))
api.save_settings({"voice_enabled": True})

src = WORK / "new_voice.pth"
src.write_bytes(b"pth")
win.dialog_result = (str(src),)
r = api.pick_voice_file("model")
check("picked model copied to voices", r.get("name") == "new_voice.pth" and (MODEL_DIR / "new_voice.pth").exists(), str(r))
win.dialog_result = (str(src),)
r = api.pick_voice_file("index")
check("wrong extension refused", "error" in r, str(r))
win.dialog_result = None
check("dialog cancel", api.pick_voice_file("model") == {"cancel": True})

check("public methods only",
      all(not n.startswith("_") for n in ("mic", "stop_speaking", "set_muted", "voice_test", "pick_voice_file")))
api._on_closed()
srv.shutdown()
# ------------------------------------------------------------------ 1С: словарик и сокращения вслух
check("1c abbreviations read aloud", n("Сформируй 6-НДФЛ и РСВ в 1С.") == "Сформируй шесть-эн дэ эф эл и эр эс вэ в один эс.",
      n("Сформируй 6-НДФЛ и РСВ в 1С."))
check("abbreviation inside a word untouched", n("Пункт ИНН-ка не трогаем, а вот ООО и ИП да.").count("о о о") == 1)
check("names from code are read as words", n("Напиши OnTriggerEnter на C#.") == "Напиши он триггер энтер на си шарп." and n("Открой YouTube и Hierarchy.") == "Открой ютуб и хайрарки.", n("Напиши OnTriggerEnter на C#."))
check("whisper hints per program", set(voice.WHISPER_PROMPTS) == {"illustrator", "photoshop", "unity", "1c", "free"} and "НДФЛ" in voice.WHISPER_PROMPTS["1c"]
      and "Tool" not in voice.WHISPER_PROMPTS["free"] and "НДФЛ" not in voice.WHISPER_PROMPTS["free"])
eng_1c = voice.VoiceEngine(dict(cfg, program="1c"))
eng_1c.stt = FakeSTT()
eng_1c.transcribe(b"")
check("1c engine hints whisper with payroll words", "больничный" in (log.get("stt_prompt") or ""), str(log.get("stt_prompt"))[:80])
eng_1c.apply(dict(cfg, program="photoshop", voice_enabled=False))
eng_1c.transcribe(b"")
check("photoshop: whisper switches to masks and retouching", "Layer Mask" in log["stt_prompt"]
      and "ретушь" in log["stt_prompt"] and "Width Tool" not in log["stt_prompt"])
eng_1c.apply(dict(cfg, program="illustrator", voice_enabled=False))
eng_1c.transcribe(b"")
check("switching back to illustrator", "Width Tool" in (log.get("stt_prompt") or ""))

print("\nfails:", fails)
sys.exit(1 if fails else 0)
