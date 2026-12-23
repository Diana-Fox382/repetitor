"""Общий модуль безопасности для уборки диска: что трогать нельзя, перепроверка перед
действием, Корзина, Карантин и журнал действий с отменой.

Что бы ни посоветовал ИИ, удаляет и переносит только этот модуль, только после явного
подтверждения и только то, что прошло проверки. Безвозвратного удаления нет: файл уходит
в Корзину (если Windows точно положит его туда, а не сотрёт) или в Карантин, папку на том
же диске, откуда его можно вернуть. Каждое действие пишется в журнал и отменяется из него.

Проверки идут по настоящему пути: ярлык или связь папок (junction) из «Загрузок» в
C:\\Windows не обманет. Всё, что зависит от Windows (Корзина, кто занял файл, атрибуты,
тип диска), собрано в WinBackend; проверки подставляют свой.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"

QUARANTINE_DIR_NAME = ".Карантин Репетитора"  # на остальных дисках: скрытая папка в корне
INFO_NAME = ".карантин.json"                  # сведения о том, что лежит в ячейке карантина
PLAN_TTL = 30 * 60                            # подтверждение действует полчаса
LOCK_CHECK_FILES = 2000                       # в большой папке на «занятость» смотрим первые столько файлов
LOG_MAX_BYTES = 2_000_000                     # журнал больше этого ужимается до последних LOG_KEEP строк
LOG_KEEP = 3000
BIN_MARGIN = 0.9                              # в Корзину только то, что меньше 90 % её предела

# служебные имена Windows: где бы ни встретились в пути, туда не лезем
SPECIAL_NAMES = {"$recycle.bin", "system volume information", "pagefile.sys", "hiberfil.sys", "swapfile.sys",
                 "dumpstack.log.tmp", "dumpstack.log"}
# служебные папки в корне системного диска: их содержимое под запретом целиком
# («Documents and Settings» сюда нельзя: это ссылка на C:\Users, и весь профиль стал бы «системным»)
WINDOWS_ROOT_DIRS = ("Windows", "Windows.old", "$WINDOWS.~BT", "$Windows.~WS", "$WinREAgent", "$SysReset",
                     "$GetCurrent", "Recovery", "Boot", "Config.Msi", "EFI")
SERVICE_PROFILES = {"default", "default user", "all users", "defaultappool"}
ONE_C_EXT = (".1cd", ".dt", ".cf", ".cfu", ".cfe", ".cfl", ".epf", ".erf", ".v8i")
ONE_C_NAMES = {"1cestart.cfg", "1cv8log"}

FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_SYSTEM = 0x2, 0x4
FILE_ATTRIBUTE_REPARSE_POINT, FILE_ATTRIBUTE_OFFLINE = 0x400, 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN, FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x40000, 0x400000
CLOUD_ONLY_ATTRS = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
CLOUD_NAMES = ("onedrive", "yandexdisk", "яндекс.диск", "яндекс диск", "google drive", "googledrive", "dropbox",
               "icloud drive", "icloudrive", "mega")


# ------------------------------------------------------------------ пути
def real(p) -> str:
    """Настоящий путь: ссылки и связи папок раскрыты, регистр букв как на диске."""
    s = str(p)
    try:
        return os.path.realpath(s)
    except (OSError, ValueError):
        return os.path.abspath(s)


def norm(p) -> str:
    """Настоящий путь для сравнения: как real, только регистр как у Windows (без разницы)."""
    return os.path.normcase(real(p))


IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK = 0xA0000003, 0xA000000C


def is_link(path: str) -> bool:
    """Ярлык-ссылка (symlink) или связь папок (junction). Облачные файлы OneDrive тоже
    «точки повторной обработки», но это настоящие файлы: их ссылками не считаем."""
    try:
        if os.path.islink(path):
            return True
        isj = getattr(os.path, "isjunction", None)
        if isj and isj(path):
            return True
        st = os.lstat(path)
    except OSError:
        return False
    if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
        return getattr(st, "st_reparse_tag", 0) in (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK, 0)
    return False


def inside(child: str, parent: str) -> bool:
    """child лежит в parent или совпадает с ним (оба уже через norm)."""
    if not parent:
        return False
    if child == parent:
        return True
    p = parent if parent.endswith(os.sep) else parent + os.sep
    return child.startswith(p)


def human(n: float) -> str:
    """Размер по-русски: 512 КБ, 85 МБ, 1,2 ГБ."""
    n = float(n or 0)
    for unit, size in (("ГБ", 1024 ** 3), ("МБ", 1024 ** 2), ("КБ", 1024)):
        if n >= size:
            v = n / size
            return (f"{v:.1f}" if v < 10 else f"{v:.0f}").replace(".", ",") + " " + unit
    return f"{int(n)} Б"


def _write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ зоны
@dataclass
class Zones:
    """Где что лежит на этом компьютере. На Windows собирается из окружения (from_env),
    в проверках задаётся руками. Все пути уже через norm."""
    roots: list[str]                  # корни дисков: c:\, d:\ …
    system_root: str                  # корень системного диска: прямо в нём ничего не трогаем
    windows: list[str]                # c:\windows и служебные папки Windows
    programs: list[str]               # Program Files, Program Files (x86)
    program_data: list[str]           # ProgramData
    users: str                        # c:\users
    profile: str                      # c:\users\диана
    containers: list[str]             # убрать целиком нельзя, внутри можно: профиль, AppData, Загрузки…
    own: list[str]                    # сама программа
    quarantine_home: str              # карантин для системного диска
    one_c: list[str] = field(default_factory=list)   # служебные папки 1С в профиле
    cloud: list[str] = field(default_factory=list)   # OneDrive и подобные

    def __post_init__(self):
        n = lambda xs: [norm(x) for x in xs if x]  # noqa: E731
        # корни и карантин нужны и для работы (как на диске), и для сравнения (без регистра)
        # корни дисков без realpath: на отключённом сетевом диске он может надолго задуматься
        self.roots = [os.path.abspath(str(r)) for r in self.roots if r]
        self._roots_n = [os.path.normcase(r) for r in self.roots]
        self.quarantine_home = real(self.quarantine_home)
        self.system_root = norm(self.system_root)
        self.windows, self.programs, self.program_data = n(self.windows), n(self.programs), n(self.program_data)
        self.users, self.profile = norm(self.users), norm(self.profile)
        self.containers, self.own, self.one_c, self.cloud = n(self.containers), n(self.own), n(self.one_c), n(self.cloud)
        # если запретная зона на деле ссылка, ведущая в профиль (как «Documents and Settings»),
        # она закрыла бы весь профиль: такие зоны отбрасываем
        keep = lambda xs: [x for x in xs if not inside(self.profile, x)]  # noqa: E731
        self.windows, self.programs, self.program_data = keep(self.windows), keep(self.programs), keep(self.program_data)

    def root_of(self, path: str) -> str:
        """Корень диска, на котором лежит путь (как на диске, не в нижнем регистре). Путь сюда
        приходит уже настоящий, поэтому без realpath: сетевой диск не заставит ждать."""
        pn = os.path.normcase(os.path.abspath(str(path)))
        best, idx = "", -1
        for i, r in enumerate(self._roots_n):
            if inside(pn, r) and len(r) > len(best):
                best, idx = r, i
        if idx >= 0:
            return self.roots[idx]
        drive = os.path.splitdrive(os.path.abspath(str(path)))[0]
        return drive + os.sep if drive else os.sep

    def quarantine_dirs(self) -> list[str]:
        """Все места, где может быть карантин: системный и по папке в корне каждого диска."""
        out = [self.quarantine_home]
        home_root = os.path.normcase(self.root_of(self.quarantine_home))
        for r in self.roots:
            if os.path.normcase(r) != home_root:
                out.append(os.path.join(r, QUARANTINE_DIR_NAME))
        return out

    def quarantine_for(self, path: str) -> str:
        """Карантин на том же диске, что и файл: тогда перенос мгновенный."""
        root = self.root_of(path)
        if os.path.normcase(root) == os.path.normcase(self.root_of(self.quarantine_home)):
            return self.quarantine_home
        return os.path.join(root, QUARANTINE_DIR_NAME)

    @classmethod
    def from_env(cls, app_dir, quarantine_home=None) -> "Zones":
        env = os.environ
        sysdrive = (env.get("SystemDrive") or "C:").rstrip("\\/") + "\\"
        windir = env.get("SystemRoot") or env.get("windir") or sysdrive + "Windows"
        profile = env.get("USERPROFILE") or str(Path.home())
        local = env.get("LOCALAPPDATA") or os.path.join(profile, "AppData", "Local")
        roaming = env.get("APPDATA") or os.path.join(profile, "AppData", "Roaming")
        programs = [env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("ProgramW6432"),
                    sysdrive + "Program Files", sysdrive + "Program Files (x86)"]
        pdata = [env.get("ProgramData"), env.get("ALLUSERSPROFILE"), sysdrive + "ProgramData"]
        known = [known_folder(g) for g in KNOWN_FOLDERS.values()]
        names = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Saved Games", "Contacts",
                 "Favorites", "Links", "Searches", "3D Objects", "OneDrive")
        containers = [profile, os.path.join(profile, "AppData"), local, roaming,
                      os.path.join(profile, "AppData", "LocalLow"), os.path.join(local, "Temp")]
        containers += [os.path.join(profile, x) for x in names] + [k for k in known if k]
        users = os.path.dirname(profile.rstrip("\\/"))
        containers += [users, os.path.join(users, "Public")]
        cloud = [env.get("OneDrive"), env.get("OneDriveConsumer"), env.get("OneDriveCommercial")]
        containers += [c for c in cloud if c]
        windows = [windir] + [sysdrive + d for d in WINDOWS_ROOT_DIRS]
        one_c = [os.path.join(roaming, "1C"), os.path.join(local, "1C")]
        return cls(roots=list_roots() or [sysdrive], system_root=sysdrive, windows=windows, programs=programs,
                   program_data=pdata, users=users, profile=profile, containers=containers, own=[str(app_dir)],
                   quarantine_home=str(quarantine_home or os.path.join(local, "Репетитор", "Карантин")),
                   one_c=one_c, cloud=[c for c in cloud if c])


# известные папки Windows (их могут перенести на другой диск или в OneDrive)
KNOWN_FOLDERS = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}", "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}", "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}", "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}


def known_folder(guid: str) -> str | None:
    if not IS_WINDOWS:
        return None
    try:
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]
        u = uuid.UUID(guid)
        g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return out.value
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:
        log.exception("known folder %s", guid)
        return None


def list_roots() -> list[str]:
    if not IS_WINDOWS:
        return ["/"]
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f"{chr(65 + i)}:\\" for i in range(26) if mask & (1 << i)]
    except Exception:
        return []


# ------------------------------------------------------------------ Windows: всё, что зависит от системы
class WinBackend:
    """Корзина, кто занял файл, атрибуты, тип диска: настоящий Windows через ctypes."""

    DRIVE_KINDS = {2: "removable", 3: "fixed", 4: "network", 5: "cdrom", 6: "ram"}

    def drive_kind(self, root: str) -> str:
        if root.startswith("\\\\"):
            return "network"
        try:
            return self.DRIVE_KINDS.get(ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)), "unknown")
        except Exception:
            return "unknown"

    def attrs(self, path: str) -> int:
        try:
            return int(getattr(os.stat(path, follow_symlinks=False), "st_file_attributes", 0))
        except OSError:
            return 0

    def hide(self, path: str) -> None:
        try:
            ctypes.windll.kernel32.SetFileAttributesW(ctypes.c_wchar_p(path), FILE_ATTRIBUTE_HIDDEN)
        except Exception:
            log.exception("hide %s", path)

    # -- кто держит файл: Restart Manager, тот же, что у установщиков Windows
    def locked_by(self, files: list[str]) -> list[str]:
        if not files:
            return []
        from ctypes import wintypes

        class RM_UNIQUE_PROCESS(ctypes.Structure):
            _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", wintypes.FILETIME)]

        class RM_PROCESS_INFO(ctypes.Structure):
            _fields_ = [("Process", RM_UNIQUE_PROCESS), ("strAppName", ctypes.c_wchar * 256),
                        ("strServiceShortName", ctypes.c_wchar * 64), ("ApplicationType", ctypes.c_int),
                        ("AppStatus", wintypes.ULONG), ("TSSessionId", wintypes.DWORD),
                        ("bRestartable", wintypes.BOOL)]
        rm = ctypes.WinDLL("rstrtmgr")
        session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        if rm.RmStartSession(ctypes.byref(session), 0, key) != 0:
            return []
        try:
            arr = (ctypes.c_wchar_p * len(files))(*files)
            if rm.RmRegisterResources(session, len(files), arr, 0, None, 0, None) != 0:
                return []
            needed, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
            r = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
            if r == 234 and needed.value:  # ERROR_MORE_DATA: теперь знаем, сколько их
                infos = (RM_PROCESS_INFO * needed.value)()
                count = wintypes.UINT(needed.value)
                r = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons))
                if r == 0:
                    names = []
                    for i in range(count.value):
                        if infos[i].Process.dwProcessId != os.getpid() and infos[i].strAppName not in names:
                            names.append(infos[i].strAppName or f"процесс {infos[i].Process.dwProcessId}")
                    return names
            return []
        finally:
            rm.RmEndSession(session)

    # -- Корзина
    def bin_limits(self, root: str) -> tuple[bool, int | None, int | None]:
        """(Корзина на этом диске есть и включена, её предел в байтах или None, сколько в ней сейчас)."""
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer") as k:
                    if winreg.QueryValueEx(k, "NoRecycleFiles")[0]:
                        return False, None, None
            except OSError:
                pass
        cap = None
        guid = self._volume_guid(root)
        if guid:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\Windows\\CurrentVersion\\"
                                    "Explorer\\BitBucket\\Volume\\" + guid) as k:
                    try:
                        if winreg.QueryValueEx(k, "NukeOnDelete")[0]:
                            return False, None, None
                    except OSError:
                        pass
                    try:
                        cap = int(winreg.QueryValueEx(k, "MaxCapacity")[0]) * 1024 * 1024
                    except OSError:
                        pass
            except OSError:
                pass
        if cap is None:  # своего предела не задано: как считает сама Windows, 10 % первых 40 ГБ и 5 % остального
            try:
                total = shutil.disk_usage(root).total
                g40 = 40 * 1024 ** 3
                cap = int(total * 0.10) if total <= g40 else int(g40 * 0.10 + (total - g40) * 0.05)
            except OSError:
                cap = None
        return True, cap, self._bin_used(root)

    def _volume_guid(self, root: str) -> str | None:
        try:
            buf = ctypes.create_unicode_buffer(64)
            if ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(root), buf, 64):
                v = buf.value
                return v[v.index("{"):v.index("}") + 1] if "{" in v else None
        except Exception:
            log.exception("volume guid %s", root)
        return None

    def _bin_used(self, root: str) -> int | None:
        try:
            class SHQUERYRBINFO(ctypes.Structure):
                _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 8
                _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]
            info = SHQUERYRBINFO()
            info.cbSize = ctypes.sizeof(info)
            if ctypes.windll.shell32.SHQueryRecycleBinW(ctypes.c_wchar_p(root), ctypes.byref(info)) == 0:
                return int(info.i64Size)
        except Exception:
            log.exception("bin size %s", root)
        return None

    def recycle(self, path: str, hwnd=None) -> tuple[bool, bool, str]:
        """В Корзину средствами Windows. FOF_WANTNUKEWARNING: если Windows вдруг решит удалить
        мимо Корзины, она спросит, а не сотрёт молча (Send2Trash отвечал бы ей «да»).
        Ответ: (получилось, отменено в окне Windows, ошибка)."""
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                        ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        p = path
        if len(p) >= 260:  # старый механизм не понимает длинные пути: пробуем короткое имя 8.3
            buf = ctypes.create_unicode_buffer(32768)
            n = ctypes.windll.kernel32.GetShortPathNameW(ctypes.c_wchar_p(p), buf, 32768)
            p = buf.value if 0 < n < 260 else p
            if len(p) >= 260:
                return False, False, "Путь слишком длинный для Корзины. Положи это в карантин."
        op = SHFILEOPSTRUCTW()
        op.hwnd = hwnd or None
        op.wFunc = 3  # FO_DELETE
        op.pFrom = p + "\0"
        op.pTo = None
        op.fFlags = 0x40 | 0x10 | 0x04 | 0x400 | 0x4000  # ALLOWUNDO NOCONFIRMATION SILENT NOERRORUI WANTNUKEWARNING
        com = ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # окнам Windows в этом потоке нужен COM
        try:
            r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        finally:
            if com in (0, 1):  # S_OK или S_FALSE: тогда и закрываем
                ctypes.windll.ole32.CoUninitialize()
        if op.fAnyOperationsAborted:
            return False, True, "Windows предложила удалить безвозвратно, и это отменено: файл на месте."
        if r != 0:
            return False, False, f"Windows не смогла отправить в Корзину (код {r:#x}). Файл на месте."
        return True, False, ""

    def bin_find(self, original: str, since: float) -> dict | None:
        """Найти в Корзине то, что было по пути original и попало туда не раньше since."""
        root = os.path.splitdrive(original)[0] + "\\"
        return scan_bin(os.path.join(root, "$Recycle.Bin"), original, since)

    def bin_restore(self, found: dict, target: str) -> None:
        restore_from_bin(found, target)
        try:
            ctypes.windll.shell32.SHChangeNotify(0x1000, 0x0005, ctypes.c_wchar_p(os.path.dirname(found["i"])), None)
        except Exception:
            pass

    def reveal(self, path: str) -> None:
        if os.path.exists(path):
            subprocess.Popen(["explorer.exe", "/select,", path])
        else:
            subprocess.Popen(["explorer.exe", os.path.dirname(path)])

    def open_bin(self) -> None:
        subprocess.Popen(["explorer.exe", "shell:RecycleBinFolder"])


class DevBackend(WinBackend):
    """Не Windows (разработка и проверки): Корзины нет, файлы никто не держит."""

    def drive_kind(self, root):
        return "fixed"

    def attrs(self, path):
        return FILE_ATTRIBUTE_HIDDEN if os.path.basename(path).startswith(".") else 0

    def hide(self, path):
        pass

    def locked_by(self, files):
        return []

    def bin_limits(self, root):
        return False, None, None

    def recycle(self, path, hwnd=None):
        return False, False, "Корзина есть только в Windows."

    def bin_find(self, original, since):
        return None

    def bin_restore(self, found, target):
        raise OSError("Корзина есть только в Windows.")

    def reveal(self, path):
        pass

    def open_bin(self):
        pass


# ------------------------------------------------------------------ Корзина изнутри ($I и $R)
def parse_bin_info(data: bytes) -> dict | None:
    """Файл $I…: версия, размер, когда удалён, откуда (Windows Vista и новее)."""
    if len(data) < 24:
        return None
    ver = int.from_bytes(data[0:8], "little")
    size = int.from_bytes(data[8:16], "little")
    ft = int.from_bytes(data[16:24], "little")
    when = ft / 10_000_000 - 11_644_473_600 if ft else 0.0
    if ver == 2 and len(data) >= 28:
        n = int.from_bytes(data[24:28], "little")
        path = data[28:28 + 2 * n].decode("utf-16-le", "replace").split("\0")[0]
    elif ver == 1:
        path = data[24:24 + 520].decode("utf-16-le", "replace").split("\0")[0]
    else:
        return None
    return {"path": path, "size": size, "time": when}


def make_bin_info(path: str, size: int, when: float) -> bytes:
    """Обратное к parse_bin_info: нужно проверкам, чтобы собрать поддельную Корзину."""
    ft = int((when + 11_644_473_600) * 10_000_000)
    name = (path + "\0").encode("utf-16-le")
    return (2).to_bytes(8, "little") + size.to_bytes(8, "little") + ft.to_bytes(8, "little") + \
        (len(name) // 2).to_bytes(4, "little") + name


def scan_bin(bindir: str, original: str, since: float) -> dict | None:
    want = os.path.normcase(os.path.abspath(original))
    best = None
    try:
        sids = os.listdir(bindir)
    except OSError:
        return None
    for sid in sids:
        d = os.path.join(bindir, sid)
        try:
            names = os.listdir(d)
        except OSError:  # чужая папка в Корзине: Windows туда не пускает, и правильно
            continue
        for name in names:
            if not name.upper().startswith("$I"):
                continue
            try:
                with open(os.path.join(d, name), "rb") as f:
                    info = parse_bin_info(f.read(4096))
            except OSError:
                continue
            if not info or os.path.normcase(os.path.abspath(info["path"])) != want or info["time"] < since - 5:
                continue
            r = os.path.join(d, "$R" + name[2:])
            if not os.path.exists(r):
                continue
            if best is None or info["time"] > best["time"]:
                best = {"i": os.path.join(d, name), "r": r, "time": info["time"], "size": info["size"],
                        "path": info["path"]}
    return best


def restore_from_bin(found: dict, target: str) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.rename(found["r"], target)
    try:
        os.remove(found["i"])
    except OSError:
        log.exception("bin info left %s", found["i"])


# ------------------------------------------------------------------ журнал действий
class Journal:
    """Каждое действие одной строкой JSON: что, откуда, куда, когда, получилось ли. Только
    дописывается; отмена тоже запись, со ссылкой на отменённое."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def add(self, entry: dict) -> dict:
        e = {"id": "a" + time.strftime("%Y%m%d%H%M%S") + secrets.token_hex(3), "time": time.time()}
        e.update(entry)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            self._shrink()
        return e

    def _shrink(self) -> None:
        try:
            if self.path.stat().st_size <= LOG_MAX_BYTES:
                return
            lines = self.path.read_text("utf-8").splitlines()[-LOG_KEEP:]
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text("\n".join(lines) + "\n", "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("journal shrink")

    def all(self) -> list[dict]:
        try:
            text = self.path.read_text("utf-8")
        except OSError:
            return []
        out = []
        for line in text.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("id"):
                out.append(e)
        return out

    def get(self, eid: str) -> dict | None:
        for e in self.all():
            if e.get("id") == eid:
                return e
        return None


# ------------------------------------------------------------------ главное: проверки и действия
class Cleaner:
    """Проверить, спросить подтверждения, сделать, записать, уметь отменить."""

    def __init__(self, zones: Zones, journal_path, backend=None, clock=time.time):
        self.zones = zones
        self.journal = Journal(journal_path)
        self.backend = backend or (WinBackend() if IS_WINDOWS else DevBackend())
        self.clock = clock
        self._plans: dict[str, dict] = {}
        self._lock = threading.RLock()

    # -------------------------------------------------- проверка одного пути
    def check(self, path, deep: bool = True, stats: bool = True) -> dict:
        """stats=False: только «можно ли трогать», без обхода папки (размер, число файлов и база 1С глубоко
        внутри не проверяются). Для действия не годится: plan и execute всегда проверяют полностью."""
        p = str(path or "").strip().strip('"')
        out = {"path": p, "real": "", "name": os.path.basename(p.rstrip("\\/")) or p, "ok": False, "kind": "",
               "reason": "", "advice": "", "exists": False, "is_dir": False, "size": 0, "files": 0, "mtime": 0,
               "sig": None, "cloud": False, "cloud_only": False, "drive": "", "warnings": [], "can_trash": False,
               "trash_reason": "", "trash_warn": "", "can_quarantine": False, "quarantine_reason": "", "locked": []}

        def deny(kind, reason, advice=""):
            out.update(ok=False, kind=kind, reason=reason, advice=advice)
            return out
        if not p or not os.path.isabs(p):
            return deny("bad", "Непонятный путь.")
        if p.startswith("\\\\") and not p.startswith("\\\\?\\"):
            return deny("network", "Это сетевая папка: уборка сетевые диски не трогает.")
        z = self.zones
        if os.path.lexists(p) and is_link(p):
            return deny("link", "Это ссылка на другое место, а не сами файлы: уборка ссылки не трогает.")
        rp = real(p)
        rn = os.path.normcase(rp)
        out["real"] = rp
        try:
            st = os.lstat(rp)
        except OSError:
            return deny("missing", "Файла уже нет на этом месте.")
        out["exists"] = True
        out["is_dir"] = os.path.isdir(rp)
        root = z.root_of(rp)
        root_n = os.path.normcase(root)
        out["drive"] = self.backend.drive_kind(root)
        if out["drive"] == "network":
            return deny("network", "Это сетевой диск: уборка сетевые диски не трогает.")
        if out["drive"] not in ("fixed", "removable"):
            return deny("drive", "Этот диск уборка не трогает (это не жёсткий диск и не флешка).")
        parts = [x for x in rn.split(os.sep) if x]
        if any(x in SPECIAL_NAMES for x in parts):
            return deny("special", "Это служебный файл Windows: Корзина, подкачка, гибернация или точки восстановления.",
                        "Размер подкачки и гибернацию настраивают в Параметрах Windows, а не удалением файла.")
        for q in z.quarantine_dirs():
            if inside(rn, os.path.normcase(q)):
                return deny("quarantine", "Это карантин Репетитора: им управляют в панели «Карантин».")
        for o in z.own:
            if inside(rn, o):
                return deny("own", "Это папка самого Репетитора.")
        for w in z.windows:
            if inside(rn, w):
                old = os.path.basename(w).lower() in ("windows.old", "$windows.~bt", "$windows.~ws")
                return deny("system", "Это системная папка Windows, её трогает только сама Windows.",
                            "Прошлую версию Windows убирают так: Параметры → Система → Память → Временные файлы."
                            if old else "")
        for pr in z.programs:
            if inside(rn, pr):
                return deny("program", "Это папка установленной программы.",
                            "Программы удаляют через Параметры → Приложения, иначе останутся хвосты и сломанные ярлыки.")
        for pd in z.program_data:
            if inside(rn, pd):
                return deny("programdata", "Это общие данные программ (ProgramData): ими управляют сами программы.",
                            "Если программа больше не нужна, удали её через Параметры → Приложения.")
        if rn == root_n or rn + os.sep == root_n:
            return deny("root", "Это корень диска.")
        parent = os.path.dirname(rn)
        if parent == root_n.rstrip(os.sep) or parent + os.sep == root_n or parent == root_n:
            if root_n == z.system_root or root_n.rstrip(os.sep) == z.system_root.rstrip(os.sep):
                return deny("root", "Это лежит прямо в корне системного диска. Там же загрузочные файлы Windows, "
                                    "поэтому уборка корень системного диска не трогает совсем.")
            if self.backend.attrs(rp) & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM):
                return deny("root", "Это скрытый или системный файл в корне диска.")
        if z.users and inside(rn, z.users) and rn != z.users and not inside(rn, z.profile):
            first = rn[len(z.users):].lstrip(os.sep).split(os.sep)[0].lower()
            if first != "public":
                kind = "служебный профиль Windows" if first in SERVICE_PROFILES else "профиль другого пользователя"
                return deny("other_user", f"Это {kind} компьютера.")
        for c in z.containers:
            if rn == c:
                return deny("container", "Это сама папка «" + os.path.basename(p.rstrip("\\/")) + "», а не файл в ней. "
                                         "Убрать её целиком нельзя, можно то, что внутри.")
        protected = z.windows + z.programs + z.program_data + z.own + z.containers + [
            z.profile, z.users] + [os.path.normcase(q) for q in z.quarantine_dirs()]
        for x in protected:
            if x and x != rn and inside(x, rn):
                return deny("contains", "В этой папке лежит то, что трогать нельзя (системные папки, профиль, "
                                        "сама программа или её карантин).")
        for c1 in z.one_c:
            if inside(rn, c1):
                return deny("1c", "Это служебные файлы 1С: их уборка не трогает никогда.")
        if self.is_1c(rp):
            return deny("1c", "Это база 1С или её файлы: их уборка не трогает никогда.")
        out["cloud"] = any(inside(rn, c) for c in z.cloud) or any(
            x in CLOUD_NAMES or x.startswith("onedrive - ") for x in parts)
        attrs = self.backend.attrs(rp)
        out["cloud_only"] = bool(attrs & CLOUD_ONLY_ATTRS)
        if out["is_dir"]:
            size, files, mtime, has_1c, sample = tree_stats(rp, self.backend) if stats else (0, 0, st.st_mtime_ns, False, [])
            if has_1c:
                return deny("1c", "В этой папке есть база 1С: такую папку уборка не трогает.")
        else:
            size, files, mtime, sample = st.st_size, 1, st.st_mtime_ns, [rp]
        out.update(size=size, files=files, mtime=mtime / 1e9, sig=[size, files, mtime])
        if out["cloud"]:
            out["warnings"].append("Это облачная папка: удаление уйдёт и в облако, на все устройства.")
        if out["cloud_only"]:
            out["warnings"].append("Файл хранится только в облаке: место на диске он не занимает.")
        if deep:
            out["locked"] = self._locked(sample)
        out["ok"], out["kind"] = True, "ok"
        self._trash_ok(out, root)
        out["can_quarantine"] = True
        return out

    def is_1c(self, rp: str) -> bool:
        name = os.path.basename(rp).lower()
        if name.endswith(ONE_C_EXT) or name in ONE_C_NAMES:
            return True
        d = rp if os.path.isdir(rp) else os.path.dirname(rp)
        for _ in range(4):  # файл внутри папки базы (рядом с 1Cv8.1CD) тоже не трогаем
            try:
                if any(x.lower().endswith(".1cd") for x in os.listdir(d)):
                    return True
            except OSError:
                pass
            up = os.path.dirname(d)
            if up == d:
                break
            d = up
        return False

    def _locked(self, files: list[str]) -> list[str]:
        try:
            return self.backend.locked_by(files[:LOCK_CHECK_FILES])
        except Exception:
            log.exception("locked_by")
            return []

    def _trash_ok(self, out: dict, root: str) -> None:
        if out["drive"] != "fixed":
            out["trash_reason"] = "На этом диске нет Корзины: Windows удалила бы безвозвратно. Только в карантин."
            return
        try:
            enabled, cap, used = self.backend.bin_limits(root)
        except Exception:
            log.exception("bin limits")
            enabled, cap, used = False, None, None
        if not enabled:
            out["trash_reason"] = "Корзина на этом диске выключена: Windows удалила бы безвозвратно. Только в карантин."
            return
        if cap is not None and out["size"] > cap * BIN_MARGIN:
            out["trash_reason"] = ("Это больше предела Корзины на этом диске (" + human(cap) + "): Windows удалила бы "
                                   "безвозвратно. Только в карантин.")
            return
        out["can_trash"] = True
        if cap is not None and used is not None and used + out["size"] > cap:
            out["trash_warn"] = "Корзина почти полная: чтобы освободить место, Windows сотрёт из неё самые старые файлы."

    # -------------------------------------------------- план и подтверждение
    def plan(self, paths: list) -> dict:
        """Проверить выбранное и выдать одноразовый ключ: по нему (и только по нему) можно
        выполнить действие. Вложенное в уже выбранную папку отбрасывается."""
        seen, items = set(), []
        for p in paths or []:
            c = self.check(p)
            key = os.path.normcase(c["real"] or c["path"])
            if key in seen:
                continue
            seen.add(key)
            items.append(c)
        reals = [os.path.normcase(c["real"]) for c in items if c["ok"]]
        items = [c for c in items if not (c["ok"] and any(
            r != os.path.normcase(c["real"]) and inside(os.path.normcase(c["real"]), r) for r in reals))]
        for i, c in enumerate(items):
            c["id"] = str(i)
        token = secrets.token_urlsafe(16)
        with self._lock:
            now = self.clock()
            self._plans = {k: v for k, v in self._plans.items() if now - v["time"] < PLAN_TTL}
            self._plans[token] = {"time": now, "items": {c["id"]: c for c in items}}
        return {"token": token, "items": items}

    def execute(self, token: str, ids: list, action: str, hwnd=None) -> dict:
        """Выполнить подтверждённое. Перед каждым файлом всё проверяется заново: на месте ли,
        не изменился ли с момента проверки, не занят ли."""
        if action not in ("trash", "quarantine"):
            return {"error": "Неизвестное действие."}
        with self._lock:
            plan = self._plans.pop(str(token or ""), None)
            if not plan or self.clock() - plan["time"] > PLAN_TTL:
                return {"error": "Подтверждение устарело: выбери файлы ещё раз."}
            batch = secrets.token_hex(4)
            results = []
            for i in ids or []:
                snap = plan["items"].get(str(i))
                if not snap:
                    continue
                results.append(self._do(snap, action, batch, hwnd))
        done = [r for r in results if r.get("ok")]
        return {"ok": True, "results": results, "done": len(done), "failed": len(results) - len(done),
                "freed": sum(r.get("size", 0) for r in done), "to_bin": action == "trash" and bool(done)}

    def _do(self, snap: dict, action: str, batch: str, hwnd) -> dict:
        res = {"path": snap["path"], "name": snap["name"], "ok": False, "error": "", "size": snap.get("size", 0)}
        if not snap.get("ok"):
            res["error"] = snap.get("reason") or "Это трогать нельзя."
            return res
        fresh = self.check(snap["path"])
        if not fresh["ok"]:
            res["error"] = fresh["reason"]
            return res
        if fresh["sig"] != snap["sig"]:
            res["error"] = "Файл изменился с момента проверки (размер или дата). Проверь его ещё раз."
            return res
        if fresh["locked"]:
            res["error"] = "Файл сейчас открыт: " + ", ".join(fresh["locked"]) + ". Закрой и попробуй снова."
            return res
        entry = {"action": action, "path": fresh["real"], "name": fresh["name"], "size": fresh["size"],
                 "is_dir": fresh["is_dir"], "files": fresh["files"], "batch": batch}
        if action == "trash":
            if not fresh["can_trash"]:
                res["error"] = fresh["trash_reason"] or "В Корзину нельзя."
                return res
            t0 = self.clock()
            ok, aborted, err = self.backend.recycle(fresh["real"], hwnd)
            if ok and os.path.lexists(fresh["real"]):
                ok, err = False, "Windows ответила, что готово, но файл на месте."
            if not ok:
                res["error"] = err
                self.journal.add(dict(entry, ok=False, error=err))
                return res
            found = None
            try:
                found = self.backend.bin_find(fresh["real"], t0)
            except Exception:
                log.exception("bin_find")
            e = self.journal.add(dict(entry, ok=True, to="bin", in_bin=bool(found)))
            res.update(ok=True, entry=e["id"], in_bin=bool(found))
            return res
        item, err = self._to_quarantine(fresh)
        if err:
            res["error"] = err
            self.journal.add(dict(entry, ok=False, error=err))
            return res
        e = self.journal.add(dict(entry, ok=True, to=item["path"], item=item["id"], qroot=item["qroot"]))
        res.update(ok=True, entry=e["id"], item=item["id"])
        return res

    # -------------------------------------------------- карантин
    def _to_quarantine(self, c: dict) -> tuple[dict | None, str]:
        q = self.zones.quarantine_for(c["real"])
        try:
            new = not os.path.isdir(q)
            os.makedirs(q, exist_ok=True)
            if new and q != self.zones.quarantine_home:
                self.backend.hide(q)
        except OSError as e:
            return None, f"Не получилось создать папку карантина: {e.strerror or e}."
        iid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        cell = os.path.join(q, iid)
        dst = os.path.join(cell, c["name"])
        try:
            os.mkdir(cell)
            os.rename(c["real"], dst)
        except OSError as e:
            try:
                os.rmdir(cell)
            except OSError:
                pass
            if getattr(e, "errno", None) == 18:  # EXDEV: другой том, мгновенно не перенести
                return None, "Это другой том, мгновенно перенести нельзя. Ничего не тронуто."
            return None, "Windows не дала перенести (файл открыт или нет прав). Ничего не тронуто."
        info = {"id": iid, "name": c["name"], "original": c["real"], "time": self.clock(), "size": c["size"],
                "is_dir": c["is_dir"], "files": c["files"], "reminded": 0}
        try:
            _write_json(Path(cell) / INFO_NAME, info)
        except OSError:
            log.exception("quarantine info")
        return dict(info, path=dst, qroot=q), ""

    def quarantine(self) -> list[dict]:
        """Что сейчас в карантине (по папкам на дисках, а не по журналу: так надёжнее)."""
        items = []
        for q in self.zones.quarantine_dirs():
            if self.backend.drive_kind(self.zones.root_of(q)) not in ("fixed", "removable"):
                continue  # сетевой или пустой дисковод: не ждём его при каждом взгляде на карантин
            try:
                cells = os.listdir(q)
            except OSError:
                continue
            for cell in cells:
                d = os.path.join(q, cell)
                info = _read_json(Path(d) / INFO_NAME)
                if not isinstance(info, dict) or not info.get("name"):
                    continue
                path = os.path.join(d, info["name"])
                if not os.path.lexists(path):
                    continue
                items.append(dict(info, path=path, cell=d, qroot=q))
        items.sort(key=lambda x: x.get("time", 0), reverse=True)
        return items

    def _item(self, iid: str) -> dict | None:
        for it in self.quarantine():
            if it["id"] == iid:
                return it
        return None

    @staticmethod
    def _free_name(target: str, tag: str = "из карантина") -> str:
        if not os.path.lexists(target):
            return target
        base, ext = os.path.splitext(target)
        if os.path.isdir(target):
            base, ext = target, ""
        for n in range(1, 1000):
            cand = f"{base} ({tag}{'' if n == 1 else ' ' + str(n)}){ext}"
            if not os.path.lexists(cand):
                return cand
        raise OSError("нет свободного имени")

    def _drop_cell(self, cell: str) -> None:
        try:
            os.remove(os.path.join(cell, INFO_NAME))
        except OSError:
            pass
        try:
            os.rmdir(cell)
        except OSError:
            log.exception("quarantine cell left %s", cell)

    def restore(self, iid: str) -> dict:
        with self._lock:
            it = self._item(str(iid))
            if not it:
                return {"error": "В карантине этого уже нет."}
            try:
                target = self._free_name(it["original"])
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.rename(it["path"], target)
            except OSError:
                return {"error": "Не получилось вернуть: место занято или нет прав. В карантине всё как было."}
            self._drop_cell(it["cell"])
            e = self.journal.add({"action": "restore", "path": target, "name": it["name"], "size": it.get("size", 0),
                                  "is_dir": it.get("is_dir", False), "item": it["id"], "ok": True,
                                  "renamed": target != it["original"]})
            return {"ok": True, "path": target, "renamed": target != it["original"], "entry": e["id"]}

    def purge(self, iids: list, hwnd=None) -> dict:
        """Из карантина в Корзину. Если прежнее место свободно, сначала возвращаем файл туда:
        тогда Корзина покажет настоящее «Исходное расположение», и вернуть его можно как обычно."""
        results = []
        with self._lock:
            for iid in iids or []:
                it = self._item(str(iid))
                if not it:
                    results.append({"id": iid, "ok": False, "error": "В карантине этого уже нет."})
                    continue
                results.append(self._purge_one(it, hwnd))
        done = [r for r in results if r.get("ok")]
        return {"ok": True, "results": results, "done": len(done), "failed": len(results) - len(done),
                "freed": sum(r.get("size", 0) for r in done)}

    def _purge_one(self, it: dict, hwnd) -> dict:
        res = {"id": it["id"], "name": it["name"], "ok": False, "error": "", "size": it.get("size", 0)}
        root = self.zones.root_of(it["path"])
        probe = {"drive": self.backend.drive_kind(root), "size": it.get("size", 0), "can_trash": False,
                 "trash_reason": "", "trash_warn": ""}
        self._trash_ok(probe, root)
        if not probe["can_trash"]:
            res["error"] = probe["trash_reason"]
            return res
        locked = self._locked([it["path"]] if not it.get("is_dir") else tree_stats(it["path"], self.backend)[4])
        if locked:
            res["error"] = "Файл сейчас открыт: " + ", ".join(locked) + "."
            return res
        src, back = it["path"], False
        orig = it["original"]
        if os.path.isdir(os.path.dirname(orig)) and not os.path.lexists(orig):
            try:
                os.rename(src, orig)
                src, back = orig, True
            except OSError:
                src = it["path"]
        t0 = self.clock()
        ok, aborted, err = self.backend.recycle(src, hwnd)
        if ok and os.path.lexists(src):
            ok, err = False, "Windows ответила, что готово, но файл на месте."
        if not ok:
            if back:  # не вышло: кладём обратно в карантин, как было
                try:
                    os.rename(src, it["path"])
                except OSError:
                    log.exception("purge rollback")
            res["error"] = err
            return res
        try:
            found = self.backend.bin_find(src, t0)
        except Exception:
            found = None
        self._drop_cell(it["cell"])
        info = {k: it.get(k) for k in ("id", "name", "original", "time", "size", "is_dir", "files")}
        e = self.journal.add({"action": "purge", "path": src, "name": it["name"], "size": it.get("size", 0),
                              "is_dir": it.get("is_dir", False), "item": it["id"], "ok": True, "to": "bin",
                              "in_bin": bool(found), "from_quarantine": not back, "info": info,
                              "cell": it["cell"]})
        res.update(ok=True, entry=e["id"], in_bin=bool(found))
        return res

    # -------------------------------------------------- журнал и отмена
    def log(self, limit: int = 300) -> list[dict]:
        entries = self.journal.all()
        undone = {e.get("of") for e in entries if e.get("action") == "undo" and e.get("ok")}
        q = {it["id"] for it in self.quarantine()}
        out = []
        for e in reversed(entries):
            e = dict(e)
            e["undone"] = e["id"] in undone
            e["undoable"] = bool(e.get("ok") and not e["undone"] and (
                (e.get("action") == "quarantine" and e.get("item") in q)
                or (e.get("action") in ("trash", "purge") and e.get("in_bin"))))
            out.append(e)
            if len(out) >= limit:
                break
        return out

    def undo(self, eid: str) -> dict:
        with self._lock:
            e = self.journal.get(str(eid))
            if not e:
                return {"error": "Этого действия нет в журнале."}
            if any(x.get("action") == "undo" and x.get("of") == e["id"] and x.get("ok") for x in self.journal.all()):
                return {"error": "Это действие уже отменено."}
            act = e.get("action")
            if not e.get("ok") or act not in ("quarantine", "trash", "purge"):
                return {"error": "Это действие отменить нельзя."}
            if act == "quarantine":
                r = self.restore(e.get("item", ""))
                if r.get("error"):
                    return r
                self.journal.add({"action": "undo", "of": e["id"], "ok": True, "path": r["path"],
                                  "name": e.get("name", "")})
                return {"ok": True, "path": r["path"], "renamed": r.get("renamed", False)}
            found = None
            try:
                found = self.backend.bin_find(e["path"], e.get("time", 0) - 60)
            except Exception:
                log.exception("bin_find")
            if not found:
                return {"error": "В Корзине этого уже нет: похоже, её очистили. Вернуть нельзя."}
            try:
                if act == "purge" and e.get("from_quarantine") and e.get("cell"):
                    os.makedirs(e["cell"], exist_ok=True)  # было в карантине: туда и возвращаем
                    target = os.path.join(e["cell"], e.get("name", ""))
                    self.backend.bin_restore(found, target)
                    if isinstance(e.get("info"), dict):
                        _write_json(Path(e["cell"]) / INFO_NAME, dict(e["info"], reminded=self.clock()))
                else:
                    target = self._free_name(e["path"], "из Корзины")
                    self.backend.bin_restore(found, target)
            except OSError as ex:
                return {"error": f"Не получилось достать из Корзины: {ex.strerror or ex}."}
            self.journal.add({"action": "undo", "of": e["id"], "ok": True, "path": target, "name": e.get("name", "")})
            return {"ok": True, "path": target, "renamed": target != e["path"]}

    # -------------------------------------------------- напоминание о карантине
    def due(self, days: int, now: float | None = None) -> list[dict]:
        now = self.clock() if now is None else now
        span = max(1, int(days or 7)) * 86400
        return [it for it in self.quarantine()
                if now - it.get("time", now) >= span and now - (it.get("reminded") or 0) >= span]

    def snooze(self, iids: list, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        n = 0
        for it in self.quarantine():
            if it["id"] in set(map(str, iids or [])):
                try:
                    _write_json(Path(it["cell"]) / INFO_NAME,
                                {k: v for k, v in dict(it, reminded=now).items() if k not in ("path", "cell", "qroot")})
                    n += 1
                except OSError:
                    log.exception("snooze")
        return n


def tree_stats(path: str, backend=None) -> tuple[int, int, int, bool, list[str]]:
    """Размер папки, сколько в ней файлов, самая свежая дата (нс), есть ли база 1С и первые
    файлы для проверки «занят ли». Ссылки и связи папок не раскрываются: иначе обход ушёл бы
    туда, куда они ведут."""
    size = files = 0
    newest = 0
    has_1c = False
    sample: list[str] = []
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_symlink() or (getattr(e, "is_junction", None) and e.is_junction()):
                        continue
                    st = e.stat(follow_symlinks=False)
                    if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT and getattr(
                            st, "st_reparse_tag", 0) in (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK, 0):
                        continue
                    newest = max(newest, st.st_mtime_ns)
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                    size += st.st_size
                    files += 1
                    if e.name.lower().endswith(".1cd"):
                        has_1c = True
                    if len(sample) < LOCK_CHECK_FILES:
                        sample.append(e.path)
                except OSError:
                    continue
    return size, files, newest, has_1c, sample
