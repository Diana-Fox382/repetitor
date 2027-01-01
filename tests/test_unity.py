"""«Сделать в Unity»: поиск проекта, подключение пакета, запросы к нему, проверка кода, работа по шагам и «Вернуть как было».
Вместо Unity поддельный сервер (unity_server.py), вместо модели готовые ответы."""
import json
import logging
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(SRC / "tests"))

import unity  # noqa: E402
import unityhands as hands  # noqa: E402
from unity_server import FakeUnity  # noqa: E402

unity.gone = lambda pid: False  # процесса поддельной Unity в Windows нет
fails = 0
WORK = Path(tempfile.mkdtemp(prefix="rep_unity_"))
LOG: list[str] = []
keep = logging.Handler()
keep.emit = lambda rec: LOG.append(rec.getMessage())
logging.getLogger("tutor").addHandler(keep)
logging.getLogger("tutor").setLevel(logging.INFO)


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def err(fn, *a, kind=Exception, **kw):
    try:
        fn(*a, **kw)
    except kind as e:
        return e
    return None


def fake(name, **kw):
    f = FakeUnity(WORK / name, **kw)
    return f, unity.Project(f.root, 0, f.pid)


# ------------------------------------------------------------------ какой проект открыт
f, pr = fake("My project")
check("version is read from the project", pr.version == "6000.7.1f1" and unity.numbers(pr.version) == (6000, 7, 1) and pr.name == "My project")
check("project folder is found from a file inside it", unity.root_of(f.root / "Assets/Scenes/SampleScene.unity") == f.root.resolve())
check("a plain folder is not a project", unity.root_of(WORK) is None)
line = rf'"C:\Program Files\Unity\Hub\Editor\6000.7.1f1\Editor\Unity.exe" -projectpath "{f.root}" -useHub -hubIPC -accessToken SECRET'
check("project from the command line", unity.project_in(line) == f.root.resolve())
check("project from an opened scene file", unity.project_in(f'Unity.exe -openfile "{f.root}/Assets/Scenes/SampleScene.unity"') == f.root.resolve())
check("no project in the command line", unity.project_in("Unity.exe -useHub") is None and unity.project_in("") is None)
hub = WORK / "projects-v1.json"
hub.write_text(json.dumps({"schema_version": "v1", "data": {str(f.root): {"title": "My project", "path": str(f.root), "lastModified": 5},
                                                            "/нет/такой": {"path": "/нет/такой", "lastModified": 9}}}), "utf-8")
check("projects from Unity Hub", unity.hub_projects(hub) == [f.root.resolve()] and unity.hub_projects(WORK / "нет.json") == [])
check("project by the window title", unity.by_title("My project - SampleScene - Windows, Mac, Linux - Unity 6.7 (6000.7.1f1)", [f.root]) == f.root
      and unity.by_title("My project 2 - SampleScene - Unity 6.7", [f.root]) is None)
e = err(unity.find, kind=unity.UnityError)
check("no open Unity: said in her words", e is not None and e.kind == "closed" and "Открой свой проект" in str(e))
check("too old versions are explained", "Unity 6" in unity.too_old("2022.3.10f1") and "6000.5.3" in unity.too_old("6000.5.1f1")
      and not unity.too_old("6000.7.1f1") and not unity.too_old("6000.0.1f1") and not unity.too_old("7000.0.1f1") and not unity.too_old(""))

# ------------------------------------------------------------------ пакет в проекте
g, _ = fake("без пакета", package="")
man = g.root / "Packages/manifest.json"
was = man.read_text("utf-8")
check("package is not there yet", unity.package_of(g.root) == "")
check("package is added", unity.add_package(g.root) == "1.2.0" and unity.package_of(g.root) == "1.2.0")
got = json.loads(man.read_text("utf-8"))["dependencies"]
check("the other lines stay, ours in its place", list(got) == ["com.unity.inputsystem", "com.unity.pipeline", "com.unity.render-pipelines.universal", "com.unity.ugui"]
      and man.read_text("utf-8").replace('    "com.unity.pipeline": "1.2.0",\n', "") == was, man.read_text("utf-8"))
check("the old manifest is kept", (g.root / "Library/Repetitor/manifest.before.json").read_text("utf-8") == was)
check("second time nothing changes", unity.add_package(g.root) == "1.2.0" and not list((g.root / "Packages").glob("*.repetitor")))
man.write_bytes(was.replace("\n", "\r\n").replace("com.unity.inputsystem", "com.unity.pipeline\": \"0.9.1\",\r\n    \"com.unity.inputsystem").encode("utf-8"))
check("very early package goes up through 1.1", unity.add_package(g.root) == "1.1.0" and b"\r\n" in man.read_bytes() and unity.package_of(g.root) == "1.1.0")
man.write_text("{ сломан", "utf-8")
e = err(unity.add_package, g.root, kind=unity.UnityError)
check("a broken manifest is left alone", e is not None and "ничего в нём не меняю" in str(e) and man.read_text("utf-8") == "{ сломан")

mark = "*** Tundra build "
logs = WORK / "Editor.log"
(f.root / "Assets/Scripts/Bad.cs").write_text("x", "utf-8")
err_line = "Assets\\Scripts\\Bad.cs(12,5): error CS1002: ; expected"
logs.write_text(f"{mark}success (1 seconds)\nAssets\\Scripts\\Gone.cs(1,1): error CS0001: чужая\n{err_line}\n{err_line}\n{mark}failed (2.35 seconds), 3 items updated\n{err_line}\n", "utf-8")
check("script errors from the log of Unity itself", unity.script_errors(f.root, logs) == ["Assets/Scripts/Bad.cs(12,5): error CS1002: ; expected"], str(unity.script_errors(f.root, logs)))
logs.write_text(logs.read_text("utf-8") + f"{mark}success (1 seconds)\n", "utf-8")
check("script errors: the last build is fine", unity.script_errors(f.root, logs) == [] and unity.script_errors(f.root, WORK / "нет.log") == [])
(f.root / "Assets/Scripts/Bad.cs").unlink()
check("version as people say it", [unity.human(v) for v in ("6000.7.1f1", "6000.0.1f1", "7000.0.2f1", "2022.3.5f1")] == ["6.7", "6.0", "7.0", "2022.3.5f1"])
check("texts go into C# quoted", unity.literal('а"б\\в\n\u2028') == '"а\\"б\\\\в\\n\\u2028"' and unity.literals(["a", "б"]) == 'new string[] { "a", "б" }')

# ------------------------------------------------------------------ проверка кода
for code in ('File.Delete("x");', 'System.IO.File.WriteAllText("a", "b");', "using F = System.IO.File;\nF.Delete(x);", "using static System.IO.File;",
             'var s = $"{File.ReadAllText(p)}";', "new StreamWriter(p);", "Directory.Delete(p, true);", "FileUtil.DeleteFileOrDirectory(p);",
             'System.Diagnostics.Process.Start("calc");', "var p = new Process();", "using P = System.Diagnostics.Process;", 'Application.OpenURL("http://x");',
             'new System.Net.WebClient();', "UnityWebRequest.Get(u);", "typeof(X).GetMethod(n).Invoke(null, null);", "Activator.CreateInstance(t);",
             "System.Reflection.Assembly.Load(b);", "unsafe { }", "[DllImport(\"user32\")]", "dynamic d = o;", "Type.GetType(n);", "Environment.Exit(0);",
             "Microsoft.Win32.Registry.CurrentUser", "EditorSceneManager.SaveOpenScenes();", "EditorSceneManager . OpenScene(p);", "AssetDatabase.DeleteAsset(p);",
             "AssetDatabase.MoveAssetToTrash(p);", 'EditorApplication.ExecuteMenuItem("File/Save");', "EditorApplication.Exit(0);", "EditorApplication.isPlaying = true;",
             "BuildPipeline.BuildPlayer(o);", "UnityEditor.PackageManager.Client.Add(n);", 'EditorUtility.DisplayDialog("a","b","c");', "EditorPrefs.DeleteAll();",
             "Undo.ClearAll();", "R.End();", "[InitializeOnLoad] class A {}", "class A : AssetPostprocessor {}", "while (true) { x++; }", "for (;;) x++;",
             "\\u0046ile.Delete(p);", "#r \"x.dll\"", "#load \"x.csx\"", "Unity.Pipeline.Editor.X();", "PlayerPrefs.DeleteAll();", "EditorUtility.RequestScriptReload();"):
    check(f"refused: {code[:48]!r}", bool(unity.danger(code)))
for code in ('Debug.Log("File.Delete и Process.Start");', "// File.Delete(p)\nvar a = 1; /* Directory */", 'var s = @"C:\\temp\\""File""";', "var s = $\"{{File}} {go.name:F2}\";",
             "rb.bodyType = RigidbodyType2D.Dynamic;", "if (EditorApplication.isPlaying == false) return;", "System.IO.Path.GetFileName(p);", "using System.IO;\nvar n = 1;",
             "IEnumerator Go() { while (true) { yield return null; } }", "while (true) { if (x > 3) break; x++; }", "EditorSceneManager.MarkSceneDirty(s);",
             "AssetDatabase.CreateAsset(m, \"Assets/a.mat\");", "Undo.RecordObject(o, n);", "char c = '\"'; var d = '\\''; var e = '\\\\';", "PlayerPrefs.SetInt(\"score\", 5);",
             "[RuntimeInitializeOnLoadMethod] static void A() {}", "var t = typeof(Rigidbody);", "SceneManager.LoadScene(1);", "AssetDatabase.MoveAsset(a, b);"):
    check(f"allowed: {code[:48]!r}", not unity.danger(code), unity.danger(code))
check("progress of her own game may be erased in a script, but not in a step", not unity.danger("PlayerPrefs.DeleteAll();", run=False))
check("the place is named", unity.danger('var a = 1;\n\nFile.Delete("x");').startswith("строка 3, File"), unity.danger('var a = 1;\n\nFile.Delete("x");'))
code = 'using System.IO;\nusing UI = UnityEngine.UI;\nvar a = 1;\nusing (var z = Foo()) { }\nusing var q = Foo();\nreturn a;'
full, head = unity.step_code(code, 'Репетитор: "пол"', "abc")
rows = full.splitlines()
check("using lines go to the top, the rest stays on its line", rows[0] == "using System.IO; using UI = UnityEngine.UI;" and rows[head:] == ["", "", "var a = 1;", "using (var z = Foo()) { }", "using var q = Foo();", "return a;"], str(rows[head:]))
full, head = unity.step_code('Object.DestroyImmediate(go.GetComponent<Collider>());\nUnityEngine.Object.Destroy (a);\nUndo.DestroyObjectImmediate(b);\nvar s = "Object.DestroyImmediate(x)"; // Object.Destroy(y)\nmy.Destroy(z);', "x")
check("deleting goes through R.Delete, texts stay", full.splitlines()[head:] == ["R.Delete(go.GetComponent<Collider>());", "R.Delete(a);", "R.Delete(b);", 'var s = "Object.DestroyImmediate(x)"; // Object.Destroy(y)', "my.Destroy(z);"], str(full.splitlines()[head:]))
full, head = unity.step_code(code, 'Репетитор: "пол"')
check("the step has a name in Undo", rows[head - 1] == 'R.Begin("Репетитор: \\"пол\\"", "abc");')
check("line numbers are her code's", unity.own_lines(f"line {head + 4}, col 2: error … in eval.cs:{head + 6} и eval.cs:line {head + 1}", head) == "line 4, col 2: error … in eval.cs:6 и eval.cs:line 1")
for name in ("look.cs", "hands.cs"):
    text = unity.code_of(name)
    check(f"{name}: no long dashes, no Windows line ends", "—" not in text and "–" not in text and "\r" not in text)

# ------------------------------------------------------------------ запросы
f.start()
link = unity.Link(pr)
check("Unity is ready", link.look() == {"status": "ready"} and link.state()["playMode"] == "stopped")
check("a value from the code comes back", link.eval('static class R\n{ }\nR.Begin("x", "j");\nreturn "привет";') == "привет")
f._end(False)
e = err(link.call, "нет такой", kind=unity.CommandError)
check("a failed command is told to the model", e is not None and "Unknown command" in str(e))
token, f.token = f.token, "другой"
n = len(f.pipe_errors)
threading.Timer(0.6, lambda: setattr(f, "token", token)).start()
check("a stale pass: waits for the new one", link.state()["playMode"] == "stopped" and len(f.pipe_errors) > n)
f.reload(0.5)
while f.place.exists():
    time.sleep(0.005)
t0 = time.monotonic()
check("code reload is waited through", link.state()["playMode"] == "stopped" and time.monotonic() - t0 > 0.2)
f.busy_until = time.monotonic() + 0.7
t0 = time.monotonic()
check("busy Unity is waited through", link.eval("return Look.Now(1);").startswith("Unity 6000") and time.monotonic() - t0 > 0.5)
f.dialog = "Сохранить сцену?"
e = err(link.eval, "return 1;", kind=unity.UnityError)
check("an open question is named", e is not None and e.kind == "dialog" and "«Сохранить сцену?»" in str(e) and link.look()["status"] == "blocked_by_dialog")
f.dialog = ""
f.slow = "script eval"
n = len(f.calls)
e = err(link.eval, "return 1;", kind=unity.UnityError)
check("a step that hangs is not sent twice", e is not None and e.kind == "slow" and len(f.calls) == n + 1)
f.slow = ""
keep = f.handle
f.handle = lambda n, p: (504, {"success": False, "errorCode": "TIMEOUT", "errorDetails": "The Editor is waiting for user input", "dialogs": [{"title": "Импорт"}]})
e = err(link.eval, "return 1;", kind=unity.UnityError)
check("a question that opened during the step is named too", e is not None and e.kind == "dialog" and "«Импорт»" in str(e))
f.handle = keep
whole = f.place.read_text("utf-8")
f.place.write_text(json.dumps({"pid": f.pid, "evalToken": f.token, "port": f.port}), "utf-8")
check("older packages write only the port", link.state()["playMode"] == "stopped")
f.place.write_text(whole, "utf-8")
other = unity.Link(unity.Project(f.root, 0, 999))
e = err(other.call, "editor status", patience=0.5, kind=unity.UnityError)
check("the file of another run is not used", e is not None and e.kind == "away" and other.look()["status"] == "away")
f.place.write_text(json.dumps({"pid": f.pid, "evalToken": f.token, "endpoints": []}), "utf-8")
e = err(link.state, kind=unity.UnityError)
check("the server is switched off in the settings: told where", e is not None and e.kind == "off" and "Project Settings" in str(e) and link.look()["status"] == "off")
f.stop()
was, unity.gone = unity.gone, lambda pid: True
e = err(link.state, kind=unity.UnityError)
check("Unity is closed meanwhile: said at once", e is not None and e.kind == "closed")
e = err(link.wait_ready, 20, kind=unity.UnityError)
check("Unity is closed while we wait for the package", e is not None and e.kind == "closed")
unity.gone = was
stop = threading.Event()
waiting = unity.Link(pr, stop.is_set)
threading.Timer(0.3, stop.set).start()
t0 = time.monotonic()
e = err(waiting.state, kind=unity.UnityError)
check("«Остановить» works while waiting", e is not None and e.kind == "stopped" and time.monotonic() - t0 < 2)
told = []
threading.Timer(0.8, f.start).start()
link.wait_ready(20, told.append)
check("after the package is added we wait for its server", link.look()["status"] == "ready" and told == [])
f.log("log", "Старт")
f.log("error", "NullReferenceException: Object reference not set", "Move.Update () (at Assets/Scripts/Move.cs:12)")
f.log("error", "NullReferenceException: Object reference not set", "Move.Update () (at Assets/Scripts/Move.cs:12)")
entries, since = link.console()
check("Console for the model: errors first, repeats together, with a place", hands.console_text(entries).splitlines()[0]
      == "  ошибка: NullReferenceException: Object reference not set (Assets/Scripts/Move.cs:12) (раз: 2)", hands.console_text(entries))
check("Console as she sees it: errors and warnings", [e["level"] for e in link.visible()] == ["error", "error"] and [e["level"] for e in link.visible(2, "log")] == ["error", "error"] and len(link.visible(9, "log")) == 3)
f.cleared = f.seq
f.log("warn", "Новое")
check("Console as she sees it: cleared is gone", [e["message"] for e in link.visible()] == ["Новое"] and len(link.console(9)[0]) == 4)
f.entries.pop()
entries, since = link.console()
check("Console: a place with spaces in its name", "(Assets/My Scripts/Move it.cs:7)" in hands.console_text([{"level": "error", "message": "Плохо", "stackTrace": "Move.A () (at Assets/My Scripts/Move it.cs:7)"}]))
check("Console: only what is new", link.console(20, "log", since)[0] == [] and link.console(20, "log", (since[0], "чужая"))[0] == [])
(f.root / "Assets/Scripts/A.cs").write_text("class A { void B() {\n ОШИБКА } }", "utf-8")
got = link.compile()
check("compile errors come back with their places", got == ["Assets/Scripts/A.cs(2,5): error CS0103: The name 'ОШИБКА' does not exist"], str(got))
check("compile errors stay until fixed", link.compile() == got)
(f.root / "Assets/Scripts/A.cs").write_text("class A { }", "utf-8")
n = f.reloads
check("a clean compile waits for the reload", link.compile() == [] and f.reloads == n + 1 and link.state()["playMode"] == "stopped")
check("nothing to compile", link.compile() == [] and f.reloads == n + 1)
(f.root / "Assets/Scripts/A.cs").unlink()
link.compile()

# ------------------------------------------------------------------ ответ модели
R3 = "```"
r = hands.parse_reply(f"**Пишу скрипт.**\n\n{R3}file Assets/Scripts/Move.cs\nusing UnityEngine;\n{R3}\n{R3}run Пол и игрок\nvar a = 1;\n{R3}\n{R3}play 4\nkey Space 1\n{R3}\n{R3}done\nГотово.\n{R3}")
check("reply: a phrase and steps in order", r.say == "Пишу скрипт." and [(s.kind, s.arg) for s in r.steps] == [("file", "Assets/Scripts/Move.cs"), ("run", "Пол и игрок"), ("play", "4")] and r.done == "Готово.")
r = hands.parse_reply(f"Скрипт\n{R3}csharp Assets/Scripts/Move.cs\nclass Move {{}}\n{R3}\n{R3}cs\n// Assets/Scripts/Two.cs\nclass Two {{}}\n{R3}")
check("reply: csharp with a path is a file", [(s.kind, s.arg) for s in r.steps] == [("file", "Assets/Scripts/Move.cs"), ("file", "Assets/Scripts/Two.cs")])
check("reply: code without a place is not guessed", "непонятно" in str(err(hands.parse_reply, f"Вот\n{R3}csharp\nvar a = 1;\n{R3}", kind=unity.CommandError)))
check("reply: a cut block is not run", "оборвался" in str(err(hands.parse_reply, f"Вот\n{R3}look\nscene\n{R3}\n{R3}file Assets/A.cs\nclass A {{", kind=unity.CommandError)))
check("reply: no steps at all", "ни одного шага" in str(err(hands.parse_reply, "Сейчас сделаю!", kind=unity.CommandError)))

# ------------------------------------------------------------------ дело целиком
CARD = []


def work(f, pr, replies, task="Сделай пол и игрока", **kw):
    """Дело с готовыми ответами модели. Возвращает (job, итог, что получала модель)."""
    seen, answers = [], list(replies)

    def ask(turns):
        seen.append(list(turns))
        a = answers.pop(0)
        a = a(turns) if callable(a) else a
        return a if isinstance(a, tuple) else (a, False)
    CARD.clear()
    job = hands.Job(unity.Link(pr), task, "Она спросила: «Сделай сцену».", ask, say=lambda n, t: CARD.append(("say", n, t)),
                    step=lambda n, i, t, s, c="": CARD.append((s, t, bool(c))), picture=lambda b, label: type("Rec", (), {"w": 640, "h": 360, "label": label})(), **kw)
    try:
        res = job.run()
    except unity.UnityError as e:
        res = e
    return job, res, seen


def last(seen):
    return seen[-1][-1].text


MOVE = "using UnityEngine;\npublic class Move : MonoBehaviour\n{\n    [SerializeField] private float speed = 5f;\n}\n"
f.tick, f.entries = False, []
before = {p.relative_to(f.root).as_posix(): p.read_bytes() for p in (f.root / "Assets").rglob("*") if p.is_file()}
job, res, seen = work(f, pr, [
    f"Пишу скрипт движения.\n{R3}file Assets/Scripts/Move.cs\n{MOVE}{R3}\n{R3}run Пол и материал\n//@ make Floor\n//@ file Assets/Materials/Green.mat\n//@ say Пол готов\n{R3}",
    f"Проверяю в игре.\n{R3}play 1\nkey Space 0.2\nhold W 0.3 0.6\nwatch Player\n{R3}",
    f"Готово.\n{R3}done\nПол есть, игрок ходит.\n{R3}"])
first = seen[0][0].text
check("the model gets the task, her words and the project", "Задача: Сделай пол и игрока" in first and "Она спросила" in first and "Сцена SampleScene:" in first and "В Console чисто" in first, first)
check("the job is done", res == (True, "Пол есть, игрок ходит."), str(res))
check("the script is written", (f.root / "Assets/Scripts/Move.cs").read_bytes() == MOVE.replace("\n", "\r\n").encode("utf-8"))
step = seen[1][-1].text
check("scripts are compiled before the code runs", "1. file Assets/Scripts/Move.cs: создан." in step and [n for n, _ in f.calls].index("script recompile") < len(f.calls), step)
check("the model is told what came out", "Пол готов" in step and "Создано: Floor" in step and "Новые файлы: Assets/Materials/Green.mat" in step, step)
play = seen[2][-1].text
check("the game was watched", "игра шла 1 с." in play and play.count("Player: position") == 5 and "картинка приложена" in play and "Console: чисто" in play, play)
check("keys were pressed while the game ran", [k for k in f.keys] == [("Space", "press", "playing"), ("W", "down", "playing"), ("W", "up", "playing")], str(f.keys))
check("the picture goes to the model", len(seen[2][-1].images) == 1 and seen[2][-1].images[0].label == "окно Game в Unity")
check("the game is stopped and Unity may sleep again", f.play == "stopped" and f.tick is False)
check("the card: phrases and steps", CARD[0] == ("say", 1, "Пишу скрипт движения.") and ("ok", "Файл Move.cs", True) in CARD and ("ok", "Пол и материал", True) in CARD
      and ("ok", "Запускаю игру и смотрю, что выйдет", False) in CARD, str(CARD))
check("files of the job", sorted(job.files.made) == ["Assets/Materials/Green.mat", "Assets/Scripts/Move.cs"] and job.files.folders == ["Assets/Materials"] and not job.files.changed,
      str((job.files.made, job.files.folders, job.files.changed)))
check("her scenes are never saved", not any(n.startswith(("scene save", "editor save")) for n, _ in f.calls))
check("what is remembered", hands.deeds(job, res[1]) == {"summary": "Пол есть, игрок ходит.", "files": ["Assets/Materials/Green.mat", "Assets/Scripts/Move.cs"], "scene": True})

check("a copy of the scene is kept aside, the scene itself is not saved", len(job.copies) == 1 and re.fullmatch(r"Library/Repetitor/[\d -]+/before/SampleScene\.unity", job.copies[0]) is not None
      and "Player" in (f.root / job.copies[0]).read_text("utf-8") and "Floor" not in (f.root / job.copies[0]).read_text("utf-8"), str(job.copies))
LOG.clear()
r = hands.undo(job, pr)
check("the log tells whether the scene is the same", any("строчка в строчку" in x for x in LOG), str(LOG))
now = {p.relative_to(f.root).as_posix(): p.read_bytes() for p in (f.root / "Assets").rglob("*") if p.is_file()}
check("«Вернуть как было»: scene and files are back", r["ok"] and r["message"] == "Всё снова как было." and f.scene == ["Main Camera", "Directional Light", "Player"] and now == before, str((r, f.scene, set(now) ^ set(before))))
check("new files went to the bin with their folder", sorted(f.bin) == ["Assets/Materials", "Assets/Materials/Green.mat", "Assets/Scripts/Move.cs"], str(f.bin))

# ошибки: компиляция, падение, опасный код
f.calls.clear()
job, res, seen = work(f, pr, [
    f"Пишу.\n{R3}file Assets/Scripts/Jump.cs\nclass Jump {{\n ОШИБКА }}\n{R3}\n{R3}run Дальше\n//@ make Cube\n{R3}",
    f"Исправляю.\n{R3}file Assets/Scripts/Jump.cs\nclass Jump {{ }}\n{R3}",
    f"Ставлю куб.\n{R3}run Куб\nvar a = 1;\n//@ make Cube\n//@ file Assets/Half.mat\n//@ throw\n{R3}\n{R3}done\nвсё\n{R3}",
    f"Ещё раз.\n{R3}run Куб\nusing UnityEngine.UI;\nvar b = 2\n//@ cs\n{R3}",
    f"Так.\n{R3}run Куб\nFile.Delete(\"x\");\n{R3}",
    f"Вот.\n{R3}run Куб\n//@ make Cube\n//@ error Плохо дело\nreturn \"42\";\n{R3}",
    f"Всё.\n{R3}done\nКуб стоит.\n{R3}"])
texts = [s[-1].text for s in seen]
check("compile errors stop the rest and go to the model", "Сначала исправь скрипты" in texts[1] and "Assets/Scripts/Jump.cs(2,5): error CS0103" in texts[1], texts[1])
check("a fixed script compiles", "обновлён" in texts[2] and "Компиляция: ошибок нет" in texts[2], texts[2])
check("a fallen step is taken back whole", "код упал, и всё, что он успел, отменено" in texts[3] and "eval.cs:4" in texts[3] and "Остальное из этого ответа не выполнено" in texts[3]
      and "Assets/Half.mat" in f.bin and not (f.root / "Assets/Half.mat").exists(), texts[3])
check("compile error of a step with the right line", "код не запущен, в нём ошибки" in texts[4] and "line 3, col 7" in texts[4], texts[4])
check("dangerous code never reaches Unity", "строка 1, File: нельзя" in texts[5] and not any('File.Delete("x")' in e for e in f.evals), texts[5])
check("value and Console after a step", "Вернулось: 42" in texts[6] and "ошибка: Плохо дело" in texts[6], texts[6])
check("the job goes on to the end", res == (True, "Куб стоит.") and f.scene.count("Cube") == 1, str((res, f.scene)))

# правки после нас
f.click()
r = hands.undo(job, pr)
check("clicks after the job are not edits", r["ok"] and "Cube" not in f.scene, str(r))
job, res, seen = work(f, pr, [f"Пол.\n{R3}run Пол\n//@ make Floor\n{R3}\n{R3}file Assets/Scripts/Keep.cs\nclass Keep {{ }}\n{R3}\n{R3}file Assets/Scripts/Other.cs\nclass Other {{ }}\n{R3}\n{R3}done\nок\n{R3}"])
f.edit("Her tree")
(f.root / "Assets/Scripts/Keep.cs").write_text("class Keep { int hers; }", "utf-8")
r = hands.undo(job, pr)
check("her later edits: asks first and names them", "(Create Her tree)" in r.get("confirm", "") and "отменится и это" in r["confirm"] and "Floor" in f.scene and (f.root / "Assets/Scripts/Other.cs").exists(), str(r))
r = hands.undo(job, pr, sure=True)
check("her later edits: goes back when she agrees, but her file stays", r["ok"] and "Floor" not in f.scene and "Her tree" not in f.scene and "Assets/Scripts/Keep.cs" in r["message"]
      and (f.root / "Assets/Scripts/Keep.cs").read_text("utf-8") == "class Keep { int hers; }" and not (f.root / "Assets/Scripts/Other.cs").exists(), str(r))

# файл, который был до нас
(f.root / "Assets/Scripts/Old.cs").write_bytes("class Old { // её\n}\n".encode("utf-8"))
(f.root / "Assets/Mat.mat").write_text("old\n", "utf-8")
(f.root / "Assets/Mat.mat.meta").write_text("guid: " + "a" * 32 + "\n", "utf-8")
link.compile()
job, res, seen = work(f, pr, [
    f"Меняю.\n{R3}file Assets/Scripts/Old.cs\nclass Old {{ int a; }}\n{R3}",
    f"Читаю.\n{R3}look\nfile Assets/Scripts/Old.cs\nfiles Assets/Scripts\nfind её\nobject Player\nobject Нет\n{R3}",
    f"Меняю.\n{R3}file Assets/Scripts/Old.cs\nclass Old {{ int a; }}\n{R3}\n{R3}run Цвет\n//@ file Assets/Mat.mat\n{R3}",
    f"Переношу.\n{R3}run Папка\n//@ move Assets/Mat.mat -> Assets/Scripts/Mat.mat\n{R3}\n{R3}command settings.tags_layers set\n{{\"add-tags\": [\"Enemy\"]}}\n{R3}",
    f"Ок.\n{R3}done\nГотово\n{R3}"])
texts = [s[-1].text for s in seen]
check("an unread file is not overwritten", "уже есть в проекте. Сначала прочитай" in texts[1], texts[1])
check("looking: file, list, search, objects", "class Old { // её" in texts[2] and "Assets/Scripts/Old.cs (1 КБ)" in texts[2] and "Assets/Scripts/Old.cs:1:" in texts[2]
      and "Player: включён" in texts[2] and "Объекта «Нет» в сцене нет" in texts[2], texts[2])
check("after reading it is rewritten, line ends as they were", (f.root / "Assets/Scripts/Old.cs").read_bytes() == b"class Old { int a; }\n")
check("changed and moved files are known", sorted(job.files.changed) == ["Assets/Mat.mat", "Assets/Scripts/Old.cs", "ProjectSettings/TagManager.asset"] and job.files.moved == {"Assets/Mat.mat": "Assets/Scripts/Mat.mat"}
      and not job.files.made, str((job.files.changed, job.files.moved, job.files.made)))
r = hands.undo(job, pr)
check("her file, the moved file and the settings are back", r["ok"] and (f.root / "Assets/Scripts/Old.cs").read_bytes() == "class Old { // её\n}\n".encode("utf-8")
      and (f.root / "Assets/Mat.mat").read_text("utf-8") == "old\n" and not (f.root / "Assets/Scripts/Mat.mat").exists()
      and (f.root / "ProjectSettings/TagManager.asset").read_text("utf-8") == "tags: []\n" and "перезапустишь Unity" in r["message"], str(r))

# файл, который она добавила уже после начала, и огромный проект
def add_late(turns):
    (f.root / "Assets/Scripts/Late.cs").write_text("class Late { }\n", "utf-8")
    return f"а\n{R3}look\nfile Assets/Scripts/Late.cs\n{R3}\n{R3}file Assets/Scripts/Late.cs\nclass Late {{ int a; }}\n{R3}"


# она правит скрипты, пока помощник работает
def saves(rel, text, reply):
    """Ответ модели, перед которым она успела сохранить свой файл."""
    def fn(turns):
        (f.root / rel).write_text(text, "utf-8")
        return reply
    return fn


S = "Assets/Scripts/"
for name in ("Shared", "Ours", "Both"):
    (f.root / (S + name + ".cs")).write_text(f"class {name} {{ }}\n", "utf-8")
link.compile()
writes = lambda name, body: f"а\n{R3}file {S}{name}.cs\n{body}\n{R3}"
job, res, seen = work(f, pr, [
    f"а\n{R3}look\nfile {S}Shared.cs\nfile {S}Ours.cs\nfile {S}Both.cs\n{R3}",
    saves(S + "Shared.cs", "class Shared { int hers; }\n", writes("Shared", "class Shared { int ours; }")),
    f"а\n{R3}look\nfile {S}Shared.cs\n{R3}",
    writes("Shared", "class Shared { int hers, ours; }"),
    writes("Ours", "class Ours { int ours; }"),
    saves(S + "Ours.cs", "class Ours { int ours, hers; }\n", writes("Both", "class Both { int a; }")),
    saves(S + "Both.cs", "class Both { int a, hers; }\n", f"а\n{R3}look\nfile {S}Both.cs\n{R3}"),
    writes("Both", "class Both { int a, hers, b; }"),
    f"а\n{R3}run Шаг\n//@ make Cube\n//@ hers {S}Hers.cs\n{R3}\n{R3}done\nок\n{R3}"])
texts = [s[-1].text for s in seen]
check("she saved the script after the model had read it: not overwritten", "за это время" in texts[2] and "int hers; }" in texts[3], texts[2])
check("after reading it again the script is written", "обновлён" in texts[4], texts[4])
check("her own script saved during a step is not ours", S + "Hers.cs" not in {**job.files.made, **job.files.changed} and sorted(job.files.changed) == [S + "Both.cs", S + "Ours.cs", S + "Shared.cs"], str(job.files.changed))
r = hands.undo(job, pr)
got = {n: (f.root / (S + n + ".cs")).read_text("utf-8") for n in ("Shared", "Ours", "Both", "Hers")}
check("taking back: her version of the script returns, not the older one", got["Shared"] == "class Shared { int hers; }\n", got["Shared"])
check("taking back: what she edited after us stays", r["ok"] and "ты тоже правила" in r["message"] and "int ours, hers" in got["Ours"] and "a, hers, b" in got["Both"] and "now" in got["Hers"] and "Cube" not in f.scene, str((r, got)))
for name in got:
    (f.root / (S + name + ".cs")).unlink()
(f.root / (S + "Long.cs")).write_text("class Long\n{\n" + "    int a; // строка\n" * 2000 + "}\n", "utf-8")
link.compile()
job, res, seen = work(f, pr, [f"а\n{R3}look\nfile {S}Long.cs\n{R3}", writes("Long", "class Long { }"), f"а\n{R3}done\nок\n{R3}"])
check("a script that is seen only in part cannot be rewritten", "виден не целиком" in seen[1][-1].text and "слишком длинный" in last(seen) and (f.root / (S + "Long.cs")).stat().st_size > 30_000, last(seen))
(f.root / (S + "Long.cs")).unlink()
link.compile()

# пакет ставится минуты, и за это время она могла поправить что угодно
part = hands.Files(f.root, "part")
(f.root / "Assets/Sky.mat").write_text("old\n", "utf-8")
was = part.list()
(f.root / "Assets/Sky.mat").write_text("her new\n", "utf-8")
(f.root / (S + "New.cs")).write_text("class New { }\n", "utf-8")
(f.root / "Assets/Settings.asset").write_text("made by the package\n", "utf-8")
(f.root / "Packages/manifest.json").write_text((f.root / "Packages/manifest.json").read_text("utf-8") + "\n", "utf-8")
check("files saved while a package is being added are hers", part.noted(was, part.list(), package=True) == ["Assets/Settings.asset"] and list(part.changed) == ["Packages/manifest.json"], str((part.made, part.changed)))
for name in ("Assets/Sky.mat", S + "New.cs", "Assets/Settings.asset"):
    (f.root / name).unlink()
link.compile()

old, hands.COPY_TIME = hands.COPY_TIME, -1
job, res, seen = work(f, pr, [add_late, f"а\n{R3}done\nок\n{R3}"])
check("no general copy: the file is kept just before it is rewritten", "обновлён" in last(seen) and job.files.before("Assets/Scripts/Old.cs") is None and "int a" in (f.root / "Assets/Scripts/Late.cs").read_text("utf-8"), last(seen))
r = hands.undo(job, pr)
check("and comes back", r["ok"] and (f.root / "Assets/Scripts/Late.cs").read_text("utf-8") == "class Late { }\n", str(r))
hands.COPY_TIME = old
(f.root / "Assets/Scripts/Late.cs").unlink()
link.compile()

# границы
for path, why in (("../evil.cs", "только внутри Assets"), ("Assets/../../evil.cs", "такое имя"), ("C:/x.cs", "только внутри Assets"), ("Assets/a:b.cs", "такое имя"), ("Assets/con.cs", "такое имя"),
                  ("Assets//x.cs", "такое имя"), ("Packages/manifest.json", "только внутри Assets")):
    check(f"outside of Assets: {path}", why in str(err(job.files.place, path, kind=unity.CommandError)))
out = WORK / "чужая папка"
out.mkdir()
(f.root / "Assets/Link").symlink_to(out, target_is_directory=True)
check("a link to another folder is not followed", "вне проекта" in str(err(job.files.place, "Assets/Link/x.cs", kind=unity.CommandError)) and not any("Link" in p for p in job.files.list()))
(f.root / "Assets/Link").unlink()
job, res, seen = work(f, pr, [
    f"а\n{R3}file Assets/Scenes/SampleScene.unity\nновая\n{R3}", f"а\n{R3}file Assets/Scripts/Wrong.cs\nclass Right : MonoBehaviour {{ }}\n{R3}",
    f"а\n{R3}file Assets/Scripts/Ed.cs\nusing UnityEditor;\nclass Ed {{ }}\n{R3}", f"а\n{R3}file Assets/Scripts/Net.cs\nclass Net {{ void A() {{ UnityWebRequest.Get(\"u\"); }} }}\n{R3}",
    f"а\n{R3}command scene save\n{R3}", f"а\n{R3}command editor quit\n{R3}", f"а\n{R3}command нет такой\n{R3}", f"а\n{R3}command gameobject find\n{{\"name\": \"Player\"}}\n{R3}",
    f"а\n{R3}command gameobject create\n{{\"name\": \"Box\", \"save\": true}}\n{R3}", f"а\n{R3}command gameobject create\n{{\"name\": \"Box\"}}\n{R3}",
    f"а\n{R3}package com.unity.cinemachine\n{R3}", f"а\n{R3}package com.evil.thing\n{R3}", f"а\n{R3}look\ncommands create\ngame\npackages\n{R3}", "просто слова",
    f"а\n{R3}done\nхватит\n{R3}"])
texts = [s[-1].text for s in seen][1:]
for got, want in zip(texts, ("текстом не пишем", "класс Right, значит, и файл Right.cs", "вне папки Editor", "нельзя. Интернет", "закрыта", "закрыта", "команды «нет такой» нет", '"/Player"', "параметр save не нужен",
                            "готово.", "о нём ни слова", "только пакеты самой Unity", "gameobject create: Create a GameObject", "ни одного шага")):
    check(f"answer to the model: {want[:40]}", want in got, got)
check("closed commands are not offered", "gameobject delete" not in texts[12] and "com.unity.inputsystem 1.20.0" in texts[12] and res == (True, "хватит"), texts[12])
check("nothing was saved or closed", not any(n in ("scene save", "editor quit") for n, _ in f.calls))
hands.undo(job, pr)
check("a command of the package is undone too", "Box" not in f.scene, str(f.scene))

# пакет из задачи
job, res, seen = work(f, pr, [f"Ставлю камеру.\n{R3}package com.unity.cinemachine\n{R3}", f"а\n{R3}done\nстоит\n{R3}"], task="Поставить пакет Cinemachine и сделать камеру")
check("a package named in the task is added", "пакет com.unity.cinemachine стоит" in last(seen) and "com.unity.cinemachine" in (f.root / "Packages/manifest.json").read_text("utf-8"), last(seen))
r = hands.undo(job, pr)
check("and removed on the way back", r["ok"] and "cinemachine" not in (f.root / "Packages/manifest.json").read_text("utf-8") and ("package resolve", {}) in f.calls, str(r))

# остановки
f.play = "playing"
job, res, seen = work(f, pr, [])
check("her game is running: nothing starts", isinstance(res, unity.UnityError) and res.kind == "playing" and not seen)
f.play = "stopped"


def press_play(turns):
    f.play = "playing"
    return f"а\n{R3}run x\n//@ make X\n{R3}"


job, res, seen = work(f, pr, [press_play])
check("she started the game meanwhile: we stop", isinstance(res, unity.UnityError) and res.kind == "playing" and "X" not in f.scene and f.play == "playing")
f.play = "stopped"
ev = threading.Event()


def stop_now(turns):
    ev.set()
    return f"а\n{R3}run x\n//@ make X\n{R3}"


job, res, seen = work(f, pr, [stop_now], stop=ev)
check("«Остановить» before a step", isinstance(res, unity.UnityError) and res.kind == "stopped" and "X" not in f.scene and f.tick is False)
ev = threading.Event()
f.on_play = lambda: threading.Timer(0.5, ev.set).start()
job, res, seen = work(f, pr, [f"а\n{R3}play 20\n{R3}"], stop=ev)
check("«Остановить» during the game stops the game too", isinstance(res, unity.UnityError) and res.kind == "stopped" and f.play == "stopped")
f.on_play = lambda: None
f.error_pause = True
job, res, seen = work(f, pr, [f"а\n{R3}play 1\n{R3}", f"а\n{R3}done\nну\n{R3}"])
check("Error Pause is explained", "Error Pause" in last(seen), last(seen))
f.error_pause = False
job, res, seen = work(f, pr, [("обрыв", True), f"а\n{R3}done\nну\n{R3}"])
check("a cut reply asks for less", "не поместился" in last(seen) and res == (True, "ну"))
job, res, seen = work(f, pr, ["ой", "ай", "эй"])
check("three empty replies in a row end the job", res[0] is False and "три раза" in res[1], str(res))
old, hands.ROUNDS = hands.ROUNDS, 3
job, res, seen = work(f, pr, [f"а\n{R3}look\nscene\n{R3}"] * 3)
check("the number of rounds is limited", res[0] is False and "3 ответов" in res[1] and "Осталось ответов: 1" in last(seen), str(res))
hands.ROUNDS = old
job, res, seen = work(f, pr, [f"а\n{R3}run Шаг\n//@ make Z\n//@ reload\n{R3}", f"а\n{R3}done\nну\n{R3}"])
check("Unity reloaded inside a step: said honestly", "отменить этот шаг уже нельзя" in last(seen), last(seen))
f.scene.remove("Z")

# Unity запускали заново
job, res, seen = work(f, pr, [f"а\n{R3}run Шаг\n//@ make Tower\n{R3}\n{R3}file Assets/Scripts/Tower.cs\nclass Tower {{ }}\n{R3}\n{R3}done\nну\n{R3}"])
f.stop()
f.restart()
f.start()
pr = unity.Project(f.root, 0, f.pid)
r = hands.undo(job, pr)
check("after a restart the scene cannot be undone: asks about the files", "Unity их больше не помнит" in r.get("confirm", "") and job.copies[0] in r["confirm"] and "только файлы?" in r["confirm"] and (f.root / "Assets/Scripts/Tower.cs").exists(), str(r))
r = hands.undo(job, pr, sure=True)
check("after a restart the files still go back", r["ok"] and "Правки в сцене отменить нельзя" in r["message"] and not (f.root / "Assets/Scripts/Tower.cs").exists(), str(r))

# Undo вернул не всё
job, res, seen = work(f, pr, [f"а\n{R3}run Шаг\n//@ make Tower\n{R3}\n{R3}done\nну\n{R3}"])
f.undo[-1] = (f.undo[-1][0], [*f.undo[-1][1], "Half"], f.undo[-1][2])
LOG.clear()
r = hands.undo(job, pr)
check("something is left in the scene: said, with the place of the copy", r["ok"] and "В сцене осталось: Half." in r["message"] and job.copies[0] in r["message"], str(r))
check("the log shows what differs", any("прибавилось 1" in x and "+m_Name: Half" in x for x in LOG), str(LOG))
(f.root / job.copies[0]).unlink()
check("no copy: nothing is promised", "копия" not in str(hands.undo(job, pr)).lower())
f.scene.remove("Half")


# другая сцена
def other(turns):
    f.open_scene("Assets/Scenes/Menu.unity", ["Canvas"])
    return f"а\n{R3}run Ещё\n//@ make Late\n{R3}"


job, res, seen = work(f, pr, [f"а\n{R3}run Шаг\n//@ make Tower\n{R3}", other])
check("another scene was opened in the middle: the job stops and touches nothing there", getattr(res, "kind", "") == "scene" and "открыли другую сцену" in str(res) and f.scene == ["Canvas"], str((res, f.scene)))
r = hands.undo(job, pr)
check("another scene: nothing to take back, said plainly", r["ok"] is False and "confirm" not in r and "Unity их больше не помнит" in r["message"] and f.scene == ["Canvas"], str(r))
job, res, seen = work(f, pr, [lambda turns: (f.open_scene("Assets/Scenes/SampleScene.unity", ["Main Camera", "Directional Light", "Player"]), f"а\n{R3}command gameobject create\n{{\"name\": \"Cube\"}}\n{R3}")[1]])
check("another scene before the first step: a command stops too", getattr(res, "kind", "") == "scene" and "Cube" not in f.scene and not job.scene, str((res, f.scene)))

# шаги, после которых в сцене ничего не осталось
job, res, seen = work(f, pr, [f"а\n{R3}run Шаг\n//@ make Half\n//@ throw\n{R3}", f"а\n{R3}run Шаг\n//@ cs\n{R3}", f"а\n{R3}done\nне вышло\n{R3}"])
check("only fallen steps: nothing to take back", job.scene is False and "Half" not in f.scene and not job.files.made, str(f.scene))

# память о деле
import core  # noqa: E402
turns = [core.Turn("user", "сделай"), core.Turn("assistant", "Вот кнопка", data={"unity": {"summary": "Пол есть", "files": ["Assets/A.cs"]}}), core.Turn("user", "а теперь?"),
         core.Turn("assistant", "Кнопка", data={"unity": {"summary": "Куб есть", "undone": "Отменено. Правки в сцене отменить нельзя."}})]
got = hands.with_deeds(turns)
check("the next question knows what was done", "помощник поработал в её Unity. Итог: Пол есть Файлы: Assets/A.cs." in got[1].text and turns[1].text == "Вот кнопка" and got[0] is turns[0], got[1].text)
check("and how it was taken back", got[3].text.endswith("Итог: Куб есть Потом она нажала «Вернуть как было». Итог: Отменено. Правки в сцене отменить нельзя.]"), got[3].text)
keeps = [p for p in (f.root / "Library/Repetitor").iterdir() if p.is_dir()]
check("old copies do not pile up", 1 <= len(keeps) <= hands.KEEP_JOBS + 1, str(len(keeps)))
check("nothing of ours is left in Assets", not [p for p in (f.root / "Assets").rglob("*") if "repetitor" in p.name.lower()])

# ------------------------------------------------------------------ инструкция
try:
    prompt = (SRC / "unity_hands_prompt.txt").read_text("utf-8")
except OSError:
    prompt = ""
check("the prompt names every step", all(f"```{k}" in prompt for k in hands._KINDS))
words = set(re.findall(r"\bR\.(\w+)\s*[(<]", prompt))
public = set(re.findall(r"public static [\w<>\[\]]+ (\w+)(?:<T>)?\(", unity.code_of("hands.cs")))
check("the prompt speaks only of helpers that exist", words and words <= public, str(words - public))
check("the prompt: no long dashes", "—" not in prompt and "–" not in prompt)

f.stop()
shutil.rmtree(WORK, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
