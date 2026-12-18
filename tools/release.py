"""Выпуск новой версии репетитора.

    python tools/release.py 1.0.1 "Что изменилось" "Ещё одно изменение"

1. Записывает в version.json номер версии, дату и что нового и делает коммит.
   Это снимок программы, который получат пользователи.
2. Дописывает в version.json номер этого коммита и делает второй коммит.
   Репетиторы у пользователей скачивают ровно тот снимок, даже если потом
   в main появятся незаконченные правки.

После этого остаётся отправить ветку: git push origin main

Если в переменной окружения RELEASE_TRAILER есть текст, он добавляется в конец
сообщений коммитов (например, строки соавторства).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = ROOT / "version.json"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def parse(v: str) -> tuple[int, ...]:
    nums = [int(p) for p in re.findall(r"\d+", v)[:4]]
    return tuple(nums + [0] * (4 - len(nums)))


def write(data: dict) -> None:
    VERSION.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


def commit(message: str) -> None:
    trailer = os.environ.get("RELEASE_TRAILER", "").strip()
    git("add", "version.json")
    git("commit", "-q", "-m", message + ("\n\n" + trailer if trailer else ""))


def _legacy_notes(releases: list[dict]) -> list[str]:
    """Клиенты без истории читают не больше 20 строк по 300 символов."""
    if len(releases) == 1:
        return releases[0]["notes"][:20]
    # Новые выпуски получают максимум места. Старые объединяем в компактные строки.
    slots = min(20, len(releases))
    pos, result = 0, []
    for left in range(slots, 0, -1):
        count = max(1, (len(releases) - pos) // left)
        width = (290 - 3 * (count - 1)) // count
        items = []
        for r in releases[pos:pos + count]:
            text = r["version"] + ": " + (" ".join(" ".join(n.split()) for n in r["notes"]) or "нет описания")
            if len(text) > width:
                cut = text[:width-1]
                text = (cut.rsplit(" ",1)[0] if " " in cut else cut) + "…"
            items.append(text)
        result.append(" · ".join(items))
        pos += count
    return result


def build_manifest(previous: dict, version: str, date: str, notes: list[str]) -> dict:
    """Сохраняет подробную историю и короткий совместимый список для старых сборок."""
    history = previous.get("releases")
    if not isinstance(history, list):
        history = [{k: previous.get(k, default) for k, default in
                    (("version", ""), ("date", ""), ("notes", []))}]
    by_number = {}
    for rec in [*history, {"version": version, "date": date, "notes": notes}]:
        if not isinstance(rec, dict) or not re.fullmatch(r"\d+(\.\d+){1,3}", str(rec.get("version", ""))):
            continue
        num = parse(rec["version"])
        if num > parse(version):
            continue
        ns = rec.get("notes")
        by_number[num] = {"version": rec["version"], "date": rec.get("date", ""),
                          "notes": [n for n in ns if isinstance(n, str) and n.strip()] if isinstance(ns, list) else []}
    releases = [by_number[k] for k in sorted(by_number, reverse=True)]
    return {"version": version, "date": date, "notes": _legacy_notes(releases), "releases": releases}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or not re.fullmatch(r"\d+(\.\d+){1,3}", argv[0]):
        print(__doc__)
        return 2
    version, notes = argv[0], [n.strip() for n in argv[1:] if n.strip()]
    try:
        previous = json.loads(VERSION.read_text("utf-8"))
        if not isinstance(previous, dict):
            previous = {}
    except (OSError, ValueError):
        previous = {}
    current = previous.get("version", "0")
    if parse(version) <= parse(current):
        print(f"Новая версия должна быть больше текущей ({current}).")
        return 1
    if git("status", "--porcelain"):
        print("Сначала закоммить все изменения, потом выпускай версию.")
        return 1
    if previous.get("channel", "stable") != "stable":
        print("Этот скрипт выпускает только обычную версию.")
        return 1
    data = build_manifest(previous, version, datetime.date.today().isoformat(), notes)
    write(data)
    commit(f"Версия {version}")
    data["commit"] = git("rev-parse", "HEAD")
    write(data)
    commit(f"Выпуск {version}: программы скачают коммит {data['commit'][:7]}")
    print(f"Готово: версия {version}, коммит {data['commit'][:7]}. Осталось отправить: git push origin main")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
