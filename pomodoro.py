"""Помодоро: работа кругами и перерывы.

Помидор (25 минут работы), перерыв (5 минут), после каждых четырёх помидоров длинный перерыв (15).
Числа меняются в панели таймера.

Когда время вышло, таймер звенит один раз и ждёт: посреди линии бросать работу неудобно. Дальше она сама
нажимает «Отдыхать» или «Ещё 5 минут», а если отошла, следующий помидор без неё не начнётся. Кому удобнее
без нажатий, включает «Переходить самому»: тогда таймер ждёт только после длинного перерыва.

Время считает Python, а не страница: у свёрнутого окна WebView2 придерживает таймеры, и звонок мог бы
опоздать. Странице уходит «сколько осталось», секунды она досчитывает сама.

Сегодняшние помидоры лежат в pomodoro.json рядом с программой и никуда не отправляются.
"""
from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from pathlib import Path

log = logging.getLogger("tutor")

# настройка -> (от, до, по умолчанию); минуты, а every это «длинный перерыв после скольких помидоров»
NUMBERS = {"focus": (1, 180, 25), "short": (1, 60, 5), "long": (1, 120, 15), "every": (2, 8, 4)}
FLAGS = {"auto": False, "sound": True, "voice": True}
EXTRA = 5 * 60.0          # «Ещё 5 минут»
SLEEP_GAP = 90.0          # проверяем раз в несколько секунд; провал больше значит, что компьютер спал
RING_LIMIT = 60 * 60.0    # час не отвечает на звонок: ушла, таймер тихо заканчивает
RESUME_GAP = 10 * 60.0    # программу перезапустили (например, обновили): помидор продолжается
DAY_STARTS = 5            # «сегодня» начинается в пять утра: кто рисует ночью, в полночь счёт не теряет
SOON = 45.0            # за столько секунд до звонка сообщаем, что он скоро: голосу надо проснуться
TICK = 5.0


def options(cfg: dict | None) -> dict:
    """Настройки таймера из config.json (ключи pomodoro_*), с границами."""
    cfg = cfg or {}
    out = {}
    for k, (lo, hi, default) in NUMBERS.items():
        try:
            out[k] = max(lo, min(hi, int(float(str(cfg.get("pomodoro_" + k, default)).replace(",", ".")))))
        except (TypeError, ValueError, OverflowError):
            out[k] = default
    for k, default in FLAGS.items():
        out[k] = bool(cfg.get("pomodoro_" + k, default))
    return out


def merged(cfg: dict, data: dict | None) -> dict:
    """Что записать в config.json после правки в панели: только знакомые ключи, уже с границами."""
    data = {"pomodoro_" + k: v for k, v in (data or {}).items() if k in NUMBERS or k in FLAGS}
    return {"pomodoro_" + k: v for k, v in options({**cfg, **data}).items() if "pomodoro_" + k in data}


def minutes(n: int) -> str:
    """«1 минуту», «2 минуты», «5 минут»: после «отдохни» и «перерыв на»."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} минуту"
    return f"{n} минуты" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else f"{n} минут"


# Что говорит таймер: событие -> кто говорит -> варианты. «warm»: тёплый режим без выбранной роли.
# Фразы готовые, модель для них не нужна. О себе без рода: голос бывает и мужской, и женский.
PHRASES = {
    "short": {
        "": ("Время вышло. Отдохни {m}.", "Помидор готов. Перерыв на {m}."),
        "warm": ("Умничка, время вышло. Отдохни {m}.", "Ещё один помидор готов. Потянись и отдохни {m}."),
        "strict": ("Время. Перерыв на {m}.", "Помидор засчитан. Встань из-за стола на {m}."),
        "soft": ("Время вышло. Предлагаю отдохнуть {m}.", "Хорошо идёт. Сделай паузу на {m}, глазам это полезно."),
        "loving": ("Солнышко, время вышло. Отдохни {m}.", "Умница моя, ещё один помидор готов! Отдохни {m}."),
        "fan": ("Это было мощно! Отдохни {m}, ты заслужила.", "Ещё один помидор! Как ты это делаешь? Перерыв на {m}."),
    },
    "long": {
        "": ("Серия закончена. Теперь длинный перерыв на {m}.", "Вот и вся серия. Отдохни как следует, {m}."),
        "warm": ("Вот это серия, умничка! Длинный перерыв на {m}.", "Столько сделано. Отдохни как следует, {m}."),
        "strict": ("Серия закончена. Длинный перерыв на {m}.", "Хорошая работа. Длинный перерыв, {m}."),
        "soft": ("Серия готова. Теперь можно отдохнуть подольше, {m}.", "Ты хорошо поработала. Длинный перерыв на {m}."),
        "loving": ("Сколько ты сделала, моя хорошая! Длинный перерыв на {m}.", "Целая серия, зайка! Отдохни как следует, {m}."),
        "fan": ("Целая серия, это же рекорд выдержки! Длинный перерыв на {m}.", "Вот это сила воли! Отдохни {m}, ты заслужила."),
    },
    "focus": {
        "": ("Перерыв закончился. Продолжим?", "Отдохнула? Можно начинать следующий помидор."),
        "warm": ("Перерыв закончился. Давай дальше вместе?", "Отдохнула, солнце? Продолжим потихоньку."),
        "strict": ("Перерыв закончен. Продолжаем.", "Время вышло. За работу."),
        "soft": ("Перерыв закончился. Начнём, когда будешь готова.", "Отдохнула? Можно потихоньку продолжать."),
        "loving": ("Отдохнула, моя хорошая? Давай продолжим.", "Перерыв закончился, солнышко. Продолжим вместе?"),
        "fan": ("Перерыв всё! Не терпится увидеть, что будет дальше.", "Отдохнула? Тогда продолжаем, самое интересное впереди!"),
    },
}


def speaker(role: str | None, friendly: bool) -> str:
    """Кто говорит, когда время вышло. Ласковые слова («умничка», «солнышко») только при включённой настройке
    «Общаться нежно»: без неё любящий учитель здесь говорит как мягкий, а кто без роли, по-обычному."""
    if role == "loving" and not friendly:
        return "soft"
    return role or ("warm" if friendly else "")


def phrase(state: dict, who: str = "", rng=random) -> str:
    """Что сказать, когда время вышло: про то, что идёт дальше (перерыв, длинный перерыв или работа)."""
    to = state["phase"] if state["status"] == "run" else state["next"]  # переходит сам: дальше уже началось
    lines = PHRASES[to]
    return rng.choice(lines.get(who) or lines[""]).format(m=minutes(state["opts"][to]))


class Timer:
    """Сам отсчёт, без потоков и окна. Часы передаются снаружи, поэтому в тестах их крутят руками."""

    def __init__(self, opts: dict | None = None, clock=time.monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self.opts = opts or options(None)
        self.status = "idle"    # idle, run, pause, ring (время вышло, ждём её)
        self.phase = "focus"    # focus, short, long
        self.left = self.total = self.over = 0.0
        self.series = 0         # помидоров подряд, до длинного перерыва
        self.counted = False    # этот помидор уже засчитан: «Ещё 5 минут» второй раз его не считает
        self.day, self.done, self.work = self._today(), 0, 0.0  # сегодня: помидоры и секунды работы
        self._at = clock()

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.wall() - DAY_STARTS * 3600))

    def _pass(self, dt: float) -> None:
        if self.status == "run":
            if self.phase == "focus":
                self.work += min(dt, self.left)
            self.left = max(0.0, self.left - dt)
        elif self.status == "ring":
            self.over += dt

    def tick(self) -> str:
        """Сдвинуть время. Возвращает событие: focus_end, break_end, slept, gone или пусто."""
        now = self.clock()
        dt, self._at = max(0.0, now - self._at), now
        day = self._today()
        if day != self.day:
            self.day, self.done, self.work = day, 0, 0.0
        if self.status == "run" and dt > SLEEP_GAP:  # сон работой не считаем
            self.status = "pause"
            return "slept"
        self._pass(dt)
        if self.status == "run" and self.left <= 0:
            return self._finish()
        if self.status == "ring" and self.over > RING_LIMIT:
            self._reset()
            return "gone"
        return ""

    def _finish(self) -> str:
        event = "break_end"
        if self.phase == "focus":
            event = "focus_end"
            if not self.counted:
                self.counted = True
                self.series += 1
                self.done += 1
        if self.opts["auto"] and self.phase != "long":  # после длинного всегда ждём её: забытый таймер не звенит всю ночь
            self._begin(self.after())
        else:
            self.status, self.over = "ring", 0.0
        return event

    def after(self) -> str:
        """Что будет после этой части."""
        if self.phase != "focus":
            return "focus"
        return "long" if self.series >= self.opts["every"] else "short"

    def _begin(self, phase: str) -> None:
        if self.phase == "long" and phase == "focus":
            self.series = 0
        self.status, self.phase, self.counted, self.over = "run", phase, False, 0.0
        self.left = self.total = self.opts[phase] * 60.0

    def _reset(self) -> None:
        self.status, self.phase, self.series, self.counted = "idle", "focus", 0, False
        self.left = self.total = self.over = 0.0

    def act(self, name: str) -> str:
        """Кнопка: start, toggle (пауза и дальше), next (к перерыву или к работе), more (ещё 5 минут), stop.
        Любое другое имя только сверяет время: так панель узнаёт сегодняшний счёт, если окно открыто с вечера.
        Если событие случилось раньше нажатия (время как раз вышло, компьютер спал), нажатие не считается."""
        event = self.tick()
        if event:
            return event
        if name == "start" and self.status == "idle":
            self._begin("focus")
        elif name == "toggle" and self.status in ("run", "pause"):
            self.status = "pause" if self.status == "run" else "run"
        elif name == "next" and self.status != "idle":
            self._begin(self.after())
        elif name == "more" and self.status == "ring":
            self.status, self.over = "run", 0.0
            self.left = self.total = EXTRA
        elif name == "stop":
            self._reset()
        return ""

    def state(self) -> dict:
        """Всё, что нужно окну."""
        return {"status": self.status, "phase": self.phase, "left": round(self.left, 1), "total": self.total,
                "over": round(self.over, 1), "series": self.series, "counted": self.counted, "next": self.after(),
                "done": self.done, "work": int(self.work), "opts": dict(self.opts)}

    # ------------------------------------------------------------ файл

    def dump(self) -> dict:
        out = {"v": 1, "day": self.day, "done": self.done, "work": int(self.work)}
        if self.status != "idle":
            out["session"] = {"status": self.status, "phase": self.phase, "left": self.left, "total": self.total,
                              "over": self.over, "series": self.series, "counted": self.counted, "at": self.wall()}
        return out

    def load(self, data: dict) -> None:
        if data.get("day") == self.day:
            self.done, self.work = max(0, int(data["done"])), max(0.0, float(data["work"]))
        s = data.get("session")
        gap = self.wall() - float(s["at"]) if s else -1
        if not 0 <= gap <= RESUME_GAP or s["status"] not in ("run", "pause", "ring") or s["phase"] not in PHRASES:
            return
        left, total, over = (max(0.0, float(s[k])) for k in ("left", "total", "over"))
        series, counted = max(0, int(s["series"])), bool(s["counted"])
        self.status, self.phase, self.series, self.counted = s["status"], s["phase"], series, counted
        self.left, self.total, self.over = left, total, over
        self._pass(gap)  # пока программа перезапускалась, время шло


class Pomodoro:
    """Таймер с потоком: ждёт, когда выйдет время, сообщает об этом и помнит сегодняшний счёт."""

    def __init__(self, path: Path, cfg: dict | None = None, on_event=None, timer: Timer | None = None):
        self.path = Path(path)
        self.timer = timer or Timer()
        self.timer.opts = options(cfg)
        self._on_event = on_event or (lambda event, state: None)
        self._cond = threading.Condition()
        self._thread = None
        self._closed = False
        self._soon = False      # о том, что звонок скоро, уже сказали
        try:
            if self.path.exists():
                self.timer.load(json.loads(self.path.read_text("utf-8")))
        except Exception:  # испорченный файл не должен мешать запуску: счёт просто начнётся заново
            log.exception("pomodoro.json")

    def state(self) -> dict:
        with self._cond:
            return self._state()

    def _state(self) -> dict:
        # время с последней проверки ещё не учтено: показываем уже с ним, но события оставляем tick()
        t = self.timer
        st, dt = t.state(), max(0.0, t.clock() - t._at)
        if st["status"] == "run" and dt <= SLEEP_GAP:
            st["left"] = round(max(0.0, t.left - dt), 1)
        elif st["status"] == "ring":
            st["over"] = round(t.over + dt, 1)
        return st

    def act(self, name: str) -> dict:
        with self._cond:
            event = self.timer.act(name)
            if event or name != "look":
                self._save()
            state = self._state()
        self.start()
        if event:
            self._on_event(event, state)
        return state

    def set_options(self, cfg: dict) -> dict:
        """Новые минуты начнут действовать со следующей части: та, что идёт, не прыгает."""
        with self._cond:
            self.timer.opts = options(cfg)
            return self._state()

    def poll(self) -> str:
        """Одна проверка времени."""
        with self._cond:
            event = self.timer.tick()
            if event:
                self._save()
            state = self._state()
            soon = state["status"] == "run" and state["left"] <= SOON
            first, self._soon = soon and not self._soon, soon
        if event:
            self._on_event(event, state)
        elif first:
            self._on_event("soon", state)
        return event

    def start(self) -> None:
        """Следить за временем, если есть за чем. Лишний вызов не мешает."""
        with self._cond:
            if self._thread is None and not self._closed and self.timer.status in ("run", "ring"):
                self._thread = threading.Thread(target=self._loop, daemon=True, name="pomodoro")
                self._thread.start()
            self._cond.notify_all()

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._closed or self.timer.status not in ("run", "ring"):
                    self._thread = None
                    return
                self._cond.wait(min(TICK, max(0.05, self._state()["left"])) if self.timer.status == "run" else TICK)
            try:
                self.poll()
            except Exception:
                log.exception("pomodoro")

    def close(self) -> None:
        """Окно закрывается: запомнить, где остановились."""
        with self._cond:
            if self._closed:
                return
            self._closed = True
            self.timer.tick()
            if self.timer.status != "idle":  # иначе всё уже записано, а если таймер не трогали, то и нечего
                self._save()
            self._cond.notify_all()

    def _save(self) -> None:
        try:
            tmp = self.path.with_name(self.path.name + ".part")
            tmp.write_text(json.dumps(self.timer.dump(), ensure_ascii=False), "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("pomodoro.json")
