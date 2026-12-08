"""Свайпалка, порядок показа: выбор порядка при открытии и сверху, окно разбора с ходом (стрелки в это время
ничего не помечают), «сначала мусор» с пометками на карточках, «Оставить этот, остальные в «удалить»» у лучшего
в серии и его отмена одним Ctrl+Z, по месяцам с месяцем на карточке, «Пока смотреть по имени» и вопрос
«Показать первыми?», когда разбор кончился."""
import base64
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_swipe_order"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)


def pic(color, w=480, h=320):
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


COLORS = [pic(c) for c in ("#e07a5f", "#3d405b", "#81b29a", "#f2cc8f", "#6d597a", "#101010")]
ITEMS = [{"id": str(i), "rel": f"IMG_{i:04d}.jpg", "name": f"IMG_{i:04d}.jpg", "kind": "image",
          "size": 2_000_000 + i, "mtime": 0, "mark": ""} for i in range(12)]
NAME = [str(i) for i in range(12)]
JUNK = {"order": "junk", "folder": "D:\\Фото", "analyzing": False, "total": 0,
        "seq": ["5", "2", "8", "7", "9", "0", "1", "3", "4", "6", "10", "11"],
        "tags": {"5": [["dark", "Почти чёрный кадр"]], "2": [["shot", "Скриншот"]], "8": [["best", "Лучший из 3 похожих"]],
                 "7": [["sim", "Похожий кадр (2 из 3)"]], "9": [["sim", "Похожий кадр (3 из 3)"], ["blur", "Похоже, размытое"]]},
        "series": {"8": {"g": 0, "k": 1, "of": 3, "best": True}, "7": {"g": 0, "k": 2, "of": 3, "best": False},
                   "9": {"g": 0, "k": 3, "of": 3, "best": False}},
        "months": {}, "found": {"shot": 1, "dark": 1, "blur": 0, "similar": 2, "series": 1}}
MONTHS = {"order": "months", "folder": "D:\\Фото", "analyzing": False, "total": 0, "seq": NAME[::-1], "tags": {},
          "series": {}, "months": {str(i): ("Март 2024" if i > 5 else "Февраль 2024") for i in range(12)}, "found": {}}

INIT = """window.CALLS = []; window.__colors = %(colors)s; window.__items = %(items)s;
window.__payload = order => order === 'junk' ? {order: 'junk', folder: 'D:\\\\Фото', analyzing: true, total: 12, seq: %(name)s,
    tags: {}, series: {}, months: {}, found: {}} : order === 'months' ? %(months)s
  : {order: 'name', folder: 'D:\\\\Фото', analyzing: false, total: 0, seq: %(name)s, tags: {}, series: {}, months: {}, found: {}};
window.pywebview = {api: {
  ready: async () => ({hotkey_display: 'F9', theme: 'classic', cleanup: true, swipe_undo_seconds: 5, swipe_subfolders: false,
                       swipe_order: 'name'}),
  swipe_pick: async () => ({folder: 'D:\\\\Фото'}),
  swipe_open: async (f, sub, order) => { CALLS.push(['open', f, sub, order]);
    return Object.assign({folder: f, subfolders: sub, items: JSON.parse(JSON.stringify(window.__items)), pos: 0, resumed: false},
                         window.__payload(order)); },
  swipe_order: async order => { CALLS.push(['order', order]); return window.__payload(order); },
  swipe_view: async id => ({id, kind: 'image', url: window.__colors[Number(id) %% 6], w: 480, h: 320}),
  swipe_mark: async (id, mark) => { CALLS.push(['mark', id, mark]); return {}; },
}};""" % {"colors": json.dumps(COLORS), "items": json.dumps(ITEMS), "name": json.dumps(NAME),
           "months": json.dumps(MONTHS, ensure_ascii=False)}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 620, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")
    marks = lambda: [c[1:] for c in calls() if c[0] == "mark"]

    pg.evaluate("openSwipeStart()")
    pg.wait_for_timeout(100)
    r["the start window offers an order and explains that nothing leaves the computer"] = (
        pg.is_visible("#swOrder") and pg.input_value("#swOrder") == "name" and "без ИИ" in pg.inner_text("#swStart")
        and "никуда не уходят" in pg.inner_text("#swStart"))
    pg.select_option("#swOrder", "junk")
    pg.click("#swPick")
    pg.wait_for_timeout(400)
    r["opened with «сначала мусор»"] = ["open", "D:\\Фото", False, "junk"] in calls()
    r["while analysing: what is being looked for and how far, no card"] = (
        pg.is_visible("#swWait") and "Ищу мусор" in pg.inner_text("#swWait") and "0 из 12" in pg.inner_text("#swWait")
        and not pg.is_visible("#swCard") and not pg.is_visible("#swBtns"))
    pg.keyboard.press("ArrowLeft")
    pg.wait_for_timeout(300)
    r["arrows mark nothing while analysing"] = not marks()
    pg.evaluate("app.swipeAnalyze({folder: 'D:\\\\Фото', done: 6, total: 12, full: true})")
    r["progress moves"] = "6 из 12" in pg.inner_text("#swWait") and pg.evaluate("document.querySelector('#swWaitBar').style.width") == "50%"
    pg.screenshot(path=str(OUT / "ui_swipe_wait.png"))
    pg.evaluate("p => app.swipeOrdered(p)", JUNK)
    pg.wait_for_timeout(300)
    r["the analysis is done: junk first, with a mark on the card and what was found"] = (
        not pg.is_visible("#swWait") and "IMG_0005.jpg" in pg.inner_text("#swName") and "Почти чёрный кадр" in pg.inner_text("#swTags")
        and "Нашлось: 1 почти чёрный кадр, 1 скриншот, 2 похожих кадра (1 серия)" in pg.inner_text("#swAnal"))
    pg.keyboard.press("ArrowLeft")
    pg.wait_for_timeout(350)
    r["then the screenshot"] = "IMG_0002.jpg" in pg.inner_text("#swName") and "Скриншот" in pg.inner_text("#swTags")
    pg.keyboard.press("ArrowLeft")
    pg.wait_for_timeout(350)
    r["then the best of the series, with a button for the rest"] = (
        "IMG_0008.jpg" in pg.inner_text("#swName") and "Лучший из 3 похожих" in pg.inner_text("#swTags")
        and pg.is_visible("#swTags .btn:has-text('Оставить этот, остальные 2 в «удалить»')"))
    pg.wait_for_timeout(400)
    r["the button is not under the undo bar"] = pg.evaluate("""(() => { const a = document.querySelector('#swTags .btn').getBoundingClientRect(),
        u = document.querySelector('#swUndo').getBoundingClientRect(); return a.bottom < u.top || a.top > u.bottom; })()""")
    pg.screenshot(path=str(OUT / "ui_swipe_series.png"))
    pg.click("#swTags .btn:has-text('Оставить этот')")
    pg.wait_for_timeout(350)
    r["«keep this one»: it is kept, the other two go to «delete», on to the next"] = (
        ["8", "keep"] in marks() and ["7", "del"] in marks() and ["9", "del"] in marks()
        and "IMG_0000.jpg" in pg.inner_text("#swName") and "В «удалить»: 2 похожих кадра" in pg.inner_text("#swUndo"))
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(300)
    r["one Ctrl+Z gives the whole series back"] = (marks()[-3:] == [["8", ""], ["7", ""], ["9", ""]]
                                                   and "IMG_0008.jpg" in pg.inner_text("#swName"))
    pg.select_option("#swOrderTop", "months")
    pg.wait_for_timeout(350)
    r["by months from the top: the month on the card"] = (["order", "months"] in calls() and "IMG_0011.jpg" in pg.inner_text("#swName")
                                                          and "Март 2024" in pg.inner_text("#swTags"))

    # «Пока смотреть по имени» и вопрос, когда мусор нашёлся
    pg.select_option("#swOrderTop", "junk")
    pg.wait_for_timeout(300)
    r["junk again, not analysed yet: the waiting panel"] = pg.is_visible("#swWait")
    pg.click("#swWaitSkip")
    pg.wait_for_timeout(300)
    r["«watch by name meanwhile»: cards by name, the search goes on"] = ("IMG_0000.jpg" in pg.inner_text("#swName")
                                                                         and pg.is_visible("#swCard") and "Ищу мусор" in pg.inner_text("#swAnal"))
    pg.evaluate("app.swipeAnalyze({folder: 'D:\\\\Фото', done: 3, total: 12, full: true})")
    r["progress shown in the bar meanwhile"] = "Ищу мусор: 3 из 12" in pg.inner_text("#swAnal")
    pg.evaluate("p => app.swipeOrdered(p)", JUNK)
    pg.wait_for_timeout(200)
    r["found: asked, the card under her hand stays"] = (pg.is_visible("#swFound") and "Показать это первым?" in pg.inner_text("#swFound")
                                                       and "IMG_0000.jpg" in pg.inner_text("#swName"))
    pg.screenshot(path=str(OUT / "ui_swipe_found.png"))
    pg.click("#swFoundYes")
    pg.wait_for_timeout(300)
    r["«show»: the first undecided of the junk"] = "IMG_0008.jpg" in pg.inner_text("#swName") and not pg.is_visible("#swFound")
    pg.select_option("#swOrderTop", "junk")
    pg.wait_for_timeout(300)
    pg.click("#swWaitSkip")
    pg.wait_for_timeout(200)
    pg.evaluate("p => app.swipeOrdered(p)", JUNK)
    pg.wait_for_timeout(200)
    n_before = len([c for c in calls() if c[0] == "order"])
    pg.click("#swFoundNo")
    pg.wait_for_timeout(300)
    r["«no»: stays by name, remembered"] = (len([c for c in calls() if c[0] == "order"]) == n_before + 1
                                            and calls()[-1] == ["order", "name"] and pg.input_value("#swOrderTop") == "name")
    pg.select_option("#swOrderTop", "junk")
    pg.wait_for_timeout(300)
    pg.click("#swWaitSkip")
    pg.wait_for_timeout(200)
    pg.evaluate("p => app.swipeOrdered(Object.assign({}, p, {found: {shot: 0, dark: 0, blur: 0, similar: 0, series: 0}}))", JUNK)
    pg.wait_for_timeout(150)
    r["nothing found: said quietly, nothing to answer"] = (not pg.is_visible("#swFound")
                                                           and "Похожего на мусор не нашлось" in pg.inner_text("#swAnal"))
    pg.select_option("#swOrderTop", "junk")
    pg.wait_for_timeout(300)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    pg.evaluate("p => app.swipeOrdered(p)", JUNK)
    r["closed while analysing: a late result does nothing"] = not pg.is_visible("#swipe") and not pg.is_visible("#swFound")
    pg.evaluate("openSwipeStart()")
    pg.select_option("#swOrder", "junk")
    pg.click("#swPick")
    pg.wait_for_timeout(300)
    pg.evaluate("p => app.swipeOrdered(p)", JUNK)
    pg.wait_for_timeout(300)
    for _ in range(2):
        pg.keyboard.press("ArrowRight")
        pg.wait_for_timeout(350)
    for theme in ("classic", "glass", "soft", "clay"):
        pg.evaluate(f"applyTheme('{theme}')")
        pg.wait_for_timeout(200)
        pg.screenshot(path=str(OUT / f"ui_swipe_order_{theme}.png"))
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
