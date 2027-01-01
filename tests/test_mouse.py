"""«Проведи мышкой»: разбор и проверка действий, выполнение на подделке мыши и клавиатуры,
цикл «снимок -> модель -> действия» в репетиторе на подделках."""
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

from PIL import Image

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_mouse_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log",
                                                         ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))

import core  # noqa: E402
import mouse as ms  # noqa: E402
import tutor  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def raises(fn, *a):
    try:
        fn(*a)
    except ms.ActionError as e:
        return str(e)
    return None


# ------------------------------------------------------------------ клавиши и проверка
check("key combo", ms.key_codes("Ctrl+Shift+O") == ([0x11, 0x10], ord("O")))
check("named keys", ms.key_codes("enter") == ([], 0x0D) and ms.key_codes("f5") == ([], 0x74)
      and ms.key_codes("[") == ([], 0xDB))
check("modifier order normalized", ms.normalize_key("shift+ctrl+z") == "ctrl+shift+z")
check("Win key never", ms.normalize_key("win+r") == "win" and raises(ms.validate, [{"key": "win+d"}], 10, 10))
for bad in ("alt+f4", "Ctrl+S", "ctrl+shift+s", "ctrl+w", "ctrl+q", "ctrl+p", "alt+tab"):
    check(f"blocked {bad}", "запрещено" in (raises(ms.validate, [{"key": bad}], 10, 10) or ""))
acts = ms.validate([{"click": [10, 20]}, {"drag": [[0, 0], [5, 5], [9, 9]]}, {"key": "p"}, {"type": "Привет"},
                    {"scroll": [5, 5, -3]}, {"wait": 9}, {"double": [1, 1]}, {"right": [2, 2]}, {"move": [3, 3]}],
                   100, 50)
check("all action kinds accepted", [a[0] for a in acts] == ["click", "drag", "key", "type", "scroll", "wait",
                                                            "double", "right", "move"])
check("wait capped at 3 s", acts[5] == ("wait", 3.0))
check("point outside the window refused", "за пределами" in raises(ms.validate, [{"click": [101, 5]}], 100, 50))
check("too many actions refused", raises(ms.validate, [{"wait": 0}] * 21, 10, 10))
check("unknown action refused", "неизвестное" in raises(ms.validate, [{"teleport": [1, 1]}], 10, 10))

r = ms.parse_reply('Беру перо.\n```actions\n{"say": "Беру перо", // комментарий\n "do": [{"key": "p"},], "done": false,}\n```')
check("reply parsed despite comments and trailing commas", r == {"say": "Беру перо", "do": [{"key": "p"}], "done": False}, str(r))
r = ms.parse_reply('Готово, треугольник замкнут.\n```actions\n{"do": [], "done": true}\n```')
check("say taken from the text when missing", r["say"].startswith("Готово, треугольник") and r["done"])
check("no block -> error", raises(ms.parse_reply, "просто текст"))
pts = ms.path_points((0, 0), (100, 50), 10)
check("cursor path ends exactly at the target and moves smoothly",
      pts[-1] == (100, 50) and all(b[0] >= a[0] for a, b in zip(pts, pts[1:])) and pts[0][0] < 10)


# ------------------------------------------------------------------ выполнение на подделке
class FakeInput:
    def __init__(self):
        self.pos = (0, 0)
        self.events = []
        self.esc = False
        self.jump_at = None       # после стольких перемещений «человек» дёрнет мышь
        self.moves = 0
        self.pid_map = None

    def cursor(self):
        if self.jump_at is not None and self.moves >= self.jump_at:
            return (self.pos[0] + 300, self.pos[1])
        return self.pos

    def set_cursor(self, x, y):
        self.pos = (x, y)
        self.moves += 1

    def button(self, which, down):
        self.events.append(("btn", which, down, self.pos))

    def wheel(self, n):
        self.events.append(("wheel", n, self.pos))

    def key(self, vk, down):
        self.events.append(("key", vk, down))

    def char(self, ch):
        self.events.append(("char", ch))

    def esc_pressed(self):
        return self.esc

    def pid_at(self, x, y):
        return self.pid_map(x, y) if self.pid_map else 42

    def pid_of(self, hwnd):
        return 42


inp = FakeInput()
to_screen = lambda x, y: (1000 + x * 2, 500 + y * 2)  # снимок вдвое меньше окна  # noqa: E731
ex = ms.Executor(inp, to_screen, target_pid=42, sleep=lambda s: None)
ex.run(ms.validate([{"click": [10, 20]}], 100, 100))
check("click lands at the scaled screen point", inp.pos == (1020, 540)
      and [e[:3] for e in inp.events] == [("btn", "left", True), ("btn", "left", False)])
inp.events.clear()
ex.run(ms.validate([{"drag": [[0, 0], [50, 0], [50, 50]]}], 100, 100))
downs = [e for e in inp.events if e[0] == "btn"]
check("drag: button held from first to last point", downs[0][2] is True and downs[0][3] == (1000, 500)
      and downs[-1][2] is False and downs[-1][3] == (1100, 600))
inp.events.clear()
ex.run(ms.validate([{"key": "ctrl+shift+o"}], 10, 10))
check("combo pressed and released in order", inp.events == [("key", 0x11, True), ("key", 0x10, True),
                                                            ("key", ord("O"), True), ("key", ord("O"), False),
                                                            ("key", 0x10, False), ("key", 0x11, False)])
inp.events.clear()
ex.run(ms.validate([{"type": "Ёж"}, {"double": [1, 1]}], 10, 10))
check("typing is Unicode, double click is two clicks", inp.events[:2] == [("char", "Ё"), ("char", "ж")]
      and len([e for e in inp.events if e[0] == "btn"]) == 4)

inp = FakeInput()
inp.esc = True
ex = ms.Executor(inp, to_screen, sleep=lambda s: None)
try:
    ex.run(ms.validate([{"click": [1, 1]}], 10, 10))
    check("Esc stops", False)
except ms.Stopped as e:
    check("Esc stops before anything happens", "Esc" in str(e) and not inp.events)
inp = FakeInput()
inp.jump_at = 3
ex = ms.Executor(inp, to_screen, sleep=lambda s: None)
try:
    ex.run(ms.validate([{"click": [50, 50]}], 100, 100))
    check("taking the mouse stops", False)
except ms.Stopped as e:
    check("taking the mouse stops mid-move, no click", "мышку" in str(e) and not inp.events)
inp = FakeInput()
inp.pid_map = lambda x, y: os.getpid() + 1000  # чужое окно: PID 7 может совпасть с процессом теста
ex = ms.Executor(inp, to_screen, target_pid=42, sleep=lambda s: None)
try:
    ex.run(ms.validate([{"click": [5, 5]}], 10, 10))
    check("covered window: no click", False)
except ms.Stopped as e:
    check("covered window: no click", "закрыто" in str(e) and not inp.events)
inp = FakeInput()
inp.root_at = lambda x, y: 555    # в этом месте окно самого Репетитора
ex = ms.Executor(inp, to_screen, target_pid=42, sleep=lambda s: None, forbid_roots=(555,))
try:
    ex.run(ms.validate([{"click": [5, 5]}], 10, 10))
    check("never clicks into the tutor's own window", False)
except ms.Stopped as e:
    check("never clicks into the tutor's own window", "Репетитора" in str(e) and not inp.events)
try:
    ex.run(ms.validate([{"drag": [[1, 1], [5, 5]]}], 10, 10))
    check("never starts a drag in the tutor's own window", False)
except ms.Stopped as e:
    check("never starts a drag in the tutor's own window", "Репетитора" in str(e) and not inp.events)
inp.root_at = lambda x, y: 777    # а здесь окно программы
ex.run(ms.validate([{"click": [5, 5]}], 10, 10))
check("clicks elsewhere still work", len([e for e in inp.events if e[0] == "btn"]) == 2)
inp = FakeInput()
ex = ms.Executor(inp, to_screen, sleep=lambda s: None)
inp.pid_map = None


def stop_in_drag(x, y):
    inp.esc = inp.moves > 4
    return 42


inp.pid_map = stop_in_drag
try:
    ex.run(ms.validate([{"drag": [[0, 0], [90, 90]]}], 100, 100))
except ms.Stopped:
    pass
btn = [e for e in inp.events if e[0] == "btn"]
check("stop during a drag still releases the button", btn and btn[-1][2] is False, str(btn))

# ------------------------------------------------------------------ карточка
html = core.render_reply("Покажу!\n```mouse\nНарисовать пером\n  треугольник.\n```", [])
key = list(core.MOUSE_TASKS)[-1]
check("mouse card", f'data-mouse="{key}"' in html and "Показать мышкой: Нарисовать пером треугольник." in html
      and "Esc" in html)
snap = core.ImageRec(id="x", url="tmp/x.png", b64="", media_type="image/png", w=10, h=10, label="окно «Illustrator»")
snap.hwnd = 99
core.render_reply("```mouse\nзадача\n```", [snap])
check("card remembers the snapshot window", core.MOUSE_TASKS[list(core.MOUSE_TASKS)[-1]][1:] == (99, "окно «Illustrator»"))

# ------------------------------------------------------------------ цикл в репетиторе
replies = []
asked = []


def fake_ask(cfg, system, turns, on_delta=None, should_stop=None, on_retry=None, pin=None, usage=None):
    asked.append((system, turns[0].text, turns[0].images[0].w))
    if usage is not None:  # сервер сообщил, сколько токенов ушло
        usage.update({"in": 1500, "out": 60, "cached": 0, "cache_write": 0})
    return replies.pop(0), False


tutor.core.ask = fake_ask
tutor.mouse.IS_WINDOWS = True
fin = FakeInput()
tutor.mouse.WinInput = lambda: fin
tutor.mouse.MOVE_MS = 0
tutor.mouse.time = types.SimpleNamespace(sleep=lambda s: None, monotonic=__import__("time").monotonic)
tutor.wincapture.user32 = types.SimpleNamespace(IsWindow=lambda h: True, IsIconic=lambda h: False)
tutor.wincapture.focus_window = lambda h: None
tutor.wincapture.window_rect = lambda h: (1000, 500, 1800, 1100)
tutor.wincapture.grab = lambda rect: Image.new("RGB", (rect[2] - rect[0], rect[3] - rect[1]), "white")
tutor.time = types.SimpleNamespace(sleep=lambda s: None, monotonic=__import__("time").monotonic)
js = []
spent = []
shown = {"hidden": 0, "shown": 0}
api = tutor.Api.__new__(tutor.Api)
api._cfg = dict(core.DEFAULTS, base_url="https://x.ru/v1", model="m")
api._cfg["aims"] = tutor.aim.remember(None, api._cfg, tutor.aim.Aim(at=__import__("time").time()))  # глазомер модели уже известен
api._aim_lock, api._aim_tries = __import__("threading").Lock(), {}
api._store = core.ImageStore(WORK / "ui" / "tmp")
api._overlay = types.SimpleNamespace(show=lambda *a: None, hide=lambda wait=False: None, visible=False)
api._window = types.SimpleNamespace(hide=lambda: shown.__setitem__("hidden", shown["hidden"] + 1),
                                    show=lambda: shown.__setitem__("shown", shown["shown"] + 1))
api._js = lambda *a: js.append(a)
api._view_watch = None                                       # сторож вида под пометками
api._ledger = types.SimpleNamespace(add=lambda *a, **k: spent.append((a, k)))  # счётчик стоимости
api._mouse_stop = __import__("threading").Event()
api._own = lambda: 4242                                      # окно самого Репетитора: туда мышь не нажимает
api._mouse_running = True
api._busy = False
replies[:] = [
    'Беру перо.\n```actions\n{"say": "Беру перо", "do": [{"key": "p"}], "done": false}\n```',
    'Ставлю точки.\n```actions\n{"say": "Ставлю точки", "do": [{"click": [900, 10]}], "done": false}\n```',
    'Ставлю точки.\n```actions\n{"say": "Ставлю три точки", "do": [{"click": [100, 100]}, {"click": [200, 100]}], "done": false}\n```',
    'Готово.\n```actions\n{"say": "Треугольник готов", "do": [], "done": true}\n```',
]
api._mouse_worker("k1", "Нарисовать треугольник", 99, "окно «Illustrator»")
check("worker: hides itself and comes back", shown == {"hidden": 1, "shown": 1})
check("worker: every round gets a fresh snapshot of the window", len(asked) == 4 and asked[0][2] == 800)
check("worker: agent prompt used, task and progress passed",
      asked[0][0] == ms.AGENT_PROMPT and "Задача: Нарисовать треугольник" in asked[1][1] and "1. Беру перо" in asked[1][1])
check("worker: a bad step is refused and explained to the model",
      "за пределами" in asked[2][1] and "Прошлый шаг не выполнен" in asked[2][1])
done = [a for a in js if a[0] == "mouseDone"][-1]
check("worker: finished with the model's summary", done[1:] == ("k1", True, "Треугольник готов", 2), str(done))
check("worker: steps shown in the card", [a[3] for a in js if a[0] == "mouseStep"] == ["Беру перо", "Ставлю три точки"])
check("worker: every model call of the demo goes to the cost counter as a mouse step",
      spent and all(k.get("kind") == "mouse" and a[0]["in"] == 1500 for a, k in spent), str(spent[:2]))
clicks = [e[3] for e in fin.events if e[0] == "btn" and e[2]]
check("worker: clicks at window position + snapshot point", clicks == [(1100, 600), (1200, 600)], str(clicks))
check("worker: not running any more", api._mouse_running is False)

# модель, которая называет места в долях от 0 до 1000, и ещё не проверенная: сначала лист с мишенями
def by_thousand(cfg, system, turns, *a, **kw):
    if system == tutor.aim.SHEET_RULES:
        rec = turns[0].images[0]
        asked.append(("sheet", rec.w, rec.h))
        where = sheets.pop(0)
        return "\n".join(f'<circle id="{n}" cx="{x / rec.w * 1000:.0f}" cy="{y / rec.h * 1000:.0f}" r="9"/>' for n, (x, y) in where.items()), False
    return fake_ask(cfg, system, turns, *a, **kw)


sheets, make_sheet = [], tutor.aim.sheet
tutor.aim.sheet = lambda *a, **kw: (lambda out: (sheets.append(out[1]), out)[1])(make_sheet(*a, **kw))
tutor.core.ask = by_thousand
js.clear()
asked.clear()
fin.events.clear()
api._cfg["aims"] = {}
api._config_lock = __import__("threading").RLock()
api._save_cfg = lambda: None
api._mouse_running = True
replies[:] = ['```actions\n{"say": "Жму", "do": [{"click": [500, 500]}, {"drag": [[0, 0], [1000, 1000]]}], "done": true}\n```']
api._mouse_worker("k3", "что-то", 99, "окно")
clicks = [e[3] for e in fin.events if e[0] == "btn" and e[2]]
check("worker: learns how the model names places before the first step", [a[0] for a in asked][:2] == ["sheet", "sheet"] and asked[0][1:] != asked[1][1:]
      and tutor.aim.load(api._cfg["aims"], api._cfg).rule == "thousand", str(asked[:3]))
check("worker: such a model clicks where it means", clicks == [(1400, 800), (1000, 500)], str(clicks))
api._cfg["aims"] = tutor.aim.remember(None, api._cfg, tutor.aim.Aim(at=__import__("time").time()))
tutor.core.ask, tutor.aim.sheet = fake_ask, make_sheet

asked.clear()
api._cfg["program"], api._mouse_running = "unity", True
replies[:] = ['```actions\n{"say": "Готово", "do": [], "done": true}\n```']
api._mouse_worker("k4", "Добавить Rigidbody", 99, "окно Unity")
check("Unity: its own guide and keys", asked and asked[0][0] == ms.UNITY_PROMPT and "W перемещение" in asked[0][0] and "Add Component" in asked[0][0] and "Illustrator" not in asked[0][0] and "%" not in asked[0][0])
del api._cfg["program"]
js.clear()
asked.clear()
fin.esc = True
api._mouse_running = True
api._mouse_stop.clear()
replies[:] = ['```actions\n{"say": "Жму", "do": [{"click": [10, 10]}], "done": false}\n```'] * 3
api._mouse_worker("k2", "что-то", 99, "окно")
done = [a for a in js if a[0] == "mouseDone"][-1]
check("worker: Esc stops the whole show", done[2] is False and "Остановлено" in done[3], str(done))
fin.esc = False

# Другой документ в той же вкладке, пока отвечала модель: не нажимаем.
js.clear()
asked.clear()
fin.events.clear()
api._mouse_running = True
api._mouse_stop.clear()
replies[:] = ['```actions\n{"say": "Беру кисть", "do": [{"click": [10, 10]}], "done": false}\n```']
target = ("Кот.psd", 17, "Фон", 1)
targets = iter([target, ("Кот.psd", 19, "Фон", 1)])
tutor.photoshop.document_target = lambda: next(targets)
tutor.wincapture.is_photoshop_window = lambda h: True
api._mouse_worker("ps_task", "Выбрать кисть", 99, "окно Photoshop", target)
done = [a for a in js if a[0] == "mouseDone"][-1]
check("Photoshop: its own shortcut map", asked and "B кисть" in asked[0][0] and "Illustrator" not in asked[0][0])
check("Photoshop: no clicks if document changed during model response",
      done[2] is False and "сменился" in done[3] and not fin.events, str(done))

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
