import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
UI = Path(tempfile.gettempdir()) / "rep_ui"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 800})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto((UI / "index.html").as_uri())
    r = {}
    pg.evaluate("app.addUser('вопрос', []); app.startAi();")
    r["busy_button_is_stop"] = pg.evaluate("document.querySelector('#bSend').classList.contains('stop')")
    pg.evaluate("app.onChunk('Смотри.\\n\\n```svg\\n<svg viewBox=\"0 0 10 10\">')")
    r["drawing_hint"] = pg.evaluate("document.querySelector('.streaming').textContent")
    pg.evaluate("app.onChunk('<rect/></svg>\\n```\\nДальше ```overlay 1\\n<circle/>\\n``` конец')")
    r["done_hints"] = pg.evaluate("document.querySelector('.streaming').textContent")
    pg.evaluate("app.onDone('<p>ok</p>', 'Ответ обрезан')")
    r["after_done"] = pg.evaluate("[document.querySelector('.msg.ai .md').innerHTML, document.querySelector('.msg.ai .note').textContent, document.querySelector('#bSend').classList.contains('stop')]")
    pg.evaluate("window.S_last = true")
    # ошибка с повтором: подменяем pywebview api
    pg.evaluate("""window.pywebview = {api: {send: async () => ({ok:true}), stop: async()=>true}};
                   document.querySelector('#in').value='снова'; document.querySelector('#in').dispatchEvent(new Event('input'));""")
    pg.evaluate("document.querySelector('#bSend').click()")
    pg.wait_for_timeout(100)
    pg.evaluate("app.onError('Ошибка 429. Слишком много запросов.', true)")
    r["error_box"] = pg.evaluate("[...document.querySelectorAll('.err')].map(e=>e.textContent)")
    r["retry_button"] = pg.evaluate("!!document.querySelector('.err button')")
    pg.evaluate("document.querySelector('.err button').click()")
    pg.wait_for_timeout(100)
    r["retry_restarts_typing"] = pg.evaluate("!!document.querySelector('.msg.ai:last-child .typing')")
    pg.evaluate("app.onStopped()")
    r["stopped_note"] = pg.evaluate("document.querySelector('.msg.ai:last-child .note').textContent")
    r["empty_send_disabled"] = pg.evaluate("document.querySelector('#bSend').disabled")
    r["enter_sends"] = None
    pg.fill('#in', 'привет'); pg.press('#in', 'Enter')
    pg.wait_for_timeout(100)
    r["enter_sends"] = pg.evaluate("[...document.querySelectorAll('.msg.user .bubble')].map(e=>e.textContent).slice(-1)[0]")
    pg.evaluate("app.onDone('<p>ответ</p>','')")
    pg.press('#in', 'Shift+Enter')
    r["shift_enter_newline"] = pg.evaluate("document.querySelector('#in').value === '\\n'")
    pg.evaluate("app.setInfo({hotkey_display:'Ctrl+Alt+Q', hotkey_error:''})")
    r["hint_hotkey"] = pg.evaluate("document.querySelector('#hint').textContent")
    pg.evaluate("app.setInfo({hotkey_error:'Сочетание занято'})")
    r["hint_warn"] = pg.evaluate("document.querySelector('#hint').className + ' / ' + document.querySelector('#hint').textContent")
    # подсказка-тост не наезжает на нижнюю панель, даже когда та выросла от вложения
    pg.evaluate("app.addAttachment({id:'t1', url:'', w:10, h:10, label:'x'}, true); toast('проверка')")
    r["toast_above_composer"] = pg.evaluate(
        "document.querySelector('#toast').getBoundingClientRect().bottom <= document.querySelector('.composer').getBoundingClientRect().top")
    # тема перекрашивает и системный заголовок окна, без лишних повторов
    pg.evaluate("""window.__chrome = []; window.pywebview.api.theme_chrome = async t => { window.__chrome.push(t); return true; };
        applyTheme.last = undefined; applyTheme('glass'); applyTheme('glass'); applyTheme('soft'); applyTheme('nope');""")
    pg.wait_for_timeout(50)
    r["title_bar_follows_theme"] = pg.evaluate("window.__chrome.join(',')") == "glass,soft,classic"
    r["unknown_theme_is_classic"] = pg.evaluate("document.documentElement.dataset.theme === undefined")
    # пошаговый показ: карточка «сделай и нажми F9», F9 сразу отправляет снимок, кнопка «Дальше»
    CARD = "<div class=\"ainext\" data-next=\"Открой меню File\"><p class=\"nextdo\"><b>Открой меню File</b></p><p class=\"nexthint\">Когда сделаешь, нажми F9 или «Дальше»: покажу следующий шаг.</p><button type=\"button\" class=\"onscreen nextbtn\">Дальше</button></div>"
    pg.evaluate("""window.__sent = []; window.__snaps = 0;
        window.pywebview = {api: {send: async (t, ids) => { window.__sent.push([t, ids]); return {ok: true}; }, stop: async () => true,
            snap: async () => { window.__snaps++; return {id: 'snap2', url: '', w: 10, h: 10, label: 'окно'}; }}};
        app.setInfo({hotkey_display: 'F9'});""")
    pg.fill('#in', '')
    pg.evaluate("t => { app.startAi(); app.onDone('<p>Шаги</p>' + t, ''); }", CARD)
    r["step_card_hint"] = "F9" in pg.inner_text(".ainext:not(.old) .nexthint")
    pg.evaluate("app.nextShot({id: 'snap1', url: '', w: 10, h: 10, label: 'окно'}, 'Открой меню File')")
    pg.wait_for_timeout(150)
    r["step_f9_sends_next"] = pg.evaluate("window.__sent.length === 1 && window.__sent[0][0].includes('Открой меню File') && window.__sent[0][1].includes('snap1')")
    r["step_old_card_closed"] = pg.evaluate("document.querySelector('.ainext').classList.contains('old')")
    pg.evaluate("t => app.onDone('<p>Дальше Export</p>' + t, '')", CARD)
    pg.click(".ainext:not(.old) .nextbtn")
    pg.wait_for_timeout(150)
    r["step_button_snaps_and_sends"] = pg.evaluate("window.__snaps === 1 && window.__sent.length === 2 && window.__sent[1][1][0] === 'snap2'")
    pg.evaluate("t => app.onDone('<p>ещё</p>' + t, '')", CARD)
    pg.fill('#in', 'свой вопрос')
    pg.evaluate("app.nextShot({id: 'snap3', url: '', w: 10, h: 10, label: 'окно'}, 'Открой меню File')")
    pg.wait_for_timeout(100)
    r["step_f9_with_typed_text_only_attaches"] = pg.evaluate("window.__sent.length === 2 && document.querySelectorAll('#atts .att').length >= 1")
    pg.fill('#in', '')
    # обновление: полоска внизу, «что нового», подтверждение, ход и ошибка
    pg.evaluate("""window.__upd = []; Object.assign(window.pywebview.api, {
        update_install: async () => { window.__upd.push('install'); return {ok: true}; },
        update_check: async () => ({available: true, version: '1.0.1', current: '1.0.0', notes: ['раз', 'два']})});
        app.updateAvailable({available: true, version: '1.0.1', current: '1.0.0', notes: ['раз', 'два']});""")
    r["update_chip_shown"] = pg.evaluate("document.querySelector('#uchip').classList.contains('show') && document.querySelector('#uText').textContent.includes('1.0.1')")
    pg.click("#uNotes")
    r["update_notes_in_chat"] = pg.evaluate("[...document.querySelectorAll('.msg.ai:last-child li')].map(e => e.textContent).join(',')") == "раз,два"
    pg.click("#uGo")
    r["update_asks_first"] = pg.evaluate("window.__upd.length === 0 && document.querySelector('#uText').textContent.includes('разговор продолжится')")
    pg.evaluate("S.info.history = false; U.confirm = false;")
    pg.click("#uGo")
    r["update_warns_when_history_is_off"] = pg.evaluate("window.__upd.length === 0 && document.querySelector('#uText').textContent.includes('не сохранится')")
    pg.click("#uGo")
    pg.wait_for_timeout(100)
    r["update_install_called"] = pg.evaluate("window.__upd.join(',') === 'install'")
    pg.evaluate("app.updateProgress({stage: 'download', done: 50, total: 200})")
    r["update_progress_percent"] = pg.evaluate("document.querySelector('#uText').textContent.includes('25%') && document.querySelector('#uGo').hidden")
    pg.evaluate("app.updateError('Не получилось скачать обновление.')")
    r["update_error_retry"] = pg.evaluate("document.querySelector('#uGo').textContent === 'Ещё раз' && !document.querySelector('#uGo').hidden")
    pg.click("#uLater")
    r["update_chip_hidden"] = pg.evaluate("!document.querySelector('#uchip').classList.contains('show')")
    for k, v in r.items():
        ok = v is True or (v not in (False, None, "") and not isinstance(v, bool))
        print(("OK   " if ok else "FAIL ") + f"{k}: {v}")
    print("page errors:", errs or "none")
    b.close()
import sys  # noqa: E402
sys.exit(1 if errs or any(v is False or v in (None, "") for v in r.values()) else 0)
