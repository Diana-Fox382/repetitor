"""Пиксельные рисунки темы «Special for sis»: значки, рамки, фактуры, колючая проволока.

Запуск из корня репозитория: python tools/pixel_art.py
Пишет ui/pixels.css (переменные темы), значки темы и превью tests/out/pixel_icons.png.

Всё нарисовано здесь по клеточкам: «#» закрашенная клетка, «.» пустая. Значок кладётся в холст 12x12
ровно по центру, поэтому ширина и высота каждого рисунка чётные: иначе он встал бы на полклетки
вбок и пиксели значка не совпали бы с пикселями рамки кнопки.
"""
from __future__ import annotations

import base64
import io
import random
import sys
import urllib.parse
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
CSS_OUT = ROOT / "ui" / "pixels.css"
ICO_OUT = ROOT / "icons" / "sis.ico"
FAVICON_OUT = ROOT / "ui" / "img" / "sis-logo.png"
CANVAS = 12
THEME = "sis"

ICONS = {
    "snap": """
..###.....
.#...#....
##########
#........#
#...##...#
#..#..#..#
#..#..#..#
#...##...#
#........#
##########""",
    "clip": """
.####...
#....#..
#....#..
#.#..#.#
#.#..#.#
#.#..#.#
#.#..#.#
#.#..#.#
#..##..#
#......#
.#....#.
..####..""",
    "mic": """
...####...
..#....#..
..#....#..
..#....#..
#.#....#.#
#..####..#
#........#
.#......#.
..######..
....##....
....##....
..######..""",
    "send": """
....##....
...####...
..######..
.##.##.##.
##..##..##
....##....
....##....
....##....
....##....
....##....""",
    "stop": """
########
########
########
########
########
########
########
########""",
    "new": """
....##....
....##....
....##....
....##....
##########
##########
....##....
....##....
....##....
....##....""",
    "hist": """
...######...
..#......#..
.#...##...#.
#....##....#
#....##....#
#....####..#
#....####..#
#..........#
#..........#
.#........#.
..#......#..
...######...""",
    "pin": """
..######..
...#..#...
...#..#...
...#..#...
..#....#..
.#......#.
##########
....##....
....##....
....##....
....##....
....##....""",
    "set": """
....##....
.##.##.##.
.########.
..##..##..
###....###
###....###
..##..##..
.########.
.##.##.##.
....##....""",
    "voice": """
....#.....
...##...#.
#####....#
#..##.#..#
#..##.#..#
#..##.#..#
#..##.#..#
#####....#
...##...#.
....#.....""",
    "muted": """
....#.....
...##.....
#####.....
#..##.#..#
#..##..##.
#..##..##.
#..##.#..#
#####.....
...##.....
....#.....""",
    "clean": """
.......##.
......##..
......#...
.....##...
.....#....
..######..
..#....#..
.#......#.
.#.#..#.#.
.#.#..#.#.
#..#..#..#
##########""",
    "jour": """
##########
#.#......#
#.#......#
#.#.####.#
#.#......#
#.#.###..#
#.#......#
#.#......#
#.#......#
#.#......#
#.#......#
##########""",
    "rate": """
....#.......
....#.......
...###......
..#####.....
#########...
..#####.....
...###......
....#.......
....#.......
..........#.
.........###
..........#.""",
    "min": """
########
########""",
    "max": """
########
########
#......#
#......#
#......#
#......#
#......#
########""",
    "restore": """
..######
..######
..#....#
######.#
######.#
#....###
#....#..
######..""",
    "close": """
##....##
.##..##.
..####..
...##...
...##...
..####..
.##..##.
##....##""",
    "skull": """
...######...
.##########.
############
############
##...##...##
##...##...##
###.####.###
.####..####.
..########..
..#.#..#.#..
..########..
...######...""",
}
# не в холсте 12x12, а своего размера: галочка, стрелка списка, черепок на табличке и помидоры таймера
SMALL = {
    "check": """
.....#
#...##
##.##.
.###..""",
    "chev": """
##....##
.##..##.
..####..
...##...""",
    "skull6": """
.####.
######
#.##.#
######
.#..#.
.####.""",
}


def grid(s: str) -> list[str]:
    rows = s.strip("\n").split("\n")
    w = max(len(r) for r in rows)
    return [r.ljust(w, ".") for r in rows]


def bbox(rows: list[str]) -> tuple[int, int, int, int]:
    cells = [(x, y) for y, r in enumerate(rows) for x, c in enumerate(r) if c == "#"]
    xs, ys = [x for x, _ in cells], [y for _, y in cells]
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


def centered(rows: list[str], size: int = CANVAS) -> list[str]:
    """Обрезает пустые поля и кладёт рисунок в холст size x size ровно посередине."""
    x0, y0, x1, y1 = bbox(rows)
    w, h = x1 - x0, y1 - y0
    if w > size or h > size:
        raise ValueError(f"рисунок {w}x{h} не влезает в {size}x{size}")
    if (size - w) % 2 or (size - h) % 2:
        raise ValueError(f"рисунок {w}x{h}: чётность не совпадает с холстом {size}, встанет на полклетки вбок")
    dx, dy = (size - w) // 2, (size - h) // 2
    out = [["."] * size for _ in range(size)]
    for y in range(y0, y1):
        for x in range(x0, x1):
            if rows[y][x] == "#":
                out[dy + y - y0][dx + x - x0] = "#"
    return ["".join(r) for r in out]


def path_of(rows: list[str]) -> str:
    """Клетки одной строки сливаются в полоски: путь короче и без щелей между клетками."""
    d = []
    for y, r in enumerate(rows):
        x = 0
        while x < len(r):
            if r[x] != "#":
                x += 1
                continue
            x0 = x
            while x < len(r) and r[x] == "#":
                x += 1
            d.append(f"M{x0} {y}h{x - x0}v1h-{x - x0}z")
    return "".join(d)


def uri(svg: str) -> str:
    return 'url("data:image/svg+xml;utf8,' + urllib.parse.quote(svg, safe="/:=' ") + '")'


def svg_of(rows: list[str], fill: str = "") -> str:
    w, h = len(rows[0]), len(rows)
    color = f" fill='{fill}'" if fill else ""
    return (f"<svg xmlns='http://www.w3.org/2000/svg' width='{w}' height='{h}' viewBox='0 0 {w} {h}' "
            f"shape-rendering='crispEdges'><path{color} d='{path_of(rows)}'/></svg>")


# рамки для border-image: буква задаёт цвет клетки, точка прозрачная, середина пустая (там фон блока)
RAISED = """
.KKKK.
KLLLLK
KL..DK
KL..DK
KDDDDK
.KKKK."""
SUNK = """
.KKKK.
KDDDDK
KD..LK
KD..LK
KLLLLK
.KKKK."""
PLATE = """
..KKKK..
.KRRRRK.
KRLLLLRK
KRL..DRK
KRL..DRK
KRDDDDRK
.KRRRRK.
..KKKK.."""


def frame(pattern: str, pal: dict[str, str]) -> str:
    rows = grid(pattern)
    w, h = len(rows[0]), len(rows)
    rects = "".join(f"<rect x='{x}' y='{y}' width='1' height='1' fill='{pal[c]}'/>"
                    for y, r in enumerate(rows) for x, c in enumerate(r) if c in pal)
    return uri(f"<svg xmlns='http://www.w3.org/2000/svg' width='{w}' height='{h}' viewBox='0 0 {w} {h}' "
               f"shape-rendering='crispEdges'>{rects}</svg>")


def tile(base: str, specks: list[tuple[str, int]], seed: int, size: int = 16) -> str:
    """Фактура блока: ровный цвет и пятнышки по одной-две клетки, всегда одинаковые (своё зерно)."""
    rnd = random.Random(seed)
    im = Image.new("RGB", (size, size), base)
    px = im.load()
    for color, n in specks:
        c = ImageColor.getrgb(color)
        for _ in range(n):
            x, y = rnd.randrange(size), rnd.randrange(size)
            px[x, y] = c
            if rnd.random() < .35:
                px[(x + 1) % size, y] = c
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return 'url("data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode() + '")'


WIRE = """
........#.......
.........#......
##....##.#...##.
..#..#..###.#..#
...##....#.##...
........#.......
.......#........"""

# цветной помидор на кнопке таймера: буква задаёт цвет клетки, как у рамок
TOMATO = """
...GG...
.GGGGGG.
RRGRRGRR
RLRRRRRR
RLRRRRRD
RRRRRRRD
.RRRRRD.
..DDDD.."""

# облачко с буквой «Я» на кнопке переводчика
GLYPH = """
.BBBBBB.
BBKKKKBB
BBKBBKBB
BBBKKKBB
BBKBBKBB
BBKBBKBB
.BBBBBB.
..B....."""

K = "#0b0304"


def variables() -> dict[str, str]:
    v = {}
    for name, art in ICONS.items():
        v[f"--i-{name}"] = uri(svg_of(centered(grid(art))))
    v["--i-skull6"] = uri(svg_of(grid(SMALL["skull6"])))
    v["--c-chev"] = uri(svg_of(grid(SMALL["chev"]), "#e6d8b5"))
    v["--c-check"] = uri(svg_of(grid(SMALL["check"]), "#2a070c"))
    v["--f-stone"] = frame(RAISED, {"K": K, "L": "#8a2a36", "D": "#25060b"})
    v["--f-stone-hi"] = frame(RAISED, {"K": "#e6d8b5", "L": "#a8404c", "D": "#2e0810"})
    v["--f-stone-down"] = frame(SUNK, {"K": K, "L": "#5c1420", "D": "#14040a"})
    v["--f-blood"] = frame(RAISED, {"K": K, "L": "#e04a5e", "D": "#6e0814"})
    v["--f-blood-hi"] = frame(RAISED, {"K": "#f6eed6", "L": "#ff6b7e", "D": "#7a0a18"})
    v["--f-blood-down"] = frame(SUNK, {"K": K, "L": "#d33a4f", "D": "#5a0611"})
    v["--f-bone"] = frame(RAISED, {"K": K, "L": "#fbf4df", "D": "#a8956a"})
    v["--f-bone-hi"] = frame(RAISED, {"K": "#b3122a", "L": "#ffffff", "D": "#a8956a"})
    v["--f-bone-down"] = frame(SUNK, {"K": K, "L": "#fbf4df", "D": "#a8956a"})
    v["--f-slot"] = frame(SUNK, {"K": K, "L": "#7d6c4a", "D": "#050102"})
    v["--f-slot-hi"] = frame(SUNK, {"K": "#b3122a", "L": "#a8956a", "D": "#050102"})
    v["--f-plate"] = frame(PLATE, {"K": K, "R": "#5c111c", "L": "#7a1a26", "D": "#3a0a10"})
    v["--f-window"] = frame(PLATE, {"K": K, "R": "#7a1a26", "L": "#a33040", "D": "#2a070c"})
    v["--f-tip"] = frame(PLATE, {"K": K, "R": "#14040a", "L": "#8a1d2e", "D": "#4a0a16"})
    v["--t-stone"] = tile("#3d0a12", [("#2e070d", 40), ("#4d0e18", 34), ("#57101c", 10), ("#260509", 8)], 7)
    v["--t-deep"] = tile("#1c0609", [("#14040a", 34), ("#250810", 30), ("#2d0a12", 8)], 11)
    v["--t-blood"] = tile("#a3111f", [("#8e0f1b", 40), ("#b8162a", 34), ("#c41d33", 10), ("#7a0c17", 8)], 5)
    v["--t-bone"] = tile("#e3d4ae", [("#d6c59c", 40), ("#ece0c0", 34), ("#c9b78c", 8), ("#f3ead2", 6)], 3)
    v["--t-slot"] = tile("#120406", [("#0c0204", 30), ("#18060a", 26)], 13)
    v["--wire"] = uri(svg_of(grid(WIRE), "#b3a27a"))
    v["--i-tomato"] = frame(TOMATO, {"G": "#9fb46a", "R": "#d9304a", "L": "#ff9aa6", "D": "#8e0f1b"})
    v["--i-glyph"] = frame(GLYPH, {"B": "#e6d8b5", "K": "#8e0f1b"})
    return v


def write_css() -> None:
    head = ("/* Пиксельные рисунки темы «Special for sis». Файл собирает tools/pixel_art.py:\n"
            "   правь рисунки там и запусти его заново, здесь руками не меняй. */\n")
    body = "".join(f"  {k}:{val};\n" for k, val in variables().items())
    CSS_OUT.write_text(head + f'html[data-theme="{THEME}"]{{\n{body}}}\n', encoding="utf-8")


def icon_image(size: int) -> Image.Image:
    """Значок окна: костяной череп на тёмно-красном блоке со ступенчатыми углами."""
    k = max(1, size // 16)  # размер клетки
    cells = size // k
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    off = (size - cells * k) // 2

    def cell(x, y, color):
        d.rectangle([off + x * k, off + y * k, off + x * k + k - 1, off + y * k + k - 1], fill=color)

    n = cells
    for y in range(n):
        for x in range(n):
            edge = min(x, y, n - 1 - x, n - 1 - y)
            corner = (x in (0, n - 1)) and (y in (0, n - 1))
            if corner:
                continue
            if edge == 0:
                cell(x, y, K)
            elif edge == 1 and (x == 1 or y == 1) and x < n - 2 and y < n - 2:
                cell(x, y, "#8a2a36")
            elif edge == 1:
                cell(x, y, "#25060b")
            else:
                cell(x, y, "#4a0d16")
    skull = centered(grid(ICONS["skull"]))
    sx = (n - CANVAS) // 2
    for y, r in enumerate(skull):
        for x, c in enumerate(r):
            if c == "#":
                cell(sx + x, sx + y, "#e6d8b5")
    return im


def write_icon() -> None:
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [icon_image(s) for s in sizes]
    frames[-1].save(ICO_OUT, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    icon_image(64).save(FAVICON_OUT)


def write_preview() -> Path:
    """Лист для проверки глазами: каждый значок в своей кнопке, рядом крупно по клеточкам."""
    out = ROOT / "tests" / "out"
    out.mkdir(parents=True, exist_ok=True)
    S = 8
    names = list(ICONS)
    sheet = Image.new("RGB", (len(names) * 15 * S + S, 15 * S), "#2a070c")
    d = ImageDraw.Draw(sheet)
    for i, n in enumerate(names):
        rows = centered(grid(ICONS[n]))
        x0 = S + i * 15 * S
        d.rectangle([x0, S, x0 + 14 * S - 1, S + 14 * S - 1], outline="#5c111c")
        for y, r in enumerate(rows):
            for x, c in enumerate(r):
                if c == "#":
                    d.rectangle([x0 + (x + 1) * S, S + (y + 1) * S, x0 + (x + 2) * S - 1, S + (y + 2) * S - 1], fill="#e6d8b5")
    path = out / "pixel_icons.png"
    sheet.save(path)
    return path


def main() -> int:
    for name, art in ICONS.items():  # проверка до записи: каждый рисунок встаёт ровно по центру
        try:
            centered(grid(art))
        except ValueError as e:
            print(f"{name}: {e}", file=sys.stderr)
            return 1
    write_css()
    write_icon()
    prev = write_preview()
    print(f"{CSS_OUT.relative_to(ROOT)}, превью {prev.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
