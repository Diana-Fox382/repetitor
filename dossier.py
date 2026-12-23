"""Досье на файл или папку для советчика по уборке. Собирает код, а не ИИ: модель получает
только то, что здесь записано (и содержимое файла, только если ты разрешила).

Что в досье: путь и что это за место, до 20 соседних имён, размер и даты; для .exe, .dll и
.msi компания, продукт, версия и цифровая подпись; откуда скачан (Zone.Identifier); стоит ли
уже эта программа и не лежит ли файл в папке установленной программы; занят ли он и кем;
и что про него думает модуль безопасности (можно ли его трогать вообще).
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import subprocess
import sys
import time

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
NEIGHBORS = 20
EXE_EXT = (".exe", ".dll", ".msi", ".sys", ".msix", ".appx")
TEXT_EXT = (".txt", ".log", ".ini", ".cfg", ".json", ".xml", ".csv", ".md", ".bat", ".cmd", ".ps1", ".reg", ".yaml",
            ".yml", ".toml", ".html", ".htm", ".js", ".py", ".url")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
CONTENT_TEXT_MAX = 6000
MEASURE_ITEM_SECONDS = 10.0   # сколько считать размер одной запрещённой папки
MEASURE_TOTAL_SECONDS = 30.0  # и всех вместе; не успели: размер «не меньше»


def place_of(path: str, env=None) -> str:
    """Что это за место, по-человечески."""
    env = env if env is not None else os.environ
    p = os.path.normcase(os.path.abspath(path))

    def under(var, sub=""):
        v = env.get(var)
        return bool(v) and (p + os.sep).startswith(os.path.normcase(os.path.join(v, sub)).rstrip(os.sep) + os.sep)
    profile = env.get("USERPROFILE", "")
    checks = [
        (under("TEMP") or under("TMP"), "временная папка (Temp)"),
        (under("LOCALAPPDATA", "Temp"), "временная папка (Temp)"),
        (bool(profile) and under("USERPROFILE", "Downloads"), "папка «Загрузки»"),
        (bool(profile) and under("USERPROFILE", "Desktop"), "рабочий стол"),
        (bool(profile) and under("USERPROFILE", "Documents"), "«Документы»"),
        (bool(profile) and under("USERPROFILE", "Pictures"), "«Изображения»"),
        (bool(profile) and under("USERPROFILE", "Videos"), "«Видео»"),
        (under("LOCALAPPDATA"), "данные программ пользователя (AppData\\Local)"),
        (under("APPDATA"), "настройки программ пользователя (AppData\\Roaming)"),
        (under("ProgramData"), "общие данные программ (ProgramData)"),
        (under("ProgramFiles") or under("ProgramFiles(x86)"), "папка установленных программ (Program Files)"),
        (under("SystemRoot"), "системная папка Windows"),
        (bool(profile) and under("USERPROFILE"), "папка пользователя"),
    ]
    for ok, name in checks:
        if ok:
            return name
    return "другая папка на диске " + (os.path.splitdrive(p)[0].upper() or "/")


def neighbors(path: str, limit: int = NEIGHBORS) -> list[str]:
    d = os.path.dirname(os.path.abspath(path))
    me = os.path.basename(path)
    try:
        names = sorted((n for n in os.listdir(d) if n != me), key=str.lower)
    except OSError:
        return []
    return names[:limit]


# ------------------------------------------------------------------ Windows: версия, подпись, откуда скачан
def version_info(path: str) -> dict:
    """Компания, продукт и версия из ресурсов файла (то же, что во вкладке «Подробно»)."""
    if not IS_WINDOWS:
        return {}
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return {}
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return {}
        ptr, n = ctypes.c_void_p(), ctypes.c_uint()
        langs = []
        if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(n)) and n.value:
            arr = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ushort * (n.value // 2))).contents
            langs = [f"{arr[i]:04x}{arr[i + 1]:04x}" for i in range(0, len(arr) - 1, 2)]
        out = {}
        for lang in langs + ["040904b0", "041904b0", "040904e4"]:
            for key, name in (("CompanyName", "company"), ("ProductName", "product"), ("FileDescription", "description"),
                              ("ProductVersion", "version"), ("OriginalFilename", "original_name")):
                if name in out:
                    continue
                if ver.VerQueryValueW(buf, f"\\StringFileInfo\\{lang}\\{key}", ctypes.byref(ptr), ctypes.byref(n)) and n.value:
                    v = ctypes.wstring_at(ptr, n.value).rstrip("\0").strip()
                    if v:
                        out[name] = v
        return out
    except Exception:
        log.exception("version info")
        return {}


def msi_info(path: str) -> dict:
    """Продукт, версия и ProductCode установщика .msi: из его собственной таблицы Property, без запуска."""
    if not IS_WINDOWS:
        return {}
    out = {}
    try:
        from ctypes import wintypes
        msi, h, view, rec = ctypes.WinDLL("msi"), wintypes.ULONG(), wintypes.ULONG(), wintypes.ULONG()
        msi.MsiOpenDatabaseW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]
        msi.MsiDatabaseOpenViewW.argtypes = [wintypes.ULONG, wintypes.LPCWSTR, ctypes.POINTER(wintypes.ULONG)]
        msi.MsiViewExecute.argtypes = [wintypes.ULONG, wintypes.ULONG]
        msi.MsiViewFetch.argtypes = [wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
        msi.MsiRecordGetStringW.argtypes = [wintypes.ULONG, wintypes.UINT, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        msi.MsiCloseHandle.argtypes = [wintypes.ULONG]
        if msi.MsiOpenDatabaseW(path, None, ctypes.byref(h)) != 0:  # None: только чтение
            return {}
        try:
            for prop, key in (("ProductName", "product"), ("ProductVersion", "version"), ("Manufacturer", "company"),
                              ("ProductCode", "code")):
                if msi.MsiDatabaseOpenViewW(h, f"SELECT `Value` FROM `Property` WHERE `Property`='{prop}'", ctypes.byref(view)):
                    continue
                if msi.MsiViewExecute(view, 0) == 0 and msi.MsiViewFetch(view, ctypes.byref(rec)) == 0:
                    buf, n = ctypes.create_unicode_buffer(512), wintypes.DWORD(512)
                    if msi.MsiRecordGetStringW(rec, 1, buf, ctypes.byref(n)) == 0 and buf.value.strip():
                        out[key] = buf.value.strip()
                    msi.MsiCloseHandle(rec)
                msi.MsiCloseHandle(view)
        finally:
            msi.MsiCloseHandle(h)
    except Exception:
        log.exception("msi info")
    return out


def zone_identifier(path: str) -> dict:
    """Откуда скачан: Windows помечает скачанное потоком Zone.Identifier (HostUrl, ReferrerUrl)."""
    if not IS_WINDOWS:
        return {}
    try:
        with open(path + ":Zone.Identifier", "r", encoding="utf-8", errors="replace") as f:
            text = f.read(4000)
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        k, _, v = line.partition("=")
        if k.strip() in ("HostUrl", "ReferrerUrl", "ZoneId"):
            out[k.strip()] = v.strip()[:300]
    return out


PS_SIG = r"""
$ErrorActionPreference = 'SilentlyContinue'
$out = @()
foreach ($p in (Get-Content -LiteralPath '__LIST__' -Encoding UTF8)) {
  $s = Get-AuthenticodeSignature -LiteralPath $p
  $who = ''
  if ($s.SignerCertificate) { $who = $s.SignerCertificate.GetNameInfo('SimpleName', $false) }
  $code = ''
  if ($p.ToLower().EndsWith('.msi')) {
    try {
      $i = New-Object -ComObject WindowsInstaller.Installer
      $db = $i.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $i, @($p, 0))
      $v = $db.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $db, @("SELECT Value FROM Property WHERE Property='ProductCode'"))
      $v.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $v, $null) | Out-Null
      $r = $v.GetType().InvokeMember('Fetch', 'InvokeMethod', $null, $v, $null)
      if ($r) { $code = $r.GetType().InvokeMember('StringData', 'GetProperty', $null, $r, 1) }
    } catch {}
  }
  $out += [pscustomobject]@{path=$p; status=[string]$s.Status; signer=$who; product_code=$code}
}
$out | ConvertTo-Json -Compress
"""


def signatures(paths: list[str], timeout: float = 25.0) -> dict:
    """Цифровые подписи (и ProductCode у .msi) пачкой, одним запуском PowerShell."""
    paths = [p for p in paths if p.lower().endswith(EXE_EXT)]
    if not IS_WINDOWS or not paths:
        return {}
    import tempfile
    d = tempfile.mkdtemp(prefix="rep_sig_")
    lst, ps = os.path.join(d, "list.txt"), os.path.join(d, "sig.ps1")
    try:
        with open(lst, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(paths))
        with open(ps, "w", encoding="utf-8-sig") as f:
            f.write(PS_SIG.replace("__LIST__", lst.replace("'", "''")))
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", ps],
                           capture_output=True, timeout=timeout, creationflags=0x08000000)
        data = json.loads(r.stdout.decode("utf-8", "replace") or "[]")
        if isinstance(data, dict):
            data = [data]
        return {os.path.normcase(x.get("path", "")): x for x in data if isinstance(x, dict)}
    except Exception:
        log.exception("signatures")
        return {}
    finally:
        for f in (lst, ps):
            try:
                os.remove(f)
            except OSError:
                pass
        try:
            os.rmdir(d)
        except OSError:
            pass


def installed_programs() -> list[dict]:
    """Список установленных программ из реестра (как в «Приложениях»)."""
    if not IS_WINDOWS:
        return []
    import winreg
    out = []
    roots = [(winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")]
    for hive, key in roots:
        try:
            with winreg.OpenKey(hive, key) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    try:
                        sub = winreg.EnumKey(k, i)
                        with winreg.OpenKey(k, sub) as s:
                            def g(name):
                                try:
                                    return str(winreg.QueryValueEx(s, name)[0])
                                except OSError:
                                    return ""
                            name = g("DisplayName")
                            if not name:
                                continue
                            loc = g("InstallLocation") or os.path.dirname(g("DisplayIcon").split(",")[0].strip('"'))
                            out.append({"key": sub, "name": name, "version": g("DisplayVersion"),
                                        "publisher": g("Publisher"), "location": loc})
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def _words(s: str) -> set[str]:
    return {w for w in re.split(r"[^a-zа-яё0-9]+", (s or "").lower()) if len(w) > 2 and not w.isdigit()}


def match_installed(name: str, info: dict, product_code: str, programs: list[dict]) -> dict | None:
    """Стоит ли уже программа из этого установщика: .msi по ProductCode, .exe по названию и версии."""
    if product_code:
        for pr in programs:
            if pr["key"].upper() == product_code.upper():
                return pr
    want = _words(info.get("product") or "") or _words(re.sub(r"(setup|install(er)?|x64|x86|win\d*|amd64)", " ",
                                                             os.path.splitext(name)[0], flags=re.I))
    if not want:
        return None
    best, score = None, 0.0
    for pr in programs:
        have = _words(pr["name"])
        if not have:
            continue
        s = len(want & have) / len(want)
        if s > score:
            best, score = pr, s
    return best if score >= 0.67 else None


def inside_program(path: str, programs: list[dict]) -> dict | None:
    p = os.path.normcase(os.path.abspath(path))
    for pr in programs:
        loc = pr.get("location") or ""
        if len(loc) > 3:
            loc = os.path.normcase(os.path.abspath(loc)).rstrip(os.sep)
            if (p + os.sep).startswith(loc + os.sep):
                return pr
    return None


def measure(path: str, deadline: float) -> tuple[int, int, bool]:
    """Размер и число файлов (и успели ли до конца). Нужен там, где модуль безопасности место
    запретил и потому ничего не считал: иначе модель увидела бы ноль. Ссылки и связи папок
    не раскрываются, как и при уборке."""
    try:
        if not os.path.isdir(path):
            return os.stat(path).st_size, 1, True
    except OSError:
        return 0, 0, False
    size = files = 0
    stack = [path]
    while stack:
        if time.monotonic() > deadline:
            return size, files, False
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
                    if getattr(st, "st_file_attributes", 0) & 0x400:  # точка повторной обработки
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        size += st.st_size
                        files += 1
                except OSError:
                    continue
    return size, files, True


def fmt_time(t: float) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(t)) if t else "неизвестно"


def build(paths: list[str], check, sigs=None, programs=None) -> list[dict]:
    """Досье на каждый путь. check(path) -> результат safety.Cleaner.check."""
    sigs = signatures(paths) if sigs is None else sigs
    programs = installed_programs() if programs is None else programs
    out = []
    total_deadline = time.monotonic() + MEASURE_TOTAL_SECONDS
    for p in paths:
        c = check(p)
        d = {"path": p, "name": os.path.basename(p.rstrip("\\/")) or p, "place": place_of(p),
             "is_dir": c.get("is_dir", False), "size": c.get("size", 0), "files": c.get("files", 0),
             "safety": {"allowed": c.get("ok", False), "kind": c.get("kind", ""), "reason": c.get("reason", "")},
             "locked_by": c.get("locked", []), "cloud": c.get("cloud", False), "check": c}
        if not c.get("ok") and c.get("exists", os.path.lexists(p)) and c.get("kind") != "link":
            # место запрещено, и модуль безопасности его не считал: считаем сами, только читая
            size, files, complete = measure(p, min(total_deadline, time.monotonic() + MEASURE_ITEM_SECONDS))
            d["size"], d["files"] = size, files
            if not complete:
                d["size_partial"] = True
        try:
            st = os.stat(p)
            d["created"], d["modified"] = fmt_time(st.st_ctime), fmt_time(st.st_mtime)
        except OSError:
            d["created"] = d["modified"] = "неизвестно"
        d["neighbors"] = neighbors(p)
        if not d["is_dir"]:
            if p.lower().endswith(EXE_EXT):
                d["version_info"] = version_info(p)
                s = sigs.get(os.path.normcase(p)) or {}
                if s:
                    d["signature"] = {"status": s.get("status", ""), "signer": s.get("signer", "")}
                match = match_installed(d["name"], d.get("version_info", {}), s.get("product_code", ""), programs) \
                    if p.lower().endswith((".exe", ".msi")) else None
                if match:
                    d["installed"] = {"name": match["name"], "version": match["version"]}
            zone = zone_identifier(p)
            if zone:
                d["downloaded_from"] = zone
        owner = inside_program(p, programs)
        if owner:
            d["inside_program"] = owner["name"]
        out.append(d)
    return out


def for_model(d: dict) -> dict:
    """То, что уходит модели (без служебного)."""
    keep = ("path", "name", "place", "is_dir", "size", "files", "size_partial", "created", "modified", "neighbors",
            "version_info", "signature", "downloaded_from", "installed", "inside_program", "locked_by", "cloud", "safety")
    return {k: d[k] for k in keep if k in d and d[k] not in (None, "", [], {})} | {"size": d.get("size", 0)}


def read_content(path: str) -> dict:
    """Содержимое для модели, только по разрешению: начало текста или картинка."""
    low = path.lower()
    if low.endswith(TEXT_EXT):
        try:
            with open(path, "rb") as f:
                raw = f.read(CONTENT_TEXT_MAX)
            for enc in ("utf-8", "cp1251"):
                try:
                    return {"kind": "text", "text": raw.decode(enc)}
                except UnicodeDecodeError:
                    continue
            return {"kind": "text", "text": raw.decode("utf-8", "replace")}
        except OSError as e:
            return {"error": f"Не прочиталось: {e.strerror or e}"}
    if low.endswith(IMAGE_EXT):
        return {"kind": "image"}
    return {"error": "Содержимое этого файла показать нельзя: это не текст и не картинка."}
