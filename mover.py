"""Переселение на HDD (этап 4): только советы. Сам ничего не переносит.

Код собирает: диски и их тип (SSD или HDD), установленные программы с размером и последним
запуском, приложения Microsoft Store, игры Steam и Epic, службы и драйверы, папку ComfyUI.
ИИ делит список на «оставить на SSD», «можно на HDD» и «не трогать» и подсказывает способ,
подстраховщик проверяет весь список, итог по каждой программе самый осторожный.

Жёсткие правила кода (их ИИ не отменит): программа со службой или драйвером только «не трогать»;
способ переноса зависит от того, откуда программа (Steam переносит сам Steam, Store сами Параметры);
то, что уже на HDD, модели не отправляется.
"""
from __future__ import annotations

import codecs
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import advisor
import core

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
VERDICTS = ("move_hdd", "keep_ssd", "dont_touch")          # от смелого к осторожному
CAUTION = {v: i for i, v in enumerate(VERDICTS)}
METHODS = ("steam_move", "store_move", "epic_move", "reinstall", "update_to_hdd", "junction", "comfy_models", "none")
RISKS = ("low", "medium", "high")
BATCH = 25         # программ за один вопрос: ответ короче и приходит быстрее
SIZE_BUDGET = 90.0       # секунд на подсчёт размеров папок всего
ANTICHEAT = ("easyanticheat", "battleye", "eac", "vanguard", "nprotect", "xigncode")
NO_SIZE = -1


# ------------------------------------------------------------------ разбор форматов
def parse_vdf(text: str) -> dict:
    """Формат Valve (libraryfolders.vdf, appmanifest_*.acf): "ключ" "значение" и "ключ" { … }."""
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text)
    pos = 0

    def block():
        nonlocal pos
        out = {}
        while pos < len(tokens):
            s, br = tokens[pos]
            if br == "}":
                pos += 1
                return out
            if br == "{":  # скобка без ключа: пропускаем
                pos += 1
                block()
                continue
            key = s
            pos += 1
            if pos >= len(tokens):
                break
            s2, br2 = tokens[pos]
            if br2 == "{":
                pos += 1
                out[key] = block()
            else:
                out[key] = s2.replace("\\\\", "\\")
                pos += 1
        return out
    return block()


def rot13(s: str) -> str:
    return codecs.decode(s, "rot13")


KNOWN_GUIDS = {
    "{6D809377-6AF0-444B-8957-A3773F02200E}": "ProgramW6432",
    "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}": "ProgramFiles(x86)",
    "{905E63B6-C1BF-494E-B29C-65B732D3D21A}": "ProgramFiles",
    "{F38BF404-1D43-42F2-9305-67DE0B28FC23}": "SystemRoot",
    "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}": "SystemRoot\\System32",
}


def userassist_path(name: str, env=None) -> str:
    """Имя из UserAssist (уже без ROT13): {GUID}\\App\\x.exe → настоящий путь."""
    env = env if env is not None else os.environ
    m = re.match(r"(\{[0-9A-Fa-f-]{36}\})(.*)", name)
    if m:
        var = KNOWN_GUIDS.get(m.group(1).upper())
        if not var:
            return ""
        if "\\" in var:
            v, rest = var.split("\\", 1)
            base = env.get(v, "") + "\\" + rest
        else:
            base = env.get(var) or (env.get("ProgramFiles", "") if var == "ProgramW6432" else "")
        return (base + m.group(2)) if base else ""
    return name if re.match(r"[A-Za-z]:\\", name) else ""


def filetime_to_unix(ft: int) -> float:
    return (ft - 116444736000000000) / 10_000_000 if ft > 116444736000000000 else 0.0


def parse_userassist_value(data: bytes) -> float:
    """Время последнего запуска из 72-байтной записи UserAssist (Windows 7 и новее)."""
    if len(data) >= 68:
        return filetime_to_unix(struct.unpack_from("<Q", data, 60)[0])
    return 0.0


def service_path(cmd: str) -> str:
    """Путь к файлу из командной строки службы или драйвера."""
    s = (cmd or "").strip()
    if not s:
        return ""
    if s.startswith('"'):
        s = s[1:].split('"', 1)[0]
    else:
        m = re.match(r"(.+?\.(?:exe|sys|dll))\b", s, re.I)
        s = m.group(1) if m else s.split(" ")[0]
    root = os.environ.get("SystemRoot", "C:\\Windows")
    s = re.sub(r"^\\\?\?\\", "", s)
    s = re.sub(r"^\\SystemRoot\\", lambda m: root + "\\", s, flags=re.I)
    if re.match(r"^system32\\", s, re.I):
        s = root + "\\" + s
    return s


def inside(path: str, folder: str) -> bool:
    if not path or not folder or len(folder) < 4:
        return False
    p = os.path.normcase(os.path.normpath(path))
    f = os.path.normcase(os.path.normpath(folder)).rstrip("\\/")
    return p == f or p.startswith(f + os.sep)


def real_drive(path: str) -> str:
    """Диск, где папка лежит на самом деле: после переноса со ссылкой адрес на C:, а файлы на HDD."""
    if not path:
        return ""
    try:
        return drive_of(os.path.realpath(path)) or drive_of(path)
    except (OSError, ValueError):
        return drive_of(path)


def drive_of(path: str) -> str:
    m = re.match(r"([A-Za-z]:)", path or "")
    return m.group(1).upper() if m else ""


def tree_size(path: str, deadline: float) -> int:
    """Размер папки без перехода по ссылкам. Не успели или саму папку не открыть: NO_SIZE."""
    total, stack, first = 0, [path], True
    while stack:
        if time.monotonic() > deadline:
            return NO_SIZE
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            if first:  # саму папку не прочитать (например, без прав): размер неизвестен, а не ноль
                return NO_SIZE
            continue
        first = False
        try:
            with it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if IS_WINDOWS and e.stat(follow_symlinks=False).st_file_attributes & 0x400:
                                continue  # точка соединения
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


MS_STORE = ("microsoft", "windows", "clipchamp")  # издатели системных приложений Store
MS_STORE_MIN = 500 * 1024 ** 2


CACHE_PLACES = ("\\package cache\\", "\\windows\\installer\\", "\\installshield installation information\\",
                "\\temp\\", "\\downloaded installations\\")


def cache_place(path: str) -> bool:
    """Папка кэша установщика (значок программы часто лежит там): размер её не про программу."""
    p = "\\" + (path or "").lower().replace("/", "\\").strip("\\") + "\\"
    return any(c in p for c in CACHE_PLACES)


def system_store_app(it: dict) -> bool:
    """Мелкое системное приложение Store (WindowsStore, расширения форматов): переносить нечего, только шум.
    Большие приложения Microsoft (игры Xbox) остаются."""
    return (it.get("kind") == "store" and str(it.get("publisher") or "").lower().startswith(MS_STORE)
            and (it.get("size") or 0) < MS_STORE_MIN)


def has_anticheat(path: str) -> bool:
    try:
        names = [n.lower() for n in os.listdir(path)]
    except OSError:
        return False
    return any(any(a in n for a in ANTICHEAT) for n in names)


# ------------------------------------------------------------------ сбор (Windows)
def _ps_json(script: str, timeout: float = 60):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
                           capture_output=True, timeout=timeout, creationflags=0x08000000)
        out = r.stdout.decode("utf-8", "replace").strip()
        if not out:
            return []
        data = json.loads(out)
        return data if isinstance(data, list) else [data]
    except Exception:
        log.exception("powershell")
        return []


# ------------------------------------------------------------------ диски: SSD или HDD
# Главный способ как у самой Windows (оптимизация дисков): буква → её физические диски
# (IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, работает и для составных томов) → есть ли у диска
# «задержка поиска», то есть вращающиеся пластины (StorageDeviceSeekPenaltyProperty). Устройство
# открывается без права чтения: только вопросы, ни одного байта с диска. Запасной путь: PowerShell.
# Тип можно поправить руками (config.json, "disk_types": {"D:": "HDD"}): плашка диска в окне.
DRIVE_FIXED = 3
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x00560000
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
PROP_DEVICE, PROP_SEEK_PENALTY = 0, 7
BUS_NAMES = {1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "1394", 5: "SSA", 6: "Fibre", 7: "USB", 8: "RAID", 9: "iSCSI",
             10: "SAS", 11: "SATA", 12: "SD", 13: "MMC", 14: "Virtual", 15: "FileBackedVirtual", 16: "Spaces",
             17: "NVMe", 18: "SCM", 19: "UFS"}
SSD_MODEL = re.compile(r"\bSSD\b|NVME|\bSNV\d|\bSN\d{3}|\bSA\d{3}|\bSX\d{4}|\bMZ-|\b9[789]0 (EVO|PRO)|"
                       r"\bCT\d+(MX|BX|P\d)|\bA400\b|\bM\.2\b", re.I)
HDD_MODEL = re.compile(r"^(WDC )?WD\d{2,}[A-Z]{2,}|^ST\d{3,}[A-Z]{2}|\bHGST\b|^TOSHIBA (DT|MQ|HDW|MG)|\bHDWD|"
                       r"\bHDD\b|\bBARRACUDA\b|\bIRONWOLF\b", re.I)


def classify(penalty, bus: str = "", model: str = "") -> str:
    """SSD, HDD или «?». Задержка поиска самая надёжная примета; без неё шина и название модели."""
    if penalty is True:
        return "HDD"
    if penalty is False:
        return "SSD"
    if (bus or "").upper() in ("NVME", "SCM"):
        return "SSD"
    if SSD_MODEL.search(model or ""):
        return "SSD"
    if HDD_MODEL.search((model or "").strip()):
        return "HDD"
    return "?"


def combine(kinds: list[str]) -> str:
    """Тип буквы из типов её дисков: если хоть один HDD, том работает со скоростью HDD."""
    if "HDD" in kinds:
        return "HDD"
    if kinds and all(k == "SSD" for k in kinds):
        return "SSD"
    return "?"


def parse_extents(raw: bytes) -> list[int]:
    """Номера физических дисков из VOLUME_DISK_EXTENTS (DWORD, выравнивание, по 24 байта на кусок)."""
    if not raw or len(raw) < 4:
        return []
    n = struct.unpack_from("<I", raw, 0)[0]
    out = []
    for i in range(n):
        off = 8 + 24 * i
        if off + 4 > len(raw):
            break
        out.append(struct.unpack_from("<I", raw, off)[0])
    return list(dict.fromkeys(out))


def parse_device(raw: bytes) -> tuple[str, str]:
    """Шина и название модели из STORAGE_DEVICE_DESCRIPTOR."""
    if not raw or len(raw) < 36:
        return "", ""

    def text(off):
        if not off or off >= len(raw):
            return ""
        return raw[off:raw.index(b"\0", off) if b"\0" in raw[off:] else len(raw)].decode("ascii", "replace").strip()
    vendor_off, product_off, _rev, _serial, bus = struct.unpack_from("<IIIII", raw, 12)
    vendor, product = text(vendor_off), text(product_off)
    model = (vendor + " " + product).strip() if vendor and not product.upper().startswith(vendor.upper()) else product
    return BUS_NAMES.get(bus, ""), model


def parse_penalty(raw: bytes):
    if not raw or len(raw) < 9:
        return None
    return bool(raw[8])


class _Win:
    """Вопросы устройствам Windows. Открывает без права чтения и сразу закрывает."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes, self.wt = ctypes, wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                  wintypes.DWORD, wintypes.HANDLE]
        k.DeviceIoControl.restype = wintypes.BOOL
        k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        self.k = k
        self.invalid = ctypes.c_void_p(-1).value

    def ask(self, path: str, code: int, inbuf: bytes = b"", size: int = 4096) -> bytes | None:
        h = self.k.CreateFileW(path, 0, 3, None, 3, 0, None)  # 0: без чтения и записи; 3: общий доступ, OPEN_EXISTING
        if not h or h == self.invalid:
            return None
        try:
            ib = self.ctypes.create_string_buffer(inbuf, len(inbuf)) if inbuf else None
            ob = self.ctypes.create_string_buffer(size)
            got = self.wt.DWORD(0)
            ok = self.k.DeviceIoControl(h, code, self.ctypes.byref(ib) if ib is not None else None, len(inbuf),
                                        self.ctypes.byref(ob), size, self.ctypes.byref(got), None)
            return ob.raw[:got.value] if ok else None
        finally:
            self.k.CloseHandle(h)

    def fixed_letters(self) -> list[str]:
        mask = self.k.GetLogicalDrives()
        out = []
        for i in range(26):
            if mask & (1 << i):
                letter = chr(65 + i) + ":"
                if self.k.GetDriveTypeW(letter + "\\") == DRIVE_FIXED:
                    out.append(letter)
        return out


def _query(prop: int) -> bytes:
    return struct.pack("<ii4x", prop, 0)  # STORAGE_PROPERTY_QUERY: что спросить, стандартный вопрос


def disks_native() -> list[dict]:
    w = _Win()
    out, cache = [], {}
    for letter in w.fixed_letters():
        nums = parse_extents(w.ask("\\\\.\\" + letter, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS))
        kinds, models, buses = [], [], []
        for n in nums:
            if n not in cache:
                dev = "\\\\.\\PhysicalDrive%d" % n
                penalty = parse_penalty(w.ask(dev, IOCTL_STORAGE_QUERY_PROPERTY, _query(PROP_SEEK_PENALTY), 64))
                bus, model = parse_device(w.ask(dev, IOCTL_STORAGE_QUERY_PROPERTY, _query(PROP_DEVICE), 1024))
                cache[n] = (classify(penalty, bus, model), model, bus, penalty)
            kind, model, bus, _ = cache[n]
            kinds.append(kind)
            models.append(model)
            buses.append(bus)
        out.append({"letter": letter, "kind": combine(kinds), "model": " + ".join(m for m in models if m),
                    "bus": "/".join(dict.fromkeys(b for b in buses if b)), "disks": nums})
    log.info("disks: %s", [(d["letter"], d["kind"], d["model"], d["bus"], d["disks"],
                            [cache[n][3] for n in d["disks"] if n in cache]) for d in out])
    return out


PS_DISKS = ("$pd=@(Get-PhysicalDisk); Get-Partition | Where-Object { $_.DriveLetter -and [int][char]$_.DriveLetter -ne 0 } "
            "| ForEach-Object { $p=$_; $disk=Get-Disk -Number $p.DiskNumber -ErrorAction SilentlyContinue; "
            "$m=$pd | Where-Object { $_.DeviceId -eq [string]$p.DiskNumber } | Select-Object -First 1; "
            "if (-not $m -and $disk -and $disk.SerialNumber) { $m=$pd | Where-Object { $_.SerialNumber -and "
            "$_.SerialNumber.Trim() -eq $disk.SerialNumber.Trim() } | Select-Object -First 1 }; "
            "[pscustomobject]@{letter=[string]$p.DriveLetter; media=[string]$m.MediaType; spindle=[string]$m.SpindleSpeed; "
            "bus=[string]$m.BusType; model=[string]$(if ($disk) { $disk.FriendlyName } else { $m.FriendlyName })} } "
            "| ConvertTo-Json -Compress")


def ps_kind(d: dict) -> str:
    """Тип по ответу PowerShell: MediaType, скорость вращения, шина, модель."""
    media = (d.get("media") or "").upper()
    if media == "HDD":
        return "HDD"
    spin = str(d.get("spindle") or "").strip()
    if spin.isdigit() and 0 < int(spin) < 100000:  # 5400, 7200: вращается
        return "HDD"
    if media in ("SSD", "SCM"):
        return "SSD"
    return classify(None, d.get("bus") or "", d.get("model") or "")


def disks_ps() -> list[dict]:
    out = []
    for d in _ps_json(PS_DISKS):
        letter = (d.get("letter") or "").strip().upper()
        if len(letter) == 1 and letter.isalpha():
            out.append({"letter": letter + ":", "kind": ps_kind(d), "model": d.get("model") or "",
                        "bus": d.get("bus") or "", "disks": []})
    log.info("disks (PowerShell): %s", out)
    return out


def disks() -> list[dict]:
    if not IS_WINDOWS:
        return []
    try:
        found = disks_native()
    except Exception:
        log.exception("disks native")
        found = []
    unknown = [d["letter"] for d in found if d["kind"] == "?"]
    if not found or unknown:  # прямой способ не ответил: спросим PowerShell
        ps = {d["letter"]: d for d in disks_ps()}
        if not found:
            found = list(ps.values())
        for d in found:
            if d["kind"] == "?" and d["letter"] in ps:
                d["kind"] = ps[d["letter"]]["kind"]
                d["model"] = d["model"] or ps[d["letter"]]["model"]
    if not found:  # ни один способ не ответил: хотя бы буквы, чтобы тип можно было выбрать руками
        try:
            found = [{"letter": x, "kind": "?", "model": "", "bus": "", "disks": []} for x in _Win().fixed_letters()]
        except Exception:
            log.exception("disk letters")
    for d in found:
        try:
            u = shutil.disk_usage(d["letter"] + "\\")
            d["total"], d["free"] = u.total, u.free
        except OSError:
            d["total"] = d["free"] = 0
    return found


def apply_kinds(data: dict, overrides: dict | None) -> dict:
    """Тип дисков с поправками руками и тип у каждой программы. Можно звать повторно: определённый
    сам тип хранится в «auto»."""
    over = {str(k).upper(): v for k, v in (overrides or {}).items() if v in ("SSD", "HDD")}
    for d in data.get("disks", []):
        d.setdefault("auto", d.get("kind", "?"))
        d["manual"] = d["letter"] in over
        d["kind"] = over.get(d["letter"], d["auto"])
    kinds = {d["letter"]: d["kind"] for d in data.get("disks", [])}
    for it in data.get("items", []):
        it["media"] = kinds.get(it.get("drive") or "", "?") if it.get("drive") else "?"
    data["has_hdd"] = any(d["kind"] == "HDD" for d in data.get("disks", []))
    data["has_ssd"] = any(d["kind"] == "SSD" for d in data.get("disks", []))
    return data


def registry_programs() -> list[dict]:
    if not IS_WINDOWS:
        return []
    import winreg
    out, seen = [], set()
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
                    sub = winreg.EnumKey(k, i)
                    with winreg.OpenKey(k, sub) as s:
                        def g(name, default=""):
                            try:
                                return winreg.QueryValueEx(s, name)[0]
                            except OSError:
                                return default
                        name = str(g("DisplayName") or "").strip()
                        if not name or g("SystemComponent", 0) == 1 or g("ParentKeyName") \
                                or str(g("ReleaseType")) in ("Update", "Hotfix", "Security Update") \
                                or sub.startswith("Steam App "):
                            continue
                        loc = str(g("InstallLocation") or "").strip().strip('"')
                        guessed = False
                        if not loc:
                            icon = str(g("DisplayIcon") or "").split(",")[0].strip().strip('"')
                            loc = os.path.dirname(icon) if icon.lower().endswith(".exe") else ""
                            guessed = bool(loc)
                        if cache_place(loc):  # значок из кэша установщика: это не папка программы
                            loc, guessed = "", False
                        key_ = (name.lower(), os.path.normcase(loc))
                        if key_ in seen:
                            continue
                        seen.add(key_)
                        est = g("EstimatedSize", 0)
                        out.append({"kind": "program", "name": name, "publisher": str(g("Publisher") or ""),
                                    "version": str(g("DisplayVersion") or ""), "location": loc,
                                    "installed": str(g("InstallDate") or ""),
                                    "est_size": int(est) * 1024 if isinstance(est, int) else 0, "guessed": guessed})
                except OSError:
                    continue
    return out


PS_STORE = ("Get-AppxPackage | Where-Object { -not $_.IsFramework -and $_.SignatureKind -eq 'Store' } | "
            "Select-Object Name,PackageFamilyName,InstallLocation,Version | ConvertTo-Json -Compress")


def store_apps() -> list[dict]:
    out = []
    for a in _ps_json(PS_STORE) if IS_WINDOWS else []:
        name = str(a.get("Name") or "")
        if not name:
            continue
        pretty = re.sub(r"^[A-Za-z0-9]+\.", "", name).replace(".", " ")
        out.append({"kind": "store", "name": pretty, "publisher": name.split(".")[0], "version": str(a.get("Version") or ""),
                    "location": str(a.get("InstallLocation") or ""), "installed": ""})
    return out


def steam_root() -> str:
    if not IS_WINDOWS:
        return ""
    import winreg
    for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                      (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Valve\Steam")):
        try:
            with winreg.OpenKey(hive, key) as k:
                for v in ("SteamPath", "InstallPath"):
                    try:
                        p = winreg.QueryValueEx(k, v)[0]
                        if p and os.path.isdir(p):
                            return os.path.normpath(p)
                    except OSError:
                        continue
        except OSError:
            continue
    return ""


def steam_games(root: str) -> list[dict]:
    """Игры из всех библиотек Steam. Последний запуск из appmanifest (LastPlayed), а если нет, из localconfig.vdf."""
    if not root:
        return []
    libs = [root]
    try:
        with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
            lf = parse_vdf(f.read()).get("libraryfolders", {})
        for v in lf.values():
            p = v.get("path") if isinstance(v, dict) else v if isinstance(v, str) and ":" in v else ""
            if p and os.path.normcase(p) not in map(os.path.normcase, libs):
                libs.append(os.path.normpath(p))
    except OSError:
        pass
    played = {}
    try:
        for uid in os.listdir(os.path.join(root, "userdata")):
            try:
                with open(os.path.join(root, "userdata", uid, "config", "localconfig.vdf"), encoding="utf-8",
                          errors="replace") as f:
                    cfg = parse_vdf(f.read())
            except OSError:
                continue
            apps = (cfg.get("UserLocalConfigStore", {}).get("Software", {}).get("Valve", {}).get("Steam", {})
                    .get("apps", {}))
            for appid, a in apps.items():
                if isinstance(a, dict) and str(a.get("LastPlayed", "")).isdigit():
                    played[appid] = max(played.get(appid, 0), int(a["LastPlayed"]))
    except OSError:
        pass
    out = []
    for lib in libs:
        sa = os.path.join(lib, "steamapps")
        try:
            names = os.listdir(sa)
        except OSError:
            continue
        for n in names:
            if not (n.startswith("appmanifest_") and n.endswith(".acf")):
                continue
            try:
                with open(os.path.join(sa, n), encoding="utf-8", errors="replace") as f:
                    st = parse_vdf(f.read()).get("AppState", {})
            except OSError:
                continue
            appid, name = st.get("appid", ""), st.get("name", "")
            if not name or appid == "228980":  # Steamworks Common Redistributables
                continue
            last = int(st.get("LastPlayed") or 0) or played.get(appid, 0)
            size = int(st.get("SizeOnDisk") or 0)
            out.append({"kind": "steam", "name": name, "publisher": "Steam", "version": "",
                        "location": os.path.join(sa, "common", st.get("installdir", "")), "installed": "",
                        "size": size or None, "last_used": float(last) if last else 0.0, "appid": appid})
    return out


def epic_games(env=None) -> list[dict]:
    env = env if env is not None else os.environ
    d = os.path.join(env.get("ProgramData", "C:\\ProgramData"), "Epic", "EpicGamesLauncher", "Data", "Manifests")
    out = []
    try:
        names = os.listdir(d)
    except OSError:
        return []
    for n in names:
        if not n.endswith(".item"):
            continue
        try:
            with open(os.path.join(d, n), encoding="utf-8", errors="replace") as f:
                m = json.load(f)
        except (OSError, ValueError):
            continue
        if not m.get("DisplayName") or not m.get("InstallLocation"):
            continue
        out.append({"kind": "epic", "name": m["DisplayName"], "publisher": "Epic Games", "version": m.get("AppVersionString", ""),
                    "location": m["InstallLocation"], "installed": "", "size": int(m.get("InstallSize") or 0) or None})
    return out


def userassist() -> dict[str, float]:
    """Путь к .exe → время последнего запуска (из реестра пользователя, без прав администратора)."""
    if not IS_WINDOWS:
        return {}
    import winreg
    out = {}
    base = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as k:
            guids = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
    except OSError:
        return {}
    for g in guids:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + "\\" + g + "\\Count") as c:
                for i in range(winreg.QueryInfoKey(c)[1]):
                    name, data, _ = winreg.EnumValue(c, i)
                    path = userassist_path(rot13(name))
                    t = parse_userassist_value(data) if isinstance(data, bytes) else 0.0
                    if path and t:
                        key = os.path.normcase(path)
                        out[key] = max(out.get(key, 0.0), t)
        except OSError:
            continue
    return out


def device_path(name: str, devmap: dict) -> str:
    """\\Device\\HarddiskVolume3\\Program Files\\x.exe → C:\\Program Files\\x.exe по таблице томов."""
    low = name.lower()
    for dev, letter in sorted(devmap.items(), key=lambda kv: -len(kv[0])):
        if low.startswith(dev + "\\"):
            return letter + name[len(dev):]
    return ""


def parse_bam(values: list, devmap: dict) -> dict[str, float]:
    """Записи BAM: имя значения это путь к .exe, первые 8 байт данных это время последнего запуска."""
    out = {}
    for name, data in values:
        if not isinstance(data, (bytes, bytearray)) or len(data) < 8 or not str(name).lower().endswith(".exe"):
            continue
        path = device_path(str(name), devmap)
        t = filetime_to_unix(struct.unpack_from("<Q", data, 0)[0])
        if path and t:
            key = os.path.normcase(path)
            out[key] = max(out.get(key, 0.0), t)
    return out


def bam_times() -> dict[str, float]:
    """Последний запуск программ по службе фоновой активности Windows (BAM): она помнит запуск любого .exe,
    не только из «Пуска». Только своя запись пользователя; нет доступа или записи: пусто."""
    if not IS_WINDOWS:
        return {}
    import ctypes
    import winreg
    try:
        who = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, timeout=10,
                             creationflags=0x08000000).stdout.decode("utf-8", "replace")
        sid = re.search(r"S-1-5-[\d-]+", who).group(0)
    except Exception:
        log.info("bam: no sid")
        return {}
    devmap = {}
    buf = ctypes.create_unicode_buffer(1024)
    for c in range(ord("A"), ord("Z") + 1):
        if ctypes.windll.kernel32.QueryDosDeviceW(chr(c) + ":", buf, 1024):
            devmap[buf.value.lower()] = chr(c) + ":"
    for base in (r"SYSTEM\CurrentControlSet\Services\bam\State\UserSettings",
                 r"SYSTEM\CurrentControlSet\Services\bam\UserSettings"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base + "\\" + sid) as k:
                values = []
                for i in range(winreg.QueryInfoKey(k)[1]):
                    name, data, _ = winreg.EnumValue(k, i)
                    values.append((name, data))
            out = parse_bam(values, devmap)
            log.info("bam: %d programs", len(out))
            return out
        except OSError:
            continue
    log.info("bam: not readable")
    return {}


GENERIC_WORDS = {"adobe", "microsoft", "windows", "program", "programs", "update", "updater", "tools", "tool", "for",
                 "and", "the", "app", "apps", "version", "setup", "edition", "runtime", "free", "plus", "desktop",
                 "studio", "software", "corporation", "inc", "ltd", "llc", "gmbh", "bit", "player", "service",
                 "launcher", "client", "manager", "helper", "driver", "components", "common", "extension", "all",
                 "users", "версия", "для"}
SKIP_DATA_DIRS = {"temp", "packages", "crashdumps", "microsoft", "d3dscache", "nvidia", "nvidia corporation", "programs"}


def name_words(name: str, publisher: str = "") -> list[str]:
    """Отличительные слова названия программы: без версий, разрядности, издателя и общих слов."""
    pub = {w for w in re.split(r"[^a-zа-яё0-9]+", (publisher or "").lower()) if w}
    out = []
    for w in re.split(r"[^a-zа-яё0-9]+", (name or "").lower()):
        if len(w) >= 4 and not any(ch.isdigit() for ch in w) and w not in GENERIC_WORDS and w not in pub:
            out.append(w)
    return out[:3]


def data_folders(env=None, depth: int = 2) -> list[tuple[str, str]]:
    """Папки настроек программ в профиле (AppData\\Roaming и Local, до двух уровней): (ключ, путь)."""
    env = env if env is not None else os.environ
    out = []

    def walk(d, level):
        try:
            with os.scandir(d) as it:
                subs = [e for e in it if e.is_dir(follow_symlinks=False)]
        except OSError:
            return
        for e in subs:
            if e.name.lower() in SKIP_DATA_DIRS:
                continue
            out.append((re.sub(r"[^a-zа-яё0-9]+", "", e.name.lower()), e.path))
            if level < depth:
                walk(e.path, level + 1)
    for var in ("APPDATA", "LOCALAPPDATA"):
        if env.get(var):
            walk(env[var], 1)
    return out


def newest_inside(path: str, limit: int = 400) -> float:
    """Самое свежее изменение в папке настроек и на уровень ниже: программа пишет туда при работе."""
    newest, seen, stack = 0.0, 0, [(path, 0)]
    while stack and seen < limit:
        d, level = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    seen += 1
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    newest = max(newest, st.st_mtime)
                    if level < 1 and e.is_dir(follow_symlinks=False):
                        stack.append((e.path, level + 1))
                    if seen >= limit:
                        break
        except OSError:
            continue
    return newest


def approx_last_used(it: dict, folders: list[tuple[str, str]]) -> float:
    """Примерный последний запуск: по папке настроек программы в профиле, если её название узнаётся
    по всем отличительным словам. Совпадение только по издателю (Adobe, Microsoft) не считается."""
    words = name_words(it.get("name", ""), it.get("publisher", ""))
    if not words or it.get("kind") in ("steam", "epic", "comfyui"):
        return 0.0
    best = 0.0
    for key, path in folders:
        if all(w in key for w in words):
            best = max(best, newest_inside(path))
    return best


PS_SERVICES = ("$s=Get-CimInstance Win32_Service | Select-Object Name,DisplayName,PathName,@{n='kind';e={'service'}};"
               "$d=Get-CimInstance Win32_SystemDriver | Select-Object Name,DisplayName,PathName,@{n='kind';e={'driver'}};"
               "@($s)+@($d) | ConvertTo-Json -Compress")


def services() -> list[dict]:
    out = []
    for s in _ps_json(PS_SERVICES, 90) if IS_WINDOWS else []:
        p = service_path(str(s.get("PathName") or ""))
        if p:
            out.append({"name": str(s.get("DisplayName") or s.get("Name") or ""), "kind": s.get("kind", "service"), "path": p})
    return out


def find_comfyui(env=None, roots=None) -> list[str]:
    """Папки ComfyUI с моделями: в корнях дисков и в профиле, не глубже двух уровней."""
    env = env if env is not None else os.environ
    if roots is None:
        roots = [f"{chr(c)}:\\" for c in range(ord("C"), ord("Z") + 1) if os.path.isdir(f"{chr(c)}:\\")] if IS_WINDOWS else []
        prof = env.get("USERPROFILE")
        if prof:
            roots += [prof, os.path.join(prof, "Desktop"), os.path.join(prof, "Documents"), os.path.join(prof, "Downloads")]
    found = []

    def look(d, depth):
        try:
            with os.scandir(d) as it:
                subs = [e for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(("$", "."))]
        except OSError:
            return
        for e in subs:
            if e.name.lower() == "comfyui" and os.path.isdir(os.path.join(e.path, "models")):
                found.append(e.path)
            elif depth < 2 and e.name.lower() not in ("windows", "program files", "program files (x86)", "programdata",
                                                       "appdata", "system volume information"):
                look(e.path, depth + 1)
    for r in roots:
        look(r, 0)
    return list(dict.fromkeys(os.path.normpath(p) for p in found))


# ------------------------------------------------------------------ сборка списка
def collect(progress=lambda text: None, should_stop=lambda: False, size_budget: float = SIZE_BUDGET) -> dict:
    progress("Смотрю диски…")
    ds = disks()
    kinds = {d["letter"]: d["kind"] for d in ds}
    progress("Читаю список программ…")
    items = registry_programs()
    progress("Смотрю Steam, Epic и Microsoft Store…")
    items += steam_games(steam_root()) + epic_games() + store_apps()
    for p in find_comfyui():
        items.append({"kind": "comfyui", "name": "ComfyUI (модели)", "publisher": "", "version": "",
                      "location": os.path.join(p, "models"), "installed": ""})
    progress("Смотрю службы и драйверы…")
    svc = services()
    progress("Смотрю, когда что запускалось…")
    ua = userassist()
    ua.update({k: max(v, ua.get(k, 0.0)) for k, v in bam_times().items()})
    data = finish(items, ds, kinds, svc, ua, progress, should_stop, size_budget, data_folders())
    progress("Смотрю папки пользователя, кэши и модели…")
    try:
        data["extras"] = extras(should_stop)
    except Exception:
        log.exception("mover extras")
        data["extras"] = {}
    return data


def finish(items, ds, kinds, svc, ua, progress=lambda t: None, should_stop=lambda: False, size_budget=SIZE_BUDGET,
           folders: list | None = None) -> dict:
    """Досчитать размеры, последний запуск, службы; разобрать, что уже на HDD."""
    # вложенные дубликаты: одна папка у двух записей реестра (бывает у наборов программ)
    seen = {}
    uniq = []
    for it in items:
        loc = it.get("location") or ""
        key = (it["kind"], os.path.normcase(os.path.normpath(loc))) if loc else (it["kind"], it["name"].lower())
        if key in seen:
            continue
        seen[key] = it
        uniq.append(it)
    items = uniq
    need = [it for it in items if it.get("size") is None and it.get("location") and os.path.isdir(it["location"])]
    progress(f"Считаю размеры ({len(need)} папок)…")
    deadline = time.monotonic() + size_budget
    with ThreadPoolExecutor(6) as ex:
        sizes = list(ex.map(lambda it: NO_SIZE if should_stop() else tree_size(it["location"], deadline), need))
    for it, s in zip(need, sizes):
        it["size"] = s if s != NO_SIZE else (it.get("est_size") or None)
        est = it.get("est_size") or 0
        if est and (it["size"] or 0) * 2 < est:
            # папка намного меньше, чем пишет установщик: папка угадана неверно (или программа лежит
            # в нескольких местах), берём оценку установщика
            it["size"] = est
    items = [it for it in items if not system_store_app(it)]
    for i, it in enumerate(items):
        it["id"] = str(i)
        loc = it.get("location") or ""
        if it.get("size") is None:
            it["size"] = it.get("est_size") or None
        it["drive"] = real_drive(loc)
        it["media"] = kinds.get(it["drive"], "?") if it["drive"] else "?"
        it["last_src"] = "launcher" if it.get("last_used") else ""
        if not it.get("last_used"):
            t = max((v for p, v in ua.items() if inside(p, loc)), default=0.0) if loc else 0.0
            it["last_used"], it["last_src"] = t, ("windows" if t else "")
        if not it.get("last_used") and folders:
            t = approx_last_used(it, folders)
            it["last_used"], it["last_src"] = t, ("approx" if t else "")
        tied = [s for s in svc if loc and inside(s["path"], loc)]
        it["services"] = sorted({s["name"] for s in tied if s["kind"] == "service"})[:5]
        it["drivers"] = sorted({s["name"] for s in tied if s["kind"] == "driver"})[:5]
        it["anticheat"] = bool(loc) and it["kind"] in ("steam", "epic", "program") and has_anticheat(loc)
        it.pop("est_size", None)
        it.pop("guessed", None)
    return {"disks": ds, "items": items, "has_hdd": any(d["kind"] == "HDD" for d in ds),
            "has_ssd": any(d["kind"] == "SSD" for d in ds)}


def fmt_date(t: float) -> str:
    return time.strftime("%d.%m.%Y", time.localtime(t)) if t else "неизвестно"


def last_text(it: dict, for_model: bool = False) -> str:
    """Дата последнего запуска; примерная (по папке настроек) помечена."""
    t = it.get("last_used") or 0
    if not t:
        return "неизвестно"
    if it.get("last_src") == "approx":
        return fmt_date(t) + " (примерно, по изменениям в папке настроек)" if for_model else "≈ " + fmt_date(t)
    return fmt_date(t)


def candidates(items: list[dict]) -> list[dict]:
    """Что отправить модели: всё, что не на HDD (на SSD или где диск неизвестен)."""
    return [it for it in items if it.get("media") != "HDD"]


def for_model(it: dict) -> dict:
    gb = lambda n: round(n / 1024 ** 3, 2) if n else None
    d = {"id": it["id"], "name": it["name"], "kind": it["kind"], "publisher": it.get("publisher") or None,
         "location": it.get("location") or None, "disk": it.get("drive") or None, "disk_type": it.get("media"),
         "size_gb": gb(it.get("size")), "last_used": last_text(it, for_model=True),
         "installed": it.get("installed") or None, "services": it.get("services") or None,
         "drivers": it.get("drivers") or None, "anticheat": it.get("anticheat") or None}
    return {k: v for k, v in d.items() if v is not None}


# ------------------------------------------------------------------ ответы моделей
def _items_of(d: dict | None, guard: bool) -> list[dict] | None:
    if not d or not isinstance(d.get("items"), list):
        return None
    out = []
    for x in d["items"]:
        if not isinstance(x, dict) or x.get("verdict") not in VERDICTS:
            continue
        rec = {"id": str(x.get("id", "")), "verdict": x["verdict"],
               "reason": str(x.get("reason") or x.get("issue") or "").strip()[:500]}
        if not guard:
            rec["method"] = x.get("method") if x.get("method") in METHODS else "none"
            rec["risk"] = x.get("risk") if x.get("risk") in RISKS else "medium"
        out.append(rec)
    return out


def fixed_method(it: dict, method: str) -> str:
    """Способ, который на самом деле подходит программе (его ИИ не выбирает)."""
    k = it["kind"]
    if k == "steam":
        return "steam_move"
    if k == "store":
        return "store_move"
    if k == "epic":
        return "epic_move"
    if k == "comfyui":
        return "comfy_models"
    return method if method in ("reinstall", "update_to_hdd", "junction") else "reinstall"


def merge(it: dict, adv: dict | None, grd: dict | None, guard_on: bool, guard_failed: bool) -> dict:
    """Итог по одной программе: самый осторожный вердикт и жёсткие правила."""
    notes = []
    if adv is None:
        verdict, method, risk, reason = "keep_ssd", "none", "medium", "Советчик про неё ничего не сказал."
    else:
        verdict, method, risk, reason = adv["verdict"], adv["method"], adv["risk"], adv["reason"]
    if grd and CAUTION[grd["verdict"]] > CAUTION[verdict]:
        verdict = grd["verdict"]
    if guard_on and guard_failed and verdict == "move_hdd":
        verdict = "keep_ssd"
        notes.append("Подстраховщик не смог проверить список, поэтому переносить не советую.")
    if it.get("services") or it.get("drivers"):
        verdict = "dont_touch"
        notes.append("У программы есть " + ", ".join(filter(None, [
            ("службы: " + ", ".join(it["services"])) if it.get("services") else "",
            ("драйверы: " + ", ".join(it["drivers"])) if it.get("drivers") else ""])) + ". Такие не переносят.")
    if verdict == "move_hdd":
        method = fixed_method(it, method)
        if it.get("anticheat") and method == "junction":
            method = "reinstall"
    else:
        method = "none"
    freed = (it.get("size") or 0) if verdict == "move_hdd" else 0
    return {"verdict": verdict, "method": method, "risk": risk, "reason": reason, "notes": notes,
            "guard": grd, "advisor_verdict": adv["verdict"] if adv else None, "freed": freed}


def advise(cfg: dict, prompts: dict, items: list[dict], progress=lambda t: None, should_stop=lambda: False) -> dict:
    """Пачками по BATCH: советчик, потом подстраховщик на ту же пачку. Ответы идут потоком, в окне видно,
    что модель пишет. Сбой одной пачки не роняет остальные; ошибка ключа или адреса останавливает разбор
    (она повторилась бы на каждой пачке), а у подстраховщика выключает его до конца разбора."""
    usage = {"advisor": [], "guard": []}
    mode = str(cfg.get("guard_mode") or "risky")
    mode = mode if mode in advisor.GUARD_MODES else "risky"
    extra = {"max_tokens": 8000}
    ctx = "Диски: " + json.dumps(cfg.get("_disks", []), ensure_ascii=False) + \
        "\nКуда переносить на HDD: " + (cfg.get("_target") or "не задано")
    adv_all, grd_all, errors, notes, guard_failed_ids = {}, {}, [], [], set()
    guard_dead = ""
    batches = [items[i:i + BATCH] for i in range(0, len(items), BATCH)]

    def live(what: str):
        """Ход ответа: сколько знаков уже пришло (не чаще раза в секунду)."""
        got, last = [0], [0.0]

        def on_delta(d: str) -> None:
            got[0] += len(d)
            now = time.monotonic()
            if now - last[0] > 1.0:
                last[0] = now
                progress(f"{what}, уже {got[0]} знаков…")
        return on_delta

    for n, batch in enumerate(batches, 1):
        if should_stop():
            break
        what = f"Советчик смотрит программы: часть {n} из {len(batches)}"
        progress(what + "…")
        text = ctx + "\n\nПрограммы:\n" + json.dumps([for_model(it) for it in batch], ensure_ascii=False)
        try:
            got = advisor.call_role(cfg, "advisor", prompts["mover"], text, None, lambda d: _items_of(d, False) or None,
                                    usage["advisor"], should_stop, live(what), extra, notes)
        except core.ApiError as e:
            if advisor.is_fatal_error(e.__cause__ or e) or should_stop():
                raise
            errors.append(f"Часть {n}: {e}")
            continue
        if got is None:
            errors.append(f"Часть {n}: советчик ответил не по формату.")
            continue
        for x in got:
            adv_all[x["id"]] = x
        bold = any(x["verdict"] == "move_hdd" for x in got)
        if mode == "off" or (mode == "risky" and not bold) or should_stop():
            continue
        if guard_dead:
            guard_failed_ids.update(it["id"] for it in batch)
            continue
        what = f"Подстраховщик проверяет: часть {n} из {len(batches)}"
        progress(what + "…")
        gtext = text + "\n\nМнение советчика:\n" + json.dumps(got, ensure_ascii=False)
        try:
            g = advisor.call_role(cfg, "guard", prompts["mover_guard"], gtext, None, lambda d: _items_of(d, True) or None,
                                  usage["guard"], should_stop, live(what), extra, notes)
        except core.ApiError as e:
            g = None
            if advisor.is_fatal_error(e.__cause__ or e):
                guard_dead = str(e)
                errors.append(f"{e} Пока это так, переносить ничего не советую.")
            else:
                errors.append(f"Часть {n}: {e} Переносить из неё ничего не советую.")
            guard_failed_ids.update(it["id"] for it in batch)
            continue
        if g is None:
            guard_failed_ids.update(it["id"] for it in batch)
            errors.append(f"Часть {n}: подстраховщик ответил не по формату, переносить из неё ничего не советую.")
            continue
        for x in g:
            grd_all[x["id"]] = x
    results = {}
    for it in items:
        results[it["id"]] = merge(it, adv_all.get(it["id"]), grd_all.get(it["id"]), mode != "off",
                                  it["id"] in guard_failed_ids)
    return {"results": results, "errors": notes + errors, "usage": usage}


# ------------------------------------------------------------------ папки пользователя, кэши, гибернация
# Не программы, а то, что Windows и программы умеют переносить сами (вкладка «Расположение», настройка
# папки кэша, переменная среды). Только размеры и подсказки, ничего не меняется.
USER_FOLDERS = (("downloads", "Загрузки"), ("videos", "Видео"), ("documents", "Документы"), ("pictures", "Изображения"),
                ("desktop", "Рабочий стол"), ("music", "Музыка"))
EXTRAS_BUDGET = 40.0  # секунд на размеры папок и кэшей вместе
CACHE_MIN = 50 * 1024 ** 2

# ключ, название, переменная среды (главнее мест по умолчанию), места по умолчанию (переменная и части пути), подсказка
CACHES = (
    ("huggingface", "Модели и наборы Hugging Face", "HF_HOME", (("USERPROFILE", ".cache", "huggingface"),),
     "Сюда скачивают модели программы для нейросетей (Applio, Pinokio, ComfyUI и другие). Чтобы новые модели качались "
     "на HDD, задай переменную среды HF_HOME с папкой на HDD (Пуск → «Изменение переменных среды текущего пользователя»). "
     "Частые модели с HDD грузятся дольше."),
    ("ollama", "Модели Ollama", "OLLAMA_MODELS", (("USERPROFILE", ".ollama", "models"),),
     "Ollama берёт папку моделей из переменной среды OLLAMA_MODELS: задай её с папкой на HDD и перезапусти Ollama."),
    ("lmstudio", "Модели LM Studio", "", (("USERPROFILE", ".lmstudio", "models"), ("USERPROFILE", ".cache", "lm-studio", "models")),
     "В LM Studio папку моделей можно сменить в самой программе (раздел моделей, «папка моделей»)."),
    ("pinokio", "Кэш Pinokio", "", (("SystemDrive", "pinokio", "cache"),),
     "Кэш скачанного для приложений Pinokio. Папку Pinokio целиком можно сменить в его настройках, "
     "но тогда приложения в нём придётся поставить заново."),
    ("pip", "Кэш пакетов Python (pip)", "PIP_CACHE_DIR", (("LOCALAPPDATA", "pip", "Cache"),),
     "Это только кэш: его можно очистить командой pip cache purge, нужное скачается заново. Или задай переменную "
     "PIP_CACHE_DIR с папкой на HDD."),
    ("conda", "Скачанные пакеты conda", "", (("USERPROFILE", "miniconda3", "pkgs"), ("USERPROFILE", "anaconda3", "pkgs"),
                                              ("USERPROFILE", "miniforge3", "pkgs"),
                                              ("SystemDrive", "pinokio", "bin", "miniforge", "pkgs")),
     "Архивы уже установленных пакетов: их убирает команда conda clean --all, установленное при этом не ломается."),
    ("npm", "Кэш npm", "", (("LOCALAPPDATA", "npm-cache"),),
     "Это только кэш: npm cache clean --force очищает его, нужное скачается заново."),
    ("adobe_media", "Кэш медиаданных Adobe", "", (("APPDATA", "Adobe", "Common", "Media Cache Files"),
                                                 ("APPDATA", "Adobe", "Common", "Media Cache")),
     "Premiere Pro и After Effects: Настройки → «Кэш медиаданных» → выбери папку на HDD; старый кэш там же удаляется "
     "кнопкой «Удалить». Кэш потом создаётся заново."),
)


def expand(place: tuple, env: dict) -> str:
    """("USERPROFILE", ".cache") → C:\\Users\\Диана\\.cache; если переменной нет, пусто."""
    var, *parts = place
    base = env.get(var)
    if not base:
        return ""
    if var == "SystemDrive":
        base = base.rstrip("\\/") + os.sep  # «C:» без черты значит текущую папку диска, а не корень
    return os.path.join(base, *parts)


def measure_dir(path: str, deadline: float) -> tuple[int, bool]:
    """Размер папки без ссылок; не успели: (сколько насчитали, False)."""
    total, stack = 0, [path]
    while stack:
        if time.monotonic() > deadline:
            return total, False
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_symlink():
                        continue
                    st = e.stat(follow_symlinks=False)
                    if getattr(st, "st_file_attributes", 0) & 0x400:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        total += st.st_size
                except OSError:
                    continue
    return total, True


def system_file_size(root: str, name: str) -> int:
    """Размер системного файла (hiberfil.sys) из списка папки: сам файл открыть нельзя, а в списке размер виден."""
    try:
        with os.scandir(root) as it:
            for e in it:
                if e.name.lower() == name.lower():
                    return e.stat(follow_symlinks=False).st_size
    except OSError:
        pass
    return 0


def extras(should_stop=lambda: False, env=None, known=None, budget: float = EXTRAS_BUDGET) -> dict:
    """Папки пользователя, кэши и модели нейросетей, файл гибернации: где лежат и сколько весят."""
    env = env if env is not None else os.environ
    if known is None:
        import safety
        known = {k: safety.known_folder(g) for k, g in safety.KNOWN_FOLDERS.items()}
    deadline = time.monotonic() + budget
    folders = []
    for key, title in USER_FOLDERS:
        path = known.get(key) or ""
        if not path or not os.path.isdir(path) or should_stop():
            continue
        size, complete = measure_dir(path, deadline)
        folders.append({"key": key, "title": title, "path": path, "drive": real_drive(path), "size": size,
                        "partial": not complete, "onedrive": "onedrive" in path.lower()})
    caches, seen = [], set()
    for key, title, var, places, tip in CACHES:
        paths = ([env[var]] if var and env.get(var) else []) + [expand(t, env) for t in places]
        for path in paths:
            norm = os.path.normcase(os.path.normpath(path)) if path else ""
            if not path or norm in seen or not os.path.isdir(path) or should_stop():
                continue
            seen.add(norm)
            size, complete = measure_dir(path, deadline)
            if size >= CACHE_MIN:
                caches.append({"key": key, "title": title, "path": path, "drive": real_drive(path), "size": size,
                               "partial": not complete, "tip": tip, "by_var": bool(var and env.get(var) == path)})
    caches.sort(key=lambda c: -c["size"])
    root = (env.get("SystemDrive") or "C:").rstrip("\\/") + os.sep
    return {"folders": folders, "caches": caches, "hiberfil": system_file_size(root, "hiberfil.sys"),
            "system_drive": drive_of(root)}


PIN_VERDICTS = ("keep_ssd", "move_hdd")


def pin_key(it: dict) -> str:
    """Ключ отметки: источник и название как есть (у разных версий разные названия)."""
    return f"{it.get('kind', 'program')}:{(it.get('name') or '').strip().lower()}"


def pinned(it: dict, verdict: str) -> dict:
    """Итог по отметке пользователя. Жёсткие правила (службы, драйверы) действуют и тут."""
    r = merge(it, {"verdict": verdict, "method": "reinstall", "risk": "low",
                   "reason": "Ты отметила сама: " + ("нужна на SSD." if verdict == "keep_ssd" else "можно на HDD.")},
              None, False, False)
    r["pinned"] = verdict
    return r


def default_target(disks_: list[dict]) -> str:
    hdd = sorted((d for d in disks_ if d["kind"] == "HDD"), key=lambda d: -d["free"])
    return hdd[0]["letter"] + "\\Программы" if hdd else ""
