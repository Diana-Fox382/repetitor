"""Интерфейс уборки (этап 1): кнопка с метлой и меню, панель «Карантин и журнал», окно
подтверждения (нельзя, открыт, облако, в Корзину нельзя), возврат, в Корзину, отмена из
журнала, напоминание о карантине, настройки."""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_clean"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
NOW = time.time()

STATE = {"enabled": True, "days": 7, "total": 94_371_840, "blocked": "", "items": [
    {"id": "q1", "name": "setup_x64.exe", "original": "C:\\Users\\Диана\\Downloads\\setup_x64.exe",
     "folder": "C:\\Users\\Диана\\Downloads", "size": 89_128_960, "is_dir": False, "files": 1, "time": NOW - 3 * 86400,
     "path": "C:\\Users\\Диана\\AppData\\Local\\Репетитор\\Карантин\\1\\setup_x64.exe", "remind_in": 4},
    {"id": "q2", "name": "старые эскизы", "original": "D:\\Арт\\старые эскизы", "folder": "D:\\Арт", "size": 5_242_880,
     "is_dir": True, "files": 14, "time": NOW - 9 * 86400, "path": "D:\\.Карантин Репетитора\\2\\старые эскизы",
     "remind_in": 0}],
    "log": [
        {"id": "e3", "action": "trash", "name": "big.iso", "path": "D:\\big.iso", "folder": "D:\\", "size": 4_700_000_000,
         "is_dir": False, "time": NOW - 600, "ok": True, "undone": False, "undoable": True, "in_bin": True},
        {"id": "e2", "action": "quarantine", "name": "setup_x64.exe", "path": "C:\\Users\\Диана\\Downloads\\setup_x64.exe",
         "folder": "C:\\Users\\Диана\\Downloads", "size": 89_128_960, "time": NOW - 3 * 86400, "ok": True, "undone": False,
         "undoable": True},
        {"id": "e1", "action": "quarantine", "name": "photo.psd", "path": "C:\\Users\\Диана\\Desktop\\photo.psd",
         "folder": "C:\\Users\\Диана\\Desktop", "size": 1000, "time": NOW - 5 * 86400, "ok": False,
         "error": "Файл сейчас открыт: Adobe Photoshop. Закрой и попробуй снова.", "undone": False, "undoable": False}]}
PLAN = {"token": "tok1", "items": [
    {"id": "0", "name": "Setup.EXE", "path": "C:\\Users\\Диана\\Downloads\\Setup.EXE", "folder": "C:\\Users\\Диана\\Downloads",
     "ok": True, "kind": "ok", "reason": "", "advice": "", "size": 3_000_000, "is_dir": False, "files": 1, "warnings": [],
     "locked": [], "can_trash": True, "trash_reason": "", "trash_warn": "", "can_quarantine": True},
    {"id": "1", "name": "huge.iso", "path": "D:\\huge.iso", "folder": "D:\\", "ok": True, "kind": "ok", "size": 60_000_000_000,
     "is_dir": False, "files": 1, "warnings": [], "locked": [], "can_trash": False,
     "trash_reason": "Это больше предела Корзины на этом диске (12 ГБ): Windows удалила бы безвозвратно. Только в карантин.",
     "trash_warn": "", "can_quarantine": True},
    {"id": "2", "name": "doc.docx", "path": "C:\\Users\\Диана\\OneDrive\\doc.docx", "folder": "C:\\Users\\Диана\\OneDrive",
     "ok": True, "kind": "ok", "size": 20_000, "is_dir": False, "files": 1,
     "warnings": ["Это облачная папка: удаление уйдёт и в облако, на все устройства."], "locked": ["Microsoft Word"],
     "can_trash": True, "trash_reason": "", "trash_warn": "", "can_quarantine": True},
    {"id": "3", "name": "kernel32.dll", "path": "C:\\Windows\\System32\\kernel32.dll", "folder": "C:\\Windows\\System32",
     "ok": False, "kind": "system", "reason": "Это системная папка Windows, её трогает только сама Windows.", "advice": "",
     "size": 0, "is_dir": False, "files": 0, "warnings": [], "locked": [], "can_trash": False, "trash_reason": "",
     "trash_warn": "", "can_quarantine": False},
    {"id": "4", "name": "app.exe", "path": "C:\\Program Files\\App\\app.exe", "folder": "C:\\Program Files\\App", "ok": False,
     "kind": "program", "reason": "Это папка установленной программы.",
     "advice": "Программы удаляют через Параметры → Приложения, иначе останутся хвосты и сломанные ярлыки.", "size": 0,
     "is_dir": False, "files": 0, "warnings": [], "locked": [], "can_trash": False, "trash_reason": "", "trash_warn": "",
     "can_quarantine": False}]}

INIT = """window.CALLS = [];
window.__state = %(state)s; window.__plan = %(plan)s;
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: true, cleanup: true, program: 'illustrator',
                 clean_due: {count: 2, size: 94371840, ids: ['q1', 'q2'], days: 7}};
window.pywebview = {api: {
  ready: async () => window.__info,
  clean_state: async () => { CALLS.push(['state']); return window.__state; },
  clean_pick: async kind => { CALLS.push(['pick', kind]); return {paths: kind === 'folder' ? ['D:\\\\Арт'] : ['a', 'b']}; },
  clean_check: async paths => { CALLS.push(['check', paths]); return window.__plan; },
  clean_do: async (token, ids, action) => { CALLS.push(['do', token, ids, action]);
    return {ok: true, done: ids.length, failed: 0, freed: 63000000000, to_bin: action === 'trash', results: ids.map(i => ({ok: true})),
            state: window.__state}; },
  clean_restore: async id => { CALLS.push(['restore', id]); return {ok: true, renamed: false, state: window.__state}; },
  clean_purge: async ids => { CALLS.push(['purge', ids]); return {ok: true, done: ids.length, failed: 0, freed: 94371840,
                                                                  results: ids.map(i => ({ok: true})), state: window.__state}; },
  clean_undo: async id => { CALLS.push(['undo', id]); return {ok: true, renamed: false, state: window.__state}; },
  clean_snooze: async ids => { CALLS.push(['snooze', ids]); return {ok: true, snoozed: ids.length}; },
  clean_open_bin: async () => { CALLS.push(['bin']); return {ok: true}; },
  clean_reveal: async p => { CALLS.push(['reveal', p]); return {ok: true}; },
  get_settings: async () => ({program: 'illustrator', base_url: 'x', api_key: 'k', model: 'm', voice: {state: 'off'},
                              files: {models: [], indexes: []}, cleanup_tools: true, quarantine_days: 7}),
  save_settings: async d => { CALLS.push(['save', d.cleanup_tools, d.quarantine_days, d.program]);
    return Object.assign({}, window.__info, {cleanup: d.cleanup_tools}); },
}};""" % {"state": json.dumps(STATE, ensure_ascii=False), "plan": json.dumps(PLAN, ensure_ascii=False)}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 520, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")
    r["the broom button is in the top bar"] = pg.is_visible("#bClean")
    r["reminder at start: what waited too long in the quarantine"] = (pg.is_visible("#qchip")
                                                                     and "2 вещи (90 МБ)" in pg.inner_text("#qText")
                                                                     and "Ничего не сломалось?" in pg.inner_text("#qText"))
    pg.screenshot(path=str(OUT / "ui_clean_chip.png"))

    # ---------------------------------------------------------------- меню
    pg.click("#bClean")
    pg.wait_for_timeout(100)
    menu = pg.evaluate("[...document.querySelectorAll('#cleanMenu button')].map(b => [b.dataset.clean, b.disabled])")
    r["menu: the next modes are marked «soon», the quarantine works"] = (
        pg.is_visible("#cleanMenu") and menu == [["advisor", False], ["swipe", False], ["swipefiles", False], ["mover", False], ["quarantine", False]])
    pg.screenshot(path=str(OUT / "ui_clean_menu.png"))
    pg.click("#log", position={"x": 50, "y": 300})
    pg.wait_for_timeout(80)
    r["a click elsewhere closes the menu"] = not pg.is_visible("#cleanMenu")
    pg.click("#bClean")
    pg.click("#cleanMenu [data-clean=quarantine]")
    pg.wait_for_timeout(200)

    # ---------------------------------------------------------------- панель
    rows = pg.query_selector_all("#cQList .citem")
    r["quarantine: each thing with where it came from, size and when it will be asked about"] = (
        pg.is_visible("#clean") and len(rows) == 2 and "setup_x64.exe" in rows[0].inner_text()
        and "из C:\\Users\\Диана\\Downloads · 85 МБ" in rows[0].inner_text() and "спрошу через 4 дня" in rows[0].inner_text()
        and "пора решать" in rows[1].inner_text() and "📁" in rows[1].inner_text())
    r["the tab shows how many, the footer the total"] = (pg.inner_text("#cQn") == "(2)"
                                                        and pg.inner_text("#cQTotal") == "В карантине 2 вещи, 90 МБ")
    pg.screenshot(path=str(OUT / "ui_clean_quarantine.png"))
    rows[0].query_selector("[data-act=restore]").click()
    pg.wait_for_timeout(150)
    r["«return» puts it back"] = ["restore", "q1"] in calls() and "Вернулось на прежнее место" in pg.inner_text("#toast")
    binb = pg.query_selector_all("#cQList .citem")[1].query_selector("[data-act=del]")
    binb.click()
    pg.wait_for_timeout(80)
    r["to the Recycle Bin asks first"] = "armed" in (binb.get_attribute("class") or "") and not any(
        c[0] == "purge" for c in calls())
    binb.click()
    pg.wait_for_timeout(200)
    r["…then goes, and says the space comes back only after emptying it"] = (
        ["purge", ["q2"]] in calls() and pg.is_visible("#cNote") and "когда Корзину очистят" in pg.inner_text("#cNoteText"))
    pg.click("#cNoteBin")
    pg.wait_for_timeout(80)
    r["«open the Recycle Bin» button"] = ["bin"] in calls()
    pg.query_selector_all("#cQList .citem")[0].query_selector("[data-act=folder]").click()
    pg.wait_for_timeout(80)
    r["«show in the folder»"] = any(c[0] == "reveal" and c[1].endswith("setup_x64.exe") for c in calls())

    # журнал
    pg.click(".ctab[data-tab=log]")
    pg.wait_for_timeout(100)
    lrows = pg.query_selector_all("#cLogList .citem")
    r["journal: what, from where, size, when; failures say why"] = (
        len(lrows) == 3 and "В Корзину: big.iso" in lrows[0].inner_text() and "4,4 ГБ" in lrows[0].inner_text()
        and "Не получилось: Файл сейчас открыт: Adobe Photoshop" in lrows[2].inner_text())
    r["only undoable actions have «undo»"] = (lrows[0].query_selector(".cbtn") is not None
                                             and lrows[2].query_selector(".cbtn") is None)
    pg.screenshot(path=str(OUT / "ui_clean_log.png"))
    lrows[0].query_selector(".cbtn").click()
    pg.wait_for_timeout(150)
    r["undo from the journal"] = ["undo", "e3"] in calls() and "Отменено" in pg.inner_text("#toast")

    # ---------------------------------------------------------------- выбрать и подтвердить
    pg.click(".ctab[data-tab=q]")
    pg.click("#cAddFile")
    pg.wait_for_timeout(250)
    r["choose files: the program checks them first"] = ["pick", "file"] in calls() and ["check", ["a", "b"]] in calls()
    ask = pg.query_selector_all("#cAskList .caitem")
    texts = [x.inner_text() for x in ask]
    r["confirmation: every file with what is known about it"] = (pg.is_visible("#cAsk") and len(ask) == 5
                                                                 and "Setup.EXE" in texts[0] and "2,9 МБ" in texts[0])
    r["forbidden ones cannot be chosen and say why, with advice"] = (
        pg.evaluate("[...document.querySelectorAll('#cAskList input')].map(c => [c.checked, c.disabled])")
        == [[True, False], [True, False], [False, False], [False, True], [False, True]]
        and "Нельзя: Это системная папка Windows" in texts[3] and "Параметры → Приложения" in texts[4])
    r["an open file is not chosen by default, and the program is named"] = "Сейчас открыт: Microsoft Word" in texts[2]
    r["a cloud file warns about the cloud"] = "уйдёт и в облако" in texts[2]
    r["too big for the Recycle Bin: says only quarantine"] = "Только в карантин" in texts[1]
    r["with the big one chosen the Recycle Bin is off, quarantine is on"] = (pg.is_disabled("#cAskBin")
                                                                          and not pg.is_disabled("#cAskQ"))
    pg.screenshot(path=str(OUT / "ui_clean_ask.png"))
    ask[1].query_selector("input").click()
    pg.wait_for_timeout(60)
    r["without it the Recycle Bin is allowed"] = not pg.is_disabled("#cAskBin") and "когда её очистят" in pg.inner_text("#cAskHint")
    pg.click("#cAskBin")
    pg.wait_for_timeout(250)
    r["to the Recycle Bin: only the chosen ones, with the one-time key"] = (
        ["do", "tok1", ["0"], "trash"] in calls() and not pg.is_visible("#cAsk")
        and "Место освободится, когда Корзину очистят" in pg.inner_text("#cNoteText"))
    pg.click("#cAddDir")
    pg.wait_for_timeout(250)
    pg.click("#cAskQ")
    pg.wait_for_timeout(250)
    r["choose a folder, then to the quarantine"] = (["pick", "folder"] in calls()
                                                    and ["do", "tok1", ["0", "1"], "quarantine"] in calls()
                                                    and "Вернуть можно здесь же" in pg.inner_text("#cNoteText"))
    pg.click("#cAddFile")
    pg.wait_for_timeout(200)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(80)
    r["Esc closes the confirmation, not the panel"] = not pg.is_visible("#cAsk") and pg.is_visible("#clean")
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(80)
    r["Esc closes the panel"] = not pg.is_visible("#clean")

    # ---------------------------------------------------------------- напоминание
    pg.click("#qLater")
    pg.wait_for_timeout(120)
    r["«later»: snoozed, asks again in a week"] = (["snooze", ["q1", "q2"]] in calls() and not pg.is_visible("#qchip")
                                                  and "через 7 дней" in pg.inner_text("#toast"))
    pg.evaluate("app.cleanDue({count: 1, size: 1048576, ids: ['q2'], days: 7})")
    pg.click("#qBin")
    pg.wait_for_timeout(60)
    r["«to the Recycle Bin» on the reminder asks first"] = "Точно" in pg.inner_text("#qBin") and not any(
        c == ["purge", ["q2"]] for c in calls()[-3:])
    pg.click("#qBin")
    pg.wait_for_timeout(200)
    r["…then sends"] = calls()[-2:][0] == ["purge", ["q2"]] or ["purge", ["q2"]] in calls()[-3:]
    pg.evaluate("app.cleanDue({count: 1, size: 1048576, ids: ['q2'], days: 7})")
    pg.click("#qLook")
    pg.wait_for_timeout(200)
    r["«look» opens the quarantine"] = pg.is_visible("#clean") and not pg.is_visible("#qchip")
    pg.keyboard.press("Escape")

    # ---------------------------------------------------------------- настройки
    pg.click("#bSet")
    pg.wait_for_timeout(200)
    r["settings: the broom is on, a week by default"] = pg.is_checked("#sClean") and pg.input_value("#sQDays") == "7"
    pg.select_option("#sProgram", "1c")
    r["choosing 1С turns the broom off until it is ticked by hand"] = not pg.is_checked("#sClean")
    pg.check("#sClean")
    pg.select_option("#sProgram", "illustrator")
    pg.select_option("#sProgram", "1c")
    r["ticked by hand: stays as she chose"] = pg.is_checked("#sClean")
    pg.uncheck("#sClean")
    pg.fill("#sQDays", "14")
    pg.click("#sSave")
    pg.wait_for_timeout(200)
    r["saved: the broom off, two weeks, and the button goes away"] = (["save", False, 14, "1c"] in calls()
                                                                     and not pg.is_visible("#bClean"))

    # ---------------------------------------------------------------- темы
    pg.evaluate("app.setInfo({cleanup: true})")
    for theme in ("glass", "soft", "clay"):
        pg.evaluate(f"applyTheme('{theme}')")
        pg.evaluate("openClean('q')")
        pg.wait_for_timeout(250)
        pg.screenshot(path=str(OUT / f"ui_clean_{theme}.png"))
        pg.evaluate("showAsk(window.__plan)")
        pg.wait_for_timeout(200)
        pg.screenshot(path=str(OUT / f"ui_clean_ask_{theme}.png"))
        pg.evaluate("closeAsk(); closeClean()")
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
