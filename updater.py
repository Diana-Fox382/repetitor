"""Установщик обновления репетитора.

Его запускает сам репетитор (кнопка «Обновить») отдельным процессом и сразу
закрывается. Установщик:
1. ждёт, пока окно репетитора закроется;
2. копирует новые файлы поверх старых, а старые складывает в .update_backup,
   чтобы при любой ошибке вернуть всё как было. Настройки и ключи (config.json,
   state.json), историю разговоров, журналы оценок, счётчик расходов, библиотеки
   (.venv), модели и голоса не трогает;
3. если поменялся список библиотек requirements.txt, доустанавливает их;
4. снова запускает репетитор и пишет update_result.json, чтобы окно
   показало, что обновление прошло.

Только стандартная библиотека Python: установщику не нужны пакеты, которые он может обновлять.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

KEEP = {"config.json", "state.json", "usage.json", "cleanup_log.jsonl", "tutor.log", "console.log",
        "update.log", "update_result.json", "update_channel.json", "instance.json", "instance.lock", "relocations.json",
        "pomodoro.json", "glossary.json"}
SKIP_DIRS = {".git", ".github", ".venv", "tests", "tools", "models", "history", "journals", "swipe", "__pycache__",
             ".update_backup"}
SKIP_FILES = {".gitignore", ".gitattributes"}
IS_WINDOWS = sys.platform == "win32"
LOG: Path | None = None


def say(msg: str) -> None:
    print(msg, flush=True)
    if LOG is not None:
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except OSError:
            pass


def version_of(folder: Path) -> str:
    try:
        return str(json.loads((folder / "version.json").read_text("utf-8-sig")).get("version") or "?")
    except Exception:
        return "?"


def wait_pid(pid: int, timeout: float = 60) -> bool:
    """Ждёт, пока процесс репетитора закончится. True, если закончился."""
    if not pid or pid == os.getpid():
        return True
    if IS_WINDOWS:
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return True  # процесса уже нет
        try:
            return k32.WaitForSingleObject(handle, int(timeout * 1000)) == 0
        finally:
            k32.CloseHandle(handle)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.2)
    return False


def plan(src: Path) -> list[Path]:
    """Какие файлы из нового архива ставить (пути относительно папки программы)."""
    out = []
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        if rel.parts[0] in SKIP_DIRS or "__pycache__" in rel.parts:
            continue
        if rel.name in SKIP_FILES or (len(rel.parts) == 1 and rel.name in KEEP):
            continue
        if rel.parts[0] == "voices" and rel.name.lower() != "readme.txt":
            continue  # голоса пользователя не трогаем
        out.append(rel)
    return out


def copy_with_retry(a: Path, b: Path, tries: int = 20) -> None:
    """Антивирус или проводник могут ненадолго держать файл: пробуем ещё раз."""
    for i in range(tries):
        try:
            shutil.copy2(a, b)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.5)


def install(src: Path, dst: Path, backup: Path) -> list[Path]:
    files = plan(src)
    shutil.rmtree(backup, ignore_errors=True)
    copied: list[Path] = []
    try:
        for rel in files:
            target = dst / rel
            if target.exists():
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup / rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_with_retry(src / rel, target)
            copied.append(rel)
    except Exception:
        rollback(copied, dst, backup)
        raise
    return copied


def rollback(copied: list[Path], dst: Path, backup: Path) -> None:
    say("Возвращаю прежнюю версию…")
    for rel in reversed(copied):
        try:
            old = backup / rel
            if old.exists():
                copy_with_retry(old, dst / rel)
            else:
                (dst / rel).unlink(missing_ok=True)  # этого файла раньше не было
        except Exception:
            say(f"Не получилось вернуть {rel}: {traceback.format_exc(limit=1).strip()}")


def pip_install(python: str, dst: Path, run=subprocess.run) -> bool:
    say("Список библиотек поменялся, доустанавливаю их. Это может занять минуту…")
    r = run([python, "-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt"],
            cwd=str(dst))
    return r.returncode == 0


def restart(pythonw: str, dst: Path, popen=subprocess.Popen) -> None:
    flags = 0
    if IS_WINDOWS:
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    popen([pythonw, str(dst / "tutor.py")], cwd=str(dst), creationflags=flags, close_fds=True)


def read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def update(src: Path, dst: Path, pid: int, python: str, pythonw: str,
           run=subprocess.run, popen=subprocess.Popen, wait=wait_pid) -> bool:
    if not (src / "tutor.py").is_file() or not (src / "version.json").is_file():
        raise RuntimeError(f"в папке обновления нет программы: {src}")
    if not (dst / "tutor.py").is_file():
        raise RuntimeError(f"в папке {dst} нет репетитора, ставить некуда")
    old_version, new_version = version_of(dst), version_of(src)
    say(f"Обновляю репетитор: {old_version} → {new_version}.")
    say("Жду, пока окно репетитора закроется…")
    if not wait(pid):
        say("Окно репетитора всё ещё открыто. Закрой его, и обновление продолжится.")
        if not wait(pid, 600):
            raise RuntimeError("репетитор так и не закрылся")
    time.sleep(0.5)  # дать Windows отпустить файлы
    backup = dst / ".update_backup"
    req_changed = read(src / "requirements.txt") != read(dst / "requirements.txt")
    voice_changed = read(src / "requirements-voice.txt") != read(dst / "requirements-voice.txt")
    say("Копирую новые файлы…")
    copied = install(src, dst, backup)
    say(f"Готово, файлов: {len(copied)}.")
    note = ""
    if req_changed and not pip_install(python, dst, run=run):
        rollback(copied, dst, backup)
        raise RuntimeError("не получилось установить новые библиотеки, поэтому осталась прежняя версия")
    if voice_changed and (dst / ".venv" / "Lib" / "site-packages" / "torch").exists():
        note = "Для голоса вышли новые библиотеки: закрой репетитор и запусти install_voice.bat."
    (dst / "update_result.json").write_text(json.dumps(
        {"ok": True, "from": old_version, "to": new_version, "note": note}, ensure_ascii=False), "utf-8")
    say("Запускаю репетитор…")
    restart(pythonw, dst, popen=popen)
    return True


def main(argv=None) -> int:
    global LOG
    ap = argparse.ArgumentParser(description="Установка обновления репетитора")
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--pid", type=int, default=0)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--pythonw", default=sys.executable)
    ap.add_argument("--no-pause", action="store_true")
    a = ap.parse_args(argv)
    src, dst = Path(a.src).resolve(), Path(a.dst).resolve()
    LOG = dst / "update.log"
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("Обновление репетитора")
        except Exception:
            pass
    try:
        update(src, dst, a.pid, a.python, a.pythonw)
        say("Обновление готово. Это окно закроется само.")
        # распакованный архив больше не нужен (он лежит во временной папке Windows)
        staging = src.parent.parent if src.parent.name == "unpacked" else src
        shutil.rmtree(staging, ignore_errors=True)
        time.sleep(1.5)
        return 0
    except Exception as e:
        say("Обновление не получилось: " + str(e))
        say(traceback.format_exc())
        try:  # чтобы не остаться совсем без репетитора, запускаем ту версию, что есть
            restart(a.pythonw, dst)
        except Exception:
            pass
        if not a.no_pause:
            try:
                input("Нажми Enter, чтобы закрыть это окно. Подробности в файле update.log.")
            except EOFError:
                pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
