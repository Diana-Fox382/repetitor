"""Запуск вместе с Windows: при включении компьютера Репетитор появляется значком, бабочкой или черепком (tutor.py --eye).

Запись лежит в реестре текущего пользователя (HKCU, раздел Run), права администратора не нужны. Настройкой в
config.json это не дублируем: правда та, что в Windows. Автозагрузку можно выключить и в Диспетчере задач, а если
рядом лежит вторая копия программы (например, тестовая), запись одна на обе, и галочка стоит у той, что запустится.
"""
from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
NAME = "Repetitor"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
# сюда Диспетчер задач записывает, что запуск выключили: первый байт нечётный
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
LONGEST = 260       # строку длиннее Windows из раздела Run не запускает и никому об этом не говорит


def command(app_dir: Path) -> str:
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
    return f'"{pyw}" "{app_dir / "tutor.py"}" --eye'


def folder_of(line: str) -> str:
    """Папка программы из записи в реестре."""
    m = re.search(r'"([^"]+)[\\/]tutor\.py"', line, re.I)
    return m.group(1) if m else ""


def _read(key: str):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, NAME)[0]
    except OSError:
        return None


def state(app_dir: Path) -> dict:
    """on: запустится ли эта копия вместе с Windows. other: папка другой копии, если запустится она."""
    out = {"on": False, "other": "", "windows": IS_WINDOWS}
    if not IS_WINDOWS:
        return out
    line, off = _read(RUN), _read(APPROVED)
    if not isinstance(line, str) or (isinstance(off, bytes) and off and off[0] % 2):
        return out
    folder = folder_of(line)
    if os.path.normcase(os.path.normpath(folder or ".")) == os.path.normcase(os.path.normpath(str(app_dir))):
        out["on"] = True
    elif folder and os.path.exists(os.path.join(folder, "tutor.py")):
        out["other"] = folder
    return out


def enable(app_dir: Path) -> str:
    """Включить. Возвращает текст ошибки или пустую строку."""
    if not IS_WINDOWS:
        return "Автозапуск бывает только в Windows."
    import winreg
    line = command(app_dir)
    if len(line) > LONGEST:
        return ("Папка с Репетитором лежит слишком глубоко, и Windows не сможет его запустить. "
                "Перенеси её поближе, например в C:\\Repetitor.")
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, line)
    except OSError as e:
        log.exception("autostart on")
        return f"Не получилось включить автозапуск: {e}"
    _drop(APPROVED)     # раньше могли выключить в Диспетчере задач: раз она снова включила, это в прошлом
    return ""


def disable(app_dir: Path) -> str:
    """Выключить у этой копии. Запись другой копии не трогаем."""
    if not IS_WINDOWS or not state(app_dir)["on"]:
        return ""
    return _drop(RUN) or _drop(APPROVED)


def _drop(key: str) -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, NAME)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.exception("autostart off")
        return f"Не получилось выключить автозапуск: {e}"
    return ""
