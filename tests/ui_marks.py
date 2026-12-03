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
    btns = pg.query_selector_all(".onscreen")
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
    b.close()

bad = [k for k, v in r.items() if not v]
for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if bad or errs else 0)
