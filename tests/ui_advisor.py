"""Интерфейс советчика (этап 3): пункт в меню метлы, выбор «что увидит нейросеть» (спрашивает один раз), карточки с
плашкой вердикта и абзацами, у папки «Что внутри» и «Сначала сохрани», мнение подстраховщика, кнопки только там, где
можно (и где разрешил модуль безопасности), действие через окно подтверждения со свежей проверкой, «Показать ИИ
содержимое», «Что отправлено», сводка для нескольких файлов, открытие из меню правой кнопки, две зоны для
перетаскивания, настройки моделей и пункта в меню. Разговор после оценки проверяет ui_file_chat.py."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_adv"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)


def item(i, name, ok=True, **kw):
    base = {"id": str(i), "name": name, "path": "C:\\Users\\Диана\\Downloads\\" + name, "real": "C:\\Users\\Диана\\Downloads\\" + name,
            "folder": "C:\\Users\\Диана\\Downloads", "ok": ok, "kind": "ok" if ok else "program",
            "reason": "" if ok else "Это папка установленной программы.", "advice": "", "size": 26_000_000, "is_dir": False,
            "files": 1, "warnings": [], "locked": [], "can_trash": ok, "trash_reason": "", "trash_warn": "",
            "can_quarantine": ok}
    return base | kw


START = {"job": "J1", "token": "t", "items": [item(0, "python-3.12.10-amd64.exe"), item(1, "эскиз_финал_2.ai"),
                                               item(2, "app.dll", False)]}
RES = [
    {"advice": {"verdict": "delete_ok", "what_is_it": "Установщик Python 3.12.", "why_here": "Ты скачала его с python.org.",
                "if_deleted": "Ничего: Python уже стоит.", "action": "trash", "confidence": 0.93, "need_content": False,
                "inside": ["Lib: стандартная библиотека"], "save_first": ["мой_скрипт.py: написан тобой"]},
     "guard": {"agree": True, "verdict": "delete_ok", "confidence": 0.9, "issues": []},
     "final": {"verdict": "delete_ok", "title": "Смело удаляй", "can_trash": True, "can_quarantine": True,
               "low_confidence": False, "disagree": False},
     "spent": {"in": 1500, "out": 200, "cost": 0.042, "currency": "₽"},
     "sent": {"text": "Досье: python-3.12.10-amd64.exe", "pics": []}, "seen": {"content": False}},
    {"advice": {"verdict": "quarantine", "what_is_it": "Файл Illustrator.", "why_here": "Похоже на черновик.",
                "if_deleted": "Пропадёт работа, если другой копии нет.", "action": "quarantine", "confidence": 0.55,
                "need_content": True},
     "guard": {"agree": False, "verdict": "keep", "confidence": 0.5, "issues": ["Это может быть единственная копия."]},
     "final": {"verdict": "keep", "title": "Лучше не трогать", "can_trash": False, "can_quarantine": False,
               "low_confidence": True, "disagree": True},
     "spent": {"in": 900, "out": 150, "cost": None, "currency": ""},
     "sent": {"text": "Досье: эскиз_финал_2.ai <b>не разметка</b>", "pics": []}, "seen": {"content": False}},
    {"advice": {"verdict": "never", "what_is_it": "Библиотека программы.", "why_here": "", "if_deleted": "Программа сломается.",
                "action": "none", "confidence": 1, "need_content": False}, "guard": None,
     "final": {"verdict": "never", "title": "Ни в коем случае", "can_trash": False, "can_quarantine": False,
               "low_confidence": False, "disagree": False}, "spent": {}, "sent": {"text": "Досье", "pics": []},
     "size": 5_242_880, "files": 1, "size_partial": False},
]
PLAN = {"token": "fresh", "items": [item(0, "python-3.12.10-amd64.exe")]}

INIT = """window.CALLS = [];
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: true, cleanup: true, program: 'illustrator'};
window.__start = %(start)s; window.__res = %(res)s; window.__plan = %(plan)s;
window.pywebview = {api: {
  ready: async () => window.__info,
  clean_state: async () => ({enabled: true, items: [], log: [], days: 7}),
  clean_pick: async kind => { CALLS.push(['pick', kind]); return {paths: ['C:\\\\a.exe']}; },
  clean_check: async paths => { CALLS.push(['check', paths]); return window.__plan; },
  clean_do: async (token, ids, action) => { CALLS.push(['do', token, ids, action]);
    return {ok: true, done: ids.length, failed: 0, freed: 26000000, results: ids.map(() => ({ok: true})),
            state: {enabled: true, items: [], log: []}}; },
  clean_reveal: async p => { CALLS.push(['reveal', p]); return {ok: true}; },
  adv_start: async paths => { CALLS.push(['start', paths]); return window.__start; },
  adv_stop: async job => { CALLS.push(['stop', job]); return {ok: true}; },
  adv_more: async (job, i) => { CALLS.push(['more', job, i]); return {ok: true}; },
  adv_content: async mode => { CALLS.push(['content', mode]); return {mode}; },
  adv_speak: async t => { CALLS.push(['speak', t]); return {ok: true}; },
  shell_menu: async on => { CALLS.push(['shell', on]); return {on: on === null ? false : !!on, windows: true}; },
  check_roles: async d => { CALLS.push(['roles', d.guard_model, d.guard_api_key]);
    return {advisor: {ok: true, text: 'Есть', model: 'main-model', own_model: false, own_url: false, own_key: false, key_tail: ''},
            guard: {ok: false, model: 'other-model', own_model: true, own_url: false, own_key: true, key_tail: '1234',
                    error: 'Подстраховщик (модель other-model): Ошибка 401. Ключ не подошёл. Проверь его в настройках. 无效的令牌 У него свой ключ на …1234: проверь его в «Подстраховщик: адрес и ключ» или сотри, чтобы взялся общий.'}}; },
  get_settings: async () => ({program: 'illustrator', base_url: 'x', api_key: 'k', model: 'm', voice: {state: 'off'},
                              files: {models: [], indexes: []}, cleanup_tools: true, quarantine_days: 7,
                              guard_mode: 'always', guard_model: 'other-model', advisor_price_in: 1.5}),
  save_settings: async d => { CALLS.push(['save', d.guard_mode, d.guard_model, d.advisor_price_in, d.advisor_model]);
    return window.__info; },
}};""" % {"start": json.dumps(START, ensure_ascii=False), "res": json.dumps(RES, ensure_ascii=False),
          "plan": json.dumps(PLAN, ensure_ascii=False)}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 560, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")

    pg.click("#bClean")
    pg.click("#cleanMenu [data-clean=advisor]")
    pg.wait_for_timeout(100)
    r["the menu opens the advisor, no «soon»"] = pg.is_visible("#adv") and "скоро" not in pg.inner_text(
        "#cleanMenu [data-clean=advisor]")
    r["the first time it asks what the model may see"] = "Сначала реши" in pg.inner_text("#advLook") and not pg.locator("#advLook [aria-checked=true]").count()
    pg.click("#advFile")
    pg.wait_for_timeout(200)
    r["…and waits for the answer, the choice of files is not lost"] = "«a.exe»" in pg.inner_text("#advLook") and not any(c[0] == "start" for c in calls())
    pg.click("#advLook [data-look=names]")
    pg.wait_for_timeout(200)
    r["answered: remembered, and the chosen files go to the advisor"] = (["content", "names"] in calls() and ["start", ["C:\\a.exe"]] in calls()
        and pg.get_attribute("#advLook [data-look=names]", "aria-checked") == "true" and "Сначала" not in pg.inner_text("#advLook"))
    r["at once: the forbidden one is «never» with the reason, the others wait"] = (
        "Ни в коем случае" in pg.inner_text(".acard[data-i='2']") and "установленной программы" in pg.inner_text(".acard[data-i='2']")
        and "Собираю досье" in pg.inner_text(".acard[data-i='0']"))
    r["several files: a summary on top"] = pg.is_visible("#advSum") and pg.locator(".asrow").count() == 3
    r["forbidden place: its size is still being counted, not «0»"] = ("размер считается" in pg.inner_text(".acard[data-i='2'] .am")
                                                                      and "0 Б" not in pg.inner_text(".acard[data-i='2'] .am"))
    pg.evaluate("app.advItem('J1', 0, {state: 'thinking'})")
    r["thinking is shown"] = "Советчик думает" in pg.inner_text(".acard[data-i='0']")
    pg.evaluate("app.advItem('OLD', 0, window.__res[1])")
    r["an old job is ignored"] = "Советчик думает" in pg.inner_text(".acard[data-i='0']")
    for i in range(3):
        pg.evaluate(f"app.advItem('J1', {i}, window.__res[{i}])")
    pg.wait_for_timeout(100)
    c0, c1, c2 = (pg.inner_text(f".acard[data-i='{i}']") for i in range(3))
    r["forbidden place: the counted size shows up"] = "5,0 МБ" in pg.inner_text(".acard[data-i='2'] .am")
    r["card: plate, three paragraphs, guard, spending"] = (
        "Смело удаляй" in c0 and "Установщик Python" in c0 and "python.org" in c0 and "Python уже стоит" in c0
        and "Подстраховщик: согласен" in c0 and "93%" in c0 and "1700" in c0 and "0,042" in c0)
    r["card: what is inside and what to save first"] = ("Что внутри" in c0 and "стандартная библиотека" in c0 and "Сначала сохрани" in c0
                                                        and "написан тобой" in c0 and "Сначала сохрани" not in c1)
    r["card: what the model has seen"] = "видела только сведения о файле" in c0
    r["a question field on every finished card, a talk about all at once"] = (pg.locator(".acard .atalk").count() == 3
                                                                             and pg.is_visible("#advSum >> text=Обсудить всё вместе"))
    btn = lambda i: pg.evaluate(f"[...document.querySelectorAll(\".acard[data-i='{i}'] .aacts .btn\")].map(b => b.textContent)")
    r["sure delete: both buttons"] = btn(0)[:2] == ["В Корзину", "В карантин"]
    r["disagreement and low confidence: no delete buttons, explained"] = (
        "В Корзину" not in btn(1) and "В карантин" not in btn(1) and "Лучше не трогать" in c1 and "думает иначе" in c1
        and "единственная копия" in c1 and "разошлись" in c1 and "не уверены" in c1)
    r["need_content highlights «show content»"] = pg.evaluate(
        "[...document.querySelectorAll(\".acard[data-i='1'] .aacts .btn\")].find(b => b.textContent.startsWith('Показать')).classList.contains('hl')")
    r["forbidden by safety: no actions, no content"] = (
        "В Корзину" not in btn(2) and "В карантин" not in btn(2) and not any(x.startswith("Показать") for x in btn(2)))
    r["summary shows each verdict"] = pg.evaluate("[...document.querySelectorAll('.asrow .vtag')].map(t => t.textContent)") == [
        "Смело удаляй", "Лучше не трогать", "Ни в коем случае"]
    pg.screenshot(path=str(OUT / "ui_advisor.png"), full_page=True)

    pg.evaluate("app.advItem('J1', 2, Object.assign({}, window.__res[2], {size: 10097996194, files: 36781, size_partial: true}))")
    r["counted only partly: «at least»"] = pg.inner_text(".acard[data-i='2'] .am").endswith("не меньше 9,4 ГБ")
    pg.evaluate("app.advItem('J1', 1, Object.assign({}, window.__res[1], {notes: ['Подстраховщик: свои настройки не подошли (Ошибка 401), поэтому ответила основная модель m.']}))")
    r["a note when the main model answered for a role"] = "поэтому ответила основная модель" in pg.inner_text(".acard[data-i='1']")
    pg.click(".acard[data-i='1'] details summary")
    r["«what was sent» shows the text as it was, not as markup"] = "<b>не разметка</b>" in pg.inner_text(".acard[data-i='1'] details pre")
    pg.click(".acard[data-i='1'] .aacts .btn:has-text('Показать ИИ содержимое')")
    pg.click(".acard[data-i='0'] .aacts .btn:has-text('🔊')")
    pg.wait_for_timeout(100)
    cl = calls()
    r["show content goes to Python"] = ["more", "J1", 1] in cl
    r["voice reads the verdict and the paragraphs"] = any(c[0] == "speak" and c[1].startswith("Смело удаляй") for c in cl)

    pg.click(".acard[data-i='0'] .aacts .btn:has-text('В карантин')")
    pg.wait_for_timeout(150)
    r["action: fresh check, then the usual confirmation; quarantine only"] = (
        ["check", ["C:\\Users\\Диана\\Downloads\\python-3.12.10-amd64.exe"]] in calls() and pg.is_visible("#cAsk")
        and pg.is_disabled("#cAskBin") and not pg.is_disabled("#cAskQ"))
    pg.click("#cAskQ")
    pg.wait_for_timeout(200)
    r["confirmed: done with the fresh key, card marked, advisor stays open"] = (
        ["do", "fresh", ["0"], "quarantine"] in calls() and pg.is_visible("#adv") and not pg.is_visible("#clean")
        and pg.evaluate("document.querySelector(\".acard[data-i='0']\").classList.contains('done')") and "В карантин" not in btn(0))
    pg.click(".acard[data-i='0'] .aacts .btn:has-text('Открыть папку')")
    r["open the folder"] = any(c[0] == "reveal" for c in calls())
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    r["Esc closes and stops the job"] = not pg.is_visible("#adv") and ["stop", "J1"] in calls()

    pg.evaluate("app.advOpen(['C:\\\\Users\\\\Диана\\\\Downloads\\\\x.zip'])")
    pg.wait_for_timeout(150)
    r["opened from the context menu"] = pg.is_visible("#adv") and ["start", ["C:\\Users\\Диана\\Downloads\\x.zip"]] in calls()
    pg.keyboard.press("Escape")

    pg.evaluate("""() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.png', {type: 'image/png'}));
      document.querySelector('#log').dispatchEvent(new DragEvent('dragenter', {dataTransfer: dt, bubbles: true}));
      document.querySelector('#log').dispatchEvent(new DragEvent('dragover', {dataTransfer: dt, bubbles: true})); }""")
    r["dragging a file: two zones"] = pg.is_visible("#dzAttach") and pg.is_visible("#advDrop")
    pg.screenshot(path=str(OUT / "ui_advisor_drop.png"))
    pg.evaluate("app.dropDone()")
    r["after the drop the zones go away"] = not pg.is_visible("#advDrop")

    pg.click("#bSet")
    pg.wait_for_timeout(200)
    r["settings: guard mode and models shown"] = (pg.input_value("#sGuardMode") == "always"
                                                   and pg.input_value("#sGuardModel") == "other-model"
                                                   and pg.input_value("#sAdvPin") == "1,5" and ["shell", None] in calls())
    pg.click("#sRoleCheck")
    pg.wait_for_timeout(200)
    rtext = pg.inner_text("#roleChk")
    r["role check: both roles, whose key failed and where to fix"] = (
        ["roles", "other-model", ""] in calls() and "✓ Советчик отвечает (модель main-model (общая), ключ общий): «Есть»" in rtext
        and "✕ Подстраховщик (модель other-model): Ошибка 401" in rtext and "«Подстраховщик: адрес и ключ»" in rtext), rtext
    pg.check("#sShell")
    pg.wait_for_timeout(100)
    r["the context-menu item is added by the tick"] = ["shell", True] in calls() and pg.is_checked("#sShell")
    pg.select_option("#sGuardMode", "off")
    pg.fill("#sAdvModel", "cheap-model")
    pg.click("#sSave")
    pg.wait_for_timeout(200)
    r["saved"] = ["save", "off", "other-model", "1,5", "cheap-model"] in calls()

    for theme in ("glass", "soft", "clay"):
        pg.evaluate(f"closeSettings(); applyTheme('{theme}'); openAdv(); for (let i = 0; i < 3; i++) app.advItem('J1', i, window.__res[i])")
        pg.wait_for_timeout(200)
        pg.screenshot(path=str(OUT / f"ui_advisor_{theme}.png"))
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
