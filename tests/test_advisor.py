"""Советчик по файлам (этап 3): разбор JSON, самый осторожный вердикт, когда звать подстраховщика,
низкая уверенность, запрет модуля безопасности, повтор при кривом ответе, свои модели и цены
по ролям; досье (место, соседи, установленная программа, содержимое только по разрешению);
единственный экземпляр (пути из меню правой кнопки доходят до открытого окна пачкой)."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import advisor  # noqa: E402
import core  # noqa: E402
import dossier  # noqa: E402
import instance  # noqa: E402
import shellmenu  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


# ---------------------------------------------------------------- JSON
A = {"verdict": "delete_ok", "what_is_it": "Установщик Python", "why_here": "Скачан", "if_deleted": "Ничего",
     "action": "trash", "confidence": 0.9, "need_content": False}
check("plain JSON", advisor.extract_json(json.dumps(A))["verdict"] == "delete_ok")
check("JSON in ```json", advisor.extract_json("Вот:\n```json\n" + json.dumps(A) + "\n```")["confidence"] == 0.9)
check("JSON with words around and braces in strings",
      advisor.extract_json('Думаю так: {"verdict": "keep", "what_is_it": "a {b} c"} и всё')["what_is_it"] == "a {b} c")
check("not JSON", advisor.extract_json("не знаю") is None)
check("unknown verdict is rejected", advisor.clean_advice({"verdict": "yolo"}) is None)
c = advisor.clean_advice({"verdict": "quarantine", "confidence": "7", "what_is_it": "x" * 3000})
check("confidence clamped, text cut, action from verdict", c["confidence"] == 1.0 and len(c["what_is_it"]) == 1500
      and c["action"] == "quarantine")
g = advisor.clean_guard({"verdict": "keep", "agree": False, "issues": ["a", "", 5, "b"] + ["x"] * 10, "confidence": -1})
check("guard cleaned", g["issues"][:3] == ["a", "5", "b"] and len(g["issues"]) == 6 and g["confidence"] == 0.0)

# ---------------------------------------------------------------- итог
adv = advisor.clean_advice(A)
m = advisor.merge(adv, None, True)
check("alone and sure: delete is offered", m["verdict"] == "delete_ok" and m["can_trash"] and m["can_quarantine"]
      and m["title"] == "Смело удаляй")
gk = advisor.clean_guard({"agree": False, "verdict": "keep", "confidence": 0.8, "issues": ["внутри программы"]})
m = advisor.merge(adv, gk, True)
check("the more cautious verdict wins", m["verdict"] == "keep" and not m["can_trash"] and not m["can_quarantine"]
      and m["disagree"])
gn = advisor.clean_guard({"agree": True, "verdict": "never", "confidence": 0.9})
check("never beats everything", advisor.merge(advisor.clean_advice({"verdict": "keep", "confidence": .9}), gn, True)["verdict"]
      == "never")
low_a = advisor.clean_advice(A | {"confidence": 0.5})
low_g = advisor.clean_guard({"agree": True, "verdict": "delete_ok", "confidence": 0.4})
m = advisor.merge(low_a, low_g, True)
check("both unsure: no deletion, at most quarantine", m["verdict"] == "quarantine" and m["low_confidence"]
      and not m["can_trash"] and m["can_quarantine"])
check("one sure is enough", not advisor.merge(low_a, advisor.clean_guard({"agree": True, "verdict": "delete_ok",
                                                                            "confidence": .8}), True)["low_confidence"])
m = advisor.merge(adv, None, False)
check("safety forbids: never, whatever the models say", m["verdict"] == "never" and not m["can_trash"]
      and not m["can_quarantine"])

check("risky: guard for delete", advisor.need_guard("risky", adv, 0.7))
check("risky: guard for unsure keep", advisor.need_guard("risky", advisor.clean_advice({"verdict": "keep", "confidence": .5}), .7))
check("risky: no guard for sure keep", not advisor.need_guard("risky", advisor.clean_advice({"verdict": "keep",
                                                                                              "confidence": .9}), .7))
check("always / off", advisor.need_guard("always", advisor.clean_advice({"verdict": "never", "confidence": 1}), .7)
      and not advisor.need_guard("off", adv, .7))

# ---------------------------------------------------------------- роли
cfg = dict(core.DEFAULTS) | {"base_url": "https://a", "api_key": "K", "model": "main", "price_in": 1, "price_out": 2,
                             "guard_model": "other", "guard_api_key": "GK", "guard_price_in": 5, "stream": True}
rc = advisor.role_cfg(cfg, "guard")
check("guard: own model, key and prices, same address", rc["model"] == "other" and rc["api_key"] == "GK"
      and rc["base_url"] == "https://a" and rc["price_in"] == 5 and rc["price_out"] == 2 and rc["stream"] is True)
ra = advisor.role_cfg(cfg, "advisor")
check("advisor: everything shared when empty", ra["model"] == "main" and ra["api_key"] == "K" and ra["price_in"] == 1)

# ---------------------------------------------------------------- advise с поддельной моделью
calls = []
replies = []


def fake_ask(cfg_, system, turns, on_delta=None, should_stop=None, on_retry=None, pin=None, usage=None):
    calls.append((cfg_["model"], system, [t.text for t in turns], len(turns[0].images)))
    if usage is not None:
        usage.update({"in": 100, "out": 20})
    return replies.pop(0), False


core.ask = fake_ask
prompts = {"advisor": "ADV", "guard": "GRD"}
D = {"path": "C:\\Users\\D\\Downloads\\python.exe", "name": "python.exe", "place": "папка «Загрузки»", "size": 25_000_000,
     "neighbors": ["a.txt"], "safety": {"allowed": True, "kind": "ok", "reason": ""}, "check": {"secret": 1},
     "installed": {"name": "Python 3.12.10", "version": "3.12.10"}, "is_dir": False}
replies[:] = ["мусор", json.dumps(A), json.dumps({"agree": True, "verdict": "delete_ok", "confidence": 0.9, "issues": []})]
r = advisor.advise(cfg, prompts, D)
check("bad JSON: asked again once, then the guard", r["final"]["verdict"] == "delete_ok" and len(calls) == 3
      and calls[0][1] == "ADV" and calls[2][1] == "GRD" and calls[2][0] == "other"
      and "не разобрался" in calls[1][2][-1])
check("usage is split by role", len(r["usage"]["advisor"]) == 2 and len(r["usage"]["guard"]) == 1)
check("the dossier goes in, service fields do not", "Python 3.12.10" in calls[0][2][0] and "secret" not in calls[0][2][0])
check("the guard sees the advisor's opinion", "Мнение советчика" in calls[2][2][0])
calls.clear()
replies[:] = ["нет", "опять нет"]
r = advisor.advise(cfg, prompts, D)
check("two bad answers: an error, nothing to do", "error" in r and "final" not in r and len(calls) == 2)
calls.clear()
replies[:] = [json.dumps(A), "не JSON", "и снова"]
r = advisor.advise(cfg, prompts, D)
check("the guard failed: counted as «keep», no deletion", r["final"]["verdict"] == "keep" and not r["final"]["can_trash"])
calls.clear()
replies[:] = [json.dumps(A)]
r = advisor.advise(cfg | {"guard_mode": "off"}, prompts, D, "Содержимое файла.\n<<<\nhello\n>>>")
check("guard off; what is inside goes after the dossier", len(calls) == 1 and r["guard"] is None
      and calls[0][2][0].index("Python 3.12.10") < calls[0][2][0].index("hello"))
F = advisor.clean_advice(A | {"inside": ["Рендер: кадры", "", 5], "save_first": "не список"})
check("a folder: what is inside and what to save are lists of short lines", F["inside"] == ["Рендер: кадры", "5"] and F["save_first"] == [])

# модель без зрения: лист с картинками не прошёл, спрашиваем ещё раз без него и говорим об этом
pic = core.make_image_rec(core.Image.new("RGB", (40, 30), "red"), "лист")
blind = []


def blind_ask(cfg_, system, turns, on_delta=None, should_stop=None, on_retry=None, pin=None, usage=None):
    blind.append((system, len(turns[0].images), cfg_["max_tokens"]))
    if turns[0].images:
        raise core.ApiError("Ошибка 404. Не найдено: проверь адрес API и название модели. No endpoints found that support image input")
    return replies.pop(0), False


core.ask = blind_ask
replies[:] = [json.dumps(A), json.dumps({"agree": True, "verdict": "delete_ok", "confidence": 0.9, "issues": []})]
r = advisor.advise(cfg, prompts, D | {"is_dir": True}, "обзор", [pic])
check("a model without eyes: asked again without the pictures, both roles", [b[:2] for b in blind] == [("ADV", 1), ("ADV", 0), ("GRD", 1), ("GRD", 0)]
      and r["final"]["verdict"] == "delete_ok" and len(r["notes"]) == 2 and "не принимает картинки" in r["notes"][0], str((blind, r)))
check("with a look inside there is more room for the answer: thinking counts too", {b[2] for b in blind} == {4096}, blind)
blind.clear()
try:
    core.ask = lambda *a, **k: (_ for _ in ()).throw(core.ApiError("Ошибка 500. упало"))
    advisor.advise(cfg, prompts, D, "", [pic])
    check("another error is not blamed on the pictures", False)
except core.ApiError as e:
    check("another error is not blamed on the pictures", "Ошибка 500" in str(e))
core.ask = fake_ask

# ---------------------------------------------------------------- чей ключ не подошёл
AUTH = "Ошибка 401. Ключ не подошёл. Проверь его в настройках. 无效的令牌"
calls.clear()


def auth_ask(cfg_, system, turns, on_delta=None, should_stop=None, on_retry=None, pin=None, usage=None):
    calls.append((cfg_["model"], cfg_["api_key"], cfg_.get("stream")))
    if on_delta:
        on_delta("{")
    if cfg_["api_key"] in BAD_KEYS:
        raise core.ApiError(AUTH)
    if usage is not None:
        usage.update({"in": 1, "out": 1})
    return replies.pop(0), False


core.ask = auth_ask
BAD_KEYS = {"GK"}
replies[:] = [json.dumps(A), json.dumps({"agree": True, "verdict": "delete_ok", "confidence": 0.9, "issues": []})]
r = advisor.advise(cfg | {"guard_mode": "always"}, prompts, D)
check("guard's own key rejected: the main key and model answer instead, and it is said",
      [c[:2] for c in calls] == [("main", "K"), ("other", "GK"), ("main", "K")] and r["final"]["verdict"] == "delete_ok"
      and r["notes"] and "Подстраховщик: свои настройки не подошли" in r["notes"][0] and "Ошибка 401" in r["notes"][0]
      and "«Подстраховщик: адрес и ключ»" in r["notes"][0], str(calls))
check("answers come as a stream, like in the chat", all(c[2] is True for c in calls))
calls.clear()
BAD_KEYS = {"GK", "K"}
replies[:] = []
try:
    advisor.advise(cfg, prompts, D)
    check("advisor's key rejected: an error", False)
except core.ApiError as e:
    check("advisor's key rejected: the error says whose it is", str(e).startswith("Советчик (модель main): Ошибка 401")
          and len(calls) == 1, str(e))
calls.clear()
BAD_KEYS = {"GK", "K2"}
replies[:] = [json.dumps(A)]
r = advisor.advise(cfg | {"api_key": "K2", "advisor_api_key": "K", "guard_mode": "always"}, prompts, D)
check("guard and the main key both rejected: no crash, guard counted as «keep», the reason shown",
      r["final"]["verdict"] == "keep" and not r["final"]["can_trash"] and r["guard"]["issues"]
      and r["guard"]["issues"][0].startswith("Подстраховщик (модель other): Ошибка 401")
      and "свой ключ" in r["guard"]["issues"][0], str(r.get("guard")))
e = advisor.role_error(cfg | {"guard_api_key": "", "guard_model": "gemini-x"}, "guard", core.ApiError(AUTH))
check("own model with the shared key: the hint says to give it its own key", "своя модель или адрес, а ключ общий" in str(e)
      and "gemini-x" in str(e))
e = advisor.role_error(cfg | {"advisor_api_key": "sk-1234567890abcd"}, "advisor", core.ApiError(AUTH))
check("own key: the hint names its last characters only", "свой ключ на …abcd" in str(e) and "1234567890" not in str(e))
check("other errors are not about the key", "ключ" not in str(advisor.role_error(cfg, "advisor", core.ApiError("Ошибка 500. упало"))))
check("fatal errors are the ones that repeat", advisor.is_fatal_error(core.ApiError(AUTH))
      and advisor.is_fatal_error(core.ApiError("Не получилось подключиться к x. Проверь адрес API и интернет."))
      and not advisor.is_fatal_error(core.ApiError("Сервер слишком долго не отвечает. Попробуй ещё раз.")))
core.ask = fake_ask

# ---------------------------------------------------------------- перепроверка обычных ответов
ok = advisor.clean_answer_check({"verdict": "ok", "issues": ["лишнее"], "fix": "x", "confidence": 2})
check("answer check: ok drops issues and fix, confidence clamped", ok == {"verdict": "ok", "issues": [], "fix": "", "checked": "", "confidence": 1.0})
ok2 = advisor.clean_answer_check({"verdict": "ok", "checked": "  Проверила путь Окно → Обводка и шаги.  "})
check("answer check: «what was checked» kept even when all is right", ok2["checked"] == "Проверила путь Окно → Обводка и шаги.")
long = advisor.clean_answer_check({"verdict": "issues", "issues": ["и" * 1400], "fix": "1. шаг\n" * 800, "checked": "п" * 5000})
check("answer check: long detailed answers fit (with a sane cap)", len(long["issues"][0]) == 1400 and len(long["fix"]) == 4000
      and len(long["checked"]) == 3000)
base = "Ты подстраховщик.\nОтветь JSON."
check("answer check detail: short is the old brief mode", advisor.answer_guard_prompt(base, "short").startswith(base)
      and "коротко" in advisor.answer_guard_prompt(base, "short") and "оставь пустым" in advisor.answer_guard_prompt(base, "short"))
check("answer check detail: medium explains and says what was checked", "средне" in advisor.answer_guard_prompt(base, "medium")
      and "2–3 предложения" in advisor.answer_guard_prompt(base, "medium"))
check("answer check detail: full goes step by step with numbered steps", "развёрнуто" in advisor.answer_guard_prompt(base, "full")
      and "с номером" in advisor.answer_guard_prompt(base, "full"))
check("answer check detail: unknown means short", advisor.answer_detail("huge") == "short"
      and advisor.answer_guard_prompt(base, None) == advisor.answer_guard_prompt(base, "short"))
check("answer check detail: room for longer answers", advisor.ANSWER_DETAIL_TOKENS["short"] < advisor.ANSWER_DETAIL_TOKENS["medium"]
      < advisor.ANSWER_DETAIL_TOKENS["full"])
for d in advisor.ANSWER_DETAILS:
    check(f"answer check detail {d}: no long dashes", "—" not in advisor.ANSWER_DETAIL_TEXT[d])
w = advisor.clean_answer_check({"verdict": "wrong", "issues": ["Нет такого пункта «Объект → Обводка»", ""], "fix": "Окно → Обводка"})
check("answer check: wrong keeps what is wrong and how it should be", w["verdict"] == "wrong" and w["issues"] == ["Нет такого пункта «Объект → Обводка»"]
      and w["fix"] == "Окно → Обводка")
check("answer check: «issues» with nothing named counts as ok", advisor.clean_answer_check({"verdict": "issues", "issues": []})["verdict"] == "ok")
check("answer check: unknown verdict refused", advisor.clean_answer_check({"verdict": "maybe"}) is None)
txt = advisor.check_text("Adobe Illustrator", "Как сделать обводку?",
                         "```speak\nСейчас покажу\n```\nОкно → Обводка.\n```overlay 1\n<circle/>\n```\n```svg\n<svg/>\n```")
check("answer for the check: no spoken part, marks and diagrams named in words", "Сейчас покажу" not in txt
      and "<circle" not in txt and "<svg" not in txt and "пометка" in txt and "схема" in txt and "Окно → Обводка." in txt
      and "Adobe Illustrator" in txt and "Как сделать обводку?" in txt)
check("answer check modes", advisor.ANSWER_CHECK_MODES == ("button", "always", "off"))

# ---------------------------------------------------------------- досье
T = Path(tempfile.gettempdir()) / "rep_adv_test"
shutil.rmtree(T, ignore_errors=True)
(T / "Downloads").mkdir(parents=True)
(T / "Prog" / "App").mkdir(parents=True)
for n in ["b.txt", "A.txt", "python-3.12.10-amd64.exe"] + [f"n{i:02}.bin" for i in range(30)]:
    (T / "Downloads" / n).write_bytes(b"x")
(T / "Downloads" / "notes.txt").write_text("Привет, это заметка", "cp1251")
env = {"USERPROFILE": str(T), "LOCALAPPDATA": str(T / "AppData" / "Local"), "ProgramFiles": str(T / "Prog"),
       "TEMP": str(T / "AppData" / "Local" / "Temp")}
check("place: Downloads", dossier.place_of(str(T / "Downloads" / "x.exe"), env) == "папка «Загрузки»")
check("place: Program Files", "Program Files" in dossier.place_of(str(T / "Prog" / "App" / "a.dll"), env))
check("place: Temp beats AppData", "Temp" in dossier.place_of(str(T / "AppData" / "Local" / "Temp" / "z"), env))
nb = dossier.neighbors(str(T / "Downloads" / "python-3.12.10-amd64.exe"))
check("neighbours: 20, sorted, without itself", len(nb) == 20 and nb[0] == "A.txt"
      and "python-3.12.10-amd64.exe" not in nb)
progs = [{"key": "{ABC}", "name": "Python 3.12.10 (64-bit)", "version": "3.12.10", "location": str(T / "Prog" / "App")},
         {"key": "Krita", "name": "Krita", "version": "5", "location": ""}]
check("installed: by the name of the installer", dossier.match_installed("python-3.12.10-amd64.exe", {}, "", progs)["name"]
      .startswith("Python"))
check("installed: by MSI ProductCode", dossier.match_installed("x.msi", {}, "{abc}", progs)["key"] == "{ABC}")
check("installed: by the product name", dossier.match_installed("setup.exe", {"product": "Krita"}, "", progs)["name"] == "Krita")
check("not installed", dossier.match_installed("blender-4.2-windows-x64.msi", {}, "", progs) is None)
check("inside an installed program", dossier.inside_program(str(T / "Prog" / "App" / "a.dll"), progs)["name"]
      .startswith("Python") and dossier.inside_program(str(T / "Prog" / "Apple" / "a"), progs) is None)
p = str(T / "Downloads" / "python-3.12.10-amd64.exe")
ds = dossier.build([p], lambda x: {"ok": True, "kind": "ok", "size": 1, "files": 1, "locked": []}, sigs={}, programs=progs)
fm = dossier.for_model(ds[0])
check("dossier: installed, neighbours, dates; no service fields", fm["installed"]["version"] == "3.12.10"
      and len(fm["neighbors"]) == 20 and "check" not in fm and fm["modified"] != "неизвестно")
big = T / "repetitor-1.0.8"
(big / "a" / "b").mkdir(parents=True)
for rel, n in (("x.bin", 100), ("a/y.bin", 200), ("a/b/z.bin", 300)):
    (big / rel).write_bytes(b"x" * n)
check("measure: size and files of a folder", dossier.measure(str(big), time.monotonic() + 5) == (600, 3, True))
check("measure: a file and a missing path", dossier.measure(str(big / "x.bin"), time.monotonic() + 5) == (100, 1, True)
      and dossier.measure(str(big / "нет"), time.monotonic() + 5) == (0, 0, False))
check("measure: out of time means «at least»", dossier.measure(str(big), time.monotonic() - 1)[2] is False)
deny = lambda x: {"ok": False, "kind": "root", "reason": "корень", "size": 0, "files": 0, "is_dir": True, "exists": True}
ds = dossier.build([str(big)], deny, sigs={}, programs=[])
check("forbidden place: the dossier counts it itself", ds[0]["size"] == 600 and ds[0]["files"] == 3
      and not ds[0].get("size_partial") and dossier.for_model(ds[0])["size"] == 600)
old = dossier.MEASURE_TOTAL_SECONDS
dossier.MEASURE_TOTAL_SECONDS = -1
ds = dossier.build([str(big)], deny, sigs={}, programs=[])
dossier.MEASURE_TOTAL_SECONDS = old
check("forbidden place, no time: marked as partial for the model", ds[0].get("size_partial") is True
      and dossier.for_model(ds[0])["size_partial"] is True)
allowed = lambda x: {"ok": True, "kind": "ok", "size": 42, "files": 1, "is_dir": False, "exists": True}
check("allowed place: the size of the check is kept", dossier.build([str(big / "x.bin")], allowed, sigs={}, programs=[])[0]["size"] == 42)

# ---------------------------------------------------------------- единственный экземпляр
got = []
L1, L2 = instance.Lock(T / "instance.lock"), instance.Lock(T / "instance.lock")
check("the first takes the lock, the second does not", L1.acquire() and not L2.acquire())
srv = instance.Server(T, got.append)
check("a second launch hands over paths, one batch", instance.hand_over(T, {"ask": ["C:\\a.exe"]}, 2)
      and instance.hand_over(T, {"ask": ["C:\\b.exe", "C:\\a.exe"]}, 2))
time.sleep(instance.BATCH_SECONDS + 0.6)
check("…arrives once, without repeats", len(got) == 1 and sorted(got[0]["ask"]) == ["C:\\a.exe", "C:\\b.exe"], str(got))
instance.hand_over(T, {"show": True}, 2)
time.sleep(0.3)
check("a plain second launch shows the window", got[-1] == {"show": True})
info = json.loads((T / "instance.json").read_text())
bad = json.dumps({"ask": ["C:\\evil"]})
import socket  # noqa: E402
with socket.create_connection(("127.0.0.1", info["port"])) as s:
    s.sendall(bad.encode())
time.sleep(instance.BATCH_SECONDS + 0.4)
check("without the key nothing is accepted", all("C:\\evil" not in str(x) for x in got))
srv.close()
check("closed: info file removed, hand-over fails fast", not (T / "instance.json").exists()
      and not instance.hand_over(T, {"show": True}, 0.5))
check("menu command on Windows passes --ask", "--ask" in shellmenu.command(T) and '"%1"' in shellmenu.command(T))

shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
