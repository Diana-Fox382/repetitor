"""Перевод поверх живой страницы: надпись видна, только пока под ней тот самый текст, с которого её перевели.

Открылось меню, страница прокрутилась, сменилась реплика в игре: надписи на этом месте прячутся сами, остальные остаются.
Вернулся прежний текст, вернулась и надпись. Поэтому с переводом на экране можно работать, а не только смотреть на него.

Узнать, что сейчас под надписью, можно по-разному. Новая Windows умеет не показывать наш перевод на снимках экрана, и тогда
сравнивается само место. На старой перевод виден и на снимке, поэтому смотрим на картинку окна, которую отдаёт сама Windows,
а если и её нет, то на то, что вокруг надписи: рамки, значки, соседние кнопки. От окна программы этот модуль не зависит.
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import nullcontext

from PIL import Image

log = logging.getLogger("tutor")

SAME, ROUGH = .8, .5       # насколько кусочек строки должен быть похож на себя прежнего, от 0 до 1: на ровном фоне и на пёстром
NOISE = 6.0                # меньший разброс яркости это ровный фон, а не рисунок
ACTIVE, CALM = .5, 2.0     # как часто смотреть, секунд: пока человек что-то делает и пока ничего не трогает
ALONE = 8.0                # столько секунд ни одной надписи на месте: перевод больше не нужен
GROW = 1.1                 # сколько места вокруг надписи считать её окрестностью, в высотах строки


def _like(was, now) -> float:
    """Похожи ли рисунки двух кусочков, от 0 до 1. Цвет не важен: кнопка под мышкой посветлела или перевернула цвета, а
    надпись на ней прежняя."""
    a, b = was - was.mean(), now - now.mean()
    p, q = float((a * a).sum()), float((b * b).sum())
    return 0.0 if q < NOISE ** 2 * b.size else abs(float((a * b).sum())) / (p * q) ** .5


class Plate:
    """Одна надпись: где был её текст и как он выглядел."""

    def __init__(self, np, n: int, grey, cores: list, drawn: list, flat: bool = True, corner: tuple = (0, 0)):
        """cores: строки оригинала, drawn: что занимает на листе перевод, flat: фон под текстом ровный. corner: какой точке снимка
        отвечает левый верхний угол grey."""
        cx, cy = corner
        high, wide = grey.shape[0] + cy, grey.shape[1] + cx

        def cut(ys, xs):
            return grey[ys.start - cy:ys.stop - cy, xs.start - cx:xs.stop - cx]
        self.cores, self.drawn, self.enough = cores, list(drawn), SAME if flat else ROUGH
        l, t, r, b = cores[0]
        self.n, self.middle = n, ((l + r) // 2, (t + b) // 2)
        self.points = [(round(l + (r - l) * k), (t + b) // 2) for l, t, r, b in cores + self.drawn for k in (.08, .5, .92)]
        self.windows: tuple = ()                                       # чьё это место на экране
        self.tiles, self.blank, self.room = [], [], []
        for l, t, r, b in cores:
            l, t, r, b = max(0, l - 1), max(0, t - 1), min(wide, r + 1), min(high, b + 1)
            h = b - t
            k = max(1, round((r - l) / (max(8, h * .9) if flat else max(24, h * 3))))   # по буквам: поменялась одна цифра, и это уже видно
            for i in range(k):
                spot = slice(t, b), slice(l + (r - l) * i // k, l + (r - l) * (i + 1) // k)
                was = cut(*spot)
                if was.size and was.std() >= NOISE:
                    self.tiles.append((spot, was.copy()))
            side = max(5, round(h * .8))                               # строка могла стать длиннее: по краям от неё было пусто
            for x0, x1 in ((l - side, l), (r, r + side)):
                if flat and x0 >= cx and x1 <= wide and cut(slice(t, b), slice(x0, x1)).std() < NOISE:
                    self.blank.append((slice(t, b), slice(x0, x1)))
        for l, t, r, b in self.drawn if flat else ():                  # перевод длиннее оригинала занял пустое место рядом
            spot = slice(max(cy, t), min(high, b)), slice(max(cx, l), min(wide, r))
            free = np.ones((max(0, spot[0].stop - spot[0].start), max(0, spot[1].stop - spot[1].start)), bool)
            for x0, y0, x1, y1 in cores:
                free[max(0, y0 - 3 - spot[0].start):max(0, y1 + 3 - spot[0].start), max(0, x0 - 3 - spot[1].start):max(0, x1 + 3 - spot[1].start)] = False
            if free.sum() > 60 and cut(*spot)[free].std() < NOISE:
                self.room.append((spot, free))

    def look_around(self, np, grey, others: list) -> None:
        """Запомнить окрестность без самих надписей. others: что занимают на листе они все: со временем их становится больше."""
        cores = self.cores
        g = max(6, round(sorted(q[3] - q[1] for q in cores)[len(cores) // 2] * GROW))
        x, y = max(0, min(q[0] for q in cores) - 2 * g), max(0, min(q[1] for q in cores) - g)
        self.ring = slice(y, max(q[3] for q in cores) + g), slice(x, max(q[2] for q in cores) + 2 * g)
        was = grey[self.ring]
        self.free = np.ones(was.shape, bool)
        for l, t, r, b in others:
            if r > x and b > y:
                self.free[max(0, t - y):b - y, max(0, l - x):r - x] = False
        self.around = was[self.free].copy()

    def here(self, grey) -> bool:
        """Текст на своём месте."""
        if not all(_like(was, grey[spot]) >= self.enough for spot, was in self.tiles):
            return False
        for spot in self.blank:                                        # мигающая палочка в поле ввода это ещё не текст
            now = grey[spot].astype("int16")
            if (abs(now - now[0, 0]).max(0) > 30).sum() > now.shape[0] * .25 + 1:
                return False
        return all(grey[spot][free].std() < NOISE * 2.5 for spot, free in self.room)

    def near(self, grey) -> bool | None:
        """То же ли вокруг надписи. None: по этому месту не понять, там пусто."""
        now = grey[self.ring][self.free]
        if now.size < 40:
            return None
        if self.around.std() < NOISE:                                  # было пусто: если что-то появилось, это уже не то место
            return None if now.std() < NOISE * 1.5 else False
        return _like(self.around, now) >= ROUGH


class LiveSheet:
    """Лист с переводом. Рисует его окно (update), а этот класс решает, что на нём сейчас видно."""

    def __init__(self, base: Image.Image, look, update, gone=lambda: None, tip=lambda text: None, idle=lambda: 0, wrap=nullcontext):
        """base: снимок, с которого переводим. look() -> None, если сейчас не посмотреть, или:
          картинка этого места сейчас;
          видно ли на ней то, что под переводом (иначе на ней сам перевод);
          None или функция (x, y) -> чьё окно сейчас в этой точке, 0: окно Репетитора.
        update(картинка): показать лист. gone(): ни одной надписи давно нет на месте, перевод больше не нужен. tip(текст): картинка с
        надписью о том, что сейчас происходит. idle(): отметка последнего действия человека."""
        import numpy as np
        self.np = np
        self.base, self.look, self.update, self.gone, self.tip, self.idle, self.wrap = base, look, update, gone, tip, idle, wrap
        self._around = False                  # знаем ли, что вокруг надписей: нужно только на старой Windows
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._plates: dict[int, Plate] = {}
        self._painter = None
        self._text = ""
        self._drawn = self._empty = 0.0       # когда лист рисовали и с какого времени на нём ничего нет
        self._last = None                     # что видели в прошлый раз: ничего не поменялось, и сравнивать незачем
        self.hidden: set[int] = set()
        self.done = False                     # перевод готов целиком
        self._runs = False

    # ---------------------------------------------------------------- что нарисовано
    def picture(self) -> Image.Image:
        with self._lock:
            out = self._painter.sheet.copy() if self._painter else Image.new("RGBA", self.base.size, (0, 0, 0, 0))
            for n in self.hidden:
                for box in self._painter.places.get(n, ()):
                    out.paste((0, 0, 0, 0), box)
            tip = self.tip(self._text) if self._text else None
            if tip and tip.width + 8 < out.width and tip.height + 8 < out.height:
                out.alpha_composite(tip, ((out.width - tip.width) // 2, min(round(tip.height * .35), out.height - tip.height)))
            return out

    def _show(self) -> None:
        if not self._stop.is_set():
            self._drawn = time.monotonic()
            self.update(self.picture())

    def tell(self, text: str) -> None:
        """Надпись о том, что сейчас происходит, поверх листа."""
        with self._lock:
            if self._stop.is_set():
                return
            self._text = text
            self._show()

    def paint(self, painter, final: bool = False) -> None:
        """На листе прибавилось. Пока перевод печатается, перерисовываем не чаще четырёх раз в секунду."""
        with self._lock:
            if self._stop.is_set():
                return
            self._painter = painter
            self._learn()
            if final:
                self._text, self.done = "", True
            if final or time.monotonic() - self._drawn > .25:
                self._show()

    def _learn(self) -> None:
        """Запомнить, как выглядели места новых надписей."""
        places = self._painter.places
        cores = {b.n: [k.core for k in b.looks] for b in self._painter.found if b.n in places}
        flat = {b.n: all(k.flat for k in b.looks) for b in self._painter.found}
        fresh = [n for n in cores if n not in self._plates or self._plates[n].drawn != places[n]]
        if fresh:
            l, t, r, b = (f(c[i] for n in fresh for c in cores[n] + places[n]) for i, f in enumerate((min, min, max, max)))
            l, t = max(0, l - 40), max(0, t - 4)                       # на большом экране незачем брать его целиком ради одной строки
            grey = self.np.asarray(self.base.crop((l, t, min(self.base.width, r + 40), min(self.base.height, b + 4))).convert("L"))
            for n in fresh:
                self._plates[n] = Plate(self.np, n, grey, cores[n], places[n], flat[n], (l, t))
        for n in [n for n in self._plates if n not in cores]:
            del self._plates[n]
            self.hidden.discard(n)
        self._last, self._around = None, False

    def _surroundings(self) -> None:
        places, grey = self._painter.places, self.np.asarray(self.base.convert("L"))
        others = [box for n, p in self._plates.items() for box in places[n] + p.cores]
        for p in self._plates.values():
            p.look_around(self.np, grey, others)
        self._around = True

    @property
    def fits(self) -> bool:
        """Перевод ещё про то, что под ним: хотя бы половина надписей на своих местах."""
        with self._lock:
            return len(self.hidden) * 2 <= len(self._plates) and len(self.hidden) < len(self._plates)

    # ---------------------------------------------------------------- что под ним
    def check(self) -> bool:
        """Посмотреть на страницу и спрятать или вернуть надписи. Возвращает, видна ли хоть одна."""
        if not self._plates:
            return not self.done
        seen, base = self.look(), self.base
        if seen is None or base is None or seen[0].size != base.size:  # сейчас не посмотреть: оставляем как есть
            return True
        img, under, who = seen
        img = img.convert("L")
        with self._lock:
            if self._stop.is_set():
                return True
            owners = {n: tuple(who(x, y) for x, y in p.points) for n, p in self._plates.items()} if who else {}
            same = img.tobytes(), under, owners
            if same != self._last:
                self._last = same
                if not under and not self._around:
                    self._surroundings()
                hide = self._changed(self.np.asarray(img), under, owners)
                if hide != self.hidden:
                    self.hidden = hide
                    self._last = None                                  # лист стал другим, а он может быть виден на снимке
                    self._show()
            return len(self.hidden) < len(self._plates)

    def _changed(self, grey, under: bool, owners: dict) -> set:
        hide, unsure, votes = set(), [], {}
        for n, p in self._plates.items():
            if n in owners:
                if all(owners[n]) and not p.windows:
                    p.windows = owners[n]
                if owners[n] != p.windows:                             # поверх этого места открылось меню или другое окно
                    hide.add(n)
                    continue
            if under or n in self.hidden:                              # спрятанную надпись перевод не закрывает
                if not p.here(grey):
                    hide.add(n)
                continue
            seen = p.near(grey)
            if seen is None:
                unsure.append(p)
                continue
            votes[p] = seen
            if not seen:
                hide.add(n)
        if list(votes.values()).count(False) > 1:                      # похоже, страницу прокрутили: о пустых местах судим по соседям
            for p in unsure:
                x, y = p.middle
                if not votes[min(votes, key=lambda q: abs(q.middle[0] - x) + 3 * abs(q.middle[1] - y))]:
                    hide.add(p.n)
        return hide

    # ---------------------------------------------------------------- поток
    def start(self) -> None:
        self._runs = True
        threading.Thread(target=self._loop, daemon=True, name="livesheet").start()

    def stop(self) -> None:
        self._stop.set()
        if not self._runs:
            self._let_go()

    def _let_go(self) -> None:
        """Лист больше не нужен. Большие картинки отпускаем сразу: сборщик мусора добрался бы до них нескоро."""
        with self._lock:
            self._stop.set()
            self._painter, self._plates, self._last, self.base = None, {}, None, None

    def _loop(self) -> None:
        try:
            self._watch()
        finally:
            self._let_go()

    def _watch(self) -> None:
        touched, waited = None, 0.0
        while not self._stop.wait(ACTIVE / 2):
            now = self.idle()
            waited += ACTIVE / 2
            if waited < (ACTIVE if now != touched else CALM):
                continue
            touched, waited = now, 0.0
            try:
                with self.wrap():
                    alive = self.check()
            except Exception:
                log.exception("live sheet")
                self.look, alive = (lambda: None), True                # посмотреть не вышло: пусть перевод просто лежит, пока его не уберут
            if alive:
                self._empty = 0.0
            elif not self._empty:
                self._empty = time.monotonic()
            elif time.monotonic() - self._empty > ALONE and not self._stop.is_set():
                self._stop.set()
                self.gone()
                return
