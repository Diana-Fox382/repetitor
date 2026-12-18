"""Экспорт логотипа приложения в Windows ICO с сохранением старых путей.

Запуск: python tools/make_icons.py [исходный_png]
Без аргумента ICO строятся из сохранённого файла ui/img/repetitor-logo.png.
С исходным PNG сначала создаётся копия 512×512 для шапки и вкладки.
"""
from __future__ import annotations

import argparse
import io
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "ui" / "img" / "repetitor-logo.png"
THEMES = ("classic", "glass", "soft", "soft-mint", "clay", "sis")
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def export(source: Path | None = None) -> None:
    with Image.open(source or SOURCE) as im:
        if im.width != im.height or im.width < 256:
            raise ValueError("Нужен квадратный логотип не меньше 256×256.")
        png = im.convert("RGBA")
    if source is not None:
        png = png.resize((512, 512), Image.Resampling.LANCZOS)
        png.save(SOURCE, format="PNG", optimize=True)
    # Один рисунок для всех тем. Сохраняем имена, на которые уже ссылаются ярлыки.
    frames = [png.resize((s, s), Image.Resampling.LANCZOS) for s in SIZES]
    buffer = io.BytesIO()
    frames[-1].save(buffer, format="ICO", sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
    for theme in THEMES:
        (ROOT / "icons" / f"{theme}.ico").write_bytes(buffer.getvalue())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path)
    export(parser.parse_args().source)
