"""Рисунок глазика, в который сворачивается Репетитор.

Здесь только картинки: глаз с логотипа (моргает, смотрит по сторонам, дремлет), пиксельный черепок темы
«Special for sis», время под ними, облачко с кнопками и то, как они отзываются на звонок в каждой теме.
Окно, мышь и расписание живут в eye.py.

Размеры в точках: точка это пиксель при масштабе экрана 100 %. Начало координат в середине значка.
Слои глаза (ui/img/eye.png) нарезаны из логотипа: tools/eye_layers.py. Их координаты в точках логотипа, 512x512.
"""
from __future__ import annotations

import math
import re
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

import overlay

UI = Path(__file__).resolve().parent / "ui"
EYE_PNG = UI / "img" / "eye.png"

# ----------------------------------------------------------------- глаз по слоям

CARD = (51.0, 54.0, 458.0, 461.0)   # сама карточка на логотипе
ATLAS = 0.75                        # пикселей листа в одной точке логотипа
SHEET = (670, 362)
# слой -> где он на листе и какой кусок логотипа занимает (стороны кратны четырём: на листе целые пиксели)
LAYERS = {
    "card": (0, 0, 48, 52, 460, 464), "lid": (311, 0, 80, 152, 388, 336), "white": (311, 140, 80, 188, 380, 332),
    "rim": (311, 250, 80, 184, 380, 332), "iris": (544, 0, 172, 160, 336, 324),
    "a": (544, 125, 72, 244, 136, 268), "b": (594, 125, 100, 216, 156, 248), "h": (638, 125, 280, 164, 320, 204),
    "f": (544, 157, 188, 124, 260, 212), "j": (600, 157, 292, 148, 372, 232), "c": (544, 225, 112, 180, 168, 240),
    "g": (588, 225, 248, 128, 304, 204), "e": (632, 225, 164, 148, 192, 232), "d": (544, 290, 132, 196, 176, 236),
    "i": (579, 290, 284, 160, 340, 208), "m": (0, 311, 348, 212, 448, 252), "k": (77, 311, 336, 196, 420, 240),
}
# корни ресниц: вокруг них ресница опускается, когда глаз закрывается
ROOTS = {"a": (127, 255), "b": (145, 239), "c": (156, 231), "d": (166, 226), "e": (176, 220), "f": (240, 197),
         "g": (280, 197), "h": (290, 198), "i": (296, 201), "j": (326, 214), "k": (350, 228), "m": (358, 236)}
# край верхнего века, край нижнего века и складка над верхним
UP = [(88, 322), (95, 311), (100, 300), (105, 290), (111.5, 279), (120, 270), (130, 260), (140, 250), (150, 242.5),
      (160, 236), (170, 229), (180, 218.7), (190, 211.6), (200, 206.5), (210, 203.2), (220, 200.5), (230, 199),
      (240, 198), (250, 197.5), (260, 197.5), (270, 198.2), (280, 199.8), (290, 202), (300, 205.7), (310, 209.8),
      (320, 215), (330, 220.8), (340, 226.8), (350, 234), (360, 241.5), (371, 248)]
LOW = [(88, 322), (95, 315), (100, 313), (110, 308), (120, 303.8), (130, 301), (140, 300), (150, 300), (160, 301),
       (170, 303), (180, 306), (190, 309.6), (200, 313.4), (210, 316), (220, 318), (230, 319.4), (240, 320.3),
       (250, 320.8), (260, 320.6), (270, 320), (280, 318.6), (290, 316.4), (300, 313.5), (310, 309.6), (320, 305),
       (330, 299), (340, 291.5), (350, 282), (360, 270), (365, 261), (371, 248)]
CREASE = [(88, 322), (91.5, 309), (97.7, 290), (105, 270), (110, 260), (115, 250), (121.5, 238.7), (127.7, 228),
          (135.9, 216), (144, 207.5), (152, 199), (160, 192), (170, 185), (180, 178.7), (190, 173.2), (200, 169.2),
          (210, 165.6), (221.5, 162.5), (231.5, 161), (241.5, 160), (257.5, 159.9), (270, 160.2), (282.5, 162),
          (295, 164.2), (307.5, 168), (317.5, 171.8), (328.7, 177.6), (338.7, 183), (350, 190), (360, 199),
          (370, 208.6), (381, 221)]
LOOK = (24, 9)      # как далеко уходит радужка в стороны и по высоте, в точках логотипа


def graph(points: list) -> list:
    return sorted(points)


def on_curve(points: list, x: float) -> float:
    """Высота кривой над x: между точками прямая, за краями последнее значение."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def drop(x: float) -> float:
    """На сколько опускается край века над точкой x, когда глаз закрыт: чуть за край нижнего, без щели."""
    if not UP[0][0] < x < UP[-1][0]:
        return 0.0
    over = 3 * min(1, (x - UP[0][0]) / 20, (UP[-1][0] - x) / 20)
    return max(0.0, on_curve(LOW, x) - on_curve(UP, x) + over)


def fit(im: Image.Image, x: float, y: float, k: float) -> tuple:
    """Уменьшить картинку в k раз так, чтобы она встала на целые пиксели: (картинка, x, y)."""
    left, top = math.floor(x), math.floor(y)
    right, bottom = math.ceil(x + im.width * k), math.ceil(y + im.height * k)
    m = math.ceil(1 / k) + 1
    box = tuple(v / k + m for v in (left - x, top - y, right - x, bottom - y))
    return ImageOps.expand(im, m).resize((right - left, bottom - top), Image.LANCZOS, box=box), left, top


class LiveEye:
    """Глаз с логотипа, который умеет закрываться и смотреть. size: сторона карточки в пикселях."""

    def __init__(self, size: int):
        self.size = size
        self.q = q = size / (CARD[2] - CARD[0])
        with Image.open(EYE_PNG) as src:
            sheet = src.convert("RGBA")
        self.parts = {}
        for name, (ax, ay, x0, y0, x1, y1) in LAYERS.items():
            im = sheet.crop((ax, ay, ax + round((x1 - x0) * ATLAS), ay + round((y1 - y0) * ATLAS)))
            self.parts[name] = fit(im, self.x(x0), self.y(y0), q / ATLAS)
        self._seen: OrderedDict = OrderedDict()

    def x(self, v: float) -> float:
        return (v - CARD[0]) * self.q

    def y(self, v: float) -> float:
        return (v - CARD[1]) * self.q

    def draw(self, lid: float = 0.0, look: tuple = (0.0, 0.0)) -> Image.Image:
        """lid: 0 открыт, 1 закрыт, чуть меньше нуля распахнут. look: куда смотрит, от -1 до 1."""
        key = (round(lid, 2), round(look[0], 2), round(look[1], 2))
        im = self._seen.get(key)
        if im is None:
            im = self._seen[key] = self._draw(key[0], key[1:])
            if len(self._seen) > 16:
                self._seen.popitem(last=False)
        else:
            self._seen.move_to_end(key)
        return im

    def _draw(self, lid: float, look: tuple) -> Image.Image:
        out = Image.new("RGBA", (self.size, self.size))
        xs = range(82, 378, 6)
        edge = [(self.x(x), self.y(on_curve(UP, x) + lid * drop(x))) for x in xs]
        if lid < .99:
            white, x, y = self.parts["white"]
            out.paste(white, (x, y))
            iris, x, y = self.parts["iris"]
            dx, dy = look[0] * LOOK[0] * self.q, look[1] * LOOK[1] * self.q
            if dx or dy:
                m = math.ceil(max(abs(dx), abs(dy)))
                iris = ImageOps.expand(iris, m)
                iris = iris.transform(iris.size, Image.AFFINE, (1, 0, -dx, 0, 1, -dy), Image.BILINEAR)
                x, y = x - m, y - m
            _over(out, iris, x, y)
            if lid > 0:     # тень от века ложится на глаз
                shade = Image.new("L", out.size)
                deep = 31 * self.q
                ImageDraw.Draw(shade).polygon(edge + [(a, b + deep) for a, b in reversed(edge)],
                                              fill=int(190 * min(1, lid * 2.5)))
                out.paste((24, 14, 34, 255), (0, 0), shade.filter(ImageFilter.GaussianBlur(8 * self.q)))
        _over(out, *self.parts["card"])
        skin, x, y = self.parts["lid"]
        above = Image.new("L", skin.size)
        ImageDraw.Draw(above).polygon([(-9, -9), (-9, skin.height)] + [(a - x, b - y) for a, b in edge]
                                      + [(skin.width + 9, edge[-1][1] - y), (skin.width + 9, -9)], fill=255)
        skin = skin.copy()
        skin.putalpha(ImageChops.multiply(skin.getchannel("A"), above))
        _over(out, skin, x, y)
        # спереди ресницы видны в проекции: поднятая опускается вниз через «на нас»
        turn = 1 - 1.75 * lid if lid > 0 else 1 - .4 * lid
        if abs(turn) > .08:
            for name in ROOTS:
                self._lash(out, name, lid, turn)
        rim, x, y = self.parts["rim"]
        _over(out, self._shifted(rim, x, lid) if lid else rim, x, y)
        return out

    def _lash(self, out: Image.Image, name: str, lid: float, turn: float) -> None:
        im, x, y = self.parts[name]
        rx, ry = ROOTS[name]
        root, now, k = self.y(ry), self.y(ry + lid * drop(rx)), abs(turn)
        if turn < 0:
            im, start = im.transpose(Image.FLIP_TOP_BOTTOM), y + im.height - root
        else:
            start = root - y
        top = now - start * k
        t, b = math.floor(top), math.ceil(top + im.height * k)
        m = math.ceil(1 / k) + 1
        im = ImageOps.expand(im, (0, m)).resize((im.width, b - t), Image.BILINEAR,
                                                box=(0, (t - top) / k + m, im.width, (b - top) / k + m))
        _over(out, im, x, t)

    def _shifted(self, rim: Image.Image, left: int, lid: float) -> Image.Image:
        """Кайма едет вместе с краем века: каждый узкий столбик на своё расстояние."""
        w, h = rim.size
        steps = max(8, round(w / 5))
        cuts = [round(i * w / steps) for i in range(steps + 1)]
        fall = [lid * drop(CARD[0] + (left + c) / self.q) * self.q for c in cuts]
        return rim.transform(rim.size, Image.MESH, [
            ((a, 0, b, h), (a, -p, a, h - p, b, h - r, b, -r))
            for a, b, p, r in zip(cuts, cuts[1:], fall, fall[1:])], Image.BICUBIC)


def _over(out: Image.Image, im: Image.Image, x: int, y: int) -> None:
    """alpha_composite, которому можно вылезать за край."""
    x0, y0 = max(0, -x), max(0, -y)
    x1, y1 = min(im.width, out.width - x), min(im.height, out.height - y)
    if x1 > x0 and y1 > y0:
        out.alpha_composite(im, (x + x0, y + y0), (x0, y0, x1, y1))


# ----------------------------------------------------------------- что нарисовать

@dataclass(frozen=True)
class Pose:
    """Один миг глазика. Размеры в точках, углы в градусах."""
    lid: float = 0.0            # 0 открыт, 1 закрыт, чуть меньше нуля распахнут
    look: tuple = (0.0, 0.0)    # куда смотрит, от -1 до 1
    angle: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    dx: float = 0.0
    dy: float = 0.0
    pivot: float = 0.0          # вокруг чего крутится и сжимается: -1 верх, 0 середина, 1 низ
    glow: float = 0.0
    alpha: float = 1.0
    jaw: int = 0                # черепок: на сколько клеток открыта челюсть
    eyes: int = 0               # черепок: 0 глазницы пустые, 1 горят, 2 вспыхнули
    snore: int = 0              # черепок спит: какой кадр «z z»
    fx: tuple = ()              # что вокруг: («имя», числа...)


@dataclass(frozen=True)
class Pill:
    """Время под глазиком."""
    text: str
    part: float = 0.0           # какая часть уже прошла
    kind: str = "work"          # work или rest: цвет
    status: str = "run"         # run, pause, ring
    pulse: float = 0.0


@dataclass(frozen=True)
class Bubble:
    """Облачко с фразой и кнопками сбоку от глазика."""
    text: str
    buttons: tuple = ()         # (имя, надпись); первая кнопка главная
    kind: str = "work"
    side: int = -1              # -1 слева от глазика, 1 справа
    up: float = 0.0             # на сколько точек поднять середину над серединой глазика
    hover: str = ""
    down: str = ""
    show: float = 1.0           # появляется: от 0 до 1


@dataclass(frozen=True)
class Frame:
    """Готовая картинка: где её левый верхний угол от середины глазика и где на ней что нажимают."""
    image: Image.Image
    x: int
    y: int
    zones: dict


THEMES = {
    "classic": {"tile": 72, "card": 72, "work": "#d58ca2", "rest": "#9fd3a8", "font": "ui", "text": "#ede8eb",
                "strong": "#ede8eb", "panel": ("#2f2b30", "#262327"), "edge": None, "round": 12, "pill": "#222023",
                "main": ("#dd98ad", "#cd8399"), "main_text": "#2a1820", "side": "#3a353b", "side_text": "#ede8eb",
                "btn_round": 8},
    "glass": {"tile": 78, "card": 68, "work": "#b99cff", "rest": "#a8f0d0", "font": "ui", "text": "#f3efff",
              "strong": "#ffffff", "panel": ("#41327bf2", "#1d1541f2"), "edge": "#cdb8ffb0", "round": 20,
              "pill": "#1f1744f0", "main": ("#cdb6ff", "#8a63f2"), "main_text": "#ffffff", "side": "#ffffff24",
              "side_text": "#f3efff", "btn_round": 99},
    "soft": {"tile": 80, "card": 63, "work": "#ff7d8c", "rest": "#25926b", "font": "nunito", "text": "#4a5160",
             "strong": "#2a2f3a", "panel": ("#f3f6f9", "#e3e7ec"), "edge": None, "round": 22, "pill": "#eef1f5",
             "main": ("#ff9aa6", "#ef6176"), "main_text": "#ffffff", "side": "#fbfcfd", "side_text": "#3c4250",
             "btn_round": 99},
    "soft-mint": {"tile": 80, "card": 63, "work": "#79cfa8", "rest": "#2b7c5e", "font": "nunito", "text": "#4a463f",
                  "strong": "#23211e", "panel": ("#fbfaf7", "#ece8e1"), "edge": None, "round": 22, "pill": "#f5f3ee",
                  "main": ("#cbefdd", "#94d7b7"), "main_text": "#1d4a37", "side": "#fffefb", "side_text": "#34322e",
                  "btn_round": 99},
    "clay": {"tile": 82, "card": 60, "work": "#d4703f", "rest": "#2f7d50", "font": "nunito", "text": "#fff6e6",
             "strong": "#2f2a25", "panel": ("#33958f", "#277d79"), "edge": None, "round": 22, "pill": "#fffaf2",
             "main": ("#e2a27b", "#b2643f"), "main_text": "#fff6e6", "side": "#f6e7c1", "side_text": "#4a3a22",
             "btn_round": 99},
    "sis": {"tile": 84, "card": 72, "work": "#d8213a", "rest": "#a9d99b"},
}
HALF = 36.0         # половина карточки: от неё считаются места вокруг
PILL_H = 22.0
PILL_GAP = 7.0
AROUND = 30.0       # запас вокруг значка под волны, звёзды и прыжки
NEAR = 11.0         # от значка до облачка
TEXT_W = 196.0      # ширина текста в облачке


def color(value: str, alpha: float = 1.0) -> tuple:
    c = ImageColor.getcolor(value, "RGBA")
    return c[0], c[1], c[2], round(c[3] * max(0.0, min(1.0, alpha)))


def tint(value: str, mask: Image.Image, alpha: float = 1.0) -> Image.Image:
    """Цвет, у которого прозрачность взята из маски."""
    r, g, b, a = color(value, alpha)
    out = Image.new("RGBA", mask.size, (r, g, b, 255))
    out.putalpha(mask if a == 255 else mask.point([v * a // 255 for v in range(256)]))
    return out


def gradient(size: tuple, top: str, bottom: str, mask: Image.Image, slant: bool = False) -> Image.Image:
    """Переход цвета сверху вниз (slant: наискось) внутри маски."""
    ramp = Image.linear_gradient("L")
    if slant:
        ramp = Image.blend(ramp, ramp.transpose(Image.TRANSPOSE), .5)
    out = Image.composite(Image.new("RGBA", size, color(bottom)), Image.new("RGBA", size, color(top)),
                          ramp.resize(size, Image.BILINEAR))
    out.putalpha(ImageChops.multiply(out.getchannel("A"), mask))
    return out


def shape(size: tuple, draw, fine: int = 4) -> Image.Image:
    """Маска с гладкими краями: draw(рисовалка, во сколько раз крупнее)."""
    im = Image.new("L", (size[0] * fine, size[1] * fine))
    draw(ImageDraw.Draw(im), fine)
    return im.reduce(fine)


def rounded(size: tuple, box: tuple, r: float, width: float = 0.0) -> Image.Image:
    """Прямоугольник со скруглёнными углами, залитый или контуром толщиной width."""
    def draw(d, f):
        b = [v * f for v in box]
        b[2], b[3] = max(b[0], b[2] - 1), max(b[1], b[3] - 1)
        rr = min(r * f, (b[2] - b[0]) / 2, (b[3] - b[1]) / 2)
        if width:
            d.rounded_rectangle(b, rr, outline=255, width=max(1, round(width * f)))
        else:
            d.rounded_rectangle(b, rr, fill=255)
    return shape(size, draw)


def star(x: float, y: float, r: float) -> list:
    """Четырёхлучевая звёздочка, как на логотипе."""
    turn = [math.tau * i / 48 for i in range(48)]
    return [(x + r * .72 * math.cos(a) ** 3, y + r * 1.15 * math.sin(a) ** 3) for a in turn]


def heart(x: float, y: float, r: float) -> list:
    turn = [math.tau * i / 40 for i in range(40)]
    return [(x + r * math.sin(a) ** 3, y - r / 16 * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a)
                                                    - math.cos(4 * a))) for a in turn]


@lru_cache(maxsize=24)
class Type:
    """Надписи одним шрифтом. Рисуем вчетверо крупнее и уменьшаем: так буквы стоят ровно и на мелком размере.
    nunito лежит рядом с программой, ui это шрифт самой Windows, как у классической темы в окне."""
    FINE = 4

    def __init__(self, kind: str, px: int, weight: int):
        px *= self.FINE
        self.f = overlay.font(px, weight >= 600)
        if kind == "nunito":
            try:
                self.f = ImageFont.truetype(str(UI / "fonts" / "Nunito.ttf"), px)
                self.f.set_variation_by_axes([weight])
            except (OSError, AttributeError, NotImplementedError):  # старая Pillow: останется обычная толщина
                pass
        self.caps = -self.f.getbbox("Н", anchor="ls")[1] / self.FINE    # высота заглавных

    def width(self, text: str) -> float:
        return self.f.getlength(text) / self.FINE

    def mask(self, size: tuple, words: list) -> Image.Image:
        """words: (текст, x, y), где y это середина заглавных букв."""
        n = self.FINE
        im = Image.new("L", (size[0] * n, size[1] * n))
        d = ImageDraw.Draw(im)
        for text, x, y in words:
            d.text((x * n, round(y + self.caps / 2) * n), text, font=self.f, fill=255, anchor="ls")
        return im.reduce(n)


def wrap(text: str, width_of, width: float) -> list:
    """Строки не шире width. Число не отрываем от слова: «5 минут» всегда вместе."""
    words, lines = re.sub(r"(\d) (?=\w)", "\\1\u00a0", text).split(" "), []
    for w in words:
        if lines and width_of(lines[-1] + " " + w) <= width:
            lines[-1] += " " + w
        else:
            lines.append(w)
    return lines


def balanced(text: str, width_of, width: float) -> list:
    """Столько же строк, но похожей длины: чтобы на последней не оставалось одинокое слово."""
    best = wrap(text, width_of, width)
    for k in range(1, 12):
        lines = wrap(text, width_of, width * (1 - k * .05))
        if len(lines) > len(best):
            break
        best = lines
    return best


# ----------------------------------------------------------------- глазик в пяти темах

class Painter:
    """Собирает кадр: тень, эффекты, оправа с глазом, время и облачко. Для своей темы и своего масштаба экрана."""

    def __init__(self, theme: str, scale: float):
        self.theme, self.s, self.t = theme, scale, THEMES[theme]
        self.fine = 2 if scale < 1.6 else 1     # на крупном масштабе пиксели и так мелкие
        self.k = scale * self.fine              # рабочих пикселей в точке
        side = round((self.t["tile"] + 6) * self.k / 2) * 2
        self.side = side                        # лист с оправой, глаз ровно в середине
        card = round(self.t["card"] * self.k / 2) * 2
        self.eye, self.eye_at = LiveEye(card), (side - card) // 2
        self.under, self.above = self._setting(side, card)
        self.tone = self.t["work"]
        self._cache: OrderedDict = OrderedDict()

    def kept(self, key: tuple, make):
        """Картинка из запаса, а если её там нет, нарисовать."""
        if key not in self._cache:
            self._cache[key] = make()
            if len(self._cache) > 40:
                self._cache.popitem(last=False)
        self._cache.move_to_end(key)
        return self._cache[key]

    # ---------- оправа

    def _setting(self, n: int, card: int) -> tuple:
        """Что лежит под глазом и что поверх него."""
        k, size, c = self.k, (n, n), n / 2
        def box(side, dy=0.0):
            return c - side * k / 2, c - side * k / 2 + dy * k, c + side * k / 2, c + side * k / 2 + dy * k
        tile, inner = self.t["tile"], card / self.k
        under, above = Image.new("RGBA", size), Image.new("RGBA", size)
        turn = inner * .234                     # скругление самой карточки
        if self.theme == "classic":
            above.alpha_composite(tint("#ffffff30", rounded(size, box(inner), turn * k, 1.1 * k)))
        elif self.theme == "glass":
            r = (turn + (tile - inner) / 2) * k
            whole = rounded(size, box(tile), r)
            under.alpha_composite(gradient(size, "#8d78dccc", "#3b2a78cc", whole, slant=True))
            under.alpha_composite(tint("#ffffff66", ImageChops.multiply(
                whole, shape(size, lambda d, f: d.ellipse([v * f for v in (c - tile * k * .62, -tile * k * .55,
                                                                           c + tile * k * .5, c - tile * k * .12)],
                                                          fill=110)))))
            above.alpha_composite(gradient(size, "#ffffffd0", "#b99cff66", rounded(size, box(tile), r, 1.2 * k), True))
            above.alpha_composite(tint("#1a103c80", rounded(size, box(inner), turn * k, k)))
        elif self.theme.startswith("soft"):
            r = (turn + (tile - inner) / 2) * k
            top, low = ("#ffffff", "#dfe4ea") if self.theme == "soft" else ("#fffefb", "#e4dfd6")
            under.alpha_composite(gradient(size, top, low, rounded(size, box(tile), r), slant=True))
            under.alpha_composite(tint("#ffffff", rounded(size, box(tile), r, 1.0 * k), .8))
            well = "#b9c1cc" if self.theme == "soft" else "#c5bdb0"     # карточка утоплена в оправу
            under.alpha_composite(tint(well, rounded(size, box(inner + 3, -.7), (turn + 1.5) * k)))
            under.alpha_composite(tint("#ffffff", rounded(size, box(inner + 3, .9), (turn + 1.5) * k)))
        elif self.theme == "clay":
            r = (turn + (tile - inner) / 2) * k
            slab = rounded(size, box(tile - 4, -2), r)
            under.alpha_composite(tint("#a87721", rounded(size, box(tile - 4, 2), r)))     # толщина глины
            under.alpha_composite(gradient(size, "#e8b85a", "#d39a34", slab))
            cord = shape(size, lambda d, f: [d.line([(x * f, 0), (x * f, n * f)], fill=255, width=max(1, round(k * f * .8)))
                                             for x in range(0, n, max(3, round(3 * k)))], 1)
            under.alpha_composite(tint("#ffffff", ImageChops.multiply(cord, slab), .10))
            under.alpha_composite(tint("#ffffff", ImageChops.multiply(
                rounded(size, box(tile - 4, -2), r, 1.6 * k), Image.linear_gradient("L").transpose(
                    Image.FLIP_TOP_BOTTOM).resize(size)), .75))
            under.alpha_composite(tint("#fffaf0", self._stitch(n, box(tile - 13, -2), r - 4 * k), .85))
            under.alpha_composite(tint("#7c5413", rounded(size, box(inner + 2.4, -2.4), (turn + 1.2) * k), .55))
            above.alpha_composite(tint("#ffffff2a", rounded(size, box(inner, -2), turn * k, k)))
        return under, above

    def _stitch(self, n: int, b: tuple, r: float) -> Image.Image:
        """Строчка нитками по скруглённому прямоугольнику."""
        x0, y0, x1, y1 = b
        path = []
        for cx, cy, start in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
            path += [(cx + r * math.cos(math.radians(start + a)), cy + r * math.sin(math.radians(start + a)))
                     for a in range(0, 91, 6)]
        path.append(path[0])
        line, length = [path[0]], sum(math.dist(a, b) for a, b in zip(path, path[1:]))
        count = max(8, round(length / (5.4 * self.k)))
        step = length / count / 8
        for a, q in zip(path, path[1:]):        # точки через равные промежутки
            parts = max(1, round(math.dist(a, q) / step))
            line += [(a[0] + (q[0] - a[0]) * i / parts, a[1] + (q[1] - a[1]) * i / parts) for i in range(1, parts + 1)]

        def draw(d, f):
            per = len(line) / count
            for i in range(count):
                bit = line[int(i * per):int(i * per + per * .6) + 1]
                if len(bit) > 1:
                    d.line([(x * f, y * f) for x, y in bit], fill=255, width=max(1, round(1.25 * self.k * f)), joint="curve")
        return shape((n, n), draw)

    def _tile(self, pose: Pose) -> Image.Image:
        """Оправа с глазом, ещё не наклонённая."""
        key = ("tile", round(pose.lid, 2), round(pose.look[0], 2), round(pose.look[1], 2))

        def make():
            im = self.under.copy()
            at = self.eye_at - (round(2 * self.k) if self.theme == "clay" else 0)
            im.alpha_composite(self.eye.draw(pose.lid, pose.look), (self.eye_at, at))
            im.alpha_composite(self.above)
            return im
        return self.kept(key, make)

    # ---------- кадр

    def frame(self, pose: Pose = Pose(), pill: Pill | None = None, bubble: Bubble | None = None) -> Frame:
        s = self.s
        reach = HALF + AROUND
        x0, y0, x1, y1 = -reach, -reach - 8, reach, max(reach, HALF + PILL_GAP + PILL_H + 10)
        talk = self._bubble(bubble) if bubble and bubble.show > 0 else None
        if talk:
            bx, by, bw, bh = talk[1]
            x0, y0 = min(x0, bx / s - 1), min(y0, by / s - 1)
            x1, y1 = max(x1, (bx + bw) / s + 1), max(y1, (by + bh) / s + 1)
        left, top = math.floor(x0 * s), math.floor(y0 * s)
        self.tone = self.t[pill.kind if pill else "work"]   # чем светиться: цветом работы или отдыха
        out = Image.new("RGBA", (math.ceil(x1 * s) - left, math.ceil(y1 * s) - top))
        at = (-left, -top)                      # середина глазика на картинке
        half = self.t["tile"] / 2
        zones = {"eye": tuple(round(v * s) for v in (-half, -half, half, half))}
        self._effects(out, at, pose, behind=True)
        self._place(out, at, pose)
        self._effects(out, at, pose, behind=False)
        if pill:
            im = self._pill(pill)
            x, y = round(-im.width / 2), round((self.t["tile"] / 2 + PILL_GAP - 4) * s)
            _over(out, im, at[0] + x, at[1] + y)
            zones["pill"] = (x + round(4 * s), y + round(3 * s), x + im.width - round(4 * s), y + im.height - round(5 * s))
        if talk:
            im, (bx, by, _, _), spots = talk
            _over(out, im, at[0] + bx, at[1] + by)
            zones.update({n: (r[0] + bx, r[1] + by, r[2] + bx, r[3] + by) for n, r in spots.items()})
        if pose.alpha < 1:
            out.putalpha(out.getchannel("A").point([round(v * max(0.0, pose.alpha)) for v in range(256)]))
        return Frame(out, left, top, zones)

    def _place(self, out: Image.Image, at: tuple, pose: Pose) -> None:
        tile, k, n = self._tile(pose), self.k, self.side
        whole = (math.floor(pose.dx * self.s), math.floor(pose.dy * self.s))
        rest = (pose.dx * k - whole[0] * self.fine, pose.dy * k - whole[1] * self.fine)
        if pose.angle or pose.sx != 1 or pose.sy != 1 or any(rest):
            m = round(16 * self.s) * self.fine  # чтобы наклонённые углы не обрезались
            a = math.radians(pose.angle)
            cos, sin = math.cos(a), math.sin(a)
            py = pose.pivot * self.t["tile"] / 2 * k
            cx = n / 2 + m + rest[0]
            cy = n / 2 + m + rest[1] + py
            ca, cb, cd, ce = cos / pose.sx, sin / pose.sx, -sin / pose.sy, cos / pose.sy
            tile = tile.transform((n + 2 * m, n + 2 * m), Image.AFFINE,
                                  (ca, cb, n / 2 - ca * cx - cb * cy, cd, ce, n / 2 + py - cd * cx - ce * cy),
                                  Image.BICUBIC)
        if self.fine > 1:
            tile = tile.resize((tile.width // self.fine, tile.height // self.fine), Image.LANCZOS)
        x, y = at[0] + whole[0] - tile.width // 2, at[1] + whole[1] - tile.height // 2
        if pose.glow > 0:
            self._glow(out, x, y, pose, tile)
        up = max(0.0, -pose.dy) if pose.pivot > 0 else 0.0
        if up > 1:                              # подпрыгнул: на земле остаётся пятно, тем меньше, чем он выше
            n = round(self.t["tile"] * self.s * (1 - up / 60))
            spot = shape((n, round(12 * self.s)), lambda d, f: d.ellipse((4 * f, 4 * f, (n - 4) * f, 8 * self.s * f), fill=255))
            _over(out, tint("#0a0714", spot.filter(ImageFilter.GaussianBlur(2 * self.s)), min(.4, up / 20)),
                  at[0] - n // 2, at[1] + round((self.t["tile"] / 2 - 5) * self.s))
        m = round(12 * self.s)
        _over(out, self._shadow(tile, m, pose, .46 * (1 - min(.5, up / 30))), x - m, y - m + round(3 * self.s))
        _over(out, tile, x, y)

    def _shadow(self, tile: Image.Image, m: int, pose: Pose, alpha: float) -> Image.Image:
        def make():
            soft = ImageOps.expand(tile.getchannel("A"), m).filter(ImageFilter.GaussianBlur(4.5 * self.s))
            return tint("#0a0714", soft, alpha)
        still = pose.sx == pose.sy == 1 and not pose.angle and not pose.dx and not pose.dy
        return self.kept(("shadow", tile.size), make) if still else make()

    def _glow(self, out: Image.Image, x: int, y: int, pose: Pose, tile: Image.Image) -> None:
        """Сияние по контуру оправы."""
        m = round(14 * self.s)
        a = ImageOps.expand(tile.getchannel("A"), m).filter(ImageFilter.GaussianBlur(7 * self.s))
        _over(out, tint(self.tone, a.point([min(255, v * 2) for v in range(256)]), min(1.0, pose.glow)),
              x - m, y - m)

    # ---------- эффекты звонка

    def _effects(self, out: Image.Image, at: tuple, pose: Pose, behind: bool) -> None:
        for name, *v in pose.fx:
            if (name in ("wave", "ring", "beat", "ripple")) == behind:
                getattr(self, "_" + name)(out, at, *v)

    def _spot(self, out: Image.Image, at: tuple, box: tuple, draw, tone: str, alpha: float, blur: float = 0.0) -> Image.Image:
        """Один эффект на своём листке. box в точках от середины глазика, draw(рисовалка, перевод точек в её пиксели)."""
        s, fine = self.s, 3 if self.s < 1.6 else 2
        m = 1 + blur * 3
        x, y = math.floor((box[0] - m) * s), math.floor((box[1] - m) * s)
        w, h = math.ceil((box[2] + m) * s) - x, math.ceil((box[3] + m) * s) - y
        im = Image.new("L", (w * fine, h * fine))
        draw(ImageDraw.Draw(im), lambda a, b: ((a * s - x) * fine, (b * s - y) * fine), s * fine)
        im = im.reduce(fine)
        if blur:
            im = im.filter(ImageFilter.GaussianBlur(blur * s))
        _over(out, tint(tone, im, alpha), at[0] + x, at[1] + y)
        return im

    def _wave(self, out, at, side: int, p: float) -> None:
        """Две дуги звука сбоку от колокольчика."""
        def draw(d, to, q):
            for far, thick in ((41, 2.6), (49, 2.1)):
                r, start = far + 11 * p, -34 if side > 0 else 146
                d.arc((*to(-r, -r), *to(r, r)), start, start + 68, fill=255, width=max(1, round(thick * q)))
        self._spot(out, at, (28, -36, 62, 36) if side > 0 else (-62, -36, -28, 36), draw, self.tone,
                   (1 - p) ** 1.3 * min(1, p * 8))

    def _outline(self, out, at, far: float, thick: float, alpha: float, blur: float = 0.0) -> None:
        """Контур оправы на расстоянии far от неё."""
        r = self.t["tile"] / 2 + far
        self._spot(out, at, (-r, -r, r, r), lambda d, to, q: d.rounded_rectangle(
            (*to(-r, -r), *to(r, r)), (16 + far) * q, outline=255, width=max(1, round(thick * q))), self.tone, alpha, blur)

    def _ring(self, out, at, p: float) -> None:
        self._outline(out, at, 4 + 20 * p, 2.2 * (1 - p) + .6, (1 - p) ** 1.5 * min(1, p * 8))

    def _beat(self, out, at, p: float) -> None:
        self._outline(out, at, 2 + 14 * p, 9 * (1 - p) + 1, (1 - p) ** 1.5 * min(1, p * 8), 2.2)

    def _ripple(self, out, at, p: float) -> None:
        """Круг по воде."""
        rx = 30 + 32 * p
        self._spot(out, at, (-rx, 35 - rx * .3, rx, 35 + rx * .3), lambda d, to, q: d.ellipse(
            (*to(-rx, 35 - rx * .3), *to(rx, 35 + rx * .3)), outline=255, width=max(1, round((2.6 - 1.6 * p) * q))),
            self.tone, (1 - p) ** 1.2 * min(1, p * 6))

    def _figure(self, out, at, points: list, tone: str, alpha: float, halo: str = "") -> None:
        box = (min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points))
        def draw(d, to, q):
            d.polygon([to(x, y) for x, y in points], fill=255)
        if halo:
            self._spot(out, at, box, draw, halo, alpha * .9, 2.0)
        self._spot(out, at, box, draw, tone, alpha)

    def _star(self, out, at, x: float, y: float, r: float, alpha: float) -> None:
        self._figure(out, at, star(x, y, r), "#ffefd2", alpha, "#cdb6ff")

    def _heart(self, out, at, x: float, y: float, r: float, alpha: float) -> None:
        self._figure(out, at, heart(x, y, r), self.tone, alpha)

    def _drop(self, out, at, x: float, y: float, r: float, alpha: float) -> None:
        self._spot(out, at, (x - r, y - r, x + r, y + r), lambda d, to, q: d.ellipse((*to(x - r, y - r), *to(x + r, y + r)), fill=255),
                   self.tone, alpha)

    def _ball(self, out: Image.Image, at: tuple, tone: str, x: float, y: float, r: float, alpha: float) -> None:
        """Глиняный шарик: блик сверху, тень снизу."""
        n = round((2 * r + 4) * self.s)

        def make():
            c, q = n / 2, r * self.s
            whole = shape((n, n), lambda d, f: d.ellipse([v * f for v in (c - q, c - q, c + q, c + q)], fill=255))
            im = gradient((n, n), "#ffffff", "#000000", whole)
            im = Image.blend(tint(tone, whole), im, .22)
            shine = shape((n, n), lambda d, f: d.ellipse([v * f for v in (c - q * .55, c - q * .7, c + q * .1, c - q * .15)],
                                                         fill=255))
            im.alpha_composite(tint("#ffffff", shine, .4))
            return im
        im = self.kept(("ball", tone, n), make)
        if alpha < 1:
            im = im.copy()
            im.putalpha(im.getchannel("A").point([round(v * max(0.0, alpha)) for v in range(256)]))
        _over(out, im, at[0] + round(x * self.s) - n // 2, at[1] + round(y * self.s) - n // 2)

    # ---------- время

    def _pill(self, pill: Pill) -> Image.Image:
        t, s = self.t, self.s

        def make():
            f = Type(t["font"], round(13 * s), 800)
            digit = max(f.width(c) for c in "0123456789")       # цифры одной ширины: время не дрожит
            steps = [digit if c.isdigit() else f.width(c) for c in pill.text]
            mark = 11 * s if pill.status == "pause" else 0
            w = max(round(56 * s), round(sum(steps) + mark + 22 * s))
            part = round(w * max(0.0, min(1.0, pill.part)))
            m, h = round(4 * s), round(PILL_H * s)
            size = (w + 2 * m, h + round(8 * s))
            top = round(3 * s)
            box = (m, top, m + w, top + h)
            tone, whole = t[pill.kind], rounded(size, box, h / 2)
            im = tint("#0a0714", rounded(size, (m, top + 1.5 * s, m + w, top + h + 1.5 * s), h / 2).filter(
                ImageFilter.GaussianBlur(2 * s)), .42)
            im.alpha_composite(tint(t["pill"], whole))
            level = .16 if pill.status == "pause" else .36
            fill = Image.new("L", size)
            ImageDraw.Draw(fill).rectangle((0, 0, m + part, size[1]), fill=255)
            im.alpha_composite(tint(tone, whole, .10))
            im.alpha_composite(tint(tone, ImageChops.multiply(whole, fill), level + .34 * pill.pulse))
            if self.theme == "clay":
                im.alpha_composite(tint(tone, self._dashes(size, box, h / 2), .9))
            elif not self.theme.startswith("soft"):
                im.alpha_composite(tint(tone, rounded(size, box, h / 2, max(1.0, 1.1 * s)), .4 if mark else .75))
            ink = t["strong"] if self.theme in ("clay", "soft", "soft-mint") else t["text"]
            x, y, words = m + (w - sum(steps) - mark) / 2, top + h / 2, []
            if mark:                            # пауза: две палочки перед временем
                bars = shape(size, lambda d, q: [d.rounded_rectangle(
                    [v * q for v in (x + i, y - 4 * s, x + i + 2.2 * s, y + 4 * s)], s * q, fill=255) for i in (0, 4 * s)])
                im.alpha_composite(tint(ink, bars, .75))
                x += mark
            for c, step in zip(pill.text, steps):
                words.append((c, x + (step - f.width(c)) / 2, y))
                x += step
            im.alpha_composite(tint(ink, f.mask(size, words), .75 if mark else 1))
            return im
        return self.kept(("pill", pill.text, round(pill.part, 2), pill.kind, pill.status, round(pill.pulse, 1)), make)

    def _dashes(self, size: tuple, box: tuple, r: float) -> Image.Image:
        """Пунктирный контур."""
        line, gaps = rounded(size, box, r, max(1.0, 1.4 * self.s)), Image.new("L", size, 255)
        d, step = ImageDraw.Draw(gaps), 5 * self.s
        for i in range(int(size[0] / step) + 1):
            d.rectangle((i * step, 0, i * step + step * .38, box[1] + 3 * self.s), fill=0)
            d.rectangle((i * step, box[3] - 3 * self.s, i * step + step * .38, size[1]), fill=0)
        return ImageChops.multiply(line, gaps)

    # ---------- облачко

    def bubble_size(self, b: Bubble) -> tuple:
        """Ширина и высота облачка в пикселях, без тени."""
        x0, y0, x1, y1 = self._bubble(b)[2]["bubble"]
        return (x1 - x0) * self.zoom, (y1 - y0) * self.zoom

    zoom = 1            # во сколько раз картинка увеличивается в самом конце (у черепка)

    def _bubble(self, b: Bubble) -> tuple:
        """(картинка, (x, y, ширина, высота) от середины глазика, кнопки на картинке)."""
        t, s = self.t, self.s
        body, bold = Type(t["font"], round(13 * s), 650 if t["font"] == "nunito" else 400), Type(t["font"], round(12.5 * s), 800)
        lines = balanced(b.text, body.width, TEXT_W * s)
        line = round(18.5 * s)
        wide = [round(bold.width(n) + 25 * s) for _, n in b.buttons]
        gap, pad, tail, m = round(8 * s), round(14 * s), round(8 * s), round(14 * s)
        row = sum(wide) + gap * (len(wide) - 1) if wide else 0
        w = round(max(max(body.width(x) for x in lines), row)) + 2 * pad
        bh = round(29 * s)
        h = round(11 * s) + line * len(lines) + (round(9 * s) + bh if wide else 0) + round((14 if wide else 12) * s)
        size = (w + tail + 2 * m, h + 2 * m)
        x0 = m if b.side < 0 else m + tail      # хвостик смотрит на глазик
        box = (x0, m, x0 + w, m + h)
        spots, x, y = {"bubble": box}, x0 + pad, m + round(11 * s) + line * len(lines) + round(9 * s)
        for (name, _), n in zip(b.buttons, wide):
            spots[name] = (x, y, x + n, y + bh)
            x += n + gap
        nose = m + h / 2 + b.up * s             # где хвостик: напротив середины глазика
        nose = max(m + 22 * s, min(m + h - 22 * s, nose))

        def make():
            tip = (x0 + w + tail - 1, nose) if b.side < 0 else (m + 1, nose)
            root = x0 + w - 2 * s if b.side < 0 else x0 + 2 * s

            def body_shape(d, f):
                d.rounded_rectangle([v * f for v in (box[0], box[1], box[2] - 1, box[3] - 1)], t["round"] * s * f, fill=255)
                d.polygon([(root * f, (nose - 8 * s) * f), (tip[0] * f, tip[1] * f), (root * f, (nose + 8 * s) * f)], fill=255)
            whole = shape(size, body_shape)
            im = tint("#0a0714", ImageChops.offset(whole, 0, round(3 * s)).filter(ImageFilter.GaussianBlur(5 * s)), .5)
            im.alpha_composite(gradient(size, *t["panel"], whole))
            edge = t["edge"] or (t[b.kind] if self.theme == "classic" else None)
            if edge:                            # тонкая рамка: контур внутри общей формы, вместе с хвостиком
                thick = max(1, round(1.2 * s))
                inside = whole.filter(ImageFilter.MinFilter(thick * 2 + 1))
                im.alpha_composite(tint(edge, ImageChops.subtract(whole, inside)))
            elif self.theme == "clay":
                im.alpha_composite(tint("#ffffff", ImageChops.subtract(whole, ImageChops.offset(whole, 0, round(1.6 * s))), .4))
                im.alpha_composite(tint("#0c3a38", ImageChops.subtract(whole, ImageChops.offset(whole, 0, -round(2.4 * s))), .5))
                i = 6 * s
                im.alpha_composite(tint("#fffaf0", self._dash_box(size, (box[0] + i, box[1] + i, box[2] - i, box[3] - i - s),
                                                                  (t["round"] - 5) * s), .5))
            else:
                im.alpha_composite(tint("#ffffff", ImageChops.subtract(whole, ImageChops.offset(whole, 0, round(1.4 * s))), .9))
            im.alpha_composite(tint(t["text"], body.mask(size, [
                (text, x0 + pad, m + round(11 * s) + line * (i + .5)) for i, text in enumerate(lines)])))
            for i, (name, label) in enumerate(b.buttons):
                self._button(im, spots[name], label, bold, main=i == 0, hot=name == b.hover, down=name == b.down)
            return im
        im = self.kept(("bubble", b.text, b.buttons, b.kind, b.side, round(nose), b.hover, b.down), make)
        if b.show < 1:
            im = im.copy()
            im.putalpha(im.getchannel("A").point([round(v * b.show) for v in range(256)]))
        slide = round((1 - b.show) * 10 * s) * -b.side
        near = round((self.t["tile"] / 2 + NEAR) * s)
        x = -near - (x0 + w) if b.side < 0 else near - x0
        y = -round(m + h / 2 + b.up * s)
        return im, (x + slide, y, *size), spots

    def _dash_box(self, size: tuple, b: tuple, r: float) -> Image.Image:
        """Строчка по краю облачка в войлочной теме."""
        n, k = max(size), self.k
        self.k = self.s                         # здесь рисуем уже в пикселях экрана
        try:
            return self._stitch(n, b, r).crop((0, 0, *size))
        finally:
            self.k = k

    def _button(self, im: Image.Image, r: tuple, label: str, f, main: bool, hot: bool, down: bool) -> None:
        t, s, size = self.t, self.s, im.size
        push = round(1.5 * s) if down else 0
        box = (r[0], r[1] + push, r[2], r[3] + push)
        turn = min(t["btn_round"] * s, (r[3] - r[1]) / 2)
        whole = rounded(size, box, turn)
        if self.theme in ("soft", "soft-mint", "clay") and not down:
            im.alpha_composite(tint("#1c1408", ImageChops.offset(whole, 0, round(2 * s)).filter(
                ImageFilter.GaussianBlur((1 if self.theme == "clay" else 2) * s)), .32 if main else .22))
        if main:
            im.alpha_composite(gradient(size, *t["main"], whole, slant=self.theme != "clay"))
        else:
            im.alpha_composite(tint(t["side"], whole))
        if self.theme == "clay":
            im.alpha_composite(tint("#ffffff", ImageChops.subtract(whole, ImageChops.offset(whole, 0, round(1.4 * s))), .45))
            im.alpha_composite(tint("#000000", ImageChops.subtract(whole, ImageChops.offset(whole, 0, -round(2 * s))), .16))
        elif self.theme == "glass":
            im.alpha_composite(tint("#ffffff", rounded(size, box, turn, max(1.0, s)), .4 if main else .28))
        if hot:
            im.alpha_composite(tint("#ffffff", whole, .16 if main or self.theme in ("classic", "glass") else .6))
        im.alpha_composite(tint(t["main_text"] if main else t["side_text"], f.mask(size, [
            (label, (box[0] + box[2] - f.width(label)) / 2, (box[1] + box[3]) / 2)])))


# ----------------------------------------------------------------- черепок

# Как в шапке окна, только с тенями: H свет, B кость, L тень. Нижние два ряда это челюсть.
SKULL = """
...HHHHBB...
.HHHBBBBBBB.
HHBBBBBBBBBL
HBBBBBBBBBBL
HBBBBBBBBBBL
BBBBBBBBBBLL
BBB.BBBB.BLL
.BBBB..BBLL.
..BBBBBBLL..
..#.#..#.#..
..BBBBBBLL..
...BBBBLL...""".split()
BONE = {"H": "#fbf4df", "B": "#e6d8b5", "L": "#b7a377", "#": "#cdbd95", "K": "#0b0304", "S": "#2a070c",
        "R": "#ff3b4e", "Y": "#ffd27a"}
SOCKETS = ((2, 4), (7, 4))      # левый верхний угол каждой глазницы 3x2
SNORE = ("####", "..#.", ".#..", "####")


class SkullPainter(Painter):
    """Черепок темы «Special for sis». Всё рисуется по клеточкам и увеличивается целым числом раз, без сглаживания.
    Одна клеточка это две точки, как в самой теме; клетка черепка это три клеточки."""

    def __init__(self, theme: str, scale: float):
        self.theme, self.s, self.t = theme, scale, THEMES[theme]
        self.zoom = max(1, math.ceil(2 * scale - .5))   # пикселей экрана в клеточке; на 125 % лучше поменьше
        self.f = ImageFont.truetype(str(UI / "fonts" / "Tiny5.ttf"), 8)
        self._cache = OrderedDict()

    def _skull(self, pose: Pose) -> Image.Image:
        """14x17 клеток: черепок с чёрным контуром, челюсть может отвиснуть на две клетки."""
        def make():
            jaw, cells = pose.jaw, {}
            for y, row in enumerate(SKULL):
                for x, c in enumerate(row):
                    if c != ".":
                        cells[x, y + (jaw if y > 9 else 0)] = c
            for y in range(10, 10 + jaw):           # рот
                for x in range(3, 9):
                    cells[x, y] = "S"
            for x, y in ((3, 6), (8, 6), (5, 7), (6, 7), (3, 9), (5, 9), (6, 9), (8, 9)):
                cells[x, y] = "S"                   # уголки глазниц, нос и щели между зубами
            shut = pose.lid > .5
            for sx, sy in SOCKETS:
                for i in range(3):
                    for j in range(2):
                        cells[sx + i, sy + j] = "B" if shut and j == 0 else "S"
                if shut:
                    cells[sx + 1, sy + 2] = "B"
                elif pose.eyes:
                    if pose.eyes > 1:               # вспыхнули сердечками
                        for x, y in ((0, 0), (2, 0), (0, 1), (1, 1), (2, 1), (1, 2)):
                            cells[sx + x, sy + y] = "R"
                        cells[sx + 1, sy] = "B"
                    else:
                        cells[sx + 1 + round(pose.look[0]), sy + (1 if pose.look[1] > .35 else 0)] = "R"
            edge = {(x + dx, y + dy) for x, y in cells for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))} - set(cells)
            im = Image.new("RGBA", (14, 17))
            for (x, y), c in cells.items():
                im.putpixel((x + 1, y + 1), color(BONE[c]))
            for x, y in edge:
                im.putpixel((x + 1, y + 1), color(BONE["K"]))
            return im.resize((42, 51), Image.NEAREST)
        look = (round(pose.look[0]), pose.look[1] > .35) if pose.eyes else 0
        return self.kept(("skull", pose.jaw, pose.lid > .5, pose.eyes, look), make)

    def frame(self, pose: Pose = Pose(), pill: Pill | None = None, bubble: Bubble | None = None) -> Frame:
        # середина глазика это середина черепка 14x14 без отвисшей челюсти
        x0, y0, x1, y1 = -34, -37, 34, 42
        talk = self._bubble(bubble) if bubble and bubble.show > 0 else None
        if talk:
            bx, by, bw, bh = talk[1]
            x0, y0, x1, y1 = min(x0, bx), min(y0, by), max(x1, bx + bw), max(y1, by + bh)
        out = Image.new("RGBA", (x1 - x0, y1 - y0))
        d = ImageDraw.Draw(out)
        zones = {"eye": (-21, -21, 21, 21)}
        sk = self._skull(pose)
        x, y = round(pose.dx / 2), round(pose.dy / 2)
        shadow = Image.new("RGBA", sk.size, color("#000000", .45))      # тень ступенькой, как у кнопок темы
        shadow.putalpha(ImageChops.multiply(shadow.getchannel("A"), sk.getchannel("A").point([255 * (v > 0) for v in range(256)])))
        _over(out, shadow, x - 20 - x0, max(y, 0) - 20 - y0 + (2 if y < 0 else 0))
        _over(out, sk, x - 21 - x0, y - 21 - y0)
        for name, *v in pose.fx:
            if name == "spark":
                sx, sy, n, tone = v
                d.rectangle((sx - x0, sy - y0, sx - x0 + n - 1, sy - y0 + n - 1), fill=color(tone))
            elif name == "bang":                    # чёрточки «дзынь» по бокам
                for side in (-1, 1):
                    for dy, a, b in ((-9, 0, 3), (0, 1, 5), (9, 0, 3)):
                        for i in range(a, b):
                            px, py = side * (24 + v[0] + i) + (side < 0) * -1, dy + (dy // 9) * i // 2
                            d.rectangle((px - x0, py - y0 - 1, px - x0, py - y0), fill=color(BONE["Y"]))
        if pose.snore:
            for n, (zx, zy) in enumerate(((17, -22), (23, -30))[:pose.snore]):
                for j, row in enumerate(SNORE):
                    for i, c in enumerate(row):
                        if c == "#":
                            d.point((zx + i + 1 - x0, zy + j + 1 - y0), fill=color(BONE["K"]))
                for j, row in enumerate(SNORE):
                    for i, c in enumerate(row):
                        if c == "#":
                            d.point((zx + i - x0, zy + j - y0), fill=color(BONE["H"]))
        if pill:
            im = self._pill(pill)
            px, py = -(im.width // 2), 25
            _over(out, im, px - x0, py - y0)
            zones["pill"] = (px, py, px + im.width, py + im.height)
        if talk:
            im, (bx, by, _, _), spots = talk
            _over(out, im, bx - x0, by - y0)
            zones.update({n: (r[0] + bx, r[1] + by, r[2] + bx, r[3] + by) for n, r in spots.items()})
        k = self.zoom
        out = out.resize((out.width * k, out.height * k), Image.NEAREST)
        if pose.alpha < 1:
            out.putalpha(out.getchannel("A").point([round(v * max(0.0, pose.alpha)) for v in range(256)]))
        return Frame(out, x0 * k, y0 * k, {n: tuple(v * k for v in r) for n, r in zones.items()})

    def _write(self, im: Image.Image, x: int, y: int, text: str, tone: str, shadow: str = "") -> None:
        """Надпись пиксельным шрифтом. y это верх заглавных букв (они ростом в пять клеточек)."""
        m = Image.new("1", (im.width, 12))
        d = ImageDraw.Draw(m)
        d.fontmode = "1"
        d.text((x, 0), text, font=self.f, fill=1)
        top = self.f.getbbox("Н")[1]
        for dx, value in (((1, shadow),) if shadow else ()) + ((0, tone),):
            _over(im, tint(value, m.convert("L")), dx, y - top + dx)

    def _pill(self, pill: Pill) -> Image.Image:
        def make():
            mark = 5 if pill.status == "pause" else 0
            w, h = max(30, round(self.f.getlength(pill.text)) + 11 + mark), 13
            im = Image.new("RGBA", (w + 1, h + 1))
            d = ImageDraw.Draw(im)
            d.rectangle((1, 1, w, h), fill=color("#000000", .4))
            d.rectangle((0, 0, w - 1, h - 1), fill=color("#5c111c"), outline=color(BONE["K"]))
            d.rectangle((2, 2, w - 3, h - 3), fill=color("#14040a"))
            full = round((w - 4) * max(0.0, min(1.0, pill.part)))
            tone = color(self.t[pill.kind])
            dim = (.35 if mark else .62) + .3 * round(pill.pulse)
            if full:
                bar = Image.new("RGBA", (full, h - 4), (*(round(c * dim) for c in tone[:3]), 255))
                im.paste(bar, (2, 2))
                d.line((2, 2, 1 + full, 2), fill=(*(min(255, round(c * dim + 45)) for c in tone[:3]), 255))
            x = (w - round(self.f.getlength(pill.text)) + 1 - mark) // 2
            if mark:
                for i in (0, 2):
                    d.rectangle((x + i, 4, x + i, 8), fill=color(BONE["H"]))
                x += mark
            self._write(im, x, 4, pill.text, BONE["H"], BONE["K"])
            return im
        return self.kept(("pill", pill.text, round(pill.part, 2), pill.kind, pill.status, round(pill.pulse)), make)

    def _plate(self, d, r: tuple, fill: str, light: str, dark: str) -> None:
        """Плашка темы: чёрный контур без уголков, внутри светлая и тёмная кромки."""
        x0, y0, x1, y1 = r[0], r[1], r[2] - 1, r[3] - 1
        d.rectangle((x0 + 1, y0, x1 - 1, y1), fill=color(BONE["K"]))
        d.rectangle((x0, y0 + 1, x1, y1 - 1), fill=color(BONE["K"]))
        d.rectangle((x0 + 1, y0 + 1, x1 - 1, y1 - 1), fill=color(dark))
        d.rectangle((x0 + 1, y0 + 1, x1 - 2, y1 - 2), fill=color(light))
        d.rectangle((x0 + 2, y0 + 2, x1 - 2, y1 - 2), fill=color(fill))

    def _bubble(self, b: Bubble) -> tuple:
        width = self.f.getlength
        lines = balanced(b.text, width, 118)
        wide = [round(width(n)) + 11 for _, n in b.buttons]
        row = sum(wide) + 4 * (len(wide) - 1) if wide else 0
        w = round(max(max(width(x) for x in lines), row)) + 14
        h = 8 + 9 * len(lines) + (15 + 5 if wide else 0) + 3
        tail, m = 4, 1
        size = (w + tail + 2 * m, h + 2 * m)
        x0 = m if b.side < 0 else m + tail
        spots, x, y = {"bubble": (x0, m, x0 + w, m + h)}, x0 + 7, m + 8 + 9 * len(lines) + 2
        for (name, _), n in zip(b.buttons, wide):
            spots[name] = (x, y, x + n, y + 15)
            x += n + 4
        nose = max(m + 9, min(m + h - 9, round(m + h / 2 + b.up / 2)))

        def make():
            im = Image.new("RGBA", size)
            d = ImageDraw.Draw(im)
            self._plate(d, (x0, m, x0 + w, m + h), "#1a0508", "#8a2a36", "#4a0d16")
            for i in range(tail + 1):               # хвостик лесенкой
                px = x0 + w - 2 + i if b.side < 0 else x0 + 1 - i
                half = tail - i
                d.line((px, nose - half, px, nose + half), fill=color(BONE["K"]))
                if half > 0:
                    d.line((px, nose - half + 1, px, nose + half - 1), fill=color("#8a2a36" if i > 0 else "#1a0508"))
            for i, text in enumerate(lines):
                self._write(im, x0 + 7, m + 8 + 9 * i, text, BONE["H"], BONE["K"])
            for i, (name, label) in enumerate(b.buttons):
                r, down, hot = spots[name], name == b.down, name == b.hover
                fill, light, dark = ("#b3122a", "#ff5a6e", "#6d0a18") if i == 0 else ("#4a0d16", "#8a2a36", "#25060b")
                if hot:
                    fill = "#d8213a" if i == 0 else "#6b1824"
                self._plate(d, r, fill, *((dark, light) if down else (light, dark)))
                self._write(im, r[0] + 6 + down, r[1] + 5 + down, label, BONE["H"], BONE["K"])
            return im
        im = self.kept(("bubble", b.text, b.buttons, b.side, nose, b.hover, b.down), make)
        near = 21 + 6 + (round((1 - b.show) * 4))
        x = -near - (x0 + w) if b.side < 0 else near - x0
        return im, (x, -round(m + h / 2 + b.up / 2), *size), spots


# ----------------------------------------------------------------- как звенит каждая тема

def hump(t: float, a: float, b: float) -> float:
    """Горка: ноль до a и после b, единица посередине."""
    return math.sin(math.pi * (t - a) / (b - a)) if a < t < b else 0.0


def part(t: float, a: float, length: float) -> float | None:
    """Какая доля эффекта, начатого в a, уже прошла; None, если он не идёт."""
    return (t - a) / length if a < t < a + length else None


def smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _running(name: str, t: float, starts: tuple, length: float, *extra) -> list:
    return [(name, *extra, p) for p in (part(t, a, length) for a in starts) if p is not None]


def ring_classic(t: float) -> Pose:
    """Качается под верхним краем, как колокольчик, и от него расходятся дуги звука."""
    fade = math.exp(-1.35 * t) * smooth((2.3 - t) / .5)
    swing = math.sin(math.tau * t / .5) * fade
    fx = [("wave", 1 if i % 2 == 0 else -1, p) for i, p in
          enumerate(part(t, .1 + .25 * i, .62) for i in range(6)) if p is not None]
    return Pose(lid=-.08 * smooth(t / .1) * smooth((2.3 - t) / .3), look=(-.75 * swing, .1), angle=17 * swing, pivot=-1.0,
                fx=tuple(fx))


SPARKS = ((-47, -30, 9, .05), (44, -42, 11, .22), (50, 12, 7, .40), (-52, 18, 8, .55), (-20, -53, 7, .70),
          (28, 46, 8, .85), (-40, 44, 9, 1.05), (53, -16, 8, 1.2))


def ring_glass(t: float) -> Pose:
    """Стекло разгорается, от него уходят кольца света, вокруг вспыхивают звёздочки с логотипа."""
    lift = smooth(t / .5) * smooth((2.6 - t) / .7)
    fx = _running("ring", t, (0.0, .32, .64), 1.25)
    for x, y, r, start in SPARKS:
        p = part(t, start, .95)
        if p is not None:
            fx.append(("star", x * (1 + .1 * p), y * (1 + .1 * p), r * math.sin(math.pi * p) ** .7, 1.0))
    return Pose(lid=-.07 * lift, look=(0, -.5 * lift), sx=1 + .05 * lift, sy=1 + .05 * lift, dy=-3 * lift,
                glow=lift * (.75 + .25 * math.sin(math.tau * t / .65)), fx=tuple(fx))


def ring_soft(t: float) -> Pose:
    """Бьётся, как сердце: два толчка подряд, и всплывают сердечки."""
    beat = sum(.13 * hump(t, a, a + .24) + .08 * hump(t, a + .28, a + .5) - .025 * hump(t, a + .5, a + .8)
               for a in (0.0, 1.15))
    fx = _running("beat", t, (.05, .33, 1.2, 1.48), .75)
    for n, (x, start) in enumerate(((-20, .12), (16, .4), (-6, .75), (24, 1.25), (-26, 1.5))):
        p = part(t, start, 1.25)
        if p is not None:
            fx.append(("heart", x + 5 * math.sin(math.tau * p + n), -30 - 34 * (1 - (1 - p) ** 2), 6.5 * smooth(p / .2),
                       min(1.0, (1 - p) * 2.2)))
    return Pose(lid=-.05 * smooth(t / .1) * smooth((2.4 - t) / .3), sx=1 + beat, sy=1 + beat, fx=tuple(fx))


def ring_mint(t: float) -> Pose:
    """Качается на воде: от него расходятся круги, взлетают капли."""
    calm = smooth(t / .25) * smooth((3.0 - t) / .8)
    fx = _running("ripple", t, (0.0, .45, .9, 1.35, 1.8), 1.3)
    for side, start, far, high, r in ((-1, .05, 26, 26, 3.4), (1, .12, 22, 32, 2.8), (1, .95, 30, 22, 3.2),
                                      (-1, 1.02, 20, 28, 2.6), (-1, 1.85, 27, 20, 2.8), (1, 1.9, 23, 25, 3.0)):
        p = part(t, start, .72)
        if p is not None:
            fx.append(("drop", side * (34 + far * p), 30 - high * 4 * p * (1 - p), r, min(1.0, (1 - p) * 4)))
    return Pose(lid=-.05 * calm, look=(.4 * math.sin(math.tau * t / 1.5) * calm, .3 * calm),
                angle=6 * math.sin(math.tau * t / 1.5) * calm, dy=4.5 * math.sin(math.tau * t / .9) * calm, fx=tuple(fx))


BALLS = ((-1, "#2c8a87", 25, 23, 5.4), (1, "#d06a43", 28, 27, 6.2), (1, "#b8a3e3", 15, 34, 4.4), (-1, "#8fb895", 13, 32, 4.6))


def ring_clay(t: float) -> Pose:
    """Подпрыгивает: присел, вытянулся, взлетел, плюхнулся. Из-под него разлетаются глиняные шарики."""
    sy, y = 1.0, 0.0
    for start, high in ((0.0, 25.0), (1.02, 13.0)):
        u = t - start
        air = .30 + high / 110                  # чем выше прыжок, тем дольше полёт
        if 0 <= u < .16:
            sy = 1 - .17 * math.sin(math.pi / 2 * min(1, u / .12))
        elif .16 <= u < .16 + air:
            p = (u - .16) / air
            y = -high * 4 * p * (1 - p)
            sy = 1 + .12 * abs(1 - 2 * p) ** 1.5
        elif .16 + air <= u < .16 + air + .38:
            p = (u - .16 - air) / .38
            sy = 1 - .20 * math.cos(math.pi * 1.5 * p) * (1 - p) ** 1.6
    fx = []
    for start in (.69, 1.6):
        for side, tone, far, high, r in BALLS:
            p = part(t, start, .7)
            if p is not None:
                fx.append(("ball", tone, side * (30 + far * p), 36 - high * 4 * p * (1 - p) + 4 * p, r, min(1.0, (1 - p) * 4)))
    return Pose(lid=-.07 if y < -4 else .18 * smooth((1 - sy) / .17), look=(0, -.8 if y < -4 else .3), sx=sy ** -.75, sy=sy, dy=y,
                pivot=1.0, fx=tuple(fx))


# черепок клацает зубами по кадрам, двенадцать в секунду: (челюсть, прыжок в точках, глаза)
CLACK = ((2, -6, 2), (0, 0, 1), (2, -6, 2), (0, 0, 1), (2, -6, 2), (0, 0, 1), (1, 0, 1), (0, 0, 1), (0, 0, 0), (0, 0, 1),
         (2, -4, 2), (0, 0, 1), (2, -4, 2), (0, 0, 1), (2, -4, 2), (0, 0, 1), (1, 0, 1), (0, 0, 1), (0, 0, 1), (0, 0, 0), (0, 0, 1))
CHIPS = ((-1, 5, 14, 2, "#ffd27a"), (1, 6, 11, 2, "#ff3b4e"), (-1, 4, 7, 1, "#fbf4df"), (1, 3, 17, 1, "#ffd27a"),
         (-1, 7, 10, 1, "#ff3b4e"), (1, 5, 6, 2, "#fbf4df"))


def ring_sis(t: float) -> Pose:
    """Черепок клацает челюстью и подпрыгивает, глазницы вспыхивают, в стороны летят искры."""
    n = min(len(CLACK) - 1, int(t * 12))
    jaw, dy, eyes = CLACK[n]
    fx = [("bang", 0 if n % 4 < 2 else 2)] if jaw == 2 else []
    for start in (0, 10):
        age = n - start
        if 0 <= age < 7:
            for side, fast, up, size, tone in CHIPS:
                fx.append(("spark", side * (17 + fast * age // 3), round(-6 - up * age * .55 + age * age * .75), size, tone))
    return Pose(jaw=jaw, dy=dy, eyes=eyes, look=((-1, 0, 1, 0)[n % 4] if eyes < 2 else 0, 0), fx=tuple(fx))


RINGS = {"classic": (2.3, ring_classic), "glass": (2.6, ring_glass), "soft": (2.4, ring_soft), "soft-mint": (3.0, ring_mint),
         "clay": (2.3, ring_clay), "sis": (len(CLACK) / 12, ring_sis)}


def ring(theme: str, t: float) -> Pose:
    """Поза через t секунд после звонка: один круг движения."""
    length, how = RINGS[theme]
    return how(t) if 0 <= t < length else Pose()


def painter(theme: str, scale: float) -> Painter:
    theme = theme if theme in THEMES else "classic"
    return (SkullPainter if theme == "sis" else Painter)(theme, scale)
