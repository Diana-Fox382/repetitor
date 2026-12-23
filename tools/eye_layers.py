"""Слои живого глазика: режет логотип на карточку, белок, радужку, веко и ресницы.

Запуск из корня репозитория: python tools/eye_layers.py [картинка]
Картинка это логотип, по умолчанию ui/img/repetitor-logo.png; с оригинала покрупнее края выходят чище.
Пишет ui/img/eye.png. Нужен numpy, самой программе он для глазика не нужен.

Контуры сняты с логотипа вручную, в его точках (512x512). Если логотип нарисуют заново, их надо снять снова.
Кривые век и место каждого слоя лежат в eye_art.py: ими пользуется и сама программа.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import eye_art as art  # noqa: E402

FINE = 3  # во столько раз крупнее рисуются маски
IRIS = (253.5, 242.0, 76.5)  # середина и радиус радужки

# светлая кайма верхнего века без ресниц (низ каймы это art.UP)
RIM = [(85, 326), (92, 309), (97.5, 300), (104, 288.5), (111.5, 275.5), (122.5, 257), (130, 248), (141, 238.5),
       (152, 231), (163, 225.5), (173, 218), (180, 211.5), (185, 208.6), (191, 207), (200, 203), (210, 199),
       (220, 196), (230, 194.3), (240, 193.6), (250, 193.4), (260, 193.6), (270, 194.4), (280, 195.8), (290, 198),
       (300, 201.3), (310, 205.3), (320, 210.3), (330, 215.8), (340, 221), (350, 226.5), (360, 232.5), (371, 240),
       (377, 248)]
# волоски, которые свисают на сам глаз: ездят вместе с каймой
HANG = [[(230, 196), (234, 196), (230.6, 202), (226, 206.4), (221, 209.8), (226.6, 203.4)],
        [(231, 197), (222, 203.4), (216, 205.6), (224, 204.4), (231.6, 200.4)],
        [(247, 195), (251.5, 195), (249, 202), (245.6, 208), (239.2, 215.6), (243.8, 207), (246, 201.4)],
        [(283.6, 198), (286.8, 199), (284.6, 204.6), (280.4, 210.6), (275.6, 214.6), (268, 218.6), (274.4, 213.4),
         (279.6, 208.4), (282.8, 203)],
        [(177, 219), (180.6, 216), (177.2, 223.4), (172.6, 229.6), (168.4, 234.6), (171.8, 228.4)],
        [(168, 227), (170.4, 227), (165.6, 236.4), (160.4, 244.6), (153.4, 252.4), (159.4, 244), (164, 235)],
        [(320, 214), (325, 217), (320.8, 221.4), (316, 224.6), (308.8, 228.2), (315.4, 223.6), (319.4, 219.4)]]
# ресницы слева направо, каждая отдельно: при моргании она опускается вокруг своего корня
LASHES = {
    "a": [(122.5, 257), (117, 261), (108, 264), (100, 265), (91, 263.6), (83, 260.4), (76.3, 256.8), (85, 259.6),
          (95, 261), (105, 260.4), (114, 257.6), (120, 254.5), (126.5, 250), (131, 252), (126, 260)],
    "b": [(133, 245), (139.6, 239), (131.5, 240), (124, 238.6), (115.9, 235), (109, 229.5), (102.4, 218.5),
          (107, 224.5), (113, 230), (120, 234.2), (127.7, 235), (137, 234.4), (146, 232.8), (152, 236), (142, 246)],
    "c": [(146, 232.8), (136.5, 228.6), (129.6, 222), (124, 214), (119.6, 205), (116.4, 196), (115.6, 185.5),
          (118, 193.5), (121.4, 202), (126.5, 210.4), (133, 216.8), (141, 221.2), (149.6, 223.8), (156, 224.3),
          (166, 227), (156, 236)],
    "d": [(156, 224.3), (154, 220.6), (146.3, 214.6), (139.6, 207), (134.3, 198.4), (141.8, 205.8), (149.3, 213),
          (156.6, 218), (163, 220.6), (170, 220.5), (172, 226), (160, 231)],
    "e": [(170, 220.5), (176, 212.5), (180.6, 204.5), (182.2, 196.9), (182, 188), (180.6, 179), (178, 171.4),
          (173.6, 163.4), (169.6, 157.2), (166.6, 152), (172.2, 156.6), (178, 162.7), (182.2, 169.6), (185.2, 177.4),
          (186.3, 187.4), (186.5, 196), (184.6, 207.6), (182.4, 214.4), (184, 217), (172, 228)],
    "f": [(191, 208.6), (200, 204.3), (210, 199.2), (220, 194.2), (230, 189.8), (237.3, 183.4), (242.6, 176.6),
          (246.2, 168), (248, 159), (248, 150.5), (246.4, 142.2), (243.2, 135.2), (240, 128.6), (248.3, 136.6),
          (251.6, 145.2), (254.3, 154.8), (255.6, 166.6), (254.6, 178), (252.6, 189), (251.4, 195.6), (250, 198.5),
          (230, 200), (200, 207)],
    "g": [(251.4, 195.6), (262.5, 194.6), (268.7, 190.6), (275, 186.2), (280.8, 180.4), (285.7, 174.4),
          (290.3, 166.4), (293.3, 158.6), (295, 150), (295.6, 140), (296.4, 133), (298, 145), (298.6, 155),
          (297.6, 166.8), (295.6, 176.2), (292.2, 185.2), (288.6, 191.6), (290, 201), (262, 198)],
    "h": [(288.6, 191.6), (295, 190.6), (301, 187.6), (306, 183), (310.3, 178), (312.7, 173.4), (315.3, 169),
          (312.6, 178.8), (308.6, 184.4), (304.2, 189.6), (298, 193.6), (291, 195.6), (290, 201), (284, 199)],
    "i": [(291, 195.6), (296, 195.6), (306, 193.6), (315, 190), (322.3, 185.5), (328.4, 180), (332.7, 174.6),
          (335.6, 167.6), (337.3, 162), (336.2, 172.2), (332.4, 180.4), (328, 186.5), (321.4, 192.3), (313.9, 196.1),
          (305, 198.6), (296, 199), (296, 204), (288, 201)],
    "j": [(296, 199), (306, 201.2), (315, 202.9), (325, 202.5), (333.5, 200.5), (341.6, 197), (349.6, 190.5),
          (356.4, 183.5), (361.4, 177.6), (364.6, 170.6), (366.4, 163.4), (365.4, 153), (368.4, 161), (368.2, 167.6),
          (366.2, 176.2), (363.6, 184), (360.6, 192.8), (356.2, 201.3), (350.6, 209.4), (342.4, 218.2), (342, 227),
          (320, 215), (300, 205.8)],
    "k": [(342.4, 218.2), (350, 220.5), (360, 222), (370, 222.4), (380, 222), (390, 220), (397.3, 217.5),
          (403.4, 213.6), (409.6, 207), (415, 199.4), (405.4, 216), (399, 220.5), (392.7, 223.6), (385.2, 226.6),
          (391, 227.4), (398.6, 225.5), (404.8, 222.5), (411, 216.6), (406.2, 223.6), (400.2, 227.6), (392.6, 229.6),
          (382.5, 229.7), (372, 230), (362.5, 229), (356, 236), (340, 226.6)],
    "m": [(362.5, 229), (371, 232), (380, 234.5), (390, 236), (400, 236.4), (410, 235.5), (419.8, 233.2),
          (429.7, 228.5), (438.4, 222), (444.6, 216.6), (434, 229.2), (422.8, 236.5), (411.3, 241.6), (400, 244.6),
          (390, 245.6), (380, 244.6), (370, 242.5), (360, 238.6), (350, 233.6), (350, 226)],
}


def fill(img: np.ndarray, known: np.ndarray) -> np.ndarray:
    """Закрасить неизвестное (known = 0) плавным продолжением соседей: уменьшаем вдвое, пока дыры не закроются,
    и возвращаемся обратно."""
    h, w = known.shape
    if min(h, w) <= 2 or known.min() >= .999:
        mean = (img * known[..., None]).sum((0, 1)) / max(1e-6, known.sum())
        return img * known[..., None] + mean * (1 - known[..., None])
    hh, ww = (h + 1) // 2 * 2, (w + 1) // 2 * 2
    pi, pk = np.zeros((hh, ww, 3), "float32"), np.zeros((hh, ww), "float32")
    pi[:h, :w], pk[:h, :w] = img * known[..., None], known

    def halves(a):
        return a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]
    si, sk = halves(pi), halves(pk)
    low = fill(si / np.maximum(sk, 1e-6)[..., None], np.minimum(1, sk))
    up = np.stack([np.asarray(Image.fromarray(low[..., c]).resize((ww, hh), Image.BICUBIC)) for c in range(3)], -1)
    return img * known[..., None] + up[:h, :w] * (1 - known[..., None])


class Source:
    """Логотип и маски в его собственном размере."""

    def __init__(self, path: Path):
        im = Image.open(path).convert("RGBA")
        self.n, self.k = im.width, im.width / 512
        px = np.asarray(im).astype("float32")
        self.rgb = px[..., :3]
        # по краю карточки в файле мелкая полупрозрачная грязь: оставляем только ровный край
        solid = Image.fromarray(((px[..., 3] > 127) * 255).astype("uint8"))
        solid = solid.filter(ImageFilter.MedianFilter(9)).filter(ImageFilter.GaussianBlur(.5 * self.k))
        self.alpha = np.asarray(solid).astype("float32") / 255
        axis = (np.arange(self.n) + .5) / self.k
        self.x, self.y = np.meshgrid(axis, axis)
        self.up, self.low, self.crease = (np.interp(axis, *zip(*art.graph(c))) for c in (art.UP, art.LOW, art.CREASE))

    def mask(self, polygons: list, grow: float = 0.0) -> np.ndarray:
        q = self.k * FINE
        im = Image.new("L", (self.n * FINE, self.n * FINE))
        d = ImageDraw.Draw(im)
        for p in polygons:
            pts = [(x * q, y * q) for x, y in p]
            d.polygon(pts, fill=255)
            if grow:
                d.line(pts + pts[:1], fill=255, width=max(1, int(grow * q * 2)), joint="curve")
        return np.asarray(im.resize((self.n, self.n), Image.BOX)).astype("float32") / 255

    def cut(self, name: str, rgb: np.ndarray, alpha: np.ndarray) -> Image.Image:
        _, _, x0, y0, x1, y1 = art.LAYERS[name]
        px = np.dstack([rgb.clip(0, 255), (alpha * 255).clip(0, 255)]).astype("uint8")
        size = round((x1 - x0) * art.ATLAS), round((y1 - y0) * art.ATLAS)
        return Image.fromarray(px).resize(size, Image.LANCZOS, box=tuple(v * self.k for v in (x0, y0, x1, y1)))


def layers(s: Source) -> dict:
    up, low, crease = art.UP, art.LOW, art.CREASE
    lashes = list(LASHES.values())
    rim = RIM + up[::-1]
    front = s.mask(lashes + [rim] + HANG, 1.1)         # всё, что лежит поверх глаза и века
    eye, skin = s.mask([up + low[::-1][1:]]), s.mask([crease + up[::-1]])
    far = np.hypot(s.x - IRIS[0], s.y - IRIS[1])

    def known(*conds):
        return np.logical_and.reduce(conds).astype("float32")
    out = {}
    # карточка: ресницы убраны, в глазу прорезь
    card = fill(s.rgb, known(front < .02, s.alpha > .99, skin < .02, eye < .02))
    out["card"] = s.cut("card", card, s.alpha * (1 - eye))
    # белок целиком, как будто радужки нет
    white = fill(s.rgb, known(eye > .98, far > IRIS[2] + 2.2, front < .02))
    out["white"] = s.cut("white", white, np.ones_like(eye))
    # радужка: её верх закрыт веком, продолжаем тёмным
    iris = fill(s.rgb, known(eye > .98, far < IRIS[2] - .3, front < .02, s.y > s.up + 4))
    out["iris"] = s.cut("iris", iris, np.clip((IRIS[2] + .4 - far) / 1.6, 0, 1))
    out["lid"] = s.cut("lid", eyelid(s, skin, s.mask(lashes + [rim], 2.2)), np.clip(skin + eye, 0, 1))
    out["rim"] = s.cut("rim", s.rgb, np.maximum(s.mask([rim], .4), s.mask(HANG, .3)))
    for name, p in LASHES.items():
        out[name] = s.cut(name, s.rgb, s.mask([p], .3))
    return out


def eyelid(s: Source, skin: np.ndarray, front: np.ndarray) -> np.ndarray:
    """Веко на весь закрытый глаз: сверху настоящая кожа с логотипа, ниже её гладкое продолжение."""
    ok = ((skin > .98) & (front < .02)).astype("float32")
    n = ok.sum(0)
    tone = (s.rgb * ok[..., None]).sum(0) / np.maximum(n, 1)[:, None]
    good, ix = n > 6 * s.k, np.arange(s.n)
    reach = int(106 * s.k)
    bell = np.exp(-.5 * (np.arange(-reach, reach + 1) / (32 * s.k)) ** 2)
    tone = np.stack([np.convolve(np.pad(np.interp(ix, ix[good], tone[good, c]), reach, "edge"), bell / bell.sum(),
                                 "valid") for c in range(3)], -1)
    down = np.clip((s.y - s.crease) / np.maximum(s.low - s.crease, 1), 0, 1)
    light = np.interp(down, [0, .1, .32, .62, .86, 1], [.8, .93, 1.02, .95, .8, .64])
    shine = np.exp(-(((s.x - 226) / 74) ** 2 + ((s.y - 214) / 34) ** 2)) * 20
    smooth = tone[None] * light[..., None] + shine[..., None] * np.array([1, .9, .86])
    span = s.up - s.crease
    t = np.clip((s.y - s.crease - span * .25) / np.maximum(1, span * .75), 0, 1)[..., None]
    t = t * t * (3 - 2 * t)
    return fill(s.rgb, ok) * (1 - t) + smooth * t


def main() -> int:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "ui" / "img" / "repetitor-logo.png"
    sheet = Image.new("RGBA", art.SHEET)
    for name, im in layers(Source(src)).items():
        x, y = art.LAYERS[name][:2]
        if x + im.width > sheet.width or y + im.height > sheet.height:
            raise SystemExit(f"Слой {name} не помещается на лист.")
        sheet.paste(im, (x, y))
    sheet.save(art.EYE_PNG, optimize=True)
    print(art.EYE_PNG, sheet.size, f"{art.EYE_PNG.stat().st_size // 1024} КБ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
