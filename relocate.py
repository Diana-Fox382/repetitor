"""Перенос со ссылкой (как FreeMove): папка программы или кэша переезжает на HDD, а на старом месте
остаётся точка соединения (как mklink /J). Windows и программа находят всё по старому адресу: ничего
не надо переустанавливать, ярлыки, настройки и обновления остаются как были.

Порядок и страховка:
1. Проверка: место разрешено, папка настоящая (не ссылка) и внутри нет ссылок, программа закрыта,
   на HDD хватает места.
2. Копия на HDD, по каждому файлу контрольная сумма.
3. Сверка: копия перечитывается с HDD и сравнивается файл за файлом.
4. Оригинал переименовывается, на его месте ссылка на копию.
5. Человек запускает программу и нажимает «Работает» или «Не работает, верни как было».
6. «Работает» и подтверждение: старая копия на SSD удаляется насовсем (так решила Диана: страховка
   здесь сама проверенная копия на HDD). «Не работает»: ссылка убирается, оригинал возвращается на место,
   копия на HDD удаляется.
7. Потом «Вернуть на SSD»: обратный перенос с той же сверкой.

Каждый шаг записывается в relocations.json до и после действия. Если компьютер выключится посреди
переноса, recover() по записи и по тому, что на диске, вернёт всё в целое состояние.
ИИ сюда доступа не имеет: переносит только код и только по кнопке с подтверждением.

Этап 5в: папки программ в Program Files. Копирует и сверяет сама программа (читать Program Files можно
и так), а переименовать папку, сделать ссылку и удалить старую копию там может только администратор.
Эти шаги (OPS) делает маленький помощник relohelper.py, которого Windows запускает после своего окна
«Разрешить этому приложению вносить изменения?». Помощник не верит заданию: место, права папок,
список установленных программ и служб он узнаёт сам (admin_check). Шаги одни и те же для обоих
случаев: без прав администратора их выполняет сама программа.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
CHUNK = 4 * 1024 * 1024
SPACE_MARGIN = 512 * 1024 ** 2   # запас места на HDD сверх размера папки
OLD_SUFFIX = ".перенос-"        # «CapCut.перенос-ab12cd»: оригинал до подтверждения
BACK_SUFFIX = ".возврат-"       # временная папка при возврате на SSD
ACTIVE = ("copying", "verifying", "linking", "deleting", "unlinking", "returning", "swapping", "cleaning")
FINAL = ("done", "failed", "cancelled", "rolled_back", "returned", "stale")
# «repair»: папка программы не на месте или шаг не доделан; что доделать, в поле fix (кнопка «Починить»)
# папки профиля, которые переносят иначе (Windows сама, вкладка «Расположение») или трогать нельзя
PROFILE_SKIP = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive", "Saved Games",
                "Contacts", "Favorites", "Links", "Searches", "3D Objects",
                os.path.join("AppData", "Local", "Temp"), os.path.join("AppData", "Local", "Microsoft"),
                os.path.join("AppData", "Roaming", "Microsoft"), os.path.join("AppData", "Local", "Packages"))
ONE_C_EXT = (".1cd", ".dt", ".cf", ".cfu", ".cfe", ".cfl", ".epf", ".erf", ".v8i")  # как safety.ONE_C_EXT
ONE_C_NAMES = {"1cestart.cfg", "1cv8log"}
# в Program Files: части Windows и общее для многих программ (сюда же всё, что начинается с «Windows»)
PF_SKIP = {"common files", "microsoft", "microsoft office", "microsoft onedrive", "internet explorer",
           "microsoft update health tools", "reference assemblies", "dotnet", "msbuild", "uninstall information",
           "packagemanagement", "microsoft.net", "modifiablewindowsapps"}
# в корне системного диска: Windows, профили и служебное (сюда же всё, что начинается с «$»)
SYSTEM_SKIP = {"windows", "windows.old", "programdata", "users", "documents and settings", "recovery", "boot", "efi",
               "config.msi", "perflogs", "system volume information", "msocache", "onedrivetemp", "intel", "amd",
               "nvidia", "drivers", "inetpub", "esd", "swsetup"}
# кому можно менять папку, чтобы она считалась защищённой: администраторы, система, TrustedInstaller
ADMIN_SIDS = {"S-1-5-32-544", "S-1-5-18", "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"}
WRITE_MASK = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x40000000 | 0x10000000
OP_ARGS = {"link": ("src", "old", "dst"), "unlink": ("src", "old"), "delete_old": ("src", "old", "dst"),
           "return": ("src", "back", "dst"), "drop_back": ("src", "back"), "swap_finish": ("src", "back")}
FIX_TEXT = {"unlink": "папка программы осталась рядом под временным именем, программа сейчас не запустится",
            "delete_old": "старая копия на SSD удалилась не до конца",
            "drop_back": "рядом с программой осталась недокопированная временная папка",
            "swap_finish": "возврат на SSD остановился посреди замены, программа сейчас не запустится"}


class Cancelled(Exception):
    pass


class RelocError(Exception):
    pass


class Declined(RelocError):
    """Права администратора не дали (окно Windows закрыли или нажали «Нет»): ничего не изменилось."""


class _NeedAdmin(Exception):
    pass


def _noprog(step, done, total, files):
    pass


def lp(path: str) -> str:
    """Длинный путь в Windows: с приставкой \\\\?\\ функции не упираются в 260 знаков."""
    if IS_WINDOWS and not path.startswith("\\\\?\\") and len(path) > 200:
        return "\\\\?\\" + os.path.abspath(path)
    return path


def norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(p))).rstrip("\\/")


def inside(path: str, folder: str) -> bool:
    p, f = norm(path), norm(folder)
    return p == f or p.startswith(f + os.sep)


def safe_name(name: str) -> str:
    n = re.sub(r'[\\/:*?"<>|]+', " ", name or "").strip(" .")
    return n[:80] or "Папка"


# ------------------------------------------------------------------ ссылки
class WinLinker:
    """Точки соединения Windows. Создание не требует прав администратора, нужна только запись в папку."""

    def make(self, link: str, target: str) -> None:
        try:
            import _winapi
            _winapi.CreateJunction(target, link)
        except (ImportError, AttributeError, OSError) as e:
            import subprocess
            r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True, timeout=30,
                               creationflags=0x08000000)
            if r.returncode != 0 or not os.path.isdir(link):
                raise OSError(f"Ссылка не создалась: {e}")

    def is_link(self, path: str) -> bool:
        try:
            st = os.lstat(path)
        except OSError:
            return False
        return bool(getattr(st, "st_file_attributes", 0) & 0x400) or stat.S_ISLNK(st.st_mode)

    def target(self, path: str) -> str:
        t = os.readlink(path)
        for pre in ("\\\\?\\", "\\??\\"):
            if t.startswith(pre):
                return t[len(pre):]
        return t

    def remove(self, link: str) -> None:
        if not self.is_link(link):
            raise RelocError("Там уже не ссылка: убирать её нельзя.")
        os.rmdir(link)  # убирает только ссылку, папку, на которую она указывает, не трогает


class PosixLinker:
    """Для проверок вне Windows: символьная ссылка ведёт себя так же."""

    def make(self, link: str, target: str) -> None:
        os.symlink(target, link, target_is_directory=True)

    def is_link(self, path: str) -> bool:
        return os.path.islink(path)

    def target(self, path: str) -> str:
        return os.readlink(path)

    def remove(self, link: str) -> None:
        if not os.path.islink(link):
            raise RelocError("Там уже не ссылка: убирать её нельзя.")
        os.unlink(link)


# ------------------------------------------------------------------ запущенные программы
def running_in(folder: str) -> list[str]:
    """Какие запущенные программы стартовали из этой папки (имена .exe). Без прав администратора видно
    почти все; чего не видно, того копия всё равно не возьмёт: занятый файл остановит перенос."""
    if not IS_WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes
    psapi, k32 = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    arr = (wintypes.DWORD * 4096)()
    got = wintypes.DWORD()
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
        return []
    names = []
    for pid in arr[:got.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) and inside(buf.value, folder):
                names.append(os.path.basename(buf.value))
        finally:
            k32.CloseHandle(h)
    return sorted(set(names))


# ------------------------------------------------------------------ где можно
def place_ok(src: str, profile: str, own: str, known: list[str] | None = None) -> tuple[bool, str]:
    """Можно ли переносить эту папку в этом этапе: только папки в профиле пользователя, кроме его
    известных папок (их переносит сама Windows), служебных и самого Репетитора."""
    if not src or not profile:
        return False, "Неизвестно, где лежит программа."
    if not inside(src, profile) or norm(src) == norm(profile):
        return False, "Перенос со ссылкой пока только для папок в профиле пользователя."
    rel = os.path.relpath(norm(src), norm(profile))
    for skip in PROFILE_SKIP:
        if inside(os.path.join(profile, rel), os.path.join(profile, skip)):
            return False, "Эту папку переносят иначе (свойства → «Расположение») или не трогают вовсе."
    for k in known or []:
        if k and inside(src, k):
            return False, "Эта папка внутри папки пользователя: её переносят через свойства → «Расположение»."
    if own and (inside(src, own) or inside(own, src)):
        return False, "Это папка самого Репетитора."
    return True, ""


def one_c_name(path: str) -> bool:
    """Папка 1С по имени (платформа «1cv8», «1C»): файлы 1С Репетитор не трогает."""
    return any(x.lower() in ("1c", "1с") or x.lower().startswith(("1cv", "1сv"))
               for x in re.split(r"[\\/]+", path or "") if x)


def scan(path: str, linker, stop=None) -> dict:
    """Размер, число файлов, есть ли внутри ссылки (с ними не переносим: непонятно, что копировать)
    и файлы 1С (базы, выгрузки, конфигурации: их не переносим никогда)."""
    size = files = dirs = 0
    links: list[str] = []
    onec: list[str] = []
    stack = [path]
    while stack:
        if stop is not None and stop.is_set():
            raise Cancelled()
        d = stack.pop()
        with os.scandir(lp(d)) as it:
            for e in it:
                full = os.path.join(d, e.name)
                if linker.is_link(full) or e.is_symlink():
                    links.append(full)
                    continue
                if e.is_dir(follow_symlinks=False):
                    dirs += 1
                    stack.append(full)
                else:
                    size += e.stat(follow_symlinks=False).st_size
                    files += 1
                    low = e.name.lower()
                    if (low.endswith(ONE_C_EXT) or low in ONE_C_NAMES) and len(onec) < 5:
                        onec.append(full)
    return {"size": size, "files": files, "dirs": dirs, "links": links, "onec": onec}


def remove_tree(path: str, linker) -> None:
    """Удалить папку, не заходя в ссылки (ссылка убирается сама, без того, на что она указывает)."""
    if not os.path.lexists(lp(path)):
        return
    if linker.is_link(path):
        linker.remove(path)
        return
    for e in os.scandir(lp(path)):
        full = os.path.join(path, e.name)
        if linker.is_link(full) or e.is_symlink():
            linker.remove(full)
        elif e.is_dir(follow_symlinks=False):
            remove_tree(full, linker)
        else:
            try:
                os.chmod(lp(full), stat.S_IWRITE)  # файлы «только чтение» иначе не удаляются
            except OSError:
                pass
            os.remove(lp(full))
    try:
        os.chmod(lp(path), stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass
    os.rmdir(lp(path))


def _hash_copy(src: str, dst: str) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(lp(src), "rb") as fi, open(lp(dst), "xb") as fo:
        while True:
            b = fi.read(CHUNK)
            if not b:
                break
            h.update(b)
            fo.write(b)
    try:
        shutil.copystat(lp(src), lp(dst))
    except OSError:
        pass
    _copy_attrs(src, dst)
    return h.hexdigest()


def _hash_file(path: str) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(lp(path), "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _copy_attrs(src: str, dst: str) -> None:
    """Скрытый, системный, только чтение: copystat в Windows переносит не всё."""
    if not IS_WINDOWS:
        return
    import ctypes
    k = ctypes.windll.kernel32
    a = k.GetFileAttributesW(lp(src))
    if a != 0xFFFFFFFF:
        k.SetFileAttributesW(lp(dst), a & (0x1 | 0x2 | 0x4 | 0x20 | 0x2000))


def copy_tree(src: str, dst: str, linker, progress=lambda done, total, files: None, stop=None, total: int = 0) -> dict:
    """Копия с контрольными суммами. Возвращает опись: относительный путь → (размер, сумма)."""
    manifest: dict[str, list] = {}
    done = [0]
    os.makedirs(lp(dst))
    stack = [""]
    last = [0.0]
    while stack:
        rel = stack.pop()
        sdir = os.path.join(src, rel)
        with os.scandir(lp(sdir)) as it:
            entries = list(it)
        for e in entries:
            if stop is not None and stop.is_set():
                raise Cancelled()
            r = os.path.join(rel, e.name)
            s, d = os.path.join(src, r), os.path.join(dst, r)
            if linker.is_link(s) or e.is_symlink():
                raise RelocError(f"Внутри появилась ссылка: {r}")
            if e.is_dir(follow_symlinks=False):
                os.makedirs(lp(d))
                stack.append(r)
            else:
                manifest[r] = [e.stat(follow_symlinks=False).st_size, _hash_copy(s, d)]
                done[0] += manifest[r][0]
                now = time.monotonic()
                if now - last[0] > 0.3:
                    last[0] = now
                    progress(done[0], total, len(manifest))
    progress(done[0], total, len(manifest))
    return manifest


def verify_tree(dst: str, manifest: dict, progress=lambda done, total, files: None, stop=None) -> str:
    """Перечитать копию и сравнить с описью. Пустая строка: всё совпало, иначе что не так."""
    found = {}
    stack = [""]
    while stack:
        rel = stack.pop()
        with os.scandir(lp(os.path.join(dst, rel))) as it:
            for e in it:
                r = os.path.join(rel, e.name)
                if e.is_dir(follow_symlinks=False):
                    stack.append(r)
                else:
                    found[r] = e.stat(follow_symlinks=False).st_size
    missing = set(manifest) - set(found)
    extra = set(found) - set(manifest)
    if missing or extra:
        return f"в копии не хватает {len(missing)} файлов, лишних {len(extra)}"
    total = sum(v[0] for v in manifest.values())
    done = 0
    last = 0.0
    for i, (r, (size, h)) in enumerate(manifest.items(), 1):
        if stop is not None and stop.is_set():
            raise Cancelled()
        if found[r] != size:
            return f"не совпал размер: {r}"
        if _hash_file(os.path.join(dst, r)) != h:
            return f"не совпало содержимое: {r}"
        done += size
        now = time.monotonic()
        if now - last > 0.3:
            last = now
            progress(done, total, i)
    return ""


# ------------------------------------------------------------------ шаги, которым в Program Files нужны права
# Одни и те же функции выполняет сама программа (папки в профиле и на диске C:) и помощник с правами
# администратора (Program Files). Каждая сама проверяет, что перед ней ровно то, что оставил перенос,
# и повторять её после сбоя безопасно.
def _named(src: str, path: str, suffix: str) -> bool:
    """path лежит рядом с src и называется «<имя src><suffix><метка>»: так называет только перенос."""
    s, p = norm(src), norm(path)
    if os.path.dirname(s) != os.path.dirname(p):
        return False
    pat = re.escape(os.path.basename(s) + os.path.normcase(suffix)) + r"[0-9a-z]{1,12}"
    return re.fullmatch(pat, os.path.basename(p)) is not None


def _linked_to(linker, src: str, dst: str) -> bool:
    try:
        return linker.is_link(src) and norm(linker.target(src)) == norm(dst)
    except OSError:
        return False


def op_link(linker, a: dict, progress=None, stop=None) -> None:
    """Оригинал переименовать рядом, на его месте ссылка на сверенную копию. Не вышло: всё как было."""
    src, old, dst = a["src"], a["old"], a["dst"]
    if not _named(src, old, OLD_SUFFIX):
        raise RelocError("Неверное имя для старой копии.")
    if _linked_to(linker, src, dst) and os.path.isdir(lp(old)):
        return  # уже сделано (повтор после сбоя)
    if linker.is_link(src) or not os.path.isdir(lp(src)):
        raise RelocError("Папки программы нет на месте или это уже ссылка.")
    if os.path.lexists(lp(old)):
        raise RelocError("Рядом уже есть папка с именем для старой копии.")
    if linker.is_link(dst) or not os.path.isdir(lp(dst)):
        raise RelocError("Копии на HDD нет.")
    try:
        os.rename(lp(src), lp(old))
    except OSError as e:
        raise RelocError(f"Папку не переименовать (что-то держит её открытой): {e.strerror or e}") from e
    try:
        linker.make(src, dst)
        if not _linked_to(linker, src, dst):
            raise OSError("ссылка указывает не туда")
    except OSError as e:
        if linker.is_link(src):
            linker.remove(src)
        os.rename(lp(old), lp(src))
        raise RelocError(f"Ссылка не создалась: {e}") from e


def op_unlink(linker, a: dict, progress=None, stop=None) -> None:
    """Убрать ссылку и вернуть оригинал на место («Не работает» и починка после сбоя)."""
    src, old = a["src"], a["old"]
    if not _named(src, old, OLD_SUFFIX):
        raise RelocError("Неверное имя старой копии.")
    if linker.is_link(src):
        if not os.path.isdir(lp(old)):
            raise RelocError("Оригинала на SSD уже нет, всё работает с копии на HDD. Нажми «Работает», чтобы закончить "
                             "перенос: потом её можно будет вернуть кнопкой «Вернуть на SSD».")
        linker.remove(src)
    if not os.path.lexists(lp(src)) and os.path.isdir(lp(old)) and not linker.is_link(old):
        os.rename(lp(old), lp(src))
    if linker.is_link(src) or not os.path.isdir(lp(src)):
        raise RelocError("Папку программы не получилось вернуть на место.")


def op_delete_old(linker, a: dict, progress=None, stop=None) -> None:
    """Старая копия насовсем: только пока на месте программы ссылка на целую копию на HDD."""
    src, old, dst = a["src"], a["old"], a["dst"]
    if not _named(src, old, OLD_SUFFIX):
        raise RelocError("Неверное имя старой копии.")
    if not (_linked_to(linker, src, dst) and os.path.isdir(lp(dst))):
        raise RelocError("Ссылка на месте программы пропала или указывает не туда: старую копию не удаляю.")
    if linker.is_link(old):
        raise RelocError("На месте старой копии ссылка: её не трогаю.")
    (progress or _noprog)("delete", 0, 0, 0)
    remove_tree(old, linker)


def op_return(linker, a: dict, progress=None, stop=None) -> None:
    """«Вернуть на SSD»: копия с HDD рядом с программой, сверка, ссылка убирается, копия встаёт на место.
    Не вышло: временная папка убирается, программа остаётся на HDD."""
    src, back, dst = a["src"], a["back"], a["dst"]
    progress = progress or _noprog
    if not _named(src, back, BACK_SUFFIX):
        raise RelocError("Неверное имя временной папки.")
    if not (_linked_to(linker, src, dst) and os.path.isdir(lp(dst))):
        raise RelocError("Ссылки или папки на HDD уже нет: вернуть автоматически не получится.")
    if os.path.lexists(lp(back)):
        remove_tree(back, linker)  # недокопированная после сбоя
    total = scan(dst, linker)["size"]
    try:
        manifest = copy_tree(dst, back, linker, lambda d, t, f: progress("copy", d, t, f), stop, total)
        bad = verify_tree(back, manifest, lambda d, t, f: progress("verify", d, t, f), stop)
        if bad:
            raise RelocError("Сверка не прошла: " + bad + ". Программа осталась на HDD.")
    except BaseException:
        try:
            remove_tree(back, linker)
        except OSError:
            log.exception("drop back copy")
        raise
    progress("link", 0, 0, 0)
    linker.remove(src)
    try:
        os.rename(lp(back), lp(src))
    except OSError as e:
        try:
            linker.make(src, dst)  # программа снова работает с HDD
        except OSError:
            log.exception("restore link")
            raise RelocError(f"Папку не поставить на место ({e.strerror or e}). Нажми «Починить».") from e
        try:
            remove_tree(back, linker)
        except OSError:
            log.exception("drop back copy")
        raise RelocError(f"Папку не поставить на место ({e.strerror or e}): программа осталась на HDD.") from e


def op_drop_back(linker, a: dict, progress=None, stop=None) -> None:
    """Убрать недокопированную временную папку возврата."""
    if not _named(a["src"], a["back"], BACK_SUFFIX):
        raise RelocError("Неверное имя временной папки.")
    remove_tree(a["back"], linker)


def op_swap_finish(linker, a: dict, progress=None, stop=None) -> None:
    """Возврат остановился посреди замены (ссылку уже убрали, копия сверена): поставить копию на место."""
    src, back = a["src"], a["back"]
    if not _named(src, back, BACK_SUFFIX):
        raise RelocError("Неверное имя временной папки.")
    if os.path.lexists(lp(src)):
        if linker.is_link(src):
            raise RelocError("Ссылка ещё на месте: замена не начиналась.")
        return
    if linker.is_link(back) or not os.path.isdir(lp(back)):
        raise RelocError("Сверенной копии рядом нет.")
    os.rename(lp(back), lp(src))


OPS = {"link": op_link, "unlink": op_unlink, "delete_old": op_delete_old, "return": op_return,
       "drop_back": op_drop_back, "swap_finish": op_swap_finish}


# ------------------------------------------------------------------ где и как можно переносить
def _hklm(path: str, name: str) -> str:
    if not IS_WINDOWS:
        return ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return str(winreg.QueryValueEx(k, name)[0] or "")
    except OSError:
        return ""


def pf_roots() -> list[str]:
    """Program Files и Program Files (x86) из реестра машины: переменные среды может поменять кто угодно."""
    out: list[str] = []
    for n in ("ProgramFilesDir", "ProgramFilesDir (x86)", "ProgramW6432Dir"):
        v = _hklm(r"SOFTWARE\Microsoft\Windows\CurrentVersion", n)
        if v and norm(v) not in [norm(x) for x in out]:
            out.append(v)
    return out


def windows_dir() -> str:
    return (_hklm(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "SystemRoot") or "C:\\Windows") if IS_WINDOWS else ""


def system_root() -> str:
    """Корень системного диска, «C:\\»."""
    d = os.path.splitdrive(windows_dir())[0]
    return d + "\\" if d else ""


def installed_dirs() -> list[str]:
    """Папки установленных программ, как их видит «Приложения» (и mover.registry_programs): InstallLocation,
    а без неё папка значка программы."""
    if not IS_WINDOWS:
        return []
    import winreg
    out = []
    roots = [(winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")]
    for hive, key in roots:
        try:
            k = winreg.OpenKey(hive, key)
        except OSError:
            continue
        with k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    with winreg.OpenKey(k, winreg.EnumKey(k, i)) as s:
                        def g(n):
                            try:
                                return str(winreg.QueryValueEx(s, n)[0] or "")
                            except OSError:
                                return ""
                        loc = g("InstallLocation").strip().strip('"')
                        if not loc:
                            icon = g("DisplayIcon").split(",")[0].strip().strip('"')
                            loc = os.path.dirname(icon) if icon.lower().endswith(".exe") else ""
                        if loc:
                            out.append(loc.rstrip("\\/"))
                except OSError:
                    continue
    return out


def image_path(raw: str, windir: str, pf: dict | None = None) -> str:
    """Путь к файлу службы или драйвера из ImagePath / ServiceDll («\\SystemRoot\\…», «System32\\…», «\\??\\C:\\…»)."""
    s = (raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"%(systemroot|windir)%", lambda m: windir, s, flags=re.I)
    for k, v in (pf or {}).items():
        s = re.sub(re.escape("%" + k + "%"), lambda m, v=v: v, s, flags=re.I)
    if s.startswith('"'):
        s = s[1:].split('"', 1)[0]
    else:
        m = re.match(r"(.+?\.(?:exe|sys|dll))(?:\s|$)", s, re.I)
        s = m.group(1) if m else s.split(" ")[0]
    low = s.lower()
    if low.startswith("\\??\\"):
        s = s[4:]
    elif low.startswith("\\systemroot\\"):
        s = windir.rstrip("\\") + "\\" + s[12:]
    elif not re.match(r"^[a-z]:\\", s, re.I):
        s = windir.rstrip("\\") + "\\" + s.lstrip("\\")
    return s


def service_images() -> list[str]:
    """Файлы всех служб и драйверов (ImagePath и Parameters\\ServiceDll): папку с ними не переносим."""
    if not IS_WINDOWS:
        return []
    import winreg
    windir = windows_dir()
    pf = {"ProgramFiles": _hklm(r"SOFTWARE\Microsoft\Windows\CurrentVersion", "ProgramFilesDir"),
          "ProgramFiles(x86)": _hklm(r"SOFTWARE\Microsoft\Windows\CurrentVersion", "ProgramFilesDir (x86)"),
          "ProgramW6432": _hklm(r"SOFTWARE\Microsoft\Windows\CurrentVersion", "ProgramW6432Dir")}
    out = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services")
    except OSError:
        return []
    with root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            try:
                name = winreg.EnumKey(root, i)
                with winreg.OpenKey(root, name) as s:
                    for sub, val in ((None, "ImagePath"), ("Parameters", "ServiceDll")):
                        try:
                            if sub:
                                with winreg.OpenKey(s, sub) as ps:
                                    raw = winreg.QueryValueEx(ps, val)[0]
                            else:
                                raw = winreg.QueryValueEx(s, val)[0]
                        except OSError:
                            continue
                        p = image_path(str(raw), windir, pf)
                        if p:
                            out.append(p)
            except OSError:
                continue
    return out


def protected_dir(path: str) -> bool:
    """Менять папку могут только администраторы и система: владелец из них, и запись (создать внутри, удалить,
    переименовать, сменить права) никому больше не разрешена. Иначе помощник с правами администратора там
    не работает: кто-то без прав мог бы подложить ссылку посреди его шагов."""
    if not IS_WINDOWS:
        return False
    import ctypes
    from ctypes import wintypes
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32")
    vp = ctypes.POINTER(ctypes.c_void_p)
    adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, vp, vp, vp, vp, vp]
    adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    adv.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, vp]
    adv.GetAce.restype = wintypes.BOOL
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    owner, dacl, sd = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    if adv.GetNamedSecurityInfoW(path, 1, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None,
                                 ctypes.byref(sd)) != 0:
        return False

    def sid(p) -> str:
        s = wintypes.LPWSTR()
        if not adv.ConvertSidToStringSidW(p, ctypes.byref(s)):
            return ""
        try:
            return s.value or ""
        finally:
            k32.LocalFree(ctypes.cast(s, ctypes.c_void_p))

    try:
        if sid(owner) not in ADMIN_SIDS or not dacl.value:
            return False  # владелец сам может дать себе любые права; пустой список прав: можно всем всё
        count = ctypes.c_ushort.from_address(dacl.value + 4).value  # ACL: AclRevision, Sbz1, AclSize, AceCount
        ace = ctypes.c_void_p()
        for i in range(count):
            if not adv.GetAce(dacl, i, ctypes.byref(ace)):
                return False
            kind, flags = ctypes.c_ubyte.from_address(ace.value).value, ctypes.c_ubyte.from_address(ace.value + 1).value
            if flags & 0x08 or kind == 1:  # только для вложенного или запрет
                continue
            if kind != 0:  # непривычная запись: осторожно считаем папку незащищённой
                return False
            mask = ctypes.c_uint32.from_address(ace.value + 4).value
            if mask & WRITE_MASK:
                who = sid(ctypes.c_void_p(ace.value + 8))
                if who not in ADMIN_SIDS and not who.startswith("S-1-5-80-"):
                    return False
        return True
    finally:
        k32.LocalFree(sd)


def _top(path: str, root: str) -> str:
    """Первая папка пути под root, маленькими буквами."""
    rest = norm(path)[len(norm(root)):].lstrip("\\/")
    return rest.split(os.sep)[0].lower() if rest else ""


class Scope:
    """Где Репетитор переносит со ссылкой и как: «direct» сам (профиль, папки на диске C:, которые может менять
    сама хозяйка), «admin» через помощника с правами администратора (Program Files). Всё, что не задано,
    узнаётся из реестра и прав папок (так делает и помощник: ему из задания ничего не берётся)."""

    def __init__(self, profile: str = "", own: str = "", known=None, pf=None, root=None, installed=None,
                 services=None, protected=None, windir=None):
        self.profile, self.own, self.known = profile or "", own or "", [k for k in (known or []) if k]
        self._pf, self._root, self._installed, self._services, self._windir = pf, root, installed, services, windir
        self.protected = protected or protected_dir

    @property
    def pf(self) -> list[str]:
        if self._pf is None:
            self._pf = pf_roots()
        return self._pf

    @property
    def root(self) -> str:
        if self._root is None:
            self._root = system_root()
        return self._root

    @property
    def windir(self) -> str:
        if self._windir is None:
            self._windir = windows_dir()
        return self._windir

    @property
    def installed(self) -> set:
        if not isinstance(self._installed, set):
            self._installed = {norm(x) for x in (installed_dirs() if self._installed is None else self._installed) if x}
        return self._installed

    @property
    def services(self) -> list[str]:
        if self._services is None:
            self._services = service_images()
        return self._services

    def in_pf(self, p: str) -> bool:
        return any(inside(p, r) and norm(p) != norm(r) for r in self.pf)

    def in_root(self, p: str) -> bool:
        return bool(self.root) and inside(p, self.root) and norm(p) != norm(self.root) and not self.in_pf(p)

    def skipped(self, p: str) -> str:
        for r in self.pf:
            if inside(p, r) and norm(p) != norm(r):
                top = _top(p, r)
                if top in PF_SKIP or top.startswith("windows"):
                    return "Это часть Windows или общая папка многих программ: её не переносят."
                return ""
        if self.in_root(p):
            top = _top(p, self.root)
            if top in SYSTEM_SKIP or top.startswith("$"):
                return "Это служебная папка Windows или профили пользователей: её не переносят."
        return ""

    def registered(self, p: str) -> bool:
        return norm(p) in self.installed

    def has_service(self, p: str) -> bool:
        return any(inside(x, p) for x in self.services if x)

    def mode(self, src: str) -> tuple[str, str]:
        """(«direct» | «admin» | «», почему нельзя)."""
        if not src:
            return "", "Неизвестно, где лежит программа."
        if self.own and (inside(src, self.own) or inside(self.own, src)):
            return "", "Это папка самого Репетитора."
        if self.profile and inside(src, self.profile):
            ok, why = place_ok(src, self.profile, self.own, self.known)
            return ("direct", "") if ok else ("", why)
        in_pf = self.in_pf(src)
        if not in_pf and not self.in_root(src):
            return "", "Сам Репетитор переносит только папки в профиле пользователя, в Program Files и на диске C:."
        why = self.skipped(src)
        if why:
            return "", why
        if one_c_name(src):
            return "", "Это папка 1С: её Репетитор не трогает."
        if not self.registered(src):
            return "", "Переносить можно только папку установленной программы целиком (как в списке «Приложения»)."
        if self.has_service(src):
            return "", "В папке есть служба или драйвер: такую программу переносить нельзя."
        if in_pf:
            if self.protected(src) and self.protected(os.path.dirname(norm(src))):
                return "admin", ""
            return "", ("Программа разрешила запись в свою папку внутри Program Files не только администраторам: "
                        "со ссылкой её безопасно не перенести. Переустанови её в папку на HDD.")
        if not self.protected(src):
            return "direct", ""
        return "", ("Эта папка на диске C: защищена правами администратора: со ссылкой её безопасно не перенести. "
                    "Переустанови программу в папку на HDD.")


# ------------------------------------------------------------------ помощник с правами администратора
def _write_json(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class FileStop:
    """«Остановить» для помощника: основная программа кладёт файл stop рядом с заданием."""

    def __init__(self, path: str):
        self.path, self._t, self._v = path, 0.0, False

    def is_set(self) -> bool:
        now = time.monotonic()
        if not self._v and now - self._t > 0.25:
            self._t, self._v = now, os.path.exists(self.path)
        return self._v


PIPE_RE = re.compile(r"\\\\\.\\pipe\\repetitor-uac-[0-9a-f]{32}")


def _throttled(send):
    """Ход шага для основной программы: копирование и сверка не чаще четырёх раз в секунду."""
    last = [0.0]

    def p(step, done, total, files):
        now = time.monotonic()
        if step in ("copy", "verify") and now - last[0] < 0.25:
            return
        last[0] = now
        send({"step": step, "done": done, "total": total, "files": files})
    return p


def split_lines(buf: bytes) -> tuple[list, bytes]:
    """Сообщения помощника: по одному JSON на строку. Возвращает разобранные и недочитанный хвост."""
    out = []
    while b"\n" in buf:
        line, buf = buf.split(b"\n", 1)
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(msg, dict):
            out.append(msg)
    return out, buf


def _pipe_sender(name: str):
    """Канал к основной программе. Помощник с правами администратора ничего не пишет в папки пользователя:
    туда кто угодно без прав мог бы подложить ссылку и направить такую запись в чужой файл."""
    if not PIPE_RE.fullmatch(name or ""):
        raise RelocError("Неверный канал связи.")
    fd = os.open(name, os.O_WRONLY | getattr(os, "O_BINARY", 0))
    if not stat.S_ISFIFO(os.fstat(fd).st_mode):
        os.close(fd)
        raise RelocError("Неверный канал связи.")

    def send(obj):
        try:
            os.write(fd, (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        except OSError:
            pass
    send.close = lambda: os.close(fd)
    return send


def _file_sender(d: str):
    """Только для проверок вне Windows (там помощник не работает): итог и ход в файлах рядом с заданием."""
    def send(obj):
        try:
            _write_json(os.path.join(d, "result.json" if obj.get("result") else "progress.json"), obj)
        except OSError:
            pass
    send.close = lambda: None
    return send


def _dst_check(dst: str, src: str, scope: Scope, linker) -> None:
    """Копия на HDD: настоящая папка на другом диске, не в Program Files и не в Windows."""
    d, sd = norm(dst), os.path.splitdrive(norm(src))[0]
    dd = os.path.splitdrive(d)[0]
    if (sd and dd == sd) or any(inside(d, r) for r in scope.pf) or (scope.windir and inside(d, scope.windir)):
        raise RelocError("Копия должна лежать на другом диске, не в Program Files и не в Windows.")
    if not os.path.basename(d) or linker.is_link(dst) or not os.path.isdir(lp(dst)):
        raise RelocError("Копии на HDD нет.")


def admin_check(op: str, a: dict, scope: Scope, linker) -> None:
    """Проверки помощника. Он не верит заданию: место, права папок, установленные программы и службы
    узнаёт сам, а работает только в Program Files и только с тем, что оставил перенос."""
    if op not in OPS:
        raise RelocError("Неизвестное действие.")
    for k in OP_ARGS[op]:
        if not a.get(k) or not os.path.isabs(a[k]):
            raise RelocError("Неверный путь.")
    src = a["src"]
    if not scope.in_pf(src):
        raise RelocError("С правами администратора Репетитор переносит только папки программ в Program Files.")
    why = scope.skipped(src) or ("Это папка 1С: её Репетитор не трогает." if one_c_name(src) else "")
    if why:
        raise RelocError(why)
    unsafe = "Эту папку может менять не только администратор: с правами администратора здесь работать небезопасно."
    if not scope.protected(os.path.dirname(norm(src))):
        raise RelocError(unsafe)
    root = next(r for r in scope.pf if inside(src, r))
    up = os.path.dirname(norm(src))
    while True:  # путь от Program Files до папки программы без ссылок: иначе он вёл бы неизвестно куда
        if linker.is_link(up):
            raise RelocError("Путь к папке программы идёт через ссылку: с правами администратора так работать небезопасно.")
        if norm(up) == norm(root) or os.path.dirname(up) == up:
            break
        up = os.path.dirname(up)
    for k in ("old", "back"):
        if k in a and os.path.lexists(lp(a[k])) and not scope.protected(a[k]):
            raise RelocError(unsafe)
    if "dst" in a:
        _dst_check(a["dst"], src, scope, linker)
    if op == "link":
        if not scope.registered(src):
            raise RelocError("Это не папка установленной программы.")
        if scope.has_service(src):
            raise RelocError("В папке есть служба или драйвер: такую программу не переносят.")
        if not scope.protected(src):
            raise RelocError(unsafe)
        a_sc, b_sc = scan(src, linker), scan(a["dst"], linker)
        if a_sc["links"] or a_sc["onec"] or (a_sc["files"], a_sc["size"]) != (b_sc["files"], b_sc["size"]):
            raise RelocError("Копия на HDD не совпадает с папкой программы.")


def helper_main(argv: list[str], scope: Scope | None = None, linker=None, send=None) -> int:
    """Тело relohelper.py: прочитать задание, проверить, сделать один шаг, сообщить итог.
    Коды выхода: 0 сделано, 1 не вышло, 3 остановлено, 4 нет связи с Репетитором (тогда ничего не делалось)."""
    if not argv:
        return 2
    job = os.path.abspath(argv[0])
    d = os.path.dirname(job)
    data = _read_json(job) or {}
    try:
        send = send or (_pipe_sender(str(data.get("pipe") or "")) if IS_WINDOWS else _file_sender(d))
    except (OSError, RelocError):
        return 4  # без канала связи помощник ничего не делает
    res: dict = {"result": True, "ok": False, "error": ""}
    try:
        op = str(data.get("op") or "")
        if op not in OPS:
            raise RelocError("Неизвестное действие.")
        args = {k: str((data.get("args") or {}).get(k) or "") for k in OP_ARGS[op]}
        scope = scope or Scope()
        linker = linker or (WinLinker() if IS_WINDOWS else PosixLinker())
        admin_check(op, args, scope, linker)
        OPS[op](linker, args, _throttled(send), FileStop(os.path.join(d, "stop")))
        res["ok"] = True
    except Cancelled:
        res["cancelled"] = True
    except RelocError as e:
        res["error"] = str(e)
    except Exception as e:  # всё, что не вышло, уходит человеку словами
        res["error"] = f"{type(e).__name__}: {e}"
    send(res)
    try:
        getattr(send, "close", lambda: None)()
    except OSError:
        pass
    return 0 if res["ok"] else (3 if res.get("cancelled") else 1)


def _pythonw() -> str:
    exe = sys.executable or "pythonw.exe"
    d, n = os.path.split(exe)
    if n.lower() == "python.exe" and os.path.exists(os.path.join(d, "pythonw.exe")):
        return os.path.join(d, "pythonw.exe")
    return exe


def _runas(exe: str, params: str, cwd: str, hwnd=None):
    """Запуск с правами администратора: сначала окно Windows «Разрешить этому приложению вносить изменения?»."""
    import ctypes
    from ctypes import wintypes

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
    sei = SEI()
    sei.cbSize = ctypes.sizeof(SEI)
    sei.fMask = 0x40 | 0x100  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    sei.lpVerb, sei.lpFile, sei.lpParameters, sei.lpDirectory, sei.nShow = "runas", exe, params, cwd, 0
    sei.hwnd = hwnd or None  # окно Windows принадлежит окну Репетитора: не прячется за ним
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SEI)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.get_last_error()
        if err == 1223:  # ERROR_CANCELLED
            raise Declined("Права администратора не дали (окно Windows закрыли или нажали «Нет»): ничего не изменилось.")
        raise RelocError(f"Помощник с правами администратора не запустился (ошибка {err}).")
    if not sei.hProcess:
        raise RelocError("Помощник с правами администратора не запустился.")
    return sei.hProcess


def _wait(h, ms: int):
    """Код выхода, если процесс закончился, иначе None."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    if k32.WaitForSingleObject(h, ms) != 0:
        return None
    code = wintypes.DWORD()
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess(h, ctypes.byref(code))
    return code.value


def _close(h) -> None:
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32")
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle(h)


class _Pipe:
    """Именованный канал от помощника к Репетитору: создаётся до запуска помощника (имя случайное, один
    экземпляр, только с этого компьютера) и читается в своём потоке."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.k32 = k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        k32.CreateNamedPipeW.restype = wintypes.HANDLE
        k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k32.ConnectNamedPipe.restype = wintypes.BOOL
        k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                 ctypes.c_void_p]
        k32.ReadFile.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.name = "\\\\.\\pipe\\repetitor-uac-" + uuid.uuid4().hex
        # PIPE_ACCESS_INBOUND | FILE_FLAG_FIRST_PIPE_INSTANCE; PIPE_REJECT_REMOTE_CLIENTS; один экземпляр
        h = k32.CreateNamedPipeW(self.name, 0x1 | 0x80000, 0x8, 1, 0, 65536, 0, None)
        if not h or h == ctypes.c_void_p(-1).value:
            raise RelocError(f"Канал связи с помощником не создался (ошибка {ctypes.get_last_error()}).")
        self.h, self.msgs, self.eof, self._lock = h, [], threading.Event(), threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        import ctypes
        from ctypes import wintypes
        try:
            if not self.k32.ConnectNamedPipe(self.h, None) and ctypes.get_last_error() != 535:  # ERROR_PIPE_CONNECTED
                return
            buf, chunk, n = b"", ctypes.create_string_buffer(4096), wintypes.DWORD()
            while self.k32.ReadFile(self.h, chunk, 4096, ctypes.byref(n), None) and n.value:
                msgs, buf = split_lines(buf + chunk.raw[:n.value])
                with self._lock:
                    self.msgs += msgs
        finally:
            self.eof.set()

    def take(self) -> list:
        with self._lock:
            out, self.msgs = self.msgs, []
        return out

    def close(self, wait: float = 3.0) -> None:
        if not self.eof.wait(wait):  # помощник не подключился (или его не запустили): подключиться самим, чтобы поток вышел
            try:
                os.close(os.open(self.name, os.O_WRONLY | getattr(os, "O_BINARY", 0)))
            except OSError:
                pass
            self.eof.wait(2)
        self.k32.CloseHandle(self.h)


class Elevator:
    """Один шаг через помощника relohelper.py с правами администратора. Задание лежит во временной папке
    пользователя (помощник его только читает и не верит ему), ход и итог приходят по именованному каналу,
    «Остановить» кладёт рядом с заданием файл stop."""

    def __init__(self, script: str, python: str = "", hwnd=None):
        self.script, self.python, self.hwnd = script, python or _pythonw(), hwnd  # hwnd: функция, окно Репетитора

    def __call__(self, op: str, args: dict, progress=None, stop=None) -> None:
        if not IS_WINDOWS:
            raise RelocError("Права администратора бывают только в Windows.")
        d = tempfile.mkdtemp(prefix="repetitor-uac-")
        pipe = None
        try:
            pipe = _Pipe()
            job = os.path.join(d, "job.json")
            _write_json(job, {"op": op, "args": {k: args[k] for k in OP_ARGS[op]}, "pipe": pipe.name})
            owner = None
            try:
                owner = self.hwnd() if self.hwnd else None
            except Exception:
                pass
            h = _runas(self.python, f'-I "{self.script}" "{job}"', os.path.dirname(self.script), owner)
            result, code = None, None

            def handle(msgs):
                nonlocal result
                for m in msgs:
                    if m.get("result"):
                        result = m
                    elif progress and m.get("step"):
                        progress(m["step"], m.get("done", 0), m.get("total", 0), m.get("files", 0))
            try:
                while True:
                    code = _wait(h, 200)
                    if stop is not None and stop.is_set() and not os.path.exists(os.path.join(d, "stop")):
                        open(os.path.join(d, "stop"), "w").close()
                    handle(pipe.take())
                    if code is not None:
                        break
            finally:
                _close(h)
            pipe.close()
            handle(pipe.take())
            pipe = None
            if code == 4:
                raise RelocError("Помощник не смог связаться с Репетитором и ничего не сделал.")
            res = result or {}
            if res.get("cancelled") or (result is None and code == 3):
                raise Cancelled()
            if not (res.get("ok") or (result is None and code == 0)):
                raise RelocError(res.get("error") or f"Помощник с правами администратора не справился (код {code}).")
        finally:
            if pipe is not None:
                pipe.close(0)  # помощника не запустили (окно Windows закрыли) или что-то сломалось: не ждать
            shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------------ журнал переносов
class Relocator:
    def __init__(self, path: Path, linker=None, procs=None, free=None, elevate=None):
        self.path = Path(path)
        self.linker = linker or (WinLinker() if IS_WINDOWS else PosixLinker())
        self.procs = procs or running_in
        self.free = free or (lambda p: shutil.disk_usage(p).free)
        self.elevate = elevate  # шаги с правами администратора (Program Files): Elevator или подмена в проверках
        self._lock = threading.RLock()
        self.stop = threading.Event()
        self.records: list[dict] = self._load()

    # ---- хранение
    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text("utf-8"))
            return [r for r in data.get("records", []) if isinstance(r, dict) and r.get("id")]
        except (OSError, ValueError):
            return []

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"records": self.records}, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, self.path)

    def _set(self, rec: dict, state: str, **kw) -> None:
        with self._lock:
            rec.update(kw, state=state, updated=time.time())
            self._save()

    def get(self, rid: str) -> dict | None:
        return next((r for r in self.records if r["id"] == rid), None)

    def public(self) -> list[dict]:
        keep = ("id", "title", "kind", "src", "dst", "size", "files", "state", "created", "updated", "error", "freed",
                "admin", "fix", "stale")
        return [{k: r.get(k) for k in keep} for r in sorted(self.records, key=lambda r: -r.get("created", 0))]

    def forget(self, rid: str) -> bool:
        """Убрать из списка законченную запись (на файлы не влияет)."""
        rec = self.get(rid)
        if not rec or rec["state"] not in FINAL or rec["state"] == "done":
            return False
        with self._lock:
            self.records.remove(rec)
            self._save()
        return True

    def busy(self) -> bool:
        return any(r["state"] in ACTIVE for r in self.records)

    # ---- шаг, которому в Program Files нужен помощник
    def _priv(self, rec: dict, op: str, progress=None, **args) -> None:
        if rec.get("admin"):
            if self.elevate is None:
                raise RelocError("Помощника с правами администратора нет.")
            (progress or _noprog)("admin", 0, 0, 0)
            self.elevate(op, args, progress, self.stop)
        else:
            OPS[op](self.linker, args, progress or _noprog, self.stop)

    # ---- проверка перед переносом
    def check(self, src: str, dst: str) -> dict:
        """Можно ли переносить: папка, ссылки и файлы 1С внутри, запущенные программы, место на HDD."""
        if not os.path.isdir(lp(src)) or self.linker.is_link(src):
            return {"ok": False, "reason": "Папки нет или это уже ссылка."}
        if one_c_name(src):
            return {"ok": False, "reason": "Это папка 1С: её Репетитор не трогает."}
        if os.path.lexists(lp(dst)):
            return {"ok": False, "reason": f"На HDD уже есть {dst}."}
        if inside(dst, src) or inside(src, dst):
            return {"ok": False, "reason": "Папка на HDD не может быть внутри переносимой."}
        if os.path.splitdrive(norm(src))[0] and os.path.splitdrive(norm(src))[0] == os.path.splitdrive(norm(dst))[0]:
            return {"ok": False, "reason": "Переносить нужно на другой диск."}
        names = self.procs(src)
        if names:
            return {"ok": False, "reason": "Сейчас запущено из этой папки: " + ", ".join(names) + ". Закрой и попробуй снова.",
                    "running": names}
        try:
            sc = scan(src, self.linker)  # без self.stop: после «Остановить» он ещё взведён до следующего переноса
        except OSError as e:
            return {"ok": False, "reason": f"Папку не прочитать: {e.strerror or e}"}
        if sc["links"]:
            return {"ok": False, "reason": "Внутри есть ссылки на другие папки: такую папку перенести нельзя.",
                    "links": sc["links"][:5]}
        if sc["onec"]:
            return {"ok": False, "reason": "В папке есть файлы 1С (база, выгрузка или конфигурация): такую папку "
                                           "Репетитор не переносит.", "onec": sc["onec"][:5]}
        parent = os.path.dirname(norm(dst)) or dst
        probe = parent
        while probe and not os.path.isdir(probe):
            nxt = os.path.dirname(probe)
            if nxt == probe:
                break
            probe = nxt
        try:
            free = self.free(probe)
        except OSError:
            return {"ok": False, "reason": "Диск для переноса недоступен."}
        need = sc["size"] + SPACE_MARGIN
        if free < need:
            return {"ok": False, "reason": f"На HDD не хватает места: нужно {need // 1024 ** 3 + 1} ГБ.",
                    "size": sc["size"], "free": free}
        return {"ok": True, "size": sc["size"], "files": sc["files"], "free": free}

    # ---- перенос
    def start(self, src: str, dst: str, title: str = "", kind: str = "program", admin: bool = False) -> dict:
        """Запись о переносе; сам перенос в run()."""
        with self._lock:
            if self.busy():
                raise RelocError("Уже идёт другой перенос, дождись его.")
            if any(r["state"] in ("linked", "done", "repair") and norm(r["src"]) == norm(src) for r in self.records):
                raise RelocError("Эта папка уже перенесена.")
            rid = uuid.uuid4().hex[:12]
            src = os.path.abspath(src).rstrip("\\/")
            rec = {"id": rid, "title": title or os.path.basename(src), "kind": kind, "src": src,
                   "dst": dst, "old": src + OLD_SUFFIX + rid[:6], "size": 0, "files": 0, "state": "planned",
                   "created": time.time(), "updated": time.time(), "error": "", "freed": 0, "admin": bool(admin)}
            self.records.append(rec)
            self._save()
        return rec

    def run(self, rid: str, progress=_noprog, after_copy=None) -> dict:
        """Копия, сверка, ссылка. Итог: linked (ждёт её проверки), failed/cancelled или repair."""
        rec = self.get(rid)
        self.stop.clear()
        chk = self.check(rec["src"], rec["dst"])
        if not chk["ok"]:
            self._set(rec, "failed", error=chk["reason"])
            return rec
        self._set(rec, "copying", size=chk["size"], files=chk["files"])
        try:
            manifest = copy_tree(rec["src"], rec["dst"], self.linker,
                                 lambda d, t, f: progress("copy", d, t, f), self.stop, chk["size"])
            if after_copy:
                after_copy(rec)
            self._set(rec, "verifying")
            bad = verify_tree(rec["dst"], manifest, lambda d, t, f: progress("verify", d, t, f), self.stop)
            if bad:
                raise RelocError("Сверка не прошла: " + bad + ". Ничего не изменилось.")
            if self.procs(rec["src"]):  # пока копировали, программу запустили
                raise RelocError("Пока шла копия, программу запустили. Закрой её и попробуй снова.")
            progress("link", 0, 0, 0)
            self._set(rec, "linking")
            self._priv(rec, "link", progress, src=rec["src"], old=rec["old"], dst=rec["dst"])
            self._set(rec, "linked")
        except Cancelled:
            self._drop_copy(rec)
            self._set(rec, "cancelled", error="Остановлено. Ничего не изменилось.")
        except (RelocError, OSError) as e:
            log.warning("relocate %s failed: %s", rec["src"], e)
            msg = str(e) if isinstance(e, RelocError) else f"Перенос не удался: {e.strerror or e}. Ничего не изменилось."
            self._settle(rec, msg=msg)
        return rec

    def _drop_copy(self, rec: dict) -> None:
        """Убрать свою копию на HDD (оригинал цел). Копия наша, внутри ссылок нет, прав администратора не нужно."""
        try:
            if os.path.lexists(lp(rec["dst"])) and not self.linker.is_link(rec["dst"]):
                remove_tree(rec["dst"], self.linker)
        except OSError:
            log.exception("drop copy")

    def confirm(self, rid: str, progress=_noprog) -> dict:
        """«Работает» и подтверждение: удалить старую копию на SSD насовсем."""
        rec = self.get(rid)
        if not rec or rec["state"] != "linked":
            raise RelocError("Этот перенос сейчас нельзя подтвердить.")
        if not _linked_to(self.linker, rec["src"], rec["dst"]):
            raise RelocError("Ссылка на месте программы пропала или указывает не туда: старую копию не удаляю.")
        started = [False]

        def prog(step, d, t, f):
            if step == "delete":
                started[0] = True
            progress(step, d, t, f)
        self._set(rec, "deleting")
        try:
            self._priv(rec, "delete_old", prog, src=rec["src"], old=rec["old"], dst=rec["dst"])
        except (RelocError, OSError) as e:
            msg = str(e) if isinstance(e, RelocError) else (e.strerror or str(e))
            if isinstance(e, Declined) or not started[0]:  # удаление не начиналось: ничего не изменилось
                self._set(rec, "linked")
                raise RelocError(msg) from e
            log.warning("delete old %s: %s", rec["old"], msg)
            self._set(rec, "done", fix="delete_old", after_fix="done", freed=0,
                      error=f"Старая копия на SSD удалилась не до конца ({msg}). Нажми «Починить».")
            return rec
        self._set(rec, "done", freed=rec.get("size", 0), error="", fix="")
        return rec

    def rollback(self, rid: str, progress=_noprog) -> dict:
        """«Не работает»: убрать ссылку, вернуть оригинал на место, удалить копию на HDD."""
        rec = self.get(rid)
        if not rec or rec["state"] != "linked":
            raise RelocError("Этот перенос сейчас нельзя откатить.")
        if not os.path.isdir(lp(rec["old"])):
            raise RelocError("Оригинала на SSD уже нет, всё работает с копии на HDD. Нажми «Работает», чтобы закончить "
                             "перенос: потом её можно будет вернуть кнопкой «Вернуть на SSD».")
        self._set(rec, "unlinking")
        try:
            self._priv(rec, "unlink", progress, src=rec["src"], old=rec["old"])
        except Declined:
            self._set(rec, "linked")
            raise
        except (RelocError, OSError) as e:
            msg = str(e) if isinstance(e, RelocError) else f"Откат не удался: {e.strerror or e}"
            self._settle(rec, msg=msg)
            raise RelocError(msg) from e
        self._drop_copy(rec)
        self._set(rec, "rolled_back", error="", freed=0)
        return rec

    def give_back(self, rid: str, progress=_noprog) -> dict:
        """«Вернуть на SSD»: копия с HDD обратно, сверка, ссылка убирается, копия на HDD удаляется."""
        rec = self.get(rid)
        if not rec or rec["state"] != "done":
            raise RelocError("Эту программу сейчас нельзя вернуть.")
        if rec.get("fix"):
            raise RelocError("Сначала нажми «Починить»: прошлый шаг не доделан.")
        if not (self.linker.is_link(rec["src"]) and os.path.isdir(lp(rec["dst"]))):
            raise RelocError("Ссылки или папки на HDD уже нет: вернуть автоматически не получится.")
        if self.procs(rec["dst"]):
            raise RelocError("Программа сейчас запущена. Закрой её и попробуй снова.")
        sc = scan(rec["dst"], self.linker)
        try:
            free = self.free(os.path.dirname(norm(rec["src"])) or rec["src"])
        except OSError:
            free = 0
        if free < sc["size"] + SPACE_MARGIN:
            raise RelocError(f"На SSD не хватает места: нужно {(sc['size'] + SPACE_MARGIN) // 1024 ** 3 + 1} ГБ.")
        self.stop.clear()
        back = rec["src"] + BACK_SUFFIX + rec["id"][:6]
        self._set(rec, "returning", back=back)

        def prog(step, d, t, f):
            if step == "link" and rec["state"] == "returning":
                self._set(rec, "swapping")
            progress(step, d, t, f)
        try:
            self._priv(rec, "return", prog, src=rec["src"], back=back, dst=rec["dst"])
        except Cancelled:
            self._set(rec, "done", error="Остановлено. Программа осталась на HDD.")
            return rec
        except Declined as e:
            self._set(rec, "done", error=str(e))
            return rec
        except (RelocError, OSError) as e:
            msg = str(e) if isinstance(e, RelocError) else f"Вернуть не получилось: {e.strerror or e}."
            log.warning("give back %s: %s", rec["src"], msg)
            self._settle(rec, msg=msg)
            return rec
        self._set(rec, "cleaning")
        self._drop_copy(rec)
        self._set(rec, "returned", error="", freed=0, fix="")
        return rec

    def fix(self, rid: str, progress=_noprog) -> dict:
        """«Починить»: доделать шаг, который не доделан (после сбоя или когда нужны были права администратора)."""
        rec = self.get(rid)
        if not rec or not rec.get("fix"):
            raise RelocError("Здесь нечего чинить.")
        if self.busy():
            raise RelocError("Уже идёт другой перенос, дождись его.")
        f, after = rec["fix"], rec.get("after_fix") or rec["state"]
        a = {"src": rec["src"], "dst": rec["dst"], "old": rec.get("old", ""), "back": rec.get("back", "")}
        self._priv(rec, f, progress, **{k: a[k] for k in OP_ARGS[f]})
        if f in ("unlink", "swap_finish"):
            self._drop_copy(rec)
        freed = rec.get("size", 0) if f == "delete_old" else (rec.get("freed", 0) if after == "done" else 0)
        self._set(rec, after, fix="", after_fix="", freed=freed,
                  error="Перенос прервался, всё возвращено как было." if after == "failed" else "")
        return rec

    # ---- что с прошлыми переносами
    def audit(self) -> tuple[list[str], dict]:
        """Перенесённое на месте? Если программа при обновлении пересоздала свою папку на SSD (или её удалили),
        перенос больше не действует, а копия на HDD лишняя. Если HDD не подключён, программа не запустится."""
        notes, issues = [], {}
        for rec in list(self.records):
            if rec["state"] != "done" or rec.get("fix"):
                continue
            src, dst, t = rec["src"], rec["dst"], rec["title"]
            if self.linker.is_link(src):
                if not os.path.isdir(lp(dst)):
                    issues[rec["id"]] = "Папки на HDD сейчас нет (диск отключён?): программа не запустится, пока он не вернётся."
                continue
            if os.path.isdir(lp(src)):
                self._set(rec, "stale", stale="ssd", freed=0,
                          error="Программа снова на SSD: похоже, при обновлении или переустановке она создала свою папку "
                                "заново. Копия на HDD больше не нужна.")
                notes.append(f"«{t}» снова на SSD: похоже, обновилась и создала свою папку заново. Копия на HDD больше не нужна.")
            elif not os.path.lexists(lp(src)):
                self._set(rec, "stale", stale="gone", freed=0,
                          error="Папки программы больше нет: похоже, программу удалили. Копия на HDD больше не нужна.")
                notes.append(f"Папки «{t}» больше нет: похоже, программу удалили.")
        return notes, issues

    # ---- после сбоя
    def recover(self) -> list[str]:
        """Записи, оборванные посреди шага (компьютер выключился, программа упала): довести до целого
        состояния. Возвращает, что сделано, для показа человеку. Окно прав администратора само не
        показывается: где оно нужно, остаётся кнопка «Починить»."""
        notes = []
        for rec in list(self.records):
            if rec["state"] in ACTIVE or rec["state"] == "planned":
                n = self._settle(rec)
                if n:
                    notes.append(n)
        return notes

    def _settle(self, rec: dict, msg: str = "", allow_priv: bool = False) -> str:
        """Привести запись в целое состояние по тому, что на диске. msg: ошибка шага, который только что не
        удался (тогда заметка не нужна, ошибку покажет окно переноса). Шаги, которым у записи с правами
        администратора нужен помощник, без allow_priv не делаются: остаётся «Починить» (поле fix)."""
        st, t, L = rec["state"], rec["title"], self.linker
        src, dst, old, back = rec["src"], rec["dst"], rec.get("old") or "", rec.get("back") or ""
        gone = not os.path.lexists(lp(src))

        def need(fix: str, state: str, after: str, err: str = "") -> str:
            what = FIX_TEXT[fix]
            tail = (f"Не получилось доделать ({err}). Нажми «Починить»." if err
                    else "Нужны права администратора: нажми «Починить».")
            self._set(rec, state, fix=fix, after_fix=after, error=what[0].upper() + what[1:] + ". " + tail,
                      freed=rec.get("freed", 0) if state == "done" and fix == "drop_back" else 0)
            return f"«{t}»: {what}. " + (f"Не получилось доделать ({err}): нажми «Починить» в списке «Перенесено со ссылкой»."
                                         if err else "Нужны права администратора: нажми «Починить» в списке «Перенесено со ссылкой».")

        def attempt(fix: str, state: str, after: str, **a) -> str:
            """Шаг сейчас, а нельзя или не вышло: кнопка «Починить». Пустая строка: сделано."""
            if rec.get("admin") and not allow_priv:
                return need(fix, state, after)
            try:
                self._priv(rec, fix, None, **a)
                return ""
            except (RelocError, OSError) as e:
                log.exception("settle %s %s", fix, src)
                return need(fix, state, after, getattr(e, "strerror", None) or str(e))

        if st in ("planned", "copying", "verifying"):
            self._drop_copy(rec)
            self._set(rec, "failed", error=msg or "Перенос прервался. Ничего не изменилось, копия на HDD убрана.")
            return "" if msg else f"Перенос «{t}» прервался, ничего не изменилось."
        if st == "linking":
            if L.is_link(src):
                self._set(rec, "linked", error="")
                return "" if msg else f"«{t}» уже на HDD: проверь, что программа работает, и подтверди перенос."
            if gone and os.path.isdir(lp(old)):
                n = attempt("unlink", "repair", "failed", src=src, old=old)
                if n:
                    self._drop_copy(rec)  # для починки копия не нужна: оригинал цел
                    return n
            self._drop_copy(rec)
            self._set(rec, "failed", error=msg or "Перенос прервался на ссылке, всё возвращено как было.")
            return "" if msg else f"Перенос «{t}» прервался, программа на прежнем месте."
        if st == "deleting":
            n = attempt("delete_old", "done", "done", src=src, old=old, dst=dst)
            if n:
                return n
            self._set(rec, "done", freed=rec.get("size", 0), error="", fix="")
            return "" if msg else f"Старая копия «{t}» на SSD удалена до конца."
        if st == "unlinking":
            if L.is_link(src) and rec.get("admin") and not allow_priv:
                self._set(rec, "linked", error=msg)
                return "" if msg else (f"Откат «{t}» прервался, ничего не изменилось: можно ещё раз нажать "
                                       "«Не работает, верни как было».")
            if L.is_link(src) or (gone and os.path.isdir(lp(old))):
                n = attempt("unlink", "repair", "rolled_back", src=src, old=old)
                if n:
                    if L.is_link(src):  # ссылка на месте: ничего не изменилось
                        self._set(rec, "linked", fix="", after_fix="", error=msg or rec.get("error", ""))
                    return n
            self._drop_copy(rec)
            self._set(rec, "rolled_back", error="", freed=0, fix="")
            return "" if msg else f"Откат «{t}» доведён до конца: программа на прежнем месте."
        if st in ("returning", "swapping"):
            if L.is_link(src):
                if back and os.path.lexists(lp(back)):
                    n = attempt("drop_back", "done", "done", src=src, back=back)
                    if n:
                        return n
                self._set(rec, "done", error=msg or "Возврат прервался, программа осталась на HDD.")
                return "" if msg else f"Возврат «{t}» на SSD прервался, программа осталась на HDD."
            if gone and back and os.path.isdir(lp(back)):
                n = attempt("swap_finish", "repair", "returned", src=src, back=back)
                if n:
                    return n
            if os.path.isdir(lp(src)) and not L.is_link(src):
                self._set(rec, "cleaning")
                self._drop_copy(rec)
                self._set(rec, "returned", error="", freed=0, fix="")
                return "" if msg else f"Возврат «{t}» на SSD доведён до конца."
            self._set(rec, "repair", fix="", error=f"Папки программы нет на месте. Её копия цела: {dst}.")
            return f"«{t}»: папки программы нет на месте, её копия на HDD цела ({dst})."
        if st == "cleaning":
            self._drop_copy(rec)
            self._set(rec, "returned", error="", freed=0, fix="")
            return "" if msg else f"Возврат «{t}» на SSD доведён до конца."
        return ""
