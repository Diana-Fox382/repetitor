"""Пометки на экране и вид в окне.

Пометки нарисованы по снимку. Если после снимка в окне прокрутили холст, поменяли масштаб,
открыли другой документ или большое окно, пометки встали бы мимо. Пока пометки видны, здесь
раз в секунду окно сравнивается со снимком: по заголовку окна и по картинке, уменьшенной до
256 пикселей по ширине и поделённой на клетки. Мелкие правки (новая линия, сдвинутая точка,
открытое меню) пометки не убирают: убирают перемены, которые охватывают большую часть окна,
и сдвиг всего вида. Свои пометки в сравнение не попадают: окно пометок исключено из снимков
экрана (если Windows этого не умеет, сравнивается только заголовок).
"""
from __future__ import annotations

import logging
import re
import threading

from PIL import Image, ImageChops, ImageFilter, ImageStat

log = logging.getLogger("tutor")

SMALL_W = 256           # сравниваем уменьшенные до этой ширины
GRID = (32, 20)         # клетки по ширине и высоте
CELL_T = 9.0            # клетка поменялась, если средняя разница яркости больше
EDGE_T = 6.0            # в клетке есть что-то, кроме ровного цвета (линии, края, текст)
BIG = 0.35              # поменялась такая доля всех клеток: вид другой (или открылось большое окно)
SPREAD = 0.30           # перемены охватывают такую долю окна...
DENSE = 0.55            # ...и в этой области поменялась такая доля всего, что там нарисовано
SCROLL_MIN = 0.03       # совсем мелочь сдвигом не считаем
SHIFT_MAX = 32          # сдвиг ищем в пределах стольких пикселей уменьшенной картинки (около 12 %)
SHIFT_GAIN = 0.45       # сдвиг найден, если с ним разница падает хотя бы до этой доли
NOTICED, TINY = 48, 70  # картинка нетронута, если яркость сменилась больше чем на столько не больше чем у стольких точек


def norm_title(title) -> str:
    """Заголовок без звёздочки «не сохранено» и лишних пробелов: правка документа видом не считается."""
    return re.sub(r"\s+", " ", str(title or "").replace("*", "")).strip()


def small(img: Image.Image, width: int = SMALL_W) -> Image.Image:
    """Уменьшенная серая копия для сравнения."""
    w, h = img.size
    height = max(GRID[1], round(h * width / max(1, w)))
    return img.convert("L").resize((width, height), Image.BOX)


def untouched(a: Image.Image, b: Image.Image) -> bool:
    """Точка в точку та же картинка. Мигающая палочка в поле ввода и мышь не в счёт, а новое слово уже в счёт."""
    if a.size != b.size:
        return False
    return sum(ImageChops.difference(a.convert("L"), b.convert("L")).histogram()[NOTICED:]) <= TINY


def _cells(img: Image.Image) -> list[float]:
    return list(img.resize(GRID, Image.BOX).getdata())


def _mean_diff(a: Image.Image, b: Image.Image) -> float:
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]


def mask_cells(region: tuple, cover: tuple | None) -> set:
    """Клетки, которые закрывает окно репетитора (cover в пикселях экрана): их не сравниваем."""
    if not cover:
        return set()
    l, t, r, b = region
    w, h = max(1, r - l), max(1, b - t)
    x0, y0 = max(cover[0], l), max(cover[1], t)
    x1, y1 = min(cover[2], r), min(cover[3], b)
    if x1 <= x0 or y1 <= y0:
        return set()
    gw, gh = GRID
    out = set()
    for gy in range(gh):
        for gx in range(gw):
            cl, ct = l + gx * w / gw, t + gy * h / gh
            cr, cb = cl + w / gw, ct + h / gh
            if cl < x1 and cr > x0 and ct < y1 and cb > y0:
                out.add(gy * gw + gx)
    return out


def compare(ref: Image.Image, cur: Image.Image, mask: set | None = None) -> dict:
    """Сравнить уменьшенные копии снимка и окна сейчас. verdict: None (вид тот же, мелкие правки
    не в счёт), "big" (поменялась большая часть окна), "view" (всё нарисованное на большой
    области стало другим: масштаб, прокрутка, другой документ) или "scroll" (вид сдвинулся)."""
    if cur.size != ref.size:
        cur = cur.resize(ref.size, Image.BOX)
    mask = mask or set()
    gw, gh = GRID
    diff = _cells(ImageChops.difference(ref, cur))
    edges = [max(a, b) for a, b in zip(_cells(ref.filter(ImageFilter.FIND_EDGES)),
                                       _cells(cur.filter(ImageFilter.FIND_EDGES)))]
    valid = [i for i in range(gw * gh) if i not in mask]
    changed = [i for i in valid if diff[i] > CELL_T]
    frac = len(changed) / max(1, len(valid))
    out = {"changed": round(frac, 3), "verdict": None, "spread": 0.0, "dense": 0.0, "shift": (0, 0)}
    if frac >= BIG:
        out["verdict"] = "big"
        return out
    if frac < SCROLL_MIN:
        return out
    xs, ys = [i % gw for i in changed], [i // gw for i in changed]
    bx0, bx1, by0, by1 = min(xs), max(xs) + 1, min(ys), max(ys) + 1
    spread = (bx1 - bx0) * (by1 - by0) / float(gw * gh)
    inside = [i for i in valid if bx0 <= i % gw < bx1 and by0 <= i // gw < by1]
    active = [i for i in inside if edges[i] > EDGE_T or diff[i] > CELL_T]
    dense = sum(1 for i in active if diff[i] > CELL_T) / max(1, len(active))
    out["spread"], out["dense"] = round(spread, 3), round(dense, 3)
    if spread >= SPREAD and dense >= DENSE:
        out["verdict"] = "view"
        return out
    if spread < SPREAD * 0.8:
        return out
    # сдвиг всего вида: с каким сдвигом области перемен на снимке и сейчас совпадают лучше всего
    W, H = ref.size
    sx, sy = W / gw, H / gh
    x0, y0 = int(bx0 * sx), int(by0 * sy)
    x1, y1 = int(bx1 * sx), int(by1 * sy)
    base = _mean_diff(ref.crop((x0, y0, x1, y1)), cur.crop((x0, y0, x1, y1)))
    if base < 2.0:
        return out
    best = (base, 0, 0)

    def err(dx, dy):
        ax0, ay0 = max(x0, dx), max(y0, dy)               # окно сейчас: [x, y]
        ax1, ay1 = min(x1, W + dx), min(y1, H + dy)       # снимок: [x - dx, y - dy]
        if ax1 - ax0 < (x1 - x0) * 0.5 or ay1 - ay0 < (y1 - y0) * 0.5:
            return None
        return _mean_diff(cur.crop((ax0, ay0, ax1, ay1)), ref.crop((ax0 - dx, ay0 - dy, ax1 - dx, ay1 - dy)))

    for dy in range(-SHIFT_MAX, SHIFT_MAX + 1, 4):
        for dx in range(-SHIFT_MAX, SHIFT_MAX + 1, 4):
            if dx or dy:
                e = err(dx, dy)
                if e is not None and e < best[0]:
                    best = (e, dx, dy)
    _, bdx, bdy = best
    for dy in range(bdy - 3, bdy + 4):                     # уточняем вокруг лучшего
        for dx in range(bdx - 3, bdx + 4):
            if dx or dy:
                e = err(dx, dy)
                if e is not None and e < best[0]:
                    best = (e, dx, dy)
    if best[0] <= SHIFT_GAIN * base and (abs(best[1]) >= 2 or abs(best[2]) >= 2):
        out["verdict"], out["shift"] = "scroll", (best[1], best[2])
    return out


class Watch:
    """Пока пометки на экране, раз в interval секунд проверяет, тот ли вид в окне.
    region() -> где сейчас на экране область снимка (или None); title() -> заголовок окна;
    own_rect() -> где окно репетитора; grab(rect) -> картинка; on_change(причина)."""

    def __init__(self, ref: Image.Image, region, title, title0: str, own_rect, grab, on_change,
                 pixels: bool = True, interval: float = 1.0, wrap=None):
        self.ref = small(ref)
        self.region, self.title, self.title0 = region, title, norm_title(title0)
        self.own_rect, self.grab, self.on_change = own_rect, grab, on_change
        self.pixels, self.interval = pixels, interval
        self.wrap = wrap                   # контекст для каждой проверки (настоящие пиксели экрана)
        self._stop = threading.Event()
        self._thread = None
        self.last = None                   # последний результат compare, для журнала и проверок

    def check_once(self) -> str | None:
        if self.title0:
            now = self.title()
            if now is not None and norm_title(now) != self.title0:
                return "title"
        if not self.pixels:
            return None
        rect = self.region()
        if not rect:
            return None
        cur = small(self.grab(rect), self.ref.size[0])
        res = compare(self.ref, cur, mask_cells(rect, self.own_rect()))
        self.last = res
        return res["verdict"]

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                if self.wrap:
                    with self.wrap():
                        verdict = self.check_once()
                else:
                    verdict = self.check_once()
            except Exception:
                log.exception("view watch")
                return
            if verdict and not self._stop.is_set():
                log.info("view changed under the marks: %s %s", verdict, self.last)
                try:
                    self.on_change(verdict)
                finally:
                    return

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="viewwatch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())
