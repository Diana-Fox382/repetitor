"""Экранный перевод: строки со снимка собираются в надписи и абзацы, уходят модели словами, а перевод рисуется на тех же
местах: тем же цветом, той же высоты, на том же фоне.

Где строки и что в них написано, говорит ocr.py. Здесь всё остальное, что не зависит от окна: как разбить текст на куски,
что спросить у модели и как разобрать ответ, как закрасить оригинал и вписать перевод. Снимок модели не отправляется.
"""
from __future__ import annotations

import logging
import math
import re
import statistics
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

import core
import glossary
import ocr
import overlay

log = logging.getLogger("tutor")

CYRILLIC = ("ru",)                 # такие надписи узнаём сами и модели не отправляем
AT_ONCE, PART = 4, 1800            # столько запросов сразу и столько знаков в каждом
BREAK = " / "                      # так в запросе отмечена новая строка на экране
AGAIN = "Эти надписи уже переводились, но словарик был нарушен. Переведи их ещё раз и соблюди правила:"

# --------------------------------------------------------------------------
# Как выглядит строка: цвет букв, фон, размер
# --------------------------------------------------------------------------

@dataclass
class Look:
    ink: tuple[int, int, int]                    # цвет букв
    paper: tuple[int, int, int]                  # фон под ними
    flat: bool                                   # фон ровный, одного цвета
    size: float                                  # размер шрифта в точках
    heavy: float                                 # толщина букв: 0 обычные, 1 жирные
    core: tuple[int, int, int, int]              # место самих букв, без запаса

    @property
    def bold(self) -> bool:
        return self.heavy > (.6 if self.flat else .85)    # на пёстром фоне вес прибавляет тень


def _asian(text: str) -> bool:
    return any("\u2e80" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7af" or "\uff00" <= c <= "\uffef" for c in text)


def _run(row, middle: int, gap: int) -> tuple[int, int]:
    """Непрерывный кусок вокруг middle: от него в обе стороны, пока пустот не больше gap подряд. row: где что-то есть."""
    import numpy as np
    full = np.nonzero(row)[0]
    if not len(full):
        return 0, len(row)
    i = int(np.abs(full - middle).argmin())
    a = b = i
    while a > 0 and full[a] - full[a - 1] <= gap + 1:
        a -= 1
    while b < len(full) - 1 and full[b + 1] - full[b] <= gap + 1:
        b += 1
    return int(full[a]), int(full[b]) + 1


def _weight(text: str, bold: bool) -> float:
    """Какую часть своего места закрашивают буквы этой надписи, если набрать её обычным или жирным шрифтом."""
    f = font(48, bold, "ja" if _asian(text) else "ru")
    l, t, r, b = f.getbbox(text)
    im = Image.new("L", (max(1, r - l), max(1, b - t)))
    ImageDraw.Draw(im).text((-l, -t), text, fill=255, font=f)
    return sum(i * n for i, n in enumerate(im.histogram())) / 255 / (im.width * im.height)


def _fringed(np, d, top) -> bool:
    """Нарисованы ли буквы с цветными каёмками, как это делает Windows на экранах без увеличения (ClearType): красный, зелёный
    и синий у них сдвинуты друг от друга на треть точки. d: отличие от фона по цветам, top: наибольшее отличие."""
    pair = next((p for p in ((0, 2), (0, 1), (1, 2)) if min(top[p[0]], top[p[1]]) > 40), None)
    if pair is None or d.shape[1] < 4:
        return False
    a = np.abs(d) / np.maximum(top, 1)
    shift, slope = a[:, 1:-1, pair[0]] - a[:, 1:-1, pair[1]], a[:, 2:].mean(2) - a[:, :-2].mean(2)
    return abs(float((shift * slope).mean())) > .5 * float((shift ** 2).mean() * (slope ** 2).mean()) ** .5 + 1e-6


def look_of(px, line: ocr.Line) -> Look:
    """Как нарисована строка. px: снимок массивом (высота, ширина, 3), числа с точкой."""
    import numpy as np
    x0, y0, x1, y1 = line.box
    cut = px[y0:y1, x0:x1]
    h = y1 - y0
    # фон это самый частый цвет: рамка места может заходить за край кнопки. На пёстром фоне самым частым бывает цвет букв,
    # но тогда «буквами» окажется почти всё, и верить надо краям места
    code = (cut.astype(np.int32) >> 4) @ np.array([256, 16, 1])
    ring = np.concatenate([cut[:2].reshape(-1, 3), cut[-2:].reshape(-1, 3), cut[:, :2].reshape(-1, 3), cut[:, -2:].reshape(-1, 3)])
    for paper in (np.median(cut[code == np.bincount(code.ravel()).argmax()], axis=0), np.median(ring, axis=0)):
        far = np.abs(cut - paper).max(axis=2)
        strong = max(40.0, float(np.percentile(far[h // 5:h - h // 5], 98.5)))
        mask = far > strong * .42
        if mask[h // 4:h - h // 4].mean() < .5:
            break
    mask = mask.copy()
    for m in (mask, mask.T):                                               # то, что за краем кнопки, это не буквы
        for side in (m, m[::-1]):
            for row in side[:len(side) // 3]:
                if row.mean() < .7:
                    break
                row[:] = False
    side = min(h // 4, (x1 - x0) // 5)                                     # по бокам бывают скруглённые углы кнопки
    a, b = _run(mask[:, side:x1 - x0 - side].any(axis=1), h // 2, max(1, round(h * .11)))  # только своя строка: соседние видны краешком
    inside = mask[a:b]
    if not inside.any():
        return Look((0, 0, 0), tuple(int(v) for v in paper), True, h * .7, 0.0, line.box)
    cols = inside.sum(0) > 0
    c0, c1 = int(np.nonzero(cols)[0][0]), int(np.nonzero(cols)[0][-1]) + 1
    for left in (True, False):                                             # бока рамки у кнопки: черта во всю высоту места
        edge = _run(cols, c0 if left else c1 - 1, 0)
        if edge[1] - edge[0] < h * .25 and mask[:, edge[0]:edge[1]].any(axis=1).mean() > .93 and c1 - c0 > h:
            rest = np.nonzero(cols[edge[1]:] if left else cols[:edge[0]])[0]
            if len(rest):
                c0, c1 = (edge[1] + int(rest[0]), c1) if left else (c0, int(rest[-1]) + 1)
    w, tall = c1 - c0, b - a
    asian = _asian(line.text)
    if asian:
        size = tall / .92
    else:                                                                  # во сколько раз надпись меньше такой же, набранной в 100 точек
        q = overlay.font(100).getbbox(line.text or "Аг")
        by_h, by_w = 100 * tall / max(1, q[3] - q[1]), 100 * w / max(1, q[2] - q[0])
        size = min(max(by_w, by_h * .84), by_h * 1.12)
        if by_h > by_w * 1.3 and w > tall * 2:                             # буквы соседней строки слиплись с нашими
            size, need = by_w, max(4, round(by_w * (q[3] - q[1]) / 100))
            sums = np.convolve(inside[:, c0:c1].sum(1), np.ones(need), "valid")
            a += int(sums.argmax())
            b = a + need
    body, dist = cut[a:b, c0:c1], far[a:b, c0:c1]
    top = np.array([np.percentile(np.abs(body[..., i] - paper[i]), 97) for i in range(3)])
    if not (dist > strong * .42).any():
        ink = 255 - paper
    elif _fringed(np, body - paper, top):                                  # целиком закрашен каждый цвет в своих точках: спрашиваем их по одному
        d = (body - paper)[dist > strong * .42]
        ink = np.clip(paper + np.array([np.percentile(d[:, i] * (1 if d[:, i].mean() >= 0 else -1), 90) * (1 if d[:, i].mean() >= 0 else -1) for i in range(3)]), 0, 255)
    else:
        ink = np.median(body[dist >= np.percentile(dist[dist > strong * .42], 70)], axis=0)
    way = ink - paper                                                      # сколько краски в точке: среднее по цветам, каёмки его не меняют
    weight = float(np.clip(((body - paper) @ way) / max(900.0, float(way @ way)), 0, 1).mean())
    heavy = 0.0
    if len(line.text) > 1:
        thin, thick = _weight(line.text, False), _weight(line.text, True)
        heavy = float(np.clip((weight - thin) / (thick - thin), 0, 1)) if thick - thin > .02 else 0.0
    # ровный ли фон: почти все точки, которые не буквы, одного цвета (у букв ещё бывает мягкий край)
    calm = far[max(0, a - 1):b + 1, max(0, c0 - 2):c1 + 2]
    rest = calm[calm < strong * .3]
    flat = rest.size == 0 or float((rest < 4).mean()) > .66
    return Look(tuple(int(v) for v in ink), tuple(int(round(v)) for v in paper), flat, float(size), heavy, (x0 + c0, y0 + a, x0 + c1, y0 + b))


# --------------------------------------------------------------------------
# Строки -> куски текста
# --------------------------------------------------------------------------

@dataclass
class Block:
    """Кусок текста, который переводится вместе: надпись, пункт меню или абзац."""
    lines: list[ocr.Line]
    looks: list[Look]
    n: int = 0
    said: str = ""                               # перевод

    @property
    def box(self) -> tuple[int, int, int, int]:
        c = [k.core for k in self.looks]
        return min(b[0] for b in c), min(b[1] for b in c), max(b[2] for b in c), max(b[3] for b in c)

    @property
    def size(self) -> float:
        return statistics.median(k.size for k in self.looks)

    @property
    def text(self) -> str:
        return BREAK.join(x.text.replace(BREAK, "/") for x in self.lines)


_BULLET = re.compile(r"^\s*(?:[•·◦●○■□◆◇▪▶►✓✔✗*–—-]\s|\(?\d{1,2}[.)]\s|[a-zа-я][.)]\s)")


def _near(a: tuple, b: tuple) -> float:
    return max(abs(x - y) for x, y in zip(a, b))


def _follows(a: ocr.Line, la: Look, b: ocr.Line, lb: Look, right: float) -> bool:
    """Продолжает ли строка b строку a, которая стоит над ней. right: правый край куска, в котором a."""
    em = (la.size + lb.size) / 2
    ca, cb = la.core, lb.core
    step = (cb[1] + cb[3]) / 2 - (ca[1] + ca[3]) / 2
    if step < em * .8 or min(la.size, lb.size) / max(la.size, lb.size) < .8 or _near(la.ink, lb.ink) > 70 or abs(la.heavy - lb.heavy) > .6:
        return False
    if _BULLET.match(b.text) or min(ca[2], cb[2]) - max(ca[0], cb[0]) < em * .5:
        return False
    left, middle = abs(ca[0] - cb[0]) < em * .7, abs(ca[0] + ca[2] - cb[0] - cb[2]) / 2 < em * .7
    hang = _BULLET.match(a.text) and 0 < cb[0] - ca[0] < em * 2.4      # продолжение пункта со значком стоит чуть правее
    if not (left or middle or hang):
        return False
    asian = _asian(b.text)
    first = 1 if asian else len(b.text.split(" ", 1)[0]) + 1           # поместилось бы первое слово b в конец строки a?
    full = ca[2] + first * em * (1 if asian else .5) >= max(right, cb[2]) - em * .6
    if full:
        return step < em * (1.95 if asian else 1.75)
    # строка кончилась раньше края: это перенос, только если текст стоит по центру (облачко) или фраза явно не закончена
    middle = middle and abs(ca[0] - cb[0]) > em * .18
    return step < em * (1.8 if asian else 1.5) and (middle or (b.text[:1].islower() and a.text[-1:] not in ".!?:;"))


def blocks(img: Image.Image, lines: list[ocr.Line]) -> list[Block]:
    """Собрать строки в куски. Ошибиться не страшно: модель сама скажет, один это текст или разные пункты."""
    import numpy as np
    px = np.asarray(img.convert("RGB"), np.float32)
    items = [(x, look_of(px, x)) for x in lines if x.text]
    items.sort(key=lambda i: (i[1].core[1] + i[1].core[3], i[1].core[0]))
    _agree([k for _, k in items])
    items = _rows(items)
    out: list[Block] = []
    for line, look in items:
        best, gap = None, 0.0
        for b in out:
            last, k = b.lines[-1], b.looks[-1]
            d = look.core[1] - k.core[1]
            if (best is None or d < gap) and _follows(last, k, line, look, max(x.core[2] for x in b.looks)):
                best, gap = b, d
        if best is not None:
            best.lines.append(line)
            best.looks.append(look)
        else:
            out.append(Block([line], [look]))
    out.sort(key=lambda b: (b.box[1], b.box[0]))
    for i, b in enumerate(out, 1):
        b.n = i
    return out


def _agree(looks: list[Look]) -> None:
    """Толщина букв в коротком слове видна неточно. Если рядом такие же надписи и у них она ясна, верим им."""
    for k in looks:
        if .4 < k.heavy < .9:
            same = [q.heavy for q in looks if q is not k and _near(q.ink, k.ink) < 16 and _near(q.paper, k.paper) < 8 and .88 < q.size / k.size < 1.14 and not .4 < q.heavy < .9]
            if len(same) > 1 and max(same) - min(same) < .5:
                k.heavy = statistics.median(same)


def _rows(items: list) -> list:
    """Одну строку поиск иногда разрезает пополам: склеиваем половинки обратно."""
    out: list = []
    for line, look in sorted(items, key=lambda i: i[1].core[0]):
        for i, (a, la) in enumerate(out):
            em = min(la.size, look.size)
            if (-em * .3 < look.core[0] - la.core[2] < em * .5 and abs(la.core[1] + la.core[3] - look.core[1] - look.core[3]) < em * .6
                    and min(la.size, look.size) / max(la.size, look.size) > .8 and _near(la.ink, look.ink) < 60 and abs(la.heavy - look.heavy) < .5):
                box = min(a.box[0], line.box[0]), min(a.box[1], line.box[1]), max(a.box[2], line.box[2]), max(a.box[3], line.box[3])
                core = la.core[0], min(la.core[1], look.core[1]), look.core[2], max(la.core[3], look.core[3])
                out[i] = ocr.Line(box, a.text + (" " if not _asian(a.text) else "") + line.text, min(a.sure, line.sure)), Look(la.ink, la.paper, la.flat and look.flat, la.size, la.heavy, core)
                break
        else:
            out.append((line, look))
    return sorted(out, key=lambda i: (i[1].core[1] + i[1].core[3], i[1].core[0]))


_NOT_WORDS = re.compile(r"^(?:https?://\S+|\S+@\S+\.\w+|[\w-]+(?:\.[\w-]+)+(?:/\S*)?|[A-Za-z]:\\\S*)$")
_NUMBER = re.compile(r"^[\d\s.,:;%×x/()+\-–—°#№$€£¥₽]*(?:px|pt|em|cm|mm|in|ppi|dpi|kb|mb|gb|tb|fps|hz|ms|am|pm|k|m|g|s|h|x)?[\d\s.,:;%×x/()+\-–—°#№$€£¥₽]*$", re.I)


def wanted(text: str, target: str) -> bool:
    """Нужен ли тут перевод: числа, адреса и то, что уже на нужном языке, модели не отправляем."""
    text = text.replace(BREAK, " ").strip()
    letters = [c for c in text if c.isalpha()]
    if len(letters) < (1 if _asian(text) else 2) or _NOT_WORDS.match(text) or _NUMBER.match(text):
        return False
    return not (target in CYRILLIC and ocr.cyrillic(text) > .6)


# --------------------------------------------------------------------------
# Разговор с моделью
# --------------------------------------------------------------------------

def parts(found: list[Block]) -> list[list[Block]]:
    """На сколько запросов разложить: большой экран переводится в несколько потоков, так быстрее."""
    size = sum(len(b.text) + 8 for b in found)
    n = max(1, min(AT_ONCE, math.ceil(size / PART)))
    out, cur, room = [], [], size / n
    for b in found:
        cur.append(b)
        room -= len(b.text) + 8
        if room <= 0 and len(out) < n - 1:
            out.append(cur)
            cur, room = [], size / n
    return out + ([cur] if cur else [])


def question(found: list[Block], title: str = "", rooms: dict | None = None) -> str:
    """rooms: номер -> сколько знаков помещается на месте надписи. Пишем это, только когда места мало."""
    def row(b):
        room = (rooms or {}).get(b.n)
        return f"[{b.n}] {b.text}" + (f" {{{room}}}" if room and room < len(b.text) * 1.5 + 2 else "")
    return (f"Окно: {title}\n\n" if title else "") + "\n".join(map(row, found))


_ANSWER = re.compile(r"^\s*\[(\d{1,4})\]\s*(.*?)\s*(?:\{\d+\})?\s*$")


class Answers:
    """Разбирает ответ, пока он печатается: номер надписи -> перевод. words: строчки для словарика."""

    def __init__(self):
        self._tail = ""
        self.words: list = []

    def feed(self, piece: str, final: bool = False) -> list[tuple[int, str]]:
        self._tail += piece
        lines = self._tail.split("\n")
        self._tail = "" if final else lines.pop()
        self.words += [w for w in map(glossary.new_word, lines) if w]
        return [(int(m[1]), m[2]) for m in map(_ANSWER.match, lines) if m]


def known(text: str, words) -> str | None:
    """Вся надпись это слово из словарика с готовым переводом: модель тут не нужна."""
    text = text.replace(BREAK, " ").strip()
    w = next((w for w in words if w.target and glossary.key(w.source) == glossary.key(text)), None)
    return None if w is None else w.target.upper() if text.isupper() and len(text) > 1 else w.target


def keeps(said: str, source: str) -> bool:
    """Перевод не нужен: модель ответила «=» или вернула то же самое."""
    return said.strip() in ("", "=") or said.replace(BREAK, " ").casefold() == source.replace(BREAK, " ").casefold()


# --------------------------------------------------------------------------
# Рисование
# --------------------------------------------------------------------------

_WIDE_FONTS = {"zh": ("msyh.ttc", "msyhbd.ttc", "simsun.ttc"), "ja": ("YuGothM.ttc", "YuGothB.ttc", "meiryo.ttc", "msgothic.ttc"), "ko": ("malgun.ttf", "malgunbd.ttf")}
_WIDE: dict = {}


def font(size: float, bold: bool, target: str = "ru"):
    """Шрифт, в котором есть буквы нужного языка."""
    size = max(6, round(size))
    if target not in _WIDE_FONTS:
        return overlay.font(size, bold)
    if (target, bold, size) not in _WIDE:
        names = _WIDE_FONTS[target]
        if bold:
            names = names[1:2] + names
        found = None
        for path in [d / n for n in names for d in overlay._FONT_DIRS] + ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]:
            try:
                found = ImageFont.truetype(str(path), size)
                break
            except OSError:
                continue
        _WIDE[target, bold, size] = found or overlay.font(size, bold)
    return _WIDE[target, bold, size]


def _wrap(text: str, f, width: float) -> list[str]:
    """Разложить текст по строкам не шире width."""
    out = []
    for piece in text.split("\n"):
        words = list(piece) if _asian(piece) and " " not in piece.strip() else piece.split(" ")
        glue, cur = "" if len(words) == len(piece) and _asian(piece) else " ", ""
        for w in words:
            new = cur + glue + w if cur else w
            if cur and f.getlength(new) > width:
                out.append(cur)
                cur = w
            else:
                cur = new
        out.append(cur)
    return out


def share(sizes: list[int], shown: list[int]) -> list[int]:
    """Разложить части перевода по строкам оригинала: сколько строк досталось каждой. sizes: длины частей, shown: длины строк.
    Доля части в переводе должна быть похожа на долю её строк в оригинале."""
    n, k = len(shown), len(sizes)
    p, q = [x / max(1, sum(sizes)) for x in sizes], [x / max(1, sum(shown)) for x in shown]
    best = {(0, 0): (0.0, [])}
    for i in range(1, k + 1):
        for j in range(i, n - (k - i) + 1):
            best[i, j] = min((best[i - 1, m][0] + abs(p[i - 1] - sum(q[m:j])), best[i - 1, m][1] + [j - m]) for m in range(i - 1, j) if (i - 1, m) in best)
    return best[k, n][1]


@dataclass
class Spot:
    """Куда ложится надпись: сколько места вокруг неё свободно и от какого края она растёт (left, center, right)."""
    left: float
    right: float
    top: float
    bottom: float
    align: str


class Painter:
    """Рисует перевод на прозрачном листе размером со снимок. Оригинал под переводом закрашивается его же фоном."""

    def __init__(self, img: Image.Image, found: list[Block], target: str = "ru"):
        import numpy as np
        self.np = np
        self.base = img.convert("RGB")
        self._px = None
        self.target, self.found = target, found
        self.sheet = Image.new("RGBA", img.size, (0, 0, 0, 0))
        self.taken = [(b.n, k.core) for b in found for k in b.looks]       # чужие надписи: на них не залезаем
        self.near = [(b.n, k.core, k.size, k.paper) for b in found for k in b.looks[:1]]
        self.places: dict[int, list] = {}      # что на листе занимает каждая надпись: закрашенный оригинал и буквы перевода
        self.w, self.h = self.base.size

    @property
    def px(self):
        """Снимок числами. На большом экране это 50 МБ, поэтому, когда всё нарисовано, их стоит отпустить (rest)."""
        if self._px is None:
            self._px = self.np.asarray(self.base, self.np.float32)
        return self._px

    def rest(self) -> None:
        self._px = None

    # ---------- место
    def _free(self, look: Look, box: tuple, dx: int, dy: int, most: int, mine: int) -> tuple[int, str]:
        """Сколько точек от края box свободно в эту сторону, пока фон не поменялся и не встретилась чужая надпись, и что там
        дальше: edge (край кнопки или рисунок), text (надпись) или "" (просто далеко)."""
        np = self.np
        x0, y0, x1, y1 = box
        if dx:
            lim = min(most, x0 if dx < 0 else self.w - x1)
            strip = self.px[max(0, y0):y1, (x0 - lim if dx < 0 else x1):(x0 if dx < 0 else x1 + lim)]
            lines = (strip[:, ::-1] if dx < 0 else strip).transpose(1, 0, 2)
        else:
            lim = min(most, y0 if dy < 0 else self.h - y1)
            strip = self.px[(y0 - lim if dy < 0 else y1):(y0 if dy < 0 else y1 + lim), max(0, x0):x1]
            lines = strip[::-1] if dy < 0 else strip
        if lim <= 0 or not lines.size:
            return 0, "edge"
        if look.flat:
            bad = np.abs(lines - np.array(look.paper, np.float32)).max(axis=2).max(axis=1) > 16
        else:                                   # фон пёстрый или переливается: идём, пока он меняется плавно
            bad = np.abs(np.diff(lines, axis=0, prepend=lines[:1])).max(axis=2).max(axis=1) > 26
        bad[:max(2, round(look.size * .12))] = False        # мягкий край самих букв
        n, why = (int(np.argmax(bad)), "edge") if bad.any() else (lim, "" if lim == most else "edge")
        for who, b in self.taken:               # место, куда уже лёг другой перевод, тоже занято
            if who == mine:
                continue
            if dx and b[1] < y1 and y0 < b[3]:
                d = x0 - b[2] if dx < 0 else b[0] - x1
            elif dy and b[0] < x1 and x0 < b[2]:
                d = y0 - b[3] if dy < 0 else b[1] - y1
            else:
                continue
            if 0 <= d <= n + 3:
                n, why = min(d, n), "text"
        return max(0, n), why

    def _align(self, b: Block, cores: list, left: float, right: float, em: float, alike: bool) -> str:
        """От какого края растёт текст: по его строкам, потом по соседям, потом по месту вокруг. alike: слева и справа от него
        одно и то же, края кнопки или другие надписи."""
        def spread(v):
            return max(v) - min(v)
        if len(cores) > 1:
            by = {"left": spread([c[0] for c in cores]), "center": spread([(c[0] + c[2]) / 2 for c in cores]), "right": spread([c[2] for c in cores])}
            if by["left"] < em * .18:
                return "left"
            return min(by, key=by.get) if min(by.values()) < em * .5 else "left"
        c = cores[0]
        count = {"left": 0, "center": 0, "right": 0}
        for who, q, size, paper in self.near:
            # надпись на кнопке равняется по кнопке, а не по тексту на странице вокруг: соседи только те, у кого фон такой же
            if who == b.n or _near(paper, b.looks[0].paper) > 6 or abs(size - em) > em * .22 or abs((q[2] - q[0]) - (c[2] - c[0])) < em * .4 or not em * .8 < abs(q[1] + q[3] - c[1] - c[3]) / 2 < em * 7:
                continue
            count["left"] += abs(q[0] - c[0]) < em * .18
            count["right"] += abs(q[2] - c[2]) < em * .18
            count["center"] += abs(q[0] + q[2] - c[0] - c[2]) / 2 < em * .22
        even = alike and max(left, right) < em * 7 and abs(left - right) <= max(em * .4, max(left, right) * .2)  # кнопка, вкладка, пункт меню
        best = max(count, key=count.get)
        if count[best] and list(count.values()).count(count[best]) == 1:    # один сосед мог совпасть случайно
            if best == "left" or count[best] > 1 or (even if best == "center" else right < left):
                return best
        return "center" if even else "left"

    def _spot(self, b: Block, box: tuple, look: Look, cores: list) -> Spot:
        em = look.size
        wide = round(em * 30)
        (l, wl), (r, wr) = self._free(look, box, -1, 0, wide, b.n), self._free(look, box, 1, 0, wide, b.n)
        t, _ = self._free(look, box, 0, -1, round(em * 2), b.n)
        d, _ = self._free(look, box, 0, 1, round(em * (3 if len(cores) > 1 else 2)), b.n)

        def room(n, why):                       # вплотную к краю кнопки и к соседней надписи не подходим
            return max(0.0, n - (min(em * .7, n * .45) if why == "edge" else em * .5 if why == "text" else 0))
        return Spot(room(l, wl), room(r, wr), t, d, self._align(b, cores, l, r, em, wl == wr))

    def _room(self, s: Spot, own: float) -> float:
        """Сколько места по ширине у надписи, которая сейчас занимает own."""
        return own + (s.right if s.align == "left" else s.left if s.align == "right" else 2 * min(s.left, s.right))

    def rooms(self, found: list[Block]) -> dict[int, int]:
        """Сколько знаков помещается на месте каждой однострочной надписи."""
        out = {}
        for b in found:
            if len(b.lines) == 1:
                k = b.looks[0]
                wide = 1.0 if self.target in _WIDE_FONTS else .52
                out[b.n] = max(3, int(self._room(self._spot(b, k.core, k, [k.core]), k.core[2] - k.core[0]) / (k.size * wide)))
        return out

    # ---------- фон
    def _blur(self, a, r: int):
        """Размытие квадратом, трижды: почти как по Гауссу."""
        np = self.np
        for _ in range(3):
            for axis in (0, 1):
                n = a.shape[axis]
                s = np.cumsum(np.concatenate([np.zeros_like(np.take(a, [0], axis)), a], axis), axis, dtype=np.float64)
                hi, lo = np.minimum(np.arange(n) + r + 1, n), np.maximum(np.arange(n) - r, 0)
                a = np.take(s, hi, axis) - np.take(s, lo, axis)
                a = a / ((hi - lo)[:, None, None] if axis == 0 else (hi - lo)[None, :, None])
        return a

    def _erase(self, line: ocr.Line, look: Look) -> tuple[int, int, int, int]:
        """Закрасить строку её фоном. Возвращает закрашенное место."""
        np = self.np
        grow = max(1, round(look.size * .12))
        x0, y0, x1, y1 = look.core
        x0, y0, x1, y1 = max(0, x0 - grow - 1), max(0, y0 - grow), min(self.w, x1 + grow + 1), min(self.h, y1 + grow)
        if look.flat:
            self.sheet.paste(look.paper + (255,), (x0, y0, x1, y1))
            return x0, y0, x1, y1
        m = max(4, round(look.size * .8))
        l, t, r, b = max(0, x0 - m), max(0, y0 - m), min(self.w, x1 + m), min(self.h, y1 + m)
        cut = self.px[t:b, l:r]
        far = np.abs(cut - np.array(look.paper, np.float32)).max(axis=2)
        near_ink = np.abs(cut - np.array(look.ink, np.float32)).max(axis=2)
        d = max(1, round(look.size * .11))
        spread = self._blur((near_ink < far * 1.15).astype(np.float64)[:, :, None], d)[:, :, 0] > .02   # у букв бывает тень и мягкий край
        clear = 1.0 - spread                                # соседние строки фоном тоже не считаются
        ink = np.zeros(cut.shape[:2], np.float64)
        ink[y0 - t:y1 - t, x0 - l:x1 - l] = spread[y0 - t:y1 - t, x0 - l:x1 - l]
        s = max(2, round(look.size * .45))
        full = self._blur(cut * clear[:, :, None], s) / np.maximum(self._blur(clear[:, :, None], s), 1e-3)
        alpha = np.minimum(1, self._blur(ink[:, :, None], 1)[:, :, 0] * 1.6)
        out = np.concatenate([np.clip(full, 0, 255), alpha[:, :, None] * 255], axis=2).round().astype(np.uint8)
        self.sheet.alpha_composite(Image.fromarray(out, "RGBA"), (l, t))
        return max(0, x0 - 3), max(0, y0 - 3), min(self.w, x1 + 3), min(self.h, y1 + 3)

    def again(self, said: dict[int, str]) -> None:
        """Нарисовать всё заново: номер куска -> перевод. Кусков, которых здесь нет, перевод не касается."""
        self.sheet = Image.new("RGBA", self.base.size, (0, 0, 0, 0))
        self.taken = [(b.n, k.core) for b in self.found for k in b.looks]
        self.places = {}
        for b in self.found:
            b.said = ""
            if said.get(b.n):
                self.put(b, said[b.n])
        self.rest()

    # ---------- буквы
    def put(self, b: Block, said: str) -> None:
        """Нарисовать перевод куска на месте оригинала."""
        said = b.said = self._printable(said)
        before = len(self.taken)
        places = [self._erase(line, look) for line, look in zip(b.lines, b.looks)]
        parts = [p.strip() for p in said.split(BREAK)] if len(b.lines) > 1 else [said]
        if len(parts) > len(b.lines):
            parts = [" ".join(parts)]
        i = 0
        for text, n in zip(parts, share([len(p) for p in parts], [len(x.text) for x in b.lines])):  # отдельные пункты: каждый на своём месте
            looks, lines = b.looks[i:i + n], b.lines[i:i + n]
            i += n
            if n == 1:
                self._label(b, lines[0], looks[0], text)
            else:
                self._prose(b, lines, looks, text)
        self.places[b.n] = places + [(l - 1, t - 1, r + 1, d + 1) for _, (l, t, r, d) in self.taken[before:]]

    def _printable(self, text: str) -> str:
        """Значки, которых нет в шрифте, превратились бы в пустые квадратики."""
        f = font(24, False, self.target)
        no = bytes(f.getmask("\uffff")), f.getmask("\uffff").size

        def ok(c):
            return c.isalnum() or c.isspace() or c < "\u0250" or (bytes(f.getmask(c)), f.getmask(c).size) != no
        out = "".join(c if ok(c) else "•" if i < 2 and not c.isalpha() and c < "\u3000" else "" for i, c in enumerate(text))
        return " ".join(out.split())

    def _ink(self, look: Look) -> tuple[int, int, int]:
        def bright(c):
            return .3 * c[0] + .59 * c[1] + .11 * c[2]
        if abs(bright(look.ink) - bright(look.paper)) < 45 and _near(look.ink, look.paper) < 70:
            return (20, 20, 24) if bright(look.paper) > 128 else (245, 245, 248)
        return look.ink

    def _line(self, text: str, f, x: float, base: float, color, squeeze: float = 1.0) -> tuple[int, int, int, int]:
        """Одна строка: x от левого края, base это линия, на которой стоят буквы. Возвращает занятое место."""
        l, t, r, b = f.getbbox(text, anchor="ls")
        w, h = max(1, r - l), max(1, b - t)
        if squeeze >= .995:
            ImageDraw.Draw(self.sheet).text((x, base), text, fill=color + (255,), font=f, anchor="ls")
            return round(x + l), round(base + t), round(x + r), round(base + b)
        im = Image.new("RGBA", (w + 4, h + 4), color + (0,))
        ImageDraw.Draw(im).text((2 - l, 2 - t), text, fill=color + (255,), font=f, anchor="ls")
        im = im.resize((max(1, round(im.width * squeeze)), im.height), Image.LANCZOS)
        at = round(x + l * squeeze - 2 * squeeze), round(base + t - 2)
        self.sheet.alpha_composite(im.crop((max(0, -at[0]), max(0, -at[1]), im.width, im.height)), (max(0, at[0]), max(0, at[1])))
        return at[0], at[1], at[0] + im.width, at[1] + im.height

    def _label(self, b: Block, line: ocr.Line, look: Look, text: str) -> None:
        """Надпись в одну строку. Не влезает: буквы чуть мельче, потом две строки или буквы уже."""
        core = look.core
        s = self._spot(b, core, look, [core])
        em, own = look.size, core[2] - core[0]
        room = max(own * .9, self._room(s, own))
        size, f = em, font(em, look.bold, self.target)
        need = f.getlength(text)
        if need > room:
            size = max(em * .8, em * room / need)
            f = font(size, look.bold, self.target)
            need = f.getlength(text)
            while need > room and size - .5 >= em * .8:      # размер шрифта целый: чуть-чуть могло не хватить
                size -= .5
                f = font(size, look.bold, self.target)
                need = f.getlength(text)
        rows, squeeze = [text], 1.0
        if need > room * 1.01:
            two = _wrap(text, f, room)
            if len(two) == 2 and (core[3] - core[1]) + s.top + s.bottom > size * 2.35:
                rows = two
            else:
                squeeze = max(.74, room / need)
                if need * squeeze > room * 1.01:
                    f = font(max(em * .62, size * room / (need * squeeze)), look.bold, self.target)
                    while len(text) > 2 and f.getlength(text) * squeeze > room * 1.02:   # совсем не помещается
                        text = text.rstrip("… ")[:-1].rstrip() + "…"
                    rows = [text]
        base = self._base(line, look)
        if len(rows) > 1:
            base += (self._cap(f) - self._cap(font(em, look.bold, self.target))) / 2 - (len(rows) - 1) * size * .58
        for i, row in enumerate(rows):
            w = f.getlength(row) * squeeze
            x = core[0] if s.align == "left" else core[2] - w if s.align == "right" else (core[0] + core[2] - w) / 2
            self.taken.append((b.n, self._line(row, f, x, base + i * size * 1.16, self._ink(look), squeeze)))

    def _cap(self, f) -> float:
        """Высота заглавной буквы."""
        t = f.getbbox("Н", anchor="ls")
        return t[3] - t[1]

    def _base(self, line: ocr.Line, look: Look) -> float:
        """Линия, на которой стоят буквы оригинала: хвостики у p, g и y опускаются ниже неё."""
        if _asian(line.text):
            return look.core[3] - look.size * .08
        box = overlay.font(100).getbbox(line.text or "Н", anchor="ls")
        return look.core[3] - box[3] * look.size / 100

    def _prose(self, b: Block, lines: list, looks: list, text: str) -> None:
        """Абзац: перевод раскладывается по строкам заново."""
        cores, look = [k.core for k in looks], looks[0]
        box = min(c[0] for c in cores), min(c[1] for c in cores), max(c[2] for c in cores), max(c[3] for c in cores)
        em = statistics.median(k.size for k in looks)
        s = self._spot(b, box, look, cores)
        steps = [(q[1] + q[3] - p[1] - p[3]) / 2 for p, q in zip(cores, cores[1:])]
        lead = statistics.median(steps) / em
        own = box[2] - box[0]
        width = min(self._room(s, own), own + em * (5 if s.align == "center" else 2.5))
        room = box[3] - box[1] + max(0.0, s.bottom - em * .5)
        size = em
        while True:
            f = font(size, look.bold, self.target)
            step = lead * size if size > em * .8 else min(lead, 1.3) * size
            rows = _wrap(text, f, width)
            tall = (len(rows) - 1) * step + self._cap(f) * 1.35
            if tall <= room or size <= em * .62:
                break
            size *= .95
        base = self._base(lines[0], look) - (em - size) * .1
        if s.align == "center" or len(rows) < len(lines) - 1:       # строк стало меньше или больше: держимся середины
            base += max(-s.top, ((len(lines) - 1) * lead * em - (len(rows) - 1) * step) / 2)
        for i, row in enumerate(rows):
            w = f.getlength(row)
            x = box[0] if s.align == "left" else box[2] - w if s.align == "right" else (box[0] + box[2] - w) / 2
            self.taken.append((b.n, self._line(row, f, x, base + i * step, self._ink(look))))

    def result(self) -> Image.Image:
        """Снимок с переводом: для чата и истории."""
        out = self.base.convert("RGBA")
        out.alpha_composite(self.sheet)
        return out.convert("RGB")


# --------------------------------------------------------------------------
# Весь снимок целиком
# --------------------------------------------------------------------------

def unread(lines: list[ocr.Line]) -> list[ocr.Line]:
    """Строки, которые нашлись, но не прочитались: корейский, арабский, тайский. Одинокие значки не в счёт."""
    odd = [x for x in lines if not x.text]
    long = [x for x in odd if x.w > x.h * 3]
    return odd[:30] if len(long) >= 3 or sum(x.w for x in long) > .12 * sum(x.w for x in lines) else []


def strips(img: Image.Image, found: list[Block]) -> Image.Image:
    """Непрочитанные строки столбиком, слева от каждой её номер: их прочитает сама модель."""
    f, rows = overlay.font(22, True), []
    for b in found:
        x0, y0, x1, y1 = b.lines[0].box
        cut = img.crop((max(0, x0 - 3), max(0, y0 - 2), min(img.width, x1 + 3), min(img.height, y1 + 2)))
        k = min(46 / cut.height, 1050 / cut.width)
        rows.append((b.n, cut.resize((max(1, round(cut.width * k)), max(1, round(cut.height * k))), Image.LANCZOS)))
    page = Image.new("RGB", (90 + max(c.width for _, c in rows) + 14, 14 + sum(c.height + 12 for _, c in rows)), (24, 24, 28))
    d, y = ImageDraw.Draw(page), 14
    for n, cut in rows:
        d.text((14, y + cut.height / 2), f"[{n}]", fill=(255, 255, 255), font=f, anchor="lm")
        page.paste(cut, (90, y))
        y += cut.height + 12
    return page


@dataclass
class Result:
    painter: Painter
    pairs: list[tuple[str, str, int]] = field(default_factory=list)  # что было, как перевелось и номер куска, сверху вниз
    lost: int = 0                                                # сколько надписей модель пропустила
    error: Exception | None = None                               # если часть запросов не удалась
    words: list[tuple] = field(default_factory=list)             # что модель просит записать в словарик
    same: list[str] = field(default_factory=list)                # надписи, которые переводить не надо: имена, коды, уже нужный язык


def translate(img: Image.Image, lines: list[ocr.Line], ask, target: str = "ru", title: str = "", wishes=(), on_change=lambda painter: None,
              stop=lambda: False, words=(), before: dict | None = None) -> Result:
    """Перевести снимок. ask(раздел инструкции, вопрос, картинка или None, on_delta) спрашивает модель. on_change(painter): на
    листе появился ещё кусочек перевода. words: что действует из словарика (glossary.Word). before: что уже переводили на этом
    месте, {текст: перевод}: о таких надписях модель не спрашиваем."""
    found = blocks(img, lines)
    odd = unread(lines)
    if odd:
        import numpy as np
        px = np.asarray(img.convert("RGB"), np.float32)
        odd = [Block([x], [look_of(px, x)], len(found) + i) for i, x in enumerate(odd, 1)]
    painter = Painter(img, found + odd, target)
    want = [b for b in found if wanted(b.text, target)]
    out, lock = Result(painter), threading.Lock()
    said: dict[int, str] = {}
    for b in want:                                               # слово из словарика стоит само по себе: спрашивать нечего
        ready = known(b.text, words) or (before or {}).get(b.text)
        if ready:
            said[b.n] = ready
            if not keeps(ready, b.text):
                painter.put(b, ready)
    if said:
        on_change(painter)
    by = {b.n: b for b in want + odd}
    rooms = painter.rooms(want)
    extra = "\n\nПожелания к переводу:\n" + "\n".join("- " + w for w in wishes) if wishes else ""

    def one(job, before=()) -> Exception | None:
        """before: номера, которые переводятся второй раз."""
        kind, group, more = job
        answers = Answers()

        def take(piece: str, final: bool = False) -> None:
            for n, text in answers.feed(piece, final):
                b = by.get(n)
                with lock:
                    if b is None or n in said and n not in before or stop():
                        continue
                    if n in before:
                        if not keeps(text, b.text):
                            said[n] = text
                        continue
                    said[n] = text
                    if not keeps(text, b.text):
                        painter.put(b, text)
                        on_change(painter)
        try:
            if kind == "screen":
                ask(kind, question(group, title, rooms) + extra + more, None, take)
            else:
                ask(kind, "Номера строк: " + ", ".join(f"[{b.n}]" for b in group) + extra, strips(painter.base, group), take)
            take("", True)
        except core.ApiError as e:
            return e
        finally:
            with lock:
                out.words += [w for w in dict.fromkeys(answers.words) if w not in out.words]
        return None
    rest = [b for b in want if b.n not in said]
    jobs = [("screen", g, "") for g in (parts(rest) if rest else [])] + ([("unread", odd, "")] if odd else [])
    if jobs:
        with ThreadPoolExecutor(len(jobs)) as pool:
            failed = [e for e in pool.map(one, jobs) if e]
        if len(failed) == len(jobs):
            raise failed[0]
        out.error = failed[0] if failed else None
    wrong = [(b, glossary.broken(b.text.replace(BREAK, " "), said[b.n], words)) for b in rest if words and not keeps(said.get(b.n, "="), b.text)]
    wrong = [(b, w) for b, w in wrong if w][:40]
    if wrong and not stop():                                     # модель забыла о словарике: эти надписи просим ещё раз
        rules = {w.source: w for _, ws in wrong for w in ws}
        log.info("translation: the dictionary was not kept in %d of %d labels: %s", len(wrong), len(rest), ", ".join(rules)[:200])
        again = [b for b, _ in wrong]
        if one(("screen", again, f"\n\n{AGAIN}\n{glossary.rules(list(rules.values()))}"), {b.n for b in again}) is None:
            painter.again({b.n: said[b.n] for b in painter.found if not keeps(said.get(b.n, "="), b.text)})
            on_change(painter)
    painter.rest()
    out.lost = sum(b.n not in said for b in want)
    out.pairs = [(b.text, b.said, b.n) for b in sorted(want + odd, key=lambda b: (b.box[1], b.box[0])) if b.said]
    out.same = [b.text for b in want if b.n in said and not b.said]
    return out
