import json, os, shutil, subprocess, sys, threading, time, traceback
from pathlib import Path
SRC = Path(__file__).resolve().parents[2]
BASE = Path(os.environ["RUNNER_TEMP"]) / "Мои проекты"; BASE.mkdir(exist_ok=True)
APP = BASE / "app"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", "tests"))
(APP / "config.json").write_text(json.dumps({"program": "unity", "base_url": "https://x.ru/v1", "model": "m", "api_key": "k", "voice_enabled": False}), "utf-8")
sys.path[:0] = [str(APP), str(SRC / "tests")]
bad = 0
def check(n, c, e=""):
    global bad; bad += not c; print(("OK   " if c else "FAIL ") + n + (f"  [{e}]" if e != "" and not c else ""), flush=True)
def wait(c, s=60):
    t = time.monotonic() + s
    while time.monotonic() < t:
        if c(): return True
        time.sleep(.05)
    return False
root = BASE / "Моя игра (1)"
exe = Path(sys.executable).with_name("Unity.exe"); shutil.copy2(sys.executable, exe)
p = subprocess.Popen([str(exe), str(SRC / "tests/live_tr/editor.py"), "-projectpath", str(root), "-useHub", "-hubIPC", "-accessToken", "SECRETTOKEN123"])
log = lambda: (BASE / "editor.log").read_text("utf-8") if (BASE / "editor.log").exists() else ""
wait(lambda: "окна" in log()); time.sleep(1)
import core, tutor, unity, unityhands
t0 = time.perf_counter(); found = unity.opened(); dt = time.perf_counter() - t0
print("найдено:", [(str(x.path), x.pid, x.hwnd) for x in found], f"{dt * 1000:.0f} мс")
main, panel = map(int, log().split("окна ")[1].split()[:2])
check("проект найден по строке запуска", len(found) == 1 and found[0].path == root.resolve() and found[0].pid == p.pid, str(found))
check("окно главное, а не плавающая панель", found and found[0].hwnd == main and unity.find(main).hwnd == main, f"{main} {panel}")
check("версия", found and found[0].version == "6000.7.1f1")
js = []; api = tutor.Api(); api._js = lambda *a: js.append(a)
R3 = "```"
replies = []
def ask(cfg, system, turns, *a, usage=None, **k):
    r = replies.pop(0); return (r(turns) if callable(r) else r), False
core.ask = ask
done = lambda: [a for a in js if a[0] == "unityDone"]
conv = api._conv
conv.add(core.Turn("user", "Сделай пол")); conv.add(core.Turn("assistant", f"Сделаю.\n{R3}unity\nСделать пол\n{R3}"))
html = core.render_reply(conv.all_turns()[1].text, [], actions=api._actions()); key = html.split('data-unity="')[1][:10]
r = api.run_unity(key); check("пакета нет: спрашивает", r.get("need") == "package" and "Моя игра (1)" in r["message"], str(r))
print("настройки:", api.unity_state())
for i in range(3000):  # проект побольше: сколько длятся копия и списки файлов
    d = root / "Assets" / "Pack" / f"{i % 40}"; d.mkdir(parents=True, exist_ok=True); (d / f"m{i}.mat").write_text("%YAML 1.1\n" + "x: 1\n" * 200, "utf-8")
MOVE = "using UnityEngine;\npublic class Move : MonoBehaviour { } // скорость\n"
replies[:] = [f"Пишу.\n{R3}file Assets/Scripts/Move.cs\n{MOVE}{R3}\n{R3}run Пол\n//@ make Floor\n//@ file Assets/Мои материалы/Пол.mat\n{R3}", f"Проверяю.\n{R3}play 1\nkey Space 0.3\n{R3}", f"Всё.\n{R3}done\nПол есть.\n{R3}"]
before = {q.relative_to(root).as_posix() for q in (root / "Assets").rglob("*") if q.is_file()}
t0 = time.monotonic(); r = api.run_unity(key, True); check("согласна: начинает", r == {"ok": True}, str(r))
check("дело закончилось", wait(done, 90), str(js[-3:])); print(f"дело: {time.monotonic() - t0:.1f} с", done()[-1:] )
check("итог", done() and done()[-1][2] is True and done()[-1][3] == "Пол есть." and done()[-1][4]["files"] == ["Assets/Scripts/Move.cs", "Assets/Мои материалы/Пол.mat"], str(done()[-1:]))
print([a[3] for a in js if a[0] == "unitySay"])
check("окно Unity вышло вперёд, и пакет замечен", "пакет замечен" in log() and f"активно {main}" in log(), log())
check("скрипт записан с переводами строк Windows", (root / "Assets/Scripts/Move.cs").read_bytes() == MOVE.replace("\n", "\r\n").encode())
man = json.loads((root / "Packages/manifest.json").read_text("utf-8")); check("пакет в manifest", man["dependencies"]["com.unity.pipeline"] == "1.2.0")
wait(lambda: not api._unity_now)
g = api._unity_glance(); check("проект виден в вопросе", "Сцена SampleScene:" in g and "Floor" in g, g)
t0 = time.monotonic(); r = api.undo_unity(key); print(f"возврат: {time.monotonic() - t0:.1f} с", r)
after = {q.relative_to(root).as_posix() for q in (root / "Assets").rglob("*") if q.is_file()}
check("всё вернулось", r["ok"] and r["message"] == "Всё снова как было." and after == before, str((r, after ^ before)))
t0 = time.perf_counter(); n = len(unityhands.Files(root).list()); print(f"список {n} файлов: {(time.perf_counter() - t0) * 1000:.0f} мс")
# мышка
import aim
api._cfg["aims"] = aim.remember(None, api._cfg, aim.Aim(at=time.time()))
api._window = type("W", (), {"hide": lambda s: None, "show": lambda s: None, "evaluate_js": lambda s, c: None})(); api._own_hwnd = None
replies[:] = ['```actions\n{"say": "Жму Add Component", "do": [{"click": [300, 300]}, {"key": "f"}], "done": false}\n```', '```actions\n{"say": "Готово", "do": [], "done": true}\n```']
html = core.render_reply(f"{R3}mouse\nДобавить Rigidbody\n{R3}", [], actions=api._actions()); k = html.split('data-mouse="')[1][:10]
r = api.run_mouse(k); ok = wait(lambda: any(a[0] == "mouseDone" for a in js), 40)
check("мышка поработала в окне Unity", r == {"ok": True} and ok and "щелчок" in log() and "клавиша 70" in log(), str((r, [a for a in js if a[0].startswith("mouse")], log()[-400:])))
wait(lambda: not api._mouse_running, 10)
tl = (APP / "tutor.log").read_text("utf-8", "replace")
check("пропуска Unity Hub в журнале нет", "SECRETTOKEN123" not in tl and "accessToken" not in tl)
print("журнал:", *[x for x in tl.splitlines() if "unity" in x][-14:], sep="\n  ")
check("Unity открыта", unity.gone(p.pid) is False)
p.terminate()
time.sleep(1); check("закрыли: больше не видно", unity.opened() == [] and unity.gone(p.pid) is True)
for t in ("test_unity", "test_unity_api", "test_mouse", "test_core"):
    r = subprocess.run([sys.executable, str(SRC / f"tests/{t}.py")], capture_output=True, timeout=600)
    out = r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace"); fl = [x for x in out.splitlines() if x.startswith("FAIL")]
    check(f"{t} на Windows", r.returncode == 0 and not fl, "\n".join(fl[:12] or out.splitlines()[-12:]))
print("fails:", bad, flush=True)
os._exit(0)
