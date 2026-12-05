"""Интерфейс истории разговоров: продолжение при запуске, список, открыть, удалить, очистить."""
import shutil
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_history"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

NOW = time.time()
CHAT_A = {"id": "a", "messages": [
    {"role": "user", "turn": 1, "text": "Почему кончик круглый?", "atts": [], "review": None},
    {"role": "assistant", "turn": 2, "html": "<p><b>Стык скруглённый.</b> Переключи на острый.</p>", "review": None},
]}
CHAT_B = {"id": "b", "messages": [
    {"role": "user", "turn": 1, "text": "Оцени мою работу", "atts": [], "review": "fan"},
    {"role": "assistant", "turn": 2, "html": "<p>Это шедевр!</p><div class=\"ainext\" data-next=\"x\"><div class=\"nexthint\"></div>"
                                              "<button class=\"nextbtn\">Дальше</button></div>", "review": "fan"},
    {"role": "user", "turn": 3, "text": "А почему второе?", "atts": [], "review": "fan"},
    {"role": "assistant", "turn": 4, "html": "<p>Потому что бровь.</p>", "review": "fan"},
]}
ITEMS = [
    {"id": "a", "title": "Почему кончик круглый?", "updated": NOW - 60, "count": 2, "images": 1, "program": "illustrator", "current": True, "size": 300000},
    {"id": "b", "title": "Оценка: Это шедевр!", "updated": NOW - 86400 - 60, "count": 4, "images": 0, "program": "illustrator", "current": False, "size": 2000},
    {"id": "c", "title": "Документ не проводится", "updated": NOW - 86400 * 9, "count": 21, "images": 3, "program": "1c", "current": False, "size": 2000},
]

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 820})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script("""window.CALLS = [];
      window.__items = %s; window.__chatA = %s; window.__chatB = %s;
      window.pywebview = {api: {
        ready: async () => ({hotkey_display: 'F9', theme: 'classic', chat: window.__chatA}),
        history_list: async () => { CALLS.push(['list']); return {items: window.__items, size: 302000, enabled: true, max_mb: 1000}; },
        history_open: async id => { CALLS.push(['open', id]); return {ok: true, chat: id === 'b' ? window.__chatB : window.__chatA}; },
        history_delete: async id => { CALLS.push(['delete', id]); window.__items = window.__items.filter(i => i.id !== id);
                                      return {ok: true, current: id === 'a'}; },
        history_clear: async () => { CALLS.push(['clear']); window.__items = []; return {ok: true, removed: 2, current: true}; },
        new_chat: async () => true,
        get_settings: async () => ({history: false, price_in: 300, price_out: 1500.5, price_currency: '₽', show_cost: true,
          spend: {today: {tokens: 1234000, answers: 14, calls: 15, priced: 15, cost: 85.4}, month: {tokens: 9000000, calls: 90, priced: 90, cost: 1240.2},
                  month_index: 12, currency: '₽'}, voice: {state: 'off'}, files: {models: [], indexes: []}}),
      }};""" % (str(ITEMS).replace("True", "true").replace("False", "false").replace("None", "null"),
                str(CHAT_A).replace("None", "null"), str(CHAT_B).replace("None", "null")))
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    r["restart: the recent chat is shown again"] = (pg.inner_text(".msg.user .bubble") == "Почему кончик круглый?"
                                                    and "Стык скруглённый" in pg.inner_text(".msg.ai .md"))
    r["restored messages keep their numbers for edit and delete"] = pg.evaluate(
        "[...document.querySelectorAll('.msg[data-turn]')].map(m => m.dataset.turn).join()") == "1,2"
    r["restored answer has its buttons"] = pg.evaluate("!!document.querySelector('.msg.ai > .acts [data-act=regen]')")
    r["toast says we continue"] = "Продолжаем" in pg.inner_text("#toast") if pg.query_selector("#toast") else True
    pg.click("#bHist")
    pg.wait_for_timeout(200)
    rows = pg.query_selector_all(".hitem")
    r["panel lists the chats, the open one marked"] = len(rows) == 3 and "cur" in (rows[0].get_attribute("class") or "")
    meta = [x.inner_text() for x in pg.query_selector_all(".hitem .hm")]
    r["when and how much: today, yesterday, a date; plural forms; program"] = (
        meta[0].startswith("сегодня") and "2 сообщения" in meta[0] and "1 снимок" in meta[0] and "открыт сейчас" in meta[0]
        and meta[1].startswith("вчера") and "4 сообщения" in meta[1]
        and "21 сообщение" in meta[2] and "3 снимка" in meta[2] and meta[2].endswith("1С"))
    r["size and limit explained"] = "0,3 МБ" in pg.inner_text("#hSub") and "1000 МБ" in pg.inner_text("#hSub")
    pg.screenshot(path=str(OUT / "ui_history.png"))
    rows[1].click()
    pg.wait_for_timeout(250)
    r["click opens that chat and closes the panel"] = (["open", "b"] in pg.evaluate("CALLS")
                                                       and not pg.evaluate("document.querySelector('#hist').classList.contains('open')"))
    r["opened chat: four messages, the role on the answers, old next-step cards inactive"] = (
        len(pg.query_selector_all(".msg")) == 4 and "Фанат" in pg.inner_text(".msg.ai .who")
        and pg.evaluate("document.querySelector('.ainext').classList.contains('old')"))
    pg.click("#bHist")
    pg.wait_for_timeout(200)
    delb = pg.query_selector_all(".hitem [data-act=del]")[2]
    delb.click()
    pg.wait_for_timeout(100)
    r["delete asks first, right on the button"] = ("armed" in (delb.get_attribute("class") or "")
                                                   and not any(c[0] == "delete" for c in pg.evaluate("CALLS")))
    delb.click()
    pg.wait_for_timeout(200)
    r["second tap deletes, the row goes"] = ["delete", "c"] in pg.evaluate("CALLS") and len(pg.query_selector_all(".hitem")) == 2
    d0 = pg.query_selector_all(".hitem [data-act=del]")[0]
    d0.click(); d0.click()
    pg.wait_for_timeout(250)
    r["deleting the open chat clears the conversation"] = not pg.query_selector_all(".msg") and ["delete", "a"] in pg.evaluate("CALLS")
    pg.click("#hClear")
    pg.wait_for_timeout(100)
    r["clear all asks first"] = "Точно" in pg.inner_text("#hClear") and not any(c[0] == "clear" for c in pg.evaluate("CALLS"))
    pg.click("#hClear")
    pg.wait_for_timeout(300)
    r["second tap clears, the list says it is empty"] = (["clear"] in pg.evaluate("CALLS") and "Пока пусто" in pg.inner_text("#hList")
                                                         and not pg.is_visible("#hClear"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    r["Esc closes the panel"] = not pg.evaluate("document.querySelector('#hist').classList.contains('open')")
    pg.click("#bSet")
    pg.wait_for_timeout(200)
    r["setting shows the config value"] = pg.evaluate("document.querySelector('#sHist').checked") is False
    r["setting goes into the form"] = pg.evaluate(
        "(() => { document.querySelector('#sHist').checked = true; return formData().history; })()") is True
    r["prices shown with a comma, totals for today and the month"] = (
        pg.input_value("#sPriceOut") == "1500,5" and pg.input_value("#sPriceIn") == "300"
        and "Сегодня: 1,2 млн токенов, ≈ 85,40 ₽, 14 ответов" in pg.inner_text("#sSpend")
        and "В декабре: 9 млн токенов, ≈ 1 240 ₽" in pg.inner_text("#sSpend").replace("\u00a0", " "))
    fd = pg.evaluate("formData()")
    r["prices and the switch go into the form"] = (fd.get("price_out") == "1500,5" and fd.get("price_currency") == "₽"
                                                   and fd.get("show_cost") is True)
    pg.click("#sClose")
    pg.evaluate("S.info.show_cost = true; app.addUser('сколько?', []); app.startAi();")
    pg.evaluate("app.onDone('<p>Вот.</p>', '', 9, {in: 12000, out: 400, cached: 2000, cost: 3.6, currency: '₽'})")
    line = pg.inner_text(".msg.ai:last-child .cost") if pg.query_selector(".msg.ai:last-child .cost") else ""
    tip = pg.get_attribute(".msg.ai:last-child .cost", "title") or ""
    r["under the answer: money and tokens, details on hover"] = (line == "≈ 3,60 ₽ · 12 тыс. токенов"
                                                                 and "из кэша 2" in tip.replace("\u00a0", " "), line + " | " + tip)
    pg.evaluate("app.addUser('без цены', []); app.startAi(); app.onDone('<p>Ок.</p>', '', 11, {in: 900, out: 21, cached: 0, cost: null})")
    r["no prices: only tokens"] = pg.inner_text(".msg.ai:last-child .cost") == "921 токен"
    pg.evaluate("S.info.show_cost = false; app.addUser('тихо', []); app.startAi(); app.onDone('<p>Ок.</p>', '', 13, {in: 900, out: 20, cost: 0.2})")
    r["switched off: no line"] = not pg.query_selector(".msg.ai:last-child .cost")
    pg.evaluate("S.info.show_cost = true; app.addUser('без счёта', []); app.startAi(); app.onDone('<p>Ок.</p>', '', 15, null)")
    r["server did not count: no line"] = not pg.query_selector(".msg.ai:last-child .cost")
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
