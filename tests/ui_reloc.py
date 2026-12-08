"""Окно переноса со ссылкой: кнопка у программ и кэшей, проверка и подтверждение (откуда, куда, размер,
место), ход копирования и сверки с остановкой, «Работает» / «Не работает», удаление старой копии только
после второго подтверждения, список «Перенесено со ссылкой» с «Вернуть на SSD», заметки после сбоя.
Этап 5в: Program Files с окном прав администратора, «Починить», «Снова на SSD», HDD не подключён."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_reloc"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
G = 1024 ** 3
CAP = "C:\\Users\\Диана\\AppData\\Local\\CapCut"
HF = "C:\\Users\\Диана\\.cache\\huggingface"
KRITA = "C:\\Program Files\\Krita (x64)"


def row(i, name, loc, reloc_ok, kind="program"):
    return {"id": str(i), "name": name, "publisher": "Bytedance", "kind": kind, "location": loc, "drive": "C:", "media": "SSD",
            "size": 3 * G, "last_used": 0, "last_text": "неизвестно", "services": [], "drivers": [], "anticheat": False,
            "verdict": "move_hdd", "method": "reinstall", "risk": "low", "reason": "Редко", "notes": [], "guard": None,
            "advisor_verdict": "move_hdd", "freed": 3 * G, "pin_key": kind + ":" + name.lower(), "reloc_ok": reloc_ok,
            "reloc_why": "" if reloc_ok else "Перенос со ссылкой пока только для папок в профиле пользователя."}


LAST = {"disks": [{"letter": "C:", "kind": "SSD", "auto": "SSD", "manual": False, "free": 40 * G, "total": 1000 * G},
                  {"letter": "D:", "kind": "HDD", "auto": "HDD", "manual": False, "free": 1500 * G, "total": 2000 * G}],
        "target": "D:\\Программы", "errors": [], "spent": {}, "time": 0, "stopped": False, "sent": [], "freed": 6 * G,
        "rows": [row(0, "CapCut", CAP, True), row(1, "Blender", "C:\\Program Files\\Blender", False),
                 row(2, "Krita", KRITA, True) | {"reloc_admin": True}],
        "extras": {"folders": [], "caches": [{"key": "huggingface", "title": "Модели и наборы Hugging Face", "path": HF, "drive": "C:",
                                              "size": 25 * G, "partial": False, "tip": "HF_HOME", "by_var": False, "reloc_ok": True}],
                   "hiberfil": 0, "system_drive": "C:"}}
REC = {"id": "r1", "title": "CapCut", "kind": "program", "src": CAP, "dst": "D:\\Программы\\CapCut", "size": 3 * G, "files": 1200,
       "state": "linked", "created": 1, "updated": 1, "error": "", "freed": 0}

INIT = """window.CALLS = []; window.__recs = []; window.__notes = ['Перенос «X» прервался, ничего не изменилось.'];
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: false, cleanup: true, program: 'illustrator', rate_work: true};
window.__last = %(last)s; window.__rec = %(rec)s;
window.pywebview = {api: {
  ready: async () => window.__info,
  mover_state: async () => ({running: false, last: window.__last}),
  mover_disks: async () => ({disks: window.__last.disks}),
  reloc_state: async () => { const n = window.__notes; window.__notes = []; return {records: window.__recs, notes: n, busy: false}; },
  reloc_plan: async (src, title, kind) => { CALLS.push(['plan', src, title, kind]);
    return {ok: true, src, dst: kind === 'cache' ? 'D:\\\\Кэши\\\\huggingface' : 'D:\\\\Программы\\\\CapCut', size: 3 * 1024 ** 3,
            files: 1200, free: 1500 * 1024 ** 3, title, kind, admin: /Program Files/.test(src),
            stale: /Program Files/.test(src) ? ['D:\\\\Программы\\\\Krita'] : []}; },
  reloc_fix: async id => { CALLS.push(['fix', id]); return {ok: true}; },
  clean_check: async paths => { CALLS.push(['clean_check', paths]);
    return {token: 't', items: [{id: 'x', ok: true, name: 'Krita', is_dir: true, folder: 'D:\\\\Программы', size: 3 * 1024 ** 3,
            files: 10, can_trash: false, can_quarantine: true, warnings: [], locked: []}]}; },
  reloc_start: async (src, dst, title, kind) => { CALLS.push(['start', src, dst]); return {ok: true, id: 'r1'}; },
  reloc_stop: async () => { CALLS.push(['stop']); return {ok: true}; },
  reloc_confirm: async id => { CALLS.push(['confirm', id]); return {ok: true}; },
  reloc_rollback: async id => { CALLS.push(['rollback', id]); if (window.__slow) await new Promise(res => setTimeout(res, 1000)); return {ok: true}; },
  reloc_return: async id => { CALLS.push(['return', id]); return {ok: true}; },
  reloc_forget: async id => { CALLS.push(['forget', id]); return {ok: true}; },
  clean_reveal: async p => ({ok: true}),
  mover_open: async () => ({ok: true}),
}};""" % {"last": json.dumps(LAST, ensure_ascii=False), "rec": json.dumps(REC, ensure_ascii=False)}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 620, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")

    pg.evaluate("openMover()")
    pg.wait_for_timeout(300)
    r["after a crash: told when the panel opens, the analysis doesn't hide it"] = (pg.is_visible("#rlNote")
                                                                                 and "прервался" in pg.inner_text("#rlNote"))
    r["the panel no longer says it never moves anything"] = ("ничего не переносит" not in pg.inner_text("#mover .sub")
                                                            and "только по кнопке и после твоего подтверждения" in pg.inner_text("#mover .sub"))
    pg.click("#mvList .mvrow:nth-child(1) .mvhead")
    pg.click("#mvList .mvrow:nth-child(2) .mvhead")
    r["the button only where moving by link is allowed"] = (
        pg.is_visible("#mvList .mvrow:nth-child(1) .btn:has-text('Перенести со ссылкой')")
        and not pg.is_visible("#mvList .mvrow:nth-child(2) .btn:has-text('Перенести со ссылкой')"))
    r["where it can't, it says why"] = "Сам Репетитор её не перенесёт: перенос со ссылкой пока только" in pg.inner_text("#mvList .mvrow:nth-child(2)")
    r["next to the reinstall steps: the easier way"] = "Или проще: Репетитор сам перенесёт папку" in pg.inner_text("#mvList .mvrow:nth-child(1)")
    pg.click("#mvList .mvrow:nth-child(1) .btn:has-text('Перенести со ссылкой')")
    pg.wait_for_timeout(200)
    body = pg.inner_text("#rl")
    r["confirmation: from, to, size, free space, what happens, warnings"] = (
        ["plan", CAP, "CapCut", "program"] in calls() and "Откуда: " + CAP in body and "D:\\Программы\\CapCut" in body
        and "3,0 ГБ" in body and "1200" in body and "Закрой программу" in body and "медленнее" in body
        and "только тогда старая копия на SSD удалится" in body), body
    pg.screenshot(path=str(OUT / "ui_reloc_ask.png"))
    pg.click("#rlBtns .btn:has-text('Перенести')")
    pg.wait_for_timeout(150)
    r["start goes to Python with the planned folders"] = ["start", CAP, "D:\\Программы\\CapCut"] in calls()
    pg.evaluate("app.relocProgress('r1', {step: 'copy', done: 1024 ** 3, total: 3 * 1024 ** 3, files: 400})")
    r["progress: copied of total, files, a bar, a stop button"] = (
        "Копирую: 1,0 ГБ из 3,0 ГБ (400 файлов)" in pg.inner_text("#rl")
        and pg.evaluate("document.querySelector('#rlBody .rlbar i').style.width") == "33%" and pg.is_visible("#rlBtns .btn:has-text('Остановить')"))
    pg.click("#rlBtns .btn:has-text('Остановить')")
    r["stop goes to Python"] = ["stop"] in calls()
    pg.evaluate("app.relocProgress('r1', {step: 'verify', done: 2 * 1024 ** 3, total: 3 * 1024 ** 3, files: 800})")
    r["checking shown"] = "Сверяю копию" in pg.inner_text("#rl")
    pg.evaluate("app.relocProgress('r1', {step: 'link', done: 0, total: 0, files: 0})")
    r["linking: no stop any more"] = "Делаю ссылку" in pg.inner_text("#rl") and not pg.is_visible("#rlBtns .btn:has-text('Остановить')")
    pg.evaluate("window.__recs = [window.__rec]; app.relocDone('r1', window.__rec)")
    pg.wait_for_timeout(200)
    body = pg.inner_text("#rl")
    r["moved: check the program, the old copy still there"] = ("уже на HDD" in body and "Запусти программу" in body
                                                              and "Работает" in body and "Не работает, верни как было" in body)
    r["the moved list appears and opens by itself: it waits for her check"] = (
        pg.is_visible("#mvMoved") and pg.evaluate("document.querySelector('#mvMoved').open")
        and "CapCut" in pg.inner_text("#mvMovedList") and "Ждёт проверки" in pg.inner_text("#mvMovedList"))
    r["the program row is redrawn at once and stays open"] = (pg.is_visible("#mvList .mvrow:nth-child(1) .mvmore")
                                                            and "Уже перенесена со ссылкой" in pg.inner_text("#mvList .mvrow:nth-child(1)"))
    pg.click("#rlBtns .btn:has-text('Работает')")
    body = pg.inner_text("#rl")
    r["«works»: a second confirmation before deleting the old copy"] = ("Удалить старую копию с SSD насовсем?" in body
                                                                         and "Освободится 3,0 ГБ" in body and "Вернуть на SSD" in body
                                                                         and not any(c[0] == "confirm" for c in calls()))
    pg.click("#rlBtns .btn:has-text('Удалить старую копию')")
    pg.wait_for_timeout(150)
    r["deleting only after that"] = ["confirm", "r1"] in calls() and "Удаляю старую копию" in pg.inner_text("#rl")
    pg.evaluate("window.__rec.state = 'done'; window.__rec.freed = 3 * 1024 ** 3; app.relocDone('r1', window.__rec)")
    pg.wait_for_timeout(200)
    r["done: space freed, how to bring it back"] = "Освобождено 3,0 ГБ" in pg.inner_text("#rl") and "Вернуть на SSD" in pg.inner_text("#rl")
    pg.click("#rlBtns .btn:has-text('Закрыть')")
    if not pg.evaluate("document.querySelector('#mvMoved').open"):
        pg.click("#mvMoved summary")
    r["moved list: counted and freed"] = "Перенесено со ссылкой: 1, освобождено 3,0 ГБ" in pg.inner_text("#mvMoved")
    pg.locator("#mvMoved").screenshot(path=str(OUT / "ui_reloc_moved.png"))
    pg.click("#mvMovedList .btn:has-text('Вернуть на SSD')")
    r["bring back: asked first"] = "Вернуть «CapCut» на SSD?" in pg.inner_text("#rl") and not any(c[0] == "return" for c in calls())
    pg.click("#rlBtns .btn:has-text('Вернуть')")
    pg.wait_for_timeout(150)
    r["bring back: started"] = ["return", "r1"] in calls()
    pg.evaluate("app.relocDone('r1', Object.assign({}, window.__rec, {state: 'done', error: 'Остановлено. Программа осталась на HDD.'}))")
    pg.wait_for_timeout(150)
    r["bring back stopped: says so, not «готово»"] = (pg.inner_text("#rlTitle") == "Остановлено"
                                                      and "осталась на HDD" in pg.inner_text("#rl") and "Освобождено" not in pg.inner_text("#rl"))
    pg.keyboard.press("Escape")
    r["a moved program says so instead of the button"] = ("Уже перенесена со ссылкой" in pg.inner_text("#mvList .mvrow:nth-child(1)")
                                                          and not pg.is_visible("#mvList .mvrow:nth-child(1) .btn:has-text('Перенести со ссылкой')"))
    pg.evaluate("window.__recs = [Object.assign({}, window.__rec, {state: 'copying'})]; rlRefresh()")
    pg.wait_for_timeout(150)
    pg.click("#mvMovedList .btn:has-text('Показать ход')")
    r["dialog closed during a move: «show progress» brings it back"] = ("Переношу «CapCut»" in pg.inner_text("#rl")
                                                                         and pg.is_visible("#rlBtns .btn:has-text('Остановить')"))
    pg.evaluate("app.relocProgress('r1', {step: 'copy', done: 2 * 1024 ** 3, total: 3 * 1024 ** 3, files: 900})")
    r["and the progress keeps coming there"] = "Копирую: 2,0 ГБ из 3,0 ГБ" in pg.inner_text("#rl")
    pg.keyboard.press("Escape")
    pg.evaluate("window.__recs = [window.__rec]; rlRefresh()")
    pg.wait_for_timeout(150)
    pg.click("#mvTabs .ctab:has-text('Кэши и модели')")
    pg.click("#mvList .mvrow:nth-child(1) .mvhead")
    pg.click("#mvList .mvrow:nth-child(1) .btn:has-text('Перенести со ссылкой')")
    pg.wait_for_timeout(200)
    r["caches move by link too, into «Кэши»"] = (["plan", HF, "Модели и наборы Hugging Face", "cache"] in calls()
                                                 and "D:\\Кэши\\huggingface" in pg.inner_text("#rl")
                                                 and "Закрой программы, которые пользуются этой папкой" in pg.inner_text("#rl"))
    pg.click("#rlBtns .btn:has-text('Отмена')")
    pg.evaluate("window.__rec.state = 'linked'; window.__recs = [window.__rec]; rlRefresh()")
    pg.wait_for_timeout(150)
    pg.evaluate("window.__slow = true")
    pg.click("#mvMovedList .btn:has-text('Не работает, верни как было')")
    pg.wait_for_timeout(100)
    r["«doesn't work» from the list, with a word while it works"] = (["rollback", "r1"] in calls()
                                                                     and "Возвращаю как было" in pg.inner_text("#rl"))
    pg.screenshot(path=str(OUT / "ui_reloc_list.png"), full_page=True)

    # ---------------- этап 5в: Program Files через окно прав администратора
    pg.evaluate("window.__slow = false; rlClose(); MV.tab = 'move_hdd'; window.__recs = []; rlRefresh()")
    pg.wait_for_timeout(200)
    pg.click("#mvTabs .ctab[data-mv='move_hdd']")
    pg.click("#mvList .mvrow:nth-child(3) .mvhead")
    krow = pg.inner_text("#mvList .mvrow:nth-child(3)")
    r["Program Files row: the button and a word about the Windows window"] = (
        "Windows спросит права администратора" in krow and "Python" in krow
        and pg.is_visible("#mvList .mvrow:nth-child(3) .btn:has-text('Перенести со ссылкой')"))
    pg.click("#mvList .mvrow:nth-child(3) .btn:has-text('Перенести со ссылкой')")
    pg.wait_for_timeout(200)
    body = pg.inner_text("#rl")
    r["Program Files plan: explains the admin window, mentions the old HDD copy"] = (
        "только администратор" in body and "Разрешить этому приложению вносить изменения" in body and "Python" in body
        and "копия прошлого переноса: D:\\Программы\\Krita" in body), body
    pg.screenshot(path=str(OUT / "ui_reloc_admin.png"))
    pg.click("#rlBtns .btn:has-text('Перенести')")
    pg.wait_for_timeout(150)
    pg.evaluate("app.relocProgress('r1', {step: 'copy', done: 1024 ** 3, total: 3 * 1024 ** 3, files: 400})")
    pg.evaluate("app.relocProgress('r1', {step: 'link', done: 0, total: 0, files: 0})")
    pg.evaluate("app.relocProgress('r1', {step: 'admin', done: 0, total: 0, files: 0})")
    r["waiting for Windows: said so, the bar runs, no stop (the window can't be stopped from here)"] = (
        "Жду разрешения Windows" in pg.inner_text("#rl") and not pg.is_visible("#rlBtns .btn:has-text('Остановить')")
        and pg.evaluate("document.querySelector('#rlBody .rlbar').classList.contains('busy')"))
    pg.evaluate("app.relocProgress('r1', {step: 'copy', done: 1024 ** 3, total: 3 * 1024 ** 3, files: 400})")
    r["copying again after the window (back to the SSD): stop comes back"] = pg.is_visible("#rlBtns .btn:has-text('Остановить')")
    fixrec = {"id": "r1", "title": "Krita", "kind": "program", "src": KRITA, "dst": "D:\\Программы\\Krita", "size": 3 * G,
              "files": 10, "state": "done", "created": 2, "updated": 2, "freed": 0, "admin": True, "fix": "delete_old",
              "error": "Старая копия на SSD удалилась не до конца (Отказано в доступе). Нажми «Починить»."}
    pg.evaluate("rec => { window.__recs = [rec]; app.relocDone('r1', rec); }", fixrec)
    pg.wait_for_timeout(200)
    r["a step left undone: «Починить» right in the window"] = (pg.inner_text("#rlTitle") == "Нужно доделать"
                                                               and "удалилась не до конца" in pg.inner_text("#rl")
                                                               and pg.is_visible("#rlBtns .btn:has-text('Починить')"))
    r["the list opens by itself and marks it"] = (pg.evaluate("document.querySelector('#mvMoved').open")
                                                  and "Нужно починить" in pg.inner_text("#mvMovedList")
                                                  and pg.is_visible("#mvMovedList .btn:has-text('Починить (права администратора)')")
                                                  and not pg.is_visible("#mvMovedList .btn:has-text('Вернуть на SSD')"))
    pg.click("#rlBtns .btn:has-text('Починить')")
    pg.wait_for_timeout(150)
    r["«Починить» goes to Python"] = ["fix", "r1"] in calls() and "Windows спросит" in pg.inner_text("#rl")
    fixed = dict(fixrec, fix="", error="", freed=3 * G)
    pg.evaluate("rec => { window.__recs = [rec]; app.relocDone('r1', rec); }", fixed)
    pg.wait_for_timeout(200)
    r["fixed: said so"] = pg.inner_text("#rlTitle") == "Починено" and "старая копия на SSD удалена до конца" in pg.inner_text("#rl")
    pg.click("#rlBtns .btn:has-text('Закрыть')")
    stale = dict(fixed, id="r2", state="stale", stale="ssd", dst_exists=True,
                 error="Программа снова на SSD: похоже, при обновлении или переустановке она создала свою папку заново. Копия на HDD больше не нужна.")
    gone = dict(fixed, id="r3", title="Old", state="stale", stale="gone", dst_exists=False, error="Папки программы больше нет.")
    unplugged = dict(fixed, id="r4", title="Paint", src="C:\\Users\\Диана\\AppData\\Local\\Paint",
                     issue="Папки на HDD сейчас нет (диск отключён?): программа не запустится, пока он не вернётся.")
    pg.evaluate("recs => { window.__recs = recs; window.__notes = ['«Krita» снова на SSD: похоже, обновилась.']; rlRefresh(); }",
                [stale, gone, unplugged])
    pg.wait_for_timeout(200)
    lst = pg.inner_text("#mvMovedList")
    r["«снова на SSD»: told when the panel opens, marked in the list"] = ("снова на SSD" in pg.inner_text("#rlNote")
                                                                         and "Снова на SSD" in lst and "Программы больше нет" in lst)
    r["HDD not connected: a warning on the record, the list open"] = ("диск отключён" in lst
                                                                      and pg.evaluate("document.querySelector('#mvMoved').open"))
    r["the stale copy: only the HDD copy can be cleaned (normal cleanup), the missing one only cleared"] = (
        pg.locator("#mvMovedList .btn:has-text('Убрать копию с HDD')").count() == 1
        and pg.locator("#mvMovedList .btn:has-text('Убрать из списка')").count() == 2)
    pg.click("#mvMovedList .btn:has-text('Убрать копию с HDD')")
    pg.wait_for_timeout(200)
    r["cleaning the stale copy opens the usual check (Корзина or Карантин)"] = (
        ["clean_check", ["D:\\Программы\\Krita"]] in calls() and pg.is_visible("#cAsk"))
    pg.evaluate("CLEAN.after({done: 1})")
    pg.wait_for_timeout(150)
    r["after the cleanup the record goes away"] = ["forget", "r2"] in calls()
    pg.evaluate("closeAsk()")
    pg.evaluate("recs => { window.__recs = recs; rlRefresh(); }",
                [dict(fixrec, id="r5", src=KRITA, state="repair", fix="unlink", error="Папка программы осталась рядом под временным именем.")])
    pg.wait_for_timeout(200)
    r["a program whose move needs repair says so in the table"] = "Перенос не доделан" in pg.inner_text("#mvList .mvrow:nth-child(3)")
    pg.locator("#mover .card").screenshot(path=str(OUT / "ui_reloc_fix.png"))
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
