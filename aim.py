"""Точность пометок: как модель видит снимок и попала ли она туда, куда показывает.

Модель отвечает координатами той картинки, которую видит сама, а это не всегда то, что ей отправили. Часть серверов
молча сжимает снимок ещё раз (GPT-4o, 4.1 и 5.1: до 768 точек по короткой стороне), и все пометки уезжают тем сильнее,
чем правее и ниже место: на экране 2560x1600 до 176 точек. Другие модели отвечают в долях от 0 до 1000.

Поэтому здесь две вещи:
1. Глазомер. Каждой модели один раз показываем лист с мишенями, место которых знаем, и по ответу понимаем правило. Дальше
   снимок сразу уходит того размера, который сервер не сжимает, а координаты, если нужно, пересчитываются.
2. Второй взгляд. Мелкие места (значок, пункт меню) модель смотрит ещё раз, крупно, и пометка встаёт по ним.

Запросы делает tutor.py, здесь только расчёты и просьбы.
"""
from __future__ import annotations

import logging
import math
import random
import re
import statistics
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, replace

from PIL import Image, ImageDraw

import core
import overlay

log = logging.getLogger("tutor")

SHEET = (1356, 848)          # лист с мишенями: форма экрана 16:10, на ней лишнее сжатие видно лучше всего
SHEET2 = (1080, 1060)        # второй лист другой формы: проверяет, что правило угадано верно
LETTERS = "ABCDEFGHK"
KEEP_DAYS = 45               # провайдер мог поменять модель под тем же названием: потом проверяем снова
CLOSE = 0.012                # на столько масштаб может отличаться от правила
VAGUE = 40                   # ошибка больше этой, а правила не видно: показывает наугад

LOOKS = ("auto", "always", "off")  # второй взгляд: на мелкие места, на все, никогда
FENCE = re.compile(r"(```[ \t]*overlay\b)([^\n]*)\n(.*?)(```)", re.S | re.I)
_NUM = r"[\"']?\s*(-?\d+(?:\.\d+)?)"


# --------------------------------------------------------------------------
# Глазомер: по какому правилу модель называет места
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Aim:
    """rule: exact: в точках снимка, как и просили; short768: сервер сжал до 768 по короткой стороне; area: сжал до limit
    точек всего; thousand и unit: доли от 0 до 1000 и от 0 до 1; linear: просто другой масштаб; loose: наугад.
    error: обычная ошибка после поправки, в точках снимка."""
    rule: str = "exact"
    limit: float = 0.0
    kx: float = 1.0
    ky: float = 1.0
    error: float = 0.0
    at: float = 0.0

    def factor(self, w: int, h: int) -> tuple[float, float]:
        """На что умножить сказанное, чтобы получить точки снимка w на h."""
        if self.rule == "short768":
            k = 1 / squeeze768(w, h)
            return k, k
        if self.rule == "area":
            k = max(1.0, math.sqrt(w * h / self.limit)) if self.limit else 1.0
            return k, k
        return {"thousand": (w / 1000, h / 1000), "unit": (float(w), float(h)), "linear": (self.kx, self.ky)}.get(self.rule, (1.0, 1.0))

    def bounds(self, side: int, pixels: int) -> tuple[int, int, int]:
        """Какой снимок отправлять, чтобы сервер его уже не трогал: (длинная сторона, всего точек, короткая сторона или 0)."""
        if self.rule == "short768":
            return min(side, 2048), pixels, 768
        if self.rule == "area" and self.limit:
            return side, min(pixels, int(self.limit * .995)), 0
        return side, pixels, 0

    @property
    def said(self) -> str:
        """Одной фразой для проверки связи."""
        n = max(1, round(self.error))
        if self.rule == "loose":
            return f"Место на снимке показывает приблизительно (ошибка около {n} точек), поэтому пометки я буду сверять вторым взглядом."
        if self.rule in ("short768", "area"):
            return "Её сервер сжимает снимки, от этого пометки уезжали. Теперь снимок уходит сразу нужного размера, и они встанут на место."
        if self.rule != "exact":
            return "Она называет места по-своему, поэтому координаты пометок я пересчитываю."
        return f"Место на снимке показывает точно (ошибка около {n} {'точки' if n == 1 else 'точек'})."


def squeeze768(w: int, h: int) -> float:
    """Во сколько раз сожмёт снимок сервер, который подгоняет его под 2048 и под 768 точек по короткой стороне."""
    k = min(1.0, 2048 / max(w, h))
    return k * min(1.0, 768 / (min(w, h) * k))


def model_key(cfg: dict) -> str:
    return f"{str(cfg.get('base_url') or '').strip().rstrip('/')} {str(cfg.get('model') or '').strip()}"


def load(saved, cfg: dict, now: float | None = None) -> Aim | None:
    """Что мы уже знаем об этой модели. None: ещё не проверяли или проверяли давно."""
    d = saved.get(model_key(cfg)) if isinstance(saved, dict) else None
    try:
        a = Aim(**{k: d[k] for k in ("rule", "limit", "kx", "ky", "error", "at")})
        return a if (now or time.time()) - a.at < KEEP_DAYS * 86400 and a.kx > 0 and a.ky > 0 else None
    except (TypeError, KeyError, ValueError):
        return None


def remember(saved, cfg: dict, aim: Aim) -> dict:
    """Записи о моделях вместе с новой. Самые старые уходят."""
    out = {k: v for k, v in (saved.items() if isinstance(saved, dict) else ()) if isinstance(v, dict)}
    out[model_key(cfg)] = asdict(aim)
    return dict(sorted(out.items(), key=lambda kv: -float(kv[1].get("at") or 0))[:40])


def sheet(rnd: random.Random | None = None, size: tuple[int, int] = SHEET) -> tuple[Image.Image, dict[str, tuple[float, float]]]:
    """Лист с мишенями и их настоящие места. Каждый раз новый, чтобы угадать было нельзя."""
    rnd = rnd or random.Random()
    w, h = size
    im = Image.new("RGB", (w, h), (243, 244, 247))
    d = ImageDraw.Draw(im)
    for _ in range(26):                 # фон не совсем пустой, как и настоящее окно
        x, y = rnd.randrange(w - 160), rnd.randrange(h - 60)
        d.rectangle((x, y, x + rnd.randrange(50, 160), y + rnd.randrange(16, 60)), outline=(222, 225, 232))
    where, letters = {}, list(LETTERS)
    rnd.shuffle(letters)
    for i, letter in enumerate(letters):
        cw, ch = w / 3, h / 3
        x = round(cw * (i % 3) + rnd.uniform(46, cw - 60))
        y = round(ch * (i // 3) + rnd.uniform(40, ch - 40))
        d.rectangle((x - 16, y - 16, x + 44, y + 16), fill=(243, 244, 247))
        d.ellipse((x - 11, y - 11, x + 11, y + 11), outline=(20, 24, 34), width=2)
        d.line((x - 7, y, x + 7, y), fill=(214, 40, 70), width=2)
        d.line((x, y - 7, x, y + 7), fill=(214, 40, 70), width=2)
        d.text((x + 18, y - 11), letter, fill=(20, 24, 34), font=overlay.font(20, True))
        where[letter] = (float(x), float(y))
    return im, where


SHEET_RULES = ("Ты ставишь пометки на снимках экрана. Пометки это SVG-элементы, их координаты пиши в пикселях присланной картинки, "
               "считая от левого верхнего угла. Размер картинки указан в сообщении в квадратных скобках.")
SHEET_ASK = ("На картинке девять мишеней: кружок с красным крестиком, справа от каждого своя буква. Обведи каждую мишень точно по центру "
             "крестика. Ответь только девятью строками, без пояснений, вида:\n<circle id=\"A\" cx=\"…\" cy=\"…\" r=\"14\"/>")


def read_sheet(text: str) -> dict[str, tuple[float, float]]:
    """Что ответила модель: буква -> место."""
    out = {}
    for tag in re.findall(r"<circle\b[^>]*>", text or "", re.I):
        name = re.search(r"\bid\s*=\s*[\"']?\s*([A-K])\b", tag, re.I)
        x, y = (re.search(r"\b" + a + r"\s*=\s*" + _NUM, tag, re.I) for a in ("cx", "cy"))
        if name and x and y:
            out[name[1].upper()] = float(x[1]), float(y[1])
    if not out:                         # ответила своими словами: «A: 120, 340»
        for name, x, y in re.findall(r"(?m)^\W*([A-K])\W+(-?\d+(?:\.\d+)?)[\s,;x×]+(-?\d+(?:\.\d+)?)", text or ""):
            out[name] = float(x), float(y)
    return out


def _slope(true: list[float], said: list[float]) -> float:
    """Во сколько раз сказанное больше настоящего. Пара промахов из девяти ответа не портит."""
    steep = [(said[j] - said[i]) / (true[j] - true[i]) for i in range(len(true)) for j in range(i) if abs(true[j] - true[i]) > 80]
    return statistics.median(steep) if steep else 1.0


def _miss(where: dict, said: dict, kx: float, ky: float) -> float:
    """Обычная ошибка, если умножить сказанное на kx и ky."""
    return statistics.median(math.hypot(said[n][0] * kx - where[n][0], said[n][1] * ky - where[n][1]) for n in where if n in said)


def judge(where: dict, said: dict, size: tuple[int, int] = SHEET, now: float | None = None) -> Aim | None:
    """По мишеням понять правило. None: ответ непонятный, судить не о чем."""
    names = [n for n in where if n in said]
    if len(names) < 6:
        return None
    w, h = size
    at = time.time() if now is None else now

    def miss(kx, ky):
        return _miss(where, said, kx, ky)
    ax = _slope([where[n][0] for n in names], [said[n][0] for n in names])
    ay = _slope([where[n][1] for n in names], [said[n][1] for n in names])
    plain = miss(1, 1)
    if abs(ax - 1) < CLOSE and abs(ay - 1) < CLOSE:
        return Aim(error=round(plain, 1), at=at)
    found = []
    if ax > 0 and ay > 0:
        s, tight = (ax + ay) / 2, squeeze768(w, h)
        if abs(ax - ay) < .025 * s and s < 1:
            found.append(Aim("short768") if abs(s - tight) < CLOSE else Aim("area", limit=round(w * h * s * s)))
        if abs(ax * w - 1000) < 45 and abs(ay * h - 1000) < 45:
            found.append(Aim("thousand"))
        if abs(ax * w - 1) < .045 and abs(ay * h - 1) < .045:
            found.append(Aim("unit"))
        found.append(Aim("linear", kx=round(1 / ax, 4), ky=round(1 / ay, 4)))
    for a in found:
        error = miss(*a.factor(w, h))
        if error <= max(6.0, plain * .45):      # правило должно заметно улучшать дело, иначе это не правило
            return Aim(a.rule, a.limit, a.kx, a.ky, round(error, 1), at)
    return Aim("loose" if plain > VAGUE else "exact", error=round(plain, 1), at=at)


def confirm(first: Aim, where: dict, said: dict, size: tuple[int, int] = SHEET2) -> Aim | None:
    """Второй лист, другой формы: правило, которое на нём не сошлось, было случайностью, и по нему ничего не пересчитываем."""
    if sum(n in said for n in where) < 6:
        return None
    plain, error = _miss(where, said, 1, 1), _miss(where, said, *first.factor(*size))
    if error <= max(8.0, plain * .5):
        return replace(first, error=max(first.error, round(error, 1)))
    second = judge(where, said, size, first.at)
    return second if second and second.rule == "exact" else Aim("loose", error=round(max(plain, VAGUE), 1), at=first.at)


# --------------------------------------------------------------------------
# Пересчёт пометок
# --------------------------------------------------------------------------

_PATH = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|(-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
_PAIRS = {"M": 2, "L": 2, "T": 2, "S": 4, "Q": 4, "C": 6, "H": 1, "V": 1, "A": 7, "Z": 0}


def _n(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _tree(body: str) -> ET.Element | None:
    src = re.sub(r"<\?xml[^>]*>|<!DOCTYPE[^>]*>", "", core._svg_inner(body or ""), flags=re.I)
    src = re.sub(r"&(?!#?\w+;)", "&amp;", src).replace("&nbsp;", "&#160;")
    try:
        return ET.fromstring(f"<svg>{src}</svg>")
    except ET.ParseError:
        return None


def _source(root: ET.Element) -> str:
    return "\n".join(ET.tostring(el, encoding="unicode").strip() for el in root) + "\n"


def _path(d: str, kx: float, ky: float, dx: float = 0.0, dy: float = 0.0) -> str:
    """Путь SVG в другом масштабе и со сдвигом. Сдвиг нужен только большим буквам: маленькие считают от прошлой точки."""
    out, cmd, k = [], "M", 0
    first = True
    for letter, num in _PATH.findall(d or ""):
        if letter:
            cmd, k = letter, 0
            out.append(letter)
            continue
        up, v = cmd.upper(), float(num)
        i, big = k % max(1, _PAIRS[up]), cmd.isupper() or (first and cmd == "m")
        if up == "A" and i in (2, 3, 4):        # поворот и два флажка, это не места
            out.append(num)
        elif up == "A" and i < 2:
            out.append(_n(v * (kx, ky)[i]))
        else:
            x = up == "H" or (up != "V" and (i == 5 if up == "A" else i % 2 == 0))
            out.append(_n(v * (kx if x else ky) + ((dx if x else dy) if big else 0)))
        k += 1
        if up == "M" and k == 2:                # дальше у M идут обычные линии
            cmd, k, first = ("L" if cmd == "M" else "l"), 0, False
    return " ".join(out)


def _reshape(el: ET.Element, kx: float, ky: float, dx: float, dy: float) -> None:
    """Место и размер одного элемента и всего, что внутри: умножить и сдвинуть."""
    even = math.sqrt(kx * ky)
    for name, k, b in (("cx", kx, dx), ("cy", ky, dy), ("x", kx, dx), ("y", ky, dy), ("x1", kx, dx), ("y1", ky, dy), ("x2", kx, dx), ("y2", ky, dy),
                       ("width", kx, 0), ("height", ky, 0), ("rx", kx, 0), ("ry", ky, 0), ("r", even, 0), ("font-size", even, 0)):
        if name in el.attrib:
            m = re.match(r"\s*(-?\d*\.?\d+)\s*(px)?\s*$", el.attrib[name])
            if m:
                el.set(name, _n(float(m[1]) * k + b))
    if el.attrib.get("points"):
        v = [float(n) for n in re.findall(r"-?\d*\.?\d+(?:e-?\d+)?", el.attrib["points"])]
        el.set("points", " ".join(f"{_n(x * kx + dx)},{_n(y * ky + dy)}" for x, y in zip(v[::2], v[1::2])))
    if el.attrib.get("d"):
        el.set("d", _path(el.attrib["d"], kx, ky, dx, dy))
    for child in el:
        _reshape(child, kx, ky, dx, dy)


def rescale(body: str, kx: float, ky: float) -> str:
    """Все пометки в другом масштабе. Подписи при этом не сплющиваются."""
    if abs(kx - 1) < .001 and abs(ky - 1) < .001:
        return body
    root = _tree(body)
    if root is None or any("transform" in el.attrib for el in root.iter()):  # со своими поворотами надёжнее целиком
        return f'<g transform="scale({_n(kx) if kx >= .1 else kx:} {_n(ky) if ky >= .1 else ky:})">\n{core._svg_inner(body)}\n</g>\n'
    for el in root:
        _reshape(el, kx, ky, 0, 0)
    return _source(root)


def rescale_actions(todo, kx: float, ky: float):
    """Действия мышкой (mouse.py) в точках снимка: {"click": [x, y]}, {"drag": [[x, y], …]}, {"scroll": [x, y, шаги]}."""
    if (kx, ky) == (1.0, 1.0) or not isinstance(todo, list):
        return todo

    def fix(v):
        if isinstance(v, list) and v and all(isinstance(p, list) for p in v):
            return [fix(p) for p in v]
        if isinstance(v, list) and len(v) >= 2 and all(isinstance(q, (int, float)) for q in v[:2]):
            return [round(v[0] * kx, 1), round(v[1] * ky, 1), *v[2:]]
        return v
    return [{name: fix(v) for name, v in step.items()} if isinstance(step, dict) else step for step in todo]


def _which(params: str, images: list):
    """Картинка, к которой относится блок overlay: как в core.overlay_html."""
    bare = re.sub(r"(?:crop|zoom)\s*=[^`]*", "", params, flags=re.I)
    m = re.search(r"\b(\d+)\b", bare)
    i = int(m[1]) if m else 1
    return images[i - 1] if 1 <= i <= len(images) else images[0] if images else None


def _crop(params: str, change) -> str:
    """Поменять участок crop=x,y,ширина,высота."""
    m = re.search(r"((?:crop|zoom)\s*=\s*\(?\s*)(-?[\d.]+)\s*[,; ]\s*(-?[\d.]+)\s*[,; ]\s*([\d.]+)\s*[,; ]\s*([\d.]+)", params, re.I)
    if not m:
        return params
    box = change(*(float(m[i]) for i in range(2, 6)))
    return params[:m.start()] + m[1] + ",".join(_n(max(0, v)) for v in box) + params[m.end():]


def put(text: str, marks: list | None) -> str:
    """Ответ с поправленными пометками. marks: по порядку для каждого блока его новые параметры и рисунок."""
    left = iter(marks or ())

    def swap(m):
        new = next(left, None)
        return f"{m[1]}{new[0]}\n{new[1]}{m[4]}" if new else m[0]
    return FENCE.sub(swap, text) if marks else text


def _beyond(body: str, top: float) -> bool:
    """Есть ли в рисунке места дальше top."""
    ops = overlay.build_ops(core._svg_inner(body), overlay.IDENTITY)
    return any(max(p) > top for op in ops for sub, _ in op.subpaths for p in sub)


def correct(text: str, images: list, aim: Aim | None) -> str:
    """Ответ модели, где места пометок пересчитаны в точки снимка."""
    if aim is None or aim.rule in ("exact", "loose") or not images:
        return text

    def fix(m):
        rec = _which(m[2], images)
        if aim.rule in ("thousand", "unit") and _beyond(m[3], 1030 if aim.rule == "thousand" else 1.5):
            return m[0]                         # долей больше целого не бывает: в этот раз модель ответила в точках
        kx, ky = aim.factor(rec.w, rec.h)
        params = _crop(m[2], lambda x, y, w, h: (x * kx, y * ky, w * kx, h * ky))
        return f"{m[1]}{params}\n{rescale(m[3], kx, ky)}{m[4]}"
    return FENCE.sub(fix, text)


# --------------------------------------------------------------------------
# Второй взгляд
# --------------------------------------------------------------------------

SMALL = 44                   # предмет мельче этого (в точках снимка) стоит посмотреть крупнее
MOST = 6                     # столько мест за один раз
GRID = {1: (1, 900, 640), 2: (2, 600, 460), 4: (2, 600, 400), 6: (3, 400, 310)}  # мест на листе: столбцов и размер кусочка


@dataclass
class Spot:
    """Одно место: что там должно быть и где его пометила модель (x1, y1, x2, y2 в точках снимка)."""
    n: int                   # номер кусочка на листе
    what: str
    box: tuple[float, float, float, float]
    group: int               # какая это группа в SVG
    shape: int | None        # какой элемент группы обводит предмет (None: стрелка)


def _hollow(el: ET.Element, outer: str = "") -> bool:
    """Обводка, а не заливка. outer: заливка группы, если у самого элемента её нет."""
    st = {k.strip(): v.strip() for k, _, v in (p.partition(":") for p in el.attrib.get("style", "").split(";")) if v}
    fill = (st.get("fill") or el.attrib.get("fill") or outer or "black").lower()
    clear = min(overlay._num(st.get(k) or el.attrib.get(k), 1.0) for k in ("fill-opacity", "opacity"))
    return fill in ("none", "transparent") or clear < .5


def _groups(root: ET.Element) -> list[tuple[ET.Element, str]]:
    """Все группы по порядку и заливка, которая им досталась. То, что внутри своего поворота или сдвига, пропускаем."""
    out = []

    def walk(el, fill):
        for g in el:
            if g.tag == "g" and "transform" not in g.attrib:
                own = g.attrib.get("fill") or fill
                out.append((g, own))
                walk(g, own)
    walk(root, "")
    return out


def _box(el: ET.Element) -> tuple[float, float, float, float] | None:
    ops = overlay.build_ops(ET.tostring(el, encoding="unicode"), overlay.IDENTITY)
    xs = [p[0] for op in ops for pts, _ in op.subpaths for p in pts]
    ys = [p[1] for op in ops for pts, _ in op.subpaths for p in pts]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _step(text: str, n: int) -> str:
    """Что сказано в самом ответе про пункт n: «2. Нажми кнопку «Обводка»»."""
    m = re.search(rf"(?m)^\s*(?:\*\*)?{n}[.)]\s*(.+)$", FENCE.sub("", text or ""))
    return re.sub(r"[*_`#]", "", m[1]).strip()[:200] if m else ""


def spots(body: str, text: str = "") -> list[Spot]:
    """Места, которые пометила модель и о которых известно, что там. Если модель ничего не описала, помогут пункты самого
    ответа (text). Описала только часть: остальное пустые места, искать там нечего."""
    root = _tree(body)
    out = []
    if described(body):
        text = ""
    for i, (g, fill) in enumerate(_groups(root) if root is not None else ()):
        num = re.match(r"\s*(\d{1,2})\b", g.attrib.get("data-n", ""))
        what = " ".join((g.attrib.get("data-what") or (_step(text, int(num[1])) if num else "")).split())[:200]
        if not what:
            continue
        shape = box = None
        for j, el in enumerate(g):
            if el.tag in ("circle", "ellipse", "rect") and "transform" not in el.attrib and _hollow(el, fill):
                shape, box = j, _box(el)
                break
        if box is None:                          # обводки нет: стрелка показывает остриём, это маленькая залитая фигурка
            for el in g:
                b = _box(el) if el.tag in ("path", "polygon") and not _hollow(el, fill) else None
                if b and max(b[2] - b[0], b[3] - b[1]) <= 40:
                    box = b
                    break
        if box and box[2] - box[0] > 1 and box[3] - box[1] > 1:
            out.append(Spot(len(out) + 1, what, box, i, shape))
    return out


def described(body: str) -> bool:
    """Описала ли модель пометки сама: тогда второй взгляд можно начать, не дожидаясь конца ответа."""
    root = _tree(body)
    return root is not None and any(g.attrib.get("data-what", "").strip() for g, _ in _groups(root))


def worth(found: list[Spot], aim: Aim | None, mode: str) -> list[Spot]:
    """Что смотреть вторым взглядом. auto: мелкое, а если модель показывает неточно, то всё."""
    if mode == "off":
        return []
    if mode == "auto" and aim is not None and aim.rule != "loose" and aim.error <= 5:
        found = [s for s in found if min(s.box[2] - s.box[0], s.box[3] - s.box[1]) < SMALL * 1.6]
    return found[:MOST]


@dataclass
class Cell:
    """Кусочек снимка на листе: откуда вырезан (точки большого снимка), во сколько раз увеличен и где лежит."""
    n: int
    left: float
    top: float
    zoom: float
    x: int
    y: int
    w: int
    h: int


def montage(img: Image.Image, seen: tuple[int, int], todo: list[Spot], error: float = 0, wide: float = 1.0) -> tuple[Image.Image, list[Cell]]:
    """Лист с увеличенными кусочками вокруг каждого места. img: снимок в настоящем размере, seen: размер, который видела
    модель, wide: во сколько раз взять шире обычного."""
    k = img.width / seen[0]
    cols, cell_w, cell_h = next(v for n, v in GRID.items() if len(todo) <= n)
    cells, pieces = [], []
    for s in todo:
        cx, cy = (s.box[0] + s.box[2]) / 2 * k, (s.box[1] + s.box[3]) / 2 * k
        half = [max((b - a) * .9, 100, min(260, error * 3)) * k * wide for a, b in ((s.box[0], s.box[2]), (s.box[1], s.box[3]))]
        half[1] = max(half[1] * .75, (s.box[3] - s.box[1]) * .9 * k)
        w, h = min(img.width, round(half[0] * 2)), min(img.height, round(half[1] * 2))
        l, t = round(min(max(0, cx - w / 2), img.width - w)), round(min(max(0, cy - h / 2), img.height - h))
        zoom = min(cell_w / w, cell_h / h, 4.0)
        piece = img.crop((l, t, l + w, t + h)).resize((max(1, round(w * zoom)), max(1, round(h * zoom))), Image.LANCZOS)
        cells.append(Cell(s.n, l, t, piece.width / w, 0, 0, piece.width, piece.height))
        pieces.append(piece)
    head, gap = 30, 14
    y, width = gap, 0
    for row in range(0, len(cells), cols):
        x, tall = gap, 0
        for c in cells[row:row + cols]:
            c.x, c.y = x, y + head
            x, tall = x + c.w + gap, max(tall, c.h)
        y, width = y + head + tall + gap, max(width, x)
    page = Image.new("RGB", (width, y), (24, 24, 28))
    d = ImageDraw.Draw(page)
    for c, piece in zip(cells, pieces):
        page.paste(piece, (c.x, c.y))
        d.text((c.x + 4, c.y - head + 3), str(c.n), fill=(255, 255, 255), font=overlay.font(20, True))
    return page, cells


LOOK_RULES = ("Ты точно находишь предметы на снимках экрана и отвечаешь SVG-элементами. Их координаты пиши в пикселях присланной картинки, "
              "считая от левого верхнего угла. Размер картинки указан в сообщении в квадратных скобках.")


def look_ask(todo: list[Spot]) -> str:
    return ("На картинке увеличенные кусочки одного снимка экрана, над каждым его номер. Найди на каждом то, что описано:\n"
            + "\n".join(f"{s.n}: {s.what}" for s in todo)
            + "\n\nОтветь только строками, без пояснений, вида:\n<rect id=\"1\" x=\"…\" y=\"…\" width=\"…\" height=\"…\"/>\nЭто точные границы самого предмета "
              "(кнопки, значка, надписи, точки), без запаса. Если на кусочке этого нет, вместо строки напиши: 1: нет")


def read_look(text: str, cells: list[Cell], factor: tuple[float, float], k: float) -> dict[int, tuple | None]:
    """Ответ второго взгляда: номер -> границы предмета в точках снимка или None, если его там нет. factor: на что умножить
    сказанное, чтобы получить точки листа. Чего в ответе нет или что вышло за свой кусочек, в список не попадает."""
    said: dict[int, tuple] = {}
    for tag in re.findall(r"<rect\b[^>]*>", text or "", re.I):
        v = [re.search(r"(?<![\w-])" + a + r"\s*=\s*" + _NUM, tag, re.I) for a in ("id", "x", "y", "width", "height")]
        if all(v):
            n, x, y, w, h = (float(m[1]) for m in v)
            said.setdefault(int(n), (x, y, x + w, y + h))
    for n, rest in re.findall(r"(?m)^\W*(\d{1,2})\s*[:.)–-]\s*(.*)$", re.sub(r"<[^>]*>", "", text or "")):
        v = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", rest)]
        if len(v) >= 4:
            said.setdefault(int(n), tuple(v[:4]))
        elif re.search(r"\bнет\b|\bno\b|\bnone\b", rest, re.I):
            said.setdefault(int(n), ())
    out: dict[int, tuple | None] = {}
    for c in cells:
        v = said.get(c.n)
        if v is None:
            continue
        if not v:
            out[c.n] = None
            continue
        x1, x2 = sorted((v[0] * factor[0], v[2] * factor[0]))
        y1, y2 = sorted((v[1] * factor[1], v[3] * factor[1]))
        if not (c.x - 8 <= x1 and x2 <= c.x + c.w + 8 and c.y - 8 <= y1 and y2 <= c.y + c.h + 8) or x2 - x1 < 3 or y2 - y1 < 3:
            continue
        box = ((x1 - c.x) / c.zoom + c.left, (y1 - c.y) / c.zoom + c.top, (x2 - c.x) / c.zoom + c.left, (y2 - c.y) / c.zoom + c.top)
        out[c.n] = tuple(q / k for q in box)
    return out


def settle(body: str, found: list[Spot], seen: dict[int, tuple | None]) -> tuple[str, list[float]]:
    """Поставить пометки по тому, что увидел второй взгляд. Возвращает (новый SVG, на сколько точек сдвинулась каждая)."""
    root = _tree(body)
    groups = [g for g, _ in _groups(root)] if root is not None else []
    moved = []
    for s in found:
        box = seen.get(s.n)
        if box is None or s.group >= len(groups):
            continue
        g = groups[s.group]
        cx, cy, nx, ny = (s.box[0] + s.box[2]) / 2, (s.box[1] + s.box[3]) / 2, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        w, h, ow, oh = box[2] - box[0], box[3] - box[1], s.box[2] - s.box[0], s.box[3] - s.box[1]
        inside = s.shape is not None and box[0] >= s.box[0] and box[1] >= s.box[1] and box[2] <= s.box[2] and box[3] <= s.box[3]
        if math.hypot(nx - cx, ny - cy) < 3 or (inside and math.hypot(nx - cx, ny - cy) < min(ow, oh) * .2):
            continue                             # и так на месте: дёргать пометку незачем
        for el in g:
            _reshape(el, 1, 1, nx - cx, ny - cy)
        if s.shape is not None:                  # обводка по размеру найденного, с запасом
            el = g[s.shape]
            pad = max(5.0, min(w, h) * .22)
            if el.tag == "rect":
                rw, rh = max(w + 2 * pad, min(ow, w * 2.2)), max(h + 2 * pad, min(oh, h * 2.2))
                for name, v in (("x", nx - rw / 2), ("y", ny - rh / 2), ("width", rw), ("height", rh)):
                    el.set(name, _n(v))
            elif el.tag == "circle":
                need = math.hypot(w, h) / 2 + pad * .6
                el.set("r", _n(need if ow / 2 < need else min(ow / 2, need * 1.8)))
            else:
                el.set("rx", _n(max(w * .71 + pad * .6, min(ow / 2, w * 1.3))))
                el.set("ry", _n(max(h * .71 + pad * .6, min(oh / 2, h * 1.3))))
        moved.append(round(math.hypot(nx - cx, ny - cy), 1))
    return (_source(root) if moved else body), moved


def _hold(params: str, body: str, rec) -> str:
    """Если пометка после поправки вышла за показанный участок (crop), участок растягивается до неё."""
    ops = overlay.build_ops(core._svg_inner(body), overlay.IDENTITY)
    pts = [p for op in ops for sub, _ in op.subpaths for p in sub]
    if not pts:
        return params
    x1, y1, x2, y2 = min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)

    def grow(x, y, w, h):
        l, t = max(0, min(x, x1 - 12)), max(0, min(y, y1 - 12))
        return l, t, min(rec.w, max(x + w, x2 + 12)) - l, min(rec.h, max(y + h, y2 + 12)) - t
    return _crop(params, grow)


class Eye:
    """Присмотр за пометками одного ответа. Пока ответ печатается, узнаёт глазомер модели и ещё раз смотрит на помеченные места,
    чтобы к концу ответа пометки уже стояли точно.

    images: картинки вопроса, originals: их снимки в настоящем размере (id -> Image), known: глазомер, если он уже известен,
    learn(): узнать его (None: не вышло), ask(system, text, img): спросить модель о картинке, вернёт (ответ, размер, который
    ей отправили), mode: auto, always или off."""

    def __init__(self, images, originals, known, learn, ask, mode="auto", should_stop=lambda: False):
        self.images, self.originals, self.aim = list(images), dict(originals), known
        self._learn, self._ask, self.mode, self.stale = learn, ask, mode, should_stop
        self._text = ""
        self._new: dict[int, tuple[str, str]] = {}      # блок пометок по счёту: новые параметры и новый рисунок
        self._jobs: dict[int, threading.Thread] = {}
        self._learning: threading.Thread | None = None
        self.moved: list[float] = []

    def feed(self, piece: str) -> None:
        """Ещё кусочек ответа. Как только модель взялась за пометки, начинаем и мы."""
        self._text += piece
        if self._learning is None and self.aim is None and "```overlay" in self._text:
            self._start_learning()
        if "`" in piece:
            for i, m in enumerate(FENCE.finditer(self._text)):
                if i not in self._jobs and described(m[3]):
                    self._look_at(i, m[2], m[3], "")

    def finish(self, text: str) -> None:
        """Ответ пришёл целиком. Что уже поправлено, видно по marks(), остальное доделается само."""
        self._text = text
        for i, m in enumerate(FENCE.finditer(text)):
            if self._learning is None and self.aim is None:
                self._start_learning()
            if i not in self._jobs:
                self._look_at(i, m[2], m[3], text)

    @property
    def busy(self) -> bool:
        return any(t.is_alive() for t in self._jobs.values())

    def wait(self, seconds: float) -> bool:
        """Подождать, пока всё не посмотрим. False: не успели или это уже никому не нужно."""
        until = time.monotonic() + seconds
        while self.busy and time.monotonic() < until and not self.stale():
            time.sleep(.03)
        return not self.busy

    def marks(self) -> list[tuple[str, str]] | None:
        """Все блоки пометок, какие они сейчас, для put(). None: в ответе всё и так верно."""
        said = [(m[2], m[3]) for m in FENCE.finditer(self._text)]
        now = [self._new.get(i) or self._scaled(*m) for i, m in enumerate(said)]
        return now if now != said else None

    def _scaled(self, params: str, body: str) -> tuple[str, str]:
        rec = _which(params, self.images)
        if rec is None or self.aim is None or self.aim.factor(rec.w, rec.h) == (1.0, 1.0):
            return params, body
        m = FENCE.search(correct(f"```overlay{params}\n{body}```", self.images, self.aim))
        return m[2], m[3]

    def _start_learning(self) -> None:
        def run():
            try:
                self.aim = self._learn()
            except Exception:
                log.exception("aim: learning")
        self._learning = threading.Thread(target=run, daemon=True)
        self._learning.start()

    def _todo(self, params: str, body: str, text: str):
        """Что смотреть в этом блоке: (картинка вопроса, снимок в настоящем размере, параметры, рисунок, места)."""
        rec = _which(params, self.images)
        img = self.originals.get(rec.id) if rec is not None else None
        if img is None:                                 # снимка в настоящем размере уже нет: крупнее не посмотреть
            return None
        params, body = self._scaled(params, body)
        todo = worth(spots(body, text), self.aim, self.mode)
        return (rec, img, params, body, todo) if todo else None

    def _look_at(self, i: int, params: str, body: str, text: str) -> None:
        if self.aim is not None and self._todo(params, body, text) is None:
            return                                      # глазомер известен, и смотреть нечего

        def run():
            try:
                if self._learning:
                    self._learning.join(90)
                if not self.stale():
                    self._look(i, params, body, text)
            except core.ApiError as e:
                log.info("second look: %s", e)
            except Exception:
                log.exception("second look")
        self._jobs[i] = threading.Thread(target=run, daemon=True)
        self._jobs[i].start()

    def _look(self, i: int, params: str, body: str, text: str) -> None:
        what = self._todo(params, body, text)
        if what is None:
            return
        rec, img, params, body, todo = what
        k, error = img.width / rec.w, self.aim.error if self.aim else 0
        for wide in (1.0, 2.6):                         # не нашлось рядом с пометкой: ещё раз, с местом пошире
            if not todo or self.stale():
                break
            page, cells = montage(img, (rec.w, rec.h), todo, error, wide)
            said, size = self._ask(LOOK_RULES, look_ask(todo), page)
            kx, ky = self.aim.factor(*size) if self.aim else (1.0, 1.0)
            seen = read_look(said, cells, (kx * page.width / size[0], ky * page.height / size[1]), k)
            new, moved = settle(body, todo, seen)
            log.info("second look: %d places, found %d, moved %s", len(todo), sum(v is not None for v in seen.values()), moved)
            if moved:
                self.moved += moved
                self._new[i] = _hold(params, new, rec), new
                body = new
            todo = [s for s in todo if s.n in seen and seen[s.n] is None]
