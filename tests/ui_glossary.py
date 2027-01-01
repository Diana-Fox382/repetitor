"""Словарик и новелла в окне переводчика: записать слова и имена, завести новеллу, поправить перевод на снимке, запомнить слово,
строчки «[+]» от модели, все темы в самом узком окне.

Настоящий tutor.Api и окно в браузере. Подделаны провайдер (сначала забывает о словарике, потом исправляется) и чтение текста."""
import base64
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.gettempdir()) / "rep_ui_glossary"
shutil.rmtree(TMP, ignore_errors=True)
APP = TMP / "app"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", "tests", "models", "config.json", "state.json", "glossary.json",
                                                         "swipe", "*.log", "history", "journals"))
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
sys.path[:0] = [str(APP), str(Path(__file__).resolve().parent)]
from painter_server import Provider, png  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


BAD = {"Milk went to the garden.": "Молоко ушло в сад.", "Open Unity": "Открой Единство", "Cancel": "Отмена", "Kaede is waiting for Milk.": "Каэдэ ждёт Молоко."}
GOOD = {"Milk went to the garden.": "Молочко ушла в сад.", "Open Unity": "Открой Unity", "Kaede is waiting for Milk.": "Каэдэ ждёт Молочко."}


def numbered(ask):
    if ask.get("get"):
        return None
    said = ask["fields"]["messages"][-1]["content"]
    said = said if isinstance(said, str) else " ".join(p.get("text", "") for p in said)
    rows = re.findall(r"(?m)^\[(\d+)\] (.*?)(?: \{\d+\})?$", said)
    if not rows:
        if "не переводи" in said:
            return 200, {"choices": [{"message": {"content": "Тогда так: **Milk went to the garden** это «Молочко ушла в сад».\n\n[+] Milk = Молочко | кошка, она\n[+] Blender = не переводить"}, "finish_reason": "stop"}]}
        return None
    know = GOOD if "словарик был нарушен" in said else BAD
    text = "\n".join(f"[{n}] {know.get(src.replace(' / ', ' '), '=')}" for n, src in rows)
    if "Kaede" in said and "[*]" in ask["fields"]["messages"][0]["content"]:
        text += "\n[*] Kaede = Каэдэ | одноклассница, она"
    return 200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 500, "completion_tokens": 90}}


pr = Provider()
pr.models = ["gpt-6.2-sol"]
pr.words = "Просто ответ."
pr.rules = [numbered]
(APP / "config.json").write_text(json.dumps({"update_check": False, "voice_enabled": False, "stream": False, "active_profile": "talk", "connection_profiles": [
    {"id": "talk", "name": "DDTokens", "api_format": "openai", "base_url": pr.url, "api_key": "k1", "active_model": "m",
     "models": [{"id": "m", "name": "", "model": "gpt-6.2-sol"}]}]}), "utf-8")
import ocr  # noqa: E402
import overlay  # noqa: E402
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
js = queue.Queue()


class Window:
    on_top = True

    def evaluate_js(self, code):
        js.put(code)


def page(texts, size=(760, 330)):
    """Снимок с надписями и места его строк, как их нашло бы чтение."""
    im = Image.new("RGB", size, (40, 42, 54))
    d, lines = ImageDraw.Draw(im), []
    for i, t in enumerate(texts):
        f = overlay.font(18, False)
        x, y = 30, 34 + i * 62
        d.text((x, y), t, fill=(235, 235, 240), font=f)
        l, tt, r, b = d.textbbox((x, y), t, font=f)
        lines.append(ocr.Line((l - 5, tt - 5, r + 5, b + 5), t, .99))
    return im, lines


class Reader:
    lines_, reads = [], 0

    def lines(self, img, scale=1.0, stop=lambda: False):
        Reader.reads += 1
        return list(self.lines_)

    def warm(self):
        pass

    def wake(self):
        pass

    def close(self):
        pass


ocr.ready = lambda folder=None: True
api = tutor.Api()
api._window, api._reader = Window(), Reader()
api._started.set()
NAMES = [n for n in dir(api) if not n.startswith("_") and callable(getattr(api, n))]
book = lambda ident: {w["source"]: w for w in (json.loads((APP / "glossary.json").read_text("utf-8"))["books"] if (APP / "glossary.json").exists() else [])
                      for w in ()} or {w["source"]: w for b in json.loads((APP / "glossary.json").read_text("utf-8"))["books"] if b["id"] == ident for w in b["words"]}

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("REPETITOR_TEST_BROWSER", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 480, "height": 800})
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.expose_function("pyCall", lambda n, a: getattr(api, n)(*a))
    pg.add_init_script("window.pywebview = {api: Object.fromEntries(" + json.dumps(NAMES) + ".map(n => [n, (...a) => pyCall(n, a)]))};")

    def live(ms=150):
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            while not js.empty():
                pg.evaluate(js.get())
            pg.wait_for_timeout(15)

    def until(cond, what, sec=12):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            live(30)
            if cond():
                live(100)
                return
        raise AssertionError(what)

    def load():
        pg.goto((APP / "ui" / "index.html").as_uri())
        pg.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        live(400)

    def attach(texts):
        img, Reader.lines_ = page(texts)
        a = api.add_image("data:image/png;base64," + base64.b64encode(png(img)).decode(), "вставленная картинка")
        pg.evaluate("a => app.addAttachment(a, true)", a)
        live(60)
        pg.keyboard.press("Enter")
        until(lambda: not pg.evaluate("S.busy"), "answer")

    count = lambda s: pg.locator(s).count()
    text = lambda s: " ".join(pg.inner_text(s).split())
    rows = lambda: [" ".join(x.split()) for x in pg.locator("#dList .dwt").all_inner_texts()]
    ctx.route("**/ui/tmp/*", lambda r: r.fulfill(path=str(APP / "ui" / "tmp" / r.request.url.rsplit("/", 1)[1])))
    load()
    pg.click("#bTr")
    live(300)

    # ---------------------------------------------------------------- общие слова
    check("no novel: no strip", not pg.is_visible("#trBook"))
    pg.click("#tDict")
    live(200)
    check("the dictionary opens on the words that always work", pg.is_visible("#dict.open") and pg.get_attribute("#dict .ctab.on", "data-dict") == "all" and "Пока пусто" in text("#dList") and not pg.is_visible("#dPick"))
    pg.click("#dAdd")
    live(80)
    check("nothing written: it asks for the word", "Впиши слово" in text("#toast") and not (APP / "glossary.json").exists())
    pg.fill("#dFrom", "Unity")
    pg.fill("#dNote", "программа")
    pg.keyboard.press("Enter")
    live(200)
    check("an exception: «не переводить», the form is ready for the next one", rows() == ["Unity не переводить программа"] and pg.input_value("#dFrom") == "" and pg.evaluate("document.activeElement.id") == "dFrom", rows())
    pg.click("#dList .dwt")
    live(80)
    check("a click on a word brings it to the form", pg.input_value("#dFrom") == "Unity" and pg.inner_text("#dAdd") == "Сохранить" and pg.is_visible("#dUndo"))
    pg.fill("#dNote", "программа для игр")
    pg.click("#dAdd")
    live(200)
    check("corrected, not doubled", rows() == ["Unity не переводить программа для игр"] and book("common")["Unity"]["note"] == "программа для игр" and pg.inner_text("#dAdd") == "Добавить", rows())
    pg.screenshot(path=str(OUT / "ui_glossary_all.png"))

    # ---------------------------------------------------------------- новелла
    pg.click("#dict .ctab[data-dict=novel]")
    live(80)
    check("the novel tab explains what it is for", "помнит своих героев" in text("#dHint") and not pg.is_visible("#dWords") and pg.input_value("#dBook") == "")
    pg.click("#dNew")
    pg.fill("#dNewName", "Лес Теней")
    pg.keyboard.press("Enter")
    live(300)
    novel = json.loads((APP / "config.json").read_text("utf-8"))["translator_book"]
    check("a new novel is on at once", novel and pg.locator("#dBook option:checked").inner_text() == "Лес Теней" and pg.is_visible("#dNovel") and pg.is_checked("#dLearn") and "запомню" in text("#dTail"))
    pg.fill("#dAbout", "Тёплая сказка. Молочко: кошка, говорит о себе «я сама».")
    pg.fill("#dFrom", "Milk")
    pg.fill("#dTo", "Молочко")
    pg.fill("#dNote", "кошка, она")
    pg.click("#dAdd")
    live(300)
    check("its words and its story are kept apart from the common ones", list(book(novel)) == ["Milk"] and book(novel)["Milk"]["lang"] == "ru" and list(book("common")) == ["Unity"]
          and "Тёплая сказка" in api._glossary.book(novel)["about"], str(book(novel)))
    pg.screenshot(path=str(OUT / "ui_glossary_novel.png"))
    pg.keyboard.press("Escape")
    live(80)
    check("Esc closes the panel, the strip says which novel is on", not pg.is_visible("#dict") and pg.is_visible("#trBook") and text("#trBook").startswith("Новелла Лес Теней"), text("#trBook"))

    # ---------------------------------------------------------------- снимок: словарик соблюдается, даже если модель о нём забыла
    pr.seen.clear()
    attach(["Milk went to the garden.", "Open Unity", "Cancel", "Kaede is waiting for Milk."])
    asked = [r["fields"]["messages"] for r in pr.seen if not r.get("get")]
    system = asked[0][0]["content"]
    check("the model gets the words, the novel and how to write down new names", all(x in system for x in ("- Unity: не переводить (программа для игр)", "- Milk → Молочко (кошка, она)", "«Лес Теней»", "Тёплая сказка", "[*] Kaede", "русский")) and not re.search(r"\{[а-я]", system), system[-1500:])
    check("it forgot about them: only the wrong lines are asked again, once", len(asked) == 2 and all(x in asked[1][1]["content"] for x in ("словарик был нарушен", "Milk went", "Open Unity", "Kaede is")) and "Cancel" not in asked[1][1]["content"], [a[1]["content"] for a in asked])
    pg.click(".trdo button:has-text('Текстом')")
    live(300)
    check("the result keeps the dictionary", all(x in text(".trpairs") for x in ("Молочко ушла в сад.", "Открой Unity", "Каэдэ ждёт Молочко.", "Отмена")) and "Единство" not in text(".trpairs"), text(".trpairs"))
    check("a new name was found and is shown", text(".trwords") == "Новые имена: Kaede → Каэдэ ✕" and book(novel)["Kaede"]["by"] == "found" and book(novel)["Kaede"]["note"] == "одноклассница, она", text(".trwords"))
    check("the lines are remembered for the next pages", api._glossary.tail(novel)[0] == ("Milk went to the garden.", "Молочко ушла в сад.") and len(api._glossary.tail(novel)) == 2, api._glossary.tail(novel))

    # ---------------------------------------------------------------- поправить перевод
    n, was = len(pr.seen), pg.get_attribute(".trpic", "data-pic")
    fix = lambda label: pg.locator(".trpairs p", has=pg.locator("span", has_text=label)).first
    before = Image.open(APP / "ui" / api._store.get(was).url).convert("RGB")
    fix("Cancel").locator(".trfix").click()
    live(60)
    pg.keyboard.type("Отменить")
    pg.screenshot(path=str(OUT / "ui_glossary_edit.png"))
    pg.keyboard.press("Enter")
    until(lambda: pg.get_attribute(".trpic", "data-pic") != was, "redrawn")
    live(300)
    now = pg.get_attribute(".trpic", "data-pic")
    after = Image.open(APP / "ui" / api._store.get(now).url).convert("RGB")
    diff = [i for i in range(4) if before.crop((0, 24 + i * 62, 760, 76 + i * 62)).tobytes() != after.crop((0, 24 + i * 62, 760, 76 + i * 62)).tobytes()]
    check("the picture is redrawn without the model, only that label changed", len(pr.seen) == n and diff == [2] and Reader.reads == 1, (diff, Reader.reads))
    check("a short label goes to the dictionary by itself, and it can be undone", "В словарике: Cancel → Отменить" in text(".trkeep") and book(novel)["Cancel"]["target"] == "Отменить" and pg.is_visible(".trkeep .qlink"), text(".trkeep"))
    turn = next(t for t in reversed(api._conv.all_turns()) if t.role == "assistant")
    check("history and the model see the corrected words", "Cancel → Отменить" in turn.text and turn.data["pictures"][0]["id"] == now and [r.id for r in turn.images] == [now])
    fix("Milk went").locator(".trfix").click()
    live(60)
    pg.fill(".tredit textarea", "Молочко ушла в садик.")
    pg.click(".tredit .btn.primary")
    until(lambda: count(".trkeepw button") > 0, "suggestion")
    check("one word in a phrase was changed: it asks which one it was", pg.input_value(".trkeep input") == "садик" and pg.locator(".trkeepw button").all_inner_texts() == ["Milk", "went", "to", "the", "garden"], text(".trkeep"))
    pg.screenshot(path=str(OUT / "ui_glossary_keep.png"))
    pg.click(".trkeepw button:has-text('garden')")
    live(200)
    check("chosen: remembered", book(novel)["garden"]["target"] == "садик" and "garden → садик" in text(".trkeep"))
    fix("Open Unity").locator(".trfix").click()
    live(60)
    pg.keyboard.press("Escape")
    live(60)
    check("changed her mind: nothing happens", count(".tredit") == 0 and "Открой Unity" in text(".trpairs"))
    pr.seen.clear()
    attach(["Cancel", "Open Unity"])
    asked = [r["fields"]["messages"][-1]["content"] for r in pr.seen]
    check("next time her word is put at once, the model is asked only about the rest", all("Cancel" not in x for x in asked) and any("Open Unity" in x for x in asked)
          and [q[1] for q in next(t for t in reversed(api._conv.all_turns()) if t.role == "assistant").data["pictures"][0]["pairs"]] == ["Отменить", "Открой Unity"], asked)

    # ---------------------------------------------------------------- разговор
    pg.click("#trBookOut")
    live(200)
    check("the novel is off, but not lost", not pg.is_visible("#trBook") and api._book() == "" and api._glossary.has(novel))
    pg.click("#bNew")
    live(200)
    pr.seen.clear()
    pg.fill("#in", "Milk это имя кошки, не переводи его, и Blender тоже")
    pg.keyboard.press("Enter")
    until(lambda: not pg.evaluate("S.busy"), "answer")
    system = pr.seen[-1]["fields"]["messages"][0]["content"]
    check("in a talk the common words go with the instructions, the novel does not", "- Unity: не переводить" in system and "Лес Теней" not in system and "[+] Молочко" in system and "[*]" not in system)
    check("the lines for the dictionary are not in the answer", "[+]" not in text(".msg.ai .md") and "Молочко ушла в сад" in text(".msg.ai .md"), text(".msg.ai .md"))
    check("they are written down and shown under it", text(".trwords") == "В словарике: Milk → Молочко ✕ Blender, не переводить ✕" and book("common")["Milk"]["target"] == "Молочко" and book("common")["Blender"]["target"] == "", text(".trwords"))
    pg.click(".trw:has-text('Blender') .trwx")
    live(150)
    check("one is removed right there", "Blender" not in book("common") and count(".trw") == 1)
    pg.click(".trw button >> nth=0")
    live(250)
    check("a click opens it in the dictionary", pg.is_visible("#dict.open") and pg.input_value("#dFrom") == "Milk" and pg.input_value("#dTo") == "Молочко")
    pg.click("#dClose")
    cid = api._chat_id
    load()
    pg.click("#bTr")
    live(300)
    check("the talk is back: what was written down is still shown", text(".trwords") == "В словарике: Milk → Молочко ✕", text("#log")[-200:])

    # ---------------------------------------------------------------- удалить новеллу
    pg.click("#tDict")
    pg.click("#dict .ctab[data-dict=novel]")
    pg.select_option("#dBook", novel)
    live(200)
    check("the novel is switched on again with all its words", len(rows()) == 4 and rows()[-1] == "Kaede → Каэдэ одноклассница, она · нашлось само" and "Помню последние реплики" in text("#dTail"), rows())
    pg.click("#dForget")
    live(150)
    check("its memory can be cleared", api._glossary.tail(novel) == [] and "запомню" in text("#dTail"))
    pg.click("#dDrop")
    live(60)
    check("deleting asks twice", "Точно" in pg.inner_text("#dDrop") and api._glossary.has(novel))
    pg.click("#dDrop")
    live(200)
    check("deleted: ordinary translation again", not api._glossary.has(novel) and pg.input_value("#dBook") == "" and list(book("common")) == ["Unity", "Milk"])
    check("no errors in the window", errs == [], str(errs))

    # ---------------------------------------------------------------- все темы в самом узком окне
    ident = api._glossary.add("Очень длинное название новеллы про лес, тени и кошку Молочко")
    for s, t, q, by in (("Milk", "Молочко", "кошка, она, говорит о себе в женском роде", "me"), ("Unity", "", "программа", "me"), ("Kaede", "Каэдэ", "одноклассница", "found"), ("Shadow Forest", "Лес Теней", "", "found")):
        api._glossary.put(ident, s, t, q, by)
    api._glossary.edit(ident, about="Тёплая сказка, все на «ты».")
    api._glossary.remember(ident, [("Where have you been?", "Где ты была?")])
    api._cfg["translator_book"] = ident
    pg.set_viewport_size({"width": 380, "height": 760})
    for theme in ("classic", "glass", "soft", "soft-mint", "clay", "sis"):
        api._cfg |= {"theme": theme}
        api._space, api._spaces["translate"] = "chat", api._new_translation()
        load()
        pg.click("#bTr")
        live(300)
        fits = """() => { const out = [], w = innerWidth; for (const s of ['#tbar', '#tDict', '#tSet', '#trBook', '#trBookOut', '.trwords', '.trpairs', '.trkeep', '.trpic']) { const e = document.querySelector(s); if (!e) continue; const b = e.getBoundingClientRect(); if (b.width && (b.left < 0 || b.right > w + .5)) out.push([s, b.left, b.right]); }
            const t = document.querySelector('#tTitle').getBoundingClientRect(), d = document.querySelector('#tDict').getBoundingClientRect(), g = document.querySelector('#tSet').getBoundingClientRect(); if (t.right > d.left + 1 || d.right > g.left + 1 || Math.abs(d.top - g.top) > 2) out.push(['header', t.right, d.left]);
            if (document.querySelector('#tTitle b').scrollWidth > document.querySelector('#tTitle').clientWidth + 1) out.push('title is cut');
            if (document.documentElement.scrollWidth > w) out.push('page'); if (log.scrollWidth > log.clientWidth + 1) out.push('log'); return out; }"""
        attach(["Kaede is waiting for Milk.", "Milk went to the garden."])
        pg.click(".trdo button:has-text('Текстом')")
        live(200)
        fix("Milk went").locator(".trfix").click()
        pg.fill(".tredit textarea", "Молочко ушла в садик.")
        pg.click(".tredit .btn.primary")
        until(lambda: count(".trkeepw button") > 0, "suggestion")
        live(400)
        r = pg.evaluate(fits)
        check(f"{theme}: the strip, the corrections and the header fit", r == [], str(r))
        pg.screenshot(path=str(OUT / f"ui_glossary_{theme}_chat.png"))
        pg.click("#trBookName")
        live(500)
        r = pg.evaluate("""() => { const c = document.querySelector('#dict .card').getBoundingClientRect(), out = []; for (const e of document.querySelectorAll('#dict .card *')) { const b = e.getBoundingClientRect(); if (b.width && (b.right > c.right + 1 || b.left < c.left - 1)) out.push(e.id || e.className); }
            for (const id of ['dFrom', 'dTo', 'dNote', 'dAdd', 'dBook', 'dNew', 'dAbout']) if (document.getElementById(id).getBoundingClientRect().width < 60) out.push(id); return out; }""")
        check(f"{theme}: the dictionary fits", r == [] and pg.is_visible("#dNovel"), str(r))
        pg.screenshot(path=str(OUT / f"ui_glossary_{theme}.png"))
        pg.evaluate("document.querySelector('#dList').scrollIntoView({block: 'end'})")
        live(80)
        pg.screenshot(path=str(OUT / f"ui_glossary_{theme}_list.png"))
        pg.click("#dClose")
        api._glossary.remove(ident, "garden")
    check("no errors in the window in any theme", errs == [], str(errs))
    b.close()

print("\nfails:", fails)
sys.exit(1 if fails else 0)
