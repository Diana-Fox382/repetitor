"""Поведение голосовых кнопок интерфейса (Playwright + Chrome), с поддельным pywebview.api."""
import shutil
import tempfile
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
UI = Path(tempfile.gettempdir()) / "rep_ui_voice"
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
shutil.rmtree(UI, ignore_errors=True)
shutil.copytree(SRC / "ui", UI)
(UI / "tmp").mkdir(exist_ok=True)
Image.new("RGB", (320, 200), (230, 225, 228)).save(UI / "tmp" / "a.png")

FAKE_API = """
window.calls = [];
const rec = (name, ret) => async (...a) => { calls.push([name, ...a]); return typeof ret === 'function' ? ret(...a) : ret; };
window.pywebview = {api: {
  ready: rec('ready', {}), send: rec('send', {ok: true}), stop: rec('stop', true), mic: rec('mic', {ok: true}),
  stop_speaking: rec('stop_speaking', true), new_chat: rec('new_chat', true),
  set_muted: rec('set_muted', v => Object.assign({}, window.INFO, {voice_muted: v})),
  voice_test: rec('voice_test', {ok: true}),
  fish_try: rec('fish_try', {ok: true}),
  pick_voice_file: rec('pick_voice_file', {name: 'ivan_300e.pth', files: {models: ['ivan_300e.pth', 'other.pth'], indexes: ['ivan.index']}}),
  get_settings: rec('get_settings', () => window.SETTINGS),
  save_settings: rec('save_settings', () => window.INFO),
}};
"""
READY = {"state": "ready", "note": "", "warning": "", "can_speak": True, "can_listen": True,
         "stt": "large-v3-turbo, видеокарта", "rvc": "ivan_300e.pth", "rvc_gpu": True,
         "speakers": ["aidar", "eugene", "baya", "kseniya", "xenia"]}

r, errs = {}, []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 480, "height": 800}, device_scale_factor=2)
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.goto((UI / "index.html").as_uri())

    vis = "s => getComputedStyle(document.querySelector(s)).display !== 'none'"
    r["no backend: mic hidden"] = not pg.evaluate(f"({vis})('#bMic')")
    r["no backend: speaker hidden"] = not pg.evaluate(f"({vis})('#bVoice')")
    pg.evaluate(FAKE_API)
    info = {"hotkey_display": "F9", "hotkey_error": "", "voice_hotkey_display": "F10", "voice_hotkey_error": "",
            "on_top": True, "voice_enabled": True, "voice_muted": False, "voice_reply": "short", "voice": READY}
    pg.evaluate("i => { window.INFO = i; app.setInfo(i); }", info)
    r["ready: mic visible"] = pg.evaluate(f"({vis})('#bMic')")
    r["ready: hint mentions F10"] = "F10 спросить голосом" in pg.inner_text("#hint")
    r["empty state voice line visible"] = pg.evaluate(f"({vis})('.empty .vonly')")

    pg.screenshot(path=str(OUT / "voice_empty.png"))
    pg.evaluate("app.voiceState('listening')")
    r["listening bar"] = pg.inner_text("#vtxt").startswith("Слушаю") and pg.evaluate("document.querySelector('#bMic').classList.contains('listening')")
    pg.click("#vbtn")
    r["'Готово' stops recording"] = pg.evaluate("calls.some(c => c[0] === 'mic')")
    pg.evaluate("app.voiceState('recognizing')")
    r["recognizing bar"] = pg.inner_text("#vtxt").startswith("Разбираю") and not pg.evaluate(f"({vis})('#vbtn')")
    asleep = dict(READY, state="sleep", can_speak=False, can_listen=True, stt="", note="")
    pg.evaluate("s => app.setVoice(Object.assign({}, s, {state: 'loading'}))", asleep)
    r["recognizing, but the voice is still waking up: said so"] = pg.inner_text("#vtxt").startswith("Вопрос записан. Просыпаюсь")
    pg.evaluate("s => app.setVoice(s)", READY)
    r["awake: the bar goes on by itself"] = pg.inner_text("#vtxt").startswith("Разбираю")
    pg.evaluate("app.voiceState('idle')")
    pg.evaluate("s => app.setVoice(s)", asleep)
    r["asleep: one can ask by voice as usual"] = "F10 спросить голосом" in pg.inner_text("#hint") and pg.evaluate(f"({vis})('#bMic')") and not pg.evaluate("document.querySelector('#bMic').classList.contains('off') || document.querySelector('#bVoice').classList.contains('muted')")
    pg.evaluate("calls.length = 0; window.pywebview.api.voice_soon = async () => { calls.push(['voice_soon']); return true; }; 0")
    pg.keyboard.press("Escape")
    pg.focus("#in")
    pg.keyboard.type("Как сделать")
    r["asleep and she types a question: woken once, beforehand"] = pg.evaluate("calls.filter(c => c[0] === 'voice_soon').length") == 1
    pg.evaluate("S.woken = 0; S.info.voice_muted = true; calls.length = 0")
    pg.keyboard.type(" тень")
    r["answers are silent: left to sleep"] = pg.evaluate("calls.filter(c => c[0] === 'voice_soon').length") == 0
    pg.evaluate("S.info.voice_muted = false")
    pg.fill("#in", "")
    pg.evaluate("s => app.setVoice(s)", READY)
    r["bar hidden when idle"] = not pg.evaluate("document.querySelector('#vbar').classList.contains('show')")

    # вопрос голосом: картинка + текст сразу уходят
    pg.evaluate("app.voiceQuestion('Как сделать острый кончик?', [{id:'a', url:'tmp/a.png', w:320, h:200, label:'окно «Illustrator»'}], true)")
    pg.wait_for_timeout(100)
    sent = pg.evaluate("calls.filter(c => c[0] === 'send').slice(-1)[0]")
    r["voice question sent with snapshot"] = sent[:3] == ["send", "Как сделать острый кончик?", ["a"]] and sent[3:4] == [None]
    r["user bubble shows text and thumb"] = pg.evaluate("(() => { const u = [...document.querySelectorAll('.msg.user')].pop(); return [u.querySelector('.bubble').textContent, !!u.querySelector('.thumbs img')]; })()") == ["Как сделать острый кончик?", True]
    # пока идёт устная часть, показываем точки
    pg.evaluate("app.onChunk('```speak\\nСмотри, кончик круглый.')")
    r["typing dots during speak block"] = pg.evaluate("!!document.querySelector('.msg.ai:last-child .typing') && !document.querySelector('.msg.ai:last-child .streaming')")
    pg.evaluate("app.onChunk('\\n```\\n\\nПодробно: выдели линию.')")
    r["speak block hidden while streaming"] = pg.evaluate("document.querySelector('.msg.ai:last-child .streaming').textContent") == "Подробно: выдели линию."
    pg.evaluate("app.speaking(true)")
    r["speaking bar"] = pg.inner_text("#vtxt") == "Отвечаю голосом" and pg.inner_text("#vbtn") == "Тише"
    pg.screenshot(path=str(OUT / "voice_speaking.png"))
    # перебиваем ответ новым вопросом голосом
    pg.evaluate("calls.length = 0; app.voiceQuestion('А как сделать скругление?', [], true)")
    pg.wait_for_timeout(50)
    r["interrupt: current answer stopped"] = pg.evaluate("calls.some(c => c[0] === 'stop') && !calls.some(c => c[0] === 'send')")
    pg.evaluate("app.onDone('<p>Ответ.</p>', 'Ответ остановлен.')")
    pg.wait_for_timeout(150)
    r["interrupt: pending question sent after stop"] = pg.evaluate("calls.filter(c => c[0] === 'send').map(c => c[1])") == ["А как сделать скругление?"]
    pg.evaluate("app.onDone('<p>Готово.</p>', '')")
    pg.click("#vbtn")
    r["'Тише' stops speech"] = pg.evaluate("calls.some(c => c[0] === 'stop_speaking')")
    pg.evaluate("app.speaking(false)")
    pg.evaluate("calls.length = 0; app.speaking(true)")
    pg.keyboard.press("Escape")
    r["Esc stops speech"] = pg.evaluate("calls.some(c => c[0] === 'stop_speaking')")
    pg.evaluate("app.speaking(false)")
    # без автоотправки: текст в поле ввода
    pg.evaluate("calls.length = 0; app.voiceQuestion('Поправлю сама', [], false)")
    r["no auto-send: text goes to input"] = pg.input_value("#in") == "Поправлю сама" and not pg.evaluate("calls.some(c => c[0] === 'send')")
    pg.fill("#in", "")
    # динамик
    pg.click("#bVoice")
    pg.wait_for_timeout(50)
    r["speaker toggles mute"] = pg.evaluate("calls.some(c => c[0] === 'set_muted' && c[1] === true)") and pg.evaluate("document.querySelector('#bVoice').classList.contains('muted')")
    # кнопка микрофона с ошибкой от программы
    pg.evaluate("window.pywebview.api.mic = async () => ({error: 'Распознавание речи ещё загружается, подожди немного.'})")
    pg.click("#bMic")
    pg.wait_for_timeout(100)
    r["mic error shown as toast"] = "загружается" in pg.inner_text("#toast")

    # настройки: голос установлен и готов
    settings = {"api_format": "openai", "base_url": "https://x/v1", "api_key": "k", "model": "m", "hotkey": "F9",
                "voice_enabled": True, "voice_hotkey": "F10", "voice_reply": "short", "voice_auto_send": True,
                "tts_speaker": "aidar", "rvc_model": "ivan_300e.pth", "rvc_index": "ivan.index", "rvc_pitch": 3,
                "rvc_index_rate": 0.66, "stt_model": "auto", "voice": READY,
                "files": {"models": ["ivan_300e.pth"], "indexes": ["ivan.index"]}}
    pg.evaluate("s => { window.SETTINGS = s; }", settings)
    pg.click("#bSet")
    pg.wait_for_timeout(150)
    r["settings: model selected"] = pg.input_value("#vModel") == "ivan_300e.pth" and pg.input_value("#vIndex") == "ivan.index"
    r["settings: speaker labels"] = "Айдар" in pg.inner_text("#vSpk")
    r["settings: status text"] = "ivan_300e.pth" in pg.inner_text("#vStatus") and "large-v3-turbo" in pg.inner_text("#vStatus")
    r["settings: pitch/rate"] = pg.input_value("#vPitch") == "3" and pg.inner_text("#vRateV") == "0.66"
    pg.locator("#vRate").fill("0.5")
    r["rate label follows slider"] = pg.inner_text("#vRateV") == "0.50"
    pg.click("#vModelAdd")
    pg.wait_for_timeout(100)
    r["file picker refreshes list"] = pg.evaluate("[...document.querySelectorAll('#vModel option')].map(o => o.value)") == ["", "ivan_300e.pth", "other.pth"]
    pg.click("#vTest")
    pg.wait_for_timeout(100)
    test_call = pg.evaluate("calls.filter(c => c[0] === 'voice_test').slice(-1)[0]")
    r["voice test sends form"] = bool(test_call) and test_call[1]["rvc_pitch"] == 3 and test_call[1]["rvc_index_rate"] == 0.5
    pg.locator("#set .card").evaluate("e => e.scrollIntoView()")
    pg.evaluate("document.querySelector('#set').scrollTop = document.querySelector('#vStatus').offsetTop - 60")
    pg.screenshot(path=str(OUT / "voice_settings.png"))
    pg.click("#sSave")
    pg.wait_for_timeout(100)
    saved = pg.evaluate("calls.filter(c => c[0] === 'save_settings').slice(-1)[0]")
    r["the voice is not kept ready unless asked"] = bool(saved) and saved[1]["voice_keep"] is False
    r["save includes voice fields"] = bool(saved) and saved[1]["voice_hotkey"] == "F10" and saved[1]["rvc_model"] == "ivan_300e.pth" and saved[1]["model"] == "m"
    r["program defaults to illustrator"] = bool(saved) and saved[1]["program"] == "illustrator"
    pg.evaluate("s => { window.SETTINGS = s; }", dict(settings, program="1c", voice_keep=True, voice=asleep))
    pg.click("#bSet")
    pg.wait_for_timeout(150)
    r["asleep: the settings say it in words"] = "спит и не занимает память" in pg.inner_text("#vStatus") and pg.is_checked("#vKeep") and "bad" not in pg.get_attribute("#vStatus", "class")
    pg.evaluate("s => { app.setVoice(s); document.querySelector('#vOn').scrollIntoView({block: 'start'}); }", dict(asleep, note="голос неожиданно закрылся. Он запустится снова, когда понадобится"))
    r["and what went wrong last time"] = "В прошлый раз голос неожиданно закрылся" in pg.inner_text("#vStatus")
    pg.evaluate("s => app.setVoice(s)", asleep)
    pg.screenshot(path=str(OUT / "voice_keep.png"))
    r["program 1c shown in settings"] = pg.input_value("#sProgram") == "1c"
    pg.click("#sSave")
    pg.wait_for_timeout(100)
    saved = pg.evaluate("calls.filter(c => c[0] === 'save_settings').slice(-1)[0]")
    r["kept ready: saved"] = bool(saved) and saved[1]["voice_keep"] is True
    r["program 1c saved"] = bool(saved) and saved[1]["program"] == "1c"

    # движок Fish Audio
    size_before = pg.viewport_size
    fish_ready = dict(READY, engine="fish", fish="0123456789abcdef0123456789abcdef", fish_error="", fish_model="s2.1-pro-free")
    pg.evaluate("s => { window.SETTINGS = s; }", dict(settings, tts_engine="fish", fish_api_key="key123",
                                                     fish_voice="0123456789abcdef0123456789abcdef", voice=fish_ready,
                                                     fish_model="s2.1-pro-free", fish_pitch=-2.5, fish_speed=0.9,
                                                     voice_presets={"active": "a", "teachers": {}, "items": [{"id": "a", "name": "Lain"}]},
                                                     rvc_model="ivan_300e.pth"))
    pg.click("#bSet")
    pg.wait_for_timeout(150)
    r["fish: fields shown, RVC hidden"] = pg.evaluate(f"({vis})('.fishonly')") and not pg.evaluate(f"({vis})('.rvconly')")
    r["fish: key and voice filled"] = pg.input_value("#vFishKey") == "key123" and pg.input_value("#vFishVoice").startswith("01234567")
    r["fish: speaker label is fallback"] = "Запасной" in pg.inner_text("#vSpkLabel")
    r["fish: label names RVC used in fallback"] = "через модель ivan_300e" in pg.inner_text("#vSpkLabel")
    r["fish: status line"] = "Fish Audio" in pg.inner_text("#vStatus")
    r["fish: one button to listen, not two"] = pg.is_visible("#vFishTry") and not pg.is_visible("#vTest")
    pg.evaluate("$('#vTest').onclick()")
    pg.wait_for_timeout(100)
    tc = pg.evaluate("calls.filter(c => c[0] === 'voice_test').slice(-1)[0]")
    r["fish: form sends engine, key, voice"] = bool(tc) and tc[1]["tts_engine"] == "fish" and tc[1]["fish_api_key"] == "key123"
    r["fish: model, pitch and speed are sent"] = bool(tc) and (tc[1]["fish_model"], tc[1]["fish_pitch"], tc[1]["fish_speed"]) == ("s2.1-pro-free", -2.5, 0.9)
    r["fish: sliders say it in words"] = pg.inner_text("#vFishPitchV") == "ниже на 2,5" and pg.inner_text("#vFishSpeedV") == "0,9×"
    r["fish: who speaks is written next to them"] = "Сейчас говорит Fish Audio, модель s2.1-pro-free" in pg.inner_text("#vFishNote")
    pg.evaluate("() => { const e = $('#vFishPitch'); e.value = -4; e.dispatchEvent(new Event('input', {bubbles: true})); }")
    pg.click("#vFishTry")
    r["fish: listening needs no saving"] = pg.evaluate("calls.filter(c => c[0] === 'fish_try').slice(-1)[0]") == ["fish_try", -4, 0.9]
    n_try = pg.evaluate("calls.filter(c => c[0] === 'fish_try').length")
    pg.select_option("#vFishModel", "s3-pro-free")
    pg.click("#vFishTry")
    r["fish: another model has to be saved first"] = pg.evaluate("calls.filter(c => c[0] === 'fish_try').length") == n_try and "сначала сохрани" in pg.inner_text("#toast")
    pg.click("#vFishReset")
    r["fish: back to its own sound"] = pg.inner_text("#vFishPitchV") == "обычная" and pg.inner_text("#vFishSpeedV") == "обычный"
    pg.set_viewport_size({"width": 380, "height": 700})
    wide, bar, near = [], [], []
    for t in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        pg.evaluate("t => { applyTheme(t); document.querySelector('#vFishModel').scrollIntoView({block: 'start'}); }", t)
        pg.wait_for_timeout(250)
        if pg.evaluate("[...document.querySelectorAll('.fishonly *')].some(e => e.getBoundingClientRect().right > 380)"):
            wide.append(t)
        box = lambda q: pg.evaluate("q => { const r = document.querySelector(q).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }", q)
        a, b2, sl = box("#vFishTry"), box("#vPresetSave"), box("#vFishSpeed")
        near.append(abs(a[1] - b2[1]) < 2 and b2[0] - a[2] < 20 and a[1] - sl[3] < 70 and box("#vPresetUndo")[2] <= 380)
        pg.screenshot(path=str(OUT / f"voice_fish_{t}.png"))
        for where in (0, 900, 99999):
            pg.evaluate("y => { document.querySelector('#set').scrollTop = y; }", where)
            pg.wait_for_timeout(60)
            c, card = box("#sSave"), box("#set > .card")
            on_top = pg.evaluate("([x, y]) => document.elementFromPoint(x, y)?.id", [(c[0] + c[2]) / 2, (c[1] + c[3]) / 2])
            bar.append(on_top == "sSave" and c[3] <= 700 and c[1] > 600 and box("#setBar")[3] <= card[3] + 1 and box("#setBar")[2] <= card[2] + 1)
            pg.screenshot(path=str(OUT / f"set_bar_{t}_{where}.png"))
    r["save voice stands next to listen, right under the sliders, in every theme"] = len(near) == 6 and all(near)
    r["«Сохранить» is on the screen at the top, in the middle and at the end of the settings"] = len(bar) == 18 and all(bar)
    r["fish: fits the narrow window in every theme"] = not wide
    pg.evaluate("applyTheme('classic')")
    pg.fill("#vPresetName", "Другое имя")
    pg.click("#sSave")
    pg.wait_for_timeout(100)
    r["«Сохранить» refuses: the reason is on the screen, wherever it is scrolled"] = "Сохранить голос" in pg.inner_text("#toast") and pg.is_visible("#sSave")
    pg.evaluate("VP.nameDirty = VP.dirty = false")
    pg.set_viewport_size(size_before)
    pg.select_option("#vEngine", "silero")
    pg.select_option("#vModel", "")
    pg.select_option("#vEngine", "fish")
    r["fish: no model -> plain Silero label"] = "через модель" not in pg.inner_text("#vSpkLabel") and "Silero" in pg.inner_text("#vSpkLabel")
    pg.select_option("#vEngine", "silero")
    r["switch back: RVC shown, fish hidden"] = pg.evaluate(f"({vis})('.rvconly')") and not pg.evaluate(f"({vis})('.fishonly')")
    pg.evaluate("v => app.setVoice(v)", dict(fish_ready, fish="", fish_error="Fish Audio: ключ API не подошёл. Пока говорит Silero"))
    r["fish error shown"] = "ключ API не подошёл" in pg.inner_text("#vStatus") and "ключ API не подошёл" in pg.evaluate("$('#vFishNote').textContent")
    pg.keyboard.press("Escape")

    # голос не установлен
    missing = dict(READY, state="missing", can_speak=False, can_listen=False, missing=["torch", "faster-whisper"])
    pg.evaluate("i => app.setInfo(i)", {"app_dir": "C:\\repetitor\\repetitor"})
    pg.evaluate("v => app.setVoice(v)", missing)
    r["missing: hint without F10"] = "F10" not in pg.inner_text("#hint")
    r["missing: mic hidden? (shown dimmed)"] = pg.evaluate("document.querySelector('#bMic').classList.contains('off')")
    pg.evaluate("s => { window.SETTINGS = s; }", dict(settings, voice=missing))
    pg.click("#bSet")
    pg.wait_for_timeout(100)
    r["missing: settings explain install"] = "install_voice.bat" in pg.inner_text("#vStatus")
    st = pg.inner_text("#vStatus")
    r["missing: lists packages and folder"] = "torch, faster-whisper" in st and "C:\\repetitor\\repetitor" in st
    pg.keyboard.press("Escape")
    loading = dict(READY, state="loading", note="скачиваю русский голос Silero…", can_listen=False, stt="загружается…")
    pg.evaluate("v => app.setVoice(v)", loading)
    r["loading: hint says loading"] = "голос загружается" in pg.inner_text("#hint")
    b.close()

bad = [k for k, v in r.items() if not v]
for k, v in r.items():
    print(("OK   " if v else "FAIL ") + k)
print("page errors:", errs or "none")
sys.exit(1 if bad or errs else 0)
