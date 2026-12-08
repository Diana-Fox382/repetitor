"""Интерфейс: правка, удаление, ответ заново, озвучка и копирование сообщений, своя шапка окна.
Запуск после preview.py (он кладёт интерфейс во временную папку): python tests/ui_actions.py"""
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

UI = Path(tempfile.gettempdir()) / "rep_ui"
FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


MOCK = """
window.__calls = []; window.__turn = 0;
const rec = (n, ...a) => { window.__calls.push([n, ...a]); };
window.pywebview = {api: {
  send: async (t, ids, review) => { rec('send', t, ids, review); return {ok: true, turn: ++window.__turn}; },
  edit: async (from, t, ids, review) => { rec('edit', from, t, ids, review); return {ok: true, turn: ++window.__turn}; },
  snap: async () => { rec('snap'); return {id: 'snapR', url: '', w: 5, h: 5, label: 'окно'}; },
  regenerate: async id => { rec('regenerate', id); return {ok: true}; },
  forget: async ids => { rec('forget', ids); return {ok: true, removed: ids.length}; },
  speak_turn: async id => { rec('speak', id); return {ok: true}; },
  stop: async () => { rec('stop'); return true; },
  new_chat: async () => { rec('new_chat'); return true; },
  add_image: async (d, l) => { rec('add_image', l); return {id: 'p1', url: '', w: 5, h: 5, label: l}; },
  win_drag: async () => { rec('win_drag'); return {ok: true, max: false}; },
  win_resize: async e => { rec('win_resize', e); return {ok: true}; },
  win_max: async () => { rec('win_max'); window.__max = !window.__max; return {max: window.__max}; },
  win_min: async () => { rec('win_min'); return true; },
  win_close: async () => { rec('win_close'); return true; },
  set_review: async m => { rec('set_review', m); return {ok: true, review_mode: m}; },
  theme_chrome: async () => true,
  get_settings: async () => ({api_format: 'openai', hotkey: 'F9', theme: 'classic', voice_enabled: true, voice_hotkey: 'F10',
    voice_reply: 'short', voice_auto_send: true, window_frame: 'system', mic_silence_ms: 1500, friendly: true, files: {models: [], indexes: []},
    voice: {state: 'ready', can_speak: true, can_listen: true}}),
}};
"""
calls = lambda pg, name=None: pg.evaluate("n => window.__calls.filter(c => !n || c[0] === n)", name)


def answer(pg, html, turn):
    pg.evaluate("([h, t]) => { window.__turn = Math.max(window.__turn, t); app.onDone(h, '', t); }", [html, turn])
    pg.wait_for_timeout(30)


def ask(pg, text):
    pg.fill("#in", text)
    pg.press("#in", "Enter")
    pg.wait_for_timeout(60)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 800})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate(MOCK)
    pg.evaluate("app.setInfo({hotkey_display: 'F9', default_question: 'Что на экране?'})")

    # ---- два обмена репликами: у сообщений появляются номера и кнопки
    ask(pg, "как экспортировать")
    check("user message gets its turn", pg.evaluate("document.querySelector('.msg.user').dataset.turn") == "1")
    answer(pg, "<p>File, Export.</p><figure class='annot'><svg></svg></figure><button class='onscreen'>Показать</button>", 2)
    check("answer gets its turn", pg.evaluate("document.querySelector('.msg.ai').dataset.turn") == "2")
    check("answer actions", pg.evaluate("[...document.querySelectorAll('.msg.ai .act')].map(b => b.dataset.act).join(',')") == "copy,regen,speak,check,del")
    check("user actions", pg.evaluate("[...document.querySelectorAll('.msg.user .act')].map(b => b.dataset.act).join(',')") == "edit,del")
    check("speak hidden without voice", not pg.is_visible(".msg.ai .act[data-act=speak]"))
    ask(pg, "а в пнг с прозрачным фоном")
    answer(pg, "<p>Use Artboards.</p>", 4)
    check("only the last pair is marked last", pg.evaluate(
        "[...document.querySelectorAll('.msg')].map(m => m.classList.contains('last') ? 1 : 0).join('')") == "0011")
    check("actions of the last pair visible", pg.is_visible(".msg.last .act[data-act=edit]") and pg.is_visible(".msg.ai.last .act[data-act=regen]"))
    pg.wait_for_timeout(250)  # кнопки гаснут плавно
    check("actions of older messages hidden until hover", not pg.is_visible(".msg.user:not(.last) .act[data-act=edit]"))
    pg.hover(".msg.user:not(.last) .bubble")
    pg.wait_for_timeout(50)
    check("hover shows actions", pg.is_visible(".msg.user:not(.last) .act[data-act=edit]"))

    # ---- правка последнего вопроса: ответ ниже заменяется новым
    pg.click(".msg.user.last .act[data-act=edit]")
    check("edit box opens with the text", pg.input_value(".editbox textarea") == "а в пнг с прозрачным фоном")
    check("bubble hidden while editing", not pg.is_visible(".msg.user.editing .bubble"))
    check("no warning for the last question", pg.query_selector(".editbox .enote") is None)
    pg.fill(".editbox textarea", "а в PNG с прозрачным фоном")
    pg.press(".editbox textarea", "Enter")
    pg.wait_for_timeout(80)
    e = calls(pg, "edit")
    check("edit sends from its own turn", e and e[-1][1] == 3 and e[-1][2] == "а в PNG с прозрачным фоном", str(e))
    check("old answer replaced by typing", pg.evaluate(
        "document.querySelectorAll('.msg.ai').length === 2 && !!document.querySelector('.msg.ai:last-child .typing')"))
    check("bubble shows new text", pg.inner_text(".msg.user.last .bubble") == "а в PNG с прозрачным фоном")
    check("edited message gets new turn", pg.evaluate("document.querySelector('.msg.user.last').dataset.turn") == "5")
    answer(pg, "<p>File, Export, Export As, PNG.</p>", 6)

    # ---- правка старого вопроса: предупреждение, Esc отменяет
    pg.hover(".msg.user:not(.last) .bubble")
    pg.click(".msg.user:not(.last) .act[data-act=edit]")
    check("warning when later messages will go", pg.is_visible(".editbox .enote"))
    pg.press(".editbox textarea", "Escape")
    check("Esc cancels edit", pg.query_selector(".editbox") is None and pg.is_visible(".msg.user:not(.last) .bubble"))

    # ---- правка, пока идёт ответ: сначала остановка, потом поле правки
    ask(pg, "голос отправил рано")
    check("busy", pg.evaluate("document.querySelector('#bSend').classList.contains('stop')"))
    pg.click(".msg.user.last .act[data-act=edit]")
    check("edit while answering stops the answer", len(calls(pg, "stop")) == 1 and pg.query_selector(".editbox") is None)
    pg.evaluate("app.onStopped()")
    pg.wait_for_timeout(80)
    check("edit opens after the stop", pg.input_value(".editbox textarea") == "голос отправил рано")
    pg.fill(".editbox textarea", "голос отправил рано, а я хотела спросить про слои")
    pg.click(".editbox .esend")
    pg.wait_for_timeout(80)
    e = calls(pg, "edit")[-1]
    check("edit after stop keeps turn point", e[1] == 7 and "про слои" in e[2], str(e))
    answer(pg, "<p>Про слои.</p>", 9)

    # ---- ответить заново: последний без вопросов, старый после второго нажатия
    n_ai = pg.evaluate("document.querySelectorAll('.msg.ai').length")
    pg.click(".msg.ai.last .act[data-act=regen]")
    pg.wait_for_timeout(60)
    check("regenerate last answer at once", calls(pg, "regenerate")[-1][1] == 9)
    check("regenerate reuses the message", pg.evaluate("document.querySelectorAll('.msg.ai').length") == n_ai
          and pg.evaluate("!!document.querySelector('.msg.ai:last-child .typing') && !document.querySelector('.msg.ai:last-child').dataset.turn"))
    pg.evaluate("app.onError('Ошибка 503.', true)")
    pg.click(".err button")
    pg.wait_for_timeout(60)
    s = calls(pg, "send")[-1]
    check("retry after failed regenerate asks the same question", "про слои" in s[1], str(s))
    answer(pg, "<p>Слои: окно Layers.</p>", 11)
    first_ai = ".msg.ai:not(.last)"
    pg.hover(first_ai + " .body")
    pg.click(first_ai + " .act[data-act=regen] >> nth=0")
    check("older regenerate asks first", len(calls(pg, "regenerate")) == 1)
    pg.click(".act.armed")
    pg.wait_for_timeout(60)
    check("older regenerate removes below", calls(pg, "regenerate")[-1][1] == 2
          and pg.evaluate("document.querySelectorAll('.msg').length") == 2)
    answer(pg, "<p>Новый ответ на первый вопрос.</p>", 12)

    # ---- озвучить и скопировать
    pg.evaluate("app.setVoice({state: 'ready', can_speak: true, can_listen: true}); app.setInfo({voice_enabled: true})")
    check("speak visible with voice", pg.is_visible(".msg.ai.last .act[data-act=speak]"))
    pg.click(".msg.ai.last .act[data-act=speak]")
    pg.wait_for_timeout(40)
    check("speak calls program", calls(pg, "speak")[-1][1] == 12)
    answer_html = "<p>Шаг <b>один</b>.</p><ul><li>раз</li><li>два</li></ul><figure class='annot'><svg><text>метка</text></svg></figure><div class='aiscript'><b>скрипт</b></div>"
    ask(pg, "покажи шаги")
    answer(pg, answer_html, 14)
    pg.evaluate("window.__copied = null; navigator.clipboard.writeText = async t => { window.__copied = t; }")
    pg.click(".msg.ai.last .act[data-act=copy]")
    pg.wait_for_timeout(60)
    copied = pg.evaluate("window.__copied") or ""
    check("copy takes plain answer text", "Шаг один." in copied and "раз" in copied and "метка" not in copied and "скрипт" not in copied, repr(copied))

    # ---- удалить: ответ после второго нажатия, вопрос вместе с ответом
    before = pg.evaluate("document.querySelectorAll('.msg').length")
    pg.click(".msg.ai.last .act[data-act=del]")
    check("delete asks first", not calls(pg, "forget") and pg.evaluate("document.querySelectorAll('.msg').length") == before)
    pg.click(".msg.ai.last .act.armed")
    pg.wait_for_timeout(60)
    check("delete answer forgets its turn", calls(pg, "forget")[-1][1] == [14]
          and pg.evaluate("document.querySelectorAll('.msg').length") == before - 1)
    pg.click(".msg.user.last .act[data-act=del]")
    pg.click(".msg.user.last .act.armed")
    pg.wait_for_timeout(60)
    check("delete question forgets it", calls(pg, "forget")[-1][1] == [13])
    pg.hover(".msg.user .bubble")
    pg.click(".msg.user .act[data-act=del]")
    pg.click(".msg.user .act.armed")
    pg.wait_for_timeout(60)
    check("delete question with its answer", calls(pg, "forget")[-1][1] == [1, 12], str(calls(pg, "forget")[-1]))
    check("empty screen comes back", pg.is_visible("#empty"))

    # ---- правка вопроса с картинкой: картинку можно убрать и вставить новую
    pg.evaluate("app.addAttachment({id: 'img1', url: '', w: 5, h: 5, label: 'окно'}, true)")
    ask(pg, "что не так")
    answer(pg, "<p>Всё так.</p>", 16)
    pg.click(".msg.user.last .act[data-act=edit]")
    check("edit shows the picture", pg.evaluate("document.querySelectorAll('.editbox .att').length") == 1)
    pg.click(".editbox .att button")
    pg.evaluate("""() => { const dt = new DataTransfer(); dt.items.add(new File([new Uint8Array([137, 80, 78, 71])], 'a.png', {type: 'image/png'}));
        document.querySelector('.editbox textarea').dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true})); }""")
    pg.wait_for_timeout(120)
    check("pasted picture goes to the edit", pg.evaluate("document.querySelectorAll('.editbox .att').length") == 1
          and pg.evaluate("document.querySelectorAll('#atts .att').length") == 0)
    pg.press(".editbox textarea", "Enter")
    pg.wait_for_timeout(60)
    check("edit sends the new picture", calls(pg, "edit")[-1][3] == ["p1"], str(calls(pg, "edit")[-1]))
    check("thumbs follow the edit", pg.evaluate("document.querySelectorAll('.msg.user.last .thumbs img').length") == 1)
    answer(pg, "<p>ок</p>", 18)

    # ---- новый разговор сбрасывает правку
    pg.click(".msg.user.last .act[data-act=edit]")
    pg.click("#bNew")
    pg.wait_for_timeout(60)
    check("new chat closes edit", pg.query_selector(".editbox") is None and pg.is_visible("#empty"))

    # ---- «Оценить работу»: выбор режима, снимок, режим уходит в программу
    pg.click("#bRate")
    check("review picker opens", pg.is_visible("#ratePop") and pg.evaluate("document.querySelector('#bRate').classList.contains('on')"))
    check("review modes described for Illustrator", "с чего начать правку" in pg.inner_text("#ratePop .rmode[data-mode=strict] span"))
    check("picker says it will take a snapshot", "сниму окно" in pg.inner_text("#rateHint"))
    pg.keyboard.press("Escape")
    check("Esc closes the picker", not pg.is_visible("#ratePop"))
    pg.click("#bRate")
    pg.mouse.click(240, 300)
    check("click outside closes the picker", not pg.is_visible("#ratePop"))
    pg.evaluate("app.setInfo({gender: 'female'})")
    pg.click("#bRate")
    check("feminine role names when the tutor speaks as a woman",
          pg.inner_text("#ratePop .rmode[data-mode=strict] b") == "Строгая учительница"
          and pg.inner_text("#ratePop .rmode[data-mode=fan] b") == "Фанатка")
    pg.keyboard.press("Escape")
    pg.evaluate("app.setInfo({gender: 'none'})")
    pg.click("#bRate")
    check("usual role names otherwise", pg.inner_text("#ratePop .rmode[data-mode=strict] b") == "Строгий учитель")
    pg.keyboard.press("Escape")
    pg.fill("#in", "брови")
    pg.click("#bRate")
    pg.click("#ratePop .rmode[data-mode=fan]")
    pg.wait_for_timeout(120)
    snd = calls(pg, "send")[-1]
    check("review takes a snapshot first", len(calls(pg, "snap")) == 1 and snd[2] == ["snapR"], str(snd))
    check("review sends the mode", snd[3] == "fan" and snd[1] == "Оцени мою работу. Особенно посмотри: брови", str(snd))
    check("picker closes, field cleared", not pg.is_visible("#ratePop") and pg.input_value("#in") == "")
    check("chosen persona stands on the button", pg.evaluate("document.querySelector('#bRate').classList.contains('standing')")
          and pg.inner_text("#bRate .remo") == "🤩" and "Фанат" in pg.get_attribute("#bRate", "title")
          and calls(pg, "set_review")[-1][1] == "fan")
    check("no big bar for the persona", pg.query_selector("#pchip") is None)
    check("question shows who answers", pg.evaluate("document.querySelector('.msg.user.last').dataset.badge") == "🤩 Фанат")
    check("answer header shows who answers", "Фанат" in pg.inner_text(".msg.ai:last-child .who"))
    answer(pg, "<p>Восторг!</p>", 20)
    ask(pg, "как лучше, с бликом или без?")
    check("standing persona answers the next question", calls(pg, "send")[-1][3] == "fan", str(calls(pg, "send")[-1]))
    answer(pg, "<p>С бликом сильнее.</p>", 22)
    pg.hover("#bRate")
    check("tiny cross on hover", pg.is_visible("#bRate .roff"))
    pg.click("#bRate .roff")
    check("persona removed by the cross", not pg.evaluate("document.querySelector('#bRate').classList.contains('standing')")
          and calls(pg, "set_review")[-1][1] is None and not pg.is_visible("#ratePop"))
    ask(pg, "а теперь?")
    check("after removing, a normal question", calls(pg, "send")[-1][3] is None
          and pg.evaluate("document.querySelector('.msg.user.last').dataset.badge") is None)
    answer(pg, "<p>ок</p>", 24)
    pg.click("#bRate")
    check("last mode remembered", pg.evaluate("document.querySelector('#ratePop .rmode.last').dataset.mode") == "fan")
    pg.keyboard.press("Escape")
    pg.evaluate("app.addAttachment({id: 'att9', url: '', w: 5, h: 5, label: 'картинка'}, true)")
    pg.click("#bRate")
    check("picker says it will use the attached picture", "прикреплённую" in pg.inner_text("#rateHint"))
    pg.click("#ratePop .rmode[data-mode=strict]")
    pg.wait_for_timeout(120)
    snd = calls(pg, "send")[-1]
    check("attached picture used, no new snapshot", len(calls(pg, "snap")) == 1 and snd[2] == ["att9"] and snd[3] == "strict", str(snd))
    answer(pg, "<p>Разбор.</p>", 26)
    pg.click(".msg.user.last .act[data-act=edit]")
    pg.fill(".editbox textarea", "🧐 Оцени мою работу (режим «Строгий учитель»). Особенно посмотри: руки")
    pg.press(".editbox textarea", "Enter")
    pg.wait_for_timeout(80)
    check("edit keeps the review mode", calls(pg, "edit")[-1][4] == "strict", str(calls(pg, "edit")[-1]))
    answer(pg, "<p>Руки.</p>", 28)
    pg.click(".msg.ai.last .act[data-act=regen]")
    pg.wait_for_timeout(60)
    pg.evaluate("app.onError('Ошибка 503.', true)")
    pg.click(".err button")
    pg.wait_for_timeout(80)
    check("retry after regenerate keeps the review mode", calls(pg, "send")[-1][3] == "strict", str(calls(pg, "send")[-1]))
    answer(pg, "<p>ок</p>", 30)
    n_set = len(calls(pg, "set_review"))
    pg.evaluate("app.setInfo({review_mode: 'loving'})")
    check("persona restored at start without saving again", pg.inner_text("#bRate .remo") == "💗"
          and len(calls(pg, "set_review")) == n_set)
    pg.click("#bRate")
    check("picker says who answers and offers to remove", "Любящий учитель" in pg.inner_text("#rateHint") and pg.is_visible("#rateOff"))
    pg.click("#rateOff")
    check("removed from the picker", not pg.is_visible("#ratePop") and pg.inner_text("#bRate .remo") == ""
          and calls(pg, "set_review")[-1][1] is None)
    pg.evaluate("app.startAi()")
    pg.click("#bRate")
    check("no picker while answering", not pg.is_visible("#ratePop"))
    pg.evaluate("app.onStopped()")
    pg.evaluate("app.setInfo({program: '1c'})")
    pg.click("#bRate")
    check("review modes described for 1C", "пропущено" in pg.inner_text("#ratePop .rmode[data-mode=strict] span"))
    pg.keyboard.press("Escape")
    pg.evaluate("app.setInfo({program: 'illustrator'})")

    # ---- своя шапка окна
    check("window buttons hidden with system frame", not pg.is_visible("#wctl"))
    pg.mouse.move(200, 20); pg.mouse.down(); pg.mouse.move(260, 40, steps=4); pg.mouse.up()
    pg.wait_for_timeout(40)
    check("no drag with system frame", not calls(pg, "win_drag"))
    pg.evaluate("app.setInfo({frameless: true, maxed: false})")
    check("window buttons shown", pg.is_visible("#wMin") and pg.is_visible("#wMax") and pg.is_visible("#wClose"))
    check("resize edges on", pg.is_visible(".rz[data-edge=se]"))
    pg.mouse.move(120, 22); pg.mouse.down(); pg.mouse.up()
    pg.wait_for_timeout(40)
    check("plain click on title bar does not drag", not calls(pg, "win_drag"))
    pg.mouse.move(120, 22); pg.mouse.down(); pg.mouse.move(180, 60, steps=5); pg.mouse.up()
    pg.wait_for_timeout(60)
    check("drag title bar", len(calls(pg, "win_drag")) == 1)
    box = pg.query_selector("#bSet").bounding_box()
    pg.mouse.move(box["x"] + 5, box["y"] + 5); pg.mouse.down(); pg.mouse.move(box["x"] + 60, box["y"] + 40, steps=4); pg.mouse.up()
    pg.wait_for_timeout(40)
    check("buttons in title bar do not drag", len(calls(pg, "win_drag")) == 1)
    pg.evaluate("document.querySelector('#set').classList.remove('open')")
    pg.dblclick(".brand")
    pg.wait_for_timeout(60)
    check("double click maximizes", len(calls(pg, "win_max")) == 1 and pg.evaluate("document.body.classList.contains('maxed')"))
    check("no resize edges when maximized", not pg.is_visible(".rz[data-edge=se]"))
    check("restore icon", pg.get_attribute("#wMax", "title") == "Вернуть прежний размер")
    pg.click("#wMax")
    pg.wait_for_timeout(40)
    check("restore by button", not pg.evaluate("document.body.classList.contains('maxed')"))
    pg.click("#wMin"); pg.click("#wClose")
    pg.wait_for_timeout(40)
    check("minimize and close", len(calls(pg, "win_min")) == 1 and len(calls(pg, "win_close")) == 1)
    pg.dispatch_event(".rz[data-edge=se]", "mousedown", {"button": 0})
    pg.dispatch_event(".rz[data-edge=w]", "mousedown", {"button": 0})
    pg.wait_for_timeout(40)
    check("resize edges", [c[1] for c in calls(pg, "win_resize")] == ["se", "w"])
    pg.set_viewport_size({"width": 380, "height": 700})
    pg.wait_for_timeout(50)
    fits = pg.evaluate("""(() => { const t = document.querySelector('.top'); const c = document.querySelector('#wClose').getBoundingClientRect();
        return t.scrollWidth <= t.clientWidth + 1 && c.right <= innerWidth; })()""")
    check("title bar fits at the smallest width", fits)

    # ---- настройки: рамка окна и пауза перед отправкой
    pg.set_viewport_size({"width": 480, "height": 800})
    pg.click("#bSet")
    pg.wait_for_timeout(100)
    check("title bar stays above the settings", pg.evaluate(
        "(() => { const r = document.querySelector('.brand').getBoundingClientRect(); return !!document.elementFromPoint(r.left + 4, r.top + r.height / 2).closest('.top'); })()"))
    check("frame setting shown", pg.input_value("#sFrame") == "system")
    check("custom silence kept", pg.input_value("#vSilence") == "1500")
    fd = pg.evaluate("formData()")
    check("form sends frame and silence", fd.get("window_frame") == "system" and fd.get("mic_silence_ms") == 1500, str(fd))
    check("warm mode setting shown and sent", pg.is_checked("#sFriendly") and fd.get("friendly") is True)
    pg.uncheck("#sFriendly")
    check("warm mode can be switched off", pg.evaluate("formData()").get("friendly") is False)
    check("gender setting: auto, the hint tells the current gender", pg.input_value("#vGender") == "auto"
          and "мужской род" in pg.inner_text("#vGenderHint"), pg.inner_text("#vGenderHint"))
    pg.select_option("#vEngine", "fish")
    check("for Fish Audio the hint asks to choose", "Fish Audio" in pg.inner_text("#vGenderHint"))
    pg.select_option("#vGender", "male")
    fd = pg.evaluate("formData()")
    check("gender and animation sent", fd.get("voice_gender") == "male" and fd.get("marks_animation") == "live", str(fd))
    check("animation choice: live, calm, off", pg.evaluate(
        "[...document.querySelectorAll('#sAnim option')].map(o => o.value).join()") == "live,calm,off")
    pg.select_option("#sAnim", "calm")
    check("calm animation sent", pg.evaluate("formData()").get("marks_animation") == "calm")
    pg.select_option("#sAnim", "off")
    check("animation can be switched off", pg.evaluate("formData()").get("marks_animation") == "off")
    pg.click("#bSet")
    pg.wait_for_timeout(50)
    check("settings button closes settings", not pg.evaluate("document.querySelector('#set').classList.contains('open')"))

    print("page errors:", errs or "none")
    b.close()
print("fails:", len(FAILS), FAILS if FAILS else "")
import sys  # noqa: E402
sys.exit(1 if FAILS else 0)
