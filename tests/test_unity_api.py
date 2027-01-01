"""«Сделать в Unity» в самом репетиторе: кнопка, подключение пакета, ход работы в карточке, «Вернуть как было», состояние проекта
в обычных вопросах, строчка в настройках. Unity поддельная (unity_server.py), ответы модели готовые."""
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_unity_api_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK / "app", ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log", ".git", ".venv", "models", "tests", "history"))
sys.path.insert(0, str(WORK / "app"))
sys.path.insert(0, str(SRC / "tests"))
(WORK / "app/config.json").write_text(json.dumps({"program": "unity", "base_url": "https://x.ru/v1", "model": "m", "api_key": "k", "price_in": 100, "price_out": 400,
                                                  "voice_enabled": False, "history": True}), "utf-8")

import core  # noqa: E402
import tutor  # noqa: E402
import unity  # noqa: E402
from unity_server import FakeUnity  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def wait(cond, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


R3 = "```"
js, focused, asked, replies = [], [], [], []
api = tutor.Api()
api._js = lambda *a: js.append(a)
tutor.wincapture.focus_window = focused.append
open_now = []
unity.opened = lambda: list(open_now)
unity.gone = lambda pid: False  # процесса поддельной Unity в Windows нет


def fake_ask(cfg, system, turns, *a, usage=None, **kw):
    asked.append((cfg, system, list(turns)))
    if usage is not None:
        usage.update({"in": 2000, "out": 100, "cached": 0, "cache_write": 0})
    r = replies.pop(0)
    if isinstance(r, Exception):
        raise r
    return (r(turns) if callable(r) else r), False


core.ask = fake_ask
done = lambda key=None: [a for a in js if a[0] == "unityDone" and (key is None or a[1] == key)]


def question(text, answer):
    """Обычный вопрос и ответ модели. Возвращает html ответа."""
    replies.insert(0, answer)
    n = len([a for a in js if a[0] == "onDone"])
    r = api.send(text, [])
    assert r.get("ok"), r
    assert wait(lambda: len([a for a in js if a[0] == "onDone"]) > n), [a for a in js if a[0] == "onError"]
    wait(lambda: not api._busy)
    return [a for a in js if a[0] == "onDone"][-1][1]


card_of = lambda html: html.split('data-unity="', 1)[1].split('"', 1)[0]

# ------------------------------------------------------------------ Unity не открыта
html = question("Сделай мне пол и игрока", f"Сделаю сам.\n\n{R3}unity\nСделать пол\nи игрока с прыжком\n{R3}\n\nА потом покажу.")
key = card_of(html)
check("the answer gets a card with the task", ">Сделать пол и игрока с прыжком<" in html and "А потом покажу" in html and core.UNITY_TASKS[key][0] == "Сделать пол и игрока с прыжком")
check("no Unity open: an ordinary question still works", len(asked) == 1 and "Что сейчас в её Unity" not in asked[0][2][-1].text)
r = api.run_unity(key)
check("no Unity open: said on the button", r["ok"] is False and "Открой свой проект" in r["message"], str(r))
check("settings line: closed", api.unity_state()["state"] == "closed")

# ------------------------------------------------------------------ пакета ещё нет
f = FakeUnity(WORK / "Моя игра", package="")
open_now[:] = [unity.Project(f.root, 77, f.pid)]
s = api.unity_state()
check("settings line: no link yet", s["state"] == "connect" and "«Моя игра» (Unity 6.7)" in s["text"], str(s))
r = api.run_unity(key)
check("no package: asks first, changes nothing", r["ok"] is False and r["need"] == "package" and "Unity Pipeline" in r["message"] and unity.package_of(f.root) == "" and not api._unity_now, str(r))


def install():
    wait(lambda: unity.package_of(f.root) == "1.2.0" and 77 in focused)
    time.sleep(0.5)
    f.start()


threading.Thread(target=install, daemon=True).start()
MOVE = "using UnityEngine;\npublic class Move : MonoBehaviour { }\n"
replies[:] = [f"Пишу скрипт.\n{R3}file Assets/Scripts/Move.cs\n{MOVE}{R3}\n{R3}run Пол\n//@ make Floor\n//@ say Пол на месте\n{R3}",
              f"Проверяю.\n{R3}play 1\n{R3}", f"Готово.\n{R3}done\nПол есть.\n{R3}"]
asked.clear()
js.clear()
r = api.run_unity(key, True)
check("she agreed: it starts", r == {"ok": True} and api._unity_now == key)
check("busy: another job must wait", api.run_unity(key)["message"].startswith("Подожди"))
check("busy: the program cannot be changed", "error" in api.save_settings({"program": "1c"}))
check("the job comes to its end", wait(lambda: done(key)), str(js[-3:]))
end = done(key)[-1]
check("the card: result, files, picture, cost", end[2] is True and end[3] == "Пол есть." and end[4]["back"] and end[4]["save"] and end[4]["files"] == ["Assets/Scripts/Move.cs"]
      and end[4]["pic"].startswith("tmp/") and end[4]["cost"] == "0,72 ₽", str(end))
says = [(a[2], a[3]) for a in js if a[0] == "unitySay"]
check("the card: what goes on, in order", [t for _, t in says] == ["Добавляю в проект пакет Unity Pipeline.", "Жду, пока Unity его подключит. В первый раз это минута-две.",
                                                                 "Пишу скрипт.", "Проверяю.", "Готово."], str(says))
steps = [(a[2], a[3], a[4]["text"], a[4]["state"]) for a in js if a[0] == "unityStep"]
check("the card: every step begins and ends", (1, 1, "Файл Move.cs", "go") in steps and (1, 1, "Файл Move.cs", "ok") in steps and (1, 2, "Пол", "ok") in steps and not [s for s in steps if s[3] == "bad"], str(steps))
check("the code is there to look at", next(a[4]["code"] for a in js if a[0] == "unityStep").startswith("using UnityEngine;"))
cfg, system, turns = asked[0]
check("the helper has its own instructions and room for a whole script", system == (SRC / "unity_hands_prompt.txt").read_text("utf-8") and cfg["max_tokens"] == 8192)
check("the helper knows her words and the answer, without blocks", "Она спросила: «Сделай мне пол и игрока»" in turns[0].text and "Сделаю сам." in turns[0].text and f"{R3}unity" not in turns[0].text, turns[0].text)
check("settings line: linked", api.unity_state() == {"state": "ready", "text": "Проект «Моя игра» (Unity 6.7): связь есть."})
days = json.loads(tutor.USAGE_PATH.read_text("utf-8"))["days"]
check("the cost counter: not counted as answers", list(days.values())[0]["calls"] == 4 and list(days.values())[0]["answers"] == 1, str(days))
c = api.unity_card(key)
check("the card can be drawn again", c["running"] is False and c["ok"] and len(c["log"]) == 5 and c["log"][2]["steps"][1]["state"] == "ok" and c["end"]["back"])
json.dumps(c)
check("unknown card: nothing", api.unity_card("нет") == {})

# ------------------------------------------------------------------ следующий вопрос
asked.clear()
f.log("error", "NullReferenceException: нет цели", "at Assets/Scripts/Move.cs:3")
question("А почему он падает?", "Потому что пол тонкий.")
turns = asked[-1][2]
check("the next question knows what was done", "помощник поработал в её Unity. Итог: Пол есть." in turns[1].text and "Assets/Scripts/Move.cs" in turns[1].text)
check("and sees the project now", "[Что сейчас в её Unity." in turns[-1].text and "Сцена SampleScene:" in turns[-1].text and "ошибка: NullReferenceException: нет цели (Assets/Scripts/Move.cs:3)" in turns[-1].text
      and turns[-1].text.endswith("А почему он падает?"), turns[-1].text)
check("the chat itself keeps only her words", api._conv.all_turns()[2].text == "А почему он падает?" and "помощник" not in api._conv.all_turns()[1].text)
asked.clear()
check("seeing the project can be switched off", "error" not in api.save_settings({"unity_see": False}) and api._cfg["unity_see"] is False)
question("Ещё вопрос", "Ответ.")
check("switched off: nothing is added", "[Что сейчас" not in asked[-1][2][-1].text)
api.save_settings({"unity_see": True})
f.slow = "script eval"
t0 = time.monotonic()
question("И ещё", "Ответ.")
check("a slow Unity does not hold the answer", time.monotonic() - t0 < 6 and "[Что сейчас" not in asked[-1][2][-1].text)
f.slow = ""

# ------------------------------------------------------------------ разговор открыли заново
html = [m["html"] for m in api._chat_payload()["messages"] if m["role"] == "assistant"][0]
check("the chat drawn again: the same card with its result", card_of(html) == key and "✓ Пол есть." in html)

# ------------------------------------------------------------------ второе дело и возврат
js.clear()
html = question("Добавь врага", f"Добавлю.\n{R3}unity\nДобавить врага\n{R3}")
two = card_of(html)
replies[:] = [f"Ставлю.\n{R3}run Враг\n//@ make Enemy\n{R3}\n{R3}done\nВраг стоит.\n{R3}"]
api.run_unity(two)
wait(lambda: done(two) and not api._unity_now)
r = api.undo_unity(key)
check("the older job waits for the newer one", r["ok"] is False and "«Добавить врага»" in r["message"] and "Floor" in f.scene and "Enemy" in f.scene, str(r))
f.click()
r = api.undo_unity(two)
check("the newer job goes back", r["ok"] and r["message"] == "Всё снова как было." and "Enemy" not in f.scene and "Floor" in f.scene and r["more"] is False, str(r))
r = api.undo_unity(key)
check("then the older one, without questions", r["ok"] and "Floor" not in f.scene and not (f.root / "Assets/Scripts/Move.cs").exists(), str(r))
check("the model knows that it was taken back", "Потом она нажала «Вернуть как было». Итог: Всё снова как было." in tutor.unityhands.with_deeds(api._conv.all_turns())[1].text)
html = [m["html"] for m in api._chat_payload()["messages"] if m["role"] == "assistant"][0]
check("the card says so too", "вернули как было" in html and "✓" not in html.split("aires", 1)[1][:80])
check("nothing left to take back", "уже нельзя" in api.undo_unity(key)["message"])

# одна карточка дважды
js.clear()
for name in ("A", "B"):
    replies[:] = [f"Ставлю.\n{R3}run x\n//@ make {name}\n{R3}\n{R3}done\nок\n{R3}"]
    n = len(done(two))
    api.run_unity(two)
    wait(lambda: len(done(two)) > n and not api._unity_now)
r = api.undo_unity(two)
check("pressed twice: goes back step by step", r["ok"] and r["more"] is True and "B" not in f.scene and "A" in f.scene, str(r))
r = api.undo_unity(two)
check("pressed twice: and the first time too", r["ok"] and r["more"] is False and "A" not in f.scene, str(r))

# ------------------------------------------------------------------ неудачи
js.clear()
replies[:] = [core.ApiError("Ключ не подошёл.")]
api.run_unity(two)
wait(lambda: done(two) and not api._unity_now)
check("the model did not answer: said, nothing to take back", done(two)[-1][2] is False and "Ключ не подошёл" in done(two)[-1][3] and done(two)[-1][4]["back"] is False and not api._unity_jobs, str(done(two)[-1]))


def stop_it(turns):
    api.stop_unity()
    return f"а\n{R3}run x\n//@ make Late\n{R3}"


js.clear()
replies[:] = [f"Раз.\n{R3}run x\n//@ make Early\n{R3}", stop_it]
api.run_unity(two)
wait(lambda: done(two) and not api._unity_now)
end = done(two)[-1]
check("«Остановить»: what was done can be taken back", end[2] is False and end[3] == "Остановлено." and end[4]["back"] and "Early" in f.scene and "Late" not in f.scene, str(end))
f.dialog = "Сохранить?"
r = api.undo_unity(two)
check("a question is open in Unity: it can be tried again", r["ok"] is False and "«Сохранить?»" in r["message"] and len(api._unity_jobs) == 1, str(r))
f.dialog = ""
open_now[:] = []
check("Unity is closed: it can be tried again", "Открой в Unity проект" in api.undo_unity(two)["message"] and len(api._unity_jobs) == 1)
open_now[:] = [unity.Project(f.root, 77, f.pid)]
check("and then it works", api.undo_unity(two)["ok"] and "Early" not in f.scene)
check("an old task", "старого ответа" in api.run_unity("нет такой")["message"])
js.clear()
f.stop()
threading.Timer(0.8, f.start).start()
focused.clear()
replies[:] = [f"Раз.\n{R3}done\nну\n{R3}"]
api.run_unity(two)
check("the package is there, but Unity sleeps: its window is called", wait(lambda: done(two)) and done(two)[-1][3] == "ну" and focused == [77] and ("unitySay", two, 0, "Жду ответа от Unity.") in js, str(js[:2]))
wait(lambda: not api._unity_now)
old = (f.root / "ProjectSettings/ProjectVersion.txt").read_text("utf-8")
(f.root / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 2022.3.5f1\n", "utf-8")
check("an old Unity is explained", "начиная с Unity 6" in api.run_unity(two)["message"] and api.unity_state()["state"] == "old")
(f.root / "ProjectSettings/ProjectVersion.txt").write_text(old, "utf-8")

# ------------------------------------------------------------------ подключение из настроек
g = FakeUnity(WORK / "Вторая", package="")
open_now[:] = [unity.Project(g.root, 78, g.pid)]
js.clear()
threading.Thread(target=lambda: (wait(lambda: unity.package_of(g.root)), time.sleep(0.3), g.start()), daemon=True).start()
check("the button in the settings", api.unity_connect() == {"ok": True} and "error" in api.unity_connect())
check("connected", wait(lambda: any(a[0] == "unityState" and a[1]["state"] == "ready" for a in js)) and not api._unity_now, str(js))
g.stop()

# ------------------------------------------------------------------ «Показать мышкой»
import types  # noqa: E402
shows = []
win, worker, u32 = tutor.mouse.IS_WINDOWS, api._mouse_worker, getattr(tutor.wincapture, "user32", None)
tutor.mouse.IS_WINDOWS, tutor.wincapture.user32 = True, types.SimpleNamespace(IsWindow=lambda h: True)
api._mouse_worker = lambda *a: (shows.append(a), setattr(api, "_mouse_running", False))
open_now[:] = [unity.Project(f.root, 77, f.pid)]
html = core.render_reply(f"{R3}mouse\nДобавить Rigidbody\n{R3}", [], actions=api._actions())
k = html.split('data-mouse="', 1)[1][:10]
core.MOUSE_TASKS[k] = ("Добавить Rigidbody", 55, "окно «Урок, Chrome»")
check("the lesson was on the picture: the mouse still goes to Unity", api.run_mouse(k) == {"ok": True} and wait(lambda: shows) and shows[-1][1:4] == ("Добавить Rigidbody", 77, "окно Unity"), str(shows))
core.MOUSE_TASKS[k] = ("Добавить Rigidbody", 77, "окно «Моя игра, Unity»")
check("Unity was on the picture: exactly that window", api.run_mouse(k) == {"ok": True} and wait(lambda: len(shows) == 2) and shows[-1][2:4] == (77, "окно «Моя игра, Unity»"), str(shows))
open_now[:] = []
check("no Unity: the mouse does not start", "Открой свой проект" in api.run_mouse(k)["message"] and len(shows) == 2)
api._unity_now = "дело"
check("the mouse waits for the job in Unity", "Подожди" in api.run_mouse(k)["message"])
api._unity_now = ""
tutor.mouse.IS_WINDOWS, api._mouse_worker = win, worker
if u32:
    tutor.wincapture.user32 = u32

# ------------------------------------------------------------------ другие разделы
open_now[:] = [unity.Project(f.root, 77, f.pid)]
n = len(f.calls)
api.save_settings({"program": "illustrator"})
html = question("Сделай в Unity", f"Вот.\n{R3}unity\nСделать\n{R3}")
check("other sections: no card and no look at the project", "data-unity" not in html and len(f.calls) == n)
check("other sections: the button does nothing", api.run_unity(two)["ok"] is False)
prompt = (SRC / "prompt_unity.txt").read_text("utf-8")
check("the chat model knows both blocks", f"{R3}unity" in prompt and f"{R3}mouse" in prompt and "ничего не нажимаешь" not in prompt)

# ------------------------------------------------------------------ окно закрыли посреди работы
api.save_settings({"program": "unity"})
js.clear()
replies[:] = [f"Смотрю.\n{R3}play 20\n{R3}"]
check("starts again after the section was changed back", api.run_unity(two) == {"ok": True})
check("the game is running", wait(lambda: f.play == "playing"))
n = len(js)
api._on_closed()
check("the window is closed: the game is stopped first, nothing is written to the page", f.play == "stopped" and not api._unity_now and len(js) <= n + 1 and not done(two), str(js[n:]))
f.stop()
print(f"\nfails: {fails}")
shutil.rmtree(WORK, ignore_errors=True)
sys.stdout.flush()
import os  # noqa: E402
os._exit(1 if fails else 0)
