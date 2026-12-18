"""Обновления: проверка новой версии на GitHub, скачивание и запуск установщика.

Обычный канал, как и прежде, читает version.json из main. Отдельная копия
может явно выбрать тестовый канал (update_channel.json рядом с программой).
Он читает preview того же проекта и требует помеченный тестовый выпуск
с полным SHA. Архив скачивается по SHA, а не по подвижной ветке preview.

Сами файлы меняет updater.py: репетитор запускает его отдельным процессом
и закрывается, а установщик ждёт закрытия, копирует файлы и запускает
репетитор заново.
"""
from __future__ import annotations

import hashlib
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
CHANNEL_FILE = "update_channel.json"
BRANCHES = {"stable": "main", "preview": "preview"}
STAGING = Path(tempfile.gettempdir()) / "repetitor_update"
IS_WINDOWS = sys.platform == "win32"
UA = {"User-Agent": "repetitor-updater"}
MAX_ZIP = 50 * 1024 * 1024        # архив программы весит сотни килобайт
MAX_UNPACKED = 200 * 1024 * 1024
NEEDED = ("tutor.py", "core.py", "updater.py", "version.json", "ui/index.html")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_VERSION_RE = re.compile(r"[0-9]{1,9}(\.[0-9]{1,9}){1,3}")
_COMPONENT_RE = re.compile(r"[0-9]{1,9}")
_COMMIT_RE = re.compile(r"[0-9a-f]{7,40}")
_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}")


class UpdateError(RuntimeError):
    """Понятная человеку причина, почему обновление не прошло."""


def parse_version(s) -> tuple[int, int, int, int]:
    parts = str(s or "").removeprefix("v").split(".")
    if not 1 <= len(parts) <= 4 or not all(_COMPONENT_RE.fullmatch(p) for p in parts):
        return 0, 0, 0, 0
    nums = [int(p) for p in parts]
    return tuple(nums + [0] * (4 - len(nums)))  # type: ignore[return-value]


def is_newer(remote, local) -> bool:
    return parse_version(remote) > parse_version(local)


def local_info(app_dir: Path = APP_DIR) -> dict:
    try:
        data = json.loads((app_dir / "version.json").read_text("utf-8-sig"))
        if isinstance(data, dict) and _VERSION_RE.fullmatch(str(data.get("version", ""))):
            return data
    except Exception:
        pass
    return {"version": "0.0.0", "notes": []}


def channel_of(app_dir: Path = APP_DIR) -> str:
    """Выбор относится только к этой папке, независимо от скопированного config.json."""
    try:
        data = json.loads((app_dir / CHANNEL_FILE).read_text("utf-8-sig"))
        if isinstance(data, dict) and data.get("channel") == "preview":
            return "preview"
    except (OSError, ValueError):
        pass
    return "stable"


def save_channel(app_dir: Path, channel: str) -> None:
    if channel not in BRANCHES:
        raise UpdateError("Неизвестный канал обновлений.")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=app_dir, encoding="utf-8",
                                         prefix=".repetitor-channel-", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
            json.dump({"channel": channel}, f)
        tmp.replace(app_dir / CHANNEL_FILE)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def staging_for(app_dir: Path) -> Path:
    """Отдельная распаковка для каждой копии: установщики не затрут друг другу файлы."""
    ident = hashlib.sha256(os.fsencode(os.path.normcase(str(app_dir.resolve())))).hexdigest()[:24]
    return STAGING / ident


def repo_of(cfg: dict | None, channel: str = "stable") -> str:
    if channel == "preview":
        return DEFAULT_REPO
    repo = str((cfg or {}).get("update_repo") or "").strip()
    valid = _REPO_RE.fullmatch(repo) and not any(p in (".", "..") for p in repo.split("/"))
    return repo if valid else DEFAULT_REPO


def _notes(raw) -> list[str]:
    raw = [raw] if isinstance(raw, str) else raw
    if not isinstance(raw, list):
        return []
    return [n.strip()[:300] for n in raw[:100] if isinstance(n, str) and n.strip()][:20]


def _releases(raw, latest: str, channel: str) -> list[dict]:
    """Данные заранее входят в манифест выбранного канала; дерево Git не нужно."""
    if not isinstance(raw, list):
        return []
    ceiling = parse_version(latest)
    seen = {}
    for entry in raw[:500]:
        if not isinstance(entry, dict) or entry.get("channel", channel) != channel:
            continue
        version = entry.get("version")
        if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
            continue
        number = parse_version(version)
        if not any(number) or number > ceiling or number in seen:
            continue
        seen[number] = {"version": version, "date": str(entry.get("date") or "")[:20],
                        "notes": _notes(entry.get("notes"))}
    # Если манифест неполный, не притворяемся, будто перечислили последний выпуск.
    if ceiling not in seen:
        return []
    return [seen[number] for number in sorted(seen, reverse=True)]


def clean_manifest(data, channel: str = "stable") -> dict:
    """Проверяет version.json и не принимает манифест соседнего канала."""
    if not isinstance(data, dict) or not _VERSION_RE.fullmatch(str(data.get("version", ""))):
        raise UpdateError("На GitHub лежит непонятный файл версии.")
    if data.get("channel", "stable") != channel:
        raise UpdateError("Этот файл версии относится к другому каналу обновлений.")
    notes = _notes(data.get("notes"))
    releases = _releases(data.get("releases"), str(data["version"]), channel)
    commit = str(data.get("commit") or "").strip().lower()
    if channel == "preview" and not _FULL_SHA_RE.fullmatch(commit):
        raise UpdateError("Тестовый выпуск ещё не готов: в файле версии нет полного SHA коммита.")
    return {"version": str(data["version"]), "date": str(data.get("date") or "")[:20], "notes": notes,
            "commit": commit if _COMMIT_RE.fullmatch(commit) else "", "channel": channel, "releases": releases}


def fetch_manifest(repo: str, timeout: float = 10, get=requests.get, *, channel: str = "stable") -> dict:
    """Сначала через API GitHub, потом через raw, всегда в пределах выбранной ветки."""
    if channel not in BRANCHES:
        raise UpdateError("Неизвестный канал обновлений.")
    ref = BRANCHES[channel]
    sources = [
        (f"https://api.github.com/repos/{repo}/contents/version.json?ref={ref}",
         {"Accept": "application/vnd.github.raw+json"}),
        (f"https://raw.githubusercontent.com/{repo}/{ref}/version.json", {}),
    ]
    errors = []
    for url, headers in sources:
        try:
            r = get(url, headers=dict(UA, **headers), timeout=timeout)
            if r.status_code != 200:
                errors.append(f"{r.status_code}")
                continue
            return clean_manifest(json.loads(r.content.decode("utf-8-sig")), channel)
        except UpdateError:
            raise
        except (requests.RequestException, ValueError) as e:
            errors.append(type(e).__name__)
    if channel == "preview" and errors and all(e == "404" for e in errors):
        raise UpdateError("Тестовый выпуск ещё не опубликован. Попробуй проверить чуть позже.")
    raise UpdateError("Не получилось проверить обновления: GitHub не ответил (" + ", ".join(errors) + ").")


def check(cfg: dict | None, app_dir: Path = APP_DIR, get=requests.get, *, channel: str | None = None) -> dict:
    """Снимок предложения, с привязкой к источнику, а не к будущим настройкам окна."""
    channel = channel if channel is not None else channel_of(app_dir)
    current = local_info(app_dir)["version"]
    repo = repo_of(cfg, channel)
    remote = fetch_manifest(repo, get=get, channel=channel)
    return {"available": is_newer(remote["version"], current), "current": current, "repo": repo, **remote,
            "releases": [r for r in remote.get("releases", []) if is_newer(r["version"], current)]}


def installed_release_notes(result: dict, app_dir: Path = APP_DIR) -> list[dict]:
    """После установки, включая переход со старой копии, не показываем её выпуски."""
    before, after = result.get("from"), result.get("to")
    if not result.get("ok") or not all(isinstance(v, str) and _VERSION_RE.fullmatch(v) for v in (before, after)):
        return []
    local = local_info(app_dir)
    if parse_version(local["version"]) != parse_version(after) or not is_newer(after, before):
        return []
    releases = _releases(local.get("releases"), after, local.get("channel", "stable"))
    return [r for r in releases if is_newer(r["version"], before)]


def archive_urls(repo: str, commit: str | None = None, *, channel: str = "stable") -> list[str]:
    """Preview скачивается только по полному SHA. У старого main остался запасной путь."""
    commit = str(commit or "").strip().lower()
    if channel == "preview" and not _FULL_SHA_RE.fullmatch(commit):
        raise UpdateError("Для тестового выпуска нужен полный SHA коммита.")
    if channel not in BRANCHES:
        raise UpdateError("Неизвестный канал обновлений.")
    ref = commit if _COMMIT_RE.fullmatch(commit) else "refs/heads/main"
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


def unpack(zip_path: Path, staging: Path, expect_version: str | None = None,
           *, channel: str = "stable") -> Path:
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
    inside = local_info(root)
    if inside.get("channel", "stable") != channel:
        raise UpdateError("Архив относится к другому каналу обновлений. Ничего не установлено.")
    if channel == "preview" and inside["version"] != expect_version:
        raise UpdateError(f"В тестовом архиве версия {inside['version']}, а ждали {expect_version}. Ничего не установлено.")
    if channel == "stable" and expect_version is not None and parse_version(inside["version"]) < parse_version(expect_version):
        raise UpdateError(f"В архиве старая версия {inside['version']}, а ждали {expect_version}. "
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
