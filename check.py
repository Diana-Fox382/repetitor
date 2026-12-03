"""Проверка подключения к модели без окна. Запуск: check.bat (или python check.py)."""
import sys
from pathlib import Path

import core

APP_DIR = Path(__file__).resolve().parent


def main() -> int:
    cfg = core.load_config(APP_DIR / "config.json")
    if core.needs_setup(cfg):
        print("Сначала заполни адрес, ключ и модель: через настройки в окне или в config.json.")
        return 1
    print("Адрес:  ", core.endpoint_url(cfg["base_url"], cfg["api_format"]))
    print("Модель: ", cfg["model"])
    print("Формат: ", cfg["api_format"])
    print("Проверяю…\n")
    r = core.check_connection(cfg)
    if not r["text_ok"]:
        print("✕", r["error"] or "Нет ответа.")
        return 1
    print("✓ Связь есть. Модель ответила:", r["text"])
    if r["image_ok"]:
        print("✓ Картинки видит. Ответ про круг:", r["image"])
        return 0
    if r["error"]:
        print("✕", r["error"])
    else:
        print("? Похоже, картинки модель не видит. Ответ:", r["image"])
    print("Попробуй другую модель или другой формат API (openai / anthropic).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
