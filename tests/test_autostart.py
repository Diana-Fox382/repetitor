"""Запуск вместе с Windows: запись в реестре на подделке, вторая копия программы, выключение в Диспетчере задач."""
import shutil
import sys
import tempfile
import types
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import autostart as au  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


HOME = Path(tempfile.gettempdir()) / "rep_autostart_test"
shutil.rmtree(HOME, ignore_errors=True)
MAIN, COPY = HOME / "Репетитор", HOME / "Репетитор тест"
for d in (MAIN, COPY):
    d.mkdir(parents=True)
    (d / "tutor.py").write_text("", "utf-8")

check("not Windows: off, and it says why", au.state(MAIN) == {"on": False, "other": "", "windows": False} and "только в Windows" in au.enable(MAIN)
      and au.disable(MAIN) == "")


class Registry(types.ModuleType):
    """winreg в памяти: {раздел: {имя: (значение, тип)}}."""
    HKEY_CURRENT_USER, REG_SZ, REG_BINARY, KEY_SET_VALUE = "HKCU", 1, 3, 2

    def __init__(self):
        super().__init__("winreg")
        self.keys, self.locked = {au.RUN: {"OneDrive": ("onedrive.exe", 1)}}, False

    class Key:
        def __init__(self, values):
            self.values = values

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, root, key, reserved=0, access=1):
        assert root == "HKCU", "не раздел текущего пользователя"
        if key not in self.keys:
            raise FileNotFoundError(2, key)
        if self.locked and access != 1:
            raise PermissionError(5, "Отказано в доступе")
        return self.Key(self.keys[key])

    def CreateKey(self, root, key):
        if self.locked:
            raise PermissionError(5, "Отказано в доступе")
        self.keys.setdefault(key, {})
        return self.OpenKey(root, key)

    def QueryValueEx(self, k, name):
        if name not in k.values:
            raise FileNotFoundError(2, name)
        return k.values[name]

    def SetValueEx(self, k, name, zero, kind, value):
        k.values[name] = (value, kind)

    def DeleteValue(self, k, name):
        if name not in k.values:
            raise FileNotFoundError(2, name)
        del k.values[name]


reg = Registry()
sys.modules["winreg"] = reg
au.IS_WINDOWS = True
exe = sys.executable
sys.executable = str(MAIN / ".venv" / "Scripts" / "python.exe")

check("off at first", au.state(MAIN) == {"on": False, "other": "", "windows": True})
check("switch on", au.enable(MAIN) == "" and au.state(MAIN)["on"])
line, kind = reg.keys[au.RUN]["Repetitor"]
check("starts without a console, right into the eye", line == f'"{MAIN / ".venv" / "Scripts" / "pythonw.exe"}" "{MAIN / "tutor.py"}" --eye' and kind == reg.REG_SZ, line)
check("other programs stay", reg.keys[au.RUN]["OneDrive"] == ("onedrive.exe", 1))
check("the second copy sees who will start", au.state(COPY) == {"on": False, "other": str(MAIN), "windows": True}, str(au.state(COPY)))
check("the second copy cannot switch off the first one", au.disable(COPY) == "" and au.state(MAIN)["on"])
check("the second copy takes over", au.enable(COPY) == "" and au.state(COPY)["on"] and au.state(MAIN) == {"on": False, "other": str(COPY), "windows": True})
shutil.rmtree(COPY)
check("that copy was deleted: nothing to warn about", au.state(MAIN) == {"on": False, "other": "", "windows": True})
au.enable(MAIN)

reg.keys[au.APPROVED] = {"Repetitor": (b"\x03\x00\x00\x00" + b"\x00" * 8, 3), "OneDrive": (b"\x02" + b"\x00" * 11, 3)}
check("switched off in the Task Manager: the box is empty", au.state(MAIN) == {"on": False, "other": "", "windows": True})
check("switched on again here: it will really start", au.enable(MAIN) == "" and au.state(MAIN)["on"] and "Repetitor" not in reg.keys[au.APPROVED])
reg.keys[au.APPROVED]["Repetitor"] = (b"\x02" + b"\x00" * 11, 3)
check("allowed in the Task Manager: on", au.state(MAIN)["on"])
check("switch off: no traces", au.disable(MAIN) == "" and "Repetitor" not in reg.keys[au.RUN] and "Repetitor" not in reg.keys[au.APPROVED]
      and "OneDrive" in reg.keys[au.APPROVED] and not au.state(MAIN)["on"])
check("switch off twice", au.disable(MAIN) == "")

reg.keys[au.RUN]["Repetitor"] = ("что-то непонятное", 1)
check("a strange record is not ours", au.state(MAIN) == {"on": False, "other": "", "windows": True})
deep = MAIN / ("очень длинное имя папки " * 8).strip()
check("too deep for Windows: says so and writes nothing", "глубоко" in au.enable(deep) and reg.keys[au.RUN]["Repetitor"][0] == "что-то непонятное")
reg.locked = True
check("no access: an error, not a crash", "Отказано" in au.enable(MAIN))
reg.locked = False
au.enable(MAIN)
reg.locked = True
check("no access when switching off: an error, the box stays", "Отказано" in au.disable(MAIN) and au.state(MAIN)["on"])
sys.executable = exe

print("fails:", fails)
sys.exit(1 if fails else 0)
