"""Интерфейс пометок поверх экрана: кнопка под картинкой, плашка «Убрать», настройка."""
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_marks"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

FIG = ('<p>Смотри:</p><figure class="annot" data-screen="k1"><svg viewBox="0 0 100 60">'
       '<rect width="100" height="60" fill="#333"/><g class="marks"><circle cx="50" cy="30" r="10" '
       'stroke="#ff3b6b" fill="none"/></g></svg></figure>'
       '<figure class="annot"><svg viewBox="0 0 10 10"></svg></figure>')

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 800})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("""window.CALLS = [];
      window.pywebview = {api: {
        show_marks: async k => { CALLS.push(['show', k]); return k === 'k1' ? {ok: true, seconds: 1} : {error: 'нет'}; },
        hide_marks: async () => { CALLS.push(['hide']); return true; },
        get_settings: async () => ({screen_marks: false, voice: {state: 'off'}, files: {models: [], indexes: []}}),
      }};""")
    pg.evaluate("app.addUser('где кнопка?', []); app.startAi();")
    pg.evaluate("h => app.onDone(h, '')", FIG)
    btns = pg.query_selector_all("#log .onscreen")
    r["one button, only for the window snapshot"] = len(btns) == 1
    r["chip hidden at first"] = not pg.evaluate("document.querySelector('#mchip').classList.contains('show')")
    pg.evaluate("app.marksShown('k1', 30)")
    r["chip shown after auto show"] = pg.evaluate("document.querySelector('#mchip').classList.contains('show')")
    pg.screenshot(path=str(OUT / "ui_marks.png"))
    pg.click("#mHide")
    pg.wait_for_timeout(50)
    r["Убрать hides chip and calls hide_marks"] = (not pg.evaluate("document.querySelector('#mchip').classList.contains('show')")
                                                   and pg.evaluate("CALLS").count(["hide"]) == 1)
    pg.click(".onscreen")
    pg.wait_for_timeout(50)
    r["button shows marks again"] = ["show", "k1"] in pg.evaluate("CALLS") and pg.evaluate(
        "document.querySelector('#mchip').classList.contains('show')")
    r["button does not open the picture viewer"] = not pg.evaluate("document.querySelector('#lb').classList.contains('open')")
    pg.wait_for_timeout(1700)
    r["chip disappears after the given seconds"] = not pg.evaluate("document.querySelector('#mchip').classList.contains('show')")
    pg.evaluate("app.marksShown('k1', 0)")
    pg.wait_for_timeout(300)
    r["0 seconds: stays until removed"] = pg.evaluate("document.querySelector('#mchip').classList.contains('show')")
    pg.evaluate("app.marksShown(false)")
    pg.click("#bSet")
    pg.wait_for_timeout(100)
    r["setting checkbox reflects config"] = pg.evaluate("document.querySelector('#sMarks').checked") is False
    r["setting goes into the form"] = pg.evaluate("(()=>{document.querySelector('#sMarks').checked=true; return formData().screen_marks})()") is True

    # живые пометки в чате: по номерам пунктов, линии прорисовываются, номера выскакивают
    LIVE = ('<figure class="annot" data-screen="k1"><svg viewBox="0 0 1280 720"><rect width="1280" height="720" fill="#333"/>'
            '<g class="marks"><g data-n="2"><rect id="r2" x="700" y="300" width="240" height="40" fill="#ff3b6b" '
            'fill-opacity="0.15" stroke="#ff3b6b" stroke-width="3"/><path id="arrow" d="M 500 420 L 690 330" '
            'stroke="#ff3b6b" stroke-width="4" fill="none"/><path id="head" d="M 690 330 L 670 332 L 680 348 Z" '
            'fill="#ff3b6b"/><circle id="b2" cx="960" cy="300" r="16" fill="#ff3b6b"/><text id="t2" x="960" y="306" '
            'font-size="18" fill="#fff" text-anchor="middle">2</text></g><g data-n="1"><circle id="c1" cx="160" '
            'cy="180" r="26" fill="none" stroke="#ff3b6b" stroke-width="4"/><text id="lbl" x="200" y="240" '
            'font-size="24" fill="#ff3b6b" transform="rotate(-10 200 240)">кисть</text></g>'
            '<line id="dash" x1="100" y1="650" x2="600" y2="200" stroke="#3b82f6" stroke-width="3" '
            'stroke-dasharray="10 6"/></g></svg></figure>')
    pg.evaluate("S.info.marks_animation = 'live'")
    pg.evaluate("app.addUser('а так?', []); app.startAi();")
    pg.evaluate("h => app.onDone(h, '')", LIVE)
    q = "id => { const e = document.querySelector('.msg:last-child #' + id) || [...document.querySelectorAll('#' + id)].pop();" \
        " return {cls: e.getAttribute('class') || '', t: parseFloat(e.style.getPropertyValue('--t')) || 0, dash: e.style.strokeDasharray}; }"
    st = {i: pg.evaluate(q, i) for i in ("c1", "r2", "arrow", "head", "b2", "t2", "lbl", "dash")}
    r["live chat: outlines are drawn, the badge pops, the dashed line runs"] = (
        "lm-draw" in st["c1"]["cls"] and "lm-draw" in st["r2"]["cls"] and "lm-pop" in st["b2"]["cls"]
        and "lm-pop" in st["t2"]["cls"] and "lm-ants" in st["dash"]["cls"] and st["c1"]["dash"])
    r["live chat: the frame's fill waits for its outline"] = "lm-filled" in st["r2"]["cls"]
    r["live chat: rotated label just fades (its own turn is kept)"] = "lm-fade" in st["lbl"]["cls"]
    r["live chat: unnumbered first, point 1 before point 2, badge circle and digit together"] = (
        st["dash"]["t"] <= st["c1"]["t"] < st["r2"]["t"] <= st["arrow"]["t"] and st["b2"]["t"] == st["t2"]["t"])
    r["live chat: arrowhead waits for its line"] = st["head"]["t"] >= st["arrow"]["t"] + 0.2
    pg.wait_for_timeout(4200)
    left = pg.evaluate("document.querySelectorAll('.marks [class*=lm-]').length")
    dashes = pg.evaluate("[...document.querySelectorAll('.marks *')].filter(e => e.style.strokeDasharray).length")
    r["live chat: afterwards everything is as drawn by the model"] = left == 0 and dashes == 0
    pg.evaluate("S.info.marks_animation = 'calm'")
    pg.evaluate("app.addUser('ещё', []); app.startAi();")
    pg.evaluate("h => app.onDone(h, '')", LIVE)
    r["calm chat: the whole layer fades in"] = pg.evaluate("[...document.querySelectorAll('.marks')].pop().classList.contains('lm-calm')")
    pg.evaluate("S.info.marks_animation = 'off'")
    pg.evaluate("app.addUser('и ещё', []); app.startAi();")
    pg.evaluate("h => app.onDone(h, '')", LIVE)
    last = "(() => { const g = [...document.querySelectorAll('.marks')].pop(); return g.className.baseVal + [...g.querySelectorAll('*')].map(e => e.getAttribute('class') || '').join(''); })()"
    r["off: no animation in the chat"] = "lm-" not in pg.evaluate(last)
    pg.emulate_media(reduced_motion="reduce")
    pg.evaluate("S.info.marks_animation = 'live'")
    pg.evaluate("app.addUser('без движения', []); app.startAi();")
    pg.evaluate("h => app.onDone(h, '')", LIVE)
    r["system 'reduce motion': no animation"] = "lm-" not in pg.evaluate(last)
    pg.emulate_media(reduced_motion="no-preference")
    r["animation setting shown as a choice"] = pg.evaluate("document.querySelector('#sAnim').value") == "live"

    # второй взгляд: пока он идёт, пометки бледные, потом встают на место
    pg.evaluate("document.querySelector('#set').classList.remove('open')")
    one = lambda key, x, vb="0 0 1280 720": (f'<figure class="annot" data-screen="{key}"><svg viewBox="{vb}"><rect width="1280" height="720" fill="#35343a"/><g class="marks">'
                                             f'<g data-what="кнопка"><circle class="t" cx="{x}" cy="300" r="60" stroke="#ff3b6b" stroke-width="5" fill="none"/></g></g></svg></figure>')
    pg.evaluate("app.addUser('где она?', []); app.startAi();")
    cost = {"in": 1000, "out": 100, "cached": 0, "cost": 0.2, "currency": "₽"}
    pg.evaluate("([h, u]) => app.onDone(h, '', 77, u, {looking: true})", [one("a", 300) + "<p>и вторая</p>" + one("b", 900), cost])
    get = "() => [...document.querySelectorAll('.msg[data-turn=\"77\"] figure.annot')].map(f => [f.classList.contains('looking'), f.dataset.screen, f.querySelector('.t').getAttribute('cx'), f.querySelector('svg').getAttribute('viewBox'), getComputedStyle(f.querySelector('.marks')).opacity, f.querySelector('.t').getAttribute('class')])"
    st = pg.evaluate(get)
    r["second look: marks are pale and still"] = [s[0] for s in st] == [True, True] and st[0][4] == "0.35" and "lm-" not in st[0][5]
    pg.wait_for_timeout(200)
    pg.screenshot(path=str(OUT / "ui_marks_looking.png"))
    pg.evaluate("h => app.marksSettled(77, h, null, false)", [one("c", 320), one("d", 900)])
    st = pg.evaluate(get)
    r["second look goes on: marks are what is known so far"] = [s[:3] for s in st] == [[True, "c", "320"], [True, "d", "900"]]
    pg.evaluate("([h, u]) => app.marksSettled(77, h, u, true)", [[one("e", 340, "100 100 640 360"), one("f", 900)], cost | {"in": 2100, "cost": 0.4, "looks": 1}])
    st = pg.evaluate(get)
    r["second look is over: marks stand in place and come alive"] = [s[:3] for s in st] == [[False, "e", "340"], [False, "f", "900"]] and st[0][3] == "100 100 640 360" and "lm-draw" in st[0][5]
    r["the price includes the second look"] = pg.evaluate("(() => { const c = document.querySelector('.msg[data-turn=\"77\"] .cost'); return c.textContent.includes('0,4') && c.title.includes('вторым взглядом'); })()")
    pg.click('.msg[data-turn="77"] .onscreen')
    pg.wait_for_timeout(50)
    r["the button shows the settled marks"] = pg.evaluate("CALLS").count(["show", "e"]) == 1 and pg.evaluate("document.querySelectorAll('.msg[data-turn=\"77\"] .onscreen').length") == 2
    pg.evaluate("app.marksSettled(78, [], null, true)")
    r["the setting is in the form"] = pg.evaluate("document.querySelector('#sLook').value") == "auto" and pg.evaluate("(()=>{document.querySelector('#sLook').value='off'; return formData().second_look})()") == "off"
    r["the connection check tells about the eye"] = "точек" in pg.evaluate("checkHtml({text_ok: true, text: 'да', image_ok: true, image: 'красный', aim: 'ошибка около 2 точек'})")
    b.close()

bad = [k for k, v in r.items() if not v]
for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if bad or errs else 0)
