"""Свайпалка в окне: 30 фото, 3 отмены, 2 снятые в итоге пометки, в Корзину ровно оставшиеся;
перетаскивание мышью, плашка отмены, на весь экран, «решу потом», продолжение с того же места."""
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
UI = Path(tempfile.gettempdir()) / "rep_ui_swipe"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)


def pic(color, w=480, h=320):
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


COLORS = [pic(c) for c in ("#e07a5f", "#3d405b", "#81b29a", "#f2cc8f", "#6d597a")]
ITEMS = [{"id": str(i), "rel": f"IMG_{i:04d}.jpg", "name": f"IMG_{i:04d}.jpg", "kind": "image",
          "size": 2_000_000 + i, "mtime": 0, "mark": ""} for i in range(30)]
INIT = """window.CALLS = []; window.__colors = %(colors)s; window.__items = %(items)s; window.__resumed = false;
window.pywebview = {api: {
  ready: async () => ({hotkey_display: 'F9', theme: 'classic', cleanup: true, swipe_undo_seconds: 5, swipe_subfolders: false}),
  swipe_pick: async () => { CALLS.push(['pick']); return {folder: 'D:\\\\Фото'}; },
  swipe_open: async (f, sub) => { CALLS.push(['open', f, sub]);
    return {folder: f, subfolders: sub, items: JSON.parse(JSON.stringify(window.__items)), pos: window.__resumed ? 5 : 0, resumed: window.__resumed}; },
  swipe_view: async id => ({id, kind: 'image', url: window.__colors[Number(id) %% 5], w: 480, h: 320}),
  swipe_mark: async (id, mark) => { CALLS.push(['mark', id, mark]); return {}; },
  swipe_finish: async ids => { CALLS.push(['finish', ids]);
    return {token: 'T', items: ids.map((id, n) => ({id: String(n), name: 'IMG_' + id.padStart(4, '0') + '.jpg', path: 'D:\\\\Фото\\\\IMG_' + id.padStart(4, '0') + '.jpg',
      folder: 'D:\\\\Фото', ok: true, size: 2000000, is_dir: false, files: 1, warnings: [], locked: [], can_trash: true, can_quarantine: true}))}; },
  clean_do: async (token, ids, action) => { CALLS.push(['do', token, ids, action]);
    return {ok: true, done: ids.length, failed: 0, freed: ids.length * 2000000, to_bin: action === 'trash',
            results: ids.map(i => ({ok: true, path: 'D:\\\\Фото\\\\x' + i + '.jpg', name: 'x'})), state: {enabled: true, items: [], log: []}}; },
  swipe_done: async paths => { CALLS.push(['done', paths]); return {ok: true, items: []}; },
  clean_state: async () => ({enabled: true, items: [], log: []}),
}};""" % {"colors": json.dumps(COLORS), "items": json.dumps(ITEMS)}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 760, "height": 820})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")
    pg.click("#bClean")
    r["the swipe item is no longer «soon»"] = not pg.is_disabled("#cleanMenu [data-clean=swipe]")
    pg.click("#cleanMenu [data-clean=swipe]")
    pg.wait_for_timeout(100)
    r["start: explains that nothing is deleted while swiping"] = pg.is_visible("#swStart") and "ничего не удаляется" in pg.inner_text("#swStart")
    pg.check("#swSub")
    pg.click("#swPick")
    pg.wait_for_timeout(500)
    r["folder opened (with subfolders as chosen)"] = ["open", "D:\\Фото", True] in calls() and pg.is_visible("#swipe")
    r["the first photo is shown with its name and size"] = (pg.query_selector("#swCard img") is not None
                                                           and "IMG_0000.jpg · 1,9 МБ" in pg.inner_text("#swName"))
    r["counter at the top"] = "просмотрено 0 из 30" in pg.inner_text("#swCount")
    pg.screenshot(path=str(OUT / "ui_swipe.png"))

    for i in range(30):
        pg.keyboard.press("ArrowLeft" if i % 2 == 0 else "ArrowRight")
        pg.wait_for_timeout(300)
        if i == 0:
            r["after «delete» the undo bar shows"] = pg.is_visible("#swUndo") and "Отменить" in pg.inner_text("#swUndo")
            pg.screenshot(path=str(OUT / "ui_swipe_undo.png"))
    r["30 photos swiped: the summary opens by itself"] = pg.is_visible("#swEnd") and "(15)" in pg.inner_text("#swnDel")
    for _ in range(3):
        pg.keyboard.press("Control+z")
        pg.wait_for_timeout(250)
    r["three undos go back three photos"] = (pg.is_visible("#swStage") and "IMG_0027.jpg" in pg.inner_text("#swName")
                                            and "просмотрено 27 из 30" in pg.inner_text("#swCount"))
    for _ in range(3):
        pg.keyboard.press("ArrowRight")
        pg.wait_for_timeout(300)
    r["back at the summary with 14 to delete"] = pg.is_visible("#swEnd") and "(14)" in pg.inner_text("#swnDel")
    cells = pg.query_selector_all("#swGrid .swg")
    cells[0].click()
    pg.wait_for_timeout(80)
    pg.query_selector_all("#swGrid .swg")[1].click()
    pg.wait_for_timeout(80)
    r["two marks taken off in the summary"] = "(12)" in pg.inner_text("#swnDel") and len(pg.query_selector_all("#swGrid .swg.off")) == 2
    r["the summary says how much space comes free"] = "Освободится" in pg.inner_text("#swSum") and "23 МБ" in pg.inner_text("#swSum")
    pg.screenshot(path=str(OUT / "ui_swipe_end.png"))
    pg.click("#swGo")
    pg.wait_for_timeout(300)
    fin = [c for c in calls() if c[0] == "finish"][-1][1]
    r["only the 12 still marked go to the check"] = len(fin) == 12 and "0" not in fin and "2" not in fin and "4" in fin
    r["the usual confirmation opens above the swipes"] = pg.is_visible("#cAsk") and len(pg.query_selector_all("#cAskList .caitem")) == 12
    pg.click("#cAskBin")
    pg.wait_for_timeout(400)
    d = [c for c in calls() if c[0] == "do"][-1]
    r["to the Recycle Bin: exactly those 12"] = d[3] == "trash" and len(d[2]) == 12
    r["the swipes learn what is gone, the cleanup panel does not pop up"] = (any(c[0] == "done" and len(c[1]) == 12 for c in calls())
                                                                           and not pg.is_visible("#clean") and pg.is_visible("#swipe"))

    # перетаскивание, вверх, на весь экран, продолжение
    pg.evaluate("window.__resumed = true")
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(150)
    r["Esc closes the swipes"] = not pg.is_visible("#swipe")
    pg.evaluate("openSwipeStart()")
    pg.click("#swPick")
    pg.wait_for_timeout(500)
    r["opened again: continues where it was"] = "IMG_0005.jpg" in pg.inner_text("#swName") and "с того же места" in pg.inner_text("#toast")
    box = pg.query_selector("#swCard").bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    pg.mouse.move(cx, cy)
    pg.mouse.down()
    pg.mouse.move(cx - 100, cy, steps=5)
    r["while dragging left the card says «delete»"] = float(pg.evaluate("getComputedStyle(document.querySelector('#swCard .tag.del')).opacity")) > 0.5
    pg.mouse.move(cx - 220, cy, steps=5)
    pg.mouse.up()
    pg.wait_for_timeout(350)
    r["dragged far enough to the left: marked to delete"] = ["mark", "5", "del"] in calls()
    pg.click("#swLater")
    pg.wait_for_timeout(350)
    r["«decide later» by the button"] = ["mark", "6", "later"] in calls()
    pg.keyboard.press(" ")
    pg.wait_for_timeout(100)
    r["Space: the photo full screen"] = "full" in pg.get_attribute("#swipe", "class")
    pg.screenshot(path=str(OUT / "ui_swipe_full.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    r["Esc leaves full screen first"] = "full" not in pg.get_attribute("#swipe", "class") and pg.is_visible("#swipe")
    pg.click("#swFinish")
    pg.wait_for_timeout(150)
    pg.click("[data-sw=later]")
    pg.wait_for_timeout(150)
    r["«decide later» tab lists it"] = len(pg.query_selector_all("#swGrid .swg.later")) == 1
    pg.query_selector("#swGrid .swg.later").click()
    pg.wait_for_timeout(300)
    r["clicking it brings it back to decide"] = "IMG_0006.jpg" in pg.inner_text("#swName") and ["mark", "6", ""] in calls()
    for theme in ("glass", "soft", "clay"):
        pg.evaluate(f"applyTheme('{theme}')")
        pg.wait_for_timeout(200)
        pg.screenshot(path=str(OUT / f"ui_swipe_{theme}.png"))
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
