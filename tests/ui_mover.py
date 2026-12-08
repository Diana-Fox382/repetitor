"""Интерфейс переселения на HDD (этап 4): пункт в меню метлы без «скоро», ход сбора, диски, итог
«освободится», вкладки по вердиктам, строки по убыванию места, подробности по нажатию (причина,
мнение подстраховщика, службы), подсказка по способу и кнопка только в известное место,
ComfyUI с образцом yaml, «Что отправлено», папка на HDD в настройках."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_mover"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
G = 1024 ** 3


def row(i, name, verdict, method="none", size=G, kind="program", **kw):
    base = {"id": str(i), "name": name, "publisher": "Pub", "kind": kind, "location": "C:\\Program Files\\" + name,
            "drive": "C:", "media": "SSD", "size": size, "last_used": 0, "last_text": "неизвестно", "services": [],
            "drivers": [], "anticheat": False, "verdict": verdict, "method": method, "risk": "low", "reason": "Причина " + name,
            "notes": [], "guard": None, "advisor_verdict": verdict, "freed": size if verdict == "move_hdd" else 0,
            "pin_key": kind + ":" + name.lower()}
    return base | kw


LAST = {"disks": [{"letter": "C:", "kind": "SSD", "auto": "SSD", "manual": False, "free": 40 * G, "total": 1000 * G,
                   "model": "KINGSTON SNV3S1000G", "bus": "NVMe"},
                  {"letter": "D:", "kind": "HDD", "auto": "HDD", "manual": False, "free": 1500 * G, "total": 2000 * G,
                   "model": "WDC WD40EZAX-00C8UB0", "bus": "SATA"}],
        "target": "D:\\Программы", "errors": [], "spent": {"in": 9000, "out": 1500, "cost": 0.31, "currency": "₽"},
        "time": 0, "stopped": False, "sent": [{"id": "0", "name": "The Witcher 3"}],
        "extras": {"folders": [{"key": "downloads", "title": "Загрузки", "path": "C:\\Users\\Диана\\Downloads", "drive": "C:",
                                "size": 40 * G, "partial": False, "onedrive": False},
                               {"key": "documents", "title": "Документы", "path": "C:\\Users\\Диана\\OneDrive\\Документы",
                                "drive": "C:", "size": 2 * G, "partial": True, "onedrive": True},
                               {"key": "videos", "title": "Видео", "path": "D:\\Видео", "drive": "D:", "size": 90 * G,
                                "partial": False, "onedrive": False}],
                   "caches": [{"key": "huggingface", "title": "Модели и наборы Hugging Face", "path": "C:\\Users\\Диана\\.cache\\huggingface",
                               "drive": "C:", "size": 25 * G, "partial": False, "tip": "Задай переменную среды HF_HOME.", "by_var": False}],
                   "hiberfil": 13 * G, "system_drive": "C:"},
        "rows": [row(0, "The Witcher 3", "move_hdd", "steam_move", 50 * G, "steam", last_text="12.03.2025", appid="292030"),
                 row(1, "Blender", "move_hdd", "reinstall", 3 * G),
                 row(2, "ComfyUI (модели)", "move_hdd", "comfy_models", 80 * G, "comfyui"),
                 row(3, "Calculator", "move_hdd", "store_move", None, "store"),
                 row(7, "Adobe Animate 2019", "move_hdd", "reinstall", 2 * G, publisher="Adobe Inc."),
                 row(4, "Adobe Illustrator", "keep_ssd", size=5 * G, advisor_verdict="move_hdd",
                     guard={"verdict": "keep_ssd", "reason": "запускается каждый день"}),
                 row(5, "NVIDIA App", "dont_touch", notes=["У программы есть службы: NVIDIA Display. Такие не переносят."]),
                 row(6, "Old", "on_hdd", drive="D:", media="HDD")]}
LAST["freed"] = sum(r["freed"] or 0 for r in LAST["rows"])

INIT = """window.CALLS = [];
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: true, cleanup: true, program: 'illustrator'};
window.__last = %(last)s;
window.pywebview = {api: {
  ready: async () => window.__info,
  mover_state: async () => { CALLS.push(['state']); return {running: false, last: null}; },
  mover_disks: async () => { CALLS.push(['disks']); return {disks: [{letter: 'C:', kind: 'SSD', auto: 'SSD', manual: false,
    free: 14e9, total: 118e9, model: 'ADATA SX6000LNP', bus: 'NVMe'}, {letter: 'D:', kind: 'SSD', auto: 'SSD', manual: false,
    free: 186e9, total: 477e9, model: '', bus: ''}]}; },
  mover_disk_type: async (l, k) => { CALLS.push(['dtype', l, k]);
    const disks = JSON.parse(JSON.stringify(window.__last.disks));
    disks.forEach(d => { if (d.letter === l){ d.manual = k !== 'auto'; d.kind = k === 'auto' ? d.auto : k; } });
    return {ok: true, rerun: true, disks}; },
  mover_start: async () => { CALLS.push(['start']); return {ok: true}; },
  mover_stop: async () => { CALLS.push(['stop']); return {ok: true}; },
  mover_open: async (w, a) => { CALLS.push(a ? ['open', w, a] : ['open', w]); return {ok: true}; },
  mover_folder_props: async k => { CALLS.push(['props', k]); return {ok: true}; },
  mover_pin: async (k, v) => { CALLS.push(['pin', k, v]);
    const last = JSON.parse(JSON.stringify(window.__last));
    last.rows.forEach(r => { if (r.pin_key === k){ if (v){ r.verdict = v; r.pinned = v; r.reason = 'Ты отметила сама: нужна на SSD.'; r.freed = 0; }
                                                      else { delete r.pinned; } } });
    window.__last = last; return {ok: true, last}; },
  clean_reveal: async p => { CALLS.push(['reveal', p]); return {ok: true}; },
  shell_menu: async on => ({on: false, windows: true}),
  get_settings: async () => ({program: 'illustrator', base_url: 'x', api_key: 'k', model: 'm', voice: {state: 'off'},
                              files: {models: [], indexes: []}, cleanup_tools: true, quarantine_days: 7, hdd_target_dir: 'E:\\\\Soft'}),
  save_settings: async d => { CALLS.push(['save', d.hdd_target_dir]); return window.__info; },
}};""" % {"last": json.dumps(LAST, ensure_ascii=False)}

r = {}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 600, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.goto((UI / "index.html").as_uri())
    pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
    pg.wait_for_timeout(300)
    calls = lambda: pg.evaluate("CALLS")

    pg.click("#bClean")
    r["menu: the mover is on, nothing «soon» left"] = "скоро" not in pg.inner_text("#cleanMenu") and not pg.is_disabled(
        "#cleanMenu [data-clean=mover]")
    pg.click("#cleanMenu [data-clean=mover]")
    pg.wait_for_timeout(150)
    r["opens, asks Python for the last result"] = pg.is_visible("#mover") and ["state"] in calls() and not pg.is_visible("#mvBody")
    r["no result yet: disks shown at once, the type can be fixed before a scan"] = (
        ["disks"] in calls() and pg.locator("#mvDisks .mvdisk").count() == 2 and pg.is_visible("#mvDiskHint")
        and "ADATA SX6000LNP · NVMe" in pg.inner_text("#mvDisks"))
    pg.click("#mvGo")
    pg.wait_for_timeout(100)
    pg.evaluate("app.moverProgress('Считаю размеры (120 папок)…')")
    r["progress shown, start locked, stop offered"] = (["start"] in calls() and "120 папок" in pg.inner_text("#mvProg")
                                                       and pg.is_disabled("#mvGo") and pg.is_visible("#mvStop"))
    pg.click("#mvStop")
    r["stop goes to Python"] = ["stop"] in calls()
    pg.evaluate("app.moverDone(window.__last)")
    pg.wait_for_timeout(100)
    r["done: disks with types and free space"] = ("SSD" in pg.inner_text("#mvDisks") and "HDD" in pg.inner_text("#mvDisks")
                                                  and "40 ГБ" in pg.inner_text("#mvDisks") and not pg.is_visible("#mvProg"))
    r["total to free, plus folders and caches"] = ("135 ГБ" in pg.inner_text("#mvTotal")
                                                    and "Ещё 67 ГБ в папках пользователя и кэшах" in pg.inner_text("#mvTotal")), pg.inner_text("#mvTotal")
    sel = pg.evaluate("[...document.querySelectorAll('#mvDisks select')].map(s => [s.value, [...s.options].map(o => o.textContent)])")
    r["disk chips: detected type, model, a choice to fix"] = (sel == [["auto", ["SSD", "SSD (руками)", "HDD (руками)"]],
                                                                       ["auto", ["HDD", "SSD (руками)", "HDD (руками)"]]]
                                                                and "WDC WD40EZAX-00C8UB0 · SATA" in pg.inner_text("#mvDisks")), str(sel)
    pg.select_option("#mvDisks .mvdisk:nth-child(1) select", "HDD")
    pg.wait_for_timeout(150)
    r["fixing a disk type: saved, marked, a re-run suggested"] = (["dtype", "C:", "HDD"] in calls()
                                                                   and pg.evaluate("document.querySelector('#mvDisks .mvdisk').classList.contains('manual')")
                                                                   and pg.is_visible("#mvNote") and "C:" in pg.inner_text("#mvNote")
                                                                   and "пересчитывать не придётся" in pg.inner_text("#mvNote"))
    tabs = pg.evaluate("[...document.querySelectorAll('#mvTabs .ctab')].map(t => t.textContent)")
    r["tabs by verdict with counts, then folders, caches, tips"] = tabs == [
        "Можно на HDD (5)", "Оставить на SSD (1)", "Не трогать (1)", "Уже на HDD (1)", "Папки пользователя (3)",
        "Кэши и модели (1)", "Ещё советы (5)"], str(tabs)
    names = pg.evaluate("[...document.querySelectorAll('#mvList .mvhead b')].map(b => b.textContent)")
    r["rows of the tab, size and last run"] = (names[:2] == ["The Witcher 3", "Blender"] and len(names) == 5
                                               and "12.03.2025" in pg.inner_text("#mvList") and "размер ?" in pg.inner_text("#mvList"))
    pg.screenshot(path=str(OUT / "ui_mover.png"), full_page=True)
    pg.click("#mvList .mvrow:nth-child(1) .mvhead")
    first = pg.inner_text("#mvList .mvrow:nth-child(1)")
    r["Steam: the game's own page"] = "Переместить папку установки" in first and "Открыть игру в Steam" in first
    pg.click("#mvList .mvrow:nth-child(1) .btn:has-text('Открыть игру в Steam')")
    pg.click("#mvList .mvrow:nth-child(2) .mvhead")
    second = pg.inner_text("#mvList .mvrow:nth-child(2)")
    r["reinstall: steps with the target folder, slower start warned"] = ("D:\\Программы\\Blender" in second
                                                                         and "медленнее" in second)
    pg.click("#mvList .mvrow:nth-child(2) .btn:has-text('Открыть Параметры')")
    pg.click("#mvList .mvrow:nth-child(3) .mvhead")
    third = pg.inner_text("#mvList .mvrow:nth-child(3)")
    r["ComfyUI: two folders and a yaml sample"] = "extra_model_paths.yaml" in third and "base_path: D:/ComfyUI-models/" in third
    pg.click("#mvList .mvrow:nth-child(4) .mvhead")
    pg.click("#mvList .mvrow:nth-child(4) .btn:has-text('Открыть Параметры')")
    pg.click("#mvList .mvrow:nth-child(5) .mvhead")
    animate = pg.inner_text("#mvList .mvrow:nth-child(5)")
    r["Adobe: install location in Creative Cloud suggested"] = "Creative Cloud" in animate and "«Место установки»" in animate
    r["buttons open only named places"] = [c for c in calls() if c[0] == "open"] == [["open", "steam_game", "292030"], ["open", "apps"],
                                                                                      ["open", "store"]], str(calls())
    pg.screenshot(path=str(OUT / "ui_mover_open.png"), full_page=True)
    pg.click("#mvTabs .ctab:has-text('Папки пользователя')")
    pg.wait_for_timeout(100)
    pg.click("#mvList .mvrow:nth-child(1) .mvhead")
    f1 = pg.inner_text("#mvList .mvrow:nth-child(1)")
    r["user folders: size, how Windows moves it, the Location button"] = ("40 ГБ" in f1 and "«Расположение»" in f1
                                                                         and "D:\\Загрузки" in f1)
    pg.click("#mvList .mvrow:nth-child(1) .btn:has-text('Открыть «Расположение»')")
    pg.click("#mvList .mvrow:nth-child(2) .mvhead")
    f2 = pg.inner_text("#mvList .mvrow:nth-child(2)")
    pg.click("#mvList .mvrow:nth-child(3) .mvhead")
    f3 = pg.inner_text("#mvList .mvrow:nth-child(3)")
    r["OneDrive folder: through OneDrive; a folder already on HDD says so"] = ("OneDrive" in f2 and "не меньше 2,0 ГБ" in f2
                                                                              and "Открыть «Расположение»" not in f2
                                                                              and "Уже на HDD" in f3 and "уже на HDD" in f3)
    r["Location opened for the right folder"] = ["props", "downloads"] in calls()
    pg.click("#mvTabs .ctab:has-text('Кэши и модели')")
    pg.click("#mvList .mvrow:nth-child(1) .mvhead")
    c1 = pg.inner_text("#mvList .mvrow:nth-child(1)")
    r["caches: size, where, how to redirect"] = "25 ГБ" in c1 and "HF_HOME" in c1 and ".cache" in c1
    pg.click("#mvTabs .ctab:has-text('Ещё советы')")
    tips = pg.inner_text("#mvList")
    r["tips: new content place, Steam library, Creative Cloud, hibernation, Storage Sense"] = all(
        x in tips for x in ("Место сохранения нового содержимого", "«Добавить диск»", "Creative Cloud", "13 ГБ", "powercfg /h off",
                            "Контроль памяти"))
    pg.click("#mvList .mvrow:nth-child(1) .btn:has-text('Открыть настройку')")
    r["tip buttons open their place"] = ["open", "savelocations"] in calls()
    pg.screenshot(path=str(OUT / "ui_mover_tips.png"), full_page=True)
    pg.click("#mvTabs .ctab:has-text('Можно на HDD')")
    pg.click("#mvList .mvrow:nth-child(2) .mvhead")
    pg.click("#mvList .mvrow:nth-child(2) .btn:has-text('Мне нужна на SSD')")
    pg.wait_for_timeout(150)
    r["her pin: saved and the program moves to «keep on SSD» at once"] = (["pin", "program:blender", "keep_ssd"] in calls()
        and "Blender" not in pg.inner_text("#mvList") and "Оставить на SSD (2)" in pg.inner_text("#mvTabs")
        and "Запомнено" in pg.inner_text("#toast"))
    pg.click("#mvTabs .ctab:has-text('Оставить')")
    pg.click("#mvList .mvrow:has-text('Blender') .mvhead")
    r["pinned row marked, the pin can be removed"] = ("📌 Blender" in pg.inner_text("#mvList")
                                                      and pg.is_visible("#mvList .mvrow:has-text('Blender') .btn:has-text('Снять мою отметку')"))
    pg.click("#mvTabs .ctab:has-text('Оставить')")
    pg.click("#mvList .mvrow:has-text('Illustrator') .mvhead")
    t = pg.inner_text("#mvList .mvrow:has-text('Illustrator')")
    r["both opinions when they differ"] = "Советчик думал «Можно на HDD»" in t and "каждый день" in t and "Открыть" not in t
    pg.click("#mvTabs .ctab:has-text('Не трогать')")
    pg.click("#mvList .mvrow:nth-child(1) .mvhead")
    r["services explained"] = "NVIDIA Display" in pg.inner_text("#mvList")
    pg.click("#mvBody details summary")
    r["what was sent"] = "The Witcher 3" in pg.inner_text("#mvSent") and "9000" not in pg.inner_text("#mvSent") \
        and "10500" in pg.inner_text("#mvSpent")
    pg.evaluate("""app.moverDone(Object.assign({}, window.__last, {freed: 0, errors: ['HDD не нашёлся: переносить некуда.'],
      rows: window.__last.rows.map(r => Object.assign({}, r, {verdict: 'unknown', freed: 0}))}))""")
    pg.wait_for_timeout(100)
    r["nothing analyzed: no «nothing to move», the reason below"] = ("Советов пока нет" in pg.inner_text("#mvTotal")
                                                                     and "ничего не советую" not in pg.inner_text("#mvTotal")
                                                                     and pg.is_visible("#mvErr") and not pg.is_visible("#mvNote"))
    pg.keyboard.press("Escape")
    r["Esc closes"] = not pg.is_visible("#mover")

    pg.click("#bSet")
    pg.wait_for_timeout(200)
    r["settings: target folder shown"] = pg.input_value("#sHddDir") == "E:\\Soft"
    pg.fill("#sHddDir", "F:\\Apps")
    pg.click("#sSave")
    pg.wait_for_timeout(200)
    r["settings: saved"] = ["save", "F:\\Apps"] in calls()

    for theme in ("glass", "soft", "clay"):
        pg.evaluate(f"closeSettings(); applyTheme('{theme}'); openMover(); mvShow(window.__last)")
        pg.wait_for_timeout(200)
        pg.screenshot(path=str(OUT / f"ui_mover_{theme}.png"))
    b.close()

for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if [k for k, v in r.items() if not v] or errs else 0)
