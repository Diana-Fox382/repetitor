"""Репетитор, свёрнутый в маленький значок поверх остальных окон: бабочка, а в теме «Special for sis» черепок.

Щелчок открывает окно, значок можно перетащить куда удобно, правая кнопка показывает меню. Пока идёт помидор, под ним
время, а когда звенит, рядом появляется облачко с теми же кнопками, что и в окне.

Бабочка сидит смирно, чтобы не отвлекать: медленно взмахивает крыльями раз в полминуты, а пока идёт помидор, только если
навести на неё мышь. Часто машет, лишь когда летит: из шапки на своё место, вслед за мышью и когда звенит.

Mind решает, что значок делает и как выглядит в каждый миг. О Windows он не знает: часы и мышь ему передают.
EyeWindow это настоящее окно для него. Сам рисунок целиком в eye_art.py. Логотипом раньше был глаз, отсюда имена.
"""
from __future__ import annotations

import logging
import math
import random
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace

import eye_art as art
import overlay
import wincapture

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"

clock = time.perf_counter   # у monotonic в Windows до Python 3.13 шаг 16 мс: движение дёргалось бы
FRAME = 1 / 60
TICK_MS = 10            # будильник Windows ходит шагами около 16 мс: просим меньше, чтобы не терять каждый второй кадр
RING_FOR = 6.5          # столько звенит без остановки
RING_AGAIN = 20.0       # а потом коротко напоминает о себе раз в столько секунд
GRAB = 6.0              # сдвиг мыши, с которого это перетаскивание, а не щелчок: перо на планшете дрожит
SIDE, BELOW = 45.0, 74.0  # ближе к краю экрана середину значка не ставим; снизу место для времени
FLUTTER = .27           # столько длится один взмах в полёте


@dataclass(frozen=True)
class Nature:
    """Повадки. Ключ в rests это настроение: сколько секунд между взмахами (или морганиями), пусто: не шевелится."""
    lids: dict              # настроение -> как складываются крылья или закрываются глаза: (через сколько секунд, насколько)
    stir: float             # сколько длится взмах или моргание
    rests: dict
    flight: float           # сколько секунд летит из шапки окна на своё место
    near: float             # ближе этого замечает мышь (в точках)


BUTTERFLY = Nature(
    lids={"awake": ((.7, 0.0),), "paused": ((.8, .5),),
          "asleep": ((.8, .6), (1.4, .42), (2.8, .94)),     # клюёт носом и засыпает: перерыв
          "peeking": ((.5, .45),)},                         # спит, но мышь рядом: приоткрыла крылья
    stir=2.0, rests={"awake": (22, 45), "asleep": (18, 36)}, flight=1.0, near=150.0)
SKULL = Nature(
    lids={"awake": ((.26, -.06), (.5, 0.0)), "paused": ((.4, .3),), "asleep": ((.55, .56), (1.05, .36), (2.2, 1.0)),
          "peeking": ((.3, .42),)},
    stir=.31, rests={"awake": (3.2, 8), "working": (14, 30), "peeking": (3.2, 8)}, flight=.46, near=230.0)
NEVER = 1e9


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def away(rect: tuple, x: float, y: float) -> float:
    """Расстояние от точки до прямоугольника, внутри ноль."""
    return math.hypot(max(rect[0] - x, 0, x - rect[2]), max(rect[1] - y, 0, y - rect[3]))


class Mind:
    """act(имя): что она нажала. areas(): мониторы, как у wincapture.monitors()."""

    def __init__(self, act, areas, home: tuple | None = None, rng=random):
        self.act, self.areas, self.rng = act, areas, rng
        self.home = home                # куда его поставила она; None: ещё не двигала
        self.at = (0.0, 0.0)            # середина значка в пикселях экрана
        self.work = (0, 0, 1280, 720)
        self.theme, self.nature, self.paint = "classic", BUTTERFLY, None
        self.still = False              # в Windows выключена анимация: без движений
        self.timer: dict | None = None  # состояние помидора и когда оно пришло
        self.timer_at = 0.0
        self._reset(0.0)

    def _reset(self, now: float) -> None:
        self.mood = "awake"
        self.path = [(now, 0.0)]        # крылья или глаза: точки во времени
        self.look = (0.0, 0.0)
        self.zoom, self.tilt, self.spin, self.rush = 1.0, 0.0, 0.0, 0.0
        self.air, self.beats = 0.0, 0.0     # насколько она сейчас в полёте и сколько взмахов сделала
        self.stir_at, self.next_stir, self.stir_as = -99.0, now + 2.2, "awake"
        self.touched = False            # мышь уже была на ней: на каждый заход один взмах
        self.shown, self.start = now, None
        self.ring_at, self.ring_for = None, RING_FOR
        self.talk: dict | None = None
        self.over = self.down = ""      # что под мышью и что зажато
        self.grab, self.moved = None, False
        self.frame, self.key, self.pos = None, None, self.at
        self.last = now
        self.seen = False               # заметил мышь

    # ------------------------------------------------------------ снаружи

    def appear(self, now: float, theme: str, timer: dict | None, near: tuple | None = None,
               start: tuple | None = None, still: bool = False) -> None:
        """Показаться. near: точка на мониторе, где было окно. start: (x, y, размер) логотипа в шапке: оттуда он прилетит."""
        self.theme, self.still = theme if theme in art.THEMES else "classic", still
        self.nature = SKULL if self.theme == "sis" else BUTTERFLY
        self._reset(now)
        if self.nature is BUTTERFLY:    # прилетела, намахалась: следующий взмах нескоро
            self.next_stir = now + self.rng.uniform(*BUTTERFLY.rests["awake"])
        self.place(near)
        self.pos, self.start = self.at, start
        self.set_timer(now, timer)
        self.mood = self._mood()        # уже спит, если перерыв
        self.path = [(now, self.nature.lids[self.mood][-1][1])]

    def place(self, near: tuple | None = None) -> None:
        """Встать на своё место: на том мониторе, где оставили, и не за краем."""
        mons = self.areas() or [{"work": (0, 0, 1280, 720), "scale": 1.0, "primary": True}]
        spot = self.home or near
        if spot:
            mon = min(mons, key=lambda m: away(m["work"], *spot))
        else:
            mon = next((m for m in mons if m.get("primary")), mons[0])
        self._on(mon)
        s, (left, top, right, bottom) = self.paint.s, self.work
        x, y = self.home or (right - 66 * s, top + (bottom - top) * .62)
        self.at = (clamp(x, left + SIDE * s, max(left + SIDE * s, right - SIDE * s)),
                   clamp(y, top + SIDE * s, max(top + SIDE * s, bottom - BELOW * s)))

    def _on(self, mon: dict) -> None:
        self.work = tuple(mon["work"])
        scale = mon.get("scale") or 1.0
        if self.paint is None or (self.paint.theme, self.paint.s) != (self.theme, scale):
            self.paint = art.painter(self.theme, scale)

    def set_timer(self, now: float, timer: dict | None) -> None:
        """Помидор: что сейчас идёт (pomodoro.state())."""
        self.timer, self.timer_at = timer, now
        if self.ring_at is not None and (timer or {}).get("status") != "ring":
            self.ring_at = None
            if self.talk and self.talk["ring"]:
                self.hush(now)

    def ring(self, now: float, timer: dict, text: str) -> None:
        """Время вышло: зазвенеть и показать фразу. Если таймер перешёл дальше сам, кнопки не нужны."""
        self.set_timer(now, timer)
        waits = timer["status"] == "ring"
        self.ring_at, self.ring_for = now, RING_FOR if waits else 2.0
        go = "Отдыхать" if timer["phase"] == "focus" else "Работать"
        self.say(now, text, (("next", go), ("more", "Ещё 5 минут")) if waits else (), None if waits else 9.0, ring=waits)

    def say(self, now: float, text: str, buttons: tuple = (), seconds: float | None = None, ring: bool = False) -> None:
        self.talk = {"text": text, "buttons": tuple(buttons), "at": now, "until": now + seconds if seconds else None,
                     "gone": None, "ring": ring}

    def hush(self, now: float) -> None:
        """Убрать облачко."""
        if self.talk and self.talk["gone"] is None:
            self.talk["gone"] = now

    def menu(self) -> list:
        """Меню правой кнопки: (имя, надпись), None это черта."""
        t = self.timer or {}
        status, rest = t.get("status", "idle"), t.get("phase", "focus") != "focus"
        out = [("open", "Открыть Репетитор"), None]
        if status == "idle":
            out.append(("start", "Начать помидор"))
        elif status == "ring":
            out += [("next", "Работать" if rest else "Отдыхать"), ("more", "Ещё 5 минут")]
        else:
            out += [("toggle", "Пауза" if status == "run" else "Продолжить"), ("next", "К работе" if rest else "К перерыву")]
        if status != "idle":
            out.append(("stop", "Закончить помидоры"))
        return out + [None, ("quit", "Закрыть Репетитор")]

    # ------------------------------------------------------------ мышь (координаты экрана)

    def zone(self, x: float, y: float) -> str:
        """Что под мышью: имя кнопки, eye, pill, bubble или пусто."""
        zones = self.frame.zones if self.frame else {}
        x, y = x - self.pos[0], y - self.pos[1]
        names = [n for n in zones if n not in ("eye", "pill", "bubble")] + ["eye", "pill", "bubble"]
        return next((n for n in names if n in zones and zones[n][0] <= x < zones[n][2] and zones[n][1] <= y < zones[n][3]), "")

    def press(self, now: float, x: float, y: float) -> None:
        self.down, self.moved = self.zone(x, y), False
        self.grab = (x, y, *self.at, self.areas())

    def move(self, now: float, x: float, y: float) -> None:
        if self.down in ("eye", "pill"):
            gx, gy, ax, ay, mons = self.grab
            if not self.moved and math.hypot(x - gx, y - gy) >= GRAB * self.paint.s:
                self.moved, self.start = True, None
            if self.moved:
                self.at = (ax + x - gx, ay + y - gy)
                if mons:                # на соседнем мониторе может быть другой масштаб
                    self._on(min(mons, key=lambda m: away(m["work"], *self.at)))
        self.over = self.zone(x, y)

    def release(self, now: float, x: float, y: float) -> None:
        down, moved = self.down, self.moved
        self.down, self.moved = "", False
        if moved:
            self.home = self.at
            self.place()
            self.home = self.at
            self.act("moved")
        elif down and down == self.zone(x, y):
            if down in ("eye", "pill"):
                self.act("open")
            elif down != "bubble":
                self.hush(now)
                if down != "ok":
                    self.act(down)

    def leave(self) -> None:
        if not self.down:
            self.over = ""

    def cancel(self) -> None:
        """Мышь отобрали посреди нажатия: значок остаётся там, где он сейчас."""
        if self.moved:
            self.home = self.at
            self.place()
            self.act("moved")
        self.down, self.moved = "", False

    # ------------------------------------------------------------ каждый миг

    def _mood(self) -> str:
        t = self.timer or {}
        if self.ring_at is not None or t.get("status") not in ("run", "pause"):
            return "awake"
        if t["status"] == "pause":
            return "paused"
        if t["phase"] != "focus":
            return "peeking" if self.over in ("eye", "pill") or self.moved else "asleep"
        return "awake"

    def _lid(self, now: float) -> float:
        for (t0, a), (t1, b) in zip(self.path, self.path[1:]):
            if now < t1:
                return a + (b - a) * art.smooth((now - t0) / (t1 - t0))
        return self.path[-1][1]

    def _working(self) -> bool:
        """Идёт помидор: лишний раз не шевелимся, чтобы не отвлекать."""
        t = self.timer or {}
        return t.get("status") == "run" and t.get("phase") == "focus" and self.ring_at is None

    def _rest(self) -> tuple | None:
        """Сколько секунд сидеть до следующего взмаха или моргания. None: не шевелиться."""
        if self.still or (self.ring_at is not None and self.nature is BUTTERFLY):
            return None
        if self.mood == "awake" and self._working():
            return self.nature.rests.get("working")
        return self.nature.rests.get(self.mood)

    def _stir(self, now: float) -> tuple:
        """(насколько сейчас закрыты глаза или сложены крылья из-за моргания или взмаха, от 0 до 1; идёт ли он)."""
        rest = self._rest()
        touch = bool(self.over in ("eye", "pill") and not self.down)
        if self.nature is BUTTERFLY and touch and not self.touched and self.mood == "awake" and not self.still \
                and now - self.stir_at > self.nature.stir + .6:
            self.next_stir = now        # навели мышь: здоровается, даже если идёт помидор
            rest = rest or (NEVER, NEVER)
        self.touched = touch
        if rest is None:
            self.next_stir = NEVER
        elif self.next_stir == NEVER:
            self.next_stir = now + self.rng.uniform(*rest)
        if now >= self.next_stir:
            self.stir_at, self.stir_as = now, self.mood
            again = self.rng.random() < .16 and self.nature is SKULL and not self._working()    # иногда моргает дважды подряд
            self.next_stir = NEVER if rest[0] == NEVER else now + (.36 if again else self.rng.uniform(*rest))
        u, long = now - self.stir_at, self.nature.stir
        if u >= long:
            return 0.0, False
        if self.nature is SKULL:
            return art.smooth(u / .085) if u < .085 else 1.0 if u < .115 else 1 - art.smooth((u - .115) / .19), True
        return math.sin(math.pi * (u / long) ** .85) ** 2, True     # складывает чуть быстрее, чем раскрывает

    def _fly(self, now: float, dt: float) -> bool:
        """В полёте крылья машут часто, а когда она села, взмахи затихают. True: ещё машет."""
        if self.nature is SKULL or self.still:
            return False
        flying = self.moved or now - self.shown < self.nature.flight * .82
        self.air += (float(flying) - self.air) * (1 - math.exp(-(16 if flying else 4.5) * dt))
        self.beats += dt / FLUTTER * (.45 + .55 * self.air)
        if not flying and self.air < .03:
            self.air = self.beats = 0.0
        return self.air > 0

    def _ringing(self, now: float) -> tuple:
        """(секунда движения или None, через сколько начнётся следующее)."""
        if self.ring_at is None:
            return None, None
        length = art.RINGS[self.theme][0]
        u, whole = now - self.ring_at, max(1, round(self.ring_for / length)) * length
        if u < whole:
            return u % length, None
        if (self.timer or {}).get("status") != "ring":
            self.ring_at = None
            return None, None
        u = (u - whole) % (RING_AGAIN + length)
        return (u - RING_AGAIN, None) if u >= RING_AGAIN else (None, RING_AGAIN - u)

    def _clock(self, now: float) -> tuple:
        """(время под значком, через сколько оно сменится)."""
        t = self.timer
        if not t or t["status"] == "idle":
            return None, None
        gone, run, ring = now - self.timer_at, t["status"] == "run", t["status"] == "ring"
        sec = max(0.0, t["left"] - gone) if run else t["over"] + gone if ring else t["left"]
        n = math.floor(sec) if ring else math.ceil(sec)
        text = f"{'+' if ring else ''}{n // 60}:{n % 60:02d}"
        part = 1.0 if ring else 1 - sec / (t["total"] or 1)
        pill = art.Pill(text, round(part, 2), "work" if t["phase"] == "focus" else "rest", t["status"])
        return pill, (n + 1 - sec if ring else sec - n + 1 if sec > 0 else None) if run or ring else None

    def _speak(self, now: float) -> tuple:
        """(облачко, движется ли оно)."""
        t = self.talk
        if not t:
            return None, False
        if t["until"] and now >= t["until"]:
            self.hush(t["until"])
        show = art.smooth((now - max(t["at"], self.shown + self.nature.flight) - .12) / .2)     # сначала пусть прилетит
        if t["gone"] is not None:
            show = min(show, 1 - (now - t["gone"]) / .13)
            if show <= 0:
                self.talk = None
                return None, False
        if self.still:
            show = 1.0
        kind = "work" if (self.timer or {}).get("phase", "focus") == "focus" else "rest"
        bubble = art.Bubble(t["text"], t["buttons"], kind, hover=self.over, down=self.down)
        s, (left, top, right, bottom), (x, y) = self.paint.s, self.work, self.at
        w, h = self.paint.bubble_size(bubble)
        need = w + (self.paint.half + art.NEAR + 6) * s
        side = -1 if x - left >= need and (x > (left + right) / 2 or right - x < need) else 1
        up = clamp(0, (y + h / 2 - bottom) / s + 8, max((y + h / 2 - bottom) / s + 8, (y - h / 2 - top) / s - 8))
        return replace(bubble, side=side, up=round(up), show=round(show, 2)), show < 1

    def _gaze(self, dt: float, cursor: tuple | None) -> bool:
        """Повернуться к мыши, если она рядом: черепок смотрит, бабочка чуть наклоняется. True: ещё поворачивается."""
        if self.over and cursor and not self.down:
            self.over = self.zone(*cursor)      # мышь могла уйти молча
        aim, self.seen = (0.0, 0.0), False
        if cursor and self.mood in ("awake", "peeking"):
            dx, dy = (cursor[0] - self.at[0]) / self.paint.s, (cursor[1] - self.at[1]) / self.paint.s
            far = math.hypot(dx, dy)
            if self.over or self.down or (far < self.nature.near and not self._working()):
                self.seen = True
                k = min(1.0, far / 80) / max(far, 1)
                aim = (dx * k, dy * k)
        k = 1 - math.exp(-13 * dt)
        look = tuple(a + (b - a) * k for a, b in zip(self.look, aim))
        self.look = aim if self.still or math.dist(look, aim) < .015 else look
        return self.look != aim

    def _sway(self, dt: float) -> bool:
        """Под мышью он чуть больше, нажатый чуть меньше, а когда его несут, отстаёт и покачивается."""
        if self.still or self.theme == "sis":   # пиксели не растягиваем и не наклоняем
            return self.moved
        held = self.down in ("eye", "pill")
        want = .95 if held and not self.moved else 1.06 if held or self.over in ("eye", "pill") else 1.0
        zoom = self.zoom + (want - self.zoom) * (1 - math.exp(-20 * dt))
        self.zoom = want if abs(zoom - want) < .003 else zoom
        speed = (self.at[0] - self.pos[0]) / dt / self.paint.s if self.moved else 0.0
        self.rush += (speed - self.rush) * (1 - math.exp(-18 * dt))     # мышь шлёт сдвиги рывками
        lean = clamp(self.rush * .018, -16, 16) if self.moved else 0.0
        self.spin += ((lean - self.tilt) * 190 - self.spin * 15) * dt
        self.tilt += self.spin * dt
        if not lean and abs(self.tilt) < .25 and abs(self.spin) < 4:
            self.tilt = self.spin = 0.0
        return self.zoom != want or self.moved or self.tilt != 0

    def _arrive(self, now: float, pose: art.Pose) -> tuple:
        """Прилетает из шапки окна или появляется на месте. (поза, место, летит ли ещё)."""
        u, (x, y), long = now - self.shown, self.at, self.nature.flight
        if self.still or self.moved or u >= long:
            return pose, self.at, False
        if self.start and self.nature is BUTTERFLY:     # вспорхнула, полетела по дуге и мягко села
            p, s = art.smooth(u / long), self.paint.s
            x0, y0, size = self.start
            way, up = x - x0, math.sin(math.pi * p)
            x, y = x0 + way * p, y0 + (y - y0) * p - (30 * up + 7 * math.sin(math.tau * u / .36) * up) * s
            k = size / (self.paint.logo * s) * (1 - p) + p
            pose = replace(pose, angle=pose.angle + clamp(way / (9 * s), -15, 15) * up)
        elif self.start:
            p = 1 - (1 - u / long) ** 3
            x0, y0, size = self.start
            x, y = x0 + (x - x0) * p, y0 + (y - y0) * p - 26 * self.paint.s * math.sin(math.pi * p)
            k = size / (self.paint.logo * self.paint.s) * (1 - p) + p
        else:
            p = min(1.0, u / .36)
            k = max(.2, 1 + 2.4 * (p - 1) ** 3 + 1.4 * (p - 1) ** 2)
        # из шапки бабочка вылетает сразу видимой: в этот миг она лежит ровно на логотипе
        seen = 1.0 if self.start and self.nature is BUTTERFLY else min(1.0, u / .09)
        return replace(pose, sx=pose.sx * k, sy=pose.sy * k, alpha=seen), (x, y), True

    def step(self, now: float, cursor: tuple | None = None) -> tuple:
        """(следующий кадр или None, если ничего не изменилось; через сколько секунд позвать снова)."""
        dt, self.last = clamp(now - self.last, .001, 1 / 25), now
        mood = self._mood()
        if mood != self.mood:
            self.path = [(now, self._lid(now))] + [(now + t, v) for t, v in self.nature.lids[mood]]
            self.mood = mood
            if self.nature is BUTTERFLY and self.next_stir != NEVER:    # только что устроилась: пусть посидит
                self.next_stir = NEVER
        beat, wait_ring = self._ringing(now)
        lid, busy = self._lid(now), now < self.path[-1][0]
        stir, stirs = self._stir(now) if beat is None else (0.0, False)
        dozing = mood == "asleep" and not busy and self.nature is SKULL     # над черепком «z z»
        busy = any((busy, stirs, self._gaze(dt, cursor), self._sway(dt), self._fly(now, dt)))

        if beat is not None and not self.still:
            pose, busy = art.ring(self.theme, beat), True
            pose = replace(pose, angle=pose.angle + self.tilt)
        elif self.nature is BUTTERFLY:
            if stirs:       # во сне только чуть приоткрывает крылья
                lid = lid - .22 * stir if self.stir_as == "asleep" else max(lid, stir)
            lid += (.85 * art.flutter(self.beats, 1) - lid) * self.air
            pose = art.Pose(lid=art.level(lid) / art.LEVELS, angle=self.tilt + self.look[0] * 5,
                            dx=round(self.look[0] * 2, 1), dy=round(self.look[1] * 2, 1), sx=self.zoom, sy=self.zoom)
        else:
            lid = max(lid, stir)
            pose = art.Pose(lid=lid, look=self.look, angle=self.tilt, pivot=-1.0 if self.tilt else 0.0, sx=self.zoom,
                            sy=self.zoom, eyes=int(self.seen or self.moved), jaw=int(self.moved),
                            snore=int(now) % 3 if dozing else 0)
        pose, pos, flies = self._arrive(now, pose)
        self.pos = (round(pos[0]), round(pos[1]))
        pill, wait_clock = self._clock(now)
        if pill and beat is not None and not self.still:
            pill = replace(pill, pulse=round(.5 - .5 * math.cos(math.tau * beat / .9), 1))
        bubble, moves = self._speak(now)

        key, frame = (pose, pill, bubble, self.pos, self.paint), None
        if key != self.key:
            self.key = key
            self.frame = frame = self.paint.frame(pose, pill, bubble)
        if busy or flies or moves:
            return frame, FRAME
        waits = [w for w in (wait_clock, wait_ring) if w is not None]
        if self.next_stir != NEVER:
            waits.append(self.next_stir - now)
        if self.talk and self.talk["until"]:
            waits.append(self.talk["until"] - now)
        if cursor and mood in ("awake", "peeking") and not self.still and not self._working():
            waits.append(.1)                    # присматривает за мышью
        return frame, max(FRAME, min(waits, default=1.0))


# ----------------------------------------------------------------- окно Windows

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class TRACKMOUSEEVENT(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("hwndTrack", wintypes.HWND),
                    ("dwHoverTime", wintypes.DWORD)]

    user32.SetCapture.argtypes = [wintypes.HWND]
    user32.SetCapture.restype = wintypes.HWND
    user32.ReleaseCapture.argtypes = []
    user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetMessagePos.argtypes = []
    user32.GetMessagePos.restype = wintypes.DWORD
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.SetCursor.argtypes = [wintypes.HANDLE]
    user32.SetCursor.restype = wintypes.HANDLE
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    user32.TrackPopupMenuEx.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                        ctypes.c_void_p]
    user32.TrackPopupMenuEx.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL

WM_NULL, WM_CLOSE, WM_SETTINGCHANGE, WM_SETCURSOR, WM_MOUSEACTIVATE = 0x0000, 0x0010, 0x001A, 0x0020, 0x0021
WM_DISPLAYCHANGE, WM_TIMER = 0x007E, 0x0113
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONUP = 0x0200, 0x0201, 0x0202, 0x0205
WM_CAPTURECHANGED, WM_MOUSELEAVE, WM_DPICHANGED = 0x0215, 0x02A3, 0x02E0
MA_NOACTIVATE, TME_LEAVE = 3, 0x0002
IDC_ARROW, IDC_HAND = 32512, 32649
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x0002, 0x0080, 0x0100
SPI_GETCLIENTAREAANIMATION = 0x1042
WDA_NONE = 0


def covers(window: tuple, screen: tuple) -> bool:
    """Окно закрывает весь экран: фильм или игра."""
    return window[0] <= screen[0] and window[1] <= screen[1] and window[2] >= screen[2] and window[3] >= screen[3]


class EyeWindow(overlay.LayeredWindow):
    """on_action(имя) зовётся в своём потоке: open, start, toggle, next, more, stop, quit, moved."""
    CLASS, NAME = "RepetitorEye", "Значок репетитора"

    def __init__(self, on_action, home: tuple | None = None):
        super().__init__()
        self.on_action = on_action
        self.mind = Mind(self._act, wincapture.monitors, home)
        self.visible = self._wanted = False
        self._veiled = False        # под фильмом на весь экран прячемся
        self._checked = 0.0
        self._tracking = False
        self._period = 0            # на сколько миллисекунд заведён будильник

    @property
    def available(self) -> bool:
        return overlay.IS_WINDOWS

    def _act(self, name: str) -> None:
        threading.Thread(target=self.on_action, args=(name,), daemon=True, name="eye-" + name).start()

    # ---------- снаружи
    def show(self, theme: str, timer: dict | None, near: tuple | None = None, start: tuple | None = None) -> bool:
        """Показать значок. False: не вышло, тогда окно прятать нельзя."""
        if not self.available:
            return False
        self._start()
        if not self._hwnd:
            return False
        done, self._wanted = threading.Event(), True
        self._call(self._do_show, theme, timer, near, start, done)
        done.wait(8)                # при включении компьютера диск бывает занят
        return self.visible

    def hide(self) -> None:
        self.visible = self._wanted = False
        if self._hwnd:
            self._call(self._do_hide)

    def timer(self, state: dict) -> None:
        self._tell(lambda now: self.mind.set_timer(now, state))

    def ring(self, state: dict, text: str) -> None:
        self._tell(lambda now: self.mind.ring(now, state, text), top=True)

    def say(self, text: str, buttons: tuple = (), seconds: float | None = None) -> None:
        self._tell(lambda now: self.mind.say(now, text, buttons, seconds))

    def _tell(self, what, top: bool = False) -> None:
        def go():
            if self.visible:
                what(clock())
                if top:             # другое окно поверх всех могло его закрыть
                    self._checked = 0.0
                    self._on_top()
                self._tick()
        if self._hwnd:
            self._call(go)

    @contextmanager
    def unseen(self, rect: tuple):
        """На время снимка для нейросети значка на экране как будто нет. На снимках, которые она делает сама
        (Win+Shift+S, запись экрана), он остаётся."""
        shown = self.visible and not self._veiled
        m = self.mind
        reach = 90 * (m.paint.s if m.paint else 1)
        if not shown or not wincapture.rects_overlap((m.at[0] - 4 * reach, m.at[1] - reach, m.at[0] + 4 * reach,
                                                      m.at[1] + reach), rect):
            yield
            return
        out = bool(user32.SetWindowDisplayAffinity(self._hwnd, overlay.WDA_EXCLUDEFROMCAPTURE))
        if not out:                 # до Windows 10 2004 так нельзя: прячемся по-настоящему
            user32.ShowWindowAsync(self._hwnd, overlay.SW_HIDE)
        time.sleep(.08 if out else .3)
        try:
            yield
        finally:
            if out:
                user32.SetWindowDisplayAffinity(self._hwnd, WDA_NONE)
            elif self.visible:
                user32.ShowWindowAsync(self._hwnd, overlay.SW_SHOWNOACTIVATE)

    # ---------- поток окна
    def _do_show(self, theme, timer, near, start, done) -> None:
        try:
            self._tracking, self._veiled, self._period = False, False, 0
            self._checked = clock()
            self.mind.appear(clock(), theme, timer, near, start, still=not self._animated())
            self.visible = self._draw() and self._wanted    # пока рисовали первый кадр, могли передумать
            if self.visible:
                overlay.user32.ShowWindow(self._hwnd, overlay.SW_SHOWNOACTIVATE)
                self._on_top()
        finally:
            done.set()

    def _do_hide(self) -> None:
        if not self._wanted:        # пока сообщение шло, его могли показать снова
            overlay.user32.KillTimer(self._hwnd, 1)
            overlay.user32.ShowWindow(self._hwnd, overlay.SW_HIDE)

    def _on_top(self) -> None:
        overlay.user32.SetWindowPos(self._hwnd, overlay.HWND_TOPMOST, 0, 0, 0, 0,
                                    overlay.SWP_NOSIZE | overlay.SWP_NOMOVE | overlay.SWP_NOACTIVATE)

    def _draw(self) -> bool:
        """Следующий кадр на экран и будильник до следующего."""
        frame, wait = self.mind.step(clock(), self._cursor())
        ok = True
        if frame:
            x, y = self.mind.pos
            ok = self._paint(frame.image, x + frame.x, y + frame.y)
        if not ok:                  # Windows сейчас не до картинок (например, экран заблокирован): попробуем позже
            self.mind.key, wait = None, 2.0
        self._alarm(1000 if self._veiled else TICK_MS if wait <= FRAME else int(wait * 1000) + 1)
        return ok

    def _alarm(self, ms: int) -> None:
        """Завести будильник. Идущий с тем же шагом не трогаем, иначе он каждый раз начинал бы отсчёт заново."""
        if ms != self._period:
            self._period = ms
            overlay.user32.SetTimer(self._hwnd, 1, ms, None)

    def _tick(self) -> None:
        if not self.visible:
            return
        now = clock()
        if now - self._checked >= 1:
            self._checked = now
            self._veil()
        self._draw()

    def _veil(self) -> None:
        """Поверх фильма или игры на весь экран значок нужен, только если идёт таймер."""
        hide = (self.mind.timer or {}).get("status", "idle") == "idle" and self._film()
        if hide != self._veiled:
            self._veiled = hide
            overlay.user32.ShowWindow(self._hwnd, overlay.SW_HIDE if hide else overlay.SW_SHOWNOACTIVATE)
            if not hide:
                self._on_top()

    def _film(self) -> bool:
        info = wincapture.window_info(wincapture.foreground_window())
        if not info or info["own"] or not info["visible"] or info["cls"] in wincapture.SHELL_CLASSES | {"#32769"}:
            return False            # рабочий стол и сама Windows тоже бывают во весь экран (#32769 это рабочий стол)
        x, y = self.mind.at         # развёрнутое окно с самоскрывающейся панелью задач это ещё не кино
        return covers(info["rect"], wincapture.monitor_rect_of((int(x), int(y), int(x) + 1, int(y) + 1))) \
            and not user32.IsZoomed(info["hwnd"])

    @staticmethod
    def _animated() -> bool:
        """Включена ли анимация в настройках Windows."""
        on = wintypes.BOOL(1)
        try:
            user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(on), 0)
        except Exception:
            log.debug("eye animation setting", exc_info=True)
        return bool(on.value)

    @staticmethod
    def _cursor() -> tuple:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def _message(self, msg, wp, lp):
        if msg == WM_TIMER:
            self._tick()
            return 0
        if msg == WM_MOUSEACTIVATE:     # щелчок не забирает фокус у программы, где она рисует
            return MA_NOACTIVATE
        if msg == WM_SETCURSOR:
            hand = self.mind.over not in ("", "bubble")
            user32.SetCursor(user32.LoadCursorW(None, IDC_HAND if hand else IDC_ARROW))
            return 1
        if msg in (WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP):
            self._mouse(msg)
            return 0
        if msg == WM_MOUSELEAVE:
            self._tracking = False
            self.mind.leave()
            self._tick()
            return 0
        if msg == WM_CAPTURECHANGED:
            self.mind.cancel()
            return 0
        if msg == WM_RBUTTONUP:
            self._popup()
            return 0
        if msg in (WM_DISPLAYCHANGE, WM_SETTINGCHANGE, WM_DPICHANGED):  # поменялись мониторы или панель задач
            if self.visible and not self.mind.down:
                self.mind.place()
                self._tick()
            return 0
        if msg == WM_CLOSE:
            self._act("quit")
            return 0
        return None

    def _mouse(self, msg: int) -> None:
        # где мышь была в миг сообщения, а не сейчас: компьютер занят, а быстрый рывок всё равно не потеряется
        p = user32.GetMessagePos()
        x, y = ctypes.c_short(p & 0xFFFF).value, ctypes.c_short(p >> 16 & 0xFFFF).value
        now = clock()
        if msg == WM_LBUTTONDOWN:
            self.mind.press(now, x, y)
            user32.SetCapture(self._hwnd)
        elif msg == WM_LBUTTONUP:
            self.mind.release(now, x, y)
            user32.ReleaseCapture()
        else:
            if not self._tracking:      # попросить Windows сказать, когда мышь уйдёт
                t = TRACKMOUSEEVENT()
                t.cbSize, t.dwFlags, t.hwndTrack = ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, self._hwnd
                self._tracking = bool(user32.TrackMouseEvent(ctypes.byref(t)))
            self.mind.move(now, x, y)
            if now - self.mind.last < .012:     # мышь шлёт сдвиги чаще, чем нужны кадры
                self._alarm(TICK_MS)
                return
        self._tick()

    def _popup(self) -> None:
        """Обычное меню Windows: им можно пользоваться и с клавиатуры."""
        items, menu = self.mind.menu(), user32.CreatePopupMenu()
        for i, item in enumerate(items, 1):
            user32.AppendMenuW(menu, MF_STRING if item else MF_SEPARATOR, i if item else 0, item[1] if item else None)
        user32.SetMenuDefaultItem(menu, 1, 0)
        was = user32.GetForegroundWindow()
        user32.SetForegroundWindow(self._hwnd)      # иначе меню не закроется щелчком мимо
        n = user32.TrackPopupMenuEx(menu, TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD, *self._cursor(), self._hwnd, None)
        user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
        name = items[n - 1][0] if 0 < n <= len(items) and items[n - 1] else ""
        if name != "open" and was:
            user32.SetForegroundWindow(was)         # вернуть фокус программе
        if name:
            self._act(name)
