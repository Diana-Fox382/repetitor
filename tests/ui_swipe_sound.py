"""Свайпалка: звук у видео. Кнопка «Звук» и клавиша M включают и выключают звук у текущего видео
и у всех следующих; если включить звук в самом плеере, следующие видео тоже идут со звуком; выбор
запоминается в настройках (swipe_sound)."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_swsound"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "tmp").mkdir(exist_ok=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=3",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-shortest", "-c:v", "libvpx", "-c:a", "libvorbis",
                str(UI / "tmp" / "clip.webm")], check=True)
ITEMS = [{"id": str(i), "rel": f"VID_{i}.webm", "name": f"VID_{i}.webm", "kind": "video", "size": 50000, "mtime": 0, "mark": ""}
         for i in range(4)]
INIT = """window.CALLS = []; window.__items = %(items)s;
window.pywebview = {api: {
  ready: async () => ({hotkey_display: 'F9', theme: 'classic', cleanup: true, swipe_undo_seconds: 5, swipe_sound: false}),
  swipe_pick: async () => ({folder: 'D:\\\\Видео'}),
  swipe_open: async (f, sub) => ({folder: f, subfolders: sub, items: JSON.parse(JSON.stringify(window.__items)), pos: 0}),
  swipe_view: async id => ({id, kind: 'video', url: 'tmp/clip.webm'}),
  swipe_mark: async (id, mark) => ({}),
  swipe_sound: async on => { CALLS.push(['sound', on]); return {ok: true, sound: on}; },
  clean_state: async () => ({enabled: true, items: [], log: []}),
}};""" % {"items": json.dumps(ITEMS)}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome",
                          args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])  # как в программе
    pg = b.new_page(viewport={"width": 760, "height": 820})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    pg.click("#bClean")
    pg.click("#cleanMenu [data-clean=swipe]")
    pg.click("#swPick")
    pg.wait_for_selector("#swCard video")
    pg.wait_for_timeout(500)
    vid = lambda: pg.evaluate("(() => { const v = document.querySelector('#swCard video'); return v && {muted: v.muted, playing: !v.paused}; })()")
    sounds = lambda: [c[1] for c in pg.evaluate("CALLS") if c[0] == "sound"]
    r["button says «without sound» at first"] = "Без звука" in pg.inner_text("#swSound")
    r["first video plays silently"] = vid() == {"muted": True, "playing": True}
    pg.click("#swSound")
    pg.wait_for_timeout(200)
    r["button: the video gets sound at once"] = vid() == {"muted": False, "playing": True} and "Со звуком" in pg.inner_text("#swSound")
    r["choice is saved"] = sounds() == [True]
    pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(700)
    r["next video plays with sound"] = vid() == {"muted": False, "playing": True}
    pg.keyboard.press("m")
    pg.wait_for_timeout(200)
    r["key M mutes"] = vid()["muted"] and "Без звука" in pg.inner_text("#swSound") and sounds() == [True, False]
    pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(700)
    r["and the next one is silent"] = vid() == {"muted": True, "playing": True}
    pg.evaluate("document.querySelector('#swCard video').muted = false")  # как кнопка звука в самом плеере
    pg.wait_for_timeout(200)
    r["sound on in the player switches the button"] = "Со звуком" in pg.inner_text("#swSound") and sounds() == [True, False, True]
    pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(700)
    r["so the next video has sound too"] = vid() == {"muted": False, "playing": True}
    r["no repeated saves while switching videos"] = sounds() == [True, False, True]
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
