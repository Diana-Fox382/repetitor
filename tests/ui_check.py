"""Перепроверка ответа подстраховщиком: кнопка со щитом в ряду действий под ответом, «перепроверяю…»,
итог (всё верно, неточности, ошибка) с замечаниями и «как правильно», заметка про запасную модель,
цена; итог виден и в разговоре из истории; в настройках можно проверять каждый ответ или убрать кнопку."""
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_check"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

INIT = """window.CALLS = []; window.__T = 0;
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: false, cleanup: true, program: 'illustrator', rate_work: true,
                 review_mode: null, answer_check: 'button', show_cost: true};
window.pywebview = {api: {
  ready: async () => window.__info,
  send: async (text, ids, review) => { CALLS.push(['send', text]); return {ok: true, turn: ++window.__T}; },
  recheck: async id => { CALLS.push(['recheck', id]); return {ok: true}; },
  stop: async () => ({ok: true}),
  shell_menu: async on => ({on: false, windows: true}),
  get_settings: async () => ({program: 'illustrator', base_url: 'x', api_key: 'k', model: 'm', voice: {state: 'off'},
                              files: {models: [], indexes: []}, cleanup_tools: true, quarantine_days: 7, answer_check: 'button'}),
  save_settings: async d => { CALLS.push(['save', d.answer_check]); CALLS.push(['detail', d.answer_check_detail]); window.__info = Object.assign({}, window.__info, {answer_check: d.answer_check});
    return window.__info; },
}};"""

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 560, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")

    pg.fill("#in", "Как сделать обводку?")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(150)
    pg.evaluate("app.onDone('<p>Объект → Обводка.</p>', null, 2, {in: 1000, out: 200}, null)")
    pg.wait_for_timeout(100)
    acts = pg.evaluate("[...document.querySelectorAll('.msg.ai .acts .act')].map(b => b.dataset.act)")
    r["the shield button sits with the other actions"] = acts == ["copy", "regen", "speak", "check", "del"], str(acts)
    r["it says what it does"] = "Перепроверить" in pg.get_attribute(".msg.ai .act[data-act=check]", "title")
    pg.hover(".msg.ai")
    pg.click(".msg.ai .act[data-act=check]")
    pg.wait_for_timeout(100)
    r["click asks Python to recheck this answer"] = ["recheck", 2] in calls()
    pg.evaluate("app.onRecheck(2, {state: 'checking'})")
    r["while checking: said under the answer"] = "перепроверяет" in pg.inner_text(".msg.ai .chk")
    pg.evaluate("""app.onRecheck(2, {verdict: 'wrong', issues: ['Пункта «Объект → Обводка» нет'], fix: 'Окно → Обводка (Ctrl+F10).',
      confidence: 0.9, model: 'other-model', notes: ['Подстраховщик: свои настройки не подошли, поэтому ответила основная модель m.'],
      spent: {in: 900, out: 100, cost: 0.02, currency: '₽'}})""")
    box = pg.inner_text(".msg.ai .chk")
    r["an error: what is wrong, how it should be, the backup note, who checked and the cost"] = (
        "в ответе ошибка" in box and "Пункта «Объект → Обводка» нет" in box and "Как правильно: Окно → Обводка" in box
        and "основная модель" in box and "Проверял: other-model" in box and "₽" in box
        and pg.evaluate("document.querySelector('.msg.ai .chk').classList.contains('bad')")), box
    r["the answer itself is untouched"] = "Объект → Обводка." in pg.inner_text(".msg.ai .md")
    pg.screenshot(path=str(OUT / "ui_check.png"))
    pg.evaluate("app.onRecheck(2, {verdict: 'ok', issues: [], fix: '', confidence: 0.4})")
    r["all right, but unsure: said so; one box only"] = ("ошибок не нашёл (не очень уверен)" in pg.inner_text(".msg.ai .chk")
                                                         and pg.locator(".msg.ai .chk").count() == 1)
    pg.evaluate("app.onRecheck(2, {error: 'Подстраховщик (модель x): Ошибка 401. Ключ не подошёл.'})")
    r["a failed check shows whose error"] = "Подстраховщик (модель x): Ошибка 401" in pg.inner_text(".msg.ai .chk")
    pg.evaluate("""app.onRecheck(2, {verdict: 'issues', issues: ['Шаг 2 неверный: такого пункта нет.'],
      fix: '1. Окно → Обводка.\\n2. Толщина 2 pt.', checked: 'Проверил путь к панели и толщину.', confidence: 0.8})""")
    box = pg.inner_text(".msg.ai .chk")
    r["detailed check: steps on their own lines and what was checked"] = ("Как правильно:\n1. Окно → Обводка.\n2. Толщина 2 pt." in box
        and "Что проверил: Проверил путь к панели и толщину." in box)
    pg.evaluate("app.onRecheck(2, {verdict: 'ok', issues: [], fix: '', checked: 'Все пункты меню на месте.', confidence: 0.9})")
    r["no errors: still says what was checked"] = "Что проверил: Все пункты меню на месте." in pg.inner_text(".msg.ai .chk")
    pg.evaluate("""renderChat({id: 'c', title: 't', messages: [
      {role: 'user', turn: 1, text: 'Как?', atts: []},
      {role: 'assistant', turn: 2, html: '<p>Так.</p>', check: {verdict: 'issues', issues: ['неточно'], fix: 'вот так'}}]})""")
    pg.wait_for_timeout(100)
    r["a chat from history shows its checks"] = "неточности" in pg.inner_text(".msg.ai .chk") and "вот так" in pg.inner_text(".msg.ai .chk")

    pg.click("#bSet")
    pg.wait_for_timeout(200)
    opts = pg.evaluate("[...document.querySelectorAll('#sAnsCheck option')].map(o => o.value)")
    r["settings: the guard has its own section with the three choices"] = (opts == ["button", "always", "off"]
                                                                            and pg.input_value("#sAnsCheck") == "button"
                                                                            and "Подстраховщик" in pg.inner_text("#set"))
    dopts = pg.evaluate("[...document.querySelectorAll('#sAnsDetail option')].map(o => o.value)")
    r["settings: detail of the check, short by default"] = dopts == ["short", "medium", "full"] and pg.input_value("#sAnsDetail") == "short"
    pg.select_option("#sAnsDetail", "full")
    pg.select_option("#sAnsCheck", "off")
    pg.click("#sSave")
    pg.wait_for_timeout(250)
    r["the chosen detail is saved"] = ["detail", "full"] in calls()
    r["choosing «off» saves and hides the button under answers"] = (["save", "off"] in calls()
                                                                     and pg.evaluate("document.body.classList.contains('nocheck')")
                                                                     and pg.evaluate("getComputedStyle(document.querySelector('.msg.ai .act[data-act=check]')).display") == "none")
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
