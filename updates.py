"""Обновления: проверка новой версии на GitHub, скачивание и запуск установщика.

Версия программы лежит в version.json рядом с ней. Такой же файл лежит в ветке
main на GitHub. Если версия там больше, в окне появляется кнопка «Обновить».
В version.json на GitHub записан ещё и номер коммита выпуска (его ставит
tools/release.py). Архив скачивается ровно по этому коммиту, поэтому правки,
которые появились в main после выпуска, к пользователям не попадают.
Если номера коммита нет, скачивается main целиком.

Сами файлы меняет updater.py: репетитор запускает его отдельным процессом
и закрывается, а установщик ждёт закрытия, копирует файлы и запускает
репетитор заново.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

APP_DIR = Path(__file__).resolve().parent
VERSION_PATH = APP_DIR / "version.json"
RESULT_PATH = APP_DIR / "update_result.json"
DEFAULT_REPO = "Diana-Fox382/repetitor"
STAGING = Path(tempfile.gettempdir()) / "repetitor_update"
IS_WINDOWS = sys.platform == "win32"
UA = {"User-Agent": "repetitor-updater"}
MAX_ZIP = 50 * 1024 * 1024        # архив программы весит сотни килобайт
MAX_UNPACKED = 200 * 1024 * 1024
NEEDED = ("tutor.py", "core.py", "updater.py", "version.json", "ui/index.html")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")


class UpdateError(RuntimeError):
    """Понятная человеку причина, почему обновление не прошло."""


def parse_version(s) -> tuple[int, int, int, int]:
    nums = [int(p) for p in re.findall(r"\d+", str(s or ""))[:4]]
    return tuple(nums + [0] * (4 - len(nums)))  # type: ignore[return-value]


def is_newer(remote, local) -> bool:
    return parse_version(remote) > parse_version(local)


def local_info(app_dir: Path = APP_DIR) -> dict:
    try:
        data = json.loads((app_dir / "version.json").read_text("utf-8-sig"))
        if isinstance(data, dict) and _VERSION_RE.match(str(data.get("version", ""))):
            return data
    except Exception:
        pass
    return {"version": "0.0.0", "notes": []}


def repo_of(cfg: dict | None) -> str:
    repo = str((cfg or {}).get("update_repo") or "").strip()
    return repo if _REPO_RE.match(repo) else DEFAULT_REPO


def clean_manifest(data) -> dict:
    """Проверяет version.json с GitHub и оставляет только нужное."""
    if not isinstance(data, dict) or not _VERSION_RE.match(str(data.get("version", ""))):
        raise UpdateError("На GitHub лежит непонятный файл версии.")
    notes = data.get("notes") or []
    if isinstance(notes, str):
        notes = [notes]
    notes = [str(n).strip()[:300] for n in notes if str(n).strip()][:20]
    commit = str(data.get("commit") or "").strip().lower()
    return {"version": str(data["version"]), "date": str(data.get("date") or "")[:20], "notes": notes,
            "commit": commit if _COMMIT_RE.match(commit) else ""}


def fetch_manifest(repo: str, timeout: float = 10, get=requests.get) -> dict:
    """version.json из ветки main. Сначала через API GitHub, потом через raw: что-то из них да откроется."""
    sources = [
        (f"https://api.github.com/repos/{repo}/contents/version.json?ref=main",
         {"Accept": "application/vnd.github.raw+json"}),
        (f"https://raw.githubusercontent.com/{repo}/main/version.json", {}),
    ]
    errors = []
    for url, headers in sources:
        try:
            r = get(url, headers=dict(UA, **headers), timeout=timeout)
            if r.status_code != 200:
                errors.append(f"{r.status_code}")
                continue
            return clean_manifest(json.loads(r.content.decode("utf-8-sig")))
        except UpdateError:
            raise
        except (requests.RequestException, ValueError) as e:
            errors.append(type(e).__name__)
    raise UpdateError("Не получилось проверить обновления: GitHub не ответил (" + ", ".join(errors) + ").")


def check(cfg: dict | None, app_dir: Path = APP_DIR, get=requests.get) -> dict:
    """Есть ли новая версия. Ответ готов для окна: available, version, notes, current."""
    current = local_info(app_dir)["version"]
    remote = fetch_manifest(repo_of(cfg), get=get)
    return {"available": is_newer(remote["version"], current), "current": current, **remote}


def archive_urls(repo: str, commit: str | None = None) -> list[str]:
    """Архив выпуска: по номеру коммита, а если его нет, то текущий main."""
    commit = str(commit or "").strip().lower()
    ref = commit if _COMMIT_RE.match(commit) else "refs/heads/main"
    return [f"https://codeload.github.com/{repo}/zip/{ref}",
            f"https://github.com/{repo}/archive/{ref}.zip"]


def download(urls: list[str], dest: Path, on_progress=None, should_stop=lambda: False,
             get=requests.get, timeout=(15, 60)) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".part")
    errors = []
    for url in urls:
        try:
            with get(url, headers=UA, stream=True, timeout=timeout) as r:
                if r.status_code != 200:
                    errors.append(f"{r.status_code}")
                    continue
                total = int(r.headers.get("content-length") or 0)
                done = 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(64 * 1024):
                        if should_stop():
                            raise UpdateError("Скачивание остановлено.")
                        if not chunk:
                            continue
                        done += len(chunk)
                        if done > MAX_ZIP:
                            raise UpdateError("Архив обновления подозрительно большой, ставить его не буду.")
                        f.write(chunk)
                        if on_progress:
                            on_progress(done, total)
            part.replace(dest)
            return dest
        except UpdateError:
            part.unlink(missing_ok=True)
            raise
        except (requests.RequestException, OSError) as e:
            errors.append(type(e).__name__)
            part.unlink(missing_ok=True)
    if errors and all(e == "404" for e in errors):
        raise UpdateError("На GitHub не нашлось архива этой версии. Похоже, её ещё не выпустили до конца.")
    raise UpdateError("Не получилось скачать обновление (" + ", ".join(errors) + "). Проверь интернет.")


def unpack(zip_path: Path, staging: Path, expect_version: str | None = None) -> Path:
    """Распаковывает архив и возвращает папку с программой (у архивов GitHub это repetitor-1.2.0)."""
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    root_dir = staging.resolve()
    try:
        with zipfile.ZipFile(zip_path) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise UpdateError("Архив обновления подозрительно большой, ставить его не буду.")
            for info in infos:  # ни один файл не должен выйти за пределы папки распаковки
                target = (staging / info.filename).resolve()
                if target != root_dir and root_dir not in target.parents:
                    raise UpdateError("В архиве обновления странные пути, ставить его не буду.")
            z.extractall(staging)
    except zipfile.BadZipFile:
        raise UpdateError("Архив обновления скачался битым. Попробуй ещё раз.") from None
    roots = [p.parent for p in staging.rglob("tutor.py") if len(p.relative_to(staging).parts) <= 2]
    if len(roots) != 1:
        raise UpdateError("В архиве нет программы репетитора.")
    root = roots[0]
    missing = [n for n in NEEDED if not (root / n).exists()]
    if missing:
        raise UpdateError("В архиве не хватает файлов: " + ", ".join(missing))
    if expect_version is not None:  # версия новее обещанной тоже годится: main успел уйти вперёд
        inside = local_info(root)["version"]
        if parse_version(inside) < parse_version(expect_version):
            raise UpdateError(f"В архиве старая версия {inside}, а ждали {expect_version}. "
                              "Попробуй чуть позже: GitHub ещё обновляет файлы.")
    return root


def interpreters(executable: str = sys.executable) -> tuple[str, str]:
    """(python с окном консоли для установщика, pythonw для перезапуска репетитора)."""
    exe = Path(executable)
    folder = exe.parent
    console = folder / ("python.exe" if IS_WINDOWS else exe.name)
    windowless = folder / ("pythonw.exe" if IS_WINDOWS else exe.name)
    return (str(console if console.exists() else exe), str(windowless if windowless.exists() else exe))


def launch_installer(root: Path, app_dir: Path = APP_DIR, pid: int | None = None,
                     executable: str = sys.executable, popen=subprocess.Popen):
    """Запускает установщик из нового архива. У него своё окно консоли, чтобы было видно, что идёт обновление."""
    console, windowless = interpreters(executable)
    args = [console, str(root / "updater.py"), "--src", str(root), "--dst", str(app_dir),
            "--pid", str(pid or os.getpid()), "--python", console, "--pythonw", windowless]
    flags = 0
    if IS_WINDOWS:
        flags = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP
    return popen(args, cwd=str(app_dir), creationflags=flags, close_fds=True)


def take_result(path: Path = RESULT_PATH) -> dict | None:
    """Что написал установщик после обновления. Читается один раз, при следующем запуске."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text("utf-8"))
    except Exception:
        data = None
    path.unlink(missing_ok=True)
    return data if isinstance(data, dict) else None
