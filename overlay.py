"""Пометки прямо на экране: стрелки и кружки поверх настоящего окна программы.

Модель рисует пометки к скриншоту на маленьком наборе SVG (circle, ellipse, rect,
line, polyline, polygon, path, text, g). Здесь этот набор рисуется через Pillow в
прозрачную картинку размером с экранный кусок под пометками, а картинка
показывается в окне Windows, которое пропускает мышь насквозь: кликать и рисовать
под ним можно как обычно.
"""
from __future__ import annotations

import logging
import math
import queue
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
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
        sub = None
        if tag in ("svg", "g"):
            child_parent = dict(st)
            child_parent["_group_opacity"] = str(opacity)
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
                              bold=bold, anchor=anchor))
            return
        if sub:
            screen = [([apply(m, px, py) for px, py in pts], closed) for pts, closed in sub]
            ops.append(Op("shape", subpaths=screen, fill=fill if tag != "line" else None,
                          stroke=stroke, width=width,
                          dash=parse_dash(st.get("stroke-dasharray"), _scale_of(m)),
                          dash_offset=_num(st.get("stroke-dashoffset"), 0.0) * _scale_of(m),
                          linecap=str(st.get("stroke-linecap", "")).strip().lower()))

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
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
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
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
WM_TIMER, WM_APP = 0x0113, 0x8000
ULW_ALPHA, AC_SRC_OVER, AC_SRC_ALPHA = 0x02, 0x00, 0x01


def bgra_premultiplied(img: Image.Image) -> bytes:
    """RGBA -> байты BGRA с умноженной на прозрачность яркостью, как ждёт UpdateLayeredWindow."""
    r, g, b, a = img.convert("RGBa").split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


class ScreenOverlay:
    """Прозрачное окно поверх экрана. Все действия с окном идут в его собственном потоке."""

    def __init__(self, rect_of=None):
        """rect_of(hwnd) -> (l, t, r, b) или None: где сейчас окно, к которому привязаны пометки."""
        self._q: queue.Queue = queue.Queue()
        self._hwnd = None
        self._thread = None
        self._ready = threading.Event()
        self._rect_of = rect_of
        self._shown = None      # (картинка, x, y, привязка, rect при снимке, когда скрыть)
        self.on_hidden = None   # вызывается, когда пометки исчезли сами
        self._proc = None
        self._anim = None       # идущая анимация: {"kind": "fade"|"draw", "step": n, "frames": [...]}

    # ---------- снаружи
    @property
    def available(self) -> bool:
        return IS_WINDOWS

    def show(self, img: Image.Image, x: int, y: int, hwnd: int | None = None,
             snap_rect: tuple | None = None, seconds: float = 30,
             anim: str | None = None, frames: list | None = None) -> None:
        """anim: None (сразу целиком), "fade" (плавно проявляются, около 0,2 с) или "draw"
        (кадры прорисовки frames, потом сама картинка)."""
        if not IS_WINDOWS:
            return
        self._start()
        until = time.monotonic() + seconds if seconds and seconds > 0 else None
        self._call(self._do_show, img, x, y, hwnd, snap_rect, until, anim, frames)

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
            try:  # окно пометок живёт в настоящих пикселях экрана, как и снимки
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
                    if msg == WM_TIMER:
                        if wp == ANIM_TIMER:
                            self._anim_step()
                        else:
                            self._tick()
                        return 0
                except Exception:
                    log.exception("overlay")
                return user32.DefWindowProcW(hwnd, msg, wp, lp)

            self._proc = WNDPROC(proc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = "RepetitorOverlay"
            user32.RegisterClassExW(ctypes.byref(wc))
            ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            self._hwnd = user32.CreateWindowExW(ex, "RepetitorOverlay", "Пометки репетитора", WS_POPUP,
                                                0, 0, 1, 1, None, None, hinst, None)
            if not self._hwnd:
                log.error("overlay: окно не создалось, код %s", ctypes.get_last_error())
                return
            user32.SetTimer(self._hwnd, 1, 250, None)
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

    def _do_show(self, img, x, y, hwnd, snap_rect, until, anim=None, frames=None):
        self._stop_anim()
        if anim == "draw" and frames:
            self._anim = {"kind": "draw", "step": 0, "frames": list(frames)}
            first, alpha = frames[0], 255
        elif anim == "fade":
            self._anim = {"kind": "fade", "step": 0}
            first, alpha = img, 255 // FADE_STEPS
        else:
            first, alpha = img, 255
        if self._paint(first, x, y, alpha):
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            self._shown = [img, x, y, hwnd, snap_rect, until]
            if self._anim:
                user32.SetTimer(self._hwnd, ANIM_TIMER, DRAW_MS if self._anim["kind"] == "draw" else FADE_MS, None)
        else:
            self._anim = None

    def _anim_step(self):
        """Следующий кадр анимации: тот же рисунок прозрачнее или следующий кадр прорисовки."""
        a = self._anim
        if not a or not self._shown:
            self._stop_anim()
            return
        img, x, y = self._shown[0], self._shown[1], self._shown[2]
        a["step"] += 1
        if a["kind"] == "fade":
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
        if until and time.monotonic() > until:
            self._do_hide(notify=True)
            return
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
