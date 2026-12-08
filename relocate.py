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
переноса, recover() по записи поймёт, где остановились, и вернёт всё в целое состояние.
ИИ сюда доступа не имеет: переносит только код и только по кнопке с подтверждением.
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
FINAL = ("done", "failed", "cancelled", "rolled_back", "returned")
# папки профиля, которые переносят иначе (Windows сама, вкладка «Расположение») или трогать нельзя
PROFILE_SKIP = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive", "Saved Games",
                "Contacts", "Favorites", "Links", "Searches", "3D Objects",
                os.path.join("AppData", "Local", "Temp"), os.path.join("AppData", "Local", "Microsoft"),
                os.path.join("AppData", "Roaming", "Microsoft"), os.path.join("AppData", "Local", "Packages"))


class Cancelled(Exception):
    pass


class RelocError(Exception):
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


def scan(path: str, linker, stop=None) -> dict:
    """Размер, число файлов и есть ли внутри ссылки (с ними не переносим: непонятно, что копировать)."""
    size = files = dirs = 0
    links: list[str] = []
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
    return {"size": size, "files": files, "dirs": dirs, "links": links}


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
        sdir, ddir = os.path.join(src, rel), os.path.join(dst, rel)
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


# ------------------------------------------------------------------ журнал переносов
class Relocator:
    def __init__(self, path: Path, linker=None, procs=None, free=None):
        self.path = Path(path)
        self.linker = linker or (WinLinker() if IS_WINDOWS else PosixLinker())
        self.procs = procs or running_in
        self.free = free or (lambda p: shutil.disk_usage(p).free)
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
        keep = ("id", "title", "kind", "src", "dst", "size", "files", "state", "created", "updated", "error", "freed")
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

    # ---- проверка перед переносом
    def check(self, src: str, dst: str) -> dict:
        """Можно ли переносить: папка, ссылки внутри, запущенные программы, место на HDD."""
        if not os.path.isdir(lp(src)) or self.linker.is_link(src):
            return {"ok": False, "reason": "Папки нет или это уже ссылка."}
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
            sc = scan(src, self.linker, self.stop)
        except OSError as e:
            return {"ok": False, "reason": f"Папку не прочитать: {e.strerror or e}"}
        if sc["links"]:
            return {"ok": False, "reason": "Внутри есть ссылки на другие папки: такую папку перенести нельзя.",
                    "links": sc["links"][:5]}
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
    def start(self, src: str, dst: str, title: str = "", kind: str = "program") -> dict:
        """Запись о переносе; сам перенос в run()."""
        with self._lock:
            if self.busy():
                raise RelocError("Уже идёт другой перенос, дождись его.")
            if any(r["state"] in ("linked", "done") and norm(r["src"]) == norm(src) for r in self.records):
                raise RelocError("Эта папка уже перенесена.")
            rid = uuid.uuid4().hex[:12]
            src = os.path.abspath(src).rstrip("\\/")
            rec = {"id": rid, "title": title or os.path.basename(src), "kind": kind, "src": src,
                   "dst": dst, "old": src + OLD_SUFFIX + rid[:6], "size": 0, "files": 0, "state": "planned",
                   "created": time.time(), "updated": time.time(), "error": "", "freed": 0}
            self.records.append(rec)
            self._save()
        return rec

    def run(self, rid: str, progress=lambda step, done, total, files: None, after_copy=None) -> dict:
        """Копия, сверка, ссылка. Итог: состояние linked (ждёт её проверки) или failed/cancelled."""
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
            try:
                os.rename(lp(rec["src"]), lp(rec["old"]))
            except OSError as e:
                raise RelocError(f"Папку не переименовать (что-то держит её открытой): {e.strerror or e}") from e
            try:
                self.linker.make(rec["src"], rec["dst"])
                if norm(self.linker.target(rec["src"])) != norm(rec["dst"]):
                    raise OSError("ссылка указывает не туда")
            except OSError as e:
                if self.linker.is_link(rec["src"]):
                    self.linker.remove(rec["src"])
                os.rename(lp(rec["old"]), lp(rec["src"]))
                raise RelocError(f"Ссылка не создалась: {e}") from e
            self._set(rec, "linked")
        except Cancelled:
            self._drop_copy(rec)
            self._set(rec, "cancelled", error="Остановлено. Ничего не изменилось.")
        except (RelocError, OSError) as e:
            log.warning("relocate %s failed: %s", rec["src"], e)
            self._drop_copy(rec)
            msg = str(e) if isinstance(e, RelocError) else f"Перенос не удался: {e.strerror or e}. Ничего не изменилось."
            self._set(rec, "failed", error=msg)
        return rec

    def _drop_copy(self, rec: dict) -> None:
        """Убрать свою копию на HDD (оригинал цел). Копия наша, внутри ссылок нет."""
        try:
            if os.path.lexists(lp(rec["dst"])) and not self.linker.is_link(rec["dst"]):
                remove_tree(rec["dst"], self.linker)
        except OSError:
            log.exception("drop copy")

    def confirm(self, rid: str, progress=lambda step, done, total, files: None) -> dict:
        """«Работает» и подтверждение: удалить старую копию на SSD насовсем."""
        rec = self.get(rid)
        if not rec or rec["state"] != "linked":
            raise RelocError("Этот перенос сейчас нельзя подтвердить.")
        if not (self.linker.is_link(rec["src"]) and norm(self.linker.target(rec["src"])) == norm(rec["dst"])):
            raise RelocError("Ссылка на месте программы пропала или указывает не туда: старую копию не удаляю.")
        progress("delete", 0, 0, 0)
        self._set(rec, "deleting")
        remove_tree(rec["old"], self.linker)
        self._set(rec, "done", freed=rec.get("size", 0), error="")
        return rec

    def rollback(self, rid: str) -> dict:
        """«Не работает»: убрать ссылку, вернуть оригинал на место, удалить копию на HDD."""
        rec = self.get(rid)
        if not rec or rec["state"] != "linked":
            raise RelocError("Этот перенос сейчас нельзя откатить.")
        if not os.path.isdir(lp(rec["old"])):
            raise RelocError("Оригинала на SSD уже нет, всё работает с копии на HDD. Нажми «Работает», чтобы закончить перенос: "
                             "потом её можно будет вернуть кнопкой «Вернуть на SSD».")
        self._set(rec, "unlinking")
        self._finish_unlink(rec)
        return rec

    def _finish_unlink(self, rec: dict) -> None:
        if self.linker.is_link(rec["src"]):
            self.linker.remove(rec["src"])
        if not os.path.lexists(lp(rec["src"])) and os.path.isdir(lp(rec["old"])):
            os.rename(lp(rec["old"]), lp(rec["src"]))
        self._drop_copy(rec)
        self._set(rec, "rolled_back", error="", freed=0)

    def give_back(self, rid: str, progress=lambda step, done, total, files: None) -> dict:
        """«Вернуть на SSD»: копия с HDD обратно, сверка, ссылка убирается, копия на HDD удаляется."""
        rec = self.get(rid)
        if not rec or rec["state"] != "done":
            raise RelocError("Эту программу сейчас нельзя вернуть.")
        if not (self.linker.is_link(rec["src"]) and os.path.isdir(lp(rec["dst"]))):
            raise RelocError("Ссылки или папки на HDD уже нет: вернуть автоматически не получится.")
        back = rec["src"] + BACK_SUFFIX + rec["id"][:6]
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
        self._set(rec, "returning", back=back)
        try:
            manifest = copy_tree(rec["dst"], back, self.linker, lambda d, t, f: progress("copy", d, t, f), self.stop,
                                 sc["size"])
            bad = verify_tree(back, manifest, lambda d, t, f: progress("verify", d, t, f), self.stop)
            if bad:
                raise RelocError("Сверка не прошла: " + bad + ". Программа осталась на HDD.")
        except (Cancelled, RelocError, OSError) as e:
            try:
                remove_tree(back, self.linker)
            except OSError:
                log.exception("drop back copy")
            msg = "Остановлено. Программа осталась на HDD." if isinstance(e, Cancelled) else str(e)
            self._set(rec, "done", error=msg)
            return rec
        progress("link", 0, 0, 0)
        self._set(rec, "swapping")
        self._finish_swap(rec)
        return rec

    def _finish_swap(self, rec: dict) -> None:
        back = rec.get("back") or ""
        if self.linker.is_link(rec["src"]):
            self.linker.remove(rec["src"])
        if not os.path.lexists(lp(rec["src"])) and back and os.path.isdir(lp(back)):
            os.rename(lp(back), lp(rec["src"]))
        self._set(rec, "cleaning")
        self._drop_copy(rec)
        self._set(rec, "returned", error="", freed=0)

    # ---- после сбоя
    def recover(self) -> list[str]:
        """Записи, оборванные посреди шага (компьютер выключился, программа упала): довести до целого
        состояния. Возвращает, что сделано, для показа человеку."""
        notes = []
        for rec in list(self.records):
            st = rec["state"]
            if st not in ACTIVE and st != "planned":
                continue
            t = rec["title"]
            try:
                if st in ("planned", "copying", "verifying"):
                    self._drop_copy(rec)
                    self._set(rec, "failed", error="Перенос прервался. Ничего не изменилось, копия на HDD убрана.")
                    notes.append(f"Перенос «{t}» прервался, ничего не изменилось.")
                elif st == "linking":
                    if self.linker.is_link(rec["src"]) and os.path.isdir(lp(rec["old"])):
                        self._set(rec, "linked")
                        notes.append(f"«{t}» уже на HDD: проверь, что программа работает, и подтверди перенос.")
                    else:
                        if not os.path.lexists(lp(rec["src"])) and os.path.isdir(lp(rec["old"])):
                            os.rename(lp(rec["old"]), lp(rec["src"]))
                        self._drop_copy(rec)
                        self._set(rec, "failed", error="Перенос прервался на ссылке, всё возвращено как было.")
                        notes.append(f"Перенос «{t}» прервался, программа на прежнем месте.")
                elif st == "deleting":
                    remove_tree(rec["old"], self.linker)
                    self._set(rec, "done", freed=rec.get("size", 0))
                    notes.append(f"Старая копия «{t}» на SSD удалена до конца.")
                elif st == "unlinking":
                    self._finish_unlink(rec)
                    notes.append(f"Откат «{t}» доведён до конца: программа на прежнем месте.")
                elif st == "returning":
                    if rec.get("back"):
                        remove_tree(rec["back"], self.linker)
                    self._set(rec, "done", error="Возврат прервался, программа осталась на HDD.")
                    notes.append(f"Возврат «{t}» на SSD прервался, программа осталась на HDD.")
                elif st in ("swapping", "cleaning"):
                    self._finish_swap(rec)
                    notes.append(f"Возврат «{t}» на SSD доведён до конца.")
            except OSError as e:
                log.exception("recover %s", rec.get("src"))
                notes.append(f"«{t}»: не получилось довести перенос до конца ({e.strerror or e}). Папки: {rec['src']} и {rec['dst']}, "
                             "подробности в tutor.log рядом с Репетитором.")
        return notes
