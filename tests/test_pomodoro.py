"""Помодоро: круги, перерывы, пауза, «ещё 5 минут», сон компьютера, перезапуск, счёт за сегодня.

Часы подменены и крутятся руками. В конце короткая проверка настоящего потока и связи с tutor.Api.
"""
import json
import logging
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_pomodoro_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "pomodoro.json", "*.log",
                                                          ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))
import pomodoro as pm  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


class Clock:
    """Часы, которые идут, только когда их двигают."""

    def __init__(self, wall="2026-12-23 12:00:00"):
        self.mono = 1000.0
        self.unix = time.mktime(time.strptime(wall, "%Y-%m-%d %H:%M:%S"))

    def go(self, seconds):
        self.mono += seconds
        self.unix += seconds


def make(cfg=None, wall="2026-12-23 12:00:00"):
    c = Clock(wall)
    return c, pm.Timer(pm.options(cfg), clock=lambda: c.mono, wall=lambda: c.unix)


def run(c, t, seconds, step=5):
    """Время идёт, как в программе: проверка раз в несколько секунд. Возвращает события."""
    events = []
    while seconds > 0:
        d = min(step, seconds)
        c.go(d)
        seconds -= d
        e = t.tick()
        if e:
            events.append(e)
    return events


# ------------------------------------------------------------------ обычный ход
c, t = make()
check("starts idle", t.state()["status"] == "idle" and t.state()["opts"]["focus"] == 25, t.state())
t.act("start")
check("focus runs for 25 minutes", (t.status, t.phase, t.left) == ("run", "focus", 1500.0), t.state())
check("nothing happens before the end", run(c, t, 24 * 60) == [] and t.left == 60, t.state())
check("the end of focus rings once and waits", run(c, t, 5 * 60) == ["focus_end"] and t.status == "ring"
      and t.after() == "short", t.state())
check("overtime is counted while it waits", 235 <= t.state()["over"] <= 240, t.state())
check("the pomodoro and exactly 25 minutes of work are counted, overtime is not", t.done == 1 and t.work == 1500, t.state())
t.act("next")
check("break starts", (t.status, t.phase, t.left) == ("run", "short", 300.0), t.state())
check("break ends and waits for her", run(c, t, 301) == ["break_end"] and t.status == "ring" and t.after() == "focus", t.state())
check("a break is not work", t.work == 1500, t.work)

# ------------------------------------------------------------------ длинный перерыв
for n in range(2, 5):
    t.act("next")
    run(c, t, 1500)
    check(f"after pomodoro {n}: " + ("long break" if n == 4 else "short break"),
          t.series == n and t.after() == ("long" if n == 4 else "short"), t.state())
    if n < 4:
        t.act("next")
        run(c, t, 300)
t.act("next")
check("long break is 15 minutes", (t.phase, t.left) == ("long", 900.0), t.state())
run(c, t, 900)
t.act("next")
check("a new set starts from zero", t.series == 0 and t.phase == "focus" and t.done == 4, t.state())

# ------------------------------------------------------------------ пауза, ещё 5 минут, пропустить, закончить
c, t = make()
t.act("start")
run(c, t, 600)
t.act("toggle")
c.go(3600)
check("pause: time stands still, even for an hour", t.tick() == "" and t.status == "pause" and t.left == 900 and t.work == 600,
      t.state())
t.act("toggle")
check("continue from the same place", run(c, t, 900) == ["focus_end"], t.state())
t.act("more")
check("five more minutes of the same work", (t.status, t.phase, t.left) == ("run", "focus", 300.0), t.state())
check("they end with a ring again, but the pomodoro counts once",
      run(c, t, 300) == ["focus_end"] and t.done == 1 and t.series == 1 and t.work == 1800, t.state())
t.act("next")
t.act("next")
check("skip the break: work starts", (t.status, t.phase) == ("run", "focus"), t.state())
run(c, t, 60)
t.act("next")
check("skipped work is not a pomodoro, its minutes stay", t.phase == "short" and t.done == 1 and t.work == 1860, t.state())
t.act("stop")
check("stop: idle, today's count stays", t.status == "idle" and t.series == 0 and t.done == 1, t.state())
for name in ("toggle", "next", "more", "???"):
    t.act(name)
check("buttons that make no sense now do nothing", t.status == "idle", t.state())

# нажала «Пауза» в тот самый миг, когда время вышло: звонок важнее нажатия
c, t = make()
t.act("start")
run(c, t, 1498)
c.go(3)
check("a click that lost the race to the ring is not applied", t.act("toggle") == "focus_end" and t.status == "ring", t.state())

# ------------------------------------------------------------------ переходить самому
c, t = make({"pomodoro_auto": True, "pomodoro_every": 2, "pomodoro_focus": 10, "pomodoro_short": 2, "pomodoro_long": 20})
t.act("start")
ev = run(c, t, (10 + 2 + 10 + 20) * 60 + 30)
check("auto: goes on by itself through the whole set", ev == ["focus_end", "break_end", "focus_end", "break_end"] and t.done == 2,
      f"{ev} {t.state()}")
check("auto: after the long break it waits, so a forgotten timer does not ring all night", t.status == "ring" and t.phase == "long",
      t.state())
run(c, t, 3700)
check("an hour without an answer: the timer quietly ends", t.status == "idle" and t.done == 2, t.state())

# ------------------------------------------------------------------ сон компьютера и ночь
c, t = make()
t.act("start")
run(c, t, 300)
c.go(2 * 3600)
check("the computer slept: pause, sleep is not work", t.tick() == "slept" and t.status == "pause" and t.left == 1200 and t.work == 300,
      t.state())
c, t = make(wall="2026-12-23 23:50:00")
t.act("start")
run(c, t, 1500)
check("past midnight it is still the same evening", t.done == 1 and t.day == "2026-12-23", t.dump())
t.act("stop")
c.go(5 * 3600)
t.tick()
check("in the morning today starts anew", t.done == 0 and t.work == 0 and t.day == "2026-12-24", t.dump())
c, t = make(wall="2026-12-23 22:00:00")
t.act("start")
run(c, t, 1500)
t.act("stop")
c.go(12 * 3600)
t.act("look")
check("the window was open all night: the panel asks and gets a clean day", t.done == 0 and t.status == "idle", t.dump())

# ------------------------------------------------------------------ настройки
o = pm.options({"pomodoro_focus": "50", "pomodoro_short": 0, "pomodoro_long": 9999, "pomodoro_every": "x", "pomodoro_auto": 1})
check("numbers are kept within limits, junk becomes the default", (o["focus"], o["short"], o["long"], o["every"], o["auto"])
      == (50, 1, 120, 4, True), o)
check("nan and infinity do not break it", pm.options({"pomodoro_focus": float("nan"), "pomodoro_long": float("inf")})["focus"] == 25)
check("only known keys go to config.json, only the changed ones",
      pm.merged({"pomodoro_long": 20}, {"focus": 45, "sound": False, "api_key": "x", "status": "run"})
      == {"pomodoro_focus": 45, "pomodoro_sound": False})
check("minutes agree with the number", [pm.minutes(n) for n in (1, 2, 5, 11, 12, 21, 22, 25, 111)]
      == ["1 минуту", "2 минуты", "5 минут", "11 минут", "12 минут", "21 минуту", "22 минуты", "25 минут", "111 минут"])

# ------------------------------------------------------------------ фразы
roles = ("", "warm", "strict", "soft", "loving", "fan")
check("every voice has its words for every case", all(set(v) == set(roles) and all(len(x) >= 2 for x in v.values())
                                                       for v in pm.PHRASES.values()))
every = [x.format(m="5 минут") for v in pm.PHRASES.values() for xs in v.values() for x in xs]
check("no phrase is left without its minutes or repeated", all("{" not in x for x in every) and len(set(every)) == len(every))
c, t = make()
t.act("start")
run(c, t, 1500)
check("the phrase is about what comes next", "5 минут" in pm.phrase(t.state(), "strict"), pm.phrase(t.state(), "strict"))
check("an unknown role speaks in the usual way", pm.phrase(t.state(), "???") in [x.format(m="5 минут") for x in pm.PHRASES["short"][""]])
c, t = make({"pomodoro_auto": True, "pomodoro_short": 3})
t.act("start")
run(c, t, 1500)
check("auto: the phrase is about the break that has already begun", "3 минуты" in pm.phrase(t.state(), ""), pm.phrase(t.state(), ""))

# ------------------------------------------------------------------ файл: перезапуск программы
P = WORK / "pomo_state.json"


def reopened(c, cfg=None, on_event=None):
    return pm.Pomodoro(P, cfg, on_event, pm.Timer(clock=lambda: c.mono, wall=lambda: c.unix))


c = Clock()
a = reopened(c)
a.timer.act("start")
run(c, a.timer, 600)
a.close()
c.go(120)  # обновилась и открылась заново
b = reopened(c)
check("after a restart the pomodoro goes on", b.state()["status"] == "run" and b.state()["left"] == 780 and b.timer.work == 720, b.state())
b.close()
c.go(3600)
b = reopened(c)
check("closed for an hour: finished, today's minutes stay", b.state()["status"] == "idle" and b.timer.work == 720, b.state())
P.write_text(P.read_text("utf-8").replace("2026-12-23", "2026-12-20"), "utf-8")
check("another day's count is not shown", reopened(c).timer.work == 0)
logging.disable(logging.CRITICAL)  # о каждом битом файле программа пишет в журнал, здесь это ожидаемо
for junk in ("", "[]", '{"day":', '{"v":1,"day":"2026-12-23","done":"x"}', '{"session":{"at":0}}',
             '{"v":1,"day":"2026-12-23","done":1,"work":5,"session":{"at":%f}}' % c.unix):
    P.write_text(junk, "utf-8")
    p = reopened(c)
    if p.state()["status"] != "idle":
        check("a broken file does not get in the way", False, junk)
        break
else:
    check("a broken file does not get in the way", True)
logging.disable(logging.NOTSET)

P.unlink()
b = reopened(c)
b.act("look")
b.close()
check("never used: no file appears", not P.exists())

# ------------------------------------------------------------------ настоящий поток
got, rang = [], threading.Event()
real = pm.Pomodoro(P, None, lambda e, s: (got.append((e, s["status"])), rang.set()))
real.act("start")
real.timer.left = 0.3
real.start()
check("the real thread rings by itself", rang.wait(3) and got == [("focus_end", "ring")], got)
real.act("stop")
time.sleep(0.3)
check("the thread ends when there is nothing to wait for", real._thread is None)
real.act("start")
check("and starts again", real._thread is not None and real._thread.is_alive())
real.close()
time.sleep(0.2)
check("closing the window stops it and saves the state", real._thread is None and json.loads(P.read_text("utf-8"))["session"]["status"] == "run")

# ------------------------------------------------------------------ tutor.Api: окно, звонок, кнопка на панели задач, голос
(WORK / "config.json").write_text(json.dumps({"api_key": "k", "model": "m", "base_url": "http://127.0.0.1:9/v1", "update_check": False,
                                              "pomodoro_long": 20, "review_mode": "strict"}), "utf-8")
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR


class FakeWindow:
    on_top = True

    def __init__(self):
        self.calls = []

    def evaluate_js(self, code):
        self.calls.append(code)

    def events(self):
        """Что ушло в app.pomodoro(state, event)."""
        head = "window.app && app.pomodoro("
        return [json.loads("[" + c[len(head):-1] + "]") for c in self.calls if c.startswith(head)]


class FakeVoice:
    speaking, ready = False, True

    def __init__(self):
        self.said, self.applied, self.woken = [], [], 0

    def wake(self, what="speak"):
        self.woken += what == "speak"
        return True

    def status(self):
        return {"state": "ready", "can_speak": self.ready, "can_listen": True}

    def can_speak(self):
        return self.ready

    def loading(self):
        return not self.ready

    def say(self, text):
        self.said.append(text)

    def stop_speaking(self):
        pass

    def apply(self, cfg):
        self.applied.append(dict(cfg))


def wait_for(pred, timeout=4.0):
    end = time.time() + timeout
    while not pred() and time.time() < end:
        time.sleep(0.02)
    return pred()


def opened():
    api = tutor.Api()
    api._window, api._voice = FakeWindow(), FakeVoice()
    api._started.set()
    return api, api.ready()


flashed = []
tutor.winframe.flash = lambda hwnd: flashed.append(hwnd)
api, info = opened()
api._own_hwnd = 77
win, fv = api._window, api._voice
check("the window learns about the timer at start", info["pomodoro"]["status"] == "idle" and info["pomodoro"]["opts"]["long"] == 20, info.get("pomodoro"))
r = api.pomo_set({"focus": 40, "short": "7", "sound": False, "api_key": "stolen"})
saved = json.loads((WORK / "config.json").read_text("utf-8"))
check("the panel's settings go to config.json, and nothing else does", r["opts"]["focus"] == 40 and saved["pomodoro_focus"] == 40
      and saved["pomodoro_short"] == 7 and saved["pomodoro_sound"] is False and saved["api_key"] == "k", saved)


def ring():
    """Помидор вот-вот закончится. Возвращает, что пришло в окно и что сказано вслух."""
    api.pomo_do("stop")
    win.calls.clear()
    fv.said.clear()
    flashed.clear()
    api.pomo_do("start")
    with api._pomo._cond:
        api._pomo.timer.left = 0.1
    api._pomo.start()
    wait_for(win.events)
    return win.events()


ev = ring()
spoken = {tutor.speech_text.normalize_for_tts(x.format(m="7 минут")) for x in pm.PHRASES["short"]["strict"]}
check("time is up: the window gets the state and the phrase of the one who answers now", len(ev) == 1 and ev[0][0]["status"] == "ring"
      and ev[0][1]["kind"] == "focus_end" and ev[0][1]["text"] in [x.format(m="7 минут") for x in pm.PHRASES["short"]["strict"]], ev)
check("the ring is off in the settings: the window does not ring", ev[0][1]["sound"] is False, ev)
check("the taskbar button of our window flashes", flashed == [77], flashed)
check("the same phrase is said aloud, numbers in words", wait_for(lambda: fv.said) and " ".join(fv.said) in spoken, f"{fv.said} {spoken}")

api._cfg.update(review_mode="", friendly=True)
ev = ring()
check("the warm mode has its own words", ev[0][1]["text"] in [x.format(m="7 минут") for x in pm.PHRASES["short"]["warm"]], ev)
PET = ("умни", "солн", "зайк", "моя хорош")
api._cfg.update(review_mode="loving", friendly=False)
ev = ring()
check("tenderness is off: no pet names even from the loving teacher", ev[0][1]["text"] in [x.format(m="7 минут") for x in pm.PHRASES["short"]["soft"]], ev)
check("…in any role and for any event", not [x for r in (None, "strict", "soft", "loving", "fan") for e in pm.PHRASES.values()
      for x in e[pm.speaker(r, False)] if any(w in x.lower() for w in PET)])
check("tenderness is on: the loving teacher speaks as before, the strict one stays strict", pm.speaker("loving", True) == "loving" and pm.speaker("strict", True) == "strict"
      and pm.speaker(None, True) == "warm" and pm.speaker(None, False) == "")
api._cfg["review_mode"] = ""
api._cfg["friendly"] = False


def silent(name, sound=True):
    ev = ring()
    time.sleep(0.4)
    check(name, ev and ev[0][1]["sound"] is sound and ev[0][1]["text"] and flashed == [77] and fv.said == [], f"{ev} {fv.said}")


real_say, api._pomo_say = api._pomo_say, lambda text, role, delay: real_say(text, role, 0)  # не ждём, пока отзвенит
api.pomo_set({"sound": True})
api._cfg["voice_muted"] = True
silent("answers are muted: it rings but does not speak")
api._cfg["voice_muted"] = False
api.pomo_set({"voice": False})
silent("«say aloud» is off: it rings but does not speak")
api.pomo_set({"voice": True})
api._busy = True
silent("an answer is being written: it is not interrupted")
api._busy = False
fv.speaking = True
silent("an answer is being spoken: it is not interrupted")
fv.speaking = False
epoch, api._voice_waits = api._voice_epoch, 1
silent("an answer waits for the voice to load: only the ring")
check("and that answer is not lost", api._voice_epoch == epoch)
api._voice_waits = 0
fv.ready, fv.woken = False, 0
ring()
time.sleep(.3)
check("the voice sleeps: it is woken", fv.woken and fv.said == [], f"{fv.woken} {fv.said}")
fv.ready = True
check("and speaks as soon as it can", wait_for(lambda: fv.said), fv.said)
fv.said.clear()
api._listening = True
silent("she is dictating: no ring into the microphone either", sound=False)
api._listening = False
ring()
check("and when nothing is in the way, it speaks", wait_for(lambda: fv.said), fv.said)
fv.woken = 0
api._on_pomodoro("soon", api._pomo.state())
check("less than a minute left: the voice is woken beforehand, nothing else happens", fv.woken == 1)
api._cfg["voice_muted"] = True
api._on_pomodoro("soon", api._pomo.state())
api._cfg["voice_muted"] = False
check("answers are muted: it is left to sleep", fv.woken == 1)

api.pomo_do("next")
win.calls.clear()
flashed.clear()
with api._pomo._cond:
    api._pomo.timer._at -= 1000
api._pomo.poll()
ev = win.events()
check("the computer slept: the window is told, nothing rings, flashes or speaks", len(ev) == 1 and ev[0][0]["status"] == "pause"
      and ev[0][1] == {"kind": "slept", "text": "", "sound": False} and flashed == [], ev)

done = api.pomo_do("toggle")["done"]
api._on_closing()
again, info = opened()
check("the program is opened again: the break goes on", info["pomodoro"]["status"] == "run" and info["pomodoro"]["phase"] == "short"
      and 415 < info["pomodoro"]["left"] <= 420 and info["pomodoro"]["done"] == done > 0, info["pomodoro"])
check("and its time is watched", again._pomo._thread is not None and again._pomo._thread.is_alive())
again._on_closing()

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
