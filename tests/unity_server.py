"""Поддельная Unity с пакетом Unity Pipeline: отвечает так же, как настоящий пакет 1.2 (адрес только 127.0.0.1, пропуск,
503 пока занята, обрыв на время перезагрузки кода, 400 с errorDetails). C# она не выполняет: что «случилось», говорят
пометки в самом коде: //@ make Имя, //@ change текст, //@ file Assets/…, //@ say текст, //@ throw, //@ cs (не компилируется)."""
import base64
import io
import json
import re
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image

COMMANDS = [
    {"command": "gameobject create", "description": "Create a GameObject or primitive", "readOnly": False, "destructive": False,
     "parameters": [{"name": "name", "description": "Name of the new object", "required": True}, {"name": "primitive", "description": "Cube, Sphere"}]},
    {"command": "gameobject delete", "description": "Delete a GameObject", "readOnly": False, "destructive": True, "parameters": [{"name": "target", "required": True}]},
    {"command": "gameobject find", "description": "Find GameObjects", "readOnly": True, "destructive": False, "parameters": [{"name": "name"}]},
    {"command": "settings.tags_layers set", "description": "Add tags and layers", "readOnly": False, "destructive": True,
     "parameters": [{"name": "add-tags"}, {"name": "confirm", "description": "Required"}]},
    {"command": "scene save", "description": "Save an open scene", "readOnly": False, "destructive": False, "parameters": [{"name": "path"}]},
    {"command": "editor quit", "description": "Quit the Editor", "readOnly": False, "destructive": True, "parameters": []},
    {"command": "build run", "description": "Build the player", "readOnly": False, "destructive": True, "parameters": [{"name": "confirm"}]},
]


def png(w=640, h=360, color=(60, 120, 90)) -> str:
    out = io.BytesIO()
    Image.new("RGB", (w, h), color).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


class FakeUnity:
    def __init__(self, root: Path, version="6000.7.1f1", package="1.2.0"):
        self.root = Path(root)
        for d in ("Assets/Scripts", "Assets/Scenes", "ProjectSettings", "Packages", "Library", "Temp"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        (self.root / "ProjectSettings/ProjectVersion.txt").write_text(f"m_EditorVersion: {version}\nm_EditorVersionWithRevision: {version} (abc)\n", "utf-8")
        (self.root / "ProjectSettings/TagManager.asset").write_text("tags: []\n", "utf-8")
        (self.root / "Assets/Scenes/SampleScene.unity").write_text("%YAML scene\n", "utf-8")
        deps = {"com.unity.inputsystem": "1.20.0", "com.unity.render-pipelines.universal": "17.7.0", "com.unity.ugui": "2.7.0"}
        if package:
            deps = {"com.unity.pipeline": package} | deps
        (self.root / "Packages/manifest.json").write_text(json.dumps({"dependencies": deps}, indent=2) + "\n", "utf-8")
        self.token = secrets.token_hex(8)
        self.pid = 4242
        self.server = None
        self.scene = ["Main Camera", "Directional Light", "Player"]
        self.dirty = False
        self.play = "stopped"
        self.tick = False
        self.dialog = ""            # заголовок открытого окна с вопросом
        self.busy_until = 0.0
        self.slow = ""              # на эту команду не отвечаем вовремя (504)
        self.entries: list[dict] = []
        self.seq = 0
        self.cleared = 0            # она нажала Clear: записи до этой в окне Console уже не видны, а пакет их помнит
        self.session = uuid.uuid4().hex
        self.errors: list[str] = []
        self.compiled = self._scripts()
        self.job = None             # идёт сборка: {"id", "until", "errors"}
        self.groups = [0]           # Undo: номера групп
        self.undo: list[tuple[int, list[str], str]] = []  # (группа, сцена до, название)
        self.at = "Assets/Scenes/SampleScene.unity"
        self.open_step = None
        self.jobs: dict[str, dict] = {}     # SessionState: что Unity помнит о каждом деле (scene, names, group, base, ours)
        self.bin: list[str] = []
        self.calls: list[tuple[str, dict]] = []
        self.evals: list[str] = []
        self.pipe_errors: list[str] = []
        self.reloads = 0
        self.keys: list[tuple] = []
        self.on_play = lambda: None
        self.error_pause = False
        self.installing = None      # сколько секунд «качать» пакет после того, как он появился в manifest.json
        self.lock = threading.RLock()

    # -------------------------------------------------- сервер

    def _scripts(self) -> dict:
        return {p.as_posix(): p.read_text("utf-8-sig") for p in sorted((self.root / "Assets").rglob("*.cs"))}

    @property
    def place(self) -> Path:
        return self.root / "Library/Pipeline/.unity-pipeline-port"

    def start(self) -> "FakeUnity":
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, code, data):
                raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def allowed(self):
                if self.headers.get("Host") != f"127.0.0.1:{fake.port}":
                    self.reply(400, {"error": "Bad Host"})
                elif self.headers.get("Origin"):
                    self.reply(403, {"error": "Origin"})
                elif self.headers.get("Authorization") != "Bearer " + fake.token:
                    self.reply(401, {"error": "Unauthorized"})
                else:
                    return True
                fake.pipe_errors.append(self.path)
                return False

            def do_GET(self):
                if not self.allowed():
                    return
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/api/status":
                    s = "blocked_by_dialog" if fake.dialog else "settling" if time.monotonic() < fake.busy_until else "ready"
                    self.reply(200, {"status": s, "dialog": {"title": fake.dialog}} if fake.dialog else {"status": s})
                elif u.path == "/api/commands":
                    found = [c for c in COMMANDS if q.get("query", "").lower() in (c["command"] + c["description"]).lower()]
                    self.reply(200, {"commands": found[:int(q.get("limit", 999))], "total": len(found)})
                else:
                    self.reply(404, {"error": "no"})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if not self.allowed():
                    return
                body = json.loads(raw.decode("utf-8"))
                name, params = body["command"], body.get("parameters") or {}
                fake.calls.append((name, params))
                try:
                    code, data = fake.handle(name, params)
                except ConnectionAbortedError:
                    self.close_connection = True
                    return
                self.reply(code, data)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.place.parent.mkdir(parents=True, exist_ok=True)
        self.place.write_text(json.dumps({"pid": self.pid, "port": "7800", "evalToken": self.token, "unityVersion": "6000.7.1f1",
                                          "endpoints": [{"type": "http", "port": str(self.port)}]}), "utf-8")
        return self

    def stop(self) -> None:
        self.place.unlink(missing_ok=True)
        if self.server:
            s, self.server = self.server, None
            s.shutdown()
            s.server_close()

    def reload(self, seconds=0.25) -> None:
        """Перезагрузка кода: сервера и файла с портом какое-то время нет."""
        self.reloads += 1
        self.open_step = None

        def go():
            self.stop()
            time.sleep(seconds)
            self.start()
        threading.Thread(target=go, daemon=True).start()

    # -------------------------------------------------- команды

    def log(self, level: str, message: str, stack: str = "") -> None:
        self.seq += 1
        self.entries.append({"seq": self.seq, "level": level, "logType": level, "message": message, "stackTrace": stack})

    @staticmethod
    def ok(result=None):
        return 200, {"success": True, "result": result}

    @staticmethod
    def bad(details, code=400):
        return code, {"success": False, "error": "Command Execution Failed", "errorDetails": details}

    def handle(self, name: str, p: dict):
        with self.lock:
            calm = name in ("console get", "console status", "script recompile_status", "package status", "editor status")
            if self.dialog and not calm:
                return 503, {"success": False, "error": "Server Busy", "errorDetails": "The Editor is waiting for user input", "status": "busy",
                             "busyReason": "blocked_by_dialog", "retryable": True, "dialogs": [{"title": self.dialog}]}
            if time.monotonic() < self.busy_until and not calm:
                return 503, {"success": False, "error": "Server Busy", "status": "busy", "busyReason": "settling", "retryable": True}
            if self.slow and self.slow in name:
                return 504, {"success": False, "error": "Request Timed Out", "errorCode": "TIMEOUT"}
            fn = getattr(self, "c_" + re.sub(r"[ .]", "_", name), None)
            return fn(p) if fn else self.bad(f"Unknown command {name}")

    def c_editor_status(self, p):
        return self.ok({"status": "playing" if self.play != "stopped" else "ready", "compiling": False, "playMode": self.play, "sceneDirty": self.dirty,
                        "autoTick": self.tick, "unityVersion": "6000.7.1f1"})

    def c_editor_set_auto_tick(self, p):
        self.tick = p.get("enabled", True)
        return self.ok({"enabled": self.tick})

    def c_console_get(self, p):
        rank = {"log": 0, "warn": 1, "error": 2}
        since, ok = p.get("since", -1), p.get("since-session") in (None, self.session)
        got = [e for e in self.entries if rank[e["level"]] >= rank[p.get("level", "log")] and (not ok or e["seq"] > since)]
        return self.ok({"entries": got[-p.get("tail", 100):], "cursor": self.seq, "session": self.session, "returned": len(got), "dropped": False, "reset": not ok,
                        "groundTruth": {"compilationFailed": bool(self.errors)} | {key: sum(e["level"] == lv and e["seq"] > self.cleared for e in self.entries)
                                                                                   for lv, key in (("error", "consoleErrors"), ("warn", "consoleWarnings"), ("log", "consoleLogs"))}})

    def c_script_recompile(self, p):
        now = self._scripts()
        if now == self.compiled and not self.errors:
            return self.ok({"status": "up_to_date"})
        errors = [f"{Path(k).relative_to(self.root).as_posix()}({v[:v.index('ОШИБКА')].count(chr(10)) + 1},5): error CS0103: The name 'ОШИБКА' does not exist"
                  for k, v in now.items() if "ОШИБКА" in v]
        if now == self.compiled:
            return 400, {"success": False, "error": "Command Execution Failed", "errorDetails": "scripts still have compile errors", "result": {"status": "failed"}}
        self.compiled, self.errors = now, errors
        self.job = {"id": uuid.uuid4().hex, "until": time.monotonic() + 0.3, "errors": errors}
        for e in errors:
            self.log("error", e)
        if not errors:
            self.entries = [e for e in self.entries if "error CS" not in e["message"]]
            threading.Timer(0.1, self.reload).start()
        return self.ok({"status": "compiling", "operation": {"command": "script recompile_status", "id": self.job["id"]}})

    def c_script_recompile_status(self, p):
        j = self.job or {}
        if time.monotonic() < j.get("until", 0):
            return self.ok({"status": "compiling", "id": j.get("id"), "failed": False, "errors": []})
        return self.ok({"status": "completed", "id": j.get("id"), "failed": bool(j.get("errors")), "errors": j.get("errors") or []})

    def c_asset_refresh(self, p):
        return self.ok()

    def c_editor_playmode_start(self, p):
        if self.errors:
            return self.bad("Cannot enter play mode while scripts have compile errors.")
        self.play = "paused" if self.error_pause else "playing"
        self.on_play()
        self.reload(0.15)
        return self.ok()

    def c_editor_playmode_stop(self, p):
        self.play = "stopped"
        return self.ok()

    def c_runtime_simulate_key(self, p):
        self.keys.append((p["key"], p["action"], self.play))
        return self.ok({"Command": "simulate_key", "Detail": "ok"}) if p["key"] != "Плохая" else self.bad("Unknown key")

    def c_runtime_simulate_pointer(self, p):
        self.keys.append((p["x"], p["y"], p["action"]))
        return self.ok({"Hits": []})

    def c_capture_game_view(self, p):
        return self.ok({"width": 640, "height": 360, "base64": png(), "gameViewWidth": 1920, "gameViewHeight": 1080})

    c_capture_scene_view = c_capture_game_view

    def c_gameobject_find(self, p):
        return self.ok([{"hierarchyPath": "/" + n} for n in self.scene if n == p.get("name")])

    def c_gameobject_create(self, p):
        self.scene.append(p["name"])
        return self.ok({"hierarchyPath": "/" + p["name"]})

    def c_settings_tags_layers_set(self, p):
        if not p.get("confirm"):
            return self.bad("Requires confirm=true")
        (self.root / "ProjectSettings/TagManager.asset").write_text("tags: [Enemy]\n", "utf-8")
        return self.ok({"tags": ["Enemy"]})

    def c_package_add(self, p):
        path = self.root / "Packages/manifest.json"
        d = json.loads(path.read_text("utf-8"))
        d["dependencies"][p["name"]] = "3.1.0"
        path.write_text(json.dumps(d, indent=2) + "\n", "utf-8")
        self.pkg = time.monotonic() + 0.3
        return self.ok({"status": "in_progress"})

    def c_package_status(self, p):
        return self.ok({"status": "completed" if time.monotonic() > getattr(self, "pkg", 0) else "in_progress"})

    def c_package_resolve(self, p):
        return self.ok({"status": "in_progress"})

    # -------------------------------------------------- выполнение кода

    def c_script_eval(self, p):
        code = p["code"]
        self.evals.append(code)
        last = code.rstrip().splitlines()[-1].strip()
        if "static class R\n" in code:
            return self._hands(code, last)
        return self._look(last)

    def _look(self, last: str):
        if "Look.Now" in last or "Look.Tree" in last:
            return self.ok("Unity 6000.7.1f1, проект «My project», сцена: Assets/Scenes/SampleScene.unity.\nСцена SampleScene:\n  " + "\n  ".join(self.scene) + "\n")
        if "Look.Where" in last:
            return self.ok("Player: position (0, 1, 0), rotation (0, 0, 0)")
        m = re.search(r'Look\.(?:Named|File)\("([^"]*)"', last)
        return self.ok((f"{m[1]}: включён" if m[1] in self.scene or m[1].startswith("Assets/") else f"Объекта «{m[1]}» в сцене нет.") if m else "ничего")

    def _hands(self, code: str, last: str):
        m = re.search(r'R\.Open\("(\w+)", "([^"]*)"\)', last)
        if m:
            copies = self._copies(m[2])
            self.jobs[m[1]] = {"scene": self.at, "names": [], "group": -1, "base": 0, "ours": 0}
            return self.ok({"copies": copies})
        if "return R.End(" in last:
            return self._end("true" in last)
        m = re.search(r'R\.Back\("(\w+)", (true|false), "([^"]*)"\)', last)
        if m:
            return self._back(m[1], m[2] == "true", m[3])
        m = re.search(r"R\.Bin\((.*)\);$", last)
        if m:
            files, old, new = (re.findall(r'"([^"]+)"', x) for x in re.findall(r"new string\[\] \{([^}]*)\}", m[1]))
            for a, b in zip(old, new):
                (self.root / b).parent.mkdir(parents=True, exist_ok=True)
                (self.root / a).rename(self.root / b)
                (self.root / (a + ".meta")).rename(self.root / (b + ".meta"))
            for f in files:
                self._trash(f)
            return self.ok([])
        title, job = re.search(r'^R\.Begin\("(.*)", "(\w*)"\);$', code, re.M).groups()
        mine = code[code.index("R.Begin(\"" + title):].split("\n", 1)
        head = code[:code.index(mine[1])].count("\n") if len(mine) > 1 and mine[1] else 0
        mine = mine[1] if len(mine) > 1 else ""
        if "//@ cs" in mine:
            n = head + mine[:mine.index("//@ cs")].count("\n") + 1
            return self.bad(f"COMPILATION_ERROR: 1 error\nline {n}, col 7: error CS1002: ; expected")
        mem = self.jobs.setdefault(job, {"scene": self.at, "names": [], "group": -1, "base": 0, "ours": 0})
        if self._astray(mem):
            return self.bad("RUNTIME_EXCEPTION: Exception: Repetitor.Astray\n  at Submission#0+R.Begin (System.String title, System.String job) [0x00015] in eval.cs:251")
        self.groups.append(self.groups[-1] + 1)
        if mem["group"] < 0:
            mem |= {"group": self.groups[-1], "base": len(self.undo), "names": list(self.scene)}
        step = self.open_step = {"job": job, "group": self.groups[-1], "scene": list(self.scene), "said": [], "made": [], "changed": [], "title": title}
        for what, arg in re.findall(r"//@ (\w+) ?(.*)", mine):
            if what == "make":
                self.scene.append(arg)
                step["made"].append(arg)
            elif what == "change":
                step["changed"].append(arg)
            elif what == "say":
                step["said"].append(arg)
            elif what == "log":
                self.log("log", arg)
            elif what == "error":
                self.log("error", arg, "at Assets/Scripts/Move.cs:7")
            elif what == "file":
                f = self.root / arg
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("new asset\n" if not f.exists() else f.read_text("utf-8") + "changed\n", "utf-8")
                for x in (f, f.parent):
                    if not x.with_name(x.name + ".meta").exists() and x.name != "Assets":
                        x.with_name(x.name + ".meta").write_text(f"guid: {uuid.uuid4().hex}\n", "utf-8")
            elif what == "hers":  # в эту секунду она сохранила свой скрипт
                (self.root / arg).write_text("class Hers { int now; }\n", "utf-8")
            elif what == "move":
                a, b = arg.split(" -> ")
                (self.root / a).rename(self.root / b)
                (self.root / (a + ".meta")).rename(self.root / (b + ".meta"))
            elif what == "reload":
                self.reload()
            elif what == "throw":
                n = head + mine[:mine.index("//@ throw")].count("\n") + 1
                return self.bad(f"RUNTIME_EXCEPTION: NullReferenceException: Object reference not set\n  at Submission#0 () [0x00012] in eval.cs:{n}")
        m = re.search(r"^return \"(.*)\";", mine, re.M)
        return self.ok(m[1] if m else None)

    def _trash(self, rel: str) -> None:
        import shutil
        for x in (self.root / rel, self.root / (rel + ".meta")):
            if x.is_dir():
                shutil.rmtree(x)
            elif x.exists():
                x.unlink()
        self.bin.append(rel)

    def _end(self, broken: bool):
        s, self.open_step = self.open_step, None
        if not s:
            return self.ok(None)
        mem = self.jobs[s["job"]]
        if broken:
            self.scene = s["scene"]
            mem["group"] = -1 if mem["group"] == s["group"] else mem["group"]
        else:
            self.undo.append((s["group"], s["scene"], s["title"]))
            self.dirty = True
        self.groups.append(self.groups[-1] + 1)
        mem["ours"] = self._ours(mem)
        return self.ok({"said": s["said"], "made": s["made"], "changed": s["changed"], "gone": [], "odd": []})

    def _ours(self, mem: dict) -> int:
        return sum(name.startswith("Репетитор") for _, _, name in self.undo[mem["base"]:])

    def _astray(self, mem: dict) -> bool:
        return not self._ours(mem) if mem["ours"] else mem["scene"] != self.at

    def click(self) -> None:
        """Она щёлкнула по объекту: счётчик шагов вырос, а правок нет."""
        self.groups.append(self.groups[-1] + 1)

    def edit(self, name: str) -> None:
        """Она сама что-то поменяла в сцене."""
        self.groups.append(self.groups[-1] + 1)
        self.undo.append((self.groups[-1], list(self.scene), f"Create {name}"))
        self.scene.append(name)

    def open_scene(self, path: str, scene: list[str]) -> None:
        """Она открыла другую сцену: Undo при этом стирается."""
        self.at, self.scene, self.undo = path, list(scene), []

    def restart(self) -> None:
        """Unity закрыли и открыли: прошлых отмен в ней больше нет."""
        self.jobs, self.undo, self.groups = {}, [], [0]
        self.token, self.pid = secrets.token_hex(8), self.pid + 1

    def _copies(self, folder: str) -> list[str]:
        file = f"{folder}/{Path(self.at).stem}.unity"
        (self.root / file).write_text("%YAML\n" + "".join(f"  m_Name: {n}\n" for n in self.scene), "utf-8")
        return [file]

    def _back(self, job: str, sure: bool, copies: str):
        if self.play != "stopped":
            return self.ok({"state": "playing"})
        mem = self.jobs.get(job)
        if not mem:
            return self.ok({"state": "lost"})
        group = mem["group"]
        if group < 0:
            return self.ok({"state": "ok"})
        if self._astray(mem):
            return self.ok({"state": "lost"})
        hers = [name for _, _, name in self.undo[mem["base"]:] if not name.startswith("Репетитор")]
        if hers and not sure:
            return self.ok({"state": "later", "hers": hers})
        for g, scene, _ in reversed(self.undo):
            if g >= group:
                self.scene = list(scene)
        self.undo = [u for u in self.undo if u[0] < group]
        self.groups.append(self.groups[-1] + 1)
        del self.jobs[job]
        was, now = list(mem["names"]), list(self.scene)
        for n in list(now):
            if n in was:
                was.remove(n)
                now.remove(n)
        return self.ok({"state": "ok", "extra": now, "lost": was, "copies": self._copies(copies)})
