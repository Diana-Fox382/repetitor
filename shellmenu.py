"""Пункт «Спросить Репетитора: что это?» в меню правой кнопки Проводника и в «Отправить».

Только для текущего пользователя (HKCU), права администратора не нужны, убирается одной кнопкой.
В Windows 11 пункт стоит в «Показать дополнительные параметры» (или Shift+правая кнопка):
в короткое новое меню сторонние программы без установщика попасть не могут.
Проводник передаёт до 15 файлов за раз, больше удобнее через «Отправить».
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
VERB = "RepetitorAsk"
LABEL = "Спросить Репетитора: что это?"
SENDTO_NAME = "Репетитор (что это за файл)"
KEYS = (r"Software\Classes\*\shell\\" + VERB, r"Software\Classes\Directory\shell\\" + VERB)


def command(app_dir: Path) -> str:
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
    return f'"{pyw}" "{app_dir / "tutor.py"}" --ask "%1"'


def sendto_dir() -> Path | None:
    a = os.environ.get("APPDATA")
    return Path(a) / "Microsoft" / "Windows" / "SendTo" if a else None


def installed() -> bool:
    if not IS_WINDOWS:
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEYS[0]))
        return True
    except OSError:
        return False


def install(app_dir: Path) -> str:
    """Добавить пункт. Возвращает текст ошибки или пустую строку."""
    if not IS_WINDOWS:
        return "Пункт в меню бывает только в Windows."
    import winreg
    cmd = command(app_dir)
    icon = str(app_dir / "icons" / "classic.ico")
    try:
        for key in KEYS:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, LABEL)
                winreg.SetValueEx(k, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
                if os.path.exists(icon):
                    winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, icon)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key + r"\command") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
    except OSError as e:
        log.exception("shell install")
        return f"Не получилось добавить пункт: {e}"
    _sendto(app_dir)
    return ""


def _sendto(app_dir: Path) -> None:
    d = sendto_dir()
    if not d:
        return
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
    lnk = str(d / (SENDTO_NAME + ".lnk")).replace("'", "''")
    args = f'"{app_dir / "tutor.py"}" --ask'.replace("'", "''")
    ico = str(app_dir / "icons" / "classic.ico").replace("'", "''")
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{str(pyw).replace(chr(39), chr(39) * 2)}';$s.Arguments='{args}';"
          f"$s.WorkingDirectory='{str(app_dir).replace(chr(39), chr(39) * 2)}';"
          f"$s.IconLocation='{ico},0';$s.Save()")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                       timeout=20, creationflags=0x08000000)
    except Exception:
        log.exception("sendto")


def remove() -> str:
    if not IS_WINDOWS:
        return ""
    import winreg
    for key in KEYS:
        for sub in (key + r"\command", key):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except FileNotFoundError:
                pass
            except OSError as e:
                return f"Не получилось убрать пункт: {e}"
    d = sendto_dir()
    if d:
        try:
            (d / (SENDTO_NAME + ".lnk")).unlink()
        except OSError:
            pass
    return ""
