"""Бабочка логотипа: собирает из анимации всё, что нужно программе.

Запуск из корня репозитория: python tools/butterfly.py Luna-512.webp
Анимация это один взмах по кругу: первый кадр с раскрытыми крыльями, дальше они складываются и раскрываются снова.
Из неё получаются:
- ui/img/butterfly.webp: лист с положениями крыльев, от раскрытых до сложенных (половина взмаха: обратно те же кадры
  идут задом наперёд). По нему бабочка машет и в шапке окна, и поверх экрана, когда ей надо, а не по кругу;
- ui/img/repetitor-logo.png: неподвижный логотип, и из него значки Windows (make_icons.py).
Самой программе этот файл не нужен. Размеры листа записаны в eye_art.py и ui/butterfly.js.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageSequence

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import eye_art as art  # noqa: E402
import make_icons  # noqa: E402

LOGO = ROOT / "ui" / "img" / "repetitor-logo.png"


def wide(frame: Image.Image) -> int:
    """Ширина размаха: по ней видно, насколько крылья сложены."""
    box = frame.getchannel("A").point(lambda v: 255 if v > 60 else 0).getbbox()
    return box[2] - box[0]


def positions(frames: list) -> list:
    """Кадры, в которых крылья складываются одинаковыми шагами."""
    spans = [wide(f) for f in frames]
    last = spans.index(min(spans))
    want = [spans[0] + (spans[last] - spans[0]) * i / (art.STEPS - 1) for i in range(art.STEPS)]
    pick = [min(range(last + 1), key=lambda k: abs(spans[k] - v)) for v in want]
    if len(set(pick)) != art.STEPS:
        raise SystemExit("В анимации мало кадров: для каждого положения крыльев нужен свой.")
    return [frames[k] for k in pick]


def main(argv: list) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    with Image.open(argv[0]) as src:
        if src.size != (512, 512):
            raise SystemExit("Нужна анимация 512x512.")
        frames = [f.convert("RGBA") for f in ImageSequence.Iterator(src)]
    (w, h), cols = art.CELL, art.COLS
    sheet = Image.new("RGBA", (w * cols, h * -(-art.STEPS // cols)))
    for i, f in enumerate(positions(frames)):
        sheet.paste(f.resize(art.CELL, Image.LANCZOS, box=art.CROP), (i % cols * w, i // cols * h))
    sheet.save(art.WINGS_IMG, "WEBP", quality=86, alpha_quality=100, method=6)
    # логотип: первый кадр, у которого середина и ширина те же, что у ячейки листа, поэтому они совпадают точка в точку
    x0, y0, x1, y1 = art.CROP
    more = (x1 - x0 - (y1 - y0)) / 2
    frames[0].resize((512, 512), Image.LANCZOS, box=(x0, y0 - more, x1, y1 + more)).save(LOGO, "PNG", optimize=True)
    make_icons.export()
    for p in (art.WINGS_IMG, LOGO):
        print(p.relative_to(ROOT), Image.open(p).size, f"{p.stat().st_size // 1024} КБ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
