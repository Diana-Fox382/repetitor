"""Карточка «Сделать в Illustrator»: запуск по кнопке, результат, «Попросить исправить»."""
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402

UI = Path(tempfile.gettempdir()) / "rep_ui_script"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

html = core.render_reply("Нарисую за тебя три круга, кнопка ниже. Отменить: Ctrl+Z или удали слой «Репетитор».\n"
                         "```illustrator\n// Нарисую три круга по центру\nvar w = REP.width();\n"
                         "REP.circle(w / 2, 100, 40, {fill: \"#ff3b6b\"});\n```", [])
key = core.SCRIPTS and list(core.SCRIPTS)[-1]

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 800})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("""window.CALLS = []; window.NEXT = {ok: true, message: 'Готово: три круга.'};
      window.pywebview = {api: {
        run_script: async k => { CALLS.push(['run', k]); await new Promise(r => setTimeout(r, 150)); return NEXT; },
        send: async (t, a, v) => { CALLS.push(['send', t]); return {ok: true}; },
        stop: async () => true,
      }};""")
    pg.evaluate("app.addUser('нарисуй три круга', []); app.startAi();")
    pg.evaluate("h => app.onDone(h, '')", html)
    r["card with title"] = "Сделать в Illustrator: Нарисую три круга по центру" in pg.inner_text(".aiscript .aititle")
    r["nothing runs by itself"] = pg.evaluate("CALLS.length") == 0
    r["code hidden until opened"] = not pg.evaluate("document.querySelector('.aiscript details').open")
    pg.click(".airun")
    pg.wait_for_timeout(50)
    r["button busy while running"] = pg.evaluate("document.querySelector('.airun').disabled") and \
        pg.inner_text(".airun") == "Выполняю…"
    pg.wait_for_timeout(250)
    r["runs the right script"] = pg.evaluate("CALLS")[0] == ["run", key]
    res = pg.inner_text(".aires")
    r["success shown with undo hint"] = "✓ Готово: три круга." in res and "Ctrl+Z" in res
    r["button can run again"] = pg.inner_text(".airun") == "Выполнить ещё раз"
    pg.screenshot(path=str(OUT / "ui_script_ok.png"), full_page=True)
    pg.evaluate("NEXT = {ok: false, message: 'undefined is not an object (строка 3 скрипта)'}")
    pg.click(".airun")
    pg.wait_for_timeout(300)
    r["error shown"] = "✕ undefined is not an object" in pg.inner_text(".aires")
    r["fix button appears once"] = len(pg.query_selector_all(".aifix")) == 1
    pg.screenshot(path=str(OUT / "ui_script_err.png"), full_page=True)
    pg.click(".aifix")
    pg.wait_for_timeout(200)
    sent = [c for c in pg.evaluate("CALLS") if c[0] == "send"]
    r["fix sends the error back to the model"] = sent and "выдал ошибку: undefined is not an object" in sent[-1][1]
    pg.evaluate("app.onDone('<p>ok</p>', '')")
    pg.evaluate("NEXT = {ok: false, message: 'Illustrator не запущен. Открой его и документ, потом нажми ещё раз.'}")
    pg.click(".airun")
    pg.wait_for_timeout(300)
    r["no fix button when Illustrator is just closed"] = len(pg.query_selector_all(".aifix")) == 0
    pg.evaluate("app.onChunk('Сейчас ```illustrator\\n// круг\\nREP.circle(')")
    # «Показать мышкой»
    mhtml = core.render_reply("Покажу мышкой.\n```mouse\nНарисовать пером треугольник.\n```", [])
    mkey = list(core.MOUSE_TASKS)[-1]
    pg.evaluate("""window.pywebview.api.run_mouse = async k => { CALLS.push(['mouse', k]); return {ok: true}; };""")
    pg.evaluate("app.addUser('покажи мышкой', []); app.startAi();")
    pg.evaluate("h => app.onDone(h, '')", mhtml)
    r["mouse card"] = "Показать мышкой: Нарисовать пером треугольник." in pg.inner_text(".aimouse .aititle")
    pg.click(".aimouse .airun")
    pg.wait_for_timeout(100)
    r["mouse starts only on click"] = ["mouse", mkey] in pg.evaluate("CALLS") and pg.inner_text(".aimouse .airun") == "Показываю…"
    pg.evaluate("k => { app.mouseStep(k, 1, 'Беру перо'); app.mouseStep(k, 2, 'Ставлю точки'); }", mkey)
    pg.evaluate("k => app.mouseDone(k, true, 'Треугольник готов', 2)", mkey)
    r["mouse steps listed"] = pg.evaluate("[...document.querySelectorAll('.aimouse .ailog li')].map(l => l.textContent)") == ["Беру перо", "Ставлю точки"]
    r["mouse result shown"] = "✓ Треугольник готов" in pg.inner_text(".aimouse .aires") and pg.inner_text(".aimouse .airun") == "Показать ещё раз"
    pg.screenshot(path=str(OUT / "ui_mouse.png"), full_page=True)
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if errs or not all(r.values()) else 0)
