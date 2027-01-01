"""Карточка «Сделать в Unity» в окне: кнопка, пакет связи, ход работы, «Остановить», итог с картинкой, «Вернуть как было»
с вопросом, карточка нарисована заново посреди работы; строчка и галочка в настройках. Снимки во всех темах."""
import base64
import io
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402

UI = Path(tempfile.gettempdir()) / "rep_ui_unity"
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += not cond


def game() -> str:
    """Похоже на окно Game: небо, пол, игрок."""
    im = Image.new("RGB", (1024, 576), "#8fb7dd")
    d = ImageDraw.Draw(im)
    d.polygon([(0, 576), (1024, 576), (820, 300), (200, 300)], fill="#7bbf6a")
    d.rounded_rectangle((470, 210, 560, 400), 44, fill="#f2f2f0")
    d.rectangle((640, 330, 720, 400), fill="#c9743f")
    out = io.BytesIO()
    im.save(out, "PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


TASK = "Сделать, чтобы Player бегал на WASD и прыгал по пробелу: скрипт PlayerMove, Rigidbody и пол Ground. Проверить в игре, что он не проваливается."
ANSWER = core.render_reply(f"Сделаю это сам: напишу скрипт, повешу его на Player и проверю в игре.\n\n```unity\n{TASK}\n```", [], actions=core.PROGRAMS["unity"]["actions"])
KEY = ANSWER.split('data-unity="', 1)[1][:10]
CODE = """using UnityEngine;
using UnityEngine.InputSystem;

[RequireComponent(typeof(Rigidbody))]
public class PlayerMove : MonoBehaviour
{
    [SerializeField] private float speed = 6f;
    [SerializeField] private float jumpHeight = 1.5f;
}"""
INIT = """window.CALLS = []; window.NEXT = {}; window.CARD = {};
window.__info = {hotkey_display: 'F9', theme: 'classic', journals: false, cleanup: true, program: 'unity', rate_work: true, review_mode: null, show_cost: true, needs_setup: false};
const say = (n, ...a) => CALLS.push([n, ...a]);
window.pywebview = {api: {
  ready: async () => window.__info, shell_menu: async on => ({on: false, windows: true}), theme_chrome: async () => true, stop: async () => true,
  run_unity: async (k, install) => { say('run', k, install); return NEXT.run || {ok: true}; },
  stop_unity: async () => { say('stop'); return true; },
  undo_unity: async (k, sure) => { say('undo', k, sure); return sure && NEXT.sure || NEXT.undo || {ok: true, message: 'Всё снова как было.', more: false}; },
  unity_card: async k => CARD[k] || {},
  unity_state: async () => { say('state'); return NEXT.state || {state: 'closed', text: 'Не вижу открытой Unity. Открой свой проект и нажми ещё раз.'}; },
  unity_connect: async () => { say('connect'); return {ok: true}; },
  get_settings: async () => ({program: window.__info.program, base_url: 'x', api_key: 'k', model: 'm', unity_see: true, voice: {state: 'off'}, files: {models: [], indexes: []}, cleanup_tools: true, quarantine_days: 7}),
  save_settings: async d => { say('save', d.program, d.unity_see); return window.__info; },
}};"""

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

    def page(theme="classic", w=520, h=860, scale=1):
        pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=scale)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.add_init_script(INIT.replace("theme: 'classic'", f"theme: '{theme}'"))
        pg.goto((UI / "index.html").as_uri())
        pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        pg.wait_for_timeout(350)
        pg.evaluate("""([q, h]) => renderChat({id: 'c', title: 't', messages: [{role: 'user', turn: 1, text: q, atts: []}, {role: 'assistant', turn: 2, html: h}]})""",
                    ["Сделай, чтобы мой персонаж бегал и прыгал", ANSWER])
        pg.wait_for_timeout(150)
        return pg
    errs = []
    pg = page()
    calls = lambda name: [c for c in pg.evaluate("CALLS") if c[0] == name]
    text = lambda: pg.inner_text(".aiunity")
    buttons = lambda: pg.evaluate("[...document.querySelectorAll('.aiunity .aibtns button')].filter(b => !b.hidden).map(b => b.textContent)")
    check("the card waits for the button", buttons() == ["Сделать в Unity"] and "вернуть одной кнопкой" in text() and not calls("run"))

    # пакета нет
    pg.evaluate("NEXT.run = {ok: false, need: 'package', message: 'Чтобы работать в проекте «Моя игра», нужна связь с ним.'}")
    pg.click(".aiunity .airun")
    pg.wait_for_timeout(80)
    check("no link: asks, with two ways", buttons() == ["Добавить и продолжить", "Не надо"] and "нужна связь" in text())
    pg.screenshot(path=str(OUT / "ui_unity_package.png"))
    pg.click("text=Не надо")
    check("«Не надо»: as it was", buttons() == ["Сделать в Unity"] and "нужна связь" not in text())
    pg.click(".aiunity .airun")
    pg.wait_for_timeout(80)
    pg.evaluate("NEXT.run = {ok: true}")
    pg.click("text=Добавить и продолжить")
    pg.wait_for_timeout(80)
    check("she agrees: starts with the package", calls("run")[-1] == ["run", KEY, True] and buttons() == ["Работаю…", "Остановить"], str(calls("run")))

    # ход работы
    pg.evaluate("""([k, code]) => {
      app.unitySay(k, 1, 'Пишу скрипт движения и вешаю его на Player.');
      app.unityStep(k, 1, 1, {text: 'Файл PlayerMove.cs', state: 'go', code});
      app.unityStep(k, 1, 1, {text: 'Файл PlayerMove.cs', state: 'ok', code});
      app.unityStep(k, 1, 2, {text: 'Пол и Rigidbody у Player', state: 'bad', code: 'var x = 1;'});
      app.unitySay(k, 2, 'Поправляю опечатку и проверяю в игре.');
      app.unityStep(k, 2, 1, {text: 'Пол и Rigidbody у Player', state: 'ok', code: '<b>x</b>'});
      app.unityStep(k, 2, 2, {text: 'Запускаю игру и смотрю, что выйдет', state: 'go', code: ''});
    }""", [KEY, CODE])
    rows = pg.evaluate("[...document.querySelectorAll('.unstep')].map(r => [r.className.split(' ')[1], r.innerText.trim()])")
    check("steps are in their places", rows == [["ok", "Файл PlayerMove.cs"], ["bad", "Пол и Rigidbody у Player"], ["ok", "Пол и Rigidbody у Player"], ["go", "Запускаю игру и смотрю, что выйдет"]], str(rows))
    check("phrases are numbered", pg.evaluate("[...document.querySelectorAll('.aiunity .ailog > li .unsay')].map(x => x.textContent)") == ["Пишу скрипт движения и вешаю его на Player.", "Поправляю опечатку и проверяю в игре."])
    pg.click(".unstep summary >> nth=0")
    check("the code opens under its step", "jumpHeight" in text() and pg.evaluate("document.querySelectorAll('.unstep pre b').length") == 0)
    pg.screenshot(path=str(OUT / "ui_unity_work.png"))
    pg.click(".unstep summary >> nth=0")

    # карточку нарисовали заново посреди работы
    pg.evaluate("""([k, h]) => { CARD[k] = {running: true, ok: false, summary: '', end: null, log: [{n: 1, say: 'Пишу скрипт.', steps: {1: {text: 'Файл PlayerMove.cs', state: 'ok', code: 'a'}}}]};
      renderChat({id: 'c', title: 't', messages: [{role: 'user', turn: 1, text: 'q', atts: []}, {role: 'assistant', turn: 2, html: h}]}); }""", [KEY, ANSWER])
    pg.wait_for_timeout(120)
    check("drawn again while working: goes on", buttons() == ["Работаю…", "Остановить"] and "Пишу скрипт." in text() and "Файл PlayerMove.cs" in text(), str(buttons()))
    pg.click("text=Остановить")
    check("«Остановить»", len(calls("stop")) == 1 and buttons() == ["Работаю…", "Останавливаю…"])

    # итог
    END = {"back": True, "save": True, "files": ["Assets/Scripts/PlayerMove.cs", "Assets/Materials/Ground.mat"], "pic": game(), "cost": "12,40 ₽"}
    pg.evaluate("([k, e]) => app.unityDone(k, false, 'Остановлено.', e)", [KEY, END | {"pic": ""}])
    check("stopped: can go on or back", buttons() == ["Продолжить", "Вернуть как было"] and "■ Остановлено." in text())
    pg.evaluate("([k, e]) => app.unityDone(k, true, 'Player бегает на WASD и прыгает по пробелу. Скорость и высота прыжка меняются в Inspector, в PlayerMove.', e)", [KEY, END])
    pg.wait_for_timeout(120)
    check("done: result, picture, files, cost, a word about saving", buttons() == ["Сделать ещё раз", "Вернуть как было"] and "✓ Player бегает" in text() and "Ctrl+S" in text()
          and "Файлы: Scripts/PlayerMove.cs, Materials/Ground.mat." in text() and "12,40 ₽" in text() and pg.evaluate("document.querySelector('.unpic').naturalWidth") == 1024, text())
    pg.click(".unpic")
    check("the picture opens large", pg.evaluate("document.querySelector('#lb').classList.contains('open')"))
    pg.click("#lb")

    # возврат
    pg.evaluate("NEXT.undo = {ok: false, confirm: 'После этого в Unity уже что-то меняли. Вернуть?'}; NEXT.sure = {ok: true, message: 'Всё снова как было.', more: true}")
    pg.click("text=Вернуть как было")
    pg.wait_for_timeout(80)
    check("going back: her later edits are asked about", buttons() == ["Вернуть", "Оставить как есть"] and "уже что-то меняли" in text(), str(buttons()))
    pg.click("text=Оставить как есть")
    check("leaves it", buttons() == ["Сделать ещё раз", "Вернуть как было"] and "✓ Player бегает" in text())
    pg.click("text=Вернуть как было")
    pg.wait_for_timeout(80)
    pg.click(".aiunity .unbtn.airun")
    pg.wait_for_timeout(80)
    check("goes back", calls("undo")[-1] == ["undo", KEY, True] and "↺ Всё снова как было." in text() and buttons() == ["Сделать в Unity", "Вернуть и то, что было раньше"] and pg.query_selector(".unpic") is None, str(buttons()))
    pg.evaluate("NEXT.undo = {ok: false, message: 'Открой в Unity проект «Моя игра».'}")
    pg.click("text=Вернуть и то, что было раньше")
    pg.wait_for_timeout(80)
    check("could not go back: the button stays", "✕ Открой в Unity" in text() and "Вернуть как было" in buttons(), str(buttons()))
    pg.evaluate("NEXT.run = {ok: false, message: 'Подожди, репетитор ещё занят.'}")
    pg.click(".aiunity .airun >> nth=0")
    pg.wait_for_timeout(80)
    check("could not start: said why", "✕ Подожди, репетитор ещё занят." in text() and buttons() == ["Сделать в Unity"], str(buttons()))

    # настройки
    pg.click("#bSet")
    pg.wait_for_timeout(250)
    check("settings: the Unity part is there", pg.is_visible("#sUnityBox") and "Открой свой проект" in pg.inner_text("#sUnityState") and not pg.is_visible("#sUnityConnect") and pg.is_checked("#sUnitySee"))
    pg.select_option("#sProgram", "illustrator")
    check("settings: only for Unity", not pg.is_visible("#sUnityBox"))
    pg.evaluate("NEXT.state = {state: 'connect', text: 'Открыт проект «Моя игра» (Unity 6.7), но связи с ним ещё нет.'}")
    pg.select_option("#sProgram", "unity")
    pg.wait_for_timeout(80)
    check("settings: the button to link", pg.is_visible("#sUnityConnect"))
    pg.screenshot(path=str(OUT / "ui_unity_settings.png"))
    pg.click("#sUnityConnect")
    pg.evaluate("app.unityState({state: 'wait', text: 'Добавляю в проект пакет Unity Pipeline.'})")
    check("settings: linking is seen", len(calls("connect")) == 1 and "Добавляю" in pg.inner_text("#sUnityState") and not pg.is_visible("#sUnityConnect"))
    pg.evaluate("app.unityState({state: 'ready', text: 'Проект «Моя игра» (Unity 6.7): связь есть.'})")
    pg.uncheck("#sUnitySee")
    pg.click("#sSave")
    pg.wait_for_timeout(200)
    check("settings: saved", calls("save")[-1] == ["save", "unity", False], str(calls("save")))
    pg.close()

    # снимки в темах и узкое окно
    for theme, w in (("classic", 480), ("glass", 480), ("soft", 480), ("soft-mint", 480), ("clay", 480), ("sis", 480), ("classic", 360)):
        pg = page(theme, w, 900, 2)
        pg.evaluate("""([k, code, e]) => { document.querySelector('.aiunity').classList.add('began');
          app.unitySay(k, 1, 'Пишу скрипт движения и вешаю его на Player.'); app.unityStep(k, 1, 1, {text: 'Файл PlayerMove.cs', state: 'ok', code});
          app.unityStep(k, 1, 2, {text: 'Пол Ground и Rigidbody у Player', state: 'bad', code: 'x'}); app.unitySay(k, 2, 'Поправляю опечатку и проверяю в игре.');
          app.unityStep(k, 2, 1, {text: 'Пол Ground и Rigidbody у Player', state: 'ok', code: 'x'}); app.unityStep(k, 2, 2, {text: 'Запускаю игру и смотрю, что выйдет', state: 'go', code: ''});
          app.unityDone(k, true, 'Player бегает на WASD и прыгает по пробелу. Скорость и высота прыжка меняются в Inspector, в PlayerMove.', e); }""", [KEY, CODE, END])
        pg.wait_for_timeout(500)
        if theme != "classic":
            pg.click(".unstep summary >> nth=0")
        wide = pg.evaluate("[document.documentElement.scrollWidth, innerWidth, document.querySelector('.aiunity').scrollWidth - document.querySelector('.aiunity').clientWidth]")
        check(f"{theme} {w}: nothing sticks out", wide[0] <= wide[1] and wide[2] <= 1, str(wide))
        pg.evaluate("document.querySelector('.aiunity').scrollIntoView({block: 'end'})")
        pg.wait_for_timeout(150)
        pg.screenshot(path=str(OUT / f"ui_unity_{theme}_{w}.png"))
        pg.close()
    b.close()
print("page errors:", errs or "none")
print(f"fails: {fails}")
sys.exit(1 if fails or errs else 0)
