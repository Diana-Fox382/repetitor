"""Свободный режим: пункт в списке «Чему учит репетитор», своё приветствие, кнопка со звёздочками
без оценки (не снимает окно, не пишет в журнал, ничего не сравнивает) и только выбирает, кто
отвечает в чате; роль уходит со следующими вопросами, её значок на кнопке и в вопросе; убрать
роль; метла следует за режимом; в Illustrator кнопка снова оценивает работу."""
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_free"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

INIT = """window.CALLS = []; window.__T = 0;
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: false, cleanup: true, program: 'free', rate_work: false,
                 review_mode: null, default_question: 'Посмотри на картинку: что здесь и чем ты можешь помочь?'};
window.pywebview = {api: {
  ready: async () => window.__info,
  snap: async () => { CALLS.push(['snap']); return {id: 's' + (++window.__T), url: '', label: 'окно'}; },
  set_review: async m => { CALLS.push(['review', m]); return {ok: true, review_mode: m}; },
  journal_for_rate: async ids => { CALLS.push(['for_rate', ids]); return {ok: true, skip: true}; },
  send: async (text, ids, review) => { CALLS.push(['send', text, ids, review]); return {ok: true, turn: ++window.__T}; },
  stop: async () => ({ok: true}),
  shell_menu: async on => ({on: false, windows: true}),
  get_settings: async () => ({program: window.__info.program, base_url: 'x', api_key: 'k', model: 'm', voice: {state: 'off'},
                              files: {models: [], indexes: []}, cleanup_tools: true, quarantine_days: 7}),
  save_settings: async d => { CALLS.push(['save', d.program, d.cleanup_tools]);
    window.__info = Object.assign({}, window.__info, {program: d.program, rate_work: d.program !== 'free'});
    return window.__info; },
}};"""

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

    r["greeting of the free mode"] = (pg.is_visible("text=О чём поговорим?") and not pg.is_visible("text=Покажи, что у тебя на экране")
                                      and pg.is_visible("text=Если нужно показать экран, нажми"))
    r["the star button explains itself"] = "Кто отвечает" in pg.get_attribute("#bRate", "title")
    pg.screenshot(path=str(OUT / "ui_free_empty.png"))

    pg.click("#bRate")
    pg.wait_for_timeout(100)
    pop = pg.inner_text("#ratePop")
    r["popup: who answers, no rating, no journal, no comparison"] = (
        pg.inner_text("#rateTitle") == "Кто отвечает" and "стиль общения" in pg.inner_text("#rateHint")
        and "сниму окно" not in pop and "Оценить" not in pop and not pg.is_visible("#rateJour")
        and "изменилось" not in pop and "брови" not in pop and "Без выбора отвечаю обычно" in pop)
    r["popup: chat descriptions of the four"] = ("Прямо и по делу" in pop and "Спокойно и бережно" in pop
                                                 and "Ласково и с заботой" in pop and "сначала полезный ответ" in pop
                                                 and "рисунок" not in pop)
    pg.screenshot(path=str(OUT / "ui_free_roles.png"))
    pg.fill("#in", "Как лучше назвать кота?")
    pg.click("#ratePop .rmode[data-mode=strict]")
    pg.wait_for_timeout(200)
    cl = calls()
    r["choosing a role: no snapshot, no rating, nothing sent"] = (["review", "strict"] in cl and not any(c[0] in ("snap", "send", "for_rate") for c in cl)
                                                                  and pg.is_hidden("#ratePop"))
    r["choosing a role: said in a toast, the question stays in the field"] = ("Дальше отвечает 🧐 Строгий учитель" in pg.inner_text("#toast")
                                                                             and pg.input_value("#in") == "Как лучше назвать кота?")
    r["the button shows who answers"] = (pg.inner_text("#bRate .remo") == "🧐" and "Строгий учитель" in pg.get_attribute("#bRate", "title")
                                         and "сменить" in pg.get_attribute("#bRate", "title"))
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(200)
    sent = [c for c in calls() if c[0] == "send"]
    r["the next question goes with the role"] = (sent and sent[-1][1] == "Как лучше назвать кота?" and sent[-1][3] == "strict"
                                                 and "Строгий учитель" in (pg.evaluate("[...document.querySelectorAll('.msg.user')].pop().dataset.badge || ''")))
    pg.evaluate("app.onDone('<p>Мурзик.</p>', null, window.__T + 1, null, {})")
    pg.wait_for_timeout(100)
    pg.click("#bRate")
    pg.wait_for_timeout(100)
    r["while a role stands: shown in the popup, a way to remove it"] = ("сейчас отвечает 🧐" in pg.inner_text("#rateHint")
                                                                        and pg.is_visible("#rateOff")
                                                                        and "дальше отвечаю обычно" in pg.inner_text("#rateOff"))
    pg.click("#ratePop .rmode[data-mode=fan]")
    pg.wait_for_timeout(100)
    r["switching to another role"] = ["review", "fan"] in calls() and pg.inner_text("#bRate .remo") == "🤩"
    pg.click("#bRate")
    pg.click("#rateOff")
    pg.wait_for_timeout(150)
    r["removing the role"] = (["review", None] in calls() and pg.inner_text("#bRate .remo") == ""
                              and "без роли" in pg.inner_text("#toast"))
    r["no snapshot was ever taken"] = not any(c[0] == "snap" for c in calls())

    pg.click("#bSet")
    pg.wait_for_timeout(200)
    opts = pg.evaluate("[...document.querySelectorAll('#sProgram option')].map(o => [o.value, o.textContent])")
    r["settings: the free mode in the list"] = (pg.input_value("#sProgram") == "free"
                                                and ["free", "Свободный режим: просто общаться"] in opts
                                                and ["photoshop", "Adobe Photoshop"] in opts and ["unity", "Unity"] in opts and len(opts) == 5)
    pg.select_option("#sProgram", "1c")
    r["the broom follows: off for 1С"] = not pg.is_checked("#sClean")
    pg.select_option("#sProgram", "free")
    r["the broom follows: on for the free mode"] = pg.is_checked("#sClean")
    pg.select_option("#sProgram", "unity")
    r["the broom follows: on for Unity"] = pg.is_checked("#sClean")
    pg.click("#sSave")
    pg.wait_for_timeout(250)
    pg.click("#bRate")
    pg.wait_for_timeout(100)
    r["Unity: its own title, the roles speak about the game"] = (["save", "unity", True] in calls() and pg.evaluate("(clearChat(), document.querySelector('#empty h2.nofree').textContent)") == "Покажи, что у тебя в Unity"
                                                                 and pg.inner_text("#rateTitle") == "Оценить работу" and "сцене" in pg.inner_text("#ratePop") and "поиграть" in pg.inner_text("#ratePop") and "«свет»" in pg.inner_text("#rateFoot"))
    pg.keyboard.press("Escape")
    pg.click("#bSet")
    pg.wait_for_timeout(200)
    r["Unity is chosen in the settings"] = pg.input_value("#sProgram") == "unity"
    pg.select_option("#sProgram", "illustrator")
    pg.click("#sSave")
    pg.wait_for_timeout(250)
    r["saved as Illustrator"] = ["save", "illustrator", True] in calls()
    r["Illustrator: the usual texts and rating again"] = (not pg.evaluate("document.body.classList.contains('free')")
                                                          and pg.get_attribute("#bRate", "title") == "Оценить работу")
    pg.click("#bRate")
    pg.wait_for_timeout(100)
    r["Illustrator popup unchanged"] = (pg.inner_text("#rateTitle") == "Оценить работу" and "сниму окно" in pg.inner_text("#rateHint")
                                        and "брови" in pg.inner_text("#rateFoot") and "рисунок" in pg.inner_text("#ratePop"))
    pg.click("#ratePop .rmode[data-mode=soft]")
    pg.wait_for_timeout(250)
    r["Illustrator: a role still rates the work (snapshot and the rating question)"] = (
        any(c[0] == "snap" for c in calls()) and any(c[0] == "send" and c[1].startswith("Оцени мою работу") for c in calls()))
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
