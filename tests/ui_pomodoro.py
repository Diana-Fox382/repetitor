"""Помодоро в окне: таймер под полем ввода, панель, плашка «время вышло», звонок, настройки.

Страница настоящая, таймер тоже настоящий (pomodoro.py), подменены только часы: их двигает тест.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402
import pomodoro as pm  # noqa: E402

TMP = Path(tempfile.gettempdir()) / "rep_ui_pomodoro"
shutil.rmtree(TMP, ignore_errors=True)
shutil.copytree(SRC / "ui", TMP / "ui")
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


class World:
    """Программа за окном: таймер, настройки и часы, которые идут, когда скажут."""

    def __init__(self):
        self.t, self.cfg, self.events, self.calls = 1000.0, dict(core.DEFAULTS), [], []
        timer = pm.Timer(clock=lambda: self.t, wall=lambda: 1766480400 + self.t)
        self.pomo = pm.Pomodoro(TMP / "pomodoro.json", self.cfg, lambda e, s: self.events.append((e, s)), timer)
        self.pomo.start = lambda: None  # поток не нужен: время проверяет тест

    def do(self, name):
        if name != "look":  # панель открылась и сверяет время
            self.calls.append(name)
        return self.pomo.act(name)

    def set(self, data):
        self.cfg.update(pm.merged(self.cfg, data))
        return self.pomo.set_options(self.cfg)

    def go(self, pg, seconds):
        """Время идёт; о событиях окно узнаёт так же, как от tutor.Api._on_pomodoro."""
        while seconds > 0:
            d = min(5, seconds)
            self.t += d
            seconds -= d
            self.pomo.poll()
        for event, state in self.events:
            rang = event in ("focus_end", "break_end")
            pg.evaluate("([s, e]) => app.pomodoro(s, e)", [state, {"kind": event, "text": pm.phrase(state, "loving") if rang else "",
                                                                    "sound": rang and state["opts"]["sound"]}])
        self.events.clear()


INIT = """window.BEEPS = 0;
window.AudioContext = class { constructor(){ this.currentTime = 0; this.destination = {}; } resume(){ return Promise.resolve(); } suspend(){}
  createOscillator(){ BEEPS++; return {frequency: {}, connect: g => g, start(){}, stop(){}}; }
  createGain(){ return {gain: {setValueAtTime(){}, linearRampToValueAtTime(){}, exponentialRampToValueAtTime(){}}, connect: d => d}; } };
window.pywebview = {api: {ready: async () => Object.assign({hotkey_display: 'F9', theme: 'classic', program: 'illustrator', frameless: true,
    voice_enabled: true, voice: {state: 'ready', can_speak: true, can_listen: true}, journals: true, cleanup: true, rate_work: true,
    connection: {active: 'p', profiles: [{id: 'p', name: 'Личный', active_model: 'm', models: [{id: 'm', name: 'Очень длинное имя модели у провайдера, целиком не поместится'}]}]}},
    await pyInfo()),
  theme_chrome: async () => true, pomo_do: a => pyDo(a), pomo_set: d => pySet(d), stop_speaking: async () => { window.STOPPED = true; }}};"""

w = World()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("REPETITOR_TEST_BROWSER", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 800})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.expose_function("pyInfo", lambda: {"pomodoro": w.pomo.state()})
    pg.expose_function("pyDo", w.do)
    pg.expose_function("pySet", w.set)
    pg.add_init_script(INIT)

    def load():
        pg.goto((TMP / "ui" / "index.html").as_uri())
        pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        pg.wait_for_selector("#bPomo:not([hidden])")

    chip = lambda: pg.inner_text("#pmChip")
    toast = lambda: pg.inner_text("#toast")
    asked = lambda: pg.evaluate("document.querySelector('#pmAsk').classList.contains('show')")
    status = lambda: pg.get_attribute("#bPomo", "data-status")

    def click(sel):
        pg.click(sel)
        pg.wait_for_timeout(60)

    pg.goto((TMP / "ui" / "index.html").as_uri())
    pg.evaluate("app.setInfo({theme: 'classic'})")
    check("no timer in the program: nothing is shown", pg.is_hidden("#bPomo") and not asked())

    load()
    check("idle: just a word next to the model", chip() == "Помодоро" and status() == "idle" and not asked(), chip())
    click("#bPomo")
    check("the panel opens with one clear button", pg.inner_text("#pmGo") == "Начать" and pg.is_hidden("#pmNext") and pg.is_hidden("#pmStop")
          and pg.evaluate("document.activeElement.id") == "pmGo" and pg.inner_text("#pmTime") == "25:00")
    check("and says how it goes", "25 минут работы, потом 5 минут отдыха" in pg.inner_text("#pmSub"), pg.inner_text("#pmSub"))
    pg.keyboard.press("Escape")
    check("Esc closes only the panel", pg.is_hidden("#pmPop") and not pg.evaluate("!!window.STOPPED"))
    click("#bPomo")
    pg.mouse.click(200, 200)
    check("a click outside closes it too", pg.is_hidden("#pmPop"))

    click("#bPomo")
    click("#pmGo")
    check("start: the panel goes away, the timer stays in sight", w.calls == ["start"] and pg.is_hidden("#pmPop") and status() == "run"
          and chip() in ("25:00", "24:59"), f"{w.calls} {chip()}")
    check("start: says when it will call", "Позову через 25 минут" in toast(), toast())
    pg.wait_for_timeout(2100)
    check("the page counts the seconds itself", chip() in ("24:58", "24:57"), chip())

    w.go(pg, 600)
    pg.evaluate("s => app.setInfo({pomodoro: s})", w.pomo.state())
    click("#bPomo")
    check("any news from the program brings the exact time", pg.inner_text("#pmTime") in ("15:00", "14:59"), pg.inner_text("#pmTime"))
    check("the panel shows which pomodoro it is", "помидор 1 из 4" in pg.inner_text("#pmSub") and pg.locator("#pmDots i").count() == 4
          and pg.locator("#pmDots i.now").count() == 1, pg.inner_text("#pmSub"))
    check("the bar shows how much has passed", abs(float(pg.evaluate("document.querySelector('#pmPop').style.getPropertyValue('--p')")[:-1]) - 40) < 0.5)
    click("#pmGo")
    before = pg.inner_text("#pmTime")
    pg.wait_for_timeout(1300)
    check("pause: the time stands still", status() == "pause" and pg.inner_text("#pmTime") == before and pg.inner_text("#pmGo") == "Продолжить")
    click("#pmGo")
    pg.keyboard.press("Escape")

    pg.evaluate("BEEPS = 0")
    w.go(pg, 900)
    pg.wait_for_timeout(80)
    text = pg.inner_text("#pmAskText")
    check("time is up: the phrase and two choices", asked() and "5 минут" in text and pg.inner_text("#pmAskGo") == "Отдыхать"
          and pg.inner_text("#pmAskMore") == "Ещё 5 минут", text)
    check("time is up: it rang", pg.evaluate("BEEPS") > 0)
    check("time is up: the timer counts what is over", chip().startswith("+0:0"), chip())
    pg.screenshot(path=str(OUT / "ui_pomodoro.png"))
    click("#bPomo")
    check("with the panel open the same question is not asked twice", not asked() and pg.inner_text("#pmGo") == "Отдыхать"
          and pg.inner_text("#pmNext") == "Ещё 5 минут")
    pg.keyboard.press("Escape")
    check("the panel closed: the question is back with the same words", asked() and pg.inner_text("#pmAskText") == text)
    load()
    check("the page reloaded: the question is still there", asked() and "Отдохни 5 минут" in pg.inner_text("#pmAskText"), pg.inner_text("#pmAskText"))

    click("#pmAskMore")
    check("five more minutes", status() == "run" and chip() in ("5:00", "4:59") and not asked(), chip())
    w.go(pg, 300)
    click("#pmAskGo")
    check("rest: another colour, a kind word", pg.get_attribute("#bPomo", "data-kind") == "rest" and chip() in ("5:00", "4:59")
          and "Отдыхай 5 минут" in toast(), f"{chip()} {toast()}")
    w.go(pg, 300)
    check("the break is over: back to work or a bit more rest", asked() and pg.inner_text("#pmAskGo") == "Работать", pg.inner_text("#pmAskGo"))
    click("#pmAskGo")
    click("#bPomo")
    check("today's count", pg.inner_text("#pmToday").replace("\u00a0", " ") == "сегодня 1 помидор · 30 мин", pg.inner_text("#pmToday"))

    click("#pmCog")
    pg.fill("#pmFocus", "50")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(80)
    check("minutes are saved at once", w.cfg["pomodoro_focus"] == 50, w.cfg["pomodoro_focus"])
    check("the current part does not jump, and it says so", pg.inner_text("#pmTime").startswith(("25:", "24:"))
          and "со следующей части" in pg.inner_text("#pmNote"), pg.inner_text("#pmNote"))
    pg.fill("#pmLong", "999")
    pg.keyboard.press("Tab")
    pg.wait_for_timeout(80)
    check("too much is brought back to the limit", w.cfg["pomodoro_long"] == 120 and pg.input_value("#pmLong") == "120", pg.input_value("#pmLong"))
    pg.fill("#pmShort", "")
    pg.keyboard.press("Tab")
    pg.wait_for_timeout(80)
    check("an empty field changes nothing", w.cfg["pomodoro_short"] == 5 and pg.input_value("#pmShort") == "5")
    pg.fill("#pmShort", "7")
    pg.mouse.click(200, 120)  # вписала число и щёлкнула мимо панели
    pg.wait_for_timeout(80)
    check("a number is saved even if the panel is closed at once", pg.is_hidden("#pmPop") and w.cfg["pomodoro_short"] == 7, w.cfg["pomodoro_short"])
    w.set({"short": 5})
    click("#bPomo")
    check("the panel remembers that the settings were open", pg.is_visible("#pmOpts") and pg.input_value("#pmShort") == "5", pg.input_value("#pmShort"))
    check("«say aloud» is offered when there is a voice", pg.is_visible("[data-pm=voice]"))
    pg.uncheck("[data-pm=sound]")
    pg.check("[data-pm=auto]")
    pg.wait_for_timeout(80)
    pg.keyboard.press("Escape")
    pg.evaluate("BEEPS = 0")
    w.go(pg, 1500)
    pg.wait_for_timeout(80)
    check("goes on by itself: no question, only a word", not asked() and pg.get_attribute("#bPomo", "data-kind") == "rest"
          and "5 минут" in toast(), toast())
    check("the ring is off: silence", pg.evaluate("BEEPS") == 0)

    w.t += 3600
    w.pomo.poll()
    w.go(pg, 0)
    check("the computer slept: on pause, and it says why", status() == "pause" and "Компьютер спал" in toast(), f"{status()} {toast()}")
    click("#bPomo")
    check("the panel says it too", "компьютер спал" in pg.inner_text("#pmSub"), pg.inner_text("#pmSub"))
    click("#pmStop")
    check("finish: just a word again", status() == "idle" and chip() == "Помодоро" and pg.is_hidden("#pmPop"))
    click("#bPomo")
    check("today's count is still there", "2 помидора" in pg.inner_text("#pmToday"), pg.inner_text("#pmToday"))
    pg.keyboard.press("Escape")
    w.t += 86400
    click("#bPomo")
    check("the window stayed open till the next day: the count is clean", pg.inner_text("#pmToday") == "", pg.inner_text("#pmToday"))

    # соседние окошки: открыто всегда одно
    click("#bRate")
    check("another panel opens: the timer's one goes away", pg.is_hidden("#pmPop") and pg.is_visible("#ratePop"))
    click("#bPomo")
    check("and the other way round", pg.is_visible("#pmPop") and pg.is_hidden("#ratePop"))
    pg.keyboard.press("Escape")

    # ничего не вылезает: самое узкое окно, все темы, длинное имя модели
    bad = []
    for theme in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        for width, height in ((380, 520), (480, 800)):
            pg.set_viewport_size({"width": width, "height": height})
            pg.evaluate("t => { app.setInfo({theme: t}); return document.fonts.ready; }", theme)
            for state in ("idle", "run", "ring"):
                s = w.pomo.state() | {"status": state, "left": 7199, "total": 7200, "over": 3590}
                pg.evaluate("s => app.pomodoro(s)", s)
                pg.wait_for_timeout(30)
                box = pg.evaluate("""() => { const r = s => document.querySelector(s).getBoundingClientRect(), c = r('#bPomo'), m = r('#qConnectionToggle');
                    return {chip: [c.left, c.right, c.top, c.bottom], model: m.right, send: r('#bSend').bottom, hint: r('#hint').top,
                            page: document.documentElement.scrollWidth}; }""")
                if box["chip"][1] > width or box["model"] > box["chip"][0] or box["chip"][2] < box["send"] - 1 or box["chip"][3] > box["hint"] or box["page"] > width:
                    bad.append((theme, width, state, box))
                pg.click("#bPomo")
                pg.evaluate("document.querySelector('#pmOpts').hidden = false")
                pg.wait_for_timeout(30)
                pg.evaluate("s => app.pomodoro(s)", s)  # при открытии панель сверила время с настоящим таймером
                pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                pop = pg.evaluate("""() => { const p = document.querySelector('#pmPop'), r = p.getBoundingClientRect();
                    return [r.left, r.right, r.top, r.bottom, p.scrollWidth - p.clientWidth, document.querySelector('.top').getBoundingClientRect().bottom,
                            document.querySelector('.composer').getBoundingClientRect().top]; }""")
                if pop[0] < 0 or pop[1] > width or pop[2] < pop[5] or pop[3] > pop[6] or pop[4] > 0:
                    bad.append((theme, width, state, "panel", pop))
                pg.keyboard.press("Escape")
    check("fits the narrowest window in every theme", not bad, str(bad[:3]))
    b.close()

check("no page errors", not errs, errs)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
