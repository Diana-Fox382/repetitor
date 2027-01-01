"""Режим «Проведи мышкой»: модель сама двигает мышь и нажимает клавиши в окне программы.

Ход работы: снимок окна -> модель отвечает блоком ```actions с парой действий ->
репетитор медленно и видимо их выполняет -> новый снимок -> и так, пока модель не
скажет, что готово. Остановить можно в любой момент: Esc или просто пошевелить мышью.

Здесь лежит то, что от Windows не зависит (разбор и проверка действий, инструкция
модели), и тонкий слой над SendInput, который работает только в Windows.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import sys
import time

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"

MAX_ROUNDS = 15
MAX_ACTIONS = 20
MOVE_MS = 350           # сколько едет курсор к точке: так за ним видно
USER_MOVE_PX = 25       # если мышь ушла дальше, значит, её двигает человек: стоп

_GUIDE = """Ты ведёшь мышкой и клавиатурой в её программе (%APP%), чтобы показать, как сделать задачу. Она смотрит на экран.

Каждый раз ты получаешь свежий снимок окна этой программы и список уже сделанных шагов. Ответь одной короткой фразой по-русски о том, что делаешь сейчас, и блоком:

```actions
{"say": "Беру инструмент Перо", "do": [{"key": "p"}, {"click": [640, 360]}], "done": false}
```

Действия (координаты в пикселях присланного снимка, от его левого верхнего угла):
- {"move": [x, y]}: подвести курсор
- {"click": [x, y]}, {"double": [x, y]}, {"right": [x, y]}: щелчок, двойной щелчок, правый щелчок
- {"drag": [[x1, y1], [x2, y2], ...]}: протащить с зажатой левой кнопкой через точки (для кривой у Пера: точка нажатия и куда тянуть ручку)
- {"key": "ctrl+z"}: клавиша или сочетание: буквы, цифры, enter, esc, tab, space, backspace, delete, стрелки up/down/left/right, f1-f12, с ctrl/shift/alt
- {"type": "текст"}: напечатать текст в активное поле
- {"scroll": [x, y, -3]}: прокрутка колесом (минус вниз)
- {"wait": 0.5}: подождать, до 3 секунд

Правила:
- Делай маленькие шаги: от 1 до 6 действий за раз, потом смотри на новый снимок и проверяй, что получилось.
- Инструменты выбирай горячими клавишами, если они есть (%TOOLS%): это надёжнее, чем искать иконку.
- Целься в середину кнопок и полей. Если на новом снимке видно, что вышло не то, исправь (ctrl+z) и попробуй иначе.
- Когда задача выполнена, ответь "done": true, "do": [] и в "say" коротко, что получилось. Если сделать не выходит или что-то непонятно, тоже "done": true и в "say" объясни почему.
- Нельзя: сохранять, закрывать, экспортировать и печатать файлы, закрывать программу, переключаться в другие программы, работать за пределами этого окна, удалять её работу, если она прямо не просила. Не делай больше, чем в задаче.
- Не используй длинное тире.
"""

AGENT_PROMPT = _GUIDE.replace("%APP%", "чаще всего Adobe Illustrator").replace(
    "%TOOLS%", "V выделение, A прямое выделение, P перо, M прямоугольник, L эллипс, T текст")
PHOTOSHOP_PROMPT = _GUIDE.replace("%APP%", "Adobe Photoshop").replace(
    "%TOOLS%", "V перемещение, B кисть, M выделение, L лассо, P перо, T текст") + (
    "- Убедись, что это окно Photoshop и открыт нужный документ. Перед правкой проверь активный слой, "
    "миниатюру маски и выделение. Для рисования создай новый слой. Не объединяй слои, не растрируй "
    "оригинал и не изменяй настройки программы. Если цель не ясна, остановись и объясни почему.")

UNITY_PROMPT = _GUIDE.replace("%APP%", "редактор Unity").replace(
    "%TOOLS%", "когда активно окно Scene: Q рука, W перемещение, E поворот, R масштаб, T прямоугольник, F показать выбранный объект") + (
    "- Убедись, что это окно редактора Unity. Если игра запущена (кнопка Play вверху подсвечена), останови её этой кнопкой: правки во время игры не сохраняются.\n"
    "- Раскладка окон бывает разной: ищи Hierarchy, Inspector, Project и Scene по подписям вкладок. Сначала выбери объект в Hierarchy, потом меняй его в Inspector.\n"
    "- Число в поле Inspector: щелчок по полю, ctrl+a, напечатать, enter. Компонент: кнопка Add Component внизу Inspector, напечатать название, enter.\n"
    "- Меню открывай щелчком и ищи пункт на новом снимке. Буквы W, E, R переключают инструмент, только если до этого щёлкнуть по окну Scene, а не по текстовому полю.\n"
    "- Клавишу delete не нажимай, если в задаче не просят что-то убрать. Файлы в окне Project не переноси и не удаляй. Код скриптов не печатай: их пишут в редакторе кода.")


BLOCKED_KEYS = {
    "alt+f4", "ctrl+q", "ctrl+w", "ctrl+f4", "ctrl+s", "ctrl+shift+s", "ctrl+alt+s", "ctrl+alt+shift+s",
    "ctrl+p", "ctrl+o", "ctrl+alt+delete", "ctrl+shift+esc", "alt+tab", "alt+esc", "ctrl+esc",
}
_MODS = ("ctrl", "shift", "alt")
_NAMED_KEYS = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12,
    "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "\\": 0xDC,
    "-": 0xBD, "=": 0xBB, "`": 0xC0, "+": 0xBB,
}
for _i in range(1, 25):
    _NAMED_KEYS[f"f{_i}"] = 0x6F + _i


class ActionError(ValueError):
    pass


def normalize_key(combo: str) -> str:
    parts = [p.strip().lower() for p in str(combo).replace(" ", "").split("+") if p.strip()]
    if str(combo).strip().endswith("++"):   # «ctrl++»: плюс как клавиша
        parts.append("+")
    mods = [m for m in _MODS if m in parts]
    rest = [p for p in parts if p not in _MODS]
    if any(p in ("win", "cmd", "meta", "super") for p in rest):
        return "win"
    return "+".join(mods + rest)


def key_codes(combo: str) -> tuple[list[int], int]:
    """«ctrl+shift+o» -> ([коды модификаторов], код клавиши)."""
    norm = normalize_key(combo)
    if norm == "win" or not norm:
        raise ActionError(f"клавиша «{combo}» не разрешена")
    parts = norm.split("+") if norm != "+" else ["+"]
    if norm.endswith("++"):
        parts = norm[:-2].split("+") + ["+"]
    mods = [_NAMED_KEYS[p] for p in parts if p in _MODS]
    keys = [p for p in parts if p not in _MODS]
    if len(keys) != 1:
        if not keys and mods:
            return [], mods[-1]
        raise ActionError(f"непонятная клавиша «{combo}»")
    k = keys[0]
    if k in _NAMED_KEYS:
        return mods, _NAMED_KEYS[k]
    if len(k) == 1 and ("a" <= k <= "z" or "0" <= k <= "9"):
        return mods, ord(k.upper())
    raise ActionError(f"непонятная клавиша «{combo}»")


def _point(v, w: int, h: int) -> tuple[float, float]:
    if not isinstance(v, (list, tuple)) or len(v) < 2:
        raise ActionError("нужна точка [x, y]")
    x, y = float(v[0]), float(v[1])
    if not (0 <= x <= w and 0 <= y <= h):
        raise ActionError(f"точка ({x:.0f}, {y:.0f}) за пределами окна {w}x{h}")
    return x, y


def validate(actions: list, w: int, h: int) -> list[tuple]:
    """Проверяет действия модели. Возвращает список (вид, данные) или бросает ActionError."""
    if not isinstance(actions, list):
        raise ActionError("do должен быть списком")
    if len(actions) > MAX_ACTIONS:
        raise ActionError(f"слишком много действий за раз ({len(actions)}), не больше {MAX_ACTIONS}")
    out = []
    for a in actions:
        if not isinstance(a, dict) or len(a) != 1:
            raise ActionError(f"непонятное действие {a!r}")
        kind, v = next(iter(a.items()))
        if kind in ("move", "click", "double", "right"):
            out.append((kind, _point(v, w, h)))
        elif kind == "drag":
            if not isinstance(v, list) or len(v) < 2:
                raise ActionError("drag: нужно хотя бы две точки")
            out.append(("drag", [_point(p, w, h) for p in v]))
        elif kind == "key":
            norm = normalize_key(v)
            if norm in BLOCKED_KEYS or norm == "win":
                raise ActionError(f"сочетание {v} запрещено")
            key_codes(v)
            out.append(("key", norm))
        elif kind == "type":
            text = str(v)
            if len(text) > 500:
                raise ActionError("слишком длинный текст")
            out.append(("type", text))
        elif kind == "scroll":
            if not isinstance(v, (list, tuple)) or len(v) < 3:
                raise ActionError("scroll: нужно [x, y, щелчки]")
            x, y = _point(v[:2], w, h)
            out.append(("scroll", (x, y, max(-20, min(20, int(v[2]))))))
        elif kind == "wait":
            out.append(("wait", max(0.0, min(3.0, float(v)))))
        else:
            raise ActionError(f"неизвестное действие «{kind}»")
    return out


_ACTIONS_RE = re.compile(r"```[ \t]*actions[^\n]*\n(.*?)```", re.S | re.I)


def parse_reply(text: str) -> dict:
    """Ответ модели -> {"say", "do", "done"}. Терпит запятые в конце и комментарии."""
    m = _ACTIONS_RE.search(text or "")
    raw = m.group(1) if m else None
    if raw is None:
        m2 = re.search(r"\{.*\}", text or "", re.S)
        raw = m2.group(0) if m2 else None
    if raw is None:
        raise ActionError("в ответе нет блока actions")
    raw = re.sub(r"//[^\n]*", "", raw)
    raw = re.sub(r",\s*([\]}])", r"\1", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ActionError(f"блок actions не разобрался: {e.msg}") from e
    if not isinstance(data, dict):
        raise ActionError("блок actions должен быть объектом")
    say = str(data.get("say") or "").strip()
    if not say:
        before = (text or "")[: m.start()] if m else ""
        say = before.strip().splitlines()[0] if before.strip() else ""
    return {"say": say[:200], "do": data.get("do") or [], "done": bool(data.get("done"))}


def ease(t: float) -> float:
    return 0.5 - math.cos(math.pi * max(0.0, min(1.0, t))) / 2


def path_points(a: tuple[float, float], b: tuple[float, float], steps: int) -> list[tuple[int, int]]:
    """Плавный путь курсора от a к b (ускорение и торможение)."""
    return [(round(a[0] + (b[0] - a[0]) * ease(i / steps)), round(a[1] + (b[1] - a[1]) * ease(i / steps)))
            for i in range(1, steps + 1)]


class Stopped(Exception):
    pass


# ----------------------------------------------------------------- ввод в Windows

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
VK_ESCAPE = 0x1B


class WinInput:
    """Настоящие мышь и клавиатура Windows."""

    def _send(self, *inputs):
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    def cursor(self) -> tuple[int, int]:
        p = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def set_cursor(self, x: int, y: int) -> None:
        user32.SetCursorPos(int(x), int(y))

    def button(self, which: str, down: bool) -> None:
        flag = {("left", True): MOUSEEVENTF_LEFTDOWN, ("left", False): MOUSEEVENTF_LEFTUP,
                ("right", True): MOUSEEVENTF_RIGHTDOWN, ("right", False): MOUSEEVENTF_RIGHTUP}[(which, down)]
        i = INPUT(type=INPUT_MOUSE)
        i.mi = MOUSEINPUT(0, 0, 0, flag, 0, 0)
        self._send(i)

    def wheel(self, clicks: int) -> None:
        i = INPUT(type=INPUT_MOUSE)
        i.mi = MOUSEINPUT(0, 0, ctypes.c_uint32(120 * clicks).value, MOUSEEVENTF_WHEEL, 0, 0)
        self._send(i)

    def key(self, vk: int, down: bool) -> None:
        i = INPUT(type=INPUT_KEYBOARD)
        i.ki = KEYBDINPUT(vk, 0, 0 if down else KEYEVENTF_KEYUP, 0, 0)
        self._send(i)

    def char(self, ch: str) -> None:
        down, up = INPUT(type=INPUT_KEYBOARD), INPUT(type=INPUT_KEYBOARD)
        down.ki = KEYBDINPUT(0, ord(ch), KEYEVENTF_UNICODE, 0, 0)
        up.ki = KEYBDINPUT(0, ord(ch), KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
        self._send(down, up)

    def esc_pressed(self) -> bool:
        return bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)

    def pid_at(self, x: int, y: int) -> int:
        h = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        pid = wintypes.DWORD()
        if h:
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value

    def pid_of(self, hwnd: int) -> int:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def root_at(self, x: int, y: int) -> int:
        """Главное окно, которому принадлежит точка (кнопка внутри окна даёт само окно)."""
        h = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        return int(user32.GetAncestor(h, 2) or 0) if h else 0  # GA_ROOT


class Executor:
    """Выполняет проверенные действия: медленно, видимо, с проверкой на стоп."""

    def __init__(self, inp, to_screen, target_pid: int | None = None, should_stop=lambda: False,
                 sleep=time.sleep, move_ms: int = MOVE_MS, forbid_roots=()):
        self.inp, self.to_screen, self.target_pid = inp, to_screen, target_pid
        self.should_stop, self.sleep, self.move_ms = should_stop, sleep, move_ms
        # окна, куда мышь не нажимает никогда: само окно Репетитора (там кнопки уборки)
        self.forbid_roots = {int(h) for h in forbid_roots or () if h}
        self.expected: tuple[int, int] | None = None
        self.stop_reason = ""

    def check(self) -> None:
        if self.should_stop():
            self.stop_reason = self.stop_reason or "остановлено"
            raise Stopped(self.stop_reason)
        if self.inp.esc_pressed():
            self.stop_reason = "ты нажала Esc"
            raise Stopped(self.stop_reason)
        if self.expected:
            cx, cy = self.inp.cursor()
            if abs(cx - self.expected[0]) > USER_MOVE_PX or abs(cy - self.expected[1]) > USER_MOVE_PX:
                self.stop_reason = "ты взяла мышку"
                raise Stopped(self.stop_reason)

    def move_to(self, pt: tuple[float, float], dragging: bool = False) -> tuple[int, int]:
        sx, sy = self.to_screen(*pt)
        start = self.inp.cursor()
        steps = max(6, int(self.move_ms / 16 * (0.6 if dragging else 1)))
        for x, y in path_points(start, (sx, sy), steps):
            self.check()
            self.inp.set_cursor(x, y)
            self.expected = (x, y)
            self.sleep(self.move_ms / 1000 / steps)
        return int(round(sx)), int(round(sy))

    def guard_target(self, x: int, y: int) -> None:
        # окно Репетитора: туда мышь не нажимает, даже если его вдруг показали посреди показа
        root_at = getattr(self.inp, "root_at", None)
        if self.forbid_roots and root_at and root_at(x, y) in self.forbid_roots:
            self.stop_reason = "в этом месте окно Репетитора, в нём мышь не нажимает"
            raise Stopped(self.stop_reason)
        # своё окно с подписью пропускает мышь насквозь, его не считаем помехой
        if self.target_pid and self.inp.pid_at(x, y) not in (self.target_pid, os.getpid()):
            self.stop_reason = "в этом месте окно программы чем-то закрыто"
            raise Stopped(self.stop_reason)

    def click(self, pt, which="left", times=1):
        x, y = self.move_to(pt)
        self.guard_target(x, y)
        self.sleep(0.08)
        for i in range(times):
            self.inp.button(which, True)
            self.sleep(0.04)
            self.inp.button(which, False)
            self.sleep(0.07)

    def run(self, actions: list[tuple], on_action=None) -> int:
        """Выполняет действия, возвращает сколько выполнено. Бросает Stopped при остановке."""
        done = 0
        for kind, v in actions:
            self.check()
            if on_action:
                on_action(kind, v)
            if kind == "move":
                self.move_to(v)
            elif kind == "click":
                self.click(v)
            elif kind == "double":
                self.click(v, times=2)
            elif kind == "right":
                self.click(v, which="right")
            elif kind == "drag":
                x, y = self.move_to(v[0])
                self.guard_target(x, y)
                self.sleep(0.08)
                self.inp.button("left", True)
                try:
                    for p in v[1:]:
                        self.move_to(p, dragging=True)
                    self.sleep(0.06)
                finally:
                    self.inp.button("left", False)
            elif kind == "key":
                mods, vk = key_codes(v)
                for m in mods:
                    self.inp.key(m, True)
                self.inp.key(vk, True)
                self.sleep(0.03)
                self.inp.key(vk, False)
                for m in reversed(mods):
                    self.inp.key(m, False)
                self.sleep(0.12)
            elif kind == "type":
                for ch in v:
                    self.check()
                    self.inp.char(ch)
                    self.sleep(0.025)
            elif kind == "scroll":
                x, y, n = v
                self.move_to((x, y))
                self.inp.wheel(n)
                self.sleep(0.15)
            elif kind == "wait":
                end = time.monotonic() + v
                while time.monotonic() < end:
                    self.check()
                    self.sleep(0.05)
            done += 1
        return done
