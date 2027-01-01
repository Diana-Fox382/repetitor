"""Связь с открытой Unity: какой проект открыт, что в нём сейчас и выполнить в нём команду.

Связь идёт через бесплатный пакет самой Unity, Unity Pipeline (com.unity.pipeline). Он ставится в проект
один раз и только по её кнопке: одна строчка в Packages/manifest.json. Пакет открывает в редакторе
маленький сервер, который отвечает только этому компьютеру (127.0.0.1) и только тому, кто знает пропуск
из папки проекта. Наружу через него ничего не уходит.

Здесь то, что не зависит от модели: поиск проекта, подключение пакета, запросы к серверу (с ожиданием,
пока Unity собирает скрипты) и проверка кода перед запуском. Сам ход работы по шагам в unityhands.py,
код на C#, который выполняется внутри Unity, в папке unity_code.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
CODE_DIR = Path(__file__).resolve().parent / "unity_code"

PACKAGE = "com.unity.pipeline"
VERSION = "1.2.0"           # какую версию ставим
STEP = "1.1.0"              # через какую обновляется совсем ранняя (0.x): её настройки новая уже не понимает
PLACE = Path("Library") / "Pipeline" / ".unity-pipeline-port"  # сюда пакет пишет порт и пропуск
PATIENCE = 120.0            # столько ждём, пока Unity перезагружает код или импортирует файлы
CONNECT = 420.0             # а столько, пока она в первый раз скачивает и собирает пакет


class UnityError(Exception):
    """Не получилось, и текст уже написан для неё. kind говорит окну, чем помочь: connect (пакета нет, нужна
    кнопка), closed (Unity не открыта), old (версия не подходит), dialog, playing, lost и так далее."""

    def __init__(self, text: str, kind: str = ""):
        super().__init__(text)
        self.kind = kind


class CommandError(Exception):
    """Команда выполнилась с ошибкой: это для модели, она исправит. code: например, COMPILATION_ERROR."""

    def __init__(self, text: str, code: str = "", result=None):
        super().__init__(text)
        self.code, self.result = code, result


# ------------------------------------------------------------------ какой проект открыт

@dataclass
class Project:
    path: Path
    hwnd: int = 0
    pid: int = 0

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def version(self) -> str:
        try:
            m = re.search(r"m_EditorVersion:\s*(\S+)", (self.path / "ProjectSettings" / "ProjectVersion.txt").read_text("utf-8-sig"))
            return m[1] if m else ""
        except (OSError, ValueError):
            return ""


def human(version: str) -> str:
    """Как версию называют люди: «6000.7.1f1» это Unity 6.7."""
    v = numbers(version)
    return f"{v[0] // 1000}.{v[1]}" if v[0] >= 6000 else str(version)


def numbers(version: str) -> tuple[int, int, int]:
    """«6000.7.1f1» -> (6000, 7, 1)."""
    n = [int(x) for x in re.findall(r"\d+", str(version or ""))[:3]]
    return tuple(n + [0] * (3 - len(n)))


def root_of(path) -> Path | None:
    """Папка проекта, в которой лежит этот путь: в ней есть Assets и ProjectSettings."""
    try:
        p = Path(path).resolve()
    except (OSError, ValueError, RuntimeError):
        return None
    for d in (p, *p.parents):
        if (d / "Assets").is_dir() and (d / "ProjectSettings" / "ProjectVersion.txt").is_file():
            return d
    return None


_PROJECT_ARG = re.compile(r"""\s-(?:projectpath|createproject|openfile)[\s=]+(?:"([^"]+)"|(\S+))""", re.I)


def project_in(command_line: str) -> Path | None:
    """Какой проект просили открыть эту Unity. Сама строка запуска нигде не показывается и не пишется в журнал:
    в ней лежат пропуска Unity Hub."""
    for m in _PROJECT_ARG.finditer(" " + (command_line or "")):
        root = root_of(m[1] or m[2])
        if root:
            return root
    return None


def hub_projects(path: Path | None = None) -> list[Path]:
    """Проекты из списка Unity Hub, свежие первыми."""
    try:
        data = json.loads((path or Path(os.environ.get("APPDATA", "")) / "UnityHub" / "projects-v1.json").read_text("utf-8-sig"))
    except (OSError, ValueError):
        return []
    items = data.get("data") if isinstance(data, dict) else None
    items = items if isinstance(items, dict) else data if isinstance(data, dict) else {}
    said = [(float(v.get("lastModified") or 0), str(v.get("path") or k)) for k, v in items.items() if isinstance(v, dict)]
    return [r for r in (root_of(p) for _, p in sorted(said, reverse=True)) if r]


def by_title(title: str, known: list[Path]) -> Path | None:
    """Проект по заголовку окна «My project - SampleScene - Windows, Mac, Linux - Unity 6.7 …»."""
    for p in known:
        if (title or "").startswith(p.name + " - "):
            return p
    return None


if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    class _Text(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]


def _process(pid: int) -> tuple[str, str]:
    """(имя программы, строка запуска) чужого процесса."""
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "", ""
    try:
        buf, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        name = os.path.basename(buf.value) if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
        need = wintypes.ULONG()
        ntdll.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(need))  # ProcessCommandLineInformation
        if not need.value:
            return name, ""
        raw = ctypes.create_string_buffer(need.value)
        if ntdll.NtQueryInformationProcess(h, 60, raw, need.value, ctypes.byref(need)) != 0:
            return name, ""
        text = _Text.from_buffer(raw)
        return name, ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer else ""
    finally:
        kernel32.CloseHandle(h)


def gone(pid: int) -> bool:
    """Закрылась ли эта программа. Если не узнать, считаем, что нет."""
    if not IS_WINDOWS or not pid:
        return False
    h = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return True
    try:
        return kernel32.WaitForSingleObject(h, 0) == 0
    finally:
        kernel32.CloseHandle(h)


def _title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _windows() -> list[tuple[int, int]]:
    """Главные окна редактора Unity (окно, процесс), верхнее первым."""
    found = []

    def see(hwnd, _):
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        if cls.value == "UnityContainerWndClass" and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # GW_OWNER
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append((int(hwnd), pid.value))
        return True
    user32.EnumWindows(_EnumProc(see), 0)
    return found


def opened() -> list[Project]:
    """Открытые сейчас проекты, верхнее окно первым. Своё окно есть и у плавающих панелей: берём то, где заголовок проекта."""
    if not IS_WINDOWS:
        return []
    out: dict[int, Project] = {}
    hub = None
    for hwnd, pid in _windows():
        if pid in out:
            if " - Unity" in _title(hwnd):
                out[pid].hwnd = hwnd
            continue
        name, line = _process(pid)
        if name.casefold() != "unity.exe":
            continue
        root = project_in(line)
        if not root:
            hub = hub_projects() if hub is None else hub
            root = by_title(_title(hwnd), hub)
        if root:
            out[pid] = Project(root, hwnd, pid)
        else:
            log.info("unity: open window without a known project")
    return list(out.values())


def find(hwnd: int | None = None) -> Project:
    """Проект, в котором она работает: тот, чьё окно показали, а если не показывали, верхний."""
    all_ = opened()
    if not all_:
        raise UnityError("Не вижу открытой Unity. Открой свой проект и нажми ещё раз.", "closed")
    return next((p for p in all_ if hwnd and p.hwnd == hwnd), all_[0])


# ------------------------------------------------------------------ пакет в проекте

def package_of(root: Path) -> str:
    """Какая версия пакета связи записана в проекте, или пусто."""
    try:
        if (root / "Packages" / PACKAGE / "package.json").is_file():  # лежит прямо в проекте
            return str(json.loads((root / "Packages" / PACKAGE / "package.json").read_text("utf-8-sig")).get("version") or "")
        deps = json.loads((root / "Packages" / "manifest.json").read_text("utf-8-sig")).get("dependencies")
        return str((deps or {}).get(PACKAGE) or "")
    except (OSError, ValueError, AttributeError):
        return ""


def too_old(version: str) -> str:
    """Почему с этой Unity связь не получится, или пусто."""
    v = numbers(version)
    if version and v < (6000, 0, 0):
        return (f"Этот проект открыт в Unity {version}, а пакет связи работает начиная с Unity 6. Объяснять и показывать мышкой "
                "я могу и здесь, а делать сам только в проекте на Unity 6.")
    if (6000, 5, 0) <= v < (6000, 5, 3):
        return f"В Unity {version} пакет связи не запускается, это ошибка самой Unity. Обнови её до 6000.5.3 или новее через Unity Hub."
    return ""


def add_package(root: Path) -> str:
    """Записывает пакет в проект (прежний manifest.json остаётся в Library/Repetitor). Возвращает версию."""
    path = root / "Packages" / "manifest.json"
    try:
        raw = path.read_bytes().decode("utf-8-sig")
        data = json.loads(raw)
        deps = data["dependencies"]
        if not isinstance(deps, dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise UnityError("Не могу прочитать файл Packages/manifest.json в проекте, поэтому ничего в нём не меняю.") from e
    have = str(deps.get(PACKAGE) or "")
    if have and not have.startswith("0."):
        return have
    version = STEP if have else VERSION
    if have:
        deps[PACKAGE] = version
    else:  # на своё место по алфавиту, остальные строчки не трогаем
        items = list(deps.items())
        at = next((i for i, (k, _) in enumerate(items) if k > PACKAGE), len(items))
        data["dependencies"] = dict(items[:at] + [(PACKAGE, version)] + items[at:])
    text = json.dumps(data, ensure_ascii=False, indent=2) + ("\n" if raw.endswith("\n") else "")
    if "\r\n" in raw:
        text = text.replace("\n", "\r\n")
    try:
        keep = root / "Library" / "Repetitor"
        keep.mkdir(parents=True, exist_ok=True)
        (keep / "manifest.before.json").write_bytes(raw.encode("utf-8"))
        tmp = path.with_name("manifest.json.repetitor")
        tmp.write_bytes(text.encode("utf-8"))
        os.replace(tmp, path)
    except OSError as e:
        raise UnityError(f"Не получилось записать пакет в проект: {e.strerror or e}.") from e
    return version


def script_errors(root: Path, path: Path | None = None) -> list[str]:
    """Ошибки последней сборки скриптов из журнала самой Unity. Нужны, только пока связи ещё нет: с ошибками новый пакет не загрузится."""
    try:
        with open(path or Path(os.environ.get("LOCALAPPDATA", "")) / "Unity" / "Editor" / "Editor.log", "rb") as f:
            f.seek(max(0, f.seek(0, 2) - 400_000))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    at = text.rfind("Tundra build ")
    if at < 0 or not text.startswith("Tundra build failed", at):
        return []
    found = re.findall(r"^(Assets[\\/][^(\r\n]+)(\(\d+,\d+\): error \w+: [^\r\n]+)", text[max(0, text.rfind("Tundra build ", 0, at)):], re.M)
    return list(dict.fromkeys(f.replace("\\", "/") + rest for f, rest in found if (root / f.replace("\\", "/")).is_file()))


# ------------------------------------------------------------------ запросы к пакету

class _Away(Exception):
    """Сервера сейчас нет: Unity перезагружает код, закрыта или ещё не запустила пакет. Запрос точно не дошёл."""


class Link:
    """Один открытый проект и его сервер. Порт и пропуск перечитываются каждый раз: после перезагрузки кода они другие."""

    def __init__(self, project: Project, stop: Callable[[], bool] = lambda: False):
        self.project, self.stop = project, stop

    def _place(self) -> tuple[int, str]:
        try:
            d = json.loads((self.project.path / PLACE).read_text("utf-8-sig"))
            port = next((int(e["port"]) for e in d["endpoints"] or [] if e.get("type") == "http"), 0) if "endpoints" in d else int(d.get("port") or 0)
            token, pid = str(d.get("evalToken") or ""), int(d.get("pid") or 0)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise _Away("no descriptor") from e
        if self.project.pid and pid and pid != self.project.pid:
            raise _Away("descriptor of another run")  # остался от прошлого запуска
        if not port:
            raise UnityError("В Unity выключена связь с программами. Включи её: Edit → Project Settings → Pipeline → Editor, галочка HTTP.", "off")
        return port, token

    def _ask(self, method: str, path: str, body=None, timeout: float = 10.0) -> tuple[int, dict]:
        port, token = self._place()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            try:
                conn.connect()
            except OSError as e:
                raise _Away("refused") from e
            conn.request(method, path, None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
                         {"Authorization": "Bearer " + token, "Content-Type": "application/json; charset=utf-8"})
            r = conn.getresponse()
            raw = r.read()
            try:
                data = json.loads(raw.decode("utf-8", "replace") or "{}")
            except ValueError:
                data = {}
            return r.status, data if isinstance(data, dict) else {"result": data}
        finally:
            conn.close()

    def look(self, timeout: float = 1.5) -> dict:
        """Готова ли Unity: {"status": ready, settling, blocked_by_dialog, away или off, "dialog": …}. Не ждёт и не падает."""
        try:
            code, data = self._ask("GET", "/api/status", timeout=timeout)
            return data if code == 200 and data.get("status") else {"status": "away"}
        except UnityError as e:
            return {"status": e.kind}
        except (_Away, OSError, http.client.HTTPException):
            return {"status": "away"}

    def _rest(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.stop():
                raise UnityError("Остановлено.", "stopped")
            time.sleep(min(0.1, seconds))

    def call(self, command: str, params: dict | None = None, timeout: float = 30.0, patience: float = PATIENCE, sure: bool = False):
        """Выполняет команду пакета («script eval») и возвращает её результат. Пока Unity занята, ждёт до patience секунд.
        sure: команду можно повторить, если ответ потерялся по дороге (чтение, опрос хода)."""
        end = time.monotonic() + patience
        body = {"command": command, "parameters": params or {}, "timeout": int(timeout * 1000)}
        while True:
            lost = None
            try:
                code, data = self._ask("POST", "/api/exec", body, timeout + 15)
            except _Away as e:
                code, data, lost = 0, {}, e
            except (OSError, http.client.HTTPException) as e:
                if not sure:
                    raise UnityError("Связь с Unity прервалась посреди шага. Посмотри, не перезагружается ли она и не закрылась ли.", "lost") from e
                code, data, lost = 0, {}, e
            if code == 200 and data.get("success"):
                return data.get("result")
            if code in (503, 504) and (data.get("busyReason") == "blocked_by_dialog" or data.get("dialogs")):
                raise UnityError(_dialog(data.get("dialogs")), "dialog")
            if code == 504 or data.get("errorCode") == "TIMEOUT":
                raise UnityError(f"Unity не закончила шаг за {int(timeout)} секунд. Если она не отвечает, подожди или нажми в ней Esc.", "slow")
            if lost is None and code not in (401, 429, 503):
                raise CommandError(str(data.get("errorDetails") or data.get("error") or f"ответ {code}"), str(data.get("errorCode") or ""), data.get("result"))
            if lost is not None and gone(self.project.pid):
                raise UnityError("Unity закрылась.", "closed")
            if time.monotonic() > end:
                raise UnityError("Unity не отвечает. Проверь, что проект открыт, и посмотри, не ждёт ли она ответа в каком-нибудь окне.", "away")
            self._rest(0.4)

    def eval(self, code: str, timeout: float = 30.0, patience: float = PATIENCE):
        """Код C# внутри редактора. Свой, из unity_code, или уже проверенный danger()."""
        return self.call("script eval", {"code": code, "timeout": int(timeout), "auto-import": True}, timeout + 5, patience)

    def state(self, patience: float = PATIENCE) -> dict:
        return self.call("editor status", timeout=10, patience=patience, sure=True) or {}

    def commands(self, query: str, most: int = 12) -> list[dict]:
        """Команды пакета, в названии или описании которых есть это слово."""
        from urllib.parse import quote
        code, data = self._ask("GET", f"/api/commands?detail=full&limit={most}&query={quote(query)}")
        return [c for c in data.get("commands") or [] if isinstance(c, dict)] if code == 200 else []

    def console(self, tail: int = 20, level: str = "log", since: tuple | None = None) -> tuple[list[dict], tuple]:
        """Последние записи Console и место, с которого читать в следующий раз."""
        p = {"tail": tail, "level": level}
        if since:
            p |= {"since": since[0], "since-session": since[1]}
        r = self.call("console get", p, timeout=10, sure=True) or {}
        entries = [] if since and r.get("reset") else r.get("entries") or []
        return entries, (r.get("cursor", -1), r.get("session"))

    def visible(self, most: int = 12, level: str = "warn") -> list[dict]:
        """Что сейчас видно в окне Console. Пакет помнит и то, что она уже стёрла кнопкой Clear: это пропускаем."""
        r = self.call("console get", {"tail": 300, "level": level}, timeout=10, sure=True) or {}
        truth, out = r.get("groundTruth") or {}, []
        for kind, key in (("error", "consoleErrors"), ("warn", "consoleWarnings"), ("log", "consoleLogs")):
            mine = [e for e in r.get("entries") or [] if e.get("level") == kind]
            out += mine if truth.get(key) is None else mine[-truth[key]:] if truth[key] else []
        return sorted(out, key=lambda e: e.get("seq") or 0)[-most:]

    def compile(self, limit: float = 300.0) -> list[str]:
        """Импортирует новые и изменённые файлы и ждёт, пока скрипты соберутся. Возвращает ошибки."""
        try:
            r = self.call("script recompile", timeout=60) or {}
        except CommandError as e:  # пересобирать нечего, но ошибки в скриптах остались
            r = e.result if isinstance(e.result, dict) else {}
            if r.get("status") != "failed":
                raise
        errors, job = [], (r.get("operation") or {}).get("id")
        end = time.monotonic() + limit
        while r.get("status") in ("compiling", "resolving", "triggered", "reloading", "superseded"):
            if time.monotonic() > end:
                raise UnityError("Unity слишком долго собирает скрипты. Посмотри, что написано в её окне.", "slow")
            self._rest(0.5)
            which = {"id": job} if job and r["status"] != "superseded" else {}  # вместо нашей сборки началась новая: ждём её
            r = self.call("script recompile_status", which, timeout=10, sure=True) or {}
            errors = [str(x.get("message") if isinstance(x, dict) else x) for x in r.get("errors") or []]
        if (r.get("failed") or r.get("status") == "failed") and not errors:
            errors = [str(e.get("message")) for e in self.console(40, "error")[0] if "error CS" in str(e.get("message"))] or ["Unity не смогла собрать скрипты."]
        return list(dict.fromkeys(errors))

    def wait_ready(self, limit: float, say: Callable[[str], None] = lambda t: None) -> None:
        """Ждёт, пока сервер пакета заговорит: после подключения пакета это минута-другая."""
        end, started, told = time.monotonic() + limit, time.monotonic(), 0
        while True:
            s = self.look()
            if s["status"] == "ready":
                return
            if s["status"] == "off":
                self._place()
            if s["status"] == "blocked_by_dialog":
                raise UnityError(_dialog([s.get("dialog")]), "dialog")
            if gone(self.project.pid):
                raise UnityError("Unity закрылась.", "closed")
            if time.monotonic() - started > 20 and (bad := script_errors(self.project.path)):
                raise UnityError("В скриптах проекта есть ошибки, и пока они не исправлены, Unity не может загрузить новый пакет:\n" + "\n".join(bad[:3])
                                 + "\nСпроси меня про них, исправим, и потом нажми ещё раз.", "errors")
            if time.monotonic() > end:
                raise UnityError("Unity так и не ответила. Посмотри на её окно: нет ли там вопроса или красных ошибок в Console.", "away")
            spent = time.monotonic() - started
            if spent > 25 and told < 1:
                told = 1
                say("Unity скачивает и собирает пакет. В первый раз это занимает минуту-две.")
            if spent > 150 and told < 2:
                told = 2
                say("Всё ещё жду Unity. Если в ней есть красные ошибки в скриптах, пакет не заработает, пока их не исправить.")
            self._rest(0.5)


def _dialog(dialogs) -> str:
    d = next((x for x in dialogs or [] if isinstance(x, dict)), {})
    title = " ".join(str(d.get("title") or d.get("message") or "").split())[:120]
    return ("В Unity открыто окно с вопросом" + (f" «{title}»" if title else "") + ". Ответь в нём, потом нажми ещё раз: пока оно открыто, "
            "Unity ничего не делает.")


# ------------------------------------------------------------------ код C#

def code_of(name: str) -> str:
    return (CODE_DIR / name).read_text("utf-8")


def literal(text) -> str:
    """Текст в кавычках для кода C#: кавычки, косые черты и переносы строк уже экранированы."""
    return json.dumps(str(text), ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def literals(texts) -> str:
    return "new string[] { " + ", ".join(map(literal, texts)) + " }"


_STRING = re.compile(r'(\$@|@\$|\$|@)?"')
_CHAR = re.compile(r"'(?:\\[^\n]{1,9}?|[^'\\\n])'")


def bare(code: str) -> str:
    """Код без комментариев и без текста в кавычках: на их месте пробелы, строчки на своих местах. В $"…{x}…" то, что
    стоит в фигурных скобках, тоже код, и оно остаётся."""
    out, n = list(code), len(code)
    holes: list[list] = []  # открытые скобки внутри $"…": [строка с @, сколько ещё скобок внутри]

    def blank(a: int, b: int) -> None:
        out[a:b] = [c if c == "\n" else " " for c in code[a:b]]

    def text(i: int, verbatim: bool, inter: bool) -> tuple[int, bool]:
        a = i
        while i < n:
            c = code[i]
            if c == '"':
                if verbatim and code.startswith('""', i):
                    i += 2
                    continue
                blank(a, i)
                return i + 1, False
            if c == "\\" and not verbatim:
                i += 2
                continue
            if c == "\n" and not verbatim:  # строку не закрыли: дальше снова код
                break
            if c == "{" and inter:
                if code.startswith("{{", i):
                    i += 2
                    continue
                blank(a, i)
                return i + 1, True
            i += 1
        blank(a, min(i, n))
        return min(i, n), False

    i = 0
    while i < n:
        c = code[i]
        if c == "/" and code[i + 1:i + 2] in ("/", "*"):
            line = code[i + 1] == "/"
            j = code.find("\n" if line else "*/", i + 2)
            j = n if j < 0 else j if line else j + 2
            blank(i, j)
            i = j
        elif c in '$@"' and (m := _STRING.match(code, i)):
            kind = m[1] or ""
            i, hole = text(m.end(), "@" in kind, "$" in kind)
            if hole:
                holes.append(["@" in kind, 0])
        elif c == "'" and (m := _CHAR.match(code, i)):
            blank(i + 1, m.end() - 1)
            i = m.end()
        elif holes and c == "{":
            holes[-1][1] += 1
            i += 1
        elif holes and c == "}":
            if holes[-1][1]:
                holes[-1][1] -= 1
                i += 1
            else:
                verbatim = holes.pop()[0]
                i, hole = text(i + 1, verbatim, True)
                if hole:
                    holes.append([verbatim, 0])
        else:
            i += 1
    return "".join(out)


# Чего в коде модели быть не должно. Сцену и объекты можно менять как угодно: это отменяется. А файлы вне проекта,
# другие программы, интернет, сохранение и закрытие сцен отменить нельзя.
_FORBID = [(re.compile(p), why) for p, why in (
    (r"\bSystem\s*\.\s*IO\b(?!\s*(?:;|\.\s*Path\b))|\b(?:File|Directory|FileInfo|DirectoryInfo|DriveInfo|FileStream|FileUtil|FileSystem"
     r"|StreamWriter|StreamReader|BinaryWriter|BinaryReader)\b", "чтение и запись файлов на диске (скрипты пиши блоком file, для сохранений в игре возьми PlayerPrefs)"),
    (r"\bSystem\s*\.\s*Net\b|\bUnityWebRequest\w*|\bUnityEngine\s*\.\s*Networking\b|\b(?:WebClient|HttpClient|WebSocket|ClientWebSocket|TcpClient"
     r"|TcpListener|UdpClient|Socket|WWW)\b", "интернет и сеть"),
    (r"\bProcessStartInfo\b|\bDiagnostics\s*\.\s*Process\b|\bnew\s+Process\b|\bProcess\s*\.\s*(?:Start|Get\w+)|\bOpenURL\b|\bOpenWithDefaultApp\b"
     r"|\bRevealInFinder\b", "запуск других программ и открытие ссылок"),
    (r"\bMicrosoft\s*\.\s*Win32\b|\bRegistry(?:Key)?\b|\bEnvironment\s*\.\s*(?:Exit|FailFast|Get\w+|Set\w+|Expand\w+|CommandLine|UserName|MachineName)\b",
     "настройки Windows"),
    (r"\bSystem\s*\.\s*Reflection\b|\b(?:BindingFlags|MethodInfo|Activator|AppDomain|Assembly|AssemblyBuilder|DynamicMethod|Marshal|GCHandle|DllImport"
     r"|LibraryImport|InternalEditorUtility|UnityEditorInternal)\b|\b(?:unsafe|extern|dynamic|stackalloc)\b|\bUnity\s*\.\s*Pipeline\b"
     r"|\bLinq\s*\.\s*Expressions\b|\.\s*(?:GetMethods?|InvokeMember|CreateDelegate|DynamicInvoke)\s*\(|\bType\s*\.\s*GetType\b",
     "обходные пути (Reflection, unsafe, внутренности редактора); тип бери прямо по имени, закрытое поле ставь через R.Set"),
    (r"\bEditorSceneManager\s*\.\s*(?:Save|Open|New|Close|Restore)\w*|\bEditorApplication\s*\.\s*(?:Save|Open|New)\w*", "сохранение, открытие и закрытие сцен: это делает она сама"),
    (r"\bAssetDatabase\s*\.\s*(?:Delete\w*|MoveAssets?ToTrash|ExportPackage|ImportPackage|OpenAsset|StartAssetEditing|DisallowAutoRefresh)\b",
     "удаление и перенос файлов проекта наружу"),
    (r"\bExecuteMenuItem\b|\bEditorApplication\s*\.\s*(?:Exit|EnterPlaymode|ExitPlaymode|Step|LockReloadAssemblies)\b|\bEditorApplication\s*\.\s*isP\w+\s*=(?!=)"
     r"|\bRequestScript(?:Reload|Compilation)\b",
     "команды меню и управление самой Unity (игру запускай блоком play)"),
    (r"\bBuildPipeline\b|\bBuildPlayerWindow\b|\bSwitchActiveBuildTarget\w*", "сборка игры"),
    (r"\bPackageManager\b", "установка пакетов из кода (для этого есть блок package)"),
    (r"\bDisplayDialog\w*|\b(?:Open|Save)(?:File|Folder)Panel\w*|\bShowModal\w*", "окна с вопросами: пока они открыты, Unity стоит"),
    (r"\bEditorPrefs\b|\bSessionState\b", "настройки редактора"),
    (r"\bUndo\s*\.\s*(?:Clear|Perform|Revert|Increment|Collapse)\w*|\bR\s*\.\s*(?:Begin|End|Open|Back)\b", "управление отменой: она уже настроена"),
    (r"\bInitializeOnLoad(?:Method)?\b|\bInitializeOnEnterPlayMode\b|\bDidReloadScripts\b|\bAssetPostprocessor\b|\bAssetModificationProcessor\b|\bScriptedImporter\b",
     "код редактора, который запускается сам"),
)]
_ONLY_RUN = [(re.compile(r"\bPlayerPrefs\s*\.\s*DeleteAll\b"), "удаление всех сохранений игры")]
_LOOP = re.compile(r"\bwhile\s*\(\s*true\s*\)|\bfor\s*\(\s*;\s*;\s*[^;)]*\)")


def _body(code: str, at: int) -> str:
    """Тело цикла, который начинается здесь: до закрывающей скобки или до точки с запятой."""
    m = re.compile(r"\s*\{").match(code, at)
    if not m:
        return code[at:(code.find(";", at) + 1) or len(code)]
    depth, i = 1, m.end()
    while i < len(code) and depth:
        depth += {"{": 1, "}": -1}.get(code[i], 0)
        i += 1
    return code[m.end():i]


def danger(code: str, run: bool = True) -> str:
    """Почему этот код нельзя выполнять (run) или записывать в проект, или пусто. Это ответ модели: она поправит."""
    said = bare(str(code or ""))

    def at(pos: int) -> str:
        return f"строка {said.count(chr(10), 0, pos) + 1}"
    if "\\" in said:
        return f"{at(said.index(chr(92)))}: обратная косая черта вне кавычек."
    m = re.search(r"^[ \t]*#[ \t]*(?:r|load|line)\b", said, re.M)
    if m:
        return f"{at(m.start())}: директивы #r, #load и #line не нужны."
    for rule, why in _FORBID + (_ONLY_RUN if run else []):
        m = rule.search(said)
        if m:
            return f"{at(m.start())}, {' '.join(m[0].split())}: нельзя. {why[0].upper() + why[1:]}."
    for m in _LOOP.finditer(said):
        if not re.search(r"\b(?:yield|await|break|return|throw)\b", _body(said, m.end())):
            return f"{at(m.start())}: этот цикл никогда не закончится, и Unity зависнет."
    return ""


_DESTROY = re.compile(r"\b(?:UnityEngine\s*\.\s*)?(?:(?:Object|GameObject|Component|MonoBehaviour)\s*\.\s*Destroy(?:Immediate)?|Undo\s*\.\s*DestroyObjectImmediate)\s*(?=\()")
_USING = re.compile(r"^[ \t]*using[ \t]+(?:static[ \t]+)?[A-Za-z_][\w.]*(?:[ \t]*=[ \t]*[\w.<>, \t]+)?[ \t]*;[ \t]*(?=//|$)", re.M)


def step_code(code: str, title: str, job: str = "") -> tuple[str, int]:
    """Код модели вместе с помощником R и сколько строк стоит перед ним. Строчки using уезжают в самый верх,
    на их месте остаётся пусто, чтобы номера строк не сбились. Удаление всегда идёт через R.Delete: иначе его не отменить."""
    for m in reversed(list(_DESTROY.finditer(bare(code)))):
        code = code[:m.start()] + "R.Delete" + "\n" * m[0].count("\n") + code[m.end():]
    using = [" ".join(m[0].split()) for m in _USING.finditer(code)]
    head = " ".join(dict.fromkeys(using)) + "\n" + code_of("hands.cs").rstrip() + f"\nR.Begin({literal(title)}, {literal(job)});\n"
    return head + _USING.sub("", code), head.count("\n")


def end_code(broken: bool = False) -> str:
    return code_of("hands.cs") + f"\nreturn R.End({'true' if broken else 'false'});"


def own_lines(text: str, before: int) -> str:
    """Номера строк в сообщении Unity: не от начала всего, что мы отправили, а от начала кода модели."""
    def fix(m):
        n = int(m[2]) - before
        return f"{m[1]}{n}" if n > 0 else f"{m[1]}?"
    return re.sub(r"(\bline |\beval\.cs:)(\d+)", fix, text or "")
