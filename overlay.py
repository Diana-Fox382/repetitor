"""Пометки прямо на экране: стрелки и кружки поверх настоящего окна программы.

Модель рисует пометки к скриншоту на маленьком наборе SVG (circle, ellipse, rect,
line, polyline, polygon, path, text, g). Здесь этот набор рисуется через Pillow в
прозрачную картинку размером с экранный кусок под пометками, а картинка
показывается в окне Windows, которое пропускает мышь насквозь: кликать и рисовать
под ним можно как обычно.
"""
from __future__ import annotations

import itertools
import logging
import math
import queue
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"

SUPERSAMPLE = 3          # рисуем крупнее и уменьшаем: так края гладкие
PAD = 12                 # запас вокруг пометок, в пикселях экрана
HALO = 1.2               # тонкий белый кант вокруг линий, в пикселях экрана: их видно и на тёмном
HALO_COLOR = (255, 255, 255, 255)
FADE_STEPS = 5           # плавное появление: 5 шагов по 40 мс, около 0,2 секунды
FADE_MS = 40
DRAW_FRAMES = 12         # прорисовка линий в пошаговом показе: 12 кадров по 30 мс
DRAW_MS = 30
ANIM_TIMER = 2           # таймер анимации (таймер 1 следит за окном программы)

# ----------------------------------------------------------------- цвета и стили

_NAMED = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0), "green": (0, 128, 0),
    "lime": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0), "orange": (255, 165, 0),
    "magenta": (255, 0, 255), "fuchsia": (255, 0, 255), "cyan": (0, 255, 255), "aqua": (0, 255, 255),
    "gray": (128, 128, 128), "grey": (128, 128, 128), "pink": (255, 192, 203), "purple": (128, 0, 128),
    "gold": (255, 215, 0), "crimson": (220, 20, 60), "hotpink": (255, 105, 180), "deeppink": (255, 20, 147),
    "dodgerblue": (30, 144, 255), "limegreen": (50, 205, 50), "darkorange": (255, 140, 0),
}

INHERITED = ("fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity", "font-size",
             "font-weight", "text-anchor", "font-family", "paint-order", "stroke-linecap",
             "stroke-dasharray", "stroke-dashoffset")


def parse_color(value: str | None) -> tuple[int, int, int] | None:
    """Цвет SVG -> (r, g, b); None для none/transparent и непонятного."""
    if value is None:
        return None
    v = value.strip().lower()
    if not v or v in ("none", "transparent"):
        return None
    if v.startswith("#"):
        h = v[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h[:3])
        if len(h) >= 6:
            try:
                return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            except ValueError:
                return None
        return None
    m = re.match(r"rgba?\(\s*([\d.]+%?)\s*[, ]\s*([\d.]+%?)\s*[, ]\s*([\d.]+%?)", v)
    if m:
        out = []
        for part in m.groups():
            n = float(part.rstrip("%")) * (2.55 if part.endswith("%") else 1)
            out.append(max(0, min(255, int(round(n)))))
        return tuple(out)
    return _NAMED.get(v)


def _num(value, default: float = 0.0) -> float:
    if value is None:
        return default
    m = re.match(r"\s*(-?[\d.]+(?:e-?\d+)?)", str(value))
    try:
        return float(m.group(1)) if m else default
    except ValueError:
        return default


def _style(el: ET.Element, parent: dict) -> dict:
    st = {k: v for k, v in parent.items() if k in INHERITED}
    for k, v in el.attrib.items():
        st[k] = v
    for part in el.attrib.get("style", "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            st[k.strip()] = v.strip()
    return st


# ----------------------------------------------------------------- геометрия

Matrix = tuple[float, float, float, float, float, float]  # a b c d e f, как в SVG
IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)


def mul(m: Matrix, n: Matrix) -> Matrix:
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2,
            a * e2 + c * f2 + e, b * e2 + d * f2 + f)


def apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def parse_transform(value: str | None) -> Matrix:
    m = IDENTITY
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", value or ""):
        v = [float(x) for x in re.findall(r"-?[\d.]+(?:e-?\d+)?", args)]
        name = name.lower()
        if name == "translate" and v:
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale" and v:
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            r = math.radians(v[0])
            t = (math.cos(r), math.sin(r), -math.sin(r), math.cos(r), 0, 0)
            if len(v) >= 3:
                t = mul(mul((1, 0, 0, 1, v[1], v[2]), t), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == "matrix" and len(v) >= 6:
            t = tuple(v[:6])
        else:
            continue
        m = mul(m, t)
    return m


def _scale_of(m: Matrix) -> float:
    return math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1.0


def _ellipse_points(cx, cy, rx, ry, n=72):
    return [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _arc_points(x1, y1, rx, ry, phi_deg, large, sweep, x2, y2, n=24):
    """Дуга SVG (A) в точки, по формулам из приложения F.6 спецификации SVG."""
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return [(x2, y2)]
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    rx, ry = abs(rx), abs(ry)
    lam = (x1p ** 2) / (rx ** 2) + (y1p ** 2) / (ry ** 2)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    coef = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        coef = -coef
    cxp, cyp = coef * rx * y1p / ry, -coef * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    t1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dt = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    pts = []
    for i in range(1, n + 1):
        t = t1 + dt * i / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        pts.append((cp * x - sp * y + cx, sp * x + cp * y + cy))
    return pts


def parse_path(d: str) -> list[tuple[list[tuple[float, float]], bool]]:
    """Путь SVG -> список (точки, замкнут ли). Кривые разбиваются на отрезки."""
    tokens = re.findall(r"[MmLlHhVvCcSsQqTtAaZz]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d or "")
    subpaths: list[tuple[list, bool]] = []
    pts: list[tuple[float, float]] = []
    x = y = sx = sy = 0.0
    last_ctrl = None
    cmd = None
    i = 0

    def nums(k):
        nonlocal i
        out = []
        for _ in range(k):
            if i >= len(tokens) or re.match(r"[A-Za-z]", tokens[i]):
                raise ValueError("мало чисел")
            out.append(float(tokens[i]))
            i += 1
        return out

    def flush(closed=False):
        nonlocal pts
        if len(pts) >= 2:
            subpaths.append((pts, closed))
        pts = []

    while i < len(tokens):
        t = tokens[i]
        if re.match(r"[A-Za-z]", t):
            cmd = t
            i += 1
            if cmd in "Zz":
                if pts:
                    pts.append((sx, sy))
                flush(True)
                x, y = sx, sy
                pts = [(x, y)]
                last_ctrl = None
                continue
        elif cmd is None:
            break
        rel = cmd.islower()
        c = cmd.upper()
        try:
            if c == "M":
                nx, ny = nums(2)
                if rel:
                    nx, ny = x + nx, y + ny
                flush()
                x, y = sx, sy = nx, ny
                pts = [(x, y)]
                cmd = "l" if rel else "L"   # дальше идут координаты для L
                last_ctrl = None
            elif c == "L":
                nx, ny = nums(2)
                x, y = (x + nx, y + ny) if rel else (nx, ny)
                pts.append((x, y))
                last_ctrl = None
            elif c == "H":
                (nx,) = nums(1)
                x = x + nx if rel else nx
                pts.append((x, y))
                last_ctrl = None
            elif c == "V":
                (ny,) = nums(1)
                y = y + ny if rel else ny
                pts.append((x, y))
                last_ctrl = None
            elif c in "CS":
                if c == "C":
                    x1, y1, x2, y2, nx, ny = nums(6)
                    if rel:
                        x1, y1, x2, y2 = x + x1, y + y1, x + x2, y + y2
                else:
                    x2, y2, nx, ny = nums(4)
                    if rel:
                        x2, y2 = x + x2, y + y2
                    x1, y1 = (2 * x - last_ctrl[0], 2 * y - last_ctrl[1]) if last_ctrl else (x, y)
                if rel:
                    nx, ny = x + nx, y + ny
                for k in range(1, 17):
                    tt = k / 16
                    mt = 1 - tt
                    pts.append((mt ** 3 * x + 3 * mt ** 2 * tt * x1 + 3 * mt * tt ** 2 * x2 + tt ** 3 * nx,
                                mt ** 3 * y + 3 * mt ** 2 * tt * y1 + 3 * mt * tt ** 2 * y2 + tt ** 3 * ny))
                last_ctrl = (x2, y2)
                x, y = nx, ny
            elif c in "QT":
                if c == "Q":
                    x1, y1, nx, ny = nums(4)
                    if rel:
                        x1, y1 = x + x1, y + y1
                else:
                    nx, ny = nums(2)
                    x1, y1 = (2 * x - last_ctrl[0], 2 * y - last_ctrl[1]) if last_ctrl else (x, y)
                if rel:
                    nx, ny = x + nx, y + ny
                for k in range(1, 13):
                    tt = k / 12
                    mt = 1 - tt
                    pts.append((mt * mt * x + 2 * mt * tt * x1 + tt * tt * nx,
                                mt * mt * y + 2 * mt * tt * y1 + tt * tt * ny))
                last_ctrl = (x1, y1)
                x, y = nx, ny
            elif c == "A":
                rx, ry, rot, large, sweep, nx, ny = nums(7)
                if rel:
                    nx, ny = x + nx, y + ny
                pts.extend(_arc_points(x, y, rx, ry, rot, int(large), int(sweep), nx, ny))
                x, y = nx, ny
                last_ctrl = None
            else:
                i += 1
        except ValueError:
            break
    flush()
    return subpaths


# ----------------------------------------------------------------- шрифт

_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_FONT_FILES = {
    False: ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"],
    True: ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"],
}
_FONT_DIRS = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu"),
              Path("/usr/share/fonts/truetype/liberation"), Path("/usr/share/fonts/truetype")]


def font(size: int, bold: bool = False):
    size = max(6, int(size))
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    f = None
    for name in _FONT_FILES[bold]:
        for d in _FONT_DIRS:
            p = d / name
            if p.exists():
                try:
                    f = ImageFont.truetype(str(p), size)
                    break
                except OSError:
                    pass
        if f:
            break
    if f is None:
        try:
            f = ImageFont.truetype(_FONT_FILES[bold][0], size)
        except OSError:
            f = ImageFont.load_default(size) if hasattr(ImageFont, "load_default") else ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


# ----------------------------------------------------------------- рисование

@dataclass
class Op:
    kind: str                       # "shape" или "text"
    subpaths: list = field(default_factory=list)   # [(точки, замкнут)] в пикселях экрана
    fill: tuple | None = None       # (r, g, b, a)
    stroke: tuple | None = None
    width: float = 0.0
    text: str = ""
    pos: tuple[float, float] = (0, 0)
    size: float = 0.0
    bold: bool = False
    anchor: str = "ls"
    dash: tuple | None = None       # штрих и пробел в пикселях экрана, как stroke-dasharray
    dash_offset: float = 0.0
    linecap: str = ""
    group: int | None = None        # номер пункта из <g data-n="…">: пометки пункта появляются вместе
    order: int = 0                  # место в SVG
    tag: str = ""                   # из какого элемента: circle, rect, path…


def _rgba(color, opacity: float):
    if color is None:
        return None
    a = max(0, min(255, int(round(255 * opacity))))
    return (*color, a) if a > 0 else None


def parse_dash(value, scale: float = 1.0) -> tuple | None:
    """stroke-dasharray -> длины штрихов и пробелов. Нечётный список удваивается, как в SVG;
    «none», отрицательные числа и одни нули дают сплошную линию."""
    v = str(value or "").strip().lower()
    if not v or v == "none":
        return None
    nums = [float(n) for n in re.findall(r"-?[\d.]+(?:e-?\d+)?", v)]
    if not nums or any(n < 0 for n in nums) or sum(nums) <= 0:
        return None
    if len(nums) % 2:
        nums = nums * 2
    return tuple(n * scale for n in nums)


def poly_length(pts) -> float:
    return sum(math.hypot(x1 - x0, y1 - y0) for (x0, y0), (x1, y1) in zip(pts, pts[1:]))


def dash_runs(pts, pattern, offset: float = 0.0) -> list:
    """Ломаная -> куски, где штрих «включён». Ритм идёт через вершины без сбоя, как в SVG."""
    if not pattern or len(pts) < 2:
        return [list(pts)]
    total = sum(pattern)
    pos = offset % total
    idx = 0
    while pos >= pattern[idx]:
        pos -= pattern[idx]
        idx = (idx + 1) % len(pattern)
    left = pattern[idx] - pos          # сколько ещё осталось у текущего штриха или пробела
    on = idx % 2 == 0
    runs, cur = [], ([pts[0]] if on else None)
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg == 0:
            continue
        done = 0.0
        while seg - done > left:
            done += left
            p = (x0 + (x1 - x0) * done / seg, y0 + (y1 - y0) * done / seg)
            if on:
                cur.append(p)
                runs.append(cur)
                cur = None
            else:
                cur = [p]
            on = not on
            idx = (idx + 1) % len(pattern)
            left = pattern[idx]
        left -= seg - done
        if on:
            cur.append((x1, y1))
    if on and cur and len(cur) >= 2:
        runs.append(cur)
    return runs


def cut_polys(polys: list, frac: float) -> list:
    """Начало контура длиной frac от всей длины: так линия «прорисовывается»."""
    if frac >= 1:
        return polys
    target = sum(poly_length(p) for p in polys) * max(0.0, frac)
    out = []
    for p in polys:
        if target <= 0:
            break
        length = poly_length(p)
        if length <= target:
            out.append(p)
            target -= length
            continue
        part = [p[0]]
        for (x0, y0), (x1, y1) in zip(p, p[1:]):
            seg = math.hypot(x1 - x0, y1 - y0)
            if seg >= target:
                k = target / seg if seg else 0
                part.append((x0 + (x1 - x0) * k, y0 + (y1 - y0) * k))
                break
            part.append((x1, y1))
            target -= seg
        out.append(part)
        target = 0
    return out


def _group_n(value, inherited):
    m = re.match(r"\s*(\d{1,3})\b", str(value or ""))
    return int(m.group(1)) if m else inherited


def build_ops(marks_svg: str, to_screen: Matrix) -> list[Op]:
    """SVG-пометки -> список операций в пикселях экрана."""
    src = re.sub(r"<\?xml[^>]*>", "", marks_svg or "")
    src = re.sub(r"<!DOCTYPE[^>]*>", "", src, flags=re.I)
    src = re.sub(r"&(?!#?\w+;)", "&amp;", src).replace("&nbsp;", "&#160;")
    try:
        root = ET.fromstring(f"<svg>{src}</svg>")
    except ET.ParseError as e:
        log.warning("overlay: SVG не разобрался: %s", e)
        return []
    ops: list[Op] = []
    defaults = {"fill": "black", "stroke": "none", "stroke-width": "1", "font-size": "16"}

    def walk(el: ET.Element, parent: dict, m: Matrix):
        tag = el.tag.split("}")[-1].lower()
        st = _style(el, parent)
        m = mul(m, parse_transform(el.attrib.get("transform")))
        opacity = _num(st.get("opacity"), 1.0) * _num(parent.get("_group_opacity"), 1.0)
        fill = _rgba(parse_color(st.get("fill")), opacity * _num(st.get("fill-opacity"), 1.0))
        stroke = _rgba(parse_color(st.get("stroke")), opacity * _num(st.get("stroke-opacity"), 1.0))
        width = _num(st.get("stroke-width"), 1.0) * _scale_of(m)
        a = el.attrib
        n = _group_n(a.get("data-n"), parent.get("_n"))
        sub = None
        if tag in ("svg", "g"):
            child_parent = dict(st)
            child_parent["_group_opacity"] = str(opacity)
            child_parent["_n"] = n
            for ch in el:
                walk(ch, child_parent, m)
            return
        if tag == "circle":
            r = _num(a.get("r"))
            if r > 0:
                sub = [(_ellipse_points(_num(a.get("cx")), _num(a.get("cy")), r, r), True)]
        elif tag == "ellipse":
            rx, ry = _num(a.get("rx")), _num(a.get("ry"))
            if rx > 0 and ry > 0:
                sub = [(_ellipse_points(_num(a.get("cx")), _num(a.get("cy")), rx, ry), True)]
        elif tag == "rect":
            x, y, w, h = _num(a.get("x")), _num(a.get("y")), _num(a.get("width")), _num(a.get("height"))
            if w > 0 and h > 0:
                rx = min(_num(a.get("rx"), _num(a.get("ry"))), w / 2, h / 2)
                if rx > 0:
                    pts = []
                    for cx, cy, a0 in ((x + w - rx, y + rx, -90), (x + w - rx, y + h - rx, 0),
                                       (x + rx, y + h - rx, 90), (x + rx, y + rx, 180)):
                        pts += [(cx + rx * math.cos(math.radians(a0 + 90 * k / 8)),
                                 cy + rx * math.sin(math.radians(a0 + 90 * k / 8))) for k in range(9)]
                    sub = [(pts, True)]
                else:
                    sub = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
        elif tag == "line":
            sub = [([(_num(a.get("x1")), _num(a.get("y1"))), (_num(a.get("x2")), _num(a.get("y2")))], False)]
            fill = None
        elif tag in ("polyline", "polygon"):
            v = [float(n) for n in re.findall(r"-?[\d.]+(?:e-?\d+)?", a.get("points", ""))]
            pts = list(zip(v[0::2], v[1::2]))
            if len(pts) >= 2:
                sub = [(pts, tag == "polygon")]
        elif tag == "path":
            sub = parse_path(a.get("d", ""))
        elif tag == "text":
            text = "".join(el.itertext()).strip()
            if text:
                size = _num(st.get("font-size"), 16) * _scale_of(m)
                anchor = {"middle": "ms", "end": "rs"}.get(st.get("text-anchor", "start"), "ls")
                bold = str(st.get("font-weight", "")).lower() in ("bold", "bolder", "600", "700", "800", "900")
                ops.append(Op("text", fill=fill, stroke=stroke, width=width, text=text,
                              pos=apply(m, _num(a.get("x")), _num(a.get("y"))), size=size,
                              bold=bold, anchor=anchor, group=n, order=len(ops), tag=tag))
            return
        if sub:
            screen = [([apply(m, px, py) for px, py in pts], closed) for pts, closed in sub]
            ops.append(Op("shape", subpaths=screen, fill=fill if tag != "line" else None,
                          stroke=stroke, width=width,
                          dash=parse_dash(st.get("stroke-dasharray"), _scale_of(m)),
                          dash_offset=_num(st.get("stroke-dashoffset"), 0.0) * _scale_of(m),
                          linecap=str(st.get("stroke-linecap", "")).strip().lower(),
                          group=n, order=len(ops), tag=tag))

    walk(root, defaults, to_screen)
    return ops


def _op_bbox(op: Op) -> tuple[float, float, float, float] | None:
    if op.kind == "text":
        f = font(int(op.size), op.bold)
        try:
            l, t, r, b = f.getbbox(op.text, anchor=op.anchor)
        except (TypeError, ValueError):
            l, t, r, b = 0, -op.size, op.size * 0.6 * len(op.text), op.size * 0.3
        sw = op.width if op.stroke else 0
        x, y = op.pos
        return x + l - sw, y + t - sw, x + r + sw, y + b + sw
    xs = [p[0] for pts, _ in op.subpaths for p in pts]
    ys = [p[1] for pts, _ in op.subpaths for p in pts]
    if not xs:
        return None
    w = op.width / 2 if op.stroke else 0
    return min(xs) - w, min(ys) - w, max(xs) + w, max(ys) + w


def _bounds(ops: list[Op], clip=None) -> tuple[int, int, int, int] | None:
    """Где рисовать: (левый, верхний, ширина, высота) в пикселях экрана, с запасом."""
    boxes = [b for b in (_op_bbox(o) for o in ops) if b]
    if not boxes:
        return None
    l = math.floor(min(b[0] for b in boxes)) - PAD
    t = math.floor(min(b[1] for b in boxes)) - PAD
    r = math.ceil(max(b[2] for b in boxes)) + PAD
    b = math.ceil(max(b[3] for b in boxes)) + PAD
    if clip:
        l, t, r, b = max(l, clip[0]), max(t, clip[1]), min(r, clip[2]), min(b, clip[3])
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        return None
    return l, t, w, h


def _fade(color, k: float):
    if color is None or k >= 1:
        return color
    a = int(round(color[3] * max(0.0, k)))
    return (*color[:3], a) if a > 0 else None


def _stroke(d, sp, color, wpx: int, caps: bool) -> None:
    if len(sp) < 2:
        return
    d.line(sp, fill=color, width=wpx, joint="curve")
    rad = wpx / 2
    if caps and rad >= 2:  # круглые концы, как stroke-linecap=round
        for p in (sp[0], sp[-1]):
            d.ellipse((p[0] - rad, p[1] - rad, p[0] + rad, p[1] + rad), fill=color)


def _draw(ops: list[Op], l: int, t: int, w: int, h: int, ss: int,
          progress: float | None = None, halo: bool = True) -> Image.Image:
    """progress: доля прорисовки линий (для анимации), None: всё целиком. Заливки и подписи
    проявляются ближе к концу прорисовки."""
    big = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    soft = 1.0 if progress is None else max(0.0, min(1.0, (progress - 0.35) / 0.5))

    def S(p):
        return ((p[0] - l) * ss, (p[1] - t) * ss)

    for op in ops:
        fill, stroke = _fade(op.fill, soft), op.stroke
        if op.kind == "text":
            stroke = _fade(stroke, soft)
        layer = big
        translucent = any(c and c[3] < 255 for c in (fill, stroke))
        if translucent:
            layer = Image.new("RGBA", big.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        if op.kind == "text":
            if fill or stroke:
                f = font(int(op.size * ss), op.bold)
                sw = int(round(op.width * ss / 2)) if stroke else 0
                kw = dict(font=f, anchor=op.anchor)
                if stroke and sw > 0:
                    kw.update(stroke_width=sw, stroke_fill=stroke)
                try:
                    d.text(S(op.pos), op.text, fill=fill or (0, 0, 0, 0), **kw)
                except (TypeError, ValueError):
                    kw.pop("anchor", None)
                    d.text(S(op.pos), op.text, fill=fill or (0, 0, 0, 0), **kw)
        else:
            # контуры в пикселях большой картинки: замкнутые доводим до начала
            polys = []
            for pts, closed in op.subpaths:
                sp = [S(p) for p in pts]
                if closed and sp and sp[0] != sp[-1]:
                    sp.append(sp[0])
                polys.append((sp, closed))
            drawn = polys
            if progress is not None and stroke:
                cut = cut_polys([sp for sp, _ in polys], progress)
                drawn = [(sp, False) for sp in cut]
            runs = []  # куски линии: целые контуры или штрихи пунктира
            if stroke and op.width > 0:
                for sp, closed in drawn:
                    if op.dash:
                        pattern = tuple(v * ss for v in op.dash)
                        runs += [(r, op.linecap == "round") for r in dash_runs(sp, pattern, op.dash_offset * ss)]
                    else:
                        runs.append((sp, not closed))
            wpx = max(1, int(round(op.width * ss)))
            hpx = max(1, int(round(HALO * ss)))
            opaque_fill = fill and fill[3] >= 128
            if halo and stroke and stroke[3] >= 128:  # кант под линией: сначала он, потом заливка и линия
                for r, caps in runs:  # концы канта как у линии: просветы пунктира остаются прозрачными
                    _stroke(d, r, HALO_COLOR, wpx + 2 * hpx, caps)
            elif halo and opaque_fill and not stroke:  # значок без обводки: кант по краю заливки
                for sp, closed in polys:
                    if closed:
                        _stroke(d, sp, HALO_COLOR, 2 * hpx, False)
            for sp, closed in polys:
                if fill and closed and len(sp) >= 3:
                    d.polygon(sp, fill=fill)
                elif fill and len(sp) >= 3 and not op.stroke:
                    d.polygon(sp, fill=fill)  # незамкнутый путь с заливкой SVG тоже заливает
            for r, caps in runs:
                _stroke(d, r, stroke, wpx, caps)
        if translucent:
            big = Image.alpha_composite(big, layer)
    return big


def _shrink(big: Image.Image, w: int, h: int, ss: int) -> Image.Image:
    return big.convert("RGBa").resize((w, h), Image.LANCZOS).convert("RGBA") if ss > 1 else big


def _safe_ss(w: int, h: int, ss: int) -> int:
    while ss > 1 and (w * ss) * (h * ss) > 40_000_000:  # не больше ~40 мегапикселей
        ss -= 1
    return ss


def render(ops: list[Op], clip: tuple[int, int, int, int] | None = None,
           ss: int = SUPERSAMPLE, halo: bool = True) -> tuple[Image.Image, int, int] | None:
    """Рисует операции. Возвращает (картинка RGBA, левый край, верхний край) в пикселях
    экрана; картинка покрывает только место под пометками (с запасом)."""
    box = _bounds(ops, clip)
    if not box:
        return None
    l, t, w, h = box
    ss = _safe_ss(w, h, ss)
    return _shrink(_draw(ops, l, t, w, h, ss, None, halo), w, h, ss), l, t


def render_frames(ops: list[Op], clip=None, n: int = DRAW_FRAMES, ss: int = 2) -> list[Image.Image]:
    """Кадры прорисовки, все размером и местом как render(). Последний кадр (всё целиком)
    не входит: это сама картинка из render()."""
    box = _bounds(ops, clip)
    if not box:
        return []
    l, t, w, h = box
    ss = _safe_ss(w, h, ss)
    frames = []
    for i in range(1, n):
        p = 1 - (1 - i / n) ** 3  # быстро в начале, мягко к концу
        frames.append(_shrink(_draw(ops, l, t, w, h, ss, p), w, h, ss))
    return frames


def screen_transform(img_w: int, img_h: int, screen_rect: tuple[int, int, int, int]) -> Matrix:
    """Пиксели картинки, которую видела модель -> пиксели экрана."""
    l, t, r, b = screen_rect
    return ((r - l) / max(1, img_w), 0, 0, (b - t) / max(1, img_h), l, t)


def render_marks(marks_svg: str, img_w: int, img_h: int, screen_rect: tuple[int, int, int, int]):
    """Всё сразу: пометки к картинке -> (RGBA, x, y) для показа поверх экрана."""
    ops = build_ops(marks_svg, screen_transform(img_w, img_h, screen_rect))
    return render(ops, clip=screen_rect)


def render_marks_frames(marks_svg: str, img_w: int, img_h: int, screen_rect: tuple[int, int, int, int]):
    """Кадры прорисовки тех же пометок (для пошагового показа). Место то же, что у render_marks."""
    ops = build_ops(marks_svg, screen_transform(img_w, img_h, screen_rect))
    return render_frames(ops, clip=screen_rect)


# ----------------------------------------------------------------- живые пометки
# Пометки появляются по очереди, будто их рисуют при тебе: сначала всё, что относится к
# первому пункту (<g data-n="1"> или то, что ближе всего к кружку с цифрой 1), потом ко
# второму. Линии прорисовываются, кружки с номерами выскакивают с лёгким отскоком, подписи
# и заливки проявляются, пунктир первые секунды бежит. В пошаговом показе вокруг цели
# расходятся волны. Пункты, которые голос назовёт позже, ждут его.

LIVE_MS = 33                     # кадр живых пометок, около 30 в секунду
DRAW_S = (0.28, 0.62)            # прорисовка линии: от и до; длинная рисуется дольше
DRAW_PX_S = 1800.0               # ... на каждые 1800 пикселей длины ещё секунда
POP_S = 0.34                     # кружок с номером выскакивает
FADE_S = 0.26                    # подпись или заливка проявляется
RISE_PX = 6                      # подпись при этом чуть поднимается на место
STEP_K = {"stroke": 0.7, "pop": 0.45, "text": 0.5, "fade": 0.5}  # когда начинать следующую
GROUP_GAP_S = 0.14               # пауза перед следующим пунктом
CASCADE_MAX_S = 1.6              # если пометок много, очередь сжимается в это время
POP_MAX_PX = 44                  # залитая фигурка не больше этого (наконечник стрелки) выскакивает
RIPPLE_S, RIPPLE_GAP_S, RIPPLE_PX = 0.7, 0.22, 26   # волна у цели: кольцо, второе следом
RIPPLE_PULSES, RIPPLE_EVERY_S = 2, 1.1              # два раза с паузой
ANTS_S, ANTS_PX_S, ANTS_FRAMES = 2.4, 32.0, 8       # пунктир бежит, потом замирает
HOLD_MAX_S = 20.0                # дольше голос не ждём
BIG_PX = 600_000                 # кадры больших пометок рисуем без запаса чёткости
_DIGITS = re.compile(r"\s*(\d{1,2})\s*$")


def _ease_in_out(p: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, p)))


def _ease_out(p: float) -> float:
    return 1 - (1 - max(0.0, min(1.0, p))) ** 3


def _ease_back(p: float, s: float = 1.70158) -> float:
    """С перелётом: доходит примерно до 1,1 и возвращается к 1."""
    q = max(0.0, min(1.0, p)) - 1
    return 1 + (s + 1) * q ** 3 + s * q ** 2


def _put(canvas: Image.Image, layer: Image.Image, x: int, y: int) -> None:
    """Наложить layer на canvas в точке (x, y), даже если он вылезает за край."""
    cw, ch = canvas.size
    lw, lh = layer.size
    l, t, r, b = max(0, x), max(0, y), min(cw, x + lw), min(ch, y + lh)
    if r <= l or b <= t:
        return
    if (l, t, r, b) != (x, y, x + lw, y + lh):
        layer = layer.crop((l - x, t - y, r - x, b - y))
    canvas.alpha_composite(layer, (l, t))


def _with_alpha(img: Image.Image, k: float) -> Image.Image:
    if k >= 1:
        return img
    out = img.copy()
    out.putalpha(img.getchannel("A").point([int(v * max(0.0, k) + 0.5) for v in range(256)]))
    return out


def _shrink_fast(big: Image.Image, ss: int) -> Image.Image:
    return big.convert("RGBa").reduce(ss).convert("RGBA") if ss > 1 else big


def _pts_bbox(op: Op):
    xs = [p[0] for pts, _ in op.subpaths for p in pts]
    ys = [p[1] for pts, _ in op.subpaths for p in pts]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _round_shape(op: Op):
    """Кружок (или почти квадратная замкнутая фигура) -> (cx, cy, r), иначе None."""
    if op.kind != "shape" or len(op.subpaths) != 1 or not op.subpaths[0][1] or len(op.subpaths[0][0]) < 3:
        return None
    l, t, r, b = _pts_bbox(op)
    w, h = r - l, b - t
    if w <= 0 or h <= 0 or not 0.75 <= w / h <= 1.34:
        return None
    return (l + r) / 2, (t + b) / 2, max(w, h) / 2


def _seg_dist(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    k = 0.0 if n == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / n))
    return math.hypot(px - ax - k * dx, py - ay - k * dy)


@dataclass
class Unit:
    """Одна пометка для живого показа: линия, кружок с номером, подпись или заливка."""
    ops: list
    kind: str                       # stroke, pop, text, fade
    order: int                      # место в SVG
    n: int | None = None            # номер пункта: по нему очередь и ожидание голоса
    badge: int | None = None        # цифра, если это кружок с номером
    center: tuple = (0.0, 0.0)
    ends: tuple = ()                # начало и конец линии
    width: float = 0.0
    img: Image.Image | None = None  # как пометка выглядит целиком
    x: int = 0
    y: int = 0
    rel: float = 0.0                # когда начинается: секунды от начала, без ожидания голоса
    dur: float = FADE_S
    seg: int = 0                    # кусок очереди, который ждёт голоса вместе
    period: float = 0.0             # шаг пунктира: после прорисовки он ещё бежит
    ants_s: float = 0.0
    ants: dict = field(default_factory=dict)
    done: bool = False              # уже лежит на общей картинке

    def dist(self, x: float, y: float) -> float:
        d = math.inf
        for op in self.ops:
            if op.kind == "text":
                b = _op_bbox(op)
                if b:
                    d = min(d, math.hypot(max(b[0] - x, 0, x - b[2]), max(b[1] - y, 0, y - b[3])))
                continue
            for pts, closed in op.subpaths:
                ring = list(pts) + [pts[0]] if closed and pts else list(pts)
                if len(ring) == 1:
                    d = min(d, math.hypot(ring[0][0] - x, ring[0][1] - y))
                for a, b in zip(ring, ring[1:]):
                    d = min(d, _seg_dist(x, y, a[0], a[1], b[0], b[1]))
        return d


def _from_top_left(op: Op) -> Op:
    """Замкнутый контур начинаем рисовать с верхнего левого края, как рукой. Пунктир не трогаем:
    иначе штрихи легли бы не так, как на снимке в чате."""
    if op.dash:
        return op
    subs = []
    for pts, closed in op.subpaths:
        pts = list(pts)
        if closed and len(pts) > 2:
            if pts[0] == pts[-1]:
                pts = pts[:-1]
            k = min(range(len(pts)), key=lambda i: pts[i][0] + pts[i][1])
            pts = pts[k:] + pts[:k]
        subs.append((pts, closed))
    return replace(op, subpaths=subs)


def _units(ops: list[Op]) -> list[Unit]:
    """Операции -> пометки: кружок с цифрой (с подложками) становится одной пометкой."""
    rounds = {i: _round_shape(op) for i, op in enumerate(ops)}
    used: set[int] = set()
    units: list[Unit] = []
    for i, op in enumerate(ops):
        m = _DIGITS.match(op.text) if op.kind == "text" else None
        b = _op_bbox(op) if m else None
        if not b:
            continue
        tx, ty = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        best = None
        for j, rnd in rounds.items():
            if rnd is None or j in used or rnd[2] > 2.4 * max(op.size, 6):
                continue
            if math.hypot(tx - rnd[0], ty - rnd[1]) <= rnd[2] and (best is None or rnd[2] < best[2]):
                best = rnd
        if best is None:
            continue
        cx, cy, r0 = best
        group = [j for j, rnd in rounds.items() if rnd and j not in used
                 and math.hypot(rnd[0] - cx, rnd[1] - cy) <= 0.35 * r0 and rnd[2] <= 1.7 * r0]
        used.update(group + [i])
        members = sorted(group + [i])
        units.append(Unit([ops[k] for k in members], "pop", ops[members[0]].order,
                          badge=int(m.group(1)), center=(cx, cy)))
    for i, op in enumerate(ops):
        if i in used:
            continue
        b = _op_bbox(op)
        if not b:
            continue
        center = ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        if op.kind == "text":
            units.append(Unit([op], "text", op.order, center=center))
        elif op.stroke and op.width > 0:
            polys = [list(pts) + [pts[0]] if closed and pts else list(pts) for pts, closed in op.subpaths]
            length = sum(poly_length(p) for p in polys)
            u = Unit([_from_top_left(op)], "stroke", op.order, center=center, width=op.width,
                     ends=(op.subpaths[0][0][0], op.subpaths[-1][0][-1]),
                     dur=max(DRAW_S[0], min(DRAW_S[1], DRAW_S[0] + length / DRAW_PX_S)))
            if op.dash:
                u.period = sum(op.dash)
                cycle = u.period / ANTS_PX_S
                u.ants_s = max(1, round(ANTS_S / cycle)) * cycle
            units.append(u)
        else:
            pb = _pts_bbox(op)
            small = pb is not None and max(pb[2] - pb[0], pb[3] - pb[1]) <= POP_MAX_PX
            units.append(Unit([op], "pop" if small else "fade", op.order, center=center))
    for u in units:
        if u.kind == "pop":
            u.dur = POP_S
    return units


def _group_units(units: list[Unit], ops: list[Op]) -> None:
    """Номер пункта у каждой пометки: из data-n, а если его нет, по кружкам с цифрами: сначала
    пометки рядом с кружком, потом те, что рядом с уже разобранными (подпись у рамки и т. п.)."""
    if any(op.group is not None for op in ops):
        for u in units:
            u.n = next((op.group for op in u.ops if op.group is not None), None)
        return
    badges = [u for u in units if u.badge is not None]
    if len({u.badge for u in badges}) < 2:
        return
    boxes = [b for b in (_op_bbox(o) for o in ops) if b]
    diag = math.hypot(max(b[2] for b in boxes) - min(b[0] for b in boxes),
                      max(b[3] for b in boxes) - min(b[1] for b in boxes))
    limit = max(120.0, 0.15 * diag)
    ubox = []
    for u in units:
        bs = [b for b in (_op_bbox(o) for o in u.ops) if b]
        ubox.append((min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)))
    probes = [_probe(u) for u in units]
    cache: dict = {}

    def dist(i: int, j: int) -> float:
        key = (i, j) if i < j else (j, i)
        if key not in cache:
            a, b = ubox[i], ubox[j]  # сначала грубо, по рамкам: далёкие пары точно не считаем
            if math.hypot(max(a[0] - b[2], 0, b[0] - a[2]), max(a[1] - b[3], 0, b[1] - a[3])) > limit:
                cache[key] = math.inf
            else:
                cache[key] = min(min((units[i].dist(*q) for q in probes[j]), default=math.inf),
                                 min((units[j].dist(*q) for q in probes[i]), default=math.inf))
        return cache[key]

    for u in badges:
        u.n = u.badge
    left = [i for i, u in enumerate(units) if u.n is None]
    while left:
        best = None
        for i in left:
            for j, g in enumerate(units):
                if g.n is not None:
                    d = dist(i, j)
                    if d <= limit and (best is None or d < best[0]):
                        best = (d, i, g.n)
        if best is None:
            return
        units[best[1]].n = best[2]
        left.remove(best[1])


def _probe(u: Unit) -> list:
    """Несколько точек пометки, чтобы мерить расстояние между пометками."""
    pts = []
    for op in u.ops:
        if op.kind == "text":
            b = _op_bbox(op)
            if b:
                pts += [(b[0], b[1]), (b[2], b[1]), (b[0], b[3]), (b[2], b[3]), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)]
        else:
            for sp, _ in op.subpaths:
                pts += list(sp[::max(1, len(sp) // 16)]) + [sp[-1]]
    return pts


def _schedule(units: list[Unit]) -> list[Unit]:
    """Очередь появления: пункты по номерам (пометки без номера первыми), внутри пункта
    в порядке SVG. Наконечник стрелки выскакивает, когда до него дошла линия."""
    seq = sorted(units, key=lambda u: (u.n is not None, u.n if u.n is not None else 0, u.order))
    t, prev = 0.0, None
    tied = []                                    # (наконечник, линия, у конца ли)
    for u in seq:
        if prev is not None and u.n != prev.n:
            t += GROUP_GAP_S
        start = t
        if prev is not None and prev.kind == "stroke" and u.kind == "pop" and u.badge is None and prev.ends:
            near = max(30.0, 4 * prev.width)
            if math.dist(u.center, prev.ends[1]) <= near:
                tied.append((u, prev, True))
                start = max(start, prev.rel + 0.9 * prev.dur)
            elif math.dist(u.center, prev.ends[0]) <= near:
                tied.append((u, prev, False))
                start = prev.rel + 0.05
        u.rel = start
        t = max(t, start + u.dur * STEP_K[u.kind])
        prev = u
    last = max((u.rel for u in seq), default=0.0)
    if last > CASCADE_MAX_S:
        k = CASCADE_MAX_S / last
        for u in seq:
            u.rel *= k
        for u, line, at_end in tied:             # линия рисуется столько же: наконечник ждёт её
            u.rel = max(u.rel, line.rel + 0.9 * line.dur) if at_end else line.rel + 0.05
    return seq


def _ripple_of(seq: list[Unit]):
    """Цель для волны в пошаговом показе: первая обводка (кружок, рамка), иначе первая пометка."""
    pick = next((u for u in seq if u.kind == "stroke" and u.ops[0].subpaths[0][1]), None)
    pick = pick or next((u for u in seq if u.kind == "stroke"), None) or (seq[0] if seq else None)
    if pick is None:
        return None
    op = pick.ops[0]
    box = _pts_bbox(op) if op.kind == "shape" else _op_bbox(op)
    color = (op.stroke or op.fill or (255, 59, 107, 255))[:3]
    return pick, box, op.tag in ("circle", "ellipse") or _round_shape(op) is not None, color


def _ring(box, rnd: bool, color, p: float):
    """Одно кольцо волны на долю p своего пути: (картинка, x, y)."""
    l, t, r, b = box
    e = _ease_out(p)
    d = 4 + RIPPLE_PX * e
    width = 3.2 - 1.8 * p
    alpha = int(220 * (1 - p) ** 1.3)
    if alpha <= 0:
        return None
    ss, m = 2, d + width + 2
    L, T, R, B = math.floor(l - m), math.floor(t - m), math.ceil(r + m), math.ceil(b + m)
    big = Image.new("RGBA", ((R - L) * ss, (B - T) * ss), (0, 0, 0, 0))
    dr = ImageDraw.Draw(big)
    shape = ((l - d - L) * ss, (t - d - T) * ss, (r + d - L) * ss, (b + d - T) * ss)
    wpx = max(1, int(round(width * ss)))
    col = (*color, alpha)
    if rnd:
        dr.ellipse(shape, outline=col, width=wpx)
    else:
        rad = min((6 + d) * ss, (shape[2] - shape[0]) / 2, (shape[3] - shape[1]) / 2)
        dr.rounded_rectangle(shape, radius=int(rad), outline=col, width=wpx)
    return _shrink_fast(big, ss), L, T


class MarksAnimation:
    """Живые пометки: всё разложено по времени заранее, кадр собирается на лету.
    Рисовать заранее можно в любом потоке; кадры просит окно пометок."""

    def __init__(self, seq: list[Unit], box: tuple[int, int, int, int], ripple=None):
        self.seq = seq                               # в порядке появления
        self.x, self.y, self.w, self.h = box
        self.ripple = ripple                         # (пометка, рамка, круглая ли, цвет)
        self.final = (self._compose(seq), self.x, self.y)
        self.numbers = {u.n for u in seq if u.n is not None}
        self.t0 = None
        self._settled = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        self._fresh = True                           # первый кадр показать в любом случае
        self._rippled = False
        self._ripple_left = ripple is not None
        self.hold(())

    @classmethod
    def build(cls, ops: list[Op], clip=None, step: bool = False) -> "MarksAnimation | None":
        units = _units(ops)
        _group_units(units, ops)
        seq = []
        for u in _schedule(units):
            box = _bounds(u.ops, clip)  # большие пометки (линия через всё окно) хватит рисовать вдвое крупнее
            res = render(u.ops, clip, SUPERSAMPLE if box and box[2] * box[3] <= 1_000_000 else 2)
            if res:
                u.img, u.x, u.y = res
                seq.append(u)
        if not seq:
            return None
        ripple = _ripple_of(seq) if step else None
        boxes = [(u.x, u.y, u.x + u.img.size[0], u.y + u.img.size[1]) for u in seq]
        if ripple:
            l, t, r, b = ripple[1]
            m = RIPPLE_PX + 10
            boxes.append((math.floor(l - m), math.floor(t - m), math.ceil(r + m), math.ceil(b + m)))
        L, T = min(b[0] for b in boxes), min(b[1] for b in boxes)
        R, B = max(b[2] for b in boxes), max(b[3] for b in boxes)
        if clip:
            L, T, R, B = max(L, clip[0]), max(T, clip[1]), min(R, clip[2]), min(B, clip[3])
        if R <= L or B <= T:
            return None
        return cls(seq, (L, T, R - L, B - T), ripple)

    # ---------- очередь и голос
    def hold(self, numbers) -> None:
        """Пункты с этими номерами ждут голоса (release); всё, что после них, ждёт вместе с ними."""
        held = {int(n) for n in (numbers or ())} & self.numbers
        firsts, nums, seg, seen = [0.0], [None], 0, set()
        for u in self.seq:
            if u.n in held and u.n not in seen:
                seen.add(u.n)
                seg += 1
                firsts.append(u.rel)
                nums.append(u.n)
            u.seg = seg
        self._firsts, self._nums = firsts, nums
        self._gates = [self.t0] + [None] * seg

    @property
    def held(self) -> set:
        return {n for n, g in zip(self._nums, self._gates) if n is not None and g is None}

    def start(self, now: float) -> None:
        self.t0 = now
        self._gates[0] = now

    def release(self, numbers, now: float) -> None:
        want = {int(n) for n in numbers or ()}
        for k, n in enumerate(self._nums):
            if k and self._gates[k] is None and n in want:
                self._gates[k] = now

    def release_all(self, now: float) -> None:
        self._gates = [now if g is None else g for g in self._gates]

    def _shifts(self) -> list:
        """Сдвиг каждого куска очереди: кусок начинается не раньше своего голоса и не раньше,
        чем подошла его очередь после предыдущих кусков. None: кусок ещё ждёт."""
        out, best = [], None
        for k, g in enumerate(self._gates):
            if g is None or (k and out[-1] is None):
                out.append(None)
                continue
            v = g - self._firsts[k]
            best = v if best is None else max(best, v)
            out.append(best)
        return out

    # ---------- кадры
    def frame(self, now: float):
        """Картинка на это мгновение (размер w x h, место x, y) или None, если с прошлого
        кадра ничего не поменялось."""
        if self.t0 is None:
            self.start(now)
        if now - self.t0 > HOLD_MAX_S:
            self.release_all(now)
        shifts = self._shifts()
        active, settled = [], False
        for u in self.seq:
            if u.done:
                continue
            s = shifts[u.seg]
            if s is None or now < s + u.rel:
                continue
            age = now - s - u.rel
            if age >= u.dur + u.ants_s:
                u.done = settled = True
                u.ants.clear()
                continue
            active.append((u, age))
        rings = self._rings(now, shifts)
        if settled:
            self._settled = self._compose([u for u in self.seq if u.done])
        if not (active or rings or settled or self._fresh or self._rippled):
            return None
        self._fresh = False
        self._rippled = bool(rings)
        if not active and not rings:
            return self._settled
        canvas = self._settled.copy()
        for u, age in active:
            layer = self._layer(u, age)
            if layer:
                _put(canvas, layer[0], layer[1] - self.x, layer[2] - self.y)
        for im, rx, ry in rings:
            _put(canvas, im, rx - self.x, ry - self.y)
        return canvas

    def finished(self, now: float) -> bool:
        return all(u.done for u in self.seq) and not self._ripple_left

    def _compose(self, units) -> Image.Image:
        canvas = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        for u in sorted(units, key=lambda u: u.order):
            _put(canvas, u.img, u.x - self.x, u.y - self.y)
        return canvas

    def _layer(self, u: Unit, age: float):
        p = age / u.dur
        if p >= 1:                                   # линия нарисована, пунктир ещё бежит
            return self._ants(u, age - u.dur)
        w, h = u.img.size
        if u.kind == "stroke":
            ss = 2 if w * h <= BIG_PX else 1
            return _shrink_fast(_draw(u.ops, u.x, u.y, w, h, ss, _ease_in_out(p)), ss), u.x, u.y
        if u.kind == "pop":
            s = _ease_back(p)
            if s <= 0.04:
                return None
            im = u.img.convert("RGBa").resize((max(1, round(w * s)), max(1, round(h * s))),
                                              Image.BICUBIC).convert("RGBA")
            cx, cy = u.center
            return _with_alpha(im, min(1.0, p / 0.35)), round(cx + (u.x - cx) * s), round(cy + (u.y - cy) * s)
        k = _ease_out(p)
        rise = round((1 - k) * RISE_PX) if u.kind == "text" else 0
        return _with_alpha(u.img, k), u.x, u.y + rise

    def _ants(self, u: Unit, t: float):
        """Бегущий пунктир: рисунок штрихов сдвигается вперёд по линии, по кругу."""
        cycle = u.period / ANTS_PX_S
        k = int((t % cycle) / cycle * ANTS_FRAMES) % ANTS_FRAMES
        if k == 0:
            return u.img, u.x, u.y
        im = u.ants.get(k)
        if im is None:
            shift = u.period * k / ANTS_FRAMES
            ops = [replace(op, dash_offset=op.dash_offset - shift) for op in u.ops]
            w, h = u.img.size
            ss = 2 if w * h <= BIG_PX else 1
            im = u.ants[k] = _shrink_fast(_draw(ops, u.x, u.y, w, h, ss), ss)
        return im, u.x, u.y

    def _rings(self, now: float, shifts) -> list:
        """Волна у цели: [(картинка, x, y)] для этого мгновения."""
        self._ripple_left = False
        if not self.ripple:
            return []
        u, box, rnd, color = self.ripple
        s = shifts[u.seg]
        if s is None:
            self._ripple_left = True
            return []
        start = s + u.rel + u.dur
        end = start + (RIPPLE_PULSES - 1) * RIPPLE_EVERY_S + RIPPLE_GAP_S + RIPPLE_S
        self._ripple_left = now < end
        out = []
        for k in range(RIPPLE_PULSES):
            for j in range(2):
                p = (now - start - k * RIPPLE_EVERY_S - j * RIPPLE_GAP_S) / RIPPLE_S
                if 0 <= p < 1:
                    ring = _ring(box, rnd, color, p)
                    if ring:
                        out.append(ring)
        return out


def plan_marks(marks_svg: str, img_w: int, img_h: int, screen_rect: tuple[int, int, int, int],
               step: bool = False) -> MarksAnimation | None:
    """Живые пометки к картинке. Итоговый вид в .final: (RGBA, x, y), как у render_marks."""
    ops = build_ops(marks_svg, screen_transform(img_w, img_h, screen_rect))
    return MarksAnimation.build(ops, clip=screen_rect, step=step)


# ----------------------------------------------------------------- окно поверх экрана

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                           ctypes.POINTER(SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                           wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
    user32.UpdateLayeredWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020   # мышь проходит насквозь
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080    # нет кнопки в панели задач
WS_EX_NOACTIVATE = 0x08000000    # не забирает фокус у Illustrator
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
HWND_TOPMOST = -1
WDA_EXCLUDEFROMCAPTURE = 0x00000011  # окно видно на мониторе, но не попадает в снимки экрана (Windows 10 2004+)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
WM_TIMER, WM_APP, WM_HOTKEY = 0x0113, 0x8000, 0x0312
ULW_ALPHA, AC_SRC_OVER, AC_SRC_ALPHA = 0x02, 0x00, 0x01
VK_ESCAPE, ESC_KEY, MOD_NOREPEAT = 0x1B, 1, 0x4000


def bgra_premultiplied(img: Image.Image) -> bytes:
    """RGBA -> байты BGRA с умноженной на прозрачность яркостью, как ждёт UpdateLayeredWindow."""
    r, g, b, a = img.convert("RGBa").split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


class LayeredWindow:
    """Окно поверх экрана с прозрачностью по пикселям: картинку для него рисует Pillow. Нет ни рамки, ни кнопки
    в панели задач, фокус оно не забирает. Все действия с окном идут в его собственном потоке, через _call."""
    CLASS, NAME = "RepetitorLayered", "Репетитор"
    STYLE = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    _made = itertools.count(1)

    def __init__(self):
        # у каждого окна свой класс: на одинаковое имя Windows отдаёт все сообщения тому окну, что появилось первым
        self._class = f"{self.CLASS}{next(self._made)}"
        self._q: queue.Queue = queue.Queue()
        self._hwnd = None
        self._thread = None
        self._ready = threading.Event()
        self._proc = None

    def _created(self) -> None:
        """Окно только что создано: пора завести таймеры."""

    def _message(self, msg, wp, lp):
        """Ответ на сообщение Windows или None, если пусть ответит она сама."""

    def _start(self):
        if self._thread:
            self._ready.wait(3)
            return
        self._thread = threading.Thread(target=self._loop, name="overlay", daemon=True)
        self._thread.start()
        self._ready.wait(3)

    def _call(self, fn, *args):
        self._q.put((fn, args))
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_APP, 0, 0)

    def _loop(self):
        try:
            try:  # окно живёт в настоящих пикселях экрана, как и снимки
                import wincapture
                wincapture.physical_pixels_for_thread()
            except Exception:
                pass
            hinst = kernel32.GetModuleHandleW(None)

            def proc(hwnd, msg, wp, lp):
                try:
                    if msg == WM_APP:
                        self._drain()
                        return 0
                    answer = self._message(msg, wp, lp)
                    if answer is not None:
                        return answer
                except Exception:
                    log.exception("overlay")
                return user32.DefWindowProcW(hwnd, msg, wp, lp)

            self._proc = WNDPROC(proc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = self._class
            user32.RegisterClassExW(ctypes.byref(wc))
            self._hwnd = user32.CreateWindowExW(self.STYLE, self._class, self.NAME, WS_POPUP,
                                                0, 0, 1, 1, None, None, hinst, None)
            if not self._hwnd:
                log.error("overlay: окно не создалось, код %s", ctypes.get_last_error())
                return
            self._created()
        finally:
            self._ready.set()
        self._drain()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _drain(self):
        while True:
            try:
                fn, args = self._q.get_nowait()
            except queue.Empty:
                return
            try:
                fn(*args)
            except Exception:
                log.exception("overlay call")

    def _paint(self, img: Image.Image, x: int, y: int, alpha: int = 255) -> bool:
        w, h = img.size
        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth, bmi.biHeight = w, -h          # сверху вниз
        bmi.biPlanes, bmi.biBitCount = 1, 32
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        ok = False
        if hbmp and bits.value:
            data = bgra_premultiplied(img)
            ctypes.memmove(bits, data, len(data))
            old = gdi32.SelectObject(mem_dc, hbmp)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, int(alpha))), AC_SRC_ALPHA)
            ok = bool(user32.UpdateLayeredWindow(self._hwnd, screen_dc, ctypes.byref(wintypes.POINT(x, y)),
                                                 ctypes.byref(SIZE(w, h)), mem_dc,
                                                 ctypes.byref(wintypes.POINT(0, 0)), 0,
                                                 ctypes.byref(blend), ULW_ALPHA))
            gdi32.SelectObject(mem_dc, old)
            gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)
        if not ok:
            log.error("overlay: UpdateLayeredWindow не сработал, код %s", ctypes.get_last_error())
        return ok


class ScreenOverlay(LayeredWindow):
    """Окно с пометками: мышь проходит сквозь него."""
    CLASS, NAME = "RepetitorOverlay", "Пометки репетитора"
    STYLE = LayeredWindow.STYLE | WS_EX_TRANSPARENT

    def __init__(self, rect_of=None):
        """rect_of(hwnd) -> (l, t, r, b) или None: где сейчас окно, к которому привязаны пометки."""
        super().__init__()
        self._rect_of = rect_of
        self._shown = None      # (картинка, x, y, привязка, rect при снимке, когда скрыть)
        self.on_hidden = None   # вызывается, когда пометки исчезли сами
        self.on_esc = None      # и ещё перед этим, если их убрали клавишей Esc
        self._anim = None       # идущая анимация: {"kind": "fade"|"draw"|"live", "step": n, ...}
        self._seconds = 0.0
        self._under = None      # окно, которое должно оставаться над картинкой
        self._esc = ""          # картинку можно убрать клавишей Esc: "ours" (клавиша пока наша) или "seen" (только замечаем её)
        self.capture_safe = False  # окно пометок не попадает в снимки экрана: можно сравнивать вид в окне

    # ---------- снаружи
    @property
    def available(self) -> bool:
        return IS_WINDOWS

    def show(self, img: Image.Image, x: int, y: int, hwnd: int | None = None,
             snap_rect: tuple | None = None, seconds: float = 30,
             anim: str | None = None, frames: list | None = None,
             live: MarksAnimation | None = None, under: int | None = None, esc: bool = False) -> None:
        """anim: None (сразу целиком), "fade" (плавно проявляются, около 0,2 с), "draw"
        (кадры прорисовки frames, потом сама картинка) или "live" (живые пометки live,
        кадры собираются на лету; seconds тогда считаются от момента, когда всё появилось).
        under: окно, которое должно остаться сверху (перевод страницы закрыл бы собой репетитора).
        esc: убрать по Esc. Программа под картинкой этого нажатия не получит, иначе вместе с переводом закрылось бы и её окошко."""
        if not IS_WINDOWS:
            return
        self._start()
        until = time.monotonic() + seconds if seconds and seconds > 0 else None
        self._call(self._do_show, img, x, y, hwnd, snap_rect, until, anim, frames, live, seconds, under, esc)

    def update(self, img: Image.Image) -> None:
        """Та же картинка, на которой стало больше нарисовано. Если её уже убрали, ничего не происходит."""
        if IS_WINDOWS and self._thread:
            self._call(self._do_update, img)

    def prepare(self) -> None:
        """Запустить поток окна заранее: первый запуск может занять долю секунды."""
        if IS_WINDOWS:
            self._start()

    def release(self, numbers) -> None:
        """Голос назвал эти пункты: живые пометки с такими номерами больше не ждут."""
        if IS_WINDOWS and self._thread:
            self._call(self._do_release, {int(n) for n in numbers or ()})

    def release_all(self) -> None:
        """Голос замолчал: всё, что ещё ждало, появляется по очереди."""
        if IS_WINDOWS and self._thread:
            self._call(self._do_release, None)

    def hide(self, wait: bool = False) -> None:
        if not IS_WINDOWS or not self._thread:
            return
        done = threading.Event()
        self._call(self._do_hide, done)
        if wait:
            done.wait(1.0)

    @property
    def visible(self) -> bool:
        return self._shown is not None

    # ---------- поток окна
    def _created(self):
        user32.SetTimer(self._hwnd, 1, 250, None)
        try:  # свои пометки не должны попадать ни в снимки, ни в сравнение вида в окне
            self.capture_safe = bool(user32.SetWindowDisplayAffinity(self._hwnd, WDA_EXCLUDEFROMCAPTURE))
        except Exception:
            self.capture_safe = False
        if not self.capture_safe:
            log.info("overlay: this Windows cannot exclude the marks window from captures")

    def _message(self, msg, wp, lp):
        if msg == WM_TIMER:
            if wp == ANIM_TIMER:
                self._anim_step()
            else:
                self._tick()
            return 0
        if msg == WM_HOTKEY and wp == ESC_KEY:
            self._dismiss()
            return 0
        return None

    def _take_esc(self, on: bool) -> None:
        if self._esc == "ours":
            user32.UnregisterHotKey(self._hwnd, ESC_KEY)
        self._esc = ""
        if on:
            self._esc = "ours" if user32.RegisterHotKey(self._hwnd, ESC_KEY, MOD_NOREPEAT, VK_ESCAPE) else "seen"
            user32.GetAsyncKeyState(VK_ESCAPE)  # прошлое нажатие не считается

    def _dismiss(self) -> None:
        """Нажали Esc."""
        if self._shown and self.on_esc:
            try:
                self.on_esc()
            except Exception:
                log.exception("overlay on_esc")
        self._do_hide(notify=True)

    def _do_update(self, img):
        if self._shown and img.size == self._shown[0].size:
            self._stop_anim()
            self._shown[0] = img
            self._paint(img, self._shown[1], self._shown[2])

    def _do_show(self, img, x, y, hwnd, snap_rect, until, anim=None, frames=None, live=None, seconds=0, under=None, esc=False):
        self._stop_anim()
        self._take_esc(esc)
        self._seconds = float(seconds or 0)
        px, py = x, y
        first = None
        if anim == "live" and live is not None:
            try:
                live.start(time.monotonic())
                first = live.frame(time.monotonic())
                px, py = live.x, live.y
                self._anim = {"kind": "live", "step": 0, "live": live}
            except Exception:
                log.exception("live marks")
                first = None
        if first is not None:
            alpha = 255
        elif anim == "draw" and frames:
            self._anim = {"kind": "draw", "step": 0, "frames": list(frames)}
            first, alpha = frames[0], 255
        elif anim == "fade":
            self._anim = {"kind": "fade", "step": 0}
            first, alpha = img, 255 // FADE_STEPS
        else:
            self._anim = None
            first, alpha, px, py = img, 255, x, y
        if self._paint(first, px, py, alpha):
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            self._under = under
            self._place()
            self._shown = [img, x, y, hwnd, snap_rect, until]
            if self._anim:
                kind = self._anim["kind"]
                ms = LIVE_MS if kind == "live" else DRAW_MS if kind == "draw" else FADE_MS
                user32.SetTimer(self._hwnd, ANIM_TIMER, ms, None)
        else:
            self._anim = None
            self._take_esc(False)

    def _place(self):
        """Поверх всех окон, но под тем, которое просили не закрывать."""
        under = self._under if self._under and user32.IsWindow(self._under) else HWND_TOPMOST
        user32.SetWindowPos(self._hwnd, under, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)

    def _do_release(self, numbers):
        a = self._anim
        if not a or a.get("kind") != "live":
            return
        if numbers is None:
            a["live"].release_all(time.monotonic())
        else:
            a["live"].release(numbers, time.monotonic())

    def _anim_step(self):
        """Следующий кадр анимации: тот же рисунок прозрачнее или следующий кадр прорисовки."""
        a = self._anim
        if not a or not self._shown:
            self._stop_anim()
            return
        img, x, y = self._shown[0], self._shown[1], self._shown[2]
        a["step"] += 1
        if a["kind"] == "live":
            live, now = a["live"], time.monotonic()
            try:
                fr = live.frame(now)
                if live.finished(now):
                    self._paint(img, x, y)
                    self._stop_anim()
                    if self._shown[5] is not None and self._seconds > 0:  # время показа от момента,
                        self._shown[5] = max(self._shown[5], now + self._seconds)  # когда всё появилось
                elif fr is not None:
                    self._paint(fr, live.x, live.y)
            except Exception:
                log.exception("live marks")      # что бы ни случилось, пометки остаются целиком
                self._paint(img, x, y)
                self._stop_anim()
        elif a["kind"] == "fade":
            alpha = min(255, 255 * (a["step"] + 1) // FADE_STEPS)
            self._paint(img, x, y, alpha)
            if alpha >= 255:
                self._stop_anim()
        else:
            frames = a["frames"]
            if a["step"] < len(frames):
                self._paint(frames[a["step"]], x, y)
            else:
                self._paint(img, x, y)
                self._stop_anim()

    def _stop_anim(self):
        if self._anim is not None:
            self._anim = None
            try:
                user32.KillTimer(self._hwnd, ANIM_TIMER)
            except Exception:
                pass

    def _do_hide(self, done=None, notify=False):
        was = self._shown is not None
        self._stop_anim()
        self._take_esc(False)
        self._shown = None
        user32.ShowWindow(self._hwnd, SW_HIDE)
        if done:
            done.set()
        if notify and was and self.on_hidden:
            try:
                self.on_hidden()
            except Exception:
                log.exception("overlay on_hidden")

    def _tick(self):
        """Раз в четверть секунды: не пора ли скрыть, не сдвинулось ли окно под пометками."""
        if not self._shown:
            return
        img, x, y, hwnd, snap, until = self._shown
        if self._esc == "seen" and user32.GetAsyncKeyState(VK_ESCAPE) & 0x8001:
            self._dismiss()
            return
        if until and time.monotonic() > until:
            self._do_hide(notify=True)
            return
        if self._under:  # окна могли поменяться местами
            self._place()
        if not hwnd or not snap or not self._rect_of:
            return
        if not user32.IsWindow(hwnd) or user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
            self._do_hide(notify=True)
            return
        now = self._rect_of(hwnd)
        if not now:
            return
        if (now[2] - now[0], now[3] - now[1]) != (snap[2] - snap[0], snap[3] - snap[1]):
            self._do_hide(notify=True)       # окно поменяло размер: пометки уже не там
            return
        dx, dy = now[0] - snap[0], now[1] - snap[1]
        if (dx, dy) != (0, 0):              # окно сдвинули: едем вместе с ним
            self._stop_anim()                # анимация на ходу не нужна: сразу всё целиком
            self._shown[1], self._shown[2], self._shown[4] = x + dx, y + dy, now
            self._paint(img, x + dx, y + dy)
