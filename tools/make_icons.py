"""Рисует значки репетитора в цветах тем: icons/<тема>.ico (16-256 px) и превью tests/out/icons.png.

Запуск из корня репозитория: python tools/make_icons.py
Значок: облачко-реплика со звёздочкой-подсказкой на скруглённом квадрате.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "icons"
M = 1024                      # рисуем крупно, потом уменьшаем: края получаются гладкими
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]

# фон сверху-слева, фон снизу-справа, облачко, звёздочка, особенность темы
THEMES = {
    "classic": ("#f2b9ca", "#b25a77", "#ffffff", "#b25a77", None),
    "glass": ("#dccbff", "#6a43e0", "#ffffff", "#6a43e0", "gloss"),
    "soft": ("#ffb3bd", "#ec5a70", "#ffffff", "#ec5a70", None),
    "soft-mint": ("#c4f0db", "#46a77e", "#ffffff", "#2b7c5e", None),
    "clay": ("#eaa57e", "#b0603c", "#fffaf2", "#c0663f", "stitch"),
}


def rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def gradient(c1: str, c2: str) -> Image.Image:
    """Диагональный переход цвета от верхнего левого угла к нижнему правому."""
    a, b = rgb(c1), rgb(c2)
    small = Image.new("RGB", (64, 64))
    px = small.load()
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return small.resize((M, M), Image.BICUBIC)


def rounded_mask(box, radius) -> Image.Image:
    m = Image.new("L", (M, M), 0)
    ImageDraw.Draw(m).rounded_rectangle(box, radius=radius, fill=255)
    return m


def star(cx, cy, r, inner=0.36, points=4, rot=-math.pi / 2):
    """Звёздочка-искорка: четыре луча с вогнутыми сторонами."""
    pts = []
    for i in range(points * 2):
        ang = rot + i * math.pi / points
        rr = r if i % 2 == 0 else r * inner
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    return pts


def bubble_mask(simple: bool = False) -> Image.Image:
    """Облачко-реплика: скруглённый прямоугольник с хвостиком внизу слева.
    simple: для крошечных размеров облачко крупнее, чтобы его было видно."""
    m = Image.new("L", (M, M), 0)
    d = ImageDraw.Draw(m)
    if simple:
        d.rounded_rectangle((150, 190, 874, 730), radius=170, fill=255)
        d.polygon([(250, 650), (440, 712), (210, 890)], fill=255)
    else:
        d.rounded_rectangle((205, 238, 819, 708), radius=150, fill=255)
        d.polygon([(300, 640), (452, 690), (262, 838)], fill=255)  # хвостик
    return m.filter(ImageFilter.GaussianBlur(1.2))


def draw_master(name: str, simple: bool = False) -> Image.Image:
    """simple: вариант для 16-32 px, без мелких деталей (строчки, второй искорки)."""
    c1, c2, bub, st, extra = THEMES[name]
    if simple and extra == "stitch":
        extra = None
    tile = rounded_mask((16, 16, M - 16, M - 16), 210) if simple else rounded_mask((40, 40, M - 40, M - 40), 230)
    img = Image.new("RGBA", (M, M), (0, 0, 0, 0))
    bg = gradient(c1, c2).convert("RGBA")
    img.paste(bg, (0, 0), tile)

    if extra == "gloss":  # стекло: светлый блик сверху, как у кнопок-пузырей
        gl = Image.new("L", (M, M), 0)
        ImageDraw.Draw(gl).ellipse((120, 70, 900, 520), fill=110)
        gl = ImageChops.multiply(gl.filter(ImageFilter.GaussianBlur(60)), tile)
        img = Image.composite(Image.new("RGBA", (M, M), (255, 255, 255, 255)), img, gl)
    if extra == "stitch":  # войлок: строчка по краю
        sm = Image.new("L", (M, M), 0)
        d = ImageDraw.Draw(sm)
        inset, r = 110, 160
        x0, y0, x1, y1 = inset, inset, M - inset, M - inset
        dash, gap, w = 46, 34, 16
        # прямые участки
        for (ax, ay, bx, by) in ((x0 + r, y0, x1 - r, y0), (x0 + r, y1, x1 - r, y1),
                                 (x0, y0 + r, x0, y1 - r), (x1, y0 + r, x1, y1 - r)):
            length = math.hypot(bx - ax, by - ay)
            t = 0.0
            while t < length:
                e = min(t + dash, length)
                d.line((ax + (bx - ax) * t / length, ay + (by - ay) * t / length,
                        ax + (bx - ax) * e / length, ay + (by - ay) * e / length), fill=150, width=w)
                t += dash + gap
        for (cx, cy, a0) in ((x0 + r, y0 + r, 180), (x1 - r, y0 + r, 270), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90)):
            d.arc((cx - r, cy - r, cx + r, cy + r), a0 + 12, a0 + 38, fill=150, width=w)
            d.arc((cx - r, cy - r, cx + r, cy + r), a0 + 52, a0 + 78, fill=150, width=w)
        img = Image.composite(Image.new("RGBA", (M, M), (255, 250, 238, 255)), img, sm)

    # мягкая тень под облачком
    bm = bubble_mask(simple)
    shadow = bm.filter(ImageFilter.GaussianBlur(26)).point(lambda v: int(v * 0.28))
    shadow = ImageChops.offset(shadow, 0, 22)
    img = Image.composite(Image.new("RGBA", (M, M), (40, 20, 40, 255)), img, ImageChops.multiply(shadow, tile))
    img = Image.composite(Image.new("RGBA", (M, M), rgb(bub) + (255,)), img, bm)

    sm = Image.new("L", (M, M), 0)
    if simple:
        ImageDraw.Draw(sm).polygon(star(512, 460, 205, inner=0.4), fill=255)
    else:
        ImageDraw.Draw(sm).polygon(star(512, 470, 170), fill=255)
        ImageDraw.Draw(sm).polygon(star(690, 340, 58), fill=255)  # маленькая искорка рядом
    sm = ImageChops.multiply(sm.filter(ImageFilter.GaussianBlur(1.2)), bm)
    img = Image.composite(Image.new("RGBA", (M, M), rgb(st) + (255,)), img, sm)
    return img


def small_tweak(img: Image.Image, size: int) -> Image.Image:
    out = img.resize((size, size), Image.LANCZOS)
    if size <= 24:  # на крошечных размерах чуть добавим резкости
        out = out.filter(ImageFilter.UnsharpMask(radius=0.6, percent=60, threshold=0))
    return out


def main() -> int:
    OUT.mkdir(exist_ok=True)
    row = []
    for name in THEMES:
        master, tiny = draw_master(name), draw_master(name, simple=True)
        pick = lambda s: small_tweak(tiny if s <= 32 else master, s)  # noqa: E731
        frames = [pick(s) for s in SIZES]
        big = frames[-1]
        big.save(OUT / f"{name}.ico", format="ICO", sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
        row.append([pick(s) for s in (16, 24, 32, 48, 96, 160)])
        print("icons/" + name + ".ico")
    # превью: все темы, разные размеры, на светлом и тёмном фоне
    cell = 176
    sheet = Image.new("RGBA", (cell * 6, cell * len(row) * 2), (0, 0, 0, 0))
    for half, bgc in enumerate(((242, 240, 236, 255), (32, 30, 34, 255))):
        for r, frames in enumerate(row):
            y0 = (half * len(row) + r) * cell
            ImageDraw.Draw(sheet).rectangle((0, y0, cell * 6, y0 + cell), fill=bgc)
            for c, f in enumerate(frames):
                sheet.alpha_composite(f, (c * cell + (cell - f.width) // 2, y0 + (cell - f.height) // 2))
    prev = ROOT / "tests" / "out"
    prev.mkdir(parents=True, exist_ok=True)
    sheet.save(prev / "icons.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
