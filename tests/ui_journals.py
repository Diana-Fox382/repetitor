"""Интерфейс журналов оценок: оценка уходит в журнал своей работы, полоска над лентой,
«Мой прогресс», список журналов (открыть, переименовать, объединить, удалить), возврат к вопросам."""
import base64
import io
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_journals"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)


def picture(color, w=240, h=150):
    im = Image.new("RGB", (w, h), (244, 238, 230))
    d = ImageDraw.Draw(im)
    d.ellipse((60, 25, 180, 135), fill=color, outline=(40, 30, 30), width=4)
    d.polygon([(75, 45), (95, 5), (110, 40)], fill=color, outline=(40, 30, 30))
    d.polygon([(130, 40), (150, 5), (165, 45)], fill=color, outline=(40, 30, 30))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


CAT, CAT2, FOX = picture((235, 150, 90)), picture((240, 170, 110)), picture((210, 90, 50))
NOW = time.time()
CHAT = {"id": "c1", "messages": [
    {"role": "user", "turn": 1, "text": "Как сделать обводку толще?", "atts": [], "review": None},
    {"role": "assistant", "turn": 2, "html": "<p>Панель «Обводка», поле «Толщина».</p>", "review": None},
]}
J_NEW = {"id": None, "work": "Кот-принц", "kind": "journal", "evals": 0}
KOT = {"id": "j1", "work": "Кот-принц", "kind": "journal", "evals": 2}
KOT_CHAT = {"id": "j1", "space": "journal", "journal": KOT, "messages": [
    {"role": "user", "turn": 1, "text": "Оцени мою работу.", "atts": [{"id": "i1", "url": CAT, "label": "окно"}], "review": "strict"},
    {"role": "assistant", "turn": 2, "html": "<p>1. Уши разной высоты. 2. Контур рваный.</p>", "review": "strict"},
    {"role": "user", "turn": 3, "text": "Оцени мою работу.", "atts": [{"id": "i2", "url": CAT2, "label": "окно"}], "review": "fan"},
    {"role": "assistant", "turn": 4, "html": "<p>Уши выровнены! Контур стал чище.</p>", "review": "fan"},
    {"role": "user", "turn": 5, "text": "📈 Мой прогресс в этой работе", "atts": [], "review": "fan", "kind": "progress"},
    {"role": "assistant", "turn": 6, "html": "<p>С первой оценки ты выровняла уши.</p>", "review": "fan"},
]}
ALL_CHAT = {"id": None, "space": "journal", "journal": {"id": None, "work": "Все работы", "kind": "progress_all", "evals": 0},
            "messages": []}
ITEMS = [
    {"id": "j1", "work": "Кот-принц", "title": "Оценка", "kind": "journal", "evals": 2, "count": 6, "updated": NOW - 120,
     "current": False, "thumb": CAT2, "keys": ["кот принц"]},
    {"id": "j2", "work": "Лиса", "title": "Оценка", "kind": "journal", "evals": 1, "count": 2, "updated": NOW - 86400 - 60,
     "current": False, "thumb": FOX, "keys": ["лиса"]},
    {"id": "j3", "work": "Работа от 3 дек", "title": "Оценка", "kind": "journal", "evals": 0, "count": 2, "updated": NOW - 86400 * 2,
     "current": False, "thumb": "", "keys": []},
]
ALL_ITEM = {"id": "ja", "work": "Все работы", "title": "📈", "kind": "progress_all", "evals": 0, "count": 4, "updated": NOW - 3600,
            "current": False}

INIT = """window.CALLS = []; window.__T = 10;
window.__chat = %(chat)s; window.__kot = %(kot)s; window.__all = %(all)s; window.__items = %(items)s; window.__allItem = %(allItem)s;
window.__rate = {ok: true, switched: true, created: true, other: null, chat: {space: 'journal', journal: %(jnew)s, messages: []}};
window.__progressError = null;
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: true, program: 'illustrator', space: 'chat', chat: window.__chat};
window.pywebview = {api: {
  ready: async () => window.__info,
  snap: async () => { CALLS.push(['snap']); return {id: 'snap' + (++window.__T), url: '%(cat)s', label: 'окно «Кот-принц_002.ai»'}; },
  set_review: async m => { CALLS.push(['review', m]); return true; },
  journal_for_rate: async ids => { CALLS.push(['for_rate', ids]); return window.__rate; },
  send: async (text, ids, review) => { CALLS.push(['send', text, ids, review]); return {ok: true, turn: ++window.__T}; },
  progress: async () => { CALLS.push(['progress']);
    if (window.__progressError) return {error: window.__progressError};
    const all = S.journal && S.journal.kind === 'progress_all';
    return {ok: true, turn: ++window.__T, review: S.review, text: all ? '📈 Мой прогресс по всем работам' : '📈 Мой прогресс в этой работе',
            atts: all ? [] : [{id: 'i1', url: '%(cat)s', label: 'окно'}, {id: 'i2', url: '%(cat2)s', label: 'окно'}]}; },
  space_chat: async () => { CALLS.push(['space_chat']); return {ok: true, chat: window.__chat}; },
  journal_list: async () => { CALLS.push(['list']);
    const open = S.space === 'journal' && S.journal ? S.journal.id : null;
    const items = window.__items.map(i => Object.assign({}, i, {current: i.id === open}));
    return {items, all: window.__allItem, enabled: true}; },
  journal_open: async id => { CALLS.push(['open', id]);
    if (S.space === 'journal' && S.journal && S.journal.id === id) return {ok: true, same: true, chat: window.__kot};
    const it = window.__items.find(i => i.id === id) || window.__allItem;
    const chat = id === 'j1' ? window.__kot : {id, space: 'journal', journal: {id, work: it.work, kind: it.kind, evals: it.evals},
      messages: [{role: 'user', turn: 1, text: 'Оцени мою работу.', atts: [], review: 'soft'}, {role: 'assistant', turn: 2, html: '<p>Хорошо.</p>', review: 'soft'}]};
    return {ok: true, chat}; },
  journal_open_all: async () => { CALLS.push(['open_all']); return {ok: true, chat: window.__all}; },
  journal_rename: async (id, name) => { CALLS.push(['rename', id, name]);
    window.__items = window.__items.map(i => i.id === id ? Object.assign({}, i, {work: name}) : i);
    return {ok: true, work: name}; },
  journal_merge: async (src, dst) => { CALLS.push(['merge', src, dst]);
    window.__items = window.__items.filter(i => i.id !== src);
    return S.space === 'journal' && S.journal && [src, dst].includes(S.journal.id)
      ? {ok: true, chat: Object.assign({}, window.__kot, {journal: Object.assign({}, window.__kot.journal, {evals: 3})})} : {ok: true}; },
  journal_delete: async id => { CALLS.push(['delete', id]);
    const cur = S.space === 'journal' && S.journal && S.journal.id === id;
    window.__items = window.__items.filter(i => i.id !== id);
    return {ok: true, current: cur, chat: cur ? window.__chat : null}; },
  new_chat: async () => { CALLS.push(['new_chat']); return true; },
  history_list: async () => ({items: [{id: 'c1', title: 'Как сделать обводку толще?', updated: %(now)s, count: 2, images: 0,
                                       program: 'illustrator', current: false, size: 1000}], size: 1000, enabled: true, max_mb: 1000}),
  history_open: async id => { CALLS.push(['history_open', id]); return {ok: true, chat: window.__chat}; },
  get_settings: async () => ({program: 'illustrator', base_url: 'x', api_key: 'k', model: 'm', voice: {state: 'off'},
                              files: {models: [], indexes: []}}),
  save_settings: async d => { CALLS.push(['save', d.program]);
    return Object.assign({}, window.__info, {journals: d.program === 'illustrator', program: d.program,
                         space: 'chat', chat: d.program === 'illustrator' ? undefined : window.__chat}); },
}};""" % {"chat": json.dumps(CHAT, ensure_ascii=False), "kot": json.dumps(KOT_CHAT, ensure_ascii=False),
          "all": json.dumps(ALL_CHAT, ensure_ascii=False), "items": json.dumps(ITEMS, ensure_ascii=False),
          "allItem": json.dumps(ALL_ITEM, ensure_ascii=False), "jnew": json.dumps(J_NEW, ensure_ascii=False),
          "cat": CAT, "cat2": CAT2, "now": NOW}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 500, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")
    r["Illustrator: the journals button is in the top bar"] = pg.is_visible("#bJour")
    r["questions first: no journal strip at start"] = not pg.is_visible("#jbar") and pg.evaluate("S.space") == "chat"

    # ---------------------------------------------------------------- оценка открывает журнал работы
    pg.click("#bRate")
    pg.wait_for_timeout(120)
    r["rate popup says the evaluation goes to the work's journal"] = pg.is_visible("#rateJour") and "журнал этой работы" in pg.inner_text("#rateJour")
    pg.click("#ratePop .rmode[data-mode=strict]")
    pg.wait_for_timeout(300)
    c = calls()
    sent = [x for x in c if x[0] == "send"]
    r["rate: snapshot, then the journal is chosen by it, then the question is sent"] = (
        [x[0] for x in c if x[0] in ("snap", "for_rate", "send")] == ["snap", "for_rate", "send"]
        and c[[x[0] for x in c].index("for_rate")][1] == ["snap11"] and sent and sent[0][1] == "Оцени мою работу." and sent[0][3] == "strict")
    r["journal strip: the work's name and no evaluations yet"] = (pg.is_visible("#jbar") and pg.inner_text("#jName") == "Кот-принц"
                                                                 and pg.inner_text("#jMeta") == "пока без оценок")
    r["new journal announced"] = "Новый журнал оценок: «Кот-принц»" in pg.inner_text("#toast")
    r["the questions chat is not shown inside the journal"] = ("обводку" not in pg.inner_text("#log")
                                                              and pg.inner_text(".msg.user .bubble") == "Оцени мою работу.")
    r["the input asks about this work"] = pg.get_attribute("#in", "placeholder") == "Спроси про эту работу…"
    pg.evaluate("app.onDone('<p>1. Уши разной высоты.</p>', '', 12, null, {journal: {id: 'j1', work: 'Кот-принц', kind: 'journal', evals: 1}})")
    pg.wait_for_timeout(100)
    r["after the answer the strip counts the evaluation"] = pg.inner_text("#jMeta") == "1 оценка" and pg.evaluate("S.journal.id") == "j1"
    pg.screenshot(path=str(OUT / "ui_journal_strip.png"))

    # ---------------------------------------------------------------- «Мой прогресс»
    pg.click("#jProgress")
    pg.wait_for_timeout(250)
    pm = pg.query_selector_all(".msg.user")[-1]
    r["«Мой прогресс»: a button press, not typed text"] = (["progress"] in calls()
                                                          and pm.inner_text().strip().endswith("📈 Мой прогресс в этой работе"))
    r["the first and the last snapshots are shown on the question"] = len(pm.query_selector_all(".thumbs img")) == 2
    r["no edit on the progress question, it has its look"] = (not pm.query_selector("[data-act=edit]")
                                                             and "progress" in (pm.get_attribute("class") or ""))
    r["the answer is being written"] = pg.evaluate("S.busy") is True and bool(pg.query_selector(".msg.ai:last-child .typing"))
    pg.evaluate("app.onError('Модель перегружена', true)")
    pg.wait_for_timeout(80)
    pg.click(".msg.ai:last-child .err button")
    pg.wait_for_timeout(200)
    r["«Повторить» asks for the progress again, not a typed question"] = (
        sum(1 for x in calls() if x == ["progress"]) == 2 and not any(x[0] == "send" and "📈" in str(x[1]) for x in calls()))
    pg.evaluate("app.onDone('<p>С первой оценки ты выровняла уши.</p>', '', 16, null, {journal: {id: 'j1', work: 'Кот-принц', kind: 'journal', evals: 1}})")
    pg.wait_for_timeout(80)
    r["the progress answer arrives"] = "выровняла уши" in pg.inner_text(".msg.ai:last-child .md")
    pg.evaluate("window.__progressError = 'В этом журнале пока нет оценок: нажми «Оценить работу».'")
    pg.click("#jProgress")
    pg.wait_for_timeout(200)
    r["a progress the program refuses is explained"] = "пока нет оценок" in pg.inner_text(".msg.ai:last-child .err")
    pg.evaluate("window.__progressError = null")

    # ---------------------------------------------------------------- к вопросам и обратно
    pg.click("#jBack")
    pg.wait_for_timeout(200)
    r["«← Вопросы»: the usual conversation is back as it was"] = (["space_chat"] in calls() and not pg.is_visible("#jbar")
                                                                  and "обводку" in pg.inner_text("#log") and "Уши" not in pg.inner_text("#log")
                                                                  and pg.evaluate("S.space") == "chat")
    r["the input placeholder is the usual one again"] = pg.get_attribute("#in", "placeholder") == "Спроси что-нибудь…"

    # ---------------------------------------------------------------- список журналов
    pg.click("#bJour")
    pg.wait_for_timeout(200)
    rows = pg.query_selector_all("#jList .jitem")
    r["journal list: «all works» first, then the works"] = (len(rows) == 4 and rows[0].query_selector(".ht").inner_text() == "Все работы"
                                                           and [x.query_selector(".ht").inner_text() for x in rows[1:]] == ["Кот-принц", "Лиса", "Работа от 3 дек"])
    meta = [x.query_selector(".hm").inner_text() for x in rows]
    r["what each row says: evaluations, when; progress answers for all works"] = (
        meta[0].startswith("2 разбора прогресса") and meta[1].startswith("2 оценки · сегодня") and meta[2].startswith("1 оценка · вчера")
        and meta[3].startswith("без оценок"))
    r["works have a small picture of the last snapshot, the untitled one an icon"] = (
        rows[1].query_selector("img.jthumb") is not None and rows[3].query_selector(".jicon") is not None)
    r["«my progress over all works» shown when some work has evaluations"] = pg.is_visible("#jAll")
    r["the «all works» journal can only be deleted"] = (not rows[0].query_selector("[data-act=edit]") and not rows[0].query_selector("[data-act=merge]")
                                                       and rows[0].query_selector("[data-act=del]") is not None)
    pg.screenshot(path=str(OUT / "ui_journals.png"))

    # переименовать
    rows[2].query_selector("[data-act=edit]").click()
    pg.wait_for_timeout(80)
    r["rename: the name turns into a field"] = pg.query_selector("#jList .jitem.renaming input") is not None
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(80)
    r["Esc cancels the rename and keeps the panel open"] = (pg.evaluate("document.querySelector('#jour').classList.contains('open')")
                                                           and not any(x[0] == "rename" for x in calls())
                                                           and rows[2].query_selector(".ht").inner_text() == "Лиса")
    rows[2].query_selector("[data-act=edit]").click()
    pg.wait_for_timeout(80)
    pg.fill("#jList .jitem.renaming input", "Лиса в снегу")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(150)
    r["Enter saves the new name"] = ["rename", "j2", "Лиса в снегу"] in calls() and rows[2].query_selector(".ht").inner_text() == "Лиса в снегу"

    # объединить
    rows[3].query_selector("[data-act=merge]").click()
    pg.wait_for_timeout(80)
    opts = pg.evaluate("[...document.querySelectorAll('.jmerge option')].map(o => o.value + ':' + o.textContent)")
    r["merge: choose where to move the evaluations (other works only)"] = (pg.is_visible(".jmerge")
                                                                          and opts == ["j1:Кот-принц · 2 оценки", "j2:Лиса в снегу · 1 оценка"])
    pg.select_option(".jmerge select", "j1")
    pg.click(".jmerge .btn.primary")
    pg.wait_for_timeout(250)
    r["merge moves this journal into the chosen one, the list refreshes"] = (
        ["merge", "j3", "j1"] in calls() and "перенесены в журнал «Кот-принц»" in pg.inner_text("#toast")
        and len(pg.query_selector_all("#jList .jitem")) == 3 and not pg.query_selector(".jmerge"))

    # открыть журнал из списка
    pg.query_selector_all("#jList .jitem")[1].click()
    pg.wait_for_timeout(250)
    r["click opens the journal with its evaluations and closes the panel"] = (
        ["open", "j1"] in calls() and not pg.evaluate("document.querySelector('#jour').classList.contains('open')")
        and pg.inner_text("#jName") == "Кот-принц" and pg.inner_text("#jMeta") == "2 оценки" and len(pg.query_selector_all(".msg")) == 6)
    prog_msg = pg.query_selector_all(".msg.user")[2]
    r["a saved progress question has no edit either"] = (not prog_msg.query_selector("[data-act=edit]")
                                                        and pg.query_selector_all(".msg.user")[0].query_selector("[data-act=edit]") is not None)
    r["roles on the saved evaluations"] = ("Строгий" in pg.query_selector_all(".msg.ai .who")[0].inner_text()
                                          and "Фанат" in pg.query_selector_all(".msg.ai .who")[1].inner_text())
    pg.click("#jTitle")
    pg.wait_for_timeout(200)
    cur = pg.query_selector("#jList .jitem.cur")
    r["the name in the strip opens the list, the open journal is marked"] = (cur is not None and cur.query_selector(".ht").inner_text() == "Кот-принц"
                                                                            and "открыт сейчас" in cur.query_selector(".hm").inner_text())
    cur.query_selector("[data-act=edit]").click()
    pg.fill("#jList .jitem.renaming input", "Котик на троне")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(150)
    r["renaming the open journal renames the strip too"] = pg.inner_text("#jName") == "Котик на троне"
    d = pg.query_selector("#jList .jitem.cur [data-act=del]")
    d.click()
    pg.wait_for_timeout(80)
    r["delete asks first"] = "armed" in (d.get_attribute("class") or "") and not any(x[0] == "delete" for x in calls())
    d.click()
    pg.wait_for_timeout(250)
    r["deleting the open journal returns to the questions"] = (["delete", "j1"] in calls() and not pg.is_visible("#jbar")
                                                              and "обводку" in pg.inner_text("#log") and pg.evaluate("S.space") == "chat")

    # ---------------------------------------------------------------- прогресс по всем работам
    pg.click("#jAll")
    pg.wait_for_timeout(300)
    r["«my progress over all works»: its own journal and the answer starts at once"] = (
        ["open_all"] in calls() and pg.inner_text("#jName") == "Все работы" and pg.inner_text("#jMeta") == "разборы по всем журналам"
        and pg.query_selector_all(".msg.user")[-1].inner_text().strip().endswith("📈 Мой прогресс по всем работам")
        and not pg.query_selector_all(".msg.user")[-1].query_selector(".thumbs") and pg.evaluate("S.busy") is True)
    r["in the «all works» journal the input asks about progress"] = pg.get_attribute("#in", "placeholder") == "Спроси про свой прогресс…"
    pg.evaluate("app.onDone('<p>Линия стала увереннее во всех работах.</p>', '', 20, null, {journal: {id: 'ja', work: 'Все работы', kind: 'progress_all', evals: 0}})")
    pg.wait_for_timeout(80)
    pg.screenshot(path=str(OUT / "ui_journal_all.png"))

    # ---------------------------------------------------------------- выйти из журнала другими путями
    pg.click("#bNew")
    pg.wait_for_timeout(200)
    r["new conversation leaves the journal"] = ["new_chat"] in calls() and not pg.is_visible("#jbar") and pg.evaluate("S.space") == "chat"
    pg.evaluate("window.__rate = {ok: true, switched: true, created: false, other: 'Кот-принц', chat: window.__kot}")
    pg.click("#bRate"); pg.wait_for_timeout(100)
    pg.click("#ratePop .rmode[data-mode=fan]"); pg.wait_for_timeout(300)
    r["another work: its own journal, and the toast says so"] = ("другая работа: оценка ляжет в её журнал «Кот-принц»" in pg.inner_text("#toast")
                                                                and pg.is_visible("#jbar"))
    pg.evaluate("app.onDone('<p>Ок.</p>', '', 22, null)")
    pg.click("#bHist"); pg.wait_for_timeout(200)
    pg.click("#hList .hitem"); pg.wait_for_timeout(250)
    r["opening a conversation from the history leaves the journal"] = (["history_open", "c1"] in calls() and not pg.is_visible("#jbar")
                                                                      and "обводку" in pg.inner_text("#log"))
    pg.evaluate("""window.__slowRate = window.pywebview.api.journal_for_rate;
      window.pywebview.api.journal_for_rate = async ids => { await new Promise(r => setTimeout(r, 1100)); return window.__slowRate(ids); };
      window.__rate = {ok: true, switched: false, chat: window.__chat};""")
    pg.click("#bRate"); pg.wait_for_timeout(100)
    pg.click("#ratePop .rmode[data-mode=soft]"); pg.wait_for_timeout(900)
    r["a slow lookup of the work says what is happening"] = "Узнаю, какая это работа" in pg.inner_text("#toast") and pg.is_visible("#toast")
    pg.wait_for_timeout(700)
    r["and the hint goes once the work is known"] = not pg.evaluate("document.querySelector('#toast').classList.contains('show')")
    pg.evaluate("app.onDone('<p>Ок.</p>', '', 26, null); window.pywebview.api.journal_for_rate = window.__slowRate")
    pg.evaluate("window.__rate = {ok: true, skip: true}")
    pg.click("#bRate"); pg.wait_for_timeout(100)
    pg.click("#ratePop .rmode[data-mode=soft]"); pg.wait_for_timeout(300)
    r["no journal for this program: the evaluation stays in the questions"] = not pg.is_visible("#jbar") and "обводку" in pg.inner_text("#log")
    pg.evaluate("app.onDone('<p>Ок.</p>', '', 24, null)")
    pg.click("#jour") if pg.is_visible("#jour") else None
    pg.evaluate("enterJournal(window.__kot)")
    pg.click("#bSet"); pg.wait_for_timeout(200)
    pg.select_option("#sProgram", "1c")
    pg.click("#sSave"); pg.wait_for_timeout(250)
    r["switching to 1С in the settings closes the journal"] = (["save", "1c"] in calls() and not pg.is_visible("#jbar")
                                                              and "обводку" in pg.inner_text("#log") and not pg.is_visible("#bJour"))
    pg.click("#bRate"); pg.wait_for_timeout(100)
    r["1С: the rate popup says nothing about journals"] = not pg.is_visible("#rateJour")
    pg.keyboard.press("Escape")
    pg.evaluate("app.setInfo({journals: true})")
    pg.click("#bJour"); pg.wait_for_timeout(200)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(80)
    r["Esc closes the journal list"] = not pg.evaluate("document.querySelector('#jour').classList.contains('open')")
    pg.evaluate("enterJournal(window.__all)")
    r["an empty «all works» journal explains itself"] = "Мой прогресс по всем работам" in pg.inner_text("#empty")
    pg.evaluate("leaveJournal(); enterJournal({space: 'journal', journal: %s, messages: []})" % json.dumps(J_NEW, ensure_ascii=False))
    r["an empty work journal explains itself"] = "Журнал работы «Кот-принц»" in pg.inner_text("#empty")

    # ---------------------------------------------------------------- темы: полоска и список
    pg.evaluate("enterJournal(window.__kot)")
    for theme in ("glass", "soft", "clay"):
        pg.evaluate(f"applyTheme('{theme}')")
        pg.wait_for_timeout(250)
        pg.screenshot(path=str(OUT / f"ui_journal_{theme}.png"))
        pg.click("#bJour"); pg.wait_for_timeout(250)
        pg.screenshot(path=str(OUT / f"ui_journals_{theme}.png"))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(80)
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
